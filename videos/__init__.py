"""Vídeos salvos: reels do Instagram, TikTok e Facebook transcritos, lidos e organizados.

Banco SQLite próprio (videos/db.py) em .whisper_data/videos/videos.db; arquivos de cada
vídeo (vídeo, frames) em .whisper_data/videos/media/<id>/; um .md por vídeo na pasta
configurada pelo admin.

Mesma regra do pacote carousel: não importa o whisper-app. O download entra por
configure(); transcrição e Claude saem da configuração de IA do admin (carousel.ai).
"""
_deps: dict = {}

_CHAVES = ("download", "validate_url", "download_sem")


def configure(**deps) -> None:
    """Liga o módulo ao pipeline do app. Só guarda as chaves conhecidas."""
    for k, v in deps.items():
        if k not in _CHAVES:
            raise TypeError(f"dependência desconhecida: {k}")
        _deps[k] = v


def deps() -> dict:
    return _deps
