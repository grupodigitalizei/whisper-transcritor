// ═══════════════════════════════════════════════════════════════
//  common.js — código compartilhado por todas as telas do Whisper Transcritor.
//  Script clássico (sem módulo): as funções e variáveis de topo são globais e
//  usadas por handlers inline (onclick="...") e pelos scripts de cada página.
//  Não declare aqui um nome que também exista em static/js/pages/*.js: duas declarações de topo com o mesmo nome derrubam a
//  página inteira (tests/test_paginas.py confere).
// ═══════════════════════════════════════════════════════════════

// ═══════════════════════════════════════════════════════════════
//  CSRF — embrulho de window.fetch (contrato: docs/PLANO-login-contas.md §8)
// ═══════════════════════════════════════════════════════════════
// O servidor exige o cabeçalho X-WT-CSRF em todo POST/PUT/PATCH/DELETE feito
// com o cookie de sessão. Em vez de lembrar disso em cada um dos ~150 fetch do
// app (carrosséis, vídeos salvos, telas antigas), o embrulho fica AQUI, no topo
// do primeiro script de toda página logada: como os scripts têm `defer`, ele já
// está instalado quando qualquer outro arquivo roda.
//
// O token vem do cookie wt_csrf (legível pelo JS de propósito; o banco guarda
// só o hash). Só vai para a MESMA origem — mandar o token para outro host seria
// entregar de graça o que ele protege.
//
// Se a resposta for 403 de CSRF (token velho: outra aba renovou, ou a sessão
// foi reaberta), pede um token novo em /api/auth/csrf e repete UMA vez — e só
// quando o corpo pode ser reenviado (um stream já foi consumido na primeira ida).
//
// E o 401: qualquer resposta 401 de uma rota /api/ da MESMA origem (menos as de
// /api/auth/, onde 401 é "código errado" do login) quer dizer que a sessão
// caiu — encerrada em outro aparelho, conta desativada pelo admin, senha
// trocada. A tela vai para o login em vez de congelar com dados velhos e um
// toast genérico a cada clique. Vale também para GET (o auto-sync é GET).
// Tudo dentro de uma IIFE: nenhum nome de topo novo (tests/test_paginas.py
// barra nome repetido entre common.js e pages/*.js).
(function () {
  if (typeof window === 'undefined' || typeof window.fetch !== 'function') return;
  if (window.fetch.__wtCsrf) return;            // já instalado (script carregado duas vezes)
  const fetchOriginal = window.fetch.bind(window);
  const SEGUROS = new Set(['GET', 'HEAD', 'OPTIONS']);
  const COOKIE = 'wt_csrf';
  const CABECALHO = 'X-WT-CSRF';

  function lerCookie() {
    const partes = (document.cookie || '').split(';');
    for (const p of partes) {
      const i = p.indexOf('=');
      if (i < 0) continue;
      if (p.slice(0, i).trim() === COOKIE) {
        try { return decodeURIComponent(p.slice(i + 1).trim()); } catch { return p.slice(i + 1).trim(); }
      }
    }
    return '';
  }

  function mesmaOrigem(url) {
    try { return new URL(url, window.location.href).origin === window.location.origin; }
    catch { return false; }
  }

  // Corpos que dá para mandar de novo sem ter guardado nada: o navegador
  // serializa outra vez a partir do mesmo objeto. ReadableStream não entra.
  function reenviavel(corpo) {
    return corpo === undefined || corpo === null || typeof corpo === 'string'
      || (typeof FormData !== 'undefined' && corpo instanceof FormData)
      || (typeof URLSearchParams !== 'undefined' && corpo instanceof URLSearchParams)
      || (typeof Blob !== 'undefined' && corpo instanceof Blob);
  }

  // Monta (input, init) com o cabeçalho. Para Request, o cabeçalho entra via
  // init (o Request original é imutável).
  function comToken(input, init) {
    const token = lerCookie();
    if (!token) return [input, init];
    const ehRequest = typeof Request !== 'undefined' && input instanceof Request;
    const base = (init && init.headers) || (ehRequest ? input.headers : undefined);
    const headers = new Headers(base || {});
    // O cookie é a fonte da verdade: um cabeçalho antigo que o chamador tenha
    // guardado perderia para a renovação.
    headers.set(CABECALHO, token);
    return [input, Object.assign({}, init || {}, { headers })];
  }

  // Um pedido de renovação por vez: várias requisições recusadas juntas
  // (ex.: lote de uploads) esperam a mesma renovação em vez de disparar N.
  let renovando = null;
  function renovar() {
    if (!renovando) {
      renovando = fetchOriginal('/api/auth/csrf', { credentials: 'same-origin', cache: 'no-store' })
        .then(r => r.ok)
        .catch(() => false)
        .finally(() => { setTimeout(() => { renovando = null; }, 0); });
    }
    return renovando;
  }

  async function ehRecusaCsrf(resp) {
    if (!resp || resp.status !== 403) return false;
    try {
      const d = await resp.clone().json();
      return String((d && d.detail) || '').includes('CSRF');
    } catch { return false; }
  }

  // Sessão caiu? Só para /api/ da mesma origem, fora de /api/auth/.
  let saindo = false;
  function sessaoCaiu(resp, url) {
    if (!resp || resp.status !== 401 || saindo) return false;
    let caminho = '';
    try { caminho = new URL(url, window.location.href).pathname; } catch { return false; }
    return caminho.startsWith('/api/') && !caminho.startsWith('/api/auth/');
  }
  function irParaLogin(resp, url) {
    if (sessaoCaiu(resp, url)) {
      saindo = true;
      try { window.location.replace('/login'); } catch { /* sem location: só devolve */ }
    }
    return resp;
  }

  const embrulho = async function (input, init) {
    const ehRequest = typeof Request !== 'undefined' && input instanceof Request;
    const metodo = String((init && init.method) || (ehRequest ? input.method : 'GET')).toUpperCase();
    const url = ehRequest ? input.url : (input instanceof URL ? input.href : String(input));
    if (!mesmaOrigem(url)) return fetchOriginal(input, init);
    if (SEGUROS.has(metodo)) return irParaLogin(await fetchOriginal(input, init), url);

    // Request com corpo: guarda uma cópia ANTES de mandar, senão a repetição
    // encontraria o corpo já consumido.
    const corpoInit = init && 'body' in init ? init.body : undefined;
    const podeRepetir = ehRequest ? !input.bodyUsed : reenviavel(corpoInit);
    const reserva = ehRequest && podeRepetir ? input.clone() : null;

    const enviado = lerCookie();
    const [i1, o1] = comToken(input, init);
    const resp = await fetchOriginal(i1, o1);
    if (!podeRepetir || !(await ehRecusaCsrf(resp))) return irParaLogin(resp, url);
    // Outra requisição já renovou enquanto esta estava no ar: o cookie mudou e
    // basta repetir. Renovar de novo trocaria o token que ELA acabou de usar.
    const atual = lerCookie();
    if (!atual || atual === enviado) {
      if (!(await renovar())) return resp;        // sem sessão: devolve o 403 original
    }
    const [i2, o2] = comToken(reserva || input, init);
    return irParaLogin(await fetchOriginal(i2, o2), url);
  };
  embrulho.__wtCsrf = true;
  window.fetch = embrulho;
})();

let files    = [];     // [{id, file, name, date, dur, status, mode}]

let pendingFiles = []; // File objects queued from input
let _mediaFiles    = [];         // raw list from /api/media-history (last fetch)

let _autoSyncInterval = null;
let _syncFingerprint  = '';

// Quem está logado. Preenchido por loadSession() antes de qualquer render, para
// a tela nunca piscar controles de admin para um funcionário.
// Formato de /api/me: {role, is_admin, usuario: {id, email, nome, iniciais, …} | null,
// modulos, pagina_inicial, precisa_2fa, email_configurado}. `usuario` é null
// só para chave de API (Bearer), que não abre esta tela no navegador.
let _me = { role: null, is_admin: false, usuario: null };

// ═══════════════════════════════════════════════════════════════
//  SESSÃO (conta de administrador x conta da equipe)
// ═══════════════════════════════════════════════════════════════
// O backend já filtra tudo por papel e por módulo — isto aqui só ajusta a
// interface. Uma falha aqui nunca expõe dado privado, no máximo esconde botões.
async function loadSession() {
  try {
    const r = await fetch('/api/me');
    if (r.status === 401) { window.location.replace('/login'); return; }
    _me = await r.json();
  } catch {
    _me = { role: 'public', is_admin: false, usuario: null };  // fail-closed na UI
  }
  // O CSS usa este atributo para esconder tudo que é .admin-only.
  document.body.dataset.role = _me.is_admin ? 'admin' : 'public';

  const u      = _me.usuario || null;
  const avatar = document.getElementById('session-avatar');
  const role   = document.getElementById('session-role');
  const hint   = document.getElementById('session-hint');
  // textContent (nunca innerHTML): o nome é digitado pela própria pessoa.
  if (avatar) avatar.textContent = (u && u.iniciais) || (_me.is_admin ? 'AD' : 'EQ');
  if (role) {
    role.textContent = u ? (u.nome || u.email) : (_me.is_admin ? 'Administrador' : 'Equipe');
    if (u && u.email) role.title = u.email;
  }
  if (hint) hint.textContent = _me.is_admin ? 'Administrador' : 'Equipe';

  // Funcionário: a tela dele JÁ é a área pública, então a faixa de contexto
  // fica fixa no topo e a aba "Públicas" não existe.
  if (!_me.is_admin) {
    _view.visibility = 'all';   // o servidor já mandou só o que é público
    _syncPublicBanner('public-only');
  }
}

async function doLogout() {
  const ok = await showConfirm({
    title: 'Sair da conta',
    message: 'Você vai precisar entrar com e-mail e senha de novo.',
    confirmText: 'Sair',
  });
  if (!ok) return;
  _esquecerLinkDeSenha();
  try { await fetch('/api/auth/logout', { method: 'POST' }); } catch { /* segue pro login */ }
  window.location.replace('/login');
}

// ═══════════════════════════════════════════════════════════════
//  INIT — identidade da página, navegação entre páginas e boot comum
// ═══════════════════════════════════════════════════════════════
// Cada página renderizada pelo servidor traz <body data-page="...">. Enquanto o
// SPA existir, a página única não tem esse atributo e vale 'spa'.
const PAGE_ID = document.body.dataset.page || 'spa';
const PAGE_URLS = {
  'transcricoes':  '/transcricoes',
  'publicas':      '/publicas',
  'biblioteca':    '/biblioteca',
  'download':      '/download',
  'assinaturas':   '/assinaturas',
  'redes-sociais': '/redes-sociais',
  'armazenamento': '/armazenamento',
  'comprimir':     '/comprimir',
  'enviar':        '/enviar',
  'integracoes':   '/integracoes',
  'carrosseis':    '/carrosseis',
  'videos-salvos': '/videos-salvos',
  'conta':         '/conta',
  'usuarios':      '/admin/usuarios',
  'roteiros': '/roteiros',
  'configuracoes': '/configuracoes',
  'config-roteiros': '/configuracoes/roteiros',
  'admin-ia':      '/admin/ia',
};
// Cada página define window.PAGE_INIT = async () => {...} no seu próprio .js;
// o bootCommon chama depois de sessão, histórico, pastas e polls.
window.PAGE_INIT = null;

// Navega para outra página. params vira query string (valores vazios saem).
// Página -> módulo que a abre (contas.modulos). As outras são do admin ou de todos.
const _PAGINA_MODULO = {
  'transcricoes': 'transcricoes', 'biblioteca': 'biblioteca', 'download': 'download',
  'carrosseis': 'carrosseis', 'videos-salvos': 'videos-salvos', 'roteiros': 'roteiros',
};
// Os mesmos nomes do menu e da tela Usuários (contas.modulos.CATALOGO; um teste confere).
const _ROTULO_MODULO = {
  'transcricoes': 'Transcrições', 'biblioteca': 'Repositório de Mídia', 'download': 'Download Avançado',
  'carrosseis': 'Carrosséis', 'videos-salvos': 'Biblioteca de conhecimento', 'roteiros': 'Roteiros',
};

// A conta tem o módulo? O servidor é quem decide (e recusa); isto só evita a
// interface mandar a pessoa para uma tela que devolve 303 para a inicial. Admin
// tem todos; sem a lista (falha no /api/me), não esconde nada.
function temModulo(chave) {
  if (_me.is_admin || !chave) return true;
  if (!Array.isArray(_me.modulos)) return true;
  return _me.modulos.includes(chave);
}
function podeAbrirPagina(id) { return temModulo(_PAGINA_MODULO[id]); }

// Navega para a página com o toast que sobrevive à navegação; se a conta não
// tem o módulo dela, fica aqui e mostra o toast já com o aviso de onde a coisa foi parar.
function irParaPaginaComAviso(id, msg, tipo = '', params) {
  if (podeAbrirPagina(id)) {
    if (msg) flashToast(msg, tipo);
    goToPage(id, params);
    return true;
  }
  const rot = _ROTULO_MODULO[_PAGINA_MODULO[id]] || id;
  showToast(`${msg ? msg + ' ' : ''}O resultado fica em ${rot}, que não está liberada para a sua conta — peça acesso ao administrador.`,
            tipo === 'success' ? '' : tipo);
  return false;
}

function goToPage(id, params) {
  const base = PAGE_URLS[id];
  if (!base) return;
  if (!podeAbrirPagina(id)) {
    const rot = _ROTULO_MODULO[_PAGINA_MODULO[id]] || id;
    showToast(`${rot} não está liberada para a sua conta.`, 'error');
    return;
  }
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v !== undefined && v !== null && v !== '') qs.set(k, v);
  }
  const q = qs.toString();
  window.location.href = base + (q ? '?' + q : '');
}

// Toast que sobrevive a uma navegação: grava e a próxima página mostra no boot.
function flashToast(msg, type = '') {
  try { sessionStorage.setItem('wt:flash', JSON.stringify({ msg, type })); } catch { /* sem storage: some */ }
}
function _showFlashToast() {
  let raw = null;
  try { raw = sessionStorage.getItem('wt:flash'); sessionStorage.removeItem('wt:flash'); } catch { return; }
  if (!raw) return;
  try {
    const { msg, type } = JSON.parse(raw);
    if (msg) showToast(msg, type || '');
  } catch { /* ignora lixo */ }
}

// Envios em andamento (upload de arquivo, lote, compressão): navegar no meio
// aborta o POST. O beforeunload pede confirmação enquanto o contador > 0.
let _uploadsEmAndamento = 0;
function _uploadStart() { _uploadsEmAndamento++; }
function _uploadEnd()   { _uploadsEmAndamento = Math.max(0, _uploadsEmAndamento - 1); }
window.addEventListener('beforeunload', (e) => {
  if (_uploadsEmAndamento > 0) {
    e.preventDefault();
    e.returnValue = '';
  }
});

// O passe de convite/recuperação que a tela de senha nova guarda na aba
// (auth.js, chave 'wt:redefinir'). Entrou no app ou saiu da conta: ele não tem
// mais o que fazer aqui, e deixá-lo reabria o formulário num Voltar.
function _esquecerLinkDeSenha() {
  try { sessionStorage.removeItem('wt:redefinir'); } catch { /* sem storage */ }
}

async function bootCommon() {
  _esquecerLinkDeSenha();
  await loadSession();   // define o papel ANTES do primeiro render
  // Lê busca/filtros/ordenação da URL antes de qualquer render, senão a tela
  // pisca o estado padrão e só depois aplica o que o link pedia.
  if (typeof _hydrateViewFromUrl === 'function') _hydrateViewFromUrl();
  await Promise.all([loadHistory(), loadStats(), loadFolders()]);
  await resumeActivePolling();
  startAutoSync();
  // Os dois avisos abaixo são de manutenção da máquina (faxina de disco e versão
  // do yt-dlp) e os endpoints são só do admin — nem chamamos como funcionário.
  if (_me.is_admin) {
    // Non-blocking — banner appears later if there are old media files to clean
    checkOldMediaCleanup();
    // Non-blocking — banner appears later if yt-dlp is outdated (may fail silently offline)
    checkYtdlpOutdated();
  }
  // Re-check periodically and whenever the tab regains focus — a tab left
  // open for hours would otherwise show a stale "outdated" banner forever
  // (or keep hiding a real one) since the very first page load.
  if (_me.is_admin) {
    setInterval(checkYtdlpOutdated, 30 * 60 * 1000);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) checkYtdlpOutdated();
    });
  }
  if (typeof PAGE_INIT === 'function') await PAGE_INIT();
  enhanceSelects();
  _showFlashToast();
}
// Os scripts têm defer: este listener é registrado antes do DOMContentLoaded e
// roda depois que common.js e o script da página já foram executados.
document.addEventListener('DOMContentLoaded', bootCommon);

async function resumeActivePolling() {
  try {
    // 1. Ask server which tasks are still alive in memory
    const res   = await fetch('/api/active-tasks');
    const tasks = await res.json(); // { task_id: {status, filename, ...} }

    // 2. Reset items stuck as queued/processing whose task is gone (server restart)
    // Só uma vez por sessão do navegador (sessionStorage): com várias páginas,
    // rodar a cada carregamento marcaria como erro uma entrada "queued" gravada
    // um instante antes de o task_id existir.
    let jaResetou = false;
    try { jaResetou = !!sessionStorage.getItem('wt:reset-stale'); } catch { /* sem storage */ }
    if (!jaResetou) {
      try { sessionStorage.setItem('wt:reset-stale', '1'); } catch { /* sem storage */ }
      const resetRes = await fetch('/api/reset-stale', { method: 'POST' });
      const resetData = await resetRes.json();
      if (resetData.reset > 0) {
        // Reload history to pick up newly "error" items
        await loadHistory();
      }
    }

    // 3. Resume polling for any tasks that are still alive
    for (const [task_id, task] of Object.entries(tasks)) {
      const filename = task.filename || task.name;
      if (!filename || _activePolls[task_id]) continue;
      pollProgressForRow(task_id, filename);
    }
  } catch { /* server may not have active tasks */ }
}

// ─── helpers ─────────────────────────────────────────────────
function _historyToFiles(data) {
  // Carry over live progress (%) and phase from the current in-memory list so a
  // history refresh mid-transcription doesn't drop what's being displayed.
  const prev = new Map((files || []).map(f => [f.file, {
    _progress: f._progress, _phase: f._phase, _phaseProgress: f._phaseProgress,
  }]));
  return data.map(h => {
    const carried = prev.get(h.file) || {};
    return {
      id:      h.file,
      file:    h.file,
      name:    h.name || h.file.replace(/\.[^.]+$/, ''),
      date:    h.date    || '—',
      dur:     h.duration || '—',
      dur_secs: h.duration_secs || 0,
      status:  h.status   || 'done',
      mode:    h.mode     || 'turbo',
      lang:    h.lang     || '',
      words:   h.words    || 0,
      error:   h.error    || null,
      task_id: h.task_id  || null,
      folder:  h.folder   || '',
      queued_at:      h.queued_at      || 0,
      started_at:     h.started_at     || null,
      completed_at:   h.completed_at   || null,
      processing_secs: h.processing_secs || null,
      source:         h.source         || 'upload',  // 'upload' | 'url'
      url:            h.url            || null,       // original link (yt-dlp), if any
      has_original:   h.has_original !== false,      // default true if backend omits
      // 'public' = está na Área Pública. O backend sempre manda o campo
      // normalizado; o fallback cobre uma resposta antiga em cache.
      visibility:     h.visibility === 'public' ? 'public' : 'private',
      // Capa/legendas/metadados que vieram no download desta mídia — os mesmos
      // que a Biblioteca mostra. Sem carregar aqui, a aba não teria como
      // oferecer o que o outro lado oferece.
      extras:         Array.isArray(h.extras) ? h.extras : [],
      _progress:      carried._progress,
      _phase:         carried._phase,
      _phaseProgress: carried._phaseProgress,
    };
  });
}

function _makeFingerprint(data) {
  return data.map(h => `${h.file}|${h.status}|${h.words}|${h.duration}|${h.visibility || ''}|${h.name || ''}`).join('\n');
}

// Estados de carga da lista: 'loading' | 'ready' | 'error'.
// Governa qual dos 8 estados de tela o usuário vê (skeleton, populado,
// vazio educativo, sem-resultado de busca/filtro, erro com retry).
let _listState = 'loading';

async function loadHistory() {
  const first = _listState === 'loading';
  try {
    const res  = await fetch('/api/history');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    files = _historyToFiles(data);
    _syncFingerprint = _makeFingerprint(data);
    _listState = 'ready';
    if (typeof renderFiles === 'function') renderFiles();
    _renderQueueStat();
  } catch (e) {
    console.error('loadHistory:', e);
    // Só derruba a tela para o estado de erro se ainda não havia dado nenhum.
    // Se já existe lista na tela, uma falha de sync não pode apagá-la.
    _listState = first ? 'error' : 'ready';
    if (typeof renderFiles === 'function') renderFiles();
  }
}

// Totais da fila de transcrição (ETA somado). Usado pelo card "Na fila" do
// topo (todas as telas) e pela caixa de resumo da tabela de Transcrições.
function _queueTotals() {
  // Decompõe pendentes em: já-em-transcrição (ETA real) + na-fila (estimativa).
  // Soma "em série" ÷ concorrência permitida (default 1) — é assim que o lote
  // realmente vai rolar, dado o _transcribe_sem do backend.
  const pending     = files.filter(f => f.status === 'queued' || f.status === 'processing');
  const inProgress  = pending.filter(f => f.status === 'processing');
  const queued      = pending.filter(f => f.status === 'queued');
  const count       = pending.length;

  const now = Date.now() / 1000;
  let inProgressSecs = 0;
  for (const f of inProgress) {
    const est = estimateRemainingSecs(f, now);
    if (est != null) inProgressSecs += est;
  }
  let queuedSecs = 0;
  let queuedUnknown = 0;
  for (const f of queued) {
    const est = estimateRemainingSecs(f, now);
    if (est == null) queuedUnknown++;
    else queuedSecs += est;
  }
  // Concorrência de transcrição (1 por padrão, configurável). Itens em paralelo
  // levam menos wall-clock total — total ≈ tempo_em_curso + soma_fila / N.
  const concurrency = Math.max(1, _settingsCache?.transcribe_concurrent || 1);
  const queueWallClock = queuedSecs / concurrency;
  const totalSecs = inProgressSecs + queueWallClock;
  return { inProgress, queued, count, queuedUnknown, totalSecs };
}

// Stat card "Na fila" no topo.
function _renderQueueStat() {
  const { count, totalSecs } = _queueTotals();
  const statVal = document.getElementById('stat-queue');
  const statSub = document.getElementById('stat-queue-sub');
  if (statVal && statSub) {
    statVal.textContent = count;
    if (count === 0) statSub.textContent = 'nenhuma transcrição pendente';
    else if (totalSecs > 0) statSub.textContent = `~${fmtSecs(totalSecs)} restantes`;
    else statSub.textContent = 'aguardando ou processando';
  }
}

// ─── AUTO-SYNC ───────────────────────────────────────────────
// Keeps the page live — checks for history changes every 5s
// and re-renders only if something actually changed.
let _etaTickInterval = null;
function startAutoSync() {
  if (_autoSyncInterval) return;
  _autoSyncInterval = setInterval(_autoSyncTick, 5000);
  // Lighter tick: only update ETAs (no fetch) every 5s so the remaining
  // time feels "live" while a transcription is running.
  if (!_etaTickInterval) {
    _etaTickInterval = setInterval(() => {
      if (document.hidden) return; // saves DOM work while tab is in background
      const hasActive = files.some(f => f.status === 'queued' || f.status === 'processing');
      if (hasActive) {
        if (typeof _renderQueueSummary === 'function') _renderQueueSummary();
        else _renderQueueStat();
        // Only re-render rows that have an ETA visible (queued/processing)
        // — cheap because we're iterating a small subset.
        for (const f of files) {
          if (f.status !== 'queued' && f.status !== 'processing') continue;
          const tr = document.querySelector(`#files-tbody tr[data-id="${CSS.escape(f.file)}"] .col-status`);
          if (tr) tr.innerHTML = renderStatus(f.status, f);
        }
      }
    }, 5000);
  }
}

async function _autoSyncTick() {
  if (document.hidden) return; // avoid background fetches while user is away
  // Active polls already reload history on done/error — skip to avoid double render
  if (Object.keys(_activePolls).length > 0) return;
  try {
    const res  = await fetch('/api/history');
    const data = await res.json();
    const fp   = _makeFingerprint(data);
    if (fp === _syncFingerprint) return; // nothing changed
    _syncFingerprint = fp;
    files = _historyToFiles(data);
    if (typeof renderFiles === 'function') renderFiles();
    _renderQueueStat();
    loadStats();
    loadFolders(); // counts may have changed
    // Restart polling for any active tasks discovered (e.g. uploaded from another tab)
    files.forEach(f => {
      if ((f.status === 'queued' || f.status === 'processing') && f.task_id && !_activePolls[f.task_id]) {
        pollProgressForRow(f.task_id, f.file);
      }
    });
  } catch { /* network blip — ignore */ }
}

async function loadStats() {
  // Na aba pública os números têm que descrever o recorte publicado, não o
  // acervo inteiro. O /api/stats devolve o total do papel, então esse caso é
  // calculado aqui a partir da lista que já está na memória.
  if (_view.visibility === 'public') { _renderLocalStats(); return; }
  try {
    const res  = await fetch('/api/stats');
    const data = await res.json();
    const c = document.getElementById('stat-count');
    const hr = document.getElementById('stat-hours');
    if (c) c.textContent = data.total ?? '0';
    if (hr) hr.textContent = data.duration || '0m';
  } catch { /* ignore */ }
}

function _renderLocalStats() {
  const scoped = _filterByVisibility(files);
  const secs   = scoped.reduce((acc, f) => acc + (f.dur_secs || 0), 0);
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const c = document.getElementById('stat-count');
  const hr = document.getElementById('stat-hours');
  if (c) c.textContent = scoped.length;
  if (hr) hr.textContent = h ? `${h}h ${m}m` : `${m}m`;
}

// ═══════════════════════════════════════════════════════════════
//  FOCUS TRAP — keeps keyboard navigation inside an open overlay
// ═══════════════════════════════════════════════════════════════
const _FOCUSABLE_SEL = [
  'a[href]', 'button:not([disabled])', 'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])', 'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])', '[contenteditable="true"]'
].join(',');

// Map<overlayEl, {handler, returnFocusEl}>
const _activeTraps = new Map();

function _focusable(root) {
  return Array.from(root.querySelectorAll(_FOCUSABLE_SEL))
    .filter(el => el.offsetParent !== null || el === document.activeElement);
}

// Conta quantos overlays estão abertos, para só liberar o fundo no último.
let _inertDepth = 0;

function _lockBackground() {
  if (_inertDepth++ > 0) return;
  const shell = document.querySelector('.app-shell');
  // `inert` remove o fundo da árvore de acessibilidade E do foco — é o que
  // torna aria-modal="true" verdadeiro. aria-hidden solto não bloqueia Tab.
  if (shell) shell.inert = true;
  // Compensa a largura da barra de rolagem, senão o conteúdo "salta"
  // horizontalmente ao abrir o modal.
  const sw = window.innerWidth - document.documentElement.clientWidth;
  if (sw > 0) document.body.style.paddingRight = sw + 'px';
}

function _unlockBackground() {
  if (--_inertDepth > 0) return;
  _inertDepth = 0;
  const shell = document.querySelector('.app-shell');
  if (shell) shell.inert = false;
  document.body.style.paddingRight = '';
}

function attachFocusTrap(overlayId) {
  const overlay = document.getElementById(overlayId);
  if (!overlay || _activeTraps.has(overlay)) return;
  _lockBackground();
  const returnFocusEl = document.activeElement;
  const handler = (e) => {
    if (e.key !== 'Tab') return;
    const items = _focusable(overlay);
    if (!items.length) { e.preventDefault(); return; }
    const first = items[0], last = items[items.length - 1];
    const active = document.activeElement;
    if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
    // Also recover if focus has somehow escaped the overlay
    else if (!overlay.contains(active)) { e.preventDefault(); first.focus(); }
  };
  overlay.addEventListener('keydown', handler);
  _activeTraps.set(overlay, { handler, returnFocusEl });
}

function detachFocusTrap(overlayId) {
  const overlay = document.getElementById(overlayId);
  if (!overlay) return;
  const entry = _activeTraps.get(overlay);
  if (!entry) return;
  overlay.removeEventListener('keydown', entry.handler);
  _activeTraps.delete(overlay);
  _unlockBackground();
  // Restore focus to whatever triggered the open (skip if it's gone or hidden)
  const r = entry.returnFocusEl;
  if (r && document.contains(r) && r.offsetParent !== null) {
    try { r.focus(); } catch {}
  }
}

// ═══════════════════════════════════════════════════════════════
//  IN-SITE DIALOGS (substituem prompt()/confirm() nativos)
//  Um único modal reutilizável, promise-based. Chamadas:
//    await showConfirm({ title, message, confirmText, cancelText, danger })
//    await showPrompt ({ title, message, initialValue, placeholder,
//                        confirmText, validator })
//    await showChoice ({ title, message, choices: [{ value, label,
//                        description?, danger?, icon? (SVG HTML) }] })
// Todas retornam Promise. Confirm -> true|false, Prompt -> string|null,
// Choice -> value|null (null = cancelado).
// ═══════════════════════════════════════════════════════════════
let _dialogResolver = null; // função que resolve a promise pendente

function _dialogClose(result) {
  const overlay = document.getElementById('dialog-overlay');
  if (!overlay) return;
  overlay.classList.remove('open');
  document.body.style.overflow = '';
  detachFocusTrap('dialog-overlay');
  if (_dialogResolver) {
    const fn = _dialogResolver;
    _dialogResolver = null;
    fn(result);
  }
}

function _dialogCancel() {
  // Decide o valor "cancelado" com base no tipo ativo (armazenado em dataset)
  const overlay = document.getElementById('dialog-overlay');
  const type = overlay?.dataset?.type;
  if (type === 'confirm')      _dialogClose(false);
  else                          _dialogClose(null); // prompt ou choice
}

// Ícones por tipo — ajuda a comunicar intenção visual
const _DIALOG_ICONS = {
  info:    `<circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>`,
  edit:    `<path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/>`,
  folder:  `<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>`,
  warning: `<path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>`,
  danger:  `<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/>`,
};

function _setDialogIcon(kind, color) {
  const svg = document.getElementById('dialog-icon');
  if (!svg) return;
  svg.innerHTML = _DIALOG_ICONS[kind] || _DIALOG_ICONS.info;
  svg.style.color = color || 'var(--blue)';
}

function _showDialog({ type, title, iconKind, iconColor, bodyBuilder, footBuilder }) {
  return new Promise((resolve) => {
    // Se já existe diálogo aberto, força fechar (cancelar) antes de abrir novo.
    if (_dialogResolver) { const prev = _dialogResolver; _dialogResolver = null; prev(null); }
    _dialogResolver = resolve;

    const overlay = document.getElementById('dialog-overlay');
    overlay.dataset.type = type;
    // Ação destrutiva/irreversível usa alertdialog: o leitor de tela anuncia
    // o conteúdo imediatamente em vez de só o título (regra 341).
    overlay.setAttribute('role', type === 'confirm' ? 'alertdialog' : 'dialog');
    document.getElementById('dialog-title').textContent = title || '';

    _setDialogIcon(iconKind || 'info', iconColor);

    // Clear body
    const msg = document.getElementById('dialog-message');
    const inp = document.getElementById('dialog-input');
    const err = document.getElementById('dialog-error');
    const ch  = document.getElementById('dialog-choices');
    msg.textContent = '';
    msg.style.display = 'none';
    inp.style.display = 'none'; inp.classList.remove('invalid'); inp.value = '';
    inp.removeAttribute('aria-invalid');
    inp.setAttribute('aria-describedby', 'dialog-message dialog-error');
    err.style.display = 'none'; err.textContent = '';
    ch.style.display  = 'none'; ch.innerHTML = '';

    bodyBuilder({ msg, inp, err, ch });
    document.getElementById('dialog-foot').innerHTML = '';
    footBuilder(document.getElementById('dialog-foot'));

    overlay.classList.add('open');
    document.body.style.overflow = 'hidden';
    attachFocusTrap('dialog-overlay');

    // Foco: input se houver, senão primeiro botão do footer
    setTimeout(() => {
      if (inp.style.display !== 'none') { inp.focus(); inp.select(); }
      else {
        const firstBtn = document.querySelector('#dialog-foot button, #dialog-choices button');
        if (firstBtn) firstBtn.focus();
      }
    }, 60);
  });
}

// Diálogo informativo com um único botão — para avisos que não pedem
// confirmação/cancelamento, só um "ok, entendi" (ex.: "reinicie o app").
function showAlert({ title = 'Aviso', message = '', confirmText = 'OK', iconKind = 'info' } = {}) {
  return _showDialog({
    type: 'alert',
    title,
    iconKind,
    bodyBuilder: ({ msg }) => {
      msg.textContent = message;
      msg.style.display = 'block';
    },
    footBuilder: (foot) => {
      const ok = document.createElement('button');
      ok.className = 'btn btn-primary-lg';
      ok.style.width = '100%';
      ok.textContent = confirmText;
      ok.onclick = () => _dialogClose(true);
      foot.appendChild(ok);
    }
  });
}

function showConfirm({ title = 'Confirmar', message = '', confirmText = 'Confirmar', cancelText = 'Cancelar', danger = false } = {}) {
  return _showDialog({
    type: 'confirm',
    title,
    iconKind: danger ? 'danger' : 'warning',
    iconColor: danger ? 'var(--red)' : 'var(--blue)',
    bodyBuilder: ({ msg }) => {
      msg.textContent = message;
      msg.style.display = 'block';
    },
    footBuilder: (foot) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;gap:10px;width:100%';
      const ok = document.createElement('button');
      ok.className = danger ? 'btn btn-danger-lg' : 'btn btn-primary-lg';
      ok.style.flex = '1';
      ok.textContent = confirmText;
      ok.onclick = () => _dialogClose(true);
      const cancel = document.createElement('button');
      cancel.className = 'btn btn-secondary-lg';
      cancel.style.flex = '1';
      cancel.textContent = cancelText;
      cancel.onclick = () => _dialogClose(false);
      row.appendChild(cancel);
      row.appendChild(ok);
      foot.appendChild(row);
    }
  });
}

function showPrompt({ title = 'Digite um valor', message = '', initialValue = '', placeholder = '', confirmText = 'Confirmar', cancelText = 'Cancelar', validator = null, iconKind = 'edit' } = {}) {
  return _showDialog({
    type: 'prompt',
    title,
    iconKind,
    bodyBuilder: ({ msg, inp, err }) => {
      if (message) { msg.textContent = message; msg.style.display = 'block'; }
      inp.style.display = 'block';
      inp.value = initialValue;
      inp.placeholder = placeholder || '';
      const doConfirm = () => {
        const val = inp.value;
        if (validator) {
          const errMsg = validator(val);
          if (errMsg) {
            err.textContent = errMsg; err.style.display = 'block';
            inp.classList.add('invalid');
            inp.setAttribute('aria-invalid', 'true');
            inp.focus();
            return;
          }
        }
        _dialogClose(val);
      };
      inp.onkeydown = (e) => {
        if (e.key === 'Enter') { e.preventDefault(); doConfirm(); }
      };
      // Erro já visível: revalida a cada tecla e some assim que ficar válido.
      inp.oninput = () => {
        if (err.style.display === 'none') return;
        if (!validator || !validator(inp.value)) {
          err.style.display = 'none';
          inp.classList.remove('invalid');
          inp.removeAttribute('aria-invalid');
        } else {
          err.textContent = validator(inp.value);
        }
      };
      // Exponha o handler pro footer usar
      inp.dataset._bound = '1';
      inp._confirm = doConfirm;
    },
    footBuilder: (foot) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;gap:10px;width:100%';
      const ok = document.createElement('button');
      ok.className = 'btn btn-primary-lg'; ok.style.flex = '1';
      ok.textContent = confirmText;
      ok.onclick = () => { document.getElementById('dialog-input')._confirm(); };
      const cancel = document.createElement('button');
      cancel.className = 'btn btn-secondary-lg'; cancel.style.flex = '1';
      cancel.textContent = cancelText;
      cancel.onclick = () => _dialogClose(null);
      row.appendChild(cancel);
      row.appendChild(ok);
      foot.appendChild(row);
    }
  });
}

// Multi-select checkbox dialog. `options` is [{ value, label, description?, defaultChecked? }].
// Resolves with an array of chosen values, or null if cancelled.
function showMultiChoice({ title = 'Selecionar', message = '', options = [], confirmText = 'Confirmar', cancelText = 'Cancelar', iconKind = 'folder' } = {}) {
  return _showDialog({
    type: 'multichoice',
    title,
    iconKind,
    bodyBuilder: ({ msg, ch }) => {
      if (message) { msg.textContent = message; msg.style.display = 'block'; }
      ch.style.display = 'flex';
      ch.innerHTML = '';
      options.forEach((o, i) => {
        const lbl = document.createElement('label');
        lbl.className = 'dialog-choice';
        lbl.style.cursor = 'pointer';
        const checked = o.defaultChecked !== false ? 'checked' : '';
        lbl.innerHTML = `
          <input type="checkbox" class="checkbox" data-mc-value="${esc(String(o.value))}" ${checked}
                 style="width:18px;height:18px;flex-shrink:0" />
          <div class="dialog-choice-body">
            <div class="dialog-choice-label">${esc(o.label)}</div>
            ${o.description ? `<div class="dialog-choice-sub">${esc(o.description)}</div>` : ''}
          </div>`;
        ch.appendChild(lbl);
      });
    },
    footBuilder: (foot) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;gap:10px;width:100%';
      const ok = document.createElement('button');
      ok.className = 'btn btn-primary-lg'; ok.style.flex = '1';
      ok.textContent = confirmText;
      ok.onclick = () => {
        const boxes = document.querySelectorAll('#dialog-choices input[type="checkbox"][data-mc-value]');
        const values = Array.from(boxes).filter(b => b.checked).map(b => b.dataset.mcValue);
        _dialogClose(values);
      };
      const cancel = document.createElement('button');
      cancel.className = 'btn btn-secondary-lg'; cancel.style.flex = '1';
      cancel.textContent = cancelText;
      cancel.onclick = () => _dialogClose(null);
      row.appendChild(cancel);
      row.appendChild(ok);
      foot.appendChild(row);
    }
  });
}

function showChoice({ title = 'Selecionar', message = '', choices = [], cancelText = 'Cancelar', iconKind = 'folder' } = {}) {
  return _showDialog({
    type: 'choice',
    title,
    iconKind,
    bodyBuilder: ({ msg, ch }) => {
      if (message) { msg.textContent = message; msg.style.display = 'block'; }
      ch.style.display = 'flex';
      ch.innerHTML = '';
      for (const c of choices) {
        const btn = document.createElement('button');
        btn.className = 'dialog-choice' + (c.danger ? ' danger' : '');
        btn.innerHTML = `
          <div class="dialog-choice-icon">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${c.icon || _DIALOG_ICONS.folder}</svg>
          </div>
          <div class="dialog-choice-body">
            <div class="dialog-choice-label">${esc(c.label)}</div>
            ${c.description ? `<div class="dialog-choice-sub">${esc(c.description)}</div>` : ''}
          </div>`;
        btn.onclick = () => _dialogClose(c.value);
        ch.appendChild(btn);
      }
    },
    footBuilder: (foot) => {
      const cancel = document.createElement('button');
      cancel.className = 'btn btn-secondary-lg'; cancel.style.width = '100%';
      cancel.textContent = cancelText;
      cancel.onclick = () => _dialogClose(null);
      foot.appendChild(cancel);
    }
  });
}

// ═══════════════════════════════════════════════════════════════
//  FOLDERS — tree, CRUD, sidebar
// ═══════════════════════════════════════════════════════════════
// _folders: flat list of {path, count} returned by backend.
// _expandedFolders: Set of paths currently expanded in the tree UI.
let _folders = [];
// Guardado em sessionStorage ('wt:folders-open'): navegar entre páginas não
// fecha a árvore.
const _FOLDERS_OPEN_KEY = 'wt:folders-open';
const _expandedFolders = (() => {
  try {
    const salvo = JSON.parse(sessionStorage.getItem(_FOLDERS_OPEN_KEY) || '[]');
    return new Set(Array.isArray(salvo) ? salvo.filter(x => typeof x === 'string') : []);
  } catch { return new Set(); }
})();
function _saveExpandedFolders() {
  try { sessionStorage.setItem(_FOLDERS_OPEN_KEY, JSON.stringify([..._expandedFolders])); } catch { /* sem storage */ }
}

async function loadFolders() {
  try {
    const res = await fetch('/api/folders');
    _folders = res.ok ? await res.json() : [];
  } catch { _folders = []; }
  // Um erro ao desenhar a árvore não pode abortar o bootCommon (Promise.all) e
  // deixar a página inteira sem carregar.
  try { renderFolderTree(); } catch (e) { console.error('renderFolderTree:', e); }
}

// Build a nested tree from the flat list of paths + counts.
// Also injects items with folder='' into the root "(sem pasta)" bucket for display.
// Na aba "Transcrições Públicas" as contagens do backend (que cobrem o acervo
// inteiro) mentiriam: a pasta apareceria com 26 e a lista com 0. Aqui elas são
// recalculadas a partir da lista já filtrada, incluindo as subpastas.
function _folderCountsForScope() {
  if (_view.visibility !== 'public') return null;
  const scoped = _filterByVisibility(files);
  const counts = new Map();
  for (const f of scoped) {
    const path = f.folder || '';
    if (!path) continue;
    // Propaga para os ancestrais — a contagem de uma pasta inclui as filhas.
    const segs = path.split('/');
    for (let i = 1; i <= segs.length; i++) {
      const anc = segs.slice(0, i).join('/');
      counts.set(anc, (counts.get(anc) || 0) + 1);
    }
  }
  return counts;
}

function _buildFolderTree() {
  // children usa Object.create(null) (sem protótipo): um nome de pasta como
  // __proto__ ou constructor não resolve para Object.prototype nem o polui, o
  // que travava o boot de toda página. O hasOwnProperty vem de Object.prototype
  // via .call por segurança.
  const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const root = { path: '', name: '(raiz)', count: 0, children: Object.create(null) };
  const scopedCounts = _folderCountsForScope();
  for (const f of _folders) {
    const segments = f.path.split('/');
    let node = root;
    let curPath = '';
    for (const seg of segments) {
      curPath = curPath ? `${curPath}/${seg}` : seg;
      if (!has(node.children, seg)) {
        node.children[seg] = { path: curPath, name: seg, count: 0, children: Object.create(null) };
      }
      node = node.children[seg];
    }
    node.count = scopedCounts ? (scopedCounts.get(f.path) || 0) : f.count;
  }
  return root;
}

function renderFolderTree() {
  const container = document.getElementById('folder-tree');
  if (!container) return;
  const tree = _buildFolderTree();

  // In-memory counts for the special "virtual" buckets
  const scopedFiles = _filterByVisibility(files);
  const allCount  = scopedFiles.length;
  const rootCount = scopedFiles.filter(f => !(f.folder || '')).length;

  const html = [];
  html.push(`<ul>`);
  html.push(_renderFolderNodeHTML({
    path: '__all__', name: 'Todas', count: allCount, isVirtual: true
  }));
  html.push(_renderFolderNodeHTML({
    path: '__root__', name: '(sem pasta)', count: rootCount, isVirtual: true
  }));
  // Top-level folders from the tree
  for (const name of Object.keys(tree.children).sort()) {
    html.push(_renderFolderSubtreeHTML(tree.children[name]));
  }
  html.push(`</ul>`);
  container.innerHTML = html.join('');
}

function _renderFolderNodeHTML(node, hasChildren = false) {
  const filterKey = node.isVirtual ? (node.path === '__all__' ? 'all' : '__root__') : node.path;
  const active = _view.folderFilter === filterKey;
  const expanded = hasChildren && _expandedFolders.has(node.path);
  const twist = hasChildren
    ? `<span class="twist" onclick="event.stopPropagation(); toggleFolderExpand('${jsAttr(node.path)}')" aria-hidden="true">▸</span>`
    : `<span class="twist leaf" aria-hidden="true">▸</span>`;
  const icon = node.isVirtual && node.path === '__all__'
    ? `<svg class="ficon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/></svg>`
    : `<svg class="ficon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`;
  const menuBtn = node.isVirtual ? '' :
    `<button type="button" class="folder-menu-btn" aria-label="Ações da pasta" onclick="event.stopPropagation(); folderMenu('${jsAttr(node.path)}', event)">
       <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="19" r="1" fill="currentColor"/></svg>
     </button>`;
  return `
    <li>
      <div class="folder-node ${active ? 'active' : ''} ${expanded ? 'expanded' : ''}"
           role="button" tabindex="0"
           onclick="selectFolder('${jsAttr(filterKey)}')"
           onkeydown="if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); selectFolder('${jsAttr(filterKey)}'); }">
        ${twist}
        ${icon}
        <span class="folder-label" title="${esc(node.name)}">${esc(node.name)}</span>
        <span class="folder-count">${Number(node.count) || 0}</span>
        ${menuBtn}
      </div>
    </li>`;
}

function _renderFolderSubtreeHTML(node) {
  const hasChildren = Object.keys(node.children).length > 0;
  const nodeHTML = _renderFolderNodeHTML(node, hasChildren);
  if (!hasChildren) return nodeHTML;
  const expanded = _expandedFolders.has(node.path);
  const childrenHTML = `<ul class="folder-child-nodes" style="display:${expanded ? 'block' : 'none'}">${Object.keys(node.children).sort().map(n => _renderFolderSubtreeHTML(node.children[n])).join('')}</ul>`;
  // Inject children UL after the node's LI (still inside the parent UL)
  // We wrap nodeHTML+childrenHTML into a single <li> structure:
  return nodeHTML.replace('</li>', childrenHTML + '</li>');
}

function selectFolder(pathOrKey) {
  // Fora da tela de Transcrições (sem a tabela), escolher uma pasta leva até ela.
  if (!document.getElementById('files-tbody')) {
    goToPage('transcricoes', { pasta: pathOrKey === 'all' ? '' : pathOrKey });
    return;
  }
  _view.folderFilter = pathOrKey;
  // Auto-expand ancestors when selecting a nested folder
  if (pathOrKey !== 'all' && pathOrKey !== '__root__' && pathOrKey) {
    const segments = pathOrKey.split('/');
    for (let i = 0; i < segments.length - 1; i++) {
      _expandedFolders.add(segments.slice(0, i + 1).join('/'));
    }
    _saveExpandedFolders();
  }
  closeSidebar();
  renderFolderTree();
  renderFiles();
}

function toggleFolderExpand(path) {
  if (_expandedFolders.has(path)) _expandedFolders.delete(path);
  else _expandedFolders.add(path);
  _saveExpandedFolders();
  renderFolderTree();
}

// Sidebar mobile drawer
function openSidebar() {
  document.getElementById('app-sidebar')?.classList.add('open');
  document.getElementById('sidebar-backdrop')?.classList.add('open');
}
function closeSidebar() {
  document.getElementById('app-sidebar')?.classList.remove('open');
  document.getElementById('sidebar-backdrop')?.classList.remove('open');
}

async function folderMenu(path, ev) {
  const action = await showChoice({
    title: `Pasta "${path}"`,
    message: 'O que você deseja fazer?',
    iconKind: 'folder',
    choices: [
      { value: 'subfolder', label: 'Criar subpasta', description: 'Adiciona uma nova pasta dentro desta',
        icon: `<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/><line x1="12" y1="11" x2="12" y2="17"/><line x1="9" y1="14" x2="15" y2="14"/>` },
      { value: 'rename',    label: 'Renomear pasta',  description: 'Atualiza o nome; descendentes e itens são ajustados',
        icon: _DIALOG_ICONS.edit },
      { value: 'delete',    label: 'Excluir pasta',   description: 'Com opção de mover ou apagar o conteúdo',
        danger: true, icon: _DIALOG_ICONS.danger },
    ]
  });
  if (action === 'subfolder') await promptCreateFolder(path);
  else if (action === 'rename') await promptRenameFolder(path);
  else if (action === 'delete') await promptDeleteFolder(path);
}

async function promptCreateFolder(parentPath) {
  const name = await showPrompt({
    title: parentPath ? 'Nova subpasta' : 'Nova pasta',
    message: parentPath
      ? `A subpasta será criada dentro de "${parentPath}".`
      : 'Digite o nome da nova pasta.',
    placeholder: 'Ex: Projetos 2026',
    confirmText: 'Criar',
    iconKind: 'folder',
    validator: (val) => {
      const v = (val || '').trim();
      if (!v) return 'O nome não pode ficar em branco.';
      if (v.length > 60) return 'Máximo de 60 caracteres por segmento.';
      if (/[\/\\\x00]/.test(v)) return 'O nome não pode conter /, \\ ou caracteres de controle.';
      if (v === '.' || v === '..') return 'Nome inválido.';
      return null;
    }
  });
  if (name === null) return;
  const clean = name.trim();
  if (!clean) return;
  const fullPath = parentPath ? `${parentPath}/${clean}` : clean;
  try {
    const fd = new FormData();
    fd.append('path', fullPath);
    const res = await fetch('/api/folders/create', { method: 'POST', body: fd });
    if (!res.ok) {
      let msg = 'Erro ao criar pasta.';
      try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
      showToast(msg, 'error');
      return;
    }
    // Auto-expand ancestors
    if (parentPath) {
      const segs = parentPath.split('/');
      for (let i = 0; i < segs.length; i++) _expandedFolders.add(segs.slice(0, i + 1).join('/'));
      _saveExpandedFolders();
    }
    await loadFolders();
    showToast(`Pasta "${fullPath}" criada.`, 'success');
  } catch {
    showToast('Erro ao criar pasta.', 'error');
  }
}

async function promptRenameFolder(oldPath) {
  const segments = oldPath.split('/');
  const oldName = segments[segments.length - 1];
  const newName = await showPrompt({
    title: 'Renomear pasta',
    message: `Pasta atual: "${oldPath}"\nDescendentes e itens dentro serão atualizados automaticamente.`,
    initialValue: oldName,
    confirmText: 'Renomear',
    iconKind: 'edit',
    validator: (val) => {
      const v = (val || '').trim();
      if (!v) return 'O nome não pode ficar em branco.';
      if (v.length > 60) return 'Máximo de 60 caracteres.';
      if (/[\/\\\x00]/.test(v)) return 'O nome não pode conter /, \\ ou caracteres de controle.';
      if (v === '.' || v === '..') return 'Nome inválido.';
      return null;
    }
  });
  if (newName === null) return;
  const clean = newName.trim();
  if (!clean || clean === oldName) return;
  const parent = segments.slice(0, -1).join('/');
  const newPath = parent ? `${parent}/${clean}` : clean;
  try {
    const fd = new FormData();
    fd.append('old_path', oldPath);
    fd.append('new_path', newPath);
    const res = await fetch('/api/folders/rename', { method: 'POST', body: fd });
    if (!res.ok) {
      let msg = 'Erro ao renomear pasta.';
      try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
      showToast(msg, 'error');
      return;
    }
    // If we had this folder selected, update filter to the new path
    if (_view.folderFilter === oldPath) _view.folderFilter = newPath;
    else if (_view.folderFilter.startsWith(oldPath + '/')) {
      _view.folderFilter = newPath + _view.folderFilter.slice(oldPath.length);
    }
    await Promise.all([loadFolders(), loadHistory()]);
    showToast(`Renomeada para "${newPath}".`, 'success');
  } catch {
    showToast('Erro ao renomear pasta.', 'error');
  }
}

async function promptDeleteFolder(path) {
  const itemsInside = files.filter(f => (f.folder || '') === path || (f.folder || '').startsWith(path + '/'));
  let cascade = 'move';
  if (itemsInside.length > 0) {
    const parent = path.split('/').slice(0, -1).join('/');
    const parentLabel = parent || '(raiz)';
    const choice = await showChoice({
      title: `Excluir pasta "${path}"`,
      message: `A pasta contém ${itemsInside.length} item(ns). O que fazer com o conteúdo?`,
      iconKind: 'warning',
      choices: [
        { value: 'move',
          label: `Mover para ${parentLabel}`,
          description: 'Os itens são preservados e vão para a pasta-pai.',
          icon: `<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/><polyline points="9 12 12 9 15 12"/><line x1="12" y1="9" x2="12" y2="16"/>` },
        { value: 'delete',
          label: 'Excluir todos os itens',
          description: 'Apaga os arquivos de transcrição do disco. Ação irreversível.',
          danger: true, icon: _DIALOG_ICONS.danger },
      ]
    });
    if (choice === null) return;
    cascade = choice;
  } else {
    const ok = await showConfirm({
      title: 'Excluir pasta vazia',
      message: `Excluir a pasta "${path}"?`,
      confirmText: 'Excluir',
      danger: true
    });
    if (!ok) return;
  }
  try {
    const fd = new FormData();
    fd.append('path', path);
    fd.append('cascade', cascade);
    const res = await fetch('/api/folders/delete', { method: 'POST', body: fd });
    if (!res.ok) {
      let msg = 'Erro ao excluir pasta.';
      try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
      showToast(msg, 'error');
      return;
    }
    // If we had this folder (or descendant) selected, reset filter to parent/all
    if (_view.folderFilter === path || _view.folderFilter.startsWith(path + '/')) {
      const parent = path.split('/').slice(0, -1).join('/');
      _view.folderFilter = parent || 'all';
    }
    await Promise.all([loadFolders(), loadHistory()]);
    showToast('Pasta excluída.', 'success');
  } catch {
    showToast('Erro ao excluir pasta.', 'error');
  }
}

// ───── Folder picker modal (usado pelo "Mover para pasta") ─────
// Target can be a single fileId or an array (bulk move).
let _pickerTargetFileIds = [];
// De qual lista os ids do seletor de pasta vêm: 'files' (Transcrições) ou
// 'media' (Biblioteca). Sem isto o seletor procurava tudo em `files` e não
// achava nada quando aberto da Biblioteca.
let _pickerFonte = 'files';
function _pickerItens() { return _pickerFonte === 'media' ? _mediaFiles : files; }
let _pickerSelected = ''; // '' = raiz

function openFolderPicker(fileIdOrIds, fonte = 'files') {
  const ids = Array.isArray(fileIdOrIds) ? fileIdOrIds : [fileIdOrIds];
  _pickerTargetFileIds = ids;
  _pickerFonte = fonte;
  const lista = _pickerItens();
  const first = ids.length === 1 ? lista.find(x => x.id === ids[0]) : null;
  // Pre-select shared folder if all selected items live in the same folder
  if (ids.length > 1) {
    const folders = ids.map(id => (lista.find(x => x.id === id) || {}).folder || '');
    const allSame = folders.every(f => f === folders[0]);
    _pickerSelected = allSame ? folders[0] : '';
  } else {
    _pickerSelected = first ? (first.folder || '') : '';
  }
  document.getElementById('folder-picker-subtitle').textContent =
    ids.length > 1
      ? `Mover ${ids.length} arquivo(s) para qual pasta?`
      : (first ? `Mover "${first.name}" para qual pasta?` : 'Selecione a pasta de destino:');
  document.getElementById('folder-picker-new').value = '';
  _renderFolderPickerList();
  document.getElementById('folder-picker-overlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  attachFocusTrap('folder-picker-overlay');
  setTimeout(() => document.querySelector('#folder-picker-overlay .modal-close')?.focus(), 50);
}

function closeFolderPicker() {
  document.getElementById('folder-picker-overlay').classList.remove('open');
  document.body.style.overflow = '';
  detachFocusTrap('folder-picker-overlay');
  _pickerTargetFileIds = [];
}

// ═══════════════════════════════════════════════════════════════
//  SETTINGS — concurrency for download + transcribe
// ═══════════════════════════════════════════════════════════════
// Set a <select>'s value, injecting the option first if the saved value isn't
// one of the presets (backend allows any 1–16) — avoids a blank dropdown.
function _setConcurrencyValue(id, val) {
  const sel = document.getElementById(id);
  if (!sel) return;
  const v = String(val);
  if (![...sel.options].some(o => o.value === v)) {
    const opt = document.createElement('option');
    opt.value = v; opt.textContent = v;
    sel.appendChild(opt);
  }
  sel.value = v;
}

// As Configurações deixaram de ser um modal: viraram a aba Geral de Configurações e
// Integrações (/configuracoes). openSettings() continua existindo para os botões antigos
// ("Gerenciar acesso") e só leva até lá.
function openSettings() { goToPage('configuracoes'); }

async function loadSettingsPanel() {
  // Pull current values from backend so the user always sees the live state.
  // The selects already carry sane defaults (3 / 1) via `selected`, so even if
  // this fetch fails the dropdowns are never blank.
  try {
    const r = await fetch('/api/settings');
    if (r.ok) {
      const s = await r.json();
      _settingsCache = s;  // keep ETA wall-clock math in sync with truth
      _setConcurrencyValue('set-download-concurrent',   s.download_concurrent   ?? 3);
      _setConcurrencyValue('set-transcribe-concurrent', s.transcribe_concurrent ?? 1);
      _setConcurrencyValue('set-compress-concurrent',   s.compress_concurrent   ?? 2);
    }
  } catch { /* defaults already selected in DOM */ }
  if (_me.is_admin) _refreshPublicPanel();
  if (_me.is_admin) carouselSettingsStatus();
}

async function saveSettings() {
  const dl = parseInt(document.getElementById('set-download-concurrent').value, 10);
  const tr = parseInt(document.getElementById('set-transcribe-concurrent').value, 10);
  const cp = parseInt(document.getElementById('set-compress-concurrent')?.value || '2', 10);
  if (!(dl >= 1 && dl <= 16) || !(tr >= 1 && tr <= 16) || !(cp >= 1 && cp <= 16)) {
    showToast('Valores devem estar entre 1 e 16.', 'error');
    return;
  }
  const btn = document.getElementById('settings-save-btn');
  if (btn) { btn.disabled = true; btn.textContent = 'Salvando…'; }
  try {
    const fd = new FormData();
    fd.append('download_concurrent',   String(dl));
    fd.append('transcribe_concurrent', String(tr));
    fd.append('compress_concurrent',   String(cp));
    const r = await fetch('/api/settings', { method: 'POST', body: fd });
    if (!r.ok) { showToast('Não foi possível salvar.', 'error'); return; }
    _settingsCache = { download_concurrent: dl, transcribe_concurrent: tr, compress_concurrent: cp };
    showToast('Configurações salvas.', 'success');
    // ETA total agora reflete o novo paralelismo
    if (typeof _renderQueueSummary === 'function') _renderQueueSummary();
    else _renderQueueStat();
  } catch {
    showToast('Erro de rede ao salvar.', 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Salvar paralelismo'; }
  }
}

// ═══════════════════════════════════════════════════════════════
//  ÁREA PÚBLICA — publicar itens e gerenciar o acesso da equipe
// ═══════════════════════════════════════════════════════════════

// Faixa de contexto no topo da tabela. Três estados:
//   'admin-public' → admin na aba Transcrições Públicas
//   'public-only'  → funcionário (a tela dele inteira é a área pública)
//   'none'         → admin na aba normal
function _syncPublicBanner(mode) {
  const box = document.getElementById('public-banner');
  const txt = document.getElementById('public-banner-text');
  if (!box || !txt) return;
  if (mode === 'none') { box.style.display = 'none'; return; }
  box.style.display = 'flex';
  txt.innerHTML = mode === 'public-only'
    ? 'Você está no <strong>acervo compartilhado da equipe</strong>. Tudo que você enviar aqui fica visível para as outras contas da equipe que têm acesso a esta aba.'
    : 'Estes são os itens <strong>visíveis para os funcionários</strong>. O resto do seu acervo continua privado. Para publicar, selecione itens na aba <strong>Transcrições</strong> e clique em <strong>Publicar</strong>.';
}

async function _applyVisibility(fileIds, makePublic) {
  const fd = new FormData();
  fd.append('files', fileIds.join('\n'));
  fd.append('visibility', makePublic ? 'public' : 'private');
  const r = await fetch('/api/visibility', { method: 'POST', body: fd });
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new Error(d.detail || 'Falha ao mudar a visibilidade.');
  }
  return r.json();
}

function _pubMsg(text, kind) {
  const el = document.getElementById('pub-msg');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'pub-msg' + (text ? ' is-' + kind : '');
}

function _refreshPublicPanel() {
  // Antes mostrava também "N funcionários conectados" (sessões da senha
  // compartilhada). Com contas individuais, quem está conectado é assunto da
  // tela Conta > Usuários — aqui fica só o que foi publicado.
  const publicCount = files.filter(f => f.visibility === 'public').length;
  const txt = document.getElementById('pub-stat-text');
  if (txt) {
    txt.textContent =
      `${publicCount} ${publicCount === 1 ? 'transcrição publicada' : 'transcrições publicadas'}`;
  }
  const link = document.getElementById('pub-link');
  if (link) link.value = window.location.origin;
  _pubMsg('', '');
}

async function copyPublicLink() {
  const link = document.getElementById('pub-link');
  if (!link) return;
  try {
    await navigator.clipboard.writeText(link.value);
    showToast('Link copiado.', 'success');
  } catch {
    link.select();
    showToast('Copie manualmente (Cmd+C).', 'error');
  }
}

// A troca das senhas compartilhadas e o "Desconectar todos os funcionários"
// saíram com o login por conta: cada pessoa troca a própria senha em Minha
// conta, e o admin derruba as sessões de alguém em Conta > Usuários.

function _renderFolderPickerList() {
  const list = document.getElementById('folder-picker-list');
  if (!list) return;
  const tree = _buildFolderTree();
  const html = ['<ul>'];
  html.push(_renderPickerItem({ path: '', name: '(raiz)' }));
  for (const name of Object.keys(tree.children).sort()) {
    html.push(_renderPickerSubtree(tree.children[name]));
  }
  html.push('</ul>');
  list.innerHTML = html.join('');
}

function _renderPickerItem(node) {
  const selected = _pickerSelected === node.path;
  return `<li>
    <div class="folder-picker-item ${selected ? 'selected' : ''}"
         onclick="_pickerSelect('${jsAttr(node.path)}')">
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        ${node.path === '' ? '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/>' : '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'}
      </svg>
      ${esc(node.name)}
    </div>
  </li>`;
}

function _renderPickerSubtree(node) {
  let html = _renderPickerItem(node);
  const names = Object.keys(node.children).sort();
  if (names.length) {
    html = html.replace('</li>',
      `<ul>${names.map(n => _renderPickerSubtree(node.children[n])).join('')}</ul></li>`);
  }
  return html;
}

function _pickerSelect(path) {
  _pickerSelected = path;
  _renderFolderPickerList();
}

async function folderPickerCreateNew() {
  const inp = document.getElementById('folder-picker-new');
  const raw = (inp.value || '').trim();
  if (!raw) return;
  try {
    const fd = new FormData();
    fd.append('path', raw);
    const res = await fetch('/api/folders/create', { method: 'POST', body: fd });
    if (!res.ok) {
      let msg = 'Erro ao criar pasta.';
      try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
      showToast(msg, 'error');
      return;
    }
    inp.value = '';
    _pickerSelected = raw;
    await loadFolders();
    _renderFolderPickerList();
  } catch {
    showToast('Erro ao criar pasta.', 'error');
  }
}

async function folderPickerConfirm() {
  if (!_pickerTargetFileIds.length) return;
  const target = _pickerSelected;
  const lista = _pickerItens();
  const targets = _pickerTargetFileIds
    .map(id => lista.find(x => x.id === id))
    .filter(Boolean);
  if (!targets.length) { closeFolderPicker(); return; }

  let ok = 0, failed = 0;
  for (const f of targets) {
    try {
      const fd = new FormData();
      fd.append('filename', f.file);
      fd.append('folder', target);
      const res = await fetch('/api/move-to-folder', { method: 'POST', body: fd });
      if (!res.ok) { failed++; continue; }
      f.folder = target;
      ok++;
    } catch { failed++; }
  }
  closeFolderPicker();
  await loadFolders();
  if (_pickerFonte === 'media') {
    if (typeof loadMedia === 'function') await loadMedia();
  } else {
    if (typeof renderFiles === 'function') renderFiles();
    if (typeof syncBulkBar === 'function') syncBulkBar();
  }
  if (ok && !failed) {
    showToast(
      targets.length > 1
        ? `${ok} arquivo(s) movidos${target ? ` para "${target}"` : ' para a raiz'}.`
        : (target ? `Movido para "${target}".` : 'Removido da pasta.'),
      'success');
  } else if (ok && failed) {
    showToast(`${ok} movido(s), ${failed} falhou(ram).`, 'error');
  } else {
    showToast('Erro ao mover.', 'error');
  }
}

// Cache local das settings — usado pra calcular wall-clock com concorrência.
// Atualizado em loadSettings/openSettings/saveSettings; default conservador (1).
let _settingsCache = { download_concurrent: 1, transcribe_concurrent: 1 };
(async () => {
  try {
    const r = await fetch('/api/settings');
    if (r.ok) _settingsCache = await r.json();
  } catch { /* defaults serve */ }
})();

// ═══════════════════════════════════════════════════════════════
//  RENDER
// ═══════════════════════════════════════════════════════════════
// Escapes for safe insertion into HTML attribute values quoted with double OR single quotes.
// Critical: filenames may contain ' or " — without escaping these, onclick="..(' + name + ')..."
// breaks the attribute and allows JS injection.
function esc(s) {
  return String(s)
    .replace(/&/g,  '&amp;')
    .replace(/</g,  '&lt;')
    .replace(/>/g,  '&gt;')
    .replace(/"/g,  '&quot;')
    .replace(/'/g,  '&#39;')
    .replace(/`/g,  '&#96;');
}

// Escapes a string for safe insertion as a JS string LITERAL inside an HTML attribute
// (e.g. onclick="foo('${jsAttr(name)}')"). Combines JS string escaping with HTML escaping.
function jsAttr(s) {
  return esc(String(s).replace(/\\/g, '\\\\').replace(/'/g, "\\'"));
}

// Status types emitidos pelo backend: queued | processing | done | error.
// (Os antigos 'failed' e 'cancelled' eram código morto — removidos.)
const STATUS_MAP = {
  done:       { label:'Concluído',   cls:'done'       },
  processing: { label:'Processando', cls:'processing'  },
  queued:     { label:'Aguardando',  cls:'queued'      },
  error:      { label:'Erro',        cls:'error'       },
  cancelled:  { label:'Cancelado',   cls:'queued'      },
  paused:     { label:'Pausado',     cls:'queued'      },
};

// ═══════════════════════════════════════════════════════════════
//  VIEW STATE (filtros + ordenação)
// ═══════════════════════════════════════════════════════════════
// Pipeline: files -> search -> statusFilter -> originalFilter -> folderFilter -> sort -> render
const _view = {
  search:       '',
  // 'all'    → tudo que o servidor mandou (aba Transcrições do admin; e a tela
  //            inteira de um funcionário, que já vem filtrada do servidor)
  // 'public' → só os itens publicados (aba Transcrições Públicas do admin)
  visibility:   'all',
  statusFilter: 'all',      // 'all' | 'queued' | 'processing' | 'done' | 'error'
  originalFilter: 'all',    // 'all' | 'available' | 'missing' — arquivo original ainda no disco?
  folderFilter: 'all',      // 'all' | '__root__' | '<folder name>'
  sortKey:      'date',     // 'name' | 'date' | 'mode' | 'status'
  sortDir:      'desc',     // 'asc' | 'desc'
};

// Escopo da aba: na aba "Transcrições Públicas" o admin vê só o que publicou.
// Extraído porque os contadores dos chips e as estatísticas do topo precisam do
// MESMO recorte — senão a aba pública mostraria "1483 arquivos" com 1 linha.
function _filterByVisibility(arr) {
  return _view.visibility === 'public'
    ? arr.filter(f => f.visibility === 'public')
    : arr;
}

// Filtro de pasta (item na pasta OU em qualquer subpasta dela) — extraído pra
// ser reaproveitado nas contagens dos chips (senão elas ficam erradas dentro
// de uma pasta, mostrando o total da biblioteca inteira).
function _filterByFolder(arr) {
  if (_view.folderFilter === 'all') return arr;
  if (_view.folderFilter === '__root__') return arr.filter(f => !(f.folder || ''));
  const wanted = _view.folderFilter;
  const prefix = wanted + '/';
  return arr.filter(f => {
    const fp = f.folder || '';
    return fp === wanted || fp.startsWith(prefix);
  });
}

// ═══════════════════════════════════════════════════════════════
//  TIME ESTIMATION
// ═══════════════════════════════════════════════════════════════
// Per-model rate: seconds of wall-clock processing per second of audio.
// Computed from completed history entries. Returns null if no data for that model.
function _ratePerAudioSec(model) {
  let totalProc = 0, totalAudio = 0;
  for (const f of files) {
    if (f.status !== 'done' || !f.processing_secs || !f.dur_secs) continue;
    if (f.mode !== model) continue;
    totalProc  += f.processing_secs;
    totalAudio += f.dur_secs;
  }
  if (totalAudio <= 0) return null;
  return totalProc / totalAudio;
}

// Fallback: median total processing time for that model (when we don't know
// the audio duration of a queued entry yet). Median, not mean — outliers
// (1 video gigante de 2h) não envenenam o estimate.
function _avgTotalProcessingSecs(model) {
  const samples = files
    .filter(f => f.status === 'done' && f.processing_secs && f.mode === model)
    .map(f => f.processing_secs)
    .sort((a, b) => a - b);
  if (!samples.length) return null;
  // Prefere amostras recentes (últimas 50) — máquina/rede mudam ao longo do tempo
  const recent = samples.length > 50 ? samples.slice(-50) : samples;
  const mid = Math.floor(recent.length / 2);
  return recent.length % 2 ? recent[mid] : (recent[mid - 1] + recent[mid]) / 2;
}

// Estimate remaining seconds for a single entry. Returns null if unknown.
function estimateRemainingSecs(f, nowTs) {
  nowTs = nowTs || (Date.now() / 1000);
  if (f.status === 'done' || f.status === 'error') return 0;

  // Item que já baixou e espera um slot da fila: para efeito de estimativa ele
  // é idêntico a um "queued" — a transcrição ainda não começou, então precisa
  // do tempo cheio. Pular direto para a heurística evita que os cálculos
  // baseados em elapsed abaixo reaproveitem o started_at/progress da fase de
  // DOWNLOAD e produzam uma ETA já vencida. A linha de ETA não aparece na
  // tabela nessa fase (ver renderStatus), mas o resumo da fila no topo somava
  // esse número — e zerar a contribuição subestimaria o total.
  const aguardandoSlot = _WAITING_PHASES.has(f._phase);

  // PREFERRED: derive remaining time from the percentage the user is actually
  // looking at — phase_progress (0–100 of the current phase). The backend
  // sets `started_at` when the transcribe phase starts, so for that phase
  // `elapsed` is genuinely the transcription elapsed time:
  //   remaining ≈ elapsed * (100 - p) / p
  // This makes ETA self-correct to the real machine speed and match the bar.
  if (!aguardandoSlot && f.status === 'processing' && f.started_at && f._phase === 'transcribe'
      && typeof f._phaseProgress === 'number' && f._phaseProgress >= 3) {
    const elapsed = nowTs - f.started_at;
    const p = Math.min(99.5, f._phaseProgress);
    if (elapsed > 0 && p > 0) return Math.max(0, elapsed * (100 - p) / p);
  }
  // Same idea, fallback when only overall progress is known.
  if (!aguardandoSlot && f.status === 'processing' && f.started_at && typeof f._progress === 'number' && f._progress >= 3) {
    const elapsed = nowTs - f.started_at;
    const p = Math.min(99.5, f._progress);
    if (elapsed > 0 && p > 0) return Math.max(0, elapsed * (100 - p) / p);
  }

  // FALLBACK (no usable live progress yet): heuristic from history.
  // duration × rate when known, else the average total processing time.
  const rate = _ratePerAudioSec(f.mode);
  let total = null;
  if (f.dur_secs && rate) total = f.dur_secs * rate;
  else                    total = _avgTotalProcessingSecs(f.mode);
  if (total == null) return null;
  // Aguardando slot: nada do tempo estimado foi consumido ainda (o elapsed que
  // existe é da fase de download), então vale o total cheio, como num "queued".
  if (!aguardandoSlot && f.status === 'processing' && f.started_at) {
    const elapsed = nowTs - f.started_at;
    return Math.max(0, total - elapsed);
  }
  return total;
}

function estimateTotalRemaining() {
  const pending = files.filter(f => f.status === 'queued' || f.status === 'processing');
  let total = 0, unknown = 0;
  const now = Date.now() / 1000;
  for (const f of pending) {
    const est = estimateRemainingSecs(f, now);
    if (est == null) unknown++;
    else total += est;
  }
  return { count: pending.length, totalSecs: total, unknown };
}

function fmtSecs(s) {
  if (s == null || !isFinite(s)) return '—';
  s = Math.max(0, Math.round(s));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60), r = s % 60;
  if (m < 60) return r ? `${m}m ${r}s` : `${m}m`;
  const h = Math.floor(m / 60), mm = m % 60;
  return mm ? `${h}h ${mm}m` : `${h}h`;
}

// Phase labels — show "Baixando 35%" vs "Transcrevendo 67%" so the user
// can tell download from transcription at a glance.
const _PHASE_LABEL = {
  download:            'Baixando',
  awaiting_transcribe: 'Aguardando transcrição',
  transcribe:          'Transcrevendo',
  saving:              'Salvando',
  compress:            'Comprimindo',
};

// Fases que são espera pura, não trabalho em andamento. Não têm porcentagem
// nem ETA honesta: o item só sai daqui quando um slot da fila vagar, e não
// dá para prever quando. Mostrar "0%" ou uma estimativa herdada da fase
// anterior seria pior que não mostrar nada.
const _WAITING_PHASES = new Set(['awaiting_transcribe']);

function renderStatus(status, f) {
  const s = STATUS_MAP[status] || STATUS_MAP.queued;
  const extra = status === 'error' ? ' title="Clique para ver o erro"' : '';

  // Label + live percentage — phase-aware when processing.
  let label = s.label;
  let pctLabel = '';
  if (f && status === 'processing') {
    const phaseLabel = _PHASE_LABEL[f._phase];
    if (phaseLabel) label = phaseLabel;
    if (!_WAITING_PHASES.has(f._phase)) {
      // Prefer phase_progress (the 0–100 of the CURRENT phase — more intuitive).
      // Fall back to overall progress if phase_progress isn't reported yet.
      const pct = (typeof f._phaseProgress === 'number') ? f._phaseProgress
                : (typeof f._progress === 'number')      ? f._progress
                : null;
      if (pct != null) pctLabel = ` <small style="opacity:.7">${Math.floor(pct)}%</small>`;
    }
  }

  // ETA só faz sentido para itens REALMENTE em processamento — a estimativa
  // depende de elapsed_in_phase, e queued não tem elapsed. Mostrar o mesmo "27s"
  // para 100 itens em fila era enganoso (era a média histórica do modelo).
  // O resumo do total continua visível no topo da tabela via _renderQueueSummary.
  let eta = '';
  // Numa fase de espera o rótulo já diz tudo ("Aguardando transcrição"). Cair
  // no "finalizando…" abaixo seria pior que o bug original: sugere que está
  // quase pronto quando o trabalho sequer começou.
  if (f && status === 'processing' && !_WAITING_PHASES.has(f._phase)) {
    const est = estimateRemainingSecs(f);
    if (est != null && est > 0) {
      eta = `<div class="row-eta">~${fmtSecs(est)} restante</div>`;
    } else {
      // Estimate exhausted but still running — mantém a linha estável.
      eta = `<div class="row-eta">finalizando…</div>`;
    }
  }
  // Plano B do download: avisa que o motor padrão falhou e outro está tentando,
  // senão o usuário só veria o progresso voltar a zero sem explicação.
  const engineNote = (f && status === 'processing' && f._engineNote)
    ? `<div class="row-eta">${esc(f._engineNote)}</div>` : '';

  return `<span class="status-badge ${s.cls}" role="img" aria-label="${label}"${extra}>
    <span class="status-dot"></span>${label}${pctLabel}
  </span>${eta}${engineNote}`;
}

// ── Shift+clique genérico, para listas de checkbox "soltos" ─────
// As tabelas de Transcrições e Mídia têm o shift+clique embutido no próprio
// onclick da linha (handleCheckboxClick / handleMediaCheckboxClick), porque
// elas mantêm um Set de ids e re-renderizam a cada clique. Já as listas de
// Armazenamento são checkboxes puros, lidos só na hora de agir — para elas
// basta este listener delegado: marque o container com `data-shift-range` e
// o intervalo passa a funcionar, sem precisar de estado próprio.
//
// O anchor fica num WeakMap por container (e não numa variável global) para
// que abrir outra categoria não herde o último clique da categoria anterior —
// o que faria o shift selecionar um intervalo que o usuário nunca viu.
const _shiftAnchors = new WeakMap();

document.addEventListener('click', (ev) => {
  const cb = ev.target.closest?.('input[type="checkbox"]');
  if (!cb || cb.disabled) return;
  const container = cb.closest('[data-shift-range]');
  if (!container) return;

  const anchor = _shiftAnchors.get(container);
  // `anchor` pode ter sido descartado por um re-render da lista; nesse caso o
  // clique atual apenas vira o novo ponto de partida.
  if (ev.shiftKey && anchor && anchor !== cb && container.contains(anchor)) {
    const boxes = [...container.querySelectorAll('input[type="checkbox"]:not(:disabled)')];
    const a = boxes.indexOf(anchor), b = boxes.indexOf(cb);
    if (a !== -1 && b !== -1) {
      // O clique nativo já alternou `cb`; replicamos esse estado no intervalo,
      // então shift+clique tanto marca quanto desmarca em lote.
      const [lo, hi] = a < b ? [a, b] : [b, a];
      for (let i = lo; i <= hi; i++) boxes[i].checked = cb.checked;
      // Shift+clique arrasta seleção de texto no navegador — atrapalha a leitura.
      try { window.getSelection().removeAllRanges(); } catch {}
    }
  }
  _shiftAnchors.set(container, cb);
});

// ═══════════════════════════════════════════════════════════════
//  DROPDOWNS
// ═══════════════════════════════════════════════════════════════
// Track the trigger button so closeAllDDs() can restore focus
let _ddOpenTrigger = null;

function toggleDD(id, btn, e) {
  e.stopPropagation();
  const dd   = document.getElementById('dd-' + id);
  const open = dd.classList.contains('open');
  closeAllDDs();
  if (!open) {
    _positionDD(dd, btn);
    dd.classList.add('open');
    btn.setAttribute('aria-expanded', 'true');
    _ddOpenTrigger = btn;
    // Focus the first menuitem so the menu is usable with the keyboard
    const first = dd.querySelector('[role="menuitem"]');
    if (first) setTimeout(() => first.focus(), 0);
  }
}

// Posiciona o menu de ações como `fixed`, ancorado no botão. Isso o faz
// escapar do `overflow:hidden` do card e do scroll horizontal da tabela —
// senão o menu fica cortado em telas estreitas / linhas na borda.
function _positionDD(dd, btn) {
  const r = btn.getBoundingClientRect();
  const w = dd.offsetWidth  || 192;
  const h = dd.offsetHeight || 240;
  const M = 8;
  let left = r.right - w;                    // alinha a borda direita ao botão
  if (left + w > window.innerWidth - M) left = window.innerWidth - M - w;
  if (left < M) left = M;
  let top = r.bottom + 4;
  if (top + h > window.innerHeight - M) {     // não cabe embaixo → abre pra cima
    const up = r.top - 4 - h;
    top = up >= M ? up : Math.max(M, window.innerHeight - M - h);
  }
  dd.style.position = 'fixed';
  dd.style.right = 'auto';
  dd.style.left = left + 'px';
  dd.style.top  = top + 'px';
}

function closeAllDDs(restoreFocus = false) {
  document.querySelectorAll('.dropdown.open').forEach(d => d.classList.remove('open'));
  document.querySelectorAll('.dots-btn[aria-expanded="true"]').forEach(b => b.setAttribute('aria-expanded','false'));
  if (restoreFocus && _ddOpenTrigger) {
    try { _ddOpenTrigger.focus(); } catch {}
  }
  _ddOpenTrigger = null;
}

// Keyboard navigation inside any open dropdown.
document.addEventListener('keydown', e => {
  const dd = document.querySelector('.dropdown.open');
  if (!dd) return;

  // Enter / Space activate the focused menuitem
  if ((e.key === 'Enter' || e.key === ' ') && dd.contains(document.activeElement)
      && document.activeElement.getAttribute('role') === 'menuitem') {
    e.preventDefault();
    document.activeElement.click();
    return;
  }

  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
  const items = Array.from(dd.querySelectorAll('[role="menuitem"]'))
    .filter(el => el.offsetParent !== null);
  if (!items.length) return;
  e.preventDefault();
  const cur = items.indexOf(document.activeElement);
  let nextIdx;
  if (e.key === 'ArrowDown') nextIdx = cur < 0 ? 0 : (cur + 1) % items.length;
  else if (e.key === 'ArrowUp') nextIdx = cur <= 0 ? items.length - 1 : cur - 1;
  else if (e.key === 'Home') nextIdx = 0;
  else nextIdx = items.length - 1;
  items[nextIdx].focus();
});

document.addEventListener('click', closeAllDDs);
// Menu de ações é `fixed`: fecha ao rolar (que não seja dentro dele) ou redimensionar
document.addEventListener('scroll', e => {
  if (e.target && e.target.closest && e.target.closest('.dropdown')) return;
  closeAllDDs();
}, true);
window.addEventListener('resize', () => closeAllDDs());

// ESC fecha UMA camada por pressionamento, da mais interna para a mais
// externa, devolvendo o foco ao gatilho correspondente (regra 393).
// Antes fechava tudo de uma vez, o que destruía o contexto do usuário.
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;

  const isOpen = id => {
    const el = document.getElementById(id);
    return el && el.classList.contains('open');
  };

  // 1. Menus/dropdowns e custom selects são sempre a camada mais interna.
  const openCs = document.querySelector('.cs.cs-open');
  if (openCs) { openCs._csClose && openCs._csClose(); return; }
  if (document.querySelector('.dropdown.open')) { closeAllDDs(true); return; }
  // 2. Diálogos empilhados sobre um modal.
  if (isOpen('dialog-overlay'))        { _dialogCancel();      return; }
  if (isOpen('folder-picker-overlay')) { closeFolderPicker();  return; }
  // 3. Modais.
  if (isOpen('viewer-overlay'))        { closeViewer();        return; }
  if (isOpen('overlay'))               { closeModal();         return; }
  // 4. Drawer da sidebar no mobile.
  closeSidebar();
});

// ═══════════════════════════════════════════════════════════════
//  UPLOAD MODAL
// ═══════════════════════════════════════════════════════════════
function openModal(tab = 'file') {
  // Reset BOTH mode-switches to the default ("transcribe") on every open so
  // the user doesn't inherit a previous session's "Apenas baixar" selection.
  document.querySelectorAll('#overlay .mode-opt').forEach(b => {
    b.setAttribute('aria-checked', String(b.dataset.mode === 'transcribe'));
  });
  switchTab(tab);
  _populateFolderSelect();
  document.getElementById('overlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  attachFocusTrap('overlay');
  setTimeout(() => document.querySelector('#overlay .modal-close').focus(), 50);
}

// Fill the "Salvar na pasta" dropdown from the known folder list, preserving
// the current selection when possible. Pre-selects the folder currently being
// viewed (if the user has a folder filter active) so "transcribe here" is the default.
function _populateFolderSelect() {
  const sel = document.getElementById('folder-select');
  if (!sel) return;
  const prev = sel.value;
  const activeFolder = (_view.folderFilter && !['all', '__root__'].includes(_view.folderFilter))
    ? _view.folderFilter : '';
  const paths = (_folders || []).map(f => f.path).sort();
  sel.innerHTML = '<option value="">Sem pasta (raiz)</option>'
    + paths.map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join('')
    + '<option value="__new__">➕ Criar nova pasta…</option>';
  // Restore previous choice, else default to the folder currently in view.
  // "__new__" is preserved too so re-populating (e.g. on folder reload) doesn't
  // kick the user out of the create-folder flow they just started.
  sel.value = (prev === '__new__' || paths.includes(prev))
    ? prev
    : (paths.includes(activeFolder) ? activeFolder : '');
  onFolderSelectChange();

  // Belt-and-suspenders: if the folder list hasn't loaded yet (modal opened
  // before init finished), fetch it and re-populate once it arrives.
  if (!paths.length) {
    loadFolders().then(() => {
      if ((_folders || []).length) _populateFolderSelect();
    });
  }
}

// Show/hide the "new folder" text field based on the dropdown selection.
// The field only appears when the user picks "➕ Criar nova pasta…".
function onFolderSelectChange() {
  const sel  = document.getElementById('folder-select');
  const wrap = document.getElementById('new-folder-wrap');
  if (!sel || !wrap) return;
  const creating = sel.value === '__new__';
  wrap.style.display = creating ? '' : 'none';
  if (creating) {
    const inp = document.getElementById('new-folder-input');
    if (inp) setTimeout(() => inp.focus(), 30);
  }
}

// Live client-side check of the typed folder name. Mirrors the backend rules in
// _validate_folder_name (segments 1-60 chars, no '\', no control/null, no '.'/'..',
// no empty/double-slash segments). Returns '' if invalid, else the canonical path.
// Shows an inline hint so the user gets feedback before submitting.
function _canonicalNewFolder(raw) {
  const folder = (raw || '').trim().replace(/^\/+|\/+$/g, '');
  if (!folder) return { ok: false, path: '', error: '' };
  if (folder.includes('\\') || /[\x00-\x1f]/.test(folder)) {
    return { ok: false, path: '', error: 'Caractere inválido (barra invertida ou controle).' };
  }
  const segs = folder.split('/');
  for (const s of segs) {
    const seg = s.trim();
    if (!seg) return { ok: false, path: '', error: 'Segmento vazio (barras duplicadas?).' };
    if (seg === '.' || seg === '..') return { ok: false, path: '', error: `Segmento inválido: "${seg}".` };
    if (seg.length > 60) return { ok: false, path: '', error: 'Cada parte deve ter no máximo 60 caracteres.' };
  }
  return { ok: true, path: segs.map(s => s.trim()).join('/'), error: '' };
}

function validateNewFolderInput() {
  const inp  = document.getElementById('new-folder-input');
  const hint = document.getElementById('new-folder-hint');
  if (!inp || !hint) return;
  const raw = inp.value;
  if (!raw.trim()) {
    hint.textContent = 'Use / para criar subpastas. A pasta será criada ao transcrever.';
    hint.style.color = 'var(--slate-600)';
    return;
  }
  const res = _canonicalNewFolder(raw);
  if (res.ok) {
    const exists = (_folders || []).some(f => f.path === res.path);
    hint.textContent = exists
      ? `A pasta "${res.path}" já existe — os itens serão salvos nela.`
      : `Será criada a pasta "${res.path}".`;
    hint.style.color = 'var(--slate-600)';
  } else {
    hint.textContent = res.error;
    hint.style.color = 'var(--red-600, #dc2626)';
  }
}

// Resolve the destination folder chosen in the upload modal. When the user opted
// to create a new folder, validate + return the typed path (the backend creates
// the tree on transcribe). Returns { ok, folder, error } — ok=false blocks submit.
function resolveModalFolder() {
  const sel = document.getElementById('folder-select');
  const value = sel?.value || '';
  if (value !== '__new__') return { ok: true, folder: value, error: '' };
  const raw = document.getElementById('new-folder-input')?.value || '';
  if (!raw.trim()) return { ok: false, folder: '', error: 'Digite o nome da nova pasta.' };
  const res = _canonicalNewFolder(raw);
  if (!res.ok) return { ok: false, folder: '', error: res.error || 'Nome de pasta inválido.' };
  return { ok: true, folder: res.path, error: '' };
}

function closeModal() {
  document.getElementById('overlay').classList.remove('open');
  document.body.style.overflow = '';
  detachFocusTrap('overlay');
}

function handleOverlayClick(e) {
  if (e.target === document.getElementById('overlay')) closeModal();
}

function switchTab(tab) {
  ['file', 'url', 'batch'].forEach(t => {
    const selected = t === tab;
    const btn = document.getElementById('tab-' + t);
    if (!btn) return;
    btn.setAttribute('aria-selected', selected);
    btn.tabIndex = selected ? 0 : -1;
    document.getElementById('content-' + t).style.display = selected ? '' : 'none';
  });

  // Apply mode for the new tab — reads from the .mode-switch cards (file is always transcribe)
  setModalMode(tab === 'file' ? 'transcribe'
              : (document.querySelector(`#content-${tab} .mode-opt[aria-checked="true"]`)?.dataset.mode || 'transcribe'));

  // Visibility of the old #download-only-btn (kept as no-op for safety; the
  // single transcribe-btn now handles both actions via setModalMode's label).
  const dlBtn = document.getElementById('download-only-btn');
  if (dlBtn) dlBtn.style.display = 'none';

  const txBtn = document.getElementById('transcribe-btn');
  if (txBtn) {
    txBtn.style.display = 'block';
    if (tab === 'file') {
      txBtn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="16 16 12 12 8 16"/><line x1="12" y1="12" x2="12" y2="21"/><path d="M20.39 18.39A5 5 0 0 0 18 9h-1.26A8 8 0 1 0 3 16.3"/></svg>TRANSCREVER';
    }
  }
}

// Roving-tabindex keyboard handler for tablists (ArrowLeft/Right/Home/End).
// Group = 'modal' for the upload modal tabs.
const _TABLIST_GROUPS = {
  modal: ['tab-file', 'tab-url', 'tab-batch'],
  'adv-type':    ['adv-type-auto', 'adv-type-video', 'adv-type-audio', 'adv-type-image'],
  'adv-urlmode': ['adv-urlmode-single', 'adv-urlmode-batch'],
  // Abas do painel do editor de carrosséis (Conteúdo / Design / IA / Legenda).
  // Os ids são criados por static/carousel-editor-panels.js.
  'car-panel': ['car-ptab-conteudo', 'car-ptab-design', 'car-ptab-ia', 'car-ptab-legenda'],
};
function onTablistKey(e, group) {
  // Abas escondidas (ex.: "Transcrições Públicas" para um funcionário) saem da
  // rotação — as setas nunca param num botão invisível.
  const ids = (_TABLIST_GROUPS[group] || []).filter(id => {
    const el = document.getElementById(id);
    return el && el.offsetParent !== null;
  });
  if (!ids.length) return;
  const idx = ids.indexOf(e.currentTarget.id);
  let next = -1;
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % ids.length;
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + ids.length) % ids.length;
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = ids.length - 1;
  if (next < 0) return;
  e.preventDefault();
  const target = document.getElementById(ids[next]);
  target.focus();
  target.click(); // activate on arrow (matches automatic-activation pattern)
}

// Baixar um arquivo da Biblioteca (a Biblioteca e a página Comprimir usam).
function dlMediaFile(filename) {
  window.location = `/api/download-media/${encodeURIComponent(filename)}`;
}

function formatBytes(bytes, decimals = 1) {
    if (!+bytes) return '0 Bytes';
    const k = 1024;
    const dm = decimals < 0 ? 0 : decimals;
    const sizes = ['Bytes', 'KB', 'MB', 'GB', 'TB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return `${parseFloat((bytes / Math.pow(k, i)).toFixed(dm))} ${sizes[i]}`;
}

// ═══════════════════════════════════════════════════════════════
//  MEDIA HOVER PREVIEW — ícone de tipo na linha; passar o mouse mostra o
//  primeiro frame real do vídeo (capturado via <video>+<canvas>) ou um
//  ícone de áudio para arquivos sem representação visual possível.
// ═══════════════════════════════════════════════════════════════
const _VIDEO_EXTS_JS = ['mp4','mov','mkv','avi','webm','wmv','mpeg','mpg','m4v'];
const _AUDIO_EXTS_JS = ['mp3','m4a','aac','wav','ogg','opus','wma','flac'];
const _IMAGE_EXTS_JS = ['jpg','jpeg','png','webp','gif','bmp','heic','avif','tiff'];

function _fileTypeFor(filename) {
  const ext = (filename || '').split('.').pop().toLowerCase();
  if (_VIDEO_EXTS_JS.includes(ext)) return 'video';
  if (_AUDIO_EXTS_JS.includes(ext)) return 'audio';
  if (_IMAGE_EXTS_JS.includes(ext)) return 'image';
  return 'other';
}

function _mediaTypeIconSvg(type) {
  if (type === 'image') {
    return '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>';
  }
  return type === 'video'
    ? '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/></svg>'
    : '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>';
}

// Markup do botão-ícone inserido na linha. Só é gerado quando o arquivo
// original ainda está no disco (sem original não há nada pra pré-visualizar).
function _fileTypeIconHtml(filename) {
  const type = _fileTypeFor(filename);
  if (type === 'other') return '';
  const label = type === 'video' ? 'Pré-visualizar vídeo (passe o mouse)' : 'Arquivo de áudio';
  return `<button type="button" class="file-type-icon" data-file="${jsAttr(filename)}" data-type="${type}"
            aria-label="${label}" title="${label}"
            onmouseenter="showMediaPreview(this)" onmouseleave="hideMediaPreview()"
            onfocus="showMediaPreview(this)" onblur="hideMediaPreview()">
            ${_mediaTypeIconSvg(type)}
          </button>`;
}

const _videoThumbCache = new Map(); // file -> dataURL | 'error'
let _previewHoverTimer = null;
let _previewHideTimer  = null;
let _previewToken = 0; // incrementado a cada hide — invalida gerações em andamento

function _ensurePreviewPanel() {
  let el = document.getElementById('media-hover-preview');
  if (!el) {
    el = document.createElement('div');
    el.id = 'media-hover-preview';
    el.className = 'media-hover-preview';
    el.setAttribute('role', 'tooltip');
    document.body.appendChild(el);
  }
  return el;
}

function _positionPreviewPanel(panel, btn) {
  const r = btn.getBoundingClientRect();
  const w = panel.offsetWidth  || 200;
  const h = panel.offsetHeight || 120;
  const M = 10;
  let left = r.left;
  if (left + w > window.innerWidth - M) left = window.innerWidth - M - w;
  if (left < M) left = M;
  let top = r.bottom + 8;
  if (top + h > window.innerHeight - M) top = r.top - 8 - h;
  panel.style.left = left + 'px';
  panel.style.top  = top + 'px';
}

function showMediaPreview(btn) {
  clearTimeout(_previewHideTimer);
  clearTimeout(_previewHoverTimer);
  // Pequeno atraso — passar o mouse rapidamente por várias linhas não deve
  // disparar uma captura de vídeo pra cada uma.
  _previewHoverTimer = setTimeout(() => _renderPreview(btn, btn.dataset.file, btn.dataset.type), 150);
}

function hideMediaPreview() {
  clearTimeout(_previewHoverTimer);
  _previewToken++; // qualquer captura de frame em andamento vira descartável
  const el = document.getElementById('media-hover-preview');
  if (!el) return;
  clearTimeout(_previewHideTimer);
  _previewHideTimer = setTimeout(() => el.classList.remove('show'), 80);
}

async function _renderPreview(btn, file, type) {
  const panel = _ensurePreviewPanel();
  const myToken = ++_previewToken;

  if (type === 'audio') {
    panel.innerHTML = `<div class="mhp-audio">${_mediaTypeIconSvg('audio')}<span>Arquivo de áudio</span></div>`;
    panel.classList.add('show');
    _positionPreviewPanel(panel, btn);
    return;
  }

  const cached = _videoThumbCache.get(file);
  if (cached) {
    panel.innerHTML = cached === 'error'
      ? `<div class="mhp-audio">${_mediaTypeIconSvg('video')}<span>Prévia indisponível</span></div>`
      : `<img src="${cached}" alt="Prévia do primeiro frame do vídeo" class="mhp-thumb" />`;
    panel.classList.add('show');
    _positionPreviewPanel(panel, btn);
    return;
  }

  panel.innerHTML = `<div class="mhp-loading">Gerando prévia…</div>`;
  panel.classList.add('show');
  _positionPreviewPanel(panel, btn);

  try {
    const dataUrl = await _captureVideoFrame(file);
    _videoThumbCache.set(file, dataUrl);
    if (myToken !== _previewToken) return; // mouse já saiu — não troca mais nada na tela
    panel.innerHTML = `<img src="${dataUrl}" alt="Prévia do primeiro frame do vídeo" class="mhp-thumb" />`;
    _positionPreviewPanel(panel, btn);
  } catch {
    _videoThumbCache.set(file, 'error');
    if (myToken !== _previewToken) return;
    panel.innerHTML = `<div class="mhp-audio">${_mediaTypeIconSvg('video')}<span>Prévia indisponível</span></div>`;
    _positionPreviewPanel(panel, btn);
  }
}

// Baixa (via range request do <video>, não o arquivo inteiro) só o suficiente
// pra decodificar o primeiro frame e desenhá-lo num canvas.
function _captureVideoFrame(file) {
  return new Promise((resolve, reject) => {
    const video = document.createElement('video');
    video.muted = true;
    video.playsInline = true;
    video.preload = 'metadata';
    video.src = `/api/download-media/${encodeURIComponent(file)}`;

    let settled = false;
    const cleanup = () => { video.removeAttribute('src'); video.load(); };
    const fail = () => { if (settled) return; settled = true; cleanup(); reject(new Error('preview failed')); };
    const done = (dataUrl) => { if (settled) return; settled = true; cleanup(); resolve(dataUrl); };

    video.addEventListener('error', fail, { once: true });
    video.addEventListener('loadedmetadata', () => {
      // ~0.1s em vez de 0 exato — em alguns codecs o frame 0 renderiza preto
      video.currentTime = Math.min(0.1, (video.duration || 1) / 2);
    }, { once: true });
    video.addEventListener('seeked', () => {
      try {
        const targetW = 240;
        const scale   = targetW / (video.videoWidth || targetW);
        const canvas  = document.createElement('canvas');
        canvas.width  = targetW;
        canvas.height = Math.round((video.videoHeight || 135) * scale);
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        done(canvas.toDataURL('image/jpeg', 0.72));
      } catch {
        fail();
      }
    }, { once: true });

    setTimeout(fail, 8000); // trava de segurança se o vídeo nunca carregar
  });
}

// ═══════════════════════════════════════════════════════════════
//  DROPZONE
// ═══════════════════════════════════════════════════════════════
function handleDragOver(e) { e.preventDefault(); document.getElementById('dropzone').classList.add('drag-over'); }
function handleDragLeave()  { document.getElementById('dropzone').classList.remove('drag-over'); }
function handleDrop(e) {
  e.preventDefault();
  document.getElementById('dropzone').classList.remove('drag-over');
  if (e.dataTransfer.files.length) handleFileSelect(e.dataTransfer.files);
}

// Chave estável para deduplicar (mesmo arquivo arrastado duas vezes não deve
// entrar duplicado na lista). File objects não têm id — nome+tamanho+data de
// modificação já é suficiente na prática.
function _pendingFileKey(f) {
  return `${f.name}::${f.size}::${f.lastModified}`;
}

// Cada seleção/drop ADICIONA à lista de pendentes em vez de substituir — o
// dropzone continua visível (não é mais escondido) para receber mais arquivos.
function handleFileSelect(fileList) {
  if (!fileList || !fileList.length) return;
  const existingKeys = new Set(pendingFiles.map(_pendingFileKey));
  let added = 0, skipped = 0;
  for (const f of Array.from(fileList)) {
    const key = _pendingFileKey(f);
    if (existingKeys.has(key)) { skipped++; continue; }
    existingKeys.add(key);
    pendingFiles.push(f);
    added++;
  }
  renderPendingFiles();
  // Limpa o <input> nativo — sem isso, selecionar o MESMO arquivo de novo não
  // dispara 'change' (o browser não refire quando a FileList parece idêntica).
  document.getElementById('file-input').value = '';
  if (skipped) {
    showToast(added ? `${added} adicionado(s), ${skipped} já estava(m) na lista.` : 'Arquivo já estava na lista.', '');
  }
}

function removePendingFile(i) {
  pendingFiles.splice(i, 1);
  renderPendingFiles();
}

function clearPendingFiles() {
  pendingFiles = [];
  document.getElementById('file-input').value = '';
  renderPendingFiles();
}

function renderPendingFiles() {
  const wrap = document.getElementById('file-list-wrap');
  const list = document.getElementById('file-list');
  const summary = document.getElementById('file-list-summary');
  if (!pendingFiles.length) {
    wrap.classList.remove('show');
    list.innerHTML = '';
    return;
  }
  wrap.classList.add('show');
  const totalBytes = pendingFiles.reduce((s, x) => s + x.size, 0);
  summary.textContent =
    `${pendingFiles.length} arquivo${pendingFiles.length !== 1 ? 's' : ''} selecionado${pendingFiles.length !== 1 ? 's' : ''} · ${formatBytes(totalBytes)}`;
  list.innerHTML = pendingFiles.map((f, i) => `
    <div class="file-list-item">
      <div class="file-chip-icon" aria-hidden="true">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
      </div>
      <div class="file-chip-info">
        <div class="file-chip-name">${esc(f.name)}</div>
        <div class="file-chip-size">${formatBytes(f.size)}</div>
      </div>
      <button type="button" class="file-chip-remove" onclick="removePendingFile(${i})" aria-label="Remover ${esc(f.name)}">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
      </button>
    </div>`).join('');
}

// ═══════════════════════════════════════════════════════════════
//  BATCH IMPORT — CSV / TXT planilha → muitas URLs de uma vez
// ═══════════════════════════════════════════════════════════════
const _URL_RE = /\bhttps?:\/\/[^\s,"'<>() ]+/g;

// Detects URLs from arbitrary text (CSV, TSV, TXT, paste). Returns deduped list
// preserving order. Strips surrounding quotes/whitespace that spreadsheets add.
function _extractUrlsFromText(text) {
  if (!text) return [];
  const matches = text.match(_URL_RE) || [];
  const seen = new Set();
  const out = [];
  for (const m of matches) {
    // CSV often wraps URLs in quotes — match doesn't include them but trailing
    // punctuation can sneak in. Trim common offenders.
    const cleaned = m.replace(/[)\]}>,;.'"]+$/g, '');
    if (cleaned && !seen.has(cleaned)) { seen.add(cleaned); out.push(cleaned); }
  }
  return out;
}

function _parseBatchUrls() {
  // Source of truth: textarea (file uploads populate it, paste is direct)
  const text = document.getElementById('batch-urls-input')?.value || '';
  return _extractUrlsFromText(text);
}

function updateBatchCount() {
  const urls = _parseBatchUrls();
  const summary = document.getElementById('batch-summary');
  const count   = document.getElementById('batch-count');
  const extra   = document.getElementById('batch-extra');
  if (!summary || !count) return;
  if (!urls.length) { summary.style.display = 'none'; return; }
  summary.style.display = 'block';
  count.textContent = urls.length;
  // Show a hint with the first host so the user knows we parsed correctly
  try {
    const hosts = new Map();
    for (const u of urls) {
      const h = new URL(u).hostname;
      hosts.set(h, (hosts.get(h) || 0) + 1);
    }
    const top = [...hosts.entries()].sort((a,b) => b[1] - a[1]).slice(0, 3);
    extra.textContent = ' · ' + top.map(([h,c]) => `${c}× ${h}`).join(', ');
  } catch { extra.textContent = ''; }
}

async function handleBatchFile(fileList) {
  const file = fileList && fileList[0];
  if (!file) return;
  // CSV/TXT/TSV — read as text; URLs extracted regardless of structure
  if (file.size > 20 * 1024 * 1024) {
    showToast('Arquivo > 20 MB — exporte só a coluna de URLs.', 'error');
    return;
  }
  try {
    const text = await file.text();
    const urls = _extractUrlsFromText(text);
    if (!urls.length) {
      showToast('Nenhuma URL http(s):// encontrada no arquivo.', 'error');
      return;
    }
    document.getElementById('batch-urls-input').value = urls.join('\n');
    updateBatchCount();
    showToast(`${urls.length} URLs carregadas de "${file.name}"`, 'success');
  } catch {
    showToast('Não consegui ler o arquivo.', 'error');
  }
}

function handleBatchDragOver(e) { e.preventDefault(); document.getElementById('batch-dropzone').classList.add('drag-over'); }
function handleBatchDragLeave()  { document.getElementById('batch-dropzone').classList.remove('drag-over'); }
function handleBatchDrop(e) {
  e.preventDefault();
  document.getElementById('batch-dropzone').classList.remove('drag-over');
  if (e.dataTransfer.files.length) handleBatchFile(e.dataTransfer.files);
}

// Returns the active modal tab name ('file' | 'url' | 'batch') by reading
// the seg-tab buttons inside the upload overlay. Used by mode logic.
function _activeModalTab() {
  return document.querySelector('#overlay .seg-tab[aria-selected="true"]')
                 ?.id?.replace('tab-', '') || 'file';
}

// Read the currently-selected mode for the active tab. Arquivo is always
// 'transcribe' (no download choice — the file is already local).
function _currentModalMode() {
  const tab = _activeModalTab();
  if (tab === 'file') return 'transcribe';
  const opt = document.querySelector(`#content-${tab} .mode-opt[aria-checked="true"]`);
  return opt?.dataset.mode || 'transcribe';
}

// Switch between 'transcribe' and 'download' for the active URL/Lote tab.
// Updates the visual card selection, hides/shows mode-specific option panels,
// hides transcribe-only fields (model/lang/folder/advanced) in download mode,
// and relabels the primary action button.
function setModalMode(mode) {
  const tab = _activeModalTab();
  if (tab === 'file') mode = 'transcribe';  // forced — see above

  // 1. Update the cards in THIS tab's .mode-switch
  document.querySelectorAll(`#content-${tab} .mode-opt`).forEach(btn => {
    btn.setAttribute('aria-checked', String(btn.dataset.mode === mode));
  });

  // 2. Toggle mode-specific options
  const urlDl   = document.getElementById('url-dl-options');
  const batchDl = document.getElementById('batch-dl-options');
  if (urlDl)   urlDl.style.display   = (tab === 'url'   && mode === 'download') ? 'block' : 'none';
  if (batchDl) batchDl.style.display = (tab === 'batch' && mode === 'download') ? 'block' : 'none';

  // 3. Model/lang/folder/advanced only matter when actually transcribing
  const transcribeFields = document.getElementById('transcribe-fields');
  if (transcribeFields) transcribeFields.style.display = (mode === 'download') ? 'none' : '';

  // 4. Relabel the primary action button to match what's about to happen
  const txBtn = document.getElementById('transcribe-btn');
  if (txBtn) {
    const labels = {
      'file|transcribe':   'TRANSCREVER',
      'url|transcribe':    'TRANSCREVER',
      'url|download':      'BAIXAR',
      'batch|transcribe':  'TRANSCREVER LOTE',
      'batch|download':    'BAIXAR LOTE',
    };
    const isDownload = mode === 'download';
    const icon = isDownload
      ? '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>'
      : '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="16 16 12 12 8 16"/><line x1="12" y1="12" x2="12" y2="21"/><path d="M20.39 18.39A5 5 0 0 0 18 9h-1.26A8 8 0 1 0 3 16.3"/></svg>';
    txBtn.innerHTML = icon + (labels[`${tab}|${mode}`] || 'TRANSCREVER');
  }
}

// Back-compat shim — old call sites used updateBatchMode(); now route through setModalMode
function updateBatchMode() { setModalMode(_currentModalMode()); }

// Mirror of updateQualityOptions for the batch tab's own selects.
function updateBatchQualityOptions() {
  const type = document.getElementById('batch-media-type')?.value;
  const q    = document.getElementById('batch-quality');
  if (!q) return;
  q.innerHTML = type === 'video'
    ? `<option value="best">Melhor (Máxima)</option>
       <option value="1080p">1080p</option>
       <option value="720p">720p</option>
       <option value="480p">480p</option>`
    : `<option value="best">Melhor Original</option>
       <option value="worst">Menor Espaço</option>`;
}

async function dispatchBatch(urls, model, language, taskType, filterFillers, folder) {
  // Mode now comes from the visual cards (.mode-opt), not a hidden checkbox.
  const downloadOnly = (document.querySelector('#content-batch .mode-opt[aria-checked="true"]')?.dataset.mode === 'download');
  const mediaType    = document.getElementById('batch-media-type')?.value || 'video';
  const quality      = document.getElementById('batch-quality')?.value    || 'best';
  const verb         = downloadOnly ? 'downloads' : 'transcrições';
  showToast(`Enfileirando ${urls.length} ${verb}…`, '');
  let irBibliotecaDepois = false;
  _uploadStart();
  try {
    const fd = new FormData();
    fd.append('urls',           urls.join('\n'));
    fd.append('model',          model);
    fd.append('language',       language);
    fd.append('task',           taskType);
    fd.append('filter_fillers', filterFillers ? 'true' : 'false');
    fd.append('folder',         folder);
    fd.append('transcribe',     downloadOnly ? 'false' : 'true');
    fd.append('media_type',     mediaType);
    fd.append('quality',        quality);
    const r = await fetch('/api/transcribe-batch', { method: 'POST', body: fd });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(data.detail || 'Erro ao enfileirar lote.', 'error'); return; }
    showToast(`${data.submitted}/${data.total} ${verb} enfileirad${verb.endsWith('s') ? 'as' : 'os'}!`, 'success');
    // Clear the textarea so the user knows it landed
    const ta = document.getElementById('batch-urls-input');
    if (ta) { ta.value = ''; updateBatchCount(); }
    if (downloadOnly) {
      // Download-only items live in the Media Library page, not Transcriptions.
      // Já na Biblioteca: só atualiza a lista. Em outra página: o toast sobrevive
      // à navegação e a tela vai para a Biblioteca (depois do _uploadEnd abaixo,
      // senão o beforeunload pediria confirmação).
      if (PAGE_ID === 'biblioteca') {
        if (typeof loadMedia === 'function') loadMedia();
      } else {
        irBibliotecaDepois = `${data.submitted}/${data.total} ${verb} enfileirad${verb.endsWith('s') ? 'as' : 'os'}!`;
      }
    } else {
      await loadHistory();
      // Hook polling for the first handful so the user gets immediate visual feedback
      // (the rest will be picked up by resumeActivePolling on next tick / auto-sync).
      for (const tid of (data.task_ids || []).slice(0, 5)) {
        const f = files.find(x => x.task_id === tid);
        if (f) pollProgressForRow(tid, f.file);
      }
    }
  } catch {
    showToast('Erro de rede ao enfileirar lote.', 'error');
  } finally {
    _uploadEnd();
    if (irBibliotecaDepois) irParaPaginaComAviso('biblioteca', irBibliotecaDepois, 'success');
  }
}

// ═══════════════════════════════════════════════════════════════
//  ADVANCED
// ═══════════════════════════════════════════════════════════════
function toggleAdvanced() {
  const panel = document.getElementById('adv-panel');
  const btn   = document.getElementById('adv-toggle');
  const open  = panel.classList.toggle('open');
  btn.classList.toggle('open', open);
  btn.setAttribute('aria-expanded', open);
}

// ═══════════════════════════════════════════════════════════════
//  TRANSCRIPTION
// ═══════════════════════════════════════════════════════════════
async function startTranscription() {
  // Scope to the upload modal — otherwise this picks up the main page tab
  // (#main-tab-transcriptions), which makes URL and Recording silently fall
  // back to the "file" branch.
  const activeTab = document.querySelector('#overlay .seg-tab[aria-selected="true"]')
                     ?.id?.replace('tab-','') || 'file';

  const _folderRes = resolveModalFolder();
  if (!_folderRes.ok) { showToast(_folderRes.error, 'error'); return; }
  const folder = _folderRes.folder;

  if (activeTab === 'url') {
    const mode = _currentModalMode();
    const urlVal = document.getElementById('url-input')?.value?.trim();
    if (!urlVal) { showToast('Cole uma URL válida.', 'error'); return; }

    if (mode === 'download') {
      // Existing single-URL download-only path (it closes the modal itself).
      await startDownloadOnly();
      return;
    }
    // Transcribe path
    const model         = document.getElementById('mode-select').value;
    const language      = document.getElementById('lang-select').value;
    const taskType      = document.getElementById('task-select').value;
    const filterFillers = document.getElementById('filter-toggle').checked;
    closeModal();
    await sendUrl(urlVal, model, language, taskType, filterFillers, folder);
    return;
  }

  if (activeTab === 'batch') {
    const urls = _parseBatchUrls();
    if (!urls.length) { showToast('Nenhuma URL detectada — selecione um arquivo ou cole URLs.', 'error'); return; }
    // model/lang/folder only matter for transcribe mode; dispatchBatch reads the
    // mode from the cards and skips these for download-only.
    const model         = document.getElementById('mode-select')?.value   || 'turbo';
    const language      = document.getElementById('lang-select')?.value   || 'pt';
    const taskType      = document.getElementById('task-select')?.value   || 'transcribe';
    const filterFillers = document.getElementById('filter-toggle')?.checked || false;
    closeModal();
    await dispatchBatch(urls, model, language, taskType, filterFillers, folder);
    return;
  }

  if (!pendingFiles.length) {
    showToast('Selecione um arquivo primeiro.', 'error');
    return;
  }

  const model         = document.getElementById('mode-select').value;
  const language      = document.getElementById('lang-select').value;
  const taskType      = document.getElementById('task-select').value;
  const filterFillers = document.getElementById('filter-toggle').checked;

  closeModal();

  // Queue all pending files. 429 (teto de tarefas cheio): para no primeiro, e os que
  // faltaram continuam selecionados — antes cada um subia inteiro só para ouvir o mesmo não.
  const fila = pendingFiles.slice();
  for (let i = 0; i < fila.length; i++) {
    await sendFile(fila[i], model, language, taskType, filterFillers, folder);
    if (_ultimoEnvioStatus === 429) {
      pendingFiles = fila.slice(i);
      renderPendingFiles();
      showToast(`Envio interrompido: o servidor está cheio agora. ${pendingFiles.length} arquivo${pendingFiles.length > 1 ? 's continuam' : ' continua'} selecionado${pendingFiles.length > 1 ? 's' : ''} para enviar depois.`, 'error');
      if (folder) loadFolders();
      return;
    }
  }
  clearPendingFiles();
  // The backend creates the destination folder (and ancestors) synchronously
  // during the upload POST, so it already exists — refresh the sidebar tree
  // right away instead of waiting for the transcription to finish.
  if (folder) loadFolders();
}

// Status HTTP da última recusa do sendFile (0 = enviou ou falhou sem resposta): quem envia
// em laço para no 429 em vez de subir o resto só para ouvir o mesmo não.
let _ultimoEnvioStatus = 0;

async function sendFile(file, model, language, taskType, filterFillers, folder = '') {
  _ultimoEnvioStatus = 0;
  const fd = new FormData();
  fd.append('file',           file);
  fd.append('model',          model);
  fd.append('language',       language);
  fd.append('task',           taskType);
  fd.append('filter_fillers', filterFillers ? 'true' : 'false');
  fd.append('folder',         folder);

  showProgress(file.name);   // task_id known only after the POST returns

  _uploadStart();
  try {
    const res = await fetch('/api/transcribe', { method: 'POST', body: fd });
    if (!res.ok) {
      _ultimoEnvioStatus = res.status;
      let msg = '';
      try { const errData = await res.json(); msg = errData.detail || ''; } catch {}
      hideProgress();
      showToast(`Erro ao enviar "${file.name}"${msg ? ': ' + msg : ''}.`, 'error');
      return false;
    }
    const data = await res.json();
    if (!data.task_id) {
      hideProgress();
      showToast(`Erro ao enviar "${file.name}": resposta inválida do servidor.`, 'error');
      return false;
    }
    // Reload history immediately so item appears in table as "Aguardando"
    await loadHistory();
    pollProgressForRow(data.task_id, data.filename || file.name);
    return true;
  } catch {
    hideProgress();
    showToast(`Erro ao enviar "${file.name}".`, 'error');
    return false;
  } finally {
    _uploadEnd();
  }
}

// ═══════════════════════════════════════════════════════════════
//  PROGRESS POLLING
// ═══════════════════════════════════════════════════════════════
// The old top progress bar was removed — progress is shown inline in each
// row's status badge (see _updateRowStatus). These remain as safe no-ops so
// the existing call sites keep working without a separate bar element.
function showProgress(_name, _taskId) { /* no-op: per-row badge shows progress */ }
function hideProgress() { /* no-op */ }
function setProgressPct(_pct) { /* no-op */ }

// Per-row polling — updates the table row live without full re-render
const _activePolls = {}; // task_id → intervalId

function pollProgressForRow(task_id, filename) {
  if (_activePolls[task_id]) return; // already polling

  _activePolls[task_id] = setInterval(async () => {
    try {
      const res  = await fetch(`/api/progress/${task_id}`);
      if (!res.ok) { _stopPoll(task_id); return; }
      const data = await res.json();

      // Push phase + phase_progress + overall progress to the row state, so the
      // badge can show "Baixando 35%" → "Transcrevendo 67%" → "Salvando…".
      _updateRowStatus(filename, data.status, data.progress || 0,
                       data.phase, data.phase_progress, data.engine_note);

      if (data.status === 'done') {
        _stopPoll(task_id);
        hideProgress();
        await loadHistory();
        await loadStats();
        loadFolders(); // refresh sidebar counts (and any newly-created folder)
        if (typeof loadMedia === 'function') loadMedia();
        // Download-only tasks don't have a history entry — distinguish here so
        // the toast matches what actually happened.
        const isTranscribe = files.some(f => f.file === filename);
        showToast(
          isTranscribe ? `"${data.filename || filename}" transcrito com sucesso!`
                       : 'Download concluído.',
          'success'
        );
      } else if (data.status === 'error') {
        _stopPoll(task_id);
        hideProgress();
        await loadHistory(); // reload so error message appears in row
        if (typeof loadMedia === 'function') loadMedia();
        const errMsg = data.error || 'Falha';
        showToast(`Erro em "${filename}": ${errMsg}`, 'error');
      } else if (data.status === 'cancelled') {
        _stopPoll(task_id);
        hideProgress();
        await loadHistory();
        if (typeof loadMedia === 'function') loadMedia();
      } else if (data.status === 'paused') {
        // Pausado não é terminal, mas continuar consultando seria desperdício:
        // o polling volta quando o usuário clicar em Retomar.
        _stopPoll(task_id);
        hideProgress();
        showToast('Download pausado. Ele continua de onde parou quando você retomar.', '');
        if (typeof loadMedia === 'function') loadMedia();
      }
    } catch { /* ignore network blip */ }
  }, 800);
}

function _stopPoll(task_id) {
  if (_activePolls[task_id]) {
    clearInterval(_activePolls[task_id]);
    delete _activePolls[task_id];
  }
}

function _updateRowStatus(filename, status, pct, phase, phasePct, engineNote) {
  // Persist live progress + phase on the in-memory entry so EVERY render path
  // (this poll, the 5s ETA tick, and full re-renders) produces identical output —
  // the % and ETA stay visible the whole time instead of flickering.
  const f = files.find(x => x.file === filename);
  if (f) {
    f.status = status;
    f._progress = pct;
    if (phase) f._phase = phase;
    if (typeof phasePct === 'number') f._phaseProgress = phasePct;
    // Só aparece quando o download caiu num motor alternativo (plano B).
    f._engineNote = engineNote || null;
  }
  const tr = document.querySelector(`#files-tbody tr[data-id="${CSS.escape(filename)}"]`);
  if (tr) {
    const cell = tr.querySelector('.col-status');
    if (cell) cell.innerHTML = renderStatus(status, f || { _progress: pct, _phase: phase, _phaseProgress: phasePct, _engineNote: engineNote });
  }
  // Mirror to the media library tab — download-only tasks live there.
  const mediaTr = document.querySelector(`#media-tbody tr[data-id="${CSS.escape(filename)}"]`);
  if (mediaTr) {
    const mcell = mediaTr.querySelector('.col-status');
    if (mcell) mcell.innerHTML = renderStatus(status, f || { _progress: pct, _phase: phase, _phaseProgress: phasePct, _engineNote: engineNote });
  }
}

// ═══════════════════════════════════════════════════════════════
//  TOAST
// ═══════════════════════════════════════════════════════════════
const TOAST_ICONS = {
  success: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>`,
  error:   `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>`,
  '':      `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`,
};

const TOAST_MAX        = 3;      // no máximo 3 simultâneos (regra 224)
const TOAST_MS         = 4500;   // piso de 4s
const TOAST_MS_ERROR   = 9000;   // erro precisa de tempo para ler e agir

function _dismissToast(t) {
  if (!t || t.dataset.leaving) return;
  t.dataset.leaving = '1';
  t.classList.add('leaving');
  // 300ms cobre a animação de saída; o fallback garante a remoção mesmo
  // sob prefers-reduced-motion (onde animationend dispara em ~1ms).
  t.addEventListener('animationend', () => t.remove(), { once: true });
  setTimeout(() => t.remove(), 400);
}

function showToast(msg, type = '') {
  const area = document.getElementById('toast-area');
  if (!area) return;

  // Fila: nunca mais de 3 na tela — o mais antigo sai para o novo entrar.
  const live = Array.from(area.children).filter(el => !el.dataset.leaving);
  for (const old of live.slice(0, Math.max(0, live.length - (TOAST_MAX - 1)))) {
    _dismissToast(old);
  }

  const t = document.createElement('div');
  t.className = 'toast' + (type ? ' ' + type : '');
  // Sem role="alert" aqui: #toast-area já é aria-live="polite". Aninhar
  // role="alert" dentro dela faz o leitor de tela anunciar duas vezes.
  // Icon is trusted static HTML; msg may contain user/backend strings, so use textContent.
  t.innerHTML = TOAST_ICONS[type] || TOAST_ICONS[''];
  const span = document.createElement('span');
  span.textContent = msg;
  t.appendChild(span);

  // Fechar explícito: mensagem que desaparece sozinha não é caminho único.
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'toast-close';
  close.setAttribute('aria-label', 'Fechar notificação');
  close.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
    + 'stroke="currentColor" stroke-width="2.5" stroke-linecap="round" '
    + 'aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/>'
    + '<line x1="6" y1="6" x2="18" y2="18"/></svg>';
  close.onclick = () => _dismissToast(t);
  t.appendChild(close);

  area.appendChild(t);

  // Timer pausável: hover e foco congelam a contagem (regra 223) — sem isso
  // o usuário perde a mensagem justo quando tenta lê-la.
  const total = type === 'error' ? TOAST_MS_ERROR : TOAST_MS;
  let remaining = total, startedAt = Date.now(), timer = null;
  const resume = () => {
    if (t.dataset.leaving) return;
    startedAt = Date.now();
    timer = setTimeout(() => _dismissToast(t), remaining);
  };
  const pause = () => {
    if (timer === null) return;
    clearTimeout(timer); timer = null;
    remaining = Math.max(600, remaining - (Date.now() - startedAt));
  };
  t.addEventListener('mouseenter', pause);
  t.addEventListener('mouseleave', resume);
  t.addEventListener('focusin',  pause);
  t.addEventListener('focusout', resume);
  resume();
  return t;
}

// ═══════════════════════════════════════════════════════════════
//  CLEANUP — warn about audio/video files older than 7 days
// ═══════════════════════════════════════════════════════════════
// Retention rule: source audio/video files in .whisper_data/uploads/ may be
// flagged for deletion after 7 days. Transcriptions are NEVER touched by this
// flow — only user-initiated transcription deletion cascades to the upload.
const _CLEANUP_RETENTION_DAYS = 7;
const _CLEANUP_DISMISS_KEY    = 'wt:cleanup-dismissed-until';
let _cleanupOldItems = []; // cached list from server for the "Apagar agora" action

function _formatBytes(bytes) {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / Math.pow(1024, i)).toFixed(i ? 1 : 0)} ${units[i]}`;
}

async function checkOldMediaCleanup() {
  // Skip if the user dismissed the banner recently (24h cooldown)
  try {
    const until = parseFloat(localStorage.getItem(_CLEANUP_DISMISS_KEY) || '0');
    if (until && Date.now() < until) return;
  } catch { /* localStorage may be blocked in some contexts — proceed anyway */ }

  try {
    const res = await fetch(`/api/media/older-than?days=${_CLEANUP_RETENTION_DAYS}`);
    if (!res.ok) return;
    const data = await res.json();
    if (!data.count) return;

    _cleanupOldItems = data.items || [];
    const headline = document.getElementById('cleanup-headline');
    const sizeEl   = document.getElementById('cleanup-size');
    if (headline) {
      headline.textContent = `${data.count} ${data.count === 1 ? 'arquivo' : 'arquivos'} `
        + `de áudio/vídeo com mais de ${_CLEANUP_RETENTION_DAYS} dias`;
    }
    if (sizeEl) sizeEl.textContent = _formatBytes(data.total_bytes);
    document.getElementById('cleanup-banner').style.display = 'flex';
  } catch { /* network blip — just don't show the banner this time */ }
}

function dismissCleanupBanner() {
  // Dismiss for 24h so the user isn't nagged every page refresh.
  try {
    localStorage.setItem(_CLEANUP_DISMISS_KEY, String(Date.now() + 24 * 3600 * 1000));
  } catch {}
  const banner = document.getElementById('cleanup-banner');
  if (banner) banner.style.display = 'none';
}

async function runOldMediaCleanup() {
  if (!_cleanupOldItems.length) { dismissCleanupBanner(); return; }
  const totalBytes = _cleanupOldItems.reduce((s, x) => s + (x.size_bytes || 0), 0);
  const ok = await showConfirm({
    title: `Apagar ${_cleanupOldItems.length} arquivos antigos?`,
    message: `Vai liberar ~${_formatBytes(totalBytes)} de espaço. `
           + `Apenas os arquivos originais de áudio/vídeo serão removidos — `
           + `as transcrições continuam disponíveis para visualização e download.`,
    confirmText: 'Apagar arquivos',
    cancelText:  'Cancelar',
    danger: true,
  });
  if (!ok) return;

  const btn = document.getElementById('cleanup-confirm-btn');
  if (btn) { btn.disabled = true; btn.textContent = 'Apagando…'; }
  try {
    const fd = new FormData();
    fd.append('files', _cleanupOldItems.map(x => x.file).join(','));
    const res = await fetch('/api/media/cleanup', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(data.detail || 'Erro ao apagar arquivos.', 'error');
      return;
    }
    showToast(
      `${data.deleted} ${data.deleted === 1 ? 'arquivo apagado' : 'arquivos apagados'}` +
      ` — ${_formatBytes(data.freed_bytes)} liberados.`,
      'success'
    );
    // Arquivos em uso são preservados de propósito (apagar no meio de uma
    // transcrição a quebrava). Dizer isso evita a impressão de que a faxina
    // simplesmente ignorou parte da lista.
    if (data.skipped_active && data.skipped_active.length) {
      showToast(`${data.skipped_active.length} arquivo(s) não foram apagados por estarem `
              + `em uso agora.`, '');
    }
    document.getElementById('cleanup-banner').style.display = 'none';
    _cleanupOldItems = [];
    // Refresh media list in case the user has the Library tab open
    if (typeof loadMedia === 'function') loadMedia();
  } catch {
    showToast('Erro de rede ao apagar arquivos.', 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Apagar agora'; }
  }
}

// ═══════════════════════════════════════════════════════════════
//  YT-DLP DESATUALIZADO — o YouTube muda o extrator com frequência; uma versão
//  velha do yt-dlp costuma quebrar TODOS os downloads de uma vez só. Avisa
//  proativamente e oferece atualização em um clique, em vez do usuário só
//  descobrir isso quando downloads começam a falhar silenciosamente.
// ═══════════════════════════════════════════════════════════════
const _YTDLP_DISMISS_KEY = 'wt:ytdlp-dismissed-until';

async function checkYtdlpOutdated() {
  // Pula se o usuário dispensou o aviso recentemente (24h de cooldown)
  try {
    const until = parseFloat(localStorage.getItem(_YTDLP_DISMISS_KEY) || '0');
    if (until && Date.now() < until) return;
  } catch { /* localStorage pode estar bloqueado em alguns contextos — segue mesmo assim */ }

  try {
    const res = await fetch('/api/ytdlp/status');
    if (!res.ok) return;
    const data = await res.json();
    if (!data.outdated) {
      // Limpa um banner que ficou preso de uma checagem anterior — sem isso,
      // uma aba aberta há horas nunca saberia que o servidor foi reiniciado
      // e atualizado nesse meio tempo (só rechecávamos 1x, no carregamento).
      document.getElementById('ytdlp-outdated-banner').style.display = 'none';
      return; // inclui o caso "latest desconhecido" (offline) — nunca alarma à toa
    }

    document.getElementById('ytdlp-installed-ver').textContent = data.installed || '?';
    document.getElementById('ytdlp-latest-ver').textContent = data.latest || '?';
    document.getElementById('ytdlp-outdated-banner').style.display = 'flex';
  } catch { /* falha de rede — só não mostra o banner desta vez */ }
}

function dismissYtdlpBanner() {
  // Dispensa por 24h para não incomodar a cada atualização de página.
  try {
    localStorage.setItem(_YTDLP_DISMISS_KEY, String(Date.now() + 24 * 3600 * 1000));
  } catch {}
  const banner = document.getElementById('ytdlp-outdated-banner');
  if (banner) banner.style.display = 'none';
}

async function updateYtdlp() {
  const btn = document.getElementById('ytdlp-update-btn');
  if (btn) { btn.disabled = true; btn.textContent = 'Atualizando…'; }
  try {
    const res = await fetch('/api/ytdlp/update', { method: 'POST' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(data.detail || 'Erro ao atualizar.', 'error');
      return;
    }
    document.getElementById('ytdlp-outdated-banner').style.display = 'none';
    await showAlert({
      title: 'Downloader atualizado',
      message: 'A nova versão só entra em uso depois de reiniciar o app — feche e abra o Whisper Transcritor novamente antes de baixar do YouTube.',
      confirmText: 'Entendi',
    });
  } catch {
    showToast('Erro de rede ao atualizar.', 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Atualizar agora'; }
  }
}

// ═══════════════════════════════════════════════════════════════
//  VISIBILITY — pause polling when tab is hidden
// ═══════════════════════════════════════════════════════════════
// Track each poll's (task_id, filename) so we can resume after tab returns.
const _pausedPolls = new Map();

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    // Snapshot active polls, then stop them. Auto-sync (5s) and ETA tick
    // also pause via the same hidden flag (checked inside _autoSyncTick).
    for (const taskId of Object.keys(_activePolls)) {
      // Recover the row filename from the in-memory history (keyed by task_id).
      const fname = (files.find(f => f.task_id === taskId) || {}).file || '';
      _pausedPolls.set(taskId, fname);
      _stopPoll(taskId);
    }
  } else {
    // Resume polls that were active when we went hidden.
    for (const [taskId, fname] of _pausedPolls) {
      pollProgressForRow(taskId, fname);
    }
    _pausedPolls.clear();
    // Also do a one-shot refresh so the UI catches up to any state that
    // changed while we were away.
    loadHistory();
  }
});
document.body.addEventListener('dragover', e => {
  // Only react when the user is actually dragging files — ignore text, images, links.
  if (!e.dataTransfer?.types?.includes('Files')) return;
  e.preventDefault();
  if (!document.getElementById('overlay').classList.contains('open')) openModal('file');
});

// ═══════════════════════════════════════════════════════════════
//  CUSTOM SELECT — dropdown estilizado sobre o <select> nativo.
//  O <select> continua sendo a fonte da verdade (value / evento change /
//  opções populadas dinamicamente seguem funcionando); só trocamos o
//  popup nativo do sistema operacional por uma lista que combina com o app.
// ═══════════════════════════════════════════════════════════════
function enhanceSelects(root = document) {
  root.querySelectorAll('select.select:not([data-cs])').forEach(_initCustomSelect);
}

function _closeAllCustomSelects() {
  document.querySelectorAll('.cs.cs-open').forEach(cs => cs._csClose && cs._csClose());
}

function _initCustomSelect(sel) {
  sel.setAttribute('data-cs', '1');

  const wrap = document.createElement('div');
  wrap.className = 'cs';
  sel.parentNode.insertBefore(wrap, sel);
  wrap.appendChild(sel);
  sel.classList.add('cs-native');
  sel.tabIndex = -1;

  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = 'cs-trigger';
  trigger.setAttribute('aria-haspopup', 'listbox');
  trigger.setAttribute('aria-expanded', 'false');
  const lbl = sel.getAttribute('aria-label');
  if (lbl) trigger.setAttribute('aria-label', lbl);
  trigger.innerHTML = '<span class="cs-value"></span>'
    + '<svg class="cs-chev" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>';

  const menu = document.createElement('div');
  menu.className = 'cs-menu';
  menu.setAttribute('role', 'listbox');

  wrap.appendChild(trigger);
  wrap.appendChild(menu);

  let activeIdx = -1;

  function buildMenu() {
    menu.innerHTML = '';
    Array.from(sel.options).forEach((opt, i) => {
      const item = document.createElement('div');
      item.className = 'cs-option';
      item.setAttribute('role', 'option');
      item.innerHTML = '<span class="cs-opt-label"></span>'
        + '<svg class="cs-check" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>';
      item.querySelector('.cs-opt-label').textContent = opt.textContent;
      if (opt.disabled) item.setAttribute('aria-disabled', 'true');
      // mousedown (not click) para não perder o foco do trigger antes de commitar
      item.addEventListener('mousedown', e => {
        e.preventDefault();
        if (!opt.disabled) commit(i);
      });
      menu.appendChild(item);
    });
    syncValue();
  }

  function syncValue() {
    const o = sel.options[sel.selectedIndex];
    trigger.querySelector('.cs-value').textContent = o ? o.textContent : '';
    Array.from(menu.children).forEach((it, i) => {
      const on = i === sel.selectedIndex;
      it.classList.toggle('selected', on);
      it.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  }

  function setActive(i) {
    const items = menu.children;
    if (activeIdx >= 0 && items[activeIdx]) items[activeIdx].classList.remove('active');
    activeIdx = i;
    if (items[i]) { items[i].classList.add('active'); items[i].scrollIntoView({ block: 'nearest' }); }
  }

  function commit(i) {
    if (i < 0 || i >= sel.options.length || sel.options[i].disabled) return;
    if (sel.selectedIndex !== i) {
      sel.selectedIndex = i;
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    syncValue();
    close();
    trigger.focus();
  }

  function position() {
    const r = trigger.getBoundingClientRect();
    menu.style.width = r.width + 'px';
    menu.style.left = r.left + 'px';
    const h = Math.min(menu.scrollHeight, 280);
    const below = window.innerHeight - r.bottom;
    // Abre para cima se não couber embaixo e houver mais espaço em cima
    if (below < h + 12 && r.top > below) {
      menu.style.top = Math.max(8, r.top - 6 - h) + 'px';
    } else {
      menu.style.top = (r.bottom + 6) + 'px';
    }
  }

  function open() {
    _closeAllCustomSelects();
    wrap.classList.add('cs-open');
    menu.classList.add('open');
    trigger.setAttribute('aria-expanded', 'true');
    position();
    setActive(sel.selectedIndex);
  }
  function close() {
    wrap.classList.remove('cs-open');
    menu.classList.remove('open');
    trigger.setAttribute('aria-expanded', 'false');
    if (activeIdx >= 0 && menu.children[activeIdx]) menu.children[activeIdx].classList.remove('active');
    activeIdx = -1;
  }
  wrap._csClose = close;

  trigger.addEventListener('click', e => {
    e.stopPropagation();
    menu.classList.contains('open') ? close() : open();
  });

  trigger.addEventListener('keydown', e => {
    const isOpen = menu.classList.contains('open');
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!isOpen) { open(); return; }
      let i = activeIdx;
      const step = e.key === 'ArrowDown' ? 1 : -1;
      do { i += step; } while (i >= 0 && i < sel.options.length && sel.options[i].disabled);
      if (i >= 0 && i < sel.options.length) setActive(i);
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      isOpen ? commit(activeIdx) : open();
    } else if (e.key === 'Escape') {
      if (isOpen) { e.preventDefault(); close(); }
    } else if (e.key === 'Tab') {
      close();
    }
  });

  // Mudanças programáticas de valor / opções mantêm o custom em sincronia
  sel.addEventListener('change', syncValue);
  new MutationObserver(buildMenu).observe(sel, { childList: true });

  buildMenu();
}

// Fecha menus ao clicar fora, rolar o container (que não seja o próprio menu) ou redimensionar
document.addEventListener('click', () => _closeAllCustomSelects());
window.addEventListener('resize', () => _closeAllCustomSelects());
document.addEventListener('scroll', e => {
  if (e.target && e.target.closest && e.target.closest('.cs-menu')) return;
  _closeAllCustomSelects();
}, true);

    async function sendUrl(url, model, language, taskType, filterFillers, folder = '') {
        showToast('Baixando e transcrevendo URL...', '');
        try {
            const fd = new FormData();
            fd.append('url',            url);
            fd.append('model',          model);
            fd.append('language',       language);
            fd.append('task',           taskType);
            fd.append('filter_fillers', filterFillers ? 'true' : 'false');
            fd.append('folder',         folder);
            const r = await fetch('/api/transcribe-url', { method: 'POST', body: fd });
            let data = {};
            try { data = await r.json(); } catch {}
            if (!r.ok) { showToast(data.detail || 'Erro ao processar URL.', 'error'); return; }
            document.getElementById('url-input').value = '';
            await loadHistory();
            if (data.task_id) {
                // Drive progress + toast via the regular per-row poller so URL
                // transcriptions get the same UX as file uploads.
                pollProgressForRow(data.task_id, data.filename || url);
            } else {
                showToast('URL enviada para transcrição!', 'success');
                setTimeout(loadHistory, 1500);
            }
        } catch(e) { showToast('Erro: ' + e.message, 'error'); }
    }

    // Ícone de cada extra que veio no mesmo download. São chips na linha do
    // item — clicar baixa o arquivo — em vez de linhas próprias na tabela:
    // capa e legenda são PARTE do item, não itens irmãos dele.
    const _EXTRA_ICONES = {
      'Capa': '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/>',
      'Legendas': '<rect x="2" y="5" width="20" height="14" rx="2"/><line x1="6" y1="11" x2="11" y2="11"/><line x1="14" y1="11" x2="18" y2="11"/><line x1="6" y1="15" x2="15" y2="15"/>',
      'Texto do post': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/>',
      'Metadados': '<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
    };

    function _chipsDeExtras(f) {
      if (!f.extras?.length) return '';
      return f.extras.map(x => `
        <button type="button" class="ftag ftag-extra" title="Ver ${esc(x.label.toLowerCase())} (${formatBytes(x.size_bytes)}) — o download fica dentro"
                onclick="verExtra('${jsAttr(f.file)}', '${jsAttr(x.kind)}', '${jsAttr(x.label)}', event)">
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${_EXTRA_ICONES[x.label] || _EXTRA_ICONES['Metadados']}</svg>${esc(x.label)}
        </button>`).join('');
    }

    function _urlDoExtra(file, kind, inline) {
      return `/api/media-extra/${encodeURIComponent(file)}/`
           + `${encodeURIComponent(kind.replace(/^\./, ''))}${inline ? '?inline=1' : ''}`;
    }

    function baixarExtra(file, kind, ev) {
      ev?.stopPropagation();
      window.location.href = _urlDoExtra(file, kind, false);
    }

    // Ver antes de baixar. Um .srt de 40 minutos ou um .json de metadados não
    // dizem nada pelo nome do arquivo — e baixar para descobrir o que tem
    // dentro é o caminho longo para uma pergunta simples.
    async function verExtra(file, kind, label, ev) {
      ev?.stopPropagation();
      const corpo = document.getElementById('extra-preview-body');
      const titulo = document.getElementById('extra-preview-title');
      if (!corpo) { baixarExtra(file, kind); return; }
      const ov = document.getElementById('extra-preview-overlay');
      if (!ov) {
        // Página em cache com o HTML antigo: o modal não existe. Baixar é o
        // que o usuário queria de qualquer forma — melhor que não fazer nada.
        baixarExtra(file, kind);
        return;
      }
      titulo.textContent = `${label} — ${_nomeCurto(file)}`;
      corpo.innerHTML = '<p class="preview-aviso">Carregando…</p>';
      ov.classList.add('open');
      attachFocusTrap('extra-preview-overlay');

      const baixar = `<div class="preview-acoes">
        <button type="button" class="btn btn-secondary" onclick="baixarExtra('${jsAttr(file)}', '${jsAttr(kind)}')">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
          Baixar para o PC
        </button>
      </div>`;

      if (kind.endsWith('capa.jpg')) {
        corpo.innerHTML = `<img class="preview-capa" alt="Capa de ${esc(_nomeCurto(file))}"
                                src="${_urlDoExtra(file, kind, true)}">` + baixar;
        return;
      }
      try {
        const r = await fetch(_urlDoExtra(file, kind, false));
        if (!r.ok) throw new Error();
        let texto = await r.text();
        // JSON cru numa linha só é ilegível; identado dá para ler de olho.
        if (kind.endsWith('.json')) {
          try { texto = JSON.stringify(JSON.parse(texto), null, 2); } catch {}
        }
        corpo.innerHTML = `<pre class="preview-texto">${esc(texto)}</pre>` + baixar;
      } catch {
        corpo.innerHTML = '<p class="preview-aviso">Não foi possível abrir este arquivo.</p>' + baixar;
      }
    }

    function _nomeCurto(file) {
      // A visualização é chamada das duas abas: procura na Biblioteca e, se o
      // item não estiver carregado lá, no histórico de transcrições.
      const m = _mediaFiles.find(x => x.file === file)
             || files.find(x => x.file === file);
      return (m?.name || file).replace(/\.[^.]+$/, '');
    }

    function fecharPreviewExtra() {
      const ov = document.getElementById('extra-preview-overlay');
      if (!ov) return;
      ov.classList.remove('open');
      detachFocusTrap('extra-preview-overlay');
    }

    function updateQualityOptions() {
        const typeSelect = document.getElementById('dl-type-select').value;
        const qualSelect = document.getElementById('dl-quality-select');
        qualSelect.innerHTML = '';
        if (typeSelect === 'video') {
            qualSelect.innerHTML = `
              <option value="best">Melhor (Máxima)</option>
              <option value="1080p">1080p</option>
              <option value="720p">720p</option>
              <option value="480p">480p</option>
            `;
        } else {
            qualSelect.innerHTML = `
              <option value="best">Melhor Original</option>
              <option value="worst">Menor Espaço</option>
            `;
        }
    }

    // Track active media-refresh intervals so concurrent downloads don't stack timers.
    const _mediaRefreshIntervals = new Set();
    function _stopMediaRefresh(id) {
        clearInterval(id);
        _mediaRefreshIntervals.delete(id);
    }

    async function startDownloadOnly() {
        const urlVal = document.getElementById('url-input')?.value?.trim();
        const mediaType = document.getElementById('dl-type-select').value;
        const quality = document.getElementById('dl-quality-select').value;

        if (!urlVal) { showToast('Cole uma URL do YouTube válida.', 'error'); return; }
        closeModal();
        showToast(`Baixando apenas o ${mediaType === 'video' ? 'vídeo' : 'áudio'}...`, '');

        try {
            const fd = new FormData();
            fd.append('url', urlVal);
            fd.append('media_type', mediaType);
            fd.append('quality', quality);

            const r = await fetch('/api/yt-download-only', { method: 'POST', body: fd });
            let data = {};
            try { data = await r.json(); } catch {}
            if (!r.ok) { showToast(data.detail || 'Erro ao agendar URL.', 'error'); return; }
            showToast('Mídia adicionada na fila de downloads!', 'success');
            document.getElementById('url-input').value = '';
            if (PAGE_ID !== 'biblioteca') {
                // Fora da Biblioteca: o toast sobrevive à navegação e a lista de
                // lá acompanha o progresso (_ensureMediaProgressPolling).
                irParaPaginaComAviso('biblioteca', 'Mídia adicionada na fila de downloads!', 'success');
                return;
            }
            // NOTE: this is a download-only task — its row lives in the Media tbody,
            // not in the Transcriptions tbody. We intentionally do NOT call
            // pollProgressForRow here (it would try to update a non-existent row in
            // the transcriptions table). Progress is reflected via media list refresh.
            if (typeof loadMedia === 'function') setTimeout(loadMedia, 1500);

            const intervalId = setInterval(() => {
                if (typeof loadMedia === 'function') loadMedia();
            }, 5000);
            _mediaRefreshIntervals.add(intervalId);
            // Auto-stop the refresh after 2 minutes (download usually completes by then).
            setTimeout(() => _stopMediaRefresh(intervalId), 120000);
        } catch(e) { showToast('Erro: ' + e.message, 'error'); }
    }

// Ícones SVG inline (mesma linguagem visual do app — nada de emoji).
const _SIC = {
  play: '<polygon points="6 4 19 12 6 20 6 4"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
  heart: '<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/>',
  comment: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  share: '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
  dl: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="3" y2="15"/>',
  ext: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  film: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18M17 3v18M3 7.5h4M3 12h18M3 16.5h4M17 7.5h4M17 16.5h4"/>',
  image: '<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/>',
  layers: '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
  zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
  hash: '<line x1="4" x2="20" y1="9" y2="9"/><line x1="4" x2="20" y1="15" y2="15"/><line x1="10" x2="8" y1="3" y2="21"/><line x1="16" x2="14" y1="3" y2="21"/>',
  filetext: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" x2="8" y1="13" y2="13"/><line x1="16" x2="8" y1="17" y2="17"/>',
  chart: '<line x1="12" x2="12" y1="20" y2="10"/><line x1="18" x2="18" y1="20" y2="4"/><line x1="6" x2="6" y1="20" y2="16"/>',
  check: '<polyline points="20 6 9 17 4 12"/>',
};
function sic(name) { return `<svg class="sic" viewBox="0 0 24 24" aria-hidden="true">${_SIC[name] || ''}</svg>`; }

// ═══ Tema claro/escuro (padrão claro; escolha salva no localStorage) ═══
const _THEME_ICONS = {
  // Em tema CLARO mostramos a lua (clique = ir pro escuro)
  light: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
  // Em tema ESCURO mostramos o sol (clique = voltar pro claro)
  dark: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>',
};
function _currentTheme() {
  return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
}
function _updateThemeIcon() {
  const icon = document.getElementById('theme-icon');
  if (icon) icon.innerHTML = _THEME_ICONS[_currentTheme()];
  const btn = document.getElementById('theme-toggle');
  if (btn) btn.title = _currentTheme() === 'dark' ? 'Mudar para tema claro' : 'Mudar para tema escuro';
}
function toggleTheme() {
  const next = _currentTheme() === 'dark' ? 'light' : 'dark';
  if (next === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
  else document.documentElement.removeAttribute('data-theme');   // sem atributo = claro (padrão)
  try { localStorage.setItem('whisper-theme', next); } catch (e) {}
  _updateThemeIcon();
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _updateThemeIcon);
else _updateThemeIcon();

// ── Carrosséis (IA): status em Configurações (SÓ leitura: as chaves ficam no .env) ──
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
    const r = await fetch('/api/carousel/config');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    cfg = await r.json();
  } catch (e) {
    const p = document.createElement('p');
    p.className = 'car-error';
    p.textContent = 'Não consegui consultar o status: ' + (e && e.message ? e.message : 'erro desconhecido');
    box.replaceChildren(p);
    return;
  }
  // v2: as chaves e os provedores ficam em Configurações de IA (/admin/ia), cifrados no servidor.
  const ai = cfg.ai_status || {};
  const nomes = { text: 'IA de texto', image: 'IA de imagens', transcribe: 'Transcrição' };
  const rows = Object.keys(nomes).map((k) => {
    const b = ai[k] || {};
    return linha(b.ok !== false, nomes[k] + ': ' + (b.ok !== false
      ? (b.provider_label || 'configurada') + (b.model ? ' · ' + b.model : '')
      : 'não configurada'));
  });
  const renderOk = !!(cfg.render && cfg.render.ok);
  const rr = linha(renderOk, 'Exportação de imagens: ' + (renderOk ? 'disponível' : 'indisponível (abra o ego lite)'));
  if (!renderOk && cfg.render && cfg.render.reason) rr.title = String(cfg.render.reason);
  rows.push(rr);
  const dica = document.createElement('p');
  dica.className = 'car-hint';
  const link = document.createElement('a');
  link.href = '/admin/ia';
  link.textContent = 'aba IA: texto, imagens e transcrição';
  dica.append('Chaves, modelos, prompts, preços e limite de gastos ficam na ', link, '.');
  rows.push(dica);
  box.replaceChildren(...rows);
}
