"""Proteções da suíte para os dados reais do app (.whisper_data/carousels e /videos).

Jobs de carrossel rodam em threads. Se um teste terminar com um job ainda rodando, a
fixture devolve o caminho de dados para o real e o job grava lá. Por isso:
  • depois de cada teste, espera os jobs de carrossel terminarem;
  • no fim da sessão, falha se algo novo apareceu na pasta real.
"""
import os
import time

import pytest

_DADOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".whisper_data")
_REAL = os.path.join(_DADOS, "carousels")
_REAL_VIDEOS = os.path.join(_DADOS, "videos")
_REAL_ROTEIROS = os.path.join(_DADOS, "roteiros")


def _listar(pasta=_REAL):
    try:
        return set(os.listdir(pasta))
    except OSError:
        return set()


def _assinatura_videos(pasta=None):
    """Nome, tamanho e mtime de tudo em .whisper_data/videos (banco e mídia) ou outra pasta."""
    pasta = pasta or _REAL_VIDEOS
    out = set()
    for raiz, _dirs, arquivos in os.walk(pasta):
        for f in arquivos:
            p = os.path.join(raiz, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.add((os.path.relpath(p, pasta), st.st_size, st.st_mtime))
    return out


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
def _roteiros_fora_da_pasta_real(tmp_path_factory):
    """O banco de Roteiros, sem pasta definida, cai em .whisper_data/roteiros/roteiros.db.

    Alguns testes chegam ao módulo sem passar pelo fixture de test_roteiros.py (que define
    e depois devolve a pasta para None). Numa máquina onde o banco já existe, só abrir não
    muda nada e passa despercebido; numa máquina nova (CI, contêiner) a abertura CRIA o
    arquivo e _dados_reais_intocados acusa. Apontar o padrão para uma pasta temporária
    vale para a sessão inteira, inclusive depois de um set_base_dir(None).
    """
    from roteiros import db as roteiros_db
    original = roteiros_db._DEFAULT_BASE
    roteiros_db._DEFAULT_BASE = str(tmp_path_factory.mktemp("roteiros-padrao"))
    yield
    roteiros_db._DEFAULT_BASE = original


@pytest.fixture(autouse=True, scope="session")
def _dados_reais_intocados():
    antes = _listar()
    antes_videos = _assinatura_videos()
    antes_roteiros = _assinatura_videos(_REAL_ROTEIROS)
    yield
    _esperar_jobs()
    novos = _listar() - antes
    assert not novos, f"a suíte gravou na pasta real de carrosséis: {sorted(novos)}"
    mudou = _assinatura_videos() ^ antes_videos
    assert not mudou, f"a suíte mexeu na pasta real de Vídeos salvos: {sorted(mudou)[:5]}"
    mudou_rt = _assinatura_videos(_REAL_ROTEIROS) ^ antes_roteiros
    assert not mudou_rt, f"a suíte mexeu na pasta real de Roteiros: {sorted(mudou_rt)[:5]}"


@pytest.fixture(autouse=True)
def _sem_ler_cookies_do_ego(monkeypatch):
    """Nenhum teste lê o Keychain nem regrava o youtube_cookies.txt real."""
    import ego_cookies
    monkeypatch.setattr(ego_cookies, "disponivel", lambda: False)
