"""Rotas HTTP das contas: login, Minha conta e Admin > Usuários.

Porta do modelo de `gc backend/api/auth.py` para FastAPI. O contrato (caminhos,
corpos, respostas, códigos e mensagens) está em `docs/PLANO-login-contas.md`,
seções 7 e 8.

O que estas rotas NÃO fazem, de propósito:

* **autenticar.** Quem lê o cookie e valida a sessão é o middleware de
  `whisper-app.py` (seção 9), que deixa o resultado em `request.state.usuario`
  e `request.state.sessao`. Aqui só se EXIGE que exista. Validar duas vezes
  daria duas fontes de verdade para a mesma pergunta — e a primeira vez em que
  elas discordassem seria um furo.
* **conferir CSRF.** Também é do middleware, para todas as rotas que mudam
  estado (as daqui e as do resto do app). Repetir a checagem aqui faria parecer
  que as rotas de fora deste arquivo não precisam dela.

Não há cadastro público: toda conta nasce pelo administrador (tela ou
terminal). A ausência de rota de "criar conta" sem sessão é a regra, não um
esquecimento.

Handlers são `def` síncronos: o FastAPI os roda no threadpool, então o scrypt
(dezenas de ms de CPU) não para o loop de eventos do servidor inteiro.
"""
from __future__ import annotations

import logging
import os
import threading
from collections import deque

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel

import contas
from contas import ContaErro, COOKIE_SESSAO, COOKIE_CSRF, COOKIE_LEGADO
from contas import (acesso, auditoria, convites, db, dois_fatores, modulos,
                    qr, senhas, sessoes, tentativas, tokens, totp, usuarios)
from contas import email_resend

log = logging.getLogger("contas.rotas")

_RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES_DIR = os.path.join(_RAIZ, "templates", "contas")

# Caminhos que respondem sem sessão. O middleware de whisper-app soma a isto o
# /favicon.ico e o /static/*; todo o resto exige login.
CAMINHOS_ABERTOS = frozenset({
    "/login", "/recuperar-senha", "/redefinir-senha",
    "/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
    "/api/auth/redefinir",
})

# Rotas que mudam estado mas ainda não têm sessão — logo, não têm token CSRF
# para conferir. Continuam protegidas pela checagem de Origin/Referer contra o
# Host, que o middleware faz para TODAS as rotas (é ela que fecha o "CSRF de
# login": um site de fora logando a vítima numa conta do atacante).
CSRF_ISENTOS = frozenset({
    "/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
    "/api/auth/redefinir",
})

# Prefixos que só a sessão de administrador alcança. O middleware acrescenta
# isto aos bloqueios de não-admin; as rotas daqui conferem de novo (o admin
# também precisa do 2FA, coisa que o middleware não sabe).
PREFIXOS_SO_ADMIN = ("/api/contas/admin",)

_MSG_NAO_AUTENTICADO = "Não autenticado"
_MSG_SO_ADMIN = "Apenas o administrador pode fazer isso."
_MSG_PRECISA_2FA = ("Ative a verificação em duas etapas em Minha conta para "
                    "administrar usuários — o acesso volta na mesma sessão.")


# ── Rota com "no-store" e tradução de ContaErro ──────────────────────────
#
# Toda resposta deste roteador leva `Cache-Control: no-store`: elas carregam
# dado de conta (nome, e-mail, sessões, códigos de recuperação). Um proxy ou o
# cache do navegador guardando uma delas em aparelho compartilhado é a forma
# mais boba de vazar o que o login protege. Fazer isso na classe da rota (e não
# em cada handler) garante que uma rota nova já nasça certa.
#
# A mesma classe converte `ContaErro` em `{"detail": ..., **extra}` com o
# status do erro. Os módulos de `contas/` levantam a frase pronta para a tela;
# a rota não precisa reescrever mensagem nenhuma.

def _erro(exc: ContaErro) -> JSONResponse:
    extra = dict(getattr(exc, "extra", None) or {})
    headers = {}
    if exc.status == 429:
        # O Retry-After deixa um cliente educado esperar o tempo certo em vez de
        # martelar a rota (cada martelada é uma linha de "barrada" no banco).
        segundos = extra.get("retry_after")
        if isinstance(segundos, (int, float)) and segundos > 0:
            headers["Retry-After"] = str(int(segundos))
    return JSONResponse({"detail": exc.mensagem, **extra},
                        status_code=exc.status, headers=headers)


class _RotaConta(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                resp = await original(request)
            except ContaErro as exc:
                resp = _erro(exc)
            resp.headers["Cache-Control"] = "no-store"
            return resp

        return handler


router = APIRouter(route_class=_RotaConta)


# ── Utilitários de request/cookie ───────────────────────────────────────

def cookie_seguro(request: Request) -> bool:
    """Marca o cookie como Secure quando a página está em HTTPS.

    Mesma lógica de `whisper-app._cookie_is_secure`. Atrás do túnel o uvicorn
    vê http (o TLS termina no proxy), então vale o X-Forwarded-Proto. Sem ele,
    acesso NÃO local é tratado como HTTPS de todo jeito: o túnel só serve
    https, e é justamente onde o cookie precisa da proteção. Em
    http://127.0.0.1 um cookie Secure simplesmente não seria gravado, e o login
    falharia sem mensagem — por isso o caso local fica sem.
    """
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto:
        return proto == "https"
    if request.url.scheme == "https":
        return True
    host = (request.headers.get("host") or "").split(":")[0].lower()
    return host not in ("127.0.0.1", "localhost", "::1", "[::1]", "")


def _atributos_cookie(request: Request) -> dict:
    return dict(max_age=contas.config().sessao_dias * 86400, path="/",
                samesite="Lax", secure=cookie_seguro(request))


def _cookie_csrf(resp: Response, csrf: str, request: Request) -> None:
    # SEM HttpOnly: o JS precisa ler este cookie para copiá-lo no cabeçalho
    # X-WT-CSRF. Não é segredo que o JS não deva ver — é a prova de que a
    # requisição saiu de uma tela nossa (outro site não lê nossos cookies).
    resp.set_cookie(COOKIE_CSRF, csrf, httponly=False, **_atributos_cookie(request))


def definir_cookies(resp: Response, token: str, csrf: str, request: Request) -> None:
    """Sessão em cookie HttpOnly; CSRF em cookie legível pelo JS.

    O de sessão é HttpOnly para que um XSS não consiga lê-lo e levá-lo embora.
    O cookie legado (`wt_session`, da senha compartilhada) sai junto: ele não
    vale mais nada, e deixá-lo no navegador só confunde quem investiga.
    """
    resp.delete_cookie(COOKIE_LEGADO, path="/")
    resp.set_cookie(COOKIE_SESSAO, token, httponly=True, **_atributos_cookie(request))
    _cookie_csrf(resp, csrf, request)


def apagar_cookies(resp: Response) -> None:
    for nome in (COOKIE_SESSAO, COOKIE_CSRF, COOKIE_LEGADO):
        resp.delete_cookie(nome, path="/")


def ip_de(request: Request) -> "str | None":
    """O IP do outro lado, só para REGISTRO (auditoria, lista de sessões).

    Não serve de controle: atrás do Tailscale Funnel todo request chega como
    127.0.0.1, então uma regra por IP passaria sempre (ver o plano, seção 2).
    """
    cliente = getattr(request, "client", None)
    return getattr(cliente, "host", None) or None


def _ua(request: Request) -> "str | None":
    return request.headers.get("user-agent") or None


def _logado(request: Request):
    """(usuario, sessao) da requisição, ou 401.

    Quem preenche é o middleware; sem sessão ele já devolve 401 antes de chegar
    aqui. A checagem fica como cinto de segurança — e cobre a chave de API
    Bearer, que chega com `usuario = None` e não tem "Minha conta".
    """
    usuario = getattr(request.state, "usuario", None)
    sessao = getattr(request.state, "sessao", None)
    if usuario is None or sessao is None:
        raise ContaErro(_MSG_NAO_AUTENTICADO, 401)
    return usuario, sessao


def _admin(request: Request):
    """(admin, sessao) ou 401/403/409.

    O 409 `precisa_2fa` é a exigência do GC para telas de administração: admin
    sem segundo fator não gerencia contas. É 409 (e não 403) porque não é
    falta de permissão — é um estado que a própria pessoa resolve em Minha
    conta, e o acesso volta na mesma sessão, sem sair e entrar.
    """
    usuario, sessao = _logado(request)
    if not usuario.is_admin:
        raise ContaErro(_MSG_SO_ADMIN, 403)
    if dois_fatores.exige_2fa(usuario):
        raise ContaErro(_MSG_PRECISA_2FA, 409, precisa_2fa=True)
    return usuario, sessao


def _modulos_ordenados(chaves) -> list:
    """Módulos na ordem do catálogo (não na ordem de um set, que muda entre
    chamadas e faria as caixinhas da tela trocarem de lugar)."""
    conj = set(chaves or ())
    return [k for k in modulos.chaves() if k in conj]


def _pagina_inicial(usuario) -> str:
    mods = modulos.do_usuario(usuario.id, usuario.is_admin)
    return modulos.pagina_inicial(mods, usuario.is_admin)


def _fresco(usuario):
    """O usuário relido do banco (depois de uma mudança na própria conta)."""
    return usuarios.obter(usuario.id) or usuario


def _alvo(usuario_id: int):
    alvo = usuarios.obter(usuario_id)
    if alvo is None:
        raise ContaErro("Conta não encontrada.", 404)
    return alvo


def _quem(usuario) -> str:
    return (usuario.nome or usuario.email) if usuario else ""


def _purgar_silencioso() -> None:
    """Limpeza oportunista no fim do login (sem varredor em segundo plano).

    Falha aqui nunca derruba o login: a pessoa já acertou a senha, e uma tabela
    de tentativas um pouco maior não justifica deixá-la do lado de fora.
    """
    for nome, fn in (("sessoes", sessoes.purgar),
                     ("desafios", dois_fatores.desafios_purgar),
                     ("tentativas", tentativas.purgar)):
        try:
            fn()
        except Exception as exc:                                  # noqa: BLE001
            log.error("purga de %s falhou (%s)", nome, type(exc).__name__)


# ── Corpos (pydantic) ───────────────────────────────────────────────────
#
# Todos os campos têm padrão: corpo ausente ou incompleto não vira 422 com
# jargão de validação — vira a frase de negócio (400) que a tela já sabe
# mostrar. Tipo errado (número no lugar de texto) continua 422: aí é cliente
# quebrado, não pessoa digitando.

class _Login(BaseModel):
    email: str = ""
    senha: str = ""


class _DoisFatores(BaseModel):
    desafio: str = ""
    codigo: str = ""


class _Email(BaseModel):
    email: str = ""


class _Redefinir(BaseModel):
    token: str = ""
    senha: str = ""


class _Nome(BaseModel):
    nome: str = ""


class _TrocaSenha(BaseModel):
    senha_atual: str = ""
    senha_nova: str = ""


class _EncerrarSessoes(BaseModel):
    id: str = ""
    todas: bool = False


class _Senha(BaseModel):
    senha: str = ""


class _Codigo(BaseModel):
    codigo: str = ""


class _NovoUsuario(BaseModel):
    email: str = ""
    nome: str = ""
    is_admin: bool = False
    modulos: "list[str] | None" = None
    enviar_convite: bool = True


class _EditarUsuario(BaseModel):
    nome: "str | None" = None
    is_admin: "bool | None" = None
    ativo: "bool | None" = None


class _Modulos(BaseModel):
    modulos: "list[str]" = []


# ── 7.1 Páginas sem sessão ──────────────────────────────────────────────

def _pagina(nome: str, **headers) -> HTMLResponse:
    """Lê o HTML a CADA request, sem cache em memória.

    São três arquivos pequenos; reler custa nada e evita a pegadinha de editar
    a tela e ela não mudar até reiniciar o servidor.
    """
    with open(os.path.join(TEMPLATES_DIR, nome), encoding="utf-8") as fh:
        return HTMLResponse(fh.read(), headers=headers or None)


@router.get("/login", response_class=HTMLResponse)
def pagina_login(request: Request):
    usuario = getattr(request.state, "usuario", None)
    if usuario is not None:
        # Já logado: mandar para o formulário de novo só confunde. O destino é
        # a primeira página que a pessoa PODE abrir — para quem não tem
        # Transcrições, "/" levaria a um 303 em cadeia.
        mods = getattr(request.state, "modulos", None)
        if mods is None:
            mods = modulos.do_usuario(usuario.id, usuario.is_admin)
        return RedirectResponse(modulos.pagina_inicial(mods, usuario.is_admin),
                                status_code=303)
    return _pagina("login.html")


@router.get("/recuperar-senha", response_class=HTMLResponse)
def pagina_recuperar(request: Request):
    return _pagina("recuperar.html")


@router.get("/redefinir-senha", response_class=HTMLResponse)
def pagina_redefinir(request: Request):
    # O token vem na URL (é assim que chega por e-mail). `no-referrer` impede
    # que qualquer recurso externo carregado por engano leve o endereço — com o
    # token — no cabeçalho Referer. O JS ainda o tira da barra de endereço.
    return _pagina("redefinir.html", **{"Referrer-Policy": "no-referrer"})


# ── 7.2 API sem sessão ──────────────────────────────────────────────────

def _entrar(request: Request, usuario, extra: "dict | None" = None) -> JSONResponse:
    """Abre a sessão e devolve a resposta com os cookies. O fim das duas etapas."""
    ip, ua = ip_de(request), _ua(request)
    token, csrf = sessoes.abrir(usuario.id, ip=ip, user_agent=ua)
    usuarios.marcar_login(usuario.id)
    auditoria.registrar("Acesso", "Entrou no sistema", ator=usuario,
                        ip=ip, user_agent=ua)
    _purgar_silencioso()

    atual = _fresco(usuario)
    corpo = {"ok": True, "usuario": atual.publico(),
             "pagina_inicial": _pagina_inicial(atual)}
    corpo.update(extra or {})
    resp = JSONResponse(corpo)
    definir_cookies(resp, token, csrf, request)
    return resp


@router.post("/api/auth/login")
def api_login(request: Request, corpo: "_Login | None" = None):
    corpo = corpo or _Login()
    email = usuarios.normaliza_email(corpo.email)
    # A senha NÃO passa por strip(): espaço nas pontas é caractere da senha.
    # O strip do auth.py antigo existia por causa da senha em variável de
    # ambiente, que deixou de existir.
    senha = corpo.senha

    if not usuarios.email_valido(email):
        raise ContaErro("Informe um e-mail válido.", 400)
    if not senha:
        raise ContaErro("Digite sua senha para entrar.", 400)

    try:
        # Mensagem e custo uniformes, trava por e-mail, serialização do hash e
        # a linha de auditoria da tentativa inválida: tudo em `acesso`. IP e
        # navegador vão junto só para essa linha — sem eles, o histórico de
        # tentativas erradas não diria de onde vieram.
        usuario = acesso.autenticar(email, senha, ip=ip_de(request),
                                    user_agent=_ua(request))
    except ContaErro as exc:
        if exc.status == 429 and not (exc.extra or {}).get("retry_after"):
            exc.extra = {**(exc.extra or {}),
                         "retry_after": tentativas.segundos_restantes(email)}
        raise

    if usuario.totp_ativo:
        # Senha certa, mas ainda não há sessão: falta o segundo fator.
        #
        # Não devolvemos NADA sobre a pessoa aqui (nem nome, nem iniciais):
        # quem só tem a senha não deve sair da primeira etapa sabendo mais do
        # que já sabia. O desafio é curto, de uso único e com teto de chutes.
        ip, ua = ip_de(request), _ua(request)
        desafio = dois_fatores.desafio_criar(usuario.id, ip=ip, user_agent=ua)
        auditoria.registrar("Acesso", "Passou pela senha, aguardando o código",
                            ator=usuario, ip=ip, user_agent=ua)
        return JSONResponse({"precisa_2fa": True, "desafio": desafio})

    return _entrar(request, usuario)


@router.post("/api/auth/2fa")
def api_login_2fa(request: Request, corpo: "_DoisFatores | None" = None):
    """Segundo passo. O mesmo campo aceita o código do aplicativo e o do papel."""
    corpo = corpo or _DoisFatores()
    ip, ua = ip_de(request), _ua(request)
    # A auditoria do código errado é feita DENTRO de `desafio_resolver`, e só
    # para desafio de verdade (ver a docstring de lá). Auditar aqui, em todo
    # ContaErro, gravava uma linha que não se apaga por 90 dias para cada POST
    # anônimo com um desafio inventado — sem custo nem teto para quem manda.
    usuario, por_recuperacao = dois_fatores.desafio_resolver(
        corpo.desafio, corpo.codigo, ip=ip, user_agent=ua)

    extra = None
    if por_recuperacao:
        restantes = dois_fatores.codigos_restantes(usuario.id)
        auditoria.registrar(
            "Acesso", f"Entrou com código de recuperação ({restantes} restantes)",
            ator=usuario, ip=ip, user_agent=ua)
        # A tela avisa. Entrar pelo papel quer dizer que o telefone se perdeu,
        # e quem não for lembrado disso descobre que os códigos acabaram no dia
        # em que precisar do último.
        extra = {"usou_recuperacao": True, "codigos_restantes": restantes}
    return _entrar(request, usuario, extra)


# Limites do "esqueci", em memória e SILENCIOSOS.
#
# Não há limite por IP (todo request chega como 127.0.0.1 atrás do túnel), então
# o freio é por e-mail e um teto global. "Silencioso" é o ponto: o resultado
# NÃO muda a resposta. Devolver 429 aqui diria "este e-mail existe e alguém
# andou pedindo link para ele" — exatamente o oráculo que a resposta igual
# existe para fechar. O que o limite segura é a caixa de entrada da vítima (e a
# cota do Resend), não a resposta HTTP.
#
# O teto por e-mail é o dobro do usual: uma pessoa de verdade pede de novo por
# ter fechado a aba, e ela não pode pagar pelo que um atacante fez.
_ESQUECI_POR_EMAIL = 6
_ESQUECI_TOTAL = 30
_ESQUECI_JANELA_S = 3600
_esqueci_trava = threading.Lock()
_esqueci_total: "deque[float]" = deque()
_esqueci_por_email: "dict[str, deque]" = {}
_esqueci_banco: "str | None" = None


def _esqueci_pode(email: str) -> bool:
    global _esqueci_banco
    agora = db.agora()
    with _esqueci_trava:
        # O estado é do BANCO em uso: se o caminho mudou (cada teste usa um
        # banco próprio em tmp), recomeça do zero. Em produção o caminho é um
        # só e isto nunca dispara; sem isso, a soma de pedidos de toda a suíte
        # passaria do teto e os testes do fim veriam um "esqueci" mudo.
        caminho = db.db_path()
        if caminho != _esqueci_banco:
            _esqueci_banco = caminho
            _esqueci_total.clear()
            _esqueci_por_email.clear()

        limite = agora - _ESQUECI_JANELA_S
        while _esqueci_total and _esqueci_total[0] <= limite:
            _esqueci_total.popleft()
        for chave in list(_esqueci_por_email):
            fila = _esqueci_por_email[chave]
            while fila and fila[0] <= limite:
                fila.popleft()
            if not fila:
                del _esqueci_por_email[chave]

        # A chave é o hash do e-mail: o dicionário não guarda endereço nenhum
        # e não cresce com e-mails gigantes. E só entra quem passou do teto
        # global, então ele tem no máximo `_ESQUECI_TOTAL` chaves vivas.
        chave = sessoes.sha(email)
        fila = _esqueci_por_email.get(chave)
        if len(_esqueci_total) >= _ESQUECI_TOTAL:
            return False
        if fila is not None and len(fila) >= _ESQUECI_POR_EMAIL:
            return False
        _esqueci_total.append(agora)
        _esqueci_por_email.setdefault(chave, deque()).append(agora)
        return True


def _esqueci_em_segundo_plano(email: str, ip: "str | None", ua: "str | None") -> None:
    """O "esqueci" de verdade, fora da requisição. Nunca levanta (roda numa thread)."""
    try:
        usuario = usuarios.por_email(email)
        if usuario is None or not usuario.ativo:
            return
        # O pedido antes do resultado do envio (que `enviar_recuperacao`
        # registra), para a auditoria ler na ordem em que aconteceu.
        auditoria.registrar("Acesso", "Pediu link de recuperação de senha",
                            ator=usuario, ip=ip, user_agent=ua)
        mascarado = email_resend.mascarar(usuario.email)
        if convites.configurado():
            log.info("Recuperação de senha pedida por %s: link sendo enviado por e-mail.",
                     mascarado)
            convites.enviar_recuperacao(usuario)
        else:
            # Nem o link nem o e-mail inteiro vão para o log: o stdout do
            # servidor fica guardado e é lido por quem não deveria ter um passe
            # para a conta de ninguém, nem a lista de quem pediu. O endereço
            # completo está na auditoria ("Pediu link de recuperação"), que só
            # o admin lê.
            log.warning(
                "Recuperação de senha pedida por %s. O e-mail não está configurado "
                "e o link NÃO vai para o log: gere um com "
                "`python -m contas.cli link-recuperacao <e-mail>` (o endereço "
                "completo está em Usuários > Auditoria) e entregue pelo canal de "
                "sempre (vale %d min).",
                mascarado, contas.config().reset_minutos)
    except Exception as exc:                                      # noqa: BLE001
        log.error("esqueci a senha: falha em segundo plano (%s)", type(exc).__name__)


@router.post("/api/auth/esqueci")
def api_esqueci(request: Request, corpo: "_Email | None" = None):
    """Responde IGUAL para e-mail existente, inexistente e limitado.

    Dizer "esse e-mail não está cadastrado" transforma a tela de recuperação
    numa lista de quem trabalha aqui.

    Esta rota NÃO cria o token. Com e-mail configurado, o token nasce dentro
    de `convites.enviar_recuperacao`, em segundo plano — o envio NÃO pode ser
    esperado aqui: um e-mail leva segundos e a ausência dele leva milissegundos,
    e o tempo de resposta viraria o oráculo que a resposta igual fecha.

    Sem e-mail, nenhum token é criado: seria um link que ninguém consegue pegar
    e que, pior, mataria (`tokens.criar` invalida os anteriores) o link BOM que
    o administrador acabou de gerar pelo terminal e entregar.
    """
    corpo = corpo or _Email()
    email = usuarios.normaliza_email(corpo.email)
    if not usuarios.email_valido(email):
        raise ContaErro("Informe um e-mail válido.", 400)

    # Tudo o que depende de o e-mail existir roda em segundo plano: a busca da
    # conta, o envio, o log e a linha de auditoria. Antes a auditoria (um
    # BEGIN IMMEDIATE + COMMIT, disputando o lock de escrita com o envio que
    # acabava de sair) era gravada AQUI só para conta existente — milissegundos
    # a mais que se medem pela rede com amostras repetidas, o oráculo que a
    # resposta igual existe para fechar. Agora o pedido faz o mesmo trabalho
    # para qualquer e-mail: validar, consultar o limite em memória e, se
    # couber, disparar a tarefa.
    #
    # O limite fica do lado de cá de propósito: ele não depende de o e-mail
    # existir, e é o que segura quantas threads um script anônimo consegue
    # abrir (no máximo `_ESQUECI_TOTAL` por hora).
    if _esqueci_pode(email):
        ip, ua = ip_de(request), _ua(request)
        convites.disparar(lambda: _esqueci_em_segundo_plano(email, ip, ua))

    return JSONResponse({"ok": True, "minutos": contas.config().reset_minutos})


@router.post("/api/auth/redefinir")
def api_redefinir(request: Request, corpo: "_Redefinir | None" = None):
    corpo = corpo or _Redefinir()
    # Uma chamada só, porque conferir a senha e gastar o link são uma operação
    # só: a senha é validada ANTES de queimar o link (senha curta não pode
    # custar o link), e a troca derruba todas as sessões — se o pedido veio de
    # um acesso indevido, sessões antigas vivas não adiantariam nada. Não loga
    # sozinho: entrar continua exigindo e-mail, senha e o segundo fator.
    usuario_id = tokens.redefinir_com_token(corpo.token, corpo.senha)
    if not usuario_id:
        raise ContaErro("Link inválido ou expirado. Peça um novo.", 400)
    return JSONResponse({"ok": True})


# ── 7.3 API com sessão ──────────────────────────────────────────────────

@router.post("/api/auth/logout")
def api_logout(request: Request):
    usuario, _sessao = _logado(request)
    sessoes.encerrar(request.cookies.get(COOKIE_SESSAO), "logout")
    auditoria.registrar("Acesso", "Saiu do sistema", ator=usuario,
                        ip=ip_de(request), user_agent=_ua(request))
    resp = JSONResponse({"ok": True})
    apagar_cookies(resp)
    return resp


@router.get("/api/auth/csrf")
def api_csrf(request: Request):
    """Token CSRF novo para a sessão atual.

    O embrulho de `fetch` do common.js chama isto uma vez quando recebe 403 de
    CSRF (cookie apagado à mão, aba aberta de antes de um deploy) e repete a
    requisição. GET de propósito: é a única forma de pedir um token sem já ter
    um. Quem não está logado recebe 401 do middleware.
    """
    _usuario, sessao = _logado(request)
    csrf = sessoes.renovar_csrf(sessao.token_hash)
    resp = JSONResponse({"ok": True})
    _cookie_csrf(resp, csrf, request)
    return resp


@router.get("/api/conta")
def api_conta(request: Request):
    usuario, sessao = _logado(request)
    atual = _fresco(usuario)
    lista = []
    for s in sessoes.listar(atual.id):
        item = dict(s)
        item["atual"] = item.get("id") == sessao.id
        lista.append(item)
    return JSONResponse({"usuario": atual.publico(),
                         "seguranca": dois_fatores.estado(atual),
                         "sessoes": lista})


@router.post("/api/conta/nome")
def api_conta_nome(request: Request, corpo: "_Nome | None" = None):
    corpo = corpo or _Nome()
    usuario, _sessao = _logado(request)
    atual = usuarios.atualizar(usuario.id, nome=" ".join(corpo.nome.split()),
                               por=usuario.id)
    return JSONResponse({"ok": True, "usuario": atual.publico()})


@router.post("/api/conta/senha")
def api_conta_senha(request: Request, corpo: "_TrocaSenha | None" = None):
    corpo = corpo or _TrocaSenha()
    usuario, sessao = _logado(request)
    # A senha nova é validada ANTES de conferir a atual: um erro de digitação na
    # nova não deve gastar uma tentativa da trava (que conta a senha atual
    # errada igual a um login errado).
    if not corpo.senha_atual:
        raise ContaErro("Digite sua senha para confirmar.", 400)
    senhas.valida(corpo.senha_nova)
    acesso.conferir_senha_atual(usuario, corpo.senha_atual)
    usuarios.definir_senha(usuario.id, corpo.senha_nova)
    # As OUTRAS sessões caem; esta fica. Trocar a senha é, quase sempre, reação
    # a uma suspeita — e a sessão aberta por quem sabia a senha antiga anularia
    # a troca.
    sessoes.encerrar_todas(usuario.id, exceto_token_hash=sessao.token_hash,
                           motivo="senha")
    auditoria.registrar("Conta", "Trocou a própria senha", ator=usuario,
                        ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"ok": True})


@router.post("/api/conta/sessoes/encerrar")
def api_conta_encerrar(request: Request, corpo: "_EncerrarSessoes | None" = None):
    corpo = corpo or _EncerrarSessoes()
    usuario, sessao = _logado(request)
    if corpo.todas:
        n = sessoes.encerrar_todas(usuario.id, exceto_token_hash=sessao.token_hash,
                                   motivo="manual")
    else:
        alvo = (corpo.id or "").strip()
        if not alvo or not sessoes.encerrar_por_id(usuario.id, alvo, "manual"):
            raise ContaErro("Sessão não encontrada.", 404)
        n = 1
    if n:
        auditoria.registrar("Conta", f"Encerrou {n} sessão(ões) da própria conta",
                            ator=usuario, ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"ok": True, "encerradas": n})


# Verificação em duas etapas — o cadastro.
#
# O que decide o acesso pede a SENHA de novo. Sessão aberta não basta para
# ligar, desligar ou trocar os códigos: se bastasse, um notebook desbloqueado
# por dois minutos (ou um XSS) seria suficiente para tirar a proteção — ou,
# pior, cadastrar o aplicativo do atacante e trancar o dono do lado de fora.

@router.post("/api/conta/2fa/iniciar")
def api_2fa_iniciar(request: Request, corpo: "_Senha | None" = None):
    """Gera o segredo e devolve o QR. Ainda NÃO liga o 2FA.

    Pede a senha também na primeira ativação (lição do GC): sem isso, um cookie
    roubado chamava iniciar + confirmar, cadastrava o PRÓPRIO aplicativo, e a
    confirmação derrubava as outras sessões — inclusive a do dono.
    """
    corpo = corpo or _Senha()
    usuario, _sessao = _logado(request)
    acesso.conferir_senha_atual(usuario, corpo.senha)
    segredo = dois_fatores.iniciar(usuario.id)
    uri = totp.uri_para_aplicativo(segredo, usuario.email,
                                   contas.config().emissor_totp)
    # De propósito SEM o segredo e sem a URI na auditoria: o registro é somente
    # inserção, e um segredo que caísse lá ficaria para sempre.
    auditoria.registrar("Conta", "Iniciou o cadastro da verificação em duas etapas",
                        ator=usuario, ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"segredo": segredo, "uri": uri, "qr": qr.svg_data_uri(uri)})


@router.post("/api/conta/2fa/confirmar")
def api_2fa_confirmar(request: Request, corpo: "_Codigo | None" = None):
    """Fecha o cadastro e entrega os códigos de recuperação — uma única vez."""
    corpo = corpo or _Codigo()
    usuario, sessao = _logado(request)
    if not dois_fatores.confirmar(usuario.id, corpo.codigo):
        raise ContaErro("Código inválido. Confira o horário do telefone e tente "
                        "o próximo código.", 400)
    codigos = dois_fatores.gerar_codigos(usuario.id)
    auditoria.registrar("Conta", "Ativou a verificação em duas etapas",
                        ator=usuario, ip=ip_de(request), user_agent=_ua(request))
    # As OUTRAS sessões caem. Ligar o segundo fator é, quase sempre, reação a
    # uma suspeita — e deixar viva a sessão de quem entrou só com a senha
    # anularia o que acabou de ser ligado.
    sessoes.encerrar_todas(usuario.id, exceto_token_hash=sessao.token_hash,
                           motivo="2fa")
    return JSONResponse({"ok": True, "codigos_recuperacao": codigos,
                         "seguranca": dois_fatores.estado(_fresco(usuario))})


@router.post("/api/conta/2fa/cancelar")
def api_2fa_cancelar(request: Request):
    """Desiste do cadastro começado. O que já valia continua valendo.

    SEM pedir senha, de propósito: cancelar não enfraquece nada — deixa a conta
    exatamente como estava antes do "ativar". Exigir senha só faria a pessoa
    desistir de desistir, e o segredo pendente ficaria no banco à toa.
    """
    usuario, _sessao = _logado(request)
    dois_fatores.cancelar(usuario.id)
    return JSONResponse({"ok": True,
                         "seguranca": dois_fatores.estado(_fresco(usuario))})


@router.post("/api/conta/2fa/desligar")
def api_2fa_desligar(request: Request, corpo: "_Senha | None" = None):
    corpo = corpo or _Senha()
    usuario, _sessao = _logado(request)
    acesso.conferir_senha_atual(usuario, corpo.senha)
    dois_fatores.desligar(usuario.id)
    auditoria.registrar("Conta", "Desativou a verificação em duas etapas",
                        ator=usuario, ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"ok": True,
                         "seguranca": dois_fatores.estado(_fresco(usuario))})


@router.post("/api/conta/2fa/recuperacao")
def api_2fa_recuperacao(request: Request, corpo: "_Senha | None" = None):
    """Gera códigos novos. Os anteriores deixam de valer no mesmo instante."""
    corpo = corpo or _Senha()
    usuario, _sessao = _logado(request)
    acesso.conferir_senha_atual(usuario, corpo.senha)
    atual = _fresco(usuario)
    if not atual.totp_ativo:
        raise ContaErro("Ative a verificação em duas etapas antes de gerar "
                        "códigos de recuperação.", 400)
    codigos = dois_fatores.gerar_codigos(atual.id)
    auditoria.registrar("Conta", "Gerou novos códigos de recuperação",
                        ator=atual, ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"ok": True, "codigos_recuperacao": codigos,
                         "seguranca": dois_fatores.estado(_fresco(atual))})


# ── 7.4 API de administração ────────────────────────────────────────────
#
# Não existe rota que devolva link de convite ou de recuperação: link sem
# e-mail só sai pela CLI, para quem já tem o terminal do servidor. Uma rota
# assim transformaria uma sessão de admin roubada em passe para TODAS as contas.

def _resposta_envio(envio) -> dict:
    return {"ok": bool(envio.ok), "mensagem": envio.mensagem,
            "barrado": bool(getattr(envio, "barrado", False))}


def _convidar(alvo, admin) -> dict:
    if not convites.configurado():
        # Mesma frase de `convites.NAO_CONFIGURADO`: diz o caminho do terminal.
        return {"ok": False, "mensagem": convites.NAO_CONFIGURADO, "barrado": False}
    # Síncrono, de propósito (diferente do "esqueci"): quem pede é o admin, que
    # quer saber na hora se saiu — e não há oráculo a esconder dele.
    return _resposta_envio(convites.enviar(alvo, por=str(admin.id),
                                           por_nome=_quem(admin)))


@router.get("/api/contas/admin/usuarios")
def api_admin_listar(request: Request):
    admin, _sessao = _admin(request)
    lista = usuarios.listar()
    estados = convites.estados([u.id for u in lista])
    saida = []
    for u in lista:
        item = u.publico()
        item["modulos"] = _modulos_ordenados(modulos.do_usuario(u.id, u.is_admin))
        item["convite"] = estados.get(u.id) or convites.estado(u.id)
        item["sessoes_ativas"] = sessoes.contar_ativas(u.id)
        saida.append(item)
    return JSONResponse({"usuarios": saida,
                         "modulos": modulos.catalogo_publico(),
                         "email_configurado": bool(convites.configurado()),
                         "eu": admin.id})


@router.post("/api/contas/admin/usuarios")
def api_admin_criar(request: Request, corpo: "_NovoUsuario | None" = None):
    corpo = corpo or _NovoUsuario()
    admin, _sessao = _admin(request)
    # Conta nasce SEM senha: quem define é a própria pessoa, pelo link do
    # convite. O admin nunca conhece a senha de ninguém.
    novo = usuarios.criar(usuarios.normaliza_email(corpo.email), " ".join(corpo.nome.split()),
                          is_admin=bool(corpo.is_admin),
                          modulos=corpo.modulos, por=admin.id)
    # A conta é criada mesmo que o convite não saia: a tela mostra o motivo e o
    # admin pode reenviar (ou gerar o link pelo terminal) depois.
    convite = _convidar(novo, admin) if corpo.enviar_convite else None
    return JSONResponse({"usuario": novo.publico(), "convite": convite},
                        status_code=201)


@router.patch("/api/contas/admin/usuarios/{usuario_id}")
def api_admin_editar(request: Request, usuario_id: int,
                     corpo: "_EditarUsuario | None" = None):
    corpo = corpo or _EditarUsuario()
    admin, _sessao = _admin(request)
    nome = None if corpo.nome is None else " ".join(corpo.nome.split())
    # As auto-proteções (último admin, tirar o próprio acesso) e a queda das
    # sessões ao desativar moram em `usuarios.atualizar`, para valerem também
    # na CLI.
    atual = usuarios.atualizar(usuario_id, nome=nome, is_admin=corpo.is_admin,
                               ativo=corpo.ativo, por=admin.id)
    return JSONResponse({"usuario": atual.publico()})


@router.put("/api/contas/admin/usuarios/{usuario_id}/modulos")
def api_admin_modulos(request: Request, usuario_id: int,
                      corpo: "_Modulos | None" = None):
    corpo = corpo or _Modulos()
    admin, _sessao = _admin(request)
    _alvo(usuario_id)
    novos = modulos.definir(usuario_id, corpo.modulos or [], por=admin.id)
    return JSONResponse({"modulos": _modulos_ordenados(novos)})


@router.post("/api/contas/admin/usuarios/{usuario_id}/convite")
def api_admin_convite(request: Request, usuario_id: int):
    admin, _sessao = _admin(request)
    alvo = _alvo(usuario_id)
    if alvo.tem_senha:
        # Convite serve para criar a PRIMEIRA senha. Para quem já tem, o caminho
        # é a recuperação (que a própria pessoa pede, ou a CLI gera).
        raise ContaErro("Esta pessoa já tem senha. Use a recuperação de senha.", 400)
    if not alvo.ativo:
        # Mandar um link para uma conta desativada seria um e-mail que leva a
        # uma tela que não deixa entrar.
        raise ContaErro("Esta conta está desativada. Ative-a antes de enviar o convite.", 400)
    return JSONResponse(_convidar(alvo, admin))


@router.post("/api/contas/admin/usuarios/{usuario_id}/sessoes/encerrar")
def api_admin_encerrar(request: Request, usuario_id: int):
    admin, sessao = _admin(request)
    alvo = _alvo(usuario_id)
    # Encerrar as próprias sessões por aqui poupa a atual: derrubar a sessão de
    # quem clicou no meio da tela de administração não protege nada.
    exceto = sessao.token_hash if alvo.id == admin.id else None
    n = sessoes.encerrar_todas(alvo.id, exceto_token_hash=exceto, motivo="admin")
    auditoria.registrar("Admin", f"Encerrou {n} sessão(ões) de {alvo.email}",
                        ator=admin, alvo_id=alvo.id,
                        ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"ok": True, "encerradas": n})


@router.post("/api/contas/admin/usuarios/{usuario_id}/2fa/desligar")
def api_admin_2fa_desligar(request: Request, usuario_id: int,
                           corpo: "_Senha | None" = None):
    corpo = corpo or _Senha()
    admin, _sessao = _admin(request)
    alvo = _alvo(usuario_id)
    # A senha é a DO ADMIN: desligar o segundo fator de alguém tira a proteção
    # inteira daquela conta, e uma sessão de admin esquecida aberta não pode
    # bastar para isso. Erro aqui conta na trava do próprio admin.
    acesso.conferir_senha_atual(admin, corpo.senha)
    dois_fatores.desligar(alvo.id)
    auditoria.registrar("Admin",
                        f"Desligou a verificação em duas etapas de {alvo.email}",
                        ator=admin, alvo_id=alvo.id,
                        ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"ok": True})


@router.delete("/api/contas/admin/usuarios/{usuario_id}")
def api_admin_remover(request: Request, usuario_id: int):
    admin, _sessao = _admin(request)
    usuarios.remover(usuario_id, por=admin.id)
    return JSONResponse({"ok": True})


@router.get("/api/contas/admin/auditoria")
def api_admin_auditoria(request: Request, limite: int = 100,
                        antes_de: "int | None" = None):
    _admin(request)
    limite = max(1, min(int(limite), 500))
    itens = auditoria.listar(limite=limite, antes_de=antes_de)
    # Página cheia → pode haver mais; o cursor é o id da última linha (ids só
    # crescem, então "antes de" não pula nem repete linha entre páginas).
    proximo = itens[-1]["id"] if itens and len(itens) >= limite else None
    return JSONResponse({"itens": itens, "proximo": proximo})
