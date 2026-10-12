"""Editor do carrossel v2 (handoff §4.3): análise estática + testes Node das funções puras.

As funções puras (estado, commit/undo/redo, coalescência, mescla do servidor, payload do PUT,
score, palavras do título) saem por module.exports condicional de static/carousel-editor.js.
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
    c = _sem_comentarios(_ler("static/carousel-editor.js"))
    assert re.search(r"CarCore\.register\('editor',\s*\{\s*mount: mount, unmount: unmount, canLeave: canLeave", c)


def test_sem_innerhtml_com_dado():
    c = _sem_comentarios(_ler("static/carousel-editor.js"))
    assert "innerHTML" not in c and "insertAdjacentHTML" not in c and "outerHTML" not in c


def test_layout_do_handoff_topo_slides_palco_painel():
    c = _ler("static/carousel-editor.js")
    for txt in ("Voltar para Meus carrosséis", "Título do carrossel", "Desfazer", "Refazer", "Compartilhar", "Baixar",
                "Mais opções de download", "Slides do carrossel", "Adicionar slide", "Slide anterior", "Próximo slide",
                "← Mover", "Mover →", "Duplicar", "Excluir", "Use ← → para trocar de slide",
                "Carrossel inteiro (.zip)", "Só este slide (.png)", "PDF para LinkedIn", "Link de leitura",
                "Ver como visitante", "Desligar o link invalida o endereço atual."):
        assert txt in c, txt
    css = _ler("static/car-editor.css")
    assert "grid-template-rows: 58px" in css and "236px minmax(0, 1fr) 372px" in css


def test_atalhos_e_salvamento():
    c = _ler("static/carousel-editor.js")
    assert "ArrowLeft" in c and "ArrowRight" in c and "e.shiftKey" in c and "'Escape'" in c
    assert "SAVE_DEBOUNCE = 800" in c and "COALESCE_MS = 900" in c
    assert "method: 'PUT'" in c and "/export?fmt=" in c and "/share'" in c


def test_campos_do_put_batem_com_o_schema():
    """EDITABLE do front = campos de CarouselUpdate no back."""
    schema = _ler("carousel/schema.py")
    bloco = schema[schema.index("class CarouselUpdate"):]
    back = set(re.findall(r"^    (\w+): ", bloco.split("def changes")[0], re.M)) - {"version"}
    js = _ler("static/carousel-editor.js")
    front = set(re.findall(r"'(\w+)'", re.search(r"var EDITABLE = \[(.*?)\]", js, re.S).group(1)))
    assert front == back


def test_pagina_carrega_editor_e_painel_na_ordem():
    t = _ler("templates/pages/carrosseis.html")
    i = [t.index(x) for x in ("carousel-slide.js", "carousel.js", "carousel-editor.js", "carousel-editor-panels.js")]
    assert i == sorted(i)
    assert "car-editor.css" in t and "car-tokens.css" in t


# ── Node: funções puras ──────────────────────────────────────────────────────
_PRELUDIO = f"const E = require({json.dumps(_JS)});\nconst assert = require('assert');\n"


def _node(corpo):
    r = subprocess.run([_NODE, "-e", _PRELUDIO + corpo], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


def _doc():
    return ("const doc = {id:'c1',version:3,status:'pronto',title:'T',style:'editorial',format:'4:5',language:'pt-BR',"
            "caption:'',hashtags:[],identity_id:'abcdef0123',identity:{id:'abcdef0123',name:'A',handle:'a'},tone:'educativo',"
            "look:{},usage:{x:1},owner:'admin',share:{enabled:false},"
            "slides:[{id:'s1',kind:'capa',title:'Um',body:'',highlight:'',design:{}},"
            "{id:'s2',kind:'desenvolvimento',title:'Dois',body:'b',highlight:'',image:null,design:{}},"
            "{id:'s3',kind:'cta',title:'Três',body:'',highlight:'',image:null,design:{}}]};\n")


pytestmark_node = pytest.mark.skipif(_NODE is None, reason="node não instalado")


@pytestmark_node
def test_node_sintaxe():
    r = subprocess.run([_NODE, "--check", _JS], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytestmark_node
def test_commit_undo_redo_e_doc_original_intacto():
    _node(_doc() + """
const st = E.newState(doc);
assert.strictEqual(E.stateCommit(st, d => { d.title = 'A'; }, {}, 1000), true);
assert.strictEqual(E.stateCommit(st, d => { d.title = 'B'; }, {}, 5000), true);
assert.strictEqual(E.stateUndo(st), true); assert.strictEqual(st.doc.title, 'A');
assert.strictEqual(E.stateRedo(st), true); assert.strictEqual(st.doc.title, 'B');
assert.strictEqual(E.stateUndo(st), true); assert.strictEqual(E.stateUndo(st), true);
assert.strictEqual(st.doc.title, 'T');
assert.strictEqual(E.stateUndo(st), false);
E.stateCommit(st, d => { d.title = 'C'; }, {}, 9000);
assert.strictEqual(st.future.length, 0);
assert.strictEqual(E.stateCommit(st, d => { d.title = 'C'; }, {}, 9100), false);
assert.strictEqual(doc.title, 'T');
""")


@pytestmark_node
def test_desfazer_cobre_look_tom_identidade_e_legenda():
    _node(_doc() + """
const st = E.newState(doc);
E.stateCommit(st, d => { d.look = {bg:'#000000'}; }, {}, 1);
E.stateCommit(st, d => { d.tone = 'viral'; }, {}, 2000);
E.stateCommit(st, d => { d.identity_id = 'bbbbbbbbbb'; }, {}, 4000);
E.stateCommit(st, d => { d.caption = 'oi'; d.hashtags = ['a']; }, {}, 6000);
E.stateUndo(st); assert.strictEqual(st.doc.caption, '');
E.stateUndo(st); assert.strictEqual(st.doc.identity_id, 'abcdef0123');
E.stateUndo(st); assert.strictEqual(st.doc.tone, 'educativo');
E.stateUndo(st); assert.deepStrictEqual(st.doc.look, {});
""")


@pytestmark_node
def test_coalescencia_de_digitacao_900ms():
    _node(_doc() + """
const st = E.newState(doc);
E.stateCommit(st, d => { d.title = 'a'; }, {coalesceKey: 'title'}, 1000);
E.stateCommit(st, d => { d.title = 'ab'; }, {coalesceKey: 'title'}, 1800);
E.stateCommit(st, d => { d.title = 'abc'; }, {coalesceKey: 'title'}, 2600);
assert.strictEqual(st.history.length, 1);
E.stateCommit(st, d => { d.title = 'abcd'; }, {coalesceKey: 'title'}, 4000);   // pausa > 900 ms
assert.strictEqual(st.history.length, 2);
""")


@pytestmark_node
def test_payload_do_put_so_campos_editaveis_mais_version():
    _node(_doc() + """
const p = E.buildPutPayload(doc, 7);
assert.strictEqual(p.version, 7);
for (const k of ['status','usage','owner','share','identity','id']) assert.ok(!(k in p), k);
for (const k of ['title','look','tone','identity_id','slides','caption','hashtags']) assert.ok(k in p, k);
const semId = Object.assign({}, doc, {identity_id: null});
assert.ok(!('identity_id' in E.buildPutPayload(semId, 1)));
""")


@pytestmark_node
def test_mescla_do_servidor_traz_imagem_sem_apagar_edicao():
    _node(_doc() + """
const st = E.newState(doc);
E.stateCommit(st, d => { d.slides[1].title = 'Editado'; }, {}, 1);
const srv = JSON.parse(JSON.stringify(doc));
srv.slides[1].image = 'ai-1.png'; srv.status = 'pronto'; srv.version = 9;
assert.strictEqual(E.mergeServer(st, srv, {}), true);
assert.strictEqual(st.doc.slides[1].image, 'ai-1.png');
assert.strictEqual(st.doc.slides[1].title, 'Editado');
assert.strictEqual(st.version, 9);
E.stateUndo(st);
assert.strictEqual(st.doc.slides[1].image, 'ai-1.png');   // desfazer não "apaga" a imagem recém-chegada
""")


@pytestmark_node
def test_slides_adicionar_mover_duplicar_excluir():
    _node(_doc() + """
const d = JSON.parse(JSON.stringify(doc));
assert.ok(E.opInsertSlideAfter(d, 's1', E.makeSlide('n1')));
assert.deepStrictEqual(d.slides.map(s => s.id), ['s1','n1','s2','s3']);
assert.strictEqual(d.slides[1].kind, 'desenvolvimento');
assert.ok(E.opMoveSlide(d, 'n1', 1)); assert.deepStrictEqual(d.slides.map(s => s.id), ['s1','s2','n1','s3']);
assert.strictEqual(E.opMoveSlide(d, 's1', -1), false);
assert.ok(E.opDuplicateSlide(d, 's1', 'c1')); assert.strictEqual(d.slides[1].id, 'c1');
assert.ok(E.opDeleteSlide(d, 'c1'));
assert.strictEqual(E.selectionAfterDelete(d.slides, 3), 's3');
const um = {slides:[{id:'x'}]};
assert.strictEqual(E.opDeleteSlide(um, 'x'), false);       // sempre fica ≥ 1
""")


@pytestmark_node
def test_score_52_mais_12_por_regra_e_link_para_o_problema():
    _node(_doc() + """
let it = E.scoreItems(doc, 0);
assert.strictEqual(E.scoreValue(it), 52 + 3 * 12);          // falta legenda/hashtags
assert.strictEqual(it[3].ok, false); assert.strictEqual(it[3].tab, 'legenda');
const d = JSON.parse(JSON.stringify(doc));
d.caption = 'Uma legenda com mais de vinte caracteres'; d.hashtags = ['a','b','c'];
assert.strictEqual(E.scoreValue(E.scoreItems(d, 0)), 100);
d.slides[0].title = 'x'.repeat(49);
it = E.scoreItems(d, 0); assert.strictEqual(it[0].ok, false); assert.strictEqual(it[0].i, 0);
d.slides[1].body = 'y'.repeat(141);
it = E.scoreItems(d, 0); assert.strictEqual(it[1].ok, false); assert.strictEqual(it[1].i, 1);
d.slides[2].kind = 'insight';
it = E.scoreItems(d, 0); assert.strictEqual(it[2].ok, false); assert.strictEqual(it[2].i, 2);
assert.strictEqual(E.scoreValue(it), 52 + 12);                 // só a legenda continua ok
""")


@pytestmark_node
def test_palavras_do_titulo_e_destaque():
    _node("""
assert.deepStrictEqual(E.titleWords('5 hábitos para dormir melhor.'), ['hábitos','para','dormir','melhor']);
assert.deepStrictEqual(E.titleWords('O "Segredo" é a constância!'), ['Segredo','constância']);
const s = {highlight: ''};
assert.strictEqual(E.toggleHighlight(s, 'dormir'), true); assert.strictEqual(s.highlight, 'dormir');
assert.strictEqual(E.toggleHighlight(s, 'Dormir'), false); assert.strictEqual(s.highlight, '');
""")


@pytestmark_node
def test_rotulos():
    _node("""
assert.strictEqual(E.kindLabel('cta'), 'CTA');
assert.strictEqual(E.kindGoal('capa'), 'Objetivo: prender a atenção');
assert.strictEqual(E.stripAria(0, 'capa', 'Oi'), '1. Capa: Oi');
assert.strictEqual(E.saveLabel({dirty:false,saving:false}), 'Salvo');
assert.strictEqual(E.saveLabel({dirty:true,saving:false}), 'Salvando…');
assert.strictEqual(E.saveLabel({conflict:true}), 'Não salvo');
assert.strictEqual(E.mmss(65), '1:05');
assert.strictEqual(E.KIND_ORDER.length, 9);
""")


@pytestmark_node
def test_409_causado_so_pelo_servidor_nao_e_conflito():
    _node(_doc() + """
const st = E.newState(doc);
const srv = JSON.parse(JSON.stringify(doc));
srv.slides[1].image = 'ai-9.png'; srv.status = 'gerando_imagens';
assert.strictEqual(E.isServerOnlyChange(st.base, srv), true);
srv.slides[1].title = 'Mudou em outra janela';
assert.strictEqual(E.isServerOnlyChange(st.base, srv), false);
""")
