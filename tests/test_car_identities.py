"""Carrosséis v2: dono, lixeira e identidades (carousel.store + carousel.identities)."""
import time

import pytest

from carousel import identities, store
from carousel.schema import CarouselUpdate


@pytest.fixture(autouse=True)
def base(tmp_path):
    store.set_base_dir(tmp_path / "carousels")
    yield tmp_path / "carousels"
    store.set_base_dir(None)


def mk(**kw):
    doc = {"title": "T", "status": "pronto", "style": "editorial", "format": "4:5",
           "slides": [{"id": "s1", "kind": "capa", "title": "Oi", "body": "", "image": None}]}
    doc.update(kw)
    return store.create(doc)


# ── dono e lixeira ─────────────────────────────────────────────────────────
def test_lista_filtra_por_dono_e_doc_antigo_e_do_admin():
    a = mk()                      # sem owner: anterior ao v2
    p = mk(owner="public")
    assert {i["id"] for i in store.list_summaries()} == {a, p}
    assert [i["id"] for i in store.list_summaries(owner="public")] == [p]
    assert [i["id"] for i in store.list_summaries(owner="admin")] == [a]
    assert store.owner_of(store.get(a)) == "admin"


def test_lixeira_some_da_lista_e_restaura():
    cid = mk(share={"enabled": True, "token": "tok-abcdefgh", "copies": 0})
    store.soft_delete(cid)
    assert store.list_summaries() == []
    assert store.list_summaries(include_deleted=True)[0]["deleted_at"]
    assert store.by_share_token("tok-abcdefgh") is None          # link morre junto
    assert store.restore(cid) is True
    assert [i["id"] for i in store.list_summaries()] == [cid]
    assert store.restore(cid) is False


def test_purga_so_o_que_passou_do_prazo():
    velho, novo = mk(), mk()
    store.soft_delete(velho)
    store.soft_delete(novo)
    doc = store.get(velho)
    doc["deleted_at"] = time.time() - store.TRASH_TTL - 10
    store._write(velho, doc)
    assert store.purge_trash() == [velho]
    assert store.get(velho) is None and store.get(novo) is not None


def test_duplicar_troca_o_dono_e_tira_da_lixeira():
    cid = mk(owner="admin")
    novo = store.duplicate(cid, owner="public")
    assert store.get(novo)["owner"] == "public" and store.get(novo)["deleted_at"] is None


def test_update_aceita_look_tom_e_corta_hashtags():
    cid = mk()
    store.update(cid, CarouselUpdate(tone="viral", look={"bg": "#112233", "gap": 40},
                                     hashtags=list("abcdefg")))
    d = store.get(cid)
    assert d["tone"] == "viral" and d["look"]["bg"] == "#112233" and d["look"]["gap"] == 40
    assert d["hashtags"] == list("abcde")


def test_update_rejeita_look_fora_da_faixa():
    with pytest.raises(Exception):
        CarouselUpdate(look={"titleSize": 300})
    with pytest.raises(Exception):
        CarouselUpdate(tone="raivoso")


# ── identidades ────────────────────────────────────────────────────────────
def test_sempre_existe_uma_padrao_por_dono():
    a = identities.ensure_default("admin")
    p = identities.ensure_default("public")
    assert a["id"] != p["id"] and a["is_default"] and p["is_default"]
    assert identities.ensure_default("admin")["id"] == a["id"]


def test_criar_validar_e_trocar_padrao():
    nova = identities.create("admin", "Ana Silva", "@anasilva")
    assert nova["handle"] == "anasilva"
    with pytest.raises(identities.IdentityError):
        identities.create("admin", "  ", "x")
    with pytest.raises(identities.IdentityError):
        identities.create("admin", "Ana", "ana silva")
    identities.update("admin", nova["id"], is_default=True)
    lst = identities.list_for("admin")
    assert lst[0]["id"] == nova["id"] and sum(d["is_default"] for d in lst) == 1


def test_editar_identidade_muda_todos_os_carrosseis_ligados():
    ident = identities.create("admin", "Ana", "ana")
    c1, c2 = mk(identity_id=ident["id"]), mk(identity_id=ident["id"])
    identities.update("admin", ident["id"], name="Ana Mentoria", handle="ana.mentoria")
    for cid in (c1, c2):
        assert identities.resolve(store.get(cid))["name"] == "Ana Mentoria"
    assert next(d for d in identities.list_for("admin") if d["id"] == ident["id"])["count"] == 2


def test_excluir_reatribui_e_nao_deixa_ficar_sem_nenhuma():
    um = identities.ensure_default("public")
    dois = identities.create("public", "Equipe", "equipe")
    cid = mk(owner="public", identity_id=dois["id"])
    with pytest.raises(identities.IdentityError):
        identities.delete("public", dois["id"], reassign_to=dois["id"])
    assert identities.delete("public", dois["id"], reassign_to=um["id"]) == 1
    assert store.get(cid)["identity_id"] == um["id"]
    with pytest.raises(identities.IdentityError):
        identities.delete("public", um["id"], reassign_to=um["id"])


def test_dono_nao_mexe_na_identidade_do_outro():
    p = identities.create("public", "Equipe", "eq")
    with pytest.raises(KeyError):
        identities.update("admin", p["id"], name="X")
    cid = mk(owner="admin", identity_id=p["id"])          # referência cruzada inválida
    assert identities.resolve(store.get(cid))["id"] == identities.ensure_default("admin")["id"]


def test_migra_identidade_embutida_dos_carrosseis_antigos():
    c1 = mk(identity={"name": "Ana", "handle": "@ana"})
    c2 = mk(identity={"name": "Ana", "handle": "ana"})
    c3 = mk(identity={"name": "", "handle": ""})
    assert identities.migrate_embedded() == 3
    i1, i2, i3 = (store.get(c)["identity_id"] for c in (c1, c2, c3))
    assert i1 == i2 and identities.get(i1)["handle"] == "ana"
    assert i3 == identities.ensure_default("admin")["id"]
    assert identities.migrate_embedded() == 0
