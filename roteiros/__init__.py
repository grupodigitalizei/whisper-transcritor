"""Roteiros: o método Mestre Viral (INICIAR_AQUI + V7) rodando com a API do Claude.

O usuário responde às perguntas do método num formulário, escolhe a fonte da história
(texto ou link colado, uma transcrição do próprio sistema ou pesquisa na internet) e o
Claude conduz a conversa do INICIAR_AQUI: confirmação, roteiro pronto e ajustes no mesmo
chat. Só o admin troca modelo e esforço; a equipe usa o padrão dele.

Regra do pacote (igual a videos/): nunca importa whisper-app. O app entrega o que o
pacote precisa por configure(...).

    transcripts(role, q)        -> lista de transcrições que o papel pode ver
    transcript_text(file, role) -> texto da transcrição (ou None, se o papel não vê)
"""
from __future__ import annotations

_deps: dict = {}
_KEYS = ("transcripts", "transcript_text")


def configure(**deps) -> None:
    for k, v in deps.items():
        if k not in _KEYS:
            raise TypeError(f"dependência desconhecida: {k}")
        _deps[k] = v


def deps() -> dict:
    return dict(_deps)
