/*
 * carousel-lista.js — tela "Meus carrosséis" (fase E2).
 * Grade com miniatura do slide 1, busca e ordenação no cliente, menu ⋮ (Renomear / Duplicar /
 * Excluir), estados carregando / vazio / erro e polling leve enquanto algum carrossel gera.
 *
 * As funções puras (filtrar, ordenar, formatar) ficam no topo e são exportadas por
 * module.exports para os testes em Node. O resto só roda no navegador.
 *
 * SEGURANÇA: texto de usuário (título) entra só por textContent / atributos via setAttribute.
 * Nenhum innerHTML aqui.
 */
(function () {
  'use strict';

  var POLL_MS = 3000;
  var BUSY = { criando: true, gerando_imagens: true };
  var SORTS = [
    { value: 'recent', label: 'Mais recentes' },
    { value: 'oldest', label: 'Mais antigos' },
    { value: 'title',  label: 'Título A–Z' },
  ];
  var SORT_KEY = 'car-lista-sort';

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

  /** '0 carrosséis', '1 carrossel', '5 carrosséis'; com filtro: '2 de 5 carrosséis'. */
  function countLabel(shown, total) {
    var t = typeof total === 'number' ? total : shown;
    var noun = t === 1 ? 'carrossel' : 'carrosséis';
    if (shown !== t) return shown + ' de ' + t + ' ' + noun;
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

  /** Mensagem de erro de validação do título ao renomear (null = ok). */
  function validateTitle(value) {
    var v = String(value == null ? '' : value).trim();
    if (!v) return 'Digite um título.';
    if (v.length > 200) return 'O título pode ter no máximo 200 caracteres.';
    return null;
  }

  /** Slide 1 para a miniatura: usa a imagem do slide 1 ou, na falta, a primeira imagem do carrossel. */
  function thumbSlide(item) {
    var first = item && item.first_slide;
    if (!first || typeof first !== 'object') return null;
    var s = {};
    Object.keys(first).forEach(function (k) { s[k] = first[k]; });
    if (!s.image && item.thumb_asset) s.image = item.thumb_asset;
    return s;
  }

  /** Fração de ajuste: maior escala que cabe a lâmina W×H na caixa cw×ch. */
  function fitScale(cw, ch, W, H) {
    if (!(cw > 0) || !(ch > 0) || !(W > 0) || !(H > 0)) return 0;
    return Math.min(cw / W, ch / H);
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      normalizeText: normalizeText, cardTitle: cardTitle, filterCarousels: filterCarousels,
      sortCarousels: sortCarousels, countLabel: countLabel, statusInfo: statusInfo,
      hasBusy: hasBusy, validateTitle: validateTitle, thumbSlide: thumbSlide, fitScale: fitScale,
      POLL_MS: POLL_MS,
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

  function icon(paths, size) {
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('width', String(size || 18)); svg.setAttribute('height', String(size || 18));
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor'); svg.setAttribute('stroke-width', '2.2');
    svg.setAttribute('stroke-linecap', 'round'); svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('focusable', 'false');
    paths.forEach(function (d) {
      var p = document.createElementNS(SVG_NS, 'path'); p.setAttribute('d', d); svg.appendChild(p);
    });
    return svg;
  }
  var ICON_PLUS = ['M12 5v14', 'M5 12h14'];
  var ICON_DOTS = ['M12 6.5h.01', 'M12 12h.01', 'M12 17.5h.01'];

  function goCreate() { switchCarouselView('criar'); }
  function goEditor(id) { switchCarouselView('editor', { id: id }); }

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
    var header = el('div', 'car-header');
    var text = el('div', 'car-header-text');
    var title = el('h2', 'car-title', 'Meus carrosséis');
    title.setAttribute('data-car-focus', '');
    title.tabIndex = -1;
    var count = el('p', 'car-count');
    count.setAttribute('aria-live', 'polite');
    text.append(title, count);
    var actions = el('div', 'car-header-actions');
    var novo = el('button', 'car-btn car-btn-primary');
    novo.type = 'button';
    novo.append(icon(ICON_PLUS), document.createTextNode('Novo carrossel'));
    novo.addEventListener('click', goCreate);
    actions.appendChild(novo);
    header.append(text, actions);

    var bar = el('div', 'car-toolbar car-lista-toolbar');
    bar.setAttribute('role', 'search');
    bar.hidden = true;
    var sLabel = el('label', 'car-sr-only', 'Buscar carrosséis pelo título');
    sLabel.htmlFor = 'car-lista-busca';
    var busca = el('input', 'car-input car-search');
    busca.id = 'car-lista-busca'; busca.type = 'search'; busca.placeholder = 'Buscar pelo título…';
    busca.autocomplete = 'off'; busca.setAttribute('enterkeyhint', 'search');
    var oLabel = el('label', 'car-sr-only', 'Ordenar por');
    oLabel.htmlFor = 'car-lista-ordem';
    var ordem = el('select', 'car-select');
    ordem.id = 'car-lista-ordem';
    SORTS.forEach(function (o) {
      var op = el('option', '', o.label); op.value = o.value; ordem.appendChild(op);
    });
    bar.append(sLabel, busca, oLabel, ordem);

    var content = el('div', 'car-lista-content');
    root.replaceChildren(header, bar, content);
    return { header: header, count: count, novo: novo, bar: bar, busca: busca, ordem: ordem, content: content };
  }

  // ── estados ───────────────────────────────────────────────────
  function skeleton() {
    var wrap = el('div', 'car-lista-skeleton');
    wrap.setAttribute('role', 'status');
    wrap.appendChild(el('span', 'car-sr-only', 'Carregando carrosséis…'));
    var grid = el('div', 'car-grid');
    grid.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < 6; i++) {
      var c = el('div', 'car-card car-skel');
      c.append(el('div', 'car-thumb car-skel-block'), (function () {
        var b = el('div', 'car-card-body');
        var t = el('div', 'car-card-text');
        t.append(el('div', 'car-skel-line'), el('div', 'car-skel-line is-short'));
        b.appendChild(t);
        return b;
      })());
      grid.appendChild(c);
    }
    wrap.appendChild(grid);
    return wrap;
  }

  function errorBox(message) {
    var box = el('div', 'car-empty car-lista-state');
    var p = el('p', 'car-error', message || 'Não consegui carregar os carrosséis.');
    p.setAttribute('role', 'alert');
    var b = el('button', 'car-btn');
    b.type = 'button'; b.textContent = 'Tentar de novo';
    b.addEventListener('click', function () { load(false); });
    box.append(p, b);
    return box;
  }

  function emptyBox() {
    var box = el('div', 'car-empty car-lista-state');
    box.appendChild(el('p', '', 'Você ainda não tem carrosséis. Crie o primeiro a partir de um Reel, um áudio, um texto ou fotos.'));
    var b = el('button', 'car-btn car-btn-primary');
    b.type = 'button';
    b.append(icon(ICON_PLUS), document.createTextNode('Criar meu primeiro carrossel'));
    b.addEventListener('click', goCreate);
    box.appendChild(b);
    return box;
  }

  function noResultsBox(query) {
    var box = el('div', 'car-empty car-lista-state');
    box.appendChild(el('p', '', 'Nenhum carrossel com “' + query.trim() + '” no título.'));
    var b = el('button', 'car-btn');
    b.type = 'button'; b.textContent = 'Limpar busca';
    b.addEventListener('click', function () {
      S.query = ''; S.ui.busca.value = ''; render(); S.ui.busca.focus();
    });
    box.appendChild(b);
    return box;
  }

  // ── miniatura ─────────────────────────────────────────────────
  function fitThumb(box) {
    var rec = S && S.thumbs.get(box);
    if (!rec) return;
    var s = fitScale(box.clientWidth, box.clientHeight, rec.W, rec.H);
    if (!s) return;
    rec.wrapper.style.width = (rec.W * s) + 'px';
    rec.wrapper.style.height = (rec.H * s) + 'px';
    rec.slideEl.style.transform = 'scale(' + s + ')';
  }

  function thumbFallback(box, item) {
    // Sem slide (ainda criando): fundo do estilo com o título.
    var st = (window.CarouselSlide && CarouselSlide.STYLES_FALLBACK[item.style]) ||
             { bg: '#f4f1ea', fg: '#14110f' };
    var f = el('div', 'car-thumb-fallback', cardTitle(item));
    f.style.background = st.bg; f.style.color = st.fg;
    box.appendChild(f);
  }

  function buildThumb(item) {
    var box = el('div', 'car-thumb');
    box.setAttribute('aria-hidden', 'true');   // o título vem do botão; a miniatura é decorativa
    var slide = thumbSlide(item);
    if (slide && window.CarouselSlide) {
      try {
        var fmt = CarouselSlide.FORMATS[item.format] ? item.format : '4:5';
        var dims = CarouselSlide.FORMATS[fmt];
        var m = CarouselSlide.mountScaled(box, slide, {
          style: item.style, styleName: item.style, format: fmt, index: 0,
          total: Math.max(1, item.slide_count || 1),
          assetUrl: function (name) { return carAssetUrl(item.id, name); },
        }, 220);
        S.thumbs.set(box, { wrapper: m.wrapper, slideEl: m.slideEl, W: dims[0], H: dims[1] });
        S.ro.observe(box);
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
    var li = el('li', 'car-card');
    li.setAttribute('data-car-id', item.id);
    var open = el('button', 'car-card-open');
    open.type = 'button';
    open.setAttribute('data-car-open', item.id);
    open.addEventListener('click', function () { goEditor(item.id); });

    var body = el('div', 'car-card-body');
    var txt = el('div', 'car-card-text');
    txt.appendChild(el('div', 'car-card-title', cardTitle(item)));
    var meta = el('div', 'car-card-meta');
    var when = carRelDate(item.updated_at != null ? item.updated_at : item.created_at);
    if (when) {
      var t = el('time', 'car-card-date', when);
      var raw = item.updated_at != null ? item.updated_at : item.created_at;
      var d = new Date(typeof raw === 'number' && raw < 1e12 ? raw * 1000 : raw);
      if (!isNaN(d.getTime())) t.setAttribute('datetime', d.toISOString());
      meta.appendChild(t);
    }
    var st = statusInfo(item.status);
    if (st) meta.appendChild(el('span', 'car-badge is-' + st.kind, st.label));
    txt.appendChild(meta);
    body.appendChild(txt);
    open.append(buildThumb(item), body);

    var mb = el('button', 'car-card-menu-btn');
    mb.type = 'button';
    mb.setAttribute('aria-haspopup', 'menu');
    mb.setAttribute('aria-expanded', 'false');
    mb.setAttribute('aria-label', 'Mais ações para ' + cardTitle(item));
    mb.setAttribute('data-car-menu-btn', item.id);
    mb.appendChild(icon(ICON_DOTS, 20));
    mb.addEventListener('click', function (e) {
      e.stopPropagation();
      if (S.menu && S.menu.id === item.id) closeMenu(true); else openMenu(item.id, mb);
    });
    mb.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); openMenu(item.id, mb, e.key === 'ArrowUp'); }
    });
    li.append(open, mb);
    return li;
  }

  function buildNewCard() {
    var li = el('li', 'car-grid-new');
    var b = el('button', 'car-card is-new');
    b.type = 'button';
    b.setAttribute('data-car-new', '');
    b.append(icon(ICON_PLUS, 28),
      el('strong', 'car-new-title', 'Criar novo carrossel'),
      el('span', 'car-new-sub', 'Reel, áudio, texto ou fotos'));
    b.addEventListener('click', goCreate);
    li.appendChild(b);
    return li;
  }

  function disposeCard(entry) {
    if (!entry) return;
    var box = entry.li.querySelector('.car-thumb');
    if (box) { S.ro.unobserve(box); S.thumbs.delete(box); }
  }

  function cardFor(item) {
    var sig = JSON.stringify(item);
    var cur = S.cards.get(item.id);
    if (cur && cur.sig === sig) return cur.li;
    disposeCard(cur);
    var li = buildCard(item);
    S.cards.set(item.id, { sig: sig, li: li });
    return li;
  }

  // ── render ────────────────────────────────────────────────────
  function render() {
    if (!S) return;
    var ui = S.ui, items = S.items || [];
    var ready = S.state === 'ready';
    ui.bar.hidden = !(ready && items.length > 0);
    ui.count.textContent = ready ? countLabel(filterCarousels(items, S.query).length, items.length) : '';
    ui.content.setAttribute('aria-busy', S.state === 'loading' ? 'true' : 'false');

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
    if (!items.length) {
      S.grid = null;
      ui.content.replaceChildren(emptyBox());
      return;
    }
    var shown = sortCarousels(filterCarousels(items, S.query), S.sort);
    if (!shown.length) {
      S.grid = null; closeMenu(false);
      ui.content.replaceChildren(noResultsBox(S.query));
      return;
    }

    // Remove do cache o que saiu da lista.
    var ids = {};
    items.forEach(function (it) { ids[it.id] = true; });
    S.cards.forEach(function (entry, id) {
      if (!ids[id]) { disposeCard(entry); S.cards.delete(id); }
    });

    var wanted = [S.newCard].concat(shown.map(cardFor));
    if (S.menu && !ids[S.menu.id]) closeMenu(false);
    var grid = S.grid;
    if (!grid || !grid.isConnected) {
      grid = el('ul', 'car-grid');
      grid.setAttribute('aria-label', 'Seus carrosséis');
      S.grid = grid;
      ui.content.replaceChildren(grid);
    }
    var same = grid.children.length === wanted.length &&
      wanted.every(function (n, i) { return grid.children[i] === n; });
    if (!same) {
      var ae = document.activeElement, keep = null;
      if (ae && grid.contains(ae)) {
        keep = ae.hasAttribute('data-car-menu-btn')
          ? ['data-car-menu-btn', ae.getAttribute('data-car-menu-btn')]
          : ae.hasAttribute('data-car-open') ? ['data-car-open', ae.getAttribute('data-car-open')] : null;
      }
      grid.replaceChildren.apply(grid, wanted);
      if (keep) {
        var back = grid.querySelector('[' + keep[0] + '="' + keep[1].replace(/"/g, '') + '"]');
        if (back) back.focus();
      }
      S.thumbs.forEach(function (_r, box) { fitThumb(box); });
    }
  }

  // ── menu ⋮ ────────────────────────────────────────────────────
  function menuItems() { return S && S.menu ? Array.prototype.slice.call(S.menu.el.querySelectorAll('[role="menuitem"]')) : []; }

  function openMenu(id, btn, focusLast) {
    closeMenu(false);
    var item = (S.items || []).find(function (it) { return it.id === id; });
    if (!item) return;
    var menu = el('div', 'car-menu');
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', 'Ações de ' + cardTitle(item));
    [
      { key: 'rename', label: 'Renomear' },
      { key: 'duplicate', label: 'Duplicar' },
      { key: 'delete', label: 'Excluir', danger: true },
    ].forEach(function (a) {
      var b = el('button', 'car-menu-item' + (a.danger ? ' is-danger' : ''), a.label);
      b.type = 'button'; b.setAttribute('role', 'menuitem'); b.tabIndex = -1;
      b.addEventListener('click', function () {
        closeMenu(false);
        runAction(a.key, id, btn);
      });
      menu.appendChild(b);
    });
    menu.addEventListener('keydown', onMenuKey);
    menu.style.visibility = 'hidden';
    document.body.appendChild(menu);

    var r = btn.getBoundingClientRect();
    var w = menu.offsetWidth, h = menu.offsetHeight;
    var left = Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8));
    var top = r.bottom + 4;
    if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 4);
    menu.style.left = left + 'px'; menu.style.top = top + 'px';
    menu.style.visibility = '';
    btn.setAttribute('aria-expanded', 'true');
    S.menu = { id: id, el: menu, btn: btn };
    var its = menuItems();
    (focusLast ? its[its.length - 1] : its[0]).focus();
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
    var i = its.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); its[(i + 1) % its.length].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); its[(i - 1 + its.length) % its.length].focus(); }
    else if (e.key === 'Home') { e.preventDefault(); its[0].focus(); }
    else if (e.key === 'End') { e.preventDefault(); its[its.length - 1].focus(); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
    else if (e.key === 'Tab') { closeMenu(true); }   // sem preventDefault: o Tab segue do botão ⋮
  }

  function onDocPointer(e) {
    if (S && S.menu && !S.menu.el.contains(e.target) && !S.menu.btn.contains(e.target)) closeMenu(false);
  }
  function onViewportChange(e) {
    if (S && S.menu && !(e && e.target && S.menu.el.contains(e.target))) closeMenu(false);
  }

  // ── ações ─────────────────────────────────────────────────────
  function findItem(id) { return (S.items || []).find(function (it) { return it.id === id; }); }

  async function runAction(key, id, btn) {
    if (!S) return;
    if (S.pending[id]) { carToast('Aguarde: a ação anterior ainda está em andamento.'); return; }
    S.pending[id] = true;
    try {
      if (key === 'rename') await doRename(id, btn);
      else if (key === 'duplicate') await doDuplicate(id, btn);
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

  async function doRename(id, btn) {
    var item = findItem(id);
    if (!item || typeof showPrompt !== 'function') return;
    var novo = await showPrompt({
      title: 'Renomear carrossel',
      initialValue: cardTitle(item) === 'Sem título' && !item.title ? '' : String(item.title || ''),
      placeholder: 'Título do carrossel',
      confirmText: 'Salvar',
      validator: validateTitle,
    });
    if (!S) return;
    if (novo == null) { refocus(id, btn); return; }
    novo = novo.trim();
    if (novo === String(item.title || '').trim()) { refocus(id, btn); return; }
    try {
      // O PUT exige a version atual: busca o documento antes.
      var doc = await carApi('/' + encodeURIComponent(id));
      var res = await carApi('/' + encodeURIComponent(id), { method: 'PUT', json: { version: doc.version, title: novo } });
      if (!S) return;
      item.title = novo;
      if (res && res.updated_at != null) item.updated_at = res.updated_at;
      render();
      carToast('Carrossel renomeado.', 'success');
    } catch (e) {
      if (!S) return;
      carToast(e && e.message ? e.message : 'Não foi possível renomear.', 'error');
      if (e && e.status === 409) load(true);
    }
    refocus(id, btn);
  }

  async function doDuplicate(id, btn) {
    try {
      var res = await carApi('/' + encodeURIComponent(id) + '/duplicate', { method: 'POST' });
      if (!S) return;
      carToast('Carrossel duplicado.', 'success');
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

  async function doDelete(id, btn) {
    var item = findItem(id);
    if (!item || typeof showConfirm !== 'function') return;
    var ok = await showConfirm({
      title: 'Excluir carrossel?',
      message: '“' + cardTitle(item) + '” e todas as suas imagens serão apagados. Não dá para desfazer.',
      confirmText: 'Excluir',
      cancelText: 'Cancelar',
      danger: true,
    });
    if (!S) return;
    if (!ok) { refocus(id, btn); return; }
    try {
      await carApi('/' + encodeURIComponent(id), { method: 'DELETE' });
      if (!S) return;
      // Foco: próximo cartão (ou o anterior) depois da exclusão.
      var li = S.cards.get(id) && S.cards.get(id).li;
      var sib = li && (li.nextElementSibling || li.previousElementSibling);
      var sibId = sib && sib.getAttribute('data-car-id');
      S.items = S.items.filter(function (it) { return it.id !== id; });
      render();
      carToast('Carrossel excluído.', 'success');
      var alvo = (sibId && S.ui.content.querySelector('[data-car-open="' + sibId + '"]')) ||
        S.ui.content.querySelector('[data-car-new], .car-lista-state button') || S.ui.novo;
      if (alvo) alvo.focus();
    } catch (e) {
      if (!S) return;
      carToast(e && e.message ? e.message : 'Não foi possível excluir.', 'error');
      refocus(id, btn);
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
      list = Array.isArray(list) ? list : [];
      notifyTransitions(mine.items, list);
      mine.items = list;
      mine.state = 'ready';
      render();
    } catch (e) {
      if (S !== mine || seq !== mine.seq || (e && e.name === 'AbortError')) return;
      if (silent && mine.state === 'ready') { schedulePoll(); return; }   // falha de polling: tenta de novo
      mine.state = 'error';
      mine.error = e && e.message ? e.message : null;
      render();
    }
    if (S === mine && seq === mine.seq) schedulePoll();
  }

  function notifyTransitions(before, after) {
    if (!Array.isArray(before)) return;
    var prev = {};
    before.forEach(function (it) { prev[it.id] = it.status; });
    after.forEach(function (it) {
      if (!BUSY[prev[it.id]]) return;
      if (it.status === 'pronto') carToast('“' + cardTitle(it) + '” ficou pronto.', 'success');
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
      root: root, ui: ui, items: null, state: 'loading', error: null,
      query: '', sort: readSort(), cards: new Map(), thumbs: new Map(), grid: null,
      menu: null, timer: null, ctrl: null, seq: 0, pending: {}, newCard: buildNewCard(),
      ro: null, handlers: null,
    };
    ui.ordem.value = S.sort;
    S.ro = typeof ResizeObserver === 'function'
      ? new ResizeObserver(function (entries) { entries.forEach(function (en) { fitThumb(en.target); }); })
      : { observe: function () {}, unobserve: function () {}, disconnect: function () {} };

    ui.busca.addEventListener('input', function () { S.query = ui.busca.value; render(); });
    ui.busca.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && ui.busca.value) { ui.busca.value = ''; S.query = ''; render(); }
    });
    ui.ordem.addEventListener('change', function () { S.sort = ui.ordem.value; saveSort(S.sort); render(); });

    S.handlers = { pointer: onDocPointer, view: onViewportChange, vis: onVisibility };
    document.addEventListener('pointerdown', onDocPointer, true);
    window.addEventListener('resize', onViewportChange);
    window.addEventListener('scroll', onViewportChange, true);
    document.addEventListener('visibilitychange', onVisibility);

    render();
    load(false);
  }

  function unmount() {
    if (!S) return;
    var cur = S;
    clearPoll();
    closeMenu(false);
    if (cur.ctrl) cur.ctrl.abort();
    cur.ro.disconnect();
    document.removeEventListener('pointerdown', onDocPointer, true);
    window.removeEventListener('resize', onViewportChange);
    window.removeEventListener('scroll', onViewportChange, true);
    document.removeEventListener('visibilitychange', onVisibility);
    S = null;
  }

  /** Chamado pelo núcleo quando o usuário volta para a aba: recarrega sem piscar. */
  function refresh() { if (S) load(true); }

  CarCore.register('lista', { mount: mount, unmount: unmount, refresh: refresh });
})();
