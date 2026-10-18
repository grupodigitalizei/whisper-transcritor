"""Chaves de API do módulo Roteiros, uma por provedor (o admin coloca na tela do módulo).

Cifradas com o mesmo cofre das Configurações de IA (carousel.secretbox, Fernet) e gravadas em
.whisper_data/roteiros/chave.json (0600). Nunca voltam para a tela: só "tem chave" e os 4
últimos caracteres.

Ordem de uso:
  anthropic      chave do módulo; senão a da Anthropic nas Configurações de IA (bloco Texto);
                 senão ANTHROPIC_API_KEY
  infinitemodel  chave do módulo; senão INFINITEMODEL_API_KEY
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from carousel import aiconfig, secretbox

from . import db, settings

_FILE = "chave.json"
_lock = threading.Lock()
_FORMATOS = {
    "anthropic": (re.compile(r"^sk-ant-[A-Za-z0-9_\-]{20,300}$"),
                  "Isso não parece uma chave da API oficial do Claude (começa com sk-ant-)."),
    "infinitemodel": (re.compile(r"^sk-[A-Za-z0-9_\-]{20,300}$"),
                      "Isso não parece uma chave do Infinite Model (começa com sk-)."),
}
_ENV = {"anthropic": "ANTHROPIC_API_KEY", "infinitemodel": "INFINITEMODEL_API_KEY"}


class ChaveInvalida(ValueError):
    pass


def _path() -> str:
    return os.path.join(db.base_dir(), _FILE)


def _ler() -> dict:
    try:
        with open(_path(), encoding="utf-8") as fh:
            d = json.load(fh) or {}
    except (OSError, ValueError):
        return {}
    if "key_enc" in d and "keys" not in d:      # formato antigo: uma chave só, da Anthropic
        d = {"keys": {"anthropic": {"key_enc": d["key_enc"], "at": d.get("at")}}}
    return d.get("keys") or {}


def _gravar(keys: dict) -> None:
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"keys": keys}, fh)
    os.replace(tmp, _path())
    try:
        os.chmod(_path(), 0o600)
    except OSError:
        pass


def _check_provider(provider: str) -> None:
    if provider not in settings.PROVIDERS:
        raise ChaveInvalida("Provedor desconhecido.")


def propria(provider: str = "anthropic") -> str | None:
    enc = (_ler().get(provider) or {}).get("key_enc")
    return secretbox.decrypt(enc) if enc else None


def efetiva(provider: str | None = None) -> tuple[str | None, str]:
    """(chave, origem) do provedor (o atual, se não informado).
    Origem: 'modulo', 'configuracoes_ia', 'ambiente' ou ''."""
    provider = provider or settings.get()["provider"]
    k = propria(provider)
    if k:
        return k, "modulo"
    if provider == "anthropic":
        b = aiconfig.get().get("text") or {}
        if b.get("provider") == "anthropic" and b.get("key_enc"):
            k = secretbox.decrypt(b["key_enc"])
            if k:
                return k, "configuracoes_ia"
    k = (os.environ.get(_ENV.get(provider, "")) or "").strip()
    if k:
        return k, "ambiente"
    return None, ""


def salvar(provider: str, chave: str, by: str) -> dict:
    _check_provider(provider)
    chave = (chave or "").strip()
    rx, msg = _FORMATOS[provider]
    if not rx.match(chave):
        raise ChaveInvalida(msg)
    with _lock:
        keys = _ler()
        keys[provider] = {"key_enc": secretbox.encrypt(chave), "by": by, "at": time.time()}
        _gravar(keys)
    return status()


def remover(provider: str) -> dict:
    _check_provider(provider)
    with _lock:
        keys = _ler()
        keys.pop(provider, None)
        if keys:
            _gravar(keys)
        else:
            try:
                os.remove(_path())
            except FileNotFoundError:
                pass
    return status()


def _status_de(provider: str, keys: dict) -> dict:
    k = propria(provider)
    _, origem = efetiva(provider)
    return {"propria": bool(k), "last4": secretbox.last4(k) if k else None,
            "at": (keys.get(provider) or {}).get("at") if k else None,
            "origem": origem, "disponivel": bool(origem)}


def status() -> dict:
    """Situação das chaves de todos os provedores; no topo, a do provedor atual."""
    keys = _ler()
    atual = settings.get()["provider"]
    todos = {p: _status_de(p, keys) for p in settings.PROVIDERS}
    return {**todos[atual], "provider": atual, "providers": todos}


def testar(provider: str, chave: str | None, model: str) -> dict:
    """Confere a chave sem gerar texto: lista os modelos do provedor e confere se o modelo existe."""
    _check_provider(provider)
    k = (chave or "").strip() or efetiva(provider)[0]
    if not k:
        return {"ok": False, "message": "Nenhuma chave para testar."}
    import anthropic
    from carousel.llm import LLM, sanitize
    t0 = time.time()
    try:
        c = anthropic.Anthropic(api_key=k, base_url=settings.base_url(provider), timeout=30, max_retries=0)
        ids = [m.id for m in c.models.list(limit=100)]
    except Exception as e:  # noqa: BLE001
        msg = str(LLM._map_error(e)) or type(e).__name__
        return {"ok": False, "message": sanitize(msg)[:300].replace(k, "•••")}
    ms = int((time.time() - t0) * 1000)
    nome = settings.PROVIDERS[provider]["label"]
    if model not in ids:
        return {"ok": False, "latency_ms": ms,
                "message": f"A chave funciona no {nome}, mas o modelo {model} não está liberado nesta conta."}
    return {"ok": True, "message": f"Conexão com o {nome} funcionando.", "model": model, "latency_ms": ms}
