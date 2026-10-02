import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import kb  # noqa: E402


def _add(data, base, folder, name="Aula Um", status="done", md=None, txt=None,
         completed_at="2026-01-01T10:00:00"):
    hp = os.path.join(data, "history.json")
    hist = json.load(open(hp)) if os.path.exists(hp) else []
    hist = [h for h in hist if h["file"] != base + ".mp3"]
    hist.append({"file": base + ".mp3", "name": name, "status": status,
                 "folder": folder, "completed_at": completed_at,
                 "date": "2026-01-01", "lang": "pt", "duration": "1:00"})
    json.dump(hist, open(hp, "w"))
    d = os.path.join(data, "results", base)
    os.makedirs(d, exist_ok=True)
    if md is not None:
        open(os.path.join(d, base + ".md"), "w", encoding="utf-8").write(md)
    if txt is not None:
        open(os.path.join(d, base + ".txt"), "w", encoding="utf-8").write(txt)


@pytest.fixture
def dirs(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return str(data), str(tmp_path / "kb")


def _fontes(kbd, pasta):
    d = os.path.join(kbd, *pasta.split("/"), "fontes")
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def test_filtro_pasta_subpasta_e_prefixo_parecido(dirs):
    data, kbd = dirs
    _add(data, "a", "Aula", md="# a")
    _add(data, "b", "Aula/Sub", md="# b")
    _add(data, "c", "Aulas", md="# c")
    _add(data, "d", "", md="# d")
    kb.set_kb_folder(data, "Aula", True)
    res = kb.exportar(data, kbd)
    assert res["Aula"]["fontes"] == 2
    assert [f.split("__")[1] for f in _fontes(kbd, "Aula")] == ["a.md", "b.md"]


def test_so_done(dirs):
    data, kbd = dirs
    _add(data, "a", "P", md="# a")
    _add(data, "b", "P", md="# b", status="error")
    kb.set_kb_folder(data, "P", True)
    assert kb.exportar(data, kbd)["P"]["fontes"] == 1


def test_fallback_txt_e_sem_texto(dirs):
    data, kbd = dirs
    _add(data, "a", "P", name="Minha Fala", txt="olá mundo")
    _add(data, "b", "P")
    kb.set_kb_folder(data, "P", True)
    res = kb.exportar(data, kbd)["P"]
    assert res["fontes"] == 1 and res["sem_texto"] == 1
    conteudo = open(os.path.join(kbd, "P", "fontes", "minha-fala__a.md"), encoding="utf-8").read()
    assert conteudo.startswith("# Minha Fala") and "olá mundo" in conteudo


def test_idempotente_nao_reescreve(dirs):
    data, kbd = dirs
    _add(data, "a", "P", md="# a")
    kb.set_kb_folder(data, "P", True)
    kb.exportar(data, kbd)
    alvo = os.path.join(kbd, "P", "fontes", "aula-um__a.md")
    pend = os.path.join(kbd, "P", "_pendentes.md")
    os.utime(alvo, (1000, 1000))
    os.utime(pend, (1000, 1000))
    res = kb.exportar(data, kbd)["P"]
    assert res["novas"] == 0
    assert os.stat(alvo).st_mtime == 1000 and os.stat(pend).st_mtime == 1000


def test_pendentes_marcar_e_retranscricao(dirs):
    data, kbd = dirs
    _add(data, "a", "P", md="# a")
    kb.set_kb_folder(data, "P", True)
    kb.exportar(data, kbd)
    pend = os.path.join(kbd, "P", "_pendentes.md")
    assert os.path.exists(pend) and "fontes/aula-um__a.md" in open(pend).read()
    assert kb.marcar_processado(kbd, "P") == 1
    assert not os.path.exists(pend)
    est = json.load(open(os.path.join(kbd, "P", "_estado.json")))
    assert est["processadas"] == {"a": "2026-01-01T10:00:00"} and est["ultima_atualizacao"]
    assert kb.marcar_processado(kbd, "P") == 0
    kb.exportar(data, kbd)
    assert not os.path.exists(pend)
    _add(data, "a", "P", md="# a novo", completed_at="2026-02-01T10:00:00")
    assert kb.exportar(data, kbd)["P"]["pendentes"] == 1
    assert os.path.exists(pend)
    st = kb.status(data, kbd)
    assert st[0]["pendentes"] == 1 and st[0]["fontes"] == 1 and st[0]["ativo"]


def test_subpasta_ativa_e_pastas_para_folder(dirs):
    data, kbd = dirs
    _add(data, "a", "Clientes/Adriana", md="# a")
    kb.set_kb_folder(data, "Clientes/Adriana", True)
    kb.exportar(data, kbd)
    assert _fontes(kbd, "Clientes/Adriana")
    assert kb.pastas_para_folder(data, "Clientes/Adriana/X") == ["Clientes/Adriana"]
    assert kb.pastas_para_folder(data, "Clientes") == []
    kb.set_kb_folder(data, "Clientes/Adriana", False)
    assert kb.load_kb_folders(data) == []


@pytest.mark.parametrize("p", ["../x", "a/../../x", "/abs", "", "  ", "a//b", "a\\b"])
def test_traversal(tmp_path, p):
    with pytest.raises(ValueError):
        kb.kb_path_for(str(tmp_path), p)


def test_kb_path_ok(tmp_path):
    assert kb.kb_path_for(str(tmp_path), "Clientes/Adriana").endswith("Clientes/Adriana")


def test_link_front_matter_e_fonte_original(dirs):
    data, kbd = dirs
    fm = '---\ntitulo: "x"\nfonte: "https://ex.com/a?b=1"\n---\n\n# x\n'
    linha = "# y\n\n**Fonte original:** [https://ex.com/y](https://ex.com/y)\n\ntexto\n"
    _add(data, "a", "P", md=fm)
    _add(data, "b", "P", md=linha)
    kb.set_kb_folder(data, "P", True)
    kb.exportar(data, kbd)
    txt = open(os.path.join(kbd, "P", "_pendentes.md"), encoding="utf-8").read()
    assert "https://ex.com/a?b=1" in txt and "https://ex.com/y" in txt


def test_cli_status(dirs):
    data, kbd = dirs
    _add(data, "a", "P", md="# a")
    base = [sys.executable, os.path.join(ROOT, "kb.py"), "--data-dir", data, "--kb-dir", kbd]
    subprocess.run(base + ["ativar", "P"], check=True, capture_output=True)
    subprocess.run(base + ["exportar"], check=True, capture_output=True)
    out = subprocess.run(base + ["status"], check=True, capture_output=True, text=True).stdout
    st = json.loads(out)
    assert st[0]["folder"] == "P" and st[0]["pendentes"] == 1
    r = subprocess.run(base + ["marcar", "../x"], capture_output=True, text=True)
    assert r.returncode == 2
