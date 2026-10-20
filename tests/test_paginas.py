"""Rede de segurança da divisão do front em páginas.

Funciona antes, durante e depois da divisão: descobre, pelo HTML renderizado de
cada página, quais scripts ela carrega e confere:
  - todo handler inline (onclick="fn(...)") resolve para função global carregada;
  - nenhum nome de topo é declarado em dois arquivos da mesma página;
  - todo .js passa em `node --check`.
"""
import glob
import os
import re
import shutil
import subprocess

import pytest

from _front import ROOT, render, _existe
from _jsscan import toplevel_decls

_IGNORAR = {"if", "event", "this", "document", "window", "return", "function",
            "new", "typeof", "void", "confirm", "alert",
            "foo"}  # foo: exemplo dentro de comentário do JS

_RE_HANDLER = re.compile(r"""\bon[a-z]+\s*=\s*["']\s*([A-Za-z_$][\w$]*)\s*\(""")
_RE_SCRIPT = re.compile(r"""<script[^>]+src="/static/([^"?]+)""")


def _paginas():
    """[(id, html_renderizado, [caminhos de js relativos à raiz])]."""
    if os.path.isdir(os.path.join(ROOT, "templates", "pages")):
        ids = sorted(os.path.splitext(os.path.basename(p))[0]
                     for p in glob.glob(os.path.join(ROOT, "templates", "pages", "*.html")))
        import _front
        app = _front.carregar_app("wa_paginas")
        # publicas não tem template próprio: reusa o de transcricoes
        ids = sorted(set(ids) | set(app._PAGES))
    else:
        ids = []
    saida = []
    for pid in ids:
        html = render(pid)
        scripts = ["static/" + s for s in _RE_SCRIPT.findall(html) if s.endswith(".js")]
        saida.append((pid, html, scripts))
    return saida


def _ler(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _declaracoes(js):
    """Nomes declarados no nível de topo (por profundidade de chaves, não por
    indentação: o JS tem trechos de topo indentados)."""
    return set(toplevel_decls(js))


def _todos_js():
    achados = []
    if _existe("static/js/common.js"):
        achados.append("static/js/common.js")
    achados += sorted(os.path.relpath(p, ROOT) for p in
                      glob.glob(os.path.join(ROOT, "static", "js", "pages", "*.js")))
    return achados


@pytest.mark.parametrize("pid,html,scripts", _paginas(), ids=lambda v: v if isinstance(v, str) and len(v) < 20 else "")
def test_handlers_inline_resolvem_para_funcoes_carregadas(pid, html, scripts):
    assert scripts, f"{pid}: nenhum script carregado"
    fontes = [_ler(s) for s in scripts]
    declarados = set()
    for f in fontes:
        declarados |= _declaracoes(f)
        # window.nome = ... também vale como global
        declarados |= set(re.findall(r"window\.([A-Za-z_$][\w$]*)\s*=", f))
    usados = set(_RE_HANDLER.findall(html))
    for f in fontes:
        usados |= set(_RE_HANDLER.findall(f))
    faltando = sorted(n for n in usados - declarados if n not in _IGNORAR)
    assert not faltando, f"{pid}: handlers sem função global: {faltando}"


@pytest.mark.parametrize("pid,html,scripts", _paginas(), ids=lambda v: v if isinstance(v, str) and len(v) < 20 else "")
def test_sem_declaracao_duplicada_entre_arquivos(pid, html, scripts):
    vistos = {}
    for s in scripts:
        for nome in _declaracoes(_ler(s)):
            assert nome not in vistos, (
                f"{pid}: '{nome}' declarado em {vistos[nome]} e em {s}")
            vistos[nome] = s


@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
@pytest.mark.parametrize("caminho", _todos_js())
def test_node_check(caminho):
    r = subprocess.run(["node", "--check", os.path.join(ROOT, caminho)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


# ── servidor: páginas, redirect e layout ─────────────────────────────────────
def _app():
    import _front
    return _front.carregar_app("wa_paginas_srv")


@pytest.mark.parametrize("pid,html,scripts", _paginas(), ids=lambda v: v if isinstance(v, str) and len(v) < 20 else "")
def test_pagina_tem_o_basico_e_modais_fora_do_shell(pid, html, scripts):
    for necessario in ('id="toast-area"', 'id="dialog-overlay"',
                       'id="overlay"', 'js/common.js'):
        assert necessario in html, f"{pid}: falta {necessario}"
    fim_shell = html.rindex("</div><!-- /.app-shell -->")
    # o antigo modal Configurações virou a aba Geral de /configuracoes
    assert 'id="settings-overlay"' not in html
    for mid in ("overlay", "dialog-overlay", "folder-picker-overlay",
                "extra-preview-overlay", "toast-area"):
        assert html.index(f'id="{mid}"') > fim_shell, f"{pid}: {mid} dentro do .app-shell"


def test_page_redirect_so_para_equipe_em_pagina_admin():
    app = _app()
    original = dict(app._PAGES)
    try:
        app._PAGES["segredo"] = ("/segredo", "Segredo", True, "segredo.js")
        assert app._page_redirect_for("/segredo", app.auth.ROLE_PUBLIC) == "/transcricoes"
        assert app._page_redirect_for("/segredo", None) == "/transcricoes"
        assert app._page_redirect_for("/segredo", app.auth.ROLE_ADMIN) is None
        assert app._page_redirect_for("/", app.auth.ROLE_PUBLIC) is None
        assert app._page_redirect_for("/api/history", app.auth.ROLE_PUBLIC) is None
    finally:
        app._PAGES.clear()
        app._PAGES.update(original)


def test_equipe_nao_recebe_marcador_de_admin_no_body():
    app = _app()
    html = app._render_page("transcricoes", app.auth.ROLE_PUBLIC).body.decode("utf-8")
    assert 'data-role="public"' in html and 'data-page="transcricoes"' in html


# ── páginas ──────────────────────────────────────────────────────────────────
# id: (rota, id do card, arquivo js, modais próprios, aba antiga do SPA)
# _ABERTAS: páginas que a equipe também acessa (as outras são admin-only).
_ABERTAS = {"transcricoes", "download", "biblioteca", "carrosseis", "videos-salvos", "roteiros"}
_EXTRAIDAS = {
    "enviar": ("/enviar", "card-send", "js/pages/enviar.js", [], "send"),
    "transcricoes": ("/transcricoes", "card-transcriptions", "js/pages/transcricoes.js",
                     ["viewer-overlay"], "transcriptions"),
    "publicas": ("/publicas", "card-transcriptions", "js/pages/transcricoes.js",
                 ["viewer-overlay"], "public"),
    "armazenamento": ("/armazenamento", "card-storage", "js/pages/armazenamento.js",
                      ["storage-preview-overlay"], "storage"),
    "comprimir": ("/comprimir", "card-compress", "js/pages/comprimir.js", [], "compress"),
    "assinaturas": ("/assinaturas", "card-subs", "js/pages/assinaturas.js", [], "subs"),
    "redes-sociais": ("/redes-sociais", "card-social", "js/pages/redes-sociais.js", [], "social"),
    "download": ("/download", "card-advanced", "js/pages/download.js", [], "advanced"),
    "biblioteca": ("/biblioteca", "card-media", "js/pages/biblioteca.js", [], "media"),
    "integracoes": ("/integracoes", "card-api", "js/pages/integracoes.js", ["integ-secret-overlay"], "api"),
    "carrosseis": ("/carrosseis", "card-carousel", "js/pages/carrosseis.js", [], "carousel"),
    "videos-salvos": ("/videos-salvos", "card-saved", "js/pages/videos-salvos.js", [], "saved"),
    "roteiros": ("/roteiros", "card-scripts", "js/pages/roteiros.js", [], "scripts"),
    "configuracoes": ("/configuracoes", "card-config", "js/pages/configuracoes.js", [], "config"),
}
# Item do menu que acende em cada página (as abas de Configurações acendem o mesmo item).
_MENU = {"integracoes": "config", "configuracoes": "config"}
_IDS_EXTRAIDAS = sorted(_EXTRAIDAS)
_TAB_MENU_PAGE = {"integracoes": "configuracoes"}


@pytest.mark.parametrize("pid", _IDS_EXTRAIDAS)
def test_pagina_renderiza_com_card_e_scripts(pid):
    rota, card, js, modais, aba = _EXTRAIDAS[pid]
    app = _app()
    assert app._PAGES[pid][0] == rota and app._PAGES[pid][2] is (pid not in _ABERTAS)
    html = app._render_page(pid, app.auth.ROLE_ADMIN).body.decode("utf-8")
    assert f'id="{card}"' in html
    assert "js/common.js" in html and js in html and "app.js" not in html
    assert f'data-page="{pid}"' in html
    # o card não nasce escondido
    trecho = html[html.index(f'id="{card}"'):][:200]
    assert "display:none" not in trecho
    fim_shell = html.rindex("</div><!-- /.app-shell -->")
    for m in modais:
        assert html.index(f'id="{m}"') > fim_shell


@pytest.mark.parametrize("pid", _IDS_EXTRAIDAS)
def test_pagina_menu_marca_aria_current(pid):
    rota, _c, _j, _m, aba = _EXTRAIDAS[pid]
    app = _app()
    html = app._render_page(pid, app.auth.ROLE_ADMIN).body.decode("utf-8")
    tag = re.search(r'<a [^>]*id="main-tab-%s"[^>]*>' % _MENU.get(pid, aba), html).group(0)
    rota = app._PAGES[_TAB_MENU_PAGE.get(pid, pid)][0]
    assert f'href="{rota}"' in tag and 'aria-current="page"' in tag
    assert "onclick" not in tag and 'role="tab"' not in tag
    # só esse item é a página atual (no menu; as abas de Configurações têm a sua marcação)
    assert html.split("</nav>")[0].count('aria-current="page"') == 1
    assert 'role="tablist"' not in html.split("</nav>")[0]


@pytest.mark.parametrize("pid", _IDS_EXTRAIDAS)
def test_pagina_equipe_vai_para_transcricoes(pid):
    """Admin-only: a equipe cai em /transcricoes. Abertas: a equipe entra."""
    rota = _EXTRAIDAS[pid][0]
    app = _app()
    esperado = None if pid in _ABERTAS else "/transcricoes"
    assert app._page_redirect_for(rota, app.auth.ROLE_PUBLIC) == esperado
    assert app._page_redirect_for(rota, app.auth.ROLE_ADMIN) is None


def test_publicas_e_transcricoes_compartilham_template_e_script():
    app = _app()
    assert app._PAGES["publicas"][3] == app._PAGES["transcricoes"][3] == "transcricoes"
    a = app._render_page("transcricoes", app.auth.ROLE_ADMIN).body.decode("utf-8")
    b = app._render_page("publicas", app.auth.ROLE_ADMIN).body.decode("utf-8")
    assert 'data-page="publicas"' in b and "Transcrições Públicas" in b
    assert 'id="viewer-overlay"' in a and 'id="viewer-overlay"' in b


# ── "/" vira redirect de compatibilidade ─────────────────────────────────────
def _home(app, qs, papel):
    import types
    from starlette.datastructures import QueryParams
    req = types.SimpleNamespace(query_params=QueryParams(qs),
                                state=types.SimpleNamespace(role=papel))
    resp = app.serve_home(req)   # rota `def` desde a rodada 19 (roda no threadpool)
    assert resp.status_code == 303
    return resp.headers["location"]


@pytest.mark.parametrize("pid", _IDS_EXTRAIDAS)
def test_link_antigo_com_aba_redireciona_para_a_pagina(pid):
    rota, _c, _j, _m, aba = _EXTRAIDAS[pid]
    app = _app()
    assert _home(app, f"aba={aba}", app.auth.ROLE_ADMIN) == rota


def test_raiz_sem_parametros_vai_para_transcricoes():
    app = _app()
    assert _home(app, "", app.auth.ROLE_ADMIN) == "/transcricoes"
    assert _home(app, "", app.auth.ROLE_PUBLIC) == "/transcricoes"


def test_raiz_preserva_os_filtros():
    app = _app()
    assert (_home(app, "status=done&pasta=X", app.auth.ROLE_ADMIN)
            == "/transcricoes?status=done&pasta=X")
    assert (_home(app, "q=ola&orig=missing&ord=name&dir=asc", app.auth.ROLE_PUBLIC)
            == "/transcricoes?q=ola&orig=missing&ord=name&dir=asc")


def test_raiz_vis_public_do_admin_vai_para_publicas():
    app = _app()
    assert _home(app, "vis=public", app.auth.ROLE_ADMIN) == "/publicas"
    assert (_home(app, "vis=public&status=done", app.auth.ROLE_ADMIN)
            == "/publicas?status=done")
    # equipe não tem /publicas: vai para /transcricoes sem o vis
    assert _home(app, "vis=public&q=a", app.auth.ROLE_PUBLIC) == "/transcricoes?q=a"


def test_raiz_aba_some_da_query_e_vence_o_vis():
    app = _app()
    assert (_home(app, "aba=media&q=x", app.auth.ROLE_ADMIN) == "/biblioteca?q=x")
    assert _home(app, "aba=inexistente&status=done", app.auth.ROLE_ADMIN) == "/transcricoes?status=done"


def test_page_redirect_for_publicas_equipe():
    app = _app()
    assert app._page_redirect_for("/publicas", app.auth.ROLE_PUBLIC) == "/transcricoes"
    assert app._page_redirect_for("/publicas", app.auth.ROLE_ADMIN) is None


def test_js_sem_resquicios_do_spa():
    from _front import ler_js
    js = ler_js()
    for morto in ("switchMainTab", "_MAIN_TAB_", "_ADMIN_ONLY_TABS", "_navAba",
                  "_syncAbaToUrl", "get('aba')"):
        assert morto not in js, morto
    assert "visibility:" not in js.split("const _VIEW_URL_MAP")[1].split("};")[0]


def test_integracoes_tem_documentacao_e_nenhuma_chave_no_html():
    """A documentação vem do partial e o HTML nunca traz uma chave real."""
    app = _app()
    html = app._render_page("integracoes", app.auth.ROLE_ADMIN).body.decode("utf-8")
    assert 'id="integ-docs"' in html and "/api/v1/docs" in html
    assert not re.search(r"wt_live_[0-9a-f]{8}_[A-Za-z0-9_-]{20,}", html)
    assert "whsec_" not in html or "whsec_…" in html or "whsec_SEU" in html
    assert 'id="main-tab-config"' in html and "Configurações e Integrações" in html
    assert 'class="cfg-tab" href="/integracoes" aria-current="page"' in html
    assert 'id="integ-secret-overlay"' in html
    fim_shell = html.rindex("</div><!-- /.app-shell -->")
    assert html.index('id="integ-secret-overlay"') > fim_shell


# ── faixa de estatísticas do topo ────────────────────────────────────────────
def test_faixa_de_estatisticas_so_em_transcricoes_e_publicas():
    app = _app()
    for pid in sorted(app._PAGES):
        html = app._render_page(pid, app.auth.ROLE_ADMIN).body.decode("utf-8")
        tem = 'id="stat-count"' in html
        assert tem == (pid in ("transcricoes", "publicas")), pid
        assert ('class="stats-row"' in html) == tem, pid


# ── Configurações e Integrações: uma página com abas ─────────────────────────
_ABAS_CONFIG = {"configuracoes": "/configuracoes", "admin-ia": "/admin/ia",
                "config-roteiros": "/configuracoes/roteiros", "integracoes": "/integracoes"}


@pytest.mark.parametrize("pid", sorted(_ABAS_CONFIG))
def test_abas_de_configuracoes(pid):
    app = _app()
    assert app._PAGES[pid][0] == _ABAS_CONFIG[pid] and app._PAGES[pid][2] is True
    assert app._PAGES[pid][1] == "Configurações e Integrações"
    html = app._render_page(pid, app.auth.ROLE_ADMIN).body.decode("utf-8")
    abas = re.findall(r'<a class="cfg-tab" href="([^"]+)"', html)
    assert abas == ["/configuracoes", "/admin/ia", "/configuracoes/roteiros", "/integracoes"]
    assert re.search(r'<a class="cfg-tab" href="%s" aria-current="page"' % re.escape(_ABAS_CONFIG[pid]), html)
    # o item do menu fica aceso em todas as abas, e só ele
    menu = html.split("</nav>")[0]
    tag = re.search(r'<a [^>]*id="main-tab-config"[^>]*>', menu).group(0)
    assert 'href="/configuracoes"' in tag and 'aria-current="page"' in tag
    assert menu.count('aria-current="page"') == 1
    # equipe não entra
    assert app._page_redirect_for(_ABAS_CONFIG[pid], app.auth.ROLE_PUBLIC) == "/transcricoes"


def test_menu_tem_um_item_de_configuracoes_e_nenhum_modal():
    app = _app()
    html = app._render_page("transcricoes", app.auth.ROLE_ADMIN).body.decode("utf-8")
    menu = html.split("</nav>")[0]
    assert menu.count("Configurações e Integrações") == 1
    assert 'id="main-tab-api"' not in menu and "openSettings()" not in menu
    # o "Gerenciar acesso" das Transcrições Públicas continua funcionando (leva para a aba Geral)
    assert "openSettings()" in html


def test_aba_geral_tem_o_conteudo_do_antigo_modal():
    app = _app()
    html = app._render_page("configuracoes", app.auth.ROLE_ADMIN).body.decode("utf-8")
    for necessario in ('id="set-download-concurrent"', 'id="set-transcribe-concurrent"',
                       'id="set-compress-concurrent"', 'id="car-settings-status"', 'id="pub-link"',
                       'id="settings-save-btn"'):
        assert html.count(necessario) == 1, necessario
    corpo = html[html.index('id="card-config"'):]
    assert 'href="/admin/usuarios"' in corpo           # acessos da equipe: em Conta > Usuários
    # login por pessoa: a senha compartilhada da equipe e a do admin saíram da tela
    assert "closeSettings" not in html and 'id="pub-pw-admin"' not in html and 'id="pub-pw-public"' not in html


def test_aba_roteiros_monta_so_a_configuracao():
    app = _app()
    html = app._render_page("config-roteiros", app.auth.ROLE_ADMIN).body.decode("utf-8")
    assert 'id="rt-root"' in html and "roteiros.js" in html and "js/pages/config-roteiros.js" in html
    js = open(os.path.join(ROOT, "static/js/pages/config-roteiros.js"), encoding="utf-8").read()
    assert "mountConfig" in js
    assert app._TAB_TO_PAGE["api"] == "integracoes"     # link antigo /?aba=api continua indo para lá
