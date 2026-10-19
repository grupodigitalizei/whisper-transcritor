"""APIs da base de conhecimento (/api/kb/*) e o gancho pós-transcrição.

O repo não tem httpx, então as rotas são chamadas direto, com um Request falso
que só carrega o papel (como o middleware de autenticação faria).
"""
import asyncio
import importlib.util
import io
import json
import os
import sys
import types
import zipfile

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location(
    "wa_kb_api", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

import kb
from fastapi import HTTPException


def _req(papel):
    return types.SimpleNamespace(state=types.SimpleNamespace(role=papel), headers={})


ADMIN = lambda: _req(app.auth.ROLE_ADMIN)      # noqa: E731
EQUIPE = lambda: _req(app.auth.ROLE_PUBLIC)    # noqa: E731


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def base(tmp_path, monkeypatch):
    """Dados e base isolados, com uma transcrição pronta na pasta 'Aulas'."""
    data = tmp_path / "data"
    (data / "results" / "abc_aula").mkdir(parents=True)
    (data / "results" / "abc_aula" / "abc_aula.md").write_text(
        "# Aula\n\n**Fonte original:** [yt](https://exemplo.com/v)\n\nfotossíntese\n",
        encoding="utf-8")
    (data / "history.json").write_text(json.dumps([{
        "file": "abc_aula.mp3", "name": "Aula", "status": "done", "folder": "Aulas",
        "date": "02 de Oct. de 2026", "completed_at": 1.0,
    }]), encoding="utf-8")
    kbdir = tmp_path / "kb"
    monkeypatch.setattr(app, "DATA_DIR", str(data))
    monkeypatch.setattr(app, "RESULTS_DIR", str(data / "results"))
    monkeypatch.setattr(app, "HISTORY_FILE", str(data / "history.json"))
    monkeypatch.setattr(app, "FOLDERS_FILE", str(data / "folders.json"))
    monkeypatch.setattr(app, "KB_DIR", str(kbdir))
    return types.SimpleNamespace(data=str(data), kb=str(kbdir))


def _ativar(pasta, req=None):
    return _run(app.api_kb_set_folder(req or ADMIN(), folder=pasta, ativo="true"))


# ── permissões ───────────────────────────────────────────────────────────────
def test_equipe_recebe_403_em_todas_as_rotas(base):
    for chamada in (
        lambda: app.api_kb_folders(EQUIPE()),
        lambda: app.api_kb_set_folder(EQUIPE(), folder="Aulas", ativo="true"),
        lambda: app.api_kb_zip(EQUIPE(), folder="Aulas"),
    ):
        with pytest.raises(HTTPException) as e:
            _run(chamada())
        assert e.value.status_code == 403
    assert kb.load_kb_folders(base.data) == []


def test_pagina_enviar_e_so_do_admin():
    assert app._PAGES["enviar"][0] == "/enviar" and app._PAGES["enviar"][2] is True
    assert app._page_redirect_for("/enviar", app.auth.ROLE_PUBLIC) == "/transcricoes"
    assert app._page_redirect_for("/enviar", app.auth.ROLE_ADMIN) is None


# ── listar e ativar ──────────────────────────────────────────────────────────
def test_lista_vazia_no_inicio(base):
    assert _run(app.api_kb_folders(ADMIN())) == []


def test_ativar_exporta_o_que_ja_existe_e_devolve_status(base):
    st = _ativar("Aulas")
    assert [s["folder"] for s in st] == ["Aulas"]
    assert st[0]["fontes"] == 1 and st[0]["pendentes"] == 1
    assert os.path.realpath(st[0]["kb_path"]) == os.path.realpath(os.path.join(base.kb, "Aulas"))
    fontes = os.listdir(os.path.join(base.kb, "Aulas", "fontes"))
    assert len(fontes) == 1 and fontes[0].endswith("__abc_aula.md")
    assert os.path.exists(os.path.join(base.kb, "Aulas", "_pendentes.md"))
    assert kb.load_kb_folders(base.data) == ["Aulas"]
    assert _run(app.api_kb_folders(ADMIN())) == st


def test_ativar_cria_a_pasta_no_app(base):
    _ativar("Nova/Sub")
    paths = json.load(open(os.path.join(base.data, "folders.json"), encoding="utf-8"))
    assert "Nova" in paths and "Nova/Sub" in paths


def test_ativar_chama_exportar_so_para_aquela_pasta(base, monkeypatch):
    chamadas = []
    monkeypatch.setattr(app.kb, "exportar", lambda d, k, p=None: chamadas.append((d, k, p)) or {})
    _ativar("Aulas")
    assert chamadas == [(base.data, base.kb, ["Aulas"])]


def test_desativar_nao_exporta_e_tira_da_lista(base, monkeypatch):
    _ativar("Aulas")
    monkeypatch.setattr(app.kb, "exportar",
                        lambda *a, **k: pytest.fail("não deve exportar ao desativar"))
    st = _run(app.api_kb_set_folder(ADMIN(), folder="Aulas", ativo="false"))
    assert st == [] and kb.load_kb_folders(base.data) == []


@pytest.mark.parametrize("ruim", ["../fora", "a/../b", "a//b", "a\\b", ".", ".."])
def test_pasta_invalida_da_400(base, ruim):
    with pytest.raises(HTTPException) as e:
        _ativar(ruim)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        _run(app.api_kb_zip(ADMIN(), folder=ruim))
    assert e.value.status_code == 400
    assert kb.load_kb_folders(base.data) == []


def test_pasta_vazia_da_400(base):
    for chamada in (lambda: _ativar(""), lambda: _ativar("  /"),
                    lambda: _run(app.api_kb_zip(ADMIN(), folder=""))):
        with pytest.raises(HTTPException) as e:
            chamada()
        assert e.value.status_code == 400


# ── ZIP ──────────────────────────────────────────────────────────────────────
def test_zip_traz_os_arquivos_da_base_e_se_apaga(base):
    _ativar("Aulas")
    resp = _run(app.api_kb_zip(ADMIN(), folder="Aulas"))
    caminho = resp.path
    assert resp.status_code == 200 and resp.filename == "base_Aulas.zip"
    with zipfile.ZipFile(caminho) as zf:
        nomes = zf.namelist()
        assert any(n.startswith("Aulas/fontes/") and n.endswith("__abc_aula.md") for n in nomes)
        assert "Aulas/_pendentes.md" in nomes and "Aulas/_estado.json" in nomes
        fonte = next(n for n in nomes if n.endswith("__abc_aula.md"))
        assert "fotossíntese" in zf.read(fonte).decode("utf-8")
    _run(resp.background())
    assert not os.path.exists(caminho)


def test_zip_de_subpasta_usa_nome_sem_barra(base):
    h = json.load(open(os.path.join(base.data, "history.json"), encoding="utf-8"))
    h[0]["folder"] = "Aulas/Bio"
    json.dump(h, open(os.path.join(base.data, "history.json"), "w", encoding="utf-8"))
    _ativar("Aulas/Bio")
    resp = _run(app.api_kb_zip(ADMIN(), folder="Aulas/Bio"))
    assert resp.filename == "base_Aulas_Bio.zip"
    with zipfile.ZipFile(resp.path) as zf:
        assert any(n.startswith("Aulas_Bio/fontes/") for n in zf.namelist())
    _run(resp.background())


def test_zip_404_quando_a_base_nao_existe(base):
    with pytest.raises(HTTPException) as e:
        _run(app.api_kb_zip(ADMIN(), folder="Inexistente"))
    assert e.value.status_code == 404


# ── gancho pós-transcrição ───────────────────────────────────────────────────
def test_gancho_exporta_so_pastas_ativas(base, monkeypatch):
    chamadas = []
    monkeypatch.setattr(app.kb, "exportar", lambda d, k, p=None: chamadas.append((d, k, p)) or {})
    app._kb_exportar_para("abc_aula.mp3")          # pasta 'Aulas' não está ativa
    assert chamadas == []
    kb.set_kb_folder(base.data, "Aulas", True)
    app._kb_exportar_para("abc_aula.mp3")
    assert chamadas == [(base.data, base.kb, ["Aulas"])]


def test_gancho_cobre_subpasta_de_pasta_ativa(base, monkeypatch):
    h = json.load(open(os.path.join(base.data, "history.json"), encoding="utf-8"))
    h[0]["folder"] = "Aulas/Bio"
    json.dump(h, open(os.path.join(base.data, "history.json"), "w", encoding="utf-8"))
    kb.set_kb_folder(base.data, "Aulas", True)
    chamadas = []
    monkeypatch.setattr(app.kb, "exportar", lambda d, k, p=None: chamadas.append(p) or {})
    app._kb_exportar_para("abc_aula.mp3")
    assert chamadas == [["Aulas"]]


def test_gancho_exporta_de_verdade_e_ignora_arquivo_desconhecido(base):
    kb.set_kb_folder(base.data, "Aulas", True)
    app._kb_exportar_para("nao-existe.mp3")
    assert not os.path.exists(os.path.join(base.kb, "Aulas"))
    app._kb_exportar_para("abc_aula.mp3")
    assert len(os.listdir(os.path.join(base.kb, "Aulas", "fontes"))) == 1


def test_gancho_nunca_propaga_excecao(base, monkeypatch):
    kb.set_kb_folder(base.data, "Aulas", True)
    def _explode(*a, **k):
        raise RuntimeError("disco cheio")
    monkeypatch.setattr(app.kb, "exportar", _explode)
    app._kb_exportar_para("abc_aula.mp3")           # não levanta
    monkeypatch.setattr(app, "_load_history", _explode)
    app._kb_exportar_para("abc_aula.mp3")           # nem quando o histórico falha


def test_gancho_em_thread_nao_derruba_se_a_thread_nao_sobe(base, monkeypatch):
    def _falha(*a, **k):
        raise RuntimeError("sem threads")
    monkeypatch.setattr(app.threading, "Thread", _falha)
    app._kb_gancho("abc_aula.mp3")                  # não levanta


def test_gancho_roda_em_thread_daemon(base, monkeypatch):
    criadas = []

    class T:
        def __init__(self, target=None, args=(), daemon=None):
            criadas.append((target, args, daemon))
        def start(self):
            pass
    monkeypatch.setattr(app.threading, "Thread", T)
    app._kb_gancho("abc_aula.mp3")
    assert criadas == [(app._kb_exportar_para, ("abc_aula.mp3",), True)]


def test_run_transcription_chama_o_gancho_depois_de_gravar_done():
    import inspect
    fonte = inspect.getsource(app._run_transcription)
    assert fonte.index('status="done"') < fonte.index("_kb_gancho(filename)")
