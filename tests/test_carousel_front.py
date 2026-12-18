"""Frontend da aba Carrosséis (E1): análise estática, no padrão de test_simetria_abas.py.

Sem navegador: confere a fiação (template da página + common.js), os arquivos novos e as
regras de segurança de DOM (nada de innerHTML com dado sem escape).
"""
import glob
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

_NOVOS_JS = ["carousel-slide.js", "carousel.js", "carousel-lista.js", "carousel-criar.js",
             "carousel-editor.js", "carousel-editor-panels.js"]


def _ler(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _bloco(fonte, inicio, abre="{", fecha="}"):
    """Recorta do `inicio` (texto) até o fecho correspondente, contando chaves."""
    ini = fonte.index(inicio)
    i = fonte.index(abre, ini)
    nivel = 0
    for j in range(i, len(fonte)):
        if fonte[j] == abre:
            nivel += 1
        elif fonte[j] == fecha:
            nivel -= 1
            if nivel == 0:
                return fonte[ini:j + 1]
    raise AssertionError(f"não achei o fim de {inicio!r}")


def _corpo_funcao(nome, arquivo="static/js/common.js"):
    return _bloco(_ler(arquivo), f"function {nome}(")


# ── páginas: a tela entra no roteamento do app ───────────────────────────────
def _app():
    import _front
    return _front.carregar_app("wa_carousel_front")


def test_tablist_car_panel_no_common():
    grupos = _bloco(_ler("static/js/common.js"), "const _TABLIST_GROUPS")
    assert "'car-panel'" in grupos


def test_pagina_registrada_no_roteamento():
    app = _app()
    rota, titulo, admin_only, script = app._PAGES["carrosseis"]
    # v2: a equipe também cria carrosséis (cada papel vê os próprios)
    assert (rota, titulo, admin_only, script) == ("/carrosseis", "Carrosséis", False, "carrosseis")
    assert app._PAGES["admin-ia"] == ("/admin/ia", "Configurações e Integrações", True, "admin-ia")
    assert app._TAB_TO_PAGE["carousel"] == "carrosseis"
    assert re.search(r"'carrosseis':\s*'/carrosseis'", _ler("static/js/common.js"))
    grupo = [g for g in app._NAV if g["label"] == "Criar"][0]
    assert grupo["empty_for_public"] is False
    assert [i["tab"] for i in grupo["items"]] == ["carousel", "scripts", "editor"]
    assert not any(i["admin_only"] for i in grupo["items"])


def test_pagina_js_decide_share_ou_lista():
    js = _ler("static/js/pages/carrosseis.js")
    assert "PAGE_INIT" in js and "initCarouselTab" in js
    nucleo = _ler("static/carousel.js")
    assert "carRouteFromLocation" in nucleo and "popstate" in nucleo and "/c/" in nucleo


def test_configuracoes_mostra_status_e_vem_do_common():
    assert "carouselSettingsStatus" in _corpo_funcao("loadSettingsPanel", "static/js/common.js")
    assert "async function carouselSettingsStatus" in _ler("static/js/common.js")
    assert "carouselSettingsStatus" not in _ler("static/carousel.js")
    html = _ler("templates/partials/config_geral_body.html")      # aba Geral de /configuracoes
    assert 'id="car-settings-status"' in html and 'id="car-settings-section"' in html


def test_link_antigo_de_compartilhamento_vai_para_a_pagina():
    import asyncio
    import types
    from starlette.datastructures import QueryParams
    app = _app()
    for papel in (app.auth.ROLE_ADMIN, app.auth.ROLE_PUBLIC):
        req = types.SimpleNamespace(query_params=QueryParams("carrossel=tok_abc-123"),
                                    state=types.SimpleNamespace(role=papel))
        resp = asyncio.run(app.serve_home(req))
        assert resp.headers["location"] == "/c/tok_abc-123"


# ── template da página ───────────────────────────────────────────────────────
def _pagina():
    return _app()._render_page("carrosseis", "admin").body.decode("utf-8")


def test_item_do_menu_na_pagina():
    html = _pagina()
    tag = re.search(r'<a [^>]*id="main-tab-carousel"[^>]*>', html).group(0)
    assert "admin-only" not in tag and 'href="/carrosseis"' in tag and 'aria-current="page"' in tag


def test_card_e_secoes_no_html():
    html = _pagina()
    assert re.search(r'id="card-carousel"[^>]*role="region"[^>]*aria-label="Carrosséis"', html)
    assert 'id="card-carousel" style' not in html
    for v in ("lista", "criar", "editor", "share"):
        assert f'id="car-view-{v}"' in html, v
        assert f'id="car-{v}-root"' in html, v
    for v in ("criar", "editor", "share"):
        tag = re.search(rf'<section[^>]*id="car-view-{v}"[^>]*>', html).group(0)
        assert " hidden" in tag, v
    assert " hidden" not in re.search(r'<section[^>]*id="car-view-lista"[^>]*>', html).group(0)
    assert 'class="stats-row"' not in html


def test_scripts_e_css_so_nesta_pagina_e_em_ordem():
    html = _pagina()
    assert re.search(r'<link rel="stylesheet" href="/static/carousel\.css\?v=\d+"', html)
    assert html.index("/static/style.css") < html.index("/static/carousel.css")
    pos = []
    for js in ["js/common.js"] + _NOVOS_JS + ["js/pages/carrosseis.js"]:
        tag = re.search(rf'<script src="/static/{re.escape(js)}\?v=\d+" defer></script>', html)
        assert tag, f"{js} sem defer ou ausente"
        pos.append(tag.start())
    assert pos == sorted(pos)
    outra = _app()._render_page("integracoes", "admin").body.decode("utf-8")
    assert "carousel.css" not in outra and "carousel.js" not in outra


# ── arquivos ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", _NOVOS_JS + ["carousel.css"])
def test_arquivo_existe(nome):
    assert os.path.isfile(os.path.join(_ROOT, "static", nome))


def test_auditar_tela_conhece_a_aba():
    assert "carousel" in _ler("auditar-tela.sh")


# ── segurança de DOM ─────────────────────────────────────────────────────────
def _js_carousel():
    return sorted(glob.glob(os.path.join(_ROOT, "static", "carousel*.js")))


def test_slide_sem_innerhtml():
    # o desenhista só escreve texto por textContent/createTextNode
    codigo = re.sub(r"/\*.*?\*/", "", _ler("static/carousel-slide.js"), flags=re.S)
    codigo = re.sub(r"//[^\n]*", "", codigo)
    assert "innerHTML" not in codigo
    assert "outerHTML" not in codigo
    assert "insertAdjacentHTML" not in codigo


def test_innerhtml_so_com_escape_explicito():
    """Toda atribuição a innerHTML nos carousel*.js precisa de um template literal/concatenação
    cujas interpolações passem por carEsc(), ou ser um literal estático sem ${}."""
    perigosas = []
    for path in _js_carousel():
        if path.endswith("carousel-slide.js"):
            continue  # coberto acima (proibido por completo)
        fonte = open(path, encoding="utf-8").read()
        fonte = re.sub(r"/\*.*?\*/", "", fonte, flags=re.S)
        fonte = re.sub(r"(?m)^\s*//.*$", "", fonte)
        for m in re.finditer(r"\.(?:innerHTML|outerHTML)\s*(\+?=)\s*([^;]*);", fonte, re.S):
            rhs = m.group(2)
            for interp in re.findall(r"\$\{(.*?)\}", rhs, re.S):
                if not re.match(r"\s*carEsc\(", interp):
                    perigosas.append((os.path.basename(path), interp.strip()[:60]))
            if "+" in rhs and not re.fullmatch(r"\s*'[^']*'\s*|\s*\"[^\"]*\"\s*", rhs):
                # concatenação: cada pedaço não-literal precisa ser carEsc(...)
                partes = re.split(r"\+", rhs)
                for p in partes:
                    p = p.strip()
                    if p and not re.match(r"""^(['"`]).*\1$""", p, re.S) and not p.startswith("carEsc("):
                        perigosas.append((os.path.basename(path), p[:60]))
        assert "insertAdjacentHTML" not in fonte, os.path.basename(path)
    assert not perigosas, f"innerHTML com dado sem carEsc(): {perigosas}"


def test_nucleo_nao_usa_innerhtml_com_dado():
    assert not re.search(r"\.innerHTML\s*=", re.sub(r"/\*.*?\*/", "", _ler("static/carousel.js"), flags=re.S))


# ── sintaxe ──────────────────────────────────────────────────────────────────
@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
@pytest.mark.parametrize("path", [os.path.basename(p) for p in sorted(glob.glob(
    os.path.join(_ROOT, "static", "carousel*.js")))])
def test_node_check(path):
    r = subprocess.run(["node", "--check", os.path.join(_ROOT, "static", path)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
def test_helpers_puros_do_nucleo():
    """carEsc, carRelDate e carAssetUrl rodam em Node (o núcleo só toca o DOM sob demanda)."""
    js = r"""
const fs = require('fs'), vm = require('vm');
const ctx = { console, window: {}, document: {}, fetch: undefined };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8') +
  '\nthis.carEsc=carEsc; this.carRelDate=carRelDate; this.carAssetUrl=carAssetUrl;', ctx);
const agora = new Date(2026, 9, 3, 23, 0);
const out = {
  esc: ctx.carEsc('<a href="x">&\'</a>'),
  hoje: ctx.carRelDate(new Date(2026, 9, 3, 22, 46).getTime() / 1000, agora),
  ontem: ctx.carRelDate(new Date(2026, 9, 2, 9, 5).toISOString(), agora),
  asset: ctx.carAssetUrl('abc', 'a b.png'),
  share: ctx.carAssetUrl('abc', 'x.png', 'tok'),
  vazio: ctx.carRelDate(null),
};
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", js, os.path.join(_ROOT, "static", "carousel.js")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    import json
    o = json.loads(r.stdout)
    assert o["esc"] == "&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;"
    assert o["hoje"] == "Hoje, 22:46"
    assert o["ontem"] == "Ontem, 09:05"
    assert o["asset"] == "/api/carousel/abc/assets/a%20b.png"
    assert o["share"] == "/api/carousel-share/tok/assets/x.png"
    assert o["vazio"] == ""


@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
def test_desenhista_funcoes_puras_em_node():
    """carousel-slide.js: ordem padrões → estilo → look → slide.design, contraste WCAG e modos de foto."""
    js = r"""
const S = require(process.argv[1]);
const look = { bg: '#000000', fg: '#fafafa', accent: 'nao-e-cor', align: 'center', titleSize: 100, bodySize: 30,
  gap: 500, showAuthor: false };
const a = S.resolveDesign({ design: { bodySize: 44, fg: null, imageMode: 'top' } }, 'editorial', '9:16', look);
const b = S.resolveDesign({}, 'moderno');
const c = S.resolveDesign({ design: { spacing: 12 } }, S.STYLES_FALLBACK.viral, '1:1', { gap: 40 });
console.log(JSON.stringify({
  a: [a.bg, a.fg, a.accent, a.align, a.titleSize, a.bodySize, a.spacing, a.authorHidden, a.imageMode, a.W, a.H, a.upper],
  b: [b.imageMode, b.spacing, b.authorHidden, b.titleSize, b.H],
  c: [c.spacing, c.imageMode, c.H],
  cr: [S.contrastRatio('#000', '#ffffff'), S.contrastRatio('#777777', '#ffffff'), S.contrastRatio('x', '#fff')],
  modes: ['top', 'half', 'square', 'card', 'full', 'none', 'bottom', '??'].map(S.normalizeImageMode),
  labels: [S.PHOTO_LABELS, S.STYLE_LABELS.twitter, S.STYLE_LABELS.storytelling],
  api: ['render', 'mountScaled', 'highlightSegments', 'fakeMetrics', 'resolveDesign', 'contrastRatio']
    .every(k => typeof S[k] === 'function'),
  hl: S.highlightSegments('O Segredo do segredo', ['segredo']).map(x => x.hl),
}));
"""
    r = subprocess.run(["node", "-e", js, os.path.join(_ROOT, "static", "carousel-slide.js")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    import json
    o = json.loads(r.stdout)
    # look sobrescreve o estilo; slide.design sobrescreve o look; null herda; cor inválida é ignorada
    assert o["a"] == ["#000000", "#fafafa", "#c1440e", "center", 100, 44, 80, True, "half", 1080, 1920, True]
    assert o["b"] == ["card", 28, False, 84, 1350]
    assert o["c"] == [12, "bottom", 1080]
    assert o["cr"][0] == 21 and 4.4 < o["cr"][1] < 4.6 and o["cr"][2] is None
    assert o["modes"] == ["half", "half", "square", "card", "full", "none", "bottom", "none"]
    assert o["labels"][0] == {"half": "Em cima", "bottom": "Embaixo", "card": "Cartão",
                              "full": "Tela cheia", "none": "Sem foto"}
    assert o["labels"][1:] == ["Twitter / X", "Story"]
    assert o["api"] is True
    assert o["hl"] == [False, True, False, True]
