"""Rotas HTTP das contas: login, Minha conta e Conta > Usuários.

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

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import shlex
import threading
from collections import deque

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, field_validator

import contas
from contas import ContaErro, COOKIE_SESSAO, COOKIE_CSRF, COOKIE_LEGADO
from contas import (acesso, auditoria, convites, db, dois_fatores, modulos,
                    qr, senhas, sessoes, tentativas, tokens, totp, usuarios)
from contas import email_resend

log = logging.getLogger("contas.rotas")

_RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES_DIR = os.path.join(_RAIZ, "templates", "contas")
STATIC_DIR = os.path.join(_RAIZ, "static")
_ASSET_RE = re.compile(r'(\b(?:src|href)=")(/static/[^"?#]+)(")')


def _com_versao(html: str) -> str:
    """`/static/x.js` → `/static/x.js?v=<mtime>`, como o `asset()` das outras páginas: sem
    isto o navegador servia o auth.js velho do cache depois de uma atualização (a página do
    link de senha, que mudou de fluxo, mostrava "Link incompleto")."""
    def troca(m):
        try:
            v = int(os.path.getmtime(os.path.join(STATIC_DIR, m.group(2)[len("/static/"):])))
        except OSError:
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}?v={v}{m.group(3)}"
    return _ASSET_RE.sub(troca, html)

# Caminhos que respondem sem sessão. O middleware de whisper-app soma a isto o
# /favicon.ico e o /static/*; todo o resto exige login.
CAMINHOS_ABERTOS = frozenset({
    "/login", "/recuperar-senha", "/redefinir-senha",
    "/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
    "/api/auth/redefinir", "/api/auth/redefinir/abrir",
})

# Rotas que mudam estado mas ainda não têm sessão — logo, não têm token CSRF
# para conferir. Continuam protegidas pela checagem de Origin/Referer contra o
# Host, que o middleware faz para TODAS as rotas (é ela que fecha o "CSRF de
# login": um site de fora logando a vítima numa conta do atacante).
CSRF_ISENTOS = frozenset({
    "/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
    "/api/auth/redefinir", "/api/auth/redefinir/abrir",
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
    return nome_do_host(request.headers.get("host") or "") not in ("127.0.0.1", "localhost",
                                                                    "::1", "")


def nome_do_host(host_header: str) -> str:
    """O nome do cabeçalho Host, sem a porta, em minúsculas.

    Mesmo parser de `whisper-app._host_permitido`: IPv6 vem entre colchetes
    (`[::1]:7860`), e um `split(":")` ingênuo devolvia "[" — o acesso por
    http://[::1] ganhava cookie Secure numa origem http.
    """
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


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

    Não serve de controle. Como no GC (TRUST_PROXY), o X-Forwarded-For só é lido com
    WHISPER_TRUST_PROXY=1 (whisper-app._uvicorn_proxy_kwargs): desligado, que é o padrão,
    o `request.client.host` é o endereço real da conexão (atrás do túnel, 127.0.0.1) e
    ninguém forja o IP da auditoria mandando o cabeçalho. Ligado, vale o IP que o proxy
    gravou — e aí volta a ser forjável por quem falar direto com 127.0.0.1:7860.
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
    # Links de senha usados/vencidos (7 dias) e a retenção de 90 dias da
    # auditoria entram aqui também: sem isso as duas funções existiam e nada
    # as chamava, e as tabelas cresciam para sempre. (O `./venv/bin/python -m contas.cli
    # podar` faz o mesmo à mão.) As duas consultas usam índice, custam pouco.
    for nome, fn in (("sessoes", sessoes.purgar),
                     ("desafios", dois_fatores.desafios_purgar),
                     ("tentativas", tentativas.purgar),
                     ("tokens", tokens.purgar),
                     ("auditoria", auditoria.purgar)):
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

_SURROGATE = re.compile("[\ud800-\udfff]")


def _sem_surrogate(valor):
    """Troca surrogate solto (\\ud800…) por U+FFFD.

    O json do Python aceita o escape de surrogate sem par, e o pydantic deixa
    passar como str. Esse texto não codifica em UTF-8: estourava 500 no scrypt,
    no sha256 do desafio/link e no bind do SQLite — antes da trava, sem custo
    de hash e com um traceback inteiro no log por pedido. Trocado aqui, na
    borda, o pedido segue o caminho de sempre (401 com custo e trava, ou 400).
    """
    if isinstance(valor, str):
        return _SURROGATE.sub("\ufffd", valor)
    if isinstance(valor, list):
        return [_sem_surrogate(v) for v in valor]
    return valor


class _Corpo(BaseModel):
    """Base dos corpos das rotas de conta: nenhum texto chega com surrogate solto."""

    @field_validator("*", mode="before")
    @classmethod
    def _limpa_surrogate(cls, v):
        return _sem_surrogate(v)


class _Login(_Corpo):
    email: str = ""
    senha: str = ""


class _DoisFatores(_Corpo):
    desafio: str = ""
    codigo: str = ""


class _Email(_Corpo):
    email: str = ""


class _Redefinir(_Corpo):
    token: str = ""
    senha: str = ""
    # segredo da aba que reivindicou o link (`/api/auth/redefinir/abrir`)
    aba: str = ""


class _Nome(_Corpo):
    nome: str = ""


class _TrocaSenha(_Corpo):
    senha_atual: str = ""
    senha_nova: str = ""


class _EncerrarSessoes(_Corpo):
    id: str = ""
    todas: bool = False


class _Senha(_Corpo):
    senha: str = ""


class _SenhaECodigo(_Corpo):
    senha: str = ""
    # com o 2FA ativo: código do aplicativo atual ou um de recuperação
    codigo: str = ""


class _Codigo(_Corpo):
    codigo: str = ""


class _NovoUsuario(_Corpo):
    email: str = ""
    nome: str = ""
    is_admin: bool = False
    modulos: "list[str] | None" = None
    enviar_convite: bool = True
    # a senha DE QUEM CRIA, só exigida para criar um administrador
    senha: str = ""


class _EditarUsuario(_Corpo):
    nome: "str | None" = None
    is_admin: "bool | None" = None
    ativo: "bool | None" = None
    # a senha DE QUEM EDITA, exigida para mudar o papel de admin e para desativar um admin
    senha: str = ""


class _Modulos(_Corpo):
    modulos: "list[str]" = []


# ── 7.1 Páginas sem sessão ──────────────────────────────────────────────

_SCRIPT_INLINE = re.compile(r"<script>(.*?)</script>", re.S)


def _csp(html: str) -> str:
    """CSP fechado para as telas que recebem senha e token (GC SEGURANCA.md §6).

    `script-src` sem 'unsafe-inline': o único script inline (o do tema, que
    roda antes do CSS) entra pelo hash, calculado do próprio HTML a cada
    request — editar o tema não quebra a tela por esquecer de trocar o hash.
    `form-action 'self'`: um formulário injetado não posta a senha em outro
    host. `frame-ancestors 'none'`: ninguém embute a tela de login.
    """
    hashes = " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(m.encode("utf-8")).digest()).decode("ascii") + "'"
        for m in _SCRIPT_INLINE.findall(html))
    return ("default-src 'self'; "
            f"script-src 'self'{(' ' + hashes) if hashes else ''}; "
            "style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def _pagina(nome: str, **headers) -> HTMLResponse:
    """Lê o HTML a CADA request, sem cache em memória.

    São três arquivos pequenos; reler custa nada e evita a pegadinha de editar
    a tela e ela não mudar até reiniciar o servidor.

    Saem com CSP, `X-Frame-Options: DENY` e `Referrer-Policy: same-origin` (a
    de /redefinir-senha, `no-referrer`, vem de quem chama e prevalece).
    """
    with open(os.path.join(TEMPLATES_DIR, nome), encoding="utf-8") as fh:
        html = _com_versao(fh.read())
    cabecalhos = {"Content-Security-Policy": _csp(html), "X-Frame-Options": "DENY",
                  "Referrer-Policy": "same-origin"}
    cabecalhos.update(headers)
    return HTMLResponse(html, headers=cabecalhos)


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
    resp = _pagina("login.html")
    apagar_cookie_link(resp)        # desistiu do link e foi para o login: o passe sai do navegador
    return resp


@router.get("/recuperar-senha", response_class=HTMLResponse)
def pagina_recuperar(request: Request):
    return _pagina("recuperar.html")


# O token do link (convite/redefinição) sai da URL logo na chegada (decisão do usuário): o
# servidor o guarda num cookie HttpOnly, SameSite=Strict, que só vai para /api/auth/redefinir*,
# e redireciona para a página SEM o token. Antes, o `replaceState` do JS tirava o token da
# barra, mas a visita original (com ?token=) ficava no histórico e no autocompletar.
#
# E o cookie é da PÁGINA que chegou pelo link (revisões, voltas 2 a 4): ela "reivindica" o
# cookie (`/api/auth/redefinir/abrir`) com um segredo que ela mesma gera e guarda só na memória;
# o cookie passa a guardar o hash dele, e a troca só aceita o cookie com o segredo. Quem reabre o endereço pelo histórico em outra aba (computador compartilhado,
# aba fechada sem salvar) ou um segundo link aberto depois não trocam a senha da conta errada.
COOKIE_LINK = "wt_link"
_COOKIE_LINK_PATH = "/api/auth/redefinir"
_COOKIE_LINK_MAX_S = 30 * 60
_SEM_LINK = ("Abra de novo o link que você recebeu: ele continua valendo até você salvar a "
             "senha (se ele expirou, peça um novo). O navegador precisa aceitar cookies deste "
             "site para o link funcionar.")
_LINK_EM_OUTRA_ABA = ("Este link já foi aberto em outra aba ou janela. Abra de novo o link que "
                      "você recebeu (ele continua valendo até você salvar a senha).")


def _cookie_link(resp: Response, valor: str, request: Request) -> None:
    resp.set_cookie(COOKIE_LINK, valor, max_age=_COOKIE_LINK_MAX_S, path=_COOKIE_LINK_PATH,
                    httponly=True, samesite="strict", secure=cookie_seguro(request))


def apagar_cookie_link(resp: Response) -> None:
    resp.delete_cookie(COOKIE_LINK, path=_COOKIE_LINK_PATH)


def _ler_cookie_link(request: Request) -> "tuple[str, str]":
    """(token, hash do segredo da aba — vazio se ainda não foi reivindicado)."""
    bruto = request.cookies.get(COOKIE_LINK) or ""
    token, _sep, aba_hash = bruto.partition("|")
    if not token or len(token) > tokens._TOKEN_MAX:
        return "", ""
    return token, aba_hash


@router.get("/redefinir-senha", response_class=HTMLResponse)
def pagina_redefinir(request: Request):
    # `no-referrer`: nenhum recurso externo carregado por engano leva o endereço no Referer.
    token = (request.query_params.get("token") or "").strip()
    if token and len(token) <= tokens._TOKEN_MAX and "|" not in token:
        destino = "/redefinir-senha?link=1" + ("&convite=1" if request.query_params.get("convite") == "1" else "")
        resp = Response(status_code=303, headers={"Location": destino, "Referrer-Policy": "no-referrer",
                                                  "Cache-Control": "no-store"})
        _cookie_link(resp, token + "|", request)
        return resp
    return _pagina("redefinir.html", **{"Referrer-Policy": "no-referrer"})


class _Abrir(_Corpo):
    # segredo gerado PELA PÁGINA (fica só na memória dela); repetir com o mesmo segredo é
    # aceito — se a 1ª resposta se perdeu, o "Tentar de novo" não vira "aberto em outra aba"
    aba: str = ""


@router.post("/api/auth/redefinir/abrir")
def api_redefinir_abrir(request: Request, corpo: "_Abrir | None" = None):
    """A página que chegou pelo link reivindica o cookie com o segredo dela (uma dona só)."""
    corpo = corpo or _Abrir()
    token, aba_hash = _ler_cookie_link(request)
    if not token:
        raise ContaErro(_SEM_LINK, 400, sem_link=True)
    aba = corpo.aba if isinstance(corpo.aba, str) and 16 <= len(corpo.aba) <= 128 else ""
    if not aba:
        aba = secrets.token_urlsafe(18)          # cliente antigo, sem segredo próprio
    meu = sessoes.sha(aba)[:32]
    if aba_hash and not hmac.compare_digest(aba_hash, meu):
        raise ContaErro(_LINK_EM_OUTRA_ABA, 400, sem_link=True)
    resp = JSONResponse({"ok": True, "aba": aba})
    _cookie_link(resp, token + "|" + meu, request)
    return resp


# ── 7.2 API sem sessão ──────────────────────────────────────────────────

def _entrar(request: Request, usuario, extra: "dict | None" = None, *,
            senha_ate: "float | None" = None, sem_2fa: bool = False,
            totp_segredo: "str | None" = None) -> JSONResponse:
    """Abre a sessão e devolve a resposta com os cookies. O fim das duas etapas.

    `senha_ate`/`sem_2fa`: ver `sessoes.abrir` — a sessão só nasce se a conta
    continua como estava quando a conferência da senha começou."""
    ip, ua = ip_de(request), _ua(request)
    token, csrf = sessoes.abrir(usuario.id, ip=ip, user_agent=ua,
                                senha_ate=senha_ate, sem_2fa=sem_2fa,
                                totp_segredo=totp_segredo)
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

    # Antes da conferência: a linha da conta é lida e o scrypt roda depois
    # disto. O que mudar na conta a partir daqui (senha trocada, 2FA ligado)
    # não pode valer para este login — ver `sessoes.abrir`.
    inicio = db.agora()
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
        # `desafio_criar` conta na trava o desafio anterior que mata sem nenhum
        # código tentado: é o teto de quem tem a senha e repete o login em
        # loop (derrubando o desafio da dona e enchendo a auditoria abaixo).
        desafio = dois_fatores.desafio_criar(usuario.id, ip=ip, user_agent=ua, desde=inicio)
        auditoria.registrar("Acesso", "Passou pela senha, aguardando o código",
                            ator=usuario, ip=ip, user_agent=ua)
        # `minutos`: quanto o desafio vale. A tela usa para, passado o prazo,
        # voltar à senha em vez de deixar a pessoa digitando códigos certos que
        # o servidor recusa ("Código inválido ou expirado") sem fim. Não diz
        # nada sobre a conta: é a configuração do servidor, igual para todos.
        return JSONResponse({"precisa_2fa": True, "desafio": desafio,
                             "minutos": contas.config().desafio_minutos})

    return _entrar(request, usuario, senha_ate=inicio, sem_2fa=True)


@router.post("/api/auth/2fa")
def api_login_2fa(request: Request, corpo: "_DoisFatores | None" = None):
    """Segundo passo. O mesmo campo aceita o código do aplicativo e o do papel."""
    corpo = corpo or _DoisFatores()
    ip, ua = ip_de(request), _ua(request)
    # A auditoria do código errado é feita DENTRO de `desafio_resolver`, e só
    # para desafio de verdade (ver a docstring de lá). Auditar aqui, em todo
    # ContaErro, gravava uma linha que não se apaga por 90 dias para cada POST
    # anônimo com um desafio inventado — sem custo nem teto para quem manda.
    usuario, por_recuperacao, conta = dois_fatores.desafio_resolver_para_sessao(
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
    # A conta é relida na transação do INSERT da sessão: senha trocada depois
    # do desafio, aparelho trocado ou conta desativada no intervalo entre o
    # consumo do desafio e este ponto → 401 CONTA_MUDOU (ver `sessoes.abrir`).
    return _entrar(request, usuario, extra, senha_ate=conta.criado_em,
                   totp_segredo=conta.totp_segredo)


# Limites do "esqueci", em memória e SILENCIOSOS.
#
# Não há limite por IP (o IP vem do X-Forwarded-For, forjável por quem fala
# direto com 127.0.0.1 — ver `ip_de`), então o freio é por conta e um teto global. "Silencioso" é o ponto: o resultado NÃO
# muda a resposta. Devolver 429 aqui diria "este e-mail existe e alguém andou
# pedindo link para ele" — exatamente o oráculo que a resposta igual existe para
# fechar. O que o limite segura é a caixa de entrada da vítima (e a cota do
# Resend), não a resposta HTTP.
#
# Os tetos de ENVIO contam só conta que existe e está ativa, e são decididos em
# segundo plano, depois da busca da conta. Antes eles ficavam na requisição e
# descontavam QUALQUER e-mail bem formado: 30 pedidos por hora com e-mails
# inventados enchiam o teto global, e a recuperação de todo mundo ficava muda —
# 200 {ok:true} na tela, nenhum e-mail, nenhuma linha de log. Em segundo plano
# eles não mexem no tempo de resposta. Ainda dá para encher o global com 5
# contas REAIS × 6 pedidos — mas aí é preciso saber os e-mails, e o log avisa.
#
# Na requisição sobra só um teto de tarefas NO AR ao mesmo tempo
# (`_ESQUECI_EM_VOO_MAX`), igual para qualquer e-mail: é o que segura quantas
# threads um script anônimo abre. A tarefa de e-mail inventado termina em
# milissegundos, então encher esse teto exige uma enxurrada contínua.
#
# O teto por conta é o dobro do usual: uma pessoa de verdade pede de novo por
# ter fechado a aba, e ela não pode pagar pelo que um atacante fez.
_ESQUECI_POR_EMAIL = 6
_ESQUECI_TOTAL = 30
_ESQUECI_JANELA_S = 3600
_ESQUECI_EM_VOO_MAX = 8
_esqueci_trava = threading.Lock()
_esqueci_por_email: "dict[int, deque]" = {}
_esqueci_avisado: "dict[object, float]" = {}
_esqueci_banco: "str | None" = None
_esqueci_em_voo = 0


def _esqueci_mesmo_banco() -> None:
    """Zera o estado se o banco mudou (chamar com `_esqueci_trava`).

    O estado é do BANCO em uso: cada teste usa um banco próprio em tmp. Em
    produção o caminho é um só e isto nunca dispara; sem isso, a soma de pedidos
    de toda a suíte passaria do teto e os testes do fim veriam um "esqueci" mudo.
    """
    global _esqueci_banco, _esqueci_em_voo
    caminho = db.db_path()
    if caminho != _esqueci_banco:
        _esqueci_banco = caminho
        _esqueci_por_email.clear()
        _esqueci_avisado.clear()
        _esqueci_em_voo = 0


def _esqueci_vaga() -> bool:
    """Reserva uma vaga de tarefa no ar. Não depende de o e-mail existir."""
    global _esqueci_em_voo
    with _esqueci_trava:
        _esqueci_mesmo_banco()
        if _esqueci_em_voo >= _ESQUECI_EM_VOO_MAX:
            return False
        _esqueci_em_voo += 1
        return True


def _esqueci_soltar() -> None:
    global _esqueci_em_voo
    with _esqueci_trava:
        _esqueci_em_voo = max(0, _esqueci_em_voo - 1)


def _esqueci_pode(usuario_id: int) -> "str | None":
    """Conta um envio para esta conta. None = pode; senão, qual teto barrou.

    Chamado só em segundo plano e só para conta que existe e está ativa. As
    chaves são ids de conta, então o dicionário tem no máximo uma por pessoa.
    """
    agora = db.agora()
    with _esqueci_trava:
        _esqueci_mesmo_banco()
        limite = agora - _ESQUECI_JANELA_S
        for chave in list(_esqueci_por_email):
            fila = _esqueci_por_email[chave]
            while fila and fila[0] <= limite:
                fila.popleft()
            if not fila:
                del _esqueci_por_email[chave]
        fila = _esqueci_por_email.get(int(usuario_id))
        if fila is not None and len(fila) >= _ESQUECI_POR_EMAIL:
            return "por_conta"
        # Teto global em CONTAS DIFERENTES na janela (decisão do usuário), não em envios: com
        # envios, quem sabia 5 e-mails reais esgotava o teto (5 × 6) e ninguém mais recebia
        # link. Conta que já recebeu nesta janela não pesa de novo — o teto dela é o de cima.
        if fila is None and len(_esqueci_por_email) >= _ESQUECI_TOTAL:
            return "global"
        _esqueci_por_email.setdefault(int(usuario_id), deque()).append(agora)
        return None


def _esqueci_avisar(chave, texto: str, *args) -> None:
    """log.warning no máximo uma vez por janela para a mesma chave: sob uma
    enxurrada, o aviso diz o que está acontecendo sem afogar o log."""
    agora = db.agora()
    with _esqueci_trava:
        ultimo = _esqueci_avisado.get(chave)
        if ultimo is not None and agora - ultimo < _ESQUECI_JANELA_S:
            return
        _esqueci_avisado[chave] = agora
    log.warning(texto, *args)


def _esqueci_marcar_auditoria(chave) -> bool:
    """True no máximo uma vez por janela para a mesma chave (linha de auditoria)."""
    agora = db.agora()
    with _esqueci_trava:
        ultimo = _esqueci_avisado.get(("auditoria", chave))
        if ultimo is not None and agora - ultimo < _ESQUECI_JANELA_S:
            return False
        _esqueci_avisado[("auditoria", chave)] = agora
    return True


def _esqueci_em_segundo_plano(email: str, ip: "str | None", ua: "str | None") -> None:
    """O "esqueci" de verdade, fora da requisição. Nunca levanta (roda numa thread)."""
    try:
        usuario = usuarios.por_email(email)
        if usuario is None or not usuario.ativo:
            return
        mascarado = email_resend.mascarar(usuario.email)
        barrou = _esqueci_pode(usuario.id)
        if barrou:
            # Conta REAL barrada: nada é enviado, e o log diz — antes o pedido
            # sumia sem rastro nenhum. Sem auditoria: a linha não se apaga por
            # 90 dias, e cada pedido de um script viraria uma.
            if barrou == "por_conta":
                _esqueci_avisar(("conta", usuario.id),
                                "Recuperação de senha pedida por %s: já foram %d pedidos na "
                                "última hora para esta conta; nada enviado.",
                                mascarado, _ESQUECI_POR_EMAIL)
            else:
                _esqueci_avisar("global",
                                "Recuperação de senha pedida por %s NÃO foi enviada: o teto "
                                "global de %d contas por hora foi atingido. Se ninguém da "
                                "equipe pediu tantos links, alguém está pedindo em nome de "
                                "várias contas.", mascarado, _ESQUECI_TOTAL)
                # E uma linha na auditoria por janela (decisão do usuário): o log do servidor
                # ninguém lê, e a equipe sem link de recuperação precisa de um motivo visível.
                if _esqueci_marcar_auditoria("global-auditoria"):
                    auditoria.registrar(
                        "Acesso", f"Recuperação de senha suspensa por uma hora: {_ESQUECI_TOTAL} "
                        "contas diferentes já pediram link nesta janela (possível pedido em massa "
                        "em nome de várias contas)", ip=ip, user_agent=ua)
            return
        # O pedido antes do resultado do envio (que `enviar_recuperacao`
        # registra), para a auditoria ler na ordem em que aconteceu.
        auditoria.registrar("Acesso", "Pediu link de recuperação de senha",
                            ator=usuario, ip=ip, user_agent=ua)
        if not usuario.tem_senha and tokens.tem_link_vivo(usuario.id, "convite"):
            # Convidado que ainda não criou a senha e tem um convite na
            # validade: quem pede quase sempre apagou ou nunca achou o e-mail
            # do convite. Sai o PRÓPRIO convite de novo — um link de
            # recuperação no lugar mataria o convite e a tela de Usuários
            # seguiria dizendo "enviado". O convite novo, se o e-mail sair, mata os
            # anteriores (decisão do usuário, como no GC): o mais novo está na
            # caixa da pessoa. O teto é o PRÓPRIO do "esqueci"
            # (`convites.LIMITE_ESQUECI_POR_HORA`, e nada sai com
            # `LINKS_VIVOS_ESQUECI` convites valendo), separado do teto do
            # botão do admin: senão três pedidos anônimos por hora barravam o
            # "Reenviar convite" da tela e da CLI.
            if not convites.configurado():
                log.info("Recuperação de senha pedida por %s, que tem um convite válido "
                         "pendente; o e-mail não está configurado: nada enviado.", mascarado)
                return
            # convite reenviado pelo "esqueci": o novo, se sair, mata os anteriores (decisão)
            envio = convites.enviar(usuario, por=convites.POR_ESQUECI, manter_anteriores=False)
            if envio.barrado:
                log.info("Recuperação de senha pedida por %s, que tem um convite válido "
                         "pendente: o teto de convites da hora foi atingido; nada enviado.",
                         mascarado)
            return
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
                "`./venv/bin/python -m contas.cli link-recuperacao <e-mail>` (o endereço "
                "completo está em Usuários > Auditoria) e entregue pelo canal de "
                "sempre (vale %d min).",
                mascarado, contas.config().reset_minutos)
    except Exception as exc:                                      # noqa: BLE001
        log.error("esqueci a senha: falha em segundo plano (%s)", type(exc).__name__)


def _esqueci_tarefa(email: str, ip: "str | None", ua: "str | None") -> None:
    try:
        _esqueci_em_segundo_plano(email, ip, ua)
    finally:
        _esqueci_soltar()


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
    # conta, os tetos de envio, o envio, o log e a linha de auditoria. Gravar a
    # auditoria AQUI só para conta existente custava milissegundos a mais que se
    # medem pela rede com amostras repetidas — o oráculo que a resposta igual
    # existe para fechar. O pedido faz o mesmo trabalho para qualquer e-mail:
    # validar, reservar uma vaga de tarefa no ar e, se houver, disparar.
    if _esqueci_vaga():
        ip, ua = ip_de(request), _ua(request)
        try:
            convites.disparar(lambda: _esqueci_tarefa(email, ip, ua))
        except Exception as exc:                                  # noqa: BLE001
            _esqueci_soltar()
            log.error("esqueci a senha: não deu para disparar a tarefa (%s)",
                      type(exc).__name__)
    else:
        _esqueci_avisar("em_voo", "Pedidos de recuperação de senha chegando mais rápido do "
                        "que o servidor despacha (%d no ar); os excedentes foram ignorados.",
                        _ESQUECI_EM_VOO_MAX)

    return JSONResponse({"ok": True, "minutos": contas.config().reset_minutos})


@router.post("/api/auth/redefinir")
def api_redefinir(request: Request, corpo: "_Redefinir | None" = None):
    corpo = corpo or _Redefinir()
    # Uma chamada só, porque conferir a senha e gastar o link são uma operação
    # só: a senha é validada ANTES de queimar o link (senha curta não pode
    # custar o link), e a troca derruba todas as sessões — se o pedido veio de
    # um acesso indevido, sessões antigas vivas não adiantariam nada. Não loga
    # sozinho: entrar continua exigindo e-mail, senha e o segundo fator.
    # o token vem do cookie da aba que chegou pelo link (ou, links antigos, no corpo)
    token = corpo.token
    if not token:
        token, aba_hash = _ler_cookie_link(request)
        if not token:
            # sem token nenhum: o link do e-mail provavelmente CONTINUA valendo (cookie expirou,
            # foi bloqueado, outro perfil) — a tela pede para abrir o link de novo, não um novo
            raise ContaErro(_SEM_LINK, 400, sem_link=True)
        if not aba_hash or not corpo.aba or not hmac.compare_digest(sessoes.sha(corpo.aba)[:32], aba_hash):
            raise ContaErro(_LINK_EM_OUTRA_ABA, 400, sem_link=True)
    usuario_id = tokens.redefinir_com_token(token, corpo.senha,
                                            ip=ip_de(request), user_agent=_ua(request))
    if not usuario_id:
        erro = _erro(ContaErro("Link inválido ou expirado. Peça um novo.", 400))
        apagar_cookie_link(erro)                                  # link morto: o cookie sai junto
        return erro
    resp = JSONResponse({"ok": True})
    apagar_cookie_link(resp)                                      # link gasto: o cookie sai junto
    return resp


# ── 7.3 API com sessão ──────────────────────────────────────────────────

@router.post("/api/auth/logout")
def api_logout(request: Request):
    usuario, _sessao = _logado(request)
    sessoes.encerrar(request.cookies.get(COOKIE_SESSAO), "logout")
    auditoria.registrar("Acesso", "Saiu do sistema", ator=usuario,
                        ip=ip_de(request), user_agent=_ua(request))
    resp = JSONResponse({"ok": True})
    apagar_cookies(resp)
    apagar_cookie_link(resp)
    return resp


@router.get("/api/auth/csrf")
def api_csrf(request: Request):
    """Token CSRF novo para a sessão atual.

    O embrulho de `fetch` do common.js chama isto uma vez quando recebe 403 de
    CSRF (cookie apagado à mão, aba aberta de antes de um deploy) e repete a
    requisição. GET de propósito: é a única forma de pedir um token sem já ter
    um. Quem não está logado recebe 401 do middleware.

    Só para pedido da PRÓPRIA origem (`Sec-Fetch-Site: same-origin`). É o único
    GET que muda estado de segurança — a renovação invalida o token anterior na
    hora —, e o cookie Lax vai junto numa navegação de topo vinda de outro site:
    um link ou `window.open` para cá trocava o token da vítima. O atacante não
    lê o token novo, mas também não tem por que poder mexer nele. Navegador sem
    Sec-Fetch (muito antigo) não manda o cabeçalho e continua sendo atendido.
    """
    site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if site and site != "same-origin":
        raise ContaErro("Requisição inválida (CSRF). Recarregue a página.", 403)
    _usuario, sessao = _logado(request)
    # Sessão na folga do `girar` (o cookie velho, de um pedido que saiu antes
    # de a troca de senha/2FA chegar ao navegador): NÃO grava cookie. O CSRF
    # dela não vale mais para escrita, e um Set-Cookie aqui podia chegar depois
    # dos cookies novos e apagar o CSRF bom da sessão nova. Sem cookie, o
    # common.js repete com o que o navegador já tem — o par novo, se chegou.
    csrf = None if getattr(sessao, "em_folga", False) else sessoes.renovar_csrf(sessao.token_hash)
    resp = JSONResponse({"ok": True, "renovado": csrf is not None})
    if csrf is not None:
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
    ip, ua = ip_de(request), _ua(request)
    acesso.conferir_senha_atual(usuario, corpo.senha_atual, acao="a troca de senha",
                                ip=ip, user_agent=ua)
    # `sessao_hash`: desativada ou com esta sessão derrubada durante os scrypt,
    # a senha não é gravada (401) — ver `usuarios.definir_senha`.
    usuarios.definir_senha(usuario.id, corpo.senha_nova, sessao_hash=sessao.token_hash)
    # Auditada já: a senha está trocada mesmo que o `girar` abaixo recuse
    # (sessão derrubada entre a gravação e ele).
    auditoria.registrar("Conta", "Trocou a própria senha", ator=usuario,
                        ip=ip, user_agent=ua)
    # Todas as sessões caem — as OUTRAS e o token desta também —, e quem pediu
    # segue logado com um token novo (`sessoes.girar`). Trocar a senha é, quase
    # sempre, reação a uma suspeita: a sessão aberta por quem sabia a senha
    # antiga, ou uma cópia do cookie desta, anularia a troca.
    token, csrf = sessoes.girar(usuario.id, motivo="senha", ip=ip, user_agent=ua,
                                token_atual_hash=sessao.token_hash)
    resp = JSONResponse({"ok": True})
    definir_cookies(resp, token, csrf, request)
    return resp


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
def api_2fa_iniciar(request: Request, corpo: "_SenhaECodigo | None" = None):
    """Gera o segredo e devolve o QR. Ainda NÃO liga o 2FA.

    Pede a senha também na primeira ativação (lição do GC): sem isso, um cookie
    roubado chamava iniciar + confirmar, cadastrava o PRÓPRIO aplicativo, e a
    confirmação derrubava as outras sessões — inclusive a do dono.
    """
    corpo = corpo or _SenhaECodigo()
    usuario, _sessao = _logado(request)
    acesso.conferir_senha_atual(usuario, corpo.senha,
                                acao="o cadastro da verificação em duas etapas",
                                ip=ip_de(request), user_agent=_ua(request))
    # "Trocar de aparelho" (2FA já ativo): também um código do aparelho atual/recuperação
    acesso.conferir_segundo_fator(usuario, corpo.codigo,
                                  acao="a troca de aparelho da verificação em duas etapas",
                                  ip=ip_de(request), user_agent=_ua(request))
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
    ip, ua = ip_de(request), _ua(request)
    # O código errado conta na MESMA trava por e-mail do login. Sem isso esta
    # rota aceitava chutes sem limite (2000 em 1,5 s): quem tem só a sessão e o
    # CSRF — sem a senha, que `iniciar` exige — não abre um cadastro, mas
    # chutava o que a dona deixou pendente ("Ativar" ou "Trocar de aparelho"
    # sem terminar). Acertando, ligava o 2FA com o aplicativo DELA, levava os
    # códigos de recuperação e derrubava as outras sessões. A falha entra antes
    # de conferir (`tentativas.reservar`), para pedidos em paralelo não
    # passarem todos pela trava.
    if not _fresco(usuario).totp_pendente:
        # Nada em cadastro (clique duplo depois de confirmar, aba velha): não há
        # o que chutar, então não conta na trava.
        raise ContaErro("Código inválido. Confira o horário do telefone e tente "
                        "o próximo código.", 400)
    provisoria = tentativas.reservar(usuario.email)
    if provisoria is None:
        raise acesso._erro_trava(usuario.email)
    if not dois_fatores.confirmar(usuario.id, corpo.codigo):
        auditoria.registrar("Acesso", "Código incorreto ao ativar a verificação em duas etapas",
                            ator=usuario, alvo_id=usuario.id, ip=ip, user_agent=ua)
        tentativas.purgar_se_preciso()
        raise ContaErro("Código inválido. Confira o horário do telefone e tente "
                        "o próximo código.", 400)
    tentativas.anular(provisoria)
    codigos = dois_fatores.gerar_codigos(usuario.id)
    auditoria.registrar("Conta", "Ativou a verificação em duas etapas",
                        ator=usuario, ip=ip, user_agent=ua)
    # Todas as sessões caem — as OUTRAS e o token desta também — e quem pediu
    # segue logado com um token novo (`sessoes.girar`). Ligar o segundo fator
    # é, quase sempre, reação a uma suspeita: deixar viva a sessão de quem
    # entrou só com a senha, ou uma cópia do cookie desta, anularia o que
    # acabou de ser ligado.
    token, csrf = sessoes.girar(usuario.id, motivo="2fa", ip=ip, user_agent=ua,
                                token_atual_hash=sessao.token_hash)
    resp = JSONResponse({"ok": True, "codigos_recuperacao": codigos,
                         "seguranca": dois_fatores.estado(_fresco(usuario))})
    definir_cookies(resp, token, csrf, request)
    return resp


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
def api_2fa_desligar(request: Request, corpo: "_SenhaECodigo | None" = None):
    corpo = corpo or _SenhaECodigo()
    usuario, _sessao = _logado(request)
    acesso.conferir_senha_atual(usuario, corpo.senha,
                                acao="o desligamento da verificação em duas etapas",
                                ip=ip_de(request), user_agent=_ua(request))
    acesso.conferir_segundo_fator(usuario, corpo.codigo,
                                  acao="o desligamento da verificação em duas etapas",
                                  ip=ip_de(request), user_agent=_ua(request))
    dois_fatores.desligar(usuario.id)
    auditoria.registrar("Conta", "Desativou a verificação em duas etapas",
                        ator=usuario, ip=ip_de(request), user_agent=_ua(request))
    return JSONResponse({"ok": True,
                         "seguranca": dois_fatores.estado(_fresco(usuario))})


@router.post("/api/conta/2fa/recuperacao")
def api_2fa_recuperacao(request: Request, corpo: "_SenhaECodigo | None" = None):
    """Gera códigos novos. Os anteriores deixam de valer no mesmo instante.

    Pede também o segundo fator (revisão, volta 2): só com a senha, quem tem a sessão e a
    senha gerava códigos novos e usava um deles para trocar o aparelho ou desligar o 2FA —
    exatamente o que a exigência de código nessas duas ações quis impedir."""
    corpo = corpo or _SenhaECodigo()
    usuario, _sessao = _logado(request)
    acesso.conferir_senha_atual(usuario, corpo.senha,
                                acao="a geração de novos códigos de recuperação",
                                ip=ip_de(request), user_agent=_ua(request))
    acesso.conferir_segundo_fator(usuario, corpo.codigo,
                                  acao="a geração de novos códigos de recuperação",
                                  ip=ip_de(request), user_agent=_ua(request), so_aplicativo=True)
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
    # `incerto`: o Resend não confirmou nem recusou. A tela não pode dizer "não
    # saiu" (a pílula diz "enviado" e o link vale); mostra a dúvida como aviso.
    return {"ok": bool(envio.ok), "mensagem": envio.mensagem,
            "barrado": bool(getattr(envio, "barrado", False)),
            "incerto": bool(getattr(envio, "incerto", False))}


def _convidar(alvo, admin) -> dict:
    if not convites.configurado():
        # Mesma frase de `convites.NAO_CONFIGURADO`: diz o caminho do terminal.
        return {"ok": False, "mensagem": convites.NAO_CONFIGURADO, "barrado": False,
                "incerto": False}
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
        # D1: o aviso antes de rebaixar/desativar diz quantas chaves vão ser revogadas
        item["chaves_api_ativas"] = usuarios.chaves_api_ativas(u.id) if u.is_admin else 0
        item["ex_admin_recente"] = (not u.is_admin) and usuarios.foi_admin_ha_pouco(u.id)
        saida.append(item)
    return JSONResponse({"usuarios": saida,
                         "modulos": modulos.catalogo_publico(),
                         "email_configurado": bool(convites.configurado()),
                         "admin_exige_2fa": bool(contas.config().dois_fatores_admin),
                         "eu": admin.id})


@router.post("/api/contas/admin/usuarios")
def api_admin_criar(request: Request, corpo: "_NovoUsuario | None" = None):
    corpo = corpo or _NovoUsuario()
    admin, _sessao = _admin(request)
    # Conta nasce SEM senha: quem define é a própria pessoa, pelo link do
    # convite. O admin nunca conhece a senha de ninguém.
    if corpo.is_admin:
        # Decisão do usuário: criar um administrador pede a senha de quem cria (um cookie de
        # admin roubado não pode, sozinho, criar um admin para o próprio invasor).
        acesso.conferir_senha_atual(admin, corpo.senha,
                                    acao=f"a criação do administrador {corpo.email[:120]}",
                                    ip=ip_de(request), user_agent=_ua(request))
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
    alvo = _alvo(usuario_id)
    muda_papel = corpo.is_admin is not None and bool(corpo.is_admin) != alvo.is_admin
    desativa_admin = corpo.ativo is False and alvo.is_admin and alvo.ativo
    # reativar um admin devolve o papel de admin a quem estava fora: é promover por outro nome
    reativa_admin = corpo.ativo is True and alvo.is_admin and not alvo.ativo
    if muda_papel or desativa_admin or reativa_admin:
        # Decisão do usuário: mudar quem é administrador ou desativar um administrador pede a
        # senha de quem faz (derrubar os outros admins num clique não pode bastar um cookie).
        acao = ("a desativação do administrador " if desativa_admin and not muda_papel
                else "a reativação do administrador " if reativa_admin and not muda_papel
                else "a mudança de papel de ") + alvo.email
        acesso.conferir_senha_atual(admin, corpo.senha, acao=acao,
                                    ip=ip_de(request), user_agent=_ua(request))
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


_MSG_2FA_DE_ADMIN = ("A verificação em duas etapas de um administrador (ou de quem deixou de ser "
                     "há menos de 30 dias) não sai por esta tela. "
                     "A própria pessoa desliga em Minha conta; se ela perdeu o telefone, use o "
                     "terminal: ./venv/bin/python -m contas.cli desligar-2fa {email}")


@router.post("/api/contas/admin/usuarios/{usuario_id}/2fa/desligar")
def api_admin_2fa_desligar(request: Request, usuario_id: int,
                           corpo: "_Senha | None" = None):
    corpo = corpo or _Senha()
    admin, _sessao = _admin(request)
    alvo = _alvo(usuario_id)
    # Quem deixou de ser admin há pouco conta como admin: senão rebaixar → desligar → promover
    # de novo tirava o 2FA de outro administrador em três cliques.
    if alvo.is_admin or usuarios.foi_admin_ha_pouco(alvo.id):
        # Como no GC, ninguém mexe no 2FA de um administrador pela tela: uma
        # sessão de admin comprometida (com a senha) tiraria o segundo fator
        # dos OUTROS admins num clique. O próprio desliga em Minha conta; o
        # resgate de um admin que perdeu o telefone é pelo terminal.
        # entre aspas: a frase é para colar no terminal, e o e-mail aceita `;` e `$`
        raise ContaErro(_MSG_2FA_DE_ADMIN.format(email=shlex.quote(alvo.email)), 400)
    # A senha é a DO ADMIN: desligar o segundo fator de alguém tira a proteção
    # inteira daquela conta, e uma sessão de admin esquecida aberta não pode
    # bastar para isso. Erro aqui conta na trava do próprio admin.
    acesso.conferir_senha_atual(admin, corpo.senha,
                                acao=f"o desligamento do 2FA de {alvo.email}",
                                ip=ip_de(request), user_agent=_ua(request))
    dois_fatores.desligar(alvo.id)
    # Resgate, como o `desligar-2fa` da CLI: quem perdeu o telefone costuma ter
    # se trancado errando códigos (que contam na trava do e-mail). Sem isto o
    # admin resgatava e a pessoa seguia levando 429 "procure o administrador".
    tentativas.soltar(alvo.email)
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
