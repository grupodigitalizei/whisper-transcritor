import re
"""Rotas /api/carousel* (D1): chamadas direto, sem TestClient (não há httpx), sem rede.

O app é carregado com `whisper` stubado. LLM = FakeLLM (CARROSSEL_LLM=fake), imagens =
FakeProvider/NoneProvider, exportação = módulo carousel.render falso.
"""
import asyncio
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import types
import zipfile

import pytest
from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.datastructures import UploadFile

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_carousel_routes", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

import carousel  # noqa: E402
from carousel import jobs  # noqa: E402
from carousel.schema import CarouselUpdate  # noqa: E402

TEXTO = ("A rotina matinal muda o seu dia. Acordar cedo ajuda a pensar com calma. "
         "Beber água logo ao acordar hidrata o corpo. Movimentar-se dez minutos libera energia. "
         "Planejar o dia evita correria. Desligar o celular reduz a ansiedade.")
PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
JPG = (b"\xff\xd8\xff\xe0" + b"\x00" * 64)

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                  reason="ffmpeg ausente")


class _Req:
    def __init__(self, role="admin"):
        self.state = types.SimpleNamespace(role=role)
        self.headers = {}      # sem Sec-Fetch: as rotas de exportação atendem


ADMIN, EQUIPE = _Req("admin"), _Req("public")


class _Rotas:
    """Atalho: as rotas v2 recebem `request` (papel do dono); o padrão aqui é o admin."""
    def __getattr__(self, nome):
        import functools
        import inspect
        f = getattr(app, nome)
        extra = {}
        if nome.startswith("api_") and "request" in inspect.signature(f).parameters:
            extra["request"] = ADMIN
        if nome == "api_carousel_create":     # campos novos do formulário v2 (Form() sem valor)
            extra.update(source_type="", notes="", tone="educativo", identity_id="")
        return functools.partial(f, **extra) if extra else f


R = _Rotas()


def run(coro):
    # desde a rodada 19 as rotas sem await são `def` (o FastAPI as roda no threadpool) e já
    # devolvem o resultado; as que seguem async devolvem a corrotina
    return asyncio.run(coro) if asyncio.iscoroutine(coro) else coro


def up(data, name="x.png", ctype="image/png"):
    return UploadFile(file=io.BytesIO(data), filename=name, headers={"content-type": ctype})


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    monkeypatch.delenv("CARROSSEL_IMAGEM_PROVIDER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GAMMA_API_KEY", raising=False)
    app.carousel_store.set_base_dir(tmp_path / "carousels")
    monkeypatch.setattr(app, "_car_render_cache", (0.0, None))
    monkeypatch.setattr(app, "_car_render_module", lambda: None)
    antigo = dict(carousel.deps())
    carousel.deps().clear()
    yield
    from conftest import _esperar_jobs
    _esperar_jobs()                 # job ainda rodando gravaria na pasta real depois do reset
    carousel.deps().clear()
    carousel.deps().update(antigo)
    app.carousel_store.set_base_dir(app.CAROUSELS_DIR)


def esperar(job_id, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = jobs.get(job_id)
        if j and j["status"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("job não terminou")


def criar(**kw):
    """POST /api/carousel a partir de texto (FakeLLM) e devolve o carrossel pronto."""
    args = dict(request=ADMIN, text=TEXTO, name="Fulano", handle="@fulano", image_source="none",
                reel_url="", video=None, audio=None, photos=[], avatar=None, style="editorial",
                format="4:5", language="pt-BR", whisper_model="turbo", whisper_language="pt",
                transcript_from="")
    args.update(kw)
    r = run(R.api_carousel_create(**args))
    j = esperar(r["job_id"])
    assert j["status"] == "done", j
    return run(R.api_carousel_get(j["carousel_id"]))


def http(chamada, status):
    """`chamada`: lambda que chama a rota. As rotas `def` (rodada 19) levantam já na chamada."""
    with pytest.raises(HTTPException) as e:
        run(chamada())
    assert e.value.status_code == status, (e.value.status_code, e.value.detail)
    return e.value


# ── config ─────────────────────────────────────────────────────────────────
def test_config_sem_chaves_e_sem_render():
    c = run(R.api_carousel_config())
    assert c["anthropic"] is True                    # FakeLLM conta como IA disponível
    assert c["gamma"] is False and c["image_provider"] == "none"
    assert c["render"]["ok"] is False and c["render"]["reason"]
    assert c["max_photos"] == 10 and "turbo" in c["whisper_models"]
    assert set(c["styles"]) >= {"editorial", "twitter"} and "4:5" in c["formats"]


def test_config_nunca_devolve_a_chave(monkeypatch):
    monkeypatch.delenv("CARROSSEL_LLM")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-segredo-1234567890")
    monkeypatch.setenv("GAMMA_API_KEY", "gamma-segredo-0987654321")
    c = run(R.api_carousel_config())
    blob = json.dumps(c)
    assert "segredo" not in blob
    assert c["anthropic"] is True and c["gamma"] is True and c["image_provider"] == "gamma"


# ── criar → job → carrossel pronto ─────────────────────────────────────────
def test_criar_de_texto_gera_carrossel_pronto():
    doc = criar()
    assert doc["status"] == "pronto" and 5 <= len(doc["slides"]) <= 10
    assert doc["slides"][0]["kind"] == "capa" and doc["identity"]["handle"] == "fulano"
    lista = run(R.api_carousel_list())
    assert [d["id"] for d in lista] == [doc["id"]] and lista[0]["slide_count"] == len(doc["slides"])


def test_criar_devolve_job_e_job_expoe_etapas():
    r = run(R.api_carousel_create(
        request=ADMIN, text=TEXTO, image_source="none", reel_url="", video=None, audio=None,
        photos=[], avatar=None, name="", handle="", style="dark", format="1:1",
        language="pt-BR", whisper_model="turbo", whisper_language="pt", transcript_from=""))
    assert set(r) == {"id", "job_id"}
    j = esperar(r["job_id"])
    v = run(R.api_carousel_job(r["job_id"]))
    assert v["status"] == "done" and [s["state"] for s in v["steps"]] == ["done"] * 5
    assert v["carousel_id"] == j["carousel_id"] and "error" in v and "warnings" in v
    assert run(R.api_carousel_job_cancel(r["job_id"])) == {"ok": False}   # já terminou


def test_job_inexistente_404():
    http(lambda: R.api_carousel_job("naoexiste"), 404)
    http(lambda: R.api_carousel_job_cancel("naoexiste"), 404)


@pytest.mark.parametrize("kw,status", [
    (dict(text=""), 400),                                   # nenhuma entrada
    (dict(style="inexistente"), 400),
    (dict(format="3:4"), 400),
    (dict(image_source="ai"), 400),                         # sem Gamma
    (dict(whisper_model="gigante"), 400),
    (dict(reel_url="ftp://x.com/a"), 400),                  # esquema inválido
    (dict(reel_url="http://127.0.0.1/a"), 400),             # SSRF
    (dict(transcript_from="../etc/passwd"), 400),
    (dict(photos=[up(PNG, f"{i}.png") for i in range(11)]), 400),
    (dict(photos=[up(b"nao sou imagem", "a.png")]), 400),   # magic bytes
    (dict(avatar=up(b"nao sou imagem", "a.png")), 400),
    (dict(video=up(b"x", "video.exe", "application/octet-stream")), 400),
])
def test_criar_rejeita_entrada_invalida(kw, status):
    args = dict(request=ADMIN, text=TEXTO, name="", handle="", image_source="none", reel_url="",
                video=None, audio=None, photos=[], avatar=None, style="editorial", format="4:5",
                language="pt-BR", whisper_model="turbo", whisper_language="pt", transcript_from="")
    args.update(kw)
    http(lambda: R.api_carousel_create(**args), status)
    base = app.carousel_store.base_dir()
    assert not [n for n in os.listdir(base) if n.startswith(".up_")]   # nada sobra no disco


def test_criar_teto_de_upload_413(monkeypatch):
    monkeypatch.setattr(app, "_CAR_MAX_IMAGE_BYTES", 32)
    http(lambda: R.api_carousel_create(
        request=ADMIN, text=TEXTO, photos=[up(PNG)], image_source="manual", reel_url="", video=None,
        audio=None, avatar=None, name="", handle="", style="editorial", format="4:5",
        language="pt-BR", whisper_model="turbo", whisper_language="pt", transcript_from=""), 413)
    monkeypatch.setattr(app, "MAX_UPLOAD_BYTES", 8)
    http(lambda: R.api_carousel_create(
        request=ADMIN, text=TEXTO, video=up(b"0123456789", "v.mp4", "video/mp4"), image_source="none",
        reel_url="", audio=None, photos=[], avatar=None, name="", handle="", style="editorial",
        format="4:5", language="pt-BR", whisper_model="turbo", whisper_language="pt",
        transcript_from=""), 413)
    assert not [n for n in os.listdir(app.carousel_store.base_dir()) if n.startswith(".up_")]


def test_criar_com_fotos_manual_usa_as_fotos():
    doc = criar(photos=[up(PNG, "a.png"), up(JPG, "b.jpg", "image/jpeg")], image_source="manual")
    imgs = [s["image"] for s in doc["slides"] if s["image"]]
    assert len(imgs) == 2 and all(i.startswith("up-") for i in imgs)


def test_criar_biblioteca_transcript_from(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "RESULTS_DIR", str(tmp_path / "results"))
    d = tmp_path / "results" / "abc_video"
    d.mkdir(parents=True)
    (d / "abc_video.txt").write_text(TEXTO, encoding="utf-8")
    app._configure_carousel()
    doc = criar(text="", transcript_from="abc_video.mp4")
    assert doc["source"]["transcript_chars"] > 40 and "transcript" in doc["source"]["kinds"]


# ── GET / PUT (409) / DELETE / duplicate ───────────────────────────────────
def test_put_409_por_versao_e_ignora_campos_do_servidor():
    doc = criar()
    cid, v = doc["id"], doc["version"]
    r = run(R.api_carousel_put(cid, CarouselUpdate(version=v, title="Novo título", status="erro",
                                                     usage={"x": 1})))
    assert r["version"] == v + 1 and r["updated_at"]
    novo = run(R.api_carousel_get(cid))
    assert novo["title"] == "Novo título" and novo["status"] == "pronto" and novo["usage"] != {"x": 1}
    antigo = run(R.api_carousel_put(cid, CarouselUpdate(version=v, title="Outro")))   # versão velha
    assert isinstance(antigo, JSONResponse) and antigo.status_code == 409
    assert json.loads(antigo.body)["version"] == v + 1
    assert run(R.api_carousel_get(cid))["title"] == "Novo título"


def test_put_rejeita_asset_inexistente_e_invalido():
    doc = criar()
    sl = dict(doc["slides"][0], image="../../etc/passwd")
    http(lambda: R.api_carousel_put(doc["id"], CarouselUpdate(slides=[sl])), 400)


def test_cid_invalido_ou_inexistente_404():
    for cid in ("..", "../x", "zzzzzzzzzzzz", "000000000000", "A" * 12):
        http(lambda: R.api_carousel_get(cid), 404)
        http(lambda: R.api_carousel_delete(cid), 404)
        http(lambda: R.api_carousel_duplicate(cid), 404)
        http(lambda: R.api_carousel_assets(cid), 404)
        http(lambda: R.api_carousel_asset(cid, "a.png"), 404)


def test_duplicar_e_apagar():
    doc = criar()
    cid = doc["id"]
    novo = run(R.api_carousel_duplicate(cid))["id"]
    assert novo != cid
    dup = run(R.api_carousel_get(novo))
    assert dup["source_carousel_id"] == cid and dup["title"].endswith("(cópia)")
    r = run(R.api_carousel_delete(cid))
    assert r["ok"] is True and r["deleted_at"]                     # lixeira (o toast oferece Desfazer)
    http(lambda: R.api_carousel_get(cid), 404)
    http(lambda: R.api_carousel_delete(cid), 404)
    assert [d["id"] for d in run(R.api_carousel_list())] == [novo]
    assert run(R.api_carousel_restore(cid)) == {"ok": True}
    assert run(R.api_carousel_get(cid))["id"] == cid


def test_apagar_com_geracao_em_curso_409():
    doc = criar()
    app.carousel_store.patch_server(doc["id"], lambda d: d.update(status="gerando_imagens"))
    http(lambda: R.api_carousel_delete(doc["id"]), 409)


# ── assets ─────────────────────────────────────────────────────────────────
def test_assets_upload_lista_e_serve():
    cid = criar()["id"]
    r = run(R.api_carousel_asset_upload(cid, up(PNG), "upload"))
    nome = r["name"]
    assert nome.startswith("up-") and nome.endswith(".png")
    av = run(R.api_carousel_asset_upload(cid, up(JPG, "a.jpg", "image/jpeg"), "avatar"))["name"]
    lst = {a["name"]: a["kind"] for a in run(R.api_carousel_assets(cid))}
    assert lst[nome] == "upload" and lst[av] == "avatar"
    resp = run(R.api_carousel_asset(cid, nome))
    assert isinstance(resp, FileResponse)
    assert resp.headers["cache-control"] == "private, max-age=86400"
    assert open(resp.path, "rb").read() == PNG


def test_assets_upload_invalido_400_e_teto_413(monkeypatch):
    cid = criar()["id"]
    http(lambda: R.api_carousel_asset_upload(cid, up(b"<html>nao</html>", "a.png"), "upload"), 400)
    http(lambda: R.api_carousel_asset_upload(cid, up(PNG), "outro"), 400)
    monkeypatch.setattr(app, "_CAR_MAX_IMAGE_BYTES", 16)
    http(lambda: R.api_carousel_asset_upload(cid, up(PNG), "upload"), 413)
    assert not [n for n in os.listdir(app.carousel_store.base_dir()) if n.startswith(".asset_")]


@pytest.mark.parametrize("nome", ["../carousel.json", "..", "a/b.png", "ABC.png", "carousel.json",
                                  "nao-existe.png", ".env"])
def test_assets_traversal_e_inexistente_404(nome):
    cid = criar()["id"]
    http(lambda: R.api_carousel_asset(cid, nome), 404)


def test_asset_de_outro_carrossel_nao_vaza():
    a, b = criar()["id"], criar()["id"]
    nome = run(R.api_carousel_asset_upload(a, up(PNG), "upload"))["name"]
    http(lambda: R.api_carousel_asset(b, nome), 404)


# ── IA: 503 sem chave, 200 com FakeLLM ─────────────────────────────────────
def _chamadas(cid, sid):
    return [
        R.api_carousel_ai_rewrite(cid, app._CarRewriteBody(slide_id=sid, action="melhorar")),
        R.api_carousel_ai_translate(cid, app._CarTranslateBody(language="en")),
        R.api_carousel_ai_covers(cid),
        R.api_carousel_ai_score(cid),
        R.api_carousel_ai_optimize(cid),
        R.api_carousel_ai_caption(cid, app._CarCaptionBody(tone="curta")),
    ]


def test_ai_sem_chave_503_com_mensagem_exata(monkeypatch):
    doc = criar()
    monkeypatch.delenv("CARROSSEL_LLM")
    for coro in _chamadas(doc["id"], doc["slides"][0]["id"]):
        e = http(lambda: coro, 503)
        assert e.detail == ("A chave da Anthropic não está configurada. Adicione ANTHROPIC_API_KEY ao "
                            "arquivo .env na pasta do app e reinicie.")
    assert run(R.api_carousel_get(doc["id"]))["version"] == doc["version"]   # nada gravado


def test_ai_com_fakellm_200_e_so_score_grava():
    doc = criar()
    cid, sid = doc["id"], doc["slides"][1]["id"]
    v0 = doc["version"]
    rw = run(R.api_carousel_ai_rewrite(cid, app._CarRewriteBody(slide_id=sid, action="tom", tone="viral")))
    assert set(rw) == {"title", "body", "highlight"}
    tr = run(R.api_carousel_ai_translate(cid, app._CarTranslateBody(language="en")))
    assert [s["id"] for s in tr["slides"]] == [s["id"] for s in doc["slides"]]
    assert 3 <= len(run(R.api_carousel_ai_covers(cid))["capas"]) <= 5
    op = run(R.api_carousel_ai_optimize(cid))
    assert len(op["slides"]) == len(doc["slides"])
    cap = run(R.api_carousel_ai_caption(cid, app._CarCaptionBody(tone="direta")))
    assert cap["caption"] and len(cap["hashtags"]) <= 5
    assert run(R.api_carousel_get(cid))["version"] == v0           # nenhuma gravou
    sc = run(R.api_carousel_ai_score(cid))                        # esta grava
    assert set(sc) >= {"gancho", "clareza", "curiosidade", "valor", "cta", "comentario", "version"}
    novo = run(R.api_carousel_get(cid))
    assert novo["version"] == sc["version"] == v0 + 1
    assert novo["score"]["gancho"] == sc["gancho"]


def test_ai_erros_de_validacao_e_slide_inexistente():
    doc = criar()
    cid = doc["id"]
    http(lambda: R.api_carousel_ai_rewrite(cid, app._CarRewriteBody(slide_id="naoexiste", action="melhorar")), 404)
    http(lambda: R.api_carousel_ai_rewrite(cid, app._CarRewriteBody(slide_id=doc["slides"][0]["id"], action="xyz")), 422)
    http(lambda: R.api_carousel_ai_translate(cid, app._CarTranslateBody(language="  ")), 422)
    http(lambda: R.api_carousel_ai_caption(cid, app._CarCaptionBody(tone="inventado")), 400)
    # v2: a legenda usa o prompt do admin e não exige @ (a identidade pode não ter)
    sem_handle = criar(handle="", name="")
    out = run(R.api_carousel_ai_caption(sem_handle["id"], app._CarCaptionBody(tone="curta")))
    assert out["caption"] and len(out["hashtags"]) <= 5


def test_ai_mapeia_status_da_llm_e_nao_ecoa_chave(monkeypatch):
    doc = criar()

    def explode(*a, **k):
        raise carousel.llm.LLMRateLimit("limite com sk-ant-abcdef123456 no meio")

    monkeypatch.setattr(app.carousel_ops, "covers", explode)
    e = http(lambda: R.api_carousel_ai_covers(doc["id"]), 429)
    assert "sk-ant" not in e.detail

    def inesperado(*a, **k):
        raise RuntimeError("detalhe interno")

    monkeypatch.setattr(app.carousel_ops, "covers", inesperado)
    e = http(lambda: R.api_carousel_ai_covers(doc["id"]), 500)
    assert "detalhe interno" not in e.detail


# ── imagens por IA ─────────────────────────────────────────────────────────
def test_images_generate_503_sem_provedor():
    doc = criar()
    e = http(lambda: R.api_carousel_images_generate(doc["id"], body=None), 503)
    assert "IA de imagens" in e.detail
    assert run(R.api_carousel_get(doc["id"]))["status"] == "pronto"


def test_images_generate_com_provedor_fake_e_409_se_ja_gerando(monkeypatch):
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    doc = criar()
    cid = doc["id"]
    r = run(R.api_carousel_images_generate(cid, body=app._CarImagesBody(slide_ids=[doc["slides"][0]["id"]])))
    j = esperar(r["job_id"])
    assert j["status"] == "done", j
    novo = run(R.api_carousel_get(cid))
    assert novo["status"] == "pronto" and novo["slides"][0]["image"].startswith("ai-")
    assert novo["slides"][1]["image"] is None
    app.carousel_store.patch_server(cid, lambda d: d.update(status="gerando_imagens"))
    http(lambda: R.api_carousel_images_generate(cid, body=None), 409)


# ── quadros do vídeo ───────────────────────────────────────────────────────
def test_frames_400_sem_video():
    http(lambda: R.api_carousel_frames(criar()["id"], None), 400)


@needs_ffmpeg
def test_frames_refaz_quadros(tmp_path):
    doc = criar()
    cid = doc["id"]
    video = os.path.join(app.carousel_store.inputs_dir(cid), "video.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x568:d=3:r=10",
                    "-pix_fmt", "yuv420p", video], check=True)
    r = run(R.api_carousel_frames(cid, app._CarFramesBody(count=3)))
    j = esperar(r["job_id"], 60)
    assert j["status"] == "done", j
    novo = run(R.api_carousel_get(cid))
    com = [s["image"] for s in novo["slides"] if s["image"]]
    assert 1 <= len(com) <= 3 and all(n.startswith("frame-") for n in com)
    assert all(a["kind"] == "frame" for a in run(R.api_carousel_assets(cid)))


# ── exportar ───────────────────────────────────────────────────────────────
def _render_falso(ok=True, reason=None):
    chamadas = []

    class RenderError(Exception):
        pass

    def render_slides(doc, resolver, slide_ids=None, fmt="jpg", fmt_ratio=None):
        chamadas.append(("slides", slide_ids, fmt, fmt_ratio))
        return [(s["id"], b"IMG-" + s["id"].encode()) for s in doc["slides"]
                if slide_ids is None or s["id"] in slide_ids]

    def export_zip(doc, resolver, fmt="jpg", fmt_ratio=None):
        chamadas.append(("zip", fmt, fmt_ratio))
        path = os.path.join(app.carousel_store.base_dir(), "teste.zip")
        with zipfile.ZipFile(path, "w") as z:
            for n, s in enumerate(doc["slides"], 1):
                z.writestr(f"x/x-{n:02d}.{fmt}", b"IMG")
        return path

    return types.SimpleNamespace(render_available=lambda: (ok, reason), render_slides=render_slides,
                                 export_zip=export_zip, RenderError=RenderError, chamadas=chamadas)


def test_export_503_sem_render_e_com_render_indisponivel(monkeypatch):
    cid = criar()["id"]
    http(lambda: R.api_carousel_export(cid, "jpg", "", ""), 503)             # módulo ausente
    fake = _render_falso(False, "O Ego Browser não está aberto.")
    monkeypatch.setattr(app, "_car_render_module", lambda: fake)
    e = http(lambda: R.api_carousel_export(cid, "jpg", "", ""), 503)
    assert e.detail == "O Ego Browser não está aberto."
    c = run(R.api_carousel_config())
    assert c["render"] == {"ok": False, "reason": "O Ego Browser não está aberto."}


def test_export_zip_e_imagem_unica(monkeypatch):
    doc = criar()
    cid = doc["id"]
    fake = _render_falso()
    monkeypatch.setattr(app, "_car_render_module", lambda: fake)
    assert run(R.api_carousel_config())["render"] == {"ok": True, "reason": None}
    r = run(R.api_carousel_export(cid, "png", "1:1", ""))
    assert isinstance(r, FileResponse) and r.media_type == "application/zip"
    assert r.background is not None and fake.chamadas[-1] == ("zip", "png", "1:1")
    assert zipfile.ZipFile(r.path).namelist()
    run(r.background())                                                # remove o tmp
    assert not os.path.exists(r.path)
    sid = doc["slides"][2]["id"]
    one = run(R.api_carousel_export(cid, "jpg", "", sid))
    assert isinstance(one, Response) and one.body == b"IMG-" + sid.encode()
    assert one.media_type == "image/jpeg" and "-03.jpg" in one.headers["content-disposition"]
    http(lambda: R.api_carousel_export(cid, "jpg", "", "naoexiste"), 404)
    http(lambda: R.api_carousel_export(cid, "gif", "", ""), 400)
    http(lambda: R.api_carousel_export(cid, "jpg", "2:3", ""), 400)


def test_export_render_error_vira_502(monkeypatch):
    cid = criar()["id"]
    fake = _render_falso()

    def falha(*a, **k):
        raise fake.RenderError("Não consegui desenhar o slide.")

    fake.export_zip = falha
    monkeypatch.setattr(app, "_car_render_module", lambda: fake)
    e = http(lambda: R.api_carousel_export(cid, "jpg", "", ""), 502)
    assert e.detail == "Não consegui desenhar o slide."


# ── compartilhar ───────────────────────────────────────────────────────────
def test_share_leitura_copy_e_desativar():
    doc = criar()
    cid = doc["id"]
    nome = run(R.api_carousel_asset_upload(cid, up(PNG), "upload"))["name"]
    solto = run(R.api_carousel_asset_upload(cid, up(PNG), "upload"))["name"]
    doc = app.carousel_store.patch_server(cid, lambda d: d["slides"][0].update(image=nome))
    s = run(R.api_carousel_share(cid, app._CarShareBody(enabled=True)))
    assert s["enabled"] and s["token"] and s["url"] == f"/c/{s['token']}"
    tok = s["token"]
    pub = run(R.api_carousel_share_get(tok))
    assert pub["id"] == cid and "usage" not in pub and "source" not in pub and "analysis" not in pub
    assert tok not in json.dumps(pub)
    assert isinstance(run(R.api_carousel_share_asset(tok, nome)), FileResponse)
    http(lambda: R.api_carousel_share_asset(tok, "../carousel.json"), 404)
    http(lambda: R.api_carousel_share_asset(tok, solto), 404)        # só as imagens usadas nos slides
    # "Duplicar para mim": vale para qualquer sessão; a cópia é de quem clicou
    da_equipe = run(app.api_carousel_share_copy(tok, request=EQUIPE))["id"]
    cpe = app.carousel_store.get(da_equipe)
    assert cpe["owner"] == "public" and app.carousel_identities.get(cpe["identity_id"])["owner"] == "public"
    novo = run(app.api_carousel_share_copy(tok, request=ADMIN))["id"]
    cp = run(R.api_carousel_get(novo))
    assert cp["source_carousel_id"] == cid and cp["share"]["enabled"] is False and cp["owner"] == "admin"
    orig = run(R.api_carousel_get(cid))
    assert orig["share"]["copies"] == 2 and orig["version"] == doc["version"]   # sem conflito no editor
    # desligar mata o link
    off = run(R.api_carousel_share(cid, app._CarShareBody(enabled=False)))
    assert off == {"enabled": False, "token": None, "url": None}
    http(lambda: R.api_carousel_share_get(tok), 404)
    http(lambda: app.api_carousel_share_copy(tok, request=ADMIN), 404)
    http(lambda: R.api_carousel_share_get("tokeninventado"), 404)


def test_share_export_usa_o_mesmo_render(monkeypatch):
    doc = criar()
    tok = run(R.api_carousel_share(doc["id"], app._CarShareBody(enabled=True)))["token"]
    fake = _render_falso()
    monkeypatch.setattr(app, "_car_render_module", lambda: fake)
    r = run(R.api_carousel_share_export(tok, "jpg", "", ""))
    assert isinstance(r, FileResponse)
    run(r.background())


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_export_recusa_navegacao_vinda_de_outro_site(monkeypatch, site):
    # O render é serializado por um lock global: uma página de fora que abrisse
    # o export do link compartilhado em série (com a sessão Lax de quem a
    # visitasse) enfileirava renders e esgotava o pool de threads.
    doc = criar()
    tok = run(R.api_carousel_share(doc["id"], app._CarShareBody(enabled=True)))["token"]
    fake = _render_falso()
    monkeypatch.setattr(app, "_car_render_module", lambda: fake)
    fora = types.SimpleNamespace(headers={"sec-fetch-site": site, "sec-fetch-mode": "navigate"})
    e = http(lambda: app.api_carousel_share_export(tok, "zip", "", "", request=fora), 403)
    assert "própria tela" in e.detail
    http(lambda: app.api_carousel_export(doc["id"], "zip", "", "", request=fora), 403)
    assert fake.chamadas == []                                    # nenhum render começou
    # endereço digitado / favorito (none) e navegador sem Sec-Fetch seguem valendo
    for req in (types.SimpleNamespace(headers={"sec-fetch-site": "none"}),
                types.SimpleNamespace(headers={})):
        r = run(app.api_carousel_share_export(tok, "jpg", "", "", request=req))
        assert isinstance(r, FileResponse)
        run(r.background())


# ── permissões: middleware e router ────────────────────────────────────────
from starlette.datastructures import QueryParams


class _MwReq:
    def __init__(self, path, method="GET"):
        self.method = method
        self.headers = {}
        self.cookies = {}
        self.url = types.SimpleNamespace(path=path)
        self.query_params = QueryParams("")
        self.state = types.SimpleNamespace()


def _sessao_falsa(role):
    """Só o que o porteiro lê da sessão: .usuario.is_admin e .usuario.id."""
    if role is None:
        return None
    return types.SimpleNamespace(usuario=types.SimpleNamespace(id=1, is_admin=(role == "admin")))


def _guard(path, role, monkeypatch, method="GET", modulos=None):
    """Roda o porteiro com uma sessão falsa do papel dado. Troca os três pontos que o
    middleware usa para falar com contas (plano, seção 9): validar o cookie, conferir o
    CSRF (aqui sempre válido — o CSRF tem teste próprio) e os módulos da pessoa.
    `modulos` None = o padrão de quem a equipe cria hoje (todas as abas concedíveis)."""
    from contas import modulos as contas_modulos
    if modulos is None:
        modulos = (contas_modulos.chaves() if role == "admin"
                   else contas_modulos.PADRAO_NOVO_USUARIO)
    monkeypatch.setattr(app, "_sessao_do_request", lambda r: _sessao_falsa(role))
    monkeypatch.setattr(app, "_csrf_valido", lambda r, s: True)
    monkeypatch.setattr(app, "_modulos_da_sessao", lambda s: frozenset(modulos))
    chegou = []

    async def call_next(req):
        chegou.append(True)
        return "OK"

    resp = run(app._auth_and_csrf_guard(_MwReq(path, method), call_next))
    return resp, bool(chegou)


@pytest.mark.parametrize("path", [
    "/api/carousel", "/api/carousel/config", "/api/carousel/abcdef012345",
    "/api/carousel/abcdef012345/assets/up-1.png", "/api/carousel/abcdef012345/ai/score",
    "/api/carousel/job/abc", "/api/carousel-identities",
])
def test_middleware_v2_deixa_a_equipe_usar_carrosseis(path, monkeypatch):
    """v2: a equipe cria e edita os próprios carrosséis (dono checado na rota)."""
    for role in ("public", "admin"):
        resp, chegou = _guard(path, role, monkeypatch, "POST")
        assert chegou and resp == "OK", role


@pytest.mark.parametrize("path", ["/api/admin/ia", "/api/admin/ia/uso", "/api/admin/ia/testar-prompt"])
def test_middleware_fecha_configuracoes_de_ia_para_a_equipe(path, monkeypatch):
    resp, chegou = _guard(path, "public", monkeypatch, "POST")
    assert not chegou and resp.status_code == 403
    resp, chegou = _guard(path, "admin", monkeypatch, "POST")
    assert chegou and resp == "OK"


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/social/status"), ("POST", "/api/social/collect"),
    ("POST", "/api/social/collect-urls"), ("GET", "/api/social/job/abc"),
    ("GET", "/api/social/datasets"), ("GET", "/api/social/dataset/abc"),
    ("GET", "/api/social/thumb"), ("GET", "/api/social/media"), ("POST", "/api/social/fetch"),
    ("POST", "/api/social/export"), ("POST", "/api/social/comments"),
    ("GET", "/api/social/export-file/x.csv"),
])
def test_middleware_fecha_redes_sociais_para_a_equipe_mesmo_com_todos_os_modulos(
        method, path, monkeypatch):
    """As rotas /api/social/* não conferem admin sozinhas (`_require_social`):
    usam a sessão logada do Instagram do dono, e quem fecha é o porteiro.
    Equipe com TODOS os módulos concedíveis continua barrada."""
    from contas import modulos as contas_modulos
    resp, chegou = _guard(path, "public", monkeypatch, method,
                          modulos=list(contas_modulos.CONCEDIVEIS))
    assert not chegou and resp.status_code == 403, (method, path)
    resp, chegou = _guard(path, "admin", monkeypatch, method)
    assert chegou and resp == "OK"


def test_modulo_redes_sociais_e_segunda_tranca_de_api_social():
    # Sem a linha do porteiro, o catálogo ainda barra (módulo só-admin).
    from contas import modulos as contas_modulos
    todos = frozenset(contas_modulos.CONCEDIVEIS)
    assert contas_modulos.bloqueio("/api/social/collect", todos, False) == "redes-sociais"
    assert contas_modulos.bloqueio("/api/social/collect", frozenset(), True) is None


@pytest.mark.parametrize("path", ["/api/carousel-share/tok", "/api/carousel-share/tok/assets/a.png",
                                  "/api/carousel-share/tok/copy"])
def test_middleware_libera_share_para_quem_tem_o_modulo_carrosseis(path, monkeypatch):
    """O link compartilhado (/api/carousel-share/*) abre para o admin e para
    quem tem o módulo Carrosséis — não mais para "qualquer sessão": com os
    módulos por conta, quem não tem a aba recebe 403 aqui também (de propósito,
    plano seção 2: o /c/<token> é página do módulo)."""
    from contas import modulos as contas_modulos
    for role in ("public", "admin"):
        resp, chegou = _guard(path, role, monkeypatch, modulos=["carrosseis"])
        assert chegou and resp == "OK", role
    sem = [m for m in contas_modulos.PADRAO_NOVO_USUARIO if m != "carrosseis"]
    for mods in ([], sem):
        resp, chegou = _guard(path, "public", monkeypatch, modulos=mods)
        assert not chegou and resp.status_code == 403
        assert "Carrosséis" in json.loads(resp.body)["detail"]


@pytest.mark.parametrize("path", ["/api/carousel", "/api/carousel/abcdef012345",
                                  "/api/carousel-identities"])
def test_middleware_equipe_sem_o_modulo_carrosseis_e_barrada(path, monkeypatch):
    """Permissão por aba: sem o módulo "carrosseis", a API dele fecha para a pessoa."""
    from contas import modulos as contas_modulos
    sem = [m for m in contas_modulos.PADRAO_NOVO_USUARIO if m != "carrosseis"]
    resp, chegou = _guard(path, "public", monkeypatch, "POST", modulos=sem)
    assert not chegou and resp.status_code == 403
    assert "Carrosséis" in json.loads(resp.body)["detail"]


def test_middleware_sem_sessao_401(monkeypatch):
    for path in ("/api/carousel", "/api/carousel-share/tok"):
        resp, chegou = _guard(path, None, monkeypatch)
        assert not chegou and resp.status_code == 401


class _AccReq:
    def __init__(self, role, path, cid=None):
        self.state = types.SimpleNamespace(role=role)
        self.path_params = {"cid": cid} if cid else {}
        self.url = types.SimpleNamespace(path=path)


def test_router_checa_o_dono_do_carrossel():
    deps = [d.dependency for d in app._car_router.dependencies]
    assert app._car_access in deps
    do_admin = criar()["id"]
    app._car_access(_AccReq("admin", "/x", do_admin))
    with pytest.raises(HTTPException) as e:                 # equipe não vê o do admin (404, não 403)
        app._car_access(_AccReq("public", "/api/carousel/" + do_admin, do_admin))
    assert e.value.status_code == 404
    app.carousel_store.patch_server(do_admin, lambda d: d.update(owner="public"))
    app._car_access(_AccReq("public", "/x", do_admin))        # agora é da equipe
    app._car_access(_AccReq("admin", "/x", do_admin))         # o admin vê todos
    assert not app._car_share_router.dependencies          # share fica aberto a qualquer sessão
    admin_deps = [d.dependency for d in app._car_admin_router.dependencies]
    assert app._require_admin in admin_deps


def test_todas_as_rotas_de_carrossel_estao_registradas():
    rotas = {(m, r.path) for r in app.app.routes if "carousel" in getattr(r, "path", "")
             for m in r.methods}
    esperadas = {
        ("GET", "/api/carousel/config"), ("GET", "/api/carousel"), ("POST", "/api/carousel"),
        ("GET", "/api/carousel/job/{job_id}"), ("POST", "/api/carousel/job/{job_id}/cancel"),
        ("GET", "/api/carousel/{cid}"), ("PUT", "/api/carousel/{cid}"),
        ("DELETE", "/api/carousel/{cid}"), ("POST", "/api/carousel/{cid}/duplicate"),
        ("GET", "/api/carousel/{cid}/assets"), ("POST", "/api/carousel/{cid}/assets"),
        ("GET", "/api/carousel/{cid}/assets/{name}"), ("POST", "/api/carousel/{cid}/frames"),
        ("POST", "/api/carousel/{cid}/images/generate"),
        ("POST", "/api/carousel/{cid}/ai/rewrite"), ("POST", "/api/carousel/{cid}/ai/translate"),
        ("POST", "/api/carousel/{cid}/ai/covers"), ("POST", "/api/carousel/{cid}/ai/score"),
        ("POST", "/api/carousel/{cid}/ai/optimize"), ("POST", "/api/carousel/{cid}/ai/caption"),
        ("GET", "/api/carousel/{cid}/export"), ("POST", "/api/carousel/{cid}/share"),
        ("GET", "/api/carousel-share/{token}"), ("POST", "/api/carousel-share/{token}/copy"),
        ("GET", "/api/carousel-share/{token}/assets/{name}"),
    }
    assert esperadas <= rotas


# ── adaptadores ────────────────────────────────────────────────────────────
def test_adaptador_transcribe_usa_fila_modelo_e_devolve_texto(monkeypatch):
    eventos = []

    class Sem:
        def __enter__(self):
            eventos.append("entrou")

        def __exit__(self, *a):
            eventos.append("saiu")

    monkeypatch.setattr(app, "_transcribe_sem", Sem())
    monkeypatch.setattr(app, "_media_utilizavel", lambda p, precisa_audio=True: (True, ""))
    monkeypatch.setattr(app, "_load_model", lambda n: f"modelo:{n}")
    visto = {}

    def one(path, model, lang, task):
        visto.update(path=path, model=model, lang=lang, task=task)
        return {"text": "  olá mundo  "}

    monkeypatch.setattr(app, "_transcribe_one", one)
    subs = []
    assert app._carousel_transcribe("/x/v.mp4", "turbo", "pt", subs.append) == {
        "text": "olá mundo", "segments": [], "duration": 0.0}
    assert visto == {"path": "/x/v.mp4", "model": "modelo:turbo", "lang": "pt", "task": "transcribe"}
    assert eventos == ["entrou", "saiu"] and subs == ["Transcrevendo…"]


def test_adaptador_transcribe_rejeita_modelo_e_midia_invalida(monkeypatch):
    with pytest.raises(ValueError, match="Modelo inválido"):
        app._carousel_transcribe("/x/v.mp4", "gigante", "pt")
    monkeypatch.setattr(app, "_media_utilizavel", lambda p, precisa_audio=True: (False, "sem áudio"))
    with pytest.raises(ValueError, match="sem áudio"):
        app._carousel_transcribe("/x/v.mp4", "turbo", "pt")


def test_adaptadores_validate_url_e_load_transcript(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        app._carousel_validate_url("http://127.0.0.1/x")
    monkeypatch.setattr(app, "RESULTS_DIR", str(tmp_path))
    with pytest.raises(ValueError):
        app._carousel_load_transcript("nada.mp4")
    with pytest.raises(ValueError):
        app._carousel_load_transcript("../x")


def test_configure_carousel_injeta_todas_as_dependencias():
    app._configure_carousel()
    d = carousel.deps()
    assert set(d) == {"transcribe", "download_social", "download_generic", "is_social_url",
                      "validate_url", "load_transcript", "download_sem"}
    assert d["transcribe"] is app._carousel_transcribe and d["download_sem"] is app._download_sem


def test_lifespan_zera_jobs_velhos(tmp_path, monkeypatch):
    doc = criar()
    app.carousel_store.patch_server(doc["id"], lambda d: d.update(status="gerando_imagens"))
    monkeypatch.setattr(app, "CAROUSELS_DIR", app.carousel_store.base_dir())   # o lifespan religa o base dir
    monkeypatch.setattr(app, "VIDEOS_DIR", str(tmp_path / "videos"))           # idem para Vídeos salvos
    # e para Roteiros: o boot marca como erro os roteiros "gerando" — no banco REAL, isso
    # quebrava a geração em andamento de quem usava o app enquanto a suíte rodava (volta 5)
    monkeypatch.setattr(app, "ROTEIROS_DIR", str(tmp_path / "roteiros"))

    async def go():
        async with app._lifespan(app.app):
            pass
    monkeypatch.setattr(app, "_reset_stale_on_boot", lambda: None)
    monkeypatch.setattr(app, "_contas_no_boot", lambda: None)
    monkeypatch.setattr(app, "_configure_subscriptions", lambda: None)
    monkeypatch.setattr(app.subscriptions, "start_poller", lambda: None)
    monkeypatch.setattr(app.subscriptions, "stop_poller", lambda: None)
    # o boot também reconcilia os jobs da API v1 e liga a fila de webhooks — nos arquivos REAIS
    # (api_jobs.json, webhook_deliveries.json): um job vivo do servidor virava "falhou" e saía
    # webhook (revisão, volta 6)
    monkeypatch.setattr(app, "_api_jobs_reconcile_on_boot", lambda: None)
    monkeypatch.setattr(app.webhooks, "start", lambda *a, **k: None)
    monkeypatch.setattr(app.webhooks, "stop", lambda *a, **k: None)
    try:
        run(go())
    finally:
        app.videos_db.set_base_dir(None)
        app.roteiros_db.set_base_dir(None)
    assert os.path.isfile(tmp_path / "videos" / "videos.db")                  # o boot cria o banco
    assert run(R.api_carousel_get(doc["id"]))["status"] == "pronto"
    assert carousel.deps()["transcribe"] is app._carousel_transcribe


# ── .env, cache-busting e storage ──────────────────────────────────────────
def test_env_e_lido_no_topo_do_modulo():
    fonte = open(os.path.join(_ROOT, "whisper-app.py"), encoding="utf-8").read()
    i_env = fonte.index("carousel_config.load_env_file(")
    assert i_env < fonte.index('os.environ.get("WHISPER_MAX_UPLOAD_MB"')


def test_pagina_carrosseis_versiona_os_estaticos():
    out = app._render_page("carrosseis", app.auth.ROLE_ADMIN).body.decode()
    for nome in ("carousel.css", "carousel-slide.js", "carousel.js", "carousel-editor.js",
                 "carousel-lista.js", "carousel-criar.js", "carousel-editor-panels.js"):
        assert re.search(rf'/static/{re.escape(nome)}\?v=\d+', out), nome


def test_paginas_v2_carrosseis_abertas_e_admin_ia_fechada():
    q = QueryParams("carrossel=tokenvalido123")
    assert app._page_redirect_for("/carrosseis", app.auth.ROLE_PUBLIC, q) is None
    assert app._page_redirect_for("/carrosseis", app.auth.ROLE_PUBLIC) is None
    assert app._page_redirect_for("/admin/ia", app.auth.ROLE_PUBLIC) == "/transcricoes"
    assert app._page_redirect_for("/admin/ia/uso", app.auth.ROLE_PUBLIC) == "/transcricoes"
    assert app._page_redirect_for("/admin/ia/uso", app.auth.ROLE_ADMIN) is None
    assert app._page_redirect_for("/enviar", app.auth.ROLE_PUBLIC, q) == "/transcricoes"


def test_storage_conhece_a_categoria_carrosseis():
    import storage
    cat = storage.CATEGORIAS["carousels"]
    assert cat["regeneravel"] is False and cat["pasta"].endswith(os.path.join(".whisper_data", "carousels"))


def test_carrossel_da_equipe_nao_le_transcricao_que_virou_privada(monkeypatch):
    """Revisão (itens privados): o job lê depois do pedido; o item pode ter virado privado."""
    monkeypatch.setattr(app, "_load_result_files", lambda f: {"text": "texto da aula"})
    vis = {"v": app.VIS_PRIVATE}
    monkeypatch.setattr(app, "_load_history", lambda: [{"file": "aula.mp4", "status": "done", "visibility": vis["v"]}])
    monkeypatch.setattr(app, "_load_media", lambda: [])
    with pytest.raises(ValueError):
        app._carousel_load_transcript("aula.mp4", user=app.auth.ROLE_PUBLIC)
    assert app._carousel_load_transcript("aula.mp4", user=app.auth.ROLE_ADMIN) == "texto da aula"
    vis["v"] = app.VIS_PUBLIC
    assert app._carousel_load_transcript("aula.mp4", user=app.auth.ROLE_PUBLIC) == "texto da aula"


def test_carrossel_da_equipe_nao_le_pelo_provisorio_de_mesmo_stem(monkeypatch, tmp_path):
    """Revisão volta 3: o provisório público (mesmo stem) não abre a transcrição privada."""
    up = tmp_path / "up"
    up.mkdir()
    (up / "abcd1234_download.mp4").write_bytes(b"x")
    monkeypatch.setattr(app, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(app, "_load_history", lambda: [
        {"file": "abcd1234_download.webm", "status": "done", "visibility": app.VIS_PRIVATE}])
    monkeypatch.setattr(app, "_load_media", lambda: [
        {"file": "abcd1234_download.mp4", "status": "processing", "visibility": app.VIS_PUBLIC}])
    monkeypatch.setattr(app, "_load_result_files", lambda f: {"text": "TEXTO PRIVADO DO ADMIN"})
    with pytest.raises(ValueError):
        app._carousel_load_transcript("abcd1234_download.mp4", user=app.auth.ROLE_PUBLIC)
