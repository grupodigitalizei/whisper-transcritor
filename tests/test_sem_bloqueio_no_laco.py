"""Rodada 19: nenhuma rota faz trabalho bloqueante direto no laço de eventos.

Uma rota `async def` roda no laço: qualquer leitura de catálogo (JSON com fsync),
SQLite, DNS, subprocess ou trava disputada por jobs dentro dela para o servidor
inteiro. Duas regras, conferidas no código-fonte (AST), sem subir o app:

  1. rota `async def` sem nenhum `await`/`async for`/`async with` no próprio corpo
     deveria ser `def` — o FastAPI roda `def` no threadpool;
  2. nas rotas que continuam `async`, as funções bloqueantes conhecidas só entram
     por referência (passadas a run_in_threadpool, _em_thread_*, _vs_na_fila,
     _vs_despachar), nunca chamadas direto no corpo.

Funções aninhadas (o `def _trabalho()` que vai para a thread) e lambdas não contam
como corpo da rota: o que elas fazem roda onde forem chamadas.
"""
import ast
import os

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_APP = os.path.join(_ROOT, "whisper-app.py")

_METODOS = {"get", "post", "put", "delete", "patch", "head", "options", "api_route"}

# Chamadas que bloqueiam (disco com fsync, SQLite, DNS, rede, processo).
_BLOQUEANTES = {
    "_load_history", "_load_media", "_ler_history", "_ler_media",
    "_save_to_history", "_save_media", "_ensure_folder_tree", "_pasta_nova_exige_modulo",
    "_require_file_access", "_validate_media_url", "_validate_webhook_url", "urlopen",
    # SQLite e a trava das gerações (Vídeos salvos, Roteiros), registro da API v1
    "_vs_video_or_404", "_vs_collection_or_404", "_vs_sync_md", "_vs_room", "_vs_dispatch",
    "_rt_conv_or_404", "_rt_reserve", "_rt_start", "_v1_idem_begin", "_v1_created",
    "_v1_queue_check",
    # catálogos e arquivos de resultado
    "_kickoff_url_transcription", "_kickoff_gdrive_transcription", "_carousel_load_transcript",
    "_ensure_markdown", "_original_name_for", "_original_media_name_for", "_visibility_for_file",
    "_acesso_em_lote", "_visibilidade_da_equipe", "_arquivo_visivel_para_equipe",
    "_pastas_visiveis_para_equipe", "_atomic_write_json", "_update_history_status",
}
# Módulos inteiros: qualquer `modulo.algo(...)` bloqueia.
_MODULOS_BLOQUEANTES = {"subprocess", "videos_repo", "roteiros_repo"}
# ...menos as funções puras desses módulos (só texto, sem disco nem banco).
_PURAS = {"videos_repo.detect_platform", "videos_repo.url_key"}


def _arvore():
    with open(_APP, encoding="utf-8") as fh:
        return ast.parse(fh.read())


def _eh_rota(fn) -> bool:
    return any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
               and d.func.attr in _METODOS for d in fn.decorator_list)


def _corpo(fn):
    """Os nós do corpo da função, sem descer em funções aninhadas, lambdas e classes."""
    aninhada = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
    pilha = [n for n in fn.body if not isinstance(n, aninhada)]
    while pilha:
        no = pilha.pop()
        yield no
        pilha.extend(f for f in ast.iter_child_nodes(no) if not isinstance(f, aninhada))


def _tem_await(fn) -> bool:
    return any(isinstance(n, (ast.Await, ast.AsyncFor, ast.AsyncWith)) for n in _corpo(fn))


def _rotas_async():
    return [n for n in ast.walk(_arvore()) if isinstance(n, ast.AsyncFunctionDef) and _eh_rota(n)]


def _chamada_bloqueante(call: ast.Call) -> "str | None":
    f = call.func
    if isinstance(f, ast.Name) and f.id in _BLOQUEANTES:
        return f.id
    if isinstance(f, ast.Attribute):
        if f.attr in _BLOQUEANTES:
            return f.attr
        base = f.value
        while isinstance(base, ast.Attribute):
            base = base.value
        if isinstance(base, ast.Name) and base.id in _MODULOS_BLOQUEANTES:
            nome = f"{base.id}.{f.attr}"
            return None if nome in _PURAS else nome
    return None


def test_a_varredura_enxerga_as_rotas():
    """Guarda contra passar no vazio (decorador renomeado, arquivo trocado)."""
    arvore = _arvore()
    rotas = [n for n in ast.walk(arvore)
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and _eh_rota(n)]
    assert len(rotas) > 150
    assert len(_rotas_async()) > 20


def test_rota_async_sem_await_deveria_ser_def():
    sem_await = [f"{fn.lineno}:{fn.name}" for fn in _rotas_async() if not _tem_await(fn)]
    assert sem_await == [], ("rota `async def` sem await roda inteira no laço de eventos; "
                             f"troque por `def`: {sem_await}")


def test_rota_async_nao_chama_bloqueante_direto():
    achados = []
    for fn in _rotas_async():
        for no in _corpo(fn):
            if isinstance(no, ast.Call):
                nome = _chamada_bloqueante(no)
                if nome:
                    achados.append(f"{no.lineno}:{fn.name} chama {nome}")
    assert achados == [], ("chamada bloqueante no laço de eventos; leve para "
                           f"run_in_threadpool/_em_thread_*/_vs_na_fila: {sorted(achados)}")


def test_nao_espera_await_de_funcao_que_virou_def():
    """Uma rota `async` que reaproveita outra rota (`await api_x(...)`) quebra com TypeError
    quando a de dentro vira `def`. Vale para qualquer função async do módulo."""
    arvore = _arvore()
    sincronas = {n.name for n in arvore.body if isinstance(n, ast.FunctionDef)}
    assincronas = {n.name for n in arvore.body if isinstance(n, ast.AsyncFunctionDef)}
    achados = []
    for fn in ast.walk(arvore):
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        for no in _corpo(fn):
            if (isinstance(no, ast.Await) and isinstance(no.value, ast.Call)
                    and isinstance(no.value.func, ast.Name)
                    and no.value.func.id in sincronas - assincronas):
                achados.append(f"{no.lineno}:{fn.name} faz await de {no.value.func.id}")
    assert achados == [], achados
