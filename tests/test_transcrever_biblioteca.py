"""Transcrever vídeos que já estão na Biblioteca, sem baixar de novo.

Antes desta rota, gerar a transcrição de um arquivo já baixado só era possível
refazendo o download (/api/retry) — o que falha quando a URL de origem morreu.
"""
import asyncio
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
    "wa_biblioteca", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

from fastapi import HTTPException


def _post(**campos):
    """Chama a rota direto. O repo não tem httpx, então nada de TestClient."""
    campos.setdefault("model", "turbo")
    campos.setdefault("language", "pt")
    campos.setdefault("task", "transcribe")
    campos.setdefault("filter_fillers", "false")
    campos.setdefault("folder", "")
    return asyncio.run(app.api_transcribe_existing(request=None, **campos))


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    """App isolado: disco temporário, sem login e sem Whisper de verdade."""
    up = tmp_path / "uploads"
    up.mkdir()
    monkeypatch.setattr(app, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(app, "_tasks", {})
    monkeypatch.setattr(app, "_require_file_access", lambda f, r: None)
    # a rota confere a lista em lote (revisão volta 6): o mesmo "deixa passar" para ela
    monkeypatch.setattr(app, "_acesso_em_lote", lambda r: (lambda nome: None))
    monkeypatch.setattr(app, "_is_admin", lambda r: False)
    monkeypatch.setattr(app, "_save_to_history", lambda *a, **k: None)
    monkeypatch.setattr(app, "_save_media", lambda *a, **k: None)
    monkeypatch.setattr(app, "_ensure_folder_tree", lambda f: None)
    monkeypatch.setattr(app, "_original_media_name_for", lambda f: None)

    disparados = []

    class ThreadFalsa:
        def __init__(self, target=None, args=(), daemon=None):
            self.args = args

        def start(self):
            disparados.append(self.args)

    monkeypatch.setattr(app.threading, "Thread", ThreadFalsa)

    class Ambiente:
        pass

    amb = Ambiente()
    amb.uploads = up
    amb.disparados = disparados
    return amb


def _cria(cliente, nome, conteudo=b"x"):
    (cliente.uploads / nome).write_bytes(conteudo)
    return nome


def test_dispara_transcricao_de_video_no_disco(cliente):
    _cria(cliente, "abc_aula.mp4")
    corpo = _post(files="abc_aula.mp4")
    assert corpo["count"] == 1
    assert corpo["iniciados"][0]["file"] == "abc_aula.mp4"
    assert len(cliente.disparados) == 1, "a thread do Whisper deveria ter começado"


def test_transcreve_varios_de_uma_vez(cliente):
    for n in ("a_1.mp4", "b_2.mp3", "c_3.wav"):
        _cria(cliente, n)
    assert _post(files="a_1.mp4\nb_2.mp3\nc_3.wav")["count"] == 3
    assert len(cliente.disparados) == 3


def test_nome_com_virgula_nao_e_quebrado(cliente):
    """Por isso a lista vem separada por \\n e não por vírgula."""
    _cria(cliente, "aula, parte 1.mp4")
    assert _post(files="aula, parte 1.mp4")["count"] == 1


def test_imagem_e_ignorada(cliente):
    _cria(cliente, "foto.jpg")
    _cria(cliente, "aula.mp4")
    corpo = _post(files="foto.jpg\naula.mp4")
    assert corpo["count"] == 1
    assert corpo["ignorados"][0]["file"] == "foto.jpg"


def test_arquivo_sumido_do_disco_e_ignorado(cliente):
    _cria(cliente, "existe.mp4")
    corpo = _post(files="existe.mp4\nsumiu.mp4")
    assert corpo["count"] == 1
    assert "não está mais no disco" in corpo["ignorados"][0]["motivo"]


def test_arquivo_ja_em_processamento_nao_duplica(cliente):
    """Duas transcrições do mesmo arquivo gravariam por cima uma da outra."""
    _cria(cliente, "aula.mp4")
    app._set_task("t-existente", status="processing", filename="aula.mp4")
    with pytest.raises(HTTPException) as e:
        _post(files="aula.mp4")
    assert e.value.status_code == 400
    assert cliente.disparados == []


def test_nada_valido_devolve_400_com_o_motivo(cliente):
    _cria(cliente, "foto.png")
    with pytest.raises(HTTPException) as e:
        _post(files="foto.png")
    assert e.value.status_code == 400
    assert "não é áudio nem vídeo" in e.value.detail


def test_lista_vazia_e_recusada(cliente):
    with pytest.raises(HTTPException) as e:
        _post(files="   \n  ")
    assert e.value.status_code == 400


def test_modelo_invalido_e_recusado(cliente):
    _cria(cliente, "aula.mp4")
    with pytest.raises(HTTPException) as e:
        _post(files="aula.mp4", model="gpt-9")
    assert e.value.status_code == 400
    assert cliente.disparados == []


def test_teto_de_itens_por_lote(cliente):
    lista = "\n".join(f"v{i}.mp4" for i in range(app._BATCH_MAX_ITEMS + 1))
    with pytest.raises(HTTPException) as e:
        _post(files=lista)
    assert e.value.status_code == 400


def test_travessia_de_diretorio_nao_escapa_da_pasta(cliente):
    with pytest.raises(HTTPException) as e:
        _post(files="../../etc/passwd")
    assert e.value.status_code in (400, 404)
    assert cliente.disparados == []


def test_sem_permissao_no_arquivo_nao_transcreve(cliente, monkeypatch):
    """Funcionário não pode transcrever mídia privada de outro."""
    _cria(cliente, "privado.mp4")

    def nega(f, r):
        raise HTTPException(403, "sem acesso")

    monkeypatch.setattr(app, "_require_file_access", nega)
    monkeypatch.setattr(app, "_acesso_em_lote", lambda r: (lambda nome: nega(nome, r)))
    with pytest.raises(HTTPException) as e:
        _post(files="privado.mp4")
    assert e.value.status_code == 403
    assert cliente.disparados == []


def test_arquivo_repetido_no_pedido_transcreve_uma_vez(cliente):
    """Revisão volta 7: o mesmo nome repetido disparava várias transcrições."""
    _cria(cliente, "aula.mp4")
    corpo = _post(files="aula.mp4\naula.mp4\naula.mp4")
    assert corpo["count"] == 1 and len(cliente.disparados) == 1


def test_segundo_pedido_do_mesmo_arquivo_ve_a_tarefa_na_fila(cliente):
    """Revisão volta 8: a tarefa só aparecia quando a thread ganhava vaga; dois pedidos
    seguidos transcreviam o mesmo arquivo duas vezes e nada contava no teto de tarefas."""
    _cria(cliente, "aula.mp4")
    assert _post(files="aula.mp4")["count"] == 1
    assert app._open_task_count() == 1
    with pytest.raises(HTTPException) as e:
        _post(files="aula.mp4")
    assert "já está sendo processado" in e.value.detail
    assert len(cliente.disparados) == 1


def test_parametros_chegam_na_thread(cliente):
    """Modelo, idioma, tarefa e filtro de vícios têm que passar adiante."""
    _cria(cliente, "aula.mp4")
    _post(files="aula.mp4", model="large-v3", language="en",
          task="translate", filter_fillers="true")
    args = cliente.disparados[0]
    assert args[3] == "large-v3" and args[4] == "en"
    assert args[5] == "translate" and args[6] is True


# ── frontend: os botões existem e chamam as funções certas ───────────────────
def _ler(nome):
    with open(os.path.join(_ROOT, nome), encoding="utf-8") as fh:
        return fh.read()


def test_botoes_estao_na_barra_de_selecao():
    html = __import__("_front").ler_html()
    barra = html.split('id="media-bulk-bar"')[1].split("</div>\n    </div>")[0]
    assert "transcribeSelectedMedia()" in barra
    assert "moveSelectedMediaToFolder()" in barra


@pytest.mark.parametrize("fn", [
    "function transcribeSelectedMedia", "function moveSelectedMediaToFolder",
    "function transcribeOneMedia", "function moveOneMediaToFolder"])
def test_funcoes_do_front_existem(fn):
    assert fn in __import__("_front").ler_js().replace("async function", "function")
