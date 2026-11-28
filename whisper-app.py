#!/usr/bin/env python3
"""Whisper Transcritor — FastAPI + HTML frontend"""
from __future__ import annotations
import asyncio, hashlib, math, os, sys, json, shutil, threading, uuid, datetime, re, zipfile, time, tempfile, ipaddress, subprocess, socket, functools, platform
import importlib.util
from urllib.parse import urlparse, quote, urljoin, urlencode
from html.parser import HTMLParser
from html import unescape as html_unescape
# requests era usado em /api/social/media e no download de imagem sem nunca
# ter sido importado — a rota levantava NameError ao ser chamada.
import requests
import contextlib
from contextlib import asynccontextmanager

# yt-dlp's YouTube extractor needs the Deno runtime (via yt-dlp-ejs) to solve
# the `n` challenge. Deno is usually installed at ~/.deno/bin/deno but that's
# not always in $PATH when the server is launched from an IDE/launcher.
# Prepend it here so the subprocess yt-dlp spawns can find it.
_deno_bin = os.path.expanduser("~/.deno/bin")
if os.path.isdir(_deno_bin) and _deno_bin not in os.environ.get("PATH", "").split(":"):
    os.environ["PATH"] = _deno_bin + ":" + os.environ.get("PATH", "")

import whisper
try:
    import yt_dlp
    YT_DLP_OK = True
except ImportError:
    YT_DLP_OK = False

# Módulos de redes sociais (coleta via ego-lite + download HD). Portados do
# sistema IGSorter do usuário — bem mais robustos que o yt-dlp para Instagram.
import gdrive  # download de arquivos públicos do Google Drive (trata token de confirmação)
import ego_cookies     # cookies da sessão logada do ego lite (YouTube pede login)
import download_engine  # cascata de motores: se um jeito de baixar falha, tenta o próximo
import subscriptions    # assinaturas: acompanha canais/perfis e traz o que sai de novo
import storage         # inventário de disco: o que ocupa espaço e como limpar
import compressor       # compressão de vídeo/áudio via FFmpeg (hardware no Apple Silicon)
import kb               # base de conhecimento: exporta transcrições por pasta para a rotina do Claude

try:
    from social import core as social_core, collector as social_collector, \
                       downloader as social_downloader, jobs as social_jobs
    SOCIAL_OK = True
    try:
        from social import excel as social_excel
        SOCIAL_EXCEL_OK = True
    except Exception:
        SOCIAL_EXCEL_OK = False
    # Tecnologia multi-rede atualizada: interceptação (IG/TikTok/YT/FB) + download
    # por URL via yt-dlp com plano B no navegador logado.
    try:
        from social import intercept as social_intercept, medialink as social_medialink
        SOCIAL_MULTI_OK = True
    except Exception:
        SOCIAL_MULTI_OK = False
    # Coleta de comentários de um post (mesma interceptação da coleta de feed).
    try:
        from social import comments as social_comments
        SOCIAL_COMMENTS_OK = True
    except Exception:
        SOCIAL_COMMENTS_OK = False
except Exception:
    SOCIAL_OK = False
    SOCIAL_EXCEL_OK = False
    SOCIAL_MULTI_OK = False
    SOCIAL_COMMENTS_OK = False
import auth
import apikeys          # chaves de API (bearer) da API pública v1
import webhooks         # webhooks da API: assinatura, fila e retentativas
import carousel                                    # aba Carrosséis (pacote próprio)
from carousel import config as carousel_config, store as carousel_store, jobs as carousel_jobs, \
                     styles as carousel_styles, images as carousel_images, llm as carousel_llm, \
                     editor_ops as carousel_ops, frames as carousel_frames, source as carousel_source, \
                     identities as carousel_identities, ai as carousel_ai, aiconfig as carousel_aiconfig, \
                     usage as carousel_usage, script as carousel_script
from carousel.create import run_create as _carousel_run_create
from carousel.schema import CarouselUpdate, valid_cid as _carousel_valid_cid
import videos                                      # aba Vídeos salvos (pacote próprio, banco SQLite)
from videos import db as videos_db, repo as videos_repo, markdown as videos_md, \
                   pipeline as videos_pipeline, git_sync as videos_git
import roteiros                                    # aba Roteiros (método Mestre Viral com o Claude)
from roteiros import db as roteiros_db, repo as roteiros_repo, metodo as roteiros_metodo, \
                     settings as roteiros_settings, service as roteiros_service, live as roteiros_live
from roteiros import chave as roteiros_chave
from fastapi import APIRouter, Depends, FastAPI, File, Header, Query, UploadFile, HTTPException, Form, BackgroundTasks, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, StreamingResponse, \
                              RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPBearer
from fastapi.openapi.utils import get_openapi
from fastapi.openapi.docs import get_swagger_ui_html
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import (
    http_exception_handler as fastapi_http_exception_handler,
    request_validation_exception_handler as fastapi_validation_exception_handler,
)
from fastapi.concurrency import run_in_threadpool
import uvicorn
import tqdm
import jinja2

# ── Paths ──────────────────────────────────────────────────────
SCRIPT_DIR   = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(SCRIPT_DIR, ".whisper_data")
RESULTS_DIR  = os.path.join(DATA_DIR, "results")
UPLOAD_DIR   = os.path.join(DATA_DIR, "uploads")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
MEDIA_FILE   = os.path.join(DATA_DIR, "media.json")
API_JOBS_FILE = os.path.join(DATA_DIR, "api_jobs.json")   # jobs criados pela API v1 (id público, webhook)
KB_DIR       = os.environ.get("WHISPER_KB_DIR") or kb.DEFAULT_KB_DIR
FOLDERS_FILE = os.path.join(DATA_DIR, "folders.json")
# Pastas que um usuário público criou. Existem só para uma pasta recém-criada
# (ainda vazia) não desaparecer da tela dele — as pastas com conteúdo público
# já são deduzidas dos próprios itens.
PUBLIC_FOLDERS_FILE = os.path.join(DATA_DIR, "public_folders.json")
TEMPLATES_DIR = os.path.join(SCRIPT_DIR, "templates")
LOGIN_FILE   = os.path.join(SCRIPT_DIR, "login.html")
STATIC_DIR   = os.path.join(SCRIPT_DIR, "static")
CAROUSELS_DIR = os.path.join(DATA_DIR, "carousels")
VIDEOS_DIR   = os.path.join(DATA_DIR, "videos")
ROTEIROS_DIR = os.path.join(DATA_DIR, "roteiros")

# O .env (chaves da Anthropic/Gamma etc.) é lido AQUI, antes de qualquer leitura
# de os.environ abaixo. Não sobrescreve variáveis já definidas no ambiente.
carousel_config.load_env_file(os.path.join(SCRIPT_DIR, ".env"))
carousel_store.set_base_dir(CAROUSELS_DIR)

for d in (RESULTS_DIR, UPLOAD_DIR, STATIC_DIR):
    os.makedirs(d, exist_ok=True)

# ── Limits & security config ───────────────────────────────────
# Max upload size (streamed to disk in chunks — never buffered whole in RAM).
# Override with WHISPER_MAX_UPLOAD_MB. Default 4 GB covers long videos.
MAX_UPLOAD_BYTES = int(os.environ.get("WHISPER_MAX_UPLOAD_MB", "4096")) * 1024 * 1024
UPLOAD_CHUNK     = 4 * 1024 * 1024  # 4 MiB streaming chunk

# Hosts allowed to receive the Chrome profile's cookies during a yt-dlp download.
# Cookies are attached ONLY when the target URL's host matches one of these,
# so a random/malicious URL can never harvest the user's authenticated
# Google/YouTube cookies (audit finding #1).
COOKIE_ALLOWED_SUFFIXES = (
    "youtube.com", "youtu.be", "youtube-nocookie.com",
    "google.com", "googlevideo.com", "ggpht.com",
)

# Cookies do YouTube exportados de um navegador logado (formato Netscape). Quando
# o YouTube passa a pedir "confirme que não é um robô", só baixa com sessão — e
# este Mac não tem perfil do Chrome para o `cookiesfrombrowser` ler. Se o arquivo
# existe, ele tem prioridade; senão, cai no Chrome como antes. Fica em
# .whisper_data (fora do git) e só vai para os hosts da lista acima.
YOUTUBE_COOKIES_FILE = os.path.join(DATA_DIR, "youtube_cookies.txt")

# O arquivo acima é regravado a partir da sessão do ego lite (ver ego_cookies.py),
# no máximo a cada 10 min — assim os cookies não envelhecem e ninguém precisa
# exportá-los na mão. Se o ego não estiver instalado ou a leitura falhar, fica o
# arquivo que já existe (ou o Chrome).
_EGO_COOKIES_TTL = 600
_ego_cookies_at  = 0.0

def _refresh_ego_cookies() -> None:
    global _ego_cookies_at
    if time.time() - _ego_cookies_at < _EGO_COOKIES_TTL or not ego_cookies.disponivel():
        return
    _ego_cookies_at = time.time()
    try:
        ego_cookies.exportar(YOUTUBE_COOKIES_FILE, COOKIE_ALLOWED_SUFFIXES)
    except Exception as e:  # noqa: BLE001 — sem cookie novo, segue com o que tem
        _log_interno("ego-cookies", repr(e))

# Same-origin hosts accepted for state-changing requests (CSRF guard, finding #3).
# O host real da requisição (header Host) é sempre aceito além destes — sem isso
# o app pararia de funcionar assim que fosse publicado num domínio/túnel.
ALLOWED_ORIGIN_HOSTS = {"127.0.0.1:7860", "localhost:7860"}

# Hosts aceitos no header Host. Sem esta lista, uma página que faz DNS rebinding
# (evil.com resolvendo para 127.0.0.1) conversava com o app "como se fosse" ele
# mesmo, porque o CSRF compara Origin com o próprio Host. Vale: loopback, o
# domínio do Tailscale (*.ts.net, onde o Funnel publica) e o que vier em
# WHISPER_ALLOWED_HOSTS (lista separada por vírgula) para outro proxy/domínio.
_ALLOWED_HOSTNAMES = {"127.0.0.1", "localhost", "::1", "testserver"}
_ALLOWED_HOST_SUFFIXES = (".ts.net",)


def _host_permitido(host_header: str) -> bool:
    host = (host_header or "").strip().lower()
    if not host:
        # Sem Host (HTTP/1.0, chamadas internas): não é o cenário de DNS
        # rebinding — o navegador sempre manda Host, e no ataque ele é o domínio
        # do atacante.
        return True
    if host.startswith("["):                      # [::1]:7860
        nome = host[1:].split("]", 1)[0]
    else:
        nome = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if not nome:
        return False
    extras = {h.strip().lower() for h in os.environ.get("WHISPER_ALLOWED_HOSTS", "").split(",")
              if h.strip()}
    return (nome in _ALLOWED_HOSTNAMES or nome in extras
            or any(nome.endswith(suf) for suf in _ALLOWED_HOST_SUFFIXES))

# ── Área pública ───────────────────────────────────────────────
# Cada item de history.json / media.json carrega um campo `visibility`:
#
#   "private" (ou ausente) → só o administrador vê. Todo o acervo que já existia
#                            antes desta feature cai aqui automaticamente, que é
#                            exatamente o que queremos: nada vaza por acidente.
#   "public"               → aparece na Área Pública, acessível por quem entrar
#                            com a senha compartilhada.
#
# O administrador publica/despublica manualmente (POST /api/visibility); tudo que
# um usuário público cria já nasce "public".
VIS_PRIVATE = "private"
VIS_PUBLIC  = "public"

# Ponte entre o request (que sabe QUEM está enviando) e as threads de background
# de download/transcrição (que não sabem). O endpoint registra aqui a
# visibilidade pretendida para o arquivo; _save_to_history/_save_media leem isso
# na PRIMEIRA gravação. Depois disso o valor gravado é que vale — nada muda a
# visibilidade de um item sem passar por /api/visibility.
_pending_vis: dict = {}
_pending_vis_lock  = threading.Lock()
_PENDING_VIS_MAX   = 500

def _mark_pending_visibility(filename: str, visibility: str) -> None:
    if not filename:
        return
    with _pending_vis_lock:
        if len(_pending_vis) >= _PENDING_VIS_MAX:
            # Descarta os mais antigos (dict preserva ordem de inserção). Só
            # importa até a primeira gravação em disco, que acontece em segundos.
            for k in list(_pending_vis)[:_PENDING_VIS_MAX // 2]:
                _pending_vis.pop(k, None)
        _pending_vis[filename] = visibility

def _pending_visibility(filename: str) -> str:
    with _pending_vis_lock:
        return _pending_vis.get(filename, VIS_PRIVATE)

def _vis_of(entry: dict | None) -> str:
    """Visibilidade de uma entrada de catálogo. Qualquer coisa diferente de
    "public" é tratada como privada (fail-closed)."""
    return VIS_PUBLIC if (entry or {}).get("visibility") == VIS_PUBLIC else VIS_PRIVATE

def _visibility_for_file(filename: str,
                         history: list | None = None,
                         media: list | None = None) -> str:
    """Visibilidade efetiva de um arquivo no disco.

    O que já está gravado vence; se o arquivo ainda não chegou a nenhum catálogo
    (upload/download em andamento), usa a intenção registrada no kickoff."""
    if not filename:
        return VIS_PRIVATE
    for entry in (history if history is not None else _load_history()):
        if entry.get("file") == filename:
            return _vis_of(entry)
    for entry in (media if media is not None else _load_media()):
        if entry.get("file") == filename:
            return _vis_of(entry)
    return _pending_visibility(filename)

def _role_of(request: Request) -> str:
    """Papel da requisição, posto pelo middleware de autenticação."""
    role = getattr(request.state, "role", None)
    if role not in (auth.ROLE_ADMIN, auth.ROLE_PUBLIC):
        raise HTTPException(401, "Não autenticado")
    return role

def _is_admin(request: Request) -> bool:
    return _role_of(request) == auth.ROLE_ADMIN

def _require_admin(request: Request) -> None:
    if not _is_admin(request):
        raise HTTPException(403, "Apenas o administrador pode fazer isso.")

def _visibility_for_new(request: Request) -> str:
    """Visibilidade de um item recém-criado: o que o funcionário envia nasce
    público (é o acervo compartilhado dele); o que o admin envia nasce privado."""
    return VIS_PRIVATE if _is_admin(request) else VIS_PUBLIC

def _scope_entries(entries: list, role: str) -> list:
    if role == auth.ROLE_ADMIN:
        return entries
    return [e for e in entries if _vis_of(e) == VIS_PUBLIC]

def _require_file_access(filename: str, request: Request) -> None:
    """Barra o acesso de um usuário público a um arquivo privado.

    Responde 404 (e não 403) de propósito: para quem não tem acesso, o item
    simplesmente não existe — não confirmamos nem a existência do arquivo."""
    if _is_admin(request):
        return
    if _visibility_for_file(filename) != VIS_PUBLIC:
        raise HTTPException(404, "Arquivo não encontrado")

def _atomic_write_json(path: str, data) -> None:
    """Write JSON to `path` atomically: dump to a temp file in the same dir,
    fsync, then os.replace (atomic on POSIX). A crash mid-write can no longer
    truncate history.json / media.json / folders.json (audit finding #6)."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try: os.remove(tmp)
        except OSError: pass
        raise

def _safe_remove(path: str) -> None:
    """Best-effort file removal (used as a response BackgroundTask to delete
    temp ZIPs after they've been streamed to the client — finding #4)."""
    try: os.remove(path)
    except OSError: pass

def _ip_interno(ip_txt: str) -> bool:
    """True se o IP não é roteável na internet pública."""
    try:
        ip = ipaddress.ip_address(ip_txt)
    except ValueError:
        return False
    # is_global cobre o que os testes soltos abaixo cobriam e mais: CGNAT,
    # 0.0.0.0/8, 6to4/Teredo mapeando para privado, etc. Nega tudo que não
    # é roteável na internet pública.
    return (not ip.is_global) or ip.is_loopback or ip.is_private \
        or ip.is_link_local or ip.is_reserved or ip.is_multicast

_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def _log_interno(onde: str, detalhe) -> None:
    """Detalhe de erro só no log do servidor: a mensagem de str(OSError) traz
    caminhos absolutos do disco, que não devem ir para a resposta HTTP."""
    print(f"[erro:{onde}] {type(detalhe).__name__ if isinstance(detalhe, BaseException) else ''} {detalhe}")

# ── Trava anti-SSRF no nível do socket (audit: redirecionamento não revalidado) ──
# _validate_media_url só checava a URL inicial; o yt-dlp (e o requests) seguiam
# um 302 para 127.0.0.1/rede interna sem revalidar. Como toda conexão de saída
# resolve o host por socket.getaddrinfo, trocamos getaddrinfo por uma versão que,
# quando a trava está ligada NESTA thread, recusa qualquer resolução que caia em
# endereço interno — fechando também os saltos de redirecionamento. A trava é por
# thread (threading.local), então só vale durante um download de URL do usuário e
# não afeta outras conexões do processo.
_egress_guard = threading.local()
_orig_getaddrinfo = socket.getaddrinfo


def _guarded_getaddrinfo(host, *args, **kwargs):
    infos = _orig_getaddrinfo(host, *args, **kwargs)
    if getattr(_egress_guard, "block_internal", False):
        for info in infos:
            ip = info[4][0]
            if _ip_interno(ip):
                raise OSError(f"destino interno bloqueado (anti-SSRF): {host} -> {ip}")
    return infos


socket.getaddrinfo = _guarded_getaddrinfo


@contextlib.contextmanager
def _block_internal_egress():
    """Enquanto ativo, qualquer fetch nesta thread que resolva para endereço
    interno falha — vale para a URL inicial E para os saltos de redirecionamento
    que o yt-dlp/requests seguem por dentro."""
    prev = getattr(_egress_guard, "block_internal", False)
    _egress_guard.block_internal = True
    try:
        yield
    finally:
        _egress_guard.block_internal = prev


def _checar_url_publica(url: str, *, esquemas=("http", "https"),
                        permitir_loopback: bool = False) -> str:
    """Núcleo anti-SSRF (audit finding #10), compartilhado por mídia e webhook.
    Só aceita os `esquemas` dados, exige hostname e nega localhost, .local,
    .internal, IPs internos e hostnames que resolvem para endereço interno.
    `permitir_loopback` deixa passar localhost/127.0.0.1/::1 (só desenvolvimento).
    Devolve a URL sem espaços ou levanta ValueError com a mensagem para o usuário."""
    url = (url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in esquemas:
        raise ValueError("URL inválida: use " + " ou ".join(f"{e}://" for e in esquemas))
    host = parsed.hostname
    if not host:
        raise ValueError("URL inválida: host ausente")
    low = host.lower()
    if permitir_loopback and low in _LOOPBACK_HOSTS:
        return url
    if low == "localhost" or low.endswith(".local") or low.endswith(".internal"):
        raise ValueError("URL não permitida (host interno)")

    # 1. IP escrito na própria URL (http://169.254.169.254/...): decide na hora.
    try:
        ipaddress.ip_address(low)
    except ValueError:
        pass  # não é IP literal; é um hostname → resolve abaixo
    else:
        if _ip_interno(low):
            raise ValueError("URL não permitida (endereço interno)")
        return url  # era um IP literal público — nada a resolver

    # 2. Hostname: RESOLVE e nega se QUALQUER registro apontar para dentro.
    # Sem isto, `evil.com` com um A record para 169.254.169.254 (metadados da
    # nuvem) ou 127.0.0.1 passava direto — o funcionário logado mandava o
    # servidor bater em serviços internos (SSRF cego). Resolver aqui fecha o
    # caso de DNS estático; o de rebinding rápido exige um atacante bem mais
    # sofisticado e é o teto do que dá para barrar sem um proxy dedicado.
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise ValueError("URL não permitida (host não resolve)")
    for fam, _t, _p, _c, sockaddr in infos:
        if _ip_interno(sockaddr[0]):
            raise ValueError("URL não permitida (host resolve para endereço interno)")
    return url

def _validate_media_url(url: str) -> str:
    """Validate a user-supplied media URL before handing it to yt-dlp.
    Only http/https, must have a hostname, and blocks obvious SSRF targets
    (localhost, link-local, private ranges) — audit finding #10. Returns the
    trimmed URL or raises HTTPException(400)."""
    try:
        return _checar_url_publica(url)
    except ValueError as e:
        raise HTTPException(400, str(e))

WEBHOOK_URL_MAX = 2048

def _webhook_insecure_local() -> bool:
    """Flag de desenvolvimento: permite http:// só para loopback."""
    return os.environ.get("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", "").strip() == "1"

def _validate_webhook_url(url: str) -> str:
    """URL de destino de webhook: https, sem credenciais embutidas, até 2048
    caracteres e sem apontar para rede interna (nem depois de resolver o DNS).
    Com WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL=1, http:// vale apenas para
    127.0.0.1/localhost/[::1]. Levanta ValueError (quem chama decide o HTTP)."""
    url = (url or "").strip()
    if len(url) > WEBHOOK_URL_MAX:
        raise ValueError(f"URL muito longa (máximo {WEBHOOK_URL_MAX} caracteres)")
    parsed = urlparse(url)
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise ValueError("URL inválida: não use usuário/senha na URL")
    if _webhook_insecure_local():
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "http" and host not in _LOOPBACK_HOSTS:
            raise ValueError("URL inválida: use https://")
        return _checar_url_publica(url, esquemas=("https", "http"), permitir_loopback=True)
    return _checar_url_publica(url, esquemas=("https",))

def _host_allows_cookies(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == s or host.endswith("." + s) for s in COOKIE_ALLOWED_SUFFIXES)

# O _find_files do yt-dlp desenha uma barra de progresso no logger que recebe;
# aqui a busca é nossa e não tem por que aparecer.
class _LogMudo:
    def debug(self, *a, **k): pass
    info = warning = error = debug


_LOG_MUDO = _LogMudo()


@functools.lru_cache(maxsize=1)
def _chrome_tem_cookies() -> bool:
    """Este computador tem uma base de cookies do Chrome para ler?

    `cookiesfrombrowser` era anexado sempre que o host permitia. Num computador
    sem Chrome instalado — ou com a pasta de perfil vazia, que é o caso aqui — o
    yt-dlp levanta FileNotFoundError ANTES de tocar na rede. Com isso o motor
    padrão falhava em TODO download do YouTube: o arquivo só vinha pelo plano B,
    depois do backoff e com um aviso de "Plano B" na tela que não descrevia
    nenhum problema real.

    Em caso de dúvida devolvemos True: deixar de mandar cookies que existem
    seria pior do que a tentativa perdida que isto evita.
    """
    try:
        from yt_dlp.cookies import _find_files, _get_chromium_based_browser_settings
        raiz = _get_chromium_based_browser_settings("chrome")["browser_dir"]
        if not os.path.isdir(raiz):
            return False
        return any(True for _ in _find_files(raiz, "Cookies", _LOG_MUDO))
    except Exception:       # noqa: BLE001 — API interna do yt-dlp pode mudar
        return True


def _build_ydl_opts(url: str, progress_hook, base: dict | None = None) -> dict:
    """Shared yt-dlp options for every download path (dedups the block that was
    copied across the transcribe + download-only flows — finding #11). Attaches
    Chrome cookies ONLY for allowlisted hosts (finding #1)."""
    opts = {
        'quiet': True,
        'nocolor': True,
        'progress_hooks': [progress_hook],
        # NÃO fixe player_client do YouTube aqui.
        #
        # Esta linha já existiu como ['web', 'tv_simply', 'ios', 'mweb'], para
        # contornar o SABR (yt-dlp#12482). Virou o contrário: hoje os QUATRO
        # exigem GVS PO Token, e sem token o yt-dlp descarta todo formato HD —
        # sobra o itag 18, progressivo 360p. Medido em três vídeos: com a lista
        # fixa, 5 formatos e teto de 360p; sem ela, 42-53 formatos e 1080p/2160p.
        # Ou seja: o seletor de qualidade da tela não tinha o que escolher.
        # Quais clientes exigem token muda com o tempo, e o padrão do yt-dlp é
        # atualizado a cada release — fixar aqui é assinar para ficar para trás.
        # Se um vídeo específico falhar, quem cobre é a cascata do
        # download_engine, que tenta clientes alternativos.
        'retries': 3,
        # Sem isto, uma conexão que abre e depois estagna (CDN mudo, túnel
        # caindo) trava o yt-dlp para sempre SEGURANDO um slot do _download_sem.
        # Três sockets mortos bastavam para parar a fila inteira em silêncio,
        # sem erro e sem log — só reiniciar resolvia.
        'socket_timeout': 60,
        # Não procurar plugins: o construtor do YoutubeDL varre TODO o sys.path
        # atrás de `yt_dlp_plugins`, ou seja, o site-packages inteiro. Com o
        # venv dentro de uma pasta sincronizada pelo iCloud, cada arquivo que o
        # sistema despejou precisa voltar da nuvem antes da varredura seguir —
        # o download travava por minutos SEM CHEGAR NA REDE. Este projeto não
        # usa plugin de yt-dlp, então não se perde nada.
        'plugin_dirs': [],
    }
    if _host_allows_cookies(url):
        # YouTube/Google need login cookies for progressive URLs. Only sent to
        # allowlisted hosts so cookies never leak to arbitrary domains.
        _refresh_ego_cookies()
        if os.path.isfile(YOUTUBE_COOKIES_FILE):
            opts['cookiefile'] = YOUTUBE_COOKIES_FILE
        elif _chrome_tem_cookies():
            opts['cookiesfrombrowser'] = ('chrome',)
    if base:
        opts.update(base)
    return opts

# ── Seletor de formato do yt-dlp ───────────────────────────────
# Alturas oferecidas na tela. O valor é o TETO: "720p" quer dizer "até 720p".
_TETOS_DE_ALTURA = {"1080p": 1080, "720p": 720, "480p": 480}

# Qualidades aceitas nos formulários. `container` e `audio_format` já tinham
# allowlist; `quality` não tinha, e um valor desconhecido caía calado no
# "melhor disponível" — o oposto exato de quem mandou "worst".
_VALID_QUALITIES = {"best", "worst", *_TETOS_DE_ALTURA}


def _validate_quality(quality: str) -> str:
    if quality not in _VALID_QUALITIES:
        raise HTTPException(400, f"Qualidade inválida: {quality!r}")
    return quality


def _quality_or_best(quality) -> str:
    """Versão que não levanta, para valores vindos do disco (resume_args) —
    ali um 400 não teria a quem ser mostrado."""
    return quality if quality in _VALID_QUALITIES else "best"


def _seletor_de_formato(is_video: bool, quality: str, audio_lang: str | None = None,
                        arquivo_unico: bool = False) -> str:
    """Monta a string `format` do yt-dlp para a qualidade pedida.

    Quatro armadilhas moram aqui, e as quatro já morderam:

    1. **Precedência.** No yt-dlp o `/` liga MAIS FRACO que o `+`. Então
       `bestvideo+bestaudio[language^=pt]/bestaudio` não é "vídeo mais (áudio pt
       ou qualquer áudio)": é "(vídeo+áudio pt) OU um áudio sozinho". Quando a
       faixa pedida não existia, o usuário pedia vídeo e recebia um arquivo só
       de áudio com extensão .mp4. Por isso a alternativa de idioma vai entre
       parênteses.
    2. **O fallback tem que repetir o teto.** `bestvideo[height<=480]+bestaudio/best`
       termina num `best` sem limite: num site que só publica formatos
       progressivos, pedir 480p entregava 1080p.
    3. **Áudio precisa de `/best`.** `bestaudio` sozinho não seleciona NADA onde
       não há faixa separada; o download só se salvava depois de percorrer a
       cascata inteira de motores, com o backoff todo.
    4. **"720p" num vídeo em pé não é `height<=720`.** Um Reel 720x1280 tem 1280
       de altura, então o filtro não casa com nada e o pedido cai no melhor
       disponível — justo no conteúdo que mais passa por aqui (Reels, TikTok,
       Shorts). "720p" quer dizer "o lado menor tem 720", então depois da
       tentativa por altura vem a mesma tentativa por largura. Em vídeo
       deitado a segunda nunca é alcançada: se a altura não coube, a largura,
       que é maior, também não cabe.

    `arquivo_unico` é o modo "manter o container original": ali não há mesclagem,
    então o seletor precisa pedir um formato já completo — mas ainda dentro do
    teto, que antes era jogado fora junto.
    """
    teto = _TETOS_DE_ALTURA.get(quality)
    # Deitado primeiro, em pé depois — ver a armadilha 4 no docstring.
    limites = [f"[height<={teto}]", f"[width<={teto}]"] if teto else [""]
    pior = quality == "worst"

    if not is_video:
        faixa = "worstaudio" if pior else "bestaudio"
        escolha = f"({faixa}[language^={audio_lang}]/{faixa})" if audio_lang else faixa
        # Um progressivo do qual o ffmpeg extrai o áudio é melhor do que falhar
        # porque o site não publica faixa de áudio separada.
        alternativas = [escolha, "worst" if pior else "best"]
    elif pior:
        alternativas = ([] if arquivo_unico else ["worstvideo+worstaudio"]) + ["worst", "best"]
    else:
        audio = "bestaudio"
        if audio_lang:
            audio = f"({audio}[language^={audio_lang}]/{audio})"
        mesclados = [] if arquivo_unico else [f"bestvideo{lim}+{audio}" for lim in limites]
        unicos = [f"best{lim}" for lim in limites]
        alternativas = mesclados + unicos + ["best"]

    # Dedup preservando a ordem: sem teto, `unico` já é "best" e repeti-lo só
    # deixaria o seletor mais feio no log.
    vistas, saida = set(), []
    for alt in alternativas:
        if alt not in vistas:
            vistas.add(alt)
            saida.append(alt)
    return "/".join(saida)


def _cleanup_task_files(prefix: str) -> None:
    """Best-effort removal of any (partial/.part) files matching `prefix` in
    UPLOAD_DIR. Called on download error/cancel so aborted writes don't pile up
    (audit finding #5). `prefix` should be the target filename's own stem
    (e.g. os.path.splitext(filename)[0]) — NOT necessarily task_id, since a
    retry reuses the original filename under a brand-new task_id, and yt-dlp's
    outtmpl is built from the filename, not the task_id."""
    try:
        for f in os.listdir(UPLOAD_DIR):
            if prefix in f:
                try: os.remove(os.path.join(UPLOAD_DIR, f))
                except OSError: pass
    except OSError:
        pass

def _ydl_download_with_fallback(url: str, ydl_opts: dict, task_id: str,
                                filename: str, phase_label: str = "download",
                                preserve_partials: bool = False):
    """Baixa via yt-dlp passando pela cascata de motores (download_engine).

    O motor 1 é exatamente `ydl_opts` como o chamador montou — o caminho que já
    funciona hoje não muda. Os seguintes só entram se o anterior levantar. Um
    cancelamento do usuário (_UserCancelled) sobe na hora, sem virar retry.

    Retorna o `info` do yt-dlp (mesmo contrato de ydl.extract_info) e registra na
    task qual motor venceu, para a UI e o histórico mostrarem.
    """
    def _on_engine(engine, idx, total):
        if idx == 1:
            return       # motor padrão: não poluir a UI com "tentativa 1/N"
        _set_task(task_id, phase=phase_label,
                  engine=engine.name,
                  engine_note=f"Plano B: {engine.label} ({idx}/{total})")

    def _on_before_retry():
        # Remove .part/parciais da tentativa anterior, senão o yt-dlp tentaria
        # retomar bytes inválidos no motor seguinte.
        #
        # Exceção: numa RETOMADA de download pausado, os parciais vêm de antes
        # desta execução e são justamente o que a pausa preservou. Limpá-los
        # aqui fazia a pausa se autodestruir — bastava o motor 1 falhar por um
        # motivo transitório e o usuário perdia 80% já baixados, sem aviso.
        if preserve_partials:
            return
        _cleanup_task_files(os.path.splitext(filename)[0])

    with _block_internal_egress():   # redirecionamento do yt-dlp não escapa para a rede interna
        info, engine_name = download_engine.run_with_fallback(
            url, ydl_opts, yt_dlp.YoutubeDL,
            # Cancelar e pausar são decisões do usuário, não falha de motor: sobem
            # na hora em vez de disparar a próxima tentativa da cascata.
            abort_types=(_UserCancelled, _DownloadPaused),
            on_engine=_on_engine,
            on_before_retry=_on_before_retry,
            log=lambda msg: print(f"[download_engine] {msg}"),
        )
    _set_task(task_id, engine=engine_name)
    return info

# ── Model cache ────────────────────────────────────────────────
_models: dict = {}
_models_lock  = threading.Lock()
_history_lock = threading.Lock()           # protege escrita no history.json
_media_lock   = threading.Lock()           # protege escrita no media.json
_folders_lock = threading.Lock()           # protege escrita no folders.json
_settings_lock = threading.Lock()          # protege escrita no settings.json

# ── User-configurable concurrency settings ─────────────────────
SETTINGS_FILE = os.path.join(SCRIPT_DIR, ".whisper_data", "settings.json")
_DEFAULT_SETTINGS = {
    "download_concurrent":   3,   # quantos yt-dlp em paralelo
    "transcribe_concurrent": 1,   # quantas chamadas Whisper em paralelo
    # Encoder de hardware (videotoolbox) tem poucas sessões simultâneas, e por
    # software o ffmpeg come a CPU que o Whisper precisa. 2 é um meio-termo que
    # aproveita a máquina sem competir com a transcrição.
    "compress_concurrent":   2,   # quantos ffmpeg em paralelo
    # Preparar para edição (alinhador de palavras, ~1,3 GB de RAM): um por vez.
    "edit_concurrent":       1,
}
_SETTINGS_CACHE: dict = {}

def _load_settings() -> dict:
    """Returns the merged (defaults + persisted) settings dict.
    Reads from disk once and caches; settings changes invalidate via _save_settings."""
    global _SETTINGS_CACHE
    if _SETTINGS_CACHE:
        return _SETTINGS_CACHE
    merged = dict(_DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            stored = json.load(f) or {}
        for k, default in _DEFAULT_SETTINGS.items():
            v = stored.get(k)
            if isinstance(v, int) and v >= 1:
                merged[k] = v
    except (FileNotFoundError, json.JSONDecodeError, ValueError):
        pass
    _SETTINGS_CACHE = merged
    return merged

def _save_settings(new: dict) -> dict:
    """Validates + persists settings. Clamps each value to [1, 16] to avoid
    accidental hangs from a 0 or surprise CPU storms from a 100."""
    global _SETTINGS_CACHE
    with _settings_lock:
        current = _load_settings()
        out = dict(current)
        for k in _DEFAULT_SETTINGS.keys():
            if k in new:
                try:
                    v = int(new[k])
                except (TypeError, ValueError):
                    continue
                out[k] = max(1, min(16, v))
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        _atomic_write_json(SETTINGS_FILE, out)
        _SETTINGS_CACHE = out
    return out

class _DynamicSem:
    """Semaphore-like context manager whose limit is read live from settings
    every time someone tries to enter. Lets the user change concurrency from
    the UI without restarting the server — in-flight work finishes naturally;
    new work respects the new ceiling."""
    def __init__(self, setting_key: str):
        self._setting_key = setting_key
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._count = 0

    def _max(self) -> int:
        return _load_settings().get(self._setting_key, 1)

    def __enter__(self):
        with self._cond:
            while self._count >= self._max():
                self._cond.wait()
            self._count += 1

    def __exit__(self, *exc):
        with self._cond:
            self._count -= 1
            self._cond.notify_all()

_transcribe_sem = _DynamicSem("transcribe_concurrent")  # was Semaphore(1) — now user-tunable
_compress_sem   = _DynamicSem("compress_concurrent")    # a compressão era a única fila sem teto
_download_sem   = _DynamicSem("download_concurrent")    # NEW — gate yt-dlp jobs
_edit_sem       = _DynamicSem("edit_concurrent")        # preparar para edição (alinhador)

_thread_local = threading.local()

class _UserCancelled(Exception):
    """Raised inside yt-dlp progress hooks to abort an in-flight download.
    Distinct exception type so generic try/except blocks don't swallow it
    silently — we want it to propagate to the runner, which marks the task
    as 'cancelled' instead of 'error'."""
    pass

class _DownloadPaused(Exception):
    """Irmã de _UserCancelled, para PAUSAR em vez de cancelar.

    A diferença que importa está no tratamento: no cancelamento os arquivos
    parciais são apagados; na pausa eles são preservados de propósito — são
    justamente os .part que permitem retomar de onde parou em vez de baixar
    tudo de novo."""
    pass

_orig_tqdm_init = tqdm.tqdm.__init__
_orig_tqdm_update = tqdm.tqdm.update

def _custom_tqdm_init(self, *args, **kwargs):
    _orig_tqdm_init(self, *args, **kwargs)
    self._task_id = getattr(_thread_local, 'task_id', None)

def _custom_tqdm_update(self, n=1):
    _orig_tqdm_update(self, n)
    if hasattr(self, '_task_id') and self._task_id:
        if self.total and self.total > 0:
            pct = 25 + (self.n / self.total) * 57
            # Whisper may create multiple tqdm instances per transcription
            # (VAD pass, decode loop, etc.). Each new one starts at n=0, which
            # would *decrease* the reported progress. Clamp to monotonically
            # increasing values within the 25–82 band.
            current = (_get_task(self._task_id) or {}).get('progress', 0) or 0
            updates = {}
            if pct > current:
                updates['progress'] = pct
            # phase_progress is the live 0–100 of the CURRENT phase (transcription);
            # also clamped monotonically so multiple tqdm instances don't reset it.
            phase_pct = (self.n / self.total) * 100
            cur_phase = (_get_task(self._task_id) or {}).get('phase_progress', 0) or 0
            if phase_pct > cur_phase:
                updates['phase_progress'] = phase_pct
            if updates:
                _set_task(self._task_id, **updates)

tqdm.tqdm.__init__ = _custom_tqdm_init
tqdm.tqdm.update = _custom_tqdm_update

# Modelos e tarefas aceitos. Lista fixa de propósito: não chamamos
# whisper.available_models() em tempo de import (os testes stubam o whisper) e,
# mais importante, recusamos um nome arbitrário ANTES de repassá-lo a
# whisper.load_model — que trataria uma string desconhecida como caminho de
# arquivo de checkpoint. Cobre todos os valores oferecidos pela interface.
_VALID_MODELS = {
    "tiny", "tiny.en", "base", "base.en", "small", "small.en",
    "medium", "medium.en", "large-v1", "large-v2", "large-v3",
    "large", "large-v3-turbo", "turbo",
}

# Modelos MLX (Apple Silicon): o mesmo Whisper, rodando na GPU do chip da Apple via
# mlx-whisper. Em teste comparativo (aula de 5,8 min, M4 Pro) o large-v3-turbo MLX
# levou 21 s e 1,3 GB, contra 58 s e 4,6 GB do turbo em PyTorch/CPU, com o texto
# praticamente idêntico (~1% de diferença). O id vira o repositório no Hugging Face.
_MLX_MODELS = {
    "mlx-turbo": "mlx-community/whisper-large-v3-turbo",
}
_MLX_DISPONIVEL = (sys.platform == "darwin" and platform.machine() == "arm64"
                   and importlib.util.find_spec("mlx_whisper") is not None)
_VALID_MODELS |= set(_MLX_MODELS)

# O MLX usa a GPU do chip; duas transcrições MLX ao mesmo tempo disputariam a mesma
# fila de comandos Metal sem ganho nenhum. Serializa só as chamadas MLX.
_mlx_lock = threading.Lock()


class _ModeloMLX:
    """Adaptador com a mesma interface que o app usa do whisper.load_model():
    transcribe(path, language=, task=, verbose=) devolvendo text/segments/language.
    O mlx-whisper usa tqdm igual ao Whisper original, então a barra de progresso
    (hook em tqdm.tqdm) continua funcionando sem mudança."""

    def __init__(self, repo: str):
        self.repo = repo

    def transcribe(self, path, language=None, task="transcribe", verbose=False,
                   word_timestamps=False, initial_prompt=None, **_):
        import mlx_whisper  # import tardio: só quem usa MLX paga o custo
        # Só repassa o que foi pedido: o tempo por palavra (editor de vídeo) e o
        # prompt inicial. Antes os dois eram engolidos pelo **_ sem aviso.
        extra = {}
        if word_timestamps:
            extra["word_timestamps"] = True
        if initial_prompt:
            extra["initial_prompt"] = initial_prompt
        with _mlx_lock:
            return mlx_whisper.transcribe(path, path_or_hf_repo=self.repo, language=language,
                                          task=task, verbose=verbose, **extra)
_VALID_TASKS = {"transcribe", "translate"}

def _validate_transcribe_params(model: str, task: str) -> None:
    """Rejeita modelo/tarefa fora da lista conhecida com um 400 claro, em vez de
    deixar o valor inválido virar erro lá dentro da thread de transcrição."""
    if model not in _VALID_MODELS:
        raise HTTPException(400, f"Modelo inválido: {model!r}")
    if model in _MLX_MODELS and not _MLX_DISPONIVEL:
        raise HTTPException(400, "O modelo MLX só funciona em Mac com chip Apple e com o "
                                 "pacote mlx-whisper instalado.")
    if task not in _VALID_TASKS:
        raise HTTPException(400, f"Tarefa inválida: {task!r}")

# Quantos modelos Whisper manter carregados. Cada um ocupa de centenas de MB a
# vários GB de RAM; sem teto, experimentar turbo → large-v3 → medium ao longo da
# semana deixava os três residentes até o processo morrer, num Mac que também
# roda ffmpeg e o navegador do ego-lite.
_MAX_CACHED_MODELS = 2

def _load_model(name: str):
    # Rede de segurança: qualquer caminho que chegue aqui (upload, URL, retry)
    # passa por esta checagem antes de tocar em whisper.load_model.
    if name not in _VALID_MODELS:
        raise ValueError(f"modelo inválido: {name!r}")
    with _models_lock:
        if name in _models:
            # Marca como usado por último (dict preserva ordem de inserção).
            _models[name] = _models.pop(name)
            return _models[name]
        if name in _MLX_MODELS:
            if not _MLX_DISPONIVEL:
                raise ValueError("modelo MLX indisponível nesta máquina (precisa de Mac "
                                 "com chip Apple e do pacote mlx-whisper)")
            # O mlx-whisper guarda os pesos carregados por conta própria; aqui fica só
            # o adaptador, que é leve.
            _models[name] = _ModeloMLX(_MLX_MODELS[name])
        else:
            _models[name] = whisper.load_model(name)
        # Descarta o menos usado recentemente. Só a referência é solta: o
        # próximo uso recarrega do disco, que é barato perto de manter GB presos.
        while len(_models) > _MAX_CACHED_MODELS:
            antigo = next(iter(_models))          # chave mais antiga
            _models.pop(antigo, None)
            print(f"[modelos] descarregado '{antigo}' para liberar memória")
        return _models[name]

# ── Helpers ────────────────────────────────────────────────────
def _fmt_duration(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s   = divmod(rem, 60)
    if h:  return f"{h}h {m}m {s}s"
    if m:  return f"{m}m {s}s"
    return f"{s}s"

_FILLER_RE = re.compile(
    r'\b(né+|não é|então né|tipo assim|sabe|é+\.{2,}|ã+\.{2,}|hm+|ah+|eh+|uh+|mm+|tá bom)\b',
    re.IGNORECASE
)

def _apply_filler_filter(text: str) -> str:
    text = _FILLER_RE.sub("", text)
    return re.sub(r"  +", " ", text).strip()

def _fmt_ts(t: float, srt: bool = False) -> str:
    h, rem = divmod(int(t), 3600)
    m, s   = divmod(rem, 60)
    ms     = int((t - int(t)) * 1000)
    sep    = "," if srt else "."
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"

def _original_name_for(filename: str) -> str:
    """Return the user-facing name (without extension) for a stored filename.
    Looks up history first (name stored without ext), then media.json
    (name stored with ext — strip it), then falls back to the internal base."""
    try:
        for entry in _load_history():
            if entry.get("file") == filename and entry.get("name"):
                return entry["name"]
        for entry in _load_media():
            if entry.get("file") == filename and entry.get("name"):
                return os.path.splitext(entry["name"])[0]
    except Exception:
        pass
    return _result_base(filename)

def _nome_seguro_arquivo(name: str) -> str:
    """Nome de exibição para virar nome de arquivo (entrada de ZIP, download).
    O nome vem do usuário (upload) ou da legenda raspada: sem separadores de
    caminho, sem controle e sem pontos no início — "../../x" virava uma entrada
    de ZIP fora da pasta de extração em descompactadores menos cuidadosos."""
    limpo = re.sub(r"[/\\\x00-\x1f]+", "_", str(name or "")).strip().lstrip(".")
    return limpo[:150] or "arquivo"


def _tem_extensao_real(name: str) -> bool:
    """Se `name` já termina numa extensão de arquivo de verdade.

    `os.path.splitext` sozinho não serve aqui: o nome exibido de uma mídia
    social vem da legenda do post, e uma legenda que termina em "…na mente. "
    devolve ext=". ", que é truthy — o arquivo então era baixado SEM o .mp4 e
    não abria. Exigir algo curto e alfanumérico (.mp4, .jpg, .opus) evita isso."""
    return bool(re.fullmatch(r"\.[A-Za-z0-9]{1,5}", os.path.splitext(name)[1]))

def _original_media_name_for(filename: str) -> str:
    """Return the media's original full filename (with extension) for download."""
    ext = os.path.splitext(filename)[1]
    def _com_ext(name: str) -> str:
        # O nome de exibição carrega o link de origem, e barra num nome de
        # arquivo é separador de caminho — no Content-Disposition isso vira
        # download com nome truncado ou recusado. Os separadores viram hífen.
        name = re.sub(r"[/\\:*?\"<>|]+", "-", name)
        # Espaço/ponto no fim quebra a criação do arquivo no Windows e deixa o
        # nome ambíguo em qualquer sistema — some antes de anexar a extensão.
        name = name.rstrip(" .")
        return name if _tem_extensao_real(name) else name + ext
    try:
        # History is the most reliable source (name stored as original basename without ext)
        for entry in _load_history():
            if entry.get("file") == filename and entry.get("name"):
                return _com_ext(entry["name"])
        for entry in _load_media():
            if entry.get("file") == filename and entry.get("name"):
                return _com_ext(entry["name"])
    except Exception:
        pass
    return filename

def _safe_filename(filename: str) -> str:
    """Reject filenames that try to escape their directory (path traversal).
    Allows only a basename — no separators, no '..', no absolute paths.
    Raises HTTPException(400) on any suspicious input."""
    if not filename or not filename.strip():
        raise HTTPException(400, "Filename inválido (vazio)")
    # Reject any path separator or parent traversal
    if "/" in filename or "\\" in filename or "\x00" in filename:
        raise HTTPException(400, "Filename inválido (separadores não permitidos)")
    if filename in (".", "..") or filename.startswith(".."):
        raise HTTPException(400, "Filename inválido")
    # basename should equal original (catches anything os.path.basename would strip)
    if os.path.basename(filename) != filename:
        raise HTTPException(400, "Filename inválido")
    return filename

# Contêineres de arquivo único aceitos para decodificar. Demuxers como
# concat/ffconcat, hls e image2 leem OUTROS arquivos citados dentro do que foi
# enviado — um upload de funcionário poderia fazer o Whisper transcrever uma
# mídia privada do admin na mesma pasta (o openai-whisper roda `ffmpeg -i` sem
# fixar o formato). Checamos o formato antes de decodificar.
_DEMUXERS_SEGUROS = {"mov", "mp4", "m4a", "3gp", "3g2", "mj2", "qt", "matroska", "webm",
                     "avi", "mpeg", "mpegts", "mp3", "wav", "ogg", "oga", "flac", "aac",
                     "asf", "flv", "m4v", "mpegvideo", "aiff", "amr", "opus", "wmv", "wma"}


def _barra_demuxer_perigoso(path: str) -> None:
    """Levanta ValueError se o ffprobe vê um formato que referencia outros
    arquivos (concat, hls, image2…). Sem ffprobe, deixa passar."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-protocol_whitelist", "file",
             "-show_entries", "format=format_name", "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, timeout=30)
    except (subprocess.SubprocessError, OSError):
        return
    nomes = {n.strip() for n in (out.stdout or "").replace(",", "\n").splitlines() if n.strip()}
    if nomes and not (nomes & _DEMUXERS_SEGUROS):
        raise ValueError("formato de mídia não suportado")


# ── Transcription core ─────────────────────────────────────────
def _transcribe_one(path: str, model, language: str, task_type: str,
                    palavras: bool = False) -> dict:
    """`palavras=True` pede o tempo de cada palavra (editor de vídeo). As
    palavras saem em "palavras" no retorno e NÃO entram no JSON salvo: ali
    `segments` fica como sempre foi (a API v1 e o histórico não incham)."""
    _barra_demuxer_perigoso(path)   # upload não pode puxar mídia privada vizinha via ffmpeg
    lang   = None if language == "auto" else language
    extra  = {"word_timestamps": True} if palavras else {}
    result = model.transcribe(path, language=lang, task=task_type, verbose=False, **extra)

    text     = result["text"].strip()
    segments = result["segments"]
    lista_palavras = None
    if palavras:
        from edicao import palavras as _pal
        lista_palavras = _pal.para_json(_pal.de_whisper(segments))
        segments = [{k: v for k, v in seg.items() if k != "words"} for seg in segments]
    ts_lines, srt_parts = [], []

    for i, seg in enumerate(segments):
        s, e = seg["start"], seg["end"]
        t    = seg["text"].strip()
        ts_lines.append(f"[{_fmt_ts(s)}] {t}")
        srt_parts.append(f"{i+1}\n{_fmt_ts(s,True)} --> {_fmt_ts(e,True)}\n{t}\n")

    dur_secs = segments[-1]["end"] if segments else 0

    return {
        "text":         text,
        "timestamped":  "\n".join(ts_lines),
        "srt":          "\n".join(srt_parts),
        "json_data":    {"text": text, "segments": segments,
                         "language": result.get("language", language)},
        "duration":     _fmt_duration(dur_secs),
        "duration_secs": dur_secs,
        "words":        len(text.split()),
        "segments":     len(segments),
        "lang":         result.get("language", language or "?"),
        **({"palavras": lista_palavras} if palavras else {}),
    }

# ── File persistence ───────────────────────────────────────────
def _result_base(filename: str):
    return os.path.splitext(filename)[0]

def _result_dir(filename: str) -> str:
    d = os.path.join(RESULTS_DIR, _result_base(filename))
    os.makedirs(d, exist_ok=True)
    return d

def _fmt_num_br(n) -> str:
    """12345 → '12.345' (separador de milhar brasileiro)."""
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(n)

def _yaml_val(v) -> str:
    # JSON é YAML válido: string entre aspas duplas com escape e lista em
    # fluxo. Evita quebrar o front matter com ':' ou '#' de uma legenda.
    return json.dumps(v, ensure_ascii=False)

def _social_markdown_parts(social: dict, name: str, lang: str, model: str,
                           date: str) -> tuple[list, list]:
    """Front matter YAML + seção de métricas/legenda de um post de rede social.
    Devolve (linhas antes do título, linhas depois do cabeçalho)."""
    s = social
    fm = {
        "titulo":        name,
        "fonte":         s.get("url"),
        "plataforma":    s.get("platform"),
        "perfil":        s.get("username"),
        "seguidores":    s.get("followers"),
        "tipo":          s.get("type"),
        "publicado_em":  s.get("date"),
        "duracao_s":     s.get("duration_s"),
        "views":         s.get("views"),
        "likes":         s.get("likes"),
        "comentarios":   s.get("comments"),
        "reposts":       s.get("reshares"),
        "er_pct":        s.get("er"),
        "hashtags":      s.get("hashtags") or [],
        "codigo":        s.get("code"),
        "arquivo_midia": s.get("file"),
        "coletado_em":   s.get("collected_at"),
        "idioma":        lang if lang not in (None, "", "?") else None,
        "modelo":        model if model not in (None, "", "?") else None,
        "transcrito_em": date or None,
    }
    head = ["---"] + [f"{k}: {_yaml_val(v)}" for k, v in fm.items()
                      if v not in (None, "")] + ["---", ""]

    linhas = [("Plataforma", s.get("platform")),
              ("Perfil", f"@{s['username']}" if s.get("username") else None),
              ("Seguidores", _fmt_num_br(s["followers"]) if s.get("followers") else None),
              ("Tipo", s.get("type")),
              ("Publicado em", s.get("date")),
              ("Duração", f"{s['duration_s']} s" if s.get("duration_s") else None),
              ("Views", _fmt_num_br(s["views"]) if s.get("views") is not None else None),
              ("Likes", _fmt_num_br(s["likes"]) if s.get("likes") is not None else None),
              ("Comentários", _fmt_num_br(s["comments"]) if s.get("comments") is not None else None),
              ("Reposts", _fmt_num_br(s["reshares"]) if s.get("reshares") else None),
              ("Engajamento (ER)", f"{s['er']}%" if s.get("er") is not None else None),
              ("Coletado em", s.get("collected_at"))]
    body = ["", "## Métricas do post", "", "| Métrica | Valor |", "| --- | --- |"]
    body += [f"| {k} | {str(v).replace('|', '/')} |" for k, v in linhas if v not in (None, "")]
    tags = s.get("hashtags") or []
    if tags:
        body += ["", "**Hashtags:** " + " ".join(f"#{t}" for t in tags)]
    cap = (s.get("caption") or "").strip()
    if cap:
        body += ["", "## Legenda", ""] + [f"> {ln}" if ln.strip() else ">"
                                         for ln in cap.splitlines()]
    body += ["", "## Transcrição"]
    return head, body

def _build_markdown_text(name: str, text: str, lang: str = "?",
                         duration: str = "—", model: str = "?", date: str = "",
                         source_url: str | None = None,
                         social: dict | None = None) -> str:
    """Compose a Markdown version of a transcription: title + metadata line,
    then the plain text as the body. Pure formatter — no I/O.

    `source_url` (quando o item veio de um link) entra como linha própria: um
    .md que sai daqui costuma ser lido longe do app, e sem a origem não há como
    voltar ao vídeo para conferir um trecho ou citar a fonte."""
    meta = " · ".join(p for p in (
        f"**Duração:** {duration}" if duration not in (None, "", "—") else None,
        f"**Idioma:** {lang}"      if lang     not in (None, "", "?") else None,
        f"**Modelo:** {model}"     if model    not in (None, "", "?") else None,
        f"**Transcrito em:** {date}" if date   not in (None, "") else None,
    ) if p)
    # Post de rede social: front matter (lido por Obsidian/scripts) + métricas
    # e legenda, para o .md bastar sozinho sem voltar ao app.
    head, social_body = ([], [])
    if social:
        source_url = source_url or social.get("url")
        head, social_body = _social_markdown_parts(social, name, lang, model, date)
    parts = head + [f"# {name}"]
    if meta:
        parts += ["", meta]
    if source_url:
        # Link explícito (texto + destino) em vez de autolink: assim continua
        # legível mesmo quando o .md é colado num editor que não renderiza.
        parts += ["", f"**Fonte original:** [{source_url}]({source_url})"]
    # Com metadados, o "## Transcrição" já separa o corpo — a régua sobraria.
    parts += social_body if social_body else ["", "---"]
    parts += ["", text.strip(), ""]
    return "\n".join(parts)

def _social_meta_path(filename: str) -> str:
    base = _result_base(filename)
    return os.path.join(RESULTS_DIR, base, f"{base}.social.json")

def _save_social_meta(filename: str, meta: dict) -> None:
    """Guarda as métricas do post ao lado do resultado da transcrição. Fica no
    diretório de resultados (e não no media.json) porque é dado do .md: some
    junto quando a transcrição é apagada e entra no ZIP completo."""
    os.makedirs(os.path.dirname(_social_meta_path(filename)), exist_ok=True)
    with open(_social_meta_path(filename), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

def _load_social_meta(filename: str) -> dict | None:
    try:
        with open(_social_meta_path(filename), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None

def _social_meta_from_row(row: dict, filename: str, profile: dict | None = None,
                          collected_at: str | None = None) -> dict:
    keys = ("code", "url", "platform", "type", "date", "likes", "comments",
            "reshares", "views", "er", "duration_s", "hashtags", "username",
            "followers", "caption", "title", "thumb_url")
    meta = {k: row.get(k) for k in keys}
    meta["platform"] = meta["platform"] or "Instagram"
    if meta.get("followers") is None and profile:
        meta["followers"] = profile.get("followers")
    meta["file"] = filename
    meta["collected_at"] = collected_at
    return meta

def _source_url_for(filename: str, media: list | None = None) -> str | None:
    """URL de origem do item, quando ele veio de um link (YouTube, Instagram,
    TikTok, Drive…). Fica só no media.json — o history.json não guarda esse
    campo — então a busca é lá, unida pelo nome do arquivo.

    Aceita `media` já carregado para não reler o catálogo inteiro por item
    quando o chamador está montando um ZIP com dezenas de transcrições."""
    try:
        for entry in (media if media is not None else _load_media()):
            if entry.get("file") == filename:
                url = (entry.get("url") or "").strip()
                # Só http(s): o campo também recebe caminhos locais em itens
                # que vieram de upload, e linkar isso num .md não serve a nada.
                return url if url.startswith(("http://", "https://")) else None
    except Exception:
        pass
    return None

def _ensure_markdown(filename: str, history: list | None = None) -> str | None:
    """Return the path to {base}.md inside the results dir, generating it lazily
    from the already-saved .txt + history metadata if missing (transcriptions
    saved before Markdown export existed). Returns None if there's no result
    directory at all for this filename."""
    base = _result_base(filename)
    d    = os.path.join(RESULTS_DIR, base)
    if not os.path.isdir(d):
        return None
    md_path = os.path.join(d, f"{base}.md")
    source_url = _source_url_for(filename)
    social = _load_social_meta(filename)
    if os.path.exists(md_path) and social:
        try:
            with open(md_path, encoding="utf-8") as f:
                if "## Métricas do post" in f.read():
                    return md_path
        except OSError:
            return md_path
    elif os.path.exists(md_path):
        # Um .md gerado antes de existir a linha "Fonte original" fica sem ela
        # para sempre, já que este caminho normalmente só reaproveita o arquivo.
        # Se hoje temos a URL e o arquivo ainda não a cita, vale regerar — o .md
        # é um export derivado do .txt, então recriá-lo não perde nada.
        if not source_url:
            return md_path
        try:
            with open(md_path, encoding="utf-8") as f:
                if source_url in f.read():
                    return md_path
        except OSError:
            return md_path
    txt_path = os.path.join(d, f"{base}.txt")
    text = ""
    if os.path.exists(txt_path):
        with open(txt_path, encoding="utf-8") as f:
            text = f.read()
    history = history if history is not None else _load_history()
    entry = next((h for h in history if h.get("file") == filename), {})
    content = _build_markdown_text(
        name=_original_name_for(filename), text=text,
        lang=entry.get("lang", "?"), duration=entry.get("duration", "—"),
        model=entry.get("mode", "?"), date=entry.get("date", ""),
        source_url=source_url, social=social,
    )
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(content)
    return md_path

def _save_result_files(filename: str, result: dict):
    base = _result_base(filename)
    d    = _result_dir(filename)
    # Queued history entry already carries the display name/model/date by the
    # time transcription finishes — reused here so the .md header is complete.
    entry = next((h for h in _load_history() if h.get("file") == filename), {})
    md_content = _build_markdown_text(
        name=_original_name_for(filename), text=result["text"],
        lang=result.get("lang", "?"), duration=result.get("duration", "—"),
        model=entry.get("mode", "?"), date=entry.get("date", ""),
        source_url=_source_url_for(filename), social=_load_social_meta(filename),
    )
    for fname, content in [
        (f"{base}.txt",            result["text"]),
        (f"{base}_timestamps.txt", result["timestamped"]),
        (f"{base}.srt",            result["srt"]),
        (f"{base}.md",             md_content),
    ]:
        with open(os.path.join(d, fname), "w", encoding="utf-8") as f:
            f.write(content)
    with open(os.path.join(d, f"{base}.json"), "w", encoding="utf-8") as f:
        json.dump(result["json_data"], f, ensure_ascii=False, indent=2)

def _load_result_files(filename: str) -> dict | None:
    base = _result_base(filename)
    d    = os.path.join(RESULTS_DIR, base)
    if not os.path.isdir(d):
        return None
    out = {}
    for key, fname in [("text", f"{base}.txt"),
                        ("timestamped", f"{base}_timestamps.txt"),
                        ("srt", f"{base}.srt")]:
        p = os.path.join(d, fname)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                out[key] = fh.read()
        else:
            out[key] = ""
    return out

# ── History ────────────────────────────────────────────────────
def _load_history() -> list:
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, ValueError):
        return []

def _save_to_history(filename: str, result: dict, model_name: str,
                     status: str = "done", error: str | None = None,
                     task_id: str | None = None, original_name: str | None = None,
                     folder: str | None = None, source: str | None = None,
                     task_type: str | None = None, filter_fillers: bool | None = None,
                     edicao: dict | None | bool = None):
    # Atomic read-modify-write under a single lock to prevent lost updates
    with _history_lock:
        history = _load_history()
        # Preserve original date, folder, and timing fields if entry already exists
        existing = next((h for h in history if h.get("file") == filename), {})
        # New 'folder' / 'source' args win on first insert; otherwise preserve.
        folder_to_use = folder if folder is not None else existing.get("folder", "")
        source_to_use = source if source is not None else existing.get("source")
        name_to_use = original_name or existing.get("name") or _result_base(filename)
        # task_type/filter_fillers: só conhecidos no momento do kickoff (status
        # "queued"); chamadas posteriores (ex. status "done") não os repassam,
        # então preservamos o que já foi salvo — usado por /api/retry para
        # refazer com a MESMA escolha original (transcrever vs traduzir, filtro).
        task_type_to_use = task_type if task_type is not None else existing.get("task_type", "transcribe")
        filter_fillers_to_use = filter_fillers if filter_fillers is not None else existing.get("filter_fillers", False)
        entry = {
            "id":           filename,
            "file":         filename,
            "name":         name_to_use,
            "lang":         result.get("lang", "?") if result else "?",
            "duration":     result.get("duration", "?") if result else "—",
            "duration_secs":result.get("duration_secs", 0) if result else 0,
            "words":        result.get("words", 0) if result else 0,
            "segments":     result.get("segments", 0) if result else 0,
            "mode":         model_name,
            "status":       status,
            "error":        error,
            "task_id":      task_id,
            "date":         existing.get("date") or datetime.datetime.now().strftime("%d de %b. de %Y, %H:%M"),
            # Sortable timestamp + folder, both preserved across updates
            "queued_at":    existing.get("queued_at") or time.time(),
            "folder":       folder_to_use,
            "source":       source_to_use,
            "task_type":      task_type_to_use,
            "filter_fillers": filter_fillers_to_use,
            # Pedido de edição do vídeo (None = só transcrição). Como task_type,
            # só chega no kickoff; as gravações seguintes preservam.
            # False = a pessoa escolheu "Só a transcrição" de novo: tira o pedido.
            "edicao":       (None if edicao is False
                             else edicao if edicao is not None else existing.get("edicao")),
            # Área pública: o valor já gravado manda (só /api/visibility troca);
            # na primeira gravação, vale a intenção registrada no kickoff.
            "visibility":   existing.get("visibility") or _pending_visibility(filename),
            # Timing fields (filled during transcription by _update_history_status)
            "started_at":   existing.get("started_at"),
            "completed_at": existing.get("completed_at"),
            "processing_secs": existing.get("processing_secs"),
        }
        history = [h for h in history if h.get("file") != filename]
        history.insert(0, entry)
        _atomic_write_json(HISTORY_FILE, history)

# ── Media Tracking ─────────────────────────────────────────────
def _load_media() -> list:
    if not os.path.exists(MEDIA_FILE):
        return []
    try:
        with open(MEDIA_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, ValueError):
        return []

def _save_media(filename: str, original_name: str, url: str | None = None, is_transcribed: bool = False,
                status: str = "done", force_name: bool = False,
                group: str | None = None, group_name: str | None = None,
                group_index: int | None = None):
    """Grava/atualiza uma entrada do catálogo de mídia.

    `group` liga os arquivos que vieram do MESMO link — um carrossel de 8 fotos
    são 8 arquivos de um post só. Sem isso a Biblioteca virava 8 linhas soltas
    sem nada indicando que pertencem juntas.
    """
    # Atomic read-modify-write under a single lock to prevent lost updates
    with _media_lock:
        media = _load_media()
        existing = next((m for m in media if m.get("file") == filename), {})

        path = os.path.join(UPLOAD_DIR, filename)
        size_bytes = os.path.getsize(path) if os.path.exists(path) else 0

        # Preserve the name stored on first save (the true original filename).
        # Later calls from _run_transcription pass the hashed base, which would
        # otherwise overwrite the good name. `force_name=True` overrides this —
        # used once the real media title is known after a yt-dlp download.
        name_to_use = original_name if force_name else (existing.get("name") or original_name)
        entry = {
            "id": filename,
            "file": filename,
            "name": name_to_use,
            "url": url or existing.get("url"),
            "size_bytes": size_bytes,
            "is_transcribed": is_transcribed or existing.get("is_transcribed", False),
            "status": status,
            "date": existing.get("date") or datetime.datetime.now().strftime("%d de %b. de %Y, %H:%M"),
            "queued_at": existing.get("queued_at") or time.time(),
            "folder": existing.get("folder", ""),
            # Mesma regra do history: gravado vence, senão a intenção do kickoff.
            "visibility": existing.get("visibility") or _pending_visibility(filename),
        }
        # Só grava o vínculo quando ele existe — arquivo avulso não ganha
        # campo vazio, e uma regravação (o _run_transcription salva de novo)
        # não pode apagar o grupo já registrado.
        for chave, valor in (("group", group), ("group_name", group_name),
                             ("group_index", group_index)):
            se_ja_tinha = existing.get(chave)
            if valor is not None:
                entry[chave] = valor
            elif se_ja_tinha is not None:
                entry[chave] = se_ja_tinha

        media = [m for m in media if m.get("file") != filename]
        media.insert(0, entry)

        _atomic_write_json(MEDIA_FILE, media)

def _remove_media_entry(filename: str) -> None:
    """Remove uma entrada do catálogo (sem tocar no arquivo). Usado quando um
    download finaliza com um nome/extensão diferente do provisório."""
    with _media_lock:
        media = _load_media()
        new = [m for m in media if m.get("file") != filename]
        if len(new) != len(media):
            _atomic_write_json(MEDIA_FILE, new)

def _update_history_status(filename: str, status: str,
                           error: str | None = None, **extra):
    """Patch an existing history entry in-place (no re-insert).
    Atomic read-modify-write under a single lock to prevent lost updates."""
    with _history_lock:
        history = _load_history()
        for entry in history:
            if entry.get("file") == filename:
                entry["status"] = status
                if error is not None:
                    entry["error"] = error
                entry.update(extra)
                break
        _atomic_write_json(HISTORY_FILE, history)

# ── Task tracking ──────────────────────────────────────────────
_tasks:      dict = {}
_tasks_lock        = threading.Lock()
_TERMINAL_STATES   = ("done", "error", "cancelled")
_MAX_TERMINAL_TASKS = 300   # cap so _tasks doesn't grow forever (audit finding #8)

def _prune_tasks_locked():
    """Drop the oldest terminal (done/error/cancelled) tasks once they exceed the
    cap. Active (queued/processing) tasks are always kept. Relies on dict
    insertion order — oldest terminal entries are removed first. Caller holds
    _tasks_lock."""
    terminal_ids = [tid for tid, t in _tasks.items()
                    if t.get("status") in _TERMINAL_STATES]
    excess = len(terminal_ids) - _MAX_TERMINAL_TASKS
    for tid in terminal_ids[:max(0, excess)]:
        _tasks.pop(tid, None)

def _set_task(task_id: str, **kw):
    with _tasks_lock:
        _tasks.setdefault(task_id, {}).update(kw)
        if kw.get("status") in _TERMINAL_STATES:
            _prune_tasks_locked()
    # Fora do lock: avisa o registro da API v1 (barato, nunca levanta).
    if kw.get("status") in _TERMINAL_STATES:
        _api_job_terminal(task_id)

# Teto de URLs por envio em lote. O Download Avançado já tinha o seu
# (_ADVANCED_MAX_TOTAL_ITEMS); este fluxo não herdou o cuidado.
_BATCH_MAX_ITEMS = 150

_ACTIVE_STATES = ("queued", "processing", "paused")

# Teto AGREGADO de tarefas vivas (fila + processando). O _BATCH_MAX_ITEMS limita
# só UM envio; sem este teto, vários lotes seguidos recriavam o auto-DoS de
# milhares de threads paradas no semáforo e milhares de entradas no history.json,
# e ainda empurravam as tarefas do admin para o fim da fila compartilhada.
_MAX_OPEN_TASKS = 300


def _open_task_count() -> int:
    with _tasks_lock:
        return sum(1 for t in _tasks.values() if t.get("status") in _ACTIVE_STATES)


def _assert_task_capacity(novos: int = 1) -> None:
    if _open_task_count() + max(0, int(novos)) > _MAX_OPEN_TASKS:
        raise HTTPException(429, "Há muitas transcrições ou downloads em andamento. "
                                 "Espere alguns terminarem e tente de novo.")


# ── Editor de vídeo: o pedido feito no envio ────────────────────
# "Transcrever e editar o vídeo" grava no histórico {"perfil", "ia"}; ao fim da
# transcrição o arquivo já é preparado para edição (palavras com tempo exato).
# Enquanto a edição não é encerrada, a mídia original fica protegida das
# limpezas (faxina de 7 dias, retenção automática e Armazenamento).
_PERFIS_EDICAO = {
    "adin":  "ADIN natural",     # -46 dB, respiros mantidos (padrão)
    "seco":  "Seco (NAIE)",      # -38 dB, cortes secos
    "justo": "Justo (GC)",       # corta todo silêncio acima de 0,10 s
}


def _edicao_do_form(objetivo: str | None, perfil: str | None, pausas_ia: str | None,
                    task: str | None = None) -> dict | None:
    """Campos do formulário -> pedido de edição (ou None = só transcrição).
    Quem chama o endpoint direto (API v1, testes) pode deixar os campos no
    padrão do FastAPI (objeto Form): conta como não informado."""
    objetivo, perfil, pausas_ia = (x if isinstance(x, str) else None
                                   for x in (objetivo, perfil, pausas_ia))
    objetivo = (objetivo or "transcrever").strip().lower()
    if objetivo == "transcrever":
        return None
    if objetivo != "editar":
        raise HTTPException(400, "Escolha inválida: use transcrever ou editar.")
    perfil = (perfil or "adin").strip().lower()
    if perfil not in _PERFIS_EDICAO:
        raise HTTPException(400, f"Perfil de edição inválido: {perfil!r}")
    if task == "translate":
        # O alinhamento casa o texto com o áudio: texto em inglês sobre fala
        # em português não alinha.
        raise HTTPException(400, "Para editar o vídeo, use \"Transcrever\" (não a tradução).")
    return {"perfil": perfil, "ia": (pausas_ia or "true").strip().lower() != "false"}


def _edicao_pedida(filename: str) -> dict | None:
    """O pedido de edição gravado no histórico deste arquivo, se houver."""
    for h in _load_history():
        if h.get("file") == filename:
            ed = h.get("edicao")
            return ed if isinstance(ed, dict) else None
    return None


_em_edicao_cache: dict = {"chave": None, "arquivos": frozenset()}
_em_edicao_cache_lock = threading.Lock()


def _arquivos_em_edicao() -> frozenset:
    """Arquivos com edição aberta. As limpezas perguntam isso para cada item
    do disco; reler o history.json a cada pergunta era O(n²). O conjunto é
    refeito só quando o arquivo muda (mtime + tamanho)."""
    try:
        st = os.stat(HISTORY_FILE)
        chave = (HISTORY_FILE, st.st_mtime_ns, st.st_size)
    except OSError:
        return frozenset()
    with _em_edicao_cache_lock:
        if _em_edicao_cache["chave"] == chave:
            return _em_edicao_cache["arquivos"]
    arquivos = frozenset(
        h.get("file") for h in _load_history()
        if isinstance(h.get("edicao"), dict) and not h["edicao"].get("encerrada") and h.get("file"))
    with _em_edicao_cache_lock:
        _em_edicao_cache.update(chave=chave, arquivos=arquivos)
    return arquivos


def _em_edicao(filename: str) -> bool:
    """Pedido de edição ainda aberto: a mídia original não pode ser limpa."""
    return bool(filename) and filename in _arquivos_em_edicao()


def _em_uso_ou_edicao(filename: str):
    """Trava das limpezas de mídia: em uso por uma tarefa ou em edição."""
    return _active_task_for(filename) or ("edicao-aberta" if _em_edicao(filename) else None)


def _active_task_for(filename: str) -> str | None:
    """task_id de uma tarefa viva para este arquivo, ou None.

    Serve de trava para operações destrutivas: apagar, comprimir ou re-enfileirar
    um arquivo que uma thread ainda está usando corrompe o resultado — a thread
    não sabe que o arquivo sumiu e segue gravando com o nome antigo.
    """
    if not filename:
        return None
    with _tasks_lock:
        for tid, t in _tasks.items():
            if t.get("filename") == filename and t.get("status") in _ACTIVE_STATES:
                return tid
    with _edicao_lock:   # preparar e exportar também leem a mídia e gravam no resultado
        if _edicao_jobs.get(filename, {}).get("estado") == "preparando":
            return "edicao:" + filename
        if _edicao_export_jobs.get(filename, {}).get("estado") == "exportando":
            return "exportar:" + filename
    return None

def _get_task(task_id: str) -> dict:
    # Sempre retorna um dict (vazio se a task não existe) — nunca None. O código
    # a jusante depende disso para poder chamar .get() sem checar antes.
    with _tasks_lock:
        return dict(_tasks.get(task_id, {}))

# ── Base de conhecimento: gancho pós-transcrição ───────────────
def _kb_exportar_para(filename: str) -> None:
    """Exporta para a base as pastas ativas que contêm a pasta deste arquivo.
    Nunca levanta: a base é acessório e não pode derrubar a transcrição."""
    try:
        entry = next((h for h in _load_history() if h.get("file") == filename), None)
        if not entry:
            return
        pastas = kb.pastas_para_folder(DATA_DIR, entry.get("folder") or "")
        if pastas:
            kb.exportar(DATA_DIR, KB_DIR, pastas)
    except Exception as exc:   # noqa: BLE001
        print(f"[kb] exportação pós-transcrição falhou: {exc}")

def _kb_gancho(filename: str) -> None:
    """Dispara a exportação em thread daemon (barata, mas fora do caminho crítico)."""
    try:
        threading.Thread(target=_kb_exportar_para, args=(filename,), daemon=True).start()
    except Exception as exc:   # noqa: BLE001
        print(f"[kb] não iniciou a exportação: {exc}")

def _run_transcription(task_id, file_path, filename, model_name,
                       language, task_type, do_filter):
    _thread_local.task_id = task_id
    # Um item que acabou de baixar continua "processing" com phase="download"
    # em 100% até um slot do _transcribe_sem vagar. Sem marcar essa espera, a
    # linha congelava em "Baixando 100%" — com a ETA do download já vencida —
    # e parecia travada justamente quando a fila estava cheia.
    # Uploads diretos chegam aqui como "queued" e devem permanecer assim: a UI
    # já os mostra como "Aguardando" e os chips de filtro contam por status.
    if _get_task(task_id).get("status") == "processing":
        _set_task(task_id, phase="awaiting_transcribe", phase_progress=0)
    with _transcribe_sem:
        # Early-out for tasks cancelled while still queued. The actual transcription
        # below cannot be interrupted (it's a single blocking call into Whisper), but
        # queued tasks can be skipped entirely.
        if _get_task(task_id) and _get_task(task_id).get("cancel_requested"):
            _set_task(task_id, status="cancelled", progress=0, phase="cancelled")
            return
        started_at = time.time()
        try:
            # Transition into the transcribe phase. phase_progress=0 here so the UI
            # can show a fresh "Transcrevendo 0%" right after the download phase ended.
            _set_task(task_id, status="processing", progress=10,
                      phase="transcribe", phase_progress=0, started_at=started_at)
            _update_history_status(filename, "processing", task_id=task_id,
                                   started_at=started_at)

            model = _load_model(model_name)
            _set_task(task_id, progress=25)

            pedido_edicao = _edicao_pedida(filename)
            if pedido_edicao and pedido_edicao.get("encerrada"):
                pedido_edicao = None        # edição encerrada: transcreve normal
            result = _transcribe_one(file_path, model, language, task_type,
                                     palavras=bool(pedido_edicao))
            _set_task(task_id, progress=82, phase_progress=100)

            # If user requested cancel while the (uninterruptible) transcription
            # was running, discard the result rather than committing it.
            if _get_task(task_id).get("cancel_requested"):
                _set_task(task_id, status="cancelled", progress=0, phase="cancelled",
                          completed_at=time.time())
                _update_history_status(filename, "cancelled",
                                       completed_at=time.time())
                return

            # Saving phase — brief but distinct from transcription
            _set_task(task_id, phase="saving", phase_progress=0)
            if do_filter:
                result["text"]        = _apply_filler_filter(result["text"])
                result["timestamped"] = "\n".join(
                    _apply_filler_filter(l) for l in result["timestamped"].split("\n"))

            _save_result_files(filename, result)
            completed_at   = time.time()
            processing_secs = round(completed_at - started_at, 2)
            _save_to_history(filename, result, model_name,
                             status="done", task_id=task_id)
            # Patch timing into the just-saved "done" entry
            _update_history_status(filename, "done",
                                   started_at=started_at,
                                   completed_at=completed_at,
                                   processing_secs=processing_secs)

            _set_task(task_id, status="done", progress=100, phase="done", phase_progress=100,
                      filename=filename, lang=result["lang"],
                      duration=result["duration"], words=result["words"],
                      completed_at=completed_at, processing_secs=processing_secs)
            _save_media(filename, _result_base(filename), is_transcribed=True, status="done")
            _kb_gancho(filename)
            if pedido_edicao:
                # Pediu para editar: já deixa pronto (palavras com tempo exato).
                # Roda na fila própria; um erro aqui não desfaz a transcrição.
                try:
                    _edicao_iniciar(filename, palavras=result.get("palavras"))
                except Exception as exc:  # noqa: BLE001
                    print(f"[edicao] não deu para preparar {filename}: {exc}")

        except Exception as exc:
            error_msg = str(exc)
            completed_at = time.time()
            processing_secs = round(completed_at - started_at, 2)
            _set_task(task_id, status="error", progress=0, phase="error", error=error_msg,
                      completed_at=completed_at, processing_secs=processing_secs)
            _update_history_status(filename, "error", error=error_msg,
                                   completed_at=completed_at,
                                   processing_secs=processing_secs)
            _save_media(filename, _result_base(filename), is_transcribed=False, status="error")

# ── FastAPI ────────────────────────────────────────────────────
def _reset_stale_on_boot():
    """On boot, no task is in memory, so any history entry still marked
    queued/processing is a leftover from a previous run that was interrupted by
    a restart. Mark them as errored automatically instead of waiting for someone
    to open the UI (audit finding #9)."""
    with _history_lock:
        history = _load_history()
        changed = 0
        for entry in history:
            if entry.get("status") in ("queued", "processing"):
                entry["status"] = "error"
                entry["error"]  = ("Transcrição interrompida — o servidor foi reiniciado "
                                   "durante o processamento. Envie o arquivo novamente.")
                changed += 1
        if changed:
            _atomic_write_json(HISTORY_FILE, history)

# ── Retenção dos arquivos enviados (opcional) ───────────────────
# WHISPER_UPLOADS_RETENTION_DAYS=7 apaga, a cada 6 horas, o áudio/vídeo enviado há mais de
# 7 dias. Desligado por padrão (0): no uso local o acervo é do usuário. Serve a quem guarda
# o texto em outro sistema e não quer o disco do servidor enchendo de mídia.
_RETENCAO_INTERVALO_S = 6 * 3600
_retencao_parar = threading.Event()

def _retencao_dias() -> float:
    try:
        return max(0.0, float(os.environ.get("WHISPER_UPLOADS_RETENTION_DAYS", "0") or 0))
    except ValueError:
        return 0.0

def _retencao_uploads_loop(dias: float) -> None:
    while True:
        try:
            r = storage.apagar_uploads_antigos(dias)
            if r["apagados"]:
                print(f"[retenção] {r['apagados']} arquivo(s) com mais de {dias:g} dias apagado(s), "
                      f"{r['liberados_bytes'] // (1024 * 1024)} MB liberados.")
        except Exception as exc:   # noqa: BLE001 — a limpeza nunca derruba o app
            print(f"[retenção] falhou: {type(exc).__name__}: {exc}")
        if _retencao_parar.wait(_RETENCAO_INTERVALO_S):
            return

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _reset_stale_on_boot()
    # API v1: fecha os jobs que ficaram sem aviso por causa do restart e sobe o
    # worker de webhooks (que recoloca na fila as entregas pendentes).
    try:
        _api_jobs_reconcile_on_boot()
        webhooks.start()
    except Exception as exc:   # noqa: BLE001 — nunca impedir o app de subir
        print(f"[api] webhooks/reconcile não iniciaram: {exc}")
    # Cria auth.json na primeira execução e imprime as senhas geradas uma única
    # vez no terminal — não há como recuperá-las depois, só trocar.
    created = auth.ensure_initialized()
    if created:
        _anunciar_senhas_iniciais(created)
    # Retenção automática e o apagar do Armazenamento poupam o que está em
    # uso agora e o que está em edição (o editor corta a mídia original).
    # Fica fora do try das assinaturas: uma falha lá não pode desligar a trava.
    storage.configure(em_uso=_em_uso_ou_edicao)
    # Assinaturas: liga o módulo ao pipeline e sobe o poller de fundo.
    try:
        _configure_subscriptions()
        subscriptions.start_poller()
    except Exception as exc:   # noqa: BLE001 — nunca impedir o app de subir
        print(f"[subs] poller não iniciou: {exc}")
    # Retenção dos arquivos enviados: só liga com WHISPER_UPLOADS_RETENTION_DAYS > 0.
    _dias_retencao = _retencao_dias()
    if _dias_retencao > 0:
        _retencao_parar.clear()
        threading.Thread(target=_retencao_uploads_loop, args=(_dias_retencao,),
                         daemon=True, name="retencao-uploads").start()
    # Carrosséis: injeta o pipeline do app e fecha o que ficou pendente no
    # último desligamento (jobs não sobrevivem ao reinício).
    try:
        _configure_carousel()
        carousel_store.set_base_dir(CAROUSELS_DIR)
        carousel_store.reset_stale_on_boot()
        carousel_store.purge_trash()
        carousel_identities.migrate_embedded()
    except Exception as exc:   # noqa: BLE001 — nunca impedir o app de subir
        print(f"[carrosséis] não inicializou: {type(exc).__name__}")
    # Vídeos salvos: banco SQLite (cria/migra as tabelas), categorias iniciais e
    # o que ficou "processando" no último desligamento vira erro com "Tentar de novo".
    try:
        _configure_videos()
        videos_db.set_base_dir(VIDEOS_DIR)
        videos_repo.seed_categories()
        videos_repo.reset_stale()
        _vs_dispatch()          # retoma a fila que ficou do último desligamento
        videos_git.start()      # pasta dos .md com .git → commit + push periódico
    except Exception as exc:   # noqa: BLE001 — nunca impedir o app de subir
        print(f"[vídeos salvos] não inicializou: {type(exc).__name__}: {exc}")
    # Roteiros: banco SQLite e geração interrompida no último desligamento vira erro.
    try:
        _configure_roteiros()
        roteiros_db.set_base_dir(ROTEIROS_DIR)
        roteiros_repo.reset_stale()
    except Exception as exc:   # noqa: BLE001 — nunca impedir o app de subir
        print(f"[roteiros] não inicializou: {type(exc).__name__}: {exc}")
    yield
    _retencao_parar.set()
    subscriptions.stop_poller()
    videos_git.stop()
    try:
        webhooks.stop()
        apikeys.flush()
    except Exception:   # noqa: BLE001
        pass

def _anunciar_senhas_iniciais(created: dict) -> None:
    """Mostra as senhas recém-geradas UMA vez. Num terminal, imprime. Com a saída
    redirecionada para arquivo (nohup, launchd), imprimir deixaria as senhas
    gravadas num log legível por outros usuários; então elas vão para um arquivo
    0600 em .whisper_data e só o caminho é impresso."""
    linhas = ["SENHAS DE ACESSO CRIADAS (anote — só aparecem desta vez)"]
    for role, pw in created.items():
        label = "ADMIN (você)" if role == auth.ROLE_ADMIN else "FUNCIONÁRIOS (área pública)"
        linhas.append(f"    {label:<28} {pw}")
    linhas.append("Troque quando quiser em Configurações → Área Pública.")
    if sys.stdout.isatty():
        print("\n" + "═" * 62)
        for l in linhas:
            print("  " + l)
        print("═" * 62 + "\n")
        return
    destino = os.path.join(DATA_DIR, "senhas-iniciais.txt")
    fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(linhas) + "\nApague este arquivo depois de anotar as senhas.\n")
    os.chmod(destino, 0o600)
    print(f"Senhas iniciais criadas: veja {destino} (apague depois de anotar).")


# Schema/Swagger internos desligados: a equipe (login público) veria o schema de
# TODAS as rotas internas. A documentação pública da API é a /api/v1/docs.
app = FastAPI(title="Whisper Transcritor", lifespan=_lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)

# Rotas que funcionam sem sessão — só o necessário para conseguir logar.
# ── Páginas (templates Jinja2) ─────────────────────────────────
# Uma página por tela. id: (rota, título, admin_only, script da página).
# /publicas usa o mesmo template e o mesmo script de /transcricoes: a visibilidade
# é a rota.
_PAGES = {
    "enviar": ("/enviar", "Enviar", True, "enviar"),
    "transcricoes": ("/transcricoes", "Transcrições", False, "transcricoes"),
    "publicas": ("/publicas", "Transcrições Públicas", True, "transcricoes"),
    "armazenamento": ("/armazenamento", "Armazenamento", True, "armazenamento"),
    "comprimir": ("/comprimir", "Comprimir Vídeo", True, "comprimir"),
    "assinaturas": ("/assinaturas", "Assinaturas", True, "assinaturas"),
    "redes-sociais": ("/redes-sociais", "Redes Sociais", True, "redes-sociais"),
    "download": ("/download", "Download Avançado", False, "download"),
    "biblioteca": ("/biblioteca", "Repositório de Mídia", False, "biblioteca"),
    "integracoes": ("/integracoes", "Configurações e Integrações", True, "integracoes"),
    "carrosseis": ("/carrosseis", "Carrosséis", False, "carrosseis"),
    "videos-salvos": ("/videos-salvos", "Biblioteca de conhecimento", False, "videos-salvos"),
    "roteiros": ("/roteiros", "Roteiros", False, "roteiros"),
    "editor": ("/editor", "Editor de vídeo", False, "editor"),
    "admin-ia": ("/admin/ia", "Configurações e Integrações", True, "admin-ia"),
    "configuracoes": ("/configuracoes", "Configurações e Integrações", True, "configuracoes"),
    "config-roteiros": ("/configuracoes/roteiros", "Configurações e Integrações", True, "config-roteiros"),
}
# Configurações e Integrações: uma página com abas. Cada aba tem a sua rota (links antigos
# como /admin/ia e /integracoes continuam valendo) e todas acendem o mesmo item do menu.
_CONFIG_TABS = [
    ("configuracoes", "Geral", "/configuracoes"),
    ("admin-ia", "IA: texto, imagens e transcrição", "/admin/ia"),
    ("config-roteiros", "Roteiros", "/configuracoes/roteiros"),
    ("integracoes", "API e webhooks", "/integracoes"),
]
# Aba do antigo SPA -> página que a substituiu. O nav usa a rota limpa e o
# "/?aba=<tab>" antigo (links e favoritos) redireciona para ela.
_TAB_TO_PAGE = {"send": "enviar", "transcriptions": "transcricoes", "public": "publicas",
                "storage": "armazenamento", "compress": "comprimir",
                "subs": "assinaturas", "social": "redes-sociais",
                "advanced": "download", "media": "biblioteca", "api": "integracoes",
                "carousel": "carrosseis", "saved": "videos-salvos",
                "scripts": "roteiros", "config": "configuracoes"}
# Quem não é admin e abre uma página admin-only é levado para cá (as APIs
# continuam respondendo 403; o redirect só evita um beco sem saída na tela).
_PAGE_FALLBACK = "/transcricoes"
# Telas que mostram a busca do topo e o breadcrumb de pastas.
_PAGES_WITH_SEARCH = {"transcricoes", "publicas"}

# Ícones do menu lateral (mesmos SVGs de antes, agora escritos uma vez só).
_NAV_ICONS = {
    'send': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>'),
    'transcriptions': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>'),
    'public': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>'),
    'media': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>'),
    'advanced': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="16 16 12 12 8 16"/><line x1="12" y1="12" x2="12" y2="21"/><path d="M20.39 18.39A5 5 0 0 0 18 9h-1.26A8 8 0 1 0 3 16.3"/><circle cx="18.5" cy="17.5" r="3.2"/><path d="M18.5 16.3v2.4M17.3 17.5h2.4"/></svg>'),
    'subs': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.5"/></svg>'),
    'social': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="2" width="20" height="20" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.5" cy="6.5" r="1"/></svg>'),
    'api': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>'),
    'carousel': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>'),
    'saved': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>'),
    'scripts': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg>'),
    'storage': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>'),
    'config': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>'),
    'compress': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/></svg>'),
}

def _nav_item(tab, label, card, admin_only=False, also=()):
    return {"tab": tab, "label": label, "card": card, "admin_only": admin_only,
            "icon": _NAV_ICONS[tab],
            "page": _TAB_TO_PAGE[tab],
            "pages": (_TAB_TO_PAGE[tab], *also),     # páginas em que o item fica aceso
            "href": _PAGES[_TAB_TO_PAGE[tab]][0]}

_NAV = [
    {"label": "Meu acervo", "empty_for_public": False, "items": [
        _nav_item("send", "Enviar", "card-send", True),
        _nav_item("transcriptions", "Transcrições", "card-transcriptions"),
        _nav_item("public", "Transcrições Públicas", "card-transcriptions", True),
        _nav_item("saved", "Biblioteca de conhecimento", "card-saved"),
        _nav_item("media", "Repositório de Mídia", "card-media"),
        _nav_item("compress", "Comprimir Vídeo", "card-compress", True),
    ]},
    {"label": "Trazer conteúdo", "empty_for_public": False, "items": [
        _nav_item("advanced", "Download Avançado", "card-advanced"),
        _nav_item("subs", "Assinaturas", "card-subs", True),
        _nav_item("social", "Redes Sociais", "card-social", True),
    ]},
    {"label": "Criar", "empty_for_public": False, "items": [
        _nav_item("carousel", "Carrosséis", "card-carousel"),
        _nav_item("scripts", "Roteiros", "card-scripts"),
        # Editor de vídeo pelo texto (nativo). /editor lista os arquivos prontos;
        # /editor/<arquivo> abre o editor.
        {"tab": "editor", "label": "Editor de vídeo", "card": "card-editor",
         "admin_only": False, "page": "editor", "pages": ("editor",),
         "href": "/editor",
         "icon": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><line x1="20" y1="4" x2="8.12" y2="15.88"/><line x1="14.47" y1="14.48" x2="20" y2="20"/><line x1="8.12" y1="8.12" x2="12" y2="12"/></svg>'},
    ]},
    {"label": "Ferramentas", "empty_for_public": True, "items": [
        _nav_item("storage", "Armazenamento", "card-storage", True),
        _nav_item("config", "Configurações e Integrações", "card-config", True,
                  also=[pid for pid, _l, _r in _CONFIG_TABS if pid != "configuracoes"]),
    ]},
]

_jinja = jinja2.Environment(
    loader=jinja2.FileSystemLoader(TEMPLATES_DIR),
    autoescape=False,          # fragmentos são HTML confiável; nunca interpole dado de usuário
    trim_blocks=True, lstrip_blocks=True,
)

def _asset(rel: str) -> str:
    """URL de um arquivo de static/ com ?v=<mtime>: o navegador sempre busca a
    versão nova depois de uma alteração (sem precisar de hard-reload)."""
    try:
        v = int(os.path.getmtime(os.path.join(STATIC_DIR, rel)))
    except OSError:
        v = 0
    return f"/static/{rel}?v={v}"

_jinja.globals["asset"] = _asset

def _render_page(page_id: str, role: str) -> HTMLResponse:
    """Monta a página (layout + fragmento da tela). Síncrona e sem Request, para
    poder ser chamada direto nos testes."""
    _rota, titulo, _admin_only, _script = _PAGES[page_id]
    template = "transcricoes" if page_id == "publicas" else page_id
    html = _jinja.get_template(f"pages/{template}.html").render(
        page=page_id, title=titulo, role="admin" if role == auth.ROLE_ADMIN else "public",
        nav=_NAV, show_search=page_id in _PAGES_WITH_SEARCH, config_tabs=_CONFIG_TABS)
    # O próprio HTML ficava cacheável: o navegador servia uma cópia antiga da
    # página com o JS novo. Como a página é a fonte dos IDs que o JS procura, um
    # elemento adicionado depois (um modal, um painel) simplesmente não existia
    # e o código que o buscava saía em silêncio, sem erro visível.
    return HTMLResponse(html, headers={"Cache-Control": "no-cache, must-revalidate"})

def _page_redirect_for(path: str, role, query_params=None) -> "str | None":
    """Destino do redirect quando quem não é admin abre uma página admin-only.
    /admin/ia/uso é sub-rota de /admin/ia (mesma regra)."""
    if role == auth.ROLE_ADMIN:
        return None
    if path == "/admin/ia/uso":
        return _PAGE_FALLBACK
    for _rota, _titulo, admin_only, _script in _PAGES.values():
        if admin_only and path == _rota:
            return _PAGE_FALLBACK
    return None

_OPEN_PATHS = {"/login", "/api/auth/login", "/api/auth/state", "/favicon.ico"}

def _is_open_path(path: str) -> bool:
    return path in _OPEN_PATHS or path.startswith("/static/")

# Acesso local sem senha: desligado por padrão, liga com WHISPER_LOCAL_SEM_SENHA=1.
# Não é liberação por IP: atrás do túnel (Tailscale Funnel) todo request chega
# como 127.0.0.1, então além do cliente em loopback exigimos Host local e
# nenhum cabeçalho de proxy. Quem publica o app num túnel NÃO deve ligar isso.
_LOOPBACK_IPS = {"127.0.0.1", "::1"}
_LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}
_PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto",
                  "forwarded", "x-real-ip", "tailscale-user-login")

def _acesso_local_sem_senha(client_host: str | None, headers) -> bool:
    if os.environ.get("WHISPER_LOCAL_SEM_SENHA") != "1":
        return False
    if client_host not in _LOOPBACK_IPS:
        return False
    if any(headers.get(h) for h in _PROXY_HEADERS):
        return False
    host = (headers.get("host") or "").strip().lower()
    nome = host[1:].split("]", 1)[0] if host.startswith("[") else host.rsplit(":", 1)[0]
    return nome in _LOCAL_HOSTNAMES

# ── Envelope de erro da API v1 ─────────────────────────────────
_V1_ERROR_CODES = {
    400: "invalid_request", 401: "unauthenticated", 403: "forbidden",
    404: "not_found", 405: "method_not_allowed", 409: "conflict",
    413: "payload_too_large", 422: "validation_error", 429: "rate_limited",
    500: "internal_error", 503: "unavailable",
}

def _is_v1_path(path: str) -> bool:
    return path.startswith("/api/v1/")

def _v1_error(status: int, code: "str | None", message: str,
              headers: "dict | None" = None, request_id: "str | None" = None) -> JSONResponse:
    """Resposta de erro no formato estável da v1:
    {"error": {"code", "message", "status", "request_id"}} + X-Request-Id."""
    rid = request_id or uuid.uuid4().hex
    h = dict(headers or {})
    h["X-Request-Id"] = rid
    return JSONResponse(
        {"error": {"code": code or _V1_ERROR_CODES.get(status, "error"),
                   "message": message, "status": status, "request_id": rid}},
        status_code=status, headers=h)

def _guard_error(path: str, status: int, message: str, code: "str | None" = None,
                 headers: "dict | None" = None) -> JSONResponse:
    """Erro do middleware: envelope v1 em /api/v1/*, {"detail"} no resto."""
    if _is_v1_path(path):
        return _v1_error(status, code, message, headers)
    return JSONResponse({"detail": message}, status_code=status, headers=headers)

@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
    if _is_v1_path(request.url.path):
        return _v1_error(exc.status_code, getattr(exc, "code", None), str(exc.detail), exc.headers)
    return await fastapi_http_exception_handler(request, exc)

@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request: Request, exc: RequestValidationError):
    if _is_v1_path(request.url.path):
        erros = exc.errors()
        resumo = "; ".join(
            f"{'.'.join(str(x) for x in e.get('loc', ()) if x != 'body')}: {e.get('msg', '')}"
            for e in erros[:5]) or "Requisição inválida"
        return _v1_error(422, "validation_error", resumo)
    return await fastapi_validation_exception_handler(request, exc)

# ── Middleware: bearer (API) + cookie (navegador) ──────────────
_QUERY_KEY_NAMES = ("api_key", "access_token", "token", "key")
_V1_CREATE_PATHS = {"/api/v1/transcriptions", "/api/v1/transcriptions/from-url"}
_BEARER_FORBIDDEN_PREFIXES = ("/api/auth/", "/api/integracoes/", "/api/admin/ia",
                              "/api/carousel",   # cobre também -share e -identities
                              "/api/videos-salvos",
                              "/api/roteiros",
                              # /api/storage é tela de administração do navegador: uma
                              # chave de API chegava por ela ao que é proibido em
                              # /api/carousel e /api/videos-salvos (apagar carrosséis,
                              # ai.json, o banco de vídeos, webhooks.json).
                              "/api/storage")
_COOKIE_ADMIN_ONLY_PREFIXES = ("/api/v1/", "/api/integracoes/")

def _query_tem_chave(params) -> bool:
    """Chave de API na query string é recusada: vazaria em log/histórico/proxy."""
    for nome in _QUERY_KEY_NAMES:
        for v in params.getlist(nome):
            if (v or "").startswith("wt_"):
                return True
    return False

def _v1_upload_grande(request: Request) -> "JSONResponse | None":
    """413 cedo, pelo Content-Length, ANTES de o multipart ser lido e gravado."""
    if request.method != "POST" or request.url.path.rstrip("/") != "/api/v1/transcriptions":
        return None
    try:
        cl = int(request.headers.get("content-length") or 0)
    except ValueError:
        return None
    if cl > MAX_UPLOAD_BYTES + 1024 * 1024:
        return _v1_error(413, "payload_too_large",
                         f"O envio excede o limite de {MAX_UPLOAD_BYTES // (1024 * 1024)} MB. "
                         "Para arquivos grandes use POST /api/v1/transcriptions/from-url.")
    return None

def _eh_criacao(request: Request) -> bool:
    if request.method != "POST":
        return False
    p = request.url.path.rstrip("/")
    return p in _V1_CREATE_PATHS or p in ("/api/transcribe", "/api/transcribe-url",
                                          "/api/transcribe-existing")

@app.middleware("http")
async def _auth_and_csrf_guard(request: Request, call_next):
    """Porteiro único: bearer (API) ou cookie de sessão (navegador).

    Bearer: qualquer header Authorization leva SÓ pelo caminho da chave — o
    cookie é ignorado, sem fallback, então um bearer inválido nunca vira sessão.
    Dispensar o CSRF aqui é seguro: o navegador não envia Authorization
    cross-site sem preflight CORS, e o app não tem CORS.

    Cookie — CSRF (audit finding #3): em métodos que mudam estado, o
    Origin/Referer tem que apontar para o próprio host da requisição. O host vem
    do header Host — o navegador não deixa uma página em evil.com falsificar
    isso — então o app continua protegido depois de publicado num
    domínio/túnel, sem precisar manter uma lista fixa de domínios.

    Autenticação: sem credencial válida, nada é servido além de /login e dos
    estáticos. Não existe liberação por IP de propósito — atrás de um túnel
    (Tailscale Funnel) TODO request chega como 127.0.0.1, então confiar no IP
    daria acesso de administrador para a internet inteira. A única exceção é
    opcional e mais estreita que o IP: ver `_acesso_local_sem_senha`."""
    path = request.url.path
    request.state.api_key_id = None

    if not _host_permitido(request.headers.get("host", "")):
        return JSONResponse({"detail": "Host não permitido."}, status_code=421)

    if _query_tem_chave(request.query_params):
        return _guard_error(path, 400, "Chave de API na URL não é aceita; "
                            "envie no header Authorization: Bearer.", "invalid_request")

    authz = request.headers.get("authorization")
    if authz is not None:
        bearer_hdr = {"WWW-Authenticate": "Bearer"}
        if not path.startswith("/api/"):
            return _guard_error(path, 401, "Credencial inválida.", None, bearer_hdr)
        scheme, _, cred = authz.partition(" ")
        if scheme.lower() != "bearer":
            return _guard_error(path, 401, "Use Authorization: Bearer <chave>.", None, bearer_hdr)
        kid = apikeys.verify(cred.strip())
        if kid is None:
            espera = apikeys.invalid_locked_for()
            if espera:
                return _guard_error(path, 429, "Muitas chaves inválidas. Aguarde e tente de novo.",
                                    "rate_limited", {"Retry-After": str(espera)})
            apikeys.record_invalid()
            return _guard_error(path, 401, "Chave de API inválida ou revogada.", None, bearer_hdr)
        if path.startswith(_BEARER_FORBIDDEN_PREFIXES):
            return _guard_error(path, 403, "Esta rota exige a sessão do navegador, não chave de API.")
        ok, retry = apikeys.check_rate(kid, is_create=_eh_criacao(request))
        if not ok:
            return _guard_error(path, 429, "Limite de requisições excedido.",
                                "rate_limited", {"Retry-After": str(retry)})
        request.state.role = auth.ROLE_ADMIN
        request.state.api_key_id = kid
        grande = _v1_upload_grande(request)
        if grande is not None:
            return grande
        resp = await call_next(request)
        try:
            apikeys.touch(kid, request.method, path, resp.status_code)
        except Exception:
            pass
        return resp

    # ── fluxo por cookie ──
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        src = request.headers.get("origin") or request.headers.get("referer")
        if src:
            allowed = set(ALLOWED_ORIGIN_HOSTS)
            own_host = request.headers.get("host")
            if own_host:
                allowed.add(own_host)
            if urlparse(src).netloc not in allowed:
                return _guard_error(path, 403, "Origem não permitida (CSRF)")

    role = auth.role_for_token(request.cookies.get(auth.COOKIE_NAME))
    cliente = getattr(request, "client", None)
    if role is None and _acesso_local_sem_senha(
            cliente.host if cliente else None, request.headers):
        role = auth.ROLE_ADMIN
    request.state.role = role

    if role is None and not _is_open_path(path):
        if path.startswith("/api/"):
            return _guard_error(path, 401, "Não autenticado")
        return RedirectResponse("/login", status_code=303)

    # A aba Redes Sociais é ferramenta de administração (usa a sessão logada do
    # Instagram do dono via ego-lite) e não faz parte da Área Pública. O bloqueio
    # é por prefixo, aqui, e não endpoint por endpoint: assim um /api/social/*
    # novo já nasce fechado para a equipe, sem depender de ninguém lembrar.
    #
    # Carrosséis (v2) abrem para a equipe: cada papel vê os próprios (checagem de
    # dono nas rotas). Já as Configurações de IA (chaves, prompts, preços, uso de
    # todos) são só do administrador — fechadas aqui por prefixo.
    if role != auth.ROLE_ADMIN and (path.startswith("/api/social/")
                                    or path == "/api/admin/ia"
                                    or path.startswith("/api/admin/ia/")
                                    or path.startswith("/api/roteiros/admin")):
        return JSONResponse({"detail": "Apenas o administrador pode fazer isso."},
                            status_code=403)

    # API v1 e gerenciamento de integrações: só admin (a equipe nunca).
    if role != auth.ROLE_ADMIN and path.startswith(_COOKIE_ADMIN_ONLY_PREFIXES):
        return _guard_error(path, 403, "Apenas o administrador pode fazer isso.")

    dest = _page_redirect_for(path, role, request.query_params)
    if dest:
        return RedirectResponse(dest, status_code=303)

    grande = _v1_upload_grande(request)
    if grande is not None:
        return grande
    return await call_next(request)

# Registrado DEPOIS do porteiro de autenticação: no Starlette o último
# middleware registrado é o mais externo, então estes cabeçalhos valem também
# para as respostas 401/403/421 que o porteiro devolve sozinho.
@app.middleware("http")
async def _cabecalhos_de_seguranca(request: Request, call_next):
    """Em toda resposta: nosniff (o navegador nunca "adivinha" HTML/SVG num
    arquivo servido por tipo genérico) e SAMEORIGIN (as telas não podem ser
    embutidas por outro site para clickjacking). Rotas que já definem o próprio
    valor mantêm o delas."""
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return resp


def _cookie_is_secure(request: Request) -> bool:
    """Marca o cookie como Secure quando a página está em HTTPS.

    Atrás do túnel o uvicorn vê http (o TLS termina no proxy), então olhamos o
    X-Forwarded-Proto. E se o acesso NÃO é local, tratamos como HTTPS de todo
    jeito: um túnel só serve https, e é justamente o caso em que o cookie
    precisa da proteção — se ficasse sem Secure, um downgrade para http
    conseguiria carregá-lo."""
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto:
        return proto == "https"
    if request.url.scheme == "https":
        return True
    host = (request.headers.get("host") or "").split(":")[0].lower()
    return host not in ("127.0.0.1", "localhost", "::1", "[::1]", "")

# ── Login / sessão ─────────────────────────────────────────────
@app.get("/login", response_class=HTMLResponse)
async def serve_login(request: Request):
    # Já logado? Não faz sentido mostrar o formulário.
    if getattr(request.state, "role", None):
        return RedirectResponse("/", status_code=303)
    with open(LOGIN_FILE, encoding="utf-8") as f:
        return f.read()

@app.get("/api/auth/state")
async def api_auth_state(request: Request):
    """Usado pela tela de login para avisar de bloqueio por tentativas erradas."""
    return {"authenticated": bool(getattr(request.state, "role", None)),
            "locked_for": auth.login_locked_for()}

@app.post("/api/auth/login")
async def api_auth_login(request: Request, password: str = Form(...)):
    # A senha correta SEMPRE entra, mesmo durante o "esfriamento": assim um
    # anônimo mandando senhas erradas não consegue trancar o login de todo mundo
    # (o bloqueio global negava até a senha certa). O freio contra força bruta é
    # o custo do PBKDF2 (serializado) somado ao 429 nas tentativas erradas.
    # PBKDF2 (260k rodadas) numa thread: no handler async ele travava o servidor
    # inteiro ~0,3 s por tentativa. role_for_password serializa as checagens.
    role = await run_in_threadpool(auth.role_for_password, password or "")
    if not role:
        auth.record_login_failure()
        locked = auth.login_locked_for()
        if locked:
            raise HTTPException(429, f"Muitas tentativas erradas. Tente de novo em "
                                     f"{max(1, locked // 60)} min.")
        raise HTTPException(401, "Senha incorreta.")
    auth.record_login_success()
    token = auth.create_session(role)
    resp = JSONResponse({"ok": True, "role": role})
    resp.set_cookie(auth.COOKIE_NAME, token, max_age=auth.SESSION_TTL_SECS,
                    httponly=True, samesite="lax", secure=_cookie_is_secure(request),
                    path="/")
    return resp

@app.post("/api/auth/logout")
async def api_auth_logout(request: Request):
    auth.destroy_session(request.cookies.get(auth.COOKIE_NAME))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE_NAME, path="/")
    return resp

@app.get("/api/me")
async def api_me(request: Request):
    """Quem sou eu — o frontend usa isso para decidir o que mostrar."""
    role = _role_of(request)
    return {
        "role":     role,
        "is_admin": role == auth.ROLE_ADMIN,
        "sessions": {"public": auth.active_session_count(auth.ROLE_PUBLIC),
                     "admin":  auth.active_session_count(auth.ROLE_ADMIN)}
                    if role == auth.ROLE_ADMIN else None,
    }

@app.post("/api/auth/password")
async def api_auth_set_password(request: Request,
                                target: str = Form(...),
                                password: str = Form(...)):
    """Troca a senha do admin ou da área pública. Só o admin pode.

    Trocar a senha derruba todas as sessões ativas daquele papel — é assim que
    se revoga o acesso de um funcionário que saiu."""
    _require_admin(request)
    if target not in (auth.ROLE_ADMIN, auth.ROLE_PUBLIC):
        raise HTTPException(400, "Alvo inválido")
    try:
        auth.set_password(target, password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    resp = JSONResponse({"ok": True, "target": target})
    if target == auth.ROLE_ADMIN:
        # A própria sessão do admin acabou de ser revogada — reemite uma nova
        # para ele não ser expulso da tela que acabou de usar.
        resp.set_cookie(auth.COOKIE_NAME, auth.create_session(auth.ROLE_ADMIN),
                        max_age=auth.SESSION_TTL_SECS, httponly=True, samesite="lax",
                        secure=_cookie_is_secure(request), path="/")
    return resp

@app.post("/api/auth/revoke-public")
async def api_auth_revoke_public(request: Request):
    """Desconecta todos os funcionários agora, sem trocar a senha."""
    _require_admin(request)
    return {"ok": True, "revoked": auth.destroy_sessions_for_role(auth.ROLE_PUBLIC)}

# ── Publicar / despublicar ─────────────────────────────────────
@app.post("/api/visibility")
async def api_set_visibility(request: Request,
                             files: str = Form(...),
                             visibility: str = Form(...)):
    """Marca itens como públicos ou privados. Só o admin.

    `files` é uma lista de nomes de arquivo separados por `\\n`. Os DOIS catálogos
    são atualizados para o mesmo arquivo: publicar uma transcrição sem publicar a
    mídia deixaria o funcionário lendo o texto mas sem conseguir abrir o vídeo."""
    _require_admin(request)
    if visibility not in (VIS_PUBLIC, VIS_PRIVATE):
        raise HTTPException(400, "Visibilidade inválida")
    wanted = {f.strip() for f in (files or "").split("\n") if f.strip()}
    if not wanted:
        raise HTTPException(400, "Nenhum arquivo informado")

    changed = 0
    with _history_lock:
        history = _load_history()
        touched = False
        for entry in history:
            if entry.get("file") in wanted and _vis_of(entry) != visibility:
                entry["visibility"] = visibility
                touched = True
                changed += 1
        if touched:
            _atomic_write_json(HISTORY_FILE, history)
    with _media_lock:
        media = _load_media()
        touched = False
        for entry in media:
            if entry.get("file") in wanted and _vis_of(entry) != visibility:
                entry["visibility"] = visibility
                touched = True
        if touched:
            _atomic_write_json(MEDIA_FILE, media)

    # Um item publicado no meio de uma transcrição ainda em curso: mantém a
    # intenção alinhada para as gravações que a thread ainda vai fazer.
    for f in wanted:
        _mark_pending_visibility(f, visibility)
    return {"ok": True, "visibility": visibility, "changed": changed}

# Serve CSS / JS / fonts locally so the UI works offline and avoids CDN dependency.
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# ── Endereço antigo do editor (Rescript, removido em 28/11/26) ──
# Favoritos e links /editor-texto?arquivo=X vão para o editor nativo.
@app.get("/editor-texto")
async def pagina_editor_texto_antiga(arquivo: str = ""):
    if arquivo:
        try:
            return RedirectResponse("/editor/" + quote(_safe_filename(arquivo), safe=""), status_code=301)
        except HTTPException:
            pass
    return RedirectResponse("/editor", status_code=301)


# ── Editor nativo · Parte A: preparar para edição ──────────────
# Palavras com o tempo exato (alinhador CTC + volume) e o volume do áudio,
# gravados ao lado da transcrição (results/<base>/<base>_palavras.json e
# _volume.npy). Some junto quando a transcrição é apagada.
# Plano completo: docs/PLANO-editor-por-texto.md.
_edicao_lock = threading.Lock()
_edicao_jobs: dict = {}     # filename -> {estado, progresso, etapa, erro, resumo}


def _edicao_estado_leve(filename: str) -> str:
    """Só o estado (para a lista): não abre o arquivo de palavras, que num
    vídeo longo passa de 1 MB."""
    with _edicao_lock:
        est = (_edicao_jobs.get(filename) or {}).get("estado")
    if est in ("preparando", "erro"):
        return est
    if _active_task_for(filename):
        return "nao_preparado"      # transcrevendo de novo: o preparado antigo não vale
    base = _result_base(filename)
    if os.path.isfile(os.path.join(RESULTS_DIR, base, f"{base}_palavras.json")):
        return "pronto"
    return est or "nao_preparado"


def _edicao_status(filename: str) -> dict:
    with _edicao_lock:
        job = dict(_edicao_jobs.get(filename) or {})
    if job.get("estado") == "preparando":
        return job
    base = _result_base(filename)
    from edicao import preparar as _prep
    dados = _prep.ler(os.path.join(RESULTS_DIR, base), base)
    if dados:
        return {"estado": "pronto", "progresso": 1.0, "metodo": dados.get("metodo"),
                "total": len(dados.get("palavras") or []), "duracao": dados.get("duracao"),
                "criado": dados.get("criado"), "fontes": dados.get("fontes")}
    if job.get("estado") == "erro":
        return job
    return {"estado": "nao_preparado"}


def _edicao_rodar(filename: str, midia: str, resultado: dict, base: str,
                  palavras: list | None = None) -> None:
    from edicao import preparar as _prep

    def _prog(frac: float, etapa: str):
        with _edicao_lock:
            j = _edicao_jobs.get(filename)
            if j is not None:
                j["progresso"], j["etapa"] = round(frac, 3), etapa
    try:
        with _edit_sem:
            _prog(0.0, "Começando")
            resumo = _prep.preparar(midia, resultado, os.path.join(RESULTS_DIR, base), base,
                                    progresso=_prog, palavras_iniciais=palavras)
        # Prévia leve para a tela (vídeo): faz parte de preparar. Falhar aqui não
        # impede editar — a página gera de novo quando abrir.
        try:
            _edicao_gerar_previa(filename, midia)
        except Exception as e:  # noqa: BLE001
            print(f"[edicao] prévia de {filename} não saiu: {e}")
        # Palavras novas = índices novos: o que estava apagado/aceito apontaria
        # para outras palavras. A edição recomeça do zero (o pedido continua).
        # Vale também para a edição de cada corte viral (os cortes em si ficam:
        # são faixas de tempo, que o realinhamento não muda).
        pasta_res = os.path.join(RESULTS_DIR, base)
        for nome in os.listdir(pasta_res) if os.path.isdir(pasta_res) else []:
            if re.match(re.escape(base) + r"_(edicao|plano)(_c\d+)?\.json$", nome):
                try:
                    os.remove(os.path.join(pasta_res, nome))
                except OSError:
                    pass
        with _edicao_lock:
            _edicao_jobs.pop(filename, None)
        print(f"[edicao] {filename} preparado: {resumo}")
    except Exception as e:  # noqa: BLE001 — erro vira estado legível na tela
        print(f"[edicao] erro ao preparar {filename}: {e}")
        with _edicao_lock:
            _edicao_jobs[filename] = {"estado": "erro", "erro": "Não deu para preparar este "
                                      "arquivo para edição. Veja o log do servidor."}


def _edicao_iniciar(filename: str, palavras: list | None = None) -> dict:
    """Põe o arquivo na fila de preparação. Levanta HTTPException se não dá.
    `palavras`: as que a transcrição acabou de produzir (tempo por palavra do
    Whisper), ponto de partida melhor que o tempo de cada trecho."""
    midia = os.path.join(UPLOAD_DIR, filename)
    if os.path.commonpath([os.path.realpath(midia), os.path.realpath(UPLOAD_DIR)]) != os.path.realpath(UPLOAD_DIR):
        raise HTTPException(400, "Filename inválido")
    if not os.path.isfile(midia):
        raise HTTPException(409, "O arquivo original foi apagado. Envie o vídeo de novo "
                                 "para editar.")
    base = _result_base(filename)
    cam_json = os.path.join(RESULTS_DIR, base, f"{base}.json")
    try:
        with open(cam_json, encoding="utf-8") as f:
            resultado = json.load(f)
    except (OSError, ValueError):
        raise HTTPException(409, "Este arquivo ainda não tem transcrição.")
    with _edicao_lock:
        if _edicao_jobs.get(filename, {}).get("estado") == "preparando":
            return dict(_edicao_jobs[filename])
    tarefa = _active_task_for(filename)
    if tarefa and palavras is None:
        raise HTTPException(409, "Este arquivo ainda está sendo processado.")
    try:
        _barra_demuxer_perigoso(midia)
    except ValueError:
        raise HTTPException(400, "Formato de mídia não suportado.")
    with _edicao_lock:
        if _edicao_jobs.get(filename, {}).get("estado") == "preparando":
            return dict(_edicao_jobs[filename])
        _edicao_jobs[filename] = {"estado": "preparando", "progresso": 0.0, "etapa": "Na fila"}
    threading.Thread(target=_edicao_rodar, args=(filename, midia, resultado, base, palavras),
                     daemon=True, name=f"edicao-{base[:20]}").start()
    return _edicao_status(filename)


@app.get("/api/edicao/{filename}")
async def api_edicao_status(filename: str, request: Request, incluir_palavras: int = 0):
    """Estado da preparação e o pedido feito no envio. Com ?incluir_palavras=1 e
    pronto, devolve as palavras e os sons sem palavra."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    st = _edicao_status(filename)
    st["pedido"] = _edicao_pedida(filename)
    if incluir_palavras and st.get("estado") == "pronto":
        from edicao import preparar as _prep
        base = _result_base(filename)
        dados = _prep.ler(os.path.join(RESULTS_DIR, base), base) or {}
        st["palavras"] = dados.get("palavras") or []
        st["sons"] = dados.get("sons") or []
        st["limiar_db"] = dados.get("limiar_db")
    return st


@app.post("/api/edicao/{filename}/preparar")
async def api_edicao_preparar(filename: str, request: Request):
    """Prepara um arquivo já transcrito para edição (não transcreve de novo)."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    st = _edicao_iniciar(filename)
    # Preparar é pedir para editar: registra o pedido (protege o original das
    # limpezas) se o arquivo não veio marcado no envio, ou reabre um encerrado.
    with _history_lock:
        history = _load_history()
        entry = next((h for h in history if h.get("file") == filename), None)
        if entry is not None:
            ed = dict(entry.get("edicao") or {"perfil": "adin", "ia": True})
            ed.pop("encerrada", None)
            if entry.get("edicao") != ed:
                entry["edicao"] = ed
                _atomic_write_json(HISTORY_FILE, history)
    return {"ok": True, **st}


@app.post("/api/edicao/{filename}/encerrar")
async def api_edicao_encerrar(filename: str, request: Request, reabrir: int = 0):
    """Encerra (ou reabre) a edição. Encerrada, a mídia original volta a poder
    ser limpa pela faxina; as palavras preparadas continuam salvas."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    with _history_lock:
        history = _load_history()
        entry = next((h for h in history if h.get("file") == filename), None)
        if entry is None:
            raise HTTPException(404, "Arquivo não encontrado")
        if not isinstance(entry.get("edicao"), dict) and not reabrir:
            raise HTTPException(409, "Este arquivo não está em edição.")
        ed = dict(entry.get("edicao") or {"perfil": "adin", "ia": True})
        if reabrir:
            ed.pop("encerrada", None)
        else:
            ed["encerrada"] = True
        entry["edicao"] = ed
        _atomic_write_json(HISTORY_FILE, history)
    return {"ok": True, "edicao": ed}


# ── Editor nativo · Parte C: plano de cortes e exportação ──────
# Estado da edição (o que a pessoa apagou, aceitou, travou) e o plano calculado
# ficam ao lado da transcrição; os arquivos exportados (MP4, legenda, EDL,
# FCPXML) ficam em .whisper_data/edicao/<base>/.
EDICAO_DIR = os.path.join(DATA_DIR, "edicao")
_EDICAO_FORMATOS = {"mp4", "whatsapp", "srt", "vtt", "edl", "fcpxml"}
_EDICAO_CAMPOS = {"perfil", "ia", "apagadas", "sugestoes_aceitas", "sugestoes_recusadas",
                  "decisoes_pausa", "sem_cortes_de"}
_edicao_export_jobs: dict = {}      # filename -> {estado, progresso, etapa, erro, arquivos}
_volume_cache: dict = {"chave": None, "volume": None}
_volume_cache_lock = threading.Lock()
_plano_locks: dict = {}          # um cálculo de plano por arquivo de cada vez
_plano_locks_lock = threading.Lock()


def _edicao_caminho(filename: str, sufixo: str, corte: int | None = None) -> str:
    """results/<base>/<base>_<sufixo>.json; cada corte viral tem os seus
    (<sufixo>_c<id>): estado e plano próprios, a mesma mídia e as mesmas palavras."""
    base = _result_base(filename)
    if corte is not None:
        sufixo = f"{sufixo}_c{int(corte)}"
    return os.path.join(RESULTS_DIR, base, f"{base}_{sufixo}.json")


def _edicao_cortes(filename: str) -> dict:
    return _edicao_ler_json(_edicao_caminho(filename, "cortes")) or {"cortes": []}


def _edicao_corte(filename: str, corte: int | None) -> dict | None:
    """O corte viral pedido (404 se não existe); None = o vídeo inteiro."""
    if corte is None:
        return None
    for c in _edicao_cortes(filename).get("cortes") or []:
        if c.get("id") == int(corte):
            return c
    raise HTTPException(404, "Este corte não existe mais.")


def _edicao_ler_json(caminho: str) -> dict | None:
    try:
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _edicao_volume(midia: str):
    """Medidor de volume do áudio da mídia (soma acumulada, ~8 bytes por
    amostra a 16 kHz: ~460 MB por hora). Cache de 1 arquivo: recalcular o plano
    a cada clique não pode decodificar uma aula de 1 h toda vez. A decodificação
    roda na fila de edição (é o pico de memória)."""
    from edicao import audio as _au, silencio as _si
    st = os.stat(midia)
    chave = (midia, st.st_mtime_ns, st.st_size)
    with _volume_cache_lock:
        if _volume_cache["chave"] == chave:
            return _volume_cache["volume"]
    with _edit_sem:
        vol = _si.Volume(_au.carregar(midia), 16000)
    with _volume_cache_lock:
        _volume_cache.update(chave=chave, volume=vol)
    return vol


def _edicao_lock_de(filename: str) -> threading.Lock:
    with _plano_locks_lock:
        return _plano_locks.setdefault(filename, threading.Lock())


def _edicao_estado(filename: str, corte: int | None = None) -> dict:
    pedido = _edicao_pedida(filename) or {}
    est = _edicao_ler_json(_edicao_caminho(filename, "edicao", corte)) or {}
    est.setdefault("perfil", pedido.get("perfil", "adin"))
    est.setdefault("ia", bool(pedido.get("ia", True)))
    est.setdefault("apagadas", [])
    est.setdefault("sugestoes_aceitas", None)
    est.setdefault("sugestoes_recusadas", [])
    est.setdefault("decisoes_pausa", {})
    est.setdefault("sem_cortes_de", None)
    est.setdefault("ia_decisoes", {})
    return est


def _edicao_validar_estado(novo: dict) -> dict:
    out = {}
    for k, v in (novo or {}).items():
        if k not in _EDICAO_CAMPOS:
            continue
        if k == "perfil":
            if v not in _PERFIS_EDICAO:
                raise HTTPException(400, f"Perfil de edição inválido: {v!r}")
        elif k == "ia":
            v = bool(v)
        elif k in ("apagadas", "sugestoes_recusadas") or (k == "sugestoes_aceitas" and v is not None):
            if not isinstance(v, list) or len(v) > 200000 or not all(isinstance(i, int) for i in v):
                raise HTTPException(400, f"{k} deve ser uma lista de números")
        elif k == "decisoes_pausa":
            if not isinstance(v, dict) or len(v) > 20000:
                raise HTTPException(400, "decisoes_pausa inválido")
            limpo = {}
            for c, d in v.items():
                if not isinstance(d, dict) or d.get("decisao") not in ("cortar", "encurtar", "manter"):
                    continue
                alvo = None
                if d["decisao"] == "encurtar":
                    try:
                        alvo = float(d.get("alvo") if d.get("alvo") is not None else 0.6)
                    except (TypeError, ValueError):
                        raise HTTPException(400, "alvo da pausa deve ser um número")
                    if not math.isfinite(alvo):
                        raise HTTPException(400, "alvo da pausa inválido")
                    alvo = min(max(alvo, 0.1), 1.5)
                limpo[str(c)[:16]] = {"decisao": d["decisao"], "alvo": alvo}
            v = limpo
        elif k == "sem_cortes_de" and v is not None:
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise HTTPException(400, "sem_cortes_de deve ser um número")
            if not math.isfinite(v) or v < 0:
                raise HTTPException(400, "sem_cortes_de inválido")
        out[k] = v
    return out


def _edicao_calcular(filename: str, estado: dict, usar_ia: bool, usuario: str,
                     corte: dict | None = None) -> dict:
    from edicao import conferir as _conf, cortes as _cortes, ia as _ia, preparar as _prep
    base = _result_base(filename)
    dados = _prep.ler(os.path.join(RESULTS_DIR, base), base)
    if not dados:
        raise HTTPException(409, "Prepare o arquivo para edição primeiro.")
    midia = os.path.join(UPLOAD_DIR, filename)
    if not os.path.isfile(midia):
        raise HTTPException(409, "O arquivo original foi apagado. Envie o vídeo de novo para editar.")
    info = _conf.sondar(midia)
    fps = info.get("fps") or __import__("fractions").Fraction(30000, 1001)
    volume = _edicao_volume(midia)
    cache_ia = estado.setdefault("ia_decisoes", {})

    def julgar(ps):
        """Decisões da IA ficam guardadas por pausa: recalcular o plano (cada
        palavra apagada) não chama a IA de novo para o que ela já decidiu."""
        reaproveitadas = 0
        for p in ps:
            dec = cache_ia.get(p["chave"]) if p.get("duvidosa") else None
            if dec:
                p.update(decisao=dec["decisao"], alvo=dec.get("alvo"), motivo=dec.get("motivo", ""),
                         fonte="ia", duvidosa=False)
                reaproveitadas += 1
        if not usar_ia:
            return None
        res = _ia.julgar(ps, usuario=usuario)
        for p in ps:
            if p.get("fonte") == "ia":
                cache_ia[p["chave"]] = {"decisao": p["decisao"], "alvo": p.get("alvo"),
                                        "motivo": p.get("motivo", "")}
        return {**(res or {}), "reaproveitadas": reaproveitadas}
    plano = _cortes.montar(
        som=None, volume=volume, sr=16000, palavras=dados["palavras"], duracao=dados["duracao"],
        fps=float(fps),
        perfil_id=estado["perfil"], sons=dados.get("sons") or [],
        limiar_db=dados.get("limiar_db") or -46.0, apagadas=estado["apagadas"],
        sugestoes_aceitas=estado["sugestoes_aceitas"],
        sugestoes_recusadas=estado["sugestoes_recusadas"],
        decisoes_pausa=estado["decisoes_pausa"], sem_cortes_de=estado["sem_cortes_de"],
        trechos=corte["trechos"] if corte else None, julgar_pausas=julgar)
    plano.update(fps=[fps.numerator, fps.denominator], vfr=bool(info.get("vfr")),
                 tem_video=bool(info.get("tem_video")), tem_audio=bool(info.get("tem_audio", True)),
                 palavras_criado=dados.get("criado"), largura=info.get("largura"),
                 altura=info.get("altura"), corte=(corte or {}).get("id"),
                 criado=datetime.datetime.now().isoformat(timespec="seconds"))
    if plano.get("ia") is None and estado.get("ia") and not usar_ia:
        plano["ia"] = {"enviadas": 0, "decididas": 0,
                       "erro": "A análise por IA é feita pelo administrador."}
    return plano


def _edicao_previa_caminho(filename: str) -> str:
    return os.path.join(_edicao_saida_dir(filename), ".previa.mp4")


_previa_lock = threading.Lock()
_previas_em_curso: set = set()


def _edicao_gerar_previa(filename: str, midia: str) -> str | None:
    """Gera a prévia 720p (só vídeo). Devolve o caminho ou None se for áudio."""
    from edicao import conferir as _conf, previa as _prev
    if not _conf.sondar(midia).get("tem_video"):
        return None
    destino = _edicao_previa_caminho(filename)
    with _previa_lock:
        if filename in _previas_em_curso:
            return None
        _previas_em_curso.add(filename)
    try:
        with _compress_sem:
            return _prev.gerar(midia, destino)
    finally:
        with _previa_lock:
            _previas_em_curso.discard(filename)


@app.get("/api/edicao/{filename}/previa")
async def api_edicao_previa(filename: str, request: Request):
    """O que a tela toca: a prévia 720p do vídeo ou, para áudio, o próprio
    original. Se a prévia ainda não existe, começa a gerar em segundo plano e
    responde 202 (a página tenta de novo). Suporta Range."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    midia = os.path.join(UPLOAD_DIR, filename)
    if not os.path.isfile(midia):
        raise HTTPException(404, "O arquivo original foi apagado.")
    caminho = _edicao_previa_caminho(filename)
    if os.path.isfile(caminho):
        return FileResponse(caminho, media_type="video/mp4")
    from edicao import conferir as _conf
    info = await run_in_threadpool(_conf.sondar, midia)
    if not info.get("tem_video"):
        import mimetypes
        tipo = mimetypes.guess_type(midia)[0] or "application/octet-stream"
        return FileResponse(midia, media_type=tipo)
    with _previa_lock:
        em_curso = filename in _previas_em_curso
    if not em_curso:
        def _gerar():
            try:
                _edicao_gerar_previa(filename, midia)
            except Exception as e:  # noqa: BLE001
                print(f"[edicao] prévia de {filename} não saiu: {e}")
        threading.Thread(target=_gerar, daemon=True, name="previa").start()
    return JSONResponse({"gerando": True}, status_code=202)


@app.get("/api/edicao/{filename}/onda")
async def api_edicao_onda(filename: str, request: Request, pontos: int = 2000):
    """Forma de onda para a linha do tempo (pico em dB por fatia)."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    import numpy as _np
    from edicao import preparar as _prep, previa as _prev
    pontos = max(10, min(int(pontos), 20000))
    base = _result_base(filename)
    _pal, cam_vol = _prep.caminhos(os.path.join(RESULTS_DIR, base), base)
    try:
        vol = _np.load(cam_vol)
    except (OSError, ValueError):
        raise HTTPException(409, "Prepare o arquivo para edição primeiro.")
    return {"passo": round(len(vol) * 0.01 / pontos, 4),
            "duracao": round(len(vol) * 0.01, 3),
            "db": _prev.onda(vol, pontos)}


@app.get("/api/edicao/{filename}/plano")
async def api_edicao_plano(filename: str, request: Request, corte: int | None = None):
    """O último plano de cortes calculado e o estado da edição (?corte=N: de um
    corte viral)."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    _edicao_corte(filename, corte)
    plano = _edicao_ler_json(_edicao_caminho(filename, "plano", corte))
    if plano is None:
        raise HTTPException(404, "Ainda não há plano de cortes para este arquivo.")
    estado = {k: v for k, v in _edicao_estado(filename, corte).items() if k != "ia_decisoes"}
    return {"estado": estado, "plano": plano}


@app.post("/api/edicao/{filename}/plano")
async def api_edicao_plano_calcular(filename: str, request: Request, corte: int | None = None):
    """Calcula o plano de cortes. O corpo (JSON, opcional) atualiza o estado:
    perfil, ia, apagadas, sugestoes_aceitas, sugestoes_recusadas,
    decisoes_pausa, sem_cortes_de. A IA só roda para o administrador."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    try:
        corpo = await request.json() if int(request.headers.get("content-length") or 0) else {}
    except ValueError:
        raise HTTPException(400, "Corpo JSON inválido")
    if not isinstance(corpo, dict):
        raise HTTPException(400, "Corpo JSON inválido")
    novo = _edicao_validar_estado(corpo)
    admin = _is_admin(request)
    _edicao_corte(filename, corte)          # 404 rápido se o corte não existe

    def _fazer():
        # Um cálculo por arquivo de cada vez: dois cliques seguidos não podem
        # terminar fora de ordem e o mais velho sobrescrever o mais novo.
        from edicao import preparar as _prep
        with _edicao_lock_de(filename):
            # lido de novo sob a trava: uma nova sugestão pode ter trocado os cortes
            info_corte = _edicao_corte(filename, corte)
            estado = _edicao_estado(filename, corte)
            estado.update(novo)
            usar_ia = bool(estado.get("ia")) and admin
            plano = _edicao_calcular(filename, estado, usar_ia, "admin" if admin else "publico",
                                     corte=info_corte)
            _prep._grava_json(_edicao_caminho(filename, "edicao", corte),
                              {**estado, "palavras_criado": plano.get("palavras_criado"),
                               "atualizado": datetime.datetime.now().isoformat(timespec="seconds")})
            _prep._grava_json(_edicao_caminho(filename, "plano", corte), plano)
            return estado, plano
    estado, plano = await run_in_threadpool(_fazer)
    estado = {k: v for k, v in estado.items() if k != "ia_decisoes"}
    return {"estado": estado, "plano": plano}


def _edicao_saida_dir(filename: str) -> str:
    d = os.path.join(EDICAO_DIR, _result_base(filename))
    if os.path.commonpath([os.path.realpath(d), os.path.realpath(EDICAO_DIR)]) != os.path.realpath(EDICAO_DIR):
        raise HTTPException(400, "Filename inválido")
    return d


def _edicao_rotulo_corte(c: dict | None) -> str:
    if not c:
        return ""
    # o nome seguro tira espaço das pontas: o " - " vai por fora
    return " - " + _nome_seguro_arquivo(f"corte {c['id']} - {c.get('titulo', '')}"[:70]).rstrip(" .")


def _edicao_exportar_rodar(filename: str, formatos: list, itens) -> None:
    """Exporta um ou vários planos (o vídeo inteiro ou cortes virais), em fila.
    `itens`: [(plano, rotulo)] ou um plano só (compatibilidade)."""
    if isinstance(itens, dict):
        itens = [(itens, "")]
    n = max(1, len(itens))
    feitos_todos, problemas_todos = [], []
    for k, (plano, rotulo) in enumerate(itens):
        r = _edicao_exportar_um(filename, formatos, plano, rotulo, k, n)
        feitos_todos += r["feitos"]
        problemas_todos += r["problemas"]
        if r["estado"] != "pronto":
            with _edicao_lock:
                j = _edicao_export_jobs.get(filename)
                if j is not None:
                    j.update(estado=r["estado"], arquivos=feitos_todos,
                             **({"erro": r["erro"]} if r.get("erro") else {}))
            return
    with _edicao_lock:
        j = _edicao_export_jobs.get(filename)
        if j is not None:
            j.update(estado="pronto", progresso=1.0, etapa="Pronto", arquivos=feitos_todos,
                     problemas=problemas_todos)


def _edicao_exportar_um(filename: str, formatos: list, plano: dict, rotulo: str,
                        k: int = 0, n: int = 1) -> dict:
    from fractions import Fraction
    from edicao import conferir as _conf, exportar as _exp, preparar as _prep
    midia = os.path.join(UPLOAD_DIR, filename)
    base = _result_base(filename)
    feitos, problemas = [], []
    prefixo = f"Corte {k + 1} de {n}: " if n > 1 else ""

    def _job(**kw):
        if "etapa" in kw:
            kw["etapa"] = prefixo + kw["etapa"]
        with _edicao_lock:
            j = _edicao_export_jobs.get(filename)
            if j is not None:
                j.update(kw)

    def _cancelar():
        return bool((_edicao_export_jobs.get(filename) or {}).get("cancelar"))
    try:
        nome = _original_name_for(filename) or base
        seguro = _nome_seguro_arquivo(nome) + rotulo
        pasta = _edicao_saida_dir(filename)
        os.makedirs(pasta, exist_ok=True)
        fps = Fraction(*plano["fps"])
        quadros = plano["quadros"]
        dados = _prep.ler(os.path.join(RESULTS_DIR, base), base) or {}
        if plano.get("palavras_criado") and dados.get("criado") != plano.get("palavras_criado"):
            raise ValueError("as palavras mudaram depois do plano: calcule o plano de novo")
        textos = {
            "srt": lambda: _exp.legenda(dados.get("palavras") or [], quadros, fps, "srt"),
            "vtt": lambda: _exp.legenda(dados.get("palavras") or [], quadros, fps, "vtt"),
            "edl": lambda: _exp.edl(quadros, fps, os.path.basename(filename), titulo=seguro[:60]),
            "fcpxml": lambda: _exp.fcpxml(quadros, fps, midia, seguro, plano.get("largura") or 1920,
                                          plano.get("altura") or 1080, plano["duracao_original"],
                                          tem_audio=bool(plano.get("tem_audio", True)),
                                          tem_video=bool(plano.get("tem_video", True))),
        }
        for fmt in [f for f in formatos if f in textos]:
            _job(etapa=f"Gerando {fmt.upper()}")
            destino = os.path.join(pasta, f"{seguro} - editado.{fmt}")
            with open(destino, "w", encoding="utf-8") as fh:
                fh.write(textos[fmt]())
            feitos.append(os.path.basename(destino))
        videos = [(f, alt) for f, alt in (("mp4", None), ("whatsapp", 1080)) if f in formatos]
        for i, (fmt, alt) in enumerate(videos):
            sufixo = " - editado" if fmt == "mp4" else " - editado (WhatsApp)"
            destino = os.path.join(pasta, f"{seguro}{sufixo}.mp4")
            _job(etapa="Renderizando o vídeo" + (" para WhatsApp" if fmt == "whatsapp" else ""))

            def _prog(frac, i=i):
                _job(progresso=round((k + (i + frac) / max(1, len(videos))) / n, 3))
            with _compress_sem:
                res = _exp.render(midia, quadros, fps, destino, fade=plano.get("fade", 0.012),
                                  altura_max=alt, progresso=_prog, cancelar=_cancelar,
                                  cfr=bool(plano.get("vfr")),
                                  tem_video=None if plano.get("tem_video") else False,
                                  tamanho_max_mb=25 if fmt == "whatsapp" else None)
            feitos.append(os.path.basename(res["saida"]))
            for p in _conf.conferir_saida(res["saida"], plano["duracao_editada"], fps):
                problemas.append({**p, "arquivo": os.path.basename(res["saida"])})
        return {"estado": "pronto", "feitos": feitos, "problemas": problemas}
    except _exp.Cancelado:
        _job(etapa="Cancelado")
        return {"estado": "cancelado", "feitos": feitos, "problemas": problemas}
    except Exception as e:  # noqa: BLE001
        print(f"[edicao] erro ao exportar {filename}: {e}")
        return {"estado": "erro", "feitos": feitos, "problemas": problemas,
                "erro": "Não deu para exportar. Veja o log do servidor."}


@app.post("/api/edicao/{filename}/exportar")
async def api_edicao_exportar(filename: str, request: Request, corte: int | None = None):
    """Exporta o último plano. Corpo JSON: {"formatos": ["mp4", "whatsapp",
    "srt", "vtt", "edl", "fcpxml"]}. Roda em segundo plano (o vídeo usa a fila
    de compressão); acompanhe por GET na mesma rota."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    try:
        corpo = await request.json() if int(request.headers.get("content-length") or 0) else {}
    except ValueError:
        raise HTTPException(400, "Corpo JSON inválido")
    formatos = (corpo or {}).get("formatos") or ["mp4", "srt"]
    if not isinstance(formatos, list) or not set(formatos) <= _EDICAO_FORMATOS:
        raise HTTPException(400, "formatos aceita: " + ", ".join(sorted(_EDICAO_FORMATOS)))
    info_corte = _edicao_corte(filename, corte)
    plano = _edicao_ler_json(_edicao_caminho(filename, "plano", corte))
    if not plano:
        raise HTTPException(409, "Calcule o plano de cortes antes de exportar.")
    return _edicao_iniciar_exportacao(filename, formatos, [(plano, _edicao_rotulo_corte(info_corte))])


def _edicao_iniciar_exportacao(filename: str, formatos: list, itens: list) -> dict:
    if not os.path.isfile(os.path.join(UPLOAD_DIR, filename)):
        raise HTTPException(409, "O arquivo original foi apagado.")
    with _edicao_lock:
        if (_edicao_export_jobs.get(filename) or {}).get("estado") == "exportando":
            return dict(_edicao_export_jobs[filename])
        _edicao_export_jobs[filename] = {"estado": "exportando", "progresso": 0.0,
                                         "etapa": "Na fila", "formatos": formatos}
    threading.Thread(target=_edicao_exportar_rodar, args=(filename, formatos, itens),
                     daemon=True, name=f"exportar-{_result_base(filename)[:20]}").start()
    return dict(_edicao_export_jobs[filename])


# ── Editor nativo · Parte E: cortes virais ─────────────────────
@app.get("/api/edicao/{filename}/cortes")
async def api_edicao_cortes(filename: str, request: Request):
    """Os cortes virais sugeridos para este arquivo (vazio se ainda não pediu)."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    return _edicao_cortes(filename)


@app.post("/api/edicao/{filename}/cortes")
async def api_edicao_cortes_sugerir(filename: str, request: Request):
    """Pede ao Claude os cortes virais (skills de decupagem). Só o administrador
    (custa IA). Corpo JSON opcional: {"quantidade": 1–12, "contexto": "..."}.
    Substitui os cortes anteriores (e as edições deles)."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    if not _is_admin(request):
        raise HTTPException(403, "Sugerir cortes com IA é feito pelo administrador.")
    try:
        corpo = await request.json() if int(request.headers.get("content-length") or 0) else {}
    except ValueError:
        raise HTTPException(400, "Corpo JSON inválido")
    corpo = corpo if isinstance(corpo, dict) else {}
    try:
        quantidade = max(1, min(int(corpo.get("quantidade") or 5), 12))
    except (TypeError, ValueError):
        raise HTTPException(400, "quantidade deve ser um número de 1 a 12")
    contexto = str(corpo.get("contexto") or "")[:2000]
    from edicao import decupagem as _dec, preparar as _prep
    base = _result_base(filename)
    dados = _prep.ler(os.path.join(RESULTS_DIR, base), base)
    if not dados:
        raise HTTPException(409, "Prepare o arquivo para edição primeiro.")

    anteriores = _edicao_cortes(filename)
    proximo = max([int(anteriores.get("proximo_id") or 1)]
                  + [int(c.get("id", 0)) + 1 for c in anteriores.get("cortes") or []])

    def _fazer():
        return _dec.sugerir(dados["palavras"], quantidade=quantidade, contexto=contexto,
                            titulo=_original_name_for(filename) or base, usuario="admin",
                            primeiro_id=proximo)
    try:
        res = await run_in_threadpool(_fazer)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except Exception as e:  # noqa: BLE001 — erro do provedor vira mensagem
        print(f"[edicao] cortes virais de {filename}: {e}")
        raise HTTPException(502, "A IA não conseguiu analisar agora. Tente de novo em instantes.")
    with _edicao_lock_de(filename):
        pasta = os.path.join(RESULTS_DIR, base)
        for nome in os.listdir(pasta) if os.path.isdir(pasta) else []:
            if re.match(re.escape(base) + r"_(edicao|plano)_c\d+\.json$", nome):
                os.remove(os.path.join(pasta, nome))
        salvo = {**res, "palavras_criado": dados.get("criado"),
                 "proximo_id": proximo + len(res["cortes"]),
                 "criado": datetime.datetime.now().isoformat(timespec="seconds"),
                 "quantidade": quantidade, "contexto": contexto}
        _prep._grava_json(_edicao_caminho(filename, "cortes"), salvo)
    return salvo


@app.delete("/api/edicao/{filename}/cortes/{corte}")
async def api_edicao_corte_descartar(filename: str, corte: int, request: Request):
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    if not _is_admin(request):
        raise HTTPException(403, "Descartar cortes é feito pelo administrador.")
    from edicao import preparar as _prep
    with _edicao_lock_de(filename):
        dados = _edicao_cortes(filename)
        antes = len(dados.get("cortes") or [])
        dados["cortes"] = [c for c in dados.get("cortes") or [] if c.get("id") != int(corte)]
        if len(dados["cortes"]) == antes:
            raise HTTPException(404, "Este corte não existe mais.")
        _prep._grava_json(_edicao_caminho(filename, "cortes"), dados)
        for suf in ("edicao", "plano"):
            try:
                os.remove(_edicao_caminho(filename, suf, int(corte)))
            except OSError:
                pass
    return dados


@app.post("/api/edicao/{filename}/cortes/exportar")
async def api_edicao_cortes_exportar(filename: str, request: Request):
    """Exporta vários cortes em fila. Corpo: {"ids": [1, 2], "formatos": [...]}.
    Corte sem plano ganha o plano padrão (perfil do pedido) antes de exportar."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    try:
        corpo = await request.json() if int(request.headers.get("content-length") or 0) else {}
    except ValueError:
        raise HTTPException(400, "Corpo JSON inválido")
    corpo = corpo if isinstance(corpo, dict) else {}
    formatos = corpo.get("formatos") or ["mp4", "srt"]
    if not isinstance(formatos, list) or not set(formatos) <= _EDICAO_FORMATOS:
        raise HTTPException(400, "formatos aceita: " + ", ".join(sorted(_EDICAO_FORMATOS)))
    ids = corpo.get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids) or len(ids) > 20:
        raise HTTPException(400, "ids deve ser uma lista de 1 a 20 cortes")
    ids = list(dict.fromkeys(ids))
    with _edicao_lock:
        if (_edicao_export_jobs.get(filename) or {}).get("estado") == "exportando":
            return dict(_edicao_export_jobs[filename])
    for i in ids:
        _edicao_corte(filename, i)
    admin = _is_admin(request)
    from edicao import preparar as _prep

    def _planos():
        itens = []
        for i in ids:
            with _edicao_lock_de(filename):
                c = _edicao_corte(filename, i)
                plano = _edicao_ler_json(_edicao_caminho(filename, "plano", c["id"]))
                if not plano:
                    estado = _edicao_estado(filename, c["id"])
                    plano = _edicao_calcular(filename, estado, bool(estado.get("ia")) and admin,
                                             "admin" if admin else "publico", corte=c)
                    _prep._grava_json(_edicao_caminho(filename, "plano", c["id"]), plano)
            itens.append((plano, _edicao_rotulo_corte(c)))
        return itens
    itens = await run_in_threadpool(_planos)
    return _edicao_iniciar_exportacao(filename, formatos, itens)


@app.get("/api/edicao/{filename}/exportar")
async def api_edicao_exportar_status(filename: str, request: Request):
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    with _edicao_lock:
        job = dict(_edicao_export_jobs.get(filename) or {"estado": "parado"})
    pasta = _edicao_saida_dir(filename)
    job["disponiveis"] = sorted(n for n in (os.listdir(pasta) if os.path.isdir(pasta) else [])
                                if not n.startswith("."))
    return job


@app.post("/api/edicao/{filename}/exportar/cancelar")
async def api_edicao_exportar_cancelar(filename: str, request: Request):
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    with _edicao_lock:
        j = _edicao_export_jobs.get(filename)
        if j and j.get("estado") == "exportando":
            j["cancelar"] = True
    return {"ok": True}


@app.get("/api/edicao/{filename}/arquivo/{nome}")
async def api_edicao_arquivo(filename: str, nome: str, request: Request):
    """Baixa um arquivo exportado (só os desta edição)."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    nome = _safe_filename(nome)
    pasta = _edicao_saida_dir(filename)
    caminho = os.path.join(pasta, nome)
    if os.path.commonpath([os.path.realpath(caminho), os.path.realpath(pasta)]) != os.path.realpath(pasta) \
            or not os.path.isfile(caminho):
        raise HTTPException(404, "Arquivo não encontrado")
    return FileResponse(caminho, filename=nome)


def _home_redirect_for(query_params, role) -> str:
    """Destino do GET / (compatibilidade com links e favoritos do SPA antigo):
    ?aba=<tab> vai para a rota que substituiu a aba; ?vis=public (admin) vai para
    /publicas; o resto vai para /transcricoes. Os demais parâmetros (filtros)
    acompanham o redirect."""
    params = [(k, v) for k, v in query_params.multi_items()]
    aba = dict(params).get("aba", "")
    vis = dict(params).get("vis", "")
    pid = _TAB_TO_PAGE.get(aba)
    tok = dict(params).get("carrossel") or ""
    if pid in (None, "carrosseis") and re.fullmatch(r"[A-Za-z0-9_-]{6,128}", tok):
        return "/c/" + tok       # link antigo de carrossel compartilhado (/?carrossel=<token>)
    if pid is None:
        pid = "publicas" if (vis == "public" and role == auth.ROLE_ADMIN) else "transcricoes"
    resto = [(k, v) for k, v in params if k not in ("aba", "vis")]
    qs = urlencode(resto)
    return _PAGES[pid][0] + ("?" + qs if qs else "")

@app.get("/")
async def serve_home(request: Request):
    return RedirectResponse(_home_redirect_for(request.query_params, _role_of(request)),
                            status_code=303)

def _registrar_pagina(pid: str, rota: str):
    async def _pagina(request: Request):
        return _render_page(pid, _role_of(request))
    _pagina.__name__ = f"pagina_{pid.replace('-', '_')}"
    app.get(rota, response_class=HTMLResponse)(_pagina)

# Uma rota limpa por página (o redirect da equipe nas páginas
# admin-only é feito pelo middleware, via _page_redirect_for).
for _pid, (_rota, _t, _a, _s) in _PAGES.items():
    _registrar_pagina(_pid, _rota)

# Sub-rotas que servem a mesma página: o JS lê location.pathname.
_registrar_pagina("carrosseis", "/carrosseis/novo")
_registrar_pagina("admin-ia", "/admin/ia/uso")


@app.get("/editor/{filename}", response_class=HTMLResponse)
async def pagina_editor_arquivo(filename: str, request: Request):
    """O editor de um arquivo: a mesma página /editor; o JS lê o nome da URL.
    O acesso ao arquivo é conferido pelas rotas /api/edicao/... que a página chama."""
    _safe_filename(filename)
    return _render_page("editor", _role_of(request))


@app.get("/carrosseis/{cid}", response_class=HTMLResponse)
async def pagina_carrossel_editor(cid: str, request: Request):
    if cid == "novo" or not _carousel_valid_cid(cid):
        raise HTTPException(404, "Carrossel não encontrado.")
    return _render_page("carrosseis", _role_of(request))


@app.get("/c/{token}", response_class=HTMLResponse)
async def pagina_carrossel_compartilhado(token: str, request: Request):
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,128}", token or ""):
        raise HTTPException(404, "Link inválido.")
    return _render_page("carrosseis", _role_of(request))

# -- History & stats
@app.get("/api/history")
async def api_history(request: Request):
    """Returns the history with two computed fields injected per entry:
       - has_original: True if the original audio/video upload is still on disk.
                       Lets the UI badge each row as 'Original disponível' vs
                       'Original apagado' (e.g. after the 7-day cleanup ran).
       - source: how the entry first entered the system. Legacy rows without
                 a stored source default to 'upload' as a best-guess fallback
                 so the UI doesn't render a blank chip for them."""
    # Escopo por papel: um usuário público nunca recebe as linhas privadas —
    # o filtro é aqui no servidor, não no frontend.
    history = _scope_entries(_load_history(), _role_of(request))
    # Single fast listdir + set membership beats one stat per entry on big histories
    try:
        on_disk = set(os.listdir(UPLOAD_DIR))
    except OSError:
        on_disk = set()
    # Build a {file -> url} index from media.json so the UI can show/reopen the
    # original link, and so legacy entries (no stored source) can be classified
    # by whether they had a yt-dlp URL.
    # Só o catálogo de mídia que o papel pode ver: se os dois catálogos
    # discordassem sobre um arquivo, a equipe veria a URL de origem de um item
    # que no catálogo de mídia é privado.
    media_url_map = {m.get("file"): m.get("url")
                     for m in _scope_entries(_load_media(), _role_of(request))}
    out = []
    for h in history:
        entry = dict(h)
        entry["has_original"] = entry.get("file") in on_disk
        if isinstance(entry.get("edicao"), dict):
            # Selo da lista: preparando / pronto para editar / erro.
            entry["edicao_estado"] = _edicao_estado_leve(entry.get("file") or "")
        url = media_url_map.get(entry.get("file"))
        if url:
            entry["url"] = url
        if not entry.get("source"):
            entry["source"] = "url" if url else "upload"
        # Normaliza para o frontend saber desenhar o selo "Pública" sem ter que
        # tratar o caso legado (campo ausente = privado).
        entry["visibility"] = _vis_of(entry)
        # Capa, legendas e metadados que vieram no download desta mídia. É a
        # mesma lista que a Biblioteca mostra — as duas abas são o mesmo item,
        # então o que dá para baixar de um lado tem de dar do outro.
        entry["extras"] = [
            {"kind": sufixo, "label": _SIDECAR_ROTULOS.get(sufixo, sufixo),
             "file": os.path.basename(caminho),
             "size_bytes": os.path.getsize(caminho) if os.path.exists(caminho) else 0}
            for caminho, sufixo in _sidecars_for(entry.get("file") or "")
        ] if entry["has_original"] else []
        out.append(entry)
    return out

@app.get("/api/settings")
async def api_get_settings():
    """Returns current concurrency settings."""
    return _load_settings()

@app.post("/api/settings")
async def api_set_settings(
    request: Request,
    download_concurrent:   str = Form(None),
    transcribe_concurrent: str = Form(None),
    compress_concurrent:   str = Form(None),
):
    """Updates concurrency settings. Values are clamped to [1, 16].
    Changes take effect on the NEXT acquire of each semaphore — in-flight
    work isn't interrupted but new work respects the new limit.
    Admin-only: define a carga da máquina inteira, não de um usuário."""
    _require_admin(request)
    new = {}
    if download_concurrent   is not None: new["download_concurrent"]   = download_concurrent
    if transcribe_concurrent is not None: new["transcribe_concurrent"] = transcribe_concurrent
    if compress_concurrent   is not None: new["compress_concurrent"]   = compress_concurrent
    if not new:
        raise HTTPException(400, "Nenhuma configuração informada")
    return _save_settings(new)

# ── yt-dlp version check & self-update ──────────────────────────
# YouTube changes its player/signature logic often, and yt-dlp needs frequent
# updates to keep up — a stale yt-dlp is the #1 cause of "every YouTube
# download suddenly fails at once" (e.g. an internal logger/PO-token API
# mismatch inside a specific yt-dlp release). These endpoints let the UI
# surface that proactively and offer a one-click fix instead of the user
# discovering it only after downloads start failing silently.
_YTDLP_UPDATE_CHECK_CACHE: dict = {"checked_at": 0.0, "latest": None}
_YTDLP_UPDATE_CHECK_TTL   = 6 * 3600  # 6h — avoid hammering PyPI on every page load

def _ytdlp_installed_version() -> str | None:
    if not YT_DLP_OK:
        return None
    try:
        return yt_dlp.version.__version__
    except Exception:
        return None

def _version_tuple(v: str) -> tuple:
    return tuple(int(p) for p in re.findall(r"\d+", v))

def _ytdlp_latest_version() -> str | None:
    """Best-effort PyPI lookup, cached for a few hours. Returns None (never
    raises) when offline or PyPI is unreachable — callers must treat None as
    'unknown', not 'up to date', so a network hiccup never triggers a false
    outdated warning."""
    now = time.time()
    cached = _YTDLP_UPDATE_CHECK_CACHE["latest"]
    if cached and (now - _YTDLP_UPDATE_CHECK_CACHE["checked_at"]) < _YTDLP_UPDATE_CHECK_TTL:
        return cached
    try:
        import urllib.request
        req = urllib.request.Request(
            "https://pypi.org/pypi/yt-dlp/json",
            headers={"User-Agent": "whisper-transcritor-update-check"},
        )
        with urllib.request.urlopen(req, timeout=4) as r:
            data = json.loads(r.read().decode("utf-8"))
        latest = data.get("info", {}).get("version")
        if latest:
            _YTDLP_UPDATE_CHECK_CACHE["latest"]     = latest
            _YTDLP_UPDATE_CHECK_CACHE["checked_at"] = now
        return latest
    except Exception:
        return None

@app.get("/api/ytdlp/status")
async def api_ytdlp_status():
    """Reports installed vs latest yt-dlp version so the UI can warn the user
    proactively — an outdated yt-dlp is the most common cause of YouTube
    downloads suddenly failing across the board."""
    installed = _ytdlp_installed_version()
    latest    = _ytdlp_latest_version()
    outdated  = False
    if installed and latest:
        try:
            outdated = _version_tuple(installed) < _version_tuple(latest)
        except Exception:
            outdated = False
    return {"installed": installed, "latest": latest, "outdated": outdated}

@app.post("/api/ytdlp/update")
async def api_ytdlp_update(request: Request):
    """Upgrades yt-dlp (+ yt-dlp-ejs) in place via pip, in the same venv this
    server runs from. Takes effect only after the server restarts — the
    module already imported in this process stays on the old version until
    then — so the response makes that explicit for the UI to relay.
    Admin-only: mexe no venv do servidor."""
    _require_admin(request)
    import subprocess, sys
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U", "yt-dlp", "yt-dlp-ejs"],
            capture_output=True, text=True, timeout=90,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "Tempo esgotado ao atualizar — verifique sua conexão e tente de novo.")
    if result.returncode != 0:
        # yt-dlp-ejs exige Python 3.10+. Se o servidor foi iniciado com um
        # Python mais antigo (ex.: o python3 do sistema em vez do venv do
        # projeto), pip nunca vai achar uma distribuição compatível — dar o
        # motivo real em vez de despejar o stderr cru do pip, que não ajuda
        # quem não vai ler linha de comando.
        if sys.version_info < (3, 10):
            raise HTTPException(
                500,
                f"Este servidor está rodando com Python {sys.version_info.major}.{sys.version_info.minor} "
                f"({sys.executable}), mas o yt-dlp-ejs exige Python 3.10 ou mais novo. "
                "Feche o app e abra de novo usando o Python do venv do projeto "
                "(./venv/bin/python whisper-app.py) em vez do Python do sistema.",
            )
        _log_interno("ytdlp-update", (result.stderr or result.stdout)[-2000:])
        raise HTTPException(500, "Falha ao atualizar o yt-dlp. Detalhes no log do servidor.")
    _YTDLP_UPDATE_CHECK_CACHE["latest"] = None  # força recheck na próxima consulta a /status
    installed = _reload_ytdlp()
    return {"ok": True, "installed": installed,
            "restart_required": installed is None,
            "output": result.stdout[-800:]}

def _reload_ytdlp() -> str | None:
    """Carrega no processo o yt-dlp que o pip acabou de instalar.

    Sem isto o botão "Atualizar agora" instalava a versão nova no venv, mas o
    módulo já importado continuava o antigo até alguém reiniciar o app — e o
    banner voltava dizendo "desatualizado", parecendo que o botão não fazia
    nada. Aqui tiramos o yt-dlp (e o yt-dlp-ejs) do sys.modules e importamos de
    novo. Downloads já em andamento seguram a referência ao módulo velho e
    terminam com ele; os próximos usam o novo. Devolve a versão carregada, ou
    None se a recarga falhou (aí só reiniciando)."""
    global yt_dlp, YT_DLP_OK
    import importlib
    antigos = {n: m for n, m in sys.modules.items()
               if n == "yt_dlp" or n.startswith(("yt_dlp.", "yt_dlp_ejs"))}
    for n in antigos:
        sys.modules.pop(n, None)
    importlib.invalidate_caches()
    try:
        novo = importlib.import_module("yt_dlp")
        versao = novo.version.__version__
    except Exception as e:  # noqa: BLE001 — volta ao que estava rodando
        sys.modules.update(antigos)
        _log_interno("ytdlp-reload", repr(e))
        return None
    yt_dlp, YT_DLP_OK = novo, True
    _chrome_tem_cookies.cache_clear()
    return versao

# ── Redes sociais (Instagram via ego-lite) ─────────────────────
# Coleta perfis/URLs com a sessão logada do ego-lite (motor do IGSorter, bem mais
# robusto que o yt-dlp para Instagram), mostra um mosaico 9:16 com metadados ricos
# e deixa o usuário escolher o que baixar e o que transcrever. O download cai no
# mesmo UPLOAD_DIR/media.json do app, então os itens aparecem na Biblioteca de
# Mídia e a transcrição reusa exatamente o pipeline já existente.

# Proxies de mídia só falam com CDNs de redes sociais — trava SSRF (nunca viram
# um proxy aberto para qualquer host). Multi-rede: capas de IG/FB/TikTok/YouTube/X.
_SOCIAL_CDN_SUFFIXES = ("cdninstagram.com", "fbcdn.net", "tiktokcdn.com",
                        "tiktokcdn-us.com", "ytimg.com", "twimg.com", "ggpht.com")

def _is_social_cdn(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    # Fronteira de domínio real: `evilfbcdn.net`/`xcdninstagram.com` NÃO passam
    # (host.endswith("fbcdn.net") passaria). Mesmo padrão de _host_allows_cookies.
    return any(host == s or host.endswith("." + s) for s in _SOCIAL_CDN_SUFFIXES)

def _require_social():
    if not SOCIAL_OK:
        raise HTTPException(500, "Módulo de redes sociais indisponível (falha ao importar social/).")

# Toda esta seção é exclusiva do administrador — o middleware fecha o prefixo
# /api/social/* para a Área Pública, então aqui não há escopo por papel a
# aplicar: quem chega já é admin.

# Trava de segurança da coleta por perfil (não é o limite que o usuário vê:
# com o campo "Máx. posts" vazio, quem decide até onde ir é o período).
SOCIAL_MAX_POSTS = 5000

@app.get("/api/social/status")
async def api_social_status():
    """Diz se o motor de coleta está pronto (ego-lite instalado)."""
    ego = SOCIAL_OK and social_collector.ego_available()
    return {"ok": SOCIAL_OK, "ego_browser": bool(ego)}

@app.post("/api/social/collect")
async def api_social_collect(
    username:   str = Form(...),
    max_posts:  str = Form(""),   # "" = sem teto: vale o período escolhido
    since_days: str = Form(""),   # "" = sem limite de período (só Instagram)
    platform:   str = Form("instagram"),
):
    """Coleta um perfil de rede social (roda em background via ego-lite).

    Instagram usa a API do feed (mais posts). TikTok/YouTube/Facebook usam
    interceptação de rede (tecnologia das extensões Sort Feed)."""
    _require_social()
    if not social_collector.ego_available():
        raise HTTPException(400, "ego lite não encontrado. Instale (https://lite.ego.app) e faça login na rede.")
    platform = (platform or "instagram").strip().lower()
    # O campo vazio quer dizer "tudo o que cabe no filtro de período": o teto
    # fixo de 200 cortava a coleta no meio de um período de 12 meses e a tela
    # mostrava só parte do perfil. SOCIAL_MAX_POSTS fica só como trava de
    # segurança contra uma coleta que nunca termina.
    mp = (max_posts or "").strip()
    sem_teto = not mp.isdigit() or int(mp) <= 0
    max_posts = SOCIAL_MAX_POSTS if sem_teto else min(int(mp), SOCIAL_MAX_POSTS)
    alvo_tela = None if sem_teto else max_posts   # sem teto, não mostra "de N"
    sd = int(since_days) if (since_days or "").strip().isdigit() else None

    if platform == "instagram":
        def _task(job, log):
            def prog(n, msg=None):
                if n is not None:
                    job["progress"] = {"collected": n, "target": alvo_tela}
                if msg:
                    log(msg)
            ds_id, path = social_collector.collect_profile(username, max_posts,
                                                           since_days=sd, on_progress=prog)
            return {"ds_id": ds_id}
        return {"job_id": social_jobs.start("collect", _task)}

    # TikTok / YouTube / Facebook: coleta por yt-dlp (medialink.probe) — lista o
    # canal/perfil e traz views/likes por vídeo. É bem mais confiável que a
    # interceptação para essas redes (o YouTube embute os dados no HTML, não em
    # fetch). A interceptação segue disponível internamente como reserva.
    _PROFILE_URL = {
        "tiktok":   "https://www.tiktok.com/@{u}",
        "youtube":  "https://www.youtube.com/@{u}/videos",
        "facebook": "https://www.facebook.com/{u}/videos",
    }
    if not SOCIAL_MULTI_OK or platform not in _PROFILE_URL:
        raise HTTPException(400, f"Rede não suportada: {platform}")
    target = username.strip()
    if target.startswith("http"):
        # Única rota de coleta que aceitava URL crua direto do formulário: sem
        # isto, um endereço interno (http://127.0.0.1:…) chegaria ao yt-dlp sem
        # passar pelo guard de SSRF que todas as outras rotas aplicam.
        prof_url = _validate_media_url(target)
    else:
        prof_url = _PROFILE_URL[platform].format(u=target.lstrip("@"))

    def _task_multi(job, log):
        def prog(done, total):
            job["progress"] = {"collected": done, "target": total or alvo_tela}
        res = social_medialink.probe(prof_url, max_items=max_posts, on_progress=prog)
        if not res.get("rows"):
            raise RuntimeError("nenhum vídeo encontrado (perfil privado, vazio ou exige login).")
        ds_id, path = social_medialink.save_dataset(res)
        return {"ds_id": ds_id}

    return {"job_id": social_jobs.start("collect", _task_multi)}

@app.post("/api/social/collect-urls")
async def api_social_collect_urls(urls: str = Form(...)):
    """Resolve uma lista de URLs de posts/reels individuais do Instagram."""
    _require_social()
    if not social_collector.ego_available():
        raise HTTPException(400, "ego lite não encontrado. Instale (https://lite.ego.app) e faça login no Instagram.")
    url_list = [u.strip() for u in re.split(r"[\n,;]+", urls or "") if u.strip()]
    if not url_list:
        raise HTTPException(400, "Cole ao menos uma URL de post/reel do Instagram.")
    try:
        social_collector.parse_instagram_urls(url_list)  # valida cedo
    except ValueError as e:
        raise HTTPException(400, str(e))

    def _task(job, log):
        def prog(n, msg=None):
            if n is not None:
                job["progress"] = {"collected": n, "target": len(url_list)}
            if msg:
                log(msg)
        ds_id, path = social_collector.resolve_urls(url_list, on_progress=prog)
        return {"ds_id": ds_id}

    return {"job_id": social_jobs.start("collect-urls", _task)}

@app.get("/api/social/job/{job_id}")
async def api_social_job(job_id: str):
    _require_social()
    j = social_jobs.get(job_id)
    if not j:
        raise HTTPException(404, "job não encontrado")
    return {"id": j["id"], "kind": j["kind"], "status": j["status"],
            "progress": j["progress"], "log": j["log"][-8:],
            "result": j["result"], "error": j["error"]}

@app.get("/api/social/datasets")
async def api_social_datasets():
    _require_social()
    return social_core.list_datasets()

@app.get("/api/social/dataset/{ds_id}")
async def api_social_dataset(ds_id: str):
    _require_social()
    try:
        ds = social_core.load_dataset(social_core.dataset_path(ds_id))
    except FileNotFoundError:
        raise HTTPException(404, "coleta não encontrada")
    return {"profile": ds["profile"], "collected_at": ds["collected_at"],
            "rows": ds["rows"], "trends": social_core.build_trends(ds["rows"])}

@app.get("/api/social/thumb")
def api_social_thumb(url: str):
    """Proxy + cache de capa (o CDN do IG às vezes bloqueia hotlink direto)."""
    _require_social()
    if not _is_social_cdn(url):
        raise HTTPException(400, "host não permitido")
    import hashlib
    key = hashlib.sha1(url.encode()).hexdigest() + ".jpg"
    path = os.path.join(social_core.CACHE_DIR, key)
    if not (os.path.isfile(path) and os.path.getsize(path) > 0):
        try:
            social_downloader.download_media(url, path, timeout=15)
        except Exception:
            raise HTTPException(502, "não foi possível baixar a capa")
    return FileResponse(path, media_type="image/jpeg")

@app.get("/api/social/media")
def api_social_media(url: str, request: Request):
    """Proxy com suporte a Range para pré-visualizar o vídeo no hover do card."""
    _require_social()
    if not _is_social_cdn(url):
        raise HTTPException(400, "host não permitido")
    headers = {"User-Agent": social_downloader.UA}
    rng = request.headers.get("range")
    if rng:
        headers["Range"] = rng
    try:
        # allow_redirects=False: o host já foi validado; sem isso um 302 poderia
        # apontar para um alvo interno (SSRF). Links do CDN do IG são diretos.
        r = requests.get(url, headers=headers, stream=True, timeout=30, allow_redirects=False)
    except Exception:
        raise HTTPException(502, "falha ao buscar mídia")
    if r.status_code in (301, 302, 303, 307, 308):
        raise HTTPException(502, "redirecionamento não permitido")
    out_headers = {"Cache-Control": "public, max-age=3600"}
    for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
        if h in r.headers:
            out_headers[h] = r.headers[h]
    return StreamingResponse(r.iter_content(1 << 16), status_code=r.status_code,
                             headers=out_headers)

# -- Download + (opcional) transcrição dos itens selecionados no mosaico
def _social_nice_name(row: dict) -> str:
    cap = (row.get("caption") or "").strip()
    first = next((ln.strip() for ln in cap.splitlines() if ln.strip()), "")
    if first:
        return first[:70]
    user = row.get("username") or "instagram"
    return f"@{user} {row.get('code') or ''}".strip()

def _media_utilizavel(path, precisa_audio=True):
    """Confere com ffprobe que o arquivo é mídia decodificável. Devolve
    (ok, motivo). Existe porque um .mp4 de 0 byte ou truncado passava direto
    para o Whisper e só explodia lá dentro, com um traceback de ffmpeg que
    não diz ao usuário o que fazer ("moov atom not found").
    """
    if not os.path.isfile(path):
        return False, "o arquivo não existe"
    tam = os.path.getsize(path)
    if tam < 1024:
        return False, f"o arquivo tem só {tam} bytes — o download não completou"
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return True, ""          # sem ffprobe não dá para checar; segue o baile
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "stream=codec_type",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, timeout=30)
    except (subprocess.TimeoutExpired, OSError):
        return True, ""
    if out.returncode != 0:
        motivo = (out.stderr or "").strip().splitlines()
        detalhe = motivo[-1] if motivo else "formato não reconhecido"
        return False, f"o arquivo não é um vídeo/áudio válido ({detalhe})"
    tipos = [l.strip() for l in (out.stdout or "").splitlines() if l.strip()]
    if precisa_audio and "audio" not in tipos:
        return False, "o arquivo não tem faixa de áudio para transcrever"
    return True, ""


def _social_baixar(cdn_url, fpath, post_url, log, code):
    """Baixa a mídia de um post. Duas tentativas, nesta ordem:

      1. URL direta do CDN que veio na coleta (rápido);
      2. se falhar, reabre o post no navegador logado do ego lite para
         RE-RESOLVER uma URL assinada nova e baixa de novo.

    O passo 2 existe porque o link assinado do Instagram expira em poucas
    horas: coletar de manhã e mandar transcrever à tarde caía sempre no erro.
    """
    erro1 = None
    try:
        return social_downloader.download_media(cdn_url, fpath)
    except Exception as e:
        erro1 = e
        log(f"{code}: link da coleta falhou ({e}); tentando reabrir o post no ego lite")

    if not (post_url and SOCIAL_MULTI_OK and social_collector.ego_available()):
        raise RuntimeError(
            f"{erro1}. Sem ego lite disponível para reabrir o post e pegar um link novo.")

    try:
        achado = social_intercept.resolve_media(post_url)
    except Exception as e2:
        raise RuntimeError(f"{erro1}. Reabrir o post também falhou: {e2}")

    quer_video = fpath.lower().endswith((".mp4", ".mov", ".webm", ".mkv"))
    nova = achado.get("video") if quer_video else achado.get("image")
    nova = nova or achado.get("video") or achado.get("image")
    if not nova:
        raise RuntimeError(f"{erro1}. O post não tem mídia acessível (privado ou removido).")
    tam = social_downloader.download_media(nova, fpath)
    log(f"{code}: recuperado com link novo do ego lite")
    return tam


def _social_start_transcription(file_path, filename, name, url, model,
                                language, task, filter_fillers, folder,
                                social_meta=None):
    """Dispara transcrição de um arquivo social JÁ baixado no disco — mesmo
    pipeline do retry 'arquivo já presente' (linha do _retry_item).

    `social_meta` (métricas/legenda do post) é gravado antes da transcrição
    começar, para o .md final já nascer com elas."""
    if social_meta:
        try:
            _save_social_meta(filename, social_meta)
        except OSError:
            pass   # metadado é acessório: não impede a transcrição
    task_id = str(uuid.uuid4())
    _set_task(task_id, status="queued", progress=0, name=name or filename, filename=filename)
    _save_to_history(filename, {}, model, status="queued", task_id=task_id,
                     original_name=name, folder=folder, source="social",
                     task_type=task, filter_fillers=filter_fillers)
    _save_media(filename, name, url=url, is_transcribed=True, status="queued", force_name=True)
    threading.Thread(target=_run_transcription,
                     args=(task_id, file_path, filename, model, language, task, filter_fillers),
                     daemon=True).start()
    return task_id

@app.post("/api/social/fetch")
async def api_social_fetch(
    ds_id:            str = Form(...),
    download_codes:   str = Form("[]"),   # JSON: shortcodes só p/ baixar
    transcribe_codes: str = Form("[]"),   # JSON: shortcodes p/ baixar + transcrever
    model:            str = Form("turbo"),
    language:         str = Form("pt"),
    task:             str = Form("transcribe"),
    filter_fillers:   str = Form("false"),
    folder:           str = Form(""),
    include_meta:     str = Form("false"),
):
    """Baixa a mídia HD dos posts selecionados para a Biblioteca de Mídia e, para
    os marcados como 'transcrever', emenda direto no pipeline de transcrição.
    Roda em background e devolve um job_id para acompanhar o progresso."""
    _require_social()
    want_meta = include_meta == "true"
    try:
        dl_codes = set(json.loads(download_codes) or [])
        tr_codes = set(json.loads(transcribe_codes) or [])
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(400, "listas de seleção inválidas")
    all_codes = dl_codes | tr_codes
    if not all_codes:
        raise HTTPException(400, "Nenhum item selecionado.")

    try:
        ds = social_core.load_dataset(social_core.dataset_path(ds_id))
    except FileNotFoundError:
        raise HTTPException(404, "coleta não encontrada")

    do_filter = filter_fillers == "true"
    folder = _validate_folder_name(folder) if folder else ""
    if tr_codes:
        _ensure_folder_tree(folder)

    by_code = {r["code"]: r for r in ds["rows"] if r.get("code")}
    jobs_list = []  # (code, row, want_transcribe)
    for code in all_codes:
        row = by_code.get(code)
        if row:
            jobs_list.append((code, row, code in tr_codes))

    def _task(job, log):
        downloaded = failed = transcribing = skipped_no_video = 0
        task_ids, media_files = [], []
        total = len(jobs_list)
        for i, (code, row, want_tr) in enumerate(jobs_list, 1):
            job["progress"] = {"done": i - 1, "target": total}
            medias = [m for m in row.get("media_urls", []) if m.get("url")]
            platform = (row.get("platform") or "Instagram")
            is_ig = (platform == "Instagram")
            if is_ig and not medias:
                failed += 1
                log(f"{code}: sem mídia")
                continue
            name = _social_nice_name(row)
            base = f"ig_{re.sub(r'[^A-Za-z0-9_-]', '', code)}"
            if want_meta:
                # Sidecar ao lado da mídia (não polui media.json, que lê só o índice):
                # legenda.txt + meta.json com likes/views/ER/hashtags, como no IGSorter.
                try:
                    with open(os.path.join(UPLOAD_DIR, base + ".legenda.txt"), "w", encoding="utf-8") as f:
                        f.write(row.get("caption") or "")
                    meta = {k: row.get(k) for k in ("code", "url", "type", "date", "likes",
                            "comments", "reshares", "views", "er", "duration_s", "hashtags", "username")}
                    meta["thumb_url"] = row.get("thumb_url")
                    with open(os.path.join(UPLOAD_DIR, base + ".meta.json"), "w", encoding="utf-8") as f:
                        json.dump(meta, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass
                # Capa como sidecar. O cache de thumbs existe, mas é indexado por
                # hash da URL — a partir do arquivo de mídia não há como chegar
                # nele. Sem gravar aqui, a capa fica inalcançável no download.
                thumb = row.get("thumb_url")
                if thumb:
                    capa = os.path.join(UPLOAD_DIR, base + ".capa.jpg")
                    if not (os.path.exists(capa) and os.path.getsize(capa) > 0):
                        try:
                            social_downloader.download_media(thumb, capa, timeout=20)
                        except Exception:
                            pass   # capa é acessório: nunca derruba o download da mídia
            downloaded_items = []  # (filename, fpath, is_video)
            if is_ig:
                for n, m in enumerate(medias, 1):
                    ext = ".mp4" if m["type"] == "video" else ".jpg"
                    suffix = f"_{n}" if len(medias) > 1 else ""
                    filename = f"{base}{suffix}{ext}"
                    # A coleta é sempre do admin, então a mídia baixada nasce privada
                    # (ele publica depois o que a equipe pode ver).
                    _mark_pending_visibility(filename, VIS_PRIVATE)
                    fpath = os.path.join(UPLOAD_DIR, filename)
                    try:
                        if not (os.path.exists(fpath) and os.path.getsize(fpath) > 0):
                            _social_baixar(m["url"], fpath, row.get("url"), log, code)
                        # Confere o resultado SEMPRE, inclusive quando o arquivo já
                        # existia: um 0 byte de execução anterior não pode virar
                        # "sucesso" e seguir para a transcrição.
                        ok, motivo = _media_utilizavel(fpath, precisa_audio=False)
                        if not ok:
                            try:
                                os.remove(fpath)
                            except OSError:
                                pass
                            raise RuntimeError(motivo)
                        downloaded += 1
                        log(f"{code}: {filename}")
                    except Exception as e:
                        failed += 1
                        log(f"{code}: erro {e}")
                        continue
                    downloaded_items.append((filename, fpath, m["type"] == "video"))
            else:
                # TikTok/YouTube/Facebook: a interceptação não dá uma URL de CDN
                # direta e utilizável, então baixa pelo próprio link do post via
                # medialink (yt-dlp + plano B do navegador logado).
                fn = f"{base}.mp4"
                _mark_pending_visibility(fn, VIS_PRIVATE)
                fpath = os.path.join(UPLOAD_DIR, fn)
                if not (SOCIAL_MULTI_OK and row.get("url")):
                    failed += 1
                    log(f"{code}: sem forma de baixar (rede {platform})")
                else:
                    tmpdir = tempfile.mkdtemp(dir=UPLOAD_DIR)
                    try:
                        if not (os.path.exists(fpath) and os.path.getsize(fpath) > 0):
                            with _block_internal_egress():
                                res = social_medialink.download(row["url"], dest=tmpdir, on_progress=None)
                            os.replace(res["file"], fpath)
                        ok, motivo = _media_utilizavel(fpath, precisa_audio=False)
                        if not ok:
                            try:
                                os.remove(fpath)
                            except OSError:
                                pass
                            raise RuntimeError(motivo)
                        downloaded += 1
                        log(f"{code}: {fn}")
                        downloaded_items.append((fn, fpath, True))
                    except Exception as e:
                        failed += 1
                        log(f"{code}: erro {e}")
                    finally:
                        shutil.rmtree(tmpdir, ignore_errors=True)

            # O que vai para a transcrição (se pedido): o primeiro vídeo baixado.
            transcribe_item = next((it for it in downloaded_items if it[2]), None) if want_tr else None
            if transcribe_item:
                fpath, filename = transcribe_item[1], transcribe_item[0]
                # Última barreira antes do Whisper: sem faixa de áudio a
                # transcrição só produziria um erro de ffmpeg incompreensível.
                ok, motivo = _media_utilizavel(fpath, precisa_audio=True)
                if not ok:
                    failed += 1
                    log(f"{code}: não enviado para transcrição — {motivo}")
                else:
                    meta = _social_meta_from_row(row, filename, ds.get("profile"),
                                                 ds.get("collected_at"))
                    tid = _social_start_transcription(fpath, filename, name, row.get("url"),
                                                      model, language, task, do_filter, folder,
                                                      social_meta=meta)
                    task_ids.append(tid)
                    transcribing += 1
            elif want_tr:
                skipped_no_video += 1
                log(f"{code}: sem vídeo p/ transcrever")

            # Registra em media.json TODOS os baixados — menos o que foi p/ a
            # transcrição (esse é registrado por _social_start_transcription).
            # Cobre carrosséis com vários vídeos: sem isso, os vídeos além do
            # primeiro ficariam órfãos no disco (fora do media.json).
            for filename, fpath, is_video in downloaded_items:
                if transcribe_item and filename == transcribe_item[0]:
                    continue
                _save_media(filename, name, url=row.get("url"), is_transcribed=False, status="done")
                media_files.append(filename)
            time.sleep(0.3)  # respiro entre downloads
        job["progress"] = {"done": total, "target": total}
        return {"downloaded": downloaded, "failed": failed,
                "transcribing": transcribing, "skipped_no_video": skipped_no_video,
                "task_ids": task_ids, "media_files": media_files}

    return {"job_id": social_jobs.start("fetch", _task)}

@app.post("/api/social/export")
async def api_social_export(ds_id: str = Form(...), sort: str = Form("er")):
    """Gera Excel (+ CSV) da coleta, com aba de Tendências. Miniaturas entram só
    se o Pillow estiver instalado — sem ele, sai sem thumbs (resto igual)."""
    _require_social()
    if not SOCIAL_EXCEL_OK:
        raise HTTPException(500, "Exportação indisponível (openpyxl não instalado).")
    try:
        ds = social_core.load_dataset(social_core.dataset_path(ds_id))
    except FileNotFoundError:
        raise HTTPException(404, "coleta não encontrada")
    res = social_excel.export_excel(ds, sort=sort, thumbs=social_excel.thumbs_supported())
    return {"excel": os.path.basename(res["excel"]),
            "csv": os.path.basename(res.get("csv", "")) if res.get("csv") else None,
            "thumbs": social_excel.thumbs_supported()}

@app.post("/api/social/comments")
async def api_social_comments(
    ds_id:        str = Form(...),
    codes:        str = Form(...),      # JSON com os códigos selecionados
    max_comments: int = Form(300),      # teto por post
):
    """Baixa os comentários dos posts selecionados (roda em background).

    Abre cada post no ego lite e lê as respostas de comentário que a própria
    rede busca — mesma técnica da coleta de feed. Gera um CSV (+ JSON) em
    EXPORT_DIR, baixável por /api/social/export-file/."""
    _require_social()
    if not SOCIAL_COMMENTS_OK:
        raise HTTPException(500, "Coleta de comentários indisponível (falha ao importar social/comments.py).")
    if not social_collector.ego_available():
        raise HTTPException(400, "ego lite não encontrado — instale-o para coletar comentários.")
    try:
        code_list = [str(c) for c in (json.loads(codes) or [])]
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(400, "lista de seleção inválida")
    if not code_list:
        raise HTTPException(400, "Nenhum post selecionado.")
    if len(code_list) > 25:
        raise HTTPException(400, "Selecione no máximo 25 posts por vez (cada post abre o navegador).")
    max_comments = max(10, min(int(max_comments), 5000))

    try:
        ds = social_core.load_dataset(social_core.dataset_path(ds_id))
    except FileNotFoundError:
        raise HTTPException(404, "coleta não encontrada")
    by_code = {r["code"]: r for r in ds["rows"] if r.get("code")}
    posts = [by_code[c] for c in code_list if c in by_code]
    if not posts:
        raise HTTPException(400, "Os posts selecionados não estão nesta coleta.")

    def _task(job, log):
        def on_post(i, total, code):
            job["progress"] = {"done": i - 1, "target": total}
            log(f"Lendo comentários de {code} ({i}/{total})…")

        def on_progress(n, msg=None):
            if n is not None:
                job["progress"] = dict(job.get("progress") or {}, comments=n)
            elif msg:
                log(msg)

        res = social_comments.collect_for_posts(
            posts, max_comments=max_comments, on_progress=on_progress,
            on_post=on_post, log=log)
        log(f"{res['count']} comentário(s) de {res['posts']} post(s).")
        return res

    return {"job_id": social_jobs.start("comments", _task)}

@app.get("/api/social/export-file/{name}")
async def api_social_export_file(name: str):
    """Baixa uma planilha já gerada (só arquivos dentro de EXPORT_DIR)."""
    _require_social()
    safe = os.path.basename(name)
    path = os.path.join(social_core.EXPORT_DIR, safe)
    if not os.path.isfile(path):
        raise HTTPException(404, "arquivo não encontrado")
    low = safe.lower()
    media = "text/csv" if low.endswith(".csv") else \
            "application/json" if low.endswith(".json") else \
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return FileResponse(path, media_type=media, filename=safe)

@app.get("/api/stats")
async def api_stats(request: Request):
    # Os números do topo da tela têm que bater com a lista que o usuário vê.
    history = _scope_entries(_load_history(), _role_of(request))
    total_secs = sum(h.get("duration_secs", 0) for h in history)
    h, rem = divmod(int(total_secs), 3600)
    m      = rem // 60
    return {
        "total":    len(history),
        "duration": f"{h}h {m}m" if h else (f"{m}m" if m else "0m"),
    }

# -- Media
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv", ".mpeg", ".mpg", ".m4v"}
_AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".wma", ".flac"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".avif", ".tiff"}

def _media_type_for(filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    if ext in _VIDEO_EXTS: return "video"
    if ext in _AUDIO_EXTS: return "audio"
    if ext in _IMAGE_EXTS: return "image"
    return "other"

@app.get("/api/media-history")
async def api_media_history(request: Request):
    """Returns the media catalog enriched with live disk state:
       - on_disk: whether the original upload file is still physically present
         (the Biblioteca de Mídia tab only lists what's actually still on disk)
       - size_bytes: recomputed from disk when on_disk — the stored value is
         only a snapshot from when the file was first saved, and can go stale
       - type: 'audio' | 'video' | 'other', derived from the extension, so the
         UI can filter without re-deriving it per row"""
    media = _scope_entries(_load_media(), _role_of(request))
    try:
        on_disk_set = set(os.listdir(UPLOAD_DIR))
    except OSError:
        on_disk_set = set()
    # Biblioteca e Transcrições são a MESMA mídia vista de dois ângulos, ligadas
    # pelo nome do arquivo. Sem este cruzamento, a Biblioteca não sabia dizer se
    # o item já tem transcrição — e o usuário tinha que procurar na outra aba.
    # Idem: só o histórico visível para o papel (status, modelo, data e task_id
    # de uma transcrição privada não podem vazar via o item de mídia público).
    historico = {h.get("file"): h for h in _scope_entries(_load_history(), _role_of(request))
                 if h.get("file")}
    out = []
    for m in media:
        entry = dict(m)
        filename = entry.get("file") or ""
        on_disk = filename in on_disk_set
        entry["on_disk"] = on_disk
        if on_disk:
            try:
                entry["size_bytes"] = os.path.getsize(os.path.join(UPLOAD_DIR, filename))
            except OSError:
                pass
        entry["type"] = _media_type_for(filename)
        entry["visibility"] = _vis_of(entry)
        # Capa, legendas e metadados que vieram no mesmo download. Sem isto
        # eles existiam no disco e no ZIP, mas em lugar nenhum da tela — o
        # usuário marcava a opção e não via nada acontecer.
        entry["extras"] = [
            {"kind": sufixo, "label": _SIDECAR_ROTULOS.get(sufixo, sufixo),
             "file": os.path.basename(caminho),
             "size_bytes": os.path.getsize(caminho) if os.path.exists(caminho) else 0}
            for caminho, sufixo in _sidecars_for(filename)
        ] if on_disk else []
        h = historico.get(filename)
        entry["transcript"] = {
            "status": h.get("status"),
            "model": h.get("mode") or h.get("model"),
            "date": h.get("date"),
            "task_id": h.get("task_id"),
        } if h else None
        out.append(entry)
    return out

# Como cada sidecar é entregue. O tipo é EXPLÍCITO: deixar o Starlette
# adivinhar a partir do nome é o que transforma um arquivo enviado por
# terceiro numa página executando no domínio do app.
_SIDECAR_MIME = {
    ".capa.jpg":     ("image/jpeg", True),
    ".legendas.srt": ("text/plain; charset=utf-8", False),
    ".legenda.txt":  ("text/plain; charset=utf-8", False),
    ".meta.json":    ("application/json", False),
}


@app.get("/api/download-media-full/{filename}")
async def api_download_media_full(filename: str, request: Request):
    """A mídia + tudo que veio com ela, num ZIP só.

    O download de um item entregava apenas o arquivo de mídia: capa, legendas,
    metadados e a transcrição ficavam de fora, cada um atrás de um caminho
    diferente. Aqui sai o pacote completo do item.
    """
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    caminho = os.path.join(UPLOAD_DIR, filename)
    if not os.path.isfile(caminho):
        raise HTTPException(404, "Mídia não encontrada no servidor")

    exibicao = _original_media_name_for(filename) or filename
    base_exibicao = os.path.splitext(exibicao)[0]
    zip_path = os.path.join(DATA_DIR, f"midia_{uuid.uuid4().hex[:8]}.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(caminho, exibicao)
        for sc_path, sc_ext in _sidecars_for(filename):
            zf.write(sc_path, base_exibicao + sc_ext)
        # A transcrição é do MESMO item — se existe, vai junto. Quem baixa "tudo"
        # não quer descobrir depois que o texto ficou noutra aba.
        dir_result = os.path.join(RESULTS_DIR, _result_base(filename))
        if os.path.isdir(dir_result):
            _ensure_markdown(filename)
            base = _result_base(filename)
            for nome in sorted(os.listdir(dir_result)):
                if nome.startswith(base):
                    zf.write(os.path.join(dir_result, nome),
                             os.path.join("transcricao", base_exibicao + nome[len(base):]))
    return FileResponse(zip_path, filename=f"{base_exibicao}_completo.zip",
                        background=BackgroundTask(_safe_remove, zip_path))


@app.get("/api/media-extra/{filename}/{kind}")
async def api_media_extra(filename: str, kind: str, request: Request,
                          inline: str = ""):
    """Serve a capa/legenda/metadados de uma mídia.

    A permissão é a DA MÍDIA, não do sidecar: quem pode ver o vídeo pode ver a
    capa dele. O sidecar não tem entrada própria no catálogo, então não teria
    visibilidade para consultar.
    """
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    sufixo = "." + kind.strip(".")
    # Casa contra a lista fechada em vez de montar o nome com o que veio na
    # URL — `kind` é entrada do usuário e não pode virar parte de um caminho.
    sufixo = next((e for e in _SIDECAR_EXTS if e == sufixo or e.lstrip(".") == kind), None)
    if not sufixo:
        raise HTTPException(404, "Extra não encontrado")
    caminho = next((c for c, e in _sidecars_for(filename) if e == sufixo), None)
    if not caminho:
        raise HTTPException(404, "Extra não encontrado")
    mime, pode_inline = _SIDECAR_MIME.get(sufixo, ("application/octet-stream", False))
    base = os.path.splitext(_original_media_name_for(filename) or filename)[0]
    if inline == "1" and pode_inline:
        return FileResponse(caminho, media_type=mime)
    return FileResponse(caminho, media_type=mime, filename=base + sufixo)


@app.get("/api/download-media/{filename}")
async def api_download_media(filename: str, request: Request):
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    path = os.path.join(UPLOAD_DIR, filename)
    if not os.path.exists(path):
        raise HTTPException(404, "Mídia não encontrada no servidor")
    return FileResponse(path, filename=_original_media_name_for(filename))

# Arquivos que acompanham uma mídia sem serem mídia. O nome é sempre
# `<base><ext>`, para a relação com o arquivo principal ser óbvia no disco,
# no ZIP e na tela.
_SIDECAR_EXTS = (".legenda.txt", ".meta.json", ".capa.jpg", ".legendas.srt")

# Rótulo de cada sidecar na Biblioteca — é o que o usuário lê no chip.
_SIDECAR_ROTULOS = {
    ".capa.jpg":     "Capa",
    ".legendas.srt": "Legendas",
    ".legenda.txt":  "Texto do post",
    ".meta.json":    "Metadados",
}

# Para onde cada extra devolvido pelo medialink é renomeado.
_EXTRA_PARA_SIDECAR = {"capa": ".capa.jpg", "legendas": ".legendas.srt",
                       "meta": ".meta.json"}


def _extras_ao_lado(stem: str, midia: str) -> dict:
    """Acha, no UPLOAD_DIR, os arquivos que o yt-dlp gravou junto desta mídia.

    Filtra pelo stem — o mesmo diretório guarda todos os downloads, então
    varrer por extensão sem prefixo pegaria a capa de outro item.
    """
    achados = {}
    try:
        nomes = os.listdir(UPLOAD_DIR)
    except OSError:
        return achados
    for nome in sorted(nomes):
        if nome == midia or not nome.startswith(stem):
            continue
        # Já está na convenção final (retry de um download que deu certo antes).
        if nome.endswith(_SIDECAR_EXTS):
            continue
        for tipo, exts in social_medialink.EXTRA_EXTS.items():
            if nome.lower().endswith(exts) and tipo not in achados:
                achados[tipo] = os.path.join(UPLOAD_DIR, nome)
                break
    return achados


def _guardar_extras(base: str, extras: dict) -> None:
    """Move capa/legendas/metadados do tmp para a convenção `<base><ext>`.

    O yt-dlp nomeia cada um do seu jeito (.webp, .pt.vtt, .info.json); aqui
    eles viram nomes previsíveis, que _sidecars_for encontra a partir do
    arquivo de mídia. Um extra é acessório: falhar em mover um deles nunca
    pode derrubar o download que já deu certo.
    """
    for tipo, origem in (extras or {}).items():
        destino_ext = _EXTRA_PARA_SIDECAR.get(tipo)
        if not destino_ext or not origem or not os.path.isfile(origem):
            continue
        try:
            os.replace(origem, os.path.join(UPLOAD_DIR, base + destino_ext))
        except OSError:
            pass

def _sidecars_for(filename: str) -> list[tuple[str, str]]:
    """Sidecars de metadados gravados ao lado de uma mídia social baixada com a
    opção "Metadados": legenda, métricas (likes/views/ER/hashtags) e capa.

    Retorna [(caminho_no_disco, sufixo)] — o sufixo é anexado ao nome de
    exibição pelo chamador, para que no ZIP a legenda fique ao lado do vídeo
    com o mesmo nome-base e a relação entre eles seja óbvia.

    Num carrossel (`<base>_1.mp4`, `<base>_2.mp4`) os sidecars são do POST, não
    de cada arquivo — por isso o sufixo `_N` também é procurado sem ele.

    Vale para QUALQUER mídia, não só a da aba de Redes Sociais: o Download
    Avançado grava os mesmos sidecars quando as opções de capa/legenda/
    metadados estão marcadas, e enquanto isto exigia o prefixo `ig_` esses
    arquivos existiam no disco sem nunca aparecer em lugar nenhum."""
    stem = os.path.splitext(filename)[0]
    base = re.sub(r"_\d+$", "", stem)
    out = []
    for ext in _SIDECAR_EXTS:
        # O nome exato ganha da base: um item de carrossel pode ter legenda
        # própria, e nesse caso a do post não deve substituí-la.
        for candidato in (stem, base):
            p = os.path.join(UPLOAD_DIR, candidato + ext)
            if os.path.isfile(p):
                out.append((p, ext))
                break
    return out

@app.post("/api/download-media-zip")
async def api_download_media_zip(request: Request, files: str = Form(...),
                                 include_meta: str = Form("true")):
    """Baixa em um único ZIP os originais selecionados na Biblioteca de Mídia.

    Sem isto, "baixar vários" só poderia disparar um download por arquivo — o
    navegador bloqueia downloads múltiplos automáticos depois dos primeiros, e
    o usuário terminaria com parte da seleção sem perceber."""
    try:
        filenames = json.loads(files)
        if not isinstance(filenames, list):
            raise ValueError("files deve ser uma lista")
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(400, f"Parâmetro 'files' inválido: {e}")
    if not filenames:
        raise HTTPException(400, "Nenhum arquivo selecionado")

    uploads_real = os.path.realpath(UPLOAD_DIR)
    entries = []
    for fn in filenames:
        if not isinstance(fn, str):
            raise HTTPException(400, "Cada item de 'files' deve ser string")
        fn = _safe_filename(fn)
        # Mesma regra da rota individual: um item privado no meio da seleção é
        # pedido forjado, então derruba o ZIP inteiro em vez de sair de fora.
        _require_file_access(fn, request)
        path = os.path.join(UPLOAD_DIR, fn)
        if os.path.commonpath([os.path.realpath(path), uploads_real]) != uploads_real:
            continue
        if os.path.isfile(path):
            entries.append((fn, path, _original_media_name_for(fn)))

    if not entries:
        raise HTTPException(404, "Nenhum dos arquivos selecionados está no servidor")

    # Nomes de exibição podem repetir (dois posts com a mesma legenda viram o
    # mesmo nome); o ZIP é plano, então desempata com " (2)", " (3)"…
    used: set[str] = set()
    def _unique(name: str) -> str:
        if name not in used:
            used.add(name)
            return name
        stem, ext = os.path.splitext(name)
        n = 2
        while f"{stem} ({n}){ext}" in used:
            n += 1
        out = f"{stem} ({n}){ext}"
        used.add(out)
        return out

    zip_name = f"midias_selecionadas_{uuid.uuid4().hex[:8]}.zip"
    zip_path = os.path.join(DATA_DIR, zip_name)
    # ZIP_STORED, não DEFLATED: vídeo/áudio já vêm comprimidos, então deflate
    # gastaria CPU (e tempo, em seleções de centenas de MB) para ganhar ~0%.
    want_meta = str(include_meta).lower() != "false"
    # Sidecars são do POST, não de cada arquivo: num carrossel os dois vídeos
    # compartilham a mesma legenda/capa. Sem este controle, o mesmo .meta.json
    # entraria duas vezes (como "… (2)"), sugerindo metadados diferentes.
    sidecars_feitos: set[str] = set()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
        for fn, path, display in entries:
            stem_exibicao = os.path.splitext(_unique(display))[0]
            zf.write(path, stem_exibicao + os.path.splitext(display)[1])
            if not want_meta:
                continue
            for sc_path, sc_ext in _sidecars_for(fn):
                if sc_path in sidecars_feitos:
                    continue
                sidecars_feitos.add(sc_path)
                # Mesmo nome-base do vídeo + sufixo do sidecar, para que legenda,
                # métricas e capa fiquem visivelmente atreladas ao arquivo certo.
                zf.write(sc_path, _unique(stem_exibicao + sc_ext))

    return FileResponse(zip_path, filename="midias_selecionadas.zip",
                        background=BackgroundTask(_safe_remove, zip_path))

def _cleanup_social_sidecars(filename: str) -> None:
    """Ao deletar uma mídia, remove os sidecars .legenda.txt / .meta.json /
    .capa.jpg quando não sobra mais nenhuma mídia do mesmo post — senão os metadados ficariam órfãos no disco.

    A capa é `<base>.capa.jpg`, cujo stem (`<base>.capa`) não casa com o padrão
    de mídia `<base>(_N)?` testado abaixo — então ela nunca é confundida com um
    item de carrossel que ainda restaria."""
    stem = os.path.splitext(filename)[0]
    base = re.sub(r"_\d+$", "", stem)  # tira sufixo _1/_2 de carrossel
    # O sidecar do arquivo em si morre com ele; o do post só quando o post
    # inteiro sai (ver a checagem de `remaining` abaixo).
    if base != stem:
        for ext in _SIDECAR_EXTS:
            _safe_remove(os.path.join(UPLOAD_DIR, stem + ext))
    try:
        remaining = any(
            f.startswith(base) and os.path.splitext(f)[1].lower() in (_VIDEO_EXTS | _AUDIO_EXTS | {".jpg", ".jpeg", ".png"})
            and re.fullmatch(re.escape(base) + r"(_\d+)?", os.path.splitext(f)[0])
            for f in os.listdir(UPLOAD_DIR)
        )
    except OSError:
        remaining = True
    if not remaining:
        for ext in _SIDECAR_EXTS:
            _safe_remove(os.path.join(UPLOAD_DIR, base + ext))

@app.delete("/api/delete-media/{filename}")
async def api_delete_media(filename: str, request: Request):
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    if _active_task_for(filename):
        raise HTTPException(409, "Este arquivo está em uso agora. "
                                 "Cancele a tarefa antes de excluir.")
    path = os.path.join(UPLOAD_DIR, filename)
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception as e:
            _log_interno("delete", e)
            raise HTTPException(500, "Erro ao apagar o arquivo. Detalhes no log do servidor.")
    _cleanup_social_sidecars(filename)

    with _media_lock:
        media = _load_media()
        media = [m for m in media if m.get("file") != filename]
        _atomic_write_json(MEDIA_FILE, media)
    return {"status": "ok"}


# ── Cleanup of old media files (retention policy) ─────────────
#
# Policy: the audio/video originals in .whisper_data/uploads/ are kept on disk
# so the user can re-download or re-transcribe. After 7 days they are flagged
# for cleanup. The user may ignore the warning or confirm the deletion — it is
# never automatic. **Transcriptions are NEVER touched by this** — they live in
# results/ and history.json and remain available even after the media is gone.

def _audit_old_media(min_age_days: float = 7.0) -> dict:
    """Return all media uploads older than `min_age_days`, plus totals."""
    cutoff_secs = min_age_days * 86400
    now = time.time()
    items: list[dict] = []
    total_bytes = 0
    for entry in _load_media():
        filename = entry.get("file") or ""
        if not filename:
            continue
        path = os.path.join(UPLOAD_DIR, filename)
        if not os.path.exists(path):
            continue  # file already gone (no point listing it for cleanup)
        # Nunca listar arquivo em uso. `queued_at` é PRESERVADO num retry, então
        # um arquivo antigo re-enfileirado hoje continua parecendo velho aqui —
        # e a faxina apagava o original no meio do model.transcribe().
        if entry.get("status") in _ACTIVE_STATES or _em_uso_ou_edicao(filename):
            continue          # em uso agora, ou em edição (o editor precisa do original)
        # Prefer queued_at (when first ingested); fall back to file mtime.
        ts = entry.get("queued_at") or os.path.getmtime(path)
        age = now - ts
        if age < cutoff_secs:
            continue
        size = os.path.getsize(path)
        total_bytes += size
        items.append({
            "file":            filename,
            "name":            entry.get("name") or filename,
            "size_bytes":      size,
            "age_days":        round(age / 86400, 1),
            "is_transcribed":  bool(entry.get("is_transcribed")),
            "date":            entry.get("date") or "",
            "url":             entry.get("url"),
        })
    return {
        "count":       len(items),
        "total_bytes": total_bytes,
        "min_age_days": min_age_days,
        "items":       items,
    }

@app.get("/api/media/older-than")
async def api_media_older_than(request: Request, days: float = 7.0):
    """List media files older than N days (default 7) so the UI can prompt
    cleanup. Transcriptions are NEVER included — only the audio/video originals
    in uploads/ that have aged past the retention window.
    Admin-only: a faxina varre o disco inteiro, incluindo itens privados."""
    _require_admin(request)
    days = max(0.0, float(days))
    return _audit_old_media(days)

@app.post("/api/media/cleanup")
async def api_media_cleanup(request: Request, files: str = Form(...)):
    """Bulk-delete a list of media uploads (audio/video originals only).
    `files` is a comma-separated list of safe filenames. Transcriptions linked
    to these files are preserved — they keep working from results/.
    Admin-only: é uma exclusão em massa sobre todo o acervo."""
    _require_admin(request)
    requested = [_safe_filename(f.strip()) for f in (files or "").split(",") if f.strip()]
    if not requested:
        raise HTTPException(400, "Nenhum arquivo informado")

    deleted = 0
    freed_bytes = 0
    failed: list[str] = []
    skipped_active: list[str] = []
    for filename in requested:
        # Segunda linha de defesa (a primeira é _audit_old_media não listar):
        # a exclusão em lote da Biblioteca chega aqui direto, sem passar por lá.
        if _em_uso_ou_edicao(filename):
            skipped_active.append(filename)
            continue
        path = os.path.join(UPLOAD_DIR, filename)
        # Path-traversal guard: ensure final path is still inside UPLOAD_DIR
        if os.path.commonpath([os.path.realpath(path), os.path.realpath(UPLOAD_DIR)]) != os.path.realpath(UPLOAD_DIR):
            failed.append(filename); continue
        if os.path.exists(path):
            try:
                freed_bytes += os.path.getsize(path)
                os.remove(path)
                deleted += 1
            except OSError:
                failed.append(filename)

    # Drop those entries from media.json (transcriptions stay in history.json untouched).
    # Os pulados por estarem em uso ficam FORA desta remoção: tirar a entrada do
    # catálogo sem apagar o arquivo deixaria o item invisível na tela e o disco
    # ocupado do mesmo jeito.
    removidos = set(requested) - set(skipped_active)
    with _media_lock:
        media = [m for m in _load_media() if m.get("file") not in removidos]
        _atomic_write_json(MEDIA_FILE, media)

    return {"deleted": deleted, "freed_bytes": freed_bytes, "failed": failed,
            "skipped_active": skipped_active}


# -- Transcription
@app.post("/api/transcribe")
async def api_transcribe(
    request:         Request,
    background_tasks: BackgroundTasks,
    file:            UploadFile = File(...),
    model:           str        = Form("turbo"),
    language:        str        = Form("pt"),
    task:            str        = Form("transcribe"),
    filter_fillers:  str        = Form("false"),
    folder:          str        = Form(""),
    objetivo:        str        = Form("transcrever"),   # transcrever | editar
    perfil_edicao:   str        = Form("adin"),
    pausas_ia:       str        = Form("true"),
):
    _validate_transcribe_params(model, task)
    edicao = _edicao_do_form(objetivo, perfil_edicao, pausas_ia, task)
    original_name = file.filename or f"audio_{uuid.uuid4().hex[:8]}.mp3"
    task_id  = str(uuid.uuid4())
    # O nome de exibição (original_name) é preservado como veio. Já o nome que vai
    # para o disco tem separadores e caracteres de controle trocados por "_": o
    # prefixo aleatório já barrava traversal na prática, mas sanitizar é defesa
    # bem menos frágil e ainda evita que um "\n" no nome contamine as listas
    # separadas por quebra de linha usadas nas operações em lote.
    safe_stem = re.sub(r"[/\\\x00-\x1f]+", "_", original_name).strip() \
                or f"audio_{uuid.uuid4().hex[:8]}.mp3"
    filename = f"{task_id[:8]}_{safe_stem}"
    # Enviado por funcionário nasce público; enviado pelo admin nasce privado.
    _mark_pending_visibility(filename, _visibility_for_new(request))

    # Validate/normalize destination folder (auto-create ancestors so the tree shows it)
    folder = _validate_folder_name(folder) if folder else ""
    _ensure_folder_tree(folder)

    # Stream the upload to disk in chunks (never buffer the whole file in RAM)
    # and enforce a size ceiling — prevents memory exhaustion (audit finding #2).
    upload_path = os.path.join(UPLOAD_DIR, filename)
    size = 0
    try:
        with open(upload_path, "wb") as f:
            while True:
                chunk = await file.read(UPLOAD_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        413, f"Arquivo excede o limite de {MAX_UPLOAD_BYTES // (1024*1024)} MB")
                f.write(chunk)
    except HTTPException:
        _safe_remove(upload_path)   # drop the partial upload
        raise
    except Exception as e:
        _safe_remove(upload_path)
        _log_interno("upload", e)
        raise HTTPException(500, "Erro ao salvar o upload. Detalhes no log do servidor.")

    _set_task(task_id, status="queued", progress=0,
              name=original_name, filename=filename)

    # Register immediately in history so it survives refresh
    _save_to_history(filename, {}, model, status="queued", task_id=task_id, original_name=_result_base(original_name),
                     folder=folder, source="upload", task_type=task, filter_fillers=(filter_fillers == "true"),
                     edicao=edicao)
    _save_media(filename, original_name, is_transcribed=True, status="queued")

    t = threading.Thread(
        target=_run_transcription,
        args=(task_id, upload_path, filename, model,
              language, task, filter_fillers == "true"),
        daemon=True,
    )
    t.start()
    return {"task_id": task_id, "filename": filename}

@app.post("/api/transcribe-existing")
async def api_transcribe_existing(request: Request,
                                  files: str = Form(...),
                                  model: str = Form("turbo"),
                                  language: str = Form("pt"),
                                  task: str = Form("transcribe"),
                                  filter_fillers: str = Form("false"),
                                  folder: str = Form(""),
                                  objetivo: str = Form("transcrever"),
                                  perfil_edicao: str = Form("adin"),
                                  pausas_ia: str = Form("true")):
    """Transcreve arquivos que JÁ estão no disco (Biblioteca de Mídia).

    Diferente de /api/transcribe (que recebe um upload) e de /api/retry (que
    refaz o pedido original a partir da URL): aqui a mídia já foi baixada e só
    falta passar pelo Whisper. Sem isto, transcrever um vídeo da Biblioteca
    exigia baixá-lo de novo.

    `files` vem separado por \\n — nome de arquivo pode conter vírgula.
    """
    _validate_transcribe_params(model, task)
    edicao = _edicao_do_form(objetivo, perfil_edicao, pausas_ia, task)
    if edicao is None and isinstance(objetivo, str) and objetivo.strip().lower() == "transcrever" \
            and "objetivo" in (await request.form() if request is not None else {}):
        edicao = False   # escolheu "Só a transcrição" de novo: tira um pedido antigo
    folder = _validate_folder_name(folder) if folder else ""
    _ensure_folder_tree(folder)

    pedidos = [_safe_filename(f.strip()) for f in (files or "").split("\n") if f.strip()]
    if not pedidos:
        raise HTTPException(400, "Nenhum arquivo informado")
    if len(pedidos) > _BATCH_MAX_ITEMS:
        raise HTTPException(400, f"No máximo {_BATCH_MAX_ITEMS} arquivos por vez.")
    _assert_task_capacity(len(pedidos))

    iniciados, ignorados = [], []
    for filename in pedidos:
        _require_file_access(filename, request)
        caminho = os.path.join(UPLOAD_DIR, filename)
        if not os.path.isfile(caminho):
            ignorados.append({"file": filename, "motivo": "o arquivo não está mais no disco"})
            continue
        # Imagem não tem áudio para transcrever, e um arquivo em uso agora
        # geraria duas gravações concorrentes no mesmo destino.
        if _media_type_for(filename) not in ("video", "audio"):
            ignorados.append({"file": filename, "motivo": "não é áudio nem vídeo"})
            continue
        if _active_task_for(filename):
            ignorados.append({"file": filename, "motivo": "já está sendo processado"})
            continue

        task_id = str(uuid.uuid4())
        nome_exibicao = _original_media_name_for(filename) or filename
        _set_task(task_id, status="queued", progress=0,
                  name=nome_exibicao, filename=filename)
        # Entra no histórico já como "queued" para aparecer na lista antes de
        # a thread começar — o mesmo que o upload faz.
        _save_to_history(filename, {}, model, status="queued", task_id=task_id,
                         original_name=_result_base(nome_exibicao), folder=folder,
                         source="library", task_type=task,
                         filter_fillers=(filter_fillers == "true"), edicao=edicao)
        _save_media(filename, nome_exibicao, is_transcribed=True, status="queued")
        threading.Thread(
            target=_run_transcription,
            args=(task_id, caminho, filename, model, language, task,
                  filter_fillers == "true"),
            daemon=True).start()
        iniciados.append({"file": filename, "task_id": task_id})

    if not iniciados:
        motivo = ignorados[0]["motivo"] if ignorados else "nenhum arquivo compatível"
        raise HTTPException(400, f"Nada foi enviado para transcrição: {motivo}.")
    return {"ok": True, "iniciados": iniciados, "ignorados": ignorados,
            "count": len(iniciados)}


@app.get("/api/progress/{task_id}")
async def api_progress(task_id: str, request: Request):
    # task_id is a UUID; reject anything else to prevent abuse
    if not re.fullmatch(r"[0-9a-fA-F-]{8,40}", task_id or ""):
        raise HTTPException(400, "task_id inválido")
    task = _get_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    # O progresso carrega nome do arquivo e erros — mesmo escopo do item.
    _require_file_access(task.get("filename") or "", request)
    return task

@app.post("/api/transcribe/{task_id}/pause")
async def api_pause_download(task_id: str, request: Request):
    """Pausa um download em andamento, preservando o que já baixou.

    Só vale para download: uma transcrição é uma única chamada ao Whisper que
    não dá para interromper no meio (só cancelar, descartando o resultado).
    """
    if not re.fullmatch(r"[0-9a-fA-F-]{8,40}", task_id or ""):
        raise HTTPException(400, "task_id inválido")
    task = _get_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    _require_file_access(task.get("filename") or "", request)
    if task.get("status") not in ("queued", "processing"):
        raise HTTPException(400, "Só dá para pausar um download em andamento.")
    if task.get("phase") not in ("download", None, ""):
        raise HTTPException(400, "Esta etapa não pode ser pausada — só o download.")
    _set_task(task_id, pause_requested=True)
    return {"ok": True, "message": "Pausando… o download para no próximo trecho."}

@app.post("/api/transcribe/{task_id}/resume")
async def api_resume_download(task_id: str, request: Request):
    """Retoma um download pausado, reaproveitando os arquivos parciais."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,40}", task_id or ""):
        raise HTTPException(400, "task_id inválido")
    task = _get_task(task_id)
    if not task:
        # Depois de um restart do servidor a task some da memória (e com ela os
        # dados do resume). O item continua no acervo: reenviar pela tela de
        # download recomeça — os .part ainda no disco são reaproveitados.
        raise HTTPException(404, "Este download não está mais na fila do servidor. "
                                 "Envie a URL de novo — o que já baixou é reaproveitado.")
    _require_file_access(task.get("filename") or "", request)
    if task.get("status") != "paused":
        raise HTTPException(400, "Este download não está pausado.")
    args = task.get("resume_args") or {}
    if not args.get("url"):
        raise HTTPException(400, "Não há dados suficientes para retomar este download.")

    _set_task(task_id, status="queued", phase="download", pause_requested=False,
              name="Retomando download…")
    kwargs = {k: v for k, v in args.items() if k not in ("url", "media_type", "quality")}
    # Avisa a cascata de motores que os parciais no disco são para APROVEITAR,
    # não para limpar — do contrário a retomada apagaria o que a pausa guardou.
    kwargs["resuming"] = True
    threading.Thread(target=_run_download_only,
                     args=(task_id, args["url"], args.get("media_type", "video"),
                           # resume_args foi lido do disco: revalida, senão um
                           # arquivo de estado antigo (ou editado) injetaria uma
                           # qualidade que o seletor não sabe montar.
                           _quality_or_best(args.get("quality"))),
                     kwargs=kwargs, daemon=True).start()
    return {"ok": True, "message": "Retomando de onde parou."}

@app.delete("/api/transcribe/{task_id}")
async def api_cancel_transcribe(task_id: str, request: Request):
    """Request cancellation of any task (download-only, URL→transcribe, or
    file→transcribe). Queued tasks are skipped immediately. In-flight downloads
    abort at the next yt-dlp progress tick. In-flight transcriptions finish the
    current Whisper call (uninterruptible) but discard the result."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,40}", task_id or ""):
        raise HTTPException(400, "task_id inválido")
    task = _get_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    _require_file_access(task.get("filename") or "", request)
    _set_task(task_id, cancel_requested=True)
    # Mark BOTH catalogs so the UI reflects the cancel instantly, regardless of
    # which tab the user is looking at (transcriptions / media library).
    filename = task.get("filename")
    if filename:
        _update_history_status(filename, "cancelled")
        with _media_lock:
            media = _load_media()
            for entry in media:
                if entry.get("file") == filename:
                    entry["status"] = "cancelled"
                    break
            _atomic_write_json(MEDIA_FILE, media)
    return {"status": "cancel_requested", "task_id": task_id}

@app.get("/api/active-tasks")
async def api_active_tasks(request: Request, include_paused: bool = False):
    """Return all in-memory tasks that are still queued or processing.
    Um usuário público só recebe as tarefas dos itens que ele pode ver.

    `include_paused` fica FORA do padrão de propósito: quem chama isto no boot
    religa o polling de progresso, e uma task pausada não tem progresso a
    acompanhar. A Biblioteca de Mídia pede com o parâmetro ligado só para
    descobrir o task_id na hora de retomar (media.json não guarda esse id).
    """
    role = _role_of(request)
    wanted = ("queued", "processing") + (("paused",) if include_paused else ())
    with _tasks_lock:
        alive = {tid: dict(t) for tid, t in _tasks.items()
                 if t.get("status") in wanted}
    if role == auth.ROLE_ADMIN:
        return alive
    # Carrega os catálogos uma vez e reaproveita para todas as tarefas.
    history, media = _load_history(), _load_media()
    return {tid: t for tid, t in alive.items()
            if _visibility_for_file(t.get("filename") or "", history, media) == VIS_PUBLIC}

@app.post("/api/reset-stale")
async def api_reset_stale(request: Request):
    """Mark queued/processing history entries whose task is no longer in memory as interrupted.
    Called by the frontend on page load after a server restart.
    Um usuário público só mexe nas entradas públicas — a tela dele não pode
    reescrever o status de itens privados que ele nem enxerga."""
    role = _role_of(request)
    with _tasks_lock:
        active_ids = set(_tasks.keys())
    with _history_lock:
        history = _load_history()
        changed = 0
        for entry in history:
            if role != auth.ROLE_ADMIN and _vis_of(entry) != VIS_PUBLIC:
                continue
            if entry.get("status") in ("queued", "processing"):
                tid = entry.get("task_id")
                if not tid or tid not in active_ids:
                    entry["status"] = "error"
                    entry["error"]  = (
                        "Transcrição interrompida — o servidor foi reiniciado "
                        "durante o processamento. Envie o arquivo novamente."
                    )
                    changed += 1
        if changed:
            _atomic_write_json(HISTORY_FILE, history)
    return {"reset": changed}

# -- Results
@app.get("/api/result/{filename}")
async def api_result(filename: str, request: Request):
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    result = _load_result_files(filename)
    if result is None:
        raise HTTPException(404, "Resultado não encontrado")
    return result

# -- Downloads
@app.get("/api/download/{filename}/{fmt}")
async def api_download(filename: str, fmt: str, request: Request):
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    base = _result_base(filename)
    d    = os.path.join(RESULTS_DIR, base)
    MAP  = {
        "txt":        (f"{base}.txt",            "text/plain"),
        "srt":        (f"{base}.srt",            "text/plain"),
        "json":       (f"{base}.json",           "application/json"),
        "timestamps": (f"{base}_timestamps.txt", "text/plain"),
        "md":         (f"{base}.md",             "text/markdown"),
    }
    if fmt not in MAP:
        raise HTTPException(400, "Formato inválido")
    if fmt == "md":
        _ensure_markdown(filename)  # lazily generate for transcrições salvas antes do export .md existir
    fname, media = MAP[fmt]
    path = os.path.join(d, fname)
    if not os.path.exists(path):
        raise HTTPException(404, "Arquivo não encontrado")
    original = _nome_seguro_arquivo(_original_name_for(filename))
    ext_map = {"txt": ".txt", "srt": ".srt", "json": ".json", "timestamps": "_timestamps.txt", "md": ".md"}
    download_name = f"{original}{ext_map[fmt]}"
    return FileResponse(path, media_type=media, filename=download_name)

@app.get("/api/download-with-original/{filename}")
async def api_download_with_original(filename: str, request: Request):
    """Zip the transcription files (txt, srt, json, timestamps, md) together with the
    original audio/video upload — if it's still on disk. Lets the user grab the
    transcription AND the source media in a single download. If the original was
    already cleaned up, the ZIP still contains the transcription files."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    base = _result_base(filename)
    d = os.path.join(RESULTS_DIR, base)
    # Defense-in-depth: keep the results dir inside RESULTS_DIR
    if os.path.commonpath([os.path.realpath(d), os.path.realpath(RESULTS_DIR)]) != os.path.realpath(RESULTS_DIR):
        raise HTTPException(400, "Filename inválido")
    if not os.path.isdir(d):
        raise HTTPException(404, "Resultado não encontrado")

    _ensure_markdown(filename)  # inclui .md mesmo em transcrições salvas antes do export existir

    display    = _nome_seguro_arquivo(_original_name_for(filename))        # user-facing stem, e.g. "Minha Aula"
    media_name = _nome_seguro_arquivo(_original_media_name_for(filename))   # with extension, e.g. "Minha Aula.mp3"

    zip_name = f"{base}_completo_{uuid.uuid4().hex[:8]}.zip"
    zip_path = os.path.join(DATA_DIR, zip_name)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # Transcription files: rename from internal base to the friendly display name
        for fname in sorted(os.listdir(d)):
            if fname.startswith(base):
                suffix = fname[len(base):]              # ".txt", ".srt", "_timestamps.txt", ...
                zf.write(os.path.join(d, fname), display + suffix)
        # Original media, only if it's still present inside UPLOAD_DIR
        upload_path = os.path.join(UPLOAD_DIR, filename)
        if (os.path.commonpath([os.path.realpath(upload_path), os.path.realpath(UPLOAD_DIR)])
                == os.path.realpath(UPLOAD_DIR) and os.path.exists(upload_path)):
            zf.write(upload_path, media_name)
        # Capa, legendas e metadados que vieram no mesmo download. Levam o
        # nome-base de exibição, para no ZIP ficar óbvio de qual mídia são.
        for sc_path, sc_ext in _sidecars_for(filename):
            zf.write(sc_path, display + sc_ext)

    # Delete the temp ZIP once it's been streamed to the client (finding #4)
    return FileResponse(zip_path, filename=f"{display}_completo.zip",
                        background=BackgroundTask(_safe_remove, zip_path))

@app.get("/api/download-all")
async def api_download_all(request: Request):
    # Unique temp name so concurrent requests don't corrupt each other's ZIP
    # (finding #4); deleted after the response is streamed.
    zip_path = os.path.join(DATA_DIR, f"todas_transcricoes_{uuid.uuid4().hex[:8]}.zip")
    # ATENÇÃO: não dá para varrer results/ direto — a pasta contém o acervo
    # inteiro. Montamos a lista de diretórios permitidos a partir do histórico
    # já filtrado pelo papel de quem pediu.
    allowed_dirs = {_result_base(h.get("file") or "")
                    for h in _scope_entries(_load_history(), _role_of(request))}
    allowed_dirs.discard("")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for d in os.listdir(RESULTS_DIR):
            if d not in allowed_dirs:
                continue
            full_d = os.path.join(RESULTS_DIR, d)
            if os.path.isdir(full_d):
                for fname in os.listdir(full_d):
                    zf.write(os.path.join(full_d, fname), os.path.join(d, fname))
    return FileResponse(zip_path, filename="todas_transcricoes.zip",
                        background=BackgroundTask(_safe_remove, zip_path))

@app.post("/api/download-selected-zip")
async def api_download_selected_zip(request: Request, files: str = Form(...),
                                    formats: str = Form("txt,srt,json,timestamps")):
    """Download only the selected transcriptions as a ZIP.
    `files` is a JSON array of filenames (history ids) to include.
    `formats` is a comma-separated list of formats to include:
    any subset of {txt, srt, json, timestamps, md}."""
    try:
        filenames = json.loads(files)
        if not isinstance(filenames, list):
            raise ValueError("files deve ser uma lista")
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(400, f"Parâmetro 'files' inválido: {e}")

    if not filenames:
        raise HTTPException(400, "Nenhum arquivo selecionado")

    # Parse format whitelist
    valid_formats = {"txt", "srt", "json", "timestamps", "md"}
    chosen = {f.strip().lower() for f in formats.split(",") if f.strip()}
    chosen &= valid_formats
    if not chosen:
        raise HTTPException(400, "Selecione ao menos um formato (txt, srt, json, timestamps, md)")

    # Map each format to the suffix that appears after the internal base filename
    suffix_for = {
        "txt":        ".txt",
        "srt":        ".srt",
        "json":       ".json",
        "timestamps": "_timestamps.txt",
        "md":         ".md",
    }
    allowed_suffixes = {suffix_for[f] for f in chosen}

    # Validate each filename (prevents path traversal) and collect existing dirs
    results_real = os.path.realpath(RESULTS_DIR)
    # Loaded once and reused for every _ensure_markdown() call below, instead of
    # each call re-reading history.json for its own lookup.
    history_cache = _load_history() if "md" in chosen else None
    entries = []
    for fn in filenames:
        if not isinstance(fn, str):
            raise HTTPException(400, "Cada item de 'files' deve ser string")
        fn = _safe_filename(fn)
        # Um item privado no meio da seleção derruba o ZIP inteiro com 404, em
        # vez de sair sem ele: a tela de um usuário público só lista itens
        # públicos, então uma seleção mista significa pedido forjado.
        _require_file_access(fn, request)
        base = _result_base(fn)
        d = os.path.join(RESULTS_DIR, base)
        # Defense-in-depth: ensure path stays inside RESULTS_DIR
        if os.path.commonpath([os.path.realpath(d), results_real]) != results_real:
            continue
        if os.path.isdir(d):
            if "md" in chosen:
                _ensure_markdown(fn, history_cache)  # gera .md se a transcrição é anterior ao export
            entries.append((base, d, _nome_seguro_arquivo(_original_name_for(fn))))

    if not entries:
        raise HTTPException(404, "Nenhum resultado encontrado para os arquivos selecionados")

    # Deduplicate on the *final flat filename* (name+suffix), since the ZIP
    # has no folders. Two entries sharing a display name only collide for
    # suffixes that both produce — e.g. both end up wanting "aula.txt".
    used_flat_names: set[str] = set()

    def _unique_name(display: str, suffix: str) -> str:
        candidate = display + suffix
        if candidate not in used_flat_names:
            used_flat_names.add(candidate)
            return candidate
        # Keep the extension intact; insert " (N)" before it
        stem, ext = os.path.splitext(candidate)
        n = 2
        while True:
            cand = f"{stem} ({n}){ext}"
            if cand not in used_flat_names:
                used_flat_names.add(cand)
                return cand
            n += 1

    zip_name = f"transcricoes_selecionadas_{uuid.uuid4().hex[:8]}.zip"
    zip_path = os.path.join(DATA_DIR, zip_name)
    files_written = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for base, d, display in entries:
            for fname in os.listdir(d):
                # Only include files whose suffix (relative to base) matches the
                # user's chosen formats. e.g. base="abc12345_aula",
                # fname="abc12345_aula_timestamps.txt" -> suffix="_timestamps.txt".
                if fname.startswith(base):
                    suffix = fname[len(base):]
                    if suffix not in allowed_suffixes:
                        continue
                    out_name = _unique_name(display, suffix)
                else:
                    # Unexpected file — skip entirely; we can't safely apply a suffix
                    continue
                # Flat layout: no enclosing folder in the ZIP
                zf.write(os.path.join(d, fname), out_name)
                files_written += 1

    if not files_written:
        raise HTTPException(404, "Nenhum arquivo dos formatos escolhidos foi encontrado")
    return FileResponse(zip_path, filename="transcricoes_selecionadas.zip",
                        background=BackgroundTask(_safe_remove, zip_path))

# -- Delete
@app.delete("/api/delete/{filename}")
async def api_delete(filename: str, request: Request, scope: str = "both"):
    """User-initiated delete from the transcriptions screen.

    `scope` controls what actually gets removed:
      - "both" (default, backward-compatible): history entry + transcription
        result files + the original upload + the media.json catalog entry —
        frees everything related to this item.
      - "transcription": only the history entry + result files. The original
        media stays on disk and keeps showing in the Biblioteca de Mídia.
      - "media": only the physical original upload (+ its media.json entry) —
        same as /api/delete-media/{filename}. The transcription/history stays
        intact; the row just starts showing "Original apagado".
    """
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    if scope not in ("both", "transcription", "media"):
        scope = "both"

    # Excluir um item que uma thread ainda está processando não funcionava: a
    # thread seguia até o fim e _save_to_history RECRIAVA a entrada (ela sempre
    # remove e reinsere), junto com a pasta de resultados. Da tela, o item sumia
    # e reaparecia sozinho segundos depois — a exclusão era desfeita em silêncio.
    active = _active_task_for(filename)
    if active:
        raise HTTPException(409, "Este item ainda está sendo processado. "
                                 "Cancele a tarefa antes de excluir.")

    if scope in ("both", "transcription"):
        with _history_lock:
            history = [h for h in _load_history() if h.get("file") != filename]
            _atomic_write_json(HISTORY_FILE, history)
        base = _result_base(filename)
        if not base:
            raise HTTPException(400, "Filename inválido")
        d = os.path.join(RESULTS_DIR, base)
        # Defense-in-depth: ensure final path is inside RESULTS_DIR
        if os.path.commonpath([os.path.realpath(d), os.path.realpath(RESULTS_DIR)]) != os.path.realpath(RESULTS_DIR):
            raise HTTPException(400, "Filename inválido")
        if os.path.isdir(d):
            shutil.rmtree(d)
        # Os vídeos exportados do editor vão junto com a transcrição.
        with _edicao_lock:
            _edicao_export_jobs.pop(filename, None)
            _edicao_jobs.pop(filename, None)
        ed = os.path.join(EDICAO_DIR, base)
        if os.path.isdir(ed) and os.path.commonpath(
                [os.path.realpath(ed), os.path.realpath(EDICAO_DIR)]) == os.path.realpath(EDICAO_DIR):
            shutil.rmtree(ed, ignore_errors=True)

    if scope in ("both", "media"):
        upload_path = os.path.join(UPLOAD_DIR, filename)
        try:   # a prévia do editor é cópia do original: some junto
            os.remove(_edicao_previa_caminho(filename))
        except (OSError, HTTPException):
            pass
        if os.path.commonpath([os.path.realpath(upload_path), os.path.realpath(UPLOAD_DIR)]) == os.path.realpath(UPLOAD_DIR):
            if os.path.exists(upload_path):
                try: os.remove(upload_path)
                except OSError: pass  # best-effort; we still drop the entries below

    if scope in ("both", "media"):
        # "media": remove the catalog entry too (matches /api/delete-media) —
        # nothing left on disk for it to describe. "transcription" leaves
        # media.json untouched on purpose, so the file keeps showing there.
        with _media_lock:
            media = [m for m in _load_media() if m.get("file") != filename]
            _atomic_write_json(MEDIA_FILE, media)

    return {"ok": True, "scope": scope}


@app.get("/api/gaps/{filename}")
async def api_gaps(filename: str, request: Request, min_gap: float = 1.0):
    """Detecta silêncios/respiros entre segmentos de fala e gera texto intercalado."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    base = _result_base(filename)
    json_path = os.path.join(RESULTS_DIR, base, f"{base}.json")
    if not os.path.exists(json_path):
        raise HTTPException(404, "Resultado não encontrado")
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    segments = data.get("segments", [])
    gaps = []
    
    full_text_lines = []
    
    for i, seg in enumerate(segments):
        start_fmt = _fmt_ts(seg["start"])
        end_fmt = _fmt_ts(seg["end"])
        
        # Checa respiro antes de adicionar o segmento atual
        if i > 0:
            prev_end = segments[i-1]["end"]
            curr_start = seg["start"]
            duration = round(curr_start - prev_end, 2)
            if duration >= min_gap:
                gaps.append({
                    "index": i,
                    "start": round(prev_end, 2),
                    "end": round(curr_start, 2),
                    "duration": duration,
                    "start_fmt": _fmt_ts(prev_end),
                    "end_fmt": _fmt_ts(curr_start),
                    "before": segments[i-1]["text"].strip()[-60:],
                    "after": segments[i]["text"].strip()[:60],
                })
                # Insere linha de respiro
                full_text_lines.append(f"{_fmt_ts(prev_end)} → {_fmt_ts(curr_start)}【silêncio {duration}s】")
        
        # Insere linha de fala
        full_text_lines.append(f"{start_fmt} → {end_fmt}\n{seg['text'].strip()}")

    out_text = "\n\n".join(full_text_lines)
    
    return {
        "filename": filename, 
        "total_gaps": len(gaps), 
        "min_gap": min_gap, 
        "gaps": gaps,
        "full_text": out_text
    }

# Shared kickoff so /api/transcribe-url (single) and /api/transcribe-batch (many)
# don't duplicate yt-dlp setup, hook plumbing, and thread spawning.
# ── Google Drive (arquivos públicos) ──────────────────────────
# O yt-dlp é frágil com Drive (arquivos grandes, página de confirmação). Estes
# runners usam gdrive.download, que trata o token de confirmação. São roteados
# a partir dos kickoffs de URL quando o link é do Google Drive, então o usuário
# só cola o link nos mesmos campos de sempre.
def _run_gdrive_download_only(task_id, url, existing_filename=None, visibility=VIS_PRIVATE):
    stem = os.path.splitext(existing_filename)[0] if existing_filename else f"{task_id[:8]}_gdrive"
    state = {"filename": existing_filename or (stem + ".mp4")}  # provisório até saber a extensão real
    # Marca a visibilidade já no nome provisório para que uma eventual entrada de
    # ERRO (falha antes de saber o nome real) herde a visibilidade certa — senão
    # o download que falhou nasceria privado e sumiria para o membro da equipe.
    _mark_pending_visibility(state["filename"], visibility)
    _set_task(task_id, status="processing", progress=0, phase="download", phase_progress=0,
              name="Baixando do Google Drive…", filename=state["filename"])

    def _on_start(dest, title, total):
        fn = os.path.basename(dest)
        state["filename"] = fn
        _mark_pending_visibility(fn, visibility)
        _save_media(fn, f"{title}{os.path.splitext(fn)[1]}", url=url, is_transcribed=False, status="processing")
        _set_task(task_id, filename=fn, name=title or fn)

    def _progress(pct):
        if (_get_task(task_id) or {}).get('cancel_requested'):
            raise gdrive.GDriveCancelled()
        _set_task(task_id, phase="download", phase_progress=pct, progress=pct)

    def _cancel():
        return bool((_get_task(task_id) or {}).get('cancel_requested'))

    try:
        with _download_sem, _block_internal_egress():
            dest, title = gdrive.download(url, UPLOAD_DIR, stem, force_filename=existing_filename,
                                          on_start=_on_start, progress_cb=_progress, cancel_cb=_cancel)
        fn = os.path.basename(dest)
        _save_media(fn, f"{title}{os.path.splitext(fn)[1]}", url=url, is_transcribed=False, status="done")
        _set_task(task_id, status="done", progress=100, phase="done", phase_progress=100,
                  name=title or fn, filename=fn)
    except gdrive.GDriveCancelled:
        _cleanup_task_files(os.path.splitext(state["filename"])[0])
        _save_media(state["filename"], "Download cancelado", url=url, is_transcribed=False, status="cancelled")
        _set_task(task_id, status="cancelled", progress=0, phase="cancelled",
                  name="Download cancelado", filename=state["filename"])
    except Exception as e:
        _cleanup_task_files(os.path.splitext(state["filename"])[0])
        _save_media(state["filename"], "Erro no Download", url=url, is_transcribed=False, status="error")
        _set_task(task_id, status="error", progress=0, phase="error",
                  name="Erro no Download", error=str(e), filename=state["filename"])

def _kickoff_gdrive_transcription(url, model, language, task, filter_fillers, folder,
                                  existing_filename=None, visibility=VIS_PRIVATE, edicao=None):
    task_id = str(uuid.uuid4())
    stem = os.path.splitext(existing_filename)[0] if existing_filename else f"{task_id[:8]}_gdrive"
    state = {"filename": existing_filename or (stem + ".mp4")}
    # Visibilidade no nome provisório (ver comentário em _run_gdrive_download_only).
    _mark_pending_visibility(state["filename"], visibility)
    _set_task(task_id, status="processing", progress=0, phase="download", phase_progress=0,
              name="Baixando do Google Drive…", filename=state["filename"])

    def _on_start(dest, title, total):
        fn = os.path.basename(dest)
        state["filename"] = fn
        _mark_pending_visibility(fn, visibility)
        _save_to_history(fn, {}, model, status="queued", task_id=task_id, original_name=title or fn,
                         folder=folder, source="url", task_type=task, filter_fillers=filter_fillers, edicao=edicao)
        _save_media(fn, f"{title}{os.path.splitext(fn)[1]}", url=url, is_transcribed=True, status="queued", force_name=True)
        _set_task(task_id, filename=fn)

    def _progress(pct):
        if (_get_task(task_id) or {}).get('cancel_requested'):
            raise gdrive.GDriveCancelled()
        _set_task(task_id, phase="download", phase_progress=pct, progress=pct * 0.25)

    def _cancel():
        return bool((_get_task(task_id) or {}).get('cancel_requested'))

    def _run():
        try:
            with _download_sem, _block_internal_egress():
                dest, title = gdrive.download(url, UPLOAD_DIR, stem, force_filename=existing_filename,
                                              on_start=_on_start, progress_cb=_progress, cancel_cb=_cancel)
        except gdrive.GDriveCancelled:
            _cleanup_task_files(os.path.splitext(state["filename"])[0])
            _update_history_status(state["filename"], "cancelled")
            _save_media(state["filename"], "Download cancelado", url=url, is_transcribed=True, status="cancelled")
            _set_task(task_id, status="cancelled", progress=0, phase="cancelled",
                      name="Download cancelado", filename=state["filename"])
            return
        except Exception as e:
            _cleanup_task_files(os.path.splitext(state["filename"])[0])
            _save_to_history(state["filename"], {}, model, status="error",
                             error=f"Erro ao baixar do Google Drive: {e}", task_id=task_id,
                             folder=folder, source="url", task_type=task, filter_fillers=filter_fillers, edicao=edicao)
            _save_media(state["filename"], "Erro no Download", url=url, is_transcribed=True, status="error")
            _set_task(task_id, status="error", progress=0, phase="error",
                      name="Erro no Download", error=str(e), filename=state["filename"])
            return
        if _cancel():
            _set_task(task_id, status="cancelled", progress=0, phase="cancelled")
            _update_history_status(state["filename"], "cancelled")
            return
        _run_transcription(task_id, dest, os.path.basename(dest), model, language, task, filter_fillers)

    threading.Thread(target=_run, daemon=True).start()
    return {"task_id": task_id, "filename": state["filename"]}

# ── Redes sociais por URL (yt-dlp + plano B no navegador logado) ──────
# Instagram, TikTok, Facebook e X são o ponto fraco do yt-dlp puro; o
# medialink cai no navegador logado (intercept.resolve_media) quando o yt-dlp
# falha. YouTube/Vimeo/genérico continuam no fluxo yt-dlp normal (que tem as
# opções de qualidade/legenda do Download Avançado).
_SOCIAL_DL_SUFFIXES = ("instagram.com", "tiktok.com", "facebook.com", "fb.watch",
                       "twitter.com", "x.com", "kwai.com", "kwai-video.com")

def _is_social_dl_url(url: str) -> bool:
    if not SOCIAL_MULTI_OK:
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return any(host == s or host.endswith("." + s) for s in _SOCIAL_DL_SUFFIXES)

# Ruído que o Facebook prega na frente do título: "95K views · 1.6K reactions |".
# Não é o título do post — é o painel de métricas, e ele empurra o texto de
# verdade para fora da coluna na tabela.
_METRICAS_NO_TITULO = re.compile(
    r"^[^|]*?\b(?:views?|reactions?|comments?|likes?|shares?|"
    r"visualiza\w+|rea\w+es|coment\w+|curtidas|compartilha\w+)\b[^|]*\|\s*", re.I)

_TITULO_MAX = 90


def _titulo_de_post(titulo: str) -> str:
    """Título legível a partir do que o extractor devolveu.

    Em post de rede social o "título" costuma ser a legenda inteira — no
    Facebook, precedida do painel de métricas. Sem podar, a Biblioteca fica com
    uma linha de 600 caracteres onde deveria haver um nome.
    """
    t = " ".join((titulo or "").split())          # quebra de linha vira espaço
    t = _METRICAS_NO_TITULO.sub("", t)
    if len(t) > _TITULO_MAX:
        # Corta na última palavra inteira que couber, para não terminar no meio.
        corte = t[:_TITULO_MAX].rsplit(" ", 1)[0] or t[:_TITULO_MAX]
        t = corte.rstrip(" .,;:—-") + "…"
    return t.strip()


def _link_curto(url: str) -> str:
    """O endereço sem o esquema e sem a barra final — cabe no nome e continua
    identificando o post de onde a mídia veio."""
    if not url:
        return ""
    return re.sub(r"^https?://(?:www\.|web\.|m\.)?", "", url.strip()).rstrip("/")


def _nome_com_origem(titulo: str, url: str) -> str:
    """`Título do post — facebook.com/reel/123`.

    Guardar o link junto do nome é o que responde "de onde veio isto?" sem
    abrir o item — a pergunta que se faz olhando uma lista de 40 vídeos.
    """
    t = _titulo_de_post(titulo)
    link = _link_curto(url)
    if t and link:
        return f"{t} — {link}"
    return t or link or "mídia"


def _run_social_download_only(task_id, url, media_type, existing_filename=None,
                              visibility=VIS_PRIVATE, subtitles=False,
                              sub_langs="pt,en", auto_subs=False, thumbnail=False,
                              metadata=False, folder="", group=None,
                              group_name=None, group_index=None,
                              quality="best", container="auto",
                              audio_format="mp3", audio_lang=None):
    # "auto" num link de rede social significa vídeo: é o que essas páginas
    # entregam. Deixar o valor cru aqui daria o mesmo resultado por acaso —
    # explícito é melhor que depender de uma comparação que falha em silêncio.
    audio_only = (media_type == "audio")
    # Qualidade e formato de saída antes não chegavam até aqui: o kickoff
    # descartava os três, e todo link de Instagram/TikTok/Facebook/X baixava
    # sempre na máxima, em mp4. Os selects existiam na tela sem fazer nada.
    sem_remux = (audio_format if audio_only else container) == "original"
    fmt = _seletor_de_formato(not audio_only, quality, audio_lang,
                              arquivo_unico=(not audio_only and sem_remux))
    codec_audio = "mp3" if audio_format in ("auto", "original") else audio_format
    ext_prov = codec_audio if audio_only else \
               ("mp4" if container in ("auto", "original") else container)
    prov = existing_filename or f"{task_id[:8]}_social.{ext_prov}"
    state = {"filename": prov}
    _mark_pending_visibility(prov, visibility)
    _save_media(prov, "Obtendo mídia…", url=url, is_transcribed=False, status="processing")
    _set_task(task_id, status="processing", progress=0, phase="download", phase_progress=0,
              name="Baixando da rede social…", filename=prov)

    def _prog(done, total, name):
        pct = (done / total * 100) if total else 0
        _set_task(task_id, phase="download", phase_progress=pct, progress=pct)

    tmpdir = tempfile.mkdtemp(dir=UPLOAD_DIR)
    try:
        with _download_sem, _block_internal_egress():
            # download_all, não download: um post pode ser um carrossel com
            # várias fotos/vídeos, e antes só o primeiro item vinha.
            res = social_medialink.download_all(
                url, dest=tmpdir, audio_only=audio_only, on_progress=_prog,
                fmt=fmt,
                merge_to=(None if (not audio_only and sem_remux)
                          else ("mp4" if container in ("auto", "original") else container)),
                audio_codec=codec_audio,
                audio_quality=(None if sem_remux else
                               ("0" if quality != "worst" else "5")),
                extras={"thumbnail": thumbnail, "metadata": metadata,
                        "subtitles": subtitles, "sub_langs": sub_langs,
                        "auto_subs": auto_subs}
                       if (thumbnail or metadata or subtitles) else None)
        origens = [f for f in (res.get("files") or [res.get("file")]) if f and os.path.isfile(f)]
        if not origens:
            raise RuntimeError("o link não devolveu nenhuma mídia")

        # Um item continua com o nome de sempre; um carrossel ganha o sufixo
        # _1.._N, o mesmo padrão que a aba de Redes Sociais já usa (e que a
        # limpeza de sidecars em _cleanup_social_sidecars sabe desmontar).
        base = re.sub(r"_\d+$", "", os.path.splitext(existing_filename)[0]) if existing_filename \
               else f"{task_id[:8]}_social"
        titulo_post = _nome_com_origem(res.get("title") or "", url) or base
        # Capa/legendas/metadados são do POST, então ficam sob a base — num
        # carrossel os 8 arquivos compartilham os mesmos extras.
        _guardar_extras(base, res.get("extras"))
        finais = []
        for i, src in enumerate(origens, 1):
            ext = os.path.splitext(src)[1].lower() or (".mp3" if audio_only else ".mp4")
            fn = f"{base}{ext}" if len(origens) == 1 else f"{base}_{i}{ext}"
            os.replace(src, os.path.join(UPLOAD_DIR, fn))
            rotulo = titulo_post if len(origens) == 1 else f"{titulo_post} ({i}/{len(origens)})"
            _mark_pending_visibility(fn, visibility)
            # Vários arquivos do mesmo post andam juntos na Biblioteca: o grupo
            # é o que faz as 8 fotos de um carrossel aparecerem como um item só.
            _save_media(fn, f"{rotulo}{ext}", url=url, is_transcribed=False,
                        status="done", force_name=True,
                        group=(base if len(origens) > 1 else group),
                        group_name=(titulo_post if len(origens) > 1 else group_name),
                        group_index=(i if len(origens) > 1 else group_index))
            finais.append(fn)

        # A entrada provisória só sai depois de os arquivos reais estarem no
        # catálogo — se sair antes e algo falhar no meio, o item some da tela
        # sem deixar rastro do erro.
        if prov not in finais:
            _remove_media_entry(prov)
        if folder:
            with _media_lock:
                media = _load_media()
                for m in media:
                    if m.get("file") in finais:
                        m["folder"] = folder
                _atomic_write_json(MEDIA_FILE, media)
        state["filename"] = finais[0]
        nome_tarefa = titulo_post if len(finais) == 1 else f"{titulo_post} — {len(finais)} itens"
        _set_task(task_id, status="done", progress=100, phase="done", phase_progress=100,
                  name=nome_tarefa, filename=finais[0], files=finais)
    except Exception as e:
        _cleanup_task_files(os.path.splitext(state["filename"])[0])
        _save_media(state["filename"], "Erro no Download", url=url, is_transcribed=False, status="error")
        _set_task(task_id, status="error", progress=0, phase="error",
                  name="Erro no Download", error=str(e), filename=state["filename"])
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

def _kickoff_social_transcription(url, model, language, task, filter_fillers, folder,
                                  existing_filename=None, visibility=VIS_PRIVATE, edicao=None):
    task_id = str(uuid.uuid4())
    fn = existing_filename or f"{task_id[:8]}_social.mp4"   # vídeo é sempre mesclado p/ mp4
    _mark_pending_visibility(fn, visibility)
    _save_to_history(fn, {}, model, status="queued", task_id=task_id, original_name=_result_base(fn),
                     folder=folder, source="url", task_type=task, filter_fillers=filter_fillers, edicao=edicao)
    _save_media(fn, "Obtendo mídia…", url=url, is_transcribed=True, status="queued")
    _set_task(task_id, status="processing", progress=0, phase="download", phase_progress=0,
              name="Baixando da rede social…", filename=fn)

    def _prog(done, total, name):
        pct = (done / total * 100) if total else 0
        _set_task(task_id, phase="download", phase_progress=pct, progress=pct * 0.25)

    def _run():
        tmpdir = tempfile.mkdtemp(dir=UPLOAD_DIR)
        try:
            with _download_sem:
                with _block_internal_egress():
                    res = social_medialink.download(url, dest=tmpdir, audio_only=False, on_progress=_prog)
            src = res["file"]
            final = os.path.join(UPLOAD_DIR, fn)
            os.replace(src, final)   # força o nome .mp4 esperado pela entrada
            title = res.get("title") or os.path.splitext(fn)[0]
            _save_to_history(fn, {}, model, status="queued", task_id=task_id, original_name=title,
                             folder=folder, source="url", task_type=task, filter_fillers=filter_fillers, edicao=edicao)
            _save_media(fn, f"{title}.mp4", url=url, is_transcribed=True, status="queued", force_name=True)
        except Exception as e:
            _cleanup_task_files(os.path.splitext(fn)[0])
            _save_to_history(fn, {}, model, status="error",
                             error=f"Erro ao baixar da rede social: {e}", task_id=task_id,
                             folder=folder, source="url", task_type=task, filter_fillers=filter_fillers, edicao=edicao)
            _save_media(fn, "Erro no Download", url=url, is_transcribed=True, status="error")
            _set_task(task_id, status="error", progress=0, phase="error",
                      name="Erro no Download", error=str(e), filename=fn)
            shutil.rmtree(tmpdir, ignore_errors=True)
            return
        shutil.rmtree(tmpdir, ignore_errors=True)
        _run_transcription(task_id, os.path.join(UPLOAD_DIR, fn), fn, model, language, task, filter_fillers)

    threading.Thread(target=_run, daemon=True).start()
    return {"task_id": task_id, "filename": fn}

def _kickoff_url_transcription(url: str, model: str, language: str, task: str,
                                filter_fillers: bool, folder: str,
                                existing_filename: str | None = None,
                                visibility: str = VIS_PRIVATE,
                                edicao: dict | None = None) -> dict:
    # Google Drive: caminho dedicado (o yt-dlp não é confiável aqui).
    if gdrive.is_gdrive_url(url):
        return _kickoff_gdrive_transcription(url, model, language, task, filter_fillers, folder,
                                             existing_filename=existing_filename, visibility=visibility,
                                             edicao=edicao)
    # Redes sociais (IG/TikTok/FB/X): yt-dlp com plano B no navegador logado.
    if _is_social_dl_url(url):
        return _kickoff_social_transcription(url, model, language, task, filter_fillers, folder,
                                             existing_filename=existing_filename, visibility=visibility,
                                             edicao=edicao)
    task_id = str(uuid.uuid4())
    safe_name = re.sub(r'[^\w.-]', '_', url.split('/')[-1] or 'video')[:50] or 'video'
    # Para editar o vídeo é preciso o VÍDEO: o fluxo normal baixa só o áudio.
    # Num retry (existing_filename) o tipo fica o do nome já registrado: um item
    # que nasceu .mp3 continua áudio (editar o áudio também funciona), senão o
    # vídeo chegaria com um nome que não é o rastreado.
    if existing_filename:
        ext_saida = ".mp4" if existing_filename.lower().endswith(".mp4") else ".mp3"
    else:
        ext_saida = ".mp4" if edicao else ".mp3"
    original_name = f"{safe_name}{ext_saida}"
    # Retry: reaproveita o MESMO filename — atualiza o item já existente em
    # history.json/media.json em vez de criar um novo (só um envio novo gera
    # um filename fresco a partir do task_id).
    filename = existing_filename or f"{task_id[:8]}_{original_name}"
    # Num retry (existing_filename) a entrada já existe e a visibilidade gravada
    # nela vence — este marcador só decide o caso de um item novo.
    _mark_pending_visibility(filename, visibility)
    upload_path = os.path.join(UPLOAD_DIR, filename)

    _set_task(task_id, status="processing", progress=0, phase="download", phase_progress=0,
              name="Download (Extraindo áudio...)", filename=filename)

    def _hook_main(d):
        # Honour cancel requests: raising aborts yt-dlp; we re-mark the task
        # as 'cancelled' in the runner's exception handler.
        if (_get_task(task_id) or {}).get('cancel_requested'):
            raise _UserCancelled('cancel requested during download')
        if d['status'] == 'downloading':
            pct_str = d.get('_percent_str', '')
            try:
                clean_str = re.sub(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])', '', pct_str)
                dl_pct = float(clean_str.replace('%', '').strip())  # 0–100 of download
                _set_task(task_id, phase="download", phase_progress=dl_pct,
                          progress=dl_pct * 0.25)  # overall: download owns 0–25%
            except (ValueError, TypeError):
                pass  # malformed progress string — skip this update

    if ext_saida == ".mp4":
        ydl_base = {
            'format': 'bv*[height<=2160]+ba/b',
            'merge_output_format': 'mp4',
            'outtmpl': upload_path[:-len(ext_saida)] + '.%(ext)s',
            # Quando o site entrega um arquivo único (webm/mkv), não há mescla e o
            # merge_output_format não vale: o remux garante o .mp4 rastreado.
            'postprocessors': [{'key': 'FFmpegVideoRemuxer', 'preferedformat': 'mp4'}],
        }
    else:
        ydl_base = {
            'format': 'bestaudio/best',
            'outtmpl': upload_path.replace('.mp3', '.%(ext)s'),
            'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3'}],
        }
    ydl_opts = _build_ydl_opts(url, _hook_main, base=ydl_base)
    _save_to_history(filename, {}, model, status="queued", task_id=task_id, original_name=_result_base(original_name),
                     folder=folder, source="url", task_type=task, filter_fillers=filter_fillers, edicao=edicao)
    _save_media(filename, original_name, url=url, is_transcribed=True, status="queued")

    def _run_download_and_transcribe():
        try:
            with _download_sem:
                info = _ydl_download_with_fallback(url, ydl_opts, task_id, filename)
            # Swap the URL-slug placeholder for the real media title so the UI
            # shows "Minha Aula" instead of "watch?v=abc123". The original link
            # stays saved in media.json (the `url` field) for re-use.
            title = (info or {}).get('title')
            if title:
                _save_to_history(filename, {}, model, status="queued",
                                 task_id=task_id, original_name=title,
                                 folder=folder, source="url", task_type=task, filter_fillers=filter_fillers, edicao=edicao)
                _save_media(filename, f"{title}{ext_saida}", url=url,
                            is_transcribed=True, status="queued", force_name=True)
        except _UserCancelled:
            _cleanup_task_files(os.path.splitext(filename)[0])   # drop partial/.part downloads (finding #5)
            _update_history_status(filename, "cancelled")
            _save_media(filename, original_name, url=url, is_transcribed=True, status="cancelled")
            _set_task(task_id, status="cancelled", progress=0, phase="cancelled",
                      name="Download cancelado", filename=filename)
            return
        except Exception as e:
            _cleanup_task_files(os.path.splitext(filename)[0])   # drop partial/.part downloads (finding #5)
            _update_history_status(filename, "error", error=f"Erro ao baixar URL: {e}")
            _save_media(filename, original_name, url=url, is_transcribed=True, status="error")
            _set_task(task_id, status="error", progress=0, phase="error",
                      name="Erro no Download", error=str(e), filename=filename)
            return

        # Bridge to transcribe phase — if user cancelled between download end and
        # acquiring the sem, _run_transcription will catch it at the top.
        if (_get_task(task_id) or {}).get('cancel_requested'):
            _set_task(task_id, status="cancelled", progress=0, phase="cancelled")
            _update_history_status(filename, "cancelled")
            return

        final_path = upload_path if os.path.exists(upload_path) else upload_path.replace('.mp3', '') + '.mp3'
        if not os.path.exists(final_path):
            # Busca pelo stem do FILENAME (não do task_id) — outtmpl foi construído
            # a partir do filename, que num retry é reaproveitado sob um task_id novo.
            search_prefix = os.path.splitext(filename)[0]
            for f in os.listdir(UPLOAD_DIR):
                if search_prefix in f:
                    final_path = os.path.join(UPLOAD_DIR, f)
                    break

        _run_transcription(task_id, final_path, filename, model, language, task, filter_fillers)

    t = threading.Thread(target=_run_download_and_transcribe, daemon=True)
    t.start()
    return {"task_id": task_id, "filename": filename}

@app.post("/api/transcribe-url")
async def api_transcribe_url(
    request: Request,
    background_tasks: BackgroundTasks,
    url: str = Form(...),
    model: str = Form("turbo"),
    language: str = Form("pt"),
    task: str = Form("transcribe"),
    filter_fillers: str = Form("false"),
    folder: str = Form(""),
    objetivo: str = Form("transcrever"),
    perfil_edicao: str = Form("adin"),
    pausas_ia: str = Form("true"),
):
    if not YT_DLP_OK:
        raise HTTPException(400, "yt-dlp não instalado. Execute: pip install yt-dlp")

    url = _validate_media_url(url)   # SSRF + scheme guard (finding #10)
    edicao = _edicao_do_form(objetivo, perfil_edicao, pausas_ia, task)
    _assert_task_capacity(1)
    folder = _validate_folder_name(folder) if folder else ""
    _ensure_folder_tree(folder)

    return _kickoff_url_transcription(url, model, language, task,
                                       filter_fillers == "true", folder,
                                       visibility=_visibility_for_new(request),
                                       edicao=edicao)


# Batch dispatch — accepts a newline / comma separated list of URLs and fires
# each one. Two modes:
#   transcribe="true"  (default) → download + transcribe (full pipeline)
#   transcribe="false"           → download only (media_type + quality apply)
# Returns counts + the first few task_ids so the UI can hook polling.
@app.post("/api/transcribe-batch")
async def api_transcribe_batch(
    request:        Request,
    urls:           str  = Form(...),
    model:          str  = Form("turbo"),
    language:       str  = Form("pt"),
    task:           str  = Form("transcribe"),
    filter_fillers: str  = Form("false"),
    folder:         str  = Form(""),
    transcribe:     str  = Form("true"),   # NEW: "false" = download-only
    media_type:     str  = Form("auto"),  # NEW: used when transcribe=false
    quality:        str  = Form("best"),   # NEW: used when transcribe=false
    objetivo:       str  = Form("transcrever"),
    perfil_edicao:  str  = Form("adin"),
    pausas_ia:      str  = Form("true"),
):
    media_type = _validate_media_type(media_type)
    edicao = _edicao_do_form(objetivo, perfil_edicao, pausas_ia, task) if transcribe == "true" else None
    quality = _validate_quality(quality)
    if not YT_DLP_OK:
        raise HTTPException(400, "yt-dlp não instalado. Execute: pip install yt-dlp")

    # Split on newline or comma; trim; drop blanks and non-http entries
    raw = re.split(r'[\n,;]+', urls or "")
    clean: list[str] = []
    seen: set = set()
    for line in raw:
        u = line.strip()
        if not u or not u.startswith(("http://", "https://")):
            continue
        if u in seen:  # dedup so accidentally-pasted duplicates don't double-fire
            continue
        seen.add(u)
        clean.append(u)
    if not clean:
        raise HTTPException(400, "Nenhuma URL válida (deve começar com http:// ou https://)")

    # Teto de itens, como o Download Avançado já fazia (_ADVANCED_MAX_TOTAL_ITEMS).
    # Sem ele, colar 2 mil linhas criava 2 mil threads paradas no semáforo, 2 mil
    # entradas em memória e um history.json reescrito 2 mil vezes — além de 2 mil
    # polls de 800ms no navegador, um auto-DoS.
    batch_truncated = len(clean) > _BATCH_MAX_ITEMS
    clean = clean[:_BATCH_MAX_ITEMS]
    _assert_task_capacity(len(clean))

    # Folder validation only applies to transcribe mode (download-only items
    # live in media.json and don't have a folder concept the user picks here).
    do_transcribe = transcribe == "true"
    if do_transcribe:
        folder = _validate_folder_name(folder) if folder else ""
        _ensure_folder_tree(folder)

    do_filter = filter_fillers == "true"
    new_vis = _visibility_for_new(request)
    task_ids: list[str] = []

    def _validar(u):
        try:
            return _validate_media_url(u)   # SSRF + scheme guard per URL (finding #10)
        except HTTPException:
            return None

    # A validação resolve DNS de até 150 hosts: numa thread, para não travar o
    # servidor inteiro enquanto isso.
    validadas = await run_in_threadpool(lambda: [_validar(u) for u in clean])
    for u in validadas:
        try:
            if u is None:
                raise ValueError("URL recusada")
            if do_transcribe:
                res = _kickoff_url_transcription(u, model, language, task, do_filter, folder,
                                                 visibility=new_vis, edicao=edicao)
            else:
                res = _kickoff_download_only(u, media_type, quality, visibility=new_vis)
            task_ids.append(res["task_id"])
        except Exception:
            # Don't fail the whole batch if one URL trips validation/kickoff; skip it.
            task_ids.append(None)
    return {
        "submitted":  sum(1 for t in task_ids if t),
        "skipped":    sum(1 for t in task_ids if not t),
        "total":      len(clean),
        "transcribe": do_transcribe,
        "truncated":  batch_truncated,
        "task_ids":   [t for t in task_ids if t][:50],  # cap response size
    }

# ── Retry — refazer manualmente um item com erro/cancelado ──────
# O usuário seleciona itens (na tela de Transcrições OU na Biblioteca de
# Mídia) e pede pra tentar de novo. O que é refeito depende do que foi
# pedido originalmente:
#   - havia uma entrada em history.json → era uma transcrição (upload ou URL);
#     refaz com o MESMO modelo/idioma/modo/filtro salvos no momento do pedido.
#     Se a fonte era uma URL, isso também baixa de novo (cobre o caso de o
#     download ter sido o que falhou — "os dois" ficam cobertos pelo mesmo retry).
#   - só havia entrada em media.json (sem history) → era um download avulso;
#     refaz o download com a mesma URL (média/qualidade não são guardadas,
#     então infere o tipo pela extensão do nome salvo e usa qualidade "best").
_AUDIO_EXT_SET = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".wma", ".flac"}

def _retry_item(filename: str) -> dict:
    """Re-enfileira e mantém o job da API (se houver) apontando para a task nova,
    para o webhook continuar valendo depois do retry."""
    res = _retry_item_core(filename)
    try:
        if res.get("kind") == "transcribe" and res.get("task_id"):
            _api_jobs_retask(_safe_filename(filename), res["task_id"])
    except Exception as exc:   # noqa: BLE001
        print(f"[api] retask do job falhou: {exc}")
    return res

def _retry_item_core(filename: str) -> dict:
    filename = _safe_filename(filename)
    # Dois retries no mesmo arquivo lançavam DUAS threads gravando no mesmo
    # destino: _save_result_files usa open(...,"w") sem lock, então o resultado
    # saía misturado (o .txt de uma execução com o .json de outra) e a última a
    # terminar sobrescrevia o status da outra.
    if _active_task_for(filename):
        raise HTTPException(409, "Este item já está sendo processado.")
    hist_entry  = next((h for h in _load_history() if h.get("file") == filename), None)
    media_entry = next((m for m in _load_media()   if m.get("file") == filename), None)

    if hist_entry:
        source = hist_entry.get("source") or ("url" if (media_entry and media_entry.get("url")) else "upload")
        model  = hist_entry.get("mode") or "turbo"
        lang   = hist_entry.get("lang") if hist_entry.get("lang") not in (None, "?") else "pt"
        task_type = hist_entry.get("task_type") or "transcribe"
        filter_fillers = bool(hist_entry.get("filter_fillers"))
        folder = hist_entry.get("folder") or ""
        upload_path = os.path.join(UPLOAD_DIR, filename)

        # O arquivo original (upload OU já baixado de uma URL antes) ainda
        # está no disco — não baixa de novo, só transcreve direto. Cobre o
        # caso comum de o download ter dado certo e só a transcrição ter
        # falhado depois (ex.: erro do Whisper) — refazer o download seria
        # desnecessário e mais lento.
        if os.path.exists(upload_path):
            task_id = str(uuid.uuid4())
            _set_task(task_id, status="queued", progress=0, name=hist_entry.get("name") or filename, filename=filename)
            _save_to_history(filename, {}, model, status="queued", task_id=task_id,
                             folder=folder, task_type=task_type, filter_fillers=filter_fillers)
            t = threading.Thread(target=_run_transcription,
                                 args=(task_id, upload_path, filename, model, lang, task_type, filter_fillers),
                                 daemon=True)
            t.start()
            return {"kind": "transcribe", "task_id": task_id}

        if source == "url":
            url = (media_entry or {}).get("url")
            if not url:
                raise HTTPException(400, "Não foi possível encontrar a URL original deste item.")
            url = _validate_media_url(url)
            res = _kickoff_url_transcription(url, model, lang, task_type, filter_fillers, folder,
                                             existing_filename=filename,
                                             edicao=hist_entry.get("edicao"))
            return {"kind": "transcribe", "task_id": res["task_id"]}

        # source == "upload" e o arquivo já não existe mais — não tem como
        # recuperar os bytes perdidos, só reenviando manualmente.
        raise HTTPException(400, "O arquivo original não está mais disponível — envie de novo para tentar.")

    if media_entry:
        url = media_entry.get("url")
        if not url:
            raise HTTPException(400, "Não há URL associada a este item — não é possível tentar de novo.")
        url = _validate_media_url(url)
        ext = os.path.splitext(media_entry.get("name") or filename)[1].lower()
        # Imagem cai aqui também (o item vive em media.json como os outros), e
        # sem este ramo ela seria tratada como vídeo: o yt-dlp receberia a URL
        # de um .jpg e falharia com erro incompreensível.
        if ext in _IMAGE_EXTS:
            media_type = "image"
        else:
            media_type = "audio" if ext in _AUDIO_EXT_SET else "video"
        # Reaproveita a extensão REAL do arquivo como container/formato. Sem
        # isto o retry voltava ao padrão (mp4/mp3): o outtmpl não casava mais
        # com o nome existente e o yt-dlp gravava conteúdo de um formato dentro
        # de um arquivo com a extensão de outro.
        real = ext.lstrip(".").lower()
        if media_type == "video":
            fmt_kwargs = {"container": real if real in _VALID_CONTAINERS else "auto"}
        else:
            fmt_kwargs = {"audio_format": real if real in _VALID_AUDIO_FORMATS else "auto"}
        res = _kickoff_download_only(url, media_type, "best",
                                     existing_filename=filename, **fmt_kwargs)
        return {"kind": "download", "task_id": res["task_id"]}

    raise HTTPException(404, "Item não encontrado em histórico nem em mídia.")

@app.post("/api/retry/{filename}")
async def api_retry(filename: str, request: Request):
    if not YT_DLP_OK:
        raise HTTPException(400, "yt-dlp não instalado.")
    _require_file_access(filename, request)
    return _retry_item(filename)

@app.post("/api/retry-batch")
async def api_retry_batch(request: Request, files: str = Form(...)):
    """`files` é um array JSON de filenames (mesmo id usado nas tabelas)."""
    if not YT_DLP_OK:
        raise HTTPException(400, "yt-dlp não instalado.")
    try:
        filenames = json.loads(files)
        if not isinstance(filenames, list):
            raise ValueError("files deve ser uma lista")
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(400, f"Parâmetro 'files' inválido: {e}")
    if not filenames:
        raise HTTPException(400, "Nenhum item selecionado")
    if len(filenames) > _BATCH_MAX_ITEMS:
        raise HTTPException(400, f"No máximo {_BATCH_MAX_ITEMS} itens por vez.")
    _assert_task_capacity(len(filenames))

    results = []
    for fn in filenames:
        if not isinstance(fn, str):
            continue
        try:
            _require_file_access(fn, request)
            r = _retry_item(fn)
            results.append({"file": fn, "ok": True, **r})
        except HTTPException as e:
            results.append({"file": fn, "ok": False, "error": e.detail})
        except Exception as e:
            results.append({"file": fn, "ok": False, "error": str(e)})
    return {
        "submitted": sum(1 for r in results if r["ok"]),
        "failed":    sum(1 for r in results if not r["ok"]),
        "total":     len(results),
        "results":   results[:100],
    }

# ── Download de imagem ─────────────────────────────────────────
# O yt-dlp é feito para streams de áudio/vídeo e não serve para uma imagem
# solta (JPG, PNG, WebP). Aqui o download é direto, mas com as mesmas defesas
# do resto do app: URL validada contra SSRF, teto de tamanho, e conferência da
# assinatura do arquivo — sem isso, uma página de erro HTML seria salva como
# .jpg e a Biblioteca mostraria um item quebrado.

# ── Download de imagem ─────────────────────────────────────────
# O yt-dlp é feito para streams de áudio/vídeo e não serve para uma imagem
# solta (JPG, PNG, WebP). Aqui o download é direto, mas com as mesmas defesas
# do resto do app: URL validada contra SSRF, teto de tamanho, e conferência da
# assinatura do arquivo — sem isso, uma página de erro HTML seria salva como
# .jpg e a Biblioteca mostraria um item quebrado.

# assinatura (magic bytes) -> extensão canônica
_IMAGE_MAGIC = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
    (b"II*\x00", ".tiff"),
    (b"MM\x00*", ".tiff"),
)
_IMAGE_MAX_BYTES = 80 * 1024 * 1024      # 80 MB: nenhuma imagem legítima passa disso


def _extensao_de_imagem(head: bytes, content_type: str, url: str) -> str | None:
    """Extensão a partir do CONTEÚDO, não do que o servidor promete.

    Ordem de confiança: magic bytes > Content-Type > extensão na URL. Um
    servidor pode mentir no cabeçalho; os primeiros bytes do arquivo, não.
    """
    for assinatura, ext in _IMAGE_MAGIC:
        if head.startswith(assinatura):
            return ext
    # WebP e AVIF/HEIC têm container com o marcador depois do tamanho
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head[4:8] == b"ftyp":
        marca = head[8:12]
        if marca in (b"avif", b"avis"):
            return ".avif"
        if marca in (b"heic", b"heix", b"hevc", b"mif1"):
            return ".heic"
    tipo = (content_type or "").split(";")[0].strip().lower()
    por_mime = {
        "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
        "image/gif": ".gif", "image/bmp": ".bmp", "image/avif": ".avif",
        "image/heic": ".heic", "image/tiff": ".tiff",
    }
    if tipo in por_mime:
        return por_mime[tipo]
    ext_url = os.path.splitext(urlparse(url).path)[1].lower()
    return ext_url if ext_url in _IMAGE_EXTS else None


def _baixar_imagem(url: str, destino_sem_ext: str, on_progress=None) -> tuple[str, int]:
    """Baixa uma imagem. Devolve (caminho_final, bytes).

    Levanta RuntimeError com motivo legível — a mensagem vai direto para a
    tela, então precisa dizer o que fazer, não só que falhou.
    """
    url = _validate_media_url(url)
    try:
        # allow_redirects=True é aceitável aqui porque revalidamos o destino
        # final: sem isso, um encurtador de link legítimo não funcionaria.
        with _block_internal_egress(), requests.get(url, stream=True, timeout=30, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "Accept": "image/*,*/*;q=0.8",
        }) as r:
            _validate_media_url(r.url)      # o destino após redirect também precisa passar
            r.raise_for_status()

            declarado = int(r.headers.get("Content-Length") or 0)
            if declarado > _IMAGE_MAX_BYTES:
                raise RuntimeError(
                    f"A imagem tem {declarado // (1024*1024)} MB, acima do limite de "
                    f"{_IMAGE_MAX_BYTES // (1024*1024)} MB.")

            head = b""
            tamanho = 0
            tmp = destino_sem_ext + ".part"
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if not chunk:
                        continue
                    if len(head) < 32:
                        head += chunk[:32 - len(head)]
                    tamanho += len(chunk)
                    # O teto é conferido durante o streaming: Content-Length é
                    # opcional e falsificável.
                    if tamanho > _IMAGE_MAX_BYTES:
                        f.close()
                        _safe_remove(tmp)
                        raise RuntimeError(
                            f"A imagem passou de {_IMAGE_MAX_BYTES // (1024*1024)} MB "
                            "durante o download.")
                    f.write(chunk)
                    if on_progress and declarado:
                        on_progress(min(99.0, tamanho / declarado * 100))

            ext = _extensao_de_imagem(head, r.headers.get("Content-Type", ""), r.url)
            if not ext:
                _safe_remove(tmp)
                raise RuntimeError(
                    "O endereço não devolveu uma imagem. Verifique se o link aponta "
                    "para o arquivo (terminado em .jpg, .png, .webp…) e não para a "
                    "página que a exibe.")
            final = destino_sem_ext + ext
            os.replace(tmp, final)
            return final, tamanho
    except requests.RequestException as e:
        raise RuntimeError(f"Não foi possível baixar: {e}")


# Quantas imagens no máximo trazer de uma página. Um post de carrossel tem no
# máximo 20 no Instagram; o teto existe para o caso de a URL ser uma galeria
# gigante (ou uma home cheia de <img>), não para limitar carrossel.
_GALERIA_MAX_ITENS = 40


class _ColetorDeImagens(HTMLParser):
    """Acha as imagens de uma página sem depender de biblioteca externa.

    Duas listas separadas de propósito: `curadas` vem das metatags que o
    próprio publicador declarou (og:image e irmãs), e é o que um post de
    carrossel expõe. `soltas` são os <img> do corpo — cheio de logo, avatar e
    ícone, então só entram em cena se não houver nenhuma metatag.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.curadas: list[str] = []
        self.soltas: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            chave = (a.get("property") or a.get("name") or "").lower()
            if chave in ("og:image", "og:image:url", "og:image:secure_url",
                         "twitter:image", "twitter:image:src"):
                self._add(self.curadas, a.get("content"))
        elif tag == "link" and "image_src" in (a.get("rel") or "").lower():
            self._add(self.curadas, a.get("href"))
        elif tag == "img":
            # srcset traz a maior variante; o último item costuma ser o maior,
            # mas a ordem não é garantida — pega o de maior descritor.
            melhor = a.get("src")
            if a.get("srcset"):
                candidatos = []
                for parte in a["srcset"].split(","):
                    campos = parte.strip().split()
                    if campos:
                        peso = 0
                        if len(campos) > 1:
                            try:
                                peso = float(re.sub(r"[wx]$", "", campos[1]))
                            except ValueError:
                                peso = 0
                        candidatos.append((peso, campos[0]))
                if candidatos:
                    melhor = max(candidatos)[1]
            self._add(self.soltas, melhor)

    @staticmethod
    def _add(destino, valor):
        valor = (valor or "").strip()
        if valor and not valor.startswith("data:") and valor not in destino:
            destino.append(valor)


# Nomes que quase sempre são enfeite da página, não o conteúdo pedido.
_IMG_DECORATIVA = re.compile(
    r"(sprite|logo|icon|favicon|avatar|placeholder|pixel|spacer|badge|emoji)", re.I)


def _urls_de_imagem_da_pagina(url: str, timeout: int = 20) -> list[str]:
    """Lista as imagens de uma PÁGINA (carrossel, galeria, post).

    Devolve [] quando não encontra nada — quem chama decide o que dizer ao
    usuário. Nunca levanta por causa da página em si.
    """
    cabecalhos = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    }
    try:
        with _block_internal_egress(), requests.get(url, timeout=timeout, headers=cabecalhos, stream=True) as r:
            _validate_media_url(r.url)
            r.raise_for_status()
            # 5 MB de HTML é muito mais do que qualquer página real precisa; o
            # teto evita puxar um arquivo enorme servido como text/html.
            base = r.url
            html = r.raw.read(5 * 1024 * 1024, decode_content=True).decode(
                r.encoding or "utf-8", errors="replace")
    except (requests.RequestException, ValueError):
        return []

    coletor = _ColetorDeImagens()
    try:
        coletor.feed(html)
    except Exception:      # noqa: BLE001 — HTML quebrado não pode derrubar o download
        pass

    achadas = coletor.curadas or [u for u in coletor.soltas if not _IMG_DECORATIVA.search(u)]

    # JSON-LD costuma listar o carrossel inteiro quando as metatags só trazem a capa.
    for bloco in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', html,
                            re.S | re.I)[:5]:
        for candidata in re.findall(r'"(?:contentUrl|image)"\s*:\s*"([^"]+)"', bloco):
            if candidata not in achadas:
                achadas.append(candidata)

    resolvidas = []
    for u in achadas:
        absoluta = urljoin(base, html_unescape(u))
        try:
            _validate_media_url(absoluta)
        except Exception:   # noqa: BLE001 — endereço interno/inválido é descartado
            continue
        if absoluta not in resolvidas:
            resolvidas.append(absoluta)
    return resolvidas[:_GALERIA_MAX_ITENS]


def _baixar_imagens(url: str, destino_sem_ext: str, on_progress=None) -> list[tuple[str, int]]:
    """Baixa tudo que o link tem de imagem: um arquivo só ou um carrossel.

    Link direto para o arquivo → uma imagem, com o nome pedido.
    Link de página → todas as imagens que a página declara, numeradas _1.._N.
    """
    try:
        return [_baixar_imagem(url, destino_sem_ext, on_progress=on_progress)]
    except RuntimeError as erro_direto:
        # A única falha que vale reinterpretar é "isso não era um arquivo de
        # imagem" — nesse caso o link provavelmente é a página que as exibe.
        if "não devolveu uma imagem" not in str(erro_direto):
            raise
        paginas = _urls_de_imagem_da_pagina(url)
        if not paginas:
            raise

    resultados = []
    total = len(paginas)
    for i, img in enumerate(paginas, 1):
        alvo = destino_sem_ext if total == 1 else f"{destino_sem_ext}_{i}"
        try:
            caminho, tamanho = _baixar_imagem(
                img, alvo,
                on_progress=lambda pct, _i=i: on_progress(
                    ((_i - 1) + pct / 100) / total * 100) if on_progress else None)
        except RuntimeError:
            continue      # uma imagem ilegível não derruba o resto do carrossel
        resultados.append((caminho, tamanho))

    if not resultados:
        raise RuntimeError(
            "A página foi lida, mas nenhuma das imagens dela pôde ser baixada. "
            "Ela pode exigir login ou carregar as fotos só depois de abrir.")
    return resultados


# Tipos aceitos no download. "auto" descobre pela URL/servidor — é o padrão,
# porque quem cola uma lista de links mista não deveria ter que separar antes
# o que é vídeo, o que é áudio e o que é imagem.
_VALID_MEDIA_TYPES = {"auto", "video", "audio", "image"}


def _validate_media_type(media_type: str) -> str:
    if media_type not in _VALID_MEDIA_TYPES:
        raise HTTPException(400, f"Tipo inválido: {media_type!r}")
    return media_type


# Sites cujo conteúdo é sempre uma PÁGINA que embute mídia: aqui o yt-dlp é
# quem sabe extrair, então nem vale consultar Content-Type (a resposta seria
# text/html e não diria nada útil).
_HOSTS_DE_VIDEO = (
    "youtube.com", "youtu.be", "vimeo.com", "tiktok.com", "instagram.com",
    "facebook.com", "fb.watch", "twitter.com", "x.com", "twitch.tv",
    "dailymotion.com", "soundcloud.com", "drive.google.com", "loom.com",
)


def _detectar_tipo_de_midia(url: str, timeout: int = 8) -> str:
    """Descobre se a URL é vídeo, áudio ou imagem.

    Três etapas, da mais barata para a mais cara:
      1. host conhecido de vídeo  → vídeo (sem tocar na rede)
      2. extensão no caminho      → o tipo dela
      3. Content-Type do servidor → última palavra

    Nunca levanta: qualquer incerteza vira "video", que é o caminho do yt-dlp
    e cobre a maioria dos links — e ele mesmo já tem cascata de fallback.
    """
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in _HOSTS_DE_VIDEO):
            return "video"

        ext = os.path.splitext(parsed.path)[1].lower()
        if ext in _IMAGE_EXTS:
            return "image"
        if ext in _AUDIO_EXTS:
            return "audio"
        if ext in _VIDEO_EXTS:
            return "video"

        # Sem pista no endereço: pergunta ao servidor. HEAD é o suficiente e
        # não baixa o corpo; se o servidor não implementar, o GET com Range
        # pede apenas o primeiro byte.
        cabecalhos = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}
        tipo_conteudo = ""
        # allow_redirects=True é seguro aqui porque _block_internal_egress faz
        # cada salto resolver por um getaddrinfo que recusa endereço interno.
        try:
            with _block_internal_egress():
                r = requests.head(url, timeout=timeout, allow_redirects=True, headers=cabecalhos)
            if r.status_code >= 400 or not r.headers.get("Content-Type"):
                raise requests.RequestException("head sem resposta útil")
            tipo_conteudo = r.headers.get("Content-Type", "")
        except requests.RequestException:
            try:
                with _block_internal_egress(), requests.get(
                        url, timeout=timeout, stream=True, allow_redirects=True,
                        headers={**cabecalhos, "Range": "bytes=0-0"}) as r:
                    tipo_conteudo = r.headers.get("Content-Type", "")
            except requests.RequestException:
                return "video"

        principal = (tipo_conteudo or "").split(";")[0].strip().lower()
        if principal.startswith("image/"):
            return "image"
        if principal.startswith("audio/"):
            return "audio"
        if principal.startswith("video/"):
            return "video"
        return "video"          # página HTML ou desconhecido → deixa com o yt-dlp
    except Exception:           # noqa: BLE001 — detecção nunca pode derrubar o download
        return "video"


# Como o yt-dlp diz "aqui não tem vídeo". A lista é de mensagens dele, não
# nossas, então cada entrada é literal do projeto — nada de casar por palavra
# solta, que pegaria falha de rede ("no route to host") por engano.
_ERROS_DE_SEM_VIDEO = (
    "there is no video in this post",
    "no video formats found",
    "unsupported url",
    "no media found",
    "requested format is not available",
    "unable to extract video",
    "no video could be found",
)


def _erro_sugere_imagem(erro: Exception) -> bool:
    msg = str(erro).lower()
    return any(marca in msg for marca in _ERROS_DE_SEM_VIDEO)


def _run_download_only(task_id: str, url: str, media_type: str, quality: str,
                       subtitles: bool = False, sub_langs: str = "pt,en",
                       auto_subs: bool = False, thumbnail: bool = False,
                       metadata: bool = False, audio_lang: str | None = None,
                       existing_filename: str | None = None,
                       visibility: str = VIS_PRIVATE,
                       container: str = "auto", audio_format: str = "mp3",
                       resuming: bool = False, folder: str = "",
                       group: str | None = None, group_name: str | None = None,
                       group_index: int | None = None):
    # "auto": o tipo é resolvido AQUI, dentro da thread, e não no endpoint —
    # assim cada URL de um lote misto descobre o seu próprio tipo, e a consulta
    # de rede não segura a resposta do request.
    tipo_era_auto = (media_type == "auto")
    if media_type == "auto":
        media_type = _detectar_tipo_de_midia(url)
        _set_task(task_id, detected_type=media_type)
    is_video = media_type == "video"
    is_image = media_type == "image"
    # Formato de saída escolhido pelo usuário. "auto"/"original" preservam o
    # comportamento histórico (mp4 para vídeo, mp3 para áudio); os demais
    # trocam o container do remux. Já chegam validados pelo endpoint.
    # Imagem é caso à parte: a extensão vem do conteúdo baixado, não de escolha.
    if is_image:
        ext = "img"          # provisório; trocado pela extensão real ao gravar
    elif is_video:
        ext = "mp4" if container in ("auto", "original") else container
    else:
        ext = "mp3" if audio_format in ("auto", "original") else audio_format
    # Retry: reaproveita o MESMO filename — atualiza o item já existente em
    # media.json em vez de criar um novo.
    filename = existing_filename or f"{task_id[:8]}_download.{ext}"
    # O nome só existe aqui dentro (roda em thread), então é aqui que a
    # visibilidade herdada do request é registrada, antes do primeiro _save_media.
    _mark_pending_visibility(filename, visibility)
    try:
        rotulo = "imagem" if is_image else ("vídeo" if is_video else "áudio")
        _save_media(filename, f"Obtendo {rotulo}...", url=url, is_transcribed=False, status="processing")
        _set_task(task_id, status="processing", progress=0,
                  phase="download", phase_progress=0,
                  name="Download Media", filename=filename)

        # ── Imagem: caminho próprio, sem yt-dlp ────────────────
        if is_image:
            with _download_sem:
                if _get_task(task_id).get("cancel_requested"):
                    _set_task(task_id, status="cancelled", progress=0, phase="cancelled")
                    _remove_media_entry(filename)
                    return
                base_sem_ext = os.path.join(UPLOAD_DIR, os.path.splitext(filename)[0])
                # _baixar_imagens, no plural: o link pode ser o arquivo em si
                # ou a página de um carrossel com várias fotos.
                baixadas = _baixar_imagens(
                    url, base_sem_ext,
                    on_progress=lambda pct: _set_task(task_id, phase="download",
                                                      phase_progress=pct, progress=pct))
            # O nome final carrega a extensão real descoberta no conteúdo, então
            # a entrada provisória (…​.img) precisa sair do catálogo.
            _remove_media_entry(filename)
            titulo_base = _nome_com_origem(
                os.path.basename(urlparse(url).path) or "imagem", url)
            nomes = []
            for i, (caminho, _tam) in enumerate(baixadas, 1):
                fn = os.path.basename(caminho)
                _mark_pending_visibility(fn, visibility)
                rotulo = titulo_base if len(baixadas) == 1 else f"{titulo_base} ({i}/{len(baixadas)})"
                _save_media(fn, rotulo, url=url, is_transcribed=False, status="done",
                            group=(task_id if len(baixadas) > 1 else group),
                            group_name=(titulo_base if len(baixadas) > 1 else group_name),
                            group_index=(i if len(baixadas) > 1 else group_index))
                nomes.append(fn)
            if folder:
                with _media_lock:
                    media = _load_media()
                    for m in media:
                        if m.get("file") in nomes:
                            m["folder"] = folder
                    _atomic_write_json(MEDIA_FILE, media)
            filename = nomes[0]
            nome_tarefa = titulo_base if len(nomes) == 1 else f"{titulo_base} — {len(nomes)} imagens"
            _set_task(task_id, status="done", progress=100, phase="done",
                      phase_progress=100, name=nome_tarefa, filename=filename, files=nomes)
            return

        def _hook(d):
            _t = _get_task(task_id)
            if _t.get('cancel_requested'):
                raise _UserCancelled('cancel requested during download')
            if _t.get('pause_requested'):
                raise _DownloadPaused('pause requested during download')
            if d['status'] == 'downloading':
                pct_str = d.get('_percent_str', '')
                try:
                    clean_str = re.sub(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])', '', pct_str)
                    pct = float(clean_str.replace('%', '').strip())
                    # Download-only: this IS the whole job, so progress == phase_progress
                    _set_task(task_id, phase="download", phase_progress=pct, progress=pct)
                except (ValueError, TypeError):
                    pass  # malformed progress string — skip this update

        upload_path = os.path.join(UPLOAD_DIR, filename)

        ydl_opts = _build_ydl_opts(url, _hook)

        # O seletor inteiro (teto de altura, faixa de áudio por idioma, plano B
        # que respeita o teto, vídeo em pé) mora em _seletor_de_formato — ver o
        # docstring de lá para as quatro armadilhas que esta linha já escondeu.
        ydl_opts['outtmpl'] = upload_path.replace(f'.{ext}', '.%(ext)s')

        if is_video:
            # "original" = sem remux, fica no container que o site entregou.
            # Isso pede um formato JÁ completo (não dá para mesclar sem
            # reempacotar), mas continua respeitando a qualidade escolhida.
            sem_remux = container == 'original'
            ydl_opts['format'] = _seletor_de_formato(
                True, quality, audio_lang, arquivo_unico=sem_remux)
            if not sem_remux:
                ydl_opts['merge_output_format'] = ext
        else:
            ydl_opts['format'] = _seletor_de_formato(False, quality, audio_lang)
            if audio_format != 'original':
                ydl_opts['postprocessors'] = [
                    {'key': 'FFmpegExtractAudio', 'preferredcodec': ext,
                     # Sem isto o ffmpeg usa o bitrate padrão do encoder, e
                     # "Melhor Original" saía idêntico a "Menor Espaço".
                     # 0 = melhor VBR; em "worst" deixamos o padrão, que é o
                     # arquivo pequeno que a opção promete.
                     'preferredquality': '0' if quality != 'worst' else '5'}]

        # Extras opcionais (Download Avançado): legendas, thumbnail e metadados
        # embutidos no próprio arquivo — mantém o modelo de "1 arquivo por item"
        # em vez de espalhar .srt/.jpg soltos que o app não rastreia.
        # Legendas só fazem sentido em vídeo — um container de áudio não tem
        # como embutir uma trilha de legenda, e escrevê-la à parte deixaria um
        # .srt órfão no disco que nenhuma entrada do catálogo aponta para.
        # `already_have_*` mantém o .srt e a capa NO DISCO depois de embutir.
        # Sem isso o yt-dlp apagava os dois, e quem marcou a opção ficava com
        # a informação escondida dentro do container, sem nada na tela.
        if subtitles and is_video:
            ydl_opts['writesubtitles'] = True
            ydl_opts['writeautomaticsub'] = auto_subs
            ydl_opts['subtitleslangs'] = [l.strip() for l in (sub_langs or '').split(',') if l.strip()] or ['pt']
            ydl_opts.setdefault('postprocessors', []).append({'key': 'FFmpegSubtitlesConvertor', 'format': 'srt'})
            ydl_opts['postprocessors'].append({'key': 'FFmpegEmbedSubtitle',
                                               'already_have_subtitle': True})
        if thumbnail:
            ydl_opts['writethumbnail'] = True
            ydl_opts.setdefault('postprocessors', []).append({'key': 'EmbedThumbnail',
                                                              'already_have_thumbnail': True})
        if metadata:
            ydl_opts['writeinfojson'] = True
            ydl_opts.setdefault('postprocessors', []).append(
                {'key': 'FFmpegMetadata', 'add_metadata': True, 'add_chapters': True})

        with _download_sem:
            info = _ydl_download_with_fallback(url, ydl_opts, task_id, filename,
                                               preserve_partials=resuming)
            title = (info or {}).get('title', 'Media Secundária')


        actual_path = upload_path if os.path.exists(upload_path) else upload_path.replace(f'.{ext}', '') + f'.{ext}'
        if not os.path.exists(actual_path):
            # Busca pelo stem do FILENAME (não do task_id) — outtmpl foi construído
            # a partir do filename, que num retry é reaproveitado sob um task_id novo.
            search_prefix = os.path.splitext(filename)[0]
            for f in os.listdir(UPLOAD_DIR):
                if search_prefix in f:
                    actual_path = os.path.join(UPLOAD_DIR, f)
                    filename = f
                    break

        # A extensão REAL pode não ser a que pedimos: com container/audio_format
        # "original" não há remux, então o yt-dlp entrega o container nativo do
        # site (.webm, .m4a…). Usar `ext` aqui gravaria um nome de exibição
        # mentindo sobre o conteúdo — e é esse nome que o navegador recebe ao
        # baixar o arquivo depois.
        real_ext = os.path.splitext(filename)[1].lstrip(".") or ext
        if subtitles or thumbnail or metadata:
            _guardar_extras(os.path.splitext(filename)[0],
                            _extras_ao_lado(os.path.splitext(filename)[0], filename))
        # force_name: a entrada já existe desde o início do download, com o nome
        # provisório "Obtendo vídeo...". Sem forçar, _save_media preserva o nome
        # da primeira gravação e o provisório virava o nome DEFINITIVO na
        # Biblioteca — é o que estava gravado em media.json. O caminho social já
        # forçava; o genérico, não.
        _save_media(filename, f"{_nome_com_origem(title, url)}.{real_ext}", url=url,
                    is_transcribed=False, status="done", force_name=True,
                    group=group, group_name=group_name, group_index=group_index)
        # Pasta de destino (usada pelas assinaturas em modo "só baixar"):
        # _save_media não recebe folder, então gravamos logo depois — ele
        # preserva o campo nas gravações seguintes.
        if folder:
            with _media_lock:
                media = _load_media()
                for m in media:
                    if m.get("file") == filename:
                        m["folder"] = folder
                _atomic_write_json(MEDIA_FILE, media)
        _set_task(task_id, status="done", progress=100, phase="done", phase_progress=100,
                  name=f"{title}.{real_ext}", filename=filename)
    except _DownloadPaused:
        # NÃO limpa os parciais: são eles que permitem retomar de onde parou.
        # Guarda os argumentos para o resume poder recriar o mesmo download.
        _save_media(filename, "Download pausado", url=url, is_transcribed=False, status="paused")
        _set_task(task_id, status="paused", phase="paused",
                  name="Download pausado", filename=filename,
                  pause_requested=False,
                  resume_args={"url": url, "media_type": media_type, "quality": quality,
                               "subtitles": subtitles, "sub_langs": sub_langs,
                               "auto_subs": auto_subs, "thumbnail": thumbnail,
                               "metadata": metadata, "audio_lang": audio_lang,
                               "existing_filename": filename, "visibility": visibility,
                               "container": container, "audio_format": audio_format})
    except _UserCancelled:
        _cleanup_task_files(os.path.splitext(filename)[0])   # remove partial/.part downloads (finding #5)
        _save_media(filename, "Download cancelado", url=url, is_transcribed=False, status="cancelled")
        _set_task(task_id, status="cancelled", progress=0, phase="cancelled",
                  name="Download cancelado", filename=filename)
    except Exception as e:
        _cleanup_task_files(os.path.splitext(filename)[0])   # remove partial/.part downloads (finding #5)
        # O tipo foi ADIVINHADO e a adivinhação era "vídeo": uma página de
        # fotos cai exatamente aqui, porque o yt-dlp só sabe dizer que não
        # achou vídeo. Quem escolheu "vídeo" na mão recebe o erro — não
        # queremos entregar em silêncio algo diferente do que foi pedido.
        if tipo_era_auto and not is_image and _erro_sugere_imagem(e):
            _remove_media_entry(filename)
            _set_task(task_id, detected_type="image")
            return _run_download_only(
                task_id, url, "image", quality, subtitles=subtitles, sub_langs=sub_langs,
                auto_subs=auto_subs, thumbnail=thumbnail, metadata=metadata,
                audio_lang=audio_lang, existing_filename=None, visibility=visibility,
                container=container, audio_format=audio_format, resuming=False,
                folder=folder, group=group, group_name=group_name,
                group_index=group_index)
        _save_media(filename, "Erro no Download", url=url, is_transcribed=False, status="error")
        _set_task(task_id, status="error", progress=0, phase="error",
                  name="Erro no Download", error=str(e), filename=filename)

# Thin shared kickoff so single + batch + advanced download-only paths spawn
# the same threaded worker. Returns dict with task_id so callers can poll
# progress. The extra kwargs (subtitles/thumbnail/metadata/audio_lang) are
# the "Download Avançado" options — every existing caller keeps working
# unchanged since they all default to off.
def _kickoff_download_only(url: str, media_type: str, quality: str, **advanced) -> dict:
    # `visibility` chega junto com os kwargs avançados e segue direto para o
    # worker — ver _run_download_only.
    task_id = str(uuid.uuid4())
    # Google Drive: caminho dedicado. As opções avançadas do yt-dlp (legendas,
    # thumbnail, qualidade) não se aplicam a um arquivo cru do Drive — só
    # herdamos existing_filename (retry) e visibility.
    if gdrive.is_gdrive_url(url):
        t = threading.Thread(target=_run_gdrive_download_only,
                             args=(task_id, url),
                             kwargs={"existing_filename": advanced.get("existing_filename"),
                                     "visibility": advanced.get("visibility", VIS_PRIVATE)},
                             daemon=True)
        t.start()
        return {"task_id": task_id}
    # Redes sociais (IG/TikTok/FB/X): medialink (yt-dlp + plano B no navegador).
    if _is_social_dl_url(url):
        # Capa/legenda/metadados vêm daqui também. Antes só existing_filename e
        # visibility eram repassados, então marcar essas opções no Download
        # Avançado não fazia nada num link de Instagram/TikTok — sem erro e sem
        # arquivo, que é a pior combinação possível.
        #
        # `quality`, `container` e `audio_format` entraram na mesma lista pelo
        # mesmo motivo: ficavam para trás aqui, e a escolha de qualidade num
        # link de rede social era puro enfeite de tela.
        t = threading.Thread(target=_run_social_download_only,
                             args=(task_id, url, media_type),
                             kwargs={"existing_filename": advanced.get("existing_filename"),
                                     "visibility": advanced.get("visibility", VIS_PRIVATE),
                                     "subtitles": advanced.get("subtitles", False),
                                     "sub_langs": advanced.get("sub_langs", "pt,en"),
                                     "auto_subs": advanced.get("auto_subs", False),
                                     "thumbnail": advanced.get("thumbnail", False),
                                     "metadata": advanced.get("metadata", False),
                                     "folder": advanced.get("folder", ""),
                                     "group": advanced.get("group"),
                                     "group_name": advanced.get("group_name"),
                                     "group_index": advanced.get("group_index"),
                                     "quality": quality,
                                     "container": advanced.get("container", "auto"),
                                     "audio_format": advanced.get("audio_format", "mp3"),
                                     "audio_lang": advanced.get("audio_lang")},
                             daemon=True)
        t.start()
        return {"task_id": task_id}
    t = threading.Thread(target=_run_download_only,
                         args=(task_id, url, media_type, quality), kwargs=advanced, daemon=True)
    t.start()
    return {"task_id": task_id}

@app.post("/api/yt-download-only")
async def api_yt_download_only(
    request: Request,
    background_tasks: BackgroundTasks,
    url: str = Form(...),
    media_type: str = Form("auto"),
    quality: str = Form("best")
):
    media_type = _validate_media_type(media_type)
    quality = _validate_quality(quality)
    if not YT_DLP_OK:
        raise HTTPException(400, "yt-dlp não instalado.")
    url = _validate_media_url(url)   # SSRF + scheme guard (finding #10)
    res = _kickoff_download_only(url, media_type, quality,
                                 visibility=_visibility_for_new(request))
    return {"message": "Download_start", "task_id": res["task_id"]}

# ── Download Avançado — playlist, legendas, metadados, thumbnail, faixa de
# áudio. Reaproveita _kickoff_download_only/_run_download_only (mesma fila,
# mesmo polling de progresso, mesmo destino na Biblioteca de Mídia) — só
# adiciona a expansão de playlist e o repasse das opções extras.
_ADVANCED_MAX_PLAYLIST_ITEMS = 100

# Formatos de saída oferecidos no Download Avançado. Allowlist explícita: o
# valor vai para o merge_output_format/preferredcodec do yt-dlp, então não pode
# ser string livre vinda do formulário.
_VALID_CONTAINERS    = {"auto", "mp4", "mkv", "webm", "original"}
_VALID_AUDIO_FORMATS = {"auto", "mp3", "m4a", "wav", "opus", "original"}

def _validate_output_format(container: str, audio_format: str) -> tuple[str, str]:
    if container not in _VALID_CONTAINERS:
        raise HTTPException(400, f"Formato de vídeo inválido: {container!r}")
    if audio_format not in _VALID_AUDIO_FORMATS:
        raise HTTPException(400, f"Formato de áudio inválido: {audio_format!r}")
    return container, audio_format

def _resolve_playlist_urls(url: str) -> tuple[list[str], str | None]:
    """extract_flat (sem baixar nada) para listar os vídeos de uma playlist/canal.
    Retorna (urls, playlist_title). Se a URL não for uma playlist, retorna [url]."""
    opts = _build_ydl_opts(url, lambda d: None, base={'extract_flat': True, 'skip_download': True})
    with _block_internal_egress(), yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = (info or {}).get('entries')
    if not entries:
        return [url], None
    urls = []
    for e in entries:
        if not e:
            continue
        u = e.get('webpage_url') or e.get('url') or (f"https://www.youtube.com/watch?v={e['id']}" if e.get('id') else None)
        if u:
            urls.append(u)
    return urls[:_ADVANCED_MAX_PLAYLIST_ITEMS], (info or {}).get('title')

@app.get("/api/resolve-playlist")
async def api_resolve_playlist(url: str):
    """Deixa a UI mostrar 'N vídeos encontrados' e pedir confirmação antes de
    disparar vários downloads de uma vez."""
    if not YT_DLP_OK:
        raise HTTPException(400, "yt-dlp não instalado.")
    url = _validate_media_url(url)
    try:
        urls, playlist_title = _resolve_playlist_urls(url)
    except Exception as e:
        raise HTTPException(400, f"Não foi possível ler a URL: {e}")
    return {
        "is_playlist":    len(urls) > 1 or bool(playlist_title),
        "count":          len(urls),
        "truncated":      len(urls) >= _ADVANCED_MAX_PLAYLIST_ITEMS,
        "playlist_title": playlist_title,
    }


# Teto de segurança para o TOTAL de downloads de uma chamada — importa quando
# o modo lote combina várias URLs com "playlist inteira" ligado (cada uma
# podendo expandir até 100 itens); sem isso, colar 10 links de playlist
# poderia disparar 1000 downloads de uma vez.
_ADVANCED_MAX_TOTAL_ITEMS = 150

@app.post("/api/download-advanced")
async def api_download_advanced(
    request:    Request,
    url:        str = Form(""),
    urls:       str = Form(""),   # modo lote: uma URL por linha/vírgula
    media_type: str = Form("auto"),
    quality:    str = Form("best"),
    playlist:   str = Form("false"),
    subtitles:  str = Form("false"),
    sub_langs:  str = Form("pt,en"),
    auto_subs:  str = Form("false"),
    thumbnail:  str = Form("false"),
    metadata:   str = Form("false"),
    audio_lang: str = Form(""),
    container:    str = Form("auto"),   # mp4/mkv/webm/original — só vídeo
    audio_format: str = Form("auto"),   # mp3/m4a/wav/opus/original — só áudio
):
    media_type = _validate_media_type(media_type)
    quality = _validate_quality(quality)
    if not YT_DLP_OK:
        raise HTTPException(400, "yt-dlp não instalado.")
    container, audio_format = _validate_output_format(container, audio_format)

    # Junta a URL única (modo normal) e/ou a lista em lote — dedup preservando
    # ordem, pra colagens acidentalmente duplicadas não disparar 2x.
    raw = ([url] if url and url.strip() else []) + re.split(r'[\n,;]+', urls or "")
    seen: set = set()
    seeds: list[str] = []
    for u in raw:
        u = (u or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        seeds.append(u)
    if not seeds:
        raise HTTPException(400, "Informe ao menos uma URL")

    validated_seeds = []
    for u in seeds:
        try:
            validated_seeds.append(_validate_media_url(u))
        except HTTPException:
            continue  # URL inválida — pula sem derrubar o restante do lote
    if not validated_seeds:
        raise HTTPException(400, "Nenhuma URL válida informada")

    # "Playlist inteira" expande CADA seed (link único ou cada linha do lote).
    # Cada expansão vira um GRUPO: 30 vídeos de uma playlist são um download só
    # do ponto de vista de quem pediu, e listá-los soltos na Biblioteca é a
    # mesma bagunça do carrossel. Vínculo = (url, grupo do post a que pertence).
    final_urls: list[tuple[str, dict]] = []
    if playlist == "true":
        for seed in validated_seeds:
            try:
                expanded, titulo = _resolve_playlist_urls(seed)
            except Exception:
                expanded, titulo = [seed], None  # falhou ao expandir — item único
            if len(expanded) > 1:
                gid = uuid.uuid4().hex[:12]
                nome = titulo or "Playlist"
                final_urls.extend((u, {"group": gid, "group_name": nome,
                                       "group_index": i})
                                  for i, u in enumerate(expanded, 1))
            else:
                final_urls.extend((u, {}) for u in expanded)
    else:
        final_urls = [(u, {}) for u in validated_seeds]

    truncated = len(final_urls) > _ADVANCED_MAX_TOTAL_ITEMS
    final_urls = final_urls[:_ADVANCED_MAX_TOTAL_ITEMS]

    advanced = dict(
        subtitles=subtitles == "true", sub_langs=sub_langs,
        auto_subs=auto_subs == "true", thumbnail=thumbnail == "true",
        metadata=metadata == "true", audio_lang=(audio_lang or "").strip() or None,
        visibility=_visibility_for_new(request),
        container=container, audio_format=audio_format,
    )
    task_ids: list[str | None] = []
    for u, vinculo in final_urls:
        try:
            u = _validate_media_url(u)   # SSRF + scheme guard per URL (finding #10)
            res = _kickoff_download_only(u, media_type, quality, **advanced, **vinculo)
            task_ids.append(res["task_id"])
        except Exception:
            # Não derruba o lote inteiro por causa de um item; pula.
            task_ids.append(None)
    return {
        "submitted":  sum(1 for t in task_ids if t),
        "skipped":    sum(1 for t in task_ids if not t),
        "total":      len(final_urls),
        "truncated":  truncated,
        "task_ids":   [t for t in task_ids if t][:50],
    }

# ── Folders (nested, path-based) ───────────────────────────────
# Folder paths use '/' as separator, e.g. "Projetos/Cliente X/Q1".
# Empty string ("") means root (no folder).
# folders.json stores the canonical list of folder paths (allows empty folders).

_FOLDER_SEG_RE = re.compile(r'^[^/\\\x00]{1,60}$')

def _validate_folder_name(folder: str) -> str:
    """Validate and canonicalise a folder path.
    Empty string or None = root (no folder). Otherwise:
      - Segments separated by single '/'; no leading/trailing/double slash
      - Each segment: 1-60 chars, no backslash, null byte, or '.' / '..'
    Raises HTTPException(400) on bad input."""
    if folder is None:
        return ""
    folder = folder.strip().strip("/")
    if folder == "":
        return ""
    # Reject control chars and backslashes globally
    if "\x00" in folder or "\\" in folder:
        raise HTTPException(400, "Caminho de pasta contém caracteres inválidos")
    segments = folder.split("/")
    for seg in segments:
        seg = seg.strip()
        if not seg:
            raise HTTPException(400, "Caminho de pasta tem segmento vazio (barras duplicadas?)")
        if seg in (".", "..", "__proto__", "prototype", "constructor"):
            # __proto__/constructor poluiriam Object.prototype ao montar a árvore
            # de pastas no front (árvore por objeto literal) — travava o carregamento
            # de toda página do admin.
            raise HTTPException(400, f"Segmento de pasta inválido: '{seg}'")
        if not _FOLDER_SEG_RE.match(seg):
            raise HTTPException(400, f"Segmento de pasta inválido: '{seg}' (máx 60 caracteres, sem /, \\ ou controle)")
    # Re-join with single slashes (canonical form)
    return "/".join(s.strip() for s in segments)

def _ancestors_of(path: str) -> list[str]:
    """Returns all ancestor paths of a folder (ordered from shallowest to deepest).
    e.g. 'A/B/C' -> ['A', 'A/B', 'A/B/C']"""
    if not path:
        return []
    segments = path.split("/")
    return ["/".join(segments[:i+1]) for i in range(len(segments))]

def _load_folders_paths() -> list[str]:
    if not os.path.exists(FOLDERS_FILE):
        return []
    try:
        with open(FOLDERS_FILE, encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return [p for p in data if isinstance(p, str)]
    except (json.JSONDecodeError, ValueError):
        pass
    return []

def _save_folders_paths(paths: list[str]):
    # Deduplicate + sort for determinism, inside the caller's lock context
    paths = sorted(set(paths))
    _atomic_write_json(FOLDERS_FILE, paths)

def _ensure_folder_tree(folder: str) -> None:
    """Persist `folder` and all its ancestors into folders.json so the sidebar
    tree keeps them visible. Idempotent no-op for the root ("") — dedups the
    ancestor-creation block that was copied across 4 endpoints (finding #11)."""
    if not folder:
        return
    with _folders_lock:
        paths = set(_load_folders_paths())
        for a in _ancestors_of(folder):
            paths.add(a)
        _save_folders_paths(sorted(paths))

def _load_public_folders() -> list[str]:
    if not os.path.exists(PUBLIC_FOLDERS_FILE):
        return []
    try:
        with open(PUBLIC_FOLDERS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return [p for p in data if isinstance(p, str)]
    except (json.JSONDecodeError, ValueError, OSError):
        return []

def _add_public_folder(folder: str) -> None:
    if not folder:
        return
    with _folders_lock:
        paths = set(_load_public_folders())
        paths.update(_ancestors_of(folder))
        _atomic_write_json(PUBLIC_FOLDERS_FILE, sorted(paths))

@app.get("/api/folders")
async def api_folders(request: Request):
    """Returns every folder path (explicit + implicit from entries) with item counts.
    A folder's count includes items in that folder AND all its descendants.

    Para um usuário público a árvore é reconstruída do zero: só aparecem as
    pastas que contêm algum item público (mais os ancestrais) e as que ele
    mesmo criou. Nome de pasta é informação — "Psicologas", "Vendas" — e não
    deve escapar junto com a contagem."""
    role = _role_of(request)
    # Snapshot state under locks (brief) — counts are informational, no need for
    # a single global transaction across all three files.
    with _folders_lock:
        explicit_paths = set(_load_folders_paths()) if role == auth.ROLE_ADMIN \
                         else set(_load_public_folders())
    with _history_lock:
        hist = _scope_entries(list(_load_history()), role)
    with _media_lock:
        med = _scope_entries(list(_load_media()), role)

    # Paths = explicit + every ancestor implied by existing entries.
    # We merge hist + med here so paths inferred from EITHER source are visible,
    # but the COUNTS below are deduplicated by file to avoid double-counting
    # entries that exist in both history.json and media.json (the common case
    # for transcribed files — _save_to_history and _save_media both fire).
    paths = set(explicit_paths)
    for item in hist + med:
        p = (item.get("folder") or "").strip()
        if p:
            paths.update(_ancestors_of(p))

    # Count items per folder, propagating up to ancestors.
    # Deduplication: when a file appears in both history and media, history wins
    # (it's the canonical source for transcribed items, and the transcriptions
    # table is built from history alone, so the sidebar count must match it).
    counts: dict = {p: 0 for p in paths}
    seen_files: set = set()
    for item in hist + med:
        file_id = item.get("file")
        if not file_id or file_id in seen_files:
            continue
        seen_files.add(file_id)
        p = (item.get("folder") or "").strip()
        if not p:
            continue
        for anc in _ancestors_of(p):
            if anc in counts:
                counts[anc] += 1

    return [{"path": p, "count": counts.get(p, 0)} for p in sorted(paths)]

@app.post("/api/folders/create")
async def api_folders_create(request: Request, path: str = Form(...)):
    """Create a folder (and implicitly all ancestors). No-op if it already exists."""
    path = _validate_folder_name(path)
    if not path:
        raise HTTPException(400, "Caminho de pasta vazio")
    with _folders_lock:
        paths = set(_load_folders_paths())
        # Create path + all ancestors
        for p in _ancestors_of(path):
            paths.add(p)
        _save_folders_paths(sorted(paths))
    if not _is_admin(request):
        _add_public_folder(path)
    return {"ok": True, "path": path}

@app.post("/api/folders/rename")
async def api_folders_rename(request: Request, old_path: str = Form(...),
                             new_path: str = Form(...)):
    """Rename a folder. Cascades to all descendants and all affected history/media entries.
    Admin-only: a cascata reescreve o campo `folder` de itens privados também."""
    _require_admin(request)
    old_path = _validate_folder_name(old_path)
    new_path = _validate_folder_name(new_path)
    if not old_path or not new_path:
        raise HTTPException(400, "Caminhos não podem ser vazios")
    if old_path == new_path:
        return {"ok": True, "path": new_path, "renamed": 0}
    # Refuse to rename ONTO a path that would create a cycle (new_path is a descendant of old_path)
    if new_path == old_path or new_path.startswith(old_path + "/"):
        raise HTTPException(400, "Não é possível mover uma pasta para dentro dela mesma")

    old_prefix = old_path + "/"

    def _remap(p: str) -> str | None:
        if p == old_path:
            return new_path
        if p.startswith(old_prefix):
            return new_path + "/" + p[len(old_prefix):]
        return None

    renamed_count = 0
    # Rename entries in folders.json
    with _folders_lock:
        paths = _load_folders_paths()
        new_paths = []
        for p in paths:
            r = _remap(p)
            new_paths.append(r if r is not None else p)
        # Also ensure new_path + ancestors exist
        for a in _ancestors_of(new_path):
            if a not in new_paths:
                new_paths.append(a)
        _save_folders_paths(new_paths)
        # A lista de pastas da equipe acompanha o novo nome (antes ficava o antigo).
        pub = _load_public_folders()
        if pub:
            novos_pub = {(_remap(p) or p) for p in pub}
            _atomic_write_json(PUBLIC_FOLDERS_FILE, sorted(novos_pub))

    # Rename folder field in history entries
    with _history_lock:
        history = _load_history()
        for entry in history:
            r = _remap(entry.get("folder") or "")
            if r is not None:
                entry["folder"] = r
                renamed_count += 1
        _atomic_write_json(HISTORY_FILE, history)

    # Rename folder field in media entries
    with _media_lock:
        media = _load_media()
        for entry in media:
            r = _remap(entry.get("folder") or "")
            if r is not None:
                entry["folder"] = r
                renamed_count += 1
        _atomic_write_json(MEDIA_FILE, media)

    return {"ok": True, "path": new_path, "renamed": renamed_count}

@app.post("/api/folders/delete")
async def api_folders_delete(request: Request, path: str = Form(...),
                             cascade: str = Form("move")):
    """Delete a folder. `cascade` controls what happens to items inside:
      - 'move'   (default): move all descendant items to the parent folder
      - 'delete': delete all descendant items (history entries + result files);
                   media files are NOT deleted — they just lose their folder tag.
    Either way, the folder (and its descendants) disappear from folders.json."""
    path = _validate_folder_name(path)
    if not path:
        raise HTTPException(400, "Não é possível excluir a raiz")
    if cascade not in ("move", "delete"):
        raise HTTPException(400, "cascade deve ser 'move' ou 'delete'")
    # Admin-only: apagar uma pasta mexe (ou remove) itens privados dentro dela.
    _require_admin(request)

    prefix = path + "/"
    # Parent path of `path` (for move); may be "" (root)
    parent = "/".join(path.split("/")[:-1])

    affected_items = 0
    deleted_items = 0

    # Remove from folders.json: path + descendants
    with _folders_lock:
        paths = _load_folders_paths()
        new_paths = [p for p in paths if p != path and not p.startswith(prefix)]
        _save_folders_paths(new_paths)
        # Também some da lista de pastas da equipe (senão o nome antigo continuava lá).
        pub = _load_public_folders()
        if pub:
            _atomic_write_json(PUBLIC_FOLDERS_FILE,
                               sorted(p for p in pub if p != path and not p.startswith(prefix)))

    # Update history entries
    with _history_lock:
        history = _load_history()
        if cascade == "delete":
            # Itens dentro desta pasta (ou de qualquer subpasta) vão embora.
            def _in_folder(h):
                f = h.get("folder") or ""
                return f == path or f.startswith(prefix)
            to_delete = [h for h in history if _in_folder(h)]
            history = [h for h in history if not _in_folder(h)]  # O(n), não O(n²)
            # Remove their result directories
            for h in to_delete:
                fname = h.get("file")
                if not fname:
                    continue
                d = os.path.join(RESULTS_DIR, _result_base(fname))
                # Defense: only rmtree if path is within RESULTS_DIR
                try:
                    if os.path.commonpath([os.path.realpath(d), os.path.realpath(RESULTS_DIR)]) == os.path.realpath(RESULTS_DIR):
                        if os.path.isdir(d):
                            shutil.rmtree(d)
                except (ValueError, OSError):
                    pass  # path comparison across drives/mounts may fail — skip defensively
            deleted_items += len(to_delete)
        else:  # move
            for entry in history:
                f = (entry.get("folder") or "")
                if f == path or f.startswith(prefix):
                    entry["folder"] = parent
                    affected_items += 1
        _atomic_write_json(HISTORY_FILE, history)

    # Update media entries — on 'delete' we only strip the folder tag
    # (we don't delete the physical upload files; user can still do that via DELETE /api/delete-media)
    with _media_lock:
        media = _load_media()
        if cascade == "delete":
            # Items in deleted history already handled above; media entries for those
            # files keep existing but lose folder tag
            for entry in media:
                f = (entry.get("folder") or "")
                if f == path or f.startswith(prefix):
                    entry["folder"] = ""  # orphaned back to root; physical file remains
                    affected_items += 1
        else:
            for entry in media:
                f = (entry.get("folder") or "")
                if f == path or f.startswith(prefix):
                    entry["folder"] = parent
                    affected_items += 1
        _atomic_write_json(MEDIA_FILE, media)

    return {
        "ok": True,
        "path": path,
        "cascade": cascade,
        "moved_items": affected_items,
        "deleted_items": deleted_items,
    }

@app.post("/api/move-to-folder")
async def api_move_to_folder(request: Request, filename: str = Form(...),
                             folder: str = Form("")):
    """Moves a history entry and its matching media entry to a folder.
    Empty folder string = move back to root. Folder path may be nested (e.g. 'A/B/C')."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    folder   = _validate_folder_name(folder)

    # Auto-create ancestor folders in folders.json so the UI tree keeps them visible
    _ensure_folder_tree(folder)
    if not _is_admin(request):
        # A pasta de destino passa a fazer parte da árvore que o funcionário vê.
        _add_public_folder(folder)

    moved = False
    with _history_lock:
        history = _load_history()
        for entry in history:
            if entry.get("file") == filename:
                entry["folder"] = folder
                moved = True
                break
        if moved:
            _atomic_write_json(HISTORY_FILE, history)

    with _media_lock:
        media = _load_media()
        changed = False
        for entry in media:
            if entry.get("file") == filename:
                entry["folder"] = folder
                changed = True
                break
        if changed:
            _atomic_write_json(MEDIA_FILE, media)

    if not moved and not changed:
        raise HTTPException(404, "Arquivo não encontrado em histórico nem mídia")
    return {"ok": True, "folder": folder}

def _validate_display_name(name: str) -> str:
    """Validate a user-supplied display name (rename). Unlike folder/file
    names this is just a label, not a path segment — only rejects empty
    input, path separators (would break downloads that build a filename
    from it) and an unreasonable length."""
    name = (name or "").strip()
    if not name:
        raise HTTPException(400, "Nome não pode ficar em branco")
    if "/" in name or "\\" in name or "\x00" in name:
        raise HTTPException(400, "Nome não pode conter / \\ ou caracteres de controle")
    if len(name) > 150:
        raise HTTPException(400, "Nome muito longo (máx. 150 caracteres)")
    return name

@app.post("/api/rename/{filename}")
async def api_rename(filename: str, request: Request, new_name: str = Form(...)):
    """Renames the display name of a transcription (history entry) and, if
    present, its matching media-library entry. Does not touch the internal
    filename on disk — only the user-facing label shown in the UI and used
    as the download filename stem."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    new_name = _validate_display_name(new_name)

    updated = False
    with _history_lock:
        history = _load_history()
        for entry in history:
            if entry.get("file") == filename:
                entry["name"] = new_name
                updated = True
                break
        if updated:
            _atomic_write_json(HISTORY_FILE, history)

    with _media_lock:
        media = _load_media()
        for entry in media:
            if entry.get("file") == filename:
                # Media entries store the name WITH extension — keep whatever
                # extension was already there (or derive from the stored
                # filename) so downloads/original-name lookups stay correct.
                ext = os.path.splitext(entry.get("name", ""))[1] or os.path.splitext(filename)[1]
                entry["name"] = new_name + ext
                updated = True
                break
        if updated:
            _atomic_write_json(MEDIA_FILE, media)

    if not updated:
        raise HTTPException(404, "Arquivo não encontrado em histórico nem mídia")
    return {"ok": True, "name": new_name}

# ── Compressão de mídia ────────────────────────────────────────
# Vídeo em qualidade máxima come disco rápido — a faxina por idade existe por
# isso. Comprimir preserva o material: em vez de apagar um vídeo de 2 GB, ele
# vira 300 MB e continua assistível. No Apple Silicon a codificação roda no
# chip de mídia (videotoolbox), então é rápida e não briga com o Whisper pela CPU.

def _compress_update_catalogs(old_file: str, new_file: str, new_size: int) -> None:
    """Reflete nos catálogos o arquivo que acabou de ser comprimido.

    Compressão pode trocar o container (.mkv → .mp4), e aí o nome do arquivo
    muda. Sem atualizar media.json/history.json, o item apontaria para um
    arquivo que não existe mais.
    """
    if old_file == new_file:
        with _media_lock:
            media = _load_media()
            for m in media:
                if m.get("file") == old_file:
                    m["size_bytes"] = new_size
            _atomic_write_json(MEDIA_FILE, media)
        return

    with _media_lock:
        media = _load_media()
        for m in media:
            if m.get("file") == old_file:
                m["file"] = new_file
                m["size_bytes"] = new_size
                stem, ext = os.path.splitext(m.get("name") or "")
                if stem:
                    m["name"] = stem + os.path.splitext(new_file)[1]
        _atomic_write_json(MEDIA_FILE, media)
    with _history_lock:
        history = _load_history()
        touched = False
        for h in history:
            if h.get("file") == old_file:
                h["file"] = new_file
                touched = True
        if touched:
            _atomic_write_json(HISTORY_FILE, history)
    _api_jobs_rename(old_file, new_file)

def _compress_add_copy(old_file: str, new_file: str, new_size: int) -> None:
    """replace=False: antes, o catálogo era repontado para a cópia "_comprimido"
    e o original ficava fora do catálogo (privado por padrão) e sem a ligação
    com a transcrição. Agora o original fica como está e a cópia é um item novo
    que herda visibilidade e pasta."""
    with _media_lock:
        media = _load_media()
        orig = next((m for m in media if m.get("file") == old_file), None)
        if orig is None or any(m.get("file") == new_file for m in media):
            return
        copia = dict(orig)
        copia["file"] = new_file
        copia["size_bytes"] = new_size
        copia["is_transcribed"] = False
        stem = os.path.splitext(orig.get("name") or old_file)[0]
        copia["name"] = f"{stem} (comprimido){os.path.splitext(new_file)[1]}"
        media.append(copia)
        _atomic_write_json(MEDIA_FILE, media)


def _run_compression(task_id: str, filename: str, preset: str,
                     replace: bool, prefer_hevc: bool) -> None:
    path = os.path.join(UPLOAD_DIR, filename)
    try:
        _set_task(task_id, status="processing", progress=0, phase="compress",
                  phase_progress=0, name=f"Comprimindo {filename}", filename=filename)

        # Selecionar 60 vídeos e clicar em Comprimir criava 60 threads e 60
        # processos ffmpeg de uma vez — a única fila do app sem teto. As demais
        # esperam aqui, e a task fica visível como "queued" enquanto isso.
        with _compress_sem:
            if _get_task(task_id).get("cancel_requested"):
                _set_task(task_id, status="cancelled", progress=0, phase="cancelled",
                          filename=filename, name="Compressão cancelada")
                return
            result = compressor.compress(
                path, preset, replace=replace, prefer_hevc=prefer_hevc,
                on_progress=lambda pct: _set_task(task_id, progress=pct,
                                                  phase="compress", phase_progress=pct),
                is_cancelled=lambda: bool(_get_task(task_id).get("cancel_requested")),
            )

        if result.get("skipped"):
            # Não é erro: o arquivo simplesmente não valia a pena comprimir.
            _set_task(task_id, status="done", progress=100, phase="done",
                      phase_progress=100, filename=filename,
                      skipped=True, message=result.get("reason") or "nada a fazer")
            return

        new_file = result["file"]
        if replace:
            _compress_update_catalogs(filename, new_file, result["new_bytes"])
        else:
            # Cópia ao lado: o original segue catalogado com a transcrição; a cópia
            # entra como item novo com a mesma visibilidade e pasta.
            _compress_add_copy(filename, new_file, result["new_bytes"])
        _set_task(task_id, status="done", progress=100, phase="done",
                  phase_progress=100, filename=new_file,
                  saved_bytes=result["saved_bytes"], saved_pct=result["saved_pct"],
                  old_bytes=result["old_bytes"], new_bytes=result["new_bytes"],
                  message=f"{result['saved_pct']}% menor")
    except compressor.CompressCancelled:
        _set_task(task_id, status="cancelled", progress=0, phase="cancelled",
                  filename=filename, name="Compressão cancelada")
    except Exception as e:   # noqa: BLE001
        _set_task(task_id, status="error", progress=0, phase="error",
                  filename=filename, error=str(e))

@app.get("/api/compress/capabilities")
async def api_compress_capabilities(request: Request):
    _role_of(request)
    caps = compressor.capabilities()
    return {**caps,
            "presets": [{"id": p, "label": compressor.PRESET_LABEL[p]}
                        for p in compressor.PRESETS]}

@app.get("/api/compress/plan/{filename}")
async def api_compress_plan(filename: str, request: Request, preset: str = "medio"):
    """Estimativa: quanto o arquivo encolheria, sem comprimir nada."""
    filename = _safe_filename(filename)
    _require_file_access(filename, request)
    if preset not in compressor.PRESETS:
        raise HTTPException(400, "Preset inválido")
    path = os.path.join(UPLOAD_DIR, filename)
    if not os.path.exists(path):
        raise HTTPException(404, "Arquivo não encontrado")
    # ffprobe conta no mesmo teto da compressão (antes rodava fora do semáforo
    # para qualquer sessão da equipe) e roda numa thread, fora do loop async.
    def _planejar():
        with _compress_sem:
            return compressor.plan(path, preset)
    try:
        return await run_in_threadpool(_planejar)
    except compressor.CompressError as e:
        raise HTTPException(400, str(e))

@app.post("/api/compress/upload")
async def api_compress_upload(request: Request,
                              file: UploadFile = File(...),
                              preset: str = Form("medio"),
                              prefer_hevc: str = Form("false")):
    """Comprime um arquivo enviado do computador do usuário.

    Diferente de /api/compress (que age sobre o que já está no acervo), aqui o
    arquivo chega agora, pelo navegador. Depois de comprimido ele fica na
    Biblioteca de Mídia, de onde pode ser baixado de volta — ou transcrito,
    já que cai no mesmo UPLOAD_DIR de sempre.
    """
    _require_admin(request)
    if not compressor.capabilities()["available"]:
        raise HTTPException(400, "FFmpeg não está instalado nesta máquina.")
    if preset not in compressor.PRESETS:
        raise HTTPException(400, "Preset inválido")

    original_name = file.filename or f"video_{uuid.uuid4().hex[:8]}.mp4"
    # Mesma sanitização do upload de transcrição: nome de exibição preservado,
    # nome de disco sem separadores nem controle.
    safe_stem = re.sub(r"[/\\\x00-\x1f]+", "_", original_name).strip() \
                or f"video_{uuid.uuid4().hex[:8]}.mp4"
    filename = f"{uuid.uuid4().hex[:8]}_{safe_stem}"
    upload_path = os.path.join(UPLOAD_DIR, filename)

    if compressor.media_kind(upload_path) == "other":
        raise HTTPException(400, "Formato não suportado — envie áudio ou vídeo.")

    # Streaming em blocos com teto, como o upload de transcrição.
    size = 0
    try:
        with open(upload_path, "wb") as f:
            while True:
                chunk = await file.read(UPLOAD_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        413, f"Arquivo excede o limite de {MAX_UPLOAD_BYTES // (1024*1024)} MB")
                f.write(chunk)
    except HTTPException:
        _safe_remove(upload_path)
        raise
    except Exception as e:
        _safe_remove(upload_path)
        _log_interno("compress-upload", e)
        raise HTTPException(500, "Erro ao receber o arquivo. Detalhes no log do servidor.")

    _mark_pending_visibility(filename, _visibility_for_new(request))
    _save_media(filename, original_name, is_transcribed=False, status="processing")

    task_id = str(uuid.uuid4())
    _set_task(task_id, status="queued", progress=0, phase="compress",
              name=f"Comprimindo {original_name}", filename=filename)
    threading.Thread(target=_run_compression,
                     args=(task_id, filename, preset, True, prefer_hevc == "true"),
                     daemon=True).start()
    return {"ok": True, "task_id": task_id, "file": filename,
            "name": original_name, "size_bytes": size}

@app.post("/api/compress")
async def api_compress(request: Request, files: str = Form(...),
                       preset: str = Form("medio"),
                       replace: str = Form("true"),
                       prefer_hevc: str = Form("false")):
    """Comprime um ou mais arquivos (lista separada por vírgula).

    Admin-only: reescreve arquivos do acervo — inclusive itens privados — e é
    irreversível para quem só tinha aquela cópia.
    """
    _require_admin(request)
    if not compressor.capabilities()["available"]:
        raise HTTPException(400, "FFmpeg não está instalado nesta máquina.")
    if preset not in compressor.PRESETS:
        raise HTTPException(400, "Preset inválido")

    requested = [_safe_filename(f.strip()) for f in (files or "").split(",") if f.strip()]
    if not requested:
        raise HTTPException(400, "Nenhum arquivo informado")

    started = []
    ocupados = []
    for filename in requested:
        path = os.path.join(UPLOAD_DIR, filename)
        if not os.path.exists(path) or compressor.media_kind(path) == "other":
            continue
        # Comprimir durante uma transcrição desalinhava tudo: a compressão pode
        # trocar o container (.mkv → .mp4) e renomear o arquivo, enquanto a
        # thread da transcrição segue com o nome ANTIGO capturado no início.
        # _save_media não achava mais aquele nome, criava uma entrada fantasma, e
        # o item real ficava presO em "processando" para sempre.
        if _active_task_for(filename):
            ocupados.append(filename)
            continue
        task_id = str(uuid.uuid4())
        _set_task(task_id, status="queued", progress=0, phase="compress",
                  name=f"Comprimindo {filename}", filename=filename)
        threading.Thread(
            target=_run_compression,
            args=(task_id, filename, preset, replace == "true", prefer_hevc == "true"),
            daemon=True).start()
        started.append({"file": filename, "task_id": task_id})

    if not started:
        if ocupados:
            raise HTTPException(409, "Os arquivos selecionados estão em uso agora "
                                     "(baixando ou transcrevendo). Tente quando terminarem.")
        raise HTTPException(400, "Nenhum arquivo compatível para compressão")
    return {"ok": True, "started": started, "count": len(started),
            "skipped_active": ocupados}

# ── Armazenamento (o que ocupa disco e como limpar) ────────────
def _storage_sincronizar_catalogos(cat_id: str, ids: list) -> None:
    """Depois de apagar arquivos, tira do catálogo o que ficou órfão.

    Sem isto a tela continuaria listando transcrições cujo conteúdo já não
    existe — o item viraria uma linha que não abre.
    """
    if cat_id == "uploads":
        alvos = set(ids)
        with _media_lock:
            media = [m for m in _load_media() if m.get("file") not in alvos]
            _atomic_write_json(MEDIA_FILE, media)
        # A transcrição continua válida; só perde o original. É o mesmo
        # comportamento da faxina por idade.
        with _history_lock:
            history = _load_history()
            mexeu = False
            for h in history:
                if h.get("file") in alvos and h.get("has_original") is not False:
                    h["has_original"] = False
                    mexeu = True
            if mexeu:
                _atomic_write_json(HISTORY_FILE, history)
    elif cat_id == "results":
        # Em results/ o item é a PASTA, cujo nome é o filename sem extensão.
        bases = set(ids)
        with _history_lock:
            history = [h for h in _load_history()
                       if _result_base(h.get("file") or "") not in bases]
            _atomic_write_json(HISTORY_FILE, history)

# -- Base de conhecimento (admin-only)
@app.get("/api/kb/folders")
async def api_kb_folders(request: Request):
    """Pastas que alimentam a base, com contagens e o caminho no Mac."""
    _require_admin(request)
    return await asyncio.to_thread(kb.status, DATA_DIR, KB_DIR)

@app.post("/api/kb/folders")
async def api_kb_set_folder(request: Request, folder: str = Form(...),
                            ativo: str = Form("true")):
    """Liga ou desliga uma pasta na base. Ao ligar, exporta o que já existe nela."""
    _require_admin(request)
    folder = _validate_folder_name(folder)
    if not folder:
        raise HTTPException(400, "Informe uma pasta.")
    ligar = ativo.strip().lower() == "true"
    if ligar:
        _ensure_folder_tree(folder)
    try:
        kb.kb_path_for(KB_DIR, folder)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    kb.set_kb_folder(DATA_DIR, folder, ligar)
    if ligar:
        try:
            await asyncio.to_thread(kb.exportar, DATA_DIR, KB_DIR, [folder])
        except Exception as exc:   # noqa: BLE001
            _log_interno("kb-export", exc)
            raise HTTPException(500, "Não consegui exportar a pasta. Detalhes no log do servidor.")
    return await asyncio.to_thread(kb.status, DATA_DIR, KB_DIR)

@app.get("/api/kb/zip")
async def api_kb_zip(request: Request, folder: str):
    """A base de uma pasta (fontes, pendentes e o que a rotina gerou) em ZIP."""
    _require_admin(request)
    folder = _validate_folder_name(folder)
    if not folder:
        raise HTTPException(400, "Informe uma pasta.")
    try:
        raiz = kb.kb_path_for(KB_DIR, folder)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not os.path.isdir(raiz):
        raise HTTPException(404, "Esta pasta ainda não tem base de conhecimento.")
    nome = folder.replace("/", "_")
    zip_path = os.path.join(DATA_DIR, f"kb_{uuid.uuid4().hex[:8]}.zip")
    def _montar():
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for dirpath, _dirs, nomes in os.walk(raiz):
                for n in nomes:
                    if n.endswith(".tmp"):
                        continue
                    full = os.path.join(dirpath, n)
                    zf.write(full, os.path.join(nome, os.path.relpath(full, raiz)))
    await asyncio.to_thread(_montar)
    return FileResponse(zip_path, filename=f"base_{nome}.zip",
                        background=BackgroundTask(_safe_remove, zip_path))

@app.get("/api/storage")
async def api_storage(request: Request):
    """Quanto cada tipo de dado ocupa. Admin-only: enxerga o acervo inteiro."""
    _require_admin(request)
    resumo = storage.overview()
    resumo["sobras"] = storage.sobras()
    return resumo

@app.get("/api/storage/{cat_id}")
async def api_storage_itens(request: Request, cat_id: str):
    _require_admin(request)
    try:
        return storage.listar_itens(cat_id)
    except KeyError:
        raise HTTPException(404, "Categoria desconhecida")

@app.get("/api/storage/{cat_id}/preview/{item_id}")
async def api_storage_preview(request: Request, cat_id: str, item_id: str):
    """Prévia do conteúdo de um item, para conferir antes de apagar."""
    _require_admin(request)
    try:
        return storage.preview(cat_id, item_id)
    except KeyError:
        raise HTTPException(404, "Categoria desconhecida")
    except FileNotFoundError:
        raise HTTPException(404, "Item não encontrado")

_MIME_POR_EXT = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".webm": "video/webm", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg",
    ".flac": "audio/flac",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif",
}

@app.get("/api/storage/{cat_id}/stream/{item_id}")
async def api_storage_stream(request: Request, cat_id: str, item_id: str):
    """Serve mídia para TOCAR na página, não para baixar.

    /api/download-media manda Content-Disposition: attachment — correto para o
    botão "baixar", mas faz o navegador tratar a resposta como download, e um
    <video> apontado para lá não reproduz. Além disso os arquivos aqui chegam a
    2 GB: sem Range o navegador tentaria puxar tudo antes de mostrar o primeiro
    quadro, o que travava a página. FileResponse responde 206 por trecho, então
    com preload="metadata" só o cabeçalho do arquivo é lido.
    """
    _require_admin(request)
    try:
        caminho = storage.caminho_de(cat_id, item_id)
    except KeyError:
        raise HTTPException(404, "Categoria desconhecida")
    except FileNotFoundError:
        raise HTTPException(404, "Item não encontrado")
    ext = os.path.splitext(caminho)[1].lower()
    return FileResponse(caminho,
                        media_type=_MIME_POR_EXT.get(ext, "application/octet-stream"))

# Prévia inline só para tipos inertes: um .html ou .svg enviado por um
# funcionário (a categoria "uploads" aceita qualquer extensão) seria servido
# como text/html no mesmo domínio e rodaria com a sessão do admin que abrisse o
# link (XSS armazenado → escalada para admin). Tudo que não está aqui vai como
# anexo octet-stream, e o nosniff + CSP sandbox impedem o navegador de executar.
_PREVIEW_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                 ".webp": "image/webp", ".gif": "image/gif", ".csv": "text/csv; charset=utf-8",
                 ".txt": "text/plain; charset=utf-8"}
_PREVIEW_HDRS = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}


@app.get("/api/storage/{cat_id}/arquivo/{item_id}")
async def api_storage_arquivo(request: Request, cat_id: str, item_id: str):
    """Serve o arquivo em si (miniatura, planilha) para a prévia."""
    _require_admin(request)
    try:
        caminho = storage.caminho_de(cat_id, item_id)
    except KeyError:
        raise HTTPException(404, "Categoria desconhecida")
    except FileNotFoundError:
        raise HTTPException(404, "Item não encontrado")
    mime = _PREVIEW_MIME.get(os.path.splitext(caminho)[1].lower())
    if mime:
        return FileResponse(caminho, media_type=mime, headers=_PREVIEW_HDRS)
    return FileResponse(caminho, media_type="application/octet-stream",
                        filename=os.path.basename(caminho), headers=_PREVIEW_HDRS)

@app.post("/api/storage/{cat_id}/delete")
async def api_storage_delete(request: Request, cat_id: str, ids: str = Form(...)):
    """Apaga itens escolhidos. `ids` vem separado por \\n (nome de arquivo
    pode conter vírgula)."""
    _require_admin(request)
    lista = [i for i in (ids or "").split("\n") if i.strip()]
    if not lista:
        raise HTTPException(400, "Nenhum item informado")
    try:
        if cat_id == "sobras":
            res = storage.apagar_sobras(lista)
        else:
            res = storage.apagar(cat_id, lista)
            _storage_sincronizar_catalogos(cat_id, lista)
    except KeyError:
        raise HTTPException(404, "Categoria desconhecida")
    return res

@app.post("/api/storage/{cat_id}/clear")
async def api_storage_clear(request: Request, cat_id: str):
    """Esvazia uma categoria inteira — oferecido só para as regeneráveis."""
    _require_admin(request)
    cfg = storage.CATEGORIAS.get(cat_id)
    if not cfg:
        raise HTTPException(404, "Categoria desconhecida")
    if not cfg["regeneravel"]:
        raise HTTPException(400, "Esta categoria guarda conteúdo seu — "
                                 "apague item por item.")
    return storage.limpar_categoria(cat_id)

# ── Assinaturas (acompanhar canais/perfis) ─────────────────────
# Assina um canal/perfil e o poller traz o que sai de novo, já mandando para o
# mesmo pipeline de download/transcrição do app. A lógica de agendamento e o
# store vivem em subscriptions.py; aqui ficam só os "descobridores" (que sabem
# listar o conteúdo de cada rede) e as rotas.

def _discover_youtube(target: str, limit: int) -> list:
    """Lista os vídeos mais recentes de um canal/playlist do YouTube.

    Usa o yt-dlp em modo raso (extract_flat): não baixa nada, só lê a listagem —
    é barato e aceita qualquer forma de URL (@handle, /channel/, /c/, playlist).
    """
    if not YT_DLP_OK:
        raise RuntimeError("yt-dlp não está instalado")
    url = target
    # Numa URL de canal, a raiz devolve as abas (vídeos, shorts, lives) como
    # playlists aninhadas. Apontar direto para /videos dá a lista limpa.
    if re.search(r"youtube\.com/(@[\w.-]+|c/[\w.-]+|channel/[\w-]+|user/[\w.-]+)/?$", url):
        url = url.rstrip("/") + "/videos"
    opts = {
        "quiet": True, "nocolor": True, "skip_download": True,
        "extract_flat": "in_playlist", "playlistend": max(1, int(limit)),
    }
    if _host_allows_cookies(url):
        opts["cookiesfrombrowser"] = ("chrome",)
    with _block_internal_egress(), yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    out = []
    for e in (info or {}).get("entries") or []:
        if not isinstance(e, dict):
            continue
        vid = e.get("id")
        if not vid:
            continue
        out.append({
            "id": f"youtube:{vid}",
            "url": e.get("url") or f"https://www.youtube.com/watch?v={vid}",
            "title": e.get("title") or vid,
        })
    return out

def _make_social_discover(platform: str):
    """Descobridor para IG/TikTok/Facebook: reusa a interceptação do ego-lite,
    que é o que já funciona para essas redes (o yt-dlp não dá conta)."""
    def _discover(target: str, limit: int) -> list:
        if not (SOCIAL_OK and SOCIAL_MULTI_OK):
            raise RuntimeError("módulo de redes sociais indisponível")
        res = social_intercept.collect(platform, target, max_items=max(1, int(limit)))
        ds = social_core.load_dataset(res["path"])
        out = []
        for r in ds.get("rows") or []:
            code, link = r.get("code"), r.get("url")
            if not code or not link:
                continue
            out.append({"id": f"{platform}:{code}", "url": link,
                        "title": (r.get("caption") or "")[:80] or code})
        return out
    return _discover

def _subs_kickoff_transcribe(url: str, model: str, language: str, folder: str) -> None:
    """Ponte para o pipeline de transcrição (o poller não conhece as rotas)."""
    url = _validate_media_url(url)
    _validate_transcribe_params(model, "transcribe")
    _kickoff_url_transcription(url, model, language, "transcribe", False, folder,
                               visibility=VIS_PRIVATE)

def _subs_kickoff_download(url: str, folder: str) -> None:
    url = _validate_media_url(url)
    # `folder` era recebido e descartado: assinatura em modo "só baixar" ignorava
    # a pasta de destino escolhida no cadastro.
    if folder:
        _ensure_folder_tree(folder)
    _kickoff_download_only(url, "video", "best", visibility=VIS_PRIVATE,
                           folder=folder or "")

def _configure_subscriptions() -> None:
    subscriptions.configure(
        discover={
            "youtube":   _discover_youtube,
            "instagram": _make_social_discover("instagram"),
            "tiktok":    _make_social_discover("tiktok"),
            "facebook":  _make_social_discover("facebook"),
        },
        kickoff_transcribe=_subs_kickoff_transcribe,
        kickoff_download=_subs_kickoff_download,
        log=lambda msg: print(msg),
    )

@app.get("/api/subscriptions")
async def api_subscriptions(request: Request):
    """Assinaturas são ferramenta de administração: baixam sozinhas para o
    acervo e usam a sessão logada do ego-lite. Só o admin."""
    _require_admin(request)
    return {"subscriptions": subscriptions.list_subscriptions(),
            "platforms": list(subscriptions.PLATFORMS),
            "poller_running": True}

@app.post("/api/subscriptions")
async def api_subscriptions_add(request: Request,
                                platform: str = Form(...),
                                target: str = Form(...),
                                label: str = Form(""),
                                auto_transcribe: str = Form("true"),
                                model: str = Form("turbo"),
                                language: str = Form("pt"),
                                folder: str = Form(""),
                                interval_hours: float = Form(6.0),
                                max_per_check: int = Form(5),
                                initial_import: int = Form(0)):
    _require_admin(request)
    if auto_transcribe == "true":
        _validate_transcribe_params(model, "transcribe")
    folder = _validate_folder_name(folder) if folder else ""
    _ensure_folder_tree(folder)
    try:
        return subscriptions.add_subscription(
            platform, target, label=label,
            auto_transcribe=(auto_transcribe == "true"),
            model=model, language=language, folder=folder,
            interval_hours=interval_hours, max_per_check=max_per_check,
            initial_import=initial_import)
    except ValueError as e:
        raise HTTPException(400, str(e))

@app.post("/api/subscriptions/{sub_id}")
async def api_subscriptions_update(request: Request, sub_id: str,
                                   label: str = Form(None),
                                   auto_transcribe: str = Form(None),
                                   model: str = Form(None),
                                   language: str = Form(None),
                                   folder: str = Form(None),
                                   interval_hours: str = Form(None),
                                   max_per_check: str = Form(None),
                                   paused: str = Form(None)):
    _require_admin(request)
    changes: dict = {}
    if label is not None:           changes["label"] = label
    if auto_transcribe is not None: changes["auto_transcribe"] = auto_transcribe == "true"
    if model is not None:
        _validate_transcribe_params(model, "transcribe")
        changes["model"] = model
    if language is not None:        changes["language"] = language
    if folder is not None:
        changes["folder"] = _validate_folder_name(folder) if folder else ""
        _ensure_folder_tree(changes["folder"])
    if interval_hours is not None:  changes["interval_hours"] = float(interval_hours)
    if max_per_check is not None:   changes["max_per_check"] = int(max_per_check)
    if paused is not None:          changes["paused"] = paused == "true"
    try:
        return subscriptions.update_subscription(sub_id, **changes)
    except KeyError:
        raise HTTPException(404, "Assinatura não encontrada")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))

@app.delete("/api/subscriptions/{sub_id}")
async def api_subscriptions_delete(request: Request, sub_id: str):
    _require_admin(request)
    if not subscriptions.remove_subscription(sub_id):
        raise HTTPException(404, "Assinatura não encontrada")
    return {"ok": True}

@app.post("/api/subscriptions/{sub_id}/download-latest")
async def api_subscriptions_download_latest(request: Request, sub_id: str,
                                            quantidade: int = Form(5)):
    """Baixa agora os N mais recentes do canal, sem esperar sair novidade."""
    _require_admin(request)
    if not subscriptions._get(sub_id):
        raise HTTPException(404, "Assinatura não encontrada")
    # Em thread: a coleta abre o navegador nas redes sociais e demora.
    threading.Thread(
        target=lambda: subscriptions.download_latest(sub_id, quantidade),
        daemon=True).start()
    return {"ok": True, "message": f"Buscando os {quantidade} mais recentes…"}

@app.post("/api/subscriptions/{sub_id}/check")
async def api_subscriptions_check(request: Request, sub_id: str):
    """Checa agora, sem esperar o intervalo. Roda em thread: a coleta pode
    demorar (abre o navegador nas redes sociais) e não pode travar o request."""
    _require_admin(request)
    if not subscriptions._get(sub_id):
        raise HTTPException(404, "Assinatura não encontrada")
    threading.Thread(
        target=lambda: subscriptions.check_subscription(sub_id, force=True),
        daemon=True).start()
    return {"ok": True, "message": "Checagem iniciada — o resultado aparece aqui em instantes."}

# ── Carrosséis ─────────────────────────────────────────────────
# A lógica mora no pacote carousel/; aqui ficam só as rotas (finas) e os
# adaptadores que ligam o pacote ao pipeline do app (Whisper, downloads, SSRF).
# v2: /api/carousel* vale para admin e equipe. Cada carrossel tem dono (o papel
# que criou); a equipe só enxerga os dela, o admin enxerga todos. Quem não pode
# ver recebe 404 (não revela que o id existe). As chaves de IA nunca saem daqui.
# Os jobs de carrossel NÃO usam _tasks — senão apareceriam como tarefas
# fantasmas em /api/active-tasks.

_CAR_MAX_IMAGE_BYTES = 25 * 1024 * 1024     # foto, avatar e asset enviados
_CAR_MAX_CREATE_JOBS = 3                    # jobs de IA paga ao mesmo tempo (criar + imagens), por papel
_CAR_MAX_TEXT_CHARS  = 200_000
_CAR_MAX_PHOTOS      = carousel_source.MAX_PHOTOS
_CAR_AUDIO_EXTS      = tuple(carousel_source.AUDIO_EXTS) + tuple(carousel_source.VIDEO_EXTS)  # webm/mp4 da gravação
_CAR_MIME_EXT        = {"audio/webm": ".webm", "audio/mp4": ".m4a", "audio/ogg": ".ogg",
                        "audio/mpeg": ".mp3", "audio/wav": ".wav", "audio/x-wav": ".wav",
                        "video/webm": ".webm", "video/mp4": ".mp4", "video/quicktime": ".mov"}
_CAR_MSG_SEM_IMAGEM  = ("A IA de imagens ainda não está configurada. O administrador ativa em "
                        "Configurações de IA.")
_CAR_WHISPER_ORDER   = ("tiny", "base", "small", "medium", "large-v3", "large-v3-turbo", "turbo", "mlx-turbo")


def _car_scrub(msg) -> str:
    """Tira chaves de qualquer texto que vá para a resposta (as do SDK e as reais do ambiente)."""
    out = carousel_llm.sanitize(msg if msg is not None else "")
    chaves = [carousel_config.anthropic_key(), carousel_config.gamma_key()]
    try:
        chaves += [carousel_aiconfig.key_for(b) for b in carousel_aiconfig.BLOCKS]
    except Exception:  # noqa: BLE001 — config ilegível: segue com as do ambiente
        pass
    for k in chaves:
        if k and len(k) >= 8:
            out = out.replace(k, "***")
    return out


# ── adaptadores: o pacote não importa o whisper-app, recebe estas funções ──
def _carousel_transcribe(path, model, lang, on_sub=None):
    """Vídeo ou áudio -> texto. O Whisper lê o áudio do vídeo direto pelo ffmpeg
    (é o que /api/transcribe já faz com uploads de vídeo), sem extração à parte."""
    try:
        _validate_transcribe_params(model, "transcribe")
    except HTTPException as e:
        raise ValueError(str(e.detail)) from None
    ok, motivo = _media_utilizavel(path)
    if not ok:
        raise ValueError(f"Não consegui ler a mídia: {motivo}.")
    with _transcribe_sem:
        if on_sub:
            on_sub("Transcrevendo…")
        res = _transcribe_one(path, _load_model(model), lang or "auto", "transcribe")
    # Trechos com minutagem: a aba Fonte do editor mostra e deixa "Usar no slide".
    segs = [{"start": float(sg.get("start") or 0), "text": (sg.get("text") or "").strip()}
            for sg in ((res.get("json_data") or {}).get("segments") or [])
            if (sg.get("text") or "").strip()]
    return {"text": (res.get("text") or "").strip(), "segments": segs,
            "duration": float(res.get("duration_secs") or 0)}


def _carousel_download_social(url, dest):
    """Link de rede social (IG/TikTok/FB/X) via medialink. O carrossel já segura
    _download_sem em volta desta chamada — não pegar de novo aqui."""
    if not SOCIAL_MULTI_OK:
        raise RuntimeError("O download de redes sociais não está disponível nesta instalação.")
    with _block_internal_egress():   # redirecionamento do yt-dlp não escapa para a rede interna
        res = social_medialink.download_all(url, dest=dest, audio_only=False,
                                            extras={"metadata": True})
    files = [f for f in (res.get("files") or [res.get("file")]) if f and os.path.isfile(f)]
    row = res.get("row") or {}
    return {"files": files, "title": res.get("title") or "",
            "extras": res.get("extras") or {}, "caption": row.get("caption") or ""}


def _carousel_download_generic(url, dest):
    """Outros sites (YouTube etc.) via yt-dlp + cascata do download_engine.
    Segura o _download_sem aqui dentro (só o caminho social é envolvido de fora)."""
    if not YT_DLP_OK:
        raise RuntimeError("yt-dlp não instalado.")
    os.makedirs(dest, exist_ok=True)
    opts = _build_ydl_opts(url, lambda d: None)
    opts.update({
        "outtmpl": os.path.join(dest, "%(id)s.%(ext)s"),
        "format": _seletor_de_formato(True, "best"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "writeinfojson": False,
    })

    def _limpar():
        for f in os.listdir(dest):
            _safe_remove(os.path.join(dest, f))

    with _download_sem, _block_internal_egress():
        info, _motor = download_engine.run_with_fallback(
            url, opts, yt_dlp.YoutubeDL, on_before_retry=_limpar,
            log=lambda m: print(f"[download_engine] {m}"))
    files = [os.path.join(dest, f) for f in sorted(os.listdir(dest))
             if not f.endswith((".part", ".ytdl", ".json"))]
    info = info or {}
    return {"files": files, "title": info.get("title") or "",
            "caption": info.get("description") or ""}


def _carousel_validate_url(url):
    try:
        return _validate_media_url(url)
    except HTTPException as e:
        raise ValueError(str(e.detail)) from None


def _carousel_load_transcript(filename):
    """Texto de uma transcrição que já está na Biblioteca."""
    try:
        _safe_filename(filename)
    except HTTPException as e:
        raise ValueError(str(e.detail)) from None
    texto = ((_load_result_files(filename) or {}).get("text") or "").strip()
    if not texto:
        raise ValueError("Transcrição não encontrada na biblioteca.")
    return texto


def _configure_carousel() -> None:
    carousel.configure(
        transcribe=_carousel_transcribe,
        download_social=_carousel_download_social,
        download_generic=_carousel_download_generic,
        is_social_url=_is_social_dl_url,
        validate_url=_carousel_validate_url,
        load_transcript=_carousel_load_transcript,
        download_sem=_download_sem,
    )


# ── helpers das rotas ──────────────────────────────────────────
def _car_can_see(doc: dict, role: str) -> bool:
    return role == auth.ROLE_ADMIN or carousel_store.owner_of(doc) == role


def _car_access(request: Request) -> None:
    """Dependência do router: exige sessão e, nas rotas com {cid}, que o papel
    seja dono do carrossel (admin vê todos). Carrossel na lixeira só é visível
    para restaurar."""
    role = _role_of(request)
    cid = request.path_params.get("cid")
    if cid is None:
        return
    # Lixeira só é visível na rota de restaurar — comparada pelo caminho exato,
    # não por sufixo (que também casaria com /{cid}/assets/restore).
    restaurar = request.url.path.rstrip("/") == f"/api/carousel/{cid}/restore"
    doc = _car_doc(cid, allow_deleted=restaurar)
    if not _car_can_see(doc, role):
        raise HTTPException(404, "Carrossel não encontrado.")


_car_router = APIRouter(prefix="/api/carousel", dependencies=[Depends(_car_access)])
# Compartilhamento: qualquer sessão logada (admin ou equipe), só leitura.
_car_share_router = APIRouter(prefix="/api/carousel-share")
# Identidades ("Quem assina"): por papel.
_car_ident_router = APIRouter(prefix="/api/carousel-identities")


def _car_doc(cid: str, allow_deleted: bool = False) -> dict:
    if not _carousel_valid_cid(cid):          # também barra traversal
        raise HTTPException(404, "Carrossel não encontrado.")
    doc = carousel_store.get(cid)
    if doc is None or (doc.get("deleted_at") and not allow_deleted):
        raise HTTPException(404, "Carrossel não encontrado.")
    return doc


def _car_with_identity(doc: dict) -> dict:
    """Documento como o front e o render usam: identidade resolvida pela referência."""
    out = dict(doc)
    try:
        out["identity"] = carousel_identities.resolve(doc)
    except Exception:  # noqa: BLE001 — sem identidade legível, o slide sai sem autor
        out["identity"] = {"id": None, "name": "", "handle": "", "avatar": None}
    out["owner"] = carousel_store.owner_of(doc)
    return out


# Dono dos jobs de criação (o carrossel ainda não existe quando o job começa).
_car_job_owner: dict = {}
_car_slots_lock = threading.Lock()
_car_slots: dict = {}                       # vagas reservadas (criações em upload) -> papel


def _car_active_ai_jobs(role: str) -> int:
    """Jobs de IA paga rodando para o papel (criação e imagens) + vagas reservadas."""
    rodando = sum(1 for jid, dono in list(_car_job_owner.items())
                  if dono == role and (carousel_jobs.get(jid) or {}).get("status") == "running")
    return rodando + sum(1 for dono in _car_slots.values() if dono == role)


def _car_reserve_slot(role: str) -> str:
    with _car_slots_lock:
        if _car_active_ai_jobs(role) >= _CAR_MAX_CREATE_JOBS:
            raise HTTPException(429, "Já há carrosséis sendo criados ou gerando imagens. "
                                     "Espere um terminar para começar outro.")
        vaga = uuid.uuid4().hex
        _car_slots[vaga] = role
        return vaga


def _car_release_slot(vaga: str) -> None:
    with _car_slots_lock:
        _car_slots.pop(vaga, None)


def _car_job_check(job_id: str, request: Request) -> dict:
    j = carousel_jobs.get(job_id)
    role = _role_of(request)
    if not j:
        raise HTTPException(404, "Tarefa não encontrada.")
    dono = _car_job_owner.get(job_id)
    if dono is None and j.get("carousel_id"):
        d = carousel_store.get(j["carousel_id"])
        dono = carousel_store.owner_of(d) if d else None
    if role != auth.ROLE_ADMIN and dono != role:
        raise HTTPException(404, "Tarefa não encontrada.")
    return j


def _car_asset_file(cid: str, name: str) -> str:
    try:
        path = carousel_store.asset_path(cid, name)
    except (ValueError, KeyError):
        path = None
    if not path:
        raise HTTPException(404, "Imagem não encontrada.")
    return path


def _car_asset_response(path: str) -> FileResponse:
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400",
                                       "X-Content-Type-Options": "nosniff"})


async def _car_save_upload(upload, dest_path: str, cap: int) -> int:
    """Grava o upload em streaming, com teto (mesmo padrão de /api/transcribe)."""
    size = 0
    try:
        with open(dest_path, "wb") as f:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > cap:
                    raise HTTPException(413, f"Arquivo excede o limite de {cap // (1024 * 1024)} MB")
                f.write(chunk)
    except HTTPException:
        _safe_remove(dest_path)
        raise
    except Exception as e:  # noqa: BLE001
        _safe_remove(dest_path)
        _log_interno("carousel-upload", e)
        raise HTTPException(500, "Erro ao salvar o upload. Detalhes no log do servidor.")
    return size


def _car_ext(upload, allowed) -> str:
    ext = os.path.splitext(upload.filename or "")[1].lower()
    if not ext:
        ext = _CAR_MIME_EXT.get((getattr(upload, "content_type", "") or "").split(";")[0].strip().lower(), "")
    if ext not in allowed:
        raise HTTPException(400, f"Tipo de arquivo não aceito: {upload.filename or 'sem nome'}.")
    return ext


def _car_has(upload) -> bool:
    return upload is not None and bool(getattr(upload, "filename", ""))


_CAR_MAX_SYNC_AI = 3            # chamadas de IA síncronas (aba IA do editor) ao mesmo tempo, por papel
_car_sync_ai: dict = {}
_car_sync_ai_lock = threading.Lock()


async def _car_ai(fn, *args, **kw):
    """Roda uma operação de IA (bloqueante) fora do loop e traduz as falhas em HTTP.

    Conta contra um teto por papel: essas chamadas não passam pelo
    _CAR_MAX_CREATE_JOBS e cada uma segura uma thread do pool compartilhado
    durante a chamada paga à IA."""
    role = next((getattr(a, "user", None) for a in list(args) + list(kw.values())
                 if isinstance(a, carousel_ai.TextAI)), None) or "admin"
    with _car_sync_ai_lock:
        if _car_sync_ai.get(role, 0) >= _CAR_MAX_SYNC_AI:
            raise HTTPException(429, "Já há pedidos de IA em andamento. Espere um terminar.")
        _car_sync_ai[role] = _car_sync_ai.get(role, 0) + 1
    try:
        return await _car_ai_run(fn, *args, **kw)
    finally:
        with _car_sync_ai_lock:
            _car_sync_ai[role] = max(0, _car_sync_ai.get(role, 1) - 1)


async def _car_ai_run(fn, *args, **kw):
    try:
        return await run_in_threadpool(fn, *args, **kw)
    except carousel_llm.LLMError as e:
        raise HTTPException(getattr(e, "http_status", 502),
                            _car_scrub(e) or "Falha ao falar com a IA.")
    except carousel_ops.EditError as e:
        raise HTTPException(422, _car_scrub(e))
    except ValueError as e:      # resposta da IA fora do formato pedido (script.ScriptInvalid) etc.
        raise HTTPException(422, _car_scrub(e) or "A IA devolveu uma resposta inutilizável.")
    except KeyError:
        raise HTTPException(404, "Slide não encontrado.")
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"[carrosséis] falha inesperada na IA: {type(e).__name__}")
        raise HTTPException(500, "Erro inesperado ao falar com a IA.")


def _car_job_view(j: dict) -> dict:
    return {"id": j["id"], "status": j["status"], "steps": j["steps"], "sub": j["sub"],
            "elapsed": j["elapsed"], "carousel_id": j["carousel_id"],
            "error": _car_scrub(j["error"]) if j["error"] else None,
            "warnings": [_car_scrub(w) for w in j["warnings"]],
            "result": j["result"]}


_car_render_cache: tuple = (0.0, None)      # (quando, (ok, motivo)) — o teste do render é caro


def _car_render_module():
    """carousel.render, importado sob demanda. None se ainda/mais não existe."""
    try:
        import importlib
        return importlib.import_module("carousel.render")
    except ImportError:
        return None


def _car_render_status() -> tuple:
    global _car_render_cache
    ts, val = _car_render_cache
    if val is not None and time.time() - ts < 20:
        return val
    mod = _car_render_module()
    if mod is None:
        val = (False, "A exportação de imagens não está disponível nesta instalação.")
    else:
        try:
            val = mod.render_available()
        except Exception as e:  # noqa: BLE001
            val = (False, f"Falha ao verificar a exportação: {type(e).__name__}")
    _car_render_cache = (time.time(), val)
    return val


def _car_public_view(doc: dict) -> dict:
    """O que o link compartilhado mostra: sem usage, origem, análise, dono nem token."""
    doc = _car_with_identity(doc)
    out = {k: v for k, v in doc.items()
           if k not in ("usage", "source", "analysis", "error", "image_progress", "generated",
                        "owner", "identity_id", "deleted_at",
                        # iguais ao que a cópia por link já remove (store._PRIVATE_FIELDS)
                        "score", "source_carousel_id")}
    out["share"] = {"enabled": True}
    return out


# ── config / lista / criar ─────────────────────────────────────
@_car_router.get("/config")
async def api_carousel_config(request: Request):
    ok, reason = await run_in_threadpool(_car_render_status)
    ai_status = await run_in_threadpool(carousel_ai.status)
    provider = carousel_images.get_provider()
    st = carousel_config.status()
    fake_llm = (os.environ.get("CARROSSEL_LLM") or "").strip().lower() == "fake"
    pref = {m: i for i, m in enumerate(_CAR_WHISPER_ORDER)}
    return {
        **carousel_styles.public_config(),
        "anthropic": bool(st["anthropic"] or fake_llm),
        "gamma": bool(provider.available()),
        "render": {"ok": bool(ok), "reason": None if ok else (reason or "Exportação indisponível.")},
        "llm_model": st["model"],
        "whisper_models": sorted(_VALID_MODELS, key=lambda m: (pref.get(m, 99), m)),
        "max_photos": _CAR_MAX_PHOTOS,
        "image_provider": provider.name,
        "ai_status": ai_status,          # sem chave: só ok/provedor/modelo de cada IA
        "role": _role_of(request),
    }


@_car_router.get("/ai-status")
async def api_carousel_ai_status():
    return await run_in_threadpool(carousel_ai.status)


@_car_router.get("")
async def api_carousel_list(request: Request):
    role = _role_of(request)
    itens = carousel_store.list_summaries(owner=None if role == auth.ROLE_ADMIN else role)
    for it in itens:
        it["identity"] = carousel_identities.resolve(it)
    return itens


@_car_router.post("", status_code=202)
async def api_carousel_create(
    request:          Request,
    reel_url:         str = Form(""),
    text:             str = Form(""),
    video:            UploadFile | None = File(None),
    audio:            UploadFile | None = File(None),
    photos:           list[UploadFile] = File(default=[]),
    avatar:           UploadFile | None = File(None),
    name:             str = Form(""),
    handle:           str = Form(""),
    style:            str = Form("editorial"),
    format:           str = Form("4:5"),
    image_source:     str = Form("print"),
    language:         str = Form("pt-BR"),
    whisper_model:    str = Form("turbo"),
    whisper_language: str = Form("pt"),
    transcript_from:  str = Form(""),
    source_type:      str = Form(""),
    notes:            str = Form(""),
    tone:             str = Form("educativo"),
    identity_id:      str = Form(""),
):
    # ── validação barata, antes de gravar qualquer byte ──
    if style not in carousel_styles.STYLES:
        raise HTTPException(400, "Estilo inválido.")
    if format not in carousel_styles.FORMATS:
        raise HTTPException(400, "Formato inválido.")
    if image_source not in carousel_source.IMAGE_SOURCES:
        raise HTTPException(400, "Origem de imagem inválida.")
    if image_source == "ai" and not carousel_ai.image("Fotos na criação", "admin").available():
        raise HTTPException(400, _CAR_MSG_SEM_IMAGEM)
    _validate_transcribe_params(whisper_model, "transcribe")
    if not re.fullmatch(r"auto|[a-z]{2,3}(-[A-Za-z]{2,4})?", whisper_language or ""):
        raise HTTPException(400, "Idioma da transcrição inválido.")
    if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?", language or ""):
        raise HTTPException(400, "Idioma do carrossel inválido.")
    if len(text) > _CAR_MAX_TEXT_CHARS:
        raise HTTPException(400, f"O texto passa de {_CAR_MAX_TEXT_CHARS} caracteres.")
    if len(notes) > _CAR_MAX_TEXT_CHARS:
        raise HTTPException(400, f"As anotações passam de {_CAR_MAX_TEXT_CHARS} caracteres.")
    if tone not in carousel_styles.TONES:
        raise HTTPException(400, "Tom inválido.")
    if source_type and source_type not in ("link", "video", "audio", "text", "photos"):
        raise HTTPException(400, "Origem do conteúdo inválida.")
    role = _role_of(request)
    name, handle = name.strip()[:100], handle.strip()[:60]
    # Quem assina: a identidade escolhida (do próprio papel). Sem ela, nome/@ soltos (cliente
    # antigo) viram/encontram uma identidade; sem nada, vale a padrão.
    identity_id = identity_id.strip()
    if identity_id:
        ident = carousel_identities.get(identity_id)
        if not ident or ident.get("owner") != role:
            raise HTTPException(400, "Identidade inválida.")
    elif name:
        try:
            achada = next((i for i in carousel_identities.list_for(role)
                           if i["name"] == name and i["handle"] == carousel_identities.clean_handle(handle)), None)
            identity_id = (achada or carousel_identities.create(role, name, handle))["id"]
        except carousel_identities.IdentityError as e:
            raise HTTPException(400, str(e))
    else:
        identity_id = carousel_identities.ensure_default(role)["id"]
    reel_url = reel_url.strip()
    if reel_url:
        reel_url = _validate_media_url(reel_url)       # SSRF + esquema (400)
    transcript_from = transcript_from.strip()
    if transcript_from:
        try:
            _safe_filename(transcript_from)
            _require_file_access(transcript_from, request)   # equipe: só transcrição pública
            _carousel_load_transcript(transcript_from)
        except HTTPException:
            raise HTTPException(400, "Transcrição não encontrada na biblioteca.")
        except ValueError as e:
            raise HTTPException(400, str(e))
    fotos = [p for p in (photos or []) if _car_has(p)]
    if len(fotos) > _CAR_MAX_PHOTOS:
        raise HTTPException(400, f"No máximo {_CAR_MAX_PHOTOS} fotos.")
    tem_video, tem_audio = _car_has(video), _car_has(audio)
    if not (reel_url or text.strip() or tem_video or tem_audio or fotos or transcript_from):
        raise HTTPException(400, "Envie um link, um texto, um vídeo, um áudio ou fotos.")

    # Reserva a vaga já aqui (antes dos uploads, que cedem o loop): sem isso, vários POSTs
    # em paralelo passariam todos pela checagem antes de algum registrar o job.
    vaga = _car_reserve_slot(role)
    # ── uploads: streaming com teto, numa pasta temporária que o job apaga ──
    tmp = tempfile.mkdtemp(prefix=".up_", dir=carousel_store.base_dir())
    try:
        video_path = audio_path = avatar_path = None
        if tem_video:
            video_path = os.path.join(tmp, "video" + _car_ext(video, carousel_source.VIDEO_EXTS))
            await _car_save_upload(video, video_path, MAX_UPLOAD_BYTES)
        if tem_audio:
            audio_path = os.path.join(tmp, "audio" + _car_ext(audio, _CAR_AUDIO_EXTS))
            await _car_save_upload(audio, audio_path, MAX_UPLOAD_BYTES)
        photo_paths = []
        for i, up in enumerate(fotos, 1):
            raw = os.path.join(tmp, f"photo-{i:02d}.raw")
            await _car_save_upload(up, raw, _CAR_MAX_IMAGE_BYTES)
            photo_paths.append(_car_finalize_image(raw))
        if _car_has(avatar):
            raw = os.path.join(tmp, "avatar.raw")
            await _car_save_upload(avatar, raw, _CAR_MAX_IMAGE_BYTES)
            avatar_path = _car_finalize_image(raw)
        req = carousel_source.CreateRequest(
            reel_url=reel_url, text=text, video_path=video_path, audio_path=audio_path,
            photo_paths=photo_paths, avatar_path=avatar_path, name=name, handle=handle,
            style=style, format=format, image_source=image_source, language=language,
            whisper_model=whisper_model, whisper_language=whisper_language,
            transcript_from=transcript_from or None, user=role, tone=tone, notes=notes.strip(),
            identity_id=identity_id, source_type=source_type,
            file_name=os.path.basename((video.filename if tem_video else (audio.filename if tem_audio else "")) or "")[:200])

        def _target(job):
            try:
                return _carousel_run_create(job, req)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

        job_id = carousel_jobs.start("create", _target)
        _car_job_owner[job_id] = role
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    finally:
        _car_release_slot(vaga)            # daqui em diante quem conta é o job registrado
    # O id do carrossel só nasce dentro do job (depois do roteiro): o front
    # acompanha por /job/{job_id} e abre o editor com job.carousel_id.
    return {"id": None, "job_id": job_id}


def _car_finalize_image(raw_path: str) -> str:
    """Confere os magic bytes e dá ao arquivo a extensão real. 400 se não for imagem."""
    with open(raw_path, "rb") as fh:
        ext = carousel_store.sniff_image(fh.read(16))
    if ext is None:
        _safe_remove(raw_path)
        raise HTTPException(400, "O arquivo enviado não é uma imagem PNG, JPEG, WebP ou GIF.")
    final = os.path.splitext(raw_path)[0] + "." + ext
    os.replace(raw_path, final)
    return final


# ── job ────────────────────────────────────────────────────────
@_car_router.get("/job/{job_id}")
async def api_carousel_job(job_id: str, request: Request):
    return _car_job_view(_car_job_check(job_id, request))


@_car_router.post("/job/{job_id}/cancel")
async def api_carousel_job_cancel(job_id: str, request: Request):
    _car_job_check(job_id, request)
    return {"ok": bool(carousel_jobs.cancel(job_id))}


# ── CRUD ───────────────────────────────────────────────────────
@_car_router.get("/{cid}")
async def api_carousel_get(cid: str):
    return _car_with_identity(_car_doc(cid))


@_car_router.put("/{cid}")
async def api_carousel_put(cid: str, payload: CarouselUpdate):
    doc = _car_doc(cid)
    if payload.identity_id is not None:
        ident = carousel_identities.get(payload.identity_id)
        if not ident or ident.get("owner") != carousel_store.owner_of(doc):
            raise HTTPException(400, "Identidade inválida.")
    try:
        version = carousel_store.update(cid, payload)
    except carousel_store.VersionConflict as e:
        return JSONResponse({"detail": "Este carrossel foi alterado em outra janela.",
                             "version": e.current}, status_code=409)
    except KeyError:
        raise HTTPException(404, "Carrossel não encontrado.")
    except ValueError as e:
        raise HTTPException(400, _car_scrub(e))
    doc = carousel_store.get(cid) or {}
    return {"version": version, "updated_at": doc.get("updated_at")}


@_car_router.delete("/{cid}")
async def api_carousel_delete(cid: str):
    """Vai para a lixeira (o toast oferece Desfazer; some de vez em 7 dias)."""
    doc = _car_doc(cid)
    if doc.get("status") in carousel_store.STALE_STATUSES:
        raise HTTPException(409, "Este carrossel ainda está sendo gerado. Cancele ou aguarde.")
    quando = carousel_store.soft_delete(cid)
    return {"ok": True, "deleted_at": quando}


@_car_router.post("/{cid}/restore")
async def api_carousel_restore(cid: str):
    carousel_store.restore(cid)
    return {"ok": True}


@_car_router.post("/{cid}/duplicate")
async def api_carousel_duplicate(cid: str, request: Request):
    _car_doc(cid)
    try:
        return {"id": carousel_store.duplicate(cid, owner=_role_of(request))}
    except KeyError:
        raise HTTPException(404, "Carrossel não encontrado.")


# ── fonte (origem + transcrição) ───────────────────────────────
def _car_read_input(cid: str, nome: str) -> str:
    try:
        with open(os.path.join(carousel_store.inputs_dir(cid), nome), encoding="utf-8") as fh:
            return fh.read()
    except (OSError, KeyError):
        return ""


@_car_router.get("/{cid}/fonte")
async def api_carousel_fonte(cid: str):
    """Aba Fonte do editor (não aparece no link compartilhado)."""
    doc = _car_doc(cid)
    src = dict(doc.get("source") or {})
    segs = []
    raw = _car_read_input(cid, "segments.json")
    if raw:
        try:
            segs = [{"start": float(x.get("start") or 0), "text": str(x.get("text") or "").strip()}
                    for x in json.loads(raw) if isinstance(x, dict) and str(x.get("text") or "").strip()]
        except (ValueError, TypeError):
            segs = []
    texto = _car_read_input(cid, "transcript.txt")
    if not texto and segs:
        texto = " ".join(x["text"] for x in segs)
    if not src.get("type"):            # carrossel anterior ao v2: deduz pela lista de entradas
        kinds = src.get("kinds") or []
        src["type"] = next((k for k in ("link", "video", "audio", "photos", "text") if k in kinds),
                           "link" if src.get("reel_url") else "text")
        if src["type"] == "link" and not src.get("url"):
            src["url"] = src.get("reel_url") or ""
    src.setdefault("imported_at", doc.get("created_at"))
    if src.get("type") == "text" and not src.get("text"):
        src["text"] = _car_read_input(cid, "texto.txt")
    return {
        "source": src,
        "transcript": {"text": texto, "segments": segs, "words": len(texto.split())},
        "notes": src.get("notes") or "",
        "generated": doc.get("generated") or {},
        "created_at": doc.get("created_at"),
    }


# ── assets ─────────────────────────────────────────────────────
_CAR_ASSET_KINDS = (("frame-", "frame"), ("up-", "upload"), ("ai-", "ai"), ("avatar-", "avatar"))


@_car_router.get("/{cid}/assets")
async def api_carousel_assets(cid: str):
    _car_doc(cid)
    out = []
    for nome in carousel_store.list_assets(cid):
        kind = next((k for pre, k in _CAR_ASSET_KINDS if nome.startswith(pre)), "upload")
        out.append({"name": nome, "kind": kind})
    return out


@_car_router.post("/{cid}/assets")
async def api_carousel_asset_upload(cid: str, file: UploadFile = File(...),
                                    kind: str = Form("upload")):
    _car_doc(cid)
    if kind not in ("upload", "avatar"):
        raise HTTPException(400, "Tipo de imagem inválido.")
    tmp = tempfile.mkdtemp(prefix=".asset_", dir=carousel_store.base_dir())
    try:
        raw = os.path.join(tmp, "up.raw")
        await _car_save_upload(file, raw, _CAR_MAX_IMAGE_BYTES)
        with open(raw, "rb") as fh:
            data = fh.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ext = carousel_store.sniff_image(data)
    if ext is None:
        raise HTTPException(400, "O arquivo enviado não é uma imagem PNG, JPEG, WebP ou GIF.")
    try:
        nome = carousel_store.save_asset(cid, data, "up" if kind == "upload" else "avatar", ext)
    except ValueError as e:
        raise HTTPException(400, _car_scrub(e))
    return {"name": nome}


@_car_router.get("/{cid}/assets/{name}")
async def api_carousel_asset(cid: str, name: str):
    _car_doc(cid)
    return _car_asset_response(_car_asset_file(cid, name))


# ── quadros do vídeo ───────────────────────────────────────────
class _CarFramesBody(BaseModel):
    count: int = 3


def _car_video_of(cid: str):
    d = carousel_store.inputs_dir(cid)
    for f in sorted(os.listdir(d)):
        if f.startswith("video.") and os.path.splitext(f)[1].lower() in carousel_source.VIDEO_EXTS:
            return os.path.join(d, f)
    return None


_CAR_MAX_FRAMES_JOBS = 2        # extrações de quadros (ffmpeg) ao mesmo tempo, por papel
_car_frames_owner: dict = {}


@_car_router.post("/{cid}/frames", status_code=202)
async def api_carousel_frames(cid: str, body: _CarFramesBody | None = None):
    doc = _car_doc(cid)
    dono = carousel_store.owner_of(doc)
    rodando = sum(1 for jid, r in list(_car_frames_owner.items())
                  if r == dono and (carousel_jobs.get(jid) or {}).get("status") == "running")
    if rodando >= _CAR_MAX_FRAMES_JOBS:
        raise HTTPException(429, "Já há quadros sendo extraídos. Espere terminar.")
    video = _car_video_of(cid)
    if not video:
        raise HTTPException(400, "Este carrossel não tem vídeo para extrair quadros.")
    count = max(1, min(3, (body.count if body else 3)))

    def _target(job):
        job.set_steps([("frames", "Extraindo quadros do vídeo"), ("salvar", "Salvando os quadros")])
        job.step("frames")
        tmp = tempfile.mkdtemp(prefix=".frames_", dir=carousel_store.base_dir())
        try:
            frs = carousel_frames.extract_best(video, tmp, k=count)
            job.step("salvar")
            nomes = []
            for fr in frs:
                with open(os.path.join(tmp, fr["name"]), "rb") as fh:
                    # nome novo a cada vez: o navegador cacheia assets por 24h
                    nomes.append(carousel_store.save_asset(cid, fh.read(), "frame", "jpg"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        def fn(d):
            slides = d.get("slides") or []
            alvo = dict(zip(carousel_styles.distribute(len(slides), len(nomes)), nomes))
            for i, sl in enumerate(slides):
                des = sl.get("design")
                if not isinstance(des, dict):
                    des = sl["design"] = {}
                if i in alvo:
                    sl["image"] = alvo[i]
                    des["imageOffsetY"] = 50
                    if des.get("imageMode") == "none":
                        des.pop("imageMode")
                elif str(sl.get("image") or "").startswith("frame-"):
                    sl["image"] = None
                    des["imageMode"] = "none"
        carousel_store.patch_server(cid, fn)
        return {"carousel_id": cid, "frames": nomes}

    jid = carousel_jobs.start("frames", _target, carousel_id=cid)
    _car_frames_owner[jid] = dono
    return {"job_id": jid}


# ── imagens por IA (Gamma) ─────────────────────────────────────
class _CarImagesBody(BaseModel):
    slide_ids: list[str] | None = None


class _CarBusy(Exception):
    pass


@_car_router.post("/{cid}/images/generate", status_code=202)
async def api_carousel_images_generate(cid: str, request: Request, body: _CarImagesBody | None = None):
    _car_doc(cid)
    role = _role_of(request)
    provider = carousel_ai.image("Gerar imagem no editor", role, cid)
    if not provider.available():
        raise HTTPException(503, _CAR_MSG_SEM_IMAGEM)
    vaga = _car_reserve_slot(role)
    slide_ids = body.slide_ids if body else None

    def _mark(d):
        if d.get("status") in carousel_store.STALE_STATUSES:
            raise _CarBusy()
        d["status"] = "gerando_imagens"
        d["image_progress"] = {"done": 0, "total": 0, "errors": 0}
    try:
        carousel_store.patch_server(cid, _mark)
    except _CarBusy:
        _car_release_slot(vaga)
        raise HTTPException(409, "Já há imagens sendo geradas neste carrossel.")

    def _target(job):
        job.set_steps([("gerar", "Gerando imagens dos slides")])
        job.step("gerar")
        try:
            return carousel_images.generate_missing(
                job, cid, get_doc=carousel_store.get, patch=carousel_store.patch_server,
                save_asset=lambda c, data, ext: carousel_store.save_asset(c, data, "ai", ext),
                slide_ids=slide_ids, provider=provider, prompt_fn=carousel_script.image_prompt)
        except Exception as e:  # noqa: BLE001
            msg = _car_scrub(e) or type(e).__name__

            def fn(d):
                d["status"] = "pronto"
                p = dict(d.get("image_progress") or {})
                p["error"] = msg
                d["image_progress"] = p
            try:
                carousel_store.patch_server(cid, fn)
            except Exception:  # noqa: BLE001
                pass
            raise

    try:
        jid = carousel_jobs.start("images", _target, carousel_id=cid)
        _car_job_owner[jid] = role
        return {"job_id": jid}
    except BaseException:
        carousel_store.patch_server(cid, lambda d: d.update(status="pronto"))
        raise
    finally:
        _car_release_slot(vaga)


# ── edição por IA (não gravam, exceto score) ───────────────────
class _CarRewriteBody(BaseModel):
    slide_id: str
    action: str
    tone: str | None = None
    instruction: str | None = None


class _CarTranslateBody(BaseModel):
    language: str


class _CarCaptionBody(BaseModel):
    tone: str = "curta"


def _car_llm(feature: str, request: Request, cid: str):
    """IA de texto configurada pelo admin; cada chamada vira um evento de uso."""
    return carousel_ai.text(feature, _role_of(request), cid)


class _CarOptimizeBody(BaseModel):
    tone: str | None = None


@_car_router.post("/{cid}/ai/rewrite")
async def api_carousel_ai_rewrite(cid: str, body: _CarRewriteBody, request: Request):
    doc = _car_doc(cid)
    out, _usage = await _car_ai(carousel_ops.rewrite, doc, body.slide_id, body.action,
                                body.tone, body.instruction, llm=_car_llm("Ações da aba IA", request, cid))
    return out


@_car_router.post("/{cid}/ai/translate")
async def api_carousel_ai_translate(cid: str, body: _CarTranslateBody, request: Request):
    doc = _car_doc(cid)
    out, _usage = await _car_ai(carousel_ops.translate, doc, body.language,
                                llm=_car_llm("Reescrever carrossel", request, cid))
    return out


@_car_router.post("/{cid}/ai/covers")
async def api_carousel_ai_covers(cid: str, request: Request):
    doc = _car_doc(cid)
    out, _usage = await _car_ai(carousel_ops.covers, doc, llm=_car_llm("Capas alternativas", request, cid))
    return out


@_car_router.post("/{cid}/ai/score")
async def api_carousel_ai_score(cid: str, request: Request):
    """Nota por IA (legado; a v2 calcula o score no navegador). Grava no carrossel."""
    doc = _car_doc(cid)
    out, _usage = await _car_ai(carousel_ops.score, doc, llm=_car_llm("Ações da aba IA", request, cid))
    try:
        novo = carousel_store.patch_server(cid, lambda d: d.__setitem__("score", out))
    except KeyError:
        raise HTTPException(404, "Carrossel não encontrado.")
    return {**out, "version": novo["version"]}


@_car_router.post("/{cid}/ai/optimize")
async def api_carousel_ai_optimize(cid: str, request: Request, body: _CarOptimizeBody | None = None):
    """"Otimizar carrossel" e "Tom do carrossel": o prompt do roteiro do admin sobre a fonte,
    com a mesma quantidade de slides. Não grava: o editor aplica (com Desfazer)."""
    doc = dict(_car_doc(cid))
    tone = body.tone if body else None
    if tone is not None:
        if tone not in carousel_styles.TONES:
            raise HTTPException(400, "Tom inválido.")
        doc["tone"] = tone
    feature = "Reescrever carrossel"
    out, _usage = await _car_ai(carousel_script.optimize, doc, None, _car_llm(feature, request, cid))
    return out


@_car_router.post("/{cid}/ai/caption")
async def api_carousel_ai_caption(cid: str, body: _CarCaptionBody, request: Request):
    """Legenda pelo prompt de legenda do admin: Curta · História · Direta."""
    if body.tone not in ("curta", "historia", "direta"):
        raise HTTPException(400, "Formato de legenda inválido.")
    doc = _car_with_identity(_car_doc(cid))
    out, _usage, _final = await _car_ai(carousel_script.caption, doc, body.tone,
                                        _car_llm("Legenda", request, cid),
                                        transcricao=carousel_script.source_text(doc))
    return {"caption": out.get("legenda", ""), "hashtags": out.get("hashtags", [])}


# ── exportar ───────────────────────────────────────────────────
async def _car_export_response(cid: str, doc: dict, fmt: str, ratio: str, slide: str):
    """fmt=zip: todos os slides em PNG 1080 px + legenda.txt; png/jpg: um slide (ou o zip,
    sem `slide`, por compatibilidade); pdf: um slide por página. Usa o Ego Browser (render.py)."""
    fmt = (fmt or "zip").lower()
    if fmt not in ("zip", "png", "jpg", "pdf"):
        raise HTTPException(400, "Formato de arquivo inválido (use zip, png ou pdf).")
    if ratio and ratio not in carousel_styles.FORMATS:
        raise HTTPException(400, "Formato de slide inválido.")
    mod = _car_render_module()
    if mod is None:
        raise HTTPException(503, "A exportação de imagens não está disponível nesta instalação.")
    ok, reason = await run_in_threadpool(mod.render_available)
    if not ok:
        raise HTTPException(503, reason or "A exportação de imagens não está disponível.")

    def resolver(name):
        try:
            path = carousel_store.asset_path(cid, name)
        except (ValueError, KeyError):
            return None
        if not path:
            return None
        with open(path, "rb") as fh:
            return fh.read()

    doc = _car_with_identity(doc)          # o slide exportado mostra o nome/@ atual da identidade
    slug = carousel_styles.slugify(doc.get("title") or "")
    try:
        if fmt == "pdf":
            pdf = await run_in_threadpool(mod.export_pdf, doc, resolver, ratio or None)
            return Response(pdf, media_type="application/pdf", headers={
                "Content-Disposition": f'attachment; filename="{slug}.pdf"', "Cache-Control": "no-store"})
        if slide:
            img = "jpg" if fmt == "jpg" else "png"
            ids = [s.get("id") for s in doc.get("slides") or []]
            if slide not in ids:
                raise HTTPException(404, "Slide não encontrado.")
            shots = await run_in_threadpool(mod.render_slides, doc, resolver, [slide], img, ratio or None)
            if not shots:
                raise HTTPException(404, "Slide não encontrado.")
            n = ids.index(slide) + 1
            mime = "image/png" if img == "png" else "image/jpeg"
            return Response(shots[0][1], media_type=mime, headers={
                "Content-Disposition": f'attachment; filename="{slug}-{n:02d}.{img}"',
                "Cache-Control": "no-store"})
        img = "jpg" if fmt == "jpg" else "png"
        tmp = await run_in_threadpool(mod.export_zip, doc, resolver, img, ratio or None)
    except mod.RenderError as e:
        raise HTTPException(502, _car_scrub(e) or "Falha ao exportar o carrossel.")
    return FileResponse(tmp, media_type="application/zip", filename=f"{slug}.zip",
                        background=BackgroundTask(_safe_remove, tmp))


@_car_router.get("/{cid}/export")
async def api_carousel_export(cid: str, fmt: str = "zip", format: str = "", slide: str = ""):
    doc = _car_doc(cid)
    return await _car_export_response(cid, doc, fmt, format, slide)


# ── compartilhar ───────────────────────────────────────────────
class _CarShareBody(BaseModel):
    enabled: bool


@_car_router.post("/{cid}/share")
async def api_carousel_share(cid: str, body: _CarShareBody):
    _car_doc(cid)
    try:
        r = carousel_store.share_enable(cid, body.enabled)
    except KeyError:
        raise HTTPException(404, "Carrossel não encontrado.")
    return {"enabled": r["enabled"], "token": r["token"],
            "url": f"/c/{r['token']}" if r["token"] else None}


def _car_shared(token: str) -> dict:
    doc = carousel_store.by_share_token(token)
    if not doc:
        raise HTTPException(404, "Link inválido ou desativado.")
    return doc


@_car_share_router.get("/{token}")
async def api_carousel_share_get(token: str):
    return _car_public_view(_car_shared(token))


@_car_share_router.post("/{token}/copy")
async def api_carousel_share_copy(token: str, request: Request):
    """"Duplicar para mim": a cópia é de quem clicou e assina com a identidade
    padrão dele (a do dono original é de outro papel)."""
    role = _role_of(request)
    doc = _car_shared(token)
    try:
        new_id = carousel_store.duplicate(doc["id"], owner=role, public_only=True)
        carousel_store.bump_share_copies(doc["id"])
    except KeyError:
        raise HTTPException(404, "Link inválido ou desativado.")
    if carousel_store.owner_of(doc) != role:
        padrao = carousel_identities.ensure_default(role)["id"]
        carousel_store.patch_server(new_id, lambda d: d.update(identity_id=padrao))
    return {"id": new_id}


@_car_share_router.get("/{token}/assets/{name}")
async def api_carousel_share_asset(token: str, name: str):
    doc = _car_shared(token)
    usados = {s.get("image") for s in doc.get("slides") or [] if isinstance(s, dict)}
    usados |= {(doc.get(k) or {}).get("avatar") for k in ("collab", "identity") if isinstance(doc.get(k), dict)}
    if name not in usados:                    # quadros/fotos que não estão nos slides ficam de fora
        raise HTTPException(404, "Imagem não encontrada.")
    return _car_asset_response(_car_asset_file(doc["id"], name))


@_car_share_router.get("/{token}/export")
async def api_carousel_share_export(token: str, fmt: str = "zip", format: str = "", slide: str = ""):
    doc = _car_shared(token)
    return await _car_export_response(doc["id"], doc, fmt, format, slide)


# ── identidades ────────────────────────────────────────────────
class _CarIdentBody(BaseModel):
    name: str = ""
    handle: str = ""
    is_default: bool = False


class _CarIdentPatch(BaseModel):
    name: str | None = None
    handle: str | None = None
    is_default: bool | None = None


class _CarIdentDelete(BaseModel):
    reassign_to: str


def _car_ident_owner(request: Request, owner: str = "") -> str:
    """Papel cujas identidades se gerencia. O admin pode pedir as da equipe
    (?owner=public) para escolher a identidade de um carrossel dela."""
    role = _role_of(request)
    if owner and owner != role:
        if role != auth.ROLE_ADMIN or owner not in carousel_identities.OWNERS:
            raise HTTPException(403, "Apenas o administrador pode fazer isso.")
        return owner
    return role


def _car_ident_call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except carousel_identities.IdentityError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "Identidade não encontrada.")


@_car_ident_router.get("")
async def api_carousel_identities(request: Request, owner: str = ""):
    return carousel_identities.list_for(_car_ident_owner(request, owner))


@_car_ident_router.post("")
async def api_carousel_identity_create(body: _CarIdentBody, request: Request, owner: str = ""):
    return _car_ident_call(carousel_identities.create, _car_ident_owner(request, owner),
                           body.name, body.handle, body.is_default)


@_car_ident_router.patch("/{iid}")
async def api_carousel_identity_patch(iid: str, body: _CarIdentPatch, request: Request,
                                      owner: str = ""):
    return _car_ident_call(carousel_identities.update, _car_ident_owner(request, owner), iid,
                           name=body.name, handle=body.handle, is_default=body.is_default)


@_car_ident_router.delete("/{iid}")
async def api_carousel_identity_delete(iid: str, body: _CarIdentDelete, request: Request,
                                       owner: str = ""):
    moved = await run_in_threadpool(_car_ident_call, carousel_identities.delete,
                                    _car_ident_owner(request, owner), iid, body.reassign_to)
    return {"ok": True, "moved": moved}


# ── Configurações de IA (só admin; o middleware também fecha o prefixo) ──
_car_admin_router = APIRouter(prefix="/api/admin/ia", dependencies=[Depends(_require_admin)])


class _CarConnBody(BaseModel):
    bloco: str
    provider: str
    model: str | None = None
    key: str | None = None
    url: str | None = None


class _CarPromptTestBody(BaseModel):
    campo: str
    prompt: str = Field("", max_length=20000)
    carousel_id: str
    tom: str | None = None
    formato_legenda: str | None = None
    compare: bool = False
    draft_block: dict | None = None


@_car_admin_router.get("")
async def api_admin_ia_get():
    return JSONResponse(await run_in_threadpool(carousel_aiconfig.public_view), headers=_NO_STORE)


@_car_admin_router.put("")
async def api_admin_ia_put(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "Configuração inválida.")
    try:
        out = await run_in_threadpool(carousel_aiconfig.save, payload, "admin")
    except carousel_aiconfig.ConfigError as e:
        raise HTTPException(400, str(e))
    return JSONResponse(out, headers=_NO_STORE)


@_car_admin_router.post("/testar-conexao")
async def api_admin_ia_test_connection(body: _CarConnBody):
    try:
        return await run_in_threadpool(carousel_ai.test_connection, body.bloco, body.provider,
                                       body.model, body.key, body.url)
    except ValueError as e:
        raise HTTPException(400, str(e))


@_car_admin_router.post("/testar-prompt")
async def api_admin_ia_test_prompt(body: _CarPromptTestBody):
    """Roda o prompt do RASCUNHO (sem salvar) sobre um carrossel existente. Imagem: só monta
    os prompts finais (não gera nem gasta crédito). Cada chamada conta como "Teste de prompt"."""
    if body.campo not in ("script", "caption", "image"):
        raise HTTPException(400, "Campo inválido.")
    doc = _car_with_identity(_car_doc(body.carousel_id))
    cfg = carousel_aiconfig.get()
    salvo = {"script": (cfg.get("text") or {}).get("script_prompt"),
             "caption": (cfg.get("text") or {}).get("caption_prompt"),
             "image": (cfg.get("image") or {}).get("prompt")}[body.campo] or ""

    def _rodar(prompt):
        llm = carousel_ai.text("Teste de prompt", "admin", doc["id"])
        return carousel_script.test_prompt(body.campo, prompt, doc, body.tom, body.formato_legenda, llm)

    try:
        out = await run_in_threadpool(_rodar, body.prompt)
        if body.compare and body.campo != "image" and salvo.strip() and salvo != body.prompt:
            out["compare"] = await run_in_threadpool(_rodar, salvo)
    except ValueError as e:
        raise HTTPException(400, _car_scrub(e))
    except carousel_llm.LLMError as e:
        raise HTTPException(getattr(e, "http_status", 502), _car_scrub(e) or "Falha ao falar com a IA.")
    out["unknown_vars"] = carousel_aiconfig.unknown_vars(body.prompt, body.campo)
    return out


@_car_admin_router.get("/uso")
async def api_admin_ia_usage(dias: int = 30, user: str = "", ai: str = "", feature: str = ""):
    try:
        out = await run_in_threadpool(carousel_usage.report, dias, user or None, ai or None, feature or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return JSONResponse(out, headers=_NO_STORE)


app.include_router(_car_router)
app.include_router(_car_share_router)
app.include_router(_car_ident_router)
app.include_router(_car_admin_router)


# ═══════════════════════════════════════════════════════════════
#  VÍDEOS SALVOS — reels do IG/TikTok/FB transcritos e organizados
# ═══════════════════════════════════════════════════════════════
# Dados no banco SQLite de videos/ (.whisper_data/videos/videos.db), arquivos de
# cada vídeo em .whisper_data/videos/media/<id>/ e um .md por vídeo na pasta da
# biblioteca. Admin e equipe usam (cada papel vê os próprios vídeos e coleções;
# o admin vê todos). Categorias e configurações do módulo: só o admin edita.
_VS_MAX_PROCESSING = 3          # links processando ao mesmo tempo, por papel
_vs_job_owner: dict = {}


def _videos_download(url, dest):
    """Adaptador do download para o pacote videos (o pacote segura o _download_sem)."""
    if not SOCIAL_MULTI_OK:
        raise RuntimeError("O download de redes sociais não está disponível nesta instalação.")
    with _block_internal_egress():   # redirecionamento do yt-dlp não escapa para a rede interna
        res = social_medialink.download_all(url, dest=dest, audio_only=False,
                                            extras={"metadata": True})
    files = [f for f in (res.get("files") or [res.get("file")]) if f and os.path.isfile(f)]
    row = res.get("row") or {}
    return {"files": files, "title": res.get("title") or row.get("title") or "",
            "caption": row.get("caption") or "", "author": _videos_author(dest, row),
            "duration": row.get("duration_s") or 0}


def _videos_author(dest, row) -> str:
    """@ do perfil. No Instagram o uploader_id do yt-dlp é numérico; o nome de usuário
    vem em `channel` no .info.json gravado ao lado do vídeo."""
    info = {}
    try:
        for f in os.listdir(dest):
            if f.endswith(".info.json"):
                with open(os.path.join(dest, f), encoding="utf-8") as fh:
                    info = json.load(fh) or {}
                break
    except (OSError, ValueError):
        info = {}
    for cand in (info.get("channel"), info.get("uploader_id"), row.get("username"), info.get("uploader")):
        c = str(cand or "").strip().lstrip("@")
        if c and not c.isdigit() and " " not in c:
            return c
    return str(row.get("username") or "").strip()


def _configure_videos() -> None:
    videos.configure(download=_videos_download, validate_url=_carousel_validate_url,
                     download_sem=_download_sem)


def _vs_owner_filter(role: str):
    """None = todos (admin)."""
    return None if role == auth.ROLE_ADMIN else role


def _vs_video_or_404(vid: int, request: Request) -> dict:
    role = _role_of(request)
    v = videos_repo.get_video(vid)
    if v is None or (role != auth.ROLE_ADMIN and v["owner"] != role):
        raise HTTPException(404, "Vídeo não encontrado.")
    return v


def _vs_collection_or_404(col_id: int, request: Request) -> None:
    if videos_repo.collection_owner(col_id) != _role_of(request):
        raise HTTPException(404, "Coleção não encontrada.")


def _vs_invalid(e: Exception):
    raise HTTPException(400, str(e)) from None


def _vs_sync_md(vid: int) -> None:
    """Regrava o .md depois de uma mudança; falha de disco não desfaz a mudança no banco."""
    try:
        videos_md.sync(vid)
    except Exception as exc:   # noqa: BLE001
        print(f"[vídeos salvos] .md do vídeo {vid} não foi gravado: {type(exc).__name__}")


def _vs_ai_status() -> dict:
    st = carousel_ai.status()
    return {"text": st.get("text") or {}, "transcribe": st.get("transcribe") or {}}


def _vs_start_job(kind: str, vid: int, role: str, target) -> str:
    jid = carousel_jobs.start(kind, target, carousel_id=f"video-{vid}")
    _vs_job_owner[jid] = role
    with videos_db.write() as c:
        c.execute("UPDATE videos SET job_id = ? WHERE id = ?", (jid, vid))
    return jid


def _vs_count_processing(role: str) -> int:
    """Trabalho ativo do papel: vídeos em "processing" MAIS jobs de reanálise
    rodando (que nunca marcam "processing"). Todas as rotas que começam um job
    — add, retry e reanalyze — contam contra o mesmo teto, senão retry/reanalyze
    furavam o limite."""
    n = sum(1 for v in videos_repo.list_videos(role) if v["state"] == "processing")
    for jid, dono in list(_vs_job_owner.items()):
        j = carousel_jobs.get(jid) or {}
        if (dono == role and j.get("status") == "running"
                and str(j.get("carousel_id") or "").startswith("video-")
                and j.get("kind") == "video-reanalyze"):
            n += 1
    return n


def _vs_check_cap(role: str) -> None:
    if _vs_count_processing(role) >= _VS_MAX_PROCESSING:
        raise HTTPException(429, "Já há vídeos sendo processados. Espere um terminar.")


# ── Fila de processamento ──────────────────────────────────────
# Links entram como "queued"; o despachante passa para "processing" enquanto o
# papel tiver vaga (_VS_MAX_PROCESSING ao mesmo tempo) e chama de novo sempre que
# um vídeo termina. Assim dá para colar 30 links de uma vez sem estourar o teto
# de downloads/transcrições/IA nem precisar ficar reenviando.
_VS_MAX_QUEUE = 200            # fila + processando, por papel
_VS_BATCH_MAX = 50             # links por envio em lote
_vs_dispatch_lock = threading.Lock()


def _vs_start_pipeline(vid: int, url: str, owner: str) -> str:
    def _target(job):
        try:
            return videos_pipeline.run(job, vid, url, owner)
        finally:
            # o vídeo já saiu de "processing": abre a vaga para o próximo da fila.
            # Roda aqui, dentro do job, e não numa thread solta: quem espera o job
            # (desligamento, testes) também espera o despacho.
            _vs_dispatch(owner)
    return _vs_start_job("video", vid, owner, _target)


def _vs_dispatch(owner: "str | None" = None) -> None:
    """Põe para rodar os próximos da fila enquanto houver vaga. Nunca levanta."""
    try:
        with _vs_dispatch_lock:
            donos = [owner] if owner else videos_repo.owners_with_queue()
            for dono in donos:
                vagas = _VS_MAX_PROCESSING - _vs_count_processing(dono)
                for item in videos_repo.next_queued(dono, vagas):
                    if not videos_repo.claim(item["id"]):
                        continue
                    try:
                        _vs_start_pipeline(item["id"], item["url"], dono)
                    except Exception as exc:   # noqa: BLE001 — não deixa preso em "processing"
                        videos_repo.set_state(item["id"], "error",
                                              f"Não deu para começar: {type(exc).__name__}")
    except Exception as exc:   # noqa: BLE001 — o despachante não pode derrubar a rota
        print(f"[vídeos salvos] despachante falhou: {type(exc).__name__}: {exc}")


def _vs_room(role: str) -> int:
    c = videos_repo.queue_counts(role)
    return max(0, _VS_MAX_QUEUE - c["queued"] - c["processing"])


def _vs_norm_url(raw: str) -> str:
    url = (raw or "").strip().rstrip(").,;'\"]>")
    if url and not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    return url


class VSAdd(BaseModel):
    url: str = Field(..., max_length=2000)


class VSBatch(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=50)
    collection_id: "int | None" = None
    new_collection: "str | None" = Field(None, max_length=120)


class VSPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: "str | None" = None
    favorite: "bool | None" = None
    is_new: "bool | None" = None
    title: "str | None" = Field(None, max_length=200)
    category_id: "int | str | None" = None


class VSBulkPatch(BaseModel):
    """Campos que fazem sentido para vários vídeos de uma vez (título é de um vídeo só)."""
    model_config = ConfigDict(extra="forbid")
    status: "str | None" = None
    favorite: "bool | None" = None
    is_new: "bool | None" = None
    category_id: "int | str | None" = None


class VSExport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(..., min_length=1, max_length=2000)
    format: str = Field("md", pattern="^(md|zip)$")


class VSBulk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(..., min_length=1, max_length=1000)
    action: str = Field(..., pattern="^(patch|delete|add_to_collection|remove_from_collection|retry)$")
    patch: "VSBulkPatch | None" = None
    collection_id: "int | None" = None


# o módulo usa `from __future__ import annotations` e é carregado por caminho nos testes:
# a referência ao modelo aninhado é resolvida aqui, sem depender de sys.modules
VSBulk.model_rebuild(_types_namespace={"VSBulkPatch": VSBulkPatch})


class VSCategory(BaseModel):
    name: str = Field(..., max_length=120)
    description: str = Field("", max_length=1000)
    hue: "int | None" = Field(None, ge=0, le=360)


class VSCategoryPatch(BaseModel):
    name: "str | None" = Field(None, max_length=120)
    description: "str | None" = Field(None, max_length=1000)
    hue: "int | None" = Field(None, ge=0, le=360)


class VSCategoryRestore(BaseModel):
    category: dict
    video_ids: list = []


class VSCollection(BaseModel):
    name: str = Field(..., max_length=120)


class VSSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: "str | None" = Field(None, max_length=4000)
    language: "str | None" = Field(None, max_length=10)
    storage_path: "str | None" = Field(None, max_length=1000)
    file_pattern: "str | None" = Field(None, max_length=300)


_vs_router = APIRouter(prefix="/api/videos-salvos")


@_vs_router.get("")
async def api_vs_bootstrap(request: Request):
    """Tudo o que a tela precisa para abrir: vídeos (sem transcrição), categorias,
    coleções do papel, status da IA e, para o admin, as configurações."""
    role = _role_of(request)

    def _ler():
        return {
            "videos": videos_repo.list_videos(_vs_owner_filter(role)),
            "categories": videos_repo.list_categories(),
            "collections": videos_repo.list_collections(role),
            "settings": videos_repo.get_settings() if role == auth.ROLE_ADMIN else None,
            "ai": _vs_ai_status(),
            "role": "admin" if role == auth.ROLE_ADMIN else "public",
        }
    return await run_in_threadpool(_ler)


@_vs_router.get("/search")
async def api_vs_search(request: Request, q: str = Query("", max_length=200)):
    role = _role_of(request)
    hits = await run_in_threadpool(videos_repo.search, _vs_owner_filter(role), q)
    return {"q": q, "hits": {str(k): v for k, v in hits.items()}}


@_vs_router.post("")
async def api_vs_add(body: VSAdd, request: Request):
    role = _role_of(request)
    url = (body.url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    if videos_repo.detect_platform(url) is None:
        raise HTTPException(400, "Cole um link do Instagram, TikTok ou Facebook.")
    try:
        _carousel_validate_url(url)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    existente = videos_repo.find_by_key(role, videos_repo.url_key(url))
    if existente is not None:
        return JSONResponse({"detail": "Este vídeo já está na sua biblioteca.",
                             "video_id": existente, "duplicate": True}, status_code=409)
    if _vs_room(role) <= 0:
        raise HTTPException(429, f"A fila já tem {_VS_MAX_QUEUE} vídeos. Espere alguns terminarem.")
    try:
        vid = videos_repo.create_processing(role, url, state="queued")
    except videos_repo.Duplicate as e:
        return JSONResponse({"detail": "Este vídeo já está na sua biblioteca.",
                             "video_id": e.video_id, "duplicate": True}, status_code=409)
    except videos_repo.Invalid as e:
        _vs_invalid(e)
    _vs_dispatch(role)
    v = videos_repo.get_video(vid) or {}
    return {"video_id": vid, "job_id": v.get("job_id") if v.get("state") == "processing" else None,
            "queued": v.get("state") == "queued"}


@_vs_router.post("/batch")
async def api_vs_batch(body: VSBatch, request: Request):
    """Vários links de uma vez: cada um vira um vídeo na fila e é baixado,
    transcrito, lido pela IA e categorizado na sua vez. Opcionalmente todos
    (inclusive os que já estavam na biblioteca) entram numa coleção."""
    role = _role_of(request)
    # coleção primeiro: erro aqui não pode deixar metade dos links na fila
    col_id = None
    if body.new_collection and body.new_collection.strip():
        nome = body.new_collection.strip()
        existente = next((c for c in videos_repo.list_collections(role)
                          if c["name"].lower() == nome.lower()), None)
        if existente:
            col_id = existente["id"]
        else:
            try:
                col_id = videos_repo.create_collection(role, nome)["id"]
            except videos_repo.Invalid as e:
                _vs_invalid(e)
    elif body.collection_id is not None:
        _vs_collection_or_404(body.collection_id, request)
        col_id = body.collection_id

    vistos: dict = {}
    pedidos = []
    for raw in body.urls:
        url = _vs_norm_url(raw)
        if not url:
            continue
        if videos_repo.detect_platform(url) is None:
            pedidos.append({"url": raw, "status": "invalid",
                            "detail": "Não é um link do Instagram, TikTok ou Facebook."})
            continue
        chave = videos_repo.url_key(url)
        if chave in vistos:
            continue                                   # repetido no mesmo envio
        vistos[chave] = True
        pedidos.append({"url": url, "status": "pending", "key": chave})

    def _validar(itens):                               # DNS fora do loop async
        for it in itens:
            if it["status"] != "pending":
                continue
            try:
                _carousel_validate_url(it["url"])
            except ValueError as e:
                it.update(status="invalid", detail=str(e))
    await run_in_threadpool(_validar, pedidos)

    vaga = _vs_room(role)
    criados = []
    for it in pedidos:
        if it["status"] != "pending":
            continue
        existente = videos_repo.find_by_key(role, it["key"])
        if existente is not None:
            it.update(status="duplicate", video_id=existente,
                      detail="Já estava na sua biblioteca.")
            continue
        if vaga <= 0:
            it.update(status="full", detail=f"Fila cheia ({_VS_MAX_QUEUE}). Envie de novo depois.")
            continue
        try:
            vid = videos_repo.create_processing(role, it["url"], state="queued")
        except videos_repo.Duplicate as e:
            it.update(status="duplicate", video_id=e.video_id, detail="Já estava na sua biblioteca.")
            continue
        except videos_repo.Invalid as e:
            it.update(status="invalid", detail=str(e))
            continue
        vaga -= 1
        criados.append(vid)
        it.update(status="queued", video_id=vid)

    if col_id is not None:
        for it in pedidos:
            if it.get("video_id"):
                videos_repo.set_in_collection(col_id, it["video_id"], True)
                if it["status"] == "duplicate":      # já pronto: o .md passa a citar a coleção
                    await run_in_threadpool(_vs_sync_md, it["video_id"])
    _vs_dispatch(role)
    for it in pedidos:
        it.pop("key", None)
    return {"results": pedidos, "collection_id": col_id,
            "queued": sum(1 for it in pedidos if it["status"] == "queued"),
            "duplicates": sum(1 for it in pedidos if it["status"] == "duplicate"),
            "invalid": sum(1 for it in pedidos if it["status"] in ("invalid", "full"))}


@_vs_router.post("/bulk")
async def api_vs_bulk(body: VSBulk, request: Request):
    """Ação em lote nos vídeos selecionados na tela: mudar categoria/status/favorito, pôr ou
    tirar de uma coleção, tentar de novo os que deram erro, excluir. Cada id passa pela
    mesma regra de dono das rotas de um vídeo só; o que não pôde ser feito volta com o motivo."""
    ids = list(dict.fromkeys(body.ids))
    campos = body.patch.model_dump(exclude_unset=True) if body.patch else {}
    if body.action == "patch" and not campos:
        raise HTTPException(400, "Nada para mudar.")
    if body.action in ("add_to_collection", "remove_from_collection"):
        if body.collection_id is None:
            raise HTTPException(400, "Escolha a coleção.")
        _vs_collection_or_404(body.collection_id, request)
    if body.action == "patch" and "category_id" in campos and campos["category_id"] not in ("", None):
        try:
            cid = int(campos["category_id"])
        except (TypeError, ValueError):
            raise HTTPException(400, "Categoria inválida.") from None
        if videos_repo.get_category(cid) is None:
            raise HTTPException(400, "Categoria não encontrada.")

    def _fazer() -> tuple[list, list, set]:
        feitos, falhas, md, donos = [], [], set(), set()
        for vid in ids:
            try:
                v = _vs_video_or_404(vid, request)
            except HTTPException:
                falhas.append({"id": vid, "detail": "Vídeo não encontrado."})
                continue
            try:
                if body.action == "patch":
                    videos_repo.patch_video(vid, campos)
                    if set(campos) - {"is_new"}:
                        md.add(vid)
                elif body.action == "add_to_collection":
                    videos_repo.set_in_collection(body.collection_id, vid, True)
                    md.add(vid)
                elif body.action == "remove_from_collection":
                    videos_repo.set_in_collection(body.collection_id, vid, False)
                    md.add(vid)
                elif body.action == "retry":
                    if v["state"] != "error":
                        falhas.append({"id": vid, "detail": "Só vídeo com erro é processado de novo."})
                        continue
                    if _vs_room(v["owner"]) <= 0:
                        falhas.append({"id": vid, "detail": f"A fila já tem {_VS_MAX_QUEUE} vídeos."})
                        continue
                    videos_repo.set_state(vid, "queued")
                    donos.add(v["owner"])
                elif body.action == "delete":
                    job = carousel_jobs.get(v.get("job_id") or "") or {}
                    if v["state"] == "processing" or job.get("status") == "running":
                        if v.get("job_id"):
                            carousel_jobs.cancel(v["job_id"])
                        falhas.append({"id": vid, "detail": "Estava processando: cancelamento pedido, exclua de novo daqui a pouco."})
                        continue
                    apagado = videos_repo.delete_video(vid)
                    if apagado:
                        videos_md.remove_for(apagado.get("md_path"))
                        videos_pipeline.remove_media(vid)
                feitos.append(vid)
            except videos_repo.NotFound:
                falhas.append({"id": vid, "detail": "Vídeo não encontrado."})
            except videos_repo.Invalid as e:
                falhas.append({"id": vid, "detail": str(e)})
        for vid in md:
            _vs_sync_md(vid)
        return feitos, falhas, donos

    # em thread: centenas de UPDATEs e .md no disco não podem parar o laço de eventos
    feitos, falhas, donos = await run_in_threadpool(_fazer)
    for dono in donos:
        _vs_dispatch(dono)
    return {"ok": True, "done": feitos, "failed": falhas}


@_vs_router.post("/export")
async def api_vs_export(body: VSExport, request: Request):
    """Os .md dos vídeos selecionados num arquivo só (format=md, também usado no "Copiar") ou
    num .zip com um .md por vídeo (format=zip), para entregar ao Claude. Vídeo de outro dono ou ainda sem transcrição (fila, processando, erro) fica de fora."""
    prontos = []
    for vid in dict.fromkeys(body.ids):
        try:
            v = _vs_video_or_404(vid, request)
        except HTTPException:
            continue
        if v["state"] == "ready":
            prontos.append(vid)
    if not prontos:
        raise HTTPException(400, "Nenhum dos vídeos selecionados está pronto (ainda sem transcrição).")
    nome = f"biblioteca-{time.strftime('%Y-%m-%d')}-{len(prontos)}-videos.{body.format}"
    if body.format == "zip":
        corpo, tipo = await run_in_threadpool(videos_md.bundle_zip, prontos), "application/zip"
    else:
        corpo, tipo = await run_in_threadpool(videos_md.bundle_md, prontos), "text/markdown; charset=utf-8"
    return Response(corpo, media_type=tipo,
                    headers={"Content-Disposition": f'attachment; filename="{nome}"',
                             "X-Exported": str(len(prontos)),
                             "X-Skipped": str(len(dict.fromkeys(body.ids)) - len(prontos))})


@_vs_router.post("/labels/normalize")
async def api_vs_labels_normalize(request: Request, apply: bool = False):
    """Junta as variantes de tags e ferramentas ("open-source"/"Open Source"/"opensource") na
    grafia mais usada. Sem ?apply=true só mostra o que faria. Só o admin: muda o acervo de todos."""
    _require_admin(request)
    rel = await run_in_threadpool(videos_repo.normalizar_rotulos, apply)
    if apply:
        def _md():
            for vid in rel["videos"]:
                _vs_sync_md(vid)
        await run_in_threadpool(_md)
    return {"applied": apply, **rel}


@_vs_router.get("/jobs/{job_id}")
async def api_vs_job(job_id: str, request: Request):
    role = _role_of(request)
    j = carousel_jobs.get(job_id)
    if not j or (role != auth.ROLE_ADMIN and _vs_job_owner.get(job_id) != role) \
            or not str(j.get("carousel_id") or "").startswith("video-"):
        raise HTTPException(404, "Tarefa não encontrada.")
    return {k: j.get(k) for k in ("id", "status", "steps", "sub", "elapsed", "error",
                                  "warnings", "result")}


@_vs_router.post("/jobs/{job_id}/cancel")
async def api_vs_job_cancel(job_id: str, request: Request):
    role = _role_of(request)
    j = carousel_jobs.get(job_id)
    if not j or (role != auth.ROLE_ADMIN and _vs_job_owner.get(job_id) != role) \
            or not str(j.get("carousel_id") or "").startswith("video-"):
        raise HTTPException(404, "Tarefa não encontrada.")
    return {"ok": bool(carousel_jobs.cancel(job_id))}


@_vs_router.get("/library.md")
async def api_vs_library_md(request: Request):
    role = _role_of(request)
    texto = await run_in_threadpool(videos_md.library_md, _vs_owner_filter(role))
    return Response(texto, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="library.md"'})


# ── categorias (leitura: todos; escrita: admin) ────────────────
@_vs_router.post("/categories")
async def api_vs_cat_create(body: VSCategory, request: Request):
    _require_admin(request)
    try:
        return videos_repo.create_category(body.name, body.description, body.hue)
    except videos_repo.Invalid as e:
        _vs_invalid(e)


@_vs_router.patch("/categories/{cat_id}")
async def api_vs_cat_update(cat_id: int, body: VSCategoryPatch, request: Request):
    _require_admin(request)
    try:
        cat = videos_repo.update_category(cat_id, body.name, body.description, body.hue)
    except videos_repo.NotFound:
        raise HTTPException(404, "Categoria não encontrada.") from None
    except videos_repo.Invalid as e:
        _vs_invalid(e)
    if body.name is not None:
        await run_in_threadpool(videos_md.sync_all)     # {category} pode estar no caminho
    return cat


@_vs_router.delete("/categories/{cat_id}")
async def api_vs_cat_delete(cat_id: int, request: Request):
    _require_admin(request)
    try:
        out = videos_repo.delete_category(cat_id)
    except videos_repo.NotFound:
        raise HTTPException(404, "Categoria não encontrada.") from None
    for vid in out["video_ids"]:
        await run_in_threadpool(_vs_sync_md, vid)
    return out


@_vs_router.post("/categories/restore")
async def api_vs_cat_restore(body: VSCategoryRestore, request: Request):
    _require_admin(request)
    try:
        cat = videos_repo.restore_category(body.category, body.video_ids)
    except videos_repo.Invalid as e:
        _vs_invalid(e)
    for vid in body.video_ids:
        if str(vid).isdigit():
            await run_in_threadpool(_vs_sync_md, int(vid))
    return cat


# ── coleções (por papel) ───────────────────────────────────────
@_vs_router.post("/collections")
async def api_vs_col_create(body: VSCollection, request: Request):
    try:
        return videos_repo.create_collection(_role_of(request), body.name)
    except videos_repo.Invalid as e:
        _vs_invalid(e)


@_vs_router.patch("/collections/{col_id}")
async def api_vs_col_rename(col_id: int, body: VSCollection, request: Request):
    _vs_collection_or_404(col_id, request)
    try:
        videos_repo.rename_collection(col_id, body.name)
    except videos_repo.Invalid as e:
        _vs_invalid(e)
    return {"ok": True}


@_vs_router.delete("/collections/{col_id}")
async def api_vs_col_delete(col_id: int, request: Request):
    _vs_collection_or_404(col_id, request)
    membros = next((c["video_ids"] for c in videos_repo.list_collections(_role_of(request))
                    if c["id"] == col_id), [])
    videos_repo.delete_collection(col_id)
    for vid in membros:              # o .md desses vídeos ainda citava a coleção apagada
        await run_in_threadpool(_vs_sync_md, vid)
    return {"ok": True}


@_vs_router.put("/collections/{col_id}/videos/{vid}")
async def api_vs_col_add(col_id: int, vid: int, request: Request):
    _vs_collection_or_404(col_id, request)
    _vs_video_or_404(vid, request)
    videos_repo.set_in_collection(col_id, vid, True)
    await run_in_threadpool(_vs_sync_md, vid)
    return {"ok": True}


@_vs_router.delete("/collections/{col_id}/videos/{vid}")
async def api_vs_col_remove(col_id: int, vid: int, request: Request):
    _vs_collection_or_404(col_id, request)
    _vs_video_or_404(vid, request)
    videos_repo.set_in_collection(col_id, vid, False)
    await run_in_threadpool(_vs_sync_md, vid)
    return {"ok": True}


# ── configurações do módulo (admin) ────────────────────────────
@_vs_router.get("/settings")
async def api_vs_settings(request: Request):
    _require_admin(request)
    settings = videos_repo.get_settings()
    arvore = await run_in_threadpool(videos_md.file_tree, None)
    return {"settings": settings, "storage_root": videos_md.storage_root(settings),
            "files": arvore["files"], "ai": _vs_ai_status(), "github": dict(videos_git.status)}


@_vs_router.put("/settings")
async def api_vs_settings_save(body: VSSettings, request: Request):
    _require_admin(request)
    antes = videos_repo.get_settings()
    raiz_antiga = videos_md.storage_root(antes)
    patch = body.model_dump(exclude_none=True)
    if "storage_path" in patch and patch["storage_path"].strip():
        alvo = os.path.abspath(os.path.expanduser(patch["storage_path"].strip()))
        try:
            os.makedirs(alvo, exist_ok=True)
            ok = os.access(alvo, os.W_OK)
        except OSError:
            ok = False
        if not ok:
            raise HTTPException(400, "Não consigo gravar nessa pasta do servidor.")
    try:
        novo = videos_repo.save_settings(patch)
    except videos_repo.Invalid as e:
        _vs_invalid(e)
    mudou_caminho = (videos_md.storage_root(novo) != raiz_antiga
                     or novo["file_pattern"] != antes["file_pattern"])
    movidos = 0
    if mudou_caminho:
        movidos = await run_in_threadpool(videos_md.sync_all, novo, raiz_antiga)
    return {"settings": novo, "storage_root": videos_md.storage_root(novo), "rewritten": movidos}


# ── um vídeo ───────────────────────────────────────────────────
@_vs_router.get("/{vid}")
async def api_vs_get(vid: int, request: Request):
    v = _vs_video_or_404(vid, request)
    out = await run_in_threadpool(videos_md.render, vid)
    v["markdown"] = out[0] if out else ""
    v["md_rel"] = out[2] if out else ""
    v.pop("video_file", None)
    v["has_video"] = bool(videos_repo.get_video(vid).get("video_file"))
    return v


@_vs_router.patch("/{vid}")
async def api_vs_patch(vid: int, body: VSPatch, request: Request):
    _vs_video_or_404(vid, request)
    try:
        videos_repo.patch_video(vid, body.model_dump(exclude_unset=True))
    except videos_repo.NotFound:
        raise HTTPException(404, "Vídeo não encontrado.") from None
    except videos_repo.Invalid as e:
        _vs_invalid(e)
    campos = body.model_dump(exclude_unset=True)
    if set(campos) - {"is_new"}:
        await run_in_threadpool(_vs_sync_md, vid)
    return {"ok": True}


@_vs_router.delete("/{vid}")
async def api_vs_delete(vid: int, request: Request):
    v = _vs_video_or_404(vid, request)
    job = carousel_jobs.get(v.get("job_id") or "") or {}
    if v["state"] == "processing" or job.get("status") == "running":
        # Apagar no meio deixava download/transcrição/IA rodando soltos (e
        # gastando) depois da linha sumir. Pede o cancelamento e só apaga
        # quando o job parar — o card passa para "erro: cancelado".
        if v.get("job_id"):
            carousel_jobs.cancel(v["job_id"])
        raise HTTPException(409, "Cancelamento pedido. Tente excluir de novo em alguns segundos.")
    apagado = videos_repo.delete_video(vid)
    if apagado:
        videos_md.remove_for(apagado.get("md_path"))
        videos_pipeline.remove_media(vid)
    return {"ok": True}


@_vs_router.post("/{vid}/retry")
async def api_vs_retry(vid: int, request: Request):
    """Vídeo em erro: roda o pipeline inteiro de novo (mesmo id, mesmo link)."""
    v = _vs_video_or_404(vid, request)
    if v["state"] == "processing":
        raise HTTPException(409, "Este vídeo já está sendo processado.")
    if v["state"] != "error":
        raise HTTPException(409, "Só um vídeo com erro pode ser processado de novo.")
    if _vs_room(v["owner"]) <= 0:
        raise HTTPException(429, f"A fila já tem {_VS_MAX_QUEUE} vídeos. Espere alguns terminarem.")
    videos_repo.set_state(vid, "queued")        # volta para a fila: respeita o teto de vagas
    _vs_dispatch(v["owner"])
    nv = videos_repo.get_video(vid) or {}
    return {"video_id": vid, "job_id": nv.get("job_id") if nv.get("state") == "processing" else None,
            "queued": nv.get("state") == "queued"}


@_vs_router.post("/{vid}/reanalyze")
async def api_vs_reanalyze(vid: int, request: Request):
    """Refaz só a análise pela IA (resumo, categoria, tags, texto na tela) e o .md."""
    v = _vs_video_or_404(vid, request)
    if v["state"] != "ready":
        raise HTTPException(409, "O vídeo precisa estar pronto para ser analisado de novo.")
    if v.get("job_id") and (carousel_jobs.get(v["job_id"]) or {}).get("status") == "running":
        raise HTTPException(409, "Já há uma análise em andamento.")
    _vs_check_cap(v["owner"])
    jid = _vs_start_job("video-reanalyze", vid, v["owner"],
                        lambda job: videos_pipeline.run_reanalyze(job, vid, v["owner"]))
    return {"video_id": vid, "job_id": jid}


@_vs_router.get("/{vid}/frames/{name}")
async def api_vs_frame(vid: int, name: str, request: Request):
    _vs_video_or_404(vid, request)
    if not re.fullmatch(r"frame-\d{2}\.jpg", name):
        raise HTTPException(404, "Frame não encontrado.")
    path = videos_pipeline.frame_path(vid, name)
    if not os.path.isfile(path):
        raise HTTPException(404, "Frame não encontrado.")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


@_vs_router.get("/{vid}/video")
async def api_vs_video(vid: int, request: Request):
    v = _vs_video_or_404(vid, request)
    nome = videos_repo.get_video(vid).get("video_file") or ""
    if not re.fullmatch(r"video\.(mp4|mov|webm|mkv|m4v)", nome):
        raise HTTPException(404, "Vídeo não disponível.")
    path = os.path.join(videos_pipeline.media_dir(vid), nome)
    if not os.path.isfile(path):
        raise HTTPException(404, "Vídeo não disponível.")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@_vs_router.get("/{vid}/markdown")
async def api_vs_markdown(vid: int, request: Request):
    _vs_video_or_404(vid, request)
    out = await run_in_threadpool(videos_md.render, vid)
    if not out:
        raise HTTPException(404, "Vídeo não encontrado.")
    texto, _abs, rel = out
    nome = os.path.basename(rel) or f"video-{vid}.md"
    return Response(texto, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nome)}"})


app.include_router(_vs_router)


# ═══════════════════════════════════════════════════════════════
#  ROTEIROS — método Mestre Viral (INICIAR_AQUI + V7) com o Claude
# ═══════════════════════════════════════════════════════════════
# Banco em .whisper_data/roteiros/roteiros.db; o método (arquivos da ADIN) é carregado
# pelo admin e fica em .whisper_data/roteiros/metodo/ (não vem no código). Admin e equipe
# usam (cada papel vê os próprios roteiros; o admin vê todos). Só o admin troca modelo e
# esforço e edita método e padrões (prefixo /api/roteiros/admin, fechado também no middleware).
_RT_MAX_RUNNING = 3          # gerações ao mesmo tempo, por papel
_rt_lock = threading.Lock()


def _rt_transcripts(role: str, q: str = "") -> list:
    q = (q or "").strip().lower()
    out = []
    for e in _scope_entries(_load_history(), role):
        if e.get("status") != "done" or not e.get("file"):
            continue
        nome = str(e.get("name") or _result_base(e["file"]))
        if q and q not in nome.lower():
            continue
        out.append({"file": e["file"], "name": nome, "date": e.get("date") or "",
                    "words": e.get("words") or 0})
    out.sort(key=lambda x: str(x["date"]), reverse=True)
    return out[:50]


def _rt_transcript_text(filename: str, role: str) -> dict | None:
    try:
        filename = _safe_filename(filename)
    except HTTPException:
        return None
    for e in _scope_entries(_load_history(), role):
        if e.get("file") == filename and e.get("status") == "done":
            res = _load_result_files(filename) or {}
            return {"name": e.get("name") or _result_base(filename), "text": res.get("text") or ""}
    return None


def _configure_roteiros() -> None:
    roteiros.configure(transcripts=_rt_transcripts, transcript_text=_rt_transcript_text)


# IA de texto pode marcar "usar a mesma chave do módulo Roteiros" (só a chave própria dele,
# nunca a emprestada: os dois lados apontando um para o outro não entram em ciclo)
carousel_aiconfig.register_key_source("roteiros", "Usar a mesma do módulo Roteiros", roteiros_chave.propria)


def _rt_conv_or_404(cid: int, request: Request) -> dict:
    role = _role_of(request)
    c = roteiros_repo.get_conversa(cid)
    if c is None or (role != auth.ROLE_ADMIN and c["owner"] != role):
        raise HTTPException(404, "Roteiro não encontrado.")
    return c


def _rt_choose_model(request: Request, model, effort) -> tuple:
    """Equipe usa o padrão do admin; só o admin escolhe modelo e esforço."""
    if (model or effort) and not _is_admin(request):
        raise HTTPException(403, "Só o administrador escolhe modelo e esforço.")
    try:
        return roteiros_settings.validate(model or None, effort or None)
    except roteiros_settings.SettingsError as e:
        raise HTTPException(400, str(e)) from None


def _rt_start(cid: int, role: str, model: str, effort: str, feature: str) -> str:
    """Começa uma geração (já com a conversa marcada como 'running')."""
    def alvo(job):
        return roteiros_service.generate(job, cid, role, model, effort, feature)
    jid = carousel_jobs.start("roteiro", alvo, carousel_id=f"roteiro-{cid}")
    roteiros_repo.set_state(cid, "running", job_id=jid, model=model, effort=effort)
    return jid


def _rt_reserve(cid: int, role: str) -> None:
    with _rt_lock:
        if roteiros_repo.running_count(role) >= _RT_MAX_RUNNING:
            raise HTTPException(429, f"Já há {_RT_MAX_RUNNING} roteiros sendo gerados. "
                                     "Espere um terminar e tente de novo.")
        if not roteiros_repo.claim(cid):
            raise HTTPException(409, "Este roteiro já está sendo gerado.")


def _rt_ready_or_503() -> None:
    st = roteiros_service.ai_ready()
    if not st["metodo"]:
        raise HTTPException(503, "O método ainda não foi carregado. O admin carrega em Roteiros → "
                                 "Configurações.")
    if not st["chave"]:
        raise HTTPException(503, "Falta a chave da API do " + st["provider_label"] + ". O admin "
                                 "coloca em Roteiros → Configurações.")


def _rt_msg_view(m: dict, role: str) -> dict:
    v = {"id": m["id"], "seq": m["seq"], "role": m["role"], "text": m["text"],
         "model": m["model"], "effort": m["effort"], "stop_reason": m["stop_reason"],
         "sources": m["sources"], "created_at": m["created_at"]}
    if role == auth.ROLE_ADMIN:
        v["usage"] = m["usage"]
    return v


def _rt_live_view(cid: int) -> dict | None:
    d = roteiros_live.get(cid)
    if d is None:
        return None
    return {"state": d["state"], "text": d["text"], "status": d["status"], "error": d["error"],
            "elapsed": d["elapsed"]}


class RTCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    historia: str = Field("", max_length=4000)
    desfecho: str = Field("", max_length=2000)
    dor: str = Field("", max_length=1000)
    fonte: str = Field("nenhuma", max_length=20)
    referencia: str = Field("", max_length=roteiros_service.MAX_REFERENCIA)
    link: str = Field("", max_length=2000)
    transcricao: str = Field("", max_length=500)
    semente: str = Field("", max_length=5)
    semente_palavra: str = Field("", max_length=60)
    cta: str = Field("", max_length=10)
    cta_palavra: str = Field("", max_length=30)
    cta_oferta: str = Field("", max_length=300)
    duracao: str = Field("padrao", max_length=10)
    entrega: str = Field("enxuta", max_length=10)
    comentario: str = Field("", max_length=2000)
    sorteia: bool = False
    momento: str = Field("", max_length=10)
    serie: bool = False
    serie_link: str = Field("", max_length=2000)
    oferta_tipo: str = Field("", max_length=10)
    canal: str = Field("", max_length=10)
    automacao: str = Field("", max_length=5)
    tom: str = Field("", max_length=10)
    nao_pode_faltar: str = Field("", max_length=1000)
    nao_quer: str = Field("", max_length=1000)
    clipes: str = Field("", max_length=3000)
    historico: str = Field("", max_length=4000)
    model: "str | None" = Field(None, max_length=60)
    effort: "str | None" = Field(None, max_length=10)


class RTMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    texto: str = Field(..., min_length=1, max_length=20000)
    model: "str | None" = Field(None, max_length=60)
    effort: "str | None" = Field(None, max_length=10)


class RTRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: "str | None" = Field(None, max_length=60)
    effort: "str | None" = Field(None, max_length=10)


class RTRename(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(..., min_length=1, max_length=120)


class RTConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: "str | None" = Field(None, max_length=30)
    model: "str | None" = Field(None, max_length=60)
    effort: "str | None" = Field(None, max_length=10)
    web: "bool | None" = None
    max_searches: "int | None" = None


class RTChave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field("", max_length=400)
    provider: str = Field("anthropic", max_length=30)


class RTMetodo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conteudo: str = Field(..., max_length=roteiros_metodo.MAX_CHARS)


_rt_router = APIRouter(prefix="/api/roteiros")
_rt_admin_router = APIRouter(prefix="/api/roteiros/admin", dependencies=[Depends(_require_admin)])


@_rt_router.get("")
async def api_rt_bootstrap(request: Request):
    role = _role_of(request)
    admin = role == auth.ROLE_ADMIN

    def _ler():
        met = roteiros_metodo.status()
        return {
            "role": "admin" if admin else "public",
            "conversas": roteiros_repo.list_conversas(None if admin else role),
            "settings": roteiros_settings.get(),
            "catalog": roteiros_settings.catalog(),
            "ai": roteiros_service.ai_ready(),
            "metodo": met if admin else {"ready": met["ready"]},
            "limits": {"referencia": roteiros_service.MAX_REFERENCIA, "mensagem": 20000,
                       "mensagens": roteiros_repo.MAX_MESSAGES},
        }
    return await run_in_threadpool(_ler)


@_rt_router.get("/transcricoes")
async def api_rt_transcricoes(request: Request, q: str = Query("", max_length=200)):
    role = _role_of(request)
    return {"items": await run_in_threadpool(_rt_transcripts, role, q)}


@_rt_router.post("")
async def api_rt_create(body: RTCreate, request: Request):
    role = _role_of(request)
    model, effort = _rt_choose_model(request, body.model, body.effort)
    _rt_ready_or_503()
    try:
        form = roteiros_service.validate_form(body.model_dump())
    except roteiros_service.FormError as e:
        raise HTTPException(400, str(e)) from None
    cfg = roteiros_settings.get()
    web = bool(cfg["web"]) and roteiros_settings.supports_web(model)
    if form["fonte"] in ("link", "pesquisar") and not web:
        raise HTTPException(400, "A internet não está disponível neste módulo agora (desligada pelo "
                                 "admin ou o provedor escolhido não pesquisa). Cole o texto da fonte.")
    transcricao = None
    if form["fonte"] == "transcricao":
        transcricao = await run_in_threadpool(_rt_transcript_text, form["transcricao"], role)
        if transcricao is None:
            raise HTTPException(404, "Transcrição não encontrada.")
    texto = roteiros_service.first_message(form, web, transcricao)
    form_salvo = {k: v for k, v in form.items() if k != "referencia"}
    form_salvo["referencia_chars"] = len(form["referencia"])

    def _criar():
        cid = roteiros_repo.create_conversa(role, roteiros_service.title_of(form), form_salvo,
                                            model, effort, web)
        roteiros_repo.add_message(cid, "user", roteiros_service.user_content(texto), texto)
        return cid
    cid = await run_in_threadpool(_criar)
    _rt_reserve(cid, role)
    jid = _rt_start(cid, role, model, effort, roteiros_service.FEATURE_CRIAR)
    return {"id": cid, "job_id": jid}


@_rt_router.get("/{cid}")
async def api_rt_get(cid: int, request: Request):
    c = _rt_conv_or_404(cid, request)
    role = _role_of(request)
    msgs = await run_in_threadpool(roteiros_repo.list_messages, cid)
    c.pop("job_id", None)
    if role != auth.ROLE_ADMIN:
        c.pop("model", None)
        c.pop("effort", None)
    return {"conversa": c, "mensagens": [_rt_msg_view(m, role) for m in msgs],
            "live": _rt_live_view(cid)}


@_rt_router.get("/{cid}/live")
async def api_rt_live(cid: int, request: Request):
    c = _rt_conv_or_404(cid, request)
    return {"state": c["state"], "error": c["error"], "live": _rt_live_view(cid)}


@_rt_router.post("/{cid}/mensagens")
async def api_rt_message(cid: int, body: RTMessage, request: Request):
    _rt_conv_or_404(cid, request)
    role = _role_of(request)
    model, effort = _rt_choose_model(request, body.model, body.effort)
    _rt_ready_or_503()
    texto = body.texto.strip()
    if not texto:
        raise HTTPException(400, "Escreva o que você quer ajustar.")
    _rt_reserve(cid, role)
    try:
        await run_in_threadpool(roteiros_repo.add_message, cid, "user",
                                roteiros_service.user_content(texto), texto)
    except roteiros_repo.Invalid as e:
        roteiros_repo.set_state(cid, "idle")
        raise HTTPException(400, str(e)) from None
    jid = _rt_start(cid, role, model, effort, roteiros_service.FEATURE_AJUSTAR)
    return {"job_id": jid}


@_rt_router.post("/{cid}/tentar-de-novo")
async def api_rt_retry(cid: int, request: Request, body: "RTRetry | None" = None):
    c = _rt_conv_or_404(cid, request)
    role = _role_of(request)
    body = body or RTRetry()
    model, effort = _rt_choose_model(request, body.model, body.effort)
    _rt_ready_or_503()
    msgs = await run_in_threadpool(roteiros_repo.list_messages, cid)
    if c["state"] == "running" or not msgs or msgs[-1]["role"] != "user":
        raise HTTPException(409, "Não há nada para tentar de novo neste roteiro.")
    _rt_reserve(cid, role)
    n = roteiros_repo.count_messages(cid)
    feature = roteiros_service.FEATURE_CRIAR if n <= 1 else roteiros_service.FEATURE_AJUSTAR
    return {"job_id": _rt_start(cid, role, model, effort, feature)}


@_rt_router.post("/{cid}/cancelar")
async def api_rt_cancel(cid: int, request: Request):
    c = _rt_conv_or_404(cid, request)
    if c["state"] != "running" or not c.get("job_id"):
        return {"ok": False}
    return {"ok": bool(carousel_jobs.cancel(c["job_id"]))}


@_rt_router.patch("/{cid}")
async def api_rt_rename(cid: int, body: RTRename, request: Request):
    _rt_conv_or_404(cid, request)
    await run_in_threadpool(roteiros_repo.rename, cid, body.title)
    return {"ok": True}


@_rt_router.delete("/{cid}")
async def api_rt_delete(cid: int, request: Request):
    c = _rt_conv_or_404(cid, request)
    if c["state"] == "running":
        raise HTTPException(409, "Cancele a geração antes de apagar este roteiro.")
    await run_in_threadpool(roteiros_repo.delete_conversa, cid)
    roteiros_live.drop(cid)
    return {"ok": True}


@_rt_router.get("/{cid}/mensagens/{mid}/download")
async def api_rt_download(cid: int, mid: int, request: Request):
    c = _rt_conv_or_404(cid, request)
    m = await run_in_threadpool(roteiros_repo.get_message, cid, mid)
    if m is None or m["role"] != "assistant":
        raise HTTPException(404, "Mensagem não encontrada.")
    nome = re.sub(r"[^\w\- ]+", "", c["title"], flags=re.UNICODE).strip()[:60] or "roteiro"
    corpo = m["text"]
    if m["sources"]:
        corpo += "\n\n## Fontes consultadas\n\n" + "\n".join(
            f"- {s['title']}: {s['url']}" for s in m["sources"])
    return Response(corpo.encode("utf-8"), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nome + '.md')}",
                             "X-Content-Type-Options": "nosniff", **_NO_STORE})


@_rt_admin_router.get("/config")
async def api_rt_admin_config():
    return JSONResponse({"settings": roteiros_settings.get(), "catalog": roteiros_settings.catalog(),
                         "metodo": await run_in_threadpool(roteiros_metodo.status),
                         "chave": await run_in_threadpool(roteiros_chave.status)}, headers=_NO_STORE)


@_rt_admin_router.put("/chave")
async def api_rt_admin_chave_put(body: RTChave):
    try:
        return JSONResponse(await run_in_threadpool(roteiros_chave.salvar, body.provider, body.key, "admin"),
                            headers=_NO_STORE)
    except roteiros_chave.ChaveInvalida as e:
        raise HTTPException(400, str(e)) from None


class RTFonte(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(max_length=40)
    fonte: str = Field(max_length=40)


@_rt_admin_router.put("/chave/fonte")
async def api_rt_admin_chave_fonte(body: RTFonte):
    try:
        return JSONResponse(await run_in_threadpool(roteiros_chave.definir_fonte, body.provider, body.fonte),
                            headers=_NO_STORE)
    except roteiros_chave.ChaveInvalida as e:
        raise HTTPException(400, str(e)) from None


@_rt_admin_router.delete("/chave/{provider}")
async def api_rt_admin_chave_delete(provider: str):
    try:
        return JSONResponse(await run_in_threadpool(roteiros_chave.remover, provider), headers=_NO_STORE)
    except roteiros_chave.ChaveInvalida as e:
        raise HTTPException(400, str(e)) from None


@_rt_admin_router.post("/chave/testar")
async def api_rt_admin_chave_testar(body: "RTChave | None" = None):
    body = body or RTChave()
    cfg = roteiros_settings.get()
    if body.provider not in roteiros_settings.PROVIDERS:
        raise HTTPException(400, "Provedor desconhecido.")
    model = cfg["model"] if body.provider == cfg["provider"] else \
        next(iter(roteiros_settings.PROVIDERS[body.provider]["models"]))
    r = await run_in_threadpool(roteiros_chave.testar, body.provider, body.key or "", model)
    return JSONResponse(r, headers=_NO_STORE)


@_rt_admin_router.put("/config")
async def api_rt_admin_config_save(body: RTConfig):
    try:
        return {"settings": roteiros_settings.save(body.model_dump(exclude_none=True))}
    except roteiros_settings.SettingsError as e:
        raise HTTPException(400, str(e)) from None


@_rt_admin_router.get("/metodo/{kind}")
async def api_rt_admin_metodo_get(kind: str):
    if kind not in roteiros_metodo.ARQUIVOS:
        raise HTTPException(404, "Arquivo não encontrado.")
    texto = await run_in_threadpool(roteiros_metodo.read, kind)
    return JSONResponse({"kind": kind, "conteudo": texto or ""}, headers=_NO_STORE)


@_rt_admin_router.put("/metodo/{kind}")
async def api_rt_admin_metodo_put(kind: str, body: RTMetodo):
    if kind not in roteiros_metodo.ARQUIVOS:
        raise HTTPException(404, "Arquivo não encontrado.")
    try:
        return await run_in_threadpool(roteiros_metodo.save, kind, body.conteudo, "colado na tela",
                                       "admin")
    except roteiros_metodo.MetodoInvalido as e:
        raise HTTPException(400, str(e)) from None


@_rt_admin_router.post("/metodo/importar")
async def api_rt_admin_metodo_import():
    try:
        return await run_in_threadpool(roteiros_metodo.import_from_dir, "admin")
    except roteiros_metodo.MetodoInvalido as e:
        raise HTTPException(400, str(e)) from None


app.include_router(_rt_admin_router)
app.include_router(_rt_router)

# ── Entry point ────────────────────────────────────────────────
# ── API pública v1: registro de jobs e gancho de webhook ───────
# O id público de um item da API é o UUID do task_id de criação. Ele é gravado
# em api_jobs.json porque o task_id some num restart e o nome do arquivo pode
# mudar (Google Drive, compressão). Formato do arquivo:
#   {"jobs": {id: {file, task_id, key_id, created_at, base_url, webhook_url,
#                  include_text, metadata, notified, finished_at}},
#    "idem": {"{kid}:{chave}": {job_id, fingerprint, ts}}}
# webhook_url None/include_text None = usar o padrão da configuração no fim.
_API_JOBS_RETENTION_SECS = 90 * 24 * 3600
_API_JOBS_MAX = 5000
_API_IDEM_TTL_SECS = 24 * 3600

_api_jobs_lock   = threading.RLock()
_api_jobs_state: dict = {"jobs": {}, "idem": {}}
_api_jobs_loaded = False
_api_task_index: dict = {}      # task_id -> job_id (só jobs ainda não notificados)

webhooks.url_validator = lambda u: _validate_webhook_url(u)

def _api_jobs_load_locked() -> None:
    global _api_jobs_loaded
    if _api_jobs_loaded:
        return
    try:
        with open(API_JOBS_FILE, encoding="utf-8") as f:
            dados = json.load(f)
    except (OSError, ValueError):
        dados = {}
    jobs = dados.get("jobs") if isinstance(dados, dict) else None
    idem = dados.get("idem") if isinstance(dados, dict) else None
    _api_jobs_state["jobs"] = jobs if isinstance(jobs, dict) else {}
    _api_jobs_state["idem"] = idem if isinstance(idem, dict) else {}
    _api_task_index.clear()
    for jid, j in _api_jobs_state["jobs"].items():
        if not j.get("notified") and j.get("task_id"):
            _api_task_index[j["task_id"]] = jid
    _api_jobs_loaded = True

def _api_jobs_save_locked() -> None:
    """Aplica a retenção (90 dias / 5.000) e grava."""
    now = time.time()
    jobs = _api_jobs_state["jobs"]
    for jid in [i for i, j in jobs.items()
                if j.get("notified") and now - (j.get("finished_at") or j.get("created_at") or now)
                > _API_JOBS_RETENTION_SECS]:
        jobs.pop(jid, None)
    excesso = len(jobs) - _API_JOBS_MAX
    if excesso > 0:
        ordem = sorted(jobs, key=lambda i: (not jobs[i].get("notified"), jobs[i].get("created_at") or 0))
        for jid in ordem[:excesso]:
            jobs.pop(jid, None)
    idem = _api_jobs_state["idem"]
    for k in [k for k, v in idem.items() if now - (v.get("ts") or 0) > _API_IDEM_TTL_SECS]:
        idem.pop(k, None)
    _atomic_write_json(API_JOBS_FILE, _api_jobs_state)

def _api_jobs_register(job_id: str, file: str, task_id: str, key_id, base_url: str = "",
                       webhook_url=None, include_text=None, metadata=None) -> dict:
    with _api_jobs_lock:
        _api_jobs_load_locked()
        job = {"file": file, "task_id": task_id, "key_id": key_id,
               "created_at": time.time(), "base_url": base_url or "",
               "webhook_url": webhook_url, "include_text": include_text,
               "metadata": metadata, "notified": None, "finished_at": None}
        _api_jobs_state["jobs"][job_id] = job
        _api_task_index[task_id] = job_id
        _api_jobs_save_locked()
        return dict(job)

def _api_jobs_get(job_id: str):
    with _api_jobs_lock:
        _api_jobs_load_locked()
        j = _api_jobs_state["jobs"].get(job_id)
        return dict(j) if j else None

def _api_jobs_remove(job_id: str) -> None:
    with _api_jobs_lock:
        _api_jobs_load_locked()
        j = _api_jobs_state["jobs"].pop(job_id, None)
        if j:
            _api_task_index.pop(j.get("task_id"), None)
            _api_jobs_save_locked()

def _api_jobs_remove_file(file: str) -> None:
    """O item foi apagado: tira do registro todo job que apontava para ele."""
    with _api_jobs_lock:
        _api_jobs_load_locked()
        ids = [i for i, j in _api_jobs_state["jobs"].items() if j.get("file") == file]
        for i in ids:
            j = _api_jobs_state["jobs"].pop(i)
            _api_task_index.pop(j.get("task_id"), None)
        if ids:
            _api_jobs_save_locked()

def _api_jobs_retask(file: str, new_task_id: str) -> None:
    """Retry criou um task_id novo: o(s) job(s) do arquivo passam a segui-lo e
    voltam a poder avisar (notified zerado). Se a task nova já terminou antes
    do registro, dispara o aviso (idempotente pelo flag `notified`)."""
    achou = False
    with _api_jobs_lock:
        _api_jobs_load_locked()
        for jid, j in _api_jobs_state["jobs"].items():
            if j.get("file") == file:
                _api_task_index.pop(j.get("task_id"), None)
                j["task_id"] = new_task_id
                j["notified"] = None
                j["finished_at"] = None
                _api_task_index[new_task_id] = jid
                achou = True
        if achou:
            _api_jobs_save_locked()
    if achou and _get_task(new_task_id).get("status") in _TERMINAL_STATES:
        _api_job_terminal(new_task_id)

def _api_jobs_rename(old_file: str, new_file: str) -> None:
    """Compressão trocou o nome do arquivo: os jobs acompanham. Nunca levanta."""
    try:
        with _api_jobs_lock:
            _api_jobs_load_locked()
            mudou = False
            for j in _api_jobs_state["jobs"].values():
                if j.get("file") == old_file:
                    j["file"] = new_file
                    mudou = True
            if mudou:
                _api_jobs_save_locked()
    except Exception as exc:   # noqa: BLE001
        print(f"[api] rename do job falhou: {exc}")

def _v1_iso(ts) -> "str | None":
    if not ts:
        return None
    try:
        return datetime.datetime.fromtimestamp(float(ts), datetime.timezone.utc) \
            .strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None

def _v1_error_obj(status: str, message, started: bool) -> "dict | None":
    """{code, message} para status error/cancelled; None nos demais."""
    if status == "cancelled":
        return {"code": "cancelled", "message": message or "Transcrição cancelada."}
    if status != "error":
        return None
    msg = message or "Falha ao processar."
    if str(msg).startswith("Transcrição interrompida"):
        code = "server_restarted"
    else:
        code = "transcription_failed" if started else "download_failed"
    return {"code": code, "message": msg}

def _v1_item(file: str, job: "dict | None" = None, task: "dict | None" = None,
             base: str = "", item_id: "str | None" = None,
             entry: "dict | None" = None, media: "dict | None" = None) -> dict:
    """Representação estável de um item — usada pelo GET de status e pelo
    payload do webhook. Task viva tem prioridade; senão, history + media.
    `entry`/`media` pré-carregados evitam reler o catálogo a cada item (listagem)."""
    task = task or {}
    if entry is None:
        entry = next((h for h in _load_history() if h.get("file") == file), {})
    if media is None:
        media = next((m for m in _load_media() if m.get("file") == file), {})
    status = task.get("status") or entry.get("status") or "queued"
    started_ts = task.get("started_at") or entry.get("started_at")
    msg = task.get("error") if task else entry.get("error")
    jid = item_id or entry.get("id") or file
    self_url = f"{base}/api/v1/transcriptions/{quote(str(jid), safe='')}"
    return {
        "id": jid,
        "file": file,
        "name": entry.get("name") or media.get("name") or _result_base(file),
        "status": status,
        "phase": task.get("phase") or status,
        "progress": task.get("progress", 100 if status == "done" else 0),
        "error": _v1_error_obj(status, msg, bool(started_ts)),
        "folder": entry.get("folder") or "",
        "model": entry.get("mode") or task.get("model"),
        "task": entry.get("task_type") or "transcribe",
        "language": task.get("lang") or entry.get("lang"),
        "duration": task.get("duration") or entry.get("duration"),
        "duration_secs": entry.get("duration_secs") or 0,
        "words": task.get("words") if task.get("words") is not None else entry.get("words", 0),
        "source": entry.get("source"),
        "source_url": media.get("url"),
        "created_at": _v1_iso(entry.get("queued_at") or (job or {}).get("created_at")),
        "started_at": _v1_iso(started_ts),
        "completed_at": _v1_iso(task.get("completed_at") or entry.get("completed_at")),
        "metadata": (job or {}).get("metadata"),
        "links": {"self": self_url, "result": f"{self_url}/result",
                  **{f: f"{self_url}/files/{f}" for f in ("txt", "srt", "json", "md", "timestamps")}},
    }

def _api_job_terminal(task_id: str) -> None:
    """Chamado pelo _set_task quando uma task chega a um estado final. Barato
    (lookup em memória) e nunca levanta; o trabalho vai para uma thread."""
    try:
        job_id = _api_task_index.get(task_id)
        if job_id:
            threading.Thread(target=_api_job_finalize, args=(job_id,), daemon=True).start()
    except Exception:   # noqa: BLE001
        pass

def _api_webhook_base(job: dict) -> str:
    try:
        pub = (webhooks.get_config().get("public_base_url") or "").rstrip("/")
    except Exception:   # noqa: BLE001
        pub = ""
    return pub or (job.get("base_url") or "").rstrip("/")

def _api_job_finalize(job_id: str, from_boot: bool = False) -> None:
    """Fecha o job e enfileira o webhook. Idempotente: o flag `notified` é
    reivindicado sob lock, então chamar duas vezes (ou em corrida) não duplica."""
    try:
        with _api_jobs_lock:
            _api_jobs_load_locked()
            job = _api_jobs_state["jobs"].get(job_id)
            if not job or job.get("notified"):
                return
            task = _get_task(job["task_id"])
            if task and task.get("status") not in _TERMINAL_STATES and not from_boot:
                return   # ainda não terminou (chamada adiantada)
            job["notified"] = time.time()
            if task.get("filename"):
                job["file"] = task["filename"]   # Google Drive: nome definitivo
            job["finished_at"] = task.get("completed_at") or job["notified"]
            _api_task_index.pop(job["task_id"], None)
            _api_jobs_save_locked()
            snap = dict(job)
        file = snap["file"]
        existe = bool(task) or any(h.get("file") == file for h in _load_history())
        item = _v1_item(file, snap, task, base=_api_webhook_base(snap), item_id=job_id)
        if not existe:
            item["status"] = "error"
            item["error"] = {"code": "deleted", "message": "O item foi apagado antes de terminar."}
        elif from_boot and item["status"] in ("queued", "processing", "paused"):
            item["status"] = "error"
            item["error"] = {"code": "server_restarted",
                             "message": "O servidor foi reiniciado durante o processamento."}
        evento = "transcription.completed" if item["status"] == "done" else "transcription.failed"
        cfg = webhooks.get_config()
        url = snap.get("webhook_url")
        if url is None:
            url = cfg.get("default_url") or ""
        if not url:
            return
        incluir = snap.get("include_text")
        if incluir is None:
            incluir = bool(cfg.get("include_text_default"))
        texto = None
        if incluir and evento == "transcription.completed":
            texto = (_load_result_files(file) or {}).get("text")
        webhooks.enqueue(evento, job_id, item, url, text=texto, include_text=bool(incluir))
    except Exception as exc:   # noqa: BLE001 — o gancho nunca derruba a transcrição
        print(f"[api] finalize do job {job_id} falhou: {exc}")

def _api_jobs_reconcile_on_boot() -> None:
    """Jobs sem aviso por causa de um restart viram completed/failed conforme o
    history (já normalizado por _reset_stale_on_boot)."""
    with _api_jobs_lock:
        _api_jobs_load_locked()
        pendentes = [i for i, j in _api_jobs_state["jobs"].items() if not j.get("notified")]
    for jid in pendentes:
        _api_job_finalize(jid, from_boot=True)

# ── API pública v1 ─────────────────────────────────────────────
# Rotas finas, contrato estável. A autenticação (bearer) e o envelope de erro
# são do middleware/handlers acima; o HTTPBearer abaixo só declara o
# securityScheme no OpenAPI (botão "Authorize").
v1_router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(HTTPBearer(auto_error=False, scheme_name="bearerAuth",
                                     description="Chave de API: wt_live_…"))])

class _V1HTTPError(HTTPException):
    """HTTPException com `code` próprio no envelope de erro da v1."""
    def __init__(self, status_code: int, code: str, message: str, headers: "dict | None" = None):
        super().__init__(status_code, message, headers=headers)
        self.code = code

# Modelos só documentam o contrato no OpenAPI; campos de valor livre são Any.
class V1ErrorBody(BaseModel):
    code: str
    message: str
    status: int
    request_id: str

class V1ErrorOut(BaseModel):
    error: V1ErrorBody

class V1ItemError(BaseModel):
    code: str
    message: str

class V1Item(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    file: str
    name: "str | None" = None
    status: str
    phase: "str | None" = None
    progress: "float | int | None" = None
    error: "V1ItemError | None" = None
    folder: str = ""
    model: "str | None" = None
    task: "str | None" = None
    language: "str | None" = None
    duration: "str | None" = None
    duration_secs: "float | int | None" = None
    words: "int | None" = None
    source: "str | None" = None
    source_url: "str | None" = None
    created_at: "str | None" = None
    started_at: "str | None" = None
    completed_at: "str | None" = None
    metadata: "dict | None" = None
    links: "dict[str, str]"

class V1List(BaseModel):
    data: "list[V1Item]"
    total: int
    limit: int
    offset: int
    next_offset: "int | None" = None

class V1UrlIn(BaseModel):
    url: str
    model: str = "turbo"
    language: str = "pt"
    task: str = "transcribe"
    folder: str = ""
    filter_fillers: bool = False
    # Editor de vídeo: baixa o vídeo (não só o áudio) e já prepara para edição.
    edit: bool = False
    edit_profile: str = "adin"
    edit_ai: bool = True
    webhook_url: "str | None" = None
    webhook_include_text: "bool | None" = None
    metadata: "dict | None" = None

class V1FolderIn(BaseModel):
    path: str

class V1KbFolderIn(BaseModel):
    folder: str
    active: bool = True

# O app é carregado por spec_from_file_location (fora de sys.modules): o pydantic
# não acha os nomes das anotações em string sozinho — resolve com os globals daqui.
for _m in (V1ErrorBody, V1ErrorOut, V1ItemError, V1Item, V1List, V1UrlIn, V1FolderIn, V1KbFolderIn):
    _m.model_rebuild(_types_namespace=globals())

_V1_ERRORS = {c: {"model": V1ErrorOut} for c in (400, 401, 403, 404, 409, 413, 422, 429)}
_V1_STATUSES = ("queued", "processing", "paused", "done", "error", "cancelled")
_V1_FORMATS = ("txt", "srt", "json", "md", "timestamps")
_V1_LANG_RE = re.compile(r"^(auto|[a-z]{2,3})$")
_V1_METADATA_MAX = 8 * 1024
_V1_IDEM_KEY_RE = re.compile(r"^[\x21-\x7e]{1,255}$")

def _v1_base(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower() \
            or request.url.scheme
    host = request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"

def _v1_check_language(language: str) -> str:
    language = (language or "").strip().lower()
    if not _V1_LANG_RE.match(language):
        raise _V1HTTPError(422, "validation_error",
                           "language deve ser 'auto' ou um código de 2 a 3 letras (ex.: pt, en).")
    return language

def _v1_parse_metadata(raw) -> "dict | None":
    """metadata: objeto JSON de até 8 KB (no multipart chega como string)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise _V1HTTPError(422, "validation_error", "metadata não é um JSON válido.")
    if not isinstance(raw, dict):
        raise _V1HTTPError(422, "validation_error", "metadata deve ser um objeto JSON.")
    if len(json.dumps(raw, ensure_ascii=False).encode("utf-8")) > _V1_METADATA_MAX:
        raise _V1HTTPError(422, "validation_error", "metadata excede 8 KB.")
    return raw

def _v1_webhook_plan(webhook_url, include_text) -> tuple:
    """(url_para_gravar, include_text). None = usar a URL padrão; "" = sem webhook."""
    if webhook_url is not None:
        webhook_url = webhook_url.strip()
    efetiva = webhook_url
    if webhook_url:
        try:
            webhook_url = _validate_webhook_url(webhook_url)
        except ValueError as exc:
            raise _V1HTTPError(400, "invalid_request", f"webhook_url inválida: {exc}")
        efetiva = webhook_url
    elif webhook_url is None:
        efetiva = webhooks.get_config().get("default_url") or ""
    if efetiva and not webhooks.has_secret():
        raise _V1HTTPError(409, "webhook_secret_missing",
                           "Há um webhook configurado, mas nenhum segredo foi gerado. "
                           "Gere o segredo na tela API e Integrações.")
    return webhook_url, include_text

def _v1_validate_common(model: str, task: str, language: str, folder: str) -> tuple:
    _validate_transcribe_params(model, task)
    language = _v1_check_language(language)
    folder = _validate_folder_name(folder) if folder else ""
    return language, folder

def _v1_queue_check() -> None:
    with _api_jobs_lock:
        _api_jobs_load_locked()
        abertos = sum(1 for j in _api_jobs_state["jobs"].values() if not j.get("notified"))
    if abertos >= apikeys.MAX_QUEUE:
        raise _V1HTTPError(429, "queue_full",
                           f"Fila cheia: já há {abertos} transcrições em andamento criadas pela API.",
                           {"Retry-After": "30"})

# ── Idempotency-Key ──
def _v1_idem_key(request: Request, header) -> "str | None":
    if header is None:
        return None
    if not _V1_IDEM_KEY_RE.match(header):
        raise _V1HTTPError(400, "invalid_request",
                           "Idempotency-Key deve ter de 1 a 255 caracteres ASCII visíveis.")
    return f"{getattr(request.state, 'api_key_id', None) or 'cookie'}:{header}"

def _v1_fingerprint(*campos) -> str:
    return hashlib.sha256(json.dumps(campos, ensure_ascii=False, sort_keys=True,
                                     default=str).encode("utf-8")).hexdigest()

def _v1_idem_begin(k: str, fp: str) -> "str | None":
    """None = criar; id = repetição legítima (devolve o job existente).
    Reserva a chave antes de criar, para duas chamadas simultâneas não duplicarem."""
    now = time.time()
    with _api_jobs_lock:
        _api_jobs_load_locked()
        idem = _api_jobs_state["idem"]
        rec = idem.get(k)
        if rec and now - (rec.get("ts") or 0) <= _API_IDEM_TTL_SECS:
            if rec.get("pending"):
                if now - rec["ts"] < 60:
                    raise _V1HTTPError(409, "conflict",
                                       "Já existe uma requisição em andamento com esta Idempotency-Key.")
            elif rec.get("fingerprint") != fp:
                raise _V1HTTPError(409, "idempotency_mismatch",
                                   "Esta Idempotency-Key já foi usada com um conteúdo diferente.")
            elif rec.get("job_id") in _api_jobs_state["jobs"]:
                return rec["job_id"]
        idem[k] = {"job_id": None, "fingerprint": fp, "ts": now, "pending": True}
    return None

def _v1_idem_commit(k: str, fp: str, job_id: str) -> None:
    with _api_jobs_lock:
        _api_jobs_state["idem"][k] = {"job_id": job_id, "fingerprint": fp, "ts": time.time()}
        _api_jobs_save_locked()

def _v1_idem_abort(k: "str | None") -> None:
    if not k:
        return
    with _api_jobs_lock:
        rec = _api_jobs_state["idem"].get(k)
        if rec and rec.get("pending"):
            _api_jobs_state["idem"].pop(k, None)

# ── resolução e montagem de itens ──
def _v1_task_for_file(file: str) -> dict:
    """Task mais relevante do arquivo: a ativa, senão a mais recente."""
    with _tasks_lock:
        achadas = [dict(t) for t in _tasks.values() if t.get("filename") == file]
    ativas = [t for t in achadas if t.get("status") in _ACTIVE_STATES]
    return (ativas or achadas or [{}])[-1]

def _api_job_by_file(file: str) -> "tuple[str | None, dict | None]":
    with _api_jobs_lock:
        _api_jobs_load_locked()
        achados = [(i, j) for i, j in _api_jobs_state["jobs"].items() if j.get("file") == file]
    if not achados:
        return None, None
    jid, job = max(achados, key=lambda x: x[1].get("created_at") or 0)
    return jid, dict(job)

def _v1_resolve(item_id: str) -> tuple:
    """id público -> (file, job, task). 1) job registrado; 2) UUID de task viva;
    3) filename de item do history (os criados pela tela também ficam acessíveis).
    404 se nada bater."""
    item_id = (item_id or "").strip()
    nao_achou = _V1HTTPError(404, "not_found", "Transcrição não encontrada.")
    if not item_id:
        raise nao_achou
    job = _api_jobs_get(item_id)
    if job:
        task = _get_task(job["task_id"])
        file = task.get("filename") or job["file"]
        if not task and not any(h.get("file") == file for h in _load_history()):
            raise nao_achou
        return file, job, (task or None)
    task = _get_task(item_id)
    if task.get("filename") and (task.get("status") in _ACTIVE_STATES
                                 or any(h.get("file") == task["filename"] for h in _load_history())):
        return task["filename"], None, task
    try:
        file = _safe_filename(item_id)
    except HTTPException:
        raise nao_achou
    if not any(h.get("file") == file for h in _load_history()):
        raise nao_achou
    _jid, job = _api_job_by_file(file)
    return file, job, (_v1_task_for_file(file) or None)

def _v1_item_for(item_id: str, request: Request) -> dict:
    file, job, task = _v1_resolve(item_id)
    return _v1_item(file, job, task, base=_v1_base(request), item_id=item_id)

def _v1_created(request: Request, task_id: str, filename: str, wh_url, wh_inc,
                metadata, idem_k: "str | None", fp: str, replayed: bool = False) -> JSONResponse:
    base = _v1_base(request)
    if not replayed:
        _api_jobs_register(task_id, filename, task_id, getattr(request.state, "api_key_id", None),
                           base, wh_url, wh_inc, metadata)
        if idem_k:
            _v1_idem_commit(idem_k, fp, task_id)
        # Corrida: o pipeline pode ter terminado antes do registro existir (o
        # gancho do _set_task não achou o job). Idempotente pelo flag `notified`.
        if _get_task(task_id).get("status") in _TERMINAL_STATES:
            _api_job_terminal(task_id)
    item = _v1_item_for(task_id, request)
    headers = {"Location": item["links"]["self"]}
    if replayed:
        headers["Idempotent-Replayed"] = "true"
    return JSONResponse(item, status_code=202, headers=headers)

# ── rotas ──
@v1_router.get("/me", tags=["Conta"], summary="Testa a chave de API",
               responses=_V1_ERRORS)
async def v1_me(request: Request):
    """Devolve a identidade da chave usada. Serve para testar a autenticação."""
    kid = getattr(request.state, "api_key_id", None)
    nome = next((k.get("name") for k in apikeys.list_keys() if k.get("id") == kid), None)
    return {"key": {"id": kid, "name": nome}, "version": "1"}

@v1_router.get("/models", tags=["Conta"], summary="Modelos, idiomas e limites",
               responses=_V1_ERRORS)
async def v1_models(request: Request):
    return {
        "models": sorted(_VALID_MODELS),
        "tasks": sorted(_VALID_TASKS),
        "default_model": "turbo",
        "default_language": "pt",
        "languages": "auto ou código de 2 a 3 letras (ex.: pt, en, es)",
        "url_download": bool(YT_DLP_OK),
        "limits": {
            "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
            "requests_per_minute": apikeys.RATE_PER_MIN,
            "creations_per_minute": apikeys.CREATE_PER_MIN,
            "max_open_jobs": apikeys.MAX_QUEUE,
            "metadata_max_bytes": _V1_METADATA_MAX,
        },
    }

@v1_router.get("/storage", tags=["Conta"], summary="Espaço em disco e uso por categoria",
               responses=_V1_ERRORS)
async def v1_storage(request: Request):
    """Quanto do disco está livre e quanto o acervo ocupa, por categoria.

    Serve para um sistema que integra o transcritor avisar antes de o disco encher.
    É o mesmo inventário da tela Armazenamento, num formato estável.
    """
    ov = await run_in_threadpool(storage.overview)
    try:
        st = os.statvfs(DATA_DIR)
        total = st.f_blocks * st.f_frsize
        livre = st.f_bavail * st.f_frsize
    except OSError:
        total, livre = 0, int(ov.get("livre_bytes") or 0)
    return {
        "disk": {
            "total_bytes": total,
            "free_bytes": livre,
            "free_percent": round(livre * 100.0 / total, 1) if total else None,
        },
        "app": {
            "used_bytes": int(ov.get("total_bytes") or 0),
            "categories": [
                {"id": c["id"], "title": c["titulo"], "items": c["itens"],
                 "bytes": c["bytes"], "regenerable": bool(c["regeneravel"])}
                for c in ov.get("categorias", [])
            ],
        },
    }

@v1_router.post("/transcriptions", status_code=202, response_model=V1Item,
                responses=_V1_ERRORS, tags=["Transcrições"],
                summary="Cria uma transcrição enviando um arquivo")
async def v1_create_transcription(
    request: Request,
    file: UploadFile = File(...),
    model: str = Form("turbo"),
    language: str = Form("pt"),
    task: str = Form("transcribe"),
    folder: str = Form(""),
    filter_fillers: bool = Form(False),
    edit: bool = Form(False),
    edit_profile: str = Form("adin"),
    edit_ai: bool = Form(True),
    webhook_url: "str | None" = Form(None),
    webhook_include_text: "bool | None" = Form(None),
    metadata: "str | None" = Form(None),
    idempotency_key: "str | None" = Header(None),
):
    """Envia áudio/vídeo (multipart) e enfileira a transcrição. Responde 202 com o
    item (`id`, `status`, `links`). Acompanhe por polling (5 a 10 s) ou webhook."""
    language, folder = _v1_validate_common(model, task, language, folder)
    meta = _v1_parse_metadata(metadata)
    # O FastAPI troca campo de formulário vazio por None; aqui "" significa
    # "sem webhook nesta requisição", então lê o valor cru (o form já está em cache).
    cru = await request.form()
    if "webhook_url" in cru:
        webhook_url = str(cru["webhook_url"])
    wh_url, wh_inc = _v1_webhook_plan(webhook_url, webhook_include_text)
    idem_k = _v1_idem_key(request, idempotency_key)
    fp = _v1_fingerprint("upload", file.filename, getattr(file, "size", None), model, language,
                         task, folder, filter_fillers, wh_url, wh_inc, meta,
                         *(("edit", edit_profile, edit_ai) if edit else ()))
    if idem_k:
        existente = _v1_idem_begin(idem_k, fp)
        if existente:
            return _v1_created(request, existente, "", None, None, None, None, fp, replayed=True)
    try:
        _v1_queue_check()
        res = await api_transcribe(request, BackgroundTasks(), file=file, model=model,
                                   language=language, task=task,
                                   filter_fillers="true" if filter_fillers else "false",
                                   folder=folder,
                                   objetivo="editar" if edit else "transcrever",
                                   perfil_edicao=edit_profile,
                                   pausas_ia="true" if edit_ai else "false")
    except BaseException:
        _v1_idem_abort(idem_k)
        raise
    return _v1_created(request, res["task_id"], res["filename"], wh_url, wh_inc, meta, idem_k, fp)

@v1_router.post("/transcriptions/from-url", status_code=202, response_model=V1Item,
                responses=_V1_ERRORS, tags=["Transcrições"],
                summary="Cria uma transcrição a partir de um link")
async def v1_create_from_url(
    request: Request, body: V1UrlIn,
    idempotency_key: "str | None" = Header(None),
):
    """Baixa o áudio de um link (YouTube, Instagram, Google Drive etc.) e transcreve.
    Para arquivos grandes, prefira este caminho ao upload."""
    if not YT_DLP_OK:
        raise _V1HTTPError(503, "unavailable", "O download por link está indisponível neste servidor.")
    url = _validate_media_url(body.url)     # SSRF; pelo atributo do módulo (monkeypatch nos testes)
    language, folder = _v1_validate_common(body.model, body.task, body.language, body.folder)
    meta = _v1_parse_metadata(body.metadata)
    wh_url, wh_inc = _v1_webhook_plan(body.webhook_url, body.webhook_include_text)
    idem_k = _v1_idem_key(request, idempotency_key)
    fp = _v1_fingerprint("url", url, body.model, language, body.task, folder,
                         body.filter_fillers, wh_url, wh_inc, meta,
                         *(("edit", body.edit_profile, body.edit_ai) if body.edit else ()))
    if idem_k:
        existente = _v1_idem_begin(idem_k, fp)
        if existente:
            return _v1_created(request, existente, "", None, None, None, None, fp, replayed=True)
    try:
        _v1_queue_check()
        _ensure_folder_tree(folder)
        edicao = _edicao_do_form("editar" if body.edit else "transcrever",
                                 body.edit_profile, "true" if body.edit_ai else "false", body.task)
        res = _kickoff_url_transcription(url, body.model, language, body.task,
                                         body.filter_fillers, folder, visibility=VIS_PRIVATE,
                                         edicao=edicao)
    except BaseException:
        _v1_idem_abort(idem_k)
        raise
    return _v1_created(request, res["task_id"], res["filename"], wh_url, wh_inc, meta, idem_k, fp)

@v1_router.get("/transcriptions", response_model=V1List, responses=_V1_ERRORS,
               tags=["Transcrições"], summary="Lista transcrições")
async def v1_list_transcriptions(
    request: Request,
    status: "str | None" = None,
    folder: "str | None" = None,
    q: "str | None" = None,
    created_after: "float | None" = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    """Mais recentes primeiro. `folder` inclui as subpastas; `q` busca no nome;
    `created_after` é um epoch em segundos."""
    if status is not None and status not in _V1_STATUSES:
        raise _V1HTTPError(400, "invalid_request", f"status deve ser um de: {', '.join(_V1_STATUSES)}.")
    pasta = _validate_folder_name(folder) if folder else ""
    hist = _load_history()
    media_por_file = {m.get("file"): m for m in _load_media()}
    with _tasks_lock:
        tasks_por_file: dict = {}
        for t in _tasks.values():
            if t.get("filename"):
                tasks_por_file[t["filename"]] = dict(t)
    with _api_jobs_lock:
        _api_jobs_load_locked()
        jobs_por_file: dict = {}
        for jid, j in sorted(_api_jobs_state["jobs"].items(), key=lambda x: x[1].get("created_at") or 0):
            jobs_por_file[j.get("file")] = (jid, dict(j))
    termo = (q or "").strip().lower()
    achados = []
    for h in hist:
        f = h.get("file")
        if not f:
            continue
        t = tasks_por_file.get(f)
        st = (t or {}).get("status") or h.get("status") or "queued"
        if status and st != status:
            continue
        if pasta:
            hf = h.get("folder") or ""
            if hf != pasta and not hf.startswith(pasta + "/"):
                continue
        if termo and termo not in (h.get("name") or f).lower():
            continue
        if created_after is not None and (h.get("queued_at") or 0) < created_after:
            continue
        achados.append(h)
    achados.sort(key=lambda h: h.get("queued_at") or 0, reverse=True)
    total = len(achados)
    base = _v1_base(request)
    pagina = achados[offset:offset + limit]
    data = []
    for h in pagina:
        f = h["file"]
        jid, job = jobs_por_file.get(f, (None, None))
        data.append(_v1_item(f, job, tasks_por_file.get(f), base=base, item_id=jid or f,
                             entry=h, media=media_por_file.get(f) or {}))
    nxt = offset + len(pagina)
    return {"data": data, "total": total, "limit": limit, "offset": offset,
            "next_offset": nxt if nxt < total else None}

@v1_router.get("/transcriptions/{item_id}", response_model=V1Item, responses=_V1_ERRORS,
               tags=["Transcrições"], summary="Consulta uma transcrição")
async def v1_get_transcription(item_id: str, request: Request):
    return _v1_item_for(item_id, request)

@v1_router.get("/transcriptions/{item_id}/result", responses=_V1_ERRORS,
               tags=["Transcrições"], summary="Texto, texto com tempos e SRT")
async def v1_get_result(item_id: str, request: Request, include: "str | None" = None):
    """`?include=words` acrescenta `words`: cada palavra com início e fim exatos
    (só quando o item foi preparado para edição). Fica de fora por padrão porque
    multiplica o tamanho da resposta."""
    file, job, task = _v1_resolve(item_id)
    item = _v1_item(file, job, task, item_id=item_id)
    if item["status"] != "done":
        raise _V1HTTPError(404, "not_found", "O resultado ainda não está pronto.")
    res = _load_result_files(file)
    if res is None:
        raise _V1HTTPError(404, "not_found", "Resultado não encontrado.")
    pedidos = {p.strip() for p in (include or "").split(",") if p.strip()}
    if pedidos - {"words"}:
        raise _V1HTTPError(400, "invalid_request", "include aceita apenas: words.")
    if "words" in pedidos:
        from edicao import preparar as _prep
        base = _result_base(file)
        dados = _prep.ler(os.path.join(RESULTS_DIR, base), base)
        res = dict(res)
        res["words"] = [{"text": w["texto"], "start": w["ini"], "end": w["fim"],
                         **({"doubtful": True} if w.get("duvidosa") else {})}
                        for w in (dados or {}).get("palavras") or []] if dados else None
    return res

@v1_router.get("/transcriptions/{item_id}/files/{fmt}", responses=_V1_ERRORS,
               tags=["Transcrições"], summary="Baixa um arquivo (txt, srt, json, md, timestamps)")
async def v1_get_file(item_id: str, fmt: str, request: Request):
    if fmt not in _V1_FORMATS:
        raise _V1HTTPError(400, "invalid_request", f"fmt deve ser um de: {', '.join(_V1_FORMATS)}.")
    file, _job, _task = _v1_resolve(item_id)
    return await api_download(file, fmt, request)

@v1_router.post("/transcriptions/{item_id}/cancel", response_model=V1Item,
                responses=_V1_ERRORS, tags=["Transcrições"], summary="Cancela uma transcrição em andamento")
async def v1_cancel(item_id: str, request: Request):
    file, job, task = _v1_resolve(item_id)
    tid = None
    if job and (task or {}).get("status") in _ACTIVE_STATES:
        tid = job["task_id"]
    if not tid:
        tid = _active_task_for(file)
    if not tid:
        raise _V1HTTPError(409, "conflict", "Esta transcrição não está em andamento.")
    await api_cancel_transcribe(tid, request)
    return _v1_item_for(item_id, request)

@v1_router.delete("/transcriptions/{item_id}", responses=_V1_ERRORS,
                  tags=["Transcrições"], summary="Apaga uma transcrição")
async def v1_delete(item_id: str, request: Request, scope: str = "both"):
    """`scope`: both (padrão), transcription (mantém a mídia) ou media (só o original)."""
    if scope not in ("both", "transcription", "media"):
        raise _V1HTTPError(400, "invalid_request", "scope deve ser both, transcription ou media.")
    file, job, _task = _v1_resolve(item_id)
    await api_delete(file, request, scope=scope)
    if scope in ("both", "transcription"):
        _api_jobs_remove_file(file)
        if job:
            _api_jobs_remove(item_id)
    return {"ok": True, "id": item_id, "scope": scope}

@v1_router.get("/folders", responses=_V1_ERRORS, tags=["Pastas"], summary="Lista as pastas")
async def v1_folders(request: Request):
    return {"data": await api_folders(request)}

@v1_router.post("/folders", responses=_V1_ERRORS, tags=["Pastas"], summary="Cria uma pasta")
async def v1_folders_create(body: V1FolderIn, request: Request):
    return await api_folders_create(request, path=body.path)

@v1_router.get("/knowledge-base", responses=_V1_ERRORS, tags=["Base de conhecimento"],
               summary="Estado da base de conhecimento")
async def v1_kb(request: Request):
    return await asyncio.to_thread(kb.status, DATA_DIR, KB_DIR)

@v1_router.post("/knowledge-base/folders", responses=_V1_ERRORS, tags=["Base de conhecimento"],
                summary="Liga ou desliga uma pasta na base")
async def v1_kb_folder(body: V1KbFolderIn, request: Request):
    return await api_kb_set_folder(request, folder=body.folder,
                                   ativo="true" if body.active else "false")

# ── OpenAPI e Swagger (só rotas v1; o schema interno fica desligado) ──
_v1_openapi_cache: dict = {}

@v1_router.get("/openapi.json", include_in_schema=False)
async def v1_openapi():
    if not _v1_openapi_cache:
        _v1_openapi_cache.update(get_openapi(
            title="Whisper Transcritor API", version="1.0.0",
            description="API pública do Whisper Transcritor. Autenticação: "
                        "`Authorization: Bearer wt_live_…`.",
            routes=v1_router.routes))
    return JSONResponse(_v1_openapi_cache)

@v1_router.get("/docs", include_in_schema=False)
async def v1_docs():
    return get_swagger_ui_html(openapi_url="/api/v1/openapi.json",
                               title="Whisper Transcritor API — Swagger")

# ── Integrações: gerenciamento (só sessão de admin) ────────────
# O middleware já barra bearer (403) e equipe (403) em /api/integracoes/*; o
# _require_admin é a segunda trava. Respostas que carregam segredo vão com no-store.
_NO_STORE = {"Cache-Control": "no-store"}

def _insecure_local_on() -> bool:
    return os.environ.get("WHISPER_WEBHOOK_ALLOW_INSECURE_LOCAL", "") == "1"

def _validar_base_publica(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    if len(url) > 300:
        raise ValueError("URL pública longa demais.")
    pu = urlparse(url)
    if pu.scheme not in ("http", "https") or not pu.netloc or pu.username or pu.password \
            or pu.query or pu.fragment:
        raise ValueError("URL pública deve ser http(s)://host, sem usuário, query ou fragmento.")
    return url

@app.get("/api/integracoes/info")
async def api_integracoes_info(request: Request):
    _require_admin(request)
    return {
        "base": _v1_base(request),
        "insecure_local": _insecure_local_on(),
        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
        "limits": {"requests_per_minute": apikeys.RATE_PER_MIN,
                   "creations_per_minute": apikeys.CREATE_PER_MIN,
                   "max_open_jobs": apikeys.MAX_QUEUE,
                   "signature_tolerance_seconds": webhooks.SIGNATURE_TOLERANCE},
        "yt_dlp": bool(YT_DLP_OK),
    }

@app.get("/api/integracoes/chaves")
async def api_integracoes_chaves(request: Request):
    _require_admin(request)
    return JSONResponse(apikeys.list_keys(), headers=_NO_STORE)

@app.post("/api/integracoes/chaves")
async def api_integracoes_chaves_criar(request: Request, name: str = Form(...),
                                       description: str = Form("")):
    """Cria a chave. O texto dela só existe nesta resposta (mostrar uma vez)."""
    _require_admin(request)
    try:
        rec, chave = apikeys.create_key(name, description)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return JSONResponse({"key": chave, "record": rec}, headers=_NO_STORE)

@app.post("/api/integracoes/chaves/{kid}/revogar")
async def api_integracoes_chaves_revogar(kid: str, request: Request):
    _require_admin(request)
    if not apikeys.revoke(kid):
        raise HTTPException(404, "Chave não encontrada.")
    return JSONResponse({"ok": True}, headers=_NO_STORE)

@app.get("/api/integracoes/webhook")
async def api_integracoes_webhook(request: Request):
    _require_admin(request)
    return JSONResponse({**webhooks.public_config(), "insecure_local": _insecure_local_on()},
                        headers=_NO_STORE)

@app.post("/api/integracoes/webhook")
async def api_integracoes_webhook_salvar(request: Request):
    """Salva só os campos enviados. Campo vazio limpa (por isso lê o form cru:
    o FastAPI trocaria "" por None, que significaria "não mexer")."""
    _require_admin(request)
    form = await request.form()
    kw = {}
    try:
        if "default_url" in form:
            kw["default_url"] = str(form["default_url"])
        if "include_text" in form:
            kw["include_text_default"] = str(form["include_text"]).strip().lower() == "true"
        if "public_base_url" in form:
            kw["public_base_url"] = _validar_base_publica(str(form["public_base_url"]))
        cfg = webhooks.set_config(**kw)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return JSONResponse({**cfg, "insecure_local": _insecure_local_on()}, headers=_NO_STORE)

@app.post("/api/integracoes/webhook/segredo")
async def api_integracoes_webhook_segredo(request: Request):
    """Gera (ou rotaciona) o segredo. Aparece uma única vez, nesta resposta."""
    _require_admin(request)
    segredo = webhooks.rotate_secret()
    return JSONResponse({"secret": segredo, "hint": webhooks.secret_hint(segredo),
                         **webhooks.public_config()}, headers=_NO_STORE)

@app.post("/api/integracoes/webhook/teste")
async def api_integracoes_webhook_teste(request: Request):
    """Envia um `webhook.test` para a URL padrão e devolve o resultado (HTTP e tempo)."""
    _require_admin(request)
    cfg = webhooks.get_config()
    if not cfg["default_url"]:
        raise HTTPException(400, "Defina a URL padrão do webhook antes de testar.")
    if not cfg["secret"]:
        raise HTTPException(409, "Gere o segredo do webhook antes de testar.")
    did = webhooks.enqueue("webhook.test", None,
                           {"message": "Teste de webhook do Whisper Transcritor."},
                           cfg["default_url"], max_attempts=1)
    worker_vivo = webhooks._worker is not None and webhooks._worker.is_alive()
    if not worker_vivo:
        await asyncio.to_thread(webhooks.attempt_now, did)
    for _ in range(300):      # até ~15 s: o worker envia, a gente só espera a 1ª tentativa
        d = webhooks.get_delivery(did)
        if d and (d["attempts"] or d["status"] != "pending"):
            break
        await asyncio.sleep(0.05)
    d = webhooks.get_delivery(did) or {}
    att = (d.get("attempts") or [{}])[-1]
    return JSONResponse({"ok": d.get("status") == "delivered", "delivery_id": did,
                         "http_status": att.get("http_status"), "ms": att.get("ms"),
                         "error": att.get("error"), "response": att.get("response")},
                        headers=_NO_STORE)

@app.get("/api/integracoes/entregas")
async def api_integracoes_entregas(request: Request):
    _require_admin(request)
    return JSONResponse(webhooks.list_deliveries(100), headers=_NO_STORE)

@app.post("/api/integracoes/entregas/{delivery_id}/reenviar")
async def api_integracoes_entregas_reenviar(delivery_id: str, request: Request):
    _require_admin(request)
    novo = webhooks.resend(delivery_id)
    if not novo:
        raise HTTPException(404, "Entrega não encontrada.")
    return JSONResponse({"ok": True, "id": novo}, headers=_NO_STORE)

@app.get("/api/integracoes/uso")
async def api_integracoes_uso(request: Request):
    """Últimas 50 chamadas feitas com chave (sem headers, query nem corpo)."""
    _require_admin(request)
    nomes = {k["id"]: k["name"] for k in apikeys.list_keys()}
    uso = [{**u, "key_name": nomes.get(u["kid"], "?")} for u in apikeys.recent_usage(50)]
    return JSONResponse(uso, headers=_NO_STORE)

app.include_router(v1_router)


def _reexec_into_venv_if_needed() -> None:
    """Garante que o app rode SEMPRE no Python do venv do projeto.

    Se alguém iniciar com o `python3` do sistema (ex.: `python3 whisper-app.py`),
    o processo acaba usando um yt-dlp mais antigo — e o `/api/ytdlp/status` passa
    a reportar "desatualizado" para sempre, além do botão "Atualizar agora" falhar
    (o yt-dlp-ejs exige Python 3.10+). Aqui detectamos isso e re-executamos o
    próprio script no `venv/bin/python`, corrigindo sozinho em vez de depender de
    o usuário lembrar de usar o interpretador certo."""
    import sys, os
    script_dir = os.path.dirname(os.path.abspath(__file__))
    venv_dir   = os.path.join(script_dir, "venv")
    venv_py    = os.path.join(venv_dir, "bin", "python")
    # sys.prefix aponta para a raiz do venv quando já estamos dentro dele; isso
    # evita o problema de resolver symlinks (venv/bin/python costuma apontar para
    # o Python-base) que poderia causar um loop de re-exec.
    already_in_venv = os.path.abspath(sys.prefix) == os.path.abspath(venv_dir)
    if os.path.exists(venv_py) and not already_in_venv:
        print(f"↻  Reiniciando no Python do venv ({venv_py})…")
        os.execv(venv_py, [venv_py, os.path.abspath(__file__), *sys.argv[1:]])

if __name__ == "__main__":
    _reexec_into_venv_if_needed()
    # Endereço e porta configuráveis para rodar em contêiner (o Docker precisa de
    # 0.0.0.0 para a porta ser alcançável de fora). O padrão continua o de sempre:
    # só a própria máquina, na 7860.
    _host = os.environ.get("WHISPER_HOST", "127.0.0.1")
    _port = int(os.environ.get("WHISPER_PORT", "7860"))
    print(f"✅  Whisper Transcritor → http://{_host}:{_port}")
    uvicorn.run(app, host=_host, port=_port, log_level="warning")
