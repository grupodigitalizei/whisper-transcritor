"""Biblioteca de conhecimento: colar mais de 50 links envia todos (até a fila de 200),
em pacotes de 50, em vez de mandar só os primeiros 50 e pedir para reenviar o resto."""
import json
import os
import re
import shutil
import subprocess

import pytest

_RAIZ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node não instalado")


def _submit_add():
    js = open(os.path.join(_RAIZ, "static", "videos-salvos.js"), encoding="utf-8").read()
    ini = js.index("  async function submitAdd()")
    fim = js.index("\n  async function pollSingle()")
    consts = "var BATCH_MAX = 50; var ENVIO_MAX = 200;\n"
    assert "var BATCH_MAX = 50;" in js and "var ENVIO_MAX = 200;" in js
    return consts + js[ini:fim]


def _rodar(n_links, falha_no_pacote=None, colecao=None):
    script = f"const CODIGO = {json.dumps(_submit_add())};\n" + r"""
const vm = require('vm');
const pedidos = [];
const N = %d, FALHA = %s, COL = %s;
const links = Array.from({ length: N }, (_, i) => ({ url: 'https://www.instagram.com/reel/r' + i + '/', platform: 'instagram' }));
const ctx = { console, JSON, Promise, Number,
  S: { add: { mode: 'input', text: 'x', col: COL ? '__new' : '', newCol: COL || '', sending: false } },
  parseLinks: () => ({ valid: links, invalid: [] }),
  api: async (m, path, body) => {
    pedidos.push({ n: body.urls.length, col: body.collection_id || null, nova: body.new_collection || null });
    if (FALHA !== null && pedidos.length === FALHA) throw new Error('rede caiu');
    return { collection_id: COL ? 7 : null,
             results: body.urls.map((u, i) => ({ url: u, status: 'queued', video_id: i })) };
  },
  renderAdd() {}, reloadList: async () => {}, schedulePoll() {}, startTracking() {}, pollBatch() {} };
vm.createContext(ctx);
vm.runInContext(CODIGO + '\nthis.submitAdd = submitAdd;', ctx);
(async () => {
  await ctx.submitAdd();
  const it = (ctx.S.add.items || []);
  console.log(JSON.stringify({ pedidos, fila: it.filter(x => x.status === 'queued').length,
                               fora: it.filter(x => x.status === 'full').length, erro: ctx.S.add.error || null }));
})().catch(e => { console.error(e); process.exit(1); });
""" % (n_links, "null" if falha_no_pacote is None else falha_no_pacote, json.dumps(colecao))
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_120_links_vao_todos_em_pacotes_de_50():
    r = _rodar(120)
    assert [p["n"] for p in r["pedidos"]] == [50, 50, 20]
    assert r["fila"] == 120 and r["fora"] == 0


def test_acima_da_fila_o_resto_fica_marcado_para_reenviar():
    r = _rodar(230)
    assert sum(p["n"] for p in r["pedidos"]) == 200 and r["fila"] == 200 and r["fora"] == 30


def test_colecao_nova_e_criada_uma_vez_e_os_outros_pacotes_entram_nela():
    r = _rodar(75, colecao="Aulas")
    assert r["pedidos"][0] == {"n": 50, "col": None, "nova": "Aulas"}
    assert r["pedidos"][1] == {"n": 25, "col": 7, "nova": None}


def test_falha_no_meio_mostra_o_que_entrou_e_o_que_ficou_de_fora():
    r = _rodar(120, falha_no_pacote=2)
    assert r["fila"] == 50 and r["fora"] == 70 and r["erro"] is None


def test_agrupar_por_colecao_status_autor_e_mes():
    caminho = os.path.join(_RAIZ, "static", "videos-salvos.js")
    script = "const V = require(" + json.dumps(caminho) + ");\n" + r"""
const vids = [
  { id: 1, platform: 'ig', state: 'ready', status: 'pending', author: '@ana', saved_at: Date.UTC(2026, 9, 5) / 1000, category_id: 1 },
  { id: 2, platform: 'tt', state: 'ready', status: 'watched', author: '@ana', saved_at: Date.UTC(2026, 8, 5) / 1000, category_id: null },
  { id: 3, platform: 'ig', state: 'error', status: 'pending', author: '', saved_at: Date.UTC(2026, 9, 9) / 1000, category_id: 1 },
  { id: 4, platform: 'ig', state: 'queued', status: 'pending', author: '@bia', saved_at: Date.UTC(2026, 9, 9) / 1000, category_id: null }];
const cols = [{ id: 7, name: 'Zeta', video_ids: [1, 2] }, { id: 8, name: 'Alfa', video_ids: [2] }];
const g = (by) => V.groupVideos(vids, by, [{ id: 1, name: 'SEO', hue: 10 }], cols).map(x => [x.key, x.name, x.items.map(v => v.id)]);
console.log(JSON.stringify({ col: g('collection'), status: g('status'), autor: g('author'), mes: g('month'), plat: g('platform'),
  cat: g('category'), nada: g('none') }));
"""
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    assert d["col"] == [["c8", "Alfa", [2]], ["c7", "Zeta", [1, 2]], ["_none", "Sem coleção", [3, 4]]]
    assert d["status"] == [["_queue", "Na fila ou processando", [4]], ["_error", "Com erro", [3]],
                           ["pending", "Pendente", [1]], ["watched", "Assistido", [2]]]
    assert d["autor"][0] == ["a:@ana", "@ana", [1, 2]] and d["autor"][-1] == ["_none", "Sem autor", [3]]
    assert [m[0] for m in d["mes"]] == ["2026-10", "2026-09"] and d["mes"][0][2] == [1, 3, 4]
    assert d["plat"][0][2] == [1, 3, 4] and d["cat"][0][1] == "SEO"
    assert d["nada"] == [["all", "", [1, 2, 3, 4]]]


def _trecho(ini, fim):
    js = open(os.path.join(_RAIZ, "static", "videos-salvos.js"), encoding="utf-8").read()
    return js[js.index(ini):js.index(fim)]


def _bulk_max_do_js():
    """A linha de verdade do JS (não um valor colado no teste): mudar o bloco quebra o teste."""
    js = open(os.path.join(_RAIZ, "static", "videos-salvos.js"), encoding="utf-8").read()
    m = re.search(r"^  var BULK_MAX = (\d+);", js, re.M)
    assert m, "BULK_MAX sumiu de videos-salvos.js"
    return f"var BULK_MAX = {m.group(1)};\n"


def test_bloco_do_front_cabe_no_teto_do_servidor():
    """Revisão volta 15: um BULK_MAX maior que VSBulk.ids fazia "Selecionar todos" dar 422."""
    py = open(os.path.join(_RAIZ, "whisper-app.py"), encoding="utf-8").read()
    teto = int(re.search(r"class VSBulk\(BaseModel\):.*?ids: list\[int\] = Field\(.*?max_length=(\d+)\)", py, re.S).group(1))
    assert _bulk_max_do_js() == f"var BULK_MAX = {teto};\n"


def test_selecionar_mais_de_1000_vai_em_blocos_e_soma_o_resultado():
    codigo = _bulk_max_do_js() + _trecho("  async function runBulk(", "\n  async function patchVideo(")
    script = f"const CODIGO = {json.dumps(codigo)};\n" + r"""
const vm = require('vm');
const pedidos = []; const avisos = [];
const ctx = { console, JSON, Promise, Object,
  S: { bulkBusy: false, sel: {}, videos: [], categories: [], collections: [] },
  api: async (m, path, body) => {
    if (path !== '/bulk') return { videos: [], categories: [], collections: [] };
    pedidos.push(body.ids.length);
    return { done: body.ids.slice(1), failed: [{ id: body.ids[0], detail: 'Vídeo não encontrado.' }] };
  },
  plural: (n, a, b) => n + ' ' + (n === 1 ? a : b), toast: (m, t) => avisos.push([m, t]),
  renderBulk() {}, render() {}, schedulePoll() {} };
vm.createContext(ctx);
vm.runInContext(CODIGO + '\nthis.runBulk = runBulk;', ctx);
(async () => {
  await ctx.runBulk(Array.from({ length: 2500 }, (_, i) => i + 1), 'patch', { patch: { status: 'watched' } }, 'Status alterado');
  console.log(JSON.stringify({ pedidos, avisos }));
})().catch(e => { console.error(e); process.exit(1); });
"""
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    assert d["pedidos"] == [1000, 1000, 500]
    assert d["avisos"] == [["Status alterado: 2497 vídeos. 3 não deram: Vídeo não encontrado.", "error"]]


def test_equipe_nao_ve_criar_categoria_na_barra_de_lote():
    codigo = _trecho("  function renderBulk()", "\n  async function runBulk(")
    script = f"const CODIGO = {json.dumps(codigo)};\n" + r"""
const vm = require('vm');
const rodar = (role) => {
  const opcoes = [];
  const ctx = { console, Object, String, Number, Array,
    S: { role, view: 'library', bulkBusy: false, categories: [{ id: 1, name: 'SEO' }], collections: [] },
    refs: { bulk: { hidden: true }, main: null }, selIds: () => [1], videoById: () => ({ id: 1, state: 'ready' }),
    isAdmin: () => role === 'admin', clear() {}, add() {}, clearSel() {}, plural: (n) => String(n), STATUS: { pending: 'Pendente' },
    h: (tag, attrs) => { if (tag === 'option') opcoes.push(attrs.value); return {}; } };
  vm.createContext(ctx);
  vm.runInContext(CODIGO + '\nrenderBulk();', ctx);
  return opcoes;
};
console.log(JSON.stringify({ admin: rodar('admin'), equipe: rodar('public') }));
"""
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    assert "__new" in d["admin"] and "1" in d["admin"]
    assert "__new" not in d["equipe"] and "1" in d["equipe"] and "none" in d["equipe"]


def test_bloco_do_meio_falha_e_o_aviso_conta_o_que_ja_foi_feito():
    """Revisão volta 14: com o 2º bloco recusado, os 1000 já apagados sumiam do aviso e
    continuavam na tela e na seleção."""
    codigo = _bulk_max_do_js() + _trecho("  async function runBulk(", "\n  async function patchVideo(")
    script = f"const CODIGO = {json.dumps(codigo)};\n" + r"""
const vm = require('vm');
const avisos = []; let gets = 0; let posts = 0;
const ids = Array.from({ length: 2500 }, (_, i) => i + 1);
const sel = {}; ids.forEach(id => { sel[id] = true; });
const ctx = { console, JSON, Promise, Object,
  S: { bulkBusy: false, sel, videos: ['velho'], categories: [], collections: [] },
  api: async (m, path, body) => {
    if (path !== '/bulk') { gets++; return { videos: ['novo'], categories: [], collections: [] }; }
    posts++;
    if (posts === 2) throw new Error('Muitos pedidos');
    return { done: body.ids, failed: [] };
  },
  plural: (n, a, b) => n + ' ' + (n === 1 ? a : b), toast: (m, t) => avisos.push([m, t]),
  renderBulk() {}, render() {}, schedulePoll() {} };
vm.createContext(ctx);
vm.runInContext(CODIGO + '\nthis.runBulk = runBulk;', ctx);
(async () => {
  await ctx.runBulk(ids, 'delete', {}, 'Excluídos');
  console.log(JSON.stringify({ posts, gets, avisos, videos: ctx.S.videos, sel: Object.keys(ctx.S.sel).length, busy: ctx.S.bulkBusy }));
})().catch(e => { console.error(e); process.exit(1); });
"""
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    assert d["posts"] == 2 and d["gets"] == 1 and d["videos"] == ["novo"] and d["busy"] is False
    assert d["sel"] == 1500
    assert d["avisos"] == [["Excluídos: 1000 vídeos antes do erro. Muitos pedidos", "error"]]
