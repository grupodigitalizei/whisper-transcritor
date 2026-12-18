"""Volume do áudio em dB, a cada 10 ms, e ajustes de borda pelo volume.

Mesma ideia do `perfil.py`/`borda.py` do conhecimento-edicao-video: janela de
20 ms andando de 10 em 10 ms, RMS em dBFS. É o que diz onde há voz e onde há
silêncio de verdade, independentemente do que o Whisper achou.
"""
from __future__ import annotations

import numpy as np

PASSO = 0.010     # s entre medidas
JANELA = 0.020    # s de cada medida
PISO_DB = -100.0


def calcular(audio: np.ndarray, sr: int = 16000) -> np.ndarray:
    """dBFS de cada janela. Índice k cobre o tempo k*PASSO."""
    hop, win = int(round(PASSO * sr)), int(round(JANELA * sr))
    if audio.size == 0:
        return np.zeros(0, dtype=np.float32)
    n = 1 + max(0, (audio.size - 1) // hop)
    pad = np.concatenate([audio.astype(np.float32), np.zeros(win, dtype=np.float32)])
    quad = pad * pad
    acum = np.concatenate([[0.0], np.cumsum(quad, dtype=np.float64)])
    ini = np.arange(n) * hop
    media = (acum[ini + win] - acum[ini]) / win
    db = 10.0 * np.log10(np.maximum(media, 1e-10))
    return np.maximum(db, PISO_DB).astype(np.float32)


def em(perfil: np.ndarray, t: float) -> float:
    if perfil.size == 0:
        return PISO_DB
    k = min(max(int(round(t / PASSO)), 0), perfil.size - 1)
    return float(perfil[k])


def limiar_auto(perfil: np.ndarray, padrao: float = -46.0) -> float:
    """Limiar de voz para este arquivo. Parte do padrão ADIN (-46 dB) e sobe
    quando o ruído de fundo é alto (gravação com chiado, ar-condicionado)."""
    if perfil.size == 0:
        return padrao
    piso = float(np.percentile(perfil, 5))
    return max(padrao, piso + 8.0)


def vale(perfil: np.ndarray, t: float, raio: float = 0.15,
         lim: tuple[float, float] | None = None) -> float:
    """O ponto mais silencioso perto de `t` (onde um corte não estala)."""
    if perfil.size == 0:
        return t
    a, b = t - raio, t + raio
    if lim:
        a, b = max(a, lim[0]), min(b, lim[1])
    ka = max(0, int(np.floor(a / PASSO)))
    kb = min(perfil.size - 1, int(np.ceil(b / PASSO)))
    if kb < ka:
        return t
    k = ka + int(np.argmin(perfil[ka:kb + 1]))
    return round(k * PASSO, 3)


def ajustar_bordas(palavras: list[dict], perfil: np.ndarray, limiar: float,
                   raio: float = 0.15, raio_fim: float = 0.25) -> list[dict]:
    """Encaixa início e fim de cada palavra onde o volume cruza o limiar,
    sem passar da palavra vizinha. Usado quando o alinhador fino não está
    disponível, e também DEPOIS dele: o alinhador CTC acerta bem o começo, mas
    marca o fim cedo (~0,12 s antes, medido), porque a letra "dispara" num
    quadro só. O volume completa a cauda da palavra.

    `raio_fim` é maior que `raio` pelo mesmo motivo (padrão ADIN: a cauda
    pode ir até 0,25 s)."""
    if perfil.size == 0:
        return palavras
    n = perfil.size
    for idx, w in enumerate(palavras):
        ant = palavras[idx - 1]["fim"] if idx > 0 else 0.0
        prox = palavras[idx + 1]["ini"] if idx + 1 < len(palavras) else n * PASSO
        ini, fim = w["ini"], w["fim"]
        k = int(round(ini / PASSO))
        kmin = max(0, int(np.ceil(max(ant, ini - raio) / PASSO)))
        kmax = min(n - 1, int(round(min(fim, ini + raio) / PASSO)))
        if 0 <= k < n and perfil[k] >= limiar:
            while k - 1 >= kmin and perfil[k - 1] >= limiar:
                k -= 1
        else:
            while k + 1 <= kmax and (k < 0 or perfil[k] < limiar):
                k += 1
        novo_ini = round(min(max(k, 0) * PASSO, fim), 3)

        k = int(round(fim / PASSO))
        kmin = max(0, int(round(max(novo_ini, fim - raio) / PASSO)))
        kmax = min(n - 1, int(np.floor(min(prox, fim + raio_fim) / PASSO)))
        if 0 <= k < n and perfil[k] >= limiar:
            while k + 1 <= kmax and perfil[k + 1] >= limiar:
                k += 1
        else:
            while k - 1 >= kmin and (k >= n or perfil[k] < limiar):
                k -= 1
        novo_fim = round(max(min(min(k, n - 1) * PASSO + PASSO, max(prox, fim)), novo_ini), 3)
        if (novo_ini, novo_fim) != (ini, fim):
            w["ini"], w["fim"] = novo_ini, novo_fim
            if w.get("fonte") in ("whisper", "estimada"):
                w["fonte"] = "volume"
    return palavras


def sons_entre_palavras(palavras: list[dict], perfil: np.ndarray, limiar: float,
                        minimo: float = 0.25) -> list[dict]:
    """Trechos com som de voz onde nenhuma palavra foi transcrita.

    O Whisper "limpa" a fala: não escreve "hã", "ãh", hesitações, e às vezes
    junta uma repetição ("essa essa") numa palavra só. Nem o large-v3 com
    prompt de vícios escreve (medido em 18/11/26, 3 aulas). O som continua lá:
    aqui ele é achado pelo volume. Numa aula de 48 min da Andreia foram 71,
    entre hesitações, repetições, palavras perdidas e respirações fortes.
    A Parte C classifica cada um (vício sai, respiração fica...).

    Devolve [{"ini", "fim", "pico_db", "media_db", "antes": i, "depois": i}].
    """
    out: list[dict] = []
    if perfil.size == 0:
        return out
    fim_total = perfil.size * PASSO
    for n in range(len(palavras) + 1):
        antes = n - 1 if n > 0 else None
        g0 = palavras[n - 1]["fim"] if n > 0 else 0.0
        g1 = palavras[n]["ini"] if n < len(palavras) else fim_total
        if g1 - g0 < minimo:
            continue
        k0, k1 = int(np.ceil(g0 / PASSO)), int(np.floor(g1 / PASSO))
        trecho = perfil[k0:k1] >= limiar
        melhor = atual = 0
        inicio = k0
        for j, voz in enumerate(trecho):
            atual = atual + 1 if voz else 0
            if atual > melhor:
                melhor, inicio = atual, k0 + j - atual + 1
        if melhor * PASSO >= minimo:
            seg = perfil[inicio:inicio + melhor]
            out.append({"ini": round(inicio * PASSO, 3), "fim": round((inicio + melhor) * PASSO, 3),
                        "pico_db": round(float(seg.max()), 1),
                        "media_db": round(float(seg.mean()), 1),
                        "antes": antes, "depois": n if n < len(palavras) else None})
    return out
