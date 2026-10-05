"""Tela Criar (E3): análise estática + funções puras rodando em Node (sem navegador)."""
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


def test_textos_obrigatorios_da_tela():
    js = _ler("static/carousel-criar.js")
    for texto in ("Gravar áudio da história", "Escolher até", "Vídeo do Reel", "Conteúdo falado / anotações",
                  "Identidade nos slides", "Estilo visual", "Imagens do carrossel", "Formato",
                  "Modelo do Whisper", "Criar meu carrossel", "Cancelar criação",
                  "Voltar e tentar de novo", "Quadros do vídeo", "Só texto",
                  "Fotos geradas por IA (Gamma)", "Minhas fotos",
                  "IA não configurada — o carrossel será montado sem IA (modo manual).",
                  "O conteúdo é enviado à Anthropic (e, em fotos por IA, o prompt à Gamma).",
                  "car-identity", "decorridos", "Permissão do microfone negada"):
        assert texto in js, texto


def test_ia_so_com_gamma_e_fluxo_do_job():
    js = _ler("static/carousel-criar.js")
    assert "if (cfg.gamma) imgOpts.push" in js
    assert "'/job/' + encodeURIComponent(job.id)" in js and "/cancel" in js
    assert "POLL_MS = 1000" in js
    assert "switchCarouselView('editor', { id: cid })" in js
    assert "localStorage" in js and "try {" in js


def test_acessibilidade_basica():
    js = _ler("static/carousel-criar.js")
    assert "aria-describedby" in js and "aria-invalid" in js
    assert "'Enter'" in js and "' '" in js           # área de upload por teclado
    assert "role', 'button'" in js


def test_css_criar_no_fim_e_regras():
    css = _ler("static/carousel.css")
    assert "/* ═══ CRIAR ═══ */" in css and css.count("/* ═══ CRIAR ═══ */") == 1
    bloco = css.split("/* ═══ CRIAR ═══ */")[1]
    assert re.search(r"\.car-photo-rm\s*\{[^}]*width:\s*44px;\s*height:\s*44px", bloco)
    # nenhuma fonte abaixo de 12px
    assert not re.search(r"font-size:\s*(?:[0-9]|1[01])px", bloco)


# ── funções puras em Node ────────────────────────────────────────────────────
def _node(expr_js):
    js = f"const P = require({json.dumps(_JS)});\nclass FD {{ constructor(){{this.e=[];}} append(k,v,n){{this.e.push([k, typeof v==='string'?v:'file:'+(n||v.name||'blob')]);}} }}\n{expr_js}"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_formatacao():
    o = _node("console.log(JSON.stringify([P.formatClock(0),P.formatClock(75),P.formatClock(3725),P.formatSize(500),"
              "P.formatSize(1536),P.formatSize(5*1024*1024),P.formatElapsed(12.9),P.formatElapsed(-3)]))")
    assert o == ["0:00", "1:15", "1:02:05", "500 B", "1,5 KB", "5 MB", "12s decorridos", "0s decorridos"]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_validacao_exige_uma_entrada():
    o = _node("""
const f = {name:'a.png', type:'image/png', size:10};
console.log(JSON.stringify([
 P.validate({url:'',text:'  ',photos:[]}),
 P.validate({url:' https://x.com/reel/1 ',photos:[]}),
 P.validate({text:'oi',photos:[]}).ok,
 P.validate({photos:[{file:f}]}).ok,
 P.validate({audio:{}, photos:[]}).ok,
 P.validate({video:{}, photos:[]}).ok,
]))""")
    assert o[0] == {"ok": False, "error": "Envie ao menos um: link, vídeo, áudio, texto ou fotos."}
    assert o[1:] == [{"ok": True}, True, True, True, True]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_validacao_de_foto():
    o = _node("""
const mk=(t,s,n)=>({name:n||'f',type:t,size:s});
console.log(JSON.stringify([
 P.validatePhoto(mk('image/jpeg',100),0,10).ok,
 P.validatePhoto(mk('application/pdf',100,'x.pdf'),0,10),
 P.validatePhoto(mk('image/png',26*1024*1024,'big.png'),0,10),
 P.validatePhoto(mk('image/png',1),10,10),
]))""")
    assert o[0] is True
    assert o[1]["ok"] is False and "x.pdf" in o[1]["error"]
    assert o[2]["ok"] is False and "25 MB" in o[2]["error"]
    assert o[3] == {"ok": False, "error": "No máximo 10 fotos."}


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_formdata_do_estado():
    o = _node("""
const photo = n => ({file:{name:n,type:'image/png',size:1}});
const st = {url:' https://i.com/reel/x ', text:'Minha história', video:null,
  audio:{type:'audio/webm', size:5}, photos:[photo('a.png'),photo('b.png')], avatar:{name:'me.jpg'},
  name:' Ana ', handle:'@ana', style:'viral', format:'9:16', imageSource:'manual', whisperModel:'small', lang:'en'};
const out = P.buildFormData(st, FD).e;
const min = P.buildFormData({text:'só texto'}, FD).e;
console.log(JSON.stringify({out, min}))""")
    assert o["out"] == [
        ["reel_url", "https://i.com/reel/x"], ["text", "Minha história"],
        ["audio", "file:audio.webm"], ["photos", "file:a.png"], ["photos", "file:b.png"],
        ["avatar", "file:me.jpg"], ["name", "Ana"], ["handle", "@ana"],
        ["style", "viral"], ["format", "9:16"], ["image_source", "manual"],
        ["language", "en"], ["whisper_model", "small"], ["whisper_language", "en"]]
    assert o["min"] == [["text", "só texto"], ["style", "editorial"], ["format", "4:5"],
                        ["image_source", "print"], ["language", "pt-BR"],
                        ["whisper_model", "turbo"], ["whisper_language", "pt"]]


@pytest.mark.skipif(not _NODE, reason="node não instalado")
def test_estados_da_gravacao_e_mensagens():
    o = _node("""
let s='idle'; const seq=[];
for (const ev of ['start','granted','stop','start','denied']) { s=P.recNext(s,ev); seq.push(s); }
console.log(JSON.stringify({seq, ign:P.recNext('idle','stop'),
  neg:P.recErrorMessage({name:'NotAllowedError'}), semMic:P.recErrorMessage({name:'NotFoundError'}),
  mp4:P.audioFilename('audio/mp4'), webm:P.audioFilename('audio/webm'),
  marks:[P.stepMark('done',0),P.stepMark('active',1),P.stepMark('pending',2),P.stepMark('error',3)]}))""")
    assert o["seq"] == ["requesting", "recording", "recorded", "requesting", "idle"]
    assert o["ign"] == "idle"
    assert "Permissão do microfone negada" in o["neg"]
    assert "microfone" in o["semMic"]
    assert (o["mp4"], o["webm"]) == ("audio.m4a", "audio.webm")
    assert o["marks"] == ["✓", "•", "3", "!"]
