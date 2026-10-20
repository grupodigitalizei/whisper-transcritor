"""Permissão por módulo: que abas cada pessoa enxerga — e alcança.

O CATÁLOGO mora no código (abaixo); a CONCESSÃO mora no banco
(`usuario_modulos`). Catálogo no código porque cada módulo é amarrado a rotas
e páginas que só existem no código: um módulo criado só no banco não teria o
que proteger.

Dois tipos de módulo:

* **concedíveis** — as abas que a equipe usa. O admin marca e
  desmarca por pessoa.
* **só administrador** — continuam decididos por `is_admin`, como sempre
  foram (as APIs deles já têm `_require_admin` em dezenas de lugares).
  Aparecem na tela de Usuários só como informativo. Dar uma aba de admin a
  alguém por engano numa grade de caixinhas é fácil demais (GC sql/008,
  `admin_only`) — por isso `definir` recusa.

"Esconder o item do menu não é permissão, é decoração" (GC security.py): por
isso `bloqueio()` é chamado pelo middleware em toda requisição e barra PÁGINA
e API. A exceção conhecida é o módulo `transcricoes`, que não tem prefixo de
API próprio (as rotas de transcrição servem o botão do topo e outras abas) —
ele restringe página e menu, e as AÇÕES que mudam o acervo (apagar, renomear,
pastas, cancelar, reprocessar: `bloqueio_acao`); ler e transcrever pela API
continuam abertos, e isso está dito no README. Pelo mesmo motivo,
Biblioteca e Download deixam de fora as rotas que dividem com outras abas
(baixar o original, abrir os extras, o download simples do botão do topo).

Não importa o whisper-app (evita import circular): as rotas das páginas estão
repetidas aqui como texto, e tests/test_contas_modulos.py confere que batem
com `_PAGES`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from . import ContaErro, db


@dataclass(frozen=True)
class Modulo:
    chave: str
    rotulo: str
    paginas: tuple[str, ...]          # ids de _PAGES de whisper-app
    rotas_pagina: tuple[str, ...]     # path == r ou path.startswith(r + "/"); r terminando em "/" casa por prefixo
    prefixos_api: tuple[str, ...]     # path.startswith(p) (mesma regra de _BEARER_FORBIDDEN_PREFIXES)
    so_admin: bool


CATALOGO: tuple[Modulo, ...] = (
    # concedíveis (a equipe já acessa hoje)
    Modulo("transcricoes", "Transcrições", ("transcricoes",), ("/transcricoes",), (), False),
    Modulo("videos-salvos", "Biblioteca de conhecimento", ("videos-salvos",), ("/videos-salvos",),
           ("/api/videos-salvos",), False),
    # Biblioteca: as rotas que SÓ a tela da Biblioteca usa (listar, apagar,
    # baixar o original com extras, baixar em ZIP). O /api/download-media/ e o
    # /api/media-extra/ ficam de fora de propósito: a aba Transcrições também
    # baixa o original e abre os extras por eles (transcricoes.js, common.js),
    # e quem tem só Transcrições perderia esses botões. Ver o README.
    Modulo("biblioteca", "Repositório de Mídia", ("biblioteca",), ("/biblioteca",),
           ("/api/media-history", "/api/delete-media/", "/api/download-media-full/",
            "/api/download-media-zip"), False),
    Modulo("download", "Download Avançado", ("download",), ("/download",),
           ("/api/download-advanced", "/api/resolve-playlist"), False),
    Modulo("carrosseis", "Carrosséis", ("carrosseis",), ("/carrosseis", "/c/"),
           ("/api/carousel",), False),
    # Roteiros: cada pessoa vê só os próprios (dono "u:<id>"); a área /api/roteiros/admin
    # (chaves, modelo, método) continua só do administrador (_require_admin no router).
    Modulo("roteiros", "Roteiros", ("roteiros",), ("/roteiros",), ("/api/roteiros",), False),
    # só administrador (aparecem na tela de Usuários como informativo, não marcáveis)
    Modulo("enviar", "Enviar", ("enviar",), ("/enviar",), (), True),
    Modulo("publicas", "Transcrições Públicas", ("publicas",), ("/publicas",), (), True),
    Modulo("assinaturas", "Assinaturas", ("assinaturas",), ("/assinaturas",), (), True),
    # /api/social/ aqui é a segunda tranca: o porteiro já fecha o prefixo para
    # quem não é admin (usa a sessão logada do Instagram do dono).
    Modulo("redes-sociais", "Redes Sociais", ("redes-sociais",), ("/redes-sociais",),
           ("/api/social/",), True),
    Modulo("armazenamento", "Armazenamento", ("armazenamento",), ("/armazenamento",), (), True),
    Modulo("comprimir", "Comprimir Vídeo", ("comprimir",), ("/comprimir",), (), True),
    # Configurações e Integrações: uma página com abas, todas só do administrador
    Modulo("configuracoes", "Configurações e Integrações", ("configuracoes", "config-roteiros"),
           ("/configuracoes", "/configuracoes/roteiros"), (), True),
    Modulo("integracoes", "API e webhooks", ("integracoes",), ("/integracoes",), (), True),
    Modulo("admin-ia", "IA: texto, imagens e transcrição", ("admin-ia",), ("/admin/ia",), (), True),
    Modulo("usuarios", "Usuários", ("usuarios",), ("/admin/usuarios",), ("/api/contas/admin",), True),
)

_POR_CHAVE: dict[str, Modulo] = {m.chave: m for m in CATALOGO}

CONCEDIVEIS: tuple[str, ...] = tuple(m.chave for m in CATALOGO if not m.so_admin)
# Conta nova de não-admin nasce com o que a equipe tem hoje (todos usavam a
# mesma senha "public" e viam todas as abas da equipe). Tirar acesso é decisão do admin
# na tela, não efeito colateral da migração (GC sql/008: "quem já existe não
# pode perder acesso na migração").
PADRAO_NOVO_USUARIO: tuple[str, ...] = CONCEDIVEIS
# Páginas que todo usuário logado vê, sem módulo: Minha conta (senha, 2FA, sessões).
PAGINAS_SEMPRE: frozenset[str] = frozenset({"conta"})

_SEM_MODULO = "/conta"


def chaves() -> list[str]:
    return [m.chave for m in CATALOGO]


def obter(chave: str) -> Modulo | None:
    return _POR_CHAVE.get(chave) if isinstance(chave, str) else None


def catalogo_publico() -> list[dict]:
    return [{"chave": m.chave, "rotulo": m.rotulo, "so_admin": m.so_admin} for m in CATALOGO]


def _validar(chaves_pedidas: "Iterable[str] | None") -> list[str]:
    """Lista limpa (sem repetição, na ordem do catálogo) ou ContaErro 400.

    Só-admin é recusado com 400 em vez de ignorado: aceitar a gravação daria a
    impressão (na tela e no banco) de um acesso que o middleware não concede.
    """
    if chaves_pedidas is None:
        return []
    if isinstance(chaves_pedidas, str):
        # "carrosseis" solto viraria 10 chaves de uma letra cada
        chaves_pedidas = [chaves_pedidas]
    pedidas: set[str] = set()
    for ch in chaves_pedidas:
        m = obter(ch)
        if m is None or m.so_admin:
            raise ContaErro(f"Módulo inválido: {str(ch)[:60]}", 400)
        pedidas.add(m.chave)
    return [ch for ch in CONCEDIVEIS if ch in pedidas]


def _gravar(c, usuario_id: int, chaves_limpas: list[str], por: int | None) -> None:
    """Substitui o conjunto dentro da transação `c` de quem chama.

    Apaga só o que saiu e insere só o que entrou: quem manteve um módulo
    conserva `concedido_em`/`concedido_por` originais (a tela pode mostrar
    "desde quando").
    """
    agora = db.agora()
    if chaves_limpas:
        marcas = ",".join("?" * len(chaves_limpas))
        c.execute(f"DELETE FROM usuario_modulos WHERE usuario_id = ? AND modulo NOT IN ({marcas})",
                  (usuario_id, *chaves_limpas))
    else:
        c.execute("DELETE FROM usuario_modulos WHERE usuario_id = ?", (usuario_id,))
    for ch in chaves_limpas:
        c.execute("INSERT OR IGNORE INTO usuario_modulos (usuario_id, modulo, concedido_em, concedido_por)"
                  " VALUES (?, ?, ?, ?)", (usuario_id, ch, agora, por))


def do_usuario(usuario_id: int, is_admin: bool) -> frozenset[str]:
    """Admin → todas as chaves; senão as concedidas ∩ CONCEDIVEIS.

    A interseção protege contra linha velha no banco: um módulo que deixou de
    ser concedível (ou foi removido do catálogo) não vale só por estar gravado.
    """
    if is_admin:
        return frozenset(chaves())
    with db.read() as c:
        linhas = c.execute("SELECT modulo FROM usuario_modulos WHERE usuario_id = ?",
                           (usuario_id,)).fetchall()
    return frozenset(r["modulo"] for r in linhas) & frozenset(CONCEDIVEIS)


def definir(usuario_id: int, chaves: "Iterable[str]", *, por: int | None = None) -> frozenset[str]:
    """Substitui os módulos da pessoa. 400 módulo inválido; 404 conta inexistente. Audita."""
    from . import auditoria, usuarios   # tardio: usuarios importa este módulo

    limpas = _validar(chaves)
    with db.write() as c:
        linha = c.execute("SELECT email FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
        if linha is None:
            raise ContaErro("Conta não encontrada.", 404)
        _gravar(c, usuario_id, limpas, por)
        email = linha["email"]
    rotulos = ", ".join(_POR_CHAVE[ch].rotulo for ch in limpas) or "nenhum"
    auditoria.registrar("Admin", f"Alterou os módulos de {email}: {rotulos}",
                        ator=usuarios.obter(por) if por else None, alvo_id=usuario_id)
    return frozenset(limpas)


def modulo_da_pagina(page_id: str) -> str | None:
    for m in CATALOGO:
        if page_id in m.paginas:
            return m.chave
    return None


def paginas_permitidas(modulos: frozenset[str], is_admin: bool) -> frozenset[str]:
    """Ids de página liberados, sempre com PAGINAS_SEMPRE."""
    if is_admin:
        return frozenset(p for m in CATALOGO for p in m.paginas) | PAGINAS_SEMPRE
    tem = frozenset(modulos or ())
    return frozenset(p for m in CATALOGO if not m.so_admin and m.chave in tem
                     for p in m.paginas) | PAGINAS_SEMPRE


def _casa_pagina(path: str, rota: str) -> bool:
    if rota.endswith("/"):
        return path.startswith(rota)
    return path == rota or path.startswith(rota + "/")


def _modulo_do_path(path: str) -> Modulo | None:
    for m in CATALOGO:
        if any(_casa_pagina(path, r) for r in m.rotas_pagina):
            return m
        if any(path.startswith(p) for p in m.prefixos_api):
            return m
    return None


def bloqueio(path: str, modulos: frozenset[str], is_admin: bool) -> str | None:
    """Chave do módulo que barra `path` para esta pessoa, ou None.

    Path que não pertence a módulo nenhum → None: as checagens antigas de
    admin do whisper-app continuam valendo para ele, nada muda.
    """
    if is_admin or not isinstance(path, str):
        return None
    m = _modulo_do_path(path)
    if m is None:
        return None
    if m.so_admin or m.chave not in (modulos or ()):
        return m.chave
    return None


# Ações que MUDAM o acervo pelas rotas que Transcrições e Biblioteca dividem
# com o resto do app (e por isso não estão em `prefixos_api`). Ler e transcrever
# continuam abertos — são usados pelo botão "Transcrever" do topo e por outras
# abas (ver o README). Mas apagar, renomear, mover, criar pasta, cancelar,
# pausar e reprocessar só a tela de Transcrições (e, em parte, a da Biblioteca)
# fazem; sem nenhum desses módulos, quem tinha só Carrosséis — ou nada, e caía
# em Minha conta — apagava pela API o acervo público da equipe, e o
# DELETE /api/delete/{arquivo}?scope=media fazia o mesmo que o
# /api/delete-media/ que o módulo Biblioteca barra.
#
# Cada item: (métodos, regex do caminho, módulos — basta ter UM deles).
_LEITURA_E_ESCRITA = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
_ACOES_DO_ACERVO: tuple[tuple[frozenset, "re.Pattern[str]", tuple[str, ...]], ...] = (
    # Só a tela de Transcrições apaga por aqui (inclusive o original, pelo
    # "Excluir o quê?" dela) e renomeia.
    (frozenset({"DELETE"}), re.compile(r"^/api/delete/"), ("transcricoes",)),
    (frozenset({"POST"}), re.compile(r"^/api/rename/"), ("transcricoes",)),
    # Criar pasta, mover, cancelar/pausar/retomar e reprocessar: Transcrições
    # e Biblioteca (biblioteca.js e transcricoes.js usam as duas telas).
    # Renomear e apagar pasta NÃO entram aqui: são só do administrador
    # (`_require_admin` em /api/folders/rename e /delete, como no origin/main);
    # barrar por módulo antes faria a equipe ler "sem acesso ao módulo" e achar
    # que liberar o módulo resolvia.
    (frozenset({"POST"}), re.compile(r"^/api/folders/create$"),
     ("transcricoes", "biblioteca")),
    (frozenset({"POST"}), re.compile(r"^/api/move-to-folder$"), ("transcricoes", "biblioteca")),
    (frozenset({"DELETE"}), re.compile(r"^/api/transcribe/[^/]+$"), ("transcricoes", "biblioteca")),
    (frozenset({"POST"}), re.compile(r"^/api/transcribe/[^/]+/(pause|resume)$"),
     ("transcricoes", "biblioteca")),
    (frozenset({"POST"}), re.compile(r"^/api/retry(/|-batch$)"), ("transcricoes", "biblioteca")),
    # "Transcrever" da Biblioteca: num arquivo que já tem transcrição, refaz com
    # o modelo/idioma/tarefa que quem chama escolher — é o retry por outro nome.
    (frozenset({"POST"}), re.compile(r"^/api/transcribe-existing$"), ("transcricoes", "biblioteca")),
    # Rotas que várias telas dividem (D5, regra "qualquer um"): liberadas para quem tem PELO
    # MENOS UM dos módulos que as usam; quem não tem nenhum recebe 403. Baixar o original e
    # abrir os extras: Transcrições e Repositório de Mídia. Download simples do botão do topo:
    # o que ele baixa vai para o Repositório de Mídia, e Transcrições e Download Avançado
    # também baixam por ele.
    (_LEITURA_E_ESCRITA, re.compile(r"^/api/download-media/"), ("transcricoes", "biblioteca")),
    (_LEITURA_E_ESCRITA, re.compile(r"^/api/media-extra/"), ("transcricoes", "biblioteca")),
    # o ZIP com o original e os extras: mesmo conteúdo das duas rotas acima, num pacote só
    (_LEITURA_E_ESCRITA, re.compile(r"^/api/download-with-original/"), ("transcricoes", "biblioteca")),
    (frozenset({"POST"}), re.compile(r"^/api/yt-download-only$"), ("biblioteca", "transcricoes", "download")),
)


def bloqueio_acao(metodo: str, path: str, modulos: frozenset[str], is_admin: bool) -> str | None:
    """Chave do módulo que falta para esta AÇÃO no acervo, ou None.

    Complementa `bloqueio` (que é por prefixo, sem olhar o método) para as
    rotas divididas entre abas: ver `_ACOES_DO_ACERVO`.
    """
    if is_admin or not isinstance(path, str):
        return None
    metodo = str(metodo or "").upper()
    tem = frozenset(modulos or ())
    for metodos, padrao, precisa in _ACOES_DO_ACERVO:
        if metodo in metodos and padrao.match(path):
            return None if any(m in tem for m in precisa) else precisa[0]
    return None


def pagina_inicial(modulos: frozenset[str], is_admin: bool) -> str:
    """Primeira página permitida na ordem do catálogo; sem nenhuma, Minha conta.

    Quem não tem módulo nenhum entra e cai em /conta, em vez de num 303 em
    laço entre páginas que ele não pode abrir.
    """
    if is_admin:
        return _POR_CHAVE["transcricoes"].rotas_pagina[0]
    tem = frozenset(modulos or ())
    for ch in CONCEDIVEIS:
        if ch in tem:
            return _POR_CHAVE[ch].rotas_pagina[0]
    return _SEM_MODULO
