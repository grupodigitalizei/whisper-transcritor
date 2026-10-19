// ═══════════════════════════════════════════════════════════════
//  ADMIN > USUÁRIOS — contas, módulos, convites, sessões e auditoria
// ═══════════════════════════════════════════════════════════════
// Tela só do administrador. Quem decide é o servidor: o menu esconde, o
// middleware redireciona a equipe e /api/contas/admin/* responde 403 (não
// admin) ou 409 precisa_2fa (admin sem verificação em duas etapas). Aqui só
// se mostra o que veio e se explica o caminho quando a resposta é "não".
//
// Dados: GET /api/contas/admin/usuarios → {usuarios, modulos, email_configurado, eu}.
// Todo texto vindo do servidor ou digitado por alguém passa por esc() antes de
// virar HTML (nome é texto livre). Nenhum link de convite ou de senha passa por
// esta tela: sem e-mail configurado, o link sai só pela CLI, no terminal do
// servidor (contrato §7.4).
//
// Nomes de topo com "Usuario(s)"/"_usr": common.js e esta página dividem o
// escopo global (tests/test_paginas.py barra repetição).

let _usrDados = null;         // última resposta de GET /api/contas/admin/usuarios
let _usrAlvo = null;          // usuário do modal aberto (módulos, 2FA, remover)
let _usrAud = { itens: [], proximo: null, carregada: false, ocupado: false };
// Geração da lista da auditoria: cada `carregarAuditoria` começa uma nova. A
// resposta de um GET de geração anterior (aba reaberta antes de ele voltar) é
// descartada — senão ela entrava na lista NOVA e a 1ª página aparecia duas vezes.
let _usrAudGeracao = 0;
let _usrOcupado = false;
// De onde veio a frase do topo (#usr-msg): 'usuarios' ou 'auditoria' (erro de
// carga daquela aba) ou 'acao' (resultado de "Novo usuário"). A frase de erro de
// carga some quando aquela carga dá certo ou quando se troca de aba; a de ação,
// quando começa outra ação. Antes, nada a apagava e ela contradizia a tabela.
let _usrMsgDe = '';

const _USR_CONVITE = {
  nenhum:   { texto: '—',        classe: '' },
  enviado:  { texto: 'Enviado',  classe: ' is-wait' },
  expirado: { texto: 'Expirado', classe: ' is-off' },
  falhou:   { texto: 'Falhou',   classe: ' is-off' },
  aceito:   { texto: 'Aceito',   classe: ' is-on' },
};

const _USR_SEM_EMAIL = 'O e-mail não está configurado neste servidor: gere o link no terminal: '
  + './venv/bin/python -m contas.cli convite <e-mail>';

// Ícones do menu de ações (miolo de SVG 24x24, como _DIALOG_ICONS do common.js).
const _USR_ICONES = {
  nome:    '<path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/>',
  modulos: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/>',
  admin:   '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
  ativo:   '<circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/>',
  convite: '<path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><polyline points="22,6 12,13 2,6"/>',
  sessoes: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>',
  dois:    '<rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/>',
  remover: '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/>',
};

// ── utilidades ─────────────────────────────────────────────────
function _usrEl(id) { return document.getElementById(id); }
// O e-mail como argumento de shell, igual ao shlex.quote do Python: o texto vira
// comando para COLAR no terminal do servidor, e o servidor aceita ';', '$', '<'
// no e-mail (só barra espaço). Cru, `a@b.co;sh<<<...` rodaria o que vem depois.
function _usrShellArg(s) {
  const t = String(s == null ? '' : s);
  if (t && /^[\w@%+=:,.\/-]+$/.test(t)) return t;
  return "'" + t.replace(/'/g, "'\"'\"'") + "'";
}
function _usrCmdConvite(email) {
  return './venv/bin/python -m contas.cli convite ' + _usrShellArg(email);
}
// Tamanho do nome como o servidor conta (contas/usuarios._limpa_nome): pontos de
// código, com os espaços colapsados. `.length` conta UTF-16 — um emoji valia 2.
const _usrTamNome = (s) => Array.from(String(s || '').split(/\s+/).filter(Boolean).join(' ')).length;

function _usrMsg(id, texto, tipo) {
  const el = _usrEl(id);
  if (!el) return;
  el.textContent = texto || '';
  el.className = 'pub-msg' + (texto ? ' is-' + (tipo || 'ok') : '');
}

function _usrMsgTopo(texto, tipo, de) {
  _usrMsg('usr-msg', texto, tipo);
  _usrMsgDe = texto ? (de || 'acao') : '';
}

// Sem `de`: apaga qualquer frase do topo. Com `de`: só a que veio dali.
function _usrLimparMsgTopo(de) {
  if (!de || _usrMsgDe === de) _usrMsgTopo('', '', '');
}

// Devolve {ok, status, data}; nunca levanta. 401 = sessão acabou → login.
async function _usrApi(metodo, url, corpo) {
  const opts = { method: metodo, cache: 'no-store' };
  if (corpo !== undefined) {
    opts.headers = { 'Content-Type': 'application/json' };
    opts.body = JSON.stringify(corpo);
  }
  try {
    const r = await fetch(url, opts);
    const d = await r.json().catch(() => ({}));
    if (r.status === 401) window.location.replace('/login');
    return { ok: r.ok, status: r.status, data: d || {} };
  } catch {
    return { ok: false, status: 0, data: { detail: 'Erro de rede. Confira a conexão e tente de novo.' } };
  }
}

function _usrErro(r, alternativa) {
  return (r && r.data && typeof r.data.detail === 'string' && r.data.detail) || alternativa;
}

// 403/409 de QUALQUER chamada desta tela viram o estado vazio com a explicação
// do servidor (ex.: o 2FA do admin foi desligado em outra aba no meio do uso).
function _usrTratarBloqueio(r) {
  if (r.status === 409 && r.data && r.data.precisa_2fa) {
    _usrMostrarBloqueio('Ative a verificação em duas etapas',
      _usrErro(r, 'Ative a verificação em duas etapas em Minha conta para administrar usuários.'), true);
    return true;
  }
  if (r.status === 403 && !String(r.data.detail || '').includes('CSRF')) {
    _usrMostrarBloqueio('Sem acesso', _usrErro(r, 'Apenas o administrador pode fazer isso.'), false);
    return true;
  }
  return false;
}

function _usrMostrarBloqueio(titulo, texto, comBotao) {
  _usrEl('usr-bloqueio-titulo').textContent = titulo;
  _usrEl('usr-bloqueio-texto').textContent = texto;
  _usrEl('usr-bloqueio-acao').hidden = !comBotao;
  _usrEl('usr-bloqueio').hidden = false;
  _usrEl('usr-topo').hidden = true;
  _usrEl('usr-painel-lista').hidden = true;
  _usrEl('usr-painel-auditoria').hidden = true;
  _usrMsgTopo('', '', '');
  for (const id of ['usr-novo-overlay', 'usr-modulos-overlay', 'usr-senha-overlay', 'usr-remover-overlay']) {
    if (_usrEl(id) && _usrEl(id).classList.contains('open')) fecharModalUsuarios(id);
  }
  if (comBotao) setTimeout(() => _usrEl('usr-bloqueio-acao').focus(), 30);
}

function _usrQuando(ts) {
  if (!ts) return 'nunca';
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
}

function _usrRotulo(u) { return (u && (u.nome || u.email)) || ''; }

function _usrPorId(id) {
  const lista = (_usrDados && _usrDados.usuarios) || [];
  return lista.find(u => String(u.id) === String(id)) || null;
}

function _usrCatalogo() { return (_usrDados && Array.isArray(_usrDados.modulos)) ? _usrDados.modulos : []; }

function alternarSenhaUsuarios(btn) {
  const campo = _usrEl(btn.getAttribute('aria-controls'));
  if (!campo) return;
  const mostrar = campo.type === 'password';
  campo.type = mostrar ? 'text' : 'password';
  btn.setAttribute('aria-label', mostrar ? 'Ocultar senha' : 'Mostrar senha');
  btn.title = mostrar ? 'Ocultar senha' : 'Mostrar senha';
  btn.classList.toggle('is-on', mostrar);
}

// ── modais ─────────────────────────────────────────────────────
function _usrAbrirModal(id, focoId) {
  const ov = _usrEl(id);
  if (!ov) return;
  ov.classList.add('open');
  document.body.style.overflow = 'hidden';
  attachFocusTrap(id);
  setTimeout(() => { const f = _usrEl(focoId); if (f) f.focus(); }, 60);
}

function fecharModalUsuarios(id) {
  const ov = _usrEl(id);
  if (!ov || !ov.classList.contains('open')) return;
  ov.classList.remove('open');
  document.body.style.overflow = '';
  // Senha digitada não fica esperando no DOM do modal fechado.
  ov.querySelectorAll('input[type="password"], .ct-input-senha').forEach(c => { c.value = ''; c.type = 'password'; });
  ov.querySelectorAll('.login-eye.is-on').forEach(b => {
    b.classList.remove('is-on'); b.setAttribute('aria-label', 'Mostrar senha'); b.title = 'Mostrar senha';
  });
  detachFocusTrap(id);
  _usrAlvo = null;
}

function teclaModalUsuarios(ev, id) {
  if (ev.key !== 'Escape') return;
  ev.stopPropagation();
  fecharModalUsuarios(id);
}

// ── abas (Usuários | Auditoria) ────────────────────────────────
function abrirAbaUsuarios(aba) {
  const lista = aba !== 'auditoria';
  const tL = _usrEl('usr-tab-lista');
  const tA = _usrEl('usr-tab-auditoria');
  tL.setAttribute('aria-selected', String(lista)); tL.tabIndex = lista ? 0 : -1;
  tA.setAttribute('aria-selected', String(!lista)); tA.tabIndex = lista ? -1 : 0;
  _usrEl('usr-painel-lista').hidden = !lista;
  _usrEl('usr-painel-auditoria').hidden = lista;
  // O erro de carga da OUTRA aba não fala desta.
  _usrLimparMsgTopo(lista ? 'auditoria' : 'usuarios');
  if (!lista && !_usrAud.carregada) carregarAuditoria();
}

function teclaAbaUsuarios(ev) {
  const ordem = ['usr-tab-lista', 'usr-tab-auditoria'];
  const i = ordem.indexOf(ev.currentTarget.id);
  let j = null;
  if (ev.key === 'ArrowRight') j = (i + 1) % ordem.length;
  else if (ev.key === 'ArrowLeft') j = (i - 1 + ordem.length) % ordem.length;
  else if (ev.key === 'Home') j = 0;
  else if (ev.key === 'End') j = ordem.length - 1;
  if (j === null) return;
  ev.preventDefault();
  abrirAbaUsuarios(j === 1 ? 'auditoria' : 'lista');
  _usrEl(ordem[j]).focus();
}

// ── lista ──────────────────────────────────────────────────────
// `focoUid`: a linha em que a ação aconteceu. Redesenhar a tabela destrói o
// botão "Ações" que abriu o fluxo — e para onde o diálogo devolveu o foco —,
// então o foco caía no <body> e quem usa teclado ou leitor de tela voltava ao
// topo da página a cada ação. Com `focoUid`, o foco vai para o "Ações" da
// mesma linha; se ela sumiu (conta removida), para o título "Contas".
async function carregarUsuarios(focoUid) {
  const r = await _usrApi('GET', '/api/contas/admin/usuarios');
  if (r.status === 401) return;
  if (!r.ok) {
    if (_usrTratarBloqueio(r)) return;
    _usrEl('usr-corpo').innerHTML = '';
    _usrMsgTopo(_usrErro(r, 'Não foi possível carregar os usuários.'), 'error', 'usuarios');
    return;
  }
  _usrLimparMsgTopo('usuarios');
  _usrDados = r.data || {};
  // Toda ação da lista termina aqui: a auditoria já lida ficou velha (sem a
  // linha do que acabou de ser feito) e é relida ao abrir a aba de novo.
  _usrAud.carregada = false;
  _usrEl('usr-bloqueio').hidden = true;
  _usrEl('usr-topo').hidden = false;
  if (_usrEl('usr-tab-lista').getAttribute('aria-selected') === 'true') _usrEl('usr-painel-lista').hidden = false;
  _usrEl('usr-novo-btn').disabled = false;
  _usrEl('usr-sem-email').hidden = !!_usrDados.email_configurado;
  _usrRenderLista();
  if (focoUid !== undefined && focoUid !== null) _usrFocarLinha(focoUid);
}

function _usrFocarLinha(uid) {
  const alvo = String(uid);
  const botao = Array.from(document.querySelectorAll('#usr-corpo button[data-uid]'))
    .find(b => b.dataset.uid === alvo);
  if (botao) { botao.focus(); return; }
  const titulo = _usrEl('usr-titulo-contas');
  if (titulo) titulo.focus();
}

function _usrCelula(rotulo, html, classe) {
  return `<td data-rotulo="${esc(rotulo)}"${classe ? ` class="${classe}"` : ''}>${html}</td>`;
}

function _usrRenderLista() {
  const corpo = _usrEl('usr-corpo');
  const lista = (_usrDados && Array.isArray(_usrDados.usuarios)) ? _usrDados.usuarios : [];
  const eu = _usrDados ? _usrDados.eu : null;
  const cont = _usrEl('usr-contagem');
  if (cont) cont.textContent = lista.length ? `(${lista.length})` : '';
  if (!lista.length) {
    corpo.innerHTML = '<tr><td colspan="8"><div class="subs-empty"><div class="subs-empty-title">Nenhuma conta ainda</div>'
      + '<p class="subs-empty-text">Clique em Novo usuário para criar a primeira conta da equipe.</p></div></td></tr>';
    return;
  }
  corpo.innerHTML = lista.map(u => {
    const ehEu = String(u.id) === String(eu);
    const conv = (u.convite && u.convite.estado) || 'nenhum';
    let cv = _USR_CONVITE[conv] || _USR_CONVITE.nenhum;
    let cvTexto = cv.texto;
    if (conv === 'nenhum' && !u.tem_senha) cvTexto = 'Sem senha ainda';
    if (conv === 'enviado' && u.convite && u.convite.enviado_em) cvTexto = `Enviado ${_usrQuando(u.convite.enviado_em)}`;
    // O motivo da falha fica VISÍVEL, abaixo da pílula: num title ele não
    // aparecia no toque nem pelo teclado, e o leitor de tela não o lia.
    const cvMotivo = conv === 'falhou' && u.convite && u.convite.ultimo_erro
      ? `<div class="usr-email usr-conv-motivo">${esc(u.convite.ultimo_erro)}</div>` : '';
    const pessoa = `<div class="usr-nome">${esc(u.nome || 'Sem nome')}${ehEu ? '<span class="usr-eu">(você)</span>' : ''}</div>`
      + `<div class="usr-email">${esc(u.email || '')}</div>`;
    return `<tr class="${u.ativo ? '' : 'is-inativo'}">
      ${_usrCelula('Pessoa', pessoa, 'usr-col-pessoa')}
      ${_usrCelula('Papel', `<span class="integ-pill${u.is_admin ? ' is-on' : ''}">${u.is_admin ? 'Administrador' : 'Equipe'}</span>`)}
      ${_usrCelula('Situação', `<span class="integ-pill${u.ativo ? ' is-on' : ' is-off'}">${u.ativo ? 'Ativa' : 'Desativada'}</span>`)}
      ${_usrCelula('2FA', u.totp_ativo ? '<span class="integ-pill is-on">Ativa</span>' : '<span class="integ-pill">Desligada</span>')}
      ${_usrCelula('Convite', `<span class="integ-pill${cv.classe}">${esc(cvTexto)}</span>${cvMotivo}`)}
      ${_usrCelula('Último login', esc(_usrQuando(u.ultimo_login_em)))}
      ${_usrCelula('Sessões', esc(String(Number(u.sessoes_ativas || 0))))}
      ${_usrCelula('Ações', `<button type="button" class="btn btn-ghost" data-uid="${esc(String(u.id))}"
          aria-label="Ações para ${esc(_usrRotulo(u))}" aria-haspopup="dialog" onclick="acoesUsuario(this)">Ações</button>`)}
    </tr>`;
  }).join('');
}

// ── ações por linha ────────────────────────────────────────────
// Menu em diálogo (showChoice do common.js) em vez de dropdown: no celular é
// uma folha de botões grandes, e cada item já diz o que acontece.
async function acoesUsuario(btn) {
  const u = _usrPorId(btn && btn.dataset ? btn.dataset.uid : '');
  if (!u) return;
  if (_usrOcupado) {
    // Antes voltava calado: o admin achava que o clique não pegou.
    showToast('Aguarde: a ação anterior ainda está em andamento.', '');
    return;
  }
  const ehEu = String(u.id) === String(_usrDados.eu);
  const opcoes = [];
  opcoes.push({ value: 'nome', label: 'Editar nome', icon: _USR_ICONES.nome });
  if (!u.is_admin) {
    const n = Array.isArray(u.modulos) ? u.modulos.length : 0;
    opcoes.push({ value: 'modulos', label: 'Editar módulos', icon: _USR_ICONES.modulos,
      description: n === 1 ? '1 módulo liberado' : `${n} módulos liberados` });
  }
  if (!ehEu) {
    opcoes.push(u.is_admin
      ? { value: 'admin', label: 'Remover administrador', icon: _USR_ICONES.admin, description: 'Passa a ser da equipe' }
      : { value: 'admin', label: 'Tornar administrador', icon: _USR_ICONES.admin, description: 'Vê e administra tudo' });
    opcoes.push(u.ativo
      ? { value: 'ativo', label: 'Desativar conta', icon: _USR_ICONES.ativo, danger: true, description: 'Não entra mais; as sessões caem agora' }
      : { value: 'ativo', label: 'Reativar conta', icon: _USR_ICONES.ativo, description: 'Volta a poder entrar' });
  }
  if (!u.tem_senha) {
    const jaFoi = u.convite && u.convite.estado && u.convite.estado !== 'nenhum';
    opcoes.push({ value: 'convite', label: jaFoi ? 'Reenviar convite' : 'Enviar convite', icon: _USR_ICONES.convite,
      description: _usrDados.email_configurado ? 'Por e-mail, com link para criar a senha' : 'E-mail não configurado: link pelo terminal' });
  }
  if (Number(u.sessoes_ativas || 0) > 0 && !ehEu) {
    opcoes.push({ value: 'sessoes', label: 'Encerrar sessões', icon: _USR_ICONES.sessoes,
      description: `${u.sessoes_ativas} ${Number(u.sessoes_ativas) === 1 ? 'sessão ativa' : 'sessões ativas'}` });
  }
  // De administrador, não: o servidor recusa (o resgate de admin é pelo terminal).
  if (u.totp_ativo && !ehEu && !u.is_admin && !u.ex_admin_recente) {
    opcoes.push({ value: 'dois', label: 'Desligar verificação em duas etapas', icon: _USR_ICONES.dois, danger: true,
      description: 'Para quem perdeu o telefone e os códigos' });
  }
  // Conta de administrador não se remove direto (o servidor recusa): primeiro
  // "Remover administrador", que é reversível e fica na auditoria.
  if (!ehEu && !u.is_admin) opcoes.push({ value: 'remover', label: 'Remover conta', icon: _USR_ICONES.remover, danger: true });

  const escolha = await showChoice({
    title: _usrRotulo(u),
    message: ehEu ? 'Esta é a sua conta. Senha, 2FA e sessões próprias ficam em Minha conta.' : (u.email || ''),
    choices: opcoes,
    iconKind: 'edit',
  });
  if (!escolha) return;
  // Outra ação começou: o resultado da anterior (ex.: "o convite não saiu")
  // deixa de valer — o toast e a tabela relida dizem o que vale agora.
  _usrLimparMsgTopo();
  if (escolha === 'nome') return _usrEditarNome(u);
  if (escolha === 'modulos') return _usrAbrirModulos(u);
  if (escolha === 'admin') return _usrAlternarAdmin(u);
  if (escolha === 'ativo') return _usrAlternarAtivo(u);
  if (escolha === 'convite') return _usrConvite(u);
  if (escolha === 'sessoes') return _usrEncerrarSessoes(u);
  if (escolha === 'dois') return _usrAbrirDesligar2fa(u);
  if (escolha === 'remover') return _usrAbrirRemover(u);
}

// Depois de qualquer ação, a linha é relida do servidor (sessões, convite e
// 2FA mudam como efeito colateral — desativar derruba sessões, por exemplo).
async function _usrDepois(r, textoOk, focoUid) {
  if (!r.ok) {
    if (_usrTratarBloqueio(r)) return false;
    showToast(_usrErro(r, 'Não foi possível concluir.'), 'error');
    // 400 pedindo senha numa ação que a tela achava que não pedia: outro admin mudou o papel
    // desta conta — relê a lista para o próximo clique abrir o pedido de senha
    if (r.status === 400) { await carregarUsuarios(focoUid); return false; }
    // 404: a conta (ou a sessão) sumiu — removida por outro admin, por
    // exemplo. Relê a lista, senão a linha velha ficava na tabela e cada
    // clique dava o mesmo erro.
    if (r.status === 404) await carregarUsuarios(focoUid);
    return false;
  }
  if (textoOk) showToast(textoOk, 'success');
  await carregarUsuarios(focoUid);
  return true;
}

async function _usrPatch(u, corpo) {
  return _usrApi('PATCH', `/api/contas/admin/usuarios/${encodeURIComponent(u.id)}`, corpo);
}

async function _usrEditarNome(u) {
  const nome = await showPrompt({
    title: 'Editar nome',
    message: u.email || '',
    initialValue: u.nome || '',
    placeholder: 'Nome da pessoa',
    confirmText: 'Salvar',
    validator: (v) => (_usrTamNome(v) > 120 ? 'O nome pode ter até 120 caracteres.' : null),
  });
  if (nome === null) return;
  const r = await _usrPatch(u, { nome: String(nome).trim() });
  // O próprio admin trocou o nome: a caixa de sessão da barra lateral muda
  // junto, como em Minha conta (sem esperar a próxima página).
  if (r.ok && _usrDados && u.id === _usrDados.eu) _usrAtualizarCaixaSessao(r.data && r.data.usuario);
  await _usrDepois(r, 'Nome salvo.', u.id);
}

function _usrAtualizarCaixaSessao(usuario) {
  if (!usuario) return;
  if (typeof _me === 'object' && _me) _me.usuario = usuario;
  const avatar = _usrEl('session-avatar');
  const role = _usrEl('session-role');
  if (avatar && usuario.iniciais) avatar.textContent = usuario.iniciais;
  if (role) role.textContent = usuario.nome || usuario.email || '';
}

// D1: quem deixa de ser admin perde as chaves de API que criou (o servidor revoga).
function _usrAvisoChaves(u) {
  const n = Number(u.chaves_api_ativas || 0);
  if (!u.is_admin || !n) return '';
  return n === 1 ? ' A chave de API criada por esta conta será revogada (os programas que a usam param).'
    : ` As ${n} chaves de API criadas por esta conta serão revogadas (os programas que as usam param).`;
}

async function _usrAlternarAdmin(u) {
  const tornar = !u.is_admin;
  const ok = await showConfirm({
    title: tornar ? 'Tornar administrador' : 'Remover administrador',
    message: tornar
      ? `${_usrRotulo(u)} passa a ver e administrar tudo, inclusive esta tela e o acervo privado. `
        + (_usrDados && _usrDados.admin_exige_2fa === false ? ''
          : 'Para gerenciar usuários, vai precisar ativar a verificação em duas etapas.')
      : `${_usrRotulo(u)} volta a ser da equipe: vê só os módulos liberados e, no acervo, só o que é Público. `
        + 'Se a conta não tiver módulos guardados de antes, recebe o padrão de uma conta nova da equipe; '
        + 'ajuste depois em Editar módulos.' + _usrAvisoChaves(u),
    confirmText: tornar ? 'Tornar administrador' : 'Remover administrador',
    danger: !tornar,
  });
  if (!ok) return;
  _usrPedirSenha({
    titulo: tornar ? 'Tornar administrador' : 'Remover administrador',
    texto: tornar ? `${_usrRotulo(u)} passa a administrar tudo.` : `${_usrRotulo(u)} deixa de ser administrador.`,
    botao: tornar ? 'Tornar administrador' : 'Remover administrador',
    perigo: !tornar,
    erroPadrao: 'Não foi possível mudar o papel.', alvoId: u.id,
    executar: (senha) => _usrPatch(u, { is_admin: tornar, senha }),
    aoConcluir: () => _usrDepois({ ok: true },
      tornar ? `${_usrRotulo(u)} agora é administrador.` : `${_usrRotulo(u)} agora é da equipe.`, u.id),
  });
}

async function _usrAlternarAtivo(u) {
  const desativar = !!u.ativo;
  const ok = await showConfirm({
    title: desativar ? 'Desativar conta' : 'Reativar conta',
    // Quem nunca criou a senha não tem "a senha que já tinha": desativar matou
    // o link do convite, e o admin precisa mandar outro.
    message: desativar
      ? `${_usrRotulo(u)} não consegue mais entrar, e as sessões abertas caem agora. A conta e o histórico ficam guardados; dá para reativar depois.`
        + (u.tem_senha ? '' : ' O link do convite deixa de valer.') + _usrAvisoChaves(u)
      : (u.tem_senha
        ? `${_usrRotulo(u)} volta a poder entrar com a senha que já tinha.`
        : `${_usrRotulo(u)} ainda não criou a senha, e o convite anterior deixou de valer quando a conta foi desativada. Depois de reativar, reenvie o convite pelo menu Ações.`),
    confirmText: desativar ? 'Desativar' : 'Reativar',
    danger: desativar,
  });
  if (!ok) return;
  if (!desativar && u.is_admin) {
    _usrPedirSenha({
      titulo: 'Reativar administrador',
      texto: `${_usrRotulo(u)} volta a entrar como administrador.`,
      botao: 'Reativar', perigo: false,
      erroPadrao: 'Não foi possível reativar.', alvoId: u.id,
      executar: (senha) => _usrPatch(u, { ativo: true, senha }),
      aoConcluir: () => _usrDepois({ ok: true }, u.tem_senha ? 'Conta reativada.'
        : 'Conta reativada. Reenvie o convite pelo menu Ações.', u.id),
    });
    return;
  }
  if (desativar && u.is_admin) {
    _usrPedirSenha({
      titulo: 'Desativar administrador',
      texto: `${_usrRotulo(u)} não entra mais e as sessões caem agora.`,
      botao: 'Desativar',
      erroPadrao: 'Não foi possível desativar.', alvoId: u.id,
      executar: (senha) => _usrPatch(u, { ativo: false, senha }),
      aoConcluir: () => _usrDepois({ ok: true }, 'Conta desativada. As sessões dela foram encerradas.', u.id),
    });
    return;
  }
  await _usrDepois(await _usrPatch(u, { ativo: !desativar }),
    desativar ? 'Conta desativada. As sessões dela foram encerradas.'
      : (u.tem_senha ? 'Conta reativada.' : 'Conta reativada. Reenvie o convite pelo menu Ações.'), u.id);
}

// O botão "Ações" da linha desta conta (ou null).
function _usrBotaoAcoes(uid) {
  const botoes = document.querySelectorAll ? document.querySelectorAll('button[data-uid]') : [];
  for (const b of Array.from(botoes || [])) {
    const v = (b.dataset && b.dataset.uid !== undefined) ? b.dataset.uid : b.getAttribute('data-uid');
    if (String(v) === String(uid)) return b;
  }
  return null;
}

async function _usrConvite(u) {
  if (!_usrDados.email_configurado) {
    await showAlert({
      title: 'E-mail não configurado',
      message: `Este servidor não manda e-mail. Gere o link no terminal do servidor e entregue à pessoa pelo canal de sempre: ${_usrCmdConvite(u.email)}`,
      iconKind: 'info',
    });
    return;
  }
  // O e-mail sai na própria requisição: com o Resend lento (2 tentativas de
  // até 10 s para conectar e 10 s para ler) leva perto de 40 s. O botão da
  // linha diz que está enviando, e há um aviso logo de cara.
  const botao = _usrBotaoAcoes(u.id);
  if (botao) { botao.disabled = true; botao.textContent = 'Enviando…'; botao.setAttribute('aria-busy', 'true'); }
  showToast(`Enviando o convite para ${u.email}… pode levar alguns segundos.`, '');
  _usrOcupado = true;
  let r;
  try {
    r = await _usrApi('POST', `/api/contas/admin/usuarios/${encodeURIComponent(u.id)}/convite`);
  } finally {
    _usrOcupado = false;
    if (botao) { botao.disabled = false; botao.textContent = 'Ações'; botao.setAttribute('aria-busy', 'false'); }
  }
  if (!r.ok) {
    if (_usrTratarBloqueio(r)) return;
    showToast(_usrErro(r, 'Não foi possível enviar o convite.'), 'error');
    // 400/404: a conta mudou (criou a senha, foi removida) — relê para o menu acompanhar
    if (r.status === 400 || r.status === 404) await carregarUsuarios(u.id);
    return;
  }
  // 200 mesmo quando o convite não saiu: a mensagem do servidor diz por quê
  // (teto por hora, falha do Resend).
  // `incerto`: o Resend não confirmou nem recusou — o link vale e a pílula
  // diz "enviado"; é aviso, não erro.
  const d = r.data || {};
  showToast(d.mensagem || (d.ok ? 'Convite enviado.' : 'O convite não saiu.'),
    d.ok ? 'success' : (d.incerto ? '' : 'error'));
  await carregarUsuarios(u.id);
}

async function _usrEncerrarSessoes(u) {
  const ok = await showConfirm({
    title: 'Encerrar sessões',
    message: `${_usrRotulo(u)} vai precisar entrar de novo em todos os aparelhos. A senha continua a mesma.`,
    confirmText: 'Encerrar sessões',
    danger: true,
  });
  if (!ok) return;
  const r = await _usrApi('POST', `/api/contas/admin/usuarios/${encodeURIComponent(u.id)}/sessoes/encerrar`);
  const n = Number((r.data && r.data.encerradas) || 0);
  await _usrDepois(r, n === 1 ? '1 sessão encerrada.' : `${n} sessões encerradas.`, u.id);
}

// ── módulos ────────────────────────────────────────────────────
// Lista de checkboxes do catálogo. Os só-admin aparecem (para o admin saber
// que existem) mas desmarcados e travados: o acesso a eles vem de ser
// administrador, e marcar aqui não mudaria o que o servidor decide.
function _usrHtmlModulos(prefixo, marcados) {
  const sel = new Set(marcados || []);
  return _usrCatalogo().map(m => {
    const id = `${prefixo}-${m.chave}`;
    if (m.so_admin) {
      return `<label class="integ-check is-bloqueado" for="${esc(id)}">
        <input type="checkbox" id="${esc(id)}" disabled />
        <span>${esc(m.rotulo)} <span class="usr-so-admin">· só administrador</span></span></label>`;
    }
    return `<label class="integ-check" for="${esc(id)}">
      <input type="checkbox" id="${esc(id)}" data-modulo="${esc(m.chave)}"${sel.has(m.chave) ? ' checked' : ''} />
      <span>${esc(m.rotulo)}</span></label>`;
  }).join('');
}

function _usrModulosMarcados(raizId) {
  return Array.from(_usrEl(raizId).querySelectorAll('input[data-modulo]:checked')).map(c => c.dataset.modulo);
}

// Download Avançado grava os arquivos na Biblioteca de Mídia: sem ela, a pessoa
// baixa e não acha o que baixou em lugar nenhum. Não é proibido (o admin pode
// querer assim), mas avisa uma vez antes de salvar: o 2º clique confirma.
let _usrAvisoDependencia = '';
function _usrFaltaDependencia(modulos, msgId) {
  const lista = Array.isArray(modulos) ? modulos : [];
  const chave = lista.slice().sort().join(',');
  if (!lista.includes('download') || lista.includes('biblioteca')) { _usrAvisoDependencia = ''; return false; }
  if (_usrAvisoDependencia === msgId + ':' + chave) { _usrAvisoDependencia = ''; return false; }
  _usrAvisoDependencia = msgId + ':' + chave;
  _usrMsg(msgId, 'Download Avançado sem a Biblioteca de Mídia: a pessoa baixa, mas os arquivos ficam na '
    + 'Biblioteca, que ela não vai ver. Marque a Biblioteca ou clique de novo para salvar assim mesmo.', 'error');
  return true;
}

function _usrAbrirModulos(u) {
  _usrAlvo = u;
  _usrAvisoDependencia = '';
  _usrEl('usr-modulos-titulo').textContent = `Módulos de ${_usrRotulo(u)}`;
  _usrEl('usr-modulos-texto').textContent = 'Marque as abas que esta pessoa vê. O que ficar desmarcado some do menu '
    + 'e é recusado pelo servidor. Minha conta fica sempre disponível.';
  _usrEl('usr-modulos-lista').innerHTML = _usrHtmlModulos('usr-mod', u.modulos || []);
  _usrMsg('usr-modulos-msg', '', '');
  const primeiro = _usrEl('usr-modulos-lista').querySelector('input[data-modulo]');
  _usrAbrirModal('usr-modulos-overlay', primeiro ? primeiro.id : 'usr-modulos-salvar');
}

async function salvarModulosUsuario(ev) {
  if (ev) ev.preventDefault();
  const u = _usrAlvo;
  if (!u || _usrOcupado) return;
  const modulos = _usrModulosMarcados('usr-modulos-lista');
  if (_usrFaltaDependencia(modulos, 'usr-modulos-msg')) return;
  const btn = _usrEl('usr-modulos-salvar');
  _usrOcupado = true; btn.disabled = true;
  const r = await _usrApi('PUT', `/api/contas/admin/usuarios/${encodeURIComponent(u.id)}/modulos`, { modulos });
  _usrOcupado = false; btn.disabled = false;
  if (!r.ok) {
    if (_usrTratarBloqueio(r)) return;
    _usrMsg('usr-modulos-msg', _usrErro(r, 'Não foi possível salvar os módulos.'), 'error');
    if (r.status === 404) await carregarUsuarios();                         // a conta sumiu
    return;
  }
  fecharModalUsuarios('usr-modulos-overlay');
  // O servidor confere os módulos a cada requisição: o que foi tirado é
  // recusado já, na tela que a pessoa tem aberta; só o menu dela espera a
  // próxima página.
  showToast(modulos.length ? 'Módulos salvos. Já valem agora; o menu da pessoa muda na próxima página que ela abrir.'
                           : 'Módulos salvos. Sem nenhum módulo, a pessoa vê só Minha conta.', 'success');
  await carregarUsuarios(u.id);
}

// ── confirmar com a SUA senha (modal genérico) ─────────────────
// Desligar o 2FA de alguém, tornar/remover administrador e desativar um administrador
// pedem a senha de quem faz: uma sessão de administrador esquecida aberta não pode bastar.
let _usrSenhaPedido = null;   // {executar(senha) -> resposta da API, aoConcluir(), erroPadrao}

function _usrPedirSenha({ titulo, texto, botao, perigo = true, executar, aoConcluir, erroPadrao, alvoId }) {
  _usrSenhaPedido = { executar, aoConcluir, erroPadrao, alvoId };
  _usrEl('usr-senha-titulo').textContent = titulo;
  _usrEl('usr-senha-texto').textContent = texto
    + ' Confirme com a SUA senha: uma sessão de administrador aberta e esquecida não pode bastar para isso.';
  const btn = _usrEl('usr-senha-salvar');
  btn.textContent = botao;
  btn.className = perigo ? 'btn btn-danger-lg' : 'btn btn-primary-lg';
  const me = (typeof _me === 'object' && _me && _me.usuario) ? _me.usuario.email : '';
  document.querySelectorAll('.usr-usuario-oculto').forEach(c => { c.value = me || ''; });
  _usrEl('usr-senha-campo').value = '';
  _usrMsg('usr-senha-msg', '', '');
  _usrAbrirModal('usr-senha-overlay', 'usr-senha-campo');
}

async function confirmarSenhaUsuarios(ev) {
  if (ev) ev.preventDefault();
  const pedido = _usrSenhaPedido;
  if (!pedido || _usrOcupado) return;
  const campo = _usrEl('usr-senha-campo');
  if (!campo.value) { _usrMsg('usr-senha-msg', 'Digite sua senha para confirmar.', 'error'); campo.focus(); return; }
  const btn = _usrEl('usr-senha-salvar');
  _usrOcupado = true; btn.disabled = true;
  const r = await pedido.executar(campo.value);
  _usrOcupado = false; btn.disabled = false;
  campo.value = '';
  if (!r.ok) {
    // 403 aqui é senha errada (não "sem acesso"): fica no modal.
    if (r.status === 409 && _usrTratarBloqueio(r)) return;
    const erro = _usrErro(r, pedido.erroPadrao || 'Não foi possível concluir.');
    // 404: a conta sumiu — fecha e relê. 400: a conta mudou (virou admin, por exemplo): a
    // mensagem fica no modal e a lista por trás é relida, para o menu acompanhar.
    if (r.status === 404) {
      _usrSenhaPedido = null;
      fecharModalUsuarios('usr-senha-overlay');
      showToast(erro, 'error');
      await carregarUsuarios(pedido.alvoId);
      return;
    }
    _usrMsg('usr-senha-msg', erro, 'error');
    campo.focus();
    if (r.status === 400) await carregarUsuarios(pedido.alvoId);
    return;
  }
  _usrSenhaPedido = null;
  fecharModalUsuarios('usr-senha-overlay');
  if (pedido.aoConcluir) await pedido.aoConcluir(r);
}

// nome antigo, para quem ainda chama
const confirmarDesligar2faUsuario = confirmarSenhaUsuarios;

// ── desligar o 2FA de outra pessoa ─────────────────────────────
function _usrAbrirDesligar2fa(u) {
  _usrAlvo = u;
  _usrPedirSenha({
    titulo: 'Desligar a verificação em duas etapas',
    texto: `${_usrRotulo(u)} volta a entrar só com a senha, e os códigos de recuperação dela deixam de `
      + 'valer. Use quando a pessoa perdeu o telefone e os códigos.',
    botao: 'Desligar',
    erroPadrao: 'Não foi possível desligar a verificação.', alvoId: u.id,
    executar: (senha) => _usrApi('POST', `/api/contas/admin/usuarios/${encodeURIComponent(u.id)}/2fa/desligar`, { senha }),
    aoConcluir: async () => {
      showToast(`Verificação em duas etapas de ${_usrRotulo(u)} desligada.`, 'success');
      await carregarUsuarios(u.id);
    },
  });
}

// ── remover ────────────────────────────────────────────────────
function _usrAbrirRemover(u) {
  _usrAlvo = u;
  _usrEl('usr-remover-texto').textContent = `A conta de ${_usrRotulo(u)} é apagada de vez, com as sessões, módulos `
    + 'e códigos dela. O registro de auditoria fica. Se a ideia é só impedir a entrada, prefira Desativar — dá para desfazer.';
  _usrEl('usr-remover-campo').value = '';
  _usrEl('usr-remover-campo').placeholder = u.email || '';
  _usrEl('usr-remover-salvar').setAttribute('aria-disabled', 'true');
  _usrMsg('usr-remover-msg', '', '');
  _usrAbrirModal('usr-remover-overlay', 'usr-remover-campo');
}

// O "Remover de vez" fica HABILITADO (só `aria-disabled` enquanto o e-mail não
// confere): com `disabled`, o botão padrão desabilitado anula o envio
// implícito do formulário, e o Enter com o e-mail errado não fazia nada — nem
// mostrava o erro. Quem barra é o submit.
function conferirRemoverUsuario() {
  const u = _usrAlvo;
  const v = (_usrEl('usr-remover-campo').value || '').trim().toLowerCase();
  const ok = !!(u && v && v === String(u.email || '').toLowerCase());
  _usrEl('usr-remover-salvar').setAttribute('aria-disabled', String(!ok));
  if (ok) _usrMsg('usr-remover-msg', '', '');
  return ok;
}

async function confirmarRemoverUsuario(ev) {
  if (ev) ev.preventDefault();
  const u = _usrAlvo;
  if (!u || _usrOcupado) return;
  if (!conferirRemoverUsuario()) {
    _usrMsg('usr-remover-msg', 'Digite o e-mail exatamente como aparece na conta.', 'error');
    _usrEl('usr-remover-campo').focus();
    return;
  }
  const btn = _usrEl('usr-remover-salvar');
  _usrOcupado = true; btn.disabled = true;
  const r = await _usrApi('DELETE', `/api/contas/admin/usuarios/${encodeURIComponent(u.id)}`);
  _usrOcupado = false; btn.disabled = false;
  if (!r.ok) {
    if (_usrTratarBloqueio(r)) return;
    _usrMsg('usr-remover-msg', _usrErro(r, 'Não foi possível remover a conta.'), 'error');
    if (r.status === 400 || r.status === 404) await carregarUsuarios(u.id);   // virou admin, sumiu
    return;
  }
  const email = u.email;
  fecharModalUsuarios('usr-remover-overlay');
  showToast(`Conta de ${email} removida.`, 'success');
  await carregarUsuarios(u.id);      // a linha sumiu: o foco vai para o título "Contas"
}

// ── novo usuário ───────────────────────────────────────────────
function abrirNovoUsuario() {
  if (!_usrDados) return;
  _usrEl('usr-novo-form').reset();
  // Padrão: todos os concedíveis marcados — reproduz o acesso que a equipe
  // tinha com a senha compartilhada (contas.modulos.PADRAO_NOVO_USUARIO).
  const padrao = _usrCatalogo().filter(m => !m.so_admin).map(m => m.chave);
  _usrEl('usr-novo-modulos-lista').innerHTML = _usrHtmlModulos('usr-novo-mod', padrao);
  alternarAdminNovoUsuario();

  const conv = _usrEl('usr-novo-convite');
  const hint = _usrEl('usr-novo-convite-hint');
  if (_usrDados.email_configurado) {
    conv.disabled = false; conv.checked = true;
    hint.textContent = 'A pessoa recebe um link para criar a própria senha. Sem o convite, você pode mandar depois pelo menu Ações.';
  } else {
    conv.disabled = true; conv.checked = false;
    hint.textContent = _USR_SEM_EMAIL;
  }
  _usrEl('usr-novo-convite-rotulo').classList.toggle('is-bloqueado', conv.disabled);
  // o "usuário" que o gerenciador de senhas associa ao campo de senha do admin é o PRÓPRIO
  // admin (não o e-mail da pessoa nova, que é o único visível no formulário)
  const me = (typeof _me === 'object' && _me && _me.usuario) ? _me.usuario.email : '';
  document.querySelectorAll('#usr-novo-senha-wrap .usr-usuario-oculto').forEach(c => { c.value = me || ''; });
  _usrEl('usr-novo-senha-wrap').hidden = !_usrEl('usr-novo-admin').checked;
  _usrMsg('usr-novo-msg', '', '');
  _usrLimparMsgTopo();
  _usrAbrirModal('usr-novo-overlay', 'usr-novo-email');
}

function alternarAdminNovoUsuario() {
  const admin = _usrEl('usr-novo-admin').checked;
  _usrEl('usr-novo-senha-wrap').hidden = !admin;
  if (!admin) _usrEl('usr-novo-senha').value = '';
  const fs = _usrEl('usr-novo-modulos');
  fs.disabled = admin;
  _usrEl('usr-novo-modulos-hint').textContent = admin
    ? 'Administrador vê todos os módulos — a lista não se aplica.'
    : 'Os módulos "só administrador" ficam fora do alcance da equipe de propósito.';
}

async function criarUsuario(ev) {
  if (ev) ev.preventDefault();
  if (_usrOcupado || !_usrDados) return;
  const campoEmail = _usrEl('usr-novo-email');
  const email = (campoEmail.value || '').trim().toLowerCase();
  const nome = (_usrEl('usr-novo-nome').value || '').trim();
  const is_admin = _usrEl('usr-novo-admin').checked;
  if (!email || !email.includes('@') || /\s/.test(email) || email.length > 254) {
    _usrMsg('usr-novo-msg', 'Informe um e-mail válido.', 'error');
    campoEmail.focus();
    return;
  }
  if (_usrTamNome(nome) > 120) {
    _usrMsg('usr-novo-msg', 'O nome pode ter até 120 caracteres.', 'error');
    _usrEl('usr-novo-nome').focus();
    return;
  }
  const corpo = {
    email, nome, is_admin,
    enviar_convite: !!(_usrDados.email_configurado && _usrEl('usr-novo-convite').checked),
  };
  if (!is_admin) {
    corpo.modulos = _usrModulosMarcados('usr-novo-modulos-lista');
    if (_usrFaltaDependencia(corpo.modulos, 'usr-novo-msg')) return;
  } else {
    corpo.senha = _usrEl('usr-novo-senha').value;
    if (!corpo.senha) {
      _usrMsg('usr-novo-msg', 'Para criar um administrador, confirme com a sua senha.', 'error');
      _usrEl('usr-novo-senha').focus();
      return;
    }
  }

  const btn = _usrEl('usr-novo-salvar');
  _usrOcupado = true; btn.disabled = true; btn.textContent = 'Criando…';
  const r = await _usrApi('POST', '/api/contas/admin/usuarios', corpo);
  _usrOcupado = false; btn.disabled = false; btn.textContent = 'Criar conta';
  // a senha do admin só sai quando ela foi o problema (403/429) ou deu certo
  if (r.ok || r.status === 403 || r.status === 429) _usrEl('usr-novo-senha').value = '';
  if (!r.ok) {
    // 403 aqui pode ser a senha do admin errada (criar administrador): fica no modal.
    // Só o 409 (falta o 2FA de quem administra) vira o aviso de bloqueio.
    if (r.status === 409 && _usrTratarBloqueio(r)) return;
    if (r.status === 403 && !is_admin && _usrTratarBloqueio(r)) return;
    _usrMsg('usr-novo-msg', _usrErro(r, 'Não foi possível criar a conta.'), 'error');
    (is_admin && r.status === 403 ? _usrEl('usr-novo-senha') : campoEmail).focus();
    return;
  }
  fecharModalUsuarios('usr-novo-overlay');
  const conv = r.data && r.data.convite;
  let texto, tipo = 'ok';
  if (conv && conv.ok) texto = `Conta criada e convite enviado para ${email}.`;
  else if (conv && conv.incerto) { texto = `Conta criada para ${email}. ${conv.mensagem || ''}`.trim(); tipo = 'aviso'; }
  else if (conv && !conv.ok) { texto = `Conta criada para ${email}, mas o convite não saiu: ${conv.mensagem || 'motivo desconhecido.'}`; tipo = 'error'; }
  else if (!_usrDados.email_configurado) texto = `Conta criada para ${email}. Para a pessoa criar a senha, gere o link no terminal: ${_usrCmdConvite(email)}`;
  else texto = `Conta criada para ${email}, sem convite. Envie quando quiser pelo menu Ações.`;
  _usrMsgTopo(texto, tipo, 'acao');
  const novo = r.data && r.data.usuario;
  await carregarUsuarios(novo && novo.id !== undefined ? novo.id : undefined);
}

// ── auditoria ──────────────────────────────────────────────────
async function carregarAuditoria() {
  _usrAudGeracao += 1;
  _usrAud = { itens: [], proximo: null, carregada: false, ocupado: false };
  _usrEl('usr-aud-lista').innerHTML = '<div class="ct-carregando">Carregando…</div>';
  await _usrBuscarAuditoria();
}

async function carregarMaisAuditoria() { await _usrBuscarAuditoria(); }

async function _usrBuscarAuditoria() {
  if (_usrAud.ocupado) return;
  const geracao = _usrAudGeracao;
  _usrAud.ocupado = true;
  const btn = _usrEl('usr-aud-mais');
  btn.disabled = true;
  const qs = new URLSearchParams({ limite: '100' });
  if (_usrAud.proximo !== null && _usrAud.proximo !== undefined) qs.set('antes_de', String(_usrAud.proximo));
  const r = await _usrApi('GET', `/api/contas/admin/auditoria?${qs.toString()}`);
  // A lista recomeçou enquanto este GET estava no ar: a resposta é de outra
  // geração e não entra (quem recomeçou já pediu a página dela).
  if (geracao !== _usrAudGeracao) return;
  _usrAud.ocupado = false;
  btn.disabled = false;
  if (!r.ok) {
    if (_usrTratarBloqueio(r)) return;
    if (!_usrAud.itens.length) _usrEl('usr-aud-lista').innerHTML = '';
    _usrMsgTopo(_usrErro(r, 'Não foi possível carregar a auditoria.'), 'error', 'auditoria');
    return;
  }
  _usrLimparMsgTopo('auditoria');
  const novos = Array.isArray(r.data.itens) ? r.data.itens : [];
  const antes = _usrAud.itens.length;
  _usrAud.itens = _usrAud.itens.concat(novos);
  _usrAud.proximo = r.data.proximo === undefined ? null : r.data.proximo;
  _usrAud.carregada = true;
  _usrRenderAuditoria();
  // "Carregar mais": o foco vai para a primeira linha nova, para o leitor de
  // tela não voltar ao começo da lista.
  if (antes && novos.length) {
    const linha = _usrEl('usr-aud-lista').children[antes];
    if (linha) { linha.setAttribute('tabindex', '-1'); linha.focus(); }
  }
}

function _usrRenderAuditoria() {
  const caixa = _usrEl('usr-aud-lista');
  const itens = _usrAud.itens;
  if (!itens.length) {
    caixa.innerHTML = '<div class="subs-empty"><div class="subs-empty-title">Nada registrado ainda</div>'
      + '<p class="subs-empty-text">Entradas, trocas de senha e mudanças de acesso aparecem aqui.</p></div>';
  } else {
    const classe = { Acesso: '', Conta: ' is-wait', Admin: ' is-on' };
    caixa.innerHTML = itens.map(a => {
      const quem = [a.ator_nome ? `por ${esc(a.ator_nome)}` : '', a.ip ? `IP ${esc(a.ip)}` : ''].filter(Boolean).join(' · ');
      return `<div class="usr-aud-linha">
        <span class="usr-aud-quando">${esc(_usrQuando(a.em))}</span>
        <span><span class="integ-pill${classe[a.tipo] || ''}">${esc(a.tipo || '')}</span></span>
        <span class="usr-aud-texto">${esc(a.texto || '')}</span>
        ${quem ? `<span class="usr-aud-quem">${quem}</span>` : ''}
      </div>`;
    }).join('');
  }
  _usrEl('usr-aud-mais').hidden = _usrAud.proximo === null;
}

PAGE_INIT = async () => {
  await carregarUsuarios();
};
