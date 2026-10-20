// ═══════════════════════════════════════════════════════════════
//  MINHA CONTA — perfil, senha, verificação em duas etapas e sessões
// ═══════════════════════════════════════════════════════════════
// Dados de GET /api/conta: {usuario, seguranca, sessoes}. Toda escrita é POST
// JSON; o cabeçalho CSRF entra sozinho pelo embrulho de fetch do common.js.
//
// O cadastro do 2FA (porta do fluxo de Seguranca.jsx do GC) tem uma janela em
// que a pessoa pode se trancar para fora da própria conta; a tela existe
// principalmente para fechá-la:
//  1. O segredo aparece em DOIS formatos: QR para quem tem a câmera à mão, texto
//     para quem está no próprio telefone (não dá para fotografar a tela em que
//     se está) e para quem usa leitor de tela — para esse, o QR não existe.
//  2. O 2FA só passa a valer depois da CONFIRMAÇÃO. No recadastro ("Trocar de
//     aparelho") o aparelho antigo continua valendo até o novo confirmar.
//  3. Os códigos de recuperação aparecem UMA vez (o servidor guarda só o hash).
//     A tela diz isso com todas as letras e oferece copiar e baixar ali mesmo.
// O segredo e os códigos nunca vão para console, localStorage, sessionStorage
// ou URL, e saem do DOM quando a etapa fecha ou a página sai da tela
// (`_contaLimparAoSair`): valem sozinhos como credencial.
//
// Nomes de topo terminam em "Conta"/começam com "_conta": common.js e esta
// página dividem o escopo global (tests/test_paginas.py barra repetição).

let _conta = null;            // última resposta de GET /api/conta
let _contaPedido = null;      // etapa de senha aberta: 'ativar' | 'recadastrar' | 'novos' | 'desligar'
let _contaCodigos = null;     // {lista, motivo} enquanto a lista está na tela
let _contaSegredo = '';       // segredo do cadastro em andamento (só em memória)
let _contaOcupado = false;

const _CONTA_SENHA_MIN = 10;
const _CONTA_SENHA_MAX = 256;
// Tamanho em pontos de código — o que o Python conta em len() —, não em
// unidades UTF-16 (`.length`): um emoji vale 1 lá e 2 aqui. Mesmo critério do
// auth.js; sem isso, 5 emojis "passavam" do mínimo de 10 nesta tela.
const _contaTamanho = (s) => Array.from(s || '').length;

// O que a pessoa lê antes de digitar a senha é a única chance de perceber que
// escolheu o botão errado — por isso um texto por ação, e não um genérico.
const _CONTA_PEDIDOS = {
  ativar: {
    titulo: 'Ativar a verificação em duas etapas',
    descricao: 'A partir daqui, entrar nesta conta vai exigir o código do seu aplicativo além da senha. '
      + 'A senha é pedida agora de propósito: ligar o segundo fator decide quem controla a conta daqui '
      + 'para frente, e uma sessão aberta e esquecida não pode bastar para essa decisão.',
    botao: 'Continuar',
  },
  recadastrar: {
    titulo: 'Trocar de aparelho',
    descricao: 'Você vai cadastrar a conta em outro aplicativo; o código do aparelho atual continua valendo '
      + 'até o novo ser confirmado. Ao confirmar, sai uma lista nova de códigos de recuperação e a atual '
      + 'deixa de valer — inclusive a que você imprimiu ou guardou. A senha é pedida de novo de propósito: '
      + 'uma sessão aberta e esquecida não pode bastar para apontar a conta para outro telefone. '
      + 'Confirme com a sua senha e um código do aplicativo atual (ou um de recuperação).',
    botao: 'Continuar',
  },
  novos: {
    titulo: 'Gerar novos códigos de recuperação',
    descricao: 'A lista atual deixa de valer no instante em que a nova for criada — inclusive a que você '
      + 'imprimiu ou guardou. Confirme com a sua senha e um código do aplicativo (código de '
      + 'recuperação não vale aqui).',
    botao: 'Gerar lista nova',
  },
  desligar: {
    titulo: 'Desativar a verificação em duas etapas',
    descricao: 'A conta volta a entrar só com a senha, e os códigos de recuperação atuais deixam de valer. '
      + 'Confirme com a sua senha e um código do aplicativo (ou um de recuperação).',
    descricaoAdmin: ' Como administrador, sem a verificação você perde o acesso a Conta > Usuários até ativar de novo.',
    botao: 'Desativar',
  },
};

// ── utilidades ─────────────────────────────────────────────────
function _contaEl(id) { return document.getElementById(id); }

function _contaMsg(id, texto, tipo) {
  const el = _contaEl(id);
  if (!el) return;
  el.textContent = texto || '';
  el.className = el.className.replace(/\s*is-(ok|error)\b/g, '') + (texto ? ' is-' + (tipo || 'ok') : '');
}

// POST/GET JSON. Devolve {ok, status, data}; nunca levanta. 401 aqui é sempre
// sessão que acabou (senha errada é 403 neste servidor), então vai para o login.
async function _contaApi(url, corpo) {
  const opts = corpo === undefined
    ? { cache: 'no-store' }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corpo) };
  try {
    const r = await fetch(url, opts);
    const d = await r.json().catch(() => ({}));
    if (r.status === 401) { window.location.replace('/login'); }
    return { ok: r.ok, status: r.status, data: d || {} };
  } catch {
    return { ok: false, status: 0, data: { detail: 'Erro de rede. Confira a conexão e tente de novo.' } };
  }
}

function _contaErro(r, alternativa) {
  return (r && r.data && typeof r.data.detail === 'string' && r.data.detail) || alternativa;
}

function _contaQuando(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  try { return d.toLocaleString('pt-BR', { dateStyle: 'long', timeStyle: 'short' }); }
  catch { return d.toISOString().slice(0, 16).replace('T', ' '); }
}

function _contaQuandoCurto(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
}

// Base32 em blocos de quatro: "KRUG S4ZA NFZS…". Só para LER — copia-se inteiro.
function _contaEmBlocos(s) { return String(s || '').replace(/(.{4})/g, '$1 ').trim(); }

// "Chrome no macOS", "Safari no iPhone"… Só para a pessoa reconhecer o aparelho:
// o user agent é informado pelo próprio navegador e não prova nada.
function _contaAparelho(ua) {
  const s = String(ua || '');
  if (!s) return 'Navegador desconhecido';
  let nav = 'Navegador';
  if (/Edg\//.test(s)) nav = 'Edge';
  else if (/OPR\/|Opera/.test(s)) nav = 'Opera';
  else if (/Firefox\/|FxiOS/.test(s)) nav = 'Firefox';
  else if (/Chrome\/|CriOS/.test(s)) nav = 'Chrome';
  else if (/Safari\//.test(s)) nav = 'Safari';
  else if (/curl|python|httpx|okhttp/i.test(s)) nav = 'Programa';
  let so = '';
  if (/iPhone/.test(s)) so = 'iPhone';
  else if (/iPad/.test(s)) so = 'iPad';
  else if (/Android/.test(s)) so = 'Android';
  else if (/Mac OS X|Macintosh/.test(s)) so = 'macOS';
  else if (/Windows/.test(s)) so = 'Windows';
  else if (/Linux/.test(s)) so = 'Linux';
  return so ? `${nav} no ${so}` : nav;
}

async function _contaCopiar(texto) {
  try { await navigator.clipboard.writeText(texto); return true; }
  catch {
    // http:// fora de localhost não tem a API de área de transferência.
    const ta = document.createElement('textarea');
    ta.value = texto; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { /* sem permissão */ }
    ta.remove();
    return ok;
  }
}

// Mostrar/ocultar senha — o mesmo olho do login. O botão aponta para o campo
// por aria-controls (sem depender da posição no DOM).
function alternarSenhaConta(btn) {
  const campo = _contaEl(btn.getAttribute('aria-controls'));
  if (!campo) return;
  const mostrar = campo.type === 'password';
  campo.type = mostrar ? 'text' : 'password';
  btn.setAttribute('aria-label', mostrar ? 'Ocultar senha' : 'Mostrar senha');
  btn.title = mostrar ? 'Ocultar senha' : 'Mostrar senha';
  btn.classList.toggle('is-on', mostrar);
}

function _contaOcultarSenhas(raiz) {
  (raiz || document).querySelectorAll('.ct-input-senha').forEach(c => { c.type = 'password'; });
  (raiz || document).querySelectorAll('.ct-senha-wrap .login-eye').forEach(b => {
    b.classList.remove('is-on'); b.setAttribute('aria-label', 'Mostrar senha'); b.title = 'Mostrar senha';
  });
}

// ── carga ──────────────────────────────────────────────────────
async function carregarConta() {
  const r = await _contaApi('/api/conta');
  if (r.status === 401) return;
  if (!r.ok) {
    _contaMsg('ct-carga-msg', _contaErro(r, 'Não foi possível carregar a sua conta.'), 'error');
    const lista = _contaEl('ct-sessoes-lista');
    if (lista) lista.innerHTML = '';
    return;
  }
  _contaMsg('ct-carga-msg', '', '');
  _conta = r.data;
  _contaRenderPerfil();
  _contaRender2fa();
  _contaRenderSessoes();
}

// Relê sem mexer no que a pessoa está digitando (nome, etapas abertas).
// O nome conta como "digitando" com o foco nele OU com um valor diferente do
// salvo: quem edita o Nome, não clica em "Salvar nome" e vai trocar a senha
// tira o foco do campo — e a releitura apagava o que ela digitou, sem aviso.
async function _contaRecarregar() {
  const r = await _contaApi('/api/conta');
  if (!r.ok) return;
  const campo = _contaEl('ct-nome');
  const salvo = (_conta && _conta.usuario && _conta.usuario.nome) || '';
  const digitado = campo ? campo.value : '';
  const editado = !!campo && (document.activeElement === campo || digitado !== salvo);
  _conta = r.data;
  _contaRenderPerfil();
  if (editado) campo.value = digitado;
  _contaRender2fa();
  _contaRenderSessoes();
}

// ── 1. Perfil ──────────────────────────────────────────────────
function _contaRenderPerfil() {
  const u = (_conta && _conta.usuario) || {};
  const nome = _contaEl('ct-nome');
  const email = _contaEl('ct-email');
  if (nome) nome.value = u.nome || '';
  if (email) email.value = u.email || '';
  document.querySelectorAll('.ct-usuario-oculto').forEach(c => { c.value = u.email || ''; });
  const papel = _contaEl('ct-papel');
  if (papel) {
    papel.textContent = u.is_admin ? 'Administrador' : 'Equipe';
    papel.className = 'integ-pill' + (u.is_admin ? ' is-on' : '');
  }
}

// A caixa de sessão da barra lateral mostra nome e iniciais: depois de trocar o
// nome, ela muda junto (sem esperar a próxima página).
function _contaAtualizarCaixaSessao(u) {
  if (!u) return;
  if (typeof _me === 'object' && _me) _me.usuario = u;
  const avatar = _contaEl('session-avatar');
  const role = _contaEl('session-role');
  if (avatar && u.iniciais) avatar.textContent = u.iniciais;
  if (role) role.textContent = u.nome || u.email || '';
}

async function salvarNomeConta(ev) {
  if (ev) ev.preventDefault();
  if (_contaOcupado) return;
  const campo = _contaEl('ct-nome');
  const nome = (campo.value || '').trim();
  // Conta em pontos de código, como o servidor (len() do Python, com os
  // espaços colapsados): .length conta UTF-16 e um emoji valia 2.
  const tamNome = _contaTamanho(nome.split(/\s+/).filter(Boolean).join(' '));
  if (tamNome > 120) {
    _contaMsg('ct-nome-msg', `O nome passou do limite: ${tamNome} caracteres, o máximo é 120.`, 'error');
    campo.focus();
    return;
  }
  const btn = _contaEl('ct-nome-btn');
  _contaOcupado = true; btn.disabled = true;
  const r = await _contaApi('/api/conta/nome', { nome });
  _contaOcupado = false; btn.disabled = false;
  if (!r.ok) {
    _contaMsg('ct-nome-msg', _contaErro(r, 'Não foi possível salvar o nome.'), 'error');
    campo.focus();
    return;
  }
  if (_conta && r.data.usuario) _conta.usuario = r.data.usuario;
  _contaRenderPerfil();
  _contaAtualizarCaixaSessao(r.data.usuario);
  _contaMsg('ct-nome-msg', 'Nome salvo.', 'ok');
}

// ── 2. Senha ───────────────────────────────────────────────────
async function trocarSenhaConta(ev) {
  if (ev) ev.preventDefault();
  if (_contaOcupado) return;
  const atual = _contaEl('ct-senha-atual');
  const nova = _contaEl('ct-senha-nova');
  const rep = _contaEl('ct-senha-repetir');
  // Sem trim(): espaço na ponta faz parte da senha (o servidor também não apara).
  const erro = (texto, campo) => { _contaMsg('ct-senha-msg', texto, 'error'); campo.focus(); };
  if (!atual.value) return erro('Digite sua senha atual.', atual);
  const tam = _contaTamanho(nova.value);
  if (tam < _CONTA_SENHA_MIN) return erro('A senha nova precisa ter pelo menos 10 caracteres.', nova);
  if (tam > _CONTA_SENHA_MAX) {
    return erro(`A senha passou do limite: ${tam} caracteres, o máximo é 256.`, nova);
  }
  if (nova.value !== rep.value) return erro('As duas senhas novas não são iguais. Digite a mesma nos dois campos.', rep);

  const btn = _contaEl('ct-senha-btn');
  _contaOcupado = true; btn.disabled = true; btn.textContent = 'Trocando…';
  const r = await _contaApi('/api/conta/senha', { senha_atual: atual.value, senha_nova: nova.value });
  _contaOcupado = false; btn.disabled = false; btn.textContent = 'Trocar senha';
  if (!r.ok) {
    // 403 = senha atual errada; 400 = regra da senha nova; 429 = trava.
    if (r.status === 403) { atual.value = ''; return erro(_contaErro(r, 'Senha incorreta.'), atual); }
    return erro(_contaErro(r, 'Não foi possível trocar a senha.'), r.status === 400 ? nova : atual);
  }
  atual.value = ''; nova.value = ''; rep.value = '';
  _contaOcultarSenhas(_contaEl('ct-form-senha'));
  _contaMsg('ct-senha-msg', 'Senha trocada. As outras sessões desta conta foram encerradas; este aparelho continua conectado (com uma sessão nova).', 'ok');
  _contaRecarregar();
}

// ── 3. Verificação em duas etapas ──────────────────────────────
function _contaSeg() { return (_conta && _conta.seguranca) || {}; }

function _contaEtapaAberta() {
  return !_contaEl('ct-2fa-senha').hidden || !_contaEl('ct-2fa-cadastro').hidden || !_contaEl('ct-2fa-codigos').hidden;
}

function _contaRender2fa() {
  const s = _contaSeg();
  const ligado = !!s.totp_ativo;
  const pendente = !!s.totp_pendente;
  const cadastroAberto = !_contaEl('ct-2fa-cadastro').hidden;

  const selo = _contaEl('ct-2fa-selo');
  selo.textContent = ligado ? 'Ativa' : 'Desligada';
  selo.className = 'integ-pill' + (ligado ? ' is-on' : '');

  _contaEl('ct-2fa-estado').textContent = ligado
    ? `Ativada em ${_contaQuando(s.totp_confirmado_em)}.`
    : 'Hoje sua conta entra só com a senha.';

  // Cadastro começado e não confirmado. Sem este aviso, a pessoa volta, vê
  // "Desligada" e conclui que o que fez não valeu — e REALMENTE não vale
  // enquanto não for confirmado. Com a etapa do QR aberta o aviso sai: a mesma
  // informação já está na frente dela.
  const avisoPend = _contaEl('ct-2fa-pendente');
  if (pendente && !cadastroAberto) {
    avisoPend.textContent = ligado
      ? 'Você começou a trocar de aparelho e não confirmou o código do novo. O aparelho atual continua '
        + 'valendo. Trocar de aparelho de novo gera outro QR Code, e o anterior deixa de servir.'
      : 'Você começou o cadastro e não confirmou o primeiro código, então a verificação ainda não está '
        + 'valendo. Continuar gera um QR Code novo, e o anterior deixa de servir — se você já cadastrou '
        + 'esta conta em algum aplicativo, apague aquela entrada.';
    avisoPend.hidden = false;
  } else {
    avisoPend.hidden = true;
  }

  const rest = _contaEl('ct-2fa-restantes');
  if (ligado) {
    const n = Number(s.codigos_restantes || 0);
    // Zero é outro caso: já acabou — perdeu o telefone agora, fica trancada.
    const aviso = n === 0
      ? 'nenhum código sobrando. Gere uma lista nova agora: sem ela, perder o telefone tranca a conta.'
      : (n <= 2 ? 'poucos códigos. Gere uma lista nova antes de acabar.' : '');
    rest.innerHTML = `Códigos de recuperação restantes: <strong>${esc(String(n))}</strong>`
      + (aviso ? ` — <span style="color:var(--warn-fg)">${aviso}</span>` : '');
    rest.hidden = false;
  } else {
    rest.hidden = true;
  }

  _contaEl('ct-2fa-ativar').textContent = pendente && !ligado ? 'Continuar o cadastro' : 'Ativar verificação em duas etapas';
  _contaEl('ct-2fa-ativar').hidden = ligado;
  _contaEl('ct-2fa-trocar').hidden = !ligado;
  _contaEl('ct-2fa-novos').hidden = !ligado;
  _contaEl('ct-2fa-desligar').hidden = !ligado;
  _contaEl('ct-2fa-botoes').hidden = _contaEtapaAberta();

  _contaEl('ct-faixa-2fa').hidden = !s.exigido;
}

function pedirSenha2faConta(acao) {
  const p = _CONTA_PEDIDOS[acao];
  if (!p || _contaOcupado) return;
  _contaPedido = acao;
  // Só quando a regra está ligada no servidor (WHISPER_2FA_ADMIN): com ela
  // desligada, o admin sem 2FA não perde nada, e a frase seria falsa.
  const admin = !!(_conta && _conta.usuario && _conta.usuario.is_admin
    && _contaSeg().admin_exige !== false);
  _contaEl('ct-2fa-senha-titulo').textContent = p.titulo;
  _contaEl('ct-2fa-senha-desc').textContent = p.descricao + (admin && p.descricaoAdmin ? p.descricaoAdmin : '');
  const btn = _contaEl('ct-2fa-senha-btn');
  btn.textContent = p.botao;
  btn.className = acao === 'desligar' ? 'btn ct-btn-perigo' : 'btn btn-primary';
  _contaEl('ct-2fa-senha-campo').value = '';
  // com o 2FA ativo, trocar de aparelho e desligar pedem também um código
  const pedeCodigo = acao === 'recadastrar' || acao === 'desligar' || acao === 'novos';
  _contaEl('ct-2fa-codigo-campo-wrap').hidden = !pedeCodigo;
  // gerar códigos novos só aceita o do APLICATIVO (um de papel vazado não vira 8 novos)
  _contaEl('ct-2fa-codigo-rotulo').textContent = acao === 'novos'
    ? 'Código do aplicativo' : 'Código do aplicativo (ou de recuperação)';
  _contaEl('ct-2fa-codigo-campo').value = '';
  _contaMsg('ct-2fa-senha-msg', '', '');
  _contaMsg('ct-2fa-msg', '', '');
  _contaFecharCodigos();
  _contaEl('ct-2fa-senha').hidden = false;
  _contaRender2fa();
  setTimeout(() => _contaEl('ct-2fa-senha-campo').focus(), 30);
}

function fecharSenha2faConta() {
  _contaPedido = null;
  _contaEl('ct-2fa-senha-campo').value = '';
  _contaEl('ct-2fa-codigo-campo').value = '';
  _contaOcultarSenhas(_contaEl('ct-2fa-senha'));
  _contaEl('ct-2fa-senha').hidden = true;
  _contaRender2fa();
  const alvo = _contaEl('ct-2fa-titulo');
  if (alvo) { alvo.setAttribute('tabindex', '-1'); alvo.focus(); }
}

async function confirmarSenha2faConta(ev) {
  if (ev) ev.preventDefault();
  if (_contaOcupado || !_contaPedido) return;
  const campo = _contaEl('ct-2fa-senha-campo');
  const senha = campo.value;
  if (!senha) { _contaMsg('ct-2fa-senha-msg', 'Digite sua senha para confirmar.', 'error'); campo.focus(); return; }
  const acao = _contaPedido;
  const campoCodigo = _contaEl('ct-2fa-codigo-campo');
  const pedeCodigo = acao === 'recadastrar' || acao === 'desligar' || acao === 'novos';
  const codigo = pedeCodigo ? campoCodigo.value.trim() : '';
  if (pedeCodigo && !codigo) {
    _contaMsg('ct-2fa-senha-msg', acao === 'novos' ? 'Digite o código do aplicativo.'
      : 'Digite o código do aplicativo (ou um código de recuperação).', 'error');
    campoCodigo.focus(); return;
  }
  const btn = _contaEl('ct-2fa-senha-btn');
  const rotulo = btn.textContent;
  _contaOcupado = true; btn.disabled = true; btn.textContent = 'Confirmando…';

  // Ativar e trocar de aparelho são o mesmo "iniciar" com a senha junto.
  const url = acao === 'ativar' || acao === 'recadastrar' ? '/api/conta/2fa/iniciar'
    : acao === 'novos' ? '/api/conta/2fa/recuperacao' : '/api/conta/2fa/desligar';
  const r = await _contaApi(url, pedeCodigo ? { senha, codigo } : { senha });
  _contaOcupado = false; btn.disabled = false; btn.textContent = rotulo;
  const erroDeCodigo = !r.ok && r.status === 403 && /^Código/.test(_contaErro(r, ''));
  // erro no CÓDIGO: a senha (certa) fica, e o foco vai para o código
  if (!erroDeCodigo) campo.value = '';
  campoCodigo.value = '';
  if (!r.ok) {
    // 400 que pede o código numa ação que não mostrava o campo: o 2FA foi ligado em outra aba
    // e esta tela ficou velha — relê o estado e fecha a etapa, em vez de repetir o erro.
    // ... e o contrário: o 2FA foi DESLIGADO em outra aba e a ação pedia o código
    if (r.status === 400 && (/código/i.test(_contaErro(r, '')) && !pedeCodigo
                             || /^Ative a verificação/.test(_contaErro(r, '')))) {
      fecharSenha2faConta();
      _contaMsg('ct-2fa-msg', 'A verificação em duas etapas mudou em outra aba ou aparelho. A tela foi atualizada.', 'error');
      _contaRecarregar();
      return;
    }
    _contaMsg('ct-2fa-senha-msg', _contaErro(r, 'Não foi possível concluir a ação.'), 'error');
    (erroDeCodigo ? campoCodigo : campo).focus();
    return;
  }

  _contaPedido = null;
  _contaOcultarSenhas(_contaEl('ct-2fa-senha'));
  _contaEl('ct-2fa-senha').hidden = true;

  if (acao === 'ativar' || acao === 'recadastrar') {
    _contaAbrirCadastro(r.data);
    // "iniciar" MUDA o estado (há um cadastro pendente agora): reler evita a
    // tela dizer uma coisa e o servidor outra se a pessoa cancelar depois.
    _contaRecarregar();
    return;
  }
  if (r.data.seguranca && _conta) _conta.seguranca = r.data.seguranca;
  if (acao === 'novos') {
    _contaMostrarCodigos(r.data.codigos_recuperacao || [], 'novos');
  } else {
    _contaRender2fa();
    _contaMsg('ct-2fa-msg', 'Verificação em duas etapas desativada. Os códigos de recuperação antigos deixaram de valer.', 'ok');
    // O botão focado sumiu junto com o formulário: sem tabindex, focus() num
    // h2 não faz nada e o foco caía no <body> (topo da página).
    const titulo = _contaEl('ct-2fa-titulo');
    if (titulo) { titulo.setAttribute('tabindex', '-1'); titulo.focus(); }
  }
}

function _contaAbrirCadastro(d) {
  _contaSegredo = String(d.segredo || '');
  _contaEl('ct-2fa-segredo').textContent = _contaEmBlocos(_contaSegredo);

  // Sem segno no servidor o QR vem null: a tela vive só do segredo em texto.
  const qrBox = _contaEl('ct-2fa-qr-box');
  const img = _contaEl('ct-2fa-qr');
  if (d.qr && /^data:image\//.test(d.qr)) { img.src = d.qr; qrBox.hidden = false; }
  else { img.removeAttribute('src'); qrBox.hidden = true; }
  _contaEl('ct-2fa-segredo-rotulo').textContent = qrBox.hidden
    ? 'Digite este segredo no aplicativo autenticador'
    : 'Não consegue escanear? Digite este segredo';

  // No celular, o otpauth:// abre o autenticador instalado direto com a conta
  // preenchida — é o caminho de quem está no próprio telefone.
  const link = _contaEl('ct-2fa-uri');
  if (d.uri && /^otpauth:\/\//.test(d.uri)) { link.href = d.uri; link.hidden = false; }
  else { link.removeAttribute('href'); link.hidden = true; }

  _contaEl('ct-2fa-codigo').value = '';
  _contaMsg('ct-2fa-codigo-msg', '', '');
  _contaEl('ct-2fa-cadastro').hidden = false;
  _contaRender2fa();
  _contaEl('ct-2fa-cadastro').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  setTimeout(() => _contaEl('ct-2fa-codigo').focus({ preventScroll: true }), 60);
}

// Some com tudo que é credencial: segredo, QR, link otpauth.
function _contaFecharCadastro() {
  _contaSegredo = '';
  _contaEl('ct-2fa-segredo').textContent = '';
  _contaEl('ct-2fa-qr').removeAttribute('src');
  const link = _contaEl('ct-2fa-uri');
  link.removeAttribute('href'); link.hidden = true;
  _contaEl('ct-2fa-codigo').value = '';
  _contaEl('ct-2fa-cadastro').hidden = true;
}

async function copiarSegredoConta() {
  const ok = await _contaCopiar(_contaSegredo);
  _contaMsg('ct-2fa-codigo-msg', ok
    ? 'Segredo copiado. Cole no aplicativo autenticador.'
    : 'O navegador não liberou a cópia. Selecione o segredo na tela e copie à mão.', ok ? 'ok' : 'error');
}

async function confirmar2faConta(ev) {
  if (ev) ev.preventDefault();
  if (_contaOcupado) return;
  const campo = _contaEl('ct-2fa-codigo');
  const codigo = (campo.value || '').replace(/\s+/g, '');
  if (!/^\d{6}$/.test(codigo)) {
    _contaMsg('ct-2fa-codigo-msg', 'Digite os 6 dígitos que o aplicativo mostra agora.', 'error');
    campo.focus();
    return;
  }
  const btn = _contaEl('ct-2fa-codigo-btn');
  _contaOcupado = true; btn.disabled = true; btn.textContent = 'Confirmando…';
  const r = await _contaApi('/api/conta/2fa/confirmar', { codigo });
  _contaOcupado = false; btn.disabled = false; btn.textContent = 'Confirmar e ativar';
  if (!r.ok) {
    // A mensagem é a do servidor ("Confira o horário do telefone…").
    _contaMsg('ct-2fa-codigo-msg', _contaErro(r, 'Não foi possível confirmar o código.'), 'error');
    campo.value = '';
    campo.focus();
    return;
  }
  // O estado novo entra ANTES de a tela trocar: sem isso havia um instante com
  // "Desligada" em cima e a lista de códigos embaixo — duas telas se
  // contradizendo justo quando a pessoa precisa confiar no que lê.
  // Já estava ativa antes de confirmar = troca de aparelho: a lista de códigos
  // que a pessoa guardou acabou de morrer, e a tela tem de dizer isso.
  const eraTroca = !!(_conta && _conta.seguranca && _conta.seguranca.totp_ativo);
  if (r.data.seguranca && _conta) _conta.seguranca = r.data.seguranca;
  _contaFecharCadastro();
  _contaMostrarCodigos(r.data.codigos_recuperacao || [], eraTroca ? 'troca' : 'cadastro');
  // Confirmar derruba as outras sessões: a lista de baixo mudou.
  _contaRecarregar();
}

async function cancelar2faConta() {
  // Apaga o pendente NO SERVIDOR, não só na tela: limpar só aqui deixava o
  // aviso "você começou o cadastro" voltando a cada visita, com um QR que
  // ninguém mais tem como confirmar. Não pede senha: desistir devolve a conta
  // exatamente ao estado anterior.
  _contaFecharCadastro();
  _contaMsg('ct-2fa-msg', '', '');
  const r = await _contaApi('/api/conta/2fa/cancelar', {});
  if (r.ok && r.data.seguranca && _conta) _conta.seguranca = r.data.seguranca;
  // Falhar aqui não muda nada do que a pessoa pode fazer (o pendente não vale
  // e começar de novo o substitui): um erro vermelho depois de "Cancelar" só
  // assustaria.
  _contaRender2fa();
  _contaEl('ct-2fa-titulo').setAttribute('tabindex', '-1');
  _contaEl('ct-2fa-titulo').focus();
}

function _contaMostrarCodigos(lista, motivo) {
  _contaCodigos = { lista: lista.slice(), motivo };
  _contaEl('ct-2fa-codigos-titulo').textContent = motivo === 'cadastro'
    ? 'Pronto. Agora guarde os códigos de recuperação'
    : motivo === 'troca'
      ? 'Aparelho trocado. Guarde os códigos novos'
      : 'Lista nova de códigos de recuperação';
  _contaEl('ct-2fa-codigos-desc').textContent = motivo === 'cadastro'
    ? 'A verificação está ativa. As outras sessões desta conta foram encerradas. Se for entrar de novo '
      + 'agora, espere o aplicativo trocar de código: o que você acabou de usar não vale duas vezes.'
    : motivo === 'troca'
      ? 'Agora vale só o aplicativo novo. A lista anterior de códigos de recuperação deixou de valer agora '
        + '— inclusive a que você imprimiu ou guardou. Guarde esta no lugar dela. As outras sessões desta '
        + 'conta foram encerradas.'
      : 'A lista anterior deixou de valer agora. Guarde esta no lugar dela.';
  const ul = _contaEl('ct-2fa-lista');
  ul.innerHTML = '';
  for (const c of lista) {
    const li = document.createElement('li');
    li.textContent = c;
    ul.appendChild(li);
  }
  _contaMsg('ct-2fa-codigos-msg', '', '');
  _contaEl('ct-2fa-codigos').hidden = false;
  _contaRender2fa();
  _contaEl('ct-2fa-codigos').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  _contaEl('ct-2fa-codigos').focus({ preventScroll: true });
}

function _contaFecharCodigos() {
  _contaCodigos = null;
  const ul = _contaEl('ct-2fa-lista');
  if (ul) ul.innerHTML = '';
  _contaEl('ct-2fa-codigos').hidden = true;
}

function _contaTextoCodigos() {
  return [
    'Códigos de recuperação — Transcritor',
    `Conta: ${(_conta && _conta.usuario && _conta.usuario.email) || ''}`,
    `Gerados em ${_contaQuando(Date.now() / 1000)}`,
    '',
    'Cada código entra no lugar do aplicativo autenticador e vale UMA vez.',
    'Guarde em lugar seguro e fora do telefone.',
    '',
    ...((_contaCodigos && _contaCodigos.lista) || []),
    '',
  ].join('\n');
}

async function copiarCodigosConta() {
  if (!_contaCodigos) return;
  const ok = await _contaCopiar(_contaCodigos.lista.join('\n'));
  _contaMsg('ct-2fa-codigos-msg', ok
    ? 'Códigos copiados. Cole num lugar seguro agora — eles não aparecem de novo.'
    : 'O navegador não liberou a cópia. Use o botão de baixar, ou copie à mão.', ok ? 'ok' : 'error');
}

function baixarCodigosConta() {
  if (!_contaCodigos) return;
  // Gerado no navegador: o conteúdo já está na tela e não passa pelo servidor.
  const url = URL.createObjectURL(new Blob([_contaTextoCodigos()], { type: 'text/plain;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = 'codigos-de-recuperacao-transcritor.txt';
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Revogar na mesma volta cancelaria o download em alguns navegadores.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  _contaMsg('ct-2fa-codigos-msg', 'Arquivo baixado. Guarde-o fora do telefone que gera os códigos.', 'ok');
}

function fecharCodigosConta() {
  _contaFecharCodigos();
  _contaRender2fa();
  _contaMsg('ct-2fa-msg', 'Verificação em duas etapas ativa.', 'ok');
  const t = _contaEl('ct-2fa-titulo');
  t.setAttribute('tabindex', '-1');
  t.focus();
}

// ── 4. Sessões ─────────────────────────────────────────────────
function _contaRenderSessoes() {
  const lista = _contaEl('ct-sessoes-lista');
  if (!lista) return;
  const sessoes = (_conta && Array.isArray(_conta.sessoes)) ? _conta.sessoes : [];
  const n = _contaEl('ct-sessoes-n');
  if (n) n.textContent = sessoes.length ? `(${sessoes.length})` : '';
  const outras = sessoes.filter(s => !s.atual).length;
  _contaEl('ct-sessoes-todas').hidden = outras === 0;
  if (!sessoes.length) {
    lista.innerHTML = '<div class="subs-empty"><p class="subs-empty-text">Nenhuma sessão ativa.</p></div>';
    return;
  }
  // Tudo que vem do servidor passa por esc(): o user agent é texto livre do navegador.
  lista.innerHTML = sessoes.map(s => {
    const atual = !!s.atual;
    const meta = [
      `entrou ${esc(_contaQuandoCurto(s.criado_em))}`,
      `último uso ${esc(_contaQuandoCurto(s.visto_em))}`,
      s.ip ? `IP ${esc(s.ip)}` : '',
    ].filter(Boolean).join(' · ');
    return `<div class="integ-row ct-sessao${atual ? ' is-atual' : ''}">
      <div class="integ-row-main">
        <div class="integ-row-title">${esc(_contaAparelho(s.user_agent))}
          ${atual ? '<span class="integ-pill is-on">Este aparelho</span>' : ''}</div>
        <div class="integ-row-meta">${meta}</div>
      </div>
      ${atual ? '' : `<button type="button" class="btn btn-ghost ct-btn-perigo" data-sid="${esc(s.id)}"
        aria-label="Encerrar a sessão ${esc(_contaAparelho(s.user_agent))}" onclick="encerrarSessaoConta(this)">Encerrar</button>`}
    </div>`;
  }).join('');
}

async function encerrarSessaoConta(btn) {
  const id = btn && btn.dataset ? btn.dataset.sid : '';
  if (!id) return;
  btn.disabled = true;
  const r = await _contaApi('/api/conta/sessoes/encerrar', { id });
  if (!r.ok) {
    btn.disabled = false;
    if (r.status === 404) {
      // A sessão já caiu (expirou, foi encerrada em outra aba ou por "Encerrar
      // todas as outras" em outro aparelho): relê a lista, senão a linha velha
      // ficava na tela e cada clique dava o mesmo erro.
      await _contaRecarregar();
      _contaMsg('ct-sessoes-msg', 'Essa sessão já tinha sido encerrada. A lista foi atualizada.', 'ok');
      return;
    }
    _contaMsg('ct-sessoes-msg', _contaErro(r, 'Não foi possível encerrar a sessão.'), 'error');
    return;
  }
  _contaMsg('ct-sessoes-msg', 'Sessão encerrada. Aquele aparelho vai precisar entrar de novo.', 'ok');
  await _contaRecarregar();
  _contaEl('ct-sessoes-titulo').setAttribute('tabindex', '-1');
  _contaEl('ct-sessoes-titulo').focus();
}

async function encerrarOutrasSessoesConta() {
  const ok = await showConfirm({
    title: 'Encerrar as outras sessões',
    message: 'Todos os outros aparelhos e navegadores em que você entrou vão precisar entrar de novo. Este continua conectado.',
    confirmText: 'Encerrar todas',
    danger: true,
  });
  if (!ok) return;
  const r = await _contaApi('/api/conta/sessoes/encerrar', { todas: true });
  if (!r.ok) {
    _contaMsg('ct-sessoes-msg', _contaErro(r, 'Não foi possível encerrar as sessões.'), 'error');
    return;
  }
  const n = Number(r.data.encerradas || 0);
  _contaMsg('ct-sessoes-msg', n === 1 ? '1 sessão encerrada.' : `${n} sessões encerradas.`, 'ok');
  await _contaRecarregar();
  // Sem outras sessões, o próprio botão (que tinha o foco) some: leva o foco
  // ao título da seção, como encerrarSessaoConta, em vez de deixá-lo no <body>.
  const titulo = _contaEl('ct-sessoes-titulo');
  if (titulo) { titulo.setAttribute('tabindex', '-1'); titulo.focus(); }
}

// Ao sair da página (menu, Sair, fechar a aba), tudo que é credencial sai do
// DOM e da memória: o segredo e o QR do cadastro, a lista de códigos e o que
// estiver nos campos de senha. Sem isto, a página ia inteira para o cache de
// voltar/avançar e quem apertasse Voltar depois do logout, num computador
// compartilhado, via os códigos na tela. A página volta do cache? Recarrega:
// com a sessão encerrada, o servidor manda para o login.
function _contaLimparAoSair() {
  try { _contaFecharCodigos(); } catch { /* elemento ausente: nada a limpar */ }
  try { _contaFecharCadastro(); } catch { /* idem */ }
  document.querySelectorAll('.ct-input-senha').forEach(c => { c.value = ''; });
  _contaOcultarSenhas();
}
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('pagehide', _contaLimparAoSair);
  window.addEventListener('pageshow', (ev) => {
    if (ev && ev.persisted) { try { window.location.reload(); } catch { /* fica limpo */ } }
  });
}

PAGE_INIT = async () => {
  await carregarConta();
  // Veio de um link "ative o 2FA" (ex.: Conta > Usuários respondeu precisa_2fa):
  // já leva a pessoa até a seção certa.
  if (location.hash === '#2fa') {
    const sec = _contaEl('ct-2fa');
    if (sec) sec.scrollIntoView({ block: 'start' });
  }
};
