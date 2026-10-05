/*
 * carousel-slide.js — desenhista PURO de slide de carrossel.
 * Sem dependência do app (nada de fetch, nada de app.js). Roda no navegador e,
 * para as funções puras (highlightSegments, fakeMetrics, resolveDesign), também em Node.
 *
 * SEGURANÇA: todo texto entra por textContent/createTextNode, nunca por innerHTML.
 * Cores só inline (o slide é conteúdo, não UI). Regra de desenho: docs/CARROSSEL-PLANO.md §5.2.
 */
(function (root) {
  'use strict';

  var FONT = "'Plus Jakarta Sans', system-ui, -apple-system, 'Segoe UI', sans-serif";
  var SVG_NS = 'http://www.w3.org/2000/svg';

  // Espelho de carousel/styles.py, usado só quando o chamador não passa ctx.style completo.
  var STYLES_FALLBACK = {
    editorial:    { bg: '#f4f1ea', fg: '#14110f', accent: '#c1440e', image: 'half', title: 84,  body: 34, upper: true },
    dark:         { bg: '#0b0b0c', fg: '#f7f5f2', accent: '#ff5c2b', image: 'half', title: 88,  body: 34, upper: true },
    moderno:      { bg: '#101820', fg: '#ffffff', accent: '#00e0a4', image: 'half', title: 96,  body: 36, upper: true },
    minimalista:  { bg: '#ffffff', fg: '#111111', accent: '#111111', image: 'none', title: 76,  body: 34, upper: false },
    viral:        { bg: '#120b2e', fg: '#ffffff', accent: '#ffe14d', image: 'half', title: 104, body: 38, upper: true },
    storytelling: { bg: '#0a0a0a', fg: '#ffffff', accent: '#ff9f1c', image: 'full', title: 92,  body: 34, upper: true },
    twitter:      { bg: '#ffffff', fg: '#111111', accent: '#1d9bf0', image: 'none', title: 58,  body: 42, upper: false }
  };
  var FORMATS = { '4:5': [1080, 1350], '1:1': [1080, 1080], '9:16': [1080, 1920] };
  var DESIGN_DEFAULTS = {
    align: 'left', spacing: 28, imageZoom: 1, imageOffsetY: 70, imageHeight: 1,
    titleWidth: 1, bodyWidth: 1, titleOffsetY: 0, bodyOffsetY: 0, authorOffsetY: 0,
    showAuthorAvatar: true, showAuthorName: true, showAuthorHandle: true, authorHidden: false,
    titleHighlights: [], bodyHighlights: [], titleTextStyles: []
  };

  /* ------------------------------------------------------------------ */
  /* Funções puras                                                      */
  /* ------------------------------------------------------------------ */

  // Design efetivo = padrões ← estilo ← slide.design (null/undefined = herda).
  function resolveDesign(slide, style, format) {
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
    var own = (slide && slide.design) || {};
    Object.keys(own).forEach(function (k) {
      if (own[k] !== null && own[k] !== undefined) d[k] = own[k];
    });
    var fmt = FORMATS[format] || FORMATS['4:5'];
    d.W = fmt[0]; d.H = fmt[1];
    return d;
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
    c = String(c || '#000000');
    if (/^#[0-9a-fA-F]{3}$/.test(c)) c = '#' + c[1] + c[1] + c[2] + c[2] + c[3] + c[3];
    return /^#[0-9a-fA-F]{6}$/.test(c) ? c : null;
  }
  function withAlpha(c, aa) { var n = normHex(c); return n ? n + aa : c; }

  function h(tag, css, parent, text) {
    var e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text != null) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }

  function svgIcon(size, color, pathD, filled) {
    var s = document.createElementNS(SVG_NS, 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('width', size); s.setAttribute('height', size);
    s.setAttribute('aria-hidden', 'true');
    s.style.cssText = 'flex:none;display:block';
    var p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', pathD);
    p.setAttribute('fill', filled ? color : 'none');
    p.setAttribute('stroke', color);
    p.setAttribute('stroke-width', '2');
    p.setAttribute('stroke-linecap', 'round');
    p.setAttribute('stroke-linejoin', 'round');
    s.appendChild(p);
    return s;
  }

  // Selo de verificado em SVG próprio (estrela serrilhada + check), criado via createElementNS.
  function verifiedBadge(size) {
    var s = document.createElementNS(SVG_NS, 'svg');
    s.setAttribute('viewBox', '0 0 24 24');
    s.setAttribute('width', size); s.setAttribute('height', size);
    s.setAttribute('aria-label', 'Verificado');
    s.setAttribute('role', 'img');
    s.style.cssText = 'flex:none;display:block';
    var a = document.createElementNS(SVG_NS, 'path');
    a.setAttribute('d', 'M12 1.5l2.6 1.9 3.2-.2 1 3 2.7 1.8-.9 3.1.9 3.1-2.7 1.8-1 3-3.2-.2L12 22.5l-2.6-1.9-3.2.2-1-3-2.7-1.8.9-3.1-.9-3.1 2.7-1.8 1-3 3.2.2z');
    a.setAttribute('fill', '#1d9bf0');
    var b = document.createElementNS(SVG_NS, 'path');
    b.setAttribute('d', 'M7.6 12.3l3 3 5.8-6');
    b.setAttribute('fill', 'none');
    b.setAttribute('stroke', '#ffffff');
    b.setAttribute('stroke-width', '2.4');
    b.setAttribute('stroke-linecap', 'round');
    b.setAttribute('stroke-linejoin', 'round');
    s.appendChild(a); s.appendChild(b);
    return s;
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

  // Corpo do tweet: destaque + hashtags (peso 500, cor de destaque).
  function fillTweetText(node, text, terms, accent) {
    highlightSegments(text, terms).forEach(function (sg) {
      if (sg.hl) {
        var s = h('span', 'color:' + accent, node);
        s.appendChild(document.createTextNode(sg.text));
        return;
      }
      var re = /#[\p{L}\p{N}_]+/gu, pos = 0, m;
      while ((m = re.exec(sg.text))) {
        if (m.index > pos) node.appendChild(document.createTextNode(sg.text.slice(pos, m.index)));
        var t = h('span', 'color:' + accent + ';font-weight:500', node);
        t.appendChild(document.createTextNode(m[0]));
        pos = m.index + m[0].length;
      }
      if (pos < sg.text.length) node.appendChild(document.createTextNode(sg.text.slice(pos)));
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
    s = String(s || '').trim();
    return s ? (s.charAt(0) === '@' ? s : '@' + s) : '';
  }

  function avatarEl(parent, size, border, person, ctx, d, overlap) {
    var box = h('div',
      'width:' + size + 'px;height:' + size + 'px;border-radius:50%;flex:none;overflow:hidden;' +
      'box-sizing:border-box;border:' + border + 'px solid ' + d.accent + ';background:' + d.accent + ';' +
      'display:flex;align-items:center;justify-content:center;' +
      (overlap ? 'margin-left:-' + Math.round(size * 0.36) + 'px;' : ''), parent);
    var url = person.avatar ? (typeof ctx.assetUrl === 'function' ? ctx.assetUrl(person.avatar) : person.avatar) : null;
    if (url) {
      var im = h('img', 'width:100%;height:100%;object-fit:cover;display:block', box);
      im.draggable = false; im.alt = '';
      im.src = url;
    } else {
      var ini = String(person.name || person.handle || '?').replace(/^@/, '').trim().charAt(0).toUpperCase() || '?';
      h('span', 'font-weight:800;font-size:' + Math.round(size * 0.42) + 'px;color:' + d.bg + ';line-height:1', box, ini);
    }
    return box;
  }

  // Linha do autor. nameSize/handleSize/avSize variam entre o slide comum e o twitter.
  function buildAuthor(parent, ctx, d, opts) {
    var id = ctx.identity || {}, co = ctx.collab || {};
    var withCo = collabVisible(co, ctx.index, ctx.total);
    var row = h('div', 'display:flex;align-items:center;gap:22px;flex:none', parent);
    if (d.showAuthorAvatar) {
      var avs = h('div', 'display:flex;align-items:center;flex:none', row);
      avatarEl(avs, opts.av, opts.av > 100 ? 4 : 3, id, ctx, d, false);
      if (withCo && (co.mode === 'avatar' || co.avatar || co.mode === 'two_names' || co.mode === 'two_handles')) {
        avatarEl(avs, opts.av, opts.av > 100 ? 4 : 3, co, ctx, d, true);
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
      var nl = h('div', 'display:flex;align-items:center;gap:10px;font-size:' + opts.name + 'px;font-weight:800;line-height:1.15;color:' + d.fg, txt);
      h('span', 'min-width:0;overflow-wrap:anywhere', nl, nameStr);
      nl.appendChild(verifiedBadge(Math.round(opts.name * 0.95)));
    }
    if (d.showAuthorHandle && handleStr) {
      h('div', 'font-size:' + opts.handle + 'px;font-weight:400;opacity:.7;line-height:1.2;color:' + d.fg, txt, handleStr);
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

  function placeholder(box, d) {
    box.style.background = withAlpha(d.accent, '22');
    h('div', 'position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font:600 28px ' + FONT + ';color:' + d.fg + ';opacity:.6', box, 'Sem imagem');
  }

  /* ------------------------------------------------------------------ */
  /* render                                                             */
  /* ------------------------------------------------------------------ */

  function resolveCtx(ctx) {
    ctx = ctx || {};
    var style = typeof ctx.style === 'string' ? STYLES_FALLBACK[ctx.style] : ctx.style;
    var out = {};
    Object.keys(ctx).forEach(function (k) { out[k] = ctx[k]; });
    out.style = style || STYLES_FALLBACK.editorial;
    out.format = ctx.format || '4:5';
    var fmt = FORMATS[out.format] || FORMATS['4:5'];
    out.W = ctx.W || fmt[0]; out.H = ctx.H || fmt[1];
    out.index = ctx.index || 0; out.total = ctx.total || 1;
    if (ctx.editable === true) out.editable = {};
    return out;
  }

  function render(slide, ctx0) {
    slide = slide || {};
    var ctx = resolveCtx(ctx0);
    var d = resolveDesign(slide, ctx.style, ctx.format);
    d.W = ctx.W; d.H = ctx.H;
    // ctx.style não traz o nome do estilo: aceita ctx.styleName / style.name e, na falta, reconhece
    // a assinatura do estilo twitter (único com accent #1d9bf0, título 58 e corpo 42).
    var isTw = ctx.styleName === 'twitter' || ctx.style.name === 'twitter' ||
      (ctx.style.accent === '#1d9bf0' && ctx.style.title === 58 && ctx.style.body === 42);
    var rootEl = h('div',
      'position:relative;display:flex;flex-direction:column;overflow:hidden;box-sizing:border-box;' +
      'width:' + d.W + 'px;height:' + d.H + 'px;background:' + d.bg + ';color:' + d.fg + ';font-family:' + FONT + ';' +
      'text-align:' + (d.align === 'justify' ? 'justify' : d.align) + ';-webkit-font-smoothing:antialiased');
    rootEl.setAttribute('data-carousel-slide', String(ctx.index));
    if (ctx.editable) rootEl.setAttribute('data-slide-editable', '1');
    else { rootEl.setAttribute('role', 'img'); rootEl.setAttribute('aria-label', 'Slide ' + (ctx.index + 1) + ' de ' + ctx.total + ': ' + (slide.title || '')); }

    if (isTw) buildTwitter(rootEl, slide, ctx, d);
    else buildCommon(rootEl, slide, ctx, d);
    buildPager(rootEl, ctx, d);
    return rootEl;
  }

  function buildPager(rootEl, ctx, d) {
    var side = d.align === 'right' ? 'left:90px' : 'right:90px';
    h('div',
      'position:absolute;bottom:44px;' + side + ';z-index:3;font-size:20px;font-weight:700;opacity:.75;line-height:1.2;' +
      'border:2px solid ' + d.accent + ';color:' + d.accent + ';border-radius:999px;padding:6px 18px',
      rootEl, (ctx.index + 1) + '/' + ctx.total);
  }

  function alignItems(a) { return a === 'center' ? 'center' : a === 'right' ? 'flex-end' : 'flex-start'; }

  function buildCommon(rootEl, slide, ctx, d) {
    var mode = d.imageMode, url = imageUrl(slide, ctx), ed = ctx.editable;
    var want = mode !== 'none';
    var showImg = want && (url || ed);
    var ih = d.imageHeight, W = d.W, H = d.H;

    // imagem de bloco (topo / rodapé) fica fora da área de texto
    function edgeImage(where) {
      var hh = where === 'top' ? Math.min(H * 0.38 * ih, H * 0.72) : H * 0.36 * ih;
      var box = h('div', 'position:relative;flex:none;overflow:hidden;width:100%;height:' + hh + 'px', rootEl);
      if (url) {
        fillImage(box, url, d);
        var g = where === 'top'
          ? 'linear-gradient(180deg,' + d.bg + ' 0%,' + withAlpha(d.bg, 'cc') + ' 18%,' + withAlpha(d.bg, '00') + ' 45%),' +
            'linear-gradient(0deg,' + d.bg + ' 0%,' + withAlpha(d.bg, '00') + ' 20%)'
          // no rodapé o plano manda só o degradê inferior; acrescentamos o espelho no topo p/ emendar com o texto
          : 'linear-gradient(0deg,' + d.bg + ' 0%,' + withAlpha(d.bg, '00') + ' 24%),' +
            'linear-gradient(180deg,' + d.bg + ' 0%,' + withAlpha(d.bg, '00') + ' 24%)';
        h('div', 'position:absolute;inset:0;background:' + g + ';pointer-events:none', box);
      } else placeholder(box, d);
      wirePart(box, null, 'image', ctx, d);
      return box;
    }

    if (showImg && mode === 'full') {
      var fb = h('div', 'position:absolute;inset:0;overflow:hidden', rootEl);
      if (url) {
        fillImage(fb, url, d);
        h('div', 'position:absolute;inset:0;pointer-events:none;background:linear-gradient(180deg,' +
          withAlpha(d.bg, '22') + ' 0%,' + withAlpha(d.bg, 'dd') + ' 55%,' + d.bg + ' 100%)', fb);
      } else placeholder(fb, d);
      wirePart(fb, null, 'image', ctx, d);
    }
    if (showImg && mode === 'half') edgeImage('top');

    var edge = showImg && (mode === 'half' || mode === 'bottom');
    var area = h('div',
      'position:relative;z-index:1;flex:1;min-height:0;box-sizing:border-box;display:flex;flex-direction:column;justify-content:center;' +
      'align-items:' + alignItems(d.align) + ';gap:' + d.spacing + 'px;padding:' + (edge ? '60px 90px' : '90px'), rootEl);

    // Autor
    if (authorShown(ctx, d)) {
      var aw = h('div', 'position:relative;flex:none;transform:translateY(' + d.authorOffsetY + 'px)', area);
      var ar = buildAuthor(aw, ctx, d, { av: 94, name: 34, handle: 27 });
      wirePart(ar, aw, 'author', ctx, d);
    }

    // Título
    var titleSize = Math.round(d.titleSize * 0.86);
    if (slide.title || ed) {
      var tw = h('div', 'position:relative;flex:none;max-width:' + (900 * d.titleWidth) + 'px;width:100%;transform:translateY(' + d.titleOffsetY + 'px)', area);
      var tt = h('div',
        'font-size:' + titleSize + 'px;font-weight:800;line-height:1.08;white-space:pre-wrap;overflow-wrap:anywhere;color:' + d.fg +
        (d.upper ? ';text-transform:uppercase' : '') + ';outline-offset:10px;min-height:1em', tw);
      fillRich(tt, slide.title || '', [slide.highlight].concat(d.titleHighlights || []), d.titleTextStyles, d.accent, titleSize);
      wirePart(tt, tw, 'title', ctx, d);
    }

    // Imagem quadrada: entre título e texto
    if (showImg && mode === 'square') {
      var sq = Math.min(620 * ih, W - 140);
      var sb = h('div', 'position:relative;flex:none;overflow:hidden;border-radius:40px;width:' + sq + 'px;height:' + sq + 'px', area);
      if (url) fillImage(sb, url, d); else placeholder(sb, d);
      wirePart(sb, null, 'image', ctx, d);
    }

    // Texto
    if (slide.body || ed) {
      var bw = h('div', 'position:relative;flex:none;max-width:' + (880 * d.bodyWidth) + 'px;width:100%;transform:translateY(' + (d.spacing * 0.6 + d.bodyOffsetY) + 'px)', area);
      var bt = h('div', 'font-size:' + d.bodySize + 'px;font-weight:400;line-height:1.35;color:' + d.fg + ';outline-offset:10px;min-height:1em', bw);
      var terms = d.bodyHighlights || [];
      var selBody = ed && ed.selected === 'body';
      if (selBody) {
        // em edição: um só bloco pre-wrap, para o innerText devolver os \n certos
        bt.style.whiteSpace = 'pre-wrap'; bt.style.overflowWrap = 'anywhere';
        fillRich(bt, slide.body || '', terms, null, d.accent, d.bodySize);
      } else {
        String(slide.body || '').split('\n').forEach(function (line) {
          var p = h('p', 'margin:0;overflow-wrap:anywhere;min-height:1.35em', bt);
          fillRich(p, line, terms, null, d.accent, d.bodySize);
        });
      }
      wirePart(bt, bw, 'body', ctx, d);
    }

    // Cartão: depois do texto
    if (showImg && mode === 'card') {
      // o doc traz "min(1,2,imageHeight)" = typo de 1,2 (vírgula decimal): min(1.2, imageHeight)
      var cw = Math.min(880 * Math.min(1.2, ih), W - 140);
      var chh = Math.min(H * 0.30 * ih, H * 0.6);
      var cb = h('div', 'position:relative;flex:none;overflow:hidden;border-radius:36px;width:' + cw + 'px;height:' + chh + 'px', area);
      if (url) fillImage(cb, url, d); else placeholder(cb, d);
      wirePart(cb, null, 'image', ctx, d);
    }

    if (showImg && mode === 'bottom') edgeImage('bottom');
  }

  function buildTwitter(rootEl, slide, ctx, d) {
    var ed = ctx.editable, H = d.H, W = d.W, url = imageUrl(slide, ctx);
    var pad = H > 1400 ? '150px 76px 112px' : '94px 76px 88px';
    var area = h('div',
      'flex:1;min-height:0;box-sizing:border-box;display:flex;flex-direction:column;justify-content:center;gap:' + d.spacing + 'px;padding:' + pad, rootEl);
    var line = d.fg;

    if (authorShown(ctx, d)) {
      var aw = h('div', 'position:relative;flex:none;transform:translateY(' + d.authorOffsetY + 'px)', area);
      var ar = buildAuthor(aw, ctx, d, { av: 112, name: 38, handle: 30 });
      wirePart(ar, aw, 'author', ctx, d);
    }

    var titleSize = Math.round(d.titleSize * 0.86);
    if (slide.title || ed) {
      var tw = h('div', 'position:relative;flex:none;max-width:' + (900 * d.titleWidth) + 'px;width:100%;transform:translateY(' + d.titleOffsetY + 'px)', area);
      var tt = h('div', 'font-size:' + titleSize + 'px;font-weight:800;line-height:1.15;white-space:pre-wrap;overflow-wrap:anywhere;color:' + d.fg +
        (d.upper ? ';text-transform:uppercase' : '') + ';min-height:1em', tw);
      fillRich(tt, slide.title || '', [slide.highlight].concat(d.titleHighlights || []), d.titleTextStyles, d.accent, titleSize);
      wirePart(tt, tw, 'title', ctx, d);
    }

    if (slide.body || ed) {
      var bw = h('div', 'position:relative;flex:none;max-width:' + (880 * d.bodyWidth) + 'px;width:100%;transform:translateY(' + (d.spacing * 0.6 + d.bodyOffsetY) + 'px)', area);
      var bt = h('div', 'font-size:' + d.bodySize + 'px;font-weight:400;line-height:1.35;color:' + d.fg + ';min-height:1em', bw);
      var terms = [slide.highlight].concat(d.bodyHighlights || []);
      var selBody = ed && ed.selected === 'body';
      if (selBody) {
        bt.style.whiteSpace = 'pre-wrap'; bt.style.overflowWrap = 'anywhere';
        fillTweetText(bt, slide.body || '', terms, d.accent);
      } else {
        String(slide.body || '').split('\n').forEach(function (ln) {
          var p = h('p', 'margin:0;overflow-wrap:anywhere;min-height:1.35em', bt);
          fillTweetText(p, ln, terms, d.accent);
        });
      }
      wirePart(bt, bw, 'body', ctx, d);
    }

    if (d.imageMode !== 'none' && (url || ed)) {
      var base = d.imageMode === 'card' ? 260 : d.imageMode === 'square' ? 500 : 420;
      var ih = d.imageHeight;
      var imgH = Math.min(H * 0.52, base * ih, H * 0.31 * ih);
      var ib = h('div', 'position:relative;flex:none;overflow:hidden;width:100%;height:' + imgH + 'px;border-radius:32px;border:2px solid ' + withAlpha(d.fg, '22') + ';box-sizing:border-box', area);
      if (url) fillImage(ib, url, d); else placeholder(ib, d);
      wirePart(ib, null, 'image', ctx, d);
    }

    // Rodapé: hora, views e métricas determinísticas
    var m = fakeMetrics(slide.id || '', ctx.index);
    var muted = withAlpha(d.fg, 'a6');
    var foot = h('div', 'flex:none;display:flex;flex-direction:column;gap:22px;margin-top:6px', area);
    h('div', 'font-size:28px;color:' + muted, foot, m.time + ' · ' + m.viewsText + ' visualizações');
    h('div', 'height:2px;background:' + withAlpha(d.fg, '1f'), foot);
    var row = h('div', 'display:flex;justify-content:space-between;align-items:center;font-size:30px;color:' + muted + ';padding-right:150px', foot);
    [
      ['M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z', m.repliesText, false],
      ['M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3', m.repostsText, false],
      ['M12 21s-8-5.2-8-11a4.6 4.6 0 0 1 8-3 4.6 4.6 0 0 1 8 3c0 5.800-8 11-8 11z', m.likesText, false],
      ['M4 20V10M10 20V4M16 20v-8M22 20H2', m.viewsText, false]
    ].forEach(function (it) {
      var c = h('div', 'display:flex;align-items:center;gap:10px', row);
      c.appendChild(svgIcon(34, muted, it[0], it[2]));
      h('span', '', c, it[1]);
    });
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
    STYLES_FALLBACK: STYLES_FALLBACK,
    FORMATS: FORMATS,
    DESIGN_DEFAULTS: DESIGN_DEFAULTS,
    formatCount: formatCount
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.CarouselSlide = api;
})(typeof window !== 'undefined' ? window : undefined);
