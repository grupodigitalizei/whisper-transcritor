import os
import shutil
import subprocess

import numpy as np
import pytest

from carousel import frames as F

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                reason="ffmpeg ausente")

# Legenda sintética: caixas brancas/amarelas nas linhas inferiores (360x640)
BAND_Y0, BAND_Y1 = 470, 600


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


def _dims(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", path],
                         check=True, capture_output=True, text=True).stdout.strip()
    w, h = out.split(",")[:2]
    return int(w), int(h)


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("v") / "t.mp4")
    boxes = ",".join([
        "drawbox=x=20:y=470:w=320:h=22:color=white:t=fill",
        "drawbox=x=20:y=500:w=320:h=22:color=yellow:t=fill",
        "drawbox=x=20:y=530:w=320:h=22:color=white:t=fill",
        "drawbox=x=20:y=560:w=320:h=22:color=white:t=fill",
    ])
    _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
          "testsrc2=size=360x640:rate=10:duration=8", "-vf", boxes,
          "-pix_fmt", "yuv420p", p])
    return p


def test_duracao_e_amostragem(video):
    assert 7.5 < F.probe_duration(video) < 8.5
    times, arr = F.sample_frames(video, n=16)
    assert arr.ndim == 4 and arr.shape[2] == 360 and arr.shape[3] == 3
    assert 14 <= len(times) == arr.shape[0] <= 16
    assert times == sorted(times)


def test_janela_nao_cruza_a_legenda(video):
    _, arr = F.sample_frames(video, n=8)
    for fr in arr:
        w = F.best_window(fr)
        assert w["safe"] is True
        assert w["height"] == round(360 / 2.05)
        assert w["y"] + w["height"] <= BAND_Y0 or w["y"] >= BAND_Y1


def test_sem_janela_segura_quando_tudo_e_legenda():
    fr = np.full((200, 360, 3), 255, np.uint8)
    assert F.best_window(fr)["safe"] is False


def test_text_rows_marca_a_faixa(video):
    _, arr = F.sample_frames(video, n=4)
    rows = F.text_rows(arr[0])
    assert rows.shape == (arr.shape[1],)
    assert rows[BAND_Y0 + 5:BAND_Y1 - 30].mean() > rows[:100].mean() or rows[BAND_Y0 + 5:BAND_Y0 + 20].mean() > 0.3


def test_skin_ratio():
    fr = np.zeros((10, 10, 3), np.uint8)
    fr[:5] = (220, 160, 130)
    assert F.skin_ratio(fr, 0, 5) > 0.9
    assert F.skin_ratio(fr, 5, 10) == 0.0


def test_assinatura_e_distancia():
    a = np.zeros((40, 40, 3), np.uint8)
    b = np.full((40, 40, 3), 255, np.uint8)
    sa, sb = F.signature4x4(a, 0, 40), F.signature4x4(b, 0, 40)
    assert sa.shape == (16,)
    assert F.signature_distance(sa, sa) == 0
    assert F.signature_distance(sa, sb) == pytest.approx(1.0)


def test_select_diverse_relaxa_e_ordena():
    sig = np.zeros(16)
    cands = [{"t": t, "score": s, "sig": sig + t / 10} for t, s in [(1, 9), (1.2, 8), (5, 7), (9, 6)]]
    got = F.select_diverse(cands, k=3, dur=10)
    assert [c["t"] for c in got] == sorted(c["t"] for c in got)
    assert len(got) == 3 and {1, 5, 9} == {c["t"] for c in got}
    # poucos candidatos: relaxa tudo e devolve o que existe
    assert len(F.select_diverse(cands[:2], k=3, dur=10)) == 2


def test_extract_best_e_export(video, tmp_path):
    res = F.extract_best(video, str(tmp_path), k=3)
    assert [r["name"] for r in res] == ["frame-01.jpg", "frame-02.jpg", "frame-03.jpg"]
    ts = [r["t"] for r in res]
    assert ts == sorted(ts) and len(set(ts)) == 3  # testsrc2 é quase estático: a diversidade relaxa até o fim
    for r in res:
        assert 0 <= r["offsetY"] <= 100
        p = tmp_path / r["name"]
        assert p.read_bytes()[:2] == b"\xff\xd8"
        w, h = _dims(str(p))
        assert w == 360 and abs(w / h - 2.05) < 0.1


def test_export_frame_dimensoes_e_max_w(video, tmp_path):
    dest = str(tmp_path / "x.jpg")
    F.export_frame(video, 1.0, dest, 0.0, 0.5, max_w=200)
    assert open(dest, "rb").read(2) == b"\xff\xd8"
    assert _dims(dest) == (200, 178)  # 360x320 reduzido para 200 de largura


def test_downscale_image(video, tmp_path):
    big = str(tmp_path / "big.png")
    _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
          "color=c=red:s=800x400", "-frames:v", "1", big])
    dest = str(tmp_path / "small.jpg")
    F.downscale_image(big, dest, max_side=300)
    assert open(dest, "rb").read(2) == b"\xff\xd8"
    assert _dims(dest) == (300, 150)
    # não amplia
    dest2 = str(tmp_path / "same.jpg")
    F.downscale_image(big, dest2, max_side=5000)
    assert _dims(dest2) == (800, 400)


def test_erros(tmp_path):
    with pytest.raises(F.FramesError):
        F.probe_duration(str(tmp_path / "nao-existe.mp4"))
    ruim = tmp_path / "ruim.mp4"
    ruim.write_bytes(b"isto nao e um video" * 50)
    for fn in (F.probe_duration, F.sample_frames, lambda p: F.extract_best(p, str(tmp_path / "o"))):
        with pytest.raises(F.FramesError):
            fn(str(ruim))
    with pytest.raises(F.FramesError):
        F.downscale_image(str(ruim), str(tmp_path / "o.jpg"))
