"""Sondagem da mídia e conferência do vídeo exportado.

Antes do render: saber se há vídeo e áudio, a taxa de quadros real e se ela
é variável (celular grava VFR: aí o índice de quadro só bate com o tempo
depois de `fps=` no filtro). Depois do render: medir o arquivo pronto, em vez
de confiar que o ffmpeg fez o que pedimos. Duração errada, áudio fora de
sincronia, começo mudo ou saída sem som são problemas que o usuário só veria
depois de publicar.

ffprobe/ffmpeg só com o protocolo "file", sempre por lista de argumentos.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction

LIMIAR_MUDO = -90.0       # dB: máximo abaixo disso = sem som nenhum
LIMIAR_INICIO = -50.0     # dB: começo com voz/ambiente fica bem acima disso
JANELA_INICIO = 0.3       # s
TOLERANCIA_VFR = 0.005    # 0,5 % de diferença entre taxa nominal e média


def _bin(nome: str, dado: str | None) -> str:
    b = dado or shutil.which(nome)
    if not b:
        raise RuntimeError(f"{nome} não encontrado")
    return b


def _fracao(txt) -> Fraction | None:
    try:
        f = Fraction(str(txt))
    except (ValueError, ZeroDivisionError):
        return None
    return f if f > 0 else None


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _rotacao(stream: dict) -> int:
    rot = None
    for sd in stream.get("side_data_list") or []:
        if "rotation" in sd:
            rot = _float(sd.get("rotation"))
    if rot is None:
        rot = _float((stream.get("tags") or {}).get("rotate"))
    return int(round(rot or 0)) % 360


def sondar(midia, ffprobe=None) -> dict:
    """Vídeo/áudio, dimensões, fps (média, com a nominal de reserva), VFR,
    duração e rotação. Também as durações de cada faixa (duracao_video,
    duracao_audio), usadas para conferir a sincronia."""
    cmd = [_bin("ffprobe", ffprobe), "-v", "error", "-protocol_whitelist", "file",
           "-print_format", "json", "-show_format", "-show_streams", str(midia)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError("ffprobe não conseguiu ler a mídia: " + proc.stderr[-300:])
    dados = json.loads(proc.stdout or "{}")
    streams = dados.get("streams") or []
    # Capa de mp3/m4a vem como stream de vídeo "attached_pic": não é vídeo.
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    fps, vfr = None, False
    if video:
        r = _fracao(video.get("r_frame_rate"))
        avg = _fracao(video.get("avg_frame_rate"))
        fps = avg or r
        if r and avg:
            vfr = abs(r - avg) / r > TOLERANCIA_VFR

    fmt = dados.get("format") or {}
    duracao = _float(fmt.get("duration"))
    dv = _float((video or {}).get("duration"))
    da = _float((audio or {}).get("duration"))
    if duracao is None:
        duracao = max(dv or 0.0, da or 0.0)
    return {
        "tem_video": video is not None,
        "tem_audio": audio is not None,
        "largura": int((video or {}).get("width") or 0),
        "altura": int((video or {}).get("height") or 0),
        "fps": fps,
        "vfr": vfr,
        "duracao": duracao,
        "rotacao": _rotacao(video) if video else 0,
        "duracao_video": dv,
        "duracao_audio": da,
    }


_MAX_VOL = re.compile(r"max_volume:\s*(-?inf|-?[\d.]+)\s*dB")


def _volume_maximo(midia, ate: float | None = None, ffmpeg=None) -> float | None:
    """Pico (dB) do áudio inteiro ou dos primeiros `ate` segundos. None quando
    não há faixa de áudio."""
    cmd = [_bin("ffmpeg", ffmpeg), "-hide_banner", "-nostdin", "-protocol_whitelist",
           "file", "-i", str(midia)]
    if ate:
        cmd += ["-t", f"{ate:.3f}"]
    cmd += ["-vn", "-sn", "-dn", "-af", "volumedetect", "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60 * 10)
    m = _MAX_VOL.search(proc.stderr or "")
    if not m:
        return None
    v = m.group(1)
    return float("-inf") if v.endswith("inf") else float(v)


def audio_mudo(midia, ffmpeg=None) -> bool:
    """True se não há áudio ou se o pico não passa de -90 dB (silêncio digital)."""
    v = _volume_maximo(midia, ffmpeg=ffmpeg)
    return v is None or v <= LIMIAR_MUDO


def conferir_saida(saida, duracao_esperada, fps, *, ffmpeg=None, ffprobe=None) -> list[dict]:
    """Problemas do arquivo exportado; lista vazia = tudo certo.

    Tolerância de 1 quadro: menos que isso é arredondamento do contêiner (o
    AAC trabalha em blocos de 1024 amostras, ~21 ms a 48 kHz)."""
    quadro = float(1 / Fraction(fps).limit_denominator(1_000_000))
    margem = quadro + 0.001
    info = sondar(saida, ffprobe=ffprobe)
    problemas: list[dict] = []

    dur = info["duracao"] or 0.0
    if abs(dur - float(duracao_esperada)) > margem:
        problemas.append({"tipo": "duracao",
                          "detalhe": f"duração {dur:.3f} s, esperada {float(duracao_esperada):.3f} s"})

    dv, da = info["duracao_video"], info["duracao_audio"]
    if info["tem_video"] and info["tem_audio"] and dv is not None and da is not None \
            and abs(dv - da) > margem:
        problemas.append({"tipo": "sincronia",
                          "detalhe": f"vídeo com {dv:.3f} s e áudio com {da:.3f} s"})

    if not info["tem_audio"]:
        problemas.append({"tipo": "sem_audio", "detalhe": "o arquivo não tem faixa de áudio"})
        return problemas

    pico = _volume_maximo(saida, ffmpeg=ffmpeg)
    if pico is None or pico <= LIMIAR_MUDO:
        problemas.append({"tipo": "audio_mudo", "detalhe": "o áudio da saída está mudo"})
        return problemas

    inicio = _volume_maximo(saida, ate=JANELA_INICIO, ffmpeg=ffmpeg)
    if inicio is not None and inicio < LIMIAR_INICIO:
        problemas.append({"tipo": "silencio_no_inicio",
                          "detalhe": f"os primeiros {JANELA_INICIO:.1f} s estão em silêncio "
                                     f"(pico {inicio:.1f} dB)"})
    return problemas
