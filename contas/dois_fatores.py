"""Verificação em duas etapas: cadastro TOTP, códigos de recuperação e o
desafio entre a senha e o código.

Porta do modelo de `gc-digital-care backend/security.py` (seção "Verificacao
em duas etapas") para SQLite. Os comentários longos vêm de lá e explicam bugs
que já aconteceram — não são enfeite.

Regras deste módulo:

- Nenhuma função abre `db.write()` dentro de outra (duas conexões com
  BEGIN IMMEDIATE se esperam até o busy_timeout). Por isso as chamadas a
  `tentativas.*` e `usuarios.obter` ficam FORA das transações daqui.
- Contadores (janela TOTP, tentativas do desafio) são decididos por
  `UPDATE … WHERE … RETURNING` dentro da transação — o equivalente do GC às
  instruções únicas do Postgres. Ler, comparar em Python e gravar depois é
  exatamente o furo que o GC já pagou (ver `desafio_resolver`).
- Nada de segredo, URI, código ou token em log ou auditoria. A auditoria dos
  eventos de 2FA ("Ativou…", "Código de verificação incorreto", "Entrou com
  código de recuperação…") é de quem chama (rotas/CLI), que sabe o ator, o IP
  e o resultado da operação inteira — igual ao GC, onde isso mora em
  `api/auth.py`.
"""
from __future__ import annotations

import hashlib
import secrets

from . import ContaErro, config
from . import auditoria, cripto, db, tentativas, totp, usuarios

QTD_CODIGOS = 8

# Teto de comprimento do token do desafio antes de abrir o banco: o token
# legítimo tem 43 caracteres (token_urlsafe(32)). Um corpo de megabytes não
# deve virar sha256 + consulta.
_TOKEN_MAX = 200
_USER_AGENT_MAX = 300   # mesmo corte de `sessoes`
_IP_MAX = 64

_GENERICO = "Código inválido ou expirado."


def _sha(valor: str) -> str:
    # Mesma fórmula de `sessoes.sha`; repetida aqui para o 2FA não depender
    # do módulo de sessões só por uma linha.
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()


def _corta(valor: str | None, limite: int) -> str | None:
    if valor is None:
        return None
    return str(valor)[:limite]


# =============================================================================
# Cadastro do aplicativo
# =============================================================================

def iniciar(usuario_id: int) -> str:
    """Gera um segredo NOVO, em cadastro. Não mexe no que já vale.

    Sempre um segredo novo, mesmo em recadastro: reaproveitar o anterior
    manteria válido um aplicativo que a pessoa está justamente trocando —
    o telefone perdido, por exemplo.

    Grava em `totp_pendente`, e não em `totp_segredo`. Escrever por cima do
    que vale (como o GC fazia antes) desligava a verificação de quem começasse
    a trocar de telefone e parasse no meio: a conta voltava a entrar só com a
    senha, sem ninguém ter pedido e sem aviso. É justamente o caminho de quem
    perdeu o aparelho.

    Devolve o segredo em claro — a única vez que ele sai daqui. Quem chama
    mostra para a própria pessoa (QR/texto) e não guarda nem loga.
    """
    segredo = totp.gerar_segredo()
    cifrado = cripto.cifrar(segredo)
    with db.write() as c:
        linha = c.execute(
            "UPDATE usuarios SET totp_pendente = ?, atualizado_em = ? "
            "WHERE id = ? RETURNING id",
            (cifrado, db.agora(), usuario_id)).fetchone()
    if not linha:
        raise ContaErro("Conta não encontrada.", 404)
    return segredo


def cancelar(usuario_id: int) -> None:
    """Desiste do segredo em cadastro. O que já valia continua valendo."""
    with db.write() as c:
        c.execute("UPDATE usuarios SET totp_pendente = NULL, atualizado_em = ? "
                  "WHERE id = ? AND totp_pendente IS NOT NULL",
                  (db.agora(), usuario_id))


def confirmar(usuario_id: int, codigo: str) -> bool:
    """Promove o segredo em cadastro a valer. A troca é atômica.

    Só aqui o 2FA passa a ser exigido no login — e, num recadastro, só aqui
    o telefone antigo deixa de servir.

    Quem chama decide o resto (derrubar as outras sessões, gerar os códigos
    de recuperação, auditar): esta função só troca o segredo.
    """
    with db.read() as c:
        linha = c.execute("SELECT totp_pendente FROM usuarios WHERE id = ?",
                          (usuario_id,)).fetchone()
    cifrado = linha["totp_pendente"] if linha else None
    segredo = cripto.decifrar(cifrado)
    if not segredo:
        return False
    contador = totp.contador_de(segredo, codigo, db.agora())
    if contador is None:
        return False
    # `totp_ultimo_contador` já nasce com a janela gasta: o código que a
    # pessoa usou para CONFIRMAR o cadastro não pode servir para entrar em
    # seguida.
    #
    # `AND totp_pendente = ?` (o MESMO texto cifrado que acabou de ser
    # conferido): entre a leitura acima e este UPDATE, outra aba pode ter
    # clicado "Trocar de aparelho" e gravado um pendente novo. Sem a condição,
    # o código conferido contra o segredo A promoveria o segredo B — que a
    # pessoa nunca provou ter no telefone, e a conta ficaria trancada atrás
    # de um aplicativo que não existe.
    agora = db.agora()
    with db.write() as c:
        gravou = c.execute(
            """UPDATE usuarios
                  SET totp_segredo = totp_pendente,
                      totp_pendente = NULL,
                      totp_confirmado_em = ?,
                      totp_ultimo_contador = ?,
                      atualizado_em = ?
                WHERE id = ? AND totp_pendente = ?
            RETURNING id""",
            (agora, contador, agora, usuario_id, cifrado)).fetchone()
    return bool(gravou)


def desligar(usuario_id: int) -> None:
    """Tira o 2FA e QUEIMA os códigos de recuperação.

    Deixar os códigos para trás faria eles continuarem valendo num
    recadastro futuro — códigos que a pessoa imprimiu há meses e talvez
    tenha perdido.

    `usado_em`, não DELETE: a tabela guarda o histórico de propósito, para a
    auditoria poder responder quando cada código foi usado ou invalidado.

    As duas escritas na MESMA transação: um meio-termo (2FA desligado com
    códigos ainda valendo) é exatamente o estado que esta função existe para
    impedir.
    """
    agora = db.agora()
    with db.write() as c:
        c.execute("""UPDATE usuarios
                        SET totp_segredo = NULL, totp_pendente = NULL,
                            totp_confirmado_em = NULL, totp_ultimo_contador = NULL,
                            atualizado_em = ?
                      WHERE id = ?""", (agora, usuario_id))
        c.execute("""UPDATE codigos_recuperacao SET usado_em = ?
                      WHERE usuario_id = ? AND usado_em IS NULL""",
                  (agora, usuario_id))


def confere(usuario_id: int, codigo: str) -> bool:
    """Confere o código E QUEIMA a janela dele.

    O TOTP vale 30 s (±1, até 90 s), e dentro desse intervalo o mesmo código
    é aceito quantas vezes for apresentado. É o furo clássico do TOTP: quem
    leu o código por cima do ombro, num phishing ou num log tem um minuto e
    meio para usá-lo também.

    Guardar a última janela aceita fecha isso — só entra código de janela
    MAIS NOVA que a última. O custo é não conseguir entrar duas vezes nos
    mesmos 30 s, que é o que todo mundo já espera do 2FA.
    """
    with db.read() as c:
        linha = c.execute(
            "SELECT totp_segredo, totp_confirmado_em FROM usuarios WHERE id = ?",
            (usuario_id,)).fetchone()
    # Só vale o segredo CONFIRMADO: o pendente é de um cadastro que a pessoa
    # ainda não provou (ver `iniciar`).
    if not linha or linha["totp_confirmado_em"] is None:
        return False
    segredo = cripto.decifrar(linha["totp_segredo"])
    if not segredo:
        return False
    contador = totp.contador_de(segredo, codigo, db.agora())
    if contador is None:
        return False

    # O UPDATE condicional é a própria trava: se outra requisição gravou esta
    # janela (ou uma mais nova) no meio do caminho, `RETURNING` volta vazio e
    # o código é recusado. Duas tentativas simultâneas com o mesmo código —
    # o atacante e a pessoa, por exemplo — só podem resultar em uma sessão.
    with db.write() as c:
        gravou = c.execute(
            """UPDATE usuarios SET totp_ultimo_contador = ?
                WHERE id = ?
                  AND totp_confirmado_em IS NOT NULL
                  AND (totp_ultimo_contador IS NULL OR totp_ultimo_contador < ?)
            RETURNING id""",
            (contador, usuario_id, contador)).fetchone()
    return bool(gravou)


# =============================================================================
# Códigos de recuperação
# =============================================================================

def _normaliza_codigo(codigo: str) -> str:
    """Sem hífens, sem espaços, em maiúsculas.

    O código é mostrado como `A1B2-C3D4` porque assim dá para copiar do papel
    sem errar; a pessoa digita com ou sem o hífen, e as duas formas valem.

    Só ASCII: `isalnum()` sozinho aceita letras e dígitos de outros alfabetos
    (fullwidth etc.), que nunca fazem parte de um código nosso.
    """
    return "".join(ch for ch in str(codigo or "").upper()
                   if ch.isascii() and ch.isalnum())


def gerar_codigos(usuario_id: int) -> list[str]:
    """Gera códigos novos e devolve em CLARO — única vez que eles existem.

    Guardamos só o hash, como nas sessões: um dump do banco não permite
    entrar. Gerar de novo invalida os anteriores, porque a lista impressa
    antiga deixou de valer no instante em que a nova foi criada.

    Tudo numa transação: se a geração morrer no meio, a pessoa não fica com
    os códigos antigos queimados e só metade dos novos gravados.
    """
    agora = db.agora()
    codigos: list[str] = []
    vistos: set[str] = set()
    with db.write() as c:
        # Marca, não apaga: o histórico diz quando cada código saiu de
        # circulação.
        c.execute("""UPDATE codigos_recuperacao SET usado_em = ?
                      WHERE usuario_id = ? AND usado_em IS NULL""",
                  (agora, usuario_id))
        while len(codigos) < QTD_CODIGOS:
            bruto = secrets.token_hex(4).upper()          # 8 caracteres
            # Repetido DENTRO deste lote: o UPSERT abaixo devolveria a mesma
            # linha duas vezes e a tela mostraria 8 códigos com só 7 valendo.
            if bruto in vistos:
                continue
            # `DO UPDATE` e não `DO NOTHING`: o par (usuário, hash) é único e
            # as linhas antigas ficam na tabela. Um sorteio que repetisse um
            # código já gravado seria ENGOLIDO pelo `DO NOTHING` — a pessoa
            # receberia oito códigos na tela e teria sete válidos, sem
            # ninguém perceber. Aqui a linha volta a valer e a conta fecha.
            linha = c.execute(
                """INSERT INTO codigos_recuperacao (usuario_id, codigo_hash, criado_em)
                   VALUES (?, ?, ?)
                   ON CONFLICT (usuario_id, codigo_hash)
                   DO UPDATE SET usado_em = NULL, criado_em = excluded.criado_em
                   RETURNING id""",
                (usuario_id, _sha(bruto), agora)).fetchone()
            if linha:
                vistos.add(bruto)
                codigos.append(f"{bruto[:4]}-{bruto[4:]}")
    return codigos


def usar_codigo(usuario_id: int, codigo: str) -> bool:
    """Consome um código. Cada um vale UMA vez (UPDATE condicional: dois
    pedidos simultâneos com o mesmo código não entram os dois)."""
    alvo = _normaliza_codigo(codigo)
    # Todo código nosso tem 8 caracteres; qualquer outra coisa (por exemplo o
    # código de 6 dígitos do aplicativo, que o desafio tenta aqui depois de o
    # TOTP falhar) sai sem abrir transação de escrita.
    if len(alvo) != 8:
        return False
    with db.write() as c:
        linha = c.execute(
            """UPDATE codigos_recuperacao SET usado_em = ?
                WHERE usuario_id = ? AND codigo_hash = ? AND usado_em IS NULL
            RETURNING id""",
            (db.agora(), usuario_id, _sha(alvo))).fetchone()
    return bool(linha)


def codigos_restantes(usuario_id: int) -> int:
    with db.read() as c:
        linha = c.execute("""SELECT count(*) FROM codigos_recuperacao
                              WHERE usuario_id = ? AND usado_em IS NULL""",
                          (usuario_id,)).fetchone()
    return int(linha[0]) if linha else 0


# =============================================================================
# Estado (para /api/conta, /api/me e o 409 das rotas de administração)
# =============================================================================

def exige_2fa(usuario) -> bool:
    """Admin sem 2FA não administra usuários (o resto do app não exige).

    Só "ativo" conta (segredo E confirmação): exigir durante o cadastro
    trancaria quem desistiu no meio — ver `iniciar`.
    """
    return bool(usuario.is_admin and config().dois_fatores_admin and not usuario.totp_ativo)


def estado(usuario) -> dict:
    """Resumo do 2FA da pessoa, sem nada secreto.

    Relê a conta do banco: as rotas chamam isto logo depois de
    `confirmar`/`desligar`, com o `Usuario` da sessão — que foi carregado
    ANTES da mudança e diria "desligado" para quem acabou de ligar.
    """
    atual = usuarios.obter(usuario.id) or usuario
    return {
        "totp_ativo": bool(atual.totp_ativo),
        "totp_pendente": bool(atual.totp_pendente),
        "totp_confirmado_em": atual.totp_confirmado_em,
        "codigos_restantes": codigos_restantes(atual.id),
        "exigido": exige_2fa(atual),
    }


# =============================================================================
# O intervalo entre as etapas do login
# =============================================================================

def desafio_criar(usuario_id: int, *, ip: str | None = None,
                  user_agent: str | None = None) -> str:
    """Abre o intervalo entre a senha e o código. Devolve o token em claro.

    Guardamos só o sha256, como nas sessões e nos tokens de senha: um dump do
    banco não entrega um passe de entrada pela metade.

    Cada login novo mata os desafios pendentes daquela pessoa. Sem isso,
    quem errasse o código cinco vezes voltaria à tela, digitaria a senha de
    novo e ganharia mais cinco chutes — e mais cinco, sem fim. O teto só vale
    se o desafio anterior morrer.
    """
    token = secrets.token_urlsafe(32)
    agora = db.agora()
    expira = agora + config().desafio_minutos * 60
    # As duas escritas na MESMA transação, e o índice único parcial
    # (`idx_desafio_um_por_usuario`) garantindo o resto.
    #
    # No GC eram dois comandos soltos, e seis logins simultâneos deixavam DOIS
    # desafios vivos — cada um com o próprio teto de cinco chutes. O teto só
    # vale se houver um desafio de cada vez.
    #
    # O GC precisou de `pg_advisory_xact_lock` para os logins simultâneos
    # ESPERAREM em vez de baterem no índice (500 no login). Aqui não: o
    # `BEGIN IMMEDIATE` de `db.write()` já serializa todo escritor do banco,
    # então o segundo login só enxerga a tabela depois do COMMIT do primeiro.
    with db.write() as c:
        c.execute("""UPDATE desafios_2fa SET usado_em = ?
                      WHERE usuario_id = ? AND usado_em IS NULL""",
                  (agora, usuario_id))
        c.execute("""INSERT INTO desafios_2fa
                         (token_hash, usuario_id, criado_em, expira_em, ip, user_agent)
                     VALUES (?, ?, ?, ?, ?, ?)""",
                  (_sha(token), usuario_id, agora, expira,
                   _corta(ip, _IP_MAX), _corta(user_agent, _USER_AGENT_MAX)))
    return token


def desafio_resolver(token: str, codigo: str, *, ip: str | None = None,
                     user_agent: str | None = None):
    """Segundo passo: devolve `(usuario, por_recuperacao)` ou levanta ContaErro.

    Aceita o código do aplicativo OU um código de recuperação — a pessoa que
    perdeu o telefone entra pelo papel, e é o mesmo campo na tela.

    A mensagem de erro é a MESMA para desafio inexistente, expirado, já usado
    e código errado. Distinguir transformaria a resposta num oráculo: "este
    e-mail tem 2FA", "este desafio existe". E é uma frase só, sem instrução:
    "Entre novamente" contradiria a tela, que deixa a pessoa corrigir o
    código ali mesmo em vez de expulsá-la para a senha a cada dígito errado.

    `ip` não é comparado com o do desafio (o GC compara): atrás do Tailscale
    Funnel todo request chega como 127.0.0.1, e uma checagem que passa sempre
    é promessa de segurança que não se cumpre. Fica na assinatura para o
    registro e para o dia em que houver IP de verdade.

    **Só o código errado de um desafio de verdade vai para a auditoria.**
    Desafio vazio, inventado, vencido ou esgotado volta o mesmo 401/429 sem
    gravar linha nenhuma: a rota é anônima, e a auditoria não se apaga por 90
    dias — se cada POST com `{"desafio": "x"}` virasse uma linha, um script
    enchia o disco do banco e soterrava a tela de auditoria sem gastar nada.
    Um desafio de verdade só nasce de quem acertou a senha, e cada código
    errado conta na trava por e-mail; então as linhas de auditoria daqui têm
    teto pela própria trava.
    """
    if not token or len(str(token)) > _TOKEN_MAX:
        raise ContaErro(_GENERICO, 401)
    th = _sha(str(token))
    agora = db.agora()

    with db.read() as c:
        linha = c.execute(
            """SELECT u.* FROM desafios_2fa d
                 JOIN usuarios u ON u.id = d.usuario_id
                WHERE d.token_hash = ?
                  AND d.usado_em IS NULL
                  AND d.expira_em > ?
                  AND u.ativo = 1""", (th, agora)).fetchone()
    if not linha:
        raise ContaErro(_GENERICO, 401)
    usuario = usuarios.de_linha(linha)

    # A trava por e-mail vale TAMBÉM aqui, não só na abertura do desafio.
    #
    # Sem esta checagem, um desafio aberto antes da trava continuava
    # conferindo código depois dela: errar 5 no desafio A, entrar de novo
    # (5 < 8, abre o B) e errar mais 5 dava 10 chutes — os dois últimos com o
    # e-mail já trancado, conferindo TOTP de verdade. Se um deles acertasse, a
    # sessão abria durante a trava, contra a regra de contas/tentativas.py
    # ("trancado inclusive para a senha certa"); o teto efetivo subia de 8
    # para até 12 chutes por janela.
    #
    # Trancado: registra como barrada (não conta, como no login), mata o
    # desafio — passada a espera, a pessoa entra de novo pela senha — e diz
    # quantos minutos faltam.
    if tentativas.travado(usuario.email):
        tentativas.registrar_barrada(usuario.email)
        with db.write() as c:
            c.execute("UPDATE desafios_2fa SET usado_em = ? WHERE token_hash = ? AND usado_em IS NULL",
                      (agora, th))
        espera = tentativas.frase_espera(usuario.email) or "Aguarde alguns minutos e entre novamente."
        raise ContaErro(f"Muitas tentativas. {espera}", 429,
                        retry_after=max(1, tentativas.segundos_restantes(usuario.email)))

    # O teto de chutes, decidido e contado num comando só.
    #
    # No GC era SELECT → compara → UPDATE, em três idas ao banco: oito chutes
    # simultâneos liam `tentativas` antes de qualquer incremento, todos
    # passavam pela comparação, e o contador terminava em 8 com teto 5. Num
    # espaço de um milhão de códigos, multiplicar chutes por paralelismo é
    # exatamente o que o teto existe para impedir.
    #
    # `WHERE tentativas < ? RETURNING` decide e conta de uma vez: quem não
    # recebe linha de volta já passou do teto (ou o desafio morreu no meio do
    # caminho — a segunda consulta, na MESMA transação, separa os dois casos).
    teto = config().desafio_tentativas
    esgotado = False
    with db.write() as c:
        contou = c.execute(
            """UPDATE desafios_2fa SET tentativas = tentativas + 1
                WHERE token_hash = ? AND usado_em IS NULL AND expira_em > ?
                  AND tentativas < ?
            RETURNING tentativas""", (th, agora, teto)).fetchone()
        if not contou:
            vivo = c.execute(
                """SELECT 1 FROM desafios_2fa
                    WHERE token_hash = ? AND usado_em IS NULL AND expira_em > ?""",
                (th, agora)).fetchone()
            if vivo:
                esgotado = True
                c.execute("UPDATE desafios_2fa SET usado_em = ? WHERE token_hash = ?",
                          (agora, th))
    if esgotado:
        # Este pedido não conferiu código nenhum — as falhas que esgotaram o
        # desafio já foram contadas uma a uma. Entra como "barrada" (conta=0),
        # que fica no registro sem empurrar a soltura da trava.
        tentativas.registrar_barrada(usuario.email)
        # A saída oferecida tem de ser uma saída ABERTA.
        #
        # Errar o código conta na MESMA trava por e-mail que a senha usa
        # (ver abaixo). Então mandar "entre novamente com e-mail e senha"
        # depois de N falhas pode mandar a pessoa para uma porta que as
        # próprias falhas trancaram: a senha certa volta 429 e não há mais
        # nada a fazer na tela. Medido no GC com o teto de fábrica (8 na
        # trava, 5 no desafio): quem já tinha errado 3 senhas antes de
        # acertar fecha os 8 no quinto código errado.
        #
        # Quando a senha TAMBÉM está bloqueada, a frase diz quantos minutos
        # faltam. Quando não está — o caso comum —, a instrução continua
        # certa e continua sendo dada.
        espera = tentativas.frase_espera(usuario.email)
        if espera:
            raise ContaErro(f"Muitas tentativas. {espera}", 429,
                            retry_after=tentativas.segundos_restantes(usuario.email))
        raise ContaErro("Muitas tentativas. Entre novamente com e-mail e senha.", 429)
    if not contou:
        # Desafio usado ou vencido entre a leitura e a escrita.
        raise ContaErro(_GENERICO, 401)

    ok = confere(usuario.id, codigo)
    por_recuperacao = False
    if not ok:
        ok = usar_codigo(usuario.id, codigo)
        por_recuperacao = ok
    if not ok:
        # Achado D-2 do GC: o teto de 5 é por DESAFIO, e nada impede abrir
        # desafios sem fim — (login + 5 chutes), repetido, dava chutes
        # ilimitados nos seis dígitos para quem já tem a senha. Gravando a
        # falha na MESMA trava por e-mail que a senha usa, errar o código
        # conta igual a errar a senha: passado o limite, o próprio login para
        # de abrir desafio novo.
        #
        # A falha e a linha de auditoria vão na MESMA transação: são um fato só
        # (e a auditoria, aninhada, vira SAVEPOINT — se ela falhar, a falha da
        # trava continua gravada). Com `ator`: aqui se sabe de quem era o desafio.
        with db.write():
            tentativas.registrar_falha(usuario.email)
            auditoria.registrar("Acesso", "Código de verificação incorreto", ator=usuario,
                                alvo_id=usuario.id, ip=ip, user_agent=user_agent)
        raise ContaErro(_GENERICO, 401)

    # Consome o desafio — condicional: dois pedidos simultâneos com códigos
    # válidos diferentes (o do aplicativo e um do papel, por exemplo) não
    # abrem duas sessões com o mesmo passe.
    with db.write() as c:
        consumiu = c.execute(
            """UPDATE desafios_2fa SET usado_em = ?
                WHERE token_hash = ? AND usado_em IS NULL
            RETURNING usuario_id""", (db.agora(), th)).fetchone()
    if not consumiu:
        raise ContaErro(_GENERICO, 401)
    return usuario, por_recuperacao


def desafios_purgar() -> int:
    """Desafio gasto ou vencido sai da tabela no dia seguinte.

    Não há o que auditar aqui — o que interessa (entrou, não entrou, tentou)
    já está na auditoria, que é somente-inserção. A tabela existe só para o
    intervalo de cinco minutos, e deixar restos dela crescendo seria acumular
    hash de token sem uso.
    """
    limite = db.agora() - 86400
    with db.write() as c:
        cur = c.execute("DELETE FROM desafios_2fa WHERE criado_em < ?", (limite,))
        return cur.rowcount or 0
