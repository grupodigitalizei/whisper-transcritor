"""O banco de contas real (.whisper_data/contas) e a chave mestra real nunca recebem
escrita de teste — mesmo quando a fixture `_contas_isoladas` do conftest não roda.

Origem: o banco real do worktree amanheceu com ~65 contas `*@teste.local` e ~55 sessões
com user-agent "pytest" (as de tests/test_contas_http.py, criadas pelos atalhos de
tests/_contas.py). O conftest isola cada teste, e a guarda de sessão pegou a sujeira;
mas a escrita veio de um processo em que a fixture não valia (`--noconftest`, ou um
script avulso importando os atalhos para tirar cookies contra o servidor local). Estes
testes cobrem as duas travas novas, que não dependem do conftest:

* `contas.db.base_dir()` e `contas.cripto` recusam o caminho padrão dentro do pytest;
* `tests/_contas.py` recusa banco não isolado, com ou sem pytest.

Nenhum teste aqui aponta para o banco real: o caminho "padrão" é trocado por uma pasta
temporária antes de qualquer chamada, então uma trava quebrada suja o tmp, não o real.
"""
import os
import subprocess
import sys
import textwrap

import pytest

from contas import cripto, db

_RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_TESTS = os.path.join(_RAIZ, "tests")


@pytest.fixture
def padrao_falso(monkeypatch, tmp_path):
    """Troca o padrão do banco por um tmp e solta o isolamento (base_dir None)."""
    falso = tmp_path / "padrao" / "contas"
    monkeypatch.setattr(db, "_DEFAULT_BASE", str(falso))
    db.set_base_dir(None)
    return falso


def test_base_dir_recusa_o_banco_padrao_dentro_do_pytest(padrao_falso):
    with pytest.raises(db.BancoRealEmTeste, match="banco de contas real"):
        db.base_dir()
    with pytest.raises(db.BancoRealEmTeste):
        with db.write() as c:
            c.execute("SELECT 1")
    with pytest.raises(db.BancoRealEmTeste):
        with db.read() as c:
            c.execute("SELECT 1")
    # Para antes do makedirs: nem a pasta nasce.
    assert not padrao_falso.exists()


def test_base_dir_isolado_continua_valendo(tmp_path):
    db.set_base_dir(str(tmp_path / "iso"))
    assert db.base_dir() == str(tmp_path / "iso")
    with db.read() as c:
        assert c.execute("SELECT 1").fetchone()[0] == 1


def test_cripto_recusa_a_chave_mestra_real_dentro_do_pytest(monkeypatch, tmp_path):
    from carousel import secretbox

    # Mesmo se a trava falhasse, a chave iria para o tmp, não para .whisper_data.
    chave = tmp_path / "secretbox" / ".carousel_secret"
    monkeypatch.setattr(secretbox, "_path", str(chave))
    monkeypatch.setattr(secretbox, "_cache", None)
    cripto.set_key_path(None)
    with pytest.raises(db.BancoRealEmTeste, match="chave mestra real"):
        cripto.cifrar("segredo")
    # decifrar "nunca levanta" para dado ilegível — mas falha de isolamento não pode
    # virar um None silencioso.
    with pytest.raises(db.BancoRealEmTeste):
        cripto.decifrar("qualquer-coisa")
    with pytest.raises(db.BancoRealEmTeste):
        cripto.chave_derivada("recuperacao")
    assert not chave.exists()


def test_atalhos_de_teste_recusam_banco_nao_isolado(padrao_falso):
    sys.path.insert(0, _TESTS)
    try:
        import _contas
    finally:
        sys.path.remove(_TESTS)
    with pytest.raises(RuntimeError, match="não isolado"):
        _contas.criar_usuario("admin")
    with pytest.raises(RuntimeError, match="não isolado"):
        _contas.sessao_de(1)
    with pytest.raises(RuntimeError, match="não isolado"):
        _contas.usuario_totp_segredo(1)
    assert not padrao_falso.exists()


def _env_sem_pytest():
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}
    env["PYTHONPATH"] = os.pathsep.join([_RAIZ, _TESTS])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def test_noconftest_nao_grava_no_banco_padrao(tmp_path):
    """O cenário do achado: um teste de contas rodando sem o conftest. Antes, os atalhos
    criavam a conta no banco padrão; agora o primeiro acesso para com erro claro."""
    padrao = tmp_path / "padrao" / "contas"
    teste = tmp_path / "test_sem_conftest.py"
    teste.write_text(textwrap.dedent(f"""
        import pytest
        from contas import db
        import _contas

        db._DEFAULT_BASE = {str(padrao)!r}

        def test_criar_sem_isolamento():
            with pytest.raises(RuntimeError, match="não isolado"):
                _contas.criar_usuario("admin")
            with pytest.raises(db.BancoRealEmTeste):
                db.base_dir()
            with pytest.raises(db.BancoRealEmTeste):
                with db.write() as c:
                    c.execute("SELECT 1")
    """))
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--noconftest", "-p", "no:cacheprovider",
         "--rootdir", str(tmp_path), str(teste)],
        cwd=str(tmp_path), env=_env_sem_pytest(), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert "1 passed" in r.stdout
    assert not padrao.exists()


def test_fora_do_pytest_o_app_usa_o_padrao_mas_os_atalhos_nao(tmp_path):
    """Produção (uvicorn, CLI) não importa pytest: o banco padrão continua valendo.
    Já os atalhos de teste recusam mesmo ali — é o caso do script avulso que
    importava tests/_contas.py para tirar cookies contra o servidor local."""
    padrao = tmp_path / "padrao" / "contas"
    script = textwrap.dedent(f"""
        import sys
        from contas import db
        db._DEFAULT_BASE = {str(padrao)!r}
        import _contas
        assert "_pytest" not in sys.modules
        assert not db.em_teste()
        try:
            _contas.criar_usuario("admin")
        except RuntimeError as e:
            assert "não isolado" in str(e), e
        else:
            raise SystemExit("atalho gravou sem isolamento")
        import os
        assert not os.path.exists({str(padrao)!r}), "atalho tocou no banco"
        assert db.base_dir() == {str(padrao)!r}
        with db.read() as c:
            assert c.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 0
        print("ok")
    """)
    r = subprocess.run([sys.executable, "-c", script], cwd=str(tmp_path), env=_env_sem_pytest(),
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert r.stdout.strip().endswith("ok")
    assert padrao.is_dir()
