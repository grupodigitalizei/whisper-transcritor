"""Modelos dos e-mails do sistema (porta de gc backend/email_modelos.py, marca "Transcritor").

Cada função devolve `(assunto, html, texto)`. O texto é a versão para quem lê sem
HTML e também o que os filtros de spam comparam com o HTML — por isso diz a mesma
coisa, com o mesmo link.

## Por que o HTML é escrito assim

E-mail não é página web: cada leitor (Gmail, Outlook, Apple Mail, celular) entende
um pedaço diferente de HTML e CSS. O molde `_pagina` segue o que funciona em todos:

  * layout em TABELAS e estilo INLINE em cada elemento (o Gmail descarta boa parte
    do `<style>`; o Outlook desktop desenha com o motor do Word);
  * largura fluida até 560 px: no celular o cartão ocupa a tela, sem rolagem
    lateral; o `<style>` só AJUSTA margens e fonte em telas estreitas;
  * botão "à prova de bala": célula com `bgcolor` + link com padding, e uma versão
    VML só para o Outlook desktop — funciona com CSS desligado;
  * SEM imagem: a marca (o quadrado azul com as barras de áudio do menu lateral) é
    feita de células de tabela. Leitor que bloqueia imagem remota mostra o e-mail
    inteiro, e nenhuma imagem avisa a quem hospeda que o e-mail foi aberto;
  * modo escuro: `color-scheme: light dark` e um bloco `prefers-color-scheme: dark`
    (Apple Mail, iOS, Outlook.com via `[data-ogsc]`). O Gmail no celular inverte as
    cores por conta própria; as cores daqui foram escolhidas para sobreviver a essa
    inversão (botão azul com texto branco, sem cinza claro sobre branco);
  * um "preheader" escondido: a linha que aparece na lista de e-mails, ao lado do
    assunto.

Todo dado de pessoa entra ESCAPADO no HTML (`html.escape`): o nome vem do cadastro,
que um administrador digita (e a própria pessoa edita em Minha conta). O nome também
é colapsado em uma linha: um "\\n" no nome abriria linha nova no texto puro e
poderia empurrar um texto falso para logo acima do link.

O link chega pronto (`contas.tokens.link`): este módulo só o coloca no corpo, nunca
o registra em lugar nenhum.
"""
from __future__ import annotations

import html as _html

SISTEMA = "Transcritor"


def _uma_linha(texto) -> str:
    """Colapsa espaços e quebras de linha: nome não pode abrir linha nova."""
    return " ".join(str(texto or "").split())


# ----------------------------------------------------------------- o molde --

# Cores do Transcritor (static/style.css): --blue, --blue-dk, --blue-50 e a escala slate.
AZUL = "#2563EB"          # --blue
AZUL_ESCURO = "#1D4ED8"   # --blue-dk
AZUL_CLARO = "#EFF6FF"    # --blue-50
TINTA = "#0F172A"         # --slate-900
TINTA_2 = "#334155"       # --slate-700
CINZA = "#64748B"         # --slate-500
FUNDO = "#F1F5F9"         # --slate-100 (= --bg)
BORDA = "#E2E8F0"         # --slate-200
CAIXA = "#F8FAFC"         # --slate-50

_ESTILO = f"""
:root {{ color-scheme: light dark; supported-color-schemes: light dark; }}
body {{ margin:0; padding:0; -webkit-text-size-adjust:100%; }}
a {{ text-decoration:none; }}
@media only screen and (max-width:600px) {{
  .wt-px {{ padding-left:20px !important; padding-right:20px !important; }}
  .wt-titulo {{ font-size:20px !important; }}
}}
@media (prefers-color-scheme: dark) {{
  .wt-fundo {{ background:#0B1120 !important; }}
  .wt-cartao {{ background:#162033 !important; border-left-color:#273449 !important;
               border-right-color:#273449 !important; border-bottom-color:#273449 !important; }}
  .wt-nota {{ border-top-color:#273449 !important; }}
  .wt-caixa {{ background:#1E293B !important; border-color:#273449 !important; }}
  .wt-tx {{ color:#F1F5F9 !important; }}
  .wt-tx2 {{ color:#CBD5E1 !important; }}
  .wt-tx3 {{ color:#94A3B8 !important; }}
  .wt-link {{ color:#93C5FD !important; }}
  .wt-etiqueta {{ background:#1E3A8A !important; color:#BFDBFE !important; }}
}}
[data-ogsc] .wt-tx {{ color:#F1F5F9 !important; }}
[data-ogsc] .wt-tx2 {{ color:#CBD5E1 !important; }}
[data-ogsc] .wt-tx3 {{ color:#94A3B8 !important; }}
[data-ogsc] .wt-link {{ color:#93C5FD !important; }}
"""

_FONTE = "Arial,Helvetica,sans-serif"

# Alturas (px) das cinco barras do ícone do menu lateral (templates/layout.html:
# linhas de 4, 12, 18, 12 e 4 num quadro de 24, aqui reduzidas para caber em 20).
_BARRAS = (4, 10, 16, 10, 4)


def _marca() -> str:
    """O quadrado azul com as barras de áudio do menu lateral, feito de células (sem imagem)."""
    vazio = "font-size:0;line-height:0;"
    colunas = []
    for i, altura in enumerate(_BARRAS):
        if i:
            colunas.append(f'<td width="2" style="{vazio}">&nbsp;</td>')
        colunas.append(
            f'<td width="2" valign="middle" style="{vazio}">'
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="2">'
            f'<tr><td width="2" height="{altura}" bgcolor="#ffffff" '
            f'style="background:#ffffff;border-radius:1px;{vazio}">&nbsp;</td></tr>'
            '</table></td>')
    barras = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'width="18" height="16"><tr>' + "".join(colunas) + '</tr></table>')
    quadro = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'width="36" height="36" bgcolor="{AZUL}" style="background:{AZUL};'
        'border-radius:10px;border-collapse:separate;">'
        f'<tr><td align="center" valign="middle" style="padding:10px 9px;">{barras}</td></tr>'
        '</table>')
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center">'
        f'<tr><td valign="middle" style="padding-right:10px;">{quadro}</td>'
        f'<td valign="middle" class="wt-tx" style="font-family:{_FONTE};font-size:18px;'
        f'font-weight:bold;color:{TINTA};">{SISTEMA}</td></tr></table>'
    )


def _botao(rotulo: str, href: str) -> str:
    """Botão que funciona em qualquer leitor, inclusive o Outlook desktop (VML).
    `href` já chega escapado para atributo."""
    rot = _html.escape(rotulo)
    return (
        '<!--[if mso]>'
        '<v:roundrect xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:w="urn:schemas-microsoft-com:office:word" '
        f'href="{href}" style="height:46px;v-text-anchor:middle;width:230px;" '
        f'arcsize="18%" stroke="f" fillcolor="{AZUL}"><w:anchorlock/>'
        f'<center style="color:#ffffff;font-family:{_FONTE};font-size:15px;'
        f'font-weight:bold;">{rot}</center></v:roundrect>'
        '<![endif]-->'
        '<!--[if !mso]><!-- -->'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0">'
        f'<tr><td align="center" bgcolor="{AZUL}" style="background:{AZUL};border-radius:8px;">'
        f'<a href="{href}" target="_blank" style="display:inline-block;padding:13px 28px;'
        f'font-family:{_FONTE};font-size:15px;font-weight:bold;color:#ffffff;'
        f'text-decoration:none;border-radius:8px;">{rot}</a></td></tr></table>'
        '<!--<![endif]-->'
    )


def _pagina(*, etiqueta: str, titulo: str, paragrafos, preheader: str,
            botao: tuple[str, str] | None = None, avisos=(), nota: str | None = None) -> str:
    """O e-mail inteiro. `paragrafos`, `avisos` e `nota` JÁ vêm escapados (podem ter
    `<strong>`); `etiqueta`, `titulo` e `preheader` são texto fixo e são escapados aqui;
    o botão recebe (rótulo, link cru) e escapa por conta própria."""
    pre = _html.escape(preheader)
    corpo = "".join(
        f'<p class="wt-tx2" style="margin:0 0 14px;font-family:{_FONTE};font-size:15px;'
        f'line-height:1.6;color:{TINTA_2};">{p}</p>' for p in paragrafos)

    bloco_botao = bloco_link = ""
    if botao:
        rotulo, link = botao
        href = _html.escape(link, quote=True)
        bloco_botao = f'<div style="margin:10px 0 22px;">{_botao(rotulo, href)}</div>'
        bloco_link = (
            f'<p class="wt-tx3" style="margin:0 0 4px;font-family:{_FONTE};font-size:12px;'
            f'line-height:1.5;color:{CINZA};">Se o botão não abrir, copie e cole no navegador:</p>'
            f'<p style="margin:0 0 18px;font-family:{_FONTE};font-size:12px;line-height:1.5;'
            f'word-break:break-all;"><a class="wt-link" href="{href}" target="_blank" '
            f'style="color:{AZUL_ESCURO};text-decoration:underline;">{_html.escape(link)}</a></p>')

    bloco_avisos = ""
    if avisos:
        linhas = "".join(
            f'<p class="wt-tx2" style="margin:0;font-family:{_FONTE};font-size:13px;'
            f'line-height:1.6;color:{TINTA_2};">{a}</p>' for a in avisos)
        bloco_avisos = (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'class="wt-caixa" style="background:{CAIXA};border:1px solid {BORDA};'
            'border-radius:8px;border-collapse:separate;margin:0 0 18px;">'
            f'<tr><td style="padding:12px 16px;">{linhas}</td></tr></table>')

    bloco_nota = ""
    if nota:
        bloco_nota = (
            f'<p class="wt-tx3 wt-nota" style="margin:0;padding-top:14px;border-top:1px solid {BORDA};'
            f'font-family:{_FONTE};font-size:13px;line-height:1.6;color:{CINZA};">{nota}</p>')

    return f"""<!doctype html>
<html lang="pt-BR" xmlns="http://www.w3.org/1999/xhtml" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{_html.escape(titulo)}</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
<style>{_ESTILO}</style>
</head>
<body class="wt-fundo" style="margin:0;padding:0;background:{FUNDO};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;font-size:1px;line-height:1px;color:{FUNDO};">{pre}&#8199;&#847;&#8199;&#847;&#8199;&#847;&#8199;&#847;</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" class="wt-fundo" bgcolor="{FUNDO}" style="background:{FUNDO};">
<tr><td align="center" style="padding:28px 12px;">
  <!--[if mso]><table role="presentation" width="560" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;">
    <tr><td align="center" style="padding:0 0 20px;">{_marca()}</td></tr>
    <tr><td class="wt-cartao" bgcolor="#ffffff" style="background:#ffffff;border:1px solid {BORDA};border-top:4px solid {AZUL};border-radius:12px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
        <tr><td class="wt-px" style="padding:30px 32px 26px;">
          <span class="wt-etiqueta" style="display:inline-block;margin:0 0 14px;padding:4px 10px;border-radius:6px;background:{AZUL_CLARO};color:{AZUL_ESCURO};font-family:{_FONTE};font-size:12px;font-weight:bold;">{_html.escape(etiqueta)}</span>
          <h1 class="wt-tx wt-titulo" style="margin:0 0 12px;font-family:{_FONTE};font-size:22px;line-height:1.3;font-weight:bold;color:{TINTA};">{_html.escape(titulo)}</h1>
          {corpo}{bloco_botao}{bloco_avisos}{bloco_link}{bloco_nota}
        </td></tr>
      </table>
    </td></tr>
    <tr><td align="center" class="wt-tx3" style="padding:18px 8px 0;font-family:{_FONTE};font-size:12px;line-height:1.6;color:{CINZA};">{SISTEMA}<br>E-mail automático, não é preciso responder.</td></tr>
  </table>
  <!--[if mso]></td></tr></table><![endif]-->
</td></tr>
</table>
</body>
</html>
"""


# ---------------------------------------------------------------- os e-mails --

def recuperacao_de_senha(nome: str, link: str, minutos: int) -> tuple[str, str, str]:
    """E-mail do link de troca de senha.

    O `link` é um passe para a conta: este módulo só o coloca no corpo, nunca o
    registra em lugar nenhum.
    """
    nome = _uma_linha(nome)
    minutos = int(minutos)
    assunto = f"{SISTEMA}: link para criar uma nova senha"
    saudacao = f"Olá, {nome}." if nome else "Olá."
    validade = f"O link vale por {minutos} minutos e só pode ser usado uma vez."
    nao_foi = "Não foi você? Ignore este e-mail: sua senha continua a mesma."

    texto = (
        f"{saudacao}\n\n"
        f"Recebemos um pedido para trocar a senha do seu acesso ao {SISTEMA}.\n\n"
        f"Criar nova senha:\n{link}\n\n"
        f"{validade}\n\n"
        f"{nao_foi}\n"
    )
    pagina = _pagina(
        etiqueta="Recuperação de senha",
        titulo="Crie uma nova senha",
        preheader=f"Link para trocar a sua senha. Vale por {minutos} minutos.",
        paragrafos=[
            f"{_html.escape(saudacao)} Recebemos um pedido para trocar a senha "
            f"do seu acesso ao {SISTEMA}."],
        botao=("Criar nova senha", link),
        avisos=[_html.escape(validade)],
        nota="<strong>Não foi você?</strong> Ignore este e-mail: sua senha continua a mesma.",
    )
    return assunto, pagina, texto


def convite(nome: str, quem_convidou: str, link: str, horas: int, *,
            exige_2fa: bool = False) -> tuple[str, str, str]:
    """E-mail do convite: a pessoa nova cria a PRÓPRIA senha.

    `quem_convidou` é o nome de quem apertou o botão (vem vazio pelo terminal).
    `exige_2fa` é para quem é administrador com o segundo fator obrigatório ligado:
    depois de entrar, a tela de Usuários só abre com a verificação em duas etapas
    ativada (ver `contas.dois_fatores.exige_2fa`) — melhor avisar já no convite do
    que a pessoa descobrir num 409.
    """
    nome = _uma_linha(nome)
    quem = _uma_linha(quem_convidou)
    horas = int(horas)
    assunto = f"{SISTEMA}: você foi convidado(a) para o sistema"
    saudacao = f"Olá, {nome}." if nome else "Olá."
    quem_txt = (f"{quem} deu a você acesso ao {SISTEMA}." if quem
                else f"Você recebeu acesso ao {SISTEMA}.")
    validade = f"O link vale por {horas} horas e só pode ser usado uma vez."
    aviso_2fa = ("Como administrador(a), depois de entrar ative a verificação em duas "
                 "etapas em Minha conta para poder gerenciar usuários.")
    nao_esperava = "Não esperava este convite? Ignore este e-mail."

    linhas = [saudacao, "", f"{quem_txt} Crie a sua senha para entrar:", link, "", validade]
    if exige_2fa:
        linhas += ["", aviso_2fa]
    linhas += ["", nao_esperava]
    texto = "\n".join(linhas) + "\n"

    avisos = [_html.escape(validade)] + ([_html.escape(aviso_2fa)] if exige_2fa else [])
    pagina = _pagina(
        etiqueta="Convite de acesso",
        titulo="Seu acesso está pronto",
        preheader=f"Crie a sua senha para entrar no {SISTEMA}.",
        paragrafos=[f"{_html.escape(saudacao)} {_html.escape(quem_txt)} "
                    "Crie a sua senha para entrar."],
        botao=("Criar minha senha", link),
        avisos=avisos,
        nota="<strong>Não esperava este convite?</strong> Ignore este e-mail: nada acontece.",
    )
    return assunto, pagina, texto


def teste_de_configuracao() -> tuple[str, str, str]:
    """E-mail curto do `./venv/bin/python -m contas.cli email-teste`. Não leva link nem dado de pessoa."""
    assunto = f"{SISTEMA}: teste de e-mail"
    texto = (f"Este é um teste do envio de e-mail do {SISTEMA}.\n\n"
             "Se você recebeu, está tudo certo. Nenhuma ação é necessária.\n")
    pagina = _pagina(
        etiqueta="Teste",
        titulo="O envio de e-mail está funcionando",
        preheader="Teste de configuração. Nenhuma ação é necessária.",
        paragrafos=[f"Este é um teste do envio de e-mail do {SISTEMA}. "
                    "Se você recebeu, está tudo certo. Nenhuma ação é necessária."],
    )
    return assunto, pagina, texto


def alerta_codigo_errado(nome: str, quando: str) -> tuple[str, str, str]:
    """Aviso: alguém acertou a SENHA e errou o código do 2FA (decisão do usuário). Sem link
    e sem IP (o IP que o app vê pode ser o do túnel); só o horário e o que fazer."""
    nome = _uma_linha(nome)
    quando = _uma_linha(quando)
    assunto = f"{SISTEMA}: tentativa de entrar na sua conta"
    saudacao = f"Olá, {nome}." if nome else "Olá."
    corpo = (f"Em {quando}, alguém digitou a sua SENHA certa e errou o código da verificação em "
             "duas etapas. Se foi você, ignore este aviso.")
    acao = ("Se não foi você, a sua senha vazou: troque-a agora em Minha conta (ou pelo "
            "\"Esqueci minha senha\") e avise o administrador.")
    texto = f"{saudacao}\n\n{corpo}\n\n{acao}\n"
    pagina = _pagina(
        etiqueta="Alerta de segurança",
        titulo="Alguém tentou entrar na sua conta",
        preheader="A senha estava certa, o código da verificação em duas etapas não.",
        paragrafos=[f"{_html.escape(saudacao)} {_html.escape(corpo)}"],
        nota=f"<strong>Não foi você?</strong> {_html.escape(acao)}",
    )
    return assunto, pagina, texto
