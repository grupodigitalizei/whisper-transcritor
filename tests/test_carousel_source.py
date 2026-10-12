"""Testes de carousel.source — sem rede."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import carousel  # noqa: E402
from carousel import source  # noqa: E402


@pytest.fixture(autouse=True)
def _limpa(tmp_path):
    from carousel import store
    store.set_base_dir(tmp_path / "carousels")   # config/uso de IA (v2) ficam no tmp
    antigo = dict(carousel.deps())
    carousel.deps().clear()
    yield
    carousel.deps().clear()
    carousel.deps().update(antigo)
    store.set_base_dir(None)


def test_request_valida():
    source.CreateRequest().validate()
    with pytest.raises(source.SourceError):
        source.CreateRequest(style="nao-existe").validate()
    with pytest.raises(source.SourceError):
        source.CreateRequest(format="2:1").validate()
    with pytest.raises(source.SourceError):
        source.CreateRequest(image_source="x").validate()
    with pytest.raises(source.SourceError):
        source.CreateRequest(photo_paths=["a"] * 11).validate()


def test_build_text_omite_secoes_vazias():
    t = source.build_text("fala", "", "nota")
    assert t == "[TRANSCRIÇÃO]\nfala\n\n[TEXTO ENVIADO]\nnota"
    assert source.build_text("", "leg", "") == "leg"          # uma parte só: sem rótulo
    assert source.build_text("", "", "só o texto") == "só o texto"
    assert source.build_text("", "", "") == ""


def test_check_enough():
    with pytest.raises(source.SourceError, match="Conteúdo insuficiente"):
        source.check_enough("curto", [])
    source.check_enough("curto", ["img"])
    source.check_enough("x" * 40, [])


def test_adaptadores_ausentes_dao_erro_claro(tmp_path):
    with pytest.raises(source.SourceError, match="não está disponível"):
        source.fetch_link("https://x.com/a", str(tmp_path))
    with pytest.raises(source.SourceError, match="transcrição não está disponível"):
        source.transcribe_media("a.mp4", "small", "pt", None)
    with pytest.raises(source.SourceError, match="biblioteca"):
        source.load_library_transcript("a.txt")


def test_fetch_social_usa_download_sem_e_classifica(tmp_path):
    eventos = []

    class Sem:
        def __enter__(self):
            eventos.append("in")

        def __exit__(self, *a):
            eventos.append("out")

    def social(url, dest):
        eventos.append("baixa")
        v, f = os.path.join(dest, "a.mp4"), os.path.join(dest, "b.jpg")
        for p in (v, f):
            Path(p).write_bytes(b"x")
        return {"files": [v, f, "/nao/existe.mp4"], "title": "T", "caption": "legenda do post",
                "extras": {}}

    carousel.configure(validate_url=lambda u: eventos.append("valida"), is_social_url=lambda u: True,
                       download_social=social, download_sem=Sem())
    r = source.fetch_link("https://instagram.com/reel/x", str(tmp_path / "d"))
    assert eventos == ["valida", "in", "baixa", "out"]
    assert [os.path.basename(p) for p in r["videos"]] == ["a.mp4"]
    assert [os.path.basename(p) for p in r["photos"]] == ["b.jpg"]
    assert r["caption"] == "legenda do post" and r["title"] == "T"


def test_fetch_generico_e_legenda_de_extras(tmp_path):
    cap = tmp_path / "c.txt"
    cap.write_text("texto no arquivo", encoding="utf-8")

    def generic(url, dest):
        p = os.path.join(dest, "a.mp3")
        Path(p).write_bytes(b"x")
        return {"files": [p], "title": "G", "extras": {"caption": str(cap)}}

    carousel.configure(validate_url=lambda u: None, is_social_url=lambda u: False,
                       download_generic=generic)
    r = source.fetch_link("https://site.com/v", str(tmp_path / "d"))
    assert len(r["audios"]) == 1 and r["caption"] == "texto no arquivo"


def test_fetch_url_invalida_propaga(tmp_path):
    def bad(u):
        raise ValueError("URL não permitida.")
    carousel.configure(validate_url=bad)
    with pytest.raises(ValueError, match="não permitida"):
        source.fetch_link("http://127.0.0.1/x", str(tmp_path))


def test_fetch_sem_nada_util_falha(tmp_path):
    carousel.configure(validate_url=lambda u: None, is_social_url=lambda u: False,
                       download_generic=lambda u, d: {"files": [], "title": ""})
    with pytest.raises(source.SourceError):
        source.fetch_link("https://site.com/v", str(tmp_path))


def test_transcribe_media_passa_on_sub():
    subs = []

    class J:
        def sub(self, label, pct=None):
            subs.append(label)

    def tr(path, model, language, on_sub):
        on_sub("Transcrevendo…")
        return "  olá  "

    carousel.configure(transcribe=tr)
    assert source.transcribe_media("a.mp4", "small", "pt", J()) == "olá"
    assert subs == ["Na fila de transcrição…", "Transcrevendo…"]
