"""Uso das IAs (usage), aviso de limite e envio de e-mail (mailer) — sem rede, sem SMTP real."""
import smtplib
import socket
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from carousel import aiconfig, mailer, store, usage  # noqa: E402

AGORA = datetime(2026, 10, 9, 15, 0).timestamp()          # sexta-feira, 9/10/2026
DIA = 86400


@pytest.fixture(autouse=True)
def _ambiente(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    for v in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_TLS"):
        monkeypatch.delenv(v, raising=False)
    store.set_base_dir(tmp_path / "carousels")
    yield
    store.set_base_dir(None)


def rec(user="admin", ai="text", feature="Gerar carrossel", units=1000, ok=True, quando=AGORA,
        provider=None):
    prov = provider or {"text": "anthropic", "image": "gamma", "transcribe": "internal"}[ai]
    return usage.record(user, ai, feature, prov, "m", units, ok, error=None if ok else "falhou",
                        carousel_id="abc", now=quando)


# ── custo ──────────────────────────────────────────────────────────────────
def test_custo_por_tipo_com_preco_vigente():
    assert rec(units=2_000_000)["cost"] == pytest.approx(110.0)          # 55/1M tokens
    assert rec(ai="image", units=3, feature="Fotos na criação")["cost"] == pytest.approx(0.60)
    assert rec(ai="transcribe", units=10, feature="Transcrição de vídeo/áudio")["cost"] == 0
    assert rec(ai="transcribe", units=10, provider="deepgram")["cost"] == pytest.approx(0.25)  # preço do catálogo
    aiconfig.save({"image": {"price": 1}})
    assert rec(ai="image", units=2)["cost"] == 2


def test_falha_nao_conta_nem_custa():
    ev = rec(ok=False, units=5000)
    assert ev["ok"] is False and ev["units"] == 0 and ev["cost"] == 0 and ev["error"] == "falhou"
    r = usage.report(7, now=AGORA)
    assert r["totals"]["total"] == 0 and r["people"] == []


def test_evento_tem_campos_do_contrato():
    ev = rec()
    assert set(ev) == {"id", "at", "user", "carousel_id", "ai", "feature", "provider", "model", "units",
                       "cost", "ok", "error"}
    assert usage.load_events() == [ev]


# ── relatório ──────────────────────────────────────────────────────────────
def test_series_7_30_90_do_mais_antigo_ao_mais_recente():
    r7 = usage.report(7, now=AGORA)
    assert r7["range"] == {"from": "2026-10-03", "to": "2026-10-09", "days": 7, "bucket": "day"}
    assert [s["key"] for s in r7["series"]][0] == "2026-10-03" and r7["series"][-1]["label"] == "sex 9"
    assert len(r7["series"]) == 7 and all(s["total"] == 0 for s in r7["series"])
    r30 = usage.report(30, now=AGORA)
    assert len(r30["series"]) == 30 and r30["series"][-1]["label"] == "09/10"
    r90 = usage.report(90, now=AGORA)
    assert r90["range"]["bucket"] == "week"
    chaves = [s["key"] for s in r90["series"]]
    assert chaves == sorted(chaves) and all(datetime.fromisoformat(k).weekday() == 0 for k in chaves)
    assert chaves[-1] == "2026-10-05" and len(chaves) in (13, 14)
    with pytest.raises(ValueError):
        usage.report(15, now=AGORA)


def test_filtros_aplicados_igual_em_cards_serie_totais_e_pessoas():
    rec(user="admin", units=1000)
    rec(user="public", units=3000, quando=AGORA - DIA)
    rec(user="public", ai="image", units=1, feature="Gerar imagem no editor", quando=AGORA - 2 * DIA)
    rec(user="public", ai="transcribe", units=4, feature="Transcrição de vídeo/áudio")
    rec(user="admin", units=999, quando=AGORA - 40 * DIA)                 # fora de 30 dias
    for filtros in ({}, {"user": "public"}, {"ai": "text"}, {"feature": "Gerar imagem no editor"},
                    {"user": "admin", "ai": "image"}):
        r = usage.report(30, now=AGORA, **filtros)
        serie = {k: sum(s[k] for s in r["series"]) for k in ("text", "image", "transcribe", "total")}
        cards = {k: r["cards"][k]["uses"] for k in ("text", "image", "transcribe")}
        pessoas = {k: sum(p[k] for p in r["people"]) for k in ("text", "image", "transcribe", "total")}
        assert serie == {**cards, "total": sum(cards.values())} == {k: r["totals"][k] for k in serie} == pessoas
        assert round(sum(s["cost"] for s in r["series"]), 4) == r["totals"]["cost"]
    r = usage.report(30, now=AGORA)
    assert r["totals"]["total"] == 4 and r["cards"]["text"]["units"] == 4000
    assert r["people"][0] == {"user": "public", "label": "Equipe", "text": 1, "image": 1, "transcribe": 1,
                              "total": 3, "cost": r["people"][0]["cost"]}
    assert r["people"][1]["label"] == "Administrador"
    assert r["users"][:2] == [{"id": "admin", "label": "Administrador"}, {"id": "public", "label": "Equipe"}]
    assert r["cards"]["transcribe"]["free"] is True and r["cards"]["text"]["provider_label"] == "Anthropic (Claude)"
    assert "Fotos na criação" in r["features"]["image"]
    assert usage.report(90, now=AGORA)["totals"]["total"] == 5


def test_budget_do_mes_nao_filtrado():
    rec(units=2_000_000)                                                  # R$ 110
    rec(units=1_000_000, quando=datetime(2026, 9, 30, 12).timestamp())    # mês passado
    r = usage.report(7, user="public", now=AGORA)
    assert r["totals"]["total"] == 0
    b = r["budget"]
    assert b["month"] == "2026-10" and b["month_label"] == "outubro de 2026"
    assert b["spent"] == pytest.approx(110) and b["limit"] == 300 and b["pct"] == pytest.approx(36.7)
    assert b["alert_at_pct"] == 80 and b["alert_value"] == 240


# ── limite e e-mail ────────────────────────────────────────────────────────
class SMTPFalso:
    enviados: list = []
    instancias: list = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.chamadas = host, port, []
        SMTPFalso.instancias.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.chamadas.append("starttls")

    def login(self, user, pwd):
        self.chamadas.append(("login", user))

    def send_message(self, msg):
        SMTPFalso.enviados.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    SMTPFalso.enviados, SMTPFalso.instancias = [], []
    monkeypatch.setattr(smtplib, "SMTP", SMTPFalso)
    monkeypatch.setattr(smtplib, "SMTP_SSL", SMTPFalso)
    monkeypatch.setenv("SMTP_HOST", "smtp.exemplo.com")
    monkeypatch.setenv("SMTP_USER", "robo@exemplo.com")
    monkeypatch.setenv("SMTP_PASSWORD", "senha-secreta")
    monkeypatch.setenv("SMTP_FROM", "robo@exemplo.com")
    return SMTPFalso


def test_alerta_um_email_por_limiar_por_mes(smtp):
    aiconfig.save({"budget": {"monthly_limit": 10, "alert_at_pct": 80, "alert_email": "dono@exemplo.com"}})
    rec(units=100_000)                         # R$ 5,50 = 55 %
    assert smtp.enviados == [] and usage.alert(now=AGORA) is None
    rec(units=50_000)                          # R$ 8,25 = 82,5 % -> cruza 80
    assert len(smtp.enviados) == 1 and "80%" in smtp.enviados[0]["Subject"]
    assert usage.alert(now=AGORA)["level"] == "warning"
    rec(units=10_000)                          # ainda acima de 80: não repete
    assert len(smtp.enviados) == 1
    rec(units=100_000)                         # passa de 100 %
    assert len(smtp.enviados) == 2 and "atingido" in smtp.enviados[1]["Subject"]
    assert smtp.enviados[1]["To"] == "dono@exemplo.com"
    assert usage.alert(now=AGORA)["level"] == "danger"
    rec(units=100_000)
    assert len(smtp.enviados) == 2             # não bloqueia nem repete
    rec(units=200_000, quando=datetime(2026, 11, 2, 10).timestamp())   # novo mês: zera
    assert len(smtp.enviados) == 3


def test_sem_smtp_so_marca_e_mostra_faixa():
    aiconfig.save({"budget": {"monthly_limit": 1, "alert_email": "dono@exemplo.com"}})
    rec(units=1_000_000)
    assert aiconfig.alerts_sent(usage.month_key(AGORA)) == [80, 100]
    assert "passou do limite" in usage.alert(now=AGORA)["message"]


# ── mailer ─────────────────────────────────────────────────────────────────
def test_mailer_configured_e_modos_tls(smtp, monkeypatch):
    assert mailer.configured() is True
    mailer.send("a@b.com", "Assunto", "Corpo")
    inst = smtp.instancias[-1]
    assert inst.port == 587 and inst.chamadas == ["starttls", ("login", "robo@exemplo.com")]
    monkeypatch.setenv("SMTP_TLS", "ssl")
    mailer.send("a@b.com", "A", "B")
    assert smtp.instancias[-1].port == 465 and "starttls" not in smtp.instancias[-1].chamadas
    monkeypatch.setenv("SMTP_TLS", "none")
    monkeypatch.setenv("SMTP_PORT", "2525")
    monkeypatch.delenv("SMTP_USER")
    mailer.send("a@b.com", "A", "B")
    assert smtp.instancias[-1].port == 2525 and smtp.instancias[-1].chamadas == []


def test_mailer_erros_sem_senha(smtp, monkeypatch):
    class Quebra(SMTPFalso):
        def login(self, user, pwd):
            raise smtplib.SMTPAuthenticationError(535, b"senha-secreta recusada")
    monkeypatch.setattr(smtplib, "SMTP", Quebra)
    with pytest.raises(mailer.MailError) as ei:
        mailer.send("a@b.com", "A", "B")
    assert "senha-secreta" not in str(ei.value)
    with pytest.raises(mailer.MailError):
        mailer.send("", "A", "B")
    monkeypatch.delenv("SMTP_HOST")
    assert mailer.configured() is False
    with pytest.raises(mailer.MailError, match="não está configurado"):
        mailer.send("a@b.com", "A", "B")
