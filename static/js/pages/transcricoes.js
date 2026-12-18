// ═══════════════════════════════════════════════════════════════
//  STATE
// ═══════════════════════════════════════════════════════════════
let selected = new Set();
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

  const { inProgress, queued, count, queuedUnknown, totalSecs } = _queueTotals();

  // Stat card "Na fila" no topo (comum a todas as telas)
  _renderQueueStat();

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
    // O auto-sync pode ter trocado `files` por uma lista nova enquanto o diálogo
    // estava aberto: `f` seria um objeto órfão e o nome novo sumiria da tela.
    // Por isso o item é buscado de novo, depois do prompt e do fetch.
    const atual = files.find(x => x.id === id);
    if (atual) atual.name = clean;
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
  ord: 'date', dir: 'desc',
};
const _VIEW_URL_MAP = {
  q:      ['search',         v => v],
  status: ['statusFilter',   v => v],
  orig:   ['originalFilter', v => v],
  pasta:  ['folderFilter',   v => v],
  ord:    ['sortKey',        v => v],
  dir:    ['sortDir',        v => v],
};

let _urlSyncTimer = null;

// ?abrir=<arquivo>: lido já na carga do script, ANTES do primeiro renderFiles,
// porque _syncViewToUrl recria a query só com os filtros e apagaria o parâmetro.
const _ABRIR_ARQUIVO = new URLSearchParams(location.search).get('abrir');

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
    // Chips e selects de status/original também (senão "Todos" fica marcado
    // enquanto a lista já está filtrada).
    document.querySelectorAll('.chip[data-status]').forEach(el => {
      el.setAttribute('aria-pressed', el.dataset.status === _view.statusFilter);
    });
    document.querySelectorAll('.chip[data-original]').forEach(el => {
      el.setAttribute('aria-pressed', el.dataset.original === _view.originalFilter);
    });
    const selS = document.getElementById('status-filter-select');
    if (selS) selS.value = _view.statusFilter;
    const selO = document.getElementById('original-filter-select');
    if (selO) selO.value = _view.originalFilter;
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
    f.edicao ? (f.edicao.encerrada ? 'E' : 'A') : '', f.edicao_estado || '',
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
            ? `<button type="button" class="ftag ftag-orig-ok ftag-clicavel" title="O arquivo de áudio/vídeo original está no Repositório de Mídia — clique para abri-lo lá" onclick="irParaBiblioteca('${jsAttr(f.file)}')"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>Original na Biblioteca</button>`
            : `<span class="ftag ftag-orig-gone" title="Arquivo original foi apagado — a transcrição continua disponível"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg>Original apagado</span>`}
          ${_seloEdicao(f)}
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
            ${f.status === 'done' && !['preparando', 'pronto'].includes(f.edicao_estado) || (f.edicao && f.edicao.encerrada && f.status === 'done') ? `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="prepararEdicao('${jsAttr(f.file)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><line x1="20" y1="4" x2="8.12" y2="15.88"/><line x1="14.47" y1="14.48" x2="20" y2="20"/><line x1="8.12" y1="8.12" x2="12" y2="12"/></svg>
              Preparar para edição
            </div>` : ''}
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="abrirEditorTexto('${jsAttr(f.file)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><line x1="20" y1="4" x2="8.12" y2="15.88"/><line x1="14.47" y1="14.48" x2="20" y2="20"/><line x1="8.12" y1="8.12" x2="12" y2="12"/></svg>
              Editar o vídeo cortando o texto
            </div>
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="irParaBiblioteca('${jsAttr(f.file)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="7" y="3" width="14" height="14" rx="2"/><path d="M3 7v12a2 2 0 0 0 2 2h12"/></svg>
              Ver no Repositório de Mídia
            </div>` : ''}
            ${(f.extras || []).length ? `<div class="dd-sep"></div>` + f.extras.map(x => `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="verExtra('${jsAttr(f.file)}', '${jsAttr(x.kind)}', '${jsAttr(x.label)}', event)">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${_EXTRA_ICONES[x.label] || _EXTRA_ICONES['Metadados']}</svg>
              Ver ${esc(x.label.toLowerCase())} (baixar dentro)
            </div>`).join('') : ''}
            <div class="dd-sep"></div>` : ''}
            ${f.edicao && !f.edicao.encerrada ? `
            <div class="dd-item" role="menuitem" tabindex="-1" onclick="encerrarEdicao('${jsAttr(f.file)}')">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>
              Encerrar a edição
            </div>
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
  // Só http(s): não depender apenas da validação do servidor para não abrir
  // um "javascript:"/"data:" guardado no histórico.
  if (!url || !/^https?:\/\//i.test(String(url))) return;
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
        description: 'Remove TXT/SRT/JSON/MD do histórico — o arquivo original continua no Repositório de Mídia' },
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

    // Editor nativo (/editor/<arquivo>), na mesma aba: faz parte do Transcritor.
    function abrirEditorTexto(file) {
      closeAllDDs();
      window.location.href = '/editor/' + encodeURIComponent(file);
    }

    // ── Editor de vídeo: selo na lista e ações do menu ──────────────
    const _ICONE_TESOURA = '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><line x1="20" y1="4" x2="8.12" y2="15.88"/><line x1="14.47" y1="14.48" x2="20" y2="20"/><line x1="8.12" y1="8.12" x2="12" y2="12"/></svg>';

    function _seloEdicao(f) {
      if (!f.edicao || f.edicao.encerrada) return '';
      const est = f.edicao_estado;
      if (est === 'pronto' && f.has_original) {
        return `<button type="button" class="ftag ftag-edicao-ok ftag-clicavel" title="As palavras já têm o tempo exato — clique para abrir no editor" onclick="abrirEditorTexto('${jsAttr(f.file)}')">${_ICONE_TESOURA}Pronto para editar</button>`;
      }
      if (est === 'preparando') {
        return `<span class="ftag ftag-edicao" title="Acertando o tempo de cada palavra">${_ICONE_TESOURA}Preparando a edição…</span>`;
      }
      if (est === 'erro') {
        return `<button type="button" class="ftag ftag-edicao-erro ftag-clicavel" title="Não deu para preparar — clique para tentar de novo" onclick="prepararEdicao('${jsAttr(f.file)}')">${_ICONE_TESOURA}Erro ao preparar · tentar de novo</button>`;
      }
      if (!f.has_original) return '';
      if (f.status === 'done') {
        return `<button type="button" class="ftag ftag-edicao ftag-clicavel" title="Ainda não foi preparado — clique para preparar agora" onclick="prepararEdicao('${jsAttr(f.file)}')">${_ICONE_TESOURA}Preparar a edição</button>`;
      }
      return `<span class="ftag ftag-edicao" title="Vai ser preparado para edição quando a transcrição terminar">${_ICONE_TESOURA}Para editar</span>`;
    }

    async function prepararEdicao(file) {
      closeAllDDs();
      try {
        const r = await fetch('/api/edicao/' + encodeURIComponent(file) + '/preparar', { method: 'POST' });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) { showToast(d.detail || 'Não deu para preparar para edição.', 'error'); return; }
        showToast('Preparando para edição. Leva uns 3 segundos por minuto de áudio.', 'success');
        await loadHistory();
      } catch {
        showToast('Erro de rede ao preparar para edição.', 'error');
      }
    }

    async function encerrarEdicao(file) {
      closeAllDDs();
      const ok = await showConfirm({
        title: 'Encerrar a edição?',
        message: 'O original volta a poder ser apagado pela limpeza de arquivos antigos. '
          + 'As palavras preparadas continuam salvas, e dá para preparar de novo depois.',
        confirmText: 'Encerrar',
      });
      if (!ok) return;
      try {
        const r = await fetch('/api/edicao/' + encodeURIComponent(file) + '/encerrar', { method: 'POST' });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) { showToast(d.detail || 'Não deu para encerrar a edição.', 'error'); return; }
        showToast('Edição encerrada.', 'success');
        await loadHistory();
      } catch {
        showToast('Erro de rede ao encerrar a edição.', 'error');
      }
    }

    // Transcrições -> Biblioteca: a Biblioteca é outra página; ela mesma abre o
    // grupo, rola e destaca a linha ao ler ?item= (PAGE_INIT de biblioteca.js).
    function irParaBiblioteca(file) {
      closeAllDDs();
      location.href = '/biblioteca?item=' + encodeURIComponent(file);
    }



// ═══════════════════════════════════════════════════════════════
//  BOOT — feito por bootCommon() (common.js) em DOMContentLoaded, depois que
//  este arquivo já declarou tudo. Serve /transcricoes e /publicas (mesma tela;
//  a visibilidade é a rota, não um filtro na URL).
// ═══════════════════════════════════════════════════════════════
PAGE_INIT = async () => {
  // Admin em /publicas vê só o que publicou. A equipe continua forçada em 'all'
  // por loadSession (o servidor já manda só o acervo público para ela).
  if (PAGE_ID === 'publicas' && _me.is_admin) {
    _view.visibility = 'public';
    _syncPublicBanner('admin-public');
  }
  renderFiles();
  syncBulkBar();
  _renderStatusFilterCounts();
  renderFolderTree();
  loadStats();
  // ?abrir=<arquivo> (vindo de "ver transcrição" na Biblioteca): abre o viewer.
  if (_ABRIR_ARQUIVO) {
    if (!files.length) await loadHistory();
    const alvo = files.find(x => x.file === _ABRIR_ARQUIVO);
    if (alvo) viewFile(alvo.id);
    else showToast('Transcrição não encontrada.', 'error');
  }
};
