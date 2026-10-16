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
  var FONTES = [['nenhuma', 'Só o que escrevi'], ['texto', 'Colar texto'], ['link', 'Link'],
                ['transcricao', 'Transcrição do sistema'], ['pesquisar', 'Pesquisar na internet']];
  var DURACOES = [['padrao', 'Padrão do método (~150 s)'], ['60', '60 s'], ['90', '90 s'], ['150', '150 s']];
  var ENTREGAS = [['enxuta', 'Enxuta (ficha, roteiro e o que verificar)'], ['completa', 'Completa (blocos A a G)']];
  var CHIPS = ['pode fazer', 'Refaz a alavanca', 'Muda o fechamento', 'Versão 60 s', 'Versão 90 s',
               'Versão de venda', 'Cria a continuação'];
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

  // O que falta no formulário para poder gerar (mensagens para a tela).
  function formErrors(f) {
    var e = [];
    if (!f.historia || f.historia.trim().length < 10) e.push('Conte a história.');
    if (f.fonte === 'texto' && (!f.referencia || f.referencia.trim().length < 20)) e.push('Cole o texto de referência.');
    if (f.fonte === 'link' && !safeUrl(f.link)) e.push('Cole um link que comece com http:// ou https://.');
    if (f.fonte === 'transcricao' && !f.transcricao) e.push('Escolha a transcrição.');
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
             duracao: 'padrao', entrega: 'enxuta', comentario: '',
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
            metodoEdit: null };

  function isAdmin() { return S.boot && S.boot.role === 'admin'; }

  async function load() {
    try { S.boot = await api('GET', ''); }
    catch (e) { S.boot = null; renderError(e.message); return; }
    if (!S.form) S.form = emptyForm(S.boot.settings);
    render();
  }

  function mount(root) {
    S.root = root;
    var q = new URLSearchParams(location.search);
    if (q.get('v') === 'config') S.view = 'config';
    var id = Number(q.get('id'));
    load().then(function () {
      if (!S.boot) return;
      if (S.view === 'config') { if (isAdmin()) openConfig(); else { S.view = 'new'; render(); } }
      else if (id) openConv(id);
    });
  }

  function setUrl() {
    var p = new URLSearchParams();
    if (S.view === 'config') p.set('v', 'config');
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
    var shell = h('div', { class: 'rt-shell' }, renderSide(), h('main', { class: 'rt-main' }, renderMain()));
    add(S.root, shell);
    setUrl();
  }

  function renderSide() {
    var tabs = h('div', { class: 'rt-tabs', role: 'tablist' },
      h('button', { class: 'rt-tab', type: 'button', role: 'tab', 'aria-selected': S.view !== 'config' ? 'true' : 'false',
        onclick: function () { S.view = S.openId ? 'conv' : 'new'; render(); } }, 'Roteiros'),
      isAdmin() ? h('button', { class: 'rt-tab', type: 'button', role: 'tab', 'aria-selected': S.view === 'config' ? 'true' : 'false',
        onclick: openConfig }, 'Configurações') : null);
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
          isAdmin() && c.owner !== 'admin' ? h('span', { class: 'rt-badge', text: 'Equipe' }) : null)));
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
    if (!ai.metodo) msgs.push(isAdmin() ? 'Carregue o método (V7 e INICIAR_AQUI) em Configurações.' : 'O método ainda não foi carregado. Peça ao admin.');
    if (!ai.chave) msgs.push(isAdmin() ? 'Coloque a chave da Anthropic em Configurações de IA.' : 'Falta a chave da Anthropic. Peça ao admin.');
    return h('div', { style: 'display:flex;flex-direction:column;gap:8px' }, sim, h('div', { class: 'rt-banner rt-banner-warn' }, h('span', { text: msgs.join(' ') }),
      isAdmin() && !ai.metodo ? h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: openConfig }, 'Abrir Configurações') : null,
      isAdmin() && !ai.chave ? h('a', { class: 'rt-btn rt-btn-sm', href: '/admin/ia' }, 'Configurações de IA') : null));
  }

  function renderMain() {
    if (S.view === 'config') return renderConfig();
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

  function renderForm() {
    var f = S.form;
    var fonteExtra = null;
    if (f.fonte === 'texto') fonteExtra = field('Texto de referência', textarea('referencia', 8, 'Cole aqui a notícia, a transcrição ou suas anotações.'), 'Até ' + (S.boot.limits.referencia).toLocaleString('pt-BR') + ' caracteres.', true);
    else if (f.fonte === 'link') fonteExtra = field('Link da fonte', input('link', 'https://...', 2000), 'O Claude abre o link pela própria API.', true);
    else if (f.fonte === 'transcricao') fonteExtra = renderPicker();
    else if (f.fonte === 'pesquisar') fonteExtra = h('div', { class: 'rt-hint', text: 'O Claude pesquisa a história e as fontes na internet antes de confirmar os fatos.' });
    var web = S.boot.settings && S.boot.settings.web;
    var fontes = FONTES.filter(function (o) { return web || (o[0] !== 'link' && o[0] !== 'pesquisar'); });

    var adminRow = isAdmin() ? h('div', { class: 'rt-row' },
      field('Modelo', select('model', S.boot.catalog.models.map(function (m) { return [m.id, m.label]; }))),
      field('Esforço', select('effort', S.boot.catalog.efforts.map(function (m) { return [m.id, m.label]; })), 'Haiku ignora o esforço.')) : null;

    var errs = formErrors(f);
    var podeGerar = S.boot.ai.ok && !errs.length && !S.sending;
    return h('div', { class: 'rt-pane' },
      h('div', null, h('h1', { class: 'rt-h1', text: 'Novo roteiro' }),
        h('p', { class: 'rt-sub', text: 'Responda às perguntas do método. O Claude confirma o que entendeu, você ajusta ou diz "pode fazer", e ele entrega o roteiro.' })),
      readyBanner(),
      h('div', { class: 'rt-card' },
        field('1. Qual é a história?', textarea('historia', 4, 'Conte com suas palavras, cole a manchete ou descreva o caso.'), null, true),
        h('div', { class: 'rt-field' }, h('span', { class: 'rt-label', text: 'De onde vem a história?' }),
          choices('Fonte', fontes, f.fonte, function (v) { f.fonte = v; render(); })),
        fonteExtra,
        h('div', { class: 'rt-row' },
          field('2. Qual é o desfecho?', input('desfecho', 'Em branco: ele pesquisa', 2000)),
          field('3. Qual dor você quer abordar?', input('dor', 'Em branco: ele escolhe', 1000)))),
      h('div', { class: 'rt-card' },
        h('div', { class: 'rt-field' }, h('span', { class: 'rt-label' }, 'Palavra-semente', h('span', { class: 'rt-req', text: ' *' })),
          h('span', { class: 'rt-hint', text: 'Um objeto ou verbo da história que volta no fecho. Você decide se este roteiro tem.' }),
          choices('Palavra-semente', [['sim', 'Sim'], ['nao', 'Não']], f.semente, function (v) { f.semente = v; render(); })),
        f.semente === 'sim' ? field('Qual palavra? (opcional)', input('semente_palavra', 'Em branco: ele sugere', 60)) : null,
        h('div', { class: 'rt-field' }, h('span', { class: 'rt-label' }, 'CTA no final', h('span', { class: 'rt-req', text: ' *' })),
          choices('CTA', [['nenhum', 'Nenhum'], ['comentar', 'Comentar uma palavra'], ['seguir', 'Seguir o perfil']], f.cta, function (v) { f.cta = v; render(); })),
        f.cta === 'comentar' ? h('div', { class: 'rt-row' },
          field('Palavra que a pessoa comenta', input('cta_palavra', 'Ex.: PORTA', 30), null, true),
          field('O que ela recebe (opcional)', input('cta_oferta', 'Ex.: aula grátis no direct', 300))) : null),
      h('div', { class: 'rt-card' },
        h('div', { class: 'rt-row' }, field('Duração', select('duracao', DURACOES)), field('Entrega', select('entrega', ENTREGAS))),
        field('Comentário para o Claude (opcional)', textarea('comentario', 2, 'Tom, detalhe que não pode faltar, clipes que vai usar...')),
        adminRow),
      h('div', { class: 'rt-actions' },
        h('button', { class: 'rt-btn rt-btn-primary', type: 'button', disabled: !podeGerar, onclick: submitForm }, S.sending ? 'Enviando…' : 'Gerar roteiro'),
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
      duracao: f.duracao, entrega: f.entrega, comentario: f.comentario };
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
      body = h('div', null, h('pre', { class: 'rt-pre', text: sm.head }),
        sm.hasRef ? h('p', { class: 'rt-hint', text: 'Material de referência enviado junto (' + sm.refChars.toLocaleString('pt-BR') + ' caracteres).' }) : null);
    } else body = h('pre', { class: 'rt-pre', text: text });
    return h('div', { class: 'rt-msg rt-msg-user' }, h('div', { class: 'rt-msg-head' }, h('span', { class: 'rt-who', text: first ? 'Você (formulário)' : 'Você' })), body);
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
          h('button', { class: 'rt-btn rt-btn-sm', type: 'button', onclick: function () { copyText(text); } }, 'Copiar'),
          h('a', { class: 'rt-btn rt-btn-sm', href: API + '/' + S.openId + '/mensagens/' + lastId + '/download' }, 'Baixar .md'))),
      renderMd(text), fontes);
  }

  function renderComposer() {
    var ta = h('textarea', { class: 'rt-textarea', rows: 3, maxlength: S.boot.limits.mensagem, value: S.draft,
      placeholder: 'Diga "pode fazer" ou peça um ajuste (Ctrl+Enter envia).',
      oninput: function (e) { S.draft = e.target.value; },
      onkeydown: function (e) { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendMsg(); } } });
    var chips = h('div', { class: 'rt-chips' }, CHIPS.map(function (c) {
      return h('button', { class: 'rt-chip', type: 'button', onclick: function () { S.draft = c; sendMsg(); } }, c);
    }));
    var adminSel = null;
    if (isAdmin()) {
      var sm = h('select', { class: 'rt-select', 'aria-label': 'Modelo desta mensagem', onchange: function (e) { S.msgModel = e.target.value; } },
        S.boot.catalog.models.map(function (m) { return h('option', { value: m.id, text: m.label }); }));
      sm.value = S.msgModel;
      var se = h('select', { class: 'rt-select', 'aria-label': 'Esforço desta mensagem', onchange: function (e) { S.msgEffort = e.target.value; } },
        S.boot.catalog.efforts.map(function (m) { return h('option', { value: m.id, text: 'Esforço ' + m.label.toLowerCase() }); }));
      se.value = S.msgEffort;
      adminSel = h('div', { class: 'rt-row' }, sm, se);
    }
    return h('div', { class: 'rt-composer' }, chips, ta,
      h('div', { class: 'rt-actions' }, adminSel,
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
    S.view = 'config';
    render();
  }

  function renderConfig() {
    if (!S.cfg) return h('div', { class: 'rt-pane', text: 'Carregando…' });
    var st = S.cfg.settings, met = S.cfg.metodo;
    var sm = h('select', { class: 'rt-select', onchange: function (e) { st.model = e.target.value; } },
      S.cfg.catalog.models.map(function (m) { return h('option', { value: m.id, text: m.label }); }));
    sm.value = st.model;
    var se = h('select', { class: 'rt-select', onchange: function (e) { st.effort = e.target.value; } },
      S.cfg.catalog.efforts.map(function (m) { return h('option', { value: m.id, text: m.label }); }));
    se.value = st.effort;
    var web = h('input', { type: 'checkbox', checked: !!st.web, onchange: function (e) { st.web = e.target.checked; } });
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
      h('div', null, h('h1', { class: 'rt-h1', text: 'Configurações de Roteiros' }),
        h('p', { class: 'rt-sub', text: 'Só o admin vê. A equipe sempre gera com estes padrões.' })),
      S.boot.ai.chave ? null : h('div', { class: 'rt-banner rt-banner-warn' }, h('span', { text: 'Falta a chave da Anthropic (bloco Texto).' }), h('a', { class: 'rt-btn rt-btn-sm', href: '/admin/ia' }, 'Configurações de IA')),
      h('div', { class: 'rt-card' }, h('div', { class: 'rt-label', text: 'Padrões da geração' }),
        h('div', { class: 'rt-row' }, field('Modelo', sm), field('Esforço', se, 'Mais esforço: roteiro mais cuidadoso, mais lento e mais caro.')),
        h('div', { class: 'rt-row' },
          h('label', { class: 'rt-field' }, h('span', { class: 'rt-label', text: 'Internet' }), h('span', { class: 'rt-choices' }, web, h('span', { text: 'Pesquisar e abrir links (US$ 10 a cada mil buscas, além dos tokens)' }))),
          field('Buscas por resposta', ns, 'De 1 a 20.')),
        h('div', { class: 'rt-actions' }, h('button', { class: 'rt-btn rt-btn-primary', type: 'button', onclick: saveSettings }, 'Salvar padrões'))),
      h('div', { class: 'rt-card' }, h('div', { class: 'rt-label', text: 'Método Mestre Viral' }),
        h('p', { class: 'rt-hint', text: 'Os arquivos do método não vêm com o sistema. Importe da pasta do repositório do método neste computador ou cole o conteúdo de cada arquivo.' }),
        h('dl', { class: 'rt-kv' }, h('dt', { text: 'Pasta do método' }), h('dd', { class: 'rt-mono', text: met.import_dir }),
          h('dt', { text: 'Situação' }), h('dd', { text: met.import_dir_ok ? 'Os dois arquivos estão na pasta.' : 'Não achei os dois arquivos nessa pasta.' })),
        h('div', { class: 'rt-actions' }, h('button', { class: 'rt-btn', type: 'button', disabled: !met.import_dir_ok, onclick: importMetodo }, 'Importar da pasta'))),
      arquivos);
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
      var r = await api('PUT', '/admin/config', { model: st.model, effort: st.effort, web: !!st.web, max_searches: Number(st.max_searches) });
      S.cfg.settings = r.settings; S.boot.settings = r.settings; S.form = S.form || emptyForm(r.settings);
      toast('Padrões salvos.', 'success'); render();
    } catch (e) { toast(e.message, 'error'); }
  }

  // ─────────────────────────────────────────────────────────────
  var RT = { mount: mount, load: load };
  if (typeof window !== 'undefined') window.Roteiros = RT;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { parseMd: parseMd, parseInline: parseInline, safeUrl: safeUrl, formErrors: formErrors,
      firstMessageSummary: firstMessageSummary, emptyForm: emptyForm, fmtDate: fmtDate };
  }
})();
