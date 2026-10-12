"""Painel do editor v2 (Slide · Design · IA · Legenda · Fonte) e vista compartilhada:
análise estática + testes Node das funções puras de static/carousel-editor-panels.js.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "carousel-editor-panels.js")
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
    assert "root.CarEditorPanels = {" in js
    assert "CarCore.register('share'," in js


def test_sem_innerhtml_nem_html_cru():
    js = _sem_comentarios(_ler("static/carousel-editor-panels.js"))
    for proibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert proibido not in js, proibido


def test_cinco_abas_com_tablist_e_setas():
    js = _ler("static/carousel-editor-panels.js")
    assert "[['slide', 'Slide'], ['design', 'Design'], ['ia', 'IA'], ['legenda', 'Legenda'], ['fonte', 'Fonte']]" in js
    assert "role: 'tablist'" in js and "role: 'tab'" in js and "role: 'tabpanel'" in js
    assert "ArrowRight" in js and "aria-selected" in js


def test_textos_do_handoff():
    js = _ler("static/carousel-editor-panels.js")
    for txt in ("Tipo do slide", "Palavra em destaque", "Imagem do slide", "Gerar com IA", "Enviar foto", "Da galeria",
                "Remover", "Descrição usada pela IA", "Estilo · carrossel inteiro", "Pouco contraste entre texto e fundo",
                "Usar este formato em todos os slides", "Gerenciar identidades", "Mostrar nome e @ nos slides",
                "Idioma do carrossel", "Voltar ao design original do estilo", "Neste slide", "Tom do carrossel",
                "Pedido livre", "Aplicar neste slide", "Capas alternativas", "Criar 3 capas alternativas",
                "Otimizar carrossel", "Gerar com IA", "Copiar legenda + hashtags", "Limite de 5 atingido",
                "Buscar na transcrição…", "Usar no slide ", "Baixar .txt", "Como foi gerado", "Duplicar para mim",
                "Baixar .zip", "somente leitura", "Prévia: é assim que quem recebe o link vê o carrossel."):
        assert txt in js, txt


def test_chama_so_rotas_que_existem_no_backend():
    js = _ler("static/carousel-editor-panels.js")
    app = _ler("whisper-app.py")
    for sufixo in ("/ai/rewrite", "/ai/translate", "/ai/covers", "/ai/optimize", "/ai/caption",
                   "/images/generate", "/assets", "/fonte"):
        assert sufixo in js, sufixo
        assert f'"/{{cid}}{sufixo}"' in app, sufixo
    assert "/api/carousel-share/" in js and "/copy" in js and "/export?fmt=zip" in js


def test_faixas_dos_controles_batem_com_o_schema():
    js = _ler("static/carousel-editor-panels.js")
    schema = _ler("carousel/schema.py")
    look = schema[schema.index("class Look"):schema.index("class Carousel(")]
    for chave, lo, hi in (("titleSize", 40, 140), ("bodySize", 20, 64), ("gap", 0, 80)):
        assert re.search(rf"\['{chave}', '[^']+', {lo}, {hi},", js), chave
        assert re.search(rf"{chave}: int \| None = Field\(None, ge={lo}, le={hi}\)", look), chave


# ── Node: funções puras ──────────────────────────────────────────────────────
_PRELUDIO = f"const P = require({json.dumps(_JS)});\nconst assert = require('assert');\n"
pytestmark_node = pytest.mark.skipif(_NODE is None, reason="node não instalado")


def _node(corpo):
    r = subprocess.run([_NODE, "-e", _PRELUDIO + corpo], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


_DOC = ("const doc = () => ({title:'T',language:'pt-BR',caption:'',hashtags:[],"
        "slides:[{id:'a',title:'Um',body:'',highlight:''},{id:'b',title:'Dois',body:'x',highlight:''}]});\n")


@pytestmark_node
def test_node_sintaxe():
    r = subprocess.run([_NODE, "--check", _JS], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytestmark_node
def test_aplicar_resultados_da_ia():
    _node(_DOC + """
let d = doc();
assert.ok(P.applyRewrite(d, 'a', {title:'Novo gancho', body:'b', highlight:'gancho'}));
assert.strictEqual(d.slides[0].highlight, 'gancho');
assert.ok(P.applyRewrite(d, 'a', {title:'Sem', body:'', highlight:'nada'}));
assert.strictEqual(d.slides[0].highlight, '');                       // destaque fora do título cai
assert.strictEqual(P.applyRewrite(d, 'zz', {title:'x'}), false);
d = doc();
assert.strictEqual(P.applyOptimize(d, {slides:[{id:'a',title:'A',body:'',highlight:''}]}), false);  // incompleto
assert.ok(P.applyOptimize(d, {slides:[{id:'b',title:'B2',body:'',highlight:''},{id:'a',title:'A2',body:'',highlight:''}]}));
assert.deepStrictEqual(d.slides.map(s => s.title), ['A2','B2']);   // mantém a ordem do carrossel
assert.ok(P.applyTranslate(d, {title:'Title', slides:[{id:'a',title:'One',body:'',highlight:''},{id:'b',title:'Two',body:'',highlight:''}]}, 'en'));
assert.strictEqual(d.language, 'en'); assert.strictEqual(d.title, 'Title');
assert.ok(P.applyCover(d, {title:'Capa nova', body:'', highlight:'nova'}));
assert.strictEqual(d.slides[0].title, 'Capa nova');
""")


@pytestmark_node
def test_pedido_livre_valida():
    _node("""
assert.throws(() => P.buildRewriteBody('a', 'livre', null, '   '));
assert.throws(() => P.buildRewriteBody('a', 'livre', null, 'x'.repeat(501)));
assert.deepStrictEqual(P.buildRewriteBody('a', 'livre', null, ' faça X '), {slide_id:'a', action:'livre', instruction:'faça X'});
assert.deepStrictEqual(P.buildRewriteBody('a', 'melhorar'), {slide_id:'a', action:'melhorar'});
""")


@pytestmark_node
def test_hashtags_maximo_5_sem_acento_e_sem_repetir():
    _node("""
assert.deepStrictEqual(P.normalizeHashtags(['#Saúde','saude','Sono!','a','b','c','d']), ['saude','sono','a','b','c']);
let r = P.addHashtags(['a','b'], '#Bem-Estar  c');
assert.deepStrictEqual(r.list, ['a','b','bemestar','c']); assert.strictEqual(r.added, 2);
r = P.addHashtags(['a'], 'a'); assert.strictEqual(r.reason, 'repetida');
r = P.addHashtags(['a','b','c','d','e'], 'f'); assert.strictEqual(r.reason, 'limite');
r = P.addHashtags([], '  '); assert.strictEqual(r.reason, 'vazia');
assert.deepStrictEqual(P.removeHashtag(['a','b'], 'a'), ['b']);
const d = {}; P.applyCaption(d, ' x '.repeat(1000), ['#a','b']);
assert.strictEqual(d.caption.length, 2200); assert.deepStrictEqual(d.hashtags, ['a','b']);
assert.strictEqual(P.captionForCopy('Legenda', ['a','b']), 'Legenda\\n\\n#a #b');
assert.strictEqual(P.thousands(2200), '2.200');
""")


@pytestmark_node
def test_fonte_busca_minutagem_e_metadados():
    _node("""
assert.deepStrictEqual(P.matchSegment('Primeiro hábito: horário fixo', 'HORÁRIO'), {pre:'Primeiro hábito: ', mid:'horário', post:' fixo'});
assert.strictEqual(P.matchSegment('abc', 'z'), null);
assert.deepStrictEqual(P.matchSegment('abc', ''), {pre:'abc', mid:'', post:''});
assert.strictEqual(P.transcriptText([{start:0,text:'Oi'},{start:65,text:'Tchau'}]), '[0:00] Oi\\n[1:05] Tchau');
assert.strictEqual(P.transcriptText([], 'só texto'), 'só texto');
let m = P.sourceMeta({type:'link', platform:'Instagram', original_author:'ana', duration_sec:58});
assert.deepStrictEqual(m.slice(0,3), [['Plataforma','Instagram'],['Perfil original','@ana'],['Duração','0:58']]);
m = P.sourceMeta({type:'video', file_name:'a.mp4', file_size: 12.1*1024*1024});
assert.deepStrictEqual(m[1], ['Tamanho','12,1 MB']);
m = P.sourceMeta({type:'text', text:'abc'});
assert.deepStrictEqual(m[0], ['Tamanho','3 caracteres']);
assert.strictEqual(P.langName('pt'), 'Português');
""")
