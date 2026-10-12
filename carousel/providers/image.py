"""IA de imagens: Gamma (carousel.images), OpenAI Images, Replicate (Flux), Ideogram e simulado.

Interface: name, available(), generate(prompt, size_preset, kind) -> bytes (PNG/JPEG/WebP), test(),
last_info. Erros: exceções de carousel.images (ImageAuthError, ImageCreditsError, ImageRetryable,
ImageFailed, ImageUnavailable) com mensagens em PT, sem chave.

Documentação consultada em 2026-10-11:
- OpenAI Images: developers.openai.com/api/docs/guides/image-generation.md e o SDK oficial
  (types/image_generate_params.py, images_response.py). POST /v1/images/generations; tamanhos
  1024x1024 | 1536x1024 | 1024x1536; resposta sempre em data[0].b64_json (os modelos GPT image NÃO
  aceitam response_format). Teste: GET /v1/models.
- Replicate: replicate.com/docs/reference/http e replicate.com/black-forest-labs/*/api/schema.
  POST /v1/models/{owner}/{name}/predictions com `Prefer: wait=60`; status
  starting|processing|succeeded|failed|canceled; polling em urls.get; `output` é lista no
  flux-schnell e string no flux-1.1-pro/flux-2-pro. aspect_ratio "4:5", "1:1", "9:16", "16:9".
  Teste: GET /v1/account.
- Ideogram: developer.ideogram.ai (llms.txt, api-reference/images/generate/ideogram-3). API v2:
  POST /v2/image/generate/ideogram-3, cabeçalho Api-Key, multipart/form-data; aspect_ratio
  "4x5", "1x1", "9x16", "16x9"; rendering_speed turbo|default|quality; resposta data[0].url
  (vazia se is_image_safe=false; a URL expira). Teste sem custo: `?dry_run=true`.
  NÃO VERIFICADO: o formato exato da resposta do dry_run (só conferimos o status HTTP).
Nada foi exercitado contra as APIs reais (sem chave nesta tarefa).
"""
from __future__ import annotations

import base64
import time

from ..images import (FakeProvider, GammaProvider, ImageAuthError, ImageCreditsError, ImageFailed,
                      ImageRetryable, ImageUnavailable, MAX_BYTES, MAX_PROMPT, NoneProvider,
                      sniff_image)
from . import NetworkError, error_detail, json_of, request

OPENAI_URL = "https://api.openai.com/v1"
REPLICATE_URL = "https://api.replicate.com/v1"
IDEOGRAM_URL = "https://api.ideogram.ai"
TIMEOUT = 120
POLL_INTERVAL = 2.0
POLL_TIMEOUT = 300.0

# preset do carrossel -> proporção
_RATIO = {"banner": "16:9", "slide": "16:9", "social-portrait": "4:5", "social-square": "1:1",
          "story": "9:16"}
_OPENAI_SIZE = {"16:9": "1536x1024", "4:5": "1024x1536", "1:1": "1024x1024", "9:16": "1024x1536"}


def ratio_for(size_preset: str) -> str:
    return _RATIO.get(size_preset, "1:1")


class _HTTPImage:
    name = ""
    nome = ""
    env = ""

    def __init__(self, key: str | None, model: str, session=None, timeout: float = TIMEOUT,
                 sleep=time.sleep, clock=time.monotonic, poll_interval: float = POLL_INTERVAL,
                 poll_timeout: float = POLL_TIMEOUT):
        self.key = key or None
        self.model = model
        self.session = session
        self.timeout = timeout
        self._sleep = sleep
        self._clock = clock
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self.last_info: dict = {}

    def available(self) -> bool:
        return bool(self.key)

    def _need_key(self) -> str:
        if not self.key:
            raise ImageUnavailable(f"Sem chave da {self.nome} configurada (Configurações de IA ou {self.env}).")
        return self.key

    def _check(self, resp, quando: str):
        code = getattr(resp, "status_code", 0)
        if code == 402:
            raise ImageCreditsError(f"A {self.nome} recusou por falta de créditos.")
        if code in (401, 403):
            raise ImageAuthError(f"A {self.nome} recusou a chave de API (verifique a chave e o plano).")
        if code == 429:
            raise ImageRetryable(f"A {self.nome} limitou o ritmo de requisições (429).", 429)
        if code >= 500:
            raise ImageRetryable(f"A {self.nome} ficou indisponível ({code}) {quando}.", code)
        if code >= 400:
            detalhe = error_detail(resp)
            if self.key:
                detalhe = detalhe.replace(self.key, "***")
            raise ImageFailed(f"A {self.nome} recusou o pedido ({code}) {quando}"
                              + (f": {detalhe}" if detalhe else "."))

    def _call(self, method, url, quando, **kw):
        try:
            resp = request(self.session, method, url, timeout=self.timeout, sleep=self._sleep, **kw)
        except NetworkError as e:
            raise ImageRetryable(f"Falha de rede ao falar com a {self.nome} ({e}).") from None
        self._check(resp, quando)
        return resp

    def _json(self, resp) -> dict:
        d = json_of(resp)
        if not isinstance(d, dict):
            raise ImageFailed(f"Resposta inesperada da {self.nome}.")
        return d

    def _download(self, url) -> bytes:
        """Baixa a imagem que o provedor devolveu. O endereço vem de fora: só https, validado
        contra rede interna (mesmo filtro anti-SSRF do app), sem seguir redirecionamento e com
        teto de tamanho durante a leitura (não depois)."""
        if not isinstance(url, str) or not url.lower().startswith("https://"):
            raise ImageFailed(f"A {self.nome} devolveu um endereço de imagem inválido.")
        validar = _validar_url()
        if validar is not None:
            try:
                validar(url)
            except Exception:
                raise ImageFailed(f"O endereço da imagem da {self.nome} foi recusado por segurança.") from None
        try:  # sem o cabeçalho da chave: o CDN não precisa dela
            resp = request(self.session, "GET", url, timeout=self.timeout, sleep=self._sleep,
                           stream=True, allow_redirects=False)
        except NetworkError as e:
            raise ImageRetryable(f"Falha de rede ao baixar a imagem ({e}).") from None
        if getattr(resp, "status_code", 0) != 200:
            raise ImageFailed(f"Não foi possível baixar a imagem ({resp.status_code}).")
        buf = bytearray()
        it = resp.iter_content(65536) if hasattr(resp, "iter_content") else [resp.content]
        for chunk in it:
            buf += chunk or b""
            if len(buf) > MAX_BYTES:
                raise ImageFailed("A imagem gerada passa de 30 MB.")
        return _image_bytes(bytes(buf))

    @staticmethod
    def _prompt(prompt: str) -> str:
        p = (prompt or "").strip()[:MAX_PROMPT]
        if not p:
            raise ImageFailed("Descrição da imagem vazia.")
        return p


def _validar_url():
    """Validador anti-SSRF do app (carousel.configure(validate_url=...)); None fora do app."""
    try:
        from .. import deps
        return deps().get("validate_url")
    except Exception:  # noqa: BLE001
        return None


def _image_bytes(data: bytes) -> bytes:
    if not data:
        raise ImageFailed("A imagem gerada veio vazia.")
    if len(data) > MAX_BYTES:
        raise ImageFailed("A imagem gerada passa de 30 MB.")
    if sniff_image(data) is None:
        raise ImageFailed("O arquivo gerado não é uma imagem PNG, JPEG ou WebP.")
    return data


# ── OpenAI Images ──────────────────────────────────────────────────────────
class OpenAIImage(_HTTPImage):
    name = "openai"
    nome = "OpenAI"
    env = "OPENAI_API_KEY"

    def _headers(self):
        return {"Authorization": f"Bearer {self._need_key()}", "Content-Type": "application/json"}

    def generate(self, prompt: str, size_preset: str = "social-square", kind: str = "") -> bytes:
        payload = {"model": self.model, "prompt": self._prompt(prompt), "n": 1,
                   "size": _OPENAI_SIZE[ratio_for(size_preset)], "output_format": "png"}
        resp = self._call("POST", f"{OPENAI_URL}/images/generations", "ao criar a imagem",
                          headers=self._headers(), json=payload)
        item = (self._json(resp).get("data") or [{}])[0] or {}
        b64 = item.get("b64_json")
        if not b64:
            raise ImageFailed("A OpenAI não devolveu a imagem.")
        try:
            data = base64.b64decode(b64)
        except (ValueError, TypeError):
            raise ImageFailed("A OpenAI devolveu uma imagem ilegível.") from None
        self.last_info = {"size": payload["size"]}
        return _image_bytes(data)

    def test(self):
        d = self._json(self._call("GET", f"{OPENAI_URL}/models", "ao testar", headers=self._headers()))
        ids = {m.get("id") for m in d.get("data") or [] if isinstance(m, dict)}
        if self.model not in ids:
            return {"ok": False, "model": self.model,
                    "message": f"A chave funciona, mas o modelo {self.model} não está disponível nela."}
        return {"ok": True, "model": self.model, "message": "Conexão com a OpenAI funcionando."}


# ── Replicate (Flux) ───────────────────────────────────────────────────────
class ReplicateImage(_HTTPImage):
    name = "replicate"
    nome = "Replicate"
    env = "REPLICATE_API_TOKEN"

    def _headers(self, wait: bool = False):
        h = {"Authorization": f"Bearer {self._need_key()}", "Content-Type": "application/json"}
        if wait:
            h["Prefer"] = "wait=60"
        return h

    def generate(self, prompt: str, size_preset: str = "social-square", kind: str = "") -> bytes:
        modelo = (self.model or "").strip("/")
        if modelo.count("/") != 1:
            raise ImageFailed("Modelo do Replicate inválido (use dono/nome, ex.: black-forest-labs/flux-schnell).")
        entrada = {"prompt": self._prompt(prompt), "aspect_ratio": ratio_for(size_preset),
                   "output_format": "png"}
        resp = self._call("POST", f"{REPLICATE_URL}/models/{modelo}/predictions", "ao criar a imagem",
                          headers=self._headers(wait=True), json={"input": entrada})
        d = self._json(resp)
        deadline = self._clock() + self.poll_timeout
        while d.get("status") not in ("succeeded", "failed", "canceled"):
            if self._clock() >= deadline:
                raise ImageFailed("O Replicate demorou demais para gerar a imagem.")
            url = (d.get("urls") or {}).get("get")
            if not isinstance(url, str) or not url.startswith(REPLICATE_URL):
                raise ImageFailed("O Replicate não devolveu o endereço de acompanhamento.")
            self._sleep(self.poll_interval)
            d = self._json(self._call("GET", url, "ao consultar a imagem", headers=self._headers()))
        if d.get("status") != "succeeded":
            raise ImageFailed("O Replicate não conseguiu gerar a imagem.")
        out = d.get("output")
        url = out[0] if isinstance(out, list) and out else out
        self.last_info = {"prediction_id": d.get("id")}
        return self._download(url)

    def test(self):
        self._call("GET", f"{REPLICATE_URL}/account", "ao testar", headers=self._headers())
        return {"ok": True, "model": self.model, "message": "Conexão com o Replicate funcionando."}


# ── Ideogram ───────────────────────────────────────────────────────────────
class IdeogramImage(_HTTPImage):
    name = "ideogram"
    nome = "Ideogram"
    env = "IDEOGRAM_API_KEY"

    def _headers(self):
        return {"Api-Key": self._need_key()}

    def _url(self) -> str:
        return f"{IDEOGRAM_URL}/v2/image/generate/{self.model or 'ideogram-3'}"

    def _form(self, prompt: str, size_preset: str) -> dict:
        return {"prompt": prompt, "aspect_ratio": ratio_for(size_preset).replace(":", "x"),
                "rendering_speed": "default", "magic_prompt": "off", "num_images": "1"}

    def generate(self, prompt: str, size_preset: str = "social-square", kind: str = "") -> bytes:
        form = self._form(self._prompt(prompt), size_preset)
        # multipart/form-data (campos sem arquivo), como a referência da API declara
        resp = self._call("POST", self._url(), "ao criar a imagem", headers=self._headers(),
                          files={k: (None, v) for k, v in form.items()})
        item = (self._json(resp).get("data") or [{}])[0] or {}
        if item.get("is_image_safe") is False or not item.get("url"):
            raise ImageFailed("O Ideogram não liberou a imagem (checagem de segurança).")
        self.last_info = {"resolution": item.get("resolution")}
        return self._download(item["url"])

    def test(self):
        self._call("POST", self._url(), "ao testar", headers=self._headers(), params={"dry_run": "true"},
                   files={k: (None, v) for k, v in self._form("teste de conexão", "social-square").items()})
        return {"ok": True, "model": self.model, "message": "Conexão com o Ideogram funcionando (sem custo)."}


# ── Gamma / simulado ───────────────────────────────────────────────────────
class GammaImage(GammaProvider):
    """O provedor Gamma de carousel.images, com chave e tipo (modelo) vindos da configuração."""

    def __init__(self, key: str | None, model: str | None = None, session=None, **kw):
        super().__init__(session=session, key=key, tipo=model, **kw)
        self.model = model

    def test(self):
        if not self.available():
            raise ImageUnavailable("Sem chave da Gamma configurada (Configurações de IA ou GAMMA_API_KEY).")
        # NÃO VERIFICADO: a Gamma não documenta um endpoint de teste sem custo; consultamos um id
        # inexistente — 401/403 = chave recusada; 404 = chave aceita.
        resp = self._req("GET", "https://public-api.gamma.app/v1.0/images/teste-de-conexao",
                         self._clock() + 30)
        code = getattr(resp, "status_code", 0)
        if code in (401, 403):
            raise ImageAuthError("A Gamma recusou a chave de API (verifique a chave e o plano).")
        if code >= 500:
            raise ImageRetryable(f"A Gamma ficou indisponível ({code}).", code)
        return {"ok": True, "model": self.model, "message": "Conexão com a Gamma funcionando."}


class FakeImage(FakeProvider):
    model = "fake"

    def test(self):
        return {"ok": True, "model": "fake", "message": "Imagens simuladas (sem custo)."}


def get(provider: str, key: str | None = None, model: str | None = None, session=None):
    if provider == "fake":
        return FakeImage()
    if provider == "gamma":
        return GammaImage(key, model, session=session)
    if provider == "openai":
        return OpenAIImage(key, model or "gpt-image-2.5-flare", session=session)
    if provider == "replicate":
        return ReplicateImage(key, model or "black-forest-labs/flux-schnell", session=session)
    if provider == "ideogram":
        return IdeogramImage(key, model or "ideogram-3", session=session)
    return NoneProvider()
