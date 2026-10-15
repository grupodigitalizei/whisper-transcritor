// ═══════════════════════════════════════════════════════════════
//  VÍDEOS SALVOS — ponto de entrada da página /videos-salvos
// ═══════════════════════════════════════════════════════════════
// A tela vive em static/videos-salvos.js (carregado antes deste arquivo).
// Admin e equipe usam (cada papel vê os próprios vídeos); a seção sai de ?v=.
PAGE_INIT = async () => {
  const root = document.getElementById('vs-root');
  if (root && window.VideosSalvos) window.VideosSalvos.mount(root);
};
