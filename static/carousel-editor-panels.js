/*
 * carousel-editor-panels.js — EDITOR, parte 2 (E5).
 * Painel direito completo (Conteúdo / Design / IA / Legenda), score do carrossel e a
 * vista compartilhada (#car-share-root).
 *
 * Duas camadas:
 *   1) funções PURAS (mutadores de design, aplicar rewrite/translate/optimize/capa no documento,
 *      hashtags, rótulos, notas) — saem por module.exports para os testes em Node;
 *   2) a tela (DOM): CarEditorPanels.mount(panelRoot, api) assume o painel INTEIRO do editor
 *      (api = o objeto que carousel-editor.js entrega) e CarCore.register('share', ...).
 *
 * SEGURANÇA: texto de usuário só por textContent/value, nunca innerHTML.
 * Regras: docs/CARROSSEL-PLANO.md §2.3, §5.4, §5.5, §5.6 e AUDITORIA-UI-UX.md.
 */
(function (root) {
  'use strict';

  /* ================================================================== */
  /* 1. Funções puras                                                   */
  /* ================================================================== */

  var LIMITS = { title: 300, body: 2000, highlight: 300, image_prompt: 1000, doc_title: 200, caption: 5000 };
  var MAX_HASHTAGS = 5;
  var MAX_INSTRUCTION = 500;
  var IG_CAPTION_LIMIT = 2200;
  var MAX_SLIDES = 20;
  var MAX_AVATAR_BYTES = 25 * 1024 * 1024;

  // ── rótulos (PT-BR) ────────────────────────────────────────────────
  var IMAGE_MODE_LABELS = {
    half: 'Foto em cima', bottom: 'Foto embaixo', square: 'Quadrado',
    card: 'Cartão', full: 'Tela cheia', none: 'Sem foto'
  };
  var IMAGE_MODE_ORDER = ['half', 'bottom', 'square', 'card', 'full', 'none'];
  // imagem em TODOS os slides: três escolhas simples
  var GLOBAL_IMAGE_MODES = [['half', 'No topo'], ['full', 'Tela cheia'], ['none', 'Só texto']];
  var ALIGN_LABELS = [['left', 'Esquerda'], ['center', 'Centro'], ['right', 'Direita'], ['justify', 'Justificar']];
  var COLLAB_MODE_LABELS = [
    ['two_names', 'Dois nomes (Ana & Bia)'],
    ['two_handles', 'Dois @ (@ana & @bia)'],
    ['handle', 'Só os @, sem nomes'],
    ['avatar', 'Só as duas fotos']
  ];
  var COLLAB_SCOPE_LABELS = [['all', 'Em todos os slides'], ['first_last', 'No primeiro e no último'], ['last', 'Só no último']];
  var TONE_LABELS = {
    viral: 'Viral', emocional: 'Emocional', educativo: 'Educativo', autoridade: 'Autoridade',
    curioso: 'Curioso', direto: 'Direto', simples: 'Simples', persuasivo: 'Persuasivo'
  };
  var TONE_ORDER = ['viral', 'emocional', 'educativo', 'autoridade', 'curioso', 'direto', 'simples', 'persuasivo'];
  var QUICK_ACTIONS = [
    { action: 'regenerar', label: 'Regenerar slide', hint: 'Escreve este slide do zero' },
    { action: 'melhorar', label: 'Melhorar copy', hint: 'Deixa o texto mais claro e forte' },
    { action: 'gancho', label: 'Criar outro gancho', hint: 'Nova primeira frase' },
    { action: 'encurtar', label: 'Encurtar texto', hint: 'Diz o mesmo com menos palavras' },
    { action: 'viral', label: 'Deixar mais viral', hint: 'Mais impacto e curiosidade' }
  ];
  var ACTION_DONE = {
    regenerar: 'Slide regenerado.', melhorar: 'Copy melhorada.', gancho: 'Novo gancho aplicado.',
    encurtar: 'Texto encurtado.', viral: 'Slide mais viral.', tom: 'Tom aplicado.', livre: 'Instrução aplicada.'
  };
  var CAPTION_TONES = [['curta', 'Curta'], ['historia', 'História'], ['direta', 'Direta']];
  var SCORE_KEYS = [['gancho', 'Gancho'], ['clareza', 'Clareza'], ['curiosidade', 'Curiosidade'], ['valor', 'Valor'], ['cta', 'CTA']];
  // `name` é o que a IA recebe em /ai/translate; `code` é o que fica em doc.language (até 20 caracteres)
  var LANGUAGES = [
    { code: 'pt-BR', label: 'Português (Brasil)', name: 'português do Brasil' },
    { code: 'en', label: 'Inglês', name: 'inglês' },
    { code: 'es', label: 'Espanhol', name: 'espanhol' },
    { code: 'fr', label: 'Francês', name: 'francês' },
    { code: 'it', label: 'Italiano', name: 'italiano' },
    { code: 'de', label: 'Alemão', name: 'alemão' }
  ];

  // Controles deslizantes do Design: faixas iguais às do schema do servidor (carousel/schema.py).
  var SLIDERS = [
    { key: 'titleSize', label: 'Tamanho do título', min: 20, max: 240, step: 2, unit: 'px' },
    { key: 'bodySize', label: 'Tamanho do texto', min: 12, max: 120, step: 1, unit: 'px' },
    { key: 'spacing', label: 'Espaçamento entre os blocos', min: 0, max: 200, step: 2, unit: 'px' },
    { key: 'titleWidth', label: 'Largura do título', min: 0.4, max: 1.15, step: 0.05, pct: true },
    { key: 'bodyWidth', label: 'Largura do texto', min: 0.4, max: 1.15, step: 0.05, pct: true },
    { key: 'imageHeight', label: 'Altura da foto', min: 0.4, max: 2, step: 0.05, pct: true },
    { key: 'imageZoom', label: 'Zoom da foto', min: 0.5, max: 4, step: 0.05, unit: '×', dec: 2 },
    { key: 'imageOffsetY', label: 'Posição vertical da foto', min: 0, max: 100, step: 1, unit: '%' }
  ];
  var SLIDER_BY_KEY = {};
  SLIDERS.forEach(function (s) { SLIDER_BY_KEY[s.key] = s; });
  var COLOR_KEYS = [['bg', 'Cor do fundo'], ['fg', 'Cor do texto'], ['accent', 'Cor de destaque']];

  function clone(v) {
    if (v === undefined) return v;
    if (typeof structuredClone === 'function') return structuredClone(v);
    return JSON.parse(JSON.stringify(v));
  }
  function clamp(v, min, max) { return Math.max(min, Math.min(max, v)); }
  function cut(s, n) { s = String(s == null ? '' : s); return s.length > n ? s.slice(0, n) : s; }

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
  function ensureDesign(s) {
    if (!s.design || typeof s.design !== 'object' || Array.isArray(s.design)) s.design = {};
    return s.design;
  }

  // ── design ──────────────────────────────────────────────────────────
  function normHex(c) {
    var m = /^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.exec(String(c == null ? '' : c).trim());
    if (!m) return null;
    var h = m[1].toLowerCase();
    if (h.length === 3) h = h.charAt(0) + h.charAt(0) + h.charAt(1) + h.charAt(1) + h.charAt(2) + h.charAt(2);
    return '#' + h;
  }

  function roundTo(v, dec) { var f = Math.pow(10, dec); return Math.round(v * f) / f; }

  // Limita ao intervalo do schema (e arredonda ao passo): o PUT nunca volta 422 por causa de um slider.
  function clampDesignValue(key, v) {
    var sp = SLIDER_BY_KEY[key];
    v = Number(v);
    if (!sp || !isFinite(v)) return null;
    v = clamp(v, sp.min, sp.max);
    return (sp.step < 1) ? roundTo(v, 2) : Math.round(v);
  }

  function sliderValueText(spec, v) {
    if (v == null || !isFinite(Number(v))) return '';
    v = Number(v);
    if (spec.pct) return Math.round(v * 100) + '%';
    var n = spec.dec ? String(roundTo(v, spec.dec)).replace('.', ',') : String(Math.round(v));
    return n + (spec.unit || '');
  }
  function sliderLabel(spec, v) {
    var t = sliderValueText(spec, v);
    return spec.label + (t ? ' (' + t + ')' : '');
  }

  // key === null/undefined no valor = volta a herdar do estilo (apaga a chave).
  function setDesignKey(doc, sid, key, value) {
    var s = findSlide(doc, sid);
    if (!s) return false;
    var d = ensureDesign(s);
    if (value === null || value === undefined) delete d[key];
    else d[key] = value;
    return true;
  }
  function setColor(doc, sid, key, hex) {
    var h = normHex(hex);
    if (!h) return false;
    return setDesignKey(doc, sid, key, h);
  }
  function resetDesign(doc, sid) {
    var s = findSlide(doc, sid);
    if (!s) return false;
    s.design = {};
    return true;
  }
  // Modo de foto em TODOS os slides, num passo só.
  function setImageModeAll(doc, mode) {
    if (IMAGE_MODE_ORDER.indexOf(mode) < 0) return false;
    (doc.slides || []).forEach(function (s) { ensureDesign(s).imageMode = mode; });
    return true;
  }
  // 'half'/'full'/'none' se TODOS resolvem para o mesmo modo; senão null (nenhum botão marcado).
  function commonImageMode(modes) {
    if (!modes || !modes.length) return null;
    return modes.every(function (m) { return m === modes[0]; }) ? modes[0] : null;
  }

  // ── conta / colaboração ────────────────────────────────────────────
  function normHandle(s) { return String(s == null ? '' : s).replace(/\s+/g, '').replace(/^@+/, '').slice(0, 60); }
  function setIdentity(doc, patch) {
    var cur = (doc.identity && typeof doc.identity === 'object') ? doc.identity : {};
    doc.identity = Object.assign({ name: '', handle: '', avatar: null }, cur, patch);
    return true;
  }
  function setCollab(doc, patch) {
    var cur = (doc.collab && typeof doc.collab === 'object') ? doc.collab : {};
    doc.collab = Object.assign({ enabled: false, name: '', handle: '', avatar: null, mode: 'two_names', scope: 'all' }, cur, patch);
    return true;
  }

  // ── ordem / cópia do slide ──────────────────────────────────────────
  function newSlideId() {
    var s = '';
    for (var i = 0; i < 8; i++) s += Math.floor(Math.random() * 16).toString(16);
    return s;
  }
  // dir: -1 sobe, +1 desce. false nas pontas.
  function opMoveSlide(doc, id, dir) {
    var list = doc.slides || [];
    var i = slideIndex(doc, id), j = i + dir;
    if (i < 0 || j < 0 || j >= list.length) return false;
    var tmp = list[i]; list[i] = list[j]; list[j] = tmp;
    return true;
  }
  function opDuplicate(doc, id, newId) {
    if ((doc.slides || []).length >= MAX_SLIDES) return false;
    var i = slideIndex(doc, id);
    if (i < 0) return false;
    var c = clone(doc.slides[i]);
    c.id = newId || newSlideId();
    doc.slides.splice(i + 1, 0, c);
    return true;
  }

  // ── resultado da IA aplicado ao documento (cada um vira UM passo de desfazer) ──
  function validHighlight(title, hl) {
    var h = String(hl == null ? '' : hl).trim();
    return h && String(title || '').toLowerCase().indexOf(h.toLowerCase()) >= 0 ? h : '';
  }
  function applyEditFields(s, r) {
    if (typeof r.title === 'string') s.title = cut(r.title, LIMITS.title);
    if (typeof r.body === 'string') s.body = cut(r.body, LIMITS.body);
    s.highlight = validHighlight(s.title, r.highlight);
  }
  function applyRewrite(doc, sid, res) {
    var s = findSlide(doc, sid);
    if (!s || !res || typeof res !== 'object') return false;
    applyEditFields(s, res);
    return true;
  }
  // true se `items` traz TODOS os slides do documento (mesmos ids, qualquer ordem)
  function coversAll(doc, items) {
    var list = doc.slides || [];
    if (!Array.isArray(items) || items.length !== list.length) return false;
    var ids = {};
    items.forEach(function (it) { if (it && it.id != null) ids[String(it.id)] = true; });
    return list.every(function (s) { return ids[s.id]; });
  }
  function applySlideList(doc, items) {
    var byId = {};
    items.forEach(function (it) { byId[String(it.id)] = it; });
    (doc.slides || []).forEach(function (s) { var r = byId[s.id]; if (r) applyEditFields(s, r); });
  }
  function applyTranslate(doc, res, code) {
    if (!res || !coversAll(doc, res.slides)) return false;
    applySlideList(doc, res.slides);
    if (typeof res.title === 'string' && res.title.trim()) doc.title = cut(res.title.trim(), LIMITS.doc_title);
    if (code) doc.language = cut(code, 20);
    return true;
  }
  // otimizar mantém os ids: nada de adicionar/remover/reordenar slides
  function applyOptimize(doc, res) {
    if (!res || !coversAll(doc, res.slides)) return false;
    applySlideList(doc, res.slides);
    return true;
  }
  function applyCover(doc, cover) {
    var s = (doc.slides || [])[0];
    if (!s || !cover || typeof cover !== 'object') return false;
    applyEditFields(s, cover);
    return true;
  }
  // Corpo do POST ai/rewrite. Lança Error com mensagem em PT se o pedido é inválido.
  function buildRewriteBody(sid, action, tone, instruction) {
    if (!sid) throw new Error('Selecione um slide.');
    var body = { slide_id: sid, action: action };
    if (action === 'tom') {
      if (TONE_ORDER.indexOf(tone) < 0) throw new Error('Tom inválido.');
      body.tone = tone;
    } else if (action === 'livre') {
      var t = String(instruction == null ? '' : instruction).trim();
      if (!t) throw new Error('Escreva a instrução para a IA.');
      if (t.length > MAX_INSTRUCTION) throw new Error('A instrução passa de ' + MAX_INSTRUCTION + ' caracteres.');
      body.instruction = t;
    }
    return body;
  }
  // Mensagem do servidor, exata, mais uma dica quando ajuda (503 sem chave, 429).
  function aiErrorMessage(err) {
    var m = (err && err.message) || 'Erro desconhecido.';
    var st = err && err.status;
    if (st === 503) return m + ' Enquanto isso, dá para editar o texto direto no slide.';
    if (st === 429) return m + ' Aguarde um instante e tente de novo.';
    return m;
  }
  function isNeedHandleError(err) {
    return !!err && err.status === 422 && /@|instagram/i.test(err.message || '');
  }

  // ── legenda / hashtags ──────────────────────────────────────────────
  // Mesma regra do servidor (editor_ops.normalize_hashtags): minúsculas, sem acento, sem '#',
  // só [a-z0-9_], sem repetidas, até `limit`.
  function normalizeHashtag(t) {
    var s = String(t == null ? '' : t);
    if (typeof s.normalize === 'function') s = s.normalize('NFKD');
    return s.replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9_]/g, '');
  }
  function normalizeHashtags(tags, limit) {
    limit = limit == null ? MAX_HASHTAGS : limit;
    var seen = {}, out = [];
    (tags || []).forEach(function (t) {
      if (out.length >= limit) return;
      var s = normalizeHashtag(t);
      if (s && !seen[s]) { seen[s] = true; out.push(s); }
    });
    return out;
  }
  // Acrescenta uma ou várias hashtags (separadas por espaço/vírgula). reason: 'vazia' | 'repetida' | 'limite'.
  function addHashtags(list, raw) {
    var cur = normalizeHashtags(list, MAX_HASHTAGS);
    var parts = String(raw == null ? '' : raw).split(/[\s,;]+/).map(normalizeHashtag).filter(Boolean);
    if (!parts.length) return { list: cur, added: 0, reason: 'vazia' };
    var added = 0, reason = null;
    parts.forEach(function (p) {
      if (cur.indexOf(p) >= 0) { reason = reason || 'repetida'; return; }
      if (cur.length >= MAX_HASHTAGS) { reason = 'limite'; return; }
      cur.push(p); added++;
    });
    return { list: cur, added: added, reason: added ? null : reason };
  }
  function removeHashtag(list, tag) {
    return (list || []).filter(function (t) { return t !== tag; });
  }
  function applyCaption(doc, caption, hashtags) {
    doc.caption = cut(String(caption == null ? '' : caption).trim(), LIMITS.caption);
    doc.hashtags = normalizeHashtags(hashtags, MAX_HASHTAGS);
    return true;
  }
  function captionForCopy(caption, hashtags) {
    var tags = (hashtags || []).map(function (t) { return '#' + t; }).join(' ');
    return [String(caption || '').trim(), tags].filter(Boolean).join('\n\n');
  }
  function captionCountText(n) {
    n = n || 0;
    var s = String(n).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return s + ' de 2.200 caracteres' + (n > IG_CAPTION_LIMIT ? ' — passou do limite do Instagram' : '');
  }

  // ── score ───────────────────────────────────────────────────────────
  function scoreBars(score) {
    if (!score || typeof score !== 'object') return null;
    return SCORE_KEYS.map(function (k) {
      var v = Number(score[k[0]]);
      return { key: k[0], label: k[1], value: isFinite(v) ? clamp(Math.round(v), 0, 100) : 0 };
    });
  }
  function scoreAverage(score) {
    var bars = scoreBars(score);
    if (!bars) return null;
    return Math.round(bars.reduce(function (a, b) { return a + b.value; }, 0) / bars.length);
  }
  function scoreLevel(v) { return v >= 75 ? 'alto' : v >= 50 ? 'médio' : 'baixo'; }
  function scoreValueText(v) { return v + ' de 100 (' + scoreLevel(v) + ')'; }

  // ── outros ──────────────────────────────────────────────────────────
  function shareUrl(origin, token) { return token ? String(origin || '') + '/?carrossel=' + encodeURIComponent(token) : ''; }
  // Recortar de novo só faz sentido com vídeo (quadros do vídeo): image_source 'print' ou fonte 'video'.
  function hasVideoSource(doc) {
    if (!doc) return false;
    if (doc.image_source === 'print') return true;
    var kinds = doc.source && doc.source.kinds;
    return Array.isArray(kinds) && kinds.indexOf('video') >= 0;
  }
  function languageOptions(current) {
    var list = LANGUAGES.slice();
    if (current && !list.some(function (l) { return l.code === current; })) list.push({ code: current, label: 'Outro (' + current + ')', name: current });
    return list;
  }
  function languageByCode(code) {
    for (var i = 0; i < LANGUAGES.length; i++) if (LANGUAGES[i].code === code) return LANGUAGES[i];
    return null;
  }
  function initialOf(person) {
    var n = String((person && (person.name || person.handle)) || '').replace(/^@/, '').trim();
    return n ? n.charAt(0).toUpperCase() : '?';
  }

  var pure = {
    LIMITS: LIMITS, MAX_HASHTAGS: MAX_HASHTAGS, MAX_INSTRUCTION: MAX_INSTRUCTION, IG_CAPTION_LIMIT: IG_CAPTION_LIMIT,
    IMAGE_MODE_LABELS: IMAGE_MODE_LABELS, IMAGE_MODE_ORDER: IMAGE_MODE_ORDER, GLOBAL_IMAGE_MODES: GLOBAL_IMAGE_MODES,
    ALIGN_LABELS: ALIGN_LABELS, COLLAB_MODE_LABELS: COLLAB_MODE_LABELS, COLLAB_SCOPE_LABELS: COLLAB_SCOPE_LABELS,
    TONE_LABELS: TONE_LABELS, TONE_ORDER: TONE_ORDER, QUICK_ACTIONS: QUICK_ACTIONS, ACTION_DONE: ACTION_DONE,
    CAPTION_TONES: CAPTION_TONES, SCORE_KEYS: SCORE_KEYS, LANGUAGES: LANGUAGES, SLIDERS: SLIDERS, COLOR_KEYS: COLOR_KEYS,
    clone: clone, findSlide: findSlide, slideIndex: slideIndex, normHex: normHex,
    clampDesignValue: clampDesignValue, sliderValueText: sliderValueText, sliderLabel: sliderLabel,
    setDesignKey: setDesignKey, setColor: setColor, resetDesign: resetDesign, setImageModeAll: setImageModeAll,
    commonImageMode: commonImageMode, normHandle: normHandle, setIdentity: setIdentity, setCollab: setCollab,
    opMoveSlide: opMoveSlide, opDuplicate: opDuplicate,
    applyRewrite: applyRewrite, applyTranslate: applyTranslate, applyOptimize: applyOptimize, applyCover: applyCover,
    coversAll: coversAll, buildRewriteBody: buildRewriteBody, aiErrorMessage: aiErrorMessage, isNeedHandleError: isNeedHandleError,
    normalizeHashtag: normalizeHashtag, normalizeHashtags: normalizeHashtags, addHashtags: addHashtags,
    removeHashtag: removeHashtag, applyCaption: applyCaption, captionForCopy: captionForCopy, captionCountText: captionCountText,
    scoreBars: scoreBars, scoreAverage: scoreAverage, scoreLevel: scoreLevel, scoreValueText: scoreValueText,
    shareUrl: shareUrl, hasVideoSource: hasVideoSource, languageOptions: languageOptions, languageByCode: languageByCode,
    initialOf: initialOf
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = pure;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;   // Node: só a parte pura

  /* ================================================================== */
  /* 2. Tela                                                            */
  /* ================================================================== */

  var uidN = 0;
  function uid(p) { uidN += 1; return (p || 'car-pn') + '-' + uidN; }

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
  function setBusyLabel(btn, busy, textBusy) {
    var lbl = btn.querySelector('.car-pn-lbl');
    if (!lbl) return;
    if (busy) { lbl.setAttribute('data-orig', lbl.textContent); lbl.textContent = textBusy || 'Aguarde…'; }
    else if (lbl.hasAttribute('data-orig')) { lbl.textContent = lbl.getAttribute('data-orig'); lbl.removeAttribute('data-orig'); }
  }

  // Copiar: clipboard assíncrono e, sem permissão/HTTPS, o plano B com textarea + execCommand.
  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return true; }
    } catch (e) { /* cai no plano B */ }
    var ta = el('textarea', { class: 'car-sr-only', 'aria-hidden': 'true', tabindex: '-1', readonly: '' });
    ta.value = text;
    document.body.appendChild(ta);
    var ok = false;
    try { ta.select(); ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  function downloadBlob(blob, name) {
    var url = URL.createObjectURL(blob);
    var a = el('a', { href: url, download: name, class: 'car-sr-only' });
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
  }
  function parseFilename(cd, fallback) {
    var m = /filename\*=UTF-8''([^;]+)/i.exec(cd || '');
    if (m) { try { return decodeURIComponent(m[1]); } catch (e) { /* próximo */ } }
    m = /filename="?([^";]+)"?/i.exec(cd || '');
    return m ? m[1] : fallback;
  }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  var current = null;   // painel montado

  function mount(panelRoot, api) {
    if (current) { try { current.destroy(); } catch (e) { /* ok */ } current = null; }
    var inst = new Panels(panelRoot, api);
    current = inst;
    inst.start();
    return { unmount: function () { if (current === inst) current = null; inst.destroy(); } };
  }
  function unmount() { if (current) { var c = current; current = null; c.destroy(); } }

  var NO_KEY_MSG = 'A IA não está configurada. Adicione ANTHROPIC_API_KEY ao arquivo .env na pasta do app e reinicie.';
  var NO_GAMMA_MSG = 'Gerar imagem com IA exige a chave da Gamma. Adicione GAMMA_API_KEY ao arquivo .env na pasta do app e reinicie.';
  var TABS = [['conteudo', 'Conteúdo'], ['design', 'Design'], ['ia', 'IA'], ['legenda', 'Legenda']];

  function Panels(rootEl, api) {
    var self = this;
    var cfg = api.config || {};
    var cid = api.cid;
    var destroyed = false;
    var unsub = null;
    var updaters = [];
    var listeners = [];
    var observers = [];
    var ui = {};
    var aiBtns = [];
    var P = { tab: 'conteudo', busy: null, covers: null, share: { enabled: false, token: null, busy: false },
              imgJob: false, framesJob: false, scoreDlg: null, lastTags: null };

    function st() { return api.getState(); }
    function doc() { return st().doc; }
    function slide() { return api.selectedSlide(); }
    function styleObj() { return (cfg.styles && cfg.styles[doc().style]) || doc().style; }
    function resolved(sl) { return root.CarouselSlide.resolveDesign(sl, styleObj(), doc().format); }
    function hasKey() { return !!cfg.anthropic; }
    function kindLabels() { return (cfg.labels && cfg.labels.kinds) || {}; }
    function toneLabel(t) { return ((cfg.labels && cfg.labels.tones) || {})[t] || TONE_LABELS[t] || t; }

    function on(target, type, fn, opts) {
      target.addEventListener(type, fn, opts);
      listeners.push([target, type, fn, opts]);
    }
    function addUpdater(fn) { updaters.push(fn); return fn; }
    function sync() {
      if (destroyed || !api.getState()) return;
      updaters.forEach(function (fn) { try { fn(); } catch (e) { console.error('painel sync', e); } });
    }
    function announce(msg) {
      if (!ui.live) return;
      ui.live.textContent = '';
      setTimeout(function () { if (ui.live) ui.live.textContent = msg; }, 30);
    }
    // não sobrescreve o campo que a pessoa está digitando
    function put(input, v) {
      if (document.activeElement === input) return;
      var s = v == null ? '' : String(v);
      if (input.value !== s) input.value = s;
    }
    function commit(mutator, opts) { return api.commit(mutator, opts || { source: 'panel' }); }

    /* ---------------------------- blocos de construção ---------------------------- */
    function field(label, input, hint, target) {
      var tgt = target || input;      // `target`: o controle de verdade quando `input` é um invólucro
      if (!tgt.id) tgt.id = uid('car-pn-f');
      var kids = [el('label', { class: 'car-label', for: tgt.id, text: label }), input];
      if (hint) {
        var hid = uid('car-pn-hint');
        kids.push(el('span', { class: 'car-help', id: hid, text: hint }));
        tgt.setAttribute('aria-describedby', hid);
      }
      return el('div', { class: 'car-field' }, kids);
    }
    function section(title, kids) {
      var hid = uid('car-pn-h');
      return el('section', { class: 'car-pn-sec', 'aria-labelledby': hid }, [el('h3', { class: 'car-pn-h', id: hid, text: title })].concat(kids));
    }
    function group(title, open, kids) {
      var d = el('details', { class: 'car-pn-group' }, [el('summary', { class: 'car-pn-sum', text: title }),
        el('div', { class: 'car-pn-groupbody' }, kids)]);
      if (open) d.open = true;
      return d;
    }
    function btn(label, cls, onclick, attrs) {
      var b = el('button', Object.assign({ type: 'button', class: 'car-btn' + (cls ? ' ' + cls : '') }, attrs || {}),
        [el('span', { class: 'car-pn-lbl', text: label })]);
      if (onclick) b.addEventListener('click', onclick);
      return b;
    }
    function hint(text, cls) { return el('p', { class: 'car-help car-pn-note' + (cls ? ' ' + cls : ''), text: text }); }
    function switchRow(label, onChange) {
      var cb = el('input', { type: 'checkbox', role: 'switch', class: 'car-pn-switch-input' });
      var row = el('label', { class: 'car-pn-switch' }, [cb, el('span', { class: 'car-pn-switch-track', 'aria-hidden': 'true' }),
        el('span', { class: 'car-pn-switch-text', text: label })]);
      on(cb, 'change', function () { onChange(cb.checked, cb); });
      return { row: row, input: cb };
    }
    // grupo de botões "um entre vários" (aria-pressed)
    function segmented(label, items, onPick, cols) {
      var wrap = el('div', { class: 'car-pn-seg' + (cols ? ' is-cols-' + cols : ''), role: 'group', 'aria-label': label });
      var btns = {};
      items.forEach(function (it) {
        var b = el('button', { type: 'button', class: 'car-pn-segbtn', 'aria-pressed': 'false', text: it[1] });
        on(b, 'click', function () { onPick(it[0]); });
        btns[it[0]] = b; wrap.appendChild(b);
      });
      return { wrap: wrap, set: function (val) {
        Object.keys(btns).forEach(function (k) {
          btns[k].setAttribute('aria-pressed', String(k === val));
          btns[k].classList.toggle('is-on', k === val);
        });
      }, btns: btns };
    }
    function select(options, onChange, labelText) {
      var s = el('select', { class: 'car-select' });
      options.forEach(function (o) { s.appendChild(el('option', { value: o[0], text: o[1] })); });
      on(s, 'change', function () { onChange(s.value, s); });
      return s;
    }

    /* ---------------------------- avatar (identidade e parceiro) ---------------------------- */
    function avatarPicker(label, getPerson, setAvatar) {
      var preview = el('span', { class: 'car-pn-avatar', 'aria-hidden': 'true' });
      var file = el('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp,image/gif', class: 'car-sr-only',
        tabindex: '-1', 'aria-label': label + ': escolher arquivo' });
      var pick = btn('Escolher foto', '', function () { if (pick.getAttribute('aria-busy') !== 'true') file.click(); },
        { 'aria-label': label + ': escolher foto' });
      var rm = btn('Remover', 'car-btn-ghost', function () { setAvatar(null); }, { 'aria-label': label + ': remover foto' });
      on(file, 'change', async function () {
        var f = file.files && file.files[0]; file.value = '';
        if (!f) return;
        if (f.size > MAX_AVATAR_BYTES) { toast('A imagem passa de 25 MB.', 'error'); return; }
        pick.setAttribute('aria-busy', 'true'); setBusyLabel(pick, true, 'Enviando…');
        try {
          var fd = new FormData(); fd.append('file', f); fd.append('kind', 'avatar');
          var res = await api.carApi('/' + encodeURIComponent(cid) + '/assets', { method: 'POST', form: fd });
          if (destroyed) return;
          setAvatar(res.name);
          toast('Foto enviada.', 'success');
        } catch (e) {
          if (!destroyed) toast('Não consegui enviar a foto: ' + e.message, 'error');
        } finally {
          if (!destroyed) { pick.removeAttribute('aria-busy'); setBusyLabel(pick, false); }
        }
      });
      var wrap = el('div', { class: 'car-pn-avrow' }, [preview, el('div', { class: 'car-pn-avbtns' }, [pick, rm]), file]);
      function update() {
        var p = getPerson() || {};
        var key = p.avatar ? 'img:' + p.avatar : 'ini:' + initialOf(p);
        if (preview.getAttribute('data-key') !== key) {
          preview.setAttribute('data-key', key);
          preview.replaceChildren();
          if (p.avatar) preview.appendChild(el('img', { src: api.assetUrl(p.avatar), alt: '' }));
          else preview.appendChild(el('span', { text: initialOf(p) }));
        }
        rm.disabled = !p.avatar;
      }
      return { wrap: wrap, update: update };
    }

    /* ================================================================ */
    /* Aba CONTEÚDO                                                      */
    /* ================================================================ */
    function buildConteudo() {
      var pnl = el('div', { class: 'car-ppanel', role: 'tabpanel', id: 'car-ppanel-conteudo', 'aria-labelledby': 'car-ptab-conteudo' });

      /* ---- slide selecionado ---- */
      var pf = {};
      pf.kind = select((cfg.kinds || []).map(function (k) { return [k, kindLabels()[k] || k]; }), function (v) {
        var sid = st().selectedSlideId;
        commit(function (d) { var s = findSlide(d, sid); if (!s) return false; s.kind = v; });
      });
      pf.title = el('textarea', { class: 'car-textarea car-ed-ta-sm', rows: '3', maxlength: String(LIMITS.title) });
      pf.body = el('textarea', { class: 'car-textarea', rows: '5', maxlength: String(LIMITS.body) });
      pf.highlight = el('input', { type: 'text', class: 'car-input', maxlength: String(LIMITS.highlight), autocomplete: 'off' });
      pf.prompt = el('textarea', { class: 'car-textarea car-ed-ta-sm', rows: '3', maxlength: String(LIMITS.image_prompt) });
      [['title', pf.title], ['body', pf.body], ['highlight', pf.highlight], ['image_prompt', pf.prompt]].forEach(function (p) {
        on(p[1], 'input', function () {
          var v = p[1].value, sid = st().selectedSlideId, key = p[0];
          commit(function (d) { var s = findSlide(d, sid); if (!s) return false; s[key] = v; },
            { coalesceKey: 'panel:' + sid + ':' + key, source: 'panel' });
        });
      });

      // ordem / cópia
      pf.up = btn('Subir', '', function () { moveSlide(-1); }, { 'aria-label': 'Mover o slide para cima na ordem' });
      pf.down = btn('Descer', '', function () { moveSlide(1); }, { 'aria-label': 'Mover o slide para baixo na ordem' });
      pf.dup = btn('Duplicar', '', function () { dupSlide(); }, { 'aria-label': 'Duplicar este slide' });
      var orderRow = el('div', { class: 'car-pn-btnrow', role: 'group', 'aria-label': 'Ordem e cópia do slide' }, [pf.up, pf.down, pf.dup]);

      // imagem
      pf.imgPreview = el('div', { class: 'car-ed-imgprev', 'aria-hidden': 'true' });
      pf.imgName = el('span', { class: 'car-help' });
      pf.fileInput = el('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp,image/gif', class: 'car-sr-only', tabindex: '-1',
        'aria-label': 'Escolher arquivo de imagem' });
      on(pf.fileInput, 'change', function () { var f = pf.fileInput.files && pf.fileInput.files[0]; pf.fileInput.value = ''; if (f) uploadImage(f); });
      pf.galBtn = btn('Escolher imagem', '', function () { toggleGallery(); }, { 'aria-expanded': 'false', 'aria-controls': 'car-pn-gallery' });
      pf.genBtn = btn('Gerar com IA', '', function () { generateImage(); });
      pf.upBtn = btn('Enviar imagem', '', function () { pf.fileInput.click(); });
      pf.rmBtn = btn('Remover', 'car-btn-ghost', function () { setImage(null); });
      pf.genNote = hint(NO_GAMMA_MSG, 'is-warn');
      pf.gallery = el('div', { class: 'car-ed-gallery', id: 'car-pn-gallery', hidden: true });
      pf.noImgHint = hint('O formato de foto deste slide é “Sem foto”: a imagem fica salva, mas não aparece.');
      pf.noImgHint.hidden = true;

      var slideGroup = group('Slide selecionado', true, [
        el('div', { class: 'car-field' }, [el('span', { class: 'car-label', text: 'Ordem' }), orderRow]),
        field('Tipo do slide', pf.kind),
        field('Título', pf.title, 'Também dá para clicar no título do slide e digitar direto.'),
        field('Texto complementar', pf.body),
        field('Palavra em destaque', pf.highlight, 'Aparece na cor de destaque. Precisa estar no título.'),
        field('Imagem sugerida', pf.prompt, 'Descrição usada para gerar ou buscar a foto.'),
        el('div', { class: 'car-field' }, [
          el('span', { class: 'car-label', text: 'Imagem do slide' }), pf.imgPreview, pf.imgName,
          el('div', { class: 'car-pn-btnrow' }, [pf.galBtn, pf.genBtn, pf.upBtn, pf.rmBtn]), pf.genNote, pf.fileInput, pf.noImgHint, pf.gallery
        ])
      ]);
      ui.imgFields = pf;

      /* ---- conta e carrossel ---- */
      var idAv = avatarPicker('Foto do perfil', function () { return doc().identity; }, function (name) {
        commit(function (d) { return setIdentity(d, { avatar: name }); });
      });
      ui.nameInput = el('input', { type: 'text', class: 'car-input', maxlength: '120', autocomplete: 'off', placeholder: 'Seu nome' });
      on(ui.nameInput, 'input', function () {
        var v = ui.nameInput.value;
        commit(function (d) { return setIdentity(d, { name: v }); }, { coalesceKey: 'identity:name', source: 'panel' });
      });
      ui.handleInput = el('input', { type: 'text', class: 'car-input car-pn-atinput', maxlength: '61', autocomplete: 'off', autocapitalize: 'none',
        spellcheck: 'false', placeholder: 'seuperfil' });
      on(ui.handleInput, 'input', function () {
        var v = normHandle(ui.handleInput.value);
        commit(function (d) { return setIdentity(d, { handle: v }); }, { coalesceKey: 'identity:handle', source: 'panel' });
      });
      on(ui.handleInput, 'blur', function () { sync(); });
      var handleBox = el('div', { class: 'car-pn-at' }, [el('span', { class: 'car-pn-at-sign', 'aria-hidden': 'true', text: '@' }), ui.handleInput]);

      ui.langSel = el('select', { class: 'car-select' });
      on(ui.langSel, 'change', function () { doTranslate(ui.langSel.value); });
      ui.langNote = hint('Trocar o idioma reescreve o texto de todos os slides com IA. Dá para desfazer.');

      // colaboração
      var collabSw = switchRow('Colaboração com outro perfil', function (checked) {
        commit(function (d) { return setCollab(d, { enabled: checked }); });
      });
      ui.collabSw = collabSw.input;
      ui.collabHandle = el('input', { type: 'text', class: 'car-input car-pn-atinput', maxlength: '61', autocomplete: 'off', autocapitalize: 'none',
        spellcheck: 'false', placeholder: 'perfildoparceiro' });
      on(ui.collabHandle, 'input', function () {
        var v = normHandle(ui.collabHandle.value);
        commit(function (d) { return setCollab(d, { handle: v }); }, { coalesceKey: 'collab:handle', source: 'panel' });
      });
      on(ui.collabHandle, 'blur', function () { sync(); });
      ui.collabName = el('input', { type: 'text', class: 'car-input', maxlength: '120', autocomplete: 'off', placeholder: 'Nome do parceiro' });
      on(ui.collabName, 'input', function () {
        var v = ui.collabName.value;
        commit(function (d) { return setCollab(d, { name: v }); }, { coalesceKey: 'collab:name', source: 'panel' });
      });
      var coAv = avatarPicker('Foto do parceiro', function () { return doc().collab; }, function (name) {
        commit(function (d) { return setCollab(d, { avatar: name }); });
      });
      ui.collabMode = select(COLLAB_MODE_LABELS, function (v) { commit(function (d) { return setCollab(d, { mode: v }); }); });
      ui.collabScope = select(COLLAB_SCOPE_LABELS, function (v) { commit(function (d) { return setCollab(d, { scope: v }); }); });
      ui.collabBody = el('div', { class: 'car-pn-sub', hidden: true }, [
        field('@ do parceiro', el('div', { class: 'car-pn-at' }, [el('span', { class: 'car-pn-at-sign', 'aria-hidden': 'true', text: '@' }), ui.collabHandle]), null, ui.collabHandle),
        field('Nome do parceiro', ui.collabName),
        el('div', { class: 'car-field' }, [el('span', { class: 'car-label', text: 'Foto do parceiro' }), coAv.wrap]),
        field('Como aparece no slide', ui.collabMode),
        field('Onde aparece', ui.collabScope)
      ]);

      // compartilhar
      var shareSw = switchRow('Compartilhar por link', function (checked, cb) { toggleShare(checked, cb); });
      ui.shareSw = shareSw.input;
      ui.shareLink = el('input', { type: 'text', class: 'car-input car-pn-link', readonly: '', 'aria-label': 'Link de compartilhamento' });
      on(ui.shareLink, 'focus', function () { ui.shareLink.select(); });
      ui.shareCopy = btn('Copiar link', '', function () { copyShare(); });
      ui.shareNote = hint('Quem tiver o link (e estiver logado no app) vê o carrossel só para leitura. Desligar invalida o link atual.');
      ui.shareBox = el('div', { class: 'car-pn-sub', hidden: true }, [
        el('div', { class: 'car-field' }, [el('label', { class: 'car-label', for: (ui.shareLink.id = uid('car-pn-f')), text: 'Link' }), ui.shareLink]),
        ui.shareCopy
      ]);

      var acct = group('Conta e carrossel', true, [
        el('div', { class: 'car-field' }, [el('span', { class: 'car-label', text: 'Foto do perfil' }), idAv.wrap]),
        field('Nome', ui.nameInput),
        field('@ do Instagram', handleBox, 'Aparece nos slides e é usado na legenda.', ui.handleInput),
        field('Idioma do carrossel', ui.langSel), ui.langNote,
        collabSw.row, ui.collabBody,
        shareSw.row, ui.shareBox, ui.shareNote
      ]);
      ui.acct = acct;

      pnl.append(slideGroup, acct);

      addUpdater(function () {
        var sl = slide(), s = st(), d = doc();
        var none = !sl;
        [pf.kind, pf.title, pf.body, pf.highlight, pf.prompt, pf.galBtn, pf.upBtn].forEach(function (c) { c.disabled = none; });
        if (sl) {
          put(pf.kind, sl.kind); put(pf.title, sl.title); put(pf.body, sl.body); put(pf.highlight, sl.highlight); put(pf.prompt, sl.image_prompt);
          pf.rmBtn.disabled = !sl.image;
          pf.imgName.textContent = sl.image ? 'Arquivo: ' + sl.image : 'Este slide ainda não tem imagem.';
          var key = sl.image || '';
          if (pf.imgPreview.getAttribute('data-img') !== key) {
            pf.imgPreview.setAttribute('data-img', key);
            pf.imgPreview.replaceChildren();
            if (sl.image) pf.imgPreview.appendChild(el('img', { src: api.assetUrl(sl.image), alt: '', loading: 'lazy' }));
          }
          pf.noImgHint.hidden = !(resolved(sl).imageMode === 'none' && sl.image);
          if (!pf.gallery.hidden) markGallery();
        }
        var idx = sl ? slideIndex(d, sl.id) : -1, n = (d.slides || []).length;
        pf.up.disabled = idx <= 0;
        pf.down.disabled = idx < 0 || idx >= n - 1;
        pf.dup.disabled = !sl || n >= MAX_SLIDES;
        pf.dup.title = n >= MAX_SLIDES ? 'Limite de ' + MAX_SLIDES + ' slides' : '';
        var gam = !!cfg.gamma;
        pf.genBtn.setAttribute('aria-disabled', String(!gam || !sl || P.imgJob));
        pf.genBtn.title = gam ? '' : NO_GAMMA_MSG;
        pf.genBtn.setAttribute('aria-busy', String(P.imgJob));
        setBusyLabel(pf.genBtn, P.imgJob, 'Gerando…');
        pf.genNote.hidden = gam;

        idAv.update(); coAv.update();
        var idn = d.identity || {}, co = d.collab || {};
        put(ui.nameInput, idn.name); put(ui.handleInput, idn.handle);
        var opts = languageOptions(d.language);
        var sig = opts.map(function (o) { return o.code; }).join('|');
        if (ui.langSel.getAttribute('data-sig') !== sig) {
          ui.langSel.setAttribute('data-sig', sig);
          ui.langSel.replaceChildren.apply(ui.langSel, opts.map(function (o) { return el('option', { value: o.code, text: o.label }); }));
        }
        ui.langSel.value = d.language || 'pt-BR';
        ui.langSel.setAttribute('aria-busy', P.busy === 'translate' ? 'true' : 'false');
        ui.langSel.disabled = P.busy === 'translate';
        ui.langNote.textContent = hasKey() ? 'Trocar o idioma reescreve o texto de todos os slides com IA. Dá para desfazer.' : NO_KEY_MSG;
        ui.collabSw.checked = !!co.enabled;
        ui.collabBody.hidden = !co.enabled;
        put(ui.collabHandle, co.handle); put(ui.collabName, co.name);
        ui.collabMode.value = co.mode || 'two_names'; ui.collabScope.value = co.scope || 'all';
        // compartilhar: estado vem do documento (GET) e do último POST
        var sh = d.share || {};
        if (!P.share.busy) { P.share.enabled = !!sh.enabled && !!sh.token; P.share.token = sh.token || null; }
        if (!P.share.busy) ui.shareSw.checked = P.share.enabled;
        ui.shareSw.disabled = P.share.busy;
        ui.shareBox.hidden = !(P.share.enabled && P.share.token);
        var link = P.share.enabled ? shareUrl(location.origin, P.share.token) : '';
        if (ui.shareLink.value !== link) ui.shareLink.value = link;
      });
      return pnl;
    }

    /* ---- Conteúdo: ações ---- */
    function moveSlide(dir) {
      var sid = st().selectedSlideId;
      var ok = commit(function (d) { return opMoveSlide(d, sid, dir); });
      if (ok) announce('Slide movido para a posição ' + (slideIndex(doc(), sid) + 1));
    }
    function dupSlide() {
      var sid = st().selectedSlideId, nid = newSlideId();
      var ok = commit(function (d) { return opDuplicate(d, sid, nid); });
      if (!ok) return;
      api.selectSlide(nid);
      announce('Slide duplicado');
    }
    function setImage(name) {
      var sid = st().selectedSlideId;
      commit(function (d) { var s = findSlide(d, sid); if (!s) return false; s.image = name; });
    }
    async function loadAssets() {
      var list = await api.carApi('/' + encodeURIComponent(cid) + '/assets');
      return (list || []).filter(function (a) { return a.kind !== 'avatar'; });
    }
    async function toggleGallery(forceOpen) {
      var pf = ui.imgFields;
      var open = forceOpen === true ? true : pf.gallery.hidden;
      pf.galBtn.setAttribute('aria-expanded', String(open));
      pf.gallery.hidden = !open;
      if (!open) return;
      pf.gallery.replaceChildren(el('div', { class: 'car-loading', role: 'status', text: 'Carregando imagens…' }));
      try {
        var list = await loadAssets();
        if (destroyed) return;
        if (!list.length) { pf.gallery.replaceChildren(el('p', { class: 'car-empty', text: 'Este carrossel ainda não tem imagens. Use “Enviar imagem”.' })); return; }
        var grid = el('ul', { class: 'car-ed-gal-grid', 'aria-label': 'Imagens do carrossel' });
        list.forEach(function (a) {
          var b = el('button', { type: 'button', class: 'car-ed-gal-item', 'data-asset': a.name, 'aria-pressed': 'false',
            'aria-label': 'Usar a imagem ' + a.name, onclick: function () { setImage(a.name); } }, [
            el('img', { src: api.assetUrl(a.name), alt: '', loading: 'lazy' })]);
          grid.appendChild(el('li', null, [b]));
        });
        pf.gallery.replaceChildren(grid);
        markGallery();
      } catch (e) {
        if (!destroyed) pf.gallery.replaceChildren(el('p', { class: 'car-error', role: 'alert', text: 'Não consegui listar as imagens: ' + e.message }));
      }
    }
    function markGallery() {
      var sl = slide();
      ui.imgFields.gallery.querySelectorAll('[data-asset]').forEach(function (b) {
        var on_ = !!sl && b.getAttribute('data-asset') === sl.image;
        b.setAttribute('aria-pressed', String(on_));
        b.classList.toggle('is-active', on_);
      });
    }
    async function uploadImage(file) {
      var pf = ui.imgFields;
      if (file.size > MAX_AVATAR_BYTES) { toast('A imagem passa de 25 MB.', 'error'); return; }
      pf.upBtn.disabled = true; setBusyLabel(pf.upBtn, true, 'Enviando…');
      try {
        var fd = new FormData(); fd.append('file', file); fd.append('kind', 'upload');
        var res = await api.carApi('/' + encodeURIComponent(cid) + '/assets', { method: 'POST', form: fd });
        if (destroyed) return;
        setImage(res.name);
        toast('Imagem enviada.', 'success');
        if (!pf.gallery.hidden) toggleGallery(true);
      } catch (e) {
        if (!destroyed) toast('Não consegui enviar a imagem: ' + e.message, 'error');
      } finally {
        if (!destroyed) { pf.upBtn.disabled = false; setBusyLabel(pf.upBtn, false); }
      }
    }

    // acompanha um job (frames/imagens) até acabar; onTick(job) a cada leitura
    async function pollJob(jobId, onTick) {
      for (;;) {
        if (destroyed) return null;
        var j = await api.carApi('/job/' + encodeURIComponent(jobId));
        if (destroyed) return null;
        if (onTick) onTick(j);
        if (j.status !== 'running') return j;
        await sleep(1200);
      }
    }
    // traz do servidor o que ele mudou sozinho (imagem gerada) sem perder o histórico de desfazer
    async function mergeFromServer() {
      var srv = await api.carApi('/' + encodeURIComponent(cid));
      var E = root.CarEditor && root.CarEditor.pure;
      var s = st();
      if (E && typeof E.mergeServer === 'function' && !s.conflict) {
        E.mergeServer(s, srv, { applyVersion: !s.saving });
        api.refresh();
      } else {
        await api.reload();
      }
      return srv;
    }
    async function generateImage() {
      var pf = ui.imgFields, sl = slide();
      if (!sl) return;
      if (!cfg.gamma) { toast(NO_GAMMA_MSG, 'error'); return; }
      if (P.imgJob) return;
      var sid = sl.id, n = slideIndex(doc(), sid) + 1;
      P.imgJob = true; sync();
      try {
        var okFlush = await api.flush();
        if (!okFlush) { toast('Salve as alterações antes de gerar a imagem (há um erro de salvamento).', 'error'); return; }
        var r = await api.carApi('/' + encodeURIComponent(cid) + '/images/generate', { method: 'POST', json: { slide_ids: [sid] } });
        api.setStatusBanner('Gerando a imagem do slide ' + n + '…');
        var job = await pollJob(r.job_id, function (j) {
          api.setStatusBanner('Gerando a imagem do slide ' + n + '…' + (j.sub ? ' ' + j.sub : ''));
        });
        if (destroyed || !job) return;
        var srv = await mergeFromServer();
        var got = findSlide(srv, sid);
        if (job.status === 'done' && got && got.image) {
          toast('Imagem do slide ' + n + ' gerada.', 'success'); announce('Imagem gerada');
        } else {
          var why = (job.error) || (srv.image_progress && srv.image_progress.error) || 'a IA não devolveu a imagem';
          toast('Não consegui gerar a imagem: ' + why, 'error');
        }
      } catch (e) {
        if (!destroyed) toast('Não consegui gerar a imagem: ' + e.message, 'error');
      } finally {
        P.imgJob = false;
        if (!destroyed) { api.setStatusBanner(''); sync(); }
      }
    }

    /* ---- Conteúdo: idioma ---- */
    async function doTranslate(code) {
      var d = doc();
      if (code === d.language) return;
      var lang = languageByCode(code) || { code: code, label: code, name: code };
      if (!hasKey()) { toast(NO_KEY_MSG, 'error'); sync(); return; }
      if (P.busy) { sync(); return; }
      var yes = await askConfirm({ title: 'Traduzir o carrossel', confirmText: 'Traduzir',
        message: 'Traduzir todos os slides para ' + lang.label + '? O texto atual será reescrito pela IA. Dá para desfazer logo depois.' });
      if (!yes) { sync(); return; }
      P.busy = 'translate'; refreshBusy(); sync();
      api.setStatusBanner('Traduzindo o carrossel para ' + lang.label + '…');
      try {
        var okFlush = await api.flush();
        if (!okFlush) { toast('Salve as alterações antes de traduzir (há um erro de salvamento).', 'error'); return; }
        var res = await api.carApi('/' + encodeURIComponent(cid) + '/ai/translate', { method: 'POST', json: { language: lang.name } });
        if (destroyed) return;
        if (!coversAll(doc(), res && res.slides)) { toast('A IA não devolveu a tradução completa. Tente novamente.', 'error'); return; }
        var ok = commit(function (dd) { return applyTranslate(dd, res, code); });
        if (ok) { toast('Carrossel traduzido para ' + lang.label + '. Dá para desfazer.', 'success'); announce('Carrossel traduzido'); }
        else toast('A tradução não mudou nada.', '');
      } catch (e) {
        if (!destroyed) toast(aiErrorMessage(e), 'error');
      } finally {
        P.busy = null;
        if (!destroyed) { api.setStatusBanner(''); refreshBusy(); sync(); }
      }
    }

    /* ---- Conteúdo: compartilhar ---- */
    async function toggleShare(enabled, cb) {
      if (P.share.busy) return;
      if (!enabled) {
        var yes = await askConfirm({ title: 'Desligar o link', danger: true, confirmText: 'Desligar',
          message: 'Quem já tem o link vai perder o acesso. Se ligar de novo, o link será outro.' });
        if (!yes) { cb.checked = true; return; }
      }
      P.share.busy = true; sync();
      try {
        var r = await api.carApi('/' + encodeURIComponent(cid) + '/share', { method: 'POST', json: { enabled: !!enabled } });
        if (destroyed) return;
        P.share.enabled = !!r.enabled; P.share.token = r.token || null;
        var s = st();
        s.doc.share = Object.assign({}, s.doc.share || {}, { enabled: !!r.enabled, token: r.token || null });
        toast(r.enabled ? 'Link de compartilhamento ligado.' : 'Link desligado: o endereço antigo não abre mais.', 'success');
        announce(r.enabled ? 'Link ligado' : 'Link desligado');
      } catch (e) {
        if (!destroyed) { cb.checked = !enabled; toast('Não consegui alterar o compartilhamento: ' + e.message, 'error'); }
      } finally {
        P.share.busy = false;
        if (!destroyed) sync();
      }
    }
    async function copyShare() {
      var url = ui.shareLink.value;
      if (!url) return;
      var ok = await copyText(url);
      if (ok) { toast('Link copiado.', 'success'); announce('Link copiado'); }
      else { ui.shareLink.focus(); ui.shareLink.select(); toast('Não consegui copiar sozinho. O link está selecionado: use Ctrl+C.', 'error'); }
    }

    /* ================================================================ */
    /* Aba DESIGN                                                        */
    /* ================================================================ */
    function buildDesign() {
      var pnl = el('div', { class: 'car-ppanel', role: 'tabpanel', id: 'car-ppanel-design', 'aria-labelledby': 'car-ptab-design', hidden: true });
      var dsg = ui.dsg = {};

      function designCommit(key, value, coalesce) {
        var sid = st().selectedSlideId;
        return commit(function (d) { return setDesignKey(d, sid, key, value); },
          { coalesceKey: coalesce ? 'design:' + sid + ':' + key : null, source: 'panel' });
      }

      // imagem em todos os slides
      var glob = segmented('Imagem em todos os slides', GLOBAL_IMAGE_MODES, function (mode) {
        var ok = commit(function (d) { return setImageModeAll(d, mode); });
        if (ok) { toast('Foto aplicada a todos os slides: ' + GLOBAL_IMAGE_MODES.filter(function (g) { return g[0] === mode; })[0][1] + '.', 'success'); }
      }, 3);
      dsg.glob = glob;

      // cores
      var colorRows = COLOR_KEYS.map(function (ck) {
        var key = ck[0];
        var inp = el('input', { type: 'color', class: 'car-pn-color', 'aria-label': ck[1] });
        var hex = el('span', { class: 'car-pn-hex' });
        var rst = btn('Restaurar do estilo', 'car-btn-ghost car-pn-restore', function () { designCommit(key, null, false); },
          { 'aria-label': ck[1] + ': restaurar do estilo' });
        on(inp, 'input', function () {
          var sid = st().selectedSlideId, v = inp.value;
          commit(function (d) { return setColor(d, sid, key, v); }, { coalesceKey: 'design:' + sid + ':' + key, source: 'panel' });
        });
        dsg[key] = { inp: inp, hex: hex, rst: rst };
        return el('div', { class: 'car-pn-colorrow' }, [el('label', { class: 'car-label', text: ck[1] }), inp, hex, rst]);
      });
      // o <label> de cima não liga a nenhum controle por `for`; ligamos pelo id
      colorRows.forEach(function (row) {
        var inp = row.querySelector('input'); inp.id = uid('car-pn-c');
        row.querySelector('label').setAttribute('for', inp.id);
        inp.removeAttribute('aria-label');
      });

      // alinhamento
      var align = segmented('Alinhamento do texto', ALIGN_LABELS, function (v) { designCommit('align', v, false); }, 4);
      dsg.align = align;

      function sliderRow(spec) {
        var inp = el('input', { type: 'range', class: 'car-pn-range', min: String(spec.min), max: String(spec.max), step: String(spec.step) });
        inp.id = uid('car-pn-r');
        var lab = el('label', { class: 'car-label', for: inp.id });
        on(inp, 'input', function () {
          var v = clampDesignValue(spec.key, inp.value);
          if (v == null) return;
          lab.textContent = sliderLabel(spec, v);
          inp.setAttribute('aria-valuetext', sliderValueText(spec, v));
          designCommit(spec.key, v, true);
        });
        var row = el('div', { class: 'car-field car-pn-sliderrow' }, [lab, inp]);
        dsg[spec.key] = { inp: inp, lab: lab, row: row, spec: spec };
        return row;
      }

      // formato da foto
      var fmtItems = IMAGE_MODE_ORDER.map(function (m) { return [m, IMAGE_MODE_LABELS[m]]; });
      var fmt = segmented('Formato da foto', fmtItems, function (m) { designCommit('imageMode', m, false); }, 3);
      dsg.fmt = fmt;
      dsg.applyAll = btn('Aplicar este formato a todos', '', function () {
        var sl = slide(); if (!sl) return;
        var m = resolved(sl).imageMode;
        var ok = commit(function (d) { return setImageModeAll(d, m); });
        if (ok) toast('Formato “' + IMAGE_MODE_LABELS[m] + '” aplicado a todos os slides.', 'success');
        else toast('Todos os slides já usam este formato.', '');
      });
      dsg.reframe = btn('Reenquadrar foto', '', function () {
        var sl = slide(); if (!sl) return;
        api.selectPart('image', { focusStage: true });
        toast('Arraste a foto no slide para reposicionar. Use a roda do mouse ou o zoom para ampliar.', '');
        announce('Foto selecionada no slide. Arraste para reposicionar.');
      });
      dsg.recrop = btn('Recortar de novo', '', function () { recrop(); }, { 'aria-describedby': 'car-pn-recrop-hint' });
      dsg.recropHint = hint('Refaz os 3 quadros a partir do vídeo do carrossel e troca as fotos dos slides.');
      dsg.recropHint.id = 'car-pn-recrop-hint';
      dsg.recropErr = el('p', { class: 'car-error', role: 'alert', hidden: true });
      dsg.noPhoto = hint('Este slide está sem foto: escolha um formato de foto para usar estes controles.');
      dsg.reset = btn('Restaurar o design deste slide', 'car-btn-ghost', async function () {
        var sl = slide(); if (!sl) return;
        var yes = await askConfirm({ title: 'Restaurar o design', confirmText: 'Restaurar',
          message: 'Voltar cores, tamanhos, posições e formato da foto deste slide ao padrão do estilo? Dá para desfazer.' });
        if (!yes) return;
        var sid = sl.id;
        commit(function (d) { return resetDesign(d, sid); });
      });

      pnl.append(
        section('Imagem em todos os slides', [glob.wrap]),
        section('Cores', colorRows),
        section('Texto', [
          el('div', { class: 'car-field' }, [el('span', { class: 'car-label', text: 'Alinhamento' }), align.wrap]),
          sliderRow(SLIDER_BY_KEY.titleSize), sliderRow(SLIDER_BY_KEY.bodySize), sliderRow(SLIDER_BY_KEY.spacing),
          sliderRow(SLIDER_BY_KEY.titleWidth), sliderRow(SLIDER_BY_KEY.bodyWidth)
        ]),
        section('Foto do slide', [
          el('div', { class: 'car-field' }, [el('span', { class: 'car-label', text: 'Formato da foto' }), fmt.wrap]), dsg.applyAll,
          dsg.noPhoto,
          sliderRow(SLIDER_BY_KEY.imageZoom), sliderRow(SLIDER_BY_KEY.imageOffsetY), sliderRow(SLIDER_BY_KEY.imageHeight),
          el('div', { class: 'car-pn-btnrow' }, [dsg.reframe, dsg.recrop]), dsg.recropHint, dsg.recropErr
        ]),
        dsg.reset
      );

      addUpdater(function () {
        var sl = slide(), d = doc(), own = (sl && sl.design) || {};
        var none = !sl;
        var all = (d.slides || []).map(function (s) { return resolved(s).imageMode; });
        glob.set(commonImageMode(all));
        if (!sl) return;
        var r = resolved(sl);
        COLOR_KEYS.forEach(function (ck) {
          var c = dsg[ck[0]], hx = normHex(r[ck[0]]) || '#000000';
          if (document.activeElement !== c.inp) c.inp.value = hx;
          c.hex.textContent = hx.toUpperCase();
          c.rst.disabled = own[ck[0]] == null;
        });
        align.set(r.align);
        fmt.set(r.imageMode);
        SLIDERS.forEach(function (sp) {
          var c = dsg[sp.key], v = r[sp.key];
          if (document.activeElement !== c.inp) c.inp.value = String(v);
          c.lab.textContent = sliderLabel(sp, v);
          c.inp.setAttribute('aria-valuetext', sliderValueText(sp, v));
        });
        var noPhoto = r.imageMode === 'none';
        ['imageZoom', 'imageOffsetY', 'imageHeight'].forEach(function (k) { dsg[k].inp.disabled = noPhoto; });
        dsg.noPhoto.hidden = !noPhoto;
        dsg.reframe.disabled = noPhoto || none;
        dsg.reframe.title = noPhoto ? 'Escolha um formato de foto primeiro' : '';
        dsg.applyAll.disabled = none;
        dsg.reset.disabled = none || !Object.keys(own).length;
        var vid = hasVideoSource(d);
        dsg.recrop.setAttribute('aria-disabled', String(!vid || P.framesJob));
        dsg.recrop.title = vid ? '' : 'Só carrosséis criados a partir de vídeo (quadros do vídeo) podem recortar de novo.';
        dsg.recrop.setAttribute('aria-busy', String(P.framesJob));
        setBusyLabel(dsg.recrop, P.framesJob, 'Recortando…');
      });
      return pnl;
    }

    async function recrop() {
      var dsg = ui.dsg;
      if (P.framesJob) return;
      if (!hasVideoSource(doc())) { toast('Só carrosséis criados a partir de vídeo podem recortar de novo.', 'error'); return; }
      var yes = await askConfirm({ title: 'Recortar de novo', confirmText: 'Recortar',
        message: 'Refazer os quadros do vídeo e trocar as fotos dos slides? As fotos atuais de quadros serão substituídas e o histórico de desfazer será zerado.' });
      if (!yes) return;
      P.framesJob = true; dsg.recropErr.hidden = true; sync();
      try {
        var okFlush = await api.flush();
        if (!okFlush) { toast('Salve as alterações antes de recortar (há um erro de salvamento).', 'error'); return; }
        var r = await api.carApi('/' + encodeURIComponent(cid) + '/frames', { method: 'POST', json: { count: 3 } });
        api.setStatusBanner('Recortando os quadros do vídeo…');
        var job = await pollJob(r.job_id, function (j) { api.setStatusBanner('Recortando os quadros do vídeo…' + (j.sub ? ' ' + j.sub : '')); });
        if (destroyed || !job) return;
        if (job.status === 'done') {
          await api.reload();
          toast('Quadros recortados de novo.', 'success'); announce('Quadros recortados');
        } else {
          var msg = job.error || 'Não consegui recortar os quadros.';
          dsg.recropErr.textContent = msg; dsg.recropErr.hidden = false;
          toast(msg, 'error');
        }
      } catch (e) {
        if (!destroyed) { dsg.recropErr.textContent = e.message; dsg.recropErr.hidden = false; toast(e.message, 'error'); }
      } finally {
        P.framesJob = false;
        if (!destroyed) { api.setStatusBanner(''); sync(); }
      }
    }

    /* ================================================================ */
    /* Aba IA                                                            */
    /* ================================================================ */
    function aiButton(key, label, onclick, opts) {
      opts = opts || {};
      var b = btn(label, opts.cls || '', function () {
        if (b.getAttribute('aria-disabled') === 'true') { if (!hasKey()) toast(NO_KEY_MSG, 'error'); return; }
        onclick();
      });
      if (opts.hintText) b.setAttribute('title', opts.hintText);
      aiBtns.push({ el: b, key: key, needsSlide: opts.needsSlide !== false, text: label });
      return b;
    }
    function refreshBusy() {
      aiBtns.forEach(function (a) {
        var busy = P.busy === a.key;
        var off = !!P.busy || !hasKey() || (a.needsSlide && !slide());
        a.el.setAttribute('aria-disabled', String(off));
        a.el.setAttribute('aria-busy', String(busy));
        if (!hasKey()) a.el.title = NO_KEY_MSG;
        else if (a.el.title === NO_KEY_MSG) a.el.removeAttribute('title');
        setBusyLabel(a.el, busy, 'Gerando…');
      });
      if (ui.langSel) ui.langSel.disabled = P.busy === 'translate';
    }
    // roda uma ação de IA: salva antes (o servidor lê o carrossel salvo), trata erro e libera os botões
    async function runAi(key, fn, onError) {
      if (P.busy) return;
      if (!hasKey()) { toast(NO_KEY_MSG, 'error'); return; }
      P.busy = key; refreshBusy(); ui.aiErr.hidden = true; ui.capErr.hidden = true;
      try {
        var okFlush = await api.flush();
        if (!okFlush) { toast('Salve as alterações antes de usar a IA (há um erro de salvamento).', 'error'); return; }
        await fn();
      } catch (e) {
        if (destroyed) return;
        var msg = aiErrorMessage(e);
        if (onError && onError(e, msg)) return;
        ui.aiErr.textContent = msg; ui.aiErr.hidden = false;
        toast(msg, 'error');
      } finally {
        P.busy = null;
        if (!destroyed) { refreshBusy(); sync(); }
      }
    }
    async function rewrite(action, extra, key) {
      var sl = slide(); if (!sl) return;
      var sid = sl.id, body;
      try { body = buildRewriteBody(sid, action, extra && extra.tone, extra && extra.instruction); }
      catch (e) { toast(e.message, 'error'); return; }
      await runAi(key, async function () {
        var res = await api.carApi('/' + encodeURIComponent(cid) + '/ai/rewrite', { method: 'POST', json: body });
        if (destroyed) return;
        var ok = commit(function (d) { return applyRewrite(d, sid, res); });
        if (!findSlide(doc(), sid)) { toast('O slide foi removido enquanto a IA trabalhava.', 'error'); return; }
        if (ok) { toast(ACTION_DONE[action] + ' Dá para desfazer.', 'success'); announce(ACTION_DONE[action]); }
        else toast('A IA devolveu o mesmo texto.', '');
      });
    }

    function buildIA() {
      var pnl = el('div', { class: 'car-ppanel', role: 'tabpanel', id: 'car-ppanel-ia', 'aria-labelledby': 'car-ptab-ia', hidden: true });
      ui.aiNote = hint(NO_KEY_MSG, 'is-warn');
      ui.aiNote.setAttribute('role', 'note');
      ui.aiErr = el('p', { class: 'car-error', role: 'alert', hidden: true });

      var quick = el('div', { class: 'car-pn-actions' }, QUICK_ACTIONS.map(function (q) {
        return el('div', { class: 'car-pn-action' }, [
          aiButton('act:' + q.action, q.label, function () { rewrite(q.action, null, 'act:' + q.action); }),
          el('span', { class: 'car-help', text: q.hint })
        ]);
      }));

      var tones = el('div', { class: 'car-pn-tones', role: 'group', 'aria-label': 'Mudar o tom do slide' }, TONE_ORDER.map(function (t) {
        return aiButton('tom:' + t, toneLabel(t), function () { rewrite('tom', { tone: t }, 'tom:' + t); });
      }));

      ui.free = el('textarea', { class: 'car-textarea car-ed-ta-sm', rows: '3', maxlength: String(MAX_INSTRUCTION),
        placeholder: 'Ex.: troque o exemplo por um do dia a dia de quem trabalha em casa' });
      ui.freeCount = el('span', { class: 'car-help', 'aria-hidden': 'true' });
      on(ui.free, 'input', function () { ui.freeCount.textContent = ui.free.value.length + ' de ' + MAX_INSTRUCTION; });
      ui.freeCount.textContent = '0 de ' + MAX_INSTRUCTION;
      var freeBtn = aiButton('livre', 'Aplicar instrução', function () {
        rewrite('livre', { instruction: ui.free.value }, 'livre');
      }, { cls: 'car-btn-primary' });

      var coversBtn = aiButton('covers', 'Criar novas capas', function () { makeCovers(); }, { needsSlide: false });
      ui.coversBox = el('div', { class: 'car-pn-covers', hidden: true });
      var optBtn = aiButton('optimize', 'Otimizar carrossel', function () { optimizeAll(); }, { needsSlide: false });

      pnl.append(
        ui.aiNote, ui.aiErr,
        section('Neste slide', [quick]),
        section('Mudar o tom', [tones]),
        section('Instrução livre', [field('O que a IA deve fazer neste slide', ui.free), ui.freeCount, freeBtn]),
        section('Capas', [el('div', { class: 'car-help', text: 'A IA propõe de 3 a 5 capas. Clique em uma para trocar o slide 1.' }), coversBtn, ui.coversBox]),
        section('Carrossel inteiro', [el('div', { class: 'car-help', text: 'Revisa o texto de todos os slides mantendo a ordem e as imagens.' }), optBtn])
      );
      addUpdater(function () { ui.aiNote.hidden = hasKey(); refreshBusy(); });
      return pnl;
    }

    async function makeCovers() {
      await runAi('covers', async function () {
        var res = await api.carApi('/' + encodeURIComponent(cid) + '/ai/covers', { method: 'POST', json: {} });
        if (destroyed) return;
        P.covers = (res && res.capas) || [];
        renderCovers();
        announce(P.covers.length + ' capas prontas');
        toast(P.covers.length + ' opções de capa prontas. Escolha uma.', 'success');
      });
    }
    function renderCovers() {
      var box = ui.coversBox;
      if (!P.covers || !P.covers.length) { box.hidden = true; box.replaceChildren(); return; }
      box.hidden = false;
      var d = doc();
      var first = (d.slides || [])[0];
      var ul = el('ul', { class: 'car-pn-coverlist', 'aria-label': 'Opções de capa' });
      P.covers.forEach(function (cv, i) {
        var thumb = el('span', { class: 'car-pn-coverthumb', 'aria-hidden': 'true' });
        if (first && root.CarouselSlide) {
          try {
            var fake = clone(first);
            fake.title = String(cv.title || ''); fake.body = String(cv.body || ''); fake.highlight = String(cv.highlight || '');
            var ctx = { style: styleObj(), styleName: d.style, format: d.format, index: 0, total: (d.slides || []).length,
              identity: d.identity || {}, collab: d.collab || {}, assetUrl: api.assetUrl, editable: false };
            root.CarouselSlide.mountScaled(thumb, fake, ctx, 120);
            var inner = thumb.querySelector('[role="img"]');
            if (inner) { inner.removeAttribute('role'); inner.removeAttribute('aria-label'); }
          } catch (e) { console.error('capa', e); }
        }
        var b = el('button', { type: 'button', class: 'car-pn-cover', 'aria-label': 'Usar a capa ' + (i + 1) + ': ' + String(cv.title || '').replace(/\s+/g, ' ') }, [
          thumb,
          el('span', { class: 'car-pn-covertext' }, [
            el('span', { class: 'car-pn-covertitle', text: String(cv.title || '') }),
            el('span', { class: 'car-help', text: String(cv.body || '') })
          ])
        ]);
        on(b, 'click', function () {
          var ok = commit(function (dd) { return applyCover(dd, cv); });
          var firstId = (doc().slides || [])[0] && doc().slides[0].id;
          if (firstId) api.selectSlide(firstId);
          toast(ok ? 'Capa aplicada ao slide 1. Dá para desfazer.' : 'Essa capa já está no slide 1.', ok ? 'success' : '');
          if (ok) announce('Capa aplicada ao slide 1');
        });
        ul.appendChild(el('li', null, [b]));
      });
      var clear = btn('Descartar opções', 'car-btn-ghost', function () { P.covers = null; renderCovers(); });
      box.replaceChildren(ul, clear);
    }
    async function optimizeAll() {
      var yes = await askConfirm({ title: 'Otimizar o carrossel', confirmText: 'Otimizar',
        message: 'A IA vai revisar o texto de todos os slides, mantendo a ordem e as imagens. Dá para desfazer logo depois.' });
      if (!yes) return;
      await runAi('optimize', async function () {
        var res = await api.carApi('/' + encodeURIComponent(cid) + '/ai/optimize', { method: 'POST', json: {} });
        if (destroyed) return;
        if (!coversAll(doc(), res && res.slides)) { toast('A IA não devolveu o carrossel completo. Tente novamente.', 'error'); return; }
        var ok = commit(function (d) { return applyOptimize(d, res); });
        if (ok) { toast('Carrossel otimizado. Dá para desfazer.', 'success'); announce('Carrossel otimizado'); }
        else toast('A IA não mudou nada: o texto já estava bom.', '');
      });
    }

    /* ================================================================ */
    /* Aba LEGENDA                                                       */
    /* ================================================================ */
    function buildLegenda() {
      var pnl = el('div', { class: 'car-ppanel', role: 'tabpanel', id: 'car-ppanel-legenda', 'aria-labelledby': 'car-ptab-legenda', hidden: true });
      var lg = ui.lg = {};
      lg.note = hint(NO_KEY_MSG, 'is-warn'); lg.note.setAttribute('role', 'note');
      ui.capErr = el('p', { class: 'car-error', role: 'alert', hidden: true });
      var genBtns = el('div', { class: 'car-pn-btnrow', role: 'group', 'aria-label': 'Gerar legenda com IA' }, CAPTION_TONES.map(function (t) {
        return aiButton('cap:' + t[0], t[1], function () { genCaption(t[0]); }, { needsSlide: false, hintText: '' });
      }));
      lg.ta = el('textarea', { class: 'car-textarea car-pn-captionta', rows: '9', maxlength: String(LIMITS.caption), placeholder: 'Escreva a legenda ou gere com IA' });
      on(lg.ta, 'input', function () {
        var v = lg.ta.value;
        commit(function (d) { d.caption = v; }, { coalesceKey: 'caption', source: 'panel' });
      });
      lg.count = el('span', { class: 'car-help', 'aria-live': 'off' });
      lg.chips = el('ul', { class: 'car-pn-chips', 'aria-label': 'Hashtags' });
      lg.tagInput = el('input', { type: 'text', class: 'car-input', maxlength: '40', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false',
        placeholder: 'nova hashtag' });
      lg.tagAdd = btn('Adicionar', '', function () { addTag(); });
      on(lg.tagInput, 'keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); addTag(); } });
      lg.tagCount = el('span', { class: 'car-help' });
      lg.copy = btn('Copiar legenda', 'car-btn-primary', function () { copyCaption(); });
      lg.saved = el('span', { class: 'car-pn-saved', role: 'status' });

      pnl.append(
        lg.note, ui.capErr,
        section('Gerar com IA', [el('div', { class: 'car-help', text: 'Escolha o estilo. O texto novo substitui a legenda atual — dá para desfazer.' }), genBtns]),
        section('Legenda', [field('Texto da legenda', lg.ta), lg.count]),
        section('Hashtags', [lg.chips,
          el('div', { class: 'car-field' }, [el('label', { class: 'car-label', for: (lg.tagInput.id = uid('car-pn-f')), text: 'Adicionar hashtag' }),
            el('div', { class: 'car-pn-tagrow' }, [lg.tagInput, lg.tagAdd])]),
          lg.tagCount]),
        el('div', { class: 'car-pn-footrow' }, [lg.copy, lg.saved])
      );

      addUpdater(function () {
        var d = doc();
        lg.note.hidden = hasKey();
        put(lg.ta, d.caption || '');
        lg.count.textContent = captionCountText((d.caption || '').length);
        lg.count.classList.toggle('is-warn', (d.caption || '').length > IG_CAPTION_LIMIT);
        var tags = normalizeHashtags(d.hashtags, 60);
        var sig = tags.join(',');
        if (P.lastTags !== sig) { P.lastTags = sig; renderTags(tags); }
        lg.tagCount.textContent = tags.length + ' de ' + MAX_HASHTAGS + ' hashtags';
        var full = tags.length >= MAX_HASHTAGS;
        lg.tagAdd.setAttribute('aria-disabled', String(full));
        lg.tagInput.title = full ? 'Limite de ' + MAX_HASHTAGS + ' hashtags: remova uma para adicionar outra.' : '';
        lg.copy.disabled = !(d.caption || tags.length);
        refreshSaved();
      });
      return pnl;
    }
    function renderTags(tags) {
      var lg = ui.lg;
      if (!tags.length) { lg.chips.replaceChildren(el('li', { class: 'car-help', text: 'Nenhuma hashtag ainda.' })); return; }
      lg.chips.replaceChildren.apply(lg.chips, tags.map(function (t) {
        var b = el('button', { type: 'button', class: 'car-pn-chip', 'aria-label': 'Remover a hashtag ' + t }, [
          el('span', { text: '#' + t }), el('span', { class: 'car-pn-chip-x', 'aria-hidden': 'true', text: '×' })]);
        on(b, 'click', function () {
          var cur = normalizeHashtags(doc().hashtags, 60);
          var next = removeHashtag(cur, t);
          commit(function (d) { d.hashtags = next; });
          announce('Hashtag #' + t + ' removida');
          try { lg.tagInput.focus(); } catch (e) { /* ok */ }
        });
        return el('li', null, [b]);
      }));
    }
    function addTag() {
      var lg = ui.lg;
      var cur = normalizeHashtags(doc().hashtags, 60);
      var r = addHashtags(cur, lg.tagInput.value);
      if (!r.added) {
        toast(r.reason === 'limite' ? 'Máximo de ' + MAX_HASHTAGS + ' hashtags: remova uma antes.' :
          r.reason === 'repetida' ? 'Essa hashtag já está na lista.' : 'Digite uma hashtag (letras e números).', 'error');
        return;
      }
      lg.tagInput.value = '';
      commit(function (d) { d.hashtags = r.list; });
      announce('Hashtag adicionada');
    }
    async function copyCaption() {
      var d = doc();
      var text = captionForCopy(d.caption, normalizeHashtags(d.hashtags, 60));
      if (!text) return;
      var ok = await copyText(text);
      if (ok) { toast('Legenda copiada.', 'success'); announce('Legenda copiada'); }
      else { ui.lg.ta.focus(); ui.lg.ta.select(); toast('Não consegui copiar sozinho. O texto está selecionado: use Ctrl+C.', 'error'); }
    }
    function savedText() {
      var s = st();
      if (s.conflict || s.failed) return ['Não salvo: veja o aviso no topo do editor', 'is-bad'];
      if (s.saving || s.dirty) return ['Salvando…', 'is-wait'];
      return ['Salvo no carrossel', 'is-ok'];
    }
    function refreshSaved() {
      if (!ui.lg) return;
      var t = savedText();
      if (ui.lg.saved.textContent !== t[0]) ui.lg.saved.textContent = t[0];
      ui.lg.saved.className = 'car-pn-saved ' + t[1];
    }
    async function genCaption(tone) {
      await runAi('cap:' + tone, async function () {
        var res = await api.carApi('/' + encodeURIComponent(cid) + '/ai/caption', { method: 'POST', json: { tone: tone } });
        if (destroyed) return;
        var ok = commit(function (d) { return applyCaption(d, res.caption, res.hashtags); });
        toast(ok ? 'Legenda gerada e salva no carrossel. Dá para desfazer.' : 'A IA devolveu a mesma legenda.', ok ? 'success' : '');
        if (ok) announce('Legenda gerada');
      }, function (e, msg) {
        if (!isNeedHandleError(e)) return false;
        // falta o @: mostra a mensagem do servidor e leva a pessoa ao campo
        ui.capErr.textContent = msg; ui.capErr.hidden = false;
        toast(msg, 'error');
        selectTab('conteudo', {});
        if (ui.acct) ui.acct.open = true;
        setTimeout(function () { try { ui.handleInput.focus(); ui.handleInput.scrollIntoView({ block: 'center' }); } catch (x) { /* ok */ } }, 30);
        return true;
      });
    }

    /* ================================================================ */
    /* Score do carrossel (diálogo)                                      */
    /* ================================================================ */
    function openScore() {
      if (P.scoreDlg) return;
      var id = uid('car-score-ov');
      var title = el('h2', { class: 'modal-title', id: id + '-t', tabindex: '-1', text: 'Score do carrossel' });
      var closeB = el('button', { type: 'button', class: 'modal-close car-score-close', 'aria-label': 'Fechar o score' }, [el('span', { 'aria-hidden': 'true', text: '×' })]);
      var body = el('div', { class: 'modal-body car-score-body' });
      var foot = el('div', { class: 'car-score-foot' });
      var modal = el('div', { class: 'modal car-score-modal' }, [el('div', { class: 'modal-head' }, [title, closeB]), body, foot]);
      var overlay = el('div', { class: 'overlay open car-score-ov', id: id, role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': id + '-t' }, [modal]);
      var dlg = P.scoreDlg = { id: id, overlay: overlay, body: body, foot: foot, busy: false, err: null };

      function close() {
        if (P.scoreDlg !== dlg) return;
        P.scoreDlg = null;
        if (typeof detachFocusTrap === 'function') detachFocusTrap(id);
        overlay.remove();
      }
      dlg.close = close;
      on(closeB, 'click', close);
      on(overlay, 'click', function (ev) { if (ev.target === overlay) close(); });
      on(overlay, 'keydown', function (ev) {
        if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); }
        else if (ev.key === 'Tab' && typeof attachFocusTrap !== 'function') {
          var f = overlay.querySelectorAll('button:not([disabled])');
          if (!f.length) return;
          var first = f[0], last = f[f.length - 1];
          if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
          else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
        }
      });
      document.body.appendChild(overlay);
      if (typeof attachFocusTrap === 'function') attachFocusTrap(id);
      renderScore();
      try { title.focus(); } catch (e) { /* ok */ }
    }
    function renderScore() {
      var dlg = P.scoreDlg; if (!dlg) return;
      var score = doc().score;
      var bars = scoreBars(score);
      var kids = [];
      if (bars) {
        var avg = scoreAverage(score);
        kids.push(el('div', { class: 'car-score-avg' }, [
          el('span', { class: 'car-score-avgn', text: String(avg) }),
          el('span', { class: 'car-score-avgl', text: 'de 100 — nota geral: ' + scoreLevel(avg) })
        ]));
        var list = el('ul', { class: 'car-score-list' });
        bars.forEach(function (b) {
          var lid = uid('car-score-l');
          var fill = el('span', { class: 'car-meter-fill is-' + (b.value >= 75 ? 'alto' : b.value >= 50 ? 'medio' : 'baixo') });
          fill.style.width = b.value + '%';
          var meter = el('div', { class: 'car-meter', role: 'meter', 'aria-labelledby': lid, 'aria-valuemin': '0', 'aria-valuemax': '100',
            'aria-valuenow': String(b.value), 'aria-valuetext': scoreValueText(b.value) }, [fill]);
          list.appendChild(el('li', { class: 'car-score-row' }, [el('span', { class: 'car-score-name', id: lid, text: b.label }), meter,
            el('span', { class: 'car-score-n', 'aria-hidden': 'true', text: String(b.value) })]));
        });
        kids.push(list);
        if (score.comentario) kids.push(el('p', { class: 'car-score-comment', text: score.comentario }));
      } else {
        kids.push(el('p', { class: 'car-score-empty', text: 'Este carrossel ainda não tem nota. Isso acontece quando ele foi criado sem IA (modo manual). ' +
          'Calcule agora: a IA avalia gancho, clareza, curiosidade, valor e chamada para ação.' }));
      }
      if (!hasKey()) kids.push(hint(NO_KEY_MSG, 'is-warn'));
      if (dlg.err) kids.push(el('p', { class: 'car-error', role: 'alert', text: dlg.err }));
      dlg.body.replaceChildren.apply(dlg.body, kids);
      var re = btn(bars ? 'Recalcular' : 'Calcular score', 'car-btn-primary', function () { recalcScore(); });
      re.setAttribute('aria-disabled', String(!hasKey() || dlg.busy));
      re.setAttribute('aria-busy', String(dlg.busy));
      if (!hasKey()) re.title = NO_KEY_MSG;
      if (dlg.busy) setBusyLabel(re, true, 'Calculando…');
      var close = btn('Fechar', '', function () { dlg.close(); });
      dlg.foot.replaceChildren(re, close);
      dlg.recalc = re;
    }
    async function recalcScore() {
      var dlg = P.scoreDlg;
      if (!dlg || dlg.busy) return;
      if (!hasKey()) { toast(NO_KEY_MSG, 'error'); return; }
      dlg.busy = true; dlg.err = null; renderScore();
      try { dlg.recalc.focus(); } catch (e) { /* ok */ }
      try {
        var okFlush = await api.flush();
        if (!okFlush) { toast('Salve as alterações antes de calcular (há um erro de salvamento).', 'error'); return; }
        var res = await api.carApi('/' + encodeURIComponent(cid) + '/ai/score', { method: 'POST', json: {} });
        if (destroyed) return;
        // a rota GRAVA a nota: atualizamos o documento local (sem zerar o desfazer) e a versão do servidor
        var s = st();
        s.doc.score = { gancho: res.gancho, clareza: res.clareza, curiosidade: res.curiosidade, valor: res.valor, cta: res.cta, comentario: res.comentario || '' };
        if (typeof res.version === 'number' && !s.dirty && !s.saving) { s.version = res.version; s.doc.version = res.version; }
        announce('Score calculado: nota geral ' + scoreAverage(s.doc.score));
        toast('Score atualizado.', 'success');
      } catch (e) {
        if (destroyed) return;
        dlg.err = aiErrorMessage(e);
        toast(dlg.err, 'error');
      } finally {
        dlg.busy = false;
        if (!destroyed && P.scoreDlg === dlg) { renderScore(); try { dlg.recalc.focus(); } catch (e) { /* ok */ } }
      }
    }

    /* ================================================================ */
    /* Abas                                                              */
    /* ================================================================ */
    function selectTab(name, o) {
      o = o || {};
      P.tab = name;
      TABS.forEach(function (t) {
        var tb = document.getElementById('car-ptab-' + t[0]);
        var pn = document.getElementById('car-ppanel-' + t[0]);
        var on_ = t[0] === name;
        if (tb) { tb.setAttribute('aria-selected', String(on_)); tb.tabIndex = on_ ? 0 : -1; }
        if (pn) pn.hidden = !on_;
      });
      if (o.focus) { var tb2 = document.getElementById('car-ptab-' + name); if (tb2) tb2.focus(); }
      sync();
    }
    function tabKey(ev) {
      if (typeof onTablistKey === 'function') { onTablistKey(ev, 'car-panel'); return; }
      var ids = TABS.map(function (t) { return 'car-ptab-' + t[0]; });
      var i = ids.indexOf(ev.currentTarget.id), n = -1;
      if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') n = (i + 1) % ids.length;
      else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') n = (i - 1 + ids.length) % ids.length;
      else if (ev.key === 'Home') n = 0; else if (ev.key === 'End') n = ids.length - 1;
      if (n < 0) return;
      ev.preventDefault();
      var t = document.getElementById(ids[n]); t.focus(); t.click();
    }

    /* ---------------------------- arranque / saída ---------------------------- */
    this.start = function () {
      ui.live = el('div', { class: 'car-sr-only', role: 'status', 'aria-live': 'polite' });
      ui.tabs = el('div', { class: 'car-ptabs', role: 'tablist', 'aria-label': 'Painel do slide' });
      TABS.forEach(function (t, i) {
        var b = el('button', { type: 'button', class: 'car-ptab', role: 'tab', id: 'car-ptab-' + t[0], 'aria-selected': String(i === 0),
          'aria-controls': 'car-ppanel-' + t[0], tabindex: i === 0 ? '0' : '-1', text: t[1] });
        on(b, 'click', function () { selectTab(t[0], {}); });
        on(b, 'keydown', tabKey);
        ui.tabs.appendChild(b);
      });
      var pConteudo = buildConteudo(), pDesign = buildDesign(), pIA = buildIA(), pLegenda = buildLegenda();
      rootEl.replaceChildren(ui.tabs, ui.live, pConteudo, pDesign, pIA, pLegenda);
      unsub = api.onChange(function () { sync(); });
      // "Salvo no carrossel" acompanha o indicador do editor (que muda sem emitir evento)
      var ind = rootEl.closest('.car-ed') && rootEl.closest('.car-ed').querySelector('.car-ed-save');
      if (ind && typeof MutationObserver === 'function') {
        var mo = new MutationObserver(function () { refreshSaved(); });
        mo.observe(ind, { attributes: true, childList: true, characterData: true, subtree: true });
        observers.push(mo);
      } else {
        ui.savedTimer = setInterval(refreshSaved, 700);
      }
      api.openScore = openScore;   // habilita o botão "Score do carrossel"
      refreshBusy();
      sync();
    };

    this.destroy = function () {
      destroyed = true;
      if (unsub) { try { unsub(); } catch (e) { /* ok */ } unsub = null; }
      if (P.scoreDlg) { try { P.scoreDlg.close(); } catch (e) { /* ok */ } }
      observers.forEach(function (o) { o.disconnect(); });
      if (ui.savedTimer) clearInterval(ui.savedTimer);
      listeners.forEach(function (l) { l[0].removeEventListener(l[1], l[2], l[3]); });
      listeners = []; updaters = [];
      try { api.setStatusBanner(''); } catch (e) { /* ok */ }
      try { if (api.openScore === openScore) api.openScore = null; } catch (e) { /* ok */ }
    };
  }

  window.CarEditorPanels = { mount: mount, unmount: unmount, pure: pure };

  /* ================================================================== */
  /* 3. Vista compartilhada (#car-share-root)                           */
  /* ================================================================== */
  var shareCur = null;
  function shareMount(rootEl, params) {
    if (shareCur) { try { shareCur.destroy(); } catch (e) { /* ok */ } shareCur = null; }
    var v = new ShareView(rootEl, params || {});
    shareCur = v;
    return v.start();
  }
  function shareUnmount() { if (shareCur) { var c = shareCur; shareCur = null; c.destroy(); } }

  function ShareView(rootEl, params) {
    var token = String(params.token || '');
    var doc = null, cfg = null, idx = 0, destroyed = false, ro = null, ui = {}, listeners = [], busy = {}, stageW = 0;

    function on(t, type, fn, o) { t.addEventListener(type, fn, o); listeners.push([t, type, fn, o]); }
    function isAdmin() { return typeof _me !== 'undefined' && !!(_me && _me.is_admin); }
    function assetUrl(name) { return carAssetUrl(doc && doc.id, name, token); }
    function styleObj() { return (cfg && cfg.styles && cfg.styles[doc.style]) || doc.style; }
    function fmtDims() {
      var f = (cfg && cfg.formats && cfg.formats[doc.format]) || null;
      if (f) return { w: f.w, h: f.h, label: f.label || doc.format };
      var b = root.CarouselSlide.FORMATS[doc.format] || [1080, 1350];
      return { w: b[0], h: b[1], label: doc.format || '4:5' };
    }
    function ctxFor(i) {
      return { style: styleObj(), styleName: doc.style, format: doc.format, index: i, total: doc.slides.length,
        identity: doc.identity || {}, collab: doc.collab || {}, assetUrl: assetUrl, editable: false };
    }

    this.start = async function () {
      rootEl.replaceChildren(el('div', { class: 'car-loading', role: 'status' }, [
        el('span', { class: 'car-spinner', 'aria-hidden': 'true' }), 'Abrindo o carrossel compartilhado…']));
      try {
        doc = await carApi('/api/carousel-share/' + encodeURIComponent(token));
      } catch (e) {
        if (!destroyed) showError(e);
        return;
      }
      if (destroyed) return;
      if (!doc || !Array.isArray(doc.slides) || !doc.slides.length) {
        showError(new Error('Este carrossel não tem slides para mostrar.')); return;
      }
      if (!root.CarouselSlide) { showError(new Error('carousel-slide.js não carregou.')); return; }
      if (isAdmin()) { try { cfg = await carConfig(); } catch (e) { cfg = null; } }
      if (destroyed) return;
      build();
      select(0, false);
    };

    function showError(e) {
      var invalid = e && e.status === 404;
      var back = el('a', { class: 'car-btn', href: '/', text: isAdmin() ? 'Ir para o app' : 'Abrir o app' });
      var kids = [
        el('h1', { class: 'car-title', tabindex: '-1', 'data-car-focus': '', text: invalid ? 'Link inválido ou desativado' : 'Não consegui abrir o carrossel' }),
        el('p', { class: 'car-error', role: 'alert', text: invalid
          ? 'Este link não existe mais ou foi desligado por quem compartilhou. Peça um link novo.'
          : ((e && e.message) || 'Erro desconhecido.') })
      ];
      var row = el('div', { class: 'car-row car-sv-errrow' });
      if (!invalid) row.appendChild(el('button', { type: 'button', class: 'car-btn', text: 'Tentar de novo', onclick: function () { start2(); } }));
      row.appendChild(back);
      if (isAdmin()) row.appendChild(el('button', { type: 'button', class: 'car-btn car-btn-ghost', text: 'Meus carrosséis',
        onclick: function () { switchCarouselView('lista'); } }));
      kids.push(row);
      rootEl.replaceChildren(el('div', { class: 'car-sv-error' }, kids));
    }
    var self = this;
    function start2() { self.start(); }

    function build() {
      var dims = fmtDims();
      ui.title = el('h1', { class: 'car-title', tabindex: '-1', 'data-car-focus': '', text: doc.title || 'Carrossel sem título' });
      ui.sub = el('p', { class: 'car-subtitle', text: 'Somente leitura · ' + doc.slides.length + (doc.slides.length === 1 ? ' slide' : ' slides') + ' · ' + dims.label });
      ui.zip = el('button', { type: 'button', class: 'car-btn car-btn-primary', 'aria-describedby': 'car-sv-zip-hint' },
        [el('span', { class: 'car-pn-lbl', text: 'Baixar .zip' })]);
      on(ui.zip, 'click', function () { download(); });
      ui.zipHint = el('p', { class: 'car-help car-sv-hint', id: 'car-sv-zip-hint' });
      var actions = el('div', { class: 'car-header-actions' }, [ui.zip]);
      if (isAdmin()) {
        ui.dup = el('button', { type: 'button', class: 'car-btn' }, [el('span', { class: 'car-pn-lbl', text: 'Duplicar para mim' })]);
        on(ui.dup, 'click', function () { duplicate(); });
        actions.appendChild(ui.dup);
      }
      var renderOk = !cfg || !cfg.render || cfg.render.ok !== false;
      if (!renderOk) {
        var reason = (cfg.render && cfg.render.reason) || 'A exportação de imagens não está disponível.';
        ui.zip.setAttribute('aria-disabled', 'true'); ui.zip.title = reason; ui.zipHint.textContent = reason;
      } else { ui.zipHint.hidden = true; }
      ui.live = el('div', { class: 'car-sr-only', role: 'status', 'aria-live': 'polite' });

      var head = el('div', { class: 'car-header' }, [el('div', { class: 'car-header-text' }, [ui.title, ui.sub]), actions]);

      ui.list = el('ol', { class: 'car-ed-slidelist', 'aria-label': 'Slides do carrossel' });
      ui.items = doc.slides.map(function (sl, i) {
        var thumb = el('span', { class: 'car-ed-thumb', 'aria-hidden': 'true' });
        try {
          root.CarouselSlide.mountScaled(thumb, sl, ctxFor(i), 56);
          var inner = thumb.querySelector('[role="img"]');
          if (inner) { inner.removeAttribute('role'); inner.removeAttribute('aria-label'); }
        } catch (e) { console.error('thumb', e); }
        var kindLabels = (cfg && cfg.labels && cfg.labels.kinds) || {};
        var first = String(sl.title || '').split('\n').filter(function (x) { return x.trim(); })[0] || '(sem título)';
        var b = el('button', { type: 'button', class: 'car-slide-item car-ed-item', 'data-slide-idx': String(i), tabindex: '-1' }, [
          thumb, el('span', { class: 'car-ed-itemtext' }, [
            el('span', { class: 'car-ed-itemkind', text: (i + 1) + '. ' + (kindLabels[sl.kind] || sl.kind || 'Slide') }),
            el('span', { class: 'car-ed-itemtitle', text: first })])]);
        b.setAttribute('aria-label', (i + 1) + '. ' + (kindLabels[sl.kind] || sl.kind || 'Slide') + ': ' + first);
        on(b, 'click', function () { select(i, false); });
        ui.list.appendChild(el('li', { class: 'car-ed-li' }, [b]));
        return b;
      });
      on(ui.list, 'keydown', function (ev) {
        var k = ev.key, n = doc.slides.length, j = idx;
        if (k === 'ArrowDown' || k === 'ArrowRight') j = Math.min(n - 1, idx + 1);
        else if (k === 'ArrowUp' || k === 'ArrowLeft') j = Math.max(0, idx - 1);
        else if (k === 'Home') j = 0; else if (k === 'End') j = n - 1; else return;
        ev.preventDefault();
        select(j, true);
      });

      ui.canvas = el('div', { class: 'car-stage-canvas car-sv-canvas' });
      ui.prev = el('button', { type: 'button', class: 'car-btn', text: 'Anterior', 'aria-label': 'Slide anterior' });
      ui.next = el('button', { type: 'button', class: 'car-btn', text: 'Próximo', 'aria-label': 'Próximo slide' });
      ui.count = el('span', { class: 'car-sv-count', 'aria-hidden': 'true' });
      on(ui.prev, 'click', function () { select(idx - 1, false); });
      on(ui.next, 'click', function () { select(idx + 1, false); });
      var nav = el('div', { class: 'car-sv-nav' }, [ui.prev, ui.count, ui.next]);
      var stage = el('div', { class: 'car-stage car-sv-stage' }, [ui.canvas, nav]);
      var body = el('div', { class: 'car-sv-body' }, [el('div', { class: 'car-slides car-ed-left car-sv-left' }, [ui.list]), stage]);

      var kids = [head, ui.zipHint, body];
      var tags = Array.isArray(doc.hashtags) ? doc.hashtags.filter(Boolean) : [];
      if (doc.caption || tags.length) {
        var cap = el('section', { class: 'car-pn-sec car-sv-cap', 'aria-labelledby': 'car-sv-cap-h' }, [
          el('h2', { class: 'car-pn-h', id: 'car-sv-cap-h', text: 'Legenda' }),
          el('p', { class: 'car-sv-captext', text: doc.caption || '' }),
          tags.length ? el('p', { class: 'car-sv-tags', text: tags.map(function (t) { return '#' + t; }).join(' ') }) : null
        ]);
        kids.push(cap);
      }
      rootEl.replaceChildren(el('div', { class: 'car-sv' }, kids), ui.live);

      if (typeof ResizeObserver === 'function') {
        ro = new ResizeObserver(function () { if (stageWidth() !== stageW) renderStage(); });
        ro.observe(ui.canvas);
      }
      on(window, 'resize', function () { if (stageWidth() !== stageW) renderStage(); });
    }

    function stageWidth() {
      var d = fmtDims();
      var availW = ui.canvas.clientWidth || 340;
      var availH = Math.max(420, Math.min(900, window.innerHeight - 200));
      return Math.max(160, Math.floor(Math.min(availW, availH * d.w / d.h)));
    }
    function renderStage() {
      var w = stageWidth();
      stageW = w;
      try { root.CarouselSlide.mountScaled(ui.canvas, doc.slides[idx], ctxFor(idx), w); }
      catch (e) { console.error('stage', e); ui.canvas.replaceChildren(el('p', { class: 'car-error', text: 'Não consegui desenhar este slide.' })); }
    }
    function select(i, focusItem) {
      var n = doc.slides.length;
      if (i < 0 || i >= n) return;
      idx = i;
      ui.items.forEach(function (b, k) {
        b.setAttribute('aria-current', k === i ? 'true' : 'false');
        b.classList.toggle('is-active', k === i);
        b.tabIndex = k === i ? 0 : -1;
      });
      ui.prev.disabled = i === 0; ui.next.disabled = i === n - 1;
      ui.count.textContent = (i + 1) + ' / ' + n;
      renderStage();
      if (focusItem) ui.items[i].focus();
      ui.live.textContent = '';
      var lv = ui.live;
      setTimeout(function () { lv.textContent = 'Slide ' + (i + 1) + ' de ' + n; }, 30);
    }

    async function download() {
      if (busy.zip) return;
      if (ui.zip.getAttribute('aria-disabled') === 'true') { toast(ui.zipHint.textContent || 'A exportação não está disponível.', 'error'); return; }
      busy.zip = true;
      ui.zip.setAttribute('aria-busy', 'true'); setBusyLabel(ui.zip, true, 'Exportando…');
      try {
        var res = await carApi('/api/carousel-share/' + encodeURIComponent(token) + '/export?fmt=jpg', { raw: true });
        var blob = await res.blob();
        var name = parseFilename(res.headers.get('content-disposition'), 'carrossel.zip');
        downloadBlob(blob, name);
        toast('Download iniciado: ' + name, 'success');
        if (ui.live) ui.live.textContent = 'Download iniciado';
      } catch (e) {
        if (!destroyed) toast('Não consegui baixar: ' + ((e && e.message) || 'erro desconhecido'), 'error');
      } finally {
        busy.zip = false;
        if (!destroyed) { ui.zip.removeAttribute('aria-busy'); setBusyLabel(ui.zip, false); }
      }
    }
    async function duplicate() {
      if (busy.dup) return;
      busy.dup = true;
      ui.dup.setAttribute('aria-busy', 'true'); setBusyLabel(ui.dup, true, 'Duplicando…');
      try {
        var r = await carApi('/api/carousel-share/' + encodeURIComponent(token) + '/copy', { method: 'POST', json: {} });
        toast('Cópia criada na sua lista.', 'success');
        if (!destroyed) await switchCarouselView('editor', { id: r.id });
      } catch (e) {
        if (!destroyed) toast('Não consegui duplicar: ' + ((e && e.message) || 'erro desconhecido'), 'error');
      } finally {
        busy.dup = false;
        if (!destroyed && ui.dup) { ui.dup.removeAttribute('aria-busy'); setBusyLabel(ui.dup, false); }
      }
    }

    this.destroy = function () {
      destroyed = true;
      if (ro) ro.disconnect();
      listeners.forEach(function (l) { l[0].removeEventListener(l[1], l[2], l[3]); });
      listeners = [];
    };
  }

  if (window.CarCore) window.CarCore.register('share', { mount: shareMount, unmount: shareUnmount });
})(typeof window !== 'undefined' ? window : undefined);
