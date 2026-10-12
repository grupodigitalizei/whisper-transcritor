"""IA de texto: Anthropic (SDK, via llm.LLM), OpenAI e Gemini (HTTP puro) e FakeLLM.

Interface comum:
    parse(system, blocks, model_cls, effort, max_tokens=16000) -> (obj pydantic, {input_tokens, output_tokens})
    complete(system, blocks, max_tokens=8000) -> (texto, usage)
    test() -> {ok, message, model}
`blocks` vem no formato da Anthropic ({"type":"text"} e {"type":"image","source":{base64}}) e é
convertido para cada provedor. Erros viram as exceções de carousel.llm (mensagens em PT, sem chave).

Documentação consultada em 2026-10-11:
- OpenAI Chat Completions: developers.openai.com/api/docs/guides/structured-outputs,
  developers.openai.com/api/docs/guides/images-vision.md, developers.openai.com/api/docs/guides/error-codes,
  developers.openai.com/api/docs/models e os tipos do SDK oficial github.com/openai/openai-python
  (completion_create_params, chat_completion, response_format_json_schema, resources/models).
  `max_completion_tokens` (max_tokens está depreciado); recusa em message.refusal; finish_reason
  "length"; usage.prompt_tokens/completion_tokens. Teste: GET /v1/models.
  NÃO VERIFICADO: a página de referência do endpoint (404 via WebFetch) — campos tirados do SDK.
- Gemini generateContent: ai.google.dev/api/generate-content,
  ai.google.dev/gemini-api/docs/generate-content/structured-output, ai.google.dev/api/models.
  Cabeçalho x-goog-api-key; systemInstruction; parts com inlineData{mimeType,data};
  generationConfig.responseMimeType + responseJsonSchema (documentado; o Google já aponta
  `responseFormat` como substituto); usageMetadata.promptTokenCount/candidatesTokenCount/
  thoughtsTokenCount; finishReason; promptFeedback.blockReason. Teste: GET /v1beta/models.
  NÃO VERIFICADO: códigos HTTP de erro específicos do generateContent; se os tokens de pensamento
  contam em maxOutputTokens. Nada foi exercitado contra a API real (sem chave nesta tarefa).
"""
from __future__ import annotations

import copy
import time

from pydantic import ValidationError

from ..llm import (FakeLLM, LLM, LLMAuthError, LLMBadOutput, LLMError, LLMRateLimit, LLMRefusal,
                   LLMTruncated, LLMUnavailable, NaoConfigurado, sanitize)
from . import NetworkError, error_detail, json_of, request

OPENAI_URL = "https://api.openai.com/v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
TIMEOUT = 120
_GEMINI_BLOCK = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY"}


# ── utilidades ─────────────────────────────────────────────────────────────
def strict_schema(model_cls) -> dict:
    """JSON Schema do modelo pydantic no modo strict: todo objeto com additionalProperties=false
    e todos os campos em required; sem `default`."""
    schema = copy.deepcopy(model_cls.model_json_schema())

    def walk(node):
        if isinstance(node, dict):
            node.pop("default", None)
            if node.get("type") == "object" and isinstance(node.get("properties"), dict):
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(schema)
    return schema


def _scrub(msg: str, key: str | None) -> str:
    out = sanitize(msg)
    if key and len(key) >= 8:
        out = out.replace(key, "***")
    return out


def _map_http(resp, nome: str, key: str | None) -> LLMError:
    code = getattr(resp, "status_code", 0)
    detalhe = _scrub(error_detail(resp), key)
    d = json_of(resp)
    err = d.get("error") if isinstance(d, dict) else None
    tipo = (err.get("type") or err.get("code") or "") if isinstance(err, dict) else ""
    if code in (401, 403):
        return LLMAuthError(f"A chave da {nome} é inválida ou não tem permissão para este modelo.")
    if code == 402 or "insufficient_quota" in str(tipo) or "exhausted" in str(tipo):
        return LLMError(f"A conta da {nome} está sem créditos.")
    if code == 429:
        return LLMRateLimit(f"Limite de uso da {nome} atingido. Tente de novo em instantes.")
    if code >= 500:
        return LLMUnavailable(f"A {nome} está indisponível (HTTP {code}).")
    return LLMError(f"A {nome} recusou a requisição (HTTP {code}): {detalhe}".rstrip(": "))


def _validate(model_cls, texto: str, nome: str):
    try:
        return model_cls.model_validate_json(texto)
    except (ValidationError, ValueError):
        raise LLMBadOutput(f"A {nome} devolveu uma resposta fora do formato esperado.") from None


def _to_openai(blocks) -> list[dict]:
    out = []
    for b in blocks or []:
        if b.get("type") == "text":
            out.append({"type": "text", "text": b.get("text", "")})
        elif b.get("type") == "image":
            src = b.get("source") or {}
            out.append({"type": "image_url", "image_url": {
                "url": f"data:{src.get('media_type', 'image/jpeg')};base64,{src.get('data', '')}"}})
    return out


def _to_gemini(blocks) -> list[dict]:
    out = []
    for b in blocks or []:
        if b.get("type") == "text":
            out.append({"text": b.get("text", "")})
        elif b.get("type") == "image":
            src = b.get("source") or {}
            out.append({"inlineData": {"mimeType": src.get("media_type", "image/jpeg"),
                                       "data": src.get("data", "")}})
    return out


class _HTTPText:
    nome = ""
    env = ""

    def __init__(self, key: str | None, model: str, session=None, timeout: float = TIMEOUT,
                 sleep=time.sleep):
        self.key = key or None
        self.model = model
        self.session = session
        self.timeout = timeout
        self._sleep = sleep

    def _need_key(self) -> str:
        if not self.key:
            raise NaoConfigurado(f"A chave da {self.nome} não está configurada. Informe em "
                                 f"Configurações de IA ou em {self.env} no .env.")
        return self.key

    def _call(self, method, url, **kw):
        try:
            resp = request(self.session, method, url, timeout=self.timeout, sleep=self._sleep, **kw)
        except NetworkError:
            raise LLMUnavailable(f"Não foi possível falar com a {self.nome} (conexão/tempo esgotado).") from None
        if getattr(resp, "status_code", 0) >= 400:
            raise _map_http(resp, self.nome, self.key)
        d = json_of(resp)
        if not isinstance(d, dict):
            raise LLMBadOutput(f"Resposta inesperada da {self.nome}.")
        return d


# ── OpenAI ─────────────────────────────────────────────────────────────────
class OpenAIText(_HTTPText):
    name = "openai"
    nome = "OpenAI"
    env = "OPENAI_API_KEY"

    def _headers(self):
        return {"Authorization": f"Bearer {self._need_key()}", "Content-Type": "application/json"}

    def _chat(self, system, blocks, max_tokens, response_format=None):
        payload = {"model": self.model, "max_completion_tokens": max_tokens,
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": _to_openai(blocks)}]}
        if response_format:
            payload["response_format"] = response_format
        d = self._call("POST", f"{OPENAI_URL}/chat/completions", headers=self._headers(), json=payload)
        ch = (d.get("choices") or [{}])[0] or {}
        msg = ch.get("message") or {}
        u = d.get("usage") or {}
        usage = {"input_tokens": int(u.get("prompt_tokens") or 0),
                 "output_tokens": int(u.get("completion_tokens") or 0)}
        if msg.get("refusal"):
            raise LLMRefusal("A IA recusou este conteúdo.")
        texto = msg.get("content") or ""
        if ch.get("finish_reason") == "length" and (response_format or not texto.strip()):
            raise LLMTruncated("A resposta da IA foi cortada por ser longa demais.")
        if ch.get("finish_reason") == "content_filter":
            raise LLMRefusal("A IA recusou este conteúdo (filtro de conteúdo).")
        return texto, usage

    def parse(self, system, blocks, model_cls, effort="low", max_tokens=16000):
        rf = {"type": "json_schema", "json_schema": {
            "name": (model_cls.__name__ or "saida")[:64], "strict": True,
            "schema": strict_schema(model_cls)}}
        texto, usage = self._chat(system, blocks, max_tokens, rf)
        return _validate(model_cls, texto, self.nome), usage

    def complete(self, system, blocks, max_tokens=8000):
        return self._chat(system, blocks, max_tokens)

    def test(self):
        d = self._call("GET", f"{OPENAI_URL}/models", headers=self._headers())
        ids = {m.get("id") for m in d.get("data") or [] if isinstance(m, dict)}
        if self.model not in ids:
            return {"ok": False, "model": self.model,
                    "message": f"A chave funciona, mas o modelo {self.model} não está disponível nela."}
        return {"ok": True, "model": self.model, "message": "Conexão com a OpenAI funcionando."}


# ── Gemini ─────────────────────────────────────────────────────────────────
class GeminiText(_HTTPText):
    name = "gemini"
    nome = "Gemini"
    env = "GEMINI_API_KEY"

    def _headers(self):
        return {"x-goog-api-key": self._need_key(), "Content-Type": "application/json"}

    def _generate(self, system, blocks, max_tokens, schema=None):
        gen = {"maxOutputTokens": max_tokens}
        if schema is not None:
            gen.update(responseMimeType="application/json", responseJsonSchema=schema)
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": _to_gemini(blocks)}],
                   "generationConfig": gen}
        d = self._call("POST", f"{GEMINI_URL}/models/{self.model}:generateContent",
                       headers=self._headers(), json=payload)
        u = d.get("usageMetadata") or {}
        usage = {"input_tokens": int(u.get("promptTokenCount") or 0),
                 "output_tokens": int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0)}
        bloqueio = (d.get("promptFeedback") or {}).get("blockReason")
        cands = d.get("candidates") or []
        if bloqueio or not cands:
            raise LLMRefusal("A IA recusou este conteúdo" + (f" ({bloqueio})." if bloqueio else "."))
        c = cands[0] or {}
        motivo = c.get("finishReason")
        if motivo in _GEMINI_BLOCK:
            raise LLMRefusal(f"A IA recusou este conteúdo ({motivo}).")
        parts = (c.get("content") or {}).get("parts") or []
        texto = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
        if motivo == "MAX_TOKENS" and (schema is not None or not texto.strip()):
            raise LLMTruncated("A resposta da IA foi cortada por ser longa demais.")
        return texto, usage

    def parse(self, system, blocks, model_cls, effort="low", max_tokens=16000):
        texto, usage = self._generate(system, blocks, max_tokens, strict_schema(model_cls))
        return _validate(model_cls, texto, self.nome), usage

    def complete(self, system, blocks, max_tokens=8000):
        return self._generate(system, blocks, max_tokens)

    def test(self):
        d = self._call("GET", f"{GEMINI_URL}/models", headers=self._headers(),
                       params={"pageSize": 1000})
        nomes = {str(m.get("name", "")).split("/")[-1] for m in d.get("models") or [] if isinstance(m, dict)}
        if self.model not in nomes:
            return {"ok": False, "model": self.model,
                    "message": f"A chave funciona, mas o modelo {self.model} não está disponível nela."}
        return {"ok": True, "model": self.model, "message": "Conexão com o Gemini funcionando."}


# ── fábrica ────────────────────────────────────────────────────────────────
def get(provider: str, key: str | None = None, model: str | None = None, session=None):
    """Provedor de texto pronto para uso (chave/modelo da configuração de IA)."""
    if provider == "fake":
        return FakeLLM()
    if provider == "anthropic":
        return LLM(key=key, model=model)
    if provider == "openai":
        return OpenAIText(key, model or "gpt-6-astra", session=session)
    if provider == "gemini":
        return GeminiText(key, model or "gemini-3.8-flash", session=session)
    raise NaoConfigurado(f"Provedor de texto desconhecido: {provider or '(vazio)'}.")
