"""contas.totp — RFC 6238 (TOTP) sobre RFC 4226 (HOTP), SHA-1, 6 dígitos, 30 s.

Os vetores são os do Apêndice B da RFC 6238 (segredo ASCII
"12345678901234567890", SHA-1). A RFC dá 8 dígitos; com 6 dígitos o código é
o resto por 10^6, ou seja, os 6 últimos.
"""
import base64
import os
import sys
from urllib.parse import parse_qs, unquote, urlparse

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import totp  # noqa: E402

SEGREDO_RFC = base64.b32encode(b"12345678901234567890").decode()      # GEZDGNBVGY3TQOJQ...

VETORES_RFC = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]


def test_constantes():
    assert (totp.TAMANHO_SEGREDO, totp.DIGITOS, totp.JANELA_S, totp.TOLERANCIA) == (20, 6, 30, 1)


@pytest.mark.parametrize("em, esperado8", VETORES_RFC)
def test_vetores_da_rfc_6238(em, esperado8):
    assert totp.codigo_atual(SEGREDO_RFC, em) == esperado8[-6:]
    assert totp.confere(SEGREDO_RFC, esperado8[-6:], em) is True
    assert totp.contador_de(SEGREDO_RFC, esperado8[-6:], em) == int(em // 30)


def test_segredo_sem_preenchimento_e_minusculo_tambem_vale():
    # Os aplicativos mostram o segredo sem "=" e às vezes em minúsculas.
    sem = SEGREDO_RFC.rstrip("=").lower()
    assert totp.codigo_atual(sem, 59) == "287082"


def test_tolerancia_de_uma_janela_para_cada_lado():
    em = 1111111111
    atras = totp.codigo_atual(SEGREDO_RFC, em - 30)
    frente = totp.codigo_atual(SEGREDO_RFC, em + 30)
    longe = totp.codigo_atual(SEGREDO_RFC, em - 60)
    base = int(em // 30)
    assert totp.contador_de(SEGREDO_RFC, atras, em) == base - 1
    assert totp.contador_de(SEGREDO_RFC, frente, em) == base + 1
    assert totp.contador_de(SEGREDO_RFC, longe, em) is None
    assert totp.confere(SEGREDO_RFC, totp.codigo_atual(SEGREDO_RFC, em + 60), em) is False


def test_espaco_no_meio_e_aceito():
    # O Google Authenticator mostra "081 804" e quem copia traz o espaço.
    assert totp.confere(SEGREDO_RFC, "081 804", 1111111109) is True
    assert totp.confere(SEGREDO_RFC, " 081804 ", 1111111109) is True


@pytest.mark.parametrize("codigo", [
    "08180a",          # letra
    "081-804",         # outro separador: descartar o que não é dígito ampliaria o chute
    "0818045",         # 7 dígitos
    "08180",           # 5
    "０８１８０４",      # dígitos de largura completa: isdigit() é True, mas não é ASCII
    "٠٨١٨٠٤",          # dígitos arábicos
    "",
    None,
])
def test_codigo_invalido_e_recusado_sem_excecao(codigo):
    assert totp.contador_de(SEGREDO_RFC, codigo, 1111111109) is None
    assert totp.confere(SEGREDO_RFC, codigo, 1111111109) is False


@pytest.mark.parametrize("segredo", ["", None, "!!!!não-é-base32!!!!", "1"])
def test_segredo_invalido_da_none_sem_excecao(segredo):
    assert totp.contador_de(segredo, "123456", 59) is None
    assert totp.confere(segredo, "123456", 59) is False


def test_gerar_segredo():
    a, b = totp.gerar_segredo(), totp.gerar_segredo()
    assert a != b
    bruto = base64.b32decode(a + "=" * (-len(a) % 8))
    assert len(bruto) == 20
    assert "=" not in a and a == a.upper()
    # um segredo gerado funciona com o próprio módulo
    assert totp.confere(a, totp.codigo_atual(a))


def test_uri_para_aplicativo_com_emissor_padrao():
    s = totp.gerar_segredo()
    uri = totp.uri_para_aplicativo(s, "ana@teste.local")
    p = urlparse(uri)
    assert p.scheme == "otpauth" and p.netloc == "totp"
    assert unquote(p.path) == "/Transcritor:ana@teste.local"
    q = {k: v[0] for k, v in parse_qs(p.query).items()}
    assert q["secret"] == s
    assert q["issuer"] == "Transcritor"
    assert q.get("algorithm", "SHA1") == "SHA1"
    assert q.get("digits", "6") == "6" and q.get("period", "30") == "30"


def test_uri_com_emissor_proprio_e_caracteres_especiais():
    uri = totp.uri_para_aplicativo("JBSWY3DPEHPK3PXP", "joão+x@teste.local", emissor="Meu Servidor")
    p = urlparse(uri)
    assert unquote(p.path) == "/Meu Servidor:joão+x@teste.local"
    assert " " not in uri
    assert parse_qs(p.query)["issuer"] == ["Meu Servidor"]
