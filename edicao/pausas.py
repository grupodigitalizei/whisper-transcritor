"""As pausas do vídeo e o que fazer com cada uma.

O motor de volume (silencio.py) corta toda pausa que passa de `junta`
(0,25 s no perfil ADIN). Isso deixa a fala enxuta, mas também arranca o
respiro de um momento de emoção. Aqui cada pausa vira um objeto com uma
decisão e o motivo:

  cortar    some (o padrão do motor);
  encurtar  fica uma pausa curta (`alvo` segundos), o meio sai;
  manter    fica inteira.

As regras vêm das skills de edição e decupagem (edicao-video-adin,
decupagem-viral, decupagem-cortes-virais):
  - pausa antes de uma revelação, de uma confissão, de vulnerabilidade, fica;
  - pausa longa de gravação (3 s ou mais) é troca de tomada e sai; perto de
    emoção vai para a IA, que pode deixar um respiro de até 1 s;
  - pausa depois de pergunta fica curta (é o tempo de a pessoa pensar);
  - no trecho sem cortes (ex.: o CTA), nada sai;
  - na dúvida, mantém: "o editor pode cortar, não pode acrescentar".
As pausas que as regras não resolvem com segurança ficam `duvidosa=True` e
vão para a IA (ia.py), quando a pessoa pediu.
"""
from __future__ import annotations

import re
import unicodedata

CORTAR, ENCURTAR, MANTER = "cortar", "encurtar", "manter"

# Palavras que costumam anunciar ou carregar emoção (revelação, confissão,
# perda, fé). Não decidem sozinhas: marcam a pausa como duvidosa para a IA.
_EMOCAO = {
    "nunca", "verdade", "confesso", "confessar", "contei", "chorei", "chorar", "choro",
    "lagrimas", "dor", "doi", "doeu", "perdi", "perda", "perdeu", "morreu", "morte",
    "morrer", "luto", "medo", "sozinha", "sozinho", "solidao", "abuso", "abusada",
    "trauma", "culpa", "vergonha", "deus", "amor", "perdao", "perdoar", "perdoei",
    "saudade", "ferida", "coracao", "sofri", "sofrimento", "sofrer", "desisti",
    "desistir", "depressao", "ansiedade", "panico", "suicidio", "cura", "curou",
    "libertacao", "milagre", "orei", "oracao", "filho", "filha", "mae", "pai",
    "abandono", "abandonada", "abandonado", "rejeicao", "rejeitada", "rejeitado",
}
_CONFIRMACAO = {"certo", "ne", "ta", "ok", "bom", "entendeu", "viu", "sabe", "nao", "combinado",
                "beleza", "concorda", "entende"}
_ABERTURA_REVELACAO = re.compile(
    r"^(e )?(eu )?(nunca|ninguem|a verdade|sabe o que|quer saber|naquele dia|foi ai|"
    r"e foi quando|ate que|so que|mas)\b")


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _texto(pals: list[dict]) -> str:
    return " ".join(w["texto"] for w in pals)


def listar(pedacos: list[list], palavras: list[dict], volume=None,
           contexto: int = 10, remover=()) -> list[dict]:
    """Pausas entre trechos mantidos consecutivos.

    Só conta a pausa "natural": onde nenhuma das bordas é borda de remoção
    (ali o vão é o que foi tirado, não um silêncio). Cada pausa:
      {"id", "ini", "fim", "dur", "antes": "…texto", "depois": "texto…",
       "fim_de_frase", "pergunta", "reticencias", "nivel_db"}
    `ini`/`fim` são o vão entre o fim de um trecho e o começo do próximo
    (já com as folgas que o motor deixou)."""
    import bisect
    fins = [w["fim"] for w in palavras]      # em ordem (sem sobreposição, ver palavras.py)
    inis = [w["ini"] for w in palavras]
    out: list[dict] = []
    for i in range(len(pedacos) - 1):
        a, b = pedacos[i], pedacos[i + 1]
        if a[3] or b[2]:            # borda de remoção: não é pausa
            continue
        g0, g1 = a[1], b[0]
        if any(ra < g1 and rb > g0 for ra, rb in remover):
            continue                # o vão é uma fala tirada inteira, não pausa
        if g1 - g0 <= 0.02:
            continue
        k = bisect.bisect_right(fins, g0 + 0.15)
        antes = palavras[max(0, k - contexto):k]
        k = bisect.bisect_left(inis, g1 - 0.15)
        depois = palavras[k:k + contexto]
        ult = antes[-1]["texto"] if antes else ""
        # "…tá bom?", "…certo?": confirmação de passagem, não pergunta de verdade
        confirmacao = _norm(ult).strip("?!.,") in _CONFIRMACAO
        p = {
            "id": len(out), "ini": round(float(g0), 3), "fim": round(float(g1), 3),
            "dur": round(float(g1 - g0), 3),
            "antes": _texto(antes), "depois": _texto(depois),
            "fim_de_frase": bool(re.search(r"[.!?…]$", ult)),
            "pergunta": ult.endswith("?") and not confirmacao,
            "reticencias": ult.endswith("...") or ult.endswith("…"),
        }
        if volume is not None:
            p["nivel_db"] = round(volume(g0, g1), 1)
        out.append(p)
    return out


def classificar(pausas: list[dict], perfil_id: str = "adin",
                sem_cortes_de: float | None = None, zonas: list = ()) -> list[dict]:
    """Decide cada pausa pelas regras. Acrescenta "decisao", "alvo", "motivo",
    "duvidosa" e "fonte"="regra"."""
    natural = perfil_id == "adin"
    for p in pausas:
        d, alvo, motivo, duv = CORTAR, None, "Pausa vazia", False
        antes_n, depois_n = _norm(p["antes"]), _norm(p["depois"])
        palavras_em_volta = set(re.findall(r"[a-z]+", antes_n.split(".")[-1] + " " + depois_n))
        emocao = bool(palavras_em_volta & _EMOCAO)
        revelacao = bool(_ABERTURA_REVELACAO.search(depois_n))
        if (sem_cortes_de is not None and p["ini"] >= sem_cortes_de) or any(
                za <= p["ini"] and p["fim"] <= zb for za, zb in zonas):
            d, motivo = MANTER, "Trecho sem cortes"
        elif p["dur"] >= 3.0:
            # Em vídeo de roteiro, 3 s parado é troca de tomada: sai (é o que o
            # corte aprovado da Andreia faz). Perto de emoção, a IA decide se
            # vira um respiro de até 1 s (regra das sessões clínicas).
            motivo = "Pausa longa de gravação (troca de tomada)"
            duv = natural and (emocao or revelacao)
        elif natural and (revelacao or (emocao and p["fim_de_frase"])):
            d, alvo, motivo, duv = ENCURTAR, min(p["dur"], 0.8), \
                "Antes de um momento de emoção: respiro mantido", True
        elif natural and p["pergunta"]:
            d, alvo, motivo = ENCURTAR, min(p["dur"], 0.5), "Depois de pergunta: tempo de pensar"
        elif natural and p["reticencias"]:
            d, alvo, motivo, duv = ENCURTAR, min(p["dur"], 0.6), "Reticências: pausa intencional", True
        elif natural and emocao and p["dur"] >= 0.6:
            duv, motivo = True, "Pausa vazia, mas perto de um assunto sensível"
        if alvo is not None and alvo >= p["dur"] - 0.02:
            d, alvo = MANTER, None
        p.update(decisao=d, alvo=alvo, motivo=motivo, duvidosa=duv, fonte="regra")
    return pausas


def aplicar(pedacos: list[list], pausas: list[dict]) -> list[list]:
    """Aplica as decisões nos trechos. Manter junta os dois trechos; encurtar
    estende o fim de um e o começo do outro em alvo/2 cada (o meio sai)."""
    por_vao = {(round(p["ini"], 3), round(p["fim"], 3)): p for p in pausas}
    out = [list(x) for x in pedacos]
    resultado: list[list] = []
    for iv in out:
        if resultado:
            ant = resultado[-1]
            p = por_vao.get((round(ant[1], 3), round(iv[0], 3)))
            if p and p["decisao"] == MANTER:
                ant[1], ant[3] = iv[1], iv[3]
                continue
            if p and p["decisao"] == ENCURTAR:
                alvo = p.get("alvo")
                try:
                    alvo = float(alvo) if alvo is not None else 0.6
                except (TypeError, ValueError):
                    alvo = 0.6
                alvo = max(0.0, min(alvo, float(p["fim"]) - float(p["ini"])))
                meio = alvo / 2
                novo_fim = min(ant[1] + meio, (ant[1] + iv[0]) / 2)
                novo_ini = max(iv[0] - meio, novo_fim)
                ant[1] = novo_fim
                iv = [novo_ini, iv[1], iv[2], iv[3]]
        resultado.append(list(iv))
    return resultado


def resumo(pausas: list[dict]) -> dict:
    r = {CORTAR: 0, ENCURTAR: 0, MANTER: 0, "duvidosas": 0, "segundos_cortados": 0.0}
    for p in pausas:
        r[p["decisao"]] += 1
        r["duvidosas"] += bool(p.get("duvidosa"))
        if p["decisao"] == CORTAR:
            r["segundos_cortados"] += float(p["dur"])
        elif p["decisao"] == ENCURTAR and p.get("alvo") is not None:
            r["segundos_cortados"] += max(0.0, float(p["dur"]) - float(p["alvo"]))
    r["segundos_cortados"] = round(r["segundos_cortados"], 2)
    return r
