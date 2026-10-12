"""Persistência JSON por carrossel: .whisper_data/carousels/<cid>/{carousel.json,inputs/,assets/}.

Escrita atômica (tmp + os.replace), lock por cid e versão otimista.
Não importa whisper-app.
"""
from __future__ import annotations

import copy
import hmac
import json
import os
import secrets
import shutil
import tempfile
import threading
import time
import uuid

from .schema import CarouselUpdate, new_carousel_id, valid_asset_name, valid_cid

_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_BASE = os.path.join(_REPO_DIR, ".whisper_data", "carousels")
_base_dir: str | None = None

DOC_NAME = "carousel.json"
ALLOWED_EXTS = ("png", "jpg", "jpeg", "webp", "gif")
ASSET_KINDS = ("frame", "up", "ai", "avatar")
STALE_STATUSES = ("criando", "gerando_imagens")
MAX_HASHTAGS = 5
TRASH_TTL = 7 * 24 * 3600   # a lixeira guarda por 7 dias (o "Desfazer" do toast usa os primeiros segundos)


class VersionConflict(Exception):
    """A versão enviada difere da guardada (a rota responde 409)."""

    def __init__(self, expected, current):
        super().__init__(f"versão {expected} != {current}")
        self.expected = expected
        self.current = current


# ── Diretório base e locks ─────────────────────────────────────────────────
def set_base_dir(path):
    global _base_dir
    _base_dir = os.path.abspath(str(path)) if path else None


def base_dir():
    d = _base_dir or _DEFAULT_BASE
    os.makedirs(d, exist_ok=True)
    return d


_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _lock_for(cid):
    with _locks_guard:
        lk = _locks.get(cid)
        if lk is None:
            lk = _locks[cid] = threading.RLock()
        return lk


def _check_cid(cid):
    if not valid_cid(cid):
        raise ValueError(f"id de carrossel inválido: {cid!r}")
    return cid


def _cdir(cid):
    return os.path.join(base_dir(), _check_cid(cid))


def _doc_path(cid):
    return os.path.join(_cdir(cid), DOC_NAME)


# ── I/O atômico ────────────────────────────────────────────────────────────
def _atomic_write_json(path, data):
    """Grava JSON em tmp no mesmo diretório, fsync e os.replace (padrão do whisper-app)."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _atomic_write_bytes(path, data):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _read(cid):
    """Lê o documento (sem lock). None se não existe ou está ilegível."""
    try:
        with open(_doc_path(cid), "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _require(cid):
    doc = _read(cid)
    if doc is None:
        raise KeyError(f"carrossel não encontrado: {cid}")
    return doc


def _write(cid, doc):
    _atomic_write_json(_doc_path(cid), doc)


# ── CRUD ───────────────────────────────────────────────────────────────────
def create(doc):
    """Cria o carrossel e devolve o cid. Gera id novo (o id do doc, se houver, é ignorado)."""
    doc = copy.deepcopy(dict(doc))
    while True:
        cid = new_carousel_id()
        if not os.path.exists(_cdir(cid)):
            break
    now = time.time()
    doc["id"] = cid
    doc["version"] = 1
    doc.setdefault("created_at", now)
    doc["updated_at"] = now
    doc.setdefault("slides", [])
    with _lock_for(cid):
        os.makedirs(os.path.join(_cdir(cid), "inputs"), exist_ok=True)
        os.makedirs(os.path.join(_cdir(cid), "assets"), exist_ok=True)
        _write(cid, doc)
    return cid


def get(cid):
    """Documento (dict novo) ou None se não existe. cid inválido -> ValueError."""
    _check_cid(cid)
    with _lock_for(cid):
        return _read(cid)


def _all_cids():
    try:
        names = os.listdir(base_dir())
    except OSError:
        return []
    return [n for n in names if valid_cid(n)]


def owner_of(doc) -> str:
    """Papel dono do carrossel. Documentos anteriores ao v2 eram só do admin."""
    o = (doc or {}).get("owner")
    return o if o in ("admin", "public") else "admin"


def list_summaries(owner=None, include_deleted=False):
    """Resumo para a lista. owner=None: todos (admin); "public": só os da equipe."""
    out = []
    for cid in _all_cids():
        doc = get(cid)
        if not doc:
            continue
        if owner is not None and owner_of(doc) != owner:
            continue
        if doc.get("deleted_at") and not include_deleted:
            continue
        slides = doc.get("slides") or []
        first = None
        if slides and isinstance(slides[0], dict):
            s = slides[0]
            first = {k: s.get(k) for k in ("title", "body", "highlight", "kind", "design", "image")}
        thumb = None
        for s in slides:
            if isinstance(s, dict) and s.get("image"):
                thumb = s["image"]
                break
        out.append({
            "id": cid,
            "title": doc.get("title", ""),
            "status": doc.get("status"),
            "style": doc.get("style"),
            "format": doc.get("format"),
            "created_at": doc.get("created_at"),
            "updated_at": doc.get("updated_at"),
            "slide_count": len(slides),
            "first_slide": first,
            "thumb_asset": thumb,
            "owner": owner_of(doc),
            "identity_id": doc.get("identity_id"),
            "tone": doc.get("tone") or "educativo",
            "look": doc.get("look") or {},
            "share_enabled": bool((doc.get("share") or {}).get("enabled")),
            "share_token": (doc.get("share") or {}).get("token") if (doc.get("share") or {}).get("enabled") else None,
            "deleted_at": doc.get("deleted_at"),
        })
    out.sort(key=lambda d: d.get("updated_at") or 0, reverse=True)
    return out


def _check_asset_ref(name, where):
    if name is not None and not valid_asset_name(name):
        raise ValueError(f"nome de asset inválido em {where}: {name!r}")


def update(cid, payload: CarouselUpdate, *, expected_version=None):
    """Aplica os campos editáveis. Devolve a nova version (int).

    expected_version=None usa payload.version; se ambos forem None não há checagem.
    Levanta VersionConflict, KeyError (não existe) ou ValueError (asset inválido).
    """
    _check_cid(cid)
    if expected_version is None:
        expected_version = payload.version
    changes = payload.changes()
    with _lock_for(cid):
        doc = _require(cid)
        current = doc.get("version", 1)
        if expected_version is not None and expected_version != current:
            raise VersionConflict(expected_version, current)

        if "identity" in changes:
            _check_asset_ref(changes["identity"].get("avatar"), "identity.avatar")
        if "collab" in changes:
            _check_asset_ref(changes["collab"].get("avatar"), "collab.avatar")
        if "slides" in changes:
            for sl in changes["slides"]:
                _check_asset_ref(sl.get("image"), "slide.image")
            # Regra §5.5: durante a geração, não apaga imagem ai-* que o servidor acabou de gravar.
            if doc.get("status") == "gerando_imagens":
                atuais = {s.get("id"): s.get("image") for s in doc.get("slides") or []
                          if isinstance(s, dict)}
                for sl in changes["slides"]:
                    srv = atuais.get(sl.get("id"))
                    if sl.get("image") is None and isinstance(srv, str) and srv.startswith("ai-"):
                        sl["image"] = srv
        if "hashtags" in changes:
            changes["hashtags"] = list(changes["hashtags"] or [])[:MAX_HASHTAGS]
        for k, v in changes.items():
            doc[k] = v
        doc["version"] = current + 1
        doc["updated_at"] = time.time()
        _write(cid, doc)
        return doc["version"]


def patch_server(cid, fn):
    """Mutação feita pelo servidor: fn(doc) altera o dict no lugar (ou devolve outro dict).
    Roda sob o lock do cid, incrementa version e grava atomicamente. Devolve o doc novo.
    Se fn levantar, nada é gravado."""
    _check_cid(cid)
    with _lock_for(cid):
        doc = _require(cid)
        version = doc.get("version", 1)
        res = fn(doc)
        if isinstance(res, dict):
            doc = res
        doc["id"] = cid
        doc["version"] = version + 1
        doc["updated_at"] = time.time()
        _write(cid, doc)
        return copy.deepcopy(doc)


def delete(cid):
    """Apaga a pasta inteira. True se existia."""
    _check_cid(cid)
    with _lock_for(cid):
        d = _cdir(cid)
        if not os.path.isdir(d):
            return False
        shutil.rmtree(d)
    with _locks_guard:
        _locks.pop(cid, None)
    return True


def soft_delete(cid):
    """Manda para a lixeira (some da lista; restore() desfaz). Devolve deleted_at."""
    _check_cid(cid)
    with _lock_for(cid):
        doc = _require(cid)
        doc["deleted_at"] = time.time()
        share = doc.get("share") if isinstance(doc.get("share"), dict) else {}
        doc["share"] = {**share, "enabled": False, "token": None}   # link morre junto
        _write(cid, doc)
        return doc["deleted_at"]


def restore(cid):
    """Tira da lixeira. True se estava lá."""
    _check_cid(cid)
    with _lock_for(cid):
        doc = _require(cid)
        if not doc.get("deleted_at"):
            return False
        doc["deleted_at"] = None
        _write(cid, doc)
        return True


def purge_trash(now=None, ttl=TRASH_TTL):
    """Apaga de vez o que está na lixeira há mais de `ttl` segundos. Devolve os cids."""
    now = time.time() if now is None else now
    gone = []
    for cid in _all_cids():
        doc = get(cid)
        if doc and doc.get("deleted_at") and now - float(doc["deleted_at"]) > ttl:
            delete(cid)
            gone.append(cid)
    return gone


_PRIVATE_FIELDS = ("source", "usage", "analysis", "generated", "score", "error", "image_progress")


def duplicate(cid, owner=None, public_only=False):
    """Copia a pasta inteira para um novo cid (share desligado, '(cópia)' no título).
    owner: dono da cópia (quem duplicou); None mantém o do original.
    public_only: cópia feita pelo link compartilhado — leva só o que o link mostra (slides,
    visual, legenda e as imagens usadas nos slides); fica sem a fonte (inputs/, transcrição,
    anotações), uso e análise."""
    _check_cid(cid)
    with _lock_for(cid):
        src = _cdir(cid)
        if _read(cid) is None:
            raise KeyError(f"carrossel não encontrado: {cid}")
        while True:
            new = new_carousel_id()
            if not os.path.exists(_cdir(new)):
                break
        tmp = os.path.join(base_dir(), f".tmp_{uuid.uuid4().hex}")
        try:
            shutil.copytree(src, tmp)
            doc = _read_path(os.path.join(tmp, DOC_NAME))
            now = time.time()
            doc["id"] = new
            doc["version"] = 1
            doc["created_at"] = now
            doc["updated_at"] = now
            doc["share"] = {"enabled": False, "token": None, "copies": 0}
            doc["title"] = f"{doc.get('title', '')} (cópia)".strip()
            doc["source_carousel_id"] = cid
            doc["deleted_at"] = None
            if owner in ("admin", "public"):
                doc["owner"] = owner
            if public_only:
                _strip_private(tmp, doc)
            _atomic_write_json(os.path.join(tmp, DOC_NAME), doc)
            os.replace(tmp, _cdir(new))
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    return new


def _strip_private(folder, doc):
    """Tira da cópia (pasta `folder`) o que o link compartilhado não mostra."""
    shutil.rmtree(os.path.join(folder, "inputs"), ignore_errors=True)
    os.makedirs(os.path.join(folder, "inputs"), exist_ok=True)
    usados = {s.get("image") for s in doc.get("slides") or [] if isinstance(s, dict)}
    usados |= {(doc.get(k) or {}).get("avatar") for k in ("collab", "identity") if isinstance(doc.get(k), dict)}
    adir = os.path.join(folder, "assets")
    for nome in (os.listdir(adir) if os.path.isdir(adir) else []):
        if nome not in usados:
            try:
                os.remove(os.path.join(adir, nome))
            except OSError:
                pass
    for k in _PRIVATE_FIELDS:
        doc.pop(k, None)
    doc["source"] = {"type": "shared_copy", "imported_at": time.time()}
    doc["usage"] = {}
    doc["generated"] = {}


def _read_path(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ── Pastas e assets ────────────────────────────────────────────────────────
def _ensure_exists(cid):
    if not os.path.isfile(_doc_path(cid)):
        raise KeyError(f"carrossel não encontrado: {cid}")


def inputs_dir(cid):
    _ensure_exists(cid)
    d = os.path.join(_cdir(cid), "inputs")
    os.makedirs(d, exist_ok=True)
    return d


def assets_dir(cid):
    _ensure_exists(cid)
    d = os.path.join(_cdir(cid), "assets")
    os.makedirs(d, exist_ok=True)
    return d


def asset_path(cid, name):
    """Caminho absoluto do asset, ou None se o arquivo não existe.
    Nome inválido ou fora de assets/ (traversal, symlink) -> ValueError."""
    _check_cid(cid)
    if not valid_asset_name(name):
        raise ValueError(f"nome de asset inválido: {name!r}")
    root = os.path.realpath(assets_dir(cid))
    real = os.path.realpath(os.path.join(root, name))
    if os.path.dirname(real) != root:
        raise ValueError(f"asset fora da pasta: {name!r}")
    return real if os.path.isfile(real) else None


def sniff_image(data):
    """Extensão canônica pelos magic bytes (png, jpg, webp, gif) ou None."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    b = bytes(data[:12])
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if b.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    if b.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    return None


def save_asset(cid, data, kind, ext):
    """Grava a imagem em assets/ e devolve o nome (frame-NN, up-/ai-/avatar-<hex>).
    ext deve ser png/jpg/jpeg/webp/gif e bater com os magic bytes."""
    _check_cid(cid)
    if kind not in ASSET_KINDS:
        raise ValueError(f"tipo de asset inválido: {kind!r}")
    e = str(ext or "").lower().lstrip(".")
    if e not in ALLOWED_EXTS:
        raise ValueError(f"extensão não permitida: {ext!r}")
    if e == "jpeg":
        e = "jpg"
    detected = sniff_image(data)
    if detected is None:
        raise ValueError("conteúdo não é uma imagem PNG, JPEG, WebP ou GIF")
    if detected != e:
        raise ValueError(f"conteúdo é {detected}, mas a extensão informada é {e}")
    with _lock_for(cid):
        d = assets_dir(cid)
        if kind == "frame":
            n = 1
            for f in os.listdir(d):
                if f.startswith("frame-"):
                    stem = f[6:].split(".")[0]
                    if stem.isdigit():
                        n = max(n, int(stem) + 1)
            name = f"frame-{n:02d}.{e}"
        else:
            name = f"{kind}-{uuid.uuid4().hex[:12]}.{e}"
        _atomic_write_bytes(os.path.join(d, name), bytes(data))
    return name


def list_assets(cid):
    _check_cid(cid)
    d = assets_dir(cid)
    return sorted(f for f in os.listdir(d)
                  if valid_asset_name(f) and os.path.isfile(os.path.join(d, f)))


# ── Boot ───────────────────────────────────────────────────────────────────
def reset_stale_on_boot():
    """Jobs não sobrevivem ao reinício: criando/gerando_imagens vira 'pronto' (se já tem
    slides) ou 'erro'. Devolve a lista de cids alterados."""
    changed = []
    for cid in _all_cids():
        with _lock_for(cid):
            doc = _read(cid)
            if not doc or doc.get("status") not in STALE_STATUSES:
                continue
            doc["status"] = "pronto" if doc.get("slides") else "erro"
            doc["error"] = "interrompido por reinício"
            doc["version"] = doc.get("version", 1) + 1
            doc["updated_at"] = time.time()
            _write(cid, doc)
            changed.append(cid)
    return changed


# ── Compartilhamento ───────────────────────────────────────────────────────
def share_enable(cid, on):
    """Liga/desliga o link público. Ligado: token estável. Desligado: token apagado
    (o link antigo morre). Não incrementa version (não conflita com o editor aberto)."""
    _check_cid(cid)
    with _lock_for(cid):
        doc = _require(cid)
        share = doc.get("share") if isinstance(doc.get("share"), dict) else {}
        share.setdefault("copies", 0)
        if on:
            if not share.get("token"):
                share["token"] = secrets.token_urlsafe(32)
            share["enabled"] = True
        else:
            share["enabled"] = False
            share["token"] = None
        doc["share"] = share
        _write(cid, doc)
        return {"enabled": share["enabled"], "token": share["token"]}


def by_share_token(token):
    """Documento cujo share está ligado com esse token (comparação em tempo constante)."""
    if not isinstance(token, str) or not token:
        return None
    probe = token.encode("utf-8")
    found = None
    for cid in _all_cids():
        doc = get(cid)
        if not doc:
            continue
        share = doc.get("share") or {}
        tok = share.get("token")
        if doc.get("deleted_at"):
            continue
        if share.get("enabled") and isinstance(tok, str) and tok:
            if hmac.compare_digest(tok.encode("utf-8"), probe) and found is None:
                found = doc
    return found


def bump_share_copies(cid):
    """share.copies += 1 sem mexer em version/updated_at (não conflita com o editor aberto).
    Devolve o novo total."""
    _check_cid(cid)
    with _lock_for(cid):
        doc = _require(cid)
        share = doc.get("share") if isinstance(doc.get("share"), dict) else {}
        share["copies"] = int(share.get("copies") or 0) + 1
        doc["share"] = share
        _write(cid, doc)
        return share["copies"]
