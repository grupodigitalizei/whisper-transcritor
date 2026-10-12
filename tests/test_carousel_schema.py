import json

import pytest
from pydantic import ValidationError

from carousel import schema as S
from carousel.schema import (Carousel, CarouselUpdate, Design, Roteiro, RoteiroInvalido,
                             validate_roteiro)
from carousel.styles import KINDS


def _slide(kind, title="Titulo curto", highlight="", **kw):
    d = {"kind": kind, "title": title, "body": "texto", "highlight": highlight,
         "image_prompt": "foto", "image_query": "q", "video_timestamp": 0,
         "goal": "g", "image_layout": "half"}
    d.update(kw)
    return d


def _roteiro(slides=None, **score):
    sc = {"gancho": 89, "clareza": 94, "curiosidade": 87, "valor": 82, "cta": 88, "comentario": "ok"}
    sc.update(score)
    if slides is None:
        kinds = ["capa", "contexto", "desenvolvimento", "virada", "desenvolvimento", "insight", "cta"]
        slides = [_slide(k) for k in kinds]
    return Roteiro.model_validate({
        "titulo": "Além da primeira impressão", "idioma": "pt-BR", "tipo": "reflexao",
        "analise": {"assunto": "", "mensagem": "", "publico": "", "problema": "", "solucao": "",
                    "argumentos": [], "exemplos": [], "dados": [], "frases": [],
                    "cta_original": "", "tom": "", "objetivo": ""},
        "score": sc, "slides": slides})


def test_roteiro_aceita_formato_real_7_slides():
    r = _roteiro()
    assert len(r.slides) == 7 and r.tipo == "reflexao"
    r2, w = validate_roteiro(r)
    assert w == [] and r2 is not r


def test_roteiro_rejeita_kind_e_campo_faltando():
    with pytest.raises(ValidationError):
        _roteiro([_slide("inexistente")])
    bad = _slide("capa"); del bad["goal"]
    with pytest.raises(ValidationError):
        _roteiro([bad])


def test_validate_ajusta_capa_e_cta():
    r = _roteiro([_slide("contexto")] * 5)
    r2, w = validate_roteiro(r)
    assert r2.slides[0].kind == "capa" and r2.slides[-1].kind == "cta"
    assert len(w) == 2
    assert r.slides[0].kind == "contexto"  # não muta o original


def test_validate_scores_clampados():
    r2, w = validate_roteiro(_roteiro(gancho=150, cta=-5))
    assert r2.score.gancho == 100 and r2.score.cta == 0
    assert len(w) == 2


def test_validate_highlight_fora_do_titulo_e_titulo_longo():
    slides = [_slide("capa", "Parece um transtorno", highlight="PARECE"),
              _slide("contexto", "x", highlight="inexistente"),
              _slide("desenvolvimento", " ".join(["palavra"] * 13)),
              _slide("insight"), _slide("cta")]
    r2, w = validate_roteiro(_roteiro(slides))
    assert r2.slides[0].highlight == "PARECE"  # case-insensitive mantém
    assert r2.slides[1].highlight == ""
    assert any("13 palavras" in x for x in w)


def test_validate_quantidade_slides():
    with pytest.raises(RoteiroInvalido):
        validate_roteiro(_roteiro([_slide("capa"), _slide("cta")]))
    assert issubclass(RoteiroInvalido, ValueError)
    _, w = validate_roteiro(_roteiro([_slide("capa"), _slide("insight"), _slide("cta")]))
    assert any("3 slides" in x for x in w)
    many = [_slide("capa")] + [_slide("insight")] * 10 + [_slide("cta")]
    _, w = validate_roteiro(_roteiro(many))
    assert any("12 slides" in x for x in w)
    with pytest.raises(RoteiroInvalido):
        validate_roteiro(_roteiro([_slide("insight")] * 21))


def test_json_schema_roteiro_utilizavel():
    sch = Roteiro.model_json_schema()
    txt = json.dumps(sch)
    for proibido in ("minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems", "anyOf", "oneOf"):
        assert proibido not in txt, proibido
    # $ref só para $defs não recursivos
    defs = sch["$defs"]
    assert set(defs) == {"Analise", "Score", "SlideRoteiro"}
    for name, d in defs.items():
        assert f"#/$defs/{name}" not in json.dumps(d)
    assert set(sch["required"]) == set(Roteiro.model_fields)
    for d in defs.values():
        assert set(d["required"]) == set(d["properties"])
    assert defs["SlideRoteiro"]["properties"]["kind"]["enum"] == list(KINDS)


def test_update_ignora_campos_do_servidor():
    u = CarouselUpdate.model_validate({
        "version": 3, "title": "T", "status": "pronto", "usage": {"a": 1}, "analysis": {"x": 1},
        "share": {"token": "abc"}, "id": "zzz",
        "identity": {"name": "A", "handle": "@a", "extra": 1}, "owner": "public",
        "look": {"bg": "#000000", "extra": 1},
        "slides": [{"id": "ab12", "kind": "capa", "title": "t", "image": "x.jpg", "status": "ok"}]})
    # v2: identidade é por referência (identity_id); o dono nunca vem do cliente.
    assert u.changes().keys() == {"title", "look", "slides"}
    assert not hasattr(u, "status") and not hasattr(u, "share") and not hasattr(u, "owner")
    assert u.version == 3
    assert "extra" not in u.changes()["look"]


def test_update_limites():
    def bad(**kw):
        with pytest.raises(ValidationError):
            CarouselUpdate.model_validate(kw)
    bad(title="x" * 201)
    bad(style="nao_existe")
    bad(format="16:9")
    bad(slides=[{"title": "x" * 301}])
    bad(slides=[{"body": "x" * 2001}])
    bad(slides=[{"kind": "capa"}] * 21)
    bad(slides=[{"design": {"bg": "red"}}])
    bad(slides=[{"design": {"bg": "#12345"}}])
    bad(slides=[{"design": {"imageHeight": 2.1}}])
    bad(slides=[{"design": {"imageHeight": 0.3}}])
    bad(slides=[{"design": {"titleWidth": 1.2}}])
    bad(slides=[{"design": {"bodyWidth": 0.3}}])
    bad(slides=[{"design": {"imageMode": "tiny"}}])
    ok = CarouselUpdate.model_validate({"title": "x" * 200, "format": "9:16", "style": "twitter",
        "slides": [{"design": {"bg": "#AaBb09", "imageHeight": 2, "titleWidth": 1.15, "imageMode": "card"}}]})
    assert ok.slides[0].id and len(ok.slides[0].id) == 8


def test_limite_20_slides():
    CarouselUpdate.model_validate({"slides": [{"kind": "capa"}] * 20})
    assert S.HARD_MAX_SLIDES == 20


def test_design_todos_opcionais_e_carousel():
    d = Design()
    assert d.bg is None and d.titleHighlights == []
    c = Carousel(id=S.new_carousel_id(), slides=[{"id": S.new_slide_id()}])
    assert c.status == "criando" and c.slides[0].design.align is None
    json.dumps(c.model_dump())


def test_ids_e_validadores():
    assert len(S.new_slide_id()) == 8 and len(S.new_carousel_id()) == 12
    assert S.new_slide_id() != S.new_slide_id()
    assert S.valid_cid(S.new_carousel_id())
    for bad in ("", "../etc", "ABCDEF123456", "abc", None, "a" * 13):
        assert not S.valid_cid(bad)
    assert S.valid_asset_name("avatar-1.png") and S.valid_asset_name("a")
    for bad in ("../x", ".x", "A.png", "a/b", "", "a" * 82, "a..b", None):
        assert not S.valid_asset_name(bad), bad
