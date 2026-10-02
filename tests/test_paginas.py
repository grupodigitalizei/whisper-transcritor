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
            "foo"}  # foo: exemplo dentro de comentário do app.js

_RE_HANDLER = re.compile(r"""\bon[a-z]+\s*=\s*["']\s*([A-Za-z_$][\w$]*)\s*\(""")
_RE_SCRIPT = re.compile(r"""<script[^>]+src="/static/([^"?]+)""")


def _paginas():
    """[(id, html_renderizado, [caminhos de js relativos à raiz])]."""
    if os.path.isdir(os.path.join(ROOT, "templates", "pages")):
        ids = sorted(os.path.splitext(os.path.basename(p))[0]
                     for p in glob.glob(os.path.join(ROOT, "templates", "pages", "*.html")))
        # páginas ainda não registradas em _PAGES não renderizam
        import _front
        app = _front.carregar_app("wa_paginas")
        ids = [i for i in ids if i in getattr(app, "_PAGES", {}) or i == "spa"]
    else:
        ids = ["spa"]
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
    indentação: o app.js tem trechos de topo indentados)."""
    return set(toplevel_decls(js))


def _todos_js():
    achados = []
    for base in ("static/app.js", "static/js/common.js"):
        if _existe(base):
            achados.append(base)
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
    for necessario in ('id="toast-area"', 'id="dialog-overlay"', 'id="settings-overlay"',
                       'id="overlay"', 'js/common.js'):
        assert necessario in html, f"{pid}: falta {necessario}"
    fim_shell = html.rindex("</div><!-- /.app-shell -->")
    for mid in ("overlay", "dialog-overlay", "settings-overlay", "folder-picker-overlay",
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
    html = app._render_page("spa", app.auth.ROLE_PUBLIC).body.decode("utf-8")
    assert 'data-role="public"' in html and 'data-page="spa"' in html
