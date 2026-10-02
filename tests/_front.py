"""Leitura do front para os testes que conferem texto de HTML/JS.

O front está sendo dividido em páginas (common.js + pages/*.js, templates
Jinja). Estes helpers escondem onde o código mora: enquanto a divisão não
terminou, caem no index.html e no app.js.
"""
import glob
import importlib.util
import os
import sys
import types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def _ler(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _existe(rel):
    return os.path.exists(os.path.join(ROOT, rel))


def arquivos_js():
    """Caminhos relativos de todo o JS do app (common, páginas e, enquanto
    existir, o app.js)."""
    lista = []
    if _existe("static/js/common.js"):
        lista.append("static/js/common.js")
    pasta = os.path.join(ROOT, "static", "js", "pages")
    for p in sorted(glob.glob(os.path.join(pasta, "*.js"))):
        lista.append(os.path.relpath(p, ROOT))
    if _existe("static/app.js"):
        lista.append("static/app.js")
    return lista


def ler_js():
    """Todo o JS concatenado."""
    return "\n".join(_ler(p) for p in arquivos_js())


def arquivos_html():
    lista = []
    if _existe("templates/layout.html"):
        lista.append("templates/layout.html")
    pasta = os.path.join(ROOT, "templates", "pages")
    for p in sorted(glob.glob(os.path.join(pasta, "*.html"))):
        lista.append(os.path.relpath(p, ROOT))
    if not lista and _existe("index.html"):
        lista.append("index.html")
    return lista


def ler_html():
    """Todos os fragmentos de HTML concatenados (layout + páginas)."""
    return "\n".join(_ler(p) for p in arquivos_html())


def carregar_app(nome="wa_front"):
    sys.modules.setdefault("whisper", types.ModuleType("whisper"))
    spec = importlib.util.spec_from_file_location(
        nome, os.path.join(ROOT, "whisper-app.py"))
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    return app


def render(page_id="transcricoes", role="admin"):
    """HTML final de uma página. Sem o renderizador de templates, devolve o
    index.html."""
    if _existe("templates/layout.html"):
        app = carregar_app("wa_front_render")
        if hasattr(app, "_render_page"):
            # página ainda não extraída do SPA: o conteúdo dela mora em "spa"
            if page_id not in getattr(app, "_PAGES", {}):
                page_id = "spa"
            return app._render_page(page_id, role).body.decode("utf-8")
    return _ler("index.html")


def resposta_pagina(page_id="transcricoes", role="admin"):
    """Resposta HTTP de uma página (para conferir headers)."""
    app = carregar_app("wa_front_resp")
    if hasattr(app, "_render_page"):
        if page_id not in getattr(app, "_PAGES", {}):
            page_id = "spa"
        return app._render_page(page_id, role)
    import asyncio
    return asyncio.run(app.serve_html())
