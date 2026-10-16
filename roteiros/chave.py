"""Chave da API do Claude própria do módulo Roteiros (o admin coloca na tela do módulo).

Cifrada com o mesmo cofre das Configurações de IA (carousel.secretbox, Fernet) e gravada em
.whisper_data/roteiros/chave.json (0600). Nunca volta para a tela: só "tem chave" e os 4
últimos caracteres. Ordem de uso: a chave do módulo; senão a da Anthropic nas Configurações
de IA (bloco Texto); senão ANTHROPIC_API_KEY.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from carousel import aiconfig, secretbox

from . import db

_FILE = "chave.json"
_lock = threading.Lock()
_FORMATO = re.compile(r"^sk-ant-[A-Za-z0-9_\-]{20,300}$")


class ChaveInvalida(ValueError):
    pass


def _path() -> str:
    return os.path.join(db.base_dir(), _FILE)


def _ler() -> dict:
    try:
        with open(_path(), encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return {}


def propria() -> str | None:
    enc = _ler().get("key_enc")
    return secretbox.decrypt(enc) if enc else None


def efetiva() -> tuple[str | None, str]:
    """(chave, origem): origem é 'modulo', 'configuracoes_ia', 'ambiente' ou ''."""
    k = propria()
    if k:
        return k, "modulo"
    b = aiconfig.get().get("text") or {}
    if b.get("provider") == "anthropic" and b.get("key_enc"):
        k = secretbox.decrypt(b["key_enc"])
        if k:
            return k, "configuracoes_ia"
    k = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if k:
        return k, "ambiente"
    return None, ""


def salvar(chave: str, by: str) -> dict:
    chave = (chave or "").strip()
    if not _FORMATO.match(chave):
        raise ChaveInvalida("Isso não parece uma chave da API do Claude (começa com sk-ant-).")
    with _lock:
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"key_enc": secretbox.encrypt(chave), "by": by, "at": time.time()}, fh)
        os.replace(tmp, _path())
        try:
            os.chmod(_path(), 0o600)
        except OSError:
            pass
    return status()


def remover() -> dict:
    with _lock:
        try:
            os.remove(_path())
        except FileNotFoundError:
            pass
    return status()


def status() -> dict:
    meta = _ler()
    k = propria()
    _, origem = efetiva()
    return {"propria": bool(k), "last4": secretbox.last4(k) if k else None, "at": meta.get("at") if k else None,
            "origem": origem, "disponivel": bool(origem)}


def testar(chave: str | None, model: str) -> dict:
    """Confere a chave sem gastar tokens (models.retrieve). Usa a chave enviada ou a efetiva."""
    from carousel.llm import LLM
    k = (chave or "").strip() or efetiva()[0]
    if not k:
        return {"ok": False, "message": "Nenhuma chave para testar."}
    t0 = time.time()
    try:
        r = LLM(key=k, model=model).test()
    except Exception as e:  # noqa: BLE001 — mensagem já em português e sem a chave
        from carousel.llm import sanitize
        return {"ok": False, "message": sanitize(str(e))[:300].replace(k, "•••")}
    return {"ok": True, "message": "Conexão com o Claude funcionando.", "model": r.get("model"),
            "latency_ms": int((time.time() - t0) * 1000)}
