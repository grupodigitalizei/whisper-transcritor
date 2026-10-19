"""O JS do login por contas RODANDO (node + DOM falso), não só lido como texto.

Cobre o que a revisão cobrou (rodada 1):
  - common.js: o embrulho de fetch põe o X-WT-CSRF só na mesma origem, renova
    o token uma vez num 403 de CSRF e repete; e um 401 de /api/ leva ao login
    (antes a tela congelava quando a sessão caía em outro aparelho);
  - auth.js: passado o prazo do desafio, a etapa do código volta para a senha
    (antes a pessoa digitava códigos certos recusados sem fim); recarregar
    /redefinir-senha não perde o token (antes: "Link incompleto. Peça um novo."
    com o link ainda válido);
  - usuarios.js: depois de uma ação, o foco volta para a linha (antes caía no
    <body>).
"""
import json
import re
import os
import shutil
import subprocess

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node não instalado")


def _ler(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _node(script):
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.stdout[-2000:], r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


# ── common.js: o embrulho de fetch ───────────────────────────────────────
def _embrulho_csrf():
    js = _ler("static/js/common.js")
    ini = js.index("(function () {")
    fim = js.index("})();", ini) + len("})();")
    return js[ini:fim]


_PRELUDIO_COMMON = r"""
const vm = require('vm');
function montar(respostas) {
  const chamadas = [], trocas = [];
  const ctx = {
    URL, Headers, Request, Response, FormData, URLSearchParams, Blob, setTimeout, console,
    document: { cookie: 'wt_csrf=tok1' },
  };
  ctx.window = {
    location: { href: 'https://app.test/transcricoes', origin: 'https://app.test',
                replace: (u) => trocas.push(u) },
    fetch: async (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      const h = new Headers((init && init.headers) || (input instanceof Request ? input.headers : {}));
      let corpo = null;
      if (input instanceof Request) { try { corpo = await input.clone().text(); } catch (e) { corpo = '<usado>'; } }
      else if (init && typeof init.body === 'string') corpo = init.body;
      chamadas.push({ url, metodo: (init && init.method) || (input instanceof Request ? input.method : 'GET'),
                      csrf: h.get('X-WT-CSRF'), corpo });
      const r = respostas(url, chamadas.length, ctx);
      return new Response(JSON.stringify(r.json || {}), { status: r.status || 200,
        headers: { 'content-type': 'application/json' } });
    },
  };
  vm.createContext(ctx);
  vm.runInContext(CODIGO, ctx);
  return { f: ctx.window.fetch, chamadas, trocas, ctx };
}
"""


def _rodar_common(corpo):
    return _node(f"const CODIGO = {json.dumps(_embrulho_csrf())};\n" + _PRELUDIO_COMMON
                 + "(async () => {\n" + corpo + "\n})().catch(e => { console.error(e); process.exit(1); });")


def test_embrulho_poe_o_token_so_na_mesma_origem_e_nao_em_get():
    r = _rodar_common(r"""
      const { f, chamadas } = montar(() => ({ status: 200 }));
      await f('/api/conta/nome', { method: 'POST', body: '{"nome":"a"}' });
      await f('https://outro.site/api/x', { method: 'POST', body: 'x' });
      await f('/api/history');
      await f(new Request('https://app.test/api/rename/a', { method: 'POST', body: 'corpo-req' }));
      console.log(JSON.stringify(chamadas.map(c => [c.url, c.csrf, c.corpo])));
    """)
    assert r[0] == ["/api/conta/nome", "tok1", '{"nome":"a"}']
    assert r[1] == ["https://outro.site/api/x", None, "x"]          # nunca para outro host
    assert r[2] == ["/api/history", None, None]
    assert r[3] == ["https://app.test/api/rename/a", "tok1", "corpo-req"]


def test_embrulho_renova_uma_vez_no_403_de_csrf_e_repete_com_o_token_novo():
    r = _rodar_common(r"""
      const { f, chamadas } = montar((url, n, ctx) => {
        if (url === '/api/auth/csrf') { ctx.document.cookie = 'wt_csrf=tok2'; return { status: 200 }; }
        if (n === 1) return { status: 403, json: { detail: 'Requisição inválida (CSRF). Recarregue a página.' } };
        return { status: 200, json: { ok: true } };
      });
      const resp = await f('/api/conta/nome', { method: 'POST', body: 'b' });
      const req = await f(new Request('https://app.test/api/x', { method: 'POST', body: 'rq' }));
      console.log(JSON.stringify({ status: resp.status, req: req.status,
        chamadas: chamadas.map(c => [c.url, c.csrf, c.corpo]) }));
    """)
    assert r["status"] == 200
    assert r["chamadas"][:3] == [["/api/conta/nome", "tok1", "b"], ["/api/auth/csrf", None, None],
                                 ["/api/conta/nome", "tok2", "b"]]
    assert r["chamadas"][3] == ["https://app.test/api/x", "tok2", "rq"]


def test_embrulho_nao_entra_em_laco_quando_a_renovacao_falha():
    r = _rodar_common(r"""
      const { f, chamadas } = montar((url) => url === '/api/auth/csrf'
        ? { status: 401, json: { detail: 'Não autenticado' } }
        : { status: 403, json: { detail: 'Requisição inválida (CSRF). Recarregue a página.' } });
      const resp = await f('/api/conta/nome', { method: 'POST', body: 'b' });
      console.log(JSON.stringify({ status: resp.status, n: chamadas.length }));
    """)
    assert r == {"status": 403, "n": 2}


def test_401_de_api_da_mesma_origem_leva_ao_login_inclusive_em_get():
    r = _rodar_common(r"""
      const casos = {};
      for (const [url, metodo] of [['/api/history', 'GET'], ['/api/conta/nome', 'POST'],
                                   ['/api/auth/2fa', 'POST'], ['/api/auth/login', 'POST'],
                                   ['https://outro.site/api/x', 'GET'], ['/static/x.js', 'GET']]) {
        const { f, trocas } = montar(() => ({ status: 401, json: { detail: 'Não autenticado' } }));
        const resp = await f(url, { method: metodo, body: metodo === 'GET' ? undefined : 'b' });
        casos[url] = [resp.status, trocas];
      }
      console.log(JSON.stringify(casos));
    """)
    assert r["/api/history"] == [401, ["/login"]]                  # o auto-sync é GET
    assert r["/api/conta/nome"] == [401, ["/login"]]
    assert r["/api/auth/2fa"] == [401, []]                         # 401 aqui é "código errado"
    assert r["/api/auth/login"] == [401, []]
    assert r["https://outro.site/api/x"] == [401, []]
    assert r["/static/x.js"] == [401, []]


# ── auth.js com DOM falso ────────────────────────────────────────────────
_PRELUDIO_AUTH = r"""
const vm = require('vm');
function montarAuth({ tela, search = '', storage = {}, respostas, ids = [] }) {
  const els = {}, chamadas = [], timers = [], trocas = [];
  let relogio = 1000;
  function el(id) {
    if (!els[id]) {
      const h = {};
      els[id] = {
        id, value: '', textContent: '', hidden: false, disabled: false, className: '', title: '',
        type: 'text', dataset: {}, attrs: {},
        setAttribute(k, v) { this.attrs[k] = String(v); }, removeAttribute(k) { delete this.attrs[k]; },
        getAttribute(k) { return this.attrs[k]; },
        addEventListener(t, fn) { (h[t] = h[t] || []).push(fn); },
        async disparar(t) { for (const fn of h[t] || []) await fn({ preventDefault() {}, persisted: false }); },
        focus() { doc.activeElement = this; }, select() {}, click() {},
        classList: { toggle() {}, add() {}, remove() {} },
      };
    }
    return els[id];
  }
  ids.forEach(el);
  const docH = {}, winH = {};
  const doc = {
    readyState: 'complete', activeElement: null, title: '', visibilityState: 'visible',
    body: { dataset: { tela } },
    getElementById: (id) => el(id),
    querySelectorAll: () => [],
    addEventListener(t, fn) { (docH[t] = docH[t] || []).push(fn); },
  };
  // O prazo do desafio é medido no relógio de PAREDE (Date.now): o teste
  // controla o tempo por aqui, como o sistema que dorme e acorda.
  const RealDate = Date;
  class FakeDate extends RealDate { static now() { return relogio; } }
  const sess = Object.assign({}, storage);
  const ctx = {
    URLSearchParams, JSON, console, Promise, Date: FakeDate, Uint8Array,
    crypto: globalThis.crypto,
    document: doc,
    sessionStorage: { getItem: (k) => (k in sess ? sess[k] : null), setItem: (k, v) => { sess[k] = String(v); },
                      removeItem: (k) => { delete sess[k]; } },
    history: { replaceState: (a, b, u) => trocas.push(['replaceState', u]) },
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeout: (i) => { if (timers[i - 1]) timers[i - 1].fn = null; },
    fetch: async (url, init) => {
      const corpo = JSON.parse(init.body);
      chamadas.push([url, corpo]);
      const r = respostas(url, corpo);
      return { ok: r.status === 200, status: r.status, json: async () => r.json };
    },
  };
  ctx.window = { location: { search, pathname: '/' + tela, hash: '', replace: (u) => trocas.push(['replace', u]),
                             reload() {} }, crypto: globalThis.crypto,
                 addEventListener(t, fn) { (winH[t] = winH[t] || []).push(fn); },
                 performance: { now: () => relogio } };
  ctx.performance = ctx.window.performance;
  vm.createContext(ctx);
  vm.runInContext(CODIGO, ctx);
  return { els: (id) => el(id), chamadas, timers, trocas, sess, doc,
           avancar: (ms) => { relogio += ms; },
           evento: async (alvo, t) => {
             for (const fn of ((alvo === 'doc' ? docH : winH)[t] || [])) await fn({ persisted: false });
           } };
}
const espera = () => new Promise(r => setImmediate(r));
"""


def _rodar_auth(corpo):
    return _node(f"const CODIGO = {json.dumps(_ler('static/contas/auth.js'))};\n" + _PRELUDIO_AUTH
                 + "(async () => {\n" + corpo + "\n})().catch(e => { console.error(e); process.exit(1); });")


_LOGIN_2FA = r"""
  const t = montarAuth({ tela: 'login', respostas: (url) => url === '/api/auth/login'
      ? { status: 200, json: { precisa_2fa: true, desafio: 'D1', minutos: 5 } }
      : { status: 401, json: { detail: 'Código inválido ou expirado.' } } });
  t.els('login-email').value = 'ana@teste.local';
  t.els('login-senha').value = 'senha-forte-1234';
  await t.els('form-senha').disparar('submit'); await espera();
"""


def test_desafio_vencido_volta_para_a_senha_sem_mandar_o_codigo():
    r = _rodar_auth(_LOGIN_2FA + r"""
      const naEtapa2 = t.els('etapa-codigo').hidden === false && t.els('etapa-senha').hidden === true;
      t.avancar(5 * 60 * 1000 + 1);
      t.els('codigo-2fa').value = '123456';
      await t.els('form-codigo').disparar('submit'); await espera();
      console.log(JSON.stringify({ naEtapa2, urls: t.chamadas.map(c => c[0]),
        senhaVisivel: t.els('etapa-senha').hidden === false, msg: t.els('msg-senha').textContent }));
    """)
    assert r["naEtapa2"] is True
    assert r["urls"] == ["/api/auth/login"]                     # o código nem foi mandado
    assert r["senhaVisivel"] is True
    assert r["msg"] == "O tempo para digitar o código acabou. Entre de novo com e-mail e senha."


def test_relogio_do_desafio_volta_sozinho_e_401_no_prazo_fica_no_codigo():
    r = _rodar_auth(_LOGIN_2FA + r"""
      const relogio = t.timers.find(x => x.ms === 5 * 60 * 1000);
      // dentro do prazo, 401 é código errado: continua na etapa do código
      t.els('codigo-2fa').value = '000000';
      await t.els('form-codigo').disparar('submit'); await espera();
      const ficou = t.els('etapa-codigo').hidden === false;
      relogio.fn();                                        // o prazo passou com a tela parada
      console.log(JSON.stringify({ temRelogio: !!relogio, ficou,
        voltou: t.els('etapa-senha').hidden === false, msg: t.els('msg-senha').textContent }));
    """)
    assert r["temRelogio"] and r["ficou"] and r["voltou"]
    assert r["msg"].startswith("O tempo para digitar o código acabou")


def test_desafio_vencido_durante_a_suspensao_volta_para_a_senha_ao_acordar():
    # Rodada 3, achado 17: com o sistema dormindo, o setTimeout não dispara e
    # o relógio monotônico para; o de parede anda. Ao voltar para a aba, a
    # tela confere o prazo e volta para a senha sem mandar código nenhum.
    r = _rodar_auth(_LOGIN_2FA + r"""
      t.avancar(10 * 60 * 1000);                           // dormiu 10 min (timer não disparou)
      const antes = t.els('etapa-codigo').hidden === false;
      await t.evento('doc', 'visibilitychange'); await espera();
      const pelaVisibilidade = t.els('etapa-senha').hidden === false;
      console.log(JSON.stringify({ antes, pelaVisibilidade, urls: t.chamadas.map(c => c[0]),
        msg: t.els('msg-senha').textContent }));
    """)
    assert r["antes"] is True and r["pelaVisibilidade"] is True
    assert r["urls"] == ["/api/auth/login"]
    assert r["msg"].startswith("O tempo para digitar o código acabou")


def test_pageshow_tambem_confere_o_prazo_e_no_prazo_nao_mexe():
    r = _rodar_auth(_LOGIN_2FA + r"""
      t.avancar(60 * 1000);
      await t.evento('win', 'pageshow'); await espera();
      const ficou = t.els('etapa-codigo').hidden === false;
      t.avancar(5 * 60 * 1000);
      await t.evento('win', 'pageshow'); await espera();
      console.log(JSON.stringify({ ficou, voltou: t.els('etapa-senha').hidden === false }));
    """)
    assert r["ficou"] is True and r["voltou"] is True


def test_cinco_401_seguidos_no_prazo_voltam_para_a_senha():
    # O desafio pode ter morrido no servidor por outro motivo (senha trocada
    # noutro aparelho): o 401 vem até com o código certo e nunca vira 429.
    r = _rodar_auth(_LOGIN_2FA + r"""
      const etapas = [];
      for (let i = 0; i < 5; i++) {
        t.els('codigo-2fa').value = '00000' + i;
        await t.els('form-codigo').disparar('submit'); await espera();
        etapas.push(t.els('etapa-codigo').hidden === false);
      }
      console.log(JSON.stringify({ etapas, enviados: t.chamadas.filter(c => c[0] === '/api/auth/2fa').length,
        msg: t.els('msg-senha').textContent }));
    """)
    assert r["etapas"] == [True, True, True, True, False]
    assert r["enviados"] == 5
    assert r["msg"] == "Não foi possível confirmar o código. Entre de novo com e-mail e senha."


def test_redefinir_guarda_o_token_na_aba_e_sobrevive_ao_recarregar():
    # (caminho LEGADO: links com ?token= que o servidor não redirecionou; hoje todo link chega
    # por ?link=1 — ver test_link_pelo_cookie_*)
    r = _rodar_auth(r"""
      const a = montarAuth({ tela: 'redefinir', search: '?token=TOK123&convite=1', respostas: () => ({}) });
      const guardado = a.sess['wt:redefinir'];
      // "F5": nova página, sem nada na URL, mesmo sessionStorage da aba
      const b = montarAuth({ tela: 'redefinir', storage: a.sess, respostas: () => ({ status: 200, json: { ok: true } }) });
      const visivel = b.els('etapa-senha-nova').hidden === false && b.els('etapa-link-ruim').hidden === true;
      const titulo = b.els('titulo-senha-nova').textContent;
      b.els('senha-nova').value = 'senha-nova-123456';
      b.els('senha-repetir').value = 'senha-nova-123456';
      await b.els('form-redefinir').disparar('submit'); await espera();
      console.log(JSON.stringify({ guardado, saiuDaUrl: a.trocas, visivel, titulo,
        enviado: b.chamadas, sobrou: b.sess['wt:redefinir'] || null }));
    """)
    guardado = json.loads(r["guardado"])
    assert guardado.pop("em") == 1000                              # quando guardou (prazo de 30 min)
    assert guardado == {"token": "TOK123", "convite": True}
    assert r["saiuDaUrl"] == [["replaceState", "/redefinir"]]
    assert r["visivel"] is True and r["titulo"] == "Crie sua senha"
    assert r["enviado"] == [["/api/auth/redefinir", {"token": "TOK123", "senha": "senha-nova-123456"}]]
    assert r["sobrou"] is None                                     # salvou: sai do storage


def test_redefinir_link_invalido_sai_do_storage_e_sem_token_diz_que_o_link_vale():
    r = _rodar_auth(r"""
      const a = montarAuth({ tela: 'redefinir', search: '?token=VELHO', respostas: () => (
        { status: 400, json: { detail: 'Link inválido ou expirado. Peça um novo.' } }) });
      a.els('senha-nova').value = 'senha-nova-123456';
      a.els('senha-repetir').value = 'senha-nova-123456';
      await a.els('form-redefinir').disparar('submit'); await espera();
      const sem = montarAuth({ tela: 'redefinir', respostas: () => ({}) });
      console.log(JSON.stringify({ sobrou: a.sess['wt:redefinir'] || null,
        ruim: a.els('texto-link-ruim').textContent, semToken: sem.els('texto-link-ruim').textContent }));
    """)
    assert r["sobrou"] is None
    assert r["ruim"] == "Link inválido ou expirado. Peça um novo."
    assert "continua valendo" in r["semToken"]


# ── usuarios.js: o foco depois de uma ação ───────────────────────────────
def test_usuarios_devolve_o_foco_para_a_linha_ou_para_o_titulo():
    codigo = _ler("static/js/pages/usuarios.js")
    r = _node(f"const CODIGO = {json.dumps(codigo)};\n" + r"""
const vm = require('vm');
const els = {};
let foco = null;
function el(id) { return els[id] || (els[id] = { id, hidden: false, disabled: false, innerHTML: '',
  textContent: '', getAttribute: () => 'true', focus() { foco = id; } }); }
let botoes = [];
const ctx = { console, Promise, JSON, Array, String, Number,
  esc: (s) => String(s), showToast() {}, setTimeout,
  document: { getElementById: el,
              querySelectorAll: (sel) => sel.includes('data-uid') ? botoes : [] } };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
ctx._usrApi = async () => ({ ok: true, status: 200, data: {
  usuarios: [{ id: 7, email: 'a@b.c', ativo: true, modulos: [] }, { id: 9, email: 'c@d.e', ativo: true, modulos: [] }],
  eu: 1, modulos: [], email_configurado: true } });
const _render = ctx._usrRenderLista;
ctx._usrRenderLista = () => { _render(); botoes = ['7', '9'].map(u => ({ dataset: { uid: u }, focus() { foco = 'acoes-' + u; } })); };
(async () => {
  await ctx.carregarUsuarios(9); const linha = foco;
  foco = null; await ctx.carregarUsuarios(42); const sumiu = foco;
  foco = null; await ctx.carregarUsuarios(); const nada = foco;
  console.log(JSON.stringify({ linha, sumiu, nada }));
})().catch(e => { console.error(e); process.exit(1); });
""")
    assert r == {"linha": "acoes-9", "sumiu": "usr-titulo-contas", "nada": None}


# ── conta.js e os campos de senha: tamanho em pontos de código ───────────
def test_tamanho_da_senha_igual_ao_do_servidor_e_maxlength_folgado():
    conta = _ler("static/js/pages/conta.js")
    assert "Array.from(" in conta and "nova.value.length" not in conta
    for rel in ("templates/contas/login.html", "templates/contas/redefinir.html",
                "templates/pages/conta.html", "templates/pages/usuarios.html"):
        html = _ler(rel)
        assert 'maxlength="256"' not in html, rel
    r = _node(f"const CODIGO = {json.dumps(conta)};\n" + r"""
const vm = require('vm');
const ctx = { console }; vm.createContext(ctx);
vm.runInContext(CODIGO + '\n;globalThis.__tam = _contaTamanho;', ctx);   // const de topo não vira global
console.log(JSON.stringify([ctx.__tam('😀'.repeat(5)), ctx.__tam('abc')]));
""")
    assert r == [5, 3]


def test_textos_nao_falam_mais_em_senha_de_acesso_compartilhada():
    for rel in ("static/js/common.js", "static/js/pages/biblioteca.js", "static/js/pages/transcricoes.js"):
        assert "senha de acesso" not in _ler(rel), rel


def test_install_sh_e_readme_mandam_criar_a_conta_e_reinstalar_dependencias():
    install = _ler("install.sh")
    assert "WHISPER_ADMIN_PASSWORD" not in install and "WHISPER_PUBLIC_PASSWORD" not in install
    assert "contas.cli criar-admin" in install and "3, 35, 0" in install
    readme = _ler("README.md")
    trecho = readme[readme.index("### Primeiro acesso"):readme.index("### E-mail")]
    assert "pip install -r requirements.txt" in trecho
    assert "3.35" in readme


# ══ rodada 2 da auditoria ═════════════════════════════════════════════════
_DOM_FALSO = r"""
const vm = require('vm');
const els = {};
let foco = null;
function el(id) {
  return els[id] || (els[id] = { id, value: 'senha-qualquer', hidden: false, disabled: false,
    innerHTML: '', textContent: '', dataset: {}, attrs: {}, children: [],
    setAttribute(k, v) { this.attrs[k] = String(v); }, removeAttribute(k) { delete this.attrs[k]; },
    getAttribute(k) { return this.attrs[k]; }, querySelector() { return null; },
    // h2/h3 (os "-titulo") só recebem foco com tabindex, como no navegador
    focus() { if (!/-titulo$/.test(this.id) || 'tabindex' in this.attrs) foco = this.id; } });
}
"""


def test_conta_desligar_2fa_e_encerrar_outras_levam_o_foco_ao_titulo():
    # Achados 19 e 20: focus() num h2 sem tabindex não faz nada; o botão focado
    # sumia e o foco caía no <body>.
    codigo = _ler("static/js/pages/conta.js")
    r = _node(f"const CODIGO = {json.dumps(codigo)};\n" + _DOM_FALSO + r"""
const ctx = { console, Promise, JSON, Array, String, Number, Object, setTimeout,
  esc: (s) => String(s), showToast() {}, showConfirm: async () => true,
  document: { getElementById: el, querySelectorAll: () => [] } };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
vm.runInContext(`
  _contaApi = async () => ({ ok: true, status: 200, data: { seguranca: {}, encerradas: 2 } });
  _contaMsg = () => {}; _contaRender2fa = () => {}; _contaOcultarSenhas = () => {};
  _contaRecarregar = async () => { document.getElementById('ct-sessoes-todas').hidden = true; };
  _conta = { seguranca: {}, sessoes: [] };
  _contaPedido = 'desligar';
`, ctx);
(async () => {
  await ctx.confirmarSenha2faConta();
  const depoisDoDesligar = foco;
  foco = null;
  await ctx.encerrarOutrasSessoesConta();
  console.log(JSON.stringify({ depoisDoDesligar, depoisDeEncerrar: foco,
    tabs: [els['ct-2fa-titulo'].attrs.tabindex, els['ct-sessoes-titulo'].attrs.tabindex] }));
})().catch(e => { console.error(e); process.exit(1); });
""")
    assert r == {"depoisDoDesligar": "ct-2fa-titulo", "depoisDeEncerrar": "ct-sessoes-titulo",
                 "tabs": ["-1", "-1"]}


def test_nome_conta_em_pontos_de_codigo_como_o_servidor():
    # Achado 22: '👍'*61 tem .length 122 e len() 61; o servidor aceita.
    usuarios_js = _ler("static/js/pages/usuarios.js")
    r = _node(f"const CODIGO = {json.dumps(usuarios_js)};\n" + r"""
const vm = require('vm');
const ctx = { console }; vm.createContext(ctx);
vm.runInContext(CODIGO + '\n;globalThis.__tam = _usrTamNome;', ctx);
console.log(JSON.stringify([ctx.__tam('👍'.repeat(61)), ctx.__tam('  Ana   Maria  '), ctx.__tam('a'.repeat(121))]));
""")
    assert r == [61, 9, 121]
    conta = _ler("static/js/pages/conta.js")
    assert "nome.length > 120" not in conta and "_contaTamanho(nome" in conta
    assert 'maxlength="120"' not in _ler("templates/pages/conta.html")
    assert 'maxlength="120"' not in _ler("templates/pages/usuarios.html")
    assert ".trim().length > 120" not in usuarios_js


def test_motivo_do_convite_que_falhou_fica_visivel_e_aviso_de_download_sem_biblioteca():
    codigo = _ler("static/js/pages/usuarios.js")
    r = _node(f"const CODIGO = {json.dumps(codigo)};\n" + _DOM_FALSO + r"""
const msgs = [];
const ctx = { console, Promise, JSON, Array, String, Number, Object, setTimeout,
  esc: (s) => String(s).replace(/</g, '&lt;'), showToast() {},
  document: { getElementById: el, querySelectorAll: () => [] } };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
vm.runInContext(`
  _usrDados = { usuarios: [{ id: 3, email: 'p@x.y', ativo: true, modulos: [], tem_senha: false,
    convite: { estado: 'falhou', ultimo_erro: 'O Resend está fora do ar <agora>.' } }],
    eu: 1, modulos: [], email_configurado: true };
  _usrMsg = (id, t) => msgs.push([id, t]);
`, ctx);
ctx.msgs = msgs;
try { ctx._usrRenderLista(); } catch (e) { /* o resto da tela não importa aqui */ }
const html = Object.values(els).map(e => e.innerHTML).join('\n');
const a = vm.runInContext("_usrFaltaDependencia(['download'], 'm')", ctx);
const b = vm.runInContext("_usrFaltaDependencia(['download'], 'm')", ctx);
const c = vm.runInContext("_usrFaltaDependencia(['download', 'biblioteca'], 'm')", ctx);
console.log(JSON.stringify({ visivel: html.includes('usr-conv-motivo') && html.includes('fora do ar &lt;agora>'),
  title: /title="O Resend/.test(html), avisos: [a, b, c], msgs: msgs.length }));
""")
    assert r == {"visivel": True, "title": False, "avisos": [True, False, False], "msgs": 1}


def test_navegacao_respeita_os_modulos_da_conta():
    # Achado 10: o JS mandava para a Biblioteca quem não tinha o módulo, e o
    # servidor devolvia 303 para a mesma tela — o download "sumia".
    js = _ler("static/js/common.js")
    ini = js.index("// Página -> módulo que a abre")
    fim = js.index("// Toast que sobrevive a uma navegação")
    r = _node(f"const CODIGO = {json.dumps(js[ini:fim])};\n" + r"""
const vm = require('vm');
const toasts = [], flashes = [], idas = [];
const ctx = { console, URLSearchParams, Object, Array, String,
  PAGE_URLS: { biblioteca: '/biblioteca', transcricoes: '/transcricoes', conta: '/conta' },
  showToast: (m, t) => toasts.push([m, t]), flashToast: (m) => flashes.push(m),
  window: { location: { set href(v) { idas.push(v); } } } };
vm.createContext(ctx);
vm.runInContext('let _me = { is_admin: false, modulos: ["download"] };\n' + CODIGO, ctx);
const semBib = ctx.irParaPaginaComAviso('biblioteca', 'Download iniciado.', 'success');
ctx.goToPage('transcricoes', { pasta: 'x' });
vm.runInContext('_me = { is_admin: false, modulos: ["download", "biblioteca"] };', ctx);
const comBib = ctx.irParaPaginaComAviso('biblioteca', 'Download iniciado.', 'success');
vm.runInContext('_me = { is_admin: true, modulos: [] };', ctx);
ctx.goToPage('transcricoes', { pasta: 'x' });
console.log(JSON.stringify({ semBib, comBib, idas, flashes, n: toasts.length,
  aviso: toasts[0][0] }));
""")
    assert r["semBib"] is False and r["comBib"] is True
    assert r["idas"] == ["/biblioteca", "/transcricoes?pasta=x"]
    assert r["flashes"] == ["Download iniciado."] and r["n"] == 2
    assert "Repositório de Mídia" in r["aviso"] and "não está liberada" in r["aviso"]
    for rel in ("static/js/pages/download.js", "static/js/pages/biblioteca.js"):
        assert "irParaPaginaComAviso(" in _ler(rel), rel
    assert "location.href = '/biblioteca?item=" not in _ler("static/js/pages/transcricoes.js")


def test_textos_e_regioes_live_da_rodada_2():
    # Achado 13: publicar não restringe por módulo; o diálogo dizia que sim.
    for rel in ("static/js/pages/transcricoes.js", "static/js/pages/biblioteca.js"):
        js = _ler(rel)
        assert "com acesso a Transcrições vão" not in js and "com acesso à Biblioteca vão" not in js
        assert "todas as contas da equipe" in js, rel
    # Achado 21: listas redesenhadas inteiras não são regiões live
    assert 'id="usr-aud-lista" aria-live' not in _ler("templates/pages/usuarios.html")
    assert 'id="ct-sessoes-lista" aria-live' not in _ler("templates/pages/conta.html")
    # Achado 24: falha de rede não culpa o servidor
    auth = _ler("static/contas/auth.js")
    assert "Servidor fora do ar" not in auth and "Confira a conexão" in auth


# ── rodada 3 ─────────────────────────────────────────────────────────────
_PRELUDIO_USR = r"""
const vm = require('vm');
const els = {};
function el(id) { return els[id] || (els[id] = { id, hidden: false, disabled: false, innerHTML: '',
  textContent: '', className: '', value: '', tabIndex: 0, children: [], attrs: {}, placeholder: '',
  setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : 'true'; },
  focus() { ctx.foco = id; } }); }
const chamadas = [];
const ctx = { console, Promise, JSON, Array, String, Number, URLSearchParams,
  esc: (s) => String(s), showToast() {}, setTimeout, foco: null,
  document: { getElementById: el, querySelectorAll: () => [] } };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
ctx._usrApi = async (metodo, url) => {
  chamadas.push([metodo, url]);
  if (url.startsWith('/api/contas/admin/auditoria')) return { ok: true, status: 200, data: { itens: [], proximo: null } };
  if (metodo === 'DELETE') return { ok: true, status: 200, data: { ok: true } };
  return { ok: true, status: 200, data: { usuarios: [{ id: 7, email: 'a@b.c', ativo: true, modulos: [] }],
                                          eu: 1, modulos: [], email_configurado: true } };
};
ctx._usrAbrirModal = () => {};
ctx.fecharModalUsuarios = () => {};
"""


def _rodar_usr(corpo):
    return _node(f"const CODIGO = {json.dumps(_ler('static/js/pages/usuarios.js'))};\n" + _PRELUDIO_USR
                 + "(async () => {\n" + corpo + "\n})().catch(e => { console.error(e); process.exit(1); });")


def test_auditoria_e_relida_depois_de_uma_acao_na_lista():
    # Achado 19: a aba Auditoria só carregava uma vez por página.
    r = _rodar_usr(r"""
      const aud = () => chamadas.filter(c => c[1].startsWith('/api/contas/admin/auditoria')).length;
      await ctx.carregarUsuarios();
      ctx.abrirAbaUsuarios('auditoria'); await new Promise(r => setImmediate(r));
      const primeira = aud();
      ctx.abrirAbaUsuarios('lista'); ctx.abrirAbaUsuarios('auditoria'); await new Promise(r => setImmediate(r));
      const semAcao = aud();
      ctx.abrirAbaUsuarios('lista');
      await ctx.carregarUsuarios(7);                         // o fim de toda ação da lista
      ctx.abrirAbaUsuarios('auditoria'); await new Promise(r => setImmediate(r));
      console.log(JSON.stringify({ primeira, semAcao, depois: aud() }));
    """)
    assert r == {"primeira": 1, "semAcao": 1, "depois": 2}


def test_remover_com_email_errado_pelo_enter_mostra_o_erro_e_nao_apaga():
    # Achado 20: o botão padrão `disabled` anulava o envio implícito do Enter.
    html = _ler("templates/pages/usuarios.html")
    botao = re.search(r'<button[^>]*id="usr-remover-salvar"[^>]*>', html).group(0)
    assert " disabled" not in botao and 'aria-disabled="true"' in botao
    r = _rodar_usr(r"""
      ctx._usrAbrirRemover({ id: 7, email: 'a@b.c' });
      const inicial = ctx.document.getElementById('usr-remover-salvar').attrs['aria-disabled'];
      ctx.document.getElementById('usr-remover-campo').value = 'a@b.x';
      ctx.conferirRemoverUsuario();
      await ctx.confirmarRemoverUsuario({ preventDefault() {} });   // o Enter: submit do form
      const msg = ctx.document.getElementById('usr-remover-msg').textContent;
      const apagou = chamadas.some(c => c[0] === 'DELETE');
      const foco = ctx.foco;
      ctx.document.getElementById('usr-remover-campo').value = 'A@B.C';
      ctx.conferirRemoverUsuario();
      const liberado = ctx.document.getElementById('usr-remover-salvar').attrs['aria-disabled'];
      await ctx.confirmarRemoverUsuario({ preventDefault() {} });
      console.log(JSON.stringify({ inicial, msg, apagou, foco, liberado,
        apagouDepois: chamadas.some(c => c[0] === 'DELETE' && c[1].endsWith('/7')) }));
    """)
    assert r["inicial"] == "true"
    assert r["msg"] == "Digite o e-mail exatamente como aparece na conta."
    assert r["apagou"] is False and r["foco"] == "usr-remover-campo"
    assert r["liberado"] == "false" and r["apagouDepois"] is True


def test_passe_do_link_guardado_vence_e_sai_da_aba_fora_da_tela_de_senha_nova():
    # Achado 18: o token ficava na aba para sempre (Voltar reabria o formulário).
    r = _rodar_auth(r"""
      // guardado há 31 min (o relógio de cada tela começa em 1000)
      const velho = JSON.stringify({ token: 'TOK123', convite: true, em: 1000 - 31 * 60 * 1000 });
      const vencido = montarAuth({ tela: 'redefinir', storage: { 'wt:redefinir': velho }, respostas: () => ({}) });
      // formato antigo (sem data): também não vale
      const semData = montarAuth({ tela: 'redefinir', storage: { 'wt:redefinir': JSON.stringify({ token: 'X', convite: false }) },
                                   respostas: () => ({}) });
      // no prazo, abrir o login na mesma aba apaga o passe
      const b = montarAuth({ tela: 'redefinir', search: '?token=TOK9', respostas: () => ({}) });
      const login = montarAuth({ tela: 'login', storage: b.sess, respostas: () => ({}) });
      console.log(JSON.stringify({
        vencidoRuim: vencido.els('etapa-link-ruim').hidden === false, sobrouVencido: vencido.sess['wt:redefinir'] || null,
        semDataRuim: semData.els('etapa-link-ruim').hidden === false,
        guardadoNoPrazo: !!b.sess['wt:redefinir'], depoisDoLogin: login.sess['wt:redefinir'] || null }));
    """)
    assert r == {"vencidoRuim": True, "sobrouVencido": None, "semDataRuim": True,
                 "guardadoNoPrazo": True, "depoisDoLogin": None}


def test_app_e_sair_da_conta_apagam_o_passe_do_link_da_aba():
    js = _ler("static/js/common.js")
    boot = js[js.index("async function bootCommon()"):]
    assert boot.index("_esquecerLinkDeSenha();") < boot.index("await loadSession()")
    logout = js[js.index("async function doLogout()"):]
    logout = logout[:logout.index("\n}\n")]
    assert "_esquecerLinkDeSenha();" in logout
    assert "sessionStorage.removeItem('wt:redefinir')" in js


# ══ rodada 5 ══════════════════════════════════════════════════════════════
def test_conta_limpa_segredo_codigos_e_senhas_ao_sair_e_recarrega_do_bfcache():
    # Os códigos e o segredo do 2FA só saíam do DOM no "Já guardei"/"Cancelar":
    # a página ia inteira para o cache de voltar/avançar, e quem apertasse
    # Voltar depois do logout (computador compartilhado) os via na tela.
    codigo = _ler("static/js/pages/conta.js")
    r = _node(f"const CODIGO = {json.dumps(codigo)};\n" + _DOM_FALSO + r"""
const ouvintes = {}, recargas = [];
const campos = [{ value: 'senha-digitada', type: 'text' }, { value: 'outra', type: 'text' }];
const ctx = { console, Promise, JSON, Array, String, Number, Object, setTimeout,
  esc: (s) => String(s), showToast() {},
  window: { addEventListener: (n, f) => { ouvintes[n] = f; },
            location: { reload: () => recargas.push(1) } },
  document: { getElementById: el,
    querySelectorAll: (sel) => sel === '.ct-input-senha' ? campos : [] } };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
vm.runInContext(`
  _contaRender2fa = () => {};
  _contaSegredo = 'SEGREDO-EM-MEMORIA';
  _contaCodigos = { lista: ['aaaa-bbbb'], motivo: 'cadastro' };
`, ctx);
el('ct-2fa-lista').innerHTML = '<li>aaaa-bbbb</li>';
el('ct-2fa-segredo').textContent = 'SEGR EDO';
el('ct-2fa-qr').attrs.src = 'data:image/png;base64,xx';
el('ct-2fa-uri').attrs.href = 'otpauth://totp/x?secret=S';
ouvintes.pagehide({});
const depois = { lista: el('ct-2fa-lista').innerHTML, segredo: el('ct-2fa-segredo').textContent,
  qr: 'src' in el('ct-2fa-qr').attrs, uri: 'href' in el('ct-2fa-uri').attrs,
  codigos: vm.runInContext('_contaCodigos', ctx), memoria: vm.runInContext('_contaSegredo', ctx),
  campos: campos.map(c => [c.value, c.type]), escondidos: [el('ct-2fa-codigos').hidden,
  el('ct-2fa-cadastro').hidden] };
ouvintes.pageshow({ persisted: false });
const semRecarga = recargas.length;
ouvintes.pageshow({ persisted: true });
console.log(JSON.stringify({ depois, semRecarga, recargas: recargas.length }));
""")
    assert r == {"depois": {"lista": "", "segredo": "", "qr": False, "uri": False, "codigos": None,
                            "memoria": "", "campos": [["", "password"], ["", "password"]],
                            "escondidos": [True, True]},
                 "semRecarga": 0, "recargas": 1}



def test_aviso_de_modulos_salvos_diz_que_ja_valem():
    # O porteiro relê os módulos a cada requisição (sem cache): tirar um
    # módulo recusa na hora a tela aberta. "Valem a partir da próxima página"
    # fazia o admin achar que a pessoa terminava o que estava fazendo.
    js = _ler("static/js/pages/usuarios.js")
    assert "Valem a partir da próxima página" not in js
    assert "Já valem agora" in js


# ── rodada r3: corrida da auditoria e frase do topo que não sai ──────────
def test_auditoria_reaberta_antes_da_resposta_nao_duplica_as_linhas():
    # Auditoria → Usuários → Auditoria antes de o 1º GET voltar: a resposta
    # velha entrava na lista nova e a 1ª página aparecia duas vezes.
    r = _rodar_usr(r"""
      const pendentes = [];
      ctx._usrApi = (metodo, url) => new Promise((ok) => {
        chamadas.push([metodo, url]);
        pendentes.push(() => ok({ ok: true, status: 200, data: { proximo: null,
          itens: [{ id: 3, em: 1, tipo: 'Acesso', texto: 'linha 3' }, { id: 2, em: 1, tipo: 'Acesso', texto: 'linha 2' }] } }));
      });
      ctx.abrirAbaUsuarios('auditoria');
      ctx.abrirAbaUsuarios('lista');
      ctx.abrirAbaUsuarios('auditoria');
      await new Promise(r => setImmediate(r));
      pendentes.reverse().forEach(f => f());       // a ordem de chegada não importa
      await new Promise(r => setImmediate(r));
      const aud = vm.runInContext('_usrAud', ctx);
      console.log(JSON.stringify({ itens: aud.itens.map(i => i.texto), ocupado: aud.ocupado,
        carregada: aud.carregada, botao: ctx.document.getElementById('usr-aud-mais').disabled }));
    """)
    assert r == {"itens": ["linha 3", "linha 2"], "ocupado": False, "carregada": True, "botao": False}


def test_frase_do_topo_some_quando_deixa_de_valer():
    r = _rodar_usr(r"""
      const topo = () => ctx.document.getElementById('usr-msg').textContent;
      const out = {};
      // 1) erro de carga da auditoria some ao voltar para Usuários
      let falhar = true;
      const api = ctx._usrApi;
      ctx._usrApi = async (metodo, url) => {
        if (falhar && url.startsWith('/api/contas/admin/auditoria')) return { ok: false, status: 500, data: {} };
        if (falhar && url === '/api/contas/admin/usuarios') return { ok: false, status: 500, data: {} };
        return api(metodo, url);
      };
      ctx.abrirAbaUsuarios('auditoria'); await new Promise(r => setImmediate(r));
      out.audFalhou = topo();
      ctx.abrirAbaUsuarios('lista');
      out.depoisDeVoltar = topo();
      // 2) erro de carga da lista some quando a recarga dá certo
      await ctx.carregarUsuarios();
      out.listaFalhou = topo();
      falhar = false;
      await ctx.carregarUsuarios();
      out.listaRecarregada = topo();
      // 3) a frase de uma ação fica depois da recarga da lista, e some quando
      //    começa outra ação
      vm.runInContext("_usrMsgTopo('Conta criada para x, mas o convite não saiu: y', 'error', 'acao')", ctx);
      await ctx.carregarUsuarios();
      out.acaoDepoisDaRecarga = topo();
      ctx.showChoice = async () => null;
      await ctx.acoesUsuario({ dataset: { uid: '7' } });
      out.acaoCancelada = topo();
      ctx.showChoice = async () => 'sessoes';
      ctx._usrEncerrarSessoes = async () => {};
      await ctx.acoesUsuario({ dataset: { uid: '7' } });
      out.outraAcao = topo();
      console.log(JSON.stringify(out));
    """)
    assert r["audFalhou"] == "Não foi possível carregar a auditoria."
    assert r["depoisDeVoltar"] == ""
    assert r["listaFalhou"] == "Não foi possível carregar os usuários."
    assert r["listaRecarregada"] == ""
    assert r["acaoDepoisDaRecarga"].startswith("Conta criada para x")
    assert r["acaoCancelada"].startswith("Conta criada para x")
    assert r["outraAcao"] == ""


# ── rodada 5 (r4): convite lento, nome digitado, textos do 2FA ───────────
def test_convite_mostra_que_esta_enviando_e_acoes_avisa_em_vez_de_calar():
    r = _rodar_usr(r"""
      const toasts = [];
      ctx.showToast = (t, k) => toasts.push(t);
      const botao = { dataset: { uid: '7' }, disabled: false, textContent: 'Ações', attrs: {},
        setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k]; } };
      ctx.document.querySelectorAll = (sel) => sel === 'button[data-uid]' ? [botao] : [];
      await ctx.carregarUsuarios();
      let soltar;
      const api = ctx._usrApi;
      ctx._usrApi = (metodo, url) => url.endsWith('/convite')
        ? new Promise(ok => { soltar = () => ok({ ok: true, status: 200, data: { ok: true, mensagem: 'Convite enviado.' } }); })
        : api(metodo, url);
      const envio = vm.runInContext('_usrConvite', ctx)({ id: 7, email: 'a@b.c' });
      await new Promise(r => setImmediate(r));
      const durante = { texto: botao.textContent, desabilitado: botao.disabled, toasts: toasts.slice() };
      let escolheu = false;
      ctx.showChoice = async () => { escolheu = true; return null; };
      await ctx.acoesUsuario({ dataset: { uid: '7' } });
      const aviso = toasts[toasts.length - 1];
      soltar(); await envio;
      console.log(JSON.stringify({ durante, aviso, escolheu, depois: [botao.textContent, botao.disabled],
                                   fim: toasts[toasts.length - 1] }));
    """)
    assert r["durante"]["texto"] == "Enviando…" and r["durante"]["desabilitado"] is True
    assert any("Enviando o convite" in t for t in r["durante"]["toasts"])
    assert r["escolheu"] is False and "Aguarde" in r["aviso"]
    assert r["depois"] == ["Ações", False] and r["fim"] == "Convite enviado."


def test_conta_nao_apaga_o_nome_digitado_ao_reler_depois_de_outra_acao():
    codigo = _ler("static/js/pages/conta.js")
    r = _node(f"const CODIGO = {json.dumps(codigo)};\n" + _DOM_FALSO + r"""
const ctx = { console, Promise, JSON, Array, String, Number, Object, setTimeout,
  esc: (s) => String(s), showToast() {},
  document: { getElementById: el, querySelectorAll: () => [], activeElement: null } };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
vm.runInContext(`
  _contaRender2fa = () => {}; _contaRenderSessoes = () => {};
  _conta = { usuario: { nome: 'Nome Antigo', email: 'a@b.c' }, seguranca: {}, sessoes: [] };
  _contaApi = async () => ({ ok: true, status: 200,
    data: { usuario: { nome: 'Nome Antigo', email: 'a@b.c' }, seguranca: {}, sessoes: [] } });
`, ctx);
el('ct-nome').value = 'Nome Novo Digitado';
ctx.document.activeElement = el('ct-2fa-senha-btn');       // o foco saiu do campo
(async () => {
  await vm.runInContext('_contaRecarregar', ctx)();
  const editado = el('ct-nome').value;
  el('ct-nome').value = 'Nome Antigo';                        // sem edição: relê do servidor
  vm.runInContext("_contaApi = async () => ({ ok: true, status: 200, data: { usuario: { nome: 'Nome Salvo Em Outra Aba', email: 'a@b.c' }, seguranca: {}, sessoes: [] } })", ctx);
  await vm.runInContext('_contaRecarregar', ctx)();
  console.log(JSON.stringify({ editado, semEdicao: el('ct-nome').value }));
})();
""")
    assert r == {"editado": "Nome Novo Digitado", "semEdicao": "Nome Salvo Em Outra Aba"}


def test_textos_do_2fa_de_admin_respeitam_a_configuracao_e_zero_codigos():
    conta = _ler("static/js/pages/conta.js")
    usuarios_js = _ler("static/js/pages/usuarios.js")
    assert "admin_exige !== false" in conta
    assert "admin_exige_2fa === false" in usuarios_js
    assert "nenhum código sobrando" in conta
    html = _ler("templates/pages/conta.html")
    # rótulo acessível começa com o texto visível (WCAG 2.5.3)
    for visivel in ("Copiar segredo", "Baixar .txt", "Copiar todos"):
        m = re.search(r'aria-label="([^"]*)">' + re.escape(visivel) + "<", html)
        assert m and m.group(1).startswith(visivel), (visivel, m and m.group(1))
    # o olho volta com a dica certa ao fechar o modal
    fechar = usuarios_js[usuarios_js.index("function fecharModalUsuarios"):]
    fechar = fechar[:fechar.index("\n}\n")]
    assert "b.title = 'Mostrar senha'" in fechar
    css = _ler("static/style.css")
    regra = css[css.index(".overlay { position:fixed"):css.index(".overlay.open {")]
    assert "visibility:hidden" in regra



def test_link_pelo_cookie_reivindica_tenta_de_novo_e_nao_guarda_o_segredo():
    """Revisão volta 4: o fluxo ?link=1 (servidor guardou o token num cookie)."""
    r = _rodar_auth(r"""
      let abrir = 0;
      const t = montarAuth({ tela: 'redefinir', search: '?link=1&convite=1', respostas: (url, corpo) => {
        if (url === '/api/auth/redefinir/abrir') {
          abrir += 1;
          return abrir === 1 ? { status: 502, json: {} } : { status: 200, json: { ok: true, aba: corpo.aba } };
        }
        return { status: 200, json: { ok: true } };
      } });
      await espera(); await espera();
      const depoisDaFalha = { tentar: t.els('tentar-abrir').hidden === false, foco: t.doc.activeElement && t.doc.activeElement.id,
                              form: t.els('etapa-senha-nova').hidden === false };
      await t.els('tentar-abrir').disparar('click'); await espera(); await espera();
      const depois = { form: t.els('etapa-senha-nova').hidden === false, abrindo: t.els('etapa-abrindo').hidden === false,
                       titulo: t.els('titulo-senha-nova').textContent, sess: JSON.stringify(t.sess) };
      t.els('senha-nova').value = 'senha-nova-123456';
      t.els('senha-repetir').value = 'senha-nova-123456';
      await t.els('form-redefinir').disparar('submit'); await espera();
      console.log(JSON.stringify({ depoisDaFalha, depois, chamadas: t.chamadas }));
    """)
    assert r["depoisDaFalha"] == {"tentar": True, "foco": "tentar-abrir", "form": False}
    assert r["depois"]["form"] is True and r["depois"]["abrindo"] is False
    assert r["depois"]["titulo"] == "Crie sua senha"
    assert r["depois"]["sess"] == "{}"                       # o segredo NÃO vai para o sessionStorage
    abrir1, abrir2, troca = r["chamadas"]
    assert abrir1[0] == abrir2[0] == "/api/auth/redefinir/abrir"
    assert abrir1[1]["aba"] == abrir2[1]["aba"] and len(abrir1[1]["aba"]) == 36   # o mesmo segredo
    assert troca == ["/api/auth/redefinir", {"token": "", "aba": abrir1[1]["aba"], "senha": "senha-nova-123456"}]



def test_link_pelo_cookie_segunda_aba_e_cookie_vencido_mostram_abrir_de_novo():
    """Revisão volta 5: os dois "abra o link de novo" do fluxo por cookie."""
    r = _rodar_auth(r"""
      const outra = montarAuth({ tela: 'redefinir', search: '?link=1', respostas: (url) =>
        ({ status: 400, json: { detail: 'Este link já foi aberto em outra aba ou janela.', sem_link: true } }) });
      await espera(); await espera();
      const venc = montarAuth({ tela: 'redefinir', search: '?link=1', respostas: (url, corpo) => url.endsWith('/abrir')
        ? { status: 200, json: { ok: true, aba: corpo.aba } }
        : { status: 400, json: { detail: 'Abra de novo o link que você recebeu.', sem_link: true } } });
      await espera(); await espera();
      venc.els('senha-nova').value = 'senha-nova-123456';
      venc.els('senha-repetir').value = 'senha-nova-123456';
      await venc.els('form-redefinir').disparar('submit'); await espera();
      console.log(JSON.stringify({
        outra: { titulo: outra.els('titulo-link-ruim').textContent, form: outra.els('etapa-senha-nova').hidden === false,
                 botao: outra.els('botao-novo-link').textContent },
        venc: { titulo: venc.els('titulo-link-ruim').textContent, ruim: venc.els('etapa-link-ruim').hidden === false } }));
    """)
    assert r["outra"] == {"titulo": "Abra o link de novo", "form": False, "botao": "O link expirou? Peça um novo"}
    assert r["venc"] == {"titulo": "Abra o link de novo", "ruim": True}


def _rodar_conta(prepara, acao="desligar"):
    codigo = _ler("static/js/pages/conta.js")
    return _node(f"const CODIGO = {json.dumps(codigo)};\n" + _DOM_FALSO + r"""
const ctx = { console, Promise, JSON, Array, String, Number, Object, setTimeout,
  esc: (s) => String(s), showToast() {}, showConfirm: async () => true,
  document: { getElementById: el, querySelectorAll: () => [] } };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
vm.runInContext(`
  _contaMsg = (id, t) => { (globalThis.msgs = globalThis.msgs || []).push([id, t]); };
  _contaRender2fa = () => {}; _contaOcultarSenhas = () => {};
  globalThis.releu = 0; _contaRecarregar = async () => { globalThis.releu += 1; };
  _conta = { seguranca: {}, sessoes: [] };
  _contaPedido = '""" + acao + r"""';
`, ctx);
(async () => {
  """ + prepara + r"""
  await ctx.confirmarSenha2faConta();
  console.log(JSON.stringify({ senha: el('ct-2fa-senha-campo').value, codigo: el('ct-2fa-codigo-campo').value,
    foco, releu: ctx.releu, msgs: ctx.msgs || [] }));
})().catch(e => { console.error(e); process.exit(1); });
""")


def test_conta_erro_de_codigo_mantem_a_senha_e_foca_o_codigo():
    """Revisão voltas 5 e 6: executa o fluxo (antes era só leitura do fonte)."""
    r = _rodar_conta(r"""
      vm.runInContext(`_contaApi = async () => ({ ok: false, status: 403, data: { detail: 'Código incorreto.' } });`, ctx);
      el('ct-2fa-senha-campo').value = 'senha-certa-123'; el('ct-2fa-codigo-campo').value = '000000';
    """)
    assert r["senha"] == "senha-certa-123" and r["codigo"] == "" and r["foco"] == "ct-2fa-codigo-campo"
    r = _rodar_conta(r"""
      vm.runInContext(`_contaApi = async () => ({ ok: false, status: 403, data: { detail: 'Senha incorreta.' } });`, ctx);
      el('ct-2fa-senha-campo').value = 'senha-errada-12'; el('ct-2fa-codigo-campo').value = '123456';
    """)
    assert r["senha"] == "" and r["foco"] == "ct-2fa-senha-campo"


def test_conta_tela_velha_relê_o_estado_em_vez_de_repetir_o_erro():
    r = _rodar_conta(r"""
      vm.runInContext(`_contaApi = async () => ({ ok: false, status: 400, data: { detail: 'Digite o código do aplicativo (ou um código de recuperação) para confirmar.' } });`, ctx);
      el('ct-2fa-senha-campo').value = 'senha-certa-123';
    """, acao="ativar")
    assert r["releu"] == 1
    r = _rodar_conta(r"""
      vm.runInContext(`_contaApi = async () => ({ ok: false, status: 400, data: { detail: 'Ative a verificação em duas etapas antes de gerar códigos de recuperação.' } });`, ctx);
      el('ct-2fa-senha-campo').value = 'senha-certa-123'; el('ct-2fa-codigo-campo').value = '123456';
    """, acao="novos")
    assert r["releu"] == 1


def test_usuarios_400_relê_a_lista_e_criar_admin_mantem_a_senha_em_409():
    r = _rodar_usr(r"""
      const gets = () => chamadas.filter(c => c[0] === 'GET' && c[1].startsWith('/api/contas/admin/usuarios')).length;
      const antes = gets();
      await ctx._usrDepois({ ok: false, status: 400, data: { detail: 'Digite sua senha para confirmar.' } }, '', 7);
      const releu = gets() - antes;
      ctx._usrDados = { email_configurado: false };
      ctx._usrApi = async (m, url) => { chamadas.push([m, url]);
        return m === 'POST' ? { ok: false, status: 409, data: { detail: 'Já existe uma conta com este e-mail.' } }
                            : { ok: true, status: 200, data: { usuarios: [], eu: 1, modulos: [] } }; };
      ctx.document.getElementById('usr-novo-email').value = 'nova@teste.local';
      ctx.document.getElementById('usr-novo-admin').checked = true;
      ctx.document.getElementById('usr-novo-senha').value = 'senha-do-admin-1';
      await ctx.criarUsuario({ preventDefault() {} });
      console.log(JSON.stringify({ releu, senha: ctx.document.getElementById('usr-novo-senha').value }));
    """)
    assert r["releu"] == 1 and r["senha"] == "senha-do-admin-1"


def test_usuarios_convite_modulos_e_remover_releem_a_lista_quando_a_conta_mudou():
    # Revisão volta 7: as releituras de tela desatualizada (volta 6) não tinham teste.
    r = _rodar_usr(r"""
      const gets = () => chamadas.filter(c => c[0] === 'GET' && c[1].startsWith('/api/contas/admin/usuarios')).length;
      let status = 404;
      ctx._usrApi = async (m, url) => { chamadas.push([m, url]);
        if (m === 'GET') return { ok: true, status: 200, data: { usuarios: [], eu: 1, modulos: [], email_configurado: true } };
        return { ok: false, status, data: { detail: 'Conta não encontrada.' } }; };
      ctx._usrModulosMarcados = () => [];
      ctx._usrFaltaDependencia = () => false;
      const u = { id: 7, email: 'a@b.c' };
      const out = {};
      for (const s of [400, 404]) {
        status = s;
        vm.runInContext("_usrDados = { email_configurado: true }; _usrOcupado = false;", ctx);
        let antes = gets(); await ctx._usrConvite(u); out['convite' + s] = gets() - antes;
        vm.runInContext("_usrAlvo = { id: 7, email: 'a@b.c' }; _usrOcupado = false;", ctx);
        antes = gets(); await ctx.salvarModulosUsuario({ preventDefault() {} }); out['modulos' + s] = gets() - antes;
        vm.runInContext("_usrAlvo = { id: 7, email: 'a@b.c' }; _usrOcupado = false;", ctx);
        ctx.document.getElementById('usr-remover-campo').value = 'a@b.c';
        antes = gets(); await ctx.confirmarRemoverUsuario({ preventDefault() {} }); out['remover' + s] = gets() - antes;
      }
      console.log(JSON.stringify(out));
    """)
    # módulos só relê em 404 (400 ali é erro de formulário, a conta continua igual)
    assert r == {"convite400": 1, "modulos400": 0, "remover400": 1,
                 "convite404": 1, "modulos404": 1, "remover404": 1}, r


def test_modal_de_senha_rele_a_lista_quando_a_conta_mudou_ou_sumiu():
    # Revisão volta 8: o modal "confirme com a SUA senha" repetia o mesmo erro para sempre.
    r = _rodar_usr(r"""
      const gets = () => chamadas.filter(c => c[0] === 'GET' && c[1].startsWith('/api/contas/admin/usuarios')).length;
      const fechados = [];
      ctx.fecharModalUsuarios = (id) => fechados.push(id);
      const out = {};
      for (const s of [400, 403, 404]) {
        ctx._usrPedirSenha({ titulo: 't', texto: 'x', botao: 'b', alvoId: 7,
          executar: async () => ({ ok: false, status: s, data: { detail: 'Mudou.' } }) });
        ctx.document.getElementById('usr-senha-campo').value = 'minha-senha-123';
        const antes = gets(); fechados.length = 0;
        await ctx.confirmarSenhaUsuarios({ preventDefault() {} });
        out[s] = { releu: gets() - antes, fechou: fechados.includes('usr-senha-overlay') };
      }
      console.log(JSON.stringify(out));
    """)
    assert r == {"400": {"releu": 1, "fechou": False}, "403": {"releu": 0, "fechou": False},
                 "404": {"releu": 1, "fechou": True}}, r


def test_rotulos_dos_avisos_de_modulo_sao_os_do_catalogo():
    # Revisão volta 8: o aviso dizia "Biblioteca de Mídia"/"Vídeos salvos", nomes que não
    # existem no menu nem na tela Usuários; e Roteiros faltava no mapa de páginas.
    from contas import modulos
    js = _ler("static/js/common.js")
    bloco = js[js.index("const _ROTULO_MODULO"):]
    bloco = bloco[:bloco.index("};")]
    rotulos = dict(re.findall(r"'([a-z-]+)':\s*'([^']+)'", bloco))
    catalogo = {m.chave: m.rotulo for m in modulos.CATALOGO}
    assert rotulos and all(catalogo[k] == v for k, v in rotulos.items()), rotulos
    paginas = js[js.index("const _PAGINA_MODULO"):]
    paginas = paginas[:paginas.index("};")]
    concedidos = {m.chave for m in modulos.CATALOGO if not m.so_admin}
    assert concedidos <= set(re.findall(r"'([a-z-]+)':", paginas)), concedidos


def test_download_avancado_leva_o_aviso_de_corte_para_a_outra_pagina():
    # Revisão volta 9: o aviso ia num toast que a navegação logo depois apagava.
    codigo = _ler("static/js/pages/download.js")
    r = _node(f"const CODIGO = {json.dumps(codigo)};\n" + r"""
const vm = require('vm');
const els = {};
function el(id) { return els[id] || (els[id] = { id, value: id === 'adv-url-input' ? 'https://a.exemplo/v' : '',
  checked: false, disabled: false, innerHTML: '', style: {}, textContent: '',
  getAttribute: () => 'false', setAttribute() {} }); }
const avisos = [];
class FD { append() {} }
const ctx = { console, Promise, JSON, FormData: FD,
  document: { getElementById: el, querySelectorAll: () => [] },
  showToast: (m, t) => avisos.push(['toast', m, t]),
  irParaPaginaComAviso: (id, m, t) => avisos.push(['ir', m, t]),
  showConfirm: async () => true,
  fetch: async () => ({ ok: true, json: async () => ({ submitted: 150, total: 150, truncated: true }) }) };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
(async () => {
  await ctx.submitAdvancedDownload();
  console.log(JSON.stringify(avisos));
})().catch(e => { console.error(e); process.exit(1); });
""")
    ir = [a for a in r if a[0] == "ir"]
    assert len(ir) == 1 and "limite atingido" in ir[0][1] and ir[0][2] != "success", r


def test_envio_de_varios_arquivos_para_no_429_e_guarda_o_resto():
    # Revisão volta 11: com o teto cheio, cada arquivo subia inteiro para ouvir o mesmo 429,
    # e a seleção era apagada.
    js = _ler("static/js/common.js")
    ini = js.index("async function startTranscription()")
    fim = js.index("\nasync function sendFile(")
    fim = js.index("\n}\n", js.index("async function sendFile(")) + 3
    trecho = "let pendingFiles = [];\n" + js[ini:fim].replace("let _ultimoEnvioStatus", "var _ultimoEnvioStatus")
    r = _node(f"const CODIGO = {json.dumps(trecho)};\n" + r"""
const vm = require('vm');
const enviados = [], avisos = [];
const els = {};
function el(id) { return els[id] || (els[id] = { id, value: 'x', checked: false }); }
let n = 0;
let resposta = (nome) => (++n === 1 ? 200 : 429);       // 1ª rodada: o 2º arquivo leva 429
const ctx = { console, JSON, Promise,
  document: { getElementById: el, querySelector: () => null },
  FormData: class { append(k, v) { if (k === 'file') this.f = v; } },
  fetch: async (url, o) => { enviados.push(o.body.f); const st = resposta(o.body.f);
    return st === 200 ? { ok: true, json: async () => ({ task_id: 't', filename: 'a' }) }
                      : { ok: false, status: st, json: async () => ({ detail: 'não' }) }; },
  resolveModalFolder: () => ({ ok: true, folder: '' }), closeModal() {}, showProgress() {}, hideProgress() {},
  _uploadStart() {}, _uploadEnd() {}, loadHistory: async () => {}, pollProgressForRow() {}, loadFolders() {},
  renderPendingFiles() {}, clearPendingFiles() { ctx.limpou = true; },
  showToast: (m, t) => avisos.push(m), limpou: false };
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
vm.runInContext("pendingFiles = ['a', 'b', 'c', 'd'];", ctx);
(async () => {
  await ctx.startTranscription();
  const r1 = { enviados: enviados.splice(0), resto: vm.runInContext('pendingFiles', ctx), limpou: ctx.limpou,
               avisos: avisos.splice(0) };
  // 2ª rodada, servidor livre: o status do 429 anterior não pode travar a fila
  resposta = () => 200;
  await ctx.startTranscription();
  const r2 = { enviados: enviados.splice(0), limpou: ctx.limpou };
  // 3ª rodada: um 413 (grande demais) no meio NÃO para a fila
  ctx.limpou = false;
  vm.runInContext("pendingFiles = ['x', 'grande', 'y'];", ctx);
  resposta = (nome) => (nome === 'grande' ? 413 : 200);
  await ctx.startTranscription();
  const r3 = { enviados: enviados.splice(0), limpou: ctx.limpou };
  console.log(JSON.stringify({ r1, r2, r3 }));
})().catch(e => { console.error(e); process.exit(1); });
""")
    r1, r2, r3 = r["r1"], r["r2"], r["r3"]
    assert r1["enviados"] == ["a", "b"] and r1["resto"] == ["b", "c", "d"] and r1["limpou"] is False, r
    assert any("continuam selecionados" in a for a in r1["avisos"]), r
    assert r2 == {"enviados": ["b", "c", "d"], "limpou": True}, r
    assert r3 == {"enviados": ["x", "grande", "y"], "limpou": True}, r


def test_tela_enviar_para_no_429_e_deixa_so_os_que_faltam_no_campo():
    # Revisão volta 12: o campo guardava os já enviados e o próximo clique os duplicava.
    codigo = _ler("static/js/pages/enviar.js")
    r = _node(f"const CODIGO = {json.dumps(codigo)};\n" + r"""
const vm = require('vm');
const els = {};
function el(id) { return els[id] || (els[id] = { id, value: '', checked: false, disabled: false,
  files: id === 'enviar-files' ? ['a', 'b', 'c', 'd'] : [] }); }
const enviados = [], avisos = [];
let resposta = (f) => (f === 'c' ? 429 : 200);
class DataTransfer { constructor() { const l = []; this.items = { add: (f) => l.push(f) }; this.files = l; } }
const ctx = { console, JSON, Promise, Array, DataTransfer,
  document: { getElementById: el, querySelector: () => null, querySelectorAll: () => [] },
  _ultimoEnvioStatus: 0,
  sendFile: async (f) => { enviados.push(f); const st = resposta(f); ctx._ultimoEnvioStatus = st === 200 ? 0 : st;
                           return st === 200; },
  _extractUrlsFromText: () => [], showToast: (m) => avisos.push(m), loadFolders: async () => {},
  loadHistory: async () => {} };
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(CODIGO, ctx);
for (const nome of ['_enviarPastaEscolhida', '_enviarRenderRecentes', '_enviarCarregarKb', 'enviarAtualizarResumo',
                    '_enviarPopularPastas', '_enviarPastaCobertora']) {
  vm.runInContext(`${nome} = ${nome === '_enviarPastaEscolhida' ? "() => ({ ok: true, folder: '' })" : '() => true'};`, ctx);
}
(async () => {
  await ctx.enviarTudo();
  const r1 = { enviados: enviados.splice(0), campo: Array.from(el('enviar-files').files), avisos: avisos.splice(0) };
  resposta = () => 200;
  await ctx.enviarTudo();
  console.log(JSON.stringify({ r1, r2: enviados.splice(0) }));
})().catch(e => { console.error(e); process.exit(1); });
""")
    assert r["r1"]["enviados"] == ["a", "b", "c"] and r["r1"]["campo"] == ["c", "d"], r
    assert any("Envio interrompido" in a for a in r["r1"]["avisos"]), r
    assert r["r2"] == ["c", "d"], r                         # nada de reenviar a e b
