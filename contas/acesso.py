"""Conferência de e-mail + senha: o primeiro passo do login.

**O login é uniforme no tempo e na mensagem** (GC security.authenticate).
E-mail inexistente, convidado que ainda não criou senha, conta desativada e
senha errada devolvem a MESMA frase e pagam o MESMO custo de hash. Responder
"esse e-mail não existe" — ou responder mais rápido quando não existe —
entrega a quem está de fora a lista de quem trabalha aqui.

**As conferências são serializadas por um lock do processo.** A rota roda
isto numa thread do threadpool (para o scrypt não travar o servidor); sem o
lock, tentativas em paralelo multiplicariam a velocidade de força bruta pelo
número de threads. É a mesma lição do `auth.py` antigo (`_check_lock`).

**A fila desse lock tem tamanho fixo** (`_na_vez`). Sem IP de verdade não há
freio por origem, e com e-mails aleatórios a trava por e-mail nunca dispara:
um script mandando logins sem parar empilhava pedidos no lock, cada um
segurando uma thread do threadpool (que é a mesma do resto do app), e o login
de quem trabalha aqui esperava segundos na fila. Com a fila cheia, o pedido
seguinte volta 429 na hora — sem hash, sem gravar nada — e as threads ficam
livres para o resto do servidor. Não distingue atacante de pessoa (não há com
o quê); o que garante é que a espera tem teto e que o ataque não derruba as
outras telas. A recusa é igual para qualquer e-mail, então não vira oráculo.

**Só conta que existe vai para a auditoria.** A linha de auditoria não se
apaga por 90 dias; gravar uma por e-mail inventado deixava qualquer anônimo
encher o banco. O e-mail tentado continua em `tentativas_login` (que se apaga
em um dia) — é ali que a trava conta, para conta existente ou não. Para o
tempo de resposta não dizer quem existe, a linha de auditoria entra na MESMA
transação da falha: os dois casos pagam um COMMIT, e um INSERT a mais dentro
dele não se mede pela rede.

Nada aqui abre sessão: quem chama decide se ainda falta o segundo fator.
"""
from __future__ import annotations

import contextlib
import threading

from . import SENHA_MAX, ContaErro
from . import auditoria, db, senhas, tentativas, usuarios
from .usuarios import Usuario

_lock = threading.Lock()

# Um conferindo + até `_FILA_MAX` esperando. Cada conferência leva umas
# dezenas de ms (scrypt n=32768), então quem entra na fila espera no máximo
# algumas centenas de ms; o threadpool do servidor tem 40 threads, e o login
# nunca ocupa mais que `_FILA_MAX + 1` delas.
_FILA_MAX = 8
_vagas = threading.BoundedSemaphore(_FILA_MAX + 1)
_OCUPADO = "Muitas tentativas de entrada agora. Aguarde alguns segundos e tente de novo."
_OCUPADO_RETRY_S = 5

_GENERICO = "E-mail ou senha incorretos."


@contextlib.contextmanager
def _na_vez():
    """O `_lock`, com fila de tamanho fixo (ver a docstring do módulo).

    Fila cheia → 429 imediato, antes de ler ou gravar qualquer coisa: não conta
    na trava (nada foi conferido) e não deixa rastro no banco, senão a recusa
    viraria ela mesma o jeito de encher o disco.
    """
    if not _vagas.acquire(blocking=False):
        raise ContaErro(_OCUPADO, 429, retry_after=_OCUPADO_RETRY_S)
    try:
        with _lock:
            yield
    finally:
        _vagas.release()


def _erro_trava(email: str) -> ContaErro:
    """429 com o NÚMERO de minutos, não "alguns minutos".

    "Alguns minutos" não diz se vale esperar ou se é hora de chamar o
    administrador — e quem não sabe quanto falta tenta de novo a cada trinta
    segundos, que é justamente o que a trava existe para evitar (GC).
    """
    minutos = tentativas.minutos_restantes(email)
    segundos = tentativas.segundos_restantes(email)
    quanto = (f"Aguarde {minutos} minuto{'s' if minutos > 1 else ''}" if minutos
              else "Aguarde alguns minutos")
    return ContaErro(f"Muitas tentativas. {quanto} ou procure o administrador.", 429,
                     retry_after=max(1, segundos))


def autenticar(email: str, senha: str, *, ip: str | None = None,
               user_agent: str | None = None) -> Usuario:
    """O usuário dono deste e-mail e senha, ou ContaErro (401 genérico / 429).

    `ip`/`user_agent` são opcionais e só vão para a linha de auditoria da
    tentativa inválida (não decidem nada — ver contas/sessoes.py sobre IP).
    """
    email = usuarios.normaliza_email(email)
    senha = senha if isinstance(senha, str) else ""
    with _na_vez():
        # A trava vem PRIMEIRO, antes de qualquer conferência (inclusive a do
        # tamanho, abaixo): com o e-mail trancado, nada é conferido e nada
        # conta. Na ordem inversa, uma senha de 257+ caracteres passava pela
        # trava — voltava 401 "senha incorreta" para quem está trancado e
        # contava mais uma falha, recomeçando o relógio da soltura: um anônimo
        # mantinha qualquer conta trancada para sempre.
        if tentativas.travado(email):
            # Barrada: não conta e não grava nada (ver contas/tentativas.py).
            # Nem na auditoria: é tabela que não se apaga por 90 dias, e cada
            # clique de quem está trancado viraria uma linha lá.
            tentativas.registrar_barrada(email)
            raise _erro_trava(email)

        # Senha acima do teto nunca foi gravada (senhas.valida recusa), então
        # não há conta para a qual ela possa estar certa. Recusar aqui evita
        # hashear um texto arbitrariamente longo vindo de quem nem tem sessão;
        # a resposta e o custo são os MESMOS das outras falhas, e ela conta na
        # trava como qualquer senha errada (no GC também conta).
        if len(senha) > SENHA_MAX:
            senhas.gastar_custo("")
            _falhou(email, usuarios.linha_por_email(email), ip, user_agent)
            raise ContaErro(_GENERICO, 401)

        linha = usuarios.linha_por_email(email)
        if linha is None or not linha["senha_hash"] or not linha["ativo"]:
            # Gasta o tempo de um hash real antes de recusar.
            senhas.gastar_custo(senha)
            _falhou(email, linha, ip, user_agent)
            raise ContaErro(_GENERICO, 401)
        if not senhas.confere(linha["senha_hash"], senha):
            _falhou(email, linha, ip, user_agent)
            raise ContaErro(_GENERICO, 401)
        # Sucesso NÃO zera as falhas anteriores. Se zerasse, quem chuta a
        # conta de alguém ganharia 8 chutes novos a cada vez que a dona
        # entra — e a contagem é a evidência de que alguém estava chutando.
        # A janela deslizante solta sozinha.
        return usuarios.de_linha(linha)


def _falhou(email: str, linha, ip, user_agent) -> None:
    """Conta a falha na trava e, se a conta existe, audita — num COMMIT só.

    Sem a senha, nunca. O e-mail tentado fica em `tentativas_login` (cortado);
    a auditoria leva só o alvo. E-mail que não é de ninguém não vira linha de
    auditoria (ver a docstring do módulo): o volume, para conta existente, tem
    o teto da própria trava; para e-mail inventado, não teria teto nenhum.

    A auditoria aninhada vira SAVEPOINT (contas/db.py): se ela falhar, só ela
    se desfaz, e a falha da trava continua gravada.
    """
    with db.write():
        tentativas.registrar_falha(email)
        if linha is not None:
            auditoria.registrar("Acesso", "Tentativa de login inválida",
                                alvo_id=int(linha["id"]), ip=ip, user_agent=user_agent)
    tentativas.purgar_se_preciso()


def conferir_senha_atual(usuario: Usuario, senha: str, *, acao: str = "",
                         ip: str | None = None, user_agent: str | None = None) -> None:
    """Pede a senha de novo antes de uma operação que decide o acesso.

    Ligar/desligar 2FA, gerar códigos novos, trocar a senha, admin desligar o
    2FA de outra pessoa: quem achou uma sessão aberta num computador alheio
    não pode fazer nada disso sem saber a senha. A senha errada conta na MESMA
    trava do login (GC) — senão esta tela viraria um oráculo de força bruta
    sem teto para quem tem uma sessão roubada.

    E deixa linha na auditoria (GC `_confere_senha`): `tentativas_login` some
    em um dia e não aparece em tela nenhuma, então sete senhas erradas para
    desligar o 2FA de alguém, atrás de uma sessão roubada, não deixavam rastro
    que o admin pudesse ver. `acao` completa a frase ("… ao confirmar <acao>").
    """
    if not isinstance(senha, str) or not senha:
        raise ContaErro("Digite sua senha para confirmar.", 400)
    email = usuario.email
    with _na_vez():
        if tentativas.travado(email):
            tentativas.registrar_barrada(email)
            raise _erro_trava(email)
        if len(senha) > SENHA_MAX:
            senhas.gastar_custo("")
            _falhou_confirmacao(usuario, acao, ip, user_agent)
            raise ContaErro("Senha incorreta.", 403)
        linha = usuarios.linha_por_email(email)
        hash_gravado = linha["senha_hash"] if linha is not None else None
        if not senhas.confere(hash_gravado, senha):
            _falhou_confirmacao(usuario, acao, ip, user_agent)
            raise ContaErro("Senha incorreta.", 403)


def conferir_segundo_fator(usuario: Usuario, codigo: str, *, acao: str = "",
                           ip: str | None = None, user_agent: str | None = None,
                           so_aplicativo: bool = False) -> None:
    """Com o 2FA ATIVO, pede também um código do aparelho atual ou um de recuperação
    (decisão do usuário): trocar de aparelho e desligar o 2FA só com a senha deixavam quem
    tem a sessão e a senha da vítima cadastrar o próprio aplicativo e trancar a dona para
    fora. Erro conta na mesma trava do login. Sem 2FA ativo, não pede nada.

    O código do aplicativo usado aqui queima a janela (anti-reuso); o de recuperação é
    gasto, como no login."""
    from . import dois_fatores
    fresco = usuarios.obter(usuario.id) or usuario
    if not fresco.totp_ativo:
        return
    if not isinstance(codigo, str) or not codigo.strip():
        raise ContaErro("Digite o código do aplicativo (ou um código de recuperação) para "
                        "confirmar.", 400)
    email = usuario.email
    with _na_vez():
        if tentativas.travado(email):
            tentativas.registrar_barrada(email)
            raise _erro_trava(email)
        cod = codigo.strip()
        if dois_fatores.confere(usuario.id, cod):
            return
        # `so_aplicativo` (gerar códigos novos): um código de papel vazado não vira 8 novos
        if not so_aplicativo and dois_fatores.usar_codigo(usuario.id, cod):
            return
        texto = "Código incorreto ao confirmar " + (acao or "uma operação da conta")
        with db.write():
            tentativas.registrar_falha(email)
            auditoria.registrar("Acesso", texto, ator=usuario, alvo_id=usuario.id,
                                ip=ip, user_agent=user_agent)
        tentativas.purgar_se_preciso()
        raise ContaErro("Código incorreto. Use o código do aplicativo (código de recuperação não "
                        "vale aqui)." if so_aplicativo else "Código incorreto.", 403)


def _falhou_confirmacao(usuario: Usuario, acao: str, ip, user_agent) -> None:
    """Falha na trava + linha de auditoria, num COMMIT só (como `_falhou`)."""
    texto = "Senha incorreta ao confirmar " + (acao or "uma operação da conta")
    with db.write():
        tentativas.registrar_falha(usuario.email)
        auditoria.registrar("Acesso", texto, ator=usuario, alvo_id=usuario.id,
                            ip=ip, user_agent=user_agent)
    tentativas.purgar_se_preciso()
