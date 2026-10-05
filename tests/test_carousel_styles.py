import json

from carousel import styles as S

# (bg, fg, accent, image, title, body, upper) — conferido contra docs/CARROSSEL.md §7
ESPERADO = {
    "editorial":    ("#f4f1ea", "#14110f", "#c1440e", "half", 84, 34, True),
    "dark":         ("#0b0b0c", "#f7f5f2", "#ff5c2b", "half", 88, 34, True),
    "moderno":      ("#101820", "#ffffff", "#00e0a4", "half", 96, 36, True),
    "minimalista":  ("#ffffff", "#111111", "#111111", "none", 76, 34, False),
    "viral":        ("#120b2e", "#ffffff", "#ffe14d", "half", 104, 38, True),
    "storytelling": ("#0a0a0a", "#ffffff", "#ff9f1c", "full", 92, 34, True),
    "twitter":      ("#ffffff", "#111111", "#1d9bf0", "none", 58, 42, False),
}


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
