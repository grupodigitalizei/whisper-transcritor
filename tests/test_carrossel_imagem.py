"""Download de imagem: arquivo único, galeria de página e carrossel social.

Um post de rede social não é sempre um arquivo. Antes destas mudanças, um
carrossel trazia só o primeiro item (`noplaylist`) e um post só de fotos nem
baixava — o yt-dlp trata "sem vídeo" como erro.
"""
import importlib.util
import os
import sys
import types

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location(
    "wa_carrossel", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

from social import downloader, medialink


# ── leitura do HTML: quais imagens a página declara ──────────────────────────
def _coleta(html):
    c = app._ColetorDeImagens()
    c.feed(html)
    return c


def test_metatags_do_publicador_vem_primeiro():
    c = _coleta('''
      <meta property="og:image" content="https://x.com/1.jpg">
      <meta property="og:image" content="https://x.com/2.jpg">
      <img src="https://x.com/logo.png">
    ''')
    assert c.curadas == ["https://x.com/1.jpg", "https://x.com/2.jpg"]


def test_twitter_image_e_link_image_src_contam_como_curadas():
    c = _coleta('''
      <meta name="twitter:image" content="https://x.com/a.jpg">
      <link rel="image_src" href="https://x.com/b.jpg">
    ''')
    assert c.curadas == ["https://x.com/a.jpg", "https://x.com/b.jpg"]


def test_srcset_escolhe_a_maior_variante():
    c = _coleta('<img src="p.jpg" srcset="p-400.jpg 400w, p-1600.jpg 1600w, p-800.jpg 800w">')
    assert c.soltas == ["p-1600.jpg"]


def test_data_uri_e_ignorada():
    c = _coleta('<img src="data:image/png;base64,AAAA"><img src="real.jpg">')
    assert c.soltas == ["real.jpg"]


def test_repetida_entra_uma_vez_so():
    c = _coleta('<img src="a.jpg"><img src="a.jpg">')
    assert c.soltas == ["a.jpg"]


@pytest.mark.parametrize("nome", ["sprite.png", "site-logo.svg", "favicon.ico",
                                  "user-avatar.jpg", "tracking-pixel.gif"])
def test_enfeite_da_pagina_e_descartado(nome):
    assert app._IMG_DECORATIVA.search(nome)


@pytest.mark.parametrize("nome", ["foto-praia.jpg", "IMG_2024.png", "carrossel_3.webp"])
def test_conteudo_de_verdade_nao_e_descartado(nome):
    assert not app._IMG_DECORATIVA.search(nome)


def test_html_quebrado_nao_derruba_o_coletor():
    c = _coleta('<img src="a.jpg"><div><p>sem fechar<img src="b.jpg">')
    assert c.soltas == ["a.jpg", "b.jpg"]


# ── carrossel: um link, vários arquivos ──────────────────────────────────────
def test_link_direto_baixa_um_arquivo_so(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "_baixar_imagem",
                        lambda u, d, on_progress=None: (d + ".jpg", 100))
    r = app._baixar_imagens("https://x.com/foto.jpg", str(tmp_path / "base"))
    assert len(r) == 1


def test_pagina_de_carrossel_baixa_todas_numeradas(monkeypatch, tmp_path):
    def falso(u, destino, on_progress=None):
        if u.endswith("/pagina"):
            raise RuntimeError("O endereço não devolveu uma imagem.")
        return destino + ".jpg", 100

    monkeypatch.setattr(app, "_baixar_imagem", falso)
    monkeypatch.setattr(app, "_urls_de_imagem_da_pagina",
                        lambda u, timeout=20: [f"https://cdn/{i}.jpg" for i in range(3)])
    r = app._baixar_imagens("https://site/pagina", str(tmp_path / "base"))
    assert [os.path.basename(c) for c, _ in r] == ["base_1.jpg", "base_2.jpg", "base_3.jpg"]


def test_uma_foto_ilegivel_nao_derruba_o_resto(monkeypatch, tmp_path):
    def falso(u, destino, on_progress=None):
        if u.endswith("/pagina"):
            raise RuntimeError("O endereço não devolveu uma imagem.")
        if u.endswith("2.jpg"):
            raise RuntimeError("404")
        return destino + ".jpg", 100

    monkeypatch.setattr(app, "_baixar_imagem", falso)
    monkeypatch.setattr(app, "_urls_de_imagem_da_pagina",
                        lambda u, timeout=20: [f"https://cdn/{i}.jpg" for i in range(4)])
    assert len(app._baixar_imagens("https://site/pagina", str(tmp_path / "b"))) == 3


def test_erro_que_nao_e_de_pagina_sobe_intacto(monkeypatch, tmp_path):
    """Timeout de rede não deve virar 'vou tentar ler a página'."""
    def falso(u, destino, on_progress=None):
        raise RuntimeError("Não foi possível baixar: timeout")

    monkeypatch.setattr(app, "_baixar_imagem", falso)
    with pytest.raises(RuntimeError, match="timeout"):
        app._baixar_imagens("https://x.com/a.jpg", str(tmp_path / "b"))


def test_pagina_sem_nenhuma_imagem_util(monkeypatch, tmp_path):
    def falso(u, destino, on_progress=None):
        raise RuntimeError("O endereço não devolveu uma imagem.")

    monkeypatch.setattr(app, "_baixar_imagem", falso)
    monkeypatch.setattr(app, "_urls_de_imagem_da_pagina", lambda u, timeout=20: [])
    with pytest.raises(RuntimeError, match="não devolveu uma imagem"):
        app._baixar_imagens("https://site/pagina", str(tmp_path / "b"))


def test_progresso_vai_de_ponta_a_ponta(monkeypatch, tmp_path):
    """Com 4 fotos, a barra não pode voltar a zero a cada uma."""
    vistos = []

    def falso(u, destino, on_progress=None):
        if u.endswith("/pagina"):
            raise RuntimeError("O endereço não devolveu uma imagem.")
        if on_progress:
            on_progress(100.0)
        return destino + ".jpg", 100

    monkeypatch.setattr(app, "_baixar_imagem", falso)
    monkeypatch.setattr(app, "_urls_de_imagem_da_pagina",
                        lambda u, timeout=20: [f"https://cdn/{i}.jpg" for i in range(4)])
    app._baixar_imagens("https://site/p/pagina", str(tmp_path / "b"),
                        on_progress=vistos.append)
    assert vistos == sorted(vistos), "o progresso não pode retroceder"
    assert vistos[-1] == pytest.approx(100.0)


# ── "descobre sozinho": página de fotos não é erro de download ───────────────
@pytest.mark.parametrize("msg", [
    "ERROR: There is no video in this post",
    "Unsupported URL: https://site/galeria",
    "No video formats found!",
    "Requested format is not available",
])
def test_erro_de_sem_video_vira_tentativa_de_imagem(msg):
    assert app._erro_sugere_imagem(RuntimeError(msg))


@pytest.mark.parametrize("msg", [
    "HTTP Error 403: Forbidden", "Connection timed out",
    "No route to host", "Sign in to confirm you're not a bot",
])
def test_falha_de_rede_continua_sendo_erro(msg):
    assert not app._erro_sugere_imagem(RuntimeError(msg))


# ── medialink: escolha da melhor foto do item ────────────────────────────────
def test_pega_a_maior_variante_da_foto():
    entrada = {"thumbnails": [
        {"url": "p.jpg", "width": 320, "height": 320},
        {"url": "g.jpg", "width": 1440, "height": 1440},
        {"url": "m.jpg", "width": 750, "height": 750},
    ]}
    assert medialink._melhor_imagem(entrada) == "g.jpg"


def test_sem_thumbnails_cai_no_campo_singular():
    assert medialink._melhor_imagem({"thumbnail": "unica.jpg"}) == "unica.jpg"


def test_item_sem_imagem_nenhuma():
    assert medialink._melhor_imagem({}) is None


@pytest.mark.parametrize("url,esperado", [
    ("https://cdn/x.webp", ".webp"),
    ("https://cdn/x.jpg?ig_cache_key=abc", ".jpg"),
    ("https://cdn/x.png", ".png"),
    ("https://cdn/sem-extensao", ".jpg"),
    ("https://cdn/x.php", ".jpg"),
])
def test_extensao_da_foto_vem_da_url_com_padrao_seguro(url, esperado):
    assert medialink._ext_de_imagem(url) == esperado


# ── magic bytes: o CDN do Instagram serve webp ───────────────────────────────
@pytest.mark.parametrize("head,ok", [
    (b"RIFF\x00\x00\x00\x00WEBPVP8 ", True),
    (b"\x00\x00\x00\x20ftypavif\x00\x00\x00\x00", True),
    (b"\x00\x00\x00\x20ftypheic\x00\x00\x00\x00", True),
    (b"GIF89a\x00\x00\x00\x00\x00\x00\x00\x00", True),
    (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x00\x00", True),
    (b"<!DOCTYPE html><html><head>", False),
    (b"{\"error\": \"expired\"}\x00\x00\x00", False),
])
def test_assinatura_de_imagem_aceita_o_que_o_cdn_manda(tmp_path, head, ok):
    alvo = tmp_path / "f"
    alvo.write_bytes(head)
    assert downloader._magic_ok(str(alvo), esperado_video=False) is ok


def test_webp_nao_passa_por_video(tmp_path):
    alvo = tmp_path / "f"
    alvo.write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    assert downloader._magic_ok(str(alvo), esperado_video=True) is False


# ── medialink.download_all: um link, o post inteiro ──────────────────────────
class _YdlFalso:
    """Substitui o yt-dlp: devolve o `info` combinado e finge ter baixado."""

    def __init__(self, info, tmpdir):
        self._info = info
        self._tmp = tmpdir

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        if download:
            for e in (self._info.get("entries") or [self._info]):
                for d in (e.get("requested_downloads") or []):
                    open(d["filepath"], "wb").write(b"\x00" * 4096)
        return self._info


@pytest.fixture
def ydl(monkeypatch, tmp_path):
    """Instala um yt-dlp falso e conta as imagens baixadas do CDN."""
    baixadas = []

    def falso_cdn(url, filepath, timeout=60):
        open(filepath, "wb").write(b"\xff\xd8\xff" + b"\x00" * 2048)
        baixadas.append(url)
        return 2051

    monkeypatch.setattr(medialink, "_download_via_browser",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("plano B não deveria ter sido chamado")))
    monkeypatch.setattr("social.downloader.download_media", falso_cdn)

    def instalar(info):
        monkeypatch.setattr(medialink, "_ydl",
                            lambda opts, cb=None: _YdlFalso(info, str(tmp_path)))
        return baixadas

    instalar.dest = str(tmp_path)
    return instalar


def _video(nome, tmp):
    return {"id": nome, "requested_downloads": [{"filepath": os.path.join(tmp, nome)}]}


def _foto(nome, largura=1440):
    return {"id": nome, "thumbnails": [{"url": f"https://cdn/{nome}.webp",
                                        "width": largura, "height": largura}]}


def test_video_unico_continua_trazendo_um_arquivo(ydl, tmp_path):
    ydl({"title": "Reel", **_video("v.mp4", str(tmp_path))})
    r = medialink.download_all("https://instagram.com/reel/x", dest=str(tmp_path))
    assert len(r["files"]) == 1
    assert r["file"] == r["files"][0], "o campo antigo tem que seguir apontando pro 1º"


def test_post_so_de_foto_agora_baixa(ydl, tmp_path):
    """O yt-dlp não trata foto como formato — sem este caminho, não vinha nada."""
    cdn = ydl({"title": "Foto", **_foto("f")})
    # o id do yt-dlp é o shortcode do post: o link precisa ser do mesmo post
    r = medialink.download_all("https://instagram.com/p/f", dest=str(tmp_path))
    assert len(r["files"]) == 1 and cdn == ["https://cdn/f.webp"]


def test_carrossel_de_fotos_traz_todas(ydl, tmp_path):
    cdn = ydl({"title": "Post", "entries": [_foto(f"f{i}") for i in range(1, 6)]})
    r = medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path))
    assert len(r["files"]) == 5, "carrossel de 5 fotos tem que virar 5 arquivos"
    assert len(cdn) == 5


def test_carrossel_misto_de_video_e_foto(ydl, tmp_path):
    ydl({"title": "Misto", "entries": [
        _video("a.mp4", str(tmp_path)), _foto("b"), _video("c.mp4", str(tmp_path))]})
    r = medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path))
    assert len(r["files"]) == 3
    assert [os.path.splitext(f)[1] for f in r["files"]] == [".mp4", ".webp", ".mp4"]


def test_ordem_do_carrossel_e_preservada(ydl, tmp_path):
    ydl({"entries": [_foto(f"f{i}") for i in range(1, 5)]})
    r = medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path))
    assert [os.path.basename(f)[0] for f in r["files"]] == ["1", "2", "3", "4"]


def test_playlist_fica_ligada(monkeypatch, tmp_path):
    """`noplaylist: True` era o motivo de o carrossel vir cortado no 1º item."""
    visto = {}

    def espiao(opts, cb=None):
        visto.update(opts)
        return _YdlFalso({"entries": [_foto("f1")]}, str(tmp_path))

    monkeypatch.setattr(medialink, "_ydl", espiao)
    monkeypatch.setattr("social.downloader.download_media",
                        lambda u, p, timeout=60: open(p, "wb").write(b"x") or 1)
    medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path))
    assert visto["noplaylist"] is False
    assert visto["ignore_no_formats_error"] is True


def test_foto_ilegivel_nao_derruba_o_carrossel(monkeypatch, ydl, tmp_path):
    ydl({"entries": [_foto("ok1"), _foto("ruim"), _foto("ok2")]})

    def as_vezes(url, filepath, timeout=60):
        if "ruim" in url:
            raise RuntimeError("link expirado")
        open(filepath, "wb").write(b"\xff\xd8\xff" + b"\x00" * 2048)
        return 2051

    monkeypatch.setattr("social.downloader.download_media", as_vezes)
    r = medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path))
    assert len(r["files"]) == 2


def test_so_audio_ignora_as_fotos(ydl, tmp_path):
    cdn = ydl({"entries": [_video("a.mp3", str(tmp_path)), _foto("b"), _foto("c")]})
    r = medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path),
                               audio_only=True)
    assert len(r["files"]) == 1 and cdn == [], "foto não tem áudio para extrair"


def test_so_audio_sem_nenhum_video_avisa(monkeypatch, tmp_path):
    monkeypatch.setattr(medialink, "_ydl",
                        lambda o, c=None: _YdlFalso({"entries": [_foto("f")]}, str(tmp_path)))
    with pytest.raises(RuntimeError, match="áudio"):
        medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path),
                               audio_only=True)


def test_sem_nada_cai_no_navegador_logado(monkeypatch, tmp_path):
    monkeypatch.setattr(medialink, "_ydl",
                        lambda o, c=None: _YdlFalso({"entries": []}, str(tmp_path)))
    monkeypatch.setattr(medialink, "_download_via_browser",
                        lambda u, d, p=None: {"dest": d, "file": "/x/plano-b.mp4",
                                              "title": "via navegador"})
    r = medialink.download_all("https://instagram.com/p/x", dest=str(tmp_path))
    assert r["files"] == ["/x/plano-b.mp4"]


# ── front: o texto tem que contar o que o sistema passou a fazer ─────────────
def _app_js():
    from _front import ler_js
    return ler_js()


def test_dica_de_imagem_menciona_carrossel():
    """A dica antiga mandava colar só o link do arquivo — não é mais verdade."""
    js = _app_js()
    assert "carrossel" in js
    assert "Clique com o botão direito na imagem" not in js
