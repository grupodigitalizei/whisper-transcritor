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

// Abre a página: await loadStorage()
PAGE_INIT = async () => {
  await loadStorage();
};
