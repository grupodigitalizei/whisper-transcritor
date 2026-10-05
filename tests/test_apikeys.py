"""apikeys.py: formato, hash em disco, verificação, rate limit e freio."""
import json
import os
import re
import time
from collections import deque

import pytest


@pytest.fixture
def ak(tmp_path, monkeypatch):
    import apikeys
    monkeypatch.setattr(apikeys, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(apikeys, "KEYS_FILE", str(tmp_path / "api_keys.json"))
    monkeypatch.setattr(apikeys, "_keys", {})
    monkeypatch.setattr(apikeys, "_loaded", False)
    monkeypatch.setattr(apikeys, "_file_mtime", 0.0)
    monkeypatch.setattr(apikeys, "_dirty", False)
    monkeypatch.setattr(apikeys, "_last_flush", 0.0)
    monkeypatch.setattr(apikeys, "_rate", {})
    monkeypatch.setattr(apikeys, "_invalid", [])
    monkeypatch.setattr(apikeys, "_invalid_locked_until", 0.0)
    monkeypatch.setattr(apikeys, "_usage", deque(maxlen=200))
    return apikeys


def test_formato_da_chave(ak):
    rec, chave = ak.create_key("integração", "desc")
    m = ak.KEY_RE.match(chave)
    assert m and m.group(1) == rec["id"]
    assert re.match(r"^wt_live_[0-9a-f]{8}_[A-Za-z0-9_-]{40,}$", chave)
    assert rec["prefix"] == f"wt_live_{rec['id']}"
    assert "hash" not in rec


def test_arquivo_guarda_so_o_hash(ak):
    rec, chave = ak.create_key("x")
    bruto = open(ak.KEYS_FILE, encoding="utf-8").read()
    assert chave not in bruto
    assert chave.split("_", 3)[3] not in bruto
    dados = json.loads(bruto)
    assert dados[rec["id"]]["hash"] == ak._hash(chave)
    assert oct(os.stat(ak.KEYS_FILE).st_mode & 0o777) == "0o600"


def test_verify_ok_revogada_inexistente_e_segredo_errado(ak):
    rec, chave = ak.create_key("a")
    assert ak.verify(chave) == rec["id"]
    # segredo errado, mesmo kid
    errada = chave[:-3] + ("aaa" if not chave.endswith("aaa") else "bbb")
    assert ak.verify(errada) is None
    # kid inexistente
    assert ak.verify("wt_live_00000000_" + "A" * 43) is None
    # lixo / vazio
    assert ak.verify("lixo") is None and ak.verify("") is None and ak.verify(None) is None
    # revogada
    assert ak.revoke(rec["id"]) is True
    assert ak.verify(chave) is None
    assert ak.revoke("naoexiste") is False


def test_revogada_mantem_registro(ak):
    rec, _ = ak.create_key("a")
    ak.revoke(rec["id"])
    itens = ak.list_keys()
    assert len(itens) == 1 and itens[0]["revoked_at"]


def test_list_keys_sem_hash(ak):
    ak.create_key("a")
    ak.create_key("b")
    itens = ak.list_keys()
    assert len(itens) == 2
    assert all("hash" not in i for i in itens)


def test_validacao_de_nome_e_limite(ak, monkeypatch):
    with pytest.raises(ValueError):
        ak.create_key("")
    with pytest.raises(ValueError):
        ak.create_key("x" * 61)
    with pytest.raises(ValueError):
        ak.create_key("ok", "d" * 201)
    monkeypatch.setattr(ak, "MAX_ACTIVE", 2)
    ak.create_key("1")
    r2, _ = ak.create_key("2")
    with pytest.raises(ValueError):
        ak.create_key("3")
    ak.revoke(r2["id"])  # revogada libera vaga
    ak.create_key("3")


def test_rate_limit_geral_e_criacao(ak, monkeypatch):
    monkeypatch.setattr(ak, "RATE_PER_MIN", 3)
    monkeypatch.setattr(ak, "CREATE_PER_MIN", 2)
    assert ak.check_rate("k1")[0] and ak.check_rate("k1")[0] and ak.check_rate("k1")[0]
    ok, retry = ak.check_rate("k1")
    assert not ok and retry >= 1
    assert ak.check_rate("k2", is_create=True)[0]
    assert ak.check_rate("k2", is_create=True)[0]
    ok, retry = ak.check_rate("k2", is_create=True)
    assert not ok and retry >= 1
    # outra chave não é afetada
    assert ak.check_rate("k3")[0]


def test_rate_limit_janela_desliza(ak, monkeypatch):
    monkeypatch.setattr(ak, "RATE_PER_MIN", 1)
    assert ak.check_rate("k")[0]
    assert not ak.check_rate("k")[0]
    ak._rate[("k", "all")] = deque([time.time() - 61])
    assert ak.check_rate("k")[0]


def test_bloqueio_de_invalidos_nao_barra_chave_valida(ak):
    _, chave = ak.create_key("a")
    assert ak.invalid_locked_for() == 0
    for _ in range(ak._INVALID_MAX):
        ak.record_invalid()
    assert ak.invalid_locked_for() > 0
    assert ak.verify(chave) is not None   # válida continua passando
    assert ak.verify("wt_live_00000000_" + "A" * 43) is None


def test_touch_atualiza_uso_e_grava_no_maximo_a_cada_60s(ak):
    rec, _ = ak.create_key("a")
    ak.touch(rec["id"], "GET", "/api/v1/me", 200)
    itens = ak.list_keys()
    assert itens[0]["last_used_at"] and itens[0]["use_count"] == 1
    assert itens[0]["last_used_path"] == "/api/v1/me"
    # create_key acabou de gravar → touch não regrava ainda
    em_disco = json.load(open(ak.KEYS_FILE))
    assert em_disco[rec["id"]]["use_count"] == 0
    ak.flush()
    em_disco = json.load(open(ak.KEYS_FILE))
    assert em_disco[rec["id"]]["use_count"] == 1


def test_touch_grava_depois_de_60s(ak):
    rec, _ = ak.create_key("a")
    ak._last_flush = time.time() - 61
    ak.touch(rec["id"], "GET", "/x", 200)
    assert json.load(open(ak.KEYS_FILE))[rec["id"]]["use_count"] == 1


def test_recent_usage_sem_segredos(ak):
    rec, _ = ak.create_key("a")
    for i in range(3):
        ak.touch(rec["id"], "GET", f"/api/v1/p{i}", 200)
    uso = ak.recent_usage(2)
    assert [u["path"] for u in uso] == ["/api/v1/p2", "/api/v1/p1"]
    assert set(uso[0]) == {"ts", "kid", "method", "path", "status"}


def test_chave_criada_por_outro_processo_e_vista_sem_reiniciar(ak):
    _, k1 = ak.create_key("a")
    assert ak.verify(k1)
    # simula outro processo gravando uma chave nova direto no arquivo
    dados = json.load(open(ak.KEYS_FILE))
    novo = "wt_live_abcdef12_" + "B" * 43
    dados["abcdef12"] = {"id": "abcdef12", "name": "ext", "hash": ak._hash(novo),
                         "created_at": 1.0, "revoked_at": None, "use_count": 0}
    time.sleep(0.01)
    ak.auth._atomic_write_json(ak.KEYS_FILE, dados)
    os.utime(ak.KEYS_FILE, (time.time() + 5, time.time() + 5))
    assert ak.verify(novo) == "abcdef12"
    # e o flush do processo principal não apaga a chave externa
    ak.flush()
    ak.touch(ak.verify(k1), "GET", "/x", 200)
    ak.flush()
    assert "abcdef12" in json.load(open(ak.KEYS_FILE))


def test_revogacao_feita_por_outro_processo_vale_sem_reiniciar(ak):
    rec, chave = ak.create_key("a")
    assert ak.verify(chave)
    dados = json.load(open(ak.KEYS_FILE))
    dados[rec["id"]]["revoked_at"] = time.time()
    ak.auth._atomic_write_json(ak.KEYS_FILE, dados)
    os.utime(ak.KEYS_FILE, (time.time() + 5, time.time() + 5))
    assert ak.verify(chave) is None
