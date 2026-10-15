"""Processamento de um link: baixar → transcrever → frames-chave → análise (Claude) → .md.

Roda dentro de um job de carousel.jobs (thread, etapas, cancelamento). A linha do vídeo já
existe (state='processing') antes do job começar, então a biblioteca mostra o card na hora e
um reinício no meio vira erro com "Tentar de novo" (repo.reset_stale).

Falha na análise NÃO perde o vídeo: ele fica salvo com transcrição e frames, sem categoria,
com o aviso em `analysis_error` e o botão "Analisar de novo".
"""
from __future__ import annotations

import contextlib
import logging
import os
import shutil

from . import analyze, db, deps, markdown, repo

log = logging.getLogger("videos.pipeline")

FEATURE_TRANSCRICAO = "Vídeos salvos — transcrição"
N_FRAMES = 6
FRAME_MAX_W = 720
VIDEO_EXTS = (".mp4", ".mov", ".webm", ".mkv", ".m4v")

STEPS = [
    ("baixar", "Buscando vídeo"),
    ("transcrever", "Transcrevendo áudio"),
    ("frames", "Capturando frames-chave"),
    ("analisar", "Lendo a tela e categorizando"),
    ("salvar", "Salvando o arquivo .md"),
]
REANALYZE_STEPS = STEPS[3:]


class PipelineError(Exception):
    """Erro com mensagem pronta para a tela."""


def media_dir(video_id: int) -> str:
    return os.path.join(db.media_root(), str(int(video_id)))


def frame_path(video_id: int, name: str) -> str:
    return os.path.join(media_dir(video_id), "frames", name)


def _clean_msg(e: Exception) -> str:
    try:
        from carousel.llm import sanitize
        msg = sanitize(str(e) or type(e).__name__)
    except Exception:  # noqa: BLE001
        msg = str(e) or type(e).__name__
    return msg.strip()[:300] or "Erro desconhecido."


# ── etapas ─────────────────────────────────────────────────────────────────
def _download(video_id: int, url: str, job) -> dict:
    d = deps()
    validate, baixar = d.get("validate_url"), d.get("download")
    if baixar is None:
        raise PipelineError("O download de redes sociais não está disponível nesta instalação.")
    if validate is not None:
        validate(url)
    dest = os.path.join(media_dir(video_id), "download")
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest, exist_ok=True)
    job.sub("Baixando vídeo e legenda…")
    sem = d.get("download_sem")
    try:
        with (sem if sem is not None else contextlib.nullcontext()):
            res = baixar(url, dest) or {}
    except PipelineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PipelineError(f"Não consegui baixar o vídeo: {_clean_msg(e)}") from None
    videos = [f for f in (res.get("files") or [])
              if isinstance(f, str) and os.path.isfile(f) and f.lower().endswith(VIDEO_EXTS)]
    if not videos:
        raise PipelineError("O link não trouxe um vídeo (posts só de foto não entram aqui).")
    origem = max(videos, key=os.path.getsize)
    ext = os.path.splitext(origem)[1].lower()
    final = os.path.join(media_dir(video_id), "video" + ext)
    for antigo in os.listdir(media_dir(video_id)):
        if antigo.startswith("video."):
            os.unlink(os.path.join(media_dir(video_id), antigo))
    shutil.move(origem, final)
    shutil.rmtree(dest, ignore_errors=True)
    from carousel import frames
    try:
        dur = frames.probe_duration(final)
    except Exception:  # noqa: BLE001
        dur = float(res.get("duration") or 0)
    author = (res.get("author") or "").strip()
    if author and not author.startswith("@"):
        author = "@" + author
    repo.save_download(video_id, author=author, caption=res.get("caption") or "",
                       duration=dur, video_file=os.path.basename(final), title="")
    return {"path": final, "duration": dur, "caption": res.get("caption") or "",
            "title": res.get("title") or "", "author": author}


def _transcribe(video_id: int, path: str, user: str, job) -> list[dict]:
    from carousel import ai, aiconfig
    from carousel import deps as car_deps
    tr = ai.transcriber(FEATURE_TRANSCRICAO, user)
    b = aiconfig.get().get("transcribe") or {}
    if tr.provider == "internal" and not (b.get("url") or "").strip() \
            and car_deps().get("transcribe") is None:
        raise PipelineError("A transcrição não está disponível nesta instalação.")
    lang = repo.get_settings().get("language") or "auto"
    job.sub("Na fila de transcrição…")
    try:
        res = tr.transcribe(path, None, lang, on_sub=lambda s: job.sub(s)) or {}
    except Exception as e:  # noqa: BLE001
        raise PipelineError(f"A transcrição falhou: {_clean_msg(e)}") from None
    linhas = [{"start": float(s.get("start") or 0), "text": (s.get("text") or "").strip()}
              for s in (res.get("segments") or []) if (s.get("text") or "").strip()]
    texto = (res.get("text") or "").strip()
    if not linhas and texto:
        linhas = [{"start": 0.0, "text": texto}]
    repo.save_transcript(video_id, linhas, "" if lang == "auto" else lang)
    return linhas


def frame_times(duration: float, n: int = N_FRAMES) -> list[float]:
    dur = max(0.0, float(duration or 0))
    if dur <= 0:
        return [0.0]
    n = max(1, min(n, int(dur) or 1))
    return [round(dur * (i + 0.5) / n, 2) for i in range(n)]


def _frames(video_id: int, path: str, duration: float, job) -> list[dict]:
    from carousel import frames
    pasta = os.path.join(media_dir(video_id), "frames")
    shutil.rmtree(pasta, ignore_errors=True)
    os.makedirs(pasta, exist_ok=True)
    out = []
    tempos = frame_times(duration)
    for i, t in enumerate(tempos, 1):
        job.check_cancel()
        job.sub(f"Frame {i} de {len(tempos)}")
        nome = f"frame-{i:02d}.jpg"
        try:
            frames.export_frame(path, t, os.path.join(pasta, nome), max_w=FRAME_MAX_W)
        except Exception as e:  # noqa: BLE001 — um frame ruim não derruba o vídeo
            log.warning("frame %s do vídeo %s falhou: %s", i, video_id, type(e).__name__)
            continue
        out.append({"t": t, "file": nome, "caption": ""})
    repo.save_frames(video_id, out)
    return out


def _resolve_category(res: analyze.VideoAnalysis, categories: list[dict]) -> int | None:
    alvo = (res.category or "").strip().lower()
    if alvo:
        for c in categories:
            if c["name"].strip().lower() == alvo:
                return c["id"]
    nome = (res.new_category_name or "").strip()
    if nome:
        for c in categories:
            if c["name"].strip().lower() == nome.lower():
                return c["id"]
        try:
            return repo.create_category(nome, res.new_category_description or "",
                                        created_by="ai")["id"]
        except repo.Invalid:
            for c in repo.list_categories():
                if c["name"].strip().lower() == nome.lower():
                    return c["id"]
    return None


def _fallback_title(video_id: int) -> None:
    """Sem análise: título a partir da legenda, ou 'Vídeo de @autor'."""
    v = repo.get_video(video_id)
    if not v or (v.get("title") or "").strip():
        return
    primeira = next((ln.strip() for ln in (v.get("caption") or "").splitlines() if ln.strip()), "")
    titulo = primeira[:80] or (f"Vídeo de {v['author']}" if v.get("author") else
                               f"Vídeo do {repo.PLATFORMS.get(v['platform'], 'link')}")
    repo.patch_video(video_id, {"title": titulo})


def _analyze(video_id: int, user: str, job) -> bool:
    """True se a análise deu certo. Falha fica registrada em analysis_error."""
    v = repo.get_video(video_id)
    frames = [{"path": frame_path(video_id, f["file"]), "t": f["t"]} for f in v["frames"]
              if os.path.isfile(frame_path(video_id, f["file"]))]
    categorias = repo.list_categories()
    job.sub("Enviando transcrição e frames para a IA…")
    try:
        res = analyze.run(user=user, video_id=video_id, transcript=v["transcript"],
                          caption=v.get("caption") or "", categories=categorias,
                          extra_prompt=repo.get_settings().get("prompt") or "", frames=frames)
    except Exception as e:  # noqa: BLE001
        msg = _clean_msg(e)
        repo.save_analysis_error(video_id, msg)
        job.warn(f"A análise pela IA falhou: {msg}")
        _fallback_title(video_id)
        return False
    captions = [""] * len(v["frames"])
    for note in res.frames or []:
        if 1 <= note.index <= len(captions):
            captions[note.index - 1] = note.caption
    repo.save_analysis(video_id, title=res.title or v.get("title") or "", summary=res.summary,
                       category_id=_resolve_category(res, categorias), tags=res.tags,
                       tools=res.tools, links=res.links, ocr=res.on_screen_text,
                       frame_captions=captions)
    if not (repo.get_video(video_id).get("title") or "").strip():
        _fallback_title(video_id)
    return True


def _finish(video_id: int, job) -> dict:
    job.step("salvar")
    repo.set_state(video_id, "ready")
    try:
        markdown.sync(video_id)
    except Exception as e:  # noqa: BLE001 — o vídeo está salvo no banco; o .md é cópia
        job.warn(f"Não consegui gravar o .md: {_clean_msg(e)}")
    v = repo.get_video(video_id)
    return {"video_id": video_id, "analysis_error": v.get("analysis_error")}


# ── jobs ───────────────────────────────────────────────────────────────────
def run(job, video_id: int, url: str, user: str) -> dict:
    """Pipeline completo. Erro fatal: state='error' com a mensagem (e relança)."""
    from carousel.jobs import Cancelled
    job.set_steps(STEPS)
    try:
        job.step("baixar")
        baixado = _download(video_id, url, job)
        job.step("transcrever")
        _transcribe(video_id, baixado["path"], user, job)
        job.step("frames")
        _frames(video_id, baixado["path"], baixado["duration"], job)
        job.step("analisar")
        _analyze(video_id, user, job)
        return _finish(video_id, job)
    except Cancelled:
        repo.set_state(video_id, "error", "Processamento cancelado.")
        raise
    except Exception as e:
        repo.set_state(video_id, "error", _clean_msg(e))
        raise


def run_reanalyze(job, video_id: int, user: str) -> dict:
    """Só a análise e o .md, com a transcrição e os frames já salvos."""
    from carousel.jobs import Cancelled
    job.set_steps(REANALYZE_STEPS)
    try:
        job.step("analisar")
        _analyze(video_id, user, job)
        return _finish(video_id, job)
    except Cancelled:
        repo.set_state(video_id, "ready")
        raise
    except Exception as e:
        repo.set_state(video_id, "ready")
        repo.save_analysis_error(video_id, _clean_msg(e))
        raise


def remove_media(video_id: int) -> None:
    shutil.rmtree(media_dir(video_id), ignore_errors=True)
