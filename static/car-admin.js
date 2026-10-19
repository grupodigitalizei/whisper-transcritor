/*
 * car-admin.js — Configurações de IA (só administradores).
 *
 * Duas abas na mesma página, roteadas por location.pathname:
 *   /admin/ia      → Conexões e prompts (GET/PUT /api/admin/ia, testar conexão, testar prompt)
 *   /admin/ia/uso  → Relatório de uso   (GET /api/admin/ia/uso)
 * Troca de aba usa history.pushState; voltar/avançar do navegador funciona (popstate).
 *
 * Contrato: docs/CARROSSEL-V2.md §3 "Admin". Visual: handoff §4.6–4.8, §9–11.
 *
 * Regras desta tela:
 *   - Nada vale até "Salvar alterações" (PUT). Sair com alterações pede confirmação.
 *   - Chave da API: campo vazio = mantém a salva; "Apagar chave salva" manda "".
 *     A chave salva nunca vem do servidor (só key_set e key_last4).
 *   - Texto vindo do servidor/usuário entra só por textContent (nunca innerHTML).
 *
 * Funções puras (formatação, escala do eixo, rótulos de data, variáveis
 * desconhecidas, diff de alterações, inserir no cursor) ficam em CarAdmin.pure e,
 * no Node, em module.exports — tests/test_car_admin_front.py roda elas.
 *
 * Único nome global: CarAdmin.
 */
'use strict';

const CarAdmin = (function () {
  // ═══════════════════════════════════════════════════════════
  //  CONSTANTES
  // ═══════════════════════════════════════════════════════════
  const ROUTE_CFG = '/admin/ia';
  const ROUTE_USO = '/admin/ia/uso';
  const BLOCKS = ['text', 'image', 'transcribe'];
  const AI_NAME = { text: 'IA de texto', image: 'IA de imagens', transcribe: 'Transcrição' };
  const AI_SHORT = { text: 'Texto', image: 'Imagens', transcribe: 'Transcrição' };
  const SERIES_VAR = { text: '--cv-series-text', image: '--cv-series-image', transcribe: '--cv-series-transcribe' };
  const TONES = [['viral', 'Viral'], ['emocional', 'Emocional'], ['educativo', 'Educativo'], ['autoridade', 'Autoridade'],
    ['curioso', 'Curioso'], ['direto', 'Direto'], ['simples', 'Simples'], ['persuasivo', 'Persuasivo']];
  const CAPTION_FORMATS = [['curta', 'Curta'], ['historia', 'História'], ['direta', 'Direta']];
  const ALERT_PCTS = [50, 80, 90];

  // Ajuda de cada variável (tooltip do chip). O servidor manda a lista; isto só descreve.
  const VAR_HELP = {
    transcricao: 'Texto vindo do vídeo, áudio ou do campo de texto',
    anotacoes: 'Anotações opcionais do autor',
    tom: 'Tom escolhido no editor',
    idioma: 'Idioma do carrossel',
    qtd_slides: 'Número de slides',
    estilo: 'Estilo visual escolhido',
    slides: 'Título e texto de todos os slides, em ordem',
    titulo: 'Título do carrossel',
    formato_legenda: 'Curta, História ou Direta — o botão que o usuário clicou',
    autor: 'Nome da identidade',
    handle: '@ da identidade',
    max_hashtags: 'Limite de hashtags (5)',
    descricao_imagem: 'Descrição gerada para cada slide',
    cor_fundo: 'Cor de fundo do estilo',
    cor_destaque: 'Cor de destaque',
    formato: '4:5, 1:1 ou 9:16',
  };

  const BLOCK_DEF = {
    text: {
      n: 1, title: 'IA de texto',
      desc: 'Escreve os slides, as capas alternativas, a legenda e as ações da aba IA.',
      modelLabel: 'Modelo', priceLabel: 'Preço · R$ por 1 milhão de tokens', priceStep: '1',
      prompts: [
        { field: 'script_prompt', campo: 'script', def: 'script_prompt', rows: 14,
          label: 'Prompt do roteiro do carrossel',
          usedBy: 'Usado ao criar o carrossel e em “Otimizar carrossel”.' },
        { field: 'caption_prompt', campo: 'caption', def: 'caption_prompt', rows: 14,
          label: 'Prompt da legenda',
          usedBy: 'Usado na aba Legenda do editor: botões Curta, História e Direta.',
          note: 'As hashtags sugeridas substituem as atuais, respeitando o limite de 5 por carrossel.' },
      ],
    },
    image: {
      n: 2, title: 'IA de imagens',
      desc: 'Gera as fotos dos slides quando o usuário escolhe “Fotos por IA” ou “Gerar com IA”.',
      modelLabel: 'Modelo', priceLabel: 'Preço · R$ por imagem', priceStep: '0.005',
      prompts: [
        { field: 'prompt', campo: 'image', def: 'image_prompt', rows: 5,
          label: 'Prompt base das imagens',
          usedBy: 'Usado em “Fotos por IA” na criação e em “Gerar com IA” no slide.' },
      ],
    },
    transcribe: {
      n: 3, title: 'Transcrição de vídeo',
      desc: 'Converte o áudio de links, vídeos e gravações em texto antes de ir para a IA de texto.',
      modelLabel: 'Modelo padrão', priceLabel: 'Preço · R$ por minuto', priceStep: '0.005',
      prompts: [],
    },
  };

  // ═══════════════════════════════════════════════════════════
  //  FUNÇÕES PURAS (testadas em Node)
  // ═══════════════════════════════════════════════════════════
  let _brl = null;
  function formatBRL(v) {
    if (!_brl) _brl = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
    const n = Number(v);
    return _brl.format(Number.isFinite(n) ? n : 0);
  }

  function formatInt(v) {
    const n = Number(v);
    return Math.round(Number.isFinite(n) ? n : 0).toLocaleString('pt-BR');
  }

  /** Tokens em leitura humana: 1,5 mi · 12 mil · 850. */
  function formatTokens(v) {
    const n = Number(v) || 0;
    if (n >= 1e6) return (n / 1e6).toLocaleString('pt-BR', { maximumFractionDigits: 1 }) + ' mi';
    if (n >= 1000) return formatInt(n / 1000) + ' mil';
    return formatInt(n);
  }

  /** Escala arredondada do eixo Y (mesma regra do protótipo): passo 2/10/20/50/100. */
  function niceScale(rawMax) {
    const raw = Math.max(0, Number(rawMax) || 0);
    let step;
    if (raw <= 10) step = 2;
    else if (raw <= 50) step = 10;
    else if (raw <= 100) step = 20;
    else if (raw <= 250) step = 50;
    else step = 100 * Math.max(1, Math.ceil(raw / 1000));
    const max = Math.max(step, Math.ceil(raw / step) * step);
    return { max: max, mid: max / 2, step: step };
  }

  /** "2026-10-11" (ou "2026-10-11T…") → Date local; senão null. */
  function parseDay(key) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(key || ''));
    if (!m) return null;
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  }

  function toDate(v) {
    if (v instanceof Date) return v;
    if (typeof v === 'number' && Number.isFinite(v)) return new Date(v < 1e12 ? v * 1000 : v);
    return parseDay(v);
  }

  function addDays(d, n) { return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n); }

  /** "12 de set" */
  function fmtDayMonth(d) {
    return d.toLocaleDateString('pt-BR', { day: '2-digit', month: 'short' }).replace(/\./g, '');
  }

  /** "sáb, 10 de out" */
  function fmtWeekdayDay(d) {
    return d.toLocaleDateString('pt-BR', { weekday: 'short', day: '2-digit', month: 'short' }).replace(/\./g, '');
  }

  /**
   * Rótulo curto sob a barra i (0 = mais antiga) de n barras.
   * 7 dias: "sex 9" em toda barra · 30 dias: "dd/mm" a cada 5 · 90 dias (semanas): "12 de set" a cada 2.
   * A contagem parte da barra mais recente (que sempre tem rótulo). Sem rótulo → "".
   */
  function chartLabel(key, i, n, dias, fallback) {
    const every = dias <= 7 ? 1 : dias <= 30 ? 5 : 2;
    if ((n - 1 - i) % every !== 0) return '';
    const d = parseDay(key);
    if (!d) return String(fallback || '');
    if (dias <= 7) {
      return d.toLocaleDateString('pt-BR', { weekday: 'short' }).replace(/\./g, '') + ' ' + d.getDate();
    }
    if (dias <= 30) return String(d.getDate()).padStart(2, '0') + '/' + String(d.getMonth() + 1).padStart(2, '0');
    return fmtDayMonth(d);
  }

  /** Fim da semana que começa em `start`, sem passar do fim do período. */
  function weekEnd(start, rangeTo) {
    let end = addDays(start, 6);
    const to = toDate(rangeTo);
    if (to && to < end) end = to;
    return end;
  }

  /** Rótulo da linha da tabela: "sáb, 10 de out" (dia) ou "12 de set – 18 de set" (semana). */
  function rowLabel(item, bucket, rangeTo) {
    const d = parseDay(item && item.key);
    if (!d) return String((item && item.label) || '');
    if (bucket === 'week') return fmtDayMonth(d) + ' – ' + fmtDayMonth(weekEnd(d, rangeTo));
    return fmtWeekdayDay(d);
  }

  /** Texto do tooltip: "12 de set: 27 usos (Texto 23, Imagens 2, Transcrição 2)". */
  function tipText(item, bucket, rangeTo, ai) {
    const d = parseDay(item && item.key);
    let lbl;
    if (!d) lbl = String((item && item.label) || '');
    else if (bucket === 'week') lbl = 'Semana de ' + fmtDayMonth(d) + ' a ' + fmtDayMonth(weekEnd(d, rangeTo));
    else lbl = fmtWeekdayDay(d);
    const shown = BLOCKS.filter(k => !ai || ai === k);
    const total = shown.reduce((s, k) => s + (Number(item[k]) || 0), 0);
    const det = shown.filter(k => Number(item[k])).map(k => AI_SHORT[k] + ' ' + formatInt(item[k])).join(', ');
    return lbl + ': ' + formatInt(total) + (total === 1 ? ' uso' : ' usos') + (det ? ' (' + det + ')' : '');
  }

  /** "{{tom}}" → "tom"; aceita string, "{{x}}" ou {name|id|var|tag, help|label|description}. */
  function normalizeVars(list) {
    return (Array.isArray(list) ? list : []).map(v => {
      let name, help = '';
      if (typeof v === 'string') name = v;
      else if (v && typeof v === 'object') {
        name = v.name || v.id || v.var || v.tag || '';
        help = v.help || v.description || v.label || '';
      }
      name = String(name || '').replace(/^\{\{\s*|\s*\}\}$/g, '').trim();
      return name ? { name: name, tag: '{{' + name + '}}', help: help || VAR_HELP[name] || '' } : null;
    }).filter(Boolean);
  }

  /** Variáveis {{x}} do texto que não estão em `known` (nomes sem chaves). Únicas, na ordem. */
  function unknownVariables(text, known) {
    const ok = new Set((known || []).map(k => String(k).replace(/^\{\{\s*|\s*\}\}$/g, '')));
    const out = [];
    const re = /\{\{\s*([^{}\s]+)\s*\}\}/g;
    let m;
    while ((m = re.exec(String(text || '')))) {
      const tag = '{{' + m[1] + '}}';
      if (!ok.has(m[1]) && out.indexOf(tag) < 0) out.push(tag);
    }
    return out;
  }

  /** Insere `tag` no lugar da seleção [start,end). Devolve {value, caret}. */
  function insertAtCursor(value, start, end, tag) {
    const v = String(value || '');
    let s = Number.isInteger(start) ? start : v.length;
    let e = Number.isInteger(end) ? end : s;
    s = Math.max(0, Math.min(s, v.length));
    e = Math.max(s, Math.min(e, v.length));
    return { value: v.slice(0, s) + tag + v.slice(e), caret: s + tag.length };
  }

  /** Config do servidor → só o que é editável (forma comparável). */
  function normalizeCfg(d) {
    const g = (o, k, def) => (o && o[k] !== undefined && o[k] !== null ? o[k] : def);
    const t = (d && d.text) || {}, i = (d && d.image) || {}, r = (d && d.transcribe) || {}, b = (d && d.budget) || {};
    return {
      text: { provider: g(t, 'provider', ''), model: g(t, 'model', ''), price: Number(g(t, 'price', 0)) || 0,
        key_source: g(t, 'key_source', ''),
        script_prompt: g(t, 'script_prompt', ''), caption_prompt: g(t, 'caption_prompt', '') },
      image: { provider: g(i, 'provider', ''), model: g(i, 'model', ''), price: Number(g(i, 'price', 0)) || 0,
        prompt: g(i, 'prompt', '') },
      transcribe: { provider: g(r, 'provider', ''), model: g(r, 'model', ''), price: Number(g(r, 'price', 0)) || 0,
        url: g(r, 'url', '') },
      budget: { monthly_limit: Number(g(b, 'monthly_limit', 0)) || 0, alert_at_pct: Number(g(b, 'alert_at_pct', 80)) || 80,
        alert_email: g(b, 'alert_email', '') },
    };
  }

  /**
   * Lista de campos alterados ("text.model", "image.key"…). `keys` = {bloco: {input, clear}}:
   * chave digitada ou "apagar chave" contam como alteração do bloco.
   */
  function diffConfig(saved, draft, keys) {
    const out = [];
    Object.keys(draft || {}).forEach(sec => {
      const a = (saved && saved[sec]) || {}, b = draft[sec] || {};
      Object.keys(b).forEach(f => {
        const x = a[f], y = b[f];
        const same = (typeof x === 'number' || typeof y === 'number') ? Number(x) === Number(y) : String(x ?? '') === String(y ?? '');
        if (!same) out.push(sec + '.' + f);
      });
    });
    Object.keys(keys || {}).forEach(sec => {
      const k = keys[sec] || {};
      if (k.clear || String(k.input || '').trim()) out.push(sec + '.key');
    });
    return out;
  }

  /** Corpo do PUT: rascunho + key por bloco (ausente = mantém, "" = apaga, texto = grava). */
  function buildPayload(draft, keys) {
    const body = JSON.parse(JSON.stringify(draft));
    BLOCKS.forEach(sec => {
      const k = (keys && keys[sec]) || {};
      const typed = String(k.input || '').trim();
      if (typed) body[sec].key = typed;
      else if (k.clear) body[sec].key = '';
    });
    return body;
  }

  /** Mensagem da barra de salvar. */
  function pendingLabel(n) {
    if (!n) return 'Nada para salvar';
    return n === 1 ? '1 alteração não salva' : n + ' alterações não salvas';
  }

  /** Recursos do filtro conforme a IA escolhida (sem IA: todos, sem repetir). */
  function featureOptions(features, ai) {
    const f = features || {};
    const src = ai ? (f[ai] || []) : BLOCKS.reduce((acc, k) => acc.concat(f[k] || []), []);
    const out = [];
    src.forEach(x => { const s = String(x); if (out.indexOf(s) < 0) out.push(s); });
    return out;
  }

  /** Estado do limite do mês: pct (0–∞), nível, cor e frase de status. */
  function budgetState(b, smtp) {
    const spent = Number(b && b.spent) || 0, limit = Number(b && b.limit) || 0;
    const at = Number(b && b.alert_at_pct) || 80;
    const email = (b && b.alert_email) || '';
    const pct = limit > 0 ? spent / limit : 0;
    const alertValue = b && b.alert_value != null ? Number(b.alert_value) : limit * at / 100;
    const level = pct >= 1 ? 'over' : pct * 100 >= at ? 'alert' : 'ok';
    const aviso = smtp === false || !email
      ? 'aviso mostrado nesta tela' + (smtp === false ? ' (e-mail sem SMTP configurado)' : '')
      : 'aviso enviado para ' + email;
    let status;
    if (!limit) status = 'Sem limite definido. Defina um valor em Conexões e prompts.';
    else if (level === 'over') status = 'Limite ultrapassado — ' + aviso + '.';
    else if (level === 'alert') status = 'Passou de ' + at + '% — ' + aviso + '.';
    else status = Math.round(pct * 100) + '% usado. ' + (email && smtp !== false ? 'Aviso para ' + email : 'Aviso nesta tela')
      + ' ao chegar em ' + at + '% (' + formatBRL(alertValue) + ').';
    return { pct: pct, level: level, status: status, width: Math.min(100, pct * 100), alertLeft: Math.min(100, at) };
  }

  /** "Mostrando: Equipe · IA de texto · Legenda · 12 de set a 11 de out" */
  function usageScope(filters, users, range) {
    const f = filters || {};
    const u = f.user ? ((users || []).find(x => String(x.id) === String(f.user)) || {}).label || f.user : 'Todas as pessoas';
    const parts = [u, f.ai ? AI_NAME[f.ai] : 'todas as IAs'];
    if (f.feature) parts.push(f.feature);
    const a = toDate(range && range.from), b = toDate(range && range.to);
    if (a && b) parts.push(fmtDayMonth(a) + ' a ' + fmtDayMonth(b));
    return 'Mostrando: ' + parts.join(' · ');
  }

  /** Iniciais para o avatar: "Administrador" → "AD", "Ana Silva" → "AS". */
  function initials(name) {
    const w = String(name || '?').trim().split(/\s+/).filter(Boolean);
    if (w.length > 1) return (w[0][0] + w[1][0]).toUpperCase();
    return String(w[0] || '?').slice(0, 2).toUpperCase();
  }

  /** Rota → aba. */
  function tabFromPath(path) {
    return /^\/admin\/ia\/uso\/?$/.test(String(path || '')) ? 'uso' : 'cfg';
  }

  function catalogEntry(catalog, block, id) {
    return ((catalog && catalog[block]) || []).find(p => p.id === id) || null;
  }

  /** Transcrição interna (preço 0 travado e chave opcional). */
  function isFreeProvider(catalog, block, id) {
    if (block !== 'transcribe') return false;
    const p = catalogEntry(catalog, block, id);
    if (p) return Number(p.default_price) === 0;
    return /whisper.*(local|interno|internal)|^(local|internal)$/i.test(String(id || ''));
  }

  const pure = {
    formatBRL, formatInt, formatTokens, niceScale, parseDay, chartLabel, rowLabel, tipText, fmtDayMonth,
    normalizeVars, unknownVariables, insertAtCursor, normalizeCfg, diffConfig, buildPayload, pendingLabel,
    featureOptions, budgetState, usageScope, initials, tabFromPath, isFreeProvider,
  };

  // Node (testes): só as funções puras, sem DOM.
  if (typeof document === 'undefined') return Object.assign({ pure: pure }, pure);

  // ═══════════════════════════════════════════════════════════
  //  DOM
  // ═══════════════════════════════════════════════════════════
  const SVGNS = 'http://www.w3.org/2000/svg';

  /** el('div', {class, text, on:{click}, attrs…}, [filhos]) — sem innerHTML. */
  function el(tag, props, kids) {
    const n = document.createElement(tag);
    applyProps(n, props);
    appendKids(n, kids);
    return n;
  }
  function svg(tag, props, kids) {
    const n = document.createElementNS(SVGNS, tag);
    applyProps(n, props, true);
    appendKids(n, kids);
    return n;
  }
  function applyProps(n, props, isSvg) {
    Object.entries(props || {}).forEach(([k, v]) => {
      if (v === undefined || v === null || v === false) return;
      if (k === 'text') n.textContent = String(v);
      else if (k === 'class') n.setAttribute('class', v);
      else if (k === 'on') Object.entries(v).forEach(([ev, fn]) => n.addEventListener(ev, fn));
      else if (k === 'style' && typeof v === 'object') Object.entries(v).forEach(([p, val]) => n.style.setProperty(p, val));
      else if (k === 'value' && !isSvg) n.value = v;
      else if (k === 'checked' || k === 'disabled' || k === 'hidden') { if (!isSvg) n[k] = !!v; if (isSvg || k !== 'checked') n.toggleAttribute(k, !!v); }
      else n.setAttribute(k, v === true ? '' : String(v));
    });
  }
  function appendKids(n, kids) {
    (Array.isArray(kids) ? kids : [kids]).forEach(c => {
      if (c === null || c === undefined || c === false) return;
      n.appendChild(typeof c === 'string' || typeof c === 'number' ? document.createTextNode(String(c)) : c);
    });
  }
  function clear(n) { while (n && n.firstChild) n.removeChild(n.firstChild); }

  function icon(path, size) {
    const s = svg('svg', { viewBox: '0 0 24 24', width: size || 16, height: size || 16, fill: 'none', stroke: 'currentColor',
      'stroke-width': '2.2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false' });
    String(path).split('|').forEach(d => s.appendChild(svg('path', { d: d })));
    return s;
  }
  const IC_BACK = 'M15 18l-6-6 6-6';
  const IC_FLASK = 'M9 3h6|M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3';
  const IC_ALERT = 'M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z|M12 9v4|M12 17h.01';
  const IC_MAIL = 'M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z|M22 6l-10 7L2 6';

  function spinner(light) { return el('span', { class: 'cva-spin' + (light ? ' is-light' : ''), 'aria-hidden': 'true' }); }

  function toast(msg, type) {
    if (typeof showToast === 'function') showToast(msg, type || '');
  }

  // ── API ────────────────────────────────────────────────────
  class ApiError extends Error {
    constructor(msg, status) { super(msg); this.status = status; }
  }
  async function api(url, opts) {
    const o = opts || {};
    const init = { method: o.method || 'GET', credentials: 'same-origin', headers: {}, signal: o.signal };
    if (o.json !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(o.json);
    }
    let r;
    try { r = await fetch(url, init); } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      throw new ApiError('Sem conexão com o servidor. Confira a rede e tente de novo.', 0);
    }
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    if (!r.ok) {
      let msg = data && (data.message || data.detail);
      if (Array.isArray(msg)) msg = msg.map(x => x && (x.msg || x.message)).filter(Boolean).join(' · ');
      if (r.status === 403) msg = msg || 'Só administradores acessam as Configurações de IA.';
      throw new ApiError(typeof msg === 'string' && msg ? msg : 'O servidor respondeu com erro (' + r.status + ').', r.status);
    }
    return data;
  }

  // ═══════════════════════════════════════════════════════════
  //  ESTADO
  // ═══════════════════════════════════════════════════════════
  const S = {
    root: null, tab: 'cfg', ui: {},
    cfg: { status: 'idle', data: null, saved: null, draft: null, keys: {}, conn: {}, justSaved: false, saving: false, error: '' },
    tests: {},          // 'text.script_prompt' → {open, carId, tone, fmt, compare, loading, res, err}
    cars: null, carsPromise: null,
    uso: { status: 'idle', data: null, error: '', filters: { dias: 30, user: '', ai: '', feature: '' }, ctrl: null },
    chart: { focus: -1, ro: null },
  };

  function resetKeys() {
    S.cfg.keys = {};
    BLOCKS.forEach(b => { S.cfg.keys[b] = { input: '', clear: false, show: false }; });
  }

  function changes() {
    if (!S.cfg.saved || !S.cfg.draft) return [];
    return diffConfig(S.cfg.saved, S.cfg.draft, S.cfg.keys);
  }

  function onBeforeUnload(e) {
    if (changes().length) { e.preventDefault(); e.returnValue = ''; }
  }

  // ═══════════════════════════════════════════════════════════
  //  ESQUELETO: cabeçalho, abas e painéis
  // ═══════════════════════════════════════════════════════════
  function init(root) {
    if (!root) return;
    S.root = root;
    S.tab = tabFromPath(location.pathname);
    resetKeys();
    clear(root);

    const alertBox = el('div', { class: 'cva-alert', hidden: true, role: 'alert' });
    const tabs = [['cfg', 'Conexões e prompts', ROUTE_CFG], ['uso', 'Relatório de uso', ROUTE_USO]];
    const tablist = el('div', { class: 'cva-tabs', role: 'tablist', 'aria-label': 'Seções das Configurações de IA' });
    const tabBtns = {};
    tabs.forEach(([k, label]) => {
      tabBtns[k] = el('button', { type: 'button', class: 'cva-tab', role: 'tab', id: 'cva-tab-' + k,
        'aria-controls': 'cva-panel-' + k, text: label,
        on: { click: () => go(k), keydown: onTabKey } });
      tablist.appendChild(tabBtns[k]);
    });
    const panelCfg = el('div', { class: 'cva-panel', id: 'cva-panel-cfg', role: 'tabpanel', 'aria-labelledby': 'cva-tab-cfg' });
    const panelUso = el('div', { class: 'cva-panel', id: 'cva-panel-uso', role: 'tabpanel', 'aria-labelledby': 'cva-tab-uso' });
    const saveBar = buildSaveBar();

    root.appendChild(el('div', { class: 'cva-wrap' }, [
      el('header', { class: 'cva-head' }, [
        el('a', { class: 'cva-back', href: '/carrosseis' }, [icon(IC_BACK, 16), 'Meus carrosséis']),
        el('div', { class: 'cva-title-row' }, [
          el('h1', { class: 'cva-h1', id: 'cva-title', text: 'Configurações de IA' }),
          el('span', { class: 'cva-badge', text: 'Só administradores' }),
        ]),
        el('p', { class: 'cva-sub', text: 'Valem para todos os usuários. As chaves ficam guardadas no servidor e nunca aparecem para quem cria carrosséis.' }),
      ]),
      alertBox,
      tablist,
      panelCfg,
      panelUso,
    ]));
    root.appendChild(saveBar.node);

    S.ui = { alertBox, tabBtns, panelCfg, panelUso, saveBar };
    window.addEventListener('beforeunload', onBeforeUnload);
    window.addEventListener('popstate', () => showTab(tabFromPath(location.pathname), false));
    document.addEventListener('keydown', onGlobalKey);
    showTab(S.tab, false);
    loadCfg();
  }

  function go(tab) {
    if (tab === S.tab) return;
    const url = tab === 'uso' ? ROUTE_USO : ROUTE_CFG;
    try { history.pushState({ cva: tab }, '', url); } catch { /* file:// etc. */ }
    showTab(tab, true);
  }

  function showTab(tab, focus) {
    S.tab = tab;
    Object.entries(S.ui.tabBtns).forEach(([k, b]) => {
      const a = k === tab;
      b.setAttribute('aria-selected', a ? 'true' : 'false');
      b.tabIndex = a ? 0 : -1;
      b.classList.toggle('is-active', a);
    });
    S.ui.panelCfg.hidden = tab !== 'cfg';
    S.ui.panelUso.hidden = tab !== 'uso';
    S.ui.saveBar.node.hidden = tab !== 'cfg';
    document.title = (tab === 'uso' ? 'Relatório de uso' : 'Conexões e prompts') + ' · Configurações de IA';
    if (tab === 'uso' && S.uso.status === 'idle') loadUso();
    if (tab === 'uso' && S.uso.status === 'ready') renderUso();   // limite pode ter mudado
    if (focus) S.ui.tabBtns[tab].focus();
  }

  function onTabKey(e) {
    const order = ['cfg', 'uso'];
    let i = order.indexOf(S.tab);
    if (e.key === 'ArrowRight') i = (i + 1) % order.length;
    else if (e.key === 'ArrowLeft') i = (i + order.length - 1) % order.length;
    else if (e.key === 'Home') i = 0;
    else if (e.key === 'End') i = order.length - 1;
    else return;
    e.preventDefault();
    go(order[i]);
    S.ui.tabBtns[order[i]].focus();
  }

  /** Esc fecha o painel de teste aberto que contém o foco (ou o último aberto) e o tooltip. */
  function onGlobalKey(e) {
    if (e.key !== 'Escape') return;
    hideTip();
    const open = Object.keys(S.tests).filter(k => S.tests[k].open);
    if (!open.length || S.tab !== 'cfg') return;
    const act = document.activeElement;
    let pk = open.find(k => { const p = S.tests[k].ui && S.tests[k].ui.wrap; return p && act && p.contains(act); });
    if (!pk) pk = open[open.length - 1];
    toggleTest(pk, false);
    const t = S.tests[pk];
    if (t.ui && t.ui.toggle) t.ui.toggle.focus();
  }

  function renderAlert(alert) {
    const box = S.ui.alertBox;
    clear(box);
    if (!alert || !alert.message) { box.hidden = true; return; }
    box.hidden = false;
    box.className = 'cva-alert is-' + (alert.level === 'danger' || alert.level === 'over' || alert.level === 'error' ? 'danger' : 'warn');
    box.appendChild(icon(IC_ALERT, 18));
    box.appendChild(el('span', { text: alert.message }));
    box.appendChild(el('button', { type: 'button', class: 'cva-link', text: 'Ver relatório',
      on: { click: () => go('uso') } }));
  }

  // ═══════════════════════════════════════════════════════════
  //  ABA 1 — CONEXÕES E PROMPTS
  // ═══════════════════════════════════════════════════════════
  async function loadCfg() {
    S.cfg.status = 'loading';
    renderCfgSkeleton();
    try {
      const d = await api('/api/admin/ia');
      applyServerCfg(d);
      S.cfg.status = 'ready';
      renderCfg();
    } catch (e) {
      S.cfg.status = 'error';
      S.cfg.error = e.message;
      renderCfgError();
    }
    refreshSaveBar();
  }

  function applyServerCfg(d) {
    S.cfg.data = d || {};
    S.cfg.saved = normalizeCfg(d);
    S.cfg.draft = normalizeCfg(d);
    resetKeys();
    S.cfg.conn = {};
    renderAlert(d && d.alert);
  }

  function renderCfgSkeleton() {
    const p = S.ui.panelCfg;
    clear(p);
    const box = el('div', { class: 'cva-stack', role: 'status', 'aria-busy': 'true', 'aria-label': 'Carregando configurações' });
    for (let i = 0; i < 3; i++) {
      box.appendChild(el('div', { class: 'cva-section cva-skel-card' }, [
        el('div', { class: 'cva-skel', style: { width: '40%', height: '18px' } }),
        el('div', { class: 'cva-skel', style: { width: '70%', height: '12px' } }),
        el('div', { class: 'cva-skel', style: { width: '100%', height: '40px' } }),
        el('div', { class: 'cva-skel', style: { width: '100%', height: '40px' } }),
      ]));
    }
    p.appendChild(box);
  }

  function renderCfgError() {
    const p = S.ui.panelCfg;
    clear(p);
    p.appendChild(errorBox('Não foi possível carregar as configurações de IA.', S.cfg.error, loadCfg));
  }

  function errorBox(title, detail, retry) {
    return el('div', { class: 'cva-section cva-state', role: 'alert' }, [
      el('strong', { class: 'cva-state-title', text: title }),
      detail ? el('span', { class: 'cva-muted', text: detail }) : null,
      el('button', { type: 'button', class: 'cva-btn', text: 'Tentar de novo', on: { click: retry } }),
    ]);
  }

  function setDraft(sec, patch, opts) {
    Object.assign(S.cfg.draft[sec], patch);
    S.cfg.justSaved = false;
    if (!(opts && opts.keepConn)) S.cfg.conn[sec] = null;
    refreshCfgChrome();
  }

  function renderCfg() {
    const p = S.ui.panelCfg;
    clear(p);
    const stack = el('div', { class: 'cva-stack' });
    S.blockUi = {};
    BLOCKS.forEach(b => stack.appendChild(buildBlock(b)));
    stack.appendChild(buildBudget());
    p.appendChild(stack);
    refreshCfgChrome();
  }

  function field(label, control, hint, extraClass) {
    return el('label', { class: 'cva-field' + (extraClass ? ' ' + extraClass : '') }, [
      el('span', { class: 'cva-label', text: label }), control, hint || null]);
  }

  function buildBlock(b) {
    const def = BLOCK_DEF[b], data = S.cfg.data[b] || {}, catalog = S.cfg.data.catalog || {};
    const d = S.cfg.draft[b];
    const ui = {};
    S.blockUi[b] = ui;

    ui.status = el('span', { class: 'cva-pill', role: 'status', 'aria-live': 'polite' });

    // Provedor
    const providers = (catalog[b] || []).slice();
    if (d.provider && !providers.some(x => x.id === d.provider)) providers.unshift({ id: d.provider, label: d.provider });
    ui.provider = el('select', { class: 'cva-input', id: 'cva-' + b + '-provider',
      on: { change: e => onProvider(b, e.target.value) } },
    providers.map(pv => el('option', { value: pv.id, text: pv.label || pv.id })));
    ui.provider.value = d.provider;

    // Modelo (texto mono, com sugestões do catálogo)
    const listId = 'cva-' + b + '-models';
    ui.modelList = el('datalist', { id: listId });
    ui.model = el('input', { type: 'text', class: 'cva-input is-mono', spellcheck: 'false', autocomplete: 'off', list: listId,
      value: d.model, on: { input: e => setDraft(b, { model: e.target.value.trim() }) } });
    fillModels(b, d.provider);

    // Preço
    ui.price = el('input', { type: 'number', class: 'cva-input is-num', min: '0', step: def.priceStep, inputmode: 'decimal',
      value: String(d.price), on: { input: e => setDraft(b, { price: Math.max(0, Number(String(e.target.value).replace(',', '.')) || 0) }) } });
    ui.priceHint = el('span', { class: 'cva-hint' });

    const grid = el('div', { class: 'cva-grid3' }, [
      field('Provedor', ui.provider),
      field(def.modelLabel, el('span', { class: 'cva-ctl' }, [ui.model, ui.modelList])),
      field(def.priceLabel, ui.price, ui.priceHint),
    ]);

    // URL (transcrição)
    let urlField = null;
    if (b === 'transcribe') {
      ui.url = el('input', { type: 'url', class: 'cva-input is-mono', spellcheck: 'false', autocomplete: 'off',
        placeholder: 'https://whisper.seudominio.com/v1', value: d.url,
        on: { input: e => setDraft(b, { url: e.target.value.trim() }) } });
      urlField = field('URL do servidor de transcrição', ui.url,
        el('span', { class: 'cva-hint', text: 'Deixe em branco para usar o Whisper interno do Transcritor.' }));
    }

    // Chave
    const keyId = 'cva-' + b + '-key';
    ui.key = el('input', { id: keyId, type: 'password', class: 'cva-key-input', autocomplete: 'new-password', spellcheck: 'false',
      'aria-describedby': keyId + '-info',
      on: { input: e => { S.cfg.keys[b].input = e.target.value; if (e.target.value) S.cfg.keys[b].clear = false; S.cfg.conn[b] = null; S.cfg.justSaved = false; refreshCfgChrome(); } } });
    ui.keyShow = el('button', { type: 'button', class: 'cva-key-show', 'aria-controls': keyId,
      on: { click: () => { const k = S.cfg.keys[b]; k.show = !k.show; refreshKey(b); } } });
    ui.test = el('button', { type: 'button', class: 'cva-btn', on: { click: () => testConn(b) } });
    ui.keyInfo = el('div', { class: 'cva-key-info', id: keyId + '-info' });
    ui.connMsg = el('span', { class: 'cva-conn', role: 'status', 'aria-live': 'polite' });
    // Origem da chave: própria ou "a mesma do módulo X" (ex.: Roteiros). Só aparece quando o
    // servidor oferece outra origem para este bloco.
    let sourceField = null;
    const sources = Array.isArray(data.key_sources) ? data.key_sources : [];
    if (sources.length && 'key_source' in d) {
      ui.source = el('select', { class: 'cva-input', id: 'cva-' + b + '-key-source',
        on: { change: e => { setDraft(b, { key_source: e.target.value }); refreshKey(b); } } },
      [el('option', { value: '', text: 'Chave própria deste módulo' })].concat(sources.map(src =>
        el('option', { value: src.id, text: src.label + (src.available ? '' : ' (sem chave lá para este provedor)') }))));
      ui.source.value = d.key_source || '';
      ui.sourceHint = el('span', { class: 'cva-hint' });
      sourceField = field('Origem da chave', ui.source, ui.sourceHint);
    }
    ui.keyLabel = el('label', { class: 'cva-label', for: keyId, text: 'Chave da API' });
    ui.keyRow = el('div', { class: 'cva-key-row' }, [
        el('div', { class: 'cva-key-wrap' }, [ui.key, ui.keyShow]),
        ui.test,
      ]);
    const keyBox = el('div', { class: 'cva-fieldset' }, [
      sourceField,
      ui.keyLabel,
      ui.keyRow,
      ui.keyInfo,
      ui.connMsg,
    ]);

    const section = el('section', { class: 'cva-section', id: 'cfg-' + b, 'aria-labelledby': 'cva-h-' + b }, [
      el('div', { class: 'cva-sec-head' }, [
        el('span', { class: 'cva-num', 'aria-hidden': 'true', text: String(def.n) }),
        el('div', { class: 'cva-sec-titles' }, [
          el('h3', { class: 'cva-h2', id: 'cva-h-' + b, text: def.title }),
          el('p', { class: 'cva-desc', text: def.desc }),
        ]),
        ui.status,
      ]),
      grid,
      urlField,
      keyBox,
    ]);
    def.prompts.forEach(pd => section.appendChild(buildPrompt(b, pd)));
    return section;
  }

  function fillModels(b, provider) {
    const ui = S.blockUi[b];
    clear(ui.modelList);
    const p = catalogEntry(S.cfg.data.catalog, b, provider);
    ((p && p.models) || []).forEach(m => ui.modelList.appendChild(el('option', { value: m })));
  }

  function onProvider(b, id) {
    const p = catalogEntry(S.cfg.data.catalog, b, id);
    const patch = { provider: id };
    if (p) {
      if (p.default_model !== undefined) patch.model = p.default_model || '';
      if (p.default_price !== undefined) patch.price = Number(p.default_price) || 0;
    }
    setDraft(b, patch);
    const ui = S.blockUi[b];
    ui.model.value = S.cfg.draft[b].model;
    ui.price.value = String(S.cfg.draft[b].price);
    fillModels(b, id);
  }

  function refreshKey(b) {
    const ui = S.blockUi[b], k = S.cfg.keys[b], data = S.cfg.data[b] || {};
    const free = isFreeProvider(S.cfg.data.catalog, b, S.cfg.draft[b].provider);
    ui.key.type = k.show ? 'text' : 'password';
    ui.keyShow.textContent = k.show ? 'Ocultar' : 'Mostrar';
    ui.keyShow.setAttribute('aria-pressed', k.show ? 'true' : 'false');
    ui.keyShow.setAttribute('aria-label', (k.show ? 'Ocultar' : 'Mostrar') + ' a chave da ' + BLOCK_DEF[b].title);
    if (ui.key.value !== k.input) ui.key.value = k.input;
    const last4 = data.key_last4 ? String(data.key_last4) : '';
    ui.key.placeholder = data.key_set && !k.clear
      ? '•••• ' + last4 + ' — deixe em branco para manter'
      : free ? 'Opcional para o Whisper interno' : 'Cole a chave da API';
    clear(ui.keyInfo);
    const linked = ui.source && S.cfg.draft[b].key_source;
    if (ui.source) {
      const src = (data.key_sources || []).filter(x => x.id === S.cfg.draft[b].key_source)[0];
      ui.sourceHint.textContent = !linked ? 'Só este módulo usa esta chave.'
        : src && src.available ? 'Conectado: usa a chave salva no outro módulo. Trocou lá, muda aqui também.'
          : 'O outro módulo ainda não tem chave deste provedor. Enquanto isso vale a chave própria ou a do servidor.';
      // emprestando a chave: o campo de colar some, o "Testar conexão" fica
      // style.display: o CSS de .cva-key-wrap (display:flex) venceria o atributo hidden
      ui.keyLabel.style.display = linked ? 'none' : '';
      ui.key.parentNode.style.display = linked ? 'none' : '';
      if (linked) return;
    }
    if (data.key_set && k.clear) {
      ui.keyInfo.appendChild(el('span', { class: 'cva-key-note is-warn', text: 'A chave salva será apagada quando você salvar.' }));
      ui.keyInfo.appendChild(el('button', { type: 'button', class: 'cva-link', text: 'Manter chave',
        on: { click: () => { k.clear = false; refreshCfgChrome(); ui.key.focus(); } } }));
    } else if (data.key_set && !String(k.input).trim()) {
      ui.keyInfo.appendChild(el('span', { class: 'cva-key-note' }, ['Chave salva: ', el('code', { class: 'cva-code', text: '•••• ' + last4 })]));
      ui.keyInfo.appendChild(el('button', { type: 'button', class: 'cva-link is-danger', text: 'Apagar chave salva',
        on: { click: () => { k.clear = true; k.input = ''; S.cfg.conn[b] = null; S.cfg.justSaved = false; refreshCfgChrome(); } } }));
    } else if (String(k.input).trim()) {
      ui.keyInfo.appendChild(el('span', { class: 'cva-key-note', text: data.key_set ? 'A nova chave substitui a salva quando você salvar.' : 'A chave é gravada quando você salvar.' }));
    } else if (!data.key_set) {
      ui.keyInfo.appendChild(el('span', { class: 'cva-key-note', text: free ? 'Sem chave: usa o Whisper do próprio Transcritor.' : 'Sem chave salva: vale a do ambiente do servidor, se houver.' }));
    }
  }

  async function testConn(b) {
    const ui = S.blockUi[b], d = S.cfg.draft[b];
    S.cfg.conn[b] = { state: 'testing' };
    refreshBlock(b);
    const body = { bloco: b, provider: d.provider, model: d.model };
    const typed = String(S.cfg.keys[b].input || '').trim();
    if (typed) body.key = typed;
    if (b === 'transcribe') body.url = d.url;
    try {
      const r = await api('/api/admin/ia/testar-conexao', { method: 'POST', json: body });
      const secs = r && r.latency_ms != null ? (Number(r.latency_ms) / 1000).toLocaleString('pt-BR', { maximumFractionDigits: 1 }) + ' s' : '';
      S.cfg.conn[b] = r && r.ok
        ? { state: 'ok', msg: 'Conexão ok · ' + ((r && r.model) || d.model) + (secs ? ' respondeu em ' + secs : '') }
        : { state: 'fail', msg: (r && r.message) || 'Não foi possível conectar. Confira a chave e o provedor.' };
    } catch (e) {
      S.cfg.conn[b] = { state: 'fail', msg: e.message || 'Não foi possível conectar. Confira a chave e o provedor.' };
    }
    refreshBlock(b);
    if (ui.test && document.activeElement === document.body) ui.test.focus();
  }

  function refreshBlock(b) {
    const ui = S.blockUi && S.blockUi[b];
    if (!ui) return;
    const d = S.cfg.draft[b], data = S.cfg.data;
    const conn = S.cfg.conn[b];
    const free = isFreeProvider(data.catalog, b, d.provider);
    // selo
    const st = (data.status && data.status[b]) || 'missing';
    const ok = conn && conn.state === 'ok';
    const label = ok ? 'Conectado' : st === 'ok' ? 'Configurado' : 'Não configurado';
    ui.status.className = 'cva-pill ' + (ok || st === 'ok' ? 'is-ok' : 'is-warn');
    clear(ui.status);
    ui.status.appendChild(el('span', { class: 'cva-dot', 'aria-hidden': 'true' }));
    ui.status.appendChild(document.createTextNode(label));
    // preço travado no interno
    ui.price.disabled = free;
    if (free && Number(d.price) !== 0) { d.price = 0; ui.price.value = '0'; }
    ui.priceHint.textContent = free ? 'Roda no seu servidor — sem custo por uso.' : 'Usado para estimar os custos no relatório de uso.';
    // testar conexão
    const testing = conn && conn.state === 'testing';
    clear(ui.test);
    if (testing) ui.test.appendChild(spinner());
    ui.test.appendChild(document.createTextNode(testing ? 'Testando…' : 'Testar conexão'));
    ui.test.disabled = !!testing;
    ui.test.setAttribute('aria-busy', testing ? 'true' : 'false');
    ui.connMsg.textContent = conn && (conn.state === 'ok' || conn.state === 'fail') ? conn.msg : '';
    ui.connMsg.className = 'cva-conn' + (conn && conn.state === 'ok' ? ' is-ok' : conn && conn.state === 'fail' ? ' is-fail' : '');
    refreshKey(b);
  }

  // ── Prompts ────────────────────────────────────────────────
  function varsFor(campo) {
    const v = (S.cfg.data.variables || {})[campo];
    return normalizeVars(v);
  }

  function defaultPrompt(pd) { return ((S.cfg.data.defaults || {})[pd.def]) || ''; }

  function buildPrompt(b, pd) {
    const pk = b + '.' + pd.field;
    const id = 'cva-prompt-' + b + '-' + pd.field;
    const ui = {};
    S.blockUi[b]['p_' + pd.field] = ui;
    ui.reset = el('button', { type: 'button', class: 'cva-link', text: 'Restaurar padrão',
      on: { click: () => { const v = defaultPrompt(pd); ui.ta.value = v; setDraft(b, { [pd.field]: v }, { keepConn: true }); ui.ta.focus(); } } });
    ui.ta = el('textarea', { id: id, class: 'cva-textarea', rows: String(pd.rows), spellcheck: 'false',
      value: S.cfg.draft[b][pd.field],
      on: { input: e => setDraft(b, { [pd.field]: e.target.value }, { keepConn: true }) } });
    const vars = varsFor(pd.campo);
    const chips = el('div', { class: 'cva-vars', role: 'group', 'aria-label': 'Variáveis do ' + pd.label.toLowerCase() }, [
      el('span', { class: 'cva-hint', text: 'Variáveis — clique para inserir:' }),
    ].concat(vars.map(v => el('button', { type: 'button', class: 'cva-chip', title: v.help || null,
      'aria-label': 'Inserir ' + v.tag + (v.help ? ' — ' + v.help : ''), text: v.tag,
      on: { mousedown: e => e.preventDefault(), click: () => insertVar(b, pd, v.tag) } }))));
    ui.unknown = el('div', { class: 'cva-unknown-slot', 'aria-live': 'polite' });
    ui.toggle = el('button', { type: 'button', class: 'cva-test-toggle', 'aria-controls': 'cva-test-' + pd.field + '-' + b,
      on: { click: () => toggleTest(pk) } });
    ui.dirty = el('span', { class: 'cva-dirty', hidden: true }, [el('span', { class: 'cva-dot', 'aria-hidden': 'true' }), 'Editado · ainda não aplicado aos usuários']);
    const testWrap = el('div', { class: 'cva-test', id: 'cva-test-' + pd.field + '-' + b, hidden: true });

    if (!S.tests[pk]) S.tests[pk] = { open: false, carId: '', tone: '', fmt: 'curta', compare: false, loading: false, res: null };
    S.tests[pk].ui = { wrap: testWrap, toggle: ui.toggle, b: b, pd: pd };

    return el('div', { class: 'cva-prompt' }, [
      el('div', { class: 'cva-prompt-head' }, [
        el('div', { class: 'cva-prompt-titles' }, [
          el('label', { class: 'cva-label', for: id, text: pd.label }),
          el('span', { class: 'cva-hint', text: pd.usedBy }),
        ]),
        ui.reset,
      ]),
      ui.ta,
      pd.note ? el('span', { class: 'cva-hint', text: pd.note }) : null,
      chips,
      ui.unknown,
      el('div', { class: 'cva-test-row' }, [ui.toggle, ui.dirty]),
      testWrap,
    ]);
  }

  function insertVar(b, pd, tag) {
    const ui = S.blockUi[b]['p_' + pd.field];
    const ta = ui.ta;
    const r = insertAtCursor(ta.value, ta.selectionStart, ta.selectionEnd, tag);
    ta.value = r.value;
    ta.focus();
    try { ta.setSelectionRange(r.caret, r.caret); } catch { /* ok */ }
    setDraft(b, { [pd.field]: r.value }, { keepConn: true });
  }

  function refreshPrompt(b, pd) {
    const ui = S.blockUi[b]['p_' + pd.field];
    const v = S.cfg.draft[b][pd.field], saved = S.cfg.saved[b][pd.field];
    const def = defaultPrompt(pd);
    ui.reset.disabled = v === def;
    const unk = unknownVariables(v, varsFor(pd.campo).map(x => x.name));
    clear(ui.unknown);
    if (unk.length) {
      ui.unknown.appendChild(el('span', { class: 'cva-unknown', role: 'alert',
        text: 'Variável não reconhecida: ' + unk.join(', ') + ' — vai ser enviada como texto.' }));
    }
    const dirty = v !== saved;
    ui.dirty.hidden = !dirty;
    const t = S.tests[b + '.' + pd.field];
    clear(ui.toggle);
    ui.toggle.appendChild(icon(IC_FLASK, 15));
    ui.toggle.appendChild(document.createTextNode(t.open ? 'Fechar teste' : 'Testar prompt'));
    ui.toggle.setAttribute('aria-expanded', t.open ? 'true' : 'false');
    ui.toggle.classList.toggle('is-open', t.open);
    if (t.open && t.wasDirty !== dirty) renderTest(b + '.' + pd.field);   // aparece/some "Comparar"
  }

  // ── Testar prompt ──────────────────────────────────────────
  function loadCars() {
    if (S.carsPromise) return S.carsPromise;
    S.carsPromise = api('/api/carousel').then(list => {
      const arr = Array.isArray(list) ? list : (list && Array.isArray(list.items) ? list.items : []);
      S.cars = arr.filter(c => c && !c.deleted_at);
      return S.cars;
    }).catch(e => { S.cars = []; S.carsError = e.message; return S.cars; });
    return S.carsPromise;
  }

  function toggleTest(pk, force) {
    const t = S.tests[pk];
    if (!t) return;
    t.open = force === undefined ? !t.open : !!force;
    t.ui.wrap.hidden = !t.open;
    if (t.open) {
      renderTest(pk);
      if (S.cars === null) loadCars().then(() => { if (t.open) renderTest(pk); });
    }
    refreshPrompt(t.ui.b, t.ui.pd);
  }

  function testModel(b) { return S.cfg.draft[b].model || (S.cfg.saved[b] && S.cfg.saved[b].model) || 'o modelo configurado'; }

  function renderTest(pk) {
    const t = S.tests[pk], b = t.ui.b, pd = t.ui.pd, campo = pd.campo;
    const wrap = t.ui.wrap;
    const dirty = S.cfg.draft[b][pd.field] !== S.cfg.saved[b][pd.field];
    t.wasDirty = dirty;
    // Preserva o foco ao re-renderizar
    const act = document.activeElement;
    const focusKey = act && wrap.contains(act) ? act.getAttribute('data-k') : null;
    clear(wrap);

    const cars = S.cars || [];
    if (!t.carId && cars.length) t.carId = cars[0].id;
    const car = cars.find(c => c.id === t.carId) || null;
    if (!t.tone) t.tone = (car && car.tone) || 'educativo';

    const grid = el('div', { class: 'cva-test-grid' });
    const selCar = el('select', { class: 'cva-input is-sm', 'data-k': 'car', disabled: !cars.length,
      on: { change: e => { t.carId = e.target.value; const c = cars.find(x => x.id === t.carId); if (c && c.tone) t.tone = c.tone; t.res = null; renderTest(pk); } } },
    S.cars === null ? [el('option', { value: '', text: 'Carregando carrosséis…' })]
      : cars.length ? cars.map(c => el('option', { value: c.id,
        text: (c.title || 'Sem título') + ' · ' + formatInt(c.slide_count || 0) + ((c.slide_count || 0) === 1 ? ' slide' : ' slides') }))
        : [el('option', { value: '', text: 'Nenhum carrossel criado ainda' })]);
    if (t.carId) selCar.value = t.carId;
    grid.appendChild(field('Testar com o conteúdo de', selCar, null, 'is-sm'));

    if (campo !== 'image') {
      const selTone = el('select', { class: 'cva-input is-sm', 'data-k': 'tone', on: { change: e => { t.tone = e.target.value; } } },
        TONES.map(([v, l]) => el('option', { value: v, text: l })));
      selTone.value = t.tone;
      grid.appendChild(field('Tom', selTone, null, 'is-sm'));
    }
    if (campo === 'caption') {
      const seg = el('div', { class: 'cva-seg is-full', role: 'radiogroup', 'aria-label': 'Formato da legenda' });
      CAPTION_FORMATS.forEach(([v, l]) => {
        const a = t.fmt === v;
        seg.appendChild(el('button', { type: 'button', role: 'radio', class: 'cva-seg-btn' + (a ? ' is-active' : ''), 'data-k': 'fmt-' + v,
          'aria-checked': a ? 'true' : 'false', tabindex: a ? '0' : '-1', text: l,
          on: { click: () => { t.fmt = v; renderTest(pk); }, keydown: e => radioKeys(e, CAPTION_FORMATS.map(x => x[0]), t.fmt, nv => { t.fmt = nv; renderTest(pk); wrap.querySelector('[data-k="fmt-' + nv + '"]').focus(); }) } }));
      });
      grid.appendChild(el('div', { class: 'cva-field is-sm' }, [el('span', { class: 'cva-label', text: 'Formato da legenda' }), seg]));
    }
    wrap.appendChild(grid);

    const run = el('button', { type: 'button', class: 'cva-btn is-primary', 'data-k': 'run', disabled: t.loading || !car,
      'aria-busy': t.loading ? 'true' : 'false', on: { click: () => runTest(pk) } }, [
      t.loading ? spinner(true) : null,
      t.loading ? 'Testando…' : campo === 'image' ? 'Ver prompts finais' : (t.compare && dirty ? 'Rodar as duas versões' : 'Rodar teste'),
    ]);
    const runRow = el('div', { class: 'cva-run-row' }, [run]);
    if (dirty && campo !== 'image') {
      runRow.appendChild(el('button', { type: 'button', role: 'switch', class: 'cva-switch', 'data-k': 'cmp',
        'aria-checked': t.compare ? 'true' : 'false', on: { click: () => { t.compare = !t.compare; renderTest(pk); } } }, [
        el('span', { class: 'cva-switch-track', 'aria-hidden': 'true' }, [el('span', { class: 'cva-switch-thumb' })]),
        'Comparar com a versão em uso',
      ]));
    }
    wrap.appendChild(runRow);
    wrap.appendChild(el('span', { class: 'cva-hint cva-test-note', text: campo === 'image'
      ? 'Mostra o prompt que seria enviado para cada imagem, com as variáveis preenchidas. Não gera imagens nem gasta créditos.'
      : 'Usa ' + testModel(b) + ' e o texto do campo acima, mesmo sem salvar. Conta no relatório de uso como “Teste de prompt”. Nada muda para os usuários até você clicar em Salvar alterações.' }));
    if (S.cars !== null && !cars.length) {
      wrap.appendChild(el('span', { class: 'cva-hint', text: S.carsError ? 'Não consegui listar os carrosséis: ' + S.carsError : 'Crie um carrossel primeiro — o teste usa o conteúdo dele.' }));
    }

    const live = el('div', { class: 'cva-results', 'aria-live': 'polite' });
    if (t.loading) {
      const cards = [resultShell(dirty ? 'Versão editada' : 'Versão em uso', dirty)];
      if (t.compare && dirty && campo !== 'image') cards.push(resultShell('Versão em uso (salva)', false));
      cards.forEach(c => { c.body.appendChild(el('div', { class: 'cva-loading', role: 'status' }, [spinner(), 'Gerando com ' + testModel(b) + '…'])); live.appendChild(c.node); });
    } else if (t.err) {
      const c = resultShell(dirty ? 'Versão editada' : 'Versão em uso', dirty);
      c.body.appendChild(el('span', { class: 'cva-err', role: 'alert', text: t.err }));
      live.appendChild(c.node);
    } else if (t.res) {
      live.appendChild(resultCard(t.res, t.resDirty ? 'Versão editada' : 'Versão em uso', t.resDirty, campo, car));
      if (t.res.compare) live.appendChild(resultCard(t.res.compare, 'Versão em uso (salva)', false, campo, car));
    }
    wrap.appendChild(live);

    if (focusKey) { const f = wrap.querySelector('[data-k="' + focusKey + '"]'); if (f) f.focus(); }
  }

  function radioKeys(e, values, cur, set) {
    let i = values.indexOf(cur);
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') i = (i + 1) % values.length;
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') i = (i + values.length - 1) % values.length;
    else if (e.key === 'Home') i = 0;
    else if (e.key === 'End') i = values.length - 1;
    else return;
    e.preventDefault();
    set(values[i]);
  }

  function resultShell(label, edited, meta) {
    const body = el('div', { class: 'cva-result-body' });
    const node = el('div', { class: 'cva-result' + (edited ? ' is-edited' : '') }, [
      el('div', { class: 'cva-result-head' }, [
        el('strong', { class: 'cva-result-label', text: label }),
        meta ? el('span', { class: 'cva-result-meta', text: meta }) : null,
      ]),
      body,
    ]);
    return { node, body };
  }

  function resultCard(r, label, edited, campo, car) {
    const usage = r.usage || null;
    let meta = '';
    if (usage && campo !== 'image') {
      meta = '~' + formatInt(usage.units) + ' tokens' + (usage.cost != null ? ' · ' + formatBRL(usage.cost) : '');
    }
    const c = resultShell(label, edited, meta);
    const body = c.body;
    if (r.error) body.appendChild(el('span', { class: 'cva-err', role: 'alert', text: r.error }));
    const checks = Array.isArray(r.checks) ? r.checks : [];
    if (checks.length) {
      body.appendChild(el('ul', { class: 'cva-checks', 'aria-label': 'Checagens automáticas' }, checks.map(k =>
        el('li', { class: 'cva-check' }, [
          el('span', { class: 'cva-check-mark ' + (k.ok ? 'is-ok' : 'is-fail'), 'aria-hidden': 'true', text: k.ok ? '✓' : '✕' }),
          el('span', { class: 'cva-sr', text: k.ok ? 'Ok: ' : 'Falhou: ' }),
          el('span', { text: (k.label || '') + (k.detail ? ' — ' + k.detail : '') }),
        ]))));
    }
    const res = r.result || null;
    if (res && res.type === 'script' && Array.isArray(res.slides)) {
      const n = res.slides.length;
      body.appendChild(el('div', { class: 'cva-thumbs', role: 'list', 'aria-label': 'Miniaturas dos slides' }, res.slides.map((s, i) =>
        el('div', { class: 'cva-thumb', role: 'listitem', style: thumbStyle(car) }, [
          el('span', { class: 'cva-thumb-kind', text: String(s.tipo || '') }),
          el('span', { class: 'cva-thumb-title', text: String(s.titulo || '') }),
          el('span', { class: 'cva-thumb-count', text: (i + 1) + '/' + n }),
        ]))));
      body.appendChild(el('ol', { class: 'cva-slide-list' }, res.slides.map(s => el('li', null, [
        el('strong', { text: String(s.titulo || '') }),
        el('span', { class: 'cva-muted', text: ' — ' + String(s.texto || '') }),
      ]))));
    } else if (res && res.type === 'caption') {
      body.appendChild(el('div', { class: 'cva-caption', text: String(res.legenda || '') }));
      const tags = (Array.isArray(res.hashtags) ? res.hashtags : []).map(x => String(x).replace(/^#/, ''));
      if (tags.length) body.appendChild(el('div', { class: 'cva-tags' }, tags.map(x => el('span', { class: 'cva-tag', text: '#' + x }))));
    } else if (res && res.type === 'image' && Array.isArray(res.prompts)) {
      res.prompts.forEach(p => body.appendChild(el('div', { class: 'cva-imgp' }, [
        el('span', { class: 'cva-imgp-label', text: 'Slide ' + p.slide }),
        el('div', { class: 'cva-mono-box', text: String(p.prompt || '') }),
      ])));
    }
    if (r.final_prompt && campo !== 'image') {
      body.appendChild(el('details', { class: 'cva-final' }, [
        el('summary', { text: 'Prompt final enviado (variáveis preenchidas)' }),
        el('div', { class: 'cva-mono-box', text: String(r.final_prompt) }),
      ]));
    }
    return c.node;
  }

  function thumbStyle(car) {
    const look = (car && car.look) || {};
    const st = {};
    if (/^#[0-9a-f]{3,8}$/i.test(look.bg || '')) st['--cva-thumb-bg'] = look.bg;
    if (/^#[0-9a-f]{3,8}$/i.test(look.fg || '')) st['--cva-thumb-fg'] = look.fg;
    if (/^#[0-9a-f]{3,8}$/i.test(look.accent || '')) st['--cva-thumb-accent'] = look.accent;
    return st;
  }

  async function runTest(pk) {
    const t = S.tests[pk], b = t.ui.b, pd = t.ui.pd;
    if (t.loading || !t.carId) return;
    const dirty = S.cfg.draft[b][pd.field] !== S.cfg.saved[b][pd.field];
    t.loading = true; t.err = ''; t.res = null;
    renderTest(pk);
    const d = S.cfg.draft[b];
    const draftBlock = { provider: d.provider, model: d.model, price: d.price };
    const typed = String(S.cfg.keys[b].input || '').trim();
    if (typed) draftBlock.key = typed;
    const body = {
      campo: pd.campo, prompt: S.cfg.draft[b][pd.field], carousel_id: t.carId,
      tom: pd.campo === 'image' ? null : t.tone,
      formato_legenda: pd.campo === 'caption' ? t.fmt : null,
      compare: !!(t.compare && dirty && pd.campo !== 'image'),
      draft_block: draftBlock,
    };
    try {
      const r = await api('/api/admin/ia/testar-prompt', { method: 'POST', json: body });
      t.res = r || {};
      t.resDirty = dirty;
    } catch (e) {
      t.err = e.message || 'Falha ao chamar a IA.';
    }
    t.loading = false;
    if (t.open) renderTest(pk);
  }

  // ── Limite de gastos ───────────────────────────────────────
  function buildBudget() {
    const d = S.cfg.draft.budget;
    const ui = {};
    S.blockUi.budget = ui;
    ui.limit = el('input', { type: 'number', class: 'cva-input is-num', min: '0', step: '50', inputmode: 'decimal', id: 'cva-budget-limit',
      value: String(d.monthly_limit), on: { input: e => setDraft('budget', { monthly_limit: Math.max(0, Number(String(e.target.value).replace(',', '.')) || 0) }) } });
    ui.pct = el('select', { class: 'cva-input', on: { change: e => setDraft('budget', { alert_at_pct: Number(e.target.value) }) } },
      ALERT_PCTS.map(p => el('option', { value: String(p), text: p + '% do limite' })));
    ui.pct.value = String(d.alert_at_pct);
    ui.email = el('input', { type: 'email', class: 'cva-input', autocomplete: 'email', value: d.alert_email,
      placeholder: 'admin@empresa.com', on: { input: e => setDraft('budget', { alert_email: e.target.value.trim() }) } });
    const smtpWarn = S.cfg.data.smtp_configured === false ? el('div', { class: 'cva-note is-warn', role: 'note' }, [
      icon(IC_MAIL, 16),
      el('span', null, ['O e-mail só sai com SMTP configurado no ', el('code', { class: 'cva-code', text: '.env' }),
        ' (', el('code', { class: 'cva-code', text: 'SMTP_HOST' }), ', ', el('code', { class: 'cva-code', text: 'SMTP_USER' }), '…). Enquanto isso, o aviso aparece só no topo desta tela.']),
    ]) : null;
    return el('section', { class: 'cva-section', id: 'cfg-budget', 'aria-labelledby': 'cva-h-budget' }, [
      el('div', { class: 'cva-sec-head' }, [
        el('span', { class: 'cva-num', 'aria-hidden': 'true', text: '4' }),
        el('div', { class: 'cva-sec-titles' }, [
          el('h3', { class: 'cva-h2', id: 'cva-h-budget', text: 'Limite de gastos' }),
          el('p', { class: 'cva-desc', text: 'Soma o custo estimado das três IAs, de todas as pessoas, no mês. Ao chegar no ponto escolhido, enviamos um aviso por e-mail — as gerações continuam. Zera no dia 1º.' }),
        ]),
      ]),
      el('div', { class: 'cva-grid3' }, [
        field('Limite mensal (R$)', ui.limit),
        field('Avisar ao chegar em', ui.pct),
        field('E-mail que recebe o aviso', ui.email),
      ]),
      smtpWarn,
    ]);
  }

  // ── Barra de salvar ────────────────────────────────────────
  function buildSaveBar() {
    const msg = el('span', { class: 'cva-save-msg', role: 'status', 'aria-live': 'polite' });
    const discard = el('button', { type: 'button', class: 'cva-btn', text: 'Descartar', disabled: true, on: { click: discardCfg } });
    const save = el('button', { type: 'button', class: 'cva-btn is-primary', disabled: true, on: { click: saveCfg } });
    const node = el('div', { class: 'cva-savebar' }, [el('div', { class: 'cva-savebar-in' }, [msg, discard, save])]);
    return { node, msg, discard, save };
  }

  function refreshSaveBar() {
    const sb = S.ui.saveBar;
    const n = changes().length;
    const ready = S.cfg.status === 'ready';
    sb.msg.textContent = S.cfg.saving ? 'Salvando…' : S.cfg.justSaved && !n ? 'Alterações salvas ✓' : pendingLabel(n);
    sb.msg.className = 'cva-save-msg' + (S.cfg.justSaved && !n ? ' is-ok' : n ? ' is-warn' : '');
    sb.discard.disabled = !ready || !n || S.cfg.saving;
    sb.save.disabled = !ready || !n || S.cfg.saving;
    clear(sb.save);
    if (S.cfg.saving) sb.save.appendChild(spinner(true));
    sb.save.appendChild(document.createTextNode(S.cfg.saving ? 'Salvando…' : 'Salvar alterações'));
  }

  function refreshCfgChrome() {
    if (S.cfg.status !== 'ready') { refreshSaveBar(); return; }
    BLOCKS.forEach(b => {
      refreshBlock(b);
      BLOCK_DEF[b].prompts.forEach(pd => refreshPrompt(b, pd));
    });
    refreshSaveBar();
  }

  async function discardCfg() {
    if (!changes().length) return;
    let ok = true;
    if (typeof showConfirm === 'function') {
      ok = await showConfirm({ title: 'Descartar alterações?', message: 'Tudo o que você mudou desde o último salvamento volta ao que está em uso.', confirmText: 'Descartar', danger: true });
    }
    if (!ok) return;
    const tests = S.tests;
    applyServerCfg(S.cfg.data);
    S.tests = tests;
    renderCfg();
    Object.keys(S.tests).forEach(pk => { if (S.tests[pk].open) toggleTest(pk, true); });
    toast('Alterações descartadas');
  }

  async function saveCfg() {
    const n = changes().length;
    if (!n || S.cfg.saving) return;
    const email = S.cfg.draft.budget.alert_email;
    if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      toast('Confira o e-mail do aviso de limite.', 'error');
      S.blockUi.budget.email.focus();
      return;
    }
    S.cfg.saving = true;
    refreshSaveBar();
    try {
      const r = await api('/api/admin/ia', { method: 'PUT', json: buildPayload(S.cfg.draft, S.cfg.keys) });
      const tests = S.tests;
      const conn = S.cfg.conn;
      applyServerCfg(r && r.text ? r : await api('/api/admin/ia'));
      S.cfg.conn = conn;
      S.tests = tests;
      S.cfg.saving = false;
      S.cfg.justSaved = true;
      renderCfg();
      Object.keys(S.tests).forEach(pk => { if (S.tests[pk].open) toggleTest(pk, true); });
      if (S.uso.status === 'ready') loadUso();   // limite e cards dependem da config
      toast('Configurações de IA salvas', 'success');
    } catch (e) {
      S.cfg.saving = false;
      refreshSaveBar();
      toast('Não foi possível salvar: ' + e.message, 'error');
    }
  }

  // ═══════════════════════════════════════════════════════════
  //  ABA 2 — RELATÓRIO DE USO
  // ═══════════════════════════════════════════════════════════
  async function loadUso() {
    if (S.uso.ctrl) S.uso.ctrl.abort();
    const ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    S.uso.ctrl = ctrl;
    const f = S.uso.filters;
    const q = new URLSearchParams({ dias: String(f.dias) });
    if (f.user) q.set('user', f.user);
    if (f.ai) q.set('ai', f.ai);
    if (f.feature) q.set('feature', f.feature);
    const first = S.uso.status !== 'ready';
    S.uso.status = first ? 'loading' : 'refreshing';
    if (first) renderUsoSkeleton(); else S.ui.panelUso.setAttribute('aria-busy', 'true');
    try {
      const d = await api('/api/admin/ia/uso?' + q.toString(), { signal: ctrl ? ctrl.signal : undefined });
      if (S.uso.ctrl !== ctrl) return;
      S.uso.data = d || {};
      S.uso.status = 'ready';
      renderUso();
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      S.uso.status = 'error';
      S.uso.error = e.message;
      const p = S.ui.panelUso;
      clear(p);
      p.appendChild(errorBox('Não foi possível carregar o relatório de uso.', e.message, loadUso));
    } finally {
      if (S.uso.ctrl === ctrl) S.ui.panelUso.removeAttribute('aria-busy');
    }
  }

  function setFilter(patch) {
    Object.assign(S.uso.filters, patch);
    loadUso();
  }

  function renderUsoSkeleton() {
    const p = S.ui.panelUso;
    clear(p);
    const box = el('div', { class: 'cva-stack', role: 'status', 'aria-busy': 'true', 'aria-label': 'Carregando relatório' }, [
      el('div', { class: 'cva-skel', style: { width: '60%', height: '38px' } }),
      el('div', { class: 'cva-cards' }, [0, 1, 2].map(() => el('div', { class: 'cva-card cva-skel-card' }, [
        el('div', { class: 'cva-skel', style: { width: '50%', height: '14px' } }),
        el('div', { class: 'cva-skel', style: { width: '35%', height: '28px' } }),
        el('div', { class: 'cva-skel', style: { width: '100%', height: '30px' } }),
      ]))),
      el('div', { class: 'cva-section cva-skel-card' }, [el('div', { class: 'cva-skel', style: { width: '100%', height: '200px' } })]),
    ]);
    p.appendChild(box);
  }

  function renderUso() {
    const p = S.ui.panelUso, d = S.uso.data || {}, f = S.uso.filters;
    const prevFocus = document.activeElement && p.contains(document.activeElement) ? document.activeElement.getAttribute('data-k') : null;
    hideTip();
    clear(p);
    const filtered = !!(f.user || f.ai || f.feature);
    const totals = d.totals || {};
    const noData = !(Number(totals.total) > 0);
    const stack = el('div', { class: 'cva-stack' });

    stack.appendChild(buildFilters(d));
    stack.appendChild(el('div', { class: 'cva-scope', text: usageScope(f, d.users, d.range) }));

    if (noData && !filtered) {
      stack.appendChild(el('div', { class: 'cva-section cva-state cva-empty' }, [
        el('strong', { class: 'cva-state-title', text: 'Ainda não há uso registrado neste período.' }),
        el('span', { class: 'cva-muted', text: 'Os números aparecem aqui assim que alguém gerar um carrossel, uma legenda, uma imagem ou uma transcrição.' }),
      ]));
    } else {
      stack.appendChild(buildCards(d));
      stack.appendChild(buildChartSection(d, noData));
      stack.appendChild(buildPeople(d, noData));
    }
    stack.appendChild(buildMonth(d));
    stack.appendChild(el('p', { class: 'cva-foot', text: 'Uso = cada vez que uma IA é chamada: gerar um carrossel, uma legenda, uma imagem, uma transcrição. O custo é estimado com os preços definidos em Conexões e prompts.' }));
    p.appendChild(stack);
    if (prevFocus) { const n = p.querySelector('[data-k="' + prevFocus + '"]'); if (n) n.focus(); }
  }

  function buildFilters(d) {
    const f = S.uso.filters;
    const seg = el('div', { class: 'cva-seg', role: 'radiogroup', 'aria-label': 'Período' });
    [7, 30, 90].forEach(n => {
      const a = f.dias === n;
      seg.appendChild(el('button', { type: 'button', role: 'radio', class: 'cva-seg-btn' + (a ? ' is-active' : ''), 'data-k': 'dias-' + n,
        'aria-checked': a ? 'true' : 'false', tabindex: a ? '0' : '-1', text: n + ' dias',
        on: { click: () => { if (f.dias !== n) setFilter({ dias: n }); },
          keydown: e => radioKeys(e, [7, 30, 90], f.dias, v => setFilter({ dias: v })) } }));
    });
    const users = Array.isArray(d.users) ? d.users : [];
    const selUser = el('select', { class: 'cva-input is-filter', 'aria-label': 'Pessoa', 'data-k': 'user',
      on: { change: e => setFilter({ user: e.target.value }) } },
    [el('option', { value: '', text: 'Todas as pessoas' })].concat(users.map(u => el('option', { value: String(u.id), text: u.label || u.id }))));
    selUser.value = f.user;
    const selAi = el('select', { class: 'cva-input is-filter', 'aria-label': 'Tipo de IA', 'data-k': 'ai',
      on: { change: e => {
        const ai = e.target.value;
        const feats = featureOptions(d.features, ai);
        setFilter({ ai: ai, feature: f.feature && feats.indexOf(f.feature) < 0 ? '' : f.feature });
      } } },
    [['', 'Todas as IAs'], ['text', 'IA de texto'], ['image', 'IA de imagens'], ['transcribe', 'Transcrição']].map(([v, l]) => el('option', { value: v, text: l })));
    selAi.value = f.ai;
    const feats = featureOptions(d.features, f.ai);
    if (f.feature && feats.indexOf(f.feature) < 0) feats.unshift(f.feature);
    const selFeat = el('select', { class: 'cva-input is-filter', 'aria-label': 'Recurso', 'data-k': 'feature',
      on: { change: e => setFilter({ feature: e.target.value }) } },
    [el('option', { value: '', text: 'Todos os recursos' })].concat(feats.map(x => el('option', { value: x, text: x }))));
    selFeat.value = f.feature;
    const row = el('div', { class: 'cva-filters' }, [seg, selUser, selAi, selFeat]);
    if (f.user || f.ai || f.feature) {
      row.appendChild(el('button', { type: 'button', class: 'cva-link is-lg', 'data-k': 'clear', text: 'Limpar filtros',
        on: { click: () => setFilter({ user: '', ai: '', feature: '' }) } }));
    }
    return row;
  }

  function buildCards(d) {
    const f = S.uso.filters, cards = d.cards || {};
    return el('div', { class: 'cva-cards' }, BLOCKS.map(ai => {
      const c = cards[ai] || {};
      const off = f.ai && f.ai !== ai;
      const vol = ai === 'text' ? formatTokens(c.units) : formatInt(c.units);
      const free = ai === 'transcribe' && (c.free || false);
      const prov = [c.provider_label, c.model].filter(Boolean).join(' · ');
      return el('section', { class: 'cva-card' + (off ? ' is-off' : ''), 'aria-label': AI_NAME[ai] }, [
        el('div', { class: 'cva-card-head' }, [
          el('span', { class: 'cva-card-title' }, [el('span', { class: 'cva-sw', style: { background: 'var(' + SERIES_VAR[ai] + ')' }, 'aria-hidden': 'true' }), el('strong', { text: AI_NAME[ai] })]),
          prov ? el('span', { class: 'cva-card-prov', text: prov }) : null,
        ]),
        el('div', { class: 'cva-card-big' }, [el('strong', { text: formatInt(c.uses) }), el('span', { text: Number(c.uses) === 1 ? 'uso' : 'usos' })]),
        el('div', { class: 'cva-card-foot' }, [
          el('div', null, [el('span', { text: ({ text: 'Tokens', image: 'Imagens geradas', transcribe: 'Minutos transcritos' })[ai] }), el('strong', { text: vol })]),
          el('div', null, [el('span', { text: 'Custo estimado' }), el('strong', { text: free ? 'Sem custo' : formatBRL(c.cost) })]),
        ]),
      ]);
    }));
  }

  // ── Gráfico ────────────────────────────────────────────────
  function buildChartSection(d, noData) {
    const f = S.uso.filters;
    const bucket = (d.range && d.range.bucket) || (f.dias >= 90 ? 'week' : 'day');
    const series = Array.isArray(d.series) ? d.series : [];
    const totals = d.totals || {};
    const shown = BLOCKS.filter(k => !f.ai || f.ai === k);
    const sec = el('section', { class: 'cva-section cva-chart-sec', 'aria-labelledby': 'cva-h-chart' });
    sec.appendChild(el('div', { class: 'cva-chart-head' }, [
      el('h3', { class: 'cva-h2', id: 'cva-h-chart', text: bucket === 'week' ? 'Usos por semana' : 'Usos por dia' }),
      el('span', { class: 'cva-muted', text: formatInt(totals.total) + ' usos · custo estimado ' + formatBRL(totals.cost) }),
    ]));
    sec.appendChild(el('div', { class: 'cva-legend' }, shown.map(ai => el('span', null, [
      el('span', { class: 'cva-sw', style: { background: 'var(' + SERIES_VAR[ai] + ')' }, 'aria-hidden': 'true' }), AI_NAME[ai]]))));

    const host = el('div', { class: 'cva-chart', 'data-k': 'chart' });
    sec.appendChild(host);
    S.chart.data = { series, bucket, shown, dias: f.dias, rangeTo: d.range && d.range.to, noData };
    S.chart.host = host;
    requestAnimationFrame(() => drawChart());
    if (S.chart.ro) S.chart.ro.disconnect();
    if (typeof ResizeObserver === 'function') {
      let lastW = 0;
      S.chart.ro = new ResizeObserver(entries => {
        const w = Math.round(entries[0].contentRect.width);
        if (w && w !== lastW) { lastW = w; drawChart(); }
      });
      S.chart.ro.observe(host);
    }
    sec.appendChild(el('span', { class: 'cva-hint', text: bucket === 'week'
      ? 'Em 90 dias, cada barra soma uma semana. Passe o mouse ou use as setas do teclado para ver os números.'
      : 'Passe o mouse numa barra (ou use as setas do teclado) para ver os números do dia.' }));
    if (!noData) sec.appendChild(buildTable(d, bucket, series, totals));
    return sec;
  }

  function drawChart() {
    const host = S.chart.host, cd = S.chart.data;
    if (!host || !cd || !host.isConnected) return;
    const keepFocus = host.contains(document.activeElement);
    clear(host);
    const W = Math.max(260, Math.round(host.clientWidth || 600));
    const H = 196, top = 8, plotH = 160, left = 30, right = 4, base = top + plotH;
    const series = cd.series, n = series.length;
    const totalOf = s => cd.shown.reduce((a, k) => a + (Number(s[k]) || 0), 0);
    const sc = niceScale(Math.max(0, ...series.map(totalOf)));
    const plotW = W - left - right;
    const gap = cd.dias <= 7 ? 14 : cd.dias <= 30 ? 4 : 8;
    const bw = n ? Math.max(2, (plotW - gap * (n - 1)) / n) : 0;
    const g = svg('svg', { class: 'cva-svg', viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'group',
      'aria-label': 'Gráfico de barras empilhadas: usos por ' + (cd.bucket === 'week' ? 'semana' : 'dia') + '. Use as setas para percorrer.' });
    // grade e eixo Y
    [[sc.max, top], [sc.mid, top + plotH / 2], [0, base]].forEach(([v, y], i) => {
      g.appendChild(svg('line', { x1: left, x2: W - right, y1: y + 0.5, y2: y + 0.5, class: i === 2 ? 'cva-axis' : 'cva-grid' }));
      g.appendChild(svg('text', { x: left - 6, y: y + 4, 'text-anchor': 'end', class: 'cva-ytick' }, [formatInt(v)]));
    });
    const bars = [], labels = [];
    series.forEach((s, i) => {
      const x = left + i * (bw + gap);
      const tip = tipText(s, cd.bucket, cd.rangeTo, S.uso.filters.ai);
      const grp = svg('g', { class: 'cva-bar', tabindex: i === (S.chart.focus >= 0 && S.chart.focus < n ? S.chart.focus : n - 1) ? '0' : '-1',
        role: 'img', 'aria-label': tip, 'data-i': String(i) });
      grp.appendChild(svg('rect', { x: x - gap / 2, y: top, width: bw + gap, height: plotH, class: 'cva-bar-hit' }));
      let y = base;
      cd.shown.forEach(k => {
        const v = Number(s[k]) || 0;
        if (!v) return;
        const h = v / sc.max * plotH;
        y -= h;
        grp.appendChild(svg('rect', { x: x, y: y, width: bw, height: h, style: 'fill: var(' + SERIES_VAR[k] + ')' }));
      });
      grp.appendChild(svg('rect', { x: x - 1, y: top, width: bw + 2, height: plotH, class: 'cva-bar-focus' }));
      grp.setAttribute('data-top', String(Math.round(Math.min(y, base - 2))));
      const lbl = chartLabel(s.key, i, n, cd.dias, s.label);
      if (lbl) labels.push({ i: i, x: x, lbl: lbl });
      const show = () => showTip(grp, tip);
      grp.addEventListener('mouseenter', show);
      grp.addEventListener('mouseleave', hideTip);
      grp.addEventListener('focus', () => { S.chart.focus = i; show(); });
      grp.addEventListener('blur', hideTip);
      grp.addEventListener('keydown', e => {
        let j = i;
        if (e.key === 'ArrowRight') j = Math.min(n - 1, i + 1);
        else if (e.key === 'ArrowLeft') j = Math.max(0, i - 1);
        else if (e.key === 'Home') j = 0;
        else if (e.key === 'End') j = n - 1;
        else return;
        e.preventDefault();
        bars[i].setAttribute('tabindex', '-1');
        bars[j].setAttribute('tabindex', '0');
        bars[j].focus();
      });
      bars.push(grp);
      g.appendChild(grp);
    });
    // Rótulos de data: da direita para a esquerda, pulando os que encostariam no vizinho (tela estreita).
    let minRight = Infinity;
    labels.reverse().forEach(L => {
      const w = L.lbl.length * 6.4;
      const anchor = L.i === n - 1 && n > 1 ? 'end' : L.i === 0 ? 'start' : 'middle';
      const tx = anchor === 'end' ? L.x + bw : anchor === 'start' ? L.x : L.x + bw / 2;
      const right = anchor === 'end' ? tx : anchor === 'start' ? tx + w : tx + w / 2;
      if (right > minRight - 6) return;
      minRight = anchor === 'end' ? tx - w : anchor === 'start' ? tx : tx - w / 2;
      g.appendChild(svg('line', { x1: L.x + bw / 2, x2: L.x + bw / 2, y1: base + 1, y2: base + 5, class: 'cva-axis' }));
      g.appendChild(svg('text', { x: tx, y: base + 18, 'text-anchor': anchor, class: 'cva-xtick' }, [L.lbl]));
    });
    host.appendChild(g);
    if (cd.noData) host.appendChild(el('div', { class: 'cva-chart-empty', text: 'Nenhum uso com esses filtros.' }));
    S.chart.tip = el('div', { class: 'cva-tip', role: 'tooltip', hidden: true });
    host.appendChild(S.chart.tip);
    if (keepFocus) { const b = bars[S.chart.focus] || bars[n - 1]; if (b) b.focus(); }
  }

  function showTip(grp, text) {
    const tip = S.chart.tip, host = S.chart.host;
    if (!tip || !host) return;
    tip.textContent = text;
    tip.hidden = false;
    const hr = host.getBoundingClientRect(), br = grp.getBoundingClientRect();
    const tw = tip.offsetWidth;
    let x = br.left - hr.left + br.width / 2 - tw / 2;
    x = Math.max(0, Math.min(x, hr.width - tw));
    tip.style.left = x + 'px';
    tip.style.top = Math.max(0, (Number(grp.getAttribute('data-top')) || 0) - 8) + 'px';
  }
  function hideTip() { if (S.chart.tip) S.chart.tip.hidden = true; }

  function buildTable(d, bucket, series, totals) {
    const f = S.uso.filters;
    const dash = (v, k) => (f.ai && f.ai !== k ? '—' : formatInt(v));
    const head = el('tr', null, [
      el('th', { scope: 'col', class: 'is-label', text: bucket === 'week' ? 'Semana' : 'Dia' }),
    ].concat(BLOCKS.map(k => el('th', { scope: 'col', class: 'is-num' + (f.ai && f.ai !== k ? ' is-off' : '') }, [
      el('span', { class: 'cva-sw is-sm', style: { background: 'var(' + SERIES_VAR[k] + ')' }, 'aria-hidden': 'true' }),
      k === 'transcribe' ? el('abbr', { title: 'Transcrição', text: 'Transcr.' }) : AI_SHORT[k],
    ]))).concat([el('th', { scope: 'col', class: 'is-num', text: 'Total' }), el('th', { scope: 'col', class: 'is-num', text: 'Custo est.' })]));
    const rows = series.slice().reverse().map(s => {
      const t = BLOCKS.filter(k => !f.ai || f.ai === k).reduce((a, k) => a + (Number(s[k]) || 0), 0);
      return el('tr', { class: t ? '' : 'is-zero' }, [
        el('th', { scope: 'row', class: 'is-label', text: rowLabel(s, bucket, d.range && d.range.to) }),
      ].concat(BLOCKS.map(k => el('td', { class: 'is-num', text: dash(s[k], k) }))).concat([
        el('td', { class: 'is-num is-strong', text: formatInt(s.total != null ? s.total : t) }),
        el('td', { class: 'is-num', text: formatBRL(s.cost) }),
      ]));
    });
    const foot = el('tr', null, [el('th', { scope: 'row', class: 'is-label', text: 'Total' })]
      .concat(BLOCKS.map(k => el('td', { class: 'is-num', text: dash(totals[k], k) })))
      .concat([el('td', { class: 'is-num', text: formatInt(totals.total) }), el('td', { class: 'is-num', text: formatBRL(totals.cost) })]));
    return el('div', { class: 'cva-table-wrap', tabindex: '0', role: 'region', 'aria-label': 'Tabela de usos por ' + (bucket === 'week' ? 'semana' : 'dia') }, [
      el('table', { class: 'cva-table' }, [
        el('caption', { class: 'cva-sr', text: 'Usos e custo estimado por ' + (bucket === 'week' ? 'semana' : 'dia') + ', do mais recente ao mais antigo' }),
        el('thead', null, [head]),
        el('tbody', null, rows),
        el('tfoot', null, [foot]),
      ]),
    ]);
  }

  // ── Quem mais usa ──────────────────────────────────────────
  function buildPeople(d, noData) {
    const f = S.uso.filters;
    const people = (Array.isArray(d.people) ? d.people : []).slice().sort((a, b) => (Number(b.total) || 0) - (Number(a.total) || 0));
    const top = Math.max(1, ...people.map(p => Number(p.total) || 0));
    const sec = el('section', { class: 'cva-section is-flush', 'aria-labelledby': 'cva-h-people' }, [
      el('div', { class: 'cva-people-head' }, [
        el('h3', { class: 'cva-h2', id: 'cva-h-people', text: 'Quem mais usa' }),
        el('span', { class: 'cva-muted', text: 'Clique numa pessoa para ver só o uso dela' }),
      ]),
    ]);
    const grid = el('div', { class: 'cva-people', role: 'list' }, [
      el('div', { class: 'cva-people-row is-head', 'aria-hidden': 'true' }, [
        el('span', { text: 'Pessoa' }), el('span', { class: 'is-num', text: 'Texto' }), el('span', { class: 'is-num', text: 'Imagens' }),
        el('span', { class: 'is-num', text: 'Transcrição' }), el('span', { text: 'Total de usos' }), el('span', { class: 'is-num', text: 'Custo estimado' }),
      ]),
    ]);
    people.forEach(p => {
      const a = String(f.user) === String(p.user);
      const name = p.label || p.user;
      grid.appendChild(el('div', { role: 'listitem' }, [el('button', { type: 'button', class: 'cva-people-row' + (a ? ' is-active' : ''), 'aria-pressed': a ? 'true' : 'false',
        'data-k': 'person-' + p.user,
        'aria-label': name + ': ' + formatInt(p.total) + ' usos, ' + formatBRL(p.cost) + (a ? '. Filtro ativo; clique para ver todas as pessoas' : '. Clique para filtrar'),
        on: { click: () => setFilter({ user: a ? '' : String(p.user) }) } }, [
        el('span', { class: 'cva-person' }, [el('span', { class: 'cva-avatar', 'aria-hidden': 'true', text: initials(name) }), el('strong', { text: name })]),
        el('span', { class: 'is-num is-soft', text: f.ai && f.ai !== 'text' ? '—' : formatInt(p.text) }),
        el('span', { class: 'is-num is-soft', text: f.ai && f.ai !== 'image' ? '—' : formatInt(p.image) }),
        el('span', { class: 'is-num is-soft', text: f.ai && f.ai !== 'transcribe' ? '—' : formatInt(p.transcribe) }),
        el('span', { class: 'cva-total' }, [el('strong', { text: formatInt(p.total) }),
          el('span', { class: 'cva-meter', 'aria-hidden': 'true' }, [el('span', { style: { width: ((Number(p.total) || 0) / top * 100) + '%' } })])]),
        el('span', { class: 'is-num is-strong', text: formatBRL(p.cost) }),
      ])]));
    });
    sec.appendChild(el('div', { class: 'cva-x-scroll' }, [grid]));
    if (noData || !people.length) sec.appendChild(el('div', { class: 'cva-people-empty', text: 'Nenhum uso com esses filtros.' }));
    return sec;
  }

  // ── Limite do mês ──────────────────────────────────────────
  function buildMonth(d) {
    const b = d.budget || {};
    const smtp = S.cfg.data ? S.cfg.data.smtp_configured : undefined;
    const st = budgetState(b, smtp);
    const label = b.month_label || '';
    return el('section', { class: 'cva-section cva-month', 'aria-labelledby': 'cva-h-month' }, [
      el('div', { class: 'cva-month-row' }, [
        el('div', { class: 'cva-month-titles' }, [
          el('h3', { class: 'cva-month-title', id: 'cva-h-month', text: 'Limite de gastos' + (label ? ' de ' + label : ' do mês') }),
          el('span', { class: 'cva-muted is-sm', text: 'Soma de todas as pessoas e IAs no mês. Não muda com os filtros acima.' }),
        ]),
        el('div', { class: 'cva-month-val' }, [el('strong', { text: formatBRL(b.spent) }), el('span', { text: 'de ' + formatBRL(b.limit) })]),
        el('button', { type: 'button', class: 'cva-btn is-sm', text: 'Alterar', on: { click: goBudget } }),
      ]),
      el('div', { class: 'cva-meter-lg', role: 'meter', 'aria-valuemin': '0', 'aria-valuemax': String(Number(b.limit) || 0),
        'aria-valuenow': String(Number(b.spent) || 0), 'aria-label': 'Gasto do mês em relação ao limite',
        'aria-valuetext': formatBRL(b.spent) + ' de ' + formatBRL(b.limit) }, [
        el('span', { class: 'cva-meter-fill is-' + st.level, style: { width: st.width + '%' } }),
        el('span', { class: 'cva-meter-mark', title: 'Aviso em ' + (Number(b.alert_at_pct) || 80) + '%', style: { left: st.alertLeft + '%' } }),
      ]),
      el('span', { class: 'cva-month-status' + (st.level !== 'ok' ? ' is-warn' : ''), role: 'status', text: st.status }),
    ]);
  }

  function goBudget() {
    go('cfg');
    const after = () => {
      const sec = document.getElementById('cfg-budget');
      if (!sec) return;
      sec.scrollIntoView({ behavior: 'smooth', block: 'start' });
      const inp = document.getElementById('cva-budget-limit');
      if (inp) setTimeout(() => inp.focus({ preventScroll: true }), 300);
    };
    if (S.cfg.status === 'ready') setTimeout(after, 30);
    else {
      const iv = setInterval(() => { if (S.cfg.status !== 'loading') { clearInterval(iv); after(); } }, 100);
    }
  }

  return Object.assign({ init: init, pure: pure, _state: S }, pure);
})();

if (typeof module !== 'undefined' && module.exports) module.exports = CarAdmin;
