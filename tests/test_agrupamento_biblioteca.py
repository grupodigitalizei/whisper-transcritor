"""Biblioteca: os arquivos de um mesmo post ficam juntos, não soltos na tabela.

Um carrossel é UM download que rende N arquivos. Antes do agrupamento, um post
de 8 fotos virava 8 linhas sem nada dizendo que pertencem juntas.

A lógica de agrupar vive no app.js, então os testes rodam as funções de lá no
node — não uma cópia em Python, que sairia de sincronia sem ninguém notar.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_APP_JS = os.path.join(_ROOT, "static", "app.js")

pytestmark = pytest.mark.skipif(shutil.which("node") is None,
                                reason="node não instalado")


def _extrair(nome):
    """Recorta uma função do app.js contando chaves a partir da declaração."""
    with open(_APP_JS, encoding="utf-8") as fh:
        fonte = fh.read()
    ini = fonte.index(f"function {nome}(")
    nivel, i = 0, fonte.index("{", ini)
    for i in range(i, len(fonte)):
        if fonte[i] == "{":
            nivel += 1
        elif fonte[i] == "}":
            nivel -= 1
            if nivel == 0:
                return fonte[ini:i + 1]
    raise AssertionError(f"não achei o fim de {nome}()")


def _rodar(js, entrada):
    """Executa o JS extraído com `dados` em escopo e devolve o que ele imprime."""
    script = (_extrair("_agruparMedia") + "\n" + _extrair("_statusDoGrupo") + "\n"
              + f"const dados = {json.dumps(entrada)};\n"
              + f"console.log(JSON.stringify({js}));")
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _item(file, **extra):
    base = {"id": file, "file": file, "name": file, "status": "done",
            "type": "image", "size_bytes": 100, "date": "01 de jan. de 2026"}
    base.update(extra)
    return base


def _forma(resultado):
    """['solo:a.jpg', 'grupo:post1(3)'] — o que a tabela vai desenhar."""
    saida = []
    for g in resultado:
        if g.get("solo"):
            saida.append("solo:" + g["solo"]["file"])
        else:
            saida.append(f"grupo:{g['id']}({len(g['itens'])})")
    return saida


# ── agrupamento ──────────────────────────────────────────────────────────────
def test_arquivo_avulso_continua_como_linha_comum():
    r = _rodar("_agruparMedia(dados)", [_item("a.mp4"), _item("b.jpg")])
    assert _forma(r) == ["solo:a.mp4", "solo:b.jpg"]


def test_carrossel_vira_um_item_so():
    dados = [_item(f"p_{i}.jpg", group="post1", group_index=i) for i in (1, 2, 3)]
    assert _forma(_rodar("_agruparMedia(dados)", dados)) == ["grupo:post1(3)"]


def test_grupo_com_um_item_so_nao_ganha_linha_mestre():
    """Excluíram 7 das 8 fotos: sobrar uma linha-mestre para 1 item é ruído."""
    dados = [_item("p_1.jpg", group="post1", group_index=1)]
    assert _forma(_rodar("_agruparMedia(dados)", dados)) == ["solo:p_1.jpg"]


def test_posts_diferentes_nao_se_misturam():
    dados = [_item("a1.jpg", group="A", group_index=1),
             _item("b1.jpg", group="B", group_index=1),
             _item("a2.jpg", group="A", group_index=2),
             _item("b2.jpg", group="B", group_index=2)]
    assert _forma(_rodar("_agruparMedia(dados)", dados)) == ["grupo:A(2)", "grupo:B(2)"]


def test_grupo_entra_na_posicao_do_seu_primeiro_arquivo():
    """A ordem da tabela é por data; o grupo não pode saltar para o topo."""
    dados = [_item("novo.mp4"),
             _item("a1.jpg", group="A", group_index=1),
             _item("velho.mp4"),
             _item("a2.jpg", group="A", group_index=2)]
    assert _forma(_rodar("_agruparMedia(dados)", dados)) == [
        "solo:novo.mp4", "grupo:A(2)", "solo:velho.mp4"]


def test_itens_saem_na_ordem_do_carrossel():
    dados = [_item("p_3.jpg", group="A", group_index=3),
             _item("p_1.jpg", group="A", group_index=1),
             _item("p_2.jpg", group="A", group_index=2)]
    r = _rodar("_agruparMedia(dados)", dados)
    assert [i["file"] for i in r[0]["itens"]] == ["p_1.jpg", "p_2.jpg", "p_3.jpg"]


def test_nome_do_grupo_vem_do_post_nao_do_arquivo():
    dados = [_item("p_1.jpg", group="A", group_index=1, group_name="Post de férias"),
             _item("p_2.jpg", group="A", group_index=2, group_name="Post de férias")]
    assert _rodar("_agruparMedia(dados)", dados)[0]["nome"] == "Post de férias"


def test_lista_vazia_nao_quebra():
    assert _rodar("_agruparMedia(dados)", []) == []


# ── status do grupo ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("estados,esperado", [
    (["done", "done", "done"], "done"),
    (["done", "error"], "error"),
    (["done", "processing"], "processing"),
    (["processing", "error"], "error"),
    (["done", "queued"], "queued"),
    (["done", "paused"], "paused"),
    (["queued", "processing"], "processing"),
])
def test_o_pior_estado_manda(estados, esperado):
    """Um carrossel com um item em erro não pode aparecer como concluído."""
    itens = [{"status": s} for s in estados]
    assert _rodar("_statusDoGrupo(dados)", itens) == esperado


# ── backend: o vínculo é gravado e não se perde ──────────────────────────────
import importlib.util
import types

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location(
    "wa_grupo", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


@pytest.fixture
def catalogo(tmp_path, monkeypatch):
    up = tmp_path / "up"
    up.mkdir()
    monkeypatch.setattr(app, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(app, "MEDIA_FILE", str(tmp_path / "media.json"))
    monkeypatch.setattr(app, "_pending_visibility", lambda f: app.VIS_PRIVATE)
    return up


def _entrada(file):
    return next(m for m in app._load_media() if m["file"] == file)


def test_arquivo_avulso_nao_ganha_campo_de_grupo(catalogo):
    app._save_media("solo.mp4", "Solo")
    assert "group" not in _entrada("solo.mp4")


def test_grupo_e_gravado(catalogo):
    app._save_media("p_1.jpg", "Foto 1", group="post1", group_name="Post", group_index=1)
    e = _entrada("p_1.jpg")
    assert (e["group"], e["group_name"], e["group_index"]) == ("post1", "Post", 1)


def test_regravar_nao_apaga_o_grupo(catalogo):
    """_run_transcription salva a mesma mídia de novo, sem saber do grupo."""
    app._save_media("p_1.jpg", "Foto 1", group="post1", group_name="Post", group_index=1)
    app._save_media("p_1.jpg", "Foto 1", status="done")
    e = _entrada("p_1.jpg")
    assert e["group"] == "post1" and e["group_index"] == 1


def test_api_entrega_o_grupo_para_a_tela(catalogo):
    """De nada adianta gravar se o /api/media-history não repassa."""
    (catalogo / "p_1.jpg").write_bytes(b"x")
    app._save_media("p_1.jpg", "Foto 1", group="post1", group_name="Post", group_index=1)
    entrada = dict(_entrada("p_1.jpg"))
    assert {"group", "group_name", "group_index"} <= set(entrada)
