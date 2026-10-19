"""Infinite Model na IA de texto (Carrosséis, Biblioteca de conhecimento…): mesmo SDK da Anthropic
em outro endereço, sem saída estruturada nem fallback. Cliente simulado, sem rede."""
import os
import sys
import types

import pytest
from pydantic import BaseModel

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from carousel import aiconfig, llm  # noqa: E402
from carousel.providers import text  # noqa: E402


class Saida(BaseModel):
    titulo: str
    tags: list[str]


def _resp(txt, stop="end_turn"):
    return types.SimpleNamespace(
        stop_reason=stop, usage=types.SimpleNamespace(input_tokens=10, output_tokens=5),
        content=[types.SimpleNamespace(type="thinking", thinking="..."), types.SimpleNamespace(type="text", text=txt)])


class Cli:
    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.chamadas = []
        self.messages = self

    def create(self, **kw):
        self.chamadas.append(kw)
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_fabrica_e_catalogo():
    p = text.get("infinitemodel", "sk-" + "a" * 40, None)
    assert isinstance(p, text.InfiniteModelText) and p.model == "claude-sonnet-5"
    assert p.base_url == "https://api.infinitemodel.app" and p.fallback_supported is False
    info = aiconfig.provider_info("text", "infinitemodel")
    assert info and "claude-opus-5[1m]" in info["models"]
    assert aiconfig.env_key_name("text", "infinitemodel") == "INFINITEMODEL_API_KEY"


def test_parse_pede_json_por_instrucao_e_valida_aqui():
    c = Cli([_resp('```json\n{"titulo": "Oi", "tags": ["a"]}\n```')])
    p = text.InfiniteModelText(key="sk-" + "a" * 40, model="claude-opus-5[1m]", client=c)
    obj, usage = p.parse("Sistema.", [{"type": "text", "text": "x"}], Saida, effort="medium")
    assert obj == Saida(titulo="Oi", tags=["a"]) and usage == {"input_tokens": 10, "output_tokens": 5}
    kw = c.chamadas[0]
    assert "output_format" not in kw and "fallbacks" not in kw and "betas" not in kw
    assert kw["output_config"] == {"effort": "high"}           # medium não está na lista do provedor
    assert kw["model"] == "claude-opus-5[1m]" and "JSON Schema" in kw["system"] and '"titulo"' in kw["system"]


def test_json_invalido_pede_de_novo_uma_vez_e_depois_desiste():
    c = Cli([_resp("titulo: Oi"), _resp('{"titulo": "Oi", "tags": []}')])
    obj, usage = text.InfiniteModelText(key="sk-" + "a" * 40, client=c).parse("S", [], Saida)
    assert obj.titulo == "Oi" and usage["output_tokens"] == 10
    assert c.chamadas[1]["messages"][-1]["role"] == "user" and "JSON" in c.chamadas[1]["messages"][-1]["content"]
    c = Cli([_resp("nada"), _resp("nada de novo")])
    with pytest.raises(llm.LLMBadOutput):
        text.InfiniteModelText(key="sk-" + "a" * 40, client=c).parse("S", [], Saida)


def test_resposta_cortada_tenta_com_mais_espaco():
    c = Cli([_resp('{"titulo": "O', stop="max_tokens"), _resp('{"titulo": "Ok", "tags": []}')])
    obj, _ = text.InfiniteModelText(key="sk-" + "a" * 40, client=c).parse("S", [], Saida, max_tokens=8000)
    assert obj.titulo == "Ok" and c.chamadas[1]["max_tokens"] == 32000


def test_erros_do_provedor_viram_mensagens_claras_sem_vazar_a_chave():
    k = "sk-" + "s" * 40
    err = text.map_infinite_error(type("E", (Exception,), {"body": {"error": {"type": "ip_not_allowed"}}, "status_code": 403})())
    assert isinstance(err, llm.LLMAuthError) and "IP" in str(err)
    err = text.map_infinite_error(type("E", (Exception,), {"body": {"error": {"type": "inactive_plan"}}})())
    assert "plano" in str(err)
    assert k not in llm.sanitize(f"falhou com {k}") and "sk-ant" not in llm.sanitize("x sk-ant-abc123")
    with pytest.raises(llm.NaoConfigurado, match="Infinite Model"):
        text.InfiniteModelText(key=None).parse("S", [], Saida)


def test_complete_junta_so_o_texto_e_ignora_o_bloco_de_pensamento():
    c = Cli([_resp("[1, 2]")])
    txt, _ = text.InfiniteModelText(key="sk-" + "a" * 40, client=c).complete("S", [{"type": "text", "text": "x"}])
    assert txt == "[1, 2]"


def test_admin_salva_modelo_com_colchetes():
    aiconfig.set_base_dir(None)
    import tempfile
    d = tempfile.mkdtemp()
    aiconfig.set_base_dir(d)
    try:
        aiconfig.save({"text": {"provider": "infinitemodel", "model": "claude-fable-5-1[1m]"}}, "admin")
        assert aiconfig.get()["text"]["model"] == "claude-fable-5-1[1m]"
        assert aiconfig.public_view()["text"]["provider"] == "infinitemodel"
    finally:
        aiconfig.set_base_dir(None)
