"""Download do Facebook.

Três coisas conspiravam contra:
  1. Os atalhos que o app do Facebook gera (/share/v/, /share/r/, fb.watch)
     não têm extractor no yt-dlp — caem no genérico, que não extrai vídeo do
     Facebook. O endereço real está do outro lado do redirecionamento.
  2. O yt-dlp perdeu o suporte a login do Facebook em dez/2025 (o extractor
     removeu por estar quebrado), então conteúdo que exige sessão só sai pelo
     navegador logado.
  3. E esse plano B só sabia procurar o campo do Instagram ('video_versions'),
     então no Facebook nunca achava nada.
"""
import os
import re
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from social import intercept, medialink


# ── 1. atalhos do Facebook ──────────────────────────────────────────────────
@pytest.mark.parametrize("url", [
    "https://www.facebook.com/share/v/AbCdEf123/",
    "https://www.facebook.com/share/r/AbCdEf123/",
    "https://fb.watch/abcXYZ/",
    "https://m.facebook.com/share/v/AbCdEf123/",
])
def test_reconhece_o_que_e_atalho(url):
    assert medialink._FB_ATALHO.match(url)


@pytest.mark.parametrize("url", [
    "https://www.facebook.com/reel/1234567890",
    "https://www.facebook.com/watch/?v=1234567890",
    "https://www.facebook.com/pagina/videos/123/",
    "https://www.instagram.com/reel/ABC/",
    "https://youtube.com/watch?v=x",
])
def test_o_que_nao_e_atalho_passa_sem_tocar_na_rede(url):
    """Se tentasse expandir tudo, cada download pagaria um HEAD à toa."""
    assert medialink.expandir_atalho(url) == url


def test_atalho_expandido_vira_o_endereco_real(monkeypatch):
    class Resp:
        url = "https://www.facebook.com/reel/9876543210/"

    monkeypatch.setattr("requests.head", lambda *a, **k: Resp())
    assert medialink.expandir_atalho("https://fb.watch/abcXYZ/") == \
        "https://www.facebook.com/reel/9876543210/"


def test_redirecionamento_para_fora_do_facebook_e_recusado(monkeypatch):
    """Um atalho que aponta para outro domínio não é o vídeo pedido."""
    class Resp:
        url = "https://sitequalquer.com/qualquer-coisa"

    monkeypatch.setattr("requests.head", lambda *a, **k: Resp())
    original = "https://fb.watch/abcXYZ/"
    assert medialink.expandir_atalho(original) == original


def test_rede_fora_do_ar_devolve_o_link_como_veio(monkeypatch):
    def explode(*a, **k):
        raise OSError("sem rede")

    monkeypatch.setattr("requests.head", explode)
    u = "https://fb.watch/abcXYZ/"
    assert medialink.expandir_atalho(u) == u


def test_subdominio_do_facebook_e_aceito(monkeypatch):
    class Resp:
        url = "https://web.facebook.com/reel/123/"

    monkeypatch.setattr("requests.head", lambda *a, **k: Resp())
    assert medialink.expandir_atalho("https://fb.watch/x/") == \
        "https://web.facebook.com/reel/123/"


def test_os_dois_caminhos_de_download_expandem():
    """Expandir só num deles deixaria o outro com o bug."""
    with open(os.path.join(_ROOT, "social", "medialink.py"), encoding="utf-8") as fh:
        fonte = fh.read()
    assert fonte.count("normalizar_url(expandir_atalho(url))") == 2


# ── 3. o plano B do navegador precisa achar vídeo do Facebook ───────────────
def _marcas_do_hook():
    """As strings que o hook usa para decidir se guarda uma resposta."""
    trecho = intercept.RESOLVE_TEMPLATE.split("const MARCAS")[1].split("];")[0]
    return re.findall(r"'([^']+)'", trecho)


@pytest.mark.parametrize("campo", [
    "playable_url_quality_hd",   # Facebook, HD
    "browser_native_hd_url",     # Facebook, HD
    "playable_url",              # Facebook, SD
    "browser_native_sd_url",     # Facebook, SD
    "video_versions",            # Instagram — não pode ter sumido
])
def test_o_hook_guardaria_a_resposta_com_esse_campo(campo):
    """Reproduz o `MARCAS.some(m => corpo.indexOf(m) !== -1)` do navegador:
    o que importa é a resposta ser guardada, não a marca ser literal — o hook
    casa `playable_url` dentro de `playable_url_quality_hd`."""
    corpo = '{"%s": "https://video.xx.fbcdn.net/v/abc.mp4"}' % campo
    assert any(m in corpo for m in _marcas_do_hook())


def test_resposta_sem_video_nenhum_nao_e_guardada():
    """Guardar tudo encheria a memória da aba com JSON inútil."""
    corpo = '{"comentarios": [{"texto": "muito bom"}], "likes": 42}'
    assert not any(m in corpo for m in _marcas_do_hook())


@pytest.mark.parametrize("campo", [
    "video_versions", "playable_url_quality_hd", "browser_native_hd_url",
    "playable_url", "browser_native_sd_url",
])
def test_o_extrator_procura_o_campo_de_cada_rede(campo):
    assert campo in intercept.RESOLVE_TEMPLATE


def test_hd_e_procurado_antes_de_sd():
    """A ordem dos padrões É a ordem de preferência."""
    t = intercept.RESOLVE_TEMPLATE
    assert t.index("playable_url_quality_hd") < t.index('/"playable_url":')
    assert t.index("browser_native_hd_url") < t.index("browser_native_sd_url")


def test_o_html_da_pagina_tambem_e_varrido():
    """Vídeo aberto direto pela URL não dispara chamada de API nenhuma — o
    JSON vem embutido em <script> na própria página."""
    assert "document.documentElement.innerHTML" in intercept.RESOLVE_TEMPLATE


def test_a_url_alvo_continua_entrando_como_json():
    """O link é do usuário; interpolar cru aqui seria injeção de JS."""
    import inspect
    fonte = inspect.getsource(intercept.resolve_media)
    assert "json.dumps(url)" in fonte


# ── o CDN do Facebook precisa estar liberado para o download ────────────────
def test_cdn_do_facebook_e_aceito():
    from social import downloader
    assert any("fbcdn.net" in s for s in downloader.CDN_SUFFIXES)


@pytest.mark.parametrize("host", [
    "video.xx.fbcdn.net", "scontent-gru1-1.xx.fbcdn.net", "scontent.fbcdn.net"])
def test_hosts_reais_do_cdn_passam(host):
    from social import downloader
    assert downloader._host_ok(f"https://{host}/v/algum-video.mp4")


def test_host_parecido_mas_falso_e_barrado():
    """fbcdn.net.sitemalicioso.com termina com o sufixo se a checagem for ingênua."""
    from social import downloader
    assert not downloader._host_ok("https://fbcdn.net.sitemalicioso.com/x.mp4")
