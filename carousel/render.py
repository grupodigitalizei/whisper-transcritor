"""Exportação de slides do carrossel como imagem, pelo Ego Browser.

O desenhista é um só (static/carousel-slide.js): o Python monta um HTML
autossuficiente (fonte em base64, JS embutido, imagens como data URL, dados em
<script type="application/json">), grava num diretório temporário e manda o
Ego Browser (`ego-browser nodejs`, script por stdin) abrir esse arquivo e
fotografar cada slide. Nada é instalado e nenhum outro navegador é usado.

Decisões medidas no Ego Browser (documentadas aqui porque mudam o código):
- `file://` abre sem fricção; não precisa de servidor HTTP.
- O Ego roda com devicePixelRatio 2. `page.screenshot({clip})` já corrige o DPR
  e devolve exatamente W×H, mas SÓ com `fullPage: true` quando o clip passa do
  viewport (sem isso a área fora da janela sai branca).
- JPEG: `page.cdp('Page.captureScreenshot', {format:'jpeg', quality:95,
  clip:{..., scale: 1/dpr}, captureBeyondViewport:true})`. Com scale 1 sairia
  2W×2H. O JPEG do CDP preserva o perfil ICC (o ffmpeg o perderia).
- As imagens saem marcadas com o perfil de cor da tela (iCCP / ICC_PROFILE), não
  em sRGB puro; leitores com gerenciamento de cor mostram as cores certas.
- Um slide por vez fica visível (os outros ficam display:none): a página nunca
  passa de H px de altura, sem risco de limite de textura em lotes grandes.
"""
from __future__ import annotations

import base64
import functools
import json
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Callable

from .styles import FORMATS, LOOK_KEYS, STYLES, slugify

_ROOT = Path(__file__).resolve().parent.parent
_JS_PATH = _ROOT / "static" / "carousel-slide.js"
_FONT_PATH = _ROOT / "static" / "fonts" / "plus-jakarta-sans-variable.woff2"

CSP = ("default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
       "script-src 'unsafe-inline'; font-src data:")
RESULT_MARK = "__CAROUSEL_RESULT__"
_LOCK = threading.Lock()  # uma exportação por vez; as outras esperam na fila
_SAFE_ID = re.compile(r"[^0-9A-Za-z_-]")


class RenderError(Exception):
    """Falha de exportação, com mensagem curta em PT-BR para mostrar ao usuário."""


# ── Disponibilidade ────────────────────────────────────────────────────────
def render_available() -> tuple[bool, str | None]:
    """(True, None) se o Ego Browser responde. Nunca instala nada."""
    exe = shutil.which("ego-browser")
    if not exe:
        return False, "O Ego Browser não está instalado."
    try:
        p = subprocess.run(
            [exe, "nodejs", "-e",
             'const s = await listTaskSpaces(); console.log("ego-ok " + Array.isArray(s));'],
            capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, "O Ego Browser não respondeu. Abra o ego lite e tente de novo."
    except OSError:
        return False, "O Ego Browser não está instalado."
    if p.returncode != 0 or "ego-ok" not in (p.stdout + p.stderr):
        return False, "O Ego Browser não está aberto. Abra o ego lite e tente de novo."
    return True, None


# ── HTML ───────────────────────────────────────────────────────────────────
@functools.lru_cache(maxsize=1)
def _font_b64() -> str:
    return base64.b64encode(_FONT_PATH.read_bytes()).decode("ascii")


def _js_source() -> str:
    return _JS_PATH.read_text(encoding="utf-8").replace("</script", "<\\/script").replace("<!--", "<\\!--")


def _sniff_mime(b: bytes) -> str | None:
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _as_dict(doc) -> dict:
    if hasattr(doc, "model_dump"):
        return doc.model_dump()
    if not isinstance(doc, dict):
        raise RenderError("Carrossel inválido.")
    return doc


def _json_for_script(obj) -> str:
    # `<` vira \u003c: nenhum `</script>` nem `<!--` consegue sair do bloco.
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(
        "\u2028", "\\u2028").replace("\u2029", "\\u2029")


_BOOT = r"""
(function () {
  var D = JSON.parse(document.getElementById('carousel-data').textContent);
  window.__errors = [];
  window.__ids = [];
  var host = document.getElementById('slides');
  function assetUrl(name) { return (D.assets && D.assets[name]) || ''; }
  D.slides.forEach(function (it) {
    var box = document.createElement('div');
    box.id = 'slide-' + it.safeId;
    box.className = 'slide-box';
    box.style.cssText = 'position:relative;margin:0;padding:0;overflow:hidden;width:' + D.W + 'px;height:' + D.H + 'px';
    host.appendChild(box);
    window.__ids.push(it.safeId);
    try {
      var ctx = { style: D.style, styleName: D.styleName, format: D.format, W: D.W, H: D.H,
        index: it.index, total: D.total, identity: D.identity, collab: D.collab, look: D.look,
        assetUrl: assetUrl, editable: false, exporting: true };
      box.appendChild(window.CarouselSlide.render(it.slide, ctx));
    } catch (e) { window.__errors.push(it.safeId + ': ' + (e && e.message || e)); }
  });
  window.__show = function (safeId) {
    document.querySelectorAll('.slide-box').forEach(function (b) {
      b.style.display = (safeId === null || b.id === 'slide-' + safeId) ? 'block' : 'none';
    });
    window.scrollTo(0, 0);
  };
})();
"""


def _clean_look(look) -> dict:
    """Só as chaves conhecidas do look de nível carrossel (o desenhista valida os valores)."""
    if not isinstance(look, dict):
        return {}
    return {k: look[k] for k in LOOK_KEYS if look.get(k) is not None}


def build_html(doc: dict, asset_resolver: Callable[[str], bytes | None], *,
               slide_ids=None, fmt_ratio: str | None = None) -> str:
    """HTML autossuficiente com os slides pedidos, cada um em `#slide-<id>` (W×H, sem escala).

    Sem nenhuma URL externa: imagens e avatares entram como data URL; um asset que o
    resolvedor não achar (None) simplesmente deixa o slide sem imagem.
    """
    doc = _as_dict(doc)
    fmt = fmt_ratio or doc.get("format") or "4:5"
    if fmt not in FORMATS:
        raise RenderError("Formato de imagem desconhecido.")
    W, H = FORMATS[fmt]
    style_name = doc.get("style") if doc.get("style") in STYLES else "editorial"
    wanted = None if slide_ids is None else list(slide_ids)
    all_slides = list(doc.get("slides") or [])
    total = len(all_slides)

    assets: dict[str, str] = {}

    def want_asset(name):
        if not name or name in assets or not isinstance(name, str):
            return
        try:
            raw = asset_resolver(name)
        except Exception:
            raw = None
        mime = _sniff_mime(raw) if raw else None
        if mime:
            assets[name] = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")

    items, seen = [], set()
    for i, s in enumerate(all_slides):
        sid = str(s.get("id") or i)
        if wanted is not None and sid not in wanted:
            continue
        safe = _SAFE_ID.sub("", sid) or f"s{i}"
        while safe in seen:
            safe += "x"
        seen.add(safe)
        want_asset(s.get("image"))
        items.append({"index": i, "safeId": safe, "id": sid, "slide": dict(s)})
    if wanted is not None:
        missing = [w for w in wanted if w not in {it["id"] for it in items}]
        if missing:
            raise RenderError("Slide não encontrado no carrossel.")
    if not items:
        raise RenderError("O carrossel não tem slides para exportar.")
    ident = dict(doc.get("identity") or {})
    collab = dict(doc.get("collab") or {})
    want_asset(ident.get("avatar"))
    want_asset(collab.get("avatar"))
    # nome de asset que não virou data URL não segue no HTML (nem como texto de URL)
    for holder, key in [(it["slide"], "image") for it in items] + [(ident, "avatar"), (collab, "avatar")]:
        if holder.get(key) not in assets:
            holder[key] = None

    data = {"W": W, "H": H, "format": fmt, "styleName": style_name, "style": STYLES[style_name],
            "total": total, "identity": ident, "collab": collab, "look": _clean_look(doc.get("look")),
            "slides": items, "assets": assets}
    font_css = ("@font-face{font-family:'Plus Jakarta Sans';font-style:normal;font-weight:200 900;"
                "font-display:block;src:url(data:font/woff2;base64," + _font_b64() + ") format('woff2')}")
    return (
        '<!doctype html>\n<html lang="pt-BR"><head><meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n'
        f'<title>Slides</title>\n<style>{font_css}'
        f'html,body{{margin:0;padding:0;background:#fff}}.slide-box{{display:block}}</style>\n'
        f'</head><body><div id="slides"></div>\n'
        f'<script type="application/json" id="carousel-data">{_json_for_script(data)}</script>\n'
        f'<script>{_js_source()}</script>\n<script>{_BOOT}</script>\n</body></html>\n'
    )


# ── Execução no Ego Browser ────────────────────────────────────────────────
_NODE_SCRIPT = r"""
const JOBS = __JOBS__;
const SPACE_NAME = /*@@SPACE_NAME@@*/null;
const fs = await import("node:fs");
const PREP = `(async () => {
  const t = (p, ms) => Promise.race([p, new Promise(r => setTimeout(r, ms))]);
  await t(Promise.all([document.fonts.load('800 40px "Plus Jakarta Sans"'),
    document.fonts.load('400 30px "Plus Jakarta Sans"'), document.fonts.ready]), 6000);
  await Promise.all([...document.images].map(im => t(im.decode().catch(() => {}), 6000)));
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  return { dpr: window.devicePixelRatio, errors: window.__errors || ['sem desenhista'], ids: window.__ids || [],
    font: document.fonts.check('800 40px "Plus Jakarta Sans"'),
    imgs: [...document.images].every(i => i.complete && i.naturalWidth > 0) };
})()`;
const result = { jobs: [] };
const task = await taskSpace(SPACE_NAME);
try {
  const page = task.page("p1");
  for (const job of JOBS) {
    const r = { shots: [], error: null };
    await page.goto(job.url);
    const prep = await page.evaluate(PREP);
    r.prep = prep;
    if (job.probe) r.probe = await page.evaluate(job.probe);
    if (prep.errors.length) { r.error = prep.errors.join("; "); result.jobs.push(r); continue; }
    if (job.shots) {
      for (const s of job.slides) {
        await page.evaluate(`window.__show(${JSON.stringify(s.safeId)})`);
        const rect = await page.evaluate(`(() => { const r = document.getElementById(${JSON.stringify("slide-" + s.safeId)}).getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height }; })()`);
        if (Math.round(rect.width) !== job.W || Math.round(rect.height) !== job.H) {
          r.error = "medida inesperada do slide " + s.id + ": " + rect.width + "x" + rect.height; break;
        }
        const clip = { x: rect.x, y: rect.y, width: job.W, height: job.H };
        if (job.fmt === "png") {
          await page.screenshot({ path: s.path, clip, fullPage: true });
        } else {
          const c = await page.cdp("Page.captureScreenshot", {
            format: "jpeg", quality: 95, captureBeyondViewport: true,
            clip: { ...clip, scale: 1 / prep.dpr } });
          fs.writeFileSync(s.path, Buffer.from(c.data, "base64"));
        }
        r.shots.push({ id: s.id, path: s.path });
      }
    }
    result.jobs.push(r);
  }
} finally {
  try { result.finish = await task.finish({ keep: [] }); } catch (e) { result.finishError = String(e); }
  console.log("__CAROUSEL_RESULT__" + JSON.stringify(result));
}
"""


def _png_size(b: bytes) -> tuple[int, int] | None:
    if b[:8] != b"\x89PNG\r\n\x1a\n" or b[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", b[16:24])


def _jpeg_size(b: bytes) -> tuple[int, int] | None:
    if b[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(b):
        if b[i] != 0xFF:
            i += 1
            continue
        m = b[i + 1]
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        ln = struct.unpack(">H", b[i + 2:i + 4])[0]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", b[i + 5:i + 9])
            return w, h
        i += 2 + ln
    return None


def _norm_fmt(fmt: str) -> str:
    f = (fmt or "jpg").lower().lstrip(".")
    if f == "jpeg":
        f = "jpg"
    if f not in ("jpg", "png"):
        raise RenderError("Formato de arquivo desconhecido (use jpg ou png).")
    return f


def _classify(stderr: str, stdout: str) -> str:
    low = (stderr + stdout).lower()
    if any(k in low for k in ("econnrefused", "not running", "connect", "no ego", "not connected", "socket")):
        return "O Ego Browser não está aberto. Abra o ego lite e tente de novo."
    return "O Ego Browser não conseguiu exportar os slides. Tente de novo."


def _cleanup_space(exe: str, name: str) -> None:
    """Melhor esforço: fecha um TaskSpace que ficou aberto depois de timeout/falha."""
    js = ('const n = %s; for (const s of await listTaskSpaces()) { if (s.name === n) { '
          'try { const t = await taskSpace(s.spaceId ?? s.id); await t.finish({ keep: [] }); } catch (e) {} } }'
          % json.dumps(name))
    try:
        subprocess.run([exe, "nodejs"], input=js, capture_output=True, text=True, timeout=30)
    except Exception:
        pass


def _run(jobs: list[dict]) -> list[dict]:
    """Um único ego-browser para todos os jobs. Devolve, por job: {slides:[(id,bytes)], probe}."""
    exe = shutil.which("ego-browser")
    if not exe:
        raise RenderError("O Ego Browser não está instalado.")
    with _LOCK:
        tmp = Path(tempfile.mkdtemp(prefix="carousel-render-"))
        name = "carousel-export-" + secrets.token_hex(4)
        try:
            specs, meta = [], []
            n_slides = 0
            for ji, job in enumerate(jobs):
                doc = _as_dict(job["doc"])
                fmt = _norm_fmt(job.get("fmt", "jpg"))
                html = build_html(doc, job.get("asset_resolver") or (lambda n: None),
                                  slide_ids=job.get("slide_ids"), fmt_ratio=job.get("fmt_ratio"))
                f = tmp / f"job-{ji}.html"
                f.write_text(html, encoding="utf-8")
                ratio = job.get("fmt_ratio") or doc.get("format") or "4:5"
                W, H = FORMATS[ratio]
                slides = []
                ids = _slide_list(doc, job.get("slide_ids"))
                for k, (sid, safe) in enumerate(ids):
                    slides.append({"id": sid, "safeId": safe, "path": str(tmp / f"{ji}-{k}.{fmt}")})
                n_slides += len(slides)
                shots = job.get("screenshots", True)
                specs.append({"url": f.as_uri(), "fmt": fmt, "W": W, "H": H, "slides": slides,
                              "shots": bool(shots), "probe": job.get("probe")})
                meta.append((fmt, W, H, slides))
            # o nome entra ANTES do JSON dos slides: um texto de slide nunca vira marcador
            script = _NODE_SCRIPT.replace("/*@@SPACE_NAME@@*/null", json.dumps(name)).replace("__JOBS__", json.dumps(specs))
            try:
                p = subprocess.run([exe, "nodejs"], input=script, capture_output=True, text=True,
                                   timeout=60 + 8 * n_slides)
            except subprocess.TimeoutExpired:
                _cleanup_space(exe, name)
                raise RenderError("A exportação demorou demais. Tente de novo.") from None
            # o Ego às vezes manda o console.log para o stderr: procura nos dois
            both = p.stdout + "\n" + p.stderr
            at = both.rfind(RESULT_MARK)
            if p.returncode != 0 or at < 0:
                _cleanup_space(exe, name)
                raise RenderError(_classify(p.stderr, p.stdout))
            res = json.loads(both[at + len(RESULT_MARK):].splitlines()[0])
            if res.get("finishError") or not (res.get("finish") or {}).get("closedSpace", False):
                _cleanup_space(exe, name)
            out = []
            for (fmt, W, H, slides), r in zip(meta, res["jobs"]):
                if r.get("error"):
                    raise RenderError("Não foi possível desenhar o slide: " + str(r["error"])[:160])
                got = []
                for s in r.get("shots", []):
                    b = Path(s["path"]).read_bytes()
                    size = _png_size(b) if fmt == "png" else _jpeg_size(b)
                    if size != (W, H):
                        raise RenderError(f"A imagem saiu com tamanho inesperado ({size}, esperado {W}x{H}).")
                    got.append((s["id"], b))
                out.append({"slides": got, "probe": r.get("probe"), "prep": r.get("prep")})
            if len(out) != len(jobs):
                raise RenderError("O Ego Browser devolveu um resultado incompleto.")
            return out
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _slide_list(doc: dict, slide_ids) -> list[tuple[str, str]]:
    """(id, safeId) na mesma ordem e com o mesmo saneamento de build_html."""
    out, seen = [], set()
    wanted = None if slide_ids is None else list(slide_ids)
    for i, s in enumerate(doc.get("slides") or []):
        sid = str(s.get("id") or i)
        if wanted is not None and sid not in wanted:
            continue
        safe = _SAFE_ID.sub("", sid) or f"s{i}"
        while safe in seen:
            safe += "x"
        seen.add(safe)
        out.append((sid, safe))
    return out


def _render_batch(jobs: list[dict]) -> list[list[tuple[str, bytes]]]:
    """Vários documentos/formatos num único TaskSpace.

    Cada job: {doc, asset_resolver, slide_ids=None, fmt='jpg', fmt_ratio=None}.
    Devolve, por job, a lista (slide_id, bytes).
    """
    return [r["slides"] for r in _run(jobs)]


# ── API pública ────────────────────────────────────────────────────────────
def render_slides(doc: dict, asset_resolver: Callable[[str], bytes | None], slide_ids=None,
                  fmt: str = "jpg", fmt_ratio: str | None = None) -> list[tuple[str, bytes]]:
    """[(id, bytes)] na ordem do carrossel. Uma exportação por vez (chamadas simultâneas enfileiram)."""
    return _render_batch([{"doc": doc, "asset_resolver": asset_resolver, "slide_ids": slide_ids,
                           "fmt": fmt, "fmt_ratio": fmt_ratio}])[0]


def render_one(doc: dict, asset_resolver: Callable[[str], bytes | None], slide_id: str,
               fmt: str = "png", fmt_ratio: str | None = None) -> bytes:
    """Um slide, PNG 1080 px de largura por padrão."""
    got = render_slides(doc, asset_resolver, slide_ids=[slide_id], fmt=fmt, fmt_ratio=fmt_ratio)
    if not got:
        raise RenderError("Slide não encontrado no carrossel.")
    return got[0][1]


def caption_text(doc: dict) -> str:
    """Conteúdo do `legenda.txt`: legenda + linha em branco + hashtags com `#`."""
    doc = _as_dict(doc)
    cap = str(doc.get("caption") or "").strip()
    tags = []
    for t in doc.get("hashtags") or []:
        t = re.sub(r"\s+", "", str(t or "")).lstrip("#")
        if t and "#" + t not in tags:
            tags.append("#" + t)
    parts = [p for p in (cap, " ".join(tags)) if p]
    return "\n\n".join(parts) + ("\n" if parts else "")


def export_zip(doc: dict, asset_resolver: Callable[[str], bytes | None], fmt: str = "png",
               fmt_ratio: str | None = None) -> str:
    """Zip temporário com `<slug>-01.png`, `<slug>-02.png`… e `legenda.txt`; quem chama remove o arquivo."""
    doc = _as_dict(doc)
    ext = _norm_fmt(fmt)
    shots = render_slides(doc, asset_resolver, None, ext, fmt_ratio)
    slug = slugify(doc.get("title") or "")
    width = max(2, len(str(len(shots))))
    fd = tempfile.NamedTemporaryFile(prefix="carrossel-", suffix=".zip", delete=False)
    fd.close()
    try:
        with zipfile.ZipFile(fd.name, "w", zipfile.ZIP_STORED) as z:  # JPEG/PNG já são comprimidos
            for n, (_sid, data) in enumerate(shots, 1):
                z.writestr(f"{slug}-{n:0{width}d}.{ext}", data)
            z.writestr("legenda.txt", caption_text(doc).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    except Exception:
        Path(fd.name).unlink(missing_ok=True)
        raise
    return fd.name


# ── PDF (gerador mínimo, sem dependência) ──────────────────────────────────
_PX_TO_PT = 0.75  # 1 px CSS = 0,75 pt: 1080 px viram 810 pt


def _jpeg_components(b: bytes) -> int | None:
    """Número de componentes de cor do JPEG (1 cinza, 3 RGB/YCbCr, 4 CMYK), lido do SOF."""
    i = 2
    while i + 9 < len(b):
        if b[i] != 0xFF:
            i += 1
            continue
        m = b[i + 1]
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        ln = struct.unpack(">H", b[i + 2:i + 4])[0]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            return b[i + 9]
        i += 2 + ln
    return None


def _pdf_text(s: str) -> bytes:
    """String de texto PDF em UTF-16BE com BOM, em hexadecimal (aceita qualquer caractere)."""
    return b"<FEFF" + s.encode("utf-16-be").hex().upper().encode("ascii") + b">"


def jpegs_to_pdf(pages: list[bytes], title: str = "") -> bytes:
    """PDF com uma página por JPEG, do tamanho da imagem (px × 0,75 pt), imagem em /DCTDecode."""
    if not pages:
        raise RenderError("O carrossel não tem slides para exportar.")
    objs: list[bytes] = []  # objs[k] = corpo do objeto k+1

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    catalog = add(b"")  # preenchido no fim
    pages_id = add(b"")
    kids = []
    for n, jpg in enumerate(pages):
        size = _jpeg_size(jpg)
        comps = _jpeg_components(jpg)
        if not size or comps not in (1, 3, 4):
            raise RenderError("Não foi possível montar o PDF (imagem inválida).")
        w, h = size
        cs = {1: b"/DeviceGray", 3: b"/DeviceRGB", 4: b"/DeviceCMYK"}[comps]
        img = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s "
                  b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (w, h, cs, len(jpg))
                  + jpg + b"\nendstream")
        pw, ph = w * _PX_TO_PT, h * _PX_TO_PT
        dims = b"%s %s" % (_num(pw), _num(ph))
        draw = b"q " + _num(pw) + b" 0 0 " + _num(ph) + b" 0 0 cm /Im%d Do Q" % n
        content = add(b"<< /Length %d >>\nstream\n" % len(draw) + draw + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %s] " % (pages_id, dims)
                        + b"/Resources << /XObject << /Im%d %d 0 R >> >> /Contents %d 0 R >>" % (n, img, content)))
    objs[pages_id - 1] = (b"<< /Type /Pages /Count %d /Kids [" % len(kids)
                          + b" ".join(b"%d 0 R" % k for k in kids) + b"] >>")
    objs[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    info = add(b"<< /Title " + _pdf_text(title or "Carrossel") + b" /Producer (whisper-transcritor) >>")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for k, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % k + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += (b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, catalog, info, xref))
    return bytes(out)


def _num(v: float) -> bytes:
    return (b"%d" % v) if float(v).is_integer() else (b"%.2f" % v).rstrip(b"0").rstrip(b".")


def export_pdf(doc: dict, asset_resolver: Callable[[str], bytes | None],
               fmt_ratio: str | None = None) -> bytes:
    """PDF com 1 slide por página (página do tamanho do slide). Slides renderizados como JPEG."""
    doc = _as_dict(doc)
    shots = render_slides(doc, asset_resolver, None, "jpg", fmt_ratio)
    return jpegs_to_pdf([data for _sid, data in shots], title=str(doc.get("title") or ""))
