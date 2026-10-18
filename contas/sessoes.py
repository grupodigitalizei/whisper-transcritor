"""Sessões no servidor e o token CSRF de cada uma.

**O banco guarda o HASH do token, nunca o token.** O cookie leva o valor
original; a tabela guarda `sha256(valor)`. Quem ler o banco — um backup, um
dump, um SELECT esquecido num log — não consegue se passar por ninguém (GC
security.py). sha256 sem sal basta aqui (ao contrário da senha): o token tem
32 bytes de CSPRNG, não há dicionário que o adivinhe.

O CSRF é um *synchronizer token*: um valor por sessão, também guardado como
hash. O cookie `wt_csrf` só serve para o JS ler o valor e copiá-lo no
cabeçalho `X-WT-CSRF`; quem decide é a comparação com o hash da sessão. É mais
forte que o double-submit puro do GC, que confia em que ninguém consiga
plantar um cookie no domínio.

Sessão NÃO é presa ao IP: atrás do Tailscale Funnel toda requisição chega
como 127.0.0.1, e a checagem passaria sempre — dando a impressão de uma
proteção que não existe (o mesmo engano que o GC documenta em `ip_cliente`).
O IP fica gravado só para a pessoa reconhecer o aparelho na lista.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

from . import ContaErro, config, db
from .usuarios import Usuario, de_linha

_TOKEN_MAX = 200
_UA_MAX = 300
_IP_MAX = 100
# Atualizar `visto_em` a cada requisição seria uma escrita (com o lock de
# escrita do processo) por request. Uma vez por minuto basta para a lista de
# sessões dizer "último uso".
_VISTO_INTERVALO_S = 60
_PURGA_DIAS = 7
_ID_RE = re.compile(r"^[0-9a-f]{16}$")


@dataclass(frozen=True)
class Sessao:
    token_hash: str
    usuario: Usuario
    csrf_hash: str
    criado_em: float
    expira_em: float
    visto_em: float

    @property
    def id(self) -> str:
        """Identifica a sessão na tela sem expor nada útil: 16 hex do hash
        não reconstroem o hash, muito menos o token."""
        return self.token_hash[:16]


def sha(valor: str) -> str:
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()


def _token_ok(token) -> bool:
    return isinstance(token, str) and 0 < len(token) <= _TOKEN_MAX


def abrir(usuario_id: int, *, ip: str | None = None,
          user_agent: str | None = None) -> tuple[str, str]:
    """Cria a sessão. Devolve (token, csrf) — os valores que vão nos cookies."""
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    agora = db.agora()
    expira = agora + config().sessao_dias * 86400
    try:
        with db.write() as c:
            c.execute(
                "INSERT INTO sessoes (token_hash, usuario_id, csrf_hash, criado_em, expira_em, visto_em,"
                " ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sha(token), usuario_id, sha(csrf), agora, expira, agora,
                 (str(ip)[:_IP_MAX] if ip else None),
                 (str(user_agent)[:_UA_MAX] if user_agent else None)))
    except Exception as exc:
        # FK: a conta sumiu entre a senha e a sessão (removida no meio do login).
        if "FOREIGN KEY" in str(exc).upper():
            raise ContaErro("Conta não encontrada.", 404) from None
        raise
    return token, csrf


def validar(token: str | None) -> Sessao | None:
    """A sessão deste token, ou None.

    Token vazio, não-texto ou maior que 200 caracteres volta None SEM abrir o
    banco: o middleware chama isto em toda requisição, inclusive as anônimas,
    e um cookie de megabytes não pode virar um sha256 + consulta por request.
    """
    if not _token_ok(token):
        return None
    th = sha(token)
    agora = db.agora()
    with db.read() as c:
        linha = c.execute(
            "SELECT s.token_hash AS s_token_hash, s.csrf_hash AS s_csrf_hash,"
            " s.criado_em AS s_criado_em, s.expira_em AS s_expira_em, s.visto_em AS s_visto_em,"
            " u.* FROM sessoes s JOIN usuarios u ON u.id = s.usuario_id"
            " WHERE s.token_hash = ? AND s.revogado_em IS NULL AND s.expira_em > ? AND u.ativo = 1",
            (th, agora)).fetchone()
    if linha is None:
        return None
    visto = linha["s_visto_em"]
    if agora - visto >= _VISTO_INTERVALO_S:
        with db.write() as c:
            c.execute("UPDATE sessoes SET visto_em = ? WHERE token_hash = ?", (agora, th))
        visto = agora
    return Sessao(token_hash=linha["s_token_hash"], usuario=de_linha(linha),
                  csrf_hash=linha["s_csrf_hash"], criado_em=linha["s_criado_em"],
                  expira_em=linha["s_expira_em"], visto_em=visto)


def csrf_confere(sessao: Sessao, enviado: str | None) -> bool:
    """O cabeçalho bate com o CSRF da sessão?

    O sha vem ANTES de comparar: `compare_digest` com texto não-ASCII levanta
    TypeError, e o cabeçalho é texto que o atacante escolhe — um estouro aqui
    seria 500 no lugar de 403. Os dois lados viram 64 hex, sempre ASCII.
    """
    if sessao is None or not _token_ok(enviado):
        return False
    try:
        calculado = sha(enviado)
    except UnicodeError:      # surrogate solto: não é um CSRF que nós emitimos
        return False
    return hmac.compare_digest(calculado.encode(), str(sessao.csrf_hash).encode())


def renovar_csrf(token_hash: str) -> str:
    """CSRF novo para a sessão; grava o hash e devolve o valor em claro (para o cookie)."""
    csrf = secrets.token_urlsafe(24)
    with db.write() as c:
        c.execute("UPDATE sessoes SET csrf_hash = ? WHERE token_hash = ? AND revogado_em IS NULL",
                  (sha(csrf), token_hash))
    return csrf


def encerrar(token: str | None, motivo: str = "logout") -> None:
    if not _token_ok(token):
        return
    with db.write() as c:
        c.execute("UPDATE sessoes SET revogado_em = ?, motivo_revogacao = ?"
                  " WHERE token_hash = ? AND revogado_em IS NULL", (db.agora(), motivo, sha(token)))


def encerrar_por_id(usuario_id: int, sessao_id: str, motivo: str = "manual") -> bool:
    """Encerra UMA sessão da pessoa pelo id curto da tela. False = não achou.

    O `usuario_id` no WHERE é o que impede alguém de derrubar sessão alheia
    mandando o id dela.
    """
    if not isinstance(sessao_id, str) or not _ID_RE.match(sessao_id):
        return False
    agora = db.agora()
    with db.write() as c:
        n = c.execute(
            "UPDATE sessoes SET revogado_em = ?, motivo_revogacao = ?"
            " WHERE usuario_id = ? AND substr(token_hash, 1, 16) = ?"
            " AND revogado_em IS NULL AND expira_em > ?",
            (agora, motivo, usuario_id, sessao_id, agora)).rowcount
    return n > 0


def encerrar_todas(usuario_id: int, *, exceto_token_hash: str | None = None,
                   motivo: str = "manual") -> int:
    """Derruba todas as sessões ativas da pessoa; devolve quantas caíram.

    `exceto_token_hash` poupa a sessão de onde o pedido veio: quem acabou de
    reforçar a própria conta (senha nova, 2FA) não deve ser expulso por isso
    (GC revogar_outras_sessoes).
    """
    agora = db.agora()
    sql = ("UPDATE sessoes SET revogado_em = ?, motivo_revogacao = ?"
           " WHERE usuario_id = ? AND revogado_em IS NULL AND expira_em > ?")
    args: list = [agora, motivo, usuario_id, agora]
    if exceto_token_hash:
        sql += " AND token_hash <> ?"
        args.append(exceto_token_hash)
    with db.write() as c:
        return c.execute(sql, args).rowcount


def listar(usuario_id: int) -> list[dict]:
    """Sessões ativas da pessoa, a mais recente primeiro."""
    with db.read() as c:
        linhas = c.execute(
            "SELECT token_hash, criado_em, visto_em, expira_em, ip, user_agent FROM sessoes"
            " WHERE usuario_id = ? AND revogado_em IS NULL AND expira_em > ?"
            " ORDER BY criado_em DESC", (usuario_id, db.agora())).fetchall()
    return [{"id": r["token_hash"][:16], "criado_em": r["criado_em"], "visto_em": r["visto_em"],
             "expira_em": r["expira_em"], "ip": r["ip"], "user_agent": r["user_agent"]}
            for r in linhas]


def contar_ativas(usuario_id: int | None = None) -> int:
    sql = "SELECT COUNT(*) FROM sessoes WHERE revogado_em IS NULL AND expira_em > ?"
    args: list = [db.agora()]
    if usuario_id is not None:
        sql += " AND usuario_id = ?"
        args.append(usuario_id)
    with db.read() as c:
        return int(c.execute(sql, args).fetchone()[0])


def purgar() -> int:
    """Sessão revogada ou expirada sai da tabela depois de 7 dias. O que
    interessa dela (entrou, saiu) já está na auditoria."""
    corte = db.agora() - _PURGA_DIAS * 86400
    with db.write() as c:
        return c.execute("DELETE FROM sessoes WHERE (revogado_em IS NOT NULL AND revogado_em < ?)"
                         " OR expira_em < ?", (corte, corte)).rowcount
