#!/usr/bin/env python3
"""Restos do login antigo que outros módulos ainda usam — a autenticação mora em `contas/`.

O login por senha compartilhada (uma senha para o admin, outra para a equipe,
sessões num JSON) foi substituído por contas individuais com e-mail e senha,
sessões no servidor, 2FA e permissão por módulo — ver o pacote `contas/` e
docs/PLANO-login-contas.md.

Por que este arquivo continua existindo:

  • `apikeys.py` e `webhooks.py` gravam os arquivos deles com
    `_atomic_write_json` (escrita atômica, 0600) e leem com `_read_json`. Mover
    essas duas funções mexeria em módulos que não têm nada a ver com o login.
  • `ROLE_ADMIN`/`ROLE_PUBLIC` são os valores de `request.state.role` que o
    resto do app inteiro compara (dono de carrossel, vídeos salvos, itens
    públicos). Continuam valendo: uma conta admin tem papel "admin", qualquer
    outra conta tem papel "public" (vê só o acervo público, como a equipe hoje).

O que NÃO existe mais aqui: senhas, hash, sessões e o freio global de
tentativas. `auth.json` e `sessions.json` ficam parados no disco e são
ignorados — nada é apagado automaticamente.
"""
from __future__ import annotations
import os, json, secrets

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR   = os.path.join(SCRIPT_DIR, ".whisper_data")

ROLE_ADMIN  = "admin"
ROLE_PUBLIC = "public"
ROLES       = (ROLE_ADMIN, ROLE_PUBLIC)


# ── util (usado por apikeys.py e webhooks.py) ──────────────────
def _atomic_write_json(path: str, data) -> None:
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".tmp_auth_{secrets.token_hex(6)}.json")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        # 0600: só o dono lê. Quem usa isto guarda chave de API (hash) e
        # segredo de webhook — merecem o mesmo cuidado de um ~/.ssh.
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _read_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, ValueError, OSError):
        return default
