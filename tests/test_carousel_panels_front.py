"""Painéis do editor e vista compartilhada (E5): análise estática + testes Node das funções puras.

As funções puras (mutadores de design, aplicar rewrite/translate/optimize/capa no documento,
hashtags, rótulos, notas) saem por module.exports condicional de static/carousel-editor-panels.js.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "carousel-editor-panels.js")
_EDITOR_JS = os.path.join(_ROOT, "static", "carousel-editor.js")
_NODE = shutil.which("node")


def _ler(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _sem_comentarios(js):
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", js)


# ── estáticos ────────────────────────────────────────────────────────────────
def test_registra_painel_e_vista_compartilhada():
    js = _ler("static/carousel-editor-panels.js")
    assert re.search(r"window\.CarEditorPanels\s*=\s*\{\s*mount:\s*mount", js)
    assert re.search(r"CarCore\.register\('share',\s*\{\s*mount:\s*shareMount,\s*unmount:\s*shareUnmount", js)
    # atribuir api.openScore habilita o botão "Score do carrossel" do editor
    assert "api.openScore = openScore" in js


def test_sem_innerhtml_nem_html_cru():
    js = _sem_comentarios(_ler("static/carousel-editor-panels.js"))
    for proibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert proibido not in js, proibido


def test_abas_batem_com_o_grupo_car_panel_do_app():
    app = _ler("static/js/common.js")
    grupo = re.search(r"'car-panel':\s*\[(.*?)\]", app, re.S).group(1)
    ids_app = re.findall(r"'(car-ptab-[a-z]+)'", grupo)
    js = _ler("static/carousel-editor-panels.js")
    tabs = re.search(r"var TABS = \[(.*?)\];", js, re.S).group(1)
    ids_js = ["car-ptab-" + k for k in re.findall(r"\['([a-z]+)',", tabs)]
    assert ids_js == ids_app == ["car-ptab-conteudo", "car-ptab-design", "car-ptab-ia", "car-ptab-legenda"]
    assert "role: 'tablist'" in js and "role: 'tab'" in js and "role: 'tabpanel'" in js
    assert "onTablistKey(ev, 'car-panel')" in js


def test_chama_so_rotas_que_existem_no_backend():
    js = _ler("static/carousel-editor-panels.js")
    app = _ler("whisper-app.py")
    rotas = {
        "/ai/rewrite": '"/{cid}/ai/rewrite"', "/ai/translate": '"/{cid}/ai/translate"',
        "/ai/covers": '"/{cid}/ai/covers"', "/ai/score": '"/{cid}/ai/score"',
        "/ai/optimize": '"/{cid}/ai/optimize"', "/ai/caption": '"/{cid}/ai/caption"',
        "/share": '"/{cid}/share"', "/frames": '"/{cid}/frames"', "/images/generate": '"/{cid}/images/generate"',
        "/assets": '"/{cid}/assets"',
    }
    for front, back in rotas.items():
        assert front in js, front
        assert back in app, back
    for share in ("/api/carousel-share/", "/copy", "/export?fmt=jpg"):
        assert share in js, share
    assert '"/{token}/copy"' in app and '"/{token}/export"' in app


def test_constantes_batem_com_o_backend():
    from carousel import editor_ops, prompts, styles
    js = _ler("static/carousel-editor-panels.js")

    def lista(nome):
        bloco = re.search(rf"var {nome} = \[(.*?)\];", js, re.S).group(1)
        return re.findall(r"'([a-z_]+)'", bloco)

    assert [a["action"] for a in _quick_actions(js)] + ["tom", "livre"] == list(editor_ops.ACTIONS)
    assert lista("TONE_ORDER") == list(styles.TONES)
    assert lista("IMAGE_MODE_ORDER") == list(styles.IMAGE_MODES)
    legenda = re.search(r"var CAPTION_TONES = \[(.*?)\];", js, re.S).group(1)
    assert re.findall(r"\['([a-z]+)',", legenda) == list(prompts.TONS_LEGENDA)
    assert f"var MAX_HASHTAGS = {editor_ops.MAX_HASHTAGS};" in js
    assert f"var MAX_INSTRUCTION = {editor_ops.MAX_INSTRUCTION};" in js
    # as 4 opções de colaboração e os 3 escopos do schema
    schema = _ler("carousel/schema.py")
    modos = re.search(r'mode: Literal\[(.*?)\]', schema).group(1)
    escopos = re.search(r'scope: Literal\[(.*?)\]', schema).group(1)
    for m in re.findall(r'"(\w+)"', modos):
        assert f"['{m}'," in js, m
    for m in re.findall(r'"(\w+)"', escopos):
        assert f"['{m}'," in js, m


def _quick_actions(js):
    bloco = re.search(r"var QUICK_ACTIONS = \[(.*?)\];", js, re.S).group(1)
    return [{"action": a} for a in re.findall(r"action: '([a-z]+)'", bloco)]


def test_faixas_dos_sliders_batem_com_o_schema():
    schema = _ler("carousel/schema.py")
    design = schema[schema.index("class Design"):schema.index("class Slide(")]
    js = _ler("static/carousel-editor-panels.js")
    for m in re.finditer(r"\{ key: '(\w+)', label: '[^']+', min: ([\d.]+), max: ([\d.]+)", js):
        key, lo, hi = m.group(1), float(m.group(2)), float(m.group(3))
        campo = re.search(rf"{key}: .*?ge=([\d.]+), le=([\d.]+)", design)
        assert campo, key
        assert (float(campo.group(1)), float(campo.group(2))) == (lo, hi), key


def test_a11y_basica_no_codigo():
    js = _ler("static/carousel-editor-panels.js")
    assert "role: 'meter'" in js and "'aria-valuenow'" in js and "'aria-valuetext'" in js
    assert "'aria-modal': 'true'" in js and "attachFocusTrap(id)" in js and "ev.key === 'Escape'" in js
    assert "aria-busy" in js and "aria-disabled" in js
    # alvos: sliders trazem valor no rótulo e aria-valuetext
    assert "sliderLabel(spec" in js and "setAttribute('aria-valuetext'" in js
    assert "role: 'switch'" in js


def test_ia_desabilitada_sem_chave_tem_texto_visivel_e_tooltip():
    js = _ler("static/carousel-editor-panels.js")
    assert "ANTHROPIC_API_KEY" in js and "GAMMA_API_KEY" in js
    assert "cfg.anthropic" in js and "cfg.gamma" in js


def test_css_paineis_em_secao_propria_so_tokens():
    css = _ler("static/carousel.css")
    assert css.count("/* ═══ PAINÉIS ═══ */") == 1
    secao = css[css.index("/* ═══ PAINÉIS ═══ */"):]
    assert "prefers-reduced-motion" in secao
    assert "@container car-sv" in secao
    # nada de cor solta nem rgba: só tokens
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", secao)
    assert "rgba(" not in secao
    # seção do editor continua única e antes da nossa
    assert css.index("/* ═══ EDITOR ═══ */") < css.index("/* ═══ PAINÉIS ═══ */")


def test_nao_toca_arquivos_alheios():
    js = _sem_comentarios(_ler("static/carousel-editor-panels.js"))
    assert "app.js" not in js and "index.html" not in js


# ── Node: funções puras ──────────────────────────────────────────────────────
_PRELUDIO = (f"const P = require({json.dumps(_JS)});\nconst E = require({json.dumps(_EDITOR_JS)});\n"
             "const assert = require('assert');\n")
pytestmark_node = pytest.mark.skipif(_NODE is None, reason="node não instalado")


def _node(corpo):
    r = subprocess.run([_NODE, "-e", _PRELUDIO + corpo], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


def _doc():
    return ("const doc = {id:'c1',version:3,status:'pronto',title:'T',style:'editorial',format:'4:5',language:'pt-BR',"
            "caption:'',hashtags:[],identity:{name:'A',handle:'a',avatar:null},collab:{enabled:false},usage:{x:1},"
            "slides:[{id:'s1',kind:'capa',title:'Um dois',body:'',highlight:'',design:{}},"
            "{id:'s2',kind:'conteudo',title:'Dois tres',body:'b',highlight:'',image:null,design:{bg:'#111111'}},"
            "{id:'s3',kind:'cta',title:'Tres quatro',body:'',highlight:'',image:null}]};\n")


@pytestmark_node
def test_node_sintaxe():
    r = subprocess.run([_NODE, "--check", _JS], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytestmark_node
def test_design_set_restaurar_e_modo_em_todos_num_passo():
    _node(_doc() + """
const st = E.newState(doc);
// valor concreto
assert.strictEqual(E.stateCommit(st, d => P.setDesignKey(d, 's1', 'titleSize', 120), {}, 1), true);
assert.strictEqual(st.doc.slides[0].design.titleSize, 120);
// null remove a chave ("Restaurar do estilo")
assert.strictEqual(E.stateCommit(st, d => P.setDesignKey(d, 's2', 'bg', null), {}, 2), true);
assert.ok(!('bg' in st.doc.slides[1].design));
// slide sem design (s3) ganha o objeto
assert.strictEqual(E.stateCommit(st, d => P.setDesignKey(d, 's3', 'align', 'center'), {}, 3), true);
assert.strictEqual(st.doc.slides[2].design.align, 'center');
// slide inexistente
assert.strictEqual(P.setDesignKey(st.doc, 'zz', 'align', 'left'), false);
// imagem em todos os slides: UM passo de desfazer
const h0 = st.history.length;
assert.strictEqual(E.stateCommit(st, d => P.setImageModeAll(d, 'full'), {}, 4), true);
assert.deepStrictEqual(st.doc.slides.map(s => s.design.imageMode), ['full', 'full', 'full']);
assert.strictEqual(st.history.length, h0 + 1);
E.stateUndo(st);
assert.deepStrictEqual(st.doc.slides.map(s => s.design.imageMode), [undefined, undefined, undefined]);
// modo inválido não muda nada
assert.strictEqual(P.setImageModeAll(st.doc, 'nenhum'), false);
// reset do design do slide
assert.strictEqual(P.resetDesign(st.doc, 's1'), true);
assert.deepStrictEqual(st.doc.slides[0].design, {});
// cor: só hex válido
assert.strictEqual(P.setColor(st.doc, 's1', 'bg', 'azul'), false);
assert.strictEqual(P.setColor(st.doc, 's1', 'bg', '#ABC'), true);
assert.strictEqual(st.doc.slides[0].design.bg, '#aabbcc');
assert.strictEqual(P.normHex('ff0000'), '#ff0000');
assert.strictEqual(P.normHex('#12'), null);
""")


@pytestmark_node
def test_sliders_clamp_rotulos_e_valuetext():
    _node("""
const S = k => P.SLIDERS.find(s => s.key === k);
assert.strictEqual(P.clampDesignValue('titleSize', 9999), 240);
assert.strictEqual(P.clampDesignValue('titleSize', 3), 20);
assert.strictEqual(P.clampDesignValue('titleSize', '88.4'), 88);
assert.strictEqual(P.clampDesignValue('titleWidth', 2), 1.15);
assert.strictEqual(P.clampDesignValue('titleWidth', 0.1), 0.4);
assert.strictEqual(P.clampDesignValue('imageHeight', 0.8500000001), 0.85);
assert.strictEqual(P.clampDesignValue('imageZoom', 9), 4);
assert.strictEqual(P.clampDesignValue('imageOffsetY', 101), 100);
assert.strictEqual(P.clampDesignValue('xyz', 1), null);
assert.strictEqual(P.clampDesignValue('spacing', 'abc'), null);
assert.strictEqual(P.sliderLabel(S('titleSize'), 88), 'Tamanho do título (88px)');
assert.strictEqual(P.sliderLabel(S('titleWidth'), 1), 'Largura do título (100%)');
assert.strictEqual(P.sliderLabel(S('imageZoom'), 1.5), 'Zoom da foto (1,5×)');
assert.strictEqual(P.sliderValueText(S('imageOffsetY'), 70), '70%');
assert.strictEqual(P.sliderValueText(S('spacing'), 28), '28px');
""")


@pytestmark_node
def test_rotulos_pt():
    _node("""
assert.deepStrictEqual(P.IMAGE_MODE_ORDER.map(m => P.IMAGE_MODE_LABELS[m]),
  ['Foto em cima', 'Foto embaixo', 'Quadrado', 'Cartão', 'Tela cheia', 'Sem foto']);
assert.deepStrictEqual(P.GLOBAL_IMAGE_MODES, [['half', 'No topo'], ['full', 'Tela cheia'], ['none', 'Só texto']]);
assert.deepStrictEqual(P.ALIGN_LABELS.map(a => a[1]), ['Esquerda', 'Centro', 'Direita', 'Justificar']);
assert.strictEqual(P.TONE_ORDER.length, 8);
P.TONE_ORDER.forEach(t => assert.ok(P.TONE_LABELS[t], t));
assert.deepStrictEqual(P.CAPTION_TONES.map(c => c[1]), ['Curta', 'História', 'Direta']);
assert.deepStrictEqual(P.QUICK_ACTIONS.map(q => q.label),
  ['Regenerar slide', 'Melhorar copy', 'Criar outro gancho', 'Encurtar texto', 'Deixar mais viral']);
assert.deepStrictEqual(P.SCORE_KEYS.map(k => k[0]), ['gancho', 'clareza', 'curiosidade', 'valor', 'cta']);
""")


@pytestmark_node
def test_rewrite_translate_optimize_cover_aplicados_em_um_passo():
    _node(_doc() + """
const st = E.newState(doc);
// rewrite no slide selecionado: texto + highlight só se estiver no título
let h = st.history.length;
assert.strictEqual(E.stateCommit(st, d => P.applyRewrite(d, 's2', {title: 'Novo gancho forte', body: 'corpo novo', highlight: 'gancho'}), {}, 1), true);
assert.strictEqual(st.history.length, h + 1);
let s2 = st.doc.slides[1];
assert.deepStrictEqual([s2.title, s2.body, s2.highlight], ['Novo gancho forte', 'corpo novo', 'gancho']);
assert.strictEqual(st.doc.slides[0].title, 'Um dois');              // os outros ficam
P.applyRewrite(st.doc, 's2', {title: 'Sem destaque', body: '', highlight: 'inexistente'});
assert.strictEqual(st.doc.slides[1].highlight, '');                 // destaque que não está no título some
assert.strictEqual(P.applyRewrite(st.doc, 'zz', {title: 'x'}), false);
E.stateUndo(st);
assert.strictEqual(st.doc.slides[1].title, 'Dois tres');

// traduzir: título do carrossel + todos os slides + idioma, num passo; ids intactos
const ids = st.doc.slides.map(s => s.id);
const tr = {title: 'Title', slides: [{id:'s1',title:'One two',body:'',highlight:'two'},{id:'s2',title:'Two three',body:'b',highlight:''},{id:'s3',title:'Three four',body:'',highlight:''}]};
h = st.history.length;
assert.strictEqual(E.stateCommit(st, d => P.applyTranslate(d, tr, 'en'), {}, 5), true);
assert.strictEqual(st.history.length, h + 1);
assert.strictEqual(st.doc.language, 'en'); assert.strictEqual(st.doc.title, 'Title');
assert.deepStrictEqual(st.doc.slides.map(s => s.id), ids);
assert.strictEqual(st.doc.slides[0].highlight, 'two');
E.stateUndo(st);
assert.strictEqual(st.doc.language, 'pt-BR'); assert.strictEqual(st.doc.title, 'T');
assert.strictEqual(st.doc.slides[0].title, 'Um dois');
// resposta incompleta ou com ids trocados é recusada sem mexer em nada
const copy = JSON.stringify(st.doc);
assert.strictEqual(P.applyTranslate(st.doc, {title: 'x', slides: tr.slides.slice(0, 2)}, 'en'), false);
assert.strictEqual(P.applyTranslate(st.doc, {title: 'x', slides: [{id:'a'},{id:'b'},{id:'c'}]}, 'en'), false);
assert.strictEqual(P.applyOptimize(st.doc, {slides: []}), false);
assert.strictEqual(P.applyOptimize(st.doc, null), false);
assert.strictEqual(JSON.stringify(st.doc), copy);

// otimizar mantém ids/ordem; não mexe em imagem, kind nem design
st.doc.slides[1].image = 'ai-1.png';
const op = {slides: [{id:'s3',title:'C',body:'',highlight:''},{id:'s1',title:'A',body:'x',highlight:''},{id:'s2',title:'B',body:'y',highlight:''}]};
assert.strictEqual(E.stateCommit(st, d => P.applyOptimize(d, op), {}, 9), true);
assert.deepStrictEqual(st.doc.slides.map(s => s.id), ids);
assert.deepStrictEqual(st.doc.slides.map(s => s.title), ['A', 'B', 'C']);
assert.strictEqual(st.doc.slides[1].image, 'ai-1.png');
assert.strictEqual(st.doc.slides[1].design.bg, '#111111');

// capa: aplica no slide 1
assert.strictEqual(P.applyCover(st.doc, {title: 'Você sabia? tudo', body: 'Deslize', highlight: 'tudo'}), true);
assert.deepStrictEqual([st.doc.slides[0].title, st.doc.slides[0].body, st.doc.slides[0].highlight], ['Você sabia? tudo', 'Deslize', 'tudo']);
assert.strictEqual(P.applyCover({slides: []}, {title: 'x'}), false);
""")


@pytestmark_node
def test_limites_de_texto_do_servidor_respeitados_no_cliente():
    _node(_doc() + """
const st = E.newState(doc);
P.applyRewrite(st.doc, 's1', {title: 'x'.repeat(500), body: 'y'.repeat(5000), highlight: ''});
assert.strictEqual(st.doc.slides[0].title.length, 300);
assert.strictEqual(st.doc.slides[0].body.length, 2000);
""")


@pytestmark_node
def test_pedido_de_rewrite_e_mensagens_de_erro():
    _node("""
assert.deepStrictEqual(P.buildRewriteBody('s1', 'melhorar'), {slide_id: 's1', action: 'melhorar'});
assert.deepStrictEqual(P.buildRewriteBody('s1', 'tom', 'viral'), {slide_id: 's1', action: 'tom', tone: 'viral'});
assert.throws(() => P.buildRewriteBody('s1', 'tom', 'bobo'), /Tom inválido/);
assert.throws(() => P.buildRewriteBody('s1', 'livre', null, '   '), /Escreva a instrução/);
assert.throws(() => P.buildRewriteBody('s1', 'livre', null, 'x'.repeat(501)), /500 caracteres/);
assert.strictEqual(P.buildRewriteBody('s1', 'livre', null, '  faça X  ').instruction, 'faça X');
assert.strictEqual(P.buildRewriteBody('s1', 'livre', null, 'x'.repeat(500)).instruction.length, 500);
assert.throws(() => P.buildRewriteBody('', 'melhorar'), /Selecione um slide/);
const srv = 'A chave da Anthropic não está configurada. Adicione ANTHROPIC_API_KEY ao arquivo .env na pasta do app e reinicie.';
// 503: texto EXATO do servidor primeiro, depois a dica
const m = P.aiErrorMessage({status: 503, message: srv});
assert.ok(m.startsWith(srv)); assert.ok(m.length > srv.length);
assert.ok(P.aiErrorMessage({status: 429, message: 'Muitas tentativas.'}).startsWith('Muitas tentativas.'));
assert.strictEqual(P.aiErrorMessage({status: 502, message: 'Falha.'}), 'Falha.');
assert.strictEqual(P.aiErrorMessage(null), 'Erro desconhecido.');
assert.strictEqual(P.isNeedHandleError({status: 422, message: 'Preencha seu @ do Instagram na identidade antes de gerar a legenda.'}), true);
assert.strictEqual(P.isNeedHandleError({status: 422, message: 'Tom de legenda inválido.'}), false);
assert.strictEqual(P.isNeedHandleError({status: 503, message: '@'}), false);
""")


@pytestmark_node
def test_hashtags_cliente_e_paridade_com_o_servidor():
    from carousel.editor_ops import normalize_hashtags
    entradas = [
        ["#Educação", "Carrossel", "carrossel", "  ", "marketing digital", "Ação!", "a", "b", "c", "d"],
        ["#já", "ÀÉÎÕÜ", "x_y", "ça va", "#", "123"],
        [],
    ]
    saida = _node("console.log(JSON.stringify(" + json.dumps(entradas) + ".map(l => P.normalizeHashtags(l))));")
    esperado = [normalize_hashtags(l) for l in entradas]
    assert json.loads(saida) == esperado
    _node("""
assert.deepStrictEqual(P.normalizeHashtags(['#A', 'a', 'b', 'c', 'd', 'e', 'f']), ['a', 'b', 'c', 'd', 'e']);   // até 5
let r = P.addHashtags(['a', 'b'], '#Novo, outra  ZZ');
assert.deepStrictEqual(r.list, ['a', 'b', 'novo', 'outra', 'zz']); assert.strictEqual(r.added, 3);
r = P.addHashtags(['a', 'b', 'c', 'd', 'e'], 'f');
assert.strictEqual(r.added, 0); assert.strictEqual(r.reason, 'limite'); assert.strictEqual(r.list.length, 5);
r = P.addHashtags(['a'], '#A');
assert.strictEqual(r.added, 0); assert.strictEqual(r.reason, 'repetida');
r = P.addHashtags(['a'], '  # ');
assert.strictEqual(r.added, 0); assert.strictEqual(r.reason, 'vazia');
assert.deepStrictEqual(P.removeHashtag(['a', 'b', 'c'], 'b'), ['a', 'c']);
assert.strictEqual(P.captionForCopy('Oi mundo', ['a', 'b']), 'Oi mundo\\n\\n#a #b');
assert.strictEqual(P.captionForCopy('', []), '');
assert.strictEqual(P.captionCountText(1234), '1.234 de 2.200 caracteres');
assert.ok(P.captionCountText(2300).includes('passou do limite'));
""")


@pytestmark_node
def test_legenda_autosave_em_um_passo_com_o_estado_do_editor():
    _node(_doc() + """
const st = E.newState(doc);
assert.strictEqual(E.stateCommit(st, d => P.applyCaption(d, '  Legenda nova  ', ['#Oi', 'oi', 'Tchau']), {}, 1), true);
assert.strictEqual(st.doc.caption, 'Legenda nova');
assert.deepStrictEqual(st.doc.hashtags, ['oi', 'tchau']);
assert.strictEqual(st.dirty, true);
assert.deepStrictEqual(E.buildPutPayload(st.doc, st.version).hashtags, ['oi', 'tchau']);   // vai no PUT
E.stateUndo(st);
assert.strictEqual(st.doc.caption, ''); assert.deepStrictEqual(st.doc.hashtags, []);
""")


@pytestmark_node
def test_identidade_colab_ordem_e_copia():
    _node(_doc() + """
assert.strictEqual(P.normHandle(' @@ana.silva '), 'ana.silva');
assert.strictEqual(P.normHandle('a b'), 'ab');
const st = E.newState(doc);
E.stateCommit(st, d => P.setIdentity(d, {handle: 'bia'}), {}, 1);
assert.deepStrictEqual(st.doc.identity, {name: 'A', handle: 'bia', avatar: null});
E.stateCommit(st, d => P.setCollab(d, {enabled: true, handle: 'cris'}), {}, 2);
assert.deepStrictEqual(st.doc.collab, {enabled: true, name: '', handle: 'cris', avatar: null, mode: 'two_names', scope: 'all'});
// mover: sobe/desce e recusa nas pontas
assert.strictEqual(P.opMoveSlide(st.doc, 's1', -1), false);
assert.strictEqual(P.opMoveSlide(st.doc, 's3', 1), false);
assert.strictEqual(P.opMoveSlide(st.doc, 's2', -1), true);
assert.deepStrictEqual(st.doc.slides.map(s => s.id), ['s2', 's1', 's3']);
// duplicar: clona o slide logo depois, com id novo, sem referência compartilhada
assert.strictEqual(P.opDuplicate(st.doc, 's2', 'nova'), true);
assert.deepStrictEqual(st.doc.slides.map(s => s.id), ['s2', 'nova', 's1', 's3']);
st.doc.slides[1].design.bg = '#000000';
assert.strictEqual(st.doc.slides[0].design.bg, '#111111');
// limite de 20
while (st.doc.slides.length < 20) st.doc.slides.push({id: 'x' + st.doc.slides.length});
assert.strictEqual(P.opDuplicate(st.doc, 's2', 'y'), false);
""")


@pytestmark_node
def test_score_compartilhar_e_idiomas():
    _node("""
assert.strictEqual(P.scoreBars(null), null);
assert.strictEqual(P.scoreAverage(undefined), null);
const sc = {gancho: 90, clareza: 70, curiosidade: 50, valor: 49, cta: 120, comentario: 'x'};
const bars = P.scoreBars(sc);
assert.deepStrictEqual(bars.map(b => b.value), [90, 70, 50, 49, 100]);          // limitado a 0-100
assert.deepStrictEqual(bars.map(b => b.label), ['Gancho', 'Clareza', 'Curiosidade', 'Valor', 'CTA']);
assert.strictEqual(P.scoreAverage(sc), 72);
assert.strictEqual(P.scoreLevel(75), 'alto'); assert.strictEqual(P.scoreLevel(74), 'médio');
assert.strictEqual(P.scoreLevel(49), 'baixo');
assert.strictEqual(P.scoreValueText(72), '72 de 100 (médio)');
assert.strictEqual(P.shareUrl('http://x.com', 'abc123'), 'http://x.com/?carrossel=abc123');
assert.strictEqual(P.shareUrl('http://x.com', null), '');
assert.strictEqual(P.hasVideoSource({image_source: 'print'}), true);
assert.strictEqual(P.hasVideoSource({image_source: 'none', source: {kinds: ['link', 'video']}}), true);
assert.strictEqual(P.hasVideoSource({image_source: 'ai', source: {kinds: ['text']}}), false);
assert.strictEqual(P.hasVideoSource(null), false);
assert.strictEqual(P.languageOptions('pt-BR').length, 6);
assert.strictEqual(P.languageOptions('ja').length, 7);
assert.strictEqual(P.languageByCode('en').label, 'Inglês');
assert.strictEqual(P.initialOf({name: 'bia'}), 'B'); assert.strictEqual(P.initialOf({}), '?');
// "mesmo modo em todos": só marca quando todos concordam
assert.strictEqual(P.commonImageMode(['half', 'half']), 'half');
assert.strictEqual(P.commonImageMode(['half', 'full']), null);
assert.strictEqual(P.commonImageMode([]), null);
""")
