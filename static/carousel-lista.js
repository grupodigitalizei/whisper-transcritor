/*
 * carousel-lista.js — tela "Meus carrosséis" (bloco D, handoff §4.1).
 *
 * Cabeçalho (Configurar IA só para admin + Novo carrossel), aviso de IA não configurada,
 * busca/ordenação/contador, grade com o bloco "Criar novo carrossel" e cartões com
 * miniatura do slide 1, menu ⋯ (Abrir · Duplicar · Ver como visitante · Baixar .zip ·
 * Excluir com Desfazer), estados carregando/vazio/erro/sem resultado e polling leve
 * enquanto algum carrossel está sendo criado.
 *
 * Funções puras no topo, exportadas por module.exports para os testes em Node.
 * SEGURANÇA: texto de usuário (título, nome) só por textContent. Nenhum innerHTML aqui.
 */
(function () {
  'use strict';

  var POLL_MS = 3000;
  var BUSY = { criando: true, gerando_imagens: true };
  var SORTS = [
    { value: 'recent', label: 'Mais recentes' },
    { value: 'oldest', label: 'Mais antigos' },
    { value: 'title',  label: 'Título A–Z' }
  ];
  var SORT_KEY = 'car-lista-sort';
  var THUMB_BOX = 290;     // altura da faixa da miniatura (handoff)
  var AI_KEYS = ['text', 'image', 'transcribe'];
  var AI_NAMES = { text: 'textos', image: 'imagens', transcribe: 'transcrição' };
  var STYLE_NAMES = { editorial: 'Editorial', dark: 'Dark', moderno: 'Moderno', minimalista: 'Minimalista',
                      viral: 'Viral', storytelling: 'Story', twitter: 'Twitter / X' };
  var RATIO = { '4:5': 1.25, '1:1': 1, '9:16': 16 / 9 };

  // ─────────────────────────────────────────────────────────────
  //  Funções puras
  // ─────────────────────────────────────────────────────────────

  /** Minúsculas e sem acento: "Ação" casa com "acao". */
  function normalizeText(s) {
    return String(s == null ? '' : s).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
  }

  /** Título para exibir: nunca vazio. */
  function cardTitle(item) {
    var t = item && item.title != null ? String(item.title).trim() : '';
    return t || 'Sem título';
  }

  function _stamp(item) {
    var v = item && (item.updated_at != null ? item.updated_at : item.created_at);
    var n = typeof v === 'number' ? v : Date.parse(v);
    return isNaN(n) ? 0 : n;
  }

  /** Itens cujo título contém a busca (todas as palavras, sem acento/caixa). Busca vazia devolve tudo. */
  function filterCarousels(items, query) {
    var list = Array.isArray(items) ? items : [];
    var words = normalizeText(query).split(/\s+/).filter(Boolean);
    if (!words.length) return list.slice();
    return list.filter(function (it) {
      var t = normalizeText(it && it.title);
      return words.every(function (w) { return t.indexOf(w) !== -1; });
    });
  }

  /** Ordena sem mutar. mode: 'recent' | 'oldest' | 'title'. Desempate estável por id. */
  function sortCarousels(items, mode) {
    var list = (Array.isArray(items) ? items : []).slice();
    var byId = function (a, b) { return String(a.id).localeCompare(String(b.id)); };
    if (mode === 'title') {
      var coll = new Intl.Collator('pt-BR', { sensitivity: 'base', numeric: true });
      list.sort(function (a, b) { return coll.compare(cardTitle(a), cardTitle(b)) || byId(a, b); });
    } else if (mode === 'oldest') {
      list.sort(function (a, b) { return (_stamp(a) - _stamp(b)) || byId(a, b); });
    } else {
      list.sort(function (a, b) { return (_stamp(b) - _stamp(a)) || byId(a, b); });
    }
    return list;
  }

  /** '4 carrosséis', '1 carrossel'; com busca ativa: '1 de 4 carrosséis'. */
  function countLabel(shown, total, searching) {
    var t = typeof total === 'number' ? total : shown;
    var noun = t === 1 ? 'carrossel' : 'carrosséis';
    if (searching || shown !== t) return shown + ' de ' + t + ' ' + noun;
    return t + ' ' + noun;
  }

  /** Selo do status: null quando está pronto (sem selo). */
  function statusInfo(status) {
    if (status === 'criando') return { label: 'Criando', kind: 'busy', busy: true };
    if (status === 'gerando_imagens') return { label: 'Gerando imagens', kind: 'busy', busy: true };
    if (status === 'erro') return { label: 'Erro', kind: 'error', busy: false };
    return null;
  }

  function hasBusy(items) {
    return (Array.isArray(items) ? items : []).some(function (it) { return !!BUSY[it && it.status]; });
  }

  /** Nome do estilo para a meta do cartão. */
  function styleLabel(key, cfg) {
    var l = cfg && cfg.labels && cfg.labels.styles && cfg.labels.styles[key];
    if (!l && cfg && cfg.styles && cfg.styles[key]) l = cfg.styles[key].label;
    return l || STYLE_NAMES[key] || String(key || '');
  }

  /** '7 slides · Editorial · Hoje, 13:26'. relDate é injetável (testes). */
  function cardMeta(item, cfg, relDate) {
    var n = Number(item && item.slide_count) || 0;
    var parts = [n + ' ' + (n === 1 ? 'slide' : 'slides'), styleLabel(item && item.style, cfg)];
    var when = typeof relDate === 'function'
      ? relDate(item && (item.updated_at != null ? item.updated_at : item.created_at)) : '';
    if (when) parts.push(when);
    return parts.filter(Boolean).join(' · ');
  }

  /** Slide 1 para a miniatura: imagem do slide 1 ou, na falta, a primeira imagem do carrossel. */
  function thumbSlide(item) {
    var first = item && item.first_slide;
    if (!first || typeof first !== 'object') return null;
    var s = {};
    Object.keys(first).forEach(function (k) { s[k] = first[k]; });
    if (!s.image && item.thumb_asset) s.image = item.thumb_asset;
    return s;
  }

  /** Largura da miniatura (handoff: min(196, 258 / proporção)). */
  function thumbWidth(format) {
    var r = RATIO[format] || RATIO['4:5'];
    return Math.round(Math.min(196, 258 / r));
  }

  /** IA ok? Sem `ai_status` (servidor antigo) = considera ok. */
  function aiOk(cfg, key) {
    var st = cfg && cfg.ai_status && cfg.ai_status[key];
    if (!st || typeof st !== 'object' || st.ok === undefined) return true;
    return !!st.ok;
  }

  /** IAs que faltam configurar: ['image', ...]. */
  function aiMissing(cfg) {
    return AI_KEYS.filter(function (k) { return !aiOk(cfg, k); });
  }

  function _joinE(arr) {
    if (arr.length <= 1) return arr.join('');
    return arr.slice(0, -1).join(', ') + ' e ' + arr[arr.length - 1];
  }

  /** Texto da faixa de aviso (handoff §2): admin pede para configurar; equipe é informada. */
  function missingMessage(missing, isAdmin) {
    if (!missing || !missing.length) return '';
    var nomes = _joinE(missing.map(function (k) { return AI_NAMES[k] || k; }));
    return isAdmin
      ? 'Falta configurar a API de ' + nomes + '. Até lá, essa parte da geração fica indisponível.'
      : 'A geração de ' + nomes + ' ainda não foi ativada pelo administrador.';
  }

  /** Bolinha do botão Configurar IA. */
  function cfgDot(missing) {
    return missing && missing.length
      ? { kind: 'warn', title: 'Falta configurar ' + missing.map(function (k) { return AI_NAMES[k] || k; }).join(', ') }
      : { kind: 'ok', title: 'Tudo configurado' };
  }

  /** Papel efetivo: o da config (servidor) ou o do núcleo. */
  function roleOf(cfg, coreRole) {
    var r = (cfg && cfg.role) || coreRole;
    return r === 'admin' ? 'admin' : 'public';
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      normalizeText: normalizeText, cardTitle: cardTitle, filterCarousels: filterCarousels,
      sortCarousels: sortCarousels, countLabel: countLabel, statusInfo: statusInfo,
      hasBusy: hasBusy, styleLabel: styleLabel, cardMeta: cardMeta, thumbSlide: thumbSlide,
      thumbWidth: thumbWidth, aiOk: aiOk, aiMissing: aiMissing, missingMessage: missingMessage,
      cfgDot: cfgDot, roleOf: roleOf, POLL_MS: POLL_MS, SORT_KEY: SORT_KEY
    };
  }
  if (typeof document === 'undefined' || typeof CarCore === 'undefined') return;

  // ─────────────────────────────────────────────────────────────
  //  Navegador
  // ─────────────────────────────────────────────────────────────
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var S = null;   // estado da tela montada (null = desmontada)

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function button(cls, text) {
    var b = el('button', cls, text);
    b.type = 'button';
    return b;
  }

  function icon(paths, size, sw) {
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('width', String(size || 18)); svg.setAttribute('height', String(size || 18));
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor'); svg.setAttribute('stroke-width', String(sw || 2.2));
    svg.setAttribute('stroke-linecap', 'round'); svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('focusable', 'false');
    paths.forEach(function (d) {
      if (d.charAt(0) === 'c') {
        var c = document.createElementNS(SVG_NS, 'circle');
        var a = d.slice(1).split(',');
        c.setAttribute('cx', a[0]); c.setAttribute('cy', a[1]); c.setAttribute('r', a[2]);
        svg.appendChild(c);
        return;
      }
      var p = document.createElementNS(SVG_NS, 'path'); p.setAttribute('d', d); svg.appendChild(p);
    });
    return svg;
  }
  var ICON_PLUS = ['M12 5v14', 'M5 12h14'];
  var ICON_DOTS = ['M5 12h.01', 'M12 12h.01', 'M19 12h.01'];
  var ICON_SEARCH = ['c11,11,7', 'M20 20l-3.5-3.5'];
  var ICON_GEAR = ['c12,12,3', 'M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z'];

  function goCreate() { switchCarouselView('criar'); }
  function goEditor(id) { switchCarouselView('editor', { id: id }); }
  function goAdmin() { location.href = '/admin/ia'; }
  function isAdmin() { return roleOf(S && S.cfg, CarCore.role) === 'admin'; }

  function readSort() {
    try {
      var v = localStorage.getItem(SORT_KEY);
      if (SORTS.some(function (s) { return s.value === v; })) return v;
    } catch (e) { /* sem storage: usa o padrão */ }
    return 'recent';
  }
  function saveSort(v) { try { localStorage.setItem(SORT_KEY, v); } catch (e) { /* ignora */ } }

  // ── esqueleto da tela ─────────────────────────────────────────
  function buildShell(root) {
    var page = el('div', 'cv-page cvl');

    var head = el('div', 'cvl-head');
    var ht = el('div', 'cvl-head-text');
    ht.appendChild(el('div', 'cvl-crumb', 'Criar · Carrosséis'));
    var title = el('h1', 'cv-h1 cvl-h1', 'Meus carrosséis');
    title.setAttribute('data-car-focus', '');
    title.tabIndex = -1;
    ht.appendChild(title);
    var actions = el('div', 'cvl-actions');
    var cfgBtn = button('cv-btn cvl-cfg');
    cfgBtn.append(icon(ICON_GEAR, 17, 2), document.createTextNode('Configurar IA'));
    var dot = el('span', 'cvl-dot');
    cfgBtn.appendChild(dot);
    var dotSr = el('span', 'cv-sr-only');
    cfgBtn.appendChild(dotSr);
    cfgBtn.hidden = true;
    cfgBtn.addEventListener('click', goAdmin);
    var novo = button('cv-btn cv-btn--primary cvl-new');
    novo.append(icon(ICON_PLUS, 18), document.createTextNode('Novo carrossel'));
    novo.addEventListener('click', goCreate);
    actions.append(cfgBtn, novo);
    head.append(ht, actions);

    var banner = el('div', 'cv-banner cvl-banner');
    banner.setAttribute('role', 'status');
    banner.hidden = true;

    var bar = el('div', 'cvl-bar');
    bar.setAttribute('role', 'search');
    var sw = el('div', 'cv-search cvl-search');
    sw.appendChild(icon(ICON_SEARCH, 16, 2.4));
    var busca = el('input', 'cv-input');
    busca.type = 'search'; busca.placeholder = 'Buscar pelo título…';
    busca.autocomplete = 'off'; busca.setAttribute('enterkeyhint', 'search');
    busca.setAttribute('aria-label', 'Buscar carrosséis');
    sw.appendChild(busca);
    var ordem = el('select', 'cv-select cvl-sort');
    ordem.setAttribute('aria-label', 'Ordenar');
    SORTS.forEach(function (o) {
      var op = el('option', '', o.label); op.value = o.value; ordem.appendChild(op);
    });
    var count = el('span', 'cvl-count');
    count.setAttribute('aria-live', 'polite');
    bar.append(sw, ordem, count);

    var notice = el('div', 'cvl-notice');
    var content = el('div', 'cvl-content');
    page.append(head, banner, bar, notice, content);
    root.replaceChildren(page);
    return { page: page, cfgBtn: cfgBtn, dot: dot, dotSr: dotSr, novo: novo, banner: banner, bar: bar,
             busca: busca, ordem: ordem, count: count, notice: notice, content: content };
  }

  /** Botão Configurar IA (admin) + faixa de IA faltando. */
  function renderConfig() {
    if (!S) return;
    var ui = S.ui, admin = isAdmin();
    var missing = S.cfg ? aiMissing(S.cfg) : [];
    ui.cfgBtn.hidden = !admin;
    var d = cfgDot(missing);
    ui.dot.className = 'cvl-dot is-' + d.kind;
    ui.dot.title = d.title;
    ui.dotSr.textContent = ' (' + d.title + ')';
    ui.banner.replaceChildren();
    ui.banner.hidden = !missing.length;
    if (!missing.length) return;
    ui.banner.appendChild(el('span', '', missingMessage(missing, admin)));
    if (admin) {
      var b = button('cvl-banner-btn', 'Configurar agora');
      b.addEventListener('click', goAdmin);
      ui.banner.appendChild(b);
    }
  }

  // ── estados ───────────────────────────────────────────────────
  function skeleton() {
    var wrap = el('div', 'cvl-grid');
    wrap.setAttribute('role', 'status');
    wrap.appendChild(el('span', 'cv-sr-only', 'Carregando carrosséis…'));
    for (var i = 0; i < 4; i++) {
      var c = el('div', 'cvl-card cvl-card--skel');
      c.setAttribute('aria-hidden', 'true');
      c.append(el('div', 'cvl-thumb cv-skel'), (function () {
        var b = el('div', 'cvl-body');
        b.append(el('div', 'cv-skel cvl-skel-line'), el('div', 'cv-skel cvl-skel-line is-short'));
        return b;
      })());
      wrap.appendChild(c);
    }
    return wrap;
  }

  function errorBox(message) {
    var box = el('div', 'cv-error-box');
    var p = el('span', '', message || 'Não consegui carregar os carrosséis.');
    box.setAttribute('role', 'alert');
    var b = button('cv-btn cv-btn--sm', 'Tentar de novo');
    b.addEventListener('click', function () { load(false); });
    box.append(p, b);
    return box;
  }

  function emptyBox() {
    return el('p', 'cvl-empty', 'Você ainda não tem carrosséis. Crie o primeiro a partir de um link, vídeo, áudio, texto ou fotos.');
  }

  function noResultsBox(query) {
    var box = el('div', 'cvl-noresults');
    box.setAttribute('role', 'status');
    var s = el('span', 'cvl-noresults-text');
    s.appendChild(el('strong', '', 'Nenhum carrossel com “' + query.trim() + '”.'));
    s.appendChild(document.createTextNode(' '));
    s.appendChild(el('span', 'cvl-muted', 'Confira a grafia ou busque por outra palavra do título.'));
    var b = button('cv-btn cv-btn--sm', 'Limpar busca');
    b.addEventListener('click', function () {
      S.query = ''; S.ui.busca.value = ''; render(); S.ui.busca.focus();
    });
    box.append(s, b);
    return box;
  }

  // ── miniatura ─────────────────────────────────────────────────
  function slideLib() { return window.CarouselSlide || window.CarSlide || null; }

  function thumbFallback(box, item) {
    var lib = slideLib();
    var st = (S.cfg && S.cfg.styles && S.cfg.styles[item.style]) ||
             (lib && lib.STYLES_FALLBACK && lib.STYLES_FALLBACK[item.style]) || { bg: '#f4f1ea', fg: '#14110f' };
    var w = thumbWidth(item.format);
    var f = el('div', 'cvl-thumb-fallback', cardTitle(item));
    f.style.width = w + 'px';
    f.style.height = Math.round(w * (RATIO[item.format] || 1.25)) + 'px';
    f.style.background = st.bg; f.style.color = st.fg;
    box.appendChild(f);
  }

  function buildThumb(item) {
    var box = el('div', 'cvl-thumb');
    box.setAttribute('aria-hidden', 'true');   // o nome vem do botão; a miniatura é decorativa
    var slide = thumbSlide(item);
    var lib = slideLib();
    if (slide && lib && typeof lib.mountScaled === 'function') {
      try {
        var fmt = RATIO[item.format] ? item.format : '4:5';
        lib.mountScaled(box, slide, {
          style: (S.cfg && S.cfg.styles && S.cfg.styles[item.style]) || item.style,
          styleName: item.style, format: fmt, index: 0,
          total: Math.max(1, item.slide_count || 1),
          look: item.look || {}, identity: item.identity || null,
          assetUrl: function (name) { return carAssetUrl(item.id, name); }
        }, thumbWidth(fmt));
        return box;
      } catch (e) {
        console.error('miniatura', item.id, e);
        box.replaceChildren();
      }
    }
    thumbFallback(box, item);
    return box;
  }

  // ── cartões ───────────────────────────────────────────────────
  function buildCard(item) {
    var card = el('div', 'cvl-card');
    card.setAttribute('role', 'listitem');
    card.setAttribute('data-car-id', item.id);
    var open = button('cvl-open');
    open.setAttribute('data-car-open', item.id);
    open.setAttribute('aria-label', 'Abrir ' + cardTitle(item));
    open.addEventListener('click', function () { goEditor(item.id); });

    var body = el('div', 'cvl-body');
    body.appendChild(el('div', 'cvl-title', cardTitle(item)));
    var meta = el('div', 'cvl-meta');
    meta.appendChild(el('span', '', cardMeta(item, S.cfg, carRelDate)));
    var st = statusInfo(item.status);
    if (st) {
      var b = el('span', 'cvl-badge cvl-badge--' + st.kind);
      if (st.busy) b.appendChild(el('span', 'cv-spinner cvl-badge-spin')).setAttribute('aria-hidden', 'true');
      b.appendChild(document.createTextNode(st.label));
      meta.appendChild(b);
    }
    if (item.share_enabled) meta.appendChild(el('span', 'cvl-badge cvl-badge--ok', 'Link ativo'));
    if (isAdmin() && item.owner === 'public') meta.appendChild(el('span', 'cvl-badge cvl-badge--team', 'Equipe'));
    body.appendChild(meta);
    open.append(buildThumb(item), body);

    var mb = button('cvl-menu-btn');
    mb.setAttribute('aria-haspopup', 'menu');
    mb.setAttribute('aria-expanded', 'false');
    mb.setAttribute('aria-label', 'Mais ações para ' + cardTitle(item));
    mb.setAttribute('data-car-menu-btn', item.id);
    mb.appendChild(icon(ICON_DOTS, 18, 2.6));
    mb.addEventListener('click', function (e) {
      e.stopPropagation();
      if (S.menu && S.menu.id === item.id) closeMenu(true); else openMenu(item.id, mb, card);
    });
    mb.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); openMenu(item.id, mb, card, e.key === 'ArrowUp'); }
    });
    card.append(open, mb);
    return card;
  }

  function buildNewCard() {
    var b = button('cvl-create');
    b.setAttribute('data-car-new', '');
    var circle = el('span', 'cvl-create-ic');
    circle.appendChild(icon(ICON_PLUS, 24));
    b.append(circle, el('strong', '', 'Criar novo carrossel'),
      el('span', 'cvl-create-sub', 'De um link, vídeo, áudio, texto ou fotos'));
    b.addEventListener('click', goCreate);
    var wrap = el('div', 'cvl-create-wrap');
    wrap.setAttribute('role', 'listitem');
    wrap.appendChild(b);
    return wrap;
  }

  function cardFor(item) {
    var sig = JSON.stringify(item) + '|' + isAdmin();
    var cur = S.cards.get(item.id);
    if (cur && cur.sig === sig) return cur.node;
    var node = buildCard(item);
    S.cards.set(item.id, { sig: sig, node: node });
    return node;
  }

  // ── render ────────────────────────────────────────────────────
  function render() {
    if (!S) return;
    var ui = S.ui, items = S.items || [];
    var ready = S.state === 'ready';
    var searching = !!S.query.trim();
    var shownAll = filterCarousels(items, S.query);
    ui.count.textContent = ready ? countLabel(shownAll.length, items.length, searching) : '';
    ui.content.setAttribute('aria-busy', S.state === 'loading' ? 'true' : 'false');
    ui.notice.replaceChildren();

    if (S.state === 'loading') {
      S.grid = null; closeMenu(false);
      ui.content.replaceChildren(skeleton());
      return;
    }
    if (S.state === 'error') {
      S.grid = null; closeMenu(false);
      ui.content.replaceChildren(errorBox(S.error));
      return;
    }
    var shown = sortCarousels(shownAll, S.sort);
    if (searching && !shown.length) ui.notice.appendChild(noResultsBox(S.query));
    else if (!items.length) ui.notice.appendChild(emptyBox());

    var ids = {};
    items.forEach(function (it) { ids[it.id] = true; });
    S.cards.forEach(function (_e, id) { if (!ids[id]) S.cards.delete(id); });
    if (S.menu && !shown.some(function (it) { return it.id === S.menu.id; })) closeMenu(false);

    var wanted = (searching ? [] : [S.newCard]).concat(shown.map(cardFor));
    var grid = S.grid;
    if (!grid || !grid.isConnected) {
      grid = el('div', 'cvl-grid');
      grid.setAttribute('role', 'list');
      grid.setAttribute('aria-label', 'Seus carrosséis');
      S.grid = grid;
      ui.content.replaceChildren(grid);
    }
    var same = grid.children.length === wanted.length &&
      wanted.every(function (n, i) { return grid.children[i] === n; });
    if (!same) {
      var ae = document.activeElement, keep = null;
      if (ae && grid.contains(ae)) {
        keep = ae.hasAttribute('data-car-menu-btn') ? ['data-car-menu-btn', ae.getAttribute('data-car-menu-btn')]
          : ae.hasAttribute('data-car-open') ? ['data-car-open', ae.getAttribute('data-car-open')] : null;
      }
      grid.replaceChildren.apply(grid, wanted);
      if (keep) {
        var back = grid.querySelector('[' + keep[0] + '="' + keep[1].replace(/"/g, '') + '"]');
        if (back) back.focus();
      }
    }
  }

  // ── menu ⋯ ────────────────────────────────────────────────────
  function menuItems() {
    return S && S.menu ? Array.prototype.slice.call(S.menu.el.querySelectorAll('[role="menuitem"]:not(:disabled)')) : [];
  }

  function openMenu(id, btn, card, focusLast) {
    closeMenu(false);
    var item = findItem(id);
    if (!item) return;
    var menu = el('div', 'cv-menu cvl-menu');
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', 'Ações de ' + cardTitle(item));
    var pronto = !BUSY[item.status];
    [
      { key: 'open', label: 'Abrir no editor' },
      { key: 'duplicate', label: 'Duplicar', off: !pronto },
      { key: 'guest', label: 'Ver como visitante', off: !pronto },
      { key: 'zip', label: 'Baixar .zip', off: !pronto || !item.slide_count },
      { sep: true },
      { key: 'delete', label: 'Excluir', danger: true }
    ].forEach(function (a) {
      if (a.sep) { menu.appendChild(el('hr')); return; }
      var b = button('', a.label);
      b.setAttribute('role', 'menuitem'); b.tabIndex = -1;
      if (a.danger) b.setAttribute('data-danger', '');
      if (a.off) b.disabled = true;
      b.addEventListener('click', function () {
        closeMenu(false);
        runAction(a.key, id, btn);
      });
      menu.appendChild(b);
    });
    menu.addEventListener('keydown', onMenuKey);
    card.appendChild(menu);
    // Sem espaço embaixo (fim da janela): abre para cima.
    var r = menu.getBoundingClientRect();
    if (r.bottom > window.innerHeight - 8) menu.classList.add('is-up');
    btn.setAttribute('aria-expanded', 'true');
    S.menu = { id: id, el: menu, btn: btn };
    var its = menuItems();
    if (its.length) (focusLast ? its[its.length - 1] : its[0]).focus();
  }

  function closeMenu(returnFocus) {
    if (!S || !S.menu) return;
    var m = S.menu;
    S.menu = null;
    m.btn.setAttribute('aria-expanded', 'false');
    m.el.remove();
    if (returnFocus && m.btn.isConnected) m.btn.focus();
  }

  function onMenuKey(e) {
    var its = menuItems();
    if (!its.length) return;
    var i = its.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); its[(i + 1) % its.length].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); its[(i - 1 + its.length) % its.length].focus(); }
    else if (e.key === 'Home') { e.preventDefault(); its[0].focus(); }
    else if (e.key === 'End') { e.preventDefault(); its[its.length - 1].focus(); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
    else if (e.key === 'Tab') { closeMenu(true); }
  }

  function onDocPointer(e) {
    if (S && S.menu && !S.menu.el.contains(e.target) && !S.menu.btn.contains(e.target)) closeMenu(false);
  }
  function onDocKey(e) {
    if (e.key === 'Escape' && S && S.menu) { e.preventDefault(); closeMenu(true); }
  }

  // ── ações ─────────────────────────────────────────────────────
  function findItem(id) { return (S && S.items || []).find(function (it) { return it.id === id; }); }

  async function runAction(key, id, btn) {
    if (!S) return;
    if (key === 'open') { goEditor(id); return; }
    if (S.pending[id]) { carToast('Aguarde: a ação anterior ainda está em andamento.'); return; }
    S.pending[id] = true;
    try {
      if (key === 'duplicate') await doDuplicate(id, btn);
      else if (key === 'guest') await doGuest(id, btn);
      else if (key === 'zip') await doZip(id, btn);
      else if (key === 'delete') await doDelete(id, btn);
    } finally {
      if (S) delete S.pending[id];
    }
  }

  function refocus(id, btn) {
    if (!S) return;
    var b = (btn && btn.isConnected) ? btn : S.ui.content.querySelector('[data-car-menu-btn="' + id + '"]');
    if (b) b.focus();
  }

  async function doDuplicate(id, btn) {
    try {
      var res = await carApi('/' + encodeURIComponent(id) + '/duplicate', { method: 'POST' });
      if (!S) return;
      carToast('Cópia criada');
      await load(true);
      if (S && res && res.id) {
        var novo = S.ui.content.querySelector('[data-car-open="' + res.id + '"]');
        if (novo) { novo.scrollIntoView({ block: 'nearest' }); novo.focus(); return; }
      }
    } catch (e) {
      if (!S) return;
      carToast(e && e.message ? e.message : 'Não foi possível duplicar.', 'error');
    }
    refocus(id, btn);
  }

  async function doGuest(id, btn) {
    var item = findItem(id);
    if (!item) return;
    if (item.share_enabled && item.share_token) {
      switchCarouselView('share', { token: item.share_token });
      return;
    }
    var ok = await carConfirm({
      title: 'Ligar o link de leitura?',
      message: 'Para ver como visitante, o link de leitura de “' + cardTitle(item) + '” precisa estar ligado. ' +
               'Quem tiver o link e estiver logado poderá ver e baixar. Você pode desligar depois em Compartilhar.',
      confirmLabel: 'Ligar e abrir'
    });
    if (!S) return;
    if (!ok) { refocus(id, btn); return; }
    try {
      var r = await carApi('/' + encodeURIComponent(id) + '/share', { method: 'POST', json: { enabled: true } });
      if (!S) return;
      if (!r || !r.token) throw new Error('O servidor não devolveu o link.');
      item.share_enabled = true; item.share_token = r.token;
      switchCarouselView('share', { token: r.token });
    } catch (e) {
      if (!S) return;
      carToast(e && e.message ? e.message : 'Não foi possível ligar o link.', 'error');
      refocus(id, btn);
    }
  }

  async function doZip(id, btn) {
    var item = findItem(id);
    if (!item) return;
    var n = item.slide_count || 0;
    var t = carToast('Preparando .zip com ' + n + ' ' + (n === 1 ? 'slide' : 'slides') + '…', '', { duration: 60000 });
    try {
      var name = await carDownload('/' + encodeURIComponent(id) + '/export?fmt=zip', cardTitle(item) + '.zip');
      t.close();
      carToast('Download pronto: ' + name);
    } catch (e) {
      t.close();
      carToast(e && e.message ? e.message : 'Não foi possível baixar o .zip.', 'error');
    }
    refocus(id, btn);
  }

  async function doDelete(id, btn) {
    var item = findItem(id);
    if (!item) return;
    try {
      await carApi('/' + encodeURIComponent(id), { method: 'DELETE' });
      if (!S) return;
      var node = S.cards.get(id) && S.cards.get(id).node;
      var sib = node && (node.nextElementSibling || node.previousElementSibling);
      var sibId = sib && sib.getAttribute('data-car-id');
      S.items = S.items.filter(function (it) { return it.id !== id; });
      render();
      carToast('“' + cardTitle(item) + '” excluído', '', {
        duration: 5000,
        action: { label: 'Desfazer', onClick: function () { undoDelete(id); } }
      });
      var alvo = (sibId && S.ui.content.querySelector('[data-car-open="' + sibId + '"]')) ||
        S.ui.content.querySelector('[data-car-new]') || S.ui.novo;
      if (alvo) alvo.focus();
    } catch (e) {
      if (!S) return;
      carToast(e && e.message ? e.message : 'Não foi possível excluir.', 'error');
      refocus(id, btn);
    }
  }

  async function undoDelete(id) {
    try {
      await carApi('/' + encodeURIComponent(id) + '/restore', { method: 'POST' });
      carToast('Carrossel restaurado');
      if (S) {
        await load(true);
        var b = S && S.ui.content.querySelector('[data-car-open="' + id + '"]');
        if (b) b.focus();
      }
    } catch (e) {
      carToast(e && e.message ? e.message : 'Não foi possível desfazer.', 'error');
    }
  }

  // ── carga e polling ───────────────────────────────────────────
  function clearPoll() { if (S && S.timer) { clearTimeout(S.timer); S.timer = null; } }

  function schedulePoll() {
    if (!S) return;
    clearPoll();
    if (document.hidden || S.state !== 'ready' || !hasBusy(S.items)) return;
    S.timer = setTimeout(function () { if (S) { S.timer = null; load(true); } }, POLL_MS);
  }

  /** silent=true: não mostra o esqueleto nem troca a tela por erro (polling e atualizações). */
  async function load(silent) {
    if (!S) return;
    var mine = S;
    var seq = ++mine.seq;
    if (mine.ctrl) mine.ctrl.abort();
    var ctrl = mine.ctrl = new AbortController();
    if (!silent) { mine.state = 'loading'; render(); }
    try {
      var list = await carApi('', { signal: ctrl.signal });
      if (S !== mine || seq !== mine.seq) return;
      list = Array.isArray(list) ? list.filter(function (it) { return it && !it.deleted_at; }) : [];
      notifyTransitions(mine.items, list);
      mine.items = list;
      mine.state = 'ready';
      render();
    } catch (e) {
      if (S !== mine || seq !== mine.seq || (e && e.name === 'AbortError')) return;
      if (silent && mine.state === 'ready') { schedulePoll(); return; }
      mine.state = 'error';
      mine.error = e && e.message ? e.message : null;
      render();
    }
    if (S === mine && seq === mine.seq) schedulePoll();
  }

  function loadConfig() {
    carConfig().then(function (cfg) {
      if (!S) return;
      S.cfg = cfg;
      renderConfig();
      if (S.state === 'ready') { S.cards.clear(); S.grid = null; render(); }   // rótulos e selo "Equipe"
    }).catch(function () { /* sem config: lista funciona com rótulos padrão */ });
  }

  function notifyTransitions(before, after) {
    if (!Array.isArray(before)) return;
    var prev = {};
    before.forEach(function (it) { prev[it.id] = it.status; });
    after.forEach(function (it) {
      if (!BUSY[prev[it.id]]) return;
      if (it.status === 'pronto') carToast('“' + cardTitle(it) + '” ficou pronto.');
      else if (it.status === 'erro') carToast('“' + cardTitle(it) + '” terminou com erro.', 'error');
    });
  }

  function onVisibility() {
    if (!S) return;
    if (document.hidden) clearPoll();
    else if (S.state === 'ready') load(true);
  }

  // ── módulo ────────────────────────────────────────────────────
  function mount(root) {
    if (S) unmount();
    var ui = buildShell(root);
    S = {
      root: root, ui: ui, items: null, state: 'loading', error: null, cfg: CarCore.config || null,
      query: '', sort: readSort(), cards: new Map(), grid: null,
      menu: null, timer: null, ctrl: null, seq: 0, pending: {}, newCard: buildNewCard()
    };
    ui.ordem.value = S.sort;
    ui.busca.addEventListener('input', function () { S.query = ui.busca.value; render(); });
    ui.busca.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && ui.busca.value) { e.preventDefault(); ui.busca.value = ''; S.query = ''; render(); }
    });
    ui.ordem.addEventListener('change', function () { S.sort = ui.ordem.value; saveSort(S.sort); render(); });

    document.addEventListener('pointerdown', onDocPointer, true);
    document.addEventListener('keydown', onDocKey);
    document.addEventListener('visibilitychange', onVisibility);

    renderConfig();
    render();
    loadConfig();
    load(false);
  }

  function unmount() {
    if (!S) return;
    var cur = S;
    clearPoll();
    closeMenu(false);
    if (cur.ctrl) cur.ctrl.abort();
    document.removeEventListener('pointerdown', onDocPointer, true);
    document.removeEventListener('keydown', onDocKey);
    document.removeEventListener('visibilitychange', onVisibility);
    S = null;
  }

  /** Chamado pelo núcleo quando o usuário volta para a aba: recarrega sem piscar. */
  function refresh() { if (S) { loadConfig(); load(true); } }

  CarCore.register('lista', { mount: mount, unmount: unmount, refresh: refresh });
})();
