"""Cofre de chaves (secretbox) e configuração de IA (aiconfig) — sem rede."""
import json
import os
import socket
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import carousel  # noqa: E402
from carousel import aiconfig, secretbox, store  # noqa: E402

ENVS = ("ANTHROPIC_API_KEY", "GAMMA_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "REPLICATE_API_TOKEN",
        "IDEOGRAM_API_KEY", "DEEPGRAM_API_KEY", "ASSEMBLYAI_API_KEY", "CARROSSEL_MODEL", "CARROSSEL_LLM",
        "CARROSSEL_IMAGEM_PROVIDER", "SMTP_HOST", "SMTP_FROM")
KEY = "sk-segredo-abcdef-123456"


@pytest.fixture(autouse=True)
def _ambiente(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    for v in ENVS:
        monkeypatch.delenv(v, raising=False)
    store.set_base_dir(tmp_path / "carousels")
    secretbox.set_key_path(None)
    monkeypatch.setattr(carousel, "_deps", {})
    yield
    store.set_base_dir(None)
    secretbox.set_key_path(None)


def _modo(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


# ── secretbox ──────────────────────────────────────────────────────────────
def test_secretbox_ida_e_volta_e_arquivo_0600(tmp_path):
    tok = secretbox.encrypt(KEY)
    assert KEY not in tok and secretbox.decrypt(tok) == KEY
    caminho = tmp_path / ".carousel_secret"          # pai da pasta carousels/
    assert secretbox.key_path() == str(caminho) and _modo(caminho) == 0o600
    assert secretbox.decrypt("lixo") is None and secretbox.decrypt("") is None
    assert secretbox.last4(KEY) == "3456" and secretbox.last4("curta") == ""


def test_secretbox_outra_chave_mestra_nao_decifra(tmp_path):
    tok = secretbox.encrypt(KEY)
    secretbox.set_base_dir(tmp_path / "outra")
    assert secretbox.decrypt(tok) is None


# ── defaults ───────────────────────────────────────────────────────────────
def test_defaults_do_handoff(monkeypatch):
    c = aiconfig.get()
    assert c["text"]["provider"] == "anthropic" and c["text"]["model"] == "claude-opus-5-5"
    assert c["text"]["price"] == 55 and c["image"]["provider"] == "gamma" and c["image"]["price"] == 0.20
    assert c["transcribe"] == {"provider": "internal", "model": "turbo", "price": 0.0, "key_enc": "", "url": ""}
    assert c["budget"]["monthly_limit"] == 300 and c["budget"]["alert_at_pct"] == 80
    assert c["text"]["script_prompt"].startswith("Você é um roteirista de carrosséis para Instagram em {{idioma}}.")
    assert "Responda em JSON: [{tipo, titulo, destaque, texto, imagem}]" in c["text"]["script_prompt"]
    assert c["text"]["caption_prompt"].endswith("Slides:\n{{slides}}")
    assert c["image"]["prompt"].startswith("Fotografia editorial, luz natural, sem texto na imagem.")
    monkeypatch.setenv("CARROSSEL_MODEL", "claude-sonnet-5-5")
    assert aiconfig.get()["text"]["model"] == "claude-sonnet-5-5"
    precos = {b: {p["id"]: p["default_price"] for p in ps} for b, ps in aiconfig.CATALOG.items()}
    assert precos == {"text": {"anthropic": 55, "infinitemodel": 0.0, "openai": 45, "gemini": 20},
                      "image": {"gamma": 0.20, "openai": 0.22, "replicate": 0.03, "ideogram": 0.40},
                      "transcribe": {"internal": 0, "openai": 0.035, "deepgram": 0.025, "assemblyai": 0.02}}


# ── variáveis ──────────────────────────────────────────────────────────────
def test_fill_e_unknown_vars():
    assert aiconfig.fill("Oi {{ nome }} e {{x}}", {"nome": "Ana"}) == "Oi Ana e {{x}}"
    assert aiconfig.unknown_vars("{{tom}} {{foo}} {{foo}} {{slides}}", "script") == ["foo", "slides"]
    assert aiconfig.unknown_vars(aiconfig.DEFAULT_SCRIPT_PROMPT, "script") == []
    assert aiconfig.unknown_vars(aiconfig.DEFAULT_CAPTION_PROMPT, "caption") == []
    assert aiconfig.unknown_vars(aiconfig.DEFAULT_IMAGE_PROMPT, "image") == []


# ── chaves ─────────────────────────────────────────────────────────────────
def test_semantica_do_campo_key_e_view_sem_chave():
    v = aiconfig.save({"text": {"key": KEY}}, by="admin")
    assert v["text"]["key_set"] is True and v["text"]["key_last4"] == "3456"
    assert KEY not in json.dumps(v) and KEY not in Path(aiconfig.config_path()).read_text()
    assert aiconfig.key_for("text") == KEY
    aiconfig.save({"text": {"model": "claude-haiku-5-5"}})          # key ausente: mantém
    assert aiconfig.key_for("text") == KEY
    aiconfig.save({"text": {"key": None}})                          # None: mantém
    assert aiconfig.key_for("text") == KEY
    aiconfig.save({"text": {"key": ""}})                            # "": apaga
    assert aiconfig.key_for("text") is None
    assert _modo(aiconfig.config_path()) == 0o600


def test_fallback_para_ambiente(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-do-ambiente-999")
    assert aiconfig.key_for("text") == "sk-ant-do-ambiente-999"
    assert aiconfig.public_view()["text"]["key_last4"] == "-999"
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-123456789")
    assert aiconfig.key_for("transcribe", "deepgram") == "dg-123456789"
    assert aiconfig.key_for("transcribe") is None                  # interno não tem variável
    aiconfig.save({"text": {"key": KEY}})
    assert aiconfig.key_for("text") == KEY                          # a salva tem prioridade


def test_trocar_provedor_preenche_padroes_e_descarta_chave_antiga():
    aiconfig.save({"text": {"key": KEY, "price": 99}})
    v = aiconfig.save({"text": {"provider": "openai"}})
    assert v["text"]["provider"] == "openai" and v["text"]["price"] == 45
    assert v["text"]["model"] == "gpt-6-astra" and v["text"]["key_set"] is False
    v = aiconfig.save({"text": {"provider": "gemini", "price": 12.5, "model": "gemini-3.5-flash-lite",
                                "key": "AIza-chave-gemini-1"}})
    assert v["text"]["price"] == 12.5 and v["text"]["model"] == "gemini-3.5-flash-lite"
    assert aiconfig.key_for("text") == "AIza-chave-gemini-1"


def test_transcricao_interna_trava_preco_zero():
    v = aiconfig.save({"transcribe": {"provider": "deepgram"}})
    assert v["transcribe"]["price"] == 0.025
    v = aiconfig.save({"transcribe": {"provider": "internal", "price": 5, "url": "http://whisper.local:9000"}})
    assert v["transcribe"]["price"] == 0 and v["transcribe"]["url"] == "http://whisper.local:9000"
    assert v["status"]["transcribe"] == "ok"                          # com URL, o interno funciona


@pytest.mark.parametrize("payload,trecho", [
    ({"text": {"provider": "xpto"}}, "desconhecido"),
    ({"text": {"price": -1}}, "intervalo"),
    ({"text": {"price": "abc"}}, "número"),
    ({"text": {"script_prompt": "   "}}, "vazio"),
    ({"text": {"model": "tem espaço"}}, "Modelo"),
    ({"transcribe": {"url": "ftp://x"}}, "URL"),
    ({"budget": {"alert_at_pct": 70}}, "50, 80 ou 90"),
    ({"budget": {"alert_email": "nao-e-email"}}, "E-mail"),
    ({"image": {"key": 123}}, "Chave"),
])
def test_validacao_nao_grava_nada(payload, trecho):
    with pytest.raises(aiconfig.ConfigError, match=trecho):
        aiconfig.save(payload)
    assert not os.path.exists(aiconfig.config_path())


def test_historico_sem_chaves_e_public_view_completa():
    aiconfig.save({"text": {"key": KEY, "caption_prompt": "Legenda {{titulo}}"},
                   "budget": {"monthly_limit": 100, "alert_at_pct": 90, "alert_email": "a@b.com"}}, by="admin")
    linhas = Path(aiconfig.history_path()).read_text().splitlines()
    assert len(linhas) == 1 and KEY not in linhas[0] and "key_enc" not in linhas[0]
    h = json.loads(linhas[0])
    assert h["by"] == "admin" and h["text"]["caption_prompt"] == "Legenda {{titulo}}"
    v = aiconfig.public_view()
    assert set(v) >= {"text", "image", "transcribe", "budget", "catalog", "defaults", "variables", "status",
                      "smtp_configured", "alert", "updated_at", "updated_by"}
    assert set(v["text"]) == {"provider", "model", "price", "key_set", "key_last4", "key_source", "key_sources",
                              "script_prompt", "caption_prompt"}
    assert set(v["image"]) == {"provider", "model", "price", "key_set", "key_last4", "prompt"}
    assert set(v["transcribe"]) == {"provider", "model", "price", "url", "key_set", "key_last4"}
    assert v["budget"] == {"monthly_limit": 100, "alert_at_pct": 90, "alert_email": "a@b.com"}
    assert v["defaults"]["image_prompt"] == aiconfig.DEFAULT_IMAGE_PROMPT
    assert v["status"] == {"text": "ok", "image": "missing", "transcribe": "missing"}
    assert v["smtp_configured"] is False and v["alert"] is None and v["updated_by"] == "admin"
    assert all({"id", "label", "models", "default_model", "default_price"} <= set(p)
               for ps in v["catalog"].values() for p in ps)


def test_status_interno_com_adaptador_e_fake(monkeypatch):
    carousel.configure(transcribe=lambda *a: "x")
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    st = aiconfig.public_view()["status"]
    assert st["transcribe"] == "ok" and st["image"] == "ok"


def test_mark_alert_sent_uma_vez_por_limiar():
    assert aiconfig.mark_alert_sent("2026-10", 80) is True
    assert aiconfig.mark_alert_sent("2026-10", 80) is False
    assert aiconfig.mark_alert_sent("2026-10", 100) is True
    assert aiconfig.mark_alert_sent("2026-11", 80) is True
    assert aiconfig.alerts_sent("2026-10") == [80, 100]
