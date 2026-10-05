/*
 * carousel.js — NÚCLEO da aba "Carrosséis" (E1).
 *
 * Aqui só vive o que as telas compartilham: estado global (CarCore), cliente
 * de API (carApi/carConfig), roteamento interno (switchCarouselView), helpers
 * (carEsc, carRelDate, carAssetUrl, carToast) e o registro de módulos.
 *
 * As telas ficam em arquivos próprios, carregados DEPOIS deste, e se registram:
 *     CarCore.register('lista', { mount(root, params, core) {...}, unmount() {...} });
 *   - carousel-lista.js            → 'lista'
 *   - carousel-criar.js            → 'criar'
 *   - carousel-editor.js           → 'editor'
 *   - carousel-editor-panels.js    → painéis Design/IA/Legenda (+ 'share' e score/capas)
 * Contrato do módulo (tudo opcional exceto mount):
 *   mount(root, params, core)  → monta a tela em `root` (pode ser async)
 *   unmount()                  → solta timers, listeners, MediaRecorder etc.
 *   canLeave()                 → false/Promise<false> impede a troca (ex.: salvando)
 *
 * SEGURANÇA: texto de usuário nunca entra por innerHTML sem passar por carEsc().
 * Preferir textContent / createElement.
 */
'use strict';

// ─────────────────────────────────────────────────────────────
//  Estado global
// ─────────────────────────────────────────────────────────────
const CAR_VIEWS = ['lista', 'criar', 'editor', 'share'];
const CAR_VIEW_TITLES = {
  lista:  'Meus carrosséis',
  criar:  'Novo carrossel',
  editor: 'Editor de carrossel',
  share:  'Carrossel compartilhado',
};

const CarCore = window.CarCore = {
  view: null,          // tela ativa: 'lista' | 'criar' | 'editor' | 'share'
  params: {},          // parâmetros da tela ativa ({id} no editor, {token} no share)
  config: null,        // /api/carousel/config (cache; carConfig() preenche)
  modules: {},         // nome → {mount, unmount, canLeave}
  mounted: null,       // nome do módulo realmente montado
  inited: false,
  _configPromise: null,
  _switching: 0,       // contador de trocas: descarta troca atrasada

  /** Registra (ou substitui) o módulo de uma tela. */
  register(name, mod) {
    if (!CAR_VIEWS.includes(name)) throw new Error('Tela desconhecida: ' + name);
    if (!mod || typeof mod.mount !== 'function') throw new Error('Módulo sem mount(): ' + name);
    this.modules[name] = mod;
    // Registrou depois de a tela já estar visível (script carregou tarde): monta agora.
    if (this.view === name && this.mounted !== name) {
      _carMountCurrent(false);
    }
  },
};

// ─────────────────────────────────────────────────────────────
//  Helpers
// ─────────────────────────────────────────────────────────────

/** Escapa para HTML/atributo. Mesma regra do esc() do app.js, mas sem depender dele. */
function carEsc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
    .replace(/`/g, '&#96;');
}

function carToast(msg, type) {
  if (typeof showToast === 'function') showToast(msg, type || '');
  else if (type === 'error') console.error(msg); else console.log(msg);
}

/** URL de um arquivo do carrossel. Com `token`, usa a rota pública de compartilhamento. */
function carAssetUrl(cid, name, token) {
  if (!name) return '';
  const n = encodeURIComponent(name);
  if (token) return '/api/carousel-share/' + encodeURIComponent(token) + '/assets/' + n;
  return '/api/carousel/' + encodeURIComponent(cid) + '/assets/' + n;
}

function _carPad(n) { return String(n).padStart(2, '0'); }

/**
 * Data relativa em PT-BR: 'Hoje, 22:46', 'Ontem, 09:05', '12 mar, 14:30', '12 mar 2025'.
 * Aceita epoch em segundos (o que o servidor grava), epoch em ms ou string ISO.
 */
function carRelDate(value, now) {
  if (value == null || value === '') return '';
  let d;
  if (typeof value === 'number') d = new Date(value < 1e12 ? value * 1000 : value);
  else d = new Date(value);
  if (isNaN(d.getTime())) return '';
  const ref = (now && typeof now.getTime === 'function') ? now : new Date();
  const hhmm = _carPad(d.getHours()) + ':' + _carPad(d.getMinutes());
  const dia = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((dia(ref) - dia(d)) / 86400000);
  if (diff === 0) return 'Hoje, ' + hhmm;
  if (diff === 1) return 'Ontem, ' + hhmm;
  const meses = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
  const base = d.getDate() + ' ' + meses[d.getMonth()];
  if (d.getFullYear() === ref.getFullYear()) return base + ', ' + hhmm;
  return base + ' ' + d.getFullYear();
}

// ─────────────────────────────────────────────────────────────
//  Cliente de API
// ─────────────────────────────────────────────────────────────

class CarApiError extends Error {
  constructor(message, status, detail) {
    super(message);
    this.name = 'CarApiError';
    this.status = status || 0;
    this.detail = detail;
  }
}

const _CAR_PT = {
  'Field required': 'campo obrigatório',
  'field required': 'campo obrigatório',
  'Input should be a valid string': 'texto inválido',
  'Input should be a valid integer': 'número inteiro inválido',
  'Input should be a valid number': 'número inválido',
  'Input should be a valid boolean': 'valor sim/não inválido',
  'Invalid JSON': 'JSON inválido',
};

function _carDetailToText(detail) {
  if (detail == null) return '';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    // 422 do FastAPI/pydantic: [{loc:[...], msg:'...'}]
    const partes = detail.map((it) => {
      if (typeof it === 'string') return it;
      const msg = it && it.msg ? (_CAR_PT[it.msg] || it.msg) : '';
      const campo = it && Array.isArray(it.loc) ? it.loc.filter((x) => x !== 'body').join('.') : '';
      return campo ? campo + ': ' + msg : msg;
    }).filter(Boolean);
    return partes.length ? 'Dados inválidos — ' + partes.join('; ') : '';
  }
  if (typeof detail === 'object') return detail.message || detail.msg || '';
  return String(detail);
}

function _carStatusMessage(status) {
  if (status === 401) return 'Sua sessão expirou. Entre novamente para continuar.';
  if (status === 403) return 'Apenas o administrador pode usar Carrosséis.';
  if (status === 404) return 'Não encontrei o que você pediu — pode ter sido excluído.';
  if (status === 409) return 'Este carrossel foi alterado em outra janela.';
  if (status === 413) return 'O arquivo é grande demais.';
  if (status === 422) return 'Alguns dados estão inválidos. Confira e tente de novo.';
  if (status === 429) return 'Muitas tentativas seguidas. Aguarde um instante.';
  if (status === 503) return 'Este recurso não está disponível agora.';
  if (status >= 500) return 'Erro no servidor. Tente de novo em instantes.';
  return 'Não foi possível concluir a ação.';
}

/**
 * fetch para a API de carrosséis.
 *   carApi('/config')                       → GET  /api/carousel/config
 *   carApi('/api/carousel-share/abc')       → caminho completo (começa com /api/)
 *   carApi('/abc', {method:'PUT', json:{}}) → corpo JSON
 *   carApi('', {method:'POST', form: fd})   → FormData (sem Content-Type: o navegador põe o boundary)
 * opts: method, json, form, signal, headers, blob (devolve Blob), raw (devolve Response).
 * Cookie de sessão vai por credentials 'same-origin'; o CSRF do servidor é por
 * Origin/Referer, que o navegador já envia — igual ao app.js, sem token manual.
 * Em erro lança CarApiError com message em PT-BR (detail do FastAPI quando houver).
 */
async function carApi(path, opts) {
  const o = opts || {};
  const url = /^\/api\//.test(path) ? path : '/api/carousel' + (path || '');
  const init = {
    method: o.method || (o.json !== undefined || o.form ? 'POST' : 'GET'),
    credentials: 'same-origin',
    headers: Object.assign({}, o.headers || {}),
  };
  if (o.signal) init.signal = o.signal;
  if (o.form) {
    init.body = o.form;
  } else if (o.json !== undefined) {
    init.body = JSON.stringify(o.json);
    init.headers['Content-Type'] = 'application/json';
  }
  let res;
  try {
    res = await fetch(url, init);
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new CarApiError('Sem conexão com o servidor. Confira se o app está rodando.', 0, null);
  }
  if (!res.ok) {
    let detail = null;
    try {
      const ct = res.headers.get('content-type') || '';
      if (ct.includes('json')) detail = (await res.json()).detail;
    } catch { /* corpo não-JSON (ex.: página de erro do proxy) */ }
    const texto = _carDetailToText(detail);
    // 401 sempre usa a mensagem de sessão (o detail do middleware vem em inglês/curto).
    const msg = (res.status !== 401 && texto) ? texto : _carStatusMessage(res.status);
    throw new CarApiError(msg, res.status, detail);
  }
  if (o.raw) return res;
  if (o.blob) return res.blob();
  if (res.status === 204) return null;
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('json')) return res.json();
  return res.text();
}

/** GET /api/carousel/config com cache. force=true refaz a consulta. */
function carConfig(force) {
  if (force) CarCore._configPromise = null;
  if (!CarCore._configPromise) {
    CarCore._configPromise = carApi('/config').then((cfg) => {
      CarCore.config = cfg;
      return cfg;
    }).catch((e) => {
      CarCore._configPromise = null;   // não guarda falha: a próxima chamada tenta de novo
      throw e;
    });
  }
  return CarCore._configPromise;
}

// ─────────────────────────────────────────────────────────────
//  Roteamento interno entre as 4 telas
// ─────────────────────────────────────────────────────────────

function _carSection(view) { return document.getElementById('car-view-' + view); }
function _carRoot(view)    { return document.getElementById('car-' + view + '-root'); }

/** Região de aviso para leitores de tela (a troca de tela não recarrega a página). */
function _carAnnounce(msg) {
  const card = document.getElementById('card-carousel');
  if (!card) return;
  let live = document.getElementById('car-live');
  if (!live) {
    live = document.createElement('div');
    live.id = 'car-live';
    live.className = 'car-sr-only';
    live.setAttribute('role', 'status');
    live.setAttribute('aria-live', 'polite');
    card.appendChild(live);
  }
  live.textContent = '';
  setTimeout(() => { live.textContent = msg; }, 30);
}

/** Foco gerenciado: título da tela (data-car-focus) → primeiro foco possível → a própria seção. */
function _carFocusView(view) {
  const sec = _carSection(view);
  if (!sec) return;
  const alvo = sec.querySelector('[data-car-focus]') || sec.querySelector('h1, h2');
  const el = alvo || sec;
  if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
  try { el.focus({ preventScroll: false }); } catch { /* elemento escondido */ }
}

function _carPlaceholder(root, view) {
  // Módulo da tela ainda não registrado (stub): não deixa o painel em branco.
  const p = document.createElement('p');
  p.className = 'car-empty';
  p.setAttribute('data-car-placeholder', '1');
  p.textContent = CAR_VIEW_TITLES[view] + ': esta tela ainda está em construção.';
  root.replaceChildren(p);
}

async function _carUnmountCurrent() {
  const nome = CarCore.mounted;
  if (!nome) return;
  const mod = CarCore.modules[nome];
  CarCore.mounted = null;
  if (mod && typeof mod.unmount === 'function') {
    try { await mod.unmount(); } catch (e) { console.error('carousel unmount', nome, e); }
  }
}

async function _carMountCurrent(moveFocus) {
  const view = CarCore.view;
  const root = _carRoot(view);
  const mod = CarCore.modules[view];
  const sec = _carSection(view);
  if (!root || !sec) return;
  if (!mod) { _carPlaceholder(root, view); if (moveFocus) _carFocusView(view); return; }
  const ticket = CarCore._switching;
  sec.setAttribute('aria-busy', 'true');
  try {
    root.replaceChildren();
    await mod.mount(root, CarCore.params, CarCore);
    if (ticket !== CarCore._switching) return;   // o usuário já foi para outra tela
    CarCore.mounted = view;
  } catch (e) {
    console.error('carousel mount', view, e);
    const msg = document.createElement('p');
    msg.className = 'car-error';
    msg.setAttribute('role', 'alert');
    msg.textContent = 'Não consegui abrir esta tela. ' + (e && e.message ? e.message : '');
    root.replaceChildren(msg);
  } finally {
    sec.removeAttribute('aria-busy');
  }
  if (moveFocus) _carFocusView(view);
}

/**
 * Troca de tela. view: 'lista' | 'criar' | 'editor' | 'share'.
 * params: {id} para o editor, {token} para o share, o que o módulo quiser.
 * Devolve true se trocou, false se foi impedida (canLeave) ou inválida.
 */
async function switchCarouselView(view, params) {
  if (!CAR_VIEWS.includes(view)) view = 'lista';
  params = params || {};
  if (view === 'editor' && !params.id) view = 'lista';
  if (view === 'share' && !params.token) view = 'lista';

  // O módulo atual pode vetar a saída (ex.: salvando alterações).
  const atual = CarCore.mounted && CarCore.modules[CarCore.mounted];
  if (atual && typeof atual.canLeave === 'function') {
    let ok = true;
    try { ok = await atual.canLeave(view, params); } catch { ok = true; }
    if (ok === false) return false;
  }

  CarCore._switching += 1;
  await _carUnmountCurrent();
  const primeira = CarCore.view === null;
  CarCore.view = view;
  CarCore.params = params;

  for (const v of CAR_VIEWS) {
    const sec = _carSection(v);
    if (!sec) continue;
    const ativa = v === view;
    sec.hidden = !ativa;                       // fonte da verdade (atributo hidden)
    if (ativa) sec.setAttribute('aria-label', CAR_VIEW_TITLES[v]);
  }
  const card = document.getElementById('card-carousel');
  if (card) card.dataset.carView = view;

  await _carMountCurrent(!primeira);
  if (!primeira) _carAnnounce(CAR_VIEW_TITLES[view]);
  return true;
}

/** Chamado por switchMainTab('carousel'). Primeira vez abre a lista; depois só recarrega ela se for a ativa. */
function initCarouselTab() {
  const card = document.getElementById('card-carousel');
  if (!card) return;
  if (!CarCore.inited) {
    CarCore.inited = true;
    carConfig().catch(() => { /* a tela mostra o erro quando precisar; aqui só aquece o cache */ });
    switchCarouselView(CarCore.view || 'lista', CarCore.params);
    return;
  }
  // Voltou para a aba: se está na lista, atualiza (outra janela pode ter criado/alterado).
  if (CarCore.view === 'lista') {
    const mod = CarCore.modules.lista;
    if (mod && typeof mod.refresh === 'function') mod.refresh();
  }
}

/**
 * Abre a vista compartilhada (?carrossel=<token>). Vale para QUALQUER papel logado:
 * o admin passa por switchMainTab; a equipe não tem o botão da aba, então
 * mostramos o card diretamente (as rotas /api/carousel-share/* são só leitura).
 */
function openCarouselShare(token) {
  if (typeof _me !== 'undefined' && _me.is_admin && typeof switchMainTab === 'function') {
    CarCore.inited = true;
    switchMainTab('carousel');
  } else {
    document.querySelectorAll('.card[role="tabpanel"]').forEach((c) => {
      c.style.display = c.id === 'card-carousel' ? '' : 'none';
    });
    document.querySelectorAll('#app-sidebar [role="tab"]').forEach((b) => {
      b.setAttribute('aria-selected', 'false');
      b.tabIndex = -1;
    });
    const titulo = document.getElementById('page-title');
    if (titulo) titulo.textContent = 'Carrossel compartilhado';
    CarCore.inited = true;
  }
  return switchCarouselView('share', { token: String(token) });
}

// ─────────────────────────────────────────────────────────────
//  Status em Configurações (SÓ leitura: as chaves ficam no .env)
// ─────────────────────────────────────────────────────────────
async function carouselSettingsStatus() {
  const box = document.getElementById('car-settings-status');
  if (!box) return;
  const linha = (ok, texto) => {
    const row = document.createElement('div');
    row.className = 'car-status-row ' + (ok ? 'is-ok' : 'is-off');
    const mark = document.createElement('span');
    mark.className = 'car-status-mark';
    mark.setAttribute('aria-hidden', 'true');
    mark.textContent = ok ? '✓' : '!';
    const t = document.createElement('span');
    t.textContent = texto;
    row.append(mark, t);
    return row;
  };
  let cfg;
  try {
    cfg = await carConfig(true);
  } catch (e) {
    const p = document.createElement('p');
    p.className = 'car-error';
    p.textContent = 'Não consegui consultar o status: ' + (e && e.message ? e.message : 'erro desconhecido');
    box.replaceChildren(p);
    return;
  }
  const env = ' — adicione %K% ao arquivo .env na pasta do app e reinicie';
  const rows = [
    linha(!!cfg.anthropic, 'Anthropic: ' + (cfg.anthropic ? 'configurada' : 'não configurada' + env.replace('%K%', 'ANTHROPIC_API_KEY'))),
    linha(!!cfg.gamma, 'Gamma (fotos por IA): ' + (cfg.gamma ? 'configurada' : 'não configurada' + env.replace('%K%', 'GAMMA_API_KEY'))),
  ];
  const renderOk = !!(cfg.render && cfg.render.ok);
  const rr = linha(renderOk, 'Exportação de imagens: ' + (renderOk ? 'disponível' : 'indisponível (abra o ego lite)'));
  if (!renderOk && cfg.render && cfg.render.reason) rr.title = String(cfg.render.reason);
  rows.push(rr);
  const dica = document.createElement('p');
  dica.className = 'car-hint';
  dica.textContent = 'As chaves ficam só no arquivo .env — esta tela apenas mostra o status.';
  rows.push(dica);
  box.replaceChildren(...rows);
}

window.CarApiError = CarApiError;
