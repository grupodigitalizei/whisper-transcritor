"""Imagens por IA do carrossel: Gamma (sessão falsa, sem rede), none, fake e geração em lote."""
import logging
import os
import socket
import struct
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import carousel  # noqa: E402
from carousel import images  # noqa: E402

KEY = "gk-SEGREDO-123456"
PNG = images._png(4, 4, (1, 2, 3))
_VARS = ("GAMMA_API_KEY", "CARROSSEL_IMAGEM_PROVIDER", "CARROSSEL_GAMMA_TIPO", "CARROSSEL_MAX_IMAGENS_IA")


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("GAMMA_API_KEY", KEY)

    def _bloqueado(*a, **k):
        raise AssertionError("rede bloqueada nos testes")
    monkeypatch.setattr(socket, "socket", _bloqueado)
    monkeypatch.setattr(socket, "create_connection", _bloqueado)
    monkeypatch.setattr(carousel, "_deps", {})


class Resp:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code = status
        self._body = body
        self.content = content

    def json(self):
        return self._body

    def iter_content(self, n):
        for i in range(0, len(self.content), n):
            yield self.content[i:i + n]


class FakeSession:
    def __init__(self, respostas):
        self.q = list(respostas)
        self.calls = []

    def _next(self, method, url, **kw):
        self.calls.append((method, url, kw))
        r = self.q.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def request(self, method, url, **kw):
        return self._next(method, url, **kw)

    def get(self, url, **kw):
        return self._next("GET", url, **kw)


class Relogio:
    def __init__(self):
        self.t = 0.0
        self.esperas = []

    def sleep(self, s):
        self.esperas.append(s)
        self.t += s

    def now(self):
        return self.t


def _prov(respostas):
    r = Relogio()
    s = FakeSession(respostas)
    return images.GammaProvider(session=s, sleep=r.sleep, clock=r.now), s, r


def _ok_poll():
    return Resp(200, {"status": "completed",
                      "image": {"url": "https://cdn.gamma.app/x.png", "aspectRatioUsed": "4:5"},
                      "credits": {"deducted": 8, "remaining": 92}})


def test_fluxo_completo_e_cabecalho():
    p, s, r = _prov([Resp(200, {"imageGenerationId": "g1"}), Resp(200, {"status": "pending"}),
                     _ok_poll(), Resp(200, content=PNG)])
    assert p.generate("uma foto", "social-portrait", "capa") == PNG
    m, url, kw = s.calls[0]
    assert (m, url) == ("POST", "https://public-api.gamma.app/v1.0/images")
    assert kw["headers"]["X-API-KEY"] == KEY
    assert kw["json"] == {"prompt": "uma foto", "type": "photo", "sizePreset": "social-portrait"}
    assert s.calls[1][1].endswith("/images/g1") and s.calls[1][0] == "GET"
    assert "X-API-KEY" not in (s.calls[3][2].get("headers") or {})   # download sem a chave
    assert r.esperas == [5.0, 5.0]
    assert p.last_info == {"credits_deducted": 8, "credits_remaining": 92, "aspect_ratio": "4:5"}


def test_prompt_truncado_e_tipo_da_config(monkeypatch):
    monkeypatch.setenv("CARROSSEL_GAMMA_TIPO", "scene")
    p, s, _ = _prov([Resp(200, {"imageGenerationId": "g"}), _ok_poll(), Resp(200, content=PNG)])
    p.generate("x" * 6000, "slide", "")
    assert len(s.calls[0][2]["json"]["prompt"]) == 5000
    assert s.calls[0][2]["json"]["type"] == "scene"


def test_402_creditos():
    p, _, _ = _prov([Resp(402, {})])
    with pytest.raises(images.ImageCreditsError) as e:
        p.generate("a", "slide", "")
    assert str(e.value) == "A Gamma recusou por falta de créditos."


@pytest.mark.parametrize("code", [401, 403])
def test_auth(code):
    p, _, _ = _prov([Resp(code, {})])
    with pytest.raises(images.ImageAuthError):
        p.generate("a", "slide", "")


def test_429_espera_30s_com_backoff():
    p, _, r = _prov([Resp(429), Resp(429), Resp(200, {"imageGenerationId": "g"}),
                     _ok_poll(), Resp(200, content=PNG)])
    assert p.generate("a", "slide", "") == PNG
    assert r.esperas[:2] == [30.0, 60.0]


def test_timeout_por_relogio():
    pend = [Resp(200, {"imageGenerationId": "g"})] + [Resp(200, {"status": "pending"})] * 100
    p, _, r = _prov(pend)
    with pytest.raises(images.ImageFailed, match="demorou"):
        p.generate("a", "slide", "")
    assert 300 <= r.t <= 310


def test_failed():
    p, _, _ = _prov([Resp(200, {"imageGenerationId": "g"}), Resp(200, {"status": "failed", "error": "x"})])
    with pytest.raises(images.ImageFailed):
        p.generate("a", "slide", "")


def test_magic_bytes_invalidos():
    p, _, _ = _prov([Resp(200, {"imageGenerationId": "g"}), _ok_poll(), Resp(200, content=b"<html>nao</html>")])
    with pytest.raises(images.ImageFailed, match="não é uma imagem"):
        p.generate("a", "slide", "")


def test_download_exige_https_e_validate_url():
    p, _, _ = _prov([Resp(200, {"imageGenerationId": "g"}),
                     Resp(200, {"status": "completed", "image": {"url": "http://x/y.png"}})])
    with pytest.raises(images.ImageFailed):
        p.generate("a", "slide", "")

    def nega(u):
        raise ValueError("interno")
    carousel.configure(validate_url=nega)
    p, s, _ = _prov([Resp(200, {"imageGenerationId": "g"}), _ok_poll()])
    with pytest.raises(images.ImageFailed, match="segurança"):
        p.generate("a", "slide", "")
    assert len(s.calls) == 2   # não baixou


def test_limite_30mb(monkeypatch):
    monkeypatch.setattr(images, "MAX_BYTES", 100)
    p, _, _ = _prov([Resp(200, {"imageGenerationId": "g"}), _ok_poll(), Resp(200, content=PNG + b"0" * 200)])
    with pytest.raises(images.ImageFailed, match="30 MB"):
        p.generate("a", "slide", "")


def test_chave_nunca_vaza(caplog):
    caplog.set_level(logging.DEBUG)
    import requests
    casos = [[Resp(402, {})], [Resp(401, {})], [Resp(500)],
             [requests.ConnectionError(f"falha {KEY}")],
             [Resp(200, {"imageGenerationId": "g"}), Resp(200, {"status": "failed"})]]
    for resp in casos:
        p, _, _ = _prov(resp)
        with pytest.raises(images.ImageError) as e:
            p.generate("a", "slide", "")
        assert KEY not in str(e.value) and KEY not in repr(e.value)
    assert KEY not in caplog.text


def test_none_provider():
    p = images.NoneProvider()
    assert p.available() is False
    with pytest.raises(images.ImageUnavailable):
        p.generate("a", "slide", "")


def test_fake_png_valido_e_deterministico():
    p = images.FakeProvider()
    a = p.generate("olá", "social-portrait", "")
    assert a[:8] == b"\x89PNG\r\n\x1a\n" and a[12:16] == b"IHDR"
    w, h = struct.unpack(">II", a[16:24])
    assert (w, h) == (108, 135)
    assert a == p.generate("olá", "social-portrait", "")
    assert a != p.generate("outro", "social-portrait", "")


def test_get_provider(monkeypatch):
    assert isinstance(images.get_provider(), images.GammaProvider)
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "fake")
    assert isinstance(images.get_provider(), images.FakeProvider)
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "none")
    assert isinstance(images.get_provider(), images.NoneProvider)
    monkeypatch.setenv("CARROSSEL_IMAGEM_PROVIDER", "gamma")
    monkeypatch.delenv("GAMMA_API_KEY")
    assert isinstance(images.get_provider(), images.NoneProvider)


def test_preset_for():
    assert images.preset_for("4:5", "full") == "social-portrait"
    assert images.preset_for("9:16", "full") == "story"
    assert images.preset_for("1:1", "full") == "social-square"
    assert images.preset_for("4:5", "square") == "social-square"
    for m in ("half", "bottom", "card"):
        assert images.preset_for("4:5", m) == "slide"


# --- generate_missing ---------------------------------------------------------
class Job:
    def __init__(self):
        self.cancels = 0
        self.subs = []

    def check_cancel(self):
        self.cancels += 1

    def sub(self, label, pct):
        self.subs.append((label, pct))


class Store:
    def __init__(self, doc):
        self.doc = doc
        self.assets = {}

    def get_doc(self, cid):
        return self.doc

    def patch(self, cid, fn):
        fn(self.doc)

    def save_asset(self, cid, data, ext):
        n = f"ai-{len(self.assets):04x}.{ext}"
        self.assets[n] = data
        return n


def _doc(n=4, **extra):
    d = {"format": "4:5", "status": "gerando_imagens", "design": {},
         "slides": [{"id": f"s{i}", "title": f"T{i}", "image_prompt": f"p{i}", "image": None} for i in range(n)]}
    d.update(extra)
    return d


class Falha(images.FakeProvider):
    def __init__(self, ruins):
        super().__init__()
        self.ruins = ruins

    def generate(self, prompt, size_preset="", kind=""):
        if prompt in self.ruins:
            raise images.ImageFailed("não deu")
        return super().generate(prompt, size_preset, kind)


def test_generate_missing_segue_apos_falha_e_fecha_pronto():
    st = Store(_doc(3))
    job = Job()
    out = images.generate_missing(job, "c1", get_doc=st.get_doc, patch=st.patch,
                                  save_asset=st.save_asset, provider=Falha({"p1"}))
    sl = st.doc["slides"]
    assert sl[0]["image"] and sl[1]["image"] is None and sl[2]["image"]
    assert st.doc["status"] == "pronto"
    assert out == {"done": 2, "total": 3, "errors": 1}
    assert st.doc["image_progress"] == out
    assert job.cancels == 3 and all(a.startswith("ai-") for a in st.assets)


def test_generate_missing_respeita_teto(monkeypatch):
    monkeypatch.setenv("CARROSSEL_MAX_IMAGENS_IA", "2")
    st = Store(_doc(5))
    prov = images.FakeProvider()
    out = images.generate_missing(Job(), "c", get_doc=st.get_doc, patch=st.patch,
                                  save_asset=st.save_asset, provider=prov)
    assert out["total"] == 2 and len(prov.calls) == 2
    assert [s["image"] is not None for s in st.doc["slides"]] == [True, True, False, False, False]


def test_alvos_filtros_e_titulo_como_prompt():
    d = _doc(4)
    d["slides"][0]["image"] = "ja.png"
    d["slides"][1]["image_prompt"] = ""          # cai no título
    d["slides"][2]["design"] = {"imageMode": "none"}
    st = Store(d)
    prov = images.FakeProvider()
    images.generate_missing(None, "c", get_doc=st.get_doc, patch=st.patch,
                            save_asset=st.save_asset, provider=prov)   # job None tolerado
    assert [c[0] for c in prov.calls] == ["T1", "p3"]
    images.generate_missing(Job(), "c", get_doc=st.get_doc, patch=st.patch, save_asset=st.save_asset,
                            provider=images.FakeProvider(), slide_ids=["s0"])  # s0 já tem imagem


def test_preset_por_modo_do_documento():
    d = _doc(2, format="9:16", design={"imageMode": "full"})
    st = Store(d)
    prov = images.FakeProvider()
    images.generate_missing(Job(), "c", get_doc=st.get_doc, patch=st.patch,
                            save_asset=st.save_asset, provider=prov)
    assert {c[1] for c in prov.calls} == {"story"}


def test_retry_unico_em_429(monkeypatch):
    class Instavel(images.FakeProvider):
        n = 0

        def generate(self, prompt, size_preset="", kind=""):
            Instavel.n += 1
            if Instavel.n == 1:
                raise images.ImageRetryable("limite", 429)
            return super().generate(prompt, size_preset, kind)
    esperas = []
    st = Store(_doc(1))
    out = images.generate_missing(Job(), "c", get_doc=st.get_doc, patch=st.patch, save_asset=st.save_asset,
                                  provider=Instavel(), sleep=esperas.append)
    assert esperas == [3] and out["done"] == 1 and out["errors"] == 0


def test_creditos_interrompe_o_lote():
    class SemCredito(images.FakeProvider):
        def generate(self, *a, **k):
            raise images.ImageCreditsError("A Gamma recusou por falta de créditos.")
    st = Store(_doc(3))
    out = images.generate_missing(Job(), "c", get_doc=st.get_doc, patch=st.patch,
                                  save_asset=st.save_asset, provider=SemCredito())
    assert out["errors"] == 3 and st.doc["status"] == "pronto"
