"""Um arquivo .md por vídeo (metadados no topo), para qualquer IA ler a biblioteca como texto.

Formato igual ao do protótipo (toMd). O caminho sai do padrão configurado
({category}/{date}-{slug}.md) dentro da pasta da biblioteca. Quando categoria, título ou
padrão mudam, o arquivo antigo é removido e o novo é escrito.
"""
from __future__ import annotations

import json
import os
import tempfile
import time

from . import db, repo


def fmt_t(s) -> str:
    s = int(round(float(s or 0)))
    return f"{s // 60}:{s % 60:02d}"


def storage_root(settings: dict | None = None) -> str:
    sp = ((settings or repo.get_settings()).get("storage_path") or "").strip()
    if not sp:
        return os.path.join(db.base_dir(), "markdown")
    return os.path.abspath(os.path.expanduser(sp))


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(float(ts or 0)))


def rel_path(v: dict, cat_name: str | None, settings: dict) -> str:
    p = settings.get("file_pattern") or repo.DEFAULT_SETTINGS["file_pattern"]
    cat = repo.slug(cat_name) if cat_name else "sem-categoria"
    titulo = repo.slug(v.get("title") or "") or f"video-{v['id']}"
    out = (p.replace("{category}", cat or "sem-categoria")
            .replace("{date}", _iso(v.get("saved_at")))
            .replace("{slug}", titulo)
            .replace("{platform}", repo.PLATFORMS.get(v.get("platform"), "").lower())
            .replace("{id}", str(v["id"])))
    partes = [x for x in out.split("/") if x not in ("", ".", "..")]
    return "/".join(partes) or f"video-{v['id']}.md"


def _arr(items) -> str:
    return "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in items) + "]"


def to_md(v: dict, cat_name: str | None, collections: list[str]) -> str:
    plat = repo.PLATFORMS.get(v.get("platform"), v.get("platform") or "")
    frames = v.get("frames") or []
    linhas = [
        "---",
        f"id: {v['id']}",
        f"title: {json.dumps(v.get('title') or '', ensure_ascii=False)}",
        f"url: {v.get('url') or ''}",
        f"platform: {plat}",
        f"author: {json.dumps(v.get('author') or '', ensure_ascii=False)}",
        f"category: {json.dumps(cat_name or 'Sem categoria', ensure_ascii=False)}",
        f"status: {v.get('status') or 'pending'}",
        f"favorite: {'true' if v.get('favorite') else 'false'}",
        f"tags: {_arr(v.get('tags') or [])}",
        f"tools: {_arr(v.get('tools') or [])}",
        f"collections: {_arr(collections)}",
        f"saved_at: {_iso(v.get('saved_at'))}",
        f'duration: "{fmt_t(v.get("duration"))}"',
        "---",
        "",
        f"# {v.get('title') or 'Sem título'}",
        "",
        "## Summary",
        "",
        v.get("summary") or "(sem resumo)",
        "",
        "## Transcript",
        "",
        *([f"- [{fmt_t(t['start'])}] {t['text']}" for t in v.get("transcript") or []] or ["- none"]),
        "",
        "## Key frames",
        "",
        *([f"- {fmt_t(f['t'])} — {f.get('caption') or '(sem legenda)'}" for f in frames] or ["- none"]),
        "",
        "## On-screen text",
        "",
        *([f"- {o}" for o in v.get("ocr") or []] or ["- none"]),
        "",
        "## Links",
        "",
        *([f"- {u}" for u in v.get("links") or []] or ["- none"]),
        "",
    ]
    if (v.get("caption") or "").strip():
        linhas[-1:-1] = ["## Original caption", "", v["caption"].strip(), ""]
    return "\n".join(linhas)


def render(video_id: int, settings: dict | None = None) -> tuple[str, str, str] | None:
    """(texto, caminho absoluto, caminho relativo) do .md do vídeo; None se não existir."""
    v = repo.get_video(video_id)
    if not v:
        return None
    settings = settings or repo.get_settings()
    cat = repo.get_category(v["category_id"]) if v.get("category_id") else None
    nome = cat["name"] if cat else None
    rel = rel_path(v, nome, settings)
    root = storage_root(settings)
    return to_md(v, nome, repo.collection_names_of(video_id)), os.path.join(root, rel), rel


def _inside(root: str, path: str) -> bool:
    root = os.path.realpath(root)
    return os.path.realpath(path).startswith(root + os.sep)


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _remove(path: str | None, root: str) -> None:
    """Apaga um .md antigo, e as pastas que ficarem vazias, sem nunca sair da raiz."""
    if not path or not os.path.isfile(path):
        return
    try:
        os.unlink(path)
    except OSError:
        return
    d = os.path.dirname(path)
    root_real = os.path.realpath(root)
    while d and os.path.realpath(d) != root_real and _inside(root, d):
        try:
            os.rmdir(d)
        except OSError:
            break
        d = os.path.dirname(d)


def sync(video_id: int, settings: dict | None = None, old_root: str | None = None) -> str | None:
    """Grava (ou regrava) o .md de um vídeo pronto e remove o antigo se o caminho mudou.
    Devolve o caminho absoluto."""
    v = repo.get_video(video_id)
    if not v or v.get("state") != "ready":
        return None
    settings = settings or repo.get_settings()
    out = render(video_id, settings)
    if out is None:
        return None
    texto, path, _rel = out
    root = storage_root(settings)
    if not _inside(root, path):
        raise ValueError("Caminho do .md fora da pasta da biblioteca.")
    _write_text(path, texto)
    antigo = v.get("md_path")
    if antigo and os.path.abspath(antigo) != os.path.abspath(path):
        raiz_antiga = old_root or root
        if _inside(raiz_antiga, antigo):
            _remove(antigo, raiz_antiga)
    if antigo != path:
        repo.set_md_path(video_id, path)
    return path


def remove_for(md_path: str | None, settings: dict | None = None) -> None:
    root = storage_root(settings)
    if md_path and _inside(root, md_path):
        _remove(md_path, root)


def sync_all(settings: dict | None = None, old_root: str | None = None) -> int:
    settings = settings or repo.get_settings()
    n = 0
    for vid in repo.all_ids():
        if sync(vid, settings, old_root=old_root):
            n += 1
    return n


def library_md(owner: str | None) -> str:
    """Todos os vídeos prontos num arquivo só (o "Baixar library.md" do protótipo)."""
    settings = repo.get_settings()
    partes = ["# Video library", ""]
    for v in repo.list_videos(owner):
        if v["state"] != "ready":
            continue
        out = render(v["id"], settings)
        if out:
            partes += [out[0], ""]
    return "\n".join(partes)


def bundle_md(video_ids: list[int]) -> str:
    """Vários vídeos num .md só, na ordem pedida, com um índice no topo: é o arquivo que se
    entrega a uma IA (o Claude) para trabalhar sobre a seleção feita na tela."""
    settings = repo.get_settings()
    textos, titulos = [], []
    for vid in video_ids:
        out = render(vid, settings)
        if not out:
            continue
        v = repo.get_video(vid) or {}
        titulos.append(v.get("title") or f"video-{vid}")
        textos.append(out[0])
    partes = [f"# Biblioteca de conhecimento — {len(textos)} "
              f"{'vídeo' if len(textos) == 1 else 'vídeos'}", "",
              f"Exportado em {time.strftime('%Y-%m-%d %H:%M')}. Cada vídeo abaixo traz metadados "
              "(entre ---), resumo, transcrição com tempo, frames-chave, texto na tela e links.", "",
              "## Índice", "",
              *[f"{i}. {t}" for i, t in enumerate(titulos, 1)], ""]
    for t in textos:
        partes += [t, ""]
    return "\n".join(partes)


def bundle_zip(video_ids: list[int]) -> bytes:
    """Os mesmos .md num .zip, um arquivo por vídeo nas pastas do padrão configurado
    ({category}/{date}-{slug}.md): para soltar a pasta inteira para o Claude Code ler."""
    import io
    import zipfile
    settings = repo.get_settings()
    buf, usados = io.BytesIO(), set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for vid in video_ids:
            out = render(vid, settings)
            if not out:
                continue
            texto, _abs, rel = out
            if rel in usados:                       # mesmo título e data: não sobrescreve
                base, ext = os.path.splitext(rel)
                rel = f"{base}-{vid}{ext}"
            usados.add(rel)
            z.writestr(rel, texto)
    return buf.getvalue()


def file_tree(owner: str | None) -> dict:
    """Árvore de arquivos (relativa) mostrada em Configurações."""
    settings = repo.get_settings()
    root = storage_root(settings)
    rels = []
    for v in repo.list_videos(owner):
        if v["state"] != "ready":
            continue
        full = repo.get_video(v["id"])
        cat = repo.get_category(full["category_id"]) if full.get("category_id") else None
        rels.append(rel_path(full, cat["name"] if cat else None, settings))
    return {"root": root, "files": sorted(rels)}
