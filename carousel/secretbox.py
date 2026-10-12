"""Cofre das chaves de IA: Fernet (cryptography) com chave mestra em arquivo 0600.

A chave mestra fica em `.whisper_data/.carousel_secret` (ao lado da pasta dos
carrosséis), criada sob demanda. Nada aqui imprime ou loga segredos.
"""
from __future__ import annotations

import os
import threading

from cryptography.fernet import Fernet, InvalidToken

SECRET_NAME = ".carousel_secret"

_path: str | None = None
_lock = threading.Lock()
_cache: tuple[str, Fernet] | None = None


def set_base_dir(path) -> None:
    """Pasta onde fica o arquivo da chave mestra (None = padrão)."""
    set_key_path(os.path.join(os.path.abspath(str(path)), SECRET_NAME) if path else None)


def set_key_path(path) -> None:
    global _path, _cache
    with _lock:
        _path = os.path.abspath(str(path)) if path else None
        _cache = None


def key_path() -> str:
    if _path:
        return _path
    from . import store  # padrão: .whisper_data/.carousel_secret (pai de carousels/)
    return os.path.join(os.path.dirname(store.base_dir()), SECRET_NAME)


def _write_new_key(path: str) -> bytes:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    key = Fernet.generate_key()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(key)
    return key


def _fernet() -> Fernet:
    global _cache
    path = key_path()
    with _lock:
        if _cache and _cache[0] == path:
            return _cache[1]
        try:
            with open(path, "rb") as fh:
                key = fh.read().strip()
        except FileNotFoundError:
            try:
                key = _write_new_key(path)
            except FileExistsError:  # outra thread/processo criou no meio do caminho
                with open(path, "rb") as fh:
                    key = fh.read().strip()
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        f = Fernet(key)
        _cache = (path, f)
        return f


def encrypt(texto: str) -> str:
    return _fernet().encrypt((texto or "").encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str | None:
    """Texto original, ou None se o token estiver corrompido/for de outra chave."""
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError):
        return None


def last4(texto: str) -> str:
    t = (texto or "").strip()
    return t[-4:] if len(t) >= 8 else ""
