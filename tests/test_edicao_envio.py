"""Editor nativo · Parte B: a escolha no envio.

"Só a transcrição" ou "Transcrever e editar o vídeo". O pedido de edição fica
no histórico, faz a transcrição sair com o tempo de cada palavra, dispara a
preparação no fim e protege o original das limpezas até a edição ser encerrada.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_edicao_envio", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

from fastapi import HTTPException  # noqa: E402


def _req(role=None):
    return types.SimpleNamespace(state=types.SimpleNamespace(role=role or app.auth.ROLE_ADMIN))


@pytest.fixture
def iso(tmp_path, monkeypatch):
    results, uploads = tmp_path / "results", tmp_path / "uploads"
    results.mkdir()
    uploads.mkdir()
    monkeypatch.setattr(app, "HISTORY_FILE", str(tmp_path / "history.json"))
    monkeypatch.setattr(app, "MEDIA_FILE", str(tmp_path / "media.json"))
    monkeypatch.setattr(app, "RESULTS_DIR", str(results))
    monkeypatch.setattr(app, "UPLOAD_DIR", str(uploads))
    monkeypatch.setattr(app, "_tasks", {})
    monkeypatch.setattr(app, "_edicao_jobs", {})
    monkeypatch.setattr(app, "_load_settings",
                        lambda: {"transcribe_concurrent": 2, "download_concurrent": 1,
                                 "edit_concurrent": 1})
    monkeypatch.setattr(app, "_kb_gancho", lambda f: None)
    return app


# ── o pedido vindo do formulário ───────────────────────────────
def test_formulario_vira_pedido_de_edicao():
    assert app._edicao_do_form("transcrever", "adin", "true") is None
    assert app._edicao_do_form(None, None, None) is None
    assert app._edicao_do_form("editar", "seco", "false") == {"perfil": "seco", "ia": False}
    assert app._edicao_do_form("EDITAR", "", "") == {"perfil": "adin", "ia": True}


def test_formulario_recusa_valor_desconhecido():
    for args in (("cortar", "adin", "true"), ("editar", "../x", "true")):
        with pytest.raises(HTTPException) as e:
            app._edicao_do_form(*args)
        assert e.value.status_code == 400


def test_chamada_direta_com_padrao_do_fastapi_conta_como_so_transcricao():
    from fastapi import Form
    assert app._edicao_do_form(Form("transcrever"), Form("adin"), Form("true")) is None


# ── histórico ──────────────────────────────────────────────────
def test_historico_guarda_e_preserva_o_pedido(iso):
    ed = {"perfil": "adin", "ia": True}
    iso._save_to_history("a.mp4", {}, "turbo", status="queued", edicao=ed)
    iso._save_to_history("a.mp4", {"words": 3}, "turbo", status="done")     # o "done" não repassa
    h = json.load(open(iso.HISTORY_FILE))[0]
    assert h["edicao"] == ed and h["status"] == "done"
    assert iso._edicao_pedida("a.mp4") == ed and iso._em_edicao("a.mp4")
    iso._save_to_history("b.mp4", {}, "turbo", status="queued")
    assert iso._edicao_pedida("b.mp4") is None and not iso._em_edicao("b.mp4")


# ── a transcrição com pedido de edição ─────────────────────────
def test_transcricao_para_editar_pede_palavras_e_prepara_no_fim(iso, monkeypatch):
    iso._save_to_history("e.mp4", {}, "turbo", status="queued", edicao={"perfil": "adin", "ia": True})
    pedido, preparados = {}, []

    def falso(path, model, language, task_type, palavras=False):
        pedido["palavras"] = palavras
        return {"text": "oi", "timestamped": "", "srt": "", "json_data": {"segments": []},
                "duration": "1s", "duration_secs": 1.0, "words": 1, "segments": 0, "lang": "pt",
                "palavras": [{"i": 0, "texto": "oi", "ini": 0.1, "fim": 0.3}]}
    monkeypatch.setattr(iso, "_load_model", lambda n: object())
    monkeypatch.setattr(iso, "_transcribe_one", falso)
    monkeypatch.setattr(iso, "_edicao_iniciar", lambda f, palavras=None: preparados.append((f, palavras)))
    iso._run_transcription("t1", "/tmp/e.mp4", "e.mp4", "turbo", "pt", "transcribe", False)
    assert iso._get_task("t1")["status"] == "done"
    assert pedido["palavras"] is True
    assert preparados == [("e.mp4", [{"i": 0, "texto": "oi", "ini": 0.1, "fim": 0.3}])]


def test_so_transcricao_nao_pede_palavras_nem_prepara(iso, monkeypatch):
    iso._save_to_history("s.mp4", {}, "turbo", status="queued")
    pedido, preparados = {}, []

    def falso(path, model, language, task_type, palavras=False):
        pedido["palavras"] = palavras
        return {"text": "oi", "timestamped": "", "srt": "", "json_data": {"segments": []},
                "duration": "1s", "duration_secs": 1.0, "words": 1, "segments": 0, "lang": "pt"}
    monkeypatch.setattr(iso, "_load_model", lambda n: object())
    monkeypatch.setattr(iso, "_transcribe_one", falso)
    monkeypatch.setattr(iso, "_edicao_iniciar", lambda *a, **k: preparados.append(a))
    iso._run_transcription("t2", "/tmp/s.mp4", "s.mp4", "turbo", "pt", "transcribe", False)
    assert pedido["palavras"] is False and preparados == []


def test_erro_ao_preparar_nao_desfaz_a_transcricao(iso, monkeypatch):
    iso._save_to_history("x.mp4", {}, "turbo", status="queued", edicao={"perfil": "adin", "ia": True})
    monkeypatch.setattr(iso, "_load_model", lambda n: object())
    monkeypatch.setattr(iso, "_transcribe_one", lambda *a, **k: {
        "text": "", "timestamped": "", "srt": "", "json_data": {"segments": []}, "duration": "0s",
        "duration_secs": 0, "words": 0, "segments": 0, "lang": "pt", "palavras": []})

    def explode(*a, **k):
        raise HTTPException(409, "O arquivo original foi apagado.")
    monkeypatch.setattr(iso, "_edicao_iniciar", explode)
    iso._run_transcription("t3", "/tmp/x.mp4", "x.mp4", "turbo", "pt", "transcribe", False)
    assert iso._get_task("t3")["status"] == "done"


# ── o pedido chega pelos endpoints ─────────────────────────────
def test_upload_com_editar_grava_o_pedido(iso, monkeypatch):
    disparos = []

    class ThreadFalsa:
        def __init__(self, target=None, args=(), daemon=None, **_):
            disparos.append(args)
        def start(self):
            pass
    monkeypatch.setattr(iso.threading, "Thread", ThreadFalsa)
    monkeypatch.setattr(iso, "_ensure_folder_tree", lambda f: None)

    class Arquivo:
        filename = "aula.mp4"
        def __init__(self):
            self._n = 0
        async def read(self, n):
            self._n += 1
            return b"x" if self._n == 1 else b""
    res = asyncio.run(iso.api_transcribe(
        request=_req(), background_tasks=None, file=Arquivo(), model="turbo", language="pt",
        task="transcribe", filter_fillers="false", folder="", objetivo="editar",
        perfil_edicao="justo", pausas_ia="false"))
    assert iso._edicao_pedida(res["filename"]) == {"perfil": "justo", "ia": False}
    assert len(disparos) == 1


def test_biblioteca_com_editar_grava_o_pedido(iso, monkeypatch):
    (open(os.path.join(iso.UPLOAD_DIR, "v.mp4"), "wb")).write(b"x")
    monkeypatch.setattr(iso, "_require_file_access", lambda f, r: None)
    monkeypatch.setattr(iso, "_ensure_folder_tree", lambda f: None)
    monkeypatch.setattr(iso, "_original_media_name_for", lambda f: None)
    monkeypatch.setattr(iso, "_media_type_for", lambda f: "video")

    class ThreadFalsa:
        def __init__(self, target=None, args=(), daemon=None, **_):
            pass
        def start(self):
            pass
    monkeypatch.setattr(iso.threading, "Thread", ThreadFalsa)
    asyncio.run(iso.api_transcribe_existing(
        request=None, files="v.mp4", model="turbo", language="pt", task="transcribe",
        filter_fillers="false", folder="", objetivo="editar", perfil_edicao="adin",
        pausas_ia="true"))
    assert iso._edicao_pedida("v.mp4") == {"perfil": "adin", "ia": True}


def test_link_para_editar_baixa_o_video_e_nao_so_o_audio(iso, monkeypatch):
    vistos = []
    monkeypatch.setattr(iso, "_build_ydl_opts", lambda url, hook, base: vistos.append(base) or base)

    class ThreadFalsa:
        def __init__(self, target=None, args=(), daemon=None, **_):
            pass
        def start(self):
            pass
    monkeypatch.setattr(iso.threading, "Thread", ThreadFalsa)
    monkeypatch.setattr(iso.gdrive, "is_gdrive_url", lambda u: False)
    monkeypatch.setattr(iso, "_is_social_dl_url", lambda u: False)
    r1 = iso._kickoff_url_transcription("https://example.com/aula", "turbo", "pt", "transcribe",
                                        False, "", edicao={"perfil": "adin", "ia": True})
    r2 = iso._kickoff_url_transcription("https://example.com/aula", "turbo", "pt", "transcribe",
                                        False, "")
    assert r1["filename"].endswith(".mp4") and "merge_output_format" in vistos[0]
    assert all(pp["key"] != "FFmpegExtractAudio" for pp in vistos[0]["postprocessors"])
    assert r2["filename"].endswith(".mp3") and vistos[1]["format"] == "bestaudio/best"
    assert iso._edicao_pedida(r1["filename"]) == {"perfil": "adin", "ia": True}


# ── proteção do original nas limpezas ──────────────────────────
def test_em_edicao_trava_as_limpezas_ate_encerrar(iso):
    caminho = os.path.join(iso.UPLOAD_DIR, "p.mp4")
    open(caminho, "wb").write(b"x")
    iso._save_to_history("p.mp4", {}, "turbo", status="done", edicao={"perfil": "adin", "ia": True})
    iso._save_media("p.mp4", "p.mp4", is_transcribed=True, status="done")
    # a faxina de 7 dias não lista, e o apagar em lote pula
    assert iso._audit_old_media(0)["count"] == 0
    out = asyncio.run(iso.api_media_cleanup(_req(), files="p.mp4"))
    assert out["skipped_active"] == ["p.mp4"] and os.path.exists(caminho)
    # a trava usada pela retenção automática e pelo Armazenamento
    assert iso._em_uso_ou_edicao("p.mp4") == "edicao-aberta"

    asyncio.run(iso.api_edicao_encerrar("p.mp4", _req()))
    assert iso._edicao_pedida("p.mp4")["encerrada"] is True
    assert not iso._em_uso_ou_edicao("p.mp4")
    assert iso._audit_old_media(0)["count"] == 1
    asyncio.run(iso.api_edicao_encerrar("p.mp4", _req(), reabrir=1))
    assert iso._em_edicao("p.mp4")


def test_storage_usa_a_trava_de_edicao():
    fonte = open(os.path.join(_ROOT, "whisper-app.py"), encoding="utf-8").read()
    assert "storage.configure(em_uso=_em_uso_ou_edicao)" in fonte


def test_preparar_pelo_menu_registra_o_pedido(iso, monkeypatch):
    iso._save_to_history("m.mp4", {}, "turbo", status="done")
    monkeypatch.setattr(iso, "_require_file_access", lambda f, r: None)
    monkeypatch.setattr(iso, "_edicao_iniciar", lambda f, palavras=None: {"estado": "preparando"})
    r = asyncio.run(iso.api_edicao_preparar("m.mp4", _req()))
    assert r["estado"] == "preparando"
    assert iso._edicao_pedida("m.mp4") == {"perfil": "adin", "ia": True}


def test_lista_mostra_o_estado_da_edicao(iso, monkeypatch):
    iso._save_to_history("l.mp4", {}, "turbo", status="done", edicao={"perfil": "adin", "ia": True})
    iso._save_to_history("n.mp4", {}, "turbo", status="done")
    monkeypatch.setattr(iso, "_edicao_jobs", {"l.mp4": {"estado": "preparando"}})
    itens = asyncio.run(iso.api_history(_req()))
    itens = itens if isinstance(itens, list) else itens.get("items", itens)
    por_arquivo = {h["file"]: h for h in itens}
    assert por_arquivo["l.mp4"]["edicao_estado"] == "preparando"
    assert "edicao_estado" not in por_arquivo["n.mp4"]


# ── API v1 ─────────────────────────────────────────────────────
def test_v1_url_aceita_edit():
    campos = app.V1UrlIn.model_fields
    assert {"edit", "edit_profile", "edit_ai"} <= set(campos)
    assert campos["edit"].default is False


# ── frontend ───────────────────────────────────────────────────
def _ler(nome):
    with open(os.path.join(_ROOT, nome), encoding="utf-8") as fh:
        return fh.read()


def test_formulario_tem_a_escolha_e_as_opcoes():
    html = _ler("templates/layout.html")
    assert 'data-objetivo="transcrever"' in html and 'data-objetivo="editar"' in html
    assert 'id="perfil-edicao"' in html and 'id="pausas-ia"' in html
    bloco = html.split('id="transcribe-fields"')[1].split("<!-- Model -->")[0]
    assert "objetivo-switch" in bloco            # some junto no modo "Apenas baixar"


def test_todos_os_envios_mandam_o_pedido():
    js = _ler("static/js/common.js")
    assert js.count("_anexarEdicao(fd, edicao)") >= 3          # arquivo, link e lote
    assert "_anexarEdicao(fd, edicao)" in _ler("static/js/pages/enviar.js")
    assert "_anexarEdicao(fd," in _ler("static/js/pages/biblioteca.js")
    # o reset do "Apenas baixar" não pode desmarcar a escolha de edição
    assert "#overlay .mode-opt[data-mode]" in js


# ── correções da revisão independente ──────────────────────────
def _sem_threads(iso, monkeypatch):
    class ThreadFalsa:
        def __init__(self, target=None, args=(), daemon=None, **_):
            pass
        def start(self):
            pass
    monkeypatch.setattr(iso.threading, "Thread", ThreadFalsa)
    monkeypatch.setattr(iso.gdrive, "is_gdrive_url", lambda u: False)
    monkeypatch.setattr(iso, "_is_social_dl_url", lambda u: False)


def test_video_sempre_vira_mp4_mesmo_sem_mescla(iso, monkeypatch):
    vistos = []
    monkeypatch.setattr(iso, "_build_ydl_opts", lambda url, hook, base: vistos.append(base) or base)
    _sem_threads(iso, monkeypatch)
    iso._kickoff_url_transcription("https://example.com/a", "turbo", "pt", "transcribe", False, "",
                                   edicao={"perfil": "adin", "ia": True})
    assert vistos[0]["postprocessors"] == [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]


def test_retry_mantem_o_tipo_do_nome_ja_registrado(iso, monkeypatch):
    vistos = []
    monkeypatch.setattr(iso, "_build_ydl_opts", lambda url, hook, base: vistos.append(base) or base)
    _sem_threads(iso, monkeypatch)
    r = iso._kickoff_url_transcription("https://example.com/a", "turbo", "pt", "transcribe", False, "",
                                       existing_filename="abcd_a.mp3",
                                       edicao={"perfil": "adin", "ia": True})
    assert r["filename"] == "abcd_a.mp3" and vistos[0]["format"] == "bestaudio/best"


def test_so_transcricao_explicita_tira_o_pedido(iso):
    iso._save_to_history("c.mp4", {}, "turbo", status="done", edicao={"perfil": "adin", "ia": True})
    iso._save_to_history("c.mp4", {}, "turbo", status="queued", edicao=False)
    assert iso._edicao_pedida("c.mp4") is None and not iso._em_edicao("c.mp4")


def test_edicao_encerrada_nao_prepara_de_novo_ao_retranscrever(iso, monkeypatch):
    iso._save_to_history("z.mp4", {}, "turbo", status="queued",
                         edicao={"perfil": "adin", "ia": True, "encerrada": True})
    pedido, preparados = {}, []

    def falso(path, model, language, task_type, palavras=False):
        pedido["palavras"] = palavras
        return {"text": "", "timestamped": "", "srt": "", "json_data": {"segments": []},
                "duration": "0s", "duration_secs": 0, "words": 0, "segments": 0, "lang": "pt"}
    monkeypatch.setattr(iso, "_load_model", lambda n: object())
    monkeypatch.setattr(iso, "_transcribe_one", falso)
    monkeypatch.setattr(iso, "_edicao_iniciar", lambda *a, **k: preparados.append(a))
    iso._run_transcription("t9", "/tmp/z.mp4", "z.mp4", "turbo", "pt", "transcribe", False)
    assert pedido["palavras"] is False and preparados == []


def test_editar_com_traducao_e_recusado():
    with pytest.raises(HTTPException) as e:
        app._edicao_do_form("editar", "adin", "true", "translate")
    assert e.value.status_code == 400
    assert app._edicao_do_form("transcrever", "adin", "true", "translate") is None


def test_encerrar_arquivo_que_nao_esta_em_edicao(iso):
    iso._save_to_history("q.mp4", {}, "turbo", status="done")
    with pytest.raises(HTTPException) as e:
        asyncio.run(iso.api_edicao_encerrar("q.mp4", _req()))
    assert e.value.status_code == 409
    assert iso._edicao_pedida("q.mp4") is None


def test_estado_leve_nao_mostra_pronto_velho_nem_esconde_erro(iso, monkeypatch):
    d = os.path.join(iso.RESULTS_DIR, "k")
    os.makedirs(d)
    open(os.path.join(d, "k_palavras.json"), "w").write("{}")
    assert iso._edicao_estado_leve("k.mp4") == "pronto"
    monkeypatch.setattr(iso, "_edicao_jobs", {"k.mp4": {"estado": "erro"}})
    assert iso._edicao_estado_leve("k.mp4") == "erro"
    monkeypatch.setattr(iso, "_edicao_jobs", {})
    monkeypatch.setattr(iso, "_active_task_for", lambda f: "t-1")
    assert iso._edicao_estado_leve("k.mp4") == "nao_preparado"


def test_trava_de_limpeza_fica_fora_do_try_das_assinaturas():
    fonte = open(os.path.join(_ROOT, "whisper-app.py"), encoding="utf-8").read()
    trecho = fonte.split("storage.configure(em_uso=_em_uso_ou_edicao)")[0][-400:]
    assert "try:" not in trecho.split("\n")[-2]
    assert fonte.index("storage.configure(em_uso=_em_uso_ou_edicao)") < \
        fonte.index("subscriptions.start_poller()")
