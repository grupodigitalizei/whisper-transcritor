"""Biblioteca de conhecimento: colar mais de 50 links envia todos (até a fila de 200),
em pacotes de 50, em vez de mandar só os primeiros 50 e pedir para reenviar o resto."""
import json
import os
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
