// ═══════════════════════════════════════════════════════════════
//  ENVIAR — links e arquivos de qualquer lugar, com opção de alimentar
//  a base de conhecimento da pasta escolhida (só admin)
// ═══════════════════════════════════════════════════════════════
let _enviarKb = [];              // [{folder, ativo, fontes, pendentes, ultima_atualizacao, kb_path}]
let _enviarEnviando = false;
let _enviarTimer = null;
let _enviarKbTick = 0;
const _ENVIAR_24H_MS = 24 * 60 * 60 * 1000;

// ── pastas ─────────────────────────────────────────────────────
// Mesma lista que o modal usa (_folders, carregada pelo bootCommon).
function _enviarPopularPastas(preferida) {
  const sel = document.getElementById('enviar-folder');
  if (!sel) return;
  const prev = preferida !== undefined ? preferida : sel.value;
  const paths = (_folders || []).map(f => f.path).sort();
  sel.innerHTML = '<option value="">Sem pasta (raiz)</option>'
    + paths.map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join('')
    + '<option value="__new__">Nova pasta…</option>';
  sel.value = (prev === '__new__' || paths.includes(prev)) ? prev : '';
  enviarPastaMudou();
}

// Pasta que cobre `folder` na base: ela mesma ou uma ancestral ativa.
function _enviarPastaCobertora(folder) {
  if (!folder) return '';
  const ativas = _enviarKb.map(k => k.folder);
  return ativas.find(a => folder === a || folder.startsWith(a + '/')) || '';
}

function enviarPastaMudou() {
  const sel = document.getElementById('enviar-folder');
  const wrap = document.getElementById('enviar-new-wrap');
  if (!sel || !wrap) return;
  const criando = sel.value === '__new__';
  wrap.style.display = criando ? '' : 'none';
  if (criando) {
    enviarValidarNovaPasta();
    document.getElementById('enviar-new-folder')?.focus();
  }
  _enviarSincronizarCheck(true);
}

function enviarValidarNovaPasta() {
  const inp = document.getElementById('enviar-new-folder');
  const hint = document.getElementById('enviar-new-hint');
  if (!inp || !hint) return;
  if (!inp.value.trim()) {
    hint.textContent = 'Use / para criar subpastas. A pasta é criada ao enviar.';
    hint.style.color = '';
    _enviarSincronizarCheck();
    return;
  }
  const r = _canonicalNewFolder(inp.value);
  if (r.ok) {
    const existe = (_folders || []).some(f => f.path === r.path);
    hint.textContent = existe ? `A pasta "${r.path}" já existe — os itens serão salvos nela.`
                              : `Será criada a pasta "${r.path}".`;
    hint.style.color = '';
  } else {
    hint.textContent = r.error;
    hint.style.color = 'var(--red-600, #dc2626)';
  }
  _enviarSincronizarCheck();
}

// Pasta escolhida agora ('' = raiz). ok=false quando o nome novo é inválido.
function _enviarPastaEscolhida() {
  const v = document.getElementById('enviar-folder')?.value || '';
  if (v !== '__new__') return { ok: true, folder: v, error: '' };
  const raw = document.getElementById('enviar-new-folder')?.value || '';
  if (!raw.trim()) return { ok: false, folder: '', error: 'Digite o nome da nova pasta.' };
  const r = _canonicalNewFolder(raw);
  if (!r.ok) return { ok: false, folder: '', error: r.error || 'Nome de pasta inválido.' };
  return { ok: true, folder: r.path, error: '' };
}

// Marca sozinho quando a pasta já alimenta a base (ou uma ancestral dela).
// `marcar`: só quando a pasta muda (ou na carga inicial) — nunca durante a digitação
// nem na atualização periódica, para não desfazer a escolha da pessoa.
function _enviarSincronizarCheck(marcar = false) {
  const cb = document.getElementById('enviar-kb');
  if (!cb) return;
  const r = _enviarPastaEscolhida();
  const cobre = r.ok && r.folder ? _enviarPastaCobertora(r.folder) : '';
  if (marcar) cb.checked = !!cobre;
  else if (cobre) cb.checked = true;
  if (!r.folder) cb.checked = false;
  cb.disabled = !r.ok || !r.folder;   // a raiz não vira base
  cb.title = !r.folder ? 'Escolha uma pasta para usar a base de conhecimento.'
           : (cobre && cobre !== r.folder ? `Já coberta pela pasta "${cobre}".` : '');
}

// ── resumo do que foi escolhido ────────────────────────────────
function enviarAtualizarResumo() {
  const urls = _extractUrlsFromText(document.getElementById('enviar-urls')?.value || '');
  const arqs = document.getElementById('enviar-files')?.files?.length || 0;
  const partes = [];
  if (urls.length) partes.push(`${urls.length} link${urls.length > 1 ? 's' : ''}`);
  if (arqs) partes.push(`${arqs} arquivo${arqs > 1 ? 's' : ''}`);
  const el = document.getElementById('enviar-resumo');
  if (el) el.textContent = partes.length ? `Pronto para enviar: ${partes.join(' e ')}.` : '';
}

// ── envio ──────────────────────────────────────────────────────
async function _enviarLinks(urls, model, language, folder) {
  _uploadStart();
  try {
    const fd = new FormData();
    fd.append('urls', urls.join('\n'));
    fd.append('model', model);
    fd.append('language', language);
    fd.append('folder', folder);
    const r = await fetch('/api/transcribe-batch', { method: 'POST', body: fd });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(data.detail || 'Erro ao enviar os links.', 'error'); return false; }
    showToast(`${data.submitted}/${data.total} link${data.total > 1 ? 's' : ''} enfileirado${data.total > 1 ? 's' : ''}!`, 'success');
    return true;
  } catch {
    showToast('Erro de rede ao enviar os links.', 'error');
    return false;
  } finally {
    _uploadEnd();
  }
}

async function enviarTudo() {
  if (_enviarEnviando) return;
  const urls = _extractUrlsFromText(document.getElementById('enviar-urls')?.value || '');
  const input = document.getElementById('enviar-files');
  const arquivos = Array.from(input?.files || []);
  if (!urls.length && !arquivos.length) {
    showToast('Cole um link ou escolha um arquivo.', 'error');
    return;
  }
  const pasta = _enviarPastaEscolhida();
  if (!pasta.ok) { showToast(pasta.error, 'error'); return; }
  const usarBase = !!document.getElementById('enviar-kb')?.checked;
  if (usarBase && !pasta.folder) {
    showToast('Escolha uma pasta para usar a base de conhecimento.', 'error');
    return;
  }
  const model = document.getElementById('enviar-model')?.value || 'turbo';
  const language = document.getElementById('enviar-lang')?.value || 'pt';
  const btn = document.getElementById('enviar-btn');

  _enviarEnviando = true;
  if (btn) btn.disabled = true;
  try {
    // Liga a pasta na base antes de enviar: a transcrição que terminar já cai
    // numa pasta ativa e é exportada pelo gancho do servidor.
    if (usarBase && !_enviarPastaCobertora(pasta.folder)) {
      const ok = await _enviarSetKb(pasta.folder, true);
      if (!ok) return;
    }
    let enviou = false;
    if (urls.length) {
      if (await _enviarLinks(urls, model, language, pasta.folder)) {
        enviou = true;
        document.getElementById('enviar-urls').value = '';
      }
    }
    let okArq = 0;
    let parouEm = -1;
    for (let i = 0; i < arquivos.length; i++) {
      if (await sendFile(arquivos[i], model, language, 'transcribe', false, pasta.folder)) okArq++;
      else if (_ultimoEnvioStatus === 429) { parouEm = i; break; }   // teto cheio: para aqui
    }
    if (parouEm >= 0) {
      // No campo ficam SÓ os que faltam: com os já enviados, o próximo clique os duplicava.
      const resto = arquivos.slice(parouEm);
      try {
        const dt = new DataTransfer();
        resto.forEach(f => dt.items.add(f));
        input.files = dt.files;
      } catch { /* navegador sem DataTransfer: o campo fica como estava */ }
      if (okArq) enviou = true;
      enviarAtualizarResumo();
      showToast(`Envio interrompido: o servidor está cheio agora. ${okArq} enviado${okArq === 1 ? '' : 's'}; `
        + `${resto.length} arquivo${resto.length > 1 ? 's continuam' : ' continua'} no campo para enviar depois.`, 'error');
    } else if (arquivos.length) {
      if (okArq) {
        enviou = true;
        showToast(`${okArq}/${arquivos.length} arquivo${arquivos.length > 1 ? 's' : ''} enviado${arquivos.length > 1 ? 's' : ''}!`,
                  okArq === arquivos.length ? 'success' : 'error');
      }
      if (okArq === arquivos.length) input.value = '';
    }
    if (enviou) {
      if (pasta.folder) await loadFolders();
      if (document.getElementById('enviar-folder')?.value === '__new__') {
        document.getElementById('enviar-new-folder').value = '';
        _enviarPopularPastas(pasta.folder);   // a pasta criada vira a selecionada
      }
      await loadHistory();
      enviarAtualizarResumo();
      _enviarRenderRecentes();
      _enviarCarregarKb();
    }
  } finally {
    _enviarEnviando = false;
    if (btn) btn.disabled = false;
  }
}

// ── envios recentes (últimas 24 h) ─────────────────────────────
function _enviarRenderRecentes() {
  const box = document.getElementById('enviar-recentes');
  if (!box) return;
  const agora = Date.now();
  const itens = (files || []).filter(f => {
    if (f.status === 'queued' || f.status === 'processing') return true;
    const t = Math.max(f.queued_at || 0, f.completed_at || 0) * 1000;
    return t > agora - _ENVIAR_24H_MS;
  }).sort((a, b) => Math.max(b.queued_at || 0, b.completed_at || 0)
                  - Math.max(a.queued_at || 0, a.completed_at || 0));
  if (!itens.length) {
    box.innerHTML = '<div class="send-empty">Nada enviado nas últimas 24 horas.</div>';
    return;
  }
  box.innerHTML = itens.slice(0, 30).map(f => `
    <div class="send-item">
      <div class="send-item-top">
        <div class="send-item-name">${esc(f.name)}</div>
        <div>${renderStatus(f.status, f)}</div>
      </div>
      <div class="send-item-meta">${f.folder ? 'Pasta: ' + esc(f.folder) : 'Sem pasta'}${f.date && f.date !== '—' ? ' · ' + esc(f.date) : ''}${f.status === 'error' && f.error ? ' · ' + esc(f.error) : ''}</div>
    </div>`).join('');
}

// ── base de conhecimento ───────────────────────────────────────
async function _enviarSetKb(folder, ativo) {
  try {
    const fd = new FormData();
    fd.append('folder', folder);
    fd.append('ativo', ativo ? 'true' : 'false');
    const r = await fetch('/api/kb/folders', { method: 'POST', body: fd });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(data.detail || 'Não consegui atualizar a base.', 'error'); return false; }
    _enviarKb = Array.isArray(data) ? data : _enviarKb;
    _enviarRenderKb();
    return true;
  } catch {
    showToast('Erro de rede ao atualizar a base.', 'error');
    return false;
  }
}

async function _enviarCarregarKb() {
  try {
    const r = await fetch('/api/kb/folders');
    if (!r.ok) return;
    _enviarKb = await r.json();
    _enviarRenderKb();
    _enviarSincronizarCheck();
  } catch { /* rede oscilou: mantém o que já está na tela */ }
}

function _enviarFmtData(iso) {
  if (!iso) return 'ainda não consolidada';
  const d = new Date(iso);
  return isNaN(d) ? esc(iso) : d.toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
}

function _enviarRenderKb() {
  const box = document.getElementById('enviar-kb-lista');
  if (!box) return;
  if (!_enviarKb.length) {
    box.innerHTML = '<div class="send-empty">Nenhuma pasta na base ainda. Marque “Usar esta pasta na base de conhecimento” ao enviar.</div>';
    return;
  }
  box.innerHTML = _enviarKb.map(k => `
    <div class="send-item">
      <div class="send-item-top">
        <div class="send-item-name">${esc(k.folder)}</div>
        <div class="send-item-meta">${Number(k.fontes) || 0} fonte(s) · ${Number(k.pendentes) || 0} pendente(s)</div>
      </div>
      <div class="send-item-meta">Última atualização: ${_enviarFmtData(k.ultima_atualizacao)}</div>
      <div class="send-item-path">
        <code>${esc(k.kb_path)}</code>
        <button type="button" class="btn btn-ghost" data-path="${esc(k.kb_path)}" onclick="enviarCopiar(this)">Copiar</button>
      </div>
      <div class="send-item-actions">
        <a class="btn btn-secondary-lg" href="/api/kb/zip?folder=${encodeURIComponent(k.folder)}" download>Baixar ZIP</a>
        <button type="button" class="btn btn-ghost" data-folder="${esc(k.folder)}" onclick="enviarDesativar(this)">Desativar</button>
      </div>
    </div>`).join('');
}

async function enviarCopiar(btn) {
  const texto = btn.dataset.path || '';
  let ok = false;
  try { await navigator.clipboard.writeText(texto); ok = true; } catch { /* cai no plano B */ }
  if (!ok) {
    const ta = document.createElement('textarea');
    ta.value = texto;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    ta.remove();
  }
  showToast(ok ? 'Caminho copiado.' : 'Não consegui copiar.', ok ? 'success' : 'error');
}

async function enviarDesativar(btn) {
  const folder = btn.dataset.folder || '';
  const ok = await showConfirm({
    title: 'Desativar na base?',
    message: `A pasta "${folder}" deixa de alimentar a base. Os arquivos já gerados continuam no Mac.`,
    confirmText: 'Desativar',
  });
  if (!ok) return;
  if (await _enviarSetKb(folder, false)) {
    showToast('Pasta desativada na base.', 'success');
    _enviarSincronizarCheck(true);
  }
}

// ── boot ───────────────────────────────────────────────────────
window.PAGE_INIT = async () => {
  _enviarPopularPastas();
  await _enviarCarregarKb();
  _enviarRenderRecentes();
  enviarAtualizarResumo();
  // O auto-sync do common já mantém `files` em dia; aqui só redesenhamos a lista
  // e, a cada ~15 s, atualizamos os números da base (fontes/pendentes).
  _enviarTimer = setInterval(() => {
    if (document.hidden) return;
    _enviarRenderRecentes();
    if (++_enviarKbTick % 5 === 0) _enviarCarregarKb();
  }, 3000);
};
