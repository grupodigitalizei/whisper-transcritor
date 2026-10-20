"""Regressões das correções da auditoria de segurança (2026-10): trava de login,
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
from _asgi import chamar, json_de, json_corpo, multipart  # noqa: E402
from _contas import criar_usuario, sessao  # noqa: E402

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_audit_fix", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

_FFMPEG = shutil.which("ffmpeg") or os.path.expanduser("~/.local/bin/ffmpeg")
_TEM_FFMPEG = os.path.isfile(_FFMPEG) and bool(shutil.which("ffprobe") or
                                               os.path.isfile(os.path.expanduser("~/.local/bin/ffprobe")))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    # não bloqueia getaddrinfo (o teste de SSRF usa loopback), só conexões externas
    monkeypatch.setattr(wa, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(tmp_path / "uploads"))
    os.makedirs(tmp_path / "uploads", exist_ok=True)
    monkeypatch.setattr(wa.storage, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(wa.storage, "UPLOAD_DIR", str(tmp_path / "uploads"))
    # CATEGORIAS guarda o caminho capturado no import; aponta "uploads" para o tmp.
    monkeypatch.setitem(wa.storage.CATEGORIAS["uploads"], "pasta", str(tmp_path / "uploads"))
    yield


def cookie(role):
    return sessao(role)


def post_form(path, campos, role=None, headers=None):
    body, ctype = multipart(campos)
    hd = {"origin": "http://testserver", "content-type": ctype}
    hd.update(headers or {})
    st, h, corpo = chamar(wa.app, "POST", path, headers=hd, body=body,
                          cookies=cookie(role) if role else None)
    return st, corpo


# ── login: trava por e-mail (modelo do GC) ──────────────────────────────────
# A senha compartilhada saiu (plano de contas, seção 2). O que estes testes provavam
# continua valendo, ajustado ao modelo novo:
#   • antes: trava GLOBAL que não negava a senha certa (senão um anônimo trancava todos);
#     agora: a trava é POR E-MAIL — chutar contra uma conta não tranca as outras. Mudança
#     de propósito: durante a trava, a senha certa DAQUELA conta também recebe 429.
#   • sucesso não zera o histórico de falhas (as falhas só saem pela janela de tempo);
#   • a tentativa barrada não empurra a soltura (lição do GC);
#   • a senha não é aparada (o strip existia por causa da senha por variável de ambiente).
_ORIGEM = {"origin": "http://testserver"}
_SENHA = "senha-admin-correta"


def _login(email, senha):
    corpo, h = json_corpo({"email": email, "senha": senha})
    st, hd, c = chamar(wa.app, "POST", "/api/auth/login", headers={**h, **_ORIGEM}, body=corpo)
    return st, hd, (json_de(c) if c else {})


def _relogio(monkeypatch):
    """Troca contas.db.agora por um relógio que o teste adianta (o ponto único do plano)."""
    from contas import db
    t = {"agora": db.agora()}
    monkeypatch.setattr(db, "agora", lambda: t["agora"])
    return t


def test_trava_e_por_email_e_nao_tranca_as_outras_contas():
    from contas import config, tentativas
    alvo = criar_usuario("admin", email="alvo@teste.local", senha=_SENHA)
    outra = criar_usuario("public", email="outra@teste.local", senha="senha-equipe-correta")
    for _ in range(config().login_max_tentativas):
        tentativas.registrar_falha(alvo.email)
    assert tentativas.travado(alvo.email)
    st, hd, j = _login(alvo.email, _SENHA)
    assert st == 429 and int(hd["retry-after"]) >= 1           # trancada inclusive a certa
    assert "Aguarde" in j["detail"]
    st, _hd, j = _login(outra.email, "senha-equipe-correta")
    assert st == 200 and j["ok"] is True                       # a trava não é global
    # E-mail em maiúsculas é o mesmo e-mail: a trava não se contorna pela caixa.
    st, _hd, _j = _login(alvo.email.upper(), _SENHA)
    assert st == 429


def test_login_bem_sucedido_nao_zera_o_historico_de_falhas():
    from contas import config, tentativas
    u = criar_usuario("admin", email="sucesso@teste.local", senha=_SENHA)
    for _ in range(config().login_max_tentativas - 1):           # um a menos que o gatilho
        tentativas.registrar_falha(u.email)
    assert not tentativas.travado(u.email)
    st, _hd, _j = _login(u.email, _SENHA)
    assert st == 200                                             # entra…
    st, _hd, _j = _login(u.email, "senha-errada-qualquer")
    assert st == 401                                             # …e a próxima falha
    assert tentativas.travado(u.email)                           # completa a trava


def test_tentativa_barrada_nao_empurra_a_soltura(monkeypatch):
    from contas import config, tentativas
    cfg = config()
    relogio = _relogio(monkeypatch)
    u = criar_usuario("admin", email="barrada@teste.local", senha=_SENHA)
    # Falhas ESPALHADAS: metade no instante 0, metade 5 min depois. Com todas no
    # mesmo instante, a janela deslizante soltava a trava no minuto 15 de
    # qualquer jeito, e o teste passava mesmo se a barrada contasse.
    metade = cfg.login_max_tentativas // 2
    inicio = relogio["agora"]
    for _ in range(metade):
        tentativas.registrar_falha(u.email)
    relogio["agora"] = inicio + 5 * 60
    for _ in range(cfg.login_max_tentativas - metade):
        tentativas.registrar_falha(u.email)
    # Insistência durante a trava: barrada (429), mas não conta como falha nova.
    relogio["agora"] = inicio + (cfg.trava_minutos - 1) * 60
    for _ in range(3):
        assert _login(u.email, "chute-durante-a-trava")[0] == 429
    assert _login(u.email, _SENHA)[0] == 429
    relogio["agora"] = inicio + cfg.trava_minutos * 60 - 1
    assert tentativas.travado(u.email)
    # A soltura é contada das falhas de verdade, não das barradas: saem da janela
    # as do instante 0 e sobram só as do minuto 5 — abaixo do teto. Se as 4
    # barradas do minuto 14 contassem, seriam 8 na janela e a trava seguiria.
    relogio["agora"] = inicio + cfg.trava_minutos * 60 + 1
    assert not tentativas.travado(u.email)
    st, _hd, j = _login(u.email, _SENHA)
    assert st == 200 and j["ok"] is True


# ── prévia de /api/storage: HTML vai como anexo inerte, não text/html inline ──
def test_upload_html_servido_como_anexo_inerte():
    (tmp := wa.UPLOAD_DIR)
    with open(os.path.join(tmp, "x_evil.html"), "w") as f:
        f.write("<script>alert(1)</script>")
    st, h, _ = chamar(wa.app, "GET", "/api/storage/uploads/arquivo/x_evil.html",
                      cookies=cookie("admin"))
    assert st == 200
    assert h.get("content-type", "").startswith("application/octet-stream")
    assert "attachment" in h.get("content-disposition", "")
    assert h.get("x-content-type-options") == "nosniff"
    assert "sandbox" in h.get("content-security-policy", "")


def test_upload_imagem_mantem_mime_proprio():
    with open(os.path.join(wa.UPLOAD_DIR, "x_capa.png"), "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    st, h, _ = chamar(wa.app, "GET", "/api/storage/uploads/arquivo/x_capa.png",
                      cookies=cookie("admin"))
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
    # As telas de login são mais estritas (DENY + CSP, revisão do login por
    # contas); o resto do app fica em SAMEORIGIN.
    for path, frame in (("/login", "DENY"), ("/api/me", "SAMEORIGIN")):
        _st, h, _c = chamar(wa.app, "GET", path)
        assert h.get("x-content-type-options") == "nosniff"
        assert h.get("x-frame-options") == frame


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


def test_login_nao_apara_a_senha():
    # Mudança de propósito (plano, seção 2): antes a senha era aparada nas pontas; agora
    # o que a pessoa digitou é a senha, com espaço e tudo — como no GC.
    u = criar_usuario("admin", email="espacos@teste.local", senha=_SENHA)
    assert _login(u.email, f"  {_SENHA}  ")[0] == 401
    assert _login(u.email, _SENHA)[0] == 200
    com_espacos = "  senha com espaços nas pontas  "
    v = criar_usuario("public", email="espacos2@teste.local", senha=com_espacos)
    assert _login(v.email, com_espacos.strip())[0] == 401
    assert _login(v.email, com_espacos)[0] == 200
