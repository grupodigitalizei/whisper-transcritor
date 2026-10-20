"""Proteções da suíte para os dados reais do app (.whisper_data/carousels, /videos e /contas).

Jobs de carrossel rodam em threads. Se um teste terminar com um job ainda rodando, a
fixture devolve o caminho de dados para o real e o job grava lá. Por isso:
  • depois de cada teste, espera os jobs de carrossel terminarem;
  • no fim da sessão, falha se algo novo apareceu na pasta real.

Contas (login): cada teste ganha um banco de contas e uma chave de cifra próprios, em
pasta temporária. Sem isso, um teste que cria usuário ou abre sessão gravaria no
`.whisper_data/contas/contas.db` de verdade — e um teste veria as contas do outro (a
trava por e-mail, por exemplo, vazaria de um teste para o seguinte).
"""
import os
import sys
import time

import pytest

_RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
# `import contas` (e auth, apikeys…) vivem na raiz do repo; vários testes já faziam este
# insert por conta própria, mas a fixture abaixo precisa dele antes de qualquer um.
if _RAIZ not in sys.path:
    sys.path.insert(0, _RAIZ)

# Configuração de quem roda a suíte não entra nela (revisão, volta 8): alguns WHISPER_* são
# lidos UMA vez, na importação (apikeys.RATE_PER_MIN, MAX_UPLOAD_BYTES, KB_DIR…), então a
# limpeza por teste lá embaixo chegava tarde. Tira os do ambiente antes de qualquer import e
# faz o leitor do .env (que o whisper-app chama ao ser importado) pular os WHISPER_*.
for _v in [k for k in os.environ if k.startswith("WHISPER_")]:
    del os.environ[_v]
try:
    from carousel import config as _carousel_config
except ImportError:
    _carousel_config = None
if _carousel_config is not None:
    _ler_env_original = _carousel_config.load_env_file

    def _ler_env_sem_whisper(path):
        antes = set(os.environ)
        _ler_env_original(path)
        for k in set(os.environ) - antes:
            if k.startswith("WHISPER_"):
                del os.environ[k]
    _carousel_config.load_env_file = _ler_env_sem_whisper

_DADOS = os.path.join(_RAIZ, ".whisper_data")
_REAL = os.path.join(_DADOS, "carousels")
_REAL_VIDEOS = os.path.join(_DADOS, "videos")
_REAL_CONTAS = os.path.join(_DADOS, "contas")
_REAL_ROTEIROS = os.path.join(_DADOS, "roteiros")
# revisão volta 9: uploads e resultados também (um teste com a proteção quebrada gravava lá)
_REAL_UPLOADS = os.path.join(_DADOS, "uploads")
_REAL_RESULTS = os.path.join(_DADOS, "results")
# Arquivos de pastas do acervo: só mudam por ação de quem usa o app, então uma
# mudança durante a suíte é teste gravando no dado real (ex.: um teste mandando
# {"folder": "Outra"} sem isolar FOLDERS_FILE punha "Outra" na barra de Pastas).
_REAIS_PASTAS = (os.path.join(_DADOS, "folders.json"), os.path.join(_DADOS, "public_folders.json"),
                 os.path.join(_DADOS, "webhooks.json"))
# revisão volta 6: o boot do app mexia nestes (jobs da API v1, fila de webhooks). São também
# os que o app NO AR grava sozinho (progresso, poller, uso de chave) — ver _servidor_no_ar.
_REAIS_DO_SERVIDOR = (os.path.join(_DADOS, "api_jobs.json"), os.path.join(_DADOS, "webhook_deliveries.json"),
                      os.path.join(_DADOS, "history.json"), os.path.join(_DADOS, "media.json"),
                      os.path.join(_DADOS, "api_keys.json"))


def _listar(pasta=_REAL):
    try:
        return set(os.listdir(pasta))
    except OSError:
        return set()


def _assinatura(pasta, com_pasta=False):
    """Nome, tamanho e mtime de tudo na pasta (banco e mídia). Com `com_pasta`, a
    existência da própria pasta entra na assinatura: `contas.db.base_dir()` cria a pasta
    ao ser chamado, então "a suíte criou .whisper_data/contas" (mesmo vazia) já é o sinal
    de que o isolamento falhou."""
    out = {("<pasta existe>", os.path.isdir(pasta), 0)} if com_pasta else set()
    for raiz, _dirs, arquivos in os.walk(pasta):
        for f in arquivos:
            # o -shm do SQLite muda só por ABRIR o banco (até para leitura): alarme falso
            if f.endswith("-shm"):
                continue
            p = os.path.join(raiz, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.add((os.path.relpath(p, pasta), st.st_size, st.st_mtime))
    return out


def _assinatura_videos():
    return _assinatura(_REAL_VIDEOS)


def _assinatura_pastas(arquivos=_REAIS_PASTAS):
    out = set()
    for p in arquivos:
        try:
            st = os.stat(p)
            out.add((os.path.basename(p), st.st_size, st.st_mtime))
        except OSError:
            out.add((os.path.basename(p), None, None))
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


def _modulo_de_contas(nome):
    """`contas.<nome>` ou None enquanto esse módulo ainda não existe.

    Só a ausência do PRÓPRIO módulo é tolerada (assim a suíte antiga roda enquanto os
    blocos de produção não chegam), e cada um é isolado por conta própria: se `db` já
    existe e `cripto` não, o banco continua isolado. Qualquer outro erro de import —
    sintaxe, dependência quebrada dentro de contas — sobe e derruba o teste, em vez de
    deixar a suíte rodar sem isolamento e gravar no banco real."""
    import importlib
    try:
        return importlib.import_module(f"contas.{nome}")
    except ModuleNotFoundError as e:
        if e.name in ("contas", f"contas.{nome}"):
            return None
        raise


@pytest.fixture(autouse=True)
def _contas_isoladas(tmp_path_factory):
    db = _modulo_de_contas("db")
    cripto = _modulo_de_contas("cripto")
    if db is None and cripto is None:
        yield
        return
    pasta = tmp_path_factory.mktemp("contas_iso")
    if db is not None:
        db.set_base_dir(str(pasta / "contas"))
    if cripto is not None:
        cripto.set_key_path(str(pasta / ".k"))
    try:
        yield
    finally:
        # Volta ao padrão (None) mesmo se o teste falhou: o próximo teste reaplica o tmp,
        # e qualquer gravação fora desta fixture cai no padrão, que a guarda de sessão
        # abaixo pega.
        if db is not None:
            db.set_base_dir(None)
        if cripto is not None:
            cripto.set_key_path(None)


@pytest.fixture(autouse=True)
def _jobs_terminam_antes_do_teardown():
    yield
    _esperar_jobs()


def _servidor_no_ar_nesta_copia() -> list[int]:
    """PIDs do app no ar a partir desta cópia: processo com o diretório de trabalho aqui E
    linha de comando do app (whisper-app.py ou uvicorn). Outro pytest, um REPL ou um shell na
    mesma pasta não contam (revisão, volta 8). Sem `lsof`/`ps`, assume que não há servidor."""
    import subprocess
    try:
        saida = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn"], capture_output=True,
                               text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    candidatos, pid = [], None
    for linha in saida.splitlines():
        if linha.startswith("p"):
            pid = int(linha[1:])
        elif linha.startswith("n") and pid not in (None, os.getpid()):
            if os.path.realpath(linha[1:]) == os.path.realpath(_RAIZ):
                candidatos.append(pid)
    # quem chamou a suíte (shell, IDE) também está nesta pasta e pode citar o app no comando
    meus, atual = set(), os.getpid()
    while atual > 1 and atual not in meus:
        meus.add(atual)
        try:
            atual = int(subprocess.run(["ps", "-o", "ppid=", "-p", str(atual)], capture_output=True,
                                       text=True, timeout=5).stdout.strip() or 0)
        except (OSError, subprocess.SubprocessError, ValueError):
            break
    pids = []
    for pid in (c for c in candidatos if c not in meus):
        try:
            cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True,
                                 text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        partes = [os.path.basename(x) for x in cmd.split()]
        if not ("whisper-app.py" in partes or any(x.startswith("uvicorn") for x in partes)):
            continue
        # e escutando numa porta: um `tail -f whisper-app.py` ou um editor aberto não é o app
        # (revisão, volta 9)
        try:
            escuta = subprocess.run(["lsof", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-t"],
                                    capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        if escuta:
            pids.append(pid)
    return pids


@pytest.fixture(autouse=True, scope="session")
def _dados_reais_intocados():
    servidor = _servidor_no_ar_nesta_copia()
    if servidor:
        import warnings
        # contas.db (sessões) e os JSON do acervo o servidor grava sozinho: esses ficam sem
        # conferência nesta rodada; o resto (carrosséis, Vídeos salvos, pastas, Roteiros) não
        warnings.warn(f"o app está no ar nesta cópia (PID {servidor}): contas, uploads, results e "
                      "history/media/api_jobs/api_keys ficam sem conferência nesta rodada. Pare o servidor "
                      "para a suíte conferir tudo.", stacklevel=1)
    antes = _listar()
    antes_videos = _assinatura_videos()
    antes_contas = _assinatura(_REAL_CONTAS, com_pasta=True)
    antes_pastas = _assinatura_pastas()
    antes_do_servidor = _assinatura_pastas(_REAIS_DO_SERVIDOR)
    antes_roteiros = _assinatura(_REAL_ROTEIROS)
    antes_acervo = set() if servidor else (_assinatura(_REAL_UPLOADS) | _assinatura(_REAL_RESULTS))
    yield
    _esperar_jobs()
    novos = _listar() - antes
    assert not novos, f"a suíte gravou na pasta real de carrosséis: {sorted(novos)}"
    mudou = _assinatura_videos() ^ antes_videos
    assert not mudou, f"a suíte mexeu na pasta real de Vídeos salvos: {sorted(mudou, key=str)[:5]}"
    if not servidor:
        mudou = _assinatura(_REAL_CONTAS, com_pasta=True) ^ antes_contas
        assert not mudou, f"a suíte mexeu na pasta real de contas (login): {sorted(mudou, key=str)[:5]}"
        mudou = _assinatura_pastas(_REAIS_DO_SERVIDOR) ^ antes_do_servidor
        assert not mudou, f"a suíte mexeu nos catálogos reais do acervo: {sorted(mudou, key=str)}"
        mudou = (_assinatura(_REAL_UPLOADS) | _assinatura(_REAL_RESULTS)) ^ antes_acervo
        assert not mudou, f"a suíte gravou em uploads/ ou results/ reais: {sorted(mudou, key=str)[:5]}"
    mudou = _assinatura_pastas() ^ antes_pastas
    assert not mudou, f"a suíte mexeu nas pastas reais do acervo (folders.json): {sorted(mudou, key=str)}"
    mudou = _assinatura(_REAL_ROTEIROS) ^ antes_roteiros
    assert not mudou, f"a suíte mexeu na pasta real de Roteiros: {sorted(mudou, key=str)[:5]}"


@pytest.fixture(autouse=True)
def _chaves_api_isoladas(tmp_path, monkeypatch):
    """O arquivo de chaves de API de cada teste é temporário. A CLI (contas.cli) e o app
    registram a revogação das chaves de quem deixa de ser admin (D1), e um teste que desativa
    um admin não pode ler nem gravar o api_keys.json real."""
    try:
        import apikeys
    except ImportError:
        yield
        return
    from collections import deque
    monkeypatch.setattr(apikeys, "KEYS_FILE", str(tmp_path / "api_keys.json"))
    monkeypatch.setattr(apikeys, "_keys", {})
    monkeypatch.setattr(apikeys, "_loaded", False)
    monkeypatch.setattr(apikeys, "_file_mtime", 0.0)
    monkeypatch.setattr(apikeys, "_dirty", False)
    monkeypatch.setattr(apikeys, "_usage", deque(maxlen=200))
    yield


@pytest.fixture(autouse=True)
def _auditoria_da_trava_sincrona(monkeypatch):
    """A linha de auditoria de "tentativa barrada" sai numa thread solta em produção; nos
    testes roda na hora, senão ela gravaria no banco do teste seguinte (ou no padrão)."""
    try:
        from contas import tentativas
    except ImportError:
        yield
        return
    monkeypatch.setattr(tentativas, "disparar", lambda fn, *a: fn(*a))
    yield


@pytest.fixture(autouse=True)
def _sem_email_real_e_memoria_limpa(monkeypatch):
    """Revisão volta 4: (1) o whisper-app copia o .env para o ambiente ao ser importado — com o
    Resend configurado, um teste que erra o código do 2FA mandava um e-mail DE VERDADE. Cada
    teste começa sem as três variáveis (quem precisa de e-mail usa o fixture `correio`, que
    as põe de volta e troca o envio). (2) Os tetos em memória (alerta de código errado, linha
    de auditoria da trava) vazavam entre testes: ids e e-mails se repetem em bancos novos."""
    for v in ("RESEND_API_KEY", "EMAIL_FROM", "PUBLIC_URL"):
        monkeypatch.delenv(v, raising=False)
    # revisão volta 7: o .env de quem roda (ex.: WHISPER_2FA_ADMIN=0) mudava o resultado
    for v in [k for k in os.environ if k.startswith("WHISPER_")]:
        monkeypatch.delenv(v, raising=False)
    try:
        from contas import convites, tentativas
    except ImportError:
        yield
        return
    convites._avisos_codigo.clear()
    tentativas._barradas_auditadas.clear()
    yield
    convites._avisos_codigo.clear()
    tentativas._barradas_auditadas.clear()


@pytest.fixture(autouse=True)
def _roteiros_isolados(tmp_path_factory):
    """Banco de Roteiros temporário em todo teste (revisão volta 5): sem isto, um teste que
    roda o boot do app (lifespan) abria o .whisper_data/roteiros real e marcava como erro os
    roteiros que estavam gerando. Quem precisa de outro lugar troca dentro do teste."""
    try:
        from roteiros import db as rdb
    except ImportError:
        yield
        return
    rdb.set_base_dir(str(tmp_path_factory.mktemp("roteiros_iso")))
    try:
        yield
    finally:
        rdb.set_base_dir(None)
