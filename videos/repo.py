"""Acesso ao banco dos Vídeos salvos: vídeos, categorias, coleções, configurações e busca.

Funções puras sobre videos.db; sem FastAPI. Dono = papel da sessão ("admin" | "public"),
como nos carrosséis: o admin enxerga todos os vídeos; a equipe, só os dela.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from urllib.parse import parse_qs, urlparse

from . import db

PLATFORMS = {"ig": "Instagram", "tt": "TikTok", "fb": "Facebook"}
STATUSES = ("pending", "watched", "applied")
STATUS_LABELS = {"pending": "Pendente", "watched": "Assistido", "applied": "Aplicado"}
HUES = (40, 150, 265, 320, 85, 15, 200)

MAX_TAGS = 12
MAX_TOOLS = 20
MAX_LINKS = 30
MAX_OCR = 40
MAX_NAME = 80
MAX_DESC = 600

# Categorias iniciais (as do protótipo): só entram num banco novo, sem nenhuma categoria.
SEED_CATEGORIES = [
    ("Claude Skill", 40, "Vídeos que mostram como criar, empacotar ou usar Claude Skills: arquivos "
     "SKILL.md, pastas de skills, scripts dentro de skills, exemplos de skills funcionando."),
    ("Open Source", 150, "Ferramentas e projetos de código aberto, principalmente alternativas "
     "auto-hospedadas a apps pagos. Inclui guias de instalação e comparações."),
    ("Ferramentas de IA", 265, "Análises e comparações de apps e assistentes de IA que não são "
     "Claude Skills nem open source."),
    ("Automação", 320, "Fluxos que conectam apps automaticamente: n8n, Zapier, Make, scripts agendados."),
    ("Design", 85, "Design de interface, Figma, design para código, dicas visuais."),
    ("Marketing", 15, "Estratégia de conteúdo, ganchos, legendas, crescimento e métricas para "
     "redes sociais."),
]

DEFAULT_SETTINGS = {
    "prompt": ("Escreva o título e o resumo em português. Liste todas as ferramentas e links "
               "citados. Prefira as categorias existentes; sugira uma nova só quando nenhuma servir."),
    "language": "auto",
    "storage_path": "",          # vazio = <dados>/videos/markdown
    "file_pattern": "{category}/{date}-{slug}.md",
}
PATTERN_TOKENS = ("{category}", "{date}", "{slug}", "{platform}", "{id}")


class Duplicate(Exception):
    """O mesmo link já foi salvo por este dono."""

    def __init__(self, video_id: int):
        super().__init__(f"vídeo já salvo: {video_id}")
        self.video_id = video_id


class NotFound(Exception):
    pass


class Invalid(ValueError):
    pass


# ── Link ───────────────────────────────────────────────────────────────────
def detect_platform(url: str) -> str | None:
    host = (urlparse((url or "").strip()).hostname or "").lower()
    if not host:
        return None

    def _is(*doms):
        return any(host == d or host.endswith("." + d) for d in doms)

    if _is("instagram.com", "instagr.am"):
        return "ig"
    if _is("tiktok.com"):
        return "tt"
    if _is("facebook.com", "fb.watch", "fb.com"):
        return "fb"
    return None


def url_key(url: str) -> str:
    """Chave para achar o mesmo vídeo colado de jeitos diferentes (www, m., barra final,
    ?igsh=..., /reels/ vs /reel/)."""
    u = urlparse((url or "").strip())
    host = (u.hostname or "").lower()
    for pre in ("www.", "m.", "mobile.", "web."):
        if host.startswith(pre):
            host = host[len(pre):]
    path = re.sub(r"/+$", "", u.path or "")
    plat = detect_platform(url) or "x"
    if plat == "ig":
        m = re.search(r"/(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", path)
        if m:
            return f"ig:{m.group(1)}"
    if plat == "tt":
        m = re.search(r"/video/(\d+)", path)
        if m:
            return f"tt:{m.group(1)}"
    if plat == "fb":
        v = (parse_qs(u.query).get("v") or [""])[0]
        if v:
            return f"fb:{v}"
        m = re.search(r"/(?:reel|videos)/(\d+)", path)
        if m:
            return f"fb:{m.group(1)}"
    return f"{plat}:{host}{path.lower() if plat != 'ig' else path}"


def slug(s: str, limit: int = 60) -> str:
    s = unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:limit].strip("-")


def _clean(s, limit: int) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:limit]


def _uniq(items, limit: int, maxlen: int = 120) -> list[str]:
    out, vistos = [], set()
    for it in items or []:
        t = _clean(it, maxlen)
        if t and t.lower() not in vistos:
            vistos.add(t.lower())
            out.append(t)
        if len(out) >= limit:
            break
    return out


def _now() -> float:
    return time.time()


# ── Configurações ──────────────────────────────────────────────────────────
def get_settings() -> dict:
    out = dict(DEFAULT_SETTINGS)
    with db.read() as c:
        for r in c.execute("SELECT key, value FROM settings"):
            if r["key"] in out:
                try:
                    out[r["key"]] = json.loads(r["value"])
                except ValueError:
                    pass
    return out


def validate_pattern(p: str) -> str:
    p = (p or "").strip()
    if not p:
        raise Invalid("Informe o padrão do nome do arquivo.")
    if not p.endswith(".md"):
        raise Invalid("O padrão precisa terminar em .md.")
    if p.startswith("/") or ".." in p.split("/") or "\\" in p:
        raise Invalid("O padrão não pode sair da pasta da biblioteca.")
    if "{slug}" not in p and "{id}" not in p:
        raise Invalid("Use {slug} ou {id} no padrão, senão um vídeo sobrescreve o outro.")
    resto = re.sub(r"\{(category|date|slug|platform|id)\}", "", p)
    if "{" in resto or "}" in resto:
        raise Invalid("Use só {category}, {date}, {slug}, {platform} e {id}.")
    return p


def save_settings(patch: dict) -> dict:
    atual = get_settings()
    novo = dict(atual)
    if "prompt" in patch:
        novo["prompt"] = str(patch.get("prompt") or "")[:4000]
    if "language" in patch:
        lang = str(patch.get("language") or "auto").strip().lower() or "auto"
        if not re.fullmatch(r"auto|[a-z]{2,3}", lang):
            raise Invalid("Idioma inválido. Use auto ou o código de 2 letras (pt, en, es…).")
        novo["language"] = lang
    if "storage_path" in patch:
        sp = str(patch.get("storage_path") or "").strip()
        if sp and not sp.startswith("/") and not re.match(r"^~(/|$)", sp):
            raise Invalid("Use um caminho absoluto (começando com / ou ~) ou deixe em branco.")
        novo["storage_path"] = sp
    if "file_pattern" in patch:
        novo["file_pattern"] = validate_pattern(str(patch.get("file_pattern") or ""))
    with db.write() as c:
        for k, v in novo.items():
            c.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                      (k, json.dumps(v, ensure_ascii=False)))
    return novo


# ── Categorias ─────────────────────────────────────────────────────────────
def seed_categories() -> None:
    with db.write() as c:
        if c.execute("SELECT COUNT(*) FROM categories").fetchone()[0]:
            return
        if c.execute("SELECT 1 FROM settings WHERE key = 'seeded'").fetchone():
            return
        t = _now()
        for name, hue, desc in SEED_CATEGORIES:
            c.execute("INSERT INTO categories(name, description, hue, created_by, created_at) "
                      "VALUES(?, ?, ?, 'admin', ?)", (name, desc, hue, t))
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('seeded', 'true')")


def _cat_row(r) -> dict:
    return {"id": r["id"], "name": r["name"], "description": r["description"], "hue": r["hue"],
            "created_by": r["created_by"]}


def list_categories() -> list[dict]:
    with db.read() as c:
        return [_cat_row(r) for r in c.execute("SELECT * FROM categories ORDER BY id")]


def get_category(cat_id) -> dict | None:
    with db.read() as c:
        r = c.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone()
        return _cat_row(r) if r else None


def _next_hue(c) -> int:
    usados = [r[0] for r in c.execute("SELECT hue FROM categories")]
    for h in HUES:
        if h not in usados:
            return h
    return HUES[len(usados) % len(HUES)]


def create_category(name: str, description: str = "", hue=None, created_by: str = "admin") -> dict:
    name = _clean(name, MAX_NAME)
    if not name:
        raise Invalid("Dê um nome para a categoria.")
    desc = str(description or "").strip()[:MAX_DESC]
    with db.write() as c:
        if c.execute("SELECT 1 FROM categories WHERE name = ?", (name,)).fetchone():
            raise Invalid(f"Já existe a categoria “{name}”.")
        h = int(hue) if hue is not None else _next_hue(c)
        cur = c.execute("INSERT INTO categories(name, description, hue, created_by, created_at) "
                        "VALUES(?, ?, ?, ?, ?)", (name, desc, h, created_by, _now()))
        cid = cur.lastrowid
    return get_category(cid)


def update_category(cat_id: int, name=None, description=None, hue=None) -> dict:
    with db.write() as c:
        r = c.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone()
        if not r:
            raise NotFound()
        novo_nome = r["name"] if name is None else _clean(name, MAX_NAME)
        if not novo_nome:
            raise Invalid("O nome da categoria não pode ficar vazio.")
        if novo_nome.lower() != r["name"].lower() and c.execute(
                "SELECT 1 FROM categories WHERE name = ? AND id <> ?", (novo_nome, cat_id)).fetchone():
            raise Invalid(f"Já existe a categoria “{novo_nome}”.")
        nova_desc = r["description"] if description is None else str(description).strip()[:MAX_DESC]
        novo_hue = r["hue"] if hue is None else int(hue)
        c.execute("UPDATE categories SET name = ?, description = ?, hue = ? WHERE id = ?",
                  (novo_nome, nova_desc, novo_hue, cat_id))
    return get_category(cat_id)


def delete_category(cat_id: int) -> dict:
    """Apaga e devolve {category, video_ids} para o Desfazer (restore_category)."""
    with db.write() as c:
        r = c.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone()
        if not r:
            raise NotFound()
        ids = [x[0] for x in c.execute("SELECT id FROM videos WHERE category_id = ?", (cat_id,))]
        c.execute("DELETE FROM categories WHERE id = ?", (cat_id,))   # ON DELETE SET NULL
        if ids:
            c.execute(f"UPDATE videos SET updated_at = ? WHERE id IN ({','.join('?' * len(ids))})",
                      (_now(), *ids))
    return {"category": _cat_row(r), "video_ids": ids}


def restore_category(cat: dict, video_ids: list) -> dict:
    """Desfaz delete_category: recria com o mesmo id e devolve os vídeos que ainda estão sem
    categoria."""
    try:
        cid = int(cat.get("id"))
    except (TypeError, ValueError):
        raise Invalid("Categoria inválida.") from None
    name = _clean(cat.get("name"), MAX_NAME)
    if not name:
        raise Invalid("Categoria inválida.")
    with db.write() as c:
        if c.execute("SELECT 1 FROM categories WHERE id = ? OR name = ?", (cid, name)).fetchone():
            raise Invalid("Essa categoria já existe de novo.")
        c.execute("INSERT INTO categories(id, name, description, hue, created_by, created_at) "
                  "VALUES(?, ?, ?, ?, ?, ?)",
                  (cid, name, str(cat.get("description") or "")[:MAX_DESC], cat.get("hue"),
                   str(cat.get("created_by") or "admin"), _now()))
        ids = [int(v) for v in (video_ids or []) if str(v).isdigit()]
        if ids:
            c.execute(f"UPDATE videos SET category_id = ?, updated_at = ? WHERE category_id IS NULL "
                      f"AND id IN ({','.join('?' * len(ids))})", (cid, _now(), *ids))
    return get_category(cid)


def category_counts(owner: str | None) -> dict:
    sql = "SELECT category_id, COUNT(*) FROM videos"
    args: tuple = ()
    if owner:
        sql += " WHERE owner = ?"
        args = (owner,)
    with db.read() as c:
        return {r[0]: r[1] for r in c.execute(sql + " GROUP BY category_id", args)}


# ── Vídeos ─────────────────────────────────────────────────────────────────
def find_by_key(owner: str, key: str) -> int | None:
    with db.read() as c:
        r = c.execute("SELECT id FROM videos WHERE owner = ? AND url_key = ?", (owner, key)).fetchone()
        return r[0] if r else None


def create_processing(owner: str, url: str, state: str = "processing") -> int:
    """Cria a linha do vídeo. state="queued" põe na fila (entrada em lote); o
    despachante do app passa para "processing" quando houver vaga."""
    if state not in ("processing", "queued"):
        raise Invalid("estado inicial inválido")
    plat = detect_platform(url)
    if plat is None:
        raise Invalid("Não é um link do Instagram, TikTok ou Facebook.")
    key = url_key(url)
    t = _now()
    with db.write() as c:
        r = c.execute("SELECT id FROM videos WHERE owner = ? AND url_key = ?", (owner, key)).fetchone()
        if r:
            raise Duplicate(r[0])
        cur = c.execute("INSERT INTO videos(owner, url, url_key, platform, state, saved_at, updated_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?)", (owner, url.strip(), key, plat, state, t, t))
        return cur.lastrowid


# ── Fila ───────────────────────────────────────────────────────────────────
def queue_counts(owner: str) -> dict:
    """{"queued": n, "processing": n} do dono."""
    with db.read() as c:
        out = {"queued": 0, "processing": 0}
        for r in c.execute("SELECT state, COUNT(*) FROM videos WHERE owner = ? "
                           "AND state IN ('queued', 'processing') GROUP BY state", (owner,)):
            out[r[0]] = r[1]
        return out


def owners_with_queue() -> list[str]:
    with db.read() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT owner FROM videos WHERE state = 'queued'")]


def next_queued(owner: str, limit: int) -> list[dict]:
    """Os mais antigos da fila do dono (ordem de chegada)."""
    if limit <= 0:
        return []
    with db.read() as c:
        return [{"id": r[0], "url": r[1]} for r in c.execute(
            "SELECT id, url FROM videos WHERE owner = ? AND state = 'queued' "
            "ORDER BY saved_at, id LIMIT ?", (owner, int(limit)))]


def claim(video_id: int) -> bool:
    """queued → processing de forma atômica: só um despachante consegue."""
    with db.write() as c:
        cur = c.execute("UPDATE videos SET state = 'processing', error = NULL, job_id = NULL, "
                        "updated_at = ? WHERE id = ? AND state = 'queued'", (_now(), video_id))
        return cur.rowcount == 1


def requeue_error(video_id: int) -> bool:
    """error → queued de forma atômica: dois "Tentar de novo" ao mesmo tempo não põem o
    mesmo vídeo duas vezes na fila (nem regravam "queued" por cima de "processing")."""
    with db.write() as c:
        cur = c.execute("UPDATE videos SET state = 'queued', error = NULL, updated_at = ? "
                        "WHERE id = ? AND state = 'error'", (_now(), video_id))
        return cur.rowcount == 1


def owner_of(video_id: int) -> str | None:
    with db.read() as c:
        r = c.execute("SELECT owner FROM videos WHERE id = ?", (video_id,)).fetchone()
        return r[0] if r else None


def set_state(video_id: int, state: str, error: str | None = None, job_id: str | None = None) -> None:
    with db.write() as c:
        if job_id is not None:
            c.execute("UPDATE videos SET state = ?, error = ?, job_id = ?, updated_at = ? WHERE id = ?",
                      (state, error, job_id, _now(), video_id))
        else:
            c.execute("UPDATE videos SET state = ?, error = ?, updated_at = ? WHERE id = ?",
                      (state, error, _now(), video_id))


def save_download(video_id: int, *, author: str, caption: str, duration: float,
                  video_file: str | None, title: str = "") -> None:
    with db.write() as c:
        c.execute("UPDATE videos SET author = ?, caption = ?, duration = ?, video_file = ?, "
                  "title = CASE WHEN title = '' THEN ? ELSE title END, updated_at = ? WHERE id = ?",
                  (_clean(author, 120), str(caption or "")[:5000], float(duration or 0), video_file,
                   _clean(title, 200), _now(), video_id))


def save_transcript(video_id: int, lines: list[dict], language: str = "") -> None:
    with db.write() as c:
        c.execute("DELETE FROM transcript_lines WHERE video_id = ?", (video_id,))
        for i, ln in enumerate(lines):
            txt = _clean(ln.get("text"), 2000)
            if txt:
                c.execute("INSERT INTO transcript_lines(video_id, idx, start, text) VALUES(?, ?, ?, ?)",
                          (video_id, i, float(ln.get("start") or 0), txt))
        c.execute("UPDATE videos SET language = ?, updated_at = ? WHERE id = ?",
                  (language or "", _now(), video_id))


def save_frames(video_id: int, frames: list[dict]) -> None:
    with db.write() as c:
        c.execute("DELETE FROM video_frames WHERE video_id = ?", (video_id,))
        for i, f in enumerate(frames):
            c.execute("INSERT INTO video_frames(video_id, idx, t, caption, file) VALUES(?, ?, ?, ?, ?)",
                      (video_id, i, float(f.get("t") or 0), _clean(f.get("caption"), 300), f["file"]))


def chave_rotulo(valor: str) -> str:
    """Chave para achar a mesma tag/ferramenta escrita de jeitos diferentes: sem maiúsculas,
    acentos, espaços, hífens e pontuação, e sem o "s" do plural ("Open-Source", "open source",
    "opensource"; "Claude Skills" e "Claude Skill"). Palavras diferentes continuam diferentes
    ("Meta" ≠ "Meta AI")."""
    x = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode().lower()
    x = re.sub(r"[^a-z0-9]+", "", x)
    if len(x) > 3 and x.endswith("s"):
        x = x[:-1]
    return x


def _escolhe_canonico(variantes: list[tuple[str, int]]) -> str:
    """A grafia acentuada primeiro ("anúncios" e não "anuncios": a IA às vezes tira o acento);
    depois a mais usada; no empate, a com maiúscula e sem hífen, e por fim A–Z."""
    def nota(item):
        v, n = item
        return (-(any(ord(ch) > 127 for ch in v)), -n, -(v != v.lower()), "-" in v, v)
    return sorted(variantes, key=nota)[0][0]


def _canonicos(c, tabela: str, coluna: str, valores: list[str]) -> list[str]:
    """Troca cada valor pela grafia que já existe no banco com a mesma chave (a mais usada)."""
    if not valores:
        return valores
    existentes: dict = {}
    for v, n in c.execute(f"SELECT {coluna}, COUNT(*) FROM {tabela} GROUP BY {coluna}"):
        existentes.setdefault(chave_rotulo(v), []).append((v, n))
    out, vistos = [], set()
    for v in valores:
        k = chave_rotulo(v)
        canon = _escolhe_canonico(existentes[k]) if k in existentes else v
        if k and k not in vistos:
            vistos.add(k)
            out.append(canon)
    return out


def normalizar_rotulos(aplicar: bool = False) -> dict:
    """Junta as variantes de tags e de ferramentas na grafia canônica. Com aplicar=False só
    devolve o que faria. Devolve {"tags": [...], "tools": [...], "videos": [ids afetados]}."""
    relatorio = {"tags": [], "tools": [], "videos": []}
    afetados: set = set()
    with db.write() as c:
        for tabela, coluna, chave in (("video_tags", "tag", "tags"), ("video_tools", "tool", "tools")):
            grupos: dict = {}
            for v, n in c.execute(f"SELECT {coluna}, COUNT(*) FROM {tabela} GROUP BY {coluna}"):
                grupos.setdefault(chave_rotulo(v), []).append((v, n))
            for variantes in grupos.values():
                if len(variantes) < 2:
                    continue
                canon = _escolhe_canonico(variantes)
                outros = [v for v, _ in variantes if v != canon]
                relatorio[chave].append({"canonico": canon, "variantes": outros,
                                         "usos": sum(n for _, n in variantes)})
                for v in outros:
                    ids = [r[0] for r in c.execute(f"SELECT video_id FROM {tabela} WHERE {coluna} = ?", (v,))]
                    afetados.update(ids)
                    if aplicar:
                        # o vídeo que já tem a grafia canônica não ganha uma linha repetida
                        c.execute(f"UPDATE OR IGNORE {tabela} SET {coluna} = ? WHERE {coluna} = ?", (canon, v))
                        c.execute(f"DELETE FROM {tabela} WHERE {coluna} = ?", (v,))
            relatorio[chave].sort(key=lambda g: -g["usos"])
    relatorio["videos"] = sorted(afetados)
    return relatorio


def save_analysis(video_id: int, *, title: str, summary: str, category_id, tags, tools, links,
                  ocr, frame_captions: list[str]) -> None:
    with db.write() as c:
        c.execute("UPDATE videos SET title = ?, summary = ?, category_id = ?, analysis_error = NULL, "
                  "updated_at = ? WHERE id = ?",
                  (_clean(title, 200), str(summary or "").strip()[:4000], category_id, _now(), video_id))
        for tabela, coluna, valores in (("video_tags", "tag", _uniq(tags, MAX_TAGS, 40)),
                                        ("video_tools", "tool", _uniq(tools, MAX_TOOLS, 60))):
            c.execute(f"DELETE FROM {tabela} WHERE video_id = ?", (video_id,))
            # a IA escreve "open-source", "Open Source", "opensource"…: usa a grafia que já existe
            valores = _canonicos(c, tabela, coluna, valores)
            for v in valores:
                c.execute(f"INSERT INTO {tabela}(video_id, {coluna}) VALUES(?, ?)", (video_id, v))
        for tabela, coluna, valores in (("video_links", "url", _uniq(links, MAX_LINKS, 500)),
                                        ("ocr_lines", "text", _uniq(ocr, MAX_OCR, 500))):
            c.execute(f"DELETE FROM {tabela} WHERE video_id = ?", (video_id,))
            for i, v in enumerate(valores):
                c.execute(f"INSERT INTO {tabela}(video_id, idx, {coluna}) VALUES(?, ?, ?)",
                          (video_id, i, v))
        for i, cap in enumerate(frame_captions or []):
            c.execute("UPDATE video_frames SET caption = ? WHERE video_id = ? AND idx = ?",
                      (_clean(cap, 300), video_id, i))


def save_analysis_error(video_id: int, msg: str) -> None:
    with db.write() as c:
        c.execute("UPDATE videos SET analysis_error = ?, updated_at = ? WHERE id = ?",
                  (str(msg or "")[:300], _now(), video_id))


def set_md_path(video_id: int, path: str | None) -> None:
    with db.write() as c:
        c.execute("UPDATE videos SET md_path = ? WHERE id = ?", (path, video_id))


def _children(c, video_ids: list[int]) -> dict:
    """tags, tools e coleções de vários vídeos numa ida só."""
    out = {vid: {"tags": [], "tools": [], "collections": []} for vid in video_ids}
    if not video_ids:
        return out
    marks = ",".join("?" * len(video_ids))
    for r in c.execute(f"SELECT video_id, tag FROM video_tags WHERE video_id IN ({marks}) "
                       "ORDER BY rowid", video_ids):
        out[r[0]]["tags"].append(r[1])
    for r in c.execute(f"SELECT video_id, tool FROM video_tools WHERE video_id IN ({marks}) "
                       "ORDER BY rowid", video_ids):
        out[r[0]]["tools"].append(r[1])
    # Só coleções do MESMO dono do vídeo: senão um vídeo da equipe que o admin
    # pôs numa coleção dele exporia o id/nome dessa coleção privada para a equipe.
    for r in c.execute(
            f"SELECT i.video_id, i.collection_id FROM collection_items i "
            f"JOIN collections col ON col.id = i.collection_id "
            f"JOIN videos v ON v.id = i.video_id "
            f"WHERE i.video_id IN ({marks}) AND col.owner = v.owner", video_ids):
        out[r[0]]["collections"].append(r[1])
    return out


def _summary(r, ch: dict) -> dict:
    return {"id": r["id"], "owner": r["owner"], "url": r["url"], "platform": r["platform"],
            "author": r["author"], "title": r["title"], "summary": r["summary"],
            "category_id": r["category_id"], "status": r["status"], "favorite": bool(r["favorite"]),
            "is_new": bool(r["is_new"]), "duration": r["duration"], "state": r["state"],
            "error": r["error"], "analysis_error": r["analysis_error"], "job_id": r["job_id"],
            "saved_at": r["saved_at"], "updated_at": r["updated_at"],
            "has_cover": bool(r["has_cover"]), "tags": ch["tags"], "tools": ch["tools"],
            "collections": ch["collections"]}


_SUMMARY_SQL = ("SELECT v.*, EXISTS(SELECT 1 FROM video_frames f WHERE f.video_id = v.id) AS has_cover "
                "FROM videos v")


def list_videos(owner: str | None) -> list[dict]:
    """owner=None: todos (admin)."""
    with db.read() as c:
        if owner:
            rows = c.execute(_SUMMARY_SQL + " WHERE v.owner = ? ORDER BY v.saved_at DESC, v.id DESC",
                             (owner,)).fetchall()
        else:
            rows = c.execute(_SUMMARY_SQL + " ORDER BY v.saved_at DESC, v.id DESC").fetchall()
        ch = _children(c, [r["id"] for r in rows])
        return [_summary(r, ch[r["id"]]) for r in rows]


def get_video(video_id: int) -> dict | None:
    with db.read() as c:
        r = c.execute(_SUMMARY_SQL + " WHERE v.id = ?", (video_id,)).fetchone()
        if not r:
            return None
        out = _summary(r, _children(c, [video_id])[video_id])
        out.update({
            "caption": r["caption"], "language": r["language"], "video_file": r["video_file"],
            "md_path": r["md_path"],
            "transcript": [{"start": x["start"], "text": x["text"]} for x in c.execute(
                "SELECT start, text FROM transcript_lines WHERE video_id = ? ORDER BY idx", (video_id,))],
            "frames": [{"idx": x["idx"], "t": x["t"], "caption": x["caption"], "file": x["file"]}
                       for x in c.execute("SELECT idx, t, caption, file FROM video_frames "
                                          "WHERE video_id = ? ORDER BY idx", (video_id,))],
            "ocr": [x[0] for x in c.execute("SELECT text FROM ocr_lines WHERE video_id = ? ORDER BY idx",
                                            (video_id,))],
            "links": [x[0] for x in c.execute("SELECT url FROM video_links WHERE video_id = ? "
                                              "ORDER BY idx", (video_id,))],
        })
        return out


def patch_video(video_id: int, patch: dict) -> None:
    sets, args = [], []
    if "status" in patch:
        if patch["status"] not in STATUSES:
            raise Invalid("Status inválido.")
        sets.append("status = ?")
        args.append(patch["status"])
    if "favorite" in patch:
        sets.append("favorite = ?")
        args.append(1 if patch["favorite"] else 0)
    if "is_new" in patch:
        sets.append("is_new = ?")
        args.append(1 if patch["is_new"] else 0)
    if "title" in patch:
        t = _clean(patch["title"], 200)
        if not t:
            raise Invalid("O título não pode ficar vazio.")
        sets.append("title = ?")
        args.append(t)
    if "category_id" in patch:
        cid = patch["category_id"]
        if cid in ("", None):
            cid = None
        else:
            try:
                cid = int(cid)
            except (TypeError, ValueError):
                raise Invalid("Categoria inválida.") from None
            if get_category(cid) is None:
                raise Invalid("Categoria não encontrada.")
        sets.append("category_id = ?")
        args.append(cid)
    if not sets:
        return
    sets.append("updated_at = ?")
    args.append(_now())
    with db.write() as c:
        cur = c.execute(f"UPDATE videos SET {', '.join(sets)} WHERE id = ?", (*args, video_id))
        if cur.rowcount == 0:
            raise NotFound()


def delete_video(video_id: int) -> dict | None:
    """Apaga a linha (as tabelas filhas caem em cascata) e devolve o que havia (md_path)."""
    with db.write() as c:
        r = c.execute("SELECT id, md_path FROM videos WHERE id = ?", (video_id,)).fetchone()
        if not r:
            return None
        c.execute("DELETE FROM videos WHERE id = ?", (video_id,))
        return {"id": r["id"], "md_path": r["md_path"]}


def reset_stale(msg: str = "O app foi reiniciado no meio do processamento. Tente de novo.") -> int:
    """Jobs não sobrevivem ao reinício: o que ficou 'processing' vira erro.
    O que estava 'queued' continua na fila e o despachante retoma no boot."""
    with db.write() as c:
        cur = c.execute("UPDATE videos SET state = 'error', error = ?, updated_at = ? "
                        "WHERE state = 'processing'", (msg, _now()))
        return cur.rowcount


def all_ids() -> list[int]:
    with db.read() as c:
        return [r[0] for r in c.execute("SELECT id FROM videos WHERE state = 'ready'")]


# ── Coleções ───────────────────────────────────────────────────────────────
def list_collections(owner: str) -> list[dict]:
    with db.read() as c:
        cols = [{"id": r["id"], "name": r["name"], "video_ids": []} for r in c.execute(
            "SELECT id, name FROM collections WHERE owner = ? ORDER BY created_at, id", (owner,))]
        by_id = {x["id"]: x for x in cols}
        if cols:
            marks = ",".join("?" * len(cols))
            for r in c.execute(f"SELECT collection_id, video_id FROM collection_items "
                               f"WHERE collection_id IN ({marks}) ORDER BY added_at", list(by_id)):
                by_id[r[0]]["video_ids"].append(r[1])
        return cols


def collection_owner(col_id: int) -> str | None:
    with db.read() as c:
        r = c.execute("SELECT owner FROM collections WHERE id = ?", (col_id,)).fetchone()
        return r[0] if r else None


def create_collection(owner: str, name: str) -> dict:
    name = _clean(name, MAX_NAME)
    if not name:
        raise Invalid("Dê um nome para a coleção.")
    with db.write() as c:
        if c.execute("SELECT 1 FROM collections WHERE owner = ? AND name = ?", (owner, name)).fetchone():
            raise Invalid(f"Já existe a coleção “{name}”.")
        cur = c.execute("INSERT INTO collections(owner, name, created_at) VALUES(?, ?, ?)",
                        (owner, name, _now()))
        return {"id": cur.lastrowid, "name": name, "video_ids": []}


def rename_collection(col_id: int, name: str) -> None:
    name = _clean(name, MAX_NAME)
    if not name:
        raise Invalid("O nome da coleção não pode ficar vazio.")
    with db.write() as c:
        dono = c.execute("SELECT owner FROM collections WHERE id = ?", (col_id,)).fetchone()
        if not dono:
            raise NotFound()
        if c.execute("SELECT 1 FROM collections WHERE owner = ? AND name = ? AND id <> ?",
                     (dono[0], name, col_id)).fetchone():
            raise Invalid(f"Já existe a coleção “{name}”.")
        c.execute("UPDATE collections SET name = ? WHERE id = ?", (name, col_id))


def delete_collection(col_id: int) -> None:
    with db.write() as c:
        c.execute("DELETE FROM collections WHERE id = ?", (col_id,))


def set_in_collection(col_id: int, video_id: int, present: bool) -> None:
    with db.write() as c:
        if present:
            c.execute("INSERT OR IGNORE INTO collection_items(collection_id, video_id, added_at) "
                      "VALUES(?, ?, ?)", (col_id, video_id, _now()))
        else:
            c.execute("DELETE FROM collection_items WHERE collection_id = ? AND video_id = ?",
                      (col_id, video_id))


def collection_names_of(video_id: int) -> list[str]:
    # Só coleções do mesmo dono do vídeo (ver _children): o .md de um vídeo da
    # equipe não pode trazer o nome de uma coleção privada do admin.
    with db.read() as c:
        return [r[0] for r in c.execute(
            "SELECT col.name FROM collections col "
            "JOIN collection_items i ON i.collection_id = col.id "
            "JOIN videos v ON v.id = i.video_id "
            "WHERE i.video_id = ? AND col.owner = v.owner ORDER BY col.name", (video_id,))]


# ── Busca ──────────────────────────────────────────────────────────────────
def _fold(s: str) -> str:
    return unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode("ascii").lower()


def _fmt_t(s) -> str:
    s = int(round(float(s or 0)))
    return f"{s // 60}:{s % 60:02d}"


def _cut(text: str, q: str, where: str) -> dict | None:
    i = _fold(text).find(q)
    if i < 0:
        return None
    return {"where": where, "before": text[max(0, i - 40):i], "match": text[i:i + len(q)],
            "after": text[i + len(q):i + len(q) + 50]}


def search(owner: str | None, query: str) -> dict:
    """{video_id: trecho|None} dos vídeos que citam a busca em título, resumo, autor, tags,
    ferramentas, legenda, texto na tela ou transcrição. O trecho vem da transcrição, do texto
    na tela ou do resumo (como no protótipo); None quando casou só em outro campo.
    Sem acento e sem caixa: "acao" acha "Ação"."""
    q = _fold(query).strip()
    if not q:
        return {}
    with db.read() as c:
        if owner:
            vids = c.execute("SELECT id, title, summary, author, caption FROM videos WHERE owner = ?",
                             (owner,)).fetchall()
        else:
            vids = c.execute("SELECT id, title, summary, author, caption FROM videos").fetchall()
        ids = [v["id"] for v in vids]
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        extra: dict[int, list[str]] = {i: [] for i in ids}
        trans: dict[int, list] = {i: [] for i in ids}
        ocr: dict[int, list] = {i: [] for i in ids}
        for r in c.execute(f"SELECT video_id, tag FROM video_tags WHERE video_id IN ({marks})", ids):
            extra[r[0]].append(r[1])
        for r in c.execute(f"SELECT video_id, tool FROM video_tools WHERE video_id IN ({marks})", ids):
            extra[r[0]].append(r[1])
        for r in c.execute(f"SELECT video_id, start, text FROM transcript_lines "
                           f"WHERE video_id IN ({marks}) ORDER BY video_id, idx", ids):
            trans[r[0]].append((r[1], r[2]))
        for r in c.execute(f"SELECT video_id, text FROM ocr_lines WHERE video_id IN ({marks}) "
                           f"ORDER BY video_id, idx", ids):
            ocr[r[0]].append(r[1])
    out = {}
    for v in vids:
        vid = v["id"]
        trecho = None
        for t, x in trans[vid]:
            trecho = _cut(x, q, "Transcrição " + _fmt_t(t))
            if trecho:
                break
        if not trecho:
            for x in ocr[vid]:
                trecho = _cut(x, q, "Texto na tela")
                if trecho:
                    break
        if not trecho:
            trecho = _cut(v["summary"] or "", q, "Resumo")
        if trecho:
            out[vid] = trecho
            continue
        hay = " ".join([v["title"] or "", v["author"] or "", v["caption"] or "", *extra[vid]])
        if q in _fold(hay):
            out[vid] = None
    return out
