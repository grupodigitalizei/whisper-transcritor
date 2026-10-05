"""Tela "Meus carrosséis" (E2): análise estática + funções puras em Node. Sem navegador, sem rede."""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "carousel-lista.js")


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
    "hasBusy", "validateTitle", "thumbSlide", "fitScale", "mount", "unmount", "refresh",
    "openMenu", "closeMenu", "onMenuKey", "doRename", "doDuplicate", "doDelete", "load",
    "schedulePoll", "skeleton", "errorBox", "emptyBox", "noResultsBox",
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
    assert "'aria-haspopup', 'menu'" in c
    assert "'aria-expanded'" in c
    assert "'aria-label', 'Mais ações para '" in c
    assert "setAttribute('role', 'alert')" in c      # estado de erro
    assert "setAttribute('role', 'status')" in c     # carregando
    assert "'aria-busy'" in c


def test_textos_obrigatorios():
    c = _codigo()
    for t in ("Meus carrosséis", "Novo carrossel", "Buscar pelo título…", "Mais recentes",
              "Mais antigos", "Título A–Z", "Criar novo carrossel", "Reel, áudio, texto ou fotos",
              "Renomear", "Duplicar", "Excluir", "Tentar de novo", "Gerando imagens", "Criando"):
        assert t in c, t


def test_teclado_do_menu():
    c = _codigo()
    for tecla in ("ArrowDown", "ArrowUp", "Home", "End", "Escape", "Tab"):
        assert f"'{tecla}'" in c, tecla
    assert "closeMenu(true)" in c                    # Esc devolve o foco ao botão ⋮


def test_exclusao_usa_dialogo_do_app_e_rename_usa_version():
    c = _codigo()
    assert "showConfirm(" in c and "danger: true" in c
    assert "method: 'DELETE'" in c and "method: 'POST'" in c and "method: 'PUT'" in c
    assert re.search(r"json:\s*\{\s*version:\s*doc\.version,\s*title:", c)
    assert "/duplicate" in c


def test_polling_3s_para_ao_sair_e_com_aba_oculta():
    c = _codigo()
    assert "POLL_MS = 3000" in c
    assert "document.hidden" in c and "visibilitychange" in c
    unm = re.search(r"function unmount\(\).*?\n  \}", c, re.S).group(0)
    assert "clearPoll()" in unm and "abort()" in unm and "removeEventListener('visibilitychange'" in unm


def test_miniatura_usa_mountscaled_e_asset():
    c = _codigo()
    assert "CarouselSlide.mountScaled(" in c
    assert "carAssetUrl(item.id, name)" in c
    assert "thumb_asset" in c


def test_navegacao():
    c = _codigo()
    assert "switchCarouselView('criar')" in c
    assert "switchCarouselView('editor', { id: id })" in c


def test_nao_toca_nos_arquivos_dos_outros_modulos():
    # a lista não pode redefinir globais do núcleo
    c = _codigo()
    assert not re.search(r"function (carApi|carEsc|carToast|carRelDate|carAssetUrl|switchCarouselView)\(", c)


def test_css_da_lista_no_final_do_arquivo_com_marcador():
    css = _ler("static/carousel.css")
    assert "/* ═══ LISTA ═══ */" in css
    lista = css[css.index("/* ═══ LISTA ═══ */"):]
    for cls in (".car-menu", ".car-menu-item", ".car-card-menu-btn", ".car-skel", ".car-thumb-fallback"):
        assert cls in lista, cls
    assert "prefers-reduced-motion" in lista
    # alvos de 44px
    assert re.search(r"\.car-card-menu-btn\s*\{[^}]*width: 44px; height: 44px", lista)
    assert re.search(r"\.car-menu-item\s*\{[^}]*min-height: 44px", lista)
    # nenhuma cor literal nova: só tokens
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", lista)


# ── Node: sintaxe e funções puras ────────────────────────────────────────────
@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
def test_node_check():
    r = subprocess.run(["node", "--check", _JS], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
def test_funcoes_puras_em_node():
    js = r"""
const L = require(process.argv[1]);
const it = (id, title, up, status) => ({ id, title, updated_at: up, status });
const lista = [
  it('a', 'Ação rápida', 300), it('b', 'banana', 100, 'criando'), it('c', 'Zebra', 200, 'erro'),
  it('d', '', 200), it('e', 'Carrossel 10', 50, 'gerando_imagens'), it('f', 'Carrossel 2', 50),
];
const ids = (xs) => xs.map(x => x.id).join('');
const out = {
  norm: L.normalizeText('  AÇÃO  '),
  f1: ids(L.filterCarousels(lista, 'acao')),
  f2: ids(L.filterCarousels(lista, 'ZEB')),
  f3: ids(L.filterCarousels(lista, '')),
  f4: ids(L.filterCarousels(lista, 'carrossel 10')),
  f5: ids(L.filterCarousels(lista, 'nada')),
  f6: ids(L.filterCarousels(null, 'x')),
  recent: ids(L.sortCarousels(lista, 'recent')),
  oldest: ids(L.sortCarousels(lista, 'oldest')),
  title: ids(L.sortCarousels(lista, 'title')),
  imutavel: ids(lista),
  c0: L.countLabel(0, 0), c1: L.countLabel(1, 1), c5: L.countLabel(5, 5), c2de5: L.countLabel(2, 5),
  s1: L.statusInfo('criando'), s2: L.statusInfo('gerando_imagens'), s3: L.statusInfo('erro'), s4: L.statusInfo('pronto'),
  busy1: L.hasBusy(lista), busy2: L.hasBusy([it('x', 'x', 1, 'pronto')]), busy3: L.hasBusy(undefined),
  t0: L.cardTitle({ title: '   ' }), t1: L.cardTitle({ title: ' Olá ' }), t2: L.cardTitle(null),
  v0: L.validateTitle('  '), v1: L.validateTitle('ok'), v2: L.validateTitle('x'.repeat(201)),
  th0: L.thumbSlide({ first_slide: null }),
  th1: L.thumbSlide({ first_slide: { title: 'T' }, thumb_asset: 'ai-1.png' }),
  th2: L.thumbSlide({ first_slide: { title: 'T', image: 'up-1.png' }, thumb_asset: 'ai-1.png' }),
  fit1: L.fitScale(220, 275, 1080, 1350), fit2: L.fitScale(220, 275, 1080, 1920), fit3: L.fitScale(0, 10, 1, 1),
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
    # recent: updated_at desc, empate (c,d = 200 / e,f = 50) por id
    assert o["recent"] == "acdbef"
    assert o["oldest"] == "efbcda"
    # título A–Z sem acento/caixa, numérico (2 antes de 10), vazio vira "Sem título"
    assert o["title"].startswith("a") and o["title"].index("f") < o["title"].index("e")
    assert o["imutavel"] == "abcdef"
    assert (o["c0"], o["c1"], o["c5"], o["c2de5"]) == ("0 carrosséis", "1 carrossel", "5 carrosséis", "2 de 5 carrosséis")
    assert o["s1"] == {"label": "Criando", "kind": "busy", "busy": True}
    assert o["s2"]["label"] == "Gerando imagens" and o["s2"]["busy"] is True
    assert o["s3"] == {"label": "Erro", "kind": "error", "busy": False}
    assert o["s4"] is None
    assert o["busy1"] is True and o["busy2"] is False and o["busy3"] is False
    assert (o["t0"], o["t1"], o["t2"]) == ("Sem título", "Olá", "Sem título")
    assert o["v0"] and o["v1"] is None and o["v2"]
    assert o["th0"] is None
    assert o["th1"]["image"] == "ai-1.png" and o["th2"]["image"] == "up-1.png"
    assert o["fit1"] == pytest.approx(220 / 1080) and o["fit2"] == pytest.approx(275 / 1920) and o["fit3"] == 0
    assert o["poll"] == 3000
