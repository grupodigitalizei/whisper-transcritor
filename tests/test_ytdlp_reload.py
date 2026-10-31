"""O botão "Atualizar agora" precisa deixar o yt-dlp novo EM USO, sem reiniciar.

Antes o pip instalava a versão nova no venv, mas o módulo já importado no
processo continuava o velho — o banner voltava dizendo "desatualizado".
"""
import importlib
import importlib.metadata
import importlib.util
import os
import sys
import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("wa_ytdlp_reload", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)


def test_recarrega_o_yt_dlp_instalado_no_venv(monkeypatch):
    velho = types.SimpleNamespace(version=types.SimpleNamespace(__version__="2000.01.01"))
    monkeypatch.setattr(wa, "yt_dlp", velho)
    monkeypatch.setitem(sys.modules, "yt_dlp", velho)

    versao = wa._reload_ytdlp()

    assert versao == importlib.metadata.version("yt-dlp")
    assert wa.yt_dlp is not velho
    assert wa._ytdlp_installed_version() == versao


def test_falha_na_recarga_mantem_o_modulo_que_estava_rodando(monkeypatch):
    rodando = wa.yt_dlp
    monkeypatch.setattr(wa, "_log_interno", lambda *a, **k: None)
    real = importlib.import_module

    def quebra(nome, *a, **k):
        if nome == "yt_dlp":
            raise ImportError("instalação pela metade")
        return real(nome, *a, **k)

    monkeypatch.setattr(importlib, "import_module", quebra)

    assert wa._reload_ytdlp() is None
    assert wa.yt_dlp is rodando
    assert sys.modules["yt_dlp"] is rodando
