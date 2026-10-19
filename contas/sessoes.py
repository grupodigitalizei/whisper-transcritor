"""Sessões no servidor e o token CSRF de cada uma.

**O banco guarda o HASH do token, nunca o token.** O cookie leva o valor
original; a tabela guarda `sha256(valor)`. Quem ler o banco — um backup, um
dump, um SELECT esquecido num log — não consegue se passar por ninguém (GC
security.py). sha256 sem sal basta aqui (ao contrário da senha): o token tem
32 bytes de CSPRNG, não há dicionário que o adivinhe.

O CSRF é um *synchronizer token*: um valor por sessão, também guardado como
hash. O cookie `wt_csrf` só serve para o JS ler o valor e copiá-lo no
cabeçalho `X-WT-CSRF`; quem decide é a comparação com o hash da sessão. É mais
forte que o double-submit puro do GC, que confia em que ninguém consiga
plantar um cookie no domínio.

Sessão NÃO é presa ao IP: o IP que o app vê vem do X-Forwarded-For, que
qualquer cliente que fale direto com 127.0.0.1 forja (ver `rotas.ip_de`) — a
checagem daria a impressão de uma proteção que não existe (o mesmo engano que
o GC documenta em `ip_cliente`).
O IP fica gravado só para a pessoa reconhecer o aparelho na lista.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

from . import ContaErro, config, db
from .usuarios import Usuario, de_linha

_TOKEN_MAX = 200
_UA_MAX = 300
_IP_MAX = 100
# Atualizar `visto_em` a cada requisição seria uma escrita (com o lock de
# escrita do processo) por request. Uma vez por minuto basta para a lista de
# sessões dizer "último uso".
_VISTO_INTERVALO_S = 60
_PURGA_DIAS = 7
_ID_RE = re.compile(r"^[0-9a-f]{16}$")
# Depois de `girar`, o token de onde o pedido veio vale mais estes segundos.
# O token novo só chega ao navegador no Set-Cookie da resposta; até o
# navegador gravá-lo, os pedidos que já saíram da mesma aba (o auto-sync de
# 5 s, o poll de progresso de 800 ms) e das outras abas levam o cookie velho.
# Sem a folga, um deles voltava 401, o common.js mandava a aba para /login e
# a pessoa perdia a tela dos códigos de recuperação, que só aparecem uma vez.
# A folga vale só para AQUELE token (as outras sessões caem na hora) e acaba
# antes se qualquer outra revogação o alcançar (logout, desativar, link).
FOLGA_GIRAR_S = 15
# Uma sessão "viva" para quem REVOGA: sem revogação ou dentro da folga.
_VIVA = "(revogado_em IS NULL OR revogado_em > ?)"


@dataclass(frozen=True)
class Sessao:
    token_hash: str
    usuario: Usuario
    csrf_hash: str
    criado_em: float
    expira_em: float
    visto_em: float
    # Token já girado, vivendo só a folga (`FOLGA_GIRAR_S`). A folga existe
    # para os pedidos de LEITURA que já estavam no ar; o porteiro recusa
    # escrita com ela (ver whisper-app `_auth_and_csrf_guard`).
    em_folga: bool = False

    @property
    def id(self) -> str:
        """Identifica a sessão na tela sem expor nada útil: 16 hex do hash
        não reconstroem o hash, muito menos o token."""
        return self.token_hash[:16]


def sha(valor: str) -> str:
    return hashlib.sha256(valor.encode("utf-8", "surrogatepass")).hexdigest()


def _token_ok(token) -> bool:
    return isinstance(token, str) and 0 < len(token) <= _TOKEN_MAX


# Recusa de `abrir` quando a conta mudou durante o login (ver abaixo).
CONTA_MUDOU = "A conta mudou enquanto você entrava. Entre de novo."
# Recusa de `girar` (e da troca de senha) quando a sessão de origem caiu ou a
# conta foi desativada enquanto o pedido rodava.
SESSAO_CAIU = "Sua sessão foi encerrada enquanto o pedido rodava. Entre de novo."


def abrir(usuario_id: int, *, ip: str | None = None,
          user_agent: str | None = None, senha_ate: "float | None" = None,
          sem_2fa: bool = False, totp_segredo: "str | None" = None) -> tuple[str, str]:
    """Cria a sessão. Devolve (token, csrf) — os valores que vão nos cookies.

    `senha_ate` e `sem_2fa` fecham a corrida do login que já estava no meio do
    scrypt quando a conta foi reforçada. A senha é conferida contra uma linha
    lida ANTES do scrypt; se, nesse meio-tempo, a dona trocou a senha ou ligou
    o 2FA (e o `girar` derrubou as sessões que existiam), a sessão deste login
    nascia DEPOIS e sobrevivia — aberta com a senha antiga, ou só com a senha
    numa conta que já exige o código. Agora a conta é relida na MESMA
    transação do INSERT:

    * `senha_ate`: o instante em que a conferência começou. Senha trocada
      depois dele → recusa (401).
    * `sem_2fa`: o login decidiu "não precisa de código". 2FA ativo agora →
      recusa (401); entrando de novo, cai no desafio.
    * `totp_segredo`: o segundo passo do login conferiu o código contra ESTE
      segredo (cifrado). Trocado de aparelho ou 2FA desligado depois → recusa.
      O 2º passo passa também `senha_ate` = criado_em do desafio: o desafio é
      consumido numa transação e a sessão nasce em outra, e uma troca de
      senha/aparelho (com o `girar`) no meio não acharia esta sessão.

    A conta tem de estar ATIVA sempre, com ou sem os argumentos: uma
    desativação que cai entre a conferência e o INSERT já passou pela
    revogação, e a sessão nascida depois ressuscitaria na reativação.
    """
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    agora = db.agora()
    expira = agora + config().sessao_dias * 86400
    try:
        with db.write() as c:
            ainda = c.execute(
                "SELECT 1 FROM usuarios WHERE id = ? AND ativo = 1"
                " AND (? IS NULL OR senha_trocada_em IS NULL OR senha_trocada_em <= ?)"
                " AND (? = 0 OR totp_segredo IS NULL OR totp_confirmado_em IS NULL)"
                " AND (? IS NULL OR (totp_segredo = ? AND totp_confirmado_em IS NOT NULL))",
                (usuario_id, senha_ate, senha_ate, 1 if sem_2fa else 0,
                 totp_segredo, totp_segredo)).fetchone()
            if ainda is None:
                existe = c.execute("SELECT 1 FROM usuarios WHERE id = ?",
                                   (usuario_id,)).fetchone()
                if existe is None:
                    raise ContaErro("Conta não encontrada.", 404)
                raise ContaErro(CONTA_MUDOU, 401)
            c.execute(
                "INSERT INTO sessoes (token_hash, usuario_id, csrf_hash, criado_em, expira_em, visto_em,"
                " ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sha(token), usuario_id, sha(csrf), agora, expira, agora,
                 (str(ip)[:_IP_MAX] if ip else None),
                 (str(user_agent)[:_UA_MAX] if user_agent else None)))
    except Exception as exc:
        # FK: a conta sumiu entre a senha e a sessão (removida no meio do login).
        if "FOREIGN KEY" in str(exc).upper():
            raise ContaErro("Conta não encontrada.", 404) from None
        raise
    return token, csrf


def validar(token: str | None) -> Sessao | None:
    """A sessão deste token, ou None.

    Token vazio, não-texto ou maior que 200 caracteres volta None SEM abrir o
    banco: o middleware chama isto em toda requisição, inclusive as anônimas,
    e um cookie de megabytes não pode virar um sha256 + consulta por request.
    """
    if not _token_ok(token):
        return None
    th = sha(token)
    agora = db.agora()
    with db.read() as c:
        linha = c.execute(
            "SELECT s.token_hash AS s_token_hash, s.csrf_hash AS s_csrf_hash,"
            " s.criado_em AS s_criado_em, s.expira_em AS s_expira_em, s.visto_em AS s_visto_em,"
            " s.revogado_em AS s_revogado_em,"
            " u.* FROM sessoes s JOIN usuarios u ON u.id = s.usuario_id"
            " WHERE s.token_hash = ? AND (s.revogado_em IS NULL OR s.revogado_em > ?)"
            " AND s.expira_em > ? AND u.ativo = 1",
            (th, agora, agora)).fetchone()
    if linha is None:
        return None
    visto = linha["s_visto_em"]
    if agora - visto >= _VISTO_INTERVALO_S:
        with db.write() as c:
            c.execute("UPDATE sessoes SET visto_em = ? WHERE token_hash = ?", (agora, th))
        visto = agora
    return Sessao(token_hash=linha["s_token_hash"], usuario=de_linha(linha),
                  csrf_hash=linha["s_csrf_hash"], criado_em=linha["s_criado_em"],
                  expira_em=linha["s_expira_em"], visto_em=visto,
                  em_folga=linha["s_revogado_em"] is not None)


def csrf_confere(sessao: Sessao, enviado: str | None) -> bool:
    """O cabeçalho bate com o CSRF da sessão?

    O sha vem ANTES de comparar: `compare_digest` com texto não-ASCII levanta
    TypeError, e o cabeçalho é texto que o atacante escolhe — um estouro aqui
    seria 500 no lugar de 403. Os dois lados viram 64 hex, sempre ASCII.
    """
    if sessao is None or not _token_ok(enviado):
        return False
    try:
        calculado = sha(enviado)
    except UnicodeError:      # surrogate solto: não é um CSRF que nós emitimos
        return False
    return hmac.compare_digest(calculado.encode(), str(sessao.csrf_hash).encode())


def renovar_csrf(token_hash: str) -> "str | None":
    """CSRF novo para a sessão; grava o hash e devolve o valor em claro (para o cookie).

    None quando nada foi gravado: a sessão já não está ativa (a que ficou na
    folga do `girar`, ou revogada entre o porteiro e aqui). Devolver o valor
    mesmo assim punha no cookie um CSRF que não vale para sessão nenhuma — e,
    se essa resposta chegasse depois dos cookies do `girar`, apagava o CSRF
    BOM da sessão nova.
    """
    csrf = secrets.token_urlsafe(24)
    with db.write() as c:
        n = c.execute("UPDATE sessoes SET csrf_hash = ? WHERE token_hash = ?"
                      " AND revogado_em IS NULL AND expira_em > ?",
                      (sha(csrf), token_hash, db.agora())).rowcount
    return csrf if n else None


def encerrar(token: str | None, motivo: str = "logout") -> None:
    """Encerra a sessão deste token (o "Sair").

    Corta também a folga do `girar` da mesma pessoa: quem troca a senha por
    desconfiança e clica em Sair logo depois não pode deixar o cookie VELHO
    (o que talvez esteja copiado) lendo por mais alguns segundos.
    """
    if not _token_ok(token):
        return
    agora = db.agora()
    th = sha(token)
    with db.write() as c:
        linha = c.execute("SELECT usuario_id FROM sessoes WHERE token_hash = ?", (th,)).fetchone()
        c.execute("UPDATE sessoes SET revogado_em = ?, motivo_revogacao = ?"
                  " WHERE token_hash = ? AND " + _VIVA, (agora, motivo, th, agora))
        if linha is not None:
            cortar_folga(c, linha[0], agora)


def encerrar_por_id(usuario_id: int, sessao_id: str, motivo: str = "manual") -> bool:
    """Encerra UMA sessão da pessoa pelo id curto da tela. False = não achou.

    O `usuario_id` no WHERE é o que impede alguém de derrubar sessão alheia
    mandando o id dela.
    """
    if not isinstance(sessao_id, str) or not _ID_RE.match(sessao_id):
        return False
    agora = db.agora()
    with db.write() as c:
        n = c.execute(
            "UPDATE sessoes SET revogado_em = ?, motivo_revogacao = ?"
            " WHERE usuario_id = ? AND substr(token_hash, 1, 16) = ?"
            " AND revogado_em IS NULL AND expira_em > ?",
            (agora, motivo, usuario_id, sessao_id, agora)).rowcount
        # A sessão em folga (depois de girar) não aparece na lista, mas o
        # "encerrar" de qualquer uma corta a folga também.
        cortar_folga(c, usuario_id, agora)
    return n > 0


def encerrar_todas(usuario_id: int, *, exceto_token_hash: str | None = None,
                   motivo: str = "manual") -> int:
    """Derruba todas as sessões ativas da pessoa; devolve quantas caíram.

    `exceto_token_hash` poupa a sessão de onde o pedido veio: quem acabou de
    reforçar a própria conta (senha nova, 2FA) não deve ser expulso por isso
    (GC revogar_outras_sessoes).
    """
    agora = db.agora()
    sql = ("UPDATE sessoes SET revogado_em = ?, motivo_revogacao = ?"
           " WHERE usuario_id = ? AND revogado_em IS NULL AND expira_em > ?")
    args: list = [agora, motivo, usuario_id, agora]
    if exceto_token_hash:
        sql += " AND token_hash <> ?"
        args.append(exceto_token_hash)
    with db.write() as c:
        n = c.execute(sql, args).rowcount
        cortar_folga(c, usuario_id, agora)
        return n


def cortar_folga(c, usuario_id: int, agora: float) -> None:
    """Encerra já a sessão que ainda estava na folga do `girar`. Para quem
    revoga sessões por outro caminho (desativar, link de recuperação)."""
    c.execute("UPDATE sessoes SET revogado_em = ? WHERE usuario_id = ? AND revogado_em > ?",
              (agora, usuario_id, agora))


def girar(usuario_id: int, *, motivo: str, ip: str | None = None,
          user_agent: str | None = None,
          token_atual_hash: str | None = None) -> tuple[str, str]:
    """Abre uma sessão NOVA e derruba TODAS as outras da pessoa, inclusive a
    de onde o pedido veio. Devolve (token, csrf) para os cookies novos.

    Para quem acabou de reforçar a própria conta (senha nova, 2FA ligado).
    `encerrar_todas(exceto=atual)` poupava o TOKEN atual, não o aparelho: uma
    cópia roubada daquele cookie (perfil do navegador copiado, HAR, malware)
    seguia valendo por até 30 dias — e aparecia em Minha conta como a mesma
    linha "atual", sem como a dona vê-la nem encerrá-la. Girando o token, a
    cópia morre junto com as outras, e quem pediu continua logado com o novo.

    Abrir e derrubar na MESMA transação: nunca há um instante sem sessão (a
    pessoa não é expulsa por uma falha no meio) nem com a antiga ainda viva
    depois da nova.

    `token_atual_hash` (o da sessão de onde o pedido veio) ganha a folga de
    `FOLGA_GIRAR_S`: revogado com `revogado_em` no futuro, para os pedidos que
    já saíram com o cookie velho não voltarem 401 (ver a constante).

    Como em `abrir`, a conta é relida na MESMA transação do INSERT: precisa
    estar ATIVA e, com `token_atual_hash`, a sessão de origem precisa estar
    viva. O pedido que gira (troca de senha, 2FA) passou pelo porteiro antes
    de dois scrypt; uma desativação ou um "Encerrar todas" no meio já passou
    pela revogação, e a sessão nascida aqui depois sobreviveria — 30 dias
    valendo na reativação, ou a sessão que a dona/o admin acabou de derrubar
    voltando com outro token. Recusa com 401 (`SESSAO_CAIU`).
    """
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    agora = db.agora()
    expira = agora + config().sessao_dias * 86400
    th = sha(token)
    with db.write() as c:
        if c.execute("SELECT 1 FROM usuarios WHERE id = ? AND ativo = 1",
                     (usuario_id,)).fetchone() is None:
            raise ContaErro(SESSAO_CAIU, 401)
        origem_morta = bool(token_atual_hash) and c.execute(
                "SELECT 1 FROM sessoes WHERE token_hash = ? AND usuario_id = ?"
                " AND expira_em > ? AND " + _VIVA,
                (token_atual_hash, usuario_id, agora, agora)).fetchone() is None
        c.execute("UPDATE sessoes SET revogado_em = ?, motivo_revogacao = ?"
                  " WHERE usuario_id = ? AND " + _VIVA, (agora, motivo, usuario_id, agora))
        # Sessão de origem derrubada no meio (outra sessão chamou "encerrar" nela entre a
        # gravação da senha/2FA e este giro): a senha nova ou o 2FA JÁ valem, então as outras
        # sessões caem mesmo assim (UPDATE acima, gravado no commit) e só não nasce sessão
        # nova. Recusar antes do UPDATE deixava viva justamente a sessão do invasor.
        if origem_morta:
            token = None
        elif token_atual_hash:
            c.execute("UPDATE sessoes SET revogado_em = ? WHERE token_hash = ? AND usuario_id = ?"
                      " AND revogado_em = ?",
                      (agora + FOLGA_GIRAR_S, token_atual_hash, usuario_id, agora))
        if token:
            c.execute(
                "INSERT INTO sessoes (token_hash, usuario_id, csrf_hash, criado_em, expira_em,"
                " visto_em, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (th, usuario_id, sha(csrf), agora, expira, agora,
                 (str(ip)[:_IP_MAX] if ip else None),
                 (str(user_agent)[:_UA_MAX] if user_agent else None)))
    if token is None:
        raise ContaErro(SESSAO_CAIU, 401)
    return token, csrf


def listar(usuario_id: int) -> list[dict]:
    """Sessões ativas da pessoa, a mais recente primeiro."""
    with db.read() as c:
        linhas = c.execute(
            "SELECT token_hash, criado_em, visto_em, expira_em, ip, user_agent FROM sessoes"
            " WHERE usuario_id = ? AND revogado_em IS NULL AND expira_em > ?"
            " ORDER BY criado_em DESC", (usuario_id, db.agora())).fetchall()
    return [{"id": r["token_hash"][:16], "criado_em": r["criado_em"], "visto_em": r["visto_em"],
             "expira_em": r["expira_em"], "ip": r["ip"], "user_agent": r["user_agent"]}
            for r in linhas]


def contar_ativas(usuario_id: int | None = None) -> int:
    sql = "SELECT COUNT(*) FROM sessoes WHERE revogado_em IS NULL AND expira_em > ?"
    args: list = [db.agora()]
    if usuario_id is not None:
        sql += " AND usuario_id = ?"
        args.append(usuario_id)
    with db.read() as c:
        return int(c.execute(sql, args).fetchone()[0])


def purgar() -> int:
    """Sessão revogada ou expirada sai da tabela depois de 7 dias. O que
    interessa dela (entrou, saiu) já está na auditoria."""
    corte = db.agora() - _PURGA_DIAS * 86400
    with db.write() as c:
        return c.execute("DELETE FROM sessoes WHERE (revogado_em IS NOT NULL AND revogado_em < ?)"
                         " OR expira_em < ?", (corte, corte)).rowcount
