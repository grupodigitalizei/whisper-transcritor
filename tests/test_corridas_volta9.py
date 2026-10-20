"""Revisão volta 9: conferir e registrar em passos separados (com `await` no meio) deixava
pedidos simultâneos furarem o teto de tarefas e a trava por arquivo."""
import asyncio, importlib.util, io, os, sys, types, time, json

import pytest
_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_corridas", os.path.join(_ROOT, "whisper-app.py"))
app = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(app)



def _req(uid):
    return types.SimpleNamespace(state=types.SimpleNamespace(usuario=types.SimpleNamespace(id=uid),
                                                             api_key_id=None, role="public",
                                                             modulos=frozenset({"biblioteca", "transcricoes", "download"})))


@pytest.fixture(autouse=True)
def _estado_limpo(monkeypatch):
    monkeypatch.setattr(app, "_tasks", {})       # revisão volta 10: tarefa de um teste barrava o outro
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
    assert any(getattr(x, "status_code", None) == 429 for x in r), [x if not isinstance(x, dict) else (x.get("submitted"), x.get("total")) for x in r]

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
    assert any(getattr(x, "status_code", None) == 429 for x in r), [x if not isinstance(x, dict) else (x.get("submitted"), x.get("total")) for x in r]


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


class _ThreadParada:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        pass

    def start(self):
        pass


def _admin_req():
    return types.SimpleNamespace(state=types.SimpleNamespace(usuario=types.SimpleNamespace(id=1),
                                                             api_key_id=None, role=app.auth.ROLE_ADMIN))


def test_so_baixar_de_varias_contas_respeita_o_teto(monkeypatch):
    # contas diferentes: o limite de rede por pessoa não mascara a reserva do teto
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_validate_media_url", lambda u: (time.sleep(0.05), u)[1])
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: "private")
    monkeypatch.setattr(app.threading, "Thread", _ThreadParada)
    monkeypatch.setattr(app, "_tasks", {f"v{i}": {"status": "queued"} for i in range(app._MAX_OPEN_TASKS - 2)})

    async def varios():
        return await asyncio.gather(*[
            app.api_yt_download_only(_req(10 + i), None, url=f"https://h{i}.example/v", media_type="video",
                                     quality="best") for i in range(3)], return_exceptions=True)
    r = asyncio.run(varios())
    assert app._open_task_count() <= app._MAX_OPEN_TASKS, r
    assert sum(1 for x in r if getattr(x, "status_code", None) == 429) == 1, r


def test_lote_nao_conta_em_dobro_enquanto_registra(monkeypatch):
    """Revisão volta 10: a reserva só saía no fim; um lote de 150 chegava a contar ~300 e
    barrava todo mundo enquanto resolvia o DNS."""
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: "private")
    monkeypatch.setattr(app.threading, "Thread", _ThreadParada)
    vistos = []
    monkeypatch.setattr(app, "_validate_media_url", lambda u: vistos.append(app._open_task_count()) or u)
    urls = "\n".join(f"https://h{i}.example/v" for i in range(150))
    r = asyncio.run(app.api_download_advanced(_admin_req(), url="", urls=urls, media_type="video",
                    quality="best", playlist="false", subtitles="false", sub_langs="pt", auto_subs="false",
                    thumbnail="false", metadata="false", audio_lang="", container="auto", audio_format="auto"))
    assert r["submitted"] == 150
    assert max(vistos) <= 150, max(vistos)
    assert app._open_task_count() == 150 and app._vagas_reservadas == 0


def test_retry_batch_e_transcribe_batch_simultaneos_respeitam_o_teto(monkeypatch):
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: "private")
    monkeypatch.setattr(app.threading, "Thread", _ThreadParada)
    monkeypatch.setattr(app, "_validate_media_url", lambda u: (time.sleep(0.002), u)[1])
    monkeypatch.setattr(app, "_acesso_em_lote", lambda r: (lambda n: None))
    monkeypatch.setattr(app, "_load_history", lambda: [])
    nomes = [f"r{i}.mp4" for i in range(450)]
    monkeypatch.setattr(app, "_load_media", lambda: [{"file": n, "url": f"https://x.example/{n}", "name": n}
                                                     for n in nomes])
    for f in ("_save_media", "_mark_pending_visibility", "_save_to_history"):
        monkeypatch.setattr(app, f, lambda *a, **k: None)

    async def retries():
        return await asyncio.gather(*[app.api_retry_batch(_req(20 + k), files=json.dumps(nomes[k*150:(k+1)*150]))
                                      for k in range(3)], return_exceptions=True)
    r = asyncio.run(retries())
    assert app._open_task_count() <= app._MAX_OPEN_TASKS, r
    assert any(getattr(x, "status_code", None) == 429 for x in r), [x if not isinstance(x, dict) else (x.get("submitted"), x.get("total")) for x in r]

    monkeypatch.setattr(app, "_tasks", {})

    async def lotes():
        return await asyncio.gather(*[app.api_transcribe_batch(
            _req(30 + k), urls="\n".join(f"https://b{k}-{i}.example/v" for i in range(150)), model="turbo",
            language="pt", task="transcribe", filter_fillers="false", folder="", transcribe="false",
            media_type="video", quality="best") for k in range(3)], return_exceptions=True)
    r = asyncio.run(lotes())
    assert app._open_task_count() <= app._MAX_OPEN_TASKS, r
    assert any(getattr(x, "status_code", None) == 429 for x in r), [x if not isinstance(x, dict) else (x.get("submitted"), x.get("total")) for x in r]


def test_tentar_de_novo_de_um_item_usa_thread_e_reserva(monkeypatch):
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_require_file_access", lambda f, r: None)
    pelo_pool = []
    original = app._em_thread_de_rede

    async def espia(request, fn, *args):
        pelo_pool.append(fn)
        return await original(request, fn, *args)
    monkeypatch.setattr(app, "_em_thread_de_rede", espia)
    monkeypatch.setattr(app, "_retry_item", lambda fn: {"kind": "download", "task_id": "t"})
    assert asyncio.run(app.api_retry("x.mp4", _admin_req()))["task_id"] == "t"
    assert pelo_pool == [app._retry_item]
    monkeypatch.setattr(app, "_tasks", {f"v{i}": {"status": "queued"} for i in range(app._MAX_OPEN_TASKS)})
    with pytest.raises(app.HTTPException) as e:
        asyncio.run(app.api_retry("x.mp4", _admin_req()))
    assert e.value.status_code == 429


class _UploadLento:
    """A leitura do Starlette cede a vez (await) acima de 1 MB; aqui, sempre."""
    def __init__(self):
        self.filename = "a.mp3"
        self.n = 0
        # desde a rodada 19 a gravação lê `file` (o temporário do Starlette) numa thread: o
        # pedido cede a vez no await dessa thread, entre reservar a vaga e registrar a tarefa
        self.file = io.BytesIO(b"x")

    async def read(self, _k):
        await asyncio.sleep(0.05)
        self.n += 1
        return b"x" if self.n == 1 else b""


def test_uploads_simultaneos_respeitam_o_teto(tmp_path, monkeypatch):
    """Revisão volta 11: o upload conferia o teto e só registrava depois de ler o arquivo."""
    monkeypatch.setattr(app, "UPLOAD_DIR", str(tmp_path))
    for f in ("_save_to_history", "_save_media", "_mark_pending_visibility", "_ensure_folder_tree",
              "_pasta_nova_exige_modulo"):
        monkeypatch.setattr(app, f, lambda *a, **k: None)
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: "public")
    monkeypatch.setattr(app.threading, "Thread", _ThreadParada)
    monkeypatch.setattr(app, "_tasks", {f"v{i}": {"status": "queued"} for i in range(app._MAX_OPEN_TASKS - 5)})

    async def varios():
        return await asyncio.gather(*[app.api_transcribe(_req(1), None, file=_UploadLento(), model="turbo",
                                                         language="pt", task="transcribe", filter_fillers="false",
                                                         folder="") for _ in range(50)], return_exceptions=True)
    r = asyncio.run(varios())
    assert app._open_task_count() <= app._MAX_OPEN_TASKS
    assert sum(1 for x in r if isinstance(x, dict)) == 5, r
    assert app._vagas_reservadas == 0


def test_transcrever_link_reserva_vaga_e_usa_pool_de_rede(monkeypatch):
    """Revisão volta 11: a correção da volta 10 no /api/transcribe-url não tinha teste."""
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_validate_media_url", lambda u: (time.sleep(0.05), u)[1])
    monkeypatch.setattr(app, "_visibility_for_new", lambda r: "private")
    for f in ("_mark_pending_visibility", "_ensure_folder_tree", "_pasta_nova_exige_modulo",
              "_save_to_history", "_save_media"):
        monkeypatch.setattr(app, f, lambda *a, **k: None)
    monkeypatch.setattr(app.threading, "Thread", _ThreadParada)
    monkeypatch.setattr(app, "_tasks", {f"v{i}": {"status": "queued"} for i in range(app._MAX_OPEN_TASKS - 2)})

    def pedido(uid, i):
        return app.api_transcribe_url(_req(uid), None, url=f"https://h{uid}-{i}.example/v", model="turbo",
                                      language="pt", task="transcribe", filter_fillers="false", folder="")

    async def varios(pedidos):
        return await asyncio.gather(*pedidos, return_exceptions=True)
    r = asyncio.run(varios([pedido(10 + i, 0) for i in range(3)]))
    assert app._open_task_count() <= app._MAX_OPEN_TASKS, r
    assert sum(1 for x in r if getattr(x, "status_code", None) == 429) == 1, r
    monkeypatch.setattr(app, "_tasks", {})
    r = asyncio.run(varios([pedido(1, i) for i in range(5)]))        # mesma pessoa: limite de rede
    assert sum(1 for x in r if isinstance(x, dict)) == app._REDE_POR_PESSOA, r


def test_reserva_some_do_contexto_e_status_terminal_nao_solta_vaga(monkeypatch):
    with app._reservar_vagas(2):
        assert app._reserva_atual.get() == {"restam": 2}
        app._set_task("fim", status="done")            # não é tarefa viva: não ocupa a vaga
        assert app._reserva_atual.get() == {"restam": 2} and app._vagas_reservadas == 2
        app._set_task("viva", status="queued")
        assert app._reserva_atual.get() == {"restam": 1} and app._vagas_reservadas == 1
    assert app._reserva_atual.get() is None and app._vagas_reservadas == 0
    app._set_task("depois", status="queued")           # fora do bloco: nada a soltar
    assert app._vagas_reservadas == 0
    with app._reservar_vagas(1):                       # mais tarefas que vagas: não fica negativo
        app._set_task("a1", status="queued")
        app._set_task("a2", status="queued")
        assert app._vagas_reservadas == 0
    assert app._vagas_reservadas == 0


def test_v1_from_url_valida_fora_do_laco(monkeypatch):
    onde = []

    def validar(u):
        try:
            asyncio.get_running_loop()
            onde.append("laço")
        except RuntimeError:
            onde.append("thread")
        raise app.HTTPException(400, "parou aqui")
    monkeypatch.setattr(app, "YT_DLP_OK", True)
    monkeypatch.setattr(app, "_validate_media_url", validar)
    corpo = types.SimpleNamespace(url="https://a.example/v")
    with pytest.raises(app.HTTPException):
        asyncio.run(app.v1_create_from_url(_admin_req(), corpo, None))
    assert onde == ["thread"]
