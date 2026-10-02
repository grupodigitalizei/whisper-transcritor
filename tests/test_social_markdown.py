"""Tela de Redes Sociais: o .md da transcrição leva link + métricas do post, e a
coleta por perfil não corta mais em 200 posts quando o campo fica vazio.

Run:  ./venv/bin/python -m pytest tests/test_social_markdown.py -v
"""
import asyncio
import json
import os
import sys
import types
import importlib.util

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_APP_PATH = os.path.join(_HERE, "..", "whisper-app.py")
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("whisper_app_social_md", _APP_PATH)
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

ROW = {
    "code": "ABC123", "url": "https://www.instagram.com/p/ABC123/",
    "type": "Reel/Vídeo", "date": "2026-09-30T18:00:00", "likes": 1520,
    "comments": 87, "reshares": 12, "views": 48210, "er": 4.25,
    "duration_s": 58.3, "hashtags": ["fe", "esperanca"], "username": "perfil.teste",
    "caption": "Primeira linha: com dois pontos #fe\n\nSegunda | com barra #esperanca",
    "followers": None, "thumb_url": "https://cdn.example/x.jpg",
}


def _meta():
    return app._social_meta_from_row(ROW, "ig_ABC123.mp4", {"followers": 10500},
                                     "2026-10-01T09:00:00")


def test_meta_from_row_preenche_seguidores_do_perfil_e_plataforma():
    m = _meta()
    assert m["followers"] == 10500
    assert m["platform"] == "Instagram"
    assert m["file"] == "ig_ABC123.mp4"
    assert m["caption"].startswith("Primeira linha")


def test_markdown_social_tem_front_matter_metricas_legenda_e_link():
    md = app._build_markdown_text(name="Primeira linha", text="Texto falado.",
                                  lang="pt", duration="0:58", model="turbo",
                                  date="2026-10-02 10:00", social=_meta())
    assert md.startswith("---\n")
    fm = md.split("---\n")[1]
    # JSON entre aspas: os ':' e '#' da legenda não quebram o YAML
    assert 'fonte: "https://www.instagram.com/p/ABC123/"' in fm
    assert "views: 48210" in fm and "likes: 1520" in fm and "er_pct: 4.25" in fm
    assert 'hashtags: ["fe", "esperanca"]' in fm
    assert "seguidores: 10500" in fm
    assert "**Fonte original:** [https://www.instagram.com/p/ABC123/]" in md
    assert "| Views | 48.210 |" in md
    assert "| Engajamento (ER) | 4.25% |" in md
    assert "**Hashtags:** #fe #esperanca" in md
    assert "> Primeira linha: com dois pontos #fe" in md
    assert "> Segunda | com barra #esperanca" in md
    assert md.index("## Transcrição") < md.index("Texto falado.")


def test_markdown_sem_social_continua_igual():
    md = app._build_markdown_text(name="Aula", text="Oi.", source_url="https://x.com/v")
    assert md.startswith("# Aula")
    assert "## Métricas do post" not in md


def test_ensure_markdown_regenera_md_antigo_quando_ha_metadados(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(app, "_load_history", lambda: [])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    fn = "ig_ABC123.mp4"
    d = tmp_path / "ig_ABC123"
    d.mkdir()
    (d / "ig_ABC123.txt").write_text("Texto falado.", encoding="utf-8")
    (d / "ig_ABC123.md").write_text("# velho\n\nTexto falado.\n", encoding="utf-8")
    app._save_social_meta(fn, _meta())
    path = app._ensure_markdown(fn)
    md = open(path, encoding="utf-8").read()
    assert "## Métricas do post" in md
    assert "https://www.instagram.com/p/ABC123/" in md
    # segunda chamada não reescreve (já tem as métricas)
    mtime = os.path.getmtime(path)
    app._ensure_markdown(fn)
    assert os.path.getmtime(path) == mtime


def test_save_result_files_inclui_metadados(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(app, "_load_history", lambda: [])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    fn = "ig_ABC123.mp4"
    app._save_social_meta(fn, _meta())
    app._save_result_files(fn, {"text": "Texto falado.", "timestamped": "", "srt": "",
                                "json_data": {}, "lang": "pt", "duration": "0:58"})
    md = (tmp_path / "ig_ABC123" / "ig_ABC123.md").read_text(encoding="utf-8")
    assert "| Likes | 1.520 |" in md and "Texto falado." in md


# ── coleta: sem teto de 200 ─────────────────────────────────────────────────
@pytest.fixture
def coleta(monkeypatch):
    chamadas = {}
    monkeypatch.setattr(app, "SOCIAL_OK", True)
    monkeypatch.setattr(app.social_collector, "ego_available", lambda: True)

    def fake_collect(username, max_posts, since_days=None, on_progress=None):
        chamadas["max_posts"], chamadas["since_days"] = max_posts, since_days
        on_progress(10)
        return "ds", "/tmp/ds.json"
    monkeypatch.setattr(app.social_collector, "collect_profile", fake_collect)

    def fake_start(kind, fn):
        job = {}
        fn(job, lambda m: None)
        chamadas["progress"] = job.get("progress")
        return "job1"
    monkeypatch.setattr(app.social_jobs, "start", fake_start)
    return chamadas


def _coletar(max_posts, since_days="365"):
    return asyncio.run(app.api_social_collect(username="perfil", max_posts=max_posts,
                                              since_days=since_days, platform="instagram"))


def test_campo_vazio_usa_o_periodo_sem_teto_de_200(coleta):
    _coletar("")
    assert coleta["max_posts"] == app.SOCIAL_MAX_POSTS > 200
    assert coleta["since_days"] == 365
    assert coleta["progress"] == {"collected": 10, "target": None}


def test_numero_acima_de_200_e_respeitado(coleta):
    _coletar("750")
    assert coleta["max_posts"] == 750
    assert coleta["progress"]["target"] == 750


def test_numero_acima_da_trava_e_limitado(coleta):
    _coletar("999999")
    assert coleta["max_posts"] == app.SOCIAL_MAX_POSTS


def test_front_nao_tem_mais_max_200():
    html = open(os.path.join(_HERE, "..", "index.html"), encoding="utf-8").read()
    tag = next(l for l in html.splitlines() if 'id="social-max"' in l)
    assert 'max="200"' not in tag and 'placeholder="Todos"' in tag
    js = open(os.path.join(_HERE, "..", "static", "app.js"), encoding="utf-8").read()
    assert "getElementById('social-max').value || '60'" not in js
