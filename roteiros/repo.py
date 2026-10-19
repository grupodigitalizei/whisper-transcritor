"""SQL dos Roteiros. Tudo o que toca o banco passa por aqui."""
from __future__ import annotations

import json
import time

from . import db

MAX_MESSAGES = 60          # chamadas por conversa (usuário + Claude); evita conversa sem fim
TITLE_MAX = 120


class NotFound(Exception):
    pass


class Invalid(ValueError):
    pass


def _conv(row) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d["form"] = json.loads(d.pop("form_json") or "{}")
    d["web"] = bool(d["web"])
    return d


def _msg(row) -> dict:
    d = dict(row)
    d["content"] = json.loads(d.pop("content_json") or "[]")
    d["usage"] = json.loads(d.pop("usage_json") or "null")
    d["sources"] = json.loads(d.pop("sources_json") or "[]")
    return d


def clean_title(t: str) -> str:
    t = " ".join(str(t or "").split())
    return (t[:TITLE_MAX].rstrip() or "Roteiro sem título")


# ── conversas ──────────────────────────────────────────────────────────────
def create_conversa(owner: str, title: str, form: dict, model: str, effort: str, web: bool) -> int:
    now = time.time()
    with db.write() as c:
        cur = c.execute(
            "INSERT INTO conversas (owner, title, form_json, model, effort, web, state, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, 'idle', ?, ?)",
            (owner, clean_title(title), json.dumps(form, ensure_ascii=False), model, effort,
             1 if web else 0, now, now))
        return int(cur.lastrowid)


def get_conversa(cid: int) -> dict | None:
    with db.read() as c:
        return _conv(c.execute("SELECT * FROM conversas WHERE id = ?", (cid,)).fetchone())


def list_conversas(owner: "str | tuple | None") -> list[dict]:
    """owner=None: todas (admin). Uma tupla lista os de vários donos (a pessoa e os antigos
    "public", da época da senha compartilhada)."""
    sql = ("SELECT c.id, c.owner, c.title, c.model, c.effort, c.web, c.state, c.error, "
           "c.created_at, c.updated_at, (SELECT COUNT(*) FROM mensagens m WHERE m.conversa_id = c.id) "
           "AS n_msgs FROM conversas c")
    args: tuple = ()
    if isinstance(owner, tuple):
        sql += " WHERE c.owner IN (" + ",".join("?" * len(owner)) + ")"
        args = owner
    elif owner is not None:
        sql += " WHERE c.owner = ?"
        args = (owner,)
    sql += " ORDER BY c.updated_at DESC, c.id DESC"
    with db.read() as c:
        out = []
        for r in c.execute(sql, args).fetchall():
            d = dict(r)
            d["web"] = bool(d["web"])
            out.append(d)
        return out


def rename(cid: int, title: str) -> None:
    with db.write() as c:
        cur = c.execute("UPDATE conversas SET title = ?, updated_at = ? WHERE id = ?",
                        (clean_title(title), time.time(), cid))
        if cur.rowcount == 0:
            raise NotFound(cid)


def set_state(cid: int, state: str, *, error: str | None = None, job_id: str | None = None,
              model: str | None = None, effort: str | None = None, web: bool | None = None) -> None:
    if state not in ("idle", "running", "error"):
        raise Invalid(f"estado inválido: {state}")
    sets = ["state = ?", "error = ?", "updated_at = ?"]
    args: list = [state, error, time.time()]
    if job_id is not None or state != "running":
        sets.append("job_id = ?")
        args.append(job_id if state == "running" else None)
    for col, val in (("model", model), ("effort", effort)):
        if val is not None:
            sets.append(f"{col} = ?")
            args.append(val)
    if web is not None:
        sets.append("web = ?")
        args.append(1 if web else 0)
    args.append(cid)
    with db.write() as c:
        c.execute(f"UPDATE conversas SET {', '.join(sets)} WHERE id = ?", args)


def claim(cid: int) -> bool:
    """Marca a conversa como 'running' se ainda não estiver. False se já está gerando."""
    with db.write() as c:
        cur = c.execute("UPDATE conversas SET state = 'running', error = NULL, updated_at = ? "
                        "WHERE id = ? AND state != 'running'", (time.time(), cid))
        return cur.rowcount == 1


def delete_conversa(cid: int) -> None:
    with db.write() as c:
        c.execute("DELETE FROM conversas WHERE id = ?", (cid,))


def reset_stale() -> int:
    """Na partida do app: geração interrompida pelo desligamento vira erro (dá para tentar de novo)."""
    with db.write() as c:
        cur = c.execute("UPDATE conversas SET state = 'error', job_id = NULL, error = ? "
                        "WHERE state = 'running'",
                        ("A geração foi interrompida porque o sistema reiniciou. Tente de novo.",))
        return cur.rowcount


def running_count(owner: str) -> int:
    with db.read() as c:
        return int(c.execute("SELECT COUNT(*) FROM conversas WHERE owner = ? AND state = 'running'",
                             (owner,)).fetchone()[0])


# ── mensagens ──────────────────────────────────────────────────────────────
def add_message(cid: int, role: str, content: list, text: str, *, model: str | None = None,
                effort: str | None = None, stop_reason: str | None = None, usage: dict | None = None,
                sources: list | None = None) -> int:
    if role not in ("user", "assistant"):
        raise Invalid(f"papel inválido: {role}")
    now = time.time()
    with db.write() as c:
        n = c.execute("SELECT COALESCE(MAX(seq), 0) FROM mensagens WHERE conversa_id = ?",
                      (cid,)).fetchone()[0]
        if n >= MAX_MESSAGES:
            raise Invalid("Esta conversa chegou ao limite de mensagens. Comece um roteiro novo.")
        cur = c.execute(
            "INSERT INTO mensagens (conversa_id, seq, role, content_json, text, model, effort, "
            "stop_reason, usage_json, sources_json, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (cid, n + 1, role, json.dumps(content, ensure_ascii=False), text or "", model, effort,
             stop_reason, json.dumps(usage) if usage is not None else None,
             json.dumps(sources or [], ensure_ascii=False), now))
        c.execute("UPDATE conversas SET updated_at = ? WHERE id = ?", (now, cid))
        return int(cur.lastrowid)


def list_messages(cid: int) -> list[dict]:
    with db.read() as c:
        return [_msg(r) for r in c.execute(
            "SELECT * FROM mensagens WHERE conversa_id = ? ORDER BY seq", (cid,)).fetchall()]


def count_messages(cid: int) -> int:
    with db.read() as c:
        return int(c.execute("SELECT COUNT(*) FROM mensagens WHERE conversa_id = ?",
                             (cid,)).fetchone()[0])


def api_history(cid: int) -> list[dict]:
    """A conversa no formato da API, exatamente como foi gravada (sem edição)."""
    return [{"role": m["role"], "content": m["content"]} for m in list_messages(cid)]


def get_message(cid: int, mid: int) -> dict | None:
    with db.read() as c:
        r = c.execute("SELECT * FROM mensagens WHERE conversa_id = ? AND id = ?", (cid, mid)).fetchone()
        return _msg(r) if r else None
