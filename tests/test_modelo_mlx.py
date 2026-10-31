"""Modelo "mlx-turbo": Whisper large-v3-turbo rodando na GPU do chip Apple via mlx-whisper.

O app trata o MLX como mais um modelo da lista: mesma validação, mesmo cache em
_load_model e o mesmo _transcribe_one, porque o adaptador devolve o formato do
Whisper original (text/segments/language). Aqui o mlx_whisper é simulado.
"""
import importlib.util
import os
import sys
import types

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.join(_HERE, "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))  # evita importar torch
_spec = importlib.util.spec_from_file_location("whisper_app_mlx_test", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


@pytest.fixture
def mlx_falso(monkeypatch):
    """mlx_whisper simulado que registra a chamada e devolve o formato real."""
    chamadas = []

    def transcribe(path, path_or_hf_repo=None, language=None, task=None, verbose=None):
        chamadas.append(dict(path=path, repo=path_or_hf_repo, language=language, task=task, verbose=verbose))
        return {"text": " Olá turma. Vamos começar.",
                "segments": [{"start": 0.0, "end": 1.5, "text": " Olá turma."},
                             {"start": 1.5, "end": 3.0, "text": " Vamos começar."}],
                "language": language or "pt"}

    modulo = types.ModuleType("mlx_whisper")
    modulo.transcribe = transcribe
    monkeypatch.setitem(sys.modules, "mlx_whisper", modulo)
    monkeypatch.setattr(app, "_MLX_DISPONIVEL", True)
    monkeypatch.setattr(app, "_models", {})
    return chamadas


def test_mlx_turbo_e_um_modelo_valido():
    assert "mlx-turbo" in app._VALID_MODELS
    assert app._MLX_MODELS["mlx-turbo"] == "mlx-community/whisper-large-v3-turbo"


def test_validacao_aceita_mlx_quando_disponivel(monkeypatch):
    monkeypatch.setattr(app, "_MLX_DISPONIVEL", True)
    app._validate_transcribe_params("mlx-turbo", "transcribe")  # não levanta


def test_validacao_recusa_mlx_sem_chip_apple(monkeypatch):
    monkeypatch.setattr(app, "_MLX_DISPONIVEL", False)
    with pytest.raises(app.HTTPException) as e:
        app._validate_transcribe_params("mlx-turbo", "transcribe")
    assert e.value.status_code == 400
    assert "MLX" in e.value.detail


def test_load_model_mlx_nao_chama_whisper_load_model(mlx_falso, monkeypatch):
    def proibido(*a, **k):
        raise AssertionError("whisper.load_model não deve ser chamado para MLX")
    monkeypatch.setattr(app.whisper, "load_model", proibido, raising=False)
    m = app._load_model("mlx-turbo")
    assert isinstance(m, app._ModeloMLX)
    assert app._load_model("mlx-turbo") is m  # reaproveita do cache


def test_load_model_mlx_indisponivel(monkeypatch):
    monkeypatch.setattr(app, "_MLX_DISPONIVEL", False)
    monkeypatch.setattr(app, "_models", {})
    with pytest.raises(ValueError, match="MLX"):
        app._load_model("mlx-turbo")


def test_transcribe_one_com_mlx(mlx_falso, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "_barra_demuxer_perigoso", lambda p: None)
    audio = tmp_path / "aula.m4a"
    audio.write_bytes(b"\x00")
    r = app._transcribe_one(str(audio), app._load_model("mlx-turbo"), "pt", "transcribe")
    assert mlx_falso == [dict(path=str(audio), repo="mlx-community/whisper-large-v3-turbo",
                              language="pt", task="transcribe", verbose=False)]
    assert r["text"] == "Olá turma. Vamos começar."
    assert r["segments"] == 2 and r["words"] == 4 and r["duration_secs"] == 3.0
    assert "00:00:01,500 --> 00:00:03,000" in r["srt"]


def test_idioma_auto_vira_none_no_mlx(mlx_falso, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "_barra_demuxer_perigoso", lambda p: None)
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"\x00")
    app._transcribe_one(str(audio), app._load_model("mlx-turbo"), "auto", "transcribe")
    assert mlx_falso[-1]["language"] is None  # deixa o modelo detectar


def test_opcao_mlx_aparece_nas_telas():
    for f in ("templates/pages/enviar.html", "templates/layout.html", "templates/pages/redes-sociais.html",
              "templates/pages/assinaturas.html", "static/carousel-criar.js", "static/js/pages/biblioteca.js"):
        with open(os.path.join(_ROOT, f), encoding="utf-8") as fh:
            assert "mlx-turbo" in fh.read(), f
