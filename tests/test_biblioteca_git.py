"""Biblioteca de conhecimento no GitHub: pasta dos .md com .git → commit + push do que mudou."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from videos import git_sync  # noqa: E402


def _git(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, check=True).stdout


def _repo(tmp_path, remote=True):
    lib = tmp_path / "lib"
    lib.mkdir()
    _git(lib, "init", "-q", "-b", "main")
    _git(lib, "config", "user.email", "t@t")
    _git(lib, "config", "user.name", "t")
    if remote:
        bare = tmp_path / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        _git(lib, "remote", "add", "origin", str(bare))
        return lib, bare
    return lib, None


def test_sem_git_nao_faz_nada(tmp_path):
    (tmp_path / "a.md").write_text("x")
    assert git_sync.sincronizar(str(tmp_path)) == {"ativo": False}
    assert not (tmp_path / ".git").exists()


def test_commit_e_push_do_que_mudou(tmp_path):
    lib, bare = _repo(tmp_path)
    (lib / "marketing").mkdir()
    (lib / "marketing" / "2026-10-31-video.md").write_text("# video")
    st = git_sync.sincronizar(str(lib))
    assert st["erro"] is None and st["ultimo_push"]
    assert "marketing/2026-10-31-video.md" in _git(bare, "ls-tree", "-r", "--name-only", "main")
    assert "1 arquivo atualizado" in _git(lib, "log", "-1", "--format=%s")

    # nada mudou: nenhum commit novo
    antes = _git(lib, "rev-parse", "HEAD")
    git_sync.sincronizar(str(lib))
    assert _git(lib, "rev-parse", "HEAD") == antes

    # arquivo apagado/renomeado também sobe
    (lib / "marketing" / "2026-10-31-video.md").rename(lib / "marketing" / "novo.md")
    git_sync.sincronizar(str(lib))
    arvore = _git(bare, "ls-tree", "-r", "--name-only", "main")
    assert "marketing/novo.md" in arvore and "2026-10-31-video.md" not in arvore


def test_push_que_falhou_e_tentado_de_novo(tmp_path):
    lib, bare = _repo(tmp_path)
    _git(lib, "remote", "set-url", "origin", str(tmp_path / "nao-existe.git"))
    (lib / "a.md").write_text("a")
    st = git_sync.sincronizar(str(lib))
    assert st["erro"] and _git(lib, "log", "-1", "--format=%s")   # commit ficou local
    _git(lib, "remote", "set-url", "origin", str(bare))
    st = git_sync.sincronizar(str(lib))
    assert st["erro"] is None
    assert "a.md" in _git(bare, "ls-tree", "-r", "--name-only", "main")


def test_sem_remote_avisa(tmp_path):
    lib, _ = _repo(tmp_path, remote=False)
    (lib / "a.md").write_text("a")
    st = git_sync.sincronizar(str(lib))
    assert "sem remote" in st["erro"]
