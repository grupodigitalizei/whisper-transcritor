"""Saídas da edição: vídeo final, legenda, EDL e FCPXML.

O motor de cortes entrega a edição como faixas de quadros no tempo da mídia
ORIGINAL: `quadros = [(f0, f1), ...]`, meio-abertas [f0, f1), na ordem em que
devem tocar, a `fps` quadros por segundo (Fraction, ex.: 30000/1001). Tudo
aqui parte dessa lista, e nada transcreve de novo: a legenda reaproveita as
palavras que já têm tempo, só remapeadas para o tempo editado.

Por que quadros e não segundos: corte que cai entre dois quadros vira um
quadro a mais ou a menos dependendo do arredondamento, e a EDL/FCPXML só
aceitam quadros inteiros. Com a edição em quadros, o vídeo renderizado, a
EDL e o FCPXML descrevem exatamente o mesmo corte.

Segurança (como no compressor.py): ffmpeg sempre por lista de argumentos,
só protocolo "file", saída num temporário trocado no fim com os.replace.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

TOLERANCIA = 0.02   # s: instante colado na borda de uma faixa ainda conta como dentro dela


class Cancelado(Exception):
    """Render interrompido pelo usuário (não é falha)."""


class ErroRender(Exception):
    pass


# ── faixas e mapa de tempo ──────────────────────────────────────────────────
def _fps(fps) -> Fraction:
    f = Fraction(fps).limit_denominator(1_000_000)
    if f <= 0:
        raise ValueError("fps precisa ser positivo")
    return f


def juntar_contiguos(quadros) -> list[tuple[int, int]]:
    """Faixas na mesma ordem, sem as vazias, e com as que se encostam
    (próxima começa onde a anterior terminou) fundidas numa só. Emenda que
    não é emenda não pode ganhar fade nem virar dois eventos na EDL: daria
    um "buraco" de volume no meio de uma frase que não foi cortada."""
    out: list[list[int]] = []
    for f0, f1 in quadros:
        f0, f1 = int(f0), int(f1)
        if f1 <= f0:
            continue
        if out and out[-1][1] == f0:
            out[-1][1] = f1
        else:
            out.append([f0, f1])
    return [(a, b) for a, b in out]


def duracao_editada(quadros, fps) -> float:
    fps = _fps(fps)
    return float(sum(max(0, int(b) - int(a)) for a, b in quadros) / fps)


def mapa(quadros, fps):
    """Função t_original (s) -> t_editado (s), ou None se o instante foi
    cortado. Aceita faixas fora de ordem (montagem com gancho na frente): a
    primeira faixa que contém o instante vence."""
    fps = _fps(fps)
    faixas = []
    acum = Fraction(0)
    for f0, f1 in juntar_contiguos(quadros):
        s, e = Fraction(f0) / fps, Fraction(f1) / fps
        faixas.append((float(s), float(e), float(acum)))
        acum += e - s

    def t_editado(t: float):
        for s, e, off in faixas:
            if s - TOLERANCIA <= t <= e + TOLERANCIA:
                return off + min(max(t - s, 0.0), e - s)
        return None

    return t_editado


def _seg(f: int, fps: Fraction) -> str:
    return f"{float(Fraction(f) / fps):.6f}"


# ── plano do ffmpeg ─────────────────────────────────────────────────────────
def plano_ffmpeg(quadros, fps, *, fade=0.012, tem_video=True, tem_audio=True,
                 cfr=False, altura_saida=None) -> str:
    """Texto do filter_complex (vai para arquivo: com centenas de cortes a
    linha de comando passaria do limite do sistema).

    Vídeo: o trim corta meio quadro ANTES de cada borda (start=(f0-½)/fps).
    Assim o quadro f0 entra mesmo quando o PTS dele tem um jitter de
    microssegundos ou quando a impressão com 6 casas arredonda para cima, e
    o quadro f1 nunca entra. Áudio: corte no instante exato, com fade curto
    (12 ms) nas emendas para não estalar.

    cfr=True põe `fps=` antes do trim: em mídia de taxa variável (celular)
    o índice de quadro só bate com o tempo depois de regularizar."""
    fps = _fps(fps)
    faixas = juntar_contiguos(quadros)
    if not faixas:
        raise ValueError("edição vazia: nenhuma faixa de quadros")
    if not (tem_video or tem_audio):
        raise ValueError("a mídia não tem vídeo nem áudio")
    linhas, rotulos = [], []
    meio = Fraction(1, 2)
    for i, (f0, f1) in enumerate(faixas):
        if tem_video:
            vs = max(Fraction(0), (f0 - meio) / fps)
            ve = (f1 - meio) / fps
            pre = f"fps={fps.numerator}/{fps.denominator}," if cfr else ""
            linhas.append(f"[0:v]{pre}trim=start={float(vs):.6f}:end={float(ve):.6f},"
                          f"setpts=PTS-STARTPTS[v{i}]")
            rotulos.append(f"[v{i}]")
        if tem_audio:
            s, e = _seg(f0, fps), _seg(f1, fps)
            dur = float(Fraction(f1 - f0) / fps)
            cadeia = f"[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS"
            if fade and fade > 0 and dur >= 4 * fade:
                cadeia += (f",afade=t=in:st=0:d={fade:.6f}"
                           f",afade=t=out:st={dur - fade:.6f}:d={fade:.6f}")
            linhas.append(cadeia + f"[a{i}]")
            rotulos.append(f"[a{i}]")
    n = len(faixas)
    v, a = int(bool(tem_video)), int(bool(tem_audio))
    saidas = ("[vc]" if altura_saida else "[v]") * v + "[a]" * a
    linhas.append("".join(rotulos) + f"concat=n={n}:v={v}:a={a}{saidas}")
    if tem_video and altura_saida:
        # -2: largura proporcional e par (exigência do H.264 com yuv420p).
        linhas.append(f"[vc]scale=-2:{int(altura_saida)}[v]")
    return ";\n".join(linhas) + "\n"


# ── render ──────────────────────────────────────────────────────────────────
_caps: dict | None = None


def _capacidades(ffmpeg: str) -> dict:
    """Encoders e jeito de passar o filtro em arquivo (consulta uma vez só).
    O ffmpeg 7 trocou `-filter_complex_script f` por `-/filter_complex f`, e o
    9 removeu a forma antiga."""
    global _caps
    if _caps is not None and _caps.get("bin") == ffmpeg:
        return _caps
    enc, versao = "", ""
    try:
        enc = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True,
                             text=True, timeout=20).stdout
        versao = subprocess.run([ffmpeg, "-version"], capture_output=True,
                                text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        pass
    m = re.search(r"version n?(\d+)\.", versao)
    antigo = bool(m) and int(m.group(1)) < 7
    _caps = {"bin": ffmpeg, "videotoolbox": "h264_videotoolbox" in enc,
             "libx264": "libx264" in enc,
             "opcao_script": "-filter_complex_script" if antigo else "-/filter_complex"}
    return _caps


def _bitrate(altura: int) -> str:
    if altura >= 2160:
        return "30M"
    if altura >= 1080:
        return "10M"
    return "5M"


_TEMPO = re.compile(r"out_time_(?:ms|us)=(\d+)")


def render(midia, quadros, fps, saida, *, fade=0.012, altura_max=None,
           codificador="auto", progresso=None, cancelar=None, ffmpeg=None,
           cfr=False, tem_video=None, tamanho_max_mb=None) -> dict:
    """Renderiza a edição em `saida` (mp4; m4a quando a mídia é só áudio).

    progresso(frac) recebe 0..1. cancelar() é consultado a cada linha do
    ffmpeg: True mata o processo e levanta Cancelado, sem deixar arquivo.
    tem_video=None descobre pela mídia (ffprobe).
    tamanho_max_mb: a taxa de bits do vídeo sai do tamanho-alvo (versão para
    WhatsApp: < 27 MB), com 8% de folga para o contêiner; vale para os dois
    codificadores."""
    from . import conferir

    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        raise ErroRender("ffmpeg não encontrado")
    fps = _fps(fps)
    faixas = juntar_contiguos(quadros)
    if not faixas:
        raise ErroRender("edição vazia: nenhuma faixa de quadros")

    ffprobe = shutil.which("ffprobe", path=os.path.dirname(ffmpeg)) or None
    info = conferir.sondar(midia, ffprobe=ffprobe)
    video = info["tem_video"] if tem_video is None else (tem_video and info["tem_video"])
    audio = info["tem_audio"]
    if not (video or audio):
        raise ErroRender("a mídia não tem vídeo nem áudio")

    saida = str(saida)
    if not video and os.path.splitext(saida)[1].lower() != ".m4a":
        saida = os.path.splitext(saida)[0] + ".m4a"

    # Altura que aparece na tela: com rotação de 90°, é a largura gravada.
    altura = info["altura"]
    if info.get("rotacao", 0) % 180 == 90:
        altura = info["largura"]
    altura_saida = int(altura_max) if (video and altura_max and altura
                                       and altura > int(altura_max)) else None
    altura_final = altura_saida or altura or 1080

    caps = _capacidades(ffmpeg)
    if codificador == "auto":
        codificador = "h264_videotoolbox" if caps["videotoolbox"] else "libx264"
    if video and codificador not in ("h264_videotoolbox", "libx264"):
        raise ErroRender(f"codificador não suportado: {codificador!r}")

    plano = plano_ffmpeg(faixas, fps, fade=fade, tem_video=video, tem_audio=audio,
                         cfr=cfr, altura_saida=altura_saida)
    pasta = os.path.dirname(os.path.abspath(saida))
    ext = os.path.splitext(saida)[1] or ".mp4"
    fd, script = tempfile.mkstemp(dir=pasta, prefix=".render_", suffix=".filtro")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(plano)
    fd, tmp = tempfile.mkstemp(dir=pasta, prefix=".render_", suffix=ext)
    os.close(fd)

    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y",
           "-protocol_whitelist", "file", "-i", str(midia),
           caps["opcao_script"], script]
    br_alvo = None
    br_audio = "192k"
    if video and tamanho_max_mb:
        segundos = max(1.0, float(duracao_editada(faixas, fps)))
        total = int(float(tamanho_max_mb) * 8000 * 0.92 / segundos)
        if audio and total < 1500:          # edição longa: o áudio cede primeiro
            br_audio = "96k"
        kbps = total - (int(br_audio[:-1]) if audio else 0)
        br_alvo = f"{max(300, kbps)}k"
    if video:
        cmd += ["-map", "[v]"]
        if codificador == "h264_videotoolbox":
            br = br_alvo or _bitrate(altura_final)
            cmd += ["-c:v", "h264_videotoolbox", "-b:v", br]
            if br_alvo:
                cmd += ["-maxrate", br_alvo, "-bufsize", br_alvo]
        elif br_alvo:
            cmd += ["-c:v", "libx264", "-b:v", br_alvo, "-maxrate", br_alvo,
                    "-bufsize", br_alvo, "-preset", "veryfast"]
        else:
            cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "veryfast"]
        cmd += ["-pix_fmt", "yuv420p"]
    else:
        codificador = None
    if audio:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", br_audio]
    cmd += ["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", tmp]

    duracao = duracao_editada(faixas, fps)
    proc = None
    try:
        # stderr junto do stdout: separado, ele enche o pipe e trava o ffmpeg
        # (mesma lição do compressor.py).
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        cauda: list[str] = []
        for linha in proc.stdout:
            if cancelar and cancelar():
                proc.kill()
                raise Cancelado("render cancelado")
            m = _TEMPO.search(linha)
            if m:
                if progresso and duracao:
                    progresso(max(0.0, min(1.0, int(m.group(1)) / 1e6 / duracao)))
            elif "=" not in linha and linha.strip():
                cauda.append(linha.rstrip())
                del cauda[:-15]
        proc.wait(timeout=30)
        if proc.returncode != 0:
            raise ErroRender("ffmpeg falhou: " + ("\n".join(cauda)[-500:] or "erro desconhecido"))
        if not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
            raise ErroRender("o render não gerou arquivo")
        os.replace(tmp, saida)
        if progresso:
            progresso(1.0)
        return {"saida": saida, "duracao": duracao, "codificador": codificador}
    except BaseException:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait()
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    finally:
        try:
            os.remove(script)
        except OSError:
            pass


# ── legenda ─────────────────────────────────────────────────────────────────
_FIM_FRASE = re.compile(r"[.?!…]+[\"'”’»)\]]*$")


def _palavras_editadas(palavras, quadros, fps) -> list[dict]:
    """Só as palavras cujo meio sobrevive ao corte, com tempo editado. Início
    e fim são presos à faixa onde está o meio: palavra que começa um pouco
    antes do corte não pode puxar a legenda para dentro do trecho anterior."""
    fps = _fps(fps)
    faixas = []
    acum = Fraction(0)
    for f0, f1 in juntar_contiguos(quadros):
        s, e = float(Fraction(f0) / fps), float(Fraction(f1) / fps)
        faixas.append((s, e, float(acum)))
        acum += Fraction(f1 - f0) / fps
    out = []
    for w in palavras or []:
        texto = str(w.get("texto", "")).strip()
        if not texto:
            continue
        ini, fim = float(w["ini"]), float(w["fim"])
        meio = (ini + fim) / 2
        for s, e, off in faixas:
            if s - TOLERANCIA <= meio <= e + TOLERANCIA:
                a = off + min(max(ini - s, 0.0), e - s)
                b = off + min(max(fim - s, 0.0), e - s)
                out.append({"texto": texto, "ini": a, "fim": max(a, b)})
                break
    out.sort(key=lambda p: p["ini"])
    return out


def _quebrar_linhas(texto: str, max_chars: int, max_linhas: int) -> list[str]:
    """Quebra na fronteira de palavra. Cabendo em duas linhas, equilibra as
    duas (linha de cima enorme e de baixo com uma palavra cansa a leitura)."""
    if len(texto) <= max_chars or max_linhas <= 1:
        return [texto]
    toks = texto.split(" ")
    if max_linhas >= 2:
        melhor = None
        for k in range(1, len(toks)):
            l1, l2 = " ".join(toks[:k]), " ".join(toks[k:])
            if len(l1) <= max_chars and len(l2) <= max_chars:
                nota = abs(len(l1) - len(l2))
                if melhor is None or nota < melhor[0]:
                    melhor = (nota, [l1, l2])
        if melhor:
            return melhor[1]
    linhas = [""]
    for t in toks:
        if linhas[-1] and len(linhas[-1]) + 1 + len(t) > max_chars:
            linhas.append(t)
        else:
            linhas[-1] = (linhas[-1] + " " + t).strip()
    if len(linhas) > max_linhas:
        linhas = linhas[:max_linhas - 1] + [" ".join(linhas[max_linhas - 1:])]
    return linhas


def _tc_legenda(t: float, sep: str) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def legenda(palavras, quadros, fps, formato="srt", max_chars=42, max_linhas=2,
            max_dur=5.0, pausa_quebra=0.7) -> str:
    """SRT ou VTT da edição, a partir das palavras que já têm tempo.

    Uma legenda nova começa no fim de frase (.?!), numa pausa maior que
    `pausa_quebra` no tempo EDITADO (o corte pode ter colado duas falas que
    estavam longe), ou quando passaria de max_chars×max_linhas caracteres ou
    de max_dur segundos. Duração mínima: 0,3 s por palavra, entre 0,5 s e
    max_dur, sem invadir a legenda seguinte."""
    if formato not in ("srt", "vtt"):
        raise ValueError("formato deve ser 'srt' ou 'vtt'")
    ws = _palavras_editadas(palavras, quadros, fps)
    limite = max_chars * max_linhas
    grupos: list[list[dict]] = []
    atual: list[dict] = []
    for w in ws:
        if atual:
            texto = " ".join(p["texto"] for p in atual) + " " + w["texto"]
            if (w["ini"] - atual[-1]["fim"] > pausa_quebra or len(texto) > limite
                    or w["fim"] - atual[0]["ini"] > max_dur):
                grupos.append(atual)
                atual = []
        atual.append(w)
        if _FIM_FRASE.search(w["texto"]):
            grupos.append(atual)
            atual = []
    if atual:
        grupos.append(atual)

    total = duracao_editada(quadros, fps)
    cues = []
    for i, g in enumerate(grupos):
        ini, fim = g[0]["ini"], g[-1]["fim"]
        minimo = min(max_dur, max(0.5, 0.3 * len(g)))
        fim = max(fim, ini + minimo)
        if i + 1 < len(grupos):
            fim = min(fim, grupos[i + 1][0]["ini"])
        fim = max(min(fim, total), g[-1]["fim"])
        texto = " ".join(p["texto"] for p in g)
        cues.append((ini, fim, _quebrar_linhas(texto, max_chars, max_linhas)))

    sep = "," if formato == "srt" else "."
    blocos = []
    for n, (ini, fim, linhas) in enumerate(cues, 1):
        tempo = f"{_tc_legenda(ini, sep)} --> {_tc_legenda(fim, sep)}"
        if formato == "srt":
            blocos.append(f"{n}\n{tempo}\n" + "\n".join(linhas))
        else:
            blocos.append(f"{tempo}\n" + "\n".join(linhas))
    corpo = "\n\n".join(blocos)
    if formato == "vtt":
        return "WEBVTT\n\n" + corpo + ("\n" if corpo else "")
    return corpo + ("\n" if corpo else "")


# ── EDL (CMX3600) ───────────────────────────────────────────────────────────
def _tc(quadro: int, base: int) -> str:
    """Timecode NON-DROP: contagem de quadros escrita na base nominal (30
    para 29,97). É o que o Resolve espera de uma EDL NDF."""
    hh, resto = divmod(quadro, base * 3600)
    mm, resto = divmod(resto, base * 60)
    ss, ff = divmod(resto, base)
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def edl(quadros, fps, nome_clip, titulo="EDICAO") -> str:
    """EDL CMX3600 de um clipe só. O tempo de gravação (record) começa em
    00:00:00:00 e anda sem buracos; a origem (source) é contada do quadro 0
    da mídia, sem timecode embutido."""
    base = max(1, round(float(_fps(fps))))
    titulo = re.sub(r"[\r\n]+", " ", str(titulo)).strip() or "EDICAO"
    nome_clip = re.sub(r"[\r\n]+", " ", str(nome_clip)).strip()
    linhas = [f"TITLE: {titulo}", "FCM: NON-DROP FRAME", ""]
    rec = 0
    for i, (f0, f1) in enumerate(juntar_contiguos(quadros), 1):
        n = f1 - f0
        linhas += [f"{i:03d}  AX       AA/V  C        "
                   f"{_tc(f0, base)} {_tc(f1, base)} {_tc(rec, base)} {_tc(rec + n, base)}",
                   f"* FROM CLIP NAME: {nome_clip}", ""]
        rec += n
    return "\n".join(linhas)


# ── FCPXML 1.10 ─────────────────────────────────────────────────────────────
def _rt(quadros_n: int, fps: Fraction) -> str:
    """Tempo racional múltiplo exato do quadro: n × (den/num) s."""
    if quadros_n == 0:
        return "0s"
    return f"{quadros_n * fps.denominator}/{fps.numerator}s"


def fcpxml(quadros, fps, midia, nome, largura, altura, duracao_s, tem_audio=True,
           tem_video=True) -> str:
    """FCPXML 1.10 (Final Cut e DaVinci Resolve): um formato, um asset e uma
    sequência com um asset-clip por faixa, em tempos racionais por quadro."""
    fps = _fps(fps)
    faixas = juntar_contiguos(quadros)
    uri = Path(os.path.abspath(str(midia))).as_uri()
    dur_asset = max(int(round(float(duracao_s) * fps)), max((b for _, b in faixas), default=0))
    total = sum(b - a for a, b in faixas)

    raiz = ET.Element("fcpxml", version="1.10")
    rec = ET.SubElement(raiz, "resources")
    ET.SubElement(rec, "format", id="r1",
                  frameDuration=_rt(1, fps), width=str(int(largura)), height=str(int(altura)))
    attrs = {"id": "r2", "name": str(nome), "start": "0s", "duration": _rt(dur_asset, fps),
             "hasVideo": "1" if tem_video else "0", "format": "r1",
             "hasAudio": "1" if tem_audio else "0"}
    if tem_audio:
        attrs.update(audioSources="1", audioChannels="2", audioRate="48000")
    asset = ET.SubElement(rec, "asset", attrs)
    ET.SubElement(asset, "media-rep", kind="original-media", src=uri)

    lib = ET.SubElement(raiz, "library")
    ev = ET.SubElement(lib, "event", name=str(nome))
    proj = ET.SubElement(ev, "project", name=str(nome))
    seq = ET.SubElement(proj, "sequence", format="r1", duration=_rt(total, fps),
                        tcStart="0s", tcFormat="NDF", audioLayout="stereo", audioRate="48k")
    spine = ET.SubElement(seq, "spine")
    pos = 0
    for f0, f1 in faixas:
        ET.SubElement(spine, "asset-clip", ref="r2", name=str(nome), format="r1",
                      tcFormat="NDF", offset=_rt(pos, fps), start=_rt(f0, fps),
                      duration=_rt(f1 - f0, fps))
        pos += f1 - f0
    ET.indent(raiz)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
            + ET.tostring(raiz, encoding="unicode") + "\n")
