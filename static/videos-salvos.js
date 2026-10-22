/*
 * videos-salvos.js — tela "Vídeos salvos" (protótipo videos-salvos.html).
 *
 * Biblioteca (grade/lista, filtros, busca no servidor com trecho, agrupar por categoria),
 * Favoritos, Coleções, Categorias, Configurações (admin), painel do vídeo e o modal
 * "Adicionar vídeo" com as etapas reais do processamento (polling do job).
 *
 * Dados: /api/videos-salvos (banco SQLite no servidor). Funções puras no topo, exportadas
 * por module.exports para os testes em Node.
 * SEGURANÇA: texto de usuário/IA só por textContent. Nenhum innerHTML aqui.
 */
(function () {
  'use strict';

  var API = '/api/videos-salvos';
  var PLAT = { ig: 'Instagram', tt: 'TikTok', fb: 'Facebook' };
  var STATUS = { pending: 'Pendente', watched: 'Assistido', applied: 'Aplicado' };
  var STATUS_ORDER = { pending: 0, watched: 1, applied: 2 };
  var HUES = [40, 150, 265, 320, 85, 15, 200];
  var MON = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'];
  var VIEWS = [['library', 'Biblioteca'], ['favorites', 'Favoritos'], ['collections', 'Coleções'],
               ['categories', 'Categorias'], ['settings', 'Configurações']];
  var SORTS = [['saved:desc', 'Mais recentes'], ['saved:asc', 'Mais antigos'], ['title:asc', 'Título A–Z'],
               ['title:desc', 'Título Z–A'], ['category:asc', 'Categoria'], ['status:asc', 'Status'],
               ['platform:asc', 'Plataforma']];
  var COLS = [['title', 'Vídeo', 'asc'], ['category', 'Categoria', 'asc'], ['platform', 'Plataforma', 'asc'],
              ['tools', 'Ferramentas', 'asc'], ['status', 'Status', 'asc'], ['saved', 'Salvo', 'desc'],
              ['fav', '★', 'desc']];
  var GROUPS = [['none', 'Sem agrupar'], ['category', 'Categoria'], ['collection', 'Coleção'], ['platform', 'Plataforma'],
                ['status', 'Status'], ['author', 'Autor'], ['month', 'Mês em que salvou']];
  var COLS_OPTS = ['auto', 1, 2, 3, 4, 5, 6, 7, 8, 10];
  var CARD_MIN = 140, CARD_MAX = 420;
  // Famílias das ferramentas no filtro (a primeira regra que bater vale; o resto é "Outras")
  var FAMILIAS = [
    ['SEO e busca', /seo|search console|semrush|ahrefs|dataforseo|pagespeed|lighthouse|\bcrux\b|indexnow|bing|yandex|trends|analytics|business profile|meu neg[óo]cio|apple business|google maps|apple maps|yelp|\bbbb\b|nextdoor|webmaster|ai mode|ai overview|llms?\.txt|schema|backlink|keyword|indexa|rankme|overrank|serp/i],
    ['IA e agentes', /claude|chatgpt|\bgpt|openai|gemini|copilot|perplexity|llama|mistral|deepseek|grok|kimi|glm|qwen|anthropic|hugging ?face|openrouter|vllm|nvidia|cuda|antigravity|hermes|openclaw|fable|opus|sonnet|codex|cursor|cline|windsurf|lovable|bolt|\bv0\b|\bmcp\b|model context|agent|\bllm|ollama|notebooklm|flowise|n8n|composio|replit|\bia\b|\bai\b/i],
    ['Vídeo, áudio e imagem', /v[íi]deo|video|remotion|hyperframes|capcut|opencut|openmontage|openshorts|opusclip|invideo|seedance|higgsfield|heygen|runway|sora|\bveo\b|midjourney|stable diffusion|comfyui|nano banana|fal\.ai|flux|elevenlabs|voice|tts|whisper|dublagem|[áa]udio|yt-dlp|ffmpeg|after effects|premiere|davinci|gsap|lottie|motion|imagem|image|photo|foto/i],
    ['Redes sociais e conteúdo', /instagram|tiktok|youtube|facebook|\bmeta\b|messenger|linkedin|whatsapp|baileys|telegram|discord|reddit|twitter|^x$|threads|canva|manychat|pinterest|spotify|netflix|google tv|android tv|nvidia shield/i],
    ['Marketing e vendas', /ads\b|advantage|audience network|an[úu]nc|pixel|shopify|hubspot|mailchimp|listmonk|gohighlevel|klaviyo|stripe|paypal|ko-fi|hotmart|kiwify|vturb|crm|chatwoot|intercom|braze|e-?mail|gmail|outlook|postmark|smtp|sendgrid|lemlist|apollo|zapier|make\.com|\bsms\b|sternify|ecommerce|checkout/i],
    ['Produtividade e Google', /^google$|google drive|google sheets|google docs|notion|slack|microsoft|office|excel|figma|adobe|wordpress|app store|apple|calendar|trello|monday|asana|obsidian|pushover|ntfy/i],
    ['Desenvolvimento e infraestrutura', /github|\bgit\b|docker|python|node|typescript|javascript|react|next\.?js|vue|svelte|npm|npx|pypi|\buvx?\b|\bbun\b|prisma|postgres|mysql|sqlite|mongo|supabase|firebase|vercel|netlify|heroku|digitalocean|cloudflare|aws|azure|gcp|kubernetes|nginx|linux|macos|android|\bios\b|chrom|playwright|puppeteer|selenium|firecrawl|scrap|crawl|rust|golang|\bgo\b|api|sdk|cli\b|curl|swagger|vs ?code|terminal|bash|redis|clerk|auth|webgpu|three\.js|tailwind|devtools|wasm|json|sql|deploy|server|self-hosted|open ?source/i]
  ];
  function familiaFerramenta(nome) {
    for (var i = 0; i < FAMILIAS.length; i++) if (FAMILIAS[i][1].test(nome)) return FAMILIAS[i][0];
    return 'Outras';
  }
  var POLL_MS = 3000;
  var JOB_POLL_MS = 900;
  var PREF_KEY = 'vs-prefs';

  // ─────────────────────────────────────────────────────────────
  //  Funções puras
  // ─────────────────────────────────────────────────────────────

  function fmtT(s) {
    s = Math.max(0, Math.round(Number(s) || 0));
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  }

  /** 'Hoje', 'Ontem', 'há 3 dias', 'Out 2'. ts em segundos; now em ms (injetável). */
  function fmtDate(ts, now) {
    var n = new Date(now == null ? Date.now() : now);
    var d = new Date((Number(ts) || 0) * 1000);
    var dia = function (x) { return Date.UTC(x.getFullYear(), x.getMonth(), x.getDate()); };
    var dias = Math.round((dia(n) - dia(d)) / 86400000);
    if (dias <= 0) return 'Hoje';
    if (dias === 1) return 'Ontem';
    if (dias < 7) return 'há ' + dias + ' dias';
    return MON[d.getMonth()] + ' ' + d.getDate();
  }

  function daysAgo(ts, now) {
    var n = now == null ? Date.now() : now;
    return Math.floor((n - (Number(ts) || 0) * 1000) / 86400000);
  }

  function detectPlatform(url) {
    var u = String(url || '').toLowerCase();
    if (/instagram\.com|instagr\.am/.test(u)) return 'ig';
    if (/tiktok\.com/.test(u)) return 'tt';
    if (/facebook\.com|fb\.watch|fb\.com/.test(u)) return 'fb';
    return null;
  }

  /**
   * Quebra um texto colado em links de vídeo: separa por espaço, vírgula, ponto e
   * vírgula ou quebra de linha, tira pontuação grudada no fim, completa https:// e
   * descarta repetidos. Devolve { valid: [{url, platform}], invalid: [{raw}] }.
   */
  function parseLinks(text) {
    var valid = [], invalid = [], vistos = {};
    String(text || '').split(/[\s,;]+/).forEach(function (raw) {
      var t = raw.replace(/^[<("'\[]+/, '').replace(/[).,;'">\]]+$/, '');
      if (!t) return;
      var url = /^https?:\/\//i.test(t) ? t : 'https://' + t;
      var plat = detectPlatform(url);
      var chave = url.replace(/^https?:\/\/(www\.|m\.)?/i, '').replace(/[?#].*$/, '').replace(/\/+$/, '').toLowerCase();
      if (!plat) {
        if (!vistos['?' + t]) { vistos['?' + t] = 1; invalid.push({ raw: t }); }
        return;
      }
      if (vistos[chave]) return;
      vistos[chave] = 1;
      valid.push({ url: url, platform: plat });
    });
    return { valid: valid, invalid: invalid };
  }

  function hueColor(h) {
    return h == null ? 'var(--cv-faint)' : 'oklch(0.64 0.17 ' + h + ')';
  }

  function emptyFilters() {
    // categorias, autores, ferramentas e tags aceitam vários ao mesmo tempo (vale qualquer um
    // dos marcados); 'none' em categories é "Sem categoria"
    return { platforms: [], categories: [], tags: [], tools: [], authors: [], date: 'any', status: [],
             favorites: false, collection: null };
  }

  /** Aplica os filtros. hits: null (sem busca) ou {id: trecho|null} vindo do servidor. */
  function filterVideos(videos, f, hits, collections, now) {
    var col = f.collection != null ? (collections || []).find(function (c) { return c.id === f.collection; }) : null;
    return (videos || []).filter(function (v) {
      if (f.platforms.length && f.platforms.indexOf(v.platform) < 0) return false;
      if (f.categories.length && f.categories.indexOf(v.category_id == null ? 'none' : v.category_id) < 0) return false;
      if (f.status.length && f.status.indexOf(v.status) < 0) return false;
      if (f.tags.length && !f.tags.some(function (t) { return (v.tags || []).indexOf(t) >= 0; })) return false;
      if (f.tools.length && !f.tools.some(function (t) { return (v.tools || []).indexOf(t) >= 0; })) return false;
      if (f.authors.length && f.authors.indexOf(v.author) < 0) return false;
      if (f.date !== 'any' && daysAgo(v.saved_at, now) > Number(f.date)) return false;
      if (f.favorites && !v.favorite) return false;
      if (col && col.video_ids.indexOf(v.id) < 0) return false;
      if (hits && !Object.prototype.hasOwnProperty.call(hits, String(v.id))) return false;
      return true;
    });
  }

  function catById(categories, id) {
    return (categories || []).find(function (c) { return c.id === id; }) || null;
  }

  /** Ordena sem mutar. sort = 'chave:asc|desc'. Desempate: id mais novo primeiro. */
  function sortVideos(list, sort, categories) {
    var p = String(sort || 'saved:desc').split(':');
    var key = p[0], m = p[1] === 'desc' ? -1 : 1;
    var coll = new Intl.Collator('pt-BR', { sensitivity: 'base', numeric: true });
    var val = function (v) {
      if (key === 'title') return v.title || '';
      if (key === 'category') { var c = catById(categories, v.category_id); return c ? c.name : '~'; }
      if (key === 'platform') return PLAT[v.platform] || '';
      if (key === 'tools') return (v.tools || []).join(', ') || '~';
      if (key === 'status') return STATUS_ORDER[v.status] || 0;
      if (key === 'fav') return v.favorite ? 1 : 0;
      return Number(v.saved_at) || 0;
    };
    return (list || []).slice().sort(function (a, b) {
      var x = val(a), y = val(b);
      var r = (typeof x === 'string') ? coll.compare(x, y) : (x < y ? -1 : x > y ? 1 : 0);
      return (r * m) || (b.id - a.id);
    });
  }

  /** Grupos por categoria (na ordem das categorias; "Sem categoria" por último). */
  function groupByCategory(list, categories) {
    var defs = (categories || []).map(function (c) { return { key: c.id, name: c.name, hue: c.hue }; });
    defs.push({ key: null, name: 'Sem categoria', hue: null });
    return defs.map(function (g) {
      return { key: g.key, name: g.name, hue: g.hue,
               items: list.filter(function (v) { return (v.category_id == null ? null : v.category_id) === g.key; }) };
    }).filter(function (g) { return g.items.length; });
  }

  /** Grupos para "Agrupar por". Um vídeo pode estar em mais de uma coleção (aparece nas duas). */
  function groupVideos(list, by, categories, collections) {
    if (by === 'category') return groupByCategory(list, categories);
    var grupos = [], porChave = {};
    var poe = function (key, name, hue, v) {
      if (!porChave[key]) { porChave[key] = { key: key, name: name, hue: hue, items: [] }; grupos.push(porChave[key]); }
      porChave[key].items.push(v);
    };
    if (by === 'collection') {
      var cols = (collections || []).slice().sort(function (a, b) { return a.name.localeCompare(b.name, 'pt'); });
      cols.forEach(function (c, i) { porChave['c' + c.id] = { key: 'c' + c.id, name: c.name, hue: HUES[i % HUES.length], items: [] }; grupos.push(porChave['c' + c.id]); });
      list.forEach(function (v) {
        var em = cols.filter(function (c) { return (c.video_ids || []).indexOf(v.id) >= 0; });
        if (!em.length) poe('_none', 'Sem coleção', null, v);
        em.forEach(function (c) { porChave['c' + c.id].items.push(v); });
      });
    } else if (by === 'platform') {
      Object.keys(PLAT).forEach(function (p, i) { list.filter(function (v) { return v.platform === p; }).forEach(function (v) { poe(p, PLAT[p], HUES[i], v); }); });
    } else if (by === 'status') {
      list.forEach(function (v) {
        if (v.state === 'ready') poe(v.status, STATUS[v.status] || v.status, { pending: 200, watched: 265, applied: 150 }[v.status], v);
        else if (v.state === 'error') poe('_error', 'Com erro', 15, v);
        else poe('_queue', 'Na fila ou processando', 85, v);
      });
      var ordem = ['_queue', '_error', 'pending', 'watched', 'applied'];
      grupos.sort(function (a, b) { return ordem.indexOf(a.key) - ordem.indexOf(b.key); });
    } else if (by === 'author') {
      list.forEach(function (v) { poe(v.author ? 'a:' + v.author : '_none', v.author || 'Sem autor', null, v); });
      grupos.sort(function (a, b) { return (a.key === '_none') - (b.key === '_none') || b.items.length - a.items.length || a.name.localeCompare(b.name, 'pt'); });
      grupos.forEach(function (g, i) { if (g.key !== '_none') g.hue = HUES[i % HUES.length]; });
    } else if (by === 'month') {
      list.forEach(function (v) {
        var d = new Date((v.saved_at || 0) * 1000);
        var k = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0');
        poe(k, MON[d.getMonth()] + ' ' + d.getFullYear(), HUES[d.getMonth() % HUES.length], v);
      });
      grupos.sort(function (a, b) { return a.key < b.key ? 1 : -1; });
    } else {
      return [{ key: 'all', name: '', hue: null, items: list }];
    }
    return grupos.filter(function (g) { return g.items.length; });
  }

  function countLabel(shown, total) {
    return shown + ' de ' + total + (total === 1 ? ' vídeo' : ' vídeos');
  }

  function uniq(a) { return (a || []).filter(function (x, i, t) { return t.indexOf(x) === i; }); }

  function plural(n, um, varios) { return n + ' ' + (n === 1 ? um : varios); }

  function uniqSorted(arrs) {
    var s = {};
    arrs.forEach(function (a) { (a || []).forEach(function (x) { s[x] = 1; }); });
    return Object.keys(s).sort(function (a, b) { return a.localeCompare(b, 'pt-BR'); });
  }

  /** Árvore de arquivos para Configurações: [{text, kind}] com pastas antes dos arquivos delas. */
  function fileTree(root, files) {
    var out = [{ text: String(root || '').replace(/\/$/, '') + '/', kind: 'root' }];
    var last = null;
    (files || []).slice().sort().forEach(function (rel) {
      var parts = rel.split('/');
      var dir = parts.length > 1 ? parts.slice(0, -1).join('/') : '';
      if (dir && dir !== last) { out.push({ text: '  ' + dir + '/', kind: 'dir' }); last = dir; }
      out.push({ text: (dir ? '    ' : '  ') + parts[parts.length - 1], kind: 'file' });
    });
    return out;
  }

  /** Estado das etapas do job para o modal: [{label, state}] (pending|active|done|error|cancelled). */
  function jobSteps(job) {
    return ((job && job.steps) || []).map(function (s) { return { key: s.key, label: s.label, state: s.state }; });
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
      else if (k === 'style') Object.keys(v).forEach(function (s) { el.style.setProperty(s, v[s]); });
      else if (k.slice(0, 2) === 'on') el.addEventListener(k.slice(2), v);
      else if (k === 'value') el.value = v;
      else if (k === 'checked' || k === 'disabled' || k === 'hidden') el[k] = !!v;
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

  async function api(method, path, body) {
    var opt = { method: method, headers: {} };
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    var r = await fetch(API + path, opt);
    var data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) {
      var err = new Error((data && data.detail && typeof data.detail === 'string') ? data.detail
        : 'Erro ' + r.status + '. Tente de novo.');
      err.status = r.status; err.data = data;
      throw err;
    }
    return data;
  }

  function toast(msg, type) {
    if (typeof window.showToast === 'function') window.showToast(msg, type || '');
  }

  // ─────────────────────────────────────────────────────────────
  //  Estado
  // ─────────────────────────────────────────────────────────────
  var S = {
    loaded: false, loadError: null, videos: [], categories: [], collections: [], settings: null, ai: {},
    role: 'public', view: 'library', f: emptyFilters(), query: '', hits: null, searching: false,
    sort: 'saved:desc', viewMode: 'grid', groupBy: 'none', collapsed: {}, drop: null, dropQ: '',
    cardMin: 200, cols: 'auto', sel: {}, lastSel: null, order: [], bulkBusy: false,
    lim: {}, limAssin: '', selCx: [],
    openId: null, detail: null, tab: 'transcript', newCatHue: 200,
    add: null, undo: null, settingsInfo: null
  };
  var root = null, refs = {}, pollT = null, searchT = null, jobT = null, undoT = null;

  function loadPrefs() {
    try {
      var p = JSON.parse(localStorage.getItem(PREF_KEY) || 'null');
      if (p) {
        if (p.viewMode === 'grid' || p.viewMode === 'list') S.viewMode = p.viewMode;
        if (SORTS.some(function (s) { return s[0] === p.sort; })) S.sort = p.sort;
        // groupBy era true/false (só por categoria): true vira 'category'
        S.groupBy = p.groupBy === true ? 'category' : GROUPS.some(function (g) { return g[0] === p.groupBy; }) ? p.groupBy : 'none';
        if (typeof p.cardMin === 'number') S.cardMin = Math.min(CARD_MAX, Math.max(CARD_MIN, p.cardMin));
        if (COLS_OPTS.indexOf(p.cols) >= 0) S.cols = p.cols;
      }
    } catch (e) { /* sem storage */ }
  }
  function savePrefs() {
    try { localStorage.setItem(PREF_KEY, JSON.stringify({ viewMode: S.viewMode, sort: S.sort, groupBy: S.groupBy,
                                                          cardMin: S.cardMin, cols: S.cols })); } catch (e) { /* sem storage */ }
  }

  function isAdmin() { return S.role === 'admin'; }
  function cat(id) { return catById(S.categories, id); }
  // índice por id, refeito quando a lista é trocada: com "Selecionar todos" num acervo de mil
  // vídeos, procurar um a um na lista deixava cada redesenho quadrático
  var porId = null, porIdDe = null;
  function videoById(id) {
    if (porIdDe !== S.videos) {
      porId = new Map();
      S.videos.forEach(function (v) { porId.set(v.id, v); });
      porIdDe = S.videos;
    }
    return porId.get(id) || null;
  }

  async function load() {
    try {
      var d = await api('GET', '');
      S.videos = d.videos || []; S.categories = d.categories || []; S.collections = d.collections || [];
      S.settings = d.settings; S.ai = d.ai || {}; S.role = d.role || 'public'; S.loaded = true; S.loadError = null;
    } catch (e) {
      S.loadError = e.message;
    }
    render();
    schedulePoll();
  }

  /** Enquanto algum vídeo processa, recarrega a lista (o card muda sozinho para pronto/erro). */
  function schedulePoll() {
    clearTimeout(pollT);
    if (!S.videos.some(function (v) { return v.state === 'processing' || v.state === 'queued'; })) return;
    pollT = setTimeout(async function () {
      try {
        var d = await api('GET', '');
        var antes = {};
        S.videos.forEach(function (v) { antes[v.id] = v.state; });
        // a cada 3 s a lista inteira volta do servidor; redesenhar mil cards sem nada novo
        // travava a tela enquanto a fila andava
        var mudou = JSON.stringify([d.videos, d.categories, d.collections]) !==
                    JSON.stringify([S.videos, S.categories, S.collections]);
        if (mudou) {
          S.videos = d.videos || []; S.categories = d.categories || []; S.collections = d.collections || [];
          if (S.query.trim()) runSearch();
          render();
        }
        var agora = (videoById(S.openId) || {}).state;
        if (S.openId != null && agora && antes[S.openId] !== agora) openDetail(S.openId, true);
      } catch (e) { /* tenta de novo no próximo ciclo */ }
      schedulePoll();
    }, POLL_MS);
  }

  // ─────────────────────────────────────────────────────────────
  //  Montagem
  // ─────────────────────────────────────────────────────────────
  function mount(el) {
    root = el;
    loadPrefs();
    var v = new URLSearchParams(location.search).get('v');
    if (VIEWS.some(function (x) { return x[0] === v; })) S.view = v;
    clear(root);
    refs.title = h('h1', { class: 'vs-h1', text: 'Biblioteca' });
    var head = h('div', { class: 'vs-head' },
      h('div', { class: 'vs-head-txt' }, h('div', { class: 'vs-crumb', text: 'Meu acervo · Biblioteca de conhecimento' }), refs.title),
      h('button', { type: 'button', class: 'vs-btn vs-btn-primary vs-btn-lg', onclick: openAdd }, '+ Adicionar vídeo'));
    refs.tabs = h('div', { class: 'vs-tabs', role: 'tablist', 'aria-label': 'Seções da Biblioteca de conhecimento' });
    refs.banner = h('div');
    // topo da biblioteca fica montado: a busca não perde o foco a cada render
    refs.pageTitle = h('h2', { class: 'vs-h2', hidden: true });
    refs.count = h('div', { class: 'vs-count', 'aria-live': 'polite' });
    refs.search = h('input', { class: 'vs-search', type: 'search', placeholder: 'Busque em títulos, transcrições, texto na tela, ferramentas…',
      'aria-label': 'Buscar vídeos', oninput: onQuery });
    refs.libTop = h('div', { class: 'vs-libtop', role: 'search' },
      h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '6px' } }, refs.pageTitle, refs.count), refs.search);
    refs.body = h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '24px' } });
    // tamanho dos cards e quantos por linha: montados uma vez (fora do refs.body, que o poll
    // redesenha a cada 3 s), para o controle deslizante não ser recriado no meio do arraste
    refs.gridCtl = buildGridCtl();
    // barra de ações em lote: em cima, antes dos filtros, e presa no topo ao rolar (aparece com a seleção)
    refs.bulk = h('div', { class: 'vs-bulk', role: 'region', 'aria-label': 'Ações nos vídeos selecionados', hidden: true });
    refs.main = h('div', { class: 'vs-main' }, head, refs.tabs, refs.banner, refs.libTop, refs.gridCtl, refs.bulk, refs.body);
    root.appendChild(refs.main);
    applyGridVars();
    document.addEventListener('keydown', onKey);
    window.addEventListener('popstate', function () {
      var vv = new URLSearchParams(location.search).get('v') || 'library';
      S.view = VIEWS.some(function (x) { return x[0] === vv; }) ? vv : 'library';
      render();
    });
    render();
    load();
  }

  function onKey(e) {
    if (e.key !== 'Escape') return;
    if (S.drop) { S.drop = null; render(); return; }
    if (S.add && !addBusy()) { closeAdd(); return; }
    if (S.openId != null) { closeDetail(); return; }
    if (selIds().length) { clearSel(); }
  }

  // ── tamanho dos cards (grade) ──────────────────────────────────
  function applyGridVars() {
    if (!refs.main) return;
    refs.main.style.setProperty('--vs-grid-cols', S.cols === 'auto'
      ? 'repeat(auto-fill, minmax(min(' + S.cardMin + 'px, 42vw), 1fr))'
      : 'repeat(' + S.cols + ', minmax(0, 1fr))');
    // cards pequenos: título e etiquetas menores, para não estourar
    var largura = S.cols === 'auto' ? S.cardMin : (refs.main.clientWidth || 1200) / S.cols;
    refs.main.classList.toggle('vs-cards-sm', largura < 180);
  }

  function buildGridCtl() {
    var tam = h('input', { type: 'range', min: String(CARD_MIN), max: String(CARD_MAX), step: '10', value: String(S.cardMin),
      'aria-label': 'Tamanho dos cards', class: 'vs-range',
      oninput: function (e) { S.cardMin = Number(e.target.value); if (S.cols !== 'auto') { S.cols = 'auto'; porLinha.value = 'auto'; }
        applyGridVars(); },
      onchange: savePrefs });
    var porLinha = h('select', { class: 'vs-select', 'aria-label': 'Cards por linha',
      onchange: function (e) { S.cols = e.target.value === 'auto' ? 'auto' : Number(e.target.value); applyGridVars(); savePrefs(); } },
      COLS_OPTS.map(function (n) { return h('option', { value: String(n), text: n === 'auto' ? 'Automático' : n + ' por linha' }); }));
    porLinha.value = String(S.cols);
    refs.tamanho = tam; refs.porLinha = porLinha;
    return h('div', { class: 'vs-gridctl', hidden: true },
      h('label', { class: 'vs-gridctl-item' }, h('span', { text: 'Tamanho' }), h('span', { class: 'vs-gridctl-ico', text: '▫' }), tam,
        h('span', { class: 'vs-gridctl-ico', text: '◻' })),
      h('label', { class: 'vs-gridctl-item' }, h('span', { text: 'Por linha' }), porLinha));
  }

  function setView(v, keepFilters) {
    S.view = v;
    if (!keepFilters) {
      S.f = emptyFilters();
      if (v === 'favorites') S.f.favorites = true;
    }
    var u = new URL(location.href);
    if (v === 'library') u.searchParams.delete('v'); else u.searchParams.set('v', v);
    history.pushState(null, '', u.pathname + u.search);
    render();
  }

  /** O elemento que rola a página (o app rola um contêiner próprio, não a janela). */
  function rolador() {
    for (var el = root && root.parentElement; el; el = el.parentElement) {
      var ov = getComputedStyle(el).overflowY;
      if ((ov === 'auto' || ov === 'scroll') && el.scrollHeight > el.clientHeight) return el;
    }
    return document.scrollingElement || document.documentElement;
  }

  function render() {
    if (!root) return;
    // redesenhar a lista (marcar um card, o poll de 3 s) esvazia o corpo por um instante e o
    // navegador jogava a página para o topo: guarda e devolve a rolagem
    var sc = rolador(), y = sc ? sc.scrollTop : 0;
    renderSemPerderRolagem();
    if (sc && sc.scrollTop !== y) sc.scrollTop = y;
  }

  var maisObs = [];
  function renderSemPerderRolagem() {
    maisObs.forEach(function (o) { o.disconnect(); });
    maisObs = [];
    S.selCx = [];
    renderTabs();
    renderBanner();
    var lib = S.view === 'library' || S.view === 'favorites';
    refs.libTop.hidden = !lib || !S.loaded;
    refs.gridCtl.hidden = !lib || !S.loaded || S.viewMode !== 'grid';
    clear(refs.body);
    renderBulk();
    if (!S.loaded) {
      refs.title.textContent = 'Biblioteca de conhecimento';
      add(refs.body, S.loadError
        ? h('div', { class: 'vs-alert vs-alert-err', role: 'alert' }, S.loadError,
            h('button', { type: 'button', class: 'vs-btn', onclick: load }, 'Tentar de novo'))
        : h('div', { class: 'vs-count', text: 'Carregando…' }));
      return;
    }
    var label = (VIEWS.find(function (x) { return x[0] === S.view; }) || VIEWS[0])[1];
    refs.title.textContent = label;
    if (lib) renderLibrary();
    else if (S.view === 'collections') renderCollections();
    else if (S.view === 'categories') renderCategories();
    else if (S.view === 'settings') renderSettings();
  }

  function renderTabs() {
    clear(refs.tabs);
    var counts = { library: S.videos.length, favorites: S.videos.filter(function (v) { return v.favorite; }).length,
                   collections: S.collections.length, categories: S.categories.length, settings: '' };
    VIEWS.forEach(function (x) {
      if (x[0] === 'settings' && !isAdmin()) return;
      var on = S.view === x[0] || (x[0] === 'collections' && S.view === 'library' && S.f.collection != null);
      add(refs.tabs, h('button', { type: 'button', class: 'vs-tab', role: 'tab', 'aria-selected': on ? 'true' : 'false',
        onclick: function () { setView(x[0]); } }, x[1],
        S.loaded && counts[x[0]] !== '' ? h('span', { class: 'vs-tab-count', text: String(counts[x[0]]) }) : null));
    });
  }

  function renderBanner() {
    clear(refs.banner);
    if (!S.loaded) return;
    var proc = S.videos.filter(function (v) { return v.state === 'processing'; }).length;
    var fila = S.videos.filter(function (v) { return v.state === 'queued'; }).length;
    if (proc || fila) {
      add(refs.banner, h('div', { class: 'vs-banner vs-banner-info', role: 'status' }, h('span', { class: 'vs-spin', 'aria-hidden': 'true' }),
        [proc ? 'Processando ' + proc : '', fila ? fila + ' na fila' : ''].filter(Boolean).join(' · ')));
    }
    var t = S.ai.text || {}, tr = S.ai.transcribe || {};
    var falta = [];
    if (tr.ok === false) falta.push('transcrição');
    if (t.ok === false) falta.push('análise');
    if (!falta.length) return;
    add(refs.banner, h('div', { class: 'vs-banner', role: 'status' },
      'A IA de ' + falta.join(' e ') + ' não está configurada. ' +
      (t.ok === false ? 'Os vídeos são salvos com transcrição e frames, mas sem resumo e categoria. ' : ''),
      isAdmin() ? h('a', { href: '/admin/ia', text: 'Abrir Configurações e Integrações →' })
                : h('span', { text: 'Peça ao administrador para configurar.' })));
  }

  // ── Biblioteca ───────────────────────────────────────────────
  function onQuery(e) {
    S.query = e.target.value;
    clearTimeout(searchT);
    if (!S.query.trim()) { S.hits = null; render(); return; }
    searchT = setTimeout(runSearch, 250);
  }

  async function runSearch() {
    var q = S.query.trim();
    if (!q) { S.hits = null; render(); return; }
    try {
      var d = await api('GET', '/search?q=' + encodeURIComponent(q));
      if (S.query.trim() !== q) return;
      S.hits = d.hits || {};
    } catch (e) { S.hits = {}; }
    render();
  }

  function setF(patch) {
    Object.keys(patch).forEach(function (k) { S.f[k] = patch[k]; });
    if (S.view !== 'library' && S.view !== 'favorites') S.view = 'library';
    render();
  }

  function tog(key, val) {
    var a = S.f[key];
    S.f[key] = a.indexOf(val) >= 0 ? a.filter(function (x) { return x !== val; }) : a.concat([val]);
    render();
  }

  function resetAll() {
    S.query = ''; S.hits = null; refs.search.value = '';
    var fav = S.view === 'favorites';
    S.f = emptyFilters(); S.f.favorites = fav;
    render();
  }

  function renderLibrary() {
    var f = S.f, vids = S.videos;
    var list = sortVideos(filterVideos(vids, f, S.hits, S.collections), S.sort, S.categories);
    var col = f.collection != null ? S.collections.find(function (c) { return c.id === f.collection; }) : null;
    var umaCat = f.categories.length === 1 ? f.categories[0] : null;
    var activeCat = umaCat != null && umaCat !== 'none' ? cat(umaCat) : null;
    var pageTitle = col ? col.name : (f.favorites && S.view !== 'favorites') ? 'Favoritos'
      : activeCat ? activeCat.name : umaCat === 'none' ? 'Sem categoria' : '';
    refs.pageTitle.hidden = !pageTitle;
    refs.pageTitle.textContent = pageTitle;
    refs.count.textContent = S.view === 'favorites'
      ? countLabel(list.length, vids.filter(function (v) { return v.favorite; }).length)
      : countLabel(list.length, vids.length);
    if (refs.search.value !== S.query) refs.search.value = S.query;
    // antes da barra de filtros: o "Selecionar todos (N)" dela usa a lista já filtrada
    S.visible = list.map(function (v) { return v.id; });
    // quantos cards cada grupo já mostra: volta ao começo só quando o conjunto muda (filtro,
    // busca, ordem, agrupamento, modo); um redesenho do poll mantém o que já foi rolado
    var assin = [S.view, JSON.stringify(f), S.query, S.sort, S.groupBy, S.viewMode].join('|');
    if (assin !== S.limAssin) { S.lim = {}; S.limAssin = assin; }

    add(refs.body, filterBar(list));
    if (S.drop) add(refs.body, h('div', { class: 'vs-scrim-click', onclick: function () { S.drop = null; render(); } }));

    if (!list.length) {
      var q = S.query.trim(), nActive = activeChips().length;
      var t, p, a;
      if (!vids.length) { t = 'Nenhum vídeo ainda'; p = 'Cole um link do Instagram, TikTok ou Facebook e a IA transcreve, captura os frames e organiza para você.'; a = ['Adicionar o primeiro vídeo', openAdd]; }
      else if (q && !nActive) { t = 'Nenhum vídeo menciona “' + q + '”'; p = 'A busca olha títulos, resumos, transcrições e texto na tela. Tente uma palavra menor ou diferente.'; a = ['Limpar busca', resetAll]; }
      else if (S.view === 'favorites' && !nActive && !q) { t = 'Nenhum favorito ainda'; p = 'Toque na estrela de um vídeo para guardar aqui.'; a = ['Ver biblioteca', function () { setView('library'); }]; }
      else { t = 'Nenhum vídeo com esses filtros'; p = 'Remova um filtro ou limpe todos para ver mais vídeos.'; a = ['Limpar filtros', resetAll]; }
      add(refs.body, h('div', { class: 'vs-empty' }, h('div', { class: 'vs-empty-t', text: t }), h('div', { class: 'vs-empty-p', text: p }),
        h('button', { type: 'button', class: 'vs-btn', onclick: a[1] }, a[0])));
      return;
    }

    var groups;
    if (S.groupBy !== 'none') {
      groups = groupVideos(list, S.groupBy, S.categories, S.collections).map(function (g) {
        var k = S.groupBy + ':' + (g.key == null ? '_none' : String(g.key));
        return { key: k, name: g.name, color: hueColor(g.hue), items: g.items, collapsible: true, open: !S.collapsed[k] };
      });
    } else {
      groups = [{ key: 'all', name: pageTitle || (S.view === 'favorites' ? 'Favoritos' : 'Todos os vídeos'), color: 'var(--cv-blue)',
                  items: list, collapsible: false, open: true, hint: sortName() }];
    }
    S.groupKeys = groups.map(function (g) { return g.key; });
    // ordem em que aparecem (para o Shift+clique selecionar um intervalo)
    S.order = [];
    groups.forEach(function (g) { if (g.open) g.items.forEach(function (v) { S.order.push(v.id); }); });
    groups.forEach(function (g) { add(refs.body, groupSection(g)); });
  }

  function sortName() {
    var p = S.sort.split(':');
    var c = COLS.find(function (x) { return x[0] === p[0]; });
    var nome = c ? c[1].replace('★', 'favoritos') : 'Salvo';
    if (p[0] === 'saved') return 'Ordenado por ' + nome + (p[1] === 'desc' ? ', mais recentes primeiro' : ', mais antigos primeiro');
    return 'Ordenado por ' + nome + (p[1] === 'asc' ? ' ↑' : ' ↓');
  }

  function activeChips() {
    var f = S.f, out = [];
    f.platforms.forEach(function (p) { out.push([PLAT[p], function () { tog('platforms', p); }]); });
    f.status.forEach(function (k) { out.push([STATUS[k], function () { tog('status', k); }]); });
    f.categories.forEach(function (id) { var c = id === 'none' ? { name: 'Sem categoria' } : cat(id); if (c) out.push([c.name, function () { tog('categories', id); }]); });
    if (f.date !== 'any') out.push(['Últimos ' + f.date + ' dias', function () { setF({ date: 'any' }); }]);
    f.authors.forEach(function (a) { out.push([a, function () { tog('authors', a); }]); });
    f.tools.forEach(function (t) { out.push([t, function () { tog('tools', t); }]); });
    f.tags.forEach(function (t) { out.push(['#' + t, function () { tog('tags', t); }]); });
    if (f.collection != null) { var col = S.collections.find(function (x) { return x.id === f.collection; }); if (col) out.push(['Coleção: ' + col.name, function () { setF({ collection: null }); }]); }
    if (f.favorites && S.view !== 'favorites') out.push(['Favoritos', function () { setF({ favorites: false }); }]);
    return out;
  }

  function filterBar() {
    var f = S.f;
    // cada filtro lista e conta só o que existe nos vídeos que passam nos OUTROS filtros
    // (com a busca); o que já está marcado continua na lista mesmo se zerar
    var base = function (sem) {
      var g = Object.assign({}, f);
      if (sem === 'date') g.date = 'any'; else g[sem] = Array.isArray(f[sem]) ? [] : f[sem];
      return filterVideos(S.videos, g, S.hits, S.collections);
    };
    // conta numa passada só: `chaves(v)` diz em quais opções o vídeo entra. Testar cada opção
    // contra todos os vídeos era tags × vídeos (milhões de comparações) a cada redesenho
    var facet = function (sem, opts, chaves) {
      var vs = base(sem), cont = {};
      vs.forEach(function (v) { (chaves(v) || []).forEach(function (k) { cont[k] = (cont[k] || 0) + 1; }); });
      return opts.map(function (o) { o.n = cont[o.v] || 0; return o; })
        .filter(function (o) { return o.n > 0 || (Array.isArray(f[sem]) ? f[sem].indexOf(o.v) >= 0 : f[sem] === o.v); })
        .sort(function (a, b) { return ['tools', 'tags', 'authors'].indexOf(sem) < 0 ? 0 : (b.n - a.n) || a.label.localeCompare(b.label, 'pt'); });
    };
    var vids = S.videos;
    var catDaTag = {};
    (function () {
      var cont = {};
      vids.forEach(function (v) {
        var nome = (cat(v.category_id) || { name: 'Sem categoria' }).name;
        (v.tags || []).forEach(function (t) { (cont[t] = cont[t] || {})[nome] = (cont[t][nome] || 0) + 1; });
      });
      Object.keys(cont).forEach(function (t) {
        catDaTag[t] = Object.keys(cont[t]).sort(function (a, b) { return cont[t][b] - cont[t][a]; })[0];
      });
    })();
    var groups = [
      dropdown('plat', 'Plataforma', facet('platforms', Object.keys(PLAT).map(function (p) { return { v: p, label: PLAT[p] }; }),
          function (v) { return [v.platform]; }),
        function (v) { return f.platforms.indexOf(v) >= 0; }, function (v) { tog('platforms', v); }, f.platforms.length, function () { setF({ platforms: [] }); }),
      dropdown('cat', 'Categoria', facet('categories', S.categories.map(function (c) { return { v: c.id, label: c.name, dot: hueColor(c.hue) }; })
          .concat([{ v: 'none', label: 'Sem categoria', dot: hueColor(null) }]),
          function (v) { return [v.category_id == null ? 'none' : v.category_id]; }),
        function (v) { return f.categories.indexOf(v) >= 0; }, function (v) { tog('categories', v); }, f.categories.length,
        function () { setF({ categories: [] }); }, true),
      dropdown('status', 'Status', facet('status', Object.keys(STATUS).map(function (k) { return { v: k, label: STATUS[k] }; }),
          function (v) { return [v.status]; }),
        function (v) { return f.status.indexOf(v) >= 0; }, function (v) { tog('status', v); }, f.status.length, function () { setF({ status: [] }); }),
      dropdown('date', 'Salvo', facet('date', [['7', 'Últimos 7 dias'], ['30', 'Últimos 30 dias'], ['90', 'Últimos 90 dias']].map(function (x) { return { v: x[0], label: x[1] }; }),
          function (v) { var d = daysAgo(v.saved_at); return ['7', '30', '90'].filter(function (x) { return d <= Number(x); }); }),
        function (v) { return f.date === v; }, function (v) { setF({ date: f.date === v ? 'any' : v }); }, f.date !== 'any' ? 1 : 0,
        function () { setF({ date: 'any' }); }, false, true),
      dropdown('author', 'Autor', facet('authors', uniqSorted(vids.map(function (v) { return v.author ? [v.author] : []; })).map(function (a) { return { v: a, label: a }; }),
          function (v) { return v.author ? [v.author] : []; }),
        function (v) { return f.authors.indexOf(v) >= 0; }, function (v) { tog('authors', v); }, f.authors.length,
        function () { setF({ authors: [] }); }, true),
      dropdown('tools', 'Ferramentas', facet('tools', uniqSorted(vids.map(function (v) { return v.tools; })).map(function (x) { return { v: x, label: x, group: familiaFerramenta(x) }; }),
          function (v) { return uniq(v.tools); }),
        function (v) { return f.tools.indexOf(v) >= 0; }, function (v) { tog('tools', v); }, f.tools.length, function () { setF({ tools: [] }); }, true),
      dropdown('tags', 'Tags da IA', facet('tags', uniqSorted(vids.map(function (v) { return v.tags; })).map(function (x) { return { v: x, label: '#' + x, group: catDaTag[x] || 'Sem categoria' }; }),
          function (v) { return uniq(v.tags); }),
        function (v) { return f.tags.indexOf(v) >= 0; }, function (v) { tog('tags', v); }, f.tags.length, function () { setF({ tags: [] }); }, true)
    ];
    var chips = activeChips().map(function (c) {
      return h('button', { type: 'button', class: 'vs-chip-on', 'aria-label': 'Remover filtro ' + c[0], onclick: c[1] }, c[0], h('span', { text: '×', 'aria-hidden': 'true' }));
    });
    var sel = h('select', { class: 'vs-select', 'aria-label': 'Ordenar', onchange: function (e) { S.sort = e.target.value; savePrefs(); render(); } },
      SORTS.map(function (s) { return h('option', { value: s[0], text: s[1] }); }));
    sel.value = S.sort;
    var agrupar = h('select', { class: 'vs-select', 'aria-label': 'Agrupar por',
      onchange: function (e) { S.groupBy = e.target.value; savePrefs(); render(); } },
      GROUPS.map(function (g) { return h('option', { value: g[0], text: g[0] === 'none' ? 'Sem agrupar' : 'Agrupar: ' + g[1] }); }));
    agrupar.value = S.groupBy;
    return h('div', { class: 'vs-filters' }, groups, chips,
      (chips.length || S.query.trim()) ? h('button', { type: 'button', class: 'vs-clear', onclick: resetAll }, 'Limpar tudo') : null,
      agrupar,
      S.groupBy !== 'none' ? [h('button', { type: 'button', class: 'vs-link', onclick: function () {
                     (S.groupKeys || []).forEach(function (k) { delete S.collapsed[k]; }); render(); } }, 'Expandir tudo'),
                   h('button', { type: 'button', class: 'vs-link', onclick: function () {
                     (S.groupKeys || []).forEach(function (k) { S.collapsed[k] = true; }); render(); } }, 'Recolher tudo')] : null,
      h('button', { type: 'button', class: 'vs-link', onclick: function () { selectMany(S.visible || [], true); } },
        'Selecionar todos (' + (S.visible || []).length + ')'),
      h('div', { class: 'vs-spacer' }), sel,
      h('div', { class: 'vs-seg', role: 'group', 'aria-label': 'Modo de exibição' },
        h('button', { type: 'button', 'aria-pressed': S.viewMode === 'grid' ? 'true' : 'false', onclick: function () { S.viewMode = 'grid'; savePrefs(); render(); } }, 'Grade'),
        h('button', { type: 'button', 'aria-pressed': S.viewMode === 'list' ? 'true' : 'false', onclick: function () { S.viewMode = 'list'; savePrefs(); render(); } }, 'Lista')));
  }

  function dropdown(key, title, opts, isOn, onPick, count, onClear, search, single) {
    var open = S.drop === key;
    var btn = h('button', { type: 'button', class: 'vs-drop-btn' + (count ? ' is-on' : ''), 'aria-haspopup': 'true', 'aria-expanded': open ? 'true' : 'false',
      onclick: function () { S.drop = open ? null : key; S.dropQ = ''; render(); } },
      title, count ? h('span', { class: 'vs-badge', text: String(count) }) : null, h('span', { class: 'vs-chev', 'aria-hidden': 'true' }));
    var wrap = h('div', { class: 'vs-drop' }, btn);
    if (!open) return wrap;
    var qq = S.dropQ.toLowerCase();
    var items = opts.filter(function (o) { return !search || !qq || o.label.toLowerCase().indexOf(qq) >= 0; });
    var pop = h('div', { class: 'vs-pop', role: 'group', 'aria-label': title });
    if (search) {
      var inp = h('input', { type: 'search', placeholder: 'Buscar…', value: S.dropQ, 'aria-label': 'Buscar em ' + title,
        oninput: function (e) { S.dropQ = e.target.value; render(); var n = root.querySelector('.vs-pop input'); if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); } } });
      add(pop, inp);
      setTimeout(function () { if (document.activeElement === document.body || !document.activeElement) inp.focus(); }, 0);
    }
    var porGrupo = items.some(function (o) { return o.group; });
    if (porGrupo) {
      // grupos com mais usos primeiro ("Outras"/"Sem categoria" por último); dentro, a ordem da faceta
      var tot = {};
      items.forEach(function (o) { tot[o.group] = (tot[o.group] || 0) + o.n; });
      var fim = function (g) { return g === 'Outras' || g === 'Sem categoria'; };
      var ordem = Object.keys(tot).sort(function (a, b) { return (fim(a) - fim(b)) || (tot[b] - tot[a]) || a.localeCompare(b, 'pt'); });
      items = ordem.reduce(function (acc, g) { return acc.concat(items.filter(function (o) { return o.group === g; })); }, []);
    }
    var grupoAtual = null;
    items.forEach(function (o) {
      if (porGrupo && o.group !== grupoAtual) {
        grupoAtual = o.group;
        add(pop, h('div', { class: 'vs-pop-group', role: 'presentation', text: o.group }));
      }
      var on = isOn(o.v);
      add(pop, h('button', { type: 'button', class: 'vs-opt', role: single ? 'menuitemradio' : 'menuitemcheckbox', 'aria-checked': on ? 'true' : 'false',
        onclick: function () { onPick(o.v); if (single) { S.drop = null; render(); } } },
        h('span', { class: 'vs-cb' + (single ? ' is-radio' : '') + (on ? ' is-on' : ''), text: on ? '✓' : '', 'aria-hidden': 'true' }),
        o.dot ? h('span', { class: 'vs-cat-dot', style: { background: o.dot, width: '8px', height: '8px' } }) : null,
        h('span', { class: 'vs-opt-label', text: o.label }), h('span', { class: 'vs-opt-n', text: String(o.n) })));
    });
    if (!items.length) add(pop, h('div', { class: 'vs-pop-empty', text: 'Nada encontrado' }));
    if (count) {
      add(pop, h('div', { class: 'vs-pop-sep' }));
      add(pop, h('button', { type: 'button', class: 'vs-opt', style: { color: 'var(--cv-blue)', 'font-weight': '600', 'font-size': '12px' },
        onclick: function () { onClear(); S.drop = null; render(); } }, 'Limpar ' + title));
    }
    add(wrap, pop);
    requestAnimationFrame(function () {
      var r = pop.getBoundingClientRect();
      if (r.right > window.innerWidth - 8) pop.style.left = Math.min(0, window.innerWidth - 8 - r.right) + 'px';
    });
    return wrap;
  }

  function groupSection(g) {
    var head = h('button', { type: 'button', class: 'vs-group-head' + (g.collapsible ? ' is-collapsible' : ''),
      'aria-expanded': g.collapsible ? (g.open ? 'true' : 'false') : null,
      style: g.collapsible ? { background: 'color-mix(in oklch, ' + g.color + ' 10%, var(--cv-surface))',
                               'border-bottom-color': g.open ? 'color-mix(in oklch, ' + g.color + ' 28%, var(--cv-surface))' : 'transparent' } : null,
      onclick: g.collapsible ? function () { S.collapsed[g.key] = !S.collapsed[g.key]; render(); } : null },
      g.collapsible ? h('span', { class: 'vs-group-chev', text: g.open ? '▾' : '▸', 'aria-hidden': 'true' }) : null,
      h('span', { class: 'vs-group-dot', style: { background: g.color } }),
      h('span', { class: 'vs-group-name', text: g.name }),
      h('span', { class: 'vs-pill-count', text: plural(g.items.length, 'vídeo', 'vídeos') }),
      h('span', { class: 'vs-group-hint', text: g.collapsible ? (g.open ? 'Recolher' : 'Expandir') : (g.hint || '') }));
    var ids = g.items.map(function (v) { return v.id; });
    var cx = h('input', { type: 'checkbox', class: 'vs-sel-group', 'aria-label': 'Selecionar todos de ' + g.name,
      onclick: function (e) { e.stopPropagation(); selectMany(ids, nMarcados(ids) < ids.length); } });
    marcarCaixa(cx, ids);
    S.selCx.push([cx, ids]);
    var bar = h('div', { class: 'vs-group-bar' }, cx, head);
    var sec = h('section', { class: 'vs-group', 'aria-label': g.name }, bar);
    if (!g.open) return sec;
    if (S.viewMode === 'list') {
      var tab = listTable(g.items);
      add(sec, tab.wrap);
      emPartes(g.key, g.items, tab.corpo, listRow, sec);
    } else {
      var grade = h('div', { class: 'vs-grid', role: 'list' });
      add(sec, grade);
      emPartes(g.key, g.items, grade, gridCard, sec);
    }
    return sec;
  }

  function nMarcados(ids) { return ids.filter(function (id) { return S.sel[id]; }).length; }
  function marcarCaixa(cx, ids) {
    var n = nMarcados(ids);
    cx.checked = n > 0 && n === ids.length;
    cx.indeterminate = n > 0 && n < ids.length;
  }

  /** Põe os cards em `dest` aos poucos: PARTE de cada vez, e mais uma parte quando a rolagem
   *  chega perto do fim (IntersectionObserver). Mil cards de uma vez eram 20 mil nós no DOM e
   *  cada clique redesenhava tudo; sem IntersectionObserver vai tudo de uma vez. */
  var PARTE = 120;
  function emPartes(chave, itens, dest, fazer, depois) {
    var feitos = 0;
    var alvo = Math.max(PARTE, S.lim[chave] || 0);
    var marca = null, obs = null;
    function mais(n) {
      var fim = Math.min(itens.length, feitos + n);
      var frag = document.createDocumentFragment();
      for (var i = feitos; i < fim; i++) frag.appendChild(fazer(itens[i]));
      dest.appendChild(frag);
      feitos = fim;
      S.lim[chave] = feitos;
      if (feitos >= itens.length && marca) { obs.disconnect(); marca.remove(); marca = null; }
    }
    if (typeof IntersectionObserver === 'undefined') { mais(itens.length); return; }
    mais(alvo);
    if (feitos >= itens.length) return;
    marca = h('div', { class: 'vs-mais', 'aria-hidden': 'true' });
    add(depois, marca);
    obs = new IntersectionObserver(function (es) {
      if (es.some(function (e) { return e.isIntersecting; })) mais(PARTE);
    }, { rootMargin: '1200px 0px' });
    obs.observe(marca);
    maisObs.push(obs);
  }

  function coverImg(v) {
    return v.has_cover ? h('img', { src: API + '/' + v.id + '/frames/frame-01.jpg', alt: '', loading: 'lazy' }) : null;
  }

  function catPill(v) {
    var c = cat(v.category_id), col = hueColor(c ? c.hue : null);
    return h('span', { class: 'vs-cat', style: { background: 'color-mix(in oklch, ' + col + ' 11%, var(--cv-surface))',
      'border-color': 'color-mix(in oklch, ' + col + ' 28%, var(--cv-surface))' },
      title: c ? c.name : 'Sem categoria' },
      h('span', { class: 'vs-cat-dot', style: { background: col } }), h('span', { class: 'vs-cat-nome', text: c ? c.name : 'Sem categoria' }));
  }

  function snippetBox(v, compact) {
    if (!S.hits) return null;
    var sn = S.hits[String(v.id)];
    if (!sn) return null;
    var mk = [sn.before ? '…' + sn.before : '…', h('mark', { text: sn.match }), (sn.after || '') + '…'];
    return compact ? h('div', { style: { 'font-size': '12px', color: 'var(--cv-fg2)' } }, h('b', { style: { color: 'var(--cv-blue)' }, text: sn.where + ' ' }), mk)
      : h('div', { class: 'vs-snip' }, h('div', { class: 'vs-snip-where', text: sn.where }), mk);
  }

  function favBtn(v, cls) {
    return h('button', { type: 'button', class: cls + (v.favorite ? ' is-on' : ''), 'aria-pressed': v.favorite ? 'true' : 'false',
      'aria-label': v.favorite ? 'Remover dos favoritos' : 'Adicionar aos favoritos',
      onclick: function (e) { e.stopPropagation(); patchVideo(v.id, { favorite: !v.favorite }); } }, v.favorite ? '★' : '☆');
  }

  function gridCard(v) {
    var cover = h('div', { class: 'vs-cover' }, coverImg(v));
    if (v.state === 'queued') {
      add(cover, h('div', { class: 'vs-cover-msg' }, h('span', { class: 'vs-stepwait', 'aria-hidden': 'true' }), 'Na fila'));
    } else if (v.state === 'processing') {
      add(cover, h('div', { class: 'vs-cover-msg' }, h('span', { class: 'vs-spin', 'aria-hidden': 'true' }), 'Processando…'));
    } else if (v.state === 'error') {
      add(cover, h('div', { class: 'vs-cover-msg is-error' }, 'Não deu certo', h('span', { text: v.error || '' })));
    }
    add(cover, h('div', { class: 'vs-cover-tl' }, h('span', { class: 'vs-tag-plat', text: PLAT[v.platform] }),
      v.is_new && v.state === 'ready' ? h('span', { class: 'vs-tag-new', text: 'Novo' }) : null));
    if (v.state === 'ready') {
      add(cover, favBtn(v, 'vs-fav'));
      if (v.duration) add(cover, h('span', { class: 'vs-dur', text: fmtT(v.duration) }));
      add(cover, h('span', { class: 'vs-status vs-status-' + v.status, text: STATUS[v.status] }));
    }
    var title = v.title || (v.state === 'processing' ? 'Processando link…' : v.state === 'queued' ? 'Na fila · ' + v.url : v.url);
    var marcado = !!S.sel[v.id];
    return h('div', { role: 'listitem', class: 'vs-card-wrap' + (marcado ? ' is-sel' : ''), 'data-vid': v.id }, selBox(v, title),
      h('button', { type: 'button', class: 'vs-card', onclick: function (e) { cardClick(v.id, e); }, 'data-title': title,
      'aria-label': rotuloCard(marcado, title) }, cover,
      h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '6px', 'min-width': '0' } },
        h('div', { class: 'vs-card-title', text: title }),
        h('div', { class: 'vs-card-meta' }, v.state === 'ready' ? catPill(v) : null, v.author ? h('span', { text: v.author }) : null),
        snippetBox(v))));
  }

  function listTable(items) {
    var p = S.sort.split(':'), sKey = p[0], sDir = p[1];
    var idsTab = items.map(function (v) { return v.id; });
    var todos = h('input', { type: 'checkbox', class: 'vs-sel-row', 'aria-label': 'Selecionar todos desta tabela',
      onclick: function () { selectMany(idsTab, nMarcados(idsTab) < idsTab.length); } });
    marcarCaixa(todos, idsTab);
    S.selCx.push([todos, idsTab]);
    var head = h('div', { class: 'vs-row vs-row-head', role: 'row' }, h('div', { role: 'columnheader', style: { 'padding-left': '20px' } }, todos),
      COLS.map(function (c) {
        var on = sKey === c[0];
        return h('div', { role: 'columnheader', 'aria-sort': on ? (sDir === 'asc' ? 'ascending' : 'descending') : 'none',
          style: c[0] === 'fav' ? { 'justify-content': 'center' } : null },
          h('button', { type: 'button', class: on ? 'is-on' : '', onclick: function () {
            S.sort = c[0] + ':' + (on ? (sDir === 'asc' ? 'desc' : 'asc') : c[2]); savePrefs(); render(); } },
            c[1], h('span', { class: 'vs-arrow', text: on ? (sDir === 'asc' ? '↑' : '↓') : '' })));
      }));
    var tabela = h('div', { class: 'vs-table', role: 'table', 'aria-label': 'Vídeos' }, head);
    return { wrap: h('div', { class: 'vs-table-wrap' }, tabela), corpo: tabela };
  }

  function listRow(v) {
    var title = v.title || (v.state === 'processing' ? 'Processando link…' : v.state === 'queued' ? 'Na fila · ' + v.url : v.url);
    return h('div', { class: 'vs-row vs-row-item' + (snippetBox(v, true) ? ' has-snip' : '') + (S.sel[v.id] ? ' is-sel' : ''),
      role: 'row', 'data-vid': v.id, tabindex: '0', 'aria-selected': S.sel[v.id] ? 'true' : 'false', onclick: function (e) { cardClick(v.id, e); },
      onkeydown: function (e) { if (e.key === 'Enter') cardClick(v.id, e); else if (e.key === ' ') { e.preventDefault(); toggleSel(v.id, e); } } },
      h('div', { role: 'cell', style: { padding: '8px 8px 8px 20px', display: 'flex', 'align-items': 'center', gap: '10px' } },
        selBox(v, title, true), h('div', { class: 'vs-thumb-s' }, coverImg(v))),
      h('div', { role: 'cell', style: { padding: '10px 8px', display: 'flex', 'flex-direction': 'column', gap: '4px' } },
        h('div', { style: { display: 'flex', 'align-items': 'center', gap: '8px' } }, h('span', { class: 'vs-row-title', text: title }),
          v.state === 'processing' ? h('span', { class: 'vs-spin', 'aria-label': 'Processando' }) : null,
          v.state === 'queued' ? h('span', { class: 'vs-status', text: 'Na fila' }) : null,
          v.state === 'error' ? h('span', { class: 'vs-status', style: { background: 'var(--cv-danger-bg)', color: 'var(--cv-danger)' }, text: 'Erro' }) : null,
          v.is_new && v.state === 'ready' ? h('span', { class: 'vs-tag-new', style: { padding: '1px 8px' }, text: 'Novo' }) : null),
        h('div', { class: 'vs-row-sub', text: [v.author, v.duration ? fmtT(v.duration) : ''].filter(Boolean).join(' · ') }),
        snippetBox(v, true)),
      h('div', { role: 'cell' }, v.state === 'ready' ? catPill(v) : null),
      h('div', { role: 'cell', text: PLAT[v.platform] }),
      // até 2 linhas (com a lista inteira no title): todas as linhas da tabela com a mesma altura
      h('div', { role: 'cell', class: 'vs-row-tools', title: (v.tools || []).join(', '), text: (v.tools || []).join(', ') || '—' }),
      h('div', { role: 'cell' }, v.state === 'ready' ? h('span', { class: 'vs-status vs-status-' + v.status, text: STATUS[v.status] }) : null),
      h('div', { role: 'cell', style: { 'font-size': '12px', color: 'var(--cv-muted)', 'font-variant-numeric': 'tabular-nums' }, text: fmtDate(v.saved_at) }),
      h('div', { role: 'cell', style: { display: 'flex', 'justify-content': 'center' } }, v.state === 'ready' ? favBtn(v, 'vs-fav-s') : null));
  }

  // ─────────────────────────────────────────────────────────────
  //  Seleção e ações em lote
  // ─────────────────────────────────────────────────────────────
  function selIds() {
    return Object.keys(S.sel).map(Number).filter(function (id) { return videoById(id); });
  }

  function selBox(v, title, naLinha) {
    var cx = h('input', { type: 'checkbox', class: naLinha ? 'vs-sel-row' : 'vs-sel', 'aria-label': 'Selecionar ' + title,
      onclick: function (e) { e.stopPropagation(); toggleSel(v.id, e); } });
    cx.checked = !!S.sel[v.id];
    return cx;
  }

  /** Clique no card/linha: com seleção ativa (ou Cmd/Ctrl/Shift) marca; senão abre o vídeo. */
  function cardClick(id, e) {
    if (selIds().length || e.shiftKey || e.metaKey || e.ctrlKey) toggleSel(id, e);
    else openDetail(id);
  }

  function toggleSel(id, e) {
    if (e && e.shiftKey && S.lastSel != null && S.order.indexOf(S.lastSel) >= 0 && S.order.indexOf(id) >= 0) {
      var a = S.order.indexOf(S.lastSel), b = S.order.indexOf(id);
      var ligar = !S.sel[id] || !!S.sel[S.lastSel];
      S.order.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(function (x) { if (ligar) S.sel[x] = true; else delete S.sel[x]; });
    } else if (S.sel[id]) delete S.sel[id];
    else S.sel[id] = true;
    S.lastSel = id;
    aplicarSelecao();
  }

  function selectMany(ids, on) {
    ids.forEach(function (id) { if (on) S.sel[id] = true; else delete S.sel[id]; });
    aplicarSelecao();
  }

  function clearSel() { S.sel = {}; S.lastSel = null; aplicarSelecao(); }

  function rotuloCard(marcado, title) {
    return (selIds().length ? (marcado ? 'Desmarcar ' : 'Selecionar ') : 'Abrir ') + title;
  }

  /** Marcar/desmarcar muda só os cards e caixas já na tela e a barra de lote: redesenhar a
   *  biblioteca inteira a cada clique levava meio segundo (segundos numa máquina carregada). */
  function aplicarSelecao() {
    var lib = S.view === 'library' || S.view === 'favorites';
    if (!refs.body || !S.loaded || !lib) { render(); return; }
    var algum = selIds().length > 0;
    var els = refs.body.querySelectorAll('[data-vid]');
    for (var i = 0; i < els.length; i++) {
      var el = els[i], on = !!S.sel[Number(el.getAttribute('data-vid'))];
      el.classList.toggle('is-sel', on);
      if (el.getAttribute('role') === 'row') el.setAttribute('aria-selected', on ? 'true' : 'false');
      var cx = el.querySelector('input.vs-sel, input.vs-sel-row');
      if (cx) cx.checked = on;
      var card = el.querySelector('.vs-card');
      if (card) card.setAttribute('aria-label', (algum ? (on ? 'Desmarcar ' : 'Selecionar ') : 'Abrir ') + card.getAttribute('data-title'));
    }
    S.selCx.forEach(function (par) { marcarCaixa(par[0], par[1]); });
    renderBulk();
  }

  function renderBulk() {
    var bar = refs.bulk;
    if (!bar) return;
    var ids = selIds();
    var lib = S.view === 'library' || S.view === 'favorites';
    bar.hidden = !ids.length || !lib;
    if (refs.main) refs.main.classList.toggle('vs-selecting', ids.length > 0);
    clear(bar);
    if (bar.hidden) return;
    var vs = ids.map(videoById);
    var comErro = vs.filter(function (v) { return v.state === 'error'; }).length;
    var favs = vs.filter(function (v) { return v.favorite; }).length;
    var prontos = vs.filter(function (v) { return v.state === 'ready'; }).length;
    var escolha = function (rotulo, opts, fazer) {
      var sel = h('select', { class: 'vs-select vs-bulk-sel', 'aria-label': rotulo, disabled: S.bulkBusy,
        onchange: function (e) { var v = e.target.value; e.target.value = ''; if (v !== '') fazer(v); } },
        h('option', { value: '', text: rotulo }), opts.map(function (o) { return h('option', { value: String(o[0]), text: o[1] }); }));
      return sel;
    };
    var cats = S.categories.map(function (c) { return [c.id, c.name]; }).concat([['none', 'Sem categoria'], ['__new', '+ Nova categoria…']]);
    var cols = S.collections.map(function (c) { return [c.id, c.name]; });
    add(bar, h('div', { class: 'vs-bulk-inner' },
      h('strong', { class: 'vs-bulk-n', 'aria-live': 'polite', text: plural(ids.length, 'selecionado', 'selecionados') }),
      escolha('Mudar categoria', cats, async function (v) {
        if (v === '__new') {
          var nome = typeof window.showPrompt === 'function'
            ? await window.showPrompt({ title: 'Nova categoria', message: 'Os ' + ids.length + ' vídeos selecionados vão para ela.', placeholder: 'Nome da categoria', confirmText: 'Criar e mover' })
            : window.prompt('Nome da nova categoria');
          if (!nome || !String(nome).trim()) return;
          try { var c = await api('POST', '/categories', { name: String(nome).trim() }); v = c.id || (c.category && c.category.id); }
          catch (e) { toast(e.message, 'error'); return; }
        }
        runBulk(ids, 'patch', { patch: { category_id: v === 'none' ? null : Number(v) } }, 'Categoria alterada');
      }),
      escolha('Status', Object.keys(STATUS).map(function (k) { return [k, STATUS[k]]; }), function (v) {
        runBulk(ids, 'patch', { patch: { status: v } }, 'Status alterado');
      }),
      cols.length ? escolha('Pôr na coleção', cols, function (v) {
        runBulk(ids, 'add_to_collection', { collection_id: Number(v) }, 'Adicionados à coleção');
      }) : null,
      cols.length ? escolha('Tirar da coleção', cols, function (v) {
        runBulk(ids, 'remove_from_collection', { collection_id: Number(v) }, 'Tirados da coleção');
      }) : null,
      h('button', { type: 'button', class: 'vs-btn vs-btn-primary', disabled: S.bulkBusy || !prontos,
        title: 'Um arquivo .md com transcrição, resumo e metadados dos selecionados',
        onclick: function () { exportarMd(ids, 'download'); } }, 'Baixar documentação (.md)'),
      h('button', { type: 'button', class: 'vs-btn', disabled: S.bulkBusy || !prontos,
        title: 'Um .zip com um arquivo .md por vídeo, em pastas por categoria',
        onclick: function () { exportarMd(ids, 'zip'); } }, 'Baixar .zip (um por vídeo)'),
      h('button', { type: 'button', class: 'vs-btn', disabled: S.bulkBusy || !prontos,
        title: 'Copia o mesmo texto para colar no Claude',
        onclick: function () { exportarMd(ids, 'copy'); } }, 'Copiar para o Claude'),
      h('button', { type: 'button', class: 'vs-btn', disabled: S.bulkBusy, onclick: function () {
        var ligar = favs < ids.length;
        runBulk(ids, 'patch', { patch: { favorite: ligar } }, ligar ? 'Favoritados' : 'Tirados dos favoritos');
      } }, favs < ids.length ? '★ Favoritar' : '☆ Desfavoritar'),
      comErro ? h('button', { type: 'button', class: 'vs-btn', disabled: S.bulkBusy, onclick: function () {
        runBulk(ids.filter(function (id) { return videoById(id).state === 'error'; }), 'retry', {}, 'Enviados de novo para a fila');
      } }, 'Tentar de novo (' + comErro + ')') : null,
      h('button', { type: 'button', class: 'vs-btn vs-btn-danger', disabled: S.bulkBusy, onclick: async function () {
        var ok = typeof window.showConfirm === 'function'
          ? await window.showConfirm({ title: 'Excluir ' + plural(ids.length, 'vídeo', 'vídeos') + '?',
              message: 'Saem da biblioteca com transcrição, frames e o arquivo .md. Não dá para desfazer.', confirmText: 'Excluir', danger: true })
          : window.confirm('Excluir ' + ids.length + ' vídeos?');
        if (ok) runBulk(ids, 'delete', {}, 'Excluídos');
      } }, 'Excluir'),
      h('div', { class: 'vs-spacer' }),
      h('button', { type: 'button', class: 'vs-link', onclick: clearSel }, 'Limpar seleção')));
  }

  async function runBulk(ids, action, extra, feito) {
    if (!ids.length || S.bulkBusy) return;
    S.bulkBusy = true; renderBulk();
    try {
      var r = await api('POST', '/bulk', Object.assign({ ids: ids, action: action }, extra));
      var falhas = r.failed || [];
      if (action === 'delete') (r.done || []).forEach(function (id) { delete S.sel[id]; });
      var d = await api('GET', '');
      S.videos = d.videos || []; S.categories = d.categories || []; S.collections = d.collections || [];
      var msg = feito + ': ' + plural((r.done || []).length, 'vídeo', 'vídeos') + '.';
      if (falhas.length) msg += ' ' + plural(falhas.length, 'não deu', 'não deram') + ': ' + falhas[0].detail;
      toast(msg, falhas.length ? 'error' : 'success');
      schedulePoll();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      S.bulkBusy = false;
      render();
    }
  }

  // .md dos vídeos para entregar ao Claude: um arquivo só, um .zip com um .md por vídeo, ou o
  // texto do arquivo único na área de transferência (colar no chat). Só entram os prontos; o servidor diz quantos ficaram de fora.
  function pedirMd(ids, formato) {
    return fetch(API + '/export', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids: ids, format: formato || 'md' }) }).then(async function (r) {
      if (!r.ok) {
        var data = null; try { data = await r.json(); } catch (e) { data = null; }
        throw new Error((data && typeof data.detail === 'string') ? data.detail : 'Erro ' + r.status + '. Tente de novo.');
      }
      return { blob: await r.blob(), nome: (/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '') || [])[1] || 'biblioteca.md',
               ok: Number(r.headers.get('X-Exported') || 0), fora: Number(r.headers.get('X-Skipped') || 0) };
    });
  }

  function avisoExport(r, feito) {
    var msg = feito + ': ' + plural(r.ok, 'vídeo', 'vídeos') + '.';
    if (r.fora) msg += ' ' + plural(r.fora, 'ficou de fora', 'ficaram de fora') + ' (ainda sem transcrição).';
    toast(msg, 'success');
  }

  async function exportarMd(ids, modo) {
    if (!ids.length || S.bulkBusy) return;
    var pos = {}; (S.order || []).forEach(function (id, i) { pos[id] = i; });   // mesma ordem da tela
    ids = ids.slice().sort(function (a, b) { return (a in pos ? pos[a] : 1e9) - (b in pos ? pos[b] : 1e9); });
    S.bulkBusy = true; renderBulk();
    try {
      if (modo === 'copy') {
        var pedido = pedirMd(ids);
        // ClipboardItem com promessa mantém o gesto do clique vivo enquanto o servidor responde (Safari exige)
        if (window.ClipboardItem && navigator.clipboard && navigator.clipboard.write) {
          await navigator.clipboard.write([new ClipboardItem({ 'text/plain': pedido.then(function (r) { return r.blob; }) })]);
        } else {
          await navigator.clipboard.writeText(await (await pedido).blob.text());
        }
        avisoExport(await pedido, 'Copiado — cole no Claude');
      } else {
        var r = await pedirMd(ids, modo === 'zip' ? 'zip' : 'md');
        var url = URL.createObjectURL(r.blob);
        var a = h('a', { href: url, download: r.nome, hidden: true });
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 10000);
        avisoExport(r, 'Baixado ' + r.nome);
      }
    } catch (e) {
      toast(e.message || 'Não deu para copiar.', 'error');
    } finally {
      S.bulkBusy = false;
      renderBulk();
    }
  }

  async function patchVideo(id, patch) {
    var v = videoById(id);
    var antes = v ? Object.assign({}, v) : null;
    if (v) Object.assign(v, patch);
    if (S.detail && S.detail.id === id) Object.assign(S.detail, patch);
    render(); renderDetail();
    try {
      await api('PATCH', '/' + id, patch);
      if (S.detail && S.detail.id === id && Object.keys(patch).some(function (k) { return k !== 'is_new'; })) refreshDetailMd(id);
    } catch (e) {
      if (v && antes) Object.assign(v, antes);
      toast(e.message, 'error');
      render(); renderDetail();
    }
  }

  // ── Coleções ─────────────────────────────────────────────────
  function renderCollections() {
    var inp = h('input', { class: 'vs-input', placeholder: 'Nome da nova coleção', 'aria-label': 'Nome da nova coleção', style: { flex: '1', 'min-width': '200px' } });
    var criar = async function () {
      var n = inp.value.trim();
      if (!n) { inp.focus(); return; }
      try { var c = await api('POST', '/collections', { name: n }); S.collections.push(c); render(); toast('Coleção criada.', 'success'); }
      catch (e) { toast(e.message, 'error'); }
    };
    inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') criar(); });
    var favIds = S.videos.filter(function (v) { return v.favorite; }).map(function (v) { return v.id; });
    var cards = [{ id: 'fav', name: 'Favoritos', video_ids: favIds }].concat(S.collections).map(function (c) {
      var vs = c.video_ids.map(videoById).filter(Boolean);
      var prev = vs.slice(0, 3).map(function (v) { return v.title; }).filter(Boolean).join(' · ') || 'Vazia. Adicione vídeos pela página de qualquer vídeo.';
      var mos = h('div', { class: 'vs-col-mosaic', 'aria-hidden': 'true' }, [0, 1, 2].map(function (i) { return h('div', null, vs[i] ? coverImg(vs[i]) : null); }));
      var abrir = function () { if (c.id === 'fav') setView('favorites'); else { S.view = 'library'; S.f = emptyFilters(); S.f.collection = c.id; render(); } };
      var card = h('div', { class: 'vs-col-card', role: 'button', tabindex: '0', onclick: abrir, onkeydown: function (e) { if (e.key === 'Enter') abrir(); } },
        mos, h('div', { class: 'vs-col-row' }, h('div', { class: 'vs-col-name', text: c.name }), h('div', { class: 'vs-small', text: plural(vs.length, 'vídeo', 'vídeos') })),
        h('div', { class: 'vs-col-prev', text: prev }));
      if (c.id !== 'fav') {
        add(card, h('div', { style: { display: 'flex', gap: '6px' } },
          h('button', { type: 'button', class: 'vs-btn vs-btn-ghost', onclick: function (e) { e.stopPropagation(); renameCollection(c); } }, 'Renomear'),
          h('button', { type: 'button', class: 'vs-btn vs-btn-ghost vs-btn-danger', onclick: function (e) { e.stopPropagation(); deleteCollection(c); } }, 'Excluir')));
      }
      return card;
    });
    add(refs.body, h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '28px' } },
      h('p', { class: 'vs-lead', text: 'Agrupe vídeos por projeto ou objetivo. Um vídeo pode estar em várias coleções.' }),
      h('div', { class: 'vs-inline-form' }, inp, h('button', { type: 'button', class: 'vs-btn vs-btn-dark', style: { height: '44px' }, onclick: criar }, 'Criar')),
      h('div', { class: 'vs-cols' }, cards)));
  }

  async function renameCollection(c) {
    var n = typeof window.showPrompt === 'function'
      ? await window.showPrompt({ title: 'Renomear coleção', initialValue: c.name, confirmText: 'Salvar' })
      : window.prompt('Novo nome', c.name);
    if (!n || !n.trim() || n.trim() === c.name) return;
    try { await api('PATCH', '/collections/' + c.id, { name: n.trim() }); c.name = n.trim(); render(); }
    catch (e) { toast(e.message, 'error'); }
  }

  async function deleteCollection(c) {
    var ok = typeof window.showConfirm === 'function'
      ? await window.showConfirm({ title: 'Excluir coleção?', message: '“' + c.name + '” sai da lista. Os vídeos continuam na biblioteca.', confirmText: 'Excluir', danger: true })
      : window.confirm('Excluir a coleção?');
    if (!ok) return;
    try {
      await api('DELETE', '/collections/' + c.id);
      S.collections = S.collections.filter(function (x) { return x.id !== c.id; });
      S.videos.forEach(function (v) { v.collections = (v.collections || []).filter(function (x) { return x !== c.id; }); });
      render();
    } catch (e) { toast(e.message, 'error'); }
  }

  // ── Categorias ───────────────────────────────────────────────
  function renderCategories() {
    var admin = isAdmin();
    var catCount = function (id) { return S.videos.filter(function (v) { return v.category_id === id; }).length; };
    var wrap = h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '32px', 'max-width': '980px' } },
      h('p', { class: 'vs-lead', text: 'A IA lê cada descrição para decidir onde um vídeo novo entra. Escreva como se orientasse um assistente: o que entra e o que não entra.' }));
    if (admin) {
      var nome = h('input', { class: 'vs-input', placeholder: 'Nome, ex.: Edição de vídeo', 'aria-label': 'Nome da nova categoria' });
      var desc = h('textarea', { class: 'vs-textarea', rows: '3', 'aria-label': 'Descrição da nova categoria',
        placeholder: 'Explique o que entra aqui, ex.: tutoriais de CapCut, Premiere ou DaVinci; truques de edição, transições, correção de cor.' });
      var sw = h('div', { style: { display: 'flex', gap: '8px', 'flex-wrap': 'wrap' }, role: 'group', 'aria-label': 'Cor' }, HUES.map(function (hh) {
        return h('button', { type: 'button', class: 'vs-swatch', style: { background: hueColor(hh) }, 'aria-label': 'Cor ' + hh,
          'aria-pressed': S.newCatHue === hh ? 'true' : 'false', onclick: function () { S.newCatHue = hh;
            sw.querySelectorAll('.vs-swatch').forEach(function (b, i) { b.setAttribute('aria-pressed', HUES[i] === hh ? 'true' : 'false'); }); } });
      }));
      var criar = async function () {
        if (!nome.value.trim()) { nome.focus(); return; }
        try {
          var c = await api('POST', '/categories', { name: nome.value.trim(), description: desc.value.trim(), hue: S.newCatHue });
          S.categories.push(c); render(); toast('Categoria criada.', 'success');
        } catch (e) { toast(e.message, 'error'); }
      };
      add(wrap, h('div', { class: 'vs-box' }, h('div', { class: 'vs-eyebrow', text: 'Nova categoria' }), nome, desc,
        h('div', { style: { display: 'flex', 'flex-wrap': 'wrap', 'align-items': 'center', gap: '10px' } },
          h('span', { style: { 'font-size': '14px', color: 'var(--cv-muted)' }, text: 'Cor' }), sw, h('div', { class: 'vs-spacer' }),
          h('button', { type: 'button', class: 'vs-btn vs-btn-primary vs-btn-lg', onclick: criar }, 'Adicionar categoria'))));
    }
    var lista = h('div', { style: { display: 'flex', 'flex-direction': 'column', 'border-top': '1px solid var(--cv-line)' } });
    if (!S.categories.length) add(lista, h('div', { class: 'vs-empty-p', style: { padding: '22px 0' }, text: 'Nenhuma categoria. A IA cria uma quando um vídeo não se encaixa em nada.' }));
    S.categories.forEach(function (c) {
      var salvar = async function (campo, valor) {
        var body = {}; body[campo] = valor;
        try { var nc = await api('PATCH', '/categories/' + c.id, body); Object.assign(c, nc); renderTabs(); }
        catch (e) { toast(e.message, 'error'); render(); }
      };
      var nomeEl = admin
        ? h('input', { class: 'vs-cat-name', value: c.name, 'aria-label': 'Nome da categoria', onchange: function (e) { if (e.target.value.trim() && e.target.value.trim() !== c.name) salvar('name', e.target.value.trim()); else e.target.value = c.name; } })
        : h('div', { class: 'vs-cat-name', text: c.name });
      var descEl = admin
        ? h('textarea', { class: 'vs-cat-desc', rows: '2', value: c.description, 'aria-label': 'Descrição de ' + c.name, onchange: function (e) { salvar('description', e.target.value); } })
        : h('div', { class: 'vs-cat-desc', text: c.description || '(sem descrição)' });
      add(lista, h('div', { class: 'vs-cat-row' },
        h('div', { style: { flex: '1 1 200px', display: 'flex', 'flex-direction': 'column', gap: '8px' } },
          h('div', { style: { display: 'flex', 'align-items': 'center', gap: '10px' } },
            h('span', { style: { width: '12px', height: '12px', 'border-radius': '50%', background: hueColor(c.hue), 'flex-shrink': '0' } }), nomeEl),
          h('div', { class: 'vs-small' }, plural(catCount(c.id), 'vídeo', 'vídeos'), c.created_by === 'ai' ? [' · ', h('span', { class: 'vs-ai-badge', text: 'criada pela IA' })] : null)),
        descEl,
        h('div', { style: { display: 'flex', gap: '8px', 'align-items': 'flex-start' } },
          h('button', { type: 'button', class: 'vs-btn', onclick: function () { S.view = 'library'; S.f = emptyFilters(); S.f.categories = [c.id]; render(); } }, 'Ver vídeos'),
          admin ? h('button', { type: 'button', class: 'vs-btn vs-btn-ghost vs-btn-danger', onclick: function () { deleteCategory(c); } }, 'Excluir') : null)));
    });
    add(wrap, lista);
    add(refs.body, wrap);
  }

  async function deleteCategory(c) {
    try {
      var out = await api('DELETE', '/categories/' + c.id);
      S.categories = S.categories.filter(function (x) { return x.id !== c.id; });
      S.videos.forEach(function (v) { if (v.category_id === c.id) v.category_id = null; });
      render();
      showUndo('“' + c.name + '” excluída', async function () {
        try {
          var nc = await api('POST', '/categories/restore', { category: out.category, video_ids: out.video_ids });
          S.categories.push(nc);
          S.categories.sort(function (a, b) { return a.id - b.id; });
          S.videos.forEach(function (v) { if (out.video_ids.indexOf(v.id) >= 0 && v.category_id == null) v.category_id = nc.id; });
          render();
        } catch (e) { toast(e.message, 'error'); }
      });
    } catch (e) { toast(e.message, 'error'); }
  }

  function showUndo(msg, undo) {
    hideUndo();
    var el = h('div', { class: 'vs-toast cv', role: 'status', 'aria-live': 'polite' }, h('span', { text: msg }),
      h('button', { type: 'button', onclick: function () { hideUndo(); undo(); } }, 'Desfazer'));
    document.body.appendChild(el);
    S.undo = el;
    undoT = setTimeout(hideUndo, 10000);
  }
  function hideUndo() {
    clearTimeout(undoT);
    if (S.undo && S.undo.parentNode) S.undo.parentNode.removeChild(S.undo);
    S.undo = null;
  }

  // ── Configurações (admin) ────────────────────────────────────
  async function renderSettings() {
    if (!isAdmin()) { add(refs.body, h('div', { class: 'vs-empty-p', text: 'Só o administrador muda as configurações.' })); return; }
    var box = h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '24px', 'max-width': '880px' } },
      h('p', { class: 'vs-lead', text: 'A transcrição e a análise usam as chaves das Configurações de IA. Aqui você ajusta as instruções da análise e onde cada vídeo é salvo como arquivo Markdown.' }));
    add(refs.body, box);
    var info = S.settingsInfo;
    if (!info) {
      add(box, h('div', { class: 'vs-count', text: 'Carregando…' }));
      try { S.settingsInfo = await api('GET', '/settings'); } catch (e) { toast(e.message, 'error'); return; }
      if (S.view === 'settings') render();
      return;
    }
    var st = info.settings, ai = info.ai || {};
    var aiLine = function (b, nome) {
      var x = ai[b] || {};
      var ok = !!x.ok;
      return h('div', { class: 'vs-ai-line', style: { color: ok ? 'var(--cv-ok)' : 'var(--cv-danger)' } },
        h('span', { class: 'vs-ai-dot', style: { background: ok ? 'var(--cv-ok)' : 'var(--cv-danger)' } }),
        nome + ': ' + (ok ? (x.provider_label || x.provider || '') + (x.model ? ' · ' + x.model : '') : 'não configurada'));
    };
    var lang = h('input', { class: 'vs-input', value: st.language || 'auto', spellcheck: 'false' });
    var prompt = h('textarea', { class: 'vs-textarea', rows: '4', value: st.prompt || '' });
    var spath = h('input', { class: 'vs-input', value: st.storage_path || '', placeholder: info.storage_root, spellcheck: 'false' });
    var pattern = h('input', { class: 'vs-input', value: st.file_pattern || '', placeholder: '{category}/{date}-{slug}.md', spellcheck: 'false' });
    var saved = h('span', { role: 'status', 'aria-live': 'polite', style: { 'font-size': '14px', color: 'var(--cv-muted)' }, text: '' });
    var tree = h('div', { class: 'vs-tree' }, fileTree(info.storage_root, info.files).map(function (n) {
      return h('div', { class: n.kind === 'root' ? 'is-root' : n.kind === 'dir' ? 'is-dir' : '', text: n.text });
    }));
    var salvar = async function (e) {
      var b = e.currentTarget; b.disabled = true; saved.textContent = 'Salvando…';
      try {
        var out = await api('PUT', '/settings', { language: lang.value, prompt: prompt.value, storage_path: spath.value, file_pattern: pattern.value });
        S.settings = out.settings; S.settingsInfo = null;
        var n = new Date();
        toast(out.rewritten ? 'Configurações salvas. ' + plural(out.rewritten, 'arquivo regravado', 'arquivos regravados') + '.' : 'Configurações salvas.', 'success');
        render();
        saved.textContent = 'Salvo às ' + n.getHours() + ':' + String(n.getMinutes()).padStart(2, '0');
      } catch (err) { saved.textContent = ''; toast(err.message, 'error'); }
      b.disabled = false;
    };
    var field = function (label, input, hint) { return h('label', { class: 'vs-field' }, label, input, hint ? h('span', { class: 'vs-hint', text: hint }) : null); };
    add(box, h('section', { class: 'vs-section' },
      h('div', { class: 'vs-step' }, 'Etapa 1 · Transcrição'), h('h2', { text: 'Whisper' }),
      h('p', { text: 'Transforma o áudio de cada vídeo em uma transcrição com tempos. Provedor, modelo e chave ficam em Configurações e Integrações → IA.' }),
      aiLine('transcribe', 'Transcrição'),
      h('div', { class: 'vs-grid2' }, field('Idioma', lang, 'auto, pt, en, es…'))));
    add(box, h('section', { class: 'vs-section' },
      h('div', { class: 'vs-step' }, 'Etapa 2 · Análise'), h('h2', { text: (ai.text && ai.text.provider_label) || 'IA de texto' }),
      h('p', { text: 'Lê a transcrição e os frames-chave, escreve o resumo, lê o texto na tela, extrai ferramentas e links e escolhe a categoria com base nas descrições das suas categorias.' }),
      aiLine('text', 'Análise'),
      field('Instruções extras', prompt, 'Enviadas em toda análise. As descrições da página Categorias vão junto automaticamente.'),
      h('div', null, h('a', { class: 'vs-btn', href: '/admin/ia' }, 'Abrir Configurações e Integrações'))));
    add(box, h('section', { class: 'vs-section' },
      h('div', { class: 'vs-step' }, 'Etapa 3 · Armazenamento'), h('h2', { text: 'Arquivos Markdown' }),
      h('p', { text: 'Cada vídeo é salvo como um arquivo .md com metadados no topo, para que qualquer IA leia a biblioteca inteira como texto.' }),
      h('div', { class: 'vs-grid2' },
        field('Pasta da biblioteca', spath, 'Pasta no servidor. Em branco: ' + info.storage_root),
        field('Padrão do nome do arquivo', pattern, 'Use {category}, {date}, {slug}, {platform}, {id}.')),
      h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '8px' } },
        h('div', { style: { display: 'flex', 'justify-content': 'space-between', gap: '12px' } },
          h('span', { class: 'vs-field', text: 'Arquivos na biblioteca' }), h('span', { class: 'vs-small', text: plural(info.files.length, 'arquivo', 'arquivos') })),
        tree),
      h('div', { style: { display: 'flex', 'flex-wrap': 'wrap', gap: '10px', 'align-items': 'center', 'padding-top': '16px', 'border-top': '1px solid var(--cv-line)' } },
        h('a', { class: 'vs-btn vs-btn-primary', href: API + '/library.md', download: 'library.md' }, 'Baixar library.md'),
        h('span', { style: { 'font-size': '14px', color: 'var(--cv-muted)' }, text: 'Um arquivo com todos os vídeos, para colar em qualquer chat de IA.' }))));
    add(box, h('div', { style: { display: 'flex', 'align-items': 'center', gap: '12px', 'flex-wrap': 'wrap' } },
      h('button', { type: 'button', class: 'vs-btn vs-btn-dark', style: { height: '48px', padding: '0 24px', 'font-size': '16px' }, onclick: salvar }, 'Salvar configurações'), saved));
  }

  // ─────────────────────────────────────────────────────────────
  //  Painel do vídeo
  // ─────────────────────────────────────────────────────────────
  var overlay = null, lastFocus = null;

  async function openDetail(id, silent) {
    var v = videoById(id);
    if (!v) return;
    if (!silent) lastFocus = document.activeElement;
    S.openId = id;
    if (!silent) S.tab = 'transcript';
    S.detail = Object.assign({ loading: true }, v);
    renderDetail();
    if (v.is_new && v.state === 'ready') patchVideo(id, { is_new: false });
    try {
      var d = await api('GET', '/' + id);
      if (S.openId !== id) return;
      S.detail = d;
    } catch (e) {
      if (S.openId !== id) return;
      S.detail = Object.assign({}, v, { loadError: e.message });
    }
    renderDetail();
  }

  async function refreshDetailMd(id) {
    try { var d = await api('GET', '/' + id); if (S.detail && S.detail.id === id) { S.detail.markdown = d.markdown; S.detail.md_rel = d.md_rel; S.detail.md_path = d.md_path; if (S.tab === 'md') renderDetail(); } }
    catch (e) { /* mantém o anterior */ }
  }

  function closeDetail() {
    S.openId = null; S.detail = null;
    if (overlay && overlay.parentNode) overlay.parentNode.removeChild(overlay);
    overlay = null;
    document.body.style.overflow = '';
    if (lastFocus && lastFocus.focus) { try { lastFocus.focus(); } catch (e) { /* elemento sumiu */ } }
  }

  function renderDetail() {
    if (S.openId == null || !S.detail) return;
    var d = S.detail;
    var scroll = overlay ? overlay.querySelector('.vs-drawer').scrollTop : 0;
    if (overlay && overlay.parentNode) overlay.parentNode.removeChild(overlay);
    var meta = [PLAT[d.platform].toUpperCase(), d.author, 'SALVO ' + fmtDate(d.saved_at).toUpperCase()].filter(Boolean).join(' · ');
    var body = h('div', { class: 'vs-drawer-body' });
    var drawer = h('div', { class: 'vs-drawer', role: 'dialog', 'aria-modal': 'true', 'aria-label': d.title || 'Vídeo' },
      h('div', { class: 'vs-drawer-bar' }, h('div', { class: 'vs-small', text: meta }),
        h('div', { class: 'vs-drawer-acts' },
          d.state === 'ready' && !d.loading ? [copiarMdBtn(d, 'Copiar para o Claude'),
            h('a', { class: 'vs-btn vs-btn-primary', href: API + '/' + d.id + '/markdown', title: 'Arquivo .md com transcrição, resumo e metadados' }, 'Baixar .md')] : null,
          h('button', { type: 'button', class: 'vs-btn', onclick: closeDetail }, 'Fechar'))), body);
    overlay = h('div', { class: 'vs-overlay cv' }, h('div', { class: 'vs-overlay-scrim', onclick: closeDetail }), drawer);
    document.body.appendChild(overlay);
    document.body.style.overflow = 'hidden';

    if (d.state === 'queued') {
      add(body, h('div', { class: 'vs-alert vs-alert-warn' }, 'Este vídeo está na fila. Até 3 são processados ao mesmo tempo; o painel atualiza sozinho quando ele começar.'));
      add(body, h('a', { href: d.url, target: '_blank', rel: 'noopener noreferrer', text: d.url }));
      add(body, h('div', { style: { display: 'flex', gap: '10px', 'flex-wrap': 'wrap' } },
        h('button', { type: 'button', class: 'vs-btn vs-btn-ghost vs-btn-danger', onclick: function () { deleteVideo(d); } }, 'Tirar da fila')));
      drawer.scrollTop = scroll; focusDrawer(drawer); return;
    }
    if (d.state === 'processing') {
      add(body, h('div', { class: 'vs-alert vs-alert-warn' }, h('span', { class: 'vs-spin' }), 'Este vídeo ainda está sendo processado. O painel atualiza sozinho quando terminar.'));
      add(body, h('a', { href: d.url, target: '_blank', rel: 'noopener noreferrer', text: d.url }));
      drawer.scrollTop = scroll; focusDrawer(drawer); return;
    }
    if (d.state === 'error') {
      add(body, h('div', { class: 'vs-alert vs-alert-err', role: 'alert' }, 'Não deu para processar este vídeo: ' + (d.error || 'erro desconhecido') + '.'));
      add(body, h('div', { style: { display: 'flex', gap: '10px', 'flex-wrap': 'wrap' } },
        h('button', { type: 'button', class: 'vs-btn vs-btn-primary', onclick: function () { retryVideo(d.id); } }, 'Tentar de novo'),
        h('a', { class: 'vs-btn', href: d.url, target: '_blank', rel: 'noopener noreferrer' }, 'Abrir link ↗'),
        h('button', { type: 'button', class: 'vs-btn vs-btn-ghost vs-btn-danger', onclick: function () { deleteVideo(d); } }, 'Excluir')));
      drawer.scrollTop = scroll; focusDrawer(drawer); return;
    }
    if (d.loadError) add(body, h('div', { class: 'vs-alert vs-alert-err', role: 'alert', text: d.loadError }));

    var media = h('div', { class: 'vs-d-media' });
    if (d.has_video) {
      add(media, h('video', { src: API + '/' + d.id + '/video', controls: true, preload: 'metadata', playsinline: true,
        poster: d.has_cover ? API + '/' + d.id + '/frames/frame-01.jpg' : null }));
    } else {
      add(media, h('div', { class: 'vs-cover' }, coverImg(d)));
    }
    add(media, h('a', { href: d.url, target: '_blank', rel: 'noopener noreferrer', style: { 'font-size': '14px', 'font-weight': '600', color: 'var(--cv-blue)' } }, 'Abrir no ' + PLAT[d.platform] + ' ↗'));

    var catSel = h('select', { class: 'vs-select', style: { height: '40px' }, 'aria-label': 'Categoria',
      onchange: function (e) { patchVideo(d.id, { category_id: e.target.value === '' ? null : Number(e.target.value) }); } },
      h('option', { value: '', text: 'Sem categoria' }), S.categories.map(function (c) { return h('option', { value: String(c.id), text: c.name }); }));
    catSel.value = d.category_id == null ? '' : String(d.category_id);
    var stBar = h('div', { class: 'vs-statusbar', role: 'group', 'aria-label': 'Status' }, Object.keys(STATUS).map(function (k) {
      return h('button', { type: 'button', class: 'st-' + k, 'aria-pressed': d.status === k ? 'true' : 'false', onclick: function () { patchVideo(d.id, { status: k }); } }, STATUS[k]);
    }));
    var colChips = h('div', { class: 'vs-chips' },
      h('button', { type: 'button', class: 'vs-chip is-fav', 'aria-pressed': d.favorite ? 'true' : 'false', onclick: function () { patchVideo(d.id, { favorite: !d.favorite }); } }, d.favorite ? '★ Favorito' : '☆ Favorito'),
      S.collections.map(function (c) {
        var on = c.video_ids.indexOf(d.id) >= 0;
        return h('button', { type: 'button', class: 'vs-chip', 'aria-pressed': on ? 'true' : 'false', onclick: function () { toggleCollection(c, d.id, !on); } }, (on ? '✓ ' : '+ ') + c.name);
      }));
    var info = h('div', { class: 'vs-d-info' }, h('h2', { class: 'vs-d-title', text: d.title || 'Sem título' }));
    if (d.analysis_error) {
      add(info, h('div', { class: 'vs-alert vs-alert-warn', role: 'status' }, 'A análise pela IA não rodou: ' + d.analysis_error,
        h('button', { type: 'button', class: 'vs-btn', onclick: function () { reanalyze(d.id); } }, 'Analisar de novo')));
    }
    if (d.summary) add(info, h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '6px' } },
      h('div', { class: 'vs-step' }, 'Resumo da IA'), h('p', { class: 'vs-d-sum', text: d.summary })));
    add(info, h('div', { class: 'vs-grid2', style: { 'grid-template-columns': 'repeat(auto-fit,minmax(180px,1fr))' } },
      h('label', { class: 'vs-d-label' }, 'Categoria', catSel), h('div', { class: 'vs-d-label' }, 'Status', stBar)));
    add(info, h('div', { class: 'vs-d-label' }, 'Coleções', colChips));
    if ((d.tags || []).length) add(info, h('div', { class: 'vs-d-label' }, 'Tags da IA', h('div', { class: 'vs-chips' }, d.tags.map(function (t) {
      return h('button', { type: 'button', class: 'vs-tagchip', onclick: function () { closeDetail(); S.view = 'library'; S.f = emptyFilters(); S.f.tags = [t]; render(); } }, '#' + t);
    }))));
    add(body, h('div', { class: 'vs-d-top' }, media, info));

    // abas
    var tabs = [['transcript', 'Transcrição'], ['frames', 'Frames-chave'], ['ocr', 'Texto na tela'], ['links', 'Links e ferramentas'], ['md', 'Arquivo Markdown']];
    var tabBar = h('div', { class: 'vs-d-tabs', role: 'tablist' }, tabs.map(function (t) {
      return h('button', { type: 'button', role: 'tab', 'aria-selected': S.tab === t[0] ? 'true' : 'false', onclick: function () { S.tab = t[0]; renderDetail(); } }, t[1]);
    }));
    var pane = h('div', { role: 'tabpanel' });
    if (d.loading) add(pane, h('div', { class: 'vs-count', text: 'Carregando…' }));
    else if (S.tab === 'transcript') {
      var vid = media.querySelector('video');
      add(pane, (d.transcript || []).length ? h('div', { style: { 'max-width': '720px' } }, d.transcript.map(function (l) {
        return h('div', { class: 'vs-tline' }, h('button', { type: 'button', class: 'vs-tline-t', title: 'Tocar deste ponto',
          onclick: function () { if (vid) { vid.currentTime = l.start; vid.play(); } } }, fmtT(l.start)), h('span', { class: 'vs-tline-x', text: l.text }));
      })) : h('div', { class: 'vs-empty-p', text: 'Sem fala neste vídeo.' }));
    } else if (S.tab === 'frames') {
      add(pane, (d.frames || []).length ? h('div', { class: 'vs-frames' }, d.frames.map(function (f) {
        return h('div', null, h('div', { class: 'vs-frame-img' }, h('img', { src: API + '/' + d.id + '/frames/' + f.file, alt: f.caption || ('Frame em ' + fmtT(f.t)), loading: 'lazy' }),
          h('span', { text: fmtT(f.t) })), h('div', { class: 'vs-frame-cap', text: f.caption || '' }));
      })) : h('div', { class: 'vs-empty-p', text: 'Nenhum frame capturado.' }));
    } else if (S.tab === 'ocr') {
      add(pane, (d.ocr || []).length ? h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '10px', 'max-width': '720px' } },
        d.ocr.map(function (o) { return h('div', { class: 'vs-ocr', text: o }); })) : h('div', { class: 'vs-empty-p', text: 'Nenhum texto lido na tela.' }));
    } else if (S.tab === 'links') {
      add(pane, h('div', { style: { display: 'flex', 'flex-wrap': 'wrap', gap: '36px' } },
        h('div', { style: { flex: '1 1 260px', display: 'flex', 'flex-direction': 'column', gap: '10px' } }, h('div', { class: 'vs-eyebrow', text: 'Ferramentas citadas' }),
          h('div', { class: 'vs-chips' }, (d.tools || []).length ? d.tools.map(function (t) {
            return h('button', { type: 'button', class: 'vs-btn', onclick: function () { closeDetail(); S.view = 'library'; S.f = emptyFilters(); S.f.tools = [t]; render(); } }, t);
          }) : h('span', { class: 'vs-empty-p', text: 'Nenhuma.' }))),
        h('div', { style: { flex: '1 1 260px', display: 'flex', 'flex-direction': 'column', gap: '10px' } }, h('div', { class: 'vs-eyebrow', text: 'Links' }),
          (d.links || []).length ? d.links.map(function (u) {
            var href = /^https?:\/\//i.test(u) ? u : 'https://' + u;
            return h('a', { href: href, target: '_blank', rel: 'noopener noreferrer', style: { 'font-size': '16px', padding: '10px 0', 'border-bottom': '1px solid var(--cv-hover)', color: 'var(--cv-blue)' }, text: u });
          }) : h('span', { class: 'vs-empty-p', text: 'Nenhum link citado.' }))));
    } else if (S.tab === 'md') {
      var copyBtn = copiarMdBtn(d, 'Copiar');
      add(pane, h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '12px' } },
        h('div', { style: { display: 'flex', 'flex-wrap': 'wrap', 'align-items': 'center', gap: '10px' } },
          h('span', { class: 'vs-md-path', text: d.md_path || d.md_rel || '' }), h('div', { class: 'vs-spacer' }), copyBtn,
          h('a', { class: 'vs-btn vs-btn-primary', href: API + '/' + d.id + '/markdown' }, 'Baixar .md')),
        h('pre', { class: 'vs-pre', text: d.markdown || '' })));
    }
    add(body, h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '20px' } }, tabBar, pane));
    add(body, h('div', { style: { display: 'flex', gap: '10px', 'flex-wrap': 'wrap', 'border-top': '1px solid var(--cv-line)', 'padding-top': '20px' } },
      h('button', { type: 'button', class: 'vs-btn', onclick: function () { reanalyze(d.id); } }, 'Analisar de novo com a IA'),
      h('button', { type: 'button', class: 'vs-btn vs-btn-ghost vs-btn-danger', onclick: function () { deleteVideo(d); } }, 'Excluir vídeo')));
    drawer.scrollTop = scroll;
    focusDrawer(drawer);
  }

  function copiarMdBtn(d, rotulo) {
    var b = h('button', { type: 'button', class: 'vs-btn', title: 'Copia o .md deste vídeo para colar no Claude', onclick: function () {
      if (!navigator.clipboard) { toast('Este navegador não deixa copiar. Use Baixar .md.', 'error'); return; }
      navigator.clipboard.writeText(d.markdown || '').then(function () {
        b.textContent = 'Copiado ✓'; setTimeout(function () { b.textContent = rotulo; }, 1500);
      }, function () { toast('Não deu para copiar. Use Baixar .md.', 'error'); });
    } }, rotulo);
    return b;
  }

  function focusDrawer(drawer) {
    if (!drawer.contains(document.activeElement)) { var b = drawer.querySelector('.vs-drawer-bar button:last-child'); if (b) b.focus({ preventScroll: true }); }
  }

  async function toggleCollection(c, vid, on) {
    try {
      await api(on ? 'PUT' : 'DELETE', '/collections/' + c.id + '/videos/' + vid);
      if (on) c.video_ids.push(vid); else c.video_ids = c.video_ids.filter(function (x) { return x !== vid; });
      renderDetail(); render(); refreshDetailMd(vid);
    } catch (e) { toast(e.message, 'error'); }
  }

  async function deleteVideo(d) {
    var ok = typeof window.showConfirm === 'function'
      ? await window.showConfirm({ title: 'Excluir vídeo?', message: '“' + (d.title || d.url) + '” sai da biblioteca, com transcrição, frames e o arquivo .md. Não dá para desfazer.', confirmText: 'Excluir', danger: true })
      : window.confirm('Excluir o vídeo?');
    if (!ok) return;
    try {
      await api('DELETE', '/' + d.id);
      S.videos = S.videos.filter(function (v) { return v.id !== d.id; });
      S.collections.forEach(function (c) { c.video_ids = c.video_ids.filter(function (x) { return x !== d.id; }); });
      closeDetail(); render(); toast('Vídeo excluído.', 'success');
    } catch (e) { toast(e.message, 'error'); }
  }

  async function retryVideo(id) {
    try {
      var r = await api('POST', '/' + id + '/retry');
      var v = videoById(id); if (v) { v.state = r.queued ? 'queued' : 'processing'; v.error = null; }
      closeDetail(); render(); schedulePoll();
      lastFocus = document.activeElement;
      startTracking(id, (v || {}).url || '');
    } catch (e) { toast(e.message, 'error'); }
  }

  async function reanalyze(id) {
    try {
      var r = await api('POST', '/' + id + '/reanalyze');
      toast('Analisando de novo…');
      var poll = async function () {
        try {
          var j = await api('GET', '/jobs/' + r.job_id);
          if (j.status === 'running') { setTimeout(poll, JOB_POLL_MS * 2); return; }
          if (j.status === 'done' && !(j.result || {}).analysis_error) toast('Análise atualizada.', 'success');
          else toast((j.result || {}).analysis_error || j.error || 'A análise não terminou.', 'error');
        } catch (e) { toast(e.message, 'error'); }
        var d = await api('GET', ''); S.videos = d.videos || []; S.categories = d.categories || []; render();
        if (S.openId === id) openDetail(id, true);
      };
      setTimeout(poll, JOB_POLL_MS);
    } catch (e) { toast(e.message, 'error'); }
  }

  // ─────────────────────────────────────────────────────────────
  //  Adicionar vídeos (um ou vários links)
  // ─────────────────────────────────────────────────────────────
  var addEl = null;
  var BATCH_MAX = 50;      // links por pedido (o servidor aceita até 50 por POST)
  var ENVIO_MAX = 200;     // links por colagem: o tamanho da fila do servidor (_VS_MAX_QUEUE)
  var SINGLE_POLL_MS = 1500;
  var BATCH_POLL_MS = 2500;

  function addBusy() {
    var a = S.add;
    if (!a || a.mode !== 'single') return false;
    var v = a.video || videoById(a.videoId);
    return !!(v && (v.state === 'queued' || v.state === 'processing'));
  }

  function openAdd() {
    lastFocus = document.activeElement;
    S.add = { mode: 'input', text: '', col: '', newCol: '', error: null, dup: null, sending: false };
    renderAdd();
  }

  function closeAdd() {
    clearTimeout(jobT);
    S.add = null;
    if (addEl && addEl.parentNode) addEl.parentNode.removeChild(addEl);
    addEl = null;
    if (lastFocus && lastFocus.focus) { try { lastFocus.focus(); } catch (e) { /* sumiu */ } }
  }

  async function reloadList() {
    var d = await api('GET', '');
    S.videos = d.videos || []; S.categories = d.categories || []; S.collections = d.collections || [];
    render();
  }

  function startTracking(videoId, url) {
    S.add = { mode: 'single', url: url, videoId: videoId, video: null, job: null, added: null, error: null };
    renderAdd();
    pollSingle();
  }

  async function submitAdd() {
    var a = S.add;
    if (!a || a.mode !== 'input' || a.sending) return;
    var p = parseLinks(a.text);
    // Todos os links colados (até o tamanho da fila), em pacotes de BATCH_MAX, um depois do
    // outro: antes só os primeiros 50 iam e o resto ficava "envie de novo".
    var enviar = p.valid.slice(0, ENVIO_MAX);
    if (!enviar.length) return;
    var base = {};
    if (a.col === '__new') { if (a.newCol.trim()) base.new_collection = a.newCol.trim(); }
    else if (a.col) base.collection_id = Number(a.col);
    var semColecao = !base.collection_id && !base.new_collection;
    a.error = null; a.dup = null; a.sending = true; a.progresso = null; renderAdd();
    try {
      var res = [];
      var r = {};
      for (var i = 0; i < enviar.length; i += BATCH_MAX) {
        var body = { urls: enviar.slice(i, i + BATCH_MAX).map(function (x) { return x.url; }) };
        // coleção nova: criada no 1º pacote; os outros entram nela pelo id
        if (r.collection_id) body.collection_id = r.collection_id;
        else if (base.collection_id) body.collection_id = base.collection_id;
        else if (base.new_collection) body.new_collection = base.new_collection;
        if (enviar.length > BATCH_MAX) {
          a.progresso = 'Enviando ' + Math.min(i + BATCH_MAX, enviar.length) + ' de ' + enviar.length + '…';
          renderAdd();
        }
        try {
          r = await api('POST', '/batch', body);
        } catch (e) {
          if (!res.length) throw e;            // nada entrou: mostra o erro no próprio modal
          // pacotes anteriores já estão na fila: mostra o que entrou e o que ficou de fora
          res = res.concat(enviar.slice(i).map(function (x) {
            return { url: x.url, status: 'full', detail: 'Não enviado (' + e.message + '): envie este de novo.' };
          }));
          break;
        }
        res = res.concat(r.results || []);
      }
      await reloadList();
      schedulePoll();
      if (enviar.length === 1 && res.length === 1 && res[0].status === 'queued') {
        startTracking(res[0].video_id, res[0].url);
        return;
      }
      if (enviar.length === 1 && res.length === 1 && res[0].status === 'duplicate' && semColecao) {
        a.sending = false; a.error = 'Este vídeo já está na sua biblioteca.'; a.dup = res[0].video_id;
        renderAdd();
        return;
      }
      S.add = { mode: 'batch', collectionId: r.collection_id, jobs: {},
                items: res.concat(p.invalid.map(function (x) {
                  return { url: x.raw, status: 'invalid', detail: 'Não é um link do Instagram, TikTok ou Facebook.' };
                })).concat(p.valid.slice(ENVIO_MAX).map(function (x) {
                  return { url: x.url, status: 'full', detail: 'Mais de ' + ENVIO_MAX + ' links: envie este de novo.' };
                })) };
      renderAdd();
      pollBatch();
    } catch (e) {
      a.sending = false;
      a.error = e.message;
      renderAdd();
    }
  }

  async function pollSingle() {
    clearTimeout(jobT);
    var a = S.add;
    if (!a || a.mode !== 'single') return;
    try {
      var v = await api('GET', '/' + a.videoId);
      if (S.add !== a) return;
      a.video = v;
      a.job = null;
      if (v.state === 'processing' && v.job_id) {
        try { a.job = await api('GET', '/jobs/' + v.job_id); } catch (e) { a.job = null; }
      }
      if (v.state === 'ready' || v.state === 'error') {
        a.added = v;
        await reloadList();
      }
      renderAdd();
      if (v.state === 'queued' || v.state === 'processing') jobT = setTimeout(pollSingle, SINGLE_POLL_MS);
    } catch (e) {
      if (S.add !== a) return;
      a.error = e.message;
      renderAdd();
      jobT = setTimeout(pollSingle, SINGLE_POLL_MS * 3);
    }
  }

  function batchPending(a) {
    return a.items.some(function (it) {
      var v = it.status === 'queued' && it.video_id ? videoById(it.video_id) : null;
      return !!(v && (v.state === 'queued' || v.state === 'processing'));
    });
  }

  async function pollBatch() {
    clearTimeout(jobT);
    var a = S.add;
    if (!a || a.mode !== 'batch') return;
    try {
      await reloadList();
      if (S.add !== a) return;
      var vivos = a.items.map(function (it) { return it.video_id ? videoById(it.video_id) : null; })
        .filter(function (v) { return v && v.state === 'processing' && v.job_id; });
      for (var i = 0; i < vivos.length; i++) {
        try { a.jobs[vivos[i].id] = await api('GET', '/jobs/' + vivos[i].job_id); } catch (e) { /* tenta de novo */ }
      }
      if (S.add !== a) return;
      renderAdd();
      if (batchPending(a)) jobT = setTimeout(pollBatch, BATCH_POLL_MS);
    } catch (e) {
      if (S.add === a) jobT = setTimeout(pollBatch, BATCH_POLL_MS * 2);
    }
  }

  function activeStepLabel(job) {
    var st = jobSteps(job).find(function (s) { return s.state === 'active'; });
    if (!st) return 'Processando…';
    return st.label + (job.sub && job.sub.label ? ' · ' + job.sub.label : '');
  }

  function addHeader(box, titulo, sub, busy) {
    add(box, h('div', { style: { display: 'flex', 'justify-content': 'space-between', 'align-items': 'flex-start', gap: '12px' } },
      h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '4px' } },
        h('h2', { class: 'vs-modal-title', id: 'vs-add-title', text: titulo }),
        h('div', { style: { 'font-size': '14px', color: 'var(--cv-muted)' }, text: sub })),
      h('button', { type: 'button', class: 'vs-btn', onclick: closeAdd,
        title: busy ? 'O processamento continua em segundo plano' : null }, 'Fechar')));
  }

  function renderAdd() {
    var a = S.add;
    if (!a) return;
    if (addEl && addEl.parentNode) addEl.parentNode.removeChild(addEl);
    var busy = addBusy() || (a.mode === 'batch' && batchPending(a));
    var box = h('div', { class: 'vs-modal' + (a.mode !== 'single' ? ' vs-modal-wide' : ''), role: 'dialog',
      'aria-modal': 'true', 'aria-labelledby': 'vs-add-title' });
    addEl = h('div', { class: 'vs-modal-wrap cv' },
      h('div', { class: 'vs-overlay-scrim', onclick: function () { if (!busy) closeAdd(); } }), box);
    if (a.mode === 'input') renderAddInput(box, a);
    else if (a.mode === 'single') renderAddSingle(box, a, busy);
    else renderAddBatch(box, a, busy);
    document.body.appendChild(addEl);
    if (a.mode === 'input') {
      var n = addEl.querySelector('.vs-add-url');
      n.focus();
      n.setSelectionRange(n.value.length, n.value.length);
    } else {
      var fb = addEl.querySelector('.vs-modal button');
      if (fb && !addEl.contains(document.activeElement)) fb.focus({ preventScroll: true });
    }
  }

  function renderAddInput(box, a) {
    addHeader(box, 'Adicionar vídeos', 'Cole um ou mais links do Instagram, TikTok ou Facebook — um por linha.', false);
    var resumo = h('div', { class: 'vs-small', 'aria-live': 'polite' });
    var lista = h('div', { class: 'vs-linklist' });
    var errBox = h('div');
    var go = h('button', { type: 'button', class: 'vs-btn vs-btn-primary', style: { height: '50px', 'font-size': '16px' }, onclick: submitAdd });
    var novaCol = h('input', { class: 'vs-input', placeholder: 'Nome da nova coleção', 'aria-label': 'Nome da nova coleção',
      value: a.newCol, hidden: a.col !== '__new', oninput: function (e) { a.newCol = e.target.value; } });
    var sel = h('select', { class: 'vs-select', style: { height: '44px', width: '100%' }, 'aria-label': 'Coleção',
      onchange: function (e) { a.col = e.target.value; novaCol.hidden = a.col !== '__new'; if (a.col === '__new') novaCol.focus(); } },
      h('option', { value: '', text: 'Não colocar em coleção' }),
      S.collections.map(function (c) { return h('option', { value: String(c.id), text: c.name }); }),
      h('option', { value: '__new', text: '+ Nova coleção…' }));
    sel.value = a.col;
    // só resumo, lista, erro e botão mudam enquanto digita: o campo nunca é recriado
    var sync = function () {
      var p = parseLinks(a.text);
      var n = Math.min(p.valid.length, ENVIO_MAX);
      resumo.textContent = !p.valid.length && !p.invalid.length ? 'Aguardando links'
        : plural(p.valid.length, 'link válido', 'links válidos')
          + (p.invalid.length ? ' · ' + plural(p.invalid.length, 'ignorado', 'ignorados') : '')
          + (p.valid.length > ENVIO_MAX ? ' · só os primeiros ' + ENVIO_MAX + ' vão agora' : '');
      resumo.style.color = p.valid.length ? 'var(--cv-blue)' : 'var(--cv-muted)';
      clear(lista);
      if (p.valid.length + p.invalid.length > 1) {
        p.valid.slice(0, ENVIO_MAX).forEach(function (x) {
          add(lista, h('div', { class: 'vs-linkrow' }, h('span', { class: 'vs-tag-plat vs-tag-sm', text: PLAT[x.platform] }),
            h('span', { class: 'vs-linkurl', text: x.url })));
        });
        p.invalid.forEach(function (x) {
          add(lista, h('div', { class: 'vs-linkrow is-off' }, h('span', { class: 'vs-tag-plat vs-tag-sm', text: 'ignorado' }),
            h('span', { class: 'vs-linkurl', text: x.raw })));
        });
      }
      go.textContent = a.sending ? (a.progresso || 'Enviando…') : (n > 1 ? 'Transcrever e categorizar ' + n + ' vídeos' : 'Transcrever e categorizar');
      go.disabled = !n || !!a.sending;
      clear(errBox);
      if (a.error) add(errBox, h('div', { class: 'vs-alert vs-alert-err', role: 'alert' }, a.error,
        a.dup ? h('button', { type: 'button', class: 'vs-btn', onclick: function () { var id = a.dup; closeAdd(); openDetail(id); } }, 'Abrir o vídeo') : null));
    };
    var inp = h('textarea', { class: 'vs-textarea vs-add-url', rows: '5', value: a.text,
      placeholder: 'https://www.instagram.com/reel/…\nhttps://www.tiktok.com/@perfil/video/…',
      'aria-label': 'Links dos vídeos', autocomplete: 'off', spellcheck: 'false',
      oninput: function (e) { a.text = e.target.value; a.error = null; a.dup = null; sync(); },
      onkeydown: function (e) { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submitAdd(); } } });
    sync();
    add(box, h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '12px' } },
      inp, resumo, lista,
      h('label', { class: 'vs-d-label' }, 'Organizar em uma coleção (opcional)', sel, novaCol),
      errBox, go,
      h('div', { class: 'vs-small', text: 'Os vídeos entram numa fila e são processados até 3 ao mesmo tempo. Dá para fechar esta janela.' })));
  }

  function renderAddSingle(box, a, busy) {
    var v = a.video || videoById(a.videoId) || {};
    addHeader(box, 'Adicionar vídeo', 'Cole um link do Instagram, TikTok ou Facebook.', busy);
    add(box, h('div', { class: 'vs-small', style: { 'word-break': 'break-all' }, text: a.url || v.url || '' }));
    if (a.error && !v.state) {
      add(box, h('div', { class: 'vs-alert vs-alert-err', role: 'alert', text: a.error }));
      return;
    }
    if (v.state === 'queued' || !v.state) {
      add(box, h('div', { class: 'vs-steprow' }, h('span', { class: 'vs-stepicon' }, h('span', { class: 'vs-spin' })),
        h('span', { class: 'vs-steplabel', style: { 'font-weight': '600' }, text: 'Na fila' }),
        h('span', { class: 'vs-stepnote', text: 'começa quando abrir uma vaga' })));
      add(box, h('div', { style: { 'font-size': '13px', color: 'var(--cv-muted)' },
        text: 'Até 3 vídeos são processados ao mesmo tempo. Pode fechar: ele continua na fila e aparece na biblioteca.' }));
      return;
    }
    if (v.state === 'processing') {
      var j = a.job || { steps: [] };
      var steps = jobSteps(j);
      add(box, h('div', { 'aria-live': 'polite' }, steps.length ? steps.map(function (s) {
        var icon = s.state === 'done' ? h('span', { class: 'vs-stepdone', text: '✓' })
          : s.state === 'active' ? h('span', { class: 'vs-spin' })
          : (s.state === 'error' || s.state === 'cancelled') ? h('span', { class: 'vs-steperr', text: '!' })
          : h('span', { class: 'vs-stepwait' });
        var note = s.state === 'active' && j.sub ? j.sub.label : '';
        return h('div', { class: 'vs-steprow' }, h('span', { class: 'vs-stepicon' }, icon),
          h('span', { class: 'vs-steplabel', style: { color: s.state === 'pending' ? 'var(--cv-faint)' : 'var(--cv-fg)', 'font-weight': s.state === 'active' ? '600' : '400' }, text: s.label }),
          h('span', { class: 'vs-stepnote', text: note }));
      }) : h('div', { class: 'vs-steprow' }, h('span', { class: 'vs-stepicon' }, h('span', { class: 'vs-spin' })),
        h('span', { class: 'vs-steplabel', text: 'Começando…' }))));
      add(box, h('div', { style: { display: 'flex', gap: '10px', 'flex-wrap': 'wrap', 'align-items': 'center' } },
        h('span', { style: { 'font-size': '13px', color: 'var(--cv-muted)', flex: '1' }, text: 'Pode fechar: o vídeo continua sendo processado e aparece na biblioteca.' }),
        v.job_id ? h('button', { type: 'button', class: 'vs-btn vs-btn-ghost', onclick: async function () {
          try { await api('POST', '/jobs/' + v.job_id + '/cancel'); } catch (e) { toast(e.message, 'error'); } } }, 'Cancelar') : null));
      return;
    }
    if (v.state === 'ready') {
      var ad = a.added || v;
      var c = cat(ad.category_id);
      add(box, h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '16px' } },
        h('div', { class: 'vs-eyebrow', style: { color: 'var(--cv-blue)' }, text: 'Indexado' }),
        h('div', { style: { display: 'flex', gap: '16px' } },
          h('div', { class: 'vs-thumb-s', style: { width: '64px', height: '110px', 'flex-shrink': '0' } }, ad.has_cover ? coverImg(ad) : null),
          h('div', { style: { display: 'flex', 'flex-direction': 'column', gap: '6px', 'min-width': '0' } },
            h('div', { style: { display: 'flex', 'align-items': 'center', gap: '7px', 'font-size': '14px', color: 'var(--cv-muted)' } },
              h('span', { class: 'vs-cat-dot', style: { background: hueColor(c ? c.hue : null) } }),
              h('span', { style: { color: 'var(--cv-fg)', 'font-weight': '500' }, text: c ? c.name : 'Sem categoria' }),
              ad.author ? ['·', h('span', { text: ad.author })] : null),
            h('div', { style: { 'font-size': '18px', 'font-weight': '600', 'line-height': '1.3' }, text: ad.title || '' }),
            ad.summary ? h('div', { style: { 'font-size': '14px', color: 'var(--cv-fg2)', 'line-height': '1.45' }, text: ad.summary }) : null,
            h('div', { class: 'vs-small', text: plural((ad.transcript || []).length, 'linha de transcrição', 'linhas de transcrição') + ' · ' +
              plural((ad.frames || []).length, 'frame', 'frames') + ' · ' + plural((ad.tags || []).length, 'tag', 'tags') }))),
        ad.analysis_error ? h('div', { class: 'vs-alert vs-alert-warn', role: 'status', text: 'A análise pela IA não rodou: ' + ad.analysis_error }) : null,
        h('div', { style: { display: 'flex', gap: '10px', 'flex-wrap': 'wrap' } },
          h('button', { type: 'button', class: 'vs-btn vs-btn-primary', style: { flex: '1', height: '46px', 'font-size': '16px' },
            onclick: function () { var id = a.videoId; closeAdd(); if (S.view !== 'library') setView('library'); openDetail(id); } }, 'Abrir vídeo'),
          h('button', { type: 'button', class: 'vs-btn', style: { flex: '1', height: '46px', 'font-size': '16px' }, onclick: openAdd }, 'Adicionar mais'))));
      return;
    }
    add(box, h('div', { class: 'vs-alert vs-alert-err', role: 'alert', text: v.error || 'Não deu certo.' }));
    add(box, h('div', { style: { display: 'flex', gap: '10px', 'flex-wrap': 'wrap' } },
      h('button', { type: 'button', class: 'vs-btn vs-btn-primary', onclick: function () { retryVideo(a.videoId); } }, 'Tentar de novo'),
      h('button', { type: 'button', class: 'vs-btn', onclick: openAdd }, 'Adicionar outro link')));
  }

  function renderAddBatch(box, a, busy) {
    var enviados = a.items.filter(function (it) { return it.status === 'queued'; });
    var prontos = enviados.filter(function (it) { var v = videoById(it.video_id); return v && v.state === 'ready'; }).length;
    var erros = enviados.filter(function (it) { var v = videoById(it.video_id); return v && v.state === 'error'; }).length;
    var dups = a.items.filter(function (it) { return it.status === 'duplicate'; }).length;
    var fora = a.items.filter(function (it) { return it.status === 'invalid' || it.status === 'full'; }).length;
    var col = a.collectionId != null ? S.collections.find(function (c) { return c.id === a.collectionId; }) : null;
    addHeader(box, 'Adicionar vídeos',
      enviados.length ? prontos + ' de ' + enviados.length + ' prontos' + (erros ? ' · ' + plural(erros, 'com erro', 'com erro') : '')
                      : 'Nenhum vídeo novo para processar', busy);
    var partes = [];
    if (enviados.length) partes.push(plural(enviados.length, 'enviado para processar', 'enviados para processar'));
    if (dups) partes.push(plural(dups, 'já estava na biblioteca', 'já estavam na biblioteca'));
    if (fora) partes.push(plural(fora, 'ignorado', 'ignorados'));
    add(box, h('div', { class: 'vs-small', 'aria-live': 'polite', text: partes.join(' · ') + (col ? ' · coleção “' + col.name + '”' : '') }));
    if (enviados.length) {
      add(box, h('div', { class: 'vs-progress', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': String(enviados.length),
        'aria-valuenow': String(prontos + erros) },
        h('span', { style: { width: Math.round(100 * (prontos + erros) / enviados.length) + '%' } })));
    }
    var lista = h('div', { class: 'vs-batchlist', role: 'list' });
    a.items.forEach(function (it) {
      var v = it.video_id ? videoById(it.video_id) : null;
      var titulo = (v && v.title) || it.url;
      var icon, txt, cls = '';
      if (it.status === 'queued' && v) {
        if (v.state === 'queued') { icon = h('span', { class: 'vs-stepwait' }); txt = 'Na fila'; }
        else if (v.state === 'processing') { icon = h('span', { class: 'vs-spin' }); txt = a.jobs[v.id] ? activeStepLabel(a.jobs[v.id]) : 'Processando…'; }
        else if (v.state === 'ready') {
          var c = cat(v.category_id);
          icon = h('span', { class: 'vs-stepdone', text: '✓' });
          txt = (c ? c.name : 'Sem categoria') + (v.analysis_error ? ' · sem análise da IA' : '');
        } else { icon = h('span', { class: 'vs-steperr', text: '!' }); txt = v.error || 'Erro'; cls = ' is-err'; }
      } else if (it.status === 'duplicate') { icon = h('span', { class: 'vs-stepdone is-muted', text: '✓' }); txt = 'Já estava na biblioteca'; }
      else { icon = h('span', { class: 'vs-steperr', text: '–' }); txt = it.detail || 'Ignorado'; cls = ' is-off'; }
      var abrir = v && (v.state === 'ready' || v.state === 'error');
      add(lista, h('div', { class: 'vs-batchrow' + cls + (abrir ? ' is-click' : ''), role: 'listitem', tabindex: abrir ? '0' : null,
        onclick: abrir ? function () { var id = v.id; closeAdd(); openDetail(id); } : null,
        onkeydown: abrir ? function (e) { if (e.key === 'Enter') { var id = v.id; closeAdd(); openDetail(id); } } : null },
        h('span', { class: 'vs-stepicon' }, icon),
        h('div', { class: 'vs-batchtxt' }, h('div', { class: 'vs-batchtitle', text: titulo }), h('div', { class: 'vs-small', text: txt })),
        v && v.platform ? h('span', { class: 'vs-tag-plat vs-tag-sm', text: PLAT[v.platform] }) : null));
    });
    add(box, lista);
    add(box, h('div', { style: { display: 'flex', gap: '10px', 'flex-wrap': 'wrap', 'align-items': 'center' } },
      busy ? h('span', { style: { 'font-size': '13px', color: 'var(--cv-muted)', flex: '1 1 100%' }, text: 'Pode fechar: tudo continua em segundo plano e aparece na biblioteca.' }) : null,
      h('button', { type: 'button', class: 'vs-btn vs-btn-primary', style: { flex: '1', height: '46px' }, onclick: function () {
        var cid = a.collectionId;
        closeAdd();
        S.view = 'library'; S.f = emptyFilters();
        if (cid != null) S.f.collection = cid;
        render();
      } }, col ? 'Ver coleção' : 'Ver na biblioteca'),
      h('button', { type: 'button', class: 'vs-btn', style: { flex: '1', height: '46px' }, onclick: openAdd }, 'Adicionar mais')));
  }

  // ─────────────────────────────────────────────────────────────
  var VS = { mount: mount, load: load };
  if (typeof window !== 'undefined') window.VideosSalvos = VS;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { fmtT: fmtT, fmtDate: fmtDate, daysAgo: daysAgo, detectPlatform: detectPlatform, hueColor: hueColor,
      emptyFilters: emptyFilters, filterVideos: filterVideos, sortVideos: sortVideos, groupByCategory: groupByCategory, groupVideos: groupVideos,
      countLabel: countLabel, plural: plural, uniqSorted: uniqSorted, fileTree: fileTree, jobSteps: jobSteps,
      parseLinks: parseLinks };
  }
})();
