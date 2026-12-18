"""Cortes virais: o Claude escolhe os trechos, o editor monta cada um.

A transcrição vai em frases numeradas com tempo; o Claude devolve faixas de
frases (nunca reescreve). Cada corte vira uma edição própria do mesmo vídeo
(trechos da fonte, na ordem em que tocam), com as pausas tratadas pelo motor.
As regras vêm das skills decupagem-cortes-virais e decupagem-viral, resumidas
em instrucoes_cortes.md.
"""
from __future__ import annotations

import os
import re
from typing import Literal

from pydantic import BaseModel, Field

FEATURE = "Edição: cortes virais"
_AQUI = os.path.dirname(os.path.abspath(__file__))
MAX_CARACTERES = 300_000          # ~1h45 de fala; acima disso, dividir o arquivo
DUR_MIN, DUR_MAX = 20.0, 180.0     # aceita um pouco além de 30 s–2 min 30 (o motor ainda tira pausas)


class FaixaFrases(BaseModel):
    de: int = Field(description="Número da primeira frase da faixa")
    ate: int = Field(description="Número da última frase da faixa (inclusive)")


class CorteViral(BaseModel):
    titulo: str = Field(description="Título interno curto, caixa de frase")
    faixas: list[FaixaFrases] = Field(description="Faixas na ordem em que tocam; 1 faixa = bloco contínuo")
    gancho: str = Field(description="A primeira frase exata, como foi falada")
    efeito_gancho: Literal["curiosidade", "posicionamento", "inversao", "permissao"]
    fechamento: str = Field(description="A última frase exata")
    tipo_fechamento: Literal["sentenca", "promessa", "pergunta", "circularidade"]
    dor: str = Field(description="A dor específica, com as palavras do texto")
    sinais: list[str] = Field(description="Sinais de ouro presentes, ex.: ['S5 contraste', 'S10 fechamento']")
    mecanismos: list[str] = Field(default_factory=list)
    nota_obrigatoria: int = Field(ge=0, le=8)
    nota_extra: int = Field(ge=0, le=7)
    tier: Literal["A", "B", "C"]
    texto_tela: str | None = Field(default=None, description="Manchete de tela, só se nenhuma frase serve de gancho")
    legenda: str
    hashtags: list[str] = Field(default_factory=list)
    motivo: str = Field(description="Por que este corte funciona, 1 a 2 frases")


class Decupagem(BaseModel):
    cortes: list[CorteViral]
    observacao: str = Field(default="", description="Se o material é fraco ou algo chamou atenção")


def instrucoes() -> str:
    with open(os.path.join(_AQUI, "instrucoes_cortes.md"), encoding="utf-8") as f:
        return f.read()


def frases(palavras: list[dict], pausa_quebra: float = 1.2, max_palavras: int = 45) -> list[dict]:
    """Agrupa palavras em frases: quebra em . ? ! …, numa pausa longa ou num
    tamanho máximo. Cada frase: {"n", "ini", "fim", "i0", "i1", "texto"}."""
    out: list[dict] = []
    cur: list[int] = []
    for i, w in enumerate(palavras):
        if cur and (w["ini"] - palavras[cur[-1]]["fim"] > pausa_quebra or len(cur) >= max_palavras):
            out.append(cur)
            cur = []
        cur.append(i)
        if re.search(r"[.?!…]$", w["texto"]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [{"n": n + 1, "i0": idx[0], "i1": idx[-1], "ini": palavras[idx[0]]["ini"],
             "fim": palavras[idx[-1]]["fim"],
             "texto": " ".join(palavras[i]["texto"] for i in idx)} for n, idx in enumerate(out)]


def _mmss(t: float) -> str:
    m, s = divmod(max(0.0, t), 60)
    h, m = divmod(int(m), 60)
    return (f"{h}:{m:02d}:{s:04.1f}" if h else f"{m:02d}:{s:04.1f}")


def texto_para_ia(fr: list[dict], *, quantidade: int, contexto: str = "", titulo: str = "") -> str:
    linhas = [f"Arquivo: {titulo}" if titulo else "",
              f"Contexto editorial (de quem pediu): {contexto.strip()}" if contexto.strip() else "",
              f"Quantos cortes no máximo: {quantidade}. Pode devolver menos (ou nenhum) se o material não render.",
              "", "<transcricao>"]
    for f in fr:
        linhas.append(f"[{f['n']}] {_mmss(f['ini'])}–{_mmss(f['fim'])} {f['texto']}")
    linhas.append("</transcricao>")
    return "\n".join(x for x in linhas if x is not None)


def validar(dec: Decupagem, fr: list[dict], primeiro_id: int = 1) -> tuple[list[dict], list[str]]:
    """Converte faixas de frases em trechos da fonte e descarta o que não serve.
    Devolve (cortes, avisos). Os ids começam em `primeiro_id` e nunca se repetem
    entre sugestões (uma aba antiga num "corte 2" não pode cair num corte novo)."""
    por_n = {f["n"]: f for f in fr}
    cortes, avisos, usadas = [], [], set()
    for k, c in enumerate(dec.cortes):
        trechos, ok = [], True
        frases_usadas = set()
        faixas_ok = []
        for fx in c.faixas[:3]:
            a, b = min(fx.de, fx.ate), max(fx.de, fx.ate)
            if a not in por_n or b not in por_n:
                ok = False
                break
            if frases_usadas & set(range(a, b + 1)):
                ok = None          # faixas do mesmo corte se cruzando: tocaria trecho duas vezes
                break
            trechos.append([round(por_n[a]["ini"], 3), round(por_n[b]["fim"], 3)])
            frases_usadas.update(range(a, b + 1))
            faixas_ok.append({"de": a, "ate": b})
        if ok is None:
            avisos.append(f"Corte “{c.titulo}” repetia o mesmo trecho dentro dele e ficou de fora.")
            continue
        if not ok or not trechos:
            avisos.append(f"Corte “{c.titulo}” apontou frases que não existem e ficou de fora.")
            continue
        dur = sum(b - a for a, b in trechos)
        if not (DUR_MIN <= dur <= DUR_MAX):
            avisos.append(f"Corte “{c.titulo}” tem {dur:.0f} s (fora de 20 s a 3 min) e ficou de fora.")
            continue
        if frases_usadas & usadas:
            avisos.append(f"Corte “{c.titulo}” repetia trecho de outro corte e ficou de fora.")
            continue
        usadas |= frases_usadas
        d = c.model_dump()
        d.update(id=0, trechos=trechos, duracao_bruta=round(dur, 1),
                 costuras=len(trechos) - 1, faixas=faixas_ok)
        cortes.append(d)
    ordem = {"A": 0, "B": 1, "C": 2}
    cortes.sort(key=lambda x: (ordem[x["tier"]], -(x["nota_obrigatoria"] + x["nota_extra"]), x["duracao_bruta"]))
    for i, c in enumerate(cortes):
        c["id"] = primeiro_id + i
    return cortes, avisos


def sugerir(palavras: list[dict], *, quantidade: int = 5, contexto: str = "", titulo: str = "",
            usuario: str = "admin", texto_ai=None, primeiro_id: int = 1) -> dict:
    """Chama a IA e devolve {"cortes", "avisos", "observacao", "frases"}.
    Levanta RuntimeError com mensagem legível quando não dá."""
    fr = frases(palavras)
    if not fr:
        raise RuntimeError("Este arquivo não tem fala transcrita.")
    texto = texto_para_ia(fr, quantidade=max(1, min(int(quantidade), 12)), contexto=contexto, titulo=titulo)
    if len(texto) > MAX_CARACTERES:
        raise RuntimeError("A transcrição é longa demais para uma análise só (mais de ~1h45). "
                           "Divida o vídeo e tente de novo.")
    if texto_ai is None:
        from carousel import ai
        texto_ai = ai.text(FEATURE, usuario)
        if not texto_ai.available():
            raise RuntimeError("A IA de texto não está configurada. Coloque a chave da Anthropic em "
                               "Configurações → IA.")
    obj, _uso = texto_ai.parse(instrucoes(), [{"type": "text", "text": texto}], Decupagem,
                               effort="high", max_tokens=16000)
    cortes, avisos = validar(obj, fr, primeiro_id)
    return {"cortes": cortes, "avisos": avisos, "observacao": obj.observacao, "frases": len(fr)}
