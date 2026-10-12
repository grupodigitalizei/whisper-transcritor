// ═══════════════════════════════════════════════════════════════
//  CARROSSÉIS — ponto de entrada das páginas /carrosseis*, /c/<token>
// ═══════════════════════════════════════════════════════════════
// As telas vivem em static/carousel*.js (núcleo, identidades, lista, criar,
// editor e painéis), carregados só aqui e ANTES deste arquivo. Admin e equipe
// usam o módulo (cada papel vê os próprios carrosséis); a tela certa sai da URL.
PAGE_INIT = async () => {
  if (typeof initCarouselTab === 'function') initCarouselTab();
};
