/*
 * carousel-slide.js — desenhista PURO de slide de carrossel.
 * Sem dependência do app (nada de fetch, nada de app.js). Roda no navegador (editor, lista,
 * compartilhado) e no render do servidor (carousel/render.py). As funções puras
 * (highlightSegments, fakeMetrics, resolveDesign, contrastRatio) também rodam em Node.
 *
 * SEGURANÇA: todo texto entra por textContent/createTextNode, nunca por innerHTML.
 * Cores só inline (o slide é conteúdo, não UI).
 *
 * Desenho: handoff design_handoff_carrosseis §8 + renderizador de referência Slide.dc.html.
 * Canvas lógico 1080 de largura (1350 / 1080 / 1920 de altura); miniaturas = mesmo desenho
 * com scale (mountScaled).
 *
 * Ordem de resolução do design: padrões → estilo → ctx.look (nível carrossel) → slide.design.
 *
 * ctx aceito por render/mountScaled:
 *   style       objeto do estilo (de /api/carousel/config) ou nome
 *   styleName   nome do estilo (opcional)
 *   format      '4:5' | '1:1' | '9:16'
 *   index,total posição do slide (pílula N/M)
 *   look        {bg, fg, accent, align, titleSize, bodySize, gap, showAuthor, imageMode?}
 *   identity    {name, handle, avatar}  (avatar = nome de asset; vira foto no círculo)
 *   collab      {enabled, name, handle, avatar, mode, scope}
 *   assetUrl    fn(nome) -> URL
 *   editable    false | true | {selected, onSelect, onCommit}
 *   exporting   true na exportação: some o placeholder de foto (slide sem imagem = sem foto)
 */
(function (root) {
  'use strict';

  var FONT = "'Plus Jakarta Sans', system-ui, -apple-system, 'Segoe UI', sans-serif";
  var MONO = "ui-monospace, 'SFMono-Regular', Menlo, monospace";

  // Espelho de carousel/styles.py (tabela do handoff §8), usado quando o chamador passa só o nome.
  var STYLES_FALLBACK = {
    editorial:    { label: 'Editorial',   bg: '#f4f1ea', fg: '#14110f', accent: '#c1440e', image: 'half',   title: 84, body: 34, upper: true },
    dark:         { label: 'Dark',        bg: '#0b0b0c', fg: '#f7f5f2', accent: '#ff5c2b', image: 'half',   title: 80, body: 34, upper: true },
    moderno:      { label: 'Moderno',     bg: '#101820', fg: '#ffffff', accent: '#00e0a4', image: 'card',   title: 84, body: 36, upper: true },
    minimalista:  { label: 'Minimalista', bg: '#ffffff', fg: '#111111', accent: '#2f6bff', image: 'none',   title: 76, body: 38, upper: false },
    viral:        { label: 'Viral',       bg: '#ffe14d', fg: '#111111', accent: '#d7001f', image: 'bottom', title: 96, body: 38, upper: true },
    storytelling: { label: 'Story',       bg: '#1e1b18', fg: '#f2e8da', accent: '#e0a458', image: 'full',   title: 76, body: 36, upper: false },
    twitter:      { label: 'Twitter / X', bg: '#ffffff', fg: '#0f1419', accent: '#1d9bf0', image: 'none',   title: 58, body: 42, upper: false }
  };
  var STYLE_LABELS = {};
  Object.keys(STYLES_FALLBACK).forEach(function (k) { STYLE_LABELS[k] = STYLES_FALLBACK[k].label; });
  var PHOTO_LABELS = { half: 'Em cima', bottom: 'Embaixo', card: 'Cartão', full: 'Tela cheia', none: 'Sem foto' };
  var FORMATS = { '4:5': [1080, 1350], '1:1': [1080, 1080], '9:16': [1080, 1920] };
  var DESIGN_DEFAULTS = {
    align: 'left', spacing: 28, imageZoom: 1, imageOffsetY: 70, imageHeight: 1,
    titleWidth: 1, bodyWidth: 1, titleOffsetY: 0, bodyOffsetY: 0, authorOffsetY: 0,
    showAuthorAvatar: true, showAuthorName: true, showAuthorHandle: true, authorHidden: false,
    titleHighlights: [], bodyHighlights: [], titleTextStyles: []
  };
  // Medidas do Slide.dc.html (px no canvas de 1080).
  var M = {
    pad: '90px 90px 120px', authorAv: 84, authorIni: 36, authorName: 32, authorHandle: 28, authorGap: 22,
    titleW: 900, bodyW: 880, cardMargin: 70, cardRadius: 36,
    pagerBottom: 44, pagerSide: 90, pagerFont: 22
  };

  /* ------------------------------------------------------------------ */
  /* Funções puras                                                      */
  /* ------------------------------------------------------------------ */

  // 'top' (nome do protótipo) = 'half'; 'square' fica aceito por compatibilidade (desenha como cartão).
  function normalizeImageMode(m) {
    if (m === 'top') return 'half';
    return (PHOTO_LABELS[m] || m === 'square') ? m : 'none';
  }

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // Design efetivo = padrões ← estilo ← look (carrossel) ← slide.design (null/undefined = herda).
  function resolveDesign(slide, style, format, look) {
    var st = (typeof style === 'string' ? STYLES_FALLBACK[style] : style) || {};
    var d = {};
    Object.keys(DESIGN_DEFAULTS).forEach(function (k) {
      var v = DESIGN_DEFAULTS[k];
      d[k] = Array.isArray(v) ? v.slice() : v;
    });
    d.bg = st.bg; d.fg = st.fg; d.accent = st.accent;
    d.titleSize = st.title; d.bodySize = st.body;
    d.imageMode = st.image || 'none';
    d.upper = !!st.upper;
    var L = look || {};
    ['bg', 'fg', 'accent'].forEach(function (k) { if (normHex(L[k])) d[k] = L[k]; });
    if (L.align === 'left' || L.align === 'center' || L.align === 'right' || L.align === 'justify') d.align = L.align;
    if (isNum(L.titleSize) && L.titleSize > 0) d.titleSize = L.titleSize;
    if (isNum(L.bodySize) && L.bodySize > 0) d.bodySize = L.bodySize;
    if (isNum(L.gap)) d.spacing = Math.max(0, Math.min(80, L.gap));
    if (L.showAuthor === false) d.authorHidden = true;
    var lm = L.imageMode || L.photo;
    if (lm) d.imageMode = lm;
    if (typeof L.upper === 'boolean') d.upper = L.upper;
    var own = (slide && slide.design) || {};
    Object.keys(own).forEach(function (k) {
      if (own[k] !== null && own[k] !== undefined) d[k] = own[k];
    });
    d.imageMode = normalizeImageMode(d.imageMode);
    var fmt = FORMATS[format] || FORMATS['4:5'];
    d.W = fmt[0]; d.H = fmt[1];
    return d;
  }

  // Contraste WCAG 2.x entre duas cores hex (#rgb ou #rrggbb). null se alguma for inválida.
  function relLum(hex) {
    var n = normHex(hex);
    if (!n) return null;
    var c = [1, 3, 5].map(function (i) {
      var v = parseInt(n.substr(i, 2), 16) / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function contrastRatio(a, b) {
    var x = relLum(a), y = relLum(b);
    if (x === null || y === null) return null;
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  }

  // minúscula que preserva o comprimento (para os índices baterem com o texto original)
  function lowerSafe(s) {
    var out = '';
    for (var i = 0; i < s.length; i++) {
      var c = s.charAt(i), l = c.toLowerCase();
      out += l.length === c.length ? l : c;
    }
    return out;
  }

  // Máscara de destaque: termos do mais longo ao mais curto, todas as ocorrências
  // (da esquerda para a direita), sem sobrepor o que já foi marcado.
  function highlightMask(text, terms) {
    var mask = new Array(text.length);
    for (var i = 0; i < mask.length; i++) mask[i] = false;
    var low = lowerSafe(text);
    var seen = {};
    var list = (terms || []).map(function (t) { return lowerSafe(String(t == null ? '' : t).trim()); })
      .filter(function (t) { if (!t || seen[t]) return false; seen[t] = true; return true; })
      .sort(function (a, b) { return b.length - a.length; });
    list.forEach(function (t) {
      var from = 0;
      for (;;) {
        var at = low.indexOf(t, from);
        if (at < 0) break;
        var free = true;
        for (var k = at; k < at + t.length; k++) if (mask[k]) { free = false; break; }
        if (free) {
          for (var j = at; j < at + t.length; j++) mask[j] = true;
          from = at + t.length;
        } else {
          from = at + 1;
        }
      }
    });
    return mask;
  }

  function highlightSegments(text, terms) {
    text = String(text == null ? '' : text);
    if (!text) return [];
    var mask = highlightMask(text, terms);
    var segs = [];
    for (var i = 0; i < text.length; i++) {
      var last = segs[segs.length - 1];
      if (last && last.hl === mask[i]) last.text += text.charAt(i);
      else segs.push({ text: text.charAt(i), hl: mask[i] });
    }
    return segs;
  }

  // Segmentos com destaque + escala de trecho: [{text, hl, scale}]
  function richSegments(text, terms, textStyles) {
    text = String(text == null ? '' : text);
    var mask = highlightMask(text, terms);
    var scale = new Array(text.length);
    for (var i = 0; i < text.length; i++) scale[i] = 1;
    (textStyles || []).forEach(function (r) {
      if (!r || !(r.scale > 0)) return;
      var s = Math.max(0, r.start | 0), e = Math.min(text.length, r.end | 0);
      for (var k = s; k < e; k++) scale[k] = r.scale; // [start,end)
    });
    var segs = [];
    for (var j = 0; j < text.length; j++) {
      var l = segs[segs.length - 1];
      if (l && l.hl === mask[j] && l.scale === scale[j]) l.text += text.charAt(j);
      else segs.push({ text: text.charAt(j), hl: mask[j], scale: scale[j] });
    }
    return segs;
  }

  function fnv1a(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619) >>> 0;
    }
    return h >>> 0;
  }

  function formatCount(n) {
    if (n >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
    return String(n);
  }

  // Métricas falsas determinísticas: mesmo (id, idx) => mesmos números.
  function fakeMetrics(id, idx) {
    var h = fnv1a(String(id) + ':' + String(idx));
    var replies = 12 + (h % 900);
    var reposts = 40 + ((h >>> 3) % 2600);
    var likes = 300 + ((h >>> 6) % 48000);
    var views = likes * (8 + ((h >>> 10) % 20));
    var unit = (h >>> 4) % 3, v = h >>> 8;
    var time = unit === 0 ? (5 + v % 55) + 'min' : unit === 1 ? (1 + v % 23) + 'h' : (1 + v % 6) + 'd';
    return {
      replies: replies, reposts: reposts, likes: likes, views: views, time: time,
      repliesText: formatCount(replies), repostsText: formatCount(reposts),
      likesText: formatCount(likes), viewsText: formatCount(views)
    };
  }

  /* ------------------------------------------------------------------ */
  /* Utilidades de cor / DOM                                            */
  /* ------------------------------------------------------------------ */

  function normHex(c) {
    c = String(c == null ? '' : c);
    if (/^#[0-9a-fA-F]{3}$/.test(c)) c = '#' + c[1] + c[1] + c[2] + c[2] + c[3] + c[3];
    return /^#[0-9a-fA-F]{6}$/.test(c) ? c.toLowerCase() : null;
  }
  // rgba() a partir de hex; cor inválida volta como veio.
  function rgba(c, a) {
    var n = normHex(c);
    if (!n) return c;
    var v = parseInt(n.slice(1), 16);
    return 'rgba(' + ((v >> 16) & 255) + ',' + ((v >> 8) & 255) + ',' + (v & 255) + ',' + a + ')';
  }

  function h(tag, css, parent, text) {
    var e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text != null) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }

  // Preenche `node` com segmentos (destaque e escala de trecho) usando só text nodes.
  function fillRich(node, text, terms, textStyles, accent, fontSize) {
    richSegments(text, terms, textStyles).forEach(function (sg) {
      if (!sg.hl && sg.scale === 1) { node.appendChild(document.createTextNode(sg.text)); return; }
      var sp = document.createElement('span');
      if (sg.hl) sp.style.color = accent;
      if (sg.scale !== 1) sp.style.fontSize = Math.round(fontSize * sg.scale) + 'px';
      sp.appendChild(document.createTextNode(sg.text));
      node.appendChild(sp);
    });
  }

  /* ------------------------------------------------------------------ */
  /* Autor / colaboração                                                */
  /* ------------------------------------------------------------------ */

  function collabVisible(collab, index, total) {
    if (!collab || !collab.enabled) return false;
    var sc = collab.scope || 'all';
    if (sc === 'first_last') return index === 0 || index === total - 1;
    if (sc === 'last') return index === total - 1;
    return true;
  }

  function atHandle(s) {
    s = String(s || '').trim().replace(/^@+/, '');
    return s ? '@' + s : '';
  }

  // Círculo de 84 px na cor de destaque: foto (avatar) ou a inicial na cor do fundo.
  function avatarEl(parent, person, ctx, d, overlap) {
    var size = M.authorAv;
    var box = h('div',
      'width:' + size + 'px;height:' + size + 'px;border-radius:50%;flex:none;overflow:hidden;box-sizing:border-box;' +
      'background:' + d.accent + ';color:' + d.bg + ';display:flex;align-items:center;justify-content:center;' +
      (overlap ? 'margin-left:-' + Math.round(size * 0.3) + 'px;border:4px solid ' + d.bg + ';' : ''), parent);
    var url = person.avatar ? (typeof ctx.assetUrl === 'function' ? ctx.assetUrl(person.avatar) : person.avatar) : null;
    if (url) {
      var im = h('img', 'width:100%;height:100%;object-fit:cover;display:block', box);
      im.draggable = false; im.alt = '';
      im.src = url;
    } else {
      var ini = String(person.name || person.handle || '?').replace(/^@/, '').trim().charAt(0).toUpperCase() || '?';
      h('span', 'font-weight:800;font-size:' + M.authorIni + 'px;line-height:1', box, ini);
    }
    return box;
  }

  function buildAuthor(parent, ctx, d) {
    var id = ctx.identity || {}, co = ctx.collab || {};
    var withCo = collabVisible(co, ctx.index, ctx.total);
    var row = h('div', 'display:flex;align-items:center;gap:' + M.authorGap + 'px;flex:none;text-align:left', parent);
    if (d.showAuthorAvatar) {
      var avs = h('div', 'display:flex;align-items:center;flex:none', row);
      avatarEl(avs, id, ctx, d, false);
      if (withCo && (co.mode === 'avatar' || co.avatar || co.mode === 'two_names' || co.mode === 'two_handles')) {
        avatarEl(avs, co, ctx, d, true);
      }
    }
    var txt = h('div', 'display:flex;flex-direction:column;gap:2px;min-width:0', row);
    var mode = co.mode || 'two_names';
    var nameStr = id.name || '', handleStr = atHandle(id.handle);
    if (withCo) {
      if (mode === 'two_names' && co.name) nameStr = (nameStr ? nameStr + ' & ' : '') + co.name;
      else if (mode === 'two_handles' && co.handle) handleStr = (handleStr ? handleStr + ' & ' : '') + atHandle(co.handle);
      else if (mode === 'handle') { nameStr = ''; handleStr = [handleStr, atHandle(co.handle)].filter(Boolean).join(' & '); }
    }
    if (d.showAuthorName && nameStr) {
      h('span', 'font-size:' + M.authorName + 'px;font-weight:800;line-height:1.2;overflow-wrap:anywhere', txt, nameStr);
    }
    if (d.showAuthorHandle && handleStr) {
      h('span', 'font-size:' + M.authorHandle + 'px;font-weight:400;line-height:1.2;color:' + rgba(d.fg, 0.62), txt, handleStr);
    }
    return row;
  }

  function authorShown(ctx, d) {
    if (d.authorHidden) return false;
    var id = ctx.identity || {};
    if (!(id.name || id.handle || id.avatar)) return false;
    return d.showAuthorAvatar || d.showAuthorName || d.showAuthorHandle;
  }

  /* ------------------------------------------------------------------ */
  /* Modo editável                                                      */
  /* ------------------------------------------------------------------ */

  var PART_LABEL = { title: 'título', body: 'texto', author: 'autor', image: 'imagem' };

  // Marca `partEl` como parte editável e devolve o wrapper (com a alça ↕) quando selecionada.
  function wirePart(partEl, wrap, part, ctx, d) {
    var ed = ctx.editable;
    if (!ed) return;
    var selected = ed.selected === part;
    partEl.setAttribute('data-slide-part', part);
    partEl.style.cursor = selected ? 'text' : 'pointer';
    if (!selected) {
      partEl.addEventListener('click', function (ev) {
        if (typeof ed.onSelect === 'function') { ev.stopPropagation(); ed.onSelect(part); }
      });
      return;
    }
    partEl.style.outline = '4px dashed ' + d.accent;
    partEl.style.outlineOffset = '10px';
    if (part === 'title' || part === 'body') {
      partEl.contentEditable = 'plaintext-only';
      if (partEl.contentEditable !== 'plaintext-only') partEl.contentEditable = 'true';
      partEl.spellcheck = false;
      var done = false;
      var commit = function () {
        if (done) return; done = true;
        var txt = (partEl.innerText || partEl.textContent || '').replace(/\r/g, '').replace(/\n$/, '');
        if (typeof ed.onCommit === 'function') ed.onCommit(part, txt);
      };
      partEl.addEventListener('blur', commit);
      partEl.addEventListener('keydown', function (ev) {
        if (ev.key === 'Escape') { ev.preventDefault(); partEl.blur(); }
      });
      setTimeout(function () {
        if (!partEl.isConnected) return;
        partEl.focus();
        var sel = window.getSelection && window.getSelection();
        if (sel) { var r = document.createRange(); r.selectNodeContents(partEl); r.collapse(false); sel.removeAllRanges(); sel.addRange(r); }
      }, 0);
    }
    if (part === 'image') partEl.setAttribute('data-drag-part', 'image');
    if (wrap && part !== 'image') {
      var hd = h('button',
        'position:absolute;left:-76px;top:50%;transform:translateY(-50%);width:56px;height:56px;border-radius:50%;' +
        'border:3px solid ' + d.bg + ';background:' + d.accent + ';color:' + d.bg + ';font:800 30px/1 ' + FONT + ';' +
        'cursor:ns-resize;display:flex;align-items:center;justify-content:center;padding:0;touch-action:none', wrap, '↕');
      hd.type = 'button';
      hd.setAttribute('data-drag-part', part);
      hd.setAttribute('aria-label', 'Mover ' + PART_LABEL[part]);
    }
  }

  /* ------------------------------------------------------------------ */
  /* Imagem                                                             */
  /* ------------------------------------------------------------------ */

  function imageUrl(slide, ctx) {
    if (!slide.image) return null;
    return typeof ctx.assetUrl === 'function' ? ctx.assetUrl(slide.image) : slide.image;
  }

  function fillImage(box, url, d) {
    var im = h('img',
      'position:absolute;inset:0;width:100%;height:100%;object-fit:cover;object-position:center ' + d.imageOffsetY + '%;' +
      'transform:scale(' + d.imageZoom + ');display:block', box);
    im.draggable = false; im.alt = '';
    im.src = url;
    return im;
  }

  // Placeholder listrado do protótipo, com a descrição da foto (image_prompt) em monoespaçada.
  function placeholder(box, d, label, top) {
    box.style.background = 'repeating-linear-gradient(135deg,' + rgba(d.fg, 0.07) + ' 0 3px,transparent 3px 24px),' + rgba(d.fg, 0.06);
    var wrap = h('div', 'position:absolute;inset:0;display:flex;justify-content:center;box-sizing:border-box;' +
      (top ? 'align-items:flex-start;padding:160px 40px 40px' : 'align-items:center;padding:40px'), box);
    h('span', 'font-family:' + MONO + ';font-size:26px;color:' + rgba(d.fg, 0.62) + ';max-width:760px;text-align:center;' +
      'line-height:1.4;overflow-wrap:anywhere;white-space:pre-wrap', wrap, label);
    box.setAttribute('data-photo-placeholder', '1');
  }

  /* ------------------------------------------------------------------ */
  /* render                                                             */
  /* ------------------------------------------------------------------ */

  function resolveCtx(ctx) {
    ctx = ctx || {};
    var style = typeof ctx.style === 'string' ? STYLES_FALLBACK[ctx.style] : ctx.style;
    var out = {};
    Object.keys(ctx).forEach(function (k) { out[k] = ctx[k]; });
    out.style = style || STYLES_FALLBACK[ctx.styleName] || STYLES_FALLBACK.editorial;
    out.format = FORMATS[ctx.format] ? ctx.format : '4:5';
    var fmt = FORMATS[out.format];
    out.W = ctx.W || fmt[0]; out.H = ctx.H || fmt[1];
    out.index = ctx.index || 0; out.total = ctx.total || 1;
    out.exporting = ctx.exporting === true;
    if (ctx.editable === true) out.editable = {};
    return out;
  }

  function render(slide, ctx0) {
    slide = slide || {};
    var ctx = resolveCtx(ctx0);
    var d = resolveDesign(slide, ctx.style, ctx.format, ctx.look);
    d.W = ctx.W; d.H = ctx.H;
    var rootEl = h('div',
      'position:relative;display:flex;flex-direction:column;overflow:hidden;box-sizing:border-box;' +
      'width:' + d.W + 'px;height:' + d.H + 'px;background:' + d.bg + ';color:' + d.fg + ';font-family:' + FONT + ';' +
      'text-align:' + d.align + ';-webkit-font-smoothing:antialiased');
    rootEl.setAttribute('data-carousel-slide', String(ctx.index));
    rootEl.setAttribute('data-image-mode', d.imageMode);
    if (ctx.editable) rootEl.setAttribute('data-slide-editable', '1');
    else { rootEl.setAttribute('role', 'img'); rootEl.setAttribute('aria-label', 'Slide ' + (ctx.index + 1) + ' de ' + ctx.total + ': ' + (slide.title || '')); }

    buildSlide(rootEl, slide, ctx, d);
    buildPager(rootEl, ctx, d);
    return rootEl;
  }

  // Pílula "N/M" no canto inferior direito (borda 2 px na cor de destaque, fundo do slide).
  function buildPager(rootEl, ctx, d) {
    h('div',
      'position:absolute;bottom:' + M.pagerBottom + 'px;right:' + M.pagerSide + 'px;z-index:3;font-size:' + M.pagerFont + 'px;' +
      'font-weight:700;line-height:1.2;border:2px solid ' + d.accent + ';color:' + d.accent + ';background:' + d.bg + ';' +
      'border-radius:999px;padding:6px 18px',
      rootEl, (ctx.index + 1) + '/' + ctx.total);
  }

  function alignItems(a) { return a === 'center' ? 'center' : a === 'right' ? 'flex-end' : 'flex-start'; }

  // Altura da foto: Em cima/Embaixo 40 % (42 % em 9:16); Cartão 36 % (34 % em 9:16) — Slide.dc.html.
  function photoHeight(mode, d) {
    var tall = d.H / d.W > 1.5;
    var card = mode === 'card' || mode === 'square';
    var base = card ? (tall ? 0.34 : 0.36) : (tall ? 0.42 : 0.40);
    var ih = isNum(d.imageHeight) && d.imageHeight > 0 ? d.imageHeight : 1;
    return Math.round(Math.min(d.H * base * ih, d.H * 0.72));
  }

  function buildSlide(rootEl, slide, ctx, d) {
    var mode = d.imageMode, url = imageUrl(slide, ctx), ed = ctx.editable;
    // Sem imagem: no editor/prévia aparece o placeholder com a descrição; exportando, vira "sem foto".
    var showImg = mode !== 'none' && (!!url || !ctx.exporting);
    var label = String(slide.image_prompt || '').trim() || 'Sem imagem';
    var full = showImg && mode === 'full';

    if (full) {
      var fb = h('div', 'position:absolute;inset:0;overflow:hidden', rootEl);
      if (url) fillImage(fb, url, d); else placeholder(fb, d, label, true);
      h('div', 'position:absolute;inset:0;pointer-events:none;background:linear-gradient(180deg,' +
        rgba(d.bg, 0) + ' 25%,' + rgba(d.bg, 0.9) + ' 62%,' + d.bg + ' 100%)', fb);
      wirePart(fb, null, 'image', ctx, d);
    }

    function photoBox(where) {
      var card = mode === 'card' || mode === 'square';
      var css = 'position:relative;flex:none;overflow:hidden;box-sizing:border-box;height:' + photoHeight(mode, d) + 'px;' +
        (card ? 'margin:' + M.cardMargin + 'px ' + M.cardMargin + 'px 0;border-radius:' + M.cardRadius + 'px'
              : 'width:100%');
      var box = h('div', css, rootEl);
      box.setAttribute('data-photo', where);
      if (url) fillImage(box, url, d); else placeholder(box, d, label, false);
      wirePart(box, null, 'image', ctx, d);
      return box;
    }

    if (showImg && (mode === 'half' || mode === 'card' || mode === 'square')) photoBox('top');

    var area = h('div',
      'position:relative;z-index:1;flex:1;min-height:0;box-sizing:border-box;display:flex;flex-direction:column;' +
      'justify-content:' + (full ? 'flex-end' : 'center') + ';align-items:' + alignItems(d.align) + ';' +
      'gap:' + d.spacing + 'px;padding:' + M.pad, rootEl);

    // Autor
    if (authorShown(ctx, d)) {
      var aw = h('div', 'position:relative;flex:none;transform:translateY(' + (d.authorOffsetY || 0) + 'px)', area);
      var ar = buildAuthor(aw, ctx, d);
      wirePart(ar, aw, 'author', ctx, d);
    }

    // Título: peso 800, line-height 1.08, tracking −1,5 px; palavra destacada na cor de destaque.
    if (slide.title || ed) {
      var tw = h('div', 'position:relative;flex:none;width:100%;max-width:' + Math.round(M.titleW * d.titleWidth) + 'px;' +
        'transform:translateY(' + (d.titleOffsetY || 0) + 'px)', area);
      var tt = h('div',
        'font-size:' + d.titleSize + 'px;font-weight:800;line-height:1.08;letter-spacing:-1.5px;white-space:pre-wrap;' +
        'overflow-wrap:anywhere;text-transform:' + (d.upper ? 'uppercase' : 'none') + ';outline-offset:10px;min-height:1em', tw);
      tt.setAttribute('data-slide-title', '1');
      fillRich(tt, slide.title || '', [slide.highlight].concat(d.titleHighlights || []), d.titleTextStyles, d.accent, d.titleSize);
      wirePart(tt, tw, 'title', ctx, d);
    }

    // Texto: line-height 1.38, opacidade 0.88.
    if (slide.body || ed) {
      var bw = h('div', 'position:relative;flex:none;width:100%;max-width:' + Math.round(M.bodyW * d.bodyWidth) + 'px;' +
        'transform:translateY(' + (d.bodyOffsetY || 0) + 'px)', area);
      var bt = h('div', 'font-size:' + d.bodySize + 'px;font-weight:400;line-height:1.38;opacity:.88;white-space:pre-wrap;' +
        'overflow-wrap:anywhere;outline-offset:10px;min-height:1em', bw);
      bt.setAttribute('data-slide-body', '1');
      fillRich(bt, slide.body || '', d.bodyHighlights || [], null, d.accent, d.bodySize);
      wirePart(bt, bw, 'body', ctx, d);
    }

    if (showImg && mode === 'bottom') photoBox('bottom');
  }

  /* ------------------------------------------------------------------ */
  /* mountScaled                                                        */
  /* ------------------------------------------------------------------ */

  // Monta o slide numa caixa de `width` px (altura proporcional). Devolve {wrapper, slideEl, scale}.
  function mountScaled(container, slide, ctx0, width) {
    var ctx = resolveCtx(ctx0);
    var scale = width / ctx.W;
    var wrapper = h('div', 'position:relative;overflow:hidden;border-radius:12px;width:' + width + 'px;height:' + (ctx.H * scale) + 'px;flex:none');
    var el = render(slide, ctx0);
    el.style.position = 'absolute';
    el.style.top = '0'; el.style.left = '0';
    el.style.transformOrigin = 'top left';
    el.style.transform = 'scale(' + scale + ')';
    wrapper.appendChild(el);
    if (container) {
      while (container.firstChild) container.removeChild(container.firstChild);
      container.appendChild(wrapper);
    }
    return { wrapper: wrapper, slideEl: el, scale: scale };
  }

  var api = {
    render: render,
    mountScaled: mountScaled,
    highlightSegments: highlightSegments,
    fakeMetrics: fakeMetrics,
    resolveDesign: resolveDesign,
    contrastRatio: contrastRatio,
    normalizeImageMode: normalizeImageMode,
    STYLES_FALLBACK: STYLES_FALLBACK,
    STYLE_LABELS: STYLE_LABELS,
    PHOTO_LABELS: PHOTO_LABELS,
    FORMATS: FORMATS,
    DESIGN_DEFAULTS: DESIGN_DEFAULTS,
    formatCount: formatCount
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.CarouselSlide = api;
})(typeof window !== 'undefined' ? window : undefined);
