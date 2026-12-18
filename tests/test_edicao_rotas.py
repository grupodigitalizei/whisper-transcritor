"""Editor nativo · Parte C: rotas de plano, exportação e download."""
import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types

import numpy as np
import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_edicao_rotas", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

from fastapi import HTTPException  # noqa: E402

from edicao import exportar as _exp  # noqa: E402
from edicao import ia as _ia  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="precisa do ffmpeg")
SR = 16000


class Req:
    """Request mínimo: papel + corpo JSON."""
    def __init__(self, role=None, corpo=None):
        self.state = types.SimpleNamespace(role=role or app.auth.ROLE_ADMIN)
        self._corpo = json.dumps(corpo).encode() if corpo is not None else b""
        self.headers = {"content-length": str(len(self._corpo))}

    async def json(self):
        return json.loads(self._corpo)


@pytest.fixture
def iso(tmp_path, monkeypatch):
    up, res, ed = tmp_path / "uploads", tmp_path / "results", tmp_path / "edicao"
    for d in (up, res, ed):
        d.mkdir()
    monkeypatch.setattr(app, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(app, "RESULTS_DIR", str(res))
    monkeypatch.setattr(app, "EDICAO_DIR", str(ed))
    monkeypatch.setattr(app, "HISTORY_FILE", str(tmp_path / "history.json"))
    monkeypatch.setattr(app, "MEDIA_FILE", str(tmp_path / "media.json"))
    monkeypatch.setattr(app, "_edicao_jobs", {})
    monkeypatch.setattr(app, "_edicao_export_jobs", {})
    monkeypatch.setattr(app, "_load_settings", lambda: {"edit_concurrent": 1, "compress_concurrent": 1,
                                                        "transcribe_concurrent": 1})
    vis = {"v.mp4": app.VIS_PUBLIC}
    monkeypatch.setattr(app, "_visibility_for_file", lambda f, *a, **k: vis.get(f, app.VIS_PRIVATE))

    class ThreadNaHora:
        def __init__(self, target, args=(), **_):
            self.t, self.a = target, args
        def start(self):
            self.t(*self.a)
    monkeypatch.setattr(app.threading, "Thread", ThreadNaHora)
    # vídeo de 3 s: voz (tom) 0,3–1,1 s, silêncio, voz 1,9–2,7 s
    t = np.arange(int(3.0 * SR)) / SR
    som = np.where(((t > 0.3) & (t < 1.1)) | ((t > 1.9) & (t < 2.7)), 0.25 * np.sin(2 * np.pi * 220 * t), 0)
    wav = tmp_path / "s.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-", str(wav)],
                   input=som.astype(np.float32).tobytes(), check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30000/1001:d=3",
                    "-i", str(wav), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                    str(up / "v.mp4")], check=True)
    (res / "v").mkdir()
    (res / "v" / "v_palavras.json").write_text(json.dumps({
        "versao": 1, "duracao": 3.0, "limiar_db": -46.0, "sons": [],
        "palavras": [{"i": 0, "texto": "Olá,", "ini": 0.3, "fim": 1.1, "fonte": "ctc"},
                     {"i": 1, "texto": "gente.", "ini": 1.9, "fim": 2.7, "fonte": "ctc"}]}), encoding="utf-8")
    app._save_to_history("v.mp4", {}, "turbo", status="done", edicao={"perfil": "adin", "ia": True})
    return app


def _run(coro):
    return asyncio.run(coro)


def test_plano_calcula_e_salva_estado(iso, monkeypatch):
    chamadas = []
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: chamadas.append(k) or {"enviadas": 0})
    r = _run(iso.api_edicao_plano_calcular("v.mp4", Req(corpo={"perfil": "seco"})))
    p = r["plano"]
    assert p["perfil"] == "seco" and p["fps"] == [30000, 1001]
    assert p["duracao_editada"] < p["duracao_original"] and p["tem_video"]
    assert chamadas                                         # admin + ia pedida: IA chamada
    salvo = _run(iso.api_edicao_plano("v.mp4", Req()))
    assert salvo["estado"]["perfil"] == "seco"


def test_ia_so_para_o_administrador(iso, monkeypatch):
    chamadas = []
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: chamadas.append(1))
    r = _run(iso.api_edicao_plano_calcular("v.mp4", Req(role=iso.auth.ROLE_PUBLIC)))
    assert not chamadas and "administrador" in r["plano"]["ia"]["erro"]


def test_estado_invalido_e_recusado(iso):
    for corpo in ({"perfil": "x"}, {"apagadas": "1,2"}, {"apagadas": ["a"]}):
        with pytest.raises(HTTPException) as e:
            _run(iso.api_edicao_plano_calcular("v.mp4", Req(corpo=corpo)))
        assert e.value.status_code == 400
    # campos desconhecidos são ignorados; decisão inválida some
    est = iso._edicao_validar_estado({"zzz": 1, "decisoes_pausa": {"1.00": {"decisao": "explodir"}}})
    assert est == {"decisoes_pausa": {}}


def test_plano_exige_preparo_e_midia(iso):
    os.remove(os.path.join(iso.RESULTS_DIR, "v", "v_palavras.json"))
    with pytest.raises(HTTPException) as e:
        _run(iso.api_edicao_plano_calcular("v.mp4", Req()))
    assert e.value.status_code == 409


def test_exportar_gera_arquivos_e_baixa(iso, monkeypatch):
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: None)
    with pytest.raises(HTTPException):
        _run(iso.api_edicao_exportar("v.mp4", Req(corpo={"formatos": ["srt"]})))   # sem plano
    _run(iso.api_edicao_plano_calcular("v.mp4", Req()))
    with pytest.raises(HTTPException):
        _run(iso.api_edicao_exportar("v.mp4", Req(corpo={"formatos": ["exe"]})))
    real = _exp._capacidades
    monkeypatch.setattr(_exp, "_capacidades", lambda f: {**real(f), "videotoolbox": False})
    _run(iso.api_edicao_exportar("v.mp4", Req(corpo={"formatos": ["mp4", "srt", "edl", "fcpxml"]})))
    st = _run(iso.api_edicao_exportar_status("v.mp4", Req()))
    assert st["estado"] == "pronto", st
    assert len(st["arquivos"]) == 4 and st["problemas"] == []
    nome = next(n for n in st["disponiveis"] if n.endswith(".srt"))
    resp = _run(iso.api_edicao_arquivo("v.mp4", nome, Req()))
    assert resp.path.endswith(".srt")
    for ruim in ("../v_palavras.json", "..", "x.srt"):
        with pytest.raises(HTTPException):
            _run(iso.api_edicao_arquivo("v.mp4", ruim, Req()))
    # apagar a transcrição leva os exportados junto
    pasta = os.path.join(iso.EDICAO_DIR, "v")
    assert os.path.isdir(pasta)
    iso._edicao_export_jobs.clear()
    _run(iso.api_delete("v.mp4", Req(), scope="transcription"))
    assert not os.path.exists(pasta)


def test_publico_nao_ve_arquivo_privado(iso):
    for coro in (iso.api_edicao_plano("p.mp4", Req(role=iso.auth.ROLE_PUBLIC)),
                 iso.api_edicao_plano_calcular("p.mp4", Req(role=iso.auth.ROLE_PUBLIC)),
                 iso.api_edicao_exportar("p.mp4", Req(role=iso.auth.ROLE_PUBLIC)),
                 iso.api_edicao_arquivo("p.mp4", "a.srt", Req(role=iso.auth.ROLE_PUBLIC))):
        with pytest.raises(HTTPException) as e:
            _run(coro)
        assert e.value.status_code == 404


def test_exportando_trava_apagar(iso, monkeypatch):
    monkeypatch.setattr(iso, "_edicao_export_jobs", {"v.mp4": {"estado": "exportando"}})
    assert iso._active_task_for("v.mp4") == "exportar:v.mp4"


def test_pasta_edicao_e_do_app_no_armazenamento():
    fonte = open(os.path.join(_ROOT, "storage.py"), encoding="utf-8").read()
    assert '"edicao"}' in fonte


def test_ia_guardada_nao_e_chamada_de_novo(iso, monkeypatch):
    chamadas = []

    def julgar(ps, **k):
        for p in ps:
            if p.get("duvidosa"):
                chamadas.append(p["chave"])
                p.update(decisao="manter", fonte="ia", duvidosa=False, motivo="IA")
        return {"enviadas": 1, "decididas": 1, "erro": None}
    monkeypatch.setattr(_ia, "julgar", julgar)
    from edicao import pausas as _pa
    real = _pa.classificar

    def classificar(ps, *a, **k):            # força uma pausa duvidosa
        real(ps, *a, **k)
        for p in ps:
            p["duvidosa"] = True
        return ps
    monkeypatch.setattr(_pa, "classificar", classificar)
    _run(iso.api_edicao_plano_calcular("v.mp4", Req()))
    n = len(chamadas)
    assert n >= 1
    r = _run(iso.api_edicao_plano_calcular("v.mp4", Req(corpo={"apagadas": []})))
    assert len(chamadas) == n                                   # reaproveitou
    assert r["plano"]["ia"]["reaproveitadas"] == n
    assert "ia_decisoes" not in r["estado"]                     # não vai para a tela


def test_alvo_e_sem_cortes_de_validados(iso):
    for corpo in ({"decisoes_pausa": {"1.00": {"decisao": "encurtar", "alvo": "x"}}},
                  {"sem_cortes_de": "abc"}, {"sem_cortes_de": float("nan")}):
        with pytest.raises(HTTPException) as e:
            iso._edicao_validar_estado(corpo)
        assert e.value.status_code == 400
    v = iso._edicao_validar_estado({"decisoes_pausa": {"1.00": {"decisao": "encurtar", "alvo": 9}}})
    assert v["decisoes_pausa"]["1.00"]["alvo"] == 1.5


def test_preparar_de_novo_zera_a_edicao(iso, monkeypatch):
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: None)
    _run(iso.api_edicao_plano_calcular("v.mp4", Req(corpo={"apagadas": [1]})))
    assert os.path.exists(iso._edicao_caminho("v.mp4", "edicao"))
    from edicao import preparar as _prep
    monkeypatch.setattr(_prep, "preparar", lambda *a, **k: {"ok": 1})
    iso._edicao_rodar("v.mp4", "x", {}, "v")
    assert not os.path.exists(iso._edicao_caminho("v.mp4", "edicao"))
    assert not os.path.exists(iso._edicao_caminho("v.mp4", "plano"))


# ── Parte D: página, prévia e forma de onda ────────────────────
def test_pagina_do_editor_com_arquivo(iso):
    r = _run(iso.pagina_editor_arquivo("v.mp4", Req()))
    html = r.body.decode()
    assert 'id="ed-texto"' in html and "editor.js" in html
    with pytest.raises(HTTPException):
        _run(iso.pagina_editor_arquivo("..", Req()))


def test_menu_criar_aponta_para_o_editor_nativo():
    grupo = next(g for g in app._NAV if g["label"] == "Criar")
    item = next(i for i in grupo["items"] if i["tab"] == "editor")
    assert item["href"] == "/editor" and "editor" in app._PAGES


def test_previa_e_gerada_e_servida(iso):
    r = _run(iso.api_edicao_previa("v.mp4", Req()))
    assert r.status_code == 202                       # gera em segundo plano (thread na hora no teste)
    r = _run(iso.api_edicao_previa("v.mp4", Req()))
    assert r.path.endswith(".previa.mp4") and os.path.getsize(r.path) > 0
    from edicao import conferir as _conf
    info = _conf.sondar(r.path)
    assert info["tem_video"] and info["altura"] <= 720
    # não aparece entre os arquivos exportados
    st = _run(iso.api_edicao_exportar_status("v.mp4", Req()))
    assert ".previa.mp4" not in st["disponiveis"]


def test_previa_de_audio_e_o_proprio_original(iso, tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=2",
                    os.path.join(iso.UPLOAD_DIR, "a.m4a")], check=True)
    iso._save_to_history("a.m4a", {}, "turbo", status="done")
    r = _run(iso.api_edicao_previa("a.m4a", Req()))
    assert r.path.endswith("a.m4a") and r.media_type.startswith("audio/")


def test_onda(iso):
    np.save(os.path.join(iso.RESULTS_DIR, "v", "v_volume.npy"),
            np.array([-100] * 100 + [-10] * 100 + [-100] * 100, dtype=np.float16))
    r = _run(iso.api_edicao_onda("v.mp4", Req(), pontos=3))     # mínimo de 10 pontos
    assert len(r["db"]) == 10 and r["duracao"] == 3.0
    assert r["db"][0] == -100 and r["db"][5] == -10 and r["db"][-1] == -100
    with pytest.raises(HTTPException):
        _run(iso.api_edicao_onda("x.mp4", Req(role=iso.auth.ROLE_PUBLIC)))


def test_js_do_editor_tem_os_handlers_do_html():
    html = open(os.path.join(_ROOT, "templates", "pages", "editor.html"), encoding="utf-8").read()
    js = open(os.path.join(_ROOT, "static", "js", "pages", "editor.js"), encoding="utf-8").read()
    import re
    for fn in set(re.findall(r'on(?:click|change)="([A-Za-z_]\w*)\(', html)):
        assert f"function {fn}(" in js, fn
    assert "/editor/" in open(os.path.join(_ROOT, "static", "js", "pages", "transcricoes.js"),
                              encoding="utf-8").read()


# ── Parte F: o Rescript saiu ───────────────────────────────────
def test_endereco_antigo_vai_para_o_editor_nativo():
    r = _run(app.pagina_editor_texto_antiga("abcd_aula.mp4"))
    assert r.status_code == 301 and r.headers["location"] == "/editor/abcd_aula.mp4"
    assert _run(app.pagina_editor_texto_antiga("")).headers["location"] == "/editor"
    assert _run(app.pagina_editor_texto_antiga("../x")).headers["location"] == "/editor"


def test_sem_restos_do_rescript():
    fonte = open(os.path.join(_ROOT, "whisper-app.py"), encoding="utf-8").read()
    assert "Cross-Origin-Embedder-Policy" not in fonte and "EDITOR_TEXTO_DIST" not in fonte
    assert not os.path.exists(os.path.join(_ROOT, "editor_texto"))
    rotas = {getattr(r, "path", "") for r in app.app.routes}
    assert "/_next" not in rotas and "/vendor" not in rotas
