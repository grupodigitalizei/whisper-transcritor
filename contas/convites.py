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
    enviado   o último envio saiu e o link ainda está na validade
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
from . import auditoria, db, email_modelos, email_resend, tokens, usuarios

log = logging.getLogger("contas.convites")

LIMITE_POR_HORA = 3

NAO_CONFIGURADO = ("O e-mail não está configurado neste servidor. Gere o link pelo terminal: "
                   "python -m contas.cli convite <e-mail>")
TETO = ("Já foram enviados {n} convites para esta pessoa na última hora. "
        "Espere um pouco antes de enviar de novo.")

_ERRO_INTERNO = "Erro interno ao preparar o e-mail."


@dataclass(frozen=True)
class Envio:
    """Resultado de `enviar`. `barrado` = o teto recusou; nada foi tentado."""
    ok: bool
    mensagem: str
    barrado: bool = False
    id: str | None = None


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


def enviar(usuario, *, por: str | None = None, por_nome: str | None = None) -> Envio:
    """Manda o convite (SÍNCRONO) e registra o resultado. NUNCA levanta.

    `usuario`: o `Usuario` convidado. `por`: id de quem pediu (texto) ou "terminal".
    `por_nome`: o nome dele, que aparece no e-mail.

    A ordem importa (GC): confere a configuração ANTES de criar token (sem e-mail
    nenhum token nasce — criar invalidaria o link que o administrador gerou no
    terminal e entregou à mão), reserva a vaga do teto, cria o token, envia, grava.
    """
    try:
        if not configurado():
            return Envio(False, NAO_CONFIGURADO)
        if not reservar(usuario.id, por):
            return Envio(False, TETO.format(n=LIMITE_POR_HORA), barrado=True)
    except Exception as exc:                                     # noqa: BLE001
        log.error("convite: falha ao reservar o envio (%s)", type(exc).__name__)
        return Envio(False, f"O convite não saiu: {_ERRO_INTERNO} Tente de novo mais tarde.")

    try:
        cfg = contas.config()
        token = tokens.criar(usuario.id, tipo="convite")
        exige_2fa = bool(usuario.is_admin and cfg.dois_fatores_admin)
        assunto, html, texto = email_modelos.convite(
            usuario.nome, por_nome or "", tokens.link(token, convite=True),
            cfg.convite_horas, exige_2fa=exige_2fa)
        r = email_resend.enviar(
            usuario.email, assunto, html, texto,
            tags=[{"name": "tipo", "value": "convite"}])
    except Exception as exc:                                     # noqa: BLE001
        # Só o NOME da exceção: a mensagem poderia citar o corpo ou o link.
        log.error("convite: falha ao preparar o e-mail (%s)", type(exc).__name__)
        r = email_resend.Resultado(False, motivo=_ERRO_INTERNO)

    agora = db.agora()
    try:
        with db.write() as c:
            if r.ok:
                c.execute("UPDATE convites SET enviado_em = ?, ultimo_erro = NULL, "
                          "atualizado_em = ? WHERE usuario_id = ?",
                          (agora, agora, usuario.id))
            else:
                c.execute("UPDATE convites SET ultimo_erro = ?, atualizado_em = ? "
                          "WHERE usuario_id = ?",
                          (r.motivo, agora, usuario.id))
    except Exception as exc:                                     # noqa: BLE001
        # O e-mail já saiu (ou não); errar ao anotar só deixa o estado da tela atrasado.
        log.error("convite: falha ao gravar o resultado (%s)", type(exc).__name__)

    if r.ok:
        frase = f"Enviou convite para {usuario.email}"
        mensagem = f"Convite enviado para {usuario.email}."
        log.info("convite enviado para %s (id %s)", email_resend.mascarar(usuario.email), r.id)
    else:
        frase = f"Convite para {usuario.email} não saiu: {r.motivo}"
        mensagem = (f"O convite não saiu: {r.motivo} Nada foi perdido: tente de novo mais "
                    "tarde ou gere o link pelo terminal: python -m contas.cli convite <e-mail>")
        log.warning("convite NÃO saiu para %s: %s", email_resend.mascarar(usuario.email), r.motivo)
    _auditar("Admin", frase, ator=_ator(por), alvo_id=usuario.id)
    return Envio(r.ok, mensagem, id=r.id)


def enviar_recuperacao(usuario) -> None:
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
    """
    try:
        if not configurado():
            log.info("recuperação de senha: e-mail não configurado; gere o link com "
                     "python -m contas.cli link-recuperacao <e-mail>")
            return
        cfg = contas.config()
        token = tokens.criar(usuario.id, tipo="recuperacao")
        assunto, html, texto = email_modelos.recuperacao_de_senha(
            usuario.nome, tokens.link(token), cfg.reset_minutos)
        resultado = email_resend.enviar(
            usuario.email, assunto, html, texto,
            tags=[{"name": "tipo", "value": "recuperacao_de_senha"}])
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


def disparar(tarefa: Callable[[], None]) -> None:
    """Roda `tarefa` em segundo plano (thread daemon).

    É um ponto próprio para os testes trocarem por uma chamada direta: sem isso cada
    teste de envio precisaria esperar uma thread. Daemon porque um e-mail pendente
    não pode segurar o desligamento do servidor (o pior caso é a pessoa pedir de novo).
    """
    threading.Thread(target=tarefa, name="contas-envio", daemon=True).start()
