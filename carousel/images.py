"""Imagens por IA dos slides: provedores (Gamma, none, fake) e geração em lote.

A chave da Gamma vem por parâmetro (configuração de IA do admin) ou, sem ela, de
config.gamma_key(); vai apenas no cabeçalho X-API-KEY da API da Gamma: nunca é logada nem
aparece em mensagens de erro. Os demais provedores de imagem ficam em carousel/providers/image.py.
"""
import hashlib
import logging
import secrets
import struct
import time
import zlib
from typing import Protocol

import requests

from . import config

log = logging.getLogger("carousel.images")

GAMMA_BASE = "https://public-api.gamma.app/v1.0"
PRESETS = ("banner", "slide", "social-portrait", "social-square", "story")
TIPOS = ("abstract", "illustration", "photo", "scene")
MAX_PROMPT = 5000
MAX_BYTES = 30 * 1024 * 1024
POLL_INTERVAL = 5.0
POLL_TIMEOUT = 300.0
RATE_WAIT = 30.0
RATE_RETRIES = 4
REQ_TIMEOUT = 30


# --- exceções (mensagens em PT-BR, sem a chave) -------------------------------
class ImageError(Exception):
    status = None   # código HTTP quando faz sentido (429/5xx → vale retentar)


class ImageUnavailable(ImageError):
    pass


class ImageCreditsError(ImageError):
    status = 402


class ImageAuthError(ImageError):
    pass


class ImageFailed(ImageError):
    pass


class ImageRetryable(ImageError):
    """429/5xx/rede/timeout: o chamador pode tentar de novo."""

    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


# --- magic bytes --------------------------------------------------------------
def sniff_image(data: bytes):
    """Devolve 'png'|'jpg'|'webp' pela assinatura, ou None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


class ImageProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    def generate(self, prompt: str, size_preset: str, kind: str) -> bytes: ...


# --- Gamma --------------------------------------------------------------------
class GammaProvider:
    name = "gamma"

    def __init__(self, session=None, sleep=time.sleep, clock=time.monotonic,
                 poll_interval=POLL_INTERVAL, timeout=POLL_TIMEOUT, rate_wait=RATE_WAIT,
                 key=None, tipo=None):
        self.session = session if session is not None else requests.Session()
        self._key = key or None
        self._tipo = tipo or None
        self._sleep = sleep
        self._clock = clock
        self.poll_interval = poll_interval
        self.timeout = timeout
        self.rate_wait = rate_wait
        self.last_info: dict = {}

    def key(self):
        return self._key or config.gamma_key()

    def available(self) -> bool:
        return bool(self.key())

    # -- HTTP com tratamento comum de erros
    def _headers(self):
        return {"X-API-KEY": self.key() or "", "Content-Type": "application/json",
                "Accept": "application/json"}

    def _checar(self, resp, quando: str):
        code = getattr(resp, "status_code", 0)
        if code == 402:
            raise ImageCreditsError("A Gamma recusou por falta de créditos.")
        if code in (401, 403):
            raise ImageAuthError("A Gamma recusou a chave de API (verifique a chave e o plano).")
        if code == 429:
            raise ImageRetryable("A Gamma limitou o ritmo de requisições (429).", 429)
        if code >= 500:
            raise ImageRetryable(f"A Gamma ficou indisponível ({code}) {quando}.", code)
        if code >= 400:
            raise ImageFailed(f"A Gamma recusou o pedido ({code}) {quando}.")

    def _req(self, method, url, deadline, **kw):
        """Faz a chamada; em 429 espera 30 s com backoff exponencial."""
        espera = self.rate_wait
        for tentativa in range(RATE_RETRIES + 1):
            try:
                resp = self.session.request(method, url, headers=self._headers(),
                                            timeout=REQ_TIMEOUT, **kw)
            except requests.RequestException as e:
                # nunca repassa str(e): pode carregar detalhes da requisição
                raise ImageRetryable(f"Falha de rede ao falar com a Gamma ({type(e).__name__}).") from None
            if getattr(resp, "status_code", 0) == 429:
                if tentativa >= RATE_RETRIES or self._clock() + espera > deadline:
                    raise ImageRetryable("A Gamma limitou o ritmo de requisições (429).", 429)
                self._sleep(espera)
                espera *= 2
                continue
            return resp
        raise ImageRetryable("A Gamma limitou o ritmo de requisições (429).", 429)  # pragma: no cover

    def generate(self, prompt: str, size_preset: str, kind: str = "") -> bytes:
        if not self.available():
            raise ImageUnavailable("Sem chave da Gamma configurada (Configurações de IA ou GAMMA_API_KEY).")
        prompt = (prompt or "").strip()[:MAX_PROMPT]
        if not prompt:
            raise ImageFailed("Descrição da imagem vazia.")
        if size_preset not in PRESETS:
            size_preset = "social-square"
        tipo = self._tipo or config.gamma_tipo()
        if tipo not in TIPOS:
            tipo = "photo"
        self.last_info = {}
        deadline = self._clock() + self.timeout

        resp = self._req("POST", f"{GAMMA_BASE}/images", deadline,
                         json={"prompt": prompt, "type": tipo, "sizePreset": size_preset})
        self._checar(resp, "ao criar a imagem")
        gid = _json(resp).get("imageGenerationId")
        if not gid:
            raise ImageFailed("A Gamma não devolveu o identificador da imagem.")

        while True:
            if self._clock() >= deadline:
                raise ImageFailed("A Gamma demorou demais para gerar a imagem (mais de 5 minutos).")
            self._sleep(self.poll_interval)
            resp = self._req("GET", f"{GAMMA_BASE}/images/{gid}", deadline)
            self._checar(resp, "ao consultar a imagem")
            dados = _json(resp)
            status = dados.get("status")
            if status == "completed":
                break
            if status == "failed":
                raise ImageFailed("A Gamma não conseguiu gerar a imagem.")
        img = dados.get("image") or {}
        cred = dados.get("credits") or {}
        self.last_info = {
            "credits_deducted": cred.get("deducted"),
            "credits_remaining": cred.get("remaining"),
            "aspect_ratio": img.get("aspectRatioUsed"),
        }
        return self._baixar(img.get("url"))

    def _baixar(self, url) -> bytes:
        if not isinstance(url, str) or not url.lower().startswith("https://"):
            raise ImageFailed("A Gamma devolveu um endereço de imagem inválido.")
        validar = _validar_url()
        if validar is not None:
            try:
                validar(url)
            except Exception:
                raise ImageFailed("O endereço da imagem da Gamma foi recusado por segurança.") from None
        try:
            # sem o cabeçalho da chave: o CDN não precisa dela
            resp = self.session.get(url, timeout=REQ_TIMEOUT, stream=True)
        except requests.RequestException as e:
            raise ImageRetryable(f"Falha de rede ao baixar a imagem ({type(e).__name__}).") from None
        code = getattr(resp, "status_code", 0)
        if code >= 500:
            raise ImageRetryable(f"O servidor da imagem falhou ({code}).", code)
        if code != 200:
            raise ImageFailed(f"Não foi possível baixar a imagem ({code}).")
        buf = bytearray()
        it = resp.iter_content(65536) if hasattr(resp, "iter_content") else [resp.content]
        for chunk in it:
            buf += chunk
            if len(buf) > MAX_BYTES:
                raise ImageFailed("A imagem gerada passa de 30 MB.")
        data = bytes(buf)
        if sniff_image(data) is None:
            raise ImageFailed("O arquivo baixado não é uma imagem PNG, JPEG ou WebP.")
        return data


def _json(resp) -> dict:
    try:
        d = resp.json()
    except Exception:
        raise ImageFailed("Resposta inesperada da Gamma.") from None
    if not isinstance(d, dict):
        raise ImageFailed("Resposta inesperada da Gamma.")
    return d


def _validar_url():
    try:
        from . import deps
        return deps().get("validate_url")
    except Exception:
        return None


# --- none / fake --------------------------------------------------------------
class NoneProvider:
    name = "none"
    last_info: dict = {}

    def available(self) -> bool:
        return False

    def generate(self, prompt: str, size_preset: str = "", kind: str = "") -> bytes:
        raise ImageUnavailable("A geração de imagens por IA não está configurada.")


_FAKE_DIMS = {"banner": (160, 90), "slide": (160, 90), "social-portrait": (108, 135),
              "social-square": (108, 108), "story": (90, 160)}


def _png(width: int, height: int, rgb) -> bytes:
    def chunk(tag: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(tag + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)

    linha = b"\x00" + bytes(rgb) * width
    raw = linha * height
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


class FakeProvider:
    name = "fake"

    def __init__(self):
        self.last_info: dict = {}
        self.calls: list = []

    def available(self) -> bool:
        return True

    def generate(self, prompt: str, size_preset: str = "social-square", kind: str = "") -> bytes:
        self.calls.append((prompt, size_preset, kind))
        h = hashlib.sha256((prompt or "").encode("utf-8")).digest()
        w, hgt = _FAKE_DIMS.get(size_preset, _FAKE_DIMS["social-square"])
        self.last_info = {"credits_deducted": 0, "credits_remaining": None, "aspect_ratio": None}
        return _png(w, hgt, h[:3])


def get_provider() -> "ImageProvider":
    import os
    # config.image_provider_name() só conhece gamma|none; 'fake' é lido direto do ambiente
    if (os.environ.get("CARROSSEL_IMAGEM_PROVIDER") or "").strip().lower() == "fake":
        return FakeProvider()
    if config.image_provider_name() == "gamma" and config.gamma_key():
        return GammaProvider()
    return NoneProvider()


def preset_for(format: str, image_mode: str) -> str:
    if image_mode == "full":
        return {"9:16": "story", "1:1": "social-square"}.get(format, "social-portrait")
    if image_mode == "square":
        return "social-square"
    return "slide"


# --- geração em lote ----------------------------------------------------------
def _g(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _s(obj, key, val):
    if isinstance(obj, dict):
        obj[key] = val
    else:
        setattr(obj, key, val)


def _modo(doc, slide) -> str:
    sd = _g(slide, "design") or {}
    dd = _g(doc, "design") or {}
    return _g(sd, "imageMode") or _g(dd, "imageMode") or "half"


def _alvos(doc, slide_ids, prompt_fn=None):
    out = []
    for sl in _g(doc, "slides", []) or []:
        sid = _g(sl, "id")
        if slide_ids is not None and sid not in slide_ids:
            continue
        if _g(sl, "image"):
            continue
        prompt = (_g(sl, "image_prompt") or _g(sl, "title") or "").strip()
        if not prompt or _modo(doc, sl) == "none":
            continue
        if prompt_fn is not None:   # prompt base do admin + descrição do slide
            prompt = prompt_fn(sl, doc) or prompt
        out.append((sid, prompt, _modo(doc, sl), _g(sl, "kind") or ""))
    return out


def _tentar(provider, prompt, preset, kind, sleep):
    try:
        return provider.generate(prompt, preset, kind)
    except ImageRetryable as e:
        if e.status is not None and e.status != 429 and not (500 <= e.status < 600):
            raise
        sleep(3)
        return provider.generate(prompt, preset, kind)


def generate_missing(job, cid, *, get_doc, patch, save_asset, slide_ids=None,
                     provider=None, sleep=time.sleep, prompt_fn=None):
    """Gera imagens dos slides sem imagem. Sequencial e limitado a config.max_ai_images().

    patch(cid, fn): fn(doc) altera o documento no lugar. save_asset(cid, data, ext) -> nome.
    prompt_fn(slide, doc) -> prompt final (ex.: script.image_prompt); None usa o do slide.
    """
    provider = provider or get_provider()
    ids = set(slide_ids) if slide_ids is not None else None
    doc = get_doc(cid)
    alvos = _alvos(doc, ids, prompt_fn)[:config.max_ai_images()]
    fmt = _g(doc, "format") or "4:5"
    prog = {"done": 0, "total": len(alvos), "errors": 0}

    def _publicar(extra=None):
        def fn(d):
            p = dict(prog)
            if extra:
                p.update(extra)
            _s(d, "image_progress", p)
        patch(cid, fn)

    _publicar()
    for i, (sid, prompt, modo, kind) in enumerate(alvos):
        cancel = getattr(job, "check_cancel", None)
        if callable(cancel):
            cancel()
        sub = getattr(job, "sub", None)
        if callable(sub):
            sub(f"Imagem {i + 1} de {len(alvos)}", int(100 * i / max(1, len(alvos))))
        try:
            if not provider.available():
                raise ImageUnavailable("A geração de imagens por IA não está configurada.")
            data = _tentar(provider, prompt, preset_for(fmt, modo), kind, sleep)
            ext = sniff_image(data)
            if ext is None:
                raise ImageFailed("A imagem gerada não é PNG, JPEG ou WebP.")
            nome = save_asset(cid, data, ext)

            def fn(d, sid=sid, nome=nome):
                for sl in _g(d, "slides", []) or []:
                    if _g(sl, "id") == sid:
                        _s(sl, "image", nome)
                        break
            patch(cid, fn)
            prog["done"] += 1
            _publicar()
        except (ImageCreditsError, ImageAuthError, ImageUnavailable) as e:
            # vale para todos os próximos: não adianta insistir
            prog["errors"] += len(alvos) - i
            log.warning("geração de imagens interrompida: %s", type(e).__name__)
            _publicar({"error": str(e)})
            break
        except ImageError as e:
            prog["errors"] += 1
            log.warning("imagem do slide falhou: %s", type(e).__name__)
            _publicar({"error": str(e)})

    def fim(d):
        _s(d, "status", "pronto")
        _s(d, "image_progress", dict(prog))
    patch(cid, fim)
    sub = getattr(job, "sub", None)
    if callable(sub):
        sub("Imagens prontas", 100)
    return dict(prog)
