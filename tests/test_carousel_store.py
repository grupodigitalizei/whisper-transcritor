"""Testes de carousel.store e carousel.jobs (sem rede, em tmp_path)."""
import json
import os
import threading
import time

import pytest

from carousel import jobs, store
from carousel.schema import CarouselUpdate, Slide

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 16
GIF = b"GIF89a" + b"\x00" * 16


@pytest.fixture(autouse=True)
def base(tmp_path):
    store.set_base_dir(tmp_path / "carousels")
    yield tmp_path / "carousels"
    store.set_base_dir(None)


def mk(**kw):
    doc = {"title": "T", "status": "pronto", "style": "editorial", "format": "4:5",
           "slides": [{"id": "s1", "kind": "capa", "title": "Oi", "body": "", "image": None},
                      {"id": "s2", "kind": "cta", "title": "Fim", "body": "", "image": None}]}
    doc.update(kw)
    return store.create(doc)


# ── create / get / list ────────────────────────────────────────────────────
def test_create_get(base):
    cid = mk()
    assert len(cid) == 12
    d = store.get(cid)
    assert d["id"] == cid and d["version"] == 1 and d["created_at"] and d["updated_at"]
    assert (base / cid / "inputs").is_dir() and (base / cid / "assets").is_dir()
    assert store.get("0" * 12) is None


def test_list_summaries_order_and_fields():
    a = mk(title="A")
    time.sleep(0.01)
    b = mk(title="B")
    store.patch_server(a, lambda d: d["slides"][0].__setitem__("image", "up-1.png"))
    lst = store.list_summaries()
    assert [x["id"] for x in lst] == [a, b]  # a foi atualizado por último
    x = lst[0]
    assert x["slide_count"] == 2 and x["thumb_asset"] == "up-1.png"
    assert x["first_slide"]["title"] == "Oi"
    assert set(x) >= {"id", "title", "status", "style", "format", "created_at", "updated_at"}


# ── update ─────────────────────────────────────────────────────────────────
def test_update_and_conflict():
    cid = mk()
    v = store.update(cid, CarouselUpdate(title="Novo", version=1), expected_version=1)
    assert v == 2
    d = store.get(cid)
    assert d["title"] == "Novo" and d["version"] == 2
    with pytest.raises(store.VersionConflict) as ei:
        store.update(cid, CarouselUpdate(title="X"), expected_version=1)
    assert ei.value.current == 2
    assert store.get(cid)["title"] == "Novo"


def test_update_only_editable_fields():
    cid = mk()
    store.update(cid, CarouselUpdate.model_validate(
        {"title": "ok", "status": "erro", "usage": {"x": 1}, "share": {"token": "t"}}),
        expected_version=1)
    d = store.get(cid)
    assert d["status"] == "pronto" and "usage" not in d and "share" not in d


def test_update_replaces_slides():
    cid = mk()
    store.update(cid, CarouselUpdate(slides=[Slide(id="n1", title="a")]), expected_version=1)
    assert [s["id"] for s in store.get(cid)["slides"]] == ["n1"]


def test_update_rejects_bad_asset_ref():
    cid = mk()
    with pytest.raises(ValueError):
        store.update(cid, CarouselUpdate(slides=[Slide(id="a", image="../x")]), expected_version=1)


def test_update_preserves_ai_image_while_generating():
    cid = mk(status="gerando_imagens")
    store.patch_server(cid, lambda d: d["slides"][0].__setitem__("image", "ai-abc.png"))
    ver = store.get(cid)["version"]
    payload = CarouselUpdate(slides=[Slide(id="s1", title="edit", image=None),
                                     Slide(id="s2", title="b", image=None)])
    store.update(cid, payload, expected_version=ver)
    sl = store.get(cid)["slides"]
    assert sl[0]["image"] == "ai-abc.png" and sl[0]["title"] == "edit"
    assert sl[1]["image"] is None


def test_update_does_not_preserve_when_not_generating_or_not_ai():
    cid = mk(status="pronto")
    store.patch_server(cid, lambda d: d["slides"][0].__setitem__("image", "ai-abc.png"))
    ver = store.get(cid)["version"]
    store.update(cid, CarouselUpdate(slides=[Slide(id="s1", image=None)]), expected_version=ver)
    assert store.get(cid)["slides"][0]["image"] is None  # usuário removeu de propósito

    cid = mk(status="gerando_imagens")
    store.patch_server(cid, lambda d: d["slides"][0].__setitem__("image", "up-abc.png"))
    ver = store.get(cid)["version"]
    store.update(cid, CarouselUpdate(slides=[Slide(id="s1", image=None)]), expected_version=ver)
    assert store.get(cid)["slides"][0]["image"] is None  # só ai-* é preservada


def test_update_client_image_wins_over_server_ai():
    cid = mk(status="gerando_imagens")
    store.patch_server(cid, lambda d: d["slides"][0].__setitem__("image", "ai-abc.png"))
    ver = store.get(cid)["version"]
    store.update(cid, CarouselUpdate(slides=[Slide(id="s1", image="up-z.png")]), expected_version=ver)
    assert store.get(cid)["slides"][0]["image"] == "up-z.png"


def test_patch_server_bumps_version_and_serializes():
    cid = mk()
    store.patch_server(cid, lambda d: d.__setitem__("caption", "x"))
    d = store.get(cid)
    assert d["version"] == 2 and d["caption"] == "x"

    def worker():
        for _ in range(10):
            store.patch_server(cid, lambda d: d.__setitem__("n", d.get("n", 0) + 1))
    ts = [threading.Thread(target=worker) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    d = store.get(cid)
    assert d["n"] == 50 and d["version"] == 52


def test_patch_server_fn_error_writes_nothing():
    cid = mk()

    def boom(d):
        d["title"] = "meio"
        raise RuntimeError("x")
    with pytest.raises(RuntimeError):
        store.patch_server(cid, boom)
    d = store.get(cid)
    assert d["title"] == "T" and d["version"] == 1


def test_missing_carousel_errors():
    ghost = "a" * 12
    with pytest.raises(KeyError):
        store.update(ghost, CarouselUpdate(title="x"))
    with pytest.raises(KeyError):
        store.patch_server(ghost, lambda d: None)
    with pytest.raises(KeyError):
        store.duplicate(ghost)


# ── traversal ──────────────────────────────────────────────────────────────
BAD_CIDS = ["../x", "..", "", "a" * 11, "A" * 12, "a" * 12 + "/", None, "../" + "a" * 9]


@pytest.mark.parametrize("bad", BAD_CIDS)
def test_bad_cid_rejected_everywhere(bad):
    for fn in (store.get, store.delete, store.duplicate, store.assets_dir, store.inputs_dir,
               store.list_assets, lambda c: store.share_enable(c, True),
               lambda c: store.asset_path(c, "a.png"),
               lambda c: store.save_asset(c, PNG, "up", "png"),
               lambda c: store.update(c, CarouselUpdate(title="x")),
               lambda c: store.patch_server(c, lambda d: None)):
        with pytest.raises(ValueError):
            fn(bad)


@pytest.mark.parametrize("name", ["../../etc/passwd", "..", "../a.png", "a/b.png", "/etc/passwd",
                                  "", ".hidden", "a..b.png", "A.png", None])
def test_asset_path_traversal(name):
    cid = mk()
    with pytest.raises(ValueError):
        store.asset_path(cid, name)


def test_asset_path_symlink_escape(tmp_path):
    cid = mk()
    secret = tmp_path / "secret.png"
    secret.write_bytes(PNG)
    os.symlink(secret, os.path.join(store.assets_dir(cid), "link.png"))
    with pytest.raises(ValueError):
        store.asset_path(cid, "link.png")


def test_asset_path_ok_and_missing():
    cid = mk()
    name = store.save_asset(cid, PNG, "up", "png")
    p = store.asset_path(cid, name)
    assert p and os.path.isfile(p) and p.startswith(os.path.realpath(store.assets_dir(cid)))
    assert store.asset_path(cid, "nao-existe.png") is None


# ── assets ─────────────────────────────────────────────────────────────────
def test_save_asset_names_and_list():
    cid = mk()
    f1 = store.save_asset(cid, JPG, "frame", "jpg")
    f2 = store.save_asset(cid, JPG, "frame", "jpeg")
    u = store.save_asset(cid, PNG, "up", "png")
    a = store.save_asset(cid, WEBP, "ai", "webp")
    av = store.save_asset(cid, GIF, "avatar", "gif")
    assert (f1, f2) == ("frame-01.jpg", "frame-02.jpg")
    assert u.startswith("up-") and a.startswith("ai-") and av.startswith("avatar-")
    assert set(store.list_assets(cid)) == {f1, f2, u, a, av}
    assert open(store.asset_path(cid, u), "rb").read() == PNG


def test_save_asset_rejects_bad_input():
    cid = mk()
    with pytest.raises(ValueError):
        store.save_asset(cid, b"<html>nope</html>", "up", "png")
    with pytest.raises(ValueError):
        store.save_asset(cid, PNG, "up", "jpg")       # ext não bate com o conteúdo
    with pytest.raises(ValueError):
        store.save_asset(cid, PNG, "up", "svg")
    with pytest.raises(ValueError):
        store.save_asset(cid, PNG, "zzz", "png")
    with pytest.raises(ValueError):
        store.save_asset(cid, b"", "up", "png")
    assert store.list_assets(cid) == []


# ── duplicate / delete ─────────────────────────────────────────────────────
def test_duplicate_and_delete(base):
    cid = mk(title="Meu")
    name = store.save_asset(cid, PNG, "up", "png")
    store.share_enable(cid, True)
    new = store.duplicate(cid)
    assert new != cid
    d = store.get(new)
    assert d["id"] == new and d["title"] == "Meu (cópia)" and d["version"] == 1
    assert d["share"]["enabled"] is False and not d["share"]["token"]
    assert d["source_carousel_id"] == cid
    assert store.list_assets(new) == [name]
    assert store.get(cid)["share"]["enabled"] is True  # original intacto
    assert not [p for p in os.listdir(base) if p.startswith(".tmp_")]

    assert store.delete(cid) is True
    assert store.get(cid) is None and not (base / cid).exists()
    assert store.get(new) is not None
    assert store.delete(cid) is False


# ── boot ───────────────────────────────────────────────────────────────────
def test_reset_stale_on_boot():
    a = mk(status="criando", slides=[])
    b = mk(status="gerando_imagens")
    c = mk(status="pronto")
    changed = store.reset_stale_on_boot()
    assert set(changed) == {a, b}
    assert store.get(a)["status"] == "erro" and store.get(a)["error"] == "interrompido por reinício"
    assert store.get(b)["status"] == "pronto" and store.get(b)["error"] == "interrompido por reinício"
    assert store.get(c)["status"] == "pronto" and not store.get(c).get("error")
    assert store.reset_stale_on_boot() == []


# ── share ──────────────────────────────────────────────────────────────────
def test_share_token():
    cid = mk()
    r = store.share_enable(cid, True)
    assert r["enabled"] and len(r["token"]) >= 40
    assert store.share_enable(cid, True)["token"] == r["token"]  # estável
    assert store.by_share_token(r["token"])["id"] == cid
    assert store.by_share_token("errado") is None
    assert store.by_share_token("") is None and store.by_share_token(None) is None
    off = store.share_enable(cid, False)
    assert off == {"enabled": False, "token": None}
    assert store.by_share_token(r["token"]) is None
    assert store.share_enable(cid, True)["token"] != r["token"]  # novo token


# ── escrita atômica ────────────────────────────────────────────────────────
def test_atomic_write_failure_mid_serialization_keeps_old(base):
    cid = mk(title="Antigo")
    before = (base / cid / "carousel.json").read_bytes()
    with pytest.raises(TypeError):
        store.patch_server(cid, lambda d: d.__setitem__("ruim", {1, 2, 3}))  # set não é JSON
    assert (base / cid / "carousel.json").read_bytes() == before
    assert json.loads(before)["title"] == "Antigo"
    assert not [p for p in os.listdir(base / cid) if p.startswith(".tmp_")]


def test_atomic_write_failure_on_replace_keeps_old(base, monkeypatch):
    cid = mk(title="Antigo")
    before = (base / cid / "carousel.json").read_bytes()

    def boom(src, dst):
        raise OSError("disco cheio")
    monkeypatch.setattr(store.os, "replace", boom)
    with pytest.raises(OSError):
        store.update(cid, CarouselUpdate(title="Novo"), expected_version=1)
    monkeypatch.undo()
    assert (base / cid / "carousel.json").read_bytes() == before
    assert store.get(cid)["title"] == "Antigo" and store.get(cid)["version"] == 1
    assert not [p for p in os.listdir(base / cid) if p.startswith(".tmp_")]


def test_corrupt_json_is_skipped_in_list(base):
    cid = mk()
    (base / cid / "carousel.json").write_text("{truncado")
    ok = mk()
    assert store.get(cid) is None
    assert [x["id"] for x in store.list_summaries()] == [ok]


# ── jobs ───────────────────────────────────────────────────────────────────
def wait(job_id, timeout=3):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = jobs.get(job_id)
        if j["status"] != "running":
            return j
        time.sleep(0.01)
    raise AssertionError("job não terminou")


def test_job_steps_done_and_result():
    def target(job):
        job.step("ler", "Lendo")
        job.sub("Transcrevendo", 42)
        job.warn("aviso 1")
        job.step("roteiro", "Roteiro")
        return {"cid": "abc"}
    jid = jobs.start("criar", target, carousel_id="c" * 12)
    j = wait(jid)
    assert j["status"] == "done" and j["result"] == {"cid": "abc"}
    assert j["carousel_id"] == "c" * 12 and j["warnings"] == ["aviso 1"]
    assert [s["key"] for s in j["steps"]] == ["ler", "preparar", "roteiro", "salvar", "abrir"]
    assert all(s["state"] == "done" for s in j["steps"])
    assert isinstance(j["elapsed"], float) and j["error"] is None


def test_job_step_states_midway():
    go, seen = threading.Event(), threading.Event()

    def target(job):
        job.step("preparar")
        job.sub("Baixando", 10)
        seen.set()
        go.wait(3)
    jid = jobs.start("criar", target)
    assert seen.wait(3)
    j = jobs.get(jid)
    assert j["status"] == "running"
    assert [s["state"] for s in j["steps"]] == ["done", "active", "pending", "pending", "pending"]
    assert j["sub"] == {"label": "Baixando", "pct": 10.0}
    go.set()
    wait(jid)


def test_job_set_steps_and_unknown_step():
    def target(job):
        job.set_steps([("a", "A"), ("b", "B")])
        job.step("b")
        job.step("extra", "Extra")
    j = wait(jobs.start("x", target))
    assert [s["key"] for s in j["steps"]] == ["a", "b", "extra"]


def test_job_error():
    def target(job):
        job.step("ler")
        raise RuntimeError("falhou feio")
    j = wait(jobs.start("x", target))
    assert j["status"] == "error" and j["error"] == "falhou feio"
    assert j["steps"][0]["state"] == "error"


def test_job_cancel():
    go, started = threading.Event(), threading.Event()

    def target(job):
        job.step("ler")
        started.set()
        go.wait(3)
        job.check_cancel()
        return "nunca"
    jid = jobs.start("x", target)
    assert started.wait(3)
    assert jobs.cancel(jid) is True
    go.set()
    j = wait(jid)
    assert j["status"] == "cancelled" and j["result"] is None
    assert jobs.cancel(jid) is False
    assert jobs.cancel("nao-existe") is False


def test_job_cancel_discards_result_when_target_ignores_it():
    go, started = threading.Event(), threading.Event()

    def target(job):
        started.set()
        go.wait(3)
        return "ignorou"
    jid = jobs.start("x", target)
    started.wait(3)
    jobs.cancel(jid)
    go.set()
    j = wait(jid)
    assert j["status"] == "cancelled" and j["result"] is None


def test_job_get_returns_isolated_copy():
    go = threading.Event()

    def target(job):
        job.warn("w")
        go.wait(3)
    jid = jobs.start("x", target)
    time.sleep(0.05)
    j = jobs.get(jid)
    j["warnings"].append("mutado")
    j["steps"][0]["state"] = "zzz"
    j2 = jobs.get(jid)
    assert j2["warnings"] == ["w"] and j2["steps"][0]["state"] != "zzz"
    go.set()
    wait(jid)
    assert jobs.get("nao-existe") is None


def test_job_prune_old():
    jid = jobs.start("x", lambda job: 1)
    wait(jid)
    jobs._jobs[jid].finished = time.time() - 3601
    jobs.start("x", lambda job: 1)
    assert jobs.get(jid) is None
