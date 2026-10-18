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
def env(tmp_path, monkeypatch):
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
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": metodo, "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": b"", "root_path": "",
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


def _admin_pronto(**kw):
    """Admin com 2FA ligado (sem isso as rotas de Usuários respondem 409)."""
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
    assert "set-cookie" not in r1[1] or "wt_sessao=" not in r1[1]["set-cookie"]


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
    assert j == {"precisa_2fa": True, "desafio": j["desafio"]} and j["desafio"]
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
                                            "/api/auth/redefinir"})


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


def test_conta_senha():
    u = criar_usuario(email="trocar@teste.local", senha=SENHA)
    atual, outra = sessao_de(u), sessao_de(u)
    s, _, b = post("/api/conta/senha", {"senha_atual": "senha-errada-1", "senha_nova": "nova-senha-123"},
                   cookies=atual)
    assert s == 403 and json_de(b)["detail"] == "Senha incorreta."
    s, _, _ = post("/api/conta/senha", {"senha_atual": SENHA, "senha_nova": "curta"}, cookies=atual)
    assert s == 400
    s, _, b = post("/api/conta/senha", {"senha_atual": SENHA, "senha_nova": "nova-senha-123"}, cookies=atual)
    assert s == 200 and json_de(b) == {"ok": True}
    assert sessoes.validar(atual["wt_sessao"]) is not None
    assert sessoes.validar(outra["wt_sessao"]) is None
    assert any(i["texto"] == "Trocou a própria senha" for i in auditoria.listar())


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
    s, _, b = post("/api/conta/2fa/confirmar", {"codigo": totp.codigo_atual(seg)}, cookies=atual)
    assert s == 200
    j = json_de(b)
    assert len(j["codigos_recuperacao"]) == 8 and j["seguranca"]["totp_ativo"] is True
    assert sessoes.validar(atual["wt_sessao"]) is not None
    assert sessoes.validar(outra["wt_sessao"]) is None              # derrubou as outras
    primeiros = j["codigos_recuperacao"]
    # códigos novos (pede senha)
    s, _, b = post("/api/conta/2fa/recuperacao", {"senha": SENHA}, cookies=atual)
    assert s == 200
    novos = json_de(b)["codigos_recuperacao"]
    assert len(novos) == 8 and not set(novos) & set(primeiros)
    # desligar (pede senha)
    assert post("/api/conta/2fa/desligar", {"senha": "senha-errada-1"}, cookies=atual)[0] == 403
    s, _, b = post("/api/conta/2fa/desligar", {"senha": SENHA}, cookies=atual)
    assert s == 200 and json_de(b)["seguranca"]["totp_ativo"] is False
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
    s, _, b = enviar("PATCH", f"/api/contas/admin/usuarios/{adm.id}", {"is_admin": False}, cookies=ck)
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
    assert enviar("PATCH", f"/api/contas/admin/usuarios/{adm.id}", {"ativo": False}, cookies=ck)[0] == 400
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
        assert json_de(b)["detail"] == "Você não tem acesso ao módulo Biblioteca de Mídia."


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
        "/api/auth/esqueci", "/api/auth/redefinir"})


def test_rotas_antigas_da_senha_compartilhada_sairam():
    _adm, ck = _admin_pronto()
    for path in ("/api/auth/password", "/api/auth/revoke-public"):
        s, _, _ = post(path, {}, cookies=ck)
        assert s in (404, 405), path


def test_cookie_antigo_nao_vale_mais():
    # o wt_session do auth.py antigo não abre nada
    assert get("/api/me", cookies={"wt_session": "qualquer-token-antigo"})[0] == 401
