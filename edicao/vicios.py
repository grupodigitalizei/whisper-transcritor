"""Vícios de fala, repetições e sons sem palavra.

Três fontes, porque o Whisper "limpa" a fala (Parte A, 18/11/26: nenhum
modelo escreveu "hã" em 9 min de aulas):
  1. palavras escritas que são vício ("hã", "hum", "é...");
  2. repetição de 1 a 5 palavras seguidas ("que que", "eu eu acho"): sai a
     primeira cópia. Repetição com pontuação ("nunca, nunca!") é ênfase e fica;
  3. sons com voz e sem palavra (perfil.sons_entre_palavras): hesitação
     forte vira sugestão de corte; som fraco é respiração e fica.

Nada aqui corta sozinho: cada item é uma sugestão com o motivo. O perfil
define quais já entram aceitas (ver `aceitas`). "Né?", "sabe?" e "entende?"
ficam sempre: são a voz de quem fala (agente-humanizador).
"""
from __future__ import annotations

import re
import unicodedata

_VICIOS = {"hã", "hãã", "ã", "ãh", "ãã", "ah", "ahn", "eh", "éé", "hum", "humm", "hm", "hmm",
           "uh", "uhm", "mm", "mmm"}
_FICAM = {"né", "sabe", "entende", "entendeu", "tá", "viu"}
_ENFASE = {"nunca", "nao", "sim", "muito", "jamais", "sempre", "nada", "tudo", "todo", "toda",
           "mais", "bem", "grande", "forte", "longe", "perto", "devagar", "rapido"}


def _base(t: str) -> str:
    return re.sub(r"[^\wà-ú]", "", t.lower())


def _sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def _vicio_escrito(w: dict) -> bool:
    b = _base(w["texto"])
    if b in _FICAM:
        return False
    if b in _VICIOS:
        return True
    # "é..." sozinho é hesitação; "é" sem reticências é o verbo e fica.
    return b == "é" and w["texto"].rstrip().endswith(("...", "…"))


def detectar(palavras: list[dict], sons: list[dict] = (), limiar_db: float = -46.0) -> list[dict]:
    """Sugestões em ordem de tempo:
      {"id", "tipo": "vicio"|"repeticao"|"hesitacao"|"respiro", "ini", "fim",
       "palavras": [i, ...], "texto", "motivo", "acao": "remover"|"manter"}
    `ini`/`fim` seguem o formato do motor: começo da 1ª palavra tirada até o
    começo da 1ª palavra mantida depois (o motor acha o ponto quieto)."""
    out: list[dict] = []
    n = len(palavras)

    def prox_ini(j: int, fim: float) -> float:
        return palavras[j + 1]["ini"] if j + 1 < n else fim

    for i, w in enumerate(palavras):
        if _vicio_escrito(w):
            out.append({"tipo": "vicio", "ini": w["ini"], "fim": prox_ini(i, w["fim"]),
                        "palavras": [i], "texto": w["texto"],
                        "motivo": "Vício de fala", "acao": "remover", "certeza": "alta"})

    i = 0
    usadas: set[int] = set()
    while i < n:
        achou = False
        for tam in range(5, 0, -1):
            if i + 2 * tam > n:
                continue
            a = [_base(x["texto"]) for x in palavras[i:i + tam]]
            b = [_base(x["texto"]) for x in palavras[i + tam:i + 2 * tam]]
            if not all(a) or a != b:
                continue
            if tam == 1 and len(a[0]) <= 1 and a[0] not in {"e", "o", "a", "é"}:
                continue
            primeira = palavras[i:i + tam]
            final = primeira[-1]["texto"].rstrip()
            if final.endswith((".", "?", "!", "…")):
                # "…histórias. Histórias que…": frase nova retomando a palavra,
                # não é gagueira.
                continue
            # ênfase: "muito, muito", "nunca, nunca" — a repetição é a intenção
            # (o Whisper costuma tirar a vírgula: a palavra de ênfase basta)
            enfase = tam <= 2 and \
                any(_sem_acento(_base(x["texto"])) in _ENFASE for x in primeira)
            idx = list(range(i, i + tam))
            if not usadas.intersection(idx):
                if enfase:
                    motivo, acao, certeza = "Ênfase: a repetição fica", "manter", "alta"
                elif final.endswith(","):
                    # "a gente, a gente": costuma ser recomeço, mas pode ser ritmo
                    motivo, acao, certeza = "Repetição com vírgula: confira", "remover", "baixa"
                else:
                    motivo, acao, certeza = "Repetição: sai a primeira cópia", "remover", "alta"
                out.append({"tipo": "repeticao", "ini": primeira[0]["ini"],
                            "fim": palavras[i + tam]["ini"], "palavras": idx,
                            "texto": " ".join(x["texto"] for x in primeira),
                            "motivo": motivo, "acao": acao, "certeza": certeza})
                usadas.update(idx)
            i += tam
            achou = True
            break
        if not achou:
            i += 1

    for s in sons:
        forte = s.get("pico_db", -100) >= limiar_db + 22
        curto = (s["fim"] - s["ini"]) <= 1.5
        depois = s.get("depois")
        fim = palavras[depois]["ini"] if depois is not None and depois < n else s["fim"]
        if forte and curto:
            out.append({"tipo": "hesitacao", "ini": s["ini"], "fim": fim, "palavras": [],
                        "texto": "(som sem palavra)",
                        "motivo": "Voz sem palavra escrita: hesitação, repetição ou palavra perdida",
                        "acao": "remover", "certeza": "baixa"})
        else:
            out.append({"tipo": "respiro", "ini": s["ini"], "fim": s["fim"], "palavras": [],
                        "texto": "(respiração)", "motivo": "Som fraco: respiração, fica",
                        "acao": "manter", "certeza": "alta"})

    out.sort(key=lambda x: x["ini"])
    for k, x in enumerate(out):
        x["id"] = k
        x["ini"], x["fim"] = round(x["ini"], 3), round(max(x["fim"], x["ini"]), 3)
    return out


def aceitas(sugestoes: list[dict], perfil_id: str) -> list[dict]:
    """O que entra cortado sem a pessoa precisar marcar.
    - ADIN natural: só o que tem certeza alta (vício escrito, repetição sem
      vírgula). Hesitação sem palavra e repetição com vírgula ficam para
      conferir na tela (podem ser uma palavra perdida ou o ritmo da fala).
    - Seco e Justo: tudo que tem acao "remover"."""
    if perfil_id == "adin":
        return [s for s in sugestoes if s["acao"] == "remover" and s.get("certeza") == "alta"]
    return [s for s in sugestoes if s["acao"] == "remover"]
