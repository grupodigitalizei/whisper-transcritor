"""O que dá para baixar de um lado tem de dar do outro.

Biblioteca e Transcrições são o mesmo item. Faltava simetria nos dois sentidos:
a Biblioteca não entregava a transcrição, e a aba de Transcrições não entregava
capa, legendas e metadados — cada um só sabia oferecer a própria metade.
"""
import asyncio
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
    "wa_simetria", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


def _ler(nome):
    with open(os.path.join(_ROOT, nome), encoding="utf-8") as fh:
        return fh.read()


def _corpo(nome, arquivo=None):
    """Recorta o corpo de uma função contando chaves."""
    from _front import ler_js
    fonte = _ler(arquivo) if arquivo else ler_js()
    ini = fonte.index(f"function {nome}(")
    nivel, i = 0, fonte.index("{", ini)
    for i in range(i, len(fonte)):
        if fonte[i] == "{":
            nivel += 1
        elif fonte[i] == "}":
            nivel -= 1
            if nivel == 0:
                return fonte[ini:i + 1]
    raise AssertionError(f"não achei o fim de {nome}()")


# ── backend: as duas APIs devolvem os extras ────────────────────────────────
class _Req:
    pass


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    up = tmp_path / "up"
    up.mkdir()
    monkeypatch.setattr(app, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(app, "_role_of", lambda r: "admin")
    monkeypatch.setattr(app, "_scope_entries", lambda e, r: e)
    monkeypatch.setattr(app, "_vis_of", lambda e: app.VIS_PRIVATE)
    monkeypatch.setattr(app, "_media_type_for", lambda f: "video")
    return up


def test_historico_devolve_os_extras(ambiente, monkeypatch):
    (ambiente / "a.mp4").write_bytes(b"v")
    (ambiente / "a.capa.jpg").write_bytes(b"i")
    (ambiente / "a.legendas.srt").write_bytes(b"1")
    monkeypatch.setattr(app, "_load_history", lambda: [{"file": "a.mp4", "status": "done"}])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    r = asyncio.run(app.api_history(_Req()))
    assert {x["kind"] for x in r[0]["extras"]} == {".capa.jpg", ".legendas.srt"}


def test_as_duas_apis_veem_a_mesma_lista(ambiente, monkeypatch):
    """Divergir aqui é o começo de uma aba oferecer o que a outra não tem."""
    (ambiente / "a.mp4").write_bytes(b"v")
    for ext in (".capa.jpg", ".meta.json"):
        (ambiente / f"a{ext}").write_bytes(b"x")
    hist = [{"file": "a.mp4", "status": "done"}]
    monkeypatch.setattr(app, "_load_history", lambda: hist)
    monkeypatch.setattr(app, "_load_media", lambda: [{"file": "a.mp4"}])
    da_transcricao = asyncio.run(app.api_history(_Req()))[0]["extras"]
    da_biblioteca = asyncio.run(app.api_media_history(_Req()))[0]["extras"]
    assert da_transcricao == da_biblioteca


def test_original_apagado_nao_lista_extras(ambiente, monkeypatch):
    """Sem o arquivo, os sidecars já foram embora com ele."""
    monkeypatch.setattr(app, "_load_history", lambda: [{"file": "sumiu.mp4"}])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    assert asyncio.run(app.api_history(_Req()))[0]["extras"] == []


# ── Biblioteca → transcrição ────────────────────────────────────────────────
def test_biblioteca_oferece_baixar_a_transcricao():
    assert "baixarTranscricaoDaMidia('${jsAttr(f.file)}')" in __import__("_front").ler_js()


def test_so_oferece_quando_a_transcricao_esta_pronta():
    js = __import__("_front").ler_js()
    assert "${f.transcript?.status === 'done' ? `" in js


def test_usa_a_rota_por_nome_de_arquivo():
    """Depender da lista `files` quebraria se a outra aba nunca foi aberta."""
    corpo = _corpo("baixarTranscricaoDaMidia")
    assert "/api/download/${encodeURIComponent(file)}/${fmt}" in corpo
    assert "files.find" not in corpo


@pytest.mark.parametrize("fmt", ["txt", "srt", "timestamps", "md", "json"])
def test_todos_os_formatos_da_rota_sao_oferecidos(fmt):
    """A tela não pode oferecer menos do que o backend sabe entregar."""
    js = __import__("_front").ler_js()
    lista = js[js.index("_FORMATOS_DE_TRANSCRICAO = ["):]
    lista = lista[:lista.index("];")]
    assert f"value: '{fmt}'" in lista


def test_a_lista_de_formatos_e_uma_so():
    """Duas listas viram duas verdades: uma aba ganha um formato, a outra não."""
    assert __import__("_front").ler_js().count("_FORMATOS_DE_TRANSCRICAO = [") == 1


# ── Transcrições → extras ───────────────────────────────────────────────────
def test_menu_da_transcricao_lista_os_extras():
    js = __import__("_front").ler_js()
    assert "Ver ${esc(x.label.toLowerCase())} (baixar dentro)" in js


def test_linha_da_transcricao_mostra_os_chips():
    js = __import__("_front").ler_js()
    assert js.count("_chipsDeExtras(f)") >= 2, "Biblioteca e Transcrições"


def test_historico_carrega_extras_para_a_tela():
    assert "extras:         Array.isArray(h.extras) ? h.extras : []" in __import__("_front").ler_js()


def test_nome_do_item_e_achado_nas_duas_listas():
    """A visualização é aberta das duas abas; olhar só uma delas mostraria o
    nome interno do arquivo em vez do título."""
    corpo = _corpo("_nomeCurto")
    assert "_mediaFiles.find" in corpo and "files.find" in corpo


# ── as duas pontas continuam existindo ──────────────────────────────────────
@pytest.mark.parametrize("rota", ["api_download", "api_media_extra",
                                  "api_download_media_full", "api_download_with_original"])
def test_rotas_dos_dois_lados(rota):
    assert hasattr(app, rota)
