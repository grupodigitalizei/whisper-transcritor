# Plano — API pública v1 + Webhooks + tela /integracoes

Planejado com Opus 5.5, executado por Sonnet 5.5 na branch `feat/api-publica`
(worktree `~/Projects/pessoal/whisper-transcritor-api`; servidor de teste na
porta **7871** via `./run-test-server.sh`).

Decisões do usuário: chave = acesso total de admin; receber = consulta + webhook;
acesso externo pelo Tailscale Funnel existente.

Decisões pendentes da seção H — resolvidas pelo orquestrador (Opus) com as
recomendações do plano: 1) rota `/integracoes`; 2) bearer vale nas rotas internas
`/api/*`, exceto `/api/auth/*` e `/api/integracoes/*`; 3) segredo de webhook
global com rotação de 24 h; 4) cancelado = `transcription.failed` com
`error.code="cancelled"`; 5) itens da API nascem privados; 6) Swagger via CDN;
7) documentar `from-url` para arquivos grandes; 8) DNS rebinding aceito e
documentado; 9) limites 300/min, 30 criações/min, fila 50, configuráveis por env;
10) retenção de 90 dias / 5.000 jobs; 11) docs recomendam webhook e polling de
5–10 s.

Extra (da revisão de regressão): corrigir em `static/js/pages/transcricoes.js`
`promptRenameFile` — rebuscar o item em `files` depois do prompt (ou incluir o
nome no fingerprint de `_makeFingerprint` em common.js), para a lista não ficar
com o nome antigo quando o auto-sync troca `files` durante o diálogo.

---

# Plano: API pública + Webhooks + tela "API e Integrações" (branch feat/api-publica)

Explorei a worktree `/Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec` em modo só leitura, no HEAD `e06bfb9`. A suíte de base passa: **716 testes em 49 s**.

## 0. O que o código mostra hoje e muda o desenho

1. **O venv não tem httpx**, então não existe `TestClient`. Os testes atuais chamam as rotas direto com `types.SimpleNamespace(state=...)` (veja `tests/test_kb_api.py`). Para testar middleware, multipart e o envelope de erro, crie `tests/_asgi.py`: um cliente ASGI mínimo que monta o scope, o `receive` e coleta o `send`. **Não instale httpx**: o venv é o mesmo do checkout principal.
2. **O check de CSRF** (`_auth_and_csrf_guard`, `whisper-app.py:1514-1559`) só barra quando vem um `Origin`/`Referer` estranho. Sem esses headers ele passa. A sessão vem só do cookie `auth.COOKIE_NAME`. Os papéis são `auth.ROLE_ADMIN` e `auth.ROLE_PUBLIC` (a "equipe").
3. **Hoje `/docs`, `/redoc` e `/openapi.json` do FastAPI estão ativos.** `app = FastAPI(title=..., lifespan=...)` fica na linha 1397. Essas rotas ficam atrás de login, mas a equipe também vê o schema de **todas** as rotas internas. Não há CSP nem CORS no app.
4. **`task_id` não serve como id estável.**
   - `_tasks` vive só na memória. `_prune_tasks_locked` (linha 1208) guarda no máximo 300 tarefas terminadas.
   - Ele some num restart. `_reset_stale_on_boot` (linha 1352) marca as entradas como `error`.
   - O retry (`_retry_item`, linha 4073) cria um task_id novo.
5. **`filename` também não serve sozinho.**
   - No Google Drive o nome é provisório (`{tid8}_gdrive.mp4`) e muda em `_on_start` (linhas 3593-3653).
   - A compressão troca `file` no history (`_compress_update_catalogs`, linha 5424).
   - O nome tem espaços e Unicode.
6. **Os pontos terminais estão espalhados**: `_run_transcription` (1273-1349) e os `except` de download em `_kickoff_url_transcription` (3858-3959), `_kickoff_gdrive_transcription` e `_kickoff_social_transcription`. Todos passam por **`_set_task(task_id, status=...)` (linha 1219)**, que é o único ponto de passagem comum.
7. **Chamar rotas internas direto exige cuidado.** As funções de rota são `async def` comuns e dá para chamá-las, mas os parâmetros com default `Form(...)` precisam ser passados **todos** explicitamente. Exemplos: `api_transcribe` (2941), `api_kb_set_folder` (5676), `api_folders_create` (5158).
8. **O `language` não é validado hoje** e vai direto para o Whisper.
9. **O `MAX_UPLOAD_BYTES` só é checado depois** que o Starlette já gravou o multipart inteiro num arquivo temporário.
10. **Três testes dependem do nome `_validate_media_url`**: `test_helpers.py:68-90` e os testes que fazem monkeypatch dele (`test_menores_fase_e.py`, `test_revisao_extras.py`, `test_download_imagem.py`). O nome e o comportamento precisam continuar iguais.
11. **`.env.test` e `run-test-server.sh` não estão versionados** (`git ls-files` vem vazio). Uma worktree nova não terá esses arquivos: copie os dois. O `tiny.pt` já está em `~/.cache/whisper`, então dá para usar o modelo `tiny` no teste ponta a ponta sem rede.
12. **O redirect 302 da Hostgator** (README, linhas 270 em diante) faz os clientes HTTP descartarem o `Authorization` quando o redirect troca de host. A documentação precisa mandar usar a URL `.ts.net` direto.

## Decisões de arquitetura (recomendadas)

**Módulos novos, só stdlib e `requests`, testáveis isoladamente**
- **`apikeys.py`**: chaves, rate limit, freio de tentativas inválidas e log de uso. Segue o estilo de `auth.py` e reaproveita `auth._atomic_write_json`, que já grava com chmod 0600.
- **`webhooks.py`**: configuração, segredo, assinatura, fila e worker, retentativas e log de entregas. O POST, o relógio e o validador de URL são injetáveis, para os testes.

**Em `whisper-app.py`**
- Uma seção nova, **"API pública v1"**, antes de `_reexec_into_venv_if_needed` (linha 6014). Ela usa `APIRouter(prefix="/api/v1")` e `app.include_router` depois que as rotas estão definidas.
- A seção **"Integrações"** com os endpoints de gerenciamento.

**Rotas v1 finas.** Elas validam a entrada, reaproveitam as funções internas e devolvem um contrato estável. As rotas internas continuam sem documentação e podem mudar.

**Id público da v1**
- `id` é o UUID gerado na criação (o `task_id` da criação), gravado num registro `DATA_DIR/api_jobs.json` com o formato `{id: {file, task_id, key_id, created_at, base_url, webhook_url, include_text, metadata, notified, finished_at}}`.
- O resolvedor `_v1_resolve(id)` funciona assim:
  1. Se for UUID que está no registro, devolve `job.file`, atualizado pelo `filename` da task se ela ainda estiver viva.
  2. Senão, se for UUID de uma task viva em `_tasks`, devolve o `filename` dela.
  3. Senão, trata o valor como filename: passa por `_safe_filename` e exige que exista no history. Assim os itens criados pela tela também ficam acessíveis.
- As respostas sempre trazem `id` e `file`.

**Página**: id `integracoes`, rota **`/integracoes`**, título "API e Integrações", aba `api`. Evito `/api` porque colide com o namespace `/api/` em que o middleware decide o que é JSON e o que é bearer. Isso está na lista de decisões pendentes (H).

## A. Chaves de API (`apikeys.py`)

- **Formato**: `wt_live_<kid>_<segredo>`.
  - `kid = secrets.token_hex(4)`, ou seja, 8 caracteres hex.
  - `segredo = secrets.token_urlsafe(32)`, cerca de 43 caracteres e 256 bits.
  - Regex de verificação: `^wt_live_([0-9a-f]{8})_([A-Za-z0-9_-]{40,})$`.
- **Hash**: `sha256(chave).hexdigest()`. A busca é por `kid` e a comparação usa `hmac.compare_digest`. Não use PBKDF2: a chave já tem alta entropia, e 260 mil rodadas por requisição custariam uns 150 ms cada.
- **Arquivo**: `KEYS_FILE = DATA_DIR/api_keys.json`, com `DATA_DIR` igual ao de `auth.py`. Formato de cada registro: `{kid: {id, name(1-60), description(≤200), prefix:"wt_live_<kid>", hash, created_at, last_used_at, last_used_path, use_count, revoked_at}}`. No máximo 50 chaves ativas.
- **Funções**:
  - `create_key(name, description) -> (registro_publico, chave_em_texto)`. A chave só aparece nesse retorno.
  - `list_keys()`, sem o hash.
  - `revoke(kid)`, que preenche `revoked_at` sem apagar o registro, para manter o histórico.
  - `verify(token) -> kid | None`.
  - `touch(kid, method, path, status)`: atualiza a memória e grava em disco no máximo a cada 60 s, com `flush()`.
  - `recent_usage(n=100)`: um deque de 200 itens só em memória, com `{ts, kid, method, path, status}`. **Nunca grava headers, query string nem corpo.**
- **Rate limit por chave** (janela deslizante com deque): `RATE_PER_MIN = 300` no geral e `CREATE_PER_MIN = 30` para POSTs de criação. A função `check_rate(kid, is_create) -> (ok, retry_after)`.
- **Teto de fila da API**: no máximo 50 jobs não terminados criados pela API. Acima disso, 429 `queue_full`.
- **Freio de chaves inválidas**, no padrão de `login_locked_for`/`record_login_failure` (`auth.py:274-306`):
  - 20 inválidas em 10 minutos bloqueiam por 5 minutos (`invalid_locked_for()`, `record_invalid()`).
  - **O bloqueio só afeta tokens inválidos.** Uma chave válida sempre passa, porque a verificação é O(1). Assim um atacante não consegue derrubar os clientes legítimos.
  - Durante o bloqueio, um token inválido recebe 429.

## A2. Middleware (substitui o corpo de `_auth_and_csrf_guard`, linhas 1514-1559)

```python
authz = request.headers.get("authorization")
request.state.api_key_id = None
if _query_tem_chave(request.query_params):   # api_key/access_token/token/key com valor "wt_" → 400 "chave na URL não é aceita"
    ...
if authz is not None:                       # QUALQUER Authorization ⇒ caminho bearer; cookie é IGNORADO (sem fallback)
    if not path.startswith("/api/"): 401
    scheme, _, cred = authz.partition(" ")
    if scheme.lower() != "bearer": 401 + WWW-Authenticate: Bearer
    kid = apikeys.verify(cred.strip())
    if kid is None:
        if apikeys.invalid_locked_for(): 429
        apikeys.record_invalid(); 401
    if path.startswith(("/api/auth/", "/api/integracoes/")): 403 "use a sessão do navegador"
    ok, retry = apikeys.check_rate(kid, is_create=_eh_criacao(request))
    if not ok: 429 + Retry-After
    request.state.role = auth.ROLE_ADMIN; request.state.api_key_id = kid
    resp = await call_next(request); apikeys.touch(kid, method, path, resp.status_code); return resp
# --- fluxo cookie: IDÊNTICO ao atual (CSRF Origin/Referer + role) ---
# + novo: role != admin e path começa com "/api/v1/" ou "/api/integracoes/" → 403
```

- **Por que é seguro dispensar o CSRF no bearer**: o navegador não envia `Authorization` cross-site sem um preflight CORS, e o app não tem CORS. Um bearer inválido nunca cai no cookie, então não dá para burlar o CSRF mandando um bearer lixo.
- **Envelope de erro**: as respostas de erro do próprio middleware em `/api/v1/*` usam `_v1_error(status, code, message, headers)`.

## B. API v1

**Envelope de erro**
- Formato: `{"error": {"code", "message", "status", "request_id"}}`, com o header `X-Request-Id`.
- Códigos por status: 400 `invalid_request`, 401 `unauthenticated`, 403 `forbidden`, 404 `not_found`, 409 `conflict`/`webhook_secret_missing`/`idempotency_mismatch`, 413 `payload_too_large`, 422 `validation_error`, 429 `rate_limited`/`queue_full`, 500 `internal_error`, 503 `unavailable` (por exemplo, yt-dlp ausente).
- Implementação: `@app.exception_handler(StarletteHTTPException)` e `@app.exception_handler(RequestValidationError)`. Se `path.startswith("/api/v1/")`, devolve o envelope. Senão, delega para `fastapi.exception_handlers.http_exception_handler` e `request_validation_exception_handler`, e as rotas internas continuam com `{"detail": ...}`.

**Rotas** (os nomes dos handlers ficam com prefixo `v1_`)

| Método | Rota | Implementação |
|---|---|---|
| GET | `/api/v1/me` | `{key:{id,name}, version:"1"}`. Serve para testar a chave. |
| GET | `/api/v1/models` | Usa `_VALID_MODELS`, `_VALID_TASKS`, `max_upload_mb` e os limites de rate. |
| POST 202 | `/api/v1/transcriptions` (multipart) | `file`, `model="turbo"`, `language="pt"`, `task`, `folder`, `filter_fillers: bool`, `webhook_url?`, `webhook_include_text?`, `metadata?` (string com um objeto JSON de até 8 KB). Antes de ler o corpo, checa o `Content-Length` contra `MAX_UPLOAD_BYTES + 1 MB` e devolve 413 cedo. Valida o language com `^(auto\|[a-z]{2,3})$`. Valida o webhook (veja C). Depois chama `await api_transcribe(request, BackgroundTasks(), file=file, model=..., language=..., task=..., filter_fillers="true"/"false", folder=...)` passando **todos** os argumentos. |
| POST 202 | `/api/v1/transcriptions/from-url` (JSON, pydantic `V1UrlIn`) | Checa `YT_DLP_OK` (503), depois `_validate_media_url(url)` (sempre pelo atributo do módulo, para o monkeypatch funcionar), `_validate_transcribe_params`, `_validate_folder_name`, `_ensure_folder_tree` e por fim `_kickoff_url_transcription(..., visibility=VIS_PRIVATE)`. |
| GET | `/api/v1/transcriptions` | Filtros `status`, `folder` (inclui subpastas), `q` (no nome), `created_after` (epoch), `limit` (1 a 100, padrão 20) e `offset`. Lê de `_load_history()`, ordena por `queued_at` decrescente e devolve `{data, total, limit, offset, next_offset}`. |
| GET | `/api/v1/transcriptions/{id}` | Monta a resposta com `_v1_item(file, job, task)`. |
| GET | `/api/v1/transcriptions/{id}/result` | `_load_result_files` devolve `{text, timestamped, srt}`. 404 se ainda não terminou. |
| GET | `/api/v1/transcriptions/{id}/files/{fmt}` | `fmt` em txt, srt, json, md ou timestamps. Faz `await api_download(file, fmt, request)`. |
| POST | `/api/v1/transcriptions/{id}/cancel` | Usa a task viva e chama `api_cancel_transcribe`. 409 se não estiver ativa. |
| DELETE | `/api/v1/transcriptions/{id}?scope=both\|transcription\|media` | Chama `await api_delete(file, request, scope=scope)`; o 409 de item ativo já vem de lá. Remove também o job do registro. |
| GET/POST | `/api/v1/folders` | `api_folders(request)` e `api_folders_create(request, path=...)` (o POST recebe JSON `{path}`). |
| GET | `/api/v1/knowledge-base` | `kb.status` |
| POST | `/api/v1/knowledge-base/folders` | Recebe JSON `{folder, active}` e chama `api_kb_set_folder(request, folder=..., ativo="true"/"false")`. |

**`_v1_item`**: uma fonte única, usada pelo GET de status **e** pelo payload do webhook.
- Campos: `id`, `file`, `name`, `status` (queued, processing, paused, done, error ou cancelled), `phase`, `progress`, `error`, `folder`, `model`, `task`, `language`, `duration`, `duration_secs`, `words`, `source`, `source_url`, `created_at`, `started_at`, `completed_at`, `metadata`, `links{self,result,txt,srt,json,md,timestamps}`.
- Ordem de consulta: se a task está viva, `_tasks` tem prioridade. Senão, usa a entrada do history e enriquece com o `url` de `_load_media()`.

**Idempotency-Key** (header opcional nos dois POSTs de criação)
- Fica em `api_jobs.json["idem"]["{kid}:{chave}"] = {job_id, fingerprint, ts}`, com validade de 24 h.
- A fingerprint é o sha256 dos campos (no upload: nome, tamanho e parâmetros).
- Mesma chave com o mesmo corpo: devolve o mesmo job com o header `Idempotent-Replayed: true`. Mesma chave com outro corpo: 409 `idempotency_mismatch`.

**Corrida entre criação e webhook**: depois de gravar o job no registro, a rota v1 confere se a task já ficou terminal. Se ficou, chama `_api_job_terminal(task_id)` ela mesma. Essa chamada é idempotente pelo flag `notified`, então cobre um pipeline que termine instantaneamente nos testes.

**OpenAPI**
- `FastAPI(..., docs_url=None, redoc_url=None, openapi_url=None)` desliga o schema interno.
- `GET /api/v1/openapi.json` usa `fastapi.openapi.utils.get_openapi(title="Whisper Transcritor API", version="1.0.0", routes=v1_router.routes)` com cache.
- `GET /api/v1/docs` usa `get_swagger_ui_html(openapi_url="/api/v1/openapi.json", title=...)`.
- O router recebe `dependencies=[Depends(HTTPBearer(auto_error=False))]` só para declarar o securityScheme e o botão "Authorize". Quem garante a autenticação é o middleware.
- Assets do Swagger: **recomendo a CDN padrão (jsdelivr)**. Não há CSP que bloqueie, a página é só do admin, e o guia em português na tela funciona offline.
- Modelos pydantic com `response_model` para o item, a lista e o erro.

## C. Webhooks

**Configuração** em `DATA_DIR/webhooks.json` (0600):

```
{default_url, include_text_default, secret, previous_secret, previous_until, public_base_url}
```

- **O segredo fica em texto puro.** O HMAC precisa dele, e o arquivo tem permissão 0600. A regra "mostrar uma vez" vale para a interface: o GET devolve só `secret_hint` (`whsec_…a1b2`) e `has_secret`.
- **Rotação**: o segredo anterior continua valendo por 24 h, e o envio vai com as duas assinaturas: `v1=<nova>,v1=<antiga>`.
- **Sem segredo configurado**: uma criação com `webhook_url`, ou com URL padrão ativa, devolve 409 `webhook_secret_missing`.

**Qual URL é usada**: se a requisição traz `webhook_url`, ela vale. Se ela traz `""`, não há webhook. Se o campo está ausente, vale a URL padrão.

**Eventos**
- `transcription.completed` quando o status é `done`.
- `transcription.failed` quando é `error` ou `cancelled`, com `data.error = {code: "cancelled" | "download_failed" | "transcription_failed" | "server_restarted" | "deleted", message}`.
- `webhook.test`, disparado pelo botão da tela.

**Payload**

```
{"id":"evt_<uuid>","type":...,"created_at":ISO,"data":_v1_item(...)+{"text"?}}
```

- Os links são absolutos. A base é `public_base_url`, se estiver configurada; senão, o `base_url` gravado no job na criação (a partir de `x-forwarded-proto` e `host`).
- O `text` só entra se `include_text` estiver ligado, com no máximo 256 KB e `text_truncated: true` quando cortar.

**Headers enviados**
- `Content-Type: application/json`
- `User-Agent: WhisperTranscritor-Webhook/1`
- `X-Transcritor-Event`
- `X-Transcritor-Event-Id`, que o receptor usa para deduplicar.
- `X-Transcritor-Delivery`
- `X-Transcritor-Signature: t=<unix>,v1=<hex>`, onde `v1 = HMAC_SHA256(secret, f"{t}.".encode() + corpo_bruto)`.
- Tolerância anti-replay documentada: 300 s.

**Envio**
- Um worker daemon com `heapq` de `(due_ts, delivery_id)` e `threading.Condition`, despachando para um `ThreadPoolExecutor(4)`.
- `requests.post(..., timeout=(5, 10), allow_redirects=False)`, com o corpo serializado uma única vez.
- **5 tentativas**, com atrasos de 0, 30 s, 2 min, 10 min e 1 h.
- Tenta de novo em erro de rede, 5xx, 408 e 429. Para nos outros 4xx.
- Antes de **cada** tentativa, revalida a URL contra SSRF (resolve o DNS de novo).
- Um 2xx marca como `delivered`.

**Log de entregas** em `DATA_DIR/webhook_deliveries.json`, com as últimas 200:

```
{id, event_id, event, job_id, url_host, url, status: pending|delivered|failed, attempts:[{ts, http_status, error, ms}], next_at, resend_of, payload}
```

- O `payload` guardado tem no máximo 1 MB. Acima disso, guarda sem `text` e reconstrói no reenvio.
- A resposta do receptor é guardada em no máximo 300 caracteres e nunca inclui headers.
- **Reenvio manual**: cria uma entrega nova (`resend_of`) com o mesmo `event_id` e um timestamp e assinatura novos.
- **Restart**: no boot, as entregas `pending` voltam para a fila.

**SSRF**
- Extraia de `_validate_media_url` (linhas 232-280) o núcleo `_checar_url_publica(url, *, esquemas, permitir_loopback) -> str`, que levanta `ValueError`.
- `_validate_media_url` continua com o **mesmo nome e comportamento** e converte o erro em `HTTPException(400)`.
- `_validate_webhook_url(url)` usa o mesmo núcleo e:
  - exige `https`;
  - rejeita userinfo (`user:pass@`);
  - aceita no máximo 2048 caracteres;
  - bloqueia IP privado, loopback, link-local e reservado (também depois de resolver o DNS).
- **Flag de desenvolvimento** `WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL=1`: permite `http://` **apenas** para `127.0.0.1`, `localhost` e `[::1]`. Faixas privadas continuam bloqueadas. Com a flag ligada, a tela mostra um aviso vermelho.
- `webhooks.py` recebe o validador por injeção.

**Onde enganchar**
- Em `_set_task` (1219-1223), depois de sair do lock: `if kw.get("status") in _TERMINAL_STATES: _api_job_terminal(task_id)`.
- `_api_job_terminal` nunca levanta exceção e é barato: faz um lookup em memória de `task_id → job`. Se achar um job com `notified` vazio, dispara uma thread `_api_job_finalize(job_id)` que:
  1. atualiza `job.file` com o `filename` da task (cobre o caso do Google Drive);
  2. monta o payload com `_v1_item`;
  3. grava `notified` e `finished_at`;
  4. chama `webhooks.enqueue(...)`.
- No `_run_transcription`, o `_set_task(status="done")` acontece depois de `_save_to_history` e `_update_history_status`, então os arquivos já existem quando o webhook sai. Os `except` de download chamam `_update_history_status` antes do `_set_task(error)`.
- `_compress_update_catalogs` (5424) passa a chamar `_api_jobs_rename(old, new)`.
- Em `_lifespan` (1369), depois de `_reset_stale_on_boot()`:
  - `_api_jobs_reconcile_on_boot()`: jobs sem `notified` viram `completed` ou `failed` conforme o history (`server_restarted`; `deleted` se a entrada sumiu);
  - `webhooks.start()`.
- **Retenção do registro**: jobs notificados há mais de 90 dias saem, com teto de 5.000.

## D. Tela `/integracoes` (admin_only)

**Servidor**
- `_PAGES["integracoes"] = ("/integracoes", "API e Integrações", True, "integracoes")`
- `_TAB_TO_PAGE["api"] = "integracoes"`
- Um `_NAV_ICONS["api"]` com um SVG `<polyline>` de "code".
- `_nav_item("api", "API e Integrações", "card-api", True)` no grupo "Ferramentas" do `_NAV` (1451).
- O `_registrar_pagina` já registra a rota pelo loop.

**Frontend**
- `templates/pages/integracoes.html` com `{% extends "layout.html" %}`, o card `id="card-api"` e `{% block scripts %}` carregando `js/pages/integracoes.js`.
- A documentação vai num partial: **`templates/partials/integracoes_docs.html`**, incluído com `{% include %}` e envolvido em `{% raw %}`. Não coloque o partial em `templates/pages/`, porque o teste trata todo `*.html` dessa pasta como página. Autoescape está desligado e os exemplos têm `{`.
- `static/js/pages/integracoes.js` define `PAGE_INIT = async () => {...}` e todas as funções dos `onclick`.
- Em `common.js`, acrescente `'integracoes': '/integracoes'` a `PAGE_URLS` (linha 68).
- O CSS vai em `static/style.css`, reaproveitando `.subs-panel`, `.pub-msg`, `.field` e `.btn`.

**Seções**
1. **Endereço da API.**
   - Mostra `location.origin + "/api/v1"`, com botão de copiar.
   - Se o host for 127.0.0.1 ou localhost, avisa que esse endereço só funciona no Mac e que é preciso rodar `./publicar.sh status` para pegar o `https://….ts.net`.
   - Avisa para usar o `.ts.net` direto e não o redirect da Hostgator.
2. **Chaves.**
   - Formulário de nome e descrição.
   - Um modal "mostrar uma vez" com a chave, botão Copiar e o checkbox "Guardei a chave" antes de deixar fechar. A resposta vai com `Cache-Control: no-store`.
   - Tabela com nome, prefixo, criada em, último uso, usos e status, e o botão Revogar, que pede confirmação com `showConfirm({danger:true})`.
   - **Todo texto do usuário passa por `esc()`** (common.js, linha 1450).
3. **Webhooks.**
   - URL padrão, com a validação de SSRF feita no servidor; toggle de "incluir texto"; URL pública base, opcional.
   - Segredo: estado e hint, e os botões Gerar ou Rotacionar, que abrem um modal "mostrar uma vez".
   - Botão "Enviar teste", que mostra o status HTTP e o tempo.
   - Log de entregas com quando, evento, transcrição, host, tentativas, último HTTP, situação e Reenviar. Atualiza a cada 10 s enquanto a página está visível.
4. **Uso recente**: as últimas 50 chamadas, sem segredos.
5. **Documentação**, um guia em português:
   - Autenticação, criar por arquivo e por URL, consultar (polling a cada 5 a 10 s), resultado e download, listar, cancelar e apagar, pastas, base de conhecimento.
   - Webhooks: payload e verificação de assinatura em **Python** (`hmac.compare_digest`) e em **Node** (`crypto.timingSafeEqual`), checando a tolerância de 300 s.
   - Idempotency-Key, tabela de erros, limites (upload, 300 req/min, 30 criações/min, fila de 50).
   - Exemplos em abas curl, Python (`requests`) e JavaScript (`fetch`, Node 18+). O placeholder `__BASE__` é trocado no cliente por `location.origin`; a chave aparece como `wt_live_SUA_CHAVE`. Os blocos de código têm botão de copiar.
   - Links para `/api/v1/docs` e `/api/v1/openapi.json`.

**Endpoints de gerenciamento** (só sessão de admin; bearer recebe 403 no middleware; todos chamam `_require_admin`; `Form(...)` como no resto do app)
- `GET` e `POST /api/integracoes/chaves`
- `POST /api/integracoes/chaves/{kid}/revogar`
- `GET` e `POST /api/integracoes/webhook`
- `POST /api/integracoes/webhook/segredo`
- `POST /api/integracoes/webhook/teste`
- `GET /api/integracoes/entregas`
- `POST /api/integracoes/entregas/{id}/reenviar`
- `GET /api/integracoes/uso`
- `GET /api/integracoes/info`: devolve a base detectada, a flag insecure, `max_upload_mb` e os limites.

## E. Segurança (o app fica na internet pelo Funnel)

- **Chave = admin total**, sem escopos (decisão fixa). Para reduzir o estrago de uma chave vazada:
  - a chave não cria nem revoga chaves e não troca senha (`/api/integracoes/*` e `/api/auth/*` exigem cookie);
  - a revogação é imediata, porque `verify` olha `revoked_at`;
  - o último uso fica visível.
- **CORS continua fechado.** Programas no servidor não precisam dele. Isso também é o que torna seguro dispensar o CSRF no bearer.
- **Chave fora da URL**: a query string com chave é recusada. Os logs não guardam headers nem query. Os segredos são comparados em tempo constante. Os arquivos ficam com 0600.
- **Upload**: o `Content-Length` é checado antes, mais o teto de rate e de fila.
- **SSRF**: tanto a mídia quanto o webhook (com `allow_redirects=False` e revalidação a cada tentativa). O risco residual de DNS rebinding está documentado.
- **Equipe**: recebe 403 em `/api/v1/*` e `/api/integracoes/*` e é redirecionada de `/integracoes`.
- **Schema**: desligar o `/openapi.json` interno acaba com o vazamento do schema completo para a equipe.

## F. Testes (pytest, sem rede)

**`tests/_asgi.py`**: `chamar(app, method, path, headers=None, body=b"", cookies=None) -> (status, headers, body)`, mais `multipart(campos, arquivos)`. Usa `asyncio.run` e um scope `http`. Não precisa rodar o lifespan.

**`tests/test_apikeys.py`** (fixture no estilo de `auth_iso`: `monkeypatch` em `KEYS_FILE` e no estado em memória)
- formato e regex;
- o arquivo não contém a chave em texto puro, só o hash;
- verify ok, chave revogada, `kid` inexistente, segredo errado;
- `list_keys` sem hash;
- rate limit (com limites reduzidos via monkeypatch);
- o bloqueio por chaves inválidas **não** barra uma chave válida;
- `touch` atualiza `last_used_at`.

**`tests/test_api_auth.py`** (middleware via `_asgi`)
- bearer válido em `GET /api/history` e `/api/v1/me` dá 200;
- bearer ruim dá 401 no envelope v1;
- sem nada dá 401;
- `Authorization: Basic` dá 401;
- `?api_key=wt_live_…` dá 400;
- POST com bearer válido e `Origin: https://evil.com` passa (sem checagem de CSRF);
- POST com cookie e `Origin` evil continua 403;
- bearer inválido junto com cookie válido dá 401 (sem fallback);
- bearer em `/api/integracoes/chaves` e em `/api/auth/password` dá 403;
- equipe em `/api/integracoes/chaves` e em `/api/v1/me` dá 403;
- 429 com `Retry-After`;
- `/docs` e `/openapi.json` dão 404;
- `/api/v1/openapi.json` sem autenticação dá 401; com bearer, devolve um schema que só tem caminhos `/api/v1/` e traz o `securitySchemes` bearer.

**`tests/test_api_v1.py`** (fixture com os caminhos isolados, como `app_iso` em `test_auth_and_runner.py:144`, mais `API_JOBS_FILE`; monkeypatch em `_load_model` e `_transcribe_one` com `_FAKE_RESULT`; `threading.Thread` pode ser trocado por execução síncrona)
- upload multipart dá 202, o status chega a `done`, `/files/txt` devolve "oi mundo" e `/result` responde;
- `from-url` com `_validate_media_url` e `_kickoff_url_transcription` em monkeypatch;
- modelo ou language inválido dá 400 ou 422 no envelope;
- `id` desconhecido dá 404;
- consulta por filename de item criado pela tela;
- id do Google Drive resolvido para o nome final;
- DELETE de item ativo dá 409; DELETE de item pronto apaga;
- paginação e filtros;
- Idempotency-Key repetida devolve o mesmo id; com corpo diferente, 409;
- `Content-Length` acima do limite dá 413;
- `webhook_url` sem segredo dá 409;
- `metadata` com JSON inválido dá 422.

**`tests/test_webhooks.py`**
- uma assinatura recalculada no teste bate, e o par antigo/novo durante a rotação também;
- retentativa: o `post_fn` falso devolve 500, 500, 200, e o relógio é falso (`processar_pendentes(now)`), dando 3 tentativas e status `delivered`;
- 400 não tenta de novo; 5 falhas viram `failed`;
- reenvio cria entrega nova com o mesmo `event_id`;
- SSRF: `http://127.0.0.1`, `https://10.0.0.1`, `https://169.254.169.254`, userinfo e um hostname que resolve para privado (`socket.getaddrinfo` em monkeypatch) são bloqueados;
- com a flag de desenvolvimento, `http://127.0.0.1:8765` passa e `http://192.168.0.2` continua bloqueado;
- hook: `_run_transcription` de um job registrado enfileira **um** `transcription.completed` (chamar duas vezes não duplica); erro de modelo gera `transcription.failed`;
- reconcile no boot;
- `_compress_update_catalogs` atualiza o job;
- `tests/test_helpers.py`, da linha 68 em diante, continua passando sem mudanças.

**`tests/test_paginas.py`**
- Acrescentar `"integracoes": ("/integracoes", "card-api", "js/pages/integracoes.js", [], "api")` em `_EXTRAIDAS` (linha 143). Os testes parametrizados já cobrem a renderização, os handlers resolvendo, o `node --check`, o `aria-current`, o redirect da equipe e o `?aba=api`.
- Teste extra: o partial de documentação está presente, e o HTML não contém nenhuma chave.

## G. Etapas para os executores Sonnet

Comando padrão de verificação, a partir da raiz da worktree nova:

```
/Users/jonathassilva/Projects/pessoal/whisper-transcritor/venv/bin/python -m pytest tests/ -q
```

Por etapa:

- **E0, preparação.**
  - `git -C /Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec worktree add ../whisper-transcritor-api -b feat/api-publica feat/paginas-exec`.
  - Copiar `.env.test` e `run-test-server.sh` (não versionados).
  - Conferir que a porta 7870 está livre com `lsof -i :7870`. Se o servidor da worktree exec estiver nela, pare-o ou use 7871 na cópia.
  - Pronto quando a base der 716 passed.

- **E1, `apikeys.py` e `tests/test_apikeys.py`.**
  - Arquivo independente, sem mexer em `whisper-app.py`.
  - Pronto quando os testes novos e a suíte inteira passarem.

- **E2, middleware e envelope.**
  - Mudanças em `whisper-app.py`: `import apikeys`; `_v1_error`; os exception handlers; `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`; o novo `_auth_and_csrf_guard`.
  - Criar `tests/_asgi.py` e `tests/test_api_auth.py`. Os testes de rotas v1 usam um stub `GET /api/v1/me` criado nesta etapa.
  - Pronto quando tudo passar e o fluxo de cookie não tiver regressão.

- **E3, SSRF e `webhooks.py`.**
  - Refatorar `_checar_url_publica`, `_validate_media_url` e `_validate_webhook_url`.
  - Criar `webhooks.py` (configuração, assinatura, fila, worker e log) e `tests/test_webhooks.py` (as partes puras).
  - Pode rodar em paralelo com E1.

- **E4, registro de jobs e gancho.**
  - `API_JOBS_FILE` com cache e lock, `_api_job_terminal`/`_api_job_finalize` no `_set_task`, reconcile no `_lifespan`, `webhooks.start()`, o rename na compressão.
  - Testes do gancho.
  - Depende de E3.

- **E5, rotas `/api/v1`.**
  - Router, `_v1_item`, `_v1_resolve`, Idempotency, `Content-Length`, OpenAPI e Swagger.
  - `tests/test_api_v1.py`.
  - Depende de E2 e E4.
  - Verificação extra: `curl` com bearer contra o servidor de teste em `/api/v1/me` e `/api/v1/openapi.json`.

- **E6, endpoints `/api/integracoes/*`.**
  - Com os testes de permissão: equipe 403, bearer 403, `no-store` na resposta que mostra a chave.

- **E7, página.**
  - Template, partial, JS, `_PAGES`, `_TAB_TO_PAGE`, `_NAV_ICONS`, `_NAV`, `PAGE_URLS` e CSS; atualização de `_EXTRAIDAS`.
  - Verificar com `node --check static/js/pages/integracoes.js`, pytest e o navegador: ego-browser, `./run-test-server.sh`, login de admin em `http://127.0.0.1:7870`.
  - No navegador: criar uma chave, ver o modal "mostrar uma vez", recarregar e confirmar que a chave não aparece mais; revogar; gerar o segredo; salvar uma URL inválida (`https://10.0.0.1`) e receber o erro; o console sem erros.
  - Como equipe, `/integracoes` redireciona para `/transcricoes`.

- **E8, documentação.**
  - Conteúdo do partial (curl, Python e JS para cada endpoint; verificação em Python e Node; erros e limites).
  - Seção "API pública v1" no README, depois de "🔌 API REST" (linha 387), com o lembrete do Funnel e da Hostgator.
  - Verificar no navegador: as abas trocam, os botões de copiar funcionam, `__BASE__` é substituído, `/api/v1/docs` abre o Swagger e o "Authorize" com a chave executa `GET /me`.

- **E9, teste ponta a ponta real** (no diretório de scratchpad):
  1. Subir o servidor de teste com a flag: `WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL=1 ./run-test-server.sh`, rodando em background. O `set -a; . ./.env.test` do script preserva a variável já exportada.
  2. Receptor: um script Python com `http.server` na porta 8765, em `/hook`. Ele lê o segredo de uma variável de ambiente, verifica `t`/`v1` com `compare_digest` e a tolerância de 300 s, imprime `ASSINATURA OK <evento>` e grava o JSON num arquivo.
  3. Pela tela no navegador: criar a chave `teste-e2e`, gerar o segredo, definir a URL padrão `http://127.0.0.1:8765/hook` e clicar em "Enviar teste". O receptor deve mostrar `webhook.test` com OK.
  4. Gerar o áudio: `say -o teste.wav --data-format=LEI16@16000 "Olá, este é um teste da API do transcritor"`.
  5. Criar a transcrição: `curl -sS -H "Authorization: Bearer $KEY" -F file=@teste.wav -F model=tiny -F language=pt -F 'metadata={"pedido":"42"}' http://127.0.0.1:7870/api/v1/transcriptions`. Deve voltar 202 com o `id`.
  6. Fazer polling em `GET /api/v1/transcriptions/$ID` até `done`. Depois, `GET .../files/txt` deve conter "teste".
  7. O receptor deve mostrar `transcription.completed` com OK, `metadata.pedido=42` e os links. Baixar o link `txt` do payload com o bearer.
  8. Testes negativos: sem chave dá 401; `?api_key=` dá 400; chave revogada dá 401; webhook para `http://192.168.1.10/` dá 400; DELETE apaga e o GET seguinte dá 404.
  9. Desligar o servidor e o receptor, e rodar a suíte inteira.

## H. Riscos e decisões pendentes (com recomendação)

1. **Rota da tela, `/api` ou `/integracoes`.** Recomendo `/integracoes`, porque `/api` mistura a página com o namespace JSON/bearer. Tecnicamente `/api` funciona, mas fica confuso.
2. **O bearer vale nas rotas internas `/api/*`?** "Admin total" diz que sim. Recomendo aceitar, com a v1 documentada como a única estável, e bloquear `/api/auth/*` e `/api/integracoes/*` para o bearer.
3. **Um segredo de webhook global ou um por URL.** Recomendo um global, com rotação e 24 h de convivência.
4. **`cancelled` como `transcription.failed`** com `error.code="cancelled"`, ou um evento próprio. Recomendo usar `failed`, para manter os dois eventos pedidos.
5. **Visibilidade do que vem pela API.** Hoje nasce privado, como admin. Recomendo manter e talvez, no futuro, aceitar um parâmetro `visibility`.
6. **Swagger pela CDN.** Recomendo a CDN, com o guia local como alternativa offline. Se quiser zero CDN, vendorizar o swagger-ui em `static/vendor` (cerca de 1,5 MB).
7. **O Funnel pode ter limite de tamanho ou de tempo de upload** (não confirmado). Recomendo documentar o `from-url` para arquivos grandes e testar um upload de uns 500 MB via `.ts.net` antes de prometer os 4 GB.
8. **DNS rebinding no webhook**: há uma janela entre validar e conectar. É aceito, com o risco documentado. A alternativa (fixar o IP com um adapter) foge do escopo.
9. **Limites de rate (300/min) e de fila (50)**: recomendo esses números iniciais, configuráveis por variável de ambiente.
10. **O `api_jobs.json` cresce**: retenção de 90 dias e teto de 5.000, como em C.
11. **O `history.json` inteiro é lido a cada polling.** Funciona para poucos clientes. A documentação pede polling de 5 a 10 s e recomenda o webhook.

### Arquivos críticos para a implementação
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec/whisper-app.py (middleware 1514-1559, `_set_task` 1219, `_run_transcription` 1273, `_lifespan` 1369, `FastAPI(...)` 1397, `_PAGES`/`_NAV` 1400-1471, `_validate_media_url` 232, `api_transcribe` 2941, `_kickoff_url_transcription` 3858, `api_download` 3231, `api_delete` 3430, `_compress_update_catalogs` 5424)
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec/auth.py (modelo para `apikeys.py`: `_atomic_write_json` 0600, `compare_digest`, `login_locked_for`/`record_login_failure`)
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec/tests/test_paginas.py (`_EXTRAIDAS` linha 143, `_ABERTAS` 142) e /Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec/tests/test_auth_and_runner.py (fixtures `auth_iso`/`app_iso`, `_FAKE_RESULT`)
- /Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec/static/js/common.js (`PAGE_URLS` 68, `PAGE_INIT`, `esc` 1450, `showConfirm`) e /Users/jonathassilva/Projects/pessoal/whisper-transcritor-exec/templates/pages/assinaturas.html + static/js/pages/assinaturas.js (padrão de página)
- Novos: apikeys.py, webhooks.py, templates/pages/integracoes.html, templates/partials/integracoes_docs.html, static/js/pages/integracoes.js, tests/_asgi.py, tests/test_apikeys.py, tests/test_api_auth.py, tests/test_api_v1.py, tests/test_webhooks.py
