// ═══════════════════════════════════════════════════════════════
//  ROTEIROS — ponto de entrada da página /roteiros
// ═══════════════════════════════════════════════════════════════
// A tela vive em static/roteiros.js (carregado antes deste arquivo).
PAGE_INIT = async () => {
  const root = document.getElementById('rt-root');
  if (root && window.Roteiros) window.Roteiros.mount(root);
};
