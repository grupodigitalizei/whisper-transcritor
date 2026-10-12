/*
 * carousel-editor-panels.js — EDITOR, parte 2 (v2, handoff §4.3/§4.4):
 *   • painel direito com 5 abas: Slide · Design · IA · Legenda · Fonte;
 *   • vista compartilhada (/c/<token>), registrada como CarCore.register('share', ...).
 *
 * Duas camadas:
 *   1) funções PURAS (aplicar resultado da IA, hashtags, legenda, busca na transcrição, metadados
 *      da fonte) — saem por module.exports para os testes em Node;
 *   2) a tela: CarEditorPanels.mount(panelRoot, api) — `api` é o que carousel-editor.js entrega.
 *
 * Toda alteração passa por api.commit (desfazer/refazer + salvamento automático).
 * SEGURANÇA: texto de usuário só por textContent/value, nunca innerHTML.
 */
(function (root) {
  'use strict';

  /* ================================================================== */
  /* 1. Funções puras                                                   */
  /* ================================================================== */

  var LIMITS = { title: 300, body: 2000, highlight: 300, image_prompt: 1000, doc_title: 200, caption: 2200 };
  var MAX_HASHTAGS = 5;
  var MAX_INSTRUCTION = 500;
  var TONE_ORDER = ['viral', 'emocional', 'educativo', 'autoridade', 'curioso', 'direto', 'simples', 'persuasivo'];
  var TONE_LABELS = { viral: 'Viral', emocional: 'Emocional', educativo: 'Educativo', autoridade: 'Autoridade',
                      curioso: 'Curioso', direto: 'Direto', simples: 'Simples', persuasivo: 'Persuasivo' };
  var AI_ACTIONS = [
    ['regenerar', 'Reescrever slide', 'Escreve este slide do zero'],
    ['melhorar', 'Melhorar o texto', 'Mais claro e mais forte'],
    ['gancho', 'Outro gancho', 'Nova primeira frase'],
    ['encurtar', 'Encurtar', 'O mesmo, com menos palavras'],
    ['viral', 'Mais impacto', 'Curiosidade e tensão']
  ];
  var CAPTION_MODES = [['curta', 'Curta'], ['historia', 'História'], ['direta', 'Direta']];
  var LANGUAGES = [
    { code: 'pt-BR', label: 'Português (Brasil)', name: 'português do Brasil' },
    { code: 'en', label: 'Inglês', name: 'inglês' },
    { code: 'es', label: 'Espanhol', name: 'espanhol' }
  ];
  var PHOTO_MODES = [['half', 'Em cima'], ['bottom', 'Embaixo'], ['card', 'Cartão'], ['full', 'Tela cheia'], ['none', 'Sem foto']];
  var ALIGNS = [['left', 'Esquerda'], ['center', 'Centro'], ['right', 'Direita']];
  var SLIDERS = [
    ['titleSize', 'Tamanho do título', 40, 140, 2, 'px'],
    ['bodySize', 'Tamanho do texto', 20, 64, 1, 'px'],
    ['gap', 'Espaço entre blocos', 0, 80, 2, 'px']
  ];
  var COLORS = [['bg', 'Fundo'], ['fg', 'Texto'], ['accent', 'Destaque']];
  var SOURCE_TYPE = { link: 'Link', video: 'Vídeo enviado', audio: 'Áudio gravado', text: 'Texto colado', photos: 'Fotos',
                      shared_copy: 'Cópia de link compartilhado' };

  function clone(v) { return v === undefined ? v : JSON.parse(JSON.stringify(v)); }
  function cut(s, n) { s = String(s == null ? '' : s); return s.length > n ? s.slice(0, n) : s; }
  function findSlide(doc, id) {
    var list = (doc && doc.slides) || [];
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }
  function normHex(c) {
    var m = /^#?([0-9a-fA-F]{6})$/.exec(String(c == null ? '' : c).trim());
    return m ? '#' + m[1].toLowerCase() : null;
  }

  // ── resultado da IA (cada um vira UM passo de desfazer) ─────────────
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
  // Otimizar/tom: textos por id (o servidor mantém ordem e imagens).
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
  function buildRewriteBody(sid, action, tone, instruction) {
    if (!sid) throw new Error('Selecione um slide.');
    var body = { slide_id: sid, action: action };
    if (action === 'tom') {
      if (TONE_ORDER.indexOf(tone) < 0) throw new Error('Tom inválido.');
      body.tone = tone;
    } else if (action === 'livre') {
      var t = String(instruction == null ? '' : instruction).trim();
      if (!t) throw new Error('Escreva o pedido para a IA.');
      if (t.length > MAX_INSTRUCTION) throw new Error('O pedido passa de ' + MAX_INSTRUCTION + ' caracteres.');
      body.instruction = t;
    }
    return body;
  }

  // ── legenda / hashtags (mesma regra do servidor) ────────────────────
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
  // reason: 'vazia' | 'repetida' | 'limite'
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
  function removeHashtag(list, tag) { return (list || []).filter(function (t) { return t !== tag; }); }
  function applyCaption(doc, caption, hashtags) {
    doc.caption = cut(String(caption == null ? '' : caption).trim(), LIMITS.caption);
    doc.hashtags = normalizeHashtags(hashtags, MAX_HASHTAGS);
    return true;
  }
  function captionForCopy(caption, hashtags) {
    var tags = (hashtags || []).map(function (t) { return '#' + t; }).join(' ');
    return [String(caption || '').trim(), tags].filter(Boolean).join('\n\n');
  }
  function thousands(n) { return String(n || 0).replace(/\B(?=(\d{3})+(?!\d))/g, '.'); }

  // ── fonte ───────────────────────────────────────────────────────────
  function mmss(sec) {
    sec = Math.max(0, Number(sec) || 0);
    return Math.floor(sec / 60) + ':' + String(Math.round(sec % 60)).padStart(2, '0');
  }
  // Trecho com a busca destacada: {pre, mid, post} ou null se não casa.
  function matchSegment(text, q) {
    text = String(text || '');
    q = String(q || '').trim().toLowerCase();
    if (!q) return { pre: text, mid: '', post: '' };
    var i = text.toLowerCase().indexOf(q);
    if (i < 0) return null;
    return { pre: text.slice(0, i), mid: text.slice(i, i + q.length), post: text.slice(i + q.length) };
  }
  function transcriptText(segments, fallback) {
    if (segments && segments.length) return segments.map(function (s) { return '[' + mmss(s.start) + '] ' + s.text; }).join('\n');
    return String(fallback || '');
  }
  function fmtDate(ts) {
    if (!ts) return '—';
    var d = new Date(typeof ts === 'number' && ts < 1e12 ? ts * 1000 : ts);
    if (isNaN(d.getTime())) return '—';
    var meses = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
    return d.getDate() + ' ' + meses[d.getMonth()] + ' ' + d.getFullYear() + ', ' +
      String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  }
  function fmtSize(b) {
    b = Number(b) || 0;
    if (b >= 1024 * 1024) return (b / 1024 / 1024).toFixed(1).replace('.', ',') + ' MB';
    if (b >= 1024) return Math.round(b / 1024) + ' KB';
    return b + ' B';
  }
  function sourceMeta(src) {
    src = src || {};
    var when = fmtDate(src.imported_at);
    var t = src.type || 'text';
    if (t === 'link') return [['Plataforma', src.platform || 'Link'], ['Perfil original', src.original_author ? '@' + String(src.original_author).replace(/^@/, '') : '—'],
      ['Duração', src.duration_sec ? mmss(src.duration_sec) : '—'], ['Importado em', when]];
    if (t === 'video') return [['Arquivo', src.file_name || '—'], ['Tamanho', src.file_size ? fmtSize(src.file_size) : '—'],
      ['Duração', src.duration_sec ? mmss(src.duration_sec) : '—'], ['Enviado em', when]];
    if (t === 'audio') return [['Gravação', 'Microfone do navegador'], ['Duração', src.duration_sec ? mmss(src.duration_sec) : '—'], ['Gravado em', when]];
    if (t === 'photos') return [['Fotos', String(src.photo_count || 0)], ['Enviadas em', when]];
    if (t === 'shared_copy') return [['Origem', 'Duplicado de um link de leitura (sem a fonte original)'], ['Copiado em', when]];
    return [['Tamanho', thousands(String(src.text || '').length || src.transcript_chars || 0) + ' caracteres'], ['Colado em', when]];
  }
  function langName(code) {
    var c = String(code || '').toLowerCase();
    if (c.indexOf('pt') === 0) return 'Português';
    if (c.indexOf('en') === 0) return 'Inglês';
    if (c.indexOf('es') === 0) return 'Espanhol';
    if (c === 'auto' || !c) return 'Detectado automaticamente';
    return code;
  }

  var pure = {
    LIMITS: LIMITS, MAX_HASHTAGS: MAX_HASHTAGS, MAX_INSTRUCTION: MAX_INSTRUCTION, TONE_ORDER: TONE_ORDER,
    TONE_LABELS: TONE_LABELS, AI_ACTIONS: AI_ACTIONS, CAPTION_MODES: CAPTION_MODES, LANGUAGES: LANGUAGES,
    PHOTO_MODES: PHOTO_MODES, ALIGNS: ALIGNS, SLIDERS: SLIDERS, COLORS: COLORS, SOURCE_TYPE: SOURCE_TYPE,
    normHex: normHex, applyRewrite: applyRewrite, applyTranslate: applyTranslate, applyOptimize: applyOptimize,
    applyCover: applyCover, coversAll: coversAll, buildRewriteBody: buildRewriteBody,
    normalizeHashtag: normalizeHashtag, normalizeHashtags: normalizeHashtags, addHashtags: addHashtags,
    removeHashtag: removeHashtag, applyCaption: applyCaption, captionForCopy: captionForCopy, thousands: thousands,
    mmss: mmss, matchSegment: matchSegment, transcriptText: transcriptText, sourceMeta: sourceMeta,
    fmtDate: fmtDate, fmtSize: fmtSize, langName: langName
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = pure;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;   // Node: só a parte pura

  /* ================================================================== */
  /* 2. Tela                                                            */
  /* ================================================================== */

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
  var uidN = 0;
  function uid(p) { uidN += 1; return (p || 'cvp') + '-' + uidN; }
  function sectionLabel(text) { return el('span', { class: 'cv-section-label', text: text }); }
  function spinnerIf(on) { return on ? el('span', { class: 'cv-spinner', 'aria-hidden': 'true' }) : null; }
  function initials(name) {
    var parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase();
  }
  function aiReady(api, block) {
    var stx = (api.config && api.config.ai_status) || {};
    return !stx[block] || stx[block].ok !== false;
  }
  function aiMissingMsg(api, block) {
    var nome = block === 'image' ? 'A IA de imagens' : 'A IA de texto';
    return api.role() === 'admin' ? nome + ' ainda não está configurada.' : nome + ' ainda não foi ativada pelo administrador.';
  }

  /* ---------------------------------------------------------------- */
  function Panels(rootEl, api) {
    var tab = 'slide';
    var tabs = [['slide', 'Slide'], ['design', 'Design'], ['ia', 'IA'], ['legenda', 'Legenda'], ['fonte', 'Fonte']];
    var ui = { tabBtns: {} };
    var covers = null;           // capas sugeridas (some ao trocar de slide)
    var coversFor = null;
    var instr = '';
    var newTag = '';
    var fonte = null, fonteErr = null, fonteLoading = false, srcQ = '';
    var copied = {};

    var tl = el('div', { class: 'cvp-tabs', role: 'tablist', 'aria-label': 'Painel do slide' });
    tabs.forEach(function (t, i) {
      var b = el('button', { type: 'button', role: 'tab', id: 'cvp-tab-' + t[0], 'aria-controls': 'cvp-body',
        class: 'cvp-tab', text: t[1], onclick: function () { setTab(t[0]); } });
      b.addEventListener('keydown', function (e) {
        var k = tabs.map(function (x) { return x[0]; }).indexOf(tab);
        if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
          e.preventDefault();
          var nk = (k + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
          setTab(tabs[nk][0]); ui.tabBtns[tabs[nk][0]].focus();
        }
      });
      ui.tabBtns[t[0]] = b;
      tl.appendChild(b);
    });
    var body = el('div', { class: 'cvp-body', id: 'cvp-body', role: 'tabpanel' });
    rootEl.replaceChildren(tl, body);

    function setTab(t) {
      if (!ui.tabBtns[t]) return;
      tab = t;
      render();
      body.scrollTop = 0;
    }

    function render() {
      Object.keys(ui.tabBtns).forEach(function (k) {
        var on = k === tab;
        ui.tabBtns[k].setAttribute('aria-selected', on ? 'true' : 'false');
        ui.tabBtns[k].tabIndex = on ? 0 : -1;
      });
      body.setAttribute('aria-labelledby', 'cvp-tab-' + tab);
      var keepFocus = document.activeElement && body.contains(document.activeElement) ? document.activeElement.getAttribute('data-k') : null;
      var s = api.slide();
      if (coversFor !== null && coversFor !== (api.doc.slides[0] && api.doc.slides[0].id)) { covers = null; coversFor = null; }
      var content;
      if (tab === 'slide') content = s ? slideTab(s) : null;
      else if (tab === 'design') content = designTab(s);
      else if (tab === 'ia') content = iaTab(s);
      else if (tab === 'legenda') content = legendaTab();
      else content = fonteTab(s);
      body.replaceChildren(content || el('p', { class: 'cv-help', text: 'Selecione um slide.' }));
      if (keepFocus) {
        var again = body.querySelector('[data-k="' + keepFocus + '"]');
        if (again && again.focus) { try { again.focus({ preventScroll: true }); } catch (e) { again.focus(); } }
      }
    }

    /* ---------------- aba Slide ---------------- */
    function slideTab(s) {
      var sid = s.id;
      var wrap = el('div', { class: 'cvp-stack' });

      var kindSel = el('select', { class: 'cv-select', id: uid('k'), 'data-k': 'kind' });
      root.CarEditor.pure.KIND_ORDER.forEach(function (k) {
        kindSel.appendChild(el('option', { value: k, text: root.CarEditor.pure.kindLabel(k) }));
      });
      kindSel.value = s.kind === 'conteudo' ? 'desenvolvimento' : s.kind;
      kindSel.addEventListener('change', function () {
        var v = kindSel.value;
        api.commit(function (d) { findSlide(d, sid).kind = v; }, { panel: false, render: 'stage' });
      });
      wrap.appendChild(el('label', { class: 'cv-field' }, [el('span', { class: 'cv-label', text: 'Tipo do slide' }), kindSel]));

      // título
      var tId = uid('t');
      var tCount = el('span', { class: 'cv-count', 'aria-live': 'polite' });
      var title = el('textarea', { class: 'cv-textarea cvp-title', id: tId, rows: '3', maxlength: String(LIMITS.title), 'data-k': 'title' });
      title.value = s.title || '';
      var words = el('div', { class: 'cv-chips cvp-words' });
      function paintTitle() {
        var n = title.value.length;
        tCount.textContent = n + ' / 60';
        tCount.dataset.over = n > 60 ? 'true' : 'false';
        paintWords();
      }
      function paintWords() {
        var cur = findSlide(api.doc, sid) || s;
        var list = root.CarEditor.pure.titleWords(cur.title);
        var hl = String(cur.highlight || '').toLowerCase();
        var accent = resolvedLook().accent;
        words.replaceChildren();
        if (!list.length) { words.appendChild(el('span', { class: 'cv-help', text: 'Escreva o título para escolher a palavra.' })); return; }
        list.forEach(function (w) {
          var on = w.toLowerCase() === hl;
          var b = el('button', { type: 'button', class: 'cv-chip cvp-word', 'aria-pressed': on ? 'true' : 'false', text: w,
            onclick: function () {
              api.commit(function (d) { root.CarEditor.pure.toggleHighlight(findSlide(d, sid), w); }, { panel: false, render: 'stage' });
              paintWords();
            } });
          if (on) { b.style.background = accent; b.style.borderColor = accent; b.style.color = '#fff'; }
          words.appendChild(b);
        });
      }
      title.addEventListener('input', function () {
        var v = title.value;
        api.commit(function (d) {
          var x = findSlide(d, sid);
          x.title = v;
          if (x.highlight && v.toLowerCase().indexOf(String(x.highlight).toLowerCase()) < 0) x.highlight = '';
        }, { coalesceKey: 'title-' + sid, panel: false, render: 'stage' });
        paintTitle();
      });
      wrap.appendChild(el('div', { class: 'cv-field' }, [
        el('div', { class: 'cv-label' }, [el('label', { for: tId, text: 'Título' }), tCount]), title]));
      wrap.appendChild(el('div', { class: 'cv-field' }, [
        el('span', { class: 'cv-label', text: 'Palavra em destaque' }), words,
        el('p', { class: 'cv-help', text: 'Toque numa palavra do título para pintá-la com a cor de destaque. Toque de novo para tirar.' })]));
      paintTitle();

      // texto
      var bId = uid('b');
      var bCount = el('span', { class: 'cv-count', 'aria-live': 'polite' });
      var bodyTa = el('textarea', { class: 'cv-textarea', id: bId, rows: '5', maxlength: String(LIMITS.body), 'data-k': 'body' });
      bodyTa.value = s.body || '';
      function paintBody() { var n = bodyTa.value.length; bCount.textContent = n + ' / 140'; bCount.dataset.over = n > 140 ? 'true' : 'false'; }
      bodyTa.addEventListener('input', function () {
        var v = bodyTa.value;
        api.commit(function (d) { findSlide(d, sid).body = v; }, { coalesceKey: 'body-' + sid, panel: false, render: 'stage' });
        paintBody();
      });
      paintBody();
      wrap.appendChild(el('div', { class: 'cv-field' }, [el('div', { class: 'cv-label' }, [el('label', { for: bId, text: 'Texto' }), bCount]), bodyTa]));

      wrap.appendChild(el('hr', { class: 'cvp-hr' }));
      wrap.appendChild(imageBlock(s));
      return wrap;
    }

    function imageBlock(s) {
      var sid = s.id;
      var box = el('div', { class: 'cv-field' });
      box.appendChild(el('span', { class: 'cv-label', text: 'Imagem do slide' }));
      if (s.image) {
        var img = el('img', { class: 'cvp-img', alt: 'Imagem do slide', src: api.assetUrl(s.image) });
        box.appendChild(el('div', { class: 'cvp-imgbox' }, [img]));
      } else {
        box.appendChild(el('div', { class: 'cvp-imgbox cvp-imgbox--empty', text: s.image_prompt ? s.image_prompt : 'Sem imagem neste slide' }));
      }
      var ready = aiReady(api, 'image');
      var gen = el('button', { type: 'button', class: 'cv-btn', disabled: !!api.busy || !ready,
        title: ready ? 'Gera uma foto com a IA de imagens a partir da descrição' : aiMissingMsg(api, 'image') },
        [spinnerIf(api.busy === 'img'), api.busy === 'img' ? 'Gerando…' : 'Gerar com IA']);
      gen.addEventListener('click', function () { generateImage(sid); });
      var upl = el('button', { type: 'button', class: 'cv-btn', text: 'Enviar foto', disabled: !!api.busy });
      upl.addEventListener('click', function () { uploadImage(sid); });
      var gal = el('button', { type: 'button', class: 'cv-btn', text: 'Da galeria', disabled: !!api.busy });
      gal.addEventListener('click', function () { openGallery(sid); });
      var rem = el('button', { type: 'button', class: 'cv-btn cv-btn--danger', text: 'Remover', disabled: !s.image });
      rem.addEventListener('click', function () {
        api.commit(function (d) { findSlide(d, sid).image = null; });
        api.toast('Imagem removida', '', { action: { label: 'Desfazer', onClick: undoClick } });
      });
      box.appendChild(el('div', { class: 'cvp-grid2' }, [gen, upl, gal, rem]));
      if (!ready) box.appendChild(el('p', { class: 'cv-help', text: aiMissingMsg(api, 'image') }));
      var pId = uid('p');
      var prompt = el('textarea', { class: 'cv-textarea', id: pId, rows: '2', maxlength: String(LIMITS.image_prompt), 'aria-label': 'Descrição da imagem', 'data-k': 'prompt' });
      prompt.value = s.image_prompt || '';
      prompt.addEventListener('input', function () {
        var v = prompt.value;
        api.commit(function (d) { findSlide(d, sid).image_prompt = v; }, { coalesceKey: 'prompt-' + sid, panel: false, render: 'stage' });
      });
      var det = el('details', { class: 'cvp-details' }, [el('summary', { text: 'Descrição usada pela IA' }), prompt]);
      box.appendChild(det);
      return box;
    }

    async function generateImage(sid) {
      await api.runAI('img', async function () {
        // Gera de novo: tira a atual (dá para desfazer) e garante um modo de foto que mostre a imagem.
        api.commit(function (d) {
          var x = findSlide(d, sid);
          x.image = null;
          if (x.design && x.design.imageMode === 'none') x.design.imageMode = 'half';
          if (!x.image_prompt) x.image_prompt = x.title || '';
        }, { panel: false });
        await api.flush();
        var r = await carApi('/' + encodeURIComponent(api.cid) + '/images/generate', { method: 'POST', json: { slide_ids: [sid] } });
        api.pollImages();
        // espera a imagem chegar (o editor mescla pelo polling); limite de 3 min
        var t0 = Date.now();
        while (Date.now() - t0 < 180000) {
          await new Promise(function (res) { setTimeout(res, 2000); });
          var j = await carApi('/job/' + encodeURIComponent(r.job_id));
          if (j.status !== 'running') {
            if (j.status === 'error') throw new Error(j.error || 'A geração da imagem falhou.');
            break;
          }
        }
        await api.reload();
        var x = findSlide(api.doc, sid);
        api.toast(x && x.image ? 'Nova imagem gerada' : 'A IA não devolveu imagem para este slide.', x && x.image ? '' : 'error');
      });
    }

    function uploadImage(sid) {
      var input = el('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp' });
      input.addEventListener('change', async function () {
        var f = input.files && input.files[0];
        if (!f) return;
        if (f.size > 25 * 1024 * 1024) { api.toast('A foto passa de 25 MB.', 'error'); return; }
        var fd = new FormData();
        fd.append('file', f);
        fd.append('kind', 'upload');
        try {
          var r = await carApi('/' + encodeURIComponent(api.cid) + '/assets', { method: 'POST', form: fd });
          api.commit(function (d) {
            var x = findSlide(d, sid);
            x.image = r.name;
            if (x.design && x.design.imageMode === 'none') x.design.imageMode = 'half';
          });
          api.toast('Foto aplicada ao slide');
        } catch (e) { api.toast('Não consegui enviar a foto: ' + e.message, 'error'); }
      });
      input.click();
    }

    async function openGallery(sid) {
      var list;
      try { list = await carApi('/' + encodeURIComponent(api.cid) + '/assets'); }
      catch (e) { api.toast('Não consegui abrir a galeria: ' + e.message, 'error'); return; }
      list = (list || []).filter(function (a) { return a.kind !== 'avatar'; });
      var grid = el('div', { class: 'cvp-gallery', role: 'list' });
      var m;
      if (!list.length) grid.appendChild(el('p', { class: 'cv-help', text: 'Ainda não há imagens neste carrossel. Envie uma foto ou gere com IA.' }));
      list.forEach(function (a) {
        var b = el('button', { type: 'button', class: 'cvp-gallery-item', role: 'listitem', 'aria-label': 'Usar ' + a.name },
          [el('img', { src: api.assetUrl(a.name), alt: '' })]);
        b.addEventListener('click', function () {
          api.commit(function (d) {
            var x = findSlide(d, sid);
            x.image = a.name;
            if (x.design && x.design.imageMode === 'none') x.design.imageMode = 'half';
          });
          m.close();
        });
        grid.appendChild(b);
      });
      m = carModal({ title: 'Imagens deste carrossel', body: grid, wide: true });
    }

    /* ---------------- aba Design ---------------- */
    function styleOf(key) { return (api.config.styles && api.config.styles[key]) || {}; }
    function resolvedLook() {
      var st = styleOf(api.doc.style);
      var look = api.doc.look || {};
      var dd = (root.CarouselSlide && root.CarouselSlide.resolveDesign)
        ? root.CarouselSlide.resolveDesign({}, st, api.doc.format, look) : {};
      return {
        bg: look.bg || st.bg, fg: look.fg || st.fg, accent: look.accent || st.accent,
        align: look.align || dd.align || 'left',
        titleSize: look.titleSize != null ? look.titleSize : (st.title || dd.titleSize || 84),
        bodySize: look.bodySize != null ? look.bodySize : (st.body || dd.bodySize || 34),
        gap: look.gap != null ? look.gap : (dd.gap != null ? dd.gap : (dd.spacing != null ? dd.spacing : 28)),
        showAuthor: look.showAuthor !== false
      };
    }
    function setLook(key, value, opts) {
      api.commit(function (d) {
        d.look = Object.assign({}, d.look || {});
        if (value === null || value === undefined) delete d.look[key]; else d.look[key] = value;
      }, Object.assign({ panel: false, render: 'stage', strip: true }, opts || {}));
    }
    function photoOf(s) {
      var st = styleOf(api.doc.style);
      var m = (s && s.design && s.design.imageMode) || (api.doc.look && api.doc.look.imageMode) || st.image || 'none';
      return m === 'square' ? 'card' : m;
    }

    function seg(items, current, onPick, label) {
      var g = el('div', { class: 'cv-seg', role: 'radiogroup', 'aria-label': label || '' });
      items.forEach(function (it) {
        var b = el('button', { type: 'button', role: 'radio', 'aria-checked': it[0] === current ? 'true' : 'false', text: it[1],
          disabled: !!it[2], onclick: function () { onPick(it[0]); } });
        g.appendChild(b);
      });
      g.addEventListener('keydown', function (e) {
        if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
        var bs = Array.prototype.slice.call(g.querySelectorAll('button:not([disabled])'));
        var k = bs.indexOf(document.activeElement);
        if (k < 0) return;
        e.preventDefault();
        var n = bs[(k + (e.key === 'ArrowRight' ? 1 : bs.length - 1)) % bs.length];
        n.focus(); n.click();
      });
      return g;
    }

    function designTab(s) {
      var wrap = el('div', { class: 'cvp-stack' });
      var look = resolvedLook();
      var cfg = api.config;
      var labels = (cfg.labels && cfg.labels.styles) || cfg.style_labels || (root.CarouselSlide && root.CarouselSlide.STYLE_LABELS) || {};

      // estilo
      var grid = el('div', { class: 'cvp-styles', role: 'radiogroup', 'aria-label': 'Estilo do carrossel' });
      Object.keys(cfg.styles || {}).forEach(function (k) {
        var thumb = el('span', { class: 'cvp-style-thumb' });
        try {
          root.CarouselSlide.mountScaled(thumb, { id: 'amostra', kind: 'capa', title: 'Sua história vira carrossel',
            highlight: 'carrossel', body: 'Cada ideia em um slide.', image: null, image_prompt: ' ', design: {} },
            { style: cfg.styles[k], format: '4:5', look: {}, identity: { name: '', handle: '' }, index: 0, total: 5 }, 60);
        } catch (e) { /* miniatura opcional */ }
        var b = el('button', { type: 'button', role: 'radio', class: 'cvp-style', 'aria-checked': api.doc.style === k ? 'true' : 'false' },
          [thumb, el('span', { text: labels[k] || k })]);
        b.addEventListener('click', function () {
          if (api.doc.style === k) return;
          api.commit(function (d) { d.style = k; });
        });
        grid.appendChild(b);
      });
      wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Estilo · carrossel inteiro'), grid]));

      // formato
      var fmts = [['4:5', 'Feed 4:5'], ['1:1', '1:1'], ['9:16', 'Stories']];
      wrap.appendChild(el('div', { class: 'cv-field' }, [el('span', { class: 'cv-label', text: 'Formato' }),
        seg(fmts, api.doc.format, function (v) { api.commit(function (d) { d.format = v; }); }, 'Formato')]));

      // cores
      var base = styleOf(api.doc.style);
      var colors = el('div', { class: 'cvp-colors' });
      COLORS.forEach(function (c) {
        var key = c[0];
        var val = look[key];
        var changed = api.doc.look && api.doc.look[key] && normHex(api.doc.look[key]) !== normHex(base[key]);
        var inp = el('input', { type: 'color', class: 'cvp-color', value: normHex(val) || '#000000', 'aria-label': c[1], 'data-k': 'color-' + key });
        inp.addEventListener('input', function () { setLook(key, normHex(inp.value), { coalesceKey: 'color-' + key }); hex.textContent = inp.value.toUpperCase(); paintContrast(); });
        inp.addEventListener('change', function () { render(); });
        var hex = el('span', { class: 'cvp-hex', text: String(val || '').toUpperCase() });
        var row = el('div', { class: 'cvp-color-row' }, [inp, el('div', { class: 'cvp-color-text' }, [el('span', { class: 'cvp-color-label', text: c[1] }), hex])]);
        if (changed) row.appendChild(el('button', { type: 'button', class: 'cv-link', text: 'Restaurar', onclick: function () { setLook(key, null); render(); } }));
        colors.appendChild(row);
      });
      var warn = el('p', { class: 'cvp-contrast', role: 'status' });
      function paintContrast() {
        var l = resolvedLook();
        var r = root.CarouselSlide && root.CarouselSlide.contrastRatio ? root.CarouselSlide.contrastRatio(l.fg, l.bg) : 21;
        warn.hidden = !(r !== null && r < 4.5);
        warn.textContent = 'Pouco contraste entre texto e fundo (' + (r ? r.toFixed(1).replace('.', ',') : '?') + ':1) — pode ficar difícil de ler no celular.';
      }
      paintContrast();
      wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Cores'), colors, warn]));

      // texto
      var texto = el('div', { class: 'cv-field' }, [sectionLabel('Texto'),
        seg(ALIGNS, look.align, function (v) { setLook('align', v, { panel: true, render: 'all' }); }, 'Alinhamento')]);
      SLIDERS.forEach(function (sp) {
        var key = sp[0];
        var val = look[key];
        var id = uid('r');
        var out = el('span', { class: 'cvp-range-val', text: val + sp[5] });
        var r = el('input', { type: 'range', id: id, min: String(sp[2]), max: String(sp[3]), step: String(sp[4]), value: String(val), 'data-k': 'range-' + key });
        r.addEventListener('input', function () { out.textContent = r.value + sp[5]; setLook(key, Number(r.value), { coalesceKey: 'range-' + key }); });
        texto.appendChild(el('div', { class: 'cvp-range' }, [el('label', { for: id, class: 'cvp-range-label' }, [sp[1], out]), r]));
      });
      wrap.appendChild(texto);

      // foto do slide
      if (s) {
        var sid = s.id;
        var idx = api.index();
        wrap.appendChild(el('div', { class: 'cv-field' }, [
          sectionLabel('Foto · slide ' + (idx + 1)),
          seg(PHOTO_MODES, photoOf(s), function (v) {
            api.commit(function (d) { var x = findSlide(d, sid); x.design = Object.assign({}, x.design || {}, { imageMode: v }); });
          }, 'Foto do slide'),
          el('button', { type: 'button', class: 'cv-btn cv-btn--sm cvp-photo-all', text: 'Usar este formato em todos os slides', onclick: function () {
            var mode = photoOf(findSlide(api.doc, sid));
            if (api.commit(function (d) { (d.slides || []).forEach(function (x) { x.design = Object.assign({}, x.design || {}, { imageMode: mode }); }); })) {
              api.toast('Foto aplicada a todos os slides', '', { action: { label: 'Desfazer', onClick: undoClick } });
            }
          } })
        ]));
      }

      // identidade
      var ids = el('div', { class: 'cvp-ids', role: 'radiogroup', 'aria-label': 'Identidade do carrossel' });
      var curId = api.doc.identity_id || (api.doc.identity && api.doc.identity.id);
      (api.identities || []).forEach(function (it) {
        var on = it.id === curId;
        var b = el('button', { type: 'button', role: 'radio', class: 'cvp-id', 'aria-checked': on ? 'true' : 'false' }, [
          el('span', { class: 'cvp-id-ini', text: initials(it.name), 'aria-hidden': 'true' }),
          el('span', { class: 'cvp-id-text' }, [el('strong', { text: it.name }), el('span', { text: it.handle ? '@' + it.handle : 'sem @' })]),
          el('span', { class: 'cvp-id-radio', 'aria-hidden': 'true' })
        ]);
        b.addEventListener('click', function () {
          if (on) return;
          api.commit(function (d) { d.identity_id = it.id; d.identity = { id: it.id, name: it.name, handle: it.handle, avatar: it.avatar || null }; });
        });
        ids.appendChild(b);
      });
      var manage = el('button', { type: 'button', class: 'cv-link', text: 'Gerenciar identidades', onclick: function () {
        if (!root.CarIdentities || typeof root.CarIdentities.open !== 'function') { api.toast('O gerenciador de identidades não carregou.', 'error'); return; }
        root.CarIdentities.open({ owner: api.doc.owner || api.role(), onChange: async function () {
          var list = await api.reloadIdentities();
          var mine = (list || []).filter(function (x) { return x.id === api.doc.identity_id; })[0];
          if (mine) api.doc.identity = { id: mine.id, name: mine.name, handle: mine.handle, avatar: mine.avatar || null };
          else if (list && list.length) {
            var def = list.filter(function (x) { return x.is_default; })[0] || list[0];
            api.doc.identity_id = def.id;
            api.doc.identity = { id: def.id, name: def.name, handle: def.handle, avatar: null };
          }
          api.refresh();
        } });
      } });
      var swOn = look.showAuthor;
      var sw = el('button', { type: 'button', role: 'switch', class: 'cvp-switchrow', 'aria-checked': swOn ? 'true' : 'false' },
        [el('span', { text: 'Mostrar nome e @ nos slides' }), el('span', { class: 'cv-switch', 'aria-hidden': 'true', 'aria-checked': swOn ? 'true' : 'false' })]);
      sw.addEventListener('click', function () { setLook('showAuthor', swOn ? false : null, { render: 'all', panel: true }); });
      var lId = uid('l');
      var lang = el('select', { class: 'cv-select', id: lId, disabled: !!api.busy || !aiReady(api, 'text') });
      LANGUAGES.forEach(function (l) { lang.appendChild(el('option', { value: l.code, text: l.label })); });
      var curLang = LANGUAGES.some(function (l) { return l.code === api.doc.language; }) ? api.doc.language : 'pt-BR';
      lang.value = curLang;
      lang.addEventListener('change', function () { translate(lang.value, curLang); });
      wrap.appendChild(el('div', { class: 'cv-field' }, [
        sectionLabel('Identidade'), ids, el('div', {}, [manage]), sw,
        el('div', { class: 'cv-field' }, [el('label', { class: 'cv-label', for: lId, text: 'Idioma do carrossel' }), lang,
          el('p', { class: 'cv-help', text: api.busy === 'lang' ? 'Reescrevendo os slides no novo idioma…' : 'Trocar reescreve todos os slides com IA. Dá para desfazer.' })])
      ]));

      var pristine = !Object.keys(api.doc.look || {}).length && (api.doc.slides || []).every(function (x) { return !(x.design && x.design.imageMode); });
      wrap.appendChild(el('button', { type: 'button', class: 'cv-btn cv-btn--block', text: 'Voltar ao design original do estilo', disabled: pristine,
        onclick: function () {
          api.commit(function (d) {
            d.look = {};
            (d.slides || []).forEach(function (x) { if (x.design) { x.design = Object.assign({}, x.design); delete x.design.imageMode; } });
          });
          api.toast('Design do estilo restaurado', '', { action: { label: 'Desfazer', onClick: undoClick } });
        } }));
      return wrap;
    }

    function undoClick() { api.undo(); }

    async function translate(code, from) {
      var l = LANGUAGES.filter(function (x) { return x.code === code; })[0];
      if (!l) return;
      var res = await api.runAI('lang', function () {
        return carApi('/' + encodeURIComponent(api.cid) + '/ai/translate', { method: 'POST', json: { language: l.name } });
      });
      if (!res) { render(); return; }
      if (api.commit(function (d) { return applyTranslate(d, res, code); })) {
        api.toast('Slides reescritos no novo idioma', '', { action: { label: 'Desfazer', onClick: undoClick } });
      } else api.toast('A IA não devolveu a tradução completa. Tente de novo.', 'error');
    }

    /* ---------------- aba IA ---------------- */
    function iaTab(s) {
      var wrap = el('div', { class: 'cvp-stack' });
      var ready = aiReady(api, 'text');
      if (!ready) wrap.appendChild(el('div', { class: 'cv-banner', role: 'status' }, [el('span', { text: aiMissingMsg(api, 'text') + ' As ações abaixo ficam indisponíveis.' })]));
      var dis = !!api.busy || !ready || !s;

      var acts = el('div', { class: 'cvp-actions' });
      AI_ACTIONS.forEach(function (a) {
        var b = el('button', { type: 'button', class: 'cvp-action', disabled: dis, 'aria-busy': api.busy === a[0] ? 'true' : 'false' }, [
          el('span', { class: 'cvp-action-text' }, [el('strong', { text: a[1] }), el('span', { text: a[2] })]),
          spinnerIf(api.busy === a[0])
        ]);
        b.addEventListener('click', function () { rewrite(a[0], a[1]); });
        acts.appendChild(b);
      });
      wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Neste slide'), acts]));

      var tones = el('div', { class: 'cv-chips' });
      TONE_ORDER.forEach(function (t) {
        var on = (api.doc.tone || 'educativo') === t;
        var b = el('button', { type: 'button', class: 'cv-chip', 'aria-pressed': on ? 'true' : 'false', disabled: dis,
          text: TONE_LABELS[t] });
        b.addEventListener('click', function () { if (!on) changeTone(t); });
        tones.appendChild(b);
      });
      wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Tom do carrossel'), tones,
        api.busy === 'tone' ? el('p', { class: 'cv-help' }, [spinnerIf(true), ' Reescrevendo o carrossel no novo tom…']) :
          el('p', { class: 'cv-help', text: 'Trocar o tom reescreve todos os slides. Dá para desfazer.' })]));

      var iId = uid('i');
      var count = el('span', { class: 'cv-count', text: instr.length + ' / 500' });
      var ta = el('textarea', { class: 'cv-textarea', id: iId, rows: '3', maxlength: '500', 'data-k': 'instr',
        placeholder: 'Ex.: troque o exemplo por um do dia a dia de quem trabalha em casa' });
      ta.value = instr;
      var apply = el('button', { type: 'button', class: 'cv-btn cv-btn--primary cv-btn--sm', disabled: dis || !instr.trim() },
        [spinnerIf(api.busy === 'livre'), 'Aplicar neste slide']);
      ta.addEventListener('input', function () { instr = ta.value; count.textContent = instr.length + ' / 500'; apply.disabled = dis || !instr.trim(); });
      apply.addEventListener('click', function () { rewrite('livre', 'Pedido aplicado'); });
      wrap.appendChild(el('div', { class: 'cv-field' }, [el('label', { class: 'cv-section-label', for: iId, text: 'Pedido livre' }), ta,
        el('div', { class: 'cvp-row' }, [count, apply])]));

      var cov = el('div', { class: 'cv-field' }, [sectionLabel('Capas alternativas')]);
      if (covers && covers.length) {
        covers.forEach(function (c) {
          var b = el('button', { type: 'button', class: 'cvp-cover', text: c.title });
          b.addEventListener('click', function () {
            if (api.commit(function (d) { return applyCover(d, c); })) {
              api.select(api.doc.slides[0].id);
              api.toast('Capa trocada', '', { action: { label: 'Desfazer', onClick: undoClick } });
            }
          });
          cov.appendChild(b);
        });
        cov.appendChild(el('p', { class: 'cv-help', text: 'Clique numa capa para trocar o título do slide 1.' }));
      }
      var mk = el('button', { type: 'button', class: 'cv-btn cv-btn--block', disabled: dis },
        [spinnerIf(api.busy === 'covers'), api.busy === 'covers' ? 'Criando capas…' : (covers ? 'Criar outras capas' : 'Criar 3 capas alternativas')]);
      mk.addEventListener('click', makeCovers);
      cov.appendChild(mk);
      wrap.appendChild(cov);

      var opt = el('button', { type: 'button', class: 'cv-btn cv-btn--block', disabled: dis },
        [spinnerIf(api.busy === 'opt'), api.busy === 'opt' ? 'Otimizando…' : 'Otimizar carrossel']);
      opt.addEventListener('click', function () { optimize(null); });
      wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Carrossel inteiro'),
        el('p', { class: 'cv-help', text: 'Revisa o texto de todos os slides, mantendo a ordem e as imagens.' }), opt]));
      return wrap;
    }

    async function rewrite(action, label) {
      var s = api.slide();
      if (!s) return;
      var sid = s.id;
      var body;
      try { body = buildRewriteBody(sid, action, null, instr); }
      catch (e) { api.toast(e.message, 'error'); return; }
      var res = await api.runAI(action, function () {
        return carApi('/' + encodeURIComponent(api.cid) + '/ai/rewrite', { method: 'POST', json: body });
      });
      if (!res) return;
      if (api.commit(function (d) { return applyRewrite(d, sid, res); })) {
        if (action === 'livre') instr = '';
        api.toast((label || 'Pronto') + ' — pronto', '', { action: { label: 'Desfazer', onClick: undoClick } });
      }
    }

    async function changeTone(t) {
      var old = api.doc.tone || 'educativo';
      api.commit(function (d) { d.tone = t; }, { panel: false, render: 'none' });
      await api.flush();
      var ok = await optimize(t);
      if (!ok) api.commit(function (d) { d.tone = old; });
    }

    async function optimize(tone) {
      var res = await api.runAI(tone ? 'tone' : 'opt', function () {
        return carApi('/' + encodeURIComponent(api.cid) + '/ai/optimize', { method: 'POST', json: tone ? { tone: tone } : {} });
      });
      if (!res) return false;
      if (api.commit(function (d) { return applyOptimize(d, res); })) {
        api.toast(tone ? 'Carrossel reescrito no tom ' + TONE_LABELS[tone].toLowerCase() : 'Carrossel otimizado', '',
          { action: { label: 'Desfazer', onClick: undoClick } });
        return true;
      }
      api.toast('A IA não devolveu o carrossel completo. Tente de novo.', 'error');
      return false;
    }

    async function makeCovers() {
      var res = await api.runAI('covers', function () {
        return carApi('/' + encodeURIComponent(api.cid) + '/ai/covers', { method: 'POST' });
      });
      if (!res) return;
      covers = (res.capas || []).slice(0, 3);
      coversFor = api.doc.slides[0] && api.doc.slides[0].id;
      render();
    }

    /* ---------------- aba Legenda ---------------- */
    function legendaTab() {
      var wrap = el('div', { class: 'cvp-stack' });
      var ready = aiReady(api, 'text');
      var stx = (api.config && api.config.ai_status && api.config.ai_status.text) || {};
      var modes = el('div', { class: 'cv-seg', role: 'group', 'aria-label': 'Gerar legenda' });
      CAPTION_MODES.forEach(function (m) {
        var b = el('button', { type: 'button', disabled: !!api.busy || !ready }, [spinnerIf(api.busy === 'cap-' + m[0]), m[1]]);
        b.addEventListener('click', function () { genCaption(m[0], m[1]); });
        modes.appendChild(b);
      });
      wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Gerar com IA'), modes,
        el('p', { class: 'cv-help', text: ready
          ? 'Gera com ' + (stx.model || 'a IA de texto') + ' e o prompt de legenda do administrador. Substitui a legenda atual — dá para desfazer.'
          : aiMissingMsg(api, 'text') })]));

      var cId = uid('c');
      var cnt = el('span', { class: 'cv-count' });
      var ta = el('textarea', { class: 'cv-textarea', id: cId, rows: '9', maxlength: String(LIMITS.caption), 'data-k': 'caption',
        placeholder: 'Escreva a legenda ou gere com IA' });
      ta.value = api.doc.caption || '';
      function paint() { cnt.textContent = thousands(ta.value.length) + ' / 2.200'; cnt.dataset.over = ta.value.length > 2200 ? 'true' : 'false'; }
      ta.addEventListener('input', function () {
        var v = ta.value;
        api.commit(function (d) { d.caption = v; }, { coalesceKey: 'caption', panel: false, render: 'none' });
        paint();
      });
      paint();
      wrap.appendChild(el('div', { class: 'cv-field' }, [el('div', { class: 'cv-label' }, [el('label', { for: cId, text: 'Legenda' }), cnt]), ta]));

      var tags = normalizeHashtags(api.doc.hashtags);
      var full = tags.length >= MAX_HASHTAGS;
      var chips = el('div', { class: 'cv-chips' });
      tags.forEach(function (t) {
        chips.appendChild(el('button', { type: 'button', class: 'cvp-tag', 'aria-label': 'Remover #' + t, onclick: function () {
          api.commit(function (d) { d.hashtags = removeHashtag(d.hashtags, t); });
        } }, ['#' + t, el('span', { 'aria-hidden': 'true', text: '×' })]));
      });
      var input = el('input', { type: 'text', class: 'cv-input cvp-taginput', 'aria-label': 'Nova hashtag', disabled: full, 'data-k': 'newtag',
        placeholder: full ? 'Limite de 5 atingido' : 'nova hashtag', autocapitalize: 'none', spellcheck: 'false' });
      input.value = newTag;
      input.addEventListener('input', function () { newTag = input.value; });
      function add() {
        var r = addHashtags(api.doc.hashtags, input.value);
        if (!r.added) {
          if (r.reason === 'repetida') api.toast('Essa hashtag já está na lista.', 'error');
          else if (r.reason === 'limite') api.toast('Limite de 5 hashtags.', 'error');
          return;
        }
        newTag = '';
        api.commit(function (d) { d.hashtags = r.list; });
      }
      input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); add(); } });
      wrap.appendChild(el('div', { class: 'cv-field' }, [
        el('div', { class: 'cv-label' }, [el('span', { text: 'Hashtags' }), el('span', { class: 'cv-count', text: tags.length + ' de 5' })]),
        chips,
        el('div', { class: 'cvp-row' }, [el('div', { class: 'cvp-hash' }, [el('span', { 'aria-hidden': 'true', text: '#' }), input]),
          el('button', { type: 'button', class: 'cv-btn', text: 'Adicionar', disabled: full, onclick: add })])
      ]));

      var copy = el('button', { type: 'button', class: 'cv-btn cv-btn--primary cv-btn--block', 'data-copied': copied.cap ? 'true' : 'false',
        text: copied.cap ? 'Copiado ✓' : 'Copiar legenda + hashtags' });
      copy.addEventListener('click', function () {
        api.copyText(captionForCopy(api.doc.caption, api.doc.hashtags)).then(function () {
          copied.cap = true; render();
          setTimeout(function () { copied.cap = false; if (tab === 'legenda') render(); }, 1800);
        });
      });
      wrap.appendChild(copy);
      return wrap;
    }

    async function genCaption(mode, label) {
      var res = await api.runAI('cap-' + mode, function () {
        return carApi('/' + encodeURIComponent(api.cid) + '/ai/caption', { method: 'POST', json: { tone: mode } });
      });
      if (!res) return;
      api.commit(function (d) { return applyCaption(d, res.caption, res.hashtags); });
      api.toast('Legenda ' + label.toLowerCase() + ' gerada', '', { action: { label: 'Desfazer', onClick: undoClick } });
    }

    /* ---------------- aba Fonte ---------------- */
    async function loadFonte() {
      fonteLoading = true; fonteErr = null;
      try { fonte = await carApi('/' + encodeURIComponent(api.cid) + '/fonte'); }
      catch (e) { fonteErr = e; }
      fonteLoading = false;
      if (tab === 'fonte') render();
    }

    function copyBtn(key, label, getText) {
      var b = el('button', { type: 'button', class: 'cv-btn cv-btn--sm', text: copied[key] ? 'Copiado ✓' : label });
      b.addEventListener('click', function () {
        api.copyText(getText()).then(function () {
          copied[key] = true; b.textContent = 'Copiado ✓';
          setTimeout(function () { copied[key] = false; b.textContent = label; }, 1800);
        });
      });
      return b;
    }

    function fonteTab(s) {
      if (!fonte && !fonteErr) { if (!fonteLoading) loadFonte(); return el('div', { class: 'cvp-stack' }, [el('div', { class: 'cv-skel', style: 'height:120px' }), el('div', { class: 'cv-skel', style: 'height:260px' })]); }
      if (fonteErr) return el('div', { class: 'cv-error-box', role: 'alert' }, [el('span', { text: 'Não consegui carregar a fonte. ' + fonteErr.message }),
        el('button', { type: 'button', class: 'cv-btn cv-btn--sm', text: 'Tentar de novo', onclick: function () { fonte = null; fonteErr = null; render(); } })]);
      var src = fonte.source || {};
      var type = src.type || 'text';
      var wrap = el('div', { class: 'cvp-stack' });

      var origem = el('div', { class: 'cv-field' }, [el('div', { class: 'cvp-row' }, [sectionLabel('Origem'), el('span', { class: 'cv-badge cv-badge--blue', text: SOURCE_TYPE[type] || 'Texto' })])]);
      if (type === 'link' && src.url) {
        origem.appendChild(el('div', { class: 'cvp-url cv-mono', text: src.url }));
        var safe = /^https?:\/\//i.test(src.url);
        origem.appendChild(el('div', { class: 'cvp-grid2' }, [
          safe ? el('a', { class: 'cv-btn cv-btn--sm', href: src.url, target: '_blank', rel: 'noopener noreferrer', text: 'Abrir original ↗' }) : null,
          copyBtn('url', 'Copiar link', function () { return src.url; })
        ]));
      }
      var meta = el('dl', { class: 'cvp-meta' });
      sourceMeta(src).forEach(function (m) { meta.append(el('dt', { text: m[0] }), el('dd', { text: m[1] })); });
      origem.appendChild(meta);
      wrap.appendChild(origem);

      var tr = fonte.transcript || {};
      var segs = tr.segments || [];
      var idx = api.index();
      if (segs.length || (tr.text && type !== 'text')) {
        var info = (src.whisper_model ? 'Whisper ' + src.whisper_model + ' · ' : '') + langName(src.language) + ' · ' +
          thousands(tr.words || 0) + ' palavras' + (segs.length ? ' · ' + segs.length + ' trechos' : '');
        var list = el('div', { class: 'cvp-segs' });
        var search = el('input', { type: 'search', class: 'cv-input', placeholder: 'Buscar na transcrição…', 'aria-label': 'Buscar na transcrição', 'data-k': 'srcq' });
        search.value = srcQ;
        function paintSegs() {
          list.replaceChildren();
          var shown = 0;
          var items = segs.length ? segs : [{ start: null, text: tr.text }];
          items.forEach(function (g) {
            var m = matchSegment(g.text, srcQ);
            if (!m) return;
            shown++;
            var use = el('button', { type: 'button', class: 'cv-link', title: 'Substitui o texto do slide ' + (idx + 1) + ' por este trecho',
              text: 'Usar no slide ' + (idx + 1), disabled: !s });
            use.addEventListener('click', function () {
              var sid = s.id;
              if (api.commit(function (d) { findSlide(d, sid).body = cut(g.text, LIMITS.body); })) {
                api.toast((g.start != null ? 'Trecho de ' + mmss(g.start) : 'Trecho') + ' usado no slide ' + (idx + 1), '',
                  { action: { label: 'Desfazer', onClick: undoClick } });
              }
            });
            var txt = el('p', { class: 'cvp-seg-text' }, [m.pre, m.mid ? el('mark', { text: m.mid }) : null, m.post]);
            list.appendChild(el('div', { class: 'cvp-seg' }, [
              el('div', { class: 'cvp-row' }, [el('span', { class: 'cvp-time cv-mono', text: g.start != null ? mmss(g.start) : '' }), use]), txt]));
          });
          if (!shown) list.appendChild(el('p', { class: 'cv-help', text: 'Nada encontrado para “' + srcQ + '”.' }));
        }
        search.addEventListener('input', function () { srcQ = search.value; paintSegs(); });
        paintSegs();
        var full = transcriptText(segs, tr.text);
        var dl = el('button', { type: 'button', class: 'cv-btn cv-btn--sm', text: 'Baixar .txt', onclick: function () {
          var a = document.createElement('a');
          a.href = URL.createObjectURL(new Blob([full], { type: 'text/plain;charset=utf-8' }));
          var slug = String(api.doc.title || 'carrossel').toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40);
          a.download = 'transcricao-' + (slug || 'carrossel') + '.txt';
          document.body.appendChild(a); a.click();
          setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
          api.toast('Transcrição baixada');
        } });
        wrap.appendChild(el('div', { class: 'cv-field' }, [
          sectionLabel('Transcrição'), el('p', { class: 'cv-help', text: info }),
          el('div', { class: 'cv-search' }, [svgSearch(), search]), list,
          el('div', { class: 'cvp-grid2' }, [copyBtn('tr', 'Copiar transcrição', function () { return full; }), dl])
        ]));
      }
      if (type === 'text') {
        var t = src.text || tr.text || '';
        wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Texto original'), el('div', { class: 'cvp-original', text: t }),
          copyBtn('tr', 'Copiar texto', function () { return t; })]));
      }
      if (type === 'photos') {
        var ph = el('div', { class: 'cvp-photos' });
        for (var i = 1; i <= (src.photo_count || 0); i++) ph.appendChild(el('span', { class: 'cvp-photo cv-mono', text: 'foto-' + i }));
        wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Fotos enviadas'), ph]));
      }
      if ((fonte.notes || '').trim()) {
        wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Anotações do autor'), el('div', { class: 'cvp-original', text: fonte.notes })]));
      }
      var g = fonte.generated || {};
      var styleLbl = ((api.config.labels && api.config.labels.styles) || {})[g.style || api.doc.style] || g.style || api.doc.style;
      var gen = el('dl', { class: 'cvp-meta' });
      [['IA de texto', [g.provider_label || g.provider, g.model].filter(Boolean).join(' · ') || '—'],
       ['Estilo inicial', styleLbl || '—'],
       ['Tom', TONE_LABELS[g.tone || api.doc.tone] || g.tone || '—'],
       ['Slides gerados', String(g.slides || (api.doc.slides || []).length)],
       ['Criado em', fmtDate(g.at || fonte.created_at)]].forEach(function (m) { gen.append(el('dt', { text: m[0] }), el('dd', { text: m[1] })); });
      wrap.appendChild(el('div', { class: 'cv-field' }, [sectionLabel('Como foi gerado'), gen]));
      return wrap;
    }

    function svgSearch() {
      var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('width', '15'); s.setAttribute('height', '15');
      s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor'); s.setAttribute('stroke-width', '2.4');
      s.setAttribute('stroke-linecap', 'round'); s.setAttribute('aria-hidden', 'true');
      var c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      c.setAttribute('cx', '11'); c.setAttribute('cy', '11'); c.setAttribute('r', '7');
      var p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', 'M20 20l-3.5-3.5');
      s.append(c, p);
      return s;
    }

    return { render: render, setTab: setTab, destroy: function () { rootEl.replaceChildren(); } };
  }

  /* ---------------------------------------------------------------- */
  /* Vista compartilhada (/c/<token>)                                  */
  /* ---------------------------------------------------------------- */
  var share = null;
  function ShareView(rootEl, params) {
    var token = String(params.token || '');
    var from = params.from || null;
    var doc = null, cfg = null, idx = 0;
    var ui = {};
    var keyFn = null;
    function assetUrl(name) { return carAssetUrl(null, name, token); }
    function ctx(i) {
      return { style: (cfg.styles && cfg.styles[doc.style]) || doc.style, format: doc.format, look: doc.look || {},
               identity: doc.identity || {}, index: i, total: doc.slides.length, assetUrl: assetUrl };
    }
    function width() {
      var fmt = (cfg.formats && cfg.formats[doc.format]) || { w: 1080, h: 1350 };
      var ratio = fmt.h / fmt.w;
      return Math.round(Math.max(240, Math.min(((window.innerHeight || 900) - 230) / ratio, (window.innerWidth || 1000) - 160, 600)));
    }
    function paint() {
      var n = doc.slides.length;
      ui.prev.disabled = idx <= 0; ui.next.disabled = idx >= n - 1;
      root.CarouselSlide.mountScaled(ui.canvas, doc.slides[idx], ctx(idx), width());
      Array.prototype.forEach.call(ui.dots.children, function (b, i) {
        b.setAttribute('aria-selected', i === idx ? 'true' : 'false'); b.tabIndex = i === idx ? 0 : -1;
      });
    }
    function go(d) { var j = idx + d; if (j >= 0 && j < doc.slides.length) { idx = j; paint(); } }
    this.start = async function () {
      rootEl.replaceChildren(el('div', { class: 'cve-loading', role: 'status' }, [el('span', { class: 'cv-spinner' }), ' Abrindo o carrossel…']));
      try {
        var r = await Promise.all([carConfig(), carApi('/api/carousel-share/' + encodeURIComponent(token))]);
        cfg = r[0]; doc = r[1];
      } catch (e) {
        rootEl.replaceChildren(el('div', { class: 'cv-page' }, [el('div', { class: 'cv-empty' }, [
          el('h2', { text: e && e.status === 404 ? 'Este link não está mais ativo' : 'Não consegui abrir o carrossel' }),
          el('p', { text: e && e.status === 404 ? 'Quem compartilhou pode ter desligado o link de leitura.' : (e.message || '') }),
          el('button', { type: 'button', class: 'cv-btn', text: 'Ir para Meus carrosséis', onclick: function () { switchCarouselView('lista'); } })
        ])]));
        return;
      }
      var n = doc.slides.length;
      var ident = doc.identity || {};
      var fmtLbl = { '4:5': 'Feed 4:5', '1:1': 'Quadrado 1:1', '9:16': 'Stories 9:16' }[doc.format] || doc.format;
      ui.prev = el('button', { type: 'button', class: 'cve-arrow', 'aria-label': 'Slide anterior', onclick: function () { go(-1); } }, ['‹']);
      ui.next = el('button', { type: 'button', class: 'cve-arrow', 'aria-label': 'Próximo slide', onclick: function () { go(1); } }, ['›']);
      ui.canvas = el('div', { class: 'cvs-canvas' });
      ui.dots = el('div', { class: 'cvs-dots', role: 'tablist', 'aria-label': 'Slides' });
      doc.slides.forEach(function (s, i) {
        ui.dots.appendChild(el('button', { type: 'button', role: 'tab', class: 'cvs-dot', 'aria-label': (i + 1) + '. ' + (s.title || ''),
          onclick: function () { idx = i; paint(); } }));
      });
      var dup = el('button', { type: 'button', class: 'cv-btn', text: 'Duplicar para mim' });
      dup.addEventListener('click', async function () {
        dup.disabled = true;
        try {
          var r = await carApi('/api/carousel-share/' + encodeURIComponent(token) + '/copy', { method: 'POST' });
          carToast('Cópia criada em Meus carrosséis');
          switchCarouselView('editor', { id: r.id });
        } catch (e) { carToast('Não consegui duplicar: ' + e.message, 'error'); dup.disabled = false; }
      });
      var zip = el('button', { type: 'button', class: 'cv-btn cv-btn--primary', text: 'Baixar .zip' });
      zip.addEventListener('click', async function () {
        var t = carToast('Preparando .zip com ' + n + ' slides…', '', { duration: 60000 });
        try { var name = await carDownload('/api/carousel-share/' + encodeURIComponent(token) + '/export?fmt=zip', 'carrossel.zip'); t.close(); carToast('Download pronto: ' + name); }
        catch (e) { t.close(); carToast('Não consegui baixar: ' + e.message, 'error'); }
      });
      var kids = [];
      if (from) {
        kids.push(el('div', { class: 'cvs-preview' }, [
          el('span', { text: 'Prévia: é assim que quem recebe o link vê o carrossel.' }),
          el('button', { type: 'button', class: 'cv-btn cv-btn--sm', text: 'Voltar ao editor', onclick: function () { switchCarouselView('editor', { id: from }); } })
        ]));
      }
      kids.push(el('header', { class: 'cvs-head' }, [
        el('div', { class: 'cvs-ini', 'aria-hidden': 'true', text: initials(ident.name || ident.handle) }),
        el('div', { class: 'cvs-title' }, [el('h1', { text: doc.title || 'Carrossel' }),
          el('div', { class: 'cvs-meta', text: [ident.name, ident.handle ? '@' + ident.handle : null, n + ' slides', fmtLbl, 'somente leitura'].filter(Boolean).join(' · ') })]),
        el('div', { class: 'cvs-actions' }, [dup, zip])
      ]));
      kids.push(el('div', { class: 'cvs-stage' }, [el('div', { class: 'cvs-row' }, [ui.prev, ui.canvas, ui.next]), ui.dots]));
      rootEl.replaceChildren(el('div', { class: 'cvs' }, kids));
      keyFn = function (e) {
        if (document.querySelector('.cv-scrim')) return;
        var t = e.target && e.target.tagName;
        if (t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT') return;
        if (e.key === 'ArrowLeft') { e.preventDefault(); go(-1); }
        if (e.key === 'ArrowRight') { e.preventDefault(); go(1); }
      };
      document.addEventListener('keydown', keyFn);
      window.addEventListener('resize', paint);
      document.title = (doc.title || 'Carrossel') + ' · compartilhado';
      paint();
    };
    this.destroy = function () {
      if (keyFn) document.removeEventListener('keydown', keyFn);
      window.removeEventListener('resize', paint);
      document.title = 'Carrosséis';
    };
  }

  root.CarEditorPanels = {
    pure: pure,
    mount: function (panelRoot, api) { return Panels(panelRoot, api); }
  };
  if (typeof CarCore !== 'undefined') {
    CarCore.register('share', {
      mount: function (r, params) { share = new ShareView(r, params || {}); return share.start(); },
      unmount: function () { if (share) { share.destroy(); share = null; } }
    });
  }
})(typeof window !== 'undefined' ? window : this);
