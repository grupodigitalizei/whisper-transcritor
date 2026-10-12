// ═══════════════════════════════════════════════════════════════
//  CONFIGURAÇÕES DE IA — ponto de entrada de /admin/ia e /admin/ia/uso
// ═══════════════════════════════════════════════════════════════
// A tela vive em static/car-admin.js (carregado ANTES deste arquivo). Página
// só de administrador: o servidor já redireciona a equipe e as APIs
// /api/admin/ia* respondem 403; aqui é só a segunda trava da interface.
PAGE_INIT = async () => {
  if (!_me.is_admin) { goToPage('transcricoes'); return; }
  if (typeof CarAdmin !== 'undefined') CarAdmin.init(document.getElementById('car-admin-root'));
};
