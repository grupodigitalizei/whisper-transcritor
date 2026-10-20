"""Ações em lote na Biblioteca de conhecimento (POST /api/videos-salvos/bulk): recategorizar,
status, favorito, coleção, tentar de novo e excluir vários vídeos de uma vez, com a mesma
regra de dono das rotas de um vídeo só."""
import asyncio
import threading

from test_videos_salvos import env, repo, req, wa  # noqa: F401  (env é autouse)


def _prontos(dono, n, base="https://www.instagram.com/reel/Lote"):
    ids = []
    for i in range(n):
        vid = repo.create_processing(dono, f"{base}{dono}{i}/")
        repo.save_analysis(vid, title=f"v{i}", summary="s", category_id=None, tags=[], tools=[], links=[],
                           ocr=[], frame_captions=[])
        repo.set_state(vid, "ready")
        ids.append(vid)
    return ids


def _cat(nome):
    st, d = req("admin", "POST", "/api/videos-salvos/categories", {"name": nome})
    assert st == 200, d
    return d.get("id") or d["category"]["id"]


def test_recategoriza_status_e_favorito_em_lote():
    ids = _prontos("admin", 3)
    cid = _cat("Lote Teste")
    st, d = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "patch",
                                                             "patch": {"category_id": cid, "status": "watched", "favorite": True}})
    assert st == 200 and sorted(d["done"]) == sorted(ids) and d["failed"] == [], d
    for vid in ids:
        v = repo.get_video(vid)
        assert v["category_id"] == cid and v["status"] == "watched" and v["favorite"]
    st, d = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids[:1], "action": "patch", "patch": {"category_id": None}})
    assert st == 200 and repo.get_video(ids[0])["category_id"] is None


def test_lote_nao_mexe_em_video_de_outro_dono():
    meus = _prontos("public", 1)
    do_admin = _prontos("admin", 1, base="https://www.instagram.com/reel/Outro")
    st, d = req("public", "POST", "/api/videos-salvos/bulk", {"ids": meus + do_admin, "action": "delete"})
    assert st == 200 and d["done"] == meus and [f["id"] for f in d["failed"]] == do_admin, d
    assert repo.get_video(do_admin[0]) is not None and repo.get_video(meus[0]) is None


def test_colecao_em_lote_e_exclusao():
    ids = _prontos("admin", 2)
    st, col = req("admin", "POST", "/api/videos-salvos/collections", {"name": "Lote"})
    assert st == 200, col
    col_id = col.get("id") or col["collection"]["id"]
    st, d = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "add_to_collection", "collection_id": col_id})
    assert st == 200 and sorted(d["done"]) == sorted(ids)
    lista = req("admin", "GET", "/api/videos-salvos")[1]
    c = next(x for x in lista["collections"] if x["id"] == col_id)
    assert sorted(c["video_ids"]) == sorted(ids)
    req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids[:1], "action": "remove_from_collection", "collection_id": col_id})
    lista = req("admin", "GET", "/api/videos-salvos")[1]
    assert next(x for x in lista["collections"] if x["id"] == col_id)["video_ids"] == ids[1:]
    st, d = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "delete"})
    assert st == 200 and all(repo.get_video(v) is None for v in ids)


def test_tentar_de_novo_so_os_com_erro(monkeypatch):
    ok = _prontos("admin", 1)
    ruim = repo.create_processing("admin", "https://www.instagram.com/reel/LoteErro/")
    repo.set_state(ruim, "error", error="falhou")
    despachados = []
    monkeypatch.setattr(wa, "_vs_dispatch", lambda dono: despachados.append(dono))
    st, d = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ok + [ruim], "action": "retry"})
    assert st == 200 and d["done"] == [ruim] and [f["id"] for f in d["failed"]] == ok, d
    assert repo.get_video(ruim)["state"] == "queued" and despachados == ["admin"]


def test_pedidos_invalidos():
    ids = _prontos("admin", 1)
    assert req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "patch", "patch": {}})[0] == 400
    assert req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "patch",
                                                           "patch": {"category_id": 99999}})[0] == 400
    assert req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "add_to_collection"})[0] == 400
    assert req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "apagar_tudo"})[0] == 422
    assert req("admin", "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "patch",
                                                           "patch": {"title": "x"}})[0] == 422   # título é de um só
    assert req(None, "POST", "/api/videos-salvos/bulk", {"ids": ids, "action": "delete"})[0] in (401, 403)


def test_normaliza_tags_e_ferramentas_e_reaproveita_a_grafia_existente():
    a, b, c = _prontos("admin", 3, base="https://www.instagram.com/reel/Rot")
    repo.save_analysis(a, title="a", summary="s", category_id=None, tags=["open source", "segurança"], tools=["Claude Code", "Meta"],
                       links=[], ocr=[], frame_captions=[])
    repo.save_analysis(b, title="b", summary="s", category_id=None, tags=["open-source", "seguranca"], tools=["claude code", "Meta AI"],
                       links=[], ocr=[], frame_captions=[])
    # b já reaproveitou a grafia de a ao salvar
    v = repo.get_video(b)
    assert sorted(v["tags"]) == ["open source", "segurança"] and sorted(v["tools"]) == ["Claude Code", "Meta AI"]
    # variantes antigas (gravadas direto no banco, como antes desta mudança) são juntadas
    from videos import db as vdb
    with vdb.write() as cx:
        cx.execute("INSERT INTO video_tags(video_id, tag) VALUES(?, ?)", (c, "OpenSource"))
        cx.execute("INSERT INTO video_tags(video_id, tag) VALUES(?, ?)", (a, "Open-Source"))   # a já tem a canônica
    st, d = req("admin", "POST", "/api/videos-salvos/labels/normalize")
    assert st == 200 and d["applied"] is False
    g = next(x for x in d["tags"] if x["canonico"] == "open source")
    assert sorted(g["variantes"]) == ["Open-Source", "OpenSource"]
    assert all(x["canonico"] != "Meta" for x in d["tools"])                # "Meta" ≠ "Meta AI"
    assert repo.get_video(c)["tags"] == ["OpenSource"]                     # sem apply nada muda
    st, d = req("admin", "POST", "/api/videos-salvos/labels/normalize?apply=true")
    assert st == 200 and d["applied"] is True and sorted(d["videos"]) == sorted([a, c])
    assert repo.get_video(c)["tags"] == ["open source"] and sorted(repo.get_video(a)["tags"]) == ["open source", "segurança"]
    assert req("public", "POST", "/api/videos-salvos/labels/normalize")[0] in (401, 403)


def test_vaga_conferida_e_fila_gravada_sob_a_mesma_trava(monkeypatch):
    """Revisão volta 13/14: o lote roda numa thread; conferir a vaga e pôr na fila em duas
    vezes (ou sem trava) deixava dois pedidos simultâneos passarem do teto. Cada rota tem de
    conferir e gravar dentro de UMA mesma posse da trava."""
    ruim = repo.create_processing("admin", "https://www.instagram.com/reel/LoteTrava/")
    repo.set_state(ruim, "error", error="falhou")
    monkeypatch.setattr(wa, "_vs_dispatch", lambda dono=None: None)
    eventos = []
    no_laco = []

    class Trava:
        def __init__(self):
            self._t = threading.Lock()

        def __enter__(self):
            try:                      # volta 16: nunca no laço de eventos (o SQLite pode esperar 10 s)
                asyncio.get_running_loop()
                no_laco.append(True)
            except RuntimeError:
                no_laco.append(False)
            self._t.acquire()
            eventos.append("pega")
            return self

        def __exit__(self, *a):
            eventos.append("solta")
            self._t.release()

        def locked(self):
            return self._t.locked()
    monkeypatch.setattr(wa, "_vs_fila_lock", Trava())
    original_room, original_set, original_criar = wa._vs_room, repo.set_state, repo.create_processing

    def room(dono):
        eventos.append("confere")
        return original_room(dono)

    def set_state(vid, state, *a, **k):
        if state == "queued":
            eventos.append("grava")
        return original_set(vid, state, *a, **k)

    def criar(*a, **k):
        eventos.append("grava")
        return original_criar(*a, **k)

    original_requeue = repo.requeue_error

    def requeue(vid):
        eventos.append("grava")
        return original_requeue(vid)
    monkeypatch.setattr(repo, "requeue_error", requeue)
    monkeypatch.setattr(wa, "_vs_room", room)
    monkeypatch.setattr(repo, "set_state", set_state)
    monkeypatch.setattr(repo, "create_processing", criar)
    st, d = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": [ruim], "action": "retry"})
    assert st == 200 and d["done"] == [ruim], d
    original_set(ruim, "error", error="falhou")
    assert req("admin", "POST", f"/api/videos-salvos/{ruim}/retry")[0] == 200
    assert req("admin", "POST", "/api/videos-salvos", {"url": "https://www.tiktok.com/@a/video/771"})[0] == 200
    assert req("admin", "POST", "/api/videos-salvos/batch",
               {"urls": ["https://www.tiktok.com/@a/video/772"]})[0] == 200
    assert eventos == ["pega", "confere", "grava", "solta"] * 4, eventos
    assert no_laco == [False] * 4, no_laco


def _no_laco(registro):
    try:
        asyncio.get_running_loop()
        registro.append(True)
    except RuntimeError:
        registro.append(False)


def test_despachante_e_dns_do_link_fora_do_laco(monkeypatch):
    """Revisão volta 17: as rotas async chamavam _vs_dispatch (trava disputada pelas threads
    dos jobs + SQLite) e o adicionar de um link resolvia DNS no laço de eventos."""
    import socket
    despacho, dns = [], []

    class Trava:
        def __init__(self):
            self._t = threading.Lock()

        def __enter__(self):
            _no_laco(despacho)
            self._t.acquire()
            return self

        def __exit__(self, *a):
            self._t.release()
    monkeypatch.setattr(wa, "_vs_dispatch_lock", Trava())
    monkeypatch.setattr(wa, "_vs_start_pipeline", lambda vid, url, owner: "job")

    def resolver(host, *a, **k):
        _no_laco(dns)
        return [(socket.AF_INET, 1, 6, "", ("93.184.216.34", 0))]
    monkeypatch.setattr(socket, "getaddrinfo", resolver)

    def validar(url):
        try:
            return wa._validate_media_url(url)
        except wa.HTTPException as e:
            raise ValueError(str(e.detail)) from None
    monkeypatch.setattr(wa, "_carousel_validate_url", validar)
    assert req("admin", "POST", "/api/videos-salvos", {"url": "https://www.tiktok.com/@a/video/991"})[0] == 200
    assert req("admin", "POST", "/api/videos-salvos/batch", {"urls": ["https://www.tiktok.com/@a/video/992"]})[0] == 200
    ruim = repo.create_processing("admin", "https://www.instagram.com/reel/LoteDespacho/")
    repo.set_state(ruim, "error", error="falhou")
    assert req("admin", "POST", f"/api/videos-salvos/{ruim}/retry")[0] == 200
    repo.set_state(ruim, "error", error="falhou")
    assert req("admin", "POST", "/api/videos-salvos/bulk", {"ids": [ruim], "action": "retry"})[0] == 200
    assert len(despacho) >= 4 and not any(despacho), despacho
    assert dns and not any(dns), dns


def test_dois_tentar_de_novo_ao_mesmo_tempo_processam_uma_vez(monkeypatch):
    """Revisão volta 18: os dois pedidos liam "error" antes de qualquer um gravar e os dois
    punham o vídeo na fila — dois processamentos (IA paga em dobro) do mesmo vídeo."""
    iniciados = []
    monkeypatch.setattr(wa, "_vs_start_pipeline", lambda vid, url, owner: iniciados.append(vid) or "job")
    vid = repo.create_processing("admin", "https://www.instagram.com/reel/RetryDuplo/")
    repo.set_state(vid, "error", error="falhou")
    barreira = threading.Barrier(2, timeout=10)
    original_room = wa._vs_room

    def room(dono):                         # os dois já passaram da leitura de "error"
        try:
            barreira.wait()
        except threading.BrokenBarrierError:
            pass
        return original_room(dono)
    monkeypatch.setattr(wa, "_vs_room", room)
    respostas = []
    ts = [threading.Thread(target=lambda: respostas.append(req("admin", "POST", f"/api/videos-salvos/{vid}/retry")[0]))
          for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert sorted(respostas) == [200, 409] and iniciados == [vid], (respostas, iniciados)
    # em lote: o mesmo vídeo duas vezes no pedido (ou já na fila) não volta duas vezes
    monkeypatch.setattr(wa, "_vs_room", original_room)
    repo.set_state(vid, "error", error="falhou")
    monkeypatch.setattr(repo, "get_video", lambda i, _g=repo.get_video: dict(_g(i), state="error"))
    st, d = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": [vid], "action": "retry"})
    st2, d2 = req("admin", "POST", "/api/videos-salvos/bulk", {"ids": [vid], "action": "retry"})
    assert d["done"] == [vid] and d2["done"] == [] and "Só vídeo com erro" in d2["failed"][0]["detail"], (d, d2)
