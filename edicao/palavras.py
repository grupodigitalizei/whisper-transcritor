"""Palavras com tempo: o formato que o editor usa.

Cada palavra é um dict:
    {"i": 0, "texto": "Olá,", "ini": 0.0, "fim": 0.26, "prob": 0.99,
     "seg": 0, "fonte": "whisper" | "ctc" | "volume" | "estimada"}

`texto` vem sem o espaço da frente e com a pontuação colada, como foi dito.
`prob` é a confiança do Whisper (None quando a palavra veio só do texto):
valor baixo costuma ser vício ("hã") ou palavra duvidosa.
"""
from __future__ import annotations

import re
import unicodedata

# Letras que o alinhador de português conhece (vocabulário do modelo
# jonatasgrosman/wav2vec2-large-xlsr-53-portuguese). O resto (números,
# pontuação, emoji) não tem como ser alinhado letra por letra.
_ALFABETO = set("abcdefghijklmnopqrstuvwxyz'-àáâãçéêíóôõúü")


def _f(x) -> float:
    return round(float(x), 3)


def de_whisper(segmentos: list) -> list[dict]:
    """Palavras a partir de `segments[].words` (word_timestamps=True)."""
    out: list[dict] = []
    for si, seg in enumerate(segmentos or []):
        for w in seg.get("words") or []:
            texto = str(w.get("word", "")).strip()
            if not texto:
                continue
            ini, fim = _f(w.get("start", 0.0)), _f(w.get("end", 0.0))
            if fim < ini:
                fim = ini
            prob = w.get("probability")
            out.append({"i": len(out), "texto": texto, "ini": ini, "fim": fim,
                        "prob": None if prob is None else round(float(prob), 4),
                        "seg": si, "fonte": "whisper"})
    return out


def de_segmentos(segmentos: list) -> list[dict]:
    """Palavras a partir só do texto de cada trecho, com o tempo do trecho
    repartido pelo tamanho de cada palavra. É só um ponto de partida: o
    alinhador corrige depois."""
    out: list[dict] = []
    for si, seg in enumerate(segmentos or []):
        toks = str(seg.get("text", "")).split()
        if not toks:
            continue
        s, e = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
        e = max(e, s)
        pesos = [max(1, len(chave_alinhamento(t))) for t in toks]
        total = sum(pesos)
        t = s
        for tok, p in zip(toks, pesos):
            d = (e - s) * p / total
            out.append({"i": len(out), "texto": tok, "ini": _f(t), "fim": _f(t + d),
                        "prob": None, "seg": si, "fonte": "estimada"})
            t += d
    return out


def chave_alinhamento(texto: str) -> str:
    """Só as letras que o alinhador conhece, em minúsculas.
    'Olá,' -> 'olá'; 'D'Ávila' -> "d'ávila"; '2026' -> ''."""
    t = unicodedata.normalize("NFC", texto.lower())
    t = t.replace("’", "'").replace("‘", "'")
    return "".join(c for c in t if c in _ALFABETO).strip("'-")


def sem_sobreposicao(palavras: list[dict]) -> list[dict]:
    """Última garantia antes de gravar: em ordem e sem sobreposição. Quando
    duas se encostam por arredondamento (grade de 10 ms do volume), quem cede
    é a palavra sem alinhamento fino."""
    for i in range(1, len(palavras)):
        ant, w = palavras[i - 1], palavras[i]
        if w["ini"] >= ant["fim"]:
            continue
        if w.get("fonte") == "ctc" and ant.get("fonte") != "ctc" and w["ini"] >= ant["ini"]:
            ant["fim"] = w["ini"]
        else:
            w["ini"] = ant["fim"]
            w["fim"] = max(w["fim"], w["ini"])
    return palavras


def renumerar(palavras: list[dict]) -> list[dict]:
    for i, w in enumerate(palavras):
        w["i"] = i
    return palavras


def para_json(palavras: list[dict]) -> list[dict]:
    """Garante tipos simples (o MLX devolve numpy.float64)."""
    out = []
    for w in palavras:
        d = dict(w)
        d["ini"], d["fim"] = _f(d["ini"]), _f(d["fim"])
        if d.get("prob") is not None:
            d["prob"] = round(float(d["prob"]), 4)
        out.append(d)
    return out


_ESPACOS = re.compile(r"\s+")


def texto_de(palavras: list[dict]) -> str:
    return _ESPACOS.sub(" ", " ".join(w["texto"] for w in palavras)).strip()
