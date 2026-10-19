#!/usr/bin/env python3
"""Chaves de API (bearer) para a API pública v1.

Formato: ``wt_live_<kid>_<segredo>``
  • kid     → 8 hex, identifica o registro (busca O(1));
  • segredo → ``token_urlsafe(32)`` (~256 bits).

Só o SHA-256 da chave é gravado em disco — a chave em texto puro existe apenas
no retorno de ``create_key``. Como o segredo já tem alta entropia, não precisa
de PBKDF2 (260 mil rodadas por request custariam ~150 ms cada).

Também mora aqui o controle de abuso da API: rate limit por chave, freio de
tokens inválidos e o log de uso recente (só em memória, nunca com headers,
query string ou corpo).
"""
from __future__ import annotations
import os, re, time, hmac, hashlib, secrets, threading
from collections import deque

import auth  # reaproveita _atomic_write_json (0600) e _read_json

DATA_DIR  = auth.DATA_DIR
KEYS_FILE = os.path.join(DATA_DIR, "api_keys.json")

KEY_PREFIX    = "wt_live_"
KEY_RE        = re.compile(r"^wt_live_([0-9a-f]{8})_([A-Za-z0-9_-]{40,})$")
MAX_ACTIVE    = 50
NAME_MAX      = 60
DESC_MAX      = 200


def _env_int(nome: str, padrao: int) -> int:
    try:
        v = int(os.environ.get(nome, ""))
        return v if v > 0 else padrao
    except ValueError:
        return padrao


# Limites configuráveis por variável de ambiente.
RATE_PER_MIN   = _env_int("WHISPER_API_RATE_PER_MIN", 300)
CREATE_PER_MIN = _env_int("WHISPER_API_CREATE_PER_MIN", 30)
MAX_QUEUE      = _env_int("WHISPER_API_MAX_QUEUE", 50)

_RATE_WINDOW   = 60.0
_FLUSH_EVERY   = 60.0

# Freio de tokens inválidos (padrão de auth.login_locked_for): 20 inválidos em
# 10 min bloqueiam por 5 min. Só afeta tokens INVÁLIDOS — chave válida sempre
# passa, para que um atacante não derrube clientes legítimos.
_INVALID_WINDOW = 10 * 60
_INVALID_MAX    = 20
_INVALID_LOCK   = 5 * 60

_lock = threading.Lock()
_keys: dict = {}                 # kid -> registro
_loaded = False
_file_mtime = 0.0
_dirty = False
_last_flush = 0.0
_rate: dict = {}                 # (kid, "all"|"create") -> deque[ts]
_invalid: list = []
_invalid_locked_until = 0.0
_usage: deque = deque(maxlen=200)


# ── persistência ───────────────────────────────────────────────
def _mtime() -> float:
    try:
        return os.stat(KEYS_FILE).st_mtime
    except OSError:
        return 0.0


def _merge_from_disk_locked() -> None:
    """Traz do disco chaves criadas/revogadas por outro processo (ex.: script)
    sem perder contadores de uso que só existem em memória."""
    global _file_mtime
    # mtime ANTES de ler: se outro processo (a CLI revogando) gravar entre o stat e a leitura,
    # o mtime guardado é o velho e a próxima consulta junta de novo (revisão, volta 2)
    antes = _mtime()
    disco = auth._read_json(KEYS_FILE, {})
    if not isinstance(disco, dict):
        disco = {}
    for kid, rec in disco.items():
        if not isinstance(rec, dict):
            continue
        atual = _keys.get(kid)
        if atual is None:
            _keys[kid] = rec
        elif rec.get("revoked_at") and not atual.get("revoked_at"):
            atual["revoked_at"] = rec["revoked_at"]
    _file_mtime = antes


def _ensure_loaded_locked() -> None:
    global _loaded
    if not _loaded:
        _keys.clear()
        _merge_from_disk_locked()
        _loaded = True


def _persist_locked() -> None:
    """Junta o que está no disco e grava, com trava de ARQUIVO além da do processo: a CLI
    (desativar um admin revoga as chaves dele) e o servidor gravam o mesmo arquivo, e sem a
    trava um flush do servidor entre a leitura e a gravação da CLI apagava a revogação."""
    global _dirty, _last_flush, _file_mtime
    import fcntl
    os.makedirs(os.path.dirname(KEYS_FILE) or ".", exist_ok=True)
    with open(KEYS_FILE + ".lock", "a") as trava:
        fcntl.flock(trava, fcntl.LOCK_EX)
        try:
            _merge_from_disk_locked()
            auth._atomic_write_json(KEYS_FILE, _keys)
            _file_mtime = _mtime()        # DENTRO da trava: é o mtime do que ESTE processo gravou
        finally:
            fcntl.flock(trava, fcntl.LOCK_UN)
    _dirty = False
    _last_flush = time.time()


def _hash(chave: str) -> str:
    return hashlib.sha256(chave.encode("utf-8")).hexdigest()


def _publico(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if k != "hash"}


# ── CRUD ───────────────────────────────────────────────────────
def create_key(name: str, description: str = "", created_by: int | None = None,
               created_by_label: str = "") -> tuple:
    """Cria uma chave. Devolve (registro_publico, chave_em_texto).
    A chave em texto só existe neste retorno. `created_by` é o id da conta (admin) que criou:
    quando ela deixa de ser admin (ou é desativada), as chaves dela são revogadas."""
    name = (name or "").strip()
    description = (description or "").strip()
    if not (1 <= len(name) <= NAME_MAX):
        raise ValueError(f"nome deve ter de 1 a {NAME_MAX} caracteres")
    if len(description) > DESC_MAX:
        raise ValueError(f"descrição deve ter no máximo {DESC_MAX} caracteres")
    with _lock:
        _ensure_loaded_locked()
        _merge_from_disk_locked()
        ativas = sum(1 for r in _keys.values() if not r.get("revoked_at"))
        if ativas >= MAX_ACTIVE:
            raise ValueError(f"limite de {MAX_ACTIVE} chaves ativas atingido")
        kid = secrets.token_hex(4)
        while kid in _keys:
            kid = secrets.token_hex(4)
        chave = f"{KEY_PREFIX}{kid}_{secrets.token_urlsafe(32)}"
        rec = {
            "id": kid, "name": name, "description": description,
            "prefix": f"{KEY_PREFIX}{kid}", "hash": _hash(chave),
            "created_at": time.time(), "last_used_at": None,
            "last_used_path": None, "use_count": 0, "revoked_at": None,
            "created_by": int(created_by) if created_by is not None else None,
            "created_by_label": (created_by_label or "")[:120],
        }
        _keys[kid] = rec
        _persist_locked()
        return _publico(rec), chave


def list_keys() -> list:
    with _lock:
        _ensure_loaded_locked()
        if _mtime() != _file_mtime:
            _merge_from_disk_locked()
        itens = [_publico(r) for r in _keys.values()]
    itens.sort(key=lambda r: r.get("created_at") or 0, reverse=True)
    return itens


def revoke(kid: str) -> bool:
    """Marca como revogada (mantém o registro para o histórico)."""
    with _lock:
        _ensure_loaded_locked()
        _merge_from_disk_locked()
        rec = _keys.get(kid)
        if not rec:
            return False
        if not rec.get("revoked_at"):
            rec["revoked_at"] = time.time()
            _persist_locked()
        return True


def active_count_by_creator(user_id: int) -> int:
    """Chaves ATIVAS criadas pela conta `user_id` (chaves antigas, sem criador, não contam)."""
    with _lock:
        _ensure_loaded_locked()
        _merge_from_disk_locked()
        return sum(1 for r in _keys.values()
                   if not r.get("revoked_at") and r.get("created_by") == int(user_id))


def revoke_by_creator(user_id: int) -> list:
    """Revoga todas as chaves ativas criadas pela conta. Devolve os prefixos revogados."""
    feitos = []
    with _lock:
        _ensure_loaded_locked()
        _merge_from_disk_locked()
        agora = time.time()
        for r in _keys.values():
            if not r.get("revoked_at") and r.get("created_by") == int(user_id):
                r["revoked_at"] = agora
                r["revoked_reason"] = "a conta que criou deixou de ser administradora"
                feitos.append(r.get("prefix") or r.get("id"))
        if feitos:
            _persist_locked()
    return feitos


def verify(token: str):
    """Devolve o kid se o token for uma chave válida e não revogada."""
    m = KEY_RE.match(token or "")
    if not m:
        return None
    kid = m.group(1)
    with _lock:
        _ensure_loaded_locked()
        if _mtime() != _file_mtime:
            # outro processo (ex.: script) criou/revogou chave depois do boot
            _merge_from_disk_locked()
        rec = _keys.get(kid)
        if rec is None or rec.get("revoked_at"):
            return None
        esperado = rec.get("hash", "")
    if hmac.compare_digest(esperado, _hash(token)):
        return kid
    return None


# ── uso ────────────────────────────────────────────────────────
def touch(kid: str, method: str, path: str, status: int) -> None:
    """Atualiza o uso em memória; grava em disco no máximo a cada 60 s."""
    global _dirty
    now = time.time()
    with _lock:
        _ensure_loaded_locked()
        rec = _keys.get(kid)
        if rec is not None:
            rec["last_used_at"] = now
            rec["last_used_path"] = path
            rec["use_count"] = int(rec.get("use_count") or 0) + 1
            _dirty = True
        _usage.append({"ts": now, "kid": kid, "method": method,
                       "path": path, "status": int(status)})
        if _dirty and now - _last_flush >= _FLUSH_EVERY:
            _persist_locked()


def flush() -> None:
    with _lock:
        if _dirty:
            _persist_locked()


def recent_usage(n: int = 100) -> list:
    """Últimas chamadas (mais recentes primeiro). Sem headers/query/corpo."""
    with _lock:
        itens = list(_usage)
    return itens[::-1][:max(0, n)]


# ── rate limit ─────────────────────────────────────────────────
def check_rate(kid: str, is_create: bool = False) -> tuple:
    """Janela deslizante de 60 s. Devolve (ok, retry_after_segundos)."""
    now = time.time()
    with _lock:
        baldes = [("all", RATE_PER_MIN)]
        if is_create:
            baldes.append(("create", CREATE_PER_MIN))
        for nome, limite in baldes:
            dq = _rate.setdefault((kid, nome), deque())
            while dq and now - dq[0] >= _RATE_WINDOW:
                dq.popleft()
            if len(dq) >= limite:
                return False, max(1, int(_RATE_WINDOW - (now - dq[0])) + 1)
        for nome, _ in baldes:
            _rate[(kid, nome)].append(now)
        return True, 0


# ── freio de tokens inválidos ──────────────────────────────────
def invalid_locked_for() -> int:
    with _lock:
        return max(0, int(_invalid_locked_until - time.time()) + 1) \
            if _invalid_locked_until > time.time() else 0


def record_invalid() -> None:
    global _invalid_locked_until
    with _lock:
        now = time.time()
        _invalid.append(now)
        del _invalid[:max(0, len(_invalid) - 200)]
        recentes = [t for t in _invalid if now - t <= _INVALID_WINDOW]
        if len(recentes) >= _INVALID_MAX:
            _invalid_locked_until = now + _INVALID_LOCK
            _invalid.clear()
