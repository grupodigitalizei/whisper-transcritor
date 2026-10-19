"""Padrões do módulo, definidos pelo admin: provedor, modelo, esforço e internet.

Dois provedores falam a API da Anthropic (o mesmo SDK, só muda o endereço):
  anthropic     a API oficial (api.anthropic.com)
  infinitemodel o provedor extra Infinite Model (api.infinitemodel.app), compatível com a API
                da Anthropic, sem busca na web nem ferramentas, chave presa a um IP
                (https://docs.infinitemodel.app/comecando, /modelos, /chaves-e-ip)
O endereço de cada provedor é fixo no código: a tela não escolhe URL (sem risco de SSRF).
A equipe sempre gera com estes valores; o admin pode trocar modelo e esforço numa mensagem.
"""
from __future__ import annotations

import json
import os
import threading

from . import db

EFFORTS = {"low": "Baixo", "medium": "Médio", "high": "Alto", "xhigh": "Muito alto", "max": "Máximo"}

# Capacidades por modelo. effort: aceita output_config.effort; fallback: aceita fallbacks="default";
# web: versão das ferramentas de internet (None = sem internet); max_tokens: teto de saída.
PROVIDERS = {
    "anthropic": {
        # fixo de propósito: um ANTHROPIC_BASE_URL no ambiente não desvia o provedor oficial
        "label": "Anthropic (oficial)", "base_url": "https://api.anthropic.com", "key_prefix": "sk-ant-",
        "efforts": list(EFFORTS),
        "models": {
            "claude-opus-5-5": {"label": "Claude Opus 5.5", "effort": True, "fallback": True,
                                "web": "20260209", "max_tokens": 64000},
            "claude-sonnet-5-5": {"label": "Claude Sonnet 5.5", "effort": True, "fallback": True,
                                  "web": "20260209", "max_tokens": 64000},
            "claude-haiku-4-5": {"label": "Claude Haiku 4.5", "effort": False, "fallback": False,
                                 "web": "basic", "max_tokens": 32000},
        },
    },
    "infinitemodel": {
        "label": "Infinite Model (provedor extra)", "base_url": "https://api.infinitemodel.app",
        "key_prefix": "sk-",
        # a documentação lista só estes três níveis
        "efforts": ["low", "high", "max"],
        # ids como o GET /v1/models do provedor devolve ([1m] = contexto de 1 milhão)
        "models": {
            "claude-opus-5[1m]": {"label": "Claude Opus 5 (Infinite Model)", "effort": True, "fallback": False,
                                  "web": None, "max_tokens": 64000},
            "claude-sonnet-5": {"label": "Claude Sonnet 5 (Infinite Model)", "effort": True, "fallback": False,
                                "web": None, "max_tokens": 64000},
            "claude-fable-5-1[1m]": {"label": "Claude Fable 5.1 (Infinite Model, plano Max)", "effort": True,
                                     "fallback": False, "web": None, "max_tokens": 64000},
        },
    },
}
# Todos os modelos, por id (os ids não se repetem entre provedores).
MODELS = {mid: {**caps, "provider": pid} for pid, p in PROVIDERS.items() for mid, caps in p["models"].items()}

DEFAULTS = {"provider": "anthropic", "model": "claude-opus-5-5", "effort": "high", "web": True,
            "max_searches": 5}
_FILE = "settings.json"
_lock = threading.Lock()


class SettingsError(ValueError):
    pass


def _path() -> str:
    return os.path.join(db.base_dir(), _FILE)


def provider_of(model: str) -> str:
    return MODELS[model]["provider"]


def base_url(provider: str) -> str | None:
    return PROVIDERS[provider]["base_url"]


def supports_web(model: str) -> bool:
    return bool(MODELS[model]["web"])


def _first_model(provider: str) -> str:
    return next(iter(PROVIDERS[provider]["models"]))


def _fix_effort(provider: str, effort: str) -> str:
    ok = PROVIDERS[provider]["efforts"]
    if effort in ok:
        return effort
    return "high" if "high" in ok else ok[0]


def get() -> dict:
    out = dict(DEFAULTS)
    try:
        with open(_path(), encoding="utf-8") as fh:
            saved = json.load(fh) or {}
        out.update({k: saved[k] for k in DEFAULTS if k in saved})
    except (OSError, ValueError):
        pass
    if out["provider"] not in PROVIDERS:
        out["provider"] = DEFAULTS["provider"]
    if out["model"] not in PROVIDERS[out["provider"]]["models"]:
        out["model"] = _first_model(out["provider"])
    if out["effort"] not in EFFORTS:
        out["effort"] = DEFAULTS["effort"]
    out["effort"] = _fix_effort(out["provider"], out["effort"])
    return out


def validate(model: str | None, effort: str | None) -> tuple[str, str]:
    """Modelo e esforço de uma geração. O modelo precisa ser do provedor escolhido pelo admin."""
    cur = get()
    if model is not None and model not in PROVIDERS[cur["provider"]]["models"]:
        raise SettingsError("Modelo não disponível no provedor escolhido nas Configurações.")
    if effort is not None and effort not in PROVIDERS[cur["provider"]]["efforts"]:
        raise SettingsError("Nível de esforço não disponível neste provedor.")
    return model or cur["model"], effort or cur["effort"]


def save(payload: dict) -> dict:
    for k in payload:
        if k not in DEFAULTS:
            raise SettingsError(f"Campo desconhecido: {k}")
    novo = get()
    if "provider" in payload:
        if payload["provider"] not in PROVIDERS:
            raise SettingsError("Provedor desconhecido.")
        if payload["provider"] != novo["provider"]:
            novo["provider"] = payload["provider"]
            novo["model"] = _first_model(novo["provider"])
            novo["effort"] = _fix_effort(novo["provider"], novo["effort"])
    prov = PROVIDERS[novo["provider"]]
    if "model" in payload:
        if payload["model"] not in prov["models"]:
            raise SettingsError("Modelo não disponível neste provedor.")
        novo["model"] = payload["model"]
    if "effort" in payload:
        if payload["effort"] not in prov["efforts"]:
            raise SettingsError("Nível de esforço não disponível neste provedor.")
        novo["effort"] = payload["effort"]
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


def web_effective(cfg: dict | None = None) -> bool:
    """Internet ligada pelo admin E suportada pelo modelo padrão do provedor."""
    cfg = cfg or get()
    return bool(cfg["web"]) and supports_web(cfg["model"])


def catalog(provider: str | None = None) -> dict:
    """Modelos e esforços do provedor (o atual, se não informado) e a lista de provedores."""
    provider = provider or get()["provider"]
    p = PROVIDERS[provider]
    return {"provider": provider,
            "providers": [{"id": k, "label": v["label"], "web": any(m["web"] for m in v["models"].values())}
                          for k, v in PROVIDERS.items()],
            "models": [{"id": k, "label": v["label"], "effort": v["effort"]} for k, v in p["models"].items()],
            "efforts": [{"id": k, "label": EFFORTS[k]} for k in p["efforts"]],
            "all_models": {pid: [{"id": k, "label": v["label"]} for k, v in pp["models"].items()]
                           for pid, pp in PROVIDERS.items()},
            "all_efforts": {pid: [{"id": k, "label": EFFORTS[k]} for k in pp["efforts"]]
                            for pid, pp in PROVIDERS.items()}}
