"""Monta o corte: palavras apagadas + vícios + pausas -> quadros do vídeo.

É a única porta de entrada do motor para o app. Recebe o estado da edição
(o que a pessoa apagou, quais sugestões aceitou, decisões de pausa que ela
trocou na tela) e devolve os quadros a manter, as pausas com decisão e motivo,
e as durações. A lista de cortes é sempre CALCULADA a partir disso; nunca é
editada à mão (plano, decisão 3).
"""
from __future__ import annotations

from . import pausas as Pa
from . import silencio as Si
from . import vicios as Vi


def _chave(t: float) -> str:
    return f"{t:.2f}"


def faixas_de_palavras(palavras: list[dict], apagadas, duracao: float) -> list[tuple[float, float]]:
    """Índices apagados -> faixas para o motor: do começo da 1ª palavra apagada
    ao começo da 1ª mantida depois (o motor leva as bordas ao ponto quieto)."""
    apagadas = sorted(set(int(i) for i in apagadas if 0 <= int(i) < len(palavras)))
    out: list[tuple[float, float]] = []
    k = 0
    while k < len(apagadas):
        i = j = apagadas[k]
        while k + 1 < len(apagadas) and apagadas[k + 1] == j + 1:
            k += 1
            j = apagadas[k]
        fim = palavras[j + 1]["ini"] if j + 1 < len(palavras) else duracao
        out.append((palavras[i]["ini"], fim))
        k += 1
    return out


def _juntar(faixas) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(faixas):
        if b <= a:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(x) for x in out]


def montar(*, som, sr: int, palavras: list[dict], duracao: float, fps: float,
           perfil_id: str = "adin", sons: list[dict] = (), limiar_db: float = -46.0,
           apagadas=(), sugestoes_aceitas: list[int] | None = None,
           sugestoes_recusadas: list[int] = (), decisoes_pausa: dict | None = None,
           trechos: list | None = None, sem_cortes_de: float | None = None,
           zonas_sem_corte: list = (), julgar_pausas=None, volume=None) -> dict:
    """Devolve:
      {"perfil", "quadros", "pedacos", "pausas", "sugestoes", "resumo",
       "duracao_original", "duracao_editada", "ia"}

    - `sugestoes_aceitas`: ids de vicios.detectar que saem; None = o padrão
      do perfil (vicios.aceitas), menos as `sugestoes_recusadas`;
    - `decisoes_pausa`: {"12.34": {"decisao": "manter"|"encurtar"|"cortar",
      "alvo": s}} — a escolha da pessoa na tela vence a regra e a IA;
    - `julgar_pausas(pausas)`: chamado com as pausas classificadas pelas
      regras (é onde a IA entra); devolve um resumo ou None.
    """
    perfil = Si.PERFIS.get(perfil_id) or Si.PERFIS["adin"]
    L = volume if volume is not None else Si.Volume(som, sr)
    sugestoes = Vi.detectar(palavras, sons, limiar_db)
    if sugestoes_aceitas is None:
        ids = {s["id"] for s in Vi.aceitas(sugestoes, perfil_id)} - set(sugestoes_recusadas)
    else:
        ids = set(sugestoes_aceitas)
    for s in sugestoes:
        s["aceita"] = s["id"] in ids
    remover = _juntar(faixas_de_palavras(palavras, apagadas, duracao)
                      + [(s["ini"], s["fim"]) for s in sugestoes if s["aceita"]])
    trechos = trechos or [[0.0, duracao]]
    pedacos = Si.trechos_de_fala(L, perfil, trechos, remover, (), sem_cortes_de, zonas_sem_corte)

    tiradas = set(int(i) for i in apagadas)
    for s in sugestoes:
        if s["aceita"]:
            tiradas.update(s["palavras"])
    mantidas = [w for i, w in enumerate(palavras) if i not in tiradas]
    lista = Pa.listar(pedacos, mantidas, L, remover=remover)
    Pa.classificar(lista, perfil_id, sem_cortes_de, zonas_sem_corte)
    for p in lista:
        p["chave"] = _chave(p["ini"])
    ia = julgar_pausas(lista) if julgar_pausas else None
    for p in lista:
        escolha = (decisoes_pausa or {}).get(_chave(p["ini"]))
        if escolha and escolha.get("decisao") in (Pa.CORTAR, Pa.ENCURTAR, Pa.MANTER):
            p.update(decisao=escolha["decisao"], alvo=escolha.get("alvo"),
                     motivo="Escolha sua na tela", fonte="voce", duvidosa=False)
        p["chave"] = _chave(p["ini"])
    pedacos_finais = Pa.aplicar(pedacos, lista)
    quadros = Si.para_quadros(pedacos_finais, fps)
    editada = sum(b - a for a, b in quadros) / fps
    return {
        "perfil": perfil_id,
        "perfil_nome": perfil.nome,
        "fade": perfil.fade,
        "quadros": quadros,
        "pedacos": [[round(a, 3), round(b, 3), bool(c), bool(d)] for a, b, c, d in pedacos_finais],
        "pausas": lista,
        "sugestoes": sugestoes,
        "resumo": {**Pa.resumo(lista),
                   "sugestoes_aceitas": sum(1 for s in sugestoes if s["aceita"]),
                   "palavras_apagadas": len(set(apagadas))},
        "duracao_original": round(duracao, 3),
        "duracao_editada": round(editada, 3),
        "ia": ia,
    }
