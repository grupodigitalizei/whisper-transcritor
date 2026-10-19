"""contas.modulos: catálogo de módulos (abas), concessão por usuário e a
checagem de rota que o middleware usa.

O catálogo mora em contas/modulos.py como texto, sem importar whisper-app (evita
import circular). O preço disso é poder divergir das páginas de verdade — o
primeiro teste existe para pegar exatamente essa divergência.
"""
import importlib.util
import os
import sys
import types

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
sys.modules.setdefault("whisper", types.ModuleType("whisper"))
_spec = importlib.util.spec_from_file_location("wa_contas_modulos", os.path.join(_ROOT, "whisper-app.py"))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

from contas import ContaErro, auditoria, db, modulos, usuarios  # noqa: E402

CONCEDIVEIS = ("transcricoes", "videos-salvos", "biblioteca", "download", "carrosseis", "roteiros")
TODOS = frozenset(CONCEDIVEIS)


# ── catálogo x páginas reais ─────────────────────────────────────────────
def test_catalogo_bate_com_as_paginas_do_app():
    for m in modulos.CATALOGO:
        for pid in m.paginas:
            assert pid in wa._PAGES, f"módulo {m.chave}: página {pid} não existe em _PAGES"
            rota, _titulo, admin_only, _script = wa._PAGES[pid]
            assert rota in m.rotas_pagina, f"{pid}: rota {rota} fora de {m.rotas_pagina}"
            assert admin_only == m.so_admin, f"{pid}: admin_only={admin_only}, so_admin={m.so_admin}"


def test_paginas_novas_conta_e_usuarios():
    assert wa._PAGES["conta"][0] == "/conta" and wa._PAGES["conta"][2] is False
    assert wa._PAGES["usuarios"][0] == "/admin/usuarios" and wa._PAGES["usuarios"][2] is True
    assert "conta" in modulos.PAGINAS_SEMPRE


def test_toda_pagina_do_app_esta_no_catalogo_ou_e_sempre_liberada():
    # Página nova sem módulo ficaria aberta para qualquer logado sem ninguém notar.
    do_catalogo = {pid for m in modulos.CATALOGO for pid in m.paginas}
    assert set(wa._PAGES) <= do_catalogo | set(modulos.PAGINAS_SEMPRE)


def test_concediveis_e_padrao():
    assert modulos.CONCEDIVEIS == CONCEDIVEIS
    assert tuple(modulos.PADRAO_NOVO_USUARIO) == CONCEDIVEIS
    assert modulos.chaves() == [m.chave for m in modulos.CATALOGO]
    assert all(not modulos.obter(k).so_admin for k in CONCEDIVEIS)
    assert modulos.obter("usuarios").so_admin is True
    assert modulos.obter("nao-existe") is None


def test_catalogo_publico():
    cat = modulos.catalogo_publico()
    assert [c["chave"] for c in cat] == modulos.chaves()
    assert all(set(c) == {"chave", "rotulo", "so_admin"} for c in cat)
    assert next(c for c in cat if c["chave"] == "carrosseis")["rotulo"] == "Carrosséis"


def test_modulo_da_pagina():
    assert modulos.modulo_da_pagina("carrosseis") == "carrosseis"
    assert modulos.modulo_da_pagina("usuarios") == "usuarios"
    assert modulos.modulo_da_pagina("conta") is None
    assert modulos.modulo_da_pagina("inexistente") is None


# ── bloqueio ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("chave", CONCEDIVEIS)
def test_bloqueio_de_cada_modulo_concedivel(chave):
    m = modulos.obter(chave)
    sem = TODOS - {chave}
    for rota in m.rotas_pagina:
        if rota.endswith("/"):
            caminhos = [rota + "abc"]
        else:
            caminhos = [rota, rota + "/sub"]
        for p in caminhos:
            assert modulos.bloqueio(p, sem, False) == chave, p
            assert modulos.bloqueio(p, TODOS, False) is None, p
            assert modulos.bloqueio(p, frozenset(), True) is None, p     # admin nunca
    for prefixo in m.prefixos_api:
        for p in (prefixo, prefixo + "/123", prefixo + "?x=1"):
            assert modulos.bloqueio(p, sem, False) == chave, p
            assert modulos.bloqueio(p, TODOS, False) is None, p
            assert modulos.bloqueio(p, frozenset(), True) is None, p


def test_rota_de_pagina_nao_casa_por_prefixo_solto():
    # "/carrosseisx" não é "/carrosseis": só igual ou com "/" depois.
    assert modulos.bloqueio("/carrosseisx", frozenset(), False) is None
    assert modulos.bloqueio("/downloads", frozenset(), False) is None


def test_carrosseis_cobre_link_compartilhado_e_apis_irmas():
    sem = TODOS - {"carrosseis"}
    assert modulos.bloqueio("/c/abcdef123", sem, False) == "carrosseis"
    assert modulos.bloqueio("/carrosseis/novo", sem, False) == "carrosseis"
    assert modulos.bloqueio("/api/carousel-share/x", sem, False) == "carrosseis"
    assert modulos.bloqueio("/api/carousel-identities", sem, False) == "carrosseis"


def test_modulo_so_admin_bloqueia_nao_admin_mesmo_com_tudo():
    assert modulos.bloqueio("/admin/usuarios", TODOS, False) == "usuarios"
    assert modulos.bloqueio("/api/contas/admin/usuarios", TODOS, False) == "usuarios"
    assert modulos.bloqueio("/enviar", TODOS, False) == "enviar"
    assert modulos.bloqueio("/admin/usuarios", frozenset(), True) is None


def test_biblioteca_barra_apagar_e_baixar_em_lote_mas_nao_as_rotas_divididas():
    # Apagar, baixar com extras e baixar em ZIP são só da tela da Biblioteca:
    # sem o módulo, nem pela API. Baixar o original e abrir os extras são
    # usados também pela aba Transcrições — ficam com a checagem de acesso ao
    # item (_require_file_access), como antes.
    sem = TODOS - {"biblioteca"}
    for p in ("/api/delete-media/a.mp4", "/api/download-media-full/a.mp4",
              "/api/download-media-zip", "/api/media-history"):
        assert modulos.bloqueio(p, sem, False) == "biblioteca", p
        assert modulos.bloqueio(p, TODOS, False) is None, p
    for p in ("/api/download-media/a.mp4", "/api/media-extra/a.mp4/srt"):
        assert modulos.bloqueio(p, sem, False) is None, p


def test_caminho_fora_dos_modulos_nao_e_bloqueado():
    # As checagens antigas de admin continuam valendo para o resto. E a
    # limitação documentada: /api/history é compartilhada, o módulo
    # transcricoes não a barra.
    for p in ("/api/history", "/api/me", "/conta", "/api/conta", "/static/style.css", "/"):
        assert modulos.bloqueio(p, frozenset(), False) is None, p


# ── página inicial ───────────────────────────────────────────────────────
@pytest.mark.parametrize("tem, esperado", [
    (TODOS, "/transcricoes"),
    (TODOS - {"transcricoes"}, "/videos-salvos"),
    (frozenset({"biblioteca", "carrosseis"}), "/biblioteca"),
    (frozenset({"download"}), "/download"),
    (frozenset({"carrosseis"}), "/carrosseis"),
    (frozenset(), "/conta"),
])
def test_pagina_inicial(tem, esperado):
    assert modulos.pagina_inicial(tem, False) == esperado


def test_pagina_inicial_do_admin():
    assert modulos.pagina_inicial(frozenset(), True) == "/transcricoes"


def test_paginas_permitidas():
    assert modulos.paginas_permitidas(frozenset({"carrosseis"}), False) == frozenset({"carrosseis", "conta"})
    assert modulos.paginas_permitidas(frozenset(), False) == frozenset({"conta"})
    adm = modulos.paginas_permitidas(frozenset(), True)
    assert adm == frozenset({pid for m in modulos.CATALOGO for pid in m.paginas}) | modulos.PAGINAS_SEMPRE


# ── concessão no banco ───────────────────────────────────────────────────
def test_definir_substitui_o_conjunto_e_audita():
    u = usuarios.criar("mod@teste.local")
    r = modulos.definir(u.id, ["download", "carrosseis"])
    assert r == frozenset({"download", "carrosseis"})
    assert modulos.do_usuario(u.id, False) == r
    assert modulos.definir(u.id, ["biblioteca"]) == frozenset({"biblioteca"})
    assert modulos.do_usuario(u.id, False) == frozenset({"biblioteca"})
    assert modulos.definir(u.id, []) == frozenset()
    assert any(i["tipo"] == "Admin" for i in auditoria.listar())


@pytest.mark.parametrize("ruim", ["enviar", "usuarios", "xyz", ""])
def test_definir_recusa_so_admin_e_desconhecido_sem_mexer(ruim):
    u = usuarios.criar("mod2@teste.local", modulos=["download"])
    with pytest.raises(ContaErro) as e:
        modulos.definir(u.id, ["carrosseis", ruim])
    assert e.value.status == 400 and e.value.mensagem == f"Módulo inválido: {ruim}"
    assert modulos.do_usuario(u.id, False) == frozenset({"download"})


def test_do_usuario_filtra_o_que_nao_e_concedivel():
    # Uma linha "enviar" plantada direto no banco não abre aba de admin.
    u = usuarios.criar("plantado@teste.local", modulos=[])
    t = db.agora()
    with db.write() as c:
        c.execute("INSERT INTO usuario_modulos (usuario_id, modulo, concedido_em) VALUES (?, 'enviar', ?)", (u.id, t))
        c.execute("INSERT INTO usuario_modulos (usuario_id, modulo, concedido_em) VALUES (?, 'lixo', ?)", (u.id, t))
        c.execute("INSERT INTO usuario_modulos (usuario_id, modulo, concedido_em) VALUES (?, 'download', ?)", (u.id, t))
    assert modulos.do_usuario(u.id, False) == frozenset({"download"})
    assert modulos.do_usuario(u.id, True) == frozenset(modulos.chaves())


# ── rodada 3, achado 21: mudar os módulos de uma pessoa não mexe nos das outras ──
def test_definir_e_criar_nao_mexem_nos_modulos_de_outra_conta():
    b = usuarios.criar("mod-b@teste.local", modulos=["carrosseis", "download", "biblioteca"])
    c = usuarios.criar("mod-c@teste.local", modulos=["transcricoes"])
    a = usuarios.criar("mod-a@teste.local", modulos=["videos-salvos"])
    esperado_b = frozenset({"carrosseis", "download", "biblioteca"})
    esperado_c = frozenset({"transcricoes"})
    for chaves in ([], ["biblioteca"], ["transcricoes", "carrosseis"], []):
        modulos.definir(a.id, chaves)
        assert modulos.do_usuario(b.id, False) == esperado_b, chaves
        assert modulos.do_usuario(c.id, False) == esperado_c, chaves
    usuarios.criar("mod-d@teste.local", modulos=[])          # conta nova sem módulo nenhum
    usuarios.criar("mod-e@teste.local", modulos=["biblioteca"])
    assert modulos.do_usuario(b.id, False) == esperado_b
    assert modulos.do_usuario(c.id, False) == esperado_c


def test_bloqueio_barra_modulo_so_admin_mesmo_gravado_para_a_pessoa():
    """Mutação: a checagem `so_admin` de `bloqueio` é uma camada própria (não só a interseção
    de `do_usuario`): um módulo de admin no conjunto de um não-admin continua barrado."""
    assert modulos.bloqueio("/enviar", frozenset({"enviar"}), False) == "enviar"
    assert modulos.bloqueio("/configuracoes", frozenset({"configuracoes"}), False) == "configuracoes"
    assert modulos.bloqueio("/enviar", frozenset({"enviar"}), True) is None
