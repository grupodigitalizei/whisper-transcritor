// ═══════════════════════════════════════════════════════════════
//  CONFIGURAÇÕES E INTEGRAÇÕES → Roteiros (/configuracoes/roteiros)
// ═══════════════════════════════════════════════════════════════
// A tela vive em static/roteiros.js (Roteiros.mountConfig). Só admin: o servidor já
// redireciona a equipe e /api/roteiros/admin/* responde 403.
PAGE_INIT = async () => {
  if (!_me.is_admin) { goToPage('roteiros'); return; }
  const root = document.getElementById('rt-root');
  if (root && window.Roteiros) window.Roteiros.mountConfig(root);
};
