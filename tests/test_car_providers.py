"""Provedores de IA (texto, imagem, transcrição) com sessão `requests` falsa — nunca rede real."""
import base64
import json
import os
import socket
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import carousel  # noqa: E402
from carousel import images, llm, prompts  # noqa: E402
from carousel.providers import image as pimage, text as ptext, transcribe as ptr  # noqa: E402

KEY = "chave-SECRETA-0123456789"
PNG = images._png(4, 4, (9, 9, 9))


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rede em teste")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(carousel, "_deps", {})


class Resp:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code, self._body, self.content = status, body, content

    def json(self):
        if self._body is None:
            raise ValueError("sem json")
        return self._body


class Sessao:
    def __init__(self, *respostas):
        self.q, self.calls = list(respostas), []

    def request(self, method, url, **kw):
        if "files" in kw and kw["files"]:   # registra o conteúdo enviado (lê o arquivo, se houver)
            kw = dict(kw, _files={k: (v[1].read() if hasattr(v[1], "read") else v[1]) for k, v in kw["files"].items()})
        if hasattr(kw.get("data"), "read"):
            kw = dict(kw, _body=kw["data"].read())
        self.calls.append((method, url, kw))
        r = self.q.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def sem_espera(*a):
    pass


class Saida(prompts.BaseModel):
    titulo: str
    itens: list[str]


BLOCOS = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}},
          {"type": "text", "text": "conteúdo"}]


# ── texto: utilidades ──────────────────────────────────────────────────────
def test_strict_schema_fecha_todos_os_objetos():
    from carousel.schema import Roteiro
    s = ptext.strict_schema(Roteiro)
    objs = [s] + list(s["$defs"].values())
    for o in objs:
        if o.get("type") == "object":
            assert o["additionalProperties"] is False and set(o["required"]) == set(o["properties"])
    assert "default" not in json.dumps(s)


# ── OpenAI texto ───────────────────────────────────────────────────────────
def _openai_ok(content, finish="stop", refusal=None):
    return Resp(200, {"choices": [{"message": {"content": content, "refusal": refusal}, "finish_reason": finish}],
                      "usage": {"prompt_tokens": 11, "completion_tokens": 7}})


def test_openai_parse_payload_e_resultado():
    s = Sessao(_openai_ok('{"titulo": "T", "itens": ["a"]}'))
    p = ptext.OpenAIText(KEY, "gpt-6-astra", session=s, sleep=sem_espera)
    obj, usage = p.parse("sistema", BLOCOS, Saida, "low", max_tokens=1234)
    assert obj == Saida(titulo="T", itens=["a"]) and usage == {"input_tokens": 11, "output_tokens": 7}
    method, url, kw = s.calls[0]
    assert (method, url) == ("POST", "https://api.openai.com/v1/chat/completions")
    assert kw["headers"]["Authorization"] == f"Bearer {KEY}"
    body = kw["json"]
    assert body["model"] == "gpt-6-astra" and body["max_completion_tokens"] == 1234 and "max_tokens" not in body
    assert body["messages"][0] == {"role": "system", "content": "sistema"}
    assert body["messages"][1]["content"][0] == {"type": "image_url",
                                                 "image_url": {"url": "data:image/png;base64,QUJD"}}
    rf = body["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"]["additionalProperties"] is False


def test_openai_complete_texto_livre():
    s = Sessao(_openai_ok("[1,2]"))
    texto, usage = ptext.OpenAIText(KEY, "m", session=s).complete("s", BLOCOS)
    assert texto == "[1,2]" and "response_format" not in s.calls[0][2]["json"]


@pytest.mark.parametrize("resp,cls", [
    (Resp(401, {"error": {"message": f"Incorrect API key {KEY}"}}), llm.LLMAuthError),
    (Resp(400, {"error": {"message": f"ruim {KEY}"}}), llm.LLMError),
    (_openai_ok(None, refusal="não posso"), llm.LLMRefusal),
    (_openai_ok('{"titulo": "T"', finish="length"), llm.LLMTruncated),
    (_openai_ok("não é json"), llm.LLMBadOutput),
])
def test_openai_erros(resp, cls):
    s = Sessao(resp)
    with pytest.raises(cls) as ei:
        ptext.OpenAIText(KEY, "m", session=s, sleep=sem_espera).parse("s", BLOCOS, Saida)
    assert KEY not in str(ei.value)


def test_openai_429_e_rede_uma_nova_tentativa():
    s = Sessao(Resp(429, {"error": {"message": "slow"}}), _openai_ok('{"titulo": "T", "itens": []}'))
    ptext.OpenAIText(KEY, "m", session=s, sleep=sem_espera).parse("s", BLOCOS, Saida)
    assert len(s.calls) == 2
    s = Sessao(Resp(500), Resp(503))
    with pytest.raises(llm.LLMUnavailable):
        ptext.OpenAIText(KEY, "m", session=s, sleep=sem_espera).complete("s", BLOCOS)
    assert len(s.calls) == 2
    s = Sessao(requests.ConnectionError(f"falhou {KEY}"), requests.Timeout("t"))
    with pytest.raises(llm.LLMUnavailable) as ei:
        ptext.OpenAIText(KEY, "m", session=s, sleep=sem_espera).complete("s", BLOCOS)
    assert KEY not in str(ei.value)
    s = Sessao(Resp(429, {"error": {"type": "insufficient_quota", "message": "x"}}),
               Resp(429, {"error": {"type": "insufficient_quota", "message": "x"}}))
    with pytest.raises(llm.LLMError, match="sem créditos"):
        ptext.OpenAIText(KEY, "m", session=s, sleep=sem_espera).complete("s", BLOCOS)


def test_openai_sem_chave_e_teste():
    with pytest.raises(llm.NaoConfigurado, match="OPENAI_API_KEY"):
        ptext.OpenAIText(None, "m").complete("s", BLOCOS)
    s = Sessao(Resp(200, {"data": [{"id": "gpt-6-astra"}]}), Resp(200, {"data": [{"id": "outro"}]}))
    assert ptext.OpenAIText(KEY, "gpt-6-astra", session=s).test()["ok"] is True
    assert ptext.OpenAIText(KEY, "gpt-6-astra", session=s).test()["ok"] is False
    assert s.calls[0][:2] == ("GET", "https://api.openai.com/v1/models")


# ── Gemini ─────────────────────────────────────────────────────────────────
def _gemini_ok(texto, finish="STOP"):
    return Resp(200, {"candidates": [{"content": {"parts": [{"text": "pensando", "thought": True},
                                                            {"text": texto}]}, "finishReason": finish}],
                      "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 5, "thoughtsTokenCount": 3}})


def test_gemini_parse_payload_e_resultado():
    s = Sessao(_gemini_ok('{"titulo": "G", "itens": ["x"]}'))
    p = ptext.GeminiText(KEY, "gemini-3.8-flash", session=s)
    obj, usage = p.parse("sistema", BLOCOS, Saida, max_tokens=900)
    assert obj.titulo == "G" and usage == {"input_tokens": 20, "output_tokens": 8}
    method, url, kw = s.calls[0]
    assert url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"
    assert kw["headers"]["x-goog-api-key"] == KEY
    body = kw["json"]
    assert body["systemInstruction"] == {"parts": [{"text": "sistema"}]}
    assert body["contents"][0]["parts"][0] == {"inlineData": {"mimeType": "image/png", "data": "QUJD"}}
    gc = body["generationConfig"]
    assert gc["maxOutputTokens"] == 900 and gc["responseMimeType"] == "application/json"
    assert gc["responseJsonSchema"]["required"] == ["titulo", "itens"]


def test_gemini_bloqueio_truncado_e_teste():
    s = Sessao(Resp(200, {"promptFeedback": {"blockReason": "SAFETY"}}))
    with pytest.raises(llm.LLMRefusal):
        ptext.GeminiText(KEY, "m", session=s).complete("s", BLOCOS)
    s = Sessao(_gemini_ok("", finish="MAX_TOKENS"))
    with pytest.raises(llm.LLMTruncated):
        ptext.GeminiText(KEY, "m", session=s).complete("s", BLOCOS)
    s = Sessao(Resp(403, {"error": {"message": "API key not valid", "status": "PERMISSION_DENIED"}}))
    with pytest.raises(llm.LLMAuthError):
        ptext.GeminiText(KEY, "m", session=s).complete("s", BLOCOS)
    s = Sessao(Resp(200, {"models": [{"name": "models/gemini-3.8-flash"}]}))
    assert ptext.GeminiText(KEY, "gemini-3.8-flash", session=s).test()["ok"] is True


def test_fabrica_de_texto():
    assert isinstance(ptext.get("fake"), llm.FakeLLM)
    a = ptext.get("anthropic", key="sk-ant-x", model="claude-sonnet-5-5")
    assert isinstance(a, llm.LLM) and a.model == "claude-sonnet-5-5" and a._key == "sk-ant-x"
    assert isinstance(ptext.get("openai", key=KEY), ptext.OpenAIText)
    with pytest.raises(llm.NaoConfigurado):
        ptext.get("xpto")


# ── imagem ─────────────────────────────────────────────────────────────────
def test_openai_images_b64():
    s = Sessao(Resp(200, {"data": [{"b64_json": base64.b64encode(PNG).decode()}]}))
    p = pimage.OpenAIImage(KEY, "gpt-image-2.5-flare", session=s)
    assert p.available() and p.generate("um gato", "social-portrait") == PNG
    body = s.calls[0][2]["json"]
    assert body["size"] == "1024x1536" and body["model"] == "gpt-image-2.5-flare" and "response_format" not in body


def test_replicate_espera_e_polling_lista_ou_string():
    s = Sessao(Resp(201, {"id": "p1", "status": "starting",
                          "urls": {"get": "https://api.replicate.com/v1/predictions/p1"}}),
               Resp(200, {"id": "p1", "status": "succeeded", "output": ["https://cdn.replicate.com/a.png"]}),
               Resp(200, content=PNG))
    p = pimage.ReplicateImage(KEY, "black-forest-labs/flux-schnell", session=s, sleep=sem_espera)
    assert p.generate("x", "story") == PNG
    m, url, kw = s.calls[0]
    assert url == "https://api.replicate.com/v1/models/black-forest-labs/flux-schnell/predictions"
    assert kw["headers"]["Prefer"] == "wait=60" and kw["json"]["input"]["aspect_ratio"] == "9:16"
    assert "Authorization" not in (s.calls[2][2].get("headers") or {})      # download sem chave
    s = Sessao(Resp(201, {"id": "p2", "status": "succeeded", "output": "https://cdn.replicate.com/b.png"}),
               Resp(200, content=PNG))
    assert pimage.ReplicateImage(KEY, "black-forest-labs/flux-1.1-pro", session=s).generate("x") == PNG
    s = Sessao(Resp(201, {"id": "p3", "status": "failed"}))
    with pytest.raises(images.ImageFailed):
        pimage.ReplicateImage(KEY, "black-forest-labs/flux-schnell", session=s).generate("x")


def test_ideogram_multipart_e_teste_sem_custo():
    s = Sessao(Resp(200, {"data": [{"url": "https://ideogram.ai/img.png", "is_image_safe": True}]}),
               Resp(200, content=PNG))
    p = pimage.IdeogramImage(KEY, "ideogram-3", session=s)
    assert p.generate("x", "social-portrait") == PNG
    m, url, kw = s.calls[0]
    assert url == "https://api.ideogram.ai/v2/image/generate/ideogram-3" and kw["headers"] == {"Api-Key": KEY}
    assert kw["_files"]["aspect_ratio"] == "4x5" and kw["_files"]["prompt"] == "x"
    s = Sessao(Resp(200, {"data": [{"url": "", "is_image_safe": False}]}))
    with pytest.raises(images.ImageFailed, match="segurança"):
        pimage.IdeogramImage(KEY, "ideogram-3", session=s).generate("x")
    s = Sessao(Resp(200, {}))
    assert pimage.IdeogramImage(KEY, "ideogram-3", session=s).test()["ok"] is True
    assert s.calls[0][2]["params"] == {"dry_run": "true"}


@pytest.mark.parametrize("code,cls", [(401, images.ImageAuthError), (402, images.ImageCreditsError),
                                      (429, images.ImageRetryable), (500, images.ImageRetryable),
                                      (400, images.ImageFailed)])
def test_imagem_erros_sem_chave_na_mensagem(code, cls):
    s = Sessao(Resp(code, {"error": {"message": f"x {KEY}"}}), Resp(code, {"error": {"message": f"x {KEY}"}}))
    with pytest.raises(cls) as ei:
        pimage.OpenAIImage(KEY, "m", session=s, sleep=sem_espera).generate("x")
    assert KEY not in str(ei.value)


def test_fabrica_de_imagem_e_gamma_com_chave_por_parametro(monkeypatch):
    monkeypatch.delenv("GAMMA_API_KEY", raising=False)
    g = pimage.get("gamma", key=KEY, model="illustration")
    assert isinstance(g, images.GammaProvider) and g.available() and g._headers()["X-API-KEY"] == KEY
    assert g._tipo == "illustration"
    assert pimage.get("gamma").available() is False
    assert isinstance(pimage.get("fake"), images.FakeProvider)
    assert pimage.get("xpto").available() is False
    assert pimage.OpenAIImage(None, "m").available() is False


# ── transcrição ────────────────────────────────────────────────────────────
@pytest.fixture
def audio(tmp_path):
    p = tmp_path / "a.mp3"
    p.write_bytes(b"ID3audio")
    return str(p)


def test_interno_aceita_texto_ou_dict(audio, monkeypatch):
    monkeypatch.setattr(ptr, "_probe", lambda p: 61.0)
    carousel.configure(transcribe=lambda p, m, l, on_sub: "  oi  ")
    r = ptr.get("internal", model="small").transcribe(audio, "small", "pt")
    assert r == {"text": "oi", "segments": [], "duration": 61.0}
    carousel.configure(transcribe=lambda p, m, l, on_sub: {
        "text": "a b", "segments": [{"start": 0, "text": "a"}, {"start": 1.5, "text": " b "}], "duration": 2})
    r = ptr.get("internal").transcribe(audio)
    assert r["segments"] == [{"start": 0.0, "text": "a"}, {"start": 1.5, "text": "b"}] and r["duration"] == 2.0


def test_interno_sem_adaptador_e_com_url(audio):
    with pytest.raises(ptr.TranscribeUnavailable, match="não está disponível"):
        ptr.get("internal").transcribe(audio)
    s = Sessao(Resp(200, {"text": "remoto", "segments": [{"start": 0.5, "text": "remoto"}], "duration": 3}))
    r = ptr.get("internal", model="large-v3", url="http://whisper.local:9000", session=s).transcribe(audio, None, "auto")
    assert r["text"] == "remoto" and r["segments"] == [{"start": 0.5, "text": "remoto"}]
    m, url, kw = s.calls[0]
    assert url == "http://whisper.local:9000/v1/audio/transcriptions" and kw["headers"] == {}
    assert kw["data"]["response_format"] == "verbose_json" and "language" not in kw["data"]


def test_openai_whisper_verbose_e_retry_reenvia_o_arquivo(audio):
    s = Sessao(Resp(503), Resp(200, {"text": "olá", "segments": [{"start": 0, "text": "olá"}], "duration": 4.2}))
    r = ptr.OpenAITranscriber(KEY, "whisper-1", session=s, sleep=sem_espera).transcribe(audio, None, "pt-BR")
    assert r == {"text": "olá", "segments": [{"start": 0.0, "text": "olá"}], "duration": 4.2}
    assert [c[2]["_files"]["file"] for c in s.calls] == [b"ID3audio", b"ID3audio"]    # rebobinou
    d = s.calls[1][2]["data"]
    assert d == {"model": "whisper-1", "response_format": "verbose_json",
                 "timestamp_granularities[]": "segment", "language": "pt"}
    s = Sessao(Resp(200, {"text": "só texto"}))
    r = ptr.OpenAITranscriber(KEY, "gpt-transcribe", session=s).transcribe(audio)
    assert s.calls[0][2]["data"]["response_format"] == "json" and r["segments"] == []


def test_openai_limite_25mb(audio, monkeypatch):
    monkeypatch.setattr(os.path, "getsize", lambda p: 26 * 1024 * 1024)
    with pytest.raises(ptr.TranscribeError, match="25 MB"):
        ptr.OpenAITranscriber(KEY, "whisper-1", session=Sessao()).transcribe(audio)


def test_deepgram(audio):
    s = Sessao(Resp(200, {"metadata": {"duration": 9.5}, "results": {
        "channels": [{"alternatives": [{"transcript": "frase um. frase dois."}]}],
        "utterances": [{"start": 0.1, "transcript": "frase um."}, {"start": 4.0, "transcript": "frase dois."}]}}))
    r = ptr.DeepgramTranscriber(KEY, "nova-3", session=s).transcribe(audio, None, "auto")
    assert r["duration"] == 9.5 and r["segments"][1] == {"start": 4.0, "text": "frase dois."}
    m, url, kw = s.calls[0]
    assert url == "https://api.deepgram.com/v1/listen" and kw["headers"]["Authorization"] == f"Token {KEY}"
    assert kw["params"]["language"] == "multi" and kw["params"]["model"] == "nova-3" and kw["_body"] == b"ID3audio"
    s = Sessao(Resp(401, {"err_msg": "INVALID_AUTH"}))
    with pytest.raises(ptr.TranscribeAuthError):
        ptr.DeepgramTranscriber(KEY, "nova-3", session=s).transcribe(audio)


def test_assemblyai_upload_poll_e_sentencas(audio):
    s = Sessao(Resp(200, {"upload_url": "https://cdn.assemblyai.com/up/1"}),
               Resp(200, {"id": "t1", "status": "queued"}),
               Resp(200, {"id": "t1", "status": "processing"}),
               Resp(200, {"id": "t1", "status": "completed", "text": "olá mundo", "audio_duration": 125}),
               Resp(200, {"sentences": [{"text": "olá mundo", "start": 1500, "end": 3000}]}))
    subs = []
    r = ptr.AssemblyAITranscriber(KEY, "universal-3-5-pro", session=s, sleep=sem_espera).transcribe(
        audio, None, "pt", on_sub=subs.append)
    assert r == {"text": "olá mundo", "segments": [{"start": 1.5, "text": "olá mundo"}], "duration": 125.0}
    assert s.calls[0][2]["headers"]["authorization"] == KEY and s.calls[0][2]["_body"] == b"ID3audio"
    assert s.calls[1][2]["json"] == {"audio_url": "https://cdn.assemblyai.com/up/1",
                                     "speech_models": ["universal-3-5-pro"], "language_code": "pt"}
    assert s.calls[4][1] == "https://api.assemblyai.com/v2/transcript/t1/sentences"
    assert subs == ["Enviando o arquivo…", "Transcrevendo…"]
    s = Sessao(Resp(200, {"upload_url": "u"}), Resp(200, {"id": "t2"}), Resp(200, {"status": "error"}))
    with pytest.raises(ptr.TranscribeError):
        ptr.AssemblyAITranscriber(KEY, "universal-2", session=s, sleep=sem_espera).transcribe(audio)


def test_testes_de_conexao_de_transcricao():
    s = Sessao(Resp(200, {"projects": []}))
    assert ptr.DeepgramTranscriber(KEY, "nova-3", session=s).test()["ok"] and s.calls[0][1].endswith("/v1/projects")
    s = Sessao(Resp(200, {"transcripts": []}))
    assert ptr.AssemblyAITranscriber(KEY, "u", session=s).test()["ok"] and s.calls[0][2]["params"] == {"limit": 1}
    with pytest.raises(ptr.TranscribeUnavailable):
        ptr.get("internal").test()
    carousel.configure(transcribe=lambda *a: "")
    assert ptr.get("internal").test()["ok"] is True
    with pytest.raises(ptr.TranscribeUnavailable, match="chave"):
        ptr.get("deepgram").test()


# ── download da imagem devolvida pelo provedor (auditoria: SSRF e teto) ─────
class _RespStream:
    def __init__(self, partes, status=200):
        self.status_code = status
        self._partes = partes

    def iter_content(self, n):
        return iter(self._partes)


class _SessDownload:
    def __init__(self, resp):
        self.resp = resp
        self.kw = None

    def request(self, method, url, **kw):
        self.kw = kw
        return self.resp


def test_download_de_imagem_valida_endereco_sem_redirecionar_e_com_teto(monkeypatch):
    import carousel
    from carousel.images import ImageFailed
    from carousel.providers import image as pimg

    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    antigo = dict(carousel.deps())

    def validar(url):
        if "127.0.0.1" in url or "169.254" in url:
            raise ValueError("rede interna")
    carousel.deps()["validate_url"] = validar
    try:
        prov = pimg.get("replicate", key="r8_teste")
        with pytest.raises(ImageFailed):                  # endereço interno: nem chega a baixar
            prov._download("https://127.0.0.1/x.png")
        s = _SessDownload(_RespStream([png]))
        prov.session = s
        assert prov._download("https://cdn.exemplo.com/x.png") == png
        assert s.kw["allow_redirects"] is False and s.kw["stream"] is True
        prov.session = _SessDownload(_RespStream([png, b"\x00" * (31 * 1024 * 1024)]))
        with pytest.raises(ImageFailed):                  # passou de 30 MB durante a leitura
            prov._download("https://cdn.exemplo.com/grande.png")
        prov.session = _SessDownload(_RespStream([png], status=302))
        with pytest.raises(ImageFailed):                  # redirecionamento não é seguido
            prov._download("https://cdn.exemplo.com/redir.png")
    finally:
        carousel.deps().clear()
        carousel.deps().update(antigo)
