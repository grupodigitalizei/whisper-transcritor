"""Editor nativo · Parte A: palavras com o tempo certo.

Roda sem rede e sem modelo: o alinhador é testado com emissões sintéticas e com
um modelo simulado; o áudio é gerado aqui (tom = "voz", zeros = silêncio).
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types

import numpy as np
import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from edicao import alinhar as A  # noqa: E402
from edicao import palavras as P  # noqa: E402
from edicao import perfil as Pf  # noqa: E402
from edicao import preparar as Pr  # noqa: E402

SR = 16000


def _som(trechos):
    """[(duração, tem_voz), ...] -> áudio. Voz = tom de 220 Hz a -12 dBFS."""
    partes = []
    for dur, voz in trechos:
        n = int(dur * SR)
        if voz:
            t = np.arange(n) / SR
            partes.append((0.25 * np.sin(2 * np.pi * 220 * t)).astype(np.float32))
        else:
            partes.append(np.zeros(n, dtype=np.float32))
    return np.concatenate(partes)


# ── palavras.py ────────────────────────────────────────────────
def test_de_whisper_normaliza_o_formato_do_motor():
    segs = [{"start": 0.0, "end": 1.0, "text": " Olá, tudo",
             "words": [{"word": " Olá,", "start": np.float64(0.0), "end": np.float64(0.26),
                        "probability": 0.99316},
                       {"word": " tudo", "start": 0.5, "end": 0.4, "probability": 0.5}]},
            {"start": 1.0, "end": 2.0, "text": " bem", "words": [{"word": "  ", "start": 1, "end": 2}]}]
    pals = P.de_whisper(segs)
    assert [w["texto"] for w in pals] == ["Olá,", "tudo"]          # sem espaço na frente, sem vazias
    assert pals[0] == {"i": 0, "texto": "Olá,", "ini": 0.0, "fim": 0.26, "prob": 0.9932,
                       "seg": 0, "fonte": "whisper"}
    assert pals[1]["fim"] == pals[1]["ini"] == 0.5                 # fim antes do início é corrigido
    json.dumps(P.para_json(pals))                                   # nada de numpy no JSON


def test_de_segmentos_reparte_o_tempo_pelo_tamanho_da_palavra():
    pals = P.de_segmentos([{"start": 1.0, "end": 2.0, "text": "a ansiedade"}])
    assert [w["texto"] for w in pals] == ["a", "ansiedade"]
    assert pals[0]["ini"] == 1.0 and pals[1]["fim"] == 2.0
    assert pals[1]["fim"] - pals[1]["ini"] > pals[0]["fim"] - pals[0]["ini"]
    assert all(w["fonte"] == "estimada" and w["prob"] is None for w in pals)


def test_chave_alinhamento_so_letras_do_portugues():
    assert P.chave_alinhamento("Olá,") == "olá"
    assert P.chave_alinhamento("D’Ávila!") == "d'ávila"
    assert P.chave_alinhamento("2026") == ""
    assert P.chave_alinhamento("—né?") == "né"


def test_sem_sobreposicao_quem_cede_e_a_palavra_sem_alinhamento():
    pals = [{"texto": "tem", "ini": 1.0, "fim": 1.3, "fonte": "ctc"},
            {"texto": "30", "ini": 1.29, "fim": 1.5, "fonte": "volume"},
            {"texto": "80%", "ini": 2.0, "fim": 2.21, "fonte": "estimada"},
            {"texto": "das", "ini": 2.2, "fim": 2.4, "fonte": "ctc"}]
    P.sem_sobreposicao(pals)
    assert pals[1]["ini"] == 1.3              # o número cede para a palavra alinhada antes
    assert pals[2]["fim"] == 2.2              # e para a palavra alinhada depois
    for a, b in zip(pals, pals[1:]):
        assert a["fim"] <= b["ini"]


# ── alinhar.viterbi ────────────────────────────────────────────
def _emissoes(seq, V=4, forte=0.0, fraco=-8.0):
    """Uma linha por quadro, com o token `seq[t]` muito provável."""
    lp = np.full((len(seq), V), fraco)
    for t, k in enumerate(seq):
        lp[t, k] = forte
    return lp


def test_viterbi_acha_os_quadros_de_cada_letra():
    # quadros: _ _ a a _ b b b _ _   (0 = branco, 1 = a, 2 = b)
    lp = _emissoes([0, 0, 1, 1, 0, 2, 2, 2, 0, 0])
    assert A.viterbi(lp, [1, 2]) == [(2, 3), (5, 7)]


def test_viterbi_letra_repetida_precisa_de_branco_no_meio():
    lp = _emissoes([1, 0, 1, 0])
    assert A.viterbi(lp, [1, 1]) == [(0, 0), (2, 2)]


def test_viterbi_texto_que_nao_cabe_no_audio():
    assert A.viterbi(_emissoes([1]), [1, 2, 3]) is None
    assert A.viterbi(_emissoes([0, 0]), []) == []


# ── perfil.py ──────────────────────────────────────────────────
def test_perfil_separa_voz_de_silencio():
    som = _som([(0.5, False), (0.5, True), (0.5, False)])
    vol = Pf.calcular(som, SR)
    assert vol.size == pytest.approx(150, abs=1)
    assert Pf.em(vol, 0.2) == Pf.PISO_DB
    assert Pf.em(vol, 0.75) > -20
    assert Pf.limiar_auto(vol) == -46.0                     # silêncio digital: fica o padrão ADIN
    assert Pf.vale(vol, 0.55, raio=0.1) < 0.5               # o vale fica antes do tom


def test_limiar_sobe_com_ruido_de_fundo():
    rng = np.random.default_rng(0)
    som = _som([(1.0, True), (1.0, False)]) + rng.normal(0, 0.01, 2 * SR).astype(np.float32)
    assert Pf.limiar_auto(Pf.calcular(som, SR)) > -46.0


def test_ajustar_bordas_cola_na_voz_sem_passar_da_vizinha():
    som = _som([(0.5, False), (0.6, True), (0.4, False), (0.5, True), (0.5, False)])
    vol = Pf.calcular(som, SR)
    pals = [{"texto": "um", "ini": 0.6, "fim": 0.95, "fonte": "ctc"},     # fim cedo (como o CTC)
            {"texto": "dois", "ini": 1.45, "fim": 1.9, "fonte": "whisper"}]  # começo cedo demais
    Pf.ajustar_bordas(pals, vol, -46.0)
    assert pals[0]["ini"] == pytest.approx(0.5, abs=0.02)
    assert pals[0]["fim"] == pytest.approx(1.1, abs=0.02)
    assert pals[1]["ini"] == pytest.approx(1.5, abs=0.02)
    assert pals[0]["fonte"] == "ctc" and pals[1]["fonte"] == "volume"
    assert pals[0]["fim"] <= pals[1]["ini"]


def test_sons_entre_palavras_acha_voz_sem_palavra():
    # palavra (0,5–1,0) · "hã" sem palavra (1,3–1,7) · palavra (2,0–2,5) · respiro curto
    som = _som([(0.5, False), (0.5, True), (0.3, False), (0.4, True), (0.3, False),
                (0.5, True), (0.2, False), (0.1, True), (0.4, False)])
    vol = Pf.calcular(som, SR)
    pals = [{"texto": "então", "ini": 0.5, "fim": 1.0}, {"texto": "eu", "ini": 2.0, "fim": 2.5}]
    sons = Pf.sons_entre_palavras(pals, vol, -46.0)
    assert len(sons) == 1                                   # o respiro de 0,1 s não conta
    assert sons[0]["ini"] == pytest.approx(1.3, abs=0.02)
    assert sons[0]["fim"] == pytest.approx(1.7, abs=0.02)
    assert (sons[0]["antes"], sons[0]["depois"]) == (0, 1)
    assert sons[0]["pico_db"] > -20


# ── alinhar.alinhar com modelo simulado ────────────────────────
def test_alinhar_usa_as_emissoes_e_respeita_a_janela(monkeypatch):
    vocab = {"<pad>": 0, "|": 4, "o": 1, "i": 2}
    monkeypatch.setattr(A, "_carregar", lambda: A._estado.update(vocab=vocab))
    monkeypatch.setattr(A, "_agendar_descarga", lambda: None)

    def emis(trecho):
        # 1 s de áudio (janela 0,0–1,0 s) = 50 quadros; "oi" soa nos quadros 20–29.
        seq = [0] * 20 + [1] * 5 + [2] * 5 + [0] * 20
        return _emissoes(seq, V=5)
    monkeypatch.setattr(A, "_emissoes", emis)
    som = np.zeros(SR, dtype=np.float32)
    pals = [{"texto": "Oi!", "ini": 0.3, "fim": 0.4, "seg": 0, "fonte": "whisper"},
            {"texto": "2026", "ini": 0.35, "fim": 0.5, "seg": 0, "fonte": "whisper"}]
    A.alinhar(som, pals, SR)
    assert pals[0]["fonte"] == "ctc"
    # quadros 20–29 = 0,40–0,60 s; o começo recua o viés medido do CTC (0,04 s)
    assert (pals[0]["ini"], pals[0]["fim"]) == (0.36, 0.6)
    assert pals[1]["fonte"] == "whisper"                 # número não tem letra: fica como estava
    assert pals[1]["ini"] >= pals[0]["fim"]              # mas encaixado depois da vizinha


def test_acabamento_ordena_corrige_vies_e_marca_duvidosas():
    pals = [{"texto": "muito", "ini": 1.0, "fim": 1.3, "fonte": "ctc", "conf": 0.99},
            # bloco vizinho cruzou a anterior:
            {"texto": "gente", "ini": 0.9, "fim": 0.95, "fonte": "ctc", "conf": 0.9},
            # o modelo quase não reconheceu (texto que não bate com o áudio):
            {"texto": "processo", "ini": 2.0, "fim": 2.4, "fonte": "ctc", "conf": 0.01},
            {"texto": "o", "ini": 2.5, "fim": 2.55, "fonte": "ctc", "conf": 0.0},  # curta: normal
            {"texto": "fim", "ini": 3.0, "fim": 3.2, "fonte": "ctc", "conf": 0.98,
             "_espremida": True}]
    A._acabamento(pals, dur=10.0)
    for a, b in zip(pals, pals[1:]):
        assert a["fim"] <= b["ini"] and a["ini"] <= a["fim"]
    assert pals[0]["ini"] == pytest.approx(0.96)
    assert pals[0]["fim"] == pytest.approx(1.3)                 # vizinha colada: não estica
    assert [bool(w.get("duvidosa")) for w in pals] == [False, True, True, False, True]
    assert "_espremida" not in pals[4]
    assert pals[2]["fim"] == pytest.approx(2.46)                # cauda esticada até a vizinha


def test_alinhador_indisponivel_sem_o_modelo_no_disco(monkeypatch):
    monkeypatch.setattr(A, "MODELO", "nao-existe/modelo-de-teste")
    assert A.disponivel() is False


# ── preparar.py ────────────────────────────────────────────────
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="precisa do ffmpeg")
def test_preparar_sem_alinhador_grava_palavras_e_volume(tmp_path):
    som = _som([(0.5, False), (0.6, True), (0.4, False), (0.5, True), (0.5, False)])
    wav = tmp_path / "x.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "1",
                    "-i", "-", str(wav)], input=som.tobytes(), check=True)
    resultado = {"segments": [{"start": 0.4, "end": 2.2, "text": " Olá mundo"}]}
    etapas = []
    resumo = Pr.preparar(str(wav), resultado, str(tmp_path / "res"), "x",
                         progresso=lambda f, e: etapas.append(e), usar_alinhador=False)
    assert resumo["metodo"] == "volume" and resumo["total"] == 2
    dados = Pr.ler(str(tmp_path / "res"), "x")
    assert [w["texto"] for w in dados["palavras"]] == ["Olá", "mundo"]
    assert dados["palavras"][0]["ini"] == pytest.approx(0.5, abs=0.03)
    assert dados["duracao"] == pytest.approx(2.5, abs=0.01)
    assert os.path.isfile(tmp_path / "res" / "x_volume.npy")
    assert etapas[-1] == "Pronto"
    assert dados["sons"] == [] and resumo["sons"] == 0


# ── integração com o app ───────────────────────────────────────
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_edicao", os.path.join(RAIZ, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)


def _req(role):
    return types.SimpleNamespace(state=types.SimpleNamespace(role=role))


def test_mlx_repassa_tempo_por_palavra_so_quando_pedido(monkeypatch):
    chamadas = []
    mod = types.ModuleType("mlx_whisper")
    mod.transcribe = lambda path, **kw: chamadas.append(kw) or {"text": "", "segments": []}
    monkeypatch.setitem(sys.modules, "mlx_whisper", mod)
    m = wa._ModeloMLX("repo")
    m.transcribe("a.wav", language="pt")
    m.transcribe("a.wav", language="pt", word_timestamps=True, initial_prompt="Hã, né.")
    assert "word_timestamps" not in chamadas[0] and "initial_prompt" not in chamadas[0]
    assert chamadas[1]["word_timestamps"] is True and chamadas[1]["initial_prompt"] == "Hã, né."


def test_transcribe_one_com_palavras_nao_incha_o_json(monkeypatch):
    monkeypatch.setattr(wa, "_barra_demuxer_perigoso", lambda p: None)
    pedido = {}

    class Falso:
        def transcribe(self, path, **kw):
            pedido.update(kw)
            return {"text": " Olá mundo", "language": "pt", "segments": [
                {"start": 0.0, "end": 1.0, "text": " Olá mundo",
                 "words": [{"word": " Olá", "start": 0.0, "end": 0.4, "probability": 0.9},
                           {"word": " mundo", "start": 0.5, "end": 1.0, "probability": 0.8}]}]}
    r = wa._transcribe_one("x.wav", Falso(), "pt", "transcribe", palavras=True)
    assert pedido["word_timestamps"] is True
    assert [w["texto"] for w in r["palavras"]] == ["Olá", "mundo"]
    assert "words" not in r["json_data"]["segments"][0]
    assert r["words"] == 2                                   # a contagem de palavras continua igual
    r2 = wa._transcribe_one("x.wav", Falso(), "pt", "transcribe")
    assert "palavras" not in r2


@pytest.fixture
def acervo(tmp_path, monkeypatch):
    up, res = tmp_path / "uploads", tmp_path / "results"
    up.mkdir()
    (res / "v").mkdir(parents=True)
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(wa, "RESULTS_DIR", str(res))
    monkeypatch.setattr(wa, "_barra_demuxer_perigoso", lambda p: None)
    monkeypatch.setattr(wa, "_edicao_jobs", {})
    vis = {"v.mp4": wa.VIS_PUBLIC}
    monkeypatch.setattr(wa, "_visibility_for_file", lambda f, *a, **k: vis.get(f, wa.VIS_PRIVATE))
    return up, res


def _chama(coro):
    import asyncio
    return asyncio.run(coro)


def test_preparar_exige_midia_e_transcricao(acervo):
    up, res = acervo
    with pytest.raises(wa.HTTPException) as e:
        _chama(wa.api_edicao_preparar("v.mp4", _req(wa.auth.ROLE_ADMIN)))
    assert e.value.status_code == 409 and "apagado" in e.value.detail
    (up / "v.mp4").write_bytes(b"x")
    with pytest.raises(wa.HTTPException) as e:
        _chama(wa.api_edicao_preparar("v.mp4", _req(wa.auth.ROLE_ADMIN)))
    assert e.value.status_code == 409 and "transcrição" in e.value.detail


def test_preparar_roda_e_o_estado_fica_pronto(acervo, monkeypatch):
    up, res = acervo
    (up / "v.mp4").write_bytes(b"x")
    (res / "v" / "v.json").write_text(json.dumps({"segments": [
        {"start": 0, "end": 1, "text": "oi"}]}), encoding="utf-8")

    def falso(midia, resultado, pasta, base, progresso=None, usar_alinhador=None,
              palavras_iniciais=None):
        progresso(0.5, "Alinhando as palavras")
        Pr._grava_json(os.path.join(pasta, f"{base}_palavras.json"),
                       {"versao": 1, "duracao": 1.0, "metodo": "ctc", "criado": "agora",
                        "fontes": {"ctc": 1}, "limiar_db": -46.0,
                        "palavras": [{"i": 0, "texto": "oi", "ini": 0.1, "fim": 0.4}]})
        return {"metodo": "ctc"}
    monkeypatch.setattr(Pr, "preparar", falso)

    class ThreadNaHora:
        def __init__(self, target, args, **_):
            self.t, self.a = target, args
        def start(self):
            self.t(*self.a)
    monkeypatch.setattr(wa.threading, "Thread", ThreadNaHora)
    r = _chama(wa.api_edicao_preparar("v.mp4", _req(wa.auth.ROLE_PUBLIC)))
    assert r["ok"] and r["estado"] == "pronto"
    st = _chama(wa.api_edicao_status("v.mp4", _req(wa.auth.ROLE_PUBLIC), incluir_palavras=1))
    assert st["estado"] == "pronto" and st["palavras"][0]["texto"] == "oi"
    assert "palavras" not in _chama(wa.api_edicao_status("v.mp4", _req(wa.auth.ROLE_PUBLIC)))


def test_usuario_publico_nao_ve_arquivo_privado(acervo):
    for fn in (wa.api_edicao_status("priv.mp4", _req(wa.auth.ROLE_PUBLIC)),
               wa.api_edicao_preparar("priv.mp4", _req(wa.auth.ROLE_PUBLIC))):
        with pytest.raises(wa.HTTPException) as e:
            _chama(fn)
        assert e.value.status_code == 404


def test_nome_com_caminho_e_recusado(acervo):
    with pytest.raises(wa.HTTPException) as e:
        _chama(wa.api_edicao_preparar("..%2Fx", _req(wa.auth.ROLE_ADMIN)))
    assert e.value.status_code in (400, 404)


def test_preparando_trava_apagar_e_comprimir(acervo, monkeypatch):
    monkeypatch.setattr(wa, "_edicao_jobs", {"v.mp4": {"estado": "preparando"}})
    assert wa._active_task_for("v.mp4") == "edicao:v.mp4"
    monkeypatch.setattr(wa, "_edicao_jobs", {"v.mp4": {"estado": "erro"}})
    assert wa._active_task_for("v.mp4") is None


def test_rotas_de_edicao_exigem_login():
    from _asgi import chamar
    st, _, _ = chamar(wa.app, "GET", "/api/edicao/v.mp4")
    assert st == 401
    assert not wa._is_open_path("/api/edicao/v.mp4/preparar")
