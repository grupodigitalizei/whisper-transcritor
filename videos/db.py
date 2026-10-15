"""Banco SQLite dos Vídeos salvos (stdlib sqlite3, sem dependência nova).

Uma conexão por operação (abrir é barato e evita compartilhar conexão entre threads do
uvicorn e dos jobs). Escritas passam por um RLock do processo; WAL deixa as leituras
correrem em paralelo. O esquema evolui por PRAGMA user_version: cada entrada de
MIGRATIONS leva o banco da versão i para i+1, dentro de uma transação.

Tabelas (versão 1; a versão 2 acrescenta o estado "queued" em videos):
  categories        categoria global (a IA lê `description` para decidir onde o vídeo entra)
  videos            um reel salvo: dono (papel), link, plataforma, textos da IA, status do
                    usuário (pending/watched/applied), estado do processamento
                    (processing/ready/error) e caminho do .md
  video_tags        tags da IA (N por vídeo)
  video_tools       ferramentas citadas (N por vídeo)
  transcript_lines  transcrição com minutagem (start em segundos)
  video_frames      frames-chave: tempo, legenda da IA e arquivo .jpg
  ocr_lines         texto lido na tela
  video_links       links citados
  collections       coleção do usuário (por papel)
  collection_items  vídeo dentro de coleção (N:N)
  settings          chave/valor do módulo (prompt extra, idioma, pasta e padrão do .md)
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import threading

_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_BASE = os.path.join(_REPO_DIR, ".whisper_data", "videos")
DB_NAME = "videos.db"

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


def media_root() -> str:
    d = os.path.join(base_dir(), "media")
    os.makedirs(d, exist_ok=True)
    return d


# ── Esquema ────────────────────────────────────────────────────────────────
_V1 = """
CREATE TABLE categories (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT    NOT NULL COLLATE NOCASE UNIQUE,
    description  TEXT    NOT NULL DEFAULT '',
    hue          INTEGER,
    created_by   TEXT    NOT NULL DEFAULT 'admin',
    created_at   REAL    NOT NULL
);

CREATE TABLE videos (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    owner           TEXT    NOT NULL,
    url             TEXT    NOT NULL,
    url_key         TEXT    NOT NULL,
    platform        TEXT    NOT NULL CHECK (platform IN ('ig', 'tt', 'fb')),
    author          TEXT    NOT NULL DEFAULT '',
    title           TEXT    NOT NULL DEFAULT '',
    caption         TEXT    NOT NULL DEFAULT '',
    summary         TEXT    NOT NULL DEFAULT '',
    category_id     INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    status          TEXT    NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'watched', 'applied')),
    favorite        INTEGER NOT NULL DEFAULT 0,
    is_new          INTEGER NOT NULL DEFAULT 1,
    duration        REAL    NOT NULL DEFAULT 0,
    language        TEXT    NOT NULL DEFAULT '',
    state           TEXT    NOT NULL DEFAULT 'processing'
                            CHECK (state IN ('processing', 'ready', 'error')),
    error           TEXT,
    analysis_error  TEXT,
    job_id          TEXT,
    video_file      TEXT,
    md_path         TEXT,
    saved_at        REAL    NOT NULL,
    updated_at      REAL    NOT NULL,
    UNIQUE (owner, url_key)
);
CREATE INDEX idx_videos_owner_saved ON videos(owner, saved_at DESC);
CREATE INDEX idx_videos_category ON videos(category_id);

CREATE TABLE video_tags (
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    tag       TEXT    NOT NULL,
    PRIMARY KEY (video_id, tag)
);
CREATE INDEX idx_video_tags_tag ON video_tags(tag);

CREATE TABLE video_tools (
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    tool      TEXT    NOT NULL,
    PRIMARY KEY (video_id, tool)
);
CREATE INDEX idx_video_tools_tool ON video_tools(tool);

CREATE TABLE transcript_lines (
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    idx       INTEGER NOT NULL,
    start     REAL    NOT NULL DEFAULT 0,
    text      TEXT    NOT NULL,
    PRIMARY KEY (video_id, idx)
);

CREATE TABLE video_frames (
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    idx       INTEGER NOT NULL,
    t         REAL    NOT NULL DEFAULT 0,
    caption   TEXT    NOT NULL DEFAULT '',
    file      TEXT    NOT NULL,
    PRIMARY KEY (video_id, idx)
);

CREATE TABLE ocr_lines (
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    idx       INTEGER NOT NULL,
    text      TEXT    NOT NULL,
    PRIMARY KEY (video_id, idx)
);

CREATE TABLE video_links (
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    idx       INTEGER NOT NULL,
    url       TEXT    NOT NULL,
    PRIMARY KEY (video_id, idx)
);

CREATE TABLE collections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    owner       TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    created_at  REAL    NOT NULL,
    UNIQUE (owner, name)
);

CREATE TABLE collection_items (
    collection_id  INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    video_id       INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    added_at       REAL    NOT NULL,
    PRIMARY KEY (collection_id, video_id)
);
CREATE INDEX idx_collection_items_video ON collection_items(video_id);

CREATE TABLE settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
"""

# Versão 2: estado "queued" (entrada em lote — vários links esperam a vez na
# fila). O SQLite não altera CHECK de coluna, então a tabela videos é recriada
# pelo procedimento oficial (criar nova, copiar, apagar a velha, renomear), com
# as chaves estrangeiras desligadas durante a troca (ver _migrate).
_V2 = """
CREATE TABLE videos_v2 (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    owner           TEXT    NOT NULL,
    url             TEXT    NOT NULL,
    url_key         TEXT    NOT NULL,
    platform        TEXT    NOT NULL CHECK (platform IN ('ig', 'tt', 'fb')),
    author          TEXT    NOT NULL DEFAULT '',
    title           TEXT    NOT NULL DEFAULT '',
    caption         TEXT    NOT NULL DEFAULT '',
    summary         TEXT    NOT NULL DEFAULT '',
    category_id     INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    status          TEXT    NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'watched', 'applied')),
    favorite        INTEGER NOT NULL DEFAULT 0,
    is_new          INTEGER NOT NULL DEFAULT 1,
    duration        REAL    NOT NULL DEFAULT 0,
    language        TEXT    NOT NULL DEFAULT '',
    state           TEXT    NOT NULL DEFAULT 'queued'
                            CHECK (state IN ('queued', 'processing', 'ready', 'error')),
    error           TEXT,
    analysis_error  TEXT,
    job_id          TEXT,
    video_file      TEXT,
    md_path         TEXT,
    saved_at        REAL    NOT NULL,
    updated_at      REAL    NOT NULL,
    UNIQUE (owner, url_key)
);
INSERT INTO videos_v2 (id, owner, url, url_key, platform, author, title, caption, summary,
                       category_id, status, favorite, is_new, duration, language, state, error,
                       analysis_error, job_id, video_file, md_path, saved_at, updated_at)
    SELECT id, owner, url, url_key, platform, author, title, caption, summary,
           category_id, status, favorite, is_new, duration, language, state, error,
           analysis_error, job_id, video_file, md_path, saved_at, updated_at FROM videos;
DROP TABLE videos;
ALTER TABLE videos_v2 RENAME TO videos;
CREATE INDEX idx_videos_owner_saved ON videos(owner, saved_at DESC);
CREATE INDEX idx_videos_category ON videos(category_id);
CREATE INDEX idx_videos_queue ON videos(state, saved_at, id)
"""

MIGRATIONS: list[str] = [_V1, _V2]
SCHEMA_VERSION = len(MIGRATIONS)


def _open(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    atual = conn.execute("PRAGMA user_version").fetchone()[0]
    if atual > SCHEMA_VERSION:
        raise RuntimeError(f"Banco de Vídeos salvos na versão {atual}, mais nova que este app "
                           f"({SCHEMA_VERSION}). Atualize o app.")
    if atual >= SCHEMA_VERSION:
        return
    # Recriar uma tabela (passo da versão 2) com chaves estrangeiras ligadas
    # apagaria em cascata as tabelas filhas. O PRAGMA só vale fora de transação.
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for versao in range(atual, SCHEMA_VERSION):
            conn.execute("BEGIN IMMEDIATE")
            try:
                # comando a comando: executescript() faria COMMIT implícito no meio
                for stmt in _split(MIGRATIONS[versao]):
                    conn.execute(stmt)
                ruins = conn.execute("PRAGMA foreign_key_check").fetchall()
                if ruins:
                    raise RuntimeError(f"migração {versao + 1} deixou referências quebradas: {ruins[:3]}")
                conn.execute(f"PRAGMA user_version = {versao + 1}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _split(script: str) -> list[str]:
    """Separa o script em comandos (o esquema não tem ';' dentro de strings)."""
    return [s.strip() for s in script.split(";") if s.strip()]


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
    """Conexão para leitura."""
    path = db_path()
    _ensure(path)
    conn = _open(path)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def write():
    """Conexão numa transação de escrita (BEGIN IMMEDIATE ... COMMIT/ROLLBACK)."""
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


def schema_version() -> int:
    with read() as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]
