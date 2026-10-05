#!/usr/bin/env python3
"""Webhooks da API pública: configuração, assinatura, fila, retentativas e log.

Peças injetáveis (para teste e para o app plugar o que é dele):
  • ``post_fn(url, body, headers, timeout) -> (status_http, trecho_da_resposta)``
  • ``clock()``           → hora atual (epoch)
  • ``url_validator(url)`` → levanta ValueError se a URL não puder receber envio
                             (o app injeta o validador anti-SSRF). Sem validador
                             configurado, NADA é enviado.

Assinatura: ``X-Transcritor-Signature: t=<unix>,v1=<hex>[,v1=<hex do segredo anterior>]``
com ``v1 = HMAC_SHA256(segredo, f"{t}.".encode() + corpo_bruto)``.
"""
from __future__ import annotations
import os, json, time, hmac, hashlib, secrets, threading, heapq, uuid, datetime
from concurrent.futures import ThreadPoolExecutor

import auth  # _atomic_write_json (0600) e _read_json

DATA_DIR        = auth.DATA_DIR
CONFIG_FILE     = os.path.join(DATA_DIR, "webhooks.json")
DELIVERIES_FILE = os.path.join(DATA_DIR, "webhook_deliveries.json")

MAX_DELIVERIES    = 200
RETRY_DELAYS      = (0, 30, 120, 600, 3600)   # atraso ANTES de cada tentativa
MAX_ATTEMPTS      = len(RETRY_DELAYS)
TIMEOUT           = (5, 10)
ROTATION_GRACE    = 24 * 3600
TEXT_MAX_BYTES    = 256 * 1024
PAYLOAD_MAX_BYTES = 1024 * 1024
RESPONSE_MAX      = 300
SIGNATURE_TOLERANCE = 300
USER_AGENT        = "WhisperTranscritor-Webhook/1"
RETRY_HTTP        = {408, 429}

_lock = threading.RLock()
_cond = threading.Condition(_lock)
_heap: list = []              # (due_ts, delivery_id)
_deliveries: dict = {}        # id -> registro (ordem de inserção)
_deliveries_loaded = False
_worker = None
_executor = None
_stop = False

url_validator = None          # callable(url) -> str | levanta ValueError
clock = time.time


# ── http real ──────────────────────────────────────────────────
def _default_post(url, body, headers, timeout):
    import requests
    r = requests.post(url, data=body, headers=headers, timeout=timeout,
                      allow_redirects=False)
    try:
        trecho = (r.text or "")[:RESPONSE_MAX]
    finally:
        r.close()
    return r.status_code, trecho

post_fn = _default_post


# ── configuração ───────────────────────────────────────────────
def _default_config() -> dict:
    return {"default_url": "", "include_text_default": False, "secret": "",
            "previous_secret": "", "previous_until": 0, "public_base_url": ""}

def get_config() -> dict:
    """Configuração completa (inclui o segredo — uso interno do servidor)."""
    with _lock:
        cfg = _default_config()
        dados = auth._read_json(CONFIG_FILE, {})
        if isinstance(dados, dict):
            cfg.update({k: v for k, v in dados.items() if k in cfg})
        return cfg

def _save_config(cfg: dict) -> None:
    auth._atomic_write_json(CONFIG_FILE, cfg)

def secret_hint(secret: str) -> str:
    return f"whsec_…{secret[-4:]}" if secret else ""

def public_config() -> dict:
    """Visão para a interface: nunca devolve o segredo, só dica e estado."""
    cfg = get_config()
    return {
        "default_url": cfg["default_url"],
        "include_text_default": bool(cfg["include_text_default"]),
        "public_base_url": cfg["public_base_url"],
        "has_secret": bool(cfg["secret"]),
        "secret_hint": secret_hint(cfg["secret"]),
        "rotating": bool(cfg["previous_secret"] and cfg["previous_until"] > clock()),
        "previous_until": cfg["previous_until"] if cfg["previous_secret"] else 0,
    }

def set_config(*, default_url=None, include_text_default=None, public_base_url=None) -> dict:
    """Atualiza os campos recebidos (None = não mexe). A URL é validada aqui."""
    with _lock:
        cfg = get_config()
        if default_url is not None:
            default_url = default_url.strip()
            if default_url and url_validator is not None:
                default_url = url_validator(default_url)
            cfg["default_url"] = default_url
        if include_text_default is not None:
            cfg["include_text_default"] = bool(include_text_default)
        if public_base_url is not None:
            cfg["public_base_url"] = public_base_url.strip().rstrip("/")
        _save_config(cfg)
    return public_config()

def rotate_secret() -> str:
    """Gera um segredo novo e devolve em texto (a única vez que aparece).
    O anterior continua valendo por 24 h (o envio leva as duas assinaturas)."""
    with _lock:
        cfg = get_config()
        novo = "whsec_" + secrets.token_urlsafe(32)
        if cfg["secret"]:
            cfg["previous_secret"] = cfg["secret"]
            cfg["previous_until"] = clock() + ROTATION_GRACE
        cfg["secret"] = novo
        _save_config(cfg)
    return novo

def has_secret() -> bool:
    return bool(get_config()["secret"])


# ── assinatura ─────────────────────────────────────────────────
def sign(secret: str, t: int, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), f"{t}.".encode() + body,
                    hashlib.sha256).hexdigest()

def signature_header(cfg: dict, t: int, body: bytes, now: float) -> str:
    partes = [f"t={t}", f"v1={sign(cfg['secret'], t, body)}"]
    if cfg.get("previous_secret") and cfg.get("previous_until", 0) > now:
        partes.append(f"v1={sign(cfg['previous_secret'], t, body)}")
    return ",".join(partes)

def verify_signature(header: str, body: bytes, secrets_list, *, now=None,
                     tolerance: int = SIGNATURE_TOLERANCE) -> bool:
    """Lado do receptor (usado nos testes e como referência da documentação)."""
    now = clock() if now is None else now
    t, sigs = None, []
    for item in (header or "").split(","):
        k, _, v = item.strip().partition("=")
        if k == "t":
            try: t = int(v)
            except ValueError: return False
        elif k == "v1":
            sigs.append(v)
    if t is None or abs(now - t) > tolerance:
        return False
    return any(hmac.compare_digest(sign(sec, t, body), s)
               for sec in secrets_list for s in sigs)


# ── log de entregas ────────────────────────────────────────────
def _load_deliveries_locked() -> None:
    global _deliveries_loaded
    if _deliveries_loaded:
        return
    dados = auth._read_json(DELIVERIES_FILE, [])
    _deliveries.clear()
    if isinstance(dados, list):
        for d in dados:
            if isinstance(d, dict) and d.get("id"):
                _deliveries[d["id"]] = d
    _deliveries_loaded = True

def _persist_deliveries_locked() -> None:
    while len(_deliveries) > MAX_DELIVERIES:
        _deliveries.pop(next(iter(_deliveries)))
    auth._atomic_write_json(DELIVERIES_FILE, list(_deliveries.values()))

def list_deliveries(limit: int = 100) -> list:
    """Mais recentes primeiro; sem o payload (pesado)."""
    with _lock:
        _load_deliveries_locked()
        itens = [{k: v for k, v in d.items() if k != "payload"}
                 for d in _deliveries.values()]
    return itens[::-1][:limit]

def get_delivery(delivery_id: str):
    with _lock:
        _load_deliveries_locked()
        d = _deliveries.get(delivery_id)
        return json.loads(json.dumps(d)) if d else None


# ── enfileirar ─────────────────────────────────────────────────
def _iso(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def build_payload(event: str, data: dict, *, text=None, include_text=False,
                  event_id=None, now=None) -> dict:
    now = clock() if now is None else now
    d = dict(data or {})
    if include_text and text is not None:
        bruto = text.encode("utf-8")
        if len(bruto) > TEXT_MAX_BYTES:
            d["text"] = bruto[:TEXT_MAX_BYTES].decode("utf-8", "ignore")
            d["text_truncated"] = True
        else:
            d["text"] = text
    return {"id": event_id or f"evt_{uuid.uuid4().hex}", "type": event,
            "created_at": _iso(now), "data": d}

def enqueue(event: str, job_id, data: dict, url: str, *, text=None,
            include_text=False, event_id=None, resend_of=None, max_attempts=None) -> str:
    """Cria a entrega (status pending) e a põe na fila. Devolve o id da entrega."""
    now = clock()
    payload = build_payload(event, data, text=text, include_text=include_text,
                            event_id=event_id, now=now)
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > PAYLOAD_MAX_BYTES:
        payload["data"].pop("text", None)
        payload["data"].pop("text_truncated", None)
        payload["data"]["text_omitted"] = True
    host = ""
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc
    except Exception:
        pass
    did = f"dlv_{uuid.uuid4().hex}"
    reg = {"id": did, "event_id": payload["id"], "event": event, "job_id": job_id,
           "url_host": host, "url": url, "status": "pending", "attempts": [],
           "next_at": now, "resend_of": resend_of, "payload": payload,
           "created_at": now}
    if max_attempts:
        reg["max_attempts"] = int(max_attempts)    # ex.: o teste da tela não retenta
    with _cond:
        _load_deliveries_locked()
        _deliveries[did] = reg
        _persist_deliveries_locked()
        heapq.heappush(_heap, (now, did))
        _cond.notify_all()
    return did

def resend(delivery_id: str):
    """Reenvio manual: entrega nova com o mesmo event_id (assinatura e
    timestamp novos, porque são calculados a cada tentativa)."""
    with _lock:
        _load_deliveries_locked()
        orig = _deliveries.get(delivery_id)
        if not orig:
            return None
        payload = json.loads(json.dumps(orig["payload"]))
        novo_id = f"dlv_{uuid.uuid4().hex}"
        now = clock()
        reg = {"id": novo_id, "event_id": orig["event_id"], "event": orig["event"],
               "job_id": orig.get("job_id"), "url_host": orig.get("url_host"),
               "url": orig["url"], "status": "pending", "attempts": [],
               "next_at": now, "resend_of": delivery_id, "payload": payload,
               "created_at": now}
        if orig.get("max_attempts"):
            reg["max_attempts"] = orig["max_attempts"]
        _deliveries[novo_id] = reg
        _persist_deliveries_locked()
    with _cond:
        heapq.heappush(_heap, (now, novo_id))
        _cond.notify_all()
    return novo_id


# ── tentativa de envio ─────────────────────────────────────────
def _attempt(delivery_id: str, now: float) -> None:
    """Uma tentativa. Atualiza o registro e agenda a próxima, se couber."""
    with _lock:
        _load_deliveries_locked()
        d = _deliveries.get(delivery_id)
        if not d or d["status"] != "pending":
            return
        url = d["url"]
        body = json.dumps(d["payload"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        cfg = get_config()
        evento, event_id = d["event"], d["event_id"]

    t0 = time.time()
    http_status, erro, trecho, retryavel = None, None, None, True
    if not cfg["secret"]:
        erro, retryavel = "segredo de webhook não configurado", False
    else:
        try:
            if url_validator is None:
                raise ValueError("validador de URL não configurado")
            url_validator(url)
        except ValueError as e:
            erro = f"URL bloqueada: {e}"
            retryavel = "não resolve" in str(e)   # DNS instável: tenta de novo
        else:
            t = int(now)
            headers = {
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
                "X-Transcritor-Event": evento,
                "X-Transcritor-Event-Id": event_id,
                "X-Transcritor-Delivery": delivery_id,
                "X-Transcritor-Signature": signature_header(cfg, t, body, now),
            }
            try:
                http_status, trecho = post_fn(url, body, headers, TIMEOUT)
            except Exception as e:      # rede, timeout, TLS…
                erro = f"{type(e).__name__}: {str(e)[:150]}"
            else:
                if 200 <= http_status < 300:
                    erro, retryavel = None, False
                else:
                    erro = f"HTTP {http_status}"
                    retryavel = http_status >= 500 or http_status in RETRY_HTTP
    ms = int((time.time() - t0) * 1000)

    with _cond:
        _load_deliveries_locked()
        d = _deliveries.get(delivery_id)
        if not d:
            return
        att = {"ts": now, "http_status": http_status, "error": erro, "ms": ms}
        if erro and trecho:
            att["response"] = str(trecho)[:RESPONSE_MAX]
        d["attempts"].append(att)
        n = len(d["attempts"])
        if erro is None:
            d["status"], d["next_at"] = "delivered", None
        elif retryavel and n < min(MAX_ATTEMPTS, d.get("max_attempts") or MAX_ATTEMPTS):
            d["next_at"] = now + RETRY_DELAYS[n]
            heapq.heappush(_heap, (d["next_at"], delivery_id))
            _cond.notify_all()
        else:
            d["status"], d["next_at"] = "failed", None
        _persist_deliveries_locked()


def processar_pendentes(now: float | None = None) -> int:
    """Tenta, de forma síncrona, todas as entregas pendentes já vencidas.
    Usado pelos testes (com relógio falso) e para o envio imediato do teste."""
    now = clock() if now is None else now
    with _lock:
        _load_deliveries_locked()
        ids = [i for i, d in _deliveries.items()
               if d["status"] == "pending" and (d.get("next_at") or 0) <= now]
    for i in ids:
        _attempt(i, now)
    return len(ids)

def attempt_now(delivery_id: str) -> dict | None:
    """Uma tentativa imediata e síncrona (botão 'Enviar teste')."""
    _attempt(delivery_id, clock())
    return get_delivery(delivery_id)


# ── worker ─────────────────────────────────────────────────────
def _worker_loop() -> None:
    while True:
        with _cond:
            while not _stop:
                if _heap and _heap[0][0] <= clock():
                    break
                espera = max(0.05, min(30.0, _heap[0][0] - clock())) if _heap else 30.0
                _cond.wait(timeout=espera)
            if _stop:
                return
            _, did = heapq.heappop(_heap)
            d = _deliveries.get(did)
            ainda = bool(d and d["status"] == "pending")
        if ainda and _executor is not None:
            _executor.submit(_safe_attempt, did)

def _safe_attempt(did: str) -> None:
    try:
        _attempt(did, clock())
    except Exception:
        pass

def start() -> None:
    """Sobe o worker e recoloca na fila as entregas que ficaram pendentes."""
    global _worker, _executor, _stop
    with _cond:
        if _worker is not None and _worker.is_alive():
            return
        _stop = False
        _load_deliveries_locked()
        _heap.clear()
        for did, d in _deliveries.items():
            if d["status"] == "pending":
                heapq.heappush(_heap, (d.get("next_at") or 0, did))
        _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webhook")
        _worker = threading.Thread(target=_worker_loop, name="webhook-worker", daemon=True)
        _worker.start()

def stop() -> None:
    global _worker, _stop
    with _cond:
        _stop = True
        _cond.notify_all()
    if _worker is not None:
        _worker.join(timeout=2)
    _worker = None
    if _executor is not None:
        _executor.shutdown(wait=False)
