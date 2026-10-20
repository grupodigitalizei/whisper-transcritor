"""Biblioteca e Transcrições são o mesmo item visto de dois lados.

O vínculo sempre existiu nos dados (as duas tabelas usam o nome do arquivo),
mas em nenhum lugar da tela: quem estava na Biblioteca não sabia se o item já
tinha transcrição, e quem estava nas Transcrições não sabia chegar na mídia.
"""
import importlib.util
import inspect
import os
import sys
import types

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location(
    "wa_vinculo", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

import asyncio
import zipfile


class _Req:
    """Request mínimo: só o que _role_of/_is_admin consultam."""
    def __init__(self, admin=True):
        self.admin = admin
        self.headers = {}


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    up = tmp_path / "up"
    up.mkdir()
    res = tmp_path / "res"
    res.mkdir()
    monkeypatch.setattr(app, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(app, "RESULTS_DIR", str(res))
    monkeypatch.setattr(app, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(app, "_is_admin", lambda r: True)
    monkeypatch.setattr(app, "_role_of", lambda r: "admin")
    monkeypatch.setattr(app, "_scope_entries", lambda e, r: e)
    monkeypatch.setattr(app, "_require_file_access", lambda f, r: None)
    monkeypatch.setattr(app, "_vis_of", lambda e: app.VIS_PRIVATE)
    monkeypatch.setattr(app, "_original_media_name_for", lambda f: "Minha Aula.mp4")
    monkeypatch.setattr(app, "_ensure_markdown", lambda f: None)
    return {"up": up, "res": res, "raiz": tmp_path}


def _media_history(monkeypatch, media, history):
    monkeypatch.setattr(app, "_load_media", lambda: media)
    monkeypatch.setattr(app, "_load_history", lambda: history)
    return app.api_media_history(_Req())


# ── a Biblioteca passa a saber do estado da transcrição ─────────────────────
def test_item_sem_transcricao(ambiente, monkeypatch):
    (ambiente["up"] / "a.mp4").write_bytes(b"v")
    r = _media_history(monkeypatch, [{"file": "a.mp4"}], [])
    assert r[0]["transcript"] is None


def test_item_transcrito_traz_status_e_modelo(ambiente, monkeypatch):
    (ambiente["up"] / "a.mp4").write_bytes(b"v")
    r = _media_history(monkeypatch, [{"file": "a.mp4"}],
                       [{"file": "a.mp4", "status": "done", "mode": "turbo",
                         "date": "28 de ago.", "task_id": "t1"}])
    t = r[0]["transcript"]
    assert t["status"] == "done" and t["model"] == "turbo" and t["task_id"] == "t1"


@pytest.mark.parametrize("estado", ["queued", "processing", "error"])
def test_estado_em_andamento_ou_falho_tambem_aparece(ambiente, monkeypatch, estado):
    """Quem está na Biblioteca precisa ver que a transcrição está rodando."""
    (ambiente["up"] / "a.mp4").write_bytes(b"v")
    r = _media_history(monkeypatch, [{"file": "a.mp4"}],
                       [{"file": "a.mp4", "status": estado}])
    assert r[0]["transcript"]["status"] == estado


def test_transcricao_de_outro_arquivo_nao_vaza(ambiente, monkeypatch):
    (ambiente["up"] / "a.mp4").write_bytes(b"v")
    r = _media_history(monkeypatch, [{"file": "a.mp4"}],
                       [{"file": "outro.mp4", "status": "done"}])
    assert r[0]["transcript"] is None


# ── ZIP completo de um item da Biblioteca ───────────────────────────────────
def _abrir_zip(resposta):
    return zipfile.ZipFile(resposta.path)


def test_zip_leva_midia_extras_e_transcricao(ambiente, monkeypatch):
    up, res = ambiente["up"], ambiente["res"]
    (up / "a.mp4").write_bytes(b"video")
    (up / "a.capa.jpg").write_bytes(b"capa")
    (up / "a.legendas.srt").write_bytes(b"1\n")
    monkeypatch.setattr(app, "_result_base", lambda f: "a")
    (res / "a").mkdir()
    (res / "a" / "a.txt").write_bytes(b"texto")
    (res / "a" / "a.srt").write_bytes(b"srt")

    r = asyncio.run(app.api_download_media_full("a.mp4", _Req()))
    nomes = _abrir_zip(r).namelist()
    assert "Minha Aula.mp4" in nomes
    assert "Minha Aula.capa.jpg" in nomes
    assert "Minha Aula.legendas.srt" in nomes
    assert any(n.startswith("transcricao/") for n in nomes), \
        "quem baixa 'tudo' não quer descobrir depois que o texto ficou noutra aba"


def test_zip_sem_transcricao_ainda_funciona(ambiente, monkeypatch):
    (ambiente["up"] / "a.mp4").write_bytes(b"v")
    (ambiente["up"] / "a.capa.jpg").write_bytes(b"c")
    monkeypatch.setattr(app, "_result_base", lambda f: "a")
    r = asyncio.run(app.api_download_media_full("a.mp4", _Req()))
    nomes = _abrir_zip(r).namelist()
    assert nomes == ["Minha Aula.mp4", "Minha Aula.capa.jpg"]


def test_zip_de_midia_inexistente_e_404(ambiente, monkeypatch):
    monkeypatch.setattr(app, "_result_base", lambda f: "a")
    with pytest.raises(app.HTTPException) as e:
        asyncio.run(app.api_download_media_full("sumiu.mp4", _Req()))
    assert e.value.status_code == 404


def test_zip_respeita_permissao(ambiente, monkeypatch):
    (ambiente["up"] / "a.mp4").write_bytes(b"v")
    monkeypatch.setattr(app, "_result_base", lambda f: "a")

    # equipe sem acesso ao arquivo: a conferência (desde a rodada 19 numa thread, com o papel
    # lido antes) tem que barrar com 404 antes de montar o ZIP
    monkeypatch.setattr(app, "_is_admin", lambda r: False)
    monkeypatch.setattr(app, "_arquivo_visivel_para_equipe", lambda f: False)
    with pytest.raises(app.HTTPException) as e:
        asyncio.run(app.api_download_media_full("a.mp4", _Req()))
    assert e.value.status_code == 404
    assert not list(ambiente["raiz"].glob("midia_*.zip"))


# ── o ZIP da aba de Transcrições também leva os extras ──────────────────────
def test_zip_da_transcricao_inclui_os_extras():
    assert "for sc_path, sc_ext in _sidecars_for(filename)" in \
        inspect.getsource(app.api_download_with_original)


# ── front: as duas pontes existem e apontam para o lugar certo ──────────────
def _app_js():
    from _front import ler_js
    return ler_js()


@pytest.mark.parametrize("fn", ["irParaTranscricao", "irParaBiblioteca",
                                "dlMediaCompleto", "_chipDeTranscricao",
                                "_temPacote", "_conteudoDoPacote"])
def test_funcoes_da_ponte_existem(fn):
    assert f"function {fn}" in _app_js().replace("async function", "function")


def test_biblioteca_leva_para_a_transcricao():
    assert "irParaTranscricao('${jsAttr(f.file)}'" in _app_js()


def test_transcricao_leva_para_a_biblioteca():
    assert "irParaBiblioteca('${jsAttr(f.file)}'" in _app_js()


def test_grupo_fechado_e_aberto_ao_chegar_nele():
    """Sem abrir o grupo, a linha existe nos dados mas não na tela. A Biblioteca
    é outra página: quem abre o grupo é o init dela, ao ler ?item=."""
    js = _app_js()
    # a ponte (em transcrições) só navega, com o arquivo na query
    ponte = js[js.index("function irParaBiblioteca"):]
    # (por goToPage, que monta ?item= e não navega para quem não tem a Biblioteca)
    assert "goToPage('biblioteca', { item: file })" in ponte[:600]
    # o init da biblioteca abre o grupo, rola e destaca
    from _front import _ler
    bib = _ler("static/js/pages/biblioteca.js")
    init = bib[bib.index("PAGE_INIT = async"):]
    assert "get('item')" in init
    assert "_mediaGruposAbertos.add(item.group)" in init
    assert "row-destacada" in init
    assert "history.replaceState" in init


def test_biblioteca_leva_para_transcricoes_abrir():
    from _front import _ler
    bib = _ler("static/js/pages/biblioteca.js")
    trecho = bib[bib.index("function irParaTranscricao"):]
    assert "goToPage('transcricoes', { abrir: file })" in trecho[:400]


def test_menu_oferece_baixar_so_a_midia_e_o_pacote():
    js = _app_js()
    assert "Baixar tudo em ZIP (${_conteudoDoPacote(f)})" in js
    assert "dlMediaFile('${jsAttr(f.file)}')" in js


def test_pacote_so_aparece_quando_ha_o_que_empacotar():
    """Oferecer 'baixar tudo' num arquivo sem extra nenhum é ZIP de um item só."""
    js = _app_js()
    trecho = js[js.index("function _temPacote"):]
    assert "f.extras?.length || f.transcript?.status === 'done'" in trecho[:300]


def test_transcricoes_le_o_abrir_antes_do_primeiro_render():
    """_syncViewToUrl recria a query só com os filtros; o ?abrir= precisa ser
    capturado na carga do script e tratado no init (viewer ou toast de erro)."""
    from _front import _ler
    js = _ler("static/js/pages/transcricoes.js")
    assert "const _ABRIR_ARQUIVO = new URLSearchParams(location.search).get('abrir')" in js
    init = js[js.index("PAGE_INIT = async"):]
    assert "viewFile(alvo.id)" in init and "Transcrição não encontrada." in init
