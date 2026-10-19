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

import hashlib
import hmac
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


def _recusar_chave_real_em_teste() -> None:
    """Sem `set_key_path`, a cifra cai na chave mestra real do app
    (.whisper_data/.carousel_secret) e a CRIA se faltar. Num teste isso é sempre
    falha de isolamento (o conftest liga um caminho temporário em todo teste):
    para antes de tocar no arquivo, como `db.base_dir()` faz com o banco."""
    from . import db
    if _path is None and db.em_teste():
        raise db.BancoRealEmTeste(
            "teste tentou usar a chave mestra real (.whisper_data/.carousel_secret). "
            "Chame contas.cripto.set_key_path(<arquivo temporário>) antes — a fixture "
            "_contas_isoladas de tests/conftest.py faz isso.")


def cifrar(texto: str) -> str:
    """Texto em claro → texto cifrado, pronto para gravar. Erro de chave levanta
    (não há como guardar o segredo sem cifra)."""
    _recusar_chave_real_em_teste()
    path = _path
    if path is None:
        from carousel import secretbox
        return secretbox.encrypt(texto or "")
    return _fernet_proprio(path).encrypt((texto or "").encode("utf-8")).decode("ascii")


def decifrar(token: str | None) -> str | None:
    """Texto cifrado → em claro. None quando não dá para ler. Nunca levanta."""
    if not token or not isinstance(token, str):
        return None
    _recusar_chave_real_em_teste()   # fora do try: falha de isolamento não vira "ilegível"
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


_derivadas: dict = {}


def _bytes_da_chave_mestra() -> tuple[str, bytes]:
    """(caminho, bytes) da chave mestra; cria o arquivo se ainda não existe."""
    _recusar_chave_real_em_teste()
    path = _path
    if path is None:
        from carousel import secretbox
        secretbox._fernet()                  # cria a chave (0600) se faltar
        path = secretbox.key_path()
    else:
        _fernet_proprio(path)
    with open(path, "rb") as fh:
        return path, fh.read().strip()


def chave_derivada(rotulo: str) -> bytes:
    """Subchave de 32 bytes da chave mestra, para HMAC (nunca a chave em si).

    Para o que precisa só ser CONFERIDO mas tem pouca entropia — os códigos de
    recuperação (32 bits): um sha256 sem chave sai de um dump do banco por força
    bruta em minutos. Com HMAC, o dump sozinho não basta: precisa também do
    arquivo `.carousel_secret` — a mesma exigência do segredo TOTP. Levanta se
    a chave não puder ser lida (como `cifrar`).
    """
    path, chave = _bytes_da_chave_mestra()
    marca = (path, rotulo, hashlib.sha256(chave).hexdigest())
    with _lock:
        sub = _derivadas.get(marca)
        if sub is None:
            sub = hmac.new(chave, ("contas:" + rotulo).encode("utf-8"), hashlib.sha256).digest()
            _derivadas.clear()
            _derivadas[marca] = sub
    return sub
