"""Biblioteca de conhecimento no GitHub: quando a pasta dos .md é um repositório git,
um laço de fundo faz commit + push do que mudou, de tempos em tempos.

Liga sozinho: basta a pasta da biblioteca (Configurações → pasta dos .md) ter um .git
com remote. Sem .git, não faz nada. Só os .md entram — a mídia fica em outra pasta.
Falha de rede não perde nada: o commit fica local e o próximo ciclo tenta o push de novo.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time

from . import markdown

INTERVALO = int(os.environ.get("WHISPER_BIBLIOTECA_GIT_INTERVALO") or 120)   # segundos
_TIMEOUT = 120

_thread: threading.Thread | None = None
_stop = threading.Event()
_lock = threading.Lock()
status: dict = {"ativo": False, "ultimo_commit": None, "ultimo_push": None, "erro": None}


def _git(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                          timeout=_TIMEOUT, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def eh_repo(root: str) -> bool:
    return os.path.isdir(os.path.join(root, ".git"))


def sincronizar(root: str | None = None) -> dict:
    """Um ciclo: commit do que mudou (se mudou) e push do que estiver à frente do remote."""
    root = root or markdown.storage_root()
    if not eh_repo(root):
        status.update(ativo=False)
        return {"ativo": False}
    with _lock:
        status.update(ativo=True)
        mudou = _git(root, "status", "--porcelain").stdout.strip()
        if mudou:
            n = len(mudou.splitlines())
            _git(root, "add", "-A")
            msg = f"biblioteca: {n} {'arquivo atualizado' if n == 1 else 'arquivos atualizados'}"
            r = _git(root, "commit", "-q", "-m", msg)
            if r.returncode != 0:
                status.update(erro=(r.stderr or r.stdout).strip()[-300:])
                return dict(status)
            status.update(ultimo_commit=time.strftime("%Y-%m-%d %H:%M:%S"))
        if not _git(root, "remote").stdout.strip():
            status.update(erro="Repositório sem remote: commits ficam só locais.")
            return dict(status)
        ahead = _git(root, "rev-list", "--count", "@{u}..HEAD")
        if ahead.returncode == 0 and ahead.stdout.strip() == "0":
            status.update(erro=None)
            return dict(status)
        args = ["push", "-q"] if ahead.returncode == 0 else ["push", "-q", "-u", "origin", "HEAD"]
        r = _git(root, *args)
        if r.returncode != 0:
            status.update(erro=(r.stderr or r.stdout).strip()[-300:])
        else:
            status.update(ultimo_push=time.strftime("%Y-%m-%d %H:%M:%S"), erro=None)
        return dict(status)


def _loop() -> None:
    while not _stop.wait(INTERVALO):
        try:
            sincronizar()
        except Exception as exc:   # noqa: BLE001 — o laço nunca morre
            status.update(erro=f"{type(exc).__name__}: {exc}"[:300])


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="biblioteca-git", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
