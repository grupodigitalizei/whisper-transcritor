"""Registro de auditoria: quem fez o quê, e quando. Somente inserção.

A garantia de "somente inserção" mora no BANCO, não aqui: os triggers da
migração 1 recusam UPDATE sempre e DELETE de linha com menos de 90 dias. É a
única garantia deste pacote que não depende de o código estar certo — nem um
bug reescreve histórico (GC audit.py, onde o papel do banco nem tem UPDATE).

O que NUNCA entra no texto: token, link de senha, segredo TOTP, senha ou
código. A auditoria é lida por admin na tela e não pode virar o lugar por onde
um passe para a conta vaza.

O nome do ator é CONGELADO na linha: se a pessoa for removida ou trocar de
nome depois, o histórico continua legível ("Maria criou a conta de…" não vira
"7 criou a conta de…"). Por isso também não há FK em `ator_id`.
"""
from __future__ import annotations

import contextvars
import logging
import time

from . import db

log = logging.getLogger("contas.auditoria")

# Fora desta lista não entra: um tipo novo apareceria como filtro fantasma na
# tela de auditoria. Tipo errado é erro de PROGRAMAÇÃO — por isso ValueError,
# que estoura no teste, e não o "segue em frente" da falha de banco.
TIPOS = ("Acesso", "Conta", "Admin")

TEXTO_MAX = 500
_UA_MAX = 300
_IP_MAX = 100
LIMITE_MAX = 500
RETENCAO_DIAS = 90      # o mesmo prazo do trigger auditoria_sem_delete_recente


# IP e navegador da requisição HTTP em curso (o middleware do whisper-app põe
# e tira). Como no GC (audit.record com has_request_context): toda linha gravada
# DENTRO de uma requisição sai com o IP e o user agent dela, mesmo quando quem
# grava (usuarios.criar/atualizar/remover, modulos.definir, convites.enviar)
# não recebeu esses dados. Fora de requisição (CLI, thread do "esqueci") o
# valor é None e nada muda. Valor passado explicitamente vence.
_requisicao: "contextvars.ContextVar[tuple[str | None, str | None] | None]" = \
    contextvars.ContextVar("contas_auditoria_requisicao", default=None)


def na_requisicao(ip: "str | None", user_agent: "str | None"):
    """Marca o IP/UA da requisição em curso. Devolve o token para `fim_da_requisicao`."""
    return _requisicao.set((ip or None, user_agent or None))


def fim_da_requisicao(token) -> None:
    _requisicao.reset(token)


def _nome_do_ator(ator) -> tuple[int | None, str | None]:
    if ator is None:
        return None, None
    # Aceita o Usuario (o caso normal) e, por tolerância, um dict com as mesmas chaves.
    if isinstance(ator, dict):
        aid, nome, email = ator.get("id"), ator.get("nome"), ator.get("email")
    else:
        aid = getattr(ator, "id", None)
        nome = getattr(ator, "nome", None)
        email = getattr(ator, "email", None)
    return aid, (nome or email or None)


def registrar(tipo: str, texto: str, *, ator=None, alvo_id: int | None = None,
              ip: str | None = None, user_agent: str | None = None) -> None:
    """Grava uma linha. Nunca derruba o fluxo de quem chamou.

    Falha de banco (disco cheio, banco travado) é logada só com o NOME da
    exceção — a mensagem do sqlite pode trazer o comando, e o comando traz o
    texto — e o login/troca de senha segue. Perder uma linha de auditoria é
    ruim; derrubar o login por causa dela é pior.

    Não chamar dentro de um `db.write()` aberto por quem chama: a regra de
    transação do pacote é auditar DEPOIS do commit (dentro, o SAVEPOINT de
    db.write a deixaria presa ao destino da transação de fora).
    """
    if tipo not in TIPOS:
        raise ValueError(f"tipo de auditoria desconhecido: {tipo!r}")
    texto = str(texto or "")[:TEXTO_MAX]
    ator_id, ator_nome = _nome_do_ator(ator)
    contexto = _requisicao.get()
    if contexto is not None:
        if ip is None:
            ip = contexto[0]
        if user_agent is None:
            user_agent = contexto[1]
    try:
        with db.write() as c:
            c.execute(
                "INSERT INTO auditoria (em, tipo, texto, ator_id, ator_nome, alvo_id, ip, user_agent)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (db.agora(), tipo, texto, ator_id,
                 (str(ator_nome)[:200] if ator_nome else None), alvo_id,
                 (str(ip)[:_IP_MAX] if ip else None),
                 (str(user_agent)[:_UA_MAX] if user_agent else None)))
    except Exception as exc:  # noqa: BLE001 — auditoria nunca derruba o fluxo
        log.warning("auditoria não gravou uma linha (%s)", type(exc).__name__)


def listar(limite: int = 100, antes_de: int | None = None) -> list[dict]:
    """Mais novas primeiro. `antes_de` é o id da última linha da página anterior.

    Paginação por id (e não por OFFSET): uma linha nova entrando entre duas
    páginas não faz a seguinte repetir a última linha da anterior.
    """
    try:
        limite = int(limite)
    except (TypeError, ValueError):
        limite = 100
    limite = max(1, min(limite, LIMITE_MAX))
    sql = ("SELECT id, em, tipo, texto, ator_id, ator_nome, alvo_id, ip FROM auditoria")
    args: list = []
    if antes_de is not None:
        try:
            antes_de = int(antes_de)
        except (TypeError, ValueError):
            antes_de = None
    if antes_de is not None:
        sql += " WHERE id < ?"
        args.append(antes_de)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limite)
    with db.read() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def purgar(dias: int = RETENCAO_DIAS) -> int:
    """Retenção: apaga linhas com mais de `dias` (nunca menos de 90).

    O piso de 90 dias não é só política — o trigger recusaria o DELETE inteiro
    se uma linha recente entrasse no corte. O corte também usa o MENOR entre o
    relógio do pacote e o real: o trigger compara com o relógio real, e um
    `db.agora` adiantado (testes) não pode produzir um corte que ele recusa.
    """
    try:
        dias = int(dias)
    except (TypeError, ValueError):
        dias = RETENCAO_DIAS
    dias = max(dias, RETENCAO_DIAS)
    # -60 s: o trigger usa segundos inteiros (strftime('%s')); a folga evita a
    # linha que caia exatamente na fronteira e fizesse o DELETE inteiro abortar.
    corte = min(db.agora(), time.time()) - dias * 86400 - 60
    with db.write() as c:
        n = c.execute("DELETE FROM auditoria WHERE em < ?", (corte,)).rowcount
    if n:
        log.info("auditoria: %d linhas com mais de %d dias removidas", n, dias)
    return n
