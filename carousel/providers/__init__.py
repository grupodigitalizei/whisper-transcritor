"""Provedores de IA dos carrosséis (texto, imagem, transcrição) — interface comum.

Todos usam `requests` puro (exceto Anthropic, via SDK), com timeout, 1 nova tentativa em
429/5xx/erro de rede e sessão injetável (`session=`) para testes. Mensagens de erro em PT-BR,
nunca com a chave.
"""
from __future__ import annotations

import time

import requests

RETRY_STATUS = frozenset({429, 500, 502, 503, 504, 529})
RETRY_WAIT = 2.0


class NetworkError(Exception):
    """Falha de rede/tempo esgotado depois da nova tentativa."""


def request(session, method: str, url: str, *, timeout: float = 60, retries: int = 1,
            sleep=time.sleep, wait: float = RETRY_WAIT, rewind=None, **kw):
    """Faz a chamada com `retries` novas tentativas em 429/5xx/rede. Devolve a última resposta.

    `rewind`: arquivo aberto enviado no corpo — volta ao início antes de cada tentativa.
    Nunca repassa str(exceção) da rede (pode carregar URL/cabeçalhos)."""
    sess = session if session is not None else requests
    ultimo = None
    for tentativa in range(retries + 1):
        if rewind is not None:
            rewind.seek(0)
        try:
            resp = sess.request(method, url, timeout=timeout, **kw)
        except requests.RequestException as e:
            ultimo = NetworkError(type(e).__name__)
            if tentativa < retries:
                sleep(wait)
                continue
            raise ultimo from None
        if getattr(resp, "status_code", 0) in RETRY_STATUS and tentativa < retries:
            sleep(wait)
            continue
        return resp
    raise ultimo or NetworkError("sem resposta")  # pragma: no cover


def json_of(resp) -> dict | list | None:
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return None


def error_detail(resp, limite: int = 200) -> str:
    """Trecho curto da mensagem de erro do provedor (sem cabeçalhos)."""
    d = json_of(resp)
    msg = ""
    if isinstance(d, dict):
        err = d.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("status") or ""
        elif isinstance(err, str):
            msg = err
        msg = msg or d.get("message") or d.get("detail") or d.get("err_msg") or ""
    return str(msg)[:limite]


def elapsed_ms(t0: float) -> int:
    return int(round((time.monotonic() - t0) * 1000))
