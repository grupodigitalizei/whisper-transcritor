"""Texto parcial de cada geração em andamento, em memória, para a tela acompanhar.

A tela consulta a cada segundo; o texto final fica no banco quando a geração termina.
Nada aqui sobrevive a um reinício (a conversa volta como 'erro, tente de novo').
"""
from __future__ import annotations

import threading
import time

_lock = threading.Lock()
_live: dict[int, dict] = {}
MAX_AGE = 3600


def start(cid: int, job_id: str) -> None:
    with _lock:
        _prune()
        _live[cid] = {"job_id": job_id, "text": "", "status": "Pensando…", "state": "running",
                      "error": None, "started": time.time(), "at": time.time()}


def append(cid: int, txt: str) -> None:
    if not txt:
        return
    with _lock:
        d = _live.get(cid)
        if d is not None:
            d["text"] += txt
            d["status"] = "Escrevendo…"
            d["at"] = time.time()


def status(cid: int, msg: str) -> None:
    with _lock:
        d = _live.get(cid)
        if d is not None:
            d["status"] = msg
            d["at"] = time.time()


def finish(cid: int, state: str, error: str | None = None) -> None:
    with _lock:
        d = _live.get(cid)
        if d is not None:
            d["state"] = state
            d["error"] = error
            d["status"] = {"done": "Pronto", "cancelled": "Cancelado"}.get(state, "Erro")
            d["at"] = time.time()


def get(cid: int) -> dict | None:
    with _lock:
        d = _live.get(cid)
        if d is None:
            return None
        out = dict(d)
        out["elapsed"] = round(time.time() - d["started"], 1)
        return out


def drop(cid: int) -> None:
    with _lock:
        _live.pop(cid, None)


def _prune() -> None:
    agora = time.time()
    for k in [k for k, v in _live.items() if v["state"] != "running" and agora - v["at"] > MAX_AGE]:
        _live.pop(k, None)
