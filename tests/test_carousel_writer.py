"""Testes de carousel.writer — sem rede."""
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from carousel import llm as llm_mod, writer  # noqa: E402
from carousel.schema import Carousel, Roteiro, RoteiroInvalido, Slide  # noqa: E402

TEXTO = ("A rotina matinal muda o seu dia. Acordar cedo ajuda a pensar com calma. "
         "Beber água logo ao acordar hidrata o corpo. Movimentar-se dez minutos libera energia. "
         "Planejar o dia evita correria. Desligar o celular reduz a ansiedade. "
         "Ler algumas páginas treina o foco. Agradecer melhora o humor.")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.delenv("CARROSSEL_LLM", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


class Spy:
    """Registra as chamadas e devolve uma sequência de roteiros."""
    def __init__(self, *roteiros, usage=(10, 5)):
        self.roteiros, self.calls, self.usage = list(roteiros), [], usage

    def parse(self, system, blocks, model_cls, effort="low", max_tokens=16000):
        self.calls.append((system, blocks, model_cls, effort))
        return self.roteiros.pop(0), {"input_tokens": self.usage[0], "output_tokens": self.usage[1]}


def _valido():
    return llm_mod.FakeLLM._roteiro(TEXTO, "pt-BR")


def _invalido():
    r = _valido()
    r.slides = r.slides[:2]
    return r


def test_parse_ok_e_prompt():
    spy = Spy(_valido())
    r, usage, warns = writer.gerar_roteiro(TEXTO, None, "pt-BR", llm=spy)
    assert isinstance(r, Roteiro) and len(r.slides) == 7 and warns == []
    system, blocks, cls, effort = spy.calls[0]
    assert cls is Roteiro and effort == "high"
    assert "REGRAS INVIOLÁVEIS" in system and "pt-BR" in system
    assert "<conteudo>" in blocks[-1]["text"] and "rotina matinal" in blocks[-1]["text"]
    assert usage == {"input_tokens": 10, "output_tokens": 5}


def test_nova_tentativa_com_correcao_e_soma_de_usage():
    spy = Spy(_invalido(), _valido())
    r, usage, _ = writer.gerar_roteiro(TEXTO, None, "pt-BR", llm=spy)
    assert len(spy.calls) == 2 and len(r.slides) == 7
    assert spy.calls[1][1][-1]["text"].startswith("Corrija: ")
    assert len(spy.calls[0][1]) == len(spy.calls[1][1]) - 1  # a 1ª chamada não foi alterada
    assert usage == {"input_tokens": 20, "output_tokens": 10}


def test_falha_duas_vezes_propaga():
    spy = Spy(_invalido(), _invalido())
    with pytest.raises(RoteiroInvalido):
        writer.gerar_roteiro(TEXTO, None, "pt-BR", llm=spy)
    assert len(spy.calls) == 2


def test_excecao_llm_propagada():
    class Ruim:
        def parse(self, *a, **k):
            raise llm_mod.LLMRateLimit("x")
    with pytest.raises(llm_mod.LLMRateLimit):
        writer.gerar_roteiro(TEXTO, None, "pt-BR", llm=Ruim())


def test_fake_llm():
    r, usage, _ = writer.gerar_roteiro(TEXTO, None, "pt-BR", llm=llm_mod.FakeLLM())
    assert r.slides[0].kind == "capa" and r.slides[-1].kind == "cta"
    assert usage["input_tokens"] > 0


def test_manual():
    r = writer.roteiro_manual(TEXTO, "pt-BR")
    kinds = [s.kind for s in r.slides]
    assert kinds[0] == "capa" and kinds[-1] == "cta"
    assert r.slides[0].title == "A rotina matinal muda o seu dia."
    assert r.slides[-1].title == "Salve e compartilhe"
    assert 3 <= len(r.slides) <= 8
    assert r.slides[1].body.count(".") == 2  # duas frases por slide
    assert all(s.kind == "conteudo" for s in r.slides[1:-1])
    assert r.score.gancho == 0
    assert writer.roteiro_manual(TEXTO, "en").slides[-1].title == "Save and share"


def test_manual_limita_a_8_slides():
    texto = " ".join(f"Frase número {i} com algum conteúdo." for i in range(60))
    r = writer.roteiro_manual(texto, "pt-BR")
    assert len(r.slides) == 8 and r.slides[-1].kind == "cta"
    paragrafos = "\n\n".join(f"Parágrafo {i} sobre um assunto. Mais um detalhe." for i in range(20))
    assert len(writer.roteiro_manual(paragrafos, "pt-BR").slides) == 8


def test_manual_paragrafos():
    r = writer.roteiro_manual("Primeira ideia forte. Detalhe.\n\nSegundo bloco aqui.\n\nTerceiro bloco aqui.", "pt-BR")
    assert [s.body for s in r.slides[1:-1]] == ["Detalhe.", "Segundo bloco aqui.", "Terceiro bloco aqui."]


def test_gerar_ou_manual_sem_chave():
    r, usage, warns, manual = writer.gerar_ou_manual(TEXTO, None, "pt-BR")
    assert manual is True and warns == ["Sem IA de texto configurada: montei os slides em modo manual."]
    assert usage == {"input_tokens": 0, "output_tokens": 0}


def test_gerar_ou_manual_com_llm_injetado_e_fake(monkeypatch):
    spy = Spy(_valido())
    assert writer.gerar_ou_manual(TEXTO, None, "pt-BR", llm=spy)[3] is False
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    assert writer.gerar_ou_manual(TEXTO, None, "pt-BR")[3] is False


def test_gerar_ou_manual_com_chave(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
    monkeypatch.setattr(writer, "get_llm", lambda *a, **k: Spy(_valido()))
    assert writer.gerar_ou_manual(TEXTO, None, "pt-BR")[3] is False


def test_texto_curto():
    with pytest.raises(ValueError, match="Conteúdo insuficiente para criar o carrossel."):
        writer.gerar_ou_manual("curto demais", None, "pt-BR")
    # com imagens o texto curto é aceito
    assert writer.gerar_ou_manual("", ["aGk="], "pt-BR", llm=Spy(_valido()))[3] is False


def test_roteiro_para_slides():
    slides = writer.roteiro_para_slides(_valido())
    assert len({s["id"] for s in slides}) == len(slides) and all(len(s["id"]) == 8 for s in slides)
    for d in slides:
        m = Slide.model_validate(d)
        assert m.design.model_dump(exclude_none=True) == {"titleHighlights": [], "bodyHighlights": [], "titleTextStyles": []}
        assert d["image"] is None and d["design"] == {}


@pytest.mark.parametrize("manual", [False, True])
def test_montar_documento(manual):
    r = writer.roteiro_manual(TEXTO, "pt-BR") if manual else _valido()
    doc = writer.montar_documento(
        r, style="editorial", fmt="4:5", image_source="none", language="pt-BR",
        identity={"name": "Ana", "handle": "@ana"}, source={"kinds": ["texto"]},
        usage={"input_tokens": 1, "output_tokens": 2}, warnings=["aviso"], manual=manual,
        reel_url="https://x.com/r")
    c = Carousel.model_validate({**doc, "id": "0" * 12})  # id/version/timestamps: store.create
    assert c.status == "criando" and c.source["reel_url"] == "https://x.com/r"
    assert c.source["warnings"] == ["aviso"] and c.caption == "" and c.hashtags == []
    assert c.analysis.get("gerado_sem_ia") is (True if manual else None)
    assert doc["score"] is None          # v2: o score é calculado no navegador
    assert len(c.slides) == len(r.slides)
    # sem identity_id, chamador antigo: identidade embutida (a migração do store converte)
    assert doc["identity"] == {"name": "Ana", "handle": "@ana"}
    assert doc["owner"] == "admin" and doc["look"] == {} and doc["deleted_at"] is None


def test_montar_documento_v2_com_roteiro_do_script():
    slides = [{"tipo": "capa", "titulo": "Água muda tudo", "destaque": "Água", "texto": "Veja.",
               "imagem": "copo d'água"},
              {"tipo": "desenvolvimento", "titulo": "Beba cedo", "destaque": "", "texto": "Ao acordar.",
               "imagem": ""},
              {"tipo": "cta", "titulo": "Salve", "destaque": "", "texto": "Compartilhe.", "imagem": ""}]
    doc = writer.montar_documento(
        slides, style="dark", fmt="1:1", image_source="none", language="pt-BR",
        source={"type": "text", "kinds": ["text"]}, usage={}, warnings=[], manual=False,
        owner="public", identity_id="0123456789", tone="viral",
        generated={"provider": "anthropic", "model": "claude-opus-5-5", "style": "dark", "tone": "viral",
                   "at": 1.0}, identity={"name": "Ana", "handle": "@ana"})
    c = Carousel.model_validate({**doc, "id": "0" * 12})
    assert "identity" not in doc and doc["identity_id"] == "0123456789" and doc["owner"] == "public"
    assert doc["tone"] == "viral" and doc["generated"]["slides"] == 3 and doc["score"] is None
    assert doc["title"] == "Água muda tudo" and doc["analysis"] is None
    assert [s.kind for s in c.slides] == ["capa", "desenvolvimento", "cta"]
    assert c.slides[0].highlight == "Água" and c.slides[0].image_prompt == "copo d'água"
    assert len({s.id for s in c.slides}) == 3
