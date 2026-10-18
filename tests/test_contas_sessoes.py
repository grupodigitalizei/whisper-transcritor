"""contas.sessoes: sessão no servidor com o token guardado só como sha256, e o
token CSRF da sessão (também só como hash).

Por que hash: quem lê o banco (backup, cópia do disco) não ganha sessão de
ninguém. O teste varre TODAS as colunas de TODAS as tabelas procurando o token
em claro — se algum dia uma coluna nova gravá-lo, o teste pega.
"""
import os
import sys
import time

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import db, sessoes, usuarios  # noqa: E402


@pytest.fixture
def relogio(monkeypatch):
    """Relógio controlado: contas.db.agora é o ponto único que os módulos usam."""
    estado = {"t": time.time()}
    monkeypatch.setattr(db, "agora", lambda: estado["t"])

    class R:
        def avancar(self, s):
            estado["t"] += s

        @property
        def t(self):
            return estado["t"]
    return R()


def _usuario(email="sess@teste.local", **kw):
    return usuarios.criar(email, **kw)


def _todo_texto_do_banco() -> str:
    partes = []
    with db.read() as c:
        tabelas = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        for t in tabelas:
            for linha in c.execute(f'SELECT * FROM "{t}"'):
                partes.extend(str(v) for v in tuple(linha))
    return "\n".join(partes)


# ── só hash no banco ──────────────────────────────────────────────────────
def test_banco_guarda_so_o_sha256():
    u = _usuario()
    token, csrf = sessoes.abrir(u.id, ip="10.0.0.1", user_agent="Navegador de teste")
    assert len(token) >= 40 and len(csrf) >= 30 and token != csrf
    tudo = _todo_texto_do_banco()
    assert token not in tudo
    assert csrf not in tudo
    with db.read() as c:
        linha = c.execute("SELECT token_hash, csrf_hash FROM sessoes WHERE usuario_id = ?", (u.id,)).fetchone()
    assert linha["token_hash"] == sessoes.sha(token)
    assert linha["csrf_hash"] == sessoes.sha(csrf)


def test_sha_e_sha256_hex():
    import hashlib
    assert sessoes.sha("abc") == hashlib.sha256(b"abc").hexdigest()
    assert sessoes.sha("ção") == hashlib.sha256("ção".encode("utf-8")).hexdigest()


# ── validar ───────────────────────────────────────────────────────────────
def test_validar_devolve_a_sessao_com_o_usuario():
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    s = sessoes.validar(token)
    assert s is not None
    assert s.usuario.id == u.id and s.usuario.email == u.email
    assert s.token_hash == sessoes.sha(token)
    assert s.id == s.token_hash[:16]
    assert s.expira_em > s.criado_em


@pytest.mark.parametrize("ruim", [None, "", "inexistente", "x" * 201])
def test_validar_token_ruim_da_none(ruim):
    assert sessoes.validar(ruim) is None


def test_token_gigante_nem_abre_o_banco(monkeypatch):
    # Cookie de 4 KB não vira consulta no banco a cada request.
    def proibido(*a, **k):
        raise AssertionError("abriu o banco")
    monkeypatch.setattr(db, "read", proibido)
    monkeypatch.setattr(db, "write", proibido)
    assert sessoes.validar("x" * 201) is None
    assert sessoes.validar("") is None
    assert sessoes.validar(None) is None


def test_sessao_expira_em_sessao_dias(relogio, monkeypatch):
    monkeypatch.setenv("WHISPER_SESSAO_DIAS", "30")
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    relogio.avancar(29 * 86400)
    assert sessoes.validar(token) is not None
    relogio.avancar(2 * 86400)
    assert sessoes.validar(token) is None


def test_sessao_dias_vem_do_ambiente(relogio, monkeypatch):
    monkeypatch.setenv("WHISPER_SESSAO_DIAS", "1")
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    s = sessoes.validar(token)
    assert abs((s.expira_em - s.criado_em) - 86400) < 2
    relogio.avancar(86400 + 5)
    assert sessoes.validar(token) is None


def test_encerrar_revoga_com_motivo():
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    sessoes.encerrar(token)
    assert sessoes.validar(token) is None
    with db.read() as c:
        linha = c.execute("SELECT revogado_em, motivo_revogacao FROM sessoes").fetchone()
    assert linha["revogado_em"] is not None and linha["motivo_revogacao"] == "logout"
    sessoes.encerrar(None)       # não levanta
    sessoes.encerrar("inexistente")


def test_usuario_desativado_invalida_a_sessao():
    # Mesmo que a sessão não tenha sido revogada (ex.: alguém mexeu direto no
    # banco), conta inativa não entra.
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    with db.write() as c:
        c.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (u.id,))
    assert sessoes.validar(token) is None


def test_usuario_removido_invalida_a_sessao():
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    with db.write() as c:
        c.execute("DELETE FROM usuarios WHERE id = ?", (u.id,))
    assert sessoes.validar(token) is None


def test_visto_em_nao_grava_a_cada_chamada(relogio):
    # Uma escrita por request deixaria o SQLite serializando o app inteiro.
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    t0 = relogio.t

    def visto():
        with db.read() as c:
            return c.execute("SELECT visto_em FROM sessoes").fetchone()[0]

    relogio.avancar(10)
    sessoes.validar(token)
    relogio.avancar(10)
    sessoes.validar(token)
    assert visto() == pytest.approx(t0)
    relogio.avancar(60)
    sessoes.validar(token)
    assert visto() == pytest.approx(relogio.t)


def test_ip_e_user_agent_registrados_e_cortados():
    u = _usuario()
    sessoes.abrir(u.id, ip="192.168.0.9", user_agent="U" * 1000)
    item = sessoes.listar(u.id)[0]
    assert item["ip"] == "192.168.0.9"
    assert len(item["user_agent"]) <= 300


# ── CSRF ──────────────────────────────────────────────────────────────────
def test_csrf_confere_certo_errado_vazio():
    u = _usuario()
    token, csrf = sessoes.abrir(u.id)
    s = sessoes.validar(token)
    assert sessoes.csrf_confere(s, csrf) is True
    assert sessoes.csrf_confere(s, csrf + "x") is False
    assert sessoes.csrf_confere(s, "") is False
    assert sessoes.csrf_confere(s, None) is False
    # o csrf de outra sessão não serve
    _t2, csrf2 = sessoes.abrir(u.id)
    assert sessoes.csrf_confere(s, csrf2) is False


def test_csrf_nao_ascii_nao_levanta():
    # compare_digest com str não-ASCII levanta TypeError → seria 500. O sha antes
    # de comparar resolve; o resultado tem que ser só "não confere".
    u = _usuario()
    token, _ = sessoes.abrir(u.id)
    s = sessoes.validar(token)
    for enviado in ("ção✓", "０８１８", "​", "é" * 50):
        assert sessoes.csrf_confere(s, enviado) is False


def test_renovar_csrf_troca_o_valor():
    u = _usuario()
    token, csrf = sessoes.abrir(u.id)
    novo = sessoes.renovar_csrf(sessoes.sha(token))
    assert novo and novo != csrf
    s = sessoes.validar(token)
    assert sessoes.csrf_confere(s, novo) is True
    assert sessoes.csrf_confere(s, csrf) is False
    assert novo not in _todo_texto_do_banco()


# ── encerrar várias ───────────────────────────────────────────────────────
def test_encerrar_todas_poupa_a_atual():
    u = _usuario()
    atual, _ = sessoes.abrir(u.id)
    outras = [sessoes.abrir(u.id)[0] for _ in range(3)]
    n = sessoes.encerrar_todas(u.id, exceto_token_hash=sessoes.sha(atual))
    assert n == 3
    assert sessoes.validar(atual) is not None
    assert all(sessoes.validar(t) is None for t in outras)
    assert sessoes.contar_ativas(u.id) == 1


def test_encerrar_todas_sem_excecao_derruba_tudo_e_nao_mexe_em_outro_usuario():
    u = _usuario()
    v = _usuario("vizinho@teste.local")
    t_u, _ = sessoes.abrir(u.id)
    t_v, _ = sessoes.abrir(v.id)
    assert sessoes.encerrar_todas(u.id, motivo="senha") == 1
    assert sessoes.validar(t_u) is None
    assert sessoes.validar(t_v) is not None


def test_encerrar_por_id():
    u = _usuario()
    v = _usuario("alheio@teste.local")
    t1, _ = sessoes.abrir(u.id)
    t2, _ = sessoes.abrir(u.id)
    tv, _ = sessoes.abrir(v.id)
    s2 = sessoes.validar(t2)
    sv = sessoes.validar(tv)
    assert sessoes.encerrar_por_id(u.id, s2.id) is True
    assert sessoes.validar(t2) is None and sessoes.validar(t1) is not None
    assert sessoes.encerrar_por_id(u.id, s2.id) is False          # já encerrada
    assert sessoes.encerrar_por_id(u.id, "0" * 16) is False        # não existe
    assert sessoes.encerrar_por_id(u.id, sv.id) is False           # de outra pessoa
    assert sessoes.validar(tv) is not None


def test_listar_ativas_mais_recente_primeiro(relogio):
    u = _usuario()
    t1, _ = sessoes.abrir(u.id, user_agent="primeira")
    relogio.avancar(100)
    t2, _ = sessoes.abrir(u.id, user_agent="segunda")
    relogio.avancar(100)
    t3, _ = sessoes.abrir(u.id, user_agent="terceira")
    sessoes.encerrar(t3)
    lista = sessoes.listar(u.id)
    assert [i["user_agent"] for i in lista] == ["segunda", "primeira"]
    assert set(lista[0]) >= {"id", "criado_em", "visto_em", "expira_em", "ip", "user_agent"}
    assert lista[0]["id"] == sessoes.sha(t2)[:16]
    # a listagem nunca leva o hash inteiro (com ele dá para casar com o banco)
    assert all(sessoes.sha(t) not in str(lista) for t in (t1, t2))


def test_contar_ativas_geral_e_por_usuario():
    u = _usuario()
    v = _usuario("contar@teste.local")
    sessoes.abrir(u.id)
    sessoes.abrir(u.id)
    t, _ = sessoes.abrir(v.id)
    assert sessoes.contar_ativas(u.id) == 2
    assert sessoes.contar_ativas() == 3
    sessoes.encerrar(t)
    assert sessoes.contar_ativas() == 2


def test_purgar_remove_revogadas_e_expiradas_antigas(relogio):
    u = _usuario()
    velha, _ = sessoes.abrir(u.id)
    sessoes.encerrar(velha)
    viva, _ = sessoes.abrir(u.id)
    relogio.avancar(8 * 86400)
    assert sessoes.purgar() >= 1
    with db.read() as c:
        hashes = {r[0] for r in c.execute("SELECT token_hash FROM sessoes")}
    assert sessoes.sha(velha) not in hashes
    assert sessoes.sha(viva) in hashes
