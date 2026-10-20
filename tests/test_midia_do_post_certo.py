"""Regressão: links diferentes do Instagram (posts /p/ só de foto) viravam O MESMO
vídeo na Biblioteca.

Causa: quando o yt-dlp não entregava arquivo, o plano B do navegador
(intercept.resolve_media) pegava o PRIMEIRO <video>/"video_versions" que
aparecesse na página — em qualquer resposta interceptada ou no HTML inteiro —
sem conferir de que post era. A página de um post carrega vídeos de OUTROS
posts (sugeridos, "mais posts", reels pré-carregados), então post só de foto
saía com o vídeo de outro post, e o pipeline salvava esse vídeo com o autor
certo (vindo do .info.json) e a transcrição errada.

O navegador é simulado rodando a função da página (o trecho real do
RESOLVE_TEMPLATE) no Node com um DOM falso. Sem rede.
"""
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import types

import pytest

_ROOT = os.path.join(os.path.dirname(__file__), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from social import downloader, intercept, medialink  # noqa: E402

_NODE = shutil.which("node")
precisa_node = pytest.mark.skipif(not _NODE, reason="node ausente")

CDN = "https://scontent-gru2-1.cdninstagram.com/v/t51"
FOTO = "DeNTsGJvrW2"          # post só de foto (um dos afetados)
REEL = "DeLPF08NYbq"          # reel normal
OUTRO = "Dd09mYUxk8u"         # outro post cujo vídeo aparece na página
VIDEO_DO_OUTRO = f"{CDN}/outro-post.mp4?oe=1"
VIDEO_DO_REEL = f"{CDN}/reel-certo-1080.mp4?oe=1"
FOTO_DO_POST = f"{CDN}/foto-certa.jpg?oe=1"

FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096
FAKE_JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 4096


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setattr(intercept, "DATA_DIR", str(tmp_path / "social-data"))
    os.makedirs(tmp_path / "social-data", exist_ok=True)
    monkeypatch.setattr(intercept, "ego_available", lambda: True)
    monkeypatch.setattr("time.sleep", lambda s: None)


# ── páginas simuladas ──────────────────────────────────────────────────────
def _sugerido():
    """Reel de OUTRO autor que a página do post carrega junto (sugestões)."""
    return {"code": OUTRO, "media_type": 2, "user": {"username": "outra.conta"},
            "video_versions": [{"url": VIDEO_DO_OUTRO, "width": 720, "height": 1280}],
            "image_versions2": {"candidates": [{"url": f"{CDN}/capa-outro.jpg",
                                                "width": 720, "height": 1280}]}}


def pagina_post_so_de_foto():
    post = {"code": FOTO, "media_type": 8, "user": {"username": "alfredosoares"},
            "carousel_media": [
                {"media_type": 1, "image_versions2": {"candidates": [
                    {"url": f"{CDN}/foto-certa-pequena.jpg", "width": 320, "height": 400},
                    {"url": FOTO_DO_POST, "width": 1080, "height": 1350}]}},
                {"media_type": 1, "image_versions2": {"candidates": [
                    {"url": f"{CDN}/foto-2.jpg", "width": 1080, "height": 1350}]}}]}
    sugeridos = {"data": {"xdt_api__v1__discover__chaining": {"items": [_sugerido()]}}}
    return {
        "url": f"https://www.instagram.com/p/{FOTO}/",
        "title": "Instagram",
        # o reel sugerido chega por XHR (tem 'video_versions', o hook guarda)
        "captured": [json.dumps(sugeridos)],
        # o próprio post vem embutido no HTML
        "scripts": [json.dumps({"require": [["X", {"items": [post]}]]})],
        "html": "<html>" + json.dumps(sugeridos) + "</html>",
        "video_el": "https://scontent.cdninstagram.com/v/autoplay-sugerido.mp4",
        "meta": {"og:url": f"https://www.instagram.com/p/{FOTO}/"},
    }


def pagina_reel():
    reel = {"code": REEL, "media_type": 2, "user": {"username": "autor.reel"},
            "video_versions": [
                {"url": f"{CDN}/reel-certo-480.mp4", "width": 480, "height": 854},
                {"url": VIDEO_DO_REEL, "width": 1080, "height": 1920}]}
    sugeridos = {"items": [_sugerido()]}
    return {
        "url": f"https://www.instagram.com/reel/{REEL}/",
        "title": "Instagram",
        # o sugerido chega ANTES: a versão antiga pegava ele
        "captured": [json.dumps(sugeridos), json.dumps({"items": [reel]})],
        "scripts": [], "html": "<html></html>", "video_el": None,
        "meta": {"og:url": f"https://www.instagram.com/reel/{REEL}/"},
    }


def pagina_sem_o_post():
    """Página sem nenhum dado do post pedido (login/rate limit): só sugestões."""
    sugeridos = {"items": [_sugerido()]}
    return {"url": f"https://www.instagram.com/p/{FOTO}/", "title": "Instagram",
            "captured": [json.dumps(sugeridos)], "scripts": [],
            "html": "<html>" + json.dumps(sugeridos) + "</html>",
            "video_el": "https://scontent.cdninstagram.com/v/autoplay-sugerido.mp4",
            "meta": {}}


_NODE_PROG = r"""
const fs = require('fs');
const P = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const SCRIPT = fs.readFileSync(process.argv[3], 'utf8');
globalThis.window = { __igsB: P.captured };
globalThis.location = { href: P.url };
globalThis.document = {
  title: P.title,
  documentElement: { innerHTML: P.html },
  querySelector(sel) {
    const m = sel.match(/^meta\[property="([^"]+)"\]$/);
    if (m) return (P.meta && P.meta[m[1]]) ? { content: P.meta[m[1]] } : null;
    if (sel.indexOf('video') === 0) return P.video_el ? { src: P.video_el, getAttribute: () => P.video_el } : null;
    return null;
  },
  querySelectorAll(sel) {
    if (sel === 'script[type="application/json"]') return P.scripts.map(t => ({ textContent: t }));
    return [];
  },
};
const js = async (src) => (0, eval)(src);
(async () => {
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  const found = await new AsyncFunction('js', SCRIPT + '\nreturn found;')(js);
  process.stdout.write(JSON.stringify(found));
})().catch(e => { console.error(e); process.exit(1) });
"""


def rodar_pagina(script, pagina, tmp_path):
    """Executa o trecho de página do script REAL (o que o ego rodaria) no Node."""
    linhas = [ln for ln in script.splitlines() if re.match(r"^const (SHORTCODE|TARGET_URL)\b", ln)]
    ini = script.index("const found = await js(")
    fim = script.index("\nconst fs", ini)
    trecho = "\n".join(linhas) + "\n" + script[ini:fim]
    (tmp_path / "pagina.json").write_text(json.dumps(pagina))
    (tmp_path / "trecho.js").write_text(trecho)
    (tmp_path / "prog.js").write_text(_NODE_PROG)
    out = subprocess.run([_NODE, str(tmp_path / "prog.js"), str(tmp_path / "pagina.json"),
                          str(tmp_path / "trecho.js")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def ego_falso(pagina, tmp_path, scripts=None):
    """Substitui intercept._run_ego: roda a página no Node e grava OUT_FILE como o ego."""
    def _run(script, on_progress=None, timeout=1800):
        if scripts is not None:
            scripts.append(script)
        out_file = json.loads(re.search(r"^const OUT_FILE\s*=\s*(.+)$", script, re.M).group(1))
        found = rodar_pagina(script, pagina, tmp_path)
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(found, f)
        return "RESOLVED"
    return _run


# ── 1. o navegador só aceita mídia do post pedido ─────────────────────────
@precisa_node
def test_post_so_de_foto_nao_recebe_video_de_outro_post(monkeypatch, tmp_path):
    monkeypatch.setattr(intercept, "_run_ego", ego_falso(pagina_post_so_de_foto(), tmp_path))
    found = intercept.resolve_media(f"https://www.instagram.com/p/{FOTO}/")
    assert found.get("video") is None, "vídeo de outro post entrou no post só de foto"
    assert found["image"] == FOTO_DO_POST
    assert found["code"] == FOTO


@precisa_node
def test_reel_pega_o_proprio_video_mesmo_com_sugerido_antes(monkeypatch, tmp_path):
    monkeypatch.setattr(intercept, "_run_ego", ego_falso(pagina_reel(), tmp_path))
    found = intercept.resolve_media(f"https://www.instagram.com/reel/{REEL}/")
    assert found["video"] == VIDEO_DO_REEL        # o do reel, na maior resolução
    assert found["code"] == REEL


@precisa_node
def test_pagina_sem_o_post_nao_devolve_midia_nenhuma(monkeypatch, tmp_path):
    monkeypatch.setattr(intercept, "_run_ego", ego_falso(pagina_sem_o_post(), tmp_path))
    with pytest.raises(RuntimeError, match="deste post"):
        intercept.resolve_media(f"https://www.instagram.com/p/{FOTO}/")


@precisa_node
def test_link_com_autor_no_meio_tambem_e_amarrado(monkeypatch, tmp_path):
    monkeypatch.setattr(intercept, "_run_ego", ego_falso(pagina_reel(), tmp_path))
    found = intercept.resolve_media(f"https://www.instagram.com/autor.reel/reel/{REEL}/?igsh=x")
    assert found["video"] == VIDEO_DO_REEL


def test_resultado_sem_prova_de_origem_e_descartado(monkeypatch, tmp_path):
    """Defesa em profundidade no Python: mesmo que a página devolva um vídeo,
    sem `code` igual ao do link ele não sai de resolve_media."""
    def _run(script, on_progress=None, timeout=1800):
        out_file = json.loads(re.search(r"^const OUT_FILE\s*=\s*(.+)$", script, re.M).group(1))
        with open(out_file, "w") as f:
            json.dump({"video": VIDEO_DO_OUTRO, "image": None, "title": "x"}, f)
    monkeypatch.setattr(intercept, "_run_ego", _run)
    with pytest.raises(RuntimeError):
        intercept.resolve_media(f"https://www.instagram.com/p/{FOTO}/")


def test_cada_resolucao_usa_um_arquivo_temporario_proprio(monkeypatch, tmp_path):
    """Com o nome só pelo pid, dois downloads em paralelo liam o resultado um do outro."""
    vistos = []

    def _run(script, on_progress=None, timeout=1800):
        out_file = json.loads(re.search(r"^const OUT_FILE\s*=\s*(.+)$", script, re.M).group(1))
        vistos.append(out_file)
        with open(out_file, "w") as f:
            json.dump({"video": "https://video.xx.fbcdn.net/v/a.mp4", "image": None}, f)
    monkeypatch.setattr(intercept, "_run_ego", _run)
    intercept.resolve_media("https://www.facebook.com/watch/?v=1")
    intercept.resolve_media("https://www.facebook.com/watch/?v=2")
    assert len(set(vistos)) == 2
    assert not os.listdir(intercept.DATA_DIR)       # nada fica para trás


@precisa_node
def test_fora_do_instagram_o_comportamento_e_o_de_antes(monkeypatch, tmp_path):
    """Facebook continua achando o vídeo pelo padrão no HTML (sem shortcode)."""
    pagina = {"url": "https://www.facebook.com/watch/?v=1", "title": "fb", "captured": [],
              "scripts": [], "video_el": None, "meta": {},
              "html": '<script>{"playable_url_quality_hd":"https:\\/\\/video.xx.fbcdn.net\\/v\\/hd.mp4"}</script>'}
    monkeypatch.setattr(intercept, "_run_ego", ego_falso(pagina, tmp_path))
    found = intercept.resolve_media("https://www.facebook.com/watch/?v=1")
    assert found["video"] == "https://video.xx.fbcdn.net/v/hd.mp4"


# ── 2. ponta a ponta: adaptador do app + pipeline da Biblioteca ───────────
class _FakeYDL:
    """yt-dlp simulado. `info=None` = a extração falhou (o caso que caía no navegador)."""
    def __init__(self, info, arquivo=None):
        self.info, self.arquivo = info, arquivo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        if self.arquivo:
            with open(self.arquivo, "wb") as f:
                f.write(FAKE_MP4)
        return self.info


def _download_media_falso(url, filepath, timeout=60):
    with open(filepath, "wb") as f:
        f.write(FAKE_MP4 if filepath.lower().endswith(".mp4") else FAKE_JPG)
    return os.path.getsize(filepath)


@pytest.fixture
def wa():
    sys.modules.setdefault("whisper", types.ModuleType("whisper"))
    spec = importlib.util.spec_from_file_location(
        "wa_midia_do_post_certo", os.path.join(_ROOT, "whisper-app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not mod.SOCIAL_MULTI_OK:
        pytest.skip("download de redes sociais indisponível nesta instalação")
    return mod


@pytest.fixture
def biblioteca(tmp_path):
    from videos import db, repo
    db.set_base_dir(tmp_path / "videos")
    repo.seed_categories()
    yield repo
    db.set_base_dir(None)


class _Job:
    def sub(self, s, pct=None):
        pass


def _ligar(wa, monkeypatch):
    import videos
    antes = dict(videos._deps)
    videos.configure(download=wa._videos_download, validate_url=lambda u: u, download_sem=None)
    monkeypatch.setattr(downloader, "download_media", _download_media_falso)
    return antes


@precisa_node
def test_pipeline_recusa_post_so_de_foto_em_vez_de_salvar_video_alheio(
        wa, biblioteca, monkeypatch, tmp_path):
    import videos
    from videos import pipeline
    url = f"https://www.instagram.com/p/{FOTO}/"
    antes = _ligar(wa, monkeypatch)
    try:
        monkeypatch.setattr(medialink, "_ydl", lambda opts, cb=None: _FakeYDL(None))
        monkeypatch.setattr(intercept, "_run_ego", ego_falso(pagina_post_so_de_foto(), tmp_path))
        vid = biblioteca.create_processing("admin", url)
        with pytest.raises(pipeline.PipelineError, match="só de foto"):
            pipeline._download(vid, url, _Job())
        assert not biblioteca.get_video(vid).get("video_file")
    finally:
        videos._deps.clear()
        videos._deps.update(antes)


@precisa_node
def test_pipeline_reel_pelo_navegador_continua_salvando_o_video(
        wa, biblioteca, monkeypatch, tmp_path):
    import videos
    from videos import pipeline
    url = f"https://www.instagram.com/reel/{REEL}/"
    antes = _ligar(wa, monkeypatch)
    pedidos = []
    real = _download_media_falso

    def _dm(u, filepath, timeout=60):
        pedidos.append(u)
        return real(u, filepath, timeout)
    try:
        monkeypatch.setattr(downloader, "download_media", _dm)
        monkeypatch.setattr(medialink, "_ydl", lambda opts, cb=None: _FakeYDL(None))
        monkeypatch.setattr(intercept, "_run_ego", ego_falso(pagina_reel(), tmp_path))
        vid = biblioteca.create_processing("admin", url)
        res = pipeline._download(vid, url, _Job())
        assert os.path.isfile(res["path"]) and res["path"].endswith(".mp4")
        assert pedidos == [VIDEO_DO_REEL]
    finally:
        videos._deps.clear()
        videos._deps.update(antes)


# ── 3. caminho do yt-dlp: o arquivo tem que ser do shortcode pedido ───────
def _info(media_id, arquivo):
    return {"id": media_id, "title": "Video by x", "extractor_key": "Instagram",
            "description": "legenda", "channel": "x",
            "requested_downloads": [{"filepath": arquivo}]}


def test_ytdlp_com_id_do_proprio_post_segue_normal(monkeypatch, tmp_path):
    dest = tmp_path / "d"
    dest.mkdir()
    arq = str(dest / f"0_Instagram_{REEL}.mp4")
    monkeypatch.setattr(medialink, "_ydl",
                        lambda opts, cb=None: _FakeYDL(_info(REEL, arq), arq))
    res = medialink.download_all(f"https://www.instagram.com/reel/{REEL}/", dest=str(dest))
    assert res["files"] == [arq] and res["via"] == "yt-dlp"


def test_ytdlp_com_id_de_outro_post_e_descartado(monkeypatch, tmp_path):
    dest = tmp_path / "d"
    dest.mkdir()
    arq = str(dest / f"0_Instagram_{OUTRO}.mp4")
    monkeypatch.setattr(medialink, "_ydl",
                        lambda opts, cb=None: _FakeYDL(_info(OUTRO, arq), arq))

    def _sem_navegador(url, dest, on_progress=None):
        raise RuntimeError("nenhuma mídia deste post")
    monkeypatch.setattr(medialink, "_download_via_browser", _sem_navegador)
    with pytest.raises(RuntimeError, match="deste post"):
        medialink.download_all(f"https://www.instagram.com/p/{FOTO}/", dest=str(dest))


@pytest.mark.parametrize("code,media_id,igual", [
    (FOTO, FOTO, True),
    (FOTO, OUTRO, False),
    (FOTO, None, True),                        # sem id: não há o que comparar
    (FOTO + "A" * 28, FOTO, True),             # shortcode longo de post privado
])
def test_comparacao_de_shortcode(code, media_id, igual):
    url = f"https://www.instagram.com/p/{code}/"
    assert medialink._mesmo_post_instagram(url, media_id) is igual


def test_fora_do_instagram_nao_compara():
    assert medialink._mesmo_post_instagram("https://www.tiktok.com/@a/video/1", "999")
