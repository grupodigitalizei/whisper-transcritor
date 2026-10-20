"""Contas de usuário: criar, ler, alterar, remover.

Não há cadastro público: toda conta nasce pelas mãos de um admin (tela de
Usuários ou CLI). A primeira conta admin nasce no terminal
(`./venv/bin/python -m contas.cli criar-admin`).

Duas proteções que valem em todo caminho (tela e CLI), por isso moram aqui e
não nas rotas:

* **o último administrador ativo não sai** — nem rebaixado, nem desativado,
  nem removido. Sem admin ninguém cria conta, concede módulo ou destrava
  ninguém pela tela; o resgate passaria a exigir o terminal do servidor.
* **ninguém tira o próprio acesso de admin** (nem desativa nem remove a própria
  conta) pela tela. Um clique errado no próprio nome não pode trancar a
  pessoa para fora.

O e-mail é gravado SEMPRE normalizado (strip + lower). O COLLATE NOCASE da
coluna é a segunda linha de defesa contra "Maria@x" e "maria@x" virarem duas
contas.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Iterable

from . import EMAIL_MAX, NOME_MAX, PAPEL_ADMIN, PAPEL_PUBLICO, ContaErro, db
# `modulos` é nome de parâmetro em criar(); o módulo entra com apelido.
from . import auditoria, senhas
from . import modulos as _mod


@dataclass(frozen=True)
class Usuario:
    id: int
    email: str
    nome: str
    is_admin: bool
    ativo: bool
    tem_senha: bool
    totp_ativo: bool          # totp_segredo E totp_confirmado_em
    totp_pendente: bool       # cadastro de aplicativo em andamento
    totp_confirmado_em: float | None
    criado_em: float
    ultimo_login_em: float | None

    @property
    def papel(self) -> str:
        """O papel que o resto do app conhece (`request.state.role`).

        Todo não-admin é "public": é o acervo que a equipe já compartilha
        (carrosséis, vídeos salvos e coleções continuam com dono = papel).
        """
        return PAPEL_ADMIN if self.is_admin else PAPEL_PUBLICO

    @property
    def iniciais(self) -> str:
        partes = (self.nome or "").split()
        if len(partes) >= 2:
            return (partes[0][:1] + partes[1][:1]).upper()
        if partes:
            return partes[0][:2].upper()
        local = "".join(ch for ch in (self.email or "").split("@")[0] if ch.isalnum())
        return (local[:2] or "?").upper()

    def publico(self) -> dict:
        """O que pode ir para a tela/JSON. NUNCA hash, segredo ou token."""
        return {
            "id": self.id,
            "email": self.email,
            "nome": self.nome,
            "iniciais": self.iniciais,
            "is_admin": self.is_admin,
            "ativo": self.ativo,
            "tem_senha": self.tem_senha,
            "totp_ativo": self.totp_ativo,
            "criado_em": self.criado_em,
            "ultimo_login_em": self.ultimo_login_em,
        }


# Chaves de API (D1): o app registra como contar e revogar as chaves criadas por uma conta.
# Quem deixa de ser admin (rebaixado ou desativado) perde as chaves que criou — uma chave vale
# como admin e continuaria vendo o acervo privado. Sem registro (CLI, testes), nada acontece.
_CHAVES_API: dict = {"contar": None, "revogar": None}


# D3: o admin desliga pela tela o 2FA de quem NÃO é admin. Quem deixou de ser admin há
# menos que isto continua tratado como admin para esse fim (resgate só pela CLI).
JANELA_EX_ADMIN_S = 30 * 86400


def foi_admin_ha_pouco(usuario_id: int) -> bool:
    with db.read() as c:
        linha = c.execute("SELECT admin_removido_em FROM usuarios WHERE id = ?",
                          (int(usuario_id),)).fetchone()
    em = linha["admin_removido_em"] if linha is not None else None
    return em is not None and db.agora() - float(em) < JANELA_EX_ADMIN_S


def registrar_chaves_api(contar, revogar) -> None:
    _CHAVES_API["contar"], _CHAVES_API["revogar"] = contar, revogar


def chaves_api_ativas(usuario_id: int) -> int:
    f = _CHAVES_API["contar"]
    try:
        return int(f(usuario_id)) if f else 0
    except Exception:  # noqa: BLE001 — a tela não pode cair por causa do contador
        return 0


_UNICO_ADMIN = "Não é possível remover o único administrador ativo."
_NAO_ENCONTRADA = "Conta não encontrada."
_REMOVER_ADMIN = ("Não é possível remover uma conta de administrador. Remova o acesso de "
                  "administrador antes.")


def normaliza_email(email: str) -> str:
    return str(email or "").strip().lower()


def email_valido(email: str) -> bool:
    """Checagem de forma, não de existência: tem "@", sem espaço, 3..254 caracteres.

    De propósito frouxa — quem confirma que o endereço existe é o convite que
    chega (ou não) lá. Regra estrita de RFC recusaria endereços reais.
    """
    if not isinstance(email, str):
        return False
    if not (3 <= len(email) <= EMAIL_MAX):
        return False
    if any(ch.isspace() for ch in email):
        return False
    local, arroba, dominio = email.rpartition("@")
    return bool(arroba and local and dominio)


def _limpa_nome(nome) -> str:
    # Colapsa em uma linha: o nome entra em e-mail, auditoria e cabeçalho da
    # tela; uma quebra de linha nele vira linha forjada em qualquer um deles.
    nome = " ".join(str(nome or "").split())
    if len(nome) > NOME_MAX:
        raise ContaErro(f"O nome passou do limite de {NOME_MAX} caracteres.", 400)
    return nome


def de_linha(linha) -> Usuario:
    return Usuario(
        id=int(linha["id"]),
        email=linha["email"],
        nome=linha["nome"] or "",
        is_admin=bool(linha["is_admin"]),
        ativo=bool(linha["ativo"]),
        tem_senha=bool(linha["senha_hash"]),
        totp_ativo=bool(linha["totp_segredo"] and linha["totp_confirmado_em"]),
        totp_pendente=linha["totp_pendente"] is not None,
        totp_confirmado_em=linha["totp_confirmado_em"],
        criado_em=linha["criado_em"],
        ultimo_login_em=linha["ultimo_login_em"],
    )


def obter(usuario_id: int) -> Usuario | None:
    try:
        usuario_id = int(usuario_id)
    except (TypeError, ValueError):
        return None
    with db.read() as c:
        linha = c.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
    return de_linha(linha) if linha else None


def linha_por_email(email: str) -> sqlite3.Row | None:
    """A linha inteira (inclui senha_hash). Uso de contas.acesso; não vai para tela."""
    email = normaliza_email(email)
    if not email or len(email) > EMAIL_MAX:
        return None     # nem consulta: e-mail gigante não chega ao banco
    with db.read() as c:
        return c.execute("SELECT * FROM usuarios WHERE email = ?", (email,)).fetchone()


def por_email(email: str) -> Usuario | None:
    linha = linha_por_email(email)
    return de_linha(linha) if linha else None


def listar() -> list[Usuario]:
    """Admins primeiro; depois por nome (ou e-mail, para quem não tem nome)."""
    with db.read() as c:
        linhas = c.execute(
            "SELECT * FROM usuarios ORDER BY is_admin DESC,"
            " COALESCE(NULLIF(nome, ''), email) COLLATE NOCASE, email").fetchall()
    return [de_linha(r) for r in linhas]


def contar_admins(ativos: bool = True) -> int:
    sql = "SELECT COUNT(*) FROM usuarios WHERE is_admin = 1"
    if ativos:
        sql += " AND ativo = 1"
    with db.read() as c:
        return int(c.execute(sql).fetchone()[0])


def contar_admins_que_entram() -> int:
    """Admins ativos E com senha: quem de fato consegue entrar agora.

    Para o aviso de boot. Um admin convidado que ainda não criou a senha conta
    em `contar_admins`, mas não entra; com só ele, o aviso "nenhum admin"
    sumia e ninguém conseguia entrar."""
    with db.read() as c:
        return int(c.execute("SELECT COUNT(*) FROM usuarios WHERE is_admin = 1 AND ativo = 1"
                             " AND senha_hash IS NOT NULL").fetchone()[0])


def _seria_o_ultimo_admin_que_entra(c, linha) -> bool:
    """Tirar esta conta (rebaixar, desativar, remover) deixa o app sem nenhum
    administrador que CONSIGA ENTRAR?

    Conta só admins ativos COM senha. Contar também o convidado que ainda não
    criou a senha (como era) deixava passar a saída do último admin de verdade
    sempre que havia um convite de admin pendente — e o app ficava sem ninguém
    que entrasse (só o terminal resolvia).

    O admin convidado sem senha continua protegido só quando é o ÚNICO admin
    ativo (a regra de antes): tirá-lo não muda quantos entram, mas também não
    deve deixar a base sem admin nenhum.
    """
    if not (linha["is_admin"] and linha["ativo"]):
        return False
    outros = c.execute("SELECT COUNT(*) AS todos,"
                       " COALESCE(SUM(senha_hash IS NOT NULL), 0) AS entram"
                       " FROM usuarios WHERE is_admin = 1 AND ativo = 1 AND id <> ?",
                       (linha["id"],)).fetchone()
    if linha["senha_hash"]:
        return int(outros["entram"]) == 0
    return int(outros["todos"]) == 0


def criar(email: str, nome: str = "", *, is_admin: bool = False, senha: str | None = None,
          modulos: "Iterable[str] | None" = None, por: int | None = None) -> Usuario:
    """Cria a conta (sem senha = convidado). Módulos gravados na MESMA transação.

    Conta de não-admin sem `modulos` nasce com PADRAO_NOVO_USUARIO — o acesso
    que a equipe tem hoje. Admin não precisa de linha em usuario_modulos
    (`modulos.do_usuario` dá tudo a quem é admin); se `modulos` vier, grava —
    é o que vale se um dia ele for rebaixado.
    """
    email = normaliza_email(email)
    if not email_valido(email):
        raise ContaErro("Informe um e-mail válido.", 400)
    nome = _limpa_nome(nome)
    is_admin = bool(is_admin)
    if modulos is None:
        lista_modulos = [] if is_admin else list(_mod.PADRAO_NOVO_USUARIO)
    else:
        lista_modulos = _mod._validar(modulos)
    senha_hash = None
    if senha is not None:
        senhas.valida(senha)
        # O scrypt (~100 ms) roda FORA do lock de escrita: dentro, ele
        # seguraria todas as escritas do processo enquanto calcula.
        senha_hash = senhas.gerar_hash(senha)
    agora = db.agora()
    try:
        with db.write() as c:
            uid = c.execute(
                "INSERT INTO usuarios (email, nome, senha_hash, is_admin, ativo, criado_em, criado_por,"
                " atualizado_em, senha_trocada_em) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (email, nome, senha_hash, int(is_admin), agora, por, agora,
                 agora if senha_hash else None)).lastrowid
            _mod._gravar(c, uid, lista_modulos, por)
            linha = c.execute("SELECT * FROM usuarios WHERE id = ?", (uid,)).fetchone()
    except sqlite3.IntegrityError as exc:
        # UNIQUE no e-mail. (FK de `criado_por` apontando para conta que não
        # existe também cai aqui — `por` vem da sessão, então não acontece.)
        if "UNIQUE" in str(exc).upper():
            raise ContaErro("Já existe uma conta com este e-mail.", 409) from None
        raise
    usuario = de_linha(linha)
    auditoria.registrar("Admin", f"Criou a conta de {email}",
                        ator=obter(por) if por else None, alvo_id=usuario.id)
    return usuario


def atualizar(usuario_id: int, *, nome: str | None = None, is_admin: bool | None = None,
              ativo: bool | None = None, por: int | None = None) -> Usuario:
    """Altera nome, papel e/ou ativo. Desativar derruba todas as sessões."""
    if nome is not None:
        nome = _limpa_nome(nome)
    textos: list[str] = []
    with db.write() as c:
        linha = c.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
        if linha is None:
            raise ContaErro(_NAO_ENCONTRADA, 404)
        era_admin, era_ativo = bool(linha["is_admin"]), bool(linha["ativo"])
        novo_admin = era_admin if is_admin is None else bool(is_admin)
        novo_ativo = era_ativo if ativo is None else bool(ativo)
        perde_admin = era_admin and not novo_admin
        desativa = era_ativo and not novo_ativo

        if por is not None and int(por) == int(usuario_id) and (perde_admin or desativa):
            raise ContaErro("Você não pode tirar o seu próprio acesso de administrador.", 400)
        # Conta dentro da transação: duas telas rebaixando os dois últimos
        # admins ao mesmo tempo não passam juntas (BEGIN IMMEDIATE serializa).
        # Conta os que ENTRAM (ativos com senha), fora este: dois pedidos que
        # se cruzam (A rebaixa C, C rebaixa A) não passam os dois, porque o
        # segundo já enxerga o primeiro gravado.
        if (perde_admin or desativa) and _seria_o_ultimo_admin_que_entra(c, linha):
            raise ContaErro(_UNICO_ADMIN, 400)

        agora = db.agora()
        campos, args = [], []
        if nome is not None and nome != (linha["nome"] or ""):
            campos.append("nome = ?")
            args.append(nome)
            textos.append(f"Alterou o nome de {linha['email']}")
        if novo_admin != era_admin:
            campos.append("is_admin = ?")
            args.append(int(novo_admin))
            if perde_admin:
                campos.append("admin_removido_em = ?")
                args.append(agora)
            textos.append(f"Tornou {linha['email']} administrador" if novo_admin
                          else f"Tirou o acesso de administrador de {linha['email']}")
        if novo_ativo != era_ativo:
            campos.append("ativo = ?")
            args.append(int(novo_ativo))
            textos.append(f"Reativou a conta de {linha['email']}" if novo_ativo
                          else f"Desativou a conta de {linha['email']}")
        if campos:
            campos.append("atualizado_em = ?")
            args.append(agora)
            c.execute(f"UPDATE usuarios SET {', '.join(campos)} WHERE id = ?", (*args, usuario_id))
        if perde_admin and c.execute("SELECT 1 FROM usuario_modulos WHERE usuario_id = ? LIMIT 1",
                                     (usuario_id,)).fetchone() is None:
            # Admin criado pela tela ou por `criar-admin` não tem linha de
            # módulo (admin vê tudo). Rebaixado assim, ficava com NENHUM módulo
            # — só Minha conta —, sem aviso. Recebe o padrão de uma conta nova
            # da equipe, na mesma transação; o admin ajusta em Editar módulos.
            _mod._gravar(c, usuario_id, list(_mod.PADRAO_NOVO_USUARIO), por)
            rotulos = ", ".join(_mod._POR_CHAVE[ch].rotulo for ch in _mod.PADRAO_NOVO_USUARIO) or "nenhum"
            textos.append(f"Liberou para {linha['email']} os módulos padrão da equipe "
                          f"(não tinha nenhum guardado): {rotulos}")
        if desativa:
            # Conta desativada sai de todos os aparelhos AGORA, não quando o
            # cookie expirar. (`sessoes.validar` também confere `ativo`; isto
            # deixa o motivo registrado na própria sessão.)
            c.execute("UPDATE sessoes SET revogado_em = ?, motivo_revogacao = 'desativado'"
                      " WHERE usuario_id = ? AND (revogado_em IS NULL OR revogado_em > ?)",
                      (agora, usuario_id, agora))
            # E os links de convite/recuperação ainda na validade morrem junto.
            # Desativar quase sempre é desconfiança (e-mail invadido, pessoa que
            # saiu): um link vivo deixaria quem o tem escolher a senha que vai
            # valer quando a conta for reativada. Reativou, o admin manda outro (a tela
            # avisa no diálogo de reativar quem ainda não tem senha).
            c.execute("UPDATE tokens_senha SET usado_em = ?"
                      " WHERE usuario_id = ? AND usado_em IS NULL", (agora, usuario_id))
            # O convite que não foi aceito volta a "nenhum": o link dele acabou
            # de morrer, e a coluna Convite seguia dizendo "Enviado <data>"
            # depois de reativar — o admin não sabia que precisava reenviar.
            # O teto (`envios`) fica como está: ele conta e-mails que saíram.
            c.execute("UPDATE convites SET enviado_em = NULL, ultimo_erro = NULL, atualizado_em = ?"
                      " WHERE usuario_id = ? AND aceito_em IS NULL", (agora, usuario_id))
            # E o meio-login de 2FA aberto antes de desativar: sem isto,
            # reativar dentro do prazo do desafio deixava terminar a entrada
            # começada por quem a conta desativada queria barrar.
            c.execute("UPDATE desafios_2fa SET usado_em = ?"
                      " WHERE usuario_id = ? AND usado_em IS NULL", (agora, usuario_id))
        linha = c.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
    usuario = de_linha(linha)
    # Depois do commit: a mudança de papel já vale, então nenhuma chave nova sai em nome dela.
    if era_admin and (perde_admin or desativa) and _CHAVES_API["revogar"]:
        revogadas = _CHAVES_API["revogar"](usuario_id) or []
        if revogadas:
            textos.append(f"Revogou {len(revogadas)} chave(s) de API criada(s) por {usuario.email}: "
                          + ", ".join(str(p) for p in revogadas)[:200])
    if textos:
        ator = obter(por) if por else None
        for t in textos:
            auditoria.registrar("Admin", t, ator=ator, alvo_id=usuario.id)
    return usuario


def definir_senha(usuario_id: int, senha: str, *,
                  sessao_hash: "str | None" = None) -> None:
    """Grava a senha nova. NÃO revoga sessões: quem chama decide quais caem
    (a troca pela própria tela gira a sessão atual; a CLI derruba todas).

    Na MESMA transação, morre o que foi aberto com a senha antiga ou que
    trocaria a nova por outra: os links de convite/recuperação pendentes (um
    link entregue antes da troca deixaria quem o tem escolher outra senha — e
    ainda apagaria a trava de login do e-mail) e os desafios de 2FA pendentes
    (o meio-login de quem passou pela senha antiga). Trocar a senha é, quase
    sempre, reação a "alguém sabe a minha senha".

    `sessao_hash` (a troca pela própria tela): grava só se a conta continua
    ATIVA e essa sessão continua viva, na mesma transação. O pedido passou pelo
    porteiro antes de dois scrypt; uma desativação ou um "Encerrar todas" no
    meio não pode terminar com a senha gravada numa conta desativada nem por
    uma sessão já derrubada (401). Sem `sessao_hash` (a CLI, o link), grava
    mesmo em conta desativada: o resgate pelo terminal faz isso de propósito.
    """
    senhas.valida(senha)
    senha_hash = senhas.gerar_hash(senha)
    agora = db.agora()
    with db.write() as c:
        if sessao_hash is not None:
            viva = c.execute(
                "SELECT 1 FROM usuarios u JOIN sessoes s ON s.usuario_id = u.id"
                " WHERE u.id = ? AND u.ativo = 1 AND s.token_hash = ? AND s.expira_em > ?"
                " AND (s.revogado_em IS NULL OR s.revogado_em > ?)",
                (usuario_id, sessao_hash, agora, agora)).fetchone()
            if viva is None:
                from .sessoes import SESSAO_CAIU
                raise ContaErro(SESSAO_CAIU, 401)
        n = c.execute("UPDATE usuarios SET senha_hash = ?, senha_trocada_em = ?, atualizado_em = ?"
                      " WHERE id = ?", (senha_hash, agora, agora, usuario_id)).rowcount
        if n:
            c.execute("UPDATE tokens_senha SET usado_em = ?"
                      " WHERE usuario_id = ? AND usado_em IS NULL", (agora, usuario_id))
            c.execute("UPDATE desafios_2fa SET usado_em = ?"
                      " WHERE usuario_id = ? AND usado_em IS NULL", (agora, usuario_id))
    if not n:
        raise ContaErro(_NAO_ENCONTRADA, 404)


def remover(usuario_id: int, *, por: int | None = None) -> None:
    """Apaga a conta (o CASCADE leva sessões, módulos, tokens, códigos, desafios).

    A auditoria guarda o e-mail lido ANTES do DELETE (depois dele não há de onde
    tirar) e é gravada só depois do commit — registrar antes faria uma remoção
    recusada (último admin) aparecer no histórico como feita.
    """
    with db.write() as c:
        linha = c.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
        if linha is None:
            raise ContaErro(_NAO_ENCONTRADA, 404)
        if por is not None and int(por) == int(usuario_id):
            raise ContaErro("Você não pode remover a sua própria conta.", 400)
        if _seria_o_ultimo_admin_que_entra(c, linha):
            raise ContaErro(_UNICO_ADMIN, 400)
        if linha["is_admin"]:
            # Como no GC: conta de administrador não se apaga direto. A
            # remoção é DELETE com CASCADE, sem volta; um clique errado (ou uma
            # sessão de admin comprometida, num passo só) sumia com os outros
            # administradores. Tirar o acesso de admin antes é um passo à parte,
            # reversível e que fica na auditoria.
            raise ContaErro(_REMOVER_ADMIN, 400)
        email = linha["email"]
        c.execute("DELETE FROM usuarios WHERE id = ?", (usuario_id,))
    auditoria.registrar("Admin", f"Removeu a conta de {email}",
                        ator=obter(por) if por else None, alvo_id=int(usuario_id))


def marcar_login(usuario_id: int) -> None:
    with db.write() as c:
        c.execute("UPDATE usuarios SET ultimo_login_em = ? WHERE id = ?", (db.agora(), usuario_id))
