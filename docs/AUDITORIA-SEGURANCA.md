# Relatório de auditoria de segurança — whisper-transcritor

## Escopo e execução
- Perfil: **standard**, escopo: repositório inteiro. Fonte: commit `a8de709` (árvore limpa).
- Execução: somente código-fonte e testes locais em sandbox (`sandbox-exec`: sem rede externa, escrita só na pasta de rascunho do agente, limites de CPU/memória/processos/tempo). Nenhum teste contra o app em produção (:7860), serviços externos ou APIs pagas.
- Rodadas anteriores: nenhuma (primeira auditoria).
- Orçamento: 56 invocações de agente planejadas, 53 usadas (4 reconhecimento, 15 caçadores em 3 ondas, 4 críticos de cobertura incluindo o final, 16 verificadores da fase 3, 15 da fase 5 — 1 da fase 3 e 1 da fase 5 refeitos por resposta malformada).
- Desvios registrados: instruções dos caçadores entregues em arquivo (texto literal da skill); fase 3 iniciada em paralelo à onda 3 (raízes distintas).
- Nada adiado nem fora de escopo. O crítico final não encontrou lacunas.

## Postura geral
A base tem controles bons e consistentes no núcleo (visibilidade por item, dono por papel em carrosséis e vídeos, CSRF por Origin, chaves/segredos bem gerados e cifrados, webhooks sem SSRF). Os problemas reais estão nas bordas: arquivos enviados que o servidor serve ou decodifica sem fixar o tipo (XSS armazenado e leitura de mídia privada via FFmpeg), redirecionamentos não revalidados (SSRF), a lista de bloqueio de chaves de API que não cobre rotas paralelas, e limites de uso que dá para contornar.

## Achados confirmados

| Gravidade | Título | Fronteira | Resultado observado |
|---|---|---|---|
| high | SSRF via HTTP redirect in URL-ingestion routes: _validate_media_url only checks the initial URL, yt-dlp follows 3xx to internal hosts | Needs any authenticated session, including the lower-trust shared-pass | The direct internal URL was rejected with 400. Both redirect variants were accepted (200), the server followed the 302 and hit the internal … |
| high | Stored XSS: a team user's uploaded HTML runs with the admin session via /api/storage/uploads/arquivo | The attacker has a team (public role) session, which uses the shared t | Public upload returned 200 with filename 'bf62c950_note.html'. The history status became 'error' ("module 'whisper' has no attribute 'load_m… |
| medium | Comment-collection Node script inserts the dataset row URL without JS encoding | Requires an authenticated admin (or admin-mapped API key) to run both  | The probe row url was http://127.0.0.1:PORT/page';globalThis.__INJECTED__=1;//. _collect_one fell back from the IG API to _capture and built… |
| medium | API key bypasses the carousel/AI-config bearer ban through /api/storage/carousels (list, read, delete) | The attacker holds a valid, unrevoked API key (wt_live_*), for example | Bearer GET /api/carousel, /api/admin/ia and /api/carousel-identities all returned 403. Bearer GET /api/storage/carousels returned 200 listin… |
| medium | Unpinned ffmpeg demuxer lets a team upload's transcript read a sibling admin-private file in UPLOAD_DIR | Attacker holds the shared team ('public') password; its uploads are st | In the sbrun.py sandbox, both the exact load_audio argv and the venv's whisper.audio.load_audio decoded the ffconcat-style upload into PCM b… |
| medium | Batch transcription has a per-request item cap but no aggregate bound on pending work | Team (public role) session from the shared team password, or any valid | Both team batches returned HTTP 200 with submitted=150 and truncated=False. That created 300 new threads, 300 non-terminal tasks and 300 his… |
| low | Anonymous attacker can block all new logins (admin and team) with 10 requests every 5 minutes | None. The attacker is an anonymous client that can reach the app URL. | All 10 wrong passwords returned 401. The correct admin password, the correct public password, and the admin password with X-Forwarded-For ea… |
| low | Any successful login clears the global failure counter, so a holder of the team password gets unlimited admin-password guesses | Attacker knows the shared public/team password, as a current team memb | Interleaved: all 180 wrong guesses were evaluated (401), with no 429s and locked_for=0. Each team login returned 200 role=public, and the co… |
| low | Compression follows ffconcat references in team uploads and copies admin-private media into a team-readable file | The attacker holds a team-role ('public') session, which can upload th | The team's direct plan and download requests for the private file returned 404. The team's 1,230,051 B ffconcat upload was stored as public.… |
| low | Scraped profile username is used unsanitized as the Excel/CSV export path, so files are written outside EXPORT_DIR | Both /api/social/collect and /api/social/export are admin-only (team s | The job completed with ds_id '.._.._v305_escaped_2026-10-15_0222'; the stored profile.username was '../../v305_escaped'. api_social_export r… |
| low | Team-created folder named __proto__ pollutes Object.prototype and stops every layout page from loading | Any authenticated cookie session, including the team role that logs in | The public POST returned 200 {"ok":true,"path":"__proto__/x"}, and the same for constructor/y. Admin GET /api/folders returned [{"path":"__p… |
| low | An API key can delete the saved-video library and webhook config through /api/storage/sobras/delete, even though bearer keys are blocked from those features | Holder of any valid, unrevoked API key, for example a leaked integrati | videos-salvos 403 and integracoes/webhook 403. GET /api/storage 200 with sobras=['api_keys.json','webhooks.json','videos','api_jobs.json']. … |
| low | Team role can read the names and ids of the admin's private saved-video collections through its own video's markdown and bootstrap data | The attacker holds the shared team ('public') password or a valid team | Team bootstrap: own collections [], while video 1 has collections [1] and video 2 has []. Team GET /1 returns collections [1] and the markdo… |
| low | Saved-videos retry and reanalyze bypass the per-role processing cap | Any logged-in session. The team shared password (role 'public') is eno | The 4th add returned 429 and the add after the retries returned 429. Both retries and both reanalyzes returned 200. The processing count rea… |


### 1. [HIGH] SSRF via HTTP redirect in URL-ingestion routes: _validate_media_url only checks the initial URL, yt-dlp follows 3xx to internal hosts
`ssrf-redirect-no-revalidation-media-url-ytdlp`

**Local:** `whisper-app.py:5150`, `whisper-app.py:5162`, `whisper-app.py:395`, `whisper-app.py:5012`

**Quem ataca:** A team (`public` role) user who wants to read responses from internal-only HTTP services reachable from the server host.

**Causa:** Validation runs once, before the fetch, through _validate_media_url (whisper-app.py:5162 for /api/yt-download-only, and also 4269, 4335, 5269, 5310). The fetch itself is done by yt-dlp, with options from _build_ydl_opts (whisper-app.py:395) and the call through _ydl_download_with_fallback (whisper-app.py:535, called at 5012 and 4206). yt-dlp's generic extractor follows the 3xx response, and no code re-runs _checar_url_publica on the redirect target or on the IP it actually connects to. The image fetchers do re-check: _baixar_imagem calls _validate_media_url(r.url) at 4567, and 4686 does the same after a redirect. The yt-dlp path skips this check. _detectar_tipo_de_midia (4814) also sends requests.head/get with allow_redirects=True and does not re-check the target.

**Condições:** Needs any authenticated session, including the lower-trust shared-password team role `public`.; The attacker controls a public HTTP server that answers with a 302 to an internal or loopback URL. For full read by the team role, the Location carries a fragment ending in a media extension that matches the kickoff filename (for example `#.mp4`).; Impact depends on which internal or loopback HTTP services exist on the host or its network and answer unauthenticated GETs. The request is a plain GET with yt-dlp's default headers. When published through Tailscale Funnel, the app grants no IP-based trust.

**Reprodução local (limitada):** Load whisper-app.py in-process with all data globals pointed at scratch. Start a loopback 'internal' HTTP service on 127.0.0.1 that returns a secret JSON body. Start a stand-in 'attacker' server on [::1] that answers with a 302 to the internal service, and patch _ip_interno so only '::1' counts as public. The real guard still treats 127.0.0.1 as internal. As a control, POST the direct internal URL to /api/yt-download-only with a team session. Expect 400. POST the attacker URL with a team session and poll the task until status is done. With the team session, list /api/media-history and GET /api/download-media/<filename>. Compare a plain Location with a Location ending in `#.mp4`.

**Resultado:** The direct internal URL was rejected with 400. Both redirect variants were accepted (200), the server followed the 302 and hit the internal loopback service 3 times, and the task finished with status done. Plain variant: the file was saved as <id>_download.json with private visibility, the team download returned 404 and the admin download returned the secret (blind SSRF for the team role). Fragment variant (`#.mp4`): the file was saved as <id>_download.mp4 with public visibility, it appeared in the team's media-history, and the team GET /api/download-media returned 200 with the internal service's secret body. See agents/v3-06b/artifacts/evidence-redirect-verify.txt.

**Prioridade:** probabilidade medium (Requires an authenticated session, though the lowest team role is enough, plus an attacker-hosted redirect server. No other user interaction is needed, and the trick is easy to repeat once known.); impacto high (Gives the team role full-read GET access to internal or loopback HTTP services (demonstrated end to end with the `#.mp4` fragment variant), and blind reachability probing otherwise. The real impact depends on which unauthenticated internal services exist on the host, which this run did not check.).

**Correção mínima:** Check every network destination, not only the submitted URL. For the yt-dlp paths, either (a) route the traffic through an egress proxy or connection factory that runs _ip_interno on each IP actually connected to and rejects internal hops, or (b) handle redirects in the app: resolve and pin the validated IP, disable automatic redirects, and run _checar_url_publica on each Location before continuing. Apply the same per-hop check to _detectar_tipo_de_midia (4814/4820) and to the sibling fetchers (gdrive.py, download_engine.py, social/medialink.py, carousel/images.py, carousel/source.py, videos/pipeline.py). Also check yt-dlp's final info['webpage_url'] / requested URL before saving, and refuse to save the file if any hop was internal.

### 2. [HIGH] Stored XSS: a team user's uploaded HTML runs with the admin session via /api/storage/uploads/arquivo
`whisper-app.py:api_storage_arquivo:inline-guessed-mime`

**Local:** `whisper-app.py:3235`, `whisper-app.py:3256`, `whisper-app.py:3269`, `storage.py:379`, `whisper-app.py:6096`

**Quem ataca:** A team-role (shared password) user who wants to act with the admin session.

**Causa:** api_storage_arquivo (whisper-app.py:6096) returns FileResponse(storage.caminho_de(cat_id, item_id)) without an explicit content type, attachment disposition, nosniff header or sandbox CSP. storage.caminho_de only checks that the file stays inside the category folder and is a regular file. The route also serves the 'uploads' category, which lower-trust users can write with any extension. The /stream route right next to it already uses the _MIME_POR_EXT map with an application/octet-stream fallback.

**Condições:** The attacker has a team (public role) session, which uses the shared team password.; A logged-in admin opens the crafted /api/storage/uploads/arquivo/<filename> URL, for example from a link the team user sends. The admin UI does not link uploads to this route on its own (it uses /stream and /download-media).; The uploaded file is still in UPLOAD_DIR. It stays there after a failed transcription, and also after a successful one, unless someone deletes it.

**Reprodução local (limitada):** Inside sbrun.py (no external network, scratch-only writes), load whisper-app.py with importlib, with an empty stub 'whisper' module so the real _run_transcription fails at load_model. Point every data global, the auth, apikeys and webhooks files, and the storage category folders (uploads = scratch UPLOAD_DIR) to scratch. As the public role, POST /api/transcribe with the HTML file and an Origin header for the same host. Record the returned filename. Wait for the real transcription thread to reach the 'error' state, then check that the file is still on disk. GET /api/storage/uploads/arquivo/<filename> as anonymous (expect 401), as public (expect 403) and as admin. Record Content-Type, Content-Disposition, X-Content-Type-Options and CSP. Serve the app on 127.0.0.1 on a random port, with the admin cookie injected as a browser sends it on a Lax top-level GET. Open the URL with the local chrome-headless-shell using --dump-dom.

**Resultado:** Public upload returned 200 with filename 'bf62c950_note.html'. The history status became 'error' ("module 'whisper' has no attribute 'load_model'") and the file was still on disk. Anonymous GET returned 401 and public GET returned 403. Admin GET returned 200 with content-type 'text/html; charset=utf-8', no content-disposition, no x-content-type-options and no content-security-policy. In headless Chromium the DOM title became 'V312_JS origin=http://127.0.0.1:57481 storage_status=200': the script ran on the app origin and read the admin-only /api/storage endpoint with the admin session.

**Prioridade:** probabilidade medium (Needs only a team session, which uses a shared password, plus one admin click on a same-site link. The cookie is Lax and GET requests are not checked for CSRF. The admin UI never generates this URL for uploads, so social engineering is required.); impacto high (Script runs on the app origin with the admin session. It can read admin-only data (shown with /api/storage returning 200), including private transcriptions and media, and can send same-origin admin requests that pass the Origin check. This escalates a team user to admin.).

**Correção mínima:** Serve the preview route only for allowlisted extensions, with explicit image or CSV MIME types. Serve everything else as an application/octet-stream attachment. Always add X-Content-Type-Options: nosniff and Content-Security-Policy: sandbox. Optionally refuse the 'uploads' category on this route, since /stream and /download-media already handle it.

### 3. [MEDIUM] Comment-collection Node script inserts the dataset row URL without JS encoding
`social/comments.py:_capture:unencoded-target-url-in-node-template`

**Local:** `whisper-app.py:2694`, `social/medialink.py:58`, `social/comments.py:576`, `social/comments.py:363`

**Quem ataca:** Operator of a public web server whose URL an admin is persuaded to collect in the Social module

**Causa:** comments.py:363 fills a quoted JS literal placeholder with an externally derived string via str.replace instead of a JSON/JS-encoded literal. medialink._row (line 58) stores extractor-provided webpage_url/url without validation. The app validates only row codes, never row URLs, before selection.

**Condições:** Requires an authenticated admin (or admin-mapped API key) to run both the collect and comments actions. The attacker only controls a public web server.; The admin must collect a profile/URL hosted on, or redirecting through, an attacker-controlled public server with platform tiktok/youtube/facebook, then select that row for comment collection; ego-browser must be installed for /api/social/comments to proceed. The generated script runs in the ego-browser nodejs runtime with the owner's logged-in browser session; Relies on yt-dlp (2026.8.19 in venv) following redirects and reporting the redirect target, unescaped, as webpage_url (observed for the HTML5MediaEmbed/generic path)

**Reprodução local (limitada):** Host a page that 302-redirects /start to /page';globalThis.__INJECTED__=1;// and serves HTML with a <video src> at that path As admin, POST /api/social/collect with platform=youtube and username=https://attacker.example/start (the public URL passes _validate_media_url) As admin, POST /api/social/comments with that ds_id and codes=[the row's code] Locally reproduced without the HTTP layer: medialink.probe on a loopback fixture, then social.comments._collect_one with ego_available and _run_ego stubbed to capture the script, then node --check on the captured script (parse only)

**Resultado:** The probe row url was http://127.0.0.1:PORT/page';globalThis.__INJECTED__=1;//. _collect_one fell back from the IG API to _capture and built a script whose TARGET_URL literal ends at the injected quote, followed by the attacker statement globalThis.__INJECTED__=1. node --check accepted the script, and the syntax-error control was rejected. The script was not executed in ego-browser, so runtime effects in that environment were not observed.

**Prioridade:** probabilidade low (An admin must take two deliberate actions on attacker-hosted content: collect a URL from that server, then request its comments. The attacker cannot trigger collection.); impacto medium (Attacker-controlled JavaScript becomes code in the script run by `ego-browser nodejs` with the owner's logged-in browser session. The runtime's exact capabilities (browser-session actions, file writes such as OUT_FILE) were not executed or measured here, so a higher impact is not claimed.).

**Correção mínima:** Encode the value as a JS literal and replace the whole quoted placeholder, matching intercept.py. Also validate row URLs (http/https only, no control characters) before collection.

### 4. [MEDIUM] API key bypasses the carousel/AI-config bearer ban through /api/storage/carousels (list, read, delete)
`storage.py:CATEGORIAS:carousels:bearer-forbidden-prefix-parallel-delete`

**Local:** `whisper-app.py:6103`, `whisper-app.py:1770`, `storage.py:120`, `storage.py:236`

**Quem ataca:** Holder of an integration API key, which the app explicitly excludes from carousels, identities and AI settings

**Causa:** _BEARER_FORBIDDEN_PREFIXES (whisper-app.py:1694) is a path-prefix blocklist. The /api/storage routes reach the same carousel, AI-config and identities state under a different prefix. Their only guard is _require_admin, and a valid bearer always passes it because the middleware sets request.state.role = ROLE_ADMIN for any non-blocked path (whisper-app.py:1776). storage.CATEGORIAS['carousels'] uses the carousel base directory as a generic deletable folder and does not exclude non-carousel entries such as _config and _identities.json.

**Condições:** The attacker holds a valid, unrevoked API key (wt_live_*), for example a third-party integration key or a leaked one; Carousels, AI config or identities exist on disk

**Reprodução local (limitada):** Load whisper-app in-process with a stubbed whisper module, point every data global, storage category folder, carousel_store base dir and auth/apikeys file at a scratch fixture dir, and strip provider keys from the environment. Create one public-owned and one admin-owned carousel with carousel_store.create. Write the AI config with aiconfig.save({}) and the identities with identities.ensure_default('public'). Create an API key with apikeys.create_key. Using tests/_asgi.chamar with the bearer header, confirm a 403 on /api/carousel, /api/admin/ia and /api/carousel-identities. Then call the storage list, arquivo and delete routes above, and list the carousel dir.

**Resultado:** Bearer GET /api/carousel, /api/admin/ia and /api/carousel-identities all returned 403. Bearer GET /api/storage/carousels returned 200 listing _config, _identities.json, both carousel ids and _usage. GET arquivo/_identities.json returned 200 with the identities JSON. POST delete returned 200 {apagados:4}. Afterwards the carousel dir held only _usage, and _config/ai.json no longer existed.

**Prioridade:** probabilidade low (Requires possession of a valid API key, which is an admin-provisioned credential); impacto medium (Irreversible deletion of every user's carousels (including team-owned ones), the operator's AI configuration (_config/ai.json, encrypted provider keys and history) and identities, plus a read of identities. All of this is outside the key's intended scope. The key is already admin-equivalent for transcription data, which limits the incremental impact to the carousel/AI domain.).

**Correção mínima:** Add /api/storage to _BEARER_FORBIDDEN_PREFIXES, since storage management is browser-admin UI. If that is too broad, refuse bearer requests (request.state.api_key_id set) in the storage routes, at least for the carousels category. Also limit the carousels category to real carousel ids (carousel.schema.valid_cid) in listar_itens, caminho_de and apagar, so _config, _identities.json and _usage can never be listed, served or deleted from that screen. Add a regression test that a bearer gets 403 on /api/storage/carousels and /api/storage/carousels/delete.

### 5. [MEDIUM] Unpinned ffmpeg demuxer lets a team upload's transcript read a sibling admin-private file in UPLOAD_DIR
`whisper-app.py:_transcribe_one:unpinned-demuxer-upload-decode`

**Local:** `whisper-app.py:3236`, `whisper-app.py:1381`, `whisper-app.py:852`

**Quem ataca:** Authenticated team-role user hitting /api/transcribe, reading their own resulting transcript.

**Causa:** User-controlled upload bytes reach ffmpeg (whisper load_audio) with the demuxer auto-probed, so the concat demuxer is reachable and opens files named relative to the upload directory, which also holds admin-private media whose result is returned to the uploader.

**Condições:** Attacker holds the shared team ('public') password; its uploads are stored and their transcripts are visible to the team role.; An admin-private media file exists in UPLOAD_DIR and the attacker knows its on-disk filename (8-hex random prefix plus the display name it was uploaded/downloaded under).; ffmpeg build (9.0.1 here) enables the concat demuxer with default safe=1, which still accepts a plain relative filename resolved against the input file's directory.

**Reprodução local (limitada):** Learn the on-disk filename of an admin-private item in UPLOAD_DIR (the <id8>_<name> stem). Upload a small text file whose contents are an ffconcat v1.0 playlist referencing that filename, via POST /api/transcribe. Wait for the transcription job to finish and open the transcript the app returns for your upload.

**Resultado:** In the sbrun.py sandbox, both the exact load_audio argv and the venv's whisper.audio.load_audio decoded the ffconcat-style upload into PCM byte-identical to the referenced dummy 'private' sibling (sha256 ac178588eade8129 == private; != unrelated sibling), and raw PCM sha256 matched (f142d9c8... upload == private). ffprobe on the same file returned rc=0 / 'audio'. Not run end-to-end through the HTTP route (ffmpeg-only + direct load_audio reproduction).

**Prioridade:** probabilidade low (Requires an authenticated team-role principal and knowledge of the target item's on-disk filename, which carries a random 8-hex prefix (not enumerable from the public history/active-tasks views, which are scoped to public items). Depends on an ffmpeg build with the concat demuxer enabled (true here).); impacto high (Discloses the audio content (as transcript) of admin-private media to a lower-trust team user, crossing the app's core private/public boundary.).

**Correção mínima:** Pin the decoder input to real single-file container formats so the concat/playlist demuxers are unreachable. Since openai-whisper's load_audio argv is not configurable from the app, decode uploads yourself with an ffmpeg argv that passes -format_whitelist to a safe set and feed the resulting numpy array to model.transcribe (which accepts np.ndarray); add the same -format_whitelist to the _media_utilizavel ffprobe argv. A sandbox check confirmed -format_whitelist rejects the ffconcat input (rc!=0, 'Format not on whitelist') while a normal wav still decodes (rc=0).

### 6. [MEDIUM] Batch transcription has a per-request item cap but no aggregate bound on pending work
`whisper-app.py:api_transcribe_batch:no-aggregate-pending-cap`

**Local:** `whisper-app.py:4284`, `whisper-app.py:4321`, `whisper-app.py:4152`, `whisper-app.py:4251`

**Quem ataca:** Team (public role) cookie session

**Causa:** _BATCH_MAX_ITEMS (line 1305) truncates only the current request (line 4321). _kickoff_url_transcription (line 4152) always creates a task, writes history.json and media.json, and starts a daemon thread (line 4251), with no check of how many non-terminal tasks already exist. _MAX_TERMINAL_TASKS (line 1281) prunes only finished tasks. _eh_criacao (line 1721) leaves /api/transcribe-batch out of the API-key create bucket.

**Condições:** Team (public role) session from the shared team password, or any valid API key; Long-lasting occupation of the semaphores in production depends on yt-dlp downloads of reachable media taking real time; the reproduction mocked the downloader

**Reprodução local (limitada):** In-process ASGI harness (tests/_asgi.py chamar) inside sbrun.py, with all data globals pointed at scratch dirs, _validate_media_url set to identity (no DNS in the sandbox), and _ydl_download_with_fallback mocked to block on an event and then raise Send 2 team batch requests of 150 URLs each, then count new threads, non-terminal tasks and history entries Submit one admin URL, release the gate, and record the order in which downloads entered the mocked downloader

**Resultado:** Both team batches returned HTTP 200 with submitted=150 and truncated=False. That created 300 new threads, 300 non-terminal tasks and 300 history.json entries, with 3 in download at once. The admin's URL then did not start downloading until position 202 of 301, so it waited behind about 200 team items. No request was rejected. Not reproduced: EMFILE (the hunter's 256-fd claim) and growth beyond 300 tasks.

**Prioridade:** probabilidade medium (Needs only the shared team password or any API key, plus plain form posts. A legitimate team member can trigger it by accident.); impacto medium (Persistent history and media entries, one parked thread per item, and starvation of the admin's download and transcription queue on shared semaphores. Recovery means cancelling each task or restarting. Availability only; no data exposure.).

**Correção mínima:** Count non-terminal tasks per role (or keep a global open-work counter) under _tasks_lock before kickoff in transcribe-batch, transcribe-url, retry/retry-batch and download-only. Reject with 429 above a threshold (e.g. 150 open per role). Cap the retry-batch list length. Add /api/transcribe-batch to _eh_criacao, or apply _v1_queue_check to bearer callers. Add a regression test where a second full batch from the same role returns 429.

### 7. [LOW] Anonymous attacker can block all new logins (admin and team) with 10 requests every 5 minutes
`auth.py:record_login_failure:global-login-lockout`

**Local:** `whisper-app.py:1865`, `whisper-app.py:1873`, `auth.py:310`, `whisper-app.py:1869`

**Quem ataca:** Anonymous internet client with no session or key

**Causa:** record_login_failure (auth.py:302-311) appends to a global _failures list. Once 10 failures fall within 10 minutes, it sets the module-global _locked_until to now+300s (auth.py:310). api_auth_login (whisper-app.py:1867-1869) checks auth.login_locked_for() and raises 429 before role_for_password runs. So the lockout is shared by all callers, and a valid credential cannot get past it.

**Condições:** None. The attacker is an anonymous client that can reach the app URL.; For internet-wide reach, the app is published through Tailscale Funnel (publicar.sh). The lockout is global whether or not Funnel is used. Existing 30-day sessions and API keys keep working. A process restart clears the in-memory lockout.

**Reprodução local (limitada):** Load whisper-app.py in-process inside the sbrun sandbox, with auth and data stores redirected to scratch, dummy admin and public passwords, and the default PBKDF2 rounds Send 10 wrong passwords to POST /api/auth/login with no cookie Send the correct admin password, then the correct public password, then the admin password again with an X-Forwarded-For header Check GET /api/auth/state, and check GET /api/me with an admin cookie issued before the attack

**Resultado:** All 10 wrong passwords returned 401. The correct admin password, the correct public password, and the admin password with X-Forwarded-For each returned 429 'Muitas tentativas erradas. Tente de novo em 4 min.' /api/auth/state returned locked_for=299. The admin cookie issued before the attack still returned 200 on /api/me.

**Prioridade:** probabilidade high (Unauthenticated and trivial: 10 cheap requests per 5 minutes to an open route); impacto low (Only new logins are blocked. Existing sessions (30-day TTL) and API keys keep working, nothing is disclosed or modified, and a restart clears the lockout).

**Correção mínima:** Replace the hard global lockout with throttling that an anonymous party cannot use to deny login to everyone. Options: (1) a progressive per-attempt delay with a global attempt budget instead of a full refusal; (2) key the throttle on a trusted client identity, but only if the Funnel ingress supplies one that clients cannot spoof (needs to be verified); (3) add a separate unlock path for the local console or the admin. Add a regression test: after 10 anonymous failures, a legitimate login still succeeds, possibly after a delay.

### 8. [LOW] Any successful login clears the global failure counter, so a holder of the team password gets unlimited admin-password guesses
`auth.py:record_login_success:global-failure-reset`

**Local:** `whisper-app.py:1866`, `auth.py:171`, `whisper-app.py:1875`, `auth.py:316`

**Quem ataca:** Holder of the team (public) password, sending unauthenticated requests to /api/auth/login through the published tunnel.

**Causa:** record_login_success (auth.py:314-316) runs _failures.clear() whenever role_for_password returns any role. The reset is not tied to the principal being guessed, and all principals share the same counter and lockout state (auth.py:292-311).

**Condições:** Attacker knows the shared public/team password, as a current team member or a former member before the password is rotated.; Success depends on the admin password's strength. A generated password has about 2^26.7 combinations, roughly 187 days on average at ~0.3 s per serialized double-PBKDF2 (260k rounds) check. A weak custom admin password falls much sooner.

**Reprodução local (limitada):** Load whisper-app.py in-process inside the sbrun.py sandbox with a stubbed whisper module, point the auth stores and data globals at scratch, and write dummy admin and public PBKDF2 hashes (rounds lowered to 1000 for speed only). Drive the app with tests/_asgi.py chamar using form-urlencoded bodies and a same-origin Origin header. Run 20 cycles of 9 wrong passwords plus 1 correct public password, counting 401 and 429 responses. Control: send 180 wrong passwords with no interleaving. Regression probe: send 9 wrong, 1 public success, then 1 wrong, and read login_locked_for().

**Resultado:** Interleaved: all 180 wrong guesses were evaluated (401), with no 429s and locked_for=0. Each team login returned 200 role=public, and the correct admin password afterwards returned 200 role=admin. Control: 10 wrong guesses got 401, 170 got 429, locked_for=299. Regression probe: locked_for=0 after 10 wrong guesses inside the window.

**Prioridade:** probabilidade low (Requires the team password. Against a generated admin password it takes months of serialized online guessing, which would show up in the logs.); impacto high (Success gives full admin access to a principal who started with team-only access.).

**Correção mínima:** Do not let a successful login reset the throttle for other principals. Either never clear failures on success and let them expire through the window, or clear only on an admin success and keep a separate, never-reset budget for failed admin-hash checks. Also strengthen generate_password (for example 5 or more words, or a larger list) and correct its docstring. Regression test: 9 failures, then a public success, then 1 failure must leave the login locked.

### 9. [LOW] Compression follows ffconcat references in team uploads and copies admin-private media into a team-readable file
`compressor.py:probe/_build_cmd:unpinned-demuxer-concat-local-inclusion`

**Local:** `whisper-app.py:3235`, `whisper-app.py:5828`, `whisper-app.py:5917`, `whisper-app.py:5781`, `compressor.py:215`, `compressor.py:328`

**Quem ataca:** A team-role session user, driven through the real FastAPI routes in an in-process ASGI harness (tests/_asgi.py chamar). The whisper module was stubbed, every data directory was redirected to the sandbox scratch, and the host FFmpeg 9.0.1 was used.

**Causa:** probe() (compressor.py:119-121) and _build_cmd() (compressor.py:215) pass upload content the attacker controls to FFmpeg without forcing a demuxer with -f, without -protocol_whitelist, and without checking the content or format. Visibility is enforced per requested filename (_require_file_access, whisper-app.py:237), and /api/compress checks only the extension (media_kind, whisper-app.py:5917). FFmpeg then resolves extra input files that never pass through that check.

**Condições:** The attacker holds a team-role ('public') session, which can upload through /api/transcribe and call /api/compress/plan on its own public files.; Copying the content requires an admin to compress the team's item through /api/compress, which is admin-only. The metadata disclosure and the existence oracle through plan need no admin action.; The target private file must sit in UPLOAD_DIR under a name the attacker knows or can guess, such as ig_<shortcode>.mp4. Uploads with a random uuid prefix are not practically guessable.; The host FFmpeg must auto-probe the concat demuxer for a file with a .mp4 extension. Observed with FFmpeg 9.0.1.

**Reprodução local (limitada):** Create an admin-private dummy ig_V3PRIV.mp4 in UPLOAD_DIR (2 s 256x144 testsrc2) and register it with private visibility. As team, GET /api/compress/plan/ig_V3PRIV.mp4 and GET /api/download-media/ig_V3PRIV.mp4. Both return 404. As team, POST /api/transcribe with the ffconcat payload as clip.mp4. The item is stored as <8hex>_clip.mp4 and is public. As team, GET /api/compress/plan/<team file>?preset=leve. As team, upload the control file that references ig_NOPE.mp4 and GET its plan. As admin, POST /api/compress with files=<team file>, preset=leve and replace=true, then wait for the task to finish. As team, GET /api/download-media/<team file> and compare its first frame with the private file's first frame.

**Resultado:** The team's direct plan and download requests for the private file returned 404. The team's 1,230,051 B ffconcat upload was stored as public. Plan on the team file returned 200 with the private stream's metadata: duration 2.0 s, 256x144, h264, worth_it=true. Plan on the control file that references a missing name returned 400, which confirms the existence oracle. The admin compression finished with status 'done' and the message '90.6% menor', and the item stayed public. The team download returned 200 with a 115,284 B ISO MP4 (ftypisom). Its first frame matches the private video's first frame (mean absolute difference 0.23/255 on a 32x18 grayscale frame). Recorded in agents/v3-03/artifacts/evidence-v3-concat-app.txt.

**Prioridade:** probabilidade low (Copying the content needs an admin to compress the team's item and a private filename the attacker knows. Only ig_<shortcode> names are realistically guessable. The metadata disclosure and the oracle need only a team session and a guessable name.); impacto medium (Admin-private media content, its metadata and its existence are disclosed to the team role across the visibility boundary. Nothing is modified beyond the attacker's own item.).

**Correção mínima:** Treat uploaded media as a single opaque container. Before probing or encoding, pin the input demuxer per allowed extension, or reject any ffprobe format_name outside an allowlist of container demuxers. This explicitly excludes concat, hls, image2 and similar demuxers that reference other files. Also restrict protocols with '-protocol_whitelist file'. Apply the same input hardening everywhere uploaded media reaches ffmpeg or ffprobe, including transcription and other media helpers. Optionally check magic bytes at upload.

### 10. [LOW] Scraped profile username is used unsanitized as the Excel/CSV export path, so files are written outside EXPORT_DIR
`social/excel.py:export_excel:unsanitized-profile-username-output-path`

**Local:** `whisper-app.py:2237`, `whisper-app.py:2289`, `whisper-app.py:2296`, `social/medialink.py:165`, `social/medialink.py:184`, `whisper-app.py:2689`, `social/excel.py:68`

**Quem ataca:** Owner of a public web page or RSS feed that an admin collects through the Social collect form

**Causa:** social/excel.py:68 builds out = os.path.join(EXPORT_DIR, f"{username}_{date}.xlsx") from a third-party-controlled profile username. It applies no sanitization, no basename and no containment check. The CSV path at line 144 is derived from the same value. Its sibling save_dataset (medialink.py:179) does sanitize the dataset id with _safe.

**Condições:** Both /api/social/collect and /api/social/export are admin-only (team session or an API-key bearer mapped to admin); The admin collects a raw URL on a public host the attacker controls, then exports that dataset; The collect route first requires ego-browser on PATH (ego_available), even for the yt-dlp platforms. The social, medialink and openpyxl modules must be importable; The target directory must already exist and be writable by the app user; the filename always ends in _<YYYY-MM-DD>.xlsx/.csv

**Reprodução local (limitada):** Under sbrun.py, load whisper-app.py with a stubbed whisper module. Patch social core/medialink DATA_DIR and core/excel EXPORT_DIR to scratch/exp/a/b. Serve the RSS feed on a loopback fixture. Replace _validate_media_url with identity only so the loopback fixture can stand in for a public attacker host; the real guard rejected loopback, as expected. Force ego_available() True. Call api_social_collect(username=<feed URL>, platform='youtube', max_posts='1'), wait for the job, then call api_social_export(ds_id=<returned ds_id>).

**Resultado:** The job completed with ds_id '.._.._v305_escaped_2026-10-15_0222'; the stored profile.username was '../../v305_escaped'. api_social_export returned {'excel': 'v305_escaped_2026-10-15.xlsx', 'csv': 'v305_escaped_2026-10-15.csv'}. The files were actually written to scratch/exp/, two levels above EXPORT_DIR (inside EXPORT_DIR? False). The hunter's module-level run independently showed that an absolute username writes to that absolute directory.

**Prioridade:** probabilidade low (An admin has to collect an attacker-hosted raw URL (it must pass the public-host guard, and ego-browser must be installed) and then export it); impacto low (Only files with a fixed _<date>.xlsx/.csv suffix are created or overwritten, with partly attacker-influenced content, in existing directories the app user can write to. No code execution, disclosure or meaningful overwrite was shown).

**Correção mínima:** Sanitize the export base name with the same regex as _safe, strip leading and trailing dots, fall back to 'perfil' when empty, and verify realpath containment in EXPORT_DIR before saving. Add a regression test with a '../' feed title and an absolute username.

### 11. [LOW] Team-created folder named __proto__ pollutes Object.prototype and stops every layout page from loading
`static/js/common.js:_buildFolderTree:proto-key-folder-segment`

**Local:** `whisper-app.py:5464`, `whisper-app.py:5466`, `whisper-app.py:5425`, `static/js/common.js:129`, `static/js/common.js:822`, `static/js/common.js:809`

**Quem ataca:** Team-role user with a valid wt_session cookie and the same-origin Origin header.

**Causa:** _buildFolderTree (static/js/common.js:800-817) indexes a plain object literal with server-supplied path segments (node.children[seg]), with no own-property check, and uses the inherited value it gets back as a tree node. On the server, _validate_folder_name and _FOLDER_SEG_RE (^[^/\\\x00]{1,60}$, whisper-app.py:5329) only reject '.' and '..' and do not reject prototype keys such as __proto__ or constructor. loadFolders calls renderFolderTree (line 775) outside its try block, so the exception aborts bootCommon.

**Condições:** Any authenticated cookie session, including the team role that logs in with the shared employee password, sending a same-origin Origin header.; The persisted folders.json contains a path with a __proto__ or constructor segment that has a further segment after it. The team user's single request creates this state.; The admin (or the team user) opens any page rendered from templates/layout.html, which contains #folder-tree.

**Reprodução local (limitada):** Server check: load whisper-app.py in process with a stubbed whisper module, point the auth and folder/history/media data globals at scratch, and create one admin session and one public session. Run it with tests/_asgi.py chamar inside sbrun.py. Have the public session POST multipart path=__proto__/x to /api/folders/create, then GET /api/folders as the admin. Client check: in a node vm context, evaluate the verbatim common.js functions esc, jsAttr, loadFolders, _folderCountsForScope, _buildFolderTree, renderFolderTree, _renderFolderNodeHTML, _renderFolderSubtreeHTML and _filterByVisibility. Stub fetch to return the admin's /api/folders JSON and stub document.getElementById('folder-tree'). Wrap loadFolders in the same Promise.all as bootCommon, then record any rejection, whether the code after it (PAGE_INIT) runs, the tree innerHTML length, and whether Object.prototype or Object has an own count. Run a benign control list the same way.

**Resultado:** The public POST returned 200 {"ok":true,"path":"__proto__/x"}, and the same for constructor/y. Admin GET /api/folders returned [{"path":"__proto__","count":0},{"path":"__proto__/x","count":0},{"path":"constructor",...},{"path":"constructor/y",...}], and the public GET returned the same. With the client functions, boot rejected with "TypeError: Cannot read properties of undefined (reading 'x')", PAGE_INIT was not reached, #folder-tree innerHTML length was 0, and Object.prototype had an own property count=0. The constructor/y list alone also rejected (reading 'y') and set Object.count=0. The control list Vendas, Vendas/Q1 rendered 4007 chars and reached PAGE_INIT.

**Prioridade:** probabilidade medium (It takes one request from any team-role session, and the shared employee password is a low-privilege credential. No admin interaction is needed beyond normal page visits.); impacto low (The admin web UI (and the team UI) stays unavailable on every layout page, and Object.prototype or Object is polluted with a numeric count. No XSS gadget, privilege change or data disclosure was shown. Recovery needs a folder delete or edit outside the UI, for example a direct API call to /api/folders/delete or editing folders.json.).

**Correção mínima:** Client side: build the tree with Object.create(null) children or a Map, and check own properties before reusing a child. Server side: reject the segments __proto__, prototype and constructor in _validate_folder_name. Also catch errors around renderFolderTree in loadFolders so a rendering error cannot abort bootCommon. Regression tests: a team POST of __proto__/x expects 400, and rendering a tree that contains __proto__/x and constructor/y expects no exception and unpolluted Object.prototype and Object.

### 12. [LOW] An API key can delete the saved-video library and webhook config through /api/storage/sobras/delete, even though bearer keys are blocked from those features
`storage.py:sobras/esperados-omits-app-owned-files:bearer-forbidden-state-delete`

**Local:** `whisper-app.py:1729`, `whisper-app.py:6111`, `storage.py:400`, `storage.py:433`

**Quem ataca:** Integration client holding only a wt_live_ API key. That key gets 403 on /api/videos-salvos/ and /api/integracoes/webhook.

**Causa:** The sobras allowlist in storage.py (line 400) is stale and omits app-owned files and directories. apagar_sobras() trusts that list as its only safety check. Bearer restriction is a route-prefix blocklist (whisper-app.py:1694), and it does not cover /api/storage mutations.

**Condições:** Holder of any valid, unrevoked API key, for example a leaked integration key. A cookie admin can also delete these entries, but the cookie admin is already authorized for those features.; Saved videos (.whisper_data/videos) and/or webhook config exist in DATA_DIR.

**Reprodução local (limitada):** In-process ASGI harness (agents/v3-09/scratch/v_sobras.py) that loads whisper-app.py with a stubbed whisper module, points every data global (wa.*, auth, apikeys, webhooks, storage, carousel, videos.db) at scratch, and drives tests/_asgi.py chamar; run under sbrun.py v3-09 with no network. Seed a dummy videos/videos.db and api_jobs.json, set a webhook default_url, rotate the webhook secret, and create an API key. With the bearer, call GET /api/videos-salvos/ and GET /api/integracoes/webhook (both should return 403), then GET /api/storage, then the POST above; finally POST ids=api_keys.json.

**Resultado:** videos-salvos 403 and integracoes/webhook 403. GET /api/storage 200 with sobras=['api_keys.json','webhooks.json','videos','api_jobs.json']. The delete returned 200 {apagados:3, falhas:['settings.json']}; settings.json was correctly refused. Afterwards the videos dir, webhooks.json and api_jobs.json were gone, and the webhook showed default_url '' and has_secret False. A further bearer delete of api_keys.json returned 200 {apagados:1}. Evidence: agents/v3-09/artifacts/evidence-sobras-bearer-verify.txt

**Prioridade:** probabilidade low (Requires a valid, unrevoked API key. Key holders already have broad admin powers by design.); impacto medium (Irreversible deletion of the saved-video library and the webhook URL/secret, both features the key is explicitly barred from. It can also delete API job records and the key store, breaking integrations. No confidentiality impact.).

**Correção mínima:** Make storage.sobras() opt-in: list only explicit leftover patterns (' N.json' iCloud conflict copies, *.bak backups) and never arbitrary unknown entries. Failing that, add every app-owned name (videos, api_keys.json, api_jobs.json, webhooks.json, webhook_deliveries.json, app.log, server.out, and any future module dir) to the allowlist. Separately, refuse /api/storage mutations for bearer requests (request.state.api_key_id set), or add '/api/storage' to _BEARER_FORBIDDEN_PREFIXES. Regression tests: a bearer POST /api/storage/sobras/delete with ids=videos must return 403, and sobras() must never list videos, webhooks.json, api_keys.json or api_jobs.json.

### 13. [LOW] Team role can read the names and ids of the admin's private saved-video collections through its own video's markdown and bootstrap data
`videos/repo.py:collection_names_of:unscoped-owner`

**Local:** `whisper-app.py:7827`, `videos/markdown.py:108`, `videos/repo.py:606`, `videos/markdown.py:65`

**Quem ataca:** A team-role user reads their own saved video and the bootstrap data.

**Causa:** repo.collection_names_of(video_id) joins collections and collection_items only on video_id. repo._children() reads collection_items only by video_id. Neither applies a collections.owner filter. markdown.render embeds the unscoped name list in the per-video .md that team-accessible routes return, and _children puts the unscoped ids into the video dicts that team routes return.

**Condições:** The attacker holds the shared team ('public') password or a valid team session.; The admin has added a team-owned video to one of the admin's own collections.

**Reprodução local (limitada):** Load whisper-app.py in-process inside the sbrun.py sandbox, with a stubbed whisper module, every data global and the videos db base dir redirected to scratch, and requests driven through tests/_asgi.py chamar using auth.create_session cookies. Create two dummy team-owned ready videos through videos.repo. As admin, create the collection 'ADMIN-PRIVATE-Demissoes-2026' and add team video 1 to it. As team, request the bootstrap, /{vid}, /{vid}/markdown and /library.md, and compare the results with team video 2, which is not in any collection. Controls: as team, PATCH the admin collection, and PUT a team video into the admin collection.

**Resultado:** Team bootstrap: own collections [], while video 1 has collections [1] and video 2 has []. Team GET /1 returns collections [1] and the markdown line collections: ["ADMIN-PRIVATE-Demissoes-2026"]. /1/markdown and /library.md show the same name. The control video 2 shows collections: []. The team PATCH of the admin collection returns 404, and the team PUT into it returns 404. Evidence: agents/v3-10/artifacts/evidence-collection-leak.txt

**Prioridade:** probabilidade low (It requires the admin to file a team-owned video into an admin collection. The admin can do this through the normal UI, but it is an uncommon action.); impacto low (Only the names and ids of admin collections leak, which are organizational labels. No video content, credentials or write access is exposed.).

**Correção mínima:** Scope membership by owner. Pass the video owner (or the viewer role) to collection_names_of and _children and filter on collections.owner. For non-admin viewers, return only their own collection ids and names. For the on-disk .md, use the video owner so that admin collections are not written into team-owned files. Add a regression test: when an admin collection holds a team video, the collection must not appear in the team's bootstrap collections array, in GET /{vid}, /{vid}/markdown or in library.md.

### 14. [LOW] Saved-videos retry and reanalyze bypass the per-role processing cap
`whisper-app.py:api_vs_retry-reanalyze:_VS_MAX_PROCESSING-bypass`

**Local:** `whisper-app.py:7865`, `whisper-app.py:7872`, `whisper-app.py:7879`, `videos/pipeline.py:251`, `videos/pipeline.py:195`

**Quem ataca:** Team (role 'public') session cookie

**Causa:** The check `_vs_count_processing(role) >= _VS_MAX_PROCESSING` exists only in api_vs_add. api_vs_retry sets the video to 'processing' and starts videos_pipeline.run with no cap check. api_vs_reanalyze starts videos_pipeline.run_reanalyze with no cap check. It only refuses when the same video already has a running job. run_reanalyze never sets state 'processing', so _vs_count_processing does not count reanalyze jobs at all.

**Condições:** Any logged-in session. The team shared password (role 'public') is enough.; The role owns videos in the error or ready state. The role can create these itself through add, for example with a link that fails to download.; Paid spend only happens when an external text/vision or transcription provider is configured. The monthly usage limit only warns and never blocks, and internal Whisper and downloads keep their own global semaphores.

**Reprodução local (limitada):** Load whisper-app.py in process with a stub whisper module, all data globals pointed at scratch, network blocked, and provider keys removed. Mock the download, the transcriber and analyze.run so they block on an Event and count concurrent calls. Drive the app with tests/_asgi.py chamar using a 'public' session. Create 2 ready and 2 error team videos. Start 3 blocking adds, then send a 4th add. Call retry on both error videos and reanalyze on both ready videos, then send one more add.

**Resultado:** The 4th add returned 429 and the add after the retries returned 429. Both retries and both reanalyzes returned 200. The processing count reached 5, and the reanalyze jobs were not counted at all. Peak was 5 concurrent transcriptions and 2 concurrent AI analyses against a per-role cap of 3. All jobs finished in the ready state.

**Prioridade:** probabilidade medium (A holder of the team password needs only a few ordinary requests on videos it created itself.); impacto low (This only raises concurrency and the rate of paid AI spend past the operator's per-role cap. Serial volume is already unbounded, the monthly limit only warns, and internal Whisper and downloads keep their global semaphores. There is no cross-tenant data effect.).

**Correção mínima:** Write one helper that counts the role's active saved-video jobs: videos in state processing plus running jobs in _vs_job_owner for that role, including video-reanalyze jobs. Check it and start the job under one lock in api_vs_add, api_vs_retry and api_vs_reanalyze, and return 429 when the cap is reached. Add a regression test where the 4th job of any kind returns 429.

## Precisa de validação

Nenhum. A única pista (`whisper-app.py:_transcribe_one:unpinned-demuxer-upload-decode`) foi reproduzida localmente pelo verificador e promovida a confirmada.

## Rejeitados (registro, não são achados)

- `whisper-app.py:_eh_criacao:create-bucket-path-scope` — The source matches the hunter's mechanics, and h-res's local run (agents/h-res/artifacts/evidence-batch-aggregate.txt) shows _eh_criacao('/api/transcribe-batch') is False and two bearer batches went through. But no security boundary is crossed. The design (README.md:495, middleware line 1776) makes a bearer key a full admin principal. That admin can already call admin-only routes that are worse fo

## Notas de endurecimento (não são vulnerabilidades)

- whisper-app.py:3119,3284,5879,6002: HTTPException(500, f'...{e}') returns str(OSError) to authenticated users, and this can disclose absolute host paths. Return a generic message and log the details server-side.
- requirements.txt: yt-dlp, yt-dlp-ejs and openpyxl are unpinned (>= or no version). Pin them, or record hashes, for reproducible installs. Dependency CVE status was not verified offline.
- carousel/secretbox.py: the Fernet master key (.whisper_data/.carousel_secret) sits in the same data directory as the ciphertext (carousels/_config/ai.json). Encryption at rest therefore protects only against leaks of ai.json alone (backup, iCloud sync of a single file), not against a reader of .whisper_data. Consider the macOS Keychain or a key outside the data directory.
- whisper-app.py:1458-1466: the generated plaintext passwords are printed to stdout once at first boot. If stdout is redirected to a log file such as .whisper_data/server.out (mode 0644 here, written outside the repo's scripts), the passwords persist in that file. Write them to a 0600 file, or tell operators to clear the log.
- social/intercept.py:capture substitutes __TARGET_URL__ first and then __MAX_ITEMS__/__MAX_SCROLLS__/__OUT_FILE__/__PATTERNS__ across the whole script, so placeholders inside the already-inserted URL get expanded too. Handles such as __PATTERNS__ pass subscriptions._clean_target and break the script (syntax error only, because the inserted text is constant). Fix: substitute the attacker-controlled value last, or use one-pass substitution, and reject '__' in handles.
- /api/subscriptions is not in _BEARER_FORBIDDEN_PREFIXES, so any API key can create recurring subscriptions that drive the owner's logged-in Ego Browser session, which the route docstring calls admin-only browser-session tooling. Consider adding the prefix to the bearer blocklist.
- subscriptions.add_subscription does not cap how many subscriptions exist, and /check and /download-latest start a new thread per request. All of this is admin-only and the per-subscription guard limits duplicates, but adding a global subscription cap and a concurrency cap on Ego collections would bound the work.
- The language field is stored without validation in both add and update. Validate it against the known Whisper language list, as is already done for model.
- The YouTube _clean_target check only covers a userinfo-with-backslash form (e.g. https://evil.com\@youtube.com/x), and yt-dlp's networking parser was not checked against urllib's reading of it. Rejecting URLs that carry userinfo or a backslash would close the parser-differential question.
- social/intercept.py and social/comments.py: replacements are chained, so placeholder names inside an earlier substituted value get replaced again. Substitute in one pass, for example with re.sub and a dict, and always use json.dumps for every value, including OUT_FILE paths, which are currently in single quotes without encoding.
- Validate dataset row URLs (scheme https, expected host per platform) at the point where rows are created, the same way _safe_code already validates code.
- static/js/pages/redes-sociais.js:584,608: socialComputeTrends indexes plain objects with third-party keys (post type, caption hashtags). A caption containing #__proto__ makes the insights panel throw and sets Object.prototype.n. Use Map or Object.create(null). The impact is limited to the admin's insights panel.
- static/js/pages/redes-sociais.js:314,150 and common.js:868: numeric fields (r.er, d.count, node.count, p.restantes, d.total) are put into innerHTML unescaped, and socialFmtNum returns String(n) for non-numbers. They are safe today only because the server and scrapers produce numbers. Wrap them in esc(String()) or Number().
- static/js/pages/transcricoes.js:951: openOriginalLink calls window.open(url) without checking the scheme on the client. It currently relies on server-side http(s) validation of stored URLs. Add a client-side /^https?:/ check.
- static/js/pages/redes-sociais.js:333: href=esc(r.url) for social rows has no scheme check, and r.url comes from yt-dlp or the platform's webpage_url. Add an http(s) allowlist.
- webhooks _default_post uses allow_redirects=False and _attempt re-validates the URL before every attempt/retry/resend — the webhook path is not SSRF-exploitable; keep this discipline if the HTTP client is ever swapped.
- _checar_url_publica resolves DNS and rejects internal records but validates only one host; it cannot defend redirect chains or fast DNS rebinding on its own — pair it with per-connection IP pinning at the fetch layer.
- carousel/images.py:_baixar and videos/pipeline.py reuse validate_url only on the initial URL; they inherit the same redirect gap as the yt-dlp path and should share the fix.
- compressor.py:327-328: replace=True with a container change calls os.replace onto stem+out_ext without checking whether another catalogued file already has that name. No lower-trust collision is reachable because team names are uuid-prefixed.
- compressor.py:336 with whisper-app.py:5796: replace=False repoints the media/history entry at the _comprimido copy and leaves the original uncatalogued on disk. It falls back to private (fail-closed), but _result_base changes, so the transcription results get detached.
- whisper-app.py:5818: /api/compress/plan runs ffprobe for the team role outside _compress_sem. It is bounded only by the 60 s timeout per request.
- social/excel.py:_fetch_thumb fetches scraped thumb_url with requests.get, with no host allowlist and following redirects (an SSRF if Pillow is ever installed). Today it is dead because Pillow is not in the venv. Route it through social.downloader.download_media or the _is_social_cdn check with allow_redirects=False.
- Bearer API keys reach /api/social/*: they can drive collection with the owner's logged-in Ego Browser session and run exports, because /api/social is not in _BEARER_FORBIDDEN_PREFIXES. The middleware bearer unit owns this; flagged for its owner, not duplicated here.
- storage.sobras/esperados and the inline arquivo MIME are existing peer candidates and are not re-reported.
- Login handler is async but runs 2x PBKDF2 (260k rounds) synchronously, blocking the whole event loop for ~0.3 s per failed attempt. Move it to run_in_threadpool. Today the lockout bounds this for anonymous callers, but candidate global-failure-reset lifts that bound for team members.
- No Host-header allowlist: a DNS-rebinding page can reach open paths (/api/auth/login, /api/auth/state) on 127.0.0.1:7860 with a matching Origin/Host. No ambient cookie is sent for the rebinding origin, so this only adds another way to trigger the global lockout.
- set_password strips whitespace but login does not, so a password set with leading or trailing spaces can only be entered stripped. Usability issue, not a security issue.
- generate_password docstring overstates entropy (~57 bits claimed, 26.7 measured). Owned by the secrets/defaults peer for any standalone finding.
- Pin the decoder input format (e.g. probe once with a demuxer whitelist via -format_whitelist, or reject inputs whose ffprobe format_name is not an allowed media container) before Whisper/ffmpeg decode in _transcribe_one, _media_utilizavel and carousel/frames.py.
- Store uploads in a per-item subdirectory so relative references cannot reach sibling admin-private media.
- The admin cookie UI also lists videos/, webhooks.json and api_keys.json as 'não faz parte dos arquivos do app' and offers to delete them, so an admin can delete the saved-video library by accident. The same allowlist fix covers it.
- Deleting api_keys.json via sobras does not revoke keys (in-memory _keys persist and _persist_locked rewrites the file), so it is not a revocation bypass, but the file should not be offered for deletion at all.
- _v1_base trusts Host/X-Forwarded-Proto for links stored in API jobs and webhook payloads when public_base_url is unset. Recommend setting public_base_url when published via Funnel.
- _car_public_view (whisper-app.py:6646) still returns score and source_carousel_id, but share-copy (store.py _PRIVATE_FIELDS) strips score. Excluding score and source_carousel_id from the share view would make the two share paths consistent. The leaked source cid grants no access, because _car_access still requires the owner.
- _car_access picks allow_deleted with request.url.path.endswith('/restore') (whisper-app.py:6465), which also matches /{cid}/assets/restore. It is harmless today only because every handler calls _car_doc(cid) again without allow_deleted. Binding allow_deleted to the restore route itself, not to a path suffix, would remove that dependency.
- videos/pipeline.py:_resolve_category lets a team-triggered analysis, steered by third-party reel content, create a global category (created_by='ai'). Its 600-char description is then injected into every later analysis prompt, including the admin's (analyze.build_text <categorias>). This is intended behavior and has no executing sink. Consider limiting AI category creation to admin-owned videos, or holding new categories as suggestions until the admin approves them.
- Removing a collection (delete_collection) or removing a video from it does not resync the .md files of the affected videos, so stale collection names stay in the on-disk library files until the next sync.
- Carousel synchronous text-AI routes (/api/carousel/{cid}/ai/*) are not counted in _CAR_MAX_CREATE_JOBS and run in the shared anyio threadpool; a team user can hold many threadpool tokens with slow paid LLM calls.
- DELETE /api/videos-salvos/{vid} on a processing video cancels cooperatively and deletes the row, so the processing count drops while download, transcription or analysis keeps running until the next check_cancel (detached work).
- carousel/usage.py monthly limit only warns and never blocks, so the concurrency caps are the only control on operator spend.
- POST /api/carousel/{cid}/frames starts ffmpeg jobs with no per-role cap.
- api_transcribe_batch calls _validate_media_url (DNS resolution) synchronously inside an async handler for up to 150 URLs, blocking the event loop.
- download-with-original (whisper-app.py:3574) and download-selected-zip (3700) use the raw history name from _original_name_for as the ZIP entry name and the Content-Disposition stem, so a team upload named '../../../x' produces entries '../../../x.txt'. Locally, unzip, ditto and bsdtar all removed or refused the '..' parts. Sanitize the name the same way _original_media_name_for/_com_ext does.
- Add X-Content-Type-Options: nosniff and a CSP to all FileResponse routes by default (for example in the middleware), so any future route that guesses the type cannot render HTML or SVG uploads.
- /api/media-history (whisper-app.py:2803-2820) joins each public media entry to the unscoped history entry. /api/history (2052) joins to the unscoped media URL map. When the two catalogs disagree for one file, the team role sees the other catalog's metadata: transcript status, model, date and task_id, or the source URL. One way this happens: admin runs transcribe-existing on a team item after a restart cleared _pending_vis, so the new history entry defaults to private. No transcript content or file bytes leak, because the per-file routes resolve to the history entry's visibility. Suggest scoping the joined catalog by role, or deriving visibility from a single source of truth.
- public_folders.json is never pruned when the admin renames or deletes a folder (api_folders_rename 5479, api_folders_delete 5540), so stale team-created folder names keep showing in the team tree.
- _require_file_access and the later read are not atomic with a concurrent admin unpublish through /api/visibility (a TOCTOU window of milliseconds). Low impact.

## Padrões positivos observados

- Visibilidade privada/pública checada em toda rota por arquivo (`_require_file_access`, 404 em vez de 403).
- Carrosséis e vídeos salvos com dono por papel em todas as rotas `{id}`; links compartilhados mostram só a projeção pública.
- CSRF por Origin/Referer antes do papel; cookie HttpOnly, SameSite=Lax, Secure inferido.
- Chaves de API só como hash SHA-256 com comparação em tempo constante; segredo do webhook e tokens com `secrets`; chaves de IA cifradas com Fernet.
- Webhooks: https obrigatório, sem redirecionamento e revalidação do destino a cada tentativa.
- Front-end: todas as interpolações em `innerHTML` passam por `esc()`/`jsAttr()`; módulos novos usam só `textContent`.

## Cobertura
- Unidades: 22 — cobertas sem falha: 10, com candidato: 12, bloqueadas: 0, adiadas: 0.
- Críticos: pós-onda 1 (5 unidades novas), pós-onda 2 (1 unidade nova), pós-onda 3 (nenhuma), final (nenhuma, cobertura limpa).
- Candidatos: 15 → 14 confirmados, 1 rejeitado, 0 precisando de validação.
- Classes excluídas: memória nativa, cadeia de suprimentos/CI, nuvem/IaC, desktop/IPC (sem superfície no repositório).
