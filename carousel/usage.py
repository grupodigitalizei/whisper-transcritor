"""Registro e relatório de uso das IAs (texto, imagem, transcrição) + aviso de limite mensal.

Eventos em <base>/_usage/events.jsonl (append com lock), um por chamada:
{id, at, user, carousel_id, ai, feature, provider, model, units, cost, ok, error}
- units: tokens (entrada+saída) · imagens · minutos. cost: com o preço vigente NO MOMENTO.
- Falha: ok=false, units=0, cost=0 — não conta no relatório.
O limite mensal só avisa (e-mail uma vez por limiar por mês + faixa na tela); nunca bloqueia.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta

from . import aiconfig

try:  # trava entre processos (macOS/Linux); sem fcntl, só a trava da thread
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

log = logging.getLogger("carousel.usage")

USAGE_DIR = "_usage"
EVENTS_NAME = "events.jsonl"
AIS = ("text", "image", "transcribe")
DAYS = (7, 30, 90)
USER_LABELS = {"admin": "Administrador", "public": "Equipe"}
FEATURES = {
    "text": ["Gerar carrossel", "Ações da aba IA", "Reescrever carrossel", "Legenda",
             "Capas alternativas", "Teste de prompt", "Vídeos salvos — análise",
             "Roteiros: criar", "Roteiros: ajustar"],
    "image": ["Fotos na criação", "Gerar imagem no editor"],
    "transcribe": ["Transcrição de vídeo/áudio", "Vídeos salvos — transcrição"],
}
ALL_FEATURES = sorted({f for fs in FEATURES.values() for f in fs})
WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
          "setembro", "outubro", "novembro", "dezembro")

_lock = threading.Lock()


def user_label(user: str) -> str:
    return USER_LABELS.get(user, user or "—")


def events_path() -> str:
    d = os.path.join(aiconfig.base_dir(), USAGE_DIR)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, EVENTS_NAME)


# ── Custo ──────────────────────────────────────────────────────────────────
def price_for(ai: str, provider: str) -> float:
    """Preço vigente: o configurado (se for o provedor em uso) ou o padrão do catálogo."""
    if provider == aiconfig.FAKE:
        return 0.0
    b = aiconfig.get().get(ai) or {}
    if b.get("provider") == provider:
        try:
            return float(b.get("price") or 0)
        except (TypeError, ValueError):
            return 0.0
    return aiconfig.default_price(ai, provider)


def cost_of(ai: str, units: float, price: float) -> float:
    if ai == "text":
        return round(units / 1_000_000 * price, 6)
    return round(units * price, 6)


# ── Gravação ───────────────────────────────────────────────────────────────
def _append(ev: dict) -> None:
    linha = json.dumps(ev, ensure_ascii=False) + "\n"
    with _lock:
        caminho = events_path()
        with open(caminho, "a", encoding="utf-8") as fh:
            try:
                os.chmod(caminho, 0o600)          # quem usou e quanto: só o dono do servidor lê
            except OSError:
                pass
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                fh.write(linha)
                fh.flush()
            finally:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def record(user: str, ai: str, feature: str, provider: str, model: str, units, ok: bool,
           error: str | None = None, carousel_id: str | None = None, now: float | None = None) -> dict:
    """Grava um evento e devolve-o. Com custo > 0, confere o limite do mês (check_budget)."""
    if ai not in AIS:
        raise ValueError(f"ai inválida: {ai!r}")
    try:
        units = max(0, int(round(float(units or 0))))
    except (TypeError, ValueError):
        units = 0
    if not ok:
        units = 0
    cost = cost_of(ai, units, price_for(ai, provider)) if ok else 0.0
    ev = {"id": uuid.uuid4().hex[:12], "at": float(now if now is not None else time.time()),
          "user": user or "admin", "carousel_id": carousel_id, "ai": ai, "feature": feature,
          "provider": provider, "model": model, "units": units, "cost": cost, "ok": bool(ok),
          "error": (str(error)[:300] if error else None)}
    _append(ev)
    if ok and cost > 0:
        try:
            check_budget(now=ev["at"])
        except Exception as e:  # noqa: BLE001 — aviso nunca derruba a geração
            log.warning("aviso de limite falhou: %s", type(e).__name__)
    return ev


def load_events() -> list[dict]:
    out = []
    try:
        with open(events_path(), encoding="utf-8") as fh:
            for linha in fh:
                linha = linha.strip()
                if not linha:
                    continue
                try:
                    ev = json.loads(linha)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    out.append(ev)
    except OSError:
        pass
    return out


# ── Mês / limite ───────────────────────────────────────────────────────────
def _local(ts: float) -> datetime:
    return datetime.fromtimestamp(float(ts))


def month_key(ts: float | None = None) -> str:
    return _local(ts if ts is not None else time.time()).strftime("%Y-%m")


def month_label(key: str) -> str:
    ano, mes = key.split("-")
    return f"{MONTHS[int(mes) - 1]} de {ano}"


def month_spent(month: str, events: list | None = None) -> float:
    evs = events if events is not None else load_events()
    total = sum(float(e.get("cost") or 0) for e in evs
                if e.get("ok") and month_key(e.get("at") or 0) == month)
    return round(total, 6)


def budget(now: float | None = None, events: list | None = None) -> dict:
    """Gasto do mês corrente × limite (sem filtros)."""
    now = now if now is not None else time.time()
    b = aiconfig.get().get("budget") or {}
    mes = month_key(now)
    gasto = month_spent(mes, events)
    limite = float(b.get("monthly_limit") or 0)
    pct_alerta = int(b.get("alert_at_pct") or 80)
    return {"month": mes, "month_label": month_label(mes), "spent": round(gasto, 4),
            "limit": limite, "pct": round(gasto / limite * 100, 1) if limite > 0 else 0.0,
            "alert_at_pct": pct_alerta, "alert_email": b.get("alert_email") or "",
            "alert_value": round(limite * pct_alerta / 100, 4)}


def _brl(v: float) -> str:
    return ("R$ " + f"{v:,.2f}").replace(",", "X").replace(".", ",").replace("X", ".")


def alert(now: float | None = None) -> dict | None:
    """Faixa da tela do admin: {level: warning|danger, message} ou None."""
    b = budget(now)
    if b["limit"] <= 0:
        return None
    if b["pct"] >= 100:
        return {"level": "danger",
                "message": f"O gasto de {b['month_label']} ({_brl(b['spent'])}) passou do limite "
                           f"de {_brl(b['limit'])}. As gerações continuam funcionando."}
    if b["pct"] >= b["alert_at_pct"]:
        return {"level": "warning",
                "message": f"O gasto de {b['month_label']} chegou a {b['pct']:.0f}% do limite "
                           f"({_brl(b['spent'])} de {_brl(b['limit'])})."}
    return None


def check_budget(now: float | None = None) -> list[int]:
    """Envia UM e-mail por limiar (alert_at_pct e 100 %) por mês. Devolve os limiares novos."""
    b = budget(now)
    if b["limit"] <= 0:
        return []
    cruzados = [t for t in sorted({b["alert_at_pct"], 100}) if b["pct"] >= t]
    novos = [t for t in cruzados if aiconfig.mark_alert_sent(b["month"], t)]
    if not novos:
        return []
    from . import mailer
    destino = b["alert_email"]
    if destino and mailer.configured():
        t = max(novos)
        assunto = (f"Carrosséis: limite de gastos de IA atingido ({b['month_label']})" if t >= 100 else
                   f"Carrosséis: {t}% do limite de gastos de IA ({b['month_label']})")
        corpo = (f"Gasto com IA em {b['month_label']}: {_brl(b['spent'])} de {_brl(b['limit'])} "
                 f"({b['pct']:.0f}%).\n\nO limite só avisa: as gerações continuam funcionando.\n"
                 "Veja o relatório em Configurações de IA › Relatório de uso.")
        try:
            mailer.send(destino, assunto, corpo)
        except Exception as e:  # noqa: BLE001
            log.warning("e-mail do limite não enviado: %s", type(e).__name__)
    return novos


# ── Relatório ──────────────────────────────────────────────────────────────
def _empty_counts() -> dict:
    return {"text": 0, "image": 0, "transcribe": 0, "total": 0, "cost": 0.0}


def _add(c: dict, ev: dict) -> None:
    c[ev["ai"]] += 1
    c["total"] += 1
    c["cost"] = round(c["cost"] + float(ev.get("cost") or 0), 6)


def _buckets(dias: int, hoje: date) -> tuple[list[dict], str, date]:
    inicio = hoje - timedelta(days=dias - 1)
    if dias == 90:
        seg = inicio - timedelta(days=inicio.weekday())
        out, d = [], seg
        while d <= hoje:
            out.append({"key": d.isoformat(), "label": d.strftime("%d/%m"), "start": d,
                        "end": d + timedelta(days=6)})
            d += timedelta(days=7)
        return out, "week", inicio
    out = []
    for i in range(dias):
        d = inicio + timedelta(days=i)
        label = f"{WEEKDAYS[d.weekday()]} {d.day}" if dias == 7 else d.strftime("%d/%m")
        out.append({"key": d.isoformat(), "label": label, "start": d, "end": d})
    return out, "day", inicio


def _filtered(events, inicio: date, fim: date, user, ai, feature) -> list[dict]:
    out = []
    for e in events:
        if not e.get("ok") or e.get("ai") not in AIS:
            continue
        d = _local(e.get("at") or 0).date()
        if d < inicio or d > fim:
            continue
        if user and e.get("user") != user:
            continue
        if ai and e.get("ai") != ai:
            continue
        if feature and e.get("feature") != feature:
            continue
        out.append(e)
    return out


def _cards(evs: list[dict], cfg: dict) -> dict:
    cards = {}
    for a in AIS:
        sel = [e for e in evs if e["ai"] == a]
        b = cfg.get(a) or {}
        prov = b.get("provider") or ""
        cards[a] = {"uses": len(sel), "units": sum(int(e.get("units") or 0) for e in sel),
                    "cost": round(sum(float(e.get("cost") or 0) for e in sel), 4),
                    "provider_label": aiconfig.provider_label(a, prov), "model": b.get("model")}
    t = cfg.get("transcribe") or {}
    cards["transcribe"]["free"] = t.get("provider") == "internal" or float(t.get("price") or 0) == 0
    return cards


def report(days: int = 30, user: str | None = None, ai: str | None = None,
           feature: str | None = None, now: float | None = None) -> dict:
    """Relatório do GET /api/admin/ia/uso. Cards, série, totais e pessoas vêm do MESMO filtro."""
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 0
    if days not in DAYS:
        raise ValueError("Período inválido (use 7, 30 ou 90 dias).")
    if ai and ai not in AIS:
        raise ValueError("Tipo de IA inválido.")
    user, ai, feature = (user or None), (ai or None), (feature or None)
    now = now if now is not None else time.time()
    hoje = _local(now).date()
    buckets, tipo, inicio = _buckets(days, hoje)
    todos = load_events()
    evs = _filtered(todos, inicio, hoje, user, ai, feature)
    cfg = aiconfig.get()

    series = []
    for bk in buckets:
        c = _empty_counts()
        for e in evs:
            d = _local(e["at"]).date()
            if bk["start"] <= d <= bk["end"]:
                _add(c, e)
        c["cost"] = round(c["cost"], 4)
        series.append({"key": bk["key"], "label": bk["label"], **c})

    totals = _empty_counts()
    pessoas: dict[str, dict] = {}
    for e in evs:
        _add(totals, e)
        _add(pessoas.setdefault(e.get("user") or "admin", _empty_counts()), e)
    totals["cost"] = round(totals["cost"], 4)
    people = sorted(({"user": u, "label": user_label(u), **{k: (round(v, 4) if k == "cost" else v)
                                                           for k, v in c.items()}}
                     for u, c in pessoas.items()), key=lambda p: (-p["total"], -p["cost"], p["user"]))

    ids = list(USER_LABELS) + sorted({e.get("user") for e in todos if e.get("user")} - set(USER_LABELS))
    return {
        "range": {"from": inicio.isoformat(), "to": hoje.isoformat(), "days": days, "bucket": tipo},
        "filters": {"days": days, "user": user, "ai": ai, "feature": feature},
        "users": [{"id": u, "label": user_label(u)} for u in ids],
        "features": {k: list(v) for k, v in FEATURES.items()},
        "cards": _cards(evs, cfg),
        "series": series,
        "totals": totals,
        "people": people,
        "budget": budget(now, todos),
    }

