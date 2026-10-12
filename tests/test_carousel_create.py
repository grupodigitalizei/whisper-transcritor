"""Testes de carousel.create.run_create — sem rede; adaptadores falsos."""
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import carousel  # noqa: E402
from carousel import images, jobs, store  # noqa: E402
from carousel.create import CreateRequest, run_create  # noqa: E402
from carousel.source import SourceError  # noqa: E402

TEXTO = ("A rotina matinal muda o seu dia. Acordar cedo ajuda a pensar com calma. "
         "Beber água logo ao acordar hidrata o corpo. Movimentar-se dez minutos libera energia. "
         "Planejar o dia evita correria. Desligar o celular reduz a ansiedade.")
TRANSCRICAO = ("Hoje vamos falar de produtividade. Primeiro, organize as tarefas. "
               "Depois, foque em uma coisa por vez. Por fim, descanse bem.")

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                  reason="ffmpeg ausente")


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    monkeypatch.delenv("CARROSSEL_IMAGEM_PROVIDER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GAMMA_API_KEY", raising=False)
    store.set_base_dir(tmp_path / "carousels")
    antigo = dict(carousel.deps())
    carousel.deps().clear()
    yield
    carousel.deps().clear()
    carousel.deps().update(antigo)
    store.set_base_dir(None)


def _job():
    return jobs.Job("create")


def _png(path, rgb=(200, 30, 30)):
    Path(path).write_bytes(images._png(40, 30, rgb))
    return str(path)


def _fila():
    """transcribe falso: registra chamadas e usa on_sub."""
    chamadas = []

    def tr(path, model, language, on_sub):
        chamadas.append((path, model, language))
        if on_sub:
            on_sub("Transcrevendo…")
        return TRANSCRICAO
    return tr, chamadas


def _aguarda(cid, status="pronto", t=10):
    fim = time.time() + t
    while time.time() < fim:
        d = store.get(cid)
        if d and d["status"] == status:
            return d
        time.sleep(0.05)
    return store.get(cid)


# ── texto ──────────────────────────────────────────────────────────────────
def test_texto_puro_gera_documento_pronto():
    job = _job()
    cid = run_create(job, CreateRequest(text=TEXTO, name="Ana", handle="@ana"))
    d = store.get(cid)
    assert d["status"] == "pronto" and len(d["slides"]) == 7
    assert d["identity"]["name"] == "Ana" and d["image_source"] == "none"
    assert d["source"]["kinds"] == ["text"]
    assert job.result == {"carousel_id": cid} and job.carousel_id == cid
    assert os.path.isfile(os.path.join(store.inputs_dir(cid), "texto.txt"))


def test_etapas_na_ordem():
    vistas = []

    class J(jobs.Job):
        def step(self, key, label=None):
            vistas.append(key)
            super().step(key, label)
    run_create(J("create"), CreateRequest(text=TEXTO))
    assert vistas == ["ler", "preparar", "roteiro", "salvar", "abrir"]


def test_texto_curto_erro_e_nada_criado():
    with pytest.raises(SourceError, match="Conteúdo insuficiente"):
        run_create(_job(), CreateRequest(text="curto"))
    assert store.list_summaries() == []


def test_sem_chave_anthropic_modo_manual(monkeypatch):
    monkeypatch.delenv("CARROSSEL_LLM")
    job = _job()
    cid = run_create(job, CreateRequest(text=TEXTO))
    d = store.get(cid)
    assert d["analysis"]["gerado_sem_ia"] is True and d["score"] is None
    assert any("modo manual" in w for w in d["source"]["warnings"])
    assert any("modo manual" in w for w in job.warnings)
    assert d["status"] == "pronto"
    assert not d["title"].startswith("[") and d["slides"][0]["title"].startswith("A rotina")


# ── link ───────────────────────────────────────────────────────────────────
def _falha(url, dest):
    raise RuntimeError("login obrigatório")


def test_link_falha_com_texto_continua_com_aviso():
    carousel.configure(validate_url=lambda u: None, is_social_url=lambda u: True,
                       download_social=_falha)
    job = _job()
    cid = run_create(job, CreateRequest(reel_url="https://instagram.com/reel/x", text=TEXTO))
    d = store.get(cid)
    assert d["status"] == "pronto"
    assert "Não consegui baixar o link; usei só o texto colado." in d["source"]["warnings"]
    assert d["source"]["reel_url"] == "https://instagram.com/reel/x"
    assert "link" not in d["source"]["kinds"]


def test_link_falha_sem_texto_erro_com_mensagem_do_downloader():
    carousel.configure(validate_url=lambda u: None, is_social_url=lambda u: True,
                       download_social=_falha)
    with pytest.raises(SourceError, match="login obrigatório"):
        run_create(_job(), CreateRequest(reel_url="https://instagram.com/reel/x"))
    assert store.list_summaries() == []


def test_link_url_invalida_e_texto_continua():
    def bad(u):
        raise ValueError("URL não permitida.")
    carousel.configure(validate_url=bad)
    job = _job()
    cid = run_create(job, CreateRequest(reel_url="http://127.0.0.1/x", text=TEXTO))
    assert any("Não consegui baixar" in w for w in job.warnings)
    assert store.get(cid)["status"] == "pronto"


def test_link_social_baixa_video_legenda_e_transcreve(tmp_path):
    tr, chamadas = _fila()
    usados = []

    def social(url, dest):
        v = os.path.join(dest, "v.mp4")
        Path(v).write_bytes(b"video")
        return {"files": [v], "title": "Post", "caption": "Legenda do post muito legal #dica"}

    class Sem:
        def __enter__(self):
            usados.append(1)

        def __exit__(self, *a):
            pass
    carousel.configure(validate_url=lambda u: None, is_social_url=lambda u: True,
                       download_social=social, download_sem=Sem(), transcribe=tr)
    cid = run_create(_job(), CreateRequest(reel_url="https://instagram.com/reel/x",
                                           whisper_model="base", whisper_language="pt"))
    d = store.get(cid)
    assert usados == [1] and d["source"]["kinds"] == ["link", "video"]
    assert chamadas[0][1:] == ("base", "pt")
    ins = store.inputs_dir(cid)
    assert sorted(os.listdir(ins)) == ["legenda.txt", "transcript.txt", "video.mp4"]
    assert Path(ins, "legenda.txt").read_text(encoding="utf-8").startswith("Legenda do post")


def test_link_ignorado_quando_ha_video_enviado(tmp_path):
    tr, chamadas = _fila()
    carousel.configure(validate_url=lambda u: pytest.fail("não deveria baixar"), transcribe=tr)
    v = tmp_path / "up.mp4"
    v.write_bytes(b"x")
    cid = run_create(_job(), CreateRequest(reel_url="https://instagram.com/reel/x",
                                           video_path=str(v), image_source="none"))
    assert chamadas[0][0] == str(v) and store.get(cid)["status"] == "pronto"


def test_fotos_baixadas_de_post_de_fotos_viram_photo_paths(tmp_path):
    def social(url, dest):
        ps = [_png(os.path.join(dest, f"f{i}.png"), (i * 40, 10, 10)) for i in range(3)]
        return {"files": ps, "title": "Fotos", "caption": "Texto grande o bastante para o carrossel funcionar."}
    carousel.configure(validate_url=lambda u: None, is_social_url=lambda u: True, download_social=social)
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg ausente")
    cid = run_create(_job(), CreateRequest(reel_url="https://instagram.com/p/x", image_source="manual"))
    d = store.get(cid)
    assert d["source"]["kinds"] == ["link", "photos"]
    ups = [s["image"] for s in d["slides"] if s["image"]]
    assert len(ups) == 3 and all(n.startswith("up-") for n in ups)


# ── transcrição ────────────────────────────────────────────────────────────
def test_video_usa_transcribe_e_grava_transcript(tmp_path):
    tr, chamadas = _fila()
    carousel.configure(transcribe=tr)
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    subs = []

    class J(jobs.Job):
        def sub(self, label, pct=None):
            subs.append(label)
            super().sub(label, pct)
    cid = run_create(J("create"), CreateRequest(video_path=str(v), whisper_model="small",
                                                whisper_language="auto"))
    d = store.get(cid)
    assert chamadas == [(str(v), "small", "auto")]
    assert subs[:2] == ["Na fila de transcrição…", "Transcrevendo…"]
    assert d["source"]["kinds"] == ["video"] and d["source"]["transcript_chars"] == len(TRANSCRICAO)
    ins = store.inputs_dir(cid)
    assert Path(ins, "transcript.txt").read_text(encoding="utf-8") == TRANSCRICAO
    assert os.path.isfile(os.path.join(ins, "video.mp4"))


def test_audio_e_transcript_from_biblioteca(tmp_path):
    tr, chamadas = _fila()
    carousel.configure(transcribe=tr, load_transcript=lambda f: f"Da biblioteca {f}: " + "palavra " * 10)
    a = tmp_path / "a.mp3"
    a.write_bytes(b"x")
    cid = run_create(_job(), CreateRequest(audio_path=str(a), transcript_from="arq.txt"))
    d = store.get(cid)
    assert d["source"]["kinds"] == ["audio", "transcript"]
    assert "Da biblioteca arq.txt" in Path(store.inputs_dir(cid), "transcript.txt").read_text(encoding="utf-8")


def test_transcricao_falha_sem_outro_conteudo_erro(tmp_path):
    def tr(*a):
        raise RuntimeError("modelo indisponível")
    carousel.configure(transcribe=tr)
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    with pytest.raises(SourceError, match="modelo indisponível"):
        run_create(_job(), CreateRequest(video_path=str(v)))
    assert store.list_summaries() == []


def test_transcricao_falha_com_texto_segue_com_aviso(tmp_path):
    def tr(*a):
        raise RuntimeError("x")
    carousel.configure(transcribe=tr)
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    job = _job()
    cid = run_create(job, CreateRequest(video_path=str(v), text=TEXTO))
    assert store.get(cid)["status"] == "pronto" and job.warnings


# ── imagens ────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def video_sintetico(tmp_path_factory):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg ausente")
    p = str(tmp_path_factory.mktemp("vid") / "t.mp4")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=360x640:rate=10:duration=8", "-pix_fmt", "yuv420p", p],
                   check=True, capture_output=True)
    return p


@needs_ffmpeg
def test_print_gera_3_frames_e_liga_aos_slides(video_sintetico):
    tr, _ = _fila()
    carousel.configure(transcribe=tr)
    cid = run_create(_job(), CreateRequest(video_path=video_sintetico, image_source="print"))
    d = store.get(cid)
    n = len(d["slides"])
    assert n == 7 and d["image_source"] == "print" and d["status"] == "pronto"
    com = [i for i, s in enumerate(d["slides"]) if s["image"]]
    assert com == [0, n // 2, n - 1]
    assert all(d["slides"][i]["image"].startswith("frame-") for i in com)
    assert all(d["slides"][i]["design"]["imageOffsetY"] == 50 for i in com)
    sem = [s for i, s in enumerate(d["slides"]) if i not in com]
    assert sem and all(s["design"]["imageMode"] == "none" for s in sem)
    assert len([a for a in store.list_assets(cid) if a.startswith("frame-")]) == 3


def test_print_sem_video_cai_para_none():
    job = _job()
    cid = run_create(job, CreateRequest(text=TEXTO, image_source="print"))
    d = store.get(cid)
    assert d["image_source"] == "none" and any("Sem vídeo" in w for w in d["source"]["warnings"])
    assert all(not s["image"] for s in d["slides"])


@needs_ffmpeg
def test_manual_com_fotos_na_ordem(tmp_path):
    fotos = [_png(tmp_path / f"{i}.png", (i * 50, 0, 0)) for i in range(1, 4)]
    cid = run_create(_job(), CreateRequest(text=TEXTO, photo_paths=fotos, image_source="manual"))
    d = store.get(cid)
    assert d["source"]["kinds"] == ["photos", "text"]
    imgs = [s["image"] for s in d["slides"]]
    assert all(imgs[i] and imgs[i].startswith("up-") for i in range(3))
    assert imgs[3:] == [None] * 4
    assert all(s["design"]["imageMode"] == "none" for s in d["slides"][3:])
    ins = os.listdir(store.inputs_dir(cid))
    assert {"photo-01.png", "photo-02.png", "photo-03.png"} <= set(ins)


def test_manual_sem_fotos_cai_para_none():
    cid = run_create(_job(), CreateRequest(text=TEXTO, image_source="manual"))
    d = store.get(cid)
    assert d["image_source"] == "none" and d["source"]["warnings"]


def test_ai_com_fake_provider_termina_pronto(monkeypatch):
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    monkeypatch.setenv("CARROSSEL_MAX_IMAGENS_IA", "3")
    job = _job()
    cid = run_create(job, CreateRequest(text=TEXTO, image_source="ai"))
    assert store.get(cid)["image_progress"] is not None
    d = _aguarda(cid)
    assert d["status"] == "pronto", d
    ais = [s["image"] for s in d["slides"] if s["image"]]
    assert len(ais) == 3 and all(a.startswith("ai-") for a in ais)
    assert d["image_progress"]["done"] == 3 and d["image_progress"]["errors"] == 0
    assert d["image_source"] == "ai" and "images_job" in job.result


def test_ai_sem_provider_avisa_e_vira_none():
    job = _job()
    cid = run_create(job, CreateRequest(text=TEXTO, image_source="ai"))
    d = store.get(cid)
    assert d["status"] == "pronto" and d["image_source"] == "none"
    assert any("imagens por IA" in w for w in job.warnings)


# ── avatar ─────────────────────────────────────────────────────────────────
def test_avatar_vira_asset(tmp_path):
    av = _png(tmp_path / "av.png")
    cid = run_create(_job(), CreateRequest(text=TEXTO, avatar_path=av))
    d = store.get(cid)
    assert d["identity"]["avatar"].startswith("avatar-")
    assert store.asset_path(cid, d["identity"]["avatar"])


def test_avatar_invalido_vira_aviso(tmp_path):
    p = tmp_path / "av.png"
    p.write_bytes(b"nao e imagem")
    cid = run_create(_job(), CreateRequest(text=TEXTO, avatar_path=str(p)))
    d = store.get(cid)
    assert (d.get("identity") or {}).get("avatar") is None and any("foto de perfil" in w for w in d["source"]["warnings"])


# ── cancelamento e erro ────────────────────────────────────────────────────
@pytest.mark.parametrize("etapa", ["preparar", "roteiro", "salvar", "abrir"])
def test_cancelamento_entre_etapas_apaga_carrossel(etapa):
    class J(jobs.Job):
        def step(self, key, label=None):
            if key == etapa:
                self.cancel_requested = True
            super().step(key, label)
    with pytest.raises(jobs.Cancelled):
        run_create(J("create"), CreateRequest(text=TEXTO))
    assert store.list_summaries() == []


def test_cancelamento_durante_transcricao_descarta_resultado(tmp_path):
    job = _job()

    def tr(path, model, language, on_sub):
        job.cancel_requested = True   # pedido chega durante a transcrição; ela termina
        return TRANSCRICAO
    carousel.configure(transcribe=tr)
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    with pytest.raises(jobs.Cancelled):
        run_create(job, CreateRequest(video_path=str(v)))
    assert store.list_summaries() == []


def test_cancelamento_apos_criar_apaga(monkeypatch):
    job = _job()
    orig = store.patch_server

    def patch(cid, fn):
        job.cancel_requested = True
        return orig(cid, fn)
    monkeypatch.setattr(store, "patch_server", patch)
    with pytest.raises(jobs.Cancelled):
        run_create(job, CreateRequest(text=TEXTO))
    assert store.list_summaries() == []


def test_erro_depois_de_criar_marca_erro(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("falha com sk-ant-abc123 no meio")
    monkeypatch.setattr("carousel.create._save_inputs", boom)
    job = _job()
    with pytest.raises(RuntimeError):
        run_create(job, CreateRequest(text=TEXTO))
    [r] = store.list_summaries()
    d = store.get(r["id"])
    assert d["status"] == "erro" and "sk-ant" not in d["error"] and "***" in d["error"]


def test_roda_pelo_jobs_start_e_cancela_pendente():
    jid = jobs.start("create", lambda j: run_create(j, CreateRequest(text=TEXTO)))
    fim = time.time() + 10
    while time.time() < fim and jobs.get(jid)["status"] == "running":
        time.sleep(0.05)
    snap = jobs.get(jid)
    assert snap["status"] == "done" and snap["result"] == store.list_summaries()[0]["id"]
