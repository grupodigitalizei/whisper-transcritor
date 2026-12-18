// Editor de vídeo pelo texto (nativo). /editor = lista; /editor/<arquivo> = editor.
// O servidor pensa (plano de cortes, IA, renderização); aqui só mostramos e
// guardamos o que a pessoa decidiu. Plano: docs/PLANO-editor-por-texto.md.

const ED = {
  file: null,
  palavras: [],
  plano: null,            // { pausas, sugestoes, quadros, fps, duracao_*, resumo, tem_video, ... }
  estado: null,           // { perfil, apagadas, sugestoes_aceitas, sugestoes_recusadas, decisoes_pausa }
  keeps: [],              // [[ini, fim], ...] em segundos da fonte
  sel: null,              // [a, b] POSIÇÕES em ED.ordem (num corte, a ordem em que tocam)
  ordem: [],              // índices das palavras na tela, na ordem mostrada
  posDe: new Map(),       // índice da palavra -> posição em ED.ordem
  ancora: null,
  hist: [], fut: [],
  salvarTimer: null, salvando: false, pendente: false,
  extra: {}, proxima: null, resolverProxima: null,
  els: [],                // elemento de cada palavra (índice = data-i)
  base: null,             // canvas com a onda e os cortes já desenhados
  popPausa: null, popOrigem: null,
  atual: -1,
  midia: null,            // <video> ou <audio>
  corte: null,            // id do corte viral em edição (null = vídeo inteiro)
  cortes: [],             // cortes sugeridos
  onda: null,
  expTimer: null,
};

const _edMMSS = s => {
  if (s == null || !isFinite(s)) return '-';
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(x).padStart(2, '0');
};
const _edSeg = s => (Math.round(s * 10) / 10).toLocaleString('pt-BR', { minimumFractionDigits: 1 }) + ' s';
const _edApi = sufixo => '/api/edicao/' + encodeURIComponent(ED.file) + sufixo;
// plano e exportar são por edição: o vídeo inteiro ou um corte viral (?corte=N)
const _edApiEd = sufixo => _edApi(sufixo) + (ED.corte ? (sufixo.includes('?') ? '&' : '?') + 'corte=' + ED.corte : '');
const _edEl = id => document.getElementById(id);

window.PAGE_INIT = async () => {
  const m = location.pathname.match(/^\/editor\/(.+)$/);
  if (!m) { _edEl('ed-lista').hidden = false; return _edLista(); }
  ED.file = decodeURIComponent(m[1]);
  const qc = Number(new URLSearchParams(location.search).get('corte'));
  ED.corte = Number.isInteger(qc) && qc > 0 ? qc : null;
  _edEl('ed-app').hidden = false;
  _edLigarTeclado();
  await _edCarregar();
};

// ═══ Lista de arquivos ═══════════════════════════════════════════════
async function _edLista() {
  const alvo = _edEl('ed-lista-itens');
  alvo.innerHTML = '<div class="ed-esqueleto" aria-label="Carregando"><span></span><span></span><span></span></div>';
  let lista = [];
  try {
    const r = await fetch('/api/history');
    if (!r.ok) throw new Error();
    lista = await r.json();
  } catch {
    alvo.innerHTML = `<div class="ed-vazio"><strong>Não deu para carregar a lista.</strong>
      Confira a conexão e tente de novo. <button type="button" class="btn btn-sm" onclick="_edLista()">Tentar de novo</button></div>`;
    return;
  }
  const itens = lista.filter(h => h.edicao && !h.edicao.encerrada && h.has_original !== false);
  if (!itens.length) {
    alvo.innerHTML = `<div class="ed-vazio"><strong>Nenhum vídeo pronto para editar ainda.</strong>
      Envie um vídeo marcando “Transcrever e editar o vídeo”, ou abra o menu de uma transcrição e escolha “Preparar para edição”.
      <p style="margin:var(--sp-5) 0 0"><button type="button" class="btn btn-sm btn-primary" onclick="openModal('file')">Enviar um vídeo</button></p></div>`;
    return;
  }
  const rotulo = { pronto: 'Pronto para editar', preparando: 'Preparando…', erro: 'Erro ao preparar',
                   nao_preparado: 'Ainda não preparado' };
  alvo.innerHTML = itens.map(h => `
    <a class="ed-item" href="/editor/${encodeURIComponent(h.file)}">
      <span class="ed-item-nome">${esc(h.name || h.file)}</span>
      <span class="ed-item-info">${esc(rotulo[h.edicao_estado] || '')}${h.duration ? ' · ' + esc(h.duration) : ''}</span>
    </a>`).join('');
}

// ═══ Carregar o arquivo ══════════════════════════════════════════════
function _edEstado(html) { _edEl('ed-estado').innerHTML = html; }

async function _edCarregar() {
  _edEstado('<div class="ed-esqueleto" aria-label="Carregando o editor"><span></span><span></span><span></span><span></span></div>');
  let st;
  try {
    const r = await fetch(_edApi('?incluir_palavras=1'));
    if (r.status === 404) {
      _edEstado(`<div class="ed-estado-caixa"><h2>Arquivo não encontrado</h2>
        <p>Ele foi apagado, ou você não tem acesso a ele.</p><a class="btn btn-sm" href="/editor">Ver os arquivos para editar</a></div>`);
      return;
    }
    if (!r.ok) throw new Error();
    st = await r.json();
  } catch {
    _edEstado(`<div class="ed-estado-caixa"><h2>Não deu para abrir o editor</h2>
      <p>A conexão com o Transcritor falhou.</p><button type="button" class="btn btn-sm" onclick="_edCarregar()">Tentar de novo</button></div>`);
    return;
  }
  _edEl('ed-titulo').textContent = 'Editor de vídeo';
  _edNome();
  if (st.estado === 'preparando') return _edMostrarPreparo(st);
  if (st.estado === 'erro' || st.estado === 'nao_preparado') {
    const erro = st.estado === 'erro';
    _edEstado(`<div class="ed-estado-caixa"><h2>${erro ? 'A preparação falhou' : 'Este arquivo ainda não foi preparado'}</h2>
      <p>${erro ? esc(st.erro || 'Tente preparar de novo.') : 'Preparar acerta o tempo de cada palavra e mede os silêncios. Leva uns 3 segundos por minuto de áudio.'}</p>
      <button type="button" class="btn btn-sm btn-primary" onclick="_edPreparar()">Preparar para edição</button></div>`);
    return;
  }
  ED.palavras = st.palavras || [];
  await _edCarregarPlano();
}

async function _edNome() {
  try {
    const r = await fetch('/api/history');
    const h = (await r.json()).find(x => x.file === ED.file);
    if (h) { _edEl('ed-titulo').textContent = h.name || ED.file; document.title = (h.name || 'Editor') + ' · Editor de vídeo'; }
  } catch { /* o título genérico serve */ }
}

async function _edPreparar() {
  try {
    const r = await fetch(_edApi('/preparar'), { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { showToast(d.detail || 'Não deu para preparar.', 'error'); return; }
    _edMostrarPreparo(d);
  } catch { showToast('Erro de rede ao preparar.', 'error'); }
}

function _edMostrarPreparo(st) {
  const p = Math.round((st.progresso || 0) * 100);
  _edEstado(`<div class="ed-estado-caixa"><h2>Preparando para edição</h2>
    <p>${esc(st.etapa || 'Na fila')} · ${p}%</p>
    <div class="ed-barra" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${p}" aria-label="Preparação"><span style="transform:scaleX(${(st.progresso || 0).toFixed(3)})"></span></div></div>`);
  setTimeout(async () => {
    try {
      const r = await fetch(_edApi(''));
      const d = await r.json();
      if (d.estado === 'preparando') return _edMostrarPreparo(d);
    } catch { /* tenta de novo pelo carregamento completo */ }
    _edCarregar();
  }, 2000);
}

async function _edCarregarPlano() {
  let d;
  try {
    let r = await fetch(_edApiEd('/plano'));
    if (r.status === 404 && ED.corte) {        // corte que não existe mais: volta ao vídeo inteiro
      const d404 = await r.clone().json().catch(() => ({}));
      if (/corte não existe/i.test(d404.detail || '')) { ED.corte = null; _edUrlCorte(); r = await fetch(_edApiEd('/plano')); }
    }
    if (r.status === 404) r = await fetch(_edApiEd('/plano'), { method: 'POST' });
    d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || '');
  } catch (e) {
    _edEstado(`<div class="ed-estado-caixa"><h2>Não deu para montar os cortes</h2>
      <p>${esc(e.message || 'O servidor não respondeu.')}</p>
      <button type="button" class="btn btn-sm" onclick="_edCarregarPlano()">Tentar de novo</button></div>`);
    return;
  }
  ED.estado = _edLimparEstado(d.estado);
  _edAplicarPlano(d.plano);
  _edEstado('');
  _edEl('ed-grade').hidden = false;
  _edEl('ed-btn-ia').hidden = !_me.is_admin;
  _edEl('ed-btn-cortes').hidden = !_me.is_admin;
  if (!ED.midia) _edMidia();
  _edCarregarCortes();
  _edOnda();
  _edSalvo('Salvo');
}

function _edLimparEstado(e) {
  return {
    perfil: e.perfil || 'adin',
    apagadas: [...(e.apagadas || [])],
    sugestoes_aceitas: e.sugestoes_aceitas == null ? null : [...e.sugestoes_aceitas],
    sugestoes_recusadas: [...(e.sugestoes_recusadas || [])],
    decisoes_pausa: { ...(e.decisoes_pausa || {}) },
  };
}

function _edAplicarPlano(plano) {
  ED.plano = plano;
  _edSincPerfil();
  const fps = plano.fps[0] / plano.fps[1];
  ED.keeps = (plano.quadros || []).map(([a, b]) => [a / fps, b / fps]);
  _edRenderTexto();
  _edNumeros();
  _edDesenharOnda();
  const pendentes = (plano.sugestoes || []).filter(s => s.acao === 'remover' && !s.aceita).length;
  _edEl('ed-btn-vicios').disabled = !pendentes;
  _edEl('ed-btn-vicios').textContent = pendentes ? `Tirar vícios (${pendentes})` : 'Tirar vícios';
  if (plano.ia && plano.ia.erro && _me.is_admin && plano.ia.enviadas) _edSalvo('Salvo · ' + plano.ia.erro);
}

// O select vira "custom select" (common.js), que se atualiza no evento change.
function _edSincPerfil() {
  const sel = _edEl('ed-perfil');
  if (sel && ED.estado && sel.value !== ED.estado.perfil) {
    sel.value = ED.estado.perfil;
    sel.dispatchEvent(new Event('change'));
  }
}

// ═══ Texto: palavras, pausas e sons ══════════════════════════════════
function _edApagadasEfetivas() {
  const set = new Set(ED.estado.apagadas);
  for (const s of ED.plano.sugestoes || []) if (s.aceita) for (const i of s.palavras) set.add(i);
  return set;
}

function _edRenderTexto() {
  const apag = _edApagadasEfetivas();
  const sugeridas = new Set();
  for (const s of ED.plano.sugestoes || []) if (s.acao === 'remover') for (const i of s.palavras) sugeridas.add(i);
  const duvid = new Set(ED.palavras.map((w, i) => w.duvidosa ? i : -1).filter(i => i >= 0));
  // pausas e sons vão depois da última palavra que termina antes deles
  const extras = [];
  for (const p of ED.plano.pausas || []) extras.push({ t: p.ini, tipo: 'pausa', p });
  for (const s of ED.plano.sugestoes || []) if (s.tipo === 'hesitacao') extras.push({ t: s.ini, tipo: 'som', s });
  extras.sort((a, b) => a.t - b.t);
  const partes = [];
  let k = 0;
  const pal = ED.palavras;
  // num corte viral só aparecem as palavras dos trechos dele, na ordem em que tocam
  const corte = ED.corte ? ED.cortes.find(c => c.id === ED.corte) : null;
  const ordem = [];
  if (corte) {
    corte.trechos.forEach(([a, b], t) => {
      if (t) ordem.push(-1);                        // marca de emenda
      for (let i = 0; i < pal.length; i++) {
        const meio = (pal[i].ini + pal[i].fim) / 2;
        if (meio >= a && meio <= b) ordem.push(i);
      }
    });
  } else for (let i = 0; i < pal.length; i++) ordem.push(i);
  ED.ordem = ordem.filter(i => i >= 0);
  ED.posDe = new Map(ED.ordem.map((i, p) => [i, p]));
  let ultimo = -1;
  for (const i of ordem) {
    if (i < 0) { partes.push('<span class="ed-emenda" aria-label="Emenda: o trecho seguinte vem de outro momento do vídeo">· · · emenda · · ·</span>'); continue; }
    const w = pal[i];
    if (corte && i !== ultimo + 1) k = extras.findIndex(x => x.t >= w.ini - 0.05), k = k < 0 ? extras.length : k;
    ultimo = i;
    while (k < extras.length && extras[k].t < w.ini - 0.05) partes.push(_edChip(extras[k++]));
    const cls = ['ed-w'];
    if (apag.has(i)) cls.push('ed-w-apagada');
    if (sugeridas.has(i)) cls.push('ed-w-sugerida');
    if (duvid.has(i)) cls.push('ed-w-duvidosa');
    const pos = ED.posDe.get(i);
    if (ED.sel && pos >= ED.sel[0] && pos <= ED.sel[1]) cls.push('ed-w-sel');
    if (i === ED.atual) cls.push('ed-w-atual');
    partes.push(`<span class="${cls.join(' ')}" data-i="${i}">${esc(w.texto)}</span> `);
  }
  if (!corte) while (k < extras.length) partes.push(_edChip(extras[k++]));
  const caixa = _edEl('ed-texto');
  const topo = caixa.scrollTop;
  // redesenhar não pode tirar o foco de quem está no teclado
  const ativo = document.activeElement;
  const chaveFoco = caixa.contains(ativo) ? ativo.dataset?.pausa : null;
  const somFoco = caixa.contains(ativo) ? ativo.dataset?.som : null;
  caixa.innerHTML = partes.join('');
  caixa.scrollTop = topo;
  if (chaveFoco) caixa.querySelector(`[data-pausa="${CSS.escape(chaveFoco)}"]`)?.focus({ preventScroll: true });
  else if (somFoco) caixa.querySelector(`[data-som="${CSS.escape(somFoco)}"]`)?.focus({ preventScroll: true });
  ED.els = [];
  caixa.querySelectorAll('[data-i]').forEach(el => { ED.els[Number(el.dataset.i)] = el; });
  _edAtualizarBotoesSel();
}

function _edChip(x) {
  if (x.tipo === 'som') {
    const s = x.s;
    return `<button type="button" class="ed-chip ed-chip-som${s.aceita ? ' ed-chip-tirado' : ''}" data-som="${s.id}"
      aria-pressed="${s.aceita}" title="${esc(s.motivo)}"
      aria-label="Som sem palavra de ${_edSeg(s.fim - s.ini)}: ${s.aceita ? 'sai do vídeo' : 'fica'}. Clique para trocar.">hã?</button> `;
  }
  const p = x.p;
  const dec = p.decisao;
  const ico = dec === 'cortar' ? '✂' : dec === 'encurtar' ? '◐' : '●';
  const dur = dec === 'encurtar' && p.alvo != null ? p.alvo : p.dur;
  const texto = dec === 'cortar' ? `corta ${_edSeg(p.dur)}` : dec === 'encurtar' ? `fica ${_edSeg(dur)}` : `fica ${_edSeg(dur)}`;
  const cls = ['ed-chip', 'ed-chip-' + dec];
  if (p.fonte === 'voce') cls.push('ed-chip-voce');
  if (p.duvidosa) cls.push('ed-chip-duvida');
  return `<button type="button" class="${cls.join(' ')}" data-pausa="${esc(p.chave)}" aria-haspopup="dialog"
    aria-label="Pausa de ${_edSeg(p.dur)}: ${texto}. ${esc(p.motivo)}">${ico} ${_edSeg(dur)}</button> `;
}

function _edAtualizarBotoesSel() {
  _edEl('ed-btn-apagar').disabled = !ED.sel;
  if (!ED.sel) { _edEl('ed-btn-apagar').textContent = 'Apagar seleção'; return; }
  const idxs = _edSelIdx();
  const apag = _edApagadasEfetivas();
  let todas = true;
  for (const i of idxs) if (!apag.has(i)) { todas = false; break; }
  _edEl('ed-btn-apagar').textContent = todas ? 'Voltar a seleção' : 'Apagar seleção';
}

// Palavras da seleção, na ordem mostrada (num corte com a ordem trocada, um
// intervalo de posições não é um intervalo de índices).
function _edSelIdx() {
  return ED.sel ? ED.ordem.slice(ED.sel[0], ED.sel[1] + 1) : [];
}

function _edMarcarSel() {
  document.querySelectorAll('#ed-texto .ed-w-sel').forEach(el => el.classList.remove('ed-w-sel'));
  for (const i of _edSelIdx()) ED.els[i]?.classList.add('ed-w-sel');
  _edAtualizarBotoesSel();
}

// Clique na palavra: vai até ela. Shift + clique: estende a seleção.
document.addEventListener('click', ev => {
  const caixa = _edEl('ed-texto');
  if (!caixa || !caixa.contains(ev.target)) return;
  const chip = ev.target.closest('[data-pausa]');
  if (chip) { _edAbrirPausa(chip); return; }
  const som = ev.target.closest('[data-som]');
  if (som) { _edTrocarSom(Number(som.dataset.som)); return; }
  const w = ev.target.closest('[data-i]');
  if (!w) return;
  const sel = window.getSelection();
  if (sel && !sel.isCollapsed) return;           // arraste: tratado no mouseup
  const i = Number(w.dataset.i);
  const p = ED.posDe.get(i);
  if (ev.shiftKey && ED.ancora != null) {
    ED.sel = [Math.min(ED.ancora, p), Math.max(ED.ancora, p)];
  } else {
    ED.sel = [p, p];
    ED.ancora = p;
    _edIr(ED.palavras[i].ini);
  }
  _edMarcarSel();
});

// Arraste no texto: a seleção nativa vira seleção de palavras. Pega as
// palavras que a seleção toca (começar ou terminar num espaço ou numa pausa
// também vale); se não tocar nenhuma, limpa — nunca fica a seleção antiga.
document.addEventListener('mouseup', () => {
  const caixa = _edEl('ed-texto');
  const sel = window.getSelection();
  if (!caixa || !sel || sel.isCollapsed || !sel.rangeCount) return;
  const range = sel.getRangeAt(0);
  if (!caixa.contains(range.commonAncestorContainer)) return;
  let ia = -1, ib = -1;
  for (const el of ED.els) {
    if (!el || !range.intersectsNode(el)) continue;
    const p = ED.posDe.get(Number(el.dataset.i));
    if (p == null) continue;
    ia = ia < 0 ? p : Math.min(ia, p);
    ib = Math.max(ib, p);
  }
  sel.removeAllRanges();
  ED.sel = ia < 0 ? null : [ia, ib];
  ED.ancora = ia < 0 ? null : ia;
  _edMarcarSel();
  caixa.focus({ preventScroll: true });
});

// ═══ Mudanças (com desfazer) ═════════════════════════════════════════
// Cada passo do histórico guarda o estado E quais sugestões estavam aceitas na
// tela (o servidor recalcula, mas até a resposta chegar a tela tem de estar certa).
function _edFoto() {
  return JSON.stringify({ estado: ED.estado,
    aceitas: (ED.plano?.sugestoes || []).filter(s => s.aceita).map(s => s.id) });
}
function _edRestaurar(foto) {
  const f = JSON.parse(foto);
  ED.estado = f.estado;
  const on = new Set(f.aceitas);
  for (const s of ED.plano?.sugestoes || []) s.aceita = on.has(s.id);
}

function _edMudar(fn) {
  ED.hist.push(_edFoto());
  if (ED.hist.length > 200) ED.hist.shift();
  ED.fut = [];
  fn();
  _edBotoesHist();
  _edRenderTexto();
  _edAgendarSalvar();
}

function _edBotoesHist() {
  _edEl('ed-desfazer').disabled = !ED.hist.length;
  _edEl('ed-refazer').disabled = !ED.fut.length;
}

function edDesfazer() {
  if (!ED.hist.length) return;
  ED.fut.push(_edFoto());
  _edRestaurar(ED.hist.pop());
  _edSincPerfil(); _edBotoesHist(); _edRenderTexto(); _edAgendarSalvar();
}

function edRefazer() {
  if (!ED.fut.length) return;
  ED.hist.push(_edFoto());
  _edRestaurar(ED.fut.pop());
  _edSincPerfil(); _edBotoesHist(); _edRenderTexto(); _edAgendarSalvar();
}

function edApagarSelecao() {
  if (!ED.sel) return;
  const idxs = _edSelIdx();
  const naSel = new Set(idxs);
  const apag = _edApagadasEfetivas();
  let todas = true;
  for (const i of idxs) if (!apag.has(i)) { todas = false; break; }
  _edMudar(() => {
    const set = new Set(ED.estado.apagadas);
    if (todas) {
      for (const i of idxs) set.delete(i);
      // sugestão aceita que cobre a seleção: vira recusada
      for (const s of ED.plano.sugestoes || []) {
        if (!s.aceita || !s.palavras.some(i => naSel.has(i))) continue;
        if (!ED.estado.sugestoes_recusadas.includes(s.id)) ED.estado.sugestoes_recusadas.push(s.id);
        if (ED.estado.sugestoes_aceitas) ED.estado.sugestoes_aceitas = ED.estado.sugestoes_aceitas.filter(x => x !== s.id);
        s.aceita = false;
      }
    } else {
      for (const i of idxs) set.add(i);
    }
    ED.estado.apagadas = [...set].sort((x, y) => x - y);
  });
}

function edAceitarVicios() {
  _edMudar(() => {
    const ids = (ED.plano.sugestoes || []).filter(s => s.acao === 'remover').map(s => s.id);
    ED.estado.sugestoes_aceitas = ids;
    ED.estado.sugestoes_recusadas = [];
    for (const s of ED.plano.sugestoes || []) s.aceita = ids.includes(s.id);
  });
  showToast('Vícios e hesitações marcados para sair. Dá para desfazer.', 'success');
}

function _edTrocarSom(id) {
  const s = (ED.plano.sugestoes || []).find(x => x.id === id);
  if (!s) return;
  _edMudar(() => {
    let aceitas = ED.estado.sugestoes_aceitas;
    if (aceitas == null) aceitas = (ED.plano.sugestoes || []).filter(x => x.aceita).map(x => x.id);
    aceitas = aceitas.filter(x => x !== id);
    ED.estado.sugestoes_recusadas = ED.estado.sugestoes_recusadas.filter(x => x !== id);
    if (!s.aceita) aceitas.push(id); else ED.estado.sugestoes_recusadas.push(id);
    ED.estado.sugestoes_aceitas = aceitas;
    s.aceita = !s.aceita;
  });
}

function edMudarPerfil(v) {
  if (!ED.estado || v === ED.estado.perfil) return;
  _edMudar(() => { ED.estado.perfil = v; });
}

async function edAnalisarIA() {
  _edSalvo('Pedindo à IA…');
  const d = await _edSalvarAgora({ ia: true });
  if (!d) return;
  const ia = d.plano.ia || {};
  if (ia.erro) showToast(ia.erro, 'error');
  else showToast(`IA: ${ia.decididas || 0} pausas decididas${ia.reaproveitadas ? `, ${ia.reaproveitadas} já estavam` : ''}.`, 'success');
}

// ═══ Pausas: popover ═════════════════════════════════════════════════
function _edPausa(chave) { return (ED.plano.pausas || []).find(p => p.chave === chave); }

function _edAbrirPausa(chip) {
  const p = _edPausa(chip.dataset.pausa);
  if (!p) return;
  edFecharPops();
  ED.popPausa = p.chave;
  ED.popOrigem = chip;
  _edEl('ed-pop-titulo').textContent = `Pausa de ${_edSeg(p.dur)}`;
  _edEl('ed-pop-motivo').textContent = (p.fonte === 'ia' ? 'IA: ' : p.fonte === 'voce' ? '' : 'Regra: ') + p.motivo;
  document.querySelectorAll('#ed-pop [data-dec]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.dec === p.decisao)));
  _edEl('ed-pop-voltar').hidden = !ED.estado.decisoes_pausa[p.chave];
  _edPosicionar(_edEl('ed-pop'), chip);
  _edEl('ed-pop').querySelector(`[data-dec="${p.decisao}"]`)?.focus();
}

function edDecidirPausa(dec) {
  const chave = ED.popPausa;
  const p = _edPausa(chave);
  if (!p) { edFecharPops(); return; }
  _edMudar(() => {
    if (dec == null) delete ED.estado.decisoes_pausa[chave];
    else ED.estado.decisoes_pausa[chave] = {
      decisao: dec,
      // encurtar sempre encurta: no máximo 60% da pausa, e 0,6 s se a regra não sugeriu
      alvo: dec === 'encurtar' ? Math.min(p.alvo || 0.6, Math.max(0.1, p.dur * 0.6)) : null };
  });
  edFecharPops();
}

function _edPosicionar(pop, ancora) {
  pop.hidden = false;
  const r = ancora.getBoundingClientRect();
  const w = pop.offsetWidth, h = pop.offsetHeight;
  let x = Math.min(Math.max(16, r.left), window.innerWidth - w - 16);
  let y = r.bottom + 8;
  if (y + h > window.innerHeight - 16) y = Math.max(16, r.top - h - 8);
  pop.style.left = x + 'px';
  pop.style.top = y + 'px';
}

function edFecharPops() {
  const voltar = ED.popOrigem, chave = ED.popPausa;
  const exp = !_edEl('ed-exp').hidden;
  _edEl('ed-pop').hidden = true;
  _edEl('ed-exp').hidden = true;
  _edEl('ed-cortes-pop').hidden = true;
  ED.popPausa = null;
  ED.popOrigem = null;
  // o texto pode ter sido redesenhado: acha o chip de novo pela chave
  let alvo = voltar && document.body.contains(voltar) ? voltar : null;
  if (!alvo && chave) alvo = document.querySelector(`#ed-texto [data-pausa="${CSS.escape(chave)}"]`);
  if (!alvo && exp) alvo = _edEl('ed-btn-exportar');
  if (alvo) alvo.focus({ preventScroll: true });
}

document.addEventListener('pointerdown', ev => {
  for (const id of ['ed-pop', 'ed-exp', 'ed-cortes-pop']) {
    const pop = _edEl(id);
    if (pop && !pop.hidden && !pop.contains(ev.target)
        && !ev.target.closest('[data-pausa], #ed-btn-exportar, #ed-btn-cortes, .cs-menu')) {
      pop.hidden = true;
    }
  }
});

// ═══ Salvar (o servidor recalcula o plano) ═══════════════════════════
function _edSalvo(txt) { _edEl('ed-salvo').textContent = txt; }

function _edSujo() { return !!(ED.salvarTimer || ED.salvando || ED.pendente); }

function _edAgendarSalvar() {
  _edSalvo('Alterações não salvas');
  clearTimeout(ED.salvarTimer);
  ED.salvarTimer = setTimeout(() => { ED.salvarTimer = null; _edSalvarAgora(); }, 600);
}

// Um salvamento por vez. Pedido durante outro: vira o próximo (com o `extra`
// acumulado, ex. {ia:true}) e a promessa devolvida resolve quando ELE terminar.
function _edSalvarAgora(extra = {}) {
  clearTimeout(ED.salvarTimer);
  ED.salvarTimer = null;
  Object.assign(ED.extra, extra);
  if (ED.salvando) {
    ED.pendente = true;
    if (!ED.proxima) ED.proxima = new Promise(res => { ED.resolverProxima = res; });
    return ED.proxima;
  }
  return _edSalvarJa();
}

async function _edSalvarJa() {
  ED.salvando = true;
  _edSalvo('Salvando…');
  const corpo = { ...ED.estado, ...ED.extra };
  ED.extra = {};
  let resultado = null;
  try {
    const r = await fetch(_edApiEd('/plano'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corpo) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || 'O servidor recusou a alteração.');
    if (!ED.pendente && !ED.salvarTimer) {
      // só aplica se nada mudou depois: senão a próxima resposta é a que vale
      _edAplicarPlano(d.plano);
      const hora = new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
      _edSalvo('Salvo às ' + hora);
    }
    resultado = d;
  } catch (e) {
    _edSalvo('Não deu para salvar: ' + (e.message || 'sem conexão') + '. A próxima alteração tenta de novo.');
  } finally {
    ED.salvando = false;
  }
  if (ED.pendente) {
    ED.pendente = false;
    const res = ED.resolverProxima;
    ED.proxima = null; ED.resolverProxima = null;
    const d2 = await _edSalvarJa();
    if (res) res(d2);
    return d2;
  }
  return resultado;
}

async function _edEsperarSalvar() {
  while (_edSujo()) await _edSalvarAgora();
}

window.addEventListener('beforeunload', ev => {
  if (ED.estado && _edSujo()) { ev.preventDefault(); ev.returnValue = ''; }
});

// ═══ Números e linha do tempo ════════════════════════════════════════
function _edNumeros() {
  const p = ED.plano;
  const sai = p.duracao_original - p.duracao_editada;
  _edEl('ed-n-original').textContent = _edMMSS(p.duracao_original);
  _edEl('ed-n-editado').textContent = _edMMSS(p.duracao_editada);
  _edEl('ed-n-cortado').textContent = _edMMSS(sai) + (p.duracao_original ? ` (${Math.round(100 * sai / p.duracao_original)}%)` : '');
}

async function _edOnda() {
  try {
    const r = await fetch(_edApi('/onda?pontos=1500'));
    if (r.ok) { ED.onda = await r.json(); _edDesenharOnda(); }
  } catch { /* sem onda: a linha mostra só os cortes */ }
}

function _edCor(nome) { return getComputedStyle(document.documentElement).getPropertyValue(nome).trim() || '#94a3b8'; }

// A onda e os cortes vão para um canvas guardado (ED.base); a cada quadro do
// vídeo só copia a base e desenha o cursor.
function _edDesenharOnda() {
  const cv = _edEl('ed-onda');
  if (!cv || !ED.plano) return;
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  if (!w || !h) return;
  const base = document.createElement('canvas');
  base.width = w * dpr; base.height = h * dpr;
  const g = base.getContext('2d');
  g.scale(dpr, dpr);
  const dur = ED.plano.duracao_original || 1;
  // cortes: o que fica fora dos trechos mantidos
  g.fillStyle = _edCor('--slate-300');
  let ult = 0;
  for (const [a, b] of ED.keeps) {
    if (a > ult) g.fillRect(ult / dur * w, 0, (a - ult) / dur * w, h);
    ult = Math.max(ult, b);
  }
  if (ult < dur) g.fillRect(ult / dur * w, 0, (dur - ult) / dur * w, h);
  // forma de onda
  if (ED.onda && ED.onda.db.length) {
    const n = ED.onda.db.length;
    g.fillStyle = _edCor('--slate-500');
    for (let i = 0; i < n; i++) {
      const v = Math.max(0, Math.min(1, (ED.onda.db[i] + 60) / 60));
      const bh = Math.max(1, v * (h - 8));
      g.fillRect(i / n * w, (h - bh) / 2, Math.max(1, w / n - 0.5), bh);
    }
  }
  // respiros mantidos
  for (const p of ED.plano.pausas || []) {
    if (p.decisao === 'cortar') continue;
    g.fillStyle = p.decisao === 'manter' ? _edCor('--blue') : _edCor('--warn-accent');
    g.fillRect(p.ini / dur * w, h - 4, Math.max(2, (p.fim - p.ini) / dur * w), 4);
  }
  ED.base = { canvas: base, w, h, dpr, cursor: _edCor('--blue') };
  if (cv.width !== base.width || cv.height !== base.height) { cv.width = base.width; cv.height = base.height; }
  _edCursor();
}

function _edCursor() {
  const cv = _edEl('ed-onda'), b = ED.base;
  if (!cv || !b || !ED.plano) return;
  const g = cv.getContext('2d');
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.drawImage(b.canvas, 0, 0);
  if (ED.midia && isFinite(ED.midia.currentTime)) {
    g.fillStyle = b.cursor;
    g.fillRect((ED.midia.currentTime / (ED.plano.duracao_original || 1) * b.w - 1) * b.dpr, 0, 2 * b.dpr, b.h * b.dpr);
  }
}
window.addEventListener('resize', () => _edDesenharOnda());

function edCliqueLinha(ev) {
  if (!ED.plano || ev.detail === 0) return;          // Enter/Espaço: as setas é que movem
  const r = ev.currentTarget.getBoundingClientRect();
  _edIr(Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)) * ED.plano.duracao_original);
}

document.addEventListener('keydown', ev => {
  if (ev.target?.id !== 'ed-linha-clique' || !ED.midia) return;
  const passo = { ArrowLeft: -5, ArrowRight: 5, PageDown: 30, PageUp: -30 }[ev.key];
  if (ev.key === 'Home') { ev.preventDefault(); _edIr(0); return; }
  if (passo) { ev.preventDefault(); _edIr(ED.midia.currentTime + passo); }
});

// ═══ Prévia: pula os cortes enquanto toca ════════════════════════════
function _edMidia() {
  const video = _edEl('ed-video'), audio = _edEl('ed-audio');
  const usaVideo = ED.plano.tem_video !== false;
  ED.midia = usaVideo ? video : audio;
  video.hidden = !usaVideo;
  audio.hidden = true;
  _edEl('ed-player').classList.toggle('ed-so-audio', !usaVideo);
  const msg = _edEl('ed-player-msg');
  if (!usaVideo) { msg.hidden = false; msg.textContent = 'Arquivo de áudio'; }
  let espera = 2000;
  ED.midia.onerror = () => {
    // a prévia ainda está sendo gerada (o servidor responde 202): tenta de novo,
    // espaçando até 15 s, sem desistir
    msg.hidden = false;
    msg.textContent = 'Gerando a prévia do vídeo… Pode levar alguns minutos em vídeos longos.';
    setTimeout(() => { ED.midia.src = _edApi('/previa') + '?t=' + Date.now(); }, espera);
    espera = Math.min(15000, espera * 1.5);
  };
  if (usaVideo) { msg.hidden = false; msg.textContent = 'Carregando a prévia…'; }
  // com preload="metadata" o loadeddata pode nem disparar: qualquer sinal de
  // que a mídia abriu esconde o aviso
  const pronto = () => { if (usaVideo) msg.hidden = true; espera = 2000; };
  for (const ev of ['loadedmetadata', 'loadeddata', 'canplay', 'playing'])
    ED.midia.addEventListener(ev, pronto);
  ED.midia.onplay = ED.midia.onpause = () => _edBotaoPlay();
  ED.midia.ontimeupdate = () => _edTique();
  ED.midia.src = _edApi('/previa');
  _edLoopFrames();
}

function _edLoopFrames() {
  const m = ED.midia;
  if (!m) return;
  if (m.requestVideoFrameCallback && m === _edEl('ed-video')) {
    const cb = () => { _edTique(); m.requestVideoFrameCallback(cb); };
    m.requestVideoFrameCallback(cb);
  } else {
    const cb = () => { if (!m.paused) _edTique(); requestAnimationFrame(cb); };
    requestAnimationFrame(cb);
  }
}

function _edKeepEm(t) {
  // índice do trecho mantido que contém t, ou -(próximo)-1
  let lo = 0, hi = ED.keeps.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const [a, b] = ED.keeps[mid];
    if (t < a) hi = mid - 1; else if (t >= b) lo = mid + 1; else return mid;
  }
  return -lo - 1;
}

function _edTique() {
  const m = ED.midia;
  if (!m) return;
  const t = m.currentTime;
  if (_edEl('ed-so-editado').checked && !m.paused && ED.keeps.length) {
    const k = _edKeepEm(t + 0.03);         // salta um pouco antes de entrar no corte
    if (k < 0) {
      const prox = -k - 1;
      if (prox < ED.keeps.length) m.currentTime = ED.keeps[prox][0];
      else m.pause();
    }
  }
  _edEl('ed-tempo').textContent = _edMMSS(t) + ' / ' + _edMMSS(ED.plano?.duracao_original);
  _edPalavraAtual(t);
  _edCursor();
}

function _edPalavraAtual(t) {
  const pal = ED.palavras;
  let lo = 0, hi = pal.length - 1, achou = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (pal[mid].ini <= t) { achou = mid; lo = mid + 1; } else hi = mid - 1;
  }
  if (achou === ED.atual) return;
  ED.els[ED.atual]?.classList.remove('ed-w-atual');
  ED.atual = achou;
  const el = ED.els[achou];
  if (el) {
    el.classList.add('ed-w-atual');
    if (!ED.midia.paused) el.scrollIntoView({ block: 'nearest' });
  }
}

function _edIr(t) {
  if (!ED.midia) return;
  ED.midia.currentTime = Math.max(0, t);
  _edTique();
}

function edTocar() {
  const m = ED.midia;
  if (!m) return;
  if (m.paused) {
    if (_edEl('ed-so-editado').checked && _edKeepEm(m.currentTime) < 0) {
      const prox = -_edKeepEm(m.currentTime) - 1;
      m.currentTime = prox < ED.keeps.length ? ED.keeps[prox][0] : (ED.keeps[0] || [0])[0];
    }
    m.play().catch(() => showToast('O navegador não deixou tocar. Clique em Tocar de novo.', 'error'));
  } else m.pause();
}

function edTrocarModoPrevia() { _edTique(); }

function _edBotaoPlay() {
  const tocando = ED.midia && !ED.midia.paused;
  _edEl('ed-play-rot').textContent = tocando ? 'Pausar' : 'Tocar';
  _edEl('ed-play-ico').innerHTML = tocando
    ? '<rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/>'
    : '<polygon points="6 4 20 12 6 20 6 4"/>';
}

// ═══ Teclado ═════════════════════════════════════════════════════════
function _edLigarTeclado() {
  document.addEventListener('keydown', ev => {
    if (!ED.estado) return;
    const alvo = ev.target;
    const digitando = alvo.closest && alvo.closest('input, textarea, select, [contenteditable="true"]');
    const mod = ev.metaKey || ev.ctrlKey;
    if (mod && ev.key.toLowerCase() === 'z' && !digitando) {
      ev.preventDefault();
      ev.shiftKey ? edRefazer() : edDesfazer();
      return;
    }
    if (ev.key === 'Escape') {
      if (document.querySelector('.cs.cs-open')) return;      // o select fecha sozinho
      if (!_edEl('ed-pop').hidden || !_edEl('ed-exp').hidden || !_edEl('ed-cortes-pop').hidden) { edFecharPops(); return; }
      if (ED.sel) { ED.sel = null; _edMarcarSel(); }
      return;
    }
    if (digitando || alvo.closest?.('.ed-pop')) return;
    if ((ev.key === 'Delete' || ev.key === 'Backspace') && ED.sel) {
      ev.preventDefault();
      edApagarSelecao();
      return;
    }
    if (ev.key === ' ' && !alvo.closest?.('button, a')) {
      ev.preventDefault();
      edTocar();
      return;
    }
    if ((ev.key === 'ArrowRight' || ev.key === 'ArrowLeft') && alvo === _edEl('ed-texto') && ED.palavras.length) {
      ev.preventDefault();
      // anda pelas palavras NA ORDEM MOSTRADA (num corte, só as dele)
      const passo = ev.key === 'ArrowRight' ? 1 : -1;
      const atualPos = ED.posDe.get(ED.atual);
      const base = ED.sel ? (passo > 0 ? ED.sel[1] : ED.sel[0]) : (atualPos ?? 0);
      const p = Math.max(0, Math.min(ED.ordem.length - 1, base + passo));
      const i = ED.ordem[p];
      if (i == null) return;
      if (ev.shiftKey && ED.ancora != null) ED.sel = [Math.min(ED.ancora, p), Math.max(ED.ancora, p)];
      else { ED.sel = [p, p]; ED.ancora = p; _edIr(ED.palavras[i].ini); }
      _edMarcarSel();
      document.querySelector(`#ed-texto [data-i="${i}"]`)?.scrollIntoView({ block: 'nearest' });
    }
  });
}

// ═══ Exportar ════════════════════════════════════════════════════════
async function edAbrirExportar() {
  edFecharPops();
  _edEl('ed-exp-todos-rot').hidden = !ED.cortes.length;
  _edEl('ed-exp-todos').checked = false;          // cada abertura começa só com a edição atual
  _edEl('ed-exp-titulo').textContent = ED.corte ? `Exportar o corte ${ED.corte}` : 'Exportar o vídeo editado';
  _edPosicionar(_edEl('ed-exp'), _edEl('ed-btn-exportar'));
  _edEl('ed-exp-ir').focus();
  _edStatusExportar();
}

async function edExportar() {
  const formatos = [...document.querySelectorAll('#ed-exp .ed-exp-formatos input:checked')].map(c => c.value);
  if (!formatos.length) { _edEl('ed-exp-progresso').textContent = 'Marque pelo menos um formato.'; return; }
  _edEl('ed-exp-ir').disabled = true;
  await _edEsperarSalvar();
  try {
    const todos = _edEl('ed-exp-todos')?.checked && ED.cortes.length;
    const r = todos
      ? await fetch(_edApi('/cortes/exportar'), {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ formatos, ids: ED.cortes.map(c => c.id) }) })
      : await fetch(_edApiEd('/exportar'), {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ formatos }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || 'O servidor recusou.');
    _edStatusExportar();
  } catch (e) {
    _edEl('ed-exp-progresso').textContent = 'Não deu para exportar: ' + e.message;
    _edEl('ed-exp-ir').disabled = false;
  }
}

async function edCancelarExportar() {
  await fetch(_edApi('/exportar/cancelar'), { method: 'POST' }).catch(() => {});
}

async function _edStatusExportar() {
  clearTimeout(ED.expTimer);
  let d;
  try { d = await (await fetch(_edApi('/exportar'))).json(); } catch { return; }
  const prog = _edEl('ed-exp-progresso');
  const exportando = d.estado === 'exportando';
  _edEl('ed-exp-ir').disabled = exportando;
  _edEl('ed-exp-cancelar').hidden = !exportando;
  if (exportando) {
    const p = d.progresso || 0;
    prog.innerHTML = `<span>${esc(d.etapa || 'Exportando')} · ${Math.round(p * 100)}%</span>
      <div class="ed-barra" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(p * 100)}" aria-label="Exportação"><span style="transform:scaleX(${p.toFixed(3)})"></span></div>`;
    ED.expTimer = setTimeout(_edStatusExportar, 1500);
  } else if (d.estado === 'pronto') {
    const probs = (d.problemas || []).map(p => `<span>⚠ ${esc(p.arquivo)}: ${esc(p.detalhe || p.tipo)}</span>`).join('');
    prog.innerHTML = '<span>Pronto. Os arquivos estão abaixo.</span>' + probs;
  } else if (d.estado === 'erro') {
    prog.textContent = d.erro || 'A exportação falhou.';
  } else if (d.estado === 'cancelado') {
    prog.textContent = 'Exportação cancelada.';
  } else prog.textContent = '';
  _edEl('ed-exp-arquivos').innerHTML = (d.disponiveis || []).map(n =>
    `<li><a href="${_edApi('/arquivo/' + encodeURIComponent(n))}" download>${esc(n)}</a></li>`).join('');
}


// ═══ Cortes virais ═══════════════════════════════════════════════════
function _edUrlCorte() {
  const u = new URL(location.href);
  if (ED.corte) u.searchParams.set('corte', ED.corte); else u.searchParams.delete('corte');
  history.replaceState(null, '', u);
}

async function _edCarregarCortes() {
  try {
    const d = await (await fetch(_edApi('/cortes'))).json();
    ED.cortes = d.cortes || [];
  } catch { ED.cortes = []; }
  _edListaCortes();
  _edCorteInfo();
  if (ED.corte) _edRenderTexto();
}

function _edListaCortes() {
  const sel = _edEl('ed-edicao');
  const dur = c => _edMMSS(c.duracao_bruta);
  sel.innerHTML = '<option value="">Vídeo inteiro</option>' + ED.cortes.map(c =>
    `<option value="${c.id}">Corte ${c.id} · ${esc(c.titulo)} · ${dur(c)} · ${esc(c.tier)}</option>`).join('');
  sel.value = ED.corte ? String(ED.corte) : '';
  sel.closest('.cs') ? sel.parentElement.replaceWith(sel) : null;   // refaz o select custom com as opções novas
  sel.removeAttribute('data-cs'); sel.classList.remove('cs-native'); sel.tabIndex = 0;
  if (typeof enhanceSelects === 'function') enhanceSelects(sel.parentElement);
}

function _edCorteInfo() {
  const box = _edEl('ed-corte-info');
  const c = ED.corte ? ED.cortes.find(x => x.id === ED.corte) : null;
  if (!c) { box.hidden = true; box.innerHTML = ''; return; }
  const efeito = { curiosidade: 'curiosidade', posicionamento: 'força a se posicionar', inversao: 'inverte a ideia', permissao: 'permissão para sentir' };
  box.hidden = false;
  box.innerHTML = `
    <div class="ed-corte-topo">
      <strong>${esc(c.titulo)}</strong>
      <span class="ed-tier ed-tier-${esc(c.tier)}">Nível ${esc(c.tier)} · ${c.nota_obrigatoria}/8 + ${c.nota_extra}/7</span>
      <span>${c.costuras ? c.costuras + (c.costuras > 1 ? ' emendas' : ' emenda') : 'Bloco contínuo'}</span>
    </div>
    <dl>
      <dt>Gancho</dt><dd>“${esc(c.gancho)}” <small>(${esc(efeito[c.efeito_gancho] || c.efeito_gancho)})</small></dd>
      <dt>Fecha com</dt><dd>“${esc(c.fechamento)}”</dd>
      <dt>Dor</dt><dd>${esc(c.dor)}</dd>
      ${c.texto_tela ? `<dt>Texto na tela</dt><dd>${esc(c.texto_tela)}</dd>` : ''}
      <dt>Por quê</dt><dd>${esc(c.motivo)}</dd>
      <dt>Legenda</dt><dd id="ed-legenda-corte">${esc(c.legenda)}${(c.hashtags || []).length ? '<br>' + c.hashtags.map(h => '#' + esc(h.replace(/^#/, ''))).join(' ') : ''}</dd>
    </dl>
    <div class="ed-corte-acoes">
      <button type="button" class="btn btn-sm" onclick="edCopiarLegenda()">Copiar legenda</button>
      <button type="button" class="btn btn-sm" onclick="edDescartarCorte()">Descartar este corte</button>
    </div>`;
}

async function edTrocarEdicao(v) {
  const novo = v ? Number(v) : null;
  if (novo === ED.corte) return;
  await _edEsperarSalvar();
  ED.corte = novo;
  ED.hist = []; ED.fut = []; ED.sel = null; ED.ancora = null;
  _edBotoesHist();
  _edUrlCorte();
  _edCorteInfo();
  await _edCarregarPlano();
  if (ED.keeps.length) _edIr(ED.keeps[0][0]);
}

function edAbrirCortes() {
  edFecharPops();
  _edEl('ed-cortes-progresso').textContent = ED.cortes.length
    ? `Já há ${ED.cortes.length} cortes. Pedir de novo substitui os cortes e as edições deles.` : '';
  _edPosicionar(_edEl('ed-cortes-pop'), _edEl('ed-btn-cortes'));
  _edEl('ed-cortes-ir').focus();
}

async function edSugerirCortes() {
  const ir = _edEl('ed-cortes-ir'), prog = _edEl('ed-cortes-progresso');
  ir.disabled = true;
  const t0 = Date.now();
  const tic = setInterval(() => {
    prog.textContent = `Lendo a transcrição e escolhendo os trechos… ${Math.round((Date.now() - t0) / 1000)} s (costuma levar de 30 s a 2 min)`;
  }, 1000);
  try {
    const r = await fetch(_edApi('/cortes'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ quantidade: Number(_edEl('ed-cortes-qtd').value),
                             contexto: _edEl('ed-cortes-contexto').value }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || 'A análise falhou.');
    ED.cortes = d.cortes || [];
    const n = ED.cortes.length;
    prog.textContent = n
      ? `${n} ${n > 1 ? 'cortes sugeridos' : 'corte sugerido'}. Escolha em “Edição”.` + (d.avisos?.length ? ' ' + d.avisos.join(' ') : '')
      : 'Nenhum corte forte neste material. ' + (d.observacao || '');
    if (ED.corte) { ED.corte = null; _edUrlCorte(); await _edCarregarPlano(); }
    _edListaCortes();
    _edCorteInfo();
  } catch (e) {
    prog.textContent = 'Não deu para sugerir: ' + e.message;
  } finally {
    clearInterval(tic);
    ir.disabled = false;
  }
}

async function edDescartarCorte() {
  const c = ED.cortes.find(x => x.id === ED.corte);
  if (!c) return;
  const ok = await showConfirm({ title: `Descartar o corte ${c.id}?`,
    message: `“${c.titulo}” e as edições feitas nele saem da lista. O vídeo original não muda.`,
    confirmText: 'Descartar corte', cancelText: 'Manter corte', danger: true });
  if (!ok) return;
  try {
    const r = await fetch(_edApi('/cortes/' + c.id), { method: 'DELETE' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || '');
    ED.cortes = d.cortes || [];
    await edTrocarEdicao('');
    _edListaCortes();
    showToast('Corte descartado.', 'success');
  } catch (e) { showToast('Não deu para descartar: ' + (e.message || 'erro de rede'), 'error'); }
}

async function edCopiarLegenda() {
  const c = ED.cortes.find(x => x.id === ED.corte);
  if (!c) return;
  const texto = c.legenda + ((c.hashtags || []).length ? '\n\n' + c.hashtags.map(h => '#' + h.replace(/^#/, '')).join(' ') : '');
  try { await navigator.clipboard.writeText(texto); showToast('Legenda copiada.', 'success'); }
  catch { showToast('O navegador não deixou copiar. Selecione o texto e copie.', 'error'); }
}
