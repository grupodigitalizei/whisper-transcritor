"""Revisão volta 9: conferir e registrar em passos separados (com `await` no meio) deixava
pedidos simultâneos furarem o teto de tarefas e a trava por arquivo."""
import asyncio, importlib.util, os, sys, types, time, json

import pytest
_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_corridas", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(app)



def _req(uid):
    return types.SimpleNamespace(state=types.SimpleNamespace(usuario=types.SimpleNamespace(id=uid),
                                                             api_key_id=None, role="public"))


@pytest.fixture(autouse=True)
def _estado_limpo(monkeypatch):
    monkeypatch.setattr(app, "_rede_em_uso", {})
    monkeypatch.setattr(app, "_rede_limitador", None)
    monkeypatch.setattr(app, "_vagas_reservadas", 0)
    monkeypatch.setattr(app, "_arquivos_reservados", set())
    monkeypatch.setattr(app, "_api_jobs_retask", lambda *a, **k: None)

def test_retry_batch_simultaneo_no_mesmo_arquivo_dispara_uma_vez(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_acesso_em_lote", lambda r: (lambda n: None))
    monkeypatch.setattr(app, "_load_history", lambda: [])
    monkeypatch.setattr(app, "_load_media", lambda: [{"file": "abc_x.mp4", "url": "https://lento.example/v", "name": "x.mp4"}])
    def lento(u):
        time.sleep(0.5); return u   # DNS lento
    monkeypatch.setattr(app, "_validate_media_url", lento)
    disparos = []
    class T:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None): self.k = kwargs
        def start(self): disparos.append(self.k.get("existing_filename"))
    monkeypatch.setattr(app.threading, "Thread", T)
    async def dois():
        return await asyncio.gather(
            app.api_retry_batch(_req(1), files=json.dumps(["abc_x.mp4"])),
            app.api_retry_batch(_req(2), files=json.dumps(["abc_x.mp4"])))
    r = asyncio.run(dois())
    assert len(disparos) == 1, (r, disparos)      # um download só no mesmo arquivo
    erros = [x for res in r for x in res["results"] if not x["ok"]]
    assert len(erros) == 1 and "já está sendo processado" in erros[0]["error"]

def test_download_avancado_simultaneo_respeita_o_teto(monkeypatch):
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_validate_media_url", lambda u: (time.sleep(0.002), u)[1])
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: "private")
    class T:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None): pass
        def start(self): pass
    monkeypatch.setattr(app.threading, "Thread", T)
    async def varios():
        rs = []
        for uid in range(1, 4):
            for k in range(2):
                urls = "\n".join(f"https://h{uid}{k}{i}.example/v" for i in range(150))
                rs.append(app.api_download_advanced(_req(uid), url="", urls=urls, media_type="video",
                    quality="best", playlist="false", subtitles="false", sub_langs="pt",
                    auto_subs="false", thumbnail="false", metadata="false", audio_lang="",
                    container="auto", audio_format="auto"))
        return await asyncio.gather(*rs, return_exceptions=True)
    r = asyncio.run(varios())
    assert app._open_task_count() <= app._MAX_OPEN_TASKS, r
    assert any(getattr(x, "status_code", None) == 429 for x in r)

def test_transcrever_de_novo_simultaneo_respeita_o_teto(tmp_path, monkeypatch):
    up = tmp_path / "up"; up.mkdir()
    nomes = [f"f{i}.mp4" for i in range(600)]
    for n in nomes: (up / n).write_bytes(b"x")
    monkeypatch.setattr(app, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(app, "_acesso_em_lote", lambda r: (time.sleep(0.05), (lambda n: None))[1])
    monkeypatch.setattr(app, "_is_admin", lambda r: False)
    for f in ("_save_to_history", "_save_media", "_mark_pending_visibility"):
        monkeypatch.setattr(app, f, lambda *a, **k: None)
    monkeypatch.setattr(app, "_load_history", lambda: [])
    monkeypatch.setattr(app, "_ensure_folder_tree", lambda f: None)
    monkeypatch.setattr(app, "_original_media_name_for", lambda f: None)
    monkeypatch.setattr(app, "_visibility_for_file", lambda f: "public")
    class T:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None): pass
        def start(self): pass
    monkeypatch.setattr(app.threading, "Thread", T)
    async def varios():
        return await asyncio.gather(*[app.api_transcribe_existing(_req(1), files="\n".join(nomes[k*150:(k+1)*150]),
            model="turbo", language="pt", task="transcribe", filter_fillers="false", folder="") for k in range(4)],
            return_exceptions=True)
    r = asyncio.run(varios())
    assert app._open_task_count() <= app._MAX_OPEN_TASKS, r
    assert any(getattr(x, "status_code", None) == 429 for x in r)


def test_so_baixar_simultaneo_respeita_o_teto_e_o_limite_por_pessoa(monkeypatch):
    """Revisão volta 10: conferia o teto, validava (DNS) no pool padrão e só depois registrava;
    400 pedidos de uma conta viravam 400 tarefas e ocupavam as threads do porteiro."""
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_validate_media_url", lambda u: (time.sleep(0.05), u)[1])
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: "private")

    class T:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            pass

        def start(self):
            pass
    monkeypatch.setattr(app.threading, "Thread", T)

    async def varios():
        return await asyncio.gather(*[
            app.api_yt_download_only(_req(1), None, url=f"https://h{i}.example/v", media_type="video",
                                     quality="best") for i in range(400)], return_exceptions=True)
    r = asyncio.run(varios())
    aceitos = [x for x in r if isinstance(x, dict)]
    assert app._open_task_count() <= app._MAX_OPEN_TASKS
    assert len(aceitos) <= app._REDE_POR_PESSOA, len(aceitos)        # o resto levou 429
    assert all(getattr(x, "status_code", None) == 429 for x in r if not isinstance(x, dict))
