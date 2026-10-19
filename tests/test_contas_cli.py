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


def test_definir_senha_pela_cli_mata_links_e_desafios_pendentes(monkeypatch):
    # Revisão, achados 1 e 13: o link de convite/recuperação entregue antes e o
    # desafio de 2FA aberto com a senha antiga não sobrevivem à troca.
    u = usuarios.criar("pendentes@teste.local", senha=SENHA)
    tok = tokens.criar(u.id, "recuperacao")      # quem tem senha só tem link de recuperação
    desafio = dois_fatores.desafio_criar(u.id)
    _stdin(monkeypatch, "senha-nova-da-cli-123\n")
    _rodar(["definir-senha", "pendentes@teste.local", "--senha-stdin"])
    assert tokens.redefinir_com_token(tok, "senha-do-atacante-1") is None
    with db.read() as c:
        assert c.execute("SELECT usado_em FROM desafios_2fa WHERE token_hash = ?",
                         (sessoes.sha(desafio),)).fetchone()[0] is not None


def test_link_recuperacao_enviar_que_falha_nao_mata_o_link_anterior(monkeypatch):
    # Revisão, achado 14: com o Resend recusando, o link já entregue continua.
    monkeypatch.setenv("RESEND_API_KEY", "re_chave_da_cli")
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    from contas import email_resend
    monkeypatch.setattr(email_resend, "_pausa", lambda s: None)

    class R:
        status_code = 401

        @staticmethod
        def json():
            return {"name": "validation_error", "message": "API key is invalid"}
    monkeypatch.setattr(requests, "post", lambda *a, **k: R())
    u = usuarios.criar("falha-cli@teste.local", senha=SENHA)
    entregue = tokens.criar(u.id, "recuperacao")
    with pytest.raises(SystemExit) as e:
        cli.main(["link-recuperacao", "falha-cli@teste.local", "--enviar"])
    assert "continuam valendo" in str(e.value)
    assert tokens.redefinir_com_token(entregue, "senha-nova-123456") == u.id


def test_podar_aplica_as_retencoes(capsys):
    import time as _t
    u = usuarios.criar("podar@teste.local")
    tokens.criar(u.id)
    with db.write() as c:
        c.execute("UPDATE tokens_senha SET usado_em = 1.0, expira_em = 2.0")
        c.execute("INSERT INTO auditoria (em, tipo, texto) VALUES (?, 'Acesso', 'muito velha')",
                  (_t.time() - 120 * 86400,))
    _rodar(["podar"])
    out = capsys.readouterr().out
    assert "1 links de senha" in out and "1 linhas de auditoria" in out
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0] == 0


# ── rodada 2 da auditoria ─────────────────────────────────────────────────
def test_convite_sem_enviar_marca_o_convite_como_entregue(capsys):
    # Achado 7: o link impresso no terminal não mudava o estado da tela de
    # Usuários ("Sem senha ainda", ou "falhou" com o motivo de um envio antigo).
    u = usuarios.criar("manual@teste.local")
    convites.reservar(u.id, "1")
    with db.write() as c:
        c.execute("UPDATE convites SET ultimo_erro = 'O Resend está fora do ar neste momento.' "
                  "WHERE usuario_id = ?", (u.id,))
    assert convites.estado(u.id)["estado"] == "falhou"
    _rodar(["convite", "manual@teste.local"])
    est = convites.estado(u.id)
    assert est["estado"] == "enviado" and est["ultimo_erro"] is None and est["enviado_em"]
    # conta nova pelo terminal também nasce "enviado", não "nenhum"
    _rodar(["convite", "nova-manual@teste.local"])
    assert convites.estado(usuarios.por_email("nova-manual@teste.local").id)["estado"] == "enviado"


def test_comandos_sugeridos_usam_o_python_do_venv():
    # Achado 15: "python" puro não existe em todo Mac, e o python3 do sistema
    # não tem hashlib.scrypt. As frases mandam o mesmo comando do README.
    import re as _re
    fontes = [cli, convites]
    from contas import rotas
    fontes.append(rotas)
    for mod in fontes:
        texto = open(mod.__file__, encoding="utf-8").read()
        soltos = _re.findall(r"(?<!bin/)python -m contas\.cli", texto)
        assert not soltos, (mod.__name__, soltos)
    assert cli._parser().prog == "./venv/bin/python -m contas.cli"


def test_python_sem_scrypt_explica_em_vez_de_estourar(monkeypatch):
    import hashlib
    monkeypatch.delattr(hashlib, "scrypt")
    msg = _falha(["listar"])
    assert "hashlib.scrypt" in msg and "./venv/bin/python -m contas.cli" in msg


def test_admin_convidado_sem_senha_aponta_definir_senha(monkeypatch, capsys):
    # Achado 16: convite --admin sem --enviar cria um admin sem senha; criar-admin
    # mandava para `promover`, que dizia "já é administrador" e não fazia nada.
    _rodar(["convite", "dono@teste.local", "--admin"])
    capsys.readouterr()
    assert usuarios.contar_admins() == 1 and usuarios.contar_admins_que_entram() == 0
    _stdin(monkeypatch, "senha-forte-do-dono-1\n")
    msg = _falha(["criar-admin", "dono@teste.local", "--senha-stdin"])
    assert "definir-senha dono@teste.local" in msg and "promover" not in msg
    _rodar(["promover", "dono@teste.local"])
    out = capsys.readouterr().out
    assert "não tem senha" in out and "definir-senha dono@teste.local" in out
    _rodar(["listar"])
    out = capsys.readouterr().out
    assert "senha" in out.splitlines()[0] and "convite pendente" in out
    _stdin(monkeypatch, "senha-forte-do-dono-1\n")
    _rodar(["definir-senha", "dono@teste.local", "--senha-stdin"])
    assert usuarios.contar_admins_que_entram() == 1


def test_link_recuperacao_enviar_incerto_nao_descarta_o_link(monkeypatch):
    # Achado 6, pela CLI: timeout depois de mandar + 409 da segunda tentativa.
    monkeypatch.setenv("RESEND_API_KEY", "re_chave_da_cli")
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    from contas import email_resend
    monkeypatch.setattr(email_resend, "_pausa", lambda s: None)
    corpos = []

    class R409:
        status_code = 409

        @staticmethod
        def json():
            return {"name": "concurrent_idempotent_requests",
                    "message": "another request in progress with the same idempotency key"}

    def post(url, json=None, **k):
        corpos.append(json)
        if len(corpos) == 1:
            raise requests.ReadTimeout("lento")
        return R409()
    monkeypatch.setattr(requests, "post", post)
    u = usuarios.criar("incerto-cli@teste.local", senha=SENHA)
    entregue = tokens.criar(u.id, "recuperacao")
    msg = _falha(["link-recuperacao", "incerto-cli@teste.local", "--enviar"])
    assert "NÃO confirmado" in msg
    novo = re.search(r"token=([A-Za-z0-9_\-]+)", corpos[0]["text"]).group(1)
    # o link do e-mail que pode ter chegado vale, e o anterior também
    assert tokens.redefinir_com_token(novo, "senha-nova-123456") == u.id


# ── rodada 3, achado 14: admin convidado sem senha não é "o outro admin" ───
def test_desativar_nao_tira_o_ultimo_admin_que_entra_mesmo_com_admin_convidado():
    c = usuarios.criar("c-entra@teste.local", is_admin=True, senha=SENHA)
    usuarios.criar("b-convidado@teste.local", is_admin=True)          # sem senha
    msg = _falha(["desativar", "c-entra@teste.local"])
    assert "único administrador" in msg
    assert usuarios.obter(c.id).ativo is True
    assert usuarios.contar_admins_que_entram() == 1


# ══ rodada 4 ══════════════════════════════════════════════════════════════
def _email_configurado(monkeypatch, public_url="https://mac.tailnet.ts.net"):
    monkeypatch.setenv("RESEND_API_KEY", "re_chave_da_cli")
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", public_url)
    from contas import email_resend
    monkeypatch.setattr(email_resend, "_pausa", lambda s: None)


# ── achado 5: convite --enviar incerto não diz "NÃO enviado" ───────────────
def test_convite_enviar_incerto_diz_nao_confirmado(monkeypatch):
    _email_configurado(monkeypatch)
    n = {"i": 0}

    def post(url, json=None, **k):
        n["i"] += 1
        raise requests.ReadTimeout("lento")
    monkeypatch.setattr(requests, "post", post)
    msg = _falha(["convite", "incerto-conv@teste.local", "--enviar"])
    assert msg.startswith("Envio NÃO confirmado") and "NÃO enviado" not in msg, msg
    u = usuarios.por_email("incerto-conv@teste.local")
    assert convites.estado(u.id)["estado"] == "enviado"


# ── achado 6: PUBLIC_URL que o porteiro recusa é avisado na CLI ────────────
def test_email_teste_e_convite_avisam_public_url_fora_do_porteiro(monkeypatch, capsys):
    _email_configurado(monkeypatch, "https://transcritor.minhaempresa.com")
    monkeypatch.delenv("WHISPER_ALLOWED_HOSTS", raising=False)

    class R200:
        status_code = 200

        @staticmethod
        def json():
            return {"id": "msg_1"}
    monkeypatch.setattr(requests, "post", lambda *a, **k: R200())
    _rodar(["email-teste", "eu@teste.local"])
    err = capsys.readouterr().err
    assert "WHISPER_ALLOWED_HOSTS=transcritor.minhaempresa.com" in err, err
    _rodar(["convite", "pessoa-url@teste.local"])
    assert "WHISPER_ALLOWED_HOSTS" in capsys.readouterr().err
    monkeypatch.setenv("WHISPER_ALLOWED_HOSTS", "transcritor.minhaempresa.com")
    _rodar(["email-teste", "eu@teste.local"])
    assert "WHISPER_ALLOWED_HOSTS" not in capsys.readouterr().err


# ── achado 15: definir-senha em conta desativada não manda para /login ──────
def test_definir_senha_em_conta_desativada_diz_para_ativar(monkeypatch, capsys):
    usuarios.criar("a-ativo@teste.local", is_admin=True, senha=SENHA)
    b = usuarios.criar("b-desat@teste.local", is_admin=True, senha=SENHA)
    usuarios.atualizar(b.id, ativo=False)
    capsys.readouterr()
    _stdin(monkeypatch, "outra-senha-forte-77\n")
    _rodar(["definir-senha", "b-desat@teste.local", "--senha-stdin"])
    out = capsys.readouterr().out
    assert "DESATIVADA" in out and "contas.cli ativar b-desat@teste.local" in out, out
    assert "Entre em" not in out


# ── achado 19: e-mail com metacaractere vai entre aspas no comando sugerido ─
def test_comandos_sugeridos_poem_o_email_entre_aspas(monkeypatch, tmp_path):
    import subprocess
    perigoso = "a@b.co;touch${x}pwn"
    assert usuarios.email_valido(usuarios.normaliza_email(perigoso))
    u = usuarios.criar(perigoso)
    usuarios.criar("dono-q@teste.local", is_admin=True, senha=SENHA)
    usuarios.atualizar(u.id, ativo=False)
    msg = _falha(["convite", perigoso])
    assert "'a@b.co;touch${x}pwn'" in msg, msg
    comando = msg[msg.index("./venv/bin/python"):]
    # colado no shell, o e-mail chega inteiro como argumento e nada roda
    r = subprocess.run(["/bin/sh", "-c", "printf '%s\\n' " + comando.split("contas.cli ", 1)[1]],
                       cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert r.stdout.strip().splitlines()[-1] == perigoso, r.stdout
    assert not (tmp_path / "pwn").exists()


def _trancar(email):
    from contas import acesso, config as _cfg, tentativas
    for _ in range(_cfg().login_max_tentativas):
        with pytest.raises(Exception):
            acesso.autenticar(email, "senha-errada-qualquer")
    assert tentativas.travado(email)


def test_definir_senha_pela_cli_solta_a_trava(monkeypatch):
    # Resgate pelo terminal: a pessoa trancada por senhas erradas entra com a
    # senha nova na hora, sem esperar os 15 minutos.
    from contas import acesso, tentativas
    _stdin(monkeypatch, SENHA + "\n")
    _rodar(["criar-admin", "trancado@teste.local", "--senha-stdin"])
    _trancar("trancado@teste.local")
    nova = "senha-nova-da-cli-456789"
    _stdin(monkeypatch, nova + "\n")
    _rodar(["definir-senha", "trancado@teste.local", "--senha-stdin"])
    assert not tentativas.travado("trancado@teste.local")
    assert acesso.autenticar("trancado@teste.local", nova).email == "trancado@teste.local"


def test_desligar_2fa_pela_cli_solta_a_trava():
    from contas import config as _cfg, tentativas, totp
    u = usuarios.criar("errou-codigos@teste.local")
    assert dois_fatores.confirmar(u.id, totp.codigo_atual(dois_fatores.iniciar(u.id)))
    for _ in range(_cfg().login_max_tentativas):
        tentativas.registrar_falha(u.email)
    assert tentativas.travado(u.email)
    _rodar(["desligar-2fa", u.email])
    assert not tentativas.travado(u.email)


# ── rodada 5: link-recuperacao não mata o convite de quem não tem senha ────
@pytest.mark.parametrize("enviar", [False, True])
def test_link_recuperacao_de_convidado_manda_para_o_convite(monkeypatch, enviar):
    monkeypatch.setenv("RESEND_API_KEY", "re_chave_da_cli")
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    monkeypatch.setattr(requests, "post", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("não devia mandar e-mail")))
    u = usuarios.criar("convidado-cli@teste.local")
    convite = tokens.criar(u.id, "convite")
    msg = _falha(["link-recuperacao", "convidado-cli@teste.local"] + (["--enviar"] if enviar else []))
    assert "contas.cli convite" in msg
    assert tokens.contar_links_vivos(u.id, "convite") == 1          # o convite segue vivo
    assert tokens.contar_links_vivos(u.id, "recuperacao") == 0
    assert tokens.redefinir_com_token(convite, "senha-nova-123456") == u.id


def test_desativar_admin_pela_cli_revoga_as_chaves_de_api_dele(monkeypatch):
    """Revisão (Bearer, D1): a CLI é o caminho de resgate; desativar por ela também revoga."""
    import apikeys
    a = usuarios.criar("cli-chaves@teste.local", senha=SENHA, is_admin=True)
    usuarios.criar("outro-admin-cli@teste.local", senha=SENHA, is_admin=True)
    _r, chave = apikeys.create_key("do admin", created_by=a.id)
    _r2, outra = apikeys.create_key("de ninguém")
    # a CLI roda num processo SEM o app: o registro feito pelo whisper-app em outro teste
    # não pode valer aqui — quem registra é a própria CLI (mutação M04, volta 2)
    monkeypatch.setitem(usuarios._CHAVES_API, "contar", None)
    monkeypatch.setitem(usuarios._CHAVES_API, "revogar", None)
    _rodar(["desativar", "cli-chaves@teste.local"])
    assert apikeys.verify(chave) is None and apikeys.verify(outra) is not None
