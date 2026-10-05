"""Configuração dos carrosséis: .env, padrões e status sem vazar chave."""
import os
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import carousel  # noqa: E402
from carousel import config  # noqa: E402

_VARS = ("ANTHROPIC_API_KEY", "GAMMA_API_KEY", "CARROSSEL_MODEL",
         "CARROSSEL_EFFORT_ROTEIRO", "CARROSSEL_EFFORT_EDICAO", "CARROSSEL_FALLBACK",
         "CARROSSEL_IMAGEM_PROVIDER", "CARROSSEL_GAMMA_TIPO", "CARROSSEL_MAX_IMAGENS_IA")


@pytest.fixture(autouse=True)
def _limpo(monkeypatch):
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)


def test_env_nao_sobrescreve_ambiente(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# c\n\nANTHROPIC_API_KEY="sk-ant-abc"\nGAMMA_API_KEY=g1\n'
                 "CARROSSEL_MODEL='m-x'\nCARROSSEL_GAMMA_TIPO=photo # nota\nlixo\n")
    monkeypatch.setenv("GAMMA_API_KEY", "do-ambiente")
    config.load_env_file(f)
    assert config.anthropic_key() == "sk-ant-abc"
    assert config.gamma_key() == "do-ambiente"
    assert config.llm_model() == "m-x"
    assert config.gamma_tipo() == "photo"


def test_env_inexistente_nao_quebra(tmp_path):
    config.load_env_file(tmp_path / "nao-existe.env")


def test_load_env_nao_imprime(tmp_path, capsys, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("ANTHROPIC_API_KEY=sk-ant-segredo\n")
    config.load_env_file(f)
    out = capsys.readouterr()
    assert "segredo" not in out.out + out.err
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_chave_vazia_e_none(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "  ")
    assert config.anthropic_key() is None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert config.anthropic_key() == "k"   # lida a cada chamada


def test_padroes():
    assert config.llm_model() == "claude-opus-5-5"
    assert config.effort("roteiro") == "high"
    assert config.effort("edicao") == "low"
    assert config.effort("translate") == "medium"
    assert config.effort("optimize") == "medium"
    assert config.fallback_enabled() is True
    assert config.image_provider_name() == "gamma"
    assert config.gamma_tipo() == "photo"
    assert config.max_ai_images() == 8


def test_overrides(monkeypatch):
    monkeypatch.setenv("CARROSSEL_EFFORT_ROTEIRO", "max")
    monkeypatch.setenv("CARROSSEL_EFFORT_EDICAO", "medium")
    monkeypatch.setenv("CARROSSEL_FALLBACK", "0")
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "none")
    assert config.effort("roteiro") == "max"
    assert config.effort("slide") == "medium"
    assert config.fallback_enabled() is False
    assert config.image_provider_name() == "none"


@pytest.mark.parametrize("bruto,esperado", [("0", 1), ("-3", 1), ("99", 50),
                                            ("abc", 8), ("12", 12)])
def test_max_imagens_limites(monkeypatch, bruto, esperado):
    monkeypatch.setenv("CARROSSEL_MAX_IMAGENS_IA", bruto)
    assert config.max_ai_images() == esperado


def test_status_so_booleanos_e_nomes(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-NUNCA-VAZAR")
    monkeypatch.setenv("GAMMA_API_KEY", "gamma-NUNCA-VAZAR")
    st = config.status()
    assert st["anthropic"] is True and st["gamma"] is True
    assert "NUNCA-VAZAR" not in repr(st)
    assert all(isinstance(v, (bool, int, str)) for v in st.values())


def test_configure_e_deps():
    carousel._deps.clear()
    f = lambda: 1  # noqa: E731
    carousel.configure(transcribe=f, download_sem="sem")
    assert carousel.deps()["transcribe"] is f
    assert carousel.deps()["download_sem"] == "sem"
    with pytest.raises(TypeError):
        carousel.configure(inexistente=1)
    carousel._deps.clear()


def test_import_leve():
    src = open(os.path.join(_ROOT, "carousel", "__init__.py"), encoding="utf-8").read()
    src += open(os.path.join(_ROOT, "carousel", "config.py"), encoding="utf-8").read()
    assert "import anthropic" not in src and "import playwright" not in src


def test_image_provider_fake_aceito(monkeypatch):
    # "fake" serve só para testar sem custo; valor desconhecido continua caindo em gamma
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    assert config.image_provider_name() == "fake"
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "xpto")
    assert config.image_provider_name() == "gamma"
