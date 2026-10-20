"""contas.usuarios: CRUD das contas e as proteções que impedem o sistema de
ficar sem administrador.

Sem cadastro público: toda conta nasce por um admin (ou pela CLI). As regras do
último admin existem porque um sistema sem administrador ativo só se recupera
pelo terminal do servidor — o teste prova que a tela nunca chega lá sozinha.
"""
import json
import os
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import ContaErro, auditoria, db, modulos, senhas, sessoes, usuarios  # noqa: E402

SENHA = "senha-forte-do-teste"


def _erro(fn, *a, **k):
    with pytest.raises(ContaErro) as e:
        fn(*a, **k)
    return e.value


# ── criar ─────────────────────────────────────────────────────────────────
def test_criar_normaliza_o_email_e_devolve_usuario():
    u = usuarios.criar("  Ana.Souza@Teste.Local ", "Ana Souza")
    assert u.email == "ana.souza@teste.local"
    assert u.nome == "Ana Souza" and u.is_admin is False and u.ativo is True
    assert u.tem_senha is False and u.totp_ativo is False
    assert u.papel == "public"
    assert usuarios.obter(u.id) == u
    assert usuarios.por_email("ANA.SOUZA@teste.local").id == u.id


def test_criar_duplicado_sem_diferenciar_maiusculas_da_409():
    usuarios.criar("dup@teste.local")
    e = _erro(usuarios.criar, "DUP@Teste.LOCAL")
    assert e.status == 409 and e.mensagem == "Já existe uma conta com este e-mail."


@pytest.mark.parametrize("email", ["", "   ", "sem-arroba", "com espaco@teste.local", "a@",
                                   "x" * 250 + "@t.lo"])
def test_criar_email_invalido_da_400(email):
    e = _erro(usuarios.criar, email)
    assert e.status == 400 and e.mensagem == "Informe um e-mail válido."


def test_email_valido_e_normaliza_email():
    assert usuarios.normaliza_email("  A@B.C ") == "a@b.c"
    assert usuarios.normaliza_email(None) == ""
    assert usuarios.email_valido("a@b.c")
    assert not usuarios.email_valido("a b@c.d")
    assert not usuarios.email_valido("ab")


def test_criar_nome_longo_da_400():
    e = _erro(usuarios.criar, "nome@teste.local", "n" * 121)
    assert e.status == 400
    usuarios.criar("nome@teste.local", "n" * 120)


def test_criar_com_senha_curta_nao_cria_a_conta():
    e = _erro(usuarios.criar, "curta@teste.local", senha="curta")
    assert e.status == 400
    assert usuarios.por_email("curta@teste.local") is None


def test_criar_com_senha_grava_hash_que_confere():
    u = usuarios.criar("comsenha@teste.local", senha=SENHA)
    assert u.tem_senha is True
    linha = usuarios.linha_por_email("comsenha@teste.local")
    assert linha["senha_hash"].startswith("scrypt:")
    assert senhas.confere(linha["senha_hash"], SENHA)


def test_criar_audita():
    usuarios.criar("auditada@teste.local")
    assert any(i["texto"] == "Criou a conta de auditada@teste.local" and i["tipo"] == "Admin"
               for i in auditoria.listar())


# ── módulos na criação ────────────────────────────────────────────────────
def test_nao_admin_sem_modulos_recebe_o_padrao():
    u = usuarios.criar("padrao@teste.local")
    assert modulos.do_usuario(u.id, False) == frozenset(modulos.PADRAO_NOVO_USUARIO)


def test_nao_admin_com_modulos_recebe_so_os_pedidos():
    u = usuarios.criar("escolhidos@teste.local", modulos=["carrosseis", "download"])
    assert modulos.do_usuario(u.id, False) == frozenset({"carrosseis", "download"})
    v = usuarios.criar("nenhum@teste.local", modulos=[])
    assert modulos.do_usuario(v.id, False) == frozenset()


def test_admin_tem_todos_os_modulos():
    a = usuarios.criar("adm@teste.local", is_admin=True)
    assert a.papel == "admin"
    assert modulos.do_usuario(a.id, True) == frozenset(modulos.chaves())


# ── último admin ──────────────────────────────────────────────────────────
def test_ultimo_admin_nao_e_rebaixado_nem_desativado_nem_removido():
    a = usuarios.criar("unico@teste.local", is_admin=True)
    msg = "Não é possível remover o único administrador ativo."
    for kw in ({"is_admin": False}, {"ativo": False}):
        e = _erro(usuarios.atualizar, a.id, **kw)
        assert e.status == 400 and e.mensagem == msg
    e = _erro(usuarios.remover, a.id)
    assert e.status == 400 and e.mensagem == msg
    assert usuarios.obter(a.id).is_admin and usuarios.obter(a.id).ativo


def test_admin_inativo_nao_conta_como_ativo():
    a = usuarios.criar("a1@teste.local", is_admin=True)
    b = usuarios.criar("a2@teste.local", is_admin=True)
    assert usuarios.contar_admins() == 2
    usuarios.atualizar(b.id, ativo=False)
    assert usuarios.contar_admins() == 1
    assert usuarios.contar_admins(ativos=False) == 2
    # b está inativo: a é o único ativo e continua protegido
    assert _erro(usuarios.atualizar, a.id, is_admin=False).status == 400


def test_com_dois_admins_um_pode_ser_rebaixado():
    a = usuarios.criar("x1@teste.local", is_admin=True)
    b = usuarios.criar("x2@teste.local", is_admin=True)
    u = usuarios.atualizar(b.id, is_admin=False, por=a.id)
    assert u.is_admin is False and usuarios.contar_admins() == 1


def test_admin_nao_tira_o_proprio_acesso():
    a = usuarios.criar("eu@teste.local", is_admin=True)
    usuarios.criar("outro-adm@teste.local", is_admin=True)
    msg = "Você não pode tirar o seu próprio acesso de administrador."
    for kw in ({"is_admin": False}, {"ativo": False}):
        e = _erro(usuarios.atualizar, a.id, por=a.id, **kw)
        assert e.status == 400 and e.mensagem == msg
    e = _erro(usuarios.remover, a.id, por=a.id)
    assert e.status == 400 and e.mensagem == "Você não pode remover a sua própria conta."
    assert usuarios.obter(a.id).is_admin


def test_atualizar_e_remover_conta_inexistente_da_404():
    e = _erro(usuarios.atualizar, 99999, nome="x")
    assert e.status == 404 and e.mensagem == "Conta não encontrada."
    assert _erro(usuarios.remover, 99999).status == 404


def test_atualizar_nome():
    u = usuarios.criar("renomear@teste.local", "Antigo")
    assert usuarios.atualizar(u.id, nome="Novo Nome").nome == "Novo Nome"


# ── sessões ───────────────────────────────────────────────────────────────
def test_desativar_derruba_as_sessoes():
    u = usuarios.criar("sair@teste.local")
    t1, _ = sessoes.abrir(u.id)
    t2, _ = sessoes.abrir(u.id)
    usuarios.atualizar(u.id, ativo=False)
    assert sessoes.validar(t1) is None and sessoes.validar(t2) is None
    with db.read() as c:
        motivos = {r[0] for r in c.execute("SELECT motivo_revogacao FROM sessoes WHERE usuario_id = ?", (u.id,))}
    assert motivos == {"desativado"}
    # reativar não ressuscita sessão antiga
    usuarios.atualizar(u.id, ativo=True)
    assert sessoes.validar(t1) is None


def test_remover_apaga_em_cascata():
    u = usuarios.criar("remover@teste.local")
    tok, _ = sessoes.abrir(u.id)
    usuarios.remover(u.id)
    assert usuarios.obter(u.id) is None
    assert sessoes.validar(tok) is None
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = ?", (u.id,)).fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM usuario_modulos WHERE usuario_id = ?", (u.id,)).fetchone()[0] == 0


def test_conta_de_admin_nao_e_removida_direto():
    # GC: o administrador não é removido; aqui, rebaixa antes (passo reversível
    # e auditado). A remoção é DELETE com CASCADE, sem volta.
    a = usuarios.criar("adm-a@teste.local", is_admin=True, senha=SENHA)
    b = usuarios.criar("adm-b@teste.local", is_admin=True, senha=SENHA)
    e = _erro(usuarios.remover, b.id, por=a.id)
    assert e.status == 400 and "administrador" in e.mensagem
    assert usuarios.obter(b.id) is not None and usuarios.obter(b.id).is_admin
    usuarios.atualizar(b.id, is_admin=False, por=a.id)
    usuarios.remover(b.id, por=a.id)
    assert usuarios.obter(b.id) is None


def test_definir_senha_valida_e_nao_derruba_sessoes():
    u = usuarios.criar("senha@teste.local")
    tok, _ = sessoes.abrir(u.id)
    assert _erro(usuarios.definir_senha, u.id, "curta").status == 400
    usuarios.definir_senha(u.id, SENHA)
    assert usuarios.obter(u.id).tem_senha
    assert senhas.confere(usuarios.linha_por_email(u.email)["senha_hash"], SENHA)
    assert sessoes.validar(tok) is not None      # quem chama decide derrubar


def test_marcar_login():
    u = usuarios.criar("login@teste.local")
    assert u.ultimo_login_em is None
    usuarios.marcar_login(u.id)
    assert usuarios.obter(u.id).ultimo_login_em is not None


# ── publico() e listagem ──────────────────────────────────────────────────
def test_publico_nao_tem_segredo():
    u = usuarios.criar("pub@teste.local", "Pública Silva", senha=SENHA)
    p = u.publico()
    assert set(p) == {"id", "email", "nome", "iniciais", "is_admin", "ativo", "tem_senha",
                      "totp_ativo", "criado_em", "ultimo_login_em"}
    bruto = json.dumps(p, ensure_ascii=False)
    hash_gravado = usuarios.linha_por_email(u.email)["senha_hash"]
    assert hash_gravado not in bruto and "scrypt" not in bruto and SENHA not in bruto


def test_iniciais():
    assert usuarios.criar("i1@teste.local", "ana souza").iniciais == "AS"
    assert usuarios.criar("joao@teste.local").iniciais == "JO"
    assert len(usuarios.criar("i3@teste.local", "Maria").iniciais) == 2


def test_listar_admins_primeiro():
    usuarios.criar("zeca@teste.local", "Zeca")
    usuarios.criar("bia@teste.local", "Bia")
    usuarios.criar("chefe@teste.local", "Zulu Chefe", is_admin=True)
    lista = usuarios.listar()
    assert lista[0].is_admin
    nao_admin = [u.nome for u in lista if not u.is_admin]
    assert nao_admin == sorted(nao_admin, key=str.lower)


def test_linha_por_email_inclui_hash_e_obter_nao_expoe():
    u = usuarios.criar("linha@teste.local", senha=SENHA)
    assert "senha_hash" in usuarios.linha_por_email("LINHA@teste.local").keys()
    assert not hasattr(u, "senha_hash")
    assert usuarios.linha_por_email("naoexiste@teste.local") is None
