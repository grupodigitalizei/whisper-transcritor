// ═══════════════════════════════════════════════════════════════
//  STATE
// ═══════════════════════════════════════════════════════════════
let selected = new Set();
let _mediaSelected = new Set();
const _mediaView = { type: 'all' }; // 'all' | 'audio' | 'video' | 'image'
let _viewerFile  = null;
let _viewerData  = {};


// Retry do estado de erro — o usuário precisa de um caminho de volta,
// não só de um ícone triste (regra 182).
async function retryLoadHistory() {
  _listState = 'loading';
  renderFiles();
  await loadHistory();
  loadStats?.();
}

// Publica/despublica UM item, pelo menu de três pontinhos.
async function setFileVisibility(id, makePublic) {
  closeAllDDs();
  const f = files.find(x => x.id === id);
  if (makePublic) {
    const ok = await showConfirm({
      title: 'Publicar para os funcionários',
      message: `"${f?.name || id}" passa a aparecer na Área Pública — qualquer pessoa `
             + 'com a senha de acesso vai poder ler a transcrição e baixar o vídeo/áudio.',
      confirmText: 'Publicar',
    });
    if (!ok) return;
  }
  try {
    await _applyVisibility([id], makePublic);
    await loadHistory();
    showToast(makePublic ? 'Publicado na Área Pública.' : 'Item voltou a ser privado.', 'success');
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// Publica/despublica os itens marcados (barra de lote).
async function publishSelected(makePublic) {
  const ids = selectedVisibleIds();
  if (!ids.length) { showToast('Selecione ao menos um item.', 'error'); return; }
  const ok = await showConfirm({
    title: makePublic ? 'Publicar para os funcionários' : 'Tornar privado',
    message: makePublic
      ? `${ids.length} ${ids.length === 1 ? 'item vai' : 'itens vão'} aparecer na Área Pública — `
        + 'quem tem a senha de acesso poderá ler as transcrições e baixar as mídias.'
      : `${ids.length} ${ids.length === 1 ? 'item sai' : 'itens saem'} da Área Pública e volta`
        + `${ids.length === 1 ? '' : 'm'} a ser visível só para você.`,
    confirmText: makePublic ? 'Publicar' : 'Tornar privado',
  });
  if (!ok) return;
  try {
    const res = await _applyVisibility(ids, makePublic);
    selected.clear();
    await loadHistory();
    syncBulkBar();
    showToast(`${res.changed} ${res.changed === 1 ? 'item atualizado' : 'itens atualizados'}.`, 'success');
  } catch (e) {
    showToast(e.message, 'error');
  }
}

function moveSelectedToFolder() {
  const ids = selectedVisibleIds();
  if (!ids.length) {
    showToast('Selecione ao menos um arquivo.', 'error');
    return;
  }
  openFolderPicker(ids);
}

// ═══════════════════════════════════════════════════════════════
//  VIEW CONTROLS (sort / filter / folder / queue summary)
// ═══════════════════════════════════════════════════════════════
function setStatusFilter(status) {
  _view.statusFilter = status;
  document.querySelectorAll('.chip[data-status]').forEach(el => {
    el.setAttribute('aria-pressed', el.dataset.status === status);
  });
  const sel = document.getElementById('status-filter-select');
  if (sel) sel.value = status;
  renderFiles();
}

// Filtra por disponibilidade do arquivo original (áudio/vídeo em uploads/) —
// independente do status: dá pra ver, por exemplo, só os erros cujo original
// já foi apagado (não dá mais pra reprocessar sem reenviar).
function setOriginalFilter(kind) {
  _view.originalFilter = kind;
  document.querySelectorAll('.chip[data-original]').forEach(el => {
    el.setAttribute('aria-pressed', el.dataset.original === kind);
  });
  const sel = document.getElementById('original-filter-select');
  if (sel) sel.value = kind;
  renderFiles();
}

function setFolderFilter(folder) {
  _view.folderFilter = folder || 'all';
  renderFiles();
}

function setSort(key) {
  if (_view.sortKey === key) {
    _view.sortDir = _view.sortDir === 'asc' ? 'desc' : 'asc';
  } else {
    _view.sortKey = key;
    // Sensible default direction per column
    _view.sortDir = (key === 'date') ? 'desc' : 'asc';
  }
  renderFiles();
}

function _renderSortIndicators() {
  document.querySelectorAll('.files-table th.sortable').forEach(th => {
    const active = th.dataset.sort === _view.sortKey;
    const arrow = th.querySelector('.sort-arrow');
    if (!active) {
      th.removeAttribute('aria-sort');
      if (arrow) arrow.textContent = '↕';
    } else {
      th.setAttribute('aria-sort', _view.sortDir === 'asc' ? 'ascending' : 'descending');
      if (arrow) arrow.textContent = _view.sortDir === 'asc' ? '↑' : '↓';
    }
  });
}

// Contagens dos chips de Status e de Arquivo Original. Cada grupo reflete a
// busca + pasta atual + o filtro do OUTRO grupo (mas nunca o próprio) — é o
// padrão de filtros combináveis: escolher "Erro" não deve zerar a contagem
// de "Disponível", e vice-versa. Antes disso, as contagens usavam a
// biblioteca inteira e ficavam erradas assim que você entrava numa pasta.
function _renderStatusFilterCounts() {
  const folderScoped = _filterByFolder(_filterBySearch(_filterByVisibility(files)));

  const forStatus = _view.originalFilter === 'all' ? folderScoped
    : folderScoped.filter(f => _view.originalFilter === 'available' ? f.has_original : !f.has_original);
  const counts = { all: forStatus.length, queued: 0, processing: 0, done: 0, error: 0 };
  for (const f of forStatus) counts[f.status] = (counts[f.status] || 0) + 1;
  const statusLabels = { all: 'Todos', queued: 'Aguardando', processing: 'Processando', done: 'Concluído', error: 'Erro' };
  for (const k of Object.keys(counts)) {
    const el = document.getElementById('chip-count-' + k);
    if (el) el.textContent = counts[k];
    const opt = document.getElementById('opt-status-' + k);
    if (opt) opt.textContent = `${statusLabels[k]} (${counts[k]})`;
  }

  const forOriginal = _view.statusFilter === 'all' ? folderScoped
    : folderScoped.filter(f => f.status === _view.statusFilter);
  let available = 0, missing = 0;
  for (const f of forOriginal) { if (f.has_original) available++; else missing++; }
  const elAvail = document.getElementById('chip-count-original-available');
  const elMiss  = document.getElementById('chip-count-original-missing');
  if (elAvail) elAvail.textContent = available;
  if (elMiss)  elMiss.textContent  = missing;
  const optAvail = document.getElementById('opt-original-available');
  const optMiss  = document.getElementById('opt-original-missing');
  if (optAvail) optAvail.textContent = `Disponível (${available})`;
  if (optMiss)  optMiss.textContent  = `Apagado (${missing})`;
}

// Sync the mobile "current folder" label + o breadcrumb do header
function _syncFolderButtonLabel() {
  const v = _view.folderFilter;
  const folderName = v === 'all' ? 'Todas'
                   : v === '__root__' ? 'Sem pasta'
                   : v.split('/').slice(-1)[0];
  const el = document.getElementById('current-folder-label');
  if (el) el.textContent = v === 'all' ? 'Pastas' : folderName;
  const bc = document.getElementById('breadcrumb-folder');
  if (bc) bc.textContent = folderName;
}

function _renderQueueSummary() {
  const box  = document.getElementById('queue-summary');
  const text = document.getElementById('queue-summary-text');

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

  // Stat card no topo
  const statVal = document.getElementById('stat-queue');
  const statSub = document.getElementById('stat-queue-sub');
  if (statVal && statSub) {
    statVal.textContent = count;
    if (count === 0) statSub.textContent = 'nenhuma transcrição pendente';
    else if (totalSecs > 0) statSub.textContent = `~${fmtSecs(totalSecs)} restantes`;
    else statSub.textContent = 'aguardando ou processando';
  }

  const eta  = document.getElementById('queue-summary-eta');
  const fill = document.getElementById('queue-summary-fill');
  if (!box || !text) return;
  if (count === 0) { box.classList.remove('show'); return; }
  box.classList.add('show');

  // Label: contagem de cada grupo — sem repetir "total" duas vezes como antes.
  const parts = [];
  if (inProgress.length) parts.push(`${inProgress.length} em transcrição`);
  if (queued.length) {
    let s = `${queued.length} na fila`;
    if (queuedUnknown > 0) s += ` (${queuedUnknown} sem estimativa)`;
    parts.push(s);
  }
  text.textContent = parts.join(' · ');

  // ETA: um único número, à direita — soma de tudo que falta.
  if (eta) eta.textContent = totalSecs > 0 ? `~${fmtSecs(totalSecs)} restantes` : '';

  // Barra: progresso real do(s) item(ns) em transcrição agora (0 se nada
  // começou ainda, só tem coisa na fila esperando a vaga de concorrência).
  if (fill) {
    let pct = 0;
    if (inProgress.length) {
      const sum = inProgress.reduce((s, f) => {
        const p = (typeof f._phaseProgress === 'number') ? f._phaseProgress
                : (typeof f._progress === 'number')      ? f._progress : 0;
        return s + p;
      }, 0);
      pct = sum / inProgress.length;
    }
    // scaleX sobre trilho de largura fixa, não `width` (regra 137): width
    // dispara layout a cada frame; transform só dispara composite.
    fill.style.transform = `scaleX(${Math.max(0, Math.min(100, pct)) / 100})`;
  }
}

function promptMoveToFolder(id) {
  closeAllDDs();
  openFolderPicker(id);
}

async function promptRenameFile(id) {
  closeAllDDs();
  const f = files.find(x => x.id === id);
  if (!f) return;
  const newName = await showPrompt({
    title: 'Renomear transcrição',
    initialValue: f.name,
    confirmText: 'Renomear',
    iconKind: 'edit',
    validator: (val) => {
      const v = (val || '').trim();
      if (!v) return 'O nome não pode ficar em branco.';
      if (v.length > 150) return 'Máximo de 150 caracteres.';
      if (/[\/\\\x00]/.test(v)) return 'O nome não pode conter /, \\ ou caracteres de controle.';
      return null;
    }
  });
  if (newName === null) return;
  const clean = newName.trim();
  if (!clean || clean === f.name) return;
  try {
    const fd = new FormData();
    fd.append('new_name', clean);
    const res = await fetch(`/api/rename/${encodeURIComponent(f.file)}`, { method: 'POST', body: fd });
    if (!res.ok) {
      let msg = 'Erro ao renomear.';
      try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
      showToast(msg, 'error');
      return;
    }
    f.name = clean;
    renderFiles();
    // Se o visualizador estiver aberto para este mesmo arquivo, atualiza o título ali também
    if (_viewerFile && _viewerFile.id === id) {
      _viewerFile.name = clean;
      const titleEl = document.getElementById('viewer-title');
      if (titleEl) titleEl.textContent = clean;
    }
    showToast(`Renomeado para "${clean}".`, 'success');
  } catch {
    showToast('Erro ao renomear.', 'error');
  }
}

// ═══════════════════════════════════════════════════════════════
//  ESTADO NA URL — busca, filtros e ordenação (regras 433/578)
//  Sem isto o usuário não consegue favoritar uma visão, compartilhar um link
//  filtrado, usar o botão Voltar, e um F5 perdia tudo.
// ═══════════════════════════════════════════════════════════════
// Só grava na URL o que difere do padrão, para o endereço ficar curto e legível.
const _VIEW_URL_DEFAULTS = {
  q: '', status: 'all', orig: 'all', pasta: 'all',
  vis: 'all', ord: 'date', dir: 'desc',
};
const _VIEW_URL_MAP = {
  q:      ['search',         v => v],
  status: ['statusFilter',   v => v],
  orig:   ['originalFilter', v => v],
  pasta:  ['folderFilter',   v => v],
  vis:    ['visibility',     v => v],
  ord:    ['sortKey',        v => v],
  dir:    ['sortDir',        v => v],
};

let _urlSyncTimer = null;

function _syncViewToUrl() {
  // Debounce: digitar na busca não pode gerar uma entrada de histórico por tecla.
  clearTimeout(_urlSyncTimer);
  _urlSyncTimer = setTimeout(() => {
    const params = new URLSearchParams();
    for (const [param, [chave]] of Object.entries(_VIEW_URL_MAP)) {
      const valor = _view[chave];
      if (valor !== undefined && String(valor) !== String(_VIEW_URL_DEFAULTS[param])) {
        params.set(param, String(valor));
      }
    }
    const qs = params.toString();
    const alvo = location.pathname + (qs ? '?' + qs : '') + location.hash;
    // replaceState, não pushState: cada ajuste de filtro não merece uma entrada
    // no histórico — o Voltar deve sair da página, não desfazer filtro por filtro.
    if (alvo !== location.pathname + location.search + location.hash) {
      try { history.replaceState(null, '', alvo); } catch {}
    }
  }, 300);
}

// Lê a URL para dentro de _view. Valida cada valor contra a lista de opções
// aceitas — parâmetro inventado à mão não pode quebrar o render.
const _VIEW_URL_VALIDOS = {
  statusFilter:   ['all', 'queued', 'processing', 'done', 'error'],
  originalFilter: ['all', 'available', 'missing'],
  visibility:     ['all', 'public'],
  sortKey:        ['name', 'date', 'mode', 'status'],
  sortDir:        ['asc', 'desc'],
};

function _hydrateViewFromUrl() {
  let mudou = false;
  const params = new URLSearchParams(location.search);
  for (const [param, [chave]] of Object.entries(_VIEW_URL_MAP)) {
    if (!params.has(param)) continue;
    const bruto = params.get(param);
    const validos = _VIEW_URL_VALIDOS[chave];
    if (validos && !validos.includes(bruto)) continue;   // ignora valor inválido
    _view[chave] = bruto;
    mudou = true;
  }
  if (mudou) {
    // Espelha nos controles visíveis, senão a tela mente sobre o próprio estado.
    const busca = _view.search || '';
    for (const id of ['topbar-search-input', 'search-input']) {
      const el = document.getElementById(id);
      if (el) el.value = busca;
    }
    if (busca) {
      const bar = document.getElementById('search-bar');
      const btn = document.getElementById('search-toggle');
      if (bar) bar.classList.add('open');
      if (btn) { btn.classList.add('active'); btn.setAttribute('aria-expanded', 'true'); }
    }
  }
  return mudou;
}

// Voltar/Avançar do navegador reidrata a visão em vez de não fazer nada.
window.addEventListener('popstate', () => {
  _hydrateViewFromUrl();
  renderFiles();
});

// Canonical ordering for the "status" column sort.
const _STATUS_ORDER = { processing: 0, queued: 1, done: 2, error: 3 };

function _cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }

function _sortValue(f, key) {
  switch (key) {
    case 'name':   return (f.name || '').toLowerCase();
    case 'mode':   return (f.mode || '').toLowerCase();
    case 'status': return _STATUS_ORDER[f.status] ?? 99;
    // Date: queued_at is epoch seconds; falls back to 0 for legacy entries.
    // Entries are already in "newest first" insertion order on load, so we
    // use array index as a tiebreaker stored on the object (see applyPipeline).
    case 'date':
    default:       return f.queued_at || 0;
  }
}

// Filtro de busca por nome — extraído pra ser reaproveitado nas contagens dos chips.
function _filterBySearch(arr) {
  const q = _view.search.trim().toLowerCase();
  return q ? arr.filter(f => (f.name || '').toLowerCase().includes(q)) : arr;
}


function applyPipeline(allFiles) {
  // Stamp each file with its original array index so we have a stable
  // tiebreaker for date sorting of legacy entries without queued_at.
  const stamped = allFiles.map((f, i) => ({ ...f, _order: i }));
  let arr = _filterBySearch(_filterByVisibility(stamped));
  if (_view.statusFilter !== 'all') arr = arr.filter(f => f.status === _view.statusFilter);
  if (_view.originalFilter !== 'all') {
    arr = arr.filter(f => _view.originalFilter === 'available' ? f.has_original : !f.has_original);
  }
  arr = _filterByFolder(arr);
  const key = _view.sortKey;
  const dir = _view.sortDir === 'asc' ? 1 : -1;
  arr.sort((a, b) => {
    const av = _sortValue(a, key);
    const bv = _sortValue(b, key);
    const c = _cmp(av, bv);
    // Tiebreaker: original order (so sort is stable + legacy dates keep their order)
    if (c !== 0) return c * dir;
    return (a._order - b._order) * (key === 'date' ? dir : 1);
  });
  return arr;
}

function _getVisibleFiles() { return applyPipeline(files); }

// Signature used to decide whether a given row needs DOM work
function _rowSignature(f) {
  return [
    f.id, f.status, f.name, f.date, f.dur, f.mode, f.folder || '',
    f.source || '', f.has_original ? '1' : '0', f.url || '',
    f.visibility || '', selected.has(f.id) ? '1' : '0',
  ].join('|');
}

// Track last-rendered signatures so we can skip rebuilds when nothing changed.
const _renderedRowSigs = new Map();

function _buildRowInner(f) {
  return `
      <td class="col-check">
        <input type="checkbox" class="checkbox" aria-label="Selecionar ${esc(f.name)}"
          ${selected.has(f.id)?'checked':''}
          onclick="handleCheckboxClick('${jsAttr(f.id)}', this, event)" />
      </td>
      <td>
        <div class="file-name-row">
          ${f.has_original ? _fileTypeIconHtml(f.file) : ''}
          <div class="file-name">${esc(f.name)}</div>
        </div>
        <div class="file-tags">
          ${f.source === 'url'
            ? `<span class="ftag ftag-url" title="Adicionado via URL (yt-dlp)"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>URL</span>`
            : `<span class="ftag ftag-upload" title="Adicionado por upload"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>Upload</span>`}
          ${(f.visibility === 'public' && _me.is_admin)
            ? `<span class="ftag ftag-public" title="Visível para os funcionários na Área Pública"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>Pública</span>`
            : ''}
          ${f.has_original
            ? `<button type="button" class="ftag ftag-orig-ok ftag-clicavel" title="O arquivo de áudio/vídeo original está na Biblioteca de Mídia — clique para abri-lo lá" onclick="irParaBiblioteca('${jsAttr(f.file)}')"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>Original na Biblioteca</button>`
            : `<span class="ftag ftag-orig-gone" title="Arquivo original foi apagado — a transcrição continua disponível"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg>Original apagado</span>`}
          ${_chipsDeExtras(f)}
        </div>
      </td>
      <td class="col-date" data-label="Enviado"><div class="file-date">${esc(f.date)}</div></td>
      <td class="col-dur" data-label="Duração"><div class="file-dur">${esc(f.dur)}</div></td>
      <td class="col-mode" data-label="Modelo"><span class="mode-badge">${esc(f.mode)}</span></td>
      <td class="col-status" data-label="Status">${renderStatus(f.status, f)}</td>
      <td class="col-actions">
        <div class="action-wrap">
          <button type="button" class="dots-btn" aria-label="Ações — ${esc(f.name)}" aria-haspopup="menu" aria-expanded="false"
            onclick="toggleDD('${jsAttr(f.id)}',this,event)">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="19" r="1" fill="currentColor"/></svg>
          </button>
          <div class="dropdown" id="dd-${esc(f.id)}" role="menu">
            ${(f.status === 'queued' || f.status === 'processing') ? `
            <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="cancelTranscriptionById('${jsAttr(f.task_id || '')}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>
              Cancelar transcrição
            </div>` : (f.status === 'error' || f.status === 'cancelled') ? `
            ${f.status === 'error' ? `
            <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="viewError('${jsAttr(f.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
              Ver log de erro
            </div>` : ''}
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="retryFile('${jsAttr(f.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>
              Tentar novamente
            </div>
            <div class="dd-sep"></div>` : `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="viewFile('${jsAttr(f.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
              Ver transcrição
            </div>`}
            ${f.status === 'done' ? `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlFile('${jsAttr(f.id)}','txt')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
              Baixar TXT
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlFile('${jsAttr(f.id)}','srt')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>
              Baixar SRT (legendas)
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlFile('${jsAttr(f.id)}','timestamps')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
              Baixar Timestamps
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlFile('${jsAttr(f.id)}','json')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
              Baixar JSON
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlFile('${jsAttr(f.id)}','md')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="9" y1="13" x2="15" y2="13"/><line x1="9" y1="17" x2="13" y2="17"/></svg>
              Baixar MD (Markdown)
            </div>
            ${f.has_original ? `
            <div class="dd-sep"></div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlOriginalMedia('${jsAttr(f.file)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/></svg>
              Baixar arquivo original (áudio/vídeo)
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlWithOriginal('${jsAttr(f.file)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 8v13H3V8"/><path d="M1 3h22v5H1z"/><line x1="10" y1="12" x2="14" y2="12"/></svg>
              Baixar tudo em ZIP (transcrição + original + extras)
            </div>
            <div class="dd-sep"></div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="irParaBiblioteca('${jsAttr(f.file)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="7" y="3" width="14" height="14" rx="2"/><path d="M3 7v12a2 2 0 0 0 2 2h12"/></svg>
              Ver na Biblioteca de Mídia
            </div>` : ''}
            ${(f.extras || []).length ? `<div class="dd-sep"></div>` + f.extras.map(x => `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="verExtra('${jsAttr(f.file)}', '${jsAttr(x.kind)}', '${jsAttr(x.label)}', event)">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${_EXTRA_ICONES[x.label] || _EXTRA_ICONES['Metadados']}</svg>
              Ver ${esc(x.label.toLowerCase())} (baixar dentro)
            </div>`).join('') : ''}
            <div class="dd-sep"></div>` : ''}
            ${f.url ? `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="openOriginalLink('${jsAttr(f.url)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
              Abrir link original
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="copyOriginalLink('${jsAttr(f.url)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
              Copiar link original
            </div>
            <div class="dd-sep"></div>` : ''}
            ${_me.is_admin ? (f.visibility === 'public' ? `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="setFileVisibility('${jsAttr(f.id)}', false)">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
              Tornar privado
            </div>` : `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="setFileVisibility('${jsAttr(f.id)}', true)">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
              Publicar na Área Pública
            </div>`) + '<div class="dd-sep"></div>' : ''}
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="promptRenameFile('${jsAttr(f.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/></svg>
              Renomear
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="promptMoveToFolder('${jsAttr(f.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
              Mover para pasta${f.folder ? ` (${esc(f.folder)})` : ''}
            </div>
            <div class="dd-sep"></div>
            <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteFile('${jsAttr(f.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>
              Excluir arquivo
            </div>
          </div>
        </div>
      </td>`;
}

let _tbodyDelegationAttached = false;
function _attachTbodyDelegation(tbody) {
  if (_tbodyDelegationAttached) return;
  // Event delegation — one listener on tbody survives re-renders
  tbody.addEventListener('click', e => {
    const tr = e.target.closest('tr');
    if (!tr) return;
    if (e.target.closest('.action-wrap') || e.target.closest('input[type="checkbox"]')) return;
    const id = tr.dataset.id;
    if (!id) return;
    // Clicking the error badge opens error viewer
    if (e.target.closest('.status-badge.error')) { viewError(id); return; }
    const f = files.find(x => x.id === id);
    if (f && f.status === 'error') { viewError(id); return; }
    if (f && (f.status === 'queued' || f.status === 'processing')) return;
    viewFile(id);
  });
  _tbodyDelegationAttached = true;
}

function renderFiles(dataOverride) {
  // If no explicit data passed, apply the current view pipeline.
  const data = dataOverride || _getVisibleFiles();
  // Espelha a visão na URL (debounced). Ancorado aqui de propósito: é o funil
  // por onde passa toda mudança de busca/filtro/pasta/ordenação.
  if (!dataOverride) _syncViewToUrl();
  const tbody = document.getElementById('files-tbody');
  const empty = document.getElementById('empty-state');
  const table = tbody.closest('table');

  _renderSortIndicators();
  _syncFolderButtonLabel();
  _renderStatusFilterCounts();
  _renderQueueSummary();
  _attachTbodyDelegation(tbody);

  const skel = document.getElementById('files-skeleton');

  // Carregando o primeiro lote: mostra o skeleton (que espelha a estrutura
  // real da tabela) e NADA de "nenhuma transcrição" — seria status falso.
  if (_listState === 'loading' && !files.length) {
    tbody.innerHTML = '';
    _renderedRowSigs.clear();
    table.style.display = 'none';
    empty.style.display = 'none';
    if (skel) skel.classList.add('show');
    return;
  }
  if (skel) skel.classList.remove('show');

  if (!data.length) {
    tbody.innerHTML = '';
    _renderedRowSigs.clear();
    table.style.display = 'none';
    empty.style.display = 'flex';
    _syncEmptyStateCopy();
    return;
  }
  table.style.display = '';
  empty.style.display = 'none';

  // Build a quick lookup of current DOM rows by id, plus the desired-order list.
  const currentRows = new Map();
  for (const tr of Array.from(tbody.children)) currentRows.set(tr.dataset.id, tr);

  const desiredIds = new Set();
  const newSigs = new Map();

  // Single pass: insert/update rows in desired order
  data.forEach((f, i) => {
    const id = f.id;
    desiredIds.add(id);
    const sig = _rowSignature(f);
    newSigs.set(id, sig);
    let tr = currentRows.get(id);
    if (!tr) {
      tr = document.createElement('tr');
      tr.dataset.id = id;
      tr.innerHTML = _buildRowInner(f);
    } else if (_renderedRowSigs.get(id) !== sig) {
      tr.innerHTML = _buildRowInner(f);
    }
    const existing = tbody.children[i];
    if (existing !== tr) tbody.insertBefore(tr, existing || null);
  });

  // Remove rows no longer in the view
  for (const [id, tr] of currentRows) {
    if (!desiredIds.has(id)) tr.remove();
  }

  _renderedRowSigs.clear();
  for (const [id, sig] of newSigs) _renderedRowSigs.set(id, sig);
}

// ═══════════════════════════════════════════════════════════════
//  SEARCH
// ═══════════════════════════════════════════════════════════════
// O estado vazio muda de sentido conforme a aba: na aba pública o problema não
// é "não há transcrição", é "nada foi publicado ainda" — e o botão de enviar
// arquivo ali criaria um item PRIVADO, o que confundiria.
// Há filtro ativo além do padrão? (status, origem, tipo, pasta)
function _hasActiveFilter() {
  return !!(
    (_view.statusFilter   && _view.statusFilter   !== 'all') ||
    (_view.originalFilter && _view.originalFilter !== 'all') ||
    (_view.folderFilter   && _view.folderFilter   !== 'all')
  );
}

// "Nada aqui" colapsa três situações diferentes em uma. Cada uma tem texto
// próprio E ação própria: limpar a busca, limpar os filtros, ou criar o
// primeiro item. Regra 181.
function _syncEmptyStateCopy() {
  const title = document.getElementById('empty-title');
  const sub   = document.getElementById('empty-sub');
  const cta   = document.getElementById('empty-cta');
  if (!title || !sub) return;

  const setCta = (label, handler, show = true) => {
    if (!cta) return;
    cta.style.display = show ? '' : 'none';
    if (!show) return;
    cta.textContent = label;          // remove o ícone do CTA padrão
    cta.onclick     = handler;
  };

  // 1) Falha de carregamento — o que falhou + como tentar de novo.
  if (_listState === 'error' && !files.length) {
    title.textContent = 'Não conseguimos carregar suas transcrições';
    sub.textContent   = 'O servidor não respondeu. Suas transcrições continuam salvas no disco — é só tentar de novo.';
    setCta('Tentar novamente', () => retryLoadHistory());
    return;
  }

  const q = (_view.search || '').trim();

  // 2) Busca sem resultado — repete o termo e mantém um caminho de saída.
  if (q) {
    title.textContent = `Nenhum resultado para “${q}”`;
    sub.textContent   = 'Confira a grafia ou limpe a busca para ver todas as transcrições.';
    setCta('Limpar busca', () => {
      _view.search = '';
      const a = document.getElementById('topbar-search-input');
      const b = document.getElementById('search-input');
      if (a) a.value = ''; if (b) b.value = '';
      renderFiles();
    });
    return;
  }

  // 3) Filtro sem resultado — a ação relaxa o filtro, não manda criar item.
  if (_hasActiveFilter() && files.length) {
    title.textContent = 'Nenhuma transcrição com esses filtros';
    sub.textContent   = 'Existem transcrições, mas nenhuma corresponde à combinação de filtros aplicada.';
    setCta('Limpar filtros', () => {
      _view.statusFilter   = 'all';
      _view.originalFilter = 'all';
      _view.folderFilter   = 'all';
      renderFiles();
    });
    return;
  }

  // 4) Vazio educativo — ensina a função da área e oferece a ação principal.
  const isPublicTab = _view.visibility === 'public';
  if (isPublicTab) {
    title.textContent = 'Nada publicado ainda';
    sub.textContent   = 'Vá em Transcrições, selecione o que a equipe pode ver e clique em Publicar.';
    setCta('', null, false);
  } else {
    title.textContent = 'Nenhuma transcrição ainda';
    sub.textContent   = 'Envie um áudio ou vídeo e a transcrição fica pronta em minutos.';
    setCta('Transcrever primeiro arquivo', () => openModal('file'));
  }
}

function toggleSearch() {
  const bar = document.getElementById('search-bar');
  const btn = document.getElementById('search-toggle');
  const open = bar.classList.toggle('open');
  btn.classList.toggle('active', open);
  btn.setAttribute('aria-expanded', open);
  if (open) document.getElementById('search-input').focus();
  else { document.getElementById('search-input').value = ''; _view.search = ''; renderFiles(); }
}

function filterFiles(q) {
  _view.search = q || '';
  renderFiles();
}

// ═══════════════════════════════════════════════════════════════
//  SELECTION
// ═══════════════════════════════════════════════════════════════
let _lastCheckedId = null;

// Shift+click extends selection from the last clicked checkbox to this one,
// applying the current click's checked state to every row in between.
function handleCheckboxClick(id, cb, ev) {
  ev.stopPropagation();
  const checked = cb.checked; // native click has already toggled
  if (ev.shiftKey && _lastCheckedId && _lastCheckedId !== id) {
    const visible = _getVisibleFiles();
    const a = visible.findIndex(f => f.id === _lastCheckedId);
    const b = visible.findIndex(f => f.id === id);
    if (a !== -1 && b !== -1) {
      const [lo, hi] = a < b ? [a, b] : [b, a];
      for (let i = lo; i <= hi; i++) {
        const fid = visible[i].id;
        checked ? selected.add(fid) : selected.delete(fid);
      }
      // Shift+click in some browsers drags a text selection — clear it.
      try { window.getSelection().removeAllRanges(); } catch {}
      renderFiles();
      syncBulkBar();
      _lastCheckedId = id;
      return;
    }
  }
  checked ? selected.add(id) : selected.delete(id);
  _lastCheckedId = id;
  syncBulkBar();
  syncHeaderCheck();
}

function toggleSelect(id, cb) {
  cb.checked ? selected.add(id) : selected.delete(id);
  _lastCheckedId = id;
  syncBulkBar();
  syncHeaderCheck();
}

// Select/deselect respects the current filter — toggleAll only affects the
// visible rows, and header indeterminate state is computed against visible too.
function toggleAll(cb) {
  const visible = _getVisibleFiles();
  visible.forEach(f => cb.checked ? selected.add(f.id) : selected.delete(f.id));
  renderFiles();
  syncBulkBar();
}

function syncHeaderCheck() {
  const cb = document.getElementById('check-all');
  if (!cb) return;
  const visible = _getVisibleFiles();
  const visibleSelected = visible.filter(f => selected.has(f.id)).length;
  cb.checked = visibleSelected === visible.length && visible.length > 0;
  cb.indeterminate = visibleSelected > 0 && visibleSelected < visible.length;
  // O rótulo do checkbox tri-state precisa dizer o que o clique VAI fazer.
  cb.setAttribute('aria-label', cb.checked
    ? `Desmarcar as ${visible.length} linhas visíveis`
    : `Selecionar todas as ${visible.length} linhas visíveis`);
}

// Returns only the selected IDs that are currently visible under the active
// filters — bulk actions should never touch rows the user can't see.
function selectedVisibleIds() {
  const visible = _getVisibleFiles();
  return visible.filter(f => selected.has(f.id)).map(f => f.id);
}

function syncBulkBar() {
  const bar = document.getElementById('bulk-bar');
  const count = selectedVisibleIds().length;
  document.getElementById('bulk-count').textContent =
    `${count} selecionado${count !== 1 ? 's' : ''}`;
  bar.classList.toggle('show', count > 0);
  syncHeaderCheck();
}

// Cmd/Ctrl+A no escopo da lista seleciona todas as linhas VISÍVEIS (não o
// banco inteiro), e ESC limpa a seleção quando não há overlay aberto.
// Regra 327. Atalho desativado enquanto o foco está em campo de texto.
document.addEventListener('keydown', e => {
  const el = document.activeElement;
  const typing = el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'
                        || el.tagName === 'SELECT' || el.isContentEditable);
  if (typing) return;
  if (document.querySelector('.overlay.open')) return;

  if ((e.metaKey || e.ctrlKey) && (e.key === 'a' || e.key === 'A')) {
    const visible = _getVisibleFiles();
    if (!visible.length) return;
    e.preventDefault();
    visible.forEach(f => selected.add(f.id));
    renderFiles(); syncBulkBar(); syncHeaderCheck();
    showToast(`${visible.length} selecionado${visible.length !== 1 ? 's' : ''}`, '');
    return;
  }
  if (e.key === 'Escape' && selected.size) {
    selected.clear();
    renderFiles(); syncBulkBar(); syncHeaderCheck();
  }
});

// ═══════════════════════════════════════════════════════════════
//  FILE ACTIONS
// ═══════════════════════════════════════════════════════════════
async function viewFile(id) {
  const f = files.find(x => x.id === id);
  if (!f) return;
  if (f.status === 'error')      { viewError(id); return; }
  if (f.status === 'queued')     { showToast('Aguardando na fila…', ''); return; }
  if (f.status === 'processing') { showToast('Transcrição em andamento…', ''); return; }
  try {
    const res  = await fetch(`/api/result/${encodeURIComponent(f.file)}`);
    if (!res.ok) throw new Error();
    const data = await res.json();
    openViewer(f, data);
  } catch {
    showToast('Não foi possível carregar a transcrição.', 'error');
  }
}

function viewError(id) {
  closeAllDDs();
  const f = files.find(x => x.id === id);
  if (!f) return;
  const msg = f.error || 'Nenhuma mensagem de erro registrada.';
  // Reuse viewer modal to show the error log
  _viewerFile = f;
  _viewerData = {
    text: `❌ ERRO NA TRANSCRIÇÃO\n${'─'.repeat(50)}\nArquivo : ${f.file}\nModelo  : ${f.mode}\nData    : ${f.date}\n${'─'.repeat(50)}\n\n${msg}`,
    timestamped: '', srt: ''
  };
  document.getElementById('viewer-title').textContent = `Erro — ${f.name}`;
  // Hide tabs that aren't relevant for errors
  document.getElementById('vtab-ts').style.display  = 'none';
  document.getElementById('vtab-srt').style.display = 'none';
  _setViewerMeta(f, { errorMode: true });
  _renderViewerActions(f, { errorMode: true });
  switchViewerTab('text');
  document.getElementById('viewer-overlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  // Mesmo tratamento de foco do viewer normal: sem isto o Tab continuava
  // percorrendo a página por trás do overlay e o foco nunca voltava.
  attachFocusTrap('viewer-overlay');
  setTimeout(() => document.querySelector('#viewer-overlay .modal-close')?.focus(), 50);
}

// Download the original audio/video file tied to a transcription.
// Same backend endpoint used by the Media Library tab. Probes existence with
// a tiny Range GET so we can show a clear toast if the user previously cleaned
// the original (the 7-day cleanup deletes the upload but keeps the transcription).
async function dlOriginalMedia(filename) {
  closeAllDDs();
  if (!filename) return;
  try {
    const probe = await fetch(`/api/download-media/${encodeURIComponent(filename)}`,
                              { headers: { 'Range': 'bytes=0-0' } });
    // 200 = ok, 206 = partial content (Range honored), both mean file exists
    if (probe.status !== 200 && probe.status !== 206) {
      showToast(
        probe.status === 404
          ? 'Arquivo original não está mais disponível (foi apagado da Biblioteca).'
          : 'Não foi possível baixar o arquivo original.',
        'error'
      );
      probe.body?.cancel?.();
      return;
    }
    probe.body?.cancel?.();
  } catch {
    showToast('Erro de rede ao verificar o arquivo.', 'error');
    return;
  }
  window.location = `/api/download-media/${encodeURIComponent(filename)}`;
}

// Download the transcription files AND the original media together in one ZIP.
function dlWithOriginal(filename) {
  closeAllDDs();
  if (!filename) return;
  window.location = `/api/download-with-original/${encodeURIComponent(filename)}`;
}

// Open the saved source link (yt-dlp URL) in a new tab.
function openOriginalLink(url) {
  closeAllDDs();
  if (!url) return;
  window.open(url, '_blank', 'noopener');
}

// Copy the saved source link to the clipboard.
async function copyOriginalLink(url) {
  closeAllDDs();
  if (!url) return;
  try {
    await navigator.clipboard.writeText(url);
    showToast('Link copiado.', 'success');
  } catch {
    showToast('Não foi possível copiar o link.', 'error');
  }
}

function dlFile(id, fmt) {
  closeAllDDs();
  const f = files.find(x => x.id === id);
  if (!f) return;
  window.location = `/api/download/${encodeURIComponent(f.file)}/${fmt}`;
}

// Ícones específicos pra cada escopo de exclusão (só transcrição / só mídia / ambos)
const _DELETE_SCOPE_ICONS = {
  transcription: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>`,
  media:         `<polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/>`,
  both:          _DIALOG_ICONS.danger,
};

// Pergunta o que excluir: só a transcrição (mantém o original na Biblioteca),
// só o arquivo original (mantém a transcrição, libera espaço), ou os dois.
// Retorna null se o usuário cancelar.
async function _promptDeleteScope(message) {
  return showChoice({
    title: 'Excluir o quê?',
    message,
    cancelText: 'Cancelar',
    choices: [
      { value: 'transcription', label: 'Só a transcrição', icon: _DELETE_SCOPE_ICONS.transcription,
        description: 'Remove TXT/SRT/JSON/MD do histórico — o arquivo original continua na Biblioteca de Mídia' },
      { value: 'media', label: 'Só o arquivo original', icon: _DELETE_SCOPE_ICONS.media,
        description: 'Libera espaço em disco — a transcrição continua disponível pra consultar e baixar' },
      { value: 'both', label: 'Os dois', icon: _DELETE_SCOPE_ICONS.both, danger: true,
        description: 'Remove tudo — transcrição e arquivo original' },
    ],
  });
}

async function deleteFile(id) {
  closeAllDDs();
  const f = files.find(x => x.id === id);
  if (!f) return;
  const scope = await _promptDeleteScope(`"${f.name}" — escolha o que remover:`);
  if (!scope) return;
  try {
    const res = await fetch(`/api/delete/${encodeURIComponent(f.file)}?scope=${scope}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('delete failed');
    if (scope === 'media') {
      // A transcrição continua — só atualiza o badge de original localmente.
      f.has_original = false;
      renderFiles();
    } else {
      // 'transcription' ou 'both': o item some da lista de Transcrições.
      files.splice(files.findIndex(x => x.id === id), 1);
      selected.delete(id);
      renderFiles();
      syncBulkBar();
    }
    await loadStats();
    showToast(
      scope === 'media' ? 'Arquivo original excluído — transcrição mantida.' :
      scope === 'transcription' ? 'Transcrição excluída — arquivo original mantido.' :
      'Excluído (transcrição e arquivo original).',
      'success');
  } catch {
    showToast('Erro ao excluir.', 'error');
  }
}

// ═══════════════════════════════════════════════════════════════
//  TENTAR NOVAMENTE — refaz manualmente um item com erro/cancelado.
//  O backend decide sozinho o que refazer (transcrição, download, ou os
//  dois) olhando o que foi pedido originalmente para aquele arquivo.
// ═══════════════════════════════════════════════════════════════
async function retryFile(id) {
  closeAllDDs();
  const f = files.find(x => x.id === id);
  if (!f) return;
  try {
    const res = await fetch(`/api/retry/${encodeURIComponent(f.file)}`, { method: 'POST' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { showToast(data.detail || 'Erro ao tentar novamente.', 'error'); return; }
    showToast('Reenviado — acompanhe o progresso na lista.', 'success');
    await loadHistory();
  } catch {
    showToast('Erro de rede ao tentar novamente.', 'error');
  }
}

async function retrySelected() {
  const ids = selectedVisibleIds();
  if (!ids.length) return;
  const retryable = ids
    .map(id => files.find(x => x.id === id))
    .filter(f => f && (f.status === 'error' || f.status === 'cancelled'));
  if (!retryable.length) {
    showToast('Nenhum selecionado está com erro ou cancelado.', 'error');
    return;
  }
  const skipped = ids.length - retryable.length;
  const ok = await showConfirm({
    title: `Tentar novamente ${retryable.length} ${retryable.length === 1 ? 'item' : 'itens'}?`,
    message: 'Refaz com a mesma configuração original — transcrição, download, ou os dois, ' +
      'dependendo do que foi pedido no início.' +
      (skipped ? ` ${skipped} selecionado${skipped === 1 ? '' : 's'} não está${skipped === 1 ? '' : 'ão'} ` +
                 `com erro e será${skipped === 1 ? '' : 'ão'} ignorado${skipped === 1 ? '' : 's'}.` : ''),
    confirmText: 'Tentar novamente',
  });
  if (!ok) return;
  try {
    const fd = new FormData();
    fd.append('files', JSON.stringify(retryable.map(f => f.file)));
    const res = await fetch('/api/retry-batch', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { showToast(data.detail || 'Erro ao tentar novamente.', 'error'); return; }
    showToast(
      `${data.submitted}/${data.total} reenviado(s)` +
      (data.failed ? `, ${data.failed} falhou(aram).` : '.'),
      'success');
    selected.clear();
    await loadHistory();
    syncBulkBar();
  } catch {
    showToast('Erro de rede ao tentar novamente.', 'error');
  }
}

async function downloadSelected() {
  const ids = selectedVisibleIds();
  if (!ids.length) return;
  let n = 0;
  for (const id of ids) {
    const f = files.find(x => x.id === id);
    if (f && f.status === 'done') {
      const a = document.createElement('a');
      a.href = `/api/download/${encodeURIComponent(f.file)}/txt`;
      a.download = f.name + '.txt';
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      n++;
      await new Promise(r => setTimeout(r, 300));
    }
  }
  showToast(`${n} arquivo(s) baixado(s).`, 'success');
}

async function downloadAllZip() {
  const ids = selectedVisibleIds();
  if (!ids.length) {
    showToast('Selecione ao menos um arquivo.', 'error');
    return;
  }
  // Only include entries that actually have results on disk (status 'done')
  const filenames = ids
    .map(id => files.find(x => x.id === id))
    .filter(f => f && f.status === 'done')
    .map(f => f.file);
  if (!filenames.length) {
    showToast('Nenhum dos selecionados está pronto.', 'error');
    return;
  }

  // Ask which formats to include
  const formats = await showMultiChoice({
    title: 'Formatos no ZIP',
    message: `Escolha quais formatos incluir no ZIP de ${filenames.length} arquivo(s):`,
    iconKind: 'folder',
    confirmText: 'Gerar ZIP',
    options: [
      { value: 'txt',        label: 'TXT',          description: 'Texto limpo, sem marcação',  defaultChecked: true  },
      { value: 'srt',        label: 'SRT',          description: 'Legendas para vídeo',         defaultChecked: true  },
      { value: 'timestamps', label: 'Timestamps',   description: 'Texto com marcas de tempo',   defaultChecked: false },
      { value: 'json',       label: 'JSON',         description: 'Estrutura completa (avançado)', defaultChecked: false },
      { value: 'md',         label: 'MD',           description: 'Markdown com título e metadados', defaultChecked: false },
    ]
  });
  if (formats === null) return;            // cancelado
  if (!formats.length) {
    showToast('Selecione ao menos um formato.', 'error');
    return;
  }

  try {
    const body = new FormData();
    body.append('files', JSON.stringify(filenames));
    body.append('formats', formats.join(','));
    const res = await fetch('/api/download-selected-zip', { method: 'POST', body });
    if (!res.ok) {
      let msg = 'Erro ao gerar ZIP.';
      try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
      showToast(msg, 'error');
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'transcricoes_selecionadas.zip';
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showToast(`${filenames.length} arquivo(s) em ZIP (${formats.join(', ')}).`, 'success');
  } catch {
    showToast('Erro ao gerar ZIP.', 'error');
  }
}

async function deleteSelected() {
  const ids = selectedVisibleIds();
  if (!ids.length) return;
  const count = ids.length;
  const scope = await _promptDeleteScope(
    `${count} item${count === 1 ? '' : 's'} selecionado${count === 1 ? '' : 's'} — escolha o que remover:`);
  if (!scope) return;
  let failed = 0;
  for (const id of ids) {
    const f = files.find(x => x.id === id);
    if (f) {
      try {
        const res = await fetch(`/api/delete/${encodeURIComponent(f.file)}?scope=${scope}`, { method: 'DELETE' });
        if (!res.ok) { failed++; continue; }
        if (scope === 'media') {
          f.has_original = false;
        } else {
          files.splice(files.findIndex(x => x.id === id), 1);
          selected.delete(id);
        }
      } catch { failed++; }
    }
  }
  renderFiles();
  syncBulkBar();
  await loadStats();
  const verb = scope === 'media' ? 'liberado(s)' : 'excluído(s)';
  if (failed === 0) {
    showToast(`${count} arquivo(s) ${verb}.`, 'success');
  } else {
    showToast(`${count - failed} ${verb}, ${failed} falha(s).`, 'error');
  }
}

const _MAIN_TAB_TITLES = {
  transcriptions: 'Transcrições',
  public:         'Transcrições Públicas',
  media:          'Biblioteca de Mídia',
  social:         'Redes Sociais',
  compress:       'Comprimir Vídeo',
  storage:        'Armazenamento',
  subs:           'Assinaturas',
  advanced:       'Download Avançado',
};

// "public" não tem card próprio: é a MESMA tabela de transcrições com o escopo
// trocado. Reusar em vez de duplicar mantém as duas abas com exatamente as
// mesmas funções (filtros, lote, renomear, respiros, ZIP...) para sempre.
const _MAIN_TAB_CARDS = {
  transcriptions: 'card-transcriptions',
  public:         'card-transcriptions',
  media:          'card-media',
  social:         'card-social',
  compress:       'card-compress',
  storage:        'card-storage',
  subs:           'card-subs',
  advanced:       'card-advanced',
};

// Abas restritas ao admin. A equipe não tem o botão, mas quem chama
// switchMainTab por outro caminho cai aqui e volta para a aba inicial.
const _ADMIN_ONLY_TABS = new Set(['public', 'social', 'subs', 'compress', 'storage']);

function switchMainTab(tab) {
  if (_ADMIN_ONLY_TABS.has(tab) && !_me.is_admin) tab = 'transcriptions';
  const activeCard = _MAIN_TAB_CARDS[tab] || 'card-transcriptions';
  ['transcriptions', 'public', 'media', 'social', 'compress', 'storage', 'subs', 'advanced'].forEach(t => {
    const pressed = t === tab;
    const btn = document.getElementById('main-tab-' + t);
    if (btn) {
      btn.setAttribute('aria-selected', pressed);
      btn.setAttribute('aria-pressed', pressed); // legacy — kept for any callers reading it
      btn.tabIndex = pressed ? 0 : -1;
    }
    // Título do header acompanha a seção ativa
    if (pressed) {
      const title = document.getElementById('page-title');
      if (title) title.textContent = _MAIN_TAB_TITLES[t];
    }
    // Use '' to clear the inline style so the element falls back to its CSS
    // rule. #card-transcriptions is .card-with-sidebar (display:grid on desktop,
    // block on mobile via media query); forcing 'block' would break the grid.
    const card = document.getElementById(_MAIN_TAB_CARDS[t]);
    if (card) card.style.display = (_MAIN_TAB_CARDS[t] === activeCard) ? '' : 'none';
  });

  // Troca o escopo e repinta. Um funcionário fica sempre em 'all' — o servidor
  // já mandou apenas o acervo público para ele.
  if (_me.is_admin && (tab === 'transcriptions' || tab === 'public')) {
    _view.visibility = (tab === 'public') ? 'public' : 'all';
    selected.clear();          // seleção de uma aba não vaza para a outra
    _syncPublicBanner(tab === 'public' ? 'admin-public' : 'none');
    renderFiles();
    syncBulkBar();
    _renderStatusFilterCounts();
    renderFolderTree();
    loadStats();
  }

  if (tab === 'media') {
    loadMedia();
  } else {
    // Switching away from media — drop any background media-refresh timers
    // that were keeping the list in sync during downloads.
    if (typeof _mediaRefreshIntervals !== 'undefined') {
      _mediaRefreshIntervals.forEach(id => clearInterval(id));
      _mediaRefreshIntervals.clear();
    }
  }
  // Redes Sociais é só do admin (o botão está escondido para a equipe, mas o
  // guard aqui evita que uma navegação por teclado ou um link antigo dispare as
  // chamadas — que o servidor recusaria com 403 e sujariam a tela de erro).
  if (tab === 'social' && _me.is_admin && typeof initSocialTab === 'function') initSocialTab();
  // Assinaturas: idem — o botão está escondido para a equipe, e o guard evita
  // disparar chamadas que o servidor recusaria com 403.
  if (tab === 'subs' && _me.is_admin && typeof loadSubscriptions === 'function') loadSubscriptions();
  if (tab === 'storage' && _me.is_admin && typeof loadStorage === 'function') loadStorage();
}

// ═══════════════════════════════════════════════════════════════
//  DOWNLOAD AVANÇADO — aba dedicada (sidebar): áudio/vídeo, playlist inteira,
//  legendas, metadados e thumbnail embutidos, faixa de áudio por idioma.
// ═══════════════════════════════════════════════════════════════
function setAdvType(type) {
  ['auto', 'video', 'audio', 'image'].forEach(t => {
    const btn = document.getElementById('adv-type-' + t);
    if (!btn) return;
    btn.setAttribute('aria-selected', t === type);
    btn.tabIndex = t === type ? 0 : -1;
  });
  const ehImagem = type === 'image';
  const ehAuto   = type === 'auto';
  // No modo automático o tipo de cada link só é conhecido na hora do download,
  // então escolher qualidade de vídeo ou formato de áudio aqui não faria
  // sentido — some com o que depende do tipo e mantém o essencial.
  const semOpcoesDeTipo = ehImagem || ehAuto;

  // Qualidade não se aplica do mesmo jeito a áudio — troca as opções do select.
  // Para imagem não existe escolha de qualidade: o arquivo é o que está lá.
  //
  // O select é reescrito SEMPRE, inclusive quando fica escondido. Antes ele só
  // era reescrito no ramo visível, então o valor da escolha anterior continuava
  // lá dentro e ia no formulário: escolher "Menor Espaço" em Áudio e trocar
  // para Automático enviava `worst` — e se o auto detectasse vídeo, o pedido
  // virava justamente o contrário, a maior qualidade disponível.
  const q = document.getElementById('adv-quality-select');
  const qWrap = q?.closest('div');
  if (qWrap) qWrap.style.display = semOpcoesDeTipo ? 'none' : '';
  if (q) {
    const anterior = q.value;
    // No modo automático o tipo só é conhecido no servidor; as opções de vídeo
    // (as alturas) são as que valem lá, então é esta lista que fica.
    q.innerHTML = type === 'audio'
      ? `<option value="best">Melhor Original</option>
         <option value="worst">Menor Espaço</option>`
      : `<option value="best">Melhor (Máxima)</option>
         <option value="1080p">1080p</option>
         <option value="720p">720p</option>
         <option value="480p">480p</option>`;
    // Mantém a escolha se ela ainda existir na lista nova; senão, volta ao
    // padrão em vez de deixar um valor órfão selecionado.
    q.value = [...q.options].some(o => o.value === anterior) ? anterior : 'best';
  }

  // Faixa de áudio (dublagem) só existe em vídeo/áudio.
  const langWrap = document.getElementById('adv-audio-lang')?.closest('div');
  if (langWrap) langWrap.style.display = semOpcoesDeTipo ? 'none' : '';

  // Formato de saída: cada tipo mostra só o seu seletor (container de vídeo
  // não significa nada para áudio, e vice-versa; imagem não tem nenhum).
  const contWrap  = document.getElementById('adv-container-wrap');
  const audioWrap = document.getElementById('adv-audioformat-wrap');
  if (contWrap)  contWrap.style.display  = type === 'video' ? '' : 'none';
  if (audioWrap) audioWrap.style.display = type === 'audio' ? '' : 'none';

  // Os interruptores abaixo dependem de mídia com faixas/metadados. Numa
  // imagem não há legenda, capítulo, capa nem playlist para buscar — some com
  // eles em vez de deixar controles que não fazem nada.
  const opcoes = document.querySelector('.adv-options');
  if (opcoes) opcoes.style.display = ehImagem ? 'none' : '';   // no auto os toggles seguem valendo

  // Legendas só existem embutidas em vídeo — em áudio não há onde colocá-las,
  // então desliga e trava o toggle pra não gerar um .srt órfão no disco.
  const subsToggle = document.getElementById('adv-subs-toggle');
  const subsRow    = subsToggle?.closest('.toggle-row');
  if (subsToggle) {
    // Legenda não existe em áudio nem em imagem, mas no modo AUTOMÁTICO o tipo
    // só é conhecido na hora do download — travar aqui impedia marcar legendas
    // no modo padrão da tela. O backend já ignora a opção no que não for vídeo.
    const podeLegenda = (type === 'video' || ehAuto);
    subsToggle.disabled = !podeLegenda;
    if (!podeLegenda && subsToggle.checked) {
      subsToggle.checked = false;
      _toggleAdvSubOptions();
    }
    subsRow?.classList.toggle('toggle-row-disabled', !podeLegenda);
    const sub = subsRow?.querySelector('.toggle-sub');
    if (sub) {
      sub.textContent = type === 'video'
        ? 'Embutidas no vídeo e salvas como .srt ao lado dele — dá para ler e baixar pela Biblioteca'
        : ehAuto
        ? 'Embutidas e salvas como .srt — aplicadas nos links que forem vídeo'
        : 'Só disponível para vídeo';
    }
  }

  // Rótulo e exemplo acompanham o tipo: pedir "URL do vídeo" enquanto o modo
  // é imagem confunde quem só olha o campo.
  const rotulo = document.getElementById('adv-url-label');
  if (rotulo) {
    rotulo.textContent = ehAuto ? 'Endereço (vídeo, áudio, imagem ou playlist)'
      : ehImagem ? 'Endereço da imagem ou do post'
      : (type === 'audio' ? 'URL do áudio ou playlist' : 'URL do vídeo, áudio ou playlist');
  }
  const campo = document.getElementById('adv-url-input');
  if (campo) {
    campo.placeholder = ehImagem
      ? 'https://site.com/foto.jpg ou https://instagram.com/p/...'
      : 'https://youtube.com/watch?v=... ou link de playlist';
  }

  // O texto de ajuda muda conforme o tipo. Vale tanto o endereço do arquivo
  // quanto o do post: um carrossel vira vários arquivos na Biblioteca.
  const dica = document.getElementById('adv-url-hint');
  if (dica) {
    dica.textContent = ehAuto
      ? 'Descobre sozinho se cada link é vídeo, áudio ou imagem — pode misturar '
      + 'tipos diferentes na mesma lista. Post com carrossel vem inteiro.'
      : ehImagem
      ? 'Vale o endereço direto do arquivo (.jpg, .png, .webp…) ou o link do post. '
      + 'Se for um carrossel, todas as fotos vêm juntas, numeradas.'
      : '';
    dica.style.display = (ehAuto || ehImagem) ? '' : 'none';
  }
}

function _toggleAdvSubOptions() {
  const on = document.getElementById('adv-subs-toggle').checked;
  document.getElementById('adv-subs-options').style.display = on ? 'block' : 'none';
}

function setAdvUrlMode(mode) {
  ['single', 'batch'].forEach(m => {
    const btn = document.getElementById('adv-urlmode-' + m);
    btn.setAttribute('aria-selected', m === mode);
    btn.tabIndex = m === mode ? 0 : -1;
  });
  document.getElementById('adv-url-single-wrap').style.display = mode === 'single' ? '' : 'none';
  document.getElementById('adv-url-batch-wrap').style.display  = mode === 'batch'  ? '' : 'none';
  const sub = document.getElementById('adv-playlist-sub');
  if (sub) {
    sub.textContent = mode === 'batch'
      ? 'Cada link colado que for playlist/canal também é expandido — baixa cada vídeo (até 100 por link), um item por vídeo na Biblioteca'
      : 'A URL é de uma playlist/canal — baixa cada vídeo (até 100), um item por vídeo na Biblioteca';
  }
}

function _updateAdvBatchCount() {
  const urls = _extractUrlsFromText(document.getElementById('adv-urls-batch').value);
  const summary = document.getElementById('adv-batch-summary');
  const count   = document.getElementById('adv-batch-count');
  if (!urls.length) { summary.style.display = 'none'; return; }
  summary.style.display = 'block';
  count.textContent = urls.length;
}

async function submitAdvancedDownload() {
  const isBatch = document.getElementById('adv-urlmode-batch').getAttribute('aria-selected') === 'true';

  let singleUrl = '', batchUrls = [];
  if (isBatch) {
    batchUrls = _extractUrlsFromText(document.getElementById('adv-urls-batch').value);
    if (!batchUrls.length) { showToast('Cole ao menos uma URL (uma por linha).', 'error'); return; }
  } else {
    singleUrl = document.getElementById('adv-url-input').value.trim();
    if (!singleUrl) { showToast('Cole uma URL primeiro.', 'error'); return; }
    if (!/^https?:\/\//i.test(singleUrl)) { showToast('URL inválida — use http:// ou https://', 'error'); return; }
  }

  const mediaType   = ['auto', 'video', 'audio', 'image'].find(t =>
    document.getElementById('adv-type-' + t)?.getAttribute('aria-selected') === 'true') || 'auto';
  const quality     = document.getElementById('adv-quality-select').value;
  const audioLang   = document.getElementById('adv-audio-lang').value.trim();
  const isPlaylist  = document.getElementById('adv-playlist-toggle').checked;
  const subtitles   = document.getElementById('adv-subs-toggle').checked;
  const subLangs    = document.getElementById('adv-sub-langs').value.trim() || 'pt,en';
  const autoSubs    = document.getElementById('adv-auto-subs').checked;
  const metadata    = document.getElementById('adv-metadata-toggle').checked;
  const thumbnail   = document.getElementById('adv-thumb-toggle').checked;

  const btn = document.getElementById('adv-download-btn');

  if (!isBatch && isPlaylist) {
    // Um único link: resolve primeiro pra mostrar quantos vídeos foram
    // encontrados e pedir confirmação antes de disparar tudo de uma vez.
    // (No modo lote isso exigiria 1 resolve por link — o backend já aplica
    // um teto de segurança total, então a confirmação abaixo cobre esse caso.)
    btn.disabled = true;
    let info;
    try {
      const r = await fetch(`/api/resolve-playlist?url=${encodeURIComponent(singleUrl)}`);
      info = await r.json().catch(() => ({}));
      if (!r.ok) { showToast(info.detail || 'Erro ao ler a playlist.', 'error'); return; }
    } catch {
      showToast('Erro de rede ao ler a playlist.', 'error');
      return;
    } finally {
      btn.disabled = false;
    }
    if (!info.is_playlist || info.count <= 1) {
      showToast('Essa URL não parece ser uma playlist — baixando como um único item.', '');
    } else {
      const ok = await showConfirm({
        title: `Baixar ${info.count} vídeo${info.count === 1 ? '' : 's'}?`,
        message: `${info.playlist_title ? `Playlist "${info.playlist_title}" — ` : ''}` +
          `${info.count} vídeo${info.count === 1 ? '' : 's'} encontrado${info.count === 1 ? '' : 's'}` +
          (info.truncated ? ' (limite de 100 por vez — o restante fica de fora).' : '.') +
          ' Cada um vira um item separado na Biblioteca de Mídia.',
        confirmText: 'Baixar todos',
      });
      if (!ok) return;
    }
  } else if (isBatch) {
    const ok = await showConfirm({
      title: `Baixar ${batchUrls.length} link${batchUrls.length === 1 ? '' : 's'}?`,
      message: `${batchUrls.length} URL${batchUrls.length === 1 ? '' : 's'} detectada${batchUrls.length === 1 ? '' : 's'}` +
        (isPlaylist ? ' — cada uma que for playlist/canal expande em vários vídeos.' : '.') +
        ' Cada resultado vira um item separado na Biblioteca de Mídia.',
      confirmText: 'Baixar todos',
    });
    if (!ok) return;
  }

  btn.disabled = true;
  const origLabel = btn.innerHTML;
  btn.innerHTML = 'Enviando…';
  try {
    const fd = new FormData();
    if (isBatch) fd.append('urls', batchUrls.join('\n'));
    else fd.append('url', singleUrl);
    fd.append('media_type', mediaType);
    fd.append('quality', quality);
    fd.append('playlist', isPlaylist ? 'true' : 'false');
    fd.append('subtitles', subtitles ? 'true' : 'false');
    fd.append('sub_langs', subLangs);
    fd.append('auto_subs', autoSubs ? 'true' : 'false');
    fd.append('metadata', metadata ? 'true' : 'false');
    fd.append('thumbnail', thumbnail ? 'true' : 'false');
    fd.append('audio_lang', audioLang);
    // Formato de saída — só o relevante para o tipo escolhido; o outro segue
    // em 'auto' e o backend ignora.
    fd.append('container',
      mediaType === 'video' ? (document.getElementById('adv-container')?.value || 'auto') : 'auto');
    fd.append('audio_format',
      mediaType === 'audio' ? (document.getElementById('adv-audio-format')?.value || 'auto') : 'auto');
    const res = await fetch('/api/download-advanced', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { showToast(data.detail || 'Erro ao iniciar download.', 'error'); return; }
    showToast(
      data.total > 1
        ? `${data.submitted}/${data.total} downloads iniciados${data.truncated ? ' (limite atingido — o restante ficou de fora)' : ''}.`
        : 'Download iniciado.',
      'success');
    if (isBatch) {
      document.getElementById('adv-urls-batch').value = '';
      _updateAdvBatchCount();
    } else {
      document.getElementById('adv-url-input').value = '';
    }
    // Downloads aparecem (com progresso ao vivo) na Biblioteca de Mídia —
    // o polling já existente (_ensureMediaProgressPolling) cuida do resto.
    switchMainTab('media');
  } catch {
    showToast('Erro de rede ao iniciar download.', 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = origLabel;
  }
}


// Cancel a specific transcription by task_id (used by the per-row action menu).
async function cancelTranscriptionById(taskId) {
  closeAllDDs();
  if (!taskId) return;
  const ok = await showConfirm({
    title: 'Cancelar transcrição',
    message: 'Tarefas ainda na fila são canceladas imediatamente. Para a que já está rodando, o ciclo atual termina e o resultado é descartado.',
    confirmText: 'Cancelar transcrição',
    cancelText: 'Continuar',
    danger: true
  });
  if (!ok) return;
  try {
    const res = await fetch(`/api/transcribe/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
    if (!res.ok) { showToast('Não foi possível cancelar.', 'error'); return; }
    _stopPoll(taskId);
    await loadHistory();
    showToast('Transcrição cancelada.', '');
  } catch {
    showToast('Erro de rede ao cancelar.', 'error');
  }
}

// ═══════════════════════════════════════════════════════════════
//  VIEWER MODAL
// ═══════════════════════════════════════════════════════════════
function openViewer(f, data) {
  _viewerFile = f;
  _viewerData = data;
  document.getElementById('viewer-title').textContent = f.name;
  // Ensure all tabs visible (may have been hidden by viewError)
  document.getElementById('vtab-ts').style.display  = '';
  document.getElementById('vtab-srt').style.display = '';
  _setViewerMeta(f);
  _renderViewerActions(f);
  switchViewerTab('text');
  document.getElementById('viewer-overlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  attachFocusTrap('viewer-overlay');
  setTimeout(() => document.querySelector('#viewer-overlay .modal-close')?.focus(), 50);
}

// Build the viewer's action row so it mirrors the row's three-dots menu:
// the four format downloads plus original/ZIP/link/move/delete when applicable.
function _renderViewerActions(f, { errorMode = false } = {}) {
  const row = document.getElementById('viewer-dl-row');
  if (!row) return;
  const ic = {
    dl:   '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    orig: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/></svg>',
    zip:  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 8v13H3V8"/><path d="M1 3h22v5H1z"/><line x1="10" y1="12" x2="14" y2="12"/></svg>',
    link: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>',
    copy: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
    move: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>',
    ren:  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/></svg>',
    del:  '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>',
  };
  const sections = [];

  // 1. Transcription downloads — TXT emphasized, other formats as soft chips.
  //    Skipped for error items (no transcription files exist on disk).
  if (!errorMode) {
    sections.push(`
      <div class="va-section">
        <span class="va-label">Transcrição</span>
        <div class="va-btns">
          <button type="button" class="btn btn-primary" onclick="dlViewerFile('txt')">${ic.dl}Baixar TXT</button>
          <button type="button" class="btn btn-soft" onclick="dlViewerFile('srt')">SRT</button>
          <button type="button" class="btn btn-soft" onclick="dlViewerFile('timestamps')">Timestamps</button>
          <button type="button" class="btn btn-soft" onclick="dlViewerFile('json')">JSON</button>
          <button type="button" class="btn btn-soft" onclick="dlViewerFile('md')">MD</button>
        </div>
      </div>`);
  }

  // 2. Original media + source link — side-by-side groups, each shown only if relevant.
  const cols = [];
  if (f.has_original) {
    cols.push(`
      <div class="va-section">
        <span class="va-label">Arquivo original</span>
        <div class="va-btns">
          <button type="button" class="btn btn-soft" onclick="dlOriginalMedia('${jsAttr(f.file)}')">${ic.orig}Áudio/vídeo</button>
          <button type="button" class="btn btn-soft" onclick="dlWithOriginal('${jsAttr(f.file)}')">${ic.zip}Tudo em ZIP</button>
        </div>
      </div>`);
  }
  if (f.url) {
    cols.push(`
      <div class="va-section">
        <span class="va-label">Link de origem</span>
        <div class="va-btns">
          <button type="button" class="btn btn-soft" onclick="openOriginalLink('${jsAttr(f.url)}')">${ic.link}Abrir</button>
          <button type="button" class="btn btn-soft" onclick="copyOriginalLink('${jsAttr(f.url)}')">${ic.copy}Copiar</button>
        </div>
      </div>`);
  }
  if (cols.length) sections.push(`<div class="va-cols">${cols.join('')}</div>`);

  // 3. Manage — separated from downloads; delete is destructive and right-aligned.
  if (sections.length) sections.push('<div class="va-div"></div>');
  sections.push(`
    <div class="va-manage">
      <button type="button" class="btn btn-soft" onclick="promptRenameFile('${jsAttr(f.id)}')">${ic.ren}Renomear</button>
      <button type="button" class="btn btn-soft" onclick="promptMoveToFolder('${jsAttr(f.id)}')">${ic.move}Mover para pasta</button>
      <button type="button" class="btn btn-soft danger" onclick="deleteViewerFile()">${ic.del}Excluir</button>
    </div>`);

  row.innerHTML = sections.join('');
}

// Compact context line under the viewer title: duration · language · word count.
function _setViewerMeta(f, { errorMode = false } = {}) {
  const el = document.getElementById('viewer-meta');
  if (!el) return;
  const bits = [];
  if (errorMode) {
    bits.push('Falha na transcrição');
  } else {
    if (f.dur && f.dur !== '—') bits.push(esc(f.dur));
    if (f.lang) bits.push(esc(String(f.lang).toUpperCase()));
    if (f.words) bits.push(`${f.words.toLocaleString('pt-BR')} palavras`);
  }
  el.innerHTML = bits.join('<span class="vm-dot"></span>');
}

// Delete from inside the viewer, then close it if the item is really gone.
async function deleteViewerFile() {
  const f = _viewerFile;
  if (!f) return;
  await deleteFile(f.id);
  if (!files.find(x => x.id === f.id)) closeViewer();
}

function closeViewer() {
  document.getElementById('viewer-overlay').classList.remove('open');
  document.body.style.overflow = '';
  detachFocusTrap('viewer-overlay');
}

function handleViewerOverlayClick(e) {
  if (e.target === document.getElementById('viewer-overlay')) closeViewer();
}

function switchViewerTab(tab) {
  const map = { text: 'text', ts: 'timestamped', srt: 'srt', gaps: '' };
  
  const isGaps = tab === 'gaps';
  document.getElementById('viewer-text').style.display = isGaps ? 'none' : 'block';
  document.getElementById('gaps-panel').style.display = isGaps ? 'flex' : 'none';
  
  if (!isGaps) {
    document.getElementById('viewer-text').value = _viewerData[map[tab]] || '';
  } else {
    if (_viewerFile) loadGaps(_viewerFile.file);
  }

  ['text','ts','srt','gaps'].forEach(t => {
    const el = document.getElementById('vtab-' + t);
    if (!el) return;
    el.classList.toggle('active', t === tab);
    el.setAttribute('aria-selected', t === tab);
  });
}

function dlViewerFile(fmt) {
  if (!_viewerFile) return;
  window.location = `/api/download/${encodeURIComponent(_viewerFile.file)}/${fmt}`;
}

    function loadGaps(filename) {
        if (!filename) return;
        const minSec = parseFloat(document.getElementById('gaps-min-sec')?.value || 1.0);
        const textEl = document.getElementById('gaps-text');
        const countEl = document.getElementById('gaps-count');
        if (!textEl) return;
        textEl.value = 'Carregando...';
        fetch(`/api/gaps/${encodeURIComponent(filename)}?min_gap=${minSec}`)
            .then(r => r.json())
            .then(data => {
                countEl.textContent = data.total_gaps + ' respiro(s) encontrado(s)';
                textEl.value = data.full_text || 'Nenhum texto disponível.';
            })
            .catch(() => { textEl.value = 'Erro ao carregar respiros.'; });
    }

    function downloadGapsTxt() {
        if (!_viewerFile) return;
        const text = document.getElementById('gaps-text').value;
        const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = _viewerFile.name + '_com_respiros.txt';
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(a.href);
    }

    async function loadMedia() {
      try {
        const res = await fetch('/api/media-history');
        _mediaFiles = await res.json();
        applyMediaFilterAndRender();
        _ensureMediaProgressPolling(_mediaFiles);
      } catch { /* ignore */ }
    }

    // Regra de visibilidade: a Biblioteca de Mídia só lista o que ainda está
    // fisicamente salvo na máquina (on_disk) — exceto downloads em andamento
    // (queued/processing), que ficam visíveis para permitir cancelar mesmo
    // antes do arquivo existir por completo no disco.
    function _isMediaOnMachine(m) {
      return m.on_disk || m.status === 'queued' || m.status === 'processing';
    }

    function _isMediaFailed(m) {
      return m.status === 'error' || m.status === 'cancelled';
    }

    function _getVisibleMedia() {
      // "Falharam" é uma visão à parte: itens com erro/cancelado normalmente
      // não estão on_disk, então ficariam escondidos pelo filtro padrão — sem
      // esse chip não haveria como selecioná-los pra tentar de novo.
      if (_mediaView.type === 'failed') return _mediaFiles.filter(_isMediaFailed);
      let arr = _mediaFiles.filter(_isMediaOnMachine);
      if (_mediaView.type !== 'all') arr = arr.filter(m => m.type === _mediaView.type);
      return arr;
    }

    function setMediaTypeFilter(type) {
      _mediaView.type = type;
      document.querySelectorAll('.chip[data-mtype]').forEach(el => {
        el.setAttribute('aria-pressed', el.dataset.mtype === type);
      });
      const sel = document.getElementById('mtype-filter-select');
      if (sel) sel.value = type;
      applyMediaFilterAndRender();
    }

    function _renderMediaTypeCounts() {
      const onMachine = _mediaFiles.filter(_isMediaOnMachine);
      const counts = { all: onMachine.length, audio: 0, video: 0, image: 0,
                        failed: _mediaFiles.filter(_isMediaFailed).length };
      for (const m of onMachine) if (counts[m.type] !== undefined) counts[m.type]++;
      const mtypeLabels = { all: 'Todos', audio: 'Áudio', video: 'Vídeo',
                            image: 'Imagem', failed: 'Falharam' };
      for (const k of Object.keys(counts)) {
        const el = document.getElementById('mchip-count-' + k);
        if (el) el.textContent = counts[k];
        const opt = document.getElementById('opt-mtype-' + k);
        if (opt) opt.textContent = `${mtypeLabels[k]} (${counts[k]})`;
      }
    }

    // Soma o espaço ocupado pelo conjunto atualmente visível (respeita o filtro
    // de tipo) — só conta arquivos que estão de fato on_disk (downloads ainda em
    // andamento não têm tamanho final ainda).
    function _renderMediaSpaceSummary(visible) {
      const el = document.getElementById('media-space-summary');
      if (!el) return;
      const onDisk = visible.filter(m => m.on_disk);
      const totalBytes = onDisk.reduce((s, m) => s + (m.size_bytes || 0), 0);
      el.textContent = onDisk.length
        ? `${onDisk.length} arquivo${onDisk.length !== 1 ? 's' : ''} · ${formatBytes(totalBytes)} ocupados`
        : '—';
    }

    function applyMediaFilterAndRender() {
      _renderMediaTypeCounts();
      const visible = _getVisibleMedia();
      _renderMediaSpaceSummary(visible);
      renderMedia(visible);
      syncMediaBulkBar();
    }

    // For any media row whose status is "processing" (mid-download), look up
    // its task_id via /api/active-tasks and start the standard row poller —
    // the badge will then live-update with "Baixando X%" until done/error/cancelled.
    async function _ensureMediaProgressPolling(mediaList) {
      const active = (mediaList || []).filter(m => m.status === 'processing' || m.status === 'queued');
      if (!active.length) return;
      try {
        const res = await fetch('/api/active-tasks');
        if (!res.ok) return;
        const tasks = await res.json();
        // Index tasks by filename for O(1) lookup
        const byFile = new Map();
        for (const [tid, t] of Object.entries(tasks)) {
          if (t.filename) byFile.set(t.filename, tid);
        }
        for (const m of active) {
          const tid = byFile.get(m.file);
          if (tid && !_activePolls[tid]) pollProgressForRow(tid, m.file);
        }
      } catch { /* ignore */ }
    }

    // Biblioteca e Transcrições são o MESMO item visto de dois lados. O chip é
    // o caminho de ida: mostra o estado da transcrição e leva até ela.
    function _chipDeTranscricao(f) {
      const t = f.transcript;
      if (!t) return '';
      if (t.status === 'done') {
        return `<button type="button" class="ftag ftag-transcrito" title="Abrir a transcrição deste item${t.model ? ` (modelo ${esc(t.model)})` : ''}"
                  onclick="irParaTranscricao('${jsAttr(f.file)}', event)">
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>Transcrição
        </button>`;
      }
      if (t.status === 'error') {
        return `<button type="button" class="ftag ftag-transcrito-erro" title="A transcrição deste item falhou — clique para ver o motivo"
                  onclick="irParaTranscricao('${jsAttr(f.file)}', event)">
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>Transcrição falhou
        </button>`;
      }
      return `<span class="ftag ftag-transcrevendo" title="Transcrição em andamento — acompanhe na aba Transcrições">
        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>Transcrevendo…
      </span>`;
    }

    // O que entra no ZIP "tudo": extras + transcrição, quando houver.
    function _temPacote(f) {
      return !!(f.extras?.length || f.transcript?.status === 'done');
    }

    function _conteudoDoPacote(f) {
      const partes = [];
      if (f.transcript?.status === 'done') partes.push('transcrição');
      (f.extras || []).forEach(x => partes.push(x.label.toLowerCase()));
      return partes.join(' + ');
    }

    function dlMediaCompleto(filename) {
      closeAllDDs();
      window.location = `/api/download-media-full/${encodeURIComponent(filename)}`;
    }

    async function irParaTranscricao(file, ev) {
      ev?.stopPropagation();
      closeAllDDs();
      switchMainTab('transcriptions');
      // A aba pode nunca ter sido aberta nesta sessão — sem isso, `files` está
      // vazio e o item "não existe".
      if (!files.length) await loadHistory();
      const alvo = files.find(x => x.file === file);
      if (!alvo) { showToast('Transcrição não encontrada.', 'error'); return; }
      viewFile(alvo.id);
    }

    async function irParaBiblioteca(file) {
      closeAllDDs();
      switchMainTab('media');
      if (!_mediaFiles.length) await loadMedia();
      const item = _mediaFiles.find(m => m.file === file);
      if (!item) { showToast('Este item não está mais na Biblioteca.', 'error'); return; }
      // Se pertence a um post, abre o grupo — senão a linha existe nos dados
      // mas não na tela, e o destaque não teria onde acontecer.
      if (item.group) _mediaGruposAbertos.add(item.group);
      renderMedia(_getVisibleMedia());
      const tr = document.querySelector(`#media-tbody tr[data-id="${CSS.escape(file)}"]`);
      if (!tr) return;
      tr.scrollIntoView({ block: 'center', behavior: 'smooth' });
      tr.classList.add('row-destacada');
      setTimeout(() => tr.classList.remove('row-destacada'), 2200);
    }

    // Formatos em que uma transcrição sai. Uma lista só, usada pelas duas abas
    // — se um formato novo aparecer, ele aparece nos dois lugares.
    const _FORMATOS_DE_TRANSCRICAO = [
      { value: 'txt',        label: 'TXT',        description: 'O texto corrido, sem marcações',
        icon: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>` },
      { value: 'srt',        label: 'SRT',        description: 'Legendas com tempo, para vídeo',
        icon: `<rect x="3" y="3" width="18" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/>` },
      { value: 'timestamps', label: 'Timestamps', description: 'O texto com a marca de tempo de cada trecho',
        icon: `<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>` },
      { value: 'md',         label: 'Markdown',   description: 'Formatado, para colar em documento',
        icon: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="9" y1="13" x2="15" y2="13"/><line x1="9" y1="17" x2="13" y2="17"/>` },
      { value: 'json',       label: 'JSON',       description: 'Os dados crus, para programar em cima',
        icon: `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>` },
    ];

    // Baixar a transcrição a partir da BIBLIOTECA. A rota é por nome de
    // arquivo, o mesmo dos dois lados — não depende da aba de Transcrições
    // ter sido aberta nesta sessão.
    async function baixarTranscricaoDaMidia(file) {
      closeAllDDs();
      const fmt = await showChoice({
        title: 'Baixar a transcrição',
        message: `De "${_nomeCurto(file)}". Em que formato?`,
        iconKind: 'info',
        choices: _FORMATOS_DE_TRANSCRICAO,
      });
      if (!fmt) return;
      window.location = `/api/download/${encodeURIComponent(file)}/${fmt}`;
    }

    // Grupos abertos na Biblioteca. Vive fora do render porque um loadMedia()
    // não pode fechar o que o usuário acabou de abrir.
    let _mediaGruposAbertos = new Set();

    function _agruparMedia(data) {
      // Um item por post: as N fotos de um carrossel são um download só, e
      // listá-las soltas enche a Biblioteca de linhas sem relação aparente.
      // A ordem de aparição do primeiro membro define onde o grupo entra.
      const grupos = [];
      const porId = new Map();
      data.forEach(f => {
        if (!f.group) { grupos.push({ solo: f }); return; }
        let g = porId.get(f.group);
        if (!g) {
          g = { id: f.group, nome: f.group_name || f.name, itens: [] };
          porId.set(f.group, g);
          grupos.push(g);
        }
        g.itens.push(f);
      });
      return grupos.map(g => {
        if (g.solo) return g;
        g.itens.sort((a, b) => (a.group_index || 0) - (b.group_index || 0));
        // Sobrou um item só (os outros foram excluídos): a linha-mestre não
        // agrupa mais nada, então vira item comum.
        return g.itens.length === 1 ? { solo: g.itens[0] } : g;
      });
    }

    // Status do grupo: o pior estado manda. Um carrossel com um item em erro
    // não pode aparecer como "concluído".
    function _statusDoGrupo(itens) {
      for (const s of ['error', 'cancelled', 'processing', 'queued', 'paused']) {
        if (itens.some(i => i.status === s)) return s;
      }
      return 'done';
    }

    function toggleMediaGroup(gid) {
      _mediaGruposAbertos.has(gid) ? _mediaGruposAbertos.delete(gid)
                                   : _mediaGruposAbertos.add(gid);
      renderMedia(_getVisibleMedia());
    }

    function toggleMediaGroupAll(gid, cb) {
      const itens = _mediaFiles.filter(m => m.group === gid);
      itens.forEach(m => cb.checked ? _mediaSelected.add(m.id) : _mediaSelected.delete(m.id));
      renderMedia(_getVisibleMedia());
      syncMediaBulkBar();
    }

    // As ações do grupo reusam as em lote: selecionam o grupo, chamam a mesma
    // função que o botão da barra chama, e devolvem a seleção anterior. Assim
    // não existe uma segunda implementação de mover/excluir/publicar para
    // manter em dia.
    async function _comGrupoSelecionado(gid, fn) {
      const antes = [..._mediaSelected];
      _mediaSelected.clear();
      _mediaFiles.filter(m => m.group === gid).forEach(m => _mediaSelected.add(m.id));
      try {
        await fn();
      } finally {
        _mediaSelected.clear();
        // Só devolve o que ainda existe — restaurar um id recém-excluído
        // deixaria a barra contando um item fantasma.
        const vivos = new Set(_mediaFiles.map(m => m.id));
        antes.filter(id => vivos.has(id)).forEach(id => _mediaSelected.add(id));
        syncMediaBulkBar();
      }
    }

    function transcribeMediaGroup(gid) { closeAllDDs(); return _comGrupoSelecionado(gid, transcribeSelectedMedia); }
    function downloadMediaGroup(gid)   { closeAllDDs(); return _comGrupoSelecionado(gid, downloadSelectedMedia); }
    function deleteMediaGroup(gid)     { closeAllDDs(); return _comGrupoSelecionado(gid, deleteSelectedMedia); }
    function publishMediaGroup(gid, pub) { closeAllDDs(); return _comGrupoSelecionado(gid, () => publishSelectedMedia(pub)); }
    function moveMediaGroupToFolder(gid) {
      closeAllDDs();
      openFolderPicker(_mediaFiles.filter(m => m.group === gid).map(m => m.id), 'media');
    }

    function _linhaDeMidia(f, ehFilho) {
        const tr = document.createElement('tr');
        tr.dataset.id = f.file;
        const isActive = (f.status === 'processing' || f.status === 'queued');
        const isFailed = (f.status === 'error' || f.status === 'cancelled');
        // Show cancel option for in-flight downloads; failed/cancelled items get
        // a retry option; the regular file-management items only make sense
        // when there's actually a file on disk to download.
        const actionItems = isActive ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="pauseMediaDownload('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>
                  Pausar download
                </div>
                <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="cancelMediaDownload('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>
                  Cancelar download
                </div>` : f.status === 'paused' ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="resumeMediaDownload('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="5 3 19 12 5 21 5 3"/></svg>
                  Retomar download
                </div>
                <div class="dd-sep"></div>
                <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
                  Excluir Mídia Hospedada
                </div>` : `
                ${isFailed ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="retryMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>
                  Tentar novamente
                </div>
                <div class="dd-sep"></div>` : ''}
                ${f.on_disk && (f.type === 'video' || f.type === 'audio') ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="transcribeOneMedia('${jsAttr(f.id)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
                  ${f.is_transcribed && f.status === 'done' ? 'Transcrever de novo' : 'Transcrever'}
                </div>` : ''}
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="moveOneMediaToFolder('${jsAttr(f.id)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
                  Mover para pasta${f.folder ? ` (${esc(f.folder)})` : ''}
                </div>
                <div class="dd-sep"></div>
                ${f.on_disk ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                  Baixar só ${f.type === 'image' ? 'a imagem' : f.type === 'audio' ? 'o áudio' : 'o vídeo'}
                </div>
                ${f.transcript?.status === 'done' ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="baixarTranscricaoDaMidia('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
                  Baixar a transcrição…
                </div>` : ''}
                ${_temPacote(f) ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="dlMediaCompleto('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 8v13H3V8"/><path d="M1 3h22v5H1z"/><line x1="10" y1="12" x2="14" y2="12"/></svg>
                  Baixar tudo em ZIP (${_conteudoDoPacote(f)})
                </div>` : ''}
                ${_me.is_admin ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="compressOneMedia('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/></svg>
                  Comprimir para ocupar menos espaço
                </div>` : ''}
                <div class="dd-sep"></div>` : ''}
                ${_me.is_admin ? (f.visibility === 'public' ? `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="setMediaVisibility('${jsAttr(f.file)}', false)">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                  Tornar privado
                </div>` : `
                <div class="dd-item" role="menuitem" tabindex="-1" onclick="setMediaVisibility('${jsAttr(f.file)}', true)">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
                  Publicar na Área Pública
                </div>`) + '<div class="dd-sep"></div>' : ''}
                <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteMediaFile('${jsAttr(f.file)}')">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>
                  Excluir Mídia Hospedada
                </div>`;
        tr.innerHTML = `
          <td class="col-check"><input type="checkbox" class="checkbox" aria-label="Selecionar ${esc(f.name)}"
              ${_mediaSelected.has(f.id) ? 'checked' : ''} onclick="handleMediaCheckboxClick('${jsAttr(f.id)}', this, event)" /></td>
          <td>
            <div class="file-name-row">
              ${f.on_disk ? _fileTypeIconHtml(f.file) : ''}
              <div class="file-name">${esc(f.name)}</div>
            </div>
            ${((f.visibility === 'public' && _me.is_admin) || f.extras?.length || f.transcript) ? `
            <div class="file-tags">${(f.visibility === 'public' && _me.is_admin) ? `<span class="ftag ftag-public" title="Visível para os funcionários na Área Pública"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>Pública</span>` : ''}${_chipDeTranscricao(f)}${_chipsDeExtras(f)}</div>` : ''}
          </td>
          <td class="col-date" data-label="Enviado"><div class="file-date">${esc(f.date)}</div></td>
          <td class="col-dur" data-label="Duração"><div class="file-dur">${formatBytes(f.size_bytes)}</div></td>
          <td class="col-status" data-label="Status">${renderStatus(f.status, null)}</td>
          <td class="col-actions">
            <div class="action-wrap">
              <button type="button" class="dots-btn" aria-label="Ações" aria-haspopup="menu" aria-expanded="false" onclick="toggleDD('media-${jsAttr(f.id)}',this,event)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="19" r="1" fill="currentColor"/></svg>
              </button>
              <div class="dropdown" id="dd-media-${esc(f.id)}" role="menu">${actionItems}
              </div>
            </div>
          </td>`;
        if (ehFilho) {
          tr.classList.add('media-child-row');
          tr.dataset.group = f.group;
        }
        return tr;
      }

    function _linhaDeGrupo(g) {
      const tr = document.createElement('tr');
      tr.className = 'media-group-row';
      tr.dataset.group = g.id;
      const aberto = _mediaGruposAbertos.has(g.id);
      const marcados = g.itens.filter(i => _mediaSelected.has(i.id)).length;
      const bytes = g.itens.reduce((soma, i) => soma + (i.size_bytes || 0), 0);
      const comFoto = g.itens.filter(i => i.type === 'image').length;
      const resumo = comFoto === g.itens.length ? `${g.itens.length} imagens`
        : comFoto === 0 ? `${g.itens.length} arquivos`
        : `${g.itens.length} arquivos · ${comFoto} imagem${comFoto > 1 ? 'ns' : ''}`;
      const transcritiveis = g.itens.filter(i => i.on_disk && (i.type === 'video' || i.type === 'audio')).length;

      tr.innerHTML = `
        <td class="col-check"><input type="checkbox" class="checkbox" aria-label="Selecionar os ${g.itens.length} itens de ${esc(g.nome)}"
            ${marcados === g.itens.length ? 'checked' : ''} onclick="toggleMediaGroupAll('${jsAttr(g.id)}', this)" /></td>
        <td>
          <div class="file-name-row">
            <button type="button" class="group-twist${aberto ? ' expanded' : ''}"
                    aria-expanded="${aberto}" onclick="toggleMediaGroup('${jsAttr(g.id)}')"
                    aria-label="${aberto ? 'Recolher' : 'Expandir'} ${esc(g.nome)}">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>
            </button>
            <svg class="ficon-media" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="7" y="3" width="14" height="14" rx="2"/><path d="M3 7v12a2 2 0 0 0 2 2h12"/></svg>
            <div class="file-name">${esc(g.nome)}</div>
            <span class="folder-count" title="${esc(resumo)}">${g.itens.length}</span>
          </div>
          <div class="file-tags"><span class="ftag">${esc(resumo)}</span>${_chipsDeExtras(g.itens[0])}</div>
        </td>
        <td class="col-date" data-label="Enviado"><div class="file-date">${esc(g.itens[0].date || '')}</div></td>
        <td class="col-dur" data-label="Duração"><div class="file-dur">${formatBytes(bytes)}</div></td>
        <td class="col-status" data-label="Status">${renderStatus(_statusDoGrupo(g.itens), null)}</td>
        <td class="col-actions">
          <div class="action-wrap">
            <button type="button" class="dots-btn" aria-label="Ações do post" aria-haspopup="menu" aria-expanded="false" onclick="toggleDD('grupo-${jsAttr(g.id)}',this,event)">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="19" r="1" fill="currentColor"/></svg>
            </button>
            <div class="dropdown" id="dd-grupo-${esc(g.id)}" role="menu">
              ${transcritiveis ? `
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="transcribeMediaGroup('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
                Transcrever ${transcritiveis === g.itens.length ? 'tudo' : `os ${transcritiveis} com áudio`}
              </div>` : ''}
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="moveMediaGroupToFolder('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
                Mover tudo para pasta${g.itens[0].folder ? ` (${esc(g.itens[0].folder)})` : ''}
              </div>
              <div class="dd-sep"></div>
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="downloadMediaGroup('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                Baixar os ${g.itens.length} para o PC
              </div>
              ${_me.is_admin ? `
              <div class="dd-sep"></div>
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="publishMediaGroup('${jsAttr(g.id)}', true)">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
                Publicar tudo na Área Pública
              </div>
              <div class="dd-item" role="menuitem" tabindex="-1" onclick="publishMediaGroup('${jsAttr(g.id)}', false)">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                Tornar tudo privado
              </div>` : ''}
              <div class="dd-sep"></div>
              <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteMediaGroup('${jsAttr(g.id)}')">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>
                Excluir o post inteiro (${g.itens.length})
              </div>
            </div>
          </div>
        </td>`;
      // Estado parcial: nem tudo marcado, nem nada — o checkbox precisa dizer isso.
      const cb = tr.querySelector('input[type="checkbox"]');
      if (cb) cb.indeterminate = marcados > 0 && marcados < g.itens.length;
      return tr;
    }

    function renderMedia(data) {
      const tbody = document.getElementById('media-tbody');
      const empty = document.getElementById('empty-media-state');
      const table = tbody.closest('table');
      tbody.innerHTML = '';

      if (!data.length) {
        table.style.display = 'none';
        empty.style.display = 'flex';
        return;
      }
      table.style.display = '';
      empty.style.display = 'none';

      _agruparMedia(data).forEach(g => {
        if (g.solo) { tbody.appendChild(_linhaDeMidia(g.solo, false)); return; }
        tbody.appendChild(_linhaDeGrupo(g));
        if (_mediaGruposAbertos.has(g.id)) {
          g.itens.forEach(f => tbody.appendChild(_linhaDeMidia(f, true)));
        }
      });
    }

    // ═══════════════════════════════════════════════════════════════
    //  MEDIA — SELEÇÃO EM LOTE
    // ═══════════════════════════════════════════════════════════════
    // Mesmo padrão do shift+click da tabela de Transcrições (handleCheckboxClick):
    // clicar com Shift estende a seleção do último item clicado até este,
    // aplicando o estado (marcar/desmarcar) do clique atual a todo o intervalo.
    let _lastCheckedMediaId = null;

    function handleMediaCheckboxClick(id, cb, ev) {
      ev.stopPropagation();
      const checked = cb.checked; // o clique nativo já alternou o estado
      if (ev.shiftKey && _lastCheckedMediaId && _lastCheckedMediaId !== id) {
        const visible = _getVisibleMedia();
        const a = visible.findIndex(m => m.id === _lastCheckedMediaId);
        const b = visible.findIndex(m => m.id === id);
        if (a !== -1 && b !== -1) {
          const [lo, hi] = a < b ? [a, b] : [b, a];
          for (let i = lo; i <= hi; i++) {
            const mid = visible[i].id;
            checked ? _mediaSelected.add(mid) : _mediaSelected.delete(mid);
          }
          // Shift+click em alguns browsers também seleciona texto da página — limpa.
          try { window.getSelection().removeAllRanges(); } catch {}
          renderMedia(visible);
          syncMediaBulkBar();
          _lastCheckedMediaId = id;
          return;
        }
      }
      checked ? _mediaSelected.add(id) : _mediaSelected.delete(id);
      _lastCheckedMediaId = id;
      syncMediaBulkBar();
    }

    function toggleMediaAll(cb) {
      const visible = _getVisibleMedia();
      visible.forEach(m => cb.checked ? _mediaSelected.add(m.id) : _mediaSelected.delete(m.id));
      renderMedia(visible);
      syncMediaBulkBar();
    }

    function _selectedVisibleMediaIds() {
      const visible = _getVisibleMedia();
      return visible.filter(m => _mediaSelected.has(m.id)).map(m => m.id);
    }

    function syncMediaBulkBar() {
      const bar = document.getElementById('media-bulk-bar');
      if (!bar) return;
      const visible = _getVisibleMedia();
      const visibleIds = _selectedVisibleMediaIds();
      const count = visibleIds.length;
      document.getElementById('media-bulk-count').textContent =
        `${count} selecionado${count !== 1 ? 's' : ''}`;
      bar.classList.toggle('show', count > 0);
      const headCb = document.getElementById('media-check-all');
      if (headCb) {
        headCb.checked = count === visible.length && visible.length > 0;
        headCb.indeterminate = count > 0 && count < visible.length;
      }
    }

    async function retrySelectedMedia() {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) return;
      const retryable = ids
        .map(id => _mediaFiles.find(m => m.id === id))
        .filter(m => m && (m.status === 'error' || m.status === 'cancelled'));
      if (!retryable.length) {
        showToast('Nenhum selecionado está com erro ou cancelado.', 'error');
        return;
      }
      const skipped = ids.length - retryable.length;
      const ok = await showConfirm({
        title: `Tentar novamente ${retryable.length} ${retryable.length === 1 ? 'item' : 'itens'}?`,
        message: 'Refaz o download (ou a transcrição, se era esse o pedido original) com a mesma URL.' +
          (skipped ? ` ${skipped} selecionado${skipped === 1 ? '' : 's'} não está${skipped === 1 ? '' : 'ão'} ` +
                     `com erro e será${skipped === 1 ? '' : 'ão'} ignorado${skipped === 1 ? '' : 's'}.` : ''),
        confirmText: 'Tentar novamente',
      });
      if (!ok) return;
      try {
        const fd = new FormData();
        fd.append('files', JSON.stringify(retryable.map(m => m.file)));
        const res = await fetch('/api/retry-batch', { method: 'POST', body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { showToast(data.detail || 'Erro ao tentar novamente.', 'error'); return; }
        showToast(
          `${data.submitted}/${data.total} reenviado(s)` +
          (data.failed ? `, ${data.failed} falhou(aram).` : '.'),
          'success');
        retryable.forEach(m => _mediaSelected.delete(m.id));
        await loadMedia();
      } catch {
        showToast('Erro de rede ao tentar novamente.', 'error');
      }
    }

    // Baixa os originais selecionados num ZIP só. Disparar um download por
    // arquivo não serve aqui: o navegador bloqueia downloads múltiplos
    // automáticos após os primeiros, e a seleção chegaria incompleta sem aviso.
    async function downloadSelectedMedia() {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) return;
      // Só o que está fisicamente no disco — o mesmo critério que decide se o
      // menu de cada linha mostra "Baixar Original". Itens em download ou que
      // falharam entram na seleção pelos outros botões (ex.: "Tentar novamente").
      const byId = new Map(_mediaFiles.map(m => [m.id, m]));
      const prontos = ids.filter(id => byId.get(id)?.on_disk);
      if (!prontos.length) {
        showToast('Nenhum dos itens selecionados está disponível para download.', 'error');
        return;
      }
      const ignorados = ids.length - prontos.length;

      const btns = document.querySelectorAll('#media-bulk-bar .bulk-btn');
      btns.forEach(b => b.disabled = true);
      showToast(`Preparando ZIP com ${prontos.length} arquivo(s)…`, '');
      try {
        const fd = new FormData();
        fd.append('files', JSON.stringify(prontos));
        const res = await fetch('/api/download-media-zip', { method: 'POST', body: fd });
        if (!res.ok) {
          let msg = 'Não foi possível montar o ZIP.';
          try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
          showToast(msg, 'error');
          return;
        }
        // O ZIP pode ter centenas de MB; blob + objectURL evita uma segunda ida
        // ao servidor (que window.location faria, remontando tudo do zero).
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = 'midias_selecionadas.zip';
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        showToast(
          `${prontos.length} arquivo(s) baixado(s) em ZIP — com legenda, métricas ` +
          `e capa de quem foi salvo com metadados` +
          (ignorados ? ` · ${ignorados} sem original no disco` : '') + '.',
          'success');
      } catch {
        showToast('Erro de rede ao baixar.', 'error');
      } finally {
        btns.forEach(b => b.disabled = false);
      }
    }

    async function deleteSelectedMedia() {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) return;
      const count = ids.length;
      const ok = await showConfirm({
        title: `Excluir ${count} arquivo${count === 1 ? '' : 's'}`,
        message: 'Os arquivos físicos serão removidos do cofre local e não poderão mais ser re-baixados ou re-transcritos. As transcrições já feitas continuam salvas.',
        confirmText: 'Excluir',
        danger: true,
      });
      if (!ok) return;
      try {
        const fd = new FormData();
        fd.append('files', ids.join(','));
        const res = await fetch('/api/media/cleanup', { method: 'POST', body: fd });
        if (!res.ok) {
          let msg = 'Erro ao excluir.';
          try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
          showToast(msg, 'error');
          return;
        }
        const data = await res.json();
        ids.forEach(id => _mediaSelected.delete(id));
        await loadMedia();
        showToast(
          `${data.deleted} arquivo${data.deleted !== 1 ? 's' : ''} excluído(s)` +
          (data.failed?.length ? `, ${data.failed.length} falhou(aram)` : '') + '.',
          'success');
      } catch {
        showToast('Erro ao excluir.', 'error');
      }
    }

    // ── Publicar/despublicar mídia (Biblioteca de Mídia) ──
    // Um vídeo baixado que nunca foi transcrito só existe em media.json, então
    // precisa de um caminho próprio para entrar na Área Pública. O endpoint é o
    // mesmo e atualiza os dois catálogos.
    async function setMediaVisibility(filename, makePublic) {
      closeAllDDs();
      const f = _mediaFiles.find(m => m.file === filename);
      if (makePublic) {
        const ok = await showConfirm({
          title: 'Publicar para os funcionários',
          message: `"${f?.name || filename}" passa a aparecer na Área Pública — quem tem a `
                 + 'senha de acesso vai poder assistir e baixar este arquivo.',
          confirmText: 'Publicar',
        });
        if (!ok) return;
      }
      try {
        await _applyVisibility([filename], makePublic);
        await loadMedia();
        showToast(makePublic ? 'Publicado na Área Pública.' : 'Mídia voltou a ser privada.', 'success');
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    async function publishSelectedMedia(makePublic) {
      const ids = _selectedVisibleMediaIds();
      if (!ids.length) { showToast('Selecione ao menos um arquivo.', 'error'); return; }
      const ok = await showConfirm({
        title: makePublic ? 'Publicar para os funcionários' : 'Tornar privado',
        message: makePublic
          ? `${ids.length} arquivo(s) passam a ficar disponíveis para quem tem a senha de acesso.`
          : `${ids.length} arquivo(s) saem da Área Pública e voltam a ser visíveis só para você.`,
        confirmText: makePublic ? 'Publicar' : 'Tornar privado',
      });
      if (!ok) return;
      try {
        const res = await _applyVisibility(ids, makePublic);
        _mediaSelected.clear();
        await loadMedia();
        showToast(`${res.changed} ${res.changed === 1 ? 'item atualizado' : 'itens atualizados'}.`, 'success');
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    // Cancel a download-only or URL→transcribe task via the same /api/transcribe/{tid}
    // endpoint (which is task-type agnostic on the backend).
    async function cancelMediaDownload(filename) {
      closeAllDDs();
      try {
        // Resolve task_id from active tasks (download-only doesn't store task_id in media.json)
        const res = await fetch('/api/active-tasks');
        const tasks = await res.json();
        let taskId = null;
        for (const [tid, t] of Object.entries(tasks)) {
          if (t.filename === filename) { taskId = tid; break; }
        }
        if (!taskId) {
          showToast('Tarefa não está mais ativa (já terminou?).', 'error');
          loadMedia();
          return;
        }
        const ok = await showConfirm({
          title: 'Cancelar download',
          message: 'O download em andamento será interrompido. O arquivo parcial é descartado.',
          confirmText: 'Cancelar download',
          cancelText: 'Continuar',
          danger: true,
        });
        if (!ok) return;
        const r = await fetch(`/api/transcribe/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
        if (!r.ok) { showToast('Não foi possível cancelar.', 'error'); return; }
        _stopPoll(taskId);
        await loadMedia();
        showToast('Download cancelado.', '');
      } catch {
        showToast('Erro de rede ao cancelar.', 'error');
      }
    }

    function dlMediaFile(filename) {
      window.location = `/api/download-media/${encodeURIComponent(filename)}`;
    }

    async function retryMediaFile(filename) {
      closeAllDDs();
      try {
        const res = await fetch(`/api/retry/${encodeURIComponent(filename)}`, { method: 'POST' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { showToast(data.detail || 'Erro ao tentar novamente.', 'error'); return; }
        showToast('Reenviado — acompanhe o progresso na lista.', 'success');
        await loadMedia();
      } catch {
        showToast('Erro de rede ao tentar novamente.', 'error');
      }
    }

    async function deleteMediaFile(filename) {
      const ok = await showConfirm({
        title: 'Excluir mídia original',
        message: 'O arquivo físico será removido do cofre local e não poderá mais ser re-baixado ou re-transcrito. Espaço em disco será liberado.',
        confirmText: 'Excluir mídia',
        danger: true
      });
      if (!ok) return;
      try {
        const res = await fetch(`/api/delete-media/${encodeURIComponent(filename)}`, { method: 'DELETE' });
        if (!res.ok) {
          let msg = 'Erro ao remover mídia.';
          try { const e = await res.json(); if (e.detail) msg = e.detail; } catch {}
          showToast(msg, 'error');
          return;
        }
        showToast('Mídia original excluída', 'success');
        loadMedia();
      } catch (e) {
        showToast('Erro ao remover', 'error');
      }
    }

// ═══════════════════════════════════════════════════════════════
// Redes Sociais — coleta (ego-lite), mosaico 9:16, download + transcrição
// ═══════════════════════════════════════════════════════════════
let _socialRows = [];          // linhas do dataset carregado
let _socialProfile = {};       // perfil da coleta (avatar, seguidores…)
let _socialSel = new Set();    // códigos selecionados (clique / Cmd / Shift)
let _socialLastIdx = null;     // último índice clicado (para range com Shift)
let _socialMode = 'profile';
let _socialNetwork = 'instagram';

const _SOCIAL_NET_UI = {
  instagram: { label: 'Perfil do Instagram', ph: '@perfil', period: true },
  tiktok:    { label: 'Perfil do TikTok',    ph: '@perfil', period: false },
  youtube:   { label: 'Canal do YouTube',    ph: '@canal ou URL do canal', period: false },
  facebook:  { label: 'Página do Facebook',  ph: 'nome da página ou URL', period: false },
};
function setSocialNetwork(net) {
  _socialNetwork = net;
  const ui = _SOCIAL_NET_UI[net] || _SOCIAL_NET_UI.instagram;
  const lbl = document.getElementById('social-username-label');
  const inp = document.getElementById('social-username');
  const period = document.getElementById('social-period-field');
  if (lbl) lbl.textContent = ui.label;
  if (inp) inp.placeholder = ui.ph;
  if (period) period.style.display = ui.period ? '' : 'none';   // período só no Instagram
}
let _socialDatasetId = null;
let _socialInited = false;

function socialErCls(er) {
  if (er == null) return 'lo';
  if (er >= 5) return 'hi';
  if (er >= 2) return 'mid';
  return 'lo';
}
function socialAvg(rows, f) {
  const v = rows.map(f).filter(x => x != null);
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

function renderSocialHeader() {
  const p = _socialProfile || {};
  const u = p.username || _socialDatasetId || '?';
  const initial = esc(String(u)[0].toUpperCase());
  const pic = p.profile_pic
    ? `<img src="/api/social/thumb?url=${encodeURIComponent(p.profile_pic)}" onerror="this.remove()" alt="">` : '';
  const stats = [
    p.followers ? `${socialFmtNum(p.followers)} seguidores` : '',
    p.posts_total ? `${socialFmtNum(p.posts_total)} posts no perfil` : '',
    `${_socialRows.length} posts coletados`,
  ].filter(Boolean).join('&nbsp;·&nbsp;');
  document.getElementById('social-profile-head').innerHTML = `
    <span class="social-avatar">${initial}${pic}</span>
    <div class="social-prof-meta">
      <div class="social-prof-name">@${esc(u)}${p.full_name ? ` <span>· ${esc(p.full_name)}</span>` : ''}</div>
      <div class="social-prof-stats">${stats}</div>
    </div>
    <div class="social-prof-actions">
      <button type="button" class="btn btn-soft" id="social-export-btn" onclick="socialExport()">${sic('dl')} Exportar Excel</button>
    </div>`;
}

function renderSocialKPIs(rows) {
  const box = document.getElementById('social-kpis');
  if (!box) return;
  const viewsAvg = socialAvg(rows, r => r.views);
  const erAvg = socialAvg(rows, r => r.er);
  const metric = (icon, label, val) =>
    `<div class="social-metric"><div class="social-metric-l">${sic(icon)} ${label}</div><div class="social-metric-v">${val}</div></div>`;
  box.innerHTML =
    metric('eye', 'Views médias', viewsAvg != null ? socialFmtNum(Math.round(viewsAvg)) : '—') +
    metric('heart', 'Likes médios', socialFmtNum(Math.round(socialAvg(rows, r => r.likes) || 0))) +
    metric('comment', 'Comentários médios', socialFmtNum(Math.round(socialAvg(rows, r => r.comments) || 0))) +
    metric('zap', 'ER médio', (erAvg != null ? erAvg.toFixed(2) : '—') + '<small> %</small>');
}

function socialThumbUrl(u) { return '/api/social/thumb?url=' + encodeURIComponent(u); }
function socialMediaUrl(u) { return '/api/social/media?url=' + encodeURIComponent(u); }

const _SOCIAL_TYPE_ICON = { 'Reel/Vídeo': 'film', 'Foto': 'image', 'Carrossel': 'layers' };

function socialFmtNum(n) {
  if (n === null || n === undefined) return '—';
  if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace('.0', '') + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(n >= 1e4 ? 0 : 1).replace('.0', '') + 'K';
  return String(n);
}
function socialFmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d)) return '';
  return d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit', year: '2-digit' });
}
function socialFmtDur(s) {
  if (!s) return '';
  const m = Math.floor(s / 60), sec = Math.round(s % 60);
  return m ? `${m}:${String(sec).padStart(2, '0')}` : `0:${String(sec).padStart(2, '0')}`;
}

async function initSocialTab() {
  if (_socialInited) return;
  _socialInited = true;
  // Estado inicial: mostra o empty-state explicativo enquanto não há coleta aberta.
  if (document.getElementById('social-analytics').style.display === 'none') {
    document.getElementById('social-empty').style.display = 'flex';
  }
  try {
    const st = await (await fetch('/api/social/status')).json();
    const el = document.getElementById('social-engine-status');
    if (st.ego_browser) {
      el.textContent = 'ego lite conectado';
      el.className = 'social-engine-status ok';
    } else {
      el.textContent = 'ego lite não encontrado — abra e faça login no Instagram';
      el.className = 'social-engine-status warn';
    }
  } catch (e) { /* ignore */ }
  await refreshSocialDatasets();
}

async function refreshSocialDatasets() {
  try {
    const list = await (await fetch('/api/social/datasets')).json();
    const picker = document.getElementById('social-dataset-picker');
    if (!list.length) { picker.style.display = 'none'; return; }
    picker.style.display = '';
    picker.innerHTML = '<option value="">Coletas anteriores…</option>' +
      list.map(d => `<option value="${esc(d.id)}">@${esc(d.username)} · ${d.count} posts · ${socialFmtDate(d.collected_at)}</option>`).join('');
  } catch (e) { /* ignore */ }
}

function setSocialMode(mode) {
  _socialMode = mode;
  document.getElementById('social-mode-profile').setAttribute('aria-selected', mode === 'profile');
  document.getElementById('social-mode-urls').setAttribute('aria-selected', mode === 'urls');
  document.getElementById('social-mode-profile').tabIndex = mode === 'profile' ? 0 : -1;
  document.getElementById('social-mode-urls').tabIndex = mode === 'urls' ? 0 : -1;
  document.getElementById('social-input-profile').style.display = mode === 'profile' ? '' : 'none';
  document.getElementById('social-input-urls').style.display = mode === 'urls' ? '' : 'none';
}

async function startSocialCollect() {
  const btn = document.getElementById('social-collect-btn');
  const hint = document.getElementById('social-collect-hint');
  let url, fd = new FormData();
  if (_socialMode === 'profile') {
    const username = document.getElementById('social-username').value.trim();
    if (!username) { showToast('Informe o perfil.', 'error'); return; }
    fd.append('username', username);
    // Vazio = sem teto: o servidor traz tudo o que cabe no período escolhido.
    fd.append('max_posts', document.getElementById('social-max').value || '');
    fd.append('since_days', document.getElementById('social-period').value || '');
    fd.append('platform', (document.getElementById('social-network') || {}).value || 'instagram');
    url = '/api/social/collect';
  } else {
    const urls = document.getElementById('social-urls').value.trim();
    if (!urls) { showToast('Cole ao menos uma URL.', 'error'); return; }
    fd.append('urls', urls);
    url = '/api/social/collect-urls';
  }
  btn.disabled = true;
  hint.textContent = '';
  document.getElementById('social-empty').style.display = 'none';   // some o empty-state enquanto coleta
  document.getElementById('social-progress').style.display = '';
  document.getElementById('social-progress').textContent = 'Conectando ao ego lite…';
  try {
    const r = await fetch(url, { method: 'POST', body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || 'falha ao coletar');
    pollSocialJob(j.job_id);
  } catch (e) {
    btn.disabled = false;
    hint.textContent = '';
    document.getElementById('social-progress').style.display = 'none';
    showToast('Erro ao coletar: ' + e.message, 'error');
  }
}

function pollSocialJob(jobId, onDone) {
  // Timer LOCAL por chamada: ações sociais concorrentes (coletar, baixar um
  // card, baixar+transcrever) não podem cancelar o polling uma da outra.
  const prog = document.getElementById('social-progress');
  const isCollect = !onDone;   // coleta usa o fluxo padrão (mostra progresso, recarrega)
  const timer = setInterval(async () => {
    try {
      const res = await fetch('/api/social/job/' + jobId);
      // Sem esta checagem, um 404 (job perdido num restart do servidor) parseia
      // como JSON normal, j.status fica undefined, nenhum clearInterval roda e
      // este timer bate no servidor a cada 1,2s PARA SEMPRE enquanto a aba
      // existir — uma vez por ação social feita antes do restart.
      if (!res.ok) {
        clearInterval(timer);
        if (prog) prog.textContent = '';
        const btn = document.getElementById('social-collect-btn');
        if (btn) btn.disabled = false;
        showToast(res.status === 404
          ? 'Esta tarefa não existe mais no servidor (ele foi reiniciado?). Tente de novo.'
          : 'Não foi possível acompanhar a tarefa.', 'error');
        return;
      }
      const j = await res.json();
      const p = j.progress;
      if (p && isCollect) {
        prog.textContent = ('collected' in p)
          ? `Coletando posts… ${p.collected}${p.target ? ' de ' + p.target : ''}`
          : `Processando… ${p.done} de ${p.target}`;
      }
      if (j.status === 'done') {
        clearInterval(timer);
        if (onDone) { onDone(j.result); }
        else {
          document.getElementById('social-collect-btn').disabled = false;
          document.getElementById('social-collect-hint').textContent = '';
          prog.style.display = 'none';
          await refreshSocialDatasets();
          if (j.result && j.result.ds_id) loadSocialDataset(j.result.ds_id);
        }
      } else if (j.status === 'error') {
        clearInterval(timer);
        showToast((isCollect ? 'Coleta falhou: ' : 'Ação falhou: ') + (j.error || ''), 'error');
        prog.style.display = 'none';   // erro vai pro toast; barra some (evita spinner + texto de erro)
        if (isCollect) {
          document.getElementById('social-collect-btn').disabled = false;
          document.getElementById('social-collect-hint').textContent = '';
        } else {
          onDone(null);   // deixa o chamador reabilitar botões mesmo em erro do job
        }
      }
    } catch (e) { /* keep polling */ }
  }, 1200);
}

async function loadSocialDataset(dsId) {
  if (!dsId) return;
  _socialDatasetId = dsId;
  _socialSel.clear();
  const prog = document.getElementById('social-progress');
  prog.style.display = '';
  prog.textContent = 'Carregando coleta…';
  try {
    const ds = await (await fetch('/api/social/dataset/' + encodeURIComponent(dsId))).json();
    _socialRows = ds.rows || [];
    _socialProfile = ds.profile || {};
    renderSocialHeader();
    document.getElementById('social-analytics').style.display = '';
    document.getElementById('social-empty').style.display = 'none';
    prog.style.display = 'none';
    renderSocialGrid();
  } catch (e) {
    prog.textContent = 'Erro ao carregar: ' + e.message;
  }
}

function socialFilteredRows() {
  const fmt = document.getElementById('social-format').value;
  const q = document.getElementById('social-search').value.trim().toLowerCase();
  const sort = document.getElementById('social-sort').value;
  let rows = _socialRows.slice();
  if (fmt === 'video') rows = rows.filter(r => r.is_video);
  else if (fmt !== 'all') rows = rows.filter(r => r.type === fmt);
  if (q) rows = rows.filter(r => (r.caption || '').toLowerCase().includes(q));
  const key = { date: 'ts', er: 'er', views: 'views', likes: 'likes', comments: 'comments', reshares: 'reshares' }[sort];
  rows.sort((a, b) => (b[key] || 0) - (a[key] || 0));
  return rows;
}

function renderSocialGrid() {
  const grid = document.getElementById('social-grid');
  const empty = document.getElementById('social-empty');
  if (!_socialRows.length) {
    grid.innerHTML = '';
    empty.style.display = '';
    return;
  }
  empty.style.display = 'none';
  const rows = socialFilteredRows();
  grid.innerHTML = rows.length ? rows.map(r => {
    const isSel = _socialSel.has(r.code);
    const plat = r.platform || 'Instagram';
    const thumb = r.thumb_url ? socialThumbUrl(r.thumb_url) : '';
    const vid = (r.media_urls || []).find(m => m.type === 'video');
    const canPreview = vid && plat === 'Instagram';   // só o IG entrega URL de CDN direta p/ o proxy
    const typeLabel = r.type === 'Reel/Vídeo' ? 'Reel' : r.type;
    const platBadge = plat !== 'Instagram' ? `<span class="social-badge social-plat">${esc(plat)}</span>` : '';
    const typeBadge = `<span class="social-badge">${sic(_SOCIAL_TYPE_ICON[r.type] || 'image')} ${esc(typeLabel)}</span>`;
    const durBadge = r.duration_s ? `<span class="social-dur">${sic('play')} ${socialFmtDur(r.duration_s)}</span>` : '';
    const erBadge = (r.er !== null && r.er !== undefined)
      ? `<span class="social-er social-er-${socialErCls(r.er)}">ER ${r.er}%</span>` : '';
    // jsAttr (e não esc) porque isto entra num literal JS dentro de onclick:
    // o parser de HTML decodifica &#39; ANTES de o JS compilar, então esc()
    // deixaria a aspa escapar da string. Mesmo padrão do resto do app.
    const cd = jsAttr(r.code);
    return `
    <div class="social-card${isSel ? ' selected' : ''}" data-code="${cd}" role="button" aria-pressed="${isSel}"
         tabindex="0" onclick="socialCardClick('${cd}', event)"
         onkeydown="if(event.key===' '||event.key==='Enter'){event.preventDefault();socialCardClick('${cd}',event)}">
      <span class="social-check" aria-hidden="true">${sic('check')}</span>
      <div class="social-thumb" ${canPreview ? `data-video="${esc(socialMediaUrl(vid.url))}"` : ''} onmouseenter="socialHover(this,true)" onmouseleave="socialHover(this,false)">
        ${thumb ? `<img loading="lazy" src="${thumb}" alt="" onerror="this.style.display='none'">` : '<div class="social-noimg">sem capa</div>'}
        <div class="social-badges">${platBadge}${typeBadge}</div>
        ${erBadge}
        ${durBadge}
        <div class="social-thumb-actions">
          <button type="button" class="social-iconbtn" title="Baixar mídia" aria-label="Baixar mídia" onclick="event.stopPropagation();socialQuickDownload('${cd}', this)">${sic('dl')}</button>
          <button type="button" class="social-iconbtn" title="Baixar métricas (CSV)" aria-label="Baixar métricas" onclick="event.stopPropagation();socialDownloadMetrics('${cd}')">${sic('chart')}</button>
          <button type="button" class="social-iconbtn" title="Baixar comentários (CSV)" aria-label="Baixar comentários" onclick="event.stopPropagation();socialFetchComments('${cd}', this)">${sic('comment')}</button>
          <a class="social-iconbtn" href="${esc(r.url)}" target="_blank" rel="noopener" title="Abrir na rede" aria-label="Abrir na rede" onclick="event.stopPropagation()">${sic('ext')}</a>
        </div>
      </div>
      <div class="social-meta">
        <div class="social-stats">
          ${r.views != null ? `<span title="Views">${sic('eye')} ${socialFmtNum(r.views)}</span>` : ''}
          <span title="Likes">${sic('heart')} ${socialFmtNum(r.likes)}</span>
          <span title="Comentários">${sic('comment')} ${socialFmtNum(r.comments)}</span>
          ${r.reshares ? `<span title="Reposts">${sic('share')} ${socialFmtNum(r.reshares)}</span>` : ''}
          <span class="social-date">${socialFmtDate(r.date)}</span>
        </div>
        <div class="social-caption" title="${esc(r.caption || '')}">${esc((r.caption || '').slice(0, 90)) || '<em>sem legenda</em>'}</div>
      </div>
    </div>`;
  }).join('') : '<div class="social-insight-empty" style="padding:32px 0;text-align:center">Nenhum post nos filtros atuais.</div>';
  renderSocialKPIs(rows);
  const rr = document.getElementById('social-resrow');
  if (rr) rr.innerHTML = `<b>${rows.length}</b> de ${_socialRows.length} posts nos filtros ativos` +
    ` · clique para selecionar · <b>Shift</b>/<b>⌘</b>+clique p/ vários · passe o mouse p/ prever`;
  updateSocialActionbar();
  if (_socialInsightsOpen) renderSocialInsights();
}

// ── Seleção: clique alterna; Shift+clique = intervalo; Cmd/Ctrl+clique = alterna ──
function socialCardClick(code, event) {
  const rows = socialFilteredRows();
  const idx = rows.findIndex(r => r.code === code);
  if (event && event.shiftKey && _socialLastIdx !== null && _socialLastIdx < rows.length) {
    const a = Math.min(_socialLastIdx, idx), b = Math.max(_socialLastIdx, idx);
    for (let i = a; i <= b; i++) _socialSel.add(rows[i].code);
  } else {
    if (_socialSel.has(code)) _socialSel.delete(code);
    else _socialSel.add(code);
  }
  _socialLastIdx = idx;
  renderSocialGrid();
}

function socialToggleAll(cb) {
  const rows = socialFilteredRows();
  if (cb.checked) rows.forEach(r => _socialSel.add(r.code));
  else rows.forEach(r => _socialSel.delete(r.code));
  renderSocialGrid();
}

function socialClearSel() {
  _socialSel.clear();
  _socialLastIdx = null;
  renderSocialGrid();
}

function updateSocialActionbar() {
  const n = _socialSel.size;
  document.getElementById('social-actionbar').style.display = n ? '' : 'none';
  // A barra é position:fixed — sem reservar espaço no fim do mosaico ela cobre
  // a última fileira de cards (e a linha com foco de teclado). Regras 340/573.
  document.getElementById('social-analytics')?.classList.toggle('com-actionbar', !!n);
  const byCode = new Map(_socialRows.map(r => [r.code, r]));
  let vids = 0;
  _socialSel.forEach(c => { const r = byCode.get(c); if (r && r.is_video) vids++; });
  document.getElementById('social-sel-count').textContent = n + (n === 1 ? ' selecionado' : ' selecionados');
  const bt = document.getElementById('social-btn-transcribe');
  bt.disabled = vids === 0;
  bt.textContent = vids ? `Transcrever (${vids})` : 'Transcrever';
  const all = document.getElementById('social-select-all');
  if (all) { const rows = socialFilteredRows(); all.checked = rows.length > 0 && rows.every(r => _socialSel.has(r.code)); }
}

function socialHover(thumbEl, on) {
  const src = thumbEl.getAttribute('data-video');
  if (!src) return;
  if (on) {
    if (thumbEl.querySelector('video')) return;
    const v = document.createElement('video');
    v.src = src; v.muted = true; v.loop = true; v.playsInline = true; v.className = 'social-preview';
    thumbEl.appendChild(v);
    v.play().catch(() => {});
  } else {
    const v = thumbEl.querySelector('video');
    if (v) { v.pause(); v.remove(); }
  }
}

// ── Download de MÉTRICAS (CSV, client-side) — individual ou em lote ──
function _socialCsv(rows) {
  const cols = [['code', 'codigo'], ['url', 'url'], ['type', 'tipo'], ['date', 'data'],
    ['views', 'views'], ['likes', 'likes'], ['comments', 'comentarios'], ['reshares', 'reposts'],
    ['er', 'er_pct'], ['duration_s', 'duracao_s'], ['hashtags', 'hashtags'], ['caption', 'legenda']];
  const cell = v => {
    let s = v == null ? '' : Array.isArray(v) ? v.join(' ') : String(v);
    s = s.replace(/"/g, '""').replace(/\r?\n/g, ' ');
    return /[";\n]/.test(s) ? `"${s}"` : s;
  };
  const head = cols.map(c => c[1]).join(';');
  const body = rows.map(r => cols.map(c => cell(r[c[0]])).join(';'));
  return '﻿' + [head, ...body].join('\r\n');
}
function socialDownloadMetrics(code) {
  const codes = code ? [code] : [..._socialSel];
  const byCode = new Map(_socialRows.map(r => [r.code, r]));
  const rows = codes.map(c => byCode.get(c)).filter(Boolean);
  if (!rows.length) { showToast('Selecione ao menos um item.', 'error'); return; }
  const uname = _socialProfile.username || 'perfil';
  const fname = code ? `metricas_${code}.csv` : `metricas_${uname}_${rows.length}posts.csv`;
  const blob = new Blob([_socialCsv(rows)], { type: 'text/csv;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = fname;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  showToast(`Métricas de ${rows.length} post(s) baixadas (CSV).`, 'success');
}

// ── Download de COMENTÁRIOS — um post (ícone no card) ou os selecionados ──
// Cada post é aberto no ego lite e os comentários vêm da própria rede; por isso
// leva alguns segundos por post e o backend limita a 25 por vez.
async function socialFetchComments(code, btnEl) {
  if (!_socialDatasetId) { showToast('Carregue uma coleta primeiro.', 'error'); return; }
  const codes = code ? [code] : [..._socialSel];
  if (!codes.length) { showToast('Selecione ao menos um item.', 'error'); return; }
  if (codes.length > 25) { showToast('Selecione no máximo 25 posts por vez.', 'error'); return; }

  const barBtn = document.getElementById('social-btn-comments');
  const prog = document.getElementById('social-progress');
  if (btnEl) btnEl.classList.add('loading');
  if (!code) { barBtn.disabled = true; barBtn.classList.add('loading'); }
  prog.style.display = '';
  prog.textContent = `Lendo comentários de ${codes.length} post(s)… isso abre o navegador, pode demorar.`;
  const done = () => {
    if (btnEl) btnEl.classList.remove('loading');
    barBtn.disabled = false; barBtn.classList.remove('loading');
    prog.style.display = 'none';
  };

  const fd = new FormData();
  fd.append('ds_id', _socialDatasetId);
  fd.append('codes', JSON.stringify(codes));
  try {
    const r = await fetch('/api/social/comments', { method: 'POST', body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || 'falha');
    pollSocialJob(j.job_id, (res) => {
      done();
      if (!res) return;   // job falhou — toast já mostrado
      const a = document.createElement('a');
      a.href = '/api/social/export-file/' + encodeURIComponent(res.csv);
      a.download = res.csv; document.body.appendChild(a); a.click(); a.remove();
      const falhas = (res.failures || []).length;
      showToast(`${res.count} comentário(s) de ${res.posts} post(s) baixados (CSV)` +
                (falhas ? ` · ${falhas} post(s) sem comentários lidos` : '') + '.',
                falhas ? 'error' : 'success');
    });
  } catch (e) {
    done();
    showToast('Erro: ' + e.message, 'error');
  }
}

// ── Download rápido de UM post (ícone ⬇ no card), com spinner no botão ──
async function socialQuickDownload(code, btnEl) {
  if (btnEl) btnEl.classList.add('loading');
  const fd = new FormData();
  fd.append('ds_id', _socialDatasetId);
  fd.append('download_codes', JSON.stringify([code]));
  fd.append('transcribe_codes', '[]');
  const im = document.getElementById('social-include-meta');
  fd.append('include_meta', im && im.checked ? 'true' : 'false');
  showToast('Baixando mídia…');
  try {
    const r = await fetch('/api/social/fetch', { method: 'POST', body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || 'falha');
    pollSocialJob(j.job_id, (res) => {
      if (btnEl) btnEl.classList.remove('loading');
      if (!res) return;
      showToast(res.downloaded ? 'Mídia baixada na Biblioteca.' : 'Nada baixado.',
                res.failed ? 'error' : 'success');
    });
  } catch (e) {
    if (btnEl) btnEl.classList.remove('loading');
    showToast('Erro: ' + e.message, 'error');
  }
}

// ── Ações em lote: mode 'media' (baixar) ou 'transcribe' (baixar + transcrever) ──
async function submitSocialFetch(mode) {
  const codes = [..._socialSel];
  if (!codes.length) { showToast('Selecione ao menos um item.', 'error'); return; }
  const byCode = new Map(_socialRows.map(r => [r.code, r]));
  let dl = [], tr = [];
  if (mode === 'transcribe') {
    tr = codes.filter(c => (byCode.get(c) || {}).is_video);
    dl = codes.filter(c => !(byCode.get(c) || {}).is_video);   // fotos só baixam
    if (!tr.length) { showToast('Nenhum vídeo selecionado para transcrever.', 'error'); return; }
  } else {
    dl = codes;
  }
  const fd = new FormData();
  fd.append('ds_id', _socialDatasetId);
  fd.append('download_codes', JSON.stringify(dl));
  fd.append('transcribe_codes', JSON.stringify(tr));
  fd.append('model', document.getElementById('social-model').value);
  fd.append('language', document.getElementById('social-language').value);
  const im = document.getElementById('social-include-meta');
  fd.append('include_meta', im && im.checked ? 'true' : 'false');
  const btns = ['social-btn-metrics', 'social-btn-comments', 'social-btn-download',
                'social-btn-transcribe'].map(id => document.getElementById(id));
  const clicked = document.getElementById(mode === 'transcribe' ? 'social-btn-transcribe' : 'social-btn-download');
  btns.forEach(b => b.disabled = true);
  clicked.classList.add('loading');
  const prog = document.getElementById('social-progress');
  prog.style.display = '';
  prog.textContent = mode === 'transcribe' ? 'Baixando e enviando p/ transcrição…' : 'Baixando mídia…';
  const done = () => { btns.forEach(b => b.disabled = false); clicked.classList.remove('loading'); prog.style.display = 'none'; };
  try {
    const r = await fetch('/api/social/fetch', { method: 'POST', body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || 'falha');
    pollSocialJob(j.job_id, (res) => {
      done();
      if (!res) return;   // job falhou — toast já mostrado
      socialClearSel();
      let msg = `${res.downloaded} arquivo(s) baixado(s)`;
      if (res.transcribing) msg += `, ${res.transcribing} em transcrição`;
      if (res.failed) msg += `, ${res.failed} falha(s)`;
      showToast(msg + '.', res.failed ? 'error' : 'success');
      if (res.transcribing) setTimeout(() => switchMainTab('transcriptions'), 900);
      else setTimeout(() => switchMainTab('media'), 900);
    });
  } catch (e) {
    done();
    showToast('Erro: ' + e.message, 'error');
  }
}

// ── Insights / Tendências (calculados client-side, refletem os filtros) ──
let _socialInsightsOpen = false;

function toggleSocialInsights() {
  _socialInsightsOpen = !_socialInsightsOpen;
  document.getElementById('social-insights-toggle').setAttribute('aria-pressed', _socialInsightsOpen);
  document.getElementById('social-insights').style.display = _socialInsightsOpen ? '' : 'none';
  if (_socialInsightsOpen) renderSocialInsights();
}

function socialComputeTrends(rows) {
  const WD = ['Segunda', 'Terça', 'Quarta', 'Quinta', 'Sexta', 'Sábado', 'Domingo'];
  const agg = (keyfn) => {
    const b = {};
    rows.forEach(r => {
      const k = keyfn(r); if (k === null || k === undefined) return;
      const e = b[k] || (b[k] = { n: 0, er: [], views: [] });
      e.n++; if (r.er != null) e.er.push(r.er); if (r.views) e.views.push(r.views);
    });
    return Object.entries(b).map(([k, e]) => ({
      key: k, posts: e.n,
      er: e.er.length ? +(e.er.reduce((a, c) => a + c, 0) / e.er.length).toFixed(2) : null,
      views: e.views.length ? Math.round(e.views.reduce((a, c) => a + c, 0) / e.views.length) : null,
    }));
  };
  const dOf = r => r.date ? new Date(r.date) : null;
  let weekday = agg(r => dOf(r) ? WD[(dOf(r).getDay() + 6) % 7] : null);
  weekday.sort((a, b) => WD.indexOf(a.key) - WD.indexOf(b.key));
  let hour = agg(r => dOf(r) ? dOf(r).getHours() : null).sort((a, b) => a.key - b.key);
  const durBucket = r => {
    const d = r.duration_s; if (!d) return null;
    if (d <= 15) return '0–15s'; if (d <= 30) return '15–30s';
    if (d <= 60) return '30–60s'; if (d <= 90) return '60–90s'; return '90s+';
  };
  const order = ['0–15s', '15–30s', '30–60s', '60–90s', '90s+'];
  let duration = agg(durBucket).sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
  let type = agg(r => r.type);
  const hb = {};
  rows.forEach(r => new Set(r.hashtags || []).forEach(h => {
    h = h.toLowerCase();
    const e = hb[h] || (hb[h] = { n: 0, er: [] });
    e.n++; if (r.er != null) e.er.push(r.er);
  }));
  let hashtag = Object.entries(hb).filter(([, e]) => e.n >= 2).map(([h, e]) => ({
    key: '#' + h, posts: e.n,
    er: e.er.length ? +(e.er.reduce((a, c) => a + c, 0) / e.er.length).toFixed(2) : 0,
  })).sort((a, b) => b.er - a.er).slice(0, 12);
  return { weekday, hour, type, duration, hashtag };
}

function socialBars(items, valKey, fmt) {
  if (!items.length) return '<div class="social-insight-empty">sem dados no filtro atual</div>';
  const max = Math.max(...items.map(i => i[valKey] || 0)) || 1;
  return items.map(i => {
    const v = i[valKey] || 0;
    const w = Math.max(2, Math.round(v / max * 100));
    return `<div class="social-bar-row"><span class="social-bar-label" title="${esc(String(i.key))}">${esc(String(i.key))}</span>` +
      `<span class="social-bar-track"><span class="social-bar-fill" style="width:${w}%"></span></span>` +
      `<span class="social-bar-val">${fmt(v)}</span></div>`;
  }).join('');
}

function renderSocialInsights() {
  if (!_socialInsightsOpen) return;
  const rows = socialFilteredRows();
  const t = socialComputeTrends(rows);
  const pct = v => v + '%';
  document.getElementById('social-insights').innerHTML =
    `<div class="social-insight-card"><h4>ER médio por dia da semana</h4>${socialBars(t.weekday, 'er', pct)}</div>` +
    `<div class="social-insight-card"><h4>Views médias por hora de postagem</h4>${socialBars(t.hour, 'views', socialFmtNum)}</div>` +
    `<div class="social-insight-card"><h4>ER médio por formato</h4>${socialBars(t.type, 'er', pct)}</div>` +
    `<div class="social-insight-card"><h4>ER médio por duração (reels)</h4>${socialBars(t.duration, 'er', pct)}</div>` +
    `<div class="social-insight-card social-insight-wide"><h4>${sic('hash')} Top hashtags por ER (mín. 2 posts)</h4>${socialBars(t.hashtag, 'er', pct)}</div>`;
}

async function socialExport() {
  if (!_socialDatasetId) { showToast('Carregue uma coleta primeiro.', 'error'); return; }
  const btn = document.getElementById('social-export-btn');
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = 'Gerando…';
  try {
    const fd = new FormData();
    fd.append('ds_id', _socialDatasetId);
    fd.append('sort', document.getElementById('social-sort').value);
    const r = await fetch('/api/social/export', { method: 'POST', body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || 'falha');
    const a = document.createElement('a');
    a.href = '/api/social/export-file/' + encodeURIComponent(j.excel);
    a.download = j.excel; document.body.appendChild(a); a.click(); a.remove();
    showToast('Excel gerado' + (j.thumbs ? '' : ' (sem miniaturas — Pillow ausente)') + '.', 'success');
  } catch (e) {
    showToast('Erro ao exportar: ' + e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = old;
  }
}

// ═══════════════════════════════════════════════════════════════
//  ASSINATURAS — acompanha canais/perfis e traz o que sai de novo
// ═══════════════════════════════════════════════════════════════
// Toda esta seção é admin-only: o botão da aba tem .admin-only, switchMainTab
// bloqueia por _ADMIN_ONLY_TABS e o servidor recusa com 403. Três camadas.
let _subs = [];

const _SUBS_PLATFORM_LABEL = {
  youtube: 'YouTube', instagram: 'Instagram',
  tiktok: 'TikTok',   facebook: 'Facebook',
};

function _subsMsg(text, kind) {
  const el = document.getElementById('subs-msg');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'pub-msg' + (text ? ' is-' + kind : '');
}

function _subsFmtWhen(ts) {
  if (!ts) return 'nunca';
  const diff = (Date.now() / 1000) - ts;
  if (diff < 60)    return 'agora há pouco';
  if (diff < 3600)  return `há ${Math.floor(diff / 60)} min`;
  if (diff < 86400) return `há ${Math.floor(diff / 3600)} h`;
  return `há ${Math.floor(diff / 86400)} d`;
}

async function loadSubscriptions() {
  try {
    const r = await fetch('/api/subscriptions');
    if (!r.ok) { _subsMsg('Não foi possível carregar as assinaturas.', 'error'); return; }
    const d = await r.json();
    _subs = d.subscriptions || [];
    renderSubscriptions();
  } catch {
    _subsMsg('Erro de rede ao carregar as assinaturas.', 'error');
  }
}

function renderSubscriptions() {
  const box = document.getElementById('subs-list');
  if (!box) return;
  const cnt = document.getElementById('subs-count');
  if (cnt) cnt.textContent = _subs.length ? `(${_subs.length})` : '';
  if (!_subs.length) {
    box.innerHTML = `
      <div class="subs-empty">
        <div class="subs-empty-title">Nenhum canal por enquanto</div>
        <p class="subs-empty-text">
          Cole o endereço de um canal no campo acima e clique em
          <strong>Acompanhar canal</strong>. Ele aparece aqui, com um botão para
          baixar os vídeos na hora.
        </p>
      </div>`;
    return;
  }
  box.innerHTML = _subs.map(s => {
    const statusCls = s.last_status === 'erro' ? 'error'
                    : s.paused ? '' : 'success';
    return `
    <div class="subs-item${s.paused ? ' is-paused' : ''}">
      <div class="subs-item-main">
        <div class="subs-item-title">
          ${esc(s.label)}
          <span class="social-badge">${esc(_SUBS_PLATFORM_LABEL[s.platform] || s.platform)}</span>
          ${s.paused ? '<span class="social-badge">pausada</span>' : ''}
          ${s.auto_transcribe ? '<span class="social-badge">transcreve</span>'
                              : '<span class="social-badge">só baixa</span>'}
        </div>
        <div class="subs-item-sub">
          ${esc(s.target)} · a cada ${esc(String(s.interval_hours))}h ·
          até ${esc(String(s.max_per_check))} por checagem
          ${s.folder ? ` · pasta ${esc(s.folder)}` : ''}
        </div>
        <div class="subs-item-status ${statusCls}">
          Última checagem: ${esc(_subsFmtWhen(s.last_check_at))} — ${esc(s.last_message || '—')}
          ${s.total_fetched ? ` · ${esc(String(s.total_fetched))} baixados no total` : ''}
        </div>
      </div>
      <div class="subs-item-actions">
        <button type="button" class="btn btn-primary" onclick="downloadLatestFromSub('${jsAttr(s.id)}')"
                title="Traz os vídeos mais recentes deste canal agora mesmo">
          ${sic('dl')} Baixar vídeos agora
        </button>
        <div class="dd-wrap">
          <button type="button" class="dots-btn" aria-label="Mais ações — ${esc(s.label)}"
                  aria-haspopup="menu" aria-expanded="false"
                  onclick="toggleDD('sub-${jsAttr(s.id)}', this, event)">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></svg>
          </button>
          <div class="dropdown" id="dd-sub-${esc(s.id)}" role="menu">
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="checkSubscriptionNow('${jsAttr(s.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>
              Procurar novidades
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="toggleSubscription('${jsAttr(s.id)}', ${s.paused ? 'false' : 'true'})">
              ${s.paused
                ? `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="5 3 19 12 5 21 5 3"/></svg> Retomar`
                : `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg> Pausar`}
            </div>
            <div class="dd-sep"></div>
            <div class="dd-item danger" role="menuitem" tabindex="-1" onclick="deleteSubscription('${jsAttr(s.id)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
              Parar de acompanhar
            </div>
          </div>
        </div>
      </div>
    </div>`;
  }).join('');
}

async function addSubscription() {
  const platform = document.getElementById('subs-platform')?.value || 'youtube';
  const target   = (document.getElementById('subs-target')?.value || '').trim();
  if (!target) {
    _subsMsg('Informe o canal ou perfil que você quer acompanhar.', 'error');
    document.getElementById('subs-target')?.focus();
    return;
  }
  const fd = new FormData();
  fd.append('platform', platform);
  fd.append('target', target);
  fd.append('label',  document.getElementById('subs-label')?.value || '');
  fd.append('folder', document.getElementById('subs-folder')?.value || '');
  fd.append('model',    document.getElementById('subs-model')?.value || 'turbo');
  fd.append('language', document.getElementById('subs-language')?.value || 'pt');
  fd.append('interval_hours', document.getElementById('subs-interval')?.value || '6');
  fd.append('max_per_check',  document.getElementById('subs-max')?.value || '5');
  fd.append('initial_import', document.getElementById('subs-initial')?.value || '0');
  fd.append('auto_transcribe', document.getElementById('subs-auto')?.value || 'true');

  try {
    const r = await fetch('/api/subscriptions', { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { _subsMsg(d.detail || 'Não foi possível assinar.', 'error'); return; }
    document.getElementById('subs-target').value = '';
    document.getElementById('subs-label').value  = '';
    _subsMsg(`Assinatura criada. A primeira checagem acontece em instantes.`, 'ok');
    showToast('Assinatura criada.', 'success');
    await loadSubscriptions();
  } catch {
    _subsMsg('Erro de rede ao criar a assinatura.', 'error');
  }
}

async function toggleSubscription(id, paused) {
  const fd = new FormData();
  fd.append('paused', paused ? 'true' : 'false');
  try {
    const r = await fetch(`/api/subscriptions/${encodeURIComponent(id)}`, { method: 'POST', body: fd });
    if (!r.ok) { _subsMsg('Não foi possível alterar a assinatura.', 'error'); return; }
    await loadSubscriptions();
  } catch {
    _subsMsg('Erro de rede.', 'error');
  }
}

async function deleteSubscription(id) {
  const sub = _subs.find(s => s.id === id);
  const ok = await showConfirm({
    title: 'Excluir assinatura',
    message: `Parar de acompanhar "${sub?.label || id}"? O que já foi baixado continua no acervo.`,
    confirmText: 'Excluir',
    danger: true,
  });
  if (!ok) return;
  try {
    const r = await fetch(`/api/subscriptions/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (!r.ok) { _subsMsg('Não foi possível excluir.', 'error'); return; }
    showToast('Assinatura removida.', 'success');
    await loadSubscriptions();
  } catch {
    _subsMsg('Erro de rede.', 'error');
  }
}

// "Baixar vídeos agora": traz os mais recentes do canal sem esperar novidade.
// É o que a maioria quer ao assinar um canal — pegar o que já está lá.
async function downloadLatestFromSub(id) {
  const sub = _subs.find(s => s.id === id);
  const quantidade = await showChoice({
    title: `Baixar de "${sub?.label || 'canal'}"`,
    message: sub?.auto_transcribe
      ? 'Os vídeos serão baixados e transcritos automaticamente. Quantos você quer trazer agora?'
      : 'Os vídeos serão baixados (sem transcrever). Quantos você quer trazer agora?',
    choices: [
      { value: '1',  label: 'O mais recente',   description: 'Só o último vídeo publicado' },
      { value: '3',  label: '3 mais recentes',  description: 'Bom para testar' },
      { value: '5',  label: '5 mais recentes',  description: 'Recomendado' },
      { value: '10', label: '10 mais recentes', description: 'Pode demorar bastante' },
    ],
  });
  if (!quantidade) return;

  const fd = new FormData();
  fd.append('quantidade', quantidade);
  try {
    const r = await fetch(`/api/subscriptions/${encodeURIComponent(id)}/download-latest`,
                          { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { _subsMsg(d.detail || 'Não foi possível iniciar.', 'error'); return; }
    _subsMsg(`Buscando os ${quantidade} mais recentes… acompanhe em `
           + `${sub?.auto_transcribe ? 'Transcrições' : 'Biblioteca de Mídia'}.`, 'ok');
    showToast('Busca iniciada — os vídeos vão aparecer na lista conforme chegam.', 'success');
    setTimeout(loadSubscriptions, 5000);
    setTimeout(loadSubscriptions, 15000);
  } catch {
    _subsMsg('Erro de rede.', 'error');
  }
}

async function checkSubscriptionNow(id) {
  _subsMsg('Checando… nas redes sociais isso abre o ego lite e pode demorar um pouco.', 'ok');
  try {
    const r = await fetch(`/api/subscriptions/${encodeURIComponent(id)}/check`, { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { _subsMsg(d.detail || 'Não foi possível checar.', 'error'); return; }
    // A checagem roda em thread no servidor: recarrega em alguns segundos para
    // mostrar o resultado sem obrigar o usuário a atualizar a página.
    setTimeout(loadSubscriptions, 4000);
    setTimeout(loadSubscriptions, 12000);
  } catch {
    _subsMsg('Erro de rede.', 'error');
  }
}

// ═══════════════════════════════════════════════════════════════
//  COMPRESSÃO DE MÍDIA — reduz o tamanho sem perder o arquivo
// ═══════════════════════════════════════════════════════════════
// Admin-only: reescreve arquivos do acervo (inclusive privados) e, com
// "substituir", é irreversível para quem só tinha aquela cópia.
const _COMPRESS_PRESET_KEY = 'wt:compress-preset';

// Comprimir UM arquivo, direto do menu da linha. É o caminho que a maioria
// usa: ninguém deveria precisar descobrir que existe uma barra de seleção em
// massa para conseguir comprimir um vídeo.
async function compressOneMedia(filename) {
  closeAllDDs();
  await _compressFiles([filename]);
}

// Comprimir os selecionados (barra de ações em massa).
async function compressSelectedMedia() {
  // Mesma fonte que excluir/publicar/retentar usam: só o que está VISÍVEL no
  // filtro atual. Com Array.from(_mediaSelected) a compressão pegava também
  // itens escondidos pelo filtro — divergente do resto da barra de ações.
  const files = (typeof _selectedVisibleMediaIds === 'function')
    ? _selectedVisibleMediaIds()
    : Array.from(_mediaSelected);
  if (!files.length) return;
  await _compressFiles(files);
}

// Núcleo compartilhado pelos dois caminhos, para não haver duas experiências
// diferentes de compressão dependendo de onde o usuário clicou.
async function _compressFiles(files) {
  // Só faz sentido para áudio/vídeo — nunca some com a seleção em silêncio.
  const alvos = files.filter(f => {
    const t = _fileTypeFor(f);
    return t === 'video' || t === 'audio';
  });
  if (!alvos.length) {
    showToast('Só é possível comprimir áudio ou vídeo.', 'error');
    return;
  }

  let caps;
  try {
    caps = await (await fetch('/api/compress/capabilities')).json();
  } catch {
    showToast('Não foi possível falar com o servidor.', 'error');
    return;
  }
  if (!caps.available) {
    await showAlert({
      title: 'FFmpeg não encontrado',
      message: 'A compressão precisa do FFmpeg instalado nesta máquina. '
             + 'Instale com "brew install ffmpeg" e tente de novo.',
    });
    return;
  }

  // Estimativa real do primeiro arquivo — dá ao usuário uma noção concreta do
  // ganho antes de ele confirmar uma operação que reescreve arquivos.
  let previa = '';
  try {
    const saved = localStorage.getItem(_COMPRESS_PRESET_KEY) || 'medio';
    const r = await fetch(`/api/compress/plan/${encodeURIComponent(alvos[0])}?preset=${encodeURIComponent(saved)}`);
    if (r.ok) {
      const p = await r.json();
      previa = p.worth_it
        ? `\n\nExemplo (${alvos[0]}): ${_formatBytes(p.size_bytes)} → cerca de `
          + `${_formatBytes(p.estimated_bytes)} (~${p.estimated_saving_pct}% menor).`
        : `\n\nObservação: "${alvos[0]}" já está compacto e será mantido como está.`;
    }
  } catch { /* estimativa é um extra — segue sem ela */ }

  const preset = await showChoice({
    title: `Comprimir ${alvos.length} ${alvos.length === 1 ? 'arquivo' : 'arquivos'}`,
    message: 'Escolha o nível. O arquivo original é substituído pelo comprimido — '
           + 'quem já tinha baixado não é afetado, mas no servidor fica só a versão nova.'
           + (caps.hw_h264 ? ' Este Mac comprime por hardware, então costuma ser rápido.' : '')
           + previa,
    choices: (caps.presets || []).map(p => ({
      value: p.id,
      label: p.label,
      danger: p.id === 'forte',
    })),
  });
  if (!preset) return;

  try { localStorage.setItem(_COMPRESS_PRESET_KEY, preset); } catch {}

  const fd = new FormData();
  fd.append('files', alvos.join(','));
  fd.append('preset', preset);
  fd.append('replace', 'true');
  try {
    const r = await fetch('/api/compress', { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível comprimir.', 'error'); return; }
    showToast(`Comprimindo ${d.count} ${d.count === 1 ? 'arquivo' : 'arquivos'}…`, 'success');
    // Sem este aviso o usuário achava que TODOS foram enviados: os que estavam
    // baixando/transcrevendo são pulados de propósito (comprimir durante uma
    // transcrição deixava o item preso em "processando").
    if (d.skipped_active && d.skipped_active.length) {
      showToast(`${d.skipped_active.length} arquivo(s) em uso agora não foram comprimidos. `
              + `Tente de novo quando terminarem.`, '');
    }
    // Cada arquivo tem sua própria task — acompanha todas.
    (d.started || []).forEach(s => pollCompression(s.task_id, s.file));
  } catch {
    showToast('Erro de rede ao iniciar a compressão.', 'error');
  }
}

function pollCompression(taskId, filename) {
  if (_activePolls[taskId]) return;
  _activePolls[taskId] = setInterval(async () => {
    try {
      const res = await fetch(`/api/progress/${taskId}`);
      if (!res.ok) { _stopPoll(taskId); return; }
      const d = await res.json();
      _updateRowStatus(filename, d.status, d.progress || 0, d.phase, d.phase_progress);

      if (d.status === 'done') {
        _stopPoll(taskId);
        if (d.skipped) {
          showToast(`"${filename}": ${d.message || 'mantido como estava'}.`, '');
        } else {
          showToast(`"${filename}" comprimido — ${_formatBytes(d.saved_bytes || 0)} liberados `
                  + `(${d.saved_pct}% menor).`, 'success');
        }
        if (typeof loadMedia === 'function') loadMedia();
        loadStats();
      } else if (d.status === 'error') {
        _stopPoll(taskId);
        showToast(`Falha ao comprimir "${filename}": ${d.error || 'erro'}`, 'error');
        if (typeof loadMedia === 'function') loadMedia();
      } else if (d.status === 'cancelled') {
        _stopPoll(taskId);
        if (typeof loadMedia === 'function') loadMedia();
      }
    } catch { /* blip de rede */ }
  }, 900);
}

// ═══════════════════════════════════════════════════════════════
//  PAUSAR / RETOMAR DOWNLOAD
// ═══════════════════════════════════════════════════════════════
// Vale só para download: uma transcrição é uma única chamada ao Whisper que
// não dá para interromper no meio — para ela existe o cancelar.
// Resolve o task_id a partir do nome do arquivo: media.json não guarda esse id
// (mesmo caminho que cancelMediaDownload já usava).
async function _taskIdForMediaFile(filename, includePaused) {
  const url = '/api/active-tasks' + (includePaused ? '?include_paused=true' : '');
  const res = await fetch(url);
  if (!res.ok) return null;
  const tasks = await res.json();
  for (const [tid, t] of Object.entries(tasks)) {
    if (t.filename === filename) return tid;
  }
  return null;
}

async function pauseMediaDownload(filename) {
  closeAllDDs();
  try {
    const taskId = await _taskIdForMediaFile(filename, false);
    if (!taskId) {
      showToast('Este download não está mais ativo.', 'error');
      loadMedia();
      return;
    }
    await pauseDownload(taskId);
    setTimeout(loadMedia, 1200);
  } catch {
    showToast('Erro de rede ao pausar.', 'error');
  }
}

async function resumeMediaDownload(filename) {
  closeAllDDs();
  try {
    const taskId = await _taskIdForMediaFile(filename, true);
    if (!taskId) {
      // Depois de um restart do servidor a task some da memória; o arquivo
      // parcial continua no disco, então reenviar a URL reaproveita o que já veio.
      showToast('Este download não está mais na fila do servidor. '
              + 'Use "Tentar novamente" para retomar.', 'error');
      loadMedia();
      return;
    }
    await resumeDownload(taskId, null);
    setTimeout(loadMedia, 1500);
    const iv = setInterval(loadMedia, 5000);
    setTimeout(() => clearInterval(iv), 120000);
  } catch {
    showToast('Erro de rede ao retomar.', 'error');
  }
}

async function pauseDownload(taskId) {
  try {
    const r = await fetch(`/api/transcribe/${encodeURIComponent(taskId)}/pause`, { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível pausar.', 'error'); return; }
    showToast(d.message || 'Pausando…', '');
  } catch {
    showToast('Erro de rede ao pausar.', 'error');
  }
}

async function resumeDownload(taskId, filename) {
  try {
    const r = await fetch(`/api/transcribe/${encodeURIComponent(taskId)}/resume`, { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível retomar.', 'error'); return; }
    showToast(d.message || 'Retomando…', 'success');
    if (filename) pollProgressForRow(taskId, filename);
  } catch {
    showToast('Erro de rede ao retomar.', 'error');
  }
}

// ═══════════════════════════════════════════════════════════════
//  COMPRIMIR — arrasta um arquivo do computador e recebe menor
// ═══════════════════════════════════════════════════════════════
// Diferente da compressão da Biblioteca (que age no que já está no acervo),
// aqui o arquivo vem da máquina do usuário na hora.
const _compressJobs = new Map();   // task_id -> {name, size}

function _compressMsg(text, kind) {
  const el = document.getElementById('compress-msg');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'pub-msg' + (text ? ' is-' + kind : '');
}

function handleCompressDragOver(e) {
  e.preventDefault();
  document.getElementById('compress-drop')?.classList.add('dragover');
}

function handleCompressDragLeave(e) {
  e.preventDefault();
  document.getElementById('compress-drop')?.classList.remove('dragover');
}

function handleCompressDrop(e) {
  e.preventDefault();
  document.getElementById('compress-drop')?.classList.remove('dragover');
  const files = Array.from(e.dataTransfer?.files || []);
  if (files.length) _enviarParaComprimir(files);
}

function handleCompressFileSelect(e) {
  const files = Array.from(e.target.files || []);
  if (files.length) _enviarParaComprimir(files);
  e.target.value = '';   // permite reenviar o mesmo arquivo depois
}

async function _enviarParaComprimir(files) {
  const preset = document.getElementById('compress-preset')?.value || 'medio';

  // Só áudio/vídeo — avisa em vez de falhar lá no servidor.
  const validos = files.filter(f => /^(video|audio)\//.test(f.type) ||
                                    /\.(mp4|mov|mkv|avi|webm|m4v|mp3|m4a|wav|aac|flac|ogg)$/i.test(f.name));
  const ignorados = files.length - validos.length;
  if (!validos.length) {
    _compressMsg('Envie um arquivo de vídeo ou áudio.', 'error');
    return;
  }
  if (ignorados > 0) {
    _compressMsg(`${ignorados} arquivo(s) ignorado(s) — só dá para comprimir vídeo ou áudio.`, 'error');
  }

  for (const file of validos) {
    const linhaId = 'up-' + Math.random().toString(36).slice(2, 10);
    _renderCompressRow(linhaId, { name: file.name, size: file.size, fase: 'enviando', pct: 0 });
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('preset', preset);
      const r = await fetch('/api/compress/upload', { method: 'POST', body: fd });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        _renderCompressRow(linhaId, { name: file.name, size: file.size,
                                      fase: 'erro', erro: d.detail || 'falhou ao enviar' });
        continue;
      }
      _compressJobs.set(d.task_id, { name: file.name, size: file.size, linhaId });
      _renderCompressRow(linhaId, { name: file.name, size: file.size, fase: 'comprimindo', pct: 0 });
      _acompanharCompressao(d.task_id);
    } catch {
      _renderCompressRow(linhaId, { name: file.name, size: file.size,
                                    fase: 'erro', erro: 'erro de rede' });
    }
  }
}

function _renderCompressRow(linhaId, info) {
  const box = document.getElementById('compress-list');
  if (!box) return;
  let row = document.getElementById(linhaId);
  if (!row) {
    row = document.createElement('div');
    row.id = linhaId;
    row.className = 'subs-item';
    box.prepend(row);
  }
  const barra = (info.fase === 'comprimindo' || info.fase === 'enviando')
    ? `<div class="compress-bar"><div class="compress-bar-fill" style="width:${Math.round(info.pct || 0)}%"></div></div>`
    : '';
  let estado, cls = '';
  if (info.fase === 'enviando')          estado = 'Enviando para o servidor…';
  else if (info.fase === 'comprimindo')  estado = `Comprimindo… ${Math.round(info.pct || 0)}%`;
  else if (info.fase === 'pronto')       { estado = `Pronto — ${esc(info.resumo)}`; cls = 'success'; }
  else if (info.fase === 'pulado')       { estado = esc(info.erro || 'já estava compacto'); }
  else                                   { estado = `Falhou — ${esc(info.erro || 'erro')}`; cls = 'error'; }

  row.innerHTML = `
    <div class="subs-item-main">
      <div class="subs-item-title">${esc(info.name)}</div>
      <div class="subs-item-sub">${esc(formatBytes(info.size || 0))}</div>
      <div class="subs-item-status ${cls}">${estado}</div>
      ${barra}
    </div>
    <div class="subs-item-actions">
      ${info.fase === 'pronto' && info.file ? `
      <button type="button" class="btn btn-primary" onclick="dlMediaFile('${jsAttr(info.file)}')">
        Baixar comprimido
      </button>` : ''}
    </div>`;
}

function _acompanharCompressao(taskId) {
  const meta = _compressJobs.get(taskId);
  if (!meta) return;
  const timer = setInterval(async () => {
    try {
      const r = await fetch(`/api/progress/${encodeURIComponent(taskId)}`);
      if (!r.ok) {                     // task sumiu (restart do servidor)
        clearInterval(timer);
        _renderCompressRow(meta.linhaId, { ...meta, fase: 'erro',
                                           erro: 'o servidor reiniciou durante a compressão' });
        return;
      }
      const t = await r.json();
      if (t.status === 'done' && t.skipped) {
        // Não é falha: o arquivo já estava compacto e foi mantido como estava.
        clearInterval(timer);
        _renderCompressRow(meta.linhaId, { ...meta, fase: 'pulado',
                                           erro: t.message || 'já estava compacto' });
        _compressJobs.delete(taskId);
      } else if (t.status === 'done') {
        clearInterval(timer);
        const resumo = t.saved_pct != null
          ? `${formatBytes(t.old_bytes)} → ${formatBytes(t.new_bytes)} (${t.saved_pct}% menor)`
          : 'compressão concluída';
        _renderCompressRow(meta.linhaId, { ...meta, fase: 'pronto',
                                           resumo, file: t.filename || meta.file });
        showToast(`"${meta.name}" comprimido.`, 'success');
        _compressJobs.delete(taskId);
        if (typeof loadMedia === 'function') loadMedia();
      } else if (t.status === 'error') {
        clearInterval(timer);
        // "já está compacto" não é falha — é a proteção contra piorar o arquivo.
        const jaCompacto = /compact|menor que o original/i.test(t.error || '');
        _renderCompressRow(meta.linhaId, {
          ...meta, fase: jaCompacto ? 'pulado' : 'erro',
          erro: t.error || 'erro na compressão' });
        _compressJobs.delete(taskId);
      } else if (t.status === 'cancelled') {
        clearInterval(timer);
        _renderCompressRow(meta.linhaId, { ...meta, fase: 'erro', erro: 'cancelado' });
        _compressJobs.delete(taskId);
      } else {
        _renderCompressRow(meta.linhaId, { ...meta, fase: 'comprimindo',
                                           pct: t.progress || 0 });
      }
    } catch { /* falha de rede pontual — a próxima volta tenta de novo */ }
  }, 1200);
}

// ═══════════════════════════════════════════════════════════════
//  ARMAZENAMENTO — o que ocupa disco e como liberar
// ═══════════════════════════════════════════════════════════════
let _storageAberta = null;   // categoria expandida no momento

function _storageMsg(t, k) {
  const el = document.getElementById('storage-msg');
  if (!el) return;
  el.textContent = t || '';
  el.className = 'pub-msg' + (t ? ' is-' + k : '');
}

async function loadStorage() {
  try {
    const r = await fetch('/api/storage');
    if (!r.ok) { _storageMsg('Não foi possível ler o armazenamento.', 'error'); return; }
    const d = await r.json();
    _renderStorageResumo(d);
    _renderStorageCats(d.categorias || []);
    _renderStorageSobras(d.sobras || []);
  } catch {
    _storageMsg('Erro de rede.', 'error');
  }
}

function _renderStorageResumo(d) {
  const box = document.getElementById('storage-summary');
  if (!box) return;
  const usado = d.total_bytes || 0, livre = d.livre_bytes || 0;
  const totalDisco = usado + livre;
  const pct = totalDisco ? Math.round((usado / totalDisco) * 100) : 0;
  // Mesmos cartões de estatística do topo do app — o resumo daqui não tem
  // motivo para parecer outra coisa.
  box.innerHTML = `
    <div class="stat-card">
      <div class="stat-icon stat-icon-blue" aria-hidden="true">
        <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>
      </div>
      <div class="stat-body">
        <div class="stat-value">${esc(formatBytes(usado))}</div>
        <div class="stat-label">GUARDADOS PELO SISTEMA</div>
      </div>
    </div>
    <div class="stat-card">
      <div class="stat-icon stat-icon-green" aria-hidden="true">
        <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
      </div>
      <div class="stat-body">
        <div class="stat-value">${esc(formatBytes(livre))}</div>
        <div class="stat-label">LIVRES NO DISCO</div>
        <div class="stat-sub">${pct}% do disco em uso por este app</div>
      </div>
    </div>`;
}

function _renderStorageCats(cats) {
  const box = document.getElementById('storage-cats');
  if (!box) return;
  const maior = Math.max(1, ...cats.map(c => c.bytes || 0));
  // Mesma tabela das outras telas (.files-table): mesmo cabeçalho, mesmo
  // padding, e o mesmo comportamento de virar card no celular.
  box.innerHTML = `
    <table class="files-table" aria-label="Espaço usado por tipo de dado">
      <thead>
        <tr>
          <th class="col-name" scope="col">Tipo de dado</th>
          <th class="col-dur" scope="col">Tamanho</th>
          <th class="col-actions" scope="col"><span class="sr-only">Ações</span></th>
        </tr>
      </thead>
      <tbody>
        ${cats.map(c => `
        <tr id="stcat-${esc(c.id)}">
          <td class="col-name" data-label="Tipo">
            <div class="file-name-row">
              <div class="file-name">${esc(c.titulo)}</div>
              ${c.regeneravel ? '<span class="ftag">recriado sozinho</span>' : ''}
            </div>
            <div class="storage-desc">${esc(c.descricao)}</div>
            <div class="storage-bar" aria-hidden="true">
              <div class="storage-bar-fill" style="width:${Math.round((c.bytes / maior) * 100)}%"></div>
            </div>
          </td>
          <td class="col-dur" data-label="Tamanho">
            <div class="file-dur storage-size">${esc(formatBytes(c.bytes || 0))}</div>
            <div class="storage-count">${c.itens} ${c.itens === 1 ? 'item' : 'itens'}</div>
          </td>
          <td class="col-actions" data-label="Ações">
            <div class="storage-acts">
              <button type="button" class="btn" onclick="toggleStorageCat('${jsAttr(c.id)}')"
                      ${c.itens ? '' : 'disabled'}>Ver itens</button>
              ${c.regeneravel && c.itens ? `
              <button type="button" class="btn" onclick="limparCategoria('${jsAttr(c.id)}', '${jsAttr(c.titulo)}')">Limpar</button>` : ''}
            </div>
          </td>
        </tr>
        <tr class="storage-body-row" id="strow-${esc(c.id)}" style="display:none">
          <td colspan="3"><div class="storage-cat-body" id="stbody-${esc(c.id)}"></div></td>
        </tr>`).join('')}
      </tbody>
    </table>`;
}

async function toggleStorageCat(catId) {
  const body = document.getElementById('stbody-' + catId);
  const linha = document.getElementById('strow-' + catId);
  if (!body || !linha) return;
  if (_storageAberta === catId) {          // clicou de novo: fecha
    linha.style.display = 'none';
    _storageAberta = null;
    return;
  }
  document.querySelectorAll('.storage-body-row').forEach(l => l.style.display = 'none');
  _storageAberta = catId;
  linha.style.display = '';
  body.innerHTML = '<div class="storage-skeleton">Carregando itens…</div>';
  try {
    const r = await fetch(`/api/storage/${encodeURIComponent(catId)}`);
    if (!r.ok) { body.innerHTML = '<div class="storage-skeleton">Não foi possível listar.</div>'; return; }
    const d = await r.json();
    if (!d.itens.length) { body.innerHTML = '<div class="storage-skeleton">Nada guardado aqui.</div>'; return; }
    body.innerHTML = `
      <div class="storage-items" data-shift-range>
        ${d.itens.map(i => `
        <div class="storage-item${i.em_uso ? ' is-busy' : ''}">
          <label class="storage-item-pick">
            <input type="checkbox" class="checkbox" value="${jsAttr(i.id)}"
                   data-cat="${jsAttr(catId)}" ${i.em_uso ? 'disabled' : ''} />
            <span class="storage-item-name">${esc(i.nome)}${i.detalhe ? ` <span class="storage-item-det">${esc(i.detalhe)}</span>` : ''}</span>
          </label>
          <span class="storage-item-size">${esc(formatBytes(i.bytes))}</span>
          ${i.em_uso ? '<span class="tag-soft">em uso agora</span>' : ''}
          <button type="button" class="storage-eye" title="Ver o conteúdo antes de apagar"
                  aria-label="Pré-visualizar ${esc(i.nome)}"
                  onclick="previewStorageItem('${jsAttr(catId)}', '${jsAttr(i.id)}')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
          </button>
        </div>`).join('')}
      </div>
      ${d.truncado ? `<p class="storage-sec-hint">Mostrando os ${d.itens.length} maiores de ${d.total}.</p>` : ''}
      <p class="storage-sec-hint">Dica: marque um item e use <b>Shift</b>+clique em outro para marcar tudo entre os dois.</p>
      <div class="storage-item-actions">
        <button type="button" class="btn" onclick="storageMarcarTodos('${jsAttr(catId)}', true)">Selecionar todos</button>
        <button type="button" class="btn" onclick="storageMarcarTodos('${jsAttr(catId)}', false)">Limpar seleção</button>
        <button type="button" class="btn btn-danger" onclick="apagarSelecionados('${jsAttr(catId)}', '${jsAttr(d.titulo)}', ${d.regeneravel})">
          Apagar selecionados
        </button>
      </div>`;
  } catch {
    body.innerHTML = '<div class="storage-skeleton">Erro de rede.</div>';
  }
}

function storageMarcarTodos(catId, marcar) {
  document.querySelectorAll(`#stbody-${CSS.escape(catId)} input[type=checkbox]:not(:disabled)`)
    .forEach(c => { c.checked = marcar; });
}

async function apagarSelecionados(catId, titulo, regeneravel) {
  const ids = [...document.querySelectorAll(`#stbody-${CSS.escape(catId)} input[type=checkbox]:checked`)]
    .map(c => c.value);
  if (!ids.length) { _storageMsg('Selecione o que você quer apagar.', 'error'); return; }

  const total = [...document.querySelectorAll(`#stbody-${CSS.escape(catId)} input[type=checkbox]:checked`)]
    .map(c => c.closest('.storage-item')?.querySelector('.storage-item-size')?.textContent || '')
    .filter(Boolean);

  const ok = await showConfirm({
    title: `Apagar ${ids.length} ${ids.length === 1 ? 'item' : 'itens'} de ${titulo}?`,
    message: regeneravel
      ? 'Estes arquivos são recriados pelo sistema quando precisar — pode apagar sem receio.'
      : 'Isto remove os arquivos do disco e não tem como desfazer. '
        + (catId === 'uploads'
            ? 'As transcrições continuam salvas; só o áudio/vídeo original é removido.'
            : ''),
    confirmText: `Apagar ${ids.length}`,
    danger: !regeneravel,
  });
  if (!ok) return;

  try {
    const fd = new FormData();
    fd.append('ids', ids.join('\n'));
    const r = await fetch(`/api/storage/${encodeURIComponent(catId)}/delete`, { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { _storageMsg(d.detail || 'Não foi possível apagar.', 'error'); return; }
    _storageMsg(`${d.apagados} ${d.apagados === 1 ? 'item apagado' : 'itens apagados'} — `
              + `${formatBytes(d.liberados_bytes || 0)} liberados.`, 'ok');
    if (d.em_uso && d.em_uso.length) {
      showToast(`${d.em_uso.length} arquivo(s) não foram apagados porque estão em uso agora.`, '');
    }
    _storageAberta = null;
    await loadStorage();
  } catch {
    _storageMsg('Erro de rede ao apagar.', 'error');
  }
}

async function limparCategoria(catId, titulo) {
  const ok = await showConfirm({
    title: `Limpar ${titulo}?`,
    message: 'Estes arquivos são recriados pelo sistema quando precisar. '
           + 'Nada do seu acervo é perdido.',
    confirmText: 'Limpar',
  });
  if (!ok) return;
  try {
    const r = await fetch(`/api/storage/${encodeURIComponent(catId)}/clear`, { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { _storageMsg(d.detail || 'Não foi possível limpar.', 'error'); return; }
    _storageMsg(`${formatBytes(d.liberados_bytes || 0)} liberados.`, 'ok');
    await loadStorage();
  } catch {
    _storageMsg('Erro de rede.', 'error');
  }
}

function _renderStorageSobras(sobras) {
  const wrap = document.getElementById('storage-sobras-wrap');
  const box = document.getElementById('storage-sobras');
  if (!wrap || !box) return;
  if (!sobras.length) { wrap.style.display = 'none'; return; }
  wrap.style.display = '';
  box.innerHTML = `
    <div class="storage-items" data-shift-range>
      ${sobras.map(s => `
      <label class="storage-item">
        <input type="checkbox" class="checkbox" value="${jsAttr(s.id)}" data-cat="sobras" />
        <span class="storage-item-name">${esc(s.nome)}
          <span class="storage-item-det">${esc(s.motivo)}</span></span>
        <span class="storage-item-size">${esc(formatBytes(s.bytes))}</span>
      </label>`).join('')}
    </div>
    <div class="storage-item-actions">
      <button type="button" class="btn btn-danger" onclick="apagarSobras()">Apagar selecionados</button>
    </div>`;
}

async function apagarSobras() {
  const ids = [...document.querySelectorAll('#storage-sobras input[type=checkbox]:checked')].map(c => c.value);
  if (!ids.length) { _storageMsg('Selecione o que você quer apagar.', 'error'); return; }
  const ok = await showConfirm({
    title: `Apagar ${ids.length} ${ids.length === 1 ? 'arquivo' : 'arquivos'}?`,
    message: 'Confira os nomes antes: são arquivos soltos na pasta de dados. '
           + 'Não tem como desfazer.',
    confirmText: 'Apagar',
    danger: true,
  });
  if (!ok) return;
  try {
    const fd = new FormData();
    fd.append('ids', ids.join('\n'));
    const r = await fetch('/api/storage/sobras/delete', { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { _storageMsg(d.detail || 'Não foi possível apagar.', 'error'); return; }
    _storageMsg(`${d.apagados} apagado(s) — ${formatBytes(d.liberados_bytes || 0)} liberados.`, 'ok');
    await loadStorage();
  } catch {
    _storageMsg('Erro de rede.', 'error');
  }
}

// ── Prévia do conteúdo antes de apagar ─────────────────────────
// Os nomes em disco são gerados ("0032380b_DR4xe-djYWF") e não dizem nada
// sobre o conteúdo. Sem conferir antes, apagar vira aposta.
async function previewStorageItem(catId, itemId) {
  const corpo = `<div class="storage-skeleton">Abrindo…</div>`;
  const el = document.getElementById('storage-preview-body');
  const ov = document.getElementById('storage-preview-overlay');
  if (!el || !ov) {
    // Acontecia com a página em cache: o JS novo procurava um elemento que a
    // versão antiga do HTML não tinha, e o clique não fazia nada. Falhar
    // calado é pior que falhar — pelo menos diga o que fazer.
    showToast('Recarregue a página (Cmd+Shift+R) para ativar a pré-visualização.', 'error');
    return;
  }
  el.innerHTML = corpo;
  document.getElementById('storage-preview-title').textContent = 'Pré-visualização';
  ov.classList.add('open');
  attachFocusTrap('storage-preview-overlay');

  try {
    const r = await fetch(`/api/storage/${encodeURIComponent(catId)}/preview/${encodeURIComponent(itemId)}`);
    if (!r.ok) { el.innerHTML = '<div class="storage-skeleton">Não foi possível abrir este item.</div>'; return; }
    const p = await r.json();
    document.getElementById('storage-preview-title').textContent = p.nome || 'Pré-visualização';

    const meta = `
      <div class="prev-meta">
        ${(p.detalhes || []).map(d => `
          <div><span class="prev-meta-lbl">${esc(d.rotulo)}</span>
               <span class="prev-meta-val">${esc(d.valor)}</span></div>`).join('')}
        <div><span class="prev-meta-lbl">Tamanho</span>
             <span class="prev-meta-val">${esc(formatBytes(p.bytes || 0))}</span></div>
      </div>`;

    let conteudo = '';
    if (p.tipo === 'texto') {
      conteudo = `<div class="prev-texto">${esc(p.texto || '')}</div>`;
    } else if (p.tipo === 'lista') {
      conteudo = `
        <div class="prev-lista">
          ${(p.itens || []).map(i => `
            <div class="prev-post">
              ${i.thumb ? `<img class="prev-post-thumb" loading="lazy" alt=""
                    src="/api/social/thumb?url=${encodeURIComponent(i.thumb)}"
                    onerror="this.style.visibility='hidden'">` : '<div class="prev-post-thumb"></div>'}
              <div class="prev-post-txt">
                <div class="prev-post-title">${esc(i.titulo)}</div>
                ${i.sub ? `<div class="prev-post-sub">${esc(i.sub)}</div>` : ''}
              </div>
            </div>`).join('')}
        </div>
        ${p.restantes ? `<p class="storage-sec-hint">e mais ${p.restantes} post(s) nesta coleta.</p>` : ''}`;
    } else if (p.tipo === 'video' || p.tipo === 'audio') {
      const grande = (p.bytes || 0) > 400 * 1024 * 1024;   // ~400 MB
      // O player é montado por _prevCarregarMidia a partir de data-attributes.
      // Antes o HTML do <video> era serializado para dentro de um onclick, o
      // que produzia atributo malformado assim que o conteúdo tinha aspas.
      conteudo = grande
        ? `<div class="prev-pesado" id="prev-pesado">
             <p>Este arquivo tem ${esc(formatBytes(p.bytes))}. Carregar aqui pode demorar.</p>
             <button type="button" class="btn" id="prev-play"
                     data-tipo="${esc(p.tipo)}" data-src="${esc(p.url)}">
               Reproduzir mesmo assim
             </button>
             ${p.url_download ? `<a class="btn" href="${esc(p.url_download)}">Baixar para o computador</a>` : ''}
           </div>`
        : `<div id="prev-player" data-tipo="${esc(p.tipo)}" data-src="${esc(p.url)}"></div>`;
    } else if (p.tipo === 'imagem') {
      conteudo = `<img class="prev-media" alt="Miniatura guardada em cache" src="${esc(p.url)}">`;
    } else {
      conteudo = `<div class="storage-skeleton">Este tipo de arquivo não tem prévia — confira o nome e o tamanho acima.</div>`;
    }

    el.innerHTML = meta + conteudo + `
      <div class="prev-acoes">
        <button type="button" class="btn" onclick="fecharPreviewStorage()">Fechar</button>
        <button type="button" class="btn btn-danger"
                onclick="apagarDaPrevia('${jsAttr(catId)}', '${jsAttr(itemId)}', '${jsAttr(p.nome || itemId)}')">
          Apagar este item
        </button>
      </div>`;

    // Mídia é montada por DOM depois do innerHTML: o <video> nunca entra como
    // string, então nome de arquivo com aspas ou acento não quebra o atributo.
    const slot = document.getElementById('prev-player');
    if (slot) slot.replaceWith(_prevMontarPlayer(slot.dataset.tipo, slot.dataset.src));
    const play = document.getElementById('prev-play');
    if (play) play.addEventListener('click', () => _prevCarregarMidia(play));
  } catch {
    el.innerHTML = '<div class="storage-skeleton">Erro de rede.</div>';
  }
}

function fecharPreviewStorage() {
  const ov = document.getElementById('storage-preview-overlay');
  if (!ov) return;
  ov.classList.remove('open');
  detachFocusTrap('storage-preview-overlay');
  // Para o vídeo/áudio, senão continua tocando com o modal fechado.
  document.querySelectorAll('#storage-preview-body video, #storage-preview-body audio')
    .forEach(m => { try { m.pause(); } catch {} });
}

// Apagar direto da prévia: é o momento em que a pessoa tem certeza.
async function apagarDaPrevia(catId, itemId, nome) {
  const ok = await showConfirm({
    title: `Apagar "${nome}"?`,
    message: 'Isto remove o arquivo do disco e não tem como desfazer.'
           + (catId === 'uploads' ? ' A transcrição continua salva.' : ''),
    confirmText: 'Apagar',
    danger: true,
  });
  if (!ok) return;
  try {
    const fd = new FormData();
    fd.append('ids', itemId);
    const r = await fetch(`/api/storage/${encodeURIComponent(catId)}/delete`, { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível apagar.', 'error'); return; }
    if (d.em_uso && d.em_uso.length) {
      showToast('Este arquivo está em uso agora e não foi apagado.', 'error');
    } else {
      showToast(`Apagado — ${formatBytes(d.liberados_bytes || 0)} liberados.`, 'success');
    }
    fecharPreviewStorage();
    _storageAberta = null;
    await loadStorage();
  } catch {
    showToast('Erro de rede ao apagar.', 'error');
  }
}

// O navegador só toca o que sabe decodificar. Um .mov de gravação bruta
// costuma ser ProRes ou HEVC — formatos que o Chrome não abre e que travam a
// aba enquanto ele tenta. Perguntar antes evita o travamento inteiro.
const _MIME_PREV = {
  mp4: 'video/mp4', m4v: 'video/mp4', webm: 'video/webm', mov: 'video/quicktime',
  mkv: 'video/x-matroska', avi: 'video/x-msvideo',
  mp3: 'audio/mpeg', m4a: 'audio/mp4', aac: 'audio/aac', wav: 'audio/wav',
  ogg: 'audio/ogg', opus: 'audio/ogg', flac: 'audio/flac',
};

function _navegadorTocaEsse(tipo, src) {
  const ext = (src.split('.').pop() || '').toLowerCase().split('?')[0];
  const mime = _MIME_PREV[ext];
  if (!mime) return false;
  const teste = document.createElement(tipo === 'video' ? 'video' : 'audio');
  // '' = não suporta; 'maybe'/'probably' = vale tentar
  return teste.canPlayType(mime) !== '';
}

// Cria o elemento de mídia por DOM (nunca por string em atributo).
function _prevMontarPlayer(tipo, src) {
  if (!_navegadorTocaEsse(tipo, src)) {
    const aviso = document.createElement('div');
    aviso.className = 'prev-pesado';
    aviso.innerHTML = `<p>Este formato não é reproduzido pelo navegador
      (arquivos de gravação em ProRes, HEVC ou MKV, por exemplo).
      Baixe para assistir no seu player.</p>`;
    return aviso;
  }
  const el = document.createElement(tipo === 'video' ? 'video' : 'audio');
  el.className = tipo === 'video' ? 'prev-media' : 'prev-audio';
  el.controls = true;
  el.preload = 'metadata';       // só o cabeçalho do arquivo
  if (tipo === 'video') el.playsInline = true;
  el.addEventListener('error', () => _prevMediaErro(el), { once: true });
  // Se o cabeçalho não chegar, o player fica parado sem dizer nada. O aviso
  // aparece em vez de deixar a impressão de tela travada.
  const guarda = setTimeout(() => {
    if (el.readyState === 0) _prevMediaErro(el);
  }, 12000);
  el.addEventListener('loadedmetadata', () => clearTimeout(guarda), { once: true });
  el.src = src;
  return el;
}

// Troca o aviso de "arquivo grande" pelo player, sob clique deliberado.
function _prevCarregarMidia(btn) {
  const box = document.getElementById('prev-pesado');
  if (!box) return;
  box.replaceWith(_prevMontarPlayer(btn.dataset.tipo, btn.dataset.src));
}

// Sem isto o <video> falhava calado e a prévia parecia travada.
function _prevMediaErro(el) {
  const aviso = document.createElement('div');
  aviso.className = 'storage-skeleton';
  aviso.textContent = 'Não foi possível reproduzir este arquivo aqui — '
                    + 'o formato pode não ser suportado pelo navegador. '
                    + 'Use "Baixar para o computador".';
  el.replaceWith(aviso);
}

// ── Biblioteca: transcrever e organizar o que já está no disco ──
// O arquivo já foi baixado; só falta passar pelo Whisper. Antes disso não
// havia caminho: o jeito era baixar de novo pela aba de Transcrições.
async function transcribeSelectedMedia() {
  const ids = _selectedVisibleMediaIds();
  if (!ids.length) return;

  const itens = ids.map(id => _mediaFiles.find(m => m.id === id)).filter(Boolean);
  // Imagem não tem áudio, e o que não está no disco não tem o que transcrever.
  const alvos   = itens.filter(m => m.on_disk && (m.type === 'video' || m.type === 'audio'));
  const fora    = itens.length - alvos.length;
  const jaFeito = alvos.filter(m => m.is_transcribed && m.status === 'done').length;

  if (!alvos.length) {
    showToast('Selecione áudio ou vídeo que ainda esteja no disco.', 'error');
    return;
  }

  const escolha = await showChoice({
    title: `Transcrever ${alvos.length} ${alvos.length === 1 ? 'arquivo' : 'arquivos'}`,
    message: 'O arquivo já está aqui — nada será baixado de novo.'
      + (jaFeito ? ` ${jaFeito} já tem transcrição e será refeita.` : '')
      + (fora ? ` ${fora} da seleção não é áudio/vídeo e fica de fora.` : '')
      + ' Escolha o modelo:',
    iconKind: 'info',
    choices: [
      { value: 'turbo', label: 'Turbo', description: 'Rápido — recomendado',
        icon: `<polyline points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>` },
      { value: 'medium', label: 'Medium', description: 'Meio-termo entre velocidade e precisão',
        icon: `<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>` },
      { value: 'large-v3', label: 'Large-v3', description: 'Máxima precisão, bem mais lento',
        icon: `<polygon points="12 2 15 9 22 9 16 13 18 21 12 17 6 21 8 13 2 9 9 9 12 2"/>` },
    ],
  });
  if (!escolha) return;

  try {
    const fd = new FormData();
    fd.append('files', alvos.map(m => m.file).join('\n'));
    fd.append('model', escolha);
    fd.append('language', 'pt');
    const r = await fetch('/api/transcribe-existing', { method: 'POST', body: fd });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não foi possível transcrever.', 'error'); return; }

    showToast(`${d.count} ${d.count === 1 ? 'arquivo enviado' : 'arquivos enviados'} para transcrição.`, 'success');
    if (d.ignorados?.length) {
      showToast(`${d.ignorados.length} ignorado(s): ${d.ignorados[0].motivo}.`, '');
    }
    _mediaSelected.clear();
    await loadMedia();
    // O progresso vive na aba de Transcrições — leva o usuário para onde a
    // coisa acontece, em vez de deixá-lo olhando uma lista que não muda.
    switchMainTab('transcriptions');
    await loadHistory();
    (d.iniciados || []).forEach(i => pollProgressForRow(i.task_id, i.file));
  } catch {
    showToast('Erro de rede ao enviar para transcrição.', 'error');
  }
}

// Mover mídia para pasta: reusa o mesmo seletor da aba de Transcrições.
function moveSelectedMediaToFolder() {
  const ids = _selectedVisibleMediaIds();
  if (!ids.length) return;
  openFolderPicker(ids, 'media');
}

// Versões de um item só, para o menu da linha — reusam o caminho em lote.
async function transcribeOneMedia(id) {
  closeAllDDs();
  const antes = new Set(_mediaSelected);
  _mediaSelected.clear(); _mediaSelected.add(id);
  try { await transcribeSelectedMedia(); }
  finally { _mediaSelected.clear(); antes.forEach(x => _mediaSelected.add(x)); }
}

function moveOneMediaToFolder(id) {
  closeAllDDs();
  openFolderPicker([id], 'media');
}

// ═══════════════════════════════════════════════════════════════
//  BOOT — por último, depois de todas as declarações de topo (common.js já
//  foi carregado antes deste arquivo).
// ═══════════════════════════════════════════════════════════════
init();
enhanceSelects();
