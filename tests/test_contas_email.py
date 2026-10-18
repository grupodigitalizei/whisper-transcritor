"""contas.email_resend (envio pela API do Resend) e contas.email_modelos.

Sem rede: `requests.post` é trocado por um dublê que grava a chamada, e
qualquer outra saída por `requests` estoura. As regras que importam:
  - enviar NUNCA levanta (e-mail é efeito colateral; não derruba o fluxo);
  - a nova tentativa usa a MESMA Idempotency-Key (se o 1º pedido chegou e a
    resposta se perdeu, o Resend não manda o e-mail duas vezes);
  - 4xx não repete; 5xx, 429 de ritmo, timeout e erro de conexão repetem uma vez;
  - nada que seja passe de conta (link, token) nem a chave da API vai para log.
"""
import os
import sys

import pytest
import requests

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import email_modelos, email_resend  # noqa: E402

CHAVE = "re_chave_secreta_do_teste_123"
TOKEN = "TOKEN-SECRETO-do-link-abc987"
LINK = f"https://mac.tailnet.ts.net/redefinir-senha?token={TOKEN}"
PARA = "joaquim.destino@dominio.org"


class _Resp:
    def __init__(self, status, corpo=None):
        self.status_code = status
        self._corpo = corpo
        self.text = "" if corpo is None else str(corpo)

    def json(self):
        if self._corpo is None:
            raise ValueError("sem json")
        return self._corpo


class Duble:
    """Troca requests.post: devolve as respostas da fila (ou levanta, se for exceção)."""

    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.chamadas = []

    def __call__(self, url, *a, **k):
        self.chamadas.append({"url": url, **k})
        r = self.respostas.pop(0) if self.respostas else _Resp(200, {"id": "msg_x"})
        if isinstance(r, BaseException):
            raise r
        return r


@pytest.fixture(autouse=True)
def _sem_rede(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede real em teste")
    monkeypatch.setattr(requests.Session, "send", boom)
    monkeypatch.setattr(requests, "post", boom)
    monkeypatch.setattr(email_resend, "_pausa", lambda s: None)
    for v in ("RESEND_API_KEY", "EMAIL_FROM", "EMAIL_REPLY_TO", "PUBLIC_URL", "RESEND_TIMEOUT_S"):
        monkeypatch.delenv(v, raising=False)


@pytest.fixture
def configurado(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", CHAVE)
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    return monkeypatch


def _duble(monkeypatch, *respostas):
    d = Duble(*respostas)
    monkeypatch.setattr(requests, "post", d)
    return d


def _enviar(**kw):
    return email_resend.enviar(PARA, "Assunto", f"<a href='{LINK}'>link</a>", f"Link: {LINK}", **kw)


# ── configurado() ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("faltando", ["RESEND_API_KEY", "EMAIL_FROM", "PUBLIC_URL"])
def test_configurado_exige_os_tres(configurado, faltando):
    assert email_resend.configurado() is True
    configurado.delenv(faltando)
    assert email_resend.configurado() is False


@pytest.mark.parametrize("url", ["ftp://mac.ts.net", "mac.ts.net", "javascript:alert(1)", "https://"])
def test_public_url_precisa_ser_http(configurado, url):
    configurado.setenv("PUBLIC_URL", url)
    assert email_resend.configurado() is False


def test_sem_configuracao_nao_chama_a_rede(monkeypatch):
    d = _duble(monkeypatch)
    r = _enviar()
    assert r.ok is False and r.motivo == email_resend.NAO_CONFIGURADO
    assert d.chamadas == []


# ── enviar ────────────────────────────────────────────────────────────────
def test_sucesso_monta_o_pedido_certo(configurado, monkeypatch):
    configurado.setenv("EMAIL_REPLY_TO", "suporte@dominio.org")
    d = _duble(monkeypatch, _Resp(200, {"id": "msg_123"}))
    r = _enviar(chave_idempotencia="chave-fixa-1", tags=[{"name": "tipo", "value": "teste"}])
    assert r.ok is True and r.id == "msg_123" and r.motivo is None
    assert len(d.chamadas) == 1
    c = d.chamadas[0]
    assert c["url"] == email_resend.URL == "https://api.resend.com/emails"
    h = c["headers"]
    assert h["Authorization"] == f"Bearer {CHAVE}"
    assert h["Idempotency-Key"] == "chave-fixa-1"
    assert h["User-Agent"] == email_resend.USER_AGENT
    assert c.get("timeout")
    corpo = c["json"]
    assert corpo["to"] == [PARA] and corpo["subject"] == "Assunto"
    assert corpo["from"] == "Transcritor <nao-responda@dominio.org>"
    assert corpo.get("reply_to") in ("suporte@dominio.org", ["suporte@dominio.org"])
    assert LINK in corpo["html"] and LINK in corpo["text"]


def test_4xx_nao_repete(configurado, monkeypatch):
    d = _duble(monkeypatch, _Resp(422, {"name": "validation_error", "message": "x"}))
    r = _enviar()
    assert r.ok is False and r.motivo
    assert len(d.chamadas) == 1


def test_5xx_repete_uma_vez_com_a_mesma_chave(configurado, monkeypatch):
    d = _duble(monkeypatch, _Resp(503, None), _Resp(200, {"id": "msg_2"}))
    r = _enviar()
    assert r.ok is True and r.id == "msg_2"
    assert len(d.chamadas) == 2
    k1, k2 = (c["headers"]["Idempotency-Key"] for c in d.chamadas)
    assert k1 and k1 == k2


def test_5xx_duas_vezes_desiste_sem_terceira(configurado, monkeypatch):
    d = _duble(monkeypatch, _Resp(500, None), _Resp(502, "<html>proxy</html>"), _Resp(200, {"id": "nunca"}))
    r = _enviar()
    assert r.ok is False and r.motivo
    assert len(d.chamadas) == 2


def test_429_de_ritmo_repete_cota_esgotada_nao(configurado, monkeypatch):
    d = _duble(monkeypatch, _Resp(429, {"name": "rate_limit_exceeded"}), _Resp(200, {"id": "ok"}))
    assert _enviar().ok is True and len(d.chamadas) == 2
    d = _duble(monkeypatch, _Resp(429, {"name": "daily_quota_exceeded"}), _Resp(200, {"id": "ok"}))
    assert _enviar().ok is False and len(d.chamadas) == 1


def test_timeout_repete_com_a_mesma_chave_e_nao_levanta(configurado, monkeypatch):
    d = _duble(monkeypatch, requests.Timeout("lento"), requests.Timeout("lento"))
    r = _enviar()
    assert r.ok is False and r.motivo
    assert len(d.chamadas) == 2
    assert d.chamadas[0]["headers"]["Idempotency-Key"] == d.chamadas[1]["headers"]["Idempotency-Key"]


def test_erro_de_conexao_repete(configurado, monkeypatch):
    d = _duble(monkeypatch, requests.ConnectionError("caiu"), _Resp(200, {"id": "volta"}))
    assert _enviar().ok is True and len(d.chamadas) == 2


def test_excecao_qualquer_nunca_levanta(configurado, monkeypatch):
    d = _duble(monkeypatch, RuntimeError(f"explodiu com {LINK}"))
    r = _enviar()
    assert r.ok is False and LINK not in (r.motivo or "")
    assert len(d.chamadas) == 1


def test_chave_de_idempotencia_gerada_quando_nao_vem(configurado, monkeypatch):
    d = _duble(monkeypatch, _Resp(200, {"id": "a"}), _Resp(200, {"id": "b"}))
    _enviar()
    _enviar()
    k1, k2 = (c["headers"]["Idempotency-Key"] for c in d.chamadas)
    assert k1 and k2 and k1 != k2 and len(k1) <= 256


# ── logs ──────────────────────────────────────────────────────────────────
def test_logs_sem_link_token_chave_nem_destino_inteiro(configurado, monkeypatch, caplog):
    caplog.set_level("DEBUG")
    _duble(monkeypatch, _Resp(200, {"id": "msg_ok"}))
    _enviar()
    _duble(monkeypatch, _Resp(500, {"message": f"erro citando {PARA} e {LINK}"}), _Resp(422, None))
    _enviar()
    _duble(monkeypatch, requests.Timeout(LINK), requests.ConnectionError(LINK))
    _enviar()
    _duble(monkeypatch, RuntimeError(LINK))
    _enviar()
    texto = caplog.text
    assert TOKEN not in texto and LINK not in texto
    assert CHAVE not in texto
    assert PARA not in texto
    assert email_resend.mascarar(PARA) in texto or not texto


def test_motivo_nao_copia_a_mensagem_do_resend(configurado, monkeypatch):
    # O motivo vai para a auditoria (imutável); a mensagem do Resend pode citar
    # o destinatário.
    _duble(monkeypatch, _Resp(403, {"name": "validation_error", "message": f"{PARA} not allowed {LINK}"}))
    r = _enviar()
    assert PARA not in r.motivo and LINK not in r.motivo


# ── utilitários ───────────────────────────────────────────────────────────
def test_mascarar():
    assert email_resend.mascarar("joao@dominio.org") == "j***@dominio.org"
    assert "@" not in email_resend.mascarar("sem-arroba") or email_resend.mascarar("sem-arroba") == "***"
    assert email_resend.mascarar("") == "***"


def test_remetente_sanitiza_o_nome(configurado):
    configurado.setenv("EMAIL_FROM", 'Trans"cri<tor>, ; \r\nBcc: x <envio@dominio.org>')
    r = email_resend.remetente()
    assert r.endswith("<envio@dominio.org>")
    assert "\r" not in r and "\n" not in r and '"' not in r.split("<")[0]
    configurado.setenv("EMAIL_FROM", "so-endereco@dominio.org")
    assert email_resend.remetente() == "so-endereco@dominio.org"


def test_nome_remetente_seguro():
    assert email_resend.nome_remetente_seguro('A"B<C>D,E;F\r\nG') == "ABCDEFG"
    assert len(email_resend.nome_remetente_seguro("x" * 500)) <= 78


# ── modelos ───────────────────────────────────────────────────────────────
NOME_RUIM = "<script>alert(1)</script> Ana\n\r  Bcc: x"


def _sem_quebra(assunto):
    assert "\n" not in assunto and "\r" not in assunto


def test_recuperacao_escapa_o_nome_e_leva_o_link():
    assunto, html, texto = email_modelos.recuperacao_de_senha(NOME_RUIM, LINK, 30)
    _sem_quebra(assunto)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert LINK in texto
    assert TOKEN in html
    assert "30 minutos" in texto
    # nome colapsado em uma linha: sem a quebra no meio
    assert "Ana Bcc: x" in texto or "Ana Bcc: x" in html
    assert email_modelos.SISTEMA == "Transcritor" and "Transcritor" in assunto


def test_convite_escapa_quem_convidou_e_avisa_2fa():
    link = LINK + "&convite=1"
    assunto, html, texto = email_modelos.convite(NOME_RUIM, "<b>Chefe</b>\nMalvado", link, 72, exige_2fa=True)
    _sem_quebra(assunto)
    assert "<script>" not in html and "<b>Chefe</b>" not in html
    assert "&lt;b&gt;Chefe&lt;/b&gt;" in html
    assert link in texto
    assert "&amp;convite=1" in html or "&convite=1" in html
    assert "72 horas" in texto
    assert "duas etapas" in texto
    _a, _h, sem_2fa = email_modelos.convite("Ana", "", link, 72)
    assert "duas etapas" not in sem_2fa


def test_teste_de_configuracao_sem_link():
    assunto, html, texto = email_modelos.teste_de_configuracao()
    _sem_quebra(assunto)
    assert "token=" not in html and "token=" not in texto
    assert "Transcritor" in assunto
