"""Modal "Identidades" (v2, bloco D): análise estática + funções puras em Node."""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "carousel-identities.js")
_NODE = shutil.which("node") is not None


def _ler(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _codigo():
    f = _ler("static/carousel-identities.js")
    f = re.sub(r"/\*.*?\*/", "", f, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", f)


def test_api_publica():
    c = _codigo()
    m = re.search(r"window\.CarIdentities = \{(.*?)\};", c, re.S)
    assert m
    for nome in ("list", "open", "create", "update", "remove", "initials", "handleLabel", "defaultOf"):
        assert re.search(rf"\b{nome}: {nome}\b", m.group(1)), nome


def test_sem_innerhtml():
    c = _codigo()
    for proibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert proibido not in c, proibido


def test_rotas_do_contrato():
    c = _codigo()
    assert "'/api/carousel-identities'" in c
    assert "method: 'POST'" in c and "method: 'PATCH'" in c and "method: 'DELETE'" in c
    assert "json: { reassign_to: reassignTo }" in c
    assert "is_default: true" in c
    assert "'?owner=' + encodeURIComponent(owner)" in c


def test_textos_do_handoff():
    c = _codigo()
    for t in ("Identidades", "Nome e @ que aparecem nos slides.", "Nome", "@ do Instagram", "Como aparece no slide",
              "Dê um nome para a identidade.", "Tornar padrão", "É a padrão", "Excluir", "Excluir identidade",
              "Cancelar", "+ Nova identidade", "Editar", "Concluir", "Padrão",
              "A identidade padrão já vem marcada ao criar um carrossel novo.",
              "Precisa existir pelo menos uma identidade", "Passar para"):
        assert t in c, t


def test_acessibilidade():
    c = _codigo()
    assert "carModal(" in c                       # foco preso, Esc, devolve foco
    assert "'aria-expanded'" in c
    assert "setAttribute('role', 'alert')" in c
    assert "'aria-invalid'" in c and "aria-describedby" in c
    assert "htmlFor" in c


def test_css_do_modal():
    css = _ler("static/car-criar.css")
    bloco = css.split("/* ═══ IDENTIDADES (modal) ═══ */")[1]
    for cls in (".cvi-modal", ".cvi-row", ".cvi-badge", ".cvi-confirm", ".cvi-add", ".cvi-at"):
        assert cls in bloco or cls in css, cls
    assert "1.5px dashed" in bloco


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_node_check():
    r = subprocess.run(["node", "--check", _JS], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_funcoes_puras():
    js = r"""
const I = require(process.argv[1]);
const L = [{id:'a', name:'Ana Silva', handle:'anasilva', is_default:false, count:2},
           {id:'b', name:'Ana Mentoria', handle:'', is_default:true, count:0},
           {id:'c', name:'Outra', handle:'x', is_default:false, count:1}];
console.log(JSON.stringify({
  ini: [I.initials('Ana Silva'), I.initials('  maria  da   luz '), I.initials(''), I.initials('Zé')],
  h: [I.normalizeHandle('@@ana silva '), I.normalizeHandle(null)],
  hl: [I.handleLabel('ana'), I.handleLabel('  ')],
  v: [I.validateIdentity({name:' ', handle:''}), I.validateIdentity({name:'Ana', handle:'a b'}),
      I.validateIdentity({name:'Ana', handle:'@a'}), I.validateIdentity({name:'x'.repeat(121), handle:''}),
      I.validateIdentity({name:'Ana', handle:'y'.repeat(61)}), I.validateIdentity({name:'Ana', handle:'ana'})],
  u: [I.usageLabel(0), I.usageLabel(1), I.usageLabel(3)],
  def: I.defaultOf(L).id, def0: I.defaultOf([]), defSem: I.defaultOf([{id:'z'}]).id,
  tgtA: I.reassignTarget(L, 'a').id, tgtB: I.reassignTarget(L, 'b').id, tgtUnica: I.reassignTarget([L[0]], 'a'),
  m: [I.deleteMessage(0, 'X'), I.deleteMessage(1, 'Ana Mentoria'), I.deleteMessage(3, ''), ],
  q: [I.ownerQuery(''), I.ownerQuery('public')],
}));
"""
    r = subprocess.run(["node", "-e", js, _JS], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert o["ini"] == ["AS", "MD", "?", "Z"]
    assert o["h"] == ["anasilva", ""]
    assert o["hl"] == ["@ana", "sem @"]
    assert o["v"][0] == "Dê um nome para a identidade."
    assert "espaços" in o["v"][1] and '"@"' in o["v"][2] and "120" in o["v"][3] and "60" in o["v"][4]
    assert o["v"][5] is None
    assert o["u"] == ["nenhum carrossel", "1 carrossel", "3 carrosséis"]
    assert o["def"] == "b" and o["def0"] is None and o["defSem"] == "z"
    assert o["tgtA"] == "b" and o["tgtB"] == "a" and o["tgtUnica"] is None
    assert o["m"] == ["Nenhum carrossel usa esta identidade.",
                      "Usada em 1 carrossel. Ele passa a usar “Ana Mentoria”.",
                      "Usada em 3 carrosséis. Eles passam a usar “Sem nome”."]
    assert o["q"] == ["", "?owner=public"]
