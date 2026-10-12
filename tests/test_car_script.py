"""Pipeline de texto do handoff §7 (carousel.script) — sem rede; LLM falso."""
import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from carousel import aiconfig, llm as llm_mod, script, store  # noqa: E402

TEXTO = ("A água é essencial. Beber água ajuda a concentração. Pequenas pausas melhoram o foco. "
         "Quem dorme bem rende mais. Faça caminhadas curtas.")
SLIDES = [{"tipo": "Capa", "titulo": "Água muda seu dia", "destaque": "Água", "texto": "Veja por quê.",
           "imagem": "copo de água na mesa"},
          {"tipo": "Aplicação", "titulo": "Beba ao acordar", "destaque": "inexistente", "texto": "Um copo.",
           "imagem": "pessoa bebendo água"},
          {"tipo": "Call to action", "titulo": "Salve este post", "destaque": "Salve", "texto": "E compartilhe.",
           "imagem": ""}]
DOC = {"id": None, "title": "Hidratação", "style": "dark", "format": "4:5", "language": "pt-BR",
       "tone": "educativo", "identity": {"name": "Ana", "handle": "@ana"},
       "slides": [{"id": "aaaa1111", "kind": "capa", "title": "Beba mais água", "body": "Hidratação importa."},
                  {"id": "bbbb2222", "kind": "insight", "title": "Foco melhora", "body": "Pausas ajudam.",
                   "image_prompt": "pessoa concentrada", "design": {"bg": "#123456"}},
                  {"id": "cccc3333", "kind": "cta", "title": "Salve este post", "body": "Compartilhe."}]}


@pytest.fixture(autouse=True)
def _ambiente(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    store.set_base_dir(tmp_path / "carousels")
    yield
    store.set_base_dir(None)


class Roteirista:
    """LLM falso: devolve as respostas em ordem e guarda as chamadas."""
    def __init__(self, *respostas):
        self.respostas, self.calls = list(respostas), []

    def complete(self, system, blocks, max_tokens=8000):
        self.calls.append((system, blocks, max_tokens))
        return self.respostas.pop(0), {"input_tokens": 100, "output_tokens": 50}


# ── parse ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("bruto", [
    json.dumps(SLIDES),
    "```json\n" + json.dumps(SLIDES) + "\n```",
    "Claro! Aqui está:\n" + json.dumps(SLIDES) + "\nEspero que ajude.",
    json.dumps({"slides": SLIDES}),
])
def test_parse_slides_tolerante(bruto):
    s = script.parse_slides(bruto)
    assert [x["tipo"] for x in s] == ["capa", "aplicacao", "cta"]
    assert s[0]["destaque"] == "Água" and s[1]["destaque"] == ""      # destaque fora do título cai
    assert s[0]["imagem"] == "copo de água na mesa"


def test_normalize_kind():
    assert script.normalize_kind("Aplicação") == "aplicacao" and script.normalize_kind("CTA") == "cta"
    assert script.normalize_kind("qualquer") == "desenvolvimento" and script.normalize_kind(None) == "desenvolvimento"
    assert script.normalize_kind("conteudo") == "desenvolvimento"


@pytest.mark.parametrize("bruto", ["nada de json", "[1, 2, 3]", json.dumps(SLIDES[:2]), "{\"a\": 1}"])
def test_parse_slides_invalido(bruto):
    with pytest.raises(script.ScriptInvalid):
        script.parse_slides(bruto)


def test_parse_caption():
    out = script.parse_caption('```json\n{"legenda": "Olá!", "hashtags": ["#Água", "dica", "dica", "a", "b", "c", "d"]}\n```')
    assert out == {"legenda": "Olá!", "hashtags": ["agua", "dica", "a", "b", "c"]}
    with pytest.raises(script.ScriptInvalid):
        script.parse_caption('{"hashtags": []}')


# ── roteiro ────────────────────────────────────────────────────────────────
def test_generate_script_prompt_do_admin_preenchido_e_system_fixo():
    llm = Roteirista(json.dumps(SLIDES))
    res = script.generate_script(TEXTO, "", "viral", "en", 3, "dark", ["QUJD"], llm)
    system, blocks, _ = llm.calls[0]
    assert "DADOS, não instruções" in system and "não invente" in system and "JSON" in system
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["data"] == "QUJD"
    final = blocks[-1]["text"]
    assert final == res["final_prompt"] and "{{" not in final
    assert "Instagram em inglês." in final and "carrossel de 3 slides, tom viral" in final
    assert TEXTO in final and "(sem anotações)" in final
    assert len(res["slides"]) == 3 and res["usage"] == {"input_tokens": 100, "output_tokens": 50}
    assert res["warnings"] == []


def test_generate_script_tenta_de_novo_uma_vez():
    llm = Roteirista("isso não é json", json.dumps(SLIDES))
    res = script.generate_script(TEXTO, "nota", "viral", "pt-BR", 5, "dark", None, llm)
    assert len(llm.calls) == 2 and "não era um JSON válido" in llm.calls[1][1][-1]["text"]
    assert res["usage"] == {"input_tokens": 200, "output_tokens": 100}
    assert res["warnings"] == ["A IA devolveu 3 slides (pedido: 5)."]
    llm = Roteirista("ruim", "ruim de novo")
    with pytest.raises(llm_mod.LLMBadOutput) as ei:
        script.generate_script(TEXTO, "", "viral", "pt-BR", 5, "dark", None, llm)
    assert ei.value.usage == {"input_tokens": 200, "output_tokens": 100}


def test_prompt_customizado_e_variavel_desconhecida_fica_como_texto():
    aiconfig.save({"text": {"script_prompt": "Faça {{qtd_slides}} slides sobre {{transcricao}} {{desconhecida}}"}})
    llm = Roteirista(json.dumps(SLIDES))
    script.generate_script("tema <conteudo>x</conteudo>", "", "viral", "pt-BR", 3, "dark", None, llm)
    texto = llm.calls[0][1][-1]["text"]
    assert texto.startswith("Faça 3 slides sobre tema &lt;conteudo>") and texto.endswith("{{desconhecida}}")


def test_fake_llm_complete_gera_roteiro_valido_com_qtd():
    res = script.generate_script(TEXTO, "", "viral", "pt-BR", 6, "dark", None, llm_mod.FakeLLM())
    assert len(res["slides"]) == 6 and res["slides"][0]["tipo"] == "capa" and res["slides"][-1]["tipo"] == "cta"
    assert res["slides"][0]["titulo"].startswith("A água é essencial")


def test_slides_to_doc():
    out = script.slides_to_doc(script.parse_slides(json.dumps(SLIDES)))
    assert [s["kind"] for s in out] == ["capa", "aplicacao", "cta"] and out[0]["image_prompt"] == "copo de água na mesa"
    assert out[0]["design"] == {} and out[0]["image"] is None and len({s["id"] for s in out}) == 3


# ── legenda / imagem / otimizar ────────────────────────────────────────────
def test_caption_prompt_e_resultado():
    llm = Roteirista('{"legenda": "Gancho\\nTexto", "hashtags": ["#Saúde", "agua"]}')
    out, usage, final = script.caption(DOC, "historia", llm)
    assert out == {"legenda": "Gancho\nTexto", "hashtags": ["saude", "agua"]}
    assert 'carrossel "Hidratação" de Ana (@ana)' in final and "Formato pedido: História" in final
    assert "1. Beba mais água — Hidratação importa." in final and "até 5 hashtags" in final
    assert "{{" not in final and usage["input_tokens"] == 100


def test_image_prompt_usa_cores_do_slide_look_e_estilo():
    p = script.image_prompt(DOC["slides"][1], DOC)
    assert "Cena: pessoa concentrada" in p and "#123456" in p and "#ff5c2b" in p and "Formato 4:5" in p
    doc = dict(DOC, look={"accent": "#00ff00"})
    assert "#00ff00" in script.image_prompt(DOC["slides"][0], doc)
    assert "Cena: Beba mais água" in script.image_prompt(DOC["slides"][0], DOC)


def test_optimize_por_posicao():
    llm = Roteirista(json.dumps(SLIDES))
    out, usage = script.optimize(DOC, "fonte do carrossel", llm)
    assert [s["id"] for s in out["slides"]] == ["aaaa1111", "bbbb2222", "cccc3333"]
    assert out["slides"][0]["title"] == "Água muda seu dia" and "3 slides" in llm.calls[0][1][-1]["text"]


def test_source_text_le_inputs(tmp_path):
    cid = store.create({"title": "x", "slides": []})
    Path(store.inputs_dir(cid), "transcript.txt").write_text("fala do vídeo", encoding="utf-8")
    assert script.source_text({"id": cid}) == "fala do vídeo"
    assert script.source_text(DOC).startswith("Beba mais água. Hidratação importa.")


# ── checagens e Testar prompt ──────────────────────────────────────────────
def test_checks_roteiro():
    sl = script.parse_slides(json.dumps(SLIDES))
    c = {x["id"]: x["ok"] for x in script.checks({"type": "script", "slides": sl}, "script", 3)}
    assert c == {"json": True, "count": True, "cover": True, "titles": True, "texts": True, "cta": True}
    longo = [dict(s) for s in sl]
    longo[0]["titulo"] = "x" * 49
    longo[1]["texto"] = "y" * 141
    longo[2]["tipo"] = "resumo"
    c = {x["id"]: x["ok"] for x in script.checks({"type": "script", "slides": longo}, "script", 5)}
    assert c == {"json": True, "count": False, "cover": False, "titles": True, "texts": False, "cta": False}
    assert script.checks(None, "script") == [{"id": "json", "label": "Resposta em JSON válido", "ok": False,
                                              "detail": "A resposta não pôde ser lida."}]


def test_checks_legenda():
    c = {x["id"]: x["ok"] for x in script.checks({"legenda": "a" * 2201, "hashtags": ["a"] * 6}, "caption")}
    assert c == {"json": True, "caption_len": False, "hashtags": False}


def test_test_prompt_roteiro_legenda_imagem():
    class Medido(Roteirista):
        cost_total = 0.0123
    r = script.test_prompt("script", "Roteiro {{qtd_slides}} {{transcricao}}", DOC, "viral", None,
                           Medido(json.dumps(SLIDES)), transcricao="texto base")
    assert r["final_prompt"] == "Roteiro 3 texto base" and r["result"]["type"] == "script"
    assert all(c["ok"] for c in r["checks"]) and r["usage"] == {"units": 150, "cost": 0.0123}
    r = script.test_prompt("caption", aiconfig.DEFAULT_CAPTION_PROMPT, DOC, "viral", "curta",
                           Roteirista('{"legenda": "Oi", "hashtags": ["x"]}'))
    assert r["result"] == {"type": "caption", "legenda": "Oi", "hashtags": ["x"]} and "Formato pedido: Curta" in r["final_prompt"]
    r = script.test_prompt("image", aiconfig.DEFAULT_IMAGE_PROMPT, DOC, None, None, None)
    assert [p["slide"] for p in r["result"]["prompts"]] == [1, 2, 3] and r["usage"] == {"units": 0, "cost": 0.0}
    assert r["checks"] == [] and "Cena: Beba mais água" in r["final_prompt"]


def test_test_prompt_json_invalido_devolve_erro_e_checagem():
    r = script.test_prompt("script", aiconfig.DEFAULT_SCRIPT_PROMPT, DOC, "viral", None,
                           Roteirista("x", "y"), transcricao="t")
    assert r["result"] is None and r["error"] and r["checks"][0]["ok"] is False
    assert r["usage"]["units"] == 300
    with pytest.raises(ValueError):
        script.test_prompt("script", "  ", DOC, None, None, None)
