"""Middleware de autenticação: bearer (API v1) x cookie (navegador)."""
import os
import sys
import types
import importlib.util
from collections import deque

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _asgi import chamar, json_de
from _contas import sessao

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_api_auth", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

import apikeys

EVIL = {"Origin": "https://evil.com"}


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
    monkeypatch.setattr(wa, "HISTORY_FILE", str(tmp_path / "history.json"))
    rec, chave = apikeys.create_key("teste")
    # Sessões reais de contas (banco temporário do conftest): adm/pub já são os cookies.
    return types.SimpleNamespace(kid=rec["id"], key=chave, adm=sessao("admin"), pub=sessao("public"))


def bearer(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_bearer_valido_em_api_interna_e_v1(env):
    s, _, _ = chamar(wa.app, "GET", "/api/history", bearer(env.key))
    assert s == 200
    s, h, b = chamar(wa.app, "GET", "/api/v1/me", bearer(env.key))
    assert s == 200
    j = json_de(b)
    assert j["key"]["id"] == env.kid and j["key"]["name"] == "teste" and j["version"] == "1"


def test_bearer_ruim_da_401_no_envelope_v1(env):
    s, h, b = chamar(wa.app, "GET", "/api/v1/me", bearer("lixo"))
    assert s == 401
    e = json_de(b)["error"]
    assert e["code"] == "unauthenticated" and e["status"] == 401 and e["request_id"]
    assert h["x-request-id"] == e["request_id"]
    assert h["www-authenticate"] == "Bearer"


def test_sem_credencial_401_envelope_v1_e_detail_nas_internas(env):
    s, _, b = chamar(wa.app, "GET", "/api/v1/me")
    assert s == 401 and json_de(b)["error"]["code"] == "unauthenticated"
    s, _, b = chamar(wa.app, "GET", "/api/history")
    assert s == 401 and "detail" in json_de(b)


def test_authorization_basic_da_401(env):
    s, _, _ = chamar(wa.app, "GET", "/api/v1/me", {"Authorization": "Basic Zm9vOmJhcg=="})
    assert s == 401


def test_chave_na_query_da_400(env):
    s, _, b = chamar(wa.app, "GET", "/api/v1/me?api_key=wt_live_x")
    assert s == 400 and json_de(b)["error"]["code"] == "invalid_request"
    s, _, _ = chamar(wa.app, "GET", "/api/history?token=wt_live_x", bearer(env.key))
    assert s == 400
    # query comum com esses nomes, mas sem "wt_", não é barrada pelo guard
    s, _, _ = chamar(wa.app, "GET", "/api/history?key=outra", cookies=env.adm)
    assert s == 200


def test_post_com_bearer_ignora_csrf(env):
    s, _, _ = chamar(wa.app, "POST", "/api/v1/me", {**bearer(env.key), **EVIL})
    assert s == 405  # passou pelo guard (rota só aceita GET)


def test_post_com_cookie_e_origin_evil_continua_403(env):
    s, _, b = chamar(wa.app, "POST", "/api/auth/logout", EVIL, cookies=env.adm)
    assert s == 403 and "CSRF" in json_de(b)["detail"]


def test_bearer_invalido_com_cookie_valido_nao_cai_no_cookie(env):
    s, _, _ = chamar(wa.app, "GET", "/api/history", bearer("lixo"), cookies=env.adm)
    assert s == 401


def test_bearer_em_rotas_de_sessao_da_403(env):
    s, _, _ = chamar(wa.app, "GET", "/api/integracoes/chaves", bearer(env.key))
    assert s == 403
    # /api/auth/password saiu com a senha compartilhada; o prefixo /api/auth/ continua
    # fechado para chave de API, e /api/conta* (Minha conta e Conta > Usuários) também.
    for metodo, rota in (("POST", "/api/auth/logout"), ("GET", "/api/conta"),
                         ("POST", "/api/conta/senha"), ("GET", "/api/contas/admin/usuarios"),
                         ("POST", "/api/contas/admin/usuarios")):
        s, _, _ = chamar(wa.app, metodo, rota, bearer(env.key))
        assert s == 403, rota


def test_post_com_cookie_sem_cabecalho_csrf_da_403(env):
    # Origin certo não basta mais: a sessão por cookie exige o X-WT-CSRF.
    s, _, b = chamar(wa.app, "POST", "/api/auth/logout", {"Origin": "http://testserver"},
                     cookies=env.adm, csrf=False)
    assert s == 403 and "CSRF" in json_de(b)["detail"]
    s, _, _ = chamar(wa.app, "POST", "/api/auth/logout", {"Origin": "http://testserver"},
                     cookies=env.adm)
    assert s == 200


def test_equipe_nao_acessa_v1_nem_integracoes(env):
    s, _, b = chamar(wa.app, "GET", "/api/v1/me", cookies=env.pub)
    assert s == 403 and json_de(b)["error"]["code"] == "forbidden"
    s, _, _ = chamar(wa.app, "GET", "/api/integracoes/chaves", cookies=env.pub)
    assert s == 403
    # admin por cookie entra
    s, _, _ = chamar(wa.app, "GET", "/api/v1/me", cookies=env.adm)
    assert s == 200


def test_rate_limit_429_com_retry_after(env, monkeypatch):
    monkeypatch.setattr(apikeys, "RATE_PER_MIN", 2)
    assert chamar(wa.app, "GET", "/api/v1/me", bearer(env.key))[0] == 200
    assert chamar(wa.app, "GET", "/api/v1/me", bearer(env.key))[0] == 200
    s, h, b = chamar(wa.app, "GET", "/api/v1/me", bearer(env.key))
    assert s == 429 and int(h["retry-after"]) >= 1
    assert json_de(b)["error"]["code"] == "rate_limited"


def test_freio_de_invalidos_429_mas_valida_passa(env):
    for _ in range(apikeys._INVALID_MAX):
        chamar(wa.app, "GET", "/api/v1/me", bearer("lixo"))
    s, h, _ = chamar(wa.app, "GET", "/api/v1/me", bearer("lixo"))
    assert s == 429 and "retry-after" in h
    assert chamar(wa.app, "GET", "/api/v1/me", bearer(env.key))[0] == 200


def test_chave_revogada_da_401(env):
    apikeys.revoke(env.kid)
    assert chamar(wa.app, "GET", "/api/v1/me", bearer(env.key))[0] == 401


def test_uso_e_registrado_sem_segredos(env):
    chamar(wa.app, "GET", "/api/v1/me?x=1", bearer(env.key))
    uso = apikeys.recent_usage()
    assert uso and uso[0]["path"] == "/api/v1/me" and uso[0]["status"] == 200
    assert env.key not in repr(uso)


def test_docs_e_openapi_internos_desligados(env):
    for p in ("/docs", "/redoc", "/openapi.json"):
        s, _, _ = chamar(wa.app, "GET", p, cookies=env.adm)
        assert s == 404, p


def test_404_de_v1_vem_no_envelope(env):
    s, _, b = chamar(wa.app, "GET", "/api/v1/nao-existe", bearer(env.key))
    assert s == 404 and json_de(b)["error"]["code"] == "not_found"


def test_404_interno_continua_com_detail(env):
    s, _, b = chamar(wa.app, "GET", "/api/nao-existe", cookies=env.adm)
    assert s == 404 and "detail" in json_de(b)


def test_validacao_422_de_v1_no_envelope(env):
    # rota interna com query inválida não afeta; usa o stub de /me com extra inválido? /me não valida,
    # então confere o handler diretamente.
    from fastapi.exceptions import RequestValidationError
    import asyncio

    class _Req:
        class url:
            path = "/api/v1/x"

    exc = RequestValidationError([{"loc": ("body", "language"), "msg": "inválido", "type": "x"}])
    r = asyncio.run(wa._validation_exception_handler(_Req, exc))
    assert r.status_code == 422
    assert b"validation_error" in r.body and b"language" in r.body
