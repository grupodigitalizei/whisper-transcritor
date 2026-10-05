/*
 * carousel-editor.js — EDITOR do carrossel, parte 1 (E4).
 * Barra superior, lista lateral, palco com edição direta, alças/arrasto, painel Conteúdo mínimo,
 * estado com desfazer/refazer, autosave (PUT com version) e exportação.
 * Regras: docs/CARROSSEL-PLANO.md §5.4 e §5.5.
 *
 * Duas camadas:
 *   1) funções PURAS (estado, commit/undo/redo, mescla do servidor, payload do PUT, offsets) —
 *      exportadas por module.exports para os testes em Node;
 *   2) a tela (DOM), registrada como CarCore.register('editor', ...).
 *
 * Painel direito: se window.CarEditorPanels existir (E5), ele assume o painel inteiro via
 * CarEditorPanels.mount(panelRoot, api). Sem ele, esta tela mostra a aba "Conteúdo" mínima.
 *
 * SEGURANÇA: texto de usuário só por textContent/value; nunca innerHTML.
 */
(function (root) {
  'use strict';

  /* ================================================================== */
  /* 1. Funções puras                                                   */
  /* ================================================================== */

  var EDITABLE = ['title', 'style', 'format', 'language', 'caption', 'hashtags', 'identity', 'collab', 'slides'];
  var HISTORY_MAX = 100;
  var COALESCE_MS = 800;
  var MAX_SLIDES = 20;
  var LIMITS = { title: 300, body: 2000, highlight: 300, image_prompt: 1000, doc_title: 200 };
  var OFFSET_KEYS = { title: 'titleOffsetY', body: 'bodyOffsetY', author: 'authorOffsetY' };
  var SAVE_BACKOFF = [1000, 3000, 10000];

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

  // Corpo do PUT: só os campos editáveis + version (o servidor ignora o resto, mas não mandamos).
  function buildPutPayload(doc, version) {
    var p = pickEditable(doc);
    p.version = version;
    return p;
  }

  // Campos editáveis SEM a imagem dos slides: é o que o servidor muda sozinho (geração de imagens).
  function baseOf(doc) {
    var p = pickEditable(doc);
    if (p.slides) p.slides.forEach(function (sl) { delete sl.image; });
    return JSON.stringify(p);
  }
  // true se o servidor só mudou o que ele mesmo mexe (imagens/status): não é conflito de edição.
  function isServerOnlyChange(base, serverDoc) {
    return !!base && baseOf(serverDoc) === base;
  }

  function newState(doc) {
    var d = clone(doc);
    return {
      doc: d, version: d.version, base: baseOf(d),
      selectedSlideId: d.slides && d.slides.length ? d.slides[0].id : null,
      selectedPart: null,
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

  // Aplica `mutator` num clone do documento. Devolve false se nada mudou (não suja o histórico).
  // Mesmos `coalesceKey` em até 800 ms viram um passo só de desfazer.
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
    var cur = st.doc;
    var next = {};
    Object.keys(cur).forEach(function (k) { next[k] = cur[k]; });   // status, usage, share... ficam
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

  // Mescla do servidor (plano §5.5): só image / status / image_progress / error, sem sobrescrever
  // edições locais. A imagem do servidor entra se o slide local não tem imagem ou já é a mesma.
  // Também corrige os snapshots do histórico para o desfazer não "apagar" a imagem recém-chegada.
  // opts.applyVersion=false quando há um PUT em voo (a resposta dele traz a version certa).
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

  // ── offsets e arrasto ───────────────────────────────────────────────
  function offsetKey(part) { return OFFSET_KEYS[part] || null; }

  // Arrasto vertical: dy em pixels da tela → pixels do slide (dividindo pela escala do palco).
  function offsetFromDrag(start, dyScreen, scale) {
    return clamp(Math.round((start || 0) + dyScreen / (scale || 1)), -1000, 1000);
  }
  // Setas: ↑/↓ 4 px; com Shift 20 px. null se a tecla não é de offset.
  function offsetFromKey(cur, key, shift) {
    var step = shift ? 20 : 4;
    if (key === 'ArrowUp') return clamp((cur || 0) - step, -1000, 1000);
    if (key === 'ArrowDown') return clamp((cur || 0) + step, -1000, 1000);
    return null;
  }
  // Arrastar a foto para baixo mostra a parte de cima dela: o object-position diminui.
  function imageOffsetFromDrag(start, dySlidePx, boxH) {
    var v = (start == null ? 70 : start) - (dySlidePx / (boxH || 1)) * 100;
    return clamp(Math.round(v * 10) / 10, 0, 100);
  }
  function zoomFromWheel(cur, deltaY) {
    return clamp(Math.round(((cur || 1) - deltaY * 0.002) * 100) / 100, 0.5, 4);
  }

  function setDesignValue(doc, slideId, key, value) {
    var s = findSlide(doc, slideId);
    if (!s) return false;
    if (!s.design || typeof s.design !== 'object') s.design = {};
    s.design[key] = value;
    return true;
  }

  // ── operações de slide (mutadores puros) ────────────────────────────
  function newSlideId() {
    var s = '';
    for (var i = 0; i < 8; i++) s += Math.floor(Math.random() * 16).toString(16);
    return s;
  }
  function makeSlide(id) {
    return { id: id || newSlideId(), kind: 'conteudo', title: '', body: '', highlight: '', goal: '',
             image_prompt: '', image: null, video_timestamp: null, design: {} };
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
  // Depois de excluir o slide `index`, quem fica selecionado: o próximo; no último, o anterior.
  function selectionAfterDelete(slides, index) {
    if (!slides.length) return null;
    return slides[Math.min(index, slides.length - 1)].id;
  }

  function slideLabel(index, kind, kindLabels) {
    var lb = (kindLabels && kindLabels[kind]) || kind || 'Slide';
    return (index + 1) + '. ' + lb;
  }
  function stageAriaLabel(index, total, title) {
    return 'Slide ' + (index + 1) + ' de ' + total + ': ' + (title || 'sem título');
  }
  function firstLine(s) {
    return String(s || '').split('\n').filter(function (x) { return x.trim(); })[0] || '';
  }

  function parseFilename(cd, fallback) {
    var m = /filename\*=UTF-8''([^;]+)/i.exec(cd || '');
    if (m) { try { return decodeURIComponent(m[1]); } catch (e) { /* cai no próximo */ } }
    m = /filename="?([^";]+)"?/i.exec(cd || '');
    return m ? m[1] : fallback;
  }

  var pure = {
    EDITABLE: EDITABLE, HISTORY_MAX: HISTORY_MAX, COALESCE_MS: COALESCE_MS, MAX_SLIDES: MAX_SLIDES,
    SAVE_BACKOFF: SAVE_BACKOFF, LIMITS: LIMITS,
    baseOf: baseOf, isServerOnlyChange: isServerOnlyChange,
    clone: clone, pickEditable: pickEditable, buildPutPayload: buildPutPayload, newState: newState,
    findSlide: findSlide, slideIndex: slideIndex, ensureSelection: ensureSelection,
    stateCommit: stateCommit, stateUndo: stateUndo, stateRedo: stateRedo, mergeServer: mergeServer,
    offsetKey: offsetKey, offsetFromDrag: offsetFromDrag, offsetFromKey: offsetFromKey,
    imageOffsetFromDrag: imageOffsetFromDrag, zoomFromWheel: zoomFromWheel, setDesignValue: setDesignValue,
    makeSlide: makeSlide, opInsertSlideAfter: opInsertSlideAfter, opDeleteSlide: opDeleteSlide,
    opDuplicateSlide: opDuplicateSlide, selectionAfterDelete: selectionAfterDelete,
    slideLabel: slideLabel, stageAriaLabel: stageAriaLabel, firstLine: firstLine, parseFilename: parseFilename
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = pure;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;   // Node: só a parte pura

  /* ================================================================== */
  /* 2. Tela                                                            */
  /* ================================================================== */

  var STYLE_LABELS = {
    editorial: 'Editorial', dark: 'Dark', moderno: 'Moderno', minimalista: 'Minimalista',
    viral: 'Viral', storytelling: 'Storytelling', twitter: 'Twitter / X'
  };
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var ICONS = {
    undo: 'M9 14L4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3',
    redo: 'M15 14l5-5-5-5M20 9H9a5 5 0 0 0 0 10h3',
    back: 'M15 18l-6-6 6-6',
    download: 'M12 3v12M7 11l5 5 5-5M5 21h14',
    more: 'M5 12h.01M12 12h.01M19 12h.01',
    plus: 'M12 5v14M5 12h14',
    minus: 'M5 12h14',
    trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3',
    score: 'M4 20V10M10 20V4M16 20v-8M22 20H2'
  };

  function icon(name, size) {
    var s = document.createElementNS(SVG_NS, 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('width', String(size || 20)); s.setAttribute('height', String(size || 20));
    s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor');
    s.setAttribute('stroke-width', '2'); s.setAttribute('stroke-linecap', 'round'); s.setAttribute('stroke-linejoin', 'round');
    s.setAttribute('aria-hidden', 'true');
    var p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', ICONS[name]);
    s.appendChild(p);
    return s;
  }

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v == null || v === false) return;
      if (k === 'class') e.className = v;
      else if (k === 'text') e.textContent = v;
      else if (k === 'value') e.value = v;
      else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2).toLowerCase(), v);
      else e.setAttribute(k, v === true ? '' : String(v));
    });
    (kids || []).forEach(function (c) {
      if (c == null || c === false) return;
      e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return e;
  }

  function toast(msg, type) { if (typeof carToast === 'function') carToast(msg, type || ''); }

  function askConfirm(opts) {
    if (typeof showConfirm === 'function') return showConfirm(opts);
    return Promise.resolve(window.confirm((opts.title || '') + '\n' + (opts.message || '')));
  }

  function isTextTarget(t) {
    if (!t || !t.tagName) return false;
    var tag = t.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t.isContentEditable;
  }

  var cur = null;   // instância montada

  function mount(rootEl, params, core) {
    if (cur) { try { cur.destroy(); } catch (e) { /* ok */ } cur = null; }
    var inst = new Editor(rootEl, params, core);
    cur = inst;
    return inst.start();
  }
  function unmount() {
    if (cur) { var c = cur; cur = null; c.destroy(); }
  }
  function canLeave() { return cur ? cur.canLeave() : true; }

  function Editor(rootEl, params, core) {
    var self = this;
    var cid = String(params.id);
    var cfg = null;
    var st = null;
    var ui = {};
    var subs = [];
    var listeners = [];
    var destroyed = false;
    var panelHandle = null;
    var thumbCache = {};
    var exportFmt = 'jpg';
    var banners = { ext: '' };
    var savePromise = null;

    function on(target, type, fn, opts) {
      target.addEventListener(type, fn, opts);
      listeners.push([target, type, fn, opts]);
    }

    function slide() { return findSlide(st.doc, st.selectedSlideId); }
    function sIndex() { return slideIndex(st.doc, st.selectedSlideId); }
    function styleObj() { return (cfg.styles && cfg.styles[st.doc.style]) || undefined; }
    function assetUrl(name) { return carAssetUrl(cid, name); }
    function renderOk() { return !!(cfg.render && cfg.render.ok); }

    function slideCtx(index, editable) {
      var d = st.doc;
      return {
        style: styleObj() || d.style, styleName: d.style, format: d.format,
        index: index, total: d.slides.length,
        identity: d.identity || {}, collab: d.collab || {},
        assetUrl: assetUrl, editable: editable || false
      };
    }
    function resolved(sl) {
      return root.CarouselSlide.resolveDesign(sl, styleObj() || st.doc.style, st.doc.format);
    }

    /* ---------------------------- API pública (E5) ---------------------------- */
    var api = {
      cid: cid,
      config: null,
      carApi: carApi,
      assetUrl: assetUrl,
      core: core,
      panelRoot: null,
      getState: function () { return st; },
      commit: function (mutator, opts) { return commit(mutator, opts); },
      undo: function () { doUndo(); },
      redo: function () { doRedo(); },
      selectSlide: function (id) { selectSlide(id); },
      selectPart: function (part, o) { selectPart(part, o); },
      selectedSlide: function () { return slide(); },
      reload: function () { return reload(); },
      flush: function () { return flush(); },
      setStatusBanner: function (msg) { banners.ext = msg || ''; renderBanners(); },
      onChange: function (cb) {
        subs.push(cb);
        return function () { var i = subs.indexOf(cb); if (i >= 0) subs.splice(i, 1); };
      },
      refresh: function () { refreshAll(); }
    };
    // O E5 atribui api.openScore = function () {...}; atribuir já habilita o botão "Score do carrossel".
    var openScoreFn = null;
    Object.defineProperty(api, 'openScore', {
      enumerable: true, configurable: true,
      get: function () { return openScoreFn; },
      set: function (fn) { openScoreFn = typeof fn === 'function' ? fn : null; if (st && ui.scoreBtn) refreshChrome(); }
    });
    this.api = api;

    function emit(type, extra) {
      var ev = { type: type };
      if (extra) Object.keys(extra).forEach(function (k) { ev[k] = extra[k]; });
      subs.slice().forEach(function (cb) { try { cb(ev); } catch (e) { console.error('editor onChange', e); } });
    }

    /* ---------------------------- arranque ---------------------------- */
    this.start = async function () {
      rootEl.replaceChildren(el('div', { class: 'car-loading', role: 'status' }, [
        el('span', { class: 'car-spinner', 'aria-hidden': 'true' }), 'Abrindo o editor…'
      ]));
      var doc;
      try {
        var res = await Promise.all([carConfig(), carApi('/' + encodeURIComponent(cid))]);
        cfg = res[0]; doc = res[1];
      } catch (e) {
        if (destroyed) return;
        showLoadError(e);
        return;
      }
      if (destroyed) return;
      if (!root.CarouselSlide) { showLoadError(new Error('carousel-slide.js não carregou.')); return; }
      api.config = cfg;
      st = newState(doc);
      build();
      refreshAll();
      mountPanel();
      updatePolling();
      bindGlobal();
      setTimeout(function () { if (!destroyed) { try { (rootEl.firstElementChild || rootEl).scrollIntoView({ block: 'start' }); } catch (e) { /* ok */ } } }, 80);
    };

    function showLoadError(e) {
      var p = el('p', { class: 'car-error', role: 'alert', text: 'Não consegui abrir o carrossel. ' + (e && e.message ? e.message : '') });
      var retry = el('button', { type: 'button', class: 'car-btn', text: 'Tentar de novo', onclick: function () { self.start(); } });
      var back = el('button', { type: 'button', class: 'car-btn car-btn-ghost', text: 'Voltar à lista',
        onclick: function () { switchCarouselView('lista'); } });
      rootEl.replaceChildren(el('div', { class: 'car-ed-loaderr' }, [p, el('div', { class: 'car-row' }, [retry, back])]));
    }

    /* ---------------------------- construção do DOM ---------------------------- */
    function build() {
      // barra superior
      ui.back = el('button', { type: 'button', class: 'car-btn car-btn-ghost car-ed-back', 'aria-label': 'Voltar para a lista de carrosséis',
        onclick: function () { switchCarouselView('lista'); } }, [icon('back'), el('span', { text: 'Voltar' })]);
      ui.titleInput = el('input', { type: 'text', class: 'car-input car-ed-title', 'aria-label': 'Título do carrossel',
        maxlength: String(LIMITS.doc_title), autocomplete: 'off', placeholder: 'Título do carrossel' });
      on(ui.titleInput, 'input', function () {
        var v = ui.titleInput.value;
        commit(function (d) { d.title = v; }, { coalesceKey: 'doc-title', source: 'topbar', noPanelSync: false });
      });
      ui.chip = el('span', { class: 'car-badge car-ed-chip', hidden: true });
      ui.styleSel = el('select', { class: 'car-select car-ed-sel', 'aria-label': 'Estilo visual' });
      Object.keys(cfg.styles || {}).forEach(function (k) {
        ui.styleSel.appendChild(el('option', { value: k, text: STYLE_LABELS[k] || k }));
      });
      on(ui.styleSel, 'change', function () {
        var v = ui.styleSel.value; commit(function (d) { d.style = v; }, { source: 'topbar' });
      });
      ui.formatSel = el('select', { class: 'car-select car-ed-sel', 'aria-label': 'Formato do slide' });
      Object.keys(cfg.formats || {}).forEach(function (k) {
        ui.formatSel.appendChild(el('option', { value: k, text: (cfg.formats[k] && cfg.formats[k].label) || k }));
      });
      on(ui.formatSel, 'change', function () {
        var v = ui.formatSel.value; commit(function (d) { d.format = v; }, { source: 'topbar' });
      });
      ui.scoreBtn = el('button', { type: 'button', class: 'car-btn', onclick: function () {
        if (typeof api.openScore === 'function') api.openScore();
      } }, [icon('score', 18), el('span', { text: 'Score do carrossel' })]);
      ui.undoBtn = el('button', { type: 'button', class: 'car-icon-btn', 'aria-label': 'Desfazer', title: 'Desfazer (Ctrl/Cmd+Z)',
        onclick: function () { doUndo(); } }, [icon('undo')]);
      ui.redoBtn = el('button', { type: 'button', class: 'car-icon-btn', 'aria-label': 'Refazer', title: 'Refazer (Shift+Ctrl/Cmd+Z)',
        onclick: function () { doRedo(); } }, [icon('redo')]);
      ui.saveInd = el('span', { class: 'car-ed-save is-saved', 'data-save-state': 'saved' }, [
        el('span', { class: 'car-ed-save-text', text: 'Salvo' })
      ]);
      ui.saveRetry = el('button', { type: 'button', class: 'car-btn car-ed-save-retry', text: 'Tentar de novo', hidden: true,
        onclick: function () { st.retry = 0; st.failed = false; save(); refreshSaveIndicator(); } });
      ui.live = el('div', { class: 'car-sr-only', role: 'status', 'aria-live': 'polite' });
      ui.zipReason = el('span', { id: 'car-ed-zip-reason', class: 'car-sr-only' });
      ui.zipBtn = el('button', { type: 'button', class: 'car-btn car-btn-primary car-ed-zip', 'aria-describedby': 'car-ed-zip-reason',
        onclick: function () { doExport({}); } }, [icon('download', 18), el('span', { class: 'car-ed-zip-text', text: 'Baixar tudo (.zip)' })]);
      ui.moreBtn = el('button', { type: 'button', class: 'car-btn', 'aria-haspopup': 'menu', 'aria-expanded': 'false',
        'aria-label': 'Mais opções de download', onclick: function () { openMenu(ui.moreBtn, downloadMenuItems, 'down'); } },
        [icon('more', 18), el('span', { class: 'car-ed-more-text', text: 'Mais opções' })]);

      var bar = ui.bar = el('div', { class: 'car-editor-bar car-ed-bar' }, [
        el('div', { class: 'car-ed-group car-ed-group-main' }, [ui.back, ui.titleInput, ui.chip, ui.styleSel, ui.formatSel]),
        el('div', { class: 'car-ed-group car-ed-group-actions' }, [
          ui.scoreBtn, ui.undoBtn, ui.redoBtn, ui.saveInd, ui.saveRetry,
          ui.zipBtn, el('span', { class: 'car-ed-menuwrap' }, [ui.moreBtn]), ui.zipReason, ui.live
        ])
      ]);

      // alertas (409, erros) e faixa de status
      ui.alerts = el('div', { class: 'car-ed-alerts' });

      // coluna esquerda
      ui.list = el('ol', { class: 'car-ed-slidelist', 'aria-label': 'Slides do carrossel' });
      ui.addBtn = el('button', { type: 'button', class: 'car-btn car-ed-add', onclick: function () { addSlide(); } },
        [icon('plus', 18), el('span', { text: 'Slide' })]);
      ui.addBtn.setAttribute('aria-label', 'Adicionar slide depois do atual');
      var left = el('div', { class: 'car-slides car-ed-left' }, [ui.list, ui.addBtn]);

      // palco
      ui.banners = el('div', { class: 'car-ed-banners' });
      ui.canvasHost = el('div', { class: 'car-stage-canvas car-ed-canvas' });
      ui.zoom = el('input', { type: 'range', min: '1', max: '3', step: '0.05', class: 'car-ed-zoom', 'aria-label': 'Zoom da foto' });
      on(ui.zoom, 'input', function () { onZoom(parseFloat(ui.zoom.value)); });
      ui.zoomWrap = el('label', { class: 'car-ed-zoomwrap', hidden: true }, [el('span', { text: 'Zoom da foto' }), ui.zoom]);
      ui.photoBtn = el('button', { type: 'button', class: 'car-btn', 'aria-pressed': 'false', text: 'Foto',
        onclick: function () { selectPart(st.selectedPart === 'image' ? null : 'image', { focusStage: true }); } });
      ui.textBtn = el('button', { type: 'button', class: 'car-btn', 'aria-pressed': 'false', text: 'Texto',
        onclick: function () { selectPart(st.selectedPart === 'body' ? null : 'body', { focusStage: true }); } });
      ui.spaceMinus = el('button', { type: 'button', class: 'car-icon-btn car-ed-spacebtn', 'aria-label': 'Diminuir o espaço entre os elementos',
        title: 'Espaço −', onclick: function () { changeSpacing(-4); } }, [icon('minus', 18)]);
      ui.spaceVal = el('span', { class: 'car-ed-spaceval', 'aria-hidden': 'true' });
      ui.spacePlus = el('button', { type: 'button', class: 'car-icon-btn car-ed-spacebtn', 'aria-label': 'Aumentar o espaço entre os elementos',
        title: 'Espaço +', onclick: function () { changeSpacing(4); } }, [icon('plus', 18)]);
      ui.spaceGroup = el('div', { class: 'car-ed-space', role: 'group', 'aria-label': 'Espaço entre os elementos' },
        [el('span', { class: 'car-ed-spacelabel', text: 'Espaço' }), ui.spaceMinus, ui.spaceVal, ui.spacePlus]);
      ui.stageMore = el('button', { type: 'button', class: 'car-btn', 'aria-haspopup': 'menu', 'aria-expanded': 'false', text: 'Mais',
        onclick: function () { openMenu(ui.stageMore, stageMenuItems, 'up'); } });
      ui.delBtn = el('button', { type: 'button', class: 'car-btn car-btn-danger', onclick: function () { deleteSlide(); } },
        [icon('trash', 18), el('span', { text: 'Excluir slide' })]);
      ui.goal = el('p', { class: 'car-ed-goal' });
      ui.stagebar = el('div', { class: 'car-ed-stagebar', role: 'toolbar', 'aria-label': 'Ferramentas do slide' }, [
        ui.photoBtn, ui.textBtn, ui.spaceGroup, el('span', { class: 'car-ed-menuwrap' }, [ui.stageMore]), ui.zoomWrap
      ]);
      var stage = el('div', { class: 'car-stage car-ed-stage' }, [
        ui.banners, ui.canvasHost, ui.stagebar, el('div', { class: 'car-ed-stagefoot' }, [ui.delBtn, ui.goal])
      ]);

      // direita
      ui.panel = el('div', { class: 'car-panel car-ed-panel', id: 'car-panel-root' });
      api.panelRoot = ui.panel;

      var body = el('div', { class: 'car-editor-body car-ed-body' }, [left, stage, ui.panel]);
      rootEl.replaceChildren(el('div', { class: 'car-editor car-ed' }, [bar, ui.alerts, body]));

      // eventos do palco
      on(ui.canvasHost, 'keydown', onStageKeyCapture, true);
      on(ui.canvasHost, 'focusout', onStageFocusOut);
      on(ui.canvasHost, 'pointerdown', onStagePointerDown);
      on(ui.canvasHost, 'keydown', onStageKeyDown);
      on(ui.canvasHost, 'click', function (ev) {
        if (!ev.target.closest('[data-slide-part],[data-drag-part]') && st.selectedPart) selectPart(null);
      });
      on(ui.canvasHost, 'wheel', onStageWheel, { passive: false });

      // lista: setas
      on(ui.list, 'keydown', onListKey);

      // redimensionamento do palco
      if (typeof ResizeObserver === 'function') {
        ui.ro = new ResizeObserver(function () { fitStage(); });
        ui.ro.observe(ui.canvasHost);
        ui.ro.observe(ui.bar);
      }
      on(window, 'resize', fitStage);
    }

    function bindGlobal() {
      on(document, 'keydown', function (ev) {
        if (!(ev.metaKey || ev.ctrlKey) || ev.altKey) return;
        if (String(ev.key).toLowerCase() !== 'z') return;
        if (!rootEl.isConnected || rootEl.closest('[hidden]')) return;
        if (isTextTarget(ev.target)) return;   // texto: o desfazer nativo do campo
        ev.preventDefault();
        if (ev.shiftKey) doRedo(); else doUndo();
      });
      on(window, 'beforeunload', function (ev) {
        if (st && (st.dirty || st.saving)) { ev.preventDefault(); ev.returnValue = ''; return ''; }
      });
      on(document, 'visibilitychange', function () {
        if (document.visibilityState === 'hidden' && st && st.dirty && !st.conflict) save();
      });
      // foco em campos fora do palco: sai da edição direta (o palco não rouba o foco de volta)
      on(document, 'focusin', function (ev) {
        var t = ev.target;
        if (!st || !st.selectedPart || !isTextTarget(t)) return;
        if (ui.canvasHost.contains(t)) return;
        if (!rootEl.contains(t)) return;
        if (ui.zoom === t) return;
        selectPart(null);
      });
    }

    /* ---------------------------- estado: commit / desfazer ---------------------------- */
    function commit(mutator, opts) {
      opts = opts || {};
      var ok = stateCommit(st, mutator, opts, Date.now());
      if (!ok) return false;
      scheduleSave();
      afterChange('commit', opts);
      return true;
    }
    function doUndo() {
      if (!stateUndo(st)) return;
      scheduleSave(); afterChange('undo', { source: 'undo' });
    }
    function doRedo() {
      if (!stateRedo(st)) return;
      scheduleSave(); afterChange('redo', { source: 'redo' });
    }
    function afterChange(type, opts) {
      opts = opts || {};
      refreshChrome();
      if (!opts.noStage) renderStage(opts);
      scheduleList();
      refreshStagebar();
      syncPanel(opts);
      emit(type, { source: opts.source || null });
    }

    function selectSlide(id, o) {
      if (slideIndex(st.doc, id) < 0) return;
      var changed = id !== st.selectedSlideId;
      st.selectedSlideId = id;
      if (changed) st.selectedPart = null;
      st.lastKey = null;
      renderStage(); renderList(); refreshStagebar(); syncPanel();
      if (o && o.focusItem) focusListItem(id);
      emit('select', { slideId: id });
    }
    function selectPart(part, o) {
      o = o || {};
      st.selectedPart = part || null;
      renderStage({ focusStage: !!o.focusStage });
      refreshStagebar();
      emit('select', { part: st.selectedPart });
    }

    /* ---------------------------- salvar ---------------------------- */
    function scheduleSave(delay) {
      clearTimeout(ui.saveTimer);
      if (st.conflict) { refreshSaveIndicator(); return; }
      st.failed = false;
      ui.saveTimer = setTimeout(function () { save(); }, delay == null ? 600 : delay);
      refreshSaveIndicator();
    }

    function save() {
      clearTimeout(ui.saveTimer);
      if (!st || st.conflict || !st.dirty) return Promise.resolve();
      if (st.saving) { st.savePending = true; return savePromise || Promise.resolve(); }
      var s = st;
      var rev = s.rev;
      var payload = buildPutPayload(s.doc, s.version);
      s.saving = true; s.saveSeq += 1; s.failed = false;
      refreshSaveIndicator();
      savePromise = (async function () {
        try {
          var res = await carApi('/' + encodeURIComponent(cid), { method: 'PUT', json: payload });
          if (s !== st) return;
          s.version = res.version; s.doc.version = res.version; s.retry = 0;
          s.base = baseOf(payload);
          s.saving = false;
          if (s.rev === rev) {
            s.dirty = false;
            announce('Salvo');
          } else {
            scheduleSave(0);
          }
        } catch (e) {
          if (s !== st) return;
          s.saving = false;
          if (e && e.status === 409) {
            // o servidor também mexe na version (imagem gerada): se só isso mudou, atualiza e tenta de novo
            var again = await autoResolve409(s);
            if (again) { s.retry = 0; ui.saveTimer = setTimeout(function () { save(); }, 0); }
            else if (s === st) { s.conflict = true; showConflict(); }
          } else if (e && (e.status === 0 || e.status >= 500) && s.retry < SAVE_BACKOFF.length) {
            var wait = SAVE_BACKOFF[s.retry]; s.retry += 1;
            ui.saveTimer = setTimeout(function () { save(); }, wait);
          } else {
            s.failed = true;
            toast('Não consegui salvar: ' + ((e && e.message) || 'erro desconhecido'), 'error');
            announce('Não salvo');
          }
        } finally {
          if (s === st) {
            refreshSaveIndicator();
            if (s.savePending) { s.savePending = false; if (s.dirty && !s.conflict) save(); }
          }
        }
      })();
      return savePromise;
    }

    async function autoResolve409(s) {
      try {
        var srv = await carApi('/' + encodeURIComponent(cid));
        if (s !== st) return false;
        if (!isServerOnlyChange(s.base, srv)) return false;
        mergeServer(s, srv, { applyVersion: true });
        if (s.version !== srv.version) return false;
        renderStage(); scheduleList(); renderBanners(); syncPanel();
        return true;
      } catch (e) { return false; }
    }

    // Espera o que estiver em voo e salva o resto. Usado ao sair e ao exportar.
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

    function announce(msg) {
      if (ui.live) { ui.live.textContent = ''; setTimeout(function () { if (ui.live) ui.live.textContent = msg; }, 30); }
    }

    function showConflict() {
      announce('Este carrossel foi alterado em outra janela');
      toast('Este carrossel foi alterado em outra janela', 'error');
      ui.alerts.replaceChildren(el('div', { class: 'car-banner is-error car-ed-conflict', role: 'alert' }, [
        el('span', { class: 'car-ed-grow', text: 'Este carrossel foi alterado em outra janela. Suas alterações ainda não foram salvas.' }),
        el('button', { type: 'button', class: 'car-btn', text: 'Recarregar', onclick: function () { reload(); } })
      ]));
      refreshSaveIndicator();
    }

    async function reload() {
      clearTimeout(ui.saveTimer);
      var doc;
      try { doc = await carApi('/' + encodeURIComponent(cid)); }
      catch (e) { toast('Não consegui recarregar: ' + e.message, 'error'); return; }
      if (destroyed) return;
      var keepId = st.selectedSlideId;
      st = newState(doc);
      if (slideIndex(st.doc, keepId) >= 0) st.selectedSlideId = keepId;
      ui.alerts.replaceChildren();
      thumbCache = {};
      refreshAll();
      updatePolling();
      emit('reload');
    }

    /* ---------------------------- polling das imagens ---------------------------- */
    function needsPoll() { return st.doc.status === 'gerando_imagens' || st.doc.status === 'criando'; }
    function updatePolling() {
      var need = needsPoll();
      if (need && !ui.pollTimer) ui.pollTimer = setInterval(poll, 3000);
      if (!need && ui.pollTimer) { clearInterval(ui.pollTimer); ui.pollTimer = null; }
      renderBanners();
    }
    async function poll() {
      if (ui.polling || destroyed || !st) return;
      ui.polling = true;
      var s = st, tag = s.saveSeq, prev = s.doc.status;
      try {
        var srv = await carApi('/' + encodeURIComponent(cid));
        if (s !== st || destroyed) return;
        var changed;
        if (prev === 'criando' && srv.status !== 'criando' && !s.dirty && !s.saving) {
          var keep = s.selectedSlideId;
          st = newState(srv);
          if (slideIndex(st.doc, keep) >= 0) st.selectedSlideId = keep;
          refreshAll();
          changed = false;
        } else {
          changed = mergeServer(s, srv, { applyVersion: !s.saving && s.saveSeq === tag });
        }
        if (changed) {
          renderStage(); scheduleList(); syncPanel(); refreshChrome();
          emit('merge');
        }
        updatePolling();
        if (prev === 'gerando_imagens' && st.doc.status !== 'gerando_imagens') {
          toast(st.doc.status === 'erro' ? 'A geração das imagens terminou com erro.' : 'As imagens dos slides ficaram prontas.',
            st.doc.status === 'erro' ? 'error' : 'success');
          announce('Imagens dos slides prontas');
        }
      } catch (e) { /* falha transitória: tenta no próximo ciclo */ }
      finally { ui.polling = false; }
    }

    function renderBanners() {
      var items = [];
      var d = st.doc;
      if (d.status === 'gerando_imagens') {
        var pr = d.image_progress || {};
        var txt = 'Gerando imagens dos slides…' + (pr.total ? ' ' + (pr.done || 0) + ' de ' + pr.total : '');
        items.push(el('div', { class: 'car-banner is-info car-ed-banner', role: 'status' }, [
          el('span', { class: 'car-spinner', 'aria-hidden': 'true' }), el('span', { text: txt })
        ]));
      } else if (d.status === 'criando') {
        items.push(el('div', { class: 'car-banner is-info car-ed-banner', role: 'status' }, [
          el('span', { class: 'car-spinner', 'aria-hidden': 'true' }), el('span', { text: 'Este carrossel ainda está sendo criado…' })
        ]));
      } else if (d.status === 'erro' && d.error) {
        items.push(el('div', { class: 'car-banner is-error car-ed-banner', role: 'alert', text: 'Houve um erro na criação: ' + d.error }));
      }
      if (banners.ext) items.push(el('div', { class: 'car-banner is-info car-ed-banner', role: 'status', text: banners.ext }));
      ui.banners.replaceChildren.apply(ui.banners, items);
    }

    /* ---------------------------- refresh de interface ---------------------------- */
    function refreshAll() {
      refreshChrome(); renderList(); renderStage(); refreshStagebar(); renderBanners(); syncPanel();
    }

    function refreshChrome() {
      var d = st.doc;
      if (document.activeElement !== ui.titleInput) ui.titleInput.value = d.title || '';
      ui.styleSel.value = d.style; ui.formatSel.value = d.format;
      var tipo = d.carousel_type && cfg.labels && cfg.labels.tipos && cfg.labels.tipos[d.carousel_type];
      ui.chip.hidden = !tipo;
      ui.chip.textContent = tipo || '';
      ui.undoBtn.disabled = !st.history.length;
      ui.redoBtn.disabled = !st.future.length;
      // Score: só o E5 sabe abrir
      var hasScore = typeof api.openScore === 'function';
      ui.scoreBtn.disabled = !hasScore;
      ui.scoreBtn.title = hasScore ? 'Ver a nota do carrossel' : 'Disponível quando o painel de IA estiver carregado';
      // exportação
      var ok = renderOk();
      var reason = (cfg.render && cfg.render.reason) || 'A exportação de imagens não está disponível.';
      if (ok) {
        ui.zipBtn.removeAttribute('aria-disabled'); ui.zipBtn.removeAttribute('title'); ui.zipReason.textContent = '';
        ui.moreBtn.removeAttribute('aria-disabled');
      } else {
        ui.zipBtn.setAttribute('aria-disabled', 'true'); ui.zipBtn.title = reason; ui.zipReason.textContent = reason;
        ui.moreBtn.setAttribute('aria-disabled', 'true');
      }
      refreshSaveIndicator();
    }

    function refreshSaveIndicator() {
      var state, text;
      if (st.conflict || st.failed) { state = 'error'; text = 'Não salvo'; }
      else if (st.saving) { state = 'saving'; text = 'Salvando…'; }
      else if (st.dirty) { state = 'dirty'; text = 'Não salvo'; }
      else { state = 'saved'; text = 'Salvo'; }
      ui.saveInd.className = 'car-ed-save is-' + state;
      ui.saveInd.setAttribute('data-save-state', state);
      ui.saveInd.firstChild.textContent = text;
      ui.saveRetry.hidden = !(st.failed && !st.conflict);
    }

    function refreshStagebar() {
      var sl = slide();
      var none = sl ? resolved(sl).imageMode === 'none' : true;
      ui.photoBtn.setAttribute('aria-pressed', String(st.selectedPart === 'image'));
      ui.photoBtn.disabled = none;
      ui.photoBtn.title = none ? 'Este estilo/slide não usa foto' : '';
      ui.textBtn.setAttribute('aria-pressed', String(st.selectedPart === 'body'));
      ui.spaceVal.textContent = sl ? String(resolved(sl).spacing) : '';
      ui.zoomWrap.hidden = st.selectedPart !== 'image';
      if (sl && !ui.zoomWrap.hidden) ui.zoom.value = String(resolved(sl).imageZoom || 1);
      ui.delBtn.disabled = st.doc.slides.length <= 1;
      ui.addBtn.disabled = st.doc.slides.length >= MAX_SLIDES;
      ui.addBtn.title = st.doc.slides.length >= MAX_SLIDES ? 'Limite de ' + MAX_SLIDES + ' slides' : '';
      ui.goal.textContent = sl && sl.goal ? 'Objetivo: ' + sl.goal : '';
    }

    /* ---------------------------- lista lateral ---------------------------- */
    var listTimer = null;
    function scheduleList() {
      clearTimeout(listTimer);
      listTimer = setTimeout(renderList, 250);
    }
    function renderList() {
      clearTimeout(listTimer);
      var d = st.doc, total = d.slides.length;
      var kindLabels = (cfg.labels && cfg.labels.kinds) || {};
      var seen = {};
      var items = [];
      d.slides.forEach(function (sl, i) {
        var active = sl.id === st.selectedSlideId;
        var sig = JSON.stringify([sl, d.style, d.format, d.identity, d.collab, i, total]);
        seen[sl.id] = true;
        var cached = thumbCache[sl.id];
        var li;
        if (cached && cached.sig === sig) {
          li = cached.li;
        } else {
          li = buildListItem(sl, i, total, kindLabels);
          thumbCache[sl.id] = { sig: sig, li: li };
        }
        var btn = li.firstChild;
        btn.setAttribute('aria-current', active ? 'true' : 'false');
        btn.classList.toggle('is-active', active);
        btn.tabIndex = active ? 0 : -1;
        items.push(li);
      });
      Object.keys(thumbCache).forEach(function (k) { if (!seen[k]) delete thumbCache[k]; });
      var af = document.activeElement;
      ui.list.replaceChildren.apply(ui.list, items);
      // reanexar os nós tira o foco; devolve ao mesmo botão
      if (af && af !== document.activeElement && af.isConnected && ui.list.contains(af)) {
        try { af.focus({ preventScroll: true }); } catch (e) { /* ok */ }
      }
    }
    function buildListItem(sl, i, total, kindLabels) {
      var thumb = el('span', { class: 'car-ed-thumb', 'aria-hidden': 'true' });
      try {
        root.CarouselSlide.mountScaled(thumb, sl, slideCtx(i, false), 56);
        var inner = thumb.querySelector('[role="img"]');
        if (inner) { inner.removeAttribute('role'); inner.removeAttribute('aria-label'); }
      } catch (e) { console.error('thumb', e); }
      var btn = el('button', { type: 'button', class: 'car-slide-item car-ed-item', 'data-slide-id': sl.id,
        onclick: function () { selectSlide(sl.id); } }, [
        thumb,
        el('span', { class: 'car-ed-itemtext' }, [
          el('span', { class: 'car-ed-itemkind', text: slideLabel(i, sl.kind, kindLabels) }),
          el('span', { class: 'car-ed-itemtitle', text: firstLine(sl.title) || '(sem título)' })
        ])
      ]);
      btn.setAttribute('aria-label', slideLabel(i, sl.kind, kindLabels) + ': ' + (firstLine(sl.title) || 'sem título'));
      return el('li', { class: 'car-ed-li' }, [btn]);
    }
    function focusListItem(id) {
      var b = ui.list.querySelector('[data-slide-id="' + id + '"]');
      if (b) b.focus();
    }
    function onListKey(ev) {
      var k = ev.key;
      if (['ArrowDown', 'ArrowUp', 'ArrowRight', 'ArrowLeft', 'Home', 'End'].indexOf(k) < 0) return;
      var i = sIndex(), n = st.doc.slides.length, j = i;
      if (k === 'ArrowDown' || k === 'ArrowRight') j = Math.min(n - 1, i + 1);
      else if (k === 'ArrowUp' || k === 'ArrowLeft') j = Math.max(0, i - 1);
      else if (k === 'Home') j = 0; else j = n - 1;
      ev.preventDefault();
      if (j !== i) selectSlide(st.doc.slides[j].id, { focusItem: true });
    }

    /* ---------------------------- palco ---------------------------- */
    function stageWidth() {
      var host = ui.canvasHost;
      var availW = host.clientWidth || 360;
      var fmt = (cfg.formats && cfg.formats[st.doc.format]) || { w: 1080, h: 1350 };
      // cabeçalho fixo do app (~88px) + barra superior + ferramentas e rodapé do palco (~150px): o slide
      // inteiro e as ferramentas cabem na janela quando o editor está no topo (ele rola até lá ao abrir)
      var chrome = (ui.bar ? ui.bar.offsetHeight : 70) + 88 + 150;
      var availH = clamp(window.innerHeight - chrome, 440, 980);
      return Math.max(160, Math.floor(Math.min(availW, availH * fmt.w / fmt.h)));
    }

    function fitStage() {
      if (!ui.mounted || !st) return;
      var w = stageWidth();
      var m = ui.mounted;
      if (Math.abs(w - ui.stageW) < 1) return;
      var ctxW = m.W, ctxH = m.H, scale = w / ctxW;
      m.wrapper.style.width = w + 'px';
      m.wrapper.style.height = (ctxH * scale) + 'px';
      m.slideEl.style.transform = 'scale(' + scale + ')';
      ui.stageW = w; ui.scale = scale;
    }

    function renderStage(o) {
      o = o || {};
      var sl = slide();
      if (!sl) { ui.canvasHost.replaceChildren(); ui.mounted = null; return; }
      // não destrói uma edição de texto em andamento (a menos que o pedido seja de desfazer/seleção)
      var prevFocus = document.activeElement;
      var restore = prevFocus && prevFocus !== document.body && !ui.canvasHost.contains(prevFocus) && !o.focusStage ? prevFocus : null;
      var idx = sIndex(), total = st.doc.slides.length;
      var editable = {
        selected: st.selectedPart,
        onSelect: function (part) { selectPart(part, { focusStage: true }); },
        onCommit: function () { /* a confirmação vem do focusout do palco (várias edições por seleção) */ }
      };
      var ctx = slideCtx(idx, editable);
      var w = stageWidth();
      var fmt = (cfg.formats && cfg.formats[st.doc.format]) || { w: 1080, h: 1350 };
      ui.rendering = true;
      var m;
      try { m = root.CarouselSlide.mountScaled(ui.canvasHost, sl, ctx, w); } finally { ui.rendering = false; }
      m.W = fmt.w; m.H = fmt.h;
      ui.mounted = m; ui.stageW = w; ui.scale = m.scale;
      var inEdit = st.selectedPart === 'title' || st.selectedPart === 'body';
      // role=img só quando não há alças/campos dentro (filhos de role=img não são acessíveis)
      if (!st.selectedPart) {
        m.wrapper.setAttribute('role', 'img');
        m.wrapper.setAttribute('aria-label', stageAriaLabel(idx, total, sl.title));
      } else {
        m.wrapper.setAttribute('role', 'group');
        m.wrapper.setAttribute('aria-label', 'Slide ' + (idx + 1) + ' de ' + total + ' em edição' + (inEdit ? ' (digite para editar o texto)' : ''));
      }
      var imgPart = ui.canvasHost.querySelector('[data-drag-part="image"]');
      if (imgPart) { imgPart.style.touchAction = 'none'; imgPart.style.cursor = 'grab'; }
      // o foco só volta se o re-render o perdeu (não rouba o foco que o usuário acabou de mover)
      if (restore) setTimeout(function () {
        if (restore.isConnected && (document.activeElement === document.body || !document.activeElement)) {
          try { restore.focus({ preventScroll: true }); } catch (e) { /* ok */ }
        }
      }, 0);
    }

    // Esc: a confirmação do texto vem do blur; marcamos antes para o focusout saber que foi Esc.
    function onStageKeyCapture(ev) {
      if (ev.key === 'Escape') ui.escPressed = true;
    }
    function onStageFocusOut(ev) {
      if (ui.rendering) return;   // remoção do nó durante o re-render não é uma edição
      var t = ev.target;
      var part = t && t.getAttribute && t.getAttribute('data-slide-part');
      var esc = ui.escPressed; ui.escPressed = false;
      if ((part === 'title' || part === 'body') && t.isContentEditable) {
        // plaintext-only: textContent (innerText aplicaria o text-transform: uppercase do estilo ao dado)
        var raw = t.contentEditable === 'plaintext-only' ? t.textContent : (t.innerText || t.textContent || '');
        var txt = String(raw || '').replace(/\r/g, '').replace(/\n$/, '');
        var key = part;
        var sid = st.selectedSlideId;
        if (txt.length > LIMITS[key]) txt = txt.slice(0, LIMITS[key]);
        commit(function (d) { var s = findSlide(d, sid); if (!s) return false; s[key] = txt; },
          { coalesceKey: 'stage:' + sid + ':' + key, noStage: true, source: 'stage' });
        if (esc) { st.selectedPart = null; renderStage(); refreshStagebar(); emit('select', { part: null }); }
      }
    }

    function liveOffset(part, el0, val) {
      var wrap = el0.parentElement;
      if (!wrap) return;
      var spacing = resolved(slide()).spacing;
      var px = part === 'body' ? spacing * 0.6 + val : val;
      wrap.style.transform = 'translateY(' + px + 'px)';
    }

    function setOffset(part, val, coalesceKey) {
      var key = offsetKey(part), sid = st.selectedSlideId;
      commit(function (d) { return setDesignValue(d, sid, key, val); },
        { coalesceKey: coalesceKey || null, noStage: true, source: 'stage' });
    }

    function onStagePointerDown(ev) {
      var h = ev.target.closest('[data-drag-part]');
      if (!h || !ui.canvasHost.contains(h)) return;
      if (ev.pointerType === 'mouse' && ev.button !== 0) return;
      var part = h.getAttribute('data-drag-part');
      var sl = slide(); if (!sl) return;
      var d = resolved(sl);
      var scale = ui.scale || 1;
      var y0 = ev.clientY;
      var startVal = part === 'image' ? d.imageOffsetY : d[offsetKey(part)];
      var boxH = part === 'image' ? h.getBoundingClientRect().height / scale : 0;
      var curVal = startVal;
      var img = part === 'image' ? h.querySelector('img') : null;
      if (part === 'image' && !img) return;
      ev.preventDefault();
      try { h.setPointerCapture(ev.pointerId); } catch (e) { /* ok */ }
      h.classList.add('is-dragging');
      function move(e) {
        var dy = e.clientY - y0;
        if (part === 'image') {
          curVal = imageOffsetFromDrag(startVal, dy / scale, boxH);
          img.style.objectPosition = 'center ' + curVal + '%';
        } else {
          curVal = offsetFromDrag(startVal, dy, scale);
          liveOffset(part, h, curVal);
        }
      }
      function up() {
        h.removeEventListener('pointermove', move);
        h.removeEventListener('pointerup', up);
        h.removeEventListener('pointercancel', up);
        h.classList.remove('is-dragging');
        try { h.releasePointerCapture(ev.pointerId); } catch (e) { /* ok */ }
        if (curVal === startVal) return;
        if (part === 'image') {
          var sid = st.selectedSlideId, v = curVal;
          commit(function (dd) { return setDesignValue(dd, sid, 'imageOffsetY', v); }, { noStage: true, source: 'stage' });
        } else {
          setOffset(part, curVal, null);
        }
      }
      h.addEventListener('pointermove', move);
      h.addEventListener('pointerup', up);
      h.addEventListener('pointercancel', up);
    }

    function onStageKeyDown(ev) {
      var h = ev.target.closest && ev.target.closest('button[data-drag-part]');
      if (!h) return;
      var part = h.getAttribute('data-drag-part');
      var key = offsetKey(part);
      if (!key) return;
      var cv = resolved(slide())[key];
      var nv = offsetFromKey(cv, ev.key, ev.shiftKey);
      if (nv === null) return;
      ev.preventDefault();
      liveOffset(part, h, nv);
      setOffset(part, nv, 'off:' + st.selectedSlideId + ':' + key);
    }

    function onZoom(v) {
      if (!(v > 0)) return;
      var sid = st.selectedSlideId;
      var img = ui.canvasHost.querySelector('[data-drag-part="image"] img');
      if (img) img.style.transform = 'scale(' + v + ')';
      commit(function (d) { return setDesignValue(d, sid, 'imageZoom', clamp(v, 0.5, 4)); },
        { coalesceKey: 'zoom:' + sid, noStage: true, source: 'stage' });
    }
    function onStageWheel(ev) {
      if (st.selectedPart !== 'image') return;
      if (!ev.target.closest('[data-drag-part="image"]')) return;
      ev.preventDefault();
      var v = zoomFromWheel(resolved(slide()).imageZoom, ev.deltaY);
      ui.zoom.value = String(v);
      onZoom(v);
    }

    function changeSpacing(delta) {
      var sl = slide(); if (!sl) return;
      var v = clamp(resolved(sl).spacing + delta, 0, 200), sid = sl.id;
      commit(function (d) { return setDesignValue(d, sid, 'spacing', v); },
        { coalesceKey: 'spacing:' + sid, source: 'stage' });
    }

    /* ---------------------------- slides: adicionar / excluir ---------------------------- */
    function addSlide() {
      if (st.doc.slides.length >= MAX_SLIDES) { toast('O limite é de ' + MAX_SLIDES + ' slides por carrossel.', 'error'); return; }
      var after = st.selectedSlideId, ns = makeSlide();
      var ok = commit(function (d) { return opInsertSlideAfter(d, after, ns); }, { noStage: true });
      if (!ok) return;
      st.selectedSlideId = ns.id;
      st.selectedPart = 'title';
      renderStage({ focusStage: true }); renderList(); refreshStagebar(); syncPanel();
      announce('Slide ' + (sIndex() + 1) + ' adicionado');
      emit('select', { slideId: ns.id });
    }
    async function deleteSlide() {
      var i = sIndex();
      if (st.doc.slides.length <= 1) return;
      var sl = slide();
      var yes = await askConfirm({
        title: 'Excluir slide', danger: true, confirmText: 'Excluir',
        message: 'Excluir o slide ' + (i + 1) + (sl && sl.title ? ' (“' + firstLine(sl.title).slice(0, 60) + '”)' : '') + '? Dá para desfazer logo depois.'
      });
      if (!yes) return;
      var id = st.selectedSlideId;
      var ok = commit(function (d) { return opDeleteSlide(d, id); }, { noStage: true });
      if (!ok) return;
      st.selectedSlideId = selectionAfterDelete(st.doc.slides, i);
      st.selectedPart = null;
      renderStage(); renderList(); refreshStagebar(); syncPanel();
      announce('Slide excluído');
      emit('select', { slideId: st.selectedSlideId });
    }

    /* ---------------------------- menus ---------------------------- */
    function closeMenu() {
      if (!ui.menu) return;
      var m = ui.menu; ui.menu = null;
      m.el.remove();
      m.btn.setAttribute('aria-expanded', 'false');
      document.removeEventListener('pointerdown', m.outside, true);
      if (m.returnFocus) { try { m.btn.focus(); } catch (e) { /* ok */ } }
    }
    function openMenu(btn, itemsFn, dir) {
      if (ui.menu && ui.menu.btn === btn) { closeMenu(); return; }
      closeMenu();
      var items = itemsFn();
      var menu = el('div', { class: 'car-ed-menu is-' + dir, role: 'menu', 'aria-label': btn.getAttribute('aria-label') || btn.textContent });
      var focusables = [];
      items.forEach(function (it) {
        if (it.heading) { menu.appendChild(el('div', { class: 'car-ed-menu-h', role: 'presentation', text: it.heading })); return; }
        var b = el('button', {
          type: 'button', class: 'car-ed-menuitem' + (it.danger ? ' is-danger' : ''), tabindex: '-1',
          role: it.radio ? 'menuitemradio' : 'menuitem',
          'aria-checked': it.radio ? String(!!it.checked) : null,
          'aria-disabled': it.disabled ? 'true' : null,
          text: it.label
        });
        if (it.checked) b.classList.add('is-checked');
        b.addEventListener('click', function () {
          if (it.disabled) return;
          closeMenu();
          it.onSelect();
        });
        menu.appendChild(b); focusables.push(b);
      });
      var wrap = btn.parentElement;
      wrap.appendChild(menu);
      btn.setAttribute('aria-expanded', 'true');
      var outside = function (e) { if (!menu.contains(e.target) && e.target !== btn && !btn.contains(e.target)) { ui.menu.returnFocus = false; closeMenu(); } };
      document.addEventListener('pointerdown', outside, true);
      ui.menu = { el: menu, btn: btn, outside: outside, returnFocus: true };
      menu.addEventListener('keydown', function (e) {
        var i = focusables.indexOf(document.activeElement);
        if (e.key === 'ArrowDown') { e.preventDefault(); focusables[(i + 1) % focusables.length].focus(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); focusables[(i - 1 + focusables.length) % focusables.length].focus(); }
        else if (e.key === 'Home') { e.preventDefault(); focusables[0].focus(); }
        else if (e.key === 'End') { e.preventDefault(); focusables[focusables.length - 1].focus(); }
        else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); }
        else if (e.key === 'Tab') { ui.menu.returnFocus = false; closeMenu(); }
      });
      if (focusables.length) focusables[0].focus();
    }
    function downloadMenuItems() {
      var items = [
        { heading: 'Tipo de arquivo' },
        { label: 'JPG (menor)', radio: true, checked: exportFmt === 'jpg', onSelect: function () { exportFmt = 'jpg'; toast('Download em JPG'); } },
        { label: 'PNG (sem perda)', radio: true, checked: exportFmt === 'png', onSelect: function () { exportFmt = 'png'; toast('Download em PNG'); } },
        { heading: 'Baixar' },
        { label: 'Só o slide atual', onSelect: function () { doExport({ slideId: st.selectedSlideId }); } }
      ];
      var others = Object.keys(cfg.formats || {}).filter(function (k) { return k !== st.doc.format; });
      if (others.length) {
        items.push({ heading: 'Tudo em outro formato' });
        others.forEach(function (k) {
          items.push({ label: (cfg.formats[k].label || k), onSelect: function () { doExport({ ratio: k }); } });
        });
      }
      return items;
    }
    function stageMenuItems() {
      var sl = slide();
      return [
        { label: 'Editar o título', onSelect: function () { selectPart('title', { focusStage: true }); } },
        { label: 'Mover o autor', onSelect: function () { selectPart('author', { focusStage: true }); } },
        { label: 'Zerar as posições deste slide', onSelect: function () { resetPositions(); } },
        { label: 'Duplicar slide', disabled: st.doc.slides.length >= MAX_SLIDES, onSelect: function () { duplicateSlide(); } }
      ].filter(function () { return !!sl; });
    }
    function resetPositions() {
      var sid = st.selectedSlideId;
      commit(function (d) {
        var s = findSlide(d, sid); if (!s) return false;
        s.design = s.design || {};
        ['titleOffsetY', 'bodyOffsetY', 'authorOffsetY'].forEach(function (k) { s.design[k] = 0; });
        s.design.imageOffsetY = null; s.design.imageZoom = null;
      }, { source: 'stage' });
    }
    function duplicateSlide() {
      var id = st.selectedSlideId, nid = newSlideId();
      var ok = commit(function (d) { return opDuplicateSlide(d, id, nid); }, { noStage: true });
      if (!ok) return;
      st.selectedSlideId = nid; st.selectedPart = null;
      renderStage(); renderList(); refreshStagebar(); syncPanel();
      announce('Slide duplicado');
    }

    /* ---------------------------- exportação ---------------------------- */
    async function doExport(o) {
      if (!renderOk()) {
        toast((cfg.render && cfg.render.reason) || 'A exportação de imagens não está disponível.', 'error');
        return;
      }
      if (ui.exporting) return;
      ui.exporting = true;
      var label = ui.zipBtn.querySelector('.car-ed-zip-text');
      ui.zipBtn.setAttribute('aria-busy', 'true');
      var old = label.textContent; label.textContent = 'Exportando…';
      try {
        var ok = await flush();
        if (!ok) { toast('Salve as alterações antes de exportar (há um erro de salvamento).', 'error'); return; }
        var qs = '?fmt=' + exportFmt + (o.ratio ? '&format=' + encodeURIComponent(o.ratio) : '') +
          (o.slideId ? '&slide=' + encodeURIComponent(o.slideId) : '');
        var res = await carApi('/' + encodeURIComponent(cid) + '/export' + qs, { raw: true });
        var blob = await res.blob();
        var fallback = (o.slideId ? 'slide' : 'carrossel') + (o.slideId ? '.' + exportFmt : '.zip');
        var name = parseFilename(res.headers.get('content-disposition'), fallback);
        var url = URL.createObjectURL(blob);
        var a = el('a', { href: url, download: name, class: 'car-sr-only' });
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
        toast('Download iniciado: ' + name, 'success');
        announce('Download iniciado: ' + name);
      } catch (e) {
        toast('Não consegui exportar: ' + ((e && e.message) || 'erro desconhecido'), 'error');
      } finally {
        ui.exporting = false;
        ui.zipBtn.removeAttribute('aria-busy');
        label.textContent = old;
      }
    }

    /* ---------------------------- painel direito ---------------------------- */
    function mountPanel() {
      var P = window.CarEditorPanels;
      if (P && typeof P.mount === 'function') {
        try {
          panelHandle = P.mount(ui.panel, api) || null;
          ui.ownPanel = false;
          refreshChrome();
          return;
        } catch (e) { console.error('CarEditorPanels.mount', e); ui.panel.replaceChildren(); }
      }
      ui.ownPanel = true;
      buildOwnPanel();
      syncPanel();
    }

    var pf = {};   // campos do painel próprio
    function buildOwnPanel() {
      var kindLabels = (cfg.labels && cfg.labels.kinds) || {};
      var tabId = 'car-ed-tab-content', panelId = 'car-ed-tabpanel-content';
      var tabs = el('div', { class: 'car-ptabs', role: 'tablist', 'aria-label': 'Painel do slide' }, [
        el('button', { type: 'button', class: 'car-ptab', role: 'tab', id: tabId, 'aria-selected': 'true', 'aria-controls': panelId, text: 'Conteúdo' })
      ]);
      function field(label, input, hint) {
        var id = 'car-ed-f-' + Math.random().toString(36).slice(2, 8);
        input.id = id;
        return el('div', { class: 'car-field' }, [el('label', { class: 'car-label', for: id, text: label }), input,
          hint ? el('span', { class: 'car-help', text: hint }) : null]);
      }
      pf.kind = el('select', { class: 'car-select' });
      (cfg.kinds || []).forEach(function (k) { pf.kind.appendChild(el('option', { value: k, text: kindLabels[k] || k })); });
      pf.title = el('textarea', { class: 'car-textarea car-ed-ta-sm', rows: '3', maxlength: String(LIMITS.title) });
      pf.body = el('textarea', { class: 'car-textarea', rows: '5', maxlength: String(LIMITS.body) });
      pf.highlight = el('input', { type: 'text', class: 'car-input', maxlength: String(LIMITS.highlight), autocomplete: 'off' });
      pf.prompt = el('textarea', { class: 'car-textarea car-ed-ta-sm', rows: '3', maxlength: String(LIMITS.image_prompt) });
      function bindText(input, key) {
        on(input, 'input', function () {
          var v = input.value, sid = st.selectedSlideId;
          commit(function (d) { var s = findSlide(d, sid); if (!s) return false; s[key] = v; },
            { coalesceKey: 'panel:' + sid + ':' + key, source: 'panel' });
        });
      }
      on(pf.kind, 'change', function () {
        var v = pf.kind.value, sid = st.selectedSlideId;
        commit(function (d) { var s = findSlide(d, sid); if (!s) return false; s.kind = v; }, { source: 'panel' });
      });
      bindText(pf.title, 'title'); bindText(pf.body, 'body'); bindText(pf.highlight, 'highlight'); bindText(pf.prompt, 'image_prompt');

      // imagem
      pf.imgPreview = el('div', { class: 'car-ed-imgprev', 'aria-hidden': 'true' });
      pf.imgName = el('span', { class: 'car-help' });
      pf.fileInput = el('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp,image/gif', class: 'car-sr-only', tabindex: '-1',
        'aria-label': 'Escolher arquivo de imagem' });
      on(pf.fileInput, 'change', function () { if (pf.fileInput.files && pf.fileInput.files[0]) uploadImage(pf.fileInput.files[0]); pf.fileInput.value = ''; });
      pf.galBtn = el('button', { type: 'button', class: 'car-btn', 'aria-expanded': 'false', 'aria-controls': 'car-ed-gallery', text: 'Escolher imagem',
        onclick: function () { toggleGallery(); } });
      pf.upBtn = el('button', { type: 'button', class: 'car-btn', text: 'Enviar imagem', onclick: function () { pf.fileInput.click(); } });
      pf.rmBtn = el('button', { type: 'button', class: 'car-btn car-btn-ghost', text: 'Remover', onclick: function () { setImage(null); } });
      pf.gallery = el('div', { class: 'car-ed-gallery', id: 'car-ed-gallery', hidden: true });
      pf.noImgHint = el('p', { class: 'car-hint', hidden: true, text: 'O estilo ou o formato de foto deste slide é “só texto”: a imagem fica salva, mas não aparece.' });

      var content = el('div', { class: 'car-ppanel', role: 'tabpanel', id: panelId, 'aria-labelledby': tabId }, [
        field('Tipo do slide', pf.kind),
        field('Título', pf.title, 'Também dá para clicar no título do slide e digitar direto.'),
        field('Texto complementar', pf.body),
        field('Palavra em destaque', pf.highlight, 'Aparece na cor de destaque. Precisa estar no título.'),
        field('Imagem sugerida', pf.prompt, 'Descrição usada para gerar ou buscar a foto.'),
        el('div', { class: 'car-field' }, [
          el('span', { class: 'car-label', text: 'Imagem do slide' }), pf.imgPreview, pf.imgName,
          el('div', { class: 'car-row car-ed-imgbtns' }, [pf.galBtn, pf.upBtn, pf.rmBtn]), pf.fileInput, pf.noImgHint, pf.gallery
        ])
      ]);
      ui.panel.replaceChildren(tabs, content);
    }

    function syncPanel() {
      if (!ui.ownPanel || !pf.kind) return;
      var sl = slide();
      var active = document.activeElement;
      function put(input, v) { if (input !== active) input.value = v == null ? '' : v; }
      var none = !sl;
      [pf.kind, pf.title, pf.body, pf.highlight, pf.prompt, pf.galBtn, pf.upBtn, pf.rmBtn].forEach(function (c) { c.disabled = none; });
      if (!sl) return;
      put(pf.kind, sl.kind); put(pf.title, sl.title); put(pf.body, sl.body); put(pf.highlight, sl.highlight); put(pf.prompt, sl.image_prompt);
      pf.rmBtn.disabled = !sl.image;
      pf.imgName.textContent = sl.image ? 'Arquivo: ' + sl.image : 'Este slide ainda não tem imagem.';
      pf.imgPreview.replaceChildren();
      if (sl.image) pf.imgPreview.appendChild(el('img', { src: assetUrl(sl.image), alt: '', loading: 'lazy' }));
      pf.noImgHint.hidden = !(resolved(sl).imageMode === 'none' && sl.image);
      if (!pf.gallery.hidden) markGallery();
    }

    function setImage(name) {
      var sid = st.selectedSlideId;
      commit(function (d) { var s = findSlide(d, sid); if (!s) return false; s.image = name; }, { source: 'panel' });
    }

    async function loadAssets() {
      var list = await carApi('/' + encodeURIComponent(cid) + '/assets');
      return (list || []).filter(function (a) { return a.kind !== 'avatar'; });
    }
    async function toggleGallery(forceOpen) {
      var open = forceOpen === true ? true : pf.gallery.hidden;
      pf.galBtn.setAttribute('aria-expanded', String(open));
      pf.gallery.hidden = !open;
      if (!open) return;
      pf.gallery.replaceChildren(el('div', { class: 'car-loading', role: 'status', text: 'Carregando imagens…' }));
      try {
        var list = await loadAssets();
        if (!list.length) {
          pf.gallery.replaceChildren(el('p', { class: 'car-empty', text: 'Este carrossel ainda não tem imagens. Use “Enviar imagem”.' }));
          return;
        }
        var grid = el('ul', { class: 'car-ed-gal-grid', 'aria-label': 'Imagens do carrossel' });
        list.forEach(function (a) {
          var b = el('button', { type: 'button', class: 'car-ed-gal-item', 'data-asset': a.name, 'aria-pressed': 'false',
            'aria-label': 'Usar a imagem ' + a.name, onclick: function () { setImage(a.name); } }, [
            el('img', { src: assetUrl(a.name), alt: '', loading: 'lazy' })
          ]);
          grid.appendChild(el('li', null, [b]));
        });
        pf.gallery.replaceChildren(grid);
        markGallery();
      } catch (e) {
        pf.gallery.replaceChildren(el('p', { class: 'car-error', role: 'alert', text: 'Não consegui listar as imagens: ' + e.message }));
      }
    }
    function markGallery() {
      var sl = slide();
      pf.gallery.querySelectorAll('[data-asset]').forEach(function (b) {
        var on_ = !!sl && b.getAttribute('data-asset') === sl.image;
        b.setAttribute('aria-pressed', String(on_));
        b.classList.toggle('is-active', on_);
      });
    }
    async function uploadImage(file) {
      pf.upBtn.disabled = true;
      var old = pf.upBtn.textContent; pf.upBtn.textContent = 'Enviando…';
      try {
        var fd = new FormData();
        fd.append('file', file); fd.append('kind', 'upload');
        var res = await carApi('/' + encodeURIComponent(cid) + '/assets', { method: 'POST', form: fd });
        setImage(res.name);
        toast('Imagem enviada.', 'success');
        if (!pf.gallery.hidden) toggleGallery(true);
      } catch (e) {
        toast('Não consegui enviar a imagem: ' + e.message, 'error');
      } finally {
        pf.upBtn.disabled = false; pf.upBtn.textContent = old;
      }
    }

    /* ---------------------------- saída ---------------------------- */
    this.canLeave = async function () {
      if (!st) return true;
      if (st.dirty || st.saving) {
        var ok = await flush();
        if (!ok || st.dirty) {
          var leave = await askConfirm({
            title: 'Sair sem salvar?', danger: true, confirmText: 'Sair sem salvar', cancelText: 'Ficar aqui',
            message: 'Há alterações que ainda não foram salvas e podem se perder.'
          });
          return !!leave;
        }
      }
      return true;
    };

    this.destroy = function () {
      destroyed = true;
      closeMenu();
      clearTimeout(ui.saveTimer); clearTimeout(listTimer);
      if (ui.pollTimer) clearInterval(ui.pollTimer);
      if (ui.ro) ui.ro.disconnect();
      listeners.forEach(function (l) { l[0].removeEventListener(l[1], l[2], l[3]); });
      listeners = [];
      try {
        if (panelHandle && typeof panelHandle.unmount === 'function') panelHandle.unmount();
        else if (window.CarEditorPanels && typeof window.CarEditorPanels.unmount === 'function' && !ui.ownPanel) window.CarEditorPanels.unmount();
      } catch (e) { console.error('painel unmount', e); }
      subs = [];
    };
  }

  if (window.CarCore) window.CarCore.register('editor', { mount: mount, unmount: unmount, canLeave: canLeave });
  window.CarEditor = { pure: pure, current: function () { return cur; } };
})(typeof window !== 'undefined' ? window : undefined);
