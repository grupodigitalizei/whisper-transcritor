"""Front do login por contas: as telas sem sessão (HTML puro + auth.js) e as
telas logadas (Minha conta, Usuários) — o que dá para provar sem navegador.

Telas sem sessão não carregam common.js: ele chama /api/me e instala o embrulho
de CSRF, nada disso existe antes do login. E elas saem com `no-store` — a tela
de redefinir recebe um token na URL, e nada dela pode ficar em cache.
"""
import glob
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _asgi import chamar  # noqa: E402
from _front import ROOT, carregar_app  # noqa: E402

wa = carregar_app("wa_contas_front")

PAGINAS_SEM_SESSAO = {"/login": "login", "/recuperar-senha": "recuperar", "/redefinir-senha": "redefinir"}
_NODE = shutil.which("node")


def _ler(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


# ── páginas sem sessão ───────────────────────────────────────────────────
@pytest.mark.parametrize("path, tela", sorted(PAGINAS_SEM_SESSAO.items()))
def test_pagina_sem_sessao_html_no_store_sem_common_js(path, tela):
    s, h, b = chamar(wa.app, "GET", path)
    assert s == 200
    assert h.get("content-type", "").startswith("text/html")
    assert "no-store" in h.get("cache-control", "")
    html = b.decode("utf-8")
    assert "common.js" not in html
    assert "contas/auth.js" in html
    assert f'data-tela="{tela}"' in html
    assert "{{" not in html and "{%" not in html            # HTML puro, não Jinja


def test_redefinir_nao_vaza_referrer():
    # O token vem na URL; sem isso ele iria no Referer de qualquer recurso externo.
    _s, h, _b = chamar(wa.app, "GET", "/redefinir-senha?token=abc")
    assert h.get("referrer-policy") == "no-referrer"


def test_pagina_sem_sessao_nao_ecoa_o_token_da_url():
    _s, _h, b = chamar(wa.app, "GET", "/redefinir-senha?token=TOKEN-NA-URL-123&convite=1")
    assert b"TOKEN-NA-URL-123" not in b


def test_campos_com_label_e_autocomplete_certos():
    login = _ler("templates/contas/login.html")
    assert 'autocomplete="username"' in login and 'autocomplete="current-password"' in login
    assert 'autocomplete="one-time-code"' in login
    assert "aria-live" in login
    assert "/recuperar-senha" in login
    redef = _ler("templates/contas/redefinir.html")
    assert redef.count('autocomplete="new-password"') >= 2
    for nome in ("login", "recuperar", "redefinir"):
        html = _ler(f"templates/contas/{nome}.html")
        assert "<label" in html, nome
        assert "aria-live" in html, nome


def test_sem_cadastro_publico():
    login = _ler("templates/contas/login.html").lower()
    assert "criar conta" not in login and "cadastre-se" not in login
    assert "administrador" in login


def test_auth_js_usa_as_rotas_do_contrato_e_tira_o_token_da_barra():
    js = _ler("static/contas/auth.js")
    for rota in ("/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci", "/api/auth/redefinir"):
        assert rota in js, rota
    assert "history.replaceState" in js
    assert "dataset.tela" in js
    assert "location.replace" in js


def test_login_html_da_raiz_nao_existe_mais():
    assert not os.path.exists(os.path.join(ROOT, "login.html"))


# ── sintaxe do JS ─────────────────────────────────────────────────────────
@pytest.mark.skipif(_NODE is None, reason="node não instalado")
@pytest.mark.parametrize("rel", ["static/contas/auth.js", "static/js/pages/conta.js",
                                 "static/js/pages/usuarios.js", "static/js/common.js"])
def test_node_check(rel):
    r = subprocess.run([_NODE, "--check", os.path.join(ROOT, rel)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ── telas logadas ─────────────────────────────────────────────────────────
def test_pagina_conta_renderiza():
    html = wa._render_page("conta", "public").body.decode("utf-8")
    assert 'id="card-conta"' in html
    assert "js/pages/conta.js" in html and "contas/conta.css" in html
    assert html.index("js/common.js") < html.index("js/pages/conta.js")    # common antes


def test_pagina_usuarios_renderiza():
    html = wa._render_page("usuarios", "admin").body.decode("utf-8")
    assert 'id="card-usuarios"' in html
    assert "js/pages/usuarios.js" in html
    assert html.index("js/common.js") < html.index("js/pages/usuarios.js")


def test_render_aceita_usuario_e_modulos():
    usuario = {"id": 1, "email": "ana@teste.local", "nome": "Ana Souza", "iniciais": "AS",
               "is_admin": False, "ativo": True, "tem_senha": True, "totp_ativo": False,
               "criado_em": 0, "ultimo_login_em": None}
    html = wa._render_page("transcricoes", "public", usuario=usuario,
                           modulos=frozenset({"transcricoes"})).body.decode("utf-8")
    assert 'href="/carrosseis"' not in html
    assert 'href="/conta"' in html
    # as chamadas antigas continuam valendo (testes e Bearer): menu completo
    antigo = wa._render_page("transcricoes", "admin").body.decode("utf-8")
    assert 'href="/carrosseis"' in antigo and 'href="/admin/usuarios"' in antigo


def test_menu_tem_minha_conta_e_usuarios():
    assert wa._TAB_TO_PAGE["account"] == "conta" and wa._TAB_TO_PAGE["users"] == "usuarios"
    itens = {it["tab"]: it for g in wa._NAV for it in g["items"]}
    assert itens["account"]["href"] == "/conta" and itens["account"]["admin_only"] is False
    assert itens["users"]["href"] == "/admin/usuarios" and itens["users"]["admin_only"] is True


# ── common.js ─────────────────────────────────────────────────────────────
def test_common_js_tem_o_embrulho_de_csrf():
    js = _ler("static/js/common.js")
    assert "X-WT-CSRF" in js and "wt_csrf" in js
    assert "/api/auth/csrf" in js
    assert "window.fetch" in js
    assert "conta" in js and "usuarios" in js            # PAGE_URLS
    assert "changePassword" not in js and "revokePublicSessions" not in js


def test_nada_referencia_as_rotas_da_senha_compartilhada():
    arquivos = (glob.glob(os.path.join(ROOT, "templates", "**", "*.html"), recursive=True)
                + glob.glob(os.path.join(ROOT, "static", "**", "*.js"), recursive=True))
    for p in arquivos:
        with open(p, encoding="utf-8") as fh:
            txt = fh.read()
        rel = os.path.relpath(p, ROOT)
        assert "/api/auth/password" not in txt, rel
        assert "revoke-public" not in txt, rel
        assert "/api/auth/state" not in txt, rel


def test_telas_sem_sessao_nao_chamam_api_me():
    # (comentário pode citar a rota; o que não pode é a string sendo chamada)
    import re
    js = _ler("static/contas/auth.js")
    assert not re.search(r"""["'`]/api/me["'`?]""", js)
