"""TOTP — os códigos de seis dígitos do Google Authenticator, Authy, 1Password.

Porta direta de `gc-digital-care backend/totp.py`.

RFC 6238 (TOTP) sobre RFC 4226 (HOTP). São trinta linhas de HMAC-SHA1: não há
dependência nova, e não deve haver — biblioteca de terceiro para isto é
superfície de ataque sem contrapartida.

Por que SHA-1 e não SHA-256: o padrão de fato dos aplicativos autenticadores
é SHA-1 com 6 dígitos e janela de 30 s. Um segredo gerado com SHA-256 é
aceito por alguns aplicativos e recusado em silêncio por outros — a pessoa
cadastra, o código nunca bate, e ninguém descobre por quê. A fraqueza teórica
do SHA-1 não se aplica ao HMAC de um segredo de 160 bits que vale 30 s.

Este módulo não tem estado nem banco: quem guarda o segredo (cifrado) e a
última janela aceita é `contas.dois_fatores`.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

# 20 bytes = 160 bits, o tamanho que a RFC 4226 recomenda e que todo
# aplicativo aceita. Em base32 dá 32 caracteres.
TAMANHO_SEGREDO = 20
DIGITOS = 6
JANELA_S = 30

# Quantas janelas de 30 s para trás e para frente ainda valem.
#
# 1 = ±30 s. Não é indulgência: o relógio do telefone e o do servidor
# raramente batem ao segundo, e um código recusado por 2 s de diferença faz a
# pessoa concluir que o 2FA está quebrado. O custo é multiplicar por 3 o
# espaço de adivinhação — de 1 em 1.000.000 para 3 em 1.000.000 —, e a trava
# por tentativas (teto do desafio + trava por e-mail) cuida do resto.
TOLERANCIA = 1


def gerar_segredo() -> str:
    """Segredo novo, em base32 sem preenchimento — o formato dos aplicativos."""
    return base64.b32encode(secrets.token_bytes(TAMANHO_SEGREDO)).decode().rstrip("=")


def _codigo(segredo: str, contador: int) -> str:
    # base32 exige preenchimento a múltiplo de 8; os aplicativos mostram o
    # segredo sem ele, então aceitamos dos dois jeitos.
    bruto = segredo.strip().replace(" ", "").upper()
    bruto += "=" * (-len(bruto) % 8)
    chave = base64.b32decode(bruto, casefold=True)

    hmac_digest = hmac.new(chave, struct.pack(">Q", contador), hashlib.sha1).digest()
    # Truncamento dinâmico da RFC 4226: os 4 bits finais dizem onde começar.
    deslocamento = hmac_digest[-1] & 0x0F
    trecho = struct.unpack(">I", hmac_digest[deslocamento:deslocamento + 4])[0]
    return str((trecho & 0x7FFFFFFF) % (10 ** DIGITOS)).zfill(DIGITOS)


def _janela(em: float | None) -> int:
    return int((em if em is not None else time.time()) // JANELA_S)


def codigo_atual(segredo: str, em: float | None = None) -> str:
    """O código que o aplicativo mostraria no instante `em` (padrão: agora)."""
    return _codigo(segredo, _janela(em))


def contador_de(segredo: str, codigo: str, em: float | None = None) -> int | None:
    """Qual JANELA esse código é — ou `None` se não é nenhuma das válidas.

    Devolve o contador, e não um `True`, porque quem chama precisa saber
    *qual* janela foi aceita para poder recusá-la da próxima vez. Ver
    `dois_fatores.confere`: sem esse número não há como impedir que o mesmo
    código entre duas vezes dentro dos mesmos 90 s.

    `compare_digest` e não `==`: a comparação ingênua sai no primeiro
    caractere diferente, e a diferença de tempo entre "errou no primeiro
    dígito" e "errou no último" é medível pela rede. Com seis dígitos isso
    reduz a adivinhação de 1.000.000 para 60 tentativas.
    """
    if not segredo or not codigo:
        return None
    # Espaço sai: o Google Authenticator mostra "123 456", e quem copia da
    # tela traz o espaço junto. Qualquer OUTRO caractere invalida — descartar
    # o que não é dígito faria "1234567" e "12x3456" virarem códigos válidos
    # por engano, o que multiplica por muito o espaço de chute.
    limpo = "".join(str(codigo).split())
    # `isascii()` junto com `isdigit()`, e não só o segundo: `isdigit()` é
    # verdadeiro para os dígitos de largura completa ("０８１８０４") e para
    # vários outros alfabetos. Eles passavam daqui e estouravam dentro do
    # `compare_digest`, que recusa string não-ASCII com TypeError — ou seja,
    # seis caracteres colados no campo derrubavam o login com erro 500 em vez
    # de "código inválido".
    if len(limpo) != DIGITOS or not (limpo.isascii() and limpo.isdigit()):
        return None
    agora = _janela(em)
    try:
        for passo in range(-TOLERANCIA, TOLERANCIA + 1):
            if hmac.compare_digest(_codigo(segredo, agora + passo), limpo):
                return agora + passo
    except (binascii.Error, ValueError, TypeError, AttributeError):
        # Segredo que não é base32 válido. Não deveria existir — `gerar_segredo`
        # só produz base32 —, então chegar aqui quer dizer coluna adulterada
        # ou decifragem que devolveu lixo. Recusar é o certo: estourar faria a
        # tela de login responder 500 em vez de "código inválido", e a pessoa
        # nunca saberia que o problema é o cadastro dela.
        return None
    return None


def confere(segredo: str, codigo: str, em: float | None = None) -> bool:
    """O código é válido AGORA? Sem memória de uso anterior.

    Quem precisa de proteção contra reuso chama `contador_de` e compara com
    a última janela aceita — é o que `dois_fatores.confere` faz.
    """
    return contador_de(segredo, codigo, em) is not None


def uri_para_aplicativo(segredo: str, email: str, emissor: str = "Transcritor") -> str:
    """A `otpauth://` que vira o QR Code.

    `emissor` é o nome que aparece DENTRO do aplicativo autenticador, na
    linha de cima do código (vem de `config().emissor_totp`). Trocar este
    valor não mexe em quem já cadastrou: o aplicativo guarda o nome que
    recebeu no momento do cadastro, então quem se cadastrou antes continua
    vendo o antigo até refazer o cadastro. É cosmético, mas explica a
    diferença se alguém perguntar.

    O segredo viaja aqui em claro, de propósito: é assim que o aplicativo o
    recebe. Por isso esta string só pode aparecer UMA vez, na tela de
    cadastro, para a própria pessoa — nunca em log, nunca em auditoria,
    nunca em resposta de listagem.
    """
    rotulo = urllib.parse.quote(f"{emissor}:{email}")
    params = urllib.parse.urlencode({
        "secret": segredo, "issuer": emissor,
        "algorithm": "SHA1", "digits": DIGITOS, "period": JANELA_S,
    })
    return f"otpauth://totp/{rotulo}?{params}"
