"""Carrega o áudio de uma mídia como float32 mono a 16 kHz, via ffmpeg.

Quem chama já checou o formato do arquivo (o app barra demuxers que puxam
outros arquivos, como concat e hls). Aqui o ffmpeg só aceita o protocolo
"file", então nem por engano ele busca algo na rede.
"""
from __future__ import annotations

import shutil
import subprocess

import numpy as np

SR = 16000


def carregar(caminho: str, sr: int = SR) -> np.ndarray:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg não encontrado")
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
           "-i", caminho, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, capture_output=True, timeout=60 * 30)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg não conseguiu ler o áudio: "
                           + proc.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()
