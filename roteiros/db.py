"""Banco SQLite dos Roteiros (stdlib sqlite3), no mesmo molde de videos/db.py.

Uma conexão por operação; escritas sob um RLock do processo; WAL para as leituras. O
esquema evolui por PRAGMA user_version (cada item de MIGRATIONS leva da versão i à i+1).

Tabelas (versão 1):
  conversas  um roteiro em andamento: dono (papel), título, formulário de origem (JSON),
             modelo e esforço da última geração, estado (idle/running/error) e erro
  mensagens  a conversa com o Claude, sem edição: cada linha é uma chamada da API
             (role user/assistant), com os blocos de conteúdo exatos (JSON) que voltam
             para a API nas próximas chamadas, o texto para a tela e os tokens usados
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import threading

_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_BASE = os.path.join(_REPO_DIR, ".whisper_data", "roteiros")
DB_NAME = "roteiros.db"

_base_dir: str | None = None
_write_lock = threading.RLock()
_ready: set[str] = set()
_ready_lock = threading.Lock()


def set_base_dir(path) -> None:
    global _base_dir
    _base_dir = os.path.abspath(str(path)) if path else None


def base_dir() -> str:
    d = _base_dir or _DEFAULT_BASE
    os.makedirs(d, exist_ok=True)
    return d


def db_path() -> str:
    return os.path.join(base_dir(), DB_NAME)


_V1 = """
CREATE TABLE conversas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    owner       TEXT    NOT NULL,
    title       TEXT    NOT NULL,
    form_json   TEXT    NOT NULL,
    model       TEXT    NOT NULL,
    effort      TEXT    NOT NULL,
    web         INTEGER NOT NULL DEFAULT 0,
    state       TEXT    NOT NULL DEFAULT 'idle',
    error       TEXT,
    job_id      TEXT,
    created_at  REAL    NOT NULL,
    updated_at  REAL    NOT NULL
);
CREATE INDEX idx_conversas_owner ON conversas(owner, updated_at DESC);
CREATE TABLE mensagens (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    conversa_id   INTEGER NOT NULL REFERENCES conversas(id) ON DELETE CASCADE,
    seq           INTEGER NOT NULL,
    role          TEXT    NOT NULL,
    content_json  TEXT    NOT NULL,
    text          TEXT    NOT NULL,
    model         TEXT,
    effort        TEXT,
    stop_reason   TEXT,
    usage_json    TEXT,
    sources_json  TEXT,
    created_at    REAL    NOT NULL,
    UNIQUE (conversa_id, seq)
);
CREATE INDEX idx_mensagens_conversa ON mensagens(conversa_id, seq)
"""

MIGRATIONS: list[str] = [_V1]
SCHEMA_VERSION = len(MIGRATIONS)


def _open(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def _split(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]


def _migrate(conn: sqlite3.Connection) -> None:
    atual = conn.execute("PRAGMA user_version").fetchone()[0]
    if atual > SCHEMA_VERSION:
        raise RuntimeError(f"Banco de Roteiros na versão {atual}, mais nova que este app "
                           f"({SCHEMA_VERSION}). Atualize o app.")
    for versao in range(atual, SCHEMA_VERSION):
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in _split(MIGRATIONS[versao]):
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {versao + 1}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def _ensure(path: str) -> None:
    with _ready_lock:
        if path in _ready:
            return
        with _write_lock:
            conn = _open(path)
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                _migrate(conn)
            finally:
                conn.close()
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        _ready.add(path)


@contextlib.contextmanager
def read():
    path = db_path()
    _ensure(path)
    conn = _open(path)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def write():
    path = db_path()
    _ensure(path)
    with _write_lock:
        conn = _open(path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()
