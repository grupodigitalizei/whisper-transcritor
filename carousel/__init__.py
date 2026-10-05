"""Carrosséis: roteiro, edição e exportação de slides.

Importação leve de propósito — nada de anthropic/playwright aqui. As funções
do pipeline do app (transcrever, baixar, validar URL...) entram por
configure(), no mesmo padrão de storage.configure.
"""
_deps: dict = {}

_CHAVES = ("transcribe", "download_social", "download_generic", "is_social_url",
           "validate_url", "load_transcript", "download_sem")


def configure(**deps) -> None:
    """Liga o módulo ao pipeline do app. Só guarda as chaves conhecidas."""
    for k, v in deps.items():
        if k not in _CHAVES:
            raise TypeError(f"dependência desconhecida: {k}")
        _deps[k] = v


def deps() -> dict:
    return _deps
