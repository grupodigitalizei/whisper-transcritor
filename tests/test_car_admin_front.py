"""Configurações de IA (Bloco B): análise estática + funções puras em Node. Sem navegador, sem rede."""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "car-admin.js")


def _ler(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _codigo():
    f = _ler("static/car-admin.js")
    f = re.sub(r"/\*.*?\*/", "", f, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", f)


# ── template e página ────────────────────────────────────────────────────────
def test_template_estende_layout_e_carrega_css_e_scripts():
    t = _ler("templates/pages/admin-ia.html")
    assert '{% extends "layout.html" %}' in t
    head = t[t.index("{% block head %}"):t.index("{% endblock %}")]
    assert "asset('car-tokens.css')" in head and "asset('car-admin.css')" in head
    scripts = t[t.index("{% block scripts %}"):]
    assert scripts.index("asset('car-admin.js')") < scripts.index("asset('js/pages/admin-ia.js')")
    assert 'id="car-admin-root"' in t
    # o escopo .cv liga os tokens; sem .card (overflow:hidden quebraria a barra sticky)
    assert re.search(r'class="cv cva-page"', t)
    assert 'class="card' not in t


def test_page_init_so_admin():
    js = _ler("static/js/pages/admin-ia.js")
    assert "PAGE_INIT = async" in js
    assert "_me.is_admin" in js and "goToPage('transcricoes')" in js
    assert "CarAdmin.init(document.getElementById('car-admin-root'))" in js


def test_unico_global_e_export_node():
    c = _codigo()
    topo = re.findall(r"(?m)^(?:const|let|var|function|class)\s+([A-Za-z_$][\w$]*)", c)
    assert topo == ["CarAdmin"], topo
    assert "module.exports = CarAdmin" in c


# ── análise estática ─────────────────────────────────────────────────────────
def test_sem_innerhtml_nem_bibliotecas():
    c = _codigo()
    for proibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert proibido not in c, proibido
    assert "import " not in c and "require(" not in c


def test_contrato_da_api():
    c = _codigo()
    assert "api('/api/admin/ia')" in c
    assert "api('/api/admin/ia', { method: 'PUT'" in c
    assert "'/api/admin/ia/testar-conexao', { method: 'POST'" in c
    assert "'/api/admin/ia/testar-prompt', { method: 'POST'" in c
    assert "'/api/admin/ia/uso?'" in c
    assert "api('/api/carousel')" in c
    for campo in ("bloco:", "campo:", "carousel_id:", "tom:", "formato_legenda:", "compare:", "draft_block:"):
        assert campo in c, campo
    for q in ("dias", "'user'", "'ai'", "'feature'"):
        assert q in c, q
    for k in ("key_set", "key_last4", "smtp_configured", "catalog", "defaults", "variables", "default_model", "default_price"):
        assert k in c, k


def test_rotas_e_history():
    c = _codigo()
    assert "'/admin/ia'" in c and "'/admin/ia/uso'" in c
    assert "history.pushState" in c and "'popstate'" in c
    assert "location.pathname" in c


def test_acessibilidade():
    c = _codigo()
    assert "role: 'tablist'" in c and "role: 'tab'" in c and "role: 'tabpanel'" in c
    assert "'aria-selected'" in c and "'aria-controls'" in c
    for tecla in ("ArrowRight", "ArrowLeft", "Home", "End", "Escape"):
        assert f"'{tecla}'" in c, tecla
    assert "role: 'radiogroup'" in c and "role: 'radio'" in c and "'aria-checked'" in c
    assert "role: 'switch'" in c
    assert "'aria-live': 'polite'" in c
    assert "role: 'alert'" in c and "role: 'status'" in c and "'aria-busy'" in c
    assert "'aria-expanded'" in c and "'aria-pressed'" in c
    assert "role: 'tooltip'" in c and "role: 'meter'" in c


def test_avisa_antes_de_sair_com_alteracoes():
    c = _codigo()
    assert "addEventListener('beforeunload'" in c
    assert re.search(r"function onBeforeUnload\(e\)\s*\{\s*if \(changes\(\)\.length\)", c)


def test_textos_obrigatorios():
    c = _codigo()
    for t in ("Configurações de IA", "Só administradores", "Meus carrosséis", "Conexões e prompts", "Relatório de uso",
              "IA de texto", "IA de imagens", "Transcrição de vídeo", "Limite de gastos", "Testar conexão", "Testando…",
              "Mostrar", "Ocultar", "Apagar chave salva", "Restaurar padrão", "Variável não reconhecida",
              "Testar prompt", "Fechar teste", "Rodar teste", "Comparar com a versão em uso", "Ver prompts finais",
              "Testar com o conteúdo de", "Formato da legenda", "Prompt final enviado", "Descartar", "Salvar alterações",
              "Alterações salvas ✓", "Editado · ainda não aplicado aos usuários", "URL do servidor de transcrição",
              "Limite mensal (R$)", "Avisar ao chegar em", "E-mail que recebe o aviso", "SMTP",
              "[7, 30, 90]", "' dias'", "Todas as pessoas", "Todas as IAs", "Todos os recursos", "Limpar filtros",
              "Quem mais usa", "Clique numa pessoa para ver só o uso dela", "Não muda com os filtros acima.",
              "Ainda não há uso registrado", "Nenhum uso com esses filtros.", "Tentar de novo", "Sem custo",
              "Alterar", "Custo est.", "Transcr."):
        assert t in c, t


def test_css_so_tokens_e_responsivo():
    css = _ler("static/car-admin.css")
    # cores literais só no polegar branco do switch e no ✓ do check (sobre fundo colorido)
    literais = set(re.findall(r"#[0-9a-fA-F]{3,8}\b", css))
    assert literais <= {"#fff"}, literais
    for serie in ("--cv-series-text", "--cv-series-image", "--cv-series-transcribe"):
        assert serie in _codigo()
    assert "position: sticky" in css and ".cva-savebar" in css
    assert "@media (max-width: 600px)" in css and "prefers-reduced-motion" in css
    assert ".cva-table thead th { position: sticky; top: 0" in css
    assert re.search(r"\.cva-table tfoot th, \.cva-table tfoot td \{ position: sticky; bottom: 0", css)


# ── Node: sintaxe e funções puras ────────────────────────────────────────────
@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
@pytest.mark.parametrize("arq", ["static/car-admin.js", "static/js/pages/admin-ia.js"])
def test_node_check(arq):
    r = subprocess.run(["node", "--check", os.path.join(_ROOT, arq)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


_NODE = r"""
const A = require(process.argv[1]);
const saved = A.normalizeCfg({
  text: {provider: 'anthropic', model: 'm1', price: 55, key_set: true, key_last4: '1234', script_prompt: 'S', caption_prompt: 'C'},
  image: {provider: 'gamma', model: 'g', price: 0.2, prompt: 'I'},
  transcribe: {provider: 'whisper-local', model: 'turbo', price: 0, url: ''},
  budget: {monthly_limit: 300, alert_at_pct: 80, alert_email: 'a@b.c'},
});
const draft = JSON.parse(JSON.stringify(saved));
draft.text.model = 'm2'; draft.image.price = '0.2'; draft.budget.monthly_limit = 500;
const keys = {text: {input: '', clear: true}, image: {input: '  sk-nova  ', clear: false}, transcribe: {input: '', clear: false}};
const out = {
  brl: [A.formatBRL(0), A.formatBRL(1234.5), A.formatBRL('x'), A.formatBRL(0.035)],
  int: A.formatInt(12345.6),
  tok: [A.formatTokens(850), A.formatTokens(12345), A.formatTokens(1534000)],
  scale: [0, 7, 10, 11, 27, 50, 51, 100, 101, 250, 251, 999].map(v => A.niceScale(v)),
  l7: Array.from({length: 7}, (_, i) => A.chartLabel(['2026-10-05','2026-10-06','2026-10-07','2026-10-08','2026-10-09','2026-10-10','2026-10-11'][i], i, 7, 7)),
  l30: Array.from({length: 30}, (_, i) => A.chartLabel('2026-10-11', i, 30, 30)),
  l90: Array.from({length: 13}, (_, i) => A.chartLabel('2026-09-12', i, 13, 90)),
  lfb: A.chartLabel('semana-40', 12, 13, 90, 'S40'),
  rowDay: A.rowLabel({key: '2026-10-10'}, 'day'),
  rowWeek: A.rowLabel({key: '2026-09-12'}, 'week', '2026-10-11'),
  rowWeekCut: A.rowLabel({key: '2026-10-06'}, 'week', '2026-10-11'),
  rowFb: A.rowLabel({key: 'x', label: 'Semana 40'}, 'week'),
  tip: A.tipText({key: '2026-10-09', text: 23, image: 2, transcribe: 0}, 'day'),
  tipAi: A.tipText({key: '2026-10-09', text: 1, image: 2, transcribe: 3}, 'day', null, 'text'),
  tipWeek: A.tipText({key: '2026-09-12', text: 1, image: 0, transcribe: 0}, 'week', '2026-10-11'),
  vars: A.normalizeVars(['tom', '{{idioma}}', {name: 'x', help: 'ajuda'}, {id: 'formato'}, null, '']),
  unk: A.unknownVariables('Oi {{tom}} {{ foo }} {{bar}} {{foo}} {{tom}} {single} {{}}', ['tom', '{{bar}}']),
  unk0: A.unknownVariables('', ['tom']),
  ins: [A.insertAtCursor('abcdef', 2, 4, '{{x}}'), A.insertAtCursor('abc', undefined, undefined, 'Z'),
        A.insertAtCursor('abc', 99, 1, 'Z'), A.insertAtCursor(null, 0, 0, 'Z')],
  diff: A.diffConfig(saved, draft, keys),
  diff0: A.diffConfig(saved, JSON.parse(JSON.stringify(saved)), {text: {input: '   ', clear: false}}),
  payload: A.buildPayload(draft, keys),
  pend: [A.pendingLabel(0), A.pendingLabel(1), A.pendingLabel(4)],
  feats: [A.featureOptions({text: ['Legenda', 'Teste de prompt'], image: ['Fotos'], transcribe: ['Legenda']}, ''),
          A.featureOptions({text: ['Legenda'], image: ['Fotos']}, 'image'), A.featureOptions(null, 'text')],
  bud: [A.budgetState({spent: 61.21, limit: 300, alert_at_pct: 80, alert_email: 'a@b.c', alert_value: 240}, true),
        A.budgetState({spent: 250, limit: 300, alert_at_pct: 80, alert_email: 'a@b.c'}, true),
        A.budgetState({spent: 330, limit: 300, alert_at_pct: 90, alert_email: 'a@b.c'}, false),
        A.budgetState({spent: 5, limit: 0, alert_at_pct: 80}, true)],
  scope: [A.usageScope({user: '', ai: '', feature: ''}, [], {from: '2026-09-12', to: '2026-10-11'}),
          A.usageScope({user: 'public', ai: 'image', feature: 'Fotos'}, [{id: 'public', label: 'Equipe'}], {from: '2026-10-05', to: '2026-10-11'})],
  ini: [A.initials('Administrador'), A.initials('Ana Silva'), A.initials(''), A.initials('equipe')],
  tabs: [A.tabFromPath('/admin/ia'), A.tabFromPath('/admin/ia/uso'), A.tabFromPath('/admin/ia/uso/'), A.tabFromPath('/x')],
  free: [A.isFreeProvider({transcribe: [{id: 'whisper-local', default_price: 0}, {id: 'openai', default_price: 0.035}]}, 'transcribe', 'whisper-local'),
         A.isFreeProvider({transcribe: [{id: 'openai', default_price: 0.035}]}, 'transcribe', 'openai'),
         A.isFreeProvider({}, 'transcribe', 'whisper-local'), A.isFreeProvider({}, 'text', 'whisper-local')],
};
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def puro():
    if shutil.which("node") is None:
        pytest.skip("node não instalado")
    r = subprocess.run(["node", "-e", _NODE, _JS], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


NB = " "


def test_formatacao_brl_e_numeros(puro):
    assert puro["brl"] == [f"R${NB}0,00", f"R${NB}1.234,50", f"R${NB}0,00", f"R${NB}0,04"]
    assert puro["int"] == "12.346"
    assert puro["tok"] == ["850", "12 mil", "1,5 mi"]


def test_escala_do_eixo_arredondada(puro):
    maxs = [s["max"] for s in puro["scale"]]
    assert maxs == [2, 8, 10, 20, 30, 50, 60, 100, 150, 250, 300, 1000]
    for s in puro["scale"]:
        assert s["mid"] == s["max"] / 2 and s["max"] % s["step"] == 0


def test_rotulos_de_data_por_periodo(puro):
    assert puro["l7"] == ["seg 5", "ter 6", "qua 7", "qui 8", "sex 9", "sáb 10", "dom 11"]
    com = [i for i, x in enumerate(puro["l30"]) if x]
    assert com == [4, 9, 14, 19, 24, 29] and puro["l30"][29] == "11/10"
    com90 = [i for i, x in enumerate(puro["l90"]) if x]
    assert com90 == [0, 2, 4, 6, 8, 10, 12] and puro["l90"][12] == "12 de set"
    assert puro["lfb"] == "S40"


def test_rotulos_das_linhas_e_tooltip(puro):
    assert puro["rowDay"] == "sáb, 10 de out"
    assert puro["rowWeek"] == "12 de set – 18 de set"
    assert puro["rowWeekCut"] == "06 de out – 11 de out"     # semana não passa do fim do período
    assert puro["rowFb"] == "Semana 40"
    assert puro["tip"] == "sex, 09 de out: 25 usos (Texto 23, Imagens 2)"
    assert puro["tipAi"] == "sex, 09 de out: 1 uso (Texto 1)"
    assert puro["tipWeek"].startswith("Semana de 12 de set a 18 de set: 1 uso")


def test_variaveis(puro):
    v = puro["vars"]
    assert [x["name"] for x in v] == ["tom", "idioma", "x", "formato"]
    assert v[0]["tag"] == "{{tom}}" and v[0]["help"] == "Tom escolhido no editor" and v[2]["help"] == "ajuda"
    assert puro["unk"] == ["{{foo}}"]
    assert puro["unk0"] == []


def test_inserir_no_cursor(puro):
    a, b, c, d = puro["ins"]
    assert a == {"value": "ab{{x}}ef", "caret": 7}
    assert b == {"value": "abcZ", "caret": 4}
    assert c == {"value": "abcZ", "caret": 4}
    assert d == {"value": "Z", "caret": 1}


def test_diff_de_alteracoes_e_payload(puro):
    # preço "0.2" (string do input) == 0.2 não conta; chave em branco não conta
    assert sorted(puro["diff"]) == ["budget.monthly_limit", "image.key", "text.key", "text.model"]
    assert puro["diff0"] == []
    p = puro["payload"]
    assert p["text"]["key"] == ""                 # apagar = ""
    assert p["image"]["key"] == "sk-nova"         # texto = grava (sem espaços)
    assert "key" not in p["transcribe"]           # ausente = mantém
    assert p["text"]["model"] == "m2" and p["budget"]["monthly_limit"] == 500
    assert set(p) == {"text", "image", "transcribe", "budget"}
    assert set(p["text"]) == {"provider", "model", "price", "key_source", "script_prompt", "caption_prompt", "key"}
    assert p["text"]["key_source"] == ""          # sem origem emprestada = chave própria
    assert set(p["transcribe"]) == {"provider", "model", "price", "url"}
    assert set(p["budget"]) == {"monthly_limit", "alert_at_pct", "alert_email"}
    assert puro["pend"] == ["Nada para salvar", "1 alteração não salva", "4 alterações não salvas"]


def test_recursos_dependem_da_ia(puro):
    assert puro["feats"] == [["Legenda", "Teste de prompt", "Fotos"], ["Fotos"], []]


def test_limite_do_mes(puro):
    ok, alerta, estouro, sem = puro["bud"]
    assert ok["level"] == "ok" and ok["alertLeft"] == 80 and round(ok["width"], 1) == 20.4
    assert ok["status"] == f"20% usado. Aviso para a@b.c ao chegar em 80% (R${NB}240,00)."
    assert alerta["level"] == "alert" and alerta["status"] == "Passou de 80% — aviso enviado para a@b.c."
    assert estouro["level"] == "over" and estouro["width"] == 100
    assert "sem SMTP" in estouro["status"]
    assert sem["level"] == "ok" and sem["status"].startswith("Sem limite definido")


def test_escopo_iniciais_rotas_e_provedor_gratis(puro):
    assert puro["scope"][0] == "Mostrando: Todas as pessoas · todas as IAs · 12 de set a 11 de out"
    assert puro["scope"][1] == "Mostrando: Equipe · IA de imagens · Fotos · 05 de out a 11 de out"
    assert puro["ini"] == ["AD", "AS", "?", "EQ"]
    assert puro["tabs"] == ["cfg", "uso", "uso", "cfg"]
    assert puro["free"] == [True, False, True, False]
