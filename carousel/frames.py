"""Quadros de vídeo para carrosséis: amostragem, escolha da melhor janela e exportação.

Heurística equivalente à do doc (CARROSSEL.md §5), feita no servidor com ffmpeg
e numpy (sem Pillow, scipy ou opencv). Nada de shell=True: tudo vai como lista.
"""
from __future__ import annotations

import os
import shutil
import subprocess

import numpy as np

ASPECT = 2.05           # largura / altura da janela "foto no topo"
SAMPLE_W = 360          # largura da amostragem
_TIMEOUT = 120


class FramesError(Exception):
    """Falha ao ler vídeo/imagem ou rodar o ffmpeg (mensagem curta, PT-BR)."""


def _ffmpeg_bin() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def _ffprobe_bin() -> str:
    return shutil.which("ffprobe") or "ffprobe"


def _run(cmd: list[str], what: str, binary: bool = False):
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=_TIMEOUT)
    except FileNotFoundError:
        raise FramesError("ffmpeg não encontrado neste computador.")
    except subprocess.TimeoutExpired:
        raise FramesError(f"{what}: demorou demais e foi interrompido.")
    except OSError as exc:
        raise FramesError(f"{what}: {exc.__class__.__name__}.")
    if p.returncode != 0:
        raise FramesError(f"{what}: o arquivo parece inválido ou corrompido.")
    return p.stdout


# ── Sonda ────────────────────────────────────────────────────────────────────

def _probe(path: str, entries: str) -> list[str]:
    if not path or not os.path.isfile(path):
        raise FramesError("Arquivo de vídeo não encontrado.")
    out = _run([_ffprobe_bin(), "-v", "error", "-select_streams", "v:0",
                "-show_entries", entries, "-of", "csv=p=0", path],
               "Não consegui ler o vídeo")
    return out.decode("utf-8", "replace").strip().split(",")


def _size(path: str) -> tuple[int, int]:
    try:
        w, h = (int(x) for x in _probe(path, "stream=width,height")[:2])
    except ValueError:
        raise FramesError("Não consegui ler as dimensões do arquivo.")
    if w <= 0 or h <= 0:
        raise FramesError("Dimensões inválidas no arquivo.")
    return w, h


def probe_duration(path: str) -> float:
    if not path or not os.path.isfile(path):
        raise FramesError("Arquivo de vídeo não encontrado.")
    out = _run([_ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
                "-of", "csv=p=0", path], "Não consegui ler a duração do vídeo")
    try:
        d = float(out.decode().strip().split()[0])
    except (ValueError, IndexError):
        raise FramesError("Não consegui ler a duração do vídeo.")
    if not d > 0 or d != d or d == float("inf"):
        raise FramesError("Duração do vídeo inválida.")
    return d


# ── Amostragem ───────────────────────────────────────────────────────────────

def sample_frames(path: str, n: int = 44, width: int = SAMPLE_W):
    """Um único ffmpeg → (times, array[n,h,w,3] uint8). Pode devolver menos de n."""
    dur = probe_duration(path)
    sw, sh = _size(path)
    n = max(1, int(n))
    width = max(16, int(width) // 2 * 2)
    h = max(2, int(round(width * sh / sw / 2)) * 2)
    out = _run([_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin",
                "-i", path, "-an", "-vf", f"fps={n / dur:.6f},scale={width}:{h}",
                "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
               "Não consegui extrair os quadros")
    size = width * h * 3
    count = len(out) // size
    if count == 0:
        raise FramesError("Nenhum quadro pôde ser extraído do vídeo.")
    arr = np.frombuffer(out[:count * size], dtype=np.uint8).reshape(count, h, width, 3)
    times = [min(dur, (i + 0.5) * dur / n) for i in range(count)]
    return times, arr


# ── Análise de um quadro ─────────────────────────────────────────────────────

def _caption_mask(frame: np.ndarray) -> np.ndarray:
    """Pixels típicos de legenda: claros e pouco saturados, ou amarelos."""
    f = frame.astype(np.int16)
    mx, mn = f.max(axis=2), f.min(axis=2)
    bright = (mn > 190) & ((mx - mn) < 40)
    yellow = (f[..., 0] > 200) & (f[..., 1] > 180) & (f[..., 2] < 110)
    return bright | yellow


def _edges(frame: np.ndarray) -> np.ndarray:
    g = frame.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[:, 1:] = np.abs(np.diff(g, axis=1))
    gy[1:, :] = np.abs(np.diff(g, axis=0))
    return (gx > 40) | (gy > 40)


def _side(frame: np.ndarray) -> slice:
    w = frame.shape[1]
    m = int(w * 0.06)
    return slice(m, w - m)


def text_rows(frame: np.ndarray) -> np.ndarray:
    """Densidade 0..1 de texto/borda por linha (ignora 6% das laterais)."""
    cols = _side(frame)
    sub = frame[:, cols]
    edge = _edges(sub).mean(axis=1)
    mask = _caption_mask(sub).mean(axis=1)
    return np.clip(0.5 * edge + 0.5 * mask * 2, 0, 1).astype(np.float32)


def _flagged_rows(frame: np.ndarray) -> np.ndarray:
    """Linhas que parecem legenda: faixa clara/amarela sólida, ou pixels claros com bordas (texto)."""
    cols = _side(frame)
    sub = frame[:, cols]
    mask = _caption_mask(sub).mean(axis=1)
    edge = _edges(sub).mean(axis=1)
    return (mask > 0.5) | ((mask > 0.08) & (edge > 0.12)) | ((mask > 0.03) & (edge > 0.40))


def skin_ratio(frame: np.ndarray, y0: int, y1: int) -> float:
    reg = frame[max(0, y0):max(0, y1)].astype(np.int16)
    if reg.size == 0:
        return 0.0
    r, g, b = reg[..., 0], reg[..., 1], reg[..., 2]
    skin = (r > 95) & (g > 40) & (b > 20) & (r > g) & (r > b) & \
           (np.abs(r - g) > 15) & ((reg.max(axis=2) - reg.min(axis=2)) > 15)
    return float(skin.mean())


def best_window(frame: np.ndarray, aspect: float = ASPECT) -> dict:
    h, w = frame.shape[:2]
    wh = min(h, max(2, int(round(w / aspect))))
    flagged = _flagged_rows(frame)
    # margem de 2 linhas: legenda encosta/sangra além do texto
    pad = np.convolve(flagged.astype(np.int32), np.ones(5, np.int32), mode="same") > 0
    csum = np.concatenate([[0], np.cumsum(pad)])
    csum_t = np.concatenate([[0.0], np.cumsum(text_rows(frame))])
    best = None
    for y in range(0, h - wh + 1, 2):
        bad = int(csum[y + wh] - csum[y])
        energy = float(csum_t[y + wh] - csum_t[y]) / wh
        skin = skin_ratio(frame, y, y + wh)
        score = energy * (1.0 + 2.0 * skin)
        key = (bad == 0, -bad, score)
        if best is None or key > best[0]:
            best = (key, y, score, bad == 0)
    _, y, score, safe = best
    return {"y": int(y), "height": int(wh), "score": float(score), "safe": bool(safe)}


# ── Assinatura e diversidade ─────────────────────────────────────────────────

def signature4x4(frame: np.ndarray, y: int, h: int) -> np.ndarray:
    reg = frame[y:y + h].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    rh, rw = reg.shape
    rh4, rw4 = rh // 4 * 4, rw // 4 * 4
    if rh4 == 0 or rw4 == 0:
        return np.zeros(16, np.float32)
    g = reg[:rh4, :rw4].reshape(4, rh4 // 4, 4, rw4 // 4).mean(axis=(1, 3))
    return (g / 255.0).reshape(16)


def signature_distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(np.asarray(a) - np.asarray(b)).mean())


def select_diverse(candidates: list[dict], k: int = 3, dur: float | None = None) -> list[dict]:
    """Candidatos: dicts com 't', 'score' e 'sig'. Devolve até k, ordenados por tempo."""
    if k <= 0 or not candidates:
        return []
    if dur is None:
        dur = max(c["t"] for c in candidates) or 1.0
    base = max(1.5, dur / (k * 2.5))
    steps = [(base, 0.09), (base / 2, 0.05), (0.0, 0.0)]
    ordered = sorted(candidates, key=lambda c: c["score"], reverse=True)
    chosen: list[dict] = []
    for tmin, smin in steps:
        for c in ordered:
            if len(chosen) >= k:
                break
            if any(c is x for x in chosen):
                continue
            ok = all(abs(c["t"] - x["t"]) >= tmin and
                     signature_distance(c["sig"], x["sig"]) >= smin for x in chosen)
            if ok:
                chosen.append(c)
        if len(chosen) >= k:
            break
    return sorted(chosen, key=lambda c: c["t"])


# ── Exportação ───────────────────────────────────────────────────────────────

def export_frame(path: str, t: float, dest: str, y_frac: float = 0.0,
                 h_frac: float = 1.0, max_w: int = 1080) -> str:
    """Recorta a faixa vertical [y_frac, y_frac+h_frac] do quadro em t e grava JPEG."""
    if not path or not os.path.isfile(path):
        raise FramesError("Arquivo de vídeo não encontrado.")
    y_frac = min(max(float(y_frac), 0.0), 0.98)
    h_frac = min(max(float(h_frac), 0.02), 1.0 - y_frac)
    max_w = max(2, int(max_w))
    vf = (f"crop=iw:trunc(ih*{h_frac:.5f}/2)*2:0:trunc(ih*{y_frac:.5f}/2)*2,"
          f"scale=w=min(iw\\,{max_w}):h=-2")
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    # Um instante perto do fim pode cair depois do último quadro. Algumas versões do
    # ffmpeg (as do Linux, por exemplo) terminam sem erro e sem gravar nada; nesse caso,
    # tenta de novo um pouco antes.
    t = max(0.0, float(t))
    for tentativa in (t, t - 0.5, t - 2.0, 0.0):
        if tentativa < 0.0:
            continue
        _run([_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
              "-ss", f"{tentativa:.3f}", "-i", path, "-frames:v", "1",
              "-vf", vf, "-q:v", "2", dest], "Não consegui exportar o quadro")
        if os.path.isfile(dest) and os.path.getsize(dest) > 0:
            return dest
    raise FramesError("Não consegui exportar o quadro.")


def extract_best(video: str, dest_dir: str, k: int = 3) -> list[dict]:
    """Escolhe até k quadros e grava frame-01.jpg... em dest_dir.

    offsetY: posição vertical (%) da janela dentro do quadro original
    (0 = topo, 100 = base), para sugerir imageOffsetY.
    """
    dur = probe_duration(video)
    times, frames = sample_frames(video)
    fh = frames.shape[1]
    cands, fallback = [], []
    for i, fr in enumerate(frames):
        win = best_window(fr)
        c = {"t": times[i], "win": win, "sig": signature4x4(fr, win["y"], win["height"]),
             "score": win["score"]}
        if win["safe"] and win["score"] > 0.01:
            cands.append(c)
        else:
            fallback.append({**c, "score": c["score"] * 0.25})
    if len(cands) < k:
        cands += fallback
    picks = select_diverse(cands, k, dur)
    if not picks:
        raise FramesError("Não encontrei quadros aproveitáveis no vídeo.")
    os.makedirs(dest_dir, exist_ok=True)
    out = []
    for n, c in enumerate(picks, 1):
        w = c["win"]
        name = f"frame-{n:02d}.jpg"
        export_frame(video, c["t"], os.path.join(dest_dir, name),
                     w["y"] / fh, w["height"] / fh)
        slack = fh - w["height"]
        off = 50.0 if slack <= 0 else w["y"] / slack * 100.0
        out.append({"name": name, "t": round(float(c["t"]), 2), "offsetY": round(off, 1)})
    return out


def downscale_image(src: str, dest: str, max_side: int = 1568) -> str:
    """Reduz o lado maior para no máximo max_side (sem ampliar) e grava JPEG q≈85."""
    if not src or not os.path.isfile(src):
        raise FramesError("Imagem não encontrada.")
    m = max(2, int(max_side))
    vf = f"scale=w='if(gte(iw,ih),min(iw,{m}),-2)':h='if(gte(iw,ih),-2,min(ih,{m}))'"
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    _run([_ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
          "-i", src, "-frames:v", "1", "-vf", vf, "-q:v", "5", dest],
         "Não consegui reduzir a imagem")
    if not os.path.isfile(dest) or os.path.getsize(dest) == 0:
        raise FramesError("Não consegui reduzir a imagem.")
    return dest
