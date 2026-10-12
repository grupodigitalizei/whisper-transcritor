"""Fachada de IA (carousel.ai) e criação v2 (create + writer + script) — sem rede."""
import json
import os
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import carousel  # noqa: E402
from carousel import ai, aiconfig, images, jobs, llm, store, usage  # noqa: E402
from carousel.create import CreateRequest, run_create  # noqa: E402
from carousel.prompts import SlideEdit  # noqa: E402
from carousel.providers import image as pimage, text as ptext  # noqa: E402

TEXTO = ("A rotina matinal muda o seu dia. Acordar cedo ajuda a pensar com calma. "
         "Beber água logo ao acordar hidrata o corpo. Movimentar-se dez minutos libera energia.")


@pytest.fixture(autouse=True)
def _ambiente(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    for v in ("CARROSSEL_LLM", "CARROSSEL_IMAGEM_PROVIDER", "ANTHROPIC_API_KEY", "GAMMA_API_KEY",
              "OPENAI_API_KEY", "CARROSSEL_MODEL"):
        monkeypatch.delenv(v, raising=False)
    store.set_base_dir(tmp_path / "carousels")
    monkeypatch.setattr(carousel, "_deps", {})
    yield
    store.set_base_dir(None)


class TextoFalso:
    def __init__(self, erro=None):
        self.erro = erro

    def parse(self, system, blocks, model_cls, effort="low", max_tokens=16000):
        if self.erro:
            raise self.erro
        return SlideEdit(title="T", body="B", highlight="T"), {"input_tokens": 600_000, "output_tokens": 400_000}

    def complete(self, system, blocks, max_tokens=8000):
        return "[]", {"input_tokens": 10, "output_tokens": 5}


# ── texto ──────────────────────────────────────────────────────────────────
def test_text_registra_tokens_e_custo(monkeypatch):
    monkeypatch.setattr(ptext, "get", lambda prov, key=None, model=None, session=None: TextoFalso())
    t = ai.text("Ações da aba IA", "public", "abcdef012345")
    assert (t.provider, t.model) == ("anthropic", "claude-opus-5-5")
    out, u = t.parse("s", [], SlideEdit)
    assert out.title == "T"
    [ev] = usage.load_events()
    assert ev["user"] == "public" and ev["feature"] == "Ações da aba IA" and ev["carousel_id"] == "abcdef012345"
    assert ev["units"] == 1_000_000 and ev["cost"] == 55 and ev["ok"] is True
    assert t.cost_total == 55 and t.last_event == ev


def test_text_falha_registra_sem_custo_e_propaga(monkeypatch):
    monkeypatch.setattr(ptext, "get", lambda *a, **k: TextoFalso(llm.LLMRateLimit("devagar sk-ant-abc123")))
    t = ai.text("Legenda", "admin")
    with pytest.raises(llm.LLMRateLimit):
        t.parse("s", [], SlideEdit)
    [ev] = usage.load_events()
    assert ev["ok"] is False and ev["cost"] == 0 and "sk-ant" not in ev["error"]


def test_text_disponibilidade_chave_salva_ambiente_e_fake(monkeypatch):
    assert ai.text("x", "admin").available() is False
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env-123456")
    assert ai.text("x", "admin").available() is True
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    aiconfig.save({"text": {"provider": "openai", "key": "sk-openai-salva-1"}})
    t = ai.text("x", "admin")
    assert t.available() and isinstance(t.impl, ptext.OpenAIText) and t.impl.key == "sk-openai-salva-1"
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    t = ai.text("x", "admin")
    assert t.provider == "fake" and isinstance(t.impl, llm.FakeLLM)
    t.complete("s", [{"type": "text", "text": "carrossel de 4 slides"}])
    assert usage.load_events()[-1]["cost"] == 0


# ── imagem / transcrição ───────────────────────────────────────────────────
def test_image_um_por_imagem_e_fake(monkeypatch):
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    im = ai.image("Gerar imagem no editor", "admin", "abcdef012345")
    assert im.available() and im.name == "fake"
    assert images.sniff_image(im.generate("gato", "social-square")) == "png"
    monkeypatch.delenv("CARROSSEL_IMAGEM_PROVIDER")
    aiconfig.save({"image": {"provider": "replicate", "key": "r8_token_123456"}})
    monkeypatch.setattr(pimage, "get", lambda *a, **k: images.FakeProvider())
    ai.image("Fotos na criação", "public").generate("x")
    evs = usage.load_events()
    assert [(e["ai"], e["units"], e["cost"]) for e in evs] == [("image", 1, 0.0), ("image", 1, 0.03)]


def test_transcriber_minutos_para_cima_e_modelo_interno(tmp_path, monkeypatch):
    chamadas = []

    def tr(path, model, lang, on_sub):
        chamadas.append(model)
        return {"text": "oi", "segments": [{"start": 0, "text": "oi"}], "duration": 61}
    carousel.configure(transcribe=tr)
    a = tmp_path / "a.mp3"
    a.write_bytes(b"x")
    t = ai.transcriber("Transcrição de vídeo/áudio", "public")
    res = t.transcribe(str(a), "small", "pt")
    assert res["text"] == "oi" and chamadas == ["small"]
    [ev] = usage.load_events()
    assert ev["units"] == 2 and ev["model"] == "small" and ev["cost"] == 0


def test_status_e_test_connection(monkeypatch):
    st = ai.status()
    assert st["text"] == {"ok": False, "provider": "anthropic", "provider_label": "Anthropic (Claude)",
                          "model": "claude-opus-5-5"}
    assert st["transcribe"]["ok"] is False
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    assert ai.status()["text"]["ok"] is True

    vistos = {}

    class Prov:
        def test(self):
            return {"ok": True, "message": "ok", "model": vistos["model"]}

    def fab(prov, key=None, model=None, session=None):
        vistos.update(prov=prov, key=key, model=model)
        return Prov()
    monkeypatch.setattr(ptext, "get", fab)
    r = ai.test_connection("text", "openai", "", key="sk-digitada-123456")
    assert r["ok"] is True and vistos == {"prov": "openai", "key": "sk-digitada-123456", "model": "gpt-6-astra"}
    assert isinstance(r["latency_ms"], int)
    aiconfig.save({"text": {"provider": "gemini", "key": "AIza-salva-9876"}})
    ai.test_connection("text", "gemini", "gemini-3.8-flash")
    assert vistos["key"] == "AIza-salva-9876"

    class Quebra:
        def test(self):
            raise llm.LLMAuthError("chave AIza-salva-9876 recusada")
    monkeypatch.setattr(ptext, "get", lambda *a, **k: Quebra())
    r = ai.test_connection("text", "gemini", None)
    assert r["ok"] is False and "AIza-salva-9876" not in r["message"]
    assert usage.load_events() == []                       # testar conexão não conta uso
    with pytest.raises(ValueError):
        ai.test_connection("text", "xpto")


# ── criação v2 ─────────────────────────────────────────────────────────────
def _job():
    return jobs.Job("create")


def test_criacao_v2_grava_campos_novos_e_registra_uso(tmp_path, monkeypatch):
    monkeypatch.setenv("CARROSSEL_LLM", "fake")

    def tr(path, model, lang, on_sub):
        return {"text": TEXTO, "segments": [{"start": 0.0, "text": "A rotina"}, {"start": 3.2, "text": "Acordar"}],
                "duration": 125.0}
    carousel.configure(transcribe=tr)
    v = tmp_path / "meu-video.mp4"
    v.write_bytes(b"video")
    req = CreateRequest(video_path=str(v), user="public", tone="viral", notes="Foque em manhãs.",
                        identity_id="0123456789", source_type="video", file_name="meu-video.mp4",
                        style="dark", whisper_model="small", whisper_language="pt")
    cid = run_create(_job(), req)
    d = store.get(cid)
    assert d["owner"] == "public" and d["identity_id"] == "0123456789" and "identity" not in d
    assert d["tone"] == "viral" and d["look"] == {} and d["deleted_at"] is None and d["score"] is None
    src = d["source"]
    assert src["type"] == "video" and src["file_name"] == "meu-video.mp4" and src["file_size"] == 5
    assert src["duration_sec"] == 125.0 and src["notes"] == "Foque em manhãs." and src["whisper_model"] == "small"
    assert src["language"] == "pt" and src["segments_count"] == 2 and src["kinds"] == ["video"]
    assert src["transcript_chars"] == len(TEXTO) and src["imported_at"] > 0 and "text" not in src
    gen = d["generated"]
    assert gen["provider"] == "fake" and gen["style"] == "dark" and gen["tone"] == "viral"
    assert gen["slides"] == len(d["slides"]) == 7
    segs = json.loads(Path(store.inputs_dir(cid), "segments.json").read_text(encoding="utf-8"))
    assert segs == [{"start": 0.0, "text": "A rotina"}, {"start": 3.2, "text": "Acordar"}]
    evs = usage.load_events()
    assert [(e["ai"], e["feature"], e["user"]) for e in evs] == [
        ("transcribe", "Transcrição de vídeo/áudio", "public"), ("text", "Gerar carrossel", "public")]
    assert evs[0]["units"] == 3


def test_criacao_texto_registra_texto_na_fonte(monkeypatch):
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    cid = run_create(_job(), CreateRequest(text=TEXTO, source_type="text"))
    src = store.get(cid)["source"]
    assert src["type"] == "text" and src["text"] == TEXTO and src["kinds"] == ["text"]


def test_criacao_fotos_uma_por_slide(tmp_path, monkeypatch):
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    fotos = []
    for i in range(4):
        p = tmp_path / f"f{i}.png"
        p.write_bytes(images._png(30, 20, (i * 50, 0, 0)))
        fotos.append(str(p))
    cid = run_create(_job(), CreateRequest(photo_paths=fotos, source_type="photos", text=TEXTO,
                                           image_source="none"))
    d = store.get(cid)
    # image_source "none" respeitado; qtd de slides = nº de fotos
    assert len(d["slides"]) == 4 and d["source"]["photo_count"] == 4
    cid = run_create(_job(), CreateRequest(photo_paths=fotos[:2], source_type="photos", text=TEXTO,
                                           image_source="print"))
    d = store.get(cid)
    assert len(d["slides"]) == 3 and d["image_source"] == "manual"          # mínimo de 3 slides
    assert [bool(s["image"]) for s in d["slides"]] == [True, True, False]


def test_criacao_sem_ia_modo_manual(monkeypatch):
    job = _job()
    cid = run_create(job, CreateRequest(text=TEXTO))
    d = store.get(cid)
    assert d["analysis"]["gerado_sem_ia"] is True and d["generated"]["provider"] == "manual"
    assert any("modo manual" in w for w in job.warnings) and usage.load_events() == []


def test_criacao_imagens_ia_com_prompt_base(monkeypatch):
    monkeypatch.setenv("CARROSSEL_LLM", "fake")
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    monkeypatch.setenv("CARROSSEL_MAX_IMAGENS_IA", "2")
    vistos = []
    orig = images.FakeProvider.generate

    def spy(self, prompt, size_preset="social-square", kind=""):
        vistos.append(prompt)
        return orig(self, prompt, size_preset, kind)
    monkeypatch.setattr(images.FakeProvider, "generate", spy)
    job = _job()
    cid = run_create(job, CreateRequest(text=TEXTO, image_source="ai", style="dark", user="public"))
    import time
    fim = time.time() + 10
    while time.time() < fim and store.get(cid)["status"] != "pronto":
        time.sleep(0.05)
    assert store.get(cid)["status"] == "pronto" and len(vistos) == 2
    assert all(p.startswith("Fotografia editorial") and "#0b0b0c" in p for p in vistos)
    img = [e for e in usage.load_events() if e["ai"] == "image"]
    assert len(img) == 2 and all(e["feature"] == "Fotos na criação" and e["carousel_id"] == cid for e in img)


def test_request_valida_campos_novos():
    from carousel.source import SourceError
    for kw in ({"user": "root"}, {"tone": "raivoso"}, {"source_type": "pdf"}):
        with pytest.raises(SourceError):
            CreateRequest(**kw).validate()
    CreateRequest(user="public", tone="direto", source_type="link").validate()


def test_nunca_imprime_chave(capsys, monkeypatch):
    aiconfig.save({"text": {"key": "sk-ant-nao-imprimir-999"}})
    aiconfig.public_view()
    ai.status()
    out = capsys.readouterr()
    assert "nao-imprimir" not in out.out + out.err
    assert "nao-imprimir" not in Path(aiconfig.config_path()).read_text()
    assert not any("nao-imprimir" in open(os.path.join(r, f), errors="ignore").read()
                   for r, _, fs in os.walk(store.base_dir()) for f in fs)
