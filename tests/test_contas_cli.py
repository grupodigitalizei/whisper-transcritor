"""contas.cli — `python -m contas.cli <comando>`, o caminho de resgate.

A CLI é o único lugar que imprime link de senha: quem roda já está no terminal
do servidor. Por isso os testes conferem as duas coisas — o link impresso
funciona, e ele não vai para a auditoria.

Erro sai por `SystemExit` com mensagem (código ≠ 0). A senha entra por
`--senha-stdin` (uma linha do stdin), como num script.
"""
import io
import os
import re
import sys
import types

import pytest
import requests

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import carousel.config  # noqa: E402
from contas import auditoria, cli, convites, db, dois_fatores, senhas, sessoes, tokens, usuarios  # noqa: E402

SENHA = "senha-forte-da-cli-1"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    # A CLI carrega o .env da raiz. Ele não pode trazer RESEND_API_KEY de verdade
    # para dentro da suíte, e o que ela puser em os.environ volta ao normal no fim.
    salvo = dict(os.environ)
    monkeypatch.setattr(carousel.config, "load_env_file", lambda *a, **k: None)
    if isinstance(getattr(cli, "load_env_file", None), types.FunctionType):
        monkeypatch.setattr(cli, "load_env_file", lambda *a, **k: None)

    def boom(*a, **k):
        raise AssertionError("rede real em teste")
    monkeypatch.setattr(requests.Session, "send", boom)
    monkeypatch.setattr(requests, "post", boom)
    for v in ("RESEND_API_KEY", "EMAIL_FROM", "EMAIL_REPLY_TO", "PUBLIC_URL"):
        monkeypatch.delenv(v, raising=False)
    yield
    os.environ.clear()
    os.environ.update(salvo)


def _stdin(monkeypatch, texto):
    monkeypatch.setattr(sys, "stdin", io.StringIO(texto))


def _rodar(argv):
    rc = cli.main(argv)
    assert rc in (0, None), rc


def _falha(argv):
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code not in (0, None), e.value.code
    return str(e.value.code)


def _link(saida):
    m = re.search(r"\S*/redefinir-senha\?token=([A-Za-z0-9_\-]+)\S*", saida)
    assert m, saida
    return m.group(0), m.group(1)


# ── criar-admin ───────────────────────────────────────────────────────────
def test_criar_admin_com_senha_stdin(monkeypatch, capsys):
    _stdin(monkeypatch, SENHA + "\n")
    _rodar(["criar-admin", "Dono@Teste.Local", "--nome", "Dono", "--senha-stdin"])
    u = usuarios.por_email("dono@teste.local")
    assert u and u.is_admin and u.nome == "Dono" and u.ativo
    assert senhas.confere(usuarios.linha_por_email(u.email)["senha_hash"], SENHA)
    out = capsys.readouterr().out
    assert "Conta de administrador criada para dono@teste.local" in out
    assert "/login" in out
    assert SENHA not in out


def test_criar_admin_duplicado_sai_com_erro(monkeypatch):
    usuarios.criar("ja@teste.local")
    _stdin(monkeypatch, SENHA + "\n")
    _falha(["criar-admin", "ja@teste.local", "--senha-stdin"])
    assert usuarios.por_email("ja@teste.local").is_admin is False      # não promove escondido


def test_criar_admin_senha_curta_sai_com_erro(monkeypatch):
    _stdin(monkeypatch, "curta\n")
    _falha(["criar-admin", "curta@teste.local", "--senha-stdin"])
    assert usuarios.por_email("curta@teste.local") is None


def test_criar_admin_getpass_tem_que_bater(monkeypatch):
    respostas = iter([SENHA, SENHA + "x"])
    falso = lambda *a, **k: next(respostas)  # noqa: E731
    import getpass
    monkeypatch.setattr(getpass, "getpass", falso)
    if isinstance(getattr(cli, "getpass", None), types.FunctionType):
        monkeypatch.setattr(cli, "getpass", falso)
    _falha(["criar-admin", "bate@teste.local"])
    assert usuarios.por_email("bate@teste.local") is None


def test_comando_desconhecido_falha():
    with pytest.raises(SystemExit) as e:
        cli.main(["nao-existe"])
    assert e.value.code not in (0, None)


# ── promover / definir-senha / ativar / desativar ─────────────────────────
def test_promover(capsys):
    usuarios.criar("subir@teste.local")
    _rodar(["promover", "subir@teste.local"])
    assert usuarios.por_email("subir@teste.local").is_admin is True
    _falha(["promover", "ninguem@teste.local"])


def test_definir_senha_troca_e_derruba_sessoes(monkeypatch):
    u = usuarios.criar("defs@teste.local")
    tok, _ = sessoes.abrir(u.id)
    _stdin(monkeypatch, SENHA + "\n")
    _rodar(["definir-senha", "defs@teste.local", "--senha-stdin"])
    assert senhas.confere(usuarios.linha_por_email(u.email)["senha_hash"], SENHA)
    assert sessoes.validar(tok) is None


def test_desativar_respeita_o_ultimo_admin():
    a = usuarios.criar("unico-adm@teste.local", is_admin=True)
    _falha(["desativar", "unico-adm@teste.local"])
    assert usuarios.obter(a.id).ativo is True
    p = usuarios.criar("equipe@teste.local")
    tok, _ = sessoes.abrir(p.id)
    _rodar(["desativar", "equipe@teste.local"])
    assert usuarios.obter(p.id).ativo is False
    assert sessoes.validar(tok) is None
    _rodar(["ativar", "equipe@teste.local"])
    assert usuarios.obter(p.id).ativo is True


# ── listar ────────────────────────────────────────────────────────────────
def test_listar(capsys):
    usuarios.criar("chefe@teste.local", "Chefe", is_admin=True)
    usuarios.criar("membro@teste.local", "Membro", modulos=["download"])
    _rodar(["listar"])
    out = capsys.readouterr().out
    assert "chefe@teste.local" in out and "membro@teste.local" in out
    assert "download" in out
    assert "scrypt" not in out


# ── link-recuperacao ─────────────────────────────────────────────────────
def test_link_recuperacao_imprime_link_valido_e_mata_o_anterior(capsys):
    u = usuarios.criar("perdeu@teste.local", senha=SENHA)
    _rodar(["link-recuperacao", "perdeu@teste.local"])
    _l1, t1 = _link(capsys.readouterr().out)
    _rodar(["link-recuperacao", "perdeu@teste.local"])
    l2, t2 = _link(capsys.readouterr().out)
    assert t1 != t2
    assert l2.startswith("/redefinir-senha?token=")            # sem PUBLIC_URL: relativo
    assert tokens.redefinir_com_token(t1, "senha-nova-123456") is None
    assert tokens.redefinir_com_token(t2, "senha-nova-123456") == u.id
    assert t1 not in repr(auditoria.listar(500)) and t2 not in repr(auditoria.listar(500))


def test_link_recuperacao_usa_public_url(monkeypatch, capsys):
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    usuarios.criar("url@teste.local", senha=SENHA)
    _rodar(["link-recuperacao", "url@teste.local"])
    link, _t = _link(capsys.readouterr().out)
    assert link.startswith("https://mac.tailnet.ts.net/redefinir-senha?token=")


def test_link_recuperacao_enviar_sem_email_nao_cria_token():
    usuarios.criar("semmail@teste.local", senha=SENHA)
    _falha(["link-recuperacao", "semmail@teste.local", "--enviar"])
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 0


def test_link_recuperacao_enviar_com_email_nao_imprime_o_link(monkeypatch, capsys):
    monkeypatch.setenv("RESEND_API_KEY", "re_chave_da_cli")
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    from contas import email_resend
    monkeypatch.setattr(email_resend, "_pausa", lambda s: None)
    enviados = []

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"id": "msg_cli"}

    def correio(url, *a, json=None, **k):
        enviados.append(json)
        return R()
    monkeypatch.setattr(requests, "post", correio)
    usuarios.criar("comemail@teste.local", senha=SENHA)
    _rodar(["link-recuperacao", "comemail@teste.local", "--enviar"])
    out = capsys.readouterr().out
    assert len(enviados) == 1
    assert "token=" not in out and "redefinir-senha" not in out
    assert "msg_cli" in out
    assert "comemail@teste.local" not in out                   # destino mascarado


def test_link_recuperacao_email_inexistente_falha():
    _falha(["link-recuperacao", "ninguem@teste.local"])


# ── convite ──────────────────────────────────────────────────────────────
def test_convite_sem_enviar_cria_a_conta_e_imprime_link_de_convite(capsys):
    _rodar(["convite", "Nova@Teste.Local", "--nome", "Nova Pessoa"])
    u = usuarios.por_email("nova@teste.local")
    assert u and u.tem_senha is False and u.is_admin is False and u.nome == "Nova Pessoa"
    link, tok = _link(capsys.readouterr().out)
    assert "convite=1" in link
    with db.read() as c:
        assert c.execute("SELECT tipo FROM tokens_senha").fetchone()[0] == "convite"
    assert tokens.redefinir_com_token(tok, "senha-da-nova-123") == u.id
    assert tok not in repr(auditoria.listar(500))


def test_convite_admin(capsys):
    _rodar(["convite", "novo-adm@teste.local", "--admin"])
    assert usuarios.por_email("novo-adm@teste.local").is_admin is True


def test_convite_para_quem_ja_tem_senha_falha():
    usuarios.criar("temsenha@teste.local", senha=SENHA)
    msg = _falha(["convite", "temsenha@teste.local"])
    assert "já tem senha" in msg
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 0


def test_convite_enviar_sem_email_explica(capsys, monkeypatch):
    # Sem e-mail configurado, --enviar não cria token; a mensagem diz o que fazer.
    chamadas = []
    original = convites.enviar
    monkeypatch.setattr(convites, "enviar", lambda *a, **k: (chamadas.append(k), original(*a, **k))[1])
    try:
        cli.main(["convite", "semcfg@teste.local", "--enviar"])
    except SystemExit as e:
        assert e.code not in (0, None)
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 0
    assert all(k.get("por") == "terminal" for k in chamadas)


# ── desligar-2fa ─────────────────────────────────────────────────────────
def test_desligar_2fa():
    u = usuarios.criar("perdeu-celular@teste.local")
    s = dois_fatores.iniciar(u.id)
    from contas import totp
    assert dois_fatores.confirmar(u.id, totp.codigo_atual(s))
    dois_fatores.gerar_codigos(u.id)
    _rodar(["desligar-2fa", "perdeu-celular@teste.local"])
    assert usuarios.obter(u.id).totp_ativo is False
    assert dois_fatores.codigos_restantes(u.id) == 0
