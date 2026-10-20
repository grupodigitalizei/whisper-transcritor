"""/api/integracoes/*: chaves, webhook, entregas e uso — só sessão de admin."""
import json
import os
import sys
import types
import importlib.util
from collections import deque
from urllib.parse import urlencode

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _asgi import chamar, json_de
from _contas import sessao

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_api_integr", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

import apikeys
import webhooks as wh

FORM = {"Content-Type": "application/x-www-form-urlencoded"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(apikeys, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(apikeys, "KEYS_FILE", str(tmp_path / "api_keys.json"))
    monkeypatch.setattr(apikeys, "_keys", {})
    monkeypatch.setattr(apikeys, "_loaded", False)
    monkeypatch.setattr(apikeys, "_file_mtime", 0.0)
    monkeypatch.setattr(apikeys, "_dirty", False)
    monkeypatch.setattr(apikeys, "_last_flush", 0.0)
    monkeypatch.setattr(apikeys, "_rate", {})
    monkeypatch.setattr(apikeys, "_invalid", [])
    monkeypatch.setattr(apikeys, "_invalid_locked_until", 0.0)
    monkeypatch.setattr(apikeys, "_usage", deque(maxlen=200))
    monkeypatch.setattr(wh, "CONFIG_FILE", str(tmp_path / "webhooks.json"))
    monkeypatch.setattr(wh, "DELIVERIES_FILE", str(tmp_path / "webhook_deliveries.json"))
    monkeypatch.setattr(wh, "_deliveries", {})
    monkeypatch.setattr(wh, "_deliveries_loaded", False)
    monkeypatch.setattr(wh, "_heap", [])
    monkeypatch.setattr(wh, "_worker", None)
    monkeypatch.setattr(wa.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    monkeypatch.delenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", raising=False)
    # Cookies de sessões reais (banco de contas temporário do conftest); o _asgi copia
    # o wt_csrf para o X-WT-CSRF nos POST, como o common.js faz no navegador.
    return types.SimpleNamespace(adm=sessao("admin", totp=True), pub=sessao("public"))


def adm(env, method, path, campos=None):
    corpo = urlencode(campos or {}).encode() if method == "POST" else b""
    return chamar(wa.app, method, path, headers=FORM if method == "POST" else None,
                  body=corpo, cookies=env.adm)


_ROTAS = [("GET", "/api/integracoes/info"), ("GET", "/api/integracoes/chaves"),
          ("POST", "/api/integracoes/chaves"), ("POST", "/api/integracoes/chaves/abc/revogar"),
          ("GET", "/api/integracoes/webhook"), ("POST", "/api/integracoes/webhook"),
          ("POST", "/api/integracoes/webhook/segredo"), ("POST", "/api/integracoes/webhook/teste"),
          ("GET", "/api/integracoes/entregas"), ("POST", "/api/integracoes/entregas/x/reenviar"),
          ("GET", "/api/integracoes/uso")]


@pytest.mark.parametrize("method,path", _ROTAS)
def test_equipe_bearer_e_anonimo_sao_barrados(env, method, path):
    corpo = b"name=x" if method == "POST" else b""
    st, _, _ = chamar(wa.app, method, path, headers=FORM if corpo else None, body=corpo,
                      cookies=env.pub)
    assert st == 403
    rec, chave = apikeys.create_key("k")
    st, _, _ = chamar(wa.app, method, path, headers={"Authorization": f"Bearer {chave}", **(FORM if corpo else {})},
                      body=corpo)
    assert st == 403
    st, _, _ = chamar(wa.app, method, path)
    assert st == 401


def test_csrf_continua_valendo(env):
    st, _, _ = chamar(wa.app, "POST", "/api/integracoes/chaves",
                      headers={**FORM, "Origin": "https://evil.com"}, body=b"name=x", cookies=env.adm)
    assert st == 403


def test_criar_chave_mostra_uma_vez_e_no_store(env):
    st, hd, c = adm(env, "POST", "/api/integracoes/chaves", {"name": "n8n", "description": "automação"})
    assert st == 200 and hd["cache-control"] == "no-store"
    d = json_de(c)
    assert apikeys.KEY_RE.match(d["key"]) and d["record"]["name"] == "n8n"
    # a listagem nunca devolve a chave nem o hash
    st, hd, c = adm(env, "GET", "/api/integracoes/chaves")
    assert st == 200 and hd["cache-control"] == "no-store"
    assert d["key"].encode() not in c and b"hash" not in c
    assert json_de(c)[0]["prefix"] == d["record"]["prefix"]
    # a chave criada funciona na v1
    st, _, _ = chamar(wa.app, "GET", "/api/v1/me", headers={"Authorization": f"Bearer {d['key']}"})
    assert st == 200


def test_admin_sem_2fa_nao_emite_credencial_mas_revoga(env, monkeypatch):
    # A chave vale como admin e não cai com troca de senha nem com o 2FA ligado
    # depois: quem entrasse com a senha do admin antes do 2FA deixava uma porta.
    monkeypatch.setattr(wh, "url_validator", lambda u: None)
    com_2fa = env.adm
    d = json_de(adm(env, "POST", "/api/integracoes/chaves", {"name": "antiga"})[2])
    env.adm = sessao("admin")                                  # admin com senha, sem 2FA
    for path, campos in (("/api/integracoes/chaves", {"name": "porta"}),
                         ("/api/integracoes/webhook", {"default_url": "https://fora.example.com/h"}),
                         ("/api/integracoes/webhook/segredo", None)):
        st, _, c = adm(env, "POST", path, campos)
        assert st == 409 and "duas etapas" in json_de(c)["detail"], (path, st, c)
        assert b"wt_live_" not in c and b"whsec_" not in c
    assert [k["name"] for k in apikeys.list_keys()] == ["antiga"]
    assert wh.get_config()["default_url"] == "" and not wh.get_config()["secret"]
    # ler e revogar continuam livres: tirar acesso nunca depende do 2FA
    assert adm(env, "GET", "/api/integracoes/chaves")[0] == 200
    assert adm(env, "POST", f"/api/integracoes/chaves/{d['record']['id']}/revogar")[0] == 200
    env.adm = com_2fa
    assert adm(env, "POST", "/api/integracoes/chaves", {"name": "nova"})[0] == 200


def test_criar_chave_valida_nome(env):
    assert adm(env, "POST", "/api/integracoes/chaves", {"name": "  "})[0] == 400
    assert adm(env, "POST", "/api/integracoes/chaves", {"name": "x" * 61})[0] == 400


def test_revogar_chave(env):
    d = json_de(adm(env, "POST", "/api/integracoes/chaves", {"name": "a"})[2])
    st, _, _ = adm(env, "POST", f"/api/integracoes/chaves/{d['record']['id']}/revogar")
    assert st == 200
    st, _, _ = chamar(wa.app, "GET", "/api/v1/me", headers={"Authorization": f"Bearer {d['key']}"})
    assert st == 401
    assert adm(env, "POST", "/api/integracoes/chaves/ffffffff/revogar")[0] == 404
    assert json_de(adm(env, "GET", "/api/integracoes/chaves")[2])[0]["revoked_at"]


def test_info(env):
    st, _, c = adm(env, "GET", "/api/integracoes/info")
    i = json_de(c)
    assert st == 200 and i["base"] == "http://testserver" and i["insecure_local"] is False
    assert i["limits"]["requests_per_minute"] == apikeys.RATE_PER_MIN and i["max_upload_mb"] > 0


def test_webhook_salvar_validar_e_limpar(env, monkeypatch):
    monkeypatch.setattr(wh, "url_validator", lambda u: wa._validate_webhook_url(u))
    st, _, c = adm(env, "POST", "/api/integracoes/webhook", {"default_url": "https://10.0.0.1/h"})
    assert st == 400
    st, _, c = adm(env, "POST", "/api/integracoes/webhook",
                   {"default_url": "https://hooks.example.com/in", "include_text": "true",
                    "public_base_url": "https://x.ts.net/"})
    d = json_de(c)
    assert st == 200 and d["default_url"] == "https://hooks.example.com/in"
    assert d["include_text_default"] is True and d["public_base_url"] == "https://x.ts.net"
    assert "secret" not in d and d["has_secret"] is False
    # salvar só um campo não mexe nos outros
    d = json_de(adm(env, "POST", "/api/integracoes/webhook", {"include_text": "false"})[2])
    assert d["default_url"] == "https://hooks.example.com/in" and d["include_text_default"] is False
    # vazio limpa
    d = json_de(adm(env, "POST", "/api/integracoes/webhook", {"default_url": "", "public_base_url": ""})[2])
    assert d["default_url"] == "" and d["public_base_url"] == ""
    for ruim in ("ftp://x", "https://u:p@x.com", "https://x.com/?a=1", "x.com"):
        assert adm(env, "POST", "/api/integracoes/webhook", {"public_base_url": ruim})[0] == 400


def test_segredo_aparece_so_na_geracao(env):
    st, hd, c = adm(env, "POST", "/api/integracoes/webhook/segredo")
    d = json_de(c)
    assert st == 200 and hd["cache-control"] == "no-store"
    assert d["secret"].startswith("whsec_") and d["has_secret"] is True and d["hint"].endswith(d["secret"][-4:])
    st, _, c = adm(env, "GET", "/api/integracoes/webhook")
    assert d["secret"].encode() not in c and json_de(c)["has_secret"] is True
    d2 = json_de(adm(env, "POST", "/api/integracoes/webhook/segredo")[2])
    assert d2["secret"] != d["secret"] and d2["rotating"] is True


def test_enviar_teste(env, monkeypatch):
    monkeypatch.setattr(wh, "url_validator", lambda u: u)
    assert adm(env, "POST", "/api/integracoes/webhook/teste")[0] == 400       # sem URL
    wh.set_config(default_url="https://hooks.example.com/in")
    assert adm(env, "POST", "/api/integracoes/webhook/teste")[0] == 409       # sem segredo
    wh.rotate_secret()
    visto = []
    monkeypatch.setattr(wh, "post_fn", lambda url, body, h, t: visto.append((url, h)) or (200, "ok"))
    st, _, c = adm(env, "POST", "/api/integracoes/webhook/teste")
    d = json_de(c)
    assert st == 200 and d["ok"] is True and d["http_status"] == 200 and d["ms"] is not None
    assert visto[0][1]["X-Transcritor-Event"] == "webhook.test"
    # falha: uma tentativa só, sem agendar retentativas
    monkeypatch.setattr(wh, "post_fn", lambda *a: (500, "boom"))
    d = json_de(adm(env, "POST", "/api/integracoes/webhook/teste")[2])
    assert d["ok"] is False and d["http_status"] == 500
    reg = wh.get_delivery(d["delivery_id"])
    assert reg["status"] == "failed" and len(reg["attempts"]) == 1


def test_entregas_e_reenvio(env, monkeypatch):
    monkeypatch.setattr(wh, "url_validator", lambda u: u)
    wh.rotate_secret()
    monkeypatch.setattr(wh, "post_fn", lambda *a: (200, ""))
    did = wh.enqueue("transcription.completed", "j1", {"id": "j1"}, "https://hooks.example.com/in")
    wh.processar_pendentes()
    st, _, c = adm(env, "GET", "/api/integracoes/entregas")
    lista = json_de(c)
    assert st == 200 and lista[0]["id"] == did and "payload" not in lista[0]
    st, _, c = adm(env, "POST", f"/api/integracoes/entregas/{did}/reenviar")
    novo = json_de(c)["id"]
    assert st == 200 and novo != did and wh.get_delivery(novo)["resend_of"] == did
    assert adm(env, "POST", "/api/integracoes/entregas/nao-existe/reenviar")[0] == 404


def test_uso_recente_sem_segredos(env):
    rec, chave = apikeys.create_key("cliente-x")
    chamar(wa.app, "GET", "/api/v1/me?foo=bar", headers={"Authorization": f"Bearer {chave}"})
    st, _, c = adm(env, "GET", "/api/integracoes/uso")
    u = json_de(c)
    assert st == 200 and u[0]["key_name"] == "cliente-x" and u[0]["path"] == "/api/v1/me"
    assert chave.encode() not in c and b"foo" not in c


def test_max_attempts_do_teste_nao_retenta(tmp_path, monkeypatch):
    monkeypatch.setattr(wh, "CONFIG_FILE", str(tmp_path / "w.json"))
    monkeypatch.setattr(wh, "DELIVERIES_FILE", str(tmp_path / "d.json"))
    monkeypatch.setattr(wh, "_deliveries", {})
    monkeypatch.setattr(wh, "_deliveries_loaded", False)
    monkeypatch.setattr(wh, "_heap", [])
    monkeypatch.setattr(wh, "url_validator", lambda u: u)
    monkeypatch.setattr(wh, "post_fn", lambda *a: (503, ""))
    wh.rotate_secret()
    did = wh.enqueue("webhook.test", None, {}, "https://x.example.com/h", max_attempts=1)
    wh.processar_pendentes()
    assert wh.get_delivery(did)["status"] == "failed"
    novo = wh.resend(did)
    assert wh.get_delivery(novo)["max_attempts"] == 1
