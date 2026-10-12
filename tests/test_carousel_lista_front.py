"""Tela "Meus carrosséis" (v2, bloco D): análise estática + funções puras em Node. Sem navegador, sem rede."""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "carousel-lista.js")
_NODE = shutil.which("node") is not None


def _ler(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _codigo():
    f = _ler("static/carousel-lista.js")
    f = re.sub(r"/\*.*?\*/", "", f, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", f)


# ── análise estática ─────────────────────────────────────────────────────────
def test_registra_a_tela_lista_com_unmount_e_refresh():
    c = _codigo()
    assert re.search(r"CarCore\.register\(\s*'lista'\s*,\s*\{[^}]*mount[^}]*unmount[^}]*refresh", c)


@pytest.mark.parametrize("nome", [
    "normalizeText", "cardTitle", "filterCarousels", "sortCarousels", "countLabel", "statusInfo",
    "hasBusy", "styleLabel", "cardMeta", "thumbSlide", "thumbWidth", "aiOk", "aiMissing",
    "missingMessage", "cfgDot", "roleOf", "mount", "unmount", "refresh", "openMenu", "closeMenu",
    "onMenuKey", "doDuplicate", "doGuest", "doZip", "doDelete", "undoDelete", "load", "schedulePoll",
    "skeleton", "errorBox", "emptyBox", "noResultsBox", "renderConfig",
])
def test_funcao_existe(nome):
    assert re.search(rf"function {nome}\(", _codigo()), nome


def test_sem_innerhtml_nem_outerhtml():
    c = _codigo()
    for proibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert proibido not in c, proibido


def test_roles_e_aria():
    c = _codigo()
    assert "setAttribute('role', 'search')" in c
    assert "setAttribute('role', 'menu')" in c
    assert "setAttribute('role', 'menuitem')" in c
    assert "setAttribute('role', 'list')" in c and "setAttribute('role', 'listitem')" in c
    assert "'aria-haspopup', 'menu'" in c
    assert "'aria-expanded'" in c
    assert "'aria-label', 'Mais ações para '" in c
    assert "'aria-label', 'Buscar carrosséis'" in c
    assert "setAttribute('aria-live', 'polite')" in c       # contador
    assert "setAttribute('role', 'alert')" in c             # erro
    assert "setAttribute('role', 'status')" in c            # carregando / sem resultado / faixa
    assert "'aria-busy'" in c


def test_textos_do_handoff():
    c = _codigo()
    for t in ("Criar · Carrosséis", "Meus carrosséis", "Configurar IA", "Novo carrossel", "Buscar pelo título…",
              "Mais recentes", "Mais antigos", "Título A–Z", "Criar novo carrossel",
              "De um link, vídeo, áudio, texto ou fotos", "Abrir no editor", "Duplicar",
              "Ver como visitante", "Baixar .zip", "Excluir", "Desfazer", "Limpar busca",
              "Confira a grafia ou busque por outra palavra do título.", "Link ativo", "Equipe",
              "Configurar agora", "ainda não foi ativada pelo administrador",
              "Você ainda não tem carrosséis. Crie o primeiro a partir de um link, vídeo, áudio, texto ou fotos.",
              "Tentar de novo", "Gerando imagens", "Criando"):
        assert t in c, t


def test_teclado_do_menu():
    c = _codigo()
    for tecla in ("ArrowDown", "ArrowUp", "Home", "End", "Escape", "Tab"):
        assert f"'{tecla}'" in c, tecla
    assert "closeMenu(true)" in c                    # Esc devolve o foco ao botão ⋯
    assert "pointerdown" in c                        # clique fora fecha


def test_acoes_usam_a_api_do_contrato():
    c = _codigo()
    assert "method: 'DELETE'" in c
    assert "'/restore', { method: 'POST' }" in c
    assert "'/duplicate', { method: 'POST' }" in c
    assert "'/share', { method: 'POST', json: { enabled: true } }" in c
    assert "/export?fmt=zip" in c and "carDownload(" in c
    assert "switchCarouselView('share', { token:" in c
    assert "carConfirm(" in c
    assert "duration: 5000" in c and "label: 'Desfazer'" in c   # desfazer ~5 s
    assert "location.href = '/admin/ia'" in c


def test_ordem_lembrada_com_try_catch():
    c = _codigo()
    assert "localStorage.getItem(SORT_KEY)" in c and "localStorage.setItem(SORT_KEY" in c
    get = re.search(r"function readSort\(\).*?\n  \}", c, re.S).group(0)
    assert "try {" in get and "catch" in get


def test_polling_3s_para_ao_sair_e_com_aba_oculta():
    c = _codigo()
    assert "POLL_MS = 3000" in c
    assert "document.hidden" in c and "visibilitychange" in c
    unm = re.search(r"function unmount\(\).*?\n  \}", c, re.S).group(0)
    assert "clearPoll()" in unm and "abort()" in unm and "removeEventListener('visibilitychange'" in unm


def test_miniatura_usa_api_publica_do_slide():
    c = _codigo()
    assert ".mountScaled(" in c
    assert "carAssetUrl(item.id, name)" in c
    assert "thumb_asset" in c
    assert "identity: item.identity" in c and "look: item.look" in c


def test_navegacao():
    c = _codigo()
    assert "switchCarouselView('criar')" in c
    assert "switchCarouselView('editor', { id: id })" in c


def test_nao_redefine_globais_do_nucleo():
    c = _codigo()
    assert not re.search(r"function (carApi|carEsc|carToast|carRelDate|carAssetUrl|switchCarouselView|carModal|carConfirm)\(", c)


def test_css_da_lista():
    css = _ler("static/car-lista.css")
    assert re.search(r"\.cvl-grid\s*\{[^}]*repeat\(auto-fill, minmax\(232px, 1fr\)\);\s*gap: 18px", css)
    assert re.search(r"\.cvl-thumb\s*\{[^}]*height: 290px[^}]*var\(--cv-stage\)", css)
    assert "-webkit-line-clamp: 2" in css
    assert "1.5px dashed" in css
    assert "prefers-reduced-motion" in css
    assert "@media (max-width: 720px)" in css
    # cores só por token (exceto sombras rgba)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)


# ── Node: sintaxe e funções puras ────────────────────────────────────────────
@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_node_check():
    r = subprocess.run(["node", "--check", _JS], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_funcoes_puras_em_node():
    js = r"""
const L = require(process.argv[1]);
const it = (id, title, up, status) => ({ id, title, updated_at: up, status });
const lista = [
  it('a', 'Ação rápida', 300), it('b', 'banana', 100, 'criando'), it('c', 'Zebra', 200, 'erro'),
  it('d', '', 200), it('e', 'Carrossel 10', 50, 'gerando_imagens'), it('f', 'Carrossel 2', 50),
];
const ids = (xs) => xs.map(x => x.id).join('');
const cfg = { labels: { styles: { editorial: 'Editorial' } } };
const out = {
  norm: L.normalizeText('  AÇÃO  '),
  f1: ids(L.filterCarousels(lista, 'acao')), f2: ids(L.filterCarousels(lista, 'ZEB')),
  f3: ids(L.filterCarousels(lista, '')), f4: ids(L.filterCarousels(lista, 'carrossel 10')),
  f5: ids(L.filterCarousels(lista, 'nada')), f6: ids(L.filterCarousels(null, 'x')),
  recent: ids(L.sortCarousels(lista, 'recent')), oldest: ids(L.sortCarousels(lista, 'oldest')),
  title: ids(L.sortCarousels(lista, 'title')), imutavel: ids(lista),
  c0: L.countLabel(0, 0), c1: L.countLabel(1, 1), c4: L.countLabel(4, 4),
  c1de4: L.countLabel(1, 4, true), c4de4: L.countLabel(4, 4, true),
  s1: L.statusInfo('criando'), s2: L.statusInfo('gerando_imagens'), s3: L.statusInfo('erro'), s4: L.statusInfo('pronto'),
  busy1: L.hasBusy(lista), busy2: L.hasBusy([it('x', 'x', 1, 'pronto')]), busy3: L.hasBusy(undefined),
  t0: L.cardTitle({ title: '   ' }), t1: L.cardTitle({ title: ' Olá ' }), t2: L.cardTitle(null),
  meta: L.cardMeta({ slide_count: 7, style: 'editorial', updated_at: 1 }, cfg, () => 'Hoje, 13:26'),
  meta1: L.cardMeta({ slide_count: 1, style: 'storytelling' }, null, () => ''),
  th0: L.thumbSlide({ first_slide: null }),
  th1: L.thumbSlide({ first_slide: { title: 'T' }, thumb_asset: 'ai-1.png' }),
  th2: L.thumbSlide({ first_slide: { title: 'T', image: 'up-1.png' }, thumb_asset: 'ai-1.png' }),
  w45: L.thumbWidth('4:5'), w11: L.thumbWidth('1:1'), w916: L.thumbWidth('9:16'), wx: L.thumbWidth('x'),
  okSem: L.aiMissing({}), okNull: L.aiMissing(null),
  falta: L.aiMissing({ ai_status: { text: { ok: true }, image: { ok: false }, transcribe: { ok: false } } }),
  msgAdm: L.missingMessage(['image', 'transcribe'], true),
  msgEq: L.missingMessage(['image'], false), msgNada: L.missingMessage([], true),
  dotOk: L.cfgDot([]), dotWarn: L.cfgDot(['image']),
  r1: L.roleOf({ role: 'admin' }, 'public'), r2: L.roleOf({}, 'admin'), r3: L.roleOf(null, undefined),
  poll: L.POLL_MS,
};
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", js, _JS], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert o["norm"] == "acao"
    assert o["f1"] == "a" and o["f2"] == "c" and o["f3"] == "abcdef" and o["f4"] == "e"
    assert o["f5"] == "" and o["f6"] == ""
    assert o["recent"] == "acdbef"
    assert o["oldest"] == "efbcda"
    assert o["title"].startswith("a") and o["title"].index("f") < o["title"].index("e")
    assert o["imutavel"] == "abcdef"
    assert (o["c0"], o["c1"], o["c4"]) == ("0 carrosséis", "1 carrossel", "4 carrosséis")
    assert (o["c1de4"], o["c4de4"]) == ("1 de 4 carrosséis", "4 de 4 carrosséis")
    assert o["s1"] == {"label": "Criando", "kind": "busy", "busy": True}
    assert o["s2"]["label"] == "Gerando imagens" and o["s2"]["busy"] is True
    assert o["s3"] == {"label": "Erro", "kind": "error", "busy": False}
    assert o["s4"] is None
    assert o["busy1"] is True and o["busy2"] is False and o["busy3"] is False
    assert (o["t0"], o["t1"], o["t2"]) == ("Sem título", "Olá", "Sem título")
    assert o["meta"] == "7 slides · Editorial · Hoje, 13:26"
    assert o["meta1"] == "1 slide · Story"
    assert o["th0"] is None
    assert o["th1"]["image"] == "ai-1.png" and o["th2"]["image"] == "up-1.png"
    assert (o["w45"], o["w11"], o["w916"], o["wx"]) == (196, 196, 145, 196)
    assert o["okSem"] == [] and o["okNull"] == []
    assert o["falta"] == ["image", "transcribe"]
    assert o["msgAdm"] == "Falta configurar a API de imagens e transcrição. Até lá, essa parte da geração fica indisponível."
    assert o["msgEq"] == "A geração de imagens ainda não foi ativada pelo administrador."
    assert o["msgNada"] == ""
    assert o["dotOk"]["kind"] == "ok" and o["dotWarn"]["kind"] == "warn"
    assert (o["r1"], o["r2"], o["r3"]) == ("admin", "admin", "public")
    assert o["poll"] == 3000
