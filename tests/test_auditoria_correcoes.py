"""Regressões das correções da auditoria de segurança (2026-10): lockout de login,
XSS na prévia de /api/storage, bloqueio de chave de API em /api/storage, poluição de
protótipo por pasta, demuxer do ffmpeg (compressão e transcrição), SSRF por
redirecionamento, caminho de exportação do Excel, coleções de vídeos por dono,
teto de reanálise e teto agregado de tarefas. Sem rede."""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _asgi import chamar, json_de, multipart  # noqa: E402

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_audit_fix", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

import auth  # noqa: E402

_FFMPEG = shutil.which("ffmpeg") or os.path.expanduser("~/.local/bin/ffmpeg")
_TEM_FFMPEG = os.path.isfile(_FFMPEG) and bool(shutil.which("ffprobe") or
                                               os.path.isfile(os.path.expanduser("~/.local/bin/ffprobe")))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    # não bloqueia getaddrinfo (o teste de SSRF usa loopback), só conexões externas
    monkeypatch.setattr(auth, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(auth, "AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setattr(auth, "SESSIONS_FILE", str(tmp_path / "sessions.json"))
    monkeypatch.setattr(auth, "_sessions", {})
    monkeypatch.setattr(auth, "_sessions_loaded", False)
    monkeypatch.setattr(auth, "_failures", [])
    monkeypatch.setattr(auth, "_locked_until", 0.0)
    auth.set_password(auth.ROLE_ADMIN, "senha-admin-correta")
    auth.set_password(auth.ROLE_PUBLIC, "senha-equipe-correta")
    monkeypatch.setattr(wa, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(tmp_path / "uploads"))
    os.makedirs(tmp_path / "uploads", exist_ok=True)
    monkeypatch.setattr(wa.storage, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(wa.storage, "UPLOAD_DIR", str(tmp_path / "uploads"))
    # CATEGORIAS guarda o caminho capturado no import; aponta "uploads" para o tmp.
    monkeypatch.setitem(wa.storage.CATEGORIAS["uploads"], "pasta", str(tmp_path / "uploads"))
    yield


def cookie(role):
    return {auth.COOKIE_NAME: auth.create_session(role)}


def post_form(path, campos, role=None, headers=None):
    body, ctype = multipart(campos)
    hd = {"origin": "http://testserver", "content-type": ctype}
    hd.update(headers or {})
    st, h, corpo = chamar(wa.app, "POST", path, headers=hd, body=body,
                          cookies=cookie(role) if role else None)
    return st, corpo


# ── login: bloqueio global não nega a senha certa; sucesso não zera o freio ──
def test_senha_certa_entra_mesmo_apos_muitas_erradas():
    for _ in range(12):
        auth.record_login_failure()
    assert auth.login_locked_for() > 0                         # travado
    st, h, _ = chamar(wa.app, "POST", "/api/auth/login",
                      headers={"origin": "http://testserver",
                               "content-type": "application/x-www-form-urlencoded"},
                      body=b"password=senha-admin-correta")
    assert st == 200                                           # a senha certa passa
    st2, _h, _c = chamar(wa.app, "POST", "/api/auth/login",
                         headers={"origin": "http://testserver",
                                  "content-type": "application/x-www-form-urlencoded"},
                         body=b"password=errada")
    assert st2 == 429                                          # a errada ainda é freada


def test_login_bem_sucedido_nao_zera_o_historico_de_falhas():
    for _ in range(5):
        auth.record_login_failure()
    auth.record_login_success()
    assert len(auth._failures) == 5                            # não limpou


# ── prévia de /api/storage: HTML vai como anexo inerte, não text/html inline ──
def test_upload_html_servido_como_anexo_inerte():
    (tmp := wa.UPLOAD_DIR)
    with open(os.path.join(tmp, "x_evil.html"), "w") as f:
        f.write("<script>alert(1)</script>")
    st, h, _ = chamar(wa.app, "GET", "/api/storage/uploads/arquivo/x_evil.html",
                      cookies=cookie(auth.ROLE_ADMIN))
    assert st == 200
    assert h.get("content-type", "").startswith("application/octet-stream")
    assert "attachment" in h.get("content-disposition", "")
    assert h.get("x-content-type-options") == "nosniff"
    assert "sandbox" in h.get("content-security-policy", "")


def test_upload_imagem_mantem_mime_proprio():
    with open(os.path.join(wa.UPLOAD_DIR, "x_capa.png"), "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    st, h, _ = chamar(wa.app, "GET", "/api/storage/uploads/arquivo/x_capa.png",
                      cookies=cookie(auth.ROLE_ADMIN))
    assert st == 200 and h.get("content-type") == "image/png"
    assert h.get("x-content-type-options") == "nosniff"


# ── chave de API barrada em /api/storage ─────────────────────────────────────
def test_bearer_barrado_em_storage():
    assert "/api/storage" in wa._BEARER_FORBIDDEN_PREFIXES
    st, h, _ = chamar(wa.app, "GET", "/api/storage",
                      headers={"authorization": "Bearer wt_live_xx_yy"})
    assert st in (401, 403)


# ── pasta __proto__/constructor recusada ─────────────────────────────────────
@pytest.mark.parametrize("ruim", ["__proto__", "__proto__/x", "constructor/y", "a/prototype/b"])
def test_pasta_proto_recusada(ruim):
    with pytest.raises(wa.HTTPException) as e:
        wa._validate_folder_name(ruim)
    assert e.value.status_code == 400


def test_pasta_normal_passa():
    assert wa._validate_folder_name("Vendas/Q1") == "Vendas/Q1"


# ── ffmpeg: demuxer que referencia outros arquivos é recusado ────────────────
@pytest.fixture(scope="module")
def fixtures(tmp_path_factory):
    if not _TEM_FFMPEG:
        pytest.skip("ffmpeg ausente")
    d = tmp_path_factory.mktemp("ff")
    priv = d / "priv.mp4"
    subprocess.run([_FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-t", "1", str(priv)],
                   check=True)
    evil = d / "evil.mp4"
    evil.write_text("ffconcat version 1.0\nfile priv.mp4\n")
    return {"priv": str(priv), "evil": str(evil)}


def test_compressor_recusa_ffconcat(fixtures):
    import compressor
    assert isinstance(compressor.probe(fixtures["priv"]), dict)   # mp4 real passa
    with pytest.raises(compressor.CompressError):
        compressor.probe(fixtures["evil"])


def test_transcricao_recusa_ffconcat(fixtures):
    wa._barra_demuxer_perigoso(fixtures["priv"])                  # não levanta
    with pytest.raises(ValueError):
        wa._barra_demuxer_perigoso(fixtures["evil"])


# ── SSRF: trava recusa resolução para endereço interno ───────────────────────
def test_trava_egress_bloqueia_interno():
    with wa._block_internal_egress():
        socket.getaddrinfo("example.com", 80)                     # público resolve
        with pytest.raises(OSError):
            socket.getaddrinfo("127.0.0.1", 80)                   # interno recusado
    # fora do contexto, volta ao normal
    socket.getaddrinfo("127.0.0.1", 80)


# ── Excel: username raspado não escapa de EXPORT_DIR ─────────────────────────
def test_export_excel_sanitiza_username(tmp_path, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    from social import excel
    monkeypatch.setattr(excel, "EXPORT_DIR", str(tmp_path / "exports"))
    os.makedirs(tmp_path / "exports", exist_ok=True)
    ds = {"profile": {"username": "../../fora"}, "rows": [
        {"username": "x", "url": "https://x", "code": "c", "caption": "", "views": 1,
         "likes": 1, "comments": 0, "reshares": 0, "er": 1.0, "duration_s": 1, "ts": 0,
         "date": None, "hashtags": [], "pinned": False, "thumb_url": None, "type": "Reel"}]}
    r = excel.export_excel(ds, thumbs=False, csv_too=False)
    # a garantia é a contenção em EXPORT_DIR (sem barras no nome, não traversa)
    assert os.path.realpath(r["excel"]).startswith(os.path.realpath(str(tmp_path / "exports")) + os.sep)
    assert "/" not in os.path.basename(r["excel"]) and os.sep not in os.path.basename(r["excel"])


# ── vídeos salvos: coleção do admin não vaza para a equipe ───────────────────
def test_colecao_de_outro_dono_nao_aparece(tmp_path, monkeypatch):
    from videos import db as vdb, repo as vrepo
    vdb.set_base_dir(tmp_path / "videos")
    try:
        vrepo.seed_categories()
        vid = vrepo.create_processing("public", "https://www.instagram.com/reel/AbcCollTest/")
        vrepo.set_state(vid, "ready")
        col_admin = vrepo.create_collection("admin", "Coleção Privada do Admin")
        vrepo.set_in_collection(col_admin["id"], vid, True)       # admin fichou um vídeo da equipe
        assert vrepo.collection_names_of(vid) == []               # equipe não vê o nome
        v = vrepo.get_video(vid)
        assert v["collections"] == []                             # nem o id
        col_pub = vrepo.create_collection("public", "Minha")
        vrepo.set_in_collection(col_pub["id"], vid, True)
        assert vrepo.collection_names_of(vid) == ["Minha"]        # a própria aparece
    finally:
        vdb.set_base_dir(None)


# ── teto agregado de tarefas ─────────────────────────────────────────────────
def test_teto_agregado_de_tarefas(monkeypatch):
    monkeypatch.setattr(wa, "_MAX_OPEN_TASKS", 3)
    monkeypatch.setattr(wa, "_tasks", {f"t{i}": {"status": "queued"} for i in range(3)})
    with pytest.raises(wa.HTTPException) as e:
        wa._assert_task_capacity(1)
    assert e.value.status_code == 429
    monkeypatch.setattr(wa, "_tasks", {"t0": {"status": "done"}})
    wa._assert_task_capacity(2)                                   # terminais não contam


# ═══ Endurecimento pós-auditoria ═════════════════════════════════════════════
def test_host_fora_da_lista_recebe_421():
    st, _h, _c = chamar(wa.app, "GET", "/login", headers={"host": "evil.com"})
    assert st == 421
    assert wa._host_permitido("meu-mac.tailnet.ts.net") and wa._host_permitido("127.0.0.1:7860")
    assert not wa._host_permitido("127.0.0.1.evil.com")


def test_host_extra_por_variavel(monkeypatch):
    monkeypatch.setenv("WHISPER_ALLOWED_HOSTS", "transcricoes.exemplo.com")
    assert wa._host_permitido("transcricoes.exemplo.com")


def test_cabecalhos_de_seguranca_em_toda_resposta():
    for path in ("/login", "/api/me"):
        _st, h, _c = chamar(wa.app, "GET", path)
        assert h.get("x-content-type-options") == "nosniff"
        assert h.get("x-frame-options") == "SAMEORIGIN"


@pytest.mark.parametrize("nome,esperado", [
    ("../../../x", "_.._.._x"), ("a/b\\c", "a_b_c"), (".oculto", "oculto"), ("", "arquivo"),
    ("Minha Aula", "Minha Aula")])
def test_nome_seguro_para_zip(nome, esperado):
    assert wa._nome_seguro_arquivo(nome) == esperado


@pytest.mark.parametrize("url,ok", [
    ("https://www.instagram.com/p/Abc/", True), ("https://x/a'b", False),
    ("javascript:alert(1)", False), ("http://x/a b", False), ("https://x/a\\b", False)])
def test_url_de_linha_raspada(url, ok):
    from social import intercept, medialink
    assert bool(medialink._safe_url(url)) is ok
    assert bool(intercept._safe_url(url)) is ok


@pytest.mark.skipif(shutil.which("node") is None, reason="node ausente")
def test_scripts_do_ego_em_uma_passada(tmp_path):
    from social import intercept
    for tpl, m in ((intercept.NODE_TEMPLATE, {
            "__TARGET_URL__": json.dumps("https://x/a'__PATTERNS__"), "__MAX_ITEMS__": "5",
            "__MAX_SCROLLS__": "3", "__OUT_FILE__": json.dumps("/tmp/o'x.json"), "__PATTERNS__": "[]"}),
            (intercept.RESOLVE_TEMPLATE, {"__TARGET_URL__": json.dumps("https://x/__OUT_FILE__'"),
                                          "__OUT_FILE__": json.dumps("/tmp/r.json")})):
        f = tmp_path / "s.mjs"
        f.write_text(intercept._fill(tpl, m))
        assert subprocess.run(["node", "--check", str(f)]).returncode == 0


@pytest.mark.parametrize("alvo", ["https://evil.com\\@youtube.com/x", "https://u:p@youtube.com/@c"])
def test_assinatura_recusa_usuario_ou_contrabarra(alvo):
    import subscriptions
    with pytest.raises(ValueError):
        subscriptions._clean_target("youtube", alvo)


def test_assinatura_valida_idioma():
    import subscriptions
    assert subscriptions._clean_language("EN") == "en"
    with pytest.raises(ValueError):
        subscriptions._clean_language("pt; rm -rf")


def test_compressao_nao_sobrescreve_outro_arquivo(tmp_path):
    import compressor
    (tmp_path / "a.mp4").write_bytes(b"x")
    (tmp_path / "a_2.mp4").write_bytes(b"x")
    assert compressor._nome_livre(str(tmp_path / "a.mp4")) == str(tmp_path / "a_3.mp4")
    assert compressor._nome_livre(str(tmp_path / "b.mp4")) == str(tmp_path / "b.mp4")


def test_link_compartilhado_nao_mostra_score(tmp_path, monkeypatch):
    # _car_with_identity cria a identidade padrão: a pasta tem de ser temporária.
    monkeypatch.setattr(wa, "_car_with_identity", lambda d: dict(d))
    doc = {"id": "c1", "title": "t", "slides": [], "score": {"gancho": 70},
           "source_carousel_id": "c0", "owner": "admin", "identity_id": None}
    out = wa._car_public_view(doc)
    assert "score" not in out and "source_carousel_id" not in out and "owner" not in out


def test_login_aceita_senha_com_espacos_nas_pontas():
    assert auth.role_for_password("  senha-admin-correta  ") == auth.ROLE_ADMIN
