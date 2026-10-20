"""contas.db (SQLite das contas), contas.auditoria e contas.config().

O banco mora em `.whisper_data/contas/contas.db` no app de verdade; aqui o
conftest aponta para uma pasta temporária a cada teste. O primeiro teste confere
justamente isso — se o isolamento quebrar, a suíte não pode escrever no banco
real das contas.
"""
import os
import sqlite3
import stat
import sys
import time

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import contas  # noqa: E402
from contas import auditoria, db  # noqa: E402

_REAL = os.path.realpath(os.path.join(_ROOT, ".whisper_data"))

TABELAS = {"usuarios", "sessoes", "codigos_recuperacao", "desafios_2fa", "tokens_senha",
           "convites", "usuario_modulos", "tentativas_login", "auditoria"}
INDICES = {"idx_sessoes_usuario", "idx_desafio_um_por_usuario", "idx_tokens_usuario",
           "idx_tentativas_email_em", "idx_auditoria_em"}
TRIGGERS = {"auditoria_sem_update", "auditoria_sem_delete_recente"}


def _objetos(tipo):
    with db.read() as c:
        return {r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE 'sqlite_%'", (tipo,))}


def _inserir_auditoria(em, texto="linha de teste"):
    with db.write() as c:
        cur = c.execute("INSERT INTO auditoria (em, tipo, texto) VALUES (?, 'Acesso', ?)", (em, texto))
        return cur.lastrowid


# ── isolamento ─────────────────────────────────────────────────────────────
def test_banco_dos_testes_nao_e_o_real():
    # Garantia do conftest: nenhum teste toca .whisper_data/contas de verdade.
    assert not os.path.realpath(db.db_path()).startswith(_REAL), db.db_path()
    assert os.path.basename(db.db_path()) == db.DB_NAME == "contas.db"


# ── migração ───────────────────────────────────────────────────────────────
def test_migracao_cria_todas_as_tabelas_indices_e_triggers():
    assert TABELAS <= _objetos("table")
    assert INDICES <= _objetos("index")
    # o _split ingênuo (por ";") quebraria o corpo do trigger; os dois têm que existir
    assert TRIGGERS <= _objetos("trigger")


def test_versao_do_esquema():
    assert db.SCHEMA_VERSION == len(db.MIGRATIONS) == 2
    assert db.schema_version() == 2
    with db.read() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 2
        cols = {r["name"] for r in c.execute("PRAGMA table_info(usuarios)")}
    assert "admin_removido_em" in cols


def test_permissoes_arquivo_0600_e_pasta_0700():
    db.schema_version()
    modo_arq = stat.S_IMODE(os.stat(db.db_path()).st_mode)
    modo_dir = stat.S_IMODE(os.stat(db.base_dir()).st_mode)
    assert modo_arq == 0o600, oct(modo_arq)
    assert modo_dir == 0o700, oct(modo_dir)


def test_wal_e_chaves_estrangeiras_ligadas():
    with db.read() as c:
        assert c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        # row_factory = sqlite3.Row: as consultas usam nome de coluna
        linha = c.execute("SELECT 1 AS um").fetchone()
        assert linha["um"] == 1


def test_banco_mais_novo_que_o_app_da_erro_claro(tmp_path):
    # Abrir um banco de uma versão futura com o app velho estragaria dado sem
    # aviso; o certo é parar com uma mensagem que diga o que houve.
    pasta = tmp_path / "futuro"
    pasta.mkdir()
    caminho = pasta / db.DB_NAME
    con = sqlite3.connect(str(caminho))
    con.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    con.close()
    db.set_base_dir(str(pasta))
    with pytest.raises(Exception) as e:
        db.schema_version()
    msg = str(e.value)
    assert not isinstance(e.value, sqlite3.Error)
    assert "vers" in msg.lower() or str(db.SCHEMA_VERSION + 1) in msg, msg


def test_write_desfaz_tudo_se_der_erro():
    agora = time.time()
    with pytest.raises(RuntimeError):
        with db.write() as c:
            c.execute("INSERT INTO tentativas_login (email, em) VALUES ('rollback@teste.local', ?)", (agora,))
            raise RuntimeError("falha no meio")
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = 'rollback@teste.local'"
                         ).fetchone()[0] == 0


def test_agora_e_o_relogio_do_modulo():
    assert abs(db.agora() - time.time()) < 5


# ── restrições do esquema ─────────────────────────────────────────────────
def test_email_unico_sem_diferenciar_maiusculas():
    t = time.time()
    with db.write() as c:
        c.execute("INSERT INTO usuarios (email, criado_em, atualizado_em) VALUES ('ana@teste.local', ?, ?)", (t, t))
    with pytest.raises(sqlite3.IntegrityError):
        with db.write() as c:
            c.execute("INSERT INTO usuarios (email, criado_em, atualizado_em) VALUES ('ANA@Teste.Local', ?, ?)",
                      (t, t))


def test_um_desafio_pendente_por_usuario_no_indice():
    t = time.time()
    with db.write() as c:
        uid = c.execute("INSERT INTO usuarios (email, criado_em, atualizado_em) VALUES ('d@teste.local', ?, ?)",
                        (t, t)).lastrowid
        c.execute("INSERT INTO desafios_2fa (token_hash, usuario_id, criado_em, expira_em) VALUES ('a', ?, ?, ?)",
                  (uid, t, t + 300))
    with pytest.raises(sqlite3.IntegrityError):
        with db.write() as c:
            c.execute("INSERT INTO desafios_2fa (token_hash, usuario_id, criado_em, expira_em) "
                      "VALUES ('b', ?, ?, ?)", (uid, t, t + 300))
    # usado não conta no índice parcial: depois de marcar, outro pode nascer
    with db.write() as c:
        c.execute("UPDATE desafios_2fa SET usado_em = ? WHERE token_hash = 'a'", (t,))
        c.execute("INSERT INTO desafios_2fa (token_hash, usuario_id, criado_em, expira_em) VALUES ('b', ?, ?, ?)",
                  (uid, t, t + 300))


def test_tipo_do_token_e_da_auditoria_tem_check():
    t = time.time()
    with db.write() as c:
        uid = c.execute("INSERT INTO usuarios (email, criado_em, atualizado_em) VALUES ('t@teste.local', ?, ?)",
                        (t, t)).lastrowid
    with pytest.raises(sqlite3.IntegrityError):
        with db.write() as c:
            c.execute("INSERT INTO tokens_senha (token_hash, usuario_id, tipo, criado_em, expira_em) "
                      "VALUES ('x', ?, 'outro', ?, ?)", (uid, t, t))
    with pytest.raises(sqlite3.IntegrityError):
        with db.write() as c:
            c.execute("INSERT INTO auditoria (em, tipo, texto) VALUES (?, 'Qualquer', 'x')", (t,))


def test_apagar_usuario_leva_as_linhas_filhas_em_cascata():
    t = time.time()
    with db.write() as c:
        uid = c.execute("INSERT INTO usuarios (email, criado_em, atualizado_em) VALUES ('c@teste.local', ?, ?)",
                        (t, t)).lastrowid
        c.execute("INSERT INTO sessoes (token_hash, usuario_id, csrf_hash, criado_em, expira_em, visto_em) "
                  "VALUES ('h', ?, 'c', ?, ?, ?)", (uid, t, t + 10, t))
        c.execute("INSERT INTO usuario_modulos (usuario_id, modulo, concedido_em) VALUES (?, 'download', ?)",
                  (uid, t))
    with db.write() as c:
        c.execute("DELETE FROM usuarios WHERE id = ?", (uid,))
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = ?", (uid,)).fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM usuario_modulos WHERE usuario_id = ?", (uid,)).fetchone()[0] == 0


# ── triggers da auditoria ─────────────────────────────────────────────────
def test_auditoria_nao_aceita_update():
    rid = _inserir_auditoria(time.time())
    with pytest.raises(sqlite3.DatabaseError, match="somente insercao"):
        with db.write() as c:
            c.execute("UPDATE auditoria SET texto = 'adulterado' WHERE id = ?", (rid,))
    with db.read() as c:
        assert c.execute("SELECT texto FROM auditoria WHERE id = ?", (rid,)).fetchone()[0] == "linha de teste"


def test_auditoria_recente_nao_se_apaga():
    rid = _inserir_auditoria(time.time() - 10 * 86400)
    with pytest.raises(sqlite3.DatabaseError, match="90 dias"):
        with db.write() as c:
            c.execute("DELETE FROM auditoria WHERE id = ?", (rid,))


def test_auditoria_com_mais_de_90_dias_se_apaga():
    rid = _inserir_auditoria(time.time() - 91 * 86400)
    with db.write() as c:
        c.execute("DELETE FROM auditoria WHERE id = ?", (rid,))
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM auditoria WHERE id = ?", (rid,)).fetchone()[0] == 0


# ── contas.auditoria ───────────────────────────────────────────────────────
def test_registrar_e_listar_mais_novas_primeiro():
    auditoria.registrar("Acesso", "primeira")
    auditoria.registrar("Conta", "segunda", ip="127.0.0.1", user_agent="ua")
    auditoria.registrar("Admin", "terceira", alvo_id=42)
    itens = auditoria.listar()
    assert [i["texto"] for i in itens[:3]] == ["terceira", "segunda", "primeira"]
    assert set(itens[0]) >= {"id", "em", "tipo", "texto", "ator_id", "ator_nome", "alvo_id", "ip"}
    assert itens[0]["alvo_id"] == 42 and itens[0]["tipo"] == "Admin"


def test_registrar_tipo_invalido_e_erro_de_programacao():
    assert auditoria.TIPOS == ("Acesso", "Conta", "Admin")
    with pytest.raises(ValueError):
        auditoria.registrar("Outro", "x")


def test_registrar_corta_texto_em_500():
    auditoria.registrar("Acesso", "x" * 2000)
    assert len(auditoria.listar(1)[0]["texto"]) <= 500


def test_registrar_com_ator_congela_o_nome():
    from contas import usuarios
    u = usuarios.criar("ator@teste.local", "Ator Original")
    auditoria.registrar("Conta", "fez algo", ator=u)
    item = next(i for i in auditoria.listar() if i["texto"] == "fez algo")
    assert item["ator_id"] == u.id and item["ator_nome"] == "Ator Original"
    # o nome fica congelado: mudar depois não reescreve o histórico
    usuarios.atualizar(u.id, nome="Outro Nome")
    item = next(i for i in auditoria.listar() if i["texto"] == "fez algo")
    assert item["ator_nome"] == "Ator Original"


def test_listar_paginado_e_limite_maximo():
    for n in range(5):
        auditoria.registrar("Acesso", f"item {n}")
    primeira = auditoria.listar(2)
    assert len(primeira) == 2
    resto = auditoria.listar(2, antes_de=primeira[-1]["id"])
    assert len(resto) == 2 and all(i["id"] < primeira[-1]["id"] for i in resto)
    assert len(auditoria.listar(10_000)) <= 500


def test_falha_de_banco_na_auditoria_nao_derruba_o_fluxo(monkeypatch, caplog):
    # Auditoria nunca derruba o fluxo: se o banco falhar, loga o NOME da exceção
    # (o texto do erro pode trazer dado) e segue.
    def quebra(*a, **k):
        raise sqlite3.OperationalError("disco cheio com texto-sensivel-qualquer")
    monkeypatch.setattr(db, "write", quebra)
    auditoria.registrar("Acesso", "nao vai gravar")
    assert "texto-sensivel-qualquer" not in caplog.text


def test_purgar_apaga_so_o_que_tem_mais_de_90_dias():
    velho = _inserir_auditoria(time.time() - 100 * 86400, "velho")
    novo = _inserir_auditoria(time.time(), "novo")
    assert auditoria.purgar(90) >= 1
    with db.read() as c:
        ids = {r[0] for r in c.execute("SELECT id FROM auditoria")}
    assert velho not in ids and novo in ids


# ── configuração ──────────────────────────────────────────────────────────
_VARS = ("WHISPER_SESSAO_DIAS", "WHISPER_LOGIN_MAX_TENTATIVAS", "WHISPER_LOGIN_TRAVA_MIN",
         "WHISPER_RESET_MIN", "WHISPER_CONVITE_HORAS", "WHISPER_2FA_DESAFIO_MIN",
         "WHISPER_2FA_DESAFIO_TENTATIVAS", "WHISPER_2FA_ADMIN", "RESEND_API_KEY", "EMAIL_FROM",
         "EMAIL_REPLY_TO", "PUBLIC_URL", "RESEND_TIMEOUT_S", "WHISPER_TOTP_EMISSOR")


@pytest.fixture
def sem_env(monkeypatch):
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)
    return monkeypatch


def test_config_padroes(sem_env):
    c = contas.config()
    assert (c.sessao_dias, c.login_max_tentativas, c.trava_minutos, c.reset_minutos,
            c.convite_horas, c.desafio_minutos, c.desafio_tentativas) == (30, 8, 15, 30, 72, 5, 5)
    assert c.dois_fatores_admin is True
    assert (c.resend_api_key, c.email_from, c.public_url) == ("", "", "")
    assert c.emissor_totp == "Transcritor"


def test_folga_do_token_girado_e_curta():
    # A folga só cobre os pedidos que já estavam no ar quando o token girou.
    # Os testes da folga avançam o relógio por um valor fixo; esta fixa a
    # constante, para uma folga de horas (cookie roubado vivo depois da troca
    # de senha) não passar calada.
    from contas import sessoes
    assert sessoes.FOLGA_GIRAR_S == 15


def test_config_le_o_ambiente_a_cada_chamada(sem_env):
    sem_env.setenv("WHISPER_SESSAO_DIAS", "7")
    sem_env.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net/")
    c = contas.config()
    assert c.sessao_dias == 7
    assert c.public_url == "https://mac.tailnet.ts.net"     # sem barra final
    sem_env.setenv("WHISPER_SESSAO_DIAS", "9")
    assert contas.config().sessao_dias == 9


def test_config_valor_invalido_vira_padrao(sem_env):
    sem_env.setenv("WHISPER_LOGIN_MAX_TENTATIVAS", "muitas")
    sem_env.setenv("WHISPER_SESSAO_DIAS", "")
    c = contas.config()
    assert c.login_max_tentativas == 8 and c.sessao_dias == 30


@pytest.mark.parametrize("valor", ["0", "false", "nao"])
def test_config_desliga_2fa_obrigatorio(sem_env, valor):
    sem_env.setenv("WHISPER_2FA_ADMIN", valor)
    assert contas.config().dois_fatores_admin is False


def test_conta_erro_carrega_status_e_extra():
    e = contas.ContaErro("Frase pronta.", 429, retry_after=60)
    assert e.mensagem == "Frase pronta." and e.status == 429 and e.extra == {"retry_after": 60}
    assert contas.ContaErro("x").status == 400


def test_constantes_dos_cookies():
    assert (contas.COOKIE_SESSAO, contas.COOKIE_CSRF, contas.CSRF_HEADER, contas.COOKIE_LEGADO) == (
        "wt_sessao", "wt_csrf", "X-WT-CSRF", "wt_session")
    assert (contas.PAPEL_ADMIN, contas.PAPEL_PUBLICO) == ("admin", "public")
