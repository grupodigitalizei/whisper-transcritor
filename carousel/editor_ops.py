"""Operações de edição por IA (reescrever, traduzir, capas, nota, otimizar, legenda).

Todas recebem o documento `doc` (dict, como vem de store.get) e `llm=None` (usa get_llm()) e
devolvem `(resultado, usage)`. NENHUMA grava no store: quem decide é a rota.
Erros de validação -> EditError (ValueError; a rota devolve 400/422). Sem chave e sem FakeLLM ->
llm.NaoConfigurado propaga (a rota devolve 503); demais erros da IA propagam como llm.LLMError
(`.http_status`).
"""
from __future__ import annotations

import re
import unicodedata

from . import config, prompts
from .styles import TONES

ACTIONS = ("regenerar", "melhorar", "gancho", "encurtar", "viral", "tom", "livre")
CAPTION_TONES = tuple(prompts.TONS_LEGENDA)
MAX_INSTRUCTION = 500
MAX_LANGUAGE = 40
MAX_HASHTAGS = 5
MIN_COVERS, MAX_COVERS = 3, 5

MSG_TRADUCAO = "A IA não devolveu a tradução completa. Tente novamente."
MSG_OTIMIZAR = "A IA não devolveu o carrossel completo. Tente novamente."
MSG_HANDLE = "Preencha seu @ do Instagram na identidade antes de gerar a legenda."
MSG_CAPAS = "A IA não devolveu alternativas de capa suficientes. Tente novamente."


class EditError(ValueError):
    """Pedido inválido ou resposta da IA inutilizável (mensagem em PT, pronta para o usuário)."""


def _llm(llm):
    if llm is not None:
        return llm
    from .llm import get_llm
    return get_llm()


def _idioma(doc: dict) -> str:
    return (doc.get("language") or "").strip() or "pt-BR"


def _slides(doc: dict) -> list[dict]:
    return list(doc.get("slides") or [])


def _hl(title: str, highlight: str) -> str:
    """Highlight só vale se aparece literalmente (sem diferenciar maiúsculas) no título."""
    h = (highlight or "").strip()
    return h if h and h.lower() in (title or "").lower() else ""


def _edit_dict(title: str, body: str, highlight: str) -> dict:
    return {"title": title, "body": body, "highlight": _hl(title, highlight)}


def _same_slides(doc: dict, out_slides, msg: str) -> list[dict]:
    ids = [str(s.get("id", "")) for s in _slides(doc)]
    if [s.id for s in out_slides] != ids:
        raise EditError(msg)
    return [{"id": s.id, **_edit_dict(s.title, s.body, s.highlight)} for s in out_slides]


def _need_slides(doc: dict) -> None:
    if not _slides(doc):
        raise EditError("O carrossel não tem slides.")


# ── reescrever ─────────────────────────────────────────────────────────────
def rewrite(doc: dict, slide_id: str, action: str, tone: str | None = None,
            instruction: str | None = None, llm=None):
    if action not in ACTIONS:
        raise EditError(f"Ação inválida: {action}.")
    if action == "tom" and tone not in TONES:
        raise EditError("Tom inválido.")
    if action == "livre":
        instruction = (instruction or "").strip()
        if not instruction:
            raise EditError("Escreva a instrução para a IA.")
        if len(instruction) > MAX_INSTRUCTION:
            raise EditError(f"A instrução passa de {MAX_INSTRUCTION} caracteres.")
    idx = next((i for i, s in enumerate(_slides(doc)) if s.get("id") == slide_id), None)
    if idx is None:
        raise KeyError(slide_id)
    system = prompts.system_reescrever(action, _idioma(doc), tom=tone, instrucao=instruction)
    blocks = prompts.build_edit_blocks(doc, slide_index=idx + 1)
    out, usage = _llm(llm).parse(system, blocks, prompts.SlideEdit, config.effort("rewrite"))
    return _edit_dict(out.title, out.body, out.highlight), usage


# ── traduzir ───────────────────────────────────────────────────────────────
def translate(doc: dict, language: str, llm=None):
    language = re.sub(r"\s+", " ", (language or "")).strip()
    if not language:
        raise EditError("Escolha o idioma da tradução.")
    if len(language) > MAX_LANGUAGE:
        raise EditError("Idioma inválido.")
    _need_slides(doc)
    system = prompts.system_traduzir(language)
    blocks = prompts.build_edit_blocks(doc)
    out, usage = _llm(llm).parse(system, blocks, prompts.TraducaoOut, config.effort("translate"))
    slides = _same_slides(doc, out.slides, MSG_TRADUCAO)
    return {"title": out.title, "slides": slides}, usage


# ── capas ──────────────────────────────────────────────────────────────────
def covers(doc: dict, llm=None):
    _need_slides(doc)
    system = prompts.system_capas(_idioma(doc))
    blocks = prompts.build_edit_blocks(doc)
    out, usage = _llm(llm).parse(system, blocks, prompts.CapasOut, config.effort("covers"))
    capas = [_edit_dict(c.title, c.body, c.highlight) for c in out.capas]
    if len(capas) < MIN_COVERS:
        raise EditError(MSG_CAPAS)
    return {"capas": capas[:MAX_COVERS]}, usage


# ── nota ───────────────────────────────────────────────────────────────────
def _nota(v) -> int:
    try:
        return max(0, min(100, int(round(float(v)))))
    except (TypeError, ValueError):
        return 0


def score(doc: dict, llm=None):
    _need_slides(doc)
    system = prompts.system_score(_idioma(doc))
    blocks = prompts.build_edit_blocks(doc)
    out, usage = _llm(llm).parse(system, blocks, prompts.Score, config.effort("score"))
    return {"gancho": _nota(out.gancho), "clareza": _nota(out.clareza),
            "curiosidade": _nota(out.curiosidade), "valor": _nota(out.valor),
            "cta": _nota(out.cta), "comentario": (out.comentario or "").strip()}, usage


# ── otimizar ───────────────────────────────────────────────────────────────
def optimize(doc: dict, llm=None):
    _need_slides(doc)
    system = prompts.system_otimizar(_idioma(doc))
    blocks = prompts.build_edit_blocks(doc)
    out, usage = _llm(llm).parse(system, blocks, prompts.OtimizarOut, config.effort("optimize"))
    return {"slides": _same_slides(doc, out.slides, MSG_OTIMIZAR)}, usage


# ── legenda ────────────────────────────────────────────────────────────────
def normalize_hashtags(tags, limit: int = MAX_HASHTAGS) -> list[str]:
    """minúsculas, sem acento, sem '#', sem duplicadas/vazias, até `limit`."""
    vistos, out = set(), []
    for t in tags or []:
        s = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
        s = re.sub(r"[^a-z0-9_]", "", s)
        if s and s not in vistos:
            vistos.add(s)
            out.append(s)
        if len(out) >= limit:
            break
    return out


def caption(doc: dict, tone: str, llm=None):
    if tone not in CAPTION_TONES:
        raise EditError("Tom de legenda inválido.")
    ident = doc.get("identity") or {}
    handle = (ident.get("handle") if isinstance(ident, dict) else getattr(ident, "handle", "")) or ""
    handle = handle.strip().lstrip("@").strip()
    if not handle:
        raise EditError(MSG_HANDLE)
    _need_slides(doc)
    system = prompts.system_legenda(handle, tone, _idioma(doc))
    blocks = prompts.build_edit_blocks(doc)
    out, usage = _llm(llm).parse(system, blocks, prompts.LegendaOut, config.effort("caption"))
    return {"caption": (out.caption or "").strip(), "hashtags": normalize_hashtags(out.hashtags)}, usage
