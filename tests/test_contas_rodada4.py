"""Rodada 4 da revisão do login por contas: o que não precisa do app inteiro.

  - achado 12: o `.env.example` com comentário na mesma linha de um valor
    vazio virava o valor da variável (reply_to, PUBLIC_URL, link do convite);
  - achado 16: as migrações rodavam com FK ligado, e uma migração no padrão de
    rebuild de tabela do SQLite apagava em cascata sessões, módulos e tokens.
"""
import os
import re
import sys

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import contas  # noqa: E402
from carousel import config as carousel_config  # noqa: E402
from contas import db, email_resend, sessoes, tokens, usuarios  # noqa: E402

_CONTAS_ENV = ("RESEND_API_KEY", "EMAIL_FROM", "EMAIL_REPLY_TO", "PUBLIC_URL")


# ── achado 12 ──────────────────────────────────────────────────────────────
def test_env_example_nao_tem_comentario_na_mesma_linha_de_valor_vazio():
    with open(os.path.join(_ROOT, ".env.example"), encoding="utf-8") as fh:
        ruins = [l for l in fh.read().splitlines() if re.match(r"^[A-Z_][A-Z0-9_]*=\s+#", l)]
    assert ruins == []


@pytest.mark.parametrize("linha, valor", [
    ("CHAVE_R4=                 # explicação", ""),
    ("CHAVE_R4=#", ""),
    ("CHAVE_R4=\t# explicação", ""),
    ("CHAVE_R4=valor   # explicação", "valor"),
    ("CHAVE_R4=#FF0000", "#FF0000"),                 # cor, sem espaço: é valor
    ('CHAVE_R4="# entre aspas"', "# entre aspas"),
])
def test_loader_trata_valor_que_comeca_com_comentario_como_vazio(tmp_path, monkeypatch, linha, valor):
    monkeypatch.delenv("CHAVE_R4", raising=False)
    f = tmp_path / ".env"
    f.write_text(linha + "\n", encoding="utf-8")
    carousel_config.load_env_file(str(f))
    assert os.environ.get("CHAVE_R4") == valor
    monkeypatch.delenv("CHAVE_R4", raising=False)


def test_env_example_copiado_com_os_obrigatorios_deixa_os_opcionais_vazios(tmp_path, monkeypatch):
    for v in _CONTAS_ENV:
        monkeypatch.delenv(v, raising=False)
    with open(os.path.join(_ROOT, ".env.example"), encoding="utf-8") as fh:
        texto = fh.read()
    texto = (texto.replace("RESEND_API_KEY=\n", "RESEND_API_KEY=re_teste\n")
                  .replace("EMAIL_FROM=\n", "EMAIL_FROM=Transcritor <nao-responda@dominio.org>\n"))
    f = tmp_path / ".env"
    f.write_text(texto, encoding="utf-8")
    carousel_config.load_env_file(str(f))
    try:
        cfg = contas.config()
        assert cfg.email_reply_to == "" and cfg.public_url == ""
        # sem PUBLIC_URL o e-mail fica desligado, e o link da CLI é relativo
        assert not email_resend.configurado()
        u = usuarios.criar("env-r4@teste.local")
        assert tokens.link(tokens.criar(u.id, "convite"), convite=True).startswith("/redefinir-senha?")
    finally:
        for v in _CONTAS_ENV:
            os.environ.pop(v, None)


# ── achado 16 ──────────────────────────────────────────────────────────────
def test_migracao_que_reconstroi_usuarios_nao_apaga_em_cascata(monkeypatch):
    u = usuarios.criar("dono-mig@teste.local", is_admin=True, modulos=["transcricoes"])
    sessoes.abrir(u.id)
    tokens.criar(u.id, "convite")
    with db.read() as c:
        sql = c.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'usuarios'"
                        ).fetchone()[0]
        antes = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for t in ("sessoes", "usuario_modulos", "tokens_senha")}
    assert all(antes.values()), antes
    # O padrão de rebuild do SQLite para mudar coluna/constraint de `usuarios`.
    novo = re.sub(r"^CREATE TABLE\s+\"?usuarios\"?", "CREATE TABLE usuarios_novo", sql)
    rebuild = (f"{novo};\nINSERT INTO usuarios_novo SELECT * FROM usuarios;\n"
               "DROP TABLE usuarios;\nALTER TABLE usuarios_novo RENAME TO usuarios")
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS + [rebuild])
    monkeypatch.setattr(db, "SCHEMA_VERSION", len(db.MIGRATIONS))
    db._ready.clear()
    assert db.schema_version() == len(db.MIGRATIONS)
    with db.read() as c:
        depois = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("sessoes", "usuario_modulos", "tokens_senha")}
        fk = c.execute("PRAGMA foreign_keys").fetchone()[0]
    assert depois == antes
    assert fk == 1                                        # as conexões normais seguem com FK


def test_migracao_que_quebra_referencia_e_recusada(monkeypatch):
    u = usuarios.criar("ref-mig@teste.local")
    sessoes.abrir(u.id)
    # Com FK desligado na migração, quem garante a integridade é o foreign_key_check.
    originais = list(db.MIGRATIONS)
    monkeypatch.setattr(db, "MIGRATIONS", originais + ["DELETE FROM usuarios"])
    monkeypatch.setattr(db, "SCHEMA_VERSION", len(db.MIGRATIONS))
    db._ready.clear()
    with pytest.raises(RuntimeError, match="referências quebradas"):
        db.schema_version()
    monkeypatch.setattr(db, "MIGRATIONS", originais)
    monkeypatch.setattr(db, "SCHEMA_VERSION", len(originais))
    db._ready.clear()
    assert usuarios.obter(u.id) is not None               # o ROLLBACK desfez tudo


# ── rodada 5: avisos de falha no boot saem com flush ───────────────────────
def test_avisos_de_falha_no_boot_saem_com_flush():
    """Com a saída indo para arquivo (nohup, launchd), print sem flush fica no
    buffer até o processo sair: "[contas] banco de contas não inicializou" —
    o motivo de ninguém conseguir entrar — nunca aparecia no log."""
    import ast
    with open(os.path.join(_ROOT, "whisper-app.py"), encoding="utf-8") as fh:
        arvore = ast.parse(fh.read())
    lifespan = next(n for n in ast.walk(arvore)
                    if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == "_lifespan")
    prints = [c for c in ast.walk(lifespan)
              if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "print"]
    assert prints
    sem_flush = [c.lineno for c in prints
                 if not any(k.arg == "flush" and getattr(k.value, "value", None) is True
                            for k in c.keywords)]
    assert sem_flush == [], sem_flush
