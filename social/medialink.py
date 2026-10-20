"""Métricas e download de qualquer rede social, via yt-dlp.

Cobre TikTok, YouTube, Facebook, X/Twitter, Kwai, Vimeo, Twitch e +1000 sites.
Normaliza tudo para o MESMO formato de row do Instagram, então a grade, os
filtros, o outlier score e o Excel funcionam sem código específico por rede.
"""
import datetime as dt
import os
import re

from .core import DATA_DIR, MEDIA_DIR


def _safe_url(u) -> str:
    """URL de linha de coleta vem do extrator (webpage_url do yt-dlp, logo do
    site de terceiros). Só http(s) e sem aspas, contrabarra, espaço ou caracteres
    de controle — essa URL depois vira parte de scripts do navegador logado."""
    u = str(u or "").strip()
    if not re.match(r"^https?://", u, re.I) or re.search(r"[\x00-\x20'\"`\\<>]", u):
        return ""
    return u

# Redes cujo perfil/canal rende uma lista de vídeos (não um vídeo só)
PLATFORM_NAMES = {
    "TikTok": "TikTok", "Youtube": "YouTube", "YoutubeTab": "YouTube",
    "Instagram": "Instagram", "Facebook": "Facebook", "Twitter": "X (Twitter)",
    "Kwai": "Kwai", "Vimeo": "Vimeo", "Twitch": "Twitch",
}


def _safe(s):
    return re.sub(r"[^\w\-.]", "_", s or "")[:60]


def platform_of(info):
    key = (info.get("extractor_key") or info.get("extractor") or "").split(":")[0]
    return PLATFORM_NAMES.get(key, key or "Desconhecido")


def _ts(info):
    if info.get("timestamp"):
        return int(info["timestamp"])
    d = info.get("upload_date")  # YYYYMMDD
    if d and len(str(d)) == 8:
        try:
            return int(dt.datetime.strptime(str(d), "%Y%m%d").timestamp())
        except ValueError:
            pass
    return None


def _thumb(info):
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = info.get("thumbnails") or []
    if thumbs:
        return max(thumbs, key=lambda t: (t.get("width") or 0)).get("url")
    return None


def _row(info, platform=None):
    """Converte um item do yt-dlp no row usado pelo resto do app."""
    ts = _ts(info)
    dur = info.get("duration")
    caption = info.get("description") or info.get("title") or ""
    return {
        "code": info.get("id") or "",
        "url": _safe_url(info.get("webpage_url") or info.get("url") or ""),
        "type": "Reel/Vídeo",
        "pinned": False,
        "date": dt.datetime.fromtimestamp(ts).isoformat() if ts else None,
        "ts": ts,
        "caption": caption,
        "hashtags": re.findall(r"#(\w+)", caption),
        "likes": info.get("like_count") or 0,
        "comments": info.get("comment_count") or 0,
        "reshares": info.get("repost_count") or 0,
        "views": info.get("view_count"),
        "duration_s": round(dur, 1) if dur else None,
        "followers": info.get("channel_follower_count"),
        "thumb_url": _thumb(info),
        "media_urls": [{"type": "video", "url": info.get("url")}]
                      if info.get("url", "").startswith("http") else [],
        "username": (info.get("uploader_id") or info.get("uploader")
                     or info.get("channel") or ""),
        "platform": platform or platform_of(info),
        "title": info.get("title") or "",
    }


def _ydl(extra=None, cookies_browser=None):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "noprogress": True,
            "ignoreerrors": True, "extract_flat": False,
            # Não procurar plugins. O construtor do YoutubeDL varre TODO o
            # sys.path atrás de `yt_dlp_plugins` — o site-packages inteiro,
            # torch e whisper incluídos. Num diretório sincronizado pelo iCloud
            # isso vira milhares de leituras de arquivo que o sistema precisa
            # trazer de volta da nuvem, e o download fica pendurado ANTES de
            # tocar na rede: 90s sem sair do lugar, contra 2s com isto ligado.
            # Nada é perdido — este projeto não usa plugin de yt-dlp.
            "plugin_dirs": []}
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    opts.update(extra or {})
    return yt_dlp.YoutubeDL(opts)


def _detail(video_url, platform, cookies_browser, fallback, tries=3):
    """Extração completa de um vídeo — é aqui que views/likes aparecem.

    O YouTube devolve erros transitórios ("page needs to be reloaded") e
    bot-checks sob concorrência, então vale repetir com espera crescente.
    """
    import time
    for attempt in range(tries):
        try:
            with _ydl({"noplaylist": True}, cookies_browser) as ydl:
                info = ydl.extract_info(video_url, download=False)
            if info and (info.get("view_count") is not None or info.get("duration")):
                return _row(info, platform)
        except Exception:
            pass
        time.sleep(1.5 * (attempt + 1))
    return _row(fallback, platform)      # ao menos título/thumb da lista rasa


def probe(url, max_items=60, cookies_browser=None, on_progress=None):
    """Lê métricas SEM baixar. Aceita link de vídeo único ou de perfil/canal.

    Perfil roda em duas fases: lista rasa (rápida) e depois os detalhes de cada
    vídeo em paralelo — a lista rasa não traz views/likes em nenhuma rede.
    """
    url = url.strip()
    if not url.startswith("http"):
        raise RuntimeError("informe uma URL completa (https://…)")

    with _ydl({"extract_flat": "in_playlist", "playlistend": int(max_items)},
              cookies_browser) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError("não consegui ler essa URL (privada, removida ou "
                           "exige login — tente marcar 'usar login do Chrome')")

    platform = platform_of(info)
    entries = info.get("entries")

    if entries is None:                      # vídeo único: info já veio completa
        rows = [_row(info, platform)]
        profile = {"username": rows[0]["username"],
                   "full_name": info.get("uploader") or info.get("channel"),
                   "followers": info.get("channel_follower_count"),
                   "profile_pic": None, "platform": platform}
        if on_progress:
            on_progress(1, 1)
        return {"platform": platform, "profile": profile, "rows": rows}

    import concurrent.futures
    entries = [e for e in entries if e][:int(max_items)]
    total, done = len(entries), [0]

    def work(e):
        row = _detail(e.get("url") or e.get("webpage_url"), platform,
                      cookies_browser, e)
        done[0] += 1
        if on_progress:
            on_progress(done[0], total)
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        rows = list(ex.map(work, entries))

    followers = next((r["followers"] for r in rows if r.get("followers")), None)
    profile = {
        "username": (info.get("uploader_id") or info.get("channel")
                     or info.get("title") or ""),
        "full_name": info.get("uploader") or info.get("channel") or info.get("title"),
        "followers": followers or info.get("channel_follower_count"),
        "profile_pic": None, "platform": platform,
        "posts_total": info.get("playlist_count"),
    }
    return {"platform": platform, "profile": profile, "rows": rows}


def save_dataset(probe_result):
    """Grava o resultado como dataset, para aparecer na lista lateral."""
    rows = probe_result["rows"]
    prof = probe_result["profile"]
    name = _safe(prof.get("username") or probe_result["platform"]) or "link"
    ds_id = f"{name}_{dt.datetime.now():%Y-%m-%d_%H%M}"
    path = os.path.join(DATA_DIR, ds_id + ".json")
    payload = {"collected_at": dt.datetime.now().isoformat(),
               "source": "yt-dlp", "platform": probe_result["platform"],
               "profile": prof, "count": len(rows), "rows": rows}
    import json
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    return ds_id, path


# Extensões que reconhecemos como imagem ao nomear o que veio do CDN.
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".heic"}


# O Instagram hoje monta o link do post com o autor no meio
# (/<usuario>/reel/<code>/), mas o extractor do yt-dlp foi escrito para o
# formato canônico (/reel/<code>/). Reduzir ao canônico antes de entregar tira
# uma variável do caminho e não muda o destino: o código do post é o mesmo.
_IG_COM_AUTOR = re.compile(
    r"^(https?://(?:www\.)?instagram\.com)/[^/]+/(p|tv|reel|reels)/([^/?#&]+)", re.I)


# Atalhos do Facebook. O botão "Compartilhar" do app gera /share/v/<id>/ ou
# /share/r/<id>/, e o link curto é fb.watch/<id>/ — nenhum dos três tem
# extractor no yt-dlp: caem no genérico, que não sabe tirar vídeo do Facebook.
# O endereço real está do outro lado do redirecionamento.
_FB_ATALHO = re.compile(
    r"^https?://(?:[\w-]+\.)?(?:facebook\.com/share/|fb\.watch/)", re.I)
_FB_HOSTS = ("facebook.com", "fb.watch", "fb.com")


def expandir_atalho(url, timeout=15):
    """Segue o redirecionamento de um atalho do Facebook. Devolve como veio
    se não for atalho, se a rede falhar, ou se o destino sair do Facebook —
    seguir para fora seria buscar outra coisa, não o vídeo pedido."""
    if not _FB_ATALHO.match((url or "").strip()):
        return url
    try:
        import requests
        from urllib.parse import urlparse
        from .downloader import UA        # mesma identificação do resto do projeto
        r = requests.head(url, allow_redirects=True, timeout=timeout,
                          headers={"User-Agent": UA})
        destino = r.url or url
        host = (urlparse(destino).hostname or "").lower()
        if not any(host == h or host.endswith("." + h) for h in _FB_HOSTS):
            return url
        return destino
    except Exception:      # noqa: BLE001 — atalho que não expande segue como veio
        return url


def normalizar_url(url):
    """Reduz o link ao formato que o extractor espera. Fora do Instagram, devolve como veio."""
    m = _IG_COM_AUTOR.match((url or "").strip())
    if not m:
        return url
    dominio, tipo, code = m.groups()
    tipo = "reel" if tipo.lower() in ("reel", "reels") else tipo.lower()
    return f"{dominio}/{tipo}/{code}/"


def _melhor_imagem(entry):
    """URL da maior imagem de um item.

    O extractor do Instagram NÃO transforma foto em `format` — ele joga as
    variantes de `image_versions2` em `thumbnails` e, se o post não tiver
    vídeo nenhum, levanta "There is no video in this post". Por isso um post
    de foto (ou o item-foto de um carrossel) só é alcançável por aqui.
    """
    thumbs = [t for t in (entry.get("thumbnails") or []) if t.get("url")]
    if not thumbs:
        return entry.get("thumbnail")
    # Ordem explícita em vez de "o último da lista": o extractor inverte a
    # lista, e depender disso quebra em silêncio se ele parar de inverter.
    return max(thumbs, key=lambda t: ((t.get("width") or 0) * (t.get("height") or 0),
                                      t.get("preference") or 0)).get("url")


def _ext_de_imagem(url):
    ext = os.path.splitext((url or "").split("?")[0])[1].lower()
    return ext if ext in IMAGE_EXTS else ".jpg"


# Como o yt-dlp nomeia o que grava ao lado da mídia, por tipo de extra.
EXTRA_EXTS = {
    "capa":    (".jpg", ".jpeg", ".png", ".webp"),
    "legendas": (".srt", ".vtt", ".ass"),
    "meta":    (".info.json",),
}


def _extras_no_diretorio(dest, midias):
    """Separa, do que sobrou em `dest`, o que é capa, legenda e metadados.

    O yt-dlp grava esses arquivos ao lado da mídia com o mesmo nome-base, mas
    a extensão varia com o site (.webp ou .jpg na capa, .vtt ou .srt na
    legenda). Classificar pelo que EXISTE no disco evita adivinhar o nome.
    """
    achados = {}
    ja_usados = {os.path.abspath(m) for m in midias}
    for nome in sorted(os.listdir(dest)):
        caminho = os.path.join(dest, nome)
        if not os.path.isfile(caminho) or os.path.abspath(caminho) in ja_usados:
            continue
        for tipo, exts in EXTRA_EXTS.items():
            if nome.lower().endswith(exts) and tipo not in achados:
                achados[tipo] = caminho
                break
    return achados


_IG_ALFABETO = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def _ig_pk(code):
    """Número do post a partir do shortcode (a mesma conta do yt-dlp). O
    shortcode de post privado traz 28 caracteres extras no fim."""
    code = str(code or "")
    if len(code) > 28:
        code = code[:-28]
    n = 0
    for ch in code:
        i = _IG_ALFABETO.find(ch)
        if i < 0:
            return None
        n = n * 64 + i
    return n if code else None


def _mesmo_post_instagram(url, media_id):
    """False só quando dá para provar que `media_id` é de OUTRO post do
    Instagram. Fora do Instagram, ou sem id para comparar, não há o que checar."""
    from .intercept import ig_shortcode
    code = ig_shortcode(url)
    a, b = _ig_pk(code), _ig_pk(media_id)
    if a is None or b is None:       # um dos dois não é shortcode: nada a provar
        return True
    return a == b


def download_all(url, dest=None, audio_only=False, cookies_browser=None,
                 on_progress=None, extras=None, fmt=None, merge_to="mp4",
                 audio_codec="mp3", audio_quality=None):
    """Baixa TODAS as mídias do link, em ordem. Devolve `files` (lista).

    Um post de rede social não é sempre um arquivo: pode ser um carrossel com
    várias fotos, vários vídeos ou os dois misturados. `download()` pedia
    `noplaylist`, então trazia só o primeiro item e o resto se perdia em
    silêncio — e um post só de foto nem chegava a baixar, porque o yt-dlp
    trata "sem vídeo" como erro.

    Aqui a playlist fica ligada, o erro de "sem vídeo" deixa de ser fatal, e o
    que sobrou como imagem é baixado do CDN pelo caminho já validado do
    downloader (allowlist de host, tamanho mínimo, magic bytes).
    """
    url = normalizar_url(expandir_atalho(url))
    dest = dest or os.path.join(MEDIA_DIR, "links")
    os.makedirs(dest, exist_ok=True)
    from . import downloader

    baixados = []

    def hook(d):
        if d.get("status") == "downloading" and on_progress:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            on_progress(d.get("downloaded_bytes", 0), total,
                        os.path.basename(d.get("filename") or ""))
        elif d.get("status") == "finished" and d.get("filename"):
            baixados.append(d["filename"])

    opts = {
        "outtmpl": os.path.join(
            dest, "%(playlist_index|0)s_%(extractor_key)s_%(id)s.%(ext)s"),
        "progress_hooks": [hook],
        "noplaylist": False,          # o carrossel É a playlist que queremos
        "ignore_no_formats_error": True,   # post de foto não é falha
        # `fmt` vem de quem chamou (a qualidade escolhida na tela). Sem ele,
        # o padrão histórico: a melhor qualidade disponível.
        "format": fmt or ("bestaudio/best" if audio_only
                          else "bestvideo*+bestaudio/best"),
    }
    if merge_to:
        opts["merge_output_format"] = merge_to
    if audio_only:
        pp = {"key": "FFmpegExtractAudio", "preferredcodec": audio_codec}
        if audio_quality is not None:
            pp["preferredquality"] = audio_quality
        opts["postprocessors"] = [pp]

    # Capa, legendas e metadados: gravados COMO ARQUIVO ao lado da mídia, não
    # só embutidos. Embutido é invisível — quem marcou a opção quer poder abrir
    # a capa e ler a legenda, e é isso que a Biblioteca passa a mostrar.
    extras = extras or {}
    if extras.get("thumbnail"):
        opts["writethumbnail"] = True
    if extras.get("metadata"):
        opts["writeinfojson"] = True
    if extras.get("subtitles"):
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = bool(extras.get("auto_subs"))
        opts["subtitleslangs"] = [x.strip() for x in
                                  (extras.get("sub_langs") or "pt,en").split(",") if x.strip()] or ["pt"]
        opts.setdefault("postprocessors", []).append(
            {"key": "FFmpegSubtitlesConvertor", "format": "srt"})

    import time
    info = None
    for tentativa in range(3):
        try:
            with _ydl(opts, cookies_browser) as ydl:
                info = ydl.extract_info(url, download=True)
            break
        except Exception:
            info = None
            if tentativa < 2:
                time.sleep(2 * (tentativa + 1))

    # O yt-dlp extrai pelo código do link, mas o que entra na Biblioteca tem
    # que ser comprovadamente desse post: id diferente (redirecionamento para
    # outro post, extractor trocado) descarta o resultado inteiro.
    if info and not _mesmo_post_instagram(url, info.get("id")):
        info = None
        baixados.clear()

    entradas = []
    if info:
        entradas = list(info.get("entries") or [info])

    arquivos = []
    for i, entrada in enumerate(entradas, 1):
        if not isinstance(entrada, dict):
            continue
        # 1) o yt-dlp já gravou (vídeo, ou áudio extraído dele)
        caminho = None
        for d in (entrada.get("requested_downloads") or []):
            caminho = d.get("filepath") or d.get("_filename") or caminho
        if caminho and audio_only:
            mp3 = os.path.splitext(caminho)[0] + ".mp3"
            if os.path.isfile(mp3):
                caminho = mp3
        if caminho and os.path.isfile(caminho):
            arquivos.append(caminho)
            continue
        # 2) não gravou porque é foto — o áudio de uma foto não existe, então
        #    em audio_only ela é simplesmente pulada.
        if audio_only:
            continue
        img = _melhor_imagem(entrada)
        if not img:
            continue
        nome = _safe(f"{i}_{entrada.get('id') or 'img'}") + _ext_de_imagem(img)
        alvo = os.path.join(dest, nome)
        try:
            downloader.download_media(img, alvo, timeout=120)
        except Exception:
            continue          # um item ilegível não pode derrubar o post inteiro
        arquivos.append(alvo)

    # Sem entries utilizáveis (post privado, extractor quebrado): o navegador
    # logado ainda resolve. `baixados` cobre o caso do hook ter gravado algo
    # que não apareceu em requested_downloads.
    if not arquivos:
        arquivos = [f for f in baixados if os.path.isfile(f)]
    if not arquivos:
        if audio_only:
            raise RuntimeError("não consegui extrair o áudio dessa URL "
                               "(tente baixar o vídeo e converter depois)")
        via_navegador = _download_via_browser(url, dest, on_progress)
        via_navegador["files"] = [via_navegador["file"]]
        return via_navegador

    return {"dest": dest, "files": arquivos, "file": arquivos[0],
            "extras": _extras_no_diretorio(dest, arquivos) if extras else {},
            "title": (info or {}).get("title"),
            "platform": platform_of(info or {}), "via": "yt-dlp",
            "row": _row(info) if info else None}


def _download_via_browser(url, dest, on_progress=None):
    """Plano B: o navegador logado resolve a URL do CDN e o Python baixa.

    Cobre o que o yt-dlp não alcança — Instagram, YouTube com proteção de
    token e qualquer conteúdo que exija a sessão do usuário.
    """
    from . import intercept
    from . import downloader
    found = intercept.resolve_media(url)
    code = intercept.ig_shortcode(url)
    if code and found.get("code") != code:
        # resolve_media já recusa isto; repetido aqui porque o arquivo que sai
        # daqui vai direto para a Biblioteca como se fosse deste post.
        raise RuntimeError("a mídia achada na página não é deste post")
    media = found.get("video") or found.get("image")
    ext = ".mp4" if found.get("video") else ".jpg"
    name = _safe(re.sub(r"^https?://", "", url).replace("/", "_")) + ext
    path = os.path.join(dest, name)

    # A URL vem do og:video/og:image da página — ou seja, de conteúdo controlado
    # por quem publicou o post. Baixar isso com um requests.get solto deixaria o
    # servidor buscar qualquer endereço (inclusive interno) a mando de terceiro.
    # download_media aplica a mesma defesa do caminho principal: allowlist de CDN
    # verificada a cada hop de redirect, tamanho mínimo e conferência de magic
    # bytes (para não salvar uma página de erro com extensão .mp4).
    if not media:
        raise RuntimeError("nenhuma mídia encontrada na página")
    downloader.download_media(media, path, timeout=120)
    if on_progress:
        try:
            on_progress(os.path.getsize(path), os.path.getsize(path), name)
        except OSError:
            pass
    note = ""
    if not found.get("video"):
        note = ("Só a imagem estava disponível nessa página. Se era um vídeo, "
                "faça login nessa rede dentro do ego lite e tente de novo.")
    return {"dest": dest, "file": path, "title": found.get("title") or name,
            "platform": "navegador", "via": "browser", "note": note, "row": None,
            "code": found.get("code")}


def download(url, dest=None, audio_only=False, cookies_browser=None,
             on_progress=None, fmt=None, merge_to="mp4", audio_codec="mp3",
             audio_quality=None):
    """Baixa o vídeo (ou só o áudio). Sem `fmt`, na melhor qualidade disponível."""
    url = normalizar_url(expandir_atalho(url))
    dest = dest or os.path.join(MEDIA_DIR, "links")
    os.makedirs(dest, exist_ok=True)
    saved = []

    def hook(d):
        if d.get("status") == "downloading" and on_progress:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            on_progress(d.get("downloaded_bytes", 0), total,
                        os.path.basename(d.get("filename") or ""))
        elif d.get("status") == "finished":
            saved.append(d.get("filename"))

    opts = {
        "outtmpl": os.path.join(dest, "%(extractor_key)s_%(uploader_id)s_%(id)s.%(ext)s"),
        "progress_hooks": [hook],
        "noplaylist": True,
        "format": fmt or ("bestaudio/best" if audio_only else
                          "bestvideo*+bestaudio/best"),
    }
    if merge_to:
        opts["merge_output_format"] = merge_to
    if audio_only:
        pp = {"key": "FFmpegExtractAudio", "preferredcodec": audio_codec}
        if audio_quality is not None:
            pp["preferredquality"] = audio_quality
        opts["postprocessors"] = [pp]
    opts["ignoreerrors"] = False        # queremos ver a falha p/ cair no plano B
    # TikTok em particular quebra de forma intermitente ("Unable to extract
    # universal data for rehydration" — yt-dlp/yt-dlp#17332, em aberto): a
    # mesma URL falha numa tentativa e baixa normalmente na próxima, sem
    # nenhuma mudança de nossa parte. Repetir algumas vezes antes de cair
    # pro plano B (navegador) resolve a maioria desses casos.
    import time
    info = None
    for attempt in range(3):
        try:
            with _ydl(opts, cookies_browser) as ydl:
                info = ydl.extract_info(url, download=True)
            break
        except Exception:
            info = None
            if attempt < 2:
                time.sleep(2 * (attempt + 1))

    # o arquivo final pode ser o mesclado (vídeo+áudio), com nome diferente
    final = None
    if info:
        for d in (info.get("requested_downloads") or []):
            final = d.get("filepath") or d.get("_filename") or final
    if not final and saved:
        final = saved[-1]
    if final and audio_only:
        mp3 = os.path.splitext(final)[0] + ".mp3"
        if os.path.isfile(mp3):
            final = mp3

    if not final or not os.path.isfile(final):
        if audio_only:
            raise RuntimeError("não consegui extrair o áudio dessa URL "
                               "(tente baixar o vídeo e converter depois)")
        return _download_via_browser(url, dest, on_progress)

    return {"dest": dest, "file": final, "title": info.get("title"),
            "platform": platform_of(info), "via": "yt-dlp", "row": _row(info)}
