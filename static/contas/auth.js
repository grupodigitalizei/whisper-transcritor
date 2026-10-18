/* ══════════════════════════════════════════════════════════════════
   Telas sem sessão: /login, /recuperar-senha, /redefinir-senha
   ══════════════════════════════════════════════════════════════════
   Um arquivo só para as três páginas; quem decide o que roda é o
   `data-tela` do <body>. Não usa common.js de propósito: ele supõe sessão
   (menu, /api/me, embrulho de CSRF) e aqui ainda não existe nenhuma — as
   quatro rotas chamadas daqui são isentas de CSRF (a checagem de Origin
   do servidor continua valendo para elas).

   ================== O QUE ESTAS TELAS NÃO PODEM ESTRAGAR ==================
   O servidor responde IGUAL para e-mail desconhecido, senha errada e conta
   sem senha, e o "esqueci" responde igual com e sem conta. A tela mostra a
   frase que o SERVIDOR escreveu, sem interpretar: nunca escreva aqui
   "e-mail não cadastrado" ou qualquer coisa que separe os casos — isso
   desfaria, na interface, uma proteção que o servidor tem. O mesmo vale
   para o passo do código (separar "código errado" de "esta conta não tem
   2FA" diria quem usa 2FA). As validações locais são só as que o servidor
   também faz e não dizem nada sobre a conta.
   ══════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  const SENHA_MIN = 10;   // contas.SENHA_MIN — o servidor confere de novo
  const SENHA_MAX = 256;  // contas.SENHA_MAX
  const FALHA_REDE = 'Servidor fora do ar. Tente de novo em instantes.';

  const $ = (id) => document.getElementById(id);

  /* ───────────────────────────── utilitários ───────────────────────────── */

  // POST JSON para a mesma origem. Devolve {res, dados}; erro de rede sobe
  // (quem chama mostra FALHA_REDE). Corpo que não é JSON vira {}.
  async function postar(url, corpo) {
    const res = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      body: JSON.stringify(corpo),
    });
    let dados = {};
    try { dados = (await res.json()) || {}; } catch { dados = {}; }
    return { res, dados };
  }

  // A frase do servidor, inteira. O 422 do FastAPI traz `detail` em lista
  // (validação de tipo) — isso não é frase para gente, então vale a local.
  function textoErro(dados, alternativa) {
    const d = dados && dados.detail;
    return typeof d === 'string' && d.trim() ? d : alternativa;
  }

  function mensagem(el, texto, tipo) {
    if (!el) return;
    el.textContent = texto || '';
    el.className = 'login-msg' + (texto ? ' is-' + (tipo || 'error') : '');
  }

  function marcarInvalido(campos, invalido) {
    for (const c of campos) {
      if (!c) continue;
      if (invalido) c.setAttribute('aria-invalid', 'true');
      else c.removeAttribute('aria-invalid');
    }
  }

  // Botão ocupado: desabilita e troca o texto; devolve a função que desfaz.
  // O foco no campo só pode ser devolvido DEPOIS de desfazer: focus() em
  // campo/fieldset desabilitado não levanta erro, só não faz nada (bug real
  // do GC — campo limpo e sem foco, leitor de tela perdia o lugar).
  function ocupar(botao, texto) {
    const original = botao.textContent;
    botao.disabled = true;
    botao.textContent = texto;
    botao.setAttribute('aria-busy', 'true');
    return () => {
      botao.disabled = false;
      botao.textContent = original;
      botao.removeAttribute('aria-busy');
    };
  }

  function focar(el, selecionar) {
    if (!el) return;
    try { el.focus({ preventScroll: false }); } catch { el.focus(); }
    if (selecionar && typeof el.select === 'function') el.select();
  }

  // Contagem em pontos de código (o que o Python conta em len()), não em
  // unidades UTF-16: um emoji vale 1 lá e 2 em `.length`.
  const tamanho = (s) => Array.from(s || '').length;

  // Botão do olho: qualquer `[data-mostrar="<id do campo>"]`. Sem onclick
  // inline (as páginas não têm script inline além do tema).
  function instalarOlhos() {
    document.querySelectorAll('[data-mostrar]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const campo = $(btn.dataset.mostrar);
        if (!campo) return;
        const mostrar = campo.type === 'password';
        campo.type = mostrar ? 'text' : 'password';
        const rotulo = mostrar ? 'Ocultar senha' : 'Mostrar senha';
        btn.setAttribute('aria-label', rotulo);
        btn.title = rotulo;
        btn.setAttribute('aria-pressed', mostrar ? 'true' : 'false');
        btn.classList.toggle('is-on', mostrar);
      });
    });
  }

  // Ao sair da página com a senha visível, ela volta a ser senha: o
  // navegador pode guardar a página no cache de voltar/avançar.
  function esconderSenhas() {
    document.querySelectorAll('[data-mostrar]').forEach((btn) => {
      const campo = $(btn.dataset.mostrar);
      if (campo && campo.type === 'text') btn.click();
    });
  }

  // Destino que veio do servidor: só caminho da própria origem. Barra
  // "//outro.site" e "javascript:" mesmo vindo do nosso backend — custa uma
  // linha e fecha a porta de um redirecionamento aberto se algo mudar lá.
  function destinoSeguro(caminho) {
    const c = typeof caminho === 'string' ? caminho : '';
    if (!c.startsWith('/') || c.startsWith('//') || c.startsWith('/\\')) return '/';
    return c;
  }

  /* ──────────────────────────────── login ──────────────────────────────── */

  function telaLogin() {
    const etapaSenha = $('etapa-senha');
    const etapaCodigo = $('etapa-codigo');
    const formSenha = $('form-senha');
    const formCodigo = $('form-codigo');
    const email = $('login-email');
    const senha = $('login-senha');
    const codigo = $('codigo-2fa');
    const msgSenha = $('msg-senha');
    const msgCodigo = $('msg-codigo');
    const botaoSenha = $('enviar-senha');
    const botaoCodigo = $('enviar-codigo');

    // O desafio é o passe curto da etapa 2. Fica SÓ nesta variável (nem URL,
    // nem storage): fechou a aba, acabou. É ele — e não um booleano — que
    // diz em que etapa a tela está: um booleano poderia ficar "verdadeiro"
    // com o desafio já perdido.
    let desafio = '';
    let enviando = false;

    function irParaSenha(texto, tipo) {
      desafio = '';
      codigo.value = '';
      marcarInvalido([codigo], false);
      mensagem(msgCodigo, '');
      etapaCodigo.hidden = true;
      etapaSenha.hidden = false;
      document.title = 'Entrar — Transcritor';
      mensagem(msgSenha, texto || '', tipo);
      // E-mail já preenchido: o próximo passo é a senha.
      focar(email.value.trim() ? senha : email);
    }

    function irParaCodigo() {
      $('codigo-usuario').value = email.value.trim();
      $('codigo-email').textContent = email.value.trim();
      codigo.value = '';
      marcarInvalido([codigo], false);
      mensagem(msgCodigo, '');
      mensagem(msgSenha, '');
      etapaSenha.hidden = true;
      etapaCodigo.hidden = false;
      document.title = 'Confirme que é você — Transcritor';
      focar(codigo);
    }

    // Fim das duas etapas. O aviso de código de recuperação vai pelo mesmo
    // canal que o app já usa para toast entre páginas (`wt:flash` do
    // common.js): quem entrou pela lista de papel perdeu o telefone, e
    // descobrir que acabaram os códigos no dia em que se usa o último é o
    // pior momento possível.
    function entrou(dados) {
      if (dados.usou_recuperacao) {
        const n = Number(dados.codigos_restantes);
        let texto;
        if (!Number.isFinite(n)) {
          texto = 'Você entrou com um código de recuperação. Ele não vale mais.';
        } else if (n <= 0) {
          texto = 'Você entrou com um código de recuperação; era o último. Gere novos em Minha conta.';
        } else {
          texto = `Você entrou com um código de recuperação; ${n === 1 ? 'resta 1' : `restam ${n}`}.`;
        }
        try {
          sessionStorage.setItem('wt:flash', JSON.stringify({ msg: texto, type: n <= 0 ? 'error' : '' }));
        } catch { /* sem storage: o aviso some, a entrada não */ }
      }
      // A senha sai do campo antes de trocar de página (cache de voltar).
      senha.value = '';
      window.location.replace(destinoSeguro(dados.pagina_inicial));
    }

    formSenha.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (enviando) return;
      const valorEmail = email.value.trim();
      // A senha NÃO é aparada: espaço nas pontas faz parte dela.
      const valorSenha = senha.value;
      marcarInvalido([email, senha], false);

      // Espelha a validação do servidor (mesmas frases).
      if (!valorEmail.includes('@')) {
        mensagem(msgSenha, 'Informe um e-mail válido.');
        marcarInvalido([email], true);
        focar(email);
        return;
      }
      if (!valorSenha) {
        mensagem(msgSenha, 'Digite sua senha para entrar.');
        marcarInvalido([senha], true);
        focar(senha);
        return;
      }

      enviando = true;
      mensagem(msgSenha, '');
      const soltar = ocupar(botaoSenha, 'Verificando...');
      let campoComErro = null;
      try {
        const { res, dados } = await postar('/api/auth/login', { email: valorEmail, senha: valorSenha });
        if (res.ok && dados.precisa_2fa && dados.desafio) {
          desafio = String(dados.desafio);
          // A senha sai da memória aqui: já cumpriu o papel, e a etapa 2
          // pode demorar (achar o telefone, o papel dos códigos). Quem voltar
          // digita de novo — preço pequeno perto de deixá-la numa tela parada.
          senha.value = '';
          soltar();
          enviando = false;
          irParaCodigo();
          return;
        }
        if (res.ok && dados.ok) {
          botaoSenha.textContent = 'Entrando...';
          entrou(dados);
          return;  // botão fica ocupado até a página trocar
        }
        // Recusa: a frase do servidor (401 genérico, 429 com os minutos).
        mensagem(msgSenha, textoErro(dados, 'Não foi possível entrar.'));
        senha.value = '';
        campoComErro = res.status === 400 && /e-?mail/i.test(String(dados.detail || '')) ? email : senha;
      } catch {
        mensagem(msgSenha, FALHA_REDE);
        campoComErro = senha;
      }
      soltar();
      enviando = false;
      if (campoComErro) {
        marcarInvalido([campoComErro], true);
        focar(campoComErro, campoComErro === email);
      }
    });

    formCodigo.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (enviando) return;
      if (!desafio) { irParaSenha('Entre novamente com e-mail e senha.'); return; }
      const valor = codigo.value.trim();
      marcarInvalido([codigo], false);
      if (!valor) {
        mensagem(msgCodigo, 'Digite o código.');
        marcarInvalido([codigo], true);
        focar(codigo);
        return;
      }

      enviando = true;
      mensagem(msgCodigo, '');
      const soltar = ocupar(botaoCodigo, 'Confirmando...');
      const voltar = $('voltar-senha');
      voltar.disabled = true;
      try {
        const { res, dados } = await postar('/api/auth/2fa', { desafio, codigo: valor });
        if (res.ok && dados.ok) {
          botaoCodigo.textContent = 'Entrando...';
          entrou(dados);
          return;
        }
        const texto = textoErro(dados, 'Não foi possível confirmar o código.');
        soltar();
        voltar.disabled = false;
        enviando = false;
        // 429: o desafio morreu (teto de tentativas). Continuar no campo do
        // código não leva a lugar nenhum — o servidor recusaria até o código
        // certo. Volta para a senha levando a frase do servidor, que já diz
        // se dá para entrar de novo agora ou quantos minutos faltam.
        if (res.status === 429) {
          irParaSenha(texto);
          return;
        }
        mensagem(msgCodigo, texto);
        codigo.value = '';
        marcarInvalido([codigo], true);
        focar(codigo);
      } catch {
        soltar();
        voltar.disabled = false;
        enviando = false;
        mensagem(msgCodigo, FALHA_REDE);
        focar(codigo);
      }
    });

    // Sem esta saída, quem digitou o e-mail errado de uma conta que existe
    // fica preso pedindo um código que nunca vai ter.
    $('voltar-senha').addEventListener('click', () => { if (!enviando) irParaSenha(''); });

    // Digitar de novo apaga o "recusado" do campo (a frase fica até o
    // próximo envio, para quem usa leitor de tela poder relê-la).
    [email, senha, codigo].forEach((c) => c.addEventListener('input', () => marcarInvalido([c], false)));

    focar(email.value.trim() ? senha : email);
  }

  /* ──────────────────────────── esqueci a senha ─────────────────────────── */

  function telaRecuperar() {
    const form = $('form-recuperar');
    const email = $('recuperar-email');
    const msg = $('msg-recuperar');
    const botao = $('enviar-recuperar');
    let enviando = false;

    function pedidoFeito(minutos) {
      const n = Number(minutos);
      const prazo = Number.isFinite(n) && n > 0
        ? `que vale por ${n} ${n === 1 ? 'minuto' : 'minutos'}`
        : 'que vale por pouco tempo';
      // UMA frase para todo e-mail — com conta, sem conta ou barrado pelo
      // limite (o servidor também responde igual nos três).
      $('texto-enviado').textContent =
        `Se houver uma conta com este e-mail, enviamos um link ${prazo}. ` +
        'Confira também o spam. Sem e-mail? Peça o link ao administrador.';
      $('etapa-pedido').hidden = true;
      $('etapa-enviado').hidden = false;
      // O painel já tem "Voltar para o login" como ação principal.
      $('rodape-voltar').hidden = true;
      focar($('titulo-enviado'));
    }

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (enviando) return;
      const valor = email.value.trim();
      marcarInvalido([email], false);
      if (!valor.includes('@')) {
        mensagem(msg, 'Informe um e-mail válido.');
        marcarInvalido([email], true);
        focar(email);
        return;
      }
      enviando = true;
      mensagem(msg, '');
      const soltar = ocupar(botao, 'Enviando...');
      try {
        const { res, dados } = await postar('/api/auth/esqueci', { email: valor });
        soltar();
        enviando = false;
        if (res.ok && dados.ok) { pedidoFeito(dados.minutos); return; }
        mensagem(msg, textoErro(dados, 'Não foi possível concluir o pedido.'));
      } catch {
        soltar();
        enviando = false;
        mensagem(msg, FALHA_REDE);
      }
      marcarInvalido([email], true);
      focar(email);
    });

    $('outro-email').addEventListener('click', () => {
      $('etapa-enviado').hidden = true;
      $('etapa-pedido').hidden = false;
      $('rodape-voltar').hidden = false;
      mensagem(msg, '');
      focar(email, true);
    });

    email.addEventListener('input', () => marcarInvalido([email], false));
    focar(email);
  }

  /* ─────────────────── criar senha (convite) / nova senha ────────────────── */

  function telaRedefinir() {
    // O token é um passe para a conta. Sai da barra de endereço na hora
    // (histórico, print, quem olha por cima do ombro, extensão que lê a
    // URL) e fica só nesta variável. Recarregar a página perde o token — é
    // de propósito: o link do e-mail continua valendo até ser usado.
    let token = '';
    let convite = false;
    try {
      const params = new URLSearchParams(window.location.search);
      token = (params.get('token') || '').trim();
      convite = params.get('convite') === '1';
    } catch { token = ''; }
    if (window.location.search) {
      try {
        history.replaceState(null, '', window.location.pathname + window.location.hash);
      } catch { /* navegador sem history: o token fica na URL, o resto segue */ }
    }

    const etapaSenha = $('etapa-senha-nova');
    const etapaPronto = $('etapa-pronto');
    const etapaRuim = $('etapa-link-ruim');
    const form = $('form-redefinir');
    const nova = $('senha-nova');
    const repetir = $('senha-repetir');
    const msg = $('msg-redefinir');
    const botao = $('enviar-redefinir');
    let enviando = false;

    function linkRuim(titulo, texto) {
      token = '';
      $('titulo-link-ruim').textContent = titulo;
      $('texto-link-ruim').textContent = texto;
      etapaSenha.hidden = true;
      etapaPronto.hidden = true;
      etapaRuim.hidden = false;
      document.title = titulo + ' — Transcritor';
      focar($('titulo-link-ruim'));
    }

    if (!token) {
      linkRuim('Link incompleto', 'Link incompleto. Peça um novo.');
      return;
    }

    const titulo = convite ? 'Crie sua senha' : 'Crie uma nova senha';
    $('titulo-senha-nova').textContent = titulo;
    $('sub-senha-nova').textContent = convite
      ? 'Você foi convidado para o Transcritor. Escolha a senha que vai usar para entrar.'
      : 'Escolha uma senha nova para a sua conta. Ao salvar, todos os aparelhos conectados saem.';
    document.title = titulo + ' — Transcritor';
    etapaRuim.hidden = true;
    etapaSenha.hidden = false;

    function recusar(texto, campo) {
      mensagem(msg, texto);
      marcarInvalido([campo], true);
      focar(campo);
    }

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (enviando) return;
      if (!token) { linkRuim('Link incompleto', 'Link incompleto. Peça um novo.'); return; }
      // Sem strip(): espaço nas pontas é parte da senha, aqui e no servidor.
      const a = nova.value;
      const b = repetir.value;
      marcarInvalido([nova, repetir], false);
      if (!a) return recusar('Digite a nova senha.', nova);
      if (tamanho(a) < SENHA_MIN) return recusar(`A senha precisa ter pelo menos ${SENHA_MIN} caracteres.`, nova);
      if (tamanho(a) > SENHA_MAX) {
        return recusar(`A senha passou do limite: ${tamanho(a)} caracteres, o máximo é ${SENHA_MAX}.`, nova);
      }
      if (a !== b) return recusar('As duas senhas não são iguais.', repetir);

      enviando = true;
      mensagem(msg, '');
      const soltar = ocupar(botao, 'Salvando...');
      try {
        const { res, dados } = await postar('/api/auth/redefinir', { token, senha: a });
        soltar();
        enviando = false;
        if (res.ok && dados.ok) {
          // Link gasto: some da memória junto com as senhas digitadas.
          token = '';
          nova.value = '';
          repetir.value = '';
          esconderSenhas();
          etapaSenha.hidden = true;
          etapaPronto.hidden = false;
          $('rodape-voltar').hidden = true;  // "Ir para o login" já é a ação
          document.title = 'Senha criada — Transcritor';
          focar($('titulo-pronto'));
          return;
        }
        const texto = textoErro(dados, 'Não foi possível salvar a senha.');
        // Senha curta/longa NÃO queima o link (o servidor valida antes de
        // consumir) — fica no formulário. Link inválido/expirado/usado não
        // tem conserto aqui: troca para o aviso com o caminho de pedir outro.
        if (res.status === 400 && /link/i.test(texto)) {
          linkRuim('Link inválido', texto);
          return;
        }
        recusar(texto, nova);
      } catch {
        soltar();
        enviando = false;
        mensagem(msg, FALHA_REDE);
        focar(nova);
      }
    });

    [nova, repetir].forEach((c) => c.addEventListener('input', () => marcarInvalido([c], false)));
    focar(nova);
  }

  /* ──────────────────────────────── início ─────────────────────────────── */

  function iniciar() {
    instalarOlhos();
    const tela = document.body && document.body.dataset.tela;
    if (tela === 'login') telaLogin();
    else if (tela === 'recuperar') telaRecuperar();
    else if (tela === 'redefinir') telaRedefinir();

    window.addEventListener('pagehide', esconderSenhas);
    // Voltou pelo cache de voltar/avançar (o servidor manda no-store, mas
    // nem todo navegador respeita) com o botão ainda "Entrando..." e o
    // desafio antigo na memória: recarrega para começar limpo. Na tela de
    // senha nova não — recarregar perderia o token (ver telaRedefinir).
    window.addEventListener('pageshow', (ev) => {
      if (ev.persisted && tela !== 'redefinir') window.location.reload();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();
})();
