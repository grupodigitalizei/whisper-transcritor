"""Identidades ("Quem assina"): nome e @ que aparecem nos slides.

Ficam em <base>/_identities.json, por dono (papel: "admin" ou "public"). O
carrossel guarda só `identity_id`; o nome e o @ são resolvidos na leitura, então
editar uma identidade muda na hora todos os carrosséis ligados a ela (inclusive
os downloads futuros). Sempre há pelo menos uma identidade por dono.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid

from . import store

FILE_NAME = "_identities.json"
OWNERS = ("admin", "public")
MAX_NAME, MAX_HANDLE = 120, 60
DEFAULT_NAME = "Minha identidade"
_ID_RE = re.compile(r"^[0-9a-f]{10}$")

_lock = threading.RLock()


class IdentityError(ValueError):
    """Pedido inválido (mensagem em PT, pronta para o usuário)."""


# ── arquivo ────────────────────────────────────────────────────────────────
def _path():
    return os.path.join(store.base_dir(), FILE_NAME)


def _load() -> list[dict]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    return [d for d in data if isinstance(d, dict) and _ID_RE.match(str(d.get("id", "")))] \
        if isinstance(data, list) else []


def _save(items: list[dict]) -> None:
    d = store.base_dir()
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_ident_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, _path())
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ── validação ──────────────────────────────────────────────────────────────
def _owner(owner) -> str:
    if owner not in OWNERS:
        raise IdentityError("Dono inválido.")
    return owner


def clean_name(name) -> str:
    n = re.sub(r"\s+", " ", str(name or "")).strip()
    if not n:
        raise IdentityError("O nome é obrigatório.")
    if len(n) > MAX_NAME:
        raise IdentityError(f"O nome passa de {MAX_NAME} caracteres.")
    return n


def clean_handle(handle) -> str:
    """@ sem espaços e sem o "@" (o slide põe o "@" na frente)."""
    h = str(handle or "").strip().lstrip("@").strip()
    if re.search(r"\s", h):
        raise IdentityError("O @ não pode ter espaços.")
    if "@" in h:
        raise IdentityError("Escreva o @ sem o símbolo \"@\".")
    if len(h) > MAX_HANDLE:
        raise IdentityError(f"O @ passa de {MAX_HANDLE} caracteres.")
    return h


def _new(owner, name, handle, is_default=False) -> dict:
    return {"id": uuid.uuid4().hex[:10], "owner": owner, "name": name, "handle": handle,
            "avatar": None, "is_default": bool(is_default), "created_at": time.time()}


def _of(items, owner):
    return [d for d in items if d.get("owner") == owner]


def _fix_default(items, owner) -> None:
    """Exatamente uma padrão por dono (a mais antiga, se nenhuma estiver marcada)."""
    mine = _of(items, owner)
    if not mine:
        return
    marked = [d for d in mine if d.get("is_default")]
    keep = marked[0] if marked else min(mine, key=lambda d: d.get("created_at") or 0)
    for d in mine:
        d["is_default"] = d is keep


def _ensure_locked(items, owner) -> dict:
    mine = _of(items, owner)
    if not mine:
        d = _new(owner, DEFAULT_NAME, "", is_default=True)
        items.append(d)
        _save(items)
        return d
    _fix_default(items, owner)
    return next(d for d in mine if d.get("is_default"))


# ── API ────────────────────────────────────────────────────────────────────
def ensure_default(owner) -> dict:
    """Identidade padrão do dono (cria "Minha identidade" se não houver nenhuma)."""
    _owner(owner)
    with _lock:
        items = _load()
        return dict(_ensure_locked(items, owner))


def get(iid) -> dict | None:
    if not isinstance(iid, str) or not _ID_RE.match(iid):
        return None
    with _lock:
        d = next((x for x in _load() if x["id"] == iid), None)
        return dict(d) if d else None


def _counts() -> dict:
    out: dict[str, int] = {}
    for it in store.list_summaries():
        iid = it.get("identity_id")
        if iid:
            out[iid] = out.get(iid, 0) + 1
    return out


def list_for(owner) -> list[dict]:
    """Identidades do dono com `count` (carrosséis ligados, fora da lixeira). Padrão primeiro."""
    _owner(owner)
    with _lock:
        items = _load()
        _ensure_locked(items, owner)
        mine = [dict(d) for d in _of(items, owner)]
    counts = _counts()
    for d in mine:
        d["count"] = counts.get(d["id"], 0)
    mine.sort(key=lambda d: (not d.get("is_default"), d.get("created_at") or 0))
    return mine


def create(owner, name, handle="", is_default=False) -> dict:
    _owner(owner)
    name, handle = clean_name(name), clean_handle(handle)
    with _lock:
        items = _load()
        d = _new(owner, name, handle, is_default)
        if is_default:
            for x in _of(items, owner):
                x["is_default"] = False
        items.append(d)
        _fix_default(items, owner)
        _save(items)
        return dict(d)


def update(owner, iid, *, name=None, handle=None, is_default=None) -> dict:
    _owner(owner)
    with _lock:
        items = _load()
        d = next((x for x in _of(items, owner) if x["id"] == iid), None)
        if d is None:
            raise KeyError(iid)
        if name is not None:
            d["name"] = clean_name(name)
        if handle is not None:
            d["handle"] = clean_handle(handle)
        if is_default:
            for x in _of(items, owner):
                x["is_default"] = x is d
        _fix_default(items, owner)
        _save(items)
        return dict(d)


def delete(owner, iid, reassign_to) -> int:
    """Apaga e passa os carrosséis ligados para `reassign_to`. Devolve quantos mudaram.
    Recusa apagar a última identidade do dono."""
    _owner(owner)
    with _lock:
        items = _load()
        mine = _of(items, owner)
        alvo = next((x for x in mine if x["id"] == iid), None)
        if alvo is None:
            raise KeyError(iid)
        if len(mine) <= 1:
            raise IdentityError("É preciso manter pelo menos uma identidade.")
        destino = next((x for x in mine if x["id"] == reassign_to and x["id"] != iid), None)
        if destino is None:
            raise IdentityError("Escolha para qual identidade os carrosséis vão passar.")
        items = [x for x in items if x["id"] != iid]
        if alvo.get("is_default"):
            destino["is_default"] = True
        _fix_default(items, owner)
        _save(items)
    moved = 0
    for it in store.list_summaries(include_deleted=True):
        if it.get("identity_id") == iid:
            store.patch_server(it["id"], lambda doc: doc.update(identity_id=reassign_to))
            moved += 1
    return moved


def resolve(doc) -> dict:
    """{id, name, handle, avatar} que o slide mostra. Sem identity_id (ou apagada):
    a padrão do dono do carrossel."""
    owner = store.owner_of(doc)
    d = get((doc or {}).get("identity_id"))
    if d is None or d.get("owner") != owner:
        d = ensure_default(owner)
    return {"id": d["id"], "name": d.get("name", ""), "handle": d.get("handle", ""),
            "avatar": d.get("avatar")}


def migrate_embedded() -> int:
    """Carrosséis antigos (identidade embutida, sem identity_id) ganham uma identidade,
    deduplicada por dono+nome+@. Devolve quantos foram ligados."""
    n = 0
    for it in store.list_summaries(include_deleted=True):
        if it.get("identity_id"):
            continue
        doc = store.get(it["id"]) or {}
        owner = store.owner_of(doc)
        emb = doc.get("identity") if isinstance(doc.get("identity"), dict) else {}
        name = re.sub(r"\s+", " ", str(emb.get("name") or "")).strip()[:MAX_NAME]
        try:
            handle = clean_handle(emb.get("handle"))
        except IdentityError:
            handle = re.sub(r"[\s@]", "", str(emb.get("handle") or ""))[:MAX_HANDLE]
        with _lock:
            items = _load()
            if name:
                d = next((x for x in _of(items, owner)
                          if x.get("name") == name and x.get("handle") == handle), None)
                if d is None:
                    d = _new(owner, name, handle)
                    items.append(d)
                    _fix_default(items, owner)
                    _save(items)
            else:
                d = _ensure_locked(items, owner)
        iid = d["id"]
        store.patch_server(it["id"], lambda x, iid=iid: x.update(identity_id=iid))
        n += 1
    return n
