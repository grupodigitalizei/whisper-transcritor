// ═══════════════════════════════════════════════════════════════
//  ASSINATURAS — acompanha canais/perfis e traz o que sai de novo
// ═══════════════════════════════════════════════════════════════
// Toda esta seção é admin-only: o item do menu tem .admin-only, o servidor
// redireciona a equipe de /assinaturas e as APIs recusam com 403. Três camadas.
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
           + `${sub?.auto_transcribe ? 'Transcrições' : 'Repositório de Mídia'}.`, 'ok');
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

// Abre a página: await loadSubscriptions()
PAGE_INIT = async () => {
  await loadSubscriptions();
};
