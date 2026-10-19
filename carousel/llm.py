"""Cliente da LLM (Anthropic) e FakeLLM para testes/uso sem custo.

VERIFICADO no SDK instalado (anthropic 1.11.0, via inspect.signature):
- Messages.parse(*, max_tokens, messages, model, output_config, output_format, system, ...)
  -> ParsedMessage; o resultado fica em `.parsed_output`. `output_format=<classe pydantic>` é o
  caminho oficial (o SDK monta output_config.format sozinho); o esforço vai em
  `output_config={"effort": "low|medium|high|xhigh|max"}`. NÃO se passa temperature/top_p.
- beta.messages.parse ACEITA `fallbacks` (Literal["default"] ou lista) e `betas`, junto com
  output_format/output_config. "server-side-fallback-2026-07-01" está na lista de betas do SDK.
  Logo: LLM.fallback_supported = True; é usado quando config.fallback_enabled() e o cliente tem
  `.beta`. (Não foi possível exercitar contra a API real: sem rede/chave nesta tarefa.)
- Limitação do SDK: parse() valida o JSON de TODO bloco de texto e levanta pydantic.ValidationError
  quando o JSON está truncado (stop_reason=max_tokens). Por isso a ValidationError na 1ª chamada
  é tratada como truncamento provável: 1 nova tentativa com max_tokens=32000.
- Exceções: AuthenticationError, RateLimitError, APIStatusError(.status_code), APIConnectionError
  (inclui APITimeoutError) — todas em `anthropic.*`.
- Recusa: stop_reason == "refusal", com stop_details.category (opcional).

O pacote `anthropic` só é importado dentro de funções (este módulo importa sem o SDK).
"""
from __future__ import annotations

import json
import re

from pydantic import BaseModel, ValidationError

from . import config
from .prompts import (CapasOut, LegendaOut, OtimizarOut, Score, SlideEdit, SlideEditId,
                      TraducaoOut)
from .schema import Analise, Roteiro, SlideRoteiro

FALLBACK_BETA = "server-side-fallback-2026-07-01"
RETRY_MAX_TOKENS = 32000
MSG_SEM_CHAVE = ("A chave da Anthropic não está configurada. Adicione ANTHROPIC_API_KEY ao "
                 "arquivo .env na pasta do app e reinicie.")

_KEY_RE = re.compile(r"sk-ant-[\w-]+|sk-[\w-]{16,}")


def sanitize(texto) -> str:
    """Remove chaves (Anthropic sk-ant-…, Infinite Model sk-…) de texto que possa ir para log/resposta."""
    return _KEY_RE.sub("***", str(texto))


# ── Erros (http_status = o que a rota deve devolver) ───────────────────────
class LLMError(Exception):
    http_status = 502

    def __init__(self, msg: str = ""):
        super().__init__(sanitize(msg))


class NaoConfigurado(LLMError):
    http_status = 503


class LLMAuthError(LLMError):
    http_status = 503


LLMNotConfigured = NaoConfigurado  # apelido


class LLMRefusal(LLMError):
    http_status = 422


class LLMRateLimit(LLMError):
    http_status = 429


class LLMUnavailable(LLMError):
    http_status = 502


class LLMTruncated(LLMError):
    http_status = 502


class LLMBadOutput(LLMError):
    http_status = 502


def _add_usage(total: dict, usage) -> None:
    total["input_tokens"] += int(getattr(usage, "input_tokens", 0) or 0)
    total["output_tokens"] += int(getattr(usage, "output_tokens", 0) or 0)


class LLM:
    fallback_supported = True  # beta.messages.parse aceita fallbacks/betas (verificado)
    # endereço fixo: um ANTHROPIC_BASE_URL no ambiente não desvia o provedor oficial
    base_url = "https://api.anthropic.com"
    nome = "Anthropic"

    def __init__(self, client=None, key: str | None = None, model: str | None = None):
        """key/model vêm da configuração de IA (admin); sem eles, valem as variáveis de ambiente."""
        self._client = client
        self._key = key or None
        self._model = model or None

    @property
    def model(self) -> str:
        return self._model or config.llm_model()

    def _get_client(self):
        if self._client is None:
            key = self._key or config.anthropic_key()
            if not key:
                raise NaoConfigurado(MSG_SEM_CHAVE)
            import anthropic  # lazy: o pacote importa sem o SDK
            # 1 nova tentativa (429/5xx/rede) — regra comum a todos os provedores
            self._client = anthropic.Anthropic(api_key=key, base_url=self.base_url, timeout=120,
                                               max_retries=1)
        return self._client

    def complete(self, system: str, user_blocks: list, max_tokens: int = 8000):
        """Resposta em texto livre: (texto, {input_tokens, output_tokens})."""
        client = self._get_client()
        try:
            resp = client.messages.create(model=self.model, max_tokens=max_tokens, system=system,
                                          messages=[{"role": "user", "content": user_blocks}])
        except Exception as e:
            raise self._map_error(e) from None
        usage = {"input_tokens": 0, "output_tokens": 0}
        _add_usage(usage, getattr(resp, "usage", None))
        stop = getattr(resp, "stop_reason", None)
        if stop == "refusal":
            raise LLMRefusal("A IA recusou este conteúdo.")
        texto = "".join(getattr(b, "text", "") or "" for b in (getattr(resp, "content", None) or [])
                        if getattr(b, "type", "") == "text")
        if stop == "max_tokens" and not texto.strip():
            raise LLMTruncated("A resposta da IA foi cortada por ser longa demais.")
        return texto, usage

    def test(self) -> dict:
        """Confere chave e modelo sem gerar texto (models.retrieve não consome tokens)."""
        client = self._get_client()
        try:
            client.models.retrieve(self.model)
        except Exception as e:
            raise self._map_error(e) from None
        return {"ok": True, "message": f"Conexão com {self._artigo()} {self.nome} funcionando.",
                "model": self.model}

    def _artigo(self) -> str:
        return "a" if self.nome == "Anthropic" else "o"

    def _call(self, client, system, blocks, model_cls, effort, max_tokens):
        kw = dict(model=self.model, max_tokens=max_tokens, system=system,
                  messages=[{"role": "user", "content": blocks}],
                  output_format=model_cls, output_config={"effort": effort})
        if self.fallback_supported and config.fallback_enabled() and hasattr(client, "beta"):
            return client.beta.messages.parse(betas=[FALLBACK_BETA], fallbacks="default", **kw)
        return client.messages.parse(**kw)

    def parse(self, system: str, user_blocks: list, model_cls: type[BaseModel], effort: str,
              max_tokens: int = 16000):
        """Chama o modelo e devolve (objeto validado, {input_tokens, output_tokens})."""
        client = self._get_client()
        usage = {"input_tokens": 0, "output_tokens": 0}
        tentativa_maior = False
        while True:
            try:
                resp = self._call(client, system, user_blocks, model_cls, effort, max_tokens)
            except ValidationError as e:  # JSON truncado/inválido (ver nota no topo)
                if not tentativa_maior and max_tokens < RETRY_MAX_TOKENS:
                    tentativa_maior, max_tokens = True, RETRY_MAX_TOKENS
                    continue
                raise LLMBadOutput("A IA devolveu uma resposta fora do formato esperado.") from e
            except Exception as e:
                raise self._map_error(e) from None
            _add_usage(usage, getattr(resp, "usage", None))
            stop = getattr(resp, "stop_reason", None)
            if stop == "refusal":
                cat = getattr(getattr(resp, "stop_details", None), "category", None)
                raise LLMRefusal("A IA recusou este conteúdo" + (f": {cat}" if cat else "."))
            if stop == "max_tokens":
                if not tentativa_maior and max_tokens < RETRY_MAX_TOKENS:
                    tentativa_maior, max_tokens = True, RETRY_MAX_TOKENS
                    continue
                raise LLMTruncated("A resposta da IA foi cortada por ser longa demais. "
                                   "Tente com um conteúdo menor.")
            obj = getattr(resp, "parsed_output", None)
            if obj is None:
                raise LLMBadOutput("A IA não devolveu uma resposta utilizável.")
            return obj, usage

    @staticmethod
    def _map_error(e: Exception) -> Exception:
        if isinstance(e, LLMError):
            return e
        try:
            import anthropic
        except ImportError:  # sem SDK não há exceções do SDK para mapear
            return LLMUnavailable(f"Falha ao chamar a IA: {type(e).__name__}")
        if isinstance(e, anthropic.AuthenticationError):
            return LLMAuthError("A chave da Anthropic é inválida. Confira ANTHROPIC_API_KEY no .env.")
        if isinstance(e, anthropic.PermissionDeniedError):
            return LLMAuthError("A chave da Anthropic não tem permissão para este modelo.")
        if isinstance(e, anthropic.RateLimitError):
            return LLMRateLimit("Limite de uso da Anthropic atingido. Tente de novo em instantes.")
        if isinstance(e, anthropic.APIConnectionError):
            return LLMUnavailable("Não foi possível falar com a Anthropic (conexão/tempo esgotado).")
        if isinstance(e, anthropic.APIStatusError):
            if e.status_code >= 500:
                return LLMUnavailable(f"A Anthropic está indisponível (HTTP {e.status_code}).")
            return LLMError(f"A Anthropic recusou a requisição (HTTP {e.status_code}): "
                            f"{sanitize(getattr(e, 'message', ''))[:200]}")
        return LLMUnavailable(f"Falha ao chamar a IA: {type(e).__name__}")


# ── FakeLLM ────────────────────────────────────────────────────────────────
_KINDS_7 = ["capa", "contexto", "desenvolvimento", "virada", "insight", "aplicacao", "cta"]
_CONT_RE = re.compile(r"<conteudo>\n?(.*?)\n?</conteudo>", re.S)
_SLIDE_RE = re.compile(r"^Slide (\d+) \(([^)]*)\) — Título: (.*?) \| Texto: (.*)$", re.M)


def _text_of(blocks) -> str:
    return "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")


def _sentences(texto: str) -> list[str]:
    partes = re.split(r"(?<=[.!?])\s+|\n+", texto.strip())
    return [p.strip() for p in partes if len(p.strip()) > 2]


def _short(s: str, n: int = 8) -> str:
    return " ".join(s.split()[:n]).strip(" .,;:!?") or "Carrossel"


def _highlight(title: str) -> str:
    for w in title.split():
        w2 = w.strip(".,;:!?\"'()")
        if len(w2) > 3:
            return w2
    return ""


def _slides_from(text: str) -> list[dict]:
    ids = re.search(r"Ids dos slides \(em ordem\): (.*)", text)
    id_list = [i.strip() for i in ids.group(1).split(",")] if ids else []
    out = []
    for m in _SLIDE_RE.finditer(text):
        n = int(m.group(1))
        out.append({"n": n, "kind": m.group(2), "title": m.group(3).replace(" / ", "\n"),
                    "body": m.group(4).replace(" / ", "\n"),
                    "id": id_list[n - 1] if n - 1 < len(id_list) else f"s{n}"})
    return out


class FakeLLM:
    """Respostas determinísticas e válidas para cada model_cls (sem rede, sem custo)."""
    fallback_supported = False

    def parse(self, system, user_blocks, model_cls, effort="low", max_tokens=16000):
        texto = _text_of(user_blocks)
        usage = {"input_tokens": (len(system) + len(texto)) // 4, "output_tokens": 200}
        m = _CONT_RE.search(texto)
        conteudo = m.group(1) if m else texto
        idioma = (re.search(r"Idioma de saída: (\S+)", texto) or [None, "pt-BR"])[1]
        slides = _slides_from(texto)

        if model_cls is Roteiro:
            return self._roteiro(conteudo, idioma), usage
        if model_cls is Score:
            n = max(1, len(slides))
            return Score(gancho=70 + n % 10, clareza=75, curiosidade=72, valor=74, cta=68,
                         comentario="Avaliação simulada (FakeLLM): estrutura coerente."), usage
        if model_cls is SlideEdit:
            alvo = (re.search(r"Slide alvo: (\d+)", texto) or [None, "1"])[1]
            s = next((x for x in slides if x["n"] == int(alvo)), None) or {"title": conteudo[:60], "body": ""}
            title = _short(s["title"].replace("\n", " "))
            return SlideEdit(title=title, body=_short(s["body"].replace("\n", " "), 20), highlight=_highlight(title)), usage
        if model_cls is CapasOut:
            base = _short(slides[0]["title"] if slides else conteudo, 6)
            ang = ["Você sabia?", "Ninguém conta isto", "O que muda agora", "Guarde isto"]
            capas = []
            for a in ang:
                t = f"{a} {base}"
                capas.append(SlideEdit(title=t, body="Deslize para ver.", highlight=_highlight(t)))
            return CapasOut(capas=capas), usage
        if model_cls in (TraducaoOut, OtimizarOut):
            itens = [SlideEditId(id=s["id"], title=s["title"],
                                 body=(f"[{idioma}] " + s["body"]) if model_cls is TraducaoOut else s["body"],
                                 highlight=_highlight(s["title"])) for s in slides]
            if model_cls is TraducaoOut:
                t = re.search(r"Título do carrossel: (.*)", texto)
                return TraducaoOut(title=(t.group(1).strip() if t else "Carrossel"), slides=itens), usage
            return OtimizarOut(slides=itens), usage
        if model_cls is LegendaOut:
            base = _short(slides[0]["title"] if slides else conteudo, 8)
            return LegendaOut(caption=f"{base}. Salve e compartilhe. O que você achou? Comente!",
                              hashtags=["carrossel", "conteudo", "instagram"]), usage
        raise TypeError(f"FakeLLM não conhece {getattr(model_cls, '__name__', model_cls)}")

    def complete(self, system, user_blocks, max_tokens=8000):
        """Texto livre determinístico: JSON de legenda ou de roteiro, conforme o prompt."""
        texto = _text_of(user_blocks)
        usage = {"input_tokens": (len(system) + len(texto)) // 4, "output_tokens": 300}
        if re.search(r"hashtags", texto, re.I) and re.search(r"legenda", texto, re.I):
            return json.dumps(self._legenda_json(texto), ensure_ascii=False), usage
        return json.dumps(self._roteiro_json(texto), ensure_ascii=False), usage

    def test(self):
        return {"ok": True, "message": "IA simulada (CARROSSEL_LLM=fake).", "model": "fake"}

    @staticmethod
    def _legenda_json(texto: str) -> dict:
        m = re.search(r"Slides:\s*\n(.*)", texto, re.S)
        linhas = [l.strip() for l in (m.group(1) if m else texto).splitlines() if l.strip()]
        base = _short(re.sub(r"^\d+\.\s*", "", linhas[0]) if linhas else "Carrossel", 8)
        return {"legenda": f"{base}. Salve e compartilhe. O que você achou? Comente!",
                "hashtags": ["#carrossel", "conteudo", "instagram"]}

    @staticmethod
    def _roteiro_json(texto: str) -> list:
        n = re.search(r"(\d+)\s+slides", texto)
        qtd = max(3, min(20, int(n.group(1)))) if n else 7
        m = re.search(r"Conte[uú]do:\s*\n(.*?)(?:\n\s*Anota[cç][oõ]es do autor:|\Z)", texto, re.S)
        frases = _sentences(m.group(1) if m else texto) or ["Conteúdo de exemplo."]
        kinds = ["capa"] + [_KINDS_7[1 + (i % 5)] for i in range(qtd - 2)] + ["cta"]
        out = []
        for i, kind in enumerate(kinds):
            f = frases[i % len(frases)]
            titulo, corpo = _short(f, 6), _short(frases[(i + 1) % len(frases)], 20)
            if kind == "cta":
                titulo, corpo = "Salve e compartilhe", "Envie para quem precisa ver isto."
            out.append({"tipo": kind, "titulo": titulo, "destaque": _highlight(titulo),
                        "texto": corpo, "imagem": f"Foto real ilustrando: {titulo}"})
        return out

    @staticmethod
    def _roteiro(conteudo: str, idioma: str) -> Roteiro:
        frases = _sentences(conteudo) or ["Conteúdo de exemplo."]
        slides = []
        for i, kind in enumerate(_KINDS_7):
            f = frases[i % len(frases)]
            titulo = _short(f, 7)
            corpo = frases[(i + 1) % len(frases)] if len(frases) > 1 and kind != "cta" else ""
            if kind == "cta":
                titulo, corpo = "Salve e compartilhe", "Envie para quem precisa ver isto."
            slides.append(SlideRoteiro(
                kind=kind, title=titulo, body=_short(corpo, 30) if corpo else "",
                highlight=_highlight(titulo), image_prompt=f"Foto real ilustrando: {titulo}. "
                "Espaço negativo na parte superior para texto.", image_query="people lifestyle",
                video_timestamp=float(i * 5), goal=f"Função do slide {i + 1}: {kind}.",
                image_layout="full" if i == 0 else ("none" if kind == "cta" else "half")))
        analise = Analise(assunto=_short(frases[0], 8), mensagem=frases[0], publico="Geral",
                          problema="", solucao="", argumentos=frases[:3], exemplos=[], dados=[],
                          frases=frases[:2], cta_original="", tom="direto", objetivo="informar")
        score = Score(gancho=72, clareza=78, curiosidade=70, valor=75, cta=65,
                      comentario="Roteiro simulado (FakeLLM).")
        return Roteiro(titulo=_short(frases[0], 8), idioma=idioma, tipo="educativo",
                       analise=analise, score=score, slides=slides)


def get_llm(client=None):
    """FakeLLM se CARROSSEL_LLM=fake; senão LLM (cliente injetável para testes)."""
    import os
    if client is None and (os.environ.get("CARROSSEL_LLM") or "").strip().lower() == "fake":
        return FakeLLM()
    return LLM(client=client)
