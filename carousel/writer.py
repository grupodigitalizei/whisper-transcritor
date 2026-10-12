"""Roteiro do carrossel: modo manual (sem IA de texto) e montagem do documento para store.create().

A criação com IA usa script.generate_script (prompt do roteiro do admin, handoff §7). As
funções gerar_roteiro/gerar_ou_manual (prompt interno + saída estruturada Roteiro) continuam
aqui para quem ainda as usa, mas a criação não passa mais por elas.
"""
from __future__ import annotations

import re

from . import config
from .llm import FakeLLM, get_llm
from .prompts import build_user_blocks, system_roteiro
from .schema import (Analise, Roteiro, RoteiroInvalido, Score, SlideRoteiro, new_slide_id,
                     validate_roteiro)
from .script import slides_to_doc

MIN_CHARS = 40
MANUAL_MAX_SLIDES = 8
MSG_INSUFICIENTE = "Conteúdo insuficiente para criar o carrossel."
MSG_MANUAL = "Sem IA de texto configurada: montei os slides em modo manual."
_CTA = {"pt": ("Salve e compartilhe", "Envie para quem precisa ver isto."),
        "en": ("Save and share", "Send this to someone who needs to see it."),
        "es": ("Guarda y comparte", "Envíalo a quien necesite verlo.")}


def _sum_usage(*usages: dict) -> dict:
    tot = {"input_tokens": 0, "output_tokens": 0}
    for u in usages:
        for k in tot:
            tot[k] += int((u or {}).get(k, 0) or 0)
    return tot


# ── LLM ────────────────────────────────────────────────────────────────────
def gerar_roteiro(texto: str, imagens_b64: list | None, idioma: str, llm=None):
    """Devolve (Roteiro, usage, warnings). Uma nova tentativa se a validação falhar."""
    llm = llm or get_llm()
    system = system_roteiro(idioma)
    blocos = build_user_blocks(texto, imagens_b64, idioma)
    effort = config.effort("roteiro")
    roteiro, u1 = llm.parse(system, blocos, Roteiro, effort=effort)
    try:
        r, warnings = validate_roteiro(roteiro)
        return r, _sum_usage(u1), warnings
    except RoteiroInvalido as e:
        blocos2 = list(blocos) + [{"type": "text", "text": f"Corrija: {e}"}]
    roteiro, u2 = llm.parse(system, blocos2, Roteiro, effort=effort)
    r, warnings = validate_roteiro(roteiro)  # falhou de novo: RoteiroInvalido propaga
    return r, _sum_usage(u1, u2), warnings


# ── Modo manual ────────────────────────────────────────────────────────────
def _sentences(texto: str) -> list[str]:
    partes = re.split(r"(?<=[.!?])\s+|\n+", texto.strip())
    return [p.strip() for p in partes if p.strip()]


def _words(s: str, n: int) -> str:
    return " ".join(s.split()[:n]).strip(" .,;:!?") or "Carrossel"


def _cta(idioma: str) -> tuple[str, str]:
    return _CTA.get((idioma or "pt").lower()[:2], _CTA["pt"])


def roteiro_manual(texto: str, idioma: str) -> Roteiro:
    texto = (texto or "").strip()
    if not texto:
        raise ValueError(MSG_INSUFICIENTE)
    frases = _sentences(texto)
    capa, resto = frases[0], frases[1:]
    paragrafos = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", texto) if p.strip()]
    if len(paragrafos) >= 3:  # um parágrafo por slide (o primeiro contém a capa)
        p0 = paragrafos[0]
        resto_p0 = p0[len(capa):].strip() if p0.startswith(capa) else ""
        chunks = ([resto_p0] if resto_p0 else []) + paragrafos[1:]
    else:  # duas frases por slide
        chunks = [" ".join(resto[i:i + 2]) for i in range(0, len(resto), 2)]
    limite = MANUAL_MAX_SLIDES - 2
    if len(chunks) > limite:  # excedente é agrupado nos últimos slides
        n, grupos, ini = len(chunks), [], 0
        for g in range(limite):  # distribui o mais uniformemente possível
            fim = ini + n // limite + (1 if g < n % limite else 0)
            grupos.append(" ".join(chunks[ini:fim]))
            ini = fim
        chunks = grupos
    cta_t, cta_b = _cta(idioma)

    def sl(kind, title, body):
        return SlideRoteiro(kind=kind, title=title[:300], body=body[:2000], highlight="",
                            image_prompt="", image_query="", video_timestamp=0.0, goal="",
                            image_layout="none")

    slides = [sl("capa", capa, "")]
    slides += [sl("conteudo", _words(c, 8), c) for c in chunks]
    slides.append(sl("cta", cta_t, cta_b))
    analise = Analise(assunto=_words(capa, 8), mensagem=capa, publico="", problema="", solucao="",
                      argumentos=[], exemplos=[], dados=[], frases=[], cta_original="", tom="", objetivo="")
    score = Score(gancho=0, clareza=0, curiosidade=0, valor=0, cta=0, comentario="")
    return Roteiro(titulo=_words(capa, 8), idioma=idioma or "pt-BR", tipo="educativo",
                   analise=analise, score=score, slides=slides)


# ── Escolha LLM/manual ─────────────────────────────────────────────────────
def gerar_ou_manual(texto: str, imagens_b64: list | None, idioma: str, llm=None):
    """Devolve (Roteiro, usage, warnings, manual)."""
    if len((texto or "").strip()) < MIN_CHARS and not imagens_b64:
        raise ValueError(MSG_INSUFICIENTE)
    if llm is None:
        cand = get_llm()
        if isinstance(cand, FakeLLM) or config.anthropic_key():
            llm = cand
        else:
            r = roteiro_manual(texto, idioma)
            return r, {"input_tokens": 0, "output_tokens": 0}, [MSG_MANUAL], True
    r, usage, warnings = gerar_roteiro(texto, imagens_b64, idioma, llm)
    return r, usage, warnings, False


# ── Conversão e documento ──────────────────────────────────────────────────
def roteiro_para_slides(r: Roteiro) -> list[dict]:
    return [{"id": new_slide_id(), "kind": s.kind, "title": s.title[:300], "body": s.body[:2000],
             "highlight": s.highlight[:300], "goal": s.goal[:500],
             "image_prompt": s.image_prompt[:1000], "video_timestamp": s.video_timestamp,
             "design": {}, "image": None} for s in r.slides]


def _title_of(r, slides: list[dict]) -> str:
    if isinstance(r, Roteiro):
        return r.titulo[:200]
    capa = next((sl for sl in slides if sl.get("title")), None)
    return re.sub(r"\s+", " ", (capa or {}).get("title") or "Carrossel").strip()[:200]


def montar_documento(r, *, style: str, fmt: str, image_source: str, language: str,
                     source: dict, usage: dict, warnings: list, manual: bool,
                     reel_url: str | None = None, owner: str = "admin",
                     identity_id: str | None = None, tone: str = "educativo",
                     generated: dict | None = None, identity: dict | None = None) -> dict:
    """Documento para store.create (sem id/version/timestamps: o store preenche).

    `r` é um Roteiro (modo manual / legado) ou a lista de slides do roteiro do handoff
    ([{tipo,titulo,destaque,texto,imagem}], vinda de script.generate_script).
    A identidade é só referência (`identity_id`); `identity` embutida só é gravada para
    chamadores antigos que ainda mandam nome/@ sem identity_id (a migração do store converte).
    O score não é mais gerado na criação (o navegador calcula); `score` fica None.
    """
    if isinstance(r, Roteiro):
        slides = roteiro_para_slides(r)
        analysis = r.analise.model_dump()
        tipo = r.tipo
    else:
        slides = slides_to_doc(list(r))
        analysis, tipo = None, None
    if manual:
        analysis = dict(analysis or {}, gerado_sem_ia=True)
    src = dict(source or {})
    if reel_url:
        src["reel_url"] = reel_url
        src.setdefault("url", reel_url)
    src["warnings"] = list(warnings or [])
    gen = dict(generated or {})
    gen.setdefault("slides", len(slides))
    doc = {
        "status": "criando", "title": _title_of(r, slides), "style": style, "format": fmt,
        "language": language, "image_source": image_source, "carousel_type": tipo,
        "analysis": analysis, "score": None, "caption": "", "hashtags": [],
        "owner": owner, "identity_id": identity_id, "tone": tone, "look": {}, "deleted_at": None,
        "collab": {"enabled": False}, "share": {"enabled": False, "token": None, "copies": 0},
        "source_carousel_id": None, "source": src, "generated": gen, "image_progress": None,
        "usage": dict(usage or {}), "error": None, "slides": slides,
    }
    ident = {k: v for k, v in (identity or {}).items() if v}
    if not identity_id and ident:
        doc["identity"] = ident
    return doc
