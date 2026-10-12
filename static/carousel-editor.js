/*
 * carousel-editor.js — EDITOR do carrossel (v2, handoff §4.3). Tela cheia:
 *   topo 58 px  ·  slides 236 px | palco | painel 372 px (abas no carousel-editor-panels.js)
 * Topo: voltar · título editável · Salvando…/Salvo · desfazer/refazer · Score (popover) ·
 * Compartilhar (modal) · Baixar (botão dividido: .zip · .png deste slide · PDF).
 *
 * Duas camadas:
 *   1) funções PURAS (estado, desfazer/refazer, mescla do servidor, score, palavras do título…) —
 *      exportadas por module.exports para os testes em Node;
 *   2) a tela (DOM), registrada como CarCore.register('editor', ...).
 *
 * Histórico: toda alteração vai para a pilha de desfazer (digitação contínua vira um passo só
 * em ~900 ms). Salvamento automático com debounce de ~800 ms (PUT com version).
 * SEGURANÇA: texto de usuário só por textContent/value; nunca innerHTML com dado.
 */
(function (root) {
  'use strict';

  /* ================================================================== */
  /* 1. Funções puras                                                   */
  /* ================================================================== */

  var EDITABLE = ['title', 'style', 'format', 'language', 'caption', 'hashtags', 'identity_id', 'tone', 'look', 'slides'];
  var HISTORY_MAX = 100;
  var COALESCE_MS = 900;
  var SAVE_DEBOUNCE = 800;
  var MAX_SLIDES = 20;
  var LIMITS = { title: 300, body: 2000, highlight: 300, image_prompt: 1000, doc_title: 200 };
  var SOFT = { cover: 48, title: 60, body: 140 };
  var SAVE_BACKOFF = [1000, 3000, 10000];
  var FMT_LABEL = { '4:5': 'Feed 4:5', '1:1': 'Quadrado 1:1', '9:16': 'Stories 9:16' };
  var KIND_INFO = {
    capa: ['Capa', 'Objetivo: prender a atenção'],
    contexto: ['Contexto', 'Objetivo: mostrar por que importa'],
    desenvolvimento: ['Desenvolvimento', 'Objetivo: entregar o conteúdo'],
    cliffhanger: ['Cliffhanger', 'Objetivo: fazer passar para o próximo'],
    virada: ['Virada', 'Objetivo: mudar a perspectiva'],
    insight: ['Insight', 'Objetivo: fixar a ideia principal'],
    aplicacao: ['Aplicação', 'Objetivo: mostrar como usar'],
    resumo: ['Resumo', 'Objetivo: recapitular'],
    cta: ['CTA', 'Objetivo: levar à ação'],
    conteudo: ['Desenvolvimento', 'Objetivo: entregar o conteúdo']
  };
  var KIND_ORDER = ['capa', 'contexto', 'desenvolvimento', 'cliffhanger', 'virada', 'insight', 'aplicacao', 'resumo', 'cta'];

  function clone(v) {
    if (v === undefined) return v;
    if (typeof structuredClone === 'function') return structuredClone(v);
    return JSON.parse(JSON.stringify(v));
  }
  function clamp(v, min, max) { return Math.max(min, Math.min(max, v)); }

  function pickEditable(doc) {
    var out = {};
    EDITABLE.forEach(function (k) { if (doc && doc[k] !== undefined) out[k] = clone(doc[k]); });
    return out;
  }
  // Corpo do PUT: só os campos editáveis + version.
  function buildPutPayload(doc, version) {
    var p = pickEditable(doc);
    if (p.identity_id === null) delete p.identity_id;     // null não é um id válido no schema
    p.version = version;
    return p;
  }
  // Campos editáveis SEM a imagem dos slides: é o que o servidor muda sozinho (geração de imagens).
  function baseOf(doc) {
    var p = pickEditable(doc);
    if (p.slides) p.slides.forEach(function (sl) { delete sl.image; });
    return JSON.stringify(p);
  }
  function isServerOnlyChange(base, serverDoc) { return !!base && baseOf(serverDoc) === base; }

  function newState(doc) {
    var d = clone(doc);
    if (!d.look || typeof d.look !== 'object') d.look = {};
    if (!Array.isArray(d.hashtags)) d.hashtags = [];
    return {
      doc: d, version: d.version, base: baseOf(d),
      selectedSlideId: d.slides && d.slides.length ? d.slides[0].id : null,
      history: [], future: [],
      dirty: false, saving: false,
      rev: 0, saveSeq: 0, retry: 0, failed: false, conflict: false,
      lastKey: null, lastAt: 0
    };
  }

  function findSlide(doc, id) {
    var list = (doc && doc.slides) || [];
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }
  function slideIndex(doc, id) {
    var list = (doc && doc.slides) || [];
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return i;
    return -1;
  }
  function ensureSelection(st) {
    var slides = st.doc.slides || [];
    if (!slides.length) { st.selectedSlideId = null; return; }
    if (slideIndex(st.doc, st.selectedSlideId) < 0) st.selectedSlideId = slides[0].id;
  }

  // Aplica `mutator` num clone. false se nada mudou. Mesmo coalesceKey em até 900 ms = um passo só.
  function stateCommit(st, mutator, opts, now) {
    opts = opts || {};
    now = now == null ? Date.now() : now;
    var before = pickEditable(st.doc);
    var next = clone(st.doc);
    var res = mutator(next);
    if (res === false) return false;
    var after = pickEditable(next);
    if (JSON.stringify(before) === JSON.stringify(after)) return false;
    var key = opts.coalesceKey || null;
    var coalesce = !!key && key === st.lastKey && (now - st.lastAt) < COALESCE_MS && st.history.length > 0;
    if (!coalesce) {
      st.history.push(before);
      if (st.history.length > HISTORY_MAX) st.history.shift();
    }
    st.lastKey = key;
    st.lastAt = now;
    st.future = [];
    st.doc = next;
    st.dirty = true;
    st.rev += 1;
    ensureSelection(st);
    return true;
  }
  function restore(st, snap) {
    var next = {};
    Object.keys(st.doc).forEach(function (k) { next[k] = st.doc[k]; });
    var s = clone(snap);
    Object.keys(s).forEach(function (k) { next[k] = s[k]; });
    st.doc = next;
    st.lastKey = null;
    st.dirty = true;
    st.rev += 1;
    ensureSelection(st);
  }
  function stateUndo(st) {
    if (!st.history.length) return false;
    st.future.push(pickEditable(st.doc));
    if (st.future.length > HISTORY_MAX) st.future.shift();
    restore(st, st.history.pop());
    return true;
  }
  function stateRedo(st) {
    if (!st.future.length) return false;
    st.history.push(pickEditable(st.doc));
    if (st.history.length > HISTORY_MAX) st.history.shift();
    restore(st, st.future.pop());
    return true;
  }

  // Mescla do servidor: só image / status / image_progress / error, sem sobrescrever edição local.
  function mergeServer(st, server, opts) {
    opts = opts || {};
    var changed = false;
    var byId = {};
    (server.slides || []).forEach(function (s) { byId[s.id] = s; });
    function mergeList(list, count) {
      (list || []).forEach(function (l) {
        var s = byId[l.id];
        if (!s || !s.image) return;
        if (!l.image) { l.image = s.image; if (count) changed = true; }
      });
    }
    mergeList(st.doc.slides, true);
    st.history.forEach(function (h) { mergeList(h.slides, false); });
    st.future.forEach(function (h) { mergeList(h.slides, false); });
    ['status', 'image_progress', 'error'].forEach(function (k) {
      var a = JSON.stringify(st.doc[k] === undefined ? null : st.doc[k]);
      var b = JSON.stringify(server[k] === undefined ? null : server[k]);
      if (a !== b) { st.doc[k] = server[k] === undefined ? null : server[k]; changed = true; }
    });
    if (opts.applyVersion !== false && typeof server.version === 'number' && server.version >= st.version) {
      st.version = server.version;
      st.doc.version = server.version;
    }
    return changed;
  }

  // ── operações de slide ──────────────────────────────────────────────
  function newSlideId() {
    var s = '';
    for (var i = 0; i < 8; i++) s += Math.floor(Math.random() * 16).toString(16);
    return s;
  }
  function makeSlide(id, base) {
    var s = { id: id || newSlideId(), kind: 'desenvolvimento', title: 'Novo slide', body: 'Escreva o texto deste slide.',
              highlight: '', goal: '', image_prompt: '', image: null, video_timestamp: null, design: {} };
    if (base && base.design && base.design.imageMode) s.design.imageMode = base.design.imageMode;
    return s;
  }
  function opInsertSlideAfter(doc, afterId, slide) {
    if ((doc.slides || []).length >= MAX_SLIDES) return false;
    var i = slideIndex(doc, afterId);
    doc.slides.splice(i < 0 ? doc.slides.length : i + 1, 0, slide);
    return true;
  }
  function opDeleteSlide(doc, id) {
    if ((doc.slides || []).length <= 1) return false;
    var i = slideIndex(doc, id);
    if (i < 0) return false;
    doc.slides.splice(i, 1);
    return true;
  }
  function opDuplicateSlide(doc, id, newId) {
    if ((doc.slides || []).length >= MAX_SLIDES) return false;
    var i = slideIndex(doc, id);
    if (i < 0) return false;
    var c = clone(doc.slides[i]);
    c.id = newId || newSlideId();
    doc.slides.splice(i + 1, 0, c);
    return true;
  }
  // dir: -1 = para a esquerda (antes), +1 = para a direita (depois).
  function opMoveSlide(doc, id, dir) {
    var list = doc.slides || [];
    var i = slideIndex(doc, id), j = i + dir;
    if (i < 0 || j < 0 || j >= list.length) return false;
    var tmp = list[i]; list[i] = list[j]; list[j] = tmp;
    return true;
  }
  function selectionAfterDelete(slides, index) {
    if (!slides.length) return null;
    return slides[Math.min(index, slides.length - 1)].id;
  }

  // ── rótulos ─────────────────────────────────────────────────────────
  function kindLabel(kind) { return (KIND_INFO[kind] || ['Slide'])[0]; }
  function kindGoal(kind) { return (KIND_INFO[kind] || ['', ''])[1]; }
  function stripAria(index, kind, title) { return (index + 1) + '. ' + kindLabel(kind) + ': ' + (title || 'sem título'); }
  function saveLabel(st) {
    if (!st) return 'Salvo';
    if (st.conflict) return 'Não salvo';
    if (st.failed) return 'Não salvo';
    if (st.saving || st.dirty) return 'Salvando…';
    return 'Salvo';
  }

  // ── score (handoff §4.3): 52 + 12 por regra cumprida ────────────────
  function scoreItems(doc, idx) {
    var slides = (doc && doc.slides) || [];
    var n = slides.length;
    var cur = slides[idx] || slides[0] || {};
    var tl = String(cur.title || '').length;
    var longBody = -1;
    for (var i = 0; i < n; i++) if (String(slides[i].body || '').length > SOFT.body) { longBody = i; break; }
    var lastCta = n > 0 && slides[n - 1].kind === 'cta';
    var tags = Array.isArray(doc && doc.hashtags) ? doc.hashtags.length : 0;
    var capOk = String((doc && doc.caption) || '').length > 20 && tags >= 3;
    return [
      { ok: tl <= SOFT.cover, text: tl <= SOFT.cover ? 'Capa com gancho curto e claro'
          : 'Título do slide atual está longo — tente até 48 caracteres', i: idx },
      { ok: longBody < 0, text: longBody < 0 ? 'Um assunto por slide, textos enxutos'
          : 'Algum slide tem mais de 140 caracteres de texto', i: longBody },
      { ok: lastCta, text: lastCta ? 'Termina com uma chamada para ação' : 'O último slide não é um CTA', i: n - 1 },
      { ok: capOk, text: capOk ? 'Legenda e hashtags prontas' : 'Falta legenda ou hashtags (mín. 3)', tab: 'legenda' }
    ];
  }
  function scoreValue(items) {
    return 52 + (items || []).filter(function (x) { return x.ok; }).length * 12;
  }

  // ── palavras do título que podem virar destaque (regra do protótipo) ─
  function titleWords(title) {
    var seen = {}, out = [];
    String(title || '').split(/\s+/).forEach(function (w) {
      var c = w.replace(/[.,!?:;“”"()]/g, '');
      if (c.length > 2 && !/^\d+$/.test(c) && !seen[c]) { seen[c] = true; out.push(c); }
    });
    return out;
  }
  function toggleHighlight(slide, word) {
    var on = String(slide.highlight || '').toLowerCase() === String(word || '').toLowerCase();
    slide.highlight = on ? '' : String(word || '');
    return !on;
  }

  function mmss(sec) {
    sec = Math.max(0, Number(sec) || 0);
    return Math.floor(sec / 60) + ':' + String(Math.round(sec % 60)).padStart(2, '0');
  }

  function parseFilename(cd, fallback) {
    var m = /filename\*=UTF-8''([^;]+)/i.exec(cd || '');
    if (m) { try { return decodeURIComponent(m[1]); } catch (e) { /* cai no próximo */ } }
    m = /filename="?([^";]+)"?/i.exec(cd || '');
    return m ? m[1] : fallback;
  }

  var pure = {
    EDITABLE: EDITABLE, HISTORY_MAX: HISTORY_MAX, COALESCE_MS: COALESCE_MS, SAVE_DEBOUNCE: SAVE_DEBOUNCE,
    MAX_SLIDES: MAX_SLIDES, SAVE_BACKOFF: SAVE_BACKOFF, LIMITS: LIMITS, SOFT: SOFT, FMT_LABEL: FMT_LABEL,
    KIND_INFO: KIND_INFO, KIND_ORDER: KIND_ORDER,
    clone: clone, pickEditable: pickEditable, buildPutPayload: buildPutPayload, baseOf: baseOf,
    isServerOnlyChange: isServerOnlyChange, newState: newState, findSlide: findSlide, slideIndex: slideIndex,
    ensureSelection: ensureSelection, stateCommit: stateCommit, stateUndo: stateUndo, stateRedo: stateRedo,
    mergeServer: mergeServer, makeSlide: makeSlide, opInsertSlideAfter: opInsertSlideAfter,
    opDeleteSlide: opDeleteSlide, opDuplicateSlide: opDuplicateSlide, opMoveSlide: opMoveSlide,
    selectionAfterDelete: selectionAfterDelete, kindLabel: kindLabel, kindGoal: kindGoal, stripAria: stripAria,
    saveLabel: saveLabel, scoreItems: scoreItems, scoreValue: scoreValue, titleWords: titleWords,
    toggleHighlight: toggleHighlight, mmss: mmss, parseFilename: parseFilename
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = pure;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;   // Node: só a parte pura

  /* ================================================================== */
  /* 2. Tela                                                            */
  /* ================================================================== */

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var ICONS = {
    back: 'M15 18l-6-6 6-6',
    undo: 'M9 14L4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3',
    redo: 'M15 14l5-5-5-5M20 9H9a5 5 0 0 0 0 10h3',
    download: 'M12 3v12M7 11l5 5 5-5M5 21h14',
    chevDown: 'M6 9l6 6 6-6',
    prev: 'M15 18l-6-6 6-6',
    next: 'M9 18l6-6-6-6',
    plus: 'M12 5v14M5 12h14'
  };
  function icon(name, size) {
    var s = document.createElementNS(SVG_NS, 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('width', String(size || 18)); s.setAttribute('height', String(size || 18));
    s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor');
    s.setAttribute('stroke-width', '2.2'); s.setAttribute('stroke-linecap', 'round'); s.setAttribute('stroke-linejoin', 'round');
    s.setAttribute('aria-hidden', 'true');
    var p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', ICONS[name] || '');
    s.appendChild(p);
    return s;
  }
  // el('div', {class, text, onclick, hidden, ...attrs}, [filhos])
  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === undefined || v === null || v === false) return;
      if (k === 'class') e.className = v;
      else if (k === 'text') e.textContent = v;
      else if (k === 'hidden') e.hidden = !!v;
      else if (k === 'disabled') e.disabled = !!v;
      else if (k === 'value') e.value = v;
      else if (k.slice(0, 2) === 'on' && typeof v === 'function') e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? '' : String(v));
    });
    (kids || []).forEach(function (c) { if (c != null) e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return e;
  }
  function toast(msg, type, opts) { if (typeof carToast === 'function') return carToast(msg, type || '', opts); }
  function isTextTarget(t) {
    if (!t) return false;
    var tag = (t.tagName || '').toLowerCase();
    return tag === 'input' || tag === 'textarea' || tag === 'select' || t.isContentEditable;
  }

  var cur = null;

  function mount(rootEl, params, core) {
    cur = new Editor(rootEl, params || {}, core);
    return cur.start();
  }
  function unmount() { if (cur) { var c = cur; cur = null; c.destroy(); } }
  function canLeave() { return cur ? cur.canLeave() : true; }

  function Editor(rootEl, params, core) {
    var self = this;
    var cid = String(params.id || '');
    var cfg = null, st = null;
    var ui = {};
    var listeners = [];
    var destroyed = false;
    var savePromise = null;
    var busy = null;            // ação de IA em curso (bloqueia as demais)
    var identities = [];        // identidades do dono do carrossel
    var panels = null;
    var popover = null;         // {el, btn, close}

    function on(target, type, fn, opts) { target.addEventListener(type, fn, opts); listeners.push([target, type, fn, opts]); }

    function slide() { return findSlide(st.doc, st.selectedSlideId); }
    function sIndex() { return slideIndex(st.doc, st.selectedSlideId); }
    function styleObj() { return (cfg.styles && cfg.styles[st.doc.style]) || st.doc.style; }
    function assetUrl(name) { return carAssetUrl(cid, name); }
    function identity() { return st.doc.identity || { name: '', handle: '' }; }
    function slideCtx(index) {
      var d = st.doc;
      return { style: styleObj(), styleName: d.style, format: d.format, look: d.look || {},
               identity: identity(), index: index, total: d.slides.length, assetUrl: assetUrl };
    }
    function ownerParam() {
      return (CarCore.role === 'admin' && st.doc.owner && st.doc.owner !== 'admin') ? '?owner=' + encodeURIComponent(st.doc.owner) : '';
    }

    /* ---------------------------- API para os painéis ---------------------------- */
    var api = {
      cid: cid,
      get config() { return cfg; },
      get doc() { return st.doc; },
      get state() { return st; },
      get busy() { return busy; },
      get identities() { return identities; },
      role: function () { return CarCore.role || 'public'; },
      slide: slide, index: sIndex, assetUrl: assetUrl, slideCtx: slideCtx, ownerParam: ownerParam,
      commit: function (mutator, opts) { return commit(mutator, opts); },
      undo: function () { doUndo(); },
      select: function (id) { selectSlide(id); },
      flush: function () { return flush(); },
      reload: function () { return reload(); },
      toast: toast,
      // Roda uma ação de IA: spinner no botão, bloqueia as demais e devolve o resultado (ou null).
      runAI: function (key, fn) { return runAI(key, fn); },
      setTab: function (t) { if (panels) panels.setTab(t); },
      reloadIdentities: function () { return loadIdentities(); },
      pollImages: function () { startPolling(); },
      refresh: function () { renderAll(); }
    };

    /* ---------------------------- arranque ---------------------------- */
    this.start = async function () {
      rootEl.replaceChildren(el('div', { class: 'cve-loading', role: 'status' }, [
        el('span', { class: 'cv-spinner', 'aria-hidden': 'true' }), ' Abrindo o editor…'
      ]));
      var doc;
      try {
        var res = await Promise.all([carConfig(), carApi('/' + encodeURIComponent(cid))]);
        cfg = res[0]; doc = res[1];
      } catch (e) {
        if (!destroyed) showLoadError(e);
        return;
      }
      if (destroyed) return;
      if (!root.CarouselSlide) { showLoadError(new Error('O desenhista de slides não carregou.')); return; }
      st = newState(doc);
      await loadIdentities();
      if (destroyed) return;
      build();
      if (root.CarEditorPanels) panels = root.CarEditorPanels.mount(ui.panel, api);
      renderAll();
      startPolling();
      bindGlobal();
      document.title = (st.doc.title || 'Carrossel') + ' · Carrosséis';
    };

    async function loadIdentities() {
      try { identities = await carApi('/api/carousel-identities' + ownerParam()); }
      catch (e) { identities = st.doc.identity && st.doc.identity.id ? [st.doc.identity] : []; }
      return identities;
    }

    function showLoadError(e) {
      rootEl.replaceChildren(el('div', { class: 'cv-page' }, [
        el('div', { class: 'cv-error-box', role: 'alert' }, [
          el('span', { text: 'Não consegui abrir o carrossel. ' + ((e && e.message) || '') }),
          el('span', {}, [
            el('button', { type: 'button', class: 'cv-btn', text: 'Tentar de novo', onclick: function () { self.start(); } }),
            ' ',
            el('button', { type: 'button', class: 'cv-btn cv-btn--ghost', text: 'Voltar à lista',
              onclick: function () { switchCarouselView('lista'); } })
          ])
        ])
      ]));
    }

    /* ---------------------------- DOM ---------------------------- */
    function build() {
      // ── topo
      ui.back = el('button', { type: 'button', class: 'cv-btn cv-btn--icon cve-back', 'aria-label': 'Voltar para Meus carrosséis',
        title: 'Meus carrosséis', onclick: function () { switchCarouselView('lista'); } }, [icon('back', 20)]);
      ui.title = el('input', { type: 'text', class: 'cve-title', 'aria-label': 'Título do carrossel',
        maxlength: String(LIMITS.doc_title), autocomplete: 'off', spellcheck: 'false' });
      on(ui.title, 'input', function () {
        var v = ui.title.value;
        commit(function (d) { d.title = v; }, { coalesceKey: 'doc-title', render: 'none' });
      });
      ui.save = el('span', { class: 'cve-save', role: 'status' }, [el('span', { class: 'cve-save-dot' }), el('span', { class: 'cve-save-text' })]);
      ui.undo = el('button', { type: 'button', class: 'cve-iconbtn', 'aria-label': 'Desfazer', title: 'Desfazer (Ctrl/Cmd+Z)',
        onclick: function () { doUndo(); } }, [icon('undo', 19)]);
      ui.redo = el('button', { type: 'button', class: 'cve-iconbtn', 'aria-label': 'Refazer', title: 'Refazer (Shift+Ctrl/Cmd+Z)',
        onclick: function () { doRedo(); } }, [icon('redo', 19)]);
      ui.scoreVal = el('span', { class: 'cve-score-val' });
      ui.scoreBtn = el('button', { type: 'button', class: 'cv-btn cve-score', 'aria-expanded': 'false', 'aria-haspopup': 'dialog',
        onclick: function () { toggleScore(); } }, ['Score ', ui.scoreVal]);
      ui.share = el('button', { type: 'button', class: 'cv-btn', text: 'Compartilhar', onclick: function () { openShare(); } });
      ui.dlMain = el('button', { type: 'button', class: 'cve-dl-main', onclick: function () { download('zip'); } },
        [icon('download', 17), 'Baixar']);
      ui.dlMore = el('button', { type: 'button', class: 'cve-dl-more', 'aria-haspopup': 'menu', 'aria-expanded': 'false',
        'aria-label': 'Mais opções de download', onclick: function () { toggleDownloadMenu(); } }, [icon('chevDown', 16)]);
      ui.dl = el('div', { class: 'cve-dl' }, [ui.dlMain, ui.dlMore]);
      ui.top = el('header', { class: 'cve-top' }, [
        ui.back, ui.title, ui.save, el('div', { class: 'cve-grow' }),
        el('div', { class: 'cve-undo' }, [ui.undo, ui.redo]),
        el('div', { class: 'cve-sep' }),
        el('div', { class: 'cve-score-wrap' }, [ui.scoreBtn]), ui.share, ui.dl
      ]);

      // ── slides
      ui.count = el('span', { class: 'cve-strip-count' });
      ui.strip = el('ol', { class: 'cve-strip-list' });
      ui.add = el('button', { type: 'button', class: 'cve-add', onclick: function () { addSlide(); } }, [icon('plus', 17), 'Adicionar slide']);
      ui.nav = el('nav', { class: 'cve-strip', 'aria-label': 'Slides do carrossel' }, [
        el('div', { class: 'cve-strip-head' }, [el('span', { text: 'Slides · ' }), ui.count]),
        ui.strip,
        el('div', { class: 'cve-strip-foot' }, [ui.add])
      ]);

      // ── palco
      ui.stageNum = el('strong');
      ui.stageGoal = el('span', { class: 'cve-stage-goal' });
      ui.prev = el('button', { type: 'button', class: 'cve-arrow', 'aria-label': 'Slide anterior', onclick: function () { go(-1); } }, [icon('prev', 20)]);
      ui.next = el('button', { type: 'button', class: 'cve-arrow', 'aria-label': 'Próximo slide', onclick: function () { go(1); } }, [icon('next', 20)]);
      ui.canvas = el('div', { class: 'cve-canvas' });
      ui.banner = el('div', { class: 'cve-banner-slot' });
      ui.moveL = el('button', { type: 'button', text: '← Mover', onclick: function () { moveSlide(-1); } });
      ui.moveR = el('button', { type: 'button', text: 'Mover →', onclick: function () { moveSlide(1); } });
      ui.dup = el('button', { type: 'button', text: 'Duplicar', onclick: function () { duplicateSlide(); } });
      ui.del = el('button', { type: 'button', class: 'is-danger', text: 'Excluir', onclick: function () { deleteSlide(); } });
      ui.stage = el('section', { class: 'cve-stage', 'aria-label': 'Palco' }, [
        ui.banner,
        el('div', { class: 'cve-stage-head' }, [ui.stageNum, el('span', { class: 'cve-stage-dot', 'aria-hidden': 'true' }), ui.stageGoal]),
        el('div', { class: 'cve-stage-row' }, [ui.prev, ui.canvas, ui.next]),
        el('div', { class: 'cve-tools', role: 'toolbar', 'aria-label': 'Ações do slide' },
          [ui.moveL, ui.moveR, el('span', { class: 'cve-tools-sep' }), ui.dup, ui.del]),
        el('span', { class: 'cve-hint', text: 'Use ← → para trocar de slide' })
      ]);

      // ── painel
      ui.panel = el('aside', { class: 'cve-panel', 'aria-label': 'Painel do slide' });
      ui.live = el('div', { class: 'cv-sr-only', role: 'status', 'aria-live': 'polite' });

      ui.root = el('div', { class: 'cve' }, [ui.top, el('div', { class: 'cve-body' }, [ui.nav, ui.stage, ui.panel]), ui.live]);
      rootEl.replaceChildren(ui.root);
      on(window, 'resize', function () { renderStage(); });
    }

    /* ---------------------------- render ---------------------------- */
    function renderAll() {
      renderTop();
      renderStrip();
      renderStage();
      if (panels) panels.render();
    }

    function renderTop() {
      if (document.activeElement !== ui.title) ui.title.value = st.doc.title || '';
      renderSave();
      ui.undo.disabled = !st.history.length;
      ui.redo.disabled = !st.future.length;
      var items = scoreItems(st.doc, Math.max(0, sIndex()));
      var v = scoreValue(items);
      ui.scoreVal.textContent = String(v);
      ui.scoreVal.dataset.level = v >= 80 ? 'ok' : 'warn';
      ui.scoreBtn.setAttribute('aria-label', 'Score ' + v + ' de 100');
      if (popover && popover.kind === 'score') fillScore(popover.el);
    }

    function renderSave() {
      var t = saveLabel(st);
      ui.save.querySelector('.cve-save-text').textContent = t;
      ui.save.dataset.state = t === 'Salvo' ? 'saved' : (t === 'Salvando…' ? 'saving' : 'error');
    }

    function thumbW() { return 56; }

    function renderStrip() {
      var slides = st.doc.slides || [];
      ui.count.textContent = String(slides.length);
      var frag = document.createDocumentFragment();
      slides.forEach(function (s, i) {
        var active = s.id === st.selectedSlideId;
        var thumb = el('span', { class: 'cve-thumb' });
        try { root.CarouselSlide.mountScaled(thumb, s, slideCtx(i), thumbW()); } catch (e) { /* miniatura falhou: segue sem */ }
        var btn = el('button', { type: 'button', class: 'cve-strip-item', 'aria-current': active ? 'true' : 'false',
          'aria-label': stripAria(i, s.kind, s.title), 'data-slide-id': s.id,
          onclick: function () { selectSlide(s.id); } }, [
          el('span', { class: 'cve-strip-n', text: String(i + 1) }),
          thumb,
          el('span', { class: 'cve-strip-text' }, [
            el('span', { class: 'cve-strip-kind', text: kindLabel(s.kind) }),
            el('span', { class: 'cve-strip-title', text: s.title || 'Sem título' })
          ])
        ]);
        frag.appendChild(el('li', {}, [btn]));
      });
      ui.strip.replaceChildren(frag);
      ui.add.disabled = slides.length >= MAX_SLIDES;
      var act = ui.strip.querySelector('[aria-current="true"]');
      if (act && act.scrollIntoView) { try { act.scrollIntoView({ block: 'nearest' }); } catch (e) { /* ok */ } }
    }

    function stageWidth() {
      var fmt = (cfg.formats && cfg.formats[st.doc.format]) || { w: 1080, h: 1350 };
      var ratio = fmt.h / fmt.w;
      var box = ui.stage.getBoundingClientRect();
      var bw = box.width || 600;
      var availW = Math.max(180, bw - (bw < 600 ? 110 : 150));     // setas + respiro
      var availH = Math.max(260, (window.innerHeight || 800) - 58 - 190);
      return Math.round(Math.max(200, Math.min(availH / ratio, availW, 620)));
    }

    function renderStage() {
      if (!st || !ui.canvas) return;
      var s = slide();
      var i = sIndex();
      var n = (st.doc.slides || []).length;
      ui.stageNum.textContent = 'Slide ' + (i + 1) + ' de ' + n;
      ui.stageGoal.textContent = s ? kindGoal(s.kind) : '';
      ui.prev.disabled = i <= 0;
      ui.next.disabled = i >= n - 1;
      ui.moveL.disabled = i <= 0;
      ui.moveR.disabled = i >= n - 1;
      ui.del.disabled = n <= 1;
      ui.dup.disabled = n >= MAX_SLIDES;
      if (!s) { ui.canvas.replaceChildren(); return; }
      try {
        var m = root.CarouselSlide.mountScaled(ui.canvas, s, slideCtx(i), stageWidth());
        m.wrapper.classList.add('cve-canvas-slide');
      } catch (e) {
        ui.canvas.replaceChildren(el('p', { class: 'cv-error-text', text: 'Não consegui desenhar este slide.' }));
      }
      renderBanner();
    }

    function renderBanner() {
      var d = st.doc;
      var kids = [];
      if (st.conflict) {
        kids.push(el('div', { class: 'cv-banner cv-banner--danger', role: 'alert' }, [
          el('span', { text: 'Este carrossel foi alterado em outra janela. Suas últimas alterações não foram salvas.' }),
          el('button', { type: 'button', class: 'cv-btn cv-btn--sm', text: 'Recarregar', onclick: function () { reload(); } })
        ]));
      } else if (d.status === 'gerando_imagens') {
        var p = d.image_progress || {};
        kids.push(el('div', { class: 'cv-banner cv-banner--info', role: 'status' }, [
          el('span', { class: 'cv-spinner', 'aria-hidden': 'true' }),
          el('span', { text: 'Gerando as imagens dos slides… ' + (p.total ? (p.done || 0) + ' de ' + p.total : '') })
        ]));
      } else if (d.image_progress && d.image_progress.error) {
        kids.push(el('div', { class: 'cv-banner', role: 'status' }, [
          el('span', { text: 'Algumas imagens não foram geradas: ' + d.image_progress.error })
        ]));
      }
      ui.banner.replaceChildren.apply(ui.banner, kids);
    }

    /* ---------------------------- edição ---------------------------- */
    // opts.render: 'all' (padrão) | 'stage' (palco + miniatura + topo) | 'none' (só topo)
    // opts.panel: false para não redesenhar o painel (quem digitou já está nele)
    function commit(mutator, opts) {
      opts = opts || {};
      if (!st || st.conflict) return false;
      var changed = stateCommit(st, mutator, opts);
      if (!changed) return false;
      scheduleSave();
      var r = opts.render || 'all';
      renderTop();
      if (r === 'all' || r === 'stage') {
        renderStage();
        if (r === 'all' || opts.strip !== false) renderStrip();
      }
      if (panels && opts.panel !== false && r === 'all') panels.render();
      return true;
    }

    function selectSlide(id) {
      if (slideIndex(st.doc, id) < 0) return;
      st.selectedSlideId = id;
      st.lastKey = null;
      closePopover();
      renderTop(); renderStrip(); renderStage();
      if (panels) panels.render();
    }
    function go(dir) {
      var i = sIndex() + dir;
      var s = (st.doc.slides || [])[i];
      if (s) { selectSlide(s.id); announce('Slide ' + (i + 1) + ' de ' + st.doc.slides.length); }
    }
    function addSlide() {
      var nid = newSlideId();
      var base = slide();
      if (commit(function (d) { return opInsertSlideAfter(d, st.selectedSlideId, makeSlide(nid, base)); })) {
        selectSlide(nid);
        if (panels) panels.setTab('slide');
      }
    }
    function moveSlide(dir) {
      var id = st.selectedSlideId;
      commit(function (d) { return opMoveSlide(d, id, dir); });
    }
    function duplicateSlide() {
      var nid = newSlideId();
      var id = st.selectedSlideId;
      if (commit(function (d) { return opDuplicateSlide(d, id, nid); })) { selectSlide(nid); toast('Slide duplicado'); }
    }
    function deleteSlide() {
      var id = st.selectedSlideId;
      var i = sIndex();
      if (commit(function (d) { return opDeleteSlide(d, id); })) {
        st.selectedSlideId = selectionAfterDelete(st.doc.slides, i);
        renderAll();
        toast('Slide excluído', '', { action: { label: 'Desfazer', onClick: function () { doUndo(); } } });
      }
    }
    function doUndo() {
      if (!st || st.conflict || !stateUndo(st)) return;
      scheduleSave(); renderAll(); announce('Desfeito');
    }
    function doRedo() {
      if (!st || st.conflict || !stateRedo(st)) return;
      scheduleSave(); renderAll(); announce('Refeito');
    }

    /* ---------------------------- IA ---------------------------- */
    async function runAI(key, fn) {
      if (busy) return null;
      busy = key;
      if (panels) panels.render();
      try {
        return await fn();
      } catch (e) {
        var m = (e && e.message) || 'Erro desconhecido.';
        if (e && e.status === 503) m += ' Enquanto isso, dá para editar o texto direto no painel.';
        toast(m, 'error');
        return null;
      } finally {
        busy = null;
        if (!destroyed && panels) panels.render();
      }
    }

    /* ---------------------------- salvar ---------------------------- */
    function scheduleSave(delay) {
      clearTimeout(ui.saveTimer);
      renderSave();
      ui.saveTimer = setTimeout(function () { save(); }, delay == null ? SAVE_DEBOUNCE : delay);
    }
    function save() {
      clearTimeout(ui.saveTimer);
      if (!st || st.conflict || !st.dirty) return Promise.resolve();
      if (st.saving) { st.savePending = true; return savePromise || Promise.resolve(); }
      var s = st;
      var rev = s.rev;
      var payload = buildPutPayload(s.doc, s.version);
      s.saving = true; s.saveSeq += 1; s.failed = false;
      renderSave();
      savePromise = (async function () {
        try {
          var res = await carApi('/' + encodeURIComponent(cid), { method: 'PUT', json: payload });
          if (s !== st) return;
          s.version = res.version; s.doc.version = res.version; s.retry = 0;
          s.base = baseOf(payload);
          s.saving = false;
          if (s.rev === rev) { s.dirty = false; announce('Salvo'); }
          else scheduleSave(0);
        } catch (e) {
          if (s !== st) return;
          s.saving = false;
          if (e && e.status === 409) {
            var again = await autoResolve409(s);
            if (again) { s.retry = 0; ui.saveTimer = setTimeout(function () { save(); }, 0); }
            else if (s === st) { s.conflict = true; renderBanner(); toast('Este carrossel foi alterado em outra janela.', 'error'); }
          } else if (e && (e.status === 0 || e.status >= 500) && s.retry < SAVE_BACKOFF.length) {
            var wait = SAVE_BACKOFF[s.retry]; s.retry += 1;
            ui.saveTimer = setTimeout(function () { save(); }, wait);
          } else {
            s.failed = true;
            toast('Não consegui salvar: ' + ((e && e.message) || 'erro desconhecido'), 'error');
          }
        } finally {
          if (s === st) {
            renderSave();
            if (s.savePending) { s.savePending = false; if (s.dirty && !s.conflict) save(); }
          }
        }
      })();
      return savePromise;
    }
    async function autoResolve409(s) {
      try {
        var srv = await carApi('/' + encodeURIComponent(cid));
        if (s !== st || !isServerOnlyChange(s.base, srv)) return false;
        mergeServer(s, srv, { applyVersion: true });
        if (s.version !== srv.version) return false;
        renderStage(); renderStrip();
        return true;
      } catch (e) { return false; }
    }
    // Espera o que está em voo e salva o resto (ao sair e antes de exportar).
    async function flush() {
      for (var i = 0; i < 6; i++) {
        clearTimeout(ui.saveTimer);
        if (!st.dirty && !st.saving) return true;
        if (st.conflict || st.failed) return false;
        await save();
        if (st.saving && savePromise) await savePromise;
      }
      return !st.dirty;
    }
    async function reload() {
      clearTimeout(ui.saveTimer);
      var doc;
      try { doc = await carApi('/' + encodeURIComponent(cid)); }
      catch (e) { toast('Não consegui recarregar: ' + e.message, 'error'); return; }
      if (destroyed) return;
      var keep = st.selectedSlideId;
      st = newState(doc);
      if (slideIndex(st.doc, keep) >= 0) st.selectedSlideId = keep;
      await loadIdentities();
      renderAll();
      startPolling();
    }

    /* ---------------------------- imagens geradas no servidor ---------------------------- */
    function startPolling() {
      var need = st.doc.status === 'gerando_imagens' || st.doc.status === 'criando';
      if (need && !ui.pollTimer) ui.pollTimer = setInterval(poll, 2500);
      if (!need && ui.pollTimer) { clearInterval(ui.pollTimer); ui.pollTimer = null; }
      renderBanner();
    }
    async function poll() {
      if (destroyed || document.hidden) return;
      try {
        var srv = await carApi('/' + encodeURIComponent(cid));
        if (destroyed) return;
        if (mergeServer(st, srv, { applyVersion: !st.saving })) {
          if (!st.saving && !st.dirty) st.base = baseOf(st.doc);
          renderStage(); renderStrip();
          if (panels) panels.render();
        }
        if (srv.status !== 'gerando_imagens' && srv.status !== 'criando') {
          clearInterval(ui.pollTimer); ui.pollTimer = null; renderBanner();
        }
      } catch (e) { /* tenta na próxima */ }
    }

    /* ---------------------------- popovers (score e download) ---------------------------- */
    function closePopover() {
      if (!popover) return;
      var p = popover; popover = null;
      p.el.remove();
      p.btn.setAttribute('aria-expanded', 'false');
    }
    function openPopover(kind, btn, build) {
      closePopover();
      var box = el('div', { class: 'cve-pop cve-pop--' + kind });
      build(box);
      btn.parentNode.appendChild(box);
      btn.setAttribute('aria-expanded', 'true');
      popover = { el: box, btn: btn, kind: kind };
      var first = box.querySelector('button');
      if (first) first.focus();
    }
    function toggleScore() {
      if (popover && popover.kind === 'score') { closePopover(); return; }
      openPopover('score', ui.scoreBtn, fillScore);
    }
    function fillScore(box) {
      var items = scoreItems(st.doc, Math.max(0, sIndex()));
      var v = scoreValue(items);
      var kids = [el('div', { class: 'cve-score-big' }, [el('strong', { text: String(v), 'data-level': v >= 80 ? 'ok' : 'warn' }),
        el('span', { text: '/ 100' })])];
      items.forEach(function (x) {
        kids.push(el('button', { type: 'button', class: 'cve-score-item', 'data-ok': x.ok ? 'true' : 'false', onclick: function () {
          closePopover();
          if (x.tab) { if (panels) panels.setTab(x.tab); return; }
          if (!x.ok && x.i >= 0 && st.doc.slides[x.i]) { selectSlide(st.doc.slides[x.i].id); if (panels) panels.setTab('slide'); }
        } }, [el('span', { class: 'cve-score-mark', 'aria-hidden': 'true', text: x.ok ? '✓' : '!' }), el('span', { text: x.text })]));
      });
      box.replaceChildren.apply(box, kids);
      box.setAttribute('role', 'dialog');
      box.setAttribute('aria-label', 'Score do carrossel');
    }
    function toggleDownloadMenu() {
      if (popover && popover.kind === 'dl') { closePopover(); return; }
      var i = Math.max(0, sIndex());
      var n = st.doc.slides.length;
      var items = [
        ['Carrossel inteiro (.zip)', n + ' PNGs 1080 px + legenda.txt', function () { download('zip'); }],
        ['Só este slide (.png)', 'Slide ' + (i + 1) + ' · ' + (FMT_LABEL[st.doc.format] || st.doc.format), function () { download('png'); }],
        ['PDF para LinkedIn', 'Um slide por página', function () { download('pdf'); }]
      ];
      openPopover('dl', ui.dlMore, function (box) {
        box.setAttribute('role', 'menu');
        items.forEach(function (it) {
          box.appendChild(el('button', { type: 'button', role: 'menuitem', onclick: function () { closePopover(); it[2](); } },
            [el('strong', { text: it[0] }), el('span', { text: it[1] })]));
        });
        box.addEventListener('keydown', function (e) {
          var btns = Array.prototype.slice.call(box.querySelectorAll('[role="menuitem"]'));
          var k = btns.indexOf(document.activeElement);
          if (e.key === 'ArrowDown') { e.preventDefault(); btns[(k + 1) % btns.length].focus(); }
          if (e.key === 'ArrowUp') { e.preventDefault(); btns[(k - 1 + btns.length) % btns.length].focus(); }
        });
      });
    }

    async function download(kind) {
      var ok = await flush();
      if (!ok) { toast('Salve as alterações antes de baixar (há um problema ao salvar).', 'error'); return; }
      var n = st.doc.slides.length;
      var url = '/' + encodeURIComponent(cid) + '/export?fmt=' + kind;
      if (kind === 'png') url += '&slide=' + encodeURIComponent(st.selectedSlideId);
      var t = toast(kind === 'zip' ? 'Preparando .zip com ' + n + ' slides…' : (kind === 'pdf' ? 'Preparando o PDF…' : 'Preparando o slide…'),
        '', { duration: 60000 });
      try {
        var name = await carDownload(url, 'carrossel.' + kind);
        if (t) t.close();
        toast('Download pronto: ' + name);
      } catch (e) {
        if (t) t.close();
        toast('Não consegui baixar: ' + ((e && e.message) || 'erro'), 'error');
      }
    }

    /* ---------------------------- compartilhar ---------------------------- */
    function openShare() {
      closePopover();
      var share = st.doc.share || {};
      var body = el('div', { class: 'cve-share' });
      var sw = el('button', { type: 'button', class: 'cv-switch', role: 'switch', 'aria-checked': share.enabled ? 'true' : 'false',
        'aria-label': 'Link de leitura' });
      var urlBox = el('div', { class: 'cve-share-url' });
      var note = el('p', { class: 'cv-help', text: 'Desligar o link invalida o endereço atual.' });
      var guest = el('button', { type: 'button', class: 'cv-btn cv-btn--block', text: 'Ver como visitante' });
      function full(tok) { return location.origin + '/c/' + tok; }
      function paint() {
        var s = st.doc.share || {};
        sw.setAttribute('aria-checked', s.enabled ? 'true' : 'false');
        urlBox.hidden = !s.enabled;
        note.hidden = !s.enabled;
        if (s.enabled && s.token) {
          var input = el('input', { class: 'cv-input cv-mono', readonly: 'readonly', value: full(s.token), 'aria-label': 'Endereço do link' });
          var copy = el('button', { type: 'button', class: 'cv-btn cv-btn--primary', text: 'Copiar' });
          copy.addEventListener('click', function () {
            copyText(full(s.token)).then(function () { copy.textContent = 'Copiado ✓'; setTimeout(function () { copy.textContent = 'Copiar'; }, 1800); });
          });
          urlBox.replaceChildren(input, copy);
        }
      }
      sw.addEventListener('click', async function () {
        var want = sw.getAttribute('aria-checked') !== 'true';
        sw.disabled = true;
        try {
          var r = await carApi('/' + encodeURIComponent(cid) + '/share', { method: 'POST', json: { enabled: want } });
          st.doc.share = Object.assign({}, st.doc.share || {}, { enabled: r.enabled, token: r.token });
          paint();
          toast(r.enabled ? 'Link de leitura ligado' : 'Link desligado — o endereço antigo não funciona mais');
        } catch (e) { toast('Não consegui mudar o link: ' + e.message, 'error'); }
        finally { sw.disabled = false; }
      });
      guest.addEventListener('click', async function () {
        var s = st.doc.share || {};
        if (!s.enabled || !s.token) {
          try {
            var r = await carApi('/' + encodeURIComponent(cid) + '/share', { method: 'POST', json: { enabled: true } });
            st.doc.share = Object.assign({}, st.doc.share || {}, { enabled: r.enabled, token: r.token });
          } catch (e) { toast('Não consegui ligar o link: ' + e.message, 'error'); return; }
        }
        await flush();
        m.close();
        switchCarouselView('share', { token: st.doc.share.token, from: cid });
      });
      body.append(
        el('div', { class: 'cve-share-row' }, [
          el('span', { class: 'cve-share-text' }, [
            el('strong', { text: 'Link de leitura' }),
            el('span', { text: 'Quem tiver o link (e estiver logado) vê os slides, baixa e duplica. Não edita.' })
          ]), sw
        ]),
        urlBox, note, guest);
      var m = carModal({ title: 'Compartilhar carrossel', body: body });
      paint();
    }

    function copyText(t) {
      if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(t);
      var ta = el('textarea', { value: t });
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); } catch (e) { /* sem cópia */ }
      ta.remove();
      return Promise.resolve();
    }
    api.copyText = copyText;

    /* ---------------------------- teclado e saída ---------------------------- */
    function bindGlobal() {
      on(document, 'keydown', function (e) {
        if (!st || destroyed) return;
        if (document.querySelector('.cv-scrim')) return;          // modal aberto cuida do teclado
        var mod = e.metaKey || e.ctrlKey;
        if (e.key === 'Escape' && popover) { e.preventDefault(); var b = popover.btn; closePopover(); b.focus(); return; }
        if (mod && (e.key === 'z' || e.key === 'Z')) {
          if (isTextTarget(e.target) && e.target !== ui.title && !e.target.closest('.cve-panel')) return;
          e.preventDefault();
          if (e.shiftKey) doRedo(); else doUndo();
          return;
        }
        if (mod && (e.key === 'y' || e.key === 'Y')) { e.preventDefault(); doRedo(); return; }
        if (isTextTarget(e.target)) return;
        if (e.key === 'ArrowLeft') { e.preventDefault(); go(-1); }
        if (e.key === 'ArrowRight') { e.preventDefault(); go(1); }
      });
      on(document, 'mousedown', function (e) {
        if (popover && !popover.el.contains(e.target) && !popover.btn.contains(e.target)) closePopover();
      });
      on(window, 'beforeunload', function (e) {
        if (st && (st.dirty || st.saving)) { save(); e.preventDefault(); e.returnValue = ''; }
      });
    }

    function announce(msg) {
      if (ui.live) { ui.live.textContent = ''; setTimeout(function () { if (ui.live) ui.live.textContent = msg; }, 30); }
    }

    this.canLeave = async function () {
      if (!st) return true;
      if (busy) { toast('Espere a IA terminar antes de sair.', ''); return false; }
      if (st.conflict) return carConfirm({ title: 'Sair sem salvar?', message: 'As últimas alterações não foram salvas porque o carrossel mudou em outra janela.', confirmLabel: 'Sair mesmo assim', danger: true });
      var ok = await flush();
      if (ok) return true;
      return carConfirm({ title: 'Sair sem salvar?', message: 'Não consegui salvar as últimas alterações.', confirmLabel: 'Sair mesmo assim', danger: true });
    };

    this.destroy = function () {
      destroyed = true;
      clearTimeout(ui.saveTimer);
      if (ui.pollTimer) clearInterval(ui.pollTimer);
      closePopover();
      if (panels && panels.destroy) panels.destroy();
      listeners.forEach(function (l) { l[0].removeEventListener(l[1], l[2], l[3]); });
      listeners = [];
      document.title = 'Carrosséis';
    };
    this.api = api;
  }

  if (typeof CarCore !== 'undefined') CarCore.register('editor', { mount: mount, unmount: unmount, canLeave: canLeave });
  window.CarEditor = { pure: pure, current: function () { return cur; } };
})(typeof window !== 'undefined' ? window : this);
