"""Frontend da aba Carrosséis (E1): análise estática, no padrão de test_simetria_abas.py.

Sem navegador: confere a fiação (index.html + app.js), os arquivos novos e as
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


def _corpo_funcao(nome, arquivo="static/app.js"):
    return _bloco(_ler(arquivo), f"function {nome}(")


# ── app.js: a aba entra em todas as tabelas de roteamento ────────────────────
def test_tablist_main_tem_carousel_e_grupo_do_painel():
    app = _ler("static/app.js")
    grupos = _bloco(app, "const _TABLIST_GROUPS")
    main = re.search(r"main:\s*\[(.*?)\]", grupos, re.S).group(1)
    assert "'main-tab-carousel'" in main
    assert "'car-panel'" in grupos


def test_titulos_cards_e_admin_only():
    app = _ler("static/app.js")
    assert re.search(r"carousel:\s*'Carrosséis'", _bloco(app, "const _MAIN_TAB_TITLES"))
    assert re.search(r"carousel:\s*'card-carousel'", _bloco(app, "const _MAIN_TAB_CARDS"))
    admin = re.search(r"_ADMIN_ONLY_TABS\s*=\s*new Set\(\[(.*?)\]\)", app, re.S).group(1)
    assert "'carousel'" in admin


def test_switch_main_tab_lista_fixa_e_gancho():
    corpo = _corpo_funcao("switchMainTab")
    lista = re.search(r"\[('transcriptions'.*?)\]\.forEach", corpo, re.S).group(1)
    assert "'carousel'" in lista
    assert re.search(
        r"tab === 'carousel' && _me\.is_admin && typeof initCarouselTab === 'function'\) initCarouselTab\(\)",
        corpo)


def test_configuracoes_chama_status_e_boot_abre_share():
    assert "carouselSettingsStatus" in _corpo_funcao("openSettings")
    app = _ler("static/app.js")
    assert "carrossel" in _corpo_funcao("_bootCarouselShare")
    assert "openCarouselShare" in _corpo_funcao("_bootCarouselShare")
    assert "_bootCarouselShare()" in _corpo_funcao("init", "static/app.js") or \
        "_bootCarouselShare();" in _bloco(app, "async function init(")


# ── index.html ───────────────────────────────────────────────────────────────
def test_botao_da_aba_no_html():
    html = _ler("index.html")
    m = re.search(r'<button[^>]*id="main-tab-carousel"[^>]*>', html)
    assert m, "botão #main-tab-carousel ausente"
    tag = m.group(0)
    assert "admin-only" in tag and 'role="tab"' in tag
    assert 'aria-controls="card-carousel"' in tag
    assert 'tabindex="-1"' in tag
    assert "switchMainTab('carousel')" in tag
    assert "onTablistKey(event, 'main')" in tag


def test_card_e_secoes_no_html():
    html = _ler("index.html")
    assert re.search(r'id="card-carousel"[^>]*role="tabpanel"[^>]*aria-labelledby="main-tab-carousel"', html)
    assert re.search(r'id="card-carousel"[^>]*style="display:none', html)
    for v in ("lista", "criar", "editor", "share"):
        assert f'id="car-view-{v}"' in html, v
        assert f'id="car-{v}-root"' in html, v
    # só a ativa (lista) fica visível; as outras começam hidden
    for v in ("criar", "editor", "share"):
        tag = re.search(rf'<section[^>]*id="car-view-{v}"[^>]*>', html).group(0)
        assert " hidden" in tag, v
    assert " hidden" not in re.search(r'<section[^>]*id="car-view-lista"[^>]*>', html).group(0)
    assert 'id="car-settings-status"' in html


def test_scripts_e_css_no_html_em_ordem():
    html = _ler("index.html")
    assert '<link rel="stylesheet" href="/static/carousel.css"' in html
    assert html.index("/static/style.css") < html.index("/static/carousel.css")
    pos = []
    for js in ["app.js"] + _NOVOS_JS:
        tag = re.search(rf'<script src="/static/{re.escape(js)}" defer></script>', html)
        assert tag, f"{js} sem defer ou ausente"
        pos.append(tag.start())
    # app.js, depois slide, núcleo, lista, criar, editor, painéis
    assert pos == sorted(pos)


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
