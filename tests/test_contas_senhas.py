"""contas.senhas: hash scrypt no formato do werkzeug, validação de tamanho e
tempo uniforme.

O formato importa por dois motivos: (1) um hash gerado aqui tem que conferir no
werkzeug e vice-versa — é o que deixa a base migrar de stack sem pedir senha
nova a ninguém; (2) os parâmetros ficam dentro do hash, então subir o custo no
futuro não invalida as senhas antigas. Estes testes calculam o hash de
referência com `hashlib` à mão, sem depender da implementação.
"""
import hashlib
import os
import re
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import ContaErro, SENHA_MAX, SENHA_MIN  # noqa: E402
from contas import senhas  # noqa: E402

SENHA = "senha-de-teste-123"


def _scrypt_a_mao(senha: str, salt: str, n=32768, r=8, p=1) -> str:
    """Exatamente o que werkzeug.security.generate_password_hash faz para
    method="scrypt" (dklen 64, maxmem 132*n*r*p)."""
    dk = hashlib.scrypt(senha.encode("utf-8"), salt=salt.encode("utf-8"),
                        n=n, r=r, p=p, maxmem=132 * n * r * p)
    return f"scrypt:{n}:{r}:{p}${salt}${dk.hex()}"


# ── formato ────────────────────────────────────────────────────────────────
def test_formato_do_hash_e_o_do_werkzeug():
    h = senhas.gerar_hash(SENHA)
    # 16 caracteres de salt do alfabeto do werkzeug e 64 bytes em hex
    assert re.fullmatch(r"scrypt:32768:8:1\$[A-Za-z0-9]{16}\$[0-9a-f]{128}", h), h


def test_constantes_do_contrato():
    assert (senhas.SCRYPT_N, senhas.SCRYPT_R, senhas.SCRYPT_P, senhas.SALT_LEN) == (32768, 8, 1, 16)
    assert set(senhas.SALT_CHARS) == set(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
    assert (SENHA_MIN, SENHA_MAX) == (10, 256)


def test_hash_gerado_bate_com_o_calculo_a_mao():
    # Prova a compatibilidade com o werkzeug sem instalá-lo: refaz o hash com o
    # mesmo salt usando só hashlib e compara byte a byte.
    h = senhas.gerar_hash(SENHA)
    _metodo, salt, _hex = h.split("$")
    assert h == _scrypt_a_mao(SENHA, salt)


def test_hash_de_referencia_feito_a_mao_confere():
    ref = _scrypt_a_mao(SENHA, "abcdefghijklmnop")
    assert senhas.confere(ref, SENHA) is True
    assert senhas.confere(ref, SENHA + "x") is False


def test_le_os_parametros_do_proprio_hash():
    # Um hash com custo diferente (o que um dia o padrão pode virar) continua
    # conferindo: n/r/p vêm do texto gravado, não da constante do módulo.
    ref = _scrypt_a_mao(SENHA, "QWERTYasdfgh1234", n=16384, r=8, p=1)
    assert senhas.confere(ref, SENHA) is True
    assert senhas.confere(ref, "outra-senha-qualquer") is False


def test_salt_aleatorio_dois_hashes_da_mesma_senha_diferem():
    a, b = senhas.gerar_hash(SENHA), senhas.gerar_hash(SENHA)
    assert a != b
    assert senhas.confere(a, SENHA) and senhas.confere(b, SENHA)


def test_aceita_pbkdf2_do_werkzeug():
    # Formato antigo do werkzeug: "pbkdf2:sha256:<iter>$salt$hex" (dklen = 32).
    salt = "SaltDoWerkzeug12"
    dk = hashlib.pbkdf2_hmac("sha256", SENHA.encode(), salt.encode(), 1000)
    ref = f"pbkdf2:sha256:1000${salt}${dk.hex()}"
    assert senhas.confere(ref, SENHA) is True
    assert senhas.confere(ref, "senha-errada-123") is False


def test_werkzeug_real_quando_instalado():
    werkzeug_security = pytest.importorskip("werkzeug.security")
    h = senhas.gerar_hash(SENHA)
    assert werkzeug_security.check_password_hash(h, SENHA)
    w = werkzeug_security.generate_password_hash(SENHA, method="scrypt")
    assert senhas.confere(w, SENHA)


# ── senha sem strip ────────────────────────────────────────────────────────
def test_senha_nao_e_aparada():
    # O strip do auth.py antigo existia por causa da senha em variável de
    # ambiente. Aqui a senha é exatamente o que a pessoa digitou.
    com_espacos = "  espacos nas pontas  "
    h = senhas.gerar_hash(com_espacos)
    assert senhas.confere(h, com_espacos) is True
    assert senhas.confere(h, com_espacos.strip()) is False


def test_senha_unicode():
    s = "çãoõ-ñ-日本語-senha"
    assert senhas.confere(senhas.gerar_hash(s), s) is True


# ── hash ausente ou inválido ───────────────────────────────────────────────
@pytest.mark.parametrize("gravado", [None, "", "lixo", "scrypt:abc$x$y", "scrypt:32768:8:1$sal",
                                     "md5$abc$def", "pbkdf2:sha256:xx$a$b",
                                     "scrypt:32768:8:1$abcdefghijklmnop$naoehex"])
def test_hash_invalido_e_falso_sem_excecao(gravado):
    assert senhas.confere(gravado, SENHA) is False


def test_confere_none_gasta_o_custo_de_um_hash(monkeypatch):
    # Conta sem senha (convidado) e e-mail inexistente não podem responder mais
    # rápido que senha errada: o tempo viraria oráculo de "este e-mail existe".
    chamadas = []
    original = senhas.gastar_custo
    monkeypatch.setattr(senhas, "gastar_custo", lambda s="": (chamadas.append(1), original(s)))
    assert senhas.confere(None, "qualquer-coisa") is False
    assert chamadas, "confere(None, ...) precisa gastar o custo de um hash real"


def test_gastar_custo_nao_levanta():
    senhas.gastar_custo()
    senhas.gastar_custo("x" * 300)


# ── valida ────────────────────────────────────────────────────────────────
def test_valida_minimo():
    with pytest.raises(ContaErro) as e:
        senhas.valida("a" * 9)
    assert e.value.status == 400
    assert e.value.mensagem == "A senha precisa ter pelo menos 10 caracteres."
    senhas.valida("a" * 10)


def test_valida_maximo():
    senhas.valida("a" * 256)
    with pytest.raises(ContaErro) as e:
        senhas.valida("a" * 257)
    assert e.value.status == 400
    assert e.value.mensagem == "A senha passou do limite: 257 caracteres, o máximo é 256."


def test_valida_conta_espacos_como_caracteres():
    # Sem strip: 10 espaços é uma senha de 10 caracteres (o tamanho é o que vale).
    senhas.valida(" " * 10)
    with pytest.raises(ContaErro):
        senhas.valida("  curta  ")


def test_hash_confere_no_werkzeug_e_o_do_werkzeug_confere_aqui():
    """Compatibilidade real (não só o formato): o werkzeug não está no requirements; o teste
    roda quando ele estiver instalado (ex.: PYTHONPATH com o pacote) e é pulado sem ele."""
    ws = pytest.importorskip("werkzeug.security")
    h = senhas.gerar_hash(SENHA)
    assert ws.check_password_hash(h, SENHA) and not ws.check_password_hash(h, SENHA + "x")
    hw = ws.generate_password_hash(SENHA, method="scrypt")
    assert senhas.confere(hw, SENHA) and not senhas.confere(hw, SENHA + "x")
