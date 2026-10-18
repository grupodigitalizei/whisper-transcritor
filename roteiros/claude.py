"""Uma resposta do Claude na conversa do roteiro, com streaming.

    run(key=..., model=..., effort=..., system_text=..., history=[...], web=..., max_searches=...,
        on_text=cb, on_status=cb, check_cancel=cb) -> Turno

- Sistema: INICIAR_AQUI + V7 com marcador de cache explícito (1 h) e cache automático no
  histórico (mesmo TTL), para os ajustes reaproveitarem o método já lido.
- Internet: web_search e web_fetch são ferramentas do servidor da Anthropic. Este servidor
  não busca nada (sem risco de SSRF aqui): o link colado pelo usuário é aberto lá.
- pause_turn (a busca pausou o turno): a resposta parcial entra no histórico e a chamada é
  refeita, até MAX_CONTINUACOES vezes. Cada chamada vira uma parte do turno.
- Histórico sem edição: os blocos de cada resposta (texto, thinking, resultados de busca)
  são gravados como vieram e reenviados iguais (regra do "preserved thinking" das versões 5.x).
- Recusa: fallbacks="default" (beta), como em carousel/llm.py; se ainda assim recusar,
  LLMRefusal com mensagem clara.
- Thinking: Opus/Sonnet 5.5 pensam sempre (adaptativo); o esforço controla a profundidade.
  Haiku 4.5 não aceita esforço: vai sem thinking e sem effort.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from carousel import config as car_config
from carousel.jobs import Cancelled
from carousel.llm import (LLM, LLMAuthError, LLMError, LLMRateLimit, LLMRefusal, LLMTruncated,
                          NaoConfigurado, sanitize)

from . import settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_CONTINUACOES = 5
TIMEOUT_S = 900          # uma resposta longa com esforço alto e buscas pode levar minutos
CACHE = {"type": "ephemeral", "ttl": "1h"}


@dataclass
class Parte:
    content: list
    text: str
    stop_reason: str | None
    usage: dict
    model: str


@dataclass
class Turno:
    partes: list = field(default_factory=list)
    sources: list = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.partes)

    @property
    def usage(self) -> dict:
        tot = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0,
               "cache_read_input_tokens": 0, "web_search_requests": 0, "web_fetch_requests": 0}
        for p in self.partes:
            for k in tot:
                tot[k] += int(p.usage.get(k) or 0)
        return tot

    @property
    def stop_reason(self) -> str | None:
        return self.partes[-1].stop_reason if self.partes else None


def billable_units(u: dict) -> int:
    """Unidades para o relatório de uso (preço único por milhão de tokens): entrada, escrita
    em cache e saída inteiras; leitura em cache a 10% (é cobrada bem mais barata)."""
    return int((u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
               + (u.get("output_tokens") or 0) + round((u.get("cache_read_input_tokens") or 0) * 0.1))


def tools_for(model: str, web: bool, max_searches: int) -> list:
    ver = settings.MODELS[model]["web"]
    if not web or not ver:          # provedor sem internet (Infinite Model) nunca recebe ferramentas
        return []
    busca = "web_search_20260209" if ver == "20260209" else "web_search_20250305"
    leitura = "web_fetch_20260209" if ver == "20260209" else "web_fetch_20250910"
    return [{"type": busca, "name": "web_search", "max_uses": max_searches},
            {"type": leitura, "name": "web_fetch", "max_uses": max_searches}]


def request_kwargs(model: str, effort: str, system_text: str, messages: list, web: bool,
                   max_searches: int) -> dict:
    caps = settings.MODELS[model]
    kw = dict(model=model, max_tokens=caps["max_tokens"],
              system=[{"type": "text", "text": system_text, "cache_control": dict(CACHE)}],
              messages=messages, cache_control=dict(CACHE))
    if caps["effort"]:
        kw["output_config"] = {"effort": effort}
    tools = tools_for(model, web, max_searches)
    if tools:
        kw["tools"] = tools
    return kw


def _usage_dict(u) -> dict:
    out = {k: int(getattr(u, k, 0) or 0) for k in
           ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    stu = getattr(u, "server_tool_use", None)
    out["web_search_requests"] = int(getattr(stu, "web_search_requests", 0) or 0) if stu else 0
    out["web_fetch_requests"] = int(getattr(stu, "web_fetch_requests", 0) or 0) if stu else 0
    return out


def _dump(block) -> dict:
    if isinstance(block, dict):
        return block
    return block.model_dump(mode="json", exclude_none=True)


def _sources_of(content: list) -> list:
    """Fontes citadas: resultados de busca e citações dos blocos de texto (url + título)."""
    vistos, out = set(), []

    def add(url, title):
        url = str(url or "").strip()
        if not url.lower().startswith(("http://", "https://")) or url in vistos:
            return
        vistos.add(url)
        out.append({"url": url[:2000], "title": str(title or url)[:300]})

    for b in content:
        t = b.get("type")
        if t == "text":
            for c in b.get("citations") or []:
                add(c.get("url"), c.get("title"))
        elif t == "web_search_tool_result":
            res = b.get("content")
            if isinstance(res, list):
                for r in res:
                    add(r.get("url"), r.get("title"))
        elif t == "web_fetch_tool_result":
            res = b.get("content") or {}
            if isinstance(res, dict):
                add(res.get("url"), (res.get("content") or {}).get("title") if isinstance(
                    res.get("content"), dict) else None)
    return out


def _make_client(key: str, base_url: str | None = None):
    import anthropic  # lazy, igual ao carousel/llm.py
    return anthropic.Anthropic(api_key=key, base_url=base_url, timeout=TIMEOUT_S, max_retries=1)


# Erros do Infinite Model (https://docs.infinitemodel.app/erros): o código vem no corpo da resposta.
_ERROS_IM = {
    "missing_api_key": "Falta a chave do Infinite Model. O admin coloca em Roteiros → Configurações.",
    "invalid_api_key": "A chave do Infinite Model não existe ou foi revogada. Gere outra no painel deles.",
    "ip_not_allowed": "O IP deste servidor não é o autorizado para a chave do Infinite Model. Atualize o "
                      "IP no painel deles (Chaves e IP).",
    "inactive_plan": "O plano do Infinite Model não está ativo (nunca ativado ou vencido).",
    "tier_not_allowed": "Este modelo não está incluído no seu plano do Infinite Model (o Fable 5.1 é só "
                        "do plano Max).",
}


def map_error(e: Exception, provider: str = "anthropic") -> Exception:
    """Erro do SDK em exceção do carousel, com mensagens do provedor certo."""
    if provider == "infinitemodel":
        corpo = getattr(e, "body", None)
        codigo = ""
        if isinstance(corpo, dict):
            err = corpo.get("error") if isinstance(corpo.get("error"), dict) else corpo
            codigo = str(err.get("type") or err.get("code") or "")
        texto = codigo or str(getattr(e, "message", "") or "")
        for k, msg in _ERROS_IM.items():
            if k in texto:
                return (LLMAuthError if k in ("missing_api_key", "invalid_api_key", "ip_not_allowed")
                        else LLMError)(msg)
        status = getattr(e, "status_code", None)
        if status == 429:
            tem_espera = bool(getattr(getattr(e, "response", None), "headers", {}).get("retry-after"))
            return LLMRateLimit("Limite do Infinite Model atingido. " + (
                "Espere alguns minutos e tente de novo." if tem_espera else
                "O saldo ou crédito do mês acabou: recarregue no painel deles."))
    return LLM._map_error(e)


def _stream_ctx(client, model: str, kw: dict):
    if settings.MODELS[model]["fallback"] and car_config.fallback_enabled() and hasattr(client, "beta"):
        return client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kw)
    return client.messages.stream(**kw)


def run(*, key: str | None, model: str, effort: str, system_text: str, history: list, web: bool,
        max_searches: int, on_text=None, on_status=None, check_cancel=None, client=None) -> Turno:
    if model not in settings.MODELS:
        raise LLMError("Modelo não disponível neste módulo.")
    provider = settings.provider_of(model)
    if client is None:
        if not key:
            raise NaoConfigurado("Falta a chave da API do " + settings.PROVIDERS[provider]["label"]
                                 + ". O admin coloca em Roteiros → Configurações.")
        client = _make_client(key, settings.base_url(provider))
    messages = list(history)
    turno = Turno()
    for _ in range(MAX_CONTINUACOES + 1):
        kw = request_kwargs(model, effort, system_text, messages, web, max_searches)
        try:
            with _stream_ctx(client, model, kw) as stream:
                for ev in stream:
                    if check_cancel:
                        check_cancel()
                    et = getattr(ev, "type", "")
                    if et == "text" and on_text:
                        on_text(getattr(ev, "text", "") or "")
                    elif et == "content_block_start" and on_status:
                        cb = getattr(ev, "content_block", None)
                        if getattr(cb, "type", "") == "server_tool_use":
                            nome = getattr(cb, "name", "")
                            on_status("Lendo o link…" if nome == "web_fetch" else "Pesquisando na internet…")
                final = stream.get_final_message()
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 — mapeado para as exceções do carousel
            raise map_error(e, provider) from None
        content = [_dump(b) for b in (getattr(final, "content", None) or [])]
        texto = "".join(b.get("text") or "" for b in content if b.get("type") == "text")
        stop = getattr(final, "stop_reason", None)
        parte = Parte(content=content, text=texto, stop_reason=stop,
                      usage=_usage_dict(getattr(final, "usage", None)),
                      model=getattr(final, "model", None) or model)
        turno.partes.append(parte)
        turno.sources.extend(s for s in _sources_of(content) if s not in turno.sources)
        if stop == "refusal":
            det = getattr(final, "stop_details", None)
            cat = getattr(det, "category", None) if det else None
            raise LLMRefusal("O Claude recusou este pedido" + (f" ({cat})." if cat else ".")
                             + " Reformule a história ou o pedido e tente de novo.")
        if stop == "pause_turn":
            messages.append({"role": "assistant", "content": content})
            if on_status:
                on_status("Continuando a pesquisa…")
            continue
        if stop == "max_tokens" and not turno.text.strip():
            raise LLMTruncated("A resposta foi cortada antes de começar. Tente com esforço menor.")
        return turno
    raise LLMError("A pesquisa não terminou depois de várias tentativas. Tente de novo ou "
                   "desligue a internet nesta mensagem.")


# ── simulado (CARROSSEL_LLM=fake): testes e uso sem chave ──────────────────────
class FakeClient:
    """Imita client.messages.stream com respostas fixas e determinísticas."""

    def __init__(self):
        self.calls: list = []
        self.messages = self
        self.beta = self

    def stream(self, **kw):
        kw.pop("betas", None)
        kw.pop("fallbacks", None)
        self.calls.append(kw)
        return _FakeStream(kw)


class _Ev:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _FakeStream:
    def __init__(self, kw):
        msgs = kw.get("messages") or []
        ultima = msgs[-1] if msgs else {}
        txt = ""
        for b in ultima.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "text":
                txt += b.get("text") or ""
        primeira = sum(1 for m in msgs if m.get("role") == "user") == 1
        if primeira:
            self.text = ("Entendi assim (resposta simulada):\n\n- **História:** conforme o formulário\n"
                         "- **Quem a gente vai admirar:** o herói da história\n\n"
                         "Se estiver tudo certo, responda **pode fazer**.")
        elif "pode fazer" in txt.lower():
            self.text = ("## (A) Ficha da pauta\n\nRoteiro simulado.\n\n## (C) Roteiro pronto para gravar\n\n"
                         "Esse homem fez o que ninguém esperava. Gente, eu fiquei pensando nisso o dia todo.")
        else:
            self.text = "Ajuste simulado aplicado: " + txt.strip()[:200]
        self.model = kw.get("model")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for i in range(0, len(self.text), 40):
            yield _Ev(type="text", text=self.text[i:i + 40])

    def get_final_message(self):
        u = _Ev(input_tokens=1200, output_tokens=len(self.text) // 4, cache_creation_input_tokens=0,
                cache_read_input_tokens=0, server_tool_use=None)
        return _Ev(content=[{"type": "text", "text": self.text}], stop_reason="end_turn", usage=u,
                   model=self.model, stop_details=None)


def clean_error(e: Exception) -> str:
    return sanitize(str(e) or type(e).__name__)[:300]
