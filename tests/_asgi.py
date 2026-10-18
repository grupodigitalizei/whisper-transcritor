"""Cliente ASGI mínimo (o venv não tem httpx, então não há TestClient).

    status, headers, corpo = chamar(app, "GET", "/api/v1/me",
                                    headers={"Authorization": "Bearer ..."})

Não roda o lifespan. `headers` do retorno vem com chaves em minúsculas.

CSRF (contrato do login, seção 8 do plano): em POST/PUT/PATCH/DELETE com cookie de
sessão, o servidor exige o cabeçalho X-WT-CSRF igual ao cookie wt_csrf. O navegador faz
isso pelo embrulho de fetch do common.js; aqui `chamar` faz o mesmo sozinho — copia o
cookie `wt_csrf` para o cabeçalho quando o teste não mandou um. `csrf=False` desliga a
cópia, para os testes que provam a recusa.
"""
import asyncio
import json
import uuid
from urllib.parse import unquote


# Nomes fixos do contrato (contas.COOKIE_CSRF / contas.CSRF_HEADER). Ficam escritos aqui,
# sem importar `contas`, para este cliente servir também a testes que nem carregam o app.
_COOKIE_CSRF = "wt_csrf"
_CSRF_HEADER = "x-wt-csrf"
_METODOS_QUE_MUDAM = ("POST", "PUT", "PATCH", "DELETE")


def chamar(app, method, path, headers=None, body=b"", cookies=None, csrf=True):
    path, _, query = path.partition("?")
    hdrs = {"host": "testserver"}
    for k, v in (headers or {}).items():
        hdrs[k.lower()] = v
    if (csrf and cookies and method.upper() in _METODOS_QUE_MUDAM
            and _CSRF_HEADER not in hdrs and cookies.get(_COOKIE_CSRF)):
        hdrs[_CSRF_HEADER] = cookies[_COOKIE_CSRF]
    if cookies:
        hdrs["cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    if body and "content-length" not in hdrs:
        hdrs["content-length"] = str(len(body))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method.upper(), "scheme": "http",
        "path": unquote(path), "raw_path": path.encode(),
        "query_string": query.encode(), "root_path": "",
        "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in hdrs.items()],
        "client": ("127.0.0.1", 50000), "server": ("testserver", 80),
    }
    saida = {"status": None, "headers": {}, "body": b""}

    async def run():
        enviado = False

        async def receive():
            nonlocal enviado
            if not enviado:
                enviado = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(3600)
            return {"type": "http.disconnect"}

        async def send(msg):
            if msg["type"] == "http.response.start":
                saida["status"] = msg["status"]
                for k, v in msg.get("headers", []):
                    saida["headers"][k.decode("latin-1").lower()] = v.decode("latin-1")
            elif msg["type"] == "http.response.body":
                saida["body"] += msg.get("body", b"")

        await app(scope, receive, send)

    asyncio.run(run())
    return saida["status"], saida["headers"], saida["body"]


def json_de(corpo):
    return json.loads(corpo.decode("utf-8"))


def json_corpo(dados):
    """Corpo e cabeçalhos de um POST JSON:

        corpo, h = json_corpo({"email": "a@b.c", "senha": "..."})
        chamar(app, "POST", "/api/auth/login", headers=h, body=corpo)

    Só o Content-Type: quem quer testar Origin acrescenta no próprio teste."""
    return json.dumps(dados).encode("utf-8"), {"Content-Type": "application/json"}


def multipart(campos, arquivos=None):
    """Monta um corpo multipart/form-data.
    campos: {nome: valor}; arquivos: {nome: (filename, bytes, content_type)}.
    Devolve (body, content_type)."""
    b = uuid.uuid4().hex
    partes = []
    for k, v in (campos or {}).items():
        partes.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for k, (fn, dados, ct) in (arquivos or {}).items():
        partes.append((f'--{b}\r\nContent-Disposition: form-data; name="{k}"; '
                       f'filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n').encode()
                      + dados + b"\r\n")
    partes.append(f"--{b}--\r\n".encode())
    return b"".join(partes), f"multipart/form-data; boundary={b}"
