"""Tokens de uso único para criar/trocar a senha: recuperação E convite.

Porta de gc backend/security.py (`create_reset`, `consume_reset`,
`redefinir_com_token`). Um mecanismo só para os dois casos, de propósito: um
segundo tipo de token seria um segundo caminho para tomar posse de uma conta. O
convite é o mesmo token com validade maior (`convite_horas`), porque quem foi
convidado não está sentado esperando o e-mail; a recuperação vale `reset_minutos`.

## O que o banco guarda

Só `sha256(token)` (`contas.sessoes.sha`), como nas sessões: quem lê uma cópia do
`contas.db` não consegue montar um link que funcione.

## Por onde o token passa

O token em claro (e o link que o carrega) é um passe para a conta. Ele existe só:
  * no e-mail (`contas.convites`), montado em variáveis locais;
  * na saída da CLI (`link-recuperacao`, `convite`), para quem já tem o terminal
    do servidor;
  * na barra de endereço da tela `/redefinir-senha`, que o tira dali na hora.
Nunca em log, auditoria, mensagem de exceção ou resposta HTTP.
"""
from __future__ import annotations

import logging
import secrets
from urllib.parse import quote

import contas
from . import auditoria, db, senhas, sessoes, tentativas, usuarios

log = logging.getLogger("contas.tokens")

TIPOS = ("recuperacao", "convite")

# Token maior que isto nem chega ao banco: o nosso tem 43 caracteres
# (token_urlsafe(32)); o teto só impede que um corpo gigante vire hash e consulta.
_TOKEN_MAX = 200

# Usados/expirados ficam esse tempo (dá para responder "o link já foi usado?" num
# suporte) e depois saem: o que interessa deles já está na auditoria.
_PURGA_S = 7 * 86400


def criar(usuario_id: int, tipo: str = "recuperacao", minutos: int | None = None) -> str:
    """Cria um token de uso único e devolve o token EM CLARO (só quem chama o vê).

    `minutos` None → `reset_minutos` (recuperação) ou `convite_horas * 60` (convite).

    Um token novo invalida TODOS os não usados da pessoa, de qualquer tipo: dois
    links válidos ao mesmo tempo dobram a janela de exposição sem benefício nenhum
    (o e-mail mais novo é o que a pessoa vai abrir). Invalidar e inserir acontecem
    na mesma transação, então nunca existe um instante com dois links valendo.
    """
    if tipo not in TIPOS:
        raise ValueError(f"tipo de token desconhecido: {tipo!r}")
    cfg = contas.config()
    if minutos is None:
        minutos = cfg.reset_minutos if tipo == "recuperacao" else cfg.convite_horas * 60
    minutos = int(minutos)
    if minutos <= 0:
        raise ValueError("a validade do token precisa ser positiva")

    token = secrets.token_urlsafe(32)
    agora = db.agora()
    with db.write() as c:
        c.execute("UPDATE tokens_senha SET usado_em = ? "
                  "WHERE usuario_id = ? AND usado_em IS NULL",
                  (agora, int(usuario_id)))
        c.execute("INSERT INTO tokens_senha (token_hash, usuario_id, tipo, criado_em, expira_em) "
                  "VALUES (?, ?, ?, ?, ?)",
                  (sessoes.sha(token), int(usuario_id), tipo, agora, agora + minutos * 60))
    return token


def redefinir_com_token(token: str, senha: str) -> int | None:
    """Troca a senha pelo link (recuperação ou convite). Devolve o usuario_id, ou None.

    Valida ANTES, consome DEPOIS, e consumir + gravar a senha + derrubar as sessões
    + marcar o convite aceito acontecem numa ÚNICA transação.

    Por que nessa ordem (lição do GC): a rota de lá consumia o token e só então
    validava a senha. Uma senha de 9 caracteres (o mínimo é 10) voltava 400 com o
    link já gasto: a pessoa corrigia a senha e recebia "Link inválido ou expirado"
    por um erro de digitação que o próprio servidor apontou. Quem pede link de
    recuperação já perdeu o acesso; perdê-lo de novo na tela que existe para
    devolvê-lo é o pior lugar possível para um 400. Por isso `senhas.valida` levanta
    `ContaErro` 400 aqui, antes de o banco ser tocado, e o link continua valendo.

    Ordem sozinha não basta: validar fora e consumir depois em transações separadas
    deixaria dois pedidos simultâneos com a mesma senha boa gastarem o link duas
    vezes. Dentro do `BEGIN IMMEDIATE` de `db.write()` o `UPDATE … WHERE usado_em IS
    NULL … RETURNING` decide sozinho quem leva: o segundo pedido espera a trava e,
    ao entrar, já não acha a linha livre.

    O hash scrypt é calculado ANTES de abrir a transação: ele leva dezenas de
    milissegundos, e segurar a trava de escrita do banco nesse tempo atrasaria
    todo login e todo request que grava. O SQL vai direto nas tabelas (sem chamar
    `usuarios.definir_senha`/`sessoes.encerrar_todas`) porque cada uma delas abre a
    própria `db.write()`, e escrita dentro de escrita trava até o busy_timeout.
    """
    senhas.valida(senha)
    if not isinstance(token, str) or not token or len(token) > _TOKEN_MAX:
        return None
    novo_hash = senhas.gerar_hash(senha)
    agora = db.agora()

    with db.write() as c:
        # Conta desativada não troca senha pelo link. Desativar já gasta os
        # links pendentes (`usuarios.atualizar`), mas a condição fica aqui
        # também: é a rota que decide, e um link que escapasse daquela limpeza
        # (criado no mesmo instante, por exemplo) daria a quem o tem uma senha
        # escolhida por ele, pronta para quando a conta fosse reativada — e
        # ainda apagaria as falhas de login do e-mail. Quem desativa costuma
        # desativar justamente por desconfiar da caixa de e-mail da pessoa.
        linha = c.execute(
            "UPDATE tokens_senha SET usado_em = ? "
            "WHERE token_hash = ? AND usado_em IS NULL AND expira_em > ? "
            "AND usuario_id IN (SELECT id FROM usuarios WHERE ativo = 1) "
            "RETURNING usuario_id, tipo",
            (agora, sessoes.sha(token), agora)).fetchone()
        if linha is None:
            return None
        usuario_id = int(linha[0])
        email = c.execute(
            "UPDATE usuarios SET senha_hash = ?, senha_trocada_em = ?, atualizado_em = ? "
            "WHERE id = ? RETURNING email",
            (novo_hash, agora, agora, usuario_id)).fetchone()
        if email is None:
            # A conta sumiu entre o token e agora (o CASCADE levaria o token junto,
            # então isto não deveria acontecer); sem conta não há o que redefinir.
            return None
        # Senha nova derruba todas as sessões: se alguém entrou com a senha antiga
        # (é por isso que muita gente pede a troca), sai agora.
        c.execute("UPDATE sessoes SET revogado_em = ?, motivo_revogacao = 'senha' "
                  "WHERE usuario_id = ? AND revogado_em IS NULL",
                  (agora, usuario_id))
        # Se a pessoa tinha um convite, ele foi aceito — só a PRIMEIRA vez
        # (`aceito_em IS NULL`), que é o que responde "quanto tempo levou". Dentro da
        # transação: se a troca de senha desfaz, o aceite também.
        c.execute("UPDATE convites SET aceito_em = ?, atualizado_em = ? "
                  "WHERE usuario_id = ? AND aceito_em IS NULL",
                  (agora, agora, usuario_id))
        # Quem abriu o link provou que lê a caixa de e-mail da conta: as falhas de
        # login acumuladas contra esse e-mail deixam de valer. É isto que faz o
        # `link-recuperacao` da CLI destrancar quem foi trancado por chutes de outro
        # (o trade-off da trava por e-mail, ver o plano, seção 2).
        c.execute("DELETE FROM tentativas_login WHERE email = ?",
                  (tentativas.chave_email(email[0]),))

    try:
        auditoria.registrar("Conta", "Redefiniu a senha pelo link",
                            ator=usuarios.obter(usuario_id), alvo_id=usuario_id)
    except Exception as exc:                                     # noqa: BLE001
        # A senha já foi trocada; a auditoria nunca desfaz isso nem vira 500.
        log.error("redefinir senha: falha ao gravar a auditoria (%s)", type(exc).__name__)
    return usuario_id


def link(token: str, convite: bool = False) -> str:
    """Link da tela de criar/trocar a senha.

    `PUBLIC_URL + /redefinir-senha?token=…`; o convite acrescenta `&convite=1`, que
    só muda o título da tela ("Crie sua senha"). Sem `PUBLIC_URL` sai o caminho
    relativo (a CLI avisa que é preciso completar com o endereço do servidor).

    O link é um passe para a conta: nunca vai para log, auditoria nem resposta HTTP.
    """
    base = (contas.config().public_url or "").rstrip("/")
    return (f"{base}/redefinir-senha?token={quote(str(token), safe='')}"
            + ("&convite=1" if convite else ""))


def purgar() -> int:
    """Apaga tokens usados ou expirados há mais de 7 dias. Devolve quantos saíram."""
    limite = db.agora() - _PURGA_S
    with db.write() as c:
        cur = c.execute("DELETE FROM tokens_senha "
                        "WHERE (usado_em IS NOT NULL AND usado_em < ?) OR expira_em < ?",
                        (limite, limite))
        return cur.rowcount or 0
