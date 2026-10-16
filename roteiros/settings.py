"""Padrões do módulo, definidos pelo admin: modelo, esforço e internet.

A equipe sempre gera com estes valores; o admin pode trocá-los numa mensagem específica.
Só modelos Anthropic: o módulo usa conversa longa, busca do servidor e cache de prompt.
"""
from __future__ import annotations

import json
import os
import threading

from . import db

# id -> capacidades. web: versão das ferramentas de internet; effort: aceita output_config.effort;
# fallback: aceita fallbacks="default"; max_tokens: teto de saída usado com streaming.
MODELS = {
    "claude-opus-5-5": {"label": "Claude Opus 5.5", "effort": True, "fallback": True,
                        "web": "20260209", "max_tokens": 64000},
    "claude-sonnet-5-5": {"label": "Claude Sonnet 5.5", "effort": True, "fallback": True,
                          "web": "20260209", "max_tokens": 64000},
    "claude-haiku-4-5": {"label": "Claude Haiku 4.5", "effort": False, "fallback": False,
                         "web": "basic", "max_tokens": 32000},
}
EFFORTS = {"low": "Baixo", "medium": "Médio", "high": "Alto", "xhigh": "Muito alto", "max": "Máximo"}
DEFAULTS = {"model": "claude-opus-5-5", "effort": "high", "web": True, "max_searches": 5}
_FILE = "settings.json"
_lock = threading.Lock()


class SettingsError(ValueError):
    pass


def _path() -> str:
    return os.path.join(db.base_dir(), _FILE)


def get() -> dict:
    out = dict(DEFAULTS)
    try:
        with open(_path(), encoding="utf-8") as fh:
            saved = json.load(fh) or {}
        out.update({k: saved[k] for k in DEFAULTS if k in saved})
    except (OSError, ValueError):
        pass
    if out["model"] not in MODELS:
        out["model"] = DEFAULTS["model"]
    if out["effort"] not in EFFORTS:
        out["effort"] = DEFAULTS["effort"]
    return out


def validate(model: str | None, effort: str | None) -> tuple[str, str]:
    if model is not None and model not in MODELS:
        raise SettingsError("Modelo não disponível neste módulo.")
    if effort is not None and effort not in EFFORTS:
        raise SettingsError("Nível de esforço inválido.")
    cur = get()
    return model or cur["model"], effort or cur["effort"]


def save(payload: dict) -> dict:
    novo = get()
    for k in payload:
        if k not in DEFAULTS:
            raise SettingsError(f"Campo desconhecido: {k}")
    if "model" in payload or "effort" in payload:
        novo["model"], novo["effort"] = validate(payload.get("model", novo["model"]),
                                                 payload.get("effort", novo["effort"]))
    if "web" in payload:
        novo["web"] = bool(payload["web"])
    if "max_searches" in payload:
        try:
            n = int(payload["max_searches"])
        except (TypeError, ValueError):
            raise SettingsError("O limite de buscas precisa ser um número.") from None
        if not 1 <= n <= 20:
            raise SettingsError("O limite de buscas vai de 1 a 20 por resposta.")
        novo["max_searches"] = n
    with _lock:
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(novo, fh, indent=1)
        os.replace(tmp, _path())
    return novo


def catalog() -> dict:
    return {"models": [{"id": k, "label": v["label"], "effort": v["effort"]} for k, v in MODELS.items()],
            "efforts": [{"id": k, "label": v} for k, v in EFFORTS.items()]}
