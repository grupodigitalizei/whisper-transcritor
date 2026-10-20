"""Envio de e-mail do sistema pela API do Resend (porta de gc backend/email_resend.py).

Quem usa: o convite (`contas.convites.enviar`), a recuperação de senha
(`contas.convites.enviar_recuperacao`, disparada por `POST /api/auth/esqueci`) e a
CLI (`link-recuperacao --enviar`, `convite --enviar`, `email-teste`).

## As regras que organizam o arquivo

1. **E-mail é efeito colateral e NUNCA derruba o fluxo que o disparou.**
   `enviar` não levanta exceção: devolve um `Resultado` com `ok` e, quando falha,
   um `motivo` em português que uma pessoa consegue ler (na tela de Usuários ou na
   auditoria).

2. **Nada que seja passe de conta vai para log.** O corpo do e-mail de recuperação
   e de convite carrega o link com o token — é um passe para a conta. Por isso o
   log daqui nunca tem corpo, assunto, link nem a chave da API. O destino sai
   MASCARADO (`j***@dominio`); o id da mensagem pode sair (não abre nada).

3. **Repetir é seguro.** Todo envio leva `Idempotency-Key` (doc do Resend: até 256
   caracteres, vale 24 h). A MESMA chave vai na nova tentativa: se o primeiro pedido
   chegou ao Resend mas a resposta se perdeu, o Resend devolve o mesmo envio em vez
   de mandar o e-mail duas vezes. Só por isso repetir depois de um timeout é
   aceitável num e-mail de uso único.

4. **Sem configuração, não chama a rede.** `configurado()` exige chave, remetente
   e `PUBLIC_URL` http(s) — sem a URL pública o link do e-mail sairia relativo, e
   um link relativo dentro de um e-mail não abre nada.

A configuração vem de `contas.config()` lida A CADA chamada (os testes trocam as
variáveis com `monkeypatch.setenv`; o `.env` é carregado depois do import).
"""
from __future__ import annotations

import logging
import re
import ssl
import time
import uuid
from dataclasses import dataclass

import requests
from urllib3.exceptions import NewConnectionError

import contas

log = logging.getLogger("contas.email")

URL = "https://api.resend.com/emails"

# A doc do Resend exige um User-Agent: sem ele a requisição é recusada com 403.
USER_AGENT = "transcritor/1.0"

# Pausa entre a primeira tentativa e a nova. Os testes trocam `_pausa` por um no-op.
PAUSA_ENTRE_TENTATIVAS_S = 1.0

NAO_CONFIGURADO = "E-mail não configurado neste servidor."


@dataclass(frozen=True)
class Resultado:
    ok: bool
    id: str | None = None
    motivo: str | None = None
    # ok=False, mas o Resend pode ter aceitado o pedido: timeout de leitura (o
    # pedido chegou, a resposta não) ou 409 de pedido igual em andamento (a
    # tentativa anterior, com a mesma Idempotency-Key, ainda está sendo
    # processada). Quem cria link não pode descartá-lo: o e-mail com ele pode
    # estar na caixa da pessoa.
    incerto: bool = False


def _pausa(segundos: float) -> None:
    """Existe para os testes trocarem por um no-op, sem mexer em `time`."""
    time.sleep(segundos)


def configurado() -> bool:
    """Chave E remetente E `PUBLIC_URL` presentes (e a URL é http/https)."""
    cfg = contas.config()
    return bool(cfg.resend_api_key
                and cfg.email_from
                and re.match(r"^https?://\S+$", cfg.public_url or ""))


def nome_remetente_seguro(nome: str) -> str:
    """O nome de exibição do remetente, sem o que quebra o cabeçalho `From`.

    Aspas, `<>`, vírgula e ponto e vírgula mudam o significado do cabeçalho, e CR/LF
    abririam injeção de cabeçalho. Máximo de 78 caracteres (limite de linha da RFC 5322).
    """
    return re.sub(r'["<>,;\r\n]', "", nome or "").strip()[:78]


def remetente() -> str:
    """`EMAIL_FROM` com o nome de exibição sanitizado.

    Aceita `Nome <endereco>` ou só `endereco`. O endereço não é mexido: se estiver
    errado, quem avisa é o Resend (e o motivo aparece na tela), não um conserto
    silencioso daqui.
    """
    cru = (contas.config().email_from or "").replace("\r", "").replace("\n", "").strip()
    m = re.match(r"^(.*)<([^<>]+)>\s*$", cru)
    if not m:
        return cru
    nome = nome_remetente_seguro(m.group(1))
    endereco = m.group(2).strip()
    return f"{nome} <{endereco}>" if nome else endereco


def mascarar(email: str) -> str:
    """`joao@dominio.org` → `j***@dominio.org`. Para log, nunca o endereço inteiro."""
    local, _, dominio = str(email or "").partition("@")
    if not dominio:
        return "***"
    return f"{local[:1]}***@{dominio}"


def _erro_do_corpo(resp) -> tuple[str | None, str | None]:
    """`(name, message)` do corpo de erro do Resend, ou `(None, None)`.

    O formato esperado é `{"statusCode", "message", "name"}`. Lê com cautela: um 502
    de proxy devolve HTML, não JSON.
    """
    try:
        corpo = resp.json()
    except Exception:                                            # noqa: BLE001
        return None, None
    if not isinstance(corpo, dict):
        return None, None
    nome, msg = corpo.get("name"), corpo.get("message")
    return (nome if isinstance(nome, str) else None,
            msg if isinstance(msg, str) else None)


def _motivo_http(status: int, nome: str | None, msg: str | None) -> str:
    """A frase, em português, para um status que não foi 2xx.

    Usa só o `name` (um código) e, para o domínio não verificado, procura um trecho
    da mensagem — que NÃO é copiada para a frase: ela pode citar o destinatário, e a
    frase vai para a auditoria, que é somente-inserção.
    """
    trecho = (msg or "").lower()
    if status == 429:
        if nome == "daily_quota_exceeded":
            return "A cota diária de envios do Resend acabou."
        if nome == "monthly_quota_exceeded":
            return "A cota mensal de envios do Resend acabou."
        return "O Resend limitou o ritmo de envios (muitos pedidos seguidos)."
    if status >= 500:
        return "O Resend está fora do ar neste momento."
    # A chave inválida não tem status nem nome únicos: a doc de erros do Resend
    # (out/2026) dá `validation_error` 400 com a mensagem "API key is invalid"
    # para ela, e versões anteriores da doc/SDK usam `invalid_api_key` (400,
    # 401 ou 403). A mensagem só é PROCURADA, nunca copiada (ver acima).
    if (status == 401
            or nome in ("missing_api_key", "invalid_api_key", "restricted_api_key",
                        "suspended_api_key", "invalid_permission")
            or (status in (400, 403) and "api key" in trecho
                and ("invalid" in trecho or "not active" in trecho))):
        return "O Resend recusou a chave de envio (inválida, sem permissão ou suspensa)."
    if status == 403 and "not verified" in trecho:
        return "O Resend recusou: o domínio do remetente não está verificado."
    if status == 403 and "testing emails" in trecho:
        return ("O Resend só aceita e-mail de teste para o dono da conta enquanto o "
                "domínio não estiver verificado.")
    if status == 403 and not nome:
        return "O Resend recusou o pedido (403)."
    if status == 409:
        return "O Resend já tinha um pedido igual em andamento; o e-mail pode ter saído."
    detalhe = f" ({nome})" if nome else ""
    return f"O Resend recusou o pedido, HTTP {status}{detalhe}."


def _nao_conectou(exc: Exception) -> bool:
    """O `ConnectionError` é de antes de abrir a conexão (DNS, recusada)?

    Só aí dá para afirmar que o pedido NÃO saiu daqui. O resto — "Connection
    aborted" / RemoteDisconnected, reset no meio — acontece com o corpo já
    enviado, e o e-mail pode ter saído: descartar o link nesse caso mandava à
    pessoa um link que responde "inválido ou expirado".
    """
    causa = exc.args[0] if getattr(exc, "args", None) else None
    for alvo in (causa, getattr(causa, "reason", None)):
        if isinstance(alvo, NewConnectionError):
            return True
    return False


# Funções do urllib3/ssl em que o TLS falha ANTES de o pedido sair: o
# handshake (certificado, versão, proxy que intercepta) roda dentro de
# `_validate_conn` → `connect` → `do_handshake`.
_FASE_DE_CONEXAO = frozenset({"do_handshake", "_validate_conn", "_new_conn",
                              "_connect_tls_proxy", "ssl_wrap_socket"})


def _ssl_depois_de_enviar(exc: Exception) -> bool:
    """O `SSLError` aconteceu DEPOIS de o pedido sair (ao ler a resposta)?

    O requests levanta o mesmo `SSLError` para as duas fases: o urllib3
    embrulha em SSLError tanto a falha do handshake quanto um registro TLS
    corrompido em `getresponse`, com o corpo já entregue. Só o traceback do
    `ssl.SSLError` original diz onde foi. Handshake ou certificado → o pedido
    não saiu (False). Erro de TLS fora do handshake → pode ter saído (True).
    Sem como saber (exceção sem a cadeia do urllib3) → False, como antes.
    """
    vistos: set = set()
    fila = [exc]
    achou_tls_fora_da_conexao = False
    while fila:
        e = fila.pop()
        if e is None or id(e) in vistos or not isinstance(e, BaseException):
            continue
        vistos.add(id(e))
        if isinstance(e, ssl.SSLCertVerificationError):
            return False
        if isinstance(e, ssl.SSLError) and e.__traceback__ is not None:
            nomes = set()
            tb = e.__traceback__
            while tb is not None:
                nomes.add(tb.tb_frame.f_code.co_name)
                tb = tb.tb_next
            if nomes & _FASE_DE_CONEXAO:
                return False
            achou_tls_fora_da_conexao = True
        fila.extend([getattr(e, "reason", None), e.__cause__, e.__context__])
        fila.extend(a for a in getattr(e, "args", ()) if isinstance(a, BaseException))
    return achou_tls_fora_da_conexao


def _vale_repetir(status: int, nome: str | None) -> bool:
    """5xx e 429 por ritmo repetem; cota esgotada (diária/mensal) não: repetir um
    segundo depois só gasta tempo. 4xx não repete: o mesmo pedido volta igual."""
    if status == 429:
        return nome not in ("daily_quota_exceeded", "monthly_quota_exceeded")
    return status >= 500


def enviar(para: str, assunto: str, html: str, texto: str, *,
           chave_idempotencia: str | None = None, tags: list | None = None) -> Resultado:
    """Manda um e-mail pelo Resend. NUNCA levanta exceção.

    No máximo DUAS tentativas, as duas com a mesma `Idempotency-Key`: a segunda só
    acontece em erro de conexão, timeout, 429 por ritmo ou 5xx. 4xx não repete.
    """
    try:
        if not configurado():
            log.info("e-mail não enviado (servidor sem Resend configurado) para %s",
                     mascarar(para))
            return Resultado(False, motivo=NAO_CONFIGURADO)

        cfg = contas.config()
        chave = (chave_idempotencia or uuid.uuid4().hex)[:256]
        corpo = {"from": remetente(), "to": [para], "subject": assunto,
                 "html": html, "text": texto}
        if cfg.email_reply_to:
            corpo["reply_to"] = cfg.email_reply_to
        if tags:
            corpo["tags"] = tags
        cabecalhos = {
            "Authorization": f"Bearer {cfg.resend_api_key}",
            "Content-Type": "application/json",
            "Idempotency-Key": chave,
            "User-Agent": USER_AGENT,
        }
        timeout = cfg.resend_timeout_s
    except Exception as exc:                                     # noqa: BLE001
        # Só o NOME da exceção: a mensagem poderia citar a chave ou o corpo.
        log.error("e-mail: falha ao montar o pedido (%s)", type(exc).__name__)
        return Resultado(False, motivo="Erro interno ao montar o e-mail.")

    motivo = "Não foi possível enviar o e-mail."
    incerto = False
    for tentativa in (1, 2):
        repetir = False
        try:
            resp = requests.post(URL, json=corpo, headers=cabecalhos, timeout=timeout)
        except requests.ConnectTimeout:
            # Não chegou a conectar: o pedido não saiu daqui.
            motivo, repetir = "Não foi possível conectar ao Resend.", True
            log.warning("e-mail: timeout ao conectar (tentativa %d) para %s",
                        tentativa, mascarar(para))
        except requests.Timeout:
            # Conectou e mandou; a resposta é que não veio. Pode ter saído.
            motivo, repetir, incerto = "O Resend não respondeu a tempo.", True, True
            log.warning("e-mail: timeout (tentativa %d) para %s", tentativa, mascarar(para))
        except requests.exceptions.SSLError as exc:
            if _ssl_depois_de_enviar(exc):
                # TLS quebrou ao LER a resposta (registro corrompido, MAC
                # inválido): o corpo já tinha sido entregue, e o Resend pode
                # ter processado. Pode ter saído — descartar o link aqui
                # mandava um e-mail com link morto.
                motivo, repetir, incerto = ("A conexão com o Resend caiu no meio do envio.",
                                            True, True)
                log.warning("e-mail: TLS caiu depois do envio (tentativa %d) para %s",
                            tentativa, mascarar(para))
            else:
                # TLS recusado no handshake (certificado, proxy que intercepta
                # TLS): o pedido HTTP nem começou a sair. SSLError é subclasse
                # de ConnectionError, e o ramo de baixo o tomava por "caiu no
                # meio do envio" — o link ficava valendo e o convite aparecia
                # como enviado sem ninguém ter recebido nada.
                motivo, repetir = "Não foi possível abrir uma conexão segura com o Resend.", True
                log.warning("e-mail: falha de TLS (tentativa %d) para %s",
                            tentativa, mascarar(para))
        except requests.exceptions.ProxyError:
            # Proxy que não abriu o túnel: o pedido nem começou a sair.
            motivo, repetir = "Não foi possível abrir uma conexão segura com o Resend.", True
            log.warning("e-mail: falha de proxy (tentativa %d) para %s",
                        tentativa, mascarar(para))
        except requests.ConnectionError as exc:
            if _nao_conectou(exc):
                motivo, repetir = "Não foi possível conectar ao Resend.", True
                log.warning("e-mail: erro de conexão (tentativa %d) para %s",
                            tentativa, mascarar(para))
            else:
                # Conexão aberta e caída depois (RemoteDisconnected, reset): o
                # corpo pode ter chegado e o Resend, processado. Pode ter saído.
                motivo, repetir, incerto = ("A conexão com o Resend caiu no meio do envio.",
                                            True, True)
                log.warning("e-mail: conexão caiu no envio (tentativa %d) para %s",
                            tentativa, mascarar(para))
        except requests.RequestException:
            # ChunkedEncodingError, ContentDecodingError e afins: o status JÁ
            # chegou e a resposta quebrou no meio — quase certo que saiu. Repetir
            # com a mesma Idempotency-Key é seguro (o Resend devolve o original).
            motivo, repetir, incerto = "A resposta do Resend chegou quebrada.", True, True
            log.warning("e-mail: resposta quebrada (tentativa %d) para %s",
                        tentativa, mascarar(para))
        except Exception as exc:                                 # noqa: BLE001
            # Qualquer outra coisa (inclusive um dublê de teste que explode): sem nova
            # tentativa e sem o texto da exceção, que pode citar o corpo (com o link).
            log.error("e-mail: falha inesperada (%s) para %s",
                      type(exc).__name__, mascarar(para))
            return Resultado(False, motivo="Erro inesperado ao enviar o e-mail.")
        else:
            try:
                status = int(getattr(resp, "status_code", 0) or 0)
            except (TypeError, ValueError):
                status = 0
            if 200 <= status < 300:
                try:
                    id_ = resp.json().get("id")
                except Exception:                                # noqa: BLE001
                    id_ = None
                id_ = id_ if isinstance(id_, str) else None
                log.info("e-mail enviado para %s (id %s)", mascarar(para), id_)
                return Resultado(True, id=id_)
            nome, msg = _erro_do_corpo(resp)
            motivo = _motivo_http(status, nome, msg)
            repetir = _vale_repetir(status, nome)
            if status == 409 and nome in (None, "concurrent_idempotent_requests"):
                incerto = True
            elif 400 <= status < 500 and status not in (409, 429):
                # Recusa definitiva (chave inválida, domínio não verificado,
                # corpo inválido). Vale também DEPOIS de um timeout: a 2ª
                # tentativa leva o mesmo corpo e a mesma Idempotency-Key, então,
                # se a 1ª tivesse saído, o Resend devolveria o mesmo 200 dela.
                # Recusou: nada saiu, e o "pode ter saído" da 1ª deixa de valer
                # (senão o convite ficava "Enviado" e o link vivo sem envio).
                incerto = False
            log.warning("e-mail: Resend respondeu %s%s (tentativa %d) para %s",
                        status, f" {nome}" if nome else "", tentativa, mascarar(para))
        if not repetir or tentativa == 2:
            break
        try:
            _pausa(PAUSA_ENTRE_TENTATIVAS_S)
        except Exception:                                        # noqa: BLE001
            pass

    if incerto and "pode ter saído" not in motivo:
        motivo = f"{motivo} O e-mail pode ter saído."
    return Resultado(False, motivo=motivo, incerto=incerto)
