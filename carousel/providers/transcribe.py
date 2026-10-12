"""Transcrição: Whisper interno (adaptador do app ou servidor compatível com OpenAI), OpenAI,
Deepgram e AssemblyAI.

Interface: transcribe(path, model, language, on_sub=None) -> {text, segments:[{start,text}], duration}
e test() -> {ok, message, model}. `language` "auto" = detectar. Erros: TranscribeError e filhas
(mensagens em PT, sem chave; `http_status` sugere o código da rota).

Documentação consultada em 2026-10-11:
- OpenAI: developers.openai.com/api/docs/guides/speech-to-text.md e o SDK oficial
  (types/audio/transcription_create_params.py, transcription_verbose.py). POST /v1/audio/transcriptions
  multipart (file, model, response_format, language, timestamp_granularities[]); `verbose_json` com
  segments[].start/.text e duration só no whisper-1 — gpt-transcribe/gpt-4o-*-transcribe aceitam só
  `json` (sem minutagem). Limite de 25 MB. Teste: GET /v1/models.
  NÃO VERIFICADO: se gpt-transcribe aceita verbose_json (tratamos como não).
- Deepgram: developers.deepgram.com/reference/speech-to-text/listen-pre-recorded,
  developers.deepgram.com/docs/models-languages-overview, developers.deepgram.com/docs/errors.
  POST /v1/listen?model=nova-3&smart_format=true&paragraphs=true&utterances=true&language=…,
  `Authorization: Token <key>`, corpo binário; results.channels[0].alternatives[0].transcript,
  results.utterances[].start/.transcript, metadata.duration. nova-3 aceita language=multi.
  Teste: GET /v1/projects.
- AssemblyAI: assemblyai.com/docs/api-reference (files/upload, transcripts/submit, get-sentences,
  list). Cabeçalho `authorization: <key>`; POST /v2/upload (binário) -> upload_url; POST
  /v2/transcript {audio_url, speech_models:[…], language_code | language_detection}; polling
  GET /v2/transcript/{id} (queued|processing|completed|error; audio_duration em segundos);
  GET /v2/transcript/{id}/sentences (start em ms). Teste: GET /v2/transcript?limit=1.
  NÃO VERIFICADO: que listar transcrições não é cobrado (a doc não fala de preço).
- Servidor compatível com OpenAI (campo URL do Whisper interno): mesmo contrato do endpoint
  /v1/audio/transcriptions acima, em <url>/v1/audio/transcriptions (ou <url> se já terminar em
  /audio/transcriptions). NÃO VERIFICADO contra um servidor específico.
Nada foi exercitado contra as APIs reais (sem chave nesta tarefa).
"""
from __future__ import annotations

import os
import time

from . import NetworkError, error_detail, json_of, request

OPENAI_URL = "https://api.openai.com/v1"
DEEPGRAM_URL = "https://api.deepgram.com/v1"
ASSEMBLY_URL = "https://api.assemblyai.com/v2"
TIMEOUT = 600
OPENAI_MAX_BYTES = 25 * 1024 * 1024
POLL_INTERVAL = 3.0
POLL_TIMEOUT = 3600.0
_MIME = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".ogg": "audio/ogg",
         ".opus": "audio/ogg", ".webm": "audio/webm", ".flac": "audio/flac", ".aac": "audio/aac",
         ".mp4": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
         ".m4v": "video/mp4", ".avi": "video/x-msvideo"}


class TranscribeError(Exception):
    http_status = 502


class TranscribeUnavailable(TranscribeError):
    http_status = 503


class TranscribeAuthError(TranscribeError):
    http_status = 503


class TranscribeRateLimit(TranscribeError):
    http_status = 429


def _lang(language: str | None) -> str | None:
    """'auto'/'' -> None; 'pt-BR' -> 'pt' (as APIs aceitam o código curto)."""
    lang = (language or "").strip()
    if not lang or lang.lower() == "auto":
        return None
    return lang.split("-")[0].lower()


def _result(text, segments=None, duration=None) -> dict:
    segs = []
    for s in segments or []:
        t = str(s.get("text") or "").strip()
        if t:
            try:
                segs.append({"start": round(float(s.get("start") or 0), 3), "text": t})
            except (TypeError, ValueError):
                continue
    try:
        dur = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        dur = None
    return {"text": (text or "").strip(), "segments": segs, "duration": dur}


def _probe(path: str):
    try:
        from .. import frames
        return frames.probe_duration(path)
    except Exception:  # noqa: BLE001 — sem ffprobe/arquivo ilegível: duração desconhecida
        return None


class _HTTPTranscriber:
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

    def _need_key(self) -> str:
        if not self.key:
            raise TranscribeUnavailable(f"A chave da {self.nome} não está configurada "
                                        f"(Configurações de IA ou {self.env} no .env).")
        return self.key

    def _call(self, method, url, **kw):
        try:
            resp = request(self.session, method, url, timeout=self.timeout, sleep=self._sleep, **kw)
        except NetworkError:
            raise TranscribeUnavailable(f"Não foi possível falar com a {self.nome} (conexão/tempo esgotado).") from None
        code = getattr(resp, "status_code", 0)
        if code in (401, 403):
            raise TranscribeAuthError(f"A {self.nome} recusou a chave de API.")
        if code == 402:
            raise TranscribeError(f"A conta da {self.nome} está sem créditos.")
        if code == 429:
            raise TranscribeRateLimit(f"Limite de uso da {self.nome} atingido. Tente de novo em instantes.")
        if code >= 500:
            raise TranscribeUnavailable(f"A {self.nome} está indisponível (HTTP {code}).")
        if code >= 400:
            detalhe = error_detail(resp)
            if self.key:
                detalhe = detalhe.replace(self.key, "***")
            raise TranscribeError(f"A {self.nome} recusou o arquivo (HTTP {code})" + (f": {detalhe}" if detalhe else "."))
        return resp

    def _json(self, resp) -> dict:
        d = json_of(resp)
        if not isinstance(d, dict):
            raise TranscribeError(f"Resposta inesperada da {self.nome}.")
        return d

    @staticmethod
    def _check_file(path: str) -> None:
        if not path or not os.path.isfile(path):
            raise TranscribeError("Arquivo de áudio/vídeo não encontrado.")


# ── OpenAI (e servidores compatíveis) ──────────────────────────────────────
class OpenAITranscriber(_HTTPTranscriber):
    name = "openai"
    nome = "OpenAI"
    env = "OPENAI_API_KEY"

    def __init__(self, key, model, base_url: str = OPENAI_URL, **kw):
        super().__init__(key, model, **kw)
        b = (base_url or OPENAI_URL).rstrip("/")
        self.endpoint = b if b.endswith("/audio/transcriptions") else (
            b + ("/audio/transcriptions" if b.endswith("/v1") else "/v1/audio/transcriptions"))
        self.requires_key = base_url == OPENAI_URL

    def _headers(self):
        if self.requires_key:
            return {"Authorization": f"Bearer {self._need_key()}"}
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def transcribe(self, path, model=None, language="auto", on_sub=None):
        self._check_file(path)
        if self.requires_key and os.path.getsize(path) > OPENAI_MAX_BYTES:
            raise TranscribeError("O arquivo passa de 25 MB, o limite da OpenAI para transcrição.")
        modelo = model or self.model
        verbose = modelo == "whisper-1" or not self.requires_key
        data = {"model": modelo, "response_format": "verbose_json" if verbose else "json"}
        if verbose:
            data["timestamp_granularities[]"] = "segment"
        lang = _lang(language)
        if lang:
            data["language"] = lang
        if on_sub:
            on_sub("Transcrevendo…")
        with open(path, "rb") as fh:
            files = {"file": (os.path.basename(path), fh,
                              _MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream"))}
            resp = self._call("POST", self.endpoint, headers=self._headers(), data=data, files=files,
                              rewind=fh)
        d = self._json(resp)
        return _result(d.get("text"), d.get("segments"), d.get("duration"))

    def test(self):
        if not self.requires_key:
            return {"ok": True, "model": self.model,
                    "message": "Servidor configurado (o teste completo acontece na primeira transcrição)."}
        d = self._json(self._call("GET", f"{OPENAI_URL}/models", headers=self._headers()))
        ids = {m.get("id") for m in d.get("data") or [] if isinstance(m, dict)}
        if self.model not in ids:
            return {"ok": False, "model": self.model,
                    "message": f"A chave funciona, mas o modelo {self.model} não está disponível nela."}
        return {"ok": True, "model": self.model, "message": "Conexão com a OpenAI funcionando."}


# ── Deepgram ───────────────────────────────────────────────────────────────
class DeepgramTranscriber(_HTTPTranscriber):
    name = "deepgram"
    nome = "Deepgram"
    env = "DEEPGRAM_API_KEY"

    def _headers(self, mime=None):
        h = {"Authorization": f"Token {self._need_key()}"}
        if mime:
            h["Content-Type"] = mime
        return h

    def transcribe(self, path, model=None, language="auto", on_sub=None):
        self._check_file(path)
        modelo = model or self.model
        params = {"model": modelo, "smart_format": "true", "paragraphs": "true", "utterances": "true"}
        lang = _lang(language)
        if lang:
            params["language"] = lang
        elif modelo.startswith("nova-3"):
            params["language"] = "multi"
        if on_sub:
            on_sub("Transcrevendo…")
        mime = _MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
        with open(path, "rb") as fh:
            resp = self._call("POST", f"{DEEPGRAM_URL}/listen", params=params,
                              headers=self._headers(mime), data=fh, rewind=fh)
        d = self._json(resp)
        res = d.get("results") or {}
        alt = (((res.get("channels") or [{}])[0] or {}).get("alternatives") or [{}])[0] or {}
        segs = [{"start": u.get("start"), "text": u.get("transcript")} for u in res.get("utterances") or []]
        if not segs:
            for p in ((alt.get("paragraphs") or {}).get("paragraphs") or []):
                segs += [{"start": s.get("start"), "text": s.get("text")} for s in p.get("sentences") or []]
        return _result(alt.get("transcript"), segs, (d.get("metadata") or {}).get("duration"))

    def test(self):
        self._call("GET", f"{DEEPGRAM_URL}/projects", headers=self._headers())
        return {"ok": True, "model": self.model, "message": "Conexão com a Deepgram funcionando."}


# ── AssemblyAI ─────────────────────────────────────────────────────────────
class AssemblyAITranscriber(_HTTPTranscriber):
    name = "assemblyai"
    nome = "AssemblyAI"
    env = "ASSEMBLYAI_API_KEY"

    def _headers(self, binary=False):
        h = {"authorization": self._need_key()}
        h["Content-Type"] = "application/octet-stream" if binary else "application/json"
        return h

    def transcribe(self, path, model=None, language="auto", on_sub=None):
        self._check_file(path)
        if on_sub:
            on_sub("Enviando o arquivo…")
        with open(path, "rb") as fh:
            up = self._json(self._call("POST", f"{ASSEMBLY_URL}/upload", headers=self._headers(True),
                                         data=fh, rewind=fh))
        url = up.get("upload_url")
        if not url:
            raise TranscribeError("A AssemblyAI não devolveu o endereço do arquivo enviado.")
        corpo = {"audio_url": url, "speech_models": [model or self.model]}
        lang = _lang(language)
        if lang:
            corpo["language_code"] = lang
        else:
            corpo["language_detection"] = True
        tid = self._json(self._call("POST", f"{ASSEMBLY_URL}/transcript", headers=self._headers(),
                                    json=corpo)).get("id")
        if not tid:
            raise TranscribeError("A AssemblyAI não devolveu o identificador da transcrição.")
        if on_sub:
            on_sub("Transcrevendo…")
        deadline = self._clock() + self.poll_timeout
        while True:
            d = self._json(self._call("GET", f"{ASSEMBLY_URL}/transcript/{tid}", headers=self._headers()))
            st = d.get("status")
            if st == "completed":
                break
            if st == "error":
                raise TranscribeError("A AssemblyAI não conseguiu transcrever o arquivo.")
            if self._clock() >= deadline:
                raise TranscribeError("A AssemblyAI demorou demais para transcrever.")
            self._sleep(self.poll_interval)
        sents = self._json(self._call("GET", f"{ASSEMBLY_URL}/transcript/{tid}/sentences",
                                      headers=self._headers())).get("sentences") or []
        segs = [{"start": (s.get("start") or 0) / 1000.0, "text": s.get("text")} for s in sents]
        return _result(d.get("text"), segs, d.get("audio_duration"))

    def test(self):
        self._call("GET", f"{ASSEMBLY_URL}/transcript", headers=self._headers(), params={"limit": 1})
        return {"ok": True, "model": self.model, "message": "Conexão com a AssemblyAI funcionando."}


# ── Whisper interno ────────────────────────────────────────────────────────
class InternalTranscriber:
    """Whisper do próprio app (carousel.deps()['transcribe']) ou, com `url`, um servidor
    compatível com a API de transcrição da OpenAI."""
    name = "internal"

    def __init__(self, model: str = "turbo", url: str = "", key: str | None = None, session=None):
        self.model = model or "turbo"
        self.url = (url or "").strip()
        self.key = key or None
        self.session = session

    def _remote(self):
        return OpenAITranscriber(self.key, self.model, base_url=self.url, session=self.session)

    def transcribe(self, path, model=None, language="auto", on_sub=None):
        if self.url:
            res = self._remote().transcribe(path, model or self.model, language, on_sub)
        else:
            from .. import deps
            fn = deps().get("transcribe")
            if fn is None:
                raise TranscribeUnavailable("A transcrição não está disponível nesta instalação.")
            bruto = fn(path, model or self.model, language or "auto", on_sub)
            if isinstance(bruto, dict):
                res = _result(bruto.get("text"), bruto.get("segments"), bruto.get("duration"))
            else:
                res = _result(bruto or "")
        if res["duration"] is None:
            res["duration"] = _probe(path)
        return res

    def test(self):
        if self.url:
            return self._remote().test()
        from .. import deps
        if deps().get("transcribe") is None:
            raise TranscribeUnavailable("O Whisper interno não está disponível nesta instalação.")
        return {"ok": True, "model": self.model, "message": "Whisper interno disponível (sem custo)."}


def get(provider: str, key: str | None = None, model: str | None = None, url: str = "", session=None):
    if provider == "internal":
        return InternalTranscriber(model or "turbo", url=url, key=key, session=session)
    if provider == "openai":
        return OpenAITranscriber(key, model or "whisper-1", session=session)
    if provider == "deepgram":
        return DeepgramTranscriber(key, model or "nova-3", session=session)
    if provider == "assemblyai":
        return AssemblyAITranscriber(key, model or "universal-3-5-pro", session=session)
    raise TranscribeUnavailable(f"Provedor de transcrição desconhecido: {provider or '(vazio)'}.")
