"""Exportação da edição por texto: mapa de tempo, plano do ffmpeg, render,
legenda, EDL, FCPXML e conferência da saída (edicao/exportar.py e conferir.py).

Mídia de teste sintética (lavfi), gerada uma vez por módulo: nada de rede.
"""
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest

from edicao import conferir, exportar

FPS = Fraction(30000, 1001)
FFMPEG = shutil.which("ffmpeg")
precisa_ffmpeg = pytest.mark.skipif(not (FFMPEG and shutil.which("ffprobe")),
                                    reason="ffmpeg/ffprobe ausente")


def _gerar(cmd):
    subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", *cmd], check=True,
                   timeout=60)


@pytest.fixture(scope="module")
def midias(tmp_path_factory):
    if not (FFMPEG and shutil.which("ffprobe")):
        pytest.skip("ffmpeg/ffprobe ausente")
    d = tmp_path_factory.mktemp("midias")
    video = str(d / "fonte.mp4")
    # 3 s de vídeo 29,97 + tom de 440 Hz com silêncio entre 1,0 e 1,5 s.
    _gerar(["-f", "lavfi", "-i", "testsrc2=s=320x240:r=30000/1001:d=3",
            "-f", "lavfi", "-i", "sine=f=440:sample_rate=48000:d=3",
            "-af", "volume=enable='between(t,1,1.5)':volume=0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", video])
    audio = str(d / "fonte.m4a")
    _gerar(["-f", "lavfi", "-i", "sine=f=330:sample_rate=48000:d=2", "-c:a", "aac", audio])
    mudo_inicio = str(d / "mudo_inicio.m4a")
    _gerar(["-f", "lavfi", "-i", "sine=f=440:sample_rate=48000:d=2",
            "-af", "volume=enable='lt(t,0.6)':volume=0", "-c:a", "aac", mudo_inicio])
    return {"video": video, "audio": audio, "mudo_inicio": mudo_inicio, "pasta": d}


# ── puro ────────────────────────────────────────────────────────────────────
def test_juntar_contiguos():
    assert exportar.juntar_contiguos([(0, 10), (10, 20), (30, 40), (40, 40), (50, 45)]) \
        == [(0, 20), (30, 40)]
    # ordem de reprodução é respeitada (gancho na frente)
    assert exportar.juntar_contiguos([(90, 100), (0, 10), (10, 15)]) == [(90, 100), (0, 15)]


def test_mapa_e_duracao():
    q = [(0, 30), (60, 90)]   # 0–1,001 s e 2,002–3,003 s
    assert exportar.duracao_editada(q, FPS) == pytest.approx(60 * 1001 / 30000)
    m = exportar.mapa(q, FPS)
    assert m(0.5) == pytest.approx(0.5)
    assert m(1.5) is None                                  # cortado
    assert m(2.5) == pytest.approx(30 * 1001 / 30000 + 2.5 - 60 * 1001 / 30000)
    assert m(1.001 + 0.015) == pytest.approx(1.001, abs=1e-3)   # tolerância na borda
    assert m(3.2) is None
    # fora de ordem: o trecho que toca primeiro começa no zero
    m2 = exportar.mapa([(60, 90), (0, 30)], FPS)
    assert m2(2.002) == pytest.approx(0, abs=1e-3)
    assert m2(0.0) == pytest.approx(1.001, abs=1e-3)


def test_plano_ffmpeg_fades_e_contiguos():
    txt = exportar.plano_ffmpeg([(0, 30), (30, 60), (90, 91)], FPS)
    # (0,30)+(30,60) viram uma faixa só: 2 trechos, sem fade na emenda falsa
    assert "concat=n=2:v=1:a=1[v][a]" in txt
    assert txt.count("[0:a]atrim") == 2
    assert "atrim=start=0.000000:end=2.002000" in txt
    assert "afade=t=in:st=0:d=0.012000" in txt
    assert "afade=t=out:st=1.990000:d=0.012000" in txt
    # trecho de 1 quadro (33 ms < 4×12 ms) não ganha fade
    ultima_a = [l for l in txt.splitlines() if l.startswith("[0:a]")][-1]
    assert "afade" not in ultima_a
    # vídeo corta meio quadro antes de cada borda
    assert "trim=start=0.000000:end=1.985317" in txt
    assert "fps=" not in txt


def test_plano_ffmpeg_cfr_e_so_audio():
    txt = exportar.plano_ffmpeg([(0, 30)], FPS, cfr=True)
    assert "[0:v]fps=30000/1001,trim=" in txt
    so_audio = exportar.plano_ffmpeg([(0, 30), (60, 90)], FPS, tem_video=False)
    assert "[0:v]" not in so_audio
    assert "concat=n=2:v=0:a=1[a]" in so_audio
    com_escala = exportar.plano_ffmpeg([(0, 30)], FPS, altura_saida=720)
    assert "[vc]scale=-2:720[v]" in com_escala


PALAVRAS = [
    {"texto": "Olá,", "ini": 0.10, "fim": 0.40},
    {"texto": "tudo", "ini": 0.45, "fim": 0.70},
    {"texto": "bem?", "ini": 0.72, "fim": 0.95},
    {"texto": "hã", "ini": 1.20, "fim": 1.50},          # cortado
    {"texto": "Hoje", "ini": 2.10, "fim": 2.40},
    {"texto": "vamos", "ini": 2.45, "fim": 2.70},
    {"texto": "falar.", "ini": 2.75, "fim": 2.95},
]


def test_legenda_srt_mapeada_sem_palavra_cortada():
    q = [(0, 30), (60, 90)]
    srt = exportar.legenda(PALAVRAS, q, FPS, "srt")
    assert "hã" not in srt
    blocos = srt.strip().split("\n\n")
    assert len(blocos) == 2
    assert blocos[0].splitlines()[0] == "1"
    assert blocos[0].splitlines()[1] == "00:00:00,100 --> 00:00:01,000"  # mínimo 0,3 s × 3 palavras
    assert blocos[0].splitlines()[2] == "Olá, tudo bem?"
    # "Hoje" começa em 2,10 s no original -> 1,001 + (2,10 - 2,002) no editado
    assert blocos[1].splitlines()[1].startswith("00:00:01,099 --> ")
    assert blocos[1].splitlines()[2] == "Hoje vamos falar."


def test_legenda_vtt_quebra_e_pausa():
    q = [(0, 300)]
    ws = [{"texto": f"palavra{i}", "ini": i * 0.3, "fim": i * 0.3 + 0.25} for i in range(8)]
    ws.append({"texto": "depois", "ini": 4.0, "fim": 4.3})   # pausa > 0,7 s
    vtt = exportar.legenda(ws, q, FPS, "vtt", max_chars=20)
    assert vtt.startswith("WEBVTT\n\n")
    cues = vtt[len("WEBVTT\n\n"):].strip().split("\n\n")
    assert all("." in c.splitlines()[0] and "," not in c.splitlines()[0] for c in cues)
    for c in cues:
        assert all(len(l) <= 20 for l in c.splitlines()[1:])
        assert len(c.splitlines()) <= 3   # tempo + 2 linhas
    assert cues[-1].splitlines()[1] == "depois"
    # sem sobreposição entre legendas
    tempos = [c.splitlines()[0].split(" --> ") for c in cues]
    for (a, b), (c2, _d) in zip(tempos, tempos[1:]):
        assert b <= c2


def test_edl_estrutura_e_timecode():
    txt = exportar.edl([(0, 30), (30, 45), (1800, 1830)], FPS, "fonte.mp4", "MINHA EDICAO")
    linhas = txt.splitlines()
    assert linhas[0] == "TITLE: MINHA EDICAO"
    assert linhas[1] == "FCM: NON-DROP FRAME"
    eventos = [l for l in linhas if l[:3].isdigit()]
    assert len(eventos) == 2          # (0,30)+(30,45) fundidos
    assert eventos[0] == "001  AX       AA/V  C        00:00:00:00 00:00:01:15 00:00:00:00 00:00:01:15"
    assert eventos[1] == "002  AX       AA/V  C        00:01:00:00 00:01:01:00 00:00:01:15 00:00:02:15"
    assert linhas.count("* FROM CLIP NAME: fonte.mp4") == 2


def test_fcpxml_valido(tmp_path):
    midia = tmp_path / "pasta com espaço" / "vídeo#1.mp4"
    q = [(0, 30), (60, 75), (90, 120)]
    txt = exportar.fcpxml(q, FPS, str(midia), "Teste", 1920, 1080, 4.0)
    raiz = ET.fromstring(txt.split("\n", 2)[2])   # tira declaração e DOCTYPE
    assert raiz.tag == "fcpxml" and raiz.get("version") == "1.10"
    fmt = raiz.find("resources/format")
    assert fmt.get("frameDuration") == "1001/30000s"
    rep = raiz.find("resources/asset/media-rep")
    assert rep.get("src").startswith("file:///")
    assert " " not in rep.get("src") and "%20" in rep.get("src") and "%23" in rep.get("src")
    clipes = raiz.findall(".//spine/asset-clip")
    assert len(clipes) == 3
    assert [c.get("duration") for c in clipes] == ["30030/30000s", "15015/30000s", "30030/30000s"]
    assert [c.get("start") for c in clipes] == ["0s", "60060/30000s", "90090/30000s"]
    assert [c.get("offset") for c in clipes] == ["0s", "30030/30000s", "45045/30000s"]
    assert raiz.find(".//sequence").get("duration") == "75075/30000s"


# ── com ffmpeg ──────────────────────────────────────────────────────────────
@precisa_ffmpeg
def test_sondar(midias):
    info = conferir.sondar(midias["video"])
    assert info["tem_video"] and info["tem_audio"]
    assert (info["largura"], info["altura"]) == (320, 240)
    assert info["fps"] == FPS
    assert info["vfr"] is False
    assert info["rotacao"] == 0
    assert info["duracao"] == pytest.approx(3.0, abs=0.05)
    a = conferir.sondar(midias["audio"])
    assert a["tem_audio"] and not a["tem_video"] and a["fps"] is None


@precisa_ffmpeg
def test_render_video_duracao_e_conferencia(midias):
    q = [(0, 30), (45, 60), (70, 85)]   # a fonte tem 90 quadros
    saida = str(midias["pasta"] / "editado.mp4")
    passos = []
    r = exportar.render(midias["video"], q, FPS, saida, codificador="libx264",
                        progresso=passos.append)
    assert r["saida"] == saida and r["codificador"] == "libx264"
    esperado = exportar.duracao_editada(q, FPS)
    assert r["duracao"] == pytest.approx(esperado)
    assert passos and passos[-1] == 1.0
    info = conferir.sondar(saida)
    quadro = 1001 / 30000
    assert abs(info["duracao_video"] - esperado) <= quadro + 1e-3
    assert abs(info["duracao"] - esperado) <= quadro + 1e-3
    assert conferir.conferir_saida(saida, esperado, FPS) == []
    tipos = {p["tipo"] for p in conferir.conferir_saida(saida, esperado + 0.5, FPS)}
    assert tipos == {"duracao"}
    # nada de temporário esquecido na pasta
    assert not [f for f in os.listdir(midias["pasta"]) if f.startswith(".render_")]


@precisa_ffmpeg
def test_render_so_audio(midias):
    q = [(0, 15), (30, 45)]
    r = exportar.render(midias["audio"], q, FPS, str(midias["pasta"] / "so_audio.mp4"))
    assert r["saida"].endswith(".m4a") and r["codificador"] is None
    info = conferir.sondar(r["saida"])
    assert info["tem_audio"] and not info["tem_video"]
    assert info["duracao"] == pytest.approx(30 * 1001 / 30000, abs=1001 / 30000)


@precisa_ffmpeg
def test_render_cancelado(midias):
    saida = midias["pasta"] / "cancelado.mp4"
    with pytest.raises(exportar.Cancelado):
        exportar.render(midias["video"], [(0, 90)], FPS, str(saida),
                        codificador="libx264", cancelar=lambda: True)
    assert not saida.exists()
    assert not [f for f in os.listdir(midias["pasta"]) if f.startswith(".render_")]


@precisa_ffmpeg
def test_conferir_silencio_no_inicio_e_mudo(midias):
    probs = conferir.conferir_saida(midias["mudo_inicio"], 2.0, FPS)
    assert [p["tipo"] for p in probs] == ["silencio_no_inicio"]
    assert not conferir.audio_mudo(midias["mudo_inicio"])
    mudo = str(midias["pasta"] / "mudo.m4a")
    _gerar(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1", "-c:a", "aac", mudo])
    assert conferir.audio_mudo(mudo)
    assert "audio_mudo" in {p["tipo"] for p in conferir.conferir_saida(mudo, 1.0, FPS)}


def test_tamanho_max_limita_o_arquivo(tmp_path):
    import shutil as _sh
    if not _sh.which("ffmpeg"):
        pytest.skip("precisa do ffmpeg")
    import subprocess as _sp
    from fractions import Fraction
    from edicao import exportar as _E
    src = tmp_path / "grande.mp4"
    _sp.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30000/1001:d=6",
             "-f", "lavfi", "-i", "sine=f=440:d=6", "-c:v", "libx264", "-crf", "10", "-c:a", "aac",
             "-shortest", str(src)], check=True)
    out = _E.render(str(src), [(0, 150)], Fraction(30000, 1001), str(tmp_path / "w.mp4"),
                    codificador="libx264", tamanho_max_mb=0.5)
    assert os.path.getsize(out["saida"]) < 0.5 * 1_000_000 * 1.1
