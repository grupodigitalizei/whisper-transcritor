"""Biblioteca de conhecimento com mil vídeos: a tela travava porque cada clique (marcar um
card, "Selecionar todos"), cada filtro e o poll de 3 s redesenhavam os mil cards (20 mil nós
no DOM), e as contagens dos filtros testavam cada tag contra cada vídeo. Estes testes rodam os
trechos do JS no node, com o mínimo de DOM falso."""
import json
import os
import shutil
import subprocess

import pytest

_RAIZ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node não instalado")


def _js():
    return open(os.path.join(_RAIZ, "static", "videos-salvos.js"), encoding="utf-8").read()


def _trecho(ini, fim):
    js = _js()
    return js[js.index(ini):js.index(fim, js.index(ini))]


def _rodar(codigo, corpo):
    script = f"const CODIGO = {json.dumps(codigo)};\nconst vm = require('vm');\n" + corpo
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_cards_entram_em_partes_e_o_resto_chega_com_a_rolagem():
    codigo = _trecho("  var PARTE = ", "\n  function coverImg(")
    d = _rodar(codigo, r"""
const obs = [];
class IO { constructor(cb) { this.cb = cb; obs.push(this); } observe() {} disconnect() { this.off = true; } }
const dest = { filhos: 0, appendChild(fr) { this.filhos += fr.n; } };
const depois = { marcas: 0 };
const ctx = { Math, S: { lim: {} }, maisObs: [], IntersectionObserver: IO,
  document: { createDocumentFragment: () => ({ n: 0, appendChild() { this.n++; } }) },
  h: () => ({ remove() { depois.marcas--; } }), add: () => { depois.marcas++; } };
vm.createContext(ctx);
vm.runInContext(CODIGO + '\nthis.emPartes = emPartes;', ctx);
const itens = Array.from({ length: 300 }, (_, i) => i);
ctx.emPartes('all', itens, dest, () => ({}), depois);
const r = { inicio: dest.filhos, marcas: depois.marcas };
obs[0].cb([{ isIntersecting: true }]);
r.depois1 = dest.filhos;
obs[0].cb([{ isIntersecting: true }]);
r.depois2 = dest.filhos; r.marcasFim = depois.marcas; r.desligado = !!obs[0].off; r.lim = ctx.S.lim.all;
// um redesenho (poll) mantém o que já foi rolado
const dest2 = { filhos: 0, appendChild(fr) { this.filhos += fr.n; } };
ctx.emPartes('all', itens, dest2, () => ({}), depois);
r.redesenho = dest2.filhos;
// sem IntersectionObserver vai tudo de uma vez
ctx.IntersectionObserver = undefined; ctx.S.lim = {};
const dest3 = { filhos: 0, appendChild(fr) { this.filhos += fr.n; } };
vm.runInContext('this.emPartes = emPartes;', ctx);
ctx.emPartes('all', itens, dest3, () => ({}), depois);
r.semIO = dest3.filhos;
console.log(JSON.stringify(r));
""")
    assert d["inicio"] == 120 and d["marcas"] == 1
    assert d["depois1"] == 240 and d["depois2"] == 300
    assert d["marcasFim"] == 0 and d["desligado"] is True and d["lim"] == 300
    assert d["redesenho"] == 300
    assert d["semIO"] == 300


def test_marcar_nao_redesenha_a_biblioteca():
    codigo = (_trecho("  function nMarcados(ids)", "\n\n  /** Põe os cards")
              + _trecho("  function toggleSel(id, e)", "\n  function renderBulk()"))
    d = _rodar(codigo, r"""
let renders = 0, bulks = 0;
function el(id, linha) {
  const cls = new Set(), at = { 'data-vid': String(id) };
  if (linha) at.role = 'row';
  const cx = { checked: false }, card = linha ? null : { at: { 'data-title': 'V' + id },
    setAttribute(k, v) { this.at[k] = v; }, getAttribute(k) { return this.at[k]; } };
  return { cls, at, cx, card, classList: { toggle: (c, on) => on ? cls.add(c) : cls.delete(c) },
    getAttribute: k => at[k], setAttribute: (k, v) => { at[k] = v; },
    querySelector: s => s.indexOf('input') === 0 ? cx : card };
}
const els = [el(1), el(2), el(3, true)];
const grupo = { checked: false, indeterminate: false };
const ctx = { Number, Object,
  S: { view: 'library', loaded: true, sel: {}, lastSel: null, order: [1, 2, 3], selCx: [[grupo, [1, 2, 3]]] },
  refs: { body: { querySelectorAll: () => els } },
  render: () => { renders++; }, renderBulk: () => { bulks++; },
  selIds: () => Object.keys(ctx.S.sel).map(Number) };
vm.createContext(ctx);
vm.runInContext(CODIGO + '\nthis.toggleSel = toggleSel; this.selectMany = selectMany; this.clearSel = clearSel;', ctx);
ctx.toggleSel(1);
const r = { renders, bulks, sel1: els[0].cls.has('is-sel'), cx1: els[0].cx.checked, rot1: els[0].card.at['aria-label'],
            rot2: els[1].card.at['aria-label'], grupoInd: grupo.indeterminate };
ctx.selectMany([1, 2, 3], true);
r.linhaSel = els[2].at['aria-selected']; r.grupoTodos = grupo.checked;
ctx.clearSel();
r.rotFim = els[0].card.at['aria-label']; r.selFim = els[0].cls.has('is-sel'); r.rendersFim = renders; r.bulksFim = bulks;
ctx.S.view = 'collections'; ctx.toggleSel(2); r.foraDaBiblioteca = renders;
console.log(JSON.stringify(r));
""")
    assert d["renders"] == 0 and d["bulks"] == 1
    assert d["sel1"] is True and d["cx1"] is True
    assert d["rot1"] == "Desmarcar V1" and d["rot2"] == "Selecionar V2" and d["grupoInd"] is True
    assert d["linhaSel"] == "true" and d["grupoTodos"] is True
    assert d["rotFim"] == "Abrir V1" and d["selFim"] is False and d["rendersFim"] == 0 and d["bulksFim"] == 3
    assert d["foraDaBiblioteca"] == 1          # fora da biblioteca, redesenha como antes


def test_poll_sem_novidade_nao_redesenha():
    codigo = _trecho("  function schedulePoll()", "\n  // ─")
    d = _rodar(codigo, r"""
let renders = 0, timers = [], resposta;
const v = (id, state) => ({ id, state });
const ctx = { JSON, Object,
  S: { videos: [v(1, 'processing'), v(2, 'ready')], categories: [], collections: [], query: '', openId: null },
  POLL_MS: 3000, pollT: null, clearTimeout() {}, setTimeout: (fn) => { timers.push(fn); return 1; },
  api: async () => JSON.parse(JSON.stringify(resposta)), render: () => { renders++; },
  runSearch() {}, videoById: () => null, openDetail() {} };
vm.createContext(ctx);
vm.runInContext(CODIGO + '\nthis.schedulePoll = schedulePoll;', ctx);
(async () => {
  resposta = { videos: ctx.S.videos, categories: [], collections: [] };
  ctx.schedulePoll(); await timers.shift()();
  const igual = renders;
  resposta = { videos: [v(1, 'ready'), v(2, 'ready')], categories: [], collections: [] };
  await timers.shift()();
  console.log(JSON.stringify({ igual, mudou: renders, estado: ctx.S.videos[0].state, parou: timers.length === 0 }));
})().catch(e => { console.error(e); process.exit(1); });
""")
    assert d["igual"] == 0 and d["mudou"] == 1 and d["estado"] == "ready"
    assert d["parou"] is True                  # nada mais processando: o poll para


def test_contagem_dos_filtros_igual_a_conta_um_a_um():
    """A contagem em uma passada (chaves por vídeo) tem de dar o mesmo que testar cada opção
    contra cada vídeo — inclusive com tag repetida no mesmo vídeo e com "Últimos N dias"."""
    caminho = os.path.join(_RAIZ, "static", "videos-salvos.js")
    js = _js()
    ini = js.index("    var facet = function (sem, opts, chaves) {")
    fim = js.index("    var vids = S.videos;", ini)
    facet = js[ini:fim]
    assert "cont[k] = (cont[k] || 0) + 1" in facet
    d = _rodar(facet, r"""
const V = require(""" + json.dumps(caminho) + r""");
const agora = Date.now() / 1000;
const vids = [
  { id: 1, platform: 'ig', status: 'pending', author: '@a', category_id: 3, tags: ['x', 'y', 'x'], tools: ['n8n'], saved_at: agora - 2 * 86400 },
  { id: 2, platform: 'tt', status: 'watched', author: '', category_id: null, tags: ['y'], tools: [], saved_at: agora - 40 * 86400 },
  { id: 3, platform: 'ig', status: 'pending', author: '@a', category_id: 3, tags: [], tools: ['n8n', 'make'], saved_at: agora - 100 * 86400 }];
const ctx = { f: V.emptyFilters(), base: () => vids };
vm.createContext(ctx);
vm.runInContext(CODIGO + '\nthis.facet = facet;', ctx);
const uniq = a => (a || []).filter((x, i, t) => t.indexOf(x) === i);
// 'platforms' não reordena; 'tags' ordena por contagem (como na tela)
const conta = (sem, opts, chaves) => ctx.facet(sem, opts.map(v => ({ v, label: String(v) })), chaves).map(o => [o.v, o.n]);
console.log(JSON.stringify({
  tags: conta('tags', ['x', 'y', 'z'], v => uniq(v.tags)),
  cat: conta('platforms', [3, 'none'], v => [v.category_id == null ? 'none' : v.category_id]),
  data: conta('platforms', ['7', '30', '90'], v => { const d = V.daysAgo(v.saved_at); return ['7', '30', '90'].filter(x => d <= Number(x)); }),
  autor: conta('platforms', ['@a'], v => v.author ? [v.author] : []),
}));
""")
    assert d["tags"] == [["y", 2], ["x", 1]]                 # "z" (zero) sai; x repetida conta 1
    assert d["cat"] == [[3, 2], ["none", 1]]
    assert d["data"] == [["7", 1], ["30", 1], ["90", 2]]
    assert d["autor"] == [["@a", 2]]
