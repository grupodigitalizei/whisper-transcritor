"""contas.tentativas (trava por e-mail, janela deslizante) e contas.acesso
(autenticar com mensagem e custo uniformes).

O modelo é o do GC: 8 falhas em 15 minutos trancam o e-mail, INCLUSIVE para a
senha certa — senão a trava só atrasaria quem já adivinhou. A tentativa que a
trava barra é registrada, mas não conta: se contasse, quem insiste ficaria
trancado para sempre (cada tentativa empurraria a soltura).

IP não entra em lugar nenhum: atrás do Tailscale Funnel todo request chega
como 127.0.0.1.
"""
import os
import sys
import time

import pytest
import threading

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from contas import ContaErro, acesso, auditoria, db, tentativas, usuarios  # noqa: E402

EMAIL = "trava@teste.local"
SENHA = "senha-certa-do-teste"


@pytest.fixture
def relogio(monkeypatch):
    estado = {"t": time.time()}
    monkeypatch.setattr(db, "agora", lambda: estado["t"])
    monkeypatch.delenv("WHISPER_LOGIN_MAX_TENTATIVAS", raising=False)
    monkeypatch.delenv("WHISPER_LOGIN_TRAVA_MIN", raising=False)

    class R:
        def ir(self, segundos_desde_o_inicio):
            estado["t"] = self.t0 + segundos_desde_o_inicio
        t0 = estado["t"]
    return R()


def _falhas(n, a_cada=60, relogio=None, email=EMAIL):
    """n falhas, uma a cada `a_cada` segundos a partir do instante 0."""
    for i in range(n):
        if relogio is not None:
            relogio.ir(i * a_cada)
        tentativas.registrar_falha(email)


def _linhas(email=EMAIL):
    with db.read() as c:
        return [tuple(r) for r in c.execute(
            "SELECT conta FROM tentativas_login WHERE email = ? ORDER BY id", (tentativas.chave_email(email),))]


# ── trava ─────────────────────────────────────────────────────────────────
def test_sete_falhas_nao_travam_oito_travam(relogio):
    _falhas(7, relogio=relogio)
    assert tentativas.travado(EMAIL) is False
    assert tentativas.minutos_restantes(EMAIL) == 0
    assert tentativas.frase_espera(EMAIL) == ""
    tentativas.registrar_falha(EMAIL)
    assert tentativas.travado(EMAIL) is True


def test_trava_e_por_email_e_ignora_maiusculas(relogio):
    _falhas(8, relogio=relogio)
    assert tentativas.travado("TRAVA@Teste.Local ") is True
    assert tentativas.travado("outra-pessoa@teste.local") is False


def test_janela_deslizante_minutos_restantes(relogio):
    # falhas nos minutos 0..7; a 8ª mais nova (a do minuto 0) sai da janela no
    # minuto 15. No minuto 7 faltam 8.
    _falhas(8, relogio=relogio)
    relogio.ir(7 * 60)
    assert tentativas.minutos_restantes(EMAIL) == 8
    assert abs(tentativas.segundos_restantes(EMAIL) - 480) <= 1
    assert tentativas.frase_espera(EMAIL).startswith("Aguarde 8 minuto")
    relogio.ir(14 * 60 + 30)
    assert tentativas.minutos_restantes(EMAIL) == 1      # teto para cima, piso 1
    relogio.ir(15 * 60 + 5)
    assert tentativas.travado(EMAIL) is False
    assert tentativas.minutos_restantes(EMAIL) == 0
    assert tentativas.segundos_restantes(EMAIL) == 0


def test_janela_deslizante_solta_pela_oitava_mais_nova(relogio):
    # 10 falhas (minutos 0..9): quem solta é a 8ª mais nova, a do minuto 2 —
    # sai da janela no minuto 17. A falha mais antiga não manda na soltura.
    _falhas(10, relogio=relogio)
    relogio.ir(10 * 60)
    assert tentativas.minutos_restantes(EMAIL) == 7
    relogio.ir(16 * 60 + 30)
    assert tentativas.travado(EMAIL) is True
    relogio.ir(17 * 60 + 5)
    assert tentativas.travado(EMAIL) is False


def test_barrada_nao_conta_nem_empurra_a_soltura(relogio):
    _falhas(8, relogio=relogio)
    for minuto in (9, 10, 11, 12, 13, 14):
        relogio.ir(minuto * 60)
        tentativas.registrar_barrada(EMAIL)
    # a barrada não é gravada: nenhuma linha nova, só as 8 falhas
    assert [c for (c,) in _linhas()] == [1] * 8
    relogio.ir(14 * 60)
    assert tentativas.minutos_restantes(EMAIL) == 1
    relogio.ir(15 * 60 + 5)
    assert tentativas.travado(EMAIL) is False


def test_limite_e_janela_vem_do_ambiente(relogio, monkeypatch):
    monkeypatch.setenv("WHISPER_LOGIN_MAX_TENTATIVAS", "3")
    monkeypatch.setenv("WHISPER_LOGIN_TRAVA_MIN", "2")
    _falhas(3, a_cada=1, relogio=relogio)
    assert tentativas.travado(EMAIL) is True
    relogio.ir(2 * 60 + 5)
    assert tentativas.travado(EMAIL) is False


# ── e-mail gigante ────────────────────────────────────────────────────────
def test_email_gigante_e_cortado_na_chave():
    # Um e-mail de 1 MB por tentativa encheria o disco; a chave guarda 120
    # caracteres e diz quanto sobrou.
    email = "A" * 300 + "@teste.local"
    chave = tentativas.chave_email(email)
    normal = email.strip().lower()
    assert tentativas.EMAIL_NO_REGISTRO == 120
    assert chave.startswith(normal[:120])
    assert chave.endswith(f"(+{len(normal) - 120} caracteres)")
    assert len(chave) < 160
    assert tentativas.chave_email("  Curto@Teste.Local ") == "curto@teste.local"


def test_email_gigante_gravado_cortado_e_ainda_trava(relogio):
    email = "b" * 5000 + "@teste.local"
    _falhas(8, relogio=relogio, email=email)
    with db.read() as c:
        maior = c.execute("SELECT MAX(LENGTH(email)) FROM tentativas_login").fetchone()[0]
    assert maior < 160
    assert tentativas.travado(email) is True


def test_purgar_apaga_linhas_de_mais_de_um_dia(relogio):
    _falhas(3, relogio=relogio)
    relogio.ir(86400 + 600)          # as 3 (minutos 0, 1 e 2) passaram de 1 dia
    tentativas.registrar_falha("recente@teste.local")
    assert tentativas.purgar() == 3
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM tentativas_login").fetchone()[0] == 1


# ── acesso.autenticar ─────────────────────────────────────────────────────
@pytest.fixture
def conta():
    return usuarios.criar(EMAIL, "Pessoa Trava", senha=SENHA)


def test_autenticar_senha_certa_devolve_usuario(conta):
    u = acesso.autenticar("  TRAVA@teste.local ", SENHA)
    assert u.id == conta.id


def test_mensagem_igual_para_email_inexistente_senha_errada_e_sem_senha(conta):
    usuarios.criar("convidado@teste.local")                  # sem senha ainda
    inativo = usuarios.criar("inativo@teste.local", senha=SENHA)
    usuarios.atualizar(inativo.id, ativo=False)
    erros = []
    for email, senha in ((EMAIL, "senha-errada-123"), ("ninguem@teste.local", SENHA),
                         ("convidado@teste.local", SENHA), ("inativo@teste.local", SENHA),
                         (EMAIL, "x" * 300)):
        with pytest.raises(ContaErro) as e:
            acesso.autenticar(email, senha)
        erros.append((e.value.status, e.value.mensagem, e.value.extra))
    assert all(x == (401, "E-mail ou senha incorretos.", {}) for x in erros), erros


def test_falha_audita_sem_a_senha(conta):
    with pytest.raises(ContaErro):
        acesso.autenticar(EMAIL, "senha-errada-unica-987")
    itens = [i for i in auditoria.listar() if i["texto"].startswith("Tentativa de login inválida")]
    assert itens
    assert "senha-errada-unica-987" not in repr(auditoria.listar())


def test_falha_conta_na_trava(conta):
    with pytest.raises(ContaErro):
        acesso.autenticar(EMAIL, "senha-errada-123")
    with pytest.raises(ContaErro):
        acesso.autenticar("ninguem@teste.local", "senha-errada-123")
    assert _linhas() == [(1,)]
    assert _linhas("ninguem@teste.local") == [(1,)]


def test_senha_certa_durante_a_trava_da_429(conta, relogio):
    _falhas(8, relogio=relogio)
    relogio.ir(8 * 60)
    with pytest.raises(ContaErro) as e:
        acesso.autenticar(EMAIL, SENHA)
    assert e.value.status == 429
    assert e.value.mensagem.startswith("Muitas tentativas.")
    assert "administrador" in e.value.mensagem
    assert int(e.value.extra["retry_after"]) > 0
    # a barrada não conta nem é gravada: só as 8 falhas na tabela
    assert _linhas() == [(1,)] * 8
    # soltou: a senha certa entra
    relogio.ir(15 * 60 + 5)
    assert acesso.autenticar(EMAIL, SENHA).id == conta.id


def test_email_inexistente_tambem_trava(relogio):
    # Senão a trava viraria oráculo: "este e-mail travou, então existe".
    _falhas(8, relogio=relogio, email="fantasma@teste.local")
    with pytest.raises(ContaErro) as e:
        acesso.autenticar("fantasma@teste.local", "qualquer-senha-1")
    assert e.value.status == 429


# ── acesso.conferir_senha_atual ───────────────────────────────────────────
def test_conferir_senha_atual(conta):
    with pytest.raises(ContaErro) as e:
        acesso.conferir_senha_atual(conta, "")
    assert (e.value.status, e.value.mensagem) == (400, "Digite sua senha para confirmar.")
    with pytest.raises(ContaErro) as e:
        acesso.conferir_senha_atual(conta, "senha-errada-123")
    assert (e.value.status, e.value.mensagem) == (403, "Senha incorreta.")
    assert _linhas() == [(1,)]                   # conta na MESMA trava do login
    assert acesso.conferir_senha_atual(conta, SENHA) is None


def test_conferir_senha_atual_travado_da_429(conta, relogio):
    _falhas(8, relogio=relogio)
    with pytest.raises(ContaErro) as e:
        acesso.conferir_senha_atual(conta, SENHA)
    assert e.value.status == 429


# ── volume: auditoria, fila do lock e poda ───────────────────────────────
def test_email_inexistente_nao_vira_linha_de_auditoria(conta):
    # A auditoria não se apaga por 90 dias: um e-mail inventado por pedido
    # encheria o banco sem custo. Conta existente continua auditada (o volume
    # dela tem o teto da trava); o e-mail inventado fica só em tentativas_login.
    antes = len(auditoria.listar(500))
    for i in range(5):
        with pytest.raises(ContaErro):
            acesso.autenticar(f"inventado-{i}@teste.local", "senha-qualquer-1",
                              ip="1.2.3.4", user_agent="u" * 300)
    assert len(auditoria.listar(500)) == antes
    assert _linhas("inventado-0@teste.local") == [(1,)]       # a trava continua contando
    with pytest.raises(ContaErro):
        acesso.autenticar(EMAIL, "senha-errada-123")
    itens = [i for i in auditoria.listar() if i["texto"] == "Tentativa de login inválida"]
    assert len(itens) == 1 and itens[0]["alvo_id"] == conta.id


def test_fila_cheia_do_lock_recusa_na_hora_sem_gravar_nada(conta):
    # Simula a fila tomada por um script: todas as vagas ocupadas. O pedido
    # seguinte volta 429 imediato, sem hash, sem trava, sem auditoria.
    tomadas = 0
    while acesso._vagas.acquire(blocking=False):
        tomadas += 1
    try:
        assert tomadas == acesso._FILA_MAX + 1
        antes = len(auditoria.listar(500))
        t0 = time.monotonic()
        for email in (EMAIL, "ninguem@teste.local"):
            with pytest.raises(ContaErro) as e:
                acesso.autenticar(email, SENHA)
            assert e.value.status == 429 and e.value.mensagem == acesso._OCUPADO
            assert e.value.extra.get("retry_after") == acesso._OCUPADO_RETRY_S
        assert time.monotonic() - t0 < 0.05                    # nem um scrypt
        assert _linhas() == [] and _linhas("ninguem@teste.local") == []
        assert len(auditoria.listar(500)) == antes
    finally:
        for _ in range(tomadas):
            acesso._vagas.release()
    assert acesso.autenticar(EMAIL, SENHA).id == conta.id     # vagas de volta


def test_falha_de_login_tambem_poda_a_tabela(conta, relogio):
    # Antes a poda só rodava num login bem-sucedido — o que menos acontece
    # durante uma enxurrada de e-mails inventados.
    _falhas(3, relogio=relogio, email="velho@teste.local")
    relogio.ir(86400 + 600)
    with pytest.raises(ContaErro):
        acesso.autenticar("novo@teste.local", "senha-qualquer-1")
    assert _linhas("velho@teste.local") == []
    assert _linhas("novo@teste.local") == [(1,)]
    # e não poda a cada falha: dentro do intervalo, nada é varrido de novo
    _falhas(1, email="velho@teste.local")
    relogio.ir(2 * 86400 + 700)
    tentativas._purga_ultima[db.db_path()] = db.agora()
    with pytest.raises(ContaErro):
        acesso.autenticar("novo@teste.local", "senha-qualquer-1")
    assert _linhas("velho@teste.local") == [(1,)]


# ── rodada 5: a poda não solta a trava antes da hora ───────────────────────
def test_purgar_nao_solta_trava_que_ainda_vale(relogio):
    from contas import rotas
    _falhas(8, a_cada=10, relogio=relogio)        # 8 falhas em 70 s: trancado
    relogio.ir(5 * 60)                            # 5 min depois: ~10 min de trava pela frente
    assert tentativas.travado(EMAIL)
    assert tentativas.purgar() == 0
    rotas._purgar_silencioso()                    # o que roda em todo login certo
    tentativas.purgar_se_preciso()                # e depois de cada falha
    assert tentativas.travado(EMAIL)
    assert len(_linhas()) == 8
    # Nem quase um dia depois a linha sai (a poda é de mais de 1 dia).
    relogio.ir(86400 - 60)
    assert tentativas.purgar() == 0 and len(_linhas()) == 8


def test_tentativa_barrada_deixa_uma_linha_por_janela_so_para_conta_que_existe():
    """Decisão: ataque que continua depois da trava aparece na auditoria (sem encher)."""
    from contas import auditoria, usuarios
    u = usuarios.criar("trancada-aud@teste.local", senha="senha-boa-12345")
    for _ in range(3):
        tentativas.registrar_barrada(u.email)
    tentativas.registrar_barrada("nao-existe@teste.local")
    textos = [a["texto"] for a in auditoria.listar(50)]
    assert sum("seguem chegando" in t and u.email in t for t in textos) == 1
    assert not any("nao-existe@teste.local" in t for t in textos)



from contas import tentativas as _tent_mod  # noqa: E402
_DISPARAR_REAL = _tent_mod.disparar          # antes do fixture que deixa síncrono


def test_auditoria_da_barrada_roda_em_thread_separada(monkeypatch):
    """Mutação M13 (volta 3): a resposta do 429 não espera o COMMIT da auditoria."""
    import time as _t
    monkeypatch.setattr(tentativas, "disparar", _DISPARAR_REAL)
    solta = threading.Event()
    vistos = []

    rodou = threading.Event()

    def lento(chave):
        vistos.append((threading.current_thread().name, threading.current_thread().daemon))
        rodou.set()
        solta.wait(5)
    monkeypatch.setattr(tentativas, "_auditar_barrada", lento)
    t0 = _t.time()
    tentativas.registrar_barrada("thread-separada@teste.local")
    assert _t.time() - t0 < 1
    assert rodou.wait(5)
    solta.set()
    assert vistos == [("contas-barrada", True)]
