"""Cifra do segredo TOTP guardado no banco.

Hash não serve aqui: hash é para o que só precisa ser CONFERIDO (senha, token
de sessão). O segredo TOTP precisa voltar em claro para gerar o código da
janela — então vai cifrado (Fernet), e quem copiar o banco sem a chave não
gera códigos (GC cripto.py, sql/008).

A chave é a MESMA chave mestra que já protege as chaves de IA do app
(`carousel/secretbox.py`, arquivo `.whisper_data/.carousel_secret`, 0600).
Consequência que vale saber antes de mexer: **apagar ou trocar esse arquivo
torna ilegíveis todos os 2FA cadastrados**. As chaves de IA se recadastram em
um minuto; os 2FA não — cada pessoa refaz o cadastro no aplicativo (ou o admin
desliga pela CLI). Por isso `decifrar` devolve None em vez de estourar: um
segredo ilegível é um cadastro a refazer, não um login fora do ar.

`set_key_path` existe para os testes: com um caminho, este módulo usa um
Fernet próprio lendo/criando aquele arquivo, sem tocar na chave real do app.
"""
from __future__ import annotations

import logging
import os
import threading

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger("contas.cripto")

_path: str | None = None
_lock = threading.Lock()
_cache: tuple[str, Fernet] | None = None


def set_key_path(path) -> None:
    """None (padrão) = delega a carousel.secretbox; caminho = Fernet próprio (testes)."""
    global _path, _cache
    with _lock:
        _path = os.path.abspath(str(path)) if path else None
        _cache = None


def _nova_chave(path: str) -> bytes:
    pasta = os.path.dirname(path)
    if pasta:
        os.makedirs(pasta, exist_ok=True)
    chave = Fernet.generate_key()
    # O_EXCL + 0600 já na criação: o arquivo nunca existe legível por outros.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(chave)
    return chave


def _fernet_proprio(path: str) -> Fernet:
    global _cache
    with _lock:
        if _cache and _cache[0] == path:
            return _cache[1]
        try:
            with open(path, "rb") as fh:
                chave = fh.read().strip()
        except FileNotFoundError:
            try:
                chave = _nova_chave(path)
            except FileExistsError:   # outra thread criou no meio do caminho
                with open(path, "rb") as fh:
                    chave = fh.read().strip()
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        f = Fernet(chave)
        _cache = (path, f)
        return f


def cifrar(texto: str) -> str:
    """Texto em claro → texto cifrado, pronto para gravar. Erro de chave levanta
    (não há como guardar o segredo sem cifra)."""
    path = _path
    if path is None:
        from carousel import secretbox
        return secretbox.encrypt(texto or "")
    return _fernet_proprio(path).encrypt((texto or "").encode("utf-8")).decode("ascii")


def decifrar(token: str | None) -> str | None:
    """Texto cifrado → em claro. None quando não dá para ler. Nunca levanta."""
    if not token or not isinstance(token, str):
        return None
    try:
        path = _path
        if path is None:
            from carousel import secretbox
            claro = secretbox.decrypt(token)
        else:
            claro = _fernet_proprio(path).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError):
        claro = None
    except Exception as exc:  # noqa: BLE001 — arquivo de chave ilegível, permissão etc.
        log.warning("cifra do 2FA indisponível (%s)", type(exc).__name__)
        return None
    if claro is None:
        # Sem o conteúdo no log: só o fato, para quem investiga um "o código
        # não funciona mais" saber onde olhar.
        log.warning("segredo do 2FA ilegível: a chave mestra (.carousel_secret) mudou desde "
                    "que ele foi gravado, ou o valor foi corrompido.")
    return claro
