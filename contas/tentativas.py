"""Trava de login por e-mail, em janela deslizante (modelo do GC).

Depois de `login_max_tentativas` falhas dentro de `trava_minutos`, o e-mail
fica trancado — **inclusive para a senha certa**. É o que torna a trava uma
trava: se a senha certa passasse, quem está chutando saberia que acertou pelo
simples fato de ter entrado. O custo conhecido (quem sabe o e-mail de alguém
consegue trancá-lo por 15 min) está registrado no plano; o resgate é o link de
recuperação pela CLI.

Por que por e-mail e não por IP: atrás do Tailscale Funnel todo pedido chega
como 127.0.0.1, então "por IP" seria uma trava global — um chute qualquer
trancaria a equipe inteira.

A contagem mora no banco (e não em memória) pelo mesmo motivo do GC: o
servidor pode reiniciar sem zerar a trava.

Duas lições do GC aplicadas aqui:

* **a tentativa que a trava barrou NÃO conta** (`conta = 0`). Quando contava,
  cada clique de quem já estava trancado empurrava a soltura para a frente: a
  tela dizia "aguarde 15 minutos", a pessoa tentava aos 10 e o relógio
  recomeçava. Com a barrada fora da conta, o número que a mensagem promete é
  o número que acontece.
* **o e-mail entra cortado em 120 caracteres.** A rota de login é anônima; sem
  o corte, um e-mail de 300 KB por requisição enche o disco do banco.
"""
from __future__ import annotations

import math
import threading

from . import config, db

EMAIL_NO_REGISTRO = 120
_PURGA_S = 86400
# De quanto em quanto tempo uma FALHA também dispara a poda (ver
# `purgar_se_preciso`). Dez minutos: a poda varre a tabela, e não há por que
# fazer isso a cada senha errada.
_PURGA_INTERVALO_S = 600
_purga_trava = threading.Lock()
_purga_ultima: "dict[str, float]" = {}


def chave_email(email: str) -> str:
    """O e-mail como ele é gravado e contado: normalizado e cortado."""
    email = str(email or "").strip().lower()
    if len(email) > EMAIL_NO_REGISTRO:
        email = email[:EMAIL_NO_REGISTRO] + f"… (+{len(email) - EMAIL_NO_REGISTRO} caracteres)"
    return email


def _registrar(email: str, conta: int) -> None:
    with db.write() as c:
        c.execute("INSERT INTO tentativas_login (email, em, conta) VALUES (?, ?, ?)",
                  (chave_email(email), db.agora(), conta))


def registrar_falha(email: str) -> None:
    """Senha (ou código do 2º passo) errada: conta para a trava."""
    _registrar(email, 1)


def registrar_barrada(email: str) -> None:
    """Tentativa que a trava recusou antes de conferir qualquer coisa: registra, não conta."""
    _registrar(email, 0)


def _janela_s() -> int:
    return config().trava_minutos * 60


def travado(email: str) -> bool:
    cfg = config()
    with db.read() as c:
        n = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ? AND conta = 1 AND em > ?",
                      (chave_email(email), db.agora() - cfg.trava_minutos * 60)).fetchone()[0]
    return int(n) >= cfg.login_max_tentativas


def _solta_em(email: str) -> float | None:
    """Quando a trava solta (epoch), ou None se não está trancado.

    A janela é DESLIZANTE: a trava vale enquanto houver N falhas dentro dela, e
    solta quando a N-ésima falha MAIS NOVA sai da janela — não quando a mais
    antiga sai, que é o chute intuitivo e daria um número maior que o real
    (GC espera_restante). Daí o OFFSET N-1 sobre a ordem decrescente: sem
    falhas suficientes não volta linha nenhuma, e não há trava.
    """
    cfg = config()
    janela = cfg.trava_minutos * 60
    agora = db.agora()
    with db.read() as c:
        linha = c.execute(
            "SELECT em FROM tentativas_login WHERE email = ? AND conta = 1 AND em > ?"
            " ORDER BY em DESC LIMIT 1 OFFSET ?",
            (chave_email(email), agora - janela, max(cfg.login_max_tentativas - 1, 0))).fetchone()
    if linha is None:
        return None
    solta = linha["em"] + janela
    return solta if solta > agora else None


def segundos_restantes(email: str) -> int:
    """Para o cabeçalho Retry-After. 0 = livre; trancado → pelo menos 1."""
    solta = _solta_em(email)
    if solta is None:
        return 0
    return max(1, math.ceil(solta - db.agora()))


def minutos_restantes(email: str) -> int:
    """Minutos até soltar. Arredonda para cima, com piso de 1: dizer "aguarde
    0 minutos" para quem acabou de ser recusado é pior do que não dizer nada."""
    solta = _solta_em(email)
    if solta is None:
        return 0
    return max(1, math.ceil((solta - db.agora()) / 60))


def frase_espera(email: str) -> str:
    """"Aguarde N minutos: …" — ou vazio, se o e-mail não está trancado."""
    minutos = minutos_restantes(email)
    if not minutos:
        return ""
    return (f"Aguarde {minutos} minuto{'s' if minutos > 1 else ''}: "
            "a senha desta conta também está bloqueada nesse período.")


def purgar() -> int:
    """Apaga tentativas com mais de 1 dia (nunca menos que a janela da trava,
    para a poda não destrancar ninguém antes da hora)."""
    corte = db.agora() - max(_PURGA_S, _janela_s())
    with db.write() as c:
        return c.execute("DELETE FROM tentativas_login WHERE em < ?", (corte,)).rowcount


def purgar_se_preciso() -> int:
    """`purgar()`, no máximo uma vez a cada `_PURGA_INTERVALO_S`. Nunca levanta.

    Antes a poda só rodava num login BEM-SUCEDIDO. Sob uma enxurrada de
    logins com e-mails inventados — justamente quando a tabela cresce —, o
    login de verdade é o que menos acontece, e a tabela crescia sem poda.
    Chamado depois de cada falha, fora da transação dela.

    O relógio é o do pacote (`db.agora`) e a marca é por arquivo de banco: o
    mesmo motivo do `_esqueci_pode` das rotas (cada teste usa um banco).
    """
    agora = db.agora()
    caminho = db.db_path()
    with _purga_trava:
        ultima = _purga_ultima.get(caminho)
        if ultima is not None and agora - ultima < _PURGA_INTERVALO_S:
            return 0
        _purga_ultima.clear()          # um banco só em produção; não acumula caminhos
        _purga_ultima[caminho] = agora
    try:
        return purgar()
    except Exception:                  # noqa: BLE001 — poda oportunista não derruba o login
        return 0
