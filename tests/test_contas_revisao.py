"""Regras que a revisão de segurança do login por contas cobrou (rodada 1).

Cada teste diz o furo que fecha. São os de nível de módulo (sem HTTP); os de
rota estão em tests/test_contas_http.py, na seção "revisão".
"""
import hashlib
import os
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import contas  # noqa: E402
from contas import (ContaErro, acesso, auditoria, cripto, db, dois_fatores as df,  # noqa: E402
                    senhas, sessoes, tentativas, tokens, totp, usuarios)

SENHA = "senha-forte-da-revisao-1"
NOVA = "senha-nova-da-revisao-2"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    resto = time.time() % totp.JANELA_S
    if resto > totp.JANELA_S - 4:
        time.sleep(totp.JANELA_S - resto + 0.1)
    for v in ("WHISPER_2FA_ADMIN", "WHISPER_2FA_DESAFIO_MIN", "WHISPER_2FA_DESAFIO_TENTATIVAS",
              "WHISPER_LOGIN_MAX_TENTATIVAS", "WHISPER_LOGIN_TRAVA_MIN", "WHISPER_RESET_MIN",
              "RESEND_API_KEY", "EMAIL_FROM", "PUBLIC_URL"):
        monkeypatch.delenv(v, raising=False)


def _com_2fa(email="rev@teste.local"):
    u = usuarios.criar(email, "Revisão", senha=SENHA)
    seg = df.iniciar(u.id)
    assert df.confirmar(u.id, totp.codigo_atual(seg, time.time() - totp.JANELA_S))
    return usuarios.obter(u.id), seg


def _cod(seg):
    return totp.codigo_atual(seg, db.agora())


def _errado(seg):
    c = _cod(seg)
    return "000000" if c != "000000" else "111111"


def _falhas_contadas(email):
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ? AND conta = 1",
                         (tentativas.chave_email(email),)).fetchone()[0]


# ── achados 1 e 10: desafio aberto com a senha antiga morre na troca ────────
def test_redefinir_pelo_link_mata_o_desafio_aberto_com_a_senha_antiga():
    u, seg = _com_2fa()
    desafio = df.desafio_criar(u.id)                     # atacante passou pela senha antiga
    with pytest.raises(ContaErro):
        df.desafio_resolver(desafio, _errado(seg))       # e errou um código
    tok = tokens.criar(u.id)
    assert tokens.redefinir_com_token(tok, NOVA) == u.id  # a dona redefine pelo link
    # A primeira linha de defesa é o próprio desafio morto no banco (a
    # segunda, `senha_trocada_em`, tem teste à parte): sem conferir a linha, o
    # UPDATE de `redefinir_com_token` podia sumir com este teste verde.
    with db.read() as c:
        usado = c.execute("SELECT usado_em FROM desafios_2fa WHERE usuario_id = ?",
                          (u.id,)).fetchone()[0]
    assert usado is not None
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(desafio, _cod(seg))          # nem com o código certo
    assert e.value.status == 401


@pytest.mark.parametrize("caminho", ["definir_senha", "desativar_reativar"])
def test_troca_de_senha_e_desativar_matam_o_desafio(caminho):
    u, seg = _com_2fa()
    desafio = df.desafio_criar(u.id)
    if caminho == "definir_senha":                       # Minha conta e CLI definir-senha
        usuarios.definir_senha(u.id, NOVA)
    else:
        outro = usuarios.criar("admin-rev@teste.local", is_admin=True)
        usuarios.atualizar(u.id, ativo=False, por=outro.id)
        usuarios.atualizar(u.id, ativo=True, por=outro.id)
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(desafio, _cod(seg))
    assert e.value.status == 401


def test_desafio_mais_velho_que_a_senha_nao_resolve_mesmo_vivo(monkeypatch):
    # A condição no SELECT é a segunda linha de defesa, para um caminho de troca
    # de senha que esqueça de matar os desafios.
    u, seg = _com_2fa()
    desafio = df.desafio_criar(u.id)
    with db.write() as c:
        c.execute("UPDATE usuarios SET senha_trocada_em = ? WHERE id = ?", (db.agora() + 1, u.id))
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(desafio, _cod(seg))
    assert e.value.status == 401
    # e o caso normal continua entrando (senha trocada ANTES do desafio)
    monkeypatch.setattr(db, "agora", lambda t=time.time() + 2: t)
    novo = df.desafio_criar(u.id)
    assert df.desafio_resolver(novo, _cod(seg))[0].id == u.id


# ── achado 13: troca de senha invalida links de convite/recuperação ────────
def test_definir_senha_invalida_links_pendentes():
    u = usuarios.criar("links@teste.local")
    tok = tokens.criar(u.id, "convite")
    usuarios.definir_senha(u.id, SENHA)
    assert tokens.redefinir_com_token(tok, "senha-do-atacante-1") is None


# ── achado 6: token inventado não paga scrypt ─────────────────────────────
def test_redefinir_com_token_inventado_nao_calcula_hash(monkeypatch):
    chamadas = []
    original = senhas.gerar_hash
    monkeypatch.setattr(senhas, "gerar_hash", lambda s: chamadas.append(1) or original(s))
    assert tokens.redefinir_com_token("x" * 43, NOVA) is None
    assert chamadas == []
    u = usuarios.criar("hash@teste.local")
    assert tokens.redefinir_com_token(tokens.criar(u.id), NOVA) == u.id
    assert chamadas == [1]


# ── achado 30: redefinir audita IP e navegador ────────────────────────────
def test_redefinir_audita_ip_e_navegador():
    u = usuarios.criar("ip@teste.local")
    tokens.redefinir_com_token(tokens.criar(u.id), NOVA, ip="10.1.2.3", user_agent="NavegadorX")
    with db.read() as c:
        linha = c.execute("SELECT ip, user_agent FROM auditoria WHERE texto = ? ORDER BY id DESC",
                          ("Redefiniu a senha pelo link",)).fetchone()
    assert tuple(linha) == ("10.1.2.3", "NavegadorX")


# ── achado 8: trava e contagem na mesma transação ─────────────────────────
def test_chute_em_paralelo_no_desafio_nao_passa_do_teto_da_trava(monkeypatch):
    """Com 7 falhas, um segundo pedido que entra ENQUANTO o primeiro confere o
    código (intercalação forçada: o confere de A chama B) já vê a falha de A e
    é barrado — antes os dois liam "livre" e a trava terminava acima de 8."""
    u, seg = _com_2fa("paralelo@teste.local")
    for _ in range(7):
        tentativas.registrar_falha(u.email)
    desafio = df.desafio_criar(u.id)
    original = df.confere
    vistos = []

    def confere_intercalado(uid, codigo):
        if not vistos:
            vistos.append("A")
            with pytest.raises(ContaErro) as e:
                df.desafio_resolver(desafio, _errado(seg))      # B, no meio de A
            vistos.append(e.value.status)
        return original(uid, codigo)

    monkeypatch.setattr(df, "confere", confere_intercalado)
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(desafio, _errado(seg))
    assert e.value.status == 401
    assert vistos == ["A", 429]                      # B nem conferiu código
    assert _falhas_contadas(u.email) == 8            # teto 8, nunca 9+


def test_codigo_certo_tira_a_falha_provisoria():
    u, seg = _com_2fa("certo@teste.local")
    desafio = df.desafio_criar(u.id)
    assert df.desafio_resolver(desafio, _cod(seg))[0].id == u.id
    assert _falhas_contadas(u.email) == 0


def test_threads_em_paralelo_no_desafio_nao_passam_do_teto():
    u, seg = _com_2fa("threads@teste.local")
    for _ in range(7):
        tentativas.registrar_falha(u.email)
    desafio = df.desafio_criar(u.id)
    barreira = threading.Barrier(5)
    status = []

    def chute():
        barreira.wait()
        try:
            df.desafio_resolver(desafio, _errado(seg))
        except ContaErro as exc:
            status.append(exc.status)

    ts = [threading.Thread(target=chute) for _ in range(5)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert sorted(status) == [401, 429, 429, 429, 429]
    assert _falhas_contadas(u.email) == 8


# ── achado 9: trava antes do teste de tamanho ─────────────────────────────
def test_senha_gigante_durante_a_trava_volta_429_e_nao_conta():
    u = usuarios.criar("gigante@teste.local", senha=SENHA)
    for _ in range(8):
        tentativas.registrar_falha(u.email)
    with pytest.raises(ContaErro) as e:
        acesso.autenticar(u.email, "a" * 300)
    assert e.value.status == 429
    assert _falhas_contadas(u.email) == 8


# ── achado 28: senha errada nas confirmações vai para a auditoria ─────────
def test_conferir_senha_atual_errada_audita_com_ator_ip_e_acao():
    u = usuarios.criar("confirma@teste.local", senha=SENHA)
    for senha in ("senha-errada-1234", "x" * 300):
        with pytest.raises(ContaErro):
            acesso.conferir_senha_atual(u, senha, acao="o desligamento da verificação em duas etapas",
                                        ip="10.0.0.9", user_agent="UA-teste")
    linhas = [i for i in auditoria.listar(50)
              if i["texto"] == "Senha incorreta ao confirmar o desligamento da verificação em duas etapas"]
    assert len(linhas) == 2
    assert all(i["ator_id"] == u.id and i["alvo_id"] == u.id and i["ip"] == "10.0.0.9" for i in linhas)
    assert _falhas_contadas(u.email) == 2


# ── achado 12: códigos de recuperação com HMAC, não sha256 puro ────────────
def test_codigo_de_recuperacao_gravado_com_hmac_da_chave_mestra(tmp_path):
    u, _seg = _com_2fa("hmac@teste.local")
    codigos = df.gerar_codigos(u.id)
    with db.read() as c:
        gravados = {r[0] for r in c.execute(
            "SELECT codigo_hash FROM codigos_recuperacao WHERE usuario_id = ? AND usado_em IS NULL",
            (u.id,))}
    brutos = [k.replace("-", "") for k in codigos]
    assert all(g.startswith("h1:") for g in gravados)
    # um dump do banco não bate com uma tabela de sha256 dos 2^32 códigos
    assert not gravados & {hashlib.sha256(b.encode()).hexdigest() for b in brutos}
    assert df.usar_codigo(u.id, codigos[0]) is True
    # sem a MESMA chave mestra os códigos não valem (o dump sozinho não basta)
    cripto.set_key_path(str(tmp_path / "outra.k"))
    assert df.usar_codigo(u.id, codigos[1]) is False


# ── achados 16, 26, 29: retenções ─────────────────────────────────────────
def test_poda_do_login_inclui_links_de_senha_e_auditoria(monkeypatch):
    from contas import rotas
    u = usuarios.criar("poda@teste.local")
    tokens.criar(u.id)
    with db.write() as c:
        c.execute("UPDATE tokens_senha SET usado_em = ?, expira_em = ?", (1.0, 2.0))
        c.execute("INSERT INTO auditoria (em, tipo, texto) VALUES (?, 'Acesso', 'velha')",
                  (time.time() - 100 * 86400,))
    rotas._purgar_silencioso()
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM auditoria WHERE texto = 'velha'").fetchone()[0] == 0


# ── achados 2: girar a sessão ─────────────────────────────────────────────
def test_girar_derruba_todas_inclusive_a_atual_e_abre_uma_nova():
    u = usuarios.criar("gira@teste.local")
    atual, _ = sessoes.abrir(u.id)
    outra, _ = sessoes.abrir(u.id)
    token, csrf = sessoes.girar(u.id, motivo="senha", ip="1.2.3.4", user_agent="UA")
    assert sessoes.validar(atual) is None and sessoes.validar(outra) is None
    nova = sessoes.validar(token)
    assert nova is not None and sessoes.csrf_confere(nova, csrf)
    assert [s["id"] for s in sessoes.listar(u.id)] == [nova.id]
    with db.read() as c:
        motivos = {r[0] for r in c.execute(
            "SELECT motivo_revogacao FROM sessoes WHERE revogado_em IS NOT NULL")}
    assert motivos == {"senha"}


# ── achado 22: primeira abertura por vários processos ─────────────────────
_ABRIR = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
from contas import db
db.set_base_dir(sys.argv[2])
alvo = float(sys.argv[3])
while time.time() < alvo:
    pass
print(db.schema_version())
"""


def test_primeira_abertura_por_varios_processos_ao_mesmo_tempo(tmp_path):
    pasta = str(tmp_path / "corrida")
    alvo = time.time() + 1.5
    procs = [subprocess.Popen([sys.executable, "-c", _ABRIR, _ROOT, pasta, str(alvo)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for _ in range(6)]
    saidas = [p.communicate(timeout=60) for p in procs]
    for (out, err), p in zip(saidas, procs):
        assert p.returncode == 0, err[-500:]
        assert out.strip() == str(db.SCHEMA_VERSION)


def test_migrar_rele_a_versao_depois_da_trava(tmp_path):
    """Outro processo migrou entre a leitura de fora e o BEGIN IMMEDIATE: a
    releitura dentro da trava evita rodar o CREATE TABLE de novo."""
    caminho = str(tmp_path / "toctou.db")
    c1 = sqlite3.connect(caminho, isolation_level=None)
    db._migrate(c1)                                   # "o outro processo" migrou
    c1.close()

    class Velha:
        """Conexão que, na PRIMEIRA leitura da versão, ainda vê 0."""
        def __init__(self, conn):
            self.conn, self.primeira = conn, True

        def execute(self, sql, *a):
            if self.primeira and sql.strip().upper() == "PRAGMA USER_VERSION":
                self.primeira = False
                return self.conn.execute("SELECT 0")
            return self.conn.execute(sql, *a)

    c2 = sqlite3.connect(caminho, isolation_level=None)
    db._migrate(Velha(c2))                            # antes: "table usuarios already exists"
    assert c2.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    c2.close()


# ── achado 23: SQLite mínimo ──────────────────────────────────────────────
def test_sqlite_sem_returning_e_recusado_com_mensagem(monkeypatch, tmp_path):
    monkeypatch.setattr(db.sqlite3, "sqlite_version_info", (3, 31, 1))
    monkeypatch.setattr(db.sqlite3, "sqlite_version", "3.31.1")
    db.set_base_dir(str(tmp_path / "velho"))
    with pytest.raises(RuntimeError) as e:
        db.schema_version()
    assert "3.31.1" in str(e.value) and "3.35.0" in str(e.value)


# ── achado 32: tempo uniforme do login ────────────────────────────────────
def test_login_gasta_tempo_parecido_nos_tres_casos():
    """E-mail inexistente, senha errada e senha certa: a mesma ordem de grandeza
    de tempo (o scrypt domina). Sem isto, tirar o `gastar_custo` de um ramo
    reabriria o oráculo "este e-mail existe" sem a suíte perceber. Tolerância
    folgada (medianas, 2x) para não ficar instável em máquina ocupada."""
    import statistics
    u = usuarios.criar("tempo@teste.local", senha=SENHA)

    casos = (("ninguem@teste.local", SENHA), (u.email, "senha-errada-123456"), (u.email, SENHA))

    def uma_vez(email, senha):
        t0 = time.perf_counter()
        try:
            acesso.autenticar(email, senha)
        except ContaErro:
            pass
        dt = time.perf_counter() - t0
        with db.write() as c:                          # não deixa a trava fechar
            c.execute("DELETE FROM tentativas_login")
        return dt

    def medir():
        # intercalado: um pico de carga da máquina pega os três casos por igual (revisão,
        # volta 9: medidos em bloco, falhava com outra suíte rodando ao lado)
        amostras = [[], [], []]
        for _ in range(5):
            for i, (email, senha) in enumerate(casos):
                amostras[i].append(uma_vez(email, senha))
        return tuple(statistics.median(a) for a in amostras)

    uma_vez(u.email, SENHA)                            # aquece
    for _tentativa in range(3):                        # sem gastar_custo a razão é ~100x: não some
        tempos = medir()
        if max(tempos) < 2 * min(tempos):
            break
    assert max(tempos) < 2 * min(tempos), tempos


# ── rodada 3, achado 1: folga do token de onde o pedido veio ────────────────
def _relogio(monkeypatch, delta):
    monkeypatch.setattr(db, "agora", lambda: time.time() + delta)


def test_girar_da_folga_so_ao_token_do_pedido(monkeypatch):
    u = usuarios.criar("folga@teste.local")
    atual, _ = sessoes.abrir(u.id)
    outra, _ = sessoes.abrir(u.id)
    token, _ = sessoes.girar(u.id, motivo="2fa", token_atual_hash=sessoes.sha(atual))
    assert sessoes.validar(atual) is not None          # pedidos já em voo não levam 401
    assert sessoes.validar(outra) is None              # a outra sessão cai na hora
    assert [s["id"] for s in sessoes.listar(u.id)] == [sessoes.sha(token)[:16]]
    # 16 s FIXOS (não `FOLGA_GIRAR_S + 1`, que aceitaria qualquer folga)
    _relogio(monkeypatch, 16)
    assert sessoes.validar(atual) is None              # passou a folga, morreu
    assert sessoes.validar(token) is not None


@pytest.mark.parametrize("corte", ["logout", "encerrar_todas", "desativar", "link", "girar"])
def test_folga_do_girar_acaba_em_qualquer_outra_revogacao(corte):
    u = usuarios.criar(f"corta-{corte}@teste.local")
    atual, _ = sessoes.abrir(u.id)
    token, _ = sessoes.girar(u.id, motivo="senha", token_atual_hash=sessoes.sha(atual))
    assert sessoes.validar(atual) is not None
    if corte == "logout":
        sessoes.encerrar(atual)
    elif corte == "encerrar_todas":
        sessoes.encerrar_todas(u.id, exceto_token_hash=sessoes.sha(token))
    elif corte == "desativar":
        usuarios.atualizar(u.id, ativo=False)
    elif corte == "link":
        tokens.redefinir_com_token(tokens.criar(u.id, "recuperacao"), "senha-nova-do-teste-9")
    else:
        sessoes.girar(u.id, motivo="2fa", token_atual_hash=sessoes.sha(token))
    assert sessoes.validar(atual) is None


# ── rodada 3, achado 22: girar poupa as sessões das outras contas ───────────
def test_girar_nao_mexe_nas_sessoes_de_outra_conta():
    a = usuarios.criar("gira-a@teste.local")
    b = usuarios.criar("gira-b@teste.local")
    sa, _ = sessoes.abrir(a.id)
    sb1, _ = sessoes.abrir(b.id)
    sb2, _ = sessoes.abrir(b.id)
    sessoes.girar(a.id, motivo="senha", token_atual_hash=sessoes.sha(sa))
    sessoes.girar(a.id, motivo="2fa")
    assert sessoes.validar(sb1) is not None and sessoes.validar(sb2) is not None
    assert len(sessoes.listar(b.id)) == 2


# ── rodada 5: folga do girar no logout e no /api/auth/csrf ──────────────────
def test_sair_com_o_token_novo_corta_a_folga_do_velho():
    # Troca a senha por desconfiança e clica em Sair: o cookie velho (talvez
    # copiado) não pode seguir lendo pelo resto da folga.
    u = usuarios.criar("sai-depois@teste.local")
    velho, _ = sessoes.abrir(u.id)
    novo, _ = sessoes.girar(u.id, motivo="senha", token_atual_hash=sessoes.sha(velho))
    assert sessoes.validar(velho) is not None              # na folga
    sessoes.encerrar(novo, "logout")
    assert sessoes.validar(novo) is None
    assert sessoes.validar(velho) is None


def test_sair_nao_mexe_na_folga_de_outra_conta():
    a = usuarios.criar("folga-a@teste.local")
    b = usuarios.criar("folga-b@teste.local")
    velho_b, _ = sessoes.abrir(b.id)
    sessoes.girar(b.id, motivo="senha", token_atual_hash=sessoes.sha(velho_b))
    sa, _ = sessoes.abrir(a.id)
    sessoes.encerrar(sa, "logout")
    assert sessoes.validar(velho_b) is not None


def test_renovar_csrf_de_sessao_na_folga_nao_devolve_valor():
    # Antes devolvia um CSRF que não foi gravado em sessão nenhuma; a rota o
    # punha no cookie e podia apagar o CSRF bom da sessão nova.
    u = usuarios.criar("csrf-folga@teste.local")
    velho, _ = sessoes.abrir(u.id)
    novo, csrf_novo = sessoes.girar(u.id, motivo="2fa", token_atual_hash=sessoes.sha(velho))
    assert sessoes.renovar_csrf(sessoes.sha(velho)) is None
    assert sessoes.csrf_confere(sessoes.validar(novo), csrf_novo) is True
    assert sessoes.renovar_csrf(sessoes.sha(novo))          # a sessão ativa renova normalmente
