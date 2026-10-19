"""Banco SQLite das contas (stdlib sqlite3, sem dependência nova).

Mesmo padrão de videos/db.py: uma conexão por operação (abrir é barato e evita
compartilhar conexão entre as threads do uvicorn), escritas serializadas por um
RLock do processo, WAL para as leituras correrem em paralelo, e o esquema
evoluindo por PRAGMA user_version (MIGRATIONS[i] leva da versão i para i+1).

Duas diferenças em relação a videos/db.py, ambas por segurança:

* **Pasta 0700 e arquivo 0600.** Aqui moram hashes de senha e o segredo TOTP
  cifrado. O hash scrypt não sai barato de quebrar, mas não há motivo para
  outro usuário da máquina conseguir copiá-lo. O arquivo nasce 0600 (criado
  antes de o sqlite abrir), não é "corrigido" depois — sem janela.
* **Separação de comandos que entende trigger.** O corpo de um trigger tem `;`
  interno; o `_split` ingênuo de videos/db.py cortaria o trigger ao meio. Aqui
  os pedaços são acumulados até `sqlite3.complete_statement` dizer que o
  comando fechou — é o próprio parser do SQLite decidindo, inclusive para `;`
  dentro de comentário ou de string.

Regra de transação (vale para o pacote inteiro): nenhuma função pública abre
`write()` dentro de outra. Duas conexões com BEGIN IMMEDIATE no mesmo processo
esperariam uma pela outra até o busy_timeout. Como rede de segurança, um
`write()` aninhado NA MESMA THREAD reaproveita a conexão de fora com um
SAVEPOINT (e um `read()` dentro de um `write()` enxerga o que já foi escrito)
— em vez de travar 10 s e estourar "database is locked".
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import sys
import threading
import time

_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_BASE = os.path.join(_REPO_DIR, ".whisper_data", "contas")
DB_NAME = "contas.db"

_base_dir: str | None = None
_write_lock = threading.RLock()
_ready: set[str] = set()
_ready_lock = threading.Lock()
_local = threading.local()      # conexão do write() em andamento nesta thread


def set_base_dir(path) -> None:
    """Pasta do banco (None = padrão <repo>/.whisper_data/contas). Os testes isolam por aqui."""
    global _base_dir
    _base_dir = os.path.abspath(str(path)) if path else None


def em_teste() -> bool:
    """True dentro de um processo do pytest (ou filho dele, que herda a variável).

    `PYTEST_CURRENT_TEST` cobre a fase de cada teste e os subprocessos que ele abre;
    `_pytest` em sys.modules cobre a coleta e fixtures de sessão. O app de verdade
    (uvicorn, CLI) não importa pytest."""
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) or "_pytest" in sys.modules


class BancoRealEmTeste(RuntimeError):
    """Um teste ia gravar no banco de contas real."""


def base_dir() -> str:
    if _base_dir is None and em_teste():
        # Rede de segurança do isolamento do conftest (`_contas_isoladas`). Sem ela,
        # rodar um teste de contas com `--noconftest`, ou de um jeito em que a
        # fixture não liga o banco temporário, enche o .whisper_data/contas real de
        # contas e sessões de teste — e o servidor local usa esse banco. Para ANTES
        # de criar a pasta: nada é tocado.
        raise BancoRealEmTeste(
            "teste tentou usar o banco de contas real (.whisper_data/contas). "
            "Chame contas.db.set_base_dir(<pasta temporária>) antes — a fixture "
            "_contas_isoladas de tests/conftest.py faz isso; não rode com --noconftest.")
    d = _base_dir or _DEFAULT_BASE
    os.makedirs(d, mode=0o700, exist_ok=True)
    # O `mode` do makedirs passa pela umask e não vale para pasta que já
    # existia: o chmod garante o 0700 nos dois casos.
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def db_path() -> str:
    return os.path.join(base_dir(), DB_NAME)


def agora() -> float:
    """Relógio do pacote. Ponto único que os testes trocam (monkeypatch) para
    andar no tempo — por isso os módulos chamam `db.agora()`, nunca
    `time.time()` direto, e nunca importam a função pelo nome."""
    return time.time()


# ── Esquema ────────────────────────────────────────────────────────────────
# Datas em epoch (REAL, segundos), como em videos/db.py.
_V1 = """
CREATE TABLE usuarios (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    email                TEXT    NOT NULL COLLATE NOCASE UNIQUE,
    nome                 TEXT    NOT NULL DEFAULT '',
    senha_hash           TEXT,
    is_admin             INTEGER NOT NULL DEFAULT 0,
    ativo                INTEGER NOT NULL DEFAULT 1,
    criado_em            REAL    NOT NULL,
    criado_por           INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    atualizado_em        REAL    NOT NULL,
    ultimo_login_em      REAL,
    senha_trocada_em     REAL,
    totp_segredo         TEXT,
    totp_pendente        TEXT,
    totp_confirmado_em   REAL,
    totp_ultimo_contador INTEGER
);

CREATE TABLE sessoes (
    token_hash        TEXT    PRIMARY KEY,
    usuario_id        INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    csrf_hash         TEXT    NOT NULL,
    criado_em         REAL    NOT NULL,
    expira_em         REAL    NOT NULL,
    visto_em          REAL    NOT NULL,
    revogado_em       REAL,
    motivo_revogacao  TEXT,
    ip                TEXT,
    user_agent        TEXT
);
CREATE INDEX idx_sessoes_usuario ON sessoes(usuario_id) WHERE revogado_em IS NULL;

CREATE TABLE codigos_recuperacao (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    codigo_hash  TEXT    NOT NULL,
    criado_em    REAL    NOT NULL,
    usado_em     REAL,
    UNIQUE (usuario_id, codigo_hash)
);

CREATE TABLE desafios_2fa (
    token_hash   TEXT    PRIMARY KEY,
    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    criado_em    REAL    NOT NULL,
    expira_em    REAL    NOT NULL,
    usado_em     REAL,
    tentativas   INTEGER NOT NULL DEFAULT 0,
    ip           TEXT,
    user_agent   TEXT
);
CREATE UNIQUE INDEX idx_desafio_um_por_usuario ON desafios_2fa(usuario_id) WHERE usado_em IS NULL;

CREATE TABLE tokens_senha (
    token_hash   TEXT    PRIMARY KEY,
    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    tipo         TEXT    NOT NULL CHECK (tipo IN ('recuperacao', 'convite')),
    criado_em    REAL    NOT NULL,
    expira_em    REAL    NOT NULL,
    usado_em     REAL
);
CREATE INDEX idx_tokens_usuario ON tokens_senha(usuario_id) WHERE usado_em IS NULL;

CREATE TABLE convites (
    usuario_id     INTEGER PRIMARY KEY REFERENCES usuarios(id) ON DELETE CASCADE,
    enviado_em     REAL,
    tentativas     INTEGER NOT NULL DEFAULT 0,
    ultimo_erro    TEXT,
    enviado_por    TEXT,
    aceito_em      REAL,
    envios         TEXT    NOT NULL DEFAULT '[]',
    atualizado_em  REAL    NOT NULL
);

CREATE TABLE usuario_modulos (
    usuario_id     INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    modulo         TEXT    NOT NULL,
    concedido_em   REAL    NOT NULL,
    concedido_por  INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    PRIMARY KEY (usuario_id, modulo)
);

CREATE TABLE tentativas_login (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    email   TEXT    NOT NULL,
    em      REAL    NOT NULL,
    conta   INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX idx_tentativas_email_em ON tentativas_login(email, em);

CREATE TABLE auditoria (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    em          REAL    NOT NULL,
    tipo        TEXT    NOT NULL CHECK (tipo IN ('Acesso', 'Conta', 'Admin')),
    texto       TEXT    NOT NULL,
    ator_id     INTEGER,
    ator_nome   TEXT,
    alvo_id     INTEGER,
    ip          TEXT,
    user_agent  TEXT
);
CREATE INDEX idx_auditoria_em ON auditoria(em DESC);
CREATE TRIGGER auditoria_sem_update BEFORE UPDATE ON auditoria
    BEGIN SELECT RAISE(ABORT, 'auditoria e somente insercao'); END;
CREATE TRIGGER auditoria_sem_delete_recente BEFORE DELETE ON auditoria
    WHEN old.em > (strftime('%s','now') - 7776000)
    BEGIN SELECT RAISE(ABORT, 'auditoria com menos de 90 dias nao se apaga'); END
"""
# Notas do esquema (fora do SQL para o texto da migração ficar igual ao do plano):
#
# usuarios.email          sempre gravado normalizado (strip+lower); o COLLATE NOCASE
#                         é a segunda linha de defesa contra duplicata por caixa.
# usuarios.senha_hash     NULL = convidado que ainda não criou a senha. O login
#                         recusa com a MESMA mensagem de senha errada.
# usuarios.totp_*         `totp_segredo` só vale com `totp_confirmado_em` (GC 008:
#                         um cadastro interrompido não pode deixar a conta exigindo
#                         um código que ninguém gera). `totp_pendente` é o cadastro
#                         em andamento — trocar de aparelho não derruba o antigo
#                         até o novo ser confirmado. `totp_ultimo_contador` é a
#                         última janela aceita (anti-reuso, GC 009).
# sessoes / desafios / tokens: só sha256 (256 bits de CSPRNG). Quem lê o banco — um
#                         backup, um dump — não consegue se passar por ninguém (GC security.py).
# codigos_recuperacao     HMAC-SHA256 com subchave da chave mestra (`h1:…`): o código
#                         tem só 32 bits, e sha256 puro sairia do dump por força bruta.
# tokens_senha            recuperação E convite num mecanismo só (GC 036).
# convites.envios         JSON com os horários dos envios: o teto por hora é decidido
#                         dentro da transação, sem tabela extra.
# tentativas_login.conta  0 = tentativa que a trava já barrou. Não é mais gravada
#                         (tentativas.registrar_barrada): não contava — senão cada
#                         clique de quem está trancado empurrava a soltura (GC,
#                         texto_trancado) — e ninguém a lia. A coluna fica pelo
#                         esquema da migração 1.
# auditoria               somente inserção, garantido pelo BANCO (triggers), não pelo
#                         código: nem um bug reescreve histórico. Sem FK no ator: a
#                         linha sobrevive à remoção da conta, com o nome congelado.
#                         Apagar só depois de 90 dias (7776000 s) — a retenção.

# Migração 2 — usuarios.admin_removido_em: quando a conta deixou de ser administradora pela
# última vez. Fecha o caminho rebaixar → desligar o 2FA pela tela (só vale para não-admin, D3)
# → promover de novo, que tirava o segundo fator de outro admin em três cliques.
_V2 = """
ALTER TABLE usuarios ADD COLUMN admin_removido_em REAL;
"""

MIGRATIONS: list[str] = [_V1, _V2]
SCHEMA_VERSION = len(MIGRATIONS)


def _criar_arquivo(path: str) -> None:
    """Cria o arquivo do banco já 0600, antes de o sqlite abri-lo.

    O sqlite cria o arquivo com 0644 (menos a umask) e os -wal/-shm herdam a
    permissão do principal. Criar antes, com O_EXCL, fecha a janela em que o
    arquivo existiria legível por outros.
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    os.close(fd)


def _open(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def _split(script: str) -> list[str]:
    """Separa o script em comandos respeitando BEGIN … END de trigger.

    Corta em todo `;` e vai colando os pedaços até o SQLite dizer que o comando
    está completo. Um `;` dentro do corpo do trigger (ou de comentário/string)
    deixa o comando "incompleto", então o pedaço seguinte é colado de volta.
    """
    comandos: list[str] = []
    acumulado = ""
    for pedaco in script.split(";"):
        acumulado += pedaco + ";"
        if sqlite3.complete_statement(acumulado):
            cmd = acumulado.strip()
            # sobra de um ";" final (ou só espaço/comentário): não é comando
            if cmd.rstrip(";").strip():
                comandos.append(cmd)
            acumulado = ""
    resto = acumulado.strip().rstrip(";").strip()
    if resto:
        # Script terminando com comando sem ";" (o último trigger acima, por exemplo):
        # o ";" artificial do laço já o teria fechado, então só chega aqui texto
        # que o SQLite não reconhece como comando completo — erro do esquema.
        raise ValueError(f"comando SQL incompleto na migração: {resto[:80]!r}")
    return comandos


def _versao_mais_nova(conn: sqlite3.Connection, atual: int) -> RuntimeError:
    # Código mais velho que o banco (voltou uma versão do app): seguir
    # gravaria com um esquema que este código não conhece.
    return RuntimeError(
        f"O banco de contas ({conn.execute('PRAGMA database_list').fetchone()[2]}) "
        f"está na versão {atual}, mais nova que a deste código ({SCHEMA_VERSION}). "
        "Atualize o app em vez de voltar a versão.")


def _migrate(conn: sqlite3.Connection) -> None:
    atual = conn.execute("PRAGMA user_version").fetchone()[0]
    if atual > SCHEMA_VERSION:
        raise _versao_mais_nova(conn, atual)
    if atual >= SCHEMA_VERSION:
        return
    # FK DESLIGADO durante as migrações, e só religado no fim. Uma migração
    # que mude coluna ou constraint de `usuarios` segue o padrão de rebuild do
    # SQLite (CREATE nova / INSERT SELECT / DROP / RENAME); com FK ligado, o
    # DROP TABLE faz um DELETE implícito que dispara todos os ON DELETE CASCADE
    # — sessões, módulos, tokens, convites e códigos sumiam sem erro nenhum. O
    # PRAGMA não tem efeito dentro de transação, por isso vem ANTES do BEGIN.
    # A integridade continua conferida: `foreign_key_check` antes do COMMIT.
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        _migrar_passos(conn, atual)
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _migrar_passos(conn: sqlite3.Connection, atual: int) -> None:
    while atual < SCHEMA_VERSION:
        conn.execute("BEGIN IMMEDIATE")
        try:
            # A versão é RELIDA depois de pegar a trava de escrita: outro
            # PROCESSO (o app subindo junto com um `contas.cli criar-admin`) pode
            # ter migrado entre a leitura de fora e o BEGIN IMMEDIATE. Sem a
            # releitura, este rodava o CREATE TABLE de novo e estourava "table
            # usuarios already exists".
            atual = conn.execute("PRAGMA user_version").fetchone()[0]
            if atual > SCHEMA_VERSION:
                raise _versao_mais_nova(conn, atual)
            if atual == SCHEMA_VERSION:
                conn.execute("COMMIT")
                break
            # comando a comando: executescript() faria COMMIT implícito no meio
            for stmt in _split(MIGRATIONS[atual]):
                conn.execute(stmt)
            ruins = conn.execute("PRAGMA foreign_key_check").fetchall()
            if ruins:
                raise RuntimeError(f"migração {atual + 1} deixou referências quebradas: {ruins[:3]}")
            conn.execute(f"PRAGMA user_version = {atual + 1}")
            conn.execute("COMMIT")
            atual += 1
        except Exception:
            conn.execute("ROLLBACK")
            raise


# `UPDATE … RETURNING` (tokens, 2FA, convites) só existe a partir do SQLite
# 3.35.0 (março de 2021). Sem esta conferência, um Python ligado a um sqlite de
# sistema mais velho (Ubuntu 20.04 traz 3.31) criava o banco e o login sem 2FA
# funcionava — e o 2FA, os convites e a recuperação quebravam com "near
# RETURNING: syntax error" só na hora de usar.
SQLITE_MINIMO = (3, 35, 0)


def _conferir_sqlite() -> None:
    versao = tuple(sqlite3.sqlite_version_info)
    if versao < SQLITE_MINIMO:
        raise RuntimeError(
            f"O SQLite deste Python é {sqlite3.sqlite_version}; as contas precisam de "
            f"{'.'.join(map(str, SQLITE_MINIMO))} ou mais novo (UPDATE … RETURNING). "
            "Use um Python mais novo (3.10+ de python.org, Homebrew ou do sistema "
            "Ubuntu 22.04/Debian 12 em diante).")


def _modo_wal(conn: sqlite3.Connection) -> None:
    """`PRAGMA journal_mode = WAL`, com novas tentativas se o banco estiver ocupado.

    Na PRIMEIRA abertura de um arquivo novo por dois processos ao mesmo tempo, a
    troca de modo de um esbarra no outro e falha NA HORA com "database is
    locked" — o busy_timeout não vale para este passo. Medido: 6 processos
    abrindo juntos uma pasta nova, 20 de 120 aberturas caíam aqui.
    """
    espera = 0.02
    fim = time.monotonic() + 10
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            if time.monotonic() >= fim:
                raise
            time.sleep(espera)
            espera = min(espera * 2, 0.25)


def _proteger(path: str) -> None:
    for p in (path, path + "-wal", path + "-shm"):
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass


def _ensure(path: str) -> None:
    with _ready_lock:
        # `os.path.exists`: um teste (ou alguém à mão) que apagou o arquivo no
        # mesmo caminho faria o cache dizer "pronto" para um banco vazio.
        if path in _ready and os.path.exists(path):
            return
        _conferir_sqlite()
        with _write_lock:
            _criar_arquivo(path)
            conn = _open(path)
            try:
                _modo_wal(conn)
                _migrate(conn)
            finally:
                conn.close()
        _proteger(path)
        _ready.add(path)


@contextlib.contextmanager
def read():
    """Conexão para leitura (row_factory = sqlite3.Row).

    Dentro de um write() da mesma thread, devolve a conexão dele — para
    enxergar o que a transação já escreveu e não abrir um segundo leitor.
    """
    corrente = getattr(_local, "conn", None)
    if corrente is not None:
        yield corrente
        return
    path = db_path()
    _ensure(path)
    conn = _open(path)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def write():
    """Conexão numa transação de escrita (BEGIN IMMEDIATE … COMMIT/ROLLBACK).

    Aninhado na mesma thread vira SAVEPOINT na conexão de fora (ver docstring
    do módulo): o de dentro desfaz só o que fez se levantar, e nada é gravado
    de verdade antes do COMMIT do de fora.
    """
    corrente = getattr(_local, "conn", None)
    if corrente is not None:
        _local.nivel += 1
        nome = f"sp_contas_{_local.nivel}"
        corrente.execute(f"SAVEPOINT {nome}")
        try:
            yield corrente
        except BaseException:
            corrente.execute(f"ROLLBACK TO {nome}")
            corrente.execute(f"RELEASE {nome}")
            raise
        else:
            corrente.execute(f"RELEASE {nome}")
        finally:
            _local.nivel -= 1
        return

    path = db_path()
    _ensure(path)
    with _write_lock:
        conn = _open(path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            _local.conn = conn
            _local.nivel = 0
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            _local.conn = None
            conn.close()


def schema_version() -> int:
    with read() as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]
