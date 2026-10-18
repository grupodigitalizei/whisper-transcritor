"""Testes de comportamento da máquina de estados do runner de transcrição
(_run_transcription em whisper-app.py).

Os testes do antigo auth.py (hash PBKDF2, sessões em sessions.json, freio global de
força bruta) saíram junto com a senha compartilhada: a autenticação mora em `contas/`
e está coberta pelos tests/test_contas_*.py (senhas, sessões, tentativas…).

Tudo roda 100% isolado em tmp_path — nenhum teste toca em .whisper_data real:
os caminhos de arquivo do módulo são redirecionados por fixture antes de cada
teste, e o `whisper` (torch) é stubado para o import ser rápido e sem efeitos.

Run:  ./venv/bin/python -m pytest tests/ -v
"""
import os
import sys
import json
import types
import importlib.util

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.join(_HERE, "..")

# Módulos do app (whisper-app.py e os pacotes que ele importa) vivem na raiz do repo.
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# ── Carrega whisper-app.py com `whisper` stubado (evita importar torch) ─────────
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_APP_PATH = os.path.join(_ROOT, "whisper-app.py")
_spec = importlib.util.spec_from_file_location("whisper_app_runner_test", _APP_PATH)
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


# ════════════════════════════════════════════════════════════════════════════
#  whisper-app.py — máquina de estados do runner + allowlist de modelo
# ════════════════════════════════════════════════════════════════════════════
_FAKE_RESULT = {
    "text": "oi mundo",
    "timestamped": "[00:00] oi mundo",
    "srt": "1\n00:00:00,000 --> 00:00:01,000\noi mundo\n",
    "json_data": {"text": "oi mundo", "segments": []},
    "duration": "0:01",
    "duration_secs": 1.0,
    "words": 2,
    "segments": 1,
    "lang": "pt",
}


@pytest.fixture
def app_iso(tmp_path, monkeypatch):
    """Runner isolado: catálogos/resultados em tmp_path, sem tocar Whisper real."""
    results = tmp_path / "results"
    uploads = tmp_path / "uploads"
    results.mkdir(); uploads.mkdir()
    monkeypatch.setattr(app, "HISTORY_FILE", str(tmp_path / "history.json"))
    monkeypatch.setattr(app, "MEDIA_FILE", str(tmp_path / "media.json"))
    monkeypatch.setattr(app, "RESULTS_DIR", str(results))
    monkeypatch.setattr(app, "UPLOAD_DIR", str(uploads))
    monkeypatch.setattr(app, "_tasks", {})
    # Concorrência determinística, sem ler settings.json real.
    monkeypatch.setattr(app, "_load_settings",
                        lambda: {"transcribe_concurrent": 2, "download_concurrent": 1})
    return app


def test_run_transcription_done_path(app_iso, monkeypatch):
    monkeypatch.setattr(app_iso, "_load_model", lambda name: object())
    monkeypatch.setattr(app_iso, "_transcribe_one", lambda *a, **k: dict(_FAKE_RESULT))
    app_iso._run_transcription("t-done", "/tmp/x.mp3", "abcd_x.mp3",
                               "turbo", "pt", "transcribe", False)
    t = app_iso._get_task("t-done")
    assert t["status"] == "done"
    assert t["words"] == 2 and t["lang"] == "pt"
    hist = json.load(open(app_iso.HISTORY_FILE))
    assert any(h.get("status") == "done" for h in hist)  # persistiu no history


def test_run_transcription_error_path(app_iso, monkeypatch):
    def _boom(name):
        raise RuntimeError("modelo explodiu")
    monkeypatch.setattr(app_iso, "_load_model", _boom)
    app_iso._run_transcription("t-err", "/tmp/x.mp3", "abcd_x.mp3",
                               "turbo", "pt", "transcribe", False)
    t = app_iso._get_task("t-err")
    assert t["status"] == "error"
    assert "explodiu" in (t.get("error") or "")


def test_run_transcription_cancel_while_queued(app_iso, monkeypatch):
    monkeypatch.setattr(app_iso, "_load_model", lambda name: object())
    called = {"n": 0}
    def _spy(*a, **k):
        called["n"] += 1
        return dict(_FAKE_RESULT)
    monkeypatch.setattr(app_iso, "_transcribe_one", _spy)
    app_iso._set_task("t-cancel", status="queued", cancel_requested=True)
    app_iso._run_transcription("t-cancel", "/tmp/x.mp3", "abcd_x.mp3",
                               "turbo", "pt", "transcribe", False)
    assert app_iso._get_task("t-cancel")["status"] == "cancelled"
    assert called["n"] == 0  # nem chegou a transcrever


def test_load_model_rejects_unknown_name(app_iso):
    # Não deve nem tocar em whisper.load_model — rejeita antes.
    with pytest.raises(ValueError):
        app_iso._load_model("../../etc/passwd")


def test_validate_transcribe_params(app_iso):
    app_iso._validate_transcribe_params("turbo", "transcribe")  # ok, não levanta
    with pytest.raises(app_iso.HTTPException):
        app_iso._validate_transcribe_params("modelo-fake", "transcribe")
    with pytest.raises(app_iso.HTTPException):
        app_iso._validate_transcribe_params("turbo", "tarefa-fake")
