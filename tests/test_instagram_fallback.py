"""Modo perfil do Instagram: quando a API do feed devolve HTML (o Instagram
redireciona a rota para a home), a coleta cai na interceptação da página."""
import json

from social import collector, intercept


def _row(code, user, ts, views=None, type_="Reel/Vídeo"):
    r = intercept._row(code=code, url=f"https://www.instagram.com/p/{code}/",
                       type=type_, ts=ts, likes=10, comments=2, views=views,
                       username=user, platform="Instagram")
    return r


def test_fallback_filtra_perfil_periodo_e_junta_views(tmp_path, monkeypatch):
    out = tmp_path / "ds.json"
    grade = [_row("AAA", "alvo", 2000), _row("BBB", "outra", 2000),
             _row("CCC", "alvo", 500), _row("DDD", "alvo", 1500, type_="Foto")]
    reels = [_row("AAA", "", 2000, views=999)]
    chamadas = []

    def fake_capture(platform, target, max_items, max_scrolls, on_progress):
        chamadas.append(target)
        return {"captured": [], "logged_in": True}, target

    def fake_parse(captured):
        return [dict(r) for r in (reels if "/reels/" in chamadas[-1] else grade)]

    monkeypatch.setattr(intercept, "capture", fake_capture)
    monkeypatch.setattr(intercept, "_parse_instagram", fake_parse)

    ds_id, path = collector._collect_profile_intercept(
        "alvo", 10, 1000, {"followers": 100}, "ds", str(out), None)

    d = json.loads(out.read_text())
    assert [r["code"] for r in d["rows"]] == ["AAA", "DDD"]  # sem outra conta nem antigo
    assert d["rows"][0]["views"] == 999
    assert all(r["followers"] == 100 for r in d["rows"])
    assert d["profile"]["username"] == "alvo"


def test_feed_html_marca_bloqueio_no_script():
    assert "FEED_API_BLOCKED" in collector.NODE_PROFILE
    assert "ds_user_id" in collector.NODE_PROFILE
    assert "require('fs')" not in collector.NODE_PROFILE + collector.NODE_URLS
