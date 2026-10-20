"""QR Code do cadastro do 2FA, em SVG data-URI.

`segno` é OPCIONAL: não está no venv e instalar é decisão do usuário. Sem ele
a função devolve `None` e a tela de Minha conta mostra o segredo em texto para
a pessoa digitar no aplicativo — o cadastro funciona do mesmo jeito, só dá
mais trabalho. Por isso o import mora dentro da função: um `import segno` no
topo derrubaria o import de `contas.dois_fatores`/`contas.rotas` (e o app
inteiro) num servidor sem a biblioteca.

SVG, e não PNG: não precisa de Pillow, escala sem borrar no celular e cabe
num data-URI que a página mostra direto num <img>, sem rota nova nem arquivo
em disco (o conteúdo é a `otpauth://` com o segredo — não pode ir para disco
nem para cache).
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def svg_data_uri(texto: str) -> str | None:
    """`data:image/svg+xml,...` do QR de `texto`, ou `None` sem segno."""
    try:
        import segno  # noqa: PLC0415 — opcional de propósito (ver docstring do módulo)
    except ImportError:
        return None
    try:
        # error="m": ~15% de redundância — o QR continua legível com a tela
        # do notebook refletindo luz ou a câmera fora de foco, sem crescer
        # tanto quanto "q"/"h". Cores fixas (fundo branco): leitor de QR
        # costuma falhar com o modo escuro invertido.
        return segno.make(texto, error="m").svg_data_uri(
            scale=6, border=2, dark="#101014", light="#ffffff")
    except Exception as exc:  # noqa: BLE001 — QR é conveniência, nunca derruba o cadastro
        # Só o NOME da exceção: a mensagem poderia trazer o texto, que é a
        # URI com o segredo em claro.
        log.warning("QR do 2FA não gerado (%s); a tela mostra o segredo", type(exc).__name__)
        return None
