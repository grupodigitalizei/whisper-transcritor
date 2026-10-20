"""Orquestra a criação de um carrossel (§3 do plano): ler -> preparar -> roteiro -> salvar -> abrir.

Handoff §7.1: transcrição pelo provedor configurado (ai.transcriber), roteiro pelo prompt do
admin (script.generate_script + ai.text "Gerar carrossel"), imagens por IA com o prompt base
(ai.image "Fotos na criação"). Sem IA de texto configurada (e sem CARROSSEL_LLM=fake): modo
manual. O score não é mais pedido à IA na criação (o navegador calcula).

run_create(job, req) roda dentro de um job (carousel.jobs). Nunca loga texto do
usuário em nível info e nunca inclui chaves em mensagens.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import time
from urllib.parse import urlparse

from . import ai, frames, images, jobs, store
from .jobs import Cancelled
from .script import generate_script, image_prompt
from .source import (MAX_PHOTOS, MIN_PHOTO_SLIDES, MSG_LINK_FALHOU, CreateRequest, SourceError,
                     build_text, check_enough, fetch_link, load_library_transcript,
                     prepare_photos, transcribe_full)
from .styles import distribute
from .writer import MSG_MANUAL, montar_documento, roteiro_manual

__all__ = ["CreateRequest", "run_create"]

log = logging.getLogger("carousel.create")

DEFAULT_SLIDES = 7
FEATURE_GERAR = "Gerar carrossel"
FEATURE_FOTOS = "Fotos na criação"


def _clean(e: Exception) -> str:
    msg = re.sub(r"sk-ant-[\w-]+", "***", str(e) or type(e).__name__)
    return msg[:500]


def _put(src: str, dest: str) -> None:
    """Hardlink quando possível, senão cópia."""
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)


def _add_warning(cid: str, msg: str) -> None:
    def fn(d):
        src = d.setdefault("source", {})
        src.setdefault("warnings", []).append(msg)
    store.patch_server(cid, fn)


def run_create(job, req: CreateRequest) -> str:
    tmp = tempfile.mkdtemp(prefix="carousel-src-")
    try:
        return _run(job, req, tmp, lambda c: _set_cid(job, c))
    except Cancelled:
        if job.carousel_id:
            try:
                store.delete(job.carousel_id)
            except Exception:  # noqa: BLE001
                log.warning("não consegui apagar o carrossel cancelado")
        raise
    except Exception as e:  # noqa: BLE001
        cid = job.carousel_id
        if cid:
            msg = _clean(e)
            try:
                def fn(d):
                    d["status"] = "erro"
                    d["error"] = msg
                store.patch_server(cid, fn)
            except Exception:  # noqa: BLE001
                log.warning("não consegui marcar o carrossel com erro")
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _set_cid(job, cid):
    job.carousel_id = cid


def _platform(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower() if url else ""
    if not host:
        return None
    for chave, nome in (("instagram", "instagram"), ("tiktok", "tiktok"), ("youtu", "youtube"),
                        ("facebook", "facebook"), ("fb.watch", "facebook"), ("twitter", "x"),
                        ("x.com", "x"), ("threads", "threads"), ("linkedin", "linkedin")):
        if chave in host:
            return nome
    return "outro"


def _source_type(req, kinds: list[str]) -> str:
    if req.source_type:
        return req.source_type
    for k in ("link", "video", "audio", "photos", "text"):
        if k in kinds:
            return k
    return "text"


def _file_size(path) -> int | None:
    try:
        return os.path.getsize(path) if path else None
    except OSError:
        return None


def _run(job, req, tmp, set_cid) -> str:
    avisos: list[str] = []

    def aviso(msg):
        avisos.append(msg)
        job.warn(msg)

    # ── 1. ler ────────────────────────────────────────────────────────────
    job.step("ler")
    req.validate()
    texto_colado = (req.text or "").strip()
    notas = (req.notes or "").strip()
    video = req.video_path or None
    audio = req.audio_path or None
    fotos = [p for p in (req.photo_paths or []) if p]
    legenda, titulo_link = "", ""
    tem_midia_enviada = bool(video or audio)
    outro_conteudo = bool(texto_colado or fotos or req.transcript_from or notas)

    if (req.reel_url or "").strip() and not tem_midia_enviada:
        try:
            r = fetch_link(req.reel_url.strip(), os.path.join(tmp, "dl"))
            video = r["videos"][0] if r["videos"] else None
            audio = r["audios"][0] if (r["audios"] and not video) else None
            fotos = (fotos + r["photos"]) if not video else fotos
            legenda, titulo_link = r["caption"], r["title"]
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            if not outro_conteudo:
                raise SourceError(_clean(e)) from e
            aviso(MSG_LINK_FALHOU if texto_colado else
                  "Não consegui baixar o link; usei o restante do conteúdo.")
    if len(fotos) > MAX_PHOTOS:
        aviso(f"Usei só as primeiras {MAX_PHOTOS} fotos.")
        fotos = fotos[:MAX_PHOTOS]

    biblioteca = ""
    if req.transcript_from:
        biblioteca = load_library_transcript(req.transcript_from, getattr(req, "user", None))
    job.check_cancel()

    # ── 2. preparar ───────────────────────────────────────────────────────
    job.step("preparar")
    transcrito, tr_info = "", {}
    alvo = video or audio
    if alvo:
        try:
            tr_info = transcribe_full(alvo, req.whisper_model, req.whisper_language, job, req.user)
            transcrito = tr_info["text"]
        except Exception as e:  # noqa: BLE001
            if not (texto_colado or fotos or biblioteca or legenda or notas):
                raise SourceError(f"Não consegui transcrever: {_clean(e)}") from e
            aviso("Não consegui transcrever o vídeo/áudio; usei o restante do conteúdo.")
        job.check_cancel()   # a transcrição não é interrompida; o resultado é descartado aqui
    transcricao = "\n\n".join(t for t in (biblioteca, transcrito) if t)
    imgs_b64, av = prepare_photos(fotos, os.path.join(tmp, "llm")) if fotos else ([], [])
    for m in av:
        aviso(m)
    texto = build_text(transcricao, legenda, texto_colado)
    check_enough("\n\n".join(t for t in (texto, notas) if t), imgs_b64)
    job.check_cancel()

    # ── 3. roteiro ────────────────────────────────────────────────────────
    job.step("roteiro")
    fonte_fotos = req.source_type == "photos" and bool(fotos)
    qtd = max(MIN_PHOTO_SLIDES, len(fotos)) if fonte_fotos else DEFAULT_SLIDES
    llm = ai.text(FEATURE_GERAR, req.user)
    if llm.available():
        res = generate_script(texto, notas, req.tone, req.language, qtd, req.style, imgs_b64, llm)
        roteiro, usage, w_writer, manual = res["slides"], res["usage"], res["warnings"], False
        gen_prov, gen_model = llm.provider, llm.model
    else:   # sem IA de texto: modo manual divide o texto cru (sem os rótulos das seções)
        plano = "\n\n".join(t for t in (transcricao, legenda, texto_colado, notas) if t.strip())
        roteiro, manual = roteiro_manual(plano, req.language), True
        usage, w_writer = {"input_tokens": 0, "output_tokens": 0}, [MSG_MANUAL]
        gen_prov, gen_model = "manual", None
    for w in w_writer:
        job.warn(w)
    avisos.extend(w_writer)

    # ── 4. salvar ─────────────────────────────────────────────────────────
    job.step("salvar")
    modo = req.image_source
    provider = None
    if fonte_fotos and modo != "none":
        modo = "manual"          # fonte "fotos": uma foto por slide
    if modo == "print" and not video:
        aviso("Sem vídeo, não há quadros para usar; o carrossel ficou sem imagens.")
        modo = "none"
    elif modo == "manual" and not fotos:
        aviso("Nenhuma foto enviada; o carrossel ficou sem imagens.")
        modo = "none"
    elif modo == "ai":
        provider = ai.image(FEATURE_FOTOS, req.user)
        if not provider.available():
            aviso("A geração de imagens por IA não está configurada; o carrossel ficou sem imagens.")
            modo, provider = "none", None

    kinds = [k for k, ok in (("link", bool(req.reel_url and not tem_midia_enviada and
                                           (legenda or titulo_link or video or audio or fotos))),
                             ("video", bool(video)), ("audio", bool(audio and not video)),
                             ("photos", bool(fotos)), ("transcript", bool(biblioteca)),
                             ("text", bool(texto_colado))) if ok]
    segmentos = list(tr_info.get("segments") or [])
    stype = _source_type(req, kinds)
    url = (req.reel_url or "").strip()
    fonte = {
        "type": stype, "url": url or None, "platform": _platform(url),
        "original_author": None, "file_name": req.file_name or None,
        "file_size": _file_size(req.video_path or req.audio_path),
        "duration_sec": tr_info.get("duration"),
        "text": texto_colado if stype == "text" and texto_colado else None,
        "photo_count": len(fotos), "notes": notas or None,
        "whisper_model": tr_info.get("model"), "language": req.whisper_language if alvo else None,
        "imported_at": time.time(), "transcript_chars": len(transcricao), "kinds": kinds,
        "segments_count": len(segmentos),
    }
    fonte = {k: v for k, v in fonte.items() if v is not None}
    n_slides = len(roteiro.slides) if manual else len(roteiro)
    generated = {"provider": gen_prov, "model": gen_model, "style": req.style, "tone": req.tone,
                 "slides": n_slides, "at": time.time()}
    legado = {"name": req.name, "handle": req.handle} if not req.identity_id else None
    doc = montar_documento(
        roteiro, style=req.style, fmt=req.format, image_source=modo, language=req.language,
        source=fonte, usage=usage, warnings=avisos, manual=manual, reel_url=(url or None),
        owner=req.user, identity_id=req.identity_id or None, tone=req.tone,
        generated=generated, identity=legado)
    cid = store.create(doc)
    set_cid(cid)
    job.check_cancel()

    _save_inputs(cid, video, audio, fotos, transcricao, texto_colado, legenda, segmentos)

    n = len(doc["slides"])
    mapa: dict[int, str] = {}   # índice do slide -> nome do asset
    post_warns: list[str] = []
    if modo == "print":
        try:
            frs = frames.extract_best(video, store.assets_dir(cid), k=3)
            for i, fr in zip(distribute(n, len(frs)), frs):
                mapa[i] = fr["name"]
        except Exception as e:  # noqa: BLE001
            log.warning("quadros não extraídos: %s", type(e).__name__)
            post_warns.append("Não consegui extrair quadros do vídeo; o carrossel ficou sem imagens.")
            modo = "none"
    elif modo == "manual":
        mapa.update(_save_photos(cid, fotos[:n], tmp, post_warns))
    avatar_nome = _save_avatar(cid, req.avatar_path, post_warns) if legado is not None else None
    job.check_cancel()

    for w in post_warns:
        job.warn(w)

    def aplicar(d):
        slides = d.get("slides") or []
        for i, sl in enumerate(slides):
            if modo in ("print", "manual"):
                if i in mapa:
                    sl["image"] = mapa[i]
                    if modo == "print":
                        sl.setdefault("design", {})["imageOffsetY"] = 50
                else:
                    sl.setdefault("design", {})["imageMode"] = "none"
        d["image_source"] = modo
        if avatar_nome:
            d.setdefault("identity", {})["avatar"] = avatar_nome
        if post_warns:
            d.setdefault("source", {}).setdefault("warnings", []).extend(post_warns)
        if modo == "ai":
            d["status"] = "gerando_imagens"
            d["image_progress"] = {"done": 0, "total": len(slides), "errors": 0}
    store.patch_server(cid, aplicar)

    # ── 5. abrir ──────────────────────────────────────────────────────────
    job.step("abrir")
    result = {"carousel_id": cid}
    if modo == "ai":
        provider.carousel_id = cid
        result["images_job"] = _start_ai(cid, provider)
    else:
        store.patch_server(cid, lambda d: d.update(status="pronto", error=None))
    job.result = result
    return cid


def _save_inputs(cid, video, audio, fotos, transcricao, texto, legenda, segmentos=None):
    d = store.inputs_dir(cid)
    if segmentos:   # transcrição com minutagem: [{"start": float, "text": str}]
        with open(os.path.join(d, "segments.json"), "w", encoding="utf-8") as fh:
            json.dump(segmentos, fh, ensure_ascii=False)
    for src, base in ((video, "video"), (audio, "audio")):
        if src and os.path.isfile(src):
            _put(src, os.path.join(d, base + os.path.splitext(src)[1].lower()))
    for i, p in enumerate(fotos, 1):
        if os.path.isfile(p):
            _put(p, os.path.join(d, f"photo-{i:02d}{os.path.splitext(p)[1].lower()}"))
    for nome, corpo in (("transcript.txt", transcricao), ("texto.txt", texto), ("legenda.txt", legenda)):
        if corpo:
            with open(os.path.join(d, nome), "w", encoding="utf-8") as fh:
                fh.write(corpo)


def _asset_bytes(path, tmp, i):
    """(bytes, ext) da imagem; converte para JPEG se o formato não for aceito."""
    with open(path, "rb") as fh:
        data = fh.read()
    ext = store.sniff_image(data)
    if ext is None:
        dest = frames.downscale_image(path, os.path.join(tmp, f"conv-{i:02d}.jpg"))
        with open(dest, "rb") as fh:
            data = fh.read()
        ext = "jpg"
    return data, ext


def _save_photos(cid, fotos, tmp, warns) -> dict:
    mapa = {}
    for i, p in enumerate(fotos):
        try:
            data, ext = _asset_bytes(p, tmp, i)
            mapa[i] = store.save_asset(cid, data, "up", ext)
        except Exception as e:  # noqa: BLE001
            log.warning("foto %d não salva: %s", i + 1, type(e).__name__)
            warns.append(f"Não consegui usar a foto {i + 1}.")
    return mapa


def _save_avatar(cid, path, warns):
    if not path:
        return None
    try:
        data, ext = _avatar_bytes(path)
        return store.save_asset(cid, data, "avatar", ext)
    except Exception as e:  # noqa: BLE001
        log.warning("avatar não salvo: %s", type(e).__name__)
        warns.append("Não consegui usar a foto de perfil.")
        return None


def _avatar_bytes(path):
    with open(path, "rb") as fh:
        data = fh.read()
    ext = store.sniff_image(data)
    if ext is None:
        raise ValueError("avatar não é uma imagem aceita")
    return data, ext


def _start_ai(cid, provider) -> str:
    def target(j):
        try:
            images.generate_missing(
                j, cid, get_doc=store.get, patch=store.patch_server,
                save_asset=lambda c, data, ext: store.save_asset(c, data, "ai", ext),
                provider=provider, prompt_fn=image_prompt)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            msg = _clean(e)

            def fn(d):
                d["status"] = "pronto"
                p = dict(d.get("image_progress") or {})
                p["error"] = msg
                d["image_progress"] = p
            try:
                store.patch_server(cid, fn)
            except Exception:  # noqa: BLE001
                pass
            raise
    return jobs.start("images", target, carousel_id=cid)
