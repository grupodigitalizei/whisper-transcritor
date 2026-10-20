"""Configuração dos carrosséis: .env e variáveis de ambiente.

Chaves ficam só no ambiente do servidor: nunca são impressas nem devolvidas.
"""
import os


def load_env_file(path) -> None:
    """Lê KEY=VALUE de um .env sem sobrescrever o que já está no ambiente."""
    try:
        with open(path, encoding="utf-8") as fh:
            linhas = fh.read().splitlines()
    except OSError:
        return
    for linha in linhas:
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        if linha.startswith("export "):
            linha = linha[7:].lstrip()
        k, _, v = linha.partition("=")
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        elif v == "#" or v.startswith(("# ", "#\t")):
            # Valor vazio seguido de comentário (`CHAVE=    # explicação`):
            # depois do strip, o "#" fica na posição 0 e o corte abaixo, que
            # procura " #", não o via — a variável recebia o texto do comentário.
            v = ""
        elif " #" in v:   # comentário no fim da linha (só em valor sem aspas)
            v = v.split(" #", 1)[0].rstrip()
        if k and k not in os.environ:
            os.environ[k] = v


def _env(nome: str, padrao: str = "") -> str:
    return (os.environ.get(nome) or "").strip() or padrao


def anthropic_key():
    return _env("ANTHROPIC_API_KEY") or None


def gamma_key():
    return _env("GAMMA_API_KEY") or None


def llm_model() -> str:
    return _env("CARROSSEL_MODEL", "claude-opus-5-5")


def effort(kind: str) -> str:
    if kind == "roteiro":
        return _env("CARROSSEL_EFFORT_ROTEIRO", "high")
    if kind in ("translate", "optimize"):
        return "medium"
    return _env("CARROSSEL_EFFORT_EDICAO", "low")


def fallback_enabled() -> bool:
    return _env("CARROSSEL_FALLBACK", "1").lower() not in ("0", "false", "no", "off", "")


def image_provider_name() -> str:
    nome = _env("CARROSSEL_IMAGEM_PROVIDER", "gamma").lower()
    return nome if nome in ("gamma", "none", "fake") else "gamma"


def gamma_tipo() -> str:
    return _env("CARROSSEL_GAMMA_TIPO", "photo")


def max_ai_images() -> int:
    try:
        n = int(_env("CARROSSEL_MAX_IMAGENS_IA", "8"))
    except ValueError:
        n = 8
    return max(1, min(50, n))


def status() -> dict:
    """Só booleanos e nomes — nunca a chave."""
    return {
        "anthropic": anthropic_key() is not None,
        "gamma": gamma_key() is not None,
        "model": llm_model(),
        "image_provider": image_provider_name(),
        "fallback": fallback_enabled(),
        "max_ai_images": max_ai_images(),
    }
