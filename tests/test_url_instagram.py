"""Link do Instagram com o autor no meio.

O Instagram monta o endereço do post como /<usuario>/reel/<code>/, mas o
extractor do yt-dlp foi escrito para o formato canônico /reel/<code>/. Reduzir
ao canônico antes de entregar tira uma variável do caminho — o código do post
é o mesmo, então o destino não muda.
"""
import os
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from social.medialink import normalizar_url as norm


# Os links exatos que o usuário tentou baixar.
@pytest.mark.parametrize("usuario,code", [
    ("deiwidoliveirapro", "Db6my3lv6Hi"), ("roihuntersoficial", "DbwNpobAYoD"),
    ("umcloserdasilva", "Db8iqJpxgZd"), ("soudanielanjos", "Db6aGG_J7HF"),
    ("jordanstupar", "Db3Qg06xWuQ"), ("raphaelcostaoficial", "DbwPx2wJPjT"),
    ("osamuellacerda", "Dbs7HpERp9-"), ("ivan.kondo", "Db6nhSnPbHM"),
    ("pedromeloven", "DY77vIAp11E"), ("ativodigitalbrazil", "Db1YoyDTtWu"),
    ("oeuvencedor", "DbuStkCRnLE"), ("aquieofrotta", "Db3ztdKSo4B"),
    ("daniel.abrucezzi", "Db8vvdRpE0Q"),
])
def test_reel_com_autor_vira_canonico(usuario, code):
    assert norm(f"https://www.instagram.com/{usuario}/reel/{code}/") == \
        f"https://www.instagram.com/reel/{code}/"


def test_ponto_no_nome_de_usuario_nao_atrapalha():
    """ivan.kondo e daniel.abrucezzi têm ponto — um regex frouxo pararia ali."""
    assert norm("https://www.instagram.com/ivan.kondo/reel/Db6nhSnPbHM/") == \
        "https://www.instagram.com/reel/Db6nhSnPbHM/"


def test_hifen_no_code_e_preservado():
    """Dbs7HpERp9- termina em hífen; cortar o code quebra o link."""
    assert norm("https://www.instagram.com/osamuellacerda/reel/Dbs7HpERp9-/") == \
        "https://www.instagram.com/reel/Dbs7HpERp9-/"


@pytest.mark.parametrize("tipo,esperado", [
    ("reel", "reel"), ("reels", "reel"), ("p", "p"), ("tv", "tv")])
def test_cada_tipo_de_post(tipo, esperado):
    assert norm(f"https://www.instagram.com/alguem/{tipo}/ABC/") == \
        f"https://www.instagram.com/{esperado}/ABC/"


def test_link_ja_canonico_nao_muda():
    u = "https://www.instagram.com/reel/Db6my3lv6Hi/"
    assert norm(u) == u


def test_sem_www_tambem_funciona():
    assert norm("https://instagram.com/alguem/reel/ABC/") == \
        "https://instagram.com/reel/ABC/"


def test_query_string_e_descartada():
    """?igsh=... é rastreamento de compartilhamento, não parte do endereço."""
    assert norm("https://www.instagram.com/alguem/reel/ABC/?igsh=xyz123") == \
        "https://www.instagram.com/reel/ABC/"


@pytest.mark.parametrize("url", [
    "https://www.tiktok.com/@alguem/video/12345",
    "https://youtube.com/watch?v=abc",
    "https://www.instagram.com/alguem/",          # perfil, não post
    "https://www.instagram.com/stories/alguem/1", # story tem rota própria
])
def test_o_que_nao_e_post_do_instagram_passa_intacto(url):
    assert norm(url) == url


@pytest.mark.parametrize("entrada", ["", None, "   ", "não é url"])
def test_entrada_estranha_nao_quebra(entrada):
    assert norm(entrada) == entrada


def test_espaco_em_volta_e_aparado():
    assert norm("  https://www.instagram.com/alguem/reel/ABC/  ") == \
        "https://www.instagram.com/reel/ABC/"


def test_os_dois_caminhos_de_download_normalizam():
    """Normalizar só em download_all deixaria o outro caminho com o bug.

    A limpeza do endereço acontece junto com a expansão de atalho do Facebook,
    numa linha só — as duas tratam a mesma coisa: pôr o link no formato que o
    extractor entende antes de entregar."""
    with open(os.path.join(_ROOT, "social", "medialink.py"), encoding="utf-8") as fh:
        fonte = fh.read()
    assert fonte.count("url = normalizar_url(expandir_atalho(url))") == 2
