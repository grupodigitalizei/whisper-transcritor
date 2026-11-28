"""Prévia leve do vídeo para o editor na tela.

O original pode ser 4K HEVC ou ProRes, que o Chrome muitas vezes não toca, e
um 4K de 1 GB pula devagar a cada corte. A prévia é H.264 com até 720p de
altura e um keyframe a cada 0,5 s (o salto entre trechos fica instantâneo). O
arquivo final do editor sai SEMPRE do original; a prévia só serve para ver.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile


def gerar(midia: str, saida: str, *, altura: int = 720, ffmpeg: str | None = None) -> str:
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg não encontrado")
    os.makedirs(os.path.dirname(saida), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(saida), prefix=".previa_", suffix=".mp4")
    os.close(fd)
    enc = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    if "h264_videotoolbox" in enc:
        video = ["-c:v", "h264_videotoolbox", "-b:v", "2M"]
    else:
        video = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28"]
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file",
           "-i", midia, "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", f"scale=-2:'min({altura},ih)'", *video,
           "-g", "15", "-keyint_min", "15", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", tmp]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60 * 60)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg falhou na prévia: " + (r.stderr or "")[-300:])
        os.replace(tmp, saida)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return saida


def onda(volume_db, pontos: int) -> list[int]:
    """Forma de onda para a linha do tempo: o pico de cada fatia, em dB
    inteiros (-100 a 0). `volume_db` é o perfil de 10 em 10 ms."""
    import numpy as np
    v = np.asarray(volume_db, dtype=np.float32)
    if v.size == 0 or pontos <= 0:
        return []
    pontos = min(pontos, v.size)
    bordas = np.linspace(0, v.size, pontos + 1).astype(int)
    return [int(round(float(v[a:max(b, a + 1)].max()))) for a, b in zip(bordas[:-1], bordas[1:])]
