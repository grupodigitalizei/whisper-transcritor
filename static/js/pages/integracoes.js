// ═══════════════════════════════════════════════════════════════
//  API E INTEGRAÇÕES — chaves, webhooks, uso e documentação da API v1
// ═══════════════════════════════════════════════════════════════
// Tela admin-only (menu .admin-only, redirect da equipe e 403 nas APIs; o
// bearer também recebe 403 em /api/integracoes/*). Segredos (chave e segredo do
// webhook) só aparecem no modal "mostrar uma vez" e saem do DOM ao fechar.
// Todo texto vindo do servidor/usuário passa por esc() antes de virar HTML.
let _integWebhook = null;
let _integTimer = null;

function _integMsg(id, text, kind) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text || '';
  el.className = 'pub-msg' + (text ? ' is-' + kind : '');
}

async function _integJson(url, opts) {
  try {
    const r = await fetch(url, opts);
    const d = await r.json().catch(() => ({}));
    return { ok: r.ok, status: r.status, data: d };
  } catch {
    return { ok: false, status: 0, data: { detail: 'Erro de rede.' } };
  }
}

function _integForm(obj) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(obj)) p.set(k, v);
  return { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: p.toString() };
}

function _integWhen(ts) {
  if (!ts) return 'nunca';
  return new Date(ts * 1000).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
}

function _integEmpty(title, text) {
  return `<div class="subs-empty"><div class="subs-empty-title">${esc(title)}</div>` +
         `<p class="subs-empty-text">${esc(text)}</p></div>`;
}

async function _integCopy(text) {
  try {
    await navigator.clipboard.writeText(text);
    showToast('Copiado.', 'success');
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { /* sem permissão */ }
    ta.remove();
    showToast(ok ? 'Copiado.' : 'Não consegui copiar. Selecione o texto e copie à mão.', ok ? 'success' : 'error');
  }
}

// ── 1. Endereço ────────────────────────────────────────────────
function copyIntegBase() { _integCopy(location.origin + '/api/v1'); }

function renderIntegAddress() {
  const base = document.getElementById('integ-base');
  if (base) base.textContent = location.origin + '/api/v1';
  const local = ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(location.hostname);
  const warn = document.getElementById('integ-local-warn');
  if (warn) warn.hidden = !local;
  const h = document.getElementById('integ-local-host');
  if (h) h.textContent = location.host;
}

// ── 2. Chaves ──────────────────────────────────────────────────
async function loadIntegKeys() {
  const r = await _integJson('/api/integracoes/chaves');
  const box = document.getElementById('integ-keys-list');
  if (!box) return;
  if (!r.ok) { _integMsg('integ-keys-msg', 'Não foi possível carregar as chaves.', 'error'); return; }
  const keys = Array.isArray(r.data) ? r.data : [];
  const ativas = keys.filter(k => !k.revoked_at).length;
  document.getElementById('integ-keys-count').textContent = keys.length ? `(${ativas} ativas)` : '';
  if (!keys.length) {
    box.innerHTML = _integEmpty('Nenhuma chave ainda',
      'Dê um nome e clique em Criar chave. A chave aparece uma única vez.');
    return;
  }
  box.innerHTML = keys.map(k => {
    const revog = !!k.revoked_at;
    return `<div class="integ-row${revog ? ' is-revoked' : ''}">
      <div class="integ-row-main">
        <div class="integ-row-title">${esc(k.name)}
          <span class="integ-pill ${revog ? 'is-off' : 'is-on'}">${revog ? 'Revogada' : 'Ativa'}</span></div>
        <div class="integ-row-meta"><code>${esc(k.prefix)}…</code>
          · criada ${esc(_integWhen(k.created_at))}${k.created_by_label ? ` por ${esc(k.created_by_label)}` : ''}
          · último uso ${esc(_integWhen(k.last_used_at))}
          · ${esc(String(k.use_count || 0))} usos</div>
        ${k.description ? `<div class="integ-row-desc">${esc(k.description)}</div>` : ''}
      </div>
      ${revog ? '' : `<button type="button" class="btn btn-ghost integ-danger" data-kid="${esc(k.id)}" data-name="${esc(k.name)}" onclick="revokeIntegKey(this)">Revogar</button>`}
    </div>`;
  }).join('');
}

async function createIntegKey() {
  const name = document.getElementById('integ-key-name').value.trim();
  const description = document.getElementById('integ-key-desc').value.trim();
  if (!name) { _integMsg('integ-keys-msg', 'Dê um nome para a chave.', 'error'); return; }
  const btn = document.getElementById('integ-key-create');
  btn.disabled = true;
  const r = await _integJson('/api/integracoes/chaves', _integForm({ name, description }));
  btn.disabled = false;
  if (!r.ok) { _integMsg('integ-keys-msg', r.data.detail || 'Não foi possível criar a chave.', 'error'); return; }
  _integMsg('integ-keys-msg', '', '');
  document.getElementById('integ-key-name').value = '';
  document.getElementById('integ-key-desc').value = '';
  showIntegSecret({
    title: 'Guarde esta chave',
    text: 'Esta é a única vez que a chave aparece. Copie agora e guarde em um lugar seguro: ' +
          'se perder, é preciso criar outra.',
    value: r.data.key,
  });
  loadIntegKeys();
}

async function revokeIntegKey(btn) {
  const kid = btn.dataset.kid, name = btn.dataset.name;
  const ok = await showConfirm({
    title: 'Revogar chave', danger: true, confirmText: 'Revogar',
    message: `A chave "${name}" para de funcionar na hora e não dá para desfazer. Os programas que a usam passam a receber erro 401.`,
  });
  if (!ok) return;
  const r = await _integJson(`/api/integracoes/chaves/${encodeURIComponent(kid)}/revogar`, { method: 'POST' });
  if (!r.ok) { _integMsg('integ-keys-msg', r.data.detail || 'Não foi possível revogar.', 'error'); return; }
  _integMsg('integ-keys-msg', 'Chave revogada.', 'ok');
  loadIntegKeys();
}

// ── Modal "mostrar uma vez" ────────────────────────────────────
function showIntegSecret({ title, text, value }) {
  document.getElementById('integ-secret-title').textContent = title;
  document.getElementById('integ-secret-text').textContent = text;
  document.getElementById('integ-secret-value').textContent = value;
  const ack = document.getElementById('integ-secret-ack');
  ack.checked = false;
  document.getElementById('integ-secret-close').disabled = true;
  document.getElementById('integ-secret-overlay').classList.add('open');
  document.body.style.overflow = 'hidden';
  attachFocusTrap('integ-secret-overlay');
  setTimeout(() => document.getElementById('integ-secret-value')?.focus(), 60);
}

function copyIntegSecret() {
  _integCopy(document.getElementById('integ-secret-value').textContent);
}

function onIntegSecretAck() {
  document.getElementById('integ-secret-close').disabled =
    !document.getElementById('integ-secret-ack').checked;
}

function tryCloseIntegSecret() {
  if (document.getElementById('integ-secret-ack').checked) closeIntegSecret();
  else showToast('Marque "Guardei" antes de fechar: o valor não aparece de novo.', 'error');
}

function closeIntegSecret() {
  if (!document.getElementById('integ-secret-ack').checked) return;
  document.getElementById('integ-secret-value').textContent = '';   // sai do DOM
  document.getElementById('integ-secret-overlay').classList.remove('open');
  document.body.style.overflow = '';
  detachFocusTrap('integ-secret-overlay');
}

// ── 3. Webhooks ────────────────────────────────────────────────
function _integRenderWebhook(w) {
  _integWebhook = w;
  const url = document.getElementById('integ-wh-url');
  if (url && document.activeElement !== url) url.value = w.default_url || '';
  const base = document.getElementById('integ-wh-base');
  if (base && document.activeElement !== base) base.value = w.public_base_url || '';
  const txt = document.getElementById('integ-wh-text');
  if (txt) txt.checked = !!w.include_text_default;
  const st = document.getElementById('integ-secret-state');
  if (st) {
    st.textContent = w.has_secret
      ? `Configurado (${w.secret_hint})` + (w.rotating ? ' · o segredo anterior ainda vale por até 24 h' : '')
      : 'Ainda não gerado. Gere antes de usar webhooks.';
  }
  const btn = document.getElementById('integ-secret-btn');
  if (btn) btn.textContent = w.has_secret ? 'Rotacionar segredo' : 'Gerar segredo';
  const ins = document.getElementById('integ-insecure-warn');
  if (ins) ins.hidden = !w.insecure_local;
}

async function loadIntegWebhook() {
  const r = await _integJson('/api/integracoes/webhook');
  if (!r.ok) { _integMsg('integ-wh-msg', 'Não foi possível carregar o webhook.', 'error'); return; }
  _integRenderWebhook(r.data);
}

async function saveIntegWebhook() {
  const r = await _integJson('/api/integracoes/webhook', _integForm({
    default_url: document.getElementById('integ-wh-url').value.trim(),
    include_text: document.getElementById('integ-wh-text').checked ? 'true' : 'false',
    public_base_url: document.getElementById('integ-wh-base').value.trim(),
  }));
  if (!r.ok) { _integMsg('integ-wh-msg', r.data.detail || 'Não foi possível salvar.', 'error'); return; }
  _integRenderWebhook(r.data);
  _integMsg('integ-wh-msg', 'Webhook salvo.', 'ok');
}

async function rotateIntegSecret() {
  if (_integWebhook && _integWebhook.has_secret) {
    const ok = await showConfirm({
      title: 'Rotacionar segredo', confirmText: 'Rotacionar',
      message: 'Um segredo novo será gerado. O atual continua valendo por 24 horas, e os avisos vão com as duas assinaturas, para você trocar no seu servidor sem perder nada.',
    });
    if (!ok) return;
  }
  const r = await _integJson('/api/integracoes/webhook/segredo', { method: 'POST' });
  if (!r.ok) { _integMsg('integ-wh-msg', r.data.detail || 'Não foi possível gerar o segredo.', 'error'); return; }
  _integRenderWebhook({ ...(_integWebhook || {}), ...r.data, secret: undefined });
  showIntegSecret({
    title: 'Segredo do webhook',
    text: 'Use este segredo no seu servidor para conferir a assinatura dos avisos. ' +
          'Esta é a única vez que ele aparece.',
    value: r.data.secret,
  });
}

async function testIntegWebhook() {
  const btn = document.getElementById('integ-test-btn');
  btn.disabled = true;
  _integMsg('integ-test-msg', 'Enviando teste…', 'ok');
  const r = await _integJson('/api/integracoes/webhook/teste', { method: 'POST' });
  btn.disabled = false;
  if (!r.ok) { _integMsg('integ-test-msg', r.data.detail || 'Não foi possível enviar o teste.', 'error'); return; }
  const d = r.data;
  if (d.ok) _integMsg('integ-test-msg', `Teste entregue: HTTP ${d.http_status} em ${d.ms} ms.`, 'ok');
  else _integMsg('integ-test-msg',
    `O teste falhou: ${d.error || 'sem resposta'}${d.http_status ? ' (HTTP ' + d.http_status + ')' : ''}.`, 'error');
  loadIntegDeliveries();
}

// ── Entregas e uso ─────────────────────────────────────────────
const _INTEG_STATUS = {
  delivered: ['Entregue', 'is-on'], pending: ['Pendente', 'is-wait'], failed: ['Falhou', 'is-off'],
};

async function loadIntegDeliveries() {
  const box = document.getElementById('integ-deliveries');
  if (!box) return;
  const r = await _integJson('/api/integracoes/entregas');
  if (!r.ok) { box.innerHTML = _integEmpty('Não foi possível carregar', 'Tente de novo em instantes.'); return; }
  const lista = Array.isArray(r.data) ? r.data : [];
  if (!lista.length) {
    box.innerHTML = _integEmpty('Nenhuma entrega ainda',
      'Use Enviar teste, ou crie uma transcrição pela API com webhook.');
    return;
  }
  box.innerHTML = lista.slice(0, 30).map(d => {
    const [rot, cls] = _INTEG_STATUS[d.status] || [d.status, ''];
    const last = (d.attempts || []).slice(-1)[0] || {};
    return `<div class="integ-row">
      <div class="integ-row-main">
        <div class="integ-row-title"><code>${esc(d.event)}</code>
          <span class="integ-pill ${cls}">${esc(rot)}</span></div>
        <div class="integ-row-meta">${esc(_integWhen(d.created_at))}
          · ${esc(d.url_host || '')}
          · ${esc(String((d.attempts || []).length))} tentativa(s)
          · ${last.http_status ? 'HTTP ' + esc(String(last.http_status)) : esc(last.error || '—')}
          ${d.job_id ? '· item <code>' + esc(String(d.job_id).slice(0, 8)) + '</code>' : ''}</div>
      </div>
      <button type="button" class="btn btn-ghost" data-id="${esc(d.id)}" onclick="resendIntegDelivery(this)">Reenviar</button>
    </div>`;
  }).join('');
}

async function resendIntegDelivery(btn) {
  btn.disabled = true;
  const r = await _integJson(`/api/integracoes/entregas/${encodeURIComponent(btn.dataset.id)}/reenviar`, { method: 'POST' });
  if (!r.ok) { showToast(r.data.detail || 'Não foi possível reenviar.', 'error'); btn.disabled = false; return; }
  showToast('Reenvio na fila.', 'success');
  setTimeout(loadIntegDeliveries, 1500);
  loadIntegDeliveries();
}

async function loadIntegUsage() {
  const box = document.getElementById('integ-usage');
  if (!box) return;
  const r = await _integJson('/api/integracoes/uso');
  if (!r.ok) { box.innerHTML = _integEmpty('Não foi possível carregar', 'Tente de novo em instantes.'); return; }
  const lista = Array.isArray(r.data) ? r.data : [];
  if (!lista.length) {
    box.innerHTML = _integEmpty('Nenhuma chamada ainda',
      'As chamadas feitas com uma chave aparecem aqui (a lista zera quando o servidor reinicia).');
    return;
  }
  box.innerHTML = lista.map(u => {
    const cls = u.status >= 500 ? 'is-off' : u.status >= 400 ? 'is-wait' : 'is-on';
    return `<div class="integ-row integ-row-compact">
      <div class="integ-row-main">
        <div class="integ-row-meta"><code>${esc(u.method)} ${esc(u.path)}</code>
          <span class="integ-pill ${cls}">${esc(String(u.status))}</span>
          · ${esc(u.key_name || '?')} · ${esc(_integWhen(u.ts))}</div>
      </div>
    </div>`;
  }).join('');
}

// Atualiza a cada 10 s enquanto a aba está visível.
function _integTick() {
  if (document.visibilityState !== 'visible') return;
  loadIntegDeliveries();
  loadIntegUsage();
}

// ── 5. Documentação ────────────────────────────────────────────
// __BASE__ nos exemplos vira o endereço em uso; a chave aparece como placeholder.
function aplicarIntegBase() {
  document.querySelectorAll('#integ-docs [data-code]').forEach(el => {
    if (el.dataset.tpl === undefined) el.dataset.tpl = el.textContent;
    el.textContent = el.dataset.tpl.split('__BASE__').join(location.origin);
  });
}

function setIntegLang(lang) {
  document.querySelectorAll('#integ-docs .integ-lang-btn').forEach(b => {
    const on = b.dataset.lang === lang;
    b.setAttribute('aria-selected', on ? 'true' : 'false');
    b.tabIndex = on ? 0 : -1;
  });
  document.querySelectorAll('#integ-docs [data-lang]').forEach(el => {
    if (el.classList.contains('integ-lang-btn')) return;
    el.hidden = el.dataset.lang !== lang;
  });
  try { localStorage.setItem('integ-lang', lang); } catch { /* sem storage */ }
}

function copyIntegCode(btn) {
  const pre = btn.closest('.integ-codebox')?.querySelector('pre');
  if (pre) _integCopy(pre.textContent);
}

PAGE_INIT = async () => {
  renderIntegAddress();
  aplicarIntegBase();
  let lang = 'curl';
  try { lang = localStorage.getItem('integ-lang') || 'curl'; } catch { /* sem storage */ }
  if (!['curl', 'python', 'js'].includes(lang)) lang = 'curl';
  setIntegLang(lang);
  await Promise.all([loadIntegKeys(), loadIntegWebhook(), loadIntegDeliveries(), loadIntegUsage()]);
  _integTimer = setInterval(_integTick, 10000);
  document.addEventListener('visibilitychange', _integTick);
};
