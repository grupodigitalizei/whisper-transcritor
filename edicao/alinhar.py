"""Alinhamento fino das palavras por CTC (o mesmo método do WhisperX).

Um modelo wav2vec2 treinado em português diz, a cada 20 ms, qual letra está
soando. Com o texto já conhecido (vindo do Whisper), um Viterbi encontra o
caminho mais provável das letras pelo tempo, e daí sai o início e o fim de
cada palavra com precisão de 20 ms. O tempo do Whisper sozinho erra ~0,1 s e
deriva em arquivos longos.

O modelo NÃO é baixado aqui: rode `modelos/baixar.sh` uma vez. Sem ele, o
alinhador se declara indisponível e o app usa o ajuste pelo volume.
"""
from __future__ import annotations

import os
import threading
import time

import numpy as np

from . import palavras as P

MODELO = os.environ.get("EDICAO_ALINHADOR", "jonatasgrosman/wav2vec2-large-xlsr-53-portuguese")
# Versão exata do modelo (commit no Hugging Face): o mesmo peso que foi medido,
# mesmo que o dono do repositório publique outro depois.
REVISAO = os.environ.get("EDICAO_ALINHADOR_REVISAO", "634ac655299bcdc46c83bc01da9bab52d2987e4f")
QUADRO = 0.02            # s por quadro do wav2vec2 (320 amostras a 16 kHz)
BLOCO_MAX = 30.0         # s de áudio por passada do modelo
FOLGA = 0.6              # s de áudio a mais de cada lado do bloco
DESVIO_MAX = 2.0         # s: mais que isso do tempo do Whisper = alinhamento errado
OCIOSO = 10 * 60         # s parado até soltar o modelo da memória
# Vieses medidos (áudio sintético com tempo exato, 18/11/26): a letra "dispara"
# no CTC ~0,04 s depois do começo real da palavra e some ~0,12 s antes do fim.
# Onde há silêncio entre palavras, o ajuste pelo volume (perfil.py) corrige;
# na fala corrida não há silêncio, então a correção vem daqui.
ADIANTA_INI = 0.04
ESTICA_FIM = 0.12
# Palavra com menos que isto por letra foi "espremida" pelo alinhamento
# (texto do Whisper que não bate com o áudio): vira duvidosa.
MIN_POR_LETRA = 0.02
CONF_MIN = 0.10          # nota do modelo abaixo disto = provavelmente outra palavra

_lock = threading.Lock()
_estado: dict = {"modelo": None, "proc": None, "vocab": None, "usado": 0.0, "timer": None}


def disponivel() -> bool:
    try:
        import transformers  # noqa: F401
        from huggingface_hub import try_to_load_from_cache
    except Exception:
        return False
    achou = try_to_load_from_cache(MODELO, "config.json", revision=REVISAO)
    return isinstance(achou, str)


def _carregar():
    if _estado["modelo"] is not None:
        return
    from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor
    proc = Wav2Vec2Processor.from_pretrained(MODELO, revision=REVISAO, local_files_only=True)
    modelo = Wav2Vec2ForCTC.from_pretrained(MODELO, revision=REVISAO,
                                            local_files_only=True).eval()
    _estado.update(modelo=modelo, proc=proc, vocab=proc.tokenizer.get_vocab())


def _agendar_descarga():
    if _estado["timer"]:
        _estado["timer"].cancel()

    def _solta():
        with _lock:
            if time.time() - _estado["usado"] >= OCIOSO - 1:
                _estado.update(modelo=None, proc=None, vocab=None, timer=None)
    t = threading.Timer(OCIOSO, _solta)
    t.daemon = True
    t.start()
    _estado["timer"] = t


def descarregar():
    with _lock:
        if _estado["timer"]:
            _estado["timer"].cancel()
        _estado.update(modelo=None, proc=None, vocab=None, timer=None)


def _emissoes(trecho: np.ndarray) -> np.ndarray:
    import torch
    proc, modelo = _estado["proc"], _estado["modelo"]
    entrada = proc(trecho, sampling_rate=16000, return_tensors="pt").input_values
    with torch.inference_mode():
        logits = modelo(entrada).logits[0]
    return torch.log_softmax(logits, dim=-1).float().numpy()


def viterbi(logp: np.ndarray, tokens: list[int], branco: int = 0) -> list[tuple[int, int]] | None:
    """Alinhamento CTC forçado. Devolve, para cada token, (primeiro, último)
    quadro em que ele soa; None se o texto não cabe no áudio."""
    T, L = logp.shape[0], len(tokens)
    if L == 0:
        return []
    ext = [branco]
    for tk in tokens:
        ext += [tk, branco]
    S = len(ext)
    ext_a = np.array(ext)
    # Pulo s-2 -> s só vale entre letras diferentes (não entre brancos).
    pula = np.zeros(S, dtype=bool)
    for s in range(2, S):
        pula[s] = ext[s] != branco and ext[s] != ext[s - 2]
    NEG = -1e30
    alfa = np.full(S, NEG)
    alfa[0] = logp[0, branco]
    if S > 1:
        alfa[1] = logp[0, ext[1]]
    volta = np.zeros((T, S), dtype=np.int8)   # 0 = ficou, 1 = veio de s-1, 2 = de s-2
    for t in range(1, T):
        fica = alfa
        de1 = np.concatenate([[NEG], alfa[:-1]])
        de2 = np.where(pula, np.concatenate([[NEG, NEG], alfa[:-2]]), NEG)
        pilha = np.stack([fica, de1, de2])
        esc = np.argmax(pilha, axis=0)
        alfa = pilha[esc, np.arange(S)] + logp[t, ext_a]
        volta[t] = esc
    fim = S - 1 if S == 1 or alfa[S - 1] >= alfa[S - 2] else S - 2
    if alfa[fim] <= NEG / 2:
        return None
    caminho = np.empty(T, dtype=np.int64)
    s = fim
    for t in range(T - 1, -1, -1):
        caminho[t] = s
        s -= int(volta[t, s])
    if s < 0 or (caminho[0] > 1):
        return None
    spans: list[list[int]] = [[-1, -1] for _ in range(L)]
    for t, s in enumerate(caminho):
        if s % 2 == 1:
            k = s // 2
            if spans[k][0] < 0:
                spans[k][0] = t
            spans[k][1] = t
    if any(a < 0 for a, _ in spans):
        return None
    return [(a, b) for a, b in spans]


def _blocos(pals: list[dict]) -> list[list[int]]:
    """Agrupa índices de palavras em blocos de até BLOCO_MAX segundos, quebrando
    de preferência na troca de trecho do Whisper."""
    blocos: list[list[int]] = []
    atual: list[int] = []
    for i, w in enumerate(pals):
        if atual:
            ini_bloco = pals[atual[0]]["ini"]
            troca = w.get("seg") != pals[atual[-1]].get("seg")
            if w["fim"] - ini_bloco > BLOCO_MAX or (troca and w["fim"] - ini_bloco > BLOCO_MAX / 2):
                blocos.append(atual)
                atual = []
        atual.append(i)
    if atual:
        blocos.append(atual)
    return blocos


def alinhar(audio: np.ndarray, pals: list[dict], sr: int = 16000,
            progresso=None) -> list[dict]:
    """Corrige `ini`/`fim` das palavras in-place. Palavras que não dá para
    alinhar (números, símbolos) ficam com o tempo que tinham, encaixadas entre
    as vizinhas. Devolve a mesma lista."""
    if not pals:
        return pals
    dur = audio.size / sr
    with _lock:
        _carregar()
        _estado["usado"] = time.time()
        vocab = _estado["vocab"]
        branco = vocab.get("<pad>", 0)
        barra = vocab.get("|")
        blocos = _blocos(pals)
        for nb, idxs in enumerate(blocos):
            a = max(0.0, pals[idxs[0]]["ini"] - FOLGA)
            b = min(dur, pals[idxs[-1]]["fim"] + FOLGA)
            if b - a < 0.1:
                continue
            tokens: list[int] = []
            dono: list[int] = []        # índice da palavra de cada token (-1 = barra)
            for i in idxs:
                chave = P.chave_alinhamento(pals[i]["texto"])
                letras = [vocab[c] for c in chave if c in vocab]
                if not letras:
                    continue
                if tokens and barra is not None:
                    tokens.append(barra)
                    dono.append(-1)
                tokens += letras
                dono += [i] * len(letras)
            if not tokens:
                continue
            trecho = audio[int(a * sr):int(b * sr)]
            logp = _emissoes(trecho)
            spans = viterbi(logp, tokens, branco)
            if spans is None:
                continue
            por_palavra: dict[int, list[int]] = {}
            confs: dict[int, list[float]] = {}
            for (q0, q1), i, tk in zip(spans, dono, tokens):
                if i < 0:
                    continue
                r = por_palavra.setdefault(i, [q0, q1])
                r[0], r[1] = min(r[0], q0), max(r[1], q1)
                confs.setdefault(i, []).append(float(np.exp(logp[q0:q1 + 1, tk].max())))
            for i, (q0, q1) in por_palavra.items():
                novo_ini = round(a + q0 * QUADRO, 3)
                novo_fim = round(a + (q1 + 1) * QUADRO, 3)
                w = pals[i]
                if w.get("fonte") == "whisper" and abs(novo_ini - w["ini"]) > DESVIO_MAX:
                    continue
                w["ini"], w["fim"] = novo_ini, novo_fim
                w["fonte"] = "ctc"
                w["conf"] = round(float(np.mean(confs[i])), 3)
                letras = len(P.chave_alinhamento(w["texto"]))
                w["_espremida"] = letras >= 3 and (q1 + 1 - q0) * QUADRO < letras * MIN_POR_LETRA
            _estado["usado"] = time.time()
            if progresso:
                progresso((nb + 1) / len(blocos))
        _agendar_descarga()
    _acabamento(pals, dur)
    return pals



def _acabamento(pals: list[dict], dur: float) -> None:
    """Deixa a lista pronta para cortar:
      1. ordem e nada sobreposto (blocos vizinhos alinhados em separado podem
         se cruzar na emenda);
      2. corrige os vieses do CTC (começo ~0,04 s tarde, fim ~0,12 s cedo),
         sem invadir a palavra vizinha;
      3. marca "duvidosa" a palavra que o alinhamento espremeu, que cruzou a
         anterior ou que o modelo quase não reconheceu (texto do Whisper que
         não bate com o que foi dito). O editor mostra essas para conferir."""
    for i, w in enumerate(pals):
        ant = pals[i - 1] if i else None
        ant_fim = ant["fim"] if ant else 0.0
        cruzou = bool(ant) and w.get("fonte") == "ctc" and ant.get("fonte") == "ctc" \
            and w["ini"] < ant["ini"]
        if w.get("fonte") == "ctc":
            w["ini"] = w["ini"] - ADIANTA_INI
        elif w["ini"] < ant_fim:
            dur_w = max(w["fim"] - w["ini"], 0.0)
            w["ini"] = ant_fim
            w["fim"] = w["ini"] + min(dur_w, 0.3)
        w["ini"] = round(max(w["ini"], ant_fim), 3)
        w["fim"] = round(min(max(w["fim"], w["ini"] + QUADRO), max(dur, w["ini"])), 3)
        # Palavra curta ("o", "é", "eu") é dita de passagem e o modelo dá nota
        # baixa sem estar errada; só conta nota baixa em palavra de 4+ letras.
        nota_baixa = w.get("fonte") == "ctc" and w.get("conf", 1.0) < CONF_MIN \
            and len(P.chave_alinhamento(w["texto"])) >= 4
        duv = bool(w.pop("_espremida", False)) or cruzou or nota_baixa
        if duv:
            w["duvidosa"] = True
        else:
            w.pop("duvidosa", None)
    for i, w in enumerate(pals):
        if w.get("fonte") != "ctc":
            continue
        limite = pals[i + 1]["ini"] if i + 1 < len(pals) else dur
        w["fim"] = round(max(w["fim"], min(w["fim"] + ESTICA_FIM, limite)), 3)
