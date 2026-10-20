"""Hash de senha: scrypt no formato do werkzeug, sem depender do werkzeug.

O formato gravado é o de `werkzeug.security.generate_password_hash` com o
método padrão dele:

    scrypt:32768:8:1$<salt de 16 caracteres>$<128 hex>

Por que imitar o werkzeug em vez de inventar um formato: é o que o GC Digital
Care grava. Um hash nascido lá confere aqui e vice-versa, e se um dia este app
ganhar o werkzeug (ou as contas migrarem), nada precisa ser refeito.

O custo (n, r, p) é lido DO PRÓPRIO HASH na conferência. Subir o custo no
futuro vale para as senhas novas sem invalidar as antigas — cada hash carrega
os parâmetros com que nasceu.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets

from . import SENHA_MAX, SENHA_MIN, ContaErro

log = logging.getLogger("contas.senhas")

SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
SALT_LEN = 16
SALT_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

# Algoritmos aceitos no formato pbkdf2 do werkzeug ("pbkdf2:sha256:<iter>").
# Lista fechada: o nome vem de um texto gravado no banco e vai direto para o
# hashlib — nada de aceitar o que aparecer.
_PBKDF2_ALGOS = frozenset({"sha1", "sha256", "sha512"})
# Padrão do werkzeug 3.x quando o hash não traz as iterações ("pbkdf2:sha256").
_PBKDF2_ITER_PADRAO = 1_000_000


def _scrypt(senha: str, salt: str, n: int, r: int, p: int) -> str:
    # maxmem = 132*n*r*p é a conta do werkzeug: o padrão do OpenSSL (32 MiB)
    # é pequeno demais para n=32768, r=8 (precisa de 128*n*r = 32 MiB + folga).
    return hashlib.scrypt(senha.encode("utf-8", "surrogatepass"), salt=salt.encode("utf-8"),
                          n=n, r=r, p=p, maxmem=132 * n * r * p, dklen=64).hex()


def gerar_hash(senha: str) -> str:
    """Hash novo, idêntico ao `werkzeug.generate_password_hash(senha)`."""
    salt = "".join(secrets.choice(SALT_CHARS) for _ in range(SALT_LEN))
    valor = _scrypt(senha or "", salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt:{SCRYPT_N}:{SCRYPT_R}:{SCRYPT_P}${salt}${valor}"


# Hash com o mesmo custo de um hash real, pago quando não há hash para conferir
# (e-mail inexistente, convidado sem senha, conta inativa). Sem ele, "e-mail
# desconhecido" responde em 1 ms e "senha errada" em 100 ms — e a diferença de
# tempo enumera as contas do sistema (GC security._DUMMY_HASH).
_HASH_FICTICIO = gerar_hash("nao-existe-mas-custa-o-mesmo")


def _calcular(metodo: str, salt: str, senha: str) -> str | None:
    """O hex que `metodo`+`salt` produzem para `senha`, ou None se o método for inválido."""
    partes = metodo.split(":")
    nome, args = partes[0], partes[1:]
    if nome == "scrypt":
        if not args:
            n, r, p = SCRYPT_N, SCRYPT_R, SCRYPT_P
        elif len(args) == 3:
            try:
                n, r, p = (int(a) for a in args)
            except ValueError:
                return None
        else:
            return None
        # n precisa ser potência de 2 maior que 1; r e p positivos. Um valor
        # fora disso faria o hashlib levantar — tratado como hash inválido.
        if n < 2 or n & (n - 1) or r < 1 or p < 1:
            return None
        return _scrypt(senha, salt, n, r, p)
    if nome == "pbkdf2":
        if len(args) == 0:
            algo, iteracoes = "sha256", _PBKDF2_ITER_PADRAO
        elif len(args) == 1:
            algo, iteracoes = args[0], _PBKDF2_ITER_PADRAO
        elif len(args) == 2:
            algo = args[0]
            try:
                iteracoes = int(args[1])
            except ValueError:
                return None
        else:
            return None
        if algo not in _PBKDF2_ALGOS or iteracoes < 1:
            return None
        return hashlib.pbkdf2_hmac(algo, senha.encode("utf-8", "surrogatepass"), salt.encode("utf-8"),
                                   iteracoes).hex()
    return None


def gastar_custo(senha: str = "") -> None:
    """Paga o custo de uma conferência real e descarta o resultado."""
    _, salt, esperado = _HASH_FICTICIO.split("$", 2)
    calculado = _scrypt(senha or "", salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    hmac.compare_digest(calculado, esperado)


def confere(hash_gravado: str | None, senha: str) -> bool:
    """A senha bate com o hash? Formato inválido (ou None) → False, no mesmo tempo."""
    senha = senha if isinstance(senha, str) else ""
    if not hash_gravado or not isinstance(hash_gravado, str):
        gastar_custo(senha)
        return False
    try:
        metodo, salt, esperado = hash_gravado.split("$", 2)
    except ValueError:
        gastar_custo(senha)
        return False
    try:
        calculado = _calcular(metodo, salt, senha)
    except (ValueError, MemoryError, OverflowError, UnicodeError) as exc:
        # Parâmetros que o OpenSSL recusa (memória, tamanho): hash ilegível.
        log.warning("hash de senha ilegível (%s)", type(exc).__name__)
        calculado = None
    if calculado is None:
        gastar_custo(senha)
        return False
    # compare_digest em BYTES: com texto não-ASCII (hash corrompido) a versão
    # str levanta TypeError — e um estouro na conferência vira 500 no login.
    return hmac.compare_digest(calculado.encode("ascii"),
                               esperado.encode("utf-8", "replace"))


def valida(senha: str) -> None:
    """Regras de tamanho, SEM tocar no banco. Levanta ContaErro 400.

    Separada de quem grava porque há quem precise conferir ANTES de gastar o
    que trouxe a pessoa até aqui: o link de recuperação (tokens.redefinir_com_token).
    Enquanto a validação só existia junto da gravação, quem digitava uma senha
    curta descobria a regra com o link já queimado (GC security.valida_senha).

    Sem `strip()`: espaço nas pontas faz parte da senha. O strip do auth.py
    antigo existia por causa da senha vinda de variável de ambiente.
    """
    senha = senha if isinstance(senha, str) else ""
    if len(senha) < SENHA_MIN:
        raise ContaErro(f"A senha precisa ter pelo menos {SENHA_MIN} caracteres.", 400)
    if len(senha) > SENHA_MAX:
        # Milhar com ponto, formatado À PARTE: no GC o `.replace(",", ".")`
        # pegava a frase inteira (literais adjacentes viram uma string só) e
        # trocava também a vírgula de ", o máximo".
        n = f"{len(senha):,}".replace(",", ".")
        raise ContaErro(f"A senha passou do limite: {n} caracteres, o máximo é {SENHA_MAX}.", 400)
