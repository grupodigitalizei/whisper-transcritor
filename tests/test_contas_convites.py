"""contas.convites: convite por e-mail (com teto por hora) e o envio da
recuperação de senha em segundo plano.

O teto existe para o botão "reenviar convite" não virar canhão de e-mail. O
pedido barrado não conta (senão quem insiste nunca sai do teto); o envio que
FALHA conta (a tentativa saiu do servidor e pode ter chegado).
"""
import os
import re
import sys
import time

import pytest
import requests

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import auditoria, convites, db, email_resend, tokens, usuarios  # noqa: E402

CHAVE = "re_chave_secreta_convites"
_DISPARAR_REAL = convites.disparar      # guardado antes do autouse trocar por chamada direta


class _Resp:
    def __init__(self, status, corpo=None):
        self.status_code = status
        self._corpo = corpo

    def json(self):
        if self._corpo is None:
            raise ValueError
        return self._corpo


class Correio:
    """Dublê de requests.post que guarda os e-mails e devolve o status pedido."""

    def __init__(self, status=200):
        self.status = status
        self.enviados = []

    def __call__(self, url, *a, json=None, **k):
        self.enviados.append(json)
        if self.status == 200:
            return _Resp(200, {"id": f"msg_{len(self.enviados)}"})
        return _Resp(self.status, {"name": "validation_error", "message": "recusado"})

    def tokens(self):
        """Tokens dos links que saíram nos e-mails (o teste usa para aceitar)."""
        achados = []
        for e in self.enviados:
            achados += re.findall(r"token=([A-Za-z0-9_\-]+)", e.get("text", "") or "")
        return achados


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede real em teste")
    monkeypatch.setattr(requests.Session, "send", boom)
    monkeypatch.setattr(requests, "post", boom)
    monkeypatch.setattr(email_resend, "_pausa", lambda s: None)
    monkeypatch.setattr(convites, "disparar", lambda tarefa: tarefa())
    for v in ("RESEND_API_KEY", "EMAIL_FROM", "EMAIL_REPLY_TO", "PUBLIC_URL", "WHISPER_CONVITE_HORAS"):
        monkeypatch.delenv(v, raising=False)


@pytest.fixture
def correio(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", CHAVE)
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    c = Correio()
    monkeypatch.setattr(requests, "post", c)
    return c


@pytest.fixture
def relogio(monkeypatch):
    estado = {"t": time.time()}
    monkeypatch.setattr(db, "agora", lambda: estado["t"])

    class R:
        t0 = estado["t"]

        def ir(self, s):
            estado["t"] = self.t0 + s
    return R()


def _convidado(email="convidado@teste.local", nome="Pessoa Convidada"):
    return usuarios.criar(email, nome)


def _n_tokens():
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0]


# ── teto por hora (reservar) ─────────────────────────────────────────────
def test_teto_de_3_por_hora_e_barrado_nao_conta(relogio):
    u = _convidado()
    assert convites.LIMITE_POR_HORA == 3
    for minuto in (0, 10, 20):
        relogio.ir(minuto * 60)
        assert convites.reservar(u.id, "1") is True
    relogio.ir(50 * 60)
    assert convites.reservar(u.id, "1") is False         # barrado
    # no minuto 61 o envio do minuto 0 saiu da janela: abre UMA vaga. Se o
    # barrado do minuto 50 tivesse contado, continuaria cheio.
    relogio.ir(61 * 60)
    assert convites.reservar(u.id, "1") is True
    assert convites.reservar(u.id, "1") is False


def test_teto_e_por_pessoa(relogio):
    a, b = _convidado("a@teste.local"), _convidado("b@teste.local")
    for _ in range(3):
        assert convites.reservar(a.id, None)
    assert convites.reservar(a.id, None) is False
    assert convites.reservar(b.id, None) is True


# ── enviar ────────────────────────────────────────────────────────────────
def test_sem_configuracao_nao_cria_token_nem_chama_a_rede():
    u = _convidado()
    assert convites.configurado() is False
    r = convites.enviar(u, por="1", por_nome="Admin")
    assert r.ok is False and r.barrado is False
    assert r.mensagem == convites.NAO_CONFIGURADO
    assert "python -m contas.cli convite" in convites.NAO_CONFIGURADO
    assert _n_tokens() == 0
    assert convites.estado(u.id)["estado"] == "nenhum"


def test_envio_com_sucesso(correio):
    u = _convidado()
    r = convites.enviar(u, por="1", por_nome="Admin Chefe")
    assert r.ok is True and r.barrado is False and r.id == "msg_1"
    assert len(correio.enviados) == 1
    e = correio.enviados[0]
    assert e["to"] == [u.email]
    tok = correio.tokens()
    assert len(tok) == 1
    # o link é de convite e aponta para a PUBLIC_URL
    assert f"https://mac.tailnet.ts.net/redefinir-senha?token={tok[0]}" in e["text"]
    assert "convite=1" in e["text"]
    with db.read() as c:
        assert c.execute("SELECT tipo FROM tokens_senha").fetchone()[0] == "convite"
    st = convites.estado(u.id)
    assert st["estado"] == "enviado" and st["tentativas"] == 1 and st["enviado_em"]
    assert st["ultimo_erro"] is None
    assert any(i["texto"] == f"Enviou convite para {u.email}" for i in auditoria.listar())


def test_mensagem_e_auditoria_nunca_levam_o_link(correio, caplog):
    caplog.set_level("DEBUG")
    u = _convidado()
    r = convites.enviar(u, por="1", por_nome="Admin")
    tok = correio.tokens()[0]
    assert tok not in r.mensagem
    assert tok not in repr(auditoria.listar())
    assert tok not in caplog.text
    assert tok not in repr(convites.estado(u.id))


def test_falha_conta_no_teto_e_vira_estado_falhou(correio):
    correio.status = 422
    u = _convidado()
    for _ in range(3):
        r = convites.enviar(u, por="1")
        assert r.ok is False and r.barrado is False and r.mensagem
    st = convites.estado(u.id)
    assert st["estado"] == "falhou" and st["ultimo_erro"] and st["tentativas"] == 3
    # 3 falhas = teto cheio
    r = convites.enviar(u, por="1")
    assert r.barrado is True and r.ok is False
    assert r.mensagem == convites.TETO.format(n=3)
    assert len(correio.enviados) == 3                    # o barrado nem tenta
    assert any(i["texto"].startswith(f"Convite para {u.email} não saiu:") for i in auditoria.listar())


def test_falha_depois_sucesso_limpa_o_erro(correio):
    u = _convidado()
    correio.status = 500
    convites.enviar(u)
    assert convites.estado(u.id)["estado"] == "falhou"
    correio.status = 200
    assert convites.enviar(u).ok is True
    st = convites.estado(u.id)
    assert st["estado"] == "enviado" and st["ultimo_erro"] is None


def test_reenviar_mata_o_link_anterior(correio):
    u = _convidado()
    convites.enviar(u)
    convites.enviar(u)
    primeiro, segundo = correio.tokens()
    assert tokens.redefinir_com_token(primeiro, "senha-do-convidado-1") is None
    assert tokens.redefinir_com_token(segundo, "senha-do-convidado-1") == u.id


# ── estados ───────────────────────────────────────────────────────────────
def test_estados_nenhum_enviado_expirado_aceito(correio, relogio):
    u = _convidado()
    assert convites.estado(u.id)["estado"] == "nenhum"
    convites.enviar(u)
    assert convites.estado(u.id)["estado"] == "enviado"
    relogio.ir(73 * 3600)                               # convite_horas = 72
    assert convites.estado(u.id)["estado"] == "expirado"
    # reenviou e a pessoa aceitou: "aceito" vence tudo, calculado na leitura
    convites.enviar(u)
    tok = correio.tokens()[-1]
    assert tokens.redefinir_com_token(tok, "senha-do-convidado-1") == u.id
    assert convites.estado(u.id)["estado"] == "aceito"
    relogio.ir(500 * 3600)
    assert convites.estado(u.id)["estado"] == "aceito"


def test_estado_tem_os_campos_do_contrato():
    u = _convidado()
    assert set(convites.estado(u.id)) >= {"estado", "enviado_em", "tentativas", "ultimo_erro"}


def test_estados_em_lote(correio):
    a, b = _convidado("l1@teste.local"), _convidado("l2@teste.local")
    convites.enviar(a)
    st = convites.estados([a.id, b.id])
    assert st[a.id]["estado"] == "enviado" and st[b.id]["estado"] == "nenhum"
    assert convites.estados([]) == {}


# ── recuperação em segundo plano ─────────────────────────────────────────
def test_enviar_recuperacao_cria_token_e_manda_o_email(correio):
    u = usuarios.criar("rec@teste.local", "Rec", senha="senha-antiga-123")
    convites.enviar_recuperacao(u)
    assert len(correio.enviados) == 1
    tok = correio.tokens()[0]
    with db.read() as c:
        assert c.execute("SELECT tipo FROM tokens_senha").fetchone()[0] == "recuperacao"
    assert "convite=1" not in correio.enviados[0]["text"]
    assert tokens.redefinir_com_token(tok, "senha-nova-12345") == u.id


def test_enviar_recuperacao_nunca_levanta(correio, monkeypatch):
    def quebra(*a, **k):
        raise RuntimeError("falhou no meio")
    monkeypatch.setattr(requests, "post", quebra)
    u = usuarios.criar("rec2@teste.local")
    convites.enviar_recuperacao(u)          # não pode levantar: roda fora da requisição


def test_enviar_nunca_levanta(correio, monkeypatch):
    def quebra(*a, **k):
        raise RuntimeError("falhou no meio")
    monkeypatch.setattr(requests, "post", quebra)
    r = convites.enviar(_convidado())
    assert r.ok is False


def test_disparar_roda_a_tarefa_em_thread():
    # disparar real (sem o dublê do autouse): roda fora da requisição, em thread
    # daemon — a resposta do "esqueci" não espera o envio (tempo não vira oráculo).
    import threading
    feito = threading.Event()
    quem = []

    def tarefa():
        quem.append(threading.current_thread())
        feito.set()
    _DISPARAR_REAL(tarefa)
    assert feito.wait(5)
    assert quem[0] is not threading.current_thread() and quem[0].daemon


# ── link novo só mata os anteriores se o e-mail sair (revisão, achado 14) ──
def _vivos(uid):
    with db.read() as c:
        return c.execute("SELECT tipo FROM tokens_senha WHERE usuario_id = ? AND usado_em IS NULL",
                         (uid,)).fetchall()


def test_reenvio_com_resend_falhando_nao_mata_o_convite_que_ja_estava_na_caixa(correio):
    u = _convidado()
    assert convites.enviar(u).ok is True
    (bom,) = correio.tokens()
    correio.status = 401                                  # chave inválida, cota, 5xx…
    r = convites.enviar(u)
    assert r.ok is False and "Nada foi perdido" in r.mensagem
    # O token gerado para o e-mail que não saiu morreu; o que a pessoa tem vale.
    assert [t["tipo"] for t in _vivos(u.id)] == ["convite"]
    assert tokens.redefinir_com_token(bom, "senha-do-convidado-1") == u.id


def test_recuperacao_que_nao_sai_nao_mata_o_link_entregue_a_mao(correio):
    # O admin gerou o link no terminal e entregou; um anônimo pede "esqueci"
    # para o mesmo e-mail com o Resend fora do ar: o link entregue continua.
    u = usuarios.criar("comsenha@teste.local", "Com Senha", senha="senha-antiga-1234")
    entregue = tokens.criar(u.id, "recuperacao")
    correio.status = 500
    convites.enviar_recuperacao(u)
    assert len(correio.enviados) >= 1
    assert tokens.redefinir_com_token(entregue, "senha-nova-12345") == u.id


def test_recuperacao_que_sai_nao_mata_o_link_anterior_mas_usar_um_mata_o_outro(correio):
    # Rodada 3, achado 6: a recuperação é pedida por qualquer anônimo pelo
    # "esqueci"; mesmo saindo, ela não derruba o link que o admin gerou na CLI
    # e entregou à mão. Usado qualquer um, os outros morrem.
    u = usuarios.criar("comsenha2@teste.local", "Com Senha", senha="senha-antiga-1234")
    antigo = tokens.criar(u.id, "recuperacao")
    convites.enviar_recuperacao(u)
    (novo,) = correio.tokens()
    assert tokens.redefinir_com_token(antigo, "senha-nova-12345") == u.id
    assert tokens.redefinir_com_token(novo, "senha-nova-67890") is None


def test_redefinir_mata_qualquer_outro_link_pendente(correio):
    # Durante o envio dois links podem valer (o novo nasce sem matar os
    # outros); usado um deles, o outro não pode trocar a senha de novo.
    u = _convidado()
    a = tokens.criar(u.id, "convite", invalidar_anteriores=False)
    b = tokens.criar(u.id, "convite", invalidar_anteriores=False)
    assert tokens.redefinir_com_token(a, "senha-do-convidado-1") == u.id
    assert tokens.redefinir_com_token(b, "senha-do-convidado-2") is None


# ── rodada 5: desativar no meio de um envio ──────────────────────────────
class _CorreioQueDesativa(Correio):
    """Dublê do Resend que, durante o envio, deixa outro admin desativar a conta."""

    def __init__(self, usuario_id):
        super().__init__()
        self.usuario_id = usuario_id

    def __call__(self, url, *a, json=None, **k):
        usuarios.atualizar(self.usuario_id, ativo=False)
        return super().__call__(url, *a, json=json, **k)


def test_desativar_durante_o_envio_do_convite_nao_deixa_enviado_com_link_morto(correio, monkeypatch):
    u = _convidado()
    duble = _CorreioQueDesativa(u.id)
    monkeypatch.setattr(requests, "post", duble)
    envio = convites.enviar(u, por="1", por_nome="Admin")
    assert len(duble.enviados) == 1                       # o e-mail saiu...
    assert envio.ok is False and "desativada" in envio.mensagem
    usuarios.atualizar(u.id, ativo=True)
    # ...mas a tela não diz "enviado" de um link que responde "inválido"
    assert convites.estado(u.id)["estado"] == "nenhum"
    assert tokens.redefinir_com_token(duble.tokens()[0], "senha-nova-do-teste-9") is None
    frases = [i["texto"] for i in auditoria.listar()]
    assert not any(f.startswith("Enviou convite") for f in frases), frases
    assert any("link já não vale" in f for f in frases), frases


def test_conta_desativada_antes_do_token_nao_ganha_link_nem_email(correio, monkeypatch):
    # A rota conferiu `ativo`, e a desativação caiu antes do token: nenhum link
    # nasce (antes nascia DEPOIS da limpeza do desativar e valia na reativação).
    u = usuarios.criar("rec-desat@teste.local", senha="senha-antiga-do-teste-1")
    usuarios.atualizar(u.id, ativo=False)
    convites.enviar_recuperacao(u)                        # `u` em memória ainda diz ativo
    assert correio.enviados == []
    assert _n_tokens() == 0
    usuarios.atualizar(u.id, ativo=True)
    assert tokens.contar_links_vivos(u.id, "recuperacao") == 0
    envio = convites.enviar(usuarios.criar("conv-desat@teste.local"), por="1")
    assert envio.ok is True                               # o caminho normal segue igual


def test_timeout_seguido_de_chave_recusada_nao_fica_enviado_nem_deixa_link_vivo(correio, monkeypatch):
    # 1ª tentativa: timeout (pode ter saído). 2ª, com a mesma Idempotency-Key:
    # 401. Se a 1ª tivesse saído, o Resend devolveria o 200 dela; recusou, então
    # nada saiu. O convite não pode aparecer como "Enviado" nem o link ficar vivo.
    fila = [requests.Timeout("lento"), _Resp(401, {"name": "invalid_api_key", "message": "x"})]

    def duble(url, *a, json=None, **k):
        r = fila.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r
    monkeypatch.setattr(requests, "post", duble)
    u = _convidado()
    r = convites.enviar(u, por="terminal")
    assert r.ok is False and r.incerto is False
    assert "pode ter saído" not in r.mensagem
    assert convites.estado(u.id)["estado"] == "falhou"
    assert tokens.contar_links_vivos(u.id, "convite") == 0


# ── rodada 5: link morto no envio não é sempre "conta desativada" ──────────
def test_envio_concorrente_que_volta_primeiro_nao_vira_conta_desativada(correio, monkeypatch):
    u = _convidado("conv-corrida@teste.local")
    dentro = []

    def duble(url, *a, json=None, **k):
        if not dentro:
            dentro.append(1)
            # o 2º envio sai e volta INTEIRO enquanto o 1º está no ar
            assert convites.enviar(u, por="1", por_nome="Admin").ok is True
        return correio(url, *a, json=json, **k)
    monkeypatch.setattr(requests, "post", duble)
    envio = convites.enviar(u, por="1", por_nome="Admin")
    assert envio.ok is True and "desativada" not in envio.mensagem, envio
    assert usuarios.obter(u.id).ativo is True
    assert convites.estado(u.id)["estado"] == "enviado"
    frases = [i["texto"] for i in auditoria.listar()]
    assert not any("desativada" in f for f in frases), frases
    # o link que vale é o do e-mail que voltou primeiro (o 2º)
    assert tokens.contar_links_vivos(u.id, "convite") == 1


def test_pessoa_que_aceita_o_convite_anterior_durante_o_envio(correio, monkeypatch):
    u = _convidado("conv-aceita@teste.local")
    anterior = tokens.criar(u.id, "convite")              # entregue à mão antes

    def duble(url, *a, json=None, **k):
        tokens.redefinir_com_token(anterior, "senha-nova-do-teste-9")
        return correio(url, *a, json=json, **k)
    monkeypatch.setattr(requests, "post", duble)
    envio = convites.enviar(u, por="1", por_nome="Admin")
    assert envio.ok is True and "criou a senha" in envio.mensagem, envio
    assert "reative" not in envio.mensagem.lower() and "reenvie" not in envio.mensagem.lower()
    frases = [i["texto"] for i in auditoria.listar()]
    assert not any("desativada" in f for f in frases), frases
