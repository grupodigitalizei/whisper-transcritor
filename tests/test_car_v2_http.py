"""Carrosséis v2 por HTTP (middleware + rotas reais, sem rede): dono, identidades, lixeira,
fonte, Configurações de IA (só admin, sem chave em claro), testar prompt e relatório de uso.

Usa o cliente ASGI mínimo de tests/_asgi.py (o venv não tem httpx). IA simulada (FakeLLM).
"""
import importlib.util
import json
import os
import socket
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _asgi import chamar, json_de, multipart  # noqa: E402

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_car_v2_http", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

import auth  # noqa: E402
from carousel import aiconfig, jobs, secretbox  # noqa: E402

TEXTO = ("Dormir bem muda tudo. Horário fixo para deitar e acordar ajuda o corpo. "
         "Sem tela na última hora antes de dormir. Quarto escuro e silencioso. "
         "Cafeína só pela manhã. Luz do sol logo cedo regula o relógio do corpo.")


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    for k in ("CARROSSEL_IMAGEM_PROVIDER", "ANTHROPIC_API_KEY", "GAMMA_API_KEY", "SMTP_HOST"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(auth, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(auth, "AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setattr(auth, "SESSIONS_FILE", str(tmp_path / "sessions.json"))
    monkeypatch.setattr(auth, "_sessions", {})
    monkeypatch.setattr(auth, "_sessions_loaded", False)
    wa.carousel_store.set_base_dir(tmp_path / "carousels")
    aiconfig.set_base_dir(tmp_path / "carousels")
    secretbox.set_base_dir(tmp_path)
    monkeypatch.setattr(wa, "_car_render_module", lambda: None)
    monkeypatch.setattr(wa, "_car_render_cache", (0.0, None))
    yield
    from conftest import _esperar_jobs
    _esperar_jobs()                 # job ainda rodando gravaria na pasta real depois do reset
    wa.carousel_store.set_base_dir(wa.CAROUSELS_DIR)
    aiconfig.set_base_dir(None)
    secretbox.set_base_dir(None)


def cookie(role):
    return {auth.COOKIE_NAME: auth.create_session(role)}


def req(role, method, path, js=None, body=b"", ctype=None):
    headers = {"origin": "http://testserver"}
    if js is not None:
        body = json.dumps(js).encode()
        headers["content-type"] = "application/json"
    elif ctype:
        headers["content-type"] = ctype
    st, h, corpo = chamar(wa.app, method, path, headers=headers, body=body,
                          cookies=cookie(role) if role else None)
    try:
        dados = json_de(corpo) if corpo and "json" in h.get("content-type", "") else corpo
    except ValueError:
        dados = corpo
    return st, dados


def criar(role, **campos):
    form = {"text": TEXTO, "image_source": "none", "style": "editorial", "format": "4:5",
            "source_type": "text", "whisper_model": "turbo", "whisper_language": "pt"}
    form.update(campos)
    body, ct = multipart(form)
    st, r = req(role, "POST", "/api/carousel", body=body, ctype=ct)
    assert st == 202, r
    t0 = time.time()
    while time.time() - t0 < 15:
        st, j = req(role, "GET", f"/api/carousel/job/{r['job_id']}")
        assert st == 200, j
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "done", j
    return j["carousel_id"]


# ── dono ────────────────────────────────────────────────────────────────────
def test_equipe_cria_e_ve_so_os_dela_admin_ve_todos():
    do_admin = criar("admin")
    da_equipe = criar("public")
    st, lst = req("public", "GET", "/api/carousel")
    assert st == 200 and [i["id"] for i in lst] == [da_equipe]
    assert lst[0]["owner"] == "public" and lst[0]["identity"]["name"]
    st, lst = req("admin", "GET", "/api/carousel")
    assert {i["id"] for i in lst} == {do_admin, da_equipe}
    # a equipe não abre, edita, baixa nem apaga o do admin (404: não revela que existe)
    for metodo, path in (("GET", ""), ("DELETE", ""), ("GET", "/fonte"), ("POST", "/duplicate"),
                         ("GET", "/export?fmt=zip")):
        st, _ = req("public", metodo, f"/api/carousel/{do_admin}{path}")
        assert st == 404, (metodo, path, st)
    st, _ = req("admin", "GET", f"/api/carousel/{da_equipe}")
    assert st == 200


def test_job_de_criacao_so_para_o_dono():
    body, ct = multipart({"text": TEXTO, "image_source": "none", "source_type": "text",
                          "whisper_model": "turbo", "whisper_language": "pt"})
    st, r = req("admin", "POST", "/api/carousel", body=body, ctype=ct)
    st, _ = req("public", "GET", f"/api/carousel/job/{r['job_id']}")
    assert st == 404
    st, _ = req("public", "POST", f"/api/carousel/job/{r['job_id']}/cancel")
    assert st == 404


def test_carrossel_novo_tem_campos_v2_e_fonte():
    cid = criar("public", notes="minhas anotações", tone="direto")
    st, doc = req("public", "GET", f"/api/carousel/{cid}")
    assert doc["owner"] == "public" and doc["tone"] == "direto" and doc["look"] == {}
    assert doc["identity_id"] and doc["identity"]["id"] == doc["identity_id"]
    assert doc["slides"][0]["kind"] == "capa" and doc["slides"][-1]["kind"] == "cta"
    st, f = req("public", "GET", f"/api/carousel/{cid}/fonte")
    assert st == 200 and f["source"]["type"] == "text" and f["notes"] == "minhas anotações"
    assert f["generated"]["tone"] == "direto" and f["generated"]["slides"] == len(doc["slides"])


# ── identidades ─────────────────────────────────────────────────────────────
def test_identidades_por_papel_e_edicao_reflete_nos_carrosseis():
    st, nova = req("public", "POST", "/api/carousel-identities", js={"name": "Equipe Saúde", "handle": "@saude"})
    assert st == 200 and nova["handle"] == "saude"
    cid = criar("public", identity_id=nova["id"])
    st, _ = req("public", "PATCH", f"/api/carousel-identities/{nova['id']}", js={"name": "Saúde em Dia"})
    st, doc = req("public", "GET", f"/api/carousel/{cid}")
    assert doc["identity"]["name"] == "Saúde em Dia"
    # o admin não usa identidade da equipe no carrossel dele, nem a equipe a do admin
    body, ct = multipart({"text": TEXTO, "image_source": "none", "identity_id": nova["id"],
                          "whisper_model": "turbo", "whisper_language": "pt"})
    st, _ = req("admin", "POST", "/api/carousel", body=body, ctype=ct)
    assert st == 400
    st, _ = req("public", "GET", "/api/carousel-identities?owner=admin")
    assert st == 403
    st, lst = req("admin", "GET", "/api/carousel-identities?owner=public")
    assert st == 200 and any(i["id"] == nova["id"] for i in lst)
    # validação e exclusão com reatribuição
    st, e = req("public", "POST", "/api/carousel-identities", js={"name": " ", "handle": ""})
    assert st == 400 and "nome" in e["detail"].lower()
    assert next(i for i in lst if i["id"] == nova["id"])["is_default"]   # a primeira vira a padrão
    st, outra = req("public", "POST", "/api/carousel-identities", js={"name": "Outra", "handle": "outra"})
    st, e = chamar_delete("public", f"/api/carousel-identities/{nova['id']}", {"reassign_to": nova["id"]})
    assert st == 400
    st, r = chamar_delete("public", f"/api/carousel-identities/{nova['id']}", {"reassign_to": outra["id"]})
    assert st == 200 and r["moved"] == 1
    st, doc = req("public", "GET", f"/api/carousel/{cid}")
    assert doc["identity_id"] == outra["id"] and doc["identity"]["name"] == "Outra"
    st, lst = req("public", "GET", "/api/carousel-identities")
    assert [i["id"] for i in lst] == [outra["id"]] and lst[0]["is_default"]   # a padrão passou para a outra
    st, e = chamar_delete("public", f"/api/carousel-identities/{outra['id']}", {"reassign_to": outra["id"]})
    assert st == 400                                      # sempre fica ≥ 1


def chamar_delete(role, path, js):
    return req(role, "DELETE", path, js=js)


# ── lixeira e compartilhamento ──────────────────────────────────────────────
def test_lixeira_com_desfazer_e_link_compartilhado():
    cid = criar("public")
    st, s = req("public", "POST", f"/api/carousel/{cid}/share", js={"enabled": True})
    assert st == 200 and s["url"] == "/c/" + s["token"]
    st, pub = req("admin", "GET", f"/api/carousel-share/{s['token']}")
    assert st == 200 and "source" not in pub and "owner" not in pub and "identity_id" not in pub
    st, r = req("public", "DELETE", f"/api/carousel/{cid}")
    assert st == 200 and r["deleted_at"]
    st, _ = req("public", "GET", f"/api/carousel/{cid}")
    assert st == 404
    st, _ = req("admin", "GET", f"/api/carousel-share/{s['token']}")
    assert st == 404                                      # excluir derruba o link
    st, _ = req("public", "POST", f"/api/carousel/{cid}/restore")
    assert st == 200
    st, _ = req("public", "GET", f"/api/carousel/{cid}")
    assert st == 200


def test_paginas_v2():
    for path in ("/carrosseis", "/carrosseis/novo", "/carrosseis/abcdef012345", "/c/tokenvalido123"):
        st, corpo = req("public", "GET", path)
        assert st == 200 and b'id="card-carousel"' in corpo, path
    st, _ = req("public", "GET", "/admin/ia")
    assert st == 303
    st, corpo = req("admin", "GET", "/admin/ia/uso")
    assert st == 200 and b'car-admin.js' in corpo


# ── Configurações de IA ─────────────────────────────────────────────────────
def test_admin_ia_so_admin_e_chave_nunca_volta_em_claro():
    st, _ = req("public", "GET", "/api/admin/ia")
    assert st == 403
    st, cfg = req("admin", "GET", "/api/admin/ia")
    assert st == 200 and cfg["text"]["provider"] and cfg["budget"]["alert_at_pct"] in (50, 80, 90)
    chave = "sk-ant-api03-TESTE-0123456789abcdef"
    st, cfg = req("admin", "PUT", "/api/admin/ia", js={"text": {"key": chave}})
    assert st == 200 and cfg["text"]["key_set"] and cfg["text"]["key_last4"] == "cdef"
    assert chave not in json.dumps(cfg)
    bruto = open(aiconfig.config_path(), encoding="utf-8").read()
    assert chave not in bruto                              # cifrada em repouso
    assert oct(os.stat(aiconfig.config_path()).st_mode & 0o777) == "0o600"
    st, status = req("public", "GET", "/api/carousel/ai-status")
    assert st == 200 and chave not in json.dumps(status) and status["text"]["ok"]
    st, e = req("admin", "PUT", "/api/admin/ia", js={"budget": {"alert_at_pct": 33}})
    assert st == 400


def test_testar_prompt_usa_rascunho_e_registra_uso():
    cid = criar("admin")
    st, cfg = req("admin", "GET", "/api/admin/ia")
    rascunho = cfg["text"]["script_prompt"] + "\n{{variavel_inventada}}"
    st, r = req("admin", "POST", "/api/admin/ia/testar-prompt",
                js={"campo": "script", "prompt": rascunho, "carousel_id": cid, "tom": "viral", "compare": True})
    assert st == 200, r
    assert r["result"]["type"] == "script" and r["result"]["slides"]
    assert "{{variavel_inventada}}" in r["final_prompt"] and "variavel_inventada" in str(r["unknown_vars"])
    assert any(c["id"] for c in r["checks"]) and "compare" in r
    st, img = req("admin", "POST", "/api/admin/ia/testar-prompt",
                  js={"campo": "image", "prompt": cfg["image"]["prompt"], "carousel_id": cid})
    assert st == 200 and img["result"]["type"] == "image" and img["usage"]["units"] == 0
    st, uso = req("admin", "GET", "/api/admin/ia/uso?dias=7&feature=Teste%20de%20prompt")
    assert st == 200 and uso["totals"]["text"] >= 2       # rascunho + versão em uso
    st, _ = req("public", "POST", "/api/admin/ia/testar-prompt",
                js={"campo": "script", "prompt": "x", "carousel_id": cid})
    assert st == 403


def test_relatorio_de_uso_bate_entre_cards_serie_e_pessoas():
    criar("admin")
    criar("public")
    st, r = req("admin", "GET", "/api/admin/ia/uso?dias=30")
    assert st == 200
    assert len(r["series"]) == 30 and r["range"]["bucket"] == "day"
    soma_serie = sum(x["total"] for x in r["series"])
    soma_pessoas = sum(p["total"] for p in r["people"])
    soma_cards = sum(r["cards"][k]["uses"] for k in ("text", "image", "transcribe"))
    assert soma_serie == soma_pessoas == soma_cards == r["totals"]["total"] >= 2
    assert {p["label"] for p in r["people"]} <= {"Administrador", "Equipe"}
    st, so_equipe = req("admin", "GET", "/api/admin/ia/uso?dias=30&user=public")
    assert [p["user"] for p in so_equipe["people"]] == ["public"]
    assert so_equipe["budget"] == r["budget"]             # limite do mês não muda com filtros
    st, _ = req("admin", "GET", "/api/admin/ia/uso?dias=15")
    assert st == 400


def test_acoes_de_ia_do_editor_registram_uso_por_recurso():
    cid = criar("public")
    st, doc = req("public", "GET", f"/api/carousel/{cid}")
    sid = doc["slides"][0]["id"]
    assert req("public", "POST", f"/api/carousel/{cid}/ai/rewrite", js={"slide_id": sid, "action": "melhorar"})[0] == 200
    assert req("public", "POST", f"/api/carousel/{cid}/ai/caption", js={"tone": "historia"})[0] == 200
    assert req("public", "POST", f"/api/carousel/{cid}/ai/covers")[0] == 200
    st, o = req("public", "POST", f"/api/carousel/{cid}/ai/optimize", js={"tone": "viral"})
    assert st == 200 and len(o["slides"]) == len(doc["slides"])
    st, uso = req("admin", "GET", "/api/admin/ia/uso?dias=7&user=public")
    por = {}
    for e in wa.carousel_usage.load_events():
        por[e["feature"]] = por.get(e["feature"], 0) + 1
    for f in ("Gerar carrossel", "Ações da aba IA", "Legenda", "Capas alternativas", "Reescrever carrossel"):
        assert por.get(f), f


# ── correções da auditoria de segurança ─────────────────────────────────────
def _biblioteca(tmp_path, monkeypatch, nome, visibilidade):
    monkeypatch.setattr(wa, "RESULTS_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(wa, "HISTORY_FILE", str(tmp_path / "history.json"))
    base = nome.rsplit(".", 1)[0]
    d = tmp_path / "results" / base
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{base}.txt").write_text(TEXTO + " Conteúdo da biblioteca.", encoding="utf-8")
    (tmp_path / "history.json").write_text(json.dumps([{"file": nome, "visibility": visibilidade}]),
                                           encoding="utf-8")
    wa._configure_carousel()


def test_equipe_nao_le_transcricao_privada_da_biblioteca(tmp_path, monkeypatch):
    _biblioteca(tmp_path, monkeypatch, "ig_segredo.mp4", "private")
    body, ct = multipart({"text": "", "transcript_from": "ig_segredo.mp4", "image_source": "none",
                          "whisper_model": "turbo", "whisper_language": "pt"})
    st, e = req("public", "POST", "/api/carousel", body=body, ctype=ct)
    assert st == 400 and e["detail"] == "Transcrição não encontrada na biblioteca."
    corpo2, ct2 = multipart({"text": "", "transcript_from": "nao_existe.mp4", "image_source": "none",
                             "whisper_model": "turbo", "whisper_language": "pt"})
    st2, e2 = req("public", "POST", "/api/carousel", body=corpo2, ctype=ct2)
    assert (st2, e2["detail"]) == (st, e["detail"])       # não revela se o arquivo existe
    st, r = req("admin", "POST", "/api/carousel", body=body, ctype=ct)
    assert st == 202                                      # o admin vê tudo


def test_equipe_le_transcricao_publica_da_biblioteca(tmp_path, monkeypatch):
    _biblioteca(tmp_path, monkeypatch, "aula.mp4", "public")
    cid = criar("public", text="", transcript_from="aula.mp4", source_type="")
    st, f = req("public", "GET", f"/api/carousel/{cid}/fonte")
    assert st == 200 and "Conteúdo da biblioteca" in f["transcript"]["text"]


def test_copia_pelo_link_nao_leva_a_fonte_nem_assets_fora_dos_slides():
    cid = criar("admin", notes="anotacao privada do admin")
    wa.carousel_store.save_asset(cid, b"\x89PNG\r\n\x1a\n" + b"\x00" * 40, "frame", "png")   # não usado
    usado = wa.carousel_store.save_asset(cid, b"\x89PNG\r\n\x1a\n" + b"\x01" * 40, "up", "png")
    wa.carousel_store.patch_server(cid, lambda d: d["slides"][0].update(image=usado))
    st, s = req("admin", "POST", f"/api/carousel/{cid}/share", js={"enabled": True})
    tok = s["token"]
    nao_usado = [a for a in wa.carousel_store.list_assets(cid) if a.startswith("frame-")][0]
    assert req("public", "GET", f"/api/carousel-share/{tok}/assets/{usado}")[0] == 200
    assert req("public", "GET", f"/api/carousel-share/{tok}/assets/{nao_usado}")[0] == 404
    st, r = req("public", "POST", f"/api/carousel-share/{tok}/copy")
    assert st == 200
    novo = r["id"]
    st, doc = req("public", "GET", f"/api/carousel/{novo}")
    assert doc["owner"] == "public" and doc["slides"][0]["image"] == usado
    for campo in ("analysis", "score"):
        assert not doc.get(campo), campo
    assert doc["usage"] == {} and doc["generated"] == {} and doc["source"]["type"] == "shared_copy"
    st, f = req("public", "GET", f"/api/carousel/{novo}/fonte")
    assert "anotacao privada" not in json.dumps(f) and f["transcript"]["text"] == ""
    assert os.listdir(wa.carousel_store.inputs_dir(novo)) == []
    assert wa.carousel_store.list_assets(novo) == [usado]


def test_chave_de_api_v1_nao_mexe_em_carrosseis_nem_nas_configuracoes(tmp_path, monkeypatch):
    import apikeys
    from collections import deque
    monkeypatch.setattr(apikeys, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(apikeys, "KEYS_FILE", str(tmp_path / "api_keys.json"))
    for k, v in (("_keys", {}), ("_loaded", False), ("_file_mtime", 0.0), ("_dirty", False),
                 ("_last_flush", 0.0), ("_rate", {}), ("_invalid", []), ("_invalid_locked_until", 0.0),
                 ("_usage", deque(maxlen=200))):
        monkeypatch.setattr(apikeys, k, v)
    _rec, chave = apikeys.create_key("teste")
    for metodo, path in (("GET", "/api/admin/ia"), ("PUT", "/api/admin/ia"), ("GET", "/api/carousel"),
                         ("GET", "/api/carousel-identities"), ("GET", "/api/carousel-share/tok")):
        st, _h, _b = chamar(wa.app, metodo, path, headers={"Authorization": f"Bearer {chave}"})
        assert st == 403, (metodo, path, st)


def test_limite_de_criacoes_simultaneas_por_papel(monkeypatch):
    class _J:
        def __init__(self, st):
            self.st = st
    monkeypatch.setattr(wa, "_car_job_owner", {"a": "public", "b": "public", "c": "public", "d": "admin"})
    monkeypatch.setattr(wa.carousel_jobs, "get", lambda jid: {"status": "running"})
    body, ct = multipart({"text": TEXTO, "image_source": "none", "whisper_model": "turbo", "whisper_language": "pt"})
    st, e = req("public", "POST", "/api/carousel", body=body, ctype=ct)
    assert st == 429 and "criados" in e["detail"]


def test_vaga_reservada_antes_do_upload_fecha_a_corrida(monkeypatch):
    """Uploads cedem o loop: a vaga é reservada antes deles, então POSTs simultâneos contam."""
    monkeypatch.setattr(wa, "_car_job_owner", {})
    monkeypatch.setattr(wa, "_car_slots", {"x1": "public", "x2": "public", "x3": "public"})
    body, ct = multipart({"text": TEXTO, "image_source": "none", "whisper_model": "turbo", "whisper_language": "pt"})
    st, _ = req("public", "POST", "/api/carousel", body=body, ctype=ct)
    assert st == 429
    st, _ = req("admin", "POST", "/api/carousel", body=body, ctype=ct)
    assert st == 202                                      # o teto é por papel
    assert set(wa._car_slots) == {"x1", "x2", "x3"}       # a vaga do admin foi liberada


def test_geracao_de_imagens_respeita_o_mesmo_teto(monkeypatch):
    cid = criar("public")
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    monkeypatch.setattr(wa, "_car_slots", {"x1": "public", "x2": "public", "x3": "public"})
    st, _ = req("public", "POST", f"/api/carousel/{cid}/images/generate", js={})
    assert st == 429
    assert req("public", "GET", f"/api/carousel/{cid}")[1]["status"] == "pronto"
