"""Entrada do carrossel: link, vídeo, áudio, fotos e texto -> texto final + mídias.

Nada aqui conhece o whisper-app: tudo que depende do app entra por
carousel.configure(...) (carousel.deps()). Contratos dos adaptadores, que a
tarefa D1 implementa em whisper-app.py:

    transcribe(path: str, model: str, language: str,
               on_sub: Callable[[str], None] | None) -> str | dict
        Transcreve um arquivo de vídeo OU áudio (extrair o áudio do vídeo é
        problema do adaptador) e devolve o texto — ou, melhor, um dict
        {"text": str, "segments": [{"start": float, "text": str}], "duration": float}
        para guardar a minutagem (inputs/segments.json). É o "Whisper interno" da
        configuração de IA; com outro provedor configurado, ele nem é chamado. Deve chamar
        on_sub("Transcrevendo…") quando sair da fila e começar de fato; antes
        disso o carrossel já mostra "Na fila de transcrição…". Cuida da própria
        fila (_transcribe_sem); o carrossel NÃO segura download_sem aqui.
    download_social(url: str, dest_dir: str) -> {"files": [caminhos], "title": str,
                    "extras": {...}, "caption"?: str}
        Já devolve com o download feito em dest_dir (o carrossel envolve a
        chamada em `with download_sem`). `extras` segue social.medialink
        (capa/legendas/meta: caminhos); `caption` é o texto do post, se houver.
    download_generic(url: str, dest_dir: str) -> {"files": [...], "title": str}
    is_social_url(url: str) -> bool
    validate_url(url: str) -> None   (levanta exceção com mensagem em PT-BR se inválida)
    load_transcript(filename: str) -> str   (transcrição já existente na biblioteca)
    download_sem                      (context manager que limita downloads simultâneos)

Todos levantam exceção em caso de falha; a mensagem vai para o usuário (PT-BR,
sem segredos). Adaptador ausente => SourceError com texto claro.
"""
from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
from dataclasses import dataclass, field

from . import aiconfig, deps, frames
from .styles import FORMATS, STYLES, TONES
from .writer import MIN_CHARS, MSG_INSUFICIENTE

log = logging.getLogger("carousel.source")

MAX_PHOTOS = 10
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi")
AUDIO_EXTS = (".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac", ".flac")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")
IMAGE_SOURCES = ("print", "none", "ai", "manual")
SOURCE_TYPES = ("link", "video", "audio", "text", "photos")
USERS = ("admin", "public")
MIN_PHOTO_SLIDES = 3
MSG_LINK_FALHOU = "Não consegui baixar o link; usei só o texto colado."


class SourceError(Exception):
    """Erro de entrada com mensagem pronta para o usuário (PT-BR)."""


@dataclass
class CreateRequest:
    reel_url: str = ""
    text: str = ""
    video_path: str | None = None
    audio_path: str | None = None
    photo_paths: list = field(default_factory=list)   # até 10
    avatar_path: str | None = None
    name: str = ""
    handle: str = ""
    style: str = "editorial"
    format: str = "4:5"
    image_source: str = "none"      # print | none | ai | manual
    language: str = "pt-BR"
    whisper_model: str = "small"
    whisper_language: str = "auto"
    transcript_from: str | None = None   # arquivo de transcrição da biblioteca
    user: str = "admin"                  # papel de quem cria: admin | public (vira owner)
    tone: str = "educativo"              # styles.TONES
    notes: str = ""                      # anotações do autor ({{anotacoes}} do roteiro)
    identity_id: str | None = None       # referência à identidade (nunca copiar nome/@)
    source_type: str = ""                # link | video | audio | text | photos ("" = deduzido)
    file_name: str = ""                  # nome original do arquivo enviado (vídeo/áudio)

    def validate(self) -> None:
        if self.style not in STYLES:
            raise SourceError("Estilo inválido.")
        if self.format not in FORMATS:
            raise SourceError("Formato inválido.")
        if self.image_source not in IMAGE_SOURCES:
            raise SourceError("Origem de imagem inválida.")
        if len(self.photo_paths or []) > MAX_PHOTOS:
            raise SourceError(f"No máximo {MAX_PHOTOS} fotos.")
        if self.user not in USERS:
            raise SourceError("Usuário inválido.")
        if self.tone not in TONES:
            raise SourceError("Tom inválido.")
        if self.source_type and self.source_type not in SOURCE_TYPES:
            raise SourceError("Tipo de fonte inválido.")


def _need(nome: str, msg: str):
    fn = deps().get(nome)
    if fn is None:
        raise SourceError(msg)
    return fn


def _ext(path: str) -> str:
    return os.path.splitext(path)[1].lower()


# ── Link ───────────────────────────────────────────────────────────────────
def _caption_of(res: dict) -> str:
    """Legenda do post: res['caption'], ou extras['caption'] (texto/arquivo), ou 'description' do info.json."""
    cap = res.get("caption")
    if isinstance(cap, str) and cap.strip():
        return cap.strip()
    extras = res.get("extras") or {}
    cand = extras.get("caption") or extras.get("legenda")
    if isinstance(cand, str) and cand.strip():
        if os.path.isfile(cand):
            try:
                with open(cand, encoding="utf-8", errors="replace") as fh:
                    return fh.read().strip()
            except OSError:
                return ""
        return cand.strip()
    meta = extras.get("meta") or extras.get("metadata")
    if isinstance(meta, str) and os.path.isfile(meta):
        try:
            with open(meta, encoding="utf-8") as fh:
                d = json.load(fh)
            return str(d.get("description") or d.get("caption") or "").strip()
        except (OSError, ValueError, AttributeError):
            return ""
    return ""


def fetch_link(url: str, dest_dir: str) -> dict:
    """Baixa o link. Devolve {videos, audios, photos, title, caption}. Levanta SourceError/Exception."""
    validate = _need("validate_url", "O download de links não está disponível nesta instalação.")
    validate(url)
    os.makedirs(dest_dir, exist_ok=True)
    is_social = deps().get("is_social_url")
    if is_social is not None and is_social(url):
        baixar = _need("download_social", "O download de links sociais não está disponível nesta instalação.")
        sem = deps().get("download_sem")
        with (sem if sem is not None else contextlib.nullcontext()):
            res = baixar(url, dest_dir)
    else:
        baixar = _need("download_generic", "O download de links não está disponível nesta instalação.")
        res = baixar(url, dest_dir)
    res = res or {}
    files = [f for f in (res.get("files") or []) if isinstance(f, str) and os.path.isfile(f)]
    out = {"videos": [f for f in files if _ext(f) in VIDEO_EXTS],
           "audios": [f for f in files if _ext(f) in AUDIO_EXTS],
           "photos": [f for f in files if _ext(f) in IMAGE_EXTS],
           "title": str(res.get("title") or ""), "caption": _caption_of(res)}
    if not (out["videos"] or out["audios"] or out["photos"] or out["caption"]):
        raise SourceError("O link não trouxe vídeo, áudio, foto nem texto.")
    return out


# ── Transcrição ────────────────────────────────────────────────────────────
MSG_SEM_TRANSCRICAO = "A transcrição não está disponível nesta instalação."
FEATURE_TRANSCRICAO = "Transcrição de vídeo/áudio"


def transcribe_full(path: str, model: str, language: str, job=None, user: str = "admin",
                    carousel_id: str | None = None) -> dict:
    """Transcreve pelo provedor configurado (registra uso).
    -> {text, segments:[{start,text}], duration, provider, model}."""
    from . import ai
    tr = ai.transcriber(FEATURE_TRANSCRICAO, user, carousel_id)
    if tr.provider == "internal" and not ((aiconfig.get().get("transcribe") or {}).get("url") or "").strip():
        _need("transcribe", MSG_SEM_TRANSCRICAO)
    if job is not None:
        job.sub("Na fila de transcrição…")
    on_sub = (lambda s: job.sub(s)) if job is not None else None
    res = tr.transcribe(path, model, language, on_sub=on_sub) or {}
    return {"text": (res.get("text") or "").strip(), "segments": list(res.get("segments") or []),
            "duration": res.get("duration"), "provider": tr.provider, "model": tr.model}


def transcribe_media(path: str, model: str, language: str, job=None, user: str = "admin") -> str:
    """Só o texto (compatibilidade). Ver transcribe_full."""
    return transcribe_full(path, model, language, job, user)["text"]


def load_library_transcript(filename: str, user: str | None = None) -> str:
    """`user` é o papel de quem pediu o carrossel: o app confere de novo, na hora de ler, se a
    transcrição ainda é visível para ele (pode ter virado privada desde o pedido)."""
    fn = _need("load_transcript", "A biblioteca de transcrições não está disponível nesta instalação.")
    if user is None:
        return (fn(filename) or "").strip()
    try:
        return (fn(filename, user=user) or "").strip()
    except TypeError:            # adaptador antigo, sem o papel (testes, instalações sem acervo)
        return (fn(filename) or "").strip()


# ── Fotos ──────────────────────────────────────────────────────────────────
def prepare_photos(paths: list, work_dir: str) -> tuple[list, list]:
    """Reduz cada foto (≤1568 px, JPEG) e devolve (base64 list, avisos). Máx. MAX_PHOTOS."""
    b64s, avisos = [], []
    os.makedirs(work_dir, exist_ok=True)
    for i, p in enumerate(list(paths)[:MAX_PHOTOS], 1):
        try:
            dest = frames.downscale_image(p, os.path.join(work_dir, f"llm-{i:02d}.jpg"))
            with open(dest, "rb") as fh:
                b64s.append(base64.b64encode(fh.read()).decode("ascii"))
        except Exception as e:  # noqa: BLE001
            log.warning("foto %d não pôde ser preparada: %s", i, type(e).__name__)
            avisos.append(f"Não consegui usar a foto {i}.")
    return b64s, avisos


# ── Texto final ────────────────────────────────────────────────────────────
def build_text(transcript: str, caption: str, notes: str) -> str:
    """Conteúdo que vai em {{transcricao}}. `notes` aqui é o TEXTO colado na criação (as
    anotações do autor têm variável própria, {{anotacoes}}). Uma parte só entra sem rótulo."""
    partes = [(rotulo, (corpo or "").strip()) for rotulo, corpo in
              (("TRANSCRIÇÃO", transcript), ("LEGENDA DO POST", caption), ("TEXTO ENVIADO", notes))]
    partes = [(r, c) for r, c in partes if c]
    if len(partes) == 1:
        return partes[0][1]
    return "\n\n".join(f"[{r}]\n{c}" for r, c in partes)


def check_enough(texto: str, imagens: list) -> None:
    if len((texto or "").strip()) < MIN_CHARS and not imagens:
        raise SourceError(MSG_INSUFICIENTE)
