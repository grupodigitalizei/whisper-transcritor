"""Fonte única de estilos, formatos e rótulos do carrossel (o front lê via public_config)."""
import re
import unicodedata

# Tabela do handoff §8. "image" = foto padrão do estilo, nos IMAGE_MODES:
# half = Em cima · bottom = Embaixo · card = Cartão · full = Tela cheia · none = Sem foto.
STYLES = {
    "editorial":    {"label": "Editorial",   "bg": "#f4f1ea", "fg": "#14110f", "accent": "#c1440e", "image": "half",   "title": 84, "body": 34, "upper": True},
    "dark":         {"label": "Dark",        "bg": "#0b0b0c", "fg": "#f7f5f2", "accent": "#ff5c2b", "image": "half",   "title": 80, "body": 34, "upper": True},
    "moderno":      {"label": "Moderno",     "bg": "#101820", "fg": "#ffffff", "accent": "#00e0a4", "image": "card",   "title": 84, "body": 36, "upper": True},
    "minimalista":  {"label": "Minimalista", "bg": "#ffffff", "fg": "#111111", "accent": "#2f6bff", "image": "none",   "title": 76, "body": 38, "upper": False},
    "viral":        {"label": "Viral",       "bg": "#ffe14d", "fg": "#111111", "accent": "#d7001f", "image": "bottom", "title": 96, "body": 38, "upper": True},
    "storytelling": {"label": "Story",       "bg": "#1e1b18", "fg": "#f2e8da", "accent": "#e0a458", "image": "full",   "title": 76, "body": 36, "upper": False},
    "twitter":      {"label": "Twitter / X", "bg": "#ffffff", "fg": "#0f1419", "accent": "#1d9bf0", "image": "none",   "title": 58, "body": 42, "upper": False},
}
STYLE_LABELS = {k: v["label"] for k, v in STYLES.items()}
FORMATS = {"4:5": (1080, 1350), "1:1": (1080, 1080), "9:16": (1080, 1920)}
DESIGN_DEFAULTS = {
    "align": "left", "spacing": 28, "imageZoom": 1, "imageOffsetY": 70, "imageHeight": 1,
    "titleWidth": 1, "bodyWidth": 1, "titleOffsetY": 0, "bodyOffsetY": 0, "authorOffsetY": 0,
    "showAuthorAvatar": True, "showAuthorName": True, "showAuthorHandle": True, "authorHidden": False,
    "titleHighlights": [], "bodyHighlights": [], "titleTextStyles": [],
}
IMAGE_MODES = ("half", "bottom", "square", "card", "full", "none")  # "square": só compatibilidade (desenha como cartão)
PHOTO_MODES = ("half", "bottom", "card", "full", "none")  # o que a interface oferece, nesta ordem
PHOTO_LABELS = {"half": "Em cima", "bottom": "Embaixo", "card": "Cartão", "full": "Tela cheia", "none": "Sem foto"}
# Chaves do "look" (design de nível carrossel), na ordem padrões → estilo → look → slide.design.
LOOK_KEYS = ("bg", "fg", "accent", "align", "titleSize", "bodySize", "gap", "showAuthor")
TONES = ("viral", "emocional", "educativo", "autoridade", "curioso", "direto", "simples", "persuasivo")
KINDS = ("capa", "contexto", "desenvolvimento", "cliffhanger", "insight", "virada", "aplicacao", "resumo", "cta", "conteudo")
TIPOS = ("storytelling", "educativo", "lista", "checklist", "opiniao", "case", "curiosidade", "passo_a_passo", "alerta", "reflexao")
FONT_FAMILY = "Plus Jakarta Sans"

KIND_LABELS = {
    "capa": "Capa", "contexto": "Contexto", "desenvolvimento": "Desenvolvimento",
    "cliffhanger": "Cliffhanger", "insight": "Insight", "virada": "Virada",
    "aplicacao": "Aplicação", "resumo": "Resumo", "cta": "CTA", "conteudo": "Conteúdo",
}
TIPO_LABELS = {
    "storytelling": "Storytelling", "educativo": "Educativo", "lista": "Lista",
    "checklist": "Checklist", "opiniao": "Opinião", "case": "Case",
    "curiosidade": "Curiosidade", "passo_a_passo": "Passo a passo", "alerta": "Alerta",
    "reflexao": "Reflexão",
}
TONE_LABELS = {
    "viral": "Viral", "emocional": "Emocional", "educativo": "Educativo",
    "autoridade": "Autoridade", "curioso": "Curioso", "direto": "Direto",
    "simples": "Simples", "persuasivo": "Persuasivo",
}
FORMAT_LABELS = {
    "4:5": "1080 × 1350 — Feed 4:5",
    "1:1": "1080 × 1080 — Quadrado 1:1",
    "9:16": "1080 × 1920 — Stories 9:16",
}
FORMAT_SHORT_LABELS = {"4:5": "Feed 4:5", "1:1": "Quadrado 1:1", "9:16": "Stories 9:16"}


def distribute(n_slides: int, n_imgs: int) -> list[int]:
    """Índices dos SLIDES que recebem imagem, na ordem das imagens."""
    if n_slides <= 0 or n_imgs <= 0:
        return []
    k = min(n_imgs, n_slides, 3)
    if k == 1:
        return [0]
    if k == 2:
        return [0, n_slides - 1]
    return [0, n_slides // 2, n_slides - 1]


def slugify(title: str) -> str:
    s = unicodedata.normalize("NFKD", title or "")
    s = s.encode("ascii", "ignore").decode("ascii").lower()  # tira acento e emoji
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60].strip("-")
    return s or "carrossel"


def public_config() -> dict:
    """Tudo que o front precisa, JSON-serializável (tuplas viram listas)."""
    return {
        "styles": {k: dict(v) for k, v in STYLES.items()},
        "formats": {k: {"w": w, "h": h, "label": FORMAT_LABELS[k], "short": FORMAT_SHORT_LABELS[k]}
                    for k, (w, h) in FORMATS.items()},
        "design_defaults": {k: (list(v) if isinstance(v, list) else v) for k, v in DESIGN_DEFAULTS.items()},
        "image_modes": list(IMAGE_MODES),
        "photo_modes": list(PHOTO_MODES),
        "look_keys": list(LOOK_KEYS),
        "tones": list(TONES),
        "kinds": list(KINDS),
        "tipos": list(TIPOS),
        "font_family": FONT_FAMILY,
        "labels": {
            "kinds": dict(KIND_LABELS), "tipos": dict(TIPO_LABELS),
            "tones": dict(TONE_LABELS), "formats": dict(FORMAT_LABELS),
            "formats_short": dict(FORMAT_SHORT_LABELS),
            "styles": dict(STYLE_LABELS), "photos": dict(PHOTO_LABELS),
        },
    }
