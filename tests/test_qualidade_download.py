"""A qualidade escolhida na tela é a qualidade que chega no arquivo.

Existiam 544 testes e nenhum olhava para o seletor de formato do yt-dlp. Foi
por essa fresta que passaram, juntos:

  1. `player_client` fixado em quatro clientes que exigem GVS PO Token — sem
     token o yt-dlp descarta todo formato HD e sobra o itag 18, 360p. Medido:
     com a lista fixa, 5 formatos e teto de 360p; sem ela, 42-53 formatos e
     1080p/2160p. O select de qualidade não tinha o que escolher.
  2. Precedência do `/` no seletor: pedir vídeo com uma faixa de áudio que não
     existe devolvia um arquivo SÓ DE ÁUDIO com extensão .mp4.
  3. O teto de altura não valia no plano B, nem no modo "container original".
  4. Links de rede social descartavam a qualidade no kickoff.

Os casos que dependem de "o yt-dlp entende isso assim?" rodam o seletor REAL
dele contra formatos sintéticos — asserção sobre a string do formato só provaria
que o código escreve o que escrevemos, não que o yt-dlp faz o que queremos.
"""
import importlib.util
import json
import os
import re
import sys
import types

import pytest
import yt_dlp

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location(
    "wa_qualidade", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

import download_engine as de
from social import medialink


# ── formatos sintéticos, na ordem CRESCENTE de qualidade que o yt-dlp assume ──
def _fmt(fid, altura=None, vcodec="avc1", acodec="none", idioma=None, tbr=1):
    f = {"format_id": fid, "ext": "mp4", "vcodec": vcodec, "acodec": acodec,
         "tbr": tbr, "url": "https://exemplo/" + fid, "protocol": "https"}
    if altura:
        f["height"] = altura
        f["width"] = int(altura * 16 / 9)
    if idioma:
        f["language"] = idioma
    return f


# Site "bem comportado": faixas separadas de vídeo e de áudio (YouTube).
SEPARADOS = [_fmt("a-en", vcodec="none", acodec="mp4a", idioma="en", tbr=128),
             _fmt("v480", 480, tbr=800),
             _fmt("v720", 720, tbr=2500),
             _fmt("v1080", 1080, tbr=5000)]

# Site que só publica arquivo completo (vários embeds, Facebook, Twitter).
PROGRESSIVOS = [_fmt("prog480", 480, acodec="mp4a", tbr=800),
                _fmt("prog1080", 1080, acodec="mp4a", tbr=4000)]


def escolhido(seletor: str, formatos: list) -> dict:
    """Roda o seletor de formato REAL do yt-dlp e devolve o que ele escolheu.

    Junta os componentes de um `+` num dicionário só, para o teste poder
    perguntar "tem vídeo?" e "qual a altura?" sem se importar se veio mesclado.
    """
    ydl = yt_dlp.YoutubeDL({"quiet": True, "plugin_dirs": []})
    saida = list(ydl.build_format_selector(seletor)(
        ctx={"formats": formatos, "incomplete_formats": False}))
    assert saida, f"o seletor {seletor!r} não escolheu formato nenhum"
    r = saida[0]
    partes = r.get("requested_formats") or [r]
    return {
        "ids": [p["format_id"] for p in partes],
        "tem_video": any(p.get("vcodec", "none") != "none" for p in partes),
        "tem_audio": any(p.get("acodec", "none") != "none" for p in partes),
        "altura": max((p.get("height") or 0) for p in partes),
    }


# ── 1. o bug que o usuário viu: qualidade que não muda nada ──────────────────
def test_nao_fixa_player_client_do_youtube():
    """A lista fixa prendia TODO download do YouTube em 360p.

    Os quatro clientes que estavam aqui — web, tv_simply, ios, mweb — exigem GVS
    PO Token hoje. Quem exige token muda a cada temporada e o padrão do yt-dlp
    acompanha; fixar a lista é escolher ficar para trás em silêncio.
    """
    opts = app._build_ydl_opts("https://www.youtube.com/watch?v=abc", lambda d: None)
    player_client = (opts.get("extractor_args") or {}).get("youtube", {}).get("player_client")
    assert player_client is None, \
        f"player_client fixado ({player_client}) limita os formatos disponíveis"


def test_planos_b_do_youtube_nao_exigem_po_token():
    """Os motores de fallback tinham o mesmo defeito do caminho principal.

    'android' devolvia 5 formatos com teto de 360p e 'ios'+'tv_embedded' só
    devolvia "Requested format is not available": um plano B que degradava a
    qualidade ou simplesmente não baixava.
    """
    EXIGEM_TOKEN = {"web", "web_safari", "mweb", "tv_simply", "web_music",
                    "web_creator", "android", "ios"}
    for motor in de.engines_for("https://www.youtube.com/watch?v=abc"):
        opts = motor.mutate({"format": "best"}, "https://www.youtube.com/watch?v=abc")
        for cliente in (opts.get("extractor_args") or {}).get("youtube", {}).get("player_client", []):
            assert cliente not in EXIGEM_TOKEN, \
                f"motor {motor.name!r} usa {cliente!r}, que exige GVS PO Token"


# ── 2. precedência: pedir vídeo nunca pode devolver só áudio ─────────────────
def test_faixa_de_audio_inexistente_ainda_traz_video():
    """`bestvideo+bestaudio[language^=pt]/bestaudio` não é o que parece.

    No yt-dlp o `/` liga MAIS FRACO que o `+`, então aquilo se lê
    "(vídeo + áudio pt) OU um áudio sozinho". Com a faixa pedida ausente o
    usuário pedia vídeo 1080p e recebia um arquivo de áudio chamado .mp4.
    """
    r = escolhido(app._seletor_de_formato(True, "1080p", audio_lang="pt"), SEPARADOS)
    assert r["tem_video"], f"pediu vídeo e veio só áudio: {r['ids']}"
    assert r["tem_audio"]
    assert r["altura"] == 1080


def test_faixa_de_audio_pedida_e_usada_quando_existe():
    """A correção não pode custar o recurso: existindo a faixa, ela é a escolhida."""
    com_pt = SEPARADOS + [_fmt("a-pt", vcodec="none", acodec="mp4a", idioma="pt", tbr=128)]
    r = escolhido(app._seletor_de_formato(True, "best", audio_lang="pt"), com_pt)
    assert "a-pt" in r["ids"] and r["tem_video"]


# ── 3. o teto de altura vale em todos os caminhos ────────────────────────────
@pytest.mark.parametrize("quality,altura", [("480p", 480), ("720p", 720), ("1080p", 1080)])
def test_teto_respeitado_com_faixas_separadas(quality, altura):
    assert escolhido(app._seletor_de_formato(True, quality), SEPARADOS)["altura"] == altura


def test_teto_respeitado_onde_so_existe_formato_completo():
    """O fallback `/best` não repetia o filtro, então caía sem limite nenhum:
    num site só com progressivos, pedir 480p entregava 1080p."""
    r = escolhido(app._seletor_de_formato(True, "480p"), PROGRESSIVOS)
    assert r["altura"] == 480, f"pediu 480p e veio {r['altura']}p ({r['ids']})"


def test_teto_respeitado_com_container_original():
    """"Manter o container original" trocava o formato inteiro por 'best' —
    e a qualidade escolhida ia junto."""
    r = escolhido(app._seletor_de_formato(True, "480p", arquivo_unico=True), PROGRESSIVOS)
    assert r["altura"] == 480
    assert len(r["ids"]) == 1, "sem remux o seletor tem que pedir um arquivo só"


def test_teto_sobrevive_ao_motor_degradado():
    """A cascata também jogava a qualidade fora ao cair no último motor."""
    opts = {"format": app._seletor_de_formato(True, "480p")}
    r = escolhido(de._degraded_format(opts, "https://x/y")["format"], PROGRESSIVOS)
    assert r["altura"] == 480


# ── 4. áudio ─────────────────────────────────────────────────────────────────
def test_audio_funciona_onde_nao_ha_faixa_separada():
    """`bestaudio` sozinho não seleciona NADA num site sem faixa separada — o
    download só se salvava depois de percorrer a cascata inteira de motores."""
    r = escolhido(app._seletor_de_formato(False, "best"), [_fmt("prog720", 720, acodec="mp4a")])
    assert r["tem_audio"]


def test_audio_worst_escolhe_a_menor_faixa():
    varias = [_fmt("a-hi", vcodec="none", acodec="mp4a", tbr=32),
              _fmt("a-lo", vcodec="none", acodec="mp4a", tbr=256)]
    # ordem crescente: a menor é a primeira
    assert escolhido(app._seletor_de_formato(False, "worst"), varias)["ids"] == ["a-hi"]


def test_melhor_original_nao_sai_igual_a_menor_espaco():
    """Sem `preferredquality`, o ffmpeg usava o bitrate padrão do encoder nos
    dois casos — as duas opções da tela produziam o mesmo mp3."""
    def pp_de(quality):
        opts = _opts_de_download(media_type="audio", quality=quality, audio_format="mp3")
        return next(p for p in opts["postprocessors"] if p["key"] == "FFmpegExtractAudio")
    assert pp_de("best").get("preferredquality") != pp_de("worst").get("preferredquality")


# ── 5. validação da qualidade que chega no formulário ────────────────────────
@pytest.mark.parametrize("bom", ["best", "worst", "1080p", "720p", "480p"])
def test_qualidades_da_tela_sao_aceitas(bom):
    assert app._validate_quality(bom) == bom


@pytest.mark.parametrize("ruim", ["4k", "melhor", "", "1080", "best/worst"])
def test_qualidade_desconhecida_e_recusada(ruim):
    """Antes um valor estranho caía calado no "melhor disponível" — o oposto
    exato de quem mandou "worst"."""
    with pytest.raises(Exception):
        app._validate_quality(ruim)


def test_retomada_nao_quebra_com_qualidade_estranha_no_disco():
    """resume_args vem de arquivo: ali um 400 não teria a quem ser mostrado."""
    assert app._quality_or_best("lixo") == "best"
    assert app._quality_or_best(None) == "best"
    assert app._quality_or_best("720p") == "720p"


# ── 6. o download de verdade usa o que foi escolhido ─────────────────────────
def _opts_de_download(monkeypatch=None, **kw):
    """Roda _run_download_only com um yt-dlp falso e devolve as opções que ele
    teria recebido."""
    import tempfile
    capturado = {}
    tmp = tempfile.mkdtemp()

    class _FakeYDL:
        def __init__(self, opts):
            self.opts = opts
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def extract_info(self, url, download=True):
            capturado["opts"] = self.opts
            open(self.opts["outtmpl"].replace("%(ext)s", "mp4"), "wb").write(b"x")
            return {"title": "Título de Verdade"}

    guardados = {n: getattr(app, n) for n in
                 ("UPLOAD_DIR", "MEDIA_FILE", "yt_dlp", "_set_task", "_get_task",
                  "_detectar_tipo_de_midia")}
    try:
        app.UPLOAD_DIR = os.path.join(tmp, "up")
        os.makedirs(app.UPLOAD_DIR)
        app.MEDIA_FILE = os.path.join(tmp, "media.json")
        open(app.MEDIA_FILE, "w").write("[]")
        app.yt_dlp = types.SimpleNamespace(YoutubeDL=_FakeYDL)
        tarefas = {}
        app._set_task = lambda tid, **k: tarefas.setdefault(tid, {}).update(k)
        app._get_task = lambda tid: tarefas.get(tid, {})
        app._detectar_tipo_de_midia = lambda u: "video"
        app._run_download_only("ab12cd34" * 4, "https://www.youtube.com/watch?v=x", **kw)
        capturado["media"] = json.load(open(app.MEDIA_FILE))
    finally:
        for n, v in guardados.items():
            setattr(app, n, v)
    return capturado["opts"] | {"_media": capturado["media"]}


def test_download_de_video_leva_o_teto_para_o_yt_dlp():
    r = escolhido(_opts_de_download(media_type="video", quality="720p")["format"], SEPARADOS)
    assert r["altura"] == 720


def test_container_original_nao_descarta_a_qualidade():
    opts = _opts_de_download(media_type="video", quality="480p", container="original")
    assert escolhido(opts["format"], PROGRESSIVOS)["altura"] == 480
    assert "merge_output_format" not in opts, "original quer dizer sem remux"


def test_nome_final_substitui_o_provisorio():
    """A entrada nasce como "Obtendo vídeo..." e a gravação final não forçava o
    nome, então o provisório virava o nome DEFINITIVO na Biblioteca."""
    media = _opts_de_download(media_type="video", quality="best")["_media"]
    nomes = [m["name"] for m in media]
    assert not any("Obtendo" in n for n in nomes), nomes
    assert any("Título de Verdade" in n for n in nomes), nomes


# ── 7. redes sociais deixaram de ignorar a escolha ───────────────────────────
def test_kickoff_social_repassa_qualidade_e_formato(monkeypatch):
    """Instagram/TikTok/Facebook/X baixavam sempre na máxima, em mp4: o kickoff
    descartava quality, container e audio_format antes da thread começar."""
    recebidos = {}

    class _ThreadFalsa:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            recebidos.update(kwargs or {})
            recebidos["_args"] = args
        def start(self):
            pass

    monkeypatch.setattr(app.threading, "Thread", _ThreadFalsa)
    monkeypatch.setattr(app, "SOCIAL_MULTI_OK", True)
    app._kickoff_download_only("https://www.instagram.com/reel/ABC/", "video", "720p",
                               container="mkv", audio_format="m4a")
    assert recebidos.get("quality") == "720p"
    assert recebidos.get("container") == "mkv"
    assert recebidos.get("audio_format") == "m4a"


def test_medialink_usa_o_formato_recebido(monkeypatch):
    """O seletor montado pelo app tem que chegar ao yt-dlp do caminho social."""
    vistos = {}

    class _FakeYDL:
        def __init__(self, opts, *a, **k):
            vistos["opts"] = opts
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def extract_info(self, url, download=True):
            raise RuntimeError("basta capturar as opções")

    monkeypatch.setattr(medialink, "_ydl", lambda opts, cb=None: _FakeYDL(opts))
    monkeypatch.setattr(medialink, "_download_via_browser",
                        lambda *a, **k: {"file": None, "files": []})
    # medialink faz `import time` dentro da função e dorme entre as 3
    # tentativas; sem isto o teste levaria 6 segundos para não testar nada.
    monkeypatch.setattr("time.sleep", lambda s: None)
    try:
        medialink.download_all("https://www.instagram.com/reel/ABC/", dest="/tmp",
                               fmt="bestvideo[height<=720]+bestaudio/best[height<=720]/best",
                               merge_to="mkv")
    except Exception:
        pass
    assert vistos["opts"]["format"] == \
        "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
    assert vistos["opts"]["merge_output_format"] == "mkv"


def test_medialink_sem_formato_mantem_o_padrao(monkeypatch):
    """Quem não passa `fmt` (a aba de Redes Sociais) continua na máxima."""
    vistos = {}

    class _FakeYDL:
        def __init__(self, opts, *a, **k):
            vistos["opts"] = opts
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def extract_info(self, url, download=True):
            raise RuntimeError("basta capturar as opções")

    monkeypatch.setattr(medialink, "_ydl", lambda opts, cb=None: _FakeYDL(opts))
    monkeypatch.setattr(medialink, "_download_via_browser",
                        lambda *a, **k: {"file": None, "files": []})
    # medialink faz `import time` dentro da função e dorme entre as 3
    # tentativas; sem isto o teste levaria 6 segundos para não testar nada.
    monkeypatch.setattr("time.sleep", lambda s: None)
    try:
        medialink.download_all("https://www.instagram.com/reel/ABC/", dest="/tmp")
    except Exception:
        pass
    assert vistos["opts"]["format"] == "bestvideo*+bestaudio/best"


# ── 8. a tela não pode mandar uma qualidade que o usuário não escolheu ───────
def test_modo_automatico_nao_vaza_a_escolha_anterior():
    """O select era reescrito só no ramo visível: escolher "Menor Espaço" em
    Áudio e trocar para Automático continuava enviando `worst`."""
    js = __import__("_front").ler_js()
    trecho = js[js.index("const q = document.getElementById('adv-quality-select')"):][:1600]
    assert "if (q) {" in trecho, "o select precisa ser reescrito mesmo quando escondido"
    assert re.search(r"q\.value\s*=.*'best'", trecho), \
        "sem valor conhecido o select tem que voltar ao padrão"


# ── 9. cookies do Chrome: ausência não pode custar uma tentativa ─────────────
def test_sem_base_de_cookies_o_chrome_nao_e_pedido(monkeypatch):
    """`cookiesfrombrowser` era anexado sempre que o host permitia, e num
    computador sem Chrome utilizável o yt-dlp levanta FileNotFoundError ANTES de
    tocar na rede: o motor padrão falhava em TODO download do YouTube e o
    arquivo só vinha pelo plano B, com backoff e um aviso na tela que não
    correspondia a problema nenhum."""
    app._chrome_tem_cookies.cache_clear()
    monkeypatch.setattr(app, "_chrome_tem_cookies", lambda: False)
    opts = app._build_ydl_opts("https://www.youtube.com/watch?v=abc", lambda d: None)
    assert "cookiesfrombrowser" not in opts


def test_com_base_de_cookies_o_chrome_continua_sendo_usado(monkeypatch):
    """A guarda não pode custar os cookies de quem os tem — eles são o que
    destrava o conteúdo que exige sessão."""
    monkeypatch.setattr(app, "_chrome_tem_cookies", lambda: True)
    monkeypatch.setattr(app, "YOUTUBE_COOKIES_FILE", "/nao/existe/youtube_cookies.txt")
    opts = app._build_ydl_opts("https://www.youtube.com/watch?v=abc", lambda d: None)
    assert opts["cookiesfrombrowser"] == ("chrome",)
    # E segue valendo só para os hosts da allowlist.
    assert "cookiesfrombrowser" not in app._build_ydl_opts("https://exemplo.com/v", lambda d: None)


def test_duvida_na_deteccao_mantem_o_comportamento_antigo(monkeypatch):
    """A detecção usa API interna do yt-dlp. Se ela mudar de nome, o certo é
    voltar a anexar os cookies, não deixar de mandar os que existem."""
    import yt_dlp.cookies as ytc
    monkeypatch.delattr(ytc, "_get_chromium_based_browser_settings", raising=False)
    app._chrome_tem_cookies.cache_clear()
    try:
        assert app._chrome_tem_cookies() is True
    finally:
        app._chrome_tem_cookies.cache_clear()


# ── 10. vídeo em pé: Reels, TikTok e Shorts ─────────────────────────────────
# Um Reel 720x1280 tem 1280 de ALTURA. O filtro `height<=720` não casa com
# nada ali, então pedir 720p caía no melhor disponível — justo no formato de
# conteúdo que mais passa por este app.
EM_PE = [_fmt("v720", 1280, tbr=900), _fmt("v1080", 1920, tbr=1450),
         _fmt("a", vcodec="none", acodec="mp4a", tbr=64)]
for _f in EM_PE:
    if _f.get("height"):
        _f["width"] = {1280: 720, 1920: 1080}[_f["height"]]


def test_teto_vale_para_video_em_pe():
    r = escolhido(app._seletor_de_formato(True, "720p"), EM_PE)
    assert "v720" in r["ids"], f"pediu 720p num vídeo em pé e veio {r['ids']}"
    assert r["tem_video"] and r["tem_audio"]


def test_teto_em_pe_tambem_no_container_original():
    progressivos_em_pe = [_fmt("prog720", 1280, acodec="mp4a", tbr=900),
                          _fmt("prog1080", 1920, acodec="mp4a", tbr=1450)]
    for f in progressivos_em_pe:
        f["width"] = {1280: 720, 1920: 1080}[f["height"]]
    r = escolhido(app._seletor_de_formato(True, "720p", arquivo_unico=True), progressivos_em_pe)
    assert r["ids"] == ["prog720"]


def test_video_deitado_nao_e_afetado_pela_tentativa_por_largura():
    """A alternativa por largura vem DEPOIS da de altura; num vídeo deitado a
    altura já resolve, e a largura (maior) nunca casaria antes por engano."""
    assert escolhido(app._seletor_de_formato(True, "720p"), SEPARADOS)["ids"] == ["v720", "a-en"]


def test_motor_degradado_tambem_cobre_video_em_pe():
    opts = {"format": app._seletor_de_formato(True, "720p")}
    r = escolhido(de._degraded_format(opts, "https://x/y")["format"],
                  [_fmt("prog720", 1280, acodec="mp4a", tbr=900) | {"width": 720},
                   _fmt("prog1080", 1920, acodec="mp4a", tbr=1450) | {"width": 1080}])
    assert r["ids"] == ["prog720"]
