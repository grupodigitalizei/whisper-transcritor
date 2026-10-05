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
