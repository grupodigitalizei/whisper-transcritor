"""O convite por e-mail (a pessoa nova cria a PRÓPRIA senha) e a recuperação de senha
em segundo plano. Porta de gc backend/convites.py e de `api/auth.py::_enviar_recuperacao`.

Quem chama: `POST /api/contas/admin/usuarios` (com `enviar_convite`), `POST
/api/contas/admin/usuarios/{id}/convite`, `POST /api/auth/esqueci` (via `disparar`)
e a CLI (`convite --enviar`, `link-recuperacao --enviar`).

## A regra que organiza o arquivo

**Uma falha de e-mail nunca deixa o cadastro inconsistente.** Criar a pessoa e
mandar o e-mail são coisas com donos diferentes: a primeira é uma escrita no nosso
banco, a segunda é uma chamada de rede a um terceiro que pode estar fora do ar. Por
isso `enviar` roda DEPOIS de a pessoa estar gravada, fora de qualquer transação, e
devolve um `Envio` em vez de levantar exceção.

## O token

É o MESMO de `contas.tokens` (`tipo="convite"`), só com validade maior
(`convite_horas`). Pelo mesmo motivo de lá, o link nunca vai para log, resposta HTTP
nem auditoria — ele só existe em variáveis locais daqui até o corpo do e-mail.

## O estado

Vem da tabela `convites` e é calculado na LEITURA, sem varredor:

    nenhum    nunca foi convidada (ou o envio foi reservado e nem chegou a sair)
    enviado   o último envio saiu (ou PODE ter saído: resposta ambígua do Resend,
              link mantido) e o link ainda está na validade
    expirado  saiu há mais de `convite_horas` e a pessoa não criou a senha
    falhou    o último envio não saiu (a pessoa ficou sem link novo)
    aceito    a pessoa definiu a senha pelo link (`tokens.redefinir_com_token`)

`aceito` vence os outros: quem já entrou não volta a "falhou" por um reenvio que
não saiu.

## O teto

3 envios por pessoa por hora (`LIMITE_POR_HORA`). Envio que FALHA no Resend conta
(gastou uma ida ao provedor, que é o que o teto mede); pedido BARRADO pelo teto não
conta — se contasse, a janela nunca rolaria e o primeiro estouro trancaria a pessoa
para sempre. A reserva é uma instrução SQL só, dentro de `BEGIN IMMEDIATE`
(`reservar`): dois cliques simultâneos não passam os dois pela conferência antes de
algum gravar.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Iterable

import contas
from . import auditoria, db, email_modelos, email_resend, sessoes, tokens, usuarios

log = logging.getLogger("contas.convites")

LIMITE_POR_HORA = 3

# O "esqueci" de um convidado reenvia o próprio convite (ver `_esqueci_em_segundo_plano`
# em rotas.py). Esse pedido é ANÔNIMO — qualquer um que saiba o e-mail — e por isso
# tem um teto PRÓPRIO, em memória, separado do `envios` que o botão do admin e a CLI
# usam: no mesmo teto, 3 pedidos anônimos por hora barravam o "Reenviar convite" do
# admin para sempre. E como esse reenvio não mata os links anteriores
# (`manter_anteriores`), ele também para quando a pessoa já tem
# `LINKS_VIVOS_ESQUECI` convites valendo: a caixa dela já tem esses e-mails.
LIMITE_ESQUECI_POR_HORA = 3
LINKS_VIVOS_ESQUECI = 5
POR_ESQUECI = "esqueci"
_esqueci_trava = threading.Lock()
_esqueci_envios: "dict[tuple[str, int], list[float]]" = {}

NAO_CONFIGURADO = ("O e-mail não está configurado neste servidor. Gere o link pelo terminal: "
                   "./venv/bin/python -m contas.cli convite <e-mail>")
TETO = ("Já foram enviados {n} convites para esta pessoa na última hora. "
        "Espere um pouco antes de enviar de novo.")

_ERRO_INTERNO = "Erro interno ao preparar o e-mail."
CONTA_DESATIVADA = "A conta foi desativada; nenhum link foi criado."


@dataclass(frozen=True)
class Envio:
    """Resultado de `enviar`. `barrado` = o teto recusou; nada foi tentado.

    `incerto` (com ok=False): o Resend não confirmou nem recusou (timeout de
    leitura, conexão caída no meio, 409 de pedido em andamento). O link fica
    valendo e o estado vai para "enviado"; quem mostra o resultado (tela, CLI)
    não pode dizer "não saiu"."""
    ok: bool
    mensagem: str
    barrado: bool = False
    id: str | None = None
    incerto: bool = False


def configurado() -> bool:
    return email_resend.configurado()


# ------------------------------------------------------------------ estado --

def _estado_da_linha(linha, agora: float, convite_horas: int) -> dict:
    if linha is None:
        return {"estado": "nenhum", "enviado_em": None, "tentativas": 0, "ultimo_erro": None}
    enviado = linha["enviado_em"]
    if linha["aceito_em"] is not None:
        nome = "aceito"
    elif linha["ultimo_erro"]:
        nome = "falhou"
    elif enviado is not None:
        nome = "expirado" if agora - float(enviado) > convite_horas * 3600 else "enviado"
    else:
        nome = "nenhum"
    return {
        "estado": nome,
        "enviado_em": float(enviado) if enviado is not None else None,
        "tentativas": int(linha["tentativas"] or 0),
        "ultimo_erro": linha["ultimo_erro"],
    }


_COLUNAS = "usuario_id, enviado_em, tentativas, ultimo_erro, aceito_em"


def estado(usuario_id: int) -> dict:
    """O estado do convite para a tela:
    `{"estado", "enviado_em", "tentativas", "ultimo_erro"}`."""
    with db.read() as c:
        linha = c.execute(f"SELECT {_COLUNAS} FROM convites WHERE usuario_id = ?",
                          (int(usuario_id),)).fetchone()
    return _estado_da_linha(linha, db.agora(), contas.config().convite_horas)


def estados(ids: Iterable[int]) -> dict[int, dict]:
    """`{usuario_id: estado}` para várias pessoas, numa leitura só (a tela de Usuários
    lista todo mundo; uma consulta por linha seria N idas ao banco)."""
    lista = list(dict.fromkeys(int(i) for i in ids))
    if not lista:
        return {}
    linhas: dict[int, object] = {}
    with db.read() as c:
        # Em lotes: o SQLite tem teto de parâmetros por instrução.
        for i in range(0, len(lista), 500):
            lote = lista[i:i + 500]
            marcas = ",".join("?" * len(lote))
            for r in c.execute(f"SELECT {_COLUNAS} FROM convites WHERE usuario_id IN ({marcas})",
                               lote):
                linhas[int(r["usuario_id"])] = r
    agora, horas = db.agora(), contas.config().convite_horas
    return {i: _estado_da_linha(linhas.get(i), agora, horas) for i in lista}


def registrar_entrega_manual(usuario_id: int) -> None:
    """O admin gerou o link de convite no terminal e vai entregá-lo à mão.

    A tela de Usuários lê o estado do convite desta tabela; sem esta linha ela
    seguia em "Sem senha ainda" (ou "falhou", com o motivo de um envio antigo)
    com um convite válido já entregue. Não mexe no teto (`envios`): ele conta
    e-mails, e aqui nenhum saiu.
    """
    agora = db.agora()
    with db.write() as c:
        c.execute(
            """INSERT INTO convites (usuario_id, enviado_em, enviado_por, atualizado_em)
               VALUES (?, ?, 'terminal', ?)
               ON CONFLICT (usuario_id) DO UPDATE
                  SET enviado_em = excluded.enviado_em, ultimo_erro = NULL,
                      enviado_por = 'terminal', atualizado_em = excluded.atualizado_em""",
            (int(usuario_id), agora, agora))


# -------------------------------------------------------------------- teto --

def reservar(usuario_id: int, por: str | None) -> bool:
    """Reserva uma vaga no teto. False = teto atingido (e NADA é gravado).

    Uma instrução só (upsert com `WHERE` no `DO UPDATE` + `RETURNING`): a conferência
    do teto e o registro do envio acontecem juntos, sob a trava de escrita, então
    pedidos simultâneos não passam todos pela conferência antes de qualquer um gravar.
    `envios` guarda os instantes da última hora (JSON); os mais velhos saem a cada
    reserva, então a lista nunca passa de `LIMITE_POR_HORA` itens.
    """
    agora = db.agora()
    corte = agora - 3600
    with db.write() as c:
        linha = c.execute(
            """
            INSERT INTO convites (usuario_id, tentativas, enviado_por, envios, atualizado_em)
            VALUES (:u, 1, :p, json_array(:agora), :agora)
            ON CONFLICT (usuario_id) DO UPDATE
               SET tentativas    = convites.tentativas + 1,
                   enviado_por   = excluded.enviado_por,
                   envios        = (SELECT json_group_array(t) FROM (
                                        SELECT value AS t FROM json_each(convites.envios)
                                         WHERE value > :corte
                                        UNION ALL SELECT :agora)),
                   atualizado_em = :agora
             WHERE (SELECT count(*) FROM json_each(convites.envios)
                     WHERE value > :corte) < :n
            RETURNING usuario_id
            """,
            {"u": int(usuario_id), "p": por, "agora": agora, "corte": corte,
             "n": LIMITE_POR_HORA}).fetchone()
    return linha is not None


def _reservar_esqueci(usuario_id: int) -> bool:
    """Vaga no teto do reenvio pedido pelo "esqueci". False = barrado.

    A chave leva o caminho do banco: cada teste usa um banco próprio, e em
    produção o caminho é um só."""
    agora = db.agora()
    chave = (db.db_path(), int(usuario_id))
    with _esqueci_trava:
        for k in list(_esqueci_envios):
            vivos = [t for t in _esqueci_envios[k] if t > agora - 3600]
            if vivos:
                _esqueci_envios[k] = vivos
            else:
                del _esqueci_envios[k]
        lista = _esqueci_envios.setdefault(chave, [])
        if len(lista) >= LIMITE_ESQUECI_POR_HORA:
            return False
        lista.append(agora)
        return True


# ------------------------------------------------------------------- envio --

def _ator(por: str | None):
    """O `Usuario` de quem pediu, para a auditoria. 'terminal' ou None → sem ator."""
    try:
        return usuarios.obter(int(por)) if por and str(por).isdigit() else None
    except Exception:                                            # noqa: BLE001
        return None


def _auditar(tipo: str, frase: str, *, ator=None, alvo_id: int | None = None) -> None:
    try:
        auditoria.registrar(tipo, frase, ator=ator, alvo_id=alvo_id)
    except Exception as exc:                                     # noqa: BLE001
        log.error("convites: falha ao gravar a auditoria (%s)", type(exc).__name__)


def enviar(usuario, *, por: str | None = None, por_nome: str | None = None,
           manter_anteriores: bool = False) -> Envio:
    """Manda o convite (SÍNCRONO) e registra o resultado. NUNCA levanta.

    `usuario`: o `Usuario` convidado. `por`: id de quem pediu (texto) ou "terminal".
    `por_nome`: o nome dele, que aparece no e-mail.

    A ordem importa (GC): confere a configuração ANTES de criar token (sem e-mail
    nenhum token nasce — criar invalidaria o link que o administrador gerou no
    terminal e entregou à mão), reserva a vaga do teto, cria o token, envia, grava.

    O token novo nasce SEM matar os anteriores e só os mata se o e-mail sair
    (`_enviar_com_token`): com o Resend recusando (chave inválida, cota, 5xx),
    o convite que já estava na caixa da pessoa continua valendo.

    `manter_anteriores=True` (o "esqueci" de um convidado, pedido por qualquer
    anônimo que saiba o e-mail): o convite novo sai SEM matar os anteriores,
    nem quando o e-mail sai — quem pediu não pode derrubar o link que a pessoa
    (ou o admin, à mão) já tem.

    `por="esqueci"` (`POR_ESQUECI`): o teto é o próprio do "esqueci"
    (`_reservar_esqueci`), não o do admin; um envio que falha não marca o
    convite como "falhou" (o anterior continua valendo); e a auditoria diz que
    foi o "esqueci a senha", não um admin.
    """
    pelo_esqueci = por == POR_ESQUECI
    try:
        if not configurado():
            return Envio(False, NAO_CONFIGURADO)
        if pelo_esqueci:
            if (tokens.contar_links_vivos(usuario.id, "convite") >= LINKS_VIVOS_ESQUECI
                    or not _reservar_esqueci(usuario.id)):
                return Envio(False, TETO.format(n=LIMITE_ESQUECI_POR_HORA), barrado=True)
        elif not reservar(usuario.id, por):
            return Envio(False, TETO.format(n=LIMITE_POR_HORA), barrado=True)
    except Exception as exc:                                     # noqa: BLE001
        log.error("convite: falha ao reservar o envio (%s)", type(exc).__name__)
        return Envio(False, f"O convite não saiu: {_ERRO_INTERNO} Tente de novo mais tarde.")

    cfg = contas.config()
    exige_2fa = bool(usuario.is_admin and cfg.dois_fatores_admin)
    r, token_hash = _enviar_com_token_e_hash(
        usuario, "convite", "convite",
        lambda link: email_modelos.convite(usuario.nome, por_nome or "", link,
                                           cfg.convite_horas, exige_2fa=exige_2fa),
        manter_anteriores=manter_anteriores)

    agora = db.agora()
    # Por que o link que acabou de sair já não vale (None = vale). Ver `_por_que_morreu`.
    morto: "str | None" = None
    try:
        with db.write() as c:
            saiu = r.ok or getattr(r, "incerto", False)
            if saiu and not _link_vivo(c, usuario.id, token_hash, agora):
                morto = _por_que_morreu(c, usuario.id, agora)
            if saiu and morto in (None, "substituido"):
                # Incerto (timeout depois de mandar, 409): o link fica valendo
                # e pode estar na caixa da pessoa, então NÃO é "falhou" ("a
                # pessoa ficou sem link novo"). Conta como enviado agora — é
                # daqui que o link vale `convite_horas` —; a dúvida vai na
                # mensagem para o admin e na auditoria.
                # "substituido": outro envio/link mais novo (que vale) matou
                # este no meio; a pessoa tem um convite valendo.
                # Upsert: o reenvio do "esqueci" não passa por `reservar`, e o
                # convite entregue à mão por `tokens.criar` pode não ter linha.
                c.execute("""INSERT INTO convites (usuario_id, enviado_em, enviado_por, atualizado_em)
                             VALUES (?, ?, ?, ?)
                             ON CONFLICT (usuario_id) DO UPDATE
                                SET enviado_em = excluded.enviado_em, ultimo_erro = NULL,
                                    atualizado_em = excluded.atualizado_em""",
                          (usuario.id, agora, por, agora))
            elif not saiu and not pelo_esqueci:
                c.execute("UPDATE convites SET ultimo_erro = ?, atualizado_em = ? "
                          "WHERE usuario_id = ?",
                          (r.motivo, agora, usuario.id))
            # "desativada": a limpeza do desativar já zerou `enviado_em` (gravar
            # "enviado" deixava a tela dizendo "Enviado" para um link que
            # responde "inválido"). "senha": o convite já foi aceito. "sem_link":
            # nada vale; o estado fica como estava.
    except Exception as exc:                                     # noqa: BLE001
        # O e-mail já saiu (ou não); errar ao anotar só deixa o estado da tela atrasado.
        log.error("convite: falha ao gravar o resultado (%s)", type(exc).__name__)

    ok_final = r.ok
    if morto == "desativada":
        ok_final = False
        frase = (f"Convite para {usuario.email} saiu, mas a conta foi desativada durante o "
                 "envio e o link já não vale")
        mensagem = (f"O link enviado para {usuario.email} já não vale: a conta foi desativada "
                    "durante o envio. Depois de reativar, reenvie o convite.")
        log.warning("convite para %s saiu com o link já morto (conta desativada no envio)",
                    email_resend.mascarar(usuario.email))
    elif morto == "senha":
        ok_final = True
        frase = (f"Convite para {usuario.email} saiu, mas a pessoa criou a senha (com um link "
                 "anterior) durante o envio")
        mensagem = (f"{usuario.email} criou a senha com um link anterior enquanto este e-mail "
                    "saía; o convite já foi aceito e não precisa ser reenviado.")
        log.info("convite para %s saiu, mas a conta já tem senha", email_resend.mascarar(usuario.email))
    elif morto == "substituido":
        ok_final = True
        frase = (f"Convite para {usuario.email} saiu, mas um link mais novo o substituiu "
                 "durante o envio")
        mensagem = (f"Convite enviado para {usuario.email}. Outro convite saiu ao mesmo tempo: "
                    "vale o link do e-mail mais recente.")
        log.info("convite para %s substituído por um link mais novo durante o envio",
                 email_resend.mascarar(usuario.email))
    elif morto == "sem_link":
        ok_final = False
        frase = f"Convite para {usuario.email} saiu, mas o link dele já não vale"
        mensagem = (f"O link enviado para {usuario.email} já não vale (outro pedido o "
                    "invalidou durante o envio). Reenvie o convite.")
        log.warning("convite para %s saiu com o link já morto", email_resend.mascarar(usuario.email))
    elif r.ok:
        frase = f"Enviou convite para {usuario.email}"
        mensagem = f"Convite enviado para {usuario.email}."
        log.info("convite enviado para %s (id %s)", email_resend.mascarar(usuario.email), r.id)
    elif getattr(r, "incerto", False):
        frase = f"Convite para {usuario.email} pode não ter saído: {r.motivo}"
        mensagem = (f"Não deu para confirmar o envio do convite: {r.motivo} Se a pessoa "
                    "recebeu, o link funciona; se não chegar em alguns minutos, reenvie — "
                    "os links anteriores continuam valendo.")
    else:
        frase = f"Convite para {usuario.email} não saiu: {r.motivo}"
        mensagem = (f"O convite não saiu: {r.motivo} Nada foi perdido: tente de novo mais "
                    "tarde ou gere o link pelo terminal: ./venv/bin/python -m contas.cli convite <e-mail>")
        log.warning("convite NÃO saiu para %s: %s", email_resend.mascarar(usuario.email), r.motivo)
    if pelo_esqueci:
        # Quem pediu foi um anônimo pela tela de "esqueci a senha": a linha não
        # pode dizer "Admin: Enviou convite" sem ator, como se um admin tivesse
        # mandado. Fica em Acesso, com a própria pessoa como referência.
        _auditar("Acesso", f"{frase} (reenvio pedido pelo \"esqueci a senha\")",
                 ator=usuario, alvo_id=usuario.id)
    else:
        _auditar("Admin", frase, ator=_ator(por), alvo_id=usuario.id)
    if morto is not None:
        return Envio(ok_final, mensagem, id=r.id)
    return Envio(r.ok, mensagem, id=r.id, incerto=bool(getattr(r, "incerto", False)) and not r.ok)


def _por_que_morreu(c, usuario_id: int, agora: float) -> str:
    """O link que acabou de sair morreu durante o envio: por quê?

    Não dá para supor "desativaram a conta": o link também morre por motivos
    normais — outro envio concorrente que voltou primeiro (`tokens.efetivar`),
    a pessoa usando o convite anterior (`redefinir_com_token`), um
    `cli convite` sem --enviar no mesmo instante (`tokens.criar`).

    * "desativada": a conta não está ativa (ou sumiu);
    * "senha": a pessoa já criou a senha (o convite foi aceito);
    * "substituido": há outro link vivo (mais novo) para ela;
    * "sem_link": nenhum link vale.
    """
    u = c.execute("SELECT ativo, senha_hash FROM usuarios WHERE id = ?",
                  (int(usuario_id),)).fetchone()
    if u is None or not u["ativo"]:
        return "desativada"
    aceito = c.execute("SELECT aceito_em FROM convites WHERE usuario_id = ?",
                       (int(usuario_id),)).fetchone()
    if u["senha_hash"] or (aceito is not None and aceito["aceito_em"] is not None):
        return "senha"
    if c.execute("SELECT 1 FROM tokens_senha WHERE usuario_id = ? AND usado_em IS NULL"
                 " AND expira_em > ?", (int(usuario_id), agora)).fetchone():
        return "substituido"
    return "sem_link"


def _link_vivo(c, usuario_id: int, token_hash: "str | None", agora: float) -> bool:
    """O link que acabou de sair ainda vale (conta ativa, token sem uso, no prazo)?"""
    if not token_hash:
        return False
    return c.execute(
        "SELECT 1 FROM tokens_senha t JOIN usuarios u ON u.id = t.usuario_id"
        " WHERE t.token_hash = ? AND t.usuario_id = ? AND t.usado_em IS NULL"
        " AND t.expira_em > ? AND u.ativo = 1",
        (token_hash, int(usuario_id), agora)).fetchone() is not None


def _enviar_com_token(usuario, tipo: str, tag: str, montar, *,
                      manter_anteriores: bool = False) -> "email_resend.Resultado":
    """Cria o token, manda o e-mail e só então decide qual link vale. Nunca levanta.

    O token nasce sem invalidar os anteriores (`tokens.criar(...,
    invalidar_anteriores=False)`). Saiu → `tokens.efetivar` mata os outros (o
    e-mail mais novo é o que a pessoa vai abrir). Não saiu → `tokens.descartar`
    joga fora o novo, que ninguém recebeu, e o link que a pessoa já tinha
    continua valendo. Invalidar antes de enviar, como era, deixava a pessoa sem
    link nenhum sempre que o Resend recusava — e qualquer anônimo, pelo
    "esqueci", matava o link que o admin acabara de entregar à mão.

    Isso vale para o envio que FALHA. Quando o pedido vem de qualquer anônimo
    (o "esqueci", `manter_anteriores=True`), nem o envio que sai mata os
    anteriores: senão quem soubesse o e-mail derrubava, até 6 vezes por hora,
    o link de `cli link-recuperacao` que o admin entregou à mão — justamente
    para quem não está lendo aquela caixa. Os links pendentes morrem sozinhos
    ao vencer, ou todos juntos quando a pessoa usa qualquer um deles
    (`tokens.redefinir_com_token`).

    `montar(link)` devolve (assunto, html, texto).
    """
    return _enviar_com_token_e_hash(usuario, tipo, tag, montar,
                                    manter_anteriores=manter_anteriores)[0]


def _enviar_com_token_e_hash(usuario, tipo: str, tag: str, montar, *,
                             manter_anteriores: bool = False):
    """`_enviar_com_token` que devolve também o sha do token enviado (ou None):
    `enviar` confere, depois do envio, se o link que saiu ainda vale."""
    token = None
    try:
        token = tokens.criar(usuario.id, tipo=tipo, invalidar_anteriores=False)
        assunto, html, texto = montar(tokens.link(token, convite=(tipo == "convite")))
        r = email_resend.enviar(usuario.email, assunto, html, texto,
                                tags=[{"name": "tipo", "value": tag}])
    except tokens.JaTemSenha as e:
        # Criou a senha entre a conferência de quem chamou e o token: nenhum link nasce.
        return email_resend.Resultado(False, motivo=str(e)), None
    except tokens.ContaInativa:
        # Desativada entre a conferência de quem chamou e o token: nenhum
        # link nasceu, nenhum e-mail sai.
        return email_resend.Resultado(False, motivo=CONTA_DESATIVADA), None
    except Exception as exc:                                     # noqa: BLE001
        # Só o NOME da exceção: a mensagem poderia citar o corpo ou o link.
        log.error("%s: falha ao preparar o e-mail (%s)", tipo, type(exc).__name__)
        r = email_resend.Resultado(False, motivo=_ERRO_INTERNO)
    if token is not None:
        try:
            if r.ok:
                if not manter_anteriores:
                    tokens.efetivar(usuario.id, token)
            elif not getattr(r, "incerto", False):
                tokens.descartar(token)
            # Incerto (timeout depois de mandar, 409 de pedido em andamento): o
            # e-mail pode estar na caixa da pessoa com ESTE link. Nem descarta
            # (seria um link morto no e-mail mais novo) nem efetiva (pode não
            # ter saído): os dois valem até vencer.
        except Exception as exc:                                 # noqa: BLE001
            log.error("%s: falha ao acertar os links pendentes (%s)", tipo, type(exc).__name__)
    return r, (sessoes.sha(token) if token is not None else None)


def enviar_recuperacao(usuario, *, manter_anteriores: bool = False) -> None:
    """Cria o token de recuperação, manda o e-mail e REGISTRA o resultado. Nunca levanta.

    Roda fora da requisição (`disparar`): a resposta de `/api/auth/esqueci` é a mesma
    e sai no mesmo tempo para quem tem conta e para quem não tem — o tempo de resposta
    não pode virar oráculo de "este e-mail existe". Duas regras:

    * o link (um passe para a conta) só existe aqui, em variáveis locais: não entra
      em log, nem na auditoria, nem em mensagem de exceção;
    * o que aconteceu vai para a auditoria com uma frase que uma pessoa leia, e uma
      falha de e-mail NÃO muda nada para quem pediu (a tela diz sempre a mesma coisa).

    Sem e-mail configurado, nenhum token nasce (criar mataria o link que o
    administrador pode ter gerado no terminal, sem que ninguém recebesse outro).
    Com e-mail, os links anteriores morrem quando ESTE sai (como no GC e no plano, decisão
    do usuário): dois links vivos dobravam a janela de exposição, e pedir um novo é o jeito
    de matar um que vazou. Quem pede é anônimo, mas o link novo vai para a caixa da dona —
    derrubar o anterior não tira o acesso dela. Se o envio falha, os anteriores ficam.
    """
    try:
        if not configurado():
            log.info("recuperação de senha: e-mail não configurado; gere o link com "
                     "./venv/bin/python -m contas.cli link-recuperacao <e-mail>")
            return
        cfg = contas.config()
        resultado = _enviar_com_token(
            usuario, "recuperacao", "recuperacao_de_senha",
            lambda link: email_modelos.recuperacao_de_senha(usuario.nome, link,
                                                            cfg.reset_minutos),
            manter_anteriores=manter_anteriores)
    except Exception as exc:                                     # noqa: BLE001
        log.error("recuperação de senha: falha ao preparar o e-mail (%s)", type(exc).__name__)
        resultado = email_resend.Resultado(False, motivo=_ERRO_INTERNO)

    try:
        email_mascarado = email_resend.mascarar(usuario.email)
        if resultado.ok:
            frase = "Link de recuperação enviado por e-mail"
            log.info("recuperação de senha: e-mail enviado para %s (id %s)",
                     email_mascarado, resultado.id)
        else:
            frase = f"Link de recuperação não saiu por e-mail: {resultado.motivo}"
            log.warning("recuperação de senha: e-mail NÃO saiu para %s: %s",
                        email_mascarado, resultado.motivo)
        _auditar("Acesso", frase, ator=usuario, alvo_id=usuario.id)
    except Exception as exc:                                     # noqa: BLE001
        log.error("recuperação de senha: falha ao registrar (%s)", type(exc).__name__)


# Aviso de código do 2FA errado depois da senha certa: no máximo 1 por conta por hora.
_avisos_codigo: dict = {}
_avisos_codigo_lock = threading.Lock()
AVISO_CODIGO_INTERVALO_S = 3600


def avisar_codigo_errado(usuario) -> bool:
    """Manda (em segundo plano) o alerta para a dona da conta. False = não mandou (sem
    e-mail configurado ou já avisou na última hora). Nunca levanta."""
    try:
        if not configurado():
            return False
        import time as _t
        agora = _t.time()
        with _avisos_codigo_lock:
            if agora - _avisos_codigo.get(usuario.id, 0) < AVISO_CODIGO_INTERVALO_S:
                return False
            _avisos_codigo[usuario.id] = agora
        quando = _t.strftime("%d/%m/%Y às %H:%M", _t.localtime(agora))
        assunto, html, texto = email_modelos.alerta_codigo_errado(usuario.nome, quando)
        disparar(lambda: email_resend.enviar(usuario.email, assunto, html, texto,
                                             tags=[{"name": "tipo", "value": "alerta_2fa"}]))
        return True
    except Exception as exc:                                     # noqa: BLE001
        log.error("alerta de código errado: %s", type(exc).__name__)
        return False


def disparar(tarefa: Callable[[], None]) -> None:
    """Roda `tarefa` em segundo plano (thread daemon).

    É um ponto próprio para os testes trocarem por uma chamada direta: sem isso cada
    teste de envio precisaria esperar uma thread. Daemon porque um e-mail pendente
    não pode segurar o desligamento do servidor (o pior caso é a pessoa pedir de novo).
    """
    threading.Thread(target=tarefa, name="contas-envio", daemon=True).start()
