/*
 * roteiros.js — tela "Roteiros": o método Mestre Viral (INICIAR_AQUI + V7) com o Claude.
 *
 * Lista de roteiros à esquerda; à direita o formulário (perguntas do método, fonte da
 * história, palavra-semente e CTA escolhidos pelo usuário), a conversa com o texto chegando
 * ao vivo e o campo de ajustes; para o admin, Configurações (método, modelo, esforço, internet).
 *
 * Dados: /api/roteiros. Funções puras no topo, exportadas por module.exports para os testes.
 * SEGURANÇA: texto de usuário e da IA só por textContent (nunca HTML montado de texto).
 */
(function () {
  'use strict';

  var API = '/api/roteiros';
  var POLL_MS = 1000;
  var FONTES = [['nenhuma', 'Só o que escrevi acima'], ['texto', 'Colar a notícia ou um texto'],
                ['link', 'Link da notícia ou do vídeo'], ['transcricao', 'Uma transcrição do sistema'],
                ['pesquisar', 'Pesquisar na internet']];
  var DURACOES = [['padrao', 'Padrão (~150 s)'], ['60', '60 s'], ['90', '90 s'], ['150', '150 s']];
  var ENTREGAS = [['enxuta', 'Enxuta'], ['completa', 'Completa (A a G)'], ['rotina', 'Modo rotina']];
  var TONS = [['', 'Do método'], ['emotivo', 'Mais emotivo'], ['leve', 'Mais leve'],
              ['firme', 'Mais firme'], ['direto', 'Mais curto e direto']];
  var MOMENTOS = [['', 'Não informar'], ['sim', 'Sim, é tema do momento'], ['nao', 'Não é tema do momento'],
                  ['nao_sei', 'Não sei, verifique']];
  var OFERTAS = [['', 'Não informar'], ['gratis', 'Grátis'], ['paga', 'Paga']];
  var CANAIS = [['', 'Não informar'], ['dm', 'Direct (DM)'], ['link', 'Link na bio'], ['whatsapp', 'WhatsApp'], ['outro', 'Outro']];
  var AUTOMACOES = [['', 'Não informar'], ['sim', 'Sim, existe automação de DM'], ['nao', 'Não existe automação']];
  // Passo 4 do INICIAR_AQUI + comandos da seção 12 do V7.
  var AJUSTES = [['', 'Pedir um ajuste…'],
    ['só alavanca', 'Refazer a alavanca (5 opções)'], ['só fechamento', 'Refazer o fechamento (fading, conexão e CTA)'],
    ['versão 60s', 'Mudar a duração: 60 s'], ['versão 90s', 'Mudar a duração: 90 s'], ['versão 150s', 'Mudar a duração: 150 s'],
    ['versão venda', 'Fazer a versão de venda'], ['continuação', 'Criar a continuação'],
    ['entrega enxuta', 'Mostrar só a entrega enxuta'], ['modo rotina', 'Modo rotina (pacote para publicar)'],
    ['analisar roteiro', 'Analisar este roteiro'], ['reescrever', 'Reescrever mantendo os fatos']];
  var STATE_LABEL = { idle: 'Pronto', running: 'Gerando', error: 'Erro' };

  // ─────────────────────────────────────────────────────────────
  //  Funções puras
  // ─────────────────────────────────────────────────────────────

  function fmtDate(ts) {
    var d = new Date((Number(ts) || 0) * 1000);
    if (isNaN(d.getTime())) return '';
    var p = function (n) { return String(n).padStart(2, '0'); };
    return p(d.getDate()) + '/' + p(d.getMonth() + 1) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function safeUrl(u) {
    u = String(u || '').trim();
    return /^https?:\/\//i.test(u) ? u : null;
  }

  // Inline: **negrito**, *itálico*, `código`, [texto](url). Devolve pedaços {t, k, href}.
  function parseInline(s) {
    var out = [];
    var re = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|\*[^*\s][^*]*\*)/g;
    var last = 0, m;
    s = String(s || '');
    while ((m = re.exec(s)) !== null) {
      if (m.index > last) out.push({ t: s.slice(last, m.index), k: 'text' });
      var tok = m[0];
      if (tok.slice(0, 2) === '**') out.push({ t: tok.slice(2, -2), k: 'b' });
      else if (tok[0] === '`') out.push({ t: tok.slice(1, -1), k: 'code' });
      else if (tok[0] === '[') {
        var mm = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(tok);
        var href = mm ? safeUrl(mm[2]) : null;
        out.push(href ? { t: mm[1], k: 'a', href: href } : { t: tok, k: 'text' });
      } else out.push({ t: tok.slice(1, -1), k: 'i' });
      last = m.index + tok.length;
    }
    if (last < s.length) out.push({ t: s.slice(last), k: 'text' });
    return out;
  }

  function splitRow(line) {
    var t = line.trim();
    if (t[0] === '|') t = t.slice(1);
    if (t[t.length - 1] === '|') t = t.slice(0, -1);
    return t.split('|').map(function (c) { return c.trim(); });
  }

  // Markdown simples em blocos: h, p, ul, ol, quote, hr, table.
  function parseMd(text) {
    var lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
    var blocks = [], i = 0, para = [];
    function flush() { if (para.length) { blocks.push({ type: 'p', text: para.join(' ') }); para = []; } }
    while (i < lines.length) {
      var ln = lines[i], t = ln.trim();
      var hm = /^(#{1,6})\s+(.*)$/.exec(t);
      if (!t) { flush(); i++; continue; }
      if (hm) { flush(); blocks.push({ type: 'h', level: Math.min(hm[1].length, 4), text: hm[2] }); i++; continue; }
      if (/^(-{3,}|\*{3,}|_{3,})$/.test(t)) { flush(); blocks.push({ type: 'hr' }); i++; continue; }
      if (t[0] === '|' && i + 1 < lines.length && /^\|?\s*:?-{2,}/.test(lines[i + 1].trim())) {
        flush();
        var head = splitRow(t), rows = [];
        i += 2;
        while (i < lines.length && lines[i].trim()[0] === '|') { rows.push(splitRow(lines[i])); i++; }
        blocks.push({ type: 'table', head: head, rows: rows });
        continue;
      }
      if (/^[-*•]\s+/.test(t)) {
        flush();
        var items = [];
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) { items.push(lines[i].trim().replace(/^[-*•]\s+/, '')); i++; }
        blocks.push({ type: 'ul', items: items });
        continue;
      }
      if (/^\d+[.)]\s+/.test(t)) {
        flush();
        var oitems = [];
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) { oitems.push(lines[i].trim().replace(/^\d+[.)]\s+/, '')); i++; }
        blocks.push({ type: 'ol', items: oitems });
        continue;
      }
      if (t[0] === '>') {
        flush();
        var q = [];
        while (i < lines.length && lines[i].trim()[0] === '>') { q.push(lines[i].trim().replace(/^>\s?/, '')); i++; }
        blocks.push({ type: 'quote', text: q.join(' ') });
        continue;
      }
      para.push(t);
      i++;
    }
    flush();
    return blocks;
  }

  // Divide a resposta em seções pelos títulos de nível 1 ou 2 (a entrega do V7 vem em blocos A a G).
  // Menos de 2 títulos: uma seção só, sem título.
  function splitSections(text) {
    var lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
    var out = [], cur = { title: null, body: [] };
    lines.forEach(function (ln) {
      var tl = ln.trim();
      // título "## ..." ou uma linha só em negrito que abre um bloco do método: **(A) FICHA ...**
      var m = /^#{1,2}\s+(.*)$/.exec(tl) || /^\*\*(\([A-G]\)[^*]{2,120})\*\*:?$/.exec(tl);
      if (m) { if (cur.title !== null || cur.body.join('').trim()) out.push(cur); cur = { title: m[1].trim(), body: [] }; }
      else cur.body.push(ln);
    });
    if (cur.title !== null || cur.body.join('').trim()) out.push(cur);
    var titulados = out.filter(function (x) { return x.title !== null; }).length;
    if (titulados < 2) return [{ title: null, body: String(text || '') }];
    return out.map(function (x) { return { title: x.title, body: x.body.join('\n') }; });
  }

  // Qual seção abre sozinha: a do roteiro pronto para gravar; senão a primeira.
  function openIndex(sections) {
    for (var i = 0; i < sections.length; i++) {
      if (/roteiro|\(C\)/i.test(sections[i].title || '')) return i;
    }
    return 0;
  }

  // O que falta no formulário para poder gerar (mensagens para a tela).
  function formErrors(f) {
    var e = [];
    if (!f.sorteia && (!f.historia || f.historia.trim().length < 10)) e.push('Conte a história ou marque "sorteia".');
    if (f.sorteia && (!f.referencia || f.referencia.trim().length < 20)) e.push('Cole a lista para sortear.');
    if (!f.sorteia && f.fonte === 'texto' && (!f.referencia || f.referencia.trim().length < 20)) e.push('Cole o texto de referência.');
    if (!f.sorteia && f.fonte === 'link' && !safeUrl(f.link)) e.push('Cole um link que comece com http:// ou https://.');
    if (!f.sorteia && f.fonte === 'transcricao' && !f.transcricao) e.push('Escolha a transcrição.');
    if (f.semente !== 'sim' && f.semente !== 'nao') e.push('Escolha se tem palavra-semente.');
    if (['nenhum', 'comentar', 'seguir'].indexOf(f.cta) < 0) e.push('Escolha o CTA do final.');
    if (f.cta === 'comentar' && !String(f.cta_palavra || '').trim()) e.push('Diga a palavra do CTA de comentar.');
    return e;
  }

  // A 1ª mensagem do usuário é o formulário montado pelo servidor: na tela mostra só o começo.
  function firstMessageSummary(text) {
    var t = String(text || '');
    var cut = t.indexOf('<conteudo>');
    var head = cut >= 0 ? t.slice(0, cut).trim() : t;
    return { head: head, hasRef: cut >= 0, refChars: cut >= 0 ? t.length - cut : 0 };
  }

  function emptyForm(settings) {
    return { historia: '', fonte: 'nenhuma', referencia: '', link: '', transcricao: '', transcricaoNome: '',
             desfecho: '', dor: '', semente: '', semente_palavra: '', cta: '', cta_palavra: '', cta_oferta: '',
             duracao: 'padrao', entrega: 'enxuta', comentario: '', sorteia: false, desfechoPesquisa: false,
             dorEscolhe: false, momento: '', serie: false, serie_link: '', oferta_tipo: '', canal: '', automacao: '',
             tom: '', nao_pode_faltar: '', nao_quer: '', clipes: '', historico: '',
             model: (settings && settings.model) || '', effort: (settings && settings.effort) || '' };
  }

  // ─────────────────────────────────────────────────────────────
  //  DOM
  // ─────────────────────────────────────────────────────────────

  function h(tag, props) {
    var el = document.createElement(tag);
    var p = props || {};
    Object.keys(p).forEach(function (k) {
      var v = p[k];
      if (v == null || v === false) return;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k.slice(0, 2) === 'on') el.addEventListener(k.slice(2), v);
      else if (k === 'value') el.value = v;
      else if (k === 'checked' || k === 'disabled' || k === 'hidden' || k === 'readOnly') el[k] = !!v;
      else el.setAttribute(k, v === true ? '' : String(v));
    });
    for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function add(el, c) {
    if (c == null || c === false) return;
    if (Array.isArray(c)) { c.forEach(function (x) { add(el, x); }); return; }
    el.appendChild(typeof c === 'string' || typeof c === 'number' ? document.createTextNode(String(c)) : c);
  }
  function clear(el) { while (el && el.firstChild) el.removeChild(el.firstChild); }

  function inlineNodes(s) {
    return parseInline(s).map(function (p) {
      if (p.k === 'b') return h('strong', { text: p.t });
      if (p.k === 'i') return h('em', { text: p.t });
      if (p.k === 'code') return h('code', { text: p.t });
      if (p.k === 'a') return h('a', { href: p.href, target: '_blank', rel: 'noopener noreferrer', text: p.t });
      return document.createTextNode(p.t);
    });
  }

  function renderMd(text) {
    var box = h('div', { class: 'rt-md' });
    parseMd(text).forEach(function (b) {
      if (b.type === 'h') add(box, h('h' + b.level, null, inlineNodes(b.text)));
      else if (b.type === 'p') add(box, h('p', null, inlineNodes(b.text)));
      else if (b.type === 'hr') add(box, h('hr'));
      else if (b.type === 'quote') add(box, h('blockquote', null, inlineNodes(b.text)));
      else if (b.type === 'ul' || b.type === 'ol') add(box, h(b.type, null, b.items.map(function (it) { return h('li', null, inlineNodes(it)); })));
      else if (b.type === 'table') {
        add(box, h('div', { class: 'rt-table' }, h('table', null,
          h('thead', null, h('tr', null, b.head.map(function (c) { return h('th', null, inlineNodes(c)); }))),
          h('tbody', null, b.rows.map(function (r) { return h('tr', null, r.map(function (c) { return h('td', null, inlineNodes(c)); })); })))));
      }
    });
    return box;
  }

  async function api(method, path, body) {
    var opt = { method: method, headers: {}, credentials: 'same-origin' };
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    var r = await fetch(API + path, opt);
    var data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) {
      var msg = (data && typeof data.detail === 'string') ? data.detail
        : (data && Array.isArray(data.detail) ? 'Algum campo passou do tamanho permitido.' : 'Erro ' + r.status + '. Tente de novo.');
      var err = new Error(msg);
      err.status = r.status;
      throw err;
    }
    return data;
  }

  function toast(msg, type) { if (typeof window.showToast === 'function') window.showToast(msg, type || ''); }

  async function copyText(t) {
    try { await navigator.clipboard.writeText(t); toast('Copiado.', 'success'); }
    catch (e) { toast('Não consegui copiar. Selecione o texto e copie.', 'error'); }
  }

  // ─────────────────────────────────────────────────────────────
  //  Estado
  // ─────────────────────────────────────────────────────────────
  var S = { root: null, boot: null, view: 'new', openId: null, conv: null, form: null, picks: null,
            pickQ: '', sending: false, pollT: null, draft: '', msgModel: '', msgEffort: '', cfg: null,
            metodoEdit: null, open: {}, keyDraft: {}, keyTest: {} };

  function isAdmin() { return S.boot && S.boot.role === 'admin'; }

  async function load() {
    try { S.boot = await api('GET', ''); }
    catch (e) { S.boot = null; renderError(e.message); return; }
    if (!S.form) S.form = emptyForm(S.boot.settings);
    render();
  }

  var CONFIG_URL = '/configuracoes/roteiros';

  function mount(root) {
    S.root = root;
    var q = new URLSearchParams(location.search);
    var id = Number(q.get('id'));
    load().then(function () {
      if (!S.boot) return;
      // link antigo /roteiros?v=config: as configurações agora ficam em Configurações e Integrações
      if (q.get('v') === 'config' && isAdmin()) { location.replace(CONFIG_URL); return; }
      if (id) openConv(id);
    });
  }

  // Aba Roteiros de Configurações e Integrações: só a tela de configurações, sem a lista.
  function mountConfig(root) {
    S.root = root;
    S.configOnly = true;
    load().then(function () { if (S.boot) openConfig(); });
  }

  function setUrl() {
    if (S.configOnly) return;
    var p = new URLSearchParams();
    if (S.view === 'conv' && S.openId) p.set('id', String(S.openId));
    var qs = p.toString();
    history.replaceState(null, '', location.pathname + (qs ? '?' + qs : ''));
  }

  function renderError(msg) {
    clear(S.root);
    add(S.root, h('div', { class: 'rt-pane' }, h('div', { class: 'rt-banner rt-banner-err', text: msg || 'Não foi possível abrir Roteiros.' }),
      h('div', null, h('button', { class: 'rt-btn', type: 'button', onclick: load }, 'Tentar de novo'))));
  }

  function render() {
    if (!S.boot) return;
    clear(S.root);
    if (S.configOnly) { add(S.root, renderConfig()); return; }
    var shell = h('div', { class: 'rt-shell' }, renderSide(), h('main', { class: 'rt-main' }, renderMain()));
    add(S.root, shell);
    setUrl();
  }

  function renderSide() {
    var tabs = isAdmin() ? h('a', { class: 'rt-config-link', href: CONFIG_URL }, 'Configurar Roteiros (chave, modelo, método)') : null;
    var lista = h('div', { class: 'rt-list', role: 'list' });
    var convs = S.boot.conversas || [];
    if (!convs.length) add(lista, h('div', { class: 'rt-empty', text: 'Nenhum roteiro ainda. Comece pelo botão acima.' }));
    convs.forEach(function (c) {
      var badge = c.state === 'running' ? h('span', { class: 'rt-badge rt-badge-run', text: 'Gerando' })
        : c.state === 'error' ? h('span', { class: 'rt-badge rt-badge-err', text: 'Erro' }) : null;
      add(lista, h('button', { class: 'rt-item', type: 'button', role: 'listitem',
        'aria-current': S.view === 'conv' && S.openId === c.id ? 'true' : null,
        onclick: function () { openConv(c.id); } },
        h('span', { class: 'rt-item-title', text: c.title }),
        h('span', { class: 'rt-item-meta' }, fmtDate(c.updated_at), badge,
          isAdmin() && c.owner_label && c.owner_label !== 'Você' ? h('span', { class: 'rt-badge', text: c.owner_label }) : null)));
    });
    return h('aside', { class: 'rt-side', 'aria-label': 'Meus roteiros' },
      h('div', { class: 'rt-side-head' }, tabs,
        h('button', { class: 'rt-btn rt-btn-primary', type: 'button', onclick: newRoteiro }, '+ Novo roteiro')),
      lista);
  }

  function readyBanner() {
    var ai = S.boot.ai || {};
    var sim = ai.simulado ? h('div', { class: 'rt-banner rt-banner-info', text: 'Modo simulado: as respostas são de teste e não usam a API do Claude.' }) : null;
    if (ai.ok) return sim;
    var msgs = [];
    if (!ai.metodo) msgs.push(isAdmin() ? 'Carregue o método (V7 e INICIAR_AQUI) em Configurações e Integrações → Roteiros.' : 'O método ainda não foi carregado. Peça ao admin.');
    if (!ai.chave) msgs.push(isAdmin() ? 'Coloque a chave da API do Claude em Configurações e Integrações → Roteiros.' : 'Falta a chave da API do Claude. Peça ao admin.');
    return h('div', { style: 'display:flex;flex-direction:column;gap:8px' }, sim, h('div', { class: 'rt-banner rt-banner-warn' }, h('span', { text: msgs.join(' ') }),
      isAdmin() ? h('a', { class: 'rt-btn rt-btn-sm', href: CONFIG_URL }, 'Abrir as configurações') : null));
  }

  function renderMain() {
    if (S.view === 'conv' && S.conv) return renderConv();
    return renderForm();
  }

  function newRoteiro() {
    stopPoll();
    S.view = 'new'; S.openId = null; S.conv = null;
    S.form = emptyForm(S.boot.settings);
    render();
  }

  // ─────────────────────────────────────────────────────────────
  //  Formulário
  // ─────────────────────────────────────────────────────────────

  function field(label, input, hint, req) {
    return h('label', { class: 'rt-field' }, h('span', { class: 'rt-label' }, label, req ? h('span', { class: 'rt-req', text: ' *' }) : null),
      input, hint ? h('span', { class: 'rt-hint', text: hint }) : null);
  }

  function choices(name, opts, cur, onpick) {
    return h('div', { class: 'rt-choices', role: 'group', 'aria-label': name }, opts.map(function (o) {
      return h('button', { class: 'rt-choice', type: 'button', 'aria-pressed': cur === o[0] ? 'true' : 'false',
        onclick: function () { onpick(o[0]); } }, o[1]);
    }));
  }

  function textarea(key, rows, ph) {
    return h('textarea', { class: 'rt-textarea', rows: rows || 3, placeholder: ph || '', value: S.form[key],
      oninput: function (e) { S.form[key] = e.target.value; } });
  }
  function input(key, ph, max) {
    return h('input', { class: 'rt-input', type: 'text', placeholder: ph || '', maxlength: max || 300, value: S.form[key],
      oninput: function (e) { S.form[key] = e.target.value; } });
  }
  function select(key, opts) {
    var s = h('select', { class: 'rt-select', onchange: function (e) { S.form[key] = e.target.value; } },
      opts.map(function (o) { return h('option', { value: o[0], text: o[1] }); }));
    s.value = S.form[key];
    return s;
  }

  function check(key, label, onchange) {
    return h('label', { class: 'rt-check' }, h('input', { type: 'checkbox', checked: !!S.form[key],
      onchange: function (e) { S.form[key] = e.target.checked; if (onchange) onchange(e.target.checked); render(); } }), h('span', { text: label }));
  }

  function selectOpts(key, opts, onchange, aria) {
    var s = h('select', { class: 'rt-select', 'aria-label': aria || null, onchange: function (e) { S.form[key] = e.target.value; if (onchange) onchange(e.target.value); render(); } },
      opts.map(function (o) { return h('option', { value: o[0], text: o[1] }); }));
    s.value = S.form[key];
    return s;
  }

  // Seção que abre e fecha (lembra o que o usuário deixou aberto).
  function section(id, title, hint, body, opts) {
    opts = opts || {};
    if (!(id in S.open)) S.open[id] = !!opts.open;
    var d = h('details', { class: 'rt-sec', open: S.open[id] || null,
      ontoggle: function (e) { S.open[id] = e.target.open; } },
      h('summary', { class: 'rt-sec-sum' }, h('span', { class: 'rt-sec-title' }, title, opts.req ? h('span', { class: 'rt-req', text: ' *' }) : null),
        opts.badge ? h('span', { class: 'rt-badge' + (opts.badgeOk ? ' rt-badge-ok' : ''), text: opts.badge }) : null,
        hint ? h('span', { class: 'rt-sec-hint', text: hint }) : null),
      h('div', { class: 'rt-sec-body' }, body));
    return d;
  }

  function renderForm() {
    var f = S.form;
    var web = S.boot.ai && S.boot.ai.web;
    var fontes = FONTES.filter(function (o) { return web || (o[0] !== 'link' && o[0] !== 'pesquisar'); });

    var fonteExtra = null;
    if (f.sorteia) fonteExtra = field('Lista de narrativas para sortear', textarea('referencia', 8, 'Cole a lista (a "Lista de Narrativas de Alto Impacto Emocional" ou a sua). Ele lê o corpo de cada entrada, não só a manchete.'), null, true);
    else if (f.fonte === 'texto') fonteExtra = field('Notícia ou texto de referência', textarea('referencia', 8, 'Cole aqui a notícia, a transcrição ou suas anotações.'), 'Até ' + (S.boot.limits.referencia).toLocaleString('pt-BR') + ' caracteres.', true);
    else if (f.fonte === 'link') fonteExtra = field('Link da notícia ou do vídeo', input('link', 'https://...', 2000), 'O Claude abre o link pela própria API.', true);
    else if (f.fonte === 'transcricao') fonteExtra = renderPicker();
    else if (f.fonte === 'pesquisar') fonteExtra = h('div', { class: 'rt-hint', text: 'O Claude pesquisa a história e as fontes (jornalísticas ou institucionais) antes de confirmar os fatos.' });

    var hist = h('textarea', { class: 'rt-textarea', rows: 4, disabled: f.sorteia, value: f.sorteia ? '' : f.historia,
      placeholder: f.sorteia ? 'Marcado "sorteia": ele escolhe uma da lista abaixo.' : 'Cole o link da notícia ou do vídeo, ou conte com suas palavras.',
      oninput: function (e) { S.form.historia = e.target.value; } });
    var desf = h('input', { class: 'rt-input', type: 'text', maxlength: 2000, disabled: f.desfechoPesquisa,
      value: f.desfechoPesquisa ? '' : f.desfecho, placeholder: f.desfechoPesquisa ? 'Ele pesquisa o desfecho.' : 'Como a história termina',
      oninput: function (e) { S.form.desfecho = e.target.value; } });
    var dor = h('input', { class: 'rt-input', type: 'text', maxlength: 1000, disabled: f.dorEscolhe,
      value: f.dorEscolhe ? '' : f.dor, placeholder: f.dorEscolhe ? 'Ele escolhe a dor que a história sustenta.' : 'Ex.: gente que se sente invisível no trabalho',
      oninput: function (e) { S.form.dor = e.target.value; } });

    var perguntas = h('div', { class: 'rt-card' },
      h('div', { class: 'rt-card-title', text: 'Vamos criar seu roteiro. Me responde 3 coisas:' }),
      h('div', { class: 'rt-field' }, h('span', { class: 'rt-label' }, '1. Qual é a história?', h('span', { class: 'rt-req', text: ' *' })),
        h('span', { class: 'rt-hint', text: 'Pode colar o link da notícia ou do vídeo, contar com suas palavras ou escrever "sorteia" para eu escolher uma da lista.' }),
        hist, check('sorteia', 'Sorteia: escolhe uma da minha lista')),
      f.sorteia ? null : field('De onde vem a história?', selectOpts('fonte', fontes, null, 'De onde vem a história')),
      fonteExtra,
      h('div', { class: 'rt-field' }, h('span', { class: 'rt-label', text: '2. Qual é o desfecho?' }),
        h('span', { class: 'rt-hint', text: 'Como a história termina, ou qual final você quer destacar. Se não souber, escreva "pesquisa" que eu descubro.' }),
        desf, check('desfechoPesquisa', 'Não sei: pesquisa')),
      h('div', { class: 'rt-field' }, h('span', { class: 'rt-label', text: '3. Qual dor você quer abordar?' }),
        h('span', { class: 'rt-hint', text: 'Do jeito que você falaria, por exemplo "gente que se sente invisível no trabalho", ou "escolhe você".' }),
        dor, check('dorEscolhe', 'Escolhe você')));

    var venda = f.cta === 'comentar' ? h('div', { class: 'rt-sub-card' },
      h('div', { class: 'rt-label', text: 'Vídeo de venda: palavra-chave e oferta' }),
      h('div', { class: 'rt-row' },
        field('Palavra que a pessoa comenta', input('cta_palavra', 'Ex.: PORTA', 30), null, true),
        field('O que ela recebe', input('cta_oferta', 'Ex.: aula grátis', 300))),
      h('div', { class: 'rt-row' },
        field('Oferta', selectOpts('oferta_tipo', OFERTAS)), field('Canal', selectOpts('canal', CANAIS)),
        field('Automação de DM', selectOpts('automacao', AUTOMACOES)))) : null;
    var escolhasOk = (f.semente === 'sim' || f.semente === 'nao') && ['nenhum', 'comentar', 'seguir'].indexOf(f.cta) >= 0;
    var escolhas = section('escolhas', 'Antes de eu escrever, escolha duas coisas', 'Palavra-semente e CTA no final', [
      h('div', { class: 'rt-row' },
        field('Palavra-semente', selectOpts('semente', [['', 'Escolha…'], ['sim', 'Sim, tem palavra-semente'], ['nao', 'Não tem']]),
          'Um objeto ou verbo da história que aparece nela e volta no fecho.', true),
        field('CTA no final', selectOpts('cta', [['', 'Escolha…'], ['nenhum', 'Nenhum (vídeo de valor)'], ['comentar', 'Comentar uma palavra (venda)'], ['seguir', 'Seguir o perfil']]), null, true)),
      f.semente === 'sim' ? field('Qual palavra? (opcional)', input('semente_palavra', 'Em branco: ele sugere na confirmação', 60)) : null,
      venda], { open: true, req: true, badge: escolhasOk ? 'Escolhido' : 'Falta escolher', badgeOk: escolhasOk });

    var nComent = ['nao_pode_faltar', 'nao_quer', 'clipes', 'comentario'].filter(function (k) { return String(f[k] || '').trim(); }).length
      + (f.tom ? 1 : 0) + (f.duracao !== 'padrao' ? 1 : 0) + (f.entrega !== 'enxuta' ? 1 : 0);
    var comentario = section('comentario', 'Quer acrescentar algum comentário?', 'Duração, tom, um detalhe que não pode faltar, clipes ou algo que não quer que apareça', [
      h('div', { class: 'rt-row' }, field('Duração', selectOpts('duracao', DURACOES)), field('Tom', selectOpts('tom', TONS)),
        field('Entrega', selectOpts('entrega', ENTREGAS))),
      h('p', { class: 'rt-hint', text: 'Entrega enxuta: ficha, roteiro e o que verificar. Completa: os blocos A a G do método. Modo rotina: pacote para gravar e publicar no dia.' }),
      field('Um detalhe da história que não pode faltar', textarea('nao_pode_faltar', 2)),
      field('Algo que você não quer que apareça', textarea('nao_quer', 2)),
      field('Clipes que vai usar', textarea('clipes', 3, 'Um por linha: link e duração. Ex.: https://... (12 s)')),
      field('Outro comentário', textarea('comentario', 2))], { badge: nComent ? nComent + ' preenchido' + (nComent > 1 ? 's' : '') : null, badgeOk: true });

    var momento = section('momento', 'É do momento ou continuação?', 'Tema da semana ou sequência de um vídeo que já foi ao ar', [
      field('É tema do momento?', selectOpts('momento', MOMENTOS)),
      check('serie', 'É continuação de um vídeo anterior'),
      f.serie ? field('Link do vídeo anterior', input('serie_link', 'https://...', 2000)) : null],
      { badge: (f.momento || f.serie) ? 'Preenchido' : null, badgeOk: true });

    var historico = section('historico', 'Últimos fechos e bordões do perfil', 'Para ele não repetir fecho, bordão nem pauta', [
      field('Cole os últimos fechos e bordões (ou o histórico do perfil)', textarea('historico', 4, 'Um por linha'))],
      { badge: f.historico.trim() ? 'Preenchido' : null, badgeOk: true });

    var adminSec = isAdmin() ? section('modelo', 'Modelo e esforço', 'Só o admin vê', [h('div', { class: 'rt-row' },
      field('Modelo', select('model', S.boot.catalog.models.map(function (m) { return [m.id, m.label]; }))),
      field('Esforço', select('effort', S.boot.catalog.efforts.map(function (m) { return [m.id, m.label]; })), 'Haiku ignora o esforço.'))],
      { badge: labelModel(f.model) + ' · ' + labelEffort(f.effort) }) : null;

    var errs = formErrors(f);
    var podeGerar = S.boot.ai.ok && !errs.length && !S.sending;
    return h('div', { class: 'rt-pane' },
      h('div', null, h('h1', { class: 'rt-h1', text: 'Novo roteiro' }),
        h('p', { class: 'rt-sub', text: 'O Claude confirma o que entendeu, você ajusta ou diz "pode fazer", e ele entrega o roteiro.' })),
      readyBanner(), perguntas, escolhas, comentario, momento, historico, adminSec,
      h('div', { class: 'rt-actions' },
        h('button', { class: 'rt-btn rt-btn-primary rt-btn-lg', type: 'button', disabled: !podeGerar, onclick: submitForm }, S.sending ? 'Enviando…' : 'Gerar roteiro'),
        errs.length && S.boot.ai.ok ? h('span', { class: 'rt-hint', text: 'Falta: ' + errs.join(' ') }) : null));
  }

  function renderPicker() {
    var box = h('div', { class: 'rt-field' }, h('span', { class: 'rt-label' }, 'Transcrição de referência', h('span', { class: 'rt-req', text: ' *' })));
    var q = h('input', { class: 'rt-input', type: 'search', placeholder: 'Buscar pelo nome…', maxlength: 200, value: S.pickQ,
      oninput: function (e) { S.pickQ = e.target.value; clearTimeout(S.pickT); S.pickT = setTimeout(loadPicks, 300); } });
    add(box, q);
    var lista = h('div', { class: 'rt-picklist', role: 'listbox', 'aria-label': 'Transcrições' });
    if (S.picks == null) { add(lista, h('div', { class: 'rt-empty', text: 'Carregando…' })); loadPicks(); }
    else if (!S.picks.length) add(lista, h('div', { class: 'rt-empty', text: 'Nenhuma transcrição encontrada.' }));
    else S.picks.forEach(function (t) {
      add(lista, h('button', { class: 'rt-pick', type: 'button', 'aria-pressed': S.form.transcricao === t.file ? 'true' : 'false',
        onclick: function () { S.form.transcricao = t.file; S.form.transcricaoNome = t.name; render(); } },
        h('span', { text: t.name }), h('small', { text: (t.words ? t.words + ' palavras · ' : '') + String(t.date || '').slice(0, 10) })));
    });
    add(box, lista);
    if (S.form.transcricaoNome) add(box, h('span', { class: 'rt-hint', text: 'Escolhida: ' + S.form.transcricaoNome }));
    return box;
  }

  async function loadPicks() {
    try {
      var r = await api('GET', '/transcricoes?q=' + encodeURIComponent(S.pickQ || ''));
      S.picks = r.items || [];
    } catch (e) { S.picks = []; toast(e.message, 'error'); }
    if (S.view === 'new' && S.form.fonte === 'transcricao') render();
  }

  async function submitForm() {
    var f = S.form;
    var body = { historia: f.historia, desfecho: f.desfecho, dor: f.dor, fonte: f.fonte, referencia: f.fonte === 'texto' ? f.referencia : '',
      link: f.fonte === 'link' ? f.link.trim() : '', transcricao: f.fonte === 'transcricao' ? f.transcricao : '',
      semente: f.semente, semente_palavra: f.semente === 'sim' ? f.semente_palavra : '', cta: f.cta,
      cta_palavra: f.cta === 'comentar' ? f.cta_palavra : '', cta_oferta: f.cta === 'comentar' ? f.cta_oferta : '',
      duracao: f.duracao, entrega: f.entrega, comentario: f.comentario, sorteia: !!f.sorteia,
      momento: f.momento, serie: !!f.serie, serie_link: f.serie ? f.serie_link.trim() : '',
      oferta_tipo: f.cta === 'comentar' ? f.oferta_tipo : '', canal: f.cta === 'comentar' ? f.canal : '',
      automacao: f.cta === 'comentar' ? f.automacao : '', tom: f.tom, nao_pode_faltar: f.nao_pode_faltar,
      nao_quer: f.nao_quer, clipes: f.clipes, historico: f.historico };
    if (f.sorteia) { body.historia = ''; body.referencia = f.referencia; body.fonte = 'lista'; }
    if (f.desfechoPesquisa) body.desfecho = 'pesquisa';
    if (f.dorEscolhe) body.dor = 'escolhe você';
    if (isAdmin()) { body.model = f.model; body.effort = f.effort; }
    S.sending = true; render();
    try {
      var r = await api('POST', '', body);
      S.sending = false;
      await refreshList();
      openConv(r.id);
    } catch (e) { S.sending = false; render(); toast(e.message, 'error'); }
  }

  async function refreshList() {
    try { var b = await api('GET', ''); S.boot.conversas = b.conversas; S.boot.ai = b.ai; } catch (e) { /* mantém a lista atual */ }
  }

  // ─────────────────────────────────────────────────────────────
  //  Conversa
  // ─────────────────────────────────────────────────────────────

  async function openConv(id) {
    stopPoll();
    try { S.conv = await api('GET', '/' + id); }
    catch (e) { toast(e.message, 'error'); S.view = 'new'; render(); return; }
    S.openId = id; S.view = 'conv';
    S.msgModel = S.conv.conversa.model || (S.boot.settings || {}).model;
    S.msgEffort = S.conv.conversa.effort || (S.boot.settings || {}).effort;
    render();
    if (S.conv.conversa.state === 'running') startPoll();
  }

  function stopPoll() { if (S.pollT) { clearTimeout(S.pollT); S.pollT = null; } }
  function startPoll() { stopPoll(); S.pollT = setTimeout(poll, POLL_MS); }

  async function poll() {
    S.pollT = null;
    if (S.view !== 'conv' || !S.openId) return;
    var id = S.openId;
    try {
      var r = await api('GET', '/' + id + '/live');
      if (S.openId !== id) return;
      S.conv.live = r.live;
      if (r.state === 'running') { updateLive(); startPoll(); return; }
      await refreshList();
      await openConv(id);
    } catch (e) { startPoll(); }
  }

  function updateLive() {
    var box = document.getElementById('rt-live');
    if (!box) { render(); return; }
    var lv = S.conv.live || {};
    var st = box.querySelector('[data-live-status]');
    if (st) st.textContent = (lv.status || 'Pensando…') + (lv.elapsed ? ' · ' + Math.round(lv.elapsed) + ' s' : '');
    var body = box.querySelector('[data-live-body]');
    if (body) { clear(body); add(body, lv.text ? renderMd(lv.text) : h('p', { class: 'rt-hint', text: 'O Claude está lendo o método e a história…' })); }
  }

  function renderConv() {
    var c = S.conv.conversa, msgs = S.conv.mensagens || [];
    var running = c.state === 'running';
    var head = h('div', { class: 'rt-conv-head' },
      h('div', null, h('h1', { class: 'rt-h1', text: c.title }),
        h('p', { class: 'rt-sub', text: 'Criado em ' + fmtDate(c.created_at) + (isAdmin() && c.model ? ' · ' + labelModel(c.model) + ' · esforço ' + labelEffort(c.effort) : '') + (c.web ? ' · internet ligada' : '') })),
      h('div', { class: 'rt-actions' },
        h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: renameConv }, 'Renomear'),
        h('button', { class: 'rt-btn rt-btn-sm rt-btn-danger', type: 'button', disabled: running, onclick: deleteConv }, 'Apagar')));
    var lista = h('div', { class: 'rt-msgs' });
    var turnText = '', turnSources = [], turnLastId = null;
    function flushAssistant() {
      if (turnLastId == null) return;
      add(lista, assistantCard(turnText, turnSources, turnLastId));
      turnText = ''; turnSources = []; turnLastId = null;
    }
    msgs.forEach(function (m, idx) {
      if (m.role === 'assistant') {
        turnText += m.text; turnLastId = m.id;
        (m.sources || []).forEach(function (s) { turnSources.push(s); });
        return;
      }
      flushAssistant();
      add(lista, userCard(m.text, idx === 0));
    });
    flushAssistant();
    if (running) {
      var lv = S.conv.live || {};
      add(lista, h('div', { class: 'rt-msg', id: 'rt-live', 'aria-live': 'polite' },
        h('div', { class: 'rt-msg-head' }, h('span', { class: 'rt-live-status' }, h('span', { class: 'rt-dot', 'aria-hidden': 'true' }),
          h('span', { 'data-live-status': '', text: (lv.status || 'Pensando…') })),
          h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: cancelGen }, 'Cancelar')),
        h('div', { 'data-live-body': '' }, lv.text ? renderMd(lv.text) : h('p', { class: 'rt-hint', text: 'O Claude está lendo o método e a história…' }))));
    }
    if (c.state === 'error' && c.error) {
      add(lista, h('div', { class: 'rt-banner rt-banner-err' }, h('span', { text: c.error }),
        msgs.length && msgs[msgs.length - 1].role === 'user' ? h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: retryGen }, 'Tentar de novo') : null));
    } else if (c.state === 'idle' && c.error) {
      add(lista, h('div', { class: 'rt-banner rt-banner-warn', text: c.error }));
    }
    return h('div', { class: 'rt-pane' }, head, readyBanner(), lista, running ? null : renderComposer());
  }

  function labelModel(id) { var m = (S.boot.catalog.models || []).filter(function (x) { return x.id === id; })[0]; return m ? m.label : id; }
  function labelEffort(id) { var m = (S.boot.catalog.efforts || []).filter(function (x) { return x.id === id; })[0]; return m ? m.label.toLowerCase() : id; }

  function userCard(text, first) {
    var body;
    if (first) {
      var sm = firstMessageSummary(text);
      body = h('details', { class: 'rt-block' }, h('summary', { class: 'rt-block-sum', text: 'Ver as respostas enviadas' }),
        h('div', { class: 'rt-block-body' }, h('pre', { class: 'rt-pre', text: sm.head }),
          sm.hasRef ? h('p', { class: 'rt-hint', text: 'Material de referência enviado junto (' + sm.refChars.toLocaleString('pt-BR') + ' caracteres).' }) : null));
    } else body = h('pre', { class: 'rt-pre', text: text });
    return h('div', { class: 'rt-msg rt-msg-user' }, h('div', { class: 'rt-msg-head' }, h('span', { class: 'rt-who', text: first ? 'Você (formulário)' : 'Você' })), body);
  }

  function sectionsView(text) {
    var secs = splitSections(text);
    if (secs.length === 1 && secs[0].title === null) return renderMd(text);
    var aberta = openIndex(secs);
    var box = h('div', { class: 'rt-blocks' });
    secs.forEach(function (sc, i) {
      if (sc.title === null) { add(box, renderMd(sc.body)); return; }
      add(box, h('details', { class: 'rt-block', open: i === aberta || null },
        h('summary', { class: 'rt-block-sum', text: sc.title }),
        h('div', { class: 'rt-block-body' }, renderMd(sc.body),
          h('div', { class: 'rt-actions' }, h('button', { class: 'rt-btn rt-btn-sm', type: 'button',
            onclick: function () { copyText(sc.body.trim()); } }, 'Copiar este bloco')))));
    });
    return box;
  }

  function toggleAll(btn) {
    var card = btn.closest('.rt-msg');
    var ds = card ? card.querySelectorAll('details.rt-block') : [];
    var abrir = Array.prototype.some.call(ds, function (d) { return !d.open; });
    Array.prototype.forEach.call(ds, function (d) { d.open = abrir; });
    btn.textContent = abrir ? 'Fechar todos' : 'Abrir todos';
  }

  function assistantCard(text, sources, lastId) {
    var fontes = null;
    var seen = Object.create(null);
    var ok = (sources || []).filter(function (s) { var u = safeUrl(s.url); if (!u || seen[u]) return false; seen[u] = 1; return true; });
    if (ok.length) {
      fontes = h('div', { class: 'rt-sources' }, h('strong', { text: 'Fontes consultadas' }),
        ok.slice(0, 20).map(function (s) { return h('a', { href: safeUrl(s.url), target: '_blank', rel: 'noopener noreferrer', text: s.title || s.url }); }));
    }
    return h('div', { class: 'rt-msg' },
      h('div', { class: 'rt-msg-head' }, h('span', { class: 'rt-who', text: 'Claude' }),
        h('div', { class: 'rt-actions' },
          splitSections(text).length > 1 ? h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: function (e) { toggleAll(e.currentTarget); } }, 'Abrir todos') : null,
          h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: function () { copyText(text); } }, 'Copiar tudo'),
          h('a', { class: 'rt-btn rt-btn-sm', href: API + '/' + S.openId + '/mensagens/' + lastId + '/download' }, 'Baixar .md'))),
      sectionsView(text), fontes);
  }

  function renderComposer() {
    var ta = h('textarea', { class: 'rt-textarea', rows: 3, maxlength: S.boot.limits.mensagem, value: S.draft,
      placeholder: 'Diga "pode fazer" ou peça um ajuste (Ctrl+Enter envia).',
      oninput: function (e) { S.draft = e.target.value; },
      onkeydown: function (e) { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendMsg(); } } });
    var ajuste = h('select', { class: 'rt-select', 'aria-label': 'Pedir um ajuste',
      onchange: function (e) { if (e.target.value) { S.draft = e.target.value; render(); var t = document.querySelector('.rt-composer .rt-textarea'); if (t) t.focus(); } } },
      AJUSTES.map(function (o) { return h('option', { value: o[0], text: o[1] }); }));
    var chips = h('div', { class: 'rt-row' },
      h('button', { class: 'rt-btn rt-btn-ok', type: 'button', disabled: S.sending || !S.boot.ai.ok, onclick: function () { S.draft = 'pode fazer'; sendMsg(); } }, 'Pode fazer'),
      ajuste);
    var adminSel = null;
    if (isAdmin()) {
      var sm = h('select', { class: 'rt-select', 'aria-label': 'Modelo desta mensagem', onchange: function (e) { S.msgModel = e.target.value; } },
        S.boot.catalog.models.map(function (m) { return h('option', { value: m.id, text: m.label }); }));
      sm.value = S.msgModel;
      var se = h('select', { class: 'rt-select', 'aria-label': 'Esforço desta mensagem', onchange: function (e) { S.msgEffort = e.target.value; } },
        S.boot.catalog.efforts.map(function (m) { return h('option', { value: m.id, text: 'Esforço ' + m.label.toLowerCase() }); }));
      se.value = S.msgEffort;
      adminSel = [sm, se];
    }
    return h('div', { class: 'rt-composer' }, chips, ta,
      h('div', { class: 'rt-composer-bar' }, adminSel,
        h('button', { class: 'rt-btn rt-btn-primary', type: 'button', disabled: S.sending || !S.boot.ai.ok, onclick: sendMsg }, S.sending ? 'Enviando…' : 'Enviar')));
  }

  async function sendMsg() {
    var t = String(S.draft || '').trim();
    if (!t || S.sending) return;
    var body = { texto: t };
    if (isAdmin()) { body.model = S.msgModel; body.effort = S.msgEffort; }
    S.sending = true; render();
    try {
      await api('POST', '/' + S.openId + '/mensagens', body);
      S.draft = ''; S.sending = false;
      await openConv(S.openId);
    } catch (e) { S.sending = false; render(); toast(e.message, 'error'); }
  }

  async function retryGen() {
    var body = isAdmin() ? { model: S.msgModel, effort: S.msgEffort } : {};
    try { await api('POST', '/' + S.openId + '/tentar-de-novo', body); await openConv(S.openId); }
    catch (e) { toast(e.message, 'error'); }
  }

  async function cancelGen() {
    try { await api('POST', '/' + S.openId + '/cancelar'); toast('Cancelando…'); }
    catch (e) { toast(e.message, 'error'); }
  }

  async function renameConv() {
    var atual = S.conv.conversa.title;
    var novo = typeof window.showPrompt === 'function' ? await window.showPrompt({ title: 'Renomear roteiro', initialValue: atual, confirmText: 'Salvar' }) : null;
    if (!novo || !String(novo).trim() || novo === atual) return;
    try { await api('PATCH', '/' + S.openId, { title: String(novo).trim().slice(0, 120) }); await refreshList(); await openConv(S.openId); }
    catch (e) { toast(e.message, 'error'); }
  }

  async function deleteConv() {
    var ok = typeof window.showConfirm === 'function' ? await window.showConfirm({ title: 'Apagar roteiro', message: 'Apagar este roteiro e toda a conversa? Não dá para desfazer.', confirmText: 'Apagar', danger: true }) : false;
    if (!ok) return;
    try { await api('DELETE', '/' + S.openId); toast('Roteiro apagado.', 'success'); S.openId = null; S.conv = null; await refreshList(); newRoteiro(); }
    catch (e) { toast(e.message, 'error'); }
  }

  // ─────────────────────────────────────────────────────────────
  //  Configurações (admin)
  // ─────────────────────────────────────────────────────────────

  async function openConfig() {
    stopPoll();
    try { S.cfg = await api('GET', '/admin/config'); }
    catch (e) { toast(e.message, 'error'); return; }
    render();
  }

  function renderConfig() {
    if (!S.cfg) return h('div', { class: 'rt-pane', text: 'Carregando…' });
    var st = S.cfg.settings, met = S.cfg.metodo, cat = S.cfg.catalog;
    var modelos = cat.all_models[st.provider] || [], esforcos = cat.all_efforts[st.provider] || [];
    if (!modelos.some(function (m) { return m.id === st.model; })) st.model = modelos.length ? modelos[0].id : '';
    if (!esforcos.some(function (m) { return m.id === st.effort; })) st.effort = esforcos.some(function (m) { return m.id === 'high'; }) ? 'high' : (esforcos[0] || {}).id;
    var sp = h('select', { class: 'rt-select', onchange: function (e) { st.provider = e.target.value; render(); } },
      cat.providers.map(function (p) { return h('option', { value: p.id, text: p.label }); }));
    sp.value = st.provider;
    var provWeb = (cat.providers.filter(function (p) { return p.id === st.provider; })[0] || {}).web;
    var sm = h('select', { class: 'rt-select', onchange: function (e) { st.model = e.target.value; } },
      modelos.map(function (m) { return h('option', { value: m.id, text: m.label }); }));
    sm.value = st.model;
    var se = h('select', { class: 'rt-select', onchange: function (e) { st.effort = e.target.value; } },
      esforcos.map(function (m) { return h('option', { value: m.id, text: m.label }); }));
    se.value = st.effort;
    var web = h('select', { class: 'rt-select', onchange: function (e) { st.web = e.target.value === '1'; } },
      h('option', { value: '1', text: 'Ligada: pesquisa e abre links' }), h('option', { value: '0', text: 'Desligada: só o que o usuário traz' }));
    web.value = st.web ? '1' : '0';
    var ns = h('input', { class: 'rt-input', type: 'number', min: 1, max: 20, value: st.max_searches,
      oninput: function (e) { st.max_searches = Number(e.target.value); } });

    var arquivos = met.files.map(function (f) {
      return h('div', { class: 'rt-card' },
        h('div', { class: 'rt-conv-head' }, h('div', null, h('div', { class: 'rt-label', text: f.label }),
          h('div', { class: 'rt-hint rt-mono', text: f.name })),
          h('span', { class: 'rt-badge' + (f.loaded ? '' : ' rt-badge-err'), text: f.loaded ? 'Carregado' : 'Faltando' })),
        f.loaded ? h('dl', { class: 'rt-kv' },
          h('dt', { text: 'Tamanho' }), h('dd', { text: Number(f.chars || 0).toLocaleString('pt-BR') + ' caracteres' }),
          h('dt', { text: 'Versão' }), h('dd', { class: 'rt-mono', text: f.sha || '' }),
          h('dt', { text: 'Carregado em' }), h('dd', { text: fmtDate(f.at) + (f.source ? ' · ' + f.source : '') })) : null,
        S.metodoEdit && S.metodoEdit.kind === f.kind ? metodoEditor() :
          h('div', { class: 'rt-actions' }, h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: function () { editMetodo(f.kind); } }, f.loaded ? 'Ver ou trocar' : 'Colar conteúdo')));
    });

    return h('div', { class: 'rt-pane' },
      h('div', null, h('h2', { class: 'rt-h1', text: 'Roteiros' }),
        h('p', { class: 'rt-sub', text: 'Só o admin vê. A equipe sempre gera com estes padrões.' })),
      renderKeyCard(),
      h('div', { class: 'rt-card' }, h('div', { class: 'rt-label', text: 'Padrões da geração' }),
        field('Provedor', sp, st.provider === 'infinitemodel'
          ? 'Infinite Model: compatível com a API do Claude, sem pesquisa na internet e com a chave presa a um IP. O conteúdo dos roteiros passa por esse serviço.'
          : 'API oficial da Anthropic.'),
        h('div', { class: 'rt-row' }, field('Modelo', sm), field('Esforço', se, 'Mais esforço: roteiro mais cuidadoso, mais lento e mais caro.')),
        provWeb ? h('div', { class: 'rt-row' },
          field('Internet', web, 'US$ 10 a cada mil buscas, além dos tokens.'),
          field('Buscas por resposta', ns, 'De 1 a 20.')) : h('p', { class: 'rt-hint', text: 'Este provedor não pesquisa na internet: no formulário, as fontes "Link" e "Pesquisar" ficam desligadas.' }),
        h('div', { class: 'rt-actions' }, h('button', { class: 'rt-btn rt-btn-primary', type: 'button', onclick: saveSettings }, 'Salvar padrões'))),
      h('div', { class: 'rt-card' }, h('div', { class: 'rt-label', text: 'Método Mestre Viral' }),
        h('p', { class: 'rt-hint', text: 'Os arquivos do método não vêm com o sistema. Importe da pasta do repositório do método neste computador ou cole o conteúdo de cada arquivo.' }),
        h('dl', { class: 'rt-kv' }, h('dt', { text: 'Pasta do método' }), h('dd', { class: 'rt-mono', text: met.import_dir }),
          h('dt', { text: 'Situação' }), h('dd', { text: met.import_dir_ok ? 'Os dois arquivos estão na pasta.' : 'Não achei os dois arquivos nessa pasta.' })),
        h('div', { class: 'rt-actions' }, h('button', { class: 'rt-btn', type: 'button', disabled: !met.import_dir_ok, onclick: importMetodo }, 'Importar da pasta'))),
      arquivos);
  }

  var ORIGEM = { modulo: 'chave deste módulo', configuracoes_ia: 'chave do módulo IA de texto',
                 ambiente: 'variável ANTHROPIC_API_KEY do servidor', '': 'nenhuma' };

  function renderKeyCard() {
    var todas = (S.cfg.chave && S.cfg.chave.providers) || {};
    var cards = S.cfg.catalog.providers.map(function (p) { return keyBlock(p.id, p.label, todas[p.id] || {}); });
    return h('div', { class: 'rt-card' }, h('div', { class: 'rt-label', text: 'Chaves de API' }),
      h('p', { class: 'rt-hint', text: 'Cada provedor tem a sua chave, ou usa a mesma de outro módulo. Ficam cifradas no servidor e nunca voltam para a tela. O módulo usa a chave do provedor escolhido em Padrões.' }),
      cards);
  }

  function keyBlock(pid, label, ch) {
    if (!S.keyDraft || typeof S.keyDraft !== 'object') S.keyDraft = {};
    if (!S.keyTest || typeof S.keyTest !== 'object' || 'ok' in S.keyTest) S.keyTest = {};
    var draft = S.keyDraft[pid] || '';
    var atual = S.cfg.settings.provider === pid;
    var campo = h('input', { class: 'rt-input', type: 'password', autocomplete: 'off', spellcheck: 'false', maxlength: 400, value: draft,
      placeholder: ch.propria ? 'Nova chave (em branco mantém a atual)' : (pid === 'anthropic' ? 'sk-ant-...' : 'sk-...'),
      oninput: function (e) { S.keyDraft[pid] = e.target.value; } });
    var t = S.keyTest[pid];
    var fontes = ch.fontes || [];
    var emprestada = ch.fonte && ch.fonte !== 'propria';
    var outra = fontes.filter(function (f) { return f.id === ch.fonte; })[0] || {};
    var origemSel = null;
    if (fontes.length > 1) {
      origemSel = h('select', { class: 'rt-select', 'aria-label': 'Origem da chave de ' + label,
        onchange: function (e) { setFonte(pid, e.target.value); } },
        fontes.map(function (f) { return h('option', { value: f.id, text: f.label + (f.id !== 'propria' && !f.disponivel ? ' (sem chave lá)' : '') }); }));
      origemSel.value = ch.fonte || 'propria';
    }
    return h('div', { class: 'rt-sub-card' },
      h('div', { class: 'rt-conv-head' }, h('div', { class: 'rt-label' }, label, atual ? h('span', { class: 'rt-badge rt-badge-run', text: 'em uso' }) : null),
        h('span', { class: 'rt-badge' + (ch.disponivel ? ' rt-badge-ok' : ' rt-badge-err'), text: ch.disponivel ? 'Com a ' + ORIGEM[ch.origem] : 'Sem chave' })),
      origemSel ? field('Origem da chave', origemSel, emprestada
        ? (outra.disponivel ? 'Conectado: usa a chave •••• ' + (outra.last4 || '') + ' do outro módulo. Trocou lá, muda aqui também.'
          : 'O outro módulo ainda não tem chave salva para este provedor. Enquanto isso, vale a chave própria ou a do servidor.')
        : null) : null,
      !emprestada && ch.propria ? h('dl', { class: 'rt-kv' }, h('dt', { text: 'Chave salva' }), h('dd', { class: 'rt-mono', text: '•••• ' + (ch.last4 || '') }),
        h('dt', { text: 'Salva em' }), h('dd', { text: fmtDate(ch.at) })) : null,
      emprestada ? null : field(ch.propria ? 'Trocar a chave' : 'Colar a chave', campo),
      h('div', { class: 'rt-actions' },
        emprestada ? null : h('button', { class: 'rt-btn rt-btn-primary rt-btn-sm', type: 'button', onclick: function () { saveKey(pid); } }, 'Salvar chave'),
        h('button', { class: 'rt-btn rt-btn-sm', type: 'button', disabled: !ch.disponivel && !draft.trim(), onclick: function () { testKey(pid); } }, 'Testar conexão'),
        ch.propria && !emprestada ? h('button', { class: 'rt-btn rt-btn-danger rt-btn-sm', type: 'button', onclick: function () { removeKey(pid); } }, 'Remover chave') : null),
      t ? h('div', { class: 'rt-banner ' + (t.ok ? 'rt-banner-ok' : 'rt-banner-err'),
        text: t.message + (t.ok && t.latency_ms ? ' (' + t.latency_ms + ' ms)' : '') }) : null);
  }

  async function saveKey(pid) {
    var k = String((S.keyDraft || {})[pid] || '').trim();
    if (!k) { toast('Cole a chave antes de salvar.', 'error'); return; }
    try {
      S.cfg.chave = await api('PUT', '/admin/chave', { provider: pid, key: k });
      S.keyDraft[pid] = ''; S.keyTest[pid] = null; toast('Chave salva.', 'success'); await refreshList(); render();
    } catch (e) { toast(e.message, 'error'); }
  }

  async function setFonte(pid, fonte) {
    try {
      S.cfg.chave = await api('PUT', '/admin/chave/fonte', { provider: pid, fonte: fonte });
      S.keyTest[pid] = null;
      toast(fonte === 'propria' ? 'Usando a chave própria do módulo.' : 'Conectado à chave do outro módulo.', 'success');
      await refreshList(); render();
    } catch (e) { toast(e.message, 'error'); render(); }
  }

  async function testKey(pid) {
    S.keyTest[pid] = { ok: true, message: 'Testando…' }; render();
    try { S.keyTest[pid] = await api('POST', '/admin/chave/testar', { provider: pid, key: String((S.keyDraft || {})[pid] || '').trim() }); }
    catch (e) { S.keyTest[pid] = { ok: false, message: e.message }; }
    render();
  }

  async function removeKey(pid) {
    var ok = typeof window.showConfirm === 'function' ? await window.showConfirm({ title: 'Remover chave', message: 'Remover a chave deste provedor?', confirmText: 'Remover', danger: true }) : false;
    if (!ok) return;
    try { S.cfg.chave = await api('DELETE', '/admin/chave/' + pid); S.keyTest[pid] = null; toast('Chave removida.', 'success'); await refreshList(); render(); }
    catch (e) { toast(e.message, 'error'); }
  }

  function metodoEditor() {
    var ed = S.metodoEdit;
    return h('div', { class: 'rt-field' },
      h('textarea', { class: 'rt-textarea', rows: 14, value: ed.text, oninput: function (e) { ed.text = e.target.value; } }),
      h('div', { class: 'rt-actions' },
        h('button', { class: 'rt-btn rt-btn-primary rt-btn-sm', type: 'button', onclick: saveMetodo }, 'Salvar arquivo'),
        h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: function () { S.metodoEdit = null; render(); } }, 'Fechar')));
  }

  async function editMetodo(kind) {
    try { var r = await api('GET', '/admin/metodo/' + kind); S.metodoEdit = { kind: kind, text: r.conteudo || '' }; render(); }
    catch (e) { toast(e.message, 'error'); }
  }

  async function saveMetodo() {
    try {
      S.cfg.metodo = await api('PUT', '/admin/metodo/' + S.metodoEdit.kind, { conteudo: S.metodoEdit.text });
      S.metodoEdit = null; toast('Arquivo do método salvo.', 'success'); await refreshList(); render();
    } catch (e) { toast(e.message, 'error'); }
  }

  async function importMetodo() {
    try { S.cfg.metodo = await api('POST', '/admin/metodo/importar'); toast('Método importado.', 'success'); await refreshList(); render(); }
    catch (e) { toast(e.message, 'error'); }
  }

  async function saveSettings() {
    var st = S.cfg.settings;
    try {
      var r = await api('PUT', '/admin/config', { provider: st.provider, model: st.model, effort: st.effort, web: !!st.web, max_searches: Number(st.max_searches) });
      S.cfg.settings = r.settings;
      await load();
      S.cfg = await api('GET', '/admin/config');
      S.form = emptyForm(S.boot.settings);
      toast('Padrões salvos.', 'success'); render();
    } catch (e) { toast(e.message, 'error'); }
  }

  // ─────────────────────────────────────────────────────────────
  var RT = { mount: mount, mountConfig: mountConfig, load: load };
  if (typeof window !== 'undefined') window.Roteiros = RT;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { parseMd: parseMd, parseInline: parseInline, safeUrl: safeUrl, formErrors: formErrors,
      firstMessageSummary: firstMessageSummary, emptyForm: emptyForm, fmtDate: fmtDate,
      splitSections: splitSections, openIndex: openIndex };
  }
})();
