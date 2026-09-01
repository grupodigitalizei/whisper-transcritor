"""Nome do item: o título de verdade, mais o link de onde veio.

O nome que a Biblioteca mostrava era o "título" cru do extractor. Em post de
rede social isso é a legenda inteira — no Facebook, precedida do painel de
métricas ("95K views · 1.6K reactions | …") — e o link não aparecia em lugar
nenhum, então não dava para saber de onde a mídia veio sem abrir o item.
"""
import importlib.util
import os
import sys
import types

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location(
    "wa_nome", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


# ── o painel de métricas não é título ───────────────────────────────────────
@pytest.mark.parametrize("cru,esperado", [
    ("95K views · 1.6K reactions | Ganhar peso me rende R$ 120 mil", "Ganhar peso me rende R$ 120 mil"),
    ("4.7M views · 39K reactions | O que aconteceu", "O que aconteceu"),
    ("1.2K views | Só views", "Só views"),
    ("500 comments · 20 shares | Com comentários", "Com comentários"),
    ("2,3 mil visualizações · 40 reações | Em português", "Em português"),
])
def test_metricas_saem_da_frente(cru, esperado):
    assert app._titulo_de_post(cru) == esperado


@pytest.mark.parametrize("titulo", [
    "Video by deiwidoliveirapro",
    "Como fazer pão | Receita da vovó",
    "Reação ao vivo",
])
def test_titulo_limpo_nao_e_mexido(titulo):
    """Uma barra no meio não significa métrica — não pode comer o texto."""
    assert app._titulo_de_post(titulo) == titulo


def test_titulo_longo_e_cortado_em_palavra_inteira():
    longo = "palavra " * 40
    r = app._titulo_de_post(longo)
    assert len(r) <= app._TITULO_MAX + 1     # +1 do reticências
    assert r.endswith("…")
    assert not r.rstrip("…").endswith("palav"), "não pode cortar no meio da palavra"


def test_quebra_de_linha_vira_espaco():
    assert app._titulo_de_post("linha um\nlinha dois") == "linha um linha dois"


@pytest.mark.parametrize("entrada", ["", None, "   "])
def test_titulo_vazio_nao_quebra(entrada):
    assert app._titulo_de_post(entrada) == ""


# ── o link ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("url,esperado", [
    ("https://www.facebook.com/reel/123", "facebook.com/reel/123"),
    ("https://www.instagram.com/reel/ABC/", "instagram.com/reel/ABC"),
    ("http://m.facebook.com/reel/9/", "facebook.com/reel/9"),
    ("https://web.facebook.com/reel/9", "facebook.com/reel/9"),
    ("https://youtu.be/xyz", "youtu.be/xyz"),
])
def test_link_fica_curto_e_ainda_identifica(url, esperado):
    assert app._link_curto(url) == esperado


def test_sem_url_nao_inventa_link():
    assert app._link_curto("") == "" and app._link_curto(None) == ""


# ── o nome montado ──────────────────────────────────────────────────────────
def test_nome_traz_titulo_e_link():
    r = app._nome_com_origem("95K views · 2K reactions | Meu vídeo",
                             "https://www.facebook.com/reel/123")
    assert r == "Meu vídeo — facebook.com/reel/123"


def test_so_titulo_quando_nao_ha_link():
    assert app._nome_com_origem("Meu vídeo", "") == "Meu vídeo"


def test_so_link_quando_nao_ha_titulo():
    """Melhor o endereço do que 'Media Secundária'."""
    assert app._nome_com_origem("", "https://www.facebook.com/reel/123") == \
        "facebook.com/reel/123"


def test_sem_titulo_e_sem_link_ainda_tem_nome():
    assert app._nome_com_origem("", "") == "mídia"


# ── o nome vira nome de arquivo no download ─────────────────────────────────
def test_barra_do_link_nao_vira_caminho(monkeypatch):
    """Barra num nome de arquivo é separador de diretório: o Content-Disposition
    sairia truncado ou o download seria recusado."""
    monkeypatch.setattr(app, "_load_history",
                        lambda: [{"file": "abc.mp4", "name": "Meu vídeo — facebook.com/reel/123"}])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    nome = app._original_media_name_for("abc.mp4")
    assert "/" not in nome
    assert nome == "Meu vídeo — facebook.com-reel-123.mp4"


@pytest.mark.parametrize("perigoso", ['a/b', 'a\\b', 'a:b', 'a*b', 'a?b', 'a"b', 'a<b', 'a>b', 'a|b'])
def test_todo_separador_e_neutralizado(monkeypatch, perigoso):
    monkeypatch.setattr(app, "_load_history", lambda: [{"file": "x.mp4", "name": perigoso}])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    nome = app._original_media_name_for("x.mp4")
    assert not any(c in nome for c in '/\\:*?"<>|')


def test_extensao_continua_sendo_anexada(monkeypatch):
    monkeypatch.setattr(app, "_load_history", lambda: [{"file": "x.mp4", "name": "Sem extensão"}])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    assert app._original_media_name_for("x.mp4").endswith(".mp4")


# ── os três caminhos de download usam a mesma composição ────────────────────
import inspect


@pytest.mark.parametrize("fn,trecho", [
    (app._run_social_download_only, "_nome_com_origem(res.get(\"title\")"),
    (app._run_download_only, "_nome_com_origem(title, url)"),
])
def test_caminhos_de_download_compoem_o_nome(fn, trecho):
    assert trecho in inspect.getsource(fn)


def test_caminho_de_imagem_tambem():
    assert "titulo_base = _nome_com_origem(" in inspect.getsource(app._run_download_only)
