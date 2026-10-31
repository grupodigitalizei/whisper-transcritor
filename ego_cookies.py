#!/usr/bin/env python3
"""Lê os cookies da sessão logada do ego lite para o yt-dlp usar.

O ego lite é Chromium e guarda os cookies igual ao Chrome, mas o yt-dlp não o
conhece: `cookiesfrombrowser=('chrome', <pasta do ego>)` lê o banco e não
consegue decifrar nada, porque procura a chave no Keychain como
"<nome> Safe Storage" e o ego a grava como "ego safe storage" (minúsculo — o
Keychain diferencia). Aqui reaproveitamos o leitor de Chromium do yt-dlp
apontando para a pasta e a chave certas, e gravamos um cookies.txt (Netscape)
só com os domínios permitidos.
"""
from __future__ import annotations
import os, subprocess, sys, threading
from http.cookiejar import MozillaCookieJar

EGO_DIR      = os.path.expanduser("~/Library/Application Support/Citro Labs/ego lite")
_KEY_ACCOUNT = "ego"
_KEY_SERVICE = "ego safe storage"

_lock = threading.Lock()


class _LogMudo:
    def debug(self, *a, **k): pass
    info = warning = error = debug
    def progress_bar(self): return None


def disponivel() -> bool:
    return sys.platform == "darwin" and os.path.isfile(os.path.join(EGO_DIR, "Default", "Cookies"))


def _senha_keychain(_nome, _logger):
    r = subprocess.run(["security", "find-generic-password", "-w",
                        "-a", _KEY_ACCOUNT, "-s", _KEY_SERVICE],
                       capture_output=True, timeout=15)
    return r.stdout.strip() or None


def exportar(destino: str, sufixos: tuple[str, ...]) -> int:
    """Grava em `destino` os cookies do ego dos domínios em `sufixos`.
    Devolve quantos gravou. Levanta exceção se não deu para ler."""
    from yt_dlp import cookies as ytc
    with _lock:  # os dois patches abaixo são globais do módulo do yt-dlp
        orig_cfg, orig_senha = ytc._get_chromium_based_browser_settings, ytc._get_mac_keyring_password

        def cfg(_nome):
            c = orig_cfg("chrome")
            return {**c, "browser_dir": EGO_DIR, "keyring_name": _KEY_ACCOUNT}

        ytc._get_chromium_based_browser_settings, ytc._get_mac_keyring_password = cfg, _senha_keychain
        try:
            jar = ytc.extract_cookies_from_browser("chrome", logger=_LogMudo())
        finally:
            ytc._get_chromium_based_browser_settings, ytc._get_mac_keyring_password = orig_cfg, orig_senha

    saida = MozillaCookieJar(destino)
    for ck in jar:
        dom = ck.domain.lstrip(".").lower()
        if any(dom == s or dom.endswith("." + s) for s in sufixos):
            saida.set_cookie(ck)
    if not len(saida):
        raise RuntimeError("nenhum cookie dos domínios permitidos no ego lite")
    tmp = destino + ".tmp"
    saida.filename = tmp
    saida.save(ignore_discard=True, ignore_expires=True)
    os.chmod(tmp, 0o600)
    os.replace(tmp, destino)
    return len(saida)
