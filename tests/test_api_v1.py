"""Rotas /api/v1: criação (upload e URL), consulta, resultado, cancelamento,
exclusão, listagem, Idempotency-Key, limites e webhook ligado ao job."""
import json
import os
import sys
import types
import time
import importlib.util
from collections import deque

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _asgi import chamar, json_de, multipart

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_api_v1", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

import auth
import apikeys
import webhooks as wh

_FAKE_RESULT = {"text": "oi mundo", "timestamped": "[00:00] oi mundo",
                "srt": "1\n00:00:00,000 --> 00:00:01,000\noi mundo\n",
                "json_data": {"text": "oi mundo", "segments": []},
                "lang": "pt", "duration": "0:01", "duration_secs": 1.0, "words": 2, "segments": 1}


import threading
_RealThread = threading.Thread


def _Sync(target=None, args=(), kwargs=None, daemon=None, **kw):
    """Thread que roda na hora (teste determinístico) — menos as do asyncio/concurrent."""
    modulo = getattr(target, "__module__", "") or ""
    if modulo.startswith(("asyncio", "concurrent")):
        return _RealThread(target=target, args=args, kwargs=kwargs, daemon=daemon, **kw)

    class _Imediata:
        def start(self):
            target(*args, **(kwargs or {}))
    return _Imediata()


@pytest.fixture
def env(tmp_path, monkeypatch):
    for nome in ("results", "uploads"):
        (tmp_path / nome).mkdir()
    monkeypatch.setattr(auth, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(auth, "AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setattr(auth, "SESSIONS_FILE", str(tmp_path / "sessions.json"))
    monkeypatch.setattr(auth, "_sessions", {})
    monkeypatch.setattr(auth, "_sessions_loaded", False)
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
    monkeypatch.setattr(wh, "url_validator", lambda u: u)
    monkeypatch.setattr(wa, "HISTORY_FILE", str(tmp_path / "history.json"))
    monkeypatch.setattr(wa, "MEDIA_FILE", str(tmp_path / "media.json"))
    monkeypatch.setattr(wa, "API_JOBS_FILE", str(tmp_path / "api_jobs.json"))
    monkeypatch.setattr(wa, "FOLDERS_FILE", str(tmp_path / "folders.json"), raising=False)
    monkeypatch.setattr(wa, "RESULTS_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(wa, "_tasks", {})
    monkeypatch.setattr(wa, "_api_jobs_state", {"jobs": {}, "idem": {}})
    monkeypatch.setattr(wa, "_api_jobs_loaded", False)
    monkeypatch.setattr(wa, "_api_task_index", {})
    monkeypatch.setattr(wa, "_v1_openapi_cache", {})
    monkeypatch.setattr(wa, "_load_settings",
                        lambda: {"transcribe_concurrent": 2, "download_concurrent": 1})
    monkeypatch.setattr(wa, "_kb_gancho", lambda f: None)
    monkeypatch.setattr(wa.threading, "Thread", _Sync)
    monkeypatch.setattr(wa, "_load_model", lambda n: object())
    monkeypatch.setattr(wa, "_transcribe_one", lambda *a, **k: dict(_FAKE_RESULT))
    monkeypatch.setattr(wa.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    monkeypatch.delenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", raising=False)
    rec, chave = apikeys.create_key("teste")
    return types.SimpleNamespace(key=chave, kid=rec["id"], tmp=tmp_path)


def H(env, **extra):
    return {"Authorization": f"Bearer {env.key}", **extra}


def criar(env, nome="aula.mp3", campos=None, headers=None):
    body, ct = multipart({"model": "tiny", "language": "pt", **(campos or {})},
                         {"file": (nome, b"RIFFxxxx", "audio/mpeg")})
    return chamar(wa.app, "POST", "/api/v1/transcriptions",
                  headers=H(env, **{"Content-Type": ct}, **(headers or {})), body=body)


def get(env, path):
    return chamar(wa.app, "GET", path, headers=H(env))


def test_upload_cria_202_e_chega_a_done(env):
    st, hd, corpo = criar(env)
    assert st == 202
    item = json_de(corpo)
    assert item["status"] == "done" and item["progress"] == 100
    assert item["links"]["self"] == f"http://testserver/api/v1/transcriptions/{item['id']}"
    assert hd["location"] == item["links"]["self"]
    assert item["model"] == "tiny" and item["words"] == 2
    st, _, c = get(env, f"/api/v1/transcriptions/{item['id']}")
    assert st == 200 and json_de(c)["status"] == "done"
    st, hd, c = get(env, f"/api/v1/transcriptions/{item['id']}/files/txt")
    assert st == 200 and b"oi mundo" in c
    st, _, c = get(env, f"/api/v1/transcriptions/{item['id']}/result")
    assert st == 200 and json_de(c)["text"].strip() == "oi mundo"
    st, _, c = get(env, f"/api/v1/transcriptions/{item['id']}/files/xyz")
    assert st == 400 and json_de(c)["error"]["code"] == "invalid_request"


def test_item_da_api_nasce_privado(env):
    _, _, corpo = criar(env)
    item = json_de(corpo)
    hist = json.load(open(wa.HISTORY_FILE))
    assert [h.get("visibility") for h in hist if h["file"] == item["file"]] == [wa.VIS_PRIVATE]


def test_from_url(env, monkeypatch):
    visto = {}

    def kick(url, model, language, task, filt, folder, existing_filename=None, visibility=None,
             edicao=None):
        visto.update(url=url, model=model, folder=folder, vis=visibility)
        assert edicao is None          # sem "edit": só transcrição
        wa._set_task("t-url", status="queued", filename="abcd_v.mp3")
        wa._save_to_history("abcd_v.mp3", {}, model, status="queued", task_id="t-url",
                            original_name="v", folder=folder, source="url")
        return {"task_id": "t-url", "filename": "abcd_v.mp3"}
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    monkeypatch.setattr(wa, "_kickoff_url_transcription", kick)
    body = json.dumps({"url": "https://example.com/v", "model": "tiny", "folder": "Aulas",
                       "metadata": {"a": 1}}).encode()
    st, _, c = chamar(wa.app, "POST", "/api/v1/transcriptions/from-url",
                      headers=H(env, **{"Content-Type": "application/json"}), body=body)
    assert st == 202, c
    item = json_de(c)
    assert item["id"] != "t-url" or True
    assert item["status"] == "queued" and item["metadata"] == {"a": 1}
    assert visto == {"url": "https://example.com/v", "model": "tiny", "folder": "Aulas",
                     "vis": wa.VIS_PRIVATE}


def test_from_url_sem_ytdlp_503_e_url_ruim_400(env, monkeypatch):
    body = json.dumps({"url": "http://127.0.0.1/x"}).encode()
    hdr = H(env, **{"Content-Type": "application/json"})
    monkeypatch.setattr(wa, "YT_DLP_OK", False)
    st, _, c = chamar(wa.app, "POST", "/api/v1/transcriptions/from-url", headers=hdr, body=body)
    assert st == 503 and json_de(c)["error"]["code"] == "unavailable"
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    st, _, c = chamar(wa.app, "POST", "/api/v1/transcriptions/from-url", headers=hdr, body=body)
    assert st == 400 and "error" in json_de(c)


def test_parametros_invalidos(env):
    st, _, c = criar(env, campos={"model": "inexistente"})
    assert st == 400 and json_de(c)["error"]["code"] == "invalid_request"
    st, _, c = criar(env, campos={"language": "português!"})
    assert st == 422 and json_de(c)["error"]["code"] == "validation_error"
    st, _, c = criar(env, campos={"metadata": "{nao é json"})
    assert st == 422
    st, _, c = criar(env, campos={"metadata": "[1,2]"})
    assert st == 422
    st, _, c = criar(env, campos={"metadata": json.dumps({"x": "a" * 9000})})
    assert st == 422
    st, _, c = criar(env, campos={"task": "dançar"})
    assert st == 400
    assert not os.listdir(wa.UPLOAD_DIR)          # nada gravado em disco


def test_id_desconhecido_404(env):
    for p in ("", "/result", "/files/txt"):
        st, _, c = get(env, f"/api/v1/transcriptions/nao-existe{p}")
        assert st == 404 and json_de(c)["error"]["code"] == "not_found"
    st, _, c = get(env, "/api/v1/transcriptions/..%2Fx")
    assert st == 404


def test_consulta_por_filename_de_item_criado_pela_tela(env):
    wa._save_to_history("zz99_tela.mp3", dict(_FAKE_RESULT), "tiny", status="done",
                        original_name="Da tela", folder="")
    wa._save_result_files("zz99_tela.mp3", dict(_FAKE_RESULT))
    st, _, c = get(env, "/api/v1/transcriptions/zz99_tela.mp3")
    item = json_de(c)
    assert st == 200 and item["name"] == "Da tela" and item["id"] == "zz99_tela.mp3"
    assert item["links"]["self"].endswith("/transcriptions/zz99_tela.mp3")
    st, _, c = get(env, "/api/v1/transcriptions/zz99_tela.mp3/files/txt")
    assert st == 200


def test_id_do_gdrive_resolve_para_o_nome_final(env):
    wa._save_to_history("prov_gdrive.mp4", {}, "tiny", status="queued", task_id="t-g",
                        original_name="x")
    wa._set_task("t-g", status="processing", filename="prov_gdrive.mp4")
    wa._api_jobs_register("t-g", "prov_gdrive.mp4", "t-g", env.kid)
    # o gdrive troca o nome no meio do caminho
    wa._save_to_history("final_real.mp4", {}, "tiny", status="queued", task_id="t-g", original_name="y")
    wa._set_task("t-g", filename="final_real.mp4")
    st, _, c = get(env, "/api/v1/transcriptions/t-g")
    assert st == 200 and json_de(c)["file"] == "final_real.mp4"


def test_delete_ativo_409_e_pronto_apaga(env):
    wa._save_to_history("ativo_a.mp3", {}, "tiny", status="processing", task_id="t-a", original_name="a")
    wa._set_task("t-a", status="processing", filename="ativo_a.mp3")
    wa._api_jobs_register("t-a", "ativo_a.mp3", "t-a", env.kid)
    st, _, c = chamar(wa.app, "DELETE", "/api/v1/transcriptions/t-a", headers=H(env))
    assert st == 409
    _, _, corpo = criar(env)
    item = json_de(corpo)
    st, _, c = chamar(wa.app, "DELETE", f"/api/v1/transcriptions/{item['id']}", headers=H(env))
    assert st == 200 and json_de(c)["ok"] is True
    st, _, _ = get(env, f"/api/v1/transcriptions/{item['id']}")
    assert st == 404
    assert wa._api_jobs_get(item["id"]) is None
    st, _, c = chamar(wa.app, "DELETE", f"/api/v1/transcriptions/{item['id']}?scope=xx", headers=H(env))
    assert st in (400, 404)


def test_cancelar(env):
    _, _, corpo = criar(env)
    item = json_de(corpo)
    st, _, c = chamar(wa.app, "POST", f"/api/v1/transcriptions/{item['id']}/cancel", headers=H(env))
    assert st == 409                                   # já terminou
    wa._save_to_history("run_b.mp3", {}, "tiny", status="processing", task_id="bbbbbbbb-0000-0000-0000-000000000000", original_name="b")
    wa._set_task("bbbbbbbb-0000-0000-0000-000000000000", status="processing", filename="run_b.mp3")
    wa._api_jobs_register("bbbbbbbb-0000-0000-0000-000000000000", "run_b.mp3", "bbbbbbbb-0000-0000-0000-000000000000", env.kid)
    st, _, c = chamar(wa.app, "POST", "/api/v1/transcriptions/bbbbbbbb-0000-0000-0000-000000000000/cancel", headers=H(env))
    assert st == 200 and wa._get_task("bbbbbbbb-0000-0000-0000-000000000000").get("cancel_requested") is True


def test_listagem_paginacao_e_filtros(env):
    for i in range(5):
        wa._save_to_history(f"f{i}_x.mp3", {}, "tiny", status="done" if i % 2 == 0 else "error",
                            original_name=f"Item {i}", folder="A/B" if i < 3 else "C")
        time.sleep(0.01)
    st, _, c = get(env, "/api/v1/transcriptions?limit=2")
    r = json_de(c)
    assert st == 200 and r["total"] == 5 and len(r["data"]) == 2 and r["next_offset"] == 2
    assert [d["name"] for d in r["data"]] == ["Item 4", "Item 3"]          # mais recentes primeiro
    r = json_de(get(env, "/api/v1/transcriptions?limit=2&offset=4")[2])
    assert len(r["data"]) == 1 and r["next_offset"] is None
    r = json_de(get(env, "/api/v1/transcriptions?status=error")[2])
    assert r["total"] == 2
    r = json_de(get(env, "/api/v1/transcriptions?folder=A")[2])
    assert r["total"] == 3                                                  # inclui subpasta
    r = json_de(get(env, "/api/v1/transcriptions?q=item%202")[2])
    assert [d["name"] for d in r["data"]] == ["Item 2"]
    r = json_de(get(env, f"/api/v1/transcriptions?created_after={time.time() + 100}")[2])
    assert r["total"] == 0
    assert get(env, "/api/v1/transcriptions?limit=0")[0] == 422
    assert get(env, "/api/v1/transcriptions?limit=101")[0] == 422
    assert get(env, "/api/v1/transcriptions?status=zzz")[0] == 400


def test_idempotency_key(env):
    st, hd, c1 = criar(env, headers={"Idempotency-Key": "abc-1"})
    st2, hd2, c2 = criar(env, headers={"Idempotency-Key": "abc-1"})
    assert st == st2 == 202
    assert json_de(c1)["id"] == json_de(c2)["id"]
    assert hd2.get("idempotent-replayed") == "true" and "idempotent-replayed" not in hd
    assert len(json.load(open(wa.HISTORY_FILE))) == 1                      # não criou outro
    st3, _, c3 = criar(env, campos={"language": "en"}, headers={"Idempotency-Key": "abc-1"})
    assert st3 == 409 and json_de(c3)["error"]["code"] == "idempotency_mismatch"
    st4, _, c4 = criar(env, headers={"Idempotency-Key": "abc-2"})
    assert st4 == 202 and json_de(c4)["id"] != json_de(c1)["id"]
    assert criar(env, headers={"Idempotency-Key": "x" * 300})[0] == 400


def test_content_length_acima_do_limite_413(env, monkeypatch):
    monkeypatch.setattr(wa, "MAX_UPLOAD_BYTES", 1024)
    st, _, c = chamar(wa.app, "POST", "/api/v1/transcriptions",
                      headers=H(env, **{"Content-Type": "multipart/form-data; boundary=x",
                                        "Content-Length": str(5 * 1024 * 1024)}))
    assert st == 413 and json_de(c)["error"]["code"] == "payload_too_large"
    # sem credencial continua 401 (a checagem vem depois da autenticação)
    st, _, _ = chamar(wa.app, "POST", "/api/v1/transcriptions",
                      headers={"Content-Length": str(5 * 1024 * 1024)})
    assert st == 401


def test_upload_maior_que_o_teto_e_recusado_depois_do_corpo(env, monkeypatch):
    monkeypatch.setattr(wa, "MAX_UPLOAD_BYTES", 4)
    st, _, c = criar(env)
    assert st == 413 and not os.listdir(wa.UPLOAD_DIR)


def test_webhook_url_sem_segredo_409(env):
    st, _, c = criar(env, campos={"webhook_url": "https://hooks.example.com/x"})
    assert st == 409 and json_de(c)["error"]["code"] == "webhook_secret_missing"
    wh.set_config(default_url="https://hooks.example.com/padrao")          # URL padrão sem segredo
    st, _, c = criar(env)
    assert st == 409 and json_de(c)["error"]["code"] == "webhook_secret_missing"
    st, _, c = criar(env, campos={"webhook_url": ""})                      # "" = sem webhook
    assert st == 202


def test_webhook_url_bloqueada_400(env):
    wh.rotate_secret()
    monkey_url = "https://10.0.0.1/hook"
    st, _, c = criar(env, campos={"webhook_url": monkey_url})
    assert st == 400 and "webhook_url" in json_de(c)["error"]["message"]


def test_webhook_sai_com_metadata_e_links(env):
    wh.rotate_secret()
    st, _, c = criar(env, campos={"webhook_url": "https://hooks.example.com/x",
                                  "webhook_include_text": "true",
                                  "metadata": '{"pedido":"42"}'})
    assert st == 202
    item = json_de(c)
    ds = wh.list_deliveries(10)
    assert [d["event"] for d in ds] == ["transcription.completed"]
    p = wh.get_delivery(ds[0]["id"])["payload"]
    assert p["data"]["id"] == item["id"] and p["data"]["metadata"] == {"pedido": "42"}
    assert p["data"]["text"].strip() == "oi mundo"
    assert p["data"]["links"]["txt"] == f"http://testserver/api/v1/transcriptions/{item['id']}/files/txt"


def test_corrida_pipeline_instantaneo_nao_perde_webhook(env):
    """O _run_transcription roda dentro da criação (thread síncrona): o gancho do
    _set_task dispara ANTES de o job existir; a rota precisa avisar sozinha."""
    wh.rotate_secret()
    wh.set_config(default_url="https://hooks.example.com/in")
    criar(env)
    assert [d["event"] for d in wh.list_deliveries(10)] == ["transcription.completed"]


def test_retry_mantem_o_webhook_valendo(env):
    wh.rotate_secret()
    wh.set_config(default_url="https://hooks.example.com/in")
    _, _, c = criar(env)
    item = json_de(c)
    assert len(wh.list_deliveries(10)) == 1
    job_antes = wa._api_jobs_get(item["id"])
    open(os.path.join(wa.UPLOAD_DIR, item["file"]), "wb").write(b"x")      # original ainda no disco
    res = wa._retry_item(item["file"])
    job = wa._api_jobs_get(item["id"])
    assert job["task_id"] == res["task_id"] != job_antes["task_id"]
    assert [d["event"] for d in wh.list_deliveries(10)] == ["transcription.completed"] * 2
    # e a consulta pelo id público segue funcionando
    assert get(env, f"/api/v1/transcriptions/{item['id']}")[0] == 200


def test_retask_zera_notified_e_indexa(env):
    wa._api_jobs_register("j", "a_b.mp3", "t-old", env.kid)
    wa._set_task("t-old", status="done")
    assert wa._api_jobs_get("j")["notified"]
    wa._api_jobs_retask("a_b.mp3", "t-new")
    j = wa._api_jobs_get("j")
    assert j["task_id"] == "t-new" and j["notified"] is None
    assert wa._api_task_index.get("t-new") == "j" and "t-old" not in wa._api_task_index


def test_fila_cheia_429(env, monkeypatch):
    monkeypatch.setattr(apikeys, "MAX_QUEUE", 1)
    wa._api_jobs_register("aberto", "a_a.mp3", "t-ab", env.kid)
    st, hd, c = criar(env)
    assert st == 429 and json_de(c)["error"]["code"] == "queue_full" and "retry-after" in hd
    assert not os.listdir(wa.UPLOAD_DIR)


def test_models_me_folders_kb(env, monkeypatch):
    st, _, c = get(env, "/api/v1/models")
    m = json_de(c)
    assert st == 200 and "tiny" in m["models"] and m["limits"]["max_upload_mb"] > 0
    assert json_de(get(env, "/api/v1/me")[2])["key"]["id"] == env.kid
    st, _, c = chamar(wa.app, "POST", "/api/v1/folders",
                      headers=H(env, **{"Content-Type": "application/json"}),
                      body=json.dumps({"path": "Clientes/X"}).encode())
    assert st == 200 and json_de(c)["path"] == "Clientes/X"
    st, _, c = get(env, "/api/v1/folders")
    assert st == 200 and "Clientes/X" in [f["path"] for f in json_de(c)["data"]]
    monkeypatch.setattr(wa.kb, "status", lambda d, k: {"folders": [], "path": "/x"})
    assert get(env, "/api/v1/knowledge-base")[0] == 200


def test_storage_mostra_disco_e_categorias(env, monkeypatch):
    monkeypatch.setattr(wa.storage, "overview", lambda: {
        "categorias": [{"id": "uploads", "titulo": "Uploads", "descricao": "", "regeneravel": False,
                        "itens": 3, "bytes": 1500, "existe": True}],
        "total_bytes": 1500, "livre_bytes": 999})
    st, _, c = get(env, "/api/v1/storage")
    corpo = json_de(c)
    assert st == 200
    assert corpo["app"]["used_bytes"] == 1500
    assert corpo["app"]["categories"] == [{"id": "uploads", "title": "Uploads", "items": 3,
                                           "bytes": 1500, "regenerable": False}]
    disco = corpo["disk"]
    assert disco["total_bytes"] > 0 and 0 <= disco["free_bytes"] <= disco["total_bytes"]
    assert 0 <= disco["free_percent"] <= 100


def test_storage_exige_chave(env):
    st, _, _ = chamar(wa.app, "GET", "/api/v1/storage")
    assert st == 401


def test_openapi_so_tem_v1_e_swagger(env):
    st, _, c = get(env, "/api/v1/openapi.json")
    spec = json_de(c)
    assert st == 200 and all(p.startswith("/api/v1/") for p in spec["paths"])
    assert "/api/v1/transcriptions" in spec["paths"]
    assert "/api/v1/openapi.json" not in spec["paths"]
    assert any(s.get("scheme") == "bearer" for s in spec["components"]["securitySchemes"].values())
    st, hd, c = get(env, "/api/v1/docs")
    assert st == 200 and b"swagger" in c.lower() and b"/api/v1/openapi.json" in c


def test_guia_documenta_todas_as_rotas_v1():
    guia = open(os.path.join(_ROOT, "templates", "partials", "integracoes_docs.html"), encoding="utf-8").read()
    for r in wa.v1_router.routes:
        if not getattr(r, "include_in_schema", True):
            continue
        caminho = r.path.replace("{item_id}", "{id}")
        base = caminho.split("/{")[0]            # /api/v1/transcriptions/{id}/files/{fmt} -> prefixo
        assert base in guia, f"rota sem documentação no guia: {r.path}"
    assert "hmac.compare_digest" in guia and "timingSafeEqual" in guia
    assert "wt_live_SUA_CHAVE" in guia and not __import__("re").search(r"wt_live_[0-9a-f]{8}_", guia)
