"""Comandos de terminal das contas. Rodar da raiz do repositório:

    ./venv/bin/python -m contas.cli criar-admin <e-mail> [--nome N] [--senha-stdin]
    ./venv/bin/python -m contas.cli promover <e-mail>
    ./venv/bin/python -m contas.cli definir-senha <e-mail> [--senha-stdin]
    ./venv/bin/python -m contas.cli link-recuperacao <e-mail> [--enviar]
    ./venv/bin/python -m contas.cli convite <e-mail> [--nome N] [--admin] [--enviar]
    ./venv/bin/python -m contas.cli listar
    ./venv/bin/python -m contas.cli desligar-2fa <e-mail>
    ./venv/bin/python -m contas.cli desativar <e-mail>
    ./venv/bin/python -m contas.cli ativar <e-mail>
    ./venv/bin/python -m contas.cli email-teste <destino>
    ./venv/bin/python -m contas.cli podar

Por que existe um terminal além da tela de Admin:

* **a primeira conta.** Não há cadastro público, então o primeiro
  administrador só pode nascer aqui — quem roda já tem o servidor nas mãos.
* **resgate.** Admin que perdeu o telefone e os códigos, último admin
  desativado por engano, servidor sem e-mail configurado: tudo isso se resolve
  sem abrir o banco à mão.
* **o único lugar que imprime link de senha.** A rota HTTP nunca devolve link
  (uma sessão de admin roubada viraria passe para todas as contas) e o log do
  servidor também não (o stdout fica guardado e é lido por quem não deveria).
  Aqui o link vai para a saída de UM comando, na frente de quem já tem o
  terminal do servidor — mesmo raciocínio de `gc backend/cli.py`.

A senha nunca é argumento de linha de comando (qualquer `ps` da máquina a
leria, e ela ficaria no histórico do shell): ou `getpass` duas vezes, ou
`--senha-stdin` com uma linha na entrada padrão, para scripts e testes.

Erro sai com a mensagem em português no stderr e código diferente de zero
(`raise SystemExit("...")`).
"""
from __future__ import annotations

import argparse
import getpass
import logging
import os
import shlex
import sys
import time

_RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import contas                                                     # noqa: E402
from contas import ContaErro                                      # noqa: E402

URL_LOCAL = "http://127.0.0.1:7860"


# ── utilitários ─────────────────────────────────────────────────────────

def _carregar_env() -> None:
    """Lê o `.env` da raiz ANTES de tudo, igual ao whisper-app.

    Sem isso, o `link-recuperacao` daqui geraria um link relativo (sem
    PUBLIC_URL) e o `--enviar` diria "e-mail não configurado" num servidor que
    está configurado — só porque o terminal não exportou as variáveis.
    Não sobrescreve o que já está no ambiente.
    """
    from carousel.config import load_env_file
    load_env_file(os.path.join(_RAIZ, ".env"))


def _ler_senha(args, rotulo: str = "Nova senha") -> str:
    if getattr(args, "senha_stdin", False):
        linha = sys.stdin.readline()
        # Só o fim de linha sai. Espaço nas pontas é caractere da senha — o
        # login também não apara (ver contas/rotas.py).
        if linha.endswith("\n"):
            linha = linha[:-1]
        if linha.endswith("\r"):
            linha = linha[:-1]
        if not linha:
            raise SystemExit("Nenhuma senha recebida na entrada padrão.")
        return linha
    senha = getpass.getpass(f"{rotulo} (mín. {contas.SENHA_MIN} caracteres): ")
    if senha != getpass.getpass("Repita: "):
        raise SystemExit("As senhas não conferem.")
    if not senha:
        raise SystemExit("Senha vazia.")
    return senha


def _conta(email: str):
    from contas import usuarios
    email = usuarios.normaliza_email(email)
    u = usuarios.por_email(email)
    if u is None:
        # Aqui PODE dizer que não existe, ao contrário da rota HTTP: quem roda
        # este comando já tem o terminal do servidor. Esconder dele só faria um
        # comando que falha em silêncio.
        raise SystemExit(f"Nenhuma conta com o e-mail {email!r}.")
    return u


def _q(texto: str) -> str:
    """O e-mail como argumento de shell, entre aspas quando precisa.

    As frases daqui são comandos para COLAR no terminal, e o e-mail é dado da
    conta: `email_valido` aceita `;`, `$`, `<`… (só barra espaço). Colado cru,
    `a@b.co;sh<<<...` executaria o que vem depois do `;`."""
    return shlex.quote(str(texto))


def _avisar_public_url() -> None:
    """Avisa (stderr) quando o host do PUBLIC_URL é recusado pelo porteiro do
    app: o e-mail sai, mas o link abre em 421 (ver `contas.aviso_public_url`)."""
    aviso = contas.aviso_public_url()
    if aviso:
        print(f"ATENÇÃO: {aviso}", file=sys.stderr, flush=True)


def _base_url() -> str:
    return contas.config().public_url or URL_LOCAL


def _data(ts) -> str:
    if not ts:
        return "—"
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(ts))


def _faltas_email() -> str:
    return ("Faltam RESEND_API_KEY, EMAIL_FROM ou PUBLIC_URL (http/https) "
            "no .env da raiz.")


# ── comandos ────────────────────────────────────────────────────────────

def criar_admin(args) -> None:
    from contas import usuarios
    email = usuarios.normaliza_email(args.email)
    if not usuarios.email_valido(email):
        raise SystemExit("Informe um e-mail válido.")
    existente = usuarios.por_email(email)
    if existente is not None:
        # Promover é outro comando de propósito: "criar" que vira "promover"
        # sem avisar transforma um erro de digitação em admin novo.
        if existente.is_admin and not existente.tem_senha:
            # Admin convidado que não criou a senha (link perdido ou vencido):
            # `promover` responderia "já é administrador" e não resolveria nada.
            raise SystemExit(f"A conta {email} já é de administrador, mas ainda não tem "
                             "senha (convite pendente). Defina a senha: "
                             f"./venv/bin/python -m contas.cli definir-senha {_q(email)}  "
                             "(ou gere um convite novo: "
                             f"./venv/bin/python -m contas.cli convite {_q(email)})")
        raise SystemExit(f"Já existe uma conta com o e-mail {email!r}. Para "
                         f"torná-la administradora: ./venv/bin/python -m contas.cli promover {_q(email)}")
    senha = _ler_senha(args)
    u = usuarios.criar(email, args.nome or "", is_admin=True, senha=senha)
    print(f"Conta de administrador criada para {u.email}. Entre em "
          f"{_base_url()}/login e ative a verificação em duas etapas em Minha conta.")


def promover(args) -> None:
    from contas import usuarios
    u = _conta(args.email)
    if u.is_admin and u.ativo:
        if not u.tem_senha:
            print(f"{u.email} já é administrador, mas ainda não tem senha (convite "
                  "pendente) e por isso não entra. Defina a senha: "
                  f"./venv/bin/python -m contas.cli definir-senha {_q(u.email)}")
            return
        print(f"{u.email} já é administrador.")
        return
    # Caminho de resgate: promove E reativa. Um admin desativado não entra, e
    # quem roda isto quer, justamente, alguém que entre.
    usuarios.atualizar(u.id, is_admin=True, ativo=True)
    print(f"{u.email} agora é administrador"
          f"{' (e a conta foi reativada)' if not u.ativo else ''}.")


def definir_senha(args) -> None:
    from contas import auditoria, sessoes, tentativas, usuarios
    u = _conta(args.email)
    print(f"Definindo a senha de {u.nome or u.email} <{u.email}>")
    senha = _ler_senha(args)
    usuarios.definir_senha(u.id, senha)
    # Trocar a senha derruba as sessões: se a troca é por suspeita, sessões
    # antigas vivas anulariam a troca.
    n = sessoes.encerrar_todas(u.id, motivo="senha")
    # Resgate: solta a trava do e-mail, como o link de recuperação faz. Sem
    # isto, a pessoa trancada por senhas erradas levava 429 com a senha nova.
    tentativas.soltar(u.email)
    auditoria.registrar("Admin", f"Definiu a senha de {u.email} pelo terminal",
                        alvo_id=u.id)
    if not u.ativo:
        # O login recusa conta desativada com a frase genérica ("E-mail ou
        # senha incorretos."): dizer "Entre em /login" aqui mandava a pessoa
        # para uma porta fechada sem pista do que falta.
        reativar = f"./venv/bin/python -m contas.cli ativar {_q(u.email)}"
        print(f"Senha definida. {n} sessão(ões) encerrada(s). A conta está DESATIVADA e "
              f"não entra até ser reativada: {reativar}")
        return
    print(f"Senha definida. {n} sessão(ões) encerrada(s). Entre em "
          f"{_base_url()}/login com {u.email}.")


def link_recuperacao(args) -> None:
    """Gera o link de troca de senha e o imprime NO TERMINAL de quem administra.

    Efeito colateral que vale saber: `tokens.criar` invalida os links
    anteriores da mesma pessoa. Rodar duas vezes e mandar o PRIMEIRO link não
    funciona — mande sempre o último que saiu.

    `--enviar` faz o contrário de imprimir: manda o link por e-mail (Resend),
    de forma SÍNCRONA, para o endereço cadastrado, e imprime só "enviado (id
    ...)" ou o motivo. Sem o e-mail configurado nenhum token é criado.
    """
    from contas import auditoria, email_modelos, email_resend, tokens
    u = _conta(args.email)
    if not u.ativo:
        raise SystemExit(f"A conta {u.email} está desativada. Ative antes: "
                         f"./venv/bin/python -m contas.cli ativar {_q(u.email)}")
    if not u.tem_senha:
        # Quem ainda não criou a senha recebe CONVITE, como no "esqueci" da
        # tela: um link de recuperação (30 min) mataria o convite (72 h) e não
        # mexeria na tabela de convites — a tela de Usuários seguia dizendo
        # "Enviado" sem nenhum link valendo, e o admin não sabia que precisava
        # reenviar.
        raise SystemExit(f"{u.email} ainda não criou a senha: o caminho é o convite. "
                         f"./venv/bin/python -m contas.cli convite {_q(u.email)} "
                         "(com --enviar para mandar por e-mail)")
    minutos = contas.config().reset_minutos
    _avisar_public_url()

    if args.enviar:
        if not email_resend.configurado():
            raise SystemExit(f"{email_resend.NAO_CONFIGURADO} {_faltas_email()} "
                             "Nenhum link foi criado.")
        # O token novo só mata os anteriores se o e-mail sair (ver
        # `tokens.criar(..., invalidar_anteriores=False)`): com o Resend
        # recusando, o link que a pessoa já tinha continua valendo.
        token = tokens.criar(u.id, "recuperacao", invalidar_anteriores=False)
        try:
            assunto, html, texto = email_modelos.recuperacao_de_senha(
                u.nome, tokens.link(token), minutos)
            r = email_resend.enviar(u.email, assunto, html, texto,
                                    tags=[{"name": "tipo", "value": "recuperacao_de_senha"}])
        except BaseException:
            tokens.descartar(token)
            raise
        if r.ok:
            tokens.efetivar(u.id, token)
            auditoria.registrar("Acesso",
                                "Link de recuperação enviado por e-mail (terminal)",
                                ator=u)
            print(f"enviado (id {r.id}) para {email_resend.mascarar(u.email)}. "
                  f"Vale {minutos} minutos e serve UMA vez; os links anteriores "
                  "desta pessoa deixaram de valer.")
            return
        if getattr(r, "incerto", False):
            # Pode ter saído (timeout depois de mandar, 409): o link fica valendo,
            # junto com os anteriores, até vencer.
            auditoria.registrar("Acesso",
                                "Link de recuperação pode não ter saído por e-mail "
                                f"(terminal): {r.motivo}", ator=u)
            raise SystemExit(f"Envio NÃO confirmado: {r.motivo} Se a pessoa recebeu, o "
                             "link funciona; os links anteriores continuam valendo.")
        tokens.descartar(token)
        auditoria.registrar("Acesso",
                            f"Link de recuperação NÃO saiu por e-mail (terminal): {r.motivo}",
                            ator=u)
        raise SystemExit(f"NÃO enviado: {r.motivo} Os links anteriores desta pessoa "
                         "continuam valendo; rode sem --enviar para gerar um e "
                         "entregar à mão.")

    token = tokens.criar(u.id, "recuperacao")
    link = tokens.link(token)
    print(f"\nLink de recuperação para {u.nome or u.email} <{u.email}>:\n")
    print(f"    {link}\n")
    if not contas.config().public_url:
        print(f"(PUBLIC_URL não está no .env: o link é relativo. Abra-o a partir "
              f"do endereço do servidor, ex. {URL_LOCAL}.)")
    print(f"Vale {minutos} minutos e serve UMA vez. Entregue pelo canal de sempre. "
          "Os links anteriores desta pessoa acabaram de deixar de valer.\n")
    # Fica na auditoria — SEM o token. Gerar um passe para a conta de outra
    # pessoa é exatamente o tipo de ato que precisa de rastro.
    auditoria.registrar("Acesso", "Gerou link de recuperação pelo terminal", ator=u)


def convite(args) -> None:
    """Cria a conta (se não existir, sem senha) e entrega o convite.

    Sem `--enviar`, imprime o link de convite; com `--enviar`, manda pelo
    Resend com o mesmo teto (3 por pessoa por hora) e o mesmo registro do botão
    da tela de Usuários.
    """
    from contas import auditoria, convites, tokens, usuarios
    email = usuarios.normaliza_email(args.email)
    if not usuarios.email_valido(email):
        raise SystemExit("Informe um e-mail válido.")
    # Confere o e-mail ANTES de criar a conta: um comando que falha não deve
    # deixar meio trabalho feito no banco.
    if args.enviar and not convites.configurado():
        raise SystemExit(convites.NAO_CONFIGURADO + " (sem --enviar)")

    u = usuarios.por_email(email)
    if u is None:
        u = usuarios.criar(email, args.nome or "", is_admin=bool(args.admin))
        print(f"Conta criada para {u.email}"
              f"{' (administrador)' if u.is_admin else ''}.")
    else:
        if u.tem_senha:
            raise SystemExit("Esta pessoa já tem senha; use link-recuperacao.")
        if not u.ativo:
            raise SystemExit(f"A conta {u.email} está desativada. Ative antes: "
                             f"./venv/bin/python -m contas.cli ativar {_q(u.email)}")
        if args.admin and not u.is_admin:
            print("A conta já existia: --admin ignorado (use `promover`).")

    horas = contas.config().convite_horas
    _avisar_public_url()
    if args.enviar:
        envio = convites.enviar(u, por="terminal", por_nome=None)
        if getattr(envio, "incerto", False):
            # Nem "enviado" nem "NÃO enviado": o Resend não respondeu a tempo.
            # O link vale e o estado foi para "enviado"; sai com erro para quem
            # roda em script saber que precisa conferir (como no link-recuperacao).
            raise SystemExit(f"Envio NÃO confirmado: {envio.mensagem}")
        if not envio.ok:
            raise SystemExit(f"NÃO enviado: {envio.mensagem}")
        print(f"enviado (id {envio.id}). {envio.mensagem} Vale {horas} horas e "
              "serve UMA vez.")
        return

    token = tokens.criar(u.id, "convite")
    convites.registrar_entrega_manual(u.id)
    link = tokens.link(token, convite=True)
    print(f"\nLink de convite para {u.nome or u.email} <{u.email}>:\n")
    print(f"    {link}\n")
    if not contas.config().public_url:
        print(f"(PUBLIC_URL não está no .env: o link é relativo. Abra-o a partir "
              f"do endereço do servidor, ex. {URL_LOCAL}.)")
    print(f"Vale {horas} horas e serve UMA vez: a pessoa cria a própria senha. "
          "Os links anteriores desta pessoa acabaram de deixar de valer.\n")
    auditoria.registrar("Admin", f"Gerou link de convite para {u.email} pelo terminal",
                        alvo_id=u.id)


def listar(_args) -> None:
    from contas import modulos, usuarios
    lista = usuarios.listar()
    if not lista:
        print("Nenhuma conta. Crie a primeira: ./venv/bin/python -m contas.cli criar-admin seu@email")
        return
    linhas = [("id", "e-mail", "nome", "admin", "ativo", "senha", "2FA", "último login",
               "módulos")]
    for u in lista:
        if u.is_admin:
            mods = "todos"
        else:
            tem = modulos.do_usuario(u.id, False)
            mods = ",".join(k for k in modulos.chaves() if k in tem) or "—"
        linhas.append((str(u.id), u.email, u.nome or "—",
                       "sim" if u.is_admin else "não",
                       "sim" if u.ativo else "não",
                       "sim" if u.tem_senha else "convite pendente",
                       "sim" if u.totp_ativo else ("pendente" if u.totp_pendente else "não"),
                       _data(u.ultimo_login_em), mods))
    larguras = [max(len(l[i]) for l in linhas) for i in range(len(linhas[0]))]
    for n, linha in enumerate(linhas):
        print("  ".join(c.ljust(larguras[i]) for i, c in enumerate(linha)).rstrip())
        if n == 0:
            print("  ".join("-" * w for w in larguras))


def desligar_2fa(args) -> None:
    """Resgate de quem perdeu o telefone E os códigos de recuperação.

    Não pede senha: quem tem o terminal do servidor já tem o banco. As outras
    sessões continuam como estavam; a pessoa entra só com a senha e cadastra
    o aparelho novo em Minha conta.
    """
    from contas import auditoria, dois_fatores, tentativas
    u = _conta(args.email)
    if not (u.totp_ativo or u.totp_pendente):
        print(f"{u.email} não tem verificação em duas etapas ligada.")
        return
    dois_fatores.desligar(u.id)
    # Quem perdeu o telefone costuma ter se trancado errando códigos (que
    # contam na trava do e-mail): o resgate solta a trava também.
    tentativas.soltar(u.email)
    auditoria.registrar("Admin",
                        f"Desligou a verificação em duas etapas de {u.email} pelo terminal",
                        alvo_id=u.id)
    print(f"Verificação em duas etapas desligada para {u.email}. Os códigos de "
          "recuperação antigos deixaram de valer.")


def _ativo(args, ativo: bool) -> None:
    from contas import usuarios
    u = _conta(args.email)
    if u.ativo == ativo:
        print(f"{u.email} já está {'ativa' if ativo else 'desativada'}.")
        return
    # A proteção do último admin mora em `usuarios.atualizar` e vale aqui também.
    usuarios.atualizar(u.id, ativo=ativo)
    if ativo:
        print(f"Conta {u.email} ativada.")
    else:
        print(f"Conta {u.email} desativada; as sessões dela foram encerradas.")


def desativar(args) -> None:
    _ativo(args, False)


def ativar(args) -> None:
    _ativo(args, True)


def email_teste(args) -> None:
    """Manda um e-mail curto de teste, para conferir a configuração.

    Não leva link nem dado de pessoa. Sem a configuração completa não chama a
    rede e diz o que falta.
    """
    from contas import email_modelos, email_resend
    destino = (args.destino or "").strip()
    if "@" not in destino or " " in destino:
        raise SystemExit(f"Destino inválido: {destino!r}.")
    if not email_resend.configurado():
        raise SystemExit(f"{email_resend.NAO_CONFIGURADO} {_faltas_email()} "
                         "Nada foi enviado.")
    _avisar_public_url()
    assunto, html, texto = email_modelos.teste_de_configuracao()
    r = email_resend.enviar(destino, assunto, html, texto,
                            tags=[{"name": "tipo", "value": "teste"}])
    if not r.ok:
        raise SystemExit(f"NÃO enviado: {r.motivo}")
    print(f"enviado (id {r.id}) para {email_resend.mascarar(destino)}. "
          "Confira a caixa de entrada e o spam.")


def podar(_args) -> None:
    """Aplica as retenções: auditoria (90 dias), links usados/vencidos (7 dias),
    sessões e desafios encerrados, tentativas de login antigas.

    O login já poda sessões, desafios, tentativas, links e auditoria de forma
    oportunista; este comando é para rodar à mão (ou num cron) num servidor em
    que ninguém entra há tempo.
    """
    from contas import auditoria, dois_fatores, sessoes, tentativas, tokens
    feitos = (("sessões", sessoes.purgar), ("desafios de 2FA", dois_fatores.desafios_purgar),
              ("tentativas de login", tentativas.purgar), ("links de senha", tokens.purgar),
              ("linhas de auditoria", auditoria.purgar))
    partes = [f"{fn()} {nome}" for nome, fn in feitos]
    print("Removidos: " + ", ".join(partes) + ".")


# ── entrada ─────────────────────────────────────────────────────────────

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="./venv/bin/python -m contas.cli",
        description="Contas do Transcritor: administradores, senhas, convites e 2FA.")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<comando>")

    p = sub.add_parser("criar-admin", help="cria uma conta de administrador com senha")
    p.add_argument("email")
    p.add_argument("--nome", default="", help="nome de exibição")
    p.add_argument("--senha-stdin", action="store_true",
                   help="lê a senha de uma linha da entrada padrão (scripts)")
    p.set_defaults(fn=criar_admin)

    p = sub.add_parser("promover", help="torna administradora uma conta existente (resgate)")
    p.add_argument("email")
    p.set_defaults(fn=promover)

    p = sub.add_parser("definir-senha", help="troca a senha e derruba as sessões da pessoa")
    p.add_argument("email")
    p.add_argument("--senha-stdin", action="store_true",
                   help="lê a senha de uma linha da entrada padrão (scripts)")
    p.set_defaults(fn=definir_senha)

    p = sub.add_parser("link-recuperacao", help="gera (e imprime) o link de troca de senha")
    p.add_argument("email")
    p.add_argument("--enviar", action="store_true",
                   help="manda o link por e-mail em vez de imprimir")
    p.set_defaults(fn=link_recuperacao)

    p = sub.add_parser("convite", help="cria a conta (se preciso) e gera o link de convite")
    p.add_argument("email")
    p.add_argument("--nome", default="", help="nome de exibição (conta nova)")
    p.add_argument("--admin", action="store_true", help="conta nova como administrador")
    p.add_argument("--enviar", action="store_true",
                   help="manda o convite por e-mail em vez de imprimir o link")
    p.set_defaults(fn=convite)

    sub.add_parser("listar", help="lista as contas").set_defaults(fn=listar)

    p = sub.add_parser("desligar-2fa",
                       help="desliga a verificação em duas etapas (perdeu telefone e códigos)")
    p.add_argument("email")
    p.set_defaults(fn=desligar_2fa)

    p = sub.add_parser("desativar", help="desativa a conta e encerra as sessões")
    p.add_argument("email")
    p.set_defaults(fn=desativar)

    p = sub.add_parser("ativar", help="reativa a conta")
    p.add_argument("email")
    p.set_defaults(fn=ativar)

    p = sub.add_parser("email-teste", help="manda um e-mail de teste (confere o Resend)")
    p.add_argument("destino")
    p.set_defaults(fn=email_teste)

    sub.add_parser("podar", help="aplica as retenções (auditoria 90 dias, links, sessões)"
                   ).set_defaults(fn=podar)
    return ap


def _python_serve() -> None:
    """Para na hora, com o comando certo, quando o Python não serve.

    O python3 do sistema no macOS é ligado ao LibreSSL e não tem
    hashlib.scrypt: o import de contas.senhas estourava com AttributeError,
    e quem seguia o aviso do boot no dia da migração não entrava."""
    import hashlib
    if not hasattr(hashlib, "scrypt"):
        raise SystemExit(f"Este Python ({sys.executable}) não tem hashlib.scrypt. Rode com o "
                         f"Python do venv, da raiz do repositório ({_RAIZ}): "
                         "./venv/bin/python -m contas.cli <comando>")


def _registrar_chaves_api() -> None:
    """D1 também pela CLI: desativar um admin aqui revoga as chaves de API que ele criou, como
    na tela. A CLI não importa o whisper-app (que registra isso no servidor); o apikeys mora
    na raiz do app, ao lado deste pacote."""
    try:
        import apikeys
    except ImportError:          # pacote usado fora do app: não há chaves de API para revogar
        return
    from contas import usuarios
    usuarios.registrar_chaves_api(apikeys.active_count_by_creator, apikeys.revoke_by_creator)


def main(argv: "list[str] | None" = None) -> int:
    _python_serve()
    args = _parser().parse_args(argv)
    _carregar_env()
    _registrar_chaves_api()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        args.fn(args)
    except ContaErro as exc:
        # A frase do erro já é a da tela, em português; o terminal mostra igual.
        raise SystemExit(exc.mensagem)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
