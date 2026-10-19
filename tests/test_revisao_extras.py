"""Revisão do Download Avançado: o que é marcado tem que vir, ficar junto e
poder ser visto e baixado.

Três defeitos que a revisão encontrou:
  1. No modo Automático — o PADRÃO da tela — o toggle de legendas ficava
     desabilitado, então a opção não podia sequer ser marcada.
  2. "Baixar playlist inteira" criava N itens soltos na Biblioteca, a mesma
     bagunça do carrossel.
  3. Os textos prometiam apenas "embutido no arquivo", quando os extras agora
     também ficam como arquivo visível.
"""
import importlib.util
import inspect
import os
import sys
import types

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location(
    "wa_revisao", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

import asyncio


def _ler(nome):
    with open(os.path.join(_ROOT, nome), encoding="utf-8") as fh:
        return fh.read()


# ── 1. a opção precisa ser marcável ─────────────────────────────────────────
def test_legendas_podem_ser_marcadas_no_modo_automatico():
    js = __import__("_front").ler_js()
    assert "const podeLegenda = (type === 'video' || ehAuto);" in js
    assert "subsToggle.disabled = type !== 'video';" not in js, \
        "o modo Automático é o padrão da tela — travar ali é travar sempre"


def test_legenda_continua_bloqueada_em_audio_e_imagem():
    assert "'Só disponível para vídeo'" in _corpo("setAdvType")


# ── 2. playlist inteira fica junta ──────────────────────────────────────────
@pytest.fixture
def avancado(monkeypatch):
    """Captura o que cada download recebeu, sem disparar nada."""
    recebidos = []

    def kickoff(u, media_type, quality, **kw):
        recebidos.append((u, kw))
        return {"task_id": f"t{len(recebidos)}"}

    monkeypatch.setattr(app, "_kickoff_download_only", kickoff)
    monkeypatch.setattr(app, "_validate_media_url", lambda u: u)
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: app.VIS_PRIVATE)
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    return recebidos


def _pedir(**kw):
    campos = dict(request=None, url="", urls="", media_type="auto", quality="best",
                  playlist="false", subtitles="false", sub_langs="pt,en",
                  auto_subs="false", thumbnail="false", metadata="false",
                  audio_lang="", container="auto", audio_format="auto")
    campos.update(kw)
    return asyncio.run(app.api_download_advanced(**campos))


def test_playlist_expandida_vira_um_grupo(avancado, monkeypatch):
    monkeypatch.setattr(app, "_resolve_playlist_urls",
                        lambda s: ([f"https://v/{i}" for i in range(4)], "Curso de Python"))
    _pedir(url="https://youtube.com/playlist?list=X", playlist="true")
    grupos = {kw.get("group") for _, kw in avancado}
    assert len(grupos) == 1 and None not in grupos, "os 4 vídeos são um pedido só"
    assert {kw["group_name"] for _, kw in avancado} == {"Curso de Python"}
    assert [kw["group_index"] for _, kw in avancado] == [1, 2, 3, 4]


def test_duas_playlists_nao_se_misturam(avancado, monkeypatch):
    chamadas = {"n": 0}

    def resolver(seed):
        chamadas["n"] += 1
        n = chamadas["n"]
        return ([f"https://{n}/a", f"https://{n}/b"], f"Lista {n}")

    monkeypatch.setattr(app, "_resolve_playlist_urls", resolver)
    _pedir(urls="https://p/1\nhttps://p/2", playlist="true")
    assert len({kw["group"] for _, kw in avancado}) == 2


def test_link_unico_nao_vira_grupo(avancado, monkeypatch):
    """Grupo de um item só é linha-mestre para nada."""
    monkeypatch.setattr(app, "_resolve_playlist_urls", lambda s: ([s], None))
    _pedir(url="https://youtu.be/abc", playlist="true")
    assert avancado[0][1].get("group") is None


def test_sem_playlist_nao_agrupa(avancado):
    _pedir(urls="https://a/1\nhttps://a/2", playlist="false")
    assert all(kw.get("group") is None for _, kw in avancado)


def test_playlist_que_falha_ao_expandir_ainda_baixa(avancado, monkeypatch):
    def explode(s):
        raise RuntimeError("extractor fora do ar")

    monkeypatch.setattr(app, "_resolve_playlist_urls", explode)
    r = _pedir(url="https://youtube.com/playlist?list=X", playlist="true")
    assert r["submitted"] == 1


# ── o grupo tem que chegar até o catálogo ───────────────────────────────────
@pytest.mark.parametrize("worker", ["_run_download_only", "_run_social_download_only"])
def test_workers_aceitam_o_vinculo(worker):
    p = inspect.signature(getattr(app, worker)).parameters
    assert {"group", "group_name", "group_index"} <= set(p)


def test_carrossel_ganha_do_grupo_da_playlist():
    """Um post com 8 fotos dentro de uma playlist agrupa pelo post, que é mais
    específico — não pelos 30 vídeos da lista."""
    fonte = inspect.getsource(app._run_social_download_only)
    # Retry de UM item (`so_item`) mantém o grupo que o item já tinha.
    assert "novo_grupo = len(origens) > 1 and so_item is None" in fonte
    assert "group=(base if novo_grupo else group)" in fonte


def test_kickoff_social_repassa_o_vinculo():
    fonte = inspect.getsource(app._kickoff_download_only)
    assert '"group": advanced.get("group")' in fonte


# ── 3. os textos precisam descrever o que acontece ──────────────────────────
def test_textos_nao_prometem_apenas_embutido():
    html = __import__("_front").ler_html()
    assert "Embutidas no arquivo (.srt) — quando o vídeo tiver" not in html
    assert "Embutida como capa (thumbnail/cover art) do arquivo" not in html
    assert "Descrição, capítulos e tags embutidos no arquivo" not in html


@pytest.mark.parametrize("trecho", [
    "salvas como .srt ao lado dele",
    "salvos em .json para consulta",
    "fica salva como imagem, visível na Biblioteca",
])
def test_texto_novo_conta_onde_o_arquivo_fica(trecho):
    assert trecho in __import__("_front").ler_html()


# ── ver dentro do sistema, não só baixar ────────────────────────────────────
def test_modal_de_visualizacao_existe():
    assert 'id="extra-preview-overlay"' in __import__("_front").ler_html()


def test_modal_fica_fora_da_area_que_o_focus_trap_inertiza():
    """Já aconteceu: modal dentro do .app-shell tem todos os botões mortos."""
    html = __import__("_front").render("biblioteca")
    assert html.index("</div><!-- /.app-shell -->") < html.index('id="extra-preview-overlay"')


def _corpo(nome):
    """Recorta só o corpo da função, contando chaves — janelas de N caracteres
    invadem a função seguinte e o teste passa a medir a vizinha."""
    js = __import__("_front").ler_js()
    ini = js.index(f"function {nome}(")
    nivel, i = 0, js.index("{", ini)
    for i in range(i, len(js)):
        if js[i] == "{":
            nivel += 1
        elif js[i] == "}":
            nivel -= 1
            if nivel == 0:
                return js[ini:i + 1]
    raise AssertionError(f"não achei o fim de {nome}()")


def test_chip_abre_a_visualizacao_e_nao_baixa_direto():
    corpo = _corpo("_chipsDeExtras")
    assert "verExtra(" in corpo
    assert "baixarExtra(" not in corpo, "o chip abre; baixar fica dentro do modal"


def test_capa_e_mostrada_como_imagem_e_texto_como_texto():
    corpo = _corpo("verExtra")
    assert "preview-capa" in corpo and "preview-texto" in corpo


def test_json_e_identado_para_leitura():
    assert "JSON.stringify(JSON.parse(texto), null, 2)" in _corpo("verExtra")


def test_baixar_continua_disponivel_dentro_do_modal():
    assert "Baixar para o PC" in _corpo("verExtra")


def test_sem_o_modal_o_clique_ainda_baixa():
    """HTML em cache não pode transformar o chip num botão morto."""
    assert "baixarExtra(file, kind);" in _corpo("verExtra")
