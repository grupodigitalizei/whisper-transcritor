# Detalhe dos achados (gravidade média ou alta)

## SSRF via HTTP redirect in URL-ingestion routes: _validate_media_url only checks the initial URL, yt-dlp follows 3xx to internal hosts
`ssrf-redirect-no-revalidation-media-url-ytdlp` — high

The anti-SSRF guard _checar_url_publica (called through _validate_media_url) checks only the URL the user submits. yt-dlp then follows HTTP redirects to any destination, and nothing re-checks the redirect target. Any authenticated session can use this, including the lower-trust shared-password team role `public`. That user submits a public URL they control, and it answers with a 302 to a loopback or internal address. The server then sends a GET to the internal service and saves the response body in UPLOAD_DIR as a Media Library item. In the plain case the saved item gets the private visibility default, because the filename changes extension (.mp4 to .json) and no longer matches the visibility recorded at kickoff. The team user can then only see whether the fetch succeeded (task status), which is a blind SSRF. An admin can read the body. If the redirect Location carries a fragment ending in `.mp4` (for example `http://127.0.0.1:<port>/admin/secret.json#.mp4`), yt-dlp keeps the .mp4 filename. The item stays public, the team user downloads the internal response body through /api/download-media, and the result is a full-read SSRF.

### Trilha
1. **entrypoint** `whisper-app.py:5150` (POST /api/yt-download-only (sibling routes: /api/transcribe-url, /api/transcribe-batch, /api/download-advanced)): A team (`public` role) session submits a form field `url`. The admin-only middleware gates only /api/social/, /api/admin/ia, /api/v1/ and /api/integracoes/, so this route is reachable by the team role.
2. **propagation** `whisper-app.py:5162` (api_yt_download_only -> _validate_media_url -> _checar_url_publica (278)): Only the submitted URL is checked (scheme, then literal IP or DNS resolution of its host). An attacker-controlled public host passes. A direct internal URL is correctly rejected with 400.
3. **propagation** `whisper-app.py:395` (_build_ydl_opts): Builds the yt-dlp options with no redirect restriction, no egress proxy and no per-hop or per-connection IP check.
4. **sink** `whisper-app.py:5012` (_run_download_only -> _ydl_download_with_fallback (535) -> yt-dlp): yt-dlp follows the 302 to the internal loopback service, downloads its body into UPLOAD_DIR and records it through _save_media (5042). The team user can download it through /api/download-media when the final filename keeps the kickoff extension.

### Evidências
- `whisper-app.py:278` — _checar_url_publica checks one URL and its host's DNS. It cannot re-check redirect targets or the IP actually connected to.
- `whisper-app.py:4567` — The image fetcher re-checks r.url after a redirect, so the missing check on the yt-dlp path is an inconsistency, not a design choice.
- `whisper-app.py:4814` — _detectar_tipo_de_midia calls requests.head (and requests.get at 4820) with allow_redirects=True and does not re-check the followed location.
- `whisper-app.py:1822` — Cookie sessions are restricted to admin only for _COOKIE_ADMIN_ONLY_PREFIXES (/api/v1/, /api/integracoes/; line 1697) and the /api/social/ and /api/admin/ia checks just above. The yt-dlp ingestion routes are not covered.
- `whisper-app.py:237` — _require_file_access returns 404 to non-admin users for private items. That is why the plain-redirect case (the extension changes to .json and the item defaults to private, see _pending_visibility at 180) is blind for the team user, while the fragment `.mp4` variant keeps the item public and readable.
- `agents/v3-06b/artifacts/evidence-redirect-verify.txt:1` — Bounded sandbox run. The direct internal URL gets 400. The plain redirect causes 3 internal hits; the item is saved as private .json, the team download returns 404 and the admin download returns 200 with the secret. The redirect with `#.mp4` causes 3 internal hits, the item is saved as public .mp4 and the team GET /api/download-media returns 200 with the internal secret body.

### Reprodução local
- Perspectiva: A team (`public` role) user who wants to read responses from internal-only HTTP services reachable from the server host.
- Entrada: `POST /api/yt-download-only (cookie wt_session=<public-role session>, Origin same-site) body: url=http://attacker.example/clip.mp4&media_type=video&quality=best`
- Entrada: `attacker.example responds: HTTP/1.1 302 Found, Location: http://127.0.0.1:<internal-port>/admin/secret.json#.mp4`
- Entrada: `GET /api/download-media/<task-prefix>_download.mp4 (same team cookie)`
- Load whisper-app.py in-process with all data globals pointed at scratch. Start a loopback 'internal' HTTP service on 127.0.0.1 that returns a secret JSON body. Start a stand-in 'attacker' server on [::1] that answers with a 302 to the internal service, and patch _ip_interno so only '::1' counts as public. The real guard still treats 127.0.0.1 as internal.
- As a control, POST the direct internal URL to /api/yt-download-only with a team session. Expect 400.
- POST the attacker URL with a team session and poll the task until status is done.
- With the team session, list /api/media-history and GET /api/download-media/<filename>. Compare a plain Location with a Location ending in `#.mp4`.

**Observado:** The direct internal URL was rejected with 400. Both redirect variants were accepted (200), the server followed the 302 and hit the internal loopback service 3 times, and the task finished with status done. Plain variant: the file was saved as <id>_download.json with private visibility, the team download returned 404 and the admin download returned the secret (blind SSRF for the team role). Fragment variant (`#.mp4`): the file was saved as <id>_download.mp4 with public visibility, it appeared in the team's media-history, and the team GET /api/download-media returned 200 with the internal service's secret body. See agents/v3-06b/artifacts/evidence-redirect-verify.txt.

**Invariante:** Every network destination contacted for a user-supplied URL must satisfy _checar_url_publica, including each redirect hop and the IP actually connected to. The server must never reach localhost, link-local, private or reserved addresses on behalf of a non-admin user.

### Condições
- (authorization_role) Needs any authenticated session, including the lower-trust shared-password team role `public`.
- (third_party_dependency) The attacker controls a public HTTP server that answers with a 302 to an internal or loopback URL. For full read by the team role, the Location carries a fragment ending in a media extension that matches the kickoff filename (for example `#.mp4`).
- (network_routing) Impact depends on which internal or loopback HTTP services exist on the host or its network and answer unauthenticated GETs. The request is a plain GET with yt-dlp's default headers. When published through Tailscale Funnel, the app grants no IP-based trust.

### Correção
Check every network destination, not only the submitted URL. For the yt-dlp paths, either (a) route the traffic through an egress proxy or connection factory that runs _ip_interno on each IP actually connected to and rejects internal hops, or (b) handle redirects in the app: resolve and pin the validated IP, disable automatic redirects, and run _checar_url_publica on each Location before continuing. Apply the same per-hop check to _detectar_tipo_de_midia (4814/4820) and to the sibling fetchers (gdrive.py, download_engine.py, social/medialink.py, carousel/images.py, carousel/source.py, videos/pipeline.py). Also check yt-dlp's final info['webpage_url'] / requested URL before saving, and refuse to save the file if any hop was internal.

`whisper-app.py`:
```
# Wrap yt-dlp/requests egress so every redirect Location and every resolved
# connect address passes _checar_url_publica/_ip_interno (e.g. a local
# filtering proxy set via ydl_opts['proxy'], or a custom requests adapter that
# re-validates on each hop and pins the validated IP), instead of relying on a
# one-time _validate_media_url(url) before yt-dlp follows redirects freely.
```

## Stored XSS: a team user's uploaded HTML runs with the admin session via /api/storage/uploads/arquivo
`whisper-app.py:api_storage_arquivo:inline-guessed-mime` — high

A team (public role) user can upload a file with any extension through POST /api/transcribe. The bytes are written to UPLOAD_DIR before transcription starts. When transcription fails (for example, the file is not media), the error path in _run_transcription does not delete the file. The response gives the uploader the stored filename ('<8 hex>_<original name>'). The admin-only preview route GET /api/storage/{cat_id}/arquivo/{item_id} accepts the 'uploads' category and returns FileResponse(path) with no media_type. Starlette guesses 'text/html; charset=utf-8' from the .html extension and serves the file inline, with no Content-Disposition, no X-Content-Type-Options and no CSP. The session cookie is SameSite=Lax, so a logged-in admin who follows a link to that URL sends the cookie. The attacker's script then runs on the app origin with the admin session. It can read admin-only endpoints, and its same-origin requests pass the Origin/Referer CSRF check.

### Trilha
1. **entrypoint** `whisper-app.py:3235` (api_transcribe): POST /api/transcribe is reachable by the team (public) role, which logs in with the shared password. Only the model and task fields are validated (_validate_transcribe_params). The file extension and content are not checked.
2. **propagation** `whisper-app.py:3256` (api_transcribe): The disk name is '<task_id[:8]>_<safe_stem>'. safe_stem (line 3254) replaces only separators and control characters, so the .html extension is kept. The filename is returned to the uploader at line 3301.
3. **propagation** `whisper-app.py:3269` (api_transcribe): The bytes are written to UPLOAD_DIR before the transcription thread starts. The except branch in _run_transcription only records the error status and does not remove the file.
4. **propagation** `storage.py:379` (caminho_de): Resolves CATEGORIAS['uploads']['pasta'] (= UPLOAD_DIR) plus basename(item_id). It only checks containment and that the path is a regular file. There is no type check.
5. **sink** `whisper-app.py:6096` (api_storage_arquivo): FileResponse with no media_type, filename or headers. Starlette guesses text/html and serves the file inline with no CSP or nosniff.

### Evidências
- `whisper-app.py:6096` — FileResponse(storage.caminho_de(cat_id, item_id)) has no media_type, filename or headers. In contrast, the /stream route at line 6088-6089 uses _MIME_POR_EXT with an octet-stream fallback.
- `whisper-app.py:3254` — Upload sanitization only replaces [/\\\x00-\x1f]; any extension, including .html, is kept.
- `whisper-app.py:220` — _visibility_for_new: uploads by a non-admin are created public. The upload route returns {task_id, filename} to the uploader.
- `whisper-app.py:1789` — The cookie-flow CSRF guard only checks POST/PUT/PATCH/DELETE and accepts its own Host. A top-level GET from a link is allowed, and same-origin script requests pass.
- `whisper-app.py:1879` — The session cookie is set with samesite='lax', so it is sent on a top-level GET navigation.
- `storage.py:90` — The 'uploads' storage category points to UPLOAD_DIR, so the arquivo route can serve team-uploaded files.
- `agents/v3-12/artifacts/evidence-v312.txt:1` — Independent sandbox reproduction (described in the execution section of this record).

### Reprodução local
- Perspectiva: A team-role (shared password) user who wants to act with the admin session.
- Entrada: `multipart field file, filename='note.html', content: <!doctype html><title>x</title><script>document.title='V312_JS origin='+location.origin;fetch('/api/storage').then(r=>{document.title+=' storage_status='+r.status})</script>`
- Inside sbrun.py (no external network, scratch-only writes), load whisper-app.py with importlib, with an empty stub 'whisper' module so the real _run_transcription fails at load_model. Point every data global, the auth, apikeys and webhooks files, and the storage category folders (uploads = scratch UPLOAD_DIR) to scratch.
- As the public role, POST /api/transcribe with the HTML file and an Origin header for the same host. Record the returned filename. Wait for the real transcription thread to reach the 'error' state, then check that the file is still on disk.
- GET /api/storage/uploads/arquivo/<filename> as anonymous (expect 401), as public (expect 403) and as admin. Record Content-Type, Content-Disposition, X-Content-Type-Options and CSP.
- Serve the app on 127.0.0.1 on a random port, with the admin cookie injected as a browser sends it on a Lax top-level GET. Open the URL with the local chrome-headless-shell using --dump-dom.

**Observado:** Public upload returned 200 with filename 'bf62c950_note.html'. The history status became 'error' ("module 'whisper' has no attribute 'load_model'") and the file was still on disk. Anonymous GET returned 401 and public GET returned 403. Admin GET returned 200 with content-type 'text/html; charset=utf-8', no content-disposition, no x-content-type-options and no content-security-policy. In headless Chromium the DOM title became 'V312_JS origin=http://127.0.0.1:57481 storage_status=200': the script ran on the app origin and read the admin-only /api/storage endpoint with the admin session.

**Invariante:** Files written by team users or third parties must never be rendered as active content on the app origin. The preview route should only serve allowlisted image/CSV types with explicit, non-executable MIME types, and serve everything else as an octet-stream attachment with nosniff and a sandbox CSP.

### Condições
- (authentication_level) The attacker has a team (public role) session, which uses the shared team password.
- (user_interaction) A logged-in admin opens the crafted /api/storage/uploads/arquivo/<filename> URL, for example from a link the team user sends. The admin UI does not link uploads to this route on its own (it uses /stream and /download-media).
- (data_state) The uploaded file is still in UPLOAD_DIR. It stays there after a failed transcription, and also after a successful one, unless someone deletes it.

### Correção
Serve the preview route only for allowlisted extensions, with explicit image or CSV MIME types. Serve everything else as an application/octet-stream attachment. Always add X-Content-Type-Options: nosniff and Content-Security-Policy: sandbox. Optionally refuse the 'uploads' category on this route, since /stream and /download-media already handle it.

`whisper-app.py`:
```
_PREVIEW_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif", ".csv": "text/csv; charset=utf-8"}

@app.get("/api/storage/{cat_id}/arquivo/{item_id}")
async def api_storage_arquivo(request: Request, cat_id: str, item_id: str):
    _require_admin(request)
    try:
        caminho = storage.caminho_de(cat_id, item_id)
    except KeyError:
        raise HTTPException(404, "Categoria desconhecida")
    except FileNotFoundError:
        raise HTTPException(404, "Item não encontrado")
    hdrs = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}
    mime = _PREVIEW_MIME.get(os.path.splitext(caminho)[1].lower())
    if mime:
        return FileResponse(caminho, media_type=mime, headers=hdrs)
    return FileResponse(caminho, media_type="application/octet-stream", filename=os.path.basename(caminho), headers=hdrs)
```

## Comment-collection Node script inserts the dataset row URL without JS encoding
`social/comments.py:_capture:unencoded-target-url-in-node-template` — medium

social/comments.py _capture() builds the ego-browser Node script by replacing the single-quoted placeholder '__TARGET_URL__' with row['url'] using plain str.replace, with no encoding. For datasets built from yt-dlp (social/medialink.probe via /api/social/collect with a public http(s) URL for tiktok/youtube/facebook), row['url'] is info['webpage_url'] or info['url'], copied unchanged from extractor output. A third-party server can set that value: when the admin collects a URL on that server, it answers with an HTTP redirect to a path that contains a single quote. yt-dlp follows the redirect, and the HTML5MediaEmbed/generic extractor reports the redirect target, quote included, as webpage_url. When the admin later selects that row for comment collection, _collect_one first tries the Instagram API path. That fails because _ig_pk finds no valid shortcode, so it falls back to _capture(row['url']). The quote closes the JS string literal, and the attacker's text becomes top-level statements in the script piped to `ego-browser nodejs`. That script runs with the owner's logged-in browser session. The sibling template in social/intercept.py encodes the same placeholder with json.dumps.

### Trilha
1. **entrypoint** `whisper-app.py:2694` (api_social_comments): Admin-only POST /api/social/comments (middleware closes /api/social/* to non-admin roles) selects dataset rows by code and starts comment collection in the background
2. **propagation** `social/medialink.py:58` (_row): Row url is set from yt-dlp webpage_url/url with no validation. A dataset created via /api/social/collect -> medialink.probe on an attacker-hosted public URL stores the redirect target, quote included
3. **propagation** `social/comments.py:576` (_collect_one): Rows whose platform is not in COMMENT_PATTERNS map to 'instagram'. _capture_ig_api raises because _ig_pk finds no valid shortcode, so execution falls back to _capture(row['url'], ...)
4. **sink** `social/comments.py:363` (_capture): URL is substituted raw into the single-quoted JS literal const TARGET_URL = '__TARGET_URL__', and the script is passed to _run_ego (ego-browser nodejs stdin)

### Evidências
- `social/comments.py:36` — const TARGET_URL = '__TARGET_URL__' is a single-quoted placeholder in NODE_TEMPLATE
- `social/comments.py:363` — .replace("__TARGET_URL__", url) inserts the URL with no encoding
- `social/intercept.py:221` — The sibling template encodes the same placeholder with json.dumps(url)
- `social/intercept.py:162` — _run_ego pipes the script to `ego-browser nodejs` via stdin
- `agents/v3-04/artifacts/evidence-comments-url-injection.txt:1` — Sandboxed run: a loopback fixture 302-redirects to /page';globalThis.__INJECTED__=1;// and medialink.probe returns a row with that url (platform HTML5MediaEmbed). _collect_one logs the IG API fallback and builds const TARGET_URL = 'http://127.0.0.1:PORT/page';globalThis.__INJECTED__=1;//'. node --check passes (rc=0); a control that turns the injected tail into a syntax error fails (rc=1), which proves the tail is parsed as code. The script was never executed.

### Reprodução local
- Perspectiva: Operator of a public web server whose URL an admin is persuaded to collect in the Social module
- Entrada: `HTTP 302 Location: /page';globalThis.__INJECTED__=1;//`
- Entrada: `Resulting generated line: const TARGET_URL   = 'http://HOST/page';globalThis.__INJECTED__=1;//'`
- Host a page that 302-redirects /start to /page';globalThis.__INJECTED__=1;// and serves HTML with a <video src> at that path
- As admin, POST /api/social/collect with platform=youtube and username=https://attacker.example/start (the public URL passes _validate_media_url)
- As admin, POST /api/social/comments with that ds_id and codes=[the row's code]
- Locally reproduced without the HTTP layer: medialink.probe on a loopback fixture, then social.comments._collect_one with ego_available and _run_ego stubbed to capture the script, then node --check on the captured script (parse only)

**Observado:** The probe row url was http://127.0.0.1:PORT/page';globalThis.__INJECTED__=1;//. _collect_one fell back from the IG API to _capture and built a script whose TARGET_URL literal ends at the injected quote, followed by the attacker statement globalThis.__INJECTED__=1. node --check accepted the script, and the syntax-error control was rejected. The script was not executed in ego-browser, so runtime effects in that environment were not observed.

**Invariante:** The target URL should be inserted into the Node template as a fully escaped JS string literal (json.dumps(url) replacing the whole quoted placeholder, as intercept.py does). Ideally it should also be restricted to an http(s) URL that passes urlparse validation, so data from a dataset row can never change the structure of the generated script.

### Condições
- (authentication_level) Requires an authenticated admin (or admin-mapped API key) to run both the collect and comments actions. The attacker only controls a public web server.
- (user_interaction) The admin must collect a profile/URL hosted on, or redirecting through, an attacker-controlled public server with platform tiktok/youtube/facebook, then select that row for comment collection
- (environmental_dependency) ego-browser must be installed for /api/social/comments to proceed. The generated script runs in the ego-browser nodejs runtime with the owner's logged-in browser session
- (third_party_dependency) Relies on yt-dlp (2026.8.19 in venv) following redirects and reporting the redirect target, unescaped, as webpage_url (observed for the HTML5MediaEmbed/generic path)

### Correção
Encode the value as a JS literal and replace the whole quoted placeholder, matching intercept.py. Also validate row URLs (http/https only, no control characters) before collection.

`social/comments.py`:
```
NODE_TEMPLATE: const TARGET_URL   = __TARGET_URL__
...
script = (NODE_TEMPLATE
          .replace("__TARGET_URL__", json.dumps(url))
          ...)
# and reject urls whose urlparse scheme is not http/https before _capture
```

## API key bypasses the carousel/AI-config bearer ban through /api/storage/carousels (list, read, delete)
`storage.py:CATEGORIAS:carousels:bearer-forbidden-prefix-parallel-delete` — medium

API keys are deliberately blocked from /api/carousel*, /api/carousel-identities and /api/admin/ia, and a test asserts that block. /api/storage/* is not on the blocklist. Its 'carousels' category points at the carousel base directory, which holds every carousel folder (team-owned and admin-owned), the AI configuration folder _config/ (ai.json, which contains the encrypted provider keys, plus the history file) and _identities.json. A bearer key holder can list all of these entries. It can read _identities.json through /api/storage/carousels/arquivo/, and it can rmtree or remove any of them through /api/storage/carousels/delete. That deletes every user's carousels and wipes the operator's AI configuration and identities, all of which the key is meant to be shut out of.

### Trilha
1. **entrypoint** `whisper-app.py:6103` (api_storage_delete): POST /api/storage/{cat_id}/delete with cat_id=carousels and newline-separated ids, called with Authorization: Bearer <api key>
2. **propagation** `whisper-app.py:1770` (_auth_and_csrf_guard): A valid bearer is refused only for _BEARER_FORBIDDEN_PREFIXES, which leaves out /api/storage. The request goes on with role=admin (line 1776), so _require_admin passes.
3. **propagation** `storage.py:120` (CATEGORIAS['carousels']): The carousels category folder is CAROUSELS_DIR, the same base directory as carousel_store, aiconfig (_config/ai.json) and identities (_identities.json)
4. **sink** `storage.py:236` (apagar): shutil.rmtree / os.remove of each named entry. The only check is that the path stays inside the category folder; there is no owner or entry-type check.

### Evidências
- `whisper-app.py:1694` — The bearer blocklist forbids /api/admin/ia and /api/carousel (comment: also covers -share and -identities) but not /api/storage
- `tests/test_car_v2_http.py:338` — The test asserts that an API key gets 403 on carousel, identities and AI-config routes, which states the intended policy
- `carousel/aiconfig.py:203` — config_path() = <carousel base>/_config/ai.json. A bearer can delete it by passing id '_config'. The hunter's claim that ai.json sits directly in the base dir was wrong.
- `carousel/identities.py:34` — _identities.json lives directly in the carousel base dir
- `storage.py:379` — caminho_de serves any top-level file in the category, so a bearer can also read _identities.json through /api/storage/carousels/arquivo/
- `agents/v3-08/artifacts/evidence-v308-storage-bearer.txt:1` — Independent sandboxed reproduction with fixtures created by the real carousel_store.create, aiconfig.save and identities.ensure_default

### Reprodução local
- Perspectiva: Holder of an integration API key, which the app explicitly excludes from carousels, identities and AI settings
- Entrada: `GET /api/storage/carousels with Authorization: Bearer <key>`
- Entrada: `GET /api/storage/carousels/arquivo/_identities.json with Authorization: Bearer <key>`
- Entrada: `POST /api/storage/carousels/delete multipart ids=<team cid>\n<admin cid>\n_config\n_identities.json with Authorization: Bearer <key>`
- Load whisper-app in-process with a stubbed whisper module, point every data global, storage category folder, carousel_store base dir and auth/apikeys file at a scratch fixture dir, and strip provider keys from the environment.
- Create one public-owned and one admin-owned carousel with carousel_store.create. Write the AI config with aiconfig.save({}) and the identities with identities.ensure_default('public'). Create an API key with apikeys.create_key.
- Using tests/_asgi.chamar with the bearer header, confirm a 403 on /api/carousel, /api/admin/ia and /api/carousel-identities. Then call the storage list, arquivo and delete routes above, and list the carousel dir.

**Observado:** Bearer GET /api/carousel, /api/admin/ia and /api/carousel-identities all returned 403. Bearer GET /api/storage/carousels returned 200 listing _config, _identities.json, both carousel ids and _usage. GET arquivo/_identities.json returned 200 with the identities JSON. POST delete returned 200 {apagados:4}. Afterwards the carousel dir held only _usage, and _config/ai.json no longer existed.

**Invariante:** An API key cannot read or modify carousels, carousel identities or the AI configuration through any route. This intent is stated by the bearer blocklist comment and by test_chave_de_api_v1_nao_mexe_em_carrosseis_nem_nas_configuracoes (tests/test_car_v2_http.py:338).

### Condições
- (authentication_level) The attacker holds a valid, unrevoked API key (wt_live_*), for example a third-party integration key or a leaked one
- (data_state) Carousels, AI config or identities exist on disk

### Correção
Add /api/storage to _BEARER_FORBIDDEN_PREFIXES, since storage management is browser-admin UI. If that is too broad, refuse bearer requests (request.state.api_key_id set) in the storage routes, at least for the carousels category. Also limit the carousels category to real carousel ids (carousel.schema.valid_cid) in listar_itens, caminho_de and apagar, so _config, _identities.json and _usage can never be listed, served or deleted from that screen. Add a regression test that a bearer gets 403 on /api/storage/carousels and /api/storage/carousels/delete.

`whisper-app.py`:
```
_BEARER_FORBIDDEN_PREFIXES = ("/api/auth/", "/api/integracoes/", "/api/admin/ia",
                              "/api/carousel",   # cobre também -share e -identities
                              "/api/videos-salvos", "/api/storage")
```

## Unpinned ffmpeg demuxer lets a team upload's transcript read a sibling admin-private file in UPLOAD_DIR
`whisper-app.py:_transcribe_one:unpinned-demuxer-upload-decode` — medium

A team-role user (shared password) can POST arbitrary bytes to /api/transcribe; they are saved to UPLOAD_DIR/<id8>_<name> with no content or extension check. A worker calls _transcribe_one -> model.transcribe(path) -> whisper load_audio, which runs ffmpeg with -i <path> and no format pin. A tiny ffconcat text upload referencing a sibling filename makes ffmpeg 9.0.1 auto-select the concat demuxer, resolve that name inside UPLOAD_DIR, and decode it. The transcript is attributed to the team user's own upload (public by default), so the team user reads a transcript of admin-private media. Sandbox run confirmed: with the exact load_audio argv and via the venv's real whisper.audio.load_audio, the PCM decoded from the upload is byte-identical to the dummy 'private' sibling and differs from an unrelated sibling. _media_utilizavel's ffprobe returns rc=0/'audio' on the same file. Requires knowing the target's on-disk name (random 8-hex prefix + display name).

### Trilha
1. **entrypoint** `whisper-app.py:3236` (api_transcribe): Team-role upload streamed verbatim to UPLOAD_DIR/<id8>_<safe_stem>; no content-type or extension check (visibility defaults to public for non-admin via _visibility_for_new).
2. **propagation** `whisper-app.py:1381` (_run_transcription): Background worker calls _transcribe_one(file_path, ...) on the saved upload path.
3. **sink** `whisper-app.py:852` (_transcribe_one): model.transcribe(path) -> whisper/audio.py load_audio runs ffmpeg -i <path> with no -f/format pin, so the concat demuxer is auto-selected and decodes a sibling file; transcript returned to the uploader.

### Evidências
- `whisper-app.py:3266` — upload_path = os.path.join(UPLOAD_DIR, filename): raw bytes written into the same dir as admin-private media, no content validation.
- `whisper-app.py:221` — _visibility_for_new returns VIS_PUBLIC for non-admin, so a team upload's transcript is readable by the team role.
- `venv/lib/python3.12/site-packages/whisper/audio.py:45` — load_audio cmd = ffmpeg -nostdin -threads 0 -i <file> -f s16le -ac 1 -acodec pcm_s16le -ar 16000 - : no input -f and no -format_whitelist, so the input demuxer is auto-probed.
- `whisper-app.py:2420` — _media_utilizavel ffprobe argv has no -f/-format_whitelist; on the ffconcat upload it returns rc=0 and codec_type 'audio', so it does not block the concat demuxer (and api_transcribe does not call it at all).

### Reprodução local
- Perspectiva: Authenticated team-role user hitting /api/transcribe, reading their own resulting transcript.
- Entrada: `ffconcat version 1.0
file <id8>_<targetname>
`
- Learn the on-disk filename of an admin-private item in UPLOAD_DIR (the <id8>_<name> stem).
- Upload a small text file whose contents are an ffconcat v1.0 playlist referencing that filename, via POST /api/transcribe.
- Wait for the transcription job to finish and open the transcript the app returns for your upload.

**Observado:** In the sbrun.py sandbox, both the exact load_audio argv and the venv's whisper.audio.load_audio decoded the ffconcat-style upload into PCM byte-identical to the referenced dummy 'private' sibling (sha256 ac178588eade8129 == private; != unrelated sibling), and raw PCM sha256 matched (f142d9c8... upload == private). ffprobe on the same file returned rc=0 / 'audio'. Not run end-to-end through the HTTP route (ffmpeg-only + direct load_audio reproduction).

**Invariante:** A team upload should only ever yield a transcript of its own bytes; the decoder must not open other files in UPLOAD_DIR. ffmpeg/ffprobe should restrict input to real single-file audio/video container formats.

### Condições
- (authorization_role) Attacker holds the shared team ('public') password; its uploads are stored and their transcripts are visible to the team role.
- (data_state) An admin-private media file exists in UPLOAD_DIR and the attacker knows its on-disk filename (8-hex random prefix plus the display name it was uploaded/downloaded under).
- (environmental_dependency) ffmpeg build (9.0.1 here) enables the concat demuxer with default safe=1, which still accepts a plain relative filename resolved against the input file's directory.

### Correção
Pin the decoder input to real single-file container formats so the concat/playlist demuxers are unreachable. Since openai-whisper's load_audio argv is not configurable from the app, decode uploads yourself with an ffmpeg argv that passes -format_whitelist to a safe set and feed the resulting numpy array to model.transcribe (which accepts np.ndarray); add the same -format_whitelist to the _media_utilizavel ffprobe argv. A sandbox check confirmed -format_whitelist rejects the ffconcat input (rc!=0, 'Format not on whitelist') while a normal wav still decodes (rc=0).

`whisper-app.py`:
```
# Decode uploads ourselves with a pinned format whitelist, then hand the
# ndarray to Whisper (model.transcribe accepts np.ndarray), so the concat/
# playlist demuxers can never be auto-selected on user-controlled bytes.
import numpy as np, subprocess
_WL = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpegts,mp3,wav,ogg,oga,flac,aac,m4b"

def _load_audio_safe(path, sr=16000):
    out = subprocess.run(
        [shutil.which("ffmpeg"), "-nostdin", "-threads", "0",
         "-format_whitelist", _WL, "-i", path,
         "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le", "-ar", str(sr), "-"],
        capture_output=True, check=True).stdout
    return np.frombuffer(out, np.int16).astype(np.float32) / 32768.0

def _transcribe_one(path, model, language, task_type):
    lang = None if language == "auto" else language
    result = model.transcribe(_load_audio_safe(path), language=lang,
                              task=task_type, verbose=False)
    ...

# and in _media_utilizavel, pin ffprobe too:
#   [ffprobe, "-v", "error", "-format_whitelist", _WL,
#    "-show_entries", "stream=codec_type", "-of", "default=nw=1:nk=1", path]
```

## Batch transcription has a per-request item cap but no aggregate bound on pending work
`whisper-app.py:api_transcribe_batch:no-aggregate-pending-cap` — medium

Each /api/transcribe-batch request from a team (public role) session or any API key can create up to 150 tasks. Each task gets history.json and media.json entries and its own daemon thread, which parks on _download_sem (3 by default) and later on _transcribe_sem (1 by default). Nothing limits open tasks per role or globally, so repeated requests rebuild the many-parked-threads self-DoS that the _BATCH_MAX_ITEMS comment says the cap prevents. The admin's own URL jobs share those semaphores and queue behind the team's backlog. The API-key create budget (CREATE_PER_MIN) and _v1_queue_check do not apply to this route. /api/retry-batch has no length cap either, but it only re-queues existing, non-active items the caller can access.

### Trilha
1. **entrypoint** `whisper-app.py:4284` (api_transcribe_batch): POST /api/transcribe-batch, reachable by a team (public role) cookie session or any API-key bearer; the auth middleware applies no role restriction or create-rate limit to this path
2. **propagation** `whisper-app.py:4321` (api_transcribe_batch): Only the current request is truncated to 150 URLs; no count of already-open tasks is consulted
3. **propagation** `whisper-app.py:4152` (_kickoff_url_transcription): Each URL unconditionally gets a task in _tasks plus history.json and media.json entries
4. **sink** `whisper-app.py:4251` (_kickoff_url_transcription): One daemon thread per item, parked on the shared _download_sem and then _transcribe_sem

### Evidências
- `whisper-app.py:1305` — _BATCH_MAX_ITEMS = 150; the comment above the truncation cites the 2000-parked-thread self-DoS that the cap was meant to stop
- `whisper-app.py:1281` — _MAX_TERMINAL_TASKS = 300 prunes only done/error/cancelled tasks; active tasks are never bounded
- `whisper-app.py:663` — _download_sem is one process-wide semaphore (default download_concurrent=3 at line 589), shared by every role's jobs
- `whisper-app.py:1721` — _eh_criacao does not count /api/transcribe-batch as creation, so an API key's CREATE_PER_MIN bucket does not apply
- `whisper-app.py:4463` — retry-batch has no length cap on the filename list; each item must pass _require_file_access and must not be active
- `agents/v3-13/artifacts/evidence-batch-aggregate-v313.txt:1` — Independent sandboxed reproduction: 2 team batches gave 300 threads, 300 non-terminal tasks and 300 history entries with no 429; the admin's later URL started download at position 202 of 301

### Reprodução local
- Perspectiva: Team (public role) cookie session
- Entrada: `POST /api/transcribe-batch urls=<150 distinct https URLs>, sent twice`
- Entrada: `Then, as admin: POST /api/transcribe-url url=https://media.example/ADMIN.mp4`
- In-process ASGI harness (tests/_asgi.py chamar) inside sbrun.py, with all data globals pointed at scratch dirs, _validate_media_url set to identity (no DNS in the sandbox), and _ydl_download_with_fallback mocked to block on an event and then raise
- Send 2 team batch requests of 150 URLs each, then count new threads, non-terminal tasks and history entries
- Submit one admin URL, release the gate, and record the order in which downloads entered the mocked downloader

**Observado:** Both team batches returned HTTP 200 with submitted=150 and truncated=False. That created 300 new threads, 300 non-terminal tasks and 300 history.json entries, with 3 in download at once. The admin's URL then did not start downloading until position 202 of 301, so it waited behind about 200 team items. No request was rejected. Not reproduced: EMFILE (the hunter's 256-fd claim) and growth beyond 300 tasks.

**Invariante:** Before kickoff, a per-role or global bound on open (queued/processing) tasks should reject new batch, URL or retry work with 429 once it is reached. That keeps any one principal from monopolising the shared download and transcription queues.

### Condições
- (authentication_level) Team (public role) session from the shared team password, or any valid API key
- (third_party_dependency) Long-lasting occupation of the semaphores in production depends on yt-dlp downloads of reachable media taking real time; the reproduction mocked the downloader

### Correção
Count non-terminal tasks per role (or keep a global open-work counter) under _tasks_lock before kickoff in transcribe-batch, transcribe-url, retry/retry-batch and download-only. Reject with 429 above a threshold (e.g. 150 open per role). Cap the retry-batch list length. Add /api/transcribe-batch to _eh_criacao, or apply _v1_queue_check to bearer callers. Add a regression test where a second full batch from the same role returns 429.

