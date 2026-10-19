// ═══════════════════════════════════════════════════════════════
//  CONFIGURAÇÕES E INTEGRAÇÕES → Geral (/configuracoes)
// ═══════════════════════════════════════════════════════════════
// O conteúdo é o antigo modal Configurações (paralelismo, status das IAs, Área Pública);
// as funções continuam em common.js (loadSettingsPanel, saveSettings).
PAGE_INIT = async () => {
  if (!_me.is_admin) { goToPage('transcricoes'); return; }
  await loadSettingsPanel();
};
