"""Login por contas pela porta da frente: rotas HTTP + middleware do whisper-app.

Tudo via ASGI (`_asgi.chamar`), sem rede. O que estes testes provam é o que só
aparece com as peças juntas: os atributos dos cookies, o CSRF recusado e aceito,
o Origin estranho barrado até nas rotas sem sessão, a chave de API fora das
telas de conta, as mensagens iguais que não revelam se um e-mail existe, e que
nenhuma resposta, log ou auditoria carrega token, link ou segredo.

`chamar` devolve os cabeçalhos num dict (o último Set-Cookie vence), então os
testes que conferem cookies usam `_bruto`, que guarda a lista inteira.
"""
import asyncio
import importlib.util
import json
import os
import re
import sys
import time
import types
from collections import deque

import pytest
import requests

sys.path.insert(0, os.path.dirname(__file__))
from _asgi import chamar, json_de  # noqa: E402
from _contas import codigo_totp, criar_usuario, sessao, sessao_de, usuario_totp_segredo  # noqa: E402

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_contas_http", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

import apikeys  # noqa: E402
import contas  # noqa: E402
from contas import (auditoria, convites, db, dois_fatores, email_resend, rotas, sessoes,  # noqa: E402
                    tokens, totp, usuarios)

SENHA = "senha-forte-do-teste-1"
EVIL = {"Origin": "https://evil.com"}
CSRF_MSG = "Requisição inválida (CSRF). Recarregue a página."
NAO_ADMIN = "Apenas o administrador pode fazer isso."
PRECISA_2FA = ("Ative a verificação em duas etapas em Minha conta para administrar usuários — "
               "o acesso volta na mesma sessão.")


# ── ambiente ──────────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, status, corpo):
        self.status_code = status
        self._corpo = corpo

    def json(self):
        return self._corpo


class Correio:
    """Dublê de requests.post para o Resend: guarda os e-mails e devolve 200."""

    def __init__(self):
        self.enviados = []

    def __call__(self, url, *a, json=None, **k):
        self.enviados.append(json)
        return _Resp(200, {"id": f"msg_{len(self.enviados)}"})

    def tokens(self):
        out = []
        for e in self.enviados:
            out += re.findall(r"token=([A-Za-z0-9_\-]+)", e.get("text") or "")
        return out


@pytest.fixture(autouse=True)
def env(tmp_path, tmp_path_factory, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede real em teste")
    monkeypatch.setattr(requests.Session, "send", boom)
    monkeypatch.setattr(requests, "post", boom)
    monkeypatch.setattr(email_resend, "_pausa", lambda s: None)
    # o envio da recuperação roda em thread no app; aqui, na hora (determinístico)
    monkeypatch.setattr(convites, "disparar", lambda tarefa: tarefa())
    for v in ("RESEND_API_KEY", "EMAIL_FROM", "EMAIL_REPLY_TO", "PUBLIC_URL", "WHISPER_2FA_ADMIN",
              "WHISPER_SESSAO_DIAS", "WHISPER_LOGIN_MAX_TENTATIVAS", "WHISPER_LOGIN_TRAVA_MIN",
              "WHISPER_RESET_MIN"):
        monkeypatch.delenv(v, raising=False)
    # chaves de API isoladas (mesmo padrão de test_api_auth.py)
    monkeypatch.setattr(apikeys, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(apikeys, "KEYS_FILE", str(tmp_path / "api_keys.json"))
    monkeypatch.setattr(apikeys, "_keys", {})
    monkeypatch.setattr(apikeys, "_loaded", False)
    monkeypatch.setattr(apikeys, "_file_mtime", 0.0)
    monkeypatch.setattr(apikeys, "_dirty", False)
    monkeypatch.setattr(apikeys, "_last_flush", 0.0)
    monkeypatch.setattr(apikeys, "_rate", {})
    monkeypatch.setattr(apikeys, "_invalid", [])
    monkeypatch.setattr(apikeys, "_invalid_locked_until", 0.0)
    monkeypatch.setattr(apikeys, "_usage", deque(maxlen=200))
    monkeypatch.setattr(wa, "HISTORY_FILE", str(tmp_path / "history.json"))
    # revisão volta 9: sem isto, um teste cuja proteção falhava gravava upload e media.json
    # na pasta de dados de verdade (testes que montam o próprio acervo trocam de novo)
    isolado = tmp_path_factory.mktemp("acervo")      # fora do tmp_path, que testes listam
    for nome, attr in (("uploads", "UPLOAD_DIR"), ("results", "RESULTS_DIR")):
        (isolado / nome).mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(wa, attr, str(isolado / nome))
    monkeypatch.setattr(wa, "MEDIA_FILE", str(isolado / "media.json"))
    # tarefas em memória por teste: desde a volta 8 a tarefa nasce "queued" no pedido, e uma
    # de um teste anterior travava o arquivo de mesmo nome no seguinte (409)
    monkeypatch.setattr(wa, "_tasks", {})
    monkeypatch.setattr(wa, "_rede_em_uso", {})
    monkeypatch.setattr(wa, "_rede_limitador", None)
    # Pastas também: /api/transcribe-existing com {"folder": ...} grava a pasta
    # nova no folders.json, e sem isto ia para o .whisper_data de verdade.
    monkeypatch.setattr(wa, "FOLDERS_FILE", str(tmp_path / "folders.json"))
    monkeypatch.setattr(wa, "PUBLIC_FOLDERS_FILE", str(tmp_path / "public_folders.json"))
    # os códigos TOTP são do relógio real; longe da virada da janela de 30 s
    resto = time.time() % totp.JANELA_S
    if resto > totp.JANELA_S - 4:
        time.sleep(totp.JANELA_S - resto + 0.1)


@pytest.fixture
def correio(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_chave_secreta_http")
    monkeypatch.setenv("EMAIL_FROM", "Transcritor <nao-responda@dominio.org>")
    monkeypatch.setenv("PUBLIC_URL", "https://mac.tailnet.ts.net")
    c = Correio()
    monkeypatch.setattr(requests, "post", c)
    return c


# ── atalhos ───────────────────────────────────────────────────────────────
def _corpo(dados):
    return (json.dumps(dados).encode("utf-8") if dados is not None else b"",
            {"content-type": "application/json"})


def get(path, cookies=None, headers=None):
    return chamar(wa.app, "GET", path, headers=headers, cookies=cookies)


def enviar(metodo, path, dados=None, cookies=None, headers=None, csrf=True):
    body, h = _corpo(dados)
    h.update(headers or {})
    return chamar(wa.app, metodo, path, headers=h, body=body, cookies=cookies, csrf=csrf)


def post(path, dados=None, cookies=None, headers=None, csrf=True):
    return enviar("POST", path, dados, cookies, headers, csrf)


def _bruto(metodo, path, dados=None, headers=None, cookies=None):
    """Como `chamar`, mas devolve TODOS os cabeçalhos (lista), para ver cada Set-Cookie.
    Não copia CSRF sozinho: quem chama manda o cabeçalho quando precisa."""
    body, h = _corpo(dados) if dados is not None else (b"", {})
    hdrs = {"host": "testserver", **{k.lower(): v for k, v in h.items()}}
    for k, v in (headers or {}).items():
        hdrs[k.lower()] = v
    if cookies:
        hdrs["cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    if body:
        hdrs["content-length"] = str(len(body))
    path, _sep, consulta = path.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": metodo, "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": consulta.encode(), "root_path": "",
             "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in hdrs.items()],
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    saida = {"status": None, "headers": [], "body": b""}

    async def run():
        foi = False

        async def receive():
            nonlocal foi
            if not foi:
                foi = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(3600)

        async def send(msg):
            if msg["type"] == "http.response.start":
                saida["status"] = msg["status"]
                saida["headers"] = [(k.decode("latin-1").lower(), v.decode("latin-1"))
                                    for k, v in msg.get("headers", [])]
            elif msg["type"] == "http.response.body":
                saida["body"] += msg.get("body", b"")

        await wa.app(scope, receive, send)
    asyncio.run(run())
    return saida["status"], saida["headers"], saida["body"]


def _set_cookies(headers):
    """{nome: (valor, {atributo_minúsculo: valor})} de todos os Set-Cookie."""
    out = {}
    for k, v in headers:
        if k != "set-cookie":
            continue
        partes = [p.strip() for p in v.split(";")]
        nome, _, valor = partes[0].partition("=")
        attrs = {}
        for p in partes[1:]:
            a, _, b = p.partition("=")
            attrs[a.strip().lower()] = b.strip()
        out[nome] = (valor.strip('"'), attrs)
    return out


def _apagado(attrs):
    return attrs.get("max-age") == "0" or "1970" in attrs.get("expires", "")


def _login(email, senha=SENHA, headers=None):
    return _bruto("POST", "/api/auth/login", {"email": email, "senha": senha}, headers=headers)


def _cookies_do_login(headers):
    ck = _set_cookies(headers)
    return {"wt_sessao": ck["wt_sessao"][0], "wt_csrf": ck["wt_csrf"][0]}


def _post_girando(path, dados, cookies):
    """POST com sessão que devolve os cookies NOVOS da resposta (troca de senha e
    ativação do 2FA giram o token da sessão). Devolve (status, cookies, corpo)."""
    s, h, b = _bruto("POST", path, dados, cookies=cookies,
                     headers={"x-wt-csrf": cookies["wt_csrf"]})
    ck = _set_cookies(h)
    novos = ({"wt_sessao": ck["wt_sessao"][0], "wt_csrf": ck["wt_csrf"][0]}
             if "wt_sessao" in ck and not _apagado(ck["wt_sessao"][1]) else None)
    return s, novos, b


def _admin_pronto(**kw):
    """Admin com 2FA ligado (sem isso as rotas de Usuários respondem 409) e com a senha
    SENHA (mudar o papel de admin e desativar admin pedem a senha de quem faz)."""
    kw.setdefault("senha", SENHA)
    u = criar_usuario("admin", totp=True, **kw)
    return u, sessao_de(u)


def _contar_tokens():
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM tokens_senha").fetchone()[0]


# ── login sem 2FA ─────────────────────────────────────────────────────────
def test_login_sem_2fa_entra_com_cookies_certos():
    u = criar_usuario(email="ana@teste.local", nome="Ana", senha=SENHA)
    s, h, b = _login("  ANA@Teste.Local ", headers={"host": "127.0.0.1:7860"})
    assert s == 200, b
    j = json_de(b)
    assert j["ok"] is True and j["usuario"]["email"] == "ana@teste.local"
    assert j["usuario"]["id"] == u.id and j["pagina_inicial"] == "/transcricoes"
    ck = _set_cookies(h)
    tok, a = ck["wt_sessao"]
    assert tok and "httponly" in a and a.get("samesite", "").lower() == "lax" and a.get("path") == "/"
    assert a.get("max-age") == str(30 * 86400)
    assert "secure" not in a                                 # http local: sem Secure
    csrf, ac = ck["wt_csrf"]
    assert csrf and "httponly" not in ac                     # o JS precisa ler
    assert ac.get("samesite", "").lower() == "lax" and ac.get("path") == "/"
    assert "wt_session" in ck and _apagado(ck["wt_session"][1])   # cookie legado some
    # o corpo não carrega o token; o banco guarda só o hash
    assert tok not in b.decode() and csrf not in b.decode()
    assert sessoes.validar(tok).usuario.id == u.id
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM sessoes WHERE token_hash = ?", (tok,)).fetchone()[0] == 0
    # e a sessão funciona
    s, _, b = get("/api/me", cookies={"wt_sessao": tok, "wt_csrf": csrf})
    assert s == 200 and json_de(b)["usuario"]["email"] == "ana@teste.local"
    assert usuarios.obter(u.id).ultimo_login_em is not None
    assert any(i["texto"] == "Entrou no sistema" for i in auditoria.listar())


@pytest.mark.parametrize("headers, seguro", [
    ({"x-forwarded-proto": "https"}, True),
    ({"x-forwarded-proto": "http"}, False),
    ({"host": "localhost:7860"}, False),
    ({"host": "mac.tailnet.ts.net"}, True),      # não-local sem proto: é túnel, é https
])
def test_secure_so_em_https(headers, seguro):
    criar_usuario(email="sec@teste.local", senha=SENHA)
    s, h, _ = _login("sec@teste.local", headers=headers)
    assert s == 200
    ck = _set_cookies(h)
    assert ("secure" in ck["wt_sessao"][1]) is seguro
    assert ("secure" in ck["wt_csrf"][1]) is seguro


def test_login_validacao():
    s, _, b = post("/api/auth/login", {"email": "x", "senha": SENHA})
    assert s == 400 and json_de(b)["detail"] == "Informe um e-mail válido."
    s, _, b = post("/api/auth/login", {"email": "ok@teste.local", "senha": ""})
    assert s == 400 and json_de(b)["detail"] == "Digite sua senha para entrar."
    s, _, b = post("/api/auth/login", {})
    assert s == 400


def test_login_resposta_sem_cache():
    s, h, _ = post("/api/auth/login", {"email": "ninguem@teste.local", "senha": SENHA})
    assert "no-store" in h.get("cache-control", "")


def test_mensagem_igual_para_email_inexistente_e_senha_errada():
    criar_usuario(email="existe@teste.local", senha=SENHA)
    r1 = post("/api/auth/login", {"email": "existe@teste.local", "senha": "senha-errada-123"})
    r2 = post("/api/auth/login", {"email": "naoexiste@teste.local", "senha": "senha-errada-123"})
    assert r1[0] == r2[0] == 401
    assert json_de(r1[2]) == json_de(r2[2]) == {"detail": "E-mail ou senha incorretos."}
    # `chamar` guarda só o ÚLTIMO Set-Cookie (que num login certo é o wt_csrf):
    # a conferência de "não gravou wt_sessao" precisa da lista inteira.
    for email in ("existe@teste.local", "naoexiste@teste.local"):
        s, h, _ = _login(email, "senha-errada-123")
        assert s == 401
        assert "wt_sessao" not in _set_cookies(h)
    # e a mesma conferência PEGA o login certo (a asserção não é vazia)
    s, h, _ = _login("existe@teste.local")
    assert s == 200 and _set_cookies(h)["wt_sessao"][0]


def test_429_com_retry_after_mesmo_com_a_senha_certa(monkeypatch):
    monkeypatch.setenv("WHISPER_LOGIN_MAX_TENTATIVAS", "3")
    criar_usuario(email="trava@teste.local", senha=SENHA)
    for _ in range(3):
        assert post("/api/auth/login", {"email": "trava@teste.local", "senha": "errada-errada"})[0] == 401
    s, h, b = post("/api/auth/login", {"email": "trava@teste.local", "senha": SENHA})
    assert s == 429
    assert int(h["retry-after"]) > 0
    assert json_de(b)["detail"].startswith("Muitas tentativas.")


# ── login com 2FA ─────────────────────────────────────────────────────────
def test_login_com_2fa_duas_etapas():
    u = criar_usuario(email="dupla@teste.local", nome="Dupla Etapa", senha=SENHA, totp=True)
    seg = usuario_totp_segredo(u.id)
    s, h, b = _login("dupla@teste.local")
    assert s == 200
    j = json_de(b)
    assert j == {"precisa_2fa": True, "desafio": j["desafio"],
                 "minutos": contas.config().desafio_minutos} and j["desafio"]
    # etapa 1 não entrega sessão nem nada sobre a pessoa
    ck = _set_cookies(h)
    assert not ck.get("wt_sessao", ("",))[0]
    assert "dupla" not in b.decode().lower()
    # código errado
    errado = "000000" if codigo_totp(seg) != "000000" else "111111"
    s, _, b = post("/api/auth/2fa", {"desafio": j["desafio"], "codigo": errado})
    assert s == 401 and json_de(b)["detail"] == "Código inválido ou expirado."
    # código certo
    s, h, b = _bruto("POST", "/api/auth/2fa", {"desafio": j["desafio"], "codigo": codigo_totp(seg)})
    assert s == 200, b
    j2 = json_de(b)
    assert j2["ok"] is True and j2["usuario"]["id"] == u.id and j2["pagina_inicial"]
    assert "usou_recuperacao" not in j2 or j2["usou_recuperacao"] is False
    cookies = _cookies_do_login(h)
    assert sessoes.validar(cookies["wt_sessao"]).usuario.id == u.id
    # desafio é de uso único
    s, _, _ = post("/api/auth/2fa", {"desafio": j["desafio"], "codigo": codigo_totp(seg, 1)})
    assert s == 401


def test_login_2fa_com_codigo_de_recuperacao_devolve_restantes():
    u = criar_usuario(email="rec2fa@teste.local", senha=SENHA, totp=True)
    codigos = dois_fatores.gerar_codigos(u.id)
    desafio = json_de(_login("rec2fa@teste.local")[2])["desafio"]
    s, _, b = post("/api/auth/2fa", {"desafio": desafio, "codigo": codigos[0].lower().replace("-", "")})
    assert s == 200
    j = json_de(b)
    assert j["usou_recuperacao"] is True and j["codigos_restantes"] == 7


def test_desafio_2fa_teto_da_429():
    u = criar_usuario(email="teto@teste.local", senha=SENHA, totp=True)
    seg = usuario_totp_segredo(u.id)
    desafio = json_de(_login("teto@teste.local")[2])["desafio"]
    errado = "000000" if codigo_totp(seg) != "000000" else "111111"
    for _ in range(5):
        assert post("/api/auth/2fa", {"desafio": desafio, "codigo": errado})[0] == 401
    assert post("/api/auth/2fa", {"desafio": desafio, "codigo": codigo_totp(seg)})[0] == 429


# ── logout e csrf renovado ────────────────────────────────────────────────
def test_logout_encerra_e_apaga_os_tres_cookies():
    ck = sessao("public")
    s, h, b = _bruto("POST", "/api/auth/logout", headers={"x-wt-csrf": ck["wt_csrf"]}, cookies=ck)
    assert s == 200 and json_de(b) == {"ok": True}
    sc = _set_cookies(h)
    for nome in ("wt_sessao", "wt_csrf", "wt_session"):
        assert nome in sc and _apagado(sc[nome][1]), nome
    assert sessoes.validar(ck["wt_sessao"]) is None
    assert get("/api/me", cookies=ck)[0] == 401
    assert any(i["texto"] == "Saiu do sistema" for i in auditoria.listar())


def test_logout_sem_sessao_401():
    assert post("/api/auth/logout")[0] == 401


def test_get_csrf_renova_o_token():
    ck = sessao("public")
    s, h, _ = _bruto("GET", "/api/auth/csrf", cookies=ck)
    assert s == 200
    novo = _set_cookies(h)["wt_csrf"][0]
    assert novo and novo != ck["wt_csrf"]
    assert post("/api/conta/nome", {"nome": "X"}, cookies=ck)[0] == 403          # o antigo morreu
    assert post("/api/conta/nome", {"nome": "X"}, cookies={**ck, "wt_csrf": novo})[0] == 200


# ── CSRF ──────────────────────────────────────────────────────────────────
def test_csrf_sem_cabecalho_errado_e_certo():
    ck = sessao("public")
    s, _, b = post("/api/conta/nome", {"nome": "Sem"}, cookies=ck, csrf=False)
    assert s == 403 and json_de(b)["detail"] == CSRF_MSG
    s, _, b = post("/api/conta/nome", {"nome": "Errado"}, cookies=ck, headers={"X-WT-CSRF": "outro"})
    assert s == 403 and json_de(b)["detail"] == CSRF_MSG
    s, _, b = post("/api/conta/nome", {"nome": "Errado"}, cookies=ck, headers={"X-WT-CSRF": "çãoé"})
    assert s == 403                                        # não-ASCII: 403, nunca 500
    s, _, b = post("/api/conta/nome", {"nome": "Certo"}, cookies=ck)
    assert s == 200 and json_de(b)["usuario"]["nome"] == "Certo"


def test_csrf_de_outra_sessao_nao_serve():
    a, b_ = sessao("public"), sessao("public")
    s, _, _ = post("/api/conta/nome", {"nome": "x"}, cookies=a, headers={"X-WT-CSRF": b_["wt_csrf"]})
    assert s == 403


def test_csrf_vale_para_put_patch_delete_e_rotas_antigas():
    _adm, ck = _admin_pronto()
    alvo = criar_usuario()
    for metodo, path in (("DELETE", f"/api/contas/admin/usuarios/{alvo.id}"),
                         ("PATCH", f"/api/contas/admin/usuarios/{alvo.id}"),
                         ("PUT", f"/api/contas/admin/usuarios/{alvo.id}/modulos"),
                         ("POST", "/api/visibility")):
        s, _, b = enviar(metodo, path, {}, cookies=ck, csrf=False)
        assert s == 403 and json_de(b)["detail"] == CSRF_MSG, (metodo, path)
    assert usuarios.obter(alvo.id) is not None


def test_get_nao_pede_csrf():
    ck = sessao("public")
    assert get("/api/conta", cookies={"wt_sessao": ck["wt_sessao"]})[0] == 200


def test_rotas_isentas_passam_sem_csrf_mesmo_com_sessao():
    ck = sessao("public")
    s, _, _ = post("/api/auth/login", {"email": "ninguem@teste.local", "senha": SENHA}, cookies=ck, csrf=False)
    assert s == 401
    s, _, _ = post("/api/auth/esqueci", {"email": "ninguem@teste.local"}, cookies=ck, csrf=False)
    assert s == 200
    s, _, _ = post("/api/auth/redefinir", {"token": "x", "senha": SENHA}, cookies=ck, csrf=False)
    assert s == 400
    s, _, _ = post("/api/auth/2fa", {"desafio": "x", "codigo": "123456"}, cookies=ck, csrf=False)
    assert s == 401
    assert rotas.CSRF_ISENTOS == frozenset({"/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
                                            "/api/auth/redefinir", "/api/auth/redefinir/abrir"})


@pytest.mark.parametrize("path, dados", [
    ("/api/auth/login", {"email": "a@teste.local", "senha": SENHA}),
    ("/api/auth/2fa", {"desafio": "x", "codigo": "123456"}),
    ("/api/auth/esqueci", {"email": "a@teste.local"}),
    ("/api/auth/redefinir", {"token": "x", "senha": SENHA}),
])
def test_origin_evil_403_mesmo_nas_rotas_isentas(path, dados):
    # CSRF de login: um site alheio não pode logar a vítima na conta do atacante.
    s, _, _ = post(path, dados, headers=EVIL)
    assert s == 403


def test_origin_evil_403_com_sessao_e_csrf_certo():
    ck = sessao("public")
    assert post("/api/conta/nome", {"nome": "x"}, cookies=ck, headers=EVIL)[0] == 403
    assert post("/api/conta/nome", {"nome": "x"}, cookies=ck, headers={"Origin": "http://testserver"})[0] == 200


# ── chave de API (Bearer) ─────────────────────────────────────────────────
def test_bearer_barrado_nas_rotas_de_conta():
    _rec, chave = apikeys.create_key("teste")
    b = {"Authorization": f"Bearer {chave}"}
    for metodo, path in (("GET", "/api/conta"), ("GET", "/api/contas/admin/usuarios"),
                         ("POST", "/api/conta/nome"), ("POST", "/api/conta/2fa/iniciar"),
                         ("GET", "/api/contas/admin/auditoria"), ("POST", "/api/auth/logout")):
        s, _, _ = chamar(wa.app, metodo, path, headers=b)
        assert s == 403, (metodo, path)


def test_bearer_continua_valendo_no_resto_e_me_sem_usuario():
    _rec, chave = apikeys.create_key("teste")
    s, _, b = chamar(wa.app, "GET", "/api/me", headers={"Authorization": f"Bearer {chave}"})
    assert s == 200
    j = json_de(b)
    assert j["role"] == "admin" and j["is_admin"] is True and j["usuario"] is None
    assert chamar(wa.app, "GET", "/api/history", headers={"Authorization": f"Bearer {chave}"})[0] == 200


# ── esqueci minha senha ──────────────────────────────────────────────────
def test_esqueci_sem_email_responde_igual_e_nao_cria_token(caplog, capsys):
    caplog.set_level("DEBUG")
    criar_usuario(email="tem@teste.local", senha=SENHA)
    r1 = post("/api/auth/esqueci", {"email": "tem@teste.local"})
    r2 = post("/api/auth/esqueci", {"email": "nao-tem@teste.local"})
    assert r1[0] == r2[0] == 200
    assert json_de(r1[2]) == json_de(r2[2]) == {"ok": True, "minutos": 30}
    assert _contar_tokens() == 0
    saida = caplog.text + capsys.readouterr().out
    assert "token=" not in saida and "redefinir-senha" not in saida


def test_esqueci_com_email_manda_so_para_quem_existe(correio, caplog):
    caplog.set_level("DEBUG")
    criar_usuario(email="real@teste.local", senha=SENHA)
    r1 = post("/api/auth/esqueci", {"email": "REAL@teste.local"})
    r2 = post("/api/auth/esqueci", {"email": "fantasma@teste.local"})
    assert json_de(r1[2]) == json_de(r2[2]) == {"ok": True, "minutos": 30}
    assert r1[0] == r2[0] == 200
    assert len(correio.enviados) == 1 and correio.enviados[0]["to"] == ["real@teste.local"]
    tok = correio.tokens()[0]
    assert _contar_tokens() == 1
    for r in (r1, r2):
        assert tok not in r[2].decode() and tok not in json.dumps(r[1])
    assert tok not in caplog.text and tok not in repr(auditoria.listar())


def test_esqueci_faz_o_mesmo_trabalho_na_requisicao_para_quem_existe_ou_nao(monkeypatch, caplog):
    # O oráculo de tempo: antes, só para conta existente, a requisição gravava
    # a auditoria (BEGIN IMMEDIATE + COMMIT) antes de responder. Agora a
    # requisição só dispara uma tarefa — igual para os dois — e é a tarefa
    # que procura a conta, audita e loga (com o e-mail mascarado).
    caplog.set_level("DEBUG")
    criar_usuario(email="existe-mesmo@teste.local", senha=SENHA)
    tarefas = []
    monkeypatch.setattr(convites, "disparar", tarefas.append)
    antes = len(auditoria.listar(500))
    r1 = post("/api/auth/esqueci", {"email": "existe-mesmo@teste.local"})
    r2 = post("/api/auth/esqueci", {"email": "nao-existe@teste.local"})
    assert r1[0] == r2[0] == 200 and json_de(r1[2]) == json_de(r2[2])
    assert len(tarefas) == 2                                  # uma para cada, sem distinção
    assert len(auditoria.listar(500)) == antes                # nada gravado na requisição
    for t in tarefas:
        t()
    novas = [i for i in auditoria.listar(500) if i["texto"] == "Pediu link de recuperação de senha"]
    assert len(novas) == 1
    assert "existe-mesmo@teste.local" not in caplog.text      # log com e-mail mascarado
    assert "e***@teste.local" in caplog.text


def test_2fa_com_desafio_inventado_nao_enche_a_auditoria():
    antes = len(auditoria.listar(500))
    for d in ("x", "", "inventado" * 5):
        s, _, _ = post("/api/auth/2fa", {"desafio": d, "codigo": "123456"},
                       headers={"User-Agent": "u" * 300})
        assert s == 401
    assert len(auditoria.listar(500)) == antes


def test_esqueci_limite_silencioso_por_email(correio):
    criar_usuario(email="insiste@teste.local", senha=SENHA)
    respostas = {json.dumps(json_de(post("/api/auth/esqueci", {"email": "insiste@teste.local"})[2]))
                 for _ in range(8)}
    assert respostas == {json.dumps({"ok": True, "minutos": 30})}
    assert len(correio.enviados) <= 6


def test_esqueci_email_invalido():
    s, _, b = post("/api/auth/esqueci", {"email": "invalido"})
    assert s == 400 and json_de(b)["detail"] == "Informe um e-mail válido."


# ── redefinir pelo link ──────────────────────────────────────────────────
def test_redefinir_pelo_link():
    u = criar_usuario(email="redef@teste.local", senha=SENHA)
    antiga = sessao_de(u)
    tok = tokens.criar(u.id)
    s, _, b = post("/api/auth/redefinir", {"token": tok, "senha": "curta"})
    assert s == 400 and "10 caracteres" in json_de(b)["detail"]
    s, h, b = _bruto("POST", "/api/auth/redefinir", {"token": tok, "senha": "senha-nova-pelo-link"})
    assert s == 200 and json_de(b) == {"ok": True}
    assert not _set_cookies(h).get("wt_sessao", ("",))[0]          # não loga sozinho
    assert sessoes.validar(antiga["wt_sessao"]) is None             # revogou as sessões
    s, _, b = post("/api/auth/redefinir", {"token": tok, "senha": "senha-nova-pelo-link"})
    assert s == 400 and json_de(b)["detail"] == "Link inválido ou expirado. Peça um novo."
    assert _login("redef@teste.local", "senha-nova-pelo-link")[0] == 200


# ── /api/conta ────────────────────────────────────────────────────────────
def test_conta_get_formato():
    u = criar_usuario(nome="Conta Teste")
    atual = sessao_de(u)
    outra = sessao_de(u)
    s, h, b = get("/api/conta", cookies=atual)
    assert s == 200 and "no-store" in h.get("cache-control", "")
    j = json_de(b)
    assert j["usuario"]["id"] == u.id
    assert set(j["seguranca"]) >= {"totp_ativo", "totp_pendente", "codigos_restantes", "exigido"}
    assert len(j["sessoes"]) == 2
    atuais = [x for x in j["sessoes"] if x["atual"]]
    assert len(atuais) == 1 and atuais[0]["id"] == sessoes.sha(atual["wt_sessao"])[:16]
    for seg in (atual["wt_sessao"], outra["wt_sessao"], sessoes.sha(outra["wt_sessao"])):
        assert seg not in b.decode()


def test_conta_sem_sessao_401():
    assert get("/api/conta")[0] == 401


def test_conta_nome():
    ck = sessao("public")
    s, _, b = post("/api/conta/nome", {"nome": "Nome Novo"}, cookies=ck)
    assert s == 200 and json_de(b)["ok"] is True and json_de(b)["usuario"]["nome"] == "Nome Novo"
    assert post("/api/conta/nome", {"nome": "n" * 121}, cookies=ck)[0] == 400


def _andar(monkeypatch, segundos):
    """Adianta o relógio do pacote `contas` em `segundos`."""
    monkeypatch.setattr(db, "agora", lambda: time.time() + segundos)


def test_conta_senha(monkeypatch):
    u = criar_usuario(email="trocar@teste.local", senha=SENHA)
    atual, outra = sessao_de(u), sessao_de(u)
    s, _, b = post("/api/conta/senha", {"senha_atual": "senha-errada-1", "senha_nova": "nova-senha-123"},
                   cookies=atual)
    assert s == 403 and json_de(b)["detail"] == "Senha incorreta."
    s, _, _ = post("/api/conta/senha", {"senha_atual": SENHA, "senha_nova": "curta"}, cookies=atual)
    assert s == 400
    s, novos, b = _post_girando("/api/conta/senha",
                                {"senha_atual": SENHA, "senha_nova": "nova-senha-123"}, atual)
    assert s == 200 and json_de(b) == {"ok": True}
    # O token da sessão GIRA: quem pediu segue logado com o cookie novo, e uma
    # cópia do cookie antigo (roubado) morre junto com as outras sessões.
    assert novos and novos["wt_sessao"] != atual["wt_sessao"]
    assert sessoes.validar(novos["wt_sessao"]) is not None
    assert sessoes.validar(outra["wt_sessao"]) is None
    # O cookie velho DESTA aba ainda vale pela folga (os GETs que já saíram
    # antes do Set-Cookie não podem voltar 401 e mandar a aba para /login)…
    assert get("/api/history", cookies=atual)[0] != 401
    # … e morre quando ela passa. 16 s FIXOS, não `FOLGA_GIRAR_S + 1`: com a
    # constante, uma folga de um dia passava (a cópia roubada do cookie lia o
    # sistema por 24 h depois da troca).
    agora_real = db.agora
    _andar(monkeypatch, 16)
    assert sessoes.validar(atual["wt_sessao"]) is None
    assert get("/api/conta", cookies=atual)[0] == 401
    assert get("/api/conta", cookies=novos)[0] == 200
    assert post("/api/conta/nome", {"nome": "Depois da troca"}, cookies=novos)[0] == 200
    assert any(i["texto"] == "Trocou a própria senha" for i in auditoria.listar())
    # A senha mudou DE FATO: a antiga não entra, a nova entra. Sem isto, uma
    # regressão que responde ok, gira e audita sem gravar a senha passava.
    monkeypatch.setattr(db, "agora", agora_real)
    s, h, b = _login("trocar@teste.local", SENHA)
    assert s == 401 and "wt_sessao" not in _set_cookies(h)
    s, h, b = _login("trocar@teste.local", "nova-senha-123")
    assert s == 200 and json_de(b)["ok"] is True and _set_cookies(h)["wt_sessao"][0]


def test_conta_encerrar_sessoes():
    u = criar_usuario()
    atual, o1, o2 = sessao_de(u), sessao_de(u), sessao_de(u)
    sid = sessoes.sha(o1["wt_sessao"])[:16]
    s, _, b = post("/api/conta/sessoes/encerrar", {"id": sid}, cookies=atual)
    assert s == 200 and json_de(b) == {"ok": True, "encerradas": 1}
    assert sessoes.validar(o1["wt_sessao"]) is None and sessoes.validar(o2["wt_sessao"]) is not None
    s, _, b = post("/api/conta/sessoes/encerrar", {"id": "0" * 16}, cookies=atual)
    assert s == 404 and json_de(b)["detail"] == "Sessão não encontrada."
    s, _, b = post("/api/conta/sessoes/encerrar", {"todas": True}, cookies=atual)
    assert s == 200 and json_de(b)["encerradas"] == 1
    assert sessoes.validar(atual["wt_sessao"]) is not None


def test_conta_2fa_fluxo_completo(caplog):
    caplog.set_level("DEBUG")
    u = criar_usuario(email="fluxo@teste.local", senha=SENHA)
    atual, outra = sessao_de(u), sessao_de(u)
    # iniciar pede a senha
    s, _, b = post("/api/conta/2fa/iniciar", {"senha": ""}, cookies=atual)
    assert s == 400 and json_de(b)["detail"] == "Digite sua senha para confirmar."
    s, _, b = post("/api/conta/2fa/iniciar", {"senha": "senha-errada-1"}, cookies=atual)
    assert s == 403 and json_de(b)["detail"] == "Senha incorreta."
    s, h, b = post("/api/conta/2fa/iniciar", {"senha": SENHA}, cookies=atual)
    assert s == 200 and "no-store" in h.get("cache-control", "")
    j = json_de(b)
    seg = j["segredo"]
    assert seg and j["uri"].startswith("otpauth://totp/") and seg in j["uri"]
    assert j["qr"] is None or j["qr"].startswith("data:image/svg+xml")
    # confirmar
    errado = "000000" if totp.codigo_atual(seg) != "000000" else "111111"
    s, _, b = post("/api/conta/2fa/confirmar", {"codigo": errado}, cookies=atual)
    assert s == 400
    assert json_de(b)["detail"] == "Código inválido. Confira o horário do telefone e tente o próximo código."
    s, novos, b = _post_girando("/api/conta/2fa/confirmar", {"codigo": totp.codigo_atual(seg)},
                                atual)
    assert s == 200
    j = json_de(b)
    assert len(j["codigos_recuperacao"]) == 8 and j["seguranca"]["totp_ativo"] is True
    assert novos and sessoes.validar(novos["wt_sessao"]) is not None   # token novo
    assert sessoes.validar(outra["wt_sessao"]) is None                 # derrubou as outras
    # o antigo girou: vale só durante a folga (poll/auto-sync da mesma aba)
    assert get("/api/progress/x.mp3", cookies=atual)[0] != 401
    assert sessoes.validar(atual["wt_sessao"]) is not None
    assert [x["id"] for x in sessoes.listar(u.id)] == [sessoes.sha(novos["wt_sessao"])[:16]]
    atual = novos
    primeiros = j["codigos_recuperacao"]
    # códigos novos (pede senha E o segundo fator: senão viravam atalho para trocar o aparelho)
    s, _, b = post("/api/conta/2fa/recuperacao", {"senha": SENHA}, cookies=atual)
    assert s == 400 and "código" in json_de(b)["detail"]
    # só o código do APLICATIVO (o da próxima janela: a atual foi gasta no confirmar)
    s, _, b = post("/api/conta/2fa/recuperacao", {"senha": SENHA, "codigo": primeiros[0]}, cookies=atual)
    assert s == 403
    s, _, b = post("/api/conta/2fa/recuperacao", {"senha": SENHA, "codigo": codigo_totp(seg, 1)}, cookies=atual)
    assert s == 200
    novos = json_de(b)["codigos_recuperacao"]
    assert len(novos) == 8 and not set(novos) & set(primeiros)
    # desligar (pede senha E, com o 2FA ativo, um código — decisão do usuário)
    assert post("/api/conta/2fa/desligar", {"senha": "senha-errada-1"}, cookies=atual)[0] == 403
    s, _, b = post("/api/conta/2fa/desligar", {"senha": SENHA}, cookies=atual)
    assert s == 400 and "código" in json_de(b)["detail"]
    s, _, b = post("/api/conta/2fa/desligar", {"senha": SENHA, "codigo": "000000"
                   if totp.codigo_atual(seg) != "000000" else "111111"}, cookies=atual)
    assert s == 403 and json_de(b)["detail"] == "Código incorreto."
    s, _, b = post("/api/conta/2fa/desligar", {"senha": SENHA, "codigo": novos[0]}, cookies=atual)
    assert s == 200 and json_de(b)["seguranca"]["totp_ativo"] is False      # código de recuperação vale
    s, _, b = post("/api/conta/2fa/recuperacao", {"senha": SENHA}, cookies=atual)
    assert s == 400
    assert json_de(b)["detail"] == "Ative a verificação em duas etapas antes de gerar códigos de recuperação."
    # cancelar não pede senha
    post("/api/conta/2fa/iniciar", {"senha": SENHA}, cookies=atual)
    s, _, b = post("/api/conta/2fa/cancelar", cookies=atual)
    assert s == 200 and json_de(b)["seguranca"]["totp_pendente"] is False
    textos = [i["texto"] for i in auditoria.listar(500)]
    assert "Ativou a verificação em duas etapas" in textos
    assert "Desativou a verificação em duas etapas" in textos
    assert "Gerou novos códigos de recuperação" in textos
    # nada disso vai para log ou auditoria
    tudo = caplog.text + repr(auditoria.listar(500))
    assert seg not in tudo
    assert not any(c in tudo for c in primeiros + novos)


# ── administração de usuários ────────────────────────────────────────────
def test_admin_401_403_409_200(monkeypatch):
    assert get("/api/contas/admin/usuarios")[0] == 401
    s, _, b = get("/api/contas/admin/usuarios", cookies=sessao("public"))
    assert s == 403 and json_de(b)["detail"] == NAO_ADMIN
    sem_2fa = sessao("admin")
    s, _, b = get("/api/contas/admin/usuarios", cookies=sem_2fa)
    assert s == 409 and json_de(b) == {"detail": PRECISA_2FA, "precisa_2fa": True}
    _u, com_2fa = _admin_pronto()
    assert get("/api/contas/admin/usuarios", cookies=com_2fa)[0] == 200
    monkeypatch.setenv("WHISPER_2FA_ADMIN", "0")
    assert get("/api/contas/admin/usuarios", cookies=sem_2fa)[0] == 200


def test_admin_lista_formato():
    adm, ck = _admin_pronto()
    outro = criar_usuario(modulos=["download"])
    sessao_de(outro)
    s, h, b = get("/api/contas/admin/usuarios", cookies=ck)
    assert s == 200 and "no-store" in h.get("cache-control", "")
    j = json_de(b)
    assert j["eu"] == adm.id and j["email_configurado"] is False
    assert [m["chave"] for m in j["modulos"]] == [m["chave"] for m in contas.modulos.catalogo_publico()]
    linha = next(x for x in j["usuarios"] if x["id"] == outro.id)
    assert linha["modulos"] == ["download"] and linha["sessoes_ativas"] == 1
    assert linha["convite"]["estado"] == "nenhum"
    assert "senha_hash" not in b.decode() and "scrypt" not in b.decode()


def test_admin_criar_201_409_400():
    _adm, ck = _admin_pronto()
    s, _, b = post("/api/contas/admin/usuarios",
                   {"email": "Nova@Teste.Local", "nome": "Nova", "modulos": ["carrosseis"],
                    "enviar_convite": False}, cookies=ck)
    assert s == 201, b
    j = json_de(b)
    assert j["usuario"]["email"] == "nova@teste.local" and j["convite"] is None
    assert contas.modulos.do_usuario(j["usuario"]["id"], False) == frozenset({"carrosseis"})
    s, _, b = post("/api/contas/admin/usuarios", {"email": "NOVA@teste.local", "enviar_convite": False}, cookies=ck)
    assert s == 409 and json_de(b)["detail"] == "Já existe uma conta com este e-mail."
    assert post("/api/contas/admin/usuarios", {"email": "invalido"}, cookies=ck)[0] == 400
    s, _, b = post("/api/contas/admin/usuarios", {"email": "m@teste.local", "modulos": ["enviar"],
                                                  "enviar_convite": False}, cookies=ck)
    assert s == 400 and json_de(b)["detail"] == "Módulo inválido: enviar"


def test_admin_criar_com_convite_sem_email_cria_a_conta():
    _adm, ck = _admin_pronto()
    s, _, b = post("/api/contas/admin/usuarios", {"email": "conv@teste.local"}, cookies=ck)
    assert s == 201
    j = json_de(b)
    assert j["convite"]["ok"] is False and j["convite"]["mensagem"] == convites.NAO_CONFIGURADO
    assert usuarios.por_email("conv@teste.local") is not None
    assert _contar_tokens() == 0


def test_admin_criar_com_convite_por_email_nao_devolve_o_link(correio):
    _adm, ck = _admin_pronto()
    s, h, b = post("/api/contas/admin/usuarios", {"email": "convmail@teste.local", "nome": "Conv"}, cookies=ck)
    assert s == 201
    j = json_de(b)
    assert j["convite"]["ok"] is True and j["convite"]["barrado"] is False
    tok = correio.tokens()[0]
    assert tok not in b.decode() and tok not in json.dumps(h)
    s, _, b = get("/api/contas/admin/usuarios", cookies=ck)
    assert json_de(b)["email_configurado"] is True
    assert tok not in b.decode()


def test_admin_patch_protecoes():
    adm, ck = _admin_pronto()
    s, _, b = enviar("PATCH", f"/api/contas/admin/usuarios/{adm.id}", {"is_admin": False, "senha": SENHA}, cookies=ck)
    assert s == 400
    alvo = criar_usuario()
    ck_alvo = sessao_de(alvo)
    s, _, b = enviar("PATCH", f"/api/contas/admin/usuarios/{alvo.id}", {"ativo": False, "nome": "Fora"},
                     cookies=ck)
    assert s == 200 and json_de(b)["usuario"]["ativo"] is False and json_de(b)["usuario"]["nome"] == "Fora"
    assert sessoes.validar(ck_alvo["wt_sessao"]) is None
    assert enviar("PATCH", "/api/contas/admin/usuarios/99999", {"nome": "x"}, cookies=ck)[0] == 404


def test_admin_put_modulos():
    _adm, ck = _admin_pronto()
    alvo = criar_usuario()
    url = f"/api/contas/admin/usuarios/{alvo.id}/modulos"
    s, _, b = enviar("PUT", url, {"modulos": ["download", "carrosseis"]}, cookies=ck)
    assert s == 200 and set(json_de(b)["modulos"]) == {"download", "carrosseis"}
    s, _, b = enviar("PUT", url, {"modulos": ["usuarios"]}, cookies=ck)
    assert s == 400 and json_de(b)["detail"] == "Módulo inválido: usuarios"
    assert enviar("PUT", "/api/contas/admin/usuarios/99999/modulos", {"modulos": []}, cookies=ck)[0] == 404


def test_admin_convite_regras():
    _adm, ck = _admin_pronto()
    com_senha = criar_usuario(senha=SENHA)
    s, _, b = post(f"/api/contas/admin/usuarios/{com_senha.id}/convite", cookies=ck)
    assert s == 400 and json_de(b)["detail"] == "Esta pessoa já tem senha. Use a recuperação de senha."
    sem_senha = criar_usuario()
    s, _, b = post(f"/api/contas/admin/usuarios/{sem_senha.id}/convite", cookies=ck)
    assert s == 200
    j = json_de(b)
    assert j["ok"] is False and j["barrado"] is False and j["mensagem"] == convites.NAO_CONFIGURADO
    assert post("/api/contas/admin/usuarios/99999/convite", cookies=ck)[0] == 404


def test_admin_encerra_sessoes_de_outro():
    _adm, ck = _admin_pronto()
    alvo = criar_usuario()
    s1, s2 = sessao_de(alvo), sessao_de(alvo)
    s, _, b = post(f"/api/contas/admin/usuarios/{alvo.id}/sessoes/encerrar", cookies=ck)
    assert s == 200 and json_de(b) == {"ok": True, "encerradas": 2}
    assert sessoes.validar(s1["wt_sessao"]) is None and sessoes.validar(s2["wt_sessao"]) is None
    assert post("/api/contas/admin/usuarios/99999/sessoes/encerrar", cookies=ck)[0] == 404


def test_admin_desliga_2fa_de_outro_com_a_propria_senha():
    _adm, ck = _admin_pronto(senha=SENHA)
    alvo = criar_usuario(totp=True)
    url = f"/api/contas/admin/usuarios/{alvo.id}/2fa/desligar"
    assert post(url, {"senha": "senha-errada-1"}, cookies=ck)[0] == 403
    assert usuarios.obter(alvo.id).totp_ativo is True
    s, _, b = post(url, {"senha": SENHA}, cookies=ck)
    assert s == 200 and json_de(b) == {"ok": True}
    assert usuarios.obter(alvo.id).totp_ativo is False
    assert post("/api/contas/admin/usuarios/99999/2fa/desligar", {"senha": SENHA}, cookies=ck)[0] == 404


def test_admin_delete():
    adm, ck = _admin_pronto()
    assert enviar("DELETE", f"/api/contas/admin/usuarios/{adm.id}", cookies=ck)[0] == 400
    alvo = criar_usuario()
    s, _, b = enviar("DELETE", f"/api/contas/admin/usuarios/{alvo.id}", cookies=ck)
    assert s == 200 and json_de(b) == {"ok": True}
    assert usuarios.obter(alvo.id) is None
    assert enviar("DELETE", f"/api/contas/admin/usuarios/{alvo.id}", cookies=ck)[0] == 404


def test_admin_unico_nao_se_rebaixa_pela_tela():
    adm, ck = _admin_pronto()
    assert usuarios.contar_admins() == 1
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{adm.id}", {"ativo": False, "senha": SENHA}, cookies=ck)[0] == 400
    assert usuarios.obter(adm.id).ativo is True


def test_admin_auditoria_paginada():
    _adm, ck = _admin_pronto()
    for n in range(5):
        auditoria.registrar("Acesso", f"evento {n}")
    s, _, b = get("/api/contas/admin/auditoria?limite=2", cookies=ck)
    assert s == 200
    j = json_de(b)
    assert len(j["itens"]) == 2 and j["proximo"]
    s, _, b = get(f"/api/contas/admin/auditoria?limite=2&antes_de={j['proximo']}", cookies=ck)
    j2 = json_de(b)
    assert j2["itens"] and all(i["id"] < j["itens"][-1]["id"] for i in j2["itens"])
    assert get("/api/contas/admin/auditoria", cookies=sessao("public"))[0] == 403


# ── módulos (abas) ───────────────────────────────────────────────────────
def test_modulo_negado_api_403_pagina_303_e_menu_sem_o_item():
    ck = sessao("public", modulos=["transcricoes", "download"])
    s, _, b = get("/api/carousel", cookies=ck)
    assert s == 403 and json_de(b)["detail"] == "Você não tem acesso ao módulo Carrosséis."
    s, h, _ = get("/carrosseis", cookies=ck)
    assert s == 303 and h["location"] == "/transcricoes"
    s, h, _ = get("/c/abcdef123", cookies=ck)
    assert s == 303
    s, _, b = get("/transcricoes", cookies=ck)
    assert s == 200
    html = b.decode()
    assert 'href="/download"' in html
    assert 'href="/carrosseis"' not in html and 'href="/enviar"' not in html
    # controle: quem tem o módulo vê o item no menu
    s, _, b = get("/transcricoes", cookies=sessao("public"))
    assert 'href="/carrosseis"' in b.decode()


def test_sem_biblioteca_nao_apaga_nem_baixa_em_lote_pela_api():
    # Antes só /api/media-history era do módulo: quem não tinha a Biblioteca
    # ainda apagava mídia pública por DELETE /api/delete-media/. O middleware
    # barra antes da rota — o arquivo nem chega a ser procurado.
    ck = sessao("public", modulos=["transcricoes"])
    for metodo, path in (("DELETE", "/api/delete-media/qualquer.mp4"),
                         ("POST", "/api/download-media-zip"),
                         ("GET", "/api/download-media-full/qualquer.mp4")):
        s, _, b = enviar(metodo, path, cookies=ck) if metodo != "GET" else get(path, cookies=ck)
        assert s == 403, (metodo, path, s)
        assert json_de(b)["detail"] == "Você não tem acesso ao módulo Repositório de Mídia."


def test_sem_transcricoes_a_pagina_inicial_e_a_primeira_permitida():
    ck = sessao("public", modulos=["carrosseis"])
    s, h, _ = get("/transcricoes", cookies=ck)
    assert s == 303 and h["location"] == "/carrosseis"
    sem_nada = sessao("public", modulos=[])
    s, h, _ = get("/videos-salvos", cookies=sem_nada)
    assert s == 303 and h["location"] == "/conta"
    assert get("/conta", cookies=sem_nada)[0] == 200          # Minha conta é de todo logado


def test_admin_nao_e_barrado_por_modulo():
    _adm, ck = _admin_pronto()
    assert get("/carrosseis", cookies=ck)[0] == 200
    assert get("/admin/usuarios", cookies=ck)[0] == 200


def test_pagina_de_usuarios_e_so_do_admin():
    s, h, _ = get("/admin/usuarios", cookies=sessao("public"))
    assert s == 303 and h["location"] != "/admin/usuarios"


# ── /api/me ──────────────────────────────────────────────────────────────
def test_api_me_formato_novo():
    u = criar_usuario(nome="Equipe Um", modulos=["download"])
    s, _, b = get("/api/me", cookies=sessao_de(u))
    assert s == 200
    j = json_de(b)
    assert set(j) >= {"role", "is_admin", "usuario", "modulos", "pagina_inicial", "precisa_2fa",
                      "email_configurado"}
    assert "sessions" not in j
    assert j["role"] == "public" and j["is_admin"] is False
    assert j["usuario"]["id"] == u.id and j["usuario"]["iniciais"] == "EU"
    assert j["modulos"] == ["download"] and j["pagina_inicial"] == "/download"
    assert j["precisa_2fa"] is False and j["email_configurado"] is None


def test_api_me_admin_sem_2fa_precisa_2fa():
    s, _, b = get("/api/me", cookies=sessao("admin"))
    j = json_de(b)
    assert j["role"] == "admin" and j["precisa_2fa"] is True and j["email_configurado"] is False
    assert set(j["modulos"]) == set(contas.modulos.chaves())


def test_api_me_sem_sessao_401():
    assert get("/api/me")[0] == 401


# ── páginas abertas e redirecionamentos ──────────────────────────────────
def test_login_logado_vai_para_a_pagina_inicial():
    s, h, _ = get("/login", cookies=sessao("public", modulos=["biblioteca"]))
    assert s == 303 and h["location"] == "/biblioteca"


def test_sem_sessao_so_o_login_abre():
    assert get("/login")[0] == 200
    assert get("/recuperar-senha")[0] == 200
    assert get("/redefinir-senha")[0] == 200
    s, h, _ = get("/transcricoes")
    assert s == 303 and h["location"] == "/login"
    assert get("/api/auth/state")[0] in (401, 404)          # rota antiga saiu
    assert rotas.CAMINHOS_ABERTOS == frozenset({
        "/login", "/recuperar-senha", "/redefinir-senha", "/api/auth/login", "/api/auth/2fa",
        "/api/auth/esqueci", "/api/auth/redefinir", "/api/auth/redefinir/abrir"})


def test_rotas_antigas_da_senha_compartilhada_sairam():
    _adm, ck = _admin_pronto()
    for path in ("/api/auth/password", "/api/auth/revoke-public"):
        s, _, _ = post(path, {}, cookies=ck)
        assert s in (404, 405), path


def test_cookie_antigo_nao_vale_mais():
    # o wt_session do auth.py antigo não abre nada
    assert get("/api/me", cookies={"wt_session": "qualquer-token-antigo"})[0] == 401


# ══ revisão de segurança (rodada 1) ═════════════════════════════════════
def _req(host, proto=None, scheme="http"):
    from starlette.requests import Request
    hdrs = [(b"host", host.encode())]
    if proto:
        hdrs.append((b"x-forwarded-proto", proto.encode()))
    return Request({"type": "http", "headers": hdrs, "scheme": scheme, "path": "/",
                    "query_string": b"", "server": ("x", 80)})


@pytest.mark.parametrize("host, seguro", [
    ("127.0.0.1:7860", False), ("localhost:7860", False), ("[::1]:7860", False), ("[::1]", False),
    ("::1", False), ("mac.tailnet.ts.net", True), ("mac.tailnet.ts.net:443", True)])
def test_cookie_seguro_entende_ipv6_entre_colchetes(host, seguro):
    # Achado 3: "[::1]:7860".split(":")[0] dava "[" e o cookie saía Secure em http.
    assert rotas.cookie_seguro(_req(host)) is seguro


def test_cookie_seguro_respeita_x_forwarded_proto():
    assert rotas.cookie_seguro(_req("[::1]:7860", proto="https")) is True
    assert rotas.cookie_seguro(_req("mac.tailnet.ts.net", proto="http")) is False


def test_renovar_csrf_so_para_pedido_da_propria_origem():
    # Achado 4: GET que muda estado; navegação de topo vinda de outro site
    # (Sec-Fetch-Site: cross-site) trocava o token da vítima.
    ck = sessao()
    for site in ("cross-site", "same-site", "none"):
        s, h, b = get("/api/auth/csrf", cookies=ck, headers={"Sec-Fetch-Site": site})
        assert s == 403 and "set-cookie" not in h, site
    assert post("/api/conta/nome", {"nome": "Ainda vale"}, cookies=ck)[0] == 200   # token intacto
    s, h, _ = get("/api/auth/csrf", cookies=ck, headers={"Sec-Fetch-Site": "same-origin"})
    assert s == 200 and "wt_csrf=" in h.get("set-cookie", "")
    assert get("/api/auth/csrf", cookies=sessao())[0] == 200          # navegador sem Sec-Fetch


def _em_pedacos(path, pedacos, headers=None):
    """POST com o corpo em vários `http.request` (chunked, sem Content-Length)."""
    hdrs = {"host": "testserver", "content-type": "application/json", **(headers or {})}
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
             "root_path": "", "headers": [(k.encode(), v.encode()) for k, v in hdrs.items()],
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    saida = {"status": None, "lidos": 0, "body": b""}

    async def run():
        fila = list(pedacos)

        async def receive():
            if fila:
                p = fila.pop(0)
                saida["lidos"] += 1
                return {"type": "http.request", "body": p, "more_body": bool(fila)}
            await asyncio.sleep(3600)

        async def send(msg):
            if msg["type"] == "http.response.start":
                saida["status"] = msg["status"]
            elif msg["type"] == "http.response.body":
                saida["body"] += msg.get("body", b"")
        await wa.app(scope, receive, send)
    asyncio.run(run())
    return saida


def test_rotas_de_login_recusam_corpo_grande_com_413():
    # Achados 5 e 27: 300 MB de JSON no /api/auth/login levavam o processo a 1,3 GB.
    grande = b'{"email":"' + b"a" * (70 * 1024) + b'","senha":"x"}'
    for path in ("/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci", "/api/auth/redefinir"):
        s, h, b = chamar(wa.app, "POST", path, headers={"content-type": "application/json"},
                         body=grande)
        assert s == 413 and json_de(b)["detail"] == "O pedido é grande demais.", path
    # Content-Length declarado grande: recusa sem ler o corpo
    s, _, _ = chamar(wa.app, "POST", "/api/auth/login",
                     headers={"content-type": "application/json", "content-length": str(10 ** 9)},
                     body=b"{}")
    assert s == 413
    # sem Content-Length (chunked): para de ler assim que passa do teto
    pedaco = b"a" * (16 * 1024)
    r = _em_pedacos("/api/auth/login", [b'{"email":"'] + [pedaco] * 50 + [b'"}'])
    assert r["status"] == 413 and r["lidos"] < 10
    # Minha conta também (corpo minúsculo por natureza)
    s, _, _ = post("/api/conta/nome", {"nome": "n" * (70 * 1024)}, cookies=sessao())
    assert s == 413


def test_corpo_pequeno_em_pedacos_continua_funcionando():
    criar_usuario(email="pedacos@teste.local", senha=SENHA)
    corpo = json.dumps({"email": "pedacos@teste.local", "senha": SENHA}).encode()
    r = _em_pedacos("/api/auth/login", [corpo[:10], corpo[10:25], corpo[25:]])
    assert r["status"] == 200 and json_de(r["body"])["ok"] is True
    assert _login("pedacos@teste.local")[0] == 200


def test_esqueci_com_emails_inventados_nao_cala_a_recuperacao_de_ninguem(correio):
    # Achado 7: 30 e-mails inventados por hora enchiam o teto global e a conta
    # real recebia 200 {ok:true} sem e-mail nenhum.
    criar_usuario(email="real-de-verdade@teste.local", senha=SENHA)
    for i in range(40):
        assert post("/api/auth/esqueci", {"email": f"lixo{i}@nada.invalid"})[0] == 200
    assert correio.enviados == []
    post("/api/auth/esqueci", {"email": "real-de-verdade@teste.local"})
    assert [e["to"] for e in correio.enviados] == [["real-de-verdade@teste.local"]]


def test_esqueci_teto_global_conta_so_contas_reais_e_avisa_no_log(correio, caplog):
    caplog.set_level("WARNING")
    for i in range(rotas._ESQUECI_TOTAL):
        criar_usuario(email=f"pessoa{i}@teste.local", senha=SENHA)
        post("/api/auth/esqueci", {"email": f"pessoa{i}@teste.local"})
    assert len(correio.enviados) == rotas._ESQUECI_TOTAL
    criar_usuario(email="a-mais@teste.local", senha=SENHA)
    s, _, b = post("/api/auth/esqueci", {"email": "a-mais@teste.local"})
    assert s == 200 and json_de(b) == {"ok": True, "minutos": 30}       # resposta igual
    assert len(correio.enviados) == rotas._ESQUECI_TOTAL                 # nada enviado
    assert "teto global" in caplog.text and "a-mais@teste.local" not in caplog.text


def test_esqueci_nao_derruba_convite_valido(correio):
    # Achado 15: o "esqueci" de um convidado trocava o convite (72 h) por um
    # link de recuperação, e a tela de Usuários seguia dizendo "enviado".
    # Rodada 3, achado 7: e quem pede quase sempre perdeu o convite — então o
    # PRÓPRIO convite sai de novo (sem matar o anterior). Rodada 4, achado 4:
    # com teto PRÓPRIO do "esqueci" (3 por hora), que não gasta o do admin.
    u = criar_usuario(email="convidado-http@teste.local")
    assert convites.enviar(u).ok is True
    (link_convite,) = correio.tokens()
    for _ in range(4):
        s, _, b = post("/api/auth/esqueci", {"email": "convidado-http@teste.local"})
        assert s == 200
    assert len(correio.enviados) == 1 + convites.LIMITE_ESQUECI_POR_HORA   # o 1º + 3 reenvios
    assert all("convite=1" in (e.get("text") or "") for e in correio.enviados)
    assert all(e["tags"] == [{"name": "tipo", "value": "convite"}] for e in correio.enviados)
    assert convites.estado(u.id)["estado"] == "enviado"
    assert len(set(correio.tokens())) == 1 + convites.LIMITE_ESQUECI_POR_HORA
    # decisão: cada convite que sai mata os anteriores; vale só o último
    *velhos, ultimo = correio.tokens()
    assert all(tokens.redefinir_com_token(t, "senha-do-convidado-1") is None for t in velhos)
    assert tokens.redefinir_com_token(ultimo, "senha-do-convidado-2") == u.id


def test_esqueci_de_convidado_com_convite_vencido_manda_recuperacao(correio, monkeypatch):
    u = criar_usuario(email="vencido@teste.local")
    tokens.criar(u.id, "convite", minutos=1)
    agora = time.time() + 120
    monkeypatch.setattr(db, "agora", lambda: agora)
    post("/api/auth/esqueci", {"email": "vencido@teste.local"})
    assert len(correio.enviados) == 1


def test_confirmar_2fa_conta_os_chutes_na_trava():
    # Achado 11: 2000 códigos errados em 1,5 s, sem trava nem rastro.
    u = criar_usuario(email="chute-2fa@teste.local", senha=SENHA)
    ck = sessao_de(u)
    s, _, b = post("/api/conta/2fa/iniciar", {"senha": SENHA}, cookies=ck)
    seg = json_de(b)["segredo"]
    errado = "000000" if totp.codigo_atual(seg) != "000000" else "111111"
    max_tent = contas.config().login_max_tentativas
    for _ in range(max_tent):
        assert post("/api/conta/2fa/confirmar", {"codigo": errado}, cookies=ck)[0] == 400
    s, h, b = post("/api/conta/2fa/confirmar", {"codigo": totp.codigo_atual(seg)}, cookies=ck)
    assert s == 429 and "Retry-After" in {k.title(): v for k, v in h.items()}
    assert usuarios.obter(u.id).totp_ativo is False                     # nem o certo passa
    textos = [i["texto"] for i in auditoria.listar(100)]
    assert textos.count("Código incorreto ao ativar a verificação em duas etapas") == max_tent
    # sem cadastro pendente, não há o que chutar — e não conta
    outro = criar_usuario(email="sem-pendente@teste.local", senha=SENHA)
    assert post("/api/conta/2fa/confirmar", {"codigo": "123456"}, cookies=sessao_de(outro))[0] == 400
    with db.read() as c:
        n = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ?",
                      ("sem-pendente@teste.local",)).fetchone()[0]
    assert n == 0


def test_senha_errada_nas_confirmacoes_aparece_na_auditoria():
    # Achado 28: 403 "Senha incorreta." contava na trava e não deixava rastro.
    u = criar_usuario(email="rastro@teste.local", senha=SENHA)
    ck = sessao_de(u)
    for path, dados in (("/api/conta/2fa/desligar", {"senha": "errada-1234567"}),
                        ("/api/conta/2fa/iniciar", {"senha": "errada-1234567"}),
                        ("/api/conta/2fa/recuperacao", {"senha": "errada-1234567"}),
                        ("/api/conta/senha", {"senha_atual": "errada-1234567",
                                              "senha_nova": "nova-senha-1234"})):
        assert post(path, dados, cookies=ck, headers={"User-Agent": "UA-rastro"})[0] == 403, path
    linhas = [i for i in auditoria.listar(100) if i["texto"].startswith("Senha incorreta ao confirmar")]
    assert len(linhas) == 4 and all(i["ator_id"] == u.id for i in linhas)


def test_redefinir_pela_rota_audita_navegador():
    u = criar_usuario(email="ua-redef@teste.local")
    tok = tokens.criar(u.id)
    s, _, _ = post("/api/auth/redefinir", {"token": tok, "senha": "senha-nova-pelo-link"},
                   headers={"User-Agent": "NavegadorX"})
    assert s == 200
    with db.read() as c:
        linha = c.execute("SELECT ip, user_agent FROM auditoria WHERE texto = ?",
                          ("Redefiniu a senha pelo link",)).fetchone()
    assert linha["user_agent"] == "NavegadorX" and linha["ip"] == "127.0.0.1"


@pytest.mark.parametrize("path", sorted(rotas.CAMINHOS_ABERTOS - {
    "/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci", "/api/auth/redefinir",
    "/api/auth/redefinir/abrir"}))
def test_telas_de_login_com_csp_frame_deny_e_referrer(path):
    # Achado 31 (GC SEGURANCA.md §6).
    import base64
    import hashlib
    s, h, b = get(path)
    assert s == 200
    csp = h.get("content-security-policy", "")
    for diretiva in ("default-src 'self'", "object-src 'none'", "base-uri 'none'",
                     "form-action 'self'", "frame-ancestors 'none'"):
        assert diretiva in csp, diretiva
    assert "unsafe-inline" not in csp
    # o script inline do tema entra pelo hash — e é o hash certo
    for corpo in re.findall(r"<script>(.*?)</script>", b.decode(), re.S):
        hs = base64.b64encode(hashlib.sha256(corpo.encode()).digest()).decode()
        assert f"'sha256-{hs}'" in csp
    assert h.get("x-frame-options") == "DENY"
    esperado = "no-referrer" if path == "/redefinir-senha" else "same-origin"
    assert h.get("referrer-policy") == esperado


# ── módulos: ações que mudam o acervo (achados 17 e 18) ──────────────────
@pytest.fixture
def acervo(tmp_path, monkeypatch):
    up = tmp_path / "uploads"
    up.mkdir()
    (up / "x.mp4").write_bytes(b"video")
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(wa, "RESULTS_DIR", str(tmp_path / "results"))
    mf = tmp_path / "media.json"
    mf.write_text(json.dumps([{"file": "x.mp4", "visibility": "public"}]))
    monkeypatch.setattr(wa, "MEDIA_FILE", str(mf))
    hf = tmp_path / "history.json"
    hf.write_text(json.dumps([{"file": "x.mp4", "visibility": "public", "name": "x"}]))
    monkeypatch.setattr(wa, "HISTORY_FILE", str(hf))
    return up / "x.mp4", mf, hf


_ACOES_DO_ACERVO = [
    ("DELETE", "/api/delete/x.mp4?scope=media", "Transcrições"),
    ("DELETE", "/api/delete/x.mp4?scope=transcription", "Transcrições"),
    ("DELETE", "/api/delete/x.mp4", "Transcrições"),
    ("POST", "/api/rename/x.mp4", "Transcrições"),
    ("POST", "/api/move-to-folder", "Transcrições"),
    ("POST", "/api/folders/create", "Transcrições"),
    ("DELETE", "/api/transcribe/tarefa1", "Transcrições"),
    ("POST", "/api/transcribe/tarefa1/pause", "Transcrições"),
    ("POST", "/api/transcribe/tarefa1/resume", "Transcrições"),
    ("POST", "/api/retry/x.mp4", "Transcrições"),
    ("POST", "/api/retry-batch", "Transcrições"),
]


@pytest.mark.parametrize("metodo, path, rotulo", _ACOES_DO_ACERVO)
def test_sem_transcricoes_nem_biblioteca_nao_muda_o_acervo(acervo, metodo, path, rotulo):
    video, mf, hf = acervo
    for mods in ([], ["carrosseis"], ["videos-salvos", "download"]):
        s, _, b = enviar(metodo, path, cookies=sessao("public", modulos=mods))
        assert s == 403, (mods, metodo, path, s)
        assert json_de(b)["detail"] == f"Você não tem acesso ao módulo {rotulo}."
    assert video.exists() and json.loads(mf.read_text()) and json.loads(hf.read_text())


@pytest.mark.parametrize("mods", [[], ["carrosseis"], ["transcricoes"], ["biblioteca"]])
def test_renomear_e_apagar_pasta_sao_so_do_admin_com_ou_sem_modulo(acervo, mods):
    # Rodada 3, achado 11: a mensagem de módulo sugeria que liberar o módulo resolvia.
    ck = sessao("public", modulos=mods)
    form = {"content-type": "application/x-www-form-urlencoded"}
    for path, corpo in (("/api/folders/rename", b"old_path=A&new_path=B"),
                        ("/api/folders/delete", b"path=A")):
        s, _, b = chamar(wa.app, "POST", path, headers=form, body=corpo, cookies=ck)
        assert s == 403 and json_de(b)["detail"] == NAO_ADMIN, (mods, path, b)


def test_apagar_e_renomear_por_transcricoes_exigem_o_modulo_transcricoes(acervo):
    video, _mf, _hf = acervo
    so_biblioteca = sessao("public", modulos=["biblioteca"])
    for metodo, path in (("DELETE", "/api/delete/x.mp4?scope=media"), ("POST", "/api/rename/x.mp4")):
        assert enviar(metodo, path, cookies=so_biblioteca)[0] == 403
    # pastas e reprocessar: a Biblioteca também faz, então passa do porteiro
    s, _, b = enviar("POST", "/api/retry-batch", cookies=so_biblioteca)
    assert not (s == 403 and "módulo" in json_de(b).get("detail", ""))
    assert video.exists()


def test_com_transcricoes_o_apagar_da_tela_continua(acervo):
    video, mf, _hf = acervo
    s, _, b = enviar("DELETE", "/api/delete/x.mp4?scope=media",
                     cookies=sessao("public", modulos=["transcricoes"]))
    assert s == 200 and json_de(b) == {"ok": True, "scope": "media"}
    assert not video.exists() and json.loads(mf.read_text()) == []


def test_ler_e_transcrever_continuam_abertos_sem_o_modulo(acervo):
    # A limitação registrada no README: as rotas de LEITURA são divididas.
    s, _, _ = get("/api/history", cookies=sessao("public", modulos=[]))
    assert s == 200


# ── bloqueio por módulo com caminhos FIXOS (achado 40) ───────────────────
# Lista escrita à mão, de propósito: derivar do próprio catálogo (como o teste de
# test_contas_modulos.py) deixava passar um prefixo apagado do catálogo.
_CAMINHOS_POR_MODULO = {
    "videos-salvos": [("GET", "/api/videos-salvos/videos"), ("DELETE", "/api/videos-salvos/videos/1"),
                      ("PUT", "/api/videos-salvos/settings"), ("DELETE", "/api/videos-salvos/colecoes/1")],
    "download": [("POST", "/api/download-advanced"), ("POST", "/api/resolve-playlist")],
    "biblioteca": [("GET", "/api/media-history"), ("DELETE", "/api/delete-media/x.mp4"),
                   ("GET", "/api/download-media-full/x.mp4"), ("POST", "/api/download-media-zip")],
    "carrosseis": [("GET", "/api/carousel/list"), ("POST", "/api/carousel/create"),
                   ("GET", "/api/carousel-share/tok")],
}


@pytest.mark.parametrize("modulo", sorted(_CAMINHOS_POR_MODULO))
def test_sem_o_modulo_a_api_dele_responde_403(modulo):
    outros = [m for m in contas.modulos.CONCEDIVEIS if m != modulo]
    ck = sessao("public", modulos=outros)
    rotulo = contas.modulos.obter(modulo).rotulo
    for metodo, path in _CAMINHOS_POR_MODULO[modulo]:
        s, _, b = enviar(metodo, path, cookies=ck) if metodo != "GET" else get(path, cookies=ck)
        assert s == 403, (modulo, metodo, path, s)
        assert json_de(b)["detail"] == f"Você não tem acesso ao módulo {rotulo}."


# ── 409 precisa_2fa em TODA rota de administração (achado 38) ────────────
def _rotas_admin():
    out = []
    for r in wa.app.routes:
        p = getattr(r, "path", "")
        if p.startswith("/api/contas/admin"):
            for m in sorted(getattr(r, "methods", None) or ()):
                if m != "HEAD":
                    out.append((m, p.replace("{usuario_id}", "1")))
    return out


def test_lista_de_rotas_de_admin_nao_esta_vazia():
    metodos = {m for m, _ in _rotas_admin()}
    assert len(_rotas_admin()) >= 9 and {"GET", "POST", "PATCH", "PUT", "DELETE"} <= metodos


@pytest.mark.parametrize("metodo, path", _rotas_admin())
def test_admin_sem_2fa_recebe_409_em_toda_rota_de_administracao(metodo, path):
    alvo = criar_usuario()
    path = path.replace("/usuarios/1", f"/usuarios/{alvo.id}")
    ck = sessao("admin")
    antes = len(usuarios.listar())
    corpo = {"email": "novo-admin@teste.local", "is_admin": True, "enviar_convite": False,
             "senha": SENHA, "modulos": [], "ativo": False}
    s, _, b = enviar(metodo, path, corpo, cookies=ck)
    assert s == 409, (metodo, path, s, b)
    assert json_de(b) == {"detail": PRECISA_2FA, "precisa_2fa": True}
    assert len(usuarios.listar()) == antes and usuarios.obter(alvo.id).ativo


# ── chaves de API: quem criou e quem revogou (achado 19, parte a) ────────
def test_criar_e_revogar_chave_de_api_vai_para_a_auditoria_com_o_ator():
    adm, ck = _admin_pronto(email="dono-da-chave@teste.local")
    from _asgi import multipart
    corpo, ct = multipart({"name": "n8n", "description": ""})
    s, _, b = chamar(wa.app, "POST", "/api/integracoes/chaves", headers={"content-type": ct},
                     body=corpo, cookies=ck)
    assert s == 200
    j = json_de(b)
    s, _, _ = chamar(wa.app, "POST", f"/api/integracoes/chaves/{j['record']['id']}/revogar",
                     cookies=ck)
    assert s == 200
    linhas = {i["texto"]: i for i in auditoria.listar(50)}
    criou = linhas[f"Criou a chave de API “n8n” ({j['record']['prefix']})"]
    revogou = linhas[f"Revogou a chave de API {j['record']['prefix']}"]
    assert criou["ator_id"] == revogou["ator_id"] == adm.id
    assert j["key"] not in repr(auditoria.listar(50))                  # nunca o texto da chave


# ── Idempotency-Key por conta (achado 20) ────────────────────────────────
def test_idempotency_key_da_sessao_e_por_conta():
    class _Estado:
        def __init__(self, uid=None, kid=None):
            self.api_key_id = kid
            self.usuario = types.SimpleNamespace(id=uid) if uid else None

    def chave(**kw):
        return wa._v1_idem_key(types.SimpleNamespace(state=_Estado(**kw)), "job-1")

    assert chave(uid=1) != chave(uid=2)
    assert chave(uid=1) == chave(uid=1) == "u1:job-1"
    assert chave(kid="abc") == "abc:job-1"


def test_acoes_do_acervo_apontam_para_rotas_que_existem():
    # Cada regra de `modulos._ACOES_DO_ACERVO` casa com pelo menos uma rota real
    # do app (com o parâmetro trocado por um valor): renomear uma rota sem
    # atualizar a regra reabriria a ação sem nenhum outro teste perceber.
    reais = []
    for r in wa.app.routes:
        p = getattr(r, "path", "")
        for m in getattr(r, "methods", None) or ():
            reais.append((m, re.sub(r"\{[^}]+\}", "x1", p)))
    for metodos, padrao, _mods in contas.modulos._ACOES_DO_ACERVO:
        assert any(m in metodos and padrao.match(p) for m, p in reais), padrao.pattern


def test_bloqueio_acao_basta_um_dos_modulos():
    b = contas.modulos.bloqueio_acao
    assert b("POST", "/api/folders/create", frozenset({"biblioteca"}), False) is None
    assert b("POST", "/api/folders/create", frozenset(), False) == "transcricoes"
    assert b("DELETE", "/api/delete/a.mp4", frozenset({"biblioteca"}), False) == "transcricoes"
    assert b("GET", "/api/delete/a.mp4", frozenset(), False) is None        # outro método
    assert b("POST", "/api/transcribe", frozenset(), False) is None         # transcrever segue aberto
    assert b("DELETE", "/api/delete/a.mp4", frozenset(), True) is None      # admin


# ══ rodada 2 da auditoria ═════════════════════════════════════════════════
import threading  # noqa: E402
from urllib.parse import quote as _quote  # noqa: E402

from contas import acesso, cripto, senhas, tentativas  # noqa: E402


def _form(campos):
    return ("&".join(f"{k}={_quote(str(v))}" for k, v in campos.items()).encode(),
            {"content-type": "application/x-www-form-urlencoded"})


def enviar_form(metodo, path, campos, cookies=None):
    body, h = _form(campos)
    return chamar(wa.app, metodo, path, headers=h, body=body, cookies=cookies)


# ── achado 1: resolve-playlist ────────────────────────────────────────────
def test_resolve_playlist_nao_e_get_e_roda_fora_do_laco(monkeypatch):
    # GET com efeito de rede: um link em outro site levava a vítima logada a
    # fazer o servidor buscar a URL do atacante (e travava o laço de eventos).
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    vistos = []

    def resolver(url):
        vistos.append((url, threading.current_thread() is threading.main_thread()))
        return [url + "/1", url + "/2"], "Lista"
    monkeypatch.setattr(wa, "_resolve_playlist_urls", resolver)
    ck = sessao("public", modulos=["download", "biblioteca"])
    s, _, _b = get("/api/resolve-playlist?url=https%3A%2F%2Fatacante.example%2Flento", cookies=ck)
    assert s == 405 and vistos == []
    # sem o X-WT-CSRF (o que um formulário de outro site manda): 403
    s, _, b = enviar("POST", "/api/resolve-playlist", {"url": "https://a.example/p"},
                     cookies=ck, csrf=False)
    assert s == 403 and json_de(b)["detail"] == CSRF_MSG and vistos == []
    s, _, b = enviar("POST", "/api/resolve-playlist", {"url": "https://a.example/p"}, cookies=ck)
    assert s == 200, b
    assert json_de(b) == {"is_playlist": True, "count": 2, "truncated": False,
                          "playlist_title": "Lista"}
    # rodou numa thread do pool, não no laço de eventos (que é a thread principal aqui)
    assert vistos == [("https://a.example/p", False)]


def test_download_js_chama_resolve_playlist_por_post():
    js = open(os.path.join(_ROOT, "static/js/pages/download.js"), encoding="utf-8").read()
    assert "/api/resolve-playlist?url=" not in js
    assert re.search(r"fetch\('/api/resolve-playlist',\s*\{\s*method: 'POST'", js)


# ── achado 2: surrogate solto ─────────────────────────────────────────────
def _linhas_tentativa(email):
    with db.read() as c:
        return [r[0] for r in c.execute("SELECT conta FROM tentativas_login WHERE email = ?",
                                        (tentativas.chave_email(email),))]


def test_surrogate_solto_vira_falha_comum_e_nao_500(caplog):
    caplog.set_level("DEBUG")
    criar_usuario(email="sur@teste.local", senha=SENHA)
    for email in ("sur@teste.local", "naoexiste-sur@teste.local"):
        s, _, b = post("/api/auth/login", {"email": email, "senha": "abcdefgh\ud800"})
        assert s == 401 and json_de(b)["detail"] == "E-mail ou senha incorretos.", (email, s, b)
        assert _linhas_tentativa(email) == [1]          # contou na trava, como qualquer erro
    s, _, b = post("/api/auth/login", {"email": "a\ud800@teste.local", "senha": SENHA})
    assert s == 401, b
    assert "ilegível" not in caplog.text and "UnicodeEncodeError" not in caplog.text
    s, _, b = post("/api/auth/2fa", {"desafio": "ab\ud800", "codigo": "123456"})
    assert s == 401, b
    s, _, b = post("/api/auth/redefinir", {"token": "ab\ud800", "senha": "senha-nova-forte-1"})
    assert s in (400, 401), b
    assert "Traceback" not in caplog.text


def test_senhas_aguentam_surrogate_sem_estourar():
    h = senhas.gerar_hash("x" * 10)
    assert senhas.confere(h, "abc\udfff") is False
    senhas.gastar_custo("\ud800")
    assert len(sessoes.sha("\ud800")) == 64


# ── achado 3: barrada não grava nada ──────────────────────────────────────
def test_login_barrado_pela_trava_nao_grava_linha():
    criar_usuario(email="barra@teste.local", senha=SENHA)
    for _ in range(contas.config().login_max_tentativas):
        tentativas.registrar_falha("barra@teste.local")
    antes = _linhas_tentativa("barra@teste.local")
    for _ in range(5):
        assert post("/api/auth/login", {"email": "barra@teste.local", "senha": "chute-qualquer"})[0] == 429
    assert _linhas_tentativa("barra@teste.local") == antes


# ── achado 4: login que já estava no meio do scrypt ───────────────────────
def _no_meio_do_scrypt(monkeypatch, acao):
    """Roda `acao()` logo depois da conferência da senha do PRIMEIRO login."""
    orig = acesso.senhas.confere
    feito = {"n": 0}

    def confere(h, s):
        ok = orig(h, s)
        if ok and not feito["n"]:
            feito["n"] = 1
            acao()
        return ok
    monkeypatch.setattr(acesso.senhas, "confere", confere)
    return feito


def _sessoes_vivas(uid):
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = ? AND revogado_em IS NULL",
                         (uid,)).fetchone()[0]


def test_login_em_andamento_nao_abre_sessao_depois_que_o_2fa_liga(monkeypatch):
    u = criar_usuario(email="corrida@teste.local", senha=SENHA)
    segredo = dois_fatores.iniciar(u.id)

    def liga_2fa():
        assert dois_fatores.confirmar(u.id, totp.codigo_atual(segredo))
        dois_fatores.gerar_codigos(u.id)
        sessoes.girar(u.id, motivo="2fa")
    feito = _no_meio_do_scrypt(monkeypatch, liga_2fa)
    s, h, b = _login("corrida@teste.local")
    assert feito["n"] == 1 and usuarios.obter(u.id).totp_ativo
    assert s == 401 and json_de(b)["detail"] == sessoes.CONTA_MUDOU, b
    assert "wt_sessao" not in _set_cookies(h) or _apagado(_set_cookies(h)["wt_sessao"][1])
    # só a sessão do girar (a da dona) está viva
    assert _sessoes_vivas(u.id) == 1
    # entrando de novo, cai no desafio
    s, _h, b = _login("corrida@teste.local")
    assert s == 200 and json_de(b).get("precisa_2fa") is True


def test_login_em_andamento_com_a_senha_antiga_nao_abre_sessao(monkeypatch):
    u = criar_usuario(email="corrida-senha@teste.local", senha=SENHA)
    _no_meio_do_scrypt(monkeypatch, lambda: (usuarios.definir_senha(u.id, "outra-senha-forte-9"),
                                             sessoes.girar(u.id, motivo="senha")))
    s, _h, b = _login("corrida-senha@teste.local")
    assert s == 401, b
    assert _sessoes_vivas(u.id) == 1
    assert _login("corrida-senha@teste.local", "outra-senha-forte-9")[0] == 200


def test_desafio_aberto_com_a_senha_antiga_no_meio_da_troca_nao_entra(monkeypatch):
    u = criar_usuario(email="corrida-2fa@teste.local", senha=SENHA, totp=True)
    _no_meio_do_scrypt(monkeypatch, lambda: usuarios.definir_senha(u.id, "outra-senha-forte-9"))
    s, _h, b = _login("corrida-2fa@teste.local")
    assert s == 200 and json_de(b)["precisa_2fa"] is True
    codigo = codigo_totp(usuario_totp_segredo(u.id))
    s, _h, b = post("/api/auth/2fa", {"desafio": json_de(b)["desafio"], "codigo": codigo})
    assert s == 401, b
    assert _sessoes_vivas(u.id) == 0


def test_login_normal_continua_entrando():
    criar_usuario(email="normal@teste.local", senha=SENHA)
    assert _login("normal@teste.local")[0] == 200


# ── achado 5: dois envios ao mesmo tempo ──────────────────────────────────
@pytest.mark.parametrize("ordem", ["a_primeiro", "b_primeiro"])
def test_dois_envios_simultaneos_deixam_o_mais_novo_valendo(ordem):
    u = criar_usuario(email="dois-envios@teste.local")
    ta = tokens.criar(u.id, "recuperacao", invalidar_anteriores=False)
    tb = tokens.criar(u.id, "recuperacao", invalidar_anteriores=False)
    for t in ((ta, tb) if ordem == "a_primeiro" else (tb, ta)):
        tokens.efetivar(u.id, t)
    assert tokens.redefinir_com_token(tb, "senha-nova-forte-1") == u.id


def test_corrida_real_de_dois_esqueci_deixa_um_link_valendo(correio, monkeypatch):
    u = criar_usuario(email="corrida-esq@teste.local")
    barreira = threading.Barrier(2, timeout=5)
    enviados = []

    def post_lento(url, *a, json=None, **k):
        enviados.append(json)
        barreira.wait()            # os dois envios no ar ao mesmo tempo
        return _Resp(200, {"id": f"msg_{len(enviados)}"})
    monkeypatch.setattr(requests, "post", post_lento)
    ths = [threading.Thread(target=convites.enviar_recuperacao, args=(u,)) for _ in range(2)]
    for t in ths:
        t.start()
    for t in ths:
        t.join(10)
    links = [re.search(r"token=([A-Za-z0-9_\-]+)", e["text"]).group(1) for e in enviados]
    assert len(links) == 2
    validos = [t for t in links if tokens.redefinir_com_token(t, "senha-nova-forte-1") is not None]
    assert len(validos) == 1


# ── achado 6: resposta ambígua do Resend ──────────────────────────────────
def _resend_ambiguo(monkeypatch, segunda):
    corpos = []

    def post(url, *a, json=None, **k):
        corpos.append(json)
        if len(corpos) == 1:
            raise requests.ReadTimeout("o Resend recebeu, a resposta não veio")
        return segunda()
    monkeypatch.setattr(requests, "post", post)
    return corpos


def _tok(corpo):
    return re.search(r"token=([A-Za-z0-9_\-]+)", corpo["text"]).group(1)


def test_timeout_seguido_de_409_nao_mata_o_link_que_pode_ter_chegado(correio, monkeypatch):
    u = criar_usuario(email="ambiguo@teste.local")
    anterior = tokens.criar(u.id, "recuperacao")
    corpos = _resend_ambiguo(monkeypatch, lambda: _Resp(409, {
        "name": "concurrent_idempotent_requests",
        "message": "another request in progress with the same idempotency key"}))
    convites.enviar_recuperacao(u)
    assert len(corpos) == 2 and _tok(corpos[0]) == _tok(corpos[1])
    assert tokens.tem_link_vivo(u.id, "recuperacao")
    # os dois valem até vencer: o do e-mail que pode ter chegado e o anterior
    novo = _tok(corpos[0])
    with db.read() as c:
        vivos = c.execute("SELECT COUNT(*) FROM tokens_senha WHERE usuario_id = ? AND usado_em IS NULL",
                          (u.id,)).fetchone()[0]
    assert vivos == 2
    assert tokens.redefinir_com_token(novo, "senha-nova-forte-1") == u.id
    assert anterior


def test_dois_timeouts_tambem_sao_incertos_e_o_convite_nao_diz_nada_foi_perdido(correio, monkeypatch):
    def segunda():
        raise requests.ReadTimeout("de novo")
    corpos = _resend_ambiguo(monkeypatch, segunda)
    r = email_resend.enviar("x@teste.local", "a", "<p>a</p>", "a")
    assert r.ok is False and r.incerto is True and "pode ter saído" in r.motivo
    u = criar_usuario(email="conv-ambiguo@teste.local")
    corpos.clear()
    envio = convites.enviar(u, por="terminal")
    assert envio.ok is False and "Nada foi perdido" not in envio.mensagem
    assert tokens.redefinir_com_token(_tok(corpos[0]), "senha-nova-forte-1") == u.id


def test_erro_certo_do_resend_continua_descartando(correio, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(401, {"name": "restricted_api_key"}))
    r = email_resend.enviar("x@teste.local", "a", "<p>a</p>", "a")
    assert r.ok is False and r.incerto is False
    def nao_conecta(*a, **k):
        raise requests.ConnectTimeout("nem conectou")
    monkeypatch.setattr(requests, "post", nao_conecta)
    r = email_resend.enviar("x@teste.local", "a", "<p>a</p>", "a")
    assert r.ok is False and r.incerto is False
    u = criar_usuario(email="nao-conectou@teste.local")
    convites.enviar_recuperacao(u)
    assert not tokens.tem_link_vivo(u.id, "recuperacao")


# ── achados 8, 9 e 11: acervo ─────────────────────────────────────────────
@pytest.fixture
def acervo2(tmp_path, monkeypatch):
    up = tmp_path / "uploads"
    up.mkdir()
    for nome in ("aula.mp4", "so_biblioteca.mp4", "abcd1234_download.mp4"):
        (up / nome).write_bytes(b"video")
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(wa, "RESULTS_DIR", str(tmp_path / "results"))
    mf = tmp_path / "media.json"
    mf.write_text(json.dumps([
        {"file": "aula.mp4", "name": "aula.mp4", "visibility": "public", "status": "done"},
        {"file": "so_biblioteca.mp4", "name": "so_biblioteca.mp4", "visibility": "public", "status": "done"},
        {"file": "abcd1234_download.mp4", "name": "Vídeo.mp4", "visibility": "public", "status": "done"},
    ]))
    monkeypatch.setattr(wa, "MEDIA_FILE", str(mf))
    hf = tmp_path / "history.json"
    hf.write_text(json.dumps([{"file": "aula.mp4", "name": "aula", "visibility": "public",
                               "status": "done", "folder": "Cursos/2026", "mode": "large-v3"}]))
    monkeypatch.setattr(wa, "HISTORY_FILE", str(hf))
    disparadas = []
    monkeypatch.setattr(wa, "_run_transcription", lambda *a, **k: disparadas.append(a))
    monkeypatch.setattr(wa, "_pending_vis", {})
    return up, mf, hf, disparadas


def _hist(hf, arquivo):
    return next((h for h in json.loads(hf.read_text()) if h["file"] == arquivo), None)


def test_transcribe_existing_exige_transcricoes_ou_biblioteca(acervo2):
    _up, _mf, hf, disparadas = acervo2
    campos = {"files": "aula.mp4", "model": "turbo", "task": "translate", "language": "en"}
    for mods in ([], ["carrosseis"], ["download", "videos-salvos"]):
        s, _, b = enviar_form("POST", "/api/transcribe-existing", campos,
                              cookies=sessao("public", modulos=mods))
        assert s == 403, (mods, s, b)
    assert disparadas == [] and _hist(hf, "aula.mp4")["folder"] == "Cursos/2026"


def test_transcribe_existing_da_equipe_nao_tira_o_item_da_pasta(acervo2):
    _up, _mf, hf, _disparadas = acervo2
    ck = sessao("public", modulos=["biblioteca"])
    s, _, b = enviar_form("POST", "/api/transcribe-existing",
                          {"files": "aula.mp4", "model": "turbo", "folder": "Outra"}, cookies=ck)
    assert s == 200, b
    h = _hist(hf, "aula.mp4")
    assert h["folder"] == "Cursos/2026" and h["visibility"] == "public"


def test_transcribe_existing_de_item_publico_da_biblioteca_continua_publico(acervo2):
    # Achado 11: a entrada nova do histórico nascia "private" (sem marca
    # pendente, como depois de um restart) e trancava o original para a equipe.
    _up, _mf, hf, _disparadas = acervo2
    ck = sessao("public", modulos=["biblioteca", "transcricoes"])
    assert get("/api/download-media/abcd1234_download.mp4", cookies=ck)[0] == 200
    s, _, b = enviar_form("POST", "/api/transcribe-existing",
                          {"files": "abcd1234_download.mp4", "model": "turbo"}, cookies=ck)
    assert s == 200, b
    assert _hist(hf, "abcd1234_download.mp4")["visibility"] == "public"
    assert get("/api/download-media/abcd1234_download.mp4", cookies=ck)[0] == 200


def test_apagar_item_so_da_biblioteca_exige_o_modulo_biblioteca(acervo2):
    up, mf, _hf, _d = acervo2
    so_transcricoes = sessao("public", modulos=["transcricoes"])
    for scope in ("media", "both"):
        s, _, b = enviar("DELETE", f"/api/delete/so_biblioteca.mp4?scope={scope}", cookies=so_transcricoes)
        assert s == 403 and json_de(b)["detail"] == "Você não tem acesso ao módulo Repositório de Mídia.", b
    body, h = _form({"new_name": "Outro nome"})
    s, _, _b = chamar(wa.app, "POST", "/api/rename/so_biblioteca.mp4", headers=h, body=body,
                      cookies=so_transcricoes)
    assert s == 403
    assert (up / "so_biblioteca.mp4").exists()
    assert any(m["file"] == "so_biblioteca.mp4" for m in json.loads(mf.read_text()))
    # com a Biblioteca, passa; e item do histórico continua só com Transcrições
    s, _, _b = enviar("DELETE", "/api/delete/so_biblioteca.mp4?scope=media",
                      cookies=sessao("public", modulos=["transcricoes", "biblioteca"]))
    assert s == 200 and not (up / "so_biblioteca.mp4").exists()
    s, _, _b = enviar("DELETE", "/api/delete/aula.mp4?scope=media", cookies=so_transcricoes)
    assert s == 200


# ── achado 12: Download Avançado "Original" ───────────────────────────────
def test_download_original_mantem_a_visibilidade_e_nao_deixa_fantasma(tmp_path, monkeypatch):
    up = tmp_path / "up"
    up.mkdir()
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    mf = tmp_path / "media.json"
    monkeypatch.setattr(wa, "MEDIA_FILE", str(mf))
    monkeypatch.setattr(wa, "_pending_vis", {})
    monkeypatch.setattr(wa, "_build_ydl_opts", lambda url, hook, **k: {})

    def baixa(url, opts, task_id, filename, **k):
        (up / (os.path.splitext(filename)[0] + ".m4a")).write_bytes(b"audio")
        return {"title": "Podcast"}
    monkeypatch.setattr(wa, "_ydl_download_with_fallback", baixa)
    tid = "deadbeef-0000-0000-0000-000000000000"
    wa._run_download_only(tid, "https://exemplo.org/a", "audio", "best",
                          audio_format="original", visibility="public")
    media = json.loads(mf.read_text())
    assert [(m["file"], m.get("visibility"), m.get("status")) for m in media] == [
        ("deadbeef_download.m4a", "public", "done")]


# ── achado 14: Swagger pela sessão ────────────────────────────────────────
def test_v1_por_cookie_sem_csrf_explica_que_e_preciso_a_chave():
    _adm, ck = _admin_pronto()
    s, _, b = enviar("DELETE", "/api/v1/transcriptions/naoexiste", cookies=ck,
                     headers={"Origin": "http://testserver"}, csrf=False)
    assert s == 403
    assert "Authorize" in b.decode() and "Recarregue" not in b.decode()
    s, _, _b = enviar("DELETE", "/api/v1/transcriptions/naoexiste", cookies=ck)
    assert s == 404


# ── achados 15, 16 e 17: aviso de boot ────────────────────────────────────
def test_boot_sem_admin_imprime_o_comando_com_o_python_e_a_pasta_reais(capsys):
    wa._contas_no_boot()
    out = capsys.readouterr().out
    assert "Nenhuma conta de administrador" in out
    assert f"{sys.executable} -m contas.cli criar-admin" in out and wa.SCRIPT_DIR in out


def test_boot_com_admin_so_convidado_ainda_avisa(capsys):
    criar_usuario("admin", email="dono-sem-senha@teste.local")
    wa._contas_no_boot()
    out = capsys.readouterr().out
    assert "ainda não criaram a senha" in out and "definir-senha" in out
    criar_usuario("admin", email="dono@teste.local", senha=SENHA)
    wa._contas_no_boot()
    assert capsys.readouterr().out == ""


def test_boot_avisa_quando_a_chave_mestra_nao_le_o_2fa(tmp_path, capsys):
    criar_usuario("admin", email="com-2fa@teste.local", senha=SENHA, totp=True)
    wa._contas_no_boot()
    assert "ATENÇÃO" not in capsys.readouterr().out
    antes = cripto._path
    try:
        cripto.set_key_path(str(tmp_path / "chave-nova"))   # o arquivo "sumiu": nasce outra
        wa._contas_no_boot()
    finally:
        cripto.set_key_path(antes)
    out = capsys.readouterr().out
    assert "ATENÇÃO" in out and "com-2fa@teste.local" in out and "desligar-2fa" in out


# ── achado 18: CSP em Minha conta e Usuários ──────────────────────────────
def test_minha_conta_e_usuarios_saem_com_csp_e_referrer_policy():
    _adm, ck = _admin_pronto()
    for path in ("/conta", "/admin/usuarios"):
        s, h, _b = get(path, cookies=ck)
        assert s == 200, path
        csp = h.get("content-security-policy", "")
        for trecho in ("connect-src 'self'", "frame-ancestors 'none'", "form-action 'self'",
                       "object-src 'none'", "base-uri 'none'"):
            assert trecho in csp, (path, trecho)
        assert h.get("referrer-policy") == "same-origin" and h.get("x-frame-options") == "DENY"
    # as outras telas ganham a CSP global (rodada 5): fecha a saída, deixa o
    # inline do layout
    s, h, _b = get("/transcricoes", cookies=ck)
    csp = h.get("content-security-policy", "")
    assert s == 200 and csp == wa._CSP_GLOBAL
    for trecho in ("connect-src 'self'", "form-action 'self'", "object-src 'none'",
                   "base-uri 'none'", "frame-ancestors 'self'"):
        assert trecho in csp, trecho
    # D6: default-src fechado, mas o onclick/style inline do layout segue valendo
    assert "default-src 'self'" in csp and "script-src 'self' 'unsafe-inline'" in csp
    assert h.get("referrer-policy") == "same-origin" and h.get("x-frame-options") == "SAMEORIGIN"
    # e as respostas da API e do porteiro também
    for path, cookies in (("/api/history", ck), ("/api/history", None)):
        s, h, _b = get(path, cookies=cookies)
        assert h.get("content-security-policy") == wa._CSP_GLOBAL, (path, s)
        assert h.get("referrer-policy") == "same-origin"


# ── achado 25: tirar módulo / admin vale na sessão já aberta ──────────────
def test_tirar_modulo_vale_na_hora_para_a_sessao_aberta():
    _adm, ck_adm = _admin_pronto()
    alvo = criar_usuario(modulos=["carrosseis", "transcricoes"])
    ck = sessao_de(alvo)
    s, _, _b = get("/api/carousel/list", cookies=ck)
    assert s != 403
    s, _, _b = enviar("PUT", f"/api/contas/admin/usuarios/{alvo.id}/modulos",
                      {"modulos": ["transcricoes"]}, cookies=ck_adm)
    assert s == 200
    s, _, b = get("/api/carousel/list", cookies=ck)        # o MESMO cookie
    assert s == 403 and json_de(b)["detail"] == "Você não tem acesso ao módulo Carrosséis."


def test_rebaixar_admin_vale_na_hora_para_a_sessao_aberta():
    _adm, ck_adm = _admin_pronto()
    outro = criar_usuario("admin", totp=True)
    ck = sessao_de(outro)
    assert get("/api/integracoes/chaves", cookies=ck)[0] == 200
    s, _, b = enviar("PATCH", f"/api/contas/admin/usuarios/{outro.id}", {"is_admin": False, "senha": SENHA},
                     cookies=ck_adm)
    assert s == 200, b
    s, _, b = get("/api/integracoes/chaves", cookies=ck)   # o MESMO cookie
    assert s == 403 and json_de(b)["detail"] == NAO_ADMIN


# ── achado 27: esqueci de conta desativada ────────────────────────────────
def test_esqueci_de_conta_desativada_nao_manda_link(correio):
    u = criar_usuario(email="desativada@teste.local", senha=SENHA)
    usuarios.atualizar(u.id, ativo=False)
    s, _, b = post("/api/auth/esqueci", {"email": "desativada@teste.local"})
    assert s == 200 and json_de(b) == {"ok": True, "minutos": 30}
    assert correio.enviados == [] and _contar_tokens() == 0


# ══ rodada 3 ══════════════════════════════════════════════════════════════
import base64  # noqa: E402
import hashlib  # noqa: E402
import threading  # noqa: E402
import zipfile  # noqa: E402

from urllib3.exceptions import NewConnectionError, ProtocolError  # noqa: E402


# ── achado 2: ZIP por GET — navegação de outro site e laço de eventos ───────
_ZIPS_GET = ("/api/download-all", "/api/download-media-full/aula.mp4",
             "/api/download-with-original/aula.mp4", "/api/kb/zip?folder=Aulas")


def _acervo_com_resultado(acervo2, tmp_path, monkeypatch):
    monkeypatch.setattr(wa, "DATA_DIR", str(tmp_path))
    # base de conhecimento de uma pasta, para o /api/kb/zip (rodada 4, achado 2)
    kb_dir = tmp_path / "kb"
    monkeypatch.setattr(wa, "KB_DIR", str(kb_dir))
    raiz_kb = wa.kb.kb_path_for(str(kb_dir), "Aulas")
    os.makedirs(raiz_kb, exist_ok=True)
    with open(os.path.join(raiz_kb, "fonte.md"), "w") as f:
        f.write("fonte da base")
    base = wa._result_base("aula.mp4")
    d = tmp_path / "results" / base
    d.mkdir(parents=True)
    (d / f"{base}.txt").write_text("texto da aula")


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_zip_por_get_recusa_navegacao_vinda_de_outro_site(acervo2, tmp_path, monkeypatch, site):
    _acervo_com_resultado(acervo2, tmp_path, monkeypatch)
    _adm, ck = _admin_pronto()
    for rota in _ZIPS_GET:
        s, _, b = get(rota, cookies=ck, headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "navigate",
                                                 "Referer": "https://evil.example/"})
        assert s == 403, (rota, s)
    assert not list(tmp_path.glob("*.zip"))                   # nada foi montado


def test_zip_por_get_da_propria_tela_monta_fora_do_laco_de_eventos(acervo2, tmp_path, monkeypatch):
    _acervo_com_resultado(acervo2, tmp_path, monkeypatch)
    _adm, ck = _admin_pronto()
    principal = threading.main_thread()
    threads = []
    real = zipfile.ZipFile

    def espia(*a, **k):
        threads.append(threading.current_thread())
        return real(*a, **k)

    monkeypatch.setattr(wa.zipfile, "ZipFile", espia)
    for rota in _ZIPS_GET:
        for site in ("same-origin", "none", None):
            h = {"Sec-Fetch-Site": site} if site else None
            s, hd, _b = get(rota, cookies=ck, headers=h)
            assert s == 200, (rota, site, s)
            assert "zip" in hd.get("content-type", "") or "attachment" in hd.get("content-disposition", "")
    assert threads and all(t is not principal for t in threads)


# ── achado 3: Swagger com versão exata, SRI e CSP ───────────────────────────
def test_swagger_da_api_tem_versao_fixa_sri_e_csp():
    _adm, ck = _admin_pronto()
    s, h, b = get("/api/v1/docs", cookies=ck)
    assert s == 200
    html = b.decode()
    assert "swagger-ui-dist@5/" not in html                      # nada de versão flutuante
    scripts = re.findall(r"<script src=\"([^\"]+)\"([^>]*)>", html)
    assert scripts and all("integrity=\"sha256-" in attrs and "crossorigin" in attrs
                           for _src, attrs in scripts)
    assert all(re.search(r"swagger-ui-dist@\d+\.\d+\.\d+/", src) for src, _ in scripts)
    css = re.findall(r"<link type=\"text/css\" rel=\"stylesheet\" href=\"([^\"]+)\"([^>]*)>", html)
    assert css and all("integrity=\"sha256-" in attrs for _href, attrs in css)
    csp = h.get("content-security-policy", "")
    for trecho in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'",
                   "object-src 'none'", "base-uri 'none'"):
        assert trecho in csp, trecho
    assert "'unsafe-inline'" not in csp.split("script-src", 1)[1].split(";", 1)[0]
    for corpo in re.findall(r"<script>(.*?)</script>", html, re.S):
        hs = base64.b64encode(hashlib.sha256(corpo.encode()).digest()).decode()
        assert f"'sha256-{hs}'" in csp
    assert "fastapi.tiangolo.com" not in html


# ── achado 5: conexão caída depois de mandar é incerta ──────────────────────
def _caiu_no_envio():
    return requests.ConnectionError(ProtocolError("Connection aborted.",
                                                  ConnectionResetError("RemoteDisconnected")))


def _nao_conectou():
    from urllib3.exceptions import MaxRetryError
    razao = NewConnectionError(None, "Failed to establish a new connection: [Errno 61] refused")
    return requests.ConnectionError(MaxRetryError(None, "/emails", reason=razao))


@pytest.mark.parametrize("erro", [_caiu_no_envio, lambda: requests.exceptions.ChunkedEncodingError("quebrou")])
def test_erro_de_rede_depois_de_mandar_nao_mata_o_link(correio, monkeypatch, erro):
    corpos = []

    def post(url, *a, json=None, **k):
        corpos.append(json)
        raise erro()
    monkeypatch.setattr(requests, "post", post)
    r = email_resend.enviar("x@teste.local", "a", "<p>a</p>", "a")
    assert r.ok is False and r.incerto is True and "pode ter saído" in r.motivo
    assert len(corpos) == 2                                       # repetiu com a mesma chave
    u = criar_usuario(email=f"rede-{len(corpos)}-{id(erro)}@teste.local")
    corpos.clear()
    convites.enviar_recuperacao(u)
    assert tokens.tem_link_vivo(u.id, "recuperacao")
    assert tokens.redefinir_com_token(_tok(corpos[0]), "senha-nova-forte-1") == u.id
    corpos.clear()
    v = criar_usuario(email=f"conv-rede-{id(erro)}@teste.local")
    envio = convites.enviar(v, por="terminal")
    assert envio.ok is False and "Nada foi perdido" not in envio.mensagem
    assert tokens.redefinir_com_token(_tok(corpos[0]), "senha-nova-forte-2") == v.id


def test_conexao_que_nem_abriu_continua_sendo_falha_certa(correio, monkeypatch):
    def post(*a, **k):
        raise _nao_conectou()
    monkeypatch.setattr(requests, "post", post)
    r = email_resend.enviar("x@teste.local", "a", "<p>a</p>", "a")
    assert r.ok is False and r.incerto is False and r.motivo == "Não foi possível conectar ao Resend."
    u = criar_usuario(email="nem-abriu@teste.local")
    convites.enviar_recuperacao(u)
    assert not tokens.tem_link_vivo(u.id, "recuperacao")


# ── achado 6: o "esqueci" não derruba o link entregue à mão ────────────────
def test_esqueci_com_envio_ok_mata_os_links_anteriores_inclusive_o_da_cli(correio):
    # decisão do usuário: o e-mail novo que sai mata os anteriores (o link da CLI também)
    u = criar_usuario(email="manual@teste.local", senha=SENHA)
    manual = tokens.criar(u.id, "recuperacao")                 # o que `cli link-recuperacao` faz
    for _ in range(2):
        s, _, _b = post("/api/auth/esqueci", {"email": "manual@teste.local"})
        assert s == 200
    assert len(correio.enviados) == 2
    primeiro, segundo = correio.tokens()
    assert tokens.redefinir_com_token(manual, "senha-nova-manual-1") is None
    assert tokens.redefinir_com_token(primeiro, "senha-nova-manual-1") is None
    assert tokens.redefinir_com_token(segundo, "senha-nova-manual-2") == u.id


def test_reenvio_do_admin_continua_matando_os_links_mais_velhos(correio):
    u = criar_usuario(email="reenvio@teste.local")
    assert convites.enviar(u).ok and convites.enviar(u).ok
    velho, novo = correio.tokens()
    assert tokens.redefinir_com_token(velho, "senha-nova-reenvio-1") is None
    assert tokens.redefinir_com_token(novo, "senha-nova-reenvio-1") == u.id


# ── achado 7: convidado que perdeu o convite recebe o convite de novo ──────
def test_esqueci_de_convidado_com_convite_vivo_reenvia_o_convite(correio):
    u = criar_usuario(email="perdeu-convite@teste.local")
    tokens.criar(u.id, "convite")                              # entregue sem e-mail (terminal)
    s, _, b = post("/api/auth/esqueci", {"email": "perdeu-convite@teste.local"})
    assert s == 200
    assert len(correio.enviados) == 1 and "convite=1" in correio.enviados[0]["text"]
    assert convites.estado(u.id)["estado"] == "enviado"
    assert tokens.redefinir_com_token(correio.tokens()[0], "senha-do-convidado-3") == u.id


# ── achado 8: envio incerto do convite não aparece como "falhou" ───────────
def test_convite_incerto_nao_aparece_como_falhou(correio, monkeypatch):
    u = criar_usuario(email="incerto-tela@teste.local")
    _resend_ambiguo(monkeypatch, lambda: (_ for _ in ()).throw(requests.ReadTimeout("de novo")))
    envio = convites.enviar(u)
    assert envio.ok is False
    e = convites.estado(u.id)
    assert e["estado"] == "enviado" and e["ultimo_erro"] is None
    # um erro CERTO continua "falhou"
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(422, {"name": "validation_error"}))
    convites.enviar(u)
    assert convites.estado(u.id)["estado"] == "falhou"


# ── achado 9: chave inválida em 400/403 ganha a frase de chave recusada ────
@pytest.mark.parametrize("status, corpo", [
    (400, {"name": "invalid_api_key", "message": "API key is invalid"}),
    (403, {"name": "invalid_api_key", "message": "API key is invalid"}),
    (400, {"name": "validation_error", "message": "API key is invalid"}),
    (403, {"name": "restricted_api_key", "message": "API key is not active"}),
])
def test_chave_invalida_em_400_ou_403_diz_que_a_chave_foi_recusada(correio, monkeypatch, status, corpo):
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(status, corpo))
    r = email_resend.enviar("x@teste.local", "a", "<p>a</p>", "a")
    assert r.ok is False and r.incerto is False
    assert r.motivo == "O Resend recusou a chave de envio (inválida, sem permissão ou suspensa)."


def test_validation_error_que_nao_fala_da_chave_continua_generico(correio, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(
        400, {"name": "validation_error", "message": "The `to` field is invalid"}))
    r = email_resend.enviar("x@teste.local", "a", "<p>a</p>", "a")
    assert r.motivo == "O Resend recusou o pedido, HTTP 400 (validation_error)."


# ── achado 10 (e rodada 4, achado 8): barra de pastas só com Transcrições ─
# Ela é o filtro de Transcrições: com só a Biblioteca, todo clique levava ao
# toast "Transcrições não está liberada para a sua conta".
@pytest.mark.parametrize("mods, pagina, tem", [
    ([], "/conta", False),
    (["carrosseis"], "/carrosseis", False),
    (["videos-salvos", "download"], "/download", False),
    (["biblioteca"], "/biblioteca", False),
    (["biblioteca", "transcricoes"], "/biblioteca", True),
    (["transcricoes"], "/conta", True),
])
def test_barra_de_pastas_so_aparece_com_transcricoes(mods, pagina, tem):
    s, _, b = get(pagina, cookies=sessao("public", modulos=mods))
    assert s == 200, (mods, pagina, s)
    html = b.decode()
    assert ('id="folder-sidebar"' in html) is tem
    assert ("promptCreateFolder('')" in html) is tem


def test_admin_continua_vendo_a_barra_de_pastas():
    _adm, ck = _admin_pronto()
    s, _, b = get("/conta", cookies=ck)
    assert s == 200 and 'id="folder-sidebar"' in b.decode()


# ── achado 12: "Tentar novamente" da equipe mantém visibilidade e pasta ────
def test_retry_da_equipe_mantem_o_item_publico_e_a_pasta(tmp_path, monkeypatch):
    d = tmp_path / "data"
    up, res = d / "uploads", d / "results"
    up.mkdir(parents=True)
    res.mkdir()
    for k, v in dict(DATA_DIR=d, UPLOAD_DIR=up, RESULTS_DIR=res, HISTORY_FILE=d / "history.json",
                     MEDIA_FILE=d / "media.json", FOLDERS_FILE=d / "folders.json").items():
        monkeypatch.setattr(wa, k, str(v))
    img, soc = "abcd1234_download.jpg", "cccc3333_social.mp4"
    media = [{"file": img, "name": "foto.jpg", "url": "https://example.com/foto.jpg",
              "visibility": "public", "status": "done", "folder": "Equipe"},
             {"file": soc, "name": "Erro no Download", "url": "https://www.instagram.com/p/abc/",
              "visibility": "public", "status": "error", "folder": "Redes"}]
    (d / "history.json").write_text("[]")
    (d / "media.json").write_text(json.dumps(media))
    (up / img).write_bytes(b"\xff\xd8\xffvelha")
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    monkeypatch.setattr(wa, "_is_social_dl_url", lambda u: "instagram.com" in u)
    monkeypatch.setattr(wa, "_pending_vis", {})

    def baixar_imagens(url, destino_sem_ext, on_progress=None):
        p = destino_sem_ext + ".jpg"
        with open(p, "wb") as fh:
            fh.write(b"\xff\xd8\xffnova")
        return [(p, 7)]
    monkeypatch.setattr(wa, "_baixar_imagens", baixar_imagens)

    class _ML:
        @staticmethod
        def download_all(url, dest, **kw):
            p = os.path.join(dest, "x.jpg")
            with open(p, "wb") as fh:
                fh.write(b"\xff\xd8\xff")
            return {"files": [p], "title": "Post"}
    monkeypatch.setattr(wa, "social_medialink", _ML)

    ck = sessao("public")
    for fn in (img, soc):
        s, _, b = post(f"/api/retry/{fn}", cookies=ck)
        assert s == 200, (fn, b)
    fim = time.time() + 10
    while time.time() < fim:
        atual = json.loads((d / "media.json").read_text())
        if atual and all(m.get("status") == "done" for m in atual) and len(atual) == 2:
            break
        time.sleep(0.05)
    atual = {m["file"]: m for m in json.loads((d / "media.json").read_text())}
    assert all(m.get("visibility") == "public" for m in atual.values()), atual
    assert atual[img]["folder"] == "Equipe"
    social = [m for f, m in atual.items() if f.startswith("cccc3333_social")]
    assert social and social[0]["folder"] == "Redes"
    s, _, b = get("/api/media-history", cookies=ck)
    assert s == 200 and {m["file"] for m in json_de(b)} == set(atual)


# ── achado 13: o link com token começando por wt_ não existe mais ──────────
def test_link_de_convite_abre_mesmo_quando_o_sorteio_comecaria_por_wt(correio, monkeypatch):
    sorteios = iter(["wt_" + "A" * 40, "B" * 43])
    real = tokens.secrets.token_urlsafe
    monkeypatch.setattr(tokens.secrets, "token_urlsafe", lambda n: next(sorteios, None) or real(n))
    u = criar_usuario(email="prefixo-http@teste.local")
    assert convites.enviar(u).ok
    (tok,) = correio.tokens()
    assert not tok.startswith("wt_")
    s, h, _b = get(f"/redefinir-senha?token={tok}&convite=1")
    assert s == 303 and h.get("location") == "/redefinir-senha?link=1&convite=1"   # token vai p/ cookie
    s, _, b = get("/redefinir-senha?link=1&convite=1")
    assert s == 200 and b"<html" in b.lower()


# ── achado 14: o admin convidado sem senha não conta como o "outro admin" ──
def test_dois_rebaixamentos_cruzados_nao_deixam_o_app_sem_admin_que_entra():
    a = criar_usuario("admin", email="a-cruz@teste.local", senha=SENHA)
    c = criar_usuario("admin", email="c-cruz@teste.local", senha=SENHA)
    criar_usuario("admin", email="b-cruz@teste.local")                # convidado sem senha
    usuarios.atualizar(c.id, is_admin=False, por=a.id)
    with pytest.raises(contas.ContaErro) as e:
        usuarios.atualizar(a.id, is_admin=False, por=c.id)
    assert e.value.status == 400
    assert usuarios.contar_admins_que_entram() == 1
    with pytest.raises(contas.ContaErro):
        usuarios.remover(a.id)


def test_admin_convidado_sem_senha_sai_quando_ha_outro_admin():
    a = criar_usuario("admin", email="a-fica@teste.local", senha=SENHA)
    b = criar_usuario("admin", email="b-sai@teste.local")
    usuarios.atualizar(b.id, ativo=False)
    usuarios.atualizar(b.id, is_admin=False)        # admin não se remove direto (rodada 5)
    usuarios.remover(b.id)
    assert usuarios.obter(a.id).ativo and usuarios.contar_admins_que_entram() == 1


# ══ rodada 4 ══════════════════════════════════════════════════════════════

# ── achados 1 e 3: o 2º passo reconfere a conta no INSERT da sessão ─────────
def _entre_consumir_e_abrir(monkeypatch, acao):
    """Roda `acao()` logo depois que o desafio é consumido, antes da sessão nascer."""
    orig = rotas.dois_fatores.desafio_resolver_para_sessao

    def resolver(*a, **k):
        r = orig(*a, **k)
        acao()
        return r
    monkeypatch.setattr(rotas.dois_fatores, "desafio_resolver_para_sessao", resolver)


def _segundo_passo(email):
    s, _h, b = _login(email)
    assert s == 200 and json_de(b)["precisa_2fa"] is True, b
    return json_de(b)["desafio"]


def test_2fa_senha_trocada_entre_consumir_o_desafio_e_abrir_a_sessao(monkeypatch):
    u = criar_usuario(email="r4-senha@teste.local", senha=SENHA, totp=True)
    desafio = _segundo_passo("r4-senha@teste.local")
    _entre_consumir_e_abrir(monkeypatch, lambda: (usuarios.definir_senha(u.id, "outra-senha-forte-9"),
                                                   sessoes.girar(u.id, motivo="senha")))
    s, h, b = _bruto("POST", "/api/auth/2fa",
                     {"desafio": desafio, "codigo": codigo_totp(usuario_totp_segredo(u.id))})
    assert s == 401 and json_de(b)["detail"] == sessoes.CONTA_MUDOU, b
    assert "wt_sessao" not in _set_cookies(h) or _apagado(_set_cookies(h)["wt_sessao"][1])
    assert _sessoes_vivas(u.id) == 1                      # só a do girar


def test_2fa_aparelho_trocado_entre_consumir_o_desafio_e_abrir_a_sessao(monkeypatch):
    u = criar_usuario(email="r4-aparelho@teste.local", senha=SENHA, totp=True)
    desafio = _segundo_passo("r4-aparelho@teste.local")
    codigo_antigo = codigo_totp(usuario_totp_segredo(u.id))

    def troca():
        novo = dois_fatores.iniciar(u.id)
        assert dois_fatores.confirmar(u.id, totp.codigo_atual(novo))
        dois_fatores.gerar_codigos(u.id)
        sessoes.girar(u.id, motivo="2fa")
    _entre_consumir_e_abrir(monkeypatch, troca)
    s, _h, b = _bruto("POST", "/api/auth/2fa", {"desafio": desafio, "codigo": codigo_antigo})
    assert s == 401 and json_de(b)["detail"] == sessoes.CONTA_MUDOU, b
    assert _sessoes_vivas(u.id) == 1


def test_2fa_conta_desativada_entre_consumir_e_abrir_nao_ressuscita_ao_reativar(monkeypatch):
    adm = criar_usuario("admin", email="r4-adm@teste.local", senha=SENHA)
    u = criar_usuario(email="r4-desat@teste.local", senha=SENHA, totp=True)
    desafio = _segundo_passo("r4-desat@teste.local")
    _entre_consumir_e_abrir(monkeypatch, lambda: usuarios.atualizar(u.id, ativo=False, por=adm.id))
    s, h, b = _bruto("POST", "/api/auth/2fa",
                     {"desafio": desafio, "codigo": codigo_totp(usuario_totp_segredo(u.id))})
    assert s == 401, b
    assert "wt_sessao" not in _set_cookies(h) or _apagado(_set_cookies(h)["wt_sessao"][1])
    usuarios.atualizar(u.id, ativo=True, por=adm.id)
    assert _sessoes_vivas(u.id) == 0


def test_2fa_sem_mudanca_no_meio_continua_entrando():
    u = criar_usuario(email="r4-normal@teste.local", senha=SENHA, totp=True)
    desafio = _segundo_passo("r4-normal@teste.local")
    s, _h, b = _bruto("POST", "/api/auth/2fa",
                      {"desafio": desafio, "codigo": codigo_totp(usuario_totp_segredo(u.id))})
    assert s == 200 and json_de(b)["ok"] is True, b
    assert _sessoes_vivas(u.id) == 1


def test_sessao_nao_abre_para_conta_desativada():
    u = criar_usuario(email="r4-inativa@teste.local")
    usuarios.atualizar(u.id, ativo=False)
    with pytest.raises(contas.ContaErro) as e:
        sessoes.abrir(u.id)
    assert e.value.status == 401
    with pytest.raises(contas.ContaErro) as e:
        sessoes.abrir(999999)
    assert e.value.status == 404


# ── achado 2: /api/kb/zip também recusa navegação de outro site ─────────────
# (coberto pelo _ZIPS_GET da rodada 3, que passou a incluir o kb/zip)


# ── achado 9: mover de pasta segue a regra do item ──────────────────────────
def test_mover_item_so_da_biblioteca_exige_a_biblioteca_e_vice_versa(acervo2, tmp_path):
    _up, mf, hf, _d = acervo2
    hf.write_text(json.dumps(json.loads(hf.read_text()) + [
        {"file": "so_hist.mp4", "name": "so_hist", "visibility": "public", "status": "done"}]))
    (tmp_path / "uploads" / "so_hist.mp4").write_bytes(b"video")
    so_transc = sessao("public", modulos=["transcricoes"])
    so_bib = sessao("public", modulos=["biblioteca"])
    s, _, b = enviar_form("POST", "/api/move-to-folder", {"filename": "so_biblioteca.mp4", "folder": "Lixo"},
                          cookies=so_transc)
    assert s == 403 and "Repositório de Mídia" in json_de(b)["detail"], b
    s, _, b = enviar_form("POST", "/api/move-to-folder", {"filename": "so_hist.mp4", "folder": "Lixo"},
                          cookies=so_bib)
    assert s == 403 and "Transcrições" in json_de(b)["detail"], b
    assert all(m.get("folder") != "Lixo" for m in json.loads(mf.read_text()))
    assert all(h.get("folder") != "Lixo" for h in json.loads(hf.read_text()))
    # quem tem o módulo do item move; item dos dois lados aceita qualquer um
    assert enviar_form("POST", "/api/move-to-folder", {"filename": "so_biblioteca.mp4", "folder": "Lixo"},
                       cookies=so_bib)[0] == 200
    assert enviar_form("POST", "/api/move-to-folder", {"filename": "so_hist.mp4", "folder": "Lixo"},
                       cookies=so_transc)[0] == 200
    assert enviar_form("POST", "/api/move-to-folder", {"filename": "aula.mp4", "folder": "Lixo"},
                       cookies=so_bib)[0] == 200


# ── achado 11: o nome provisório não lê a transcrição do item privado ───────
def _item_com_provisorio(acervo2, tmp_path, monkeypatch, vis_prov, vis_final):
    up, mf, _hf, _d = acervo2
    monkeypatch.setattr(wa, "DATA_DIR", str(tmp_path))
    (up / "abcd1234_download.webm").write_bytes(b"video")
    (up / "abcd1234_download.mp4").unlink()
    mf.write_text(json.dumps([
        {"file": "abcd1234_download.mp4", "name": "Obtendo vídeo...", "visibility": vis_prov,
         "status": "processing"},
        {"file": "abcd1234_download.webm", "name": "Aula.webm", "visibility": vis_final, "status": "done"},
    ]))
    base = wa._result_base("abcd1234_download.webm")
    d = tmp_path / "results" / base
    d.mkdir(parents=True)
    (d / f"{base}.txt").write_text("TEXTO PRIVADO DO ADMIN")
    return d


def test_provisorio_publico_preso_no_catalogo_nao_abre_o_item_privado(acervo2, tmp_path, monkeypatch):
    d = _item_com_provisorio(acervo2, tmp_path, monkeypatch, "public", "private")
    ck = sessao("public", modulos=["transcricoes", "biblioteca"])
    for rota in ("/api/result/abcd1234_download.mp4", "/api/result/abcd1234_download.webm",
                 "/api/download/abcd1234_download.mp4/txt"):
        s, _, b = get(rota, cookies=ck)
        assert s == 404 and b"PRIVADO" not in b, (rota, s)
    s, _, _b = enviar("DELETE", "/api/delete/abcd1234_download.mp4?scope=transcription", cookies=ck)
    assert s == 404
    assert d.is_dir()


def test_provisorio_so_na_memoria_nao_abre_o_item_privado(acervo2, tmp_path, monkeypatch):
    up, mf, _hf, _d = acervo2
    d = _item_com_provisorio(acervo2, tmp_path, monkeypatch, "public", "private")
    # o caminho do download: marca pendente do provisório e a entrada sai do catálogo
    wa._mark_pending_visibility("abcd1234_download.mp4", wa.VIS_PUBLIC)
    wa._remove_media_entry("abcd1234_download.mp4")
    assert "abcd1234_download.mp4" not in wa._pending_vis          # a marca saiu junto
    ck = sessao("public", modulos=["transcricoes"])
    assert get("/api/result/abcd1234_download.mp4", cookies=ck)[0] == 404
    # mesmo que a marca ficasse (restart não, fila sim): o stem privado decide
    wa._mark_pending_visibility("abcd1234_download.mp4", wa.VIS_PUBLIC)
    assert get("/api/result/abcd1234_download.mp4", cookies=ck)[0] == 404
    assert d.is_dir()


def test_provisorio_privado_preso_sem_arquivo_nao_tranca_o_item_publicado(acervo2, tmp_path, monkeypatch):
    _item_com_provisorio(acervo2, tmp_path, monkeypatch, "private", "public")
    ck = sessao("public", modulos=["transcricoes", "biblioteca"])
    s, _, b = get("/api/result/abcd1234_download.webm", cookies=ck)
    assert s == 200 and b"PRIVADO DO ADMIN" in b, (s, b[:200])


# ── achado 4: o "esqueci" do convidado tem teto próprio ────────────────────
def _convidado_com_link_a_mao(email):
    u = criar_usuario(email=email)
    tokens.criar(u.id, "convite")
    convites.registrar_entrega_manual(u.id)
    return usuarios.obter(u.id)


def test_esqueci_do_convidado_nao_gasta_o_teto_do_reenviar_do_admin(correio):
    adm = criar_usuario("admin", email="adm-esq@teste.local", senha=SENHA)
    u = _convidado_com_link_a_mao("convidado-esq@teste.local")
    for _ in range(convites.LIMITE_ESQUECI_POR_HORA + 2):
        rotas._esqueci_em_segundo_plano(u.email, None, None)
    assert len(correio.enviados) == convites.LIMITE_ESQUECI_POR_HORA     # o teto próprio segurou
    envio = convites.enviar(usuarios.obter(u.id), por=str(adm.id))
    assert envio.ok and not envio.barrado, envio
    # a auditoria não finge que um admin mandou os do "esqueci"
    linhas = [i for i in auditoria.listar() if "Enviou convite" in i["texto"]]
    assert sum(1 for i in linhas if i["tipo"] == "Admin") == 1
    assert sum(1 for i in linhas if i["tipo"] == "Acesso" and "esqueci" in i["texto"]) == \
        convites.LIMITE_ESQUECI_POR_HORA


def test_esqueci_do_convidado_para_quando_ja_ha_convites_demais_valendo(correio, monkeypatch):
    u = _convidado_com_link_a_mao("muitos-links@teste.local")
    for _ in range(convites.LINKS_VIVOS_ESQUECI - 1):
        tokens.criar(u.id, "convite", invalidar_anteriores=False)
    assert tokens.contar_links_vivos(u.id, "convite") == convites.LINKS_VIVOS_ESQUECI
    rotas._esqueci_em_segundo_plano(u.email, None, None)
    assert correio.enviados == []
    assert tokens.contar_links_vivos(u.id, "convite") == convites.LINKS_VIVOS_ESQUECI


def test_esqueci_do_convidado_que_falha_nao_marca_o_convite_como_falhou(correio, monkeypatch):
    u = _convidado_com_link_a_mao("falha-esq@teste.local")
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(500, {"message": "fora"}))
    rotas._esqueci_em_segundo_plano(u.email, None, None)
    assert convites.estado(u.id)["estado"] == "enviado"            # o link entregue continua de pé
    assert tokens.tem_link_vivo(u.id, "convite")


# ── achado 5: envio incerto não aparece como "não saiu" ────────────────────
def test_convite_incerto_volta_incerto_e_nao_diz_que_nao_saiu(correio, monkeypatch):
    _adm, ck = _admin_pronto()
    alvo = criar_usuario(email="incerto@teste.local")
    _resend_ambiguo(monkeypatch, lambda: _Resp(409, {
        "name": "concurrent_idempotent_requests",
        "message": "another request in progress with the same idempotency key"}))
    s, _, b = post(f"/api/contas/admin/usuarios/{alvo.id}/convite", cookies=ck)
    j = json_de(b)
    assert s == 200 and j["ok"] is False and j["incerto"] is True, j
    assert "não saiu" not in j["mensagem"].lower()
    assert convites.estado(alvo.id)["estado"] == "enviado"
    # e o caminho normal diz incerto=False
    alvo2 = criar_usuario(email="certo@teste.local")
    monkeypatch.setattr(requests, "post", correio)
    j = json_de(post(f"/api/contas/admin/usuarios/{alvo2.id}/convite", cookies=ck)[2])
    assert j["ok"] is True and j["incerto"] is False


# ── achado 10: rebaixar um admin sem módulos guardados ─────────────────────
def test_rebaixar_admin_criado_pela_tela_recebe_o_padrao_da_equipe():
    _adm, ck = _admin_pronto()
    s, _, b = post("/api/contas/admin/usuarios", {"email": "vira-equipe@teste.local", "is_admin": True, "senha": SENHA,
                                                  "enviar_convite": False}, cookies=ck)
    assert s == 201, b
    uid = json_de(b)["usuario"]["id"]
    s, _, b = enviar("PATCH", f"/api/contas/admin/usuarios/{uid}", {"is_admin": False, "senha": SENHA}, cookies=ck)
    assert s == 200, b
    assert contas.modulos.do_usuario(uid, False) == frozenset(contas.modulos.PADRAO_NOVO_USUARIO)
    assert any("módulos padrão" in i["texto"] for i in auditoria.listar())


def test_rebaixar_admin_com_modulos_guardados_mantem_os_guardados():
    adm = criar_usuario("admin", email="dono-r4@teste.local", senha=SENHA)
    outro = criar_usuario("admin", email="tinha-mods@teste.local", modulos=["transcricoes"])
    usuarios.atualizar(outro.id, is_admin=False, por=adm.id)
    assert contas.modulos.do_usuario(outro.id, False) == frozenset({"transcricoes"})


# ── achado 17: ações de admin pela tela entram com IP e navegador ──────────
def test_acoes_de_admin_pela_tela_gravam_ip_e_navegador():
    _adm, ck = _admin_pronto()
    ua = {"User-Agent": "NavegadorDoAdmin/1.0"}
    s, _, b = post("/api/contas/admin/usuarios", {"email": "com-ip@teste.local", "enviar_convite": False},
                   cookies=ck, headers=ua)
    uid = json_de(b)["usuario"]["id"]
    assert enviar("PUT", f"/api/contas/admin/usuarios/{uid}/modulos", {"modulos": ["transcricoes"]},
                  cookies=ck, headers=ua)[0] == 200
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{uid}", {"ativo": False, "senha": SENHA}, cookies=ck,
                  headers=ua)[0] == 200
    assert enviar("DELETE", f"/api/contas/admin/usuarios/{uid}", cookies=ck, headers=ua)[0] == 200
    with db.read() as c:
        linhas = c.execute("SELECT texto, ip, user_agent FROM auditoria WHERE texto LIKE ?",
                           ("%com-ip@teste.local%",)).fetchall()
    textos = {l["texto"].split(" ")[0] for l in linhas}
    assert {"Criou", "Alterou", "Desativou", "Removeu"} <= textos, textos
    assert all(l["ip"] == "127.0.0.1" and l["user_agent"] == "NavegadorDoAdmin/1.0" for l in linhas), \
        [dict(l) for l in linhas]
    # fora de requisição (CLI) nada é inventado
    usuarios.criar("cli-r4@teste.local")
    with db.read() as c:
        l = c.execute("SELECT ip, user_agent FROM auditoria WHERE texto LIKE ?",
                      ("%cli-r4@teste.local%",)).fetchone()
    assert l["ip"] is None and l["user_agent"] is None


# ── achado 18: toda rota de escrita por cookie exige o X-WT-CSRF ───────────
def test_toda_rota_de_escrita_exige_o_cabecalho_csrf():
    from fastapi.routing import APIRoute
    _adm, ck = _admin_pronto()
    vistas = 0
    for r in wa.app.routes:
        if not isinstance(r, APIRoute):
            continue
        for metodo in sorted(r.methods & {"POST", "PUT", "PATCH", "DELETE"}):
            if r.path in rotas.CSRF_ISENTOS:
                continue
            path = re.sub(r"\{[^}]+\}", "x", r.path)
            s, _, b = enviar(metodo, path, {}, cookies=ck, csrf=False)
            j = json_de(b)
            if path.startswith("/api/v1/"):
                ok = (j.get("error") or {}).get("message") == wa._V1_COOKIE_ESCRITA
            else:
                ok = j.get("detail") == CSRF_MSG
            assert s == 403 and ok, (metodo, r.path, s, b[:200])
            vistas += 1
    assert vistas > 50
    # e as isentas são só as rotas sem sessão (a 5ª reivindica o link na aba de chegada)
    assert rotas.CSRF_ISENTOS == {"/api/auth/login", "/api/auth/2fa", "/api/auth/esqueci",
                                  "/api/auth/redefinir", "/api/auth/redefinir/abrir"}


# ── achado 20: formulários de senha por POST ────────────────────────────────
@pytest.mark.parametrize("pagina", ["/login", "/recuperar-senha", "/redefinir-senha?link=1"])
def test_formularios_das_telas_de_entrada_sao_post(pagina):
    s, _, b = get(pagina)
    assert s == 200
    forms = re.findall(r"<form\b[^>]*>", b.decode())
    assert forms and all('method="post"' in f for f in forms), forms


def test_formularios_de_minha_conta_e_usuarios_sao_post():
    _adm, ck = _admin_pronto()
    for pagina in ("/conta", "/admin/usuarios"):
        s, _, b = get(pagina, cookies=ck)
        assert s == 200, pagina
        forms = re.findall(r"<form\b[^>]*>", b.decode())
        assert forms and all('method="post"' in f for f in forms), (pagina, forms)


# ── achado 22: desativar um convidado zera o estado do convite ─────────────
def test_desativar_convidado_tira_o_convite_de_enviado():
    u = _convidado_com_link_a_mao("conv-desat@teste.local")
    assert convites.estado(u.id)["estado"] == "enviado"
    usuarios.atualizar(u.id, ativo=False)
    usuarios.atualizar(u.id, ativo=True)
    assert not tokens.tem_link_vivo(u.id, "convite")
    assert convites.estado(u.id)["estado"] == "nenhum"


# ── achado 26: a folga do girar só vale para leitura ───────────────────────
def test_cookie_velho_na_folga_do_girar_nao_escreve():
    adm, velho = _admin_pronto(senha=SENHA)
    s, novos, _b = _post_girando("/api/conta/senha",
                                 {"senha_atual": SENHA, "senha_nova": "nova-senha-forte-9"}, velho)
    assert s == 200 and novos
    assert get("/api/conta", cookies=velho)[0] == 200                  # leitura: folga
    s, _, b = post("/api/contas/admin/usuarios", {"email": "porta@teste.local", "is_admin": True,
                                                  "enviar_convite": False}, cookies=velho)
    assert s == 403 and json_de(b)["detail"] == CSRF_MSG, b
    assert usuarios.por_email("porta@teste.local") is None
    s, _, b = post("/api/conta/sessoes/encerrar", {"todas": True}, cookies=velho)
    assert s == 403, b
    assert sessoes.validar(novos["wt_sessao"]) is not None
    # o cookie novo escreve normalmente
    assert post("/api/conta/nome", {"nome": "Depois"}, cookies=novos)[0] == 200


# ── achado 28: regras do convite e do encerrar sessões de admin ────────────
def test_admin_nao_manda_convite_para_conta_desativada(correio):
    _adm, ck = _admin_pronto()
    alvo = criar_usuario(email="desat-conv@teste.local")
    usuarios.atualizar(alvo.id, ativo=False)
    s, _, b = post(f"/api/contas/admin/usuarios/{alvo.id}/convite", cookies=ck)
    assert s == 400 and "desativada" in json_de(b)["detail"], b
    assert correio.enviados == [] and not tokens.tem_link_vivo(alvo.id, "convite")


def test_admin_encerra_as_proprias_sessoes_e_continua_na_tela():
    adm, ck = _admin_pronto()
    outra = sessao_de(adm)
    s, _, b = post(f"/api/contas/admin/usuarios/{adm.id}/sessoes/encerrar", cookies=ck)
    assert s == 200 and json_de(b)["encerradas"] == 1, b
    assert sessoes.validar(outra["wt_sessao"]) is None
    assert get("/api/contas/admin/usuarios", cookies=ck)[0] == 200


# ── achados 6 e 13: avisos de boot com flush e PUBLIC_URL fora do porteiro ──
def test_avisos_de_boot_saem_com_flush(monkeypatch):
    import builtins
    chamadas = []
    real = builtins.print
    monkeypatch.setattr(builtins, "print", lambda *a, **k: (chamadas.append(k), real(*a, **k)))
    wa._contas_no_boot()
    assert chamadas and all(k.get("flush") is True for k in chamadas), chamadas


@pytest.mark.parametrize("url, avisa", [
    ("https://mac.tailnet.ts.net", False),
    ("http://127.0.0.1:7860", False),
    ("https://transcritor.minhaempresa.com", True),
    ("https://192.168.0.10", True),
])
def test_boot_avisa_quando_o_public_url_vai_ser_recusado_pelo_porteiro(monkeypatch, capsys, url, avisa):
    criar_usuario("admin", email="dono-url@teste.local", senha=SENHA)
    monkeypatch.setenv("PUBLIC_URL", url)
    wa._contas_no_boot()
    out = capsys.readouterr().out
    assert ("WHISPER_ALLOWED_HOSTS" in out) is avisa, out
    host = url.split("://", 1)[1]
    assert wa._host_permitido(host) is (not avisa)
    if avisa:
        monkeypatch.setenv("WHISPER_ALLOWED_HOSTS", host.rsplit(":", 1)[0])
        wa._contas_no_boot()
        assert "WHISPER_ALLOWED_HOSTS" not in capsys.readouterr().out


@pytest.mark.parametrize("url", ["http://192.168.0.10:7860", "http://transcritor.lan",
                                 "https://192.168.0.10:7860"])
def test_public_url_http_ou_direto_na_porta_fora_do_loopback_avisa_sem_mandar_liberar_host(
        monkeypatch, capsys, url):
    # O servidor só escuta em 127.0.0.1 e, fora dele, o cookie sai Secure: com
    # PUBLIC_URL no IP da rede, pôr o host em WHISPER_ALLOWED_HOSTS calava o
    # aviso sem o link abrir. O aviso agora fala de HTTPS/proxy e não some.
    criar_usuario("admin", email="dono-url-http@teste.local", senha=SENHA)
    monkeypatch.setenv("PUBLIC_URL", url)
    for extra in ("", url.split("://", 1)[1].rsplit(":", 1)[0]):
        monkeypatch.setenv("WHISPER_ALLOWED_HOSTS", extra)
        aviso = contas.aviso_public_url()
        assert aviso and "127.0.0.1:7860" in aviso and "HTTPS" in aviso, aviso
        assert "WHISPER_ALLOWED_HOSTS" not in aviso
        wa._contas_no_boot()
        assert "127.0.0.1:7860" in capsys.readouterr().out


def test_cookie_fora_do_loopback_sem_proto_sai_secure():
    # O motivo do aviso acima: em http na rede, o cookie Secure não é gravado.
    from starlette.requests import Request as _Req
    req = _Req({"type": "http", "scheme": "http", "path": "/", "query_string": b"",
                "headers": [(b"host", b"192.168.0.10:7860")]})
    assert rotas.cookie_seguro(req) is True


# ══ rodada 5 ══════════════════════════════════════════════════════════════
def _girar_por_senha():
    """Admin com 2FA troca a senha: devolve (cookies velhos, cookies novos)."""
    _adm, velho = _admin_pronto(senha=SENHA)
    s, novos, b = _post_girando("/api/conta/senha",
                                {"senha_atual": SENHA, "senha_nova": "nova-senha-forte-9"}, velho)
    assert s == 200 and novos, b
    return velho, novos


def test_csrf_pedido_com_o_cookie_velho_na_folga_nao_grava_cookie():
    # Gravava um wt_csrf que não valia para sessão nenhuma; chegando depois dos
    # cookies do girar, apagava o CSRF bom da sessão nova.
    velho, novos = _girar_por_senha()
    s, h, b = _bruto("GET", "/api/auth/csrf", cookies=velho,
                     headers={"Sec-Fetch-Site": "same-origin"})
    assert s == 200 and json_de(b) == {"ok": True, "renovado": False}
    assert "wt_csrf" not in _set_cookies(h)
    # o par novo segue escrevendo, e a sessão nova renova normalmente
    assert post("/api/conta/nome", {"nome": "Depois"}, cookies=novos)[0] == 200
    s, h, b = _bruto("GET", "/api/auth/csrf", cookies=novos)
    assert s == 200 and json_de(b)["renovado"] is True and _set_cookies(h)["wt_csrf"][0]


def test_sair_logo_depois_de_trocar_a_senha_derruba_o_cookie_velho():
    velho, novos = _girar_por_senha()
    assert get("/api/conta", cookies=velho)[0] == 200                  # folga (leitura)
    s, _h, _b = _bruto("POST", "/api/auth/logout", cookies=novos,
                       headers={"x-wt-csrf": novos["wt_csrf"]})
    assert s == 200
    assert get("/api/conta", cookies=velho)[0] == 401
    assert get("/api/conta", cookies=novos)[0] == 401


# A rota por cid tem o mesmo teste em test_carousel_routes.py (aqui o carrossel
# inventado já cai no 404 da dependência do router, antes da rota).
@pytest.mark.parametrize("path", ["/api/carousel-share/tokeninventado/export?fmt=zip"])
def test_exportar_carrossel_recusa_navegacao_de_outro_site(path):
    ck = sessao("admin", totp=True)
    fora = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}
    s, _, b = get(path, cookies=ck, headers=fora)
    assert s == 403 and "própria tela" in json_de(b)["detail"], b
    # da própria tela: chega à rota (404 do token/carrossel que não existe)
    assert get(path, cookies=ck, headers={"Sec-Fetch-Site": "same-origin"})[0] == 404


def test_rota_nao_remove_conta_de_admin():
    adm, ck = _admin_pronto()
    outro = criar_usuario("admin", email="outro-adm@teste.local", senha=SENHA)
    s, _, b = enviar("DELETE", f"/api/contas/admin/usuarios/{outro.id}", cookies=ck)
    assert s == 400 and "administrador" in json_de(b)["detail"], b
    assert usuarios.obter(outro.id) is not None


def test_minha_conta_e_usuarios_saem_com_no_store():
    # no-store: a página com o segredo do 2FA e os códigos não volta pelo
    # cache de voltar/avançar depois do logout.
    _adm, ck = _admin_pronto()
    for path in ("/conta", "/admin/usuarios"):
        s, h, _b = get(path, cookies=ck)
        assert s == 200 and h.get("cache-control") == "no-store", (path, h.get("cache-control"))


@pytest.mark.parametrize("metodo, path", [("POST", "/api/social/collect"),
                                          ("GET", "/api/social/datasets"),
                                          ("GET", "/api/social/status")])
def test_equipe_com_todos_os_modulos_nao_chega_em_redes_sociais(metodo, path):
    ck = sessao("public", modulos=list(contas.modulos.CONCEDIVEIS))
    s, _, b = enviar(metodo, path, {} if metodo == "POST" else None, cookies=ck) \
        if metodo == "POST" else get(path, cookies=ck)
    # A frase é a do porteiro (o prefixo /api/social/ fechado para a equipe);
    # o módulo só-admin no catálogo é a segunda tranca, com outra frase.
    assert s == 403 and json_de(b)["detail"] == NAO_ADMIN, (path, s, b)
    assert get("/api/conta", cookies=ck)[0] == 200                     # a sessão é boa


def test_rotas_de_usuarios_conferem_admin_sozinhas(monkeypatch):
    # A tranca dentro da rota (`_admin`) é a segunda; o porteiro barra antes,
    # pelo prefixo e pelo módulo. Sem os dois, a rota sozinha ainda recusa.
    ck = sessao("public", modulos=list(contas.modulos.CONCEDIVEIS))
    monkeypatch.setattr(wa, "_COOKIE_ADMIN_ONLY_PREFIXES", ("/api/v1/", "/api/integracoes/"))
    monkeypatch.setattr(contas.modulos, "bloqueio", lambda *a, **k: None)
    s, _, b = get("/api/contas/admin/usuarios", cookies=ck)
    assert s == 403 and json_de(b)["detail"] == rotas._MSG_SO_ADMIN, b
    s, _, b = post("/api/contas/admin/usuarios", {"email": "intruso@teste.local", "is_admin": True,
                                                  "enviar_convite": False}, cookies=ck)
    assert s == 403 and usuarios.por_email("intruso@teste.local") is None, b


def test_admin_direto_recusa_quem_nao_e_admin():
    from types import SimpleNamespace
    equipe = criar_usuario("public")
    req = SimpleNamespace(state=SimpleNamespace(usuario=equipe, sessao=object()))
    with pytest.raises(contas.ContaErro) as e:
        rotas._admin(req)
    assert e.value.status == 403


# ── rodada 5: corrida do `girar`, resgate de 2FA pela tela ─────────────────
def _no_meio_da_senha(monkeypatch, acao):
    """A ação concorrente (desativar, "Encerrar todas") cai DEPOIS do porteiro e
    da conferência da senha atual, no meio do pedido — onde rodam os scrypt."""
    orig = acesso.conferir_senha_atual

    def conferir(usuario, *a, **k):
        r = orig(usuario, *a, **k)
        acao(usuario.id)
        return r
    monkeypatch.setattr(acesso, "conferir_senha_atual", conferir)


@pytest.mark.parametrize("acao", [
    lambda uid: usuarios.atualizar(uid, ativo=False),
    lambda uid: sessoes.encerrar_todas(uid, motivo="admin"),
], ids=["desativada", "encerrar-todas"])
def test_troca_de_senha_no_meio_de_desativar_ou_encerrar_nao_abre_sessao(monkeypatch, acao):
    u = criar_usuario(email="corrida-senha@teste.local", senha=SENHA)
    ck = sessao_de(u)
    with db.read() as c:
        antes = c.execute("SELECT senha_trocada_em FROM usuarios WHERE id = ?", (u.id,)).fetchone()[0]
    _no_meio_da_senha(monkeypatch, acao)
    s, novos, b = _post_girando("/api/conta/senha",
                                {"senha_atual": SENHA, "senha_nova": "nova-senha-12345"}, ck)
    assert s == 401 and novos is None, (s, b)
    assert json_de(b)["detail"] == sessoes.SESSAO_CAIU
    # a senha NÃO foi gravada (nem em conta desativada, nem por sessão derrubada)
    with db.read() as c:
        trocada = c.execute("SELECT senha_trocada_em FROM usuarios WHERE id = ?", (u.id,)).fetchone()[0]
    assert trocada == antes
    usuarios.atualizar(u.id, ativo=True)
    with db.read() as c:
        vivas = c.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = ? AND revogado_em IS NULL",
                          (u.id,)).fetchone()[0]
    assert vivas == 0                          # nada ressuscita na reativação


@pytest.mark.parametrize("acao", [
    lambda uid: usuarios.atualizar(uid, ativo=False),
    lambda uid: sessoes.encerrar_todas(uid, motivo="admin"),
], ids=["desativada", "encerrar-todas"])
def test_girar_recusa_conta_inativa_ou_sessao_de_origem_morta(acao):
    u = criar_usuario(email="girar-morta@teste.local")
    token, _csrf = sessoes.abrir(u.id)
    acao(u.id)
    with pytest.raises(contas.ContaErro) as e:
        sessoes.girar(u.id, motivo="senha", token_atual_hash=sessoes.sha(token))
    assert e.value.status == 401
    usuarios.atualizar(u.id, ativo=True)
    with db.read() as c:
        vivas = c.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = ? AND"
                          " (revogado_em IS NULL OR revogado_em > ?)", (u.id, db.agora())).fetchone()[0]
    assert vivas == 0


def test_girar_entre_a_gravacao_e_o_giro_nao_devolve_cookie(monkeypatch):
    # A sessão cai DEPOIS de a senha ser gravada: a troca vale (e fica na
    # auditoria), mas nenhuma sessão nova sai.
    u = criar_usuario(email="girar-depois@teste.local", senha=SENHA)
    ck = sessao_de(u)
    orig = usuarios.definir_senha

    def definir(uid, senha, **k):
        orig(uid, senha, **k)
        sessoes.encerrar_todas(uid, motivo="admin")
    monkeypatch.setattr(usuarios, "definir_senha", definir)
    s, novos, b = _post_girando("/api/conta/senha",
                                {"senha_atual": SENHA, "senha_nova": "nova-senha-12345"}, ck)
    assert s == 401 and novos is None, b
    assert any(i["texto"] == "Trocou a própria senha" for i in auditoria.listar(limite=20))


def test_confirmar_2fa_com_a_sessao_derrubada_no_meio_nao_abre_sessao(monkeypatch):
    u = criar_usuario(email="corrida-2fa@teste.local", senha=SENHA)
    ck = sessao_de(u)
    segredo = dois_fatores.iniciar(u.id)
    orig = dois_fatores.confirmar

    def confirmar(uid, codigo):
        sessoes.encerrar_todas(uid, motivo="admin")
        return orig(uid, codigo)
    monkeypatch.setattr(dois_fatores, "confirmar", confirmar)
    s, novos, b = _post_girando("/api/conta/2fa/confirmar", {"codigo": codigo_totp(segredo)}, ck)
    assert s == 401 and novos is None, b


def _trancar_com_codigos(email):
    for _ in range(contas.config().login_max_tentativas):
        tentativas.registrar_falha(email)
    assert tentativas.travado(email)


def test_admin_desliga_2fa_pela_tela_e_solta_a_trava():
    _adm, ck = _admin_pronto(senha=SENHA)
    alvo = criar_usuario(email="perdeu-tel@teste.local", senha=SENHA, totp=True)
    _trancar_com_codigos(alvo.email)
    assert _login(alvo.email)[0] == 429
    s, _, b = post(f"/api/contas/admin/usuarios/{alvo.id}/2fa/desligar", {"senha": SENHA}, cookies=ck)
    assert s == 200, b
    assert not tentativas.travado(alvo.email)
    assert _login(alvo.email)[0] == 200


def test_admin_nao_desliga_2fa_de_outro_admin_pela_tela():
    _adm, ck = _admin_pronto(senha=SENHA)
    outro = criar_usuario("admin", email="outro-admin-2fa@teste.local", totp=True)
    s, _, b = post(f"/api/contas/admin/usuarios/{outro.id}/2fa/desligar", {"senha": SENHA}, cookies=ck)
    assert s == 400 and "desligar-2fa" in json_de(b)["detail"], b
    assert usuarios.obter(outro.id).totp_ativo is True



def test_comando_de_desligar_2fa_na_mensagem_vem_com_o_email_entre_aspas():
    _adm, ck = _admin_pronto(senha=SENHA)
    outro = criar_usuario("admin", email="x;id@teste.local", totp=True)
    s, _, b = post(f"/api/contas/admin/usuarios/{outro.id}/2fa/desligar", {"senha": SENHA}, cookies=ck)
    assert s == 400 and "desligar-2fa 'x;id@teste.local'" in json_de(b)["detail"], b


def test_biblioteca_esconde_da_equipe_o_excluir_em_lote_que_o_servidor_recusa():
    # /api/media/cleanup é só do admin; o botão "Excluir" do lote e o "Excluir o
    # post inteiro" do menu do grupo apareciam para a equipe e voltavam 403.
    ck = sessao("public", modulos=["biblioteca"])
    s, _, b = get("/biblioteca", cookies=ck)
    assert s == 200
    html = b.decode("utf-8")
    botao = re.search(r'<button[^>]*onclick="deleteSelectedMedia\(\)"[^>]*>', html)
    assert botao and "admin-only" in botao.group(0), botao and botao.group(0)
    assert enviar_form("POST", "/api/media/cleanup", {"files": "nada.mp4"}, cookies=ck)[0] == 403
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static", "js",
                           "pages", "biblioteca.js"), encoding="utf-8") as fh:
        js = fh.read()
    i = js.index("deleteMediaGroup('${jsAttr(g.id)}')")
    bloco_admin = js.rindex("${_me.is_admin ? `", 0, i)
    assert "` : ''}" not in js[bloco_admin:i]          # o item está DENTRO do bloco do admin


# ── rodada 5: retry de item de carrossel não mexe nos irmãos ───────────────
_POST_SOCIAL = "https://www.instagram.com/p/XYZ/"
_BASE_SOCIAL = "abcd1234_social"


@pytest.fixture
def acervo_social(tmp_path, monkeypatch):
    up = tmp_path / "uploads"
    up.mkdir()
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(wa, "RESULTS_DIR", str(tmp_path / "results"))
    mf = tmp_path / "media.json"
    monkeypatch.setattr(wa, "MEDIA_FILE", str(mf))
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    monkeypatch.setattr(wa, "_is_social_dl_url", lambda u: True)
    return up, mf


def _esperar_tarefa(nome, segundos=5.0):
    fim = time.time() + segundos
    time.sleep(0.05)
    while wa._active_task_for(nome) and time.time() < fim:
        time.sleep(0.05)
    time.sleep(0.1)


def test_retry_de_item_publico_nao_reescreve_irmao_privado(acervo_social, monkeypatch):
    up, mf = acervo_social
    (up / f"{_BASE_SOCIAL}_1.jpg").write_bytes(b"FOTO-PUBLICA")
    (up / f"{_BASE_SOCIAL}_2.mp4").write_bytes(b"VIDEO-PRIVADO")
    mf.write_text(json.dumps([
        {"file": f"{_BASE_SOCIAL}_1.jpg", "name": "Post (1/2).jpg", "url": _POST_SOCIAL,
         "status": "error", "visibility": "public", "group": _BASE_SOCIAL, "group_index": 1,
         "folder": "Equipe"},
        {"file": f"{_BASE_SOCIAL}_2.mp4", "name": "Segredo do admin.mp4", "url": _POST_SOCIAL,
         "status": "done", "visibility": "private", "group": _BASE_SOCIAL, "group_index": 2,
         "folder": "Privada/Admin"},
    ]))

    def baixar(url, dest, **kw):
        a = os.path.join(dest, "a.jpg"); open(a, "wb").write(b"NOVA-FOTO")
        b = os.path.join(dest, "b.mp4"); open(b, "wb").write(b"NOVO-VIDEO")
        return {"files": [a, b], "title": "Titulo novo", "extras": {}}
    monkeypatch.setattr(wa.social_medialink, "download_all", baixar)
    equipe = sessao("public", modulos=["biblioteca"])
    s, _, b = post(f"/api/retry/{_BASE_SOCIAL}_1.jpg", None, cookies=equipe)
    assert s == 200, b
    _esperar_tarefa(f"{_BASE_SOCIAL}_1.jpg")
    media = {m["file"]: m for m in json.loads(mf.read_text())}
    priv = media[f"{_BASE_SOCIAL}_2.mp4"]
    assert (up / f"{_BASE_SOCIAL}_2.mp4").read_bytes() == b"VIDEO-PRIVADO"
    assert priv["name"] == "Segredo do admin.mp4" and priv["folder"] == "Privada/Admin"
    assert priv["visibility"] == "private"
    # o item pedido foi refeito, no mesmo grupo e pasta
    pub = media[f"{_BASE_SOCIAL}_1.jpg"]
    assert (up / f"{_BASE_SOCIAL}_1.jpg").read_bytes() == b"NOVA-FOTO"
    assert pub["status"] == "done" and pub["group"] == _BASE_SOCIAL and pub["folder"] == "Equipe"
    assert pub["visibility"] == "public"


def test_retry_que_falha_nao_apaga_irmaos_10_em_diante(acervo_social, monkeypatch):
    up, mf = acervo_social
    itens = []
    for i in range(1, 12):
        (up / f"{_BASE_SOCIAL}_{i}.jpg").write_bytes(b"x")
        itens.append({"file": f"{_BASE_SOCIAL}_{i}.jpg", "name": f"P ({i}).jpg", "url": _POST_SOCIAL,
                      "status": "done", "visibility": "public" if i == 1 else "private",
                      "group": _BASE_SOCIAL, "group_index": i})
    mf.write_text(json.dumps(itens))

    def falha(url, dest, **kw):
        raise RuntimeError("post indisponível")
    monkeypatch.setattr(wa.social_medialink, "download_all", falha)
    equipe = sessao("public", modulos=["biblioteca"])
    s, _, b = post(f"/api/retry/{_BASE_SOCIAL}_1.jpg", None, cookies=equipe)
    assert s == 200, b
    _esperar_tarefa(f"{_BASE_SOCIAL}_1.jpg")
    restantes = set(os.listdir(up))
    assert {f"{_BASE_SOCIAL}_{i}.jpg" for i in range(1, 12)} <= restantes, sorted(restantes)


def test_limpeza_de_parciais_casa_o_stem_exato(tmp_path, monkeypatch):
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(tmp_path))
    nomes = ["R_download_1.jpg", "R_download_1.f137.mp4.part", "R_download_1.temp.mp4",
             "R_download_10.jpg", "R_download_11.jpg.part", "R_download_1_extra.txt"]
    for n in nomes:
        (tmp_path / n).write_bytes(b"x")
    wa._cleanup_task_files("R_download_1")
    assert sorted(os.listdir(tmp_path)) == ["R_download_10.jpg", "R_download_11.jpg.part",
                                            "R_download_1_extra.txt"]


def test_tornar_privado_durante_download_social_vale_para_os_arquivos_finais(acervo_social, monkeypatch):
    from _asgi import multipart
    _up, mf = acervo_social
    admin = sessao("admin", totp=True)
    equipe = sessao("public", modulos=["download", "biblioteca"])
    visto = {}

    def baixar(url, dest, **kw):
        prov = [m["file"] for m in json.loads(mf.read_text())][0]
        corpo, ct = multipart({"files": prov, "visibility": "private"})
        visto["admin"] = chamar(wa.app, "POST", "/api/visibility", headers={"content-type": ct},
                                body=corpo, cookies=admin)[0]
        visto["prov"] = prov
        a = os.path.join(dest, "a.jpg"); open(a, "wb").write(b"1")
        b2 = os.path.join(dest, "b.jpg"); open(b2, "wb").write(b"2")
        return {"files": [a, b2], "title": "Post", "extras": {}}
    monkeypatch.setattr(wa.social_medialink, "download_all", baixar)
    corpo, ct = multipart({"url": _POST_SOCIAL, "media_type": "video"})
    s, _, b = chamar(wa.app, "POST", "/api/download-advanced", headers={"content-type": ct},
                     body=corpo, cookies=equipe)
    assert s == 200, b
    fim = time.time() + 5
    while time.time() < fim:
        media = json.loads(mf.read_text()) if mf.exists() else []
        if media and all(m.get("status") == "done" for m in media) and "admin" in visto:
            break
        time.sleep(0.05)
    assert visto.get("admin") == 200
    media = json.loads(mf.read_text())
    assert len(media) == 2 and all(m["visibility"] == "private" for m in media), media
    s, _, b = get("/api/media-history", cookies=equipe)
    assert s == 200 and json_de(b) == [], b              # a equipe não vê os privados


def test_tornar_privado_durante_download_de_imagem_vale_para_os_arquivos_finais(acervo_social, monkeypatch):
    from _asgi import multipart
    up, mf = acervo_social
    monkeypatch.setattr(wa, "_is_social_dl_url", lambda u: False)
    admin = sessao("admin", totp=True)
    equipe = sessao("public", modulos=["download", "biblioteca"])
    visto = {}

    def baixar(url, base_sem_ext, on_progress=None):
        prov = [m["file"] for m in json.loads(mf.read_text())][0]
        corpo, ct = multipart({"files": prov, "visibility": "private"})
        visto["admin"] = chamar(wa.app, "POST", "/api/visibility", headers={"content-type": ct},
                                body=corpo, cookies=admin)[0]
        saida = []
        for i in (1, 2):
            caminho = f"{base_sem_ext}_{i}.jpg"
            open(caminho, "wb").write(b"img")
            saida.append((caminho, 3))
        return saida
    monkeypatch.setattr(wa, "_baixar_imagens", baixar)
    corpo, ct = multipart({"url": "https://exemplo.com/galeria", "media_type": "image"})
    s, _, b = chamar(wa.app, "POST", "/api/download-advanced", headers={"content-type": ct},
                     body=corpo, cookies=equipe)
    assert s == 200, b
    fim = time.time() + 5
    while time.time() < fim:
        media = json.loads(mf.read_text()) if mf.exists() else []
        if len(media) == 2 and all(m.get("status") == "done" for m in media):
            break
        time.sleep(0.05)
    assert visto.get("admin") == 200
    media = json.loads(mf.read_text())
    assert len(media) == 2 and all(m["visibility"] == "private" for m in media), media


@pytest.mark.parametrize("valor, esperado", [(None, True), ("0", False)])
def test_telas_sabem_se_o_2fa_de_admin_e_exigido(monkeypatch, valor, esperado):
    if valor is not None:
        monkeypatch.setenv("WHISPER_2FA_ADMIN", valor)
    _adm, ck = _admin_pronto()
    s, _, b = get("/api/conta", cookies=ck)
    assert s == 200 and json_de(b)["seguranca"]["admin_exige"] is esperado
    s, _, b = get("/api/contas/admin/usuarios", cookies=ck)
    assert s == 200 and json_de(b)["admin_exige_2fa"] is esperado


# ── D1: chave de API de quem deixa de ser admin é revogada ────────────────
def _admin_com_2fa():
    return criar_usuario("admin", totp=True, senha=SENHA)


def test_rebaixar_admin_revoga_as_chaves_que_ele_criou_e_avisa_antes():
    dono = _admin_com_2fa()
    outro = _admin_com_2fa()
    _r1, ch1 = apikeys.create_key("do dono", created_by=dono.id, created_by_label=dono.email)
    _r2, ch2 = apikeys.create_key("do outro", created_by=outro.id)
    _r3, ch3 = apikeys.create_key("antiga, sem criador")
    ck = sessao_de(outro)
    s, _h, b = get("/api/contas/admin/usuarios", cookies=ck)
    assert s == 200
    por_id = {u["id"]: u for u in json_de(b)["usuarios"]}
    assert por_id[dono.id]["chaves_api_ativas"] == 1 and por_id[outro.id]["chaves_api_ativas"] == 1
    s, _h, _b = enviar("PATCH", f"/api/contas/admin/usuarios/{dono.id}", {"is_admin": False, "senha": SENHA}, cookies=ck)
    assert s == 200
    bear = lambda c: get("/api/me", headers={"Authorization": f"Bearer {c}"})[0]
    assert bear(ch1) == 401                       # a do rebaixado parou
    assert bear(ch2) == 200 and bear(ch3) == 200  # as outras seguem
    textos = [a["texto"] for a in auditoria.listar(50)]
    assert any(t.startswith(f"Revogou 1 chave(s) de API criada(s) por {dono.email}") for t in textos), textos


def test_desativar_admin_tambem_revoga_e_criar_pela_tela_grava_o_criador():
    a = _admin_com_2fa()
    b = _admin_com_2fa()
    ck_a = sessao_de(a)
    s, _h, corpo = chamar(wa.app, "POST", "/api/integracoes/chaves", body=b"name=n8n",
                          headers={"content-type": "application/x-www-form-urlencoded",
                                   "origin": "http://testserver"}, cookies=ck_a)
    assert s == 200, corpo
    rec = json_de(corpo)["record"]
    assert rec["created_by"] == a.id and rec["created_by_label"] == (a.nome or a.email)
    chave = json_de(corpo)["key"]
    s, _h, _b = enviar("PATCH", f"/api/contas/admin/usuarios/{a.id}", {"ativo": False, "senha": SENHA}, cookies=sessao_de(b))
    assert s == 200
    assert get("/api/me", headers={"Authorization": f"Bearer {chave}"})[0] == 401


# ── D2: X-Forwarded-For só com WHISPER_TRUST_PROXY ────────────────────────
def test_ip_do_proxy_so_e_lido_com_a_chave_ligada(monkeypatch):
    monkeypatch.delenv("WHISPER_TRUST_PROXY", raising=False)
    assert wa._uvicorn_proxy_kwargs() == {"proxy_headers": False}
    for v in ("0", "", "nao"):
        monkeypatch.setenv("WHISPER_TRUST_PROXY", v)
        assert wa._uvicorn_proxy_kwargs() == {"proxy_headers": False}
    monkeypatch.setenv("WHISPER_TRUST_PROXY", "1")
    assert wa._uvicorn_proxy_kwargs() == {"proxy_headers": True, "forwarded_allow_ips": "127.0.0.1"}


# ── D5: rotas divididas entre telas — basta ter UM dos módulos ────────────
@pytest.mark.parametrize("metodo, path", [("GET", "/api/download-media/nada.mp4"),
                                          ("GET", "/api/media-extra/nada.mp4/"),
                                          ("POST", "/api/yt-download-only")])
def test_rota_dividida_exige_algum_dos_modulos(metodo, path):
    sem = sessao("public", modulos=["carrosseis"])
    s, _h, b = enviar(metodo, path, {}, cookies=sem) if metodo == "POST" else get(path, cookies=sem)
    assert s == 403 and "módulo" in json_de(b)["detail"], b
    for mods in (["transcricoes"], ["biblioteca"]):
        com = sessao("public", modulos=mods)
        s, _h, _b = enviar(metodo, path, {}, cookies=com) if metodo == "POST" else get(path, cookies=com)
        assert s != 403 or "módulo" not in str(_b), (mods, s, _b)


def test_zip_com_original_e_extras_tambem_exige_algum_dos_modulos():
    sem = sessao("public", modulos=["carrosseis"])
    s, _h, b = get("/api/download-with-original/nada.mp4", cookies=sem)
    assert s == 403 and "módulo" in json_de(b)["detail"]
    com = sessao("public", modulos=["biblioteca"])
    s, _h, b = get("/api/download-with-original/nada.mp4", cookies=com)
    assert not (s == 403 and b"m\xc3\xb3dulo" in b)


def test_csp_global_fecha_default_e_imagens_no_proprio_servidor():
    csp = wa._CSP_GLOBAL
    for d in ("default-src 'self'", "img-src 'self' data: blob:", "media-src 'self' blob:",
              "connect-src 'self'", "object-src 'none'", "base-uri 'none'", "form-action 'self'"):
        assert d in csp, d
    assert "https:" not in csp and "*" not in csp


def test_so_a_sessao_de_origem_derrubada_no_meio_da_troca_de_senha_derruba_as_outras(monkeypatch):
    """Revisão (sessões): o invasor (sessão B) encerra a sessão da dona (A) entre a gravação
    da senha nova e o giro. Antes, o giro recusava e B sobrevivia 30 dias com a senha trocada."""
    u = criar_usuario(email="so-a-origem@teste.local", senha=SENHA)
    ck_a = sessao_de(u)
    ck_b = sessao_de(u)
    hash_a = sessoes.sha(ck_a[contas.COOKIE_SESSAO])
    orig = usuarios.definir_senha

    def definir(uid, senha, **k):
        orig(uid, senha, **k)
        with db.write() as c:      # o "encerrar" de B na sessão A, no meio do pedido
            c.execute("UPDATE sessoes SET revogado_em = ? WHERE token_hash = ?", (db.agora(), hash_a))
    monkeypatch.setattr(usuarios, "definir_senha", definir)
    s, novos, b = _post_girando("/api/conta/senha",
                                {"senha_atual": SENHA, "senha_nova": "nova-senha-12345"}, ck_a)
    assert s == 401 and novos is None, b
    assert get("/api/conta", cookies=ck_b)[0] == 401           # a sessão do invasor caiu junto
    assert sessoes.listar(u.id) == []


def test_chave_criada_por_quem_foi_rebaixado_no_meio_do_pedido_nao_vale(monkeypatch):
    a = _admin_com_2fa()
    b = _admin_com_2fa()
    ck_a = sessao_de(a)
    orig = apikeys.create_key

    def cria_e_rebaixa(*args, **kw):
        out = orig(*args, **kw)
        usuarios.atualizar(a.id, is_admin=False, por=b.id)       # o outro admin, no mesmo instante
        return out
    monkeypatch.setattr(apikeys, "create_key", cria_e_rebaixa)
    s, _h, corpo = chamar(wa.app, "POST", "/api/integracoes/chaves", body=b"name=n8n",
                          headers={"content-type": "application/x-www-form-urlencoded",
                                   "origin": "http://testserver"}, cookies=ck_a)
    assert s == 403, corpo
    assert all(k.get("revoked_at") for k in apikeys.list_keys())


def test_entrega_de_webhook_recusa_nome_que_passa_a_resolver_para_ip_interno(monkeypatch):
    """Revisão (webhooks): DNS rebinding — validado como público, resolve 127.0.0.1 na conexão."""
    import socket as _s
    monkeypatch.delenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", raising=False)
    vistos = []

    def falso(host, *a, **k):
        vistos.append(host)
        return [(_s.AF_INET, _s.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    monkeypatch.setattr(wa, "_orig_getaddrinfo", falso)
    import requests as _rq
    monkeypatch.setattr(_rq, "post", lambda url, **k: (_s.getaddrinfo("rebind.exemplo.com", 443), None)[1])
    with pytest.raises(OSError, match="anti-SSRF"):
        wa._webhook_post_sem_rebinding("https://rebind.exemplo.com/x", b"{}", {}, 5)
    assert vistos == ["rebind.exemplo.com"]
    # o app liga a entrega protegida (cada arquivo de teste carrega o app de novo: compara o nome)
    assert getattr(wa.webhooks.post_fn, "__name__", "") == "_webhook_post_sem_rebinding"


def _form_url(path, campos, cookies):
    from urllib.parse import urlencode
    return chamar(wa.app, "POST", path, body=urlencode(campos).encode(),
                  headers={"content-type": "application/x-www-form-urlencoded",
                           "origin": "http://testserver"}, cookies=cookies)


def test_lote_so_baixar_segue_a_regra_do_download_simples(monkeypatch):
    """Revisão (módulos): transcribe-batch com transcribe=false é o yt-download-only em lote."""
    monkeypatch.setattr(wa, "_kickoff_download_only", lambda *a, **k: {"task_id": "t"})
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    sem = sessao("public", modulos=["carrosseis"])
    s, _h, b = _form_url("/api/transcribe-batch", {"urls": "https://example.com/a", "transcribe": "false"}, sem)
    assert s == 403 and "módulo" in json_de(b)["detail"], b
    com = sessao("public", modulos=["download"])
    s, _h, b = _form_url("/api/transcribe-batch", {"urls": "https://example.com/a", "transcribe": "false"}, com)
    assert s != 403, b


def test_pasta_nova_pelas_rotas_de_transcrever_exige_transcricoes_ou_repositorio(monkeypatch):
    monkeypatch.setattr(wa, "_kickoff_url_transcription", lambda *a, **k: {"task_id": "t"})
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    sem = sessao("public", modulos=["carrosseis"])
    s, _h, b = _form_url("/api/transcribe-url", {"url": "https://example.com/v", "folder": "Nova/Sub"}, sem)
    assert s == 403 and "pasta" in json_de(b)["detail"], b
    assert "Nova" not in wa._load_folders_paths()
    s, _h, b = _form_url("/api/transcribe-url", {"url": "https://example.com/v"}, sem)        # raiz vale
    assert s != 403, b
    com = sessao("public", modulos=["transcricoes"])
    s, _h, b = _form_url("/api/transcribe-url", {"url": "https://example.com/v", "folder": "Nova"}, com)
    assert s != 403, b


def test_rebaixar_desligar_2fa_e_promover_de_novo_nao_passa():
    """Revisão (2FA): o caminho rebaixar → desligar o 2FA pela tela → promover tirava o
    segundo fator de outro admin em três cliques."""
    a = _admin_com_2fa()
    b = _admin_com_2fa()
    ck = sessao_de(a)
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{b.id}", {"is_admin": False, "senha": SENHA}, cookies=ck)[0] == 200
    s, _h, corpo = post(f"/api/contas/admin/usuarios/{b.id}/2fa/desligar", {"senha": SENHA}, cookies=ck)
    assert s == 400 and "30 dias" in json_de(corpo)["detail"], corpo
    assert usuarios.obter(b.id).totp_ativo is True
    _s, _h, lista = get("/api/contas/admin/usuarios", cookies=ck)
    assert {u["id"]: u for u in json_de(lista)["usuarios"]}[b.id]["ex_admin_recente"] is True


def test_csrf_errado_ou_ausente_com_sessao_valida_da_403():
    """Mutação M01: a comparação do token CSRF tem teste direto (não só o de renovação)."""
    ck = sessao("public")
    base = {"Origin": "http://testserver"}
    s, _h, _b = post("/api/conta/nome", {"nome": "x"}, cookies=ck, headers=base, csrf=False)
    assert s == 403
    s, _h, _b = post("/api/conta/nome", {"nome": "x"}, cookies=ck,
                     headers={**base, "X-WT-CSRF": "token-errado-" + "a" * 20}, csrf=False)
    assert s == 403
    assert post("/api/conta/nome", {"nome": "x"}, cookies=ck, headers=base)[0] == 200



def test_trocar_de_aparelho_pede_codigo_do_aparelho_atual():
    """Decisão: com o 2FA ativo, trocar de aparelho (iniciar) pede senha + código."""
    u = criar_usuario(email="troca-aparelho@teste.local", senha=SENHA, totp=True)
    ck = sessao_de(u)
    seg = usuario_totp_segredo(u.id)
    s, _, b = post("/api/conta/2fa/iniciar", {"senha": SENHA}, cookies=ck)
    assert s == 400 and "código" in json_de(b)["detail"]
    assert usuarios.obter(u.id).totp_pendente is False
    s, _, b = post("/api/conta/2fa/iniciar", {"senha": SENHA, "codigo": codigo_totp(seg)}, cookies=ck)
    assert s == 200 and json_de(b)["segredo"]
    # sem 2FA ativo, o primeiro cadastro continua só com a senha
    v = criar_usuario(email="primeiro-cadastro@teste.local", senha=SENHA)
    assert post("/api/conta/2fa/iniciar", {"senha": SENHA}, cookies=sessao_de(v))[0] == 200


def test_mudar_papel_de_admin_ou_desativar_admin_pede_a_senha_de_quem_faz():
    """Decisão: criar admin, tornar/remover admin e desativar admin pedem a senha."""
    a, ck = _admin_pronto()
    b = _admin_com_2fa()
    eq = criar_usuario("public")
    for alvo, corpo in ((b.id, {"is_admin": False}), (b.id, {"ativo": False}), (eq.id, {"is_admin": True})):
        s, _h, r = enviar("PATCH", f"/api/contas/admin/usuarios/{alvo}", corpo, cookies=ck)
        assert s == 400 and "senha" in json_de(r)["detail"].lower(), (corpo, r)
        s, _h, r = enviar("PATCH", f"/api/contas/admin/usuarios/{alvo}", {**corpo, "senha": "errada-123456"}, cookies=ck)
        assert s == 403, (corpo, r)
    assert usuarios.obter(b.id).is_admin and usuarios.obter(b.id).ativo and not usuarios.obter(eq.id).is_admin
    # desativar quem NÃO é admin e renomear seguem sem senha
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{eq.id}", {"ativo": False}, cookies=ck)[0] == 200
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{b.id}", {"nome": "Outro"}, cookies=ck)[0] == 200
    s, _h, r = post("/api/contas/admin/usuarios", {"email": "novo-adm@teste.local", "is_admin": True,
                                                   "enviar_convite": False}, cookies=ck)
    assert s == 400
    s, _h, r = post("/api/contas/admin/usuarios", {"email": "novo-adm@teste.local", "is_admin": True,
                                                   "enviar_convite": False, "senha": SENHA}, cookies=ck)
    assert s == 201, r


def test_codigo_errado_depois_da_senha_certa_avisa_a_dona_uma_vez_por_hora(correio):
    """Decisão: o alerta por e-mail é o sinal de que a senha vazou."""
    u = criar_usuario(email="alerta-2fa@teste.local", nome="Dona", senha=SENHA, totp=True)
    seg = usuario_totp_segredo(u.id)
    errado = "000000" if codigo_totp(seg) != "000000" else "111111"
    for _ in range(2):
        s, _h, b = _login("alerta-2fa@teste.local")
        desafio = json_de(b)["desafio"]
        assert post("/api/auth/2fa", {"desafio": desafio, "codigo": errado})[0] == 401
    alertas = [e for e in correio.enviados if e.get("tags") == [{"name": "tipo", "value": "alerta_2fa"}]]
    assert len(alertas) == 1 and alertas[0]["to"] in (["alerta-2fa@teste.local"], "alerta-2fa@teste.local")
    assert "senha" in alertas[0]["text"].lower() and "http" not in alertas[0]["text"]


def test_teto_global_do_esqueci_conta_contas_diferentes_e_avisa_na_auditoria(correio, monkeypatch):
    """Decisão: 5 e-mails conhecidos não esgotam mais a recuperação de todo mundo."""
    monkeypatch.setattr(rotas, "_ESQUECI_TOTAL", 3)
    contas_ = [criar_usuario(email=f"teto-{i}@teste.local", senha=SENHA) for i in range(4)]
    for u in contas_[:2]:                         # 2 contas, vários pedidos cada: não chega a 3
        for _ in range(3):
            post("/api/auth/esqueci", {"email": u.email})
    post("/api/auth/esqueci", {"email": contas_[2].email})        # 3ª conta: ainda cabe
    antes = len(correio.enviados)
    post("/api/auth/esqueci", {"email": contas_[3].email})        # 4ª conta diferente: barrada
    assert len(correio.enviados) == antes
    textos = [a["texto"] for a in auditoria.listar(50)]
    assert sum("Recuperação de senha suspensa" in t for t in textos) == 1
    post("/api/auth/esqueci", {"email": contas_[3].email})
    assert sum("Recuperação de senha suspensa" in t for t in [a["texto"] for a in auditoria.listar(50)]) == 1
    post("/api/auth/esqueci", {"email": contas_[0].email})        # quem já recebeu ainda recebe
    assert len(correio.enviados) == antes + 1


def test_token_do_link_sai_da_url_e_vai_num_cookie_so_da_aba_que_abriu():
    """Decisão + revisão volta 2: o token sai da URL para um cookie HttpOnly da rota de troca
    de senha, e esse cookie só vale para a ABA que reivindicou o link."""
    u = criar_usuario(email="link-cookie@teste.local")
    tok = tokens.criar(u.id, "convite")
    s, h, _b = _bruto("GET", f"/redefinir-senha?token={tok}&convite=1")
    cab = {}
    for k, v in h:
        cab.setdefault(k.lower(), []).append(v)
    assert s == 303 and cab["location"] == ["/redefinir-senha?link=1&convite=1"]
    ck = next(v for v in cab["set-cookie"] if v.startswith("wt_link="))
    for trecho in ("HttpOnly", "Path=/api/auth/redefinir", "SameSite=strict", "Max-Age=1800"):
        assert trecho.lower() in ck.lower(), (trecho, ck)
    assert get(cab["location"][0])[0] == 200
    org = {"Origin": "http://testserver"}
    cookie = {"wt_link": tok + "|"}
    # sem reivindicar: a troca não aceita o cookie
    s, _h, b = _bruto("POST", "/api/auth/redefinir", {"senha": "senha-nova-do-cookie-1"}, headers=org, cookies=cookie)
    assert s == 400 and json_de(b).get("sem_link") is True
    # a aba reivindica e recebe o segredo dela
    s, h2, b = _bruto("POST", "/api/auth/redefinir/abrir", {}, headers=org, cookies=cookie)
    assert s == 200
    aba = json_de(b)["aba"]
    novo = next(v for k, v in h2 if k.lower() == "set-cookie" and v.startswith("wt_link=")).split(";")[0].split("=", 1)[1]
    novo = novo.strip('"')
    reivindicado = {"wt_link": novo}
    # outra aba (o mesmo endereço pelo histórico) não reivindica de novo nem troca sem o segredo
    s, _h, b = _bruto("POST", "/api/auth/redefinir/abrir", {}, headers=org, cookies=reivindicado)
    assert s == 400 and "outra aba" in json_de(b)["detail"]
    s, _h, b = _bruto("POST", "/api/auth/redefinir", {"senha": "senha-nova-do-cookie-1", "aba": "x" * 24},
                      headers=org, cookies=reivindicado)
    assert s == 400 and json_de(b).get("sem_link") is True and usuarios.obter(u.id).tem_senha is False
    # sem cookie nenhum: "abra o link de novo" (não "peça um novo")
    s, _h, b = _bruto("POST", "/api/auth/redefinir", {"senha": "senha-nova-do-cookie-1"}, headers=org)
    assert s == 400 and json_de(b).get("sem_link") is True and "continua valendo" in json_de(b)["detail"]
    # a aba certa troca, e o cookie sai
    s, h3, b = _bruto("POST", "/api/auth/redefinir", {"senha": "senha-nova-do-cookie-1", "aba": aba},
                      headers=org, cookies=reivindicado)
    assert s == 200, b
    assert any(v.startswith("wt_link=") and ("Max-Age=0" in v or "expires" in v.lower())
               for k, v in h3 if k.lower() == "set-cookie")
    assert usuarios.obter(u.id).tem_senha is True
    # o login e o logout também tiram o cookie do link
    s, h4, _b = _bruto("GET", "/login")
    assert any(v.startswith("wt_link=") for k, v in h4 if k.lower() == "set-cookie")

def test_reativar_admin_desativado_pede_a_senha():
    """Revisão volta 2: reativar devolve o papel de admin — é promover por outro nome."""
    a, ck = _admin_pronto()
    b = _admin_com_2fa()
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{b.id}", {"ativo": False, "senha": SENHA}, cookies=ck)[0] == 200
    s, _h, r = enviar("PATCH", f"/api/contas/admin/usuarios/{b.id}", {"ativo": True}, cookies=ck)
    assert s == 400 and usuarios.obter(b.id).ativo is False
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{b.id}", {"ativo": True, "senha": SENHA}, cookies=ck)[0] == 200


def test_gerar_codigos_novos_nao_aceita_codigo_de_papel():
    """Revisão volta 2: só o código do aplicativo (um código de papel vazado não vira 8 novos,
    nem atalho para trocar o aparelho)."""
    u = criar_usuario(email="papel-novos@teste.local", senha=SENHA, totp=True)
    from contas import dois_fatores
    papel = dois_fatores.gerar_codigos(u.id)
    ck = sessao_de(u)
    s, _h, b = post("/api/conta/2fa/recuperacao", {"senha": SENHA, "codigo": papel[0]}, cookies=ck)
    assert s == 403
    seg = usuario_totp_segredo(u.id)
    s, _h, b = post("/api/conta/2fa/recuperacao", {"senha": SENHA, "codigo": codigo_totp(seg)}, cookies=ck)
    assert s == 200 and len(json_de(b)["codigos_recuperacao"]) == 8


def test_trava_de_pasta_nova_nao_revela_pasta_privada_do_admin(monkeypatch):
    """Revisão volta 2: pasta privada do admin responde igual a pasta que não existe."""
    monkeypatch.setattr(wa, "_kickoff_url_transcription", lambda *a, **k: {"task_id": "t"})
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    wa._ensure_folder_tree("Vendas-Privadas")                     # só o admin conhece
    sem = sessao("public", modulos=["carrosseis"])
    a = _form_url("/api/transcribe-url", {"url": "https://example.com/v", "folder": "Vendas-Privadas"}, sem)
    b = _form_url("/api/transcribe-url", {"url": "https://example.com/v", "folder": "Nao-Existe-Mesmo"}, sem)
    assert a[0] == b[0] == 403 and json_de(a[2])["detail"] == json_de(b[2])["detail"]


def test_modo_dev_do_webhook_libera_so_o_loopback(monkeypatch):
    import socket as _s
    monkeypatch.setenv("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", "1")
    destino = {"ip": "169.254.169.254"}
    monkeypatch.setattr(wa, "_orig_getaddrinfo",
                        lambda host, *a, **k: [(_s.AF_INET, _s.SOCK_STREAM, 6, "", (destino["ip"], 443))])
    import requests as _rq
    monkeypatch.setattr(_rq, "post", lambda url, **k: (_s.getaddrinfo("h.exemplo.com", 443), (200, ""))[1])
    monkeypatch.setattr(wa.webhooks, "_default_post", lambda url, body, h, t: _rq.post(url))
    with pytest.raises(OSError, match="anti-SSRF"):
        wa._webhook_post_sem_rebinding("https://h.exemplo.com/x", b"{}", {}, 5)
    destino["ip"] = "127.0.0.1"
    assert wa._webhook_post_sem_rebinding("http://h.exemplo.com/x", b"{}", {}, 5) == (200, "")


def test_janela_de_ex_admin_vale_30_dias_e_depois_libera():
    """Mutação M02 (volta 2): o tamanho da janela, nos dois lados."""
    a, ck = _admin_pronto()
    b = _admin_com_2fa()
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{b.id}", {"is_admin": False, "senha": SENHA}, cookies=ck)[0] == 200
    with db.write() as c:
        c.execute("UPDATE usuarios SET admin_removido_em = ? WHERE id = ?", (db.agora() - 29 * 86400, b.id))
    assert post(f"/api/contas/admin/usuarios/{b.id}/2fa/desligar", {"senha": SENHA}, cookies=ck)[0] == 400
    assert usuarios.obter(b.id).totp_ativo is True
    with db.write() as c:
        c.execute("UPDATE usuarios SET admin_removido_em = ? WHERE id = ?", (db.agora() - 31 * 86400, b.id))
    assert post(f"/api/contas/admin/usuarios/{b.id}/2fa/desligar", {"senha": SENHA}, cookies=ck)[0] == 200


def test_chave_criada_por_quem_foi_desativado_no_meio_do_pedido_nao_vale(monkeypatch):
    """Mutação M05 (volta 2): desativar mantém is_admin; a rechecagem olha `ativo` também."""
    a = _admin_com_2fa()
    b = _admin_com_2fa()
    ck_a = sessao_de(a)
    orig = apikeys.create_key

    def cria_e_desativa(*args, **kw):
        out = orig(*args, **kw)
        usuarios.atualizar(a.id, ativo=False, por=b.id)
        return out
    monkeypatch.setattr(apikeys, "create_key", cria_e_desativa)
    s, _h, corpo = chamar(wa.app, "POST", "/api/integracoes/chaves", body=b"name=n8n",
                          headers={"content-type": "application/x-www-form-urlencoded",
                                   "origin": "http://testserver"}, cookies=ck_a)
    assert s in (401, 403), corpo
    assert all(k.get("revoked_at") for k in apikeys.list_keys())


def test_codigo_errado_ao_desligar_ou_trocar_conta_na_trava():
    """Mutação M10 (volta 2): sem isto, quem tem sessão + senha chutava o TOTP à vontade."""
    u = criar_usuario(email="chute-totp@teste.local", senha=SENHA, totp=True)
    ck = sessao_de(u)
    seg = usuario_totp_segredo(u.id)
    errado = "000000" if codigo_totp(seg) != "000000" else "111111"
    vistos = []
    for _ in range(12):
        s = post("/api/conta/2fa/desligar", {"senha": SENHA, "codigo": errado}, cookies=ck)[0]
        vistos.append(s)
        if s == 429:
            break
    assert 429 in vistos and vistos[0] == 403, vistos
    from contas import tentativas
    assert tentativas.travado(u.email)
    assert post("/api/conta/2fa/desligar", {"senha": SENHA, "codigo": codigo_totp(seg)}, cookies=ck)[0] == 429
    assert usuarios.obter(u.id).totp_ativo is True
    assert any(i["texto"].startswith("Código incorreto ao confirmar") for i in auditoria.listar(50))
    # e o "trocar de aparelho" também recusa código errado
    v = criar_usuario(email="chute-iniciar@teste.local", senha=SENHA, totp=True)
    assert post("/api/conta/2fa/iniciar", {"senha": SENHA, "codigo": errado}, cookies=sessao_de(v))[0] == 403


def _apaga_wt_link(cabecalhos) -> bool:
    for k, v in cabecalhos:
        if k.lower() == "set-cookie" and v.startswith("wt_link="):
            baixo = v.lower()
            if "path=/api/auth/redefinir" in baixo and ("max-age=0" in baixo or "expires" in baixo):
                return True
    return False


def test_login_logout_e_link_invalido_apagam_o_cookie_do_link_no_path_certo():
    """Mutações M07/M07b/M14 (volta 3)."""
    s, h, _b = _bruto("GET", "/login")
    assert _apaga_wt_link(h)
    ck = sessao("public")
    s, h, _b = _bruto("POST", "/api/auth/logout", None,
                      headers={"Origin": "http://testserver", "X-WT-CSRF": ck["wt_csrf"]}, cookies=ck)
    assert s == 200 and _apaga_wt_link(h)
    org = {"Origin": "http://testserver"}
    s, h, b = _bruto("POST", "/api/auth/redefinir/abrir", {}, headers=org, cookies={"wt_link": "nao-existe|"})
    aba = json_de(b)["aba"]
    novo = next(v for k, v in h if k.lower() == "set-cookie" and v.startswith("wt_link=")).split(";")[0].split("=", 1)[1].strip('"')
    s, h, b = _bruto("POST", "/api/auth/redefinir", {"senha": "senha-nova-qualquer-1", "aba": aba},
                     headers=org, cookies={"wt_link": novo})
    assert s == 400 and "Peça um novo" in json_de(b)["detail"] and _apaga_wt_link(h)


def test_token_com_barra_vertical_na_url_nao_grava_cookie_ja_reivindicado():
    """Mutação M08 (volta 3): `?token=X|<hash>` pularia o /abrir."""
    s, h, _b = _bruto("GET", "/redefinir-senha?token=abc|" + "f" * 32)
    assert s == 200 and not any(k.lower() == "set-cookie" and v.startswith("wt_link=") for k, v in h)


def test_pasta_que_a_equipe_enxerga_continua_valendo_sem_modulo(monkeypatch):
    """Mutação M09b (volta 3): o caso positivo da trava de pasta nova."""
    monkeypatch.setattr(wa, "_kickoff_url_transcription", lambda *a, **k: {"task_id": "t"})
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    wa._ensure_folder_tree("Equipe-Publica")
    monkeypatch.setattr(wa, "_load_public_folders", lambda: ["Equipe-Publica"])
    sem = sessao("public", modulos=["carrosseis"])
    s, _h, b = _form_url("/api/transcribe-url", {"url": "https://example.com/v", "folder": "Equipe-Publica"}, sem)
    assert s == 200, b


def test_revogacao_gravada_entre_a_leitura_e_o_stat_nao_fica_invisivel(monkeypatch):
    """Mutação M10 (volta 3): o mtime guardado é o de ANTES de ler."""
    import json as _j
    _r, chave = apikeys.create_key("corrida")
    assert apikeys.verify(chave) is not None
    st = os.stat(apikeys.KEYS_FILE)
    os.utime(apikeys.KEYS_FILE, (st.st_atime, st.st_mtime + 10))
    real = apikeys.auth._read_json

    def le_velho_e_revoga(path, padrao):
        velho = real(path, padrao)
        d = real(path, padrao)
        for rec in d.values():
            rec["revoked_at"] = 123.0
        with open(path, "w") as f:
            _j.dump(d, f)
        s2 = os.stat(path)
        os.utime(path, (s2.st_atime, s2.st_mtime + 20))
        monkeypatch.setattr(apikeys.auth, "_read_json", real)
        return velho
    monkeypatch.setattr(apikeys.auth, "_read_json", le_velho_e_revoga)
    apikeys.list_keys()
    assert apikeys.verify(chave) is None


@pytest.mark.parametrize("pagina", ["/login", "/recuperar-senha", "/redefinir-senha"])
def test_telas_de_entrada_carregam_js_e_css_com_versao(pagina):
    """Navegador real (volta 4): sem ?v= o auth.js velho do cache quebrava o link de senha."""
    s, _h, b = get(pagina)
    html = b.decode()
    assert s == 200
    refs = re.findall(r'(?:src|href)="(/static/[^"]+)"', html)
    assert refs and all("?v=" in r for r in refs), refs


def test_reivindicar_de_novo_com_o_mesmo_segredo_e_aceito():
    """Revisão volta 4: a 1ª resposta do /abrir pode se perder; o "Tentar de novo" manda o
    mesmo segredo e não vira "aberto em outra aba". Outro segredo continua recusado."""
    org = {"Origin": "http://testserver"}
    meu = "a" * 36
    s, h, b = _bruto("POST", "/api/auth/redefinir/abrir", {"aba": meu}, headers=org, cookies={"wt_link": "tok|"})
    assert s == 200 and json_de(b)["aba"] == meu
    reiv = next(v for k, v in h if k.lower() == "set-cookie" and v.startswith("wt_link=")).split(";")[0].split("=", 1)[1].strip('"')
    assert _bruto("POST", "/api/auth/redefinir/abrir", {"aba": meu}, headers=org, cookies={"wt_link": reiv})[0] == 200
    s, _h, b = _bruto("POST", "/api/auth/redefinir/abrir", {"aba": "b" * 36}, headers=org, cookies={"wt_link": reiv})
    assert s == 400 and "outra aba" in json_de(b)["detail"]


def test_visibilidade_em_lista_le_os_catalogos_uma_vez(monkeypatch):
    """Revisão volta 5: a regra por item relia os JSON a cada nome (O(N²) no laço de eventos)."""
    hist = [{"file": f"a{i}.mp4", "status": "done", "visibility": "public"} for i in range(300)]
    hist.append({"file": "priv.webm", "status": "done", "visibility": "private"})
    leituras = {"n": 0}

    def le():
        leituras["n"] += 1
        return [dict(h) for h in hist]
    monkeypatch.setattr(wa, "_load_history", le)
    monkeypatch.setattr(wa, "_load_media", lambda: [{"file": "priv.mp4", "status": "done", "visibility": "public"}])
    visivel = wa._visibilidade_da_equipe()
    assert all(visivel(f"a{i}.mp4") for i in range(300)) and leituras["n"] == 1
    assert not visivel("priv.webm") and not visivel("priv.mp4")      # stem com entrada privada
    assert visivel("a1.mp4") == wa._arquivo_visivel_para_equipe("a1.mp4")


def test_zip_da_biblioteca_sem_repetidos_com_teto_e_catalogo_lido_uma_vez(monkeypatch, tmp_path):
    """Revisão volta 6: o mesmo arquivo repetido virava um ZIP gigante no disco, e a regra de
    visibilidade relia os catálogos a cada nome."""
    up = tmp_path / "up"
    up.mkdir()
    (up / "pub.mp4").write_bytes(b"x" * 1000)
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    leituras = {"n": 0}

    def hist():
        leituras["n"] += 1
        return []
    monkeypatch.setattr(wa, "_load_history", hist)
    monkeypatch.setattr(wa, "_load_media", lambda: [{"file": "pub.mp4", "status": "done", "visibility": "public"}])
    vistos = {"n": 0}
    orig_nome = wa._original_media_name_for

    def conta_nome(fn):
        vistos["n"] += 1                                     # uma vez por item que entra no ZIP
        return orig_nome(fn)
    monkeypatch.setattr(wa, "_original_media_name_for", conta_nome)

    async def zip_falso(montar, zip_path):
        raise wa.HTTPException(418, "parou aqui")
    monkeypatch.setattr(wa, "_zip_em_thread", zip_falso)
    ck = sessao("public", modulos=["biblioteca"])
    corpo = {"files": json.dumps(["pub.mp4"] * 500)}
    from urllib.parse import urlencode
    s, _h, b = chamar(wa.app, "POST", "/api/download-media-zip", body=urlencode(corpo).encode(),
                      headers={"content-type": "application/x-www-form-urlencoded", "origin": "http://testserver"},
                      cookies=ck)
    assert leituras["n"] <= 2, leituras                      # não item a item
    assert s == 418 and vistos["n"] == 1, (s, b, vistos)      # 500 repetições viram 1 item
    corpo = {"files": json.dumps([f"f{i}.mp4" for i in range(wa._ZIP_MAX_ITENS + 1)])}
    s, _h, b = chamar(wa.app, "POST", "/api/download-media-zip", body=urlencode(corpo).encode(),
                      headers={"content-type": "application/x-www-form-urlencoded", "origin": "http://testserver"},
                      cookies=ck)
    assert s == 400 and "grande demais" in json_de(b)["detail"]


# ── revisão volta 7: a regra de visibilidade das rotas em lote roda de verdade ──
@pytest.fixture
def acervo_com_privado(monkeypatch, tmp_path):
    """Um item público e um privado (do admin) no Repositório de Mídia."""
    up = tmp_path / "up"
    up.mkdir()
    for nome in ("pub.mp4", "priv.mp4"):
        (up / nome).write_bytes(b"x" * 100)
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(wa, "_load_history", lambda: [])
    monkeypatch.setattr(wa, "_load_media", lambda: [
        {"file": "pub.mp4", "status": "done", "visibility": "public"},
        {"file": "priv.mp4", "status": "done", "visibility": "private"}])
    return up


def _form_lote(path, campos, ck):
    from urllib.parse import urlencode
    return chamar(wa.app, "POST", path, body=urlencode(campos).encode(), cookies=ck,
                  headers={"content-type": "application/x-www-form-urlencoded", "origin": "http://testserver"})


def test_acesso_em_lote_barra_privado_e_deixa_o_admin(acervo_com_privado, monkeypatch):
    monkeypatch.setattr(wa, "_is_admin", lambda r: False)
    conferir = wa._acesso_em_lote(None)
    conferir("pub.mp4")
    with pytest.raises(wa.HTTPException) as e:
        conferir("priv.mp4")
    assert e.value.status_code == 404
    with pytest.raises(wa.HTTPException):
        conferir("pub.mp3")                      # mesmo stem? não: outro nome, sem catálogo
    monkeypatch.setattr(wa, "_is_admin", lambda r: True)
    wa._acesso_em_lote(None)("priv.mp4")


def test_zip_da_biblioteca_nao_entrega_original_privado(acervo_com_privado, monkeypatch):
    montados = []

    async def zip_falso(montar, zip_path):
        montados.append(zip_path)
        raise wa.HTTPException(418, "não devia montar")
    monkeypatch.setattr(wa, "_zip_em_thread", zip_falso)
    ck = sessao("public", modulos=["biblioteca"])
    s, _h, b = _form_lote("/api/download-media-zip", {"files": json.dumps(["pub.mp4", "priv.mp4"])}, ck)
    assert s == 404 and montados == [], (s, b)


def test_retry_batch_nao_reprocessa_item_privado(acervo_com_privado, monkeypatch):
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    feitos = []
    monkeypatch.setattr(wa, "_retry_item", lambda fn: feitos.append(fn) or {"task_id": "t"})
    ck = sessao("public", modulos=["biblioteca"])
    s, _h, b = _form_lote("/api/retry-batch", {"files": json.dumps(["pub.mp4", "priv.mp4"])}, ck)
    corpo = json_de(b)
    assert s == 200 and feitos == ["pub.mp4"], (s, corpo)
    ruim = [r for r in corpo["results"] if r["file"] == "priv.mp4"][0]
    assert ruim["ok"] is False and "não encontrado" in ruim["error"]


def test_transcrever_de_novo_nao_aceita_item_privado(acervo_com_privado, monkeypatch):
    disparados = []

    class ThreadFalsa:
        def __init__(self, target=None, args=(), daemon=None, **_k):
            self.args = args

        def start(self):
            disparados.append(self.args)
    monkeypatch.setattr(wa.threading, "Thread", ThreadFalsa)
    ck = sessao("public", modulos=["biblioteca"])
    s, _h, b = _form_lote("/api/transcribe-existing", {"files": "priv.mp4"}, ck)
    assert s == 404 and disparados == [], (s, b)


# ── revisão volta 8: tarefas registradas na hora e rede fora do laço de eventos ──
def _fora_do_laco() -> bool:
    import asyncio
    try:
        asyncio.get_running_loop()
        return False
    except RuntimeError:
        return True


def test_download_em_modo_auto_conta_no_teto_antes_da_thread(monkeypatch):
    class ThreadParada:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass
    monkeypatch.setattr(wa.threading, "Thread", ThreadParada)
    res = wa._kickoff_download_only("https://exemplo.com/x", "auto", "best", existing_filename="a.mp4")
    assert wa._tasks[res["task_id"]]["status"] == "queued"
    assert wa._open_task_count() == 1 and wa._active_task_for("a.mp4") == res["task_id"]


def test_download_avancado_e_retry_batch_validam_e_disparam_fora_do_laco(monkeypatch):
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    onde = []
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: onde.append(_fora_do_laco()) or u)
    monkeypatch.setattr(wa, "_kickoff_download_only",
                        lambda *a, **k: onde.append(_fora_do_laco()) or {"task_id": "t"})
    ck = sessao("admin")
    s, _h, b = _form_lote("/api/download-advanced", {"urls": "https://a.exemplo/1\nhttps://b.exemplo/2"}, ck)
    assert s == 200 and json_de(b)["submitted"] == 2, (s, b)
    assert onde and all(onde), onde
    onde.clear()
    monkeypatch.setattr(wa, "_retry_item", lambda fn: onde.append(_fora_do_laco()) or {"task_id": "t"})
    s, _h, b = _form_lote("/api/retry-batch", {"files": json.dumps(["x.mp4", "y.mp4"])}, ck)
    assert s == 200 and onde == [True, True], (s, b, onde)


def test_rede_tem_teto_por_pessoa_e_global(monkeypatch):
    import asyncio
    import types as _t
    pedido = _t.SimpleNamespace(state=_t.SimpleNamespace(usuario=_t.SimpleNamespace(id=5), api_key_id=None,
                                                         role="public"))
    monkeypatch.setattr(wa, "_rede_em_uso", {"u:5": wa._REDE_POR_PESSOA})
    with pytest.raises(wa.HTTPException) as e:
        asyncio.run(wa._em_thread_de_rede(pedido, lambda: 1))
    assert e.value.status_code == 429
    monkeypatch.setattr(wa, "_rede_em_uso", {})
    assert asyncio.run(wa._em_thread_de_rede(pedido, lambda x: x + 1, 1)) == 2
    assert wa._rede_em_uso == {}                                # devolve a vaga
    # a equipe enche só até deixar as vagas do admin livres
    equipe_cheia = {f"u:{10 + i}": wa._REDE_POR_PESSOA
                    for i in range((wa._REDE_THREADS - wa._REDE_SO_ADMIN) // wa._REDE_POR_PESSOA)}
    monkeypatch.setattr(wa, "_rede_em_uso", dict(equipe_cheia))
    with pytest.raises(wa.HTTPException) as e:
        asyncio.run(wa._em_thread_de_rede(pedido, lambda: 1))
    assert e.value.status_code == 429
    admin = _t.SimpleNamespace(state=_t.SimpleNamespace(usuario=_t.SimpleNamespace(id=1), api_key_id=None,
                                                        role=wa.auth.ROLE_ADMIN))
    assert asyncio.run(wa._em_thread_de_rede(admin, lambda: 3)) == 3
    monkeypatch.setattr(wa, "_rede_em_uso", {**equipe_cheia, "u:1": wa._REDE_SO_ADMIN})   # as 8 ocupadas
    with pytest.raises(wa.HTTPException) as e:
        asyncio.run(wa._em_thread_de_rede(admin, lambda: 1))
    assert e.value.status_code == 429


def test_rajada_da_equipe_nao_toma_as_vagas_do_admin(monkeypatch):
    """Revisão volta 10: a conferência olhava `borrowed_tokens`, que só sobe depois de um
    checkpoint; numa rajada todos passavam e o admin levava 429."""
    import asyncio
    import time as _time
    import types as _t

    def pessoa(uid, papel="public"):
        return _t.SimpleNamespace(state=_t.SimpleNamespace(usuario=_t.SimpleNamespace(id=uid),
                                                           api_key_id=None, role=papel))

    async def cenario():
        equipe = [wa._em_thread_de_rede(pessoa(uid), _time.sleep, 0.3)
                  for uid in range(10, 15) for _ in range(2)]
        tarefas = [asyncio.ensure_future(c) for c in equipe]
        await asyncio.sleep(0.05)
        admin = await wa._em_thread_de_rede(pessoa(1, wa.auth.ROLE_ADMIN), lambda: "ok")
        res = await asyncio.gather(*tarefas, return_exceptions=True)
        return admin, res
    admin, res = asyncio.run(cenario())
    recusados = [r for r in res if getattr(r, "status_code", None) == 429]
    assert admin == "ok"
    assert len(res) - len(recusados) == wa._REDE_THREADS - wa._REDE_SO_ADMIN, res


def _lotar_tarefas(monkeypatch):
    monkeypatch.setattr(wa, "_tasks", {f"t{i}": {"status": "queued"} for i in range(wa._MAX_OPEN_TASKS)})


def test_teto_de_tarefas_no_upload_no_download_only_e_no_avancado(monkeypatch):
    """Revisão volta 8: os tetos da volta 7 não tinham teste."""
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    disparos = []
    monkeypatch.setattr(wa, "_kickoff_download_only", lambda *a, **k: disparos.append(a) or {"task_id": "t"})
    _lotar_tarefas(monkeypatch)
    ck = sessao("admin")
    s, _h, b = _form_lote("/api/yt-download-only", {"url": "https://a.exemplo/1"}, ck)
    assert s == 429, (s, b)
    s, _h, b = _form_lote("/api/download-advanced", {"url": "https://a.exemplo/1"}, ck)
    assert s == 429, (s, b)
    fronteira = "----wtteste"
    corpo = (f"--{fronteira}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.mp3\"\r\n"
             f"Content-Type: audio/mpeg\r\n\r\nxx\r\n--{fronteira}--\r\n").encode()
    s, _h, b = chamar(wa.app, "POST", "/api/transcribe", body=corpo, cookies=ck,
                      headers={"content-type": f"multipart/form-data; boundary={fronteira}",
                               "origin": "http://testserver"})
    assert s == 429, (s, b)
    assert disparos == []


def test_download_avancado_limita_links_e_avisa_quando_o_teto_corta_um_link(monkeypatch):
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    monkeypatch.setattr(wa, "_kickoff_download_only", lambda *a, **k: {"task_id": "t"})
    ck = sessao("admin")
    muitos = "\n".join(f"https://a.exemplo/{i}" for i in range(wa._BATCH_MAX_ITEMS + 1))
    s, _h, b = _form_lote("/api/download-advanced", {"urls": muitos}, ck)
    assert s == 400 and "links por vez" in json_de(b)["detail"], (s, b)
    tamanhos = {"https://p.exemplo/1": 100, "https://p.exemplo/2": 50, "https://p.exemplo/3": 5}
    monkeypatch.setattr(wa, "_resolve_playlist_urls",
                        lambda u: ([f"{u}/v{i}" for i in range(tamanhos[u])], "Lista"))
    s, _h, b = _form_lote("/api/download-advanced",
                          {"urls": "\n".join(tamanhos), "playlist": "true"}, ck)
    corpo = json_de(b)
    assert s == 200 and corpo["total"] == wa._ADVANCED_MAX_TOTAL_ITEMS and corpo["truncated"] is True, corpo


def test_zip_de_transcricoes_aceita_5000_e_le_os_catalogos_uma_vez(monkeypatch, tmp_path):
    res = tmp_path / "results"
    res.mkdir()
    monkeypatch.setattr(wa, "RESULTS_DIR", str(res))
    nomes = [f"f{i}.mp4" for i in range(5)]
    for n in nomes:
        (res / wa._result_base(n)).mkdir()
        (res / wa._result_base(n) / (wa._result_base(n) + ".txt")).write_text("oi")
    leituras = {"h": 0, "m": 0}
    monkeypatch.setattr(wa, "_ler_history", lambda: leituras.__setitem__("h", leituras["h"] + 1) or [])
    monkeypatch.setattr(wa, "_ler_media", lambda: leituras.__setitem__("m", leituras["m"] + 1) or [])

    async def zip_falso(montar, zip_path):
        raise wa.HTTPException(418, "parou aqui")
    monkeypatch.setattr(wa, "_zip_em_thread", zip_falso)
    ck = sessao("admin")
    s, _h, b = _form_lote("/api/download-selected-zip", {"files": json.dumps(nomes), "formats": "txt"}, ck)
    assert s == 418, (s, b)
    assert leituras["h"] <= 1 and leituras["m"] <= 1, leituras          # não item a item
    grande = json.dumps([f"g{i}.mp4" for i in range(2001)])
    s, _h, b = _form_lote("/api/download-selected-zip", {"files": grande, "formats": "txt"}, ck)
    assert s != 400, (s, b)                                             # passou do teto de mídia
    grande = json.dumps([f"g{i}.mp4" for i in range(wa._ZIP_MAX_TRANSCRICOES + 1)])
    s, _h, b = _form_lote("/api/download-selected-zip", {"files": grande, "formats": "txt"}, ck)
    assert s == 400 and "grande demais" in json_de(b)["detail"]


def test_rotas_de_link_respondem_429_com_a_rede_cheia(monkeypatch):
    """Revisão volta 9: o teto de rede só era testado na função; voltar uma rota para o
    pool padrão passava calado."""
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_quem_chama", lambda r: "eu")
    monkeypatch.setattr(wa, "_rede_em_uso", {"eu": wa._REDE_POR_PESSOA})
    disparos = []
    monkeypatch.setattr(wa, "_kickoff_download_only", lambda *a, **k: disparos.append(a) or {"task_id": "t"})
    monkeypatch.setattr(wa, "_kickoff_url_transcription", lambda *a, **k: disparos.append(a) or {"task_id": "t"})
    ck = sessao("public", modulos=["download", "transcricoes", "biblioteca"])
    s, _h, b = post("/api/resolve-playlist", {"url": "https://a.exemplo/lista"}, cookies=ck)
    assert s == 429, (s, b)
    s, _h, b = _form_lote("/api/transcribe-batch", {"urls": "https://a.exemplo/1"}, ck)
    assert s == 429, (s, b)
    s, _h, b = _form_lote("/api/download-advanced", {"url": "https://a.exemplo/1"}, ck)
    assert s == 429, (s, b)
    assert disparos == []


def test_download_avancado_nao_engole_o_429_da_expansao(monkeypatch):
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    disparos = []
    monkeypatch.setattr(wa, "_kickoff_download_only", lambda *a, **k: disparos.append(a) or {"task_id": "t"})

    def cheia(_u):
        raise wa.HTTPException(429, "Muitos pedidos ao mesmo tempo.")
    monkeypatch.setattr(wa, "_resolve_playlist_urls", cheia)
    s, _h, b = _form_lote("/api/download-advanced", {"url": "https://a.exemplo/lista", "playlist": "true"},
                          sessao("admin"))
    assert s == 429 and disparos == [], (s, b, disparos)


def test_busca_de_playlist_passa_pelo_pool_de_rede(monkeypatch):
    # a parte lenta (yt-dlp) é a que esgotava o pool padrão; a validação só vem antes
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    monkeypatch.setattr(wa, "_resolve_playlist_urls", lambda u: ([u], None))
    pelo_pool = []
    original = wa._em_thread_de_rede

    async def espia(request, fn, *args):
        pelo_pool.append(getattr(fn, "__name__", ""))
        return await original(request, fn, *args)
    monkeypatch.setattr(wa, "_em_thread_de_rede", espia)
    s, _h, b = post("/api/resolve-playlist", {"url": "https://a.exemplo/lista"}, cookies=sessao("admin"))
    assert s == 200 and "<lambda>" in pelo_pool and len(pelo_pool) == 2, (s, b, pelo_pool)


# ── revisão volta 12: nada de thread do pool padrão esperando trava ───────────
def test_compressao_e_so_do_admin_e_a_previa_nao_espera_a_fila(monkeypatch, tmp_path):
    equipe = sessao("public", modulos=["biblioteca"])
    for path in ("/api/compress/capabilities", "/api/compress/plan/x.mp4"):
        s, _h, _b = chamar(wa.app, "GET", path, cookies=equipe)
        assert s == 403, (path, s)
    up = tmp_path / "up_c"
    up.mkdir()
    (up / "x.mp4").write_bytes(b"x")
    monkeypatch.setattr(wa, "UPLOAD_DIR", str(up))
    monkeypatch.setattr(wa.compressor, "plan", lambda p, preset: {"ok": True})
    monkeypatch.setattr(wa._compress_sem, "_max", lambda: 1)
    admin = sessao("admin")
    with wa._compress_sem:                                   # compressão em andamento
        s, _h, b = chamar(wa.app, "GET", "/api/compress/plan/x.mp4", cookies=admin)
        assert s == 429, (s, b)                              # responde na hora, sem esperar
    s, _h, b = chamar(wa.app, "GET", "/api/compress/plan/x.mp4", cookies=admin)
    assert s == 200 and wa._compress_sem._count == 0, (s, b)  # devolve a vaga


def test_exportacao_de_carrossel_tem_fila_curta(monkeypatch):
    import asyncio
    monkeypatch.setattr(wa, "_render_em_uso", wa._RENDER_FILA)
    with pytest.raises(wa.HTTPException) as e:
        asyncio.run(wa._em_thread_de_render(lambda: 1))
    assert e.value.status_code == 429
    monkeypatch.setattr(wa, "_render_em_uso", 0)
    assert asyncio.run(wa._em_thread_de_render(lambda x: x * 2, 3)) == 6 and wa._render_em_uso == 0


def test_porteiro_valida_sessao_em_pool_proprio(monkeypatch):
    usados = []
    original = wa._em_thread_do_porteiro

    async def espia(fn, *args):
        usados.append(fn.__name__)
        return await original(fn, *args)
    monkeypatch.setattr(wa, "_em_thread_do_porteiro", espia)
    s, _h, _b = chamar(wa.app, "GET", "/api/me", cookies=sessao("admin"))
    assert s == 200 and "_sessao_do_request" in usados


def test_modulos_da_sessao_tambem_no_pool_do_porteiro(monkeypatch):
    """Revisão volta 13: a sessão já era lida no pool do porteiro, mas os módulos voltavam
    ao pool padrão — com ele cheio, todo pedido de quem está logado parava ali."""
    usados = []
    original = wa._em_thread_do_porteiro

    async def espia(fn, *args):
        usados.append(fn.__name__)
        return await original(fn, *args)
    monkeypatch.setattr(wa, "_em_thread_do_porteiro", espia)
    s, _h, _b = chamar(wa.app, "GET", "/api/me", cookies=sessao("public", modulos=["biblioteca"]))
    assert s == 200 and "_modulos_da_sessao" in usados


def test_disparo_por_link_roda_fora_do_laco_de_eventos(monkeypatch):
    """Revisão volta 13: cada disparo regrava history/media com fsync; num lote de 150 links
    isso parava o servidor inteiro por segundos."""
    no_laco = []

    def kick(u, *a, **k):
        try:
            asyncio.get_running_loop()
            no_laco.append(True)
        except RuntimeError:
            no_laco.append(False)
        return {"task_id": "t" + u[-1]}
    monkeypatch.setattr(wa, "YT_DLP_OK", True)
    monkeypatch.setattr(wa, "_validate_media_url", lambda u: u)
    monkeypatch.setattr(wa, "_kickoff_url_transcription", kick)
    monkeypatch.setattr(wa, "_kickoff_download_only", kick)
    pastas = []

    def pasta(f):
        try:
            asyncio.get_running_loop()
            pastas.append(True)
        except RuntimeError:
            pastas.append(False)
    monkeypatch.setattr(wa, "_ensure_folder_tree", pasta)
    ck = sessao("admin")
    s, _h, b = _form_lote("/api/transcribe-batch", {"urls": "https://a.exemplo/1\nhttps://a.exemplo/2"}, ck)
    assert s == 200 and json_de(b)["submitted"] == 2, (s, b)
    s, _h, b = _form_lote("/api/transcribe-batch", {"urls": "https://a.exemplo/3", "transcribe": "false"}, ck)
    assert s == 200 and json_de(b)["submitted"] == 1, (s, b)
    s, _h, b = _form_lote("/api/transcribe-url", {"url": "https://a.exemplo/4"}, ck)
    assert s == 200 and json_de(b)["task_id"] == "t4", (s, b)
    assert no_laco == [False, False, False, False]
    assert pastas and pastas[-1] is False      # a do transcribe-url (a do lote fica antes, como sempre foi)


def test_zip_de_transcricoes_nao_entrega_privado_para_a_equipe(monkeypatch, tmp_path):
    """Revisão volta 16: a regra da equipe no ZIP de transcrições não tinha teste — apagar
    a conferência de visibilidade passava calado."""
    res = tmp_path / "results"
    res.mkdir()
    monkeypatch.setattr(wa, "RESULTS_DIR", str(res))
    for n in ("pub.mp4", "priv.mp4"):
        (res / wa._result_base(n)).mkdir()
        (res / wa._result_base(n) / (wa._result_base(n) + ".txt")).write_text("segredo" if n == "priv.mp4" else "oi")
    catalogo = [{"file": "pub.mp4", "status": "done", "visibility": "public"},
                {"file": "priv.mp4", "status": "done", "visibility": "private"}]
    monkeypatch.setattr(wa, "_ler_history", lambda: [dict(e) for e in catalogo])
    monkeypatch.setattr(wa, "_ler_media", lambda: [])
    montados = []

    async def zip_falso(montar, zip_path):
        montados.append(zip_path)
        raise wa.HTTPException(418, "montou")
    monkeypatch.setattr(wa, "_zip_em_thread", zip_falso)
    equipe = sessao("public", modulos=["transcricoes", "biblioteca"])
    s, _h, b = _form_lote("/api/download-selected-zip",
                          {"files": json.dumps(["pub.mp4", "priv.mp4"]), "formats": "txt"}, equipe)
    assert s == 404 and montados == [], (s, b)
    s, _h, b = _form_lote("/api/download-selected-zip", {"files": json.dumps(["pub.mp4"]), "formats": "txt"}, equipe)
    assert s == 418, (s, b)                                   # o público passa
    s, _h, b = _form_lote("/api/download-selected-zip",
                          {"files": json.dumps(["pub.mp4", "priv.mp4"]), "formats": "txt"}, sessao("admin"))
    assert s == 418, (s, b)                                   # o admin vê os dois
