"""Renomear uma transcrição não pode perder o nome novo se o auto-sync trocar a
lista `files` enquanto o diálogo está aberto.

Roda a função real `promptRenameFile` (extraída do arquivo) no node, com stubs.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

from _front import ROOT

_JS = os.path.join(ROOT, "static", "js", "pages", "transcricoes.js")
_COMMON = os.path.join(ROOT, "static", "js", "common.js")


def _funcao(src, nome):
    i = src.index(f"async function {nome}(")
    depth, j = 0, src.index("{", i)
    k = j
    while True:
        c = src[k]
        depth += c == "{"
        depth -= c == "}"
        k += 1
        if depth == 0:
            return src[i:k]


@pytest.mark.skipif(not shutil.which("node"), reason="node ausente")
def test_nome_novo_sobrevive_a_troca_da_lista_durante_o_prompt():
    fn = _funcao(open(_JS, encoding="utf-8").read(), "promptRenameFile")
    script = f"""
let files = [{{id: 'a', file: 'a.mp3', name: 'Antigo'}}];
let renderizou = 0, _viewerFile = null;
const closeAllDDs = () => {{}};
const renderFiles = () => {{ renderizou++; }};
const showToast = () => {{}};
// o auto-sync troca a lista inteira enquanto o diálogo está aberto
const showPrompt = async () => {{
  files = [{{id: 'a', file: 'a.mp3', name: 'Antigo'}}];
  return 'Nome Novo';
}};
const fetch = async () => ({{ ok: true, json: async () => ({{}}) }});
{fn}
(async () => {{
  await promptRenameFile('a');
  console.log(JSON.stringify({{nome: files[0].name, renderizou}}));
}})();
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r == {"nome": "Nome Novo", "renderizou": 1}


def test_fingerprint_inclui_o_nome():
    src = open(_COMMON, encoding="utf-8").read()
    corpo = re.search(r"function _makeFingerprint\(data\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "h.name" in corpo
