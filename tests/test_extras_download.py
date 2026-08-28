"""Capa, legendas e metadados aparecem junto do item que os trouxe.

Dois bugs distintos moravam aqui:
  1. Num link de rede social, as opções do Download Avançado eram DESCARTADAS
     no kickoff — marcar "Capa" não gerava nada e não dava erro.
  2. No caminho normal, o yt-dlp embutia e APAGAVA os arquivos, e os sidecars
     que sobravam só eram reconhecidos com prefixo `ig_`.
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
    "wa_extras", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

from social import medialink


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    d = tmp_path / "up"
    d.mkdir()
    monkeypatch.setattr(app, "UPLOAD_DIR", str(d))
    return d


# ── sidecars deixaram de ser exclusividade da aba de Redes Sociais ───────────
def test_sidecar_de_qualquer_midia_e_encontrado(uploads):
    """O download do YouTube grava os mesmos arquivos e antes eram invisíveis."""
    (uploads / "ab12cd_download.mp4").write_bytes(b"v")
    (uploads / "ab12cd_download.capa.jpg").write_bytes(b"i")
    achados = dict((suf, cam) for cam, suf in app._sidecars_for("ab12cd_download.mp4"))
    assert ".capa.jpg" in achados


def test_todos_os_quatro_tipos(uploads):
    (uploads / "x.mp4").write_bytes(b"v")
    for ext in app._SIDECAR_EXTS:
        (uploads / f"x{ext}").write_bytes(b"d")
    assert len(app._sidecars_for("x.mp4")) == 4


def test_carrossel_compartilha_os_extras_do_post(uploads):
    """Os 8 arquivos de um post têm a mesma capa — ela é do post, não do item."""
    (uploads / "ig_ABC_3.mp4").write_bytes(b"v")
    (uploads / "ig_ABC.capa.jpg").write_bytes(b"i")
    assert len(app._sidecars_for("ig_ABC_3.mp4")) == 1


def test_extra_do_proprio_item_ganha_do_extra_do_post(uploads):
    (uploads / "ig_ABC_3.mp4").write_bytes(b"v")
    (uploads / "ig_ABC.capa.jpg").write_bytes(b"post")
    (uploads / "ig_ABC_3.capa.jpg").write_bytes(b"item")
    caminho = app._sidecars_for("ig_ABC_3.mp4")[0][0]
    assert open(caminho, "rb").read() == b"item"


def test_midia_sem_extras_nao_inventa_nada(uploads):
    (uploads / "sozinho.mp4").write_bytes(b"v")
    assert app._sidecars_for("sozinho.mp4") == []


# ── limpeza: extra não pode ficar órfão nem sumir cedo demais ────────────────
def test_extra_do_post_some_com_o_ultimo_arquivo(uploads):
    (uploads / "ig_ABC.capa.jpg").write_bytes(b"i")
    app._cleanup_social_sidecars("ig_ABC_1.mp4")     # nada mais no disco
    assert not (uploads / "ig_ABC.capa.jpg").exists()


def test_extra_do_post_sobrevive_enquanto_houver_irmao(uploads):
    (uploads / "ig_ABC_2.mp4").write_bytes(b"v")
    (uploads / "ig_ABC.capa.jpg").write_bytes(b"i")
    app._cleanup_social_sidecars("ig_ABC_1.mp4")
    assert (uploads / "ig_ABC.capa.jpg").exists(), "ainda existe o item 2 usando essa capa"


def test_extra_do_proprio_item_some_com_ele(uploads):
    (uploads / "ig_ABC_2.mp4").write_bytes(b"v")
    (uploads / "ig_ABC_1.capa.jpg").write_bytes(b"i")
    app._cleanup_social_sidecars("ig_ABC_1.mp4")
    assert not (uploads / "ig_ABC_1.capa.jpg").exists()


# ── renomeio para a convenção ────────────────────────────────────────────────
def test_extras_viram_nomes_previsiveis(uploads, tmp_path):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    (tmp / "qualquer.webp").write_bytes(b"i")
    (tmp / "qualquer.pt.srt").write_bytes(b"s")
    (tmp / "qualquer.info.json").write_bytes(b"{}")
    app._guardar_extras("base", {"capa": str(tmp / "qualquer.webp"),
                                 "legendas": str(tmp / "qualquer.pt.srt"),
                                 "meta": str(tmp / "qualquer.info.json")})
    assert sorted(os.listdir(uploads)) == ["base.capa.jpg", "base.legendas.srt",
                                           "base.meta.json"]


def test_extra_que_nao_existe_e_ignorado_sem_erro(uploads):
    app._guardar_extras("base", {"capa": "/nao/existe.jpg"})
    assert os.listdir(uploads) == []


def test_extras_vazio_nao_quebra(uploads):
    app._guardar_extras("base", None)
    app._guardar_extras("base", {})


def test_acha_os_avulsos_do_ytdlp_pelo_prefixo(uploads):
    (uploads / "aaa_download.mp4").write_bytes(b"v")
    (uploads / "aaa_download.webp").write_bytes(b"i")
    (uploads / "aaa_download.info.json").write_bytes(b"{}")
    (uploads / "bbb_outro.webp").write_bytes(b"i")     # de outro download
    r = app._extras_ao_lado("aaa_download", "aaa_download.mp4")
    assert set(r) == {"capa", "meta"}
    assert "bbb" not in str(r)


def test_nao_reprocessa_o_que_ja_esta_na_convencao(uploads):
    (uploads / "x.mp4").write_bytes(b"v")
    (uploads / "x.capa.jpg").write_bytes(b"i")
    assert app._extras_ao_lado("x", "x.mp4") == {}


# ── o bug do kickoff: opção marcada e jogada fora ────────────────────────────
def test_kickoff_social_repassa_as_opcoes(monkeypatch):
    """Marcar Capa/Legendas/Metadados num link de Instagram não fazia nada."""
    capturado = {}

    class ThreadFalsa:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            capturado.update(kwargs or {})

        def start(self):
            pass

    monkeypatch.setattr(app, "_is_social_dl_url", lambda u: True)
    monkeypatch.setattr(app.threading, "Thread", ThreadFalsa)
    monkeypatch.setattr(app.gdrive, "is_gdrive_url", lambda u: False)
    app._kickoff_download_only("https://instagram.com/p/x", "video", "best",
                               subtitles=True, thumbnail=True, metadata=True,
                               folder="Campanhas")
    assert capturado["thumbnail"] is True
    assert capturado["metadata"] is True
    assert capturado["subtitles"] is True
    assert capturado["folder"] == "Campanhas"


def test_worker_social_aceita_essas_opcoes():
    """Repassar sem o worker aceitar viraria TypeError dentro da thread."""
    p = inspect.signature(app._run_social_download_only).parameters
    assert {"subtitles", "sub_langs", "auto_subs", "thumbnail",
            "metadata", "folder"} <= set(p)


# ── medialink: o yt-dlp precisa MANDAR gravar os extras ──────────────────────
def test_opcoes_do_ytdlp_para_cada_extra(monkeypatch, tmp_path):
    visto = {}

    class Falso:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download=True): return {"entries": []}

    monkeypatch.setattr(medialink, "_ydl", lambda o, c=None: (visto.update(o), Falso())[1])
    monkeypatch.setattr(medialink, "_download_via_browser",
                        lambda u, d, p=None: {"dest": d, "file": "/x/a.mp4", "title": "t"})
    medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path),
                           extras={"thumbnail": True, "metadata": True,
                                   "subtitles": True, "sub_langs": "pt", "auto_subs": True})
    assert visto["writethumbnail"] is True
    assert visto["writeinfojson"] is True
    assert visto["writesubtitles"] is True
    assert visto["writeautomaticsub"] is True
    assert visto["subtitleslangs"] == ["pt"]


def test_sem_extras_nao_pede_nada_a_mais(monkeypatch, tmp_path):
    visto = {}

    class Falso:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download=True): return {"entries": []}

    monkeypatch.setattr(medialink, "_ydl", lambda o, c=None: (visto.update(o), Falso())[1])
    monkeypatch.setattr(medialink, "_download_via_browser",
                        lambda u, d, p=None: {"dest": d, "file": "/x/a.mp4", "title": "t"})
    medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path))
    assert "writethumbnail" not in visto and "writeinfojson" not in visto


def test_classifica_o_que_sobrou_no_diretorio(tmp_path):
    for n in ("v.mp4", "v.webp", "v.pt.srt", "v.info.json"):
        (tmp_path / n).write_bytes(b"x")
    r = medialink._extras_no_diretorio(str(tmp_path), [str(tmp_path / "v.mp4")])
    assert set(r) == {"capa", "legendas", "meta"}
    assert r["capa"].endswith("v.webp")


def test_a_midia_nunca_e_confundida_com_extra(tmp_path):
    """Num carrossel de fotos, as imagens ESTÃO em files — não são capa."""
    for n in ("1_a.jpg", "2_b.jpg"):
        (tmp_path / n).write_bytes(b"x")
    midias = [str(tmp_path / "1_a.jpg"), str(tmp_path / "2_b.jpg")]
    assert medialink._extras_no_diretorio(str(tmp_path), midias) == {}


# ── caminho normal: os arquivos precisam SOBREVIVER ao embed ─────────────────
def test_embed_nao_apaga_mais_capa_e_legenda():
    fonte = inspect.getsource(app._run_download_only)
    assert "'already_have_thumbnail': True" in fonte
    assert "'already_have_subtitle': True" in fonte
    assert "ydl_opts['writeinfojson'] = True" in fonte


# ── a rota que entrega o extra ───────────────────────────────────────────────
def test_tipo_de_conteudo_e_explicito_em_todos():
    """Deixar o Starlette adivinhar é como um .txt vira página executável."""
    assert set(app._SIDECAR_MIME) == set(app._SIDECAR_EXTS)
    assert "text/html" not in str(app._SIDECAR_MIME)


def test_so_a_capa_pode_abrir_no_navegador():
    inlineaveis = [e for e, (_, ok) in app._SIDECAR_MIME.items() if ok]
    assert inlineaveis == [".capa.jpg"]


def test_todo_sidecar_tem_rotulo_para_a_tela():
    assert set(app._SIDECAR_ROTULOS) == set(app._SIDECAR_EXTS)
