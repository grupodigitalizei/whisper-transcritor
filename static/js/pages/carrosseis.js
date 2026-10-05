// ═══════════════════════════════════════════════════════════════
//  CARROSSÉIS — ponto de entrada da página /carrosseis
// ═══════════════════════════════════════════════════════════════
// A tela em si vive em static/carousel*.js (núcleo, lista, criar, editor e
// painéis), carregados só nesta página e ANTES deste arquivo. Aqui só se decide
// o que abrir: o link compartilhado (/carrosseis?carrossel=<token>, aberto por
// qualquer sessão logada, somente leitura) ou a lista do admin.
PAGE_INIT = async () => {
  let token = '';
  try { token = new URLSearchParams(location.search).get('carrossel') || ''; } catch { /* sem busca */ }
  if (/^[A-Za-z0-9_-]{6,128}$/.test(token)) {
    if (typeof openCarouselShare === 'function') await openCarouselShare(token);
    return;
  }
  if (!_me.is_admin) { goToPage('transcricoes'); return; }   // a equipe só entra por link compartilhado
  if (typeof initCarouselTab === 'function') initCarouselTab();
};
