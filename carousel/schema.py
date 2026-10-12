"""Modelos do carrossel: contrato do roteiro (LLM), documento persistido e DTOs das rotas.

Os modelos do Roteiro são feitos para a saída estruturada da Anthropic: sem
recursão, sem restrições min/max, todos os campos obrigatórios. Os limites
ficam em validate_roteiro() (pós-parse) e nos modelos de edição.
"""
from __future__ import annotations

import re
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .styles import FORMATS, IMAGE_MODES, KINDS, STYLES, TIPOS, TONES

# ── Identificadores ────────────────────────────────────────────────────────
_CID_RE = re.compile(r"^[0-9a-f]{12}$")
_ASSET_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")
COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"


def new_slide_id() -> str:
    return uuid.uuid4().hex[:8]


def new_carousel_id() -> str:
    return uuid.uuid4().hex[:12]


def valid_cid(cid) -> bool:
    return isinstance(cid, str) and bool(_CID_RE.fullmatch(cid))


def valid_asset_name(name) -> bool:
    return isinstance(name, str) and bool(_ASSET_RE.fullmatch(name)) and ".." not in name


Color = Annotated[str, StringConstraints(pattern=COLOR_PATTERN)]
KindT = Literal[KINDS]
TipoT = Literal[TIPOS]
FormatT = Literal[tuple(FORMATS)]
ImageModeT = Literal[IMAGE_MODES]
StyleT = Literal[tuple(STYLES)]
ToneT = Literal[TONES]


# ── Roteiro (contrato da LLM) ──────────────────────────────────────────────
class Analise(BaseModel):
    assunto: str
    mensagem: str
    publico: str
    problema: str
    solucao: str
    argumentos: list[str]
    exemplos: list[str]
    dados: list[str]
    frases: list[str]
    cta_original: str
    tom: str
    objetivo: str


class Score(BaseModel):
    gancho: int
    clareza: int
    curiosidade: int
    valor: int
    cta: int
    comentario: str


class SlideRoteiro(BaseModel):
    kind: KindT
    title: str
    body: str
    highlight: str
    image_prompt: str
    image_query: str
    video_timestamp: float
    goal: str
    image_layout: Literal["full", "half", "none"]


class Roteiro(BaseModel):
    titulo: str
    idioma: str
    tipo: TipoT
    analise: Analise
    score: Score
    slides: list[SlideRoteiro]


class RoteiroInvalido(ValueError):
    """Roteiro que não dá para corrigir (a camada acima pode tentar de novo)."""


MIN_SLIDES_FATAL = 3
MIN_SLIDES, MAX_SLIDES, HARD_MAX_SLIDES = 5, 10, 20
MAX_TITLE_WORDS = 12


def validate_roteiro(r: Roteiro) -> tuple[Roteiro, list[str]]:
    """Validação pós-parse. Devolve uma cópia ajustada e a lista de avisos."""
    warnings: list[str] = []
    r = r.model_copy(deep=True)
    n = len(r.slides)
    if n < MIN_SLIDES_FATAL:
        raise RoteiroInvalido(f"roteiro com {n} slides (mínimo {MIN_SLIDES_FATAL})")
    if n > HARD_MAX_SLIDES:
        raise RoteiroInvalido(f"roteiro com {n} slides (máximo {HARD_MAX_SLIDES})")
    if n < MIN_SLIDES or n > MAX_SLIDES:
        warnings.append(f"Roteiro com {n} slides (o esperado é {MIN_SLIDES} a {MAX_SLIDES}).")

    if r.slides[0].kind != "capa":
        warnings.append(f"Primeiro slide era '{r.slides[0].kind}'; ajustado para 'capa'.")
        r.slides[0].kind = "capa"
    if r.slides[-1].kind != "cta":
        warnings.append(f"Último slide era '{r.slides[-1].kind}'; ajustado para 'cta'.")
        r.slides[-1].kind = "cta"

    for campo in ("gancho", "clareza", "curiosidade", "valor", "cta"):
        v = getattr(r.score, campo)
        c = max(0, min(100, int(v)))
        if c != v:
            warnings.append(f"Nota '{campo}' fora de 0-100 ({v}); limitada a {c}.")
            setattr(r.score, campo, c)

    for i, s in enumerate(r.slides, 1):
        if s.highlight and s.highlight.lower() not in s.title.lower():
            warnings.append(f"Slide {i}: destaque '{s.highlight}' não está no título; removido.")
            s.highlight = ""
        words = len(s.title.split())
        if words > MAX_TITLE_WORDS:
            warnings.append(f"Slide {i}: título com {words} palavras (ideal até {MAX_TITLE_WORDS}).")
    return r, warnings


# ── Documento persistido ───────────────────────────────────────────────────
class _Loose(BaseModel):
    """Base dos modelos editáveis: ignora campos desconhecidos."""
    model_config = ConfigDict(extra="ignore")


class Identity(_Loose):
    name: str = Field("", max_length=120)
    handle: str = Field("", max_length=60)
    avatar: str | None = None  # nome de asset


class Collab(_Loose):
    enabled: bool = False
    name: str = Field("", max_length=120)
    handle: str = Field("", max_length=60)
    avatar: str | None = None
    mode: Literal["two_names", "two_handles", "handle", "avatar"] = "two_names"
    scope: Literal["all", "first_last", "last"] = "all"


class Share(_Loose):
    enabled: bool = False
    token: str | None = None
    copies: int = 0


class TextStyle(_Loose):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    scale: float = Field(1.0, ge=0.5, le=3.0)


class Design(_Loose):
    """Todos opcionais: None herda do estilo/padrão."""
    bg: Color | None = None
    fg: Color | None = None
    accent: Color | None = None
    align: Literal["left", "center", "right", "justify"] | None = None
    titleSize: int | None = Field(None, ge=20, le=240)
    bodySize: int | None = Field(None, ge=12, le=120)
    imageMode: ImageModeT | None = None
    spacing: int | None = Field(None, ge=0, le=200)
    imageZoom: float | None = Field(None, ge=0.5, le=4)
    imageOffsetY: float | None = Field(None, ge=0, le=100)
    imageHeight: float | None = Field(None, ge=0.4, le=2)
    titleWidth: float | None = Field(None, ge=0.4, le=1.15)
    bodyWidth: float | None = Field(None, ge=0.4, le=1.15)
    titleOffsetY: int | None = Field(None, ge=-1000, le=1000)
    bodyOffsetY: int | None = Field(None, ge=-1000, le=1000)
    authorOffsetY: int | None = Field(None, ge=-1000, le=1000)
    showAuthorAvatar: bool | None = None
    showAuthorName: bool | None = None
    showAuthorHandle: bool | None = None
    authorHidden: bool | None = None
    titleHighlights: list[Annotated[str, StringConstraints(max_length=100)]] = Field(default_factory=list, max_length=30)
    bodyHighlights: list[Annotated[str, StringConstraints(max_length=100)]] = Field(default_factory=list, max_length=30)
    titleTextStyles: list[TextStyle] = Field(default_factory=list, max_length=30)


class Slide(_Loose):
    id: str = Field(default_factory=new_slide_id, pattern=r"^[0-9a-zA-Z_-]{1,32}$")
    kind: KindT = "conteudo"
    title: str = Field("", max_length=300)
    body: str = Field("", max_length=2000)
    highlight: str = Field("", max_length=300)
    goal: str = Field("", max_length=500)
    image_prompt: str = Field("", max_length=1000)
    image: str | None = None  # nome de asset
    video_timestamp: float | None = None
    design: Design = Field(default_factory=Design)


class Look(_Loose):
    """Design do carrossel inteiro (aba Design). None herda do estilo."""
    bg: Color | None = None
    fg: Color | None = None
    accent: Color | None = None
    align: Literal["left", "center", "right"] | None = None
    titleSize: int | None = Field(None, ge=40, le=140)
    bodySize: int | None = Field(None, ge=20, le=64)
    gap: int | None = Field(None, ge=0, le=80)
    showAuthor: bool | None = None


OwnerT = Literal["admin", "public"]
_IDENT_ID = r"^[0-9a-f]{10}$"


class Carousel(BaseModel):
    id: str
    version: int = 1
    created_at: float = 0.0
    updated_at: float = 0.0
    status: Literal["criando", "gerando_imagens", "pronto", "erro"] = "criando"
    title: str = Field("", max_length=200)
    style: StyleT = "editorial"
    format: FormatT = "4:5"
    language: str = "pt-BR"
    image_source: Literal["print", "none", "ai", "manual"] = "none"
    carousel_type: str | None = None
    analysis: dict | None = None
    score: Score | None = None
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)
    identity: Identity = Field(default_factory=Identity)   # legado: hoje vale identity_id
    identity_id: str | None = Field(None, pattern=_IDENT_ID)
    owner: OwnerT = "admin"
    tone: ToneT = "educativo"
    look: Look = Field(default_factory=Look)
    deleted_at: float | None = None
    generated: dict = Field(default_factory=dict)
    collab: Collab = Field(default_factory=Collab)
    share: Share = Field(default_factory=Share)
    source_carousel_id: str | None = None
    source: dict = Field(default_factory=dict)  # reel_url, kinds, transcript_chars, warnings
    image_progress: dict | None = None  # done, total, errors
    usage: dict = Field(default_factory=dict)
    error: str | None = None
    slides: list[Slide] = Field(default_factory=list)


# ── DTOs de rota ───────────────────────────────────────────────────────────
class CarouselUpdate(BaseModel):
    """Corpo do PUT: só campos editáveis. O resto (status, usage, share.token...) é ignorado."""
    model_config = ConfigDict(extra="ignore")

    version: int | None = None
    title: str | None = Field(None, max_length=200)
    style: StyleT | None = None
    format: FormatT | None = None
    language: str | None = Field(None, max_length=20)
    caption: str | None = Field(None, max_length=2200)
    hashtags: list[Annotated[str, StringConstraints(max_length=100)]] | None = Field(None, max_length=60)
    identity_id: str | None = Field(None, pattern=_IDENT_ID)
    tone: ToneT | None = None
    look: Look | None = None
    slides: list[Slide] | None = Field(None, max_length=HARD_MAX_SLIDES)

    def changes(self) -> dict:
        """Só os campos enviados (sem version), já como dict puro."""
        return self.model_dump(exclude_unset=True, exclude={"version"})
