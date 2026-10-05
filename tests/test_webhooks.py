"""webhooks.py (assinatura, rotação, fila/retentativas, log) e o validador SSRF."""
import json
import os
import socket
import sys
import time
import types
import importlib.util

import pytest

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_webhooks", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

import webhooks as wh


@pytest.fixture
def hooks(tmp_path, monkeypatch):
    monkeypatch.setattr(wh, "CONFIG_FILE", str(tmp_path / "webhooks.json"))
    monkeypatch.setattr(wh, "DELIVERIES_FILE", str(tmp_path / "webhook_deliveries.json"))
    monkeypatch.setattr(wh, "_deliveries", {})
    monkeypatch.setattr(wh, "_deliveries_loaded", False)
    monkeypatch.setattr(wh, "_heap", [])
    monkeypatch.setattr(wh, "url_validator", lambda u: u)
    relogio = {"t": 1_000_000.0}
    monkeypatch.setattr(wh, "clock", lambda: relogio["t"])
    wh._relogio = relogio
    return wh


def _post_seq(*codes, chamadas=None):
    seq = list(codes)
    chamadas = chamadas if chamadas is not None else []
    def post(url, body, headers, timeout):
        chamadas.append((url, body, headers))
        c = seq.pop(0)
        if isinstance(c, Exception):
            raise c
        return c, "resp"
    return post


# ── assinatura ─────────────────────────────────────────────────
def test_assinatura_recalculada_bate(hooks, monkeypatch):
    segredo = hooks.rotate_secret()
    ch = []
    monkeypatch.setattr(hooks, "post_fn", _post_seq(200, chamadas=ch))
    hooks.enqueue("webhook.test", None, {"x": 1}, "https://example.com/h")
    hooks.processar_pendentes()
    _, body, h = ch[0]
    t = int(hooks.clock())
    esperado = hooks.hmac.new(segredo.encode(), f"{t}.".encode() + body, "sha256").hexdigest()
    assert h["X-Transcritor-Signature"] == f"t={t},v1={esperado}"
    assert hooks.verify_signature(h["X-Transcritor-Signature"], body, [segredo])
    assert h["X-Transcritor-Event"] == "webhook.test"
    assert h["User-Agent"] == "WhisperTranscritor-Webhook/1"
    assert h["X-Transcritor-Event-Id"].startswith("evt_")
    assert json.loads(body)["id"] == h["X-Transcritor-Event-Id"]


def test_rotacao_assina_com_os_dois_segredos_por_24h(hooks, monkeypatch):
    antigo = hooks.rotate_secret()
    novo = hooks.rotate_secret()
    assert antigo != novo
    ch = []
    monkeypatch.setattr(hooks, "post_fn", _post_seq(200, 200, chamadas=ch))
    hooks.enqueue("webhook.test", None, {}, "https://example.com/h")
    hooks.processar_pendentes()
    h = ch[0][2]["X-Transcritor-Signature"]
    assert h.count("v1=") == 2
    assert hooks.verify_signature(h, ch[0][1], [antigo])
    assert hooks.verify_signature(h, ch[0][1], [novo])
    # passadas 24 h, só o segredo novo assina
    hooks._relogio["t"] += 24 * 3600 + 1
    hooks.enqueue("webhook.test", None, {}, "https://example.com/h")
    hooks.processar_pendentes()
    h2 = ch[1][2]["X-Transcritor-Signature"]
    assert h2.count("v1=") == 1
    assert hooks.verify_signature(h2, ch[1][1], [novo])
    assert not hooks.verify_signature(h2, ch[1][1], [antigo])


def test_verify_rejeita_replay_e_adulteracao(hooks):
    seg = "whsec_x"
    corpo = b'{"a":1}'
    t = int(hooks.clock())
    hdr = f"t={t},v1={hooks.sign(seg, t, corpo)}"
    assert hooks.verify_signature(hdr, corpo, [seg])
    assert not hooks.verify_signature(hdr, corpo + b" ", [seg])
    assert not hooks.verify_signature(hdr, corpo, [seg], now=t + 301)
    assert not hooks.verify_signature("", corpo, [seg])


def test_config_publica_nao_vaza_segredo(hooks):
    segredo = hooks.rotate_secret()
    pub = hooks.public_config()
    assert pub["has_secret"] and pub["secret_hint"].endswith(segredo[-4:])
    assert segredo not in json.dumps(pub)
    assert oct(os.stat(hooks.CONFIG_FILE).st_mode & 0o777) == "0o600"


def test_set_config_valida_url_com_o_validador_injetado(hooks, monkeypatch):
    def val(u):
        if "ruim" in u:
            raise ValueError("bloqueada")
        return u
    monkeypatch.setattr(hooks, "url_validator", val)
    hooks.set_config(default_url="https://ok.example.com/h", include_text_default=True)
    assert hooks.public_config()["default_url"] == "https://ok.example.com/h"
    with pytest.raises(ValueError):
        hooks.set_config(default_url="https://ruim.example.com")


# ── fila e retentativas ────────────────────────────────────────
def test_retentativa_500_500_200_vira_delivered(hooks, monkeypatch):
    hooks.rotate_secret()
    ch = []
    monkeypatch.setattr(hooks, "post_fn", _post_seq(500, 500, 200, chamadas=ch))
    did = hooks.enqueue("transcription.completed", "j1", {"id": "j1"}, "https://example.com/h")
    t0 = hooks.clock()
    assert hooks.processar_pendentes(t0) == 1
    assert hooks.get_delivery(did)["status"] == "pending"
    assert hooks.processar_pendentes(t0 + 1) == 0          # ainda não venceu (30 s)
    assert hooks.processar_pendentes(t0 + 30) == 1
    assert hooks.processar_pendentes(t0 + 30 + 120) == 1
    d = hooks.get_delivery(did)
    assert d["status"] == "delivered" and len(d["attempts"]) == 3
    assert [a["http_status"] for a in d["attempts"]] == [500, 500, 200]
    assert len(ch) == 3


def test_4xx_nao_tenta_de_novo(hooks, monkeypatch):
    hooks.rotate_secret()
    monkeypatch.setattr(hooks, "post_fn", _post_seq(400))
    did = hooks.enqueue("transcription.completed", "j", {}, "https://example.com/h")
    hooks.processar_pendentes()
    d = hooks.get_delivery(did)
    assert d["status"] == "failed" and len(d["attempts"]) == 1


@pytest.mark.parametrize("codigo", [408, 429])
def test_408_e_429_tentam_de_novo(hooks, monkeypatch, codigo):
    hooks.rotate_secret()
    monkeypatch.setattr(hooks, "post_fn", _post_seq(codigo))
    did = hooks.enqueue("transcription.completed", "j", {}, "https://example.com/h")
    hooks.processar_pendentes()
    assert hooks.get_delivery(did)["status"] == "pending"


def test_cinco_falhas_viram_failed(hooks, monkeypatch):
    hooks.rotate_secret()
    monkeypatch.setattr(hooks, "post_fn", _post_seq(503, ConnectionError("x"), 500, 502, 500))
    did = hooks.enqueue("transcription.completed", "j", {}, "https://example.com/h")
    t = hooks.clock()
    for atraso in hooks.RETRY_DELAYS:
        t += atraso
        hooks.processar_pendentes(t)
    d = hooks.get_delivery(did)
    assert d["status"] == "failed" and len(d["attempts"]) == 5
    assert d["attempts"][1]["error"].startswith("ConnectionError")
    assert d["next_at"] is None


def test_sem_segredo_nao_envia(hooks, monkeypatch):
    chamado = []
    monkeypatch.setattr(hooks, "post_fn", lambda *a: chamado.append(1) or (200, ""))
    did = hooks.enqueue("webhook.test", None, {}, "https://example.com/h")
    hooks.processar_pendentes()
    assert not chamado and hooks.get_delivery(did)["status"] == "failed"


def test_url_bloqueada_na_hora_do_envio_nao_envia(hooks, monkeypatch):
    hooks.rotate_secret()
    def val(u):
        raise ValueError("URL não permitida (endereço interno)")
    monkeypatch.setattr(hooks, "url_validator", val)
    chamado = []
    monkeypatch.setattr(hooks, "post_fn", lambda *a: chamado.append(1) or (200, ""))
    did = hooks.enqueue("webhook.test", None, {}, "https://example.com/h")
    hooks.processar_pendentes()
    d = hooks.get_delivery(did)
    assert not chamado and d["status"] == "failed" and "bloqueada" in d["attempts"][0]["error"]


def test_sem_validador_configurado_nao_envia(hooks, monkeypatch):
    hooks.rotate_secret()
    monkeypatch.setattr(hooks, "url_validator", None)
    did = hooks.enqueue("webhook.test", None, {}, "https://example.com/h")
    hooks.processar_pendentes()
    assert hooks.get_delivery(did)["status"] == "failed"


def test_reenvio_cria_entrega_nova_com_mesmo_event_id(hooks, monkeypatch):
    hooks.rotate_secret()
    ch = []
    monkeypatch.setattr(hooks, "post_fn", _post_seq(200, 200, chamadas=ch))
    a = hooks.enqueue("transcription.completed", "j", {"id": "j"}, "https://example.com/h")
    hooks.processar_pendentes()
    hooks._relogio["t"] += 10
    b = hooks.resend(a)
    assert b and b != a
    hooks.processar_pendentes()
    da, db = hooks.get_delivery(a), hooks.get_delivery(b)
    assert db["resend_of"] == a and db["event_id"] == da["event_id"]
    assert db["status"] == "delivered"
    # timestamp/assinatura novos
    assert ch[0][2]["X-Transcritor-Signature"] != ch[1][2]["X-Transcritor-Signature"]
    assert ch[0][2]["X-Transcritor-Delivery"] != ch[1][2]["X-Transcritor-Delivery"]
    assert hooks.resend("nao-existe") is None


def test_texto_so_entra_se_pedido_e_e_truncado(hooks):
    p = hooks.build_payload("transcription.completed", {"id": "j"}, text="oi", include_text=False)
    assert "text" not in p["data"]
    p = hooks.build_payload("transcription.completed", {"id": "j"}, text="oi", include_text=True)
    assert p["data"]["text"] == "oi"
    grande = "a" * (hooks.TEXT_MAX_BYTES + 10)
    p = hooks.build_payload("transcription.completed", {"id": "j"}, text=grande, include_text=True)
    assert len(p["data"]["text"]) == hooks.TEXT_MAX_BYTES and p["data"]["text_truncated"] is True


def test_log_tem_limite_de_200_e_persiste(hooks):
    for i in range(hooks.MAX_DELIVERIES + 5):
        hooks.enqueue("webhook.test", str(i), {}, "https://example.com/h")
    assert len(hooks.list_deliveries(1000)) == hooks.MAX_DELIVERIES
    em_disco = json.load(open(hooks.DELIVERIES_FILE))
    assert len(em_disco) == hooks.MAX_DELIVERIES
    assert "payload" not in hooks.list_deliveries(1)[0]


def test_resposta_do_receptor_e_truncada_e_so_em_erro(hooks, monkeypatch):
    hooks.rotate_secret()
    monkeypatch.setattr(hooks, "post_fn", lambda *a: (400, "x" * 1000))
    did = hooks.enqueue("webhook.test", None, {}, "https://example.com/h")
    hooks.processar_pendentes()
    assert len(hooks.get_delivery(did)["attempts"][0]["response"]) == hooks.RESPONSE_MAX


def test_start_recoloca_pendentes_na_fila_e_worker_envia(hooks, monkeypatch):
    hooks.rotate_secret()
    ch = []
    monkeypatch.setattr(hooks, "post_fn", _post_seq(200, chamadas=ch))
    did = hooks.enqueue("webhook.test", None, {}, "https://example.com/h")
    monkeypatch.setattr(hooks, "_heap", [])           # "reboot": fila perdida
    monkeypatch.setattr(hooks, "_deliveries", {})
    monkeypatch.setattr(hooks, "_deliveries_loaded", False)
    hooks.start()
    try:
        for _ in range(100):
            d = hooks.get_delivery(did)
            if d and d["status"] == "delivered":
                break
            time.sleep(0.05)
        assert hooks.get_delivery(did)["status"] == "delivered"
    finally:
        hooks.stop()


# ── SSRF ───────────────────────────────────────────────────────
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/h", "https://127.0.0.1/h", "https://10.0.0.1/h",
    "https://169.254.169.254/latest", "https://localhost/h",
    "https://[::1]/h", "https://servico.internal/h",
    "https://user:pass@example.com/h", "https://user@example.com/h",
    "ftp://example.com/h", "http://example.com/h", "",
    "https://example.com/" + "a" * 2100,
])
def test_webhook_url_bloqueada(url, monkeypatch):
    monkeypatch.delenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", raising=False)
    monkeypatch.setattr(wa.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    with pytest.raises(ValueError):
        wa._validate_webhook_url(url)


def test_webhook_hostname_que_resolve_para_privado_e_bloqueado(monkeypatch):
    monkeypatch.delenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", raising=False)
    monkeypatch.setattr(wa.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("192.168.1.5", 0))])
    with pytest.raises(ValueError, match="resolve para endereço interno"):
        wa._validate_webhook_url("https://evil.example.com/h")


def test_webhook_url_publica_passa(monkeypatch):
    monkeypatch.delenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", raising=False)
    monkeypatch.setattr(wa.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    assert wa._validate_webhook_url(" https://hooks.example.com/x?y=1 ") == "https://hooks.example.com/x?y=1"


def test_flag_dev_libera_http_so_para_loopback(monkeypatch):
    monkeypatch.setenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", "1")
    monkeypatch.setattr(wa.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    assert wa._validate_webhook_url("http://127.0.0.1:8765/hook") == "http://127.0.0.1:8765/hook"
    assert wa._validate_webhook_url("http://localhost:8765/hook")
    assert wa._validate_webhook_url("http://[::1]:8765/hook")
    for ruim in ("http://192.168.0.2/h", "https://192.168.0.2/h", "http://example.com/h",
                 "https://10.0.0.1/h"):
        with pytest.raises(ValueError):
            wa._validate_webhook_url(ruim)


def test_validate_media_url_continua_http_400():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        wa._validate_media_url("http://127.0.0.1/x")
    assert e.value.status_code == 400


# ═══ Registro de jobs da API e gancho no _set_task / _run_transcription ═══════
_FAKE_RESULT = {"text": "oi mundo", "timestamped": "[00:00] oi mundo", "srt": "1\n00:00:00,000 --> 00:00:01,000\noi mundo\n",
                "json_data": {"text": "oi mundo", "segments": []},
                "lang": "pt", "duration": "0:01", "duration_secs": 1.0, "words": 2, "segments": 1}


@pytest.fixture
def api(tmp_path, monkeypatch, hooks):
    results = tmp_path / "results"; uploads = tmp_path / "uploads"
    results.mkdir(); uploads.mkdir()
    monkeypatch.setattr(wa, "HISTORY_FILE", str(tmp_path / "history.json"))
    monkeypatch.setattr(wa, "MEDIA_FILE", str(tmp_path / "media.json"))
    monkeypatch.setattr(wa, "API_JOBS_FILE", str(tmp_path / "api_jobs.json"))
    monkeypatch.setattr(wa, "RESULTS_DIR", str(results))
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(uploads))
    monkeypatch.setattr(wa, "_tasks", {})
    monkeypatch.setattr(wa, "_api_jobs_state", {"jobs": {}, "idem": {}})
    monkeypatch.setattr(wa, "_api_jobs_loaded", False)
    monkeypatch.setattr(wa, "_api_task_index", {})
    monkeypatch.setattr(wa, "_load_settings", lambda: {"transcribe_concurrent": 2, "download_concurrent": 1})
    monkeypatch.setattr(wa, "_kb_gancho", lambda f: None)
    # a thread do gancho roda na hora, para o teste ser determinístico
    class _Sync:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            self._t, self._a, self._k = target, args, kwargs or {}
        def start(self):
            self._t(*self._a, **self._k)
    monkeypatch.setattr(wa.threading, "Thread", _Sync)
    hooks.rotate_secret()
    hooks.set_config(default_url="https://hooks.example.com/in")
    return wa


def _eventos(hooks):
    return [(d["event"], d["job_id"]) for d in hooks.list_deliveries(50)]


def test_job_registrado_enfileira_um_completed_e_nao_duplica(api, hooks, monkeypatch):
    monkeypatch.setattr(api, "_load_model", lambda n: object())
    monkeypatch.setattr(api, "_transcribe_one", lambda *a, **k: dict(_FAKE_RESULT))
    api._api_jobs_register("job-1", "abcd_x.mp3", "t-1", "kid1", base_url="https://x.ts.net",
                           metadata={"pedido": "42"})
    api._run_transcription("t-1", "/tmp/x.mp3", "abcd_x.mp3", "tiny", "pt", "transcribe", False)
    assert _eventos(hooks) == [("transcription.completed", "job-1")]
    # chamadas repetidas não duplicam (flag notified)
    api._api_job_terminal("t-1")
    api._api_job_finalize("job-1")
    assert len(_eventos(hooks)) == 1
    d = hooks.get_delivery(hooks.list_deliveries(1)[0]["id"])
    data = d["payload"]["data"]
    assert d["payload"]["type"] == "transcription.completed"
    assert data["id"] == "job-1" and data["status"] == "done" and data["metadata"] == {"pedido": "42"}
    assert data["links"]["txt"] == "https://x.ts.net/api/v1/transcriptions/job-1/files/txt"
    assert "text" not in data               # include_text desligado por padrão
    job = api._api_jobs_get("job-1")
    assert job["notified"] and job["finished_at"]


def test_include_text_do_job_manda_o_texto(api, hooks, monkeypatch):
    monkeypatch.setattr(api, "_load_model", lambda n: object())
    monkeypatch.setattr(api, "_transcribe_one", lambda *a, **k: dict(_FAKE_RESULT))
    api._api_jobs_register("job-t", "abcd_x.mp3", "t-t", "k", include_text=True)
    api._run_transcription("t-t", "/tmp/x.mp3", "abcd_x.mp3", "tiny", "pt", "transcribe", False)
    d = hooks.get_delivery(hooks.list_deliveries(1)[0]["id"])
    assert d["payload"]["data"]["text"].strip() == "oi mundo"


def test_erro_de_transcricao_gera_failed(api, hooks, monkeypatch):
    def boom(n):
        raise RuntimeError("modelo explodiu")
    monkeypatch.setattr(api, "_load_model", boom)
    api._api_jobs_register("job-e", "abcd_x.mp3", "t-e", "k")
    api._run_transcription("t-e", "/tmp/x.mp3", "abcd_x.mp3", "tiny", "pt", "transcribe", False)
    assert _eventos(hooks) == [("transcription.failed", "job-e")]
    d = hooks.get_delivery(hooks.list_deliveries(1)[0]["id"])
    err = d["payload"]["data"]["error"]
    assert err["code"] == "transcription_failed" and "explodiu" in err["message"]
    assert d["payload"]["data"]["status"] == "error"


def test_erro_de_download_tem_codigo_proprio(api, hooks):
    api._api_jobs_register("job-d", "abcd_x.mp4", "t-d", "k")
    api._set_task("t-d", status="error", error="yt-dlp falhou")
    d = hooks.get_delivery(hooks.list_deliveries(1)[0]["id"])
    assert d["payload"]["data"]["error"]["code"] == "download_failed"


def test_cancelamento_vira_failed_com_codigo_cancelled(api, hooks):
    api._api_jobs_register("job-c", "abcd_x.mp3", "t-c", "k")
    api._set_task("t-c", status="cancelled")
    d = hooks.get_delivery(hooks.list_deliveries(1)[0]["id"])
    assert d["event"] == "transcription.failed"
    assert d["payload"]["data"]["error"]["code"] == "cancelled"


def test_task_sem_job_nao_gera_webhook(api, hooks):
    api._set_task("solta", status="done")
    assert hooks.list_deliveries() == []


def test_webhook_url_vazia_no_job_desliga(api, hooks):
    api._api_jobs_register("job-n", "abcd_x.mp3", "t-n", "k", webhook_url="")
    api._set_task("t-n", status="done")
    assert hooks.list_deliveries() == []
    assert api._api_jobs_get("job-n")["notified"]


def test_url_propria_do_job_vence_a_padrao(api, hooks):
    api._api_jobs_register("job-u", "abcd_x.mp3", "t-u", "k", webhook_url="https://outro.example.com/x")
    api._set_task("t-u", status="done")
    assert hooks.list_deliveries(1)[0]["url"] == "https://outro.example.com/x"


def test_google_drive_nome_definitivo_atualiza_o_job(api, hooks):
    api._api_jobs_register("job-g", "abcd1234_gdrive.mp4", "t-g", "k")
    api._set_task("t-g", status="done", filename="Aula final.mp4")
    assert api._api_jobs_get("job-g")["file"] == "Aula final.mp4"
    d = hooks.get_delivery(hooks.list_deliveries(1)[0]["id"])
    assert d["payload"]["data"]["file"] == "Aula final.mp4"


def test_reconcile_no_boot(api, hooks):
    api._atomic_write_json(api.HISTORY_FILE, [
        {"id": "a.mp3", "file": "a.mp3", "status": "done", "name": "a", "mode": "tiny", "lang": "pt"},
        {"id": "b.mp3", "file": "b.mp3", "status": "processing", "name": "b"},
    ])
    api._api_jobs_register("j-ok", "a.mp3", "t-a", "k")
    api._api_jobs_register("j-rest", "b.mp3", "t-b", "k")
    api._api_jobs_register("j-del", "sumiu.mp3", "t-s", "k")
    api._reset_stale_on_boot()
    api._api_jobs_reconcile_on_boot()
    por_job = {d["job_id"]: d for d in hooks.list_deliveries(50)}
    assert por_job["j-ok"]["event"] == "transcription.completed"
    assert por_job["j-rest"]["event"] == "transcription.failed"
    ev = lambda j: hooks.get_delivery(por_job[j]["id"])["payload"]["data"]["error"]["code"]
    assert ev("j-rest") == "server_restarted"
    assert ev("j-del") == "deleted"
    # rodar de novo não duplica
    api._api_jobs_reconcile_on_boot()
    assert len(hooks.list_deliveries(50)) == 3


def test_compressao_atualiza_o_job(api):
    api._api_jobs_register("job-z", "video.mkv", "t-z", "k")
    api._compress_update_catalogs("video.mkv", "video.mp4", 123)
    assert api._api_jobs_get("job-z")["file"] == "video.mp4"
    # persistido
    assert json.load(open(api.API_JOBS_FILE))["jobs"]["job-z"]["file"] == "video.mp4"


def test_retencao_remove_jobs_antigos_notificados(api):
    api._api_jobs_register("velho", "a.mp3", "t1", "k")
    api._api_jobs_register("novo", "b.mp3", "t2", "k")
    with api._api_jobs_lock:
        j = api._api_jobs_state["jobs"]["velho"]
        j["notified"] = 1.0
        j["finished_at"] = time.time() - 91 * 24 * 3600
        api._api_jobs_save_locked()
    assert api._api_jobs_get("velho") is None and api._api_jobs_get("novo")


def test_registro_sobrevive_a_recarga(api):
    api._api_jobs_register("p", "a.mp3", "tp", "k", metadata={"a": 1})
    api._api_jobs_loaded = False
    api._api_jobs_state = {"jobs": {}, "idem": {}}
    assert api._api_jobs_get("p")["metadata"] == {"a": 1}
    assert api._api_task_index.get("tp") == "p"


def test_v1_item_de_task_viva_e_do_history(api):
    api._atomic_write_json(api.HISTORY_FILE, [
        {"id": "a.mp3", "file": "a.mp3", "status": "done", "name": "Aula", "mode": "tiny",
         "lang": "pt", "words": 9, "folder": "Aulas", "queued_at": 1700000000, "duration": "1:00"}])
    it = api._v1_item("a.mp3", {"metadata": {"k": 1}}, None, base="https://h", item_id="abc")
    assert it["id"] == "abc" and it["status"] == "done" and it["folder"] == "Aulas"
    assert it["created_at"] == "2023-11-14T22:13:20Z" and it["metadata"] == {"k": 1}
    assert it["links"]["self"] == "https://h/api/v1/transcriptions/abc"
    viva = api._v1_item("a.mp3", None, {"status": "processing", "progress": 40, "phase": "transcribe"})
    assert viva["status"] == "processing" and viva["progress"] == 40
