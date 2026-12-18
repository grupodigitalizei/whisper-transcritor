"""Prepara um arquivo para edição: palavras com o tempo certo + volume.

Entrada: a mídia original e o JSON da transcrição que o app já salvou.
Saída, na pasta de resultados do arquivo:
  <base>_palavras.json   palavras com tempo (formato em palavras.py)
  <base>_volume.npy      volume em dB a cada 10 ms (float16)

Não transcreve de novo: o alinhador usa o texto que já existe e só acerta
o tempo. Se a transcrição já veio com tempo por palavra (word_timestamps),
esse tempo é o ponto de partida.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import tempfile

import numpy as np

from . import alinhar as A
from . import audio as Au
from . import palavras as P
from . import perfil as Pf

VERSAO = 1


def caminhos(pasta_resultado: str, base: str) -> tuple[str, str]:
    return (os.path.join(pasta_resultado, f"{base}_palavras.json"),
            os.path.join(pasta_resultado, f"{base}_volume.npy"))


def _grava_json(caminho: str, dados) -> None:
    d = os.path.dirname(caminho)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False)
        os.replace(tmp, caminho)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def preparar(midia: str, resultado_json: dict, pasta_resultado: str, base: str,
             progresso=None, usar_alinhador: bool | None = None,
             palavras_iniciais: list | None = None) -> dict:
    """Faz o trabalho e grava os dois arquivos. Devolve um resumo.

    `palavras_iniciais`: palavras que a transcrição acabou de produzir (com o
    tempo por palavra do Whisper). Sem elas, parte do texto de cada trecho."""
    def _p(frac: float, etapa: str):
        if progresso:
            progresso(max(0.0, min(1.0, frac)), etapa)

    segs = resultado_json.get("segments") or []
    if palavras_iniciais:
        pals = [dict(w) for w in palavras_iniciais]
    elif any(s.get("words") for s in segs):
        pals = P.de_whisper(segs)
    else:
        pals = P.de_segmentos(segs)
    _p(0.02, "Lendo o áudio")
    som = Au.carregar(midia)
    dur = round(som.size / Au.SR, 3)
    _p(0.10, "Medindo o volume")
    vol = Pf.calcular(som, Au.SR)
    limiar = Pf.limiar_auto(vol)

    if usar_alinhador is None:
        usar_alinhador = A.disponivel()
    metodo = "volume"
    if usar_alinhador and pals:
        _p(0.15, "Alinhando as palavras")
        A.alinhar(som, pals, Au.SR, progresso=lambda f: _p(0.15 + 0.8 * f, "Alinhando as palavras"))
        metodo = "ctc"
    Pf.ajustar_bordas(pals, vol, limiar)
    for w in pals:
        w["ini"] = min(max(w["ini"], 0.0), dur)
        w["fim"] = min(max(w["fim"], w["ini"]), dur)
    P.sem_sobreposicao(pals)
    P.renumerar(pals)

    cam_pal, cam_vol = caminhos(pasta_resultado, base)
    os.makedirs(pasta_resultado, exist_ok=True)
    np.save(cam_vol, vol.astype(np.float16))
    fontes: dict[str, int] = {}
    for w in pals:
        fontes[w["fonte"]] = fontes.get(w["fonte"], 0) + 1
    dados = {
        "versao": VERSAO,
        "duracao": dur,
        "metodo": metodo,
        "modelo_alinhador": A.MODELO if metodo == "ctc" else None,
        "limiar_db": round(limiar, 1),
        "passo_volume": Pf.PASSO,
        "criado": _dt.datetime.now().isoformat(timespec="seconds"),
        "fontes": fontes,
        "palavras": P.para_json(pals),
        # Som de voz sem palavra (hesitação, repetição, palavra perdida,
        # respiração forte). Índices "antes"/"depois" apontam para "palavras".
        "sons": Pf.sons_entre_palavras(pals, vol, limiar),
    }
    _grava_json(cam_pal, dados)
    _p(1.0, "Pronto")
    return {k: dados[k] for k in ("versao", "duracao", "metodo", "limiar_db", "fontes")} | {
        "total": len(pals), "sons": len(dados["sons"])}


def ler(pasta_resultado: str, base: str) -> dict | None:
    cam_pal, _ = caminhos(pasta_resultado, base)
    try:
        with open(cam_pal, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
