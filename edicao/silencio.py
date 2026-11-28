"""Onde há fala e onde cortar: o motor de cortes por volume.

É o algoritmo de `cortes()` do editar_andreia.py (conhecimento-edicao-video),
o mesmo que gerou os vídeos da Andreia já aprovados, agora parametrizado por
perfil. Os vídeos de referência (edicao-andreia/_trabalho/v2…v6b) servem de
teste: com o perfil ADIN, a saída tem de bater quadro a quadro.

Como funciona:
  1. o volume é medido de 10 em 10 ms; abaixo do limiar é silêncio;
  2. trechos de fala separados por menos de `junta` segundos viram um só
     (a pausa curta fica dentro da fala);
  3. cada trecho tem o começo e o fim refinados pelo volume: o começo recua
     para pegar a sílaba suave, o fim se estende pela cauda da voz;
  4. o que o editor mandou tirar (palavras apagadas, vícios) parte os trechos;
     nas bordas de uma remoção o arredondamento é para dentro, para a sílaba
     tirada não voltar;
  5. tudo vira quadros do vídeo.

Os tempos aqui são da fonte (segundos do arquivo original). `offset` existe só
para reproduzir a referência, cujo áudio começava em `offset` segundos.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict

import numpy as np


@dataclass(frozen=True)
class Perfil:
    nome: str
    silencio_db: float = -46.0   # abaixo disto é silêncio (a fala da Andreia termina suave)
    passo: float = 0.01          # resolução da busca de fala
    junta: float = 0.25          # pausa menor que isto fica dentro da fala
    fala_min: float = 0.12       # fala mais curta que isto é ruído
    # começo do trecho
    ini_recuo: float = 0.15      # até quanto recua procurando o começo da palavra
    ini_suave: bool = True       # puxa sopros suaves antes (> silencio-10 dB), até 0,15 s
    ini_folga: float = 0.04      # folga antes do começo
    # fim do trecho
    fim_busca: float = 0.15      # até quanto avança procurando o fim da voz
    fim_cauda: float = 0.25      # cauda da voz (> silencio-8 dB) até isto
    fim_folga: float = 0.06      # folga depois da cauda
    fim_min: float = 0.10        # o fim fica pelo menos isto depois do fim da voz
    # remoções
    vale_raio: float = 0.15      # corte de remoção cai no ponto mais quieto neste raio
    # deltas de limiar usados no refino (dB relativos a silencio_db)
    d_ini: float = -5.0
    d_suave: float = -10.0
    d_fim: float = -5.0
    d_cauda: float = -8.0
    fade: float = 0.012          # suaviza o áudio em cada emenda (não há estalo)

    def para_dict(self) -> dict:
        return asdict(self)


PERFIS: dict[str, Perfil] = {
    # Padrão da Andreia (editar_andreia.py): respiros naturais, cortes certeiros.
    "adin": Perfil(nome="ADIN natural"),
    # NAIE (cuts.py): cortes secos para roteiro gravado; sem puxar sopro suave.
    "seco": Perfil(nome="Seco (NAIE)", silencio_db=-38.0, ini_suave=False,
                   d_ini=-5.0, d_cauda=-8.0),
    # GC (manual de corte de sermão): toda pausa acima de 0,10 s sai,
    # 0,03 s antes e 0,05 s depois de cada fala, fade de 15 ms.
    "justo": Perfil(nome="Justo (GC)", silencio_db=-40.0, junta=0.10, ini_suave=False,
                    ini_recuo=0.0, ini_folga=0.03, fim_busca=0.0, fim_cauda=0.0,
                    fim_folga=0.05, fim_min=0.05, fade=0.015),
}


class Volume:
    """dB de qualquer intervalo do áudio em O(1) (soma acumulada dos quadrados).

    Reproduz exatamente o L(t0, t1) da referência: amostras de
    int(t0*sr) a max(int(t1*sr), int(t0*sr)+1), 20*log10(rms + 1e-7)."""

    def __init__(self, som: np.ndarray, sr: int, offset: float = 0.0):
        self.sr, self.offset = sr, offset
        x = som.astype(np.float64)
        self._acum = np.concatenate([[0.0], np.cumsum(x * x)])
        self.n = x.size

    def __call__(self, t0: float, t1: float) -> float:
        a = int((t0 - self.offset) * self.sr)
        b = max(int((t1 - self.offset) * self.sr), a + 1)
        a, b = min(max(a, 0), self.n), min(max(b, 0), self.n)
        if b <= a:
            return 20 * math.log10(1e-7)
        media = (self._acum[b] - self._acum[a]) / (b - a)
        return 20 * math.log10(math.sqrt(max(media, 0.0)) + 1e-7)


def _falas(L: Volume, p: Perfil, a0: float, b0: float) -> list[list[float]]:
    ts = np.arange(a0, b0, p.passo)
    segs, cur = [], None
    for t in ts:
        quieto = L(t, t + p.passo) < p.silencio_db
        if not quieto and cur is None:
            cur = t
        if quieto and cur is not None:
            segs.append([cur, t])
            cur = None
    if cur is not None:
        segs.append([cur, b0])
    juntos: list[list[float]] = []
    for s in segs:
        if juntos and s[0] - juntos[-1][1] < p.junta:
            juntos[-1][1] = s[1]
        else:
            juntos.append(s)
    return [m for m in juntos if m[1] - m[0] > p.fala_min]


def _ini(L: Volume, p: Perfil, a: float, piso: float) -> float:
    sil = p.silencio_db
    t = a + 0.01
    while t > a - p.ini_recuo and t > piso and L(t, t + 0.01) > sil + p.d_ini:
        t -= 0.005
    if p.ini_suave:
        # começo suave ("O que…"): puxa sopros acima de sil-10 dB até 0,15 s antes
        while True:
            u = t - 0.01
            while u > t - 0.15 and u > piso and L(u, u + 0.01) <= sil + p.d_suave:
                u -= 0.005
            if u <= t - 0.15 or u <= piso:
                break
            while u > piso and L(u, u + 0.01) > sil + p.d_suave:
                u -= 0.005
            t = u
    return max(piso, t - p.ini_folga)


def _fim(L: Volume, p: Perfil, b: float, teto: float) -> float:
    sil = p.silencio_db
    t = b - 0.01
    while t < b + p.fim_busca and t < teto and L(t - 0.01, t) > sil + p.d_fim:
        t += 0.005
    t2 = t
    while t2 < t + p.fim_cauda and t2 < teto and L(t2 - 0.01, t2) > sil + p.d_cauda:
        t2 += 0.005
    return min(teto, max(t2 + p.fim_folga, t + p.fim_min))


def vale(L: Volume, t: float, raio: float = 0.15) -> float:
    """O instante mais quieto perto de `t` (passo de 5 ms, janela de 20 ms)."""
    cand = np.arange(t - raio, t + raio, 0.005)
    return float(min(cand, key=lambda c: L(c - 0.01, c + 0.01)))


def trechos_de_fala(L: Volume, p: Perfil, trechos: list, remover: list = (),
                    remover_exato: list = (), sem_cortes_de: float | None = None,
                    zonas_sem_corte: list = ()) -> list[list]:
    """Trechos mantidos: [[ini, fim, ini_e_borda_de_remocao, fim_e_borda_de_remocao], ...].

    - `trechos`: faixas da fonte a usar, nesta ordem (várias = emenda);
    - `remover`: faixas a tirar (início da 1ª palavra tirada, início da 1ª
      palavra mantida); as bordas vão para o ponto mais quieto;
    - `remover_exato`: faixas medidas à mão, usadas como vieram;
    - `sem_cortes_de`: daqui em diante as pausas ficam (ex.: o CTA);
    - `zonas_sem_corte`: [[a, b], ...] onde nenhuma pausa é cortada (pausa
      mantida pela IA ou travada na tela).
    """
    rem = [(vale(L, a - 0.03, p.vale_raio), vale(L, b - 0.03, p.vale_raio)) for a, b in remover]
    rem += [tuple(r) for r in remover_exato]
    out: list[list] = []
    for a0, b0 in trechos:
        falas = _falas(L, p, a0, b0)
        pedacos = []
        for s, e in falas:
            cortes = sorted(c for ra, rb in rem for c in (ra, rb) if s < c < e)
            bordas = [s] + cortes + [e]
            for x, y in zip(bordas, bordas[1:]):
                meio = (x + y) / 2
                if not any(ra <= meio <= rb for ra, rb in rem) and y - x > 0.08:
                    pedacos.append([x, y, x in cortes, y in cortes])
        loc = []
        for i, (s, e, s_cut, e_cut) in enumerate(pedacos):
            ant = pedacos[i - 1][1] if i else a0
            prox = pedacos[i + 1][0] if i + 1 < len(pedacos) else b0
            if s_cut:   # começa numa borda de remoção: refina a partir do 1º som depois dela
                on = s
                while on < e and L(on, on + 0.01) <= p.silencio_db + p.d_ini:
                    on += 0.005
                s2 = _ini(L, p, on, s)
            else:
                s2 = _ini(L, p, s, ant + 0.02 if i else a0)
            if e_cut:
                off = e
                while off > s2 and L(off - 0.01, off) <= p.silencio_db + p.d_ini:
                    off -= 0.005
                e2 = _fim(L, p, off, e)
            else:
                e2 = _fim(L, p, e, prox - 0.03)
            if s_cut:   # nunca volta para dentro do que foi tirado
                s2 = max(s2, s)
            if e_cut:
                e2 = min(e2, e)
            loc.append([s2, e2, s_cut, e_cut])
        if sem_cortes_de is not None and a0 <= sem_cortes_de <= b0:
            cauda = [iv for iv in loc if iv[1] > sem_cortes_de]
            # Junta a cauda numa fala contínua, MAS sem atravessar uma remoção:
            # palavra apagada ou vício aceito no CTA continua fora.
            unidos: list[list] = []
            for iv in cauda:
                if unidos and not (unidos[-1][3] or iv[2]) and \
                        not vao_tem_remocao(unidos[-1][1], iv[0], rem):
                    unidos[-1][1], unidos[-1][3] = iv[1], iv[3]
                else:
                    unidos.append(list(iv))
            if unidos:
                unidos[0][0] = max(sem_cortes_de, unidos[0][0])
            loc = [iv for iv in loc if iv[1] <= sem_cortes_de] + unidos
        loc = _aplicar_zonas(loc, zonas_sem_corte, rem)
        out += loc
    return out


def vao_tem_remocao(g0: float, g1: float, remover) -> bool:
    """O vão entre dois trechos contém algo que foi tirado? (uma fala apagada
    inteira some sem deixar borda de remoção nos vizinhos: o vão parece pausa,
    mas manter esse vão traria a fala de volta)."""
    return any(ra < g1 and rb > g0 for ra, rb in remover)


def _aplicar_zonas(loc: list[list], zonas: list, rem=()) -> list[list]:
    """Pausa dentro de uma zona sem corte fica: os dois trechos em volta viram um."""
    if not zonas:
        return loc
    out: list[list] = []
    for iv in loc:
        if out:
            g0, g1 = out[-1][1], iv[0]
            if any(za <= g0 + 1e-6 and g1 - 1e-6 <= zb for za, zb in zonas) \
                    and not (out[-1][3] or iv[2]) and not vao_tem_remocao(g0, g1, rem):
                out[-1][1], out[-1][3] = iv[1], iv[3]
                continue
        out.append(list(iv))
    return out


def para_quadros(pedacos: list[list], fps: float, offset: float = 0.0) -> list[list[int]]:
    """Trechos em segundos -> quadros [f0, f1) do vídeo. Nas bordas de remoção o
    arredondamento é para dentro (o som tirado não volta); nas outras, para fora.
    Só junta trechos que se encostam ou se sobrepõem."""
    fr: list[list[int]] = []
    for s, e, s_cut, e_cut in pedacos:
        f0 = math.ceil((s - offset) * fps) if s_cut else math.floor((s - offset) * fps)
        f1 = math.floor((e - offset) * fps) if e_cut else math.ceil((e - offset) * fps)
        if f1 <= f0:
            continue            # trecho curto entre duas remoções: arredondado some
        if fr and 0 <= f0 - fr[-1][1] <= 0:
            fr[-1][1] = max(fr[-1][1], f1)
        elif fr and fr[-1][0] <= f0 < fr[-1][1]:
            fr[-1][1] = max(fr[-1][1], f1)
        else:
            fr.append([f0, f1])
    return fr
