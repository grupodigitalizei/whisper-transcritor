import json

from carousel import styles as S

# (bg, fg, accent, image, title, body, upper) — tabela do handoff §8 (design_handoff_carrosseis)
ESPERADO = {
    "editorial":    ("#f4f1ea", "#14110f", "#c1440e", "half", 84, 34, True),
    "dark":         ("#0b0b0c", "#f7f5f2", "#ff5c2b", "half", 80, 34, True),
    "moderno":      ("#101820", "#ffffff", "#00e0a4", "card", 84, 36, True),
    "minimalista":  ("#ffffff", "#111111", "#2f6bff", "none", 76, 38, False),
    "viral":        ("#ffe14d", "#111111", "#d7001f", "bottom", 96, 38, True),
    "storytelling": ("#1e1b18", "#f2e8da", "#e0a458", "full", 76, 36, False),
    "twitter":      ("#ffffff", "#0f1419", "#1d9bf0", "none", 58, 42, False),
}
NOMES = {"editorial": "Editorial", "dark": "Dark", "moderno": "Moderno", "minimalista": "Minimalista",
         "viral": "Viral", "storytelling": "Story", "twitter": "Twitter / X"}


def test_sete_estilos_com_valores_do_doc():
    assert set(S.STYLES) == set(ESPERADO)
    for nome, exp in ESPERADO.items():
        st = S.STYLES[nome]
        assert (st["bg"], st["fg"], st["accent"], st["image"], st["title"], st["body"], st["upper"]) == exp


def test_formatos_e_constantes():
    assert S.FORMATS == {"4:5": (1080, 1350), "1:1": (1080, 1080), "9:16": (1080, 1920)}
    assert S.FONT_FAMILY == "Plus Jakarta Sans"
    assert S.FORMAT_LABELS["4:5"] == "1080 × 1350 — Feed 4:5"
    assert set(S.KIND_LABELS) == set(S.KINDS) and S.KIND_LABELS["aplicacao"] == "Aplicação"
    assert set(S.TIPO_LABELS) == set(S.TIPOS)
    assert set(S.TONE_LABELS) == set(S.TONES)
    assert set(S.FORMAT_LABELS) == set(S.FORMATS)
    assert all(v["image"] in S.IMAGE_MODES for v in S.STYLES.values())


def test_distribute():
    assert S.distribute(7, 3) == [0, 3, 6]
    assert S.distribute(7, 1) == [0]
    assert S.distribute(7, 2) == [0, 6]
    assert S.distribute(7, 10) == [0, 3, 6]  # teto de 3
    assert S.distribute(1, 3) == [0]
    assert S.distribute(2, 3) == [0, 1]
    assert S.distribute(3, 3) == [0, 1, 2]
    assert S.distribute(0, 3) == [] and S.distribute(5, 0) == [] and S.distribute(-1, -1) == []


def test_slugify():
    assert S.slugify("Ação é Fé: 5 Dicas!") == "acao-e-fe-5-dicas"
    assert S.slugify("🔥🔥") == "carrossel"
    assert S.slugify("") == "carrossel"
    assert S.slugify(None) == "carrossel"
    assert S.slugify("  --Olá   Mundo--  ") == "ola-mundo"
    longo = S.slugify("palavra " * 30)
    assert len(longo) <= 60 and not longo.endswith("-")


def test_public_config_serializavel():
    cfg = S.public_config()
    assert json.loads(json.dumps(cfg)) == cfg
    assert set(cfg["styles"]) == set(S.STYLES)
    assert cfg["formats"]["9:16"]["h"] == 1920
    assert cfg["design_defaults"]["imageOffsetY"] == 70
    assert cfg["font_family"] == "Plus Jakarta Sans"
    cfg["design_defaults"]["titleHighlights"].append("x")
    assert S.DESIGN_DEFAULTS["titleHighlights"] == []


def test_rotulos_de_estilo_foto_e_formato():
    assert S.STYLE_LABELS == NOMES
    assert all(S.STYLES[k]["label"] == v for k, v in NOMES.items())
    assert S.PHOTO_LABELS == {"half": "Em cima", "bottom": "Embaixo", "card": "Cartão",
                              "full": "Tela cheia", "none": "Sem foto"}
    assert S.PHOTO_MODES == ("half", "bottom", "card", "full", "none")
    assert set(S.PHOTO_MODES) < set(S.IMAGE_MODES) and "square" in S.IMAGE_MODES  # compatibilidade
    assert S.FORMAT_SHORT_LABELS == {"4:5": "Feed 4:5", "1:1": "Quadrado 1:1", "9:16": "Stories 9:16"}
    assert len(S.TONES) == 8
    assert S.LOOK_KEYS == ("bg", "fg", "accent", "align", "titleSize", "bodySize", "gap", "showAuthor")


def test_public_config_traz_rotulos_novos():
    cfg = S.public_config()
    assert cfg["labels"]["styles"] == NOMES
    assert cfg["labels"]["photos"]["full"] == "Tela cheia"
    assert cfg["labels"]["formats_short"]["9:16"] == "Stories 9:16"
    assert cfg["formats"]["4:5"]["short"] == "Feed 4:5"
    assert cfg["photo_modes"] == ["half", "bottom", "card", "full", "none"]
    assert cfg["styles"]["storytelling"]["label"] == "Story"


def test_espelho_do_desenhista_igual_ao_python():
    """STYLES_FALLBACK do carousel-slide.js tem de bater com carousel/styles.py."""
    import os
    import re
    js = open(os.path.join(os.path.dirname(__file__), "..", "static", "carousel-slide.js"), encoding="utf-8").read()
    bloco = js[js.index("var STYLES_FALLBACK"):js.index("};", js.index("var STYLES_FALLBACK"))]
    for nome, st in S.STYLES.items():
        linha = re.search(rf"\b{nome}:\s*\{{([^}}]*)\}}", bloco).group(1)
        for k in ("bg", "fg", "accent", "image", "label"):
            assert f"{k}: '{st[k]}'" in linha, (nome, k)
        for k in ("title", "body"):
            assert re.search(rf"\b{k}: {st[k]}\b", linha), (nome, k)
        assert f"upper: {'true' if st['upper'] else 'false'}" in linha, nome
