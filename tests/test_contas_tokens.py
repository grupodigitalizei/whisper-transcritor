"""contas.tokens: os links de uso único de recuperação de senha e de convite
(um mecanismo só, como no GC).

O link é um passe para a conta. Por isso: o banco guarda só o hash, um link
novo mata os anteriores (dois válidos dobram a exposição), e uma senha curta
digitada na tela NÃO queima o link — senão a pessoa erra o tamanho e precisa
pedir outro e-mail.
"""
import os
import sys
import time

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import contas  # noqa: E402
from contas import ContaErro, auditoria, convites, db, senhas, sessoes, tokens, usuarios  # noqa: E402

NOVA = "senha-nova-pelo-link"


@pytest.fixture(autouse=True)
def _sem_email(monkeypatch):
    for v in ("RESEND_API_KEY", "EMAIL_FROM", "EMAIL_REPLY_TO", "PUBLIC_URL",
              "WHISPER_RESET_MIN", "WHISPER_CONVITE_HORAS"):
        monkeypatch.delenv(v, raising=False)


@pytest.fixture
def relogio(monkeypatch):
    estado = {"t": time.time()}
    monkeypatch.setattr(db, "agora", lambda: estado["t"])

    def avancar(s):
        estado["t"] += s
    return avancar


def _u(email="token@teste.local", **kw):
    return usuarios.criar(email, **kw)


def _todo_texto_do_banco():
    partes = []
    with db.read() as c:
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            for linha in c.execute(f'SELECT * FROM "{t}"'):
                partes.extend(str(v) for v in tuple(linha))
    return "\n".join(partes)


def test_criar_guarda_so_o_hash():
    u = _u()
    tok = tokens.criar(u.id)
    assert len(tok) >= 30
    assert tok not in _todo_texto_do_banco()
    with db.read() as c:
        linha = c.execute("SELECT tipo, criado_em, expira_em FROM tokens_senha WHERE usuario_id = ?",
                          (u.id,)).fetchone()
    assert linha["tipo"] == "recuperacao"
    assert abs((linha["expira_em"] - linha["criado_em"]) - 30 * 60) < 2     # reset_minutos


def test_validade_do_convite_e_em_horas(monkeypatch):
    monkeypatch.setenv("WHISPER_CONVITE_HORAS", "48")
    u = _u()
    tokens.criar(u.id, "convite")
    with db.read() as c:
        linha = c.execute("SELECT tipo, criado_em, expira_em FROM tokens_senha").fetchone()
    assert linha["tipo"] == "convite"
    assert abs((linha["expira_em"] - linha["criado_em"]) - 48 * 3600) < 2


def test_tipo_invalido_e_recusado():
    u = _u()
    assert tokens.TIPOS == ("recuperacao", "convite")
    with pytest.raises(Exception):
        tokens.criar(u.id, "outro")


def test_uso_unico():
    u = _u()
    tok = tokens.criar(u.id)
    assert tokens.redefinir_com_token(tok, NOVA) == u.id
    assert tokens.redefinir_com_token(tok, NOVA + "2") is None
    assert senhas.confere(usuarios.linha_por_email(u.email)["senha_hash"], NOVA)


@pytest.mark.parametrize("ruim", ["", "inexistente", "x" * 400])
def test_token_invalido_da_none(ruim):
    assert tokens.redefinir_com_token(ruim, NOVA) is None


def test_expirado(relogio):
    u = _u()
    tok = tokens.criar(u.id)
    relogio(30 * 60 + 5)
    assert tokens.redefinir_com_token(tok, NOVA) is None
    assert usuarios.obter(u.id).tem_senha is False


def test_minutos_explicitos(relogio):
    u = _u()
    tok = tokens.criar(u.id, minutos=1)
    relogio(61)
    assert tokens.redefinir_com_token(tok, NOVA) is None


def test_senha_curta_nao_queima_o_link():
    u = _u()
    tok = tokens.criar(u.id)
    with pytest.raises(ContaErro) as e:
        tokens.redefinir_com_token(tok, "curta")
    assert e.value.status == 400
    with pytest.raises(ContaErro):
        tokens.redefinir_com_token(tok, "x" * 257)
    assert tokens.redefinir_com_token(tok, NOVA) == u.id


def test_novo_token_invalida_o_anterior_de_qualquer_tipo():
    u = _u()
    rec = tokens.criar(u.id, "recuperacao")
    conv = tokens.criar(u.id, "convite")
    assert tokens.redefinir_com_token(rec, NOVA) is None
    rec2 = tokens.criar(u.id)
    assert tokens.redefinir_com_token(conv, NOVA) is None
    assert tokens.redefinir_com_token(rec2, NOVA) == u.id


def test_token_de_um_nao_mexe_no_outro_usuario():
    a = _u("a@teste.local")
    b = _u("b@teste.local")
    ta = tokens.criar(a.id)
    tokens.criar(b.id)
    assert tokens.redefinir_com_token(ta, NOVA) == a.id
    assert usuarios.obter(b.id).tem_senha is False


def test_desativar_mata_link_pendente_mesmo_depois_de_reativar():
    # O admin desativa por desconfiar do e-mail da pessoa. O convite (até 72 h)
    # ou a recuperação que estava na caixa dela não podem escolher a senha que
    # vai valer quando a conta voltar.
    u = _u()
    tok = tokens.criar(u.id, "convite")
    usuarios.atualizar(u.id, ativo=False)
    usuarios.atualizar(u.id, ativo=True)
    assert tokens.redefinir_com_token(tok, NOVA) is None
    assert usuarios.obter(u.id).tem_senha is False


def test_conta_desativada_nao_redefine_nem_destranca():
    # Cinto de segurança: mesmo um link que tenha escapado da limpeza do
    # desativar não troca a senha nem apaga as falhas de login do e-mail.
    from contas import tentativas
    u = _u(senha="senha-antiga-do-teste")
    tok = tokens.criar(u.id)
    # Um link que escapou da limpeza do desativar (gravado direto: `criar` já
    # recusa conta desativada, ver o teste abaixo).
    with db.write() as c:
        c.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (u.id,))
    tentativas.registrar_falha(u.email)
    assert tokens.redefinir_com_token(tok, NOVA) is None
    assert senhas.confere(usuarios.linha_por_email(u.email)["senha_hash"], "senha-antiga-do-teste")
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ?",
                         (u.email,)).fetchone()[0] == 1


def test_criar_recusa_conta_desativada_na_mesma_transacao():
    # A desativação pode cair entre o "ativo?" de quem chama e o token: a
    # limpeza dela rodava antes de o token existir, e ele ficava vivo esperando
    # a reativação. O INSERT só entra com a conta ativa.
    u = _u()
    usuarios.atualizar(u.id, ativo=False)
    with pytest.raises(tokens.ContaInativa):
        tokens.criar(u.id)
    with pytest.raises(tokens.ContaInativa):
        tokens.criar(u.id, "convite", invalidar_anteriores=False)
    with pytest.raises(tokens.ContaInativa):
        tokens.criar(999999)                      # conta que não existe
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 0
    usuarios.atualizar(u.id, ativo=True)
    assert tokens.redefinir_com_token(tokens.criar(u.id), NOVA) == u.id


def test_redefinir_revoga_todas_as_sessoes():
    u = _u()
    s1, _ = sessoes.abrir(u.id)
    s2, _ = sessoes.abrir(u.id)
    tokens.redefinir_com_token(tokens.criar(u.id), NOVA)
    assert sessoes.validar(s1) is None and sessoes.validar(s2) is None
    with db.read() as c:
        motivos = {r[0] for r in c.execute("SELECT motivo_revogacao FROM sessoes")}
    assert motivos == {"senha"}


def test_redefinir_marca_convite_aceito_so_a_primeira_vez(relogio):
    u = _u()
    t = db.agora()
    with db.write() as c:
        c.execute("INSERT INTO convites (usuario_id, enviado_em, tentativas, atualizado_em) VALUES (?, ?, 1, ?)",
                  (u.id, t, t))
    tokens.redefinir_com_token(tokens.criar(u.id, "convite"), NOVA)
    assert convites.estado(u.id)["estado"] == "aceito"
    with db.read() as c:
        primeiro = c.execute("SELECT aceito_em FROM convites WHERE usuario_id = ?", (u.id,)).fetchone()[0]
    assert primeiro == pytest.approx(t)
    relogio(3600)
    tokens.redefinir_com_token(tokens.criar(u.id), NOVA + "!")
    with db.read() as c:
        depois = c.execute("SELECT aceito_em FROM convites WHERE usuario_id = ?", (u.id,)).fetchone()[0]
    assert depois == primeiro


def test_redefinir_audita_sem_o_token():
    u = _u()
    tok = tokens.criar(u.id)
    tokens.redefinir_com_token(tok, NOVA)
    textos = [i["texto"] for i in auditoria.listar()]
    assert "Redefiniu a senha pelo link" in textos
    assert tok not in repr(auditoria.listar())


def test_link_sem_public_url_e_relativo():
    assert tokens.link("abc123") == "/redefinir-senha?token=abc123"
    assert tokens.link("abc123", convite=True) == "/redefinir-senha?token=abc123&convite=1"


def test_link_com_public_url(monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net/")
    assert tokens.link("abc123") == "https://mac.tailnet.ts.net/redefinir-senha?token=abc123"
    assert tokens.link("abc123", True) == "https://mac.tailnet.ts.net/redefinir-senha?token=abc123&convite=1"


def test_link_nao_vai_para_o_log(caplog):
    caplog.set_level("DEBUG")
    u = _u()
    tok = tokens.criar(u.id)
    tokens.link(tok)
    tokens.redefinir_com_token(tok, NOVA)
    assert tok not in caplog.text


def test_purgar(relogio):
    u = _u()
    usado = tokens.criar(u.id)
    tokens.redefinir_com_token(usado, NOVA)
    relogio(8 * 86400)
    assert tokens.purgar() >= 1
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 0


# ── rodada 3: isolamento entre contas e o resgate da trava ─────────────────
def _vizinha(email="vizinha@teste.local"):
    """Conta B com tudo o que uma escrita sem `usuario_id = ?` estragaria:
    sessão, link pendente, desafio de 2FA e falhas de login."""
    from contas import dois_fatores, tentativas
    b = _u(email, senha="senha-da-vizinha-1")
    sessao_b, _ = sessoes.abrir(b.id)
    # recuperação: B já tem senha, e convite só nasce para quem ainda não tem
    link_b = tokens.criar(b.id, "recuperacao")
    desafio_b = dois_fatores.desafio_criar(b.id)
    for _ in range(3):
        tentativas.registrar_falha(b.email)
    return b, sessao_b, link_b, desafio_b


def _vizinha_intacta(b, sessao_b, link_b, desafio_b):
    from contas import tentativas
    assert sessoes.validar(sessao_b) is not None, "sessão da outra conta caiu"
    with db.read() as c:
        vivos = c.execute("SELECT COUNT(*) FROM tokens_senha WHERE usuario_id = ? AND usado_em IS NULL",
                          (b.id,)).fetchone()[0]
        desafios = c.execute("SELECT COUNT(*) FROM desafios_2fa WHERE usuario_id = ? AND usado_em IS NULL",
                             (b.id,)).fetchone()[0]
        falhas = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ?",
                           (tentativas.chave_email(b.email),)).fetchone()[0]
    assert vivos == 1, "o link pendente da outra conta morreu"
    assert desafios == 1, "o desafio de 2FA da outra conta morreu"
    assert falhas == 3, "as falhas de login da outra conta sumiram (trava destrancada)"
    assert tokens.redefinir_com_token(link_b, "senha-nova-da-vizinha-2") == b.id


def test_redefinir_pelo_link_nao_mexe_em_nada_da_outra_conta():
    """Achado 23: destrancar a trava, derrubar sessões, matar links e desafios
    só da pessoa que redefiniu."""
    a = _u("redefine-a@teste.local", senha="senha-antiga-de-a-1")
    viz = _vizinha()
    tokens.redefinir_com_token(tokens.criar(a.id), NOVA)
    _vizinha_intacta(*viz)


def test_efetivar_so_mata_os_links_mais_velhos_da_mesma_conta():
    """Achado 25 (1): o e-mail da pessoa A saiu; o convite de B continua."""
    a = _u("efetiva-a@teste.local")
    viz = _vizinha("efetiva-b@teste.local")
    velho_a = tokens.criar(a.id, invalidar_anteriores=False)
    novo_a = tokens.criar(a.id, invalidar_anteriores=False)
    tokens.efetivar(a.id, novo_a)
    assert tokens.redefinir_com_token(velho_a, NOVA) is None
    _vizinha_intacta(*viz)
    assert tokens.redefinir_com_token(novo_a, NOVA) == a.id


def test_desativar_e_definir_senha_nao_mexem_nos_links_nem_desafios_de_outra_conta():
    """Achado 25 (2, 3, 4)."""
    a = _u("desativa-a@teste.local")
    viz = _vizinha("desativa-b@teste.local")
    usuarios.atualizar(a.id, ativo=False)
    c = _u("troca-c@teste.local")
    usuarios.definir_senha(c.id, "senha-nova-de-c-123")
    _vizinha_intacta(*viz)


def test_link_de_recuperacao_destranca_a_trava_do_email():
    """Achado 26: o resgate documentado de quem foi trancado por chutes alheios."""
    from contas import ContaErro as Erro, acesso, tentativas
    u = _u("trancada@teste.local", senha="senha-antiga-trancada-1")
    for _ in range(contas.config().login_max_tentativas):
        tentativas.registrar_falha(u.email)
    assert tentativas.travado(u.email)
    with pytest.raises(Erro) as e:
        acesso.autenticar(u.email, "senha-antiga-trancada-1")
    assert e.value.status == 429
    assert tokens.redefinir_com_token(tokens.criar(u.id), NOVA) == u.id
    assert not tentativas.travado(u.email)
    assert acesso.autenticar(u.email, NOVA).id == u.id


def test_token_do_link_nunca_comeca_com_o_prefixo_das_chaves_de_api(monkeypatch):
    """Achado 13: `?token=wt_…` é barrado pelo porteiro como chave de API na URL."""
    sorteios = iter(["wt_Abc123xyz-primeiro", "wt_outro", "Xt_vale-este-token"])
    monkeypatch.setattr(tokens.secrets, "token_urlsafe", lambda n: next(sorteios))
    u = _u("prefixo@teste.local")
    tok = tokens.criar(u.id)
    assert tok == "Xt_vale-este-token"
    assert tokens.redefinir_com_token(tok, NOVA) == u.id


# ── rodada 5: a poda não apaga link que ainda vale ─────────────────────────
def test_purgar_mantem_links_vivos_e_usados_recentes(relogio):
    from contas import rotas
    a = _u("conv-vivo@teste.local")
    convite = tokens.criar(a.id, "convite", minutos=70)      # vale mais 1 h depois do salto
    b = _u("rec-vivo@teste.local")
    recuperacao = tokens.criar(b.id)                          # 30 min
    c_ = _u("usado-ontem@teste.local")
    usado = tokens.criar(c_.id)
    tokens.redefinir_com_token(usado, NOVA)
    relogio(10 * 60)
    assert tokens.purgar() == 0
    rotas._purgar_silencioso()                               # o que roda em todo login certo
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 3
    # os dois vivos ainda trocam a senha
    tokens.redefinir_com_token(convite, NOVA)
    tokens.redefinir_com_token(recuperacao, NOVA)
    # usado há 1 dia (menos que os 7 da retenção) continua na tabela
    relogio(86400)
    tokens.purgar()
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 3


def test_convite_nao_nasce_para_quem_ja_tem_senha():
    """Revisão (convite): a pessoa cria a senha com o convite anterior enquanto o admin reenvia;
    o link novo não pode nascer (trocaria a senha sem pedir a atual por 72 h)."""
    from _contas import criar_usuario
    com = criar_usuario(email="ja-tem@teste.local", senha="senha-boa-12345")
    with pytest.raises(tokens.JaTemSenha):
        tokens.criar(com.id, "convite")
    assert tokens.criar(com.id, "recuperacao")            # recuperação continua valendo
    sem = criar_usuario(email="sem-senha@teste.local")
    assert tokens.criar(sem.id, "convite")


# ── mutação: cada camada da validade do link sozinha ──────────────────────
def test_link_expirado_nem_calcula_o_scrypt(relogio, monkeypatch):
    """A pré-checagem barra o link vencido ANTES do hash (rota anônima, ~32 MB por scrypt)."""
    from contas import senhas
    u = _u()
    tok = tokens.criar(u.id)
    relogio(30 * 60 + 5)
    monkeypatch.setattr(senhas, "gerar_hash", lambda s: (_ for _ in ()).throw(AssertionError("scrypt rodou")))
    assert tokens.redefinir_com_token(tok, NOVA) is None


def test_link_que_vence_entre_a_conferencia_e_a_troca_nao_vale(monkeypatch):
    """O UPDATE também confere a validade: o link pode vencer durante o scrypt."""
    from contas import senhas
    u = _u()
    tok = tokens.criar(u.id)
    orig = senhas.gerar_hash
    agora_real = db.agora()

    def hash_e_passa_o_tempo(s):
        out = orig(s)
        monkeypatch.setattr(db, "agora", lambda: agora_real + 30 * 60 + 5)
        return out
    monkeypatch.setattr(senhas, "gerar_hash", hash_e_passa_o_tempo)
    assert tokens.redefinir_com_token(tok, NOVA) is None
    assert usuarios.obter(u.id).tem_senha is False
