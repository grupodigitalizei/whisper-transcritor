"""Testes de carousel.render (exportação de slides pelo Ego Browser).

Os testes que desenham de verdade são pulados quando o binário `ego-browser`
não existe ou o ego lite não responde. Nada aqui instala ou abre outro
navegador. As renderizações são agrupadas em poucos lotes (um TaskSpace por
lote) para o arquivo rodar rápido.
"""
import base64
import io
import json
import re
import shutil
import struct
import subprocess
import threading
import zipfile
import zlib
from pathlib import Path

import pytest

from carousel import render
from carousel.styles import FORMATS, STYLES, slugify

slow = pytest.mark.slow


# ── Material de teste ──────────────────────────────────────────────────────
def _png(w=64, h=64):
    """PNG RGB sólido-gradiente, sem Pillow."""
    raw = b"".join(b"\x00" + b"".join(bytes((x * 4 % 256, y * 4 % 256, 160)) for x in range(w)) for y in range(h))

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


FOTO = _png()
ASSETS = {"foto.png": FOTO, "av.png": FOTO}


def resolver(name):
    return ASSETS.get(name)


def make_doc(style="dark", fmt="4:5", **kw):
    doc = {
        "title": "Como ler mais", "style": style, "format": fmt,
        "identity": {"name": "Maria Souza", "handle": "mariasouza", "avatar": "av.png"},
        "collab": {"enabled": False},
        "caption": "Leia mais todo dia.", "hashtags": ["leitura", "#hábitos"],
        "slides": [
            {"id": "s1", "kind": "capa", "title": "O segredo que ninguém conta sobre ler mais",
             "body": "Três hábitos simples. #leitura", "highlight": "segredo", "image": "foto.png", "design": {}},
            {"id": "s2", "kind": "conteudo", "title": "Comece com dez minutos por dia",
             "body": "Pouco, todo dia.", "highlight": "", "image": "foto.png", "design": {"imageHeight": 2}},
            {"id": "s3", "kind": "conteudo", "title": "Sem imagem aqui", "body": "Texto.", "highlight": "", "image": None,
             "image_prompt": "foto de uma estante"},
            {"id": "s4", "kind": "cta", "title": "Siga para mais", "body": "", "highlight": "", "image": None},
        ],
    }
    doc.update(kw)
    return doc


def ffprobe_dims(data: bytes, tmp_path: Path, name="x.jpg"):
    f = tmp_path / name
    f.write_bytes(data)
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", str(f)],
                         check=True, capture_output=True, text=True).stdout.strip()
    w, h = out.split(",")[:2]
    return int(w), int(h)


def rgb(hexcolor):
    h = hexcolor.lstrip("#")
    return "rgb({}, {}, {})".format(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


# ── Sem Ego Browser: não precisam de navegador ─────────────────────────────
def test_build_html_sem_url_externa_e_com_csp():
    html = render.build_html(make_doc(), resolver)
    assert f'content="{render.CSP}"' in html
    assert "default-src 'none'" in html and "img-src data:" in html and "font-src data:" in html
    # a única URL http(s) permitida é o namespace SVG usado pelo desenhista (não faz requisição)
    urls = re.findall(r"https?://[^\s\"'<>)]+", html)
    assert set(urls) <= {"http://www.w3.org/2000/svg"}, urls
    assert 'src="' not in html or 'src="data:' in html  # nenhum <img src> externo no HTML estático
    assert "data:font/woff2;base64," in html and "data:image/png;base64," in html
    assert html.index("Content-Security-Policy") < html.index("<script")  # a CSP vem antes de qualquer script


def test_build_html_asset_ausente_nao_vira_requisicao():
    doc = make_doc()
    doc["slides"][0]["image"] = "https://evil.example/pixel.png"
    doc["identity"]["avatar"] = "http://evil.example/a.png"
    html = render.build_html(doc, lambda n: None)
    assert "evil.example" not in html
    assert "data:image" not in html
    # resolvedor que explode também não derruba o HTML
    def boom(n):
        raise OSError("disco")
    assert "data:image" not in render.build_html(make_doc(), boom)


def test_build_html_nao_deixa_script_solto():
    hostile = "</script><script>window.__pwn=1</script><!-- x"
    doc = make_doc()
    doc["slides"][0]["title"] = hostile
    doc["slides"][0]["body"] = hostile
    doc["identity"]["name"] = hostile
    html = render.build_html(doc, resolver)
    # só os 3 blocos do próprio arquivo (dados, desenhista, inicialização)
    assert len(re.findall(r"</script", html, re.I)) == 3
    assert len(re.findall(r"<script", html, re.I)) == 3
    assert "<!--" not in html
    assert "\\u003c/script" in html


def test_build_html_id_do_slide_saneado():
    doc = make_doc()
    doc["slides"][0]["id"] = 'a"><img src=x onerror=1>'
    html = render.build_html(doc, resolver)
    assert 'id="slide-' not in html.split('<div id="slides">')[0]
    data = json.loads(re.search(r'id="carousel-data">(.*?)</script>', html, re.S).group(1))
    assert data["slides"][0]["safeId"] == "aimgsrcxonerror1"
    assert data["W"] == 1080 and data["H"] == 1350


def test_build_html_formato_e_selecao():
    doc = make_doc(fmt="4:5")
    html = render.build_html(doc, resolver, slide_ids=["s2", "s4"], fmt_ratio="9:16")
    data = json.loads(re.search(r'id="carousel-data">(.*?)</script>', html, re.S).group(1))
    assert (data["W"], data["H"]) == FORMATS["9:16"]
    assert [s["id"] for s in data["slides"]] == ["s2", "s4"]
    assert [s["index"] for s in data["slides"]] == [1, 3] and data["total"] == 4  # n/N usa o carrossel inteiro
    with pytest.raises(render.RenderError):
        render.build_html(doc, resolver, fmt_ratio="2:3")
    with pytest.raises(render.RenderError):
        render.build_html(doc, resolver, slide_ids=["nao-existe"])


def test_build_html_passa_look_e_exporting():
    doc = make_doc(look={"bg": "#000000", "showAuthor": False, "gap": 12, "lixo": "x", "accent": None})
    html = render.build_html(doc, resolver)
    data = json.loads(re.search(r'id="carousel-data">(.*?)</script>', html, re.S).group(1))
    assert data["look"] == {"bg": "#000000", "showAuthor": False, "gap": 12}
    assert data["identity"]["name"] == "Maria Souza"
    assert "exporting: true" in render._BOOT and "look: D.look" in render._BOOT
    assert json.loads(re.search(r'id="carousel-data">(.*?)</script>', render.build_html(make_doc(), resolver),
                                re.S).group(1))["look"] == {}


def test_legenda_txt():
    assert render.caption_text(make_doc()) == "Leia mais todo dia.\n\n#leitura #hábitos\n"
    assert render.caption_text(make_doc(caption="", hashtags=["a b", "", "a"])) == "#ab #a\n"
    assert render.caption_text(make_doc(caption="", hashtags=[])) == ""


# JPEG 16×20 (baseline, YCbCr) gerado uma vez com ffmpeg, embutido para não depender de Pillow.
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAgAAAQABAAD//gAPTGF2YzYzLjEuMTAxAP/bAEMACAQEBAQEBQUFBQUFBgYGBgYGBgYGBgYGBgcHBwgICAcHBwYG"
    "BwcICAgICQkJCAgICAkJCgoKDAwLCw4ODhERFP/EAEwAAQEAAAAAAAAAAAAAAAAAAAAGAQEBAAAAAAAAAAAAAAAAAAAABhABAAAAAAAA"
    "AAAAAAAAAAAAABEBAAAAAAAAAAAAAAAAAAAAAP/AABEIABQAEAMBIgACEQADEQD/2gAMAwEAAhEDEQA/AJwBfJQAB//Z")


def _check_pdf(pdf: bytes, n: int, size_px: tuple[int, int], jpegs=None):
    pypdf = pytest.importorskip("pypdf")
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    rd = pypdf.PdfReader(io.BytesIO(pdf), strict=True)
    assert len(rd.pages) == n
    for k, pg in enumerate(rd.pages):
        assert (float(pg.mediabox.width), float(pg.mediabox.height)) == (size_px[0] * 0.75, size_px[1] * 0.75)
        xo = pg["/Resources"]["/XObject"]
        (name,) = list(xo)
        img = xo[name].get_object()
        assert img["/Filter"] == "/DCTDecode" and img["/ColorSpace"] == "/DeviceRGB"
        assert (img["/Width"], img["/Height"]) == size_px
        raw = img.get_data()
        assert raw[:2] == b"\xff\xd8"
        if jpegs is not None:
            assert raw == jpegs[k]
    return rd


def test_pdf_minimo_valido():
    pdf = render.jpegs_to_pdf([JPEG, JPEG, JPEG], title="Café: ação")
    rd = _check_pdf(pdf, 3, (16, 20), [JPEG] * 3)
    assert rd.metadata.title == "Café: ação"
    with pytest.raises(render.RenderError):
        render.jpegs_to_pdf([])
    with pytest.raises(render.RenderError):
        render.jpegs_to_pdf([FOTO])  # PNG não entra


def test_medidores_de_imagem():
    assert render._png_size(FOTO) == (64, 64)
    assert render._png_size(b"nope") is None
    assert render._jpeg_size(b"\xff\xd8\xff\xc0\x00\x11\x08\x05\x00\x04\x38" + b"\x00" * 20) == (1080, 1280)
    assert render._jpeg_size(b"\x89PNG") is None


def test_indisponivel_sem_binario(monkeypatch):
    monkeypatch.setattr(render.shutil, "which", lambda n: None)
    ok, why = render.render_available()
    assert ok is False and "Ego Browser" in why
    with pytest.raises(render.RenderError) as e:
        render.render_slides(make_doc(), resolver)
    assert "Ego Browser" in str(e.value)


def test_formato_de_arquivo_invalido():
    with pytest.raises(render.RenderError):
        render._norm_fmt("webp")
    assert render._norm_fmt("JPEG") == "jpg" and render._norm_fmt(".png") == "png"


# ── Com Ego Browser ────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def ego():
    ok, why = render.render_available()
    if not ok:
        pytest.skip(f"Ego Browser indisponível: {why}")


COMBOS = [(s, f) for s in STYLES for f in FORMATS]


@pytest.fixture(scope="module")
def batch(ego):
    """42 jobs num único TaskSpace: 21 em PNG (2 slides) e 21 em JPEG (1 slide)."""
    jobs = []
    for s, f in COMBOS:
        jobs.append({"doc": make_doc(s, f), "asset_resolver": resolver, "slide_ids": ["s1", "s2"], "fmt": "png"})
    for s, f in COMBOS:
        jobs.append({"doc": make_doc(s, f), "asset_resolver": resolver, "slide_ids": ["s1"], "fmt": "jpg"})
    res = render._run(jobs)
    return {"png": res[:21], "jpg": res[21:]}


@slow
@pytest.mark.parametrize("i", range(21), ids=[f"{s}-{f}" for s, f in COMBOS])
def test_png_tem_tamanho_exato(batch, i):
    style, fmt = COMBOS[i]
    W, H = FORMATS[fmt]
    slides = batch["png"][i]["slides"]
    assert [sid for sid, _ in slides] == ["s1", "s2"]
    for _sid, data in slides:
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", data[16:24]) == (W, H)  # IHDR lido na mão, sem Pillow


@slow
@pytest.mark.parametrize("i", range(21), ids=[f"{s}-{f}" for s, f in COMBOS])
def test_jpeg_valido_e_dimensoes(batch, i, tmp_path):
    style, fmt = COMBOS[i]
    W, H = FORMATS[fmt]
    (sid, data), = batch["jpg"][i]["slides"]
    assert sid == "s1" and data[:2] == b"\xff\xd8"  # SOI
    assert render._jpeg_size(data) == (W, H)
    if shutil.which("ffprobe"):
        assert ffprobe_dims(data, tmp_path) == (W, H)


@pytest.fixture(scope="module")
def probes(ego):
    """Geometria lida no DOM (page.evaluate) de todos os 21 estilo×formato, mais XSS, CSP e twitter."""
    probe = """(() => {
      const D = JSON.parse(document.getElementById('carousel-data').textContent);
      return D.slides.map(it => {
        const box = document.getElementById('slide-' + it.safeId), root = box.firstElementChild;
        const rr = root.getBoundingClientRect(), s = it.slide;
        const allImgs = root.querySelectorAll('img');
        const imgs = [...allImgs].filter(i => i.getBoundingClientRect().width > 200);  // fora o avatar
        const avatars = [...allImgs].filter(i => Math.round(i.getBoundingClientRect().width) === 84).length;
        const pager = [...root.querySelectorAll('div')].find(d => d.children.length === 0 && /^\\d+\\/\\d+$/.test(d.textContent.trim()));
        const titleEls = [...root.querySelectorAll('[data-slide-title]')];
        const author = root.querySelector('span') && [...root.querySelectorAll('span')].some(e => e.textContent === 'Maria Souza');
        const titleFont = titleEls.length ? Math.max(...titleEls.map(e => parseFloat(getComputedStyle(e).fontSize))) : null;
        const hl = s.highlight ? [...root.querySelectorAll('span')].filter(e => e.textContent === s.highlight)
          .map(e => getComputedStyle(e).color) : [];
        return { id: s.id, w: rr.width, h: rr.height, imgCount: imgs.length, allImgs: allImgs.length, avatars, author,
          bg: getComputedStyle(root).backgroundColor, placeholders: root.querySelectorAll('[data-photo-placeholder]').length,
          photoBoxes: root.querySelectorAll('[data-photo]').length,
          imgBoxH: imgs[0] ? imgs[0].parentElement.getBoundingClientRect().height : null,
          pagerGap: pager ? rr.bottom - pager.getBoundingClientRect().bottom : null,
          titleFont, hl, text: root.textContent, bTags: root.querySelectorAll('b,script').length,
          pwn: window.__pwn === undefined ? null : window.__pwn,
          fm: window.CarouselSlide.fakeMetrics(s.id, it.index) };
      });
    })()"""
    csp_probe = """(async () => {
      let v = null;
      document.addEventListener('securitypolicyviolation', e => { v = e.violatedDirective; });
      new Image().src = 'https://example.invalid/pixel.png';
      await new Promise(r => setTimeout(r, 400));
      return { violated: v };
    })()"""
    jobs = [{"doc": make_doc(s, f), "asset_resolver": resolver, "probe": probe, "screenshots": False}
            for s, f in COMBOS]
    # look de nível carrossel (2 jobs), XSS e CSP
    jobs.append({"doc": make_doc("editorial", "4:5", look={"bg": "#000000", "showAuthor": False, "titleSize": 100,
                                                            "gap": 10}),
                 "asset_resolver": resolver, "probe": probe, "screenshots": False})
    jobs.append({"doc": make_doc("editorial", "9:16"), "asset_resolver": resolver, "probe": probe, "screenshots": False})
    hostile = "<img src=x onerror=window.__pwn=1>"
    xss = make_doc("dark", "4:5")
    xss["slides"][0].update(title=hostile, body=hostile + " <b>x</b>", highlight="", image=None)
    xss["slides"][1].update(title="</script><script>window.__pwn=2</script>", body="<!-- c -->", highlight="", image=None)
    xss["identity"]["name"] = "<b>Maria</b>"
    xss["slides"][2]["image"] = "https://evil.example/p.png"  # resolvedor devolve None
    jobs.append({"doc": xss, "asset_resolver": lambda n: None, "probe": probe, "screenshots": False})
    jobs.append({"doc": make_doc(), "asset_resolver": resolver, "probe": csp_probe, "screenshots": False})
    res = render._run(jobs)
    return {"combos": res[:21], "look": res[21:23], "xss": res[23], "csp": res[24], "xss_doc": xss}


def _foto_h(mode, fmt, ih=1):
    """Altura da foto do Slide.dc.html: 40 %/42 % (Em cima/Embaixo), 36 %/34 % (Cartão), teto 72 %."""
    W, H = FORMATS[fmt]
    tall = H / W > 1.5
    base = (0.34 if tall else 0.36) if mode == "card" else (0.42 if tall else 0.40)
    return round(min(H * base * ih, H * 0.72))


@slow
@pytest.mark.parametrize("i", range(21), ids=[f"{s}-{f}" for s, f in COMBOS])
def test_geometria(probes, i):
    style, fmt = COMBOS[i]
    W, H = FORMATS[fmt]
    st = STYLES[style]
    by_id = {p["id"]: p for p in probes["combos"][i]["probe"]}
    for p in by_id.values():
        assert (p["w"], p["h"]) == (W, H)
        # pílula n/N a 44 px do fundo
        assert p["pagerGap"] == pytest.approx(44, abs=1)
        # título no tamanho do estilo (sem fator de escala)
        assert p["titleFont"] == pytest.approx(st["title"], abs=0.01)
        assert p["bg"] == rgb(st["bg"])
        assert p["placeholders"] == 0  # exportando: sem placeholder listrado
        assert p["avatars"] == 1 and p["author"]  # avatar da identidade no círculo de 84 px
    # span de destaque com a cor de destaque (capa tem highlight "segredo")
    assert by_id["s1"]["hl"] and all(c == rgb(st["accent"]) for c in by_id["s1"]["hl"])
    mode = st["image"]
    if mode in ("half", "bottom", "card"):
        assert by_id["s1"]["imgBoxH"] == pytest.approx(_foto_h(mode, fmt), abs=1)
        assert by_id["s2"]["imgBoxH"] == pytest.approx(_foto_h(mode, fmt, 2), abs=1)  # limitada a 72 %
    if mode == "full":
        assert by_id["s1"]["imgBoxH"] == pytest.approx(H, abs=1)
    if mode == "none":
        assert by_id["s1"]["imgCount"] == 0
    # sem asset: sem imagem e sem caixa de foto (o placeholder some na exportação)
    assert by_id["s3"]["imgCount"] == 0 and by_id["s3"]["photoBoxes"] == 0


@slow
def test_look_e_identidade(probes):
    look, alto = (r["probe"] for r in probes["look"])
    for p in look:
        assert p["bg"] == "rgb(0, 0, 0)"
        assert p["titleFont"] == pytest.approx(100, abs=0.01)
        assert p["avatars"] == 0 and not p["author"]  # showAuthor: false
    p = {x["id"]: x for x in alto}
    assert p["s1"]["imgBoxH"] == pytest.approx(_foto_h("half", "9:16"), abs=1)  # 42 % em 9:16
    assert p["s1"]["h"] == 1920


@slow
def test_xss_vira_texto(probes):
    p = {x["id"]: x for x in probes["xss"]["probe"]}
    assert "<img src=x onerror=window.__pwn=1>" in p["s1"]["text"]  # aparece como texto
    assert p["s1"]["allImgs"] == 0 and p["s2"]["allImgs"] == 0  # nenhum <img> criado
    assert "</script><script>window.__pwn=2</script>" in p["s2"]["text"]
    assert "<!-- c -->" in p["s2"]["text"]
    assert p["s1"]["bTags"] == 0 and p["s2"]["bTags"] == 0
    assert "<b>Maria</b>" in p["s1"]["text"]
    assert all(x["pwn"] is None for x in p.values())  # nada executou
    assert p["s3"]["allImgs"] == 0  # asset não resolvido: sem imagem, sem requisição


@slow
def test_csp_bloqueia_imagem_externa(probes):
    assert (probes["csp"]["probe"] or {}).get("violated", "").startswith("img-src")


@slow
def test_render_slides_e_one(ego):
    doc = make_doc("editorial", "1:1")
    got = render.render_slides(doc, resolver, fmt="png")
    assert [sid for sid, _ in got] == ["s1", "s2", "s3", "s4"]
    assert all(render._png_size(b) == (1080, 1080) for _, b in got)
    one = render.render_one(doc, resolver, "s3", fmt="jpg", fmt_ratio="9:16")
    assert render._jpeg_size(one) == (1080, 1920)
    assert render._png_size(render.render_one(doc, resolver, "s1")) == (1080, 1080)  # padrão: PNG
    with pytest.raises(render.RenderError):
        render.render_one(doc, resolver, "nao-existe")


@slow
def test_exportacoes_simultaneas_enfileiram(ego):
    doc = make_doc("moderno", "4:5")
    out, errs = [], []

    def work():
        try:
            out.append(render.render_slides(doc, resolver, fmt="jpg"))
        except Exception as e:  # pragma: no cover
            errs.append(e)
    ts = [threading.Thread(target=work) for _ in range(3)]
    [t.start() for t in ts]
    [t.join(120) for t in ts]
    assert not errs and len(out) == 3
    assert all([sid for sid, _ in o] == ["s1", "s2", "s3", "s4"] for o in out)


@slow
def test_export_zip(ego):
    doc = make_doc("viral", "4:5", title="Café Ótimo: 2026!")
    path = render.export_zip(doc, resolver)  # padrão: PNG + legenda.txt
    try:
        slug = slugify(doc["title"])
        assert slug == "cafe-otimo-2026"
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            assert names == [f"{slug}-0{n}.png" for n in range(1, 5)] + ["legenda.txt"]  # em ordem
            for n in names[:-1]:
                assert render._png_size(z.read(n)) == (1080, 1350)
            assert z.read("legenda.txt").decode("utf-8") == "Leia mais todo dia.\n\n#leitura #hábitos\n"
    finally:
        Path(path).unlink(missing_ok=True)
    assert not Path(path).exists()
    # JPEG continua aceito
    path = render.export_zip(doc, resolver, fmt="jpg", fmt_ratio="1:1")
    try:
        with zipfile.ZipFile(path) as z:
            assert z.namelist()[0] == f"{slug}-01.jpg" and "legenda.txt" in z.namelist()
            assert render._jpeg_size(z.read(z.namelist()[0])) == (1080, 1080)
    finally:
        Path(path).unlink(missing_ok=True)


@slow
def test_export_pdf(ego):
    doc = make_doc("storytelling", "4:5")
    pdf = render.export_pdf(doc, resolver)
    rd = _check_pdf(pdf, 4, (1080, 1350))
    assert rd.metadata.title == "Como ler mais"
    pdf = render.export_pdf(doc, resolver, fmt_ratio="9:16")
    _check_pdf(pdf, 4, (1080, 1920))


def test_zzz_nenhum_taskspace_sobrando(ego):
    """Último teste do arquivo: nenhum TaskSpace de exportação ficou aberto no Ego Browser."""
    exe = shutil.which("ego-browser")
    p = subprocess.run([exe, "nodejs", "-e", "console.log('SPACES=' + JSON.stringify(await listTaskSpaces()));"],
                       capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    both = p.stdout + p.stderr
    spaces = json.loads(both.split("SPACES=", 1)[1].splitlines()[0])
    assert [s for s in spaces if str(s.get("name", "")).startswith("carousel-export-")] == []
