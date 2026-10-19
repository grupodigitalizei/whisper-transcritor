"""contas.dois_fatores: cadastro do TOTP, anti-reuso da janela, códigos de
recuperação e o desafio do segundo passo do login. Também contas.cripto e
contas.qr, que o cadastro usa.

Por que cada regra existe (todas vêm de bugs que o GC documenta):
  - iniciar não liga nada: trocar de aparelho não pode derrubar o 2FA que vale
    antes de o novo estar confirmado;
  - a janela aceita é queimada: um código visto por cima do ombro não serve de
    novo nos mesmos 90 s;
  - o desafio tem teto de tentativas E cada erro conta na trava por e-mail —
    sem isso, "login + 5 chutes" repetido dá chutes infinitos.
"""
import os
import sys
import time

import pytest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import ContaErro, cripto, db, dois_fatores as df, qr, tentativas, totp, usuarios  # noqa: E402


@pytest.fixture(autouse=True)
def _longe_da_virada_da_janela(monkeypatch):
    # Os códigos são calculados aqui com o relógio real; se o teste começasse a
    # 1 s da virada da janela de 30 s, "o código desta janela" mudaria no meio.
    resto = time.time() % totp.JANELA_S
    if resto > totp.JANELA_S - 4:
        time.sleep(totp.JANELA_S - resto + 0.1)
    for v in ("WHISPER_2FA_ADMIN", "WHISPER_2FA_DESAFIO_MIN", "WHISPER_2FA_DESAFIO_TENTATIVAS",
              "WHISPER_LOGIN_MAX_TENTATIVAS"):
        monkeypatch.delenv(v, raising=False)


def _cod(segredo, deslocamento=0):
    return totp.codigo_atual(segredo, time.time() + deslocamento * totp.JANELA_S)


def _usuario(email="dois@teste.local", **kw):
    return usuarios.criar(email, **kw)


def _ligado(u):
    """Liga o 2FA confirmando com o código da janela ANTERIOR (queima c-1),
    para que o código da janela atual ainda sirva no teste."""
    s = df.iniciar(u.id)
    assert df.confirmar(u.id, _cod(s, -1)) is True
    return s


def _linha(uid):
    with db.read() as c:
        return c.execute("SELECT * FROM usuarios WHERE id = ?", (uid,)).fetchone()


# ── cripto e qr ───────────────────────────────────────────────────────────
def test_cripto_ida_e_volta_e_ilegivel_vira_none():
    c = cripto.cifrar("JBSWY3DPEHPK3PXP")
    assert c != "JBSWY3DPEHPK3PXP" and "JBSWY3DPEHPK3PXP" not in c
    assert cripto.decifrar(c) == "JBSWY3DPEHPK3PXP"
    assert cripto.decifrar(None) is None
    assert cripto.decifrar("") is None
    assert cripto.decifrar("lixo-que-nao-e-fernet") is None


def test_qr_svg_ou_none_sem_segno():
    r = qr.svg_data_uri("otpauth://totp/x?secret=JBSWY3DPEHPK3PXP")
    try:
        import segno  # noqa: F401
    except ImportError:
        assert r is None
    else:
        assert r.startswith("data:image/svg+xml")


# ── cadastro ──────────────────────────────────────────────────────────────
def test_iniciar_nao_liga_e_grava_cifrado():
    u = _usuario()
    s = df.iniciar(u.id)
    assert usuarios.obter(u.id).totp_ativo is False
    assert usuarios.obter(u.id).totp_pendente is True
    linha = _linha(u.id)
    assert linha["totp_segredo"] is None
    assert linha["totp_pendente"] and s not in linha["totp_pendente"]
    assert cripto.decifrar(linha["totp_pendente"]) == s
    # pendente não serve para entrar
    assert df.confere(u.id, _cod(s)) is False


def test_confirmar_liga_e_queima_a_janela():
    u = _usuario()
    s = df.iniciar(u.id)
    assert df.confirmar(u.id, _cod(s)) is True
    v = usuarios.obter(u.id)
    assert v.totp_ativo is True and v.totp_pendente is False and v.totp_confirmado_em
    linha = _linha(u.id)
    assert linha["totp_pendente"] is None
    assert cripto.decifrar(linha["totp_segredo"]) == s and s not in linha["totp_segredo"]
    assert linha["totp_ultimo_contador"] == int(time.time() // 30)
    # o código usado para confirmar não serve para entrar depois
    assert df.confere(u.id, _cod(s)) is False
    assert df.confere(u.id, _cod(s, +1)) is True


def test_confirmar_codigo_errado_nao_liga():
    u = _usuario()
    s = df.iniciar(u.id)
    errado = "000000" if _cod(s) != "000000" else "111111"
    assert df.confirmar(u.id, errado) is False
    assert usuarios.obter(u.id).totp_ativo is False
    assert usuarios.obter(u.id).totp_pendente is True


def test_mesmo_codigo_nao_entra_duas_vezes_nem_janela_mais_velha():
    u = _usuario()
    s = _ligado(u)
    assert df.confere(u.id, _cod(s)) is True
    assert df.confere(u.id, _cod(s)) is False           # reuso
    assert df.confere(u.id, _cod(s, -1)) is False       # janela mais velha que a aceita
    assert df.confere(u.id, _cod(s, +1)) is True
    assert df.confere(u.id, _cod(s, +1)) is False


def test_trocar_de_aparelho_mantem_o_antigo_ate_confirmar():
    u = _usuario()
    antigo = _ligado(u)
    novo = df.iniciar(u.id)
    assert novo != antigo
    assert usuarios.obter(u.id).totp_ativo is True       # o que vale continua valendo
    assert df.confere(u.id, _cod(antigo)) is True
    assert df.confere(u.id, _cod(novo, +1)) is False     # o novo ainda não vale
    assert df.confirmar(u.id, _cod(novo, +1)) is True
    assert cripto.decifrar(_linha(u.id)["totp_segredo"]) == novo
    assert _linha(u.id)["totp_pendente"] is None


def test_cancelar_descarta_so_o_pendente():
    u = _usuario()
    s = _ligado(u)
    df.iniciar(u.id)
    df.cancelar(u.id)
    v = usuarios.obter(u.id)
    assert v.totp_ativo is True and v.totp_pendente is False
    assert cripto.decifrar(_linha(u.id)["totp_segredo"]) == s


def test_desligar_zera_tudo_e_queima_os_codigos():
    u = _usuario()
    _ligado(u)
    df.gerar_codigos(u.id)
    assert df.codigos_restantes(u.id) == 8
    df.desligar(u.id)
    linha = _linha(u.id)
    assert (linha["totp_segredo"], linha["totp_pendente"], linha["totp_confirmado_em"],
            linha["totp_ultimo_contador"]) == (None, None, None, None)
    assert usuarios.obter(u.id).totp_ativo is False
    assert df.codigos_restantes(u.id) == 0
    with db.read() as c:
        # marca, não apaga (histórico)
        assert c.execute("SELECT COUNT(*) FROM codigos_recuperacao WHERE usuario_id = ? AND usado_em IS NOT NULL",
                         (u.id,)).fetchone()[0] == 8


def test_chave_mestra_trocada_vira_cadastro_a_refazer(tmp_path):
    # Apagar a chave mestra torna o segredo ilegível: não pode virar 500, só
    # "código não confere" (a pessoa refaz o cadastro, ou o admin desliga).
    # O conftest devolve a chave dos testes depois.
    u = _usuario()
    s = _ligado(u)
    cripto.set_key_path(str(tmp_path / "outra-chave"))
    assert df.confere(u.id, _cod(s)) is False


# ── códigos de recuperação ───────────────────────────────────────────────
def test_gerar_codigos_formato_e_so_hash_no_banco():
    u = _usuario()
    _ligado(u)
    codigos = df.gerar_codigos(u.id)
    assert df.QTD_CODIGOS == 8 and len(codigos) == 8 and len(set(codigos)) == 8
    import re
    assert all(re.fullmatch(r"[0-9A-F]{4}-[0-9A-F]{4}", c) for c in codigos), codigos
    with db.read() as c:
        gravados = " ".join(r[0] for r in c.execute(
            "SELECT codigo_hash FROM codigos_recuperacao WHERE usuario_id = ?", (u.id,)))
    for cod in codigos:
        assert cod not in gravados and cod.replace("-", "") not in gravados


def test_codigo_de_recuperacao_uso_unico_com_e_sem_hifen():
    u = _usuario()
    _ligado(u)
    codigos = df.gerar_codigos(u.id)
    assert df.usar_codigo(u.id, codigos[0]) is True
    assert df.usar_codigo(u.id, codigos[0]) is False          # uso único
    sem_hifen = codigos[1].replace("-", "").lower()
    assert df.usar_codigo(u.id, sem_hifen) is True            # normaliza
    assert df.usar_codigo(u.id, " " + codigos[2].replace("-", " ") + " ") is True
    assert df.codigos_restantes(u.id) == 5
    assert df.usar_codigo(u.id, "ZZZZ-ZZZZ") is False
    assert df.usar_codigo(u.id, "") is False


def test_codigo_de_outra_pessoa_nao_serve():
    u = _usuario()
    v = _usuario("vizinho2@teste.local")
    _ligado(u)
    _ligado(v)
    cu = df.gerar_codigos(u.id)
    assert df.usar_codigo(v.id, cu[0]) is False
    assert df.usar_codigo(u.id, cu[0]) is True


def test_gerar_de_novo_invalida_os_anteriores():
    u = _usuario()
    _ligado(u)
    velhos = df.gerar_codigos(u.id)
    novos = df.gerar_codigos(u.id)
    assert df.usar_codigo(u.id, velhos[0]) is False
    assert df.usar_codigo(u.id, novos[0]) is True
    assert df.codigos_restantes(u.id) == 7


# ── exigência e estado ────────────────────────────────────────────────────
def test_exige_2fa_so_para_admin_sem_totp(monkeypatch):
    adm = _usuario("adm2fa@teste.local", is_admin=True)
    pub = _usuario("pub2fa@teste.local")
    assert df.exige_2fa(adm) is True
    assert df.exige_2fa(pub) is False
    monkeypatch.setenv("WHISPER_2FA_ADMIN", "0")
    assert df.exige_2fa(adm) is False
    monkeypatch.delenv("WHISPER_2FA_ADMIN")
    _ligado(adm)
    assert df.exige_2fa(usuarios.obter(adm.id)) is False


def test_estado():
    u = _usuario()
    e = df.estado(u)
    assert set(e) == {"totp_ativo", "totp_pendente", "totp_confirmado_em", "codigos_restantes", "exigido",
                      "admin_exige"}
    assert e["totp_ativo"] is False and e["codigos_restantes"] == 0 and e["exigido"] is False
    _ligado(u)
    df.gerar_codigos(u.id)
    e = df.estado(usuarios.obter(u.id))
    assert e["totp_ativo"] is True and e["codigos_restantes"] == 8 and e["totp_confirmado_em"]


# ── desafio do segundo passo ─────────────────────────────────────────────
def test_desafio_resolve_com_totp_e_e_uso_unico():
    u = _usuario()
    s = _ligado(u)
    tok = df.desafio_criar(u.id, ip="127.0.0.1", user_agent="ua")
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM desafios_2fa WHERE token_hash = ?", (tok,)).fetchone()[0] == 0
    quem, por_rec = df.desafio_resolver(tok, _cod(s))
    assert quem.id == u.id and por_rec is False
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, _cod(s, +1))
    assert (e.value.status, e.value.mensagem) == (401, "Código inválido ou expirado.")


def test_desafio_resolve_com_codigo_de_recuperacao():
    u = _usuario()
    _ligado(u)
    codigos = df.gerar_codigos(u.id)
    tok = df.desafio_criar(u.id)
    quem, por_rec = df.desafio_resolver(tok, codigos[3])
    assert quem.id == u.id and por_rec is True
    assert df.codigos_restantes(u.id) == 7


def test_desafio_um_por_usuario():
    u = _usuario()
    s = _ligado(u)
    primeiro = df.desafio_criar(u.id)
    segundo = df.desafio_criar(u.id)
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM desafios_2fa WHERE usuario_id = ? AND usado_em IS NULL",
                         (u.id,)).fetchone()[0] == 1
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(primeiro, _cod(s))
    assert e.value.status == 401
    assert df.desafio_resolver(segundo, _cod(s))[0].id == u.id


@pytest.mark.parametrize("token", ["", "inexistente", "x" * 500])
def test_desafio_inexistente_mesma_mensagem(token):
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(token, "123456")
    assert (e.value.status, e.value.mensagem) == (401, "Código inválido ou expirado.")


def test_desafio_teto_de_5_tentativas_e_429():
    u = _usuario()
    s = _ligado(u)
    tok = df.desafio_criar(u.id)
    certo = _cod(s)
    errado = "000000" if certo != "000000" else "111111"
    for _ in range(5):
        with pytest.raises(ContaErro) as e:
            df.desafio_resolver(tok, errado)
        assert e.value.status == 401 and e.value.mensagem == "Código inválido ou expirado."
    # a 6ª é barrada pelo teto ANTES de olhar o código — nem o certo entra
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, certo)
    assert e.value.status == 429 and e.value.mensagem.startswith("Muitas tentativas.")
    # e o desafio morreu: precisa voltar para e-mail e senha
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, certo)
    assert e.value.status == 401


def test_desafio_teto_vem_do_ambiente(monkeypatch):
    monkeypatch.setenv("WHISPER_2FA_DESAFIO_TENTATIVAS", "2")
    u = _usuario()
    s = _ligado(u)
    tok = df.desafio_criar(u.id)
    for _ in range(2):
        with pytest.raises(ContaErro):
            df.desafio_resolver(tok, "000000" if _cod(s) != "000000" else "111111")
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, _cod(s))
    assert e.value.status == 429


def test_erro_no_desafio_conta_na_trava_por_email():
    u = _usuario("chute@teste.local")
    s = _ligado(u)
    errado = "000000" if _cod(s) != "000000" else "111111"
    tok = df.desafio_criar(u.id)
    for _ in range(3):
        with pytest.raises(ContaErro):
            df.desafio_resolver(tok, errado)
    with db.read() as c:
        n = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ? AND conta = 1",
                      (tentativas.chave_email(u.email),)).fetchone()[0]
    assert n == 3


def test_login_mais_chutes_repetido_acaba_travando_o_email():
    # O achado D-2 do GC: sem contar na trava, "senha + 5 chutes" repetido daria
    # chutes infinitos. Com 8 falhas o e-mail tranca.
    u = _usuario("d2@teste.local")
    s = _ligado(u)
    errado = "000000" if _cod(s) != "000000" else "111111"
    for _ in range(2):
        tok = df.desafio_criar(u.id)
        for _ in range(4):
            with pytest.raises(ContaErro):
                df.desafio_resolver(tok, errado)
    assert tentativas.travado(u.email) is True


def test_desafio_aberto_antes_da_trava_nao_confere_codigo_depois_dela():
    # Desafio A aberto com o e-mail livre; as falhas chegam a 8 (trancado).
    # Antes, o A seguia conferindo TOTP de verdade e o código CERTO abria a
    # sessão durante a trava. Agora: 429 com os minutos, barrada (não conta)
    # e o desafio morre.
    u = _usuario("antes-da-trava@teste.local")
    s = _ligado(u)
    tok = df.desafio_criar(u.id)
    for _ in range(8):
        tentativas.registrar_falha(u.email)
    assert tentativas.travado(u.email)
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, _cod(s))
    assert e.value.status == 429 and e.value.mensagem.startswith("Muitas tentativas. Aguarde ")
    assert e.value.extra.get("retry_after", 0) >= 1
    with db.read() as c:
        contadas = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ? AND conta = 1",
                             (tentativas.chave_email(u.email),)).fetchone()[0]
        tentativas_desafio = c.execute("SELECT tentativas FROM desafios_2fa").fetchone()[0]
    assert contadas == 8                 # a barrada não empurra a soltura
    assert tentativas_desafio == 0       # nem gastou chute do desafio
    # o desafio morreu: passada a trava, é preciso entrar de novo pela senha
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, _cod(s))
    assert e.value.status == 401


def test_cenario_do_achado_dois_desafios_nao_passam_de_8_chutes():
    # A: 5 erros. B (5 < 8, o login abre): os erros 6, 7 e 8 são conferidos;
    # o 9º já encontra o e-mail trancado e volta 429 sem olhar o código, e o
    # 10º encontra o desafio morto (401 sem conferir nada).
    u = _usuario("doze@teste.local")
    s = _ligado(u)
    errado = "000000" if _cod(s) != "000000" else "111111"
    status = []
    for _ in range(2):
        tok = df.desafio_criar(u.id)
        for _ in range(5):
            with pytest.raises(ContaErro) as e:
                df.desafio_resolver(tok, errado)
            status.append(e.value.status)
    assert status == [401] * 8 + [429, 401]
    with db.read() as c:
        contadas = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ? AND conta = 1",
                             (tentativas.chave_email(u.email),)).fetchone()[0]
    assert contadas == 8                              # o teto da trava, não 10 (nem 12)


def test_desafio_invalido_nao_grava_auditoria():
    # A rota é anônima e a auditoria não se apaga por 90 dias: desafio
    # inventado não pode virar linha lá (era um jeito grátis de encher o banco).
    from contas import auditoria
    antes = len(auditoria.listar(500))
    for tok in ("", "x", "inventado-" * 10, "y" * 500):
        with pytest.raises(ContaErro):
            df.desafio_resolver(tok, "123456", ip="1.2.3.4", user_agent="u" * 300)
    assert len(auditoria.listar(500)) == antes


def test_codigo_errado_de_desafio_real_audita_com_o_dono():
    from contas import auditoria
    u = _usuario("audita-codigo@teste.local", nome="Dona do Desafio")
    s = _ligado(u)
    tok = df.desafio_criar(u.id)
    with pytest.raises(ContaErro):
        df.desafio_resolver(tok, "000000" if _cod(s) != "000000" else "111111",
                            ip="1.2.3.4", user_agent="pytest")
    linhas = [i for i in auditoria.listar() if i["texto"] == "Código de verificação incorreto"]
    assert len(linhas) == 1
    assert linhas[0]["alvo_id"] == u.id and linhas[0]["ator_nome"] == "Dona do Desafio"


def test_desafio_expira(monkeypatch):
    u = _usuario()
    s = _ligado(u)
    tok = df.desafio_criar(u.id)
    real = time.time()
    monkeypatch.setattr(db, "agora", lambda: real + 5 * 60 + 5)
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, _cod(s))
    assert (e.value.status, e.value.mensagem) == (401, "Código inválido ou expirado.")


def test_desafio_de_conta_desativada_nao_entra():
    u = _usuario()
    s = _ligado(u)
    tok = df.desafio_criar(u.id)
    with db.write() as c:
        c.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (u.id,))
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, _cod(s))
    assert e.value.status == 401


def test_desafios_purgar(monkeypatch):
    u = _usuario()
    _ligado(u)
    df.desafio_criar(u.id)
    real = time.time()
    monkeypatch.setattr(db, "agora", lambda: real + 30 * 86400)
    assert df.desafios_purgar() >= 1
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM desafios_2fa").fetchone()[0] == 0


# ── rodada 3, achado 4: código do aparelho antigo durante a troca ──────────
def test_codigo_do_aparelho_antigo_nao_entra_se_a_troca_confirma_no_meio(monkeypatch):
    """A troca de aparelho é confirmada entre a leitura do segredo e o UPDATE
    de `confere`: o código conferido contra o segredo ANTIGO não pode entrar,
    mesmo com o contador do `confirmar` (janela anterior) abaixo do dele."""
    u = _usuario()
    velho = _ligado(u)                       # contador gravado: c-1
    novo = df.iniciar(u.id)
    original = totp.contador_de
    disparou = []

    def gancho(segredo, codigo, em=None):
        r = original(segredo, codigo, em)
        if segredo == velho and not disparou:
            disparou.append(1)
            monkeypatch.setattr(totp, "contador_de", original)
            assert df.confirmar(u.id, _cod(novo, -1)) is True   # grava c-1 do novo
        return r

    monkeypatch.setattr(totp, "contador_de", gancho)
    assert df.confere(u.id, _cod(velho)) is False
    assert disparou
    assert cripto.decifrar(_linha(u.id)["totp_segredo"]) == novo
    assert df.confere(u.id, _cod(novo)) is True          # o aparelho novo entra


# ── rodada 3, achado 24: escritas do 2FA não alcançam outra conta ──────────
def test_desafio_criar_nao_mata_o_desafio_de_outra_conta():
    a, b = _usuario("desafio-a@teste.local"), _usuario("desafio-b@teste.local")
    _ligado(a)
    sb = _ligado(b)
    desafio_b = df.desafio_criar(b.id)
    df.desafio_criar(a.id)
    df.desafio_criar(a.id)
    assert df.desafio_resolver(desafio_b, _cod(sb))[0].id == b.id


def test_desligar_nao_queima_os_codigos_nem_o_2fa_de_outra_conta():
    a, b = _usuario("desliga-a@teste.local"), _usuario("desliga-b@teste.local")
    _ligado(a)
    sb = _ligado(b)
    df.gerar_codigos(a.id)
    cb = df.gerar_codigos(b.id)
    df.desligar(a.id)
    assert df.codigos_restantes(b.id) == 8
    assert usuarios.obter(b.id).totp_ativo is True
    assert cripto.decifrar(_linha(b.id)["totp_segredo"]) == sb
    assert df.usar_codigo(b.id, cb[0]) is True


def test_gerar_codigos_nao_queima_os_de_outra_conta():
    a, b = _usuario("gera-a@teste.local"), _usuario("gera-b@teste.local")
    _ligado(a)
    _ligado(b)
    cb = df.gerar_codigos(b.id)
    df.gerar_codigos(a.id)
    assert df.codigos_restantes(b.id) == 8
    assert df.usar_codigo(b.id, cb[0]) is True


# ── rodada r3: login com senha certa em loop; troca de aparelho ───────────
def test_desafio_abandonado_conta_na_trava_e_o_loop_de_login_tranca():
    # Quem tem a senha mas não o aplicativo repetia o login sem limite: cada
    # repetição matava o desafio da dona e não contava na trava (senha certa).
    from contas import acesso, config as _cfg
    u = _usuario("loop@teste.local")
    usuarios.definir_senha(u.id, "senha-do-loop-123456")
    _ligado(u)
    teto = _cfg().login_max_tentativas
    df.desafio_criar(u.id)                       # o da dona
    for _ in range(teto):                        # o atacante repete o login
        acesso.autenticar(u.email, "senha-do-loop-123456")
        df.desafio_criar(u.id)
    assert tentativas.travado(u.email) is True
    with pytest.raises(ContaErro) as e:
        acesso.autenticar(u.email, "senha-do-loop-123456")
    assert e.value.status == 429


def test_desafio_com_codigo_tentado_nao_conta_de_novo_ao_morrer():
    u = _usuario("ja-contou@teste.local")
    s = _ligado(u)
    errado = "000000" if _cod(s) != "000000" else "111111"
    tok = df.desafio_criar(u.id)
    with pytest.raises(ContaErro):
        df.desafio_resolver(tok, errado)         # 1 falha (o código errado)
    df.desafio_criar(u.id)                       # mata o A, que já contou
    with db.read() as c:
        n = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ? AND conta = 1",
                      (tentativas.chave_email(u.email),)).fetchone()[0]
    assert n == 1


def test_desafio_vencido_nao_conta_ao_morrer(monkeypatch):
    u = _usuario("vencido@teste.local")
    _ligado(u)
    df.desafio_criar(u.id)
    t = time.time() + 3600
    monkeypatch.setattr(db, "agora", lambda: t)
    df.desafio_criar(u.id)
    with db.read() as c:
        n = c.execute("SELECT COUNT(*) FROM tentativas_login WHERE email = ?",
                      (tentativas.chave_email(u.email),)).fetchone()[0]
    assert n == 0


def test_codigo_de_recuperacao_antigo_morre_no_confirmar_da_troca():
    # Troca de aparelho: `confirmar` promove o segredo novo; o código do papel
    # antigo não pode resolver um desafio entre ele e o `gerar_codigos` da rota
    # (a sessão nasceria com o segredo novo e sobreviveria ao `girar`).
    u = _usuario("troca-papel@teste.local")
    _ligado(u)
    antigos = df.gerar_codigos(u.id)
    tok = df.desafio_criar(u.id)
    novo = df.iniciar(u.id)
    assert df.confirmar(u.id, _cod(novo, -1)) is True
    assert df.codigos_restantes(u.id) == 0
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver(tok, antigos[0])
    assert e.value.status == 401


def test_confirmar_nao_promove_segredo_trocado_no_meio(monkeypatch):
    # Outra aba chama `iniciar` (segredo B) entre a leitura e o UPDATE de
    # `confirmar`, que conferiu o código do segredo A. Sem a guarda
    # `AND totp_pendente = ?`, o B — que ninguém cadastrou — virava o segredo
    # ativo e a dona ficava trancada atrás de um aplicativo que não existe.
    u = _usuario("meio-confirmar@teste.local")
    a = df.iniciar(u.id)
    original = totp.contador_de
    trocou = {}

    def gancho(segredo, codigo, em=None):
        r = original(segredo, codigo, em)
        if segredo == a and "b" not in trocou:
            monkeypatch.setattr(totp, "contador_de", original)
            trocou["b"] = df.iniciar(u.id)
        return r

    monkeypatch.setattr(totp, "contador_de", gancho)
    assert df.confirmar(u.id, _cod(a)) is False
    assert "b" in trocou
    linha = _linha(u.id)
    assert linha["totp_segredo"] is None and linha["totp_confirmado_em"] is None
    assert cripto.decifrar(linha["totp_pendente"]) == trocou["b"]
    # o cadastro que vale é o B, e ele confirma com o código dele
    assert df.confirmar(u.id, _cod(trocou["b"])) is True


# ── rodada 5 ───────────────────────────────────────────────────────────────
def test_desafios_purgar_mantem_desafio_aberto():
    from contas import rotas
    u = _usuario("desafio-vivo@teste.local")
    s = _ligado(u)
    d = df.desafio_criar(u.id)
    assert df.desafios_purgar() == 0
    rotas._purgar_silencioso()            # login de outra pessoa no meio do código desta
    usuario, por_rec = df.desafio_resolver(d, _cod(s))
    assert usuario.id == u.id and por_rec is False


def test_dois_codigos_validos_em_paralelo_abrem_uma_sessao_so(monkeypatch):
    """Os dois pedidos passam pela 1ª transação (contagem) antes de qualquer
    consumo; só o consumo condicional (`AND usado_em IS NULL`) barra o 2º."""
    u = _usuario("paralelo@teste.local")
    s = _ligado(u)
    papel = df.gerar_codigos(u.id)
    d = df.desafio_criar(u.id)
    original = df.confere
    vez = []

    def confere(uid, codigo):
        vez.append(1)
        if len(vez) == 1:
            # o outro pedido (código do papel) termina inteiro enquanto este confere
            outro, por_rec, _c = df.desafio_resolver_para_sessao(d, papel[0])
            assert outro.id == u.id and por_rec is True
        return original(uid, codigo)
    monkeypatch.setattr(df, "confere", confere)
    with pytest.raises(ContaErro) as e:
        df.desafio_resolver_para_sessao(d, _cod(s))
    assert e.value.status == 401
