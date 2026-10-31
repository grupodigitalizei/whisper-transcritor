"""Tela "Novo carrossel" (v2, bloco D): análise estática + funções puras rodando em Node (sem navegador)."""
import json
import os
import re
import shutil
import subprocess

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_JS = os.path.join(_ROOT, "static", "carousel-criar.js")
_NODE = shutil.which("node") is not None


def _ler(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _sem_comentarios(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", src)


# ── estáticos ────────────────────────────────────────────────────────────────
def test_registra_modulo_com_contrato():
    js = _ler("static/carousel-criar.js")
    assert "CarCore.register('criar'" in js
    for fn in ("mount", "unmount", "canLeave"):
        assert re.search(rf"register\('criar',\s*\{{[^}}]*\b{fn}\b", js), fn


def test_sem_innerhtml():
    js = _sem_comentarios(_ler("static/carousel-criar.js"))
    for proibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert proibido not in js


def test_textos_do_handoff():
    js = _ler("static/carousel-criar.js")
    for texto in ("Novo carrossel", "Conte a história de um jeito — a IA escreve e monta os slides.",
                  "De onde vem a história?", "Reel ou post", "Arquivo do Reel", "Gravar agora",
                  "Roteiro ou notas", "Até 10", "Link do Reel ou carrossel",
                  "Cole um link do Instagram ou escolha outra fonte.", "Escreva pelo menos uma frase.",
                  "MP4, MOV ou WEBM · clique ou arraste até aqui", "PNG, JPG ou WEBP · até 10 fotos, uma por slide",
                  "Gravar áudio da história", "Toque no quadrado para parar",
                  "Roteiro, transcrição ou anotações", "Adicionar anotações (opcional)",
                  "Como deve ficar?", "Estilo visual", "Formato", "Imagens", "Quadros do vídeo", "Fotos por IA",
                  "Minhas fotos", "Só texto", "Disponível quando a fonte é link ou vídeo",
                  "ainda não foi ativada pelo administrador",
                  "Quem assina", "Gerenciar identidades", "Transcrição (avançado)", "Modelo do Whisper",
                  "Idioma do áudio", "Criar carrossel", "Prévia",
                  "Montando seu carrossel…", "Lendo o conteúdo", "Escrevendo os slides",
                  "Montando as imagens", "Revisando o texto", "Leva cerca de um minuto. Pode continuar em outra aba.",
                  "Cancelar criação", "Permissão do microfone negada"):
        assert texto in js, texto


def test_radiogroups_e_acessibilidade():
    js = _ler("static/carousel-criar.js")
    assert "setAttribute('role', 'radiogroup')" in js and "setAttribute('role', 'radio')" in js
    assert "'aria-checked'" in js
    for tecla in ("ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp", "Home", "End"):
        assert tecla in js, tecla
    for nome in ("'Fonte do conteúdo'", "'Estilo visual'", "'Formato'", "'Imagens'", "'Identidade'"):
        assert nome in js, nome
    assert "aria-describedby" in js and "aria-invalid" in js
    assert "'aria-pressed'" in js                    # botão de gravar
    assert "aria-current', 'step'" in js             # passo atual do modal


def test_fluxo_do_job_e_api():
    js = _ler("static/carousel-criar.js")
    assert "'/job/' + encodeURIComponent(job.id)" in js and "/cancel" in js
    assert "POLL_MS = 1000" in js
    assert "switchCarouselView('editor', { id: cid })" in js
    assert "carModal(" in js and "carConfirm(" in js
    assert "carApi('', { method: 'POST', form: buildFormData(S) })" in js
    assert "CarIdentities.open(" in js and "CarIdentities.list()" in js
    assert ".mountScaled(" in js


def test_css_criar():
    css = _ler("static/car-criar.css")
    assert "/* ═══ NOVO CARROSSEL ═══ */" in css and "/* ═══ IDENTIDADES (modal) ═══ */" in css
    assert re.search(r"\.cvc\s*\{[^}]*grid-template-columns: minmax\(0, 1fr\) 300px", css)
    assert re.search(r"@media \(max-width: 1099px\)\s*\{[^}]*grid-template-columns: minmax\(0, 1fr\)[^}]*\}\s*\.cvc-aside \{ display: none; \}", css)
    assert re.search(r"\.cvc-aside\s*\{[^}]*position: sticky", css)
    assert re.search(r"\.cvc-styles\s*\{[^}]*minmax\(96px, 1fr\)", css)
    assert re.search(r"\.cvc-rec-btn\s*\{[^}]*width: 52px; height: 52px[^}]*var\(--cv-danger\)", css)
    assert "@media (max-width: 720px)" in css
    # nenhuma fonte abaixo de 10.5px
    assert not re.search(r"font-size:\s*(?:[0-9]|10)(?:\.\d+)?px", css.replace("10.5px", ""))
    # cor literal só #fff em cima de vermelho/escuro
    assert set(re.findall(r"#[0-9a-fA-F]{3,8}\b", css)) <= {"#fff"}


# ── funções puras em Node ────────────────────────────────────────────────────
def _node(expr_js):
    js = (f"const P = require({json.dumps(_JS)});\n"
          "class FD { constructor(){this.e=[];} append(k,v,n){this.e.push([k, typeof v==='string'?v:'file:'+(n||v.name||'blob')]);} }\n"
          f"{expr_js}")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_node_check():
    r = subprocess.run(["node", "--check", _JS], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_formatacao():
    o = _node("console.log(JSON.stringify([P.formatClock(0),P.formatClock(75),P.formatClock(3725),P.formatSize(500),"
              "P.formatSize(1536),P.formatSize(5*1024*1024)]))")
    assert o == ["00:00", "01:15", "1:02:05", "500 B", "1,5 KB", "5 MB"]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_validacao_por_fonte():
    o = _node("""
const f = {name:'a.png', type:'image/png', size:10};
console.log(JSON.stringify([
 P.validate({source:'link', url:'instagram.com/reel/1'}),
 P.validate({source:'link', url:' https://www.instagram.com/reel/1 '}).ok,
 P.validate({source:'link', url:'ftp://x'}).ok,
 P.validate({source:'text', text:'   '}),
 P.validate({source:'text', text:'oi'}).ok,
 P.validate({source:'video'}).field, P.validate({source:'video', video:{}}).ok,
 P.validate({source:'audio'}).field, P.validate({source:'audio', audio:{}}).ok,
 P.validate({source:'photos', photos:[]}).field, P.validate({source:'photos', photos:[{file:f}]}).ok,
]))""")
    assert o[0] == {"ok": False, "field": "link", "error": "Cole um link do Instagram ou escolha outra fonte."}
    assert o[1] is True and o[2] is False
    assert o[3] == {"ok": False, "field": "text", "error": "Escreva pelo menos uma frase."}
    assert o[4:] == [True, "video", True, "audio", True, "photos", True]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_validacao_de_arquivos():
    o = _node("""
const mk=(t,s,n)=>({name:n||'f',type:t,size:s});
console.log(JSON.stringify([
 P.validatePhoto(mk('image/jpeg',100),0,10).ok,
 P.validatePhoto(mk('image/gif',100,'x.gif'),0,10),
 P.validatePhoto(mk('image/png',26*1024*1024,'big.png'),0,10),
 P.validatePhoto(mk('image/png',1),10,10),
 P.validatePhoto(mk('',1,'foto.WEBP'),0,10).ok,
 P.validateVideo(mk('video/mp4',1,'a.mp4')).ok, P.validateVideo(mk('',1,'a.MOV')).ok,
 P.validateVideo(mk('video/x-matroska',1,'a.mkv')),
]))""")
    assert o[0] is True
    assert o[1]["ok"] is False and "x.gif" in o[1]["error"] and "PNG, JPG ou WEBP" in o[1]["error"]
    assert o[2]["ok"] is False and "25 MB" in o[2]["error"]
    assert o[3] == {"ok": False, "error": "No máximo 10 fotos."}
    assert o[4] is True and o[5] is True and o[6] is True
    assert o[7]["ok"] is False and "MP4, MOV ou WEBM" in o[7]["error"]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_formdata_so_com_a_fonte_escolhida():
    o = _node("""
const photo = n => ({file:{name:n,type:'image/png',size:1}});
const base = {url:' https://i.com/reel/x ', text:'Minha história', video:{name:'v.mp4'},
  audio:{type:'audio/webm', size:5}, photos:[photo('a.png'),photo('b.png')], notes:' citar a fonte ',
  style:'viral', format:'9:16', imageSource:'manual', identityId:'id1', whisperModel:'small', lang:'en'};
const link = P.buildFormData(Object.assign({}, base, {source:'link'}), FD).e;
const photos = P.buildFormData(Object.assign({}, base, {source:'photos'}), FD).e;
const text = P.buildFormData(Object.assign({}, base, {source:'text', identityId:null, imageSource:'none'}), FD).e;
const audio = P.buildFormData(Object.assign({}, base, {source:'audio'}), FD).e;
console.log(JSON.stringify({link, photos, text, audio}))""")
    cfg = [["style", "viral"], ["format", "9:16"], ["image_source", "manual"], ["identity_id", "id1"],
           ["whisper_model", "small"], ["whisper_language", "en"], ["language", "pt-BR"]]
    assert o["link"] == [["source_type", "link"], ["reel_url", "https://i.com/reel/x"],
                         ["notes", "citar a fonte"]] + cfg
    assert o["photos"] == [["source_type", "photos"], ["photos", "file:a.png"], ["photos", "file:b.png"],
                           ["notes", "citar a fonte"]] + cfg
    # Texto: sem anotações (o handoff não mostra o campo) e sem identity_id quando não há
    assert o["text"] == [["source_type", "text"], ["text", "Minha história"], ["style", "viral"], ["format", "9:16"],
                         ["image_source", "none"], ["whisper_model", "small"], ["whisper_language", "en"],
                         ["language", "pt-BR"]]
    assert o["audio"][:2] == [["source_type", "audio"], ["audio", "file:audio.webm"]]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_imagens_e_privacidade():
    o = _node("""
const cfgOk = {ai_status:{text:{ok:true, provider_label:'Anthropic'}, image:{ok:true, provider_label:'Gamma'}}};
const cfgSem = {ai_status:{text:{ok:true, provider_label:'OpenAI'}, image:{ok:false, provider_label:'Ideogram'}}};
console.log(JSON.stringify({
  print: ['link','video','audio','text','photos'].map(s => P.imageAllowed('print', s, true)),
  ai: [P.imageAllowed('ai','text',true), P.imageAllowed('ai','text',false), P.imageAllowed('manual','audio',false)],
  forSrc: [P.imageForSource('photos','none',true), P.imageForSource('video','none',true),
           P.imageForSource('audio','print',true), P.imageForSource('audio','print',false),
           P.imageForSource('text','ai',false), P.imageForSource('text','manual',true)],
  okAus: [P.aiOk({}, 'image'), P.aiOk(cfgSem, 'image'), P.aiOk(cfgSem, 'text')],
  p1: P.privacyText(cfgOk, 'ai'), p2: P.privacyText(cfgOk, 'none'), p3: P.privacyText(cfgSem, 'print'),
  p4: P.privacyText({}, 'ai'),
  why: [P.imageDisabledReason('ai', true), P.imageDisabledReason('ai', false), P.imageDisabledReason('print', false)],
}))""")
    assert o["print"] == [True, True, False, False, False]
    assert o["ai"] == [True, False, True]
    assert o["forSrc"] == ["manual", "print", "ai", "none", "none", "manual"]
    assert o["okAus"] == [True, False, True]
    assert o["p1"] == "O conteúdo é enviado à Anthropic para escrever os slides e a descrição das fotos à Gamma."
    assert o["p2"] == "O conteúdo é enviado à Anthropic para escrever os slides."
    assert o["p3"] == "O conteúdo é enviado à OpenAI para escrever os slides."
    assert "IA de texto configurada" in o["p4"] and "IA de imagens configurada" in o["p4"]
    assert "Configurar IA" in o["why"][0]
    assert o["why"][1] == "A geração de imagens ainda não foi ativada pelo administrador."
    assert o["why"][2] == "Disponível quando a fonte é link ou vídeo"


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_passos_do_modal():
    o = _node("""
const st = (a) => [['ler',a[0]],['preparar',a[1]],['roteiro',a[2]],['salvar',a[3]],['abrir',a[4]]].map(([key,state]) => ({key,state}));
const f = (s) => s.map(x => x.state).join(',');
console.log(JSON.stringify({
  ini: f(P.mapSteps([], 'running')),
  ler: f(P.mapSteps(st(['done','active','pending','pending','pending']), 'running')),
  rot: f(P.mapSteps(st(['done','done','active','pending','pending']), 'running')),
  pulou: f(P.mapSteps(st(['done','skipped','done','active','pending']), 'running')),
  erro: f(P.mapSteps(st(['done','done','error','pending','pending']), 'error')),
  canc: f(P.mapSteps(st(['done','cancelled','pending','pending','pending']), 'cancelled')),
  fim: f(P.mapSteps(st(['done','done','done','done','active']), 'done')),
  labels: P.mapSteps([], 'running').map(x => x.label),
}))""")
    assert o["ini"] == "active,pending,pending,pending"
    assert o["ler"] == "active,pending,pending,pending"
    assert o["rot"] == "done,active,pending,pending"
    assert o["pulou"] == "done,done,active,pending"
    assert o["erro"] == "done,error,pending,pending"
    assert o["canc"] == "error,pending,pending,pending"
    assert o["fim"] == "done,done,done,done"
    assert o["labels"] == ["Lendo o conteúdo", "Escrevendo os slides", "Montando as imagens", "Revisando o texto"]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_gravacao_e_textos():
    o = _node("""
let s='idle'; const seq=[];
for (const ev of ['start','granted','stop','start','denied']) { s=P.recNext(s,ev); seq.push(s); }
console.log(JSON.stringify({seq, ign:P.recNext('idle','stop'),
  neg:P.recErrorMessage({name:'NotAllowedError'}), semMic:P.recErrorMessage({name:'NotFoundError'}),
  mp4:P.audioFilename('audio/mp4'), webm:P.audioFilename('audio/webm'),
  t0:P.recTexts('idle',0), t1:P.recTexts('recording',75), t2:P.recTexts('recorded',12),
  adv:P.advSummary('turbo','auto'), wh:P.whisperOptions(['turbo','small','tiny']).map(x=>x.value),
  whAll:P.whisperOptions([]).length}))""")
    assert o["seq"] == ["requesting", "recording", "recorded", "requesting", "idle"]
    assert o["ign"] == "idle"
    assert "Permissão do microfone negada" in o["neg"]
    assert "microfone" in o["semMic"]
    assert (o["mp4"], o["webm"]) == ("audio.m4a", "audio.webm")
    assert o["t0"]["title"] == "Gravar áudio da história"
    assert o["t1"] == {"title": "Gravando… 01:15", "sub": "Toque no quadrado para parar", "aria": "Parar gravação"}
    assert o["t2"]["title"] == "Áudio gravado · 00:12" and o["t2"]["sub"] == "Toque para gravar de novo"
    assert o["adv"] == "turbo · Detectar"
    assert o["wh"] == ["turbo", "small"] and o["whAll"] == 6  # turbo, mlx-turbo, large-v3, medium, small, base
