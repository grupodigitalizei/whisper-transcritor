"""Ações em lote na Biblioteca de conhecimento (POST /api/videos-salvos/bulk): recategorizar,
status, favorito, coleção, tentar de novo e excluir vários vídeos de uma vez, com a mesma
regra de dono das rotas de um vídeo só."""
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


def test_exporta_md_dos_selecionados_num_arquivo_so():
    ids = _prontos("admin", 2, base="https://www.instagram.com/reel/Exp")
    fila = repo.create_processing("admin", "https://www.instagram.com/reel/ExpFila/", state="queued")
    st, texto = req("admin", "POST", "/api/videos-salvos/export", {"ids": ids + [fila]})
    texto = texto.decode() if isinstance(texto, bytes) else texto
    assert st == 200, texto
    assert texto.startswith("# Biblioteca de conhecimento — 2 vídeos")
    assert "1. v0" in texto and "2. v1" in texto and texto.count("## Transcript") == 2
    assert "ExpFila" not in texto                       # sem transcrição: fica de fora


def test_exporta_so_o_que_e_do_dono_e_recusa_selecao_sem_pronto():
    meus = _prontos("public", 1, base="https://www.instagram.com/reel/ExpPub")
    do_admin = _prontos("admin", 1, base="https://www.instagram.com/reel/ExpAdm")
    st, texto = req("public", "POST", "/api/videos-salvos/export", {"ids": meus + do_admin})
    texto = texto.decode() if isinstance(texto, bytes) else texto
    assert st == 200 and "ExpPub" in texto and "ExpAdm" not in texto
    st, d = req("public", "POST", "/api/videos-salvos/export", {"ids": do_admin})
    assert st == 400, d


def test_exporta_zip_com_um_md_por_video():
    import io
    import zipfile
    ids = _prontos("admin", 2, base="https://www.instagram.com/reel/Zip")
    st, corpo = req("admin", "POST", "/api/videos-salvos/export", {"ids": ids, "format": "zip"})
    assert st == 200, corpo
    z = zipfile.ZipFile(io.BytesIO(corpo))
    nomes = z.namelist()
    assert len(nomes) == 2 and all(n.endswith(".md") for n in nomes), nomes
    assert all(z.read(n).decode().startswith("---\nid: ") for n in nomes)
