"""Coleta via ego-lite (subprocesso `ego-browser nodejs`).

Dois modos:
  - collect_profile(username, ...)  → pagina o feed do perfil (API interna logada)
  - resolve_urls(urls, ...)         → resolve URLs de posts/reels individuais

Ambos gravam um dataset JSON em social/data e devolvem (ds_id, path). O formato do
payload é o mesmo do IGSorter, então social/core.normalize_item consome os dois.
"""
import datetime as dt
import os
import re
import shutil
import subprocess
import threading

from .core import DATA_DIR

# ── modo perfil (feed) ──────────────────────────────────────────
# Igual ao IGSorter: pagina https://www.instagram.com/api/v1/feed/user/<user>/
NODE_PROFILE = r"""
const USERNAME = '%(username)s'
const MAX_POSTS = %(max_posts)d
const SINCE_TS = %(since_ts)d  // 0 = sem limite de período
const OUT_FILE = '%(out_file)s'

const task = await useOrCreateTaskSpace('social coleta')
cliLog('task space id: ' + task.id)

await openOrReuseTab('https://www.instagram.com/' + USERNAME + '/', { wait: true, timeout: 30 })
await wait(3)

const info = await pageInfo()
if (info && info.dialog) { await cdp('Page.handleJavaScriptDialog', { accept: true }) }
// `sessionid` é HttpOnly (invisível ao JS) e o formulário de login não aparece
// num perfil visto deslogado — `ds_user_id` é o sinal que o JS enxerga.
const loggedIn = await js(String.raw`(() => /(^|;\s*)ds_user_id=/.test(document.cookie))()`)
if (!loggedIn) {
  cliLog('NOT_LOGGED_IN')
} else {

let profile = null
try {
  profile = await js(String.raw`(() => {
    const parseNum = (s) => {
      if (!s) return null
      const str = String(s).trim()
      const m = str.match(/([\d][\d.,\s]*)\s*(K|M|B|mil|mi|bi)?/i)
      if (!m) return null
      let raw = m[1].replace(/\s/g, '')
      const suf = (m[2] || '').toLowerCase()
      let n
      if (suf) {
        n = parseFloat(raw.replace(',', '.'))
        if (suf === 'k' || suf === 'mil') n *= 1e3
        else if (suf === 'm' || suf === 'mi') n *= 1e6
        else if (suf === 'b' || suf === 'bi') n *= 1e9
      } else {
        n = parseFloat(raw.replace(/[.,]/g, ''))
      }
      return isNaN(n) ? null : Math.round(n)
    }
    const out = { username: null, full_name: null, followers: null, following: null,
                  posts_total: null, is_private: null, profile_pic: null }
    const pick = (re) => {
      const el = [...document.querySelectorAll('header a, header span, a[href*="followers"], a[href*="following"]')]
        .find(e => re.test(e.innerText || ''))
      return el ? parseNum(el.innerText) : null
    }
    out.followers = pick(/seguidores|followers/i)
    out.following = pick(/seguindo|following/i)
    const meta = document.querySelector('meta[property="og:description"]')
    if (meta && meta.content) {
      const c = meta.content
      const g = (re) => { const m = c.match(re); return m ? parseNum(m[1]) : null }
      if (out.followers == null) out.followers = g(/([\d.,]+\s*(?:K|M|B|mil|mi|bi)?)\s*(?:Followers|seguidores)/i)
      if (out.following == null) out.following = g(/([\d.,]+\s*(?:K|M|B|mil|mi|bi)?)\s*(?:Following|seguindo)/i)
      out.posts_total = g(/([\d.,]+\s*(?:K|M|B|mil|mi|bi)?)\s*(?:Posts|publica)/i)
    }
    const img = document.querySelector('header img')
    if (img) out.profile_pic = img.src
    const mt = (document.title || '').match(/^(.*?)\s*\(@/)
    if (mt) out.full_name = mt[1].trim()
    return out
  })()`)
} catch (e) { cliLog('perfil da pagina falhou: ' + e.message) }

const items = []
let maxId = ''
let pages = 0
while (items.length < MAX_POSTS && pages < Math.ceil(MAX_POSTS / 33) + 2) {
  pages++
  const url = 'https://www.instagram.com/api/v1/feed/user/' + USERNAME +
    '/username/?count=33' + (maxId ? '&max_id=' + encodeURIComponent(maxId) : '')
  let body
  try {
    body = await browserFetch(url, { headers: { 'x-ig-app-id': '936619743392459', 'x-requested-with': 'XMLHttpRequest' } })
  } catch (e) {
    // Deslogado, o Instagram responde 401 {"require_login":true} — o
    // browserFetch levanta erro em vez de devolver o corpo.
    if (/HTTP 40[13]/.test(e.message)) { cliLog('LOGIN_REQUIRED'); break }
    cliLog('PAGE_FAIL ' + pages + ': ' + e.message); break
  }
  // Logado, o Instagram passou a redirecionar esta rota para a home (HTML):
  // a API do feed não serve mais o web. Sinaliza para o Python cair na
  // interceptação, que lê o que a própria página carrega.
  if (typeof body === 'string' && body.trimStart().startsWith('<')) { cliLog('FEED_API_BLOCKED'); break }
  const j = typeof body === 'string' ? JSON.parse(body) : body
  if (j && (j.message === 'login_required' || j.require_login)) { cliLog('LOGIN_REQUIRED'); break }
  if (!j || !Array.isArray(j.items) || j.items.length === 0) { cliLog('NO_ITEMS page ' + pages); break }
  items.push(...j.items)
  cliLog('PROGRESS ' + items.length)
  const oldest = j.items[j.items.length - 1]
  if (SINCE_TS > 0 && oldest && oldest.taken_at && oldest.taken_at < SINCE_TS) break
  if (!j.more_available || !j.next_max_id) break
  maxId = j.next_max_id
  await wait(2.5 + Math.random() * 2.5)
}

let finalItems = items
if (SINCE_TS > 0) finalItems = finalItems.filter(it => !it.taken_at || it.taken_at >= SINCE_TS)
finalItems = finalItems.slice(0, MAX_POSTS)

const u0 = finalItems.length ? (finalItems[0].user || {}) : {}
if (!profile) profile = {}
profile.username   = profile.username   || u0.username || USERNAME
profile.full_name   = u0.full_name || profile.full_name || null
profile.profile_pic = u0.profile_pic_url || profile.profile_pic || null
if (profile.is_private == null) profile.is_private = u0.is_private ?? null
profile.is_verified = u0.is_verified ?? null
cliLog('PERFIL ' + profile.username + ' | seguidores: ' + profile.followers)
const payload = { collected_at: new Date().toISOString(), source: 'feed_api',
  since_ts: SINCE_TS || null,
  profile, count: finalItems.length, items: finalItems }

try {
  const fs = await import('fs')
  fs.writeFileSync(OUT_FILE, JSON.stringify(payload))
  cliLog('SAVED:' + OUT_FILE)
} catch (e) {
  cliLog('BEGIN_IGSORTER_JSON')
  cliLog(JSON.stringify(payload))
  cliLog('END_IGSORTER_JSON')
}
}
await completeTaskSpace(task.id, { keep: false })
"""

# ── modo URLs (posts/reels individuais) ─────────────────────────
# Recebe uma lista de media_ids (calculados em Python a partir do shortcode) e
# busca cada um na API interna /media/<pk>/info/, que devolve o item no MESMO
# formato do feed — reaproveitando toda a normalização.
NODE_URLS = r"""
const IDS = %(ids_json)s   // [{pk:'123', code:'ABC'}, ...]
const OUT_FILE = '%(out_file)s'

const task = await useOrCreateTaskSpace('social urls')
cliLog('task space id: ' + task.id)

await openOrReuseTab('https://www.instagram.com/', { wait: true, timeout: 30 })
await wait(2)

// `sessionid` é HttpOnly (invisível ao JS) e o formulário de login não aparece
// num perfil visto deslogado — `ds_user_id` é o sinal que o JS enxerga.
const loggedIn = await js(String.raw`(() => /(^|;\s*)ds_user_id=/.test(document.cookie))()`)
if (!loggedIn) {
  cliLog('NOT_LOGGED_IN')
} else {
  const items = []
  for (let i = 0; i < IDS.length; i++) {
    const { pk, code } = IDS[i]
    const url = 'https://www.instagram.com/api/v1/media/' + pk + '/info/'
    let body
    try {
      body = await browserFetch(url, { headers: { 'x-ig-app-id': '936619743392459', 'x-requested-with': 'XMLHttpRequest' } })
    } catch (e) {
      if (/HTTP 40[13]/.test(e.message)) { cliLog('LOGIN_REQUIRED'); break }
      cliLog('URL_FAIL ' + code + ': ' + e.message); continue
    }
    if (typeof body === 'string' && body.trimStart().startsWith('<')) { cliLog('MEDIA_API_BLOCKED'); break }
    const j = typeof body === 'string' ? JSON.parse(body) : body
    if (j && (j.message === 'login_required' || j.require_login)) { cliLog('LOGIN_REQUIRED'); break }
    if (j && Array.isArray(j.items) && j.items[0]) {
      items.push(j.items[0])
      cliLog('PROGRESS ' + items.length)
    } else {
      cliLog('URL_EMPTY ' + code)
    }
    await wait(1.5 + Math.random() * 1.5)
  }
  const u0 = items.length ? (items[0].user || {}) : {}
  const profile = { username: u0.username || null, full_name: u0.full_name || null,
                    profile_pic: u0.profile_pic_url || null, followers: null }
  const payload = { collected_at: new Date().toISOString(), source: 'urls',
    profile, count: items.length, items }
  try {
    const fs = await import('fs')
    fs.writeFileSync(OUT_FILE, JSON.stringify(payload))
    cliLog('SAVED:' + OUT_FILE)
  } catch (e) {
    cliLog('BEGIN_IGSORTER_JSON'); cliLog(JSON.stringify(payload)); cliLog('END_IGSORTER_JSON')
  }
}
await completeTaskSpace(task.id, { keep: false })
"""

_SHORTCODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def ego_available():
    return shutil.which("ego-browser") is not None


def shortcode_to_id(shortcode: str) -> int:
    """Converte o shortcode de uma URL de post (…/p/<code>/ ou …/reel/<code>/)
    no PK numérico da mídia — decodificação base64 padrão do Instagram."""
    pk = 0
    for ch in shortcode:
        pk = pk * 64 + _SHORTCODE_ALPHABET.index(ch)
    return pk


def parse_instagram_urls(urls):
    """Extrai (pk, shortcode) de cada URL de post/reel do Instagram. Ignora o que
    não casar. Levanta ValueError se nenhuma URL for válida."""
    out, seen = [], set()
    pat = re.compile(r"instagram\.com/(?:[^/]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", re.I)
    for u in urls:
        m = pat.search(u or "")
        if not m:
            continue
        code = m.group(1)
        if code in seen:
            continue
        seen.add(code)
        try:
            out.append({"pk": str(shortcode_to_id(code)), "code": code})
        except ValueError:
            continue
    if not out:
        raise ValueError("nenhuma URL de post/reel do Instagram reconhecida")
    return out


def _run_ego(script, on_progress, timeout):
    proc = subprocess.Popen(["ego-browser", "nodejs"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    # Watchdog: `for line in proc.stdout` bloqueia até o pipe fechar. Se o
    # ego-browser travar com stdout aberto (aba pendurada, popup do sistema,
    # rede caída), o laço nunca termina — e o timeout do proc.wait() só seria
    # avaliado DEPOIS dele, ou seja, nunca protegia esse caso. Resultado: thread
    # Python presa e um Chromium residente para sempre. O timer mata o processo,
    # o pipe fecha e o laço acaba.
    expirou = threading.Event()

    def _matar_por_timeout():
        expirou.set()
        try:
            proc.kill()
        except Exception:
            pass

    watchdog = threading.Timer(timeout, _matar_por_timeout)
    watchdog.daemon = True
    watchdog.start()
    try:
        proc.stdin.write(script)
        proc.stdin.close()
        for line in proc.stdout:
            line = line.rstrip("\n")
            lines.append(line)
            if on_progress:
                m = re.search(r"PROGRESS (\d+)", line)
                if m:
                    on_progress(int(m.group(1)))
                elif line.strip():
                    on_progress(None, line[:200])
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        raise RuntimeError("coleta excedeu o tempo limite")
    finally:
        watchdog.cancel()
        # Nenhuma saída deixa subprocesso órfão — nem erro, nem timeout.
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
    if expirou.is_set():
        raise RuntimeError("coleta excedeu o tempo limite")
    return "\n".join(lines), lines


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _finish(out_file, output, lines):
    if "NOT_LOGGED_IN" in output or "LOGIN_REQUIRED" in output:
        if os.path.isfile(out_file):
            os.remove(out_file)  # dataset vazio não pode virar "coleta anterior"
        raise RuntimeError("Instagram não está logado no ego lite. Abra o ego lite, "
                           "faça login no instagram.com e tente novamente.")
    if "MEDIA_API_BLOCKED" in output:
        if os.path.isfile(out_file):
            os.remove(out_file)
        raise RuntimeError("o Instagram recusou a consulta do post (respondeu com uma "
                           "página em vez de dados). Tente de novo em alguns minutos.")
    m = re.search(r"PAGE_FAIL \d+: (.*)", output)
    if m and '"count":0,' in _read(out_file):
        os.remove(out_file)
        raise RuntimeError("o Instagram recusou a listagem do feed: " + m.group(1)[:200])
    if os.path.isfile(out_file) and os.path.getsize(out_file) > 2:
        return out_file
    m = re.search(r"BEGIN_IGSORTER_JSON\s*(\{.*\})\s*END_IGSORTER_JSON", output, re.S)
    if m:
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(m.group(1))
        return out_file
    tail = "\n".join(lines[-15:])
    raise RuntimeError("coleta não retornou dados. Últimas linhas:\n" + tail)


def collect_profile(username, max_posts=100, since_days=None, on_progress=None,
                    timeout=1800):
    """Coleta o feed de um perfil. Retorna (ds_id, path). Levanta RuntimeError."""
    username = username.strip().lstrip("@").lower()
    if not re.fullmatch(r"[\w.]{1,40}", username):
        raise RuntimeError(f"username inválido: {username!r}")
    if not ego_available():
        raise RuntimeError("comando 'ego-browser' não encontrado. Instale o ego lite "
                           "(https://lite.ego.app) e abra o app uma vez.")

    since_ts = 0
    if since_days:
        since_ts = int((dt.datetime.now() - dt.timedelta(days=int(since_days))).timestamp())

    ds_id = f"{username}_{dt.datetime.now():%Y-%m-%d_%H%M}"
    out_file = os.path.join(DATA_DIR, ds_id + ".json")
    script = NODE_PROFILE % {"username": username, "max_posts": int(max_posts),
                             "since_ts": since_ts, "out_file": out_file}
    output, lines = _run_ego(script, on_progress, timeout)
    if "FEED_API_BLOCKED" in output and "LOGIN_REQUIRED" not in output \
            and "NOT_LOGGED_IN" not in output:
        if on_progress:
            on_progress(None, "API do feed recusada — lendo os posts pela página do perfil")
        profile = (_payload(out_file, output) or {}).get("profile") or {}
        return _collect_profile_intercept(username, max_posts, since_ts, profile,
                                          ds_id, out_file, on_progress)
    _finish(out_file, output, lines)
    return ds_id, out_file


def _payload(out_file, output):
    """Lê o payload que o script gravou (arquivo, ou o JSON impresso no log)."""
    import json as _json
    raw = _read(out_file)
    if not raw:
        m = re.search(r"BEGIN_IGSORTER_JSON\s*(\{.*\})\s*END_IGSORTER_JSON", output, re.S)
        raw = m.group(1) if m else ""
    try:
        return _json.loads(raw) if raw else None
    except ValueError:
        return None


_MAX_SCROLLS = 600   # ~2,5s cada: cabe no timeout de 30 min do ego


def _collect_profile_intercept(username, max_posts, since_ts, profile, ds_id,
                               out_file, on_progress):
    """Plano B do modo perfil: rola a página e lê as respostas que o próprio
    Instagram carrega (social/intercept). Grava no formato `rows`."""
    import json as _json
    from . import intercept  # import tardio: intercept importa este módulo

    # ~12 posts por rolagem; margem para respostas sem post novo. O teto de
    # rolagens só segura a coleta "sem limite" — a captura já para sozinha
    # quando a página não carrega mais nada.
    scrolls = min(_MAX_SCROLLS, int(max_posts) // 8 + 10)
    # a contagem da captura inclui sugestões de outras contas — pede com folga
    alvo = int(max_posts * 1.3) + 12
    data, _url = intercept.capture("instagram", username, alvo, scrolls, on_progress)
    rows = intercept._parse_instagram(data.get("captured") or [])
    # A página também carrega sugestões de outras contas — fica só o perfil.
    rows = [r for r in rows if (r.get("username") or "").lower() == username]
    if since_ts:
        rows = [r for r in rows if not r.get("ts") or r["ts"] >= since_ts]
    rows = sorted(rows, key=lambda r: r.get("ts") or 0, reverse=True)[:int(max_posts)]
    if not rows:
        raise RuntimeError("nenhum post do perfil foi capturado na página. Confira se o "
                           "perfil existe e se você está logado no Instagram no ego lite.")
    # A grade do perfil não traz views (view_count nulo); a aba Reels traz
    # play_count, mas sem o dono do post. Junta as duas pelo código.
    videos = [r for r in rows if r.get("type") == "Reel/Vídeo" and r.get("views") is None]
    if videos:
        if on_progress:
            on_progress(None, "lendo as views na aba Reels")
        try:
            reels, _ = intercept.capture(
                "instagram", f"https://www.instagram.com/{username}/reels/",
                len(videos), min(_MAX_SCROLLS, len(videos) // 8 + 10), None)
            views = {r["code"]: r["views"]
                     for r in intercept._parse_instagram(reels.get("captured") or [])
                     if r.get("views") is not None}
            for r in videos:
                r["views"] = views.get(r["code"])
        except RuntimeError as e:
            if on_progress:
                on_progress(None, f"views indisponíveis: {str(e)[:150]}")

    profile = dict(profile, username=profile.get("username") or username,
                   platform="Instagram")
    # sem views na grade do perfil, o ER cai para likes+comentários/seguidores
    for r in rows:
        if r.get("followers") is None:
            r["followers"] = profile.get("followers")
    with open(out_file, "w", encoding="utf-8") as f:
        _json.dump({"collected_at": dt.datetime.now().isoformat(), "source": "intercept",
                    "platform": "Instagram", "since_ts": since_ts or None,
                    "profile": profile, "count": len(rows), "rows": rows},
                   f, ensure_ascii=False)
    return ds_id, out_file


def resolve_urls(urls, on_progress=None, timeout=1800):
    """Resolve URLs de posts/reels individuais. Retorna (ds_id, path)."""
    import json as _json
    if not ego_available():
        raise RuntimeError("comando 'ego-browser' não encontrado. Instale o ego lite "
                           "(https://lite.ego.app) e abra o app uma vez.")
    ids = parse_instagram_urls(urls)
    ds_id = f"urls_{dt.datetime.now():%Y-%m-%d_%H%M%S}"
    out_file = os.path.join(DATA_DIR, ds_id + ".json")
    script = NODE_URLS % {"ids_json": _json.dumps(ids), "out_file": out_file}
    output, lines = _run_ego(script, on_progress, timeout)
    _finish(out_file, output, lines)
    return ds_id, out_file
