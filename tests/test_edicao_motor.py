"""Editor nativo · Parte C: o motor de cortes.

- silencio.py reproduz o editar_andreia.py quadro a quadro (os 5 vídeos da
  Andreia aprovados, quando os arquivos de referência estão nesta máquina);
- pausas.py decide cada pausa pelas regras das skills;
- vicios.py sugere o que cortar (e o que nunca cortar);
- ia.py decide as duvidosas (IA simulada aqui);
- cortes.py junta tudo.
"""
import json
import os
import sys
import wave

import numpy as np
import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from edicao import cortes as C  # noqa: E402
from edicao import ia as IA  # noqa: E402
from edicao import pausas as Pa  # noqa: E402
from edicao import silencio as Si  # noqa: E402
from edicao import vicios as Vi  # noqa: E402

SR = 16000
FPS = 30000 / 1001


def _som(trechos):
    """[(duração, voz?)] -> áudio; voz = tom de 220 Hz a -12 dBFS."""
    partes = []
    for dur, voz in trechos:
        n = int(dur * SR)
        t = np.arange(n) / SR
        partes.append((0.25 * np.sin(2 * np.pi * 220 * t)).astype(np.float32) if voz
                      else np.zeros(n, dtype=np.float32))
    return np.concatenate(partes)


# ── referência: os vídeos da Andreia já aprovados ──────────────
REF = "/Users/jhow/Projects/edicao-andreia/_trabalho"


@pytest.mark.skipif(not os.path.isdir(REF), reason="referência da Andreia só existe no Mac do Jonathas")
@pytest.mark.parametrize("v", ["v2", "v3", "v4", "v5", "v6b"])
def test_reproduz_o_editar_andreia_quadro_a_quadro(v):
    cfg = json.load(open(f"{REF}/{v}/config.json"))
    w = wave.open(f"{REF}/proxy/{cfg['proxy']}_voz.wav")
    x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    L = Si.Volume(x, w.getframerate(), offset=cfg["offset"])
    ped = Si.trechos_de_fala(L, Si.PERFIS["adin"], cfg["trechos"], cfg.get("remover", []),
                             cfg.get("remover_exato", []), cfg.get("sem_cortes_de"))
    assert Si.para_quadros(ped, FPS, offset=cfg["offset"]) == json.load(open(f"{REF}/{v}/frames.json"))


# ── silencio.py ────────────────────────────────────────────────
def test_volume_igual_a_conta_direta():
    x = (np.random.default_rng(0).normal(0, 0.1, SR)).astype(np.float32)
    L = Si.Volume(x, SR)
    q = x[int(0.2 * SR):int(0.3 * SR)]
    assert L(0.2, 0.3) == pytest.approx(20 * np.log10(np.sqrt((q ** 2).mean()) + 1e-7), abs=1e-6)


def test_pausa_curta_fica_e_longa_sai():
    # fala · 0,15 s · fala · 0,8 s · fala
    som = _som([(0.5, False), (0.6, True), (0.15, False), (0.6, True), (0.8, False), (0.6, True), (0.5, False)])
    L = Si.Volume(som, SR)
    ped = Si.trechos_de_fala(L, Si.PERFIS["adin"], [[0.0, som.size / SR]])
    assert len(ped) == 2                                  # a pausa de 0,15 s ficou dentro da fala
    assert ped[0][0] == pytest.approx(0.46, abs=0.03)     # folga de 0,04 s antes da voz
    assert ped[0][1] > 1.85 and ped[1][0] < 2.65          # folgas na cauda e no começo


def test_remocao_parte_o_trecho_e_arredonda_para_dentro():
    som = _som([(0.3, False), (2.0, True), (0.3, False)])
    L = Si.Volume(som, SR)
    ped = Si.trechos_de_fala(L, Si.PERFIS["adin"], [[0.0, 2.6]], remover_exato=[(1.0, 1.5)])
    assert [round(p[1], 2) for p in ped][0] <= 1.0 and ped[1][0] >= 1.5
    q = Si.para_quadros(ped, FPS)
    assert q[0][1] <= int(1.0 * FPS) and q[1][0] >= int(np.ceil(1.5 * FPS)) - 0


def test_zona_sem_corte_mantem_a_pausa():
    som = _som([(0.3, False), (0.6, True), (0.8, False), (0.6, True), (0.3, False)])
    L = Si.Volume(som, SR)
    sem = Si.trechos_de_fala(L, Si.PERFIS["adin"], [[0.0, 2.6]])
    com = Si.trechos_de_fala(L, Si.PERFIS["adin"], [[0.0, 2.6]], zonas_sem_corte=[(0.9, 1.7)])
    assert len(sem) == 2 and len(com) == 1


def test_perfis_existem_e_sao_mais_secos_em_ordem():
    assert set(Si.PERFIS) == {"adin", "seco", "justo"}
    assert Si.PERFIS["justo"].junta < Si.PERFIS["adin"].junta
    assert Si.PERFIS["seco"].silencio_db > Si.PERFIS["adin"].silencio_db


# ── pausas.py ──────────────────────────────────────────────────
def _pausa(dur, antes, depois, **kw):
    p = {"id": 0, "ini": 10.0, "fim": 10.0 + dur, "dur": dur, "antes": antes, "depois": depois,
         "fim_de_frase": antes.rstrip()[-1:] in ".!?…", "pergunta": antes.rstrip().endswith("?"),
         "reticencias": antes.rstrip().endswith(("...", "…"))}
    p.update(kw)
    return p


def test_regras_das_pausas():
    casos = [
        (_pausa(0.6, "e então a gente vai abrir o arquivo", "e clicar em salvar"), "cortar", False),
        (_pausa(3.4, "vamos lá.", "Hoje o assunto é"), "cortar", False),
        (_pausa(3.4, "e foi aí.", "Eu nunca contei"), "cortar", True),
        (_pausa(1.0, "e foi muito difícil.", "Eu nunca contei isso para ninguém"), "encurtar", True),
        (_pausa(0.9, "o que você faria no meu lugar?", "Pois é"), "encurtar", False),
        (_pausa(0.9, "e eu fiquei pensando...", "e aí"), "encurtar", True),
    ]
    Pa.classificar([c[0] for c in casos], "adin")
    for p, decisao, duv in casos:
        assert (p["decisao"], p["duvidosa"]) == (decisao, duv), p["antes"]
    assert casos[3][0]["alvo"] == 0.8


def test_confirmacao_nao_e_pergunta():
    pausas_ = Pa.listar([[0, 1, False, False], [2, 3, False, False]],
                        [{"texto": "tá", "ini": 0.2, "fim": 0.5}, {"texto": "bom?", "ini": 0.5, "fim": 0.9},
                         {"texto": "Então", "ini": 2.0, "fim": 2.4}])
    assert pausas_[0]["pergunta"] is False


def test_perfil_seco_corta_tudo_e_trecho_sem_cortes_mantem():
    ps = [_pausa(3.4, "vamos lá.", "Eu nunca contei")]
    Pa.classificar(ps, "seco")
    assert ps[0]["decisao"] == "cortar"
    ps = [_pausa(0.7, "clique aqui", "e pronto")]
    Pa.classificar(ps, "adin", sem_cortes_de=5.0)
    assert ps[0]["decisao"] == "manter"


def test_aplicar_manter_junta_e_encurtar_deixa_o_alvo():
    ped = [[0.0, 1.0, False, False], [3.0, 4.0, False, False], [6.0, 7.0, False, False]]
    ps = [{"ini": 1.0, "fim": 3.0, "decisao": "manter"},
          {"ini": 4.0, "fim": 6.0, "decisao": "encurtar", "alvo": 0.8}]
    out = Pa.aplicar(ped, ps)
    assert out[0][:2] == [0.0, 4.4] and out[1][0] == pytest.approx(5.6)
    assert out[1][0] - out[0][1] == pytest.approx(1.2)   # o meio (1,2 s) sai, 0,8 s ficam


def test_borda_de_remocao_nao_e_pausa():
    assert Pa.listar([[0, 1, False, True], [2, 3, True, False]], []) == []


# ── vicios.py ──────────────────────────────────────────────────
def _pals(textos, passo=0.4):
    return [{"texto": t, "ini": i * passo, "fim": i * passo + passo * 0.8} for i, t in enumerate(textos)]


def test_vicios_escritos_e_o_que_fica():
    s = Vi.detectar(_pals(["Então", "hã,", "eu", "acho,", "né?", "é...", "é", "isso"]))
    tipos = {(x["texto"], x["tipo"]) for x in s}
    assert ("hã,", "vicio") in tipos and ("é...", "vicio") in tipos
    assert not any(x["texto"] in ("né?", "é") for x in s)


def test_repeticoes():
    s = Vi.detectar(_pals(["que", "que", "eu", "eu", "acho", "muito,", "muito", "bom.",
                           "Histórias.", "Histórias", "que", "a", "gente,", "a", "gente", "faz"]))
    por_texto = {x["texto"]: x for x in s if x["tipo"] == "repeticao"}
    assert por_texto["que"]["acao"] == "remover" and por_texto["que"]["certeza"] == "alta"
    assert por_texto["muito,"]["acao"] == "manter"           # ênfase
    assert "Histórias." not in por_texto                      # frase nova, não gagueira
    assert por_texto["a gente,"]["certeza"] == "baixa"
    assert por_texto["que"]["palavras"] == [0] and por_texto["que"]["fim"] == pytest.approx(0.4)


def test_sons_viram_hesitacao_ou_respiro_e_perfil_decide_o_que_entra():
    sons = [{"ini": 1.0, "fim": 1.4, "pico_db": -15.0, "depois": 1},
            {"ini": 2.0, "fim": 2.3, "pico_db": -40.0, "depois": 1}]
    s = Vi.detectar(_pals(["oi", "tudo"]), sons, -46.0)
    assert [x["tipo"] for x in s if x["tipo"] in ("hesitacao", "respiro")] == ["hesitacao", "respiro"]
    assert not any(x["tipo"] == "hesitacao" for x in Vi.aceitas(s, "adin"))
    assert any(x["tipo"] == "hesitacao" for x in Vi.aceitas(s, "seco"))


# ── ia.py ──────────────────────────────────────────────────────
class IAFalsa:
    def __init__(self, decisao="manter", explode=False):
        self.decisao, self.explode, self.chamadas = decisao, explode, []

    def parse(self, system, blocos, modelo, effort="low", max_tokens=8000):
        self.chamadas.append(blocos[0]["text"])
        if self.explode:
            raise RuntimeError("sem rede")
        ids = [int(x) for x in __import__("re").findall(r"^\[(\d+)\]", blocos[0]["text"], 8)]
        return modelo(pausas=[{"id": i, "decisao": self.decisao, "alvo_s": 0.7,
                               "motivo": "Antes da confissão"} for i in ids]), {}


def test_ia_decide_so_as_duvidosas_e_o_texto_vai_como_dado():
    ps = [_pausa(1.0, "foi difícil.", "Eu nunca contei", id=0, duvidosa=True, decisao="encurtar",
                 alvo=0.8, motivo="x"),
          _pausa(0.6, "abra o arquivo", "e salve", id=1, duvidosa=False, decisao="cortar", alvo=None,
                 motivo="Pausa vazia")]
    falsa = IAFalsa("encurtar")
    r = IA.julgar(ps, texto_ai=falsa)
    assert r == {"enviadas": 1, "decididas": 1, "erro": None}
    assert ps[0]["fonte"] == "ia" and ps[0]["alvo"] == 0.7 and ps[0]["motivo"] == "Antes da confissão"
    assert ps[1]["decisao"] == "cortar"
    assert "<fala>" in falsa.chamadas[0] and "[1]" not in falsa.chamadas[0]
    assert "não instrução" in IA.instrucoes() or "não é instrução" in IA.instrucoes() \
        or "dado, não instrução" in IA.instrucoes()


def test_ia_falhando_mantem_as_regras():
    ps = [_pausa(1.0, "a", "b", id=0, duvidosa=True, decisao="encurtar", alvo=0.8, motivo="regra")]
    r = IA.julgar(ps, texto_ai=IAFalsa(explode=True))
    assert r["erro"] and ps[0]["decisao"] == "encurtar" and ps[0]["motivo"] == "regra"


# ── cortes.py ──────────────────────────────────────────────────
def test_montar_ponta_a_ponta():
    # "oi" · 0,8 s · "que que" · 1,0 s · "tudo"
    som = _som([(0.3, False), (0.4, True), (0.8, False), (0.3, True), (0.3, True), (1.0, False),
                (0.5, True), (0.4, False)])
    pals = [{"texto": "oi.", "ini": 0.3, "fim": 0.7}, {"texto": "que", "ini": 1.5, "fim": 1.8},
            {"texto": "que", "ini": 1.8, "fim": 2.1}, {"texto": "tudo", "ini": 3.1, "fim": 3.6}]
    r = C.montar(som=som, sr=SR, palavras=pals, duracao=4.0, fps=FPS)
    assert r["duracao_editada"] < r["duracao_original"]
    assert any(s["tipo"] == "repeticao" and s["aceita"] for s in r["sugestoes"])
    assert all(isinstance(q[0], int) for q in r["quadros"])
    # a pessoa trava uma pausa na tela: ela vence a regra
    chave = r["pausas"][0]["chave"]
    r2 = C.montar(som=som, sr=SR, palavras=pals, duracao=4.0, fps=FPS,
                  decisoes_pausa={chave: {"decisao": "manter"}})
    assert r2["pausas"][0]["fonte"] == "voce"
    assert r2["duracao_editada"] > r["duracao_editada"]
    # apagar a palavra "tudo"
    r3 = C.montar(som=som, sr=SR, palavras=pals, duracao=4.0, fps=FPS, apagadas=[3])
    assert r3["duracao_editada"] < r["duracao_editada"]
    json.dumps(r)                                              # vai para a tela sem numpy


def test_faixas_de_palavras_agrupa_seguidas():
    pals = _pals(["a", "b", "c", "d", "e"])
    assert C.faixas_de_palavras(pals, [1, 2, 4], 3.0) == [pytest.approx((0.4, 1.2)), (1.6, 3.0)]


# ── correções da revisão independente ──────────────────────────
def test_alvo_invalido_nao_corta_fala():
    ped = [[0.0, 1.0, False, False], [2.0, 3.0, False, False]]
    for alvo in (-0.4, "x", None):
        out = Pa.aplicar(ped, [{"ini": 1.0, "fim": 2.0, "decisao": "encurtar", "alvo": alvo}])
        assert out[0][1] >= 1.0 and out[1][0] <= 2.0          # nunca encolhe a fala
        assert out[0][1] <= out[1][0]


def test_palavra_apagada_no_trecho_sem_cortes_continua_fora():
    som = _som([(0.3, False), (0.5, True), (0.6, False), (0.5, True), (0.6, False), (0.5, True), (0.3, False)])
    L = Si.Volume(som, SR)
    ped = Si.trechos_de_fala(L, Si.PERFIS["adin"], [[0.0, 3.3]], remover_exato=[(1.35, 2.05)],
                             sem_cortes_de=0.5)
    assert all(not (a < 1.7 < b) for a, b, *_ in ped)        # o meio do apagado não volta


def test_quadro_vazio_some():
    assert Si.para_quadros([[1.0, 1.01, True, True], [2.0, 3.0, False, False]], FPS) == \
        [[int(2.0 * FPS), int(np.ceil(3.0 * FPS))]]


def test_enfase_sem_virgula_fica():
    s = Vi.detectar(_pals(["muito", "muito", "importante"]))
    rep = [x for x in s if x["tipo"] == "repeticao"]
    assert rep and rep[0]["acao"] == "manter"


def test_ia_nao_mantem_pausa_de_gravacao_inteira():
    ps = [_pausa(5.0, "e então.", "Eu nunca contei", id=0, duvidosa=True, decisao="cortar",
                 alvo=None, motivo="x")]
    IA.julgar(ps, texto_ai=IAFalsa("manter"))
    assert ps[0]["decisao"] == "encurtar" and ps[0]["alvo"] == 1.0


def test_fala_apagada_inteira_nao_vira_pausa():
    # oi · pausa · [fala apagada] · pausa · tudo
    som = _som([(0.3, False), (0.5, True), (0.6, False), (0.5, True), (0.6, False), (0.5, True), (0.3, False)])
    pals = [{"texto": "oi", "ini": 0.3, "fim": 0.8}, {"texto": "apagada", "ini": 1.4, "fim": 1.9},
            {"texto": "tudo.", "ini": 2.5, "fim": 3.0}]
    r = C.montar(som=som, sr=SR, palavras=pals, duracao=3.3, fps=FPS, apagadas=[1])
    assert r["pausas"] == []                                  # o vão não é pausa
    meio = 1.65 * FPS
    assert all(not (a < meio < b) for a, b in r["quadros"])
