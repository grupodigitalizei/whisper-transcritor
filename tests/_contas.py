"""Atalhos de teste para contas e sessões (login por e-mail, seção 13.0 do plano).

    from _contas import sessao, criar_usuario
    cookies = sessao("admin")                    # {"wt_sessao": ..., "wt_csrf": ...}
    chamar(wa.app, "POST", "/api/...", cookies=cookies)   # o _asgi copia o CSRF sozinho

O banco é o temporário que a fixture `_contas_isoladas` (conftest.py) liga em cada
teste — nada aqui toca em .whisper_data/contas.

Os imports de `contas` ficam dentro das funções de propósito: um erro de import no
topo deste arquivo viraria erro de COLETA em todo teste que o importa, e o pytest para
a suíte inteira na coleta. Assim, se `contas` quebrar, só os testes que de fato usam
estes atalhos falham — com a mensagem do import.
"""
import itertools

_seq = itertools.count(1)


def _exigir_banco_isolado() -> None:
    """Estes atalhos só servem para banco temporário. Fora da fixture `_contas_isoladas`
    — `--noconftest`, ou um script avulso importando este arquivo para tirar cookies
    contra o servidor local — eles criariam contas `*@teste.local` e sessões "pytest"
    no .whisper_data/contas real, que é o banco do servidor de teste. Vale também fora
    do pytest, onde a trava de `contas.db.base_dir()` não alcança."""
    from contas import db

    if db._base_dir is None:
        raise RuntimeError(
            "tests/_contas.py: banco de contas não isolado (contas.db.set_base_dir não foi "
            "chamado). Estes atalhos não gravam no banco real; para uma conta no servidor "
            "local, use `python -m contas.cli`.")


def _papel_admin(papel: str) -> bool:
    # "admin" é o mesmo valor de auth.ROLE_ADMIN e contas.PAPEL_ADMIN.
    return papel == "admin"


def criar_usuario(papel: str = "public", *, email: "str | None" = None, nome: str = "",
                  senha: "str | None" = None, modulos=None, totp: bool = False):
    """Cria a conta e devolve o `Usuario` já relido do banco.

    Sem `senha`, a conta nasce sem senha (como um convidado) — de propósito: o scrypt
    custa ~32 MB e dezenas de ms por hash, e a maioria dos testes só precisa da sessão.
    `email` None gera um único por chamada (f"{papel}-{n}@teste.local").
    `totp=True` liga o 2FA com um segredo novo, já confirmado e sem janela queimada
    (o primeiro código vale para entrar); o segredo sai em `usuario_totp_segredo(u.id)`."""
    _exigir_banco_isolado()
    from contas import usuarios

    if email is None:
        email = f"{papel}-{next(_seq)}@teste.local"
    u = usuarios.criar(email, nome, is_admin=_papel_admin(papel), senha=senha, modulos=modulos)
    if totp:
        _ligar_totp(u.id)
    return usuarios.obter(u.id)


def _ligar_totp(usuario_id: int) -> str:
    """Grava o 2FA direto no banco, pelo esquema da migração 1: o caminho normal
    (dois_fatores.confirmar) queima a janela do código usado, e o teste teria de
    esperar a próxima para entrar. Aqui o 2FA nasce ativo e com o contador limpo."""
    _exigir_banco_isolado()
    from contas import cripto, db, totp

    segredo = totp.gerar_segredo()
    with db.write() as c:
        c.execute("UPDATE usuarios SET totp_segredo = ?, totp_pendente = NULL, "
                  "totp_confirmado_em = ?, totp_ultimo_contador = NULL WHERE id = ?",
                  (cripto.cifrar(segredo), db.agora(), usuario_id))
    return segredo


def sessao_de(usuario) -> dict:
    """Abre uma sessão para a conta (aceita `Usuario` ou id) e devolve os cookies."""
    _exigir_banco_isolado()
    import contas
    from contas import sessoes

    uid = usuario if isinstance(usuario, int) else usuario.id
    token, csrf = sessoes.abrir(uid, ip="127.0.0.1", user_agent="pytest")
    return {contas.COOKIE_SESSAO: token, contas.COOKIE_CSRF: csrf}


def sessao(papel: str = "public", **kw) -> dict:
    """Conta nova (sem senha, para não pagar scrypt) + sessão aberta.
    Devolve os cookies {"wt_sessao": token, "wt_csrf": csrf}. `kw` vai para criar_usuario
    (email, nome, modulos, totp…)."""
    return sessao_de(criar_usuario(papel, **kw))


def usuario_totp_segredo(usuario_id: int) -> str:
    """Segredo TOTP que vale para a conta, decifrado do banco."""
    _exigir_banco_isolado()
    from contas import cripto, db

    with db.read() as c:
        linha = c.execute("SELECT totp_segredo FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
    segredo = cripto.decifrar(linha["totp_segredo"]) if linha else None
    assert segredo, f"a conta {usuario_id} não tem 2FA ligado"
    return segredo


def codigo_totp(segredo: str, deslocamento: int = 0) -> str:
    """Código da janela atual + `deslocamento` janelas (−1 = anterior, 1 = próxima).

    O relógio é o `contas.db.agora()` — o ponto único que os testes trocam — para que
    um teste que adianta o relógio do banco gere o código do mesmo instante que o
    servidor confere."""
    from contas import db, totp

    return totp.codigo_atual(segredo, em=db.agora() + deslocamento * totp.JANELA_S)
