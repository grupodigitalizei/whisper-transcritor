"""Editor do carrossel (E4): análise estática + testes Node das funções puras.

As funções puras (estado, commit/undo/redo, coalescência, mescla do servidor, payload do PUT,
offsets) saem por module.exports condicional de static/carousel-editor.js.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "carousel-editor.js")
_NODE = shutil.which("node")


def _ler(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _sem_comentarios(js):
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", js)


# ── estáticos ────────────────────────────────────────────────────────────────
def test_registra_modulo_editor_com_contrato():
    js = _ler("static/carousel-editor.js")
    assert re.search(r"CarCore\.register\('editor',\s*\{\s*mount:\s*mount,\s*unmount:\s*unmount,\s*canLeave:\s*canLeave", js)


def test_sem_innerhtml_nem_html_cru():
    js = _sem_comentarios(_ler("static/carousel-editor.js"))
    for proibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert proibido not in js, proibido


def test_api_do_e5_completa():
    js = _ler("static/carousel-editor.js")
    bloco = js[js.index("var api = {"):js.index("var openScoreFn")]
    for chave in ("getState", "commit", "undo", "redo", "selectSlide", "selectedSlide", "reload",
                  "setStatusBanner", "carApi", "assetUrl", "config", "onChange"):
        assert re.search(rf"\b{chave}\b\s*:", bloco), chave
    # openScore: propriedade atribuível pelo E5 (atribuir habilita o botão)
    assert "Object.defineProperty(api, 'openScore'" in js


def test_painel_do_e5_montado_quando_existe_e_conteiner_fixo():
    js = _ler("static/carousel-editor.js")
    assert "window.CarEditorPanels" in js and "P.mount(ui.panel, api)" in js
    assert "id: 'car-panel-root'" in js


def test_a11y_basica_no_codigo():
    js = _ler("static/carousel-editor.js")
    assert "'aria-label': 'Desfazer'" in js and "'aria-label': 'Refazer'" in js
    assert "role', 'img'" in js and "stageAriaLabel(" in js
    assert "'aria-label': 'Voltar para a lista de carrosséis'" in js


def test_nao_mexe_em_arquivos_alheios():
    # o editor depende só do contrato do núcleo; nada de tocar index.html/app.js a partir daqui
    js = _sem_comentarios(_ler("static/carousel-editor.js"))
    assert "app.js" not in js


def test_css_editor_em_secao_propria_no_fim():
    css = _ler("static/carousel.css")
    assert css.count("/* ═══ EDITOR ═══ */") == 1
    secao = css[css.index("/* ═══ EDITOR ═══ */"):]
    assert "prefers-reduced-motion" in secao
    # responsivo pela largura do card (a barra lateral do app já ocupa 260px da janela)
    assert "container-type: inline-size" in secao
    assert "@container car-ed (max-width: 999px)" in secao and "@container car-ed (max-width: 639px)" in secao
    # nada de cor solta: só tokens
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", secao)


def test_campos_do_put_batem_com_o_schema():
    """EDITABLE do front = campos de CarouselUpdate no back."""
    schema = _ler("carousel/schema.py")
    bloco = schema[schema.index("class CarouselUpdate"):]
    back = set(re.findall(r"^    (\w+): ", bloco.split("def changes")[0], re.M)) - {"version"}
    js = _ler("static/carousel-editor.js")
    front = set(re.findall(r"'(\w+)'", re.search(r"var EDITABLE = \[(.*?)\]", js, re.S).group(1)))
    assert front == back


# ── Node: funções puras ──────────────────────────────────────────────────────
_PRELUDIO = f"const E = require({json.dumps(_JS)});\nconst assert = require('assert');\n"


def _node(corpo):
    r = subprocess.run([_NODE, "-e", _PRELUDIO + corpo], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


def _doc():
    return ("const doc = {id:'c1',version:3,status:'pronto',title:'T',style:'editorial',format:'4:5',language:'pt-BR',"
            "caption:'',hashtags:[],identity:{name:'A',handle:'a',avatar:null},collab:{enabled:false},usage:{x:1},"
            "slides:[{id:'s1',kind:'capa',title:'Um',body:'',highlight:'',design:{}},"
            "{id:'s2',kind:'conteudo',title:'Dois',body:'b',highlight:'',image:null,design:{}},"
            "{id:'s3',kind:'cta',title:'Três',body:'',highlight:'',image:null,design:{}}]};\n")


pytestmark_node = pytest.mark.skipif(_NODE is None, reason="node não instalado")


@pytestmark_node
def test_node_sintaxe():
    r = subprocess.run([_NODE, "--check", _JS], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytestmark_node
def test_commit_undo_redo():
    _node(_doc() + """
const st = E.newState(doc);
assert.strictEqual(st.version, 3);
assert.strictEqual(E.stateCommit(st, d => { d.title = 'A'; }, {}, 1000), true);
assert.strictEqual(E.stateCommit(st, d => { d.title = 'B'; }, {}, 5000), true);
assert.strictEqual(st.history.length, 2);
assert.strictEqual(st.dirty, true);
// desfazer volta um passo e empilha em future
assert.strictEqual(E.stateUndo(st), true);
assert.strictEqual(st.doc.title, 'A'); assert.strictEqual(st.future.length, 1);
assert.strictEqual(E.stateRedo(st), true); assert.strictEqual(st.doc.title, 'B');
assert.strictEqual(E.stateUndo(st), true); assert.strictEqual(E.stateUndo(st), true);
assert.strictEqual(st.doc.title, 'T');
assert.strictEqual(E.stateUndo(st), false);           // pilha vazia
// novo commit limpa o future
E.stateCommit(st, d => { d.title = 'C'; }, {}, 9000);
assert.strictEqual(st.future.length, 0);
assert.strictEqual(E.stateRedo(st), false);
// commit sem mudança não suja nada
const n = st.history.length;
assert.strictEqual(E.stateCommit(st, d => { d.title = 'C'; }, {}, 9100), false);
assert.strictEqual(E.stateCommit(st, d => false, {}, 9100), false);
assert.strictEqual(st.history.length, n);
// o doc original não é mutado (structuredClone)
assert.strictEqual(doc.title, 'T');
""")


@pytestmark_node
def test_undo_preserva_campos_do_servidor():
    _node(_doc() + """
const st = E.newState(doc);
E.stateCommit(st, d => { d.title = 'X'; }, {}, 1);
st.doc.status = 'gerando_imagens'; st.doc.image_progress = {done:1,total:3};
E.stateUndo(st);
assert.strictEqual(st.doc.title, 'T');
assert.strictEqual(st.doc.status, 'gerando_imagens');    // status não volta no tempo
assert.deepStrictEqual(st.doc.image_progress, {done:1,total:3});
""")


@pytestmark_node
def test_coalescencia_800ms():
    _node(_doc() + """
const st = E.newState(doc);
const o = {coalesceKey: 'k'};
E.stateCommit(st, d => { d.title = 'a'; }, o, 1000);
E.stateCommit(st, d => { d.title = 'ab'; }, o, 1500);      // < 800 ms: mesmo passo
E.stateCommit(st, d => { d.title = 'abc'; }, o, 2200);     // < 800 ms do anterior (janela deslizante)
assert.strictEqual(st.history.length, 1);
E.stateUndo(st);
assert.strictEqual(st.doc.title, 'T');                      // um único desfazer volta ao início
E.stateRedo(st);
E.stateCommit(st, d => { d.title = 'abcd'; }, o, 4000);    // >= 800 ms: passo novo
assert.strictEqual(st.history.length, 2);
// chave diferente não coalesce
E.stateCommit(st, d => { d.caption = 'x'; }, {coalesceKey: 'z'}, 4100);
assert.strictEqual(st.history.length, 3);
// sem chave nunca coalesce
E.stateCommit(st, d => { d.caption = 'y'; }, {}, 4150);
E.stateCommit(st, d => { d.caption = 'z'; }, {}, 4160);
assert.strictEqual(st.history.length, 5);
""")


@pytestmark_node
def test_pilha_maxima_100():
    _node(_doc() + """
const st = E.newState(doc);
for (let i = 0; i < 130; i++) E.stateCommit(st, d => { d.title = 't' + i; }, {}, i * 10000);
assert.strictEqual(st.history.length, 100);
assert.strictEqual(E.HISTORY_MAX, 100);
for (let i = 0; i < 100; i++) E.stateUndo(st);
assert.strictEqual(st.doc.title, 't29');     // os 30 primeiros passos caíram do topo
assert.strictEqual(E.stateUndo(st), false);
""")


@pytestmark_node
def test_payload_do_put_so_campos_editaveis_mais_version():
    _node(_doc() + """
const p = E.buildPutPayload(doc, 7);
assert.deepStrictEqual(Object.keys(p).sort(),
  ['caption','collab','format','hashtags','identity','language','slides','style','title','version']);
assert.strictEqual(p.version, 7);
assert.strictEqual('status' in p, false); assert.strictEqual('usage' in p, false);
assert.strictEqual('id' in p, false);
p.slides[0].title = 'mudou';
assert.strictEqual(doc.slides[0].title, 'Um');   // cópia, não referência
""")


@pytestmark_node
def test_mescla_do_servidor():
    _node(_doc() + """
const st = E.newState(doc);
// edição local em andamento
E.stateCommit(st, d => { d.slides[1].title = 'EDITADO'; d.slides[2].image = 'up-local.png'; }, {}, 1);
const srv = JSON.parse(JSON.stringify(doc));
srv.version = 9; srv.status = 'gerando_imagens'; srv.image_progress = {done:2,total:3};
srv.slides[0].image = 'ai-1.png'; srv.slides[1].image = 'ai-2.png'; srv.slides[2].image = 'ai-3.png';
srv.slides[1].title = 'TITULO DO SERVIDOR';        // edição do servidor nunca sobrescreve o texto local
assert.strictEqual(E.mergeServer(st, srv, {applyVersion: true}), true);
assert.strictEqual(st.doc.slides[0].image, 'ai-1.png');        // sem imagem local: entra
assert.strictEqual(st.doc.slides[1].image, 'ai-2.png');
assert.strictEqual(st.doc.slides[2].image, 'up-local.png');    // imagem local diferente: fica
assert.strictEqual(st.doc.slides[1].title, 'EDITADO');
assert.strictEqual(st.doc.status, 'gerando_imagens');
assert.deepStrictEqual(st.doc.image_progress, {done:2,total:3});
assert.strictEqual(st.version, 9); assert.strictEqual(st.doc.version, 9);
assert.strictEqual(st.dirty, true);                             // a mescla não limpa nem suja
// snapshot do histórico também recebe a imagem (o desfazer não apaga a imagem recém-chegada)
E.stateUndo(st);
assert.strictEqual(st.doc.slides[0].image, 'ai-1.png');
assert.strictEqual(st.doc.slides[1].title, 'Dois');
// com PUT em voo a version não é aplicada
const st2 = E.newState(doc);
srv.version = 20;
E.mergeServer(st2, srv, {applyVersion: false});
assert.strictEqual(st2.version, 3);
// version mais antiga que a local nunca regride
const st3 = E.newState(doc); st3.version = 15;
E.mergeServer(st3, srv, {applyVersion: true});
assert.strictEqual(st3.version, 20);
srv.version = 5; E.mergeServer(st3, srv, {applyVersion: true});
assert.strictEqual(st3.version, 20);
// sem nada novo: changed=false
const st4 = E.newState(srv);
assert.strictEqual(E.mergeServer(st4, srv, {}), false);
""")


@pytestmark_node
def test_offsets_arrasto_e_teclado():
    _node("""
// arrasto: pixels da tela / escala = pixels do slide
assert.strictEqual(E.offsetFromDrag(0, 50, 0.5), 100);
assert.strictEqual(E.offsetFromDrag(10, -30, 0.5), -50);
assert.strictEqual(E.offsetFromDrag(0, 99999, 0.5), 1000);      // limite do schema
assert.strictEqual(E.offsetFromDrag(0, -99999, 0.5), -1000);
// teclado: 4 px, Shift 20 px
assert.strictEqual(E.offsetFromKey(0, 'ArrowDown', false), 4);
assert.strictEqual(E.offsetFromKey(0, 'ArrowUp', false), -4);
assert.strictEqual(E.offsetFromKey(8, 'ArrowDown', true), 28);
assert.strictEqual(E.offsetFromKey(8, 'ArrowUp', true), -12);
assert.strictEqual(E.offsetFromKey(0, 'a', false), null);
assert.strictEqual(E.offsetFromKey(998, 'ArrowDown', true), 1000);
// partes -> chave de design
assert.strictEqual(E.offsetKey('title'), 'titleOffsetY');
assert.strictEqual(E.offsetKey('body'), 'bodyOffsetY');
assert.strictEqual(E.offsetKey('author'), 'authorOffsetY');
assert.strictEqual(E.offsetKey('image'), null);
// foto: arrastar para baixo mostra a parte de cima (object-position diminui); limites 0..100
assert.strictEqual(E.imageOffsetFromDrag(70, 100, 500), 50);
assert.strictEqual(E.imageOffsetFromDrag(70, -100, 500), 90);
assert.strictEqual(E.imageOffsetFromDrag(5, 500, 500), 0);
assert.strictEqual(E.imageOffsetFromDrag(95, -500, 500), 100);
assert.strictEqual(E.imageOffsetFromDrag(null, 0, 500), 70);
// zoom pela roda: faixa 0.5..4
assert.strictEqual(E.zoomFromWheel(1, -100), 1.2);
assert.strictEqual(E.zoomFromWheel(1, 100), 0.8);
assert.strictEqual(E.zoomFromWheel(0.55, 1000), 0.5);
assert.strictEqual(E.zoomFromWheel(3.9, -1000), 4);
""")


@pytestmark_node
def test_design_value_vai_so_para_o_slide_certo_e_coalesce():
    _node(_doc() + """
const st = E.newState(doc);
const o = {coalesceKey: 'off:s2:titleOffsetY'};
E.stateCommit(st, d => E.setDesignValue(d, 's2', 'titleOffsetY', 4), o, 100);
E.stateCommit(st, d => E.setDesignValue(d, 's2', 'titleOffsetY', 8), o, 300);
E.stateCommit(st, d => E.setDesignValue(d, 's2', 'titleOffsetY', 12), o, 500);
assert.strictEqual(st.history.length, 1);
assert.strictEqual(st.doc.slides[1].design.titleOffsetY, 12);
assert.strictEqual(st.doc.slides[0].design.titleOffsetY, undefined);
assert.strictEqual(E.stateCommit(st, d => E.setDesignValue(d, 'nao-existe', 'x', 1), {}, 9000), false);
""")


@pytestmark_node
def test_slides_adicionar_excluir_duplicar_selecao():
    _node(_doc() + """
const st = E.newState(doc);
// + Slide depois do atual
const ns = E.makeSlide('novo00001');
assert.ok(/^[0-9a-f]{8}$/.test(E.makeSlide().id));
assert.strictEqual(ns.kind, 'conteudo');
E.stateCommit(st, d => E.opInsertSlideAfter(d, 's1', ns), {}, 1);
assert.deepStrictEqual(st.doc.slides.map(s => s.id), ['s1', 'novo00001', 's2', 's3']);
// excluir: seleciona o próximo; no último, o anterior
E.stateCommit(st, d => E.opDeleteSlide(d, 'novo00001'), {}, 2);
assert.strictEqual(E.selectionAfterDelete(st.doc.slides, 1), 's2');
assert.strictEqual(E.selectionAfterDelete(st.doc.slides, 2), 's3');   // era o último (índice 2 de 3 -> 2)
assert.strictEqual(E.selectionAfterDelete(st.doc.slides, 3), 's3');
// selecionado que sumiu (undo/redo) volta ao primeiro
st.selectedSlideId = 'novo00001'; E.ensureSelection(st);
assert.strictEqual(st.selectedSlideId, 's1');
// não exclui o último que sobrou
const solo = E.newState({...doc, slides: [doc.slides[0]]});
assert.strictEqual(E.stateCommit(solo, d => E.opDeleteSlide(d, 's1'), {}, 1), false);
// limite de 20
const cheio = E.newState({...doc, slides: Array.from({length: 20}, (_, i) => E.makeSlide('x' + i))});
assert.strictEqual(E.stateCommit(cheio, d => E.opInsertSlideAfter(d, 'x0', E.makeSlide()), {}, 1), false);
// duplicar: cópia profunda com id novo, logo depois
E.stateCommit(st, d => E.opDuplicateSlide(d, 's2', 'dup00001'), {}, 5);
assert.deepStrictEqual(st.doc.slides.map(s => s.id), ['s1', 's2', 'dup00001', 's3']);
st.doc.slides[2].title = 'x';
assert.strictEqual(st.doc.slides[1].title, 'Dois');
// desfazer a exclusão devolve o slide
E.stateUndo(st); E.stateUndo(st); E.stateUndo(st);
assert.strictEqual(st.doc.slides.length, 3);
""")


@pytestmark_node
def test_rotulos_e_nome_de_arquivo():
    _node("""
assert.strictEqual(E.slideLabel(0, 'capa', {capa: 'Capa'}), '1. Capa');
assert.strictEqual(E.slideLabel(4, 'cta', {cta: 'CTA'}), '5. CTA');
assert.strictEqual(E.stageAriaLabel(1, 7, 'Olá'), 'Slide 2 de 7: Olá');
assert.strictEqual(E.stageAriaLabel(0, 3, ''), 'Slide 1 de 3: sem título');
assert.strictEqual(E.firstLine('\\n  \\nlinha 1\\nlinha 2'), 'linha 1');
assert.strictEqual(E.parseFilename('attachment; filename="meu-carrossel.zip"', 'x'), 'meu-carrossel.zip');
assert.strictEqual(E.parseFilename(null, 'carrossel.zip'), 'carrossel.zip');
assert.deepStrictEqual(E.SAVE_BACKOFF, [1000, 3000, 10000]);
assert.strictEqual(E.COALESCE_MS, 800);
""")


@pytestmark_node
def test_409_causado_so_pelo_servidor_nao_e_conflito():
    _node(_doc() + """
const st = E.newState(doc);
const srv = JSON.parse(JSON.stringify(doc));
srv.version = 9; srv.status = 'gerando_imagens';
srv.slides[0].image = 'ai-1.png'; srv.slides[1].image = 'ai-2.png';
assert.strictEqual(E.isServerOnlyChange(st.base, srv), true);          // só imagens/status/version
srv.slides[1].title = 'outra janela editou';
assert.strictEqual(E.isServerOnlyChange(st.base, srv), false);          // conflito de verdade
const srv2 = JSON.parse(JSON.stringify(doc)); srv2.title = 'novo título';
assert.strictEqual(E.isServerOnlyChange(st.base, srv2), false);
assert.strictEqual(E.isServerOnlyChange(null, doc), false);
// edição local não altera a base (a base é o que o servidor tem)
E.stateCommit(st, d => { d.title = 'local'; }, {}, 1);
assert.strictEqual(E.isServerOnlyChange(st.base, doc), true);
""")
