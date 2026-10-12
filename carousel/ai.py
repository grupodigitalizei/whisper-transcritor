"""Fachada de IA usada pelas rotas e pela criação: escolhe o provedor configurado pelo admin
(aiconfig) e registra UM evento de uso por chamada (usage.record), com sucesso ou falha.

    ai.text("Gerar carrossel", user, cid)            -> .parse(...) / .complete(...)
    ai.image("Fotos na criação", user, cid)          -> .available() / .generate(...)
    ai.transcriber("Transcrição de vídeo/áudio", user) -> .transcribe(path, model, language, on_sub)

Texto: units = tokens de entrada + saída. Imagem: 1 por imagem. Transcrição: minutos
arredondados para cima a partir da duração.
"""
from __future__ import annotations

import math
import os
import time

from . import aiconfig, usage
from .providers import elapsed_ms


def _env(nome: str) -> str:
    return (os.environ.get(nome) or "").strip().lower()


def _fake(bloco: str) -> bool:
    if bloco == "text":
        return _env("CARROSSEL_LLM") == aiconfig.FAKE
    if bloco == "image":
        return _env("CARROSSEL_IMAGEM_PROVIDER") == aiconfig.FAKE
    return False


def _clean_error(e: Exception) -> str:
    from .llm import sanitize
    return sanitize(str(e) or type(e).__name__)[:300]


def resolve(bloco: str) -> tuple[str, str]:
    """(provedor, modelo) efetivos do bloco."""
    if _fake(bloco):
        return aiconfig.FAKE, aiconfig.FAKE
    b = aiconfig.get().get(bloco) or {}
    return b.get("provider") or "", b.get("model") or ""


# ── base com registro de uso ───────────────────────────────────────────────
class _Tracked:
    ai = ""

    def __init__(self, feature: str, user: str, carousel_id: str | None = None):
        self.feature = feature
        self.user = user or "admin"
        self.carousel_id = carousel_id
        self.provider, self.model = resolve(self.ai)
        self.last_event: dict | None = None
        self.cost_total = 0.0
        self._impl = None

    def _record(self, units, ok: bool, error: str | None = None) -> None:
        ev = usage.record(self.user, self.ai, self.feature, self.provider, self.model, units, ok,
                          error=error, carousel_id=self.carousel_id)
        self.last_event = ev
        self.cost_total = round(self.cost_total + float(ev.get("cost") or 0), 6)

    def _run(self, fn, units_of):
        try:
            out = fn()
        except Exception as e:
            self._record(0, False, _clean_error(e))
            raise
        self._record(units_of(out), True)
        return out


# ── texto ──────────────────────────────────────────────────────────────────
class TextAI(_Tracked):
    ai = "text"

    @property
    def impl(self):
        if self._impl is None:
            from .providers import text as ptext
            key = None if self.provider == aiconfig.FAKE else aiconfig.key_for("text")
            self._impl = ptext.get(self.provider, key=key, model=self.model)
        return self._impl

    def available(self) -> bool:
        return self.provider == aiconfig.FAKE or bool(aiconfig.key_for("text"))

    @staticmethod
    def _units(out) -> int:
        u = out[1] or {}
        return int(u.get("input_tokens", 0) or 0) + int(u.get("output_tokens", 0) or 0)

    def parse(self, system, user_blocks, model_cls, effort="low", max_tokens=16000):
        return self._run(lambda: self.impl.parse(system, user_blocks, model_cls, effort,
                                                 max_tokens=max_tokens), self._units)

    def complete(self, system, user_blocks, max_tokens=8000):
        return self._run(lambda: self.impl.complete(system, user_blocks, max_tokens=max_tokens),
                         self._units)


# ── imagem ─────────────────────────────────────────────────────────────────
class ImageAI(_Tracked):
    ai = "image"

    @property
    def impl(self):
        if self._impl is None:
            from .providers import image as pimage
            key = None if self.provider == aiconfig.FAKE else aiconfig.key_for("image")
            self._impl = pimage.get(self.provider, key=key, model=self.model)
        return self._impl

    @property
    def name(self) -> str:
        return self.provider

    @property
    def last_info(self) -> dict:
        return getattr(self.impl, "last_info", {}) or {}

    def available(self) -> bool:
        try:
            return bool(self.impl.available())
        except Exception:  # noqa: BLE001
            return False

    def generate(self, prompt: str, size_preset: str = "social-square", kind: str = "") -> bytes:
        return self._run(lambda: self.impl.generate(prompt, size_preset, kind), lambda _: 1)


# ── transcrição ────────────────────────────────────────────────────────────
def _minutes(res: dict, path: str) -> int:
    dur = res.get("duration")
    if not dur:
        try:
            from . import frames
            dur = frames.probe_duration(path)
        except Exception:  # noqa: BLE001 — sem ffprobe: não dá para medir
            dur = 0
    try:
        return int(math.ceil(float(dur or 0) / 60.0))
    except (TypeError, ValueError):
        return 0


class TranscriberAI(_Tracked):
    ai = "transcribe"

    def _make(self, model: str | None):
        from .providers import transcribe as ptr
        b = aiconfig.get().get("transcribe") or {}
        return ptr.get(self.provider, key=aiconfig.key_for("transcribe"), model=model or self.model,
                       url=b.get("url") or "")

    def available(self) -> bool:
        return aiconfig.block_ok("transcribe")

    def transcribe(self, path: str, model: str | None = None, language: str = "auto",
                   on_sub=None) -> dict:
        """-> {text, segments:[{start,text}], duration}. `model` só vale para o Whisper interno."""
        self.model = model if (self.provider == "internal" and model) else self.model
        impl = self._make(self.model)
        return self._run(lambda: impl.transcribe(path, self.model, language, on_sub=on_sub),
                         lambda res: _minutes(res, path))


# ── atalhos ────────────────────────────────────────────────────────────────
def text(feature: str, user: str, carousel_id: str | None = None) -> TextAI:
    return TextAI(feature, user, carousel_id)


def image(feature: str, user: str, carousel_id: str | None = None) -> ImageAI:
    return ImageAI(feature, user, carousel_id)


def transcriber(feature: str, user: str, carousel_id: str | None = None) -> TranscriberAI:
    return TranscriberAI(feature, user, carousel_id)


def status() -> dict:
    """GET /api/carousel/ai-status — sem chave."""
    cfg = aiconfig.get()
    out = {}
    for bl in aiconfig.BLOCKS:
        prov, model = resolve(bl)
        out[bl] = {"ok": _fake(bl) or aiconfig.block_ok(bl, cfg), "provider": prov,
                   "provider_label": aiconfig.provider_label(bl, prov), "model": model}
    return out


def test_connection(bloco: str, provider: str, model: str | None = None, key: str | None = None,
                    url: str | None = None) -> dict:
    """POST /api/admin/ia/testar-conexao -> {ok, message, latency_ms, model}. Não registra uso."""
    if bloco not in aiconfig.BLOCKS:
        raise ValueError("Bloco inválido.")
    if provider != aiconfig.FAKE and aiconfig.provider_info(bloco, provider) is None:
        raise ValueError("Provedor desconhecido.")
    info = aiconfig.provider_info(bloco, provider) or {}
    model = (model or "").strip() or info.get("default_model") or aiconfig.FAKE
    chave = (key or "").strip() or aiconfig.key_for(bloco, provider)
    t0 = time.monotonic()
    try:
        if bloco == "text":
            from .providers import text as mod
            impl = mod.get(provider, key=chave, model=model)
        elif bloco == "image":
            from .providers import image as mod
            impl = mod.get(provider, key=chave, model=model)
        else:
            from .providers import transcribe as mod
            if url is None:
                url = (aiconfig.get().get("transcribe") or {}).get("url") or ""
            impl = mod.get(provider, key=chave, model=model, url=url)
        res = impl.test()
        return {"ok": bool(res.get("ok", True)), "message": res.get("message") or "Conexão funcionando.",
                "latency_ms": elapsed_ms(t0), "model": res.get("model") or model}
    except Exception as e:  # noqa: BLE001
        from .llm import sanitize
        msg = sanitize(str(e) or type(e).__name__)
        if chave and len(chave) >= 8:
            msg = msg.replace(chave, "***")          # mascara ANTES de cortar (não sobra prefixo)
        msg = msg[:300]
        return {"ok": False, "message": msg, "latency_ms": elapsed_ms(t0), "model": model}
