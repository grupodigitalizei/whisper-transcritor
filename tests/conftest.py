"""Proteções da suíte para os dados reais do app (.whisper_data/carousels).

Jobs de carrossel rodam em threads. Se um teste terminar com um job ainda rodando, a
fixture devolve o caminho de dados para o real e o job grava lá. Por isso:
  • depois de cada teste, espera os jobs de carrossel terminarem;
  • no fim da sessão, falha se algo novo apareceu na pasta real.
"""
import os
import time

import pytest

_REAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".whisper_data", "carousels")


def _listar():
    try:
        return set(os.listdir(_REAL))
    except OSError:
        return set()


def _esperar_jobs(timeout=20.0):
    try:
        from carousel import jobs
    except ImportError:
        return
    fim = time.time() + timeout
    while time.time() < fim:
        with jobs._lock:
            rodando = [j for j in jobs._jobs.values() if j.snapshot().get("status") == "running"]
        if not rodando:
            return
        time.sleep(0.05)


@pytest.fixture(autouse=True)
def _jobs_terminam_antes_do_teardown():
    yield
    _esperar_jobs()


@pytest.fixture(autouse=True, scope="session")
def _dados_reais_intocados():
    antes = _listar()
    yield
    _esperar_jobs()
    novos = _listar() - antes
    assert not novos, f"a suíte gravou na pasta real de carrosséis: {sorted(novos)}"
