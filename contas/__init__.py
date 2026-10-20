"""Contas: login por e-mail e senha, sessão no servidor, 2FA e permissão por módulo.

Porta do MODELO do GC Digital Care (Flask + Postgres) para FastAPI + SQLite. O
contrato completo está em docs/PLANO-login-contas.md; aqui ficam só as
constantes que todos os módulos compartilham, a configuração e o erro de
negócio.

Três regras que valem para o pacote inteiro:

1. **Nada lê `os.environ` no import.** O `.env` é carregado pelo whisper-app e
   pela CLI antes do primeiro uso; um valor lido no import ficaria congelado
   com o ambiente de ANTES desse carregamento (e os testes, que usam
   `monkeypatch.setenv`, não conseguiriam trocá-lo). Por isso `config()` lê o
   ambiente a cada chamada — é barato.
2. **O banco nunca guarda segredo utilizável em claro.** Token de sessão,
   CSRF, desafio, link de senha e código de recuperação vão como sha256; o
   segredo TOTP, que precisa voltar em claro, vai cifrado (`contas.cripto`).
3. **Mensagem de erro é texto de tela.** `ContaErro.mensagem` sai em
   português, pronta para mostrar — as rotas só a embrulham em JSON.

Mesma regra dos pacotes `carousel` e `videos`: não importa o whisper-app.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

COOKIE_SESSAO = "wt_sessao"      # HttpOnly
COOKIE_CSRF = "wt_csrf"          # legível pelo JS (ele copia no cabeçalho)
CSRF_HEADER = "X-WT-CSRF"
# Cookie do auth.py antigo (senha compartilhada). Só é apagado: o token que ele
# carrega deixou de valer no dia em que as contas entraram.
COOKIE_LEGADO = "wt_session"

PAPEL_ADMIN = "admin"
PAPEL_PUBLICO = "public"

# Tamanho da senha (GC security.SENHA_MIN/SENHA_MAX). O MÁXIMO é a metade que
# costuma faltar: sem ele, a tela de "definir senha" grava o que mandarem —
# inclusive megabytes — e todo login depois disso paga o scrypt daquilo de novo.
# 256 está muito acima de qualquer frase-senha e muito abaixo do ponto em que o
# custo do hash importa.
SENHA_MIN = 10
SENHA_MAX = 256
EMAIL_MAX = 254                  # teto do RFC 5321
NOME_MAX = 120


@dataclass(frozen=True)
class Config:
    sessao_dias: int = 30               # WHISPER_SESSAO_DIAS
    login_max_tentativas: int = 8       # WHISPER_LOGIN_MAX_TENTATIVAS
    trava_minutos: int = 15             # WHISPER_LOGIN_TRAVA_MIN
    reset_minutos: int = 30             # WHISPER_RESET_MIN
    convite_horas: int = 72             # WHISPER_CONVITE_HORAS
    desafio_minutos: int = 5            # WHISPER_2FA_DESAFIO_MIN
    desafio_tentativas: int = 5         # WHISPER_2FA_DESAFIO_TENTATIVAS
    dois_fatores_admin: bool = True     # WHISPER_2FA_ADMIN ("0"/"false"/"nao" desliga)
    resend_api_key: str = ""            # RESEND_API_KEY
    email_from: str = ""                # EMAIL_FROM  ("Nome <endereco>" ou "endereco")
    email_reply_to: str = ""            # EMAIL_REPLY_TO
    public_url: str = ""                # PUBLIC_URL (sem barra final)
    resend_timeout_s: float = 10.0      # RESEND_TIMEOUT_S
    emissor_totp: str = "Transcritor"   # WHISPER_TOTP_EMISSOR


_PADRAO = Config()

# Valores que DESLIGAM uma chave booleana. Lista fechada do lado do "desliga"
# de propósito: o 2FA de admin é proteção, então um valor estranho
# ("talvez", "1 ", vazio) mantém ligado em vez de abrir a porta.
_FALSOS = frozenset({"0", "false", "nao", "não", "no", "off", "n", "f"})


def _int(nome: str, padrao: int) -> int:
    bruto = os.environ.get(nome, "").strip()
    if not bruto:
        return padrao
    try:
        valor = int(bruto)
    except ValueError:
        return padrao
    # Zero ou negativo não faz sentido em nenhum destes (sessão de 0 dias,
    # trava com 0 tentativas trancaria todo mundo): volta ao padrão.
    return valor if valor > 0 else padrao


def _float(nome: str, padrao: float) -> float:
    bruto = os.environ.get(nome, "").strip()
    if not bruto:
        return padrao
    try:
        valor = float(bruto)
    except ValueError:
        return padrao
    return valor if valor > 0 and valor == valor and valor != float("inf") else padrao


def _bool(nome: str, padrao: bool) -> bool:
    bruto = os.environ.get(nome)
    if bruto is None or not bruto.strip():
        return padrao
    return bruto.strip().lower() not in _FALSOS


def _texto(nome: str, padrao: str = "") -> str:
    return (os.environ.get(nome) or "").strip() or padrao


def config() -> Config:
    """A configuração do pacote, lida do ambiente AGORA.

    Valor inválido volta ao padrão em silêncio — um erro de digitação no .env
    não pode derrubar o login. `public_url` sai sem barra final, porque todo
    link é montado como f"{public_url}/caminho".
    """
    return Config(
        sessao_dias=_int("WHISPER_SESSAO_DIAS", _PADRAO.sessao_dias),
        login_max_tentativas=_int("WHISPER_LOGIN_MAX_TENTATIVAS", _PADRAO.login_max_tentativas),
        trava_minutos=_int("WHISPER_LOGIN_TRAVA_MIN", _PADRAO.trava_minutos),
        reset_minutos=_int("WHISPER_RESET_MIN", _PADRAO.reset_minutos),
        convite_horas=_int("WHISPER_CONVITE_HORAS", _PADRAO.convite_horas),
        desafio_minutos=_int("WHISPER_2FA_DESAFIO_MIN", _PADRAO.desafio_minutos),
        desafio_tentativas=_int("WHISPER_2FA_DESAFIO_TENTATIVAS", _PADRAO.desafio_tentativas),
        dois_fatores_admin=_bool("WHISPER_2FA_ADMIN", _PADRAO.dois_fatores_admin),
        resend_api_key=_texto("RESEND_API_KEY"),
        email_from=_texto("EMAIL_FROM"),
        email_reply_to=_texto("EMAIL_REPLY_TO"),
        public_url=_texto("PUBLIC_URL").rstrip("/"),
        resend_timeout_s=_float("RESEND_TIMEOUT_S", _PADRAO.resend_timeout_s),
        emissor_totp=_texto("WHISPER_TOTP_EMISSOR", _PADRAO.emissor_totp),
    )


# ── Hosts aceitos no cabeçalho Host ─────────────────────────────────────────
# A regra mora aqui (e não só no whisper-app) para a CLI poder conferir o
# PUBLIC_URL com a MESMA regra do porteiro: um link de convite ou de recuperação
# cujo host o porteiro recusa (421) é um e-mail que saiu e não abre.
HOSTS_PERMITIDOS = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
SUFIXOS_PERMITIDOS = (".ts.net",)


def _nome_do_host(host_header: str) -> str:
    host = (host_header or "").strip().lower()
    if host.startswith("["):                      # [::1]:7860
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def host_permitido(host_header: str) -> bool:
    """O host deste cabeçalho Host passa no porteiro? (loopback, *.ts.net ou
    WHISPER_ALLOWED_HOSTS). Cabeçalho vazio passa: não é o cenário de DNS
    rebinding — o navegador sempre manda Host, e no ataque ele é o domínio do
    atacante."""
    if not (host_header or "").strip():
        return True
    nome = _nome_do_host(host_header)
    if not nome:
        return False
    extras = {h.strip().lower() for h in os.environ.get("WHISPER_ALLOWED_HOSTS", "").split(",")
              if h.strip()}
    return (nome in HOSTS_PERMITIDOS or nome in extras
            or any(nome.endswith(suf) for suf in SUFIXOS_PERMITIDOS))


# Onde o servidor escuta (whisper-app.py: uvicorn.run(host="127.0.0.1", port=7860)).
PORTA_DO_APP = 7860
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


def aviso_public_url() -> "str | None":
    """Frase de aviso quando os links do PUBLIC_URL não vão abrir, senão None.

    Dois casos:

    * o host não passa no porteiro (domínio próprio sem WHISPER_ALLOWED_HOSTS):
      o e-mail saía, o `email-teste` passava, e o link do convite abria em 421
      "Host não permitido." — o admin só descobria quando o convidado reclamava;
    * o endereço é http (ou a porta do app) fora de 127.0.0.1 — por exemplo o IP
      da rede local. O servidor só escuta em 127.0.0.1, então nada atende nesse
      IP; e, mesmo atrás de um proxy http, fora de 127.0.0.1 o cookie de sessão
      sai Secure e o login não fica de pé. Aqui WHISPER_ALLOWED_HOSTS não
      resolve, e o aviso não manda pôr (mandava, e sumia sem o link abrir)."""
    from urllib.parse import urlsplit
    url = config().public_url
    if not url:
        return None
    try:
        partes = urlsplit(url)
        host = partes.netloc.rsplit("@", 1)[-1]
        porta = partes.port
        esquema = (partes.scheme or "").lower()
    except ValueError:
        host, porta, esquema = "", None, ""
    nome_host = _nome_do_host(host) if host else ""
    if nome_host and nome_host not in _LOOPBACK and (esquema == "http" or porta == PORTA_DO_APP):
        return (f"PUBLIC_URL ({url}) não abre fora deste computador: o servidor só escuta em "
                f"127.0.0.1:{PORTA_DO_APP}, e fora de 127.0.0.1 o cookie de sessão exige "
                f"HTTPS. Use o endereço https do Tailscale (https://<máquina>.<tailnet>.ts.net) "
                f"ou de um proxy reverso com HTTPS que encaminhe para 127.0.0.1:{PORTA_DO_APP}, "
                f"e reinicie o app.")
    if host and host_permitido(host):
        return None
    nome = _nome_do_host(host) or url
    return (f"PUBLIC_URL ({url}) aponta para um host que o servidor recusa (421 \"Host não "
            f"permitido.\"): os links de convite e de recuperação não vão abrir. Ponha "
            f"WHISPER_ALLOWED_HOSTS={nome} no .env e reinicie o app.")


class ContaErro(Exception):
    """Erro de negócio com frase pronta para a tela.

    `status` é o código HTTP que a rota devolve; `extra` entra no corpo JSON ao
    lado do `detail` (ex.: `retry_after` no 429, `precisa_2fa` no 409). As
    rotas convertem em JSONResponse({"detail": mensagem, **extra}, status).
    """

    def __init__(self, mensagem: str, status: int = 400, **extra):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status = int(status)
        self.extra = dict(extra)

    def __repr__(self) -> str:  # facilita ler falha de teste
        return f"ContaErro({self.status}, {self.mensagem!r}, {self.extra!r})"
