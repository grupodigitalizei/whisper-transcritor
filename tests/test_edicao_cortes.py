"""Editor nativo · Parte E: cortes virais (IA simulada)."""
import asyncio
import json
import os
import re
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from edicao import decupagem as D  # noqa: E402


def _pals(frases_txt, passo=0.5):
    """Frases -> palavras com tempo (cada palavra dura `passo`)."""
    out, t = [], 0.0
    for fr in frases_txt:
        for tok in fr.split():
            out.append({"texto": tok, "ini": round(t, 3), "fim": round(t + passo * 0.9, 3)})
            t += passo
    return out


def test_frases_quebra_em_pontuacao_e_pausa():
    pals = _pals(["Você já parou para pensar?", "Ninguém fala disso."])
    pals.append({"texto": "Depois", "ini": 30.0, "fim": 30.4})   # pausa longa: frase nova
    fr = D.frases(pals)
    assert [f["texto"] for f in fr] == ["Você já parou para pensar?", "Ninguém fala disso.", "Depois"]
    assert fr[0]["n"] == 1 and fr[0]["i0"] == 0 and fr[1]["ini"] == pals[5]["ini"]


def test_texto_para_ia_marca_dado():
    fr = D.frases(_pals(["Oi gente.", "Tudo bem?"]))
    t = D.texto_para_ia(fr, quantidade=3, contexto="Aula para terapeutas")
    assert "<transcricao>" in t and "[1] 00:00.0" in t and "Aula para terapeutas" in t
    assert "dado" in D.instrucoes().lower() and "não reescreve" in D.instrucoes()


def _corte(faixas, titulo="A dor de não ser ouvida", tier="A", obrig=8, extra=5):
    return {"titulo": titulo, "faixas": [{"de": a, "ate": b} for a, b in faixas],
            "gancho": "x", "efeito_gancho": "posicionamento", "fechamento": "y",
            "tipo_fechamento": "sentenca", "dor": "z", "sinais": ["S5"], "mecanismos": [],
            "nota_obrigatoria": obrig, "nota_extra": extra, "tier": tier, "legenda": "l",
            "hashtags": ["a"], "motivo": "m"}


def _fr60():
    # 60 frases de 6 palavras = 3 s cada
    return D.frases(_pals([f"Frase numero {i} com seis palavras." for i in range(60)]))


def test_validar_converte_faixas_e_descarta_o_que_nao_serve():
    fr = _fr60()
    dec = D.Decupagem(cortes=[
        _corte([(1, 12)], "Bloco contínuo", "B", 8, 3),          # 36 s: ok
        _corte([(20, 25), (40, 45)], "Com emenda", "A"),         # 36 s, 1 emenda
        _corte([(5, 14)], "Repete trecho"),                       # sobrepõe o 1º
        _corte([(50, 51)], "Curto demais"),                       # 6 s
        _corte([(70, 80)], "Frase inexistente"),
    ], observacao="")
    cortes, avisos = D.validar(dec, fr)
    assert [c["titulo"] for c in cortes] == ["Com emenda", "Bloco contínuo"]   # tier A primeiro
    assert cortes[0]["id"] == 1 and cortes[0]["costuras"] == 1 and len(cortes[0]["trechos"]) == 2
    assert cortes[1]["trechos"] == [[fr[0]["ini"], fr[11]["fim"]]]
    assert len(avisos) == 3


class IAFalsa:
    def __init__(self, cortes):
        self.cortes, self.chamadas = cortes, []

    def parse(self, system, blocos, modelo, effort="low", max_tokens=8000):
        self.chamadas.append((system, blocos[0]["text"], effort))
        return modelo(cortes=self.cortes, observacao="ok"), {}


def test_sugerir_ponta_a_ponta():
    pals = _pals([f"Frase numero {i} com seis palavras." for i in range(40)])
    falsa = IAFalsa([_corte([(2, 13)])])
    r = D.sugerir(pals, quantidade=99, texto_ai=falsa)
    assert len(r["cortes"]) == 1 and r["observacao"] == "ok" and r["frases"] == 40
    assert "Quantos cortes no máximo: 12" in falsa.chamadas[0][1]      # limitado
    assert falsa.chamadas[0][2] == "high"


def test_sugerir_sem_fala_ou_longo_demais():
    with pytest.raises(RuntimeError):
        D.sugerir([], texto_ai=IAFalsa([]))
    longo = _pals(["palavra " * 40 + "fim."] * 2000)
    with pytest.raises(RuntimeError, match="longa demais"):
        D.sugerir(longo, texto_ai=IAFalsa([]))


# ── rotas ──────────────────────────────────────────────────────
from test_edicao_rotas import Req, iso, _run, _ia  # noqa: E402,F401  (fixture e helpers)


@pytest.fixture
def com_fala(iso):
    pals = _pals([f"Frase numero {i} com seis palavras." for i in range(20)], passo=0.025)
    caminho = os.path.join(iso.RESULTS_DIR, "v", "v_palavras.json")
    dados = json.load(open(caminho))
    dados["palavras"] = [{**w, "i": i, "fonte": "ctc"} for i, w in enumerate(pals)]
    json.dump(dados, open(caminho, "w"))
    return iso


def _instalar_ia(monkeypatch, cortes):
    falsa = IAFalsa(cortes)
    real = D.sugerir
    monkeypatch.setattr(D, "sugerir", lambda *a, **k: real(*a, **{**k, "texto_ai": falsa}))
    monkeypatch.setattr(D, "DUR_MIN", 0.5)
    return falsa


def test_sugerir_rota_salva_e_so_admin(com_fala, monkeypatch):
    iso = com_fala
    _instalar_ia(monkeypatch, [_corte([(1, 10)]), _corte([(12, 18)], "Outro", "B")])
    with pytest.raises(iso.HTTPException) as e:
        _run(iso.api_edicao_cortes_sugerir("v.mp4", Req(role=iso.auth.ROLE_PUBLIC)))
    assert e.value.status_code in (403, 404)
    r = _run(iso.api_edicao_cortes_sugerir("v.mp4", Req(corpo={"quantidade": 3, "contexto": "aula"})))
    assert [c["id"] for c in r["cortes"]] == [1, 2] and r["contexto"] == "aula"
    assert _run(iso.api_edicao_cortes("v.mp4", Req()))["cortes"][0]["titulo"] == "A dor de não ser ouvida"


def test_plano_de_um_corte_usa_so_os_trechos_dele(com_fala, monkeypatch):
    iso = com_fala
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: None)
    _instalar_ia(monkeypatch, [_corte([(1, 4)])])
    _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    inteiro = _run(iso.api_edicao_plano_calcular("v.mp4", Req()))["plano"]
    corte = _run(iso.api_edicao_plano_calcular("v.mp4", Req(), corte=1))["plano"]
    assert corte["corte"] == 1 and corte["duracao_editada"] <= inteiro["duracao_editada"]
    trecho = iso._edicao_cortes("v.mp4")["cortes"][0]["trechos"][0]
    fps = corte["fps"][0] / corte["fps"][1]
    assert all(trecho[0] - 0.2 <= a / fps and b / fps <= trecho[1] + 0.4 for a, b in corte["quadros"])
    # estado separado: apagar no corte não mexe no vídeo inteiro
    _run(iso.api_edicao_plano_calcular("v.mp4", Req(corpo={"apagadas": [1]}), corte=1))
    assert _run(iso.api_edicao_plano("v.mp4", Req()))["estado"]["apagadas"] == []
    with pytest.raises(iso.HTTPException) as e:
        _run(iso.api_edicao_plano("v.mp4", Req(), corte=9))
    assert e.value.status_code == 404


def test_descartar_e_nova_sugestao_limpa_edicoes_antigas(com_fala, monkeypatch):
    iso = com_fala
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: None)
    _instalar_ia(monkeypatch, [_corte([(1, 4)]), _corte([(6, 9)], "Dois")])
    _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    _run(iso.api_edicao_plano_calcular("v.mp4", Req(), corte=2))
    assert os.path.exists(iso._edicao_caminho("v.mp4", "plano", 2))
    r = _run(iso.api_edicao_corte_descartar("v.mp4", 2, Req()))
    assert [c["id"] for c in r["cortes"]] == [1]
    assert not os.path.exists(iso._edicao_caminho("v.mp4", "plano", 2))
    _run(iso.api_edicao_plano_calcular("v.mp4", Req(), corte=1))
    _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    assert not os.path.exists(iso._edicao_caminho("v.mp4", "plano", 1))   # ids novos, edição nova


def test_exportar_cortes_em_lote(com_fala, monkeypatch):
    iso = com_fala
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: None)
    _instalar_ia(monkeypatch, [_corte([(1, 6)], "Primeiro"), _corte([(8, 14)], "Segundo", "B")])
    _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    with pytest.raises(iso.HTTPException):
        _run(iso.api_edicao_cortes_exportar("v.mp4", Req(corpo={"ids": [], "formatos": ["srt"]})))
    _run(iso.api_edicao_cortes_exportar("v.mp4", Req(corpo={"ids": [1, 2], "formatos": ["srt", "edl"]})))
    st = _run(iso.api_edicao_exportar_status("v.mp4", Req()))
    assert st["estado"] == "pronto", st
    nomes = st["disponiveis"]
    assert any(re.search(r"corte 1 - Primeiro - editado\.srt$", n) for n in nomes)
    assert any(re.search(r"corte 2 - Segundo - editado\.edl$", n) for n in nomes)
    assert len(st["arquivos"]) == 4


def test_preparar_de_novo_zera_a_edicao_dos_cortes(com_fala, monkeypatch):
    iso = com_fala
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: None)
    _instalar_ia(monkeypatch, [_corte([(1, 4)])])
    _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    _run(iso.api_edicao_plano_calcular("v.mp4", Req(corpo={"apagadas": [2]}), corte=1))
    assert os.path.exists(iso._edicao_caminho("v.mp4", "edicao", 1))
    from edicao import preparar as _prep
    monkeypatch.setattr(_prep, "preparar", lambda *a, **k: {"ok": 1})
    iso._edicao_rodar("v.mp4", "x", {}, "v")
    assert not os.path.exists(iso._edicao_caminho("v.mp4", "edicao", 1))
    assert iso._edicao_cortes("v.mp4")["cortes"]            # os cortes continuam


def test_faixas_que_se_cruzam_dentro_do_corte_sao_recusadas():
    fr = _fr60()
    cortes, avisos = D.validar(D.Decupagem(cortes=[_corte([(5, 12), (3, 8)])]), fr)
    assert cortes == [] and "mesmo trecho" in avisos[0]
    cortes, _ = D.validar(D.Decupagem(cortes=[_corte([(12, 5)])]), fr)   # de > ate: invertido
    assert cortes[0]["faixas"] == [{"de": 5, "ate": 12}]


def test_ids_nunca_se_repetem_entre_sugestoes(com_fala, monkeypatch):
    iso = com_fala
    _instalar_ia(monkeypatch, [_corte([(1, 4)]), _corte([(6, 9)], "Dois")])
    r1 = _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    r2 = _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    assert [c["id"] for c in r1["cortes"]] == [1, 2]
    assert [c["id"] for c in r2["cortes"]] == [3, 4]          # aba velha no "corte 2" dá 404
    with pytest.raises(iso.HTTPException) as e:
        _run(iso.api_edicao_plano_calcular("v.mp4", Req(), corte=2))
    assert e.value.status_code == 404


def test_descartar_so_admin_e_lote_sem_repetir(com_fala, monkeypatch):
    iso = com_fala
    monkeypatch.setattr(_ia, "julgar", lambda ps, **k: None)
    _instalar_ia(monkeypatch, [_corte([(1, 6)], "Primeiro")])
    _run(iso.api_edicao_cortes_sugerir("v.mp4", Req()))
    with pytest.raises(iso.HTTPException) as e:
        _run(iso.api_edicao_corte_descartar("v.mp4", 1, Req(role=iso.auth.ROLE_PUBLIC)))
    assert e.value.status_code == 403
    _run(iso.api_edicao_cortes_exportar("v.mp4", Req(corpo={"ids": [1, 1, 1], "formatos": ["srt"]})))
    st = _run(iso.api_edicao_exportar_status("v.mp4", Req()))
    assert st["estado"] == "pronto" and len(st["arquivos"]) == 1
