#!/usr/bin/env python3
"""Inventário e limpeza do que o app guarda em disco.

Por que existe
──────────────
O app acumula coisas em lugares diferentes (mídia original, resultados de
transcrição, datasets de coleta, miniaturas, planilhas exportadas) e não havia
uma tela para ver o total nem para apagar seletivamente. Quem quisesse
recuperar espaço tinha que ir pelo Finder — sem saber o que era seguro remover.

Como está organizado
────────────────────
Cada CATEGORIA declara onde mora, o que é um "item" ali e o quanto aquilo é
recuperável se for apagado:

  regeneravel=True  → o app refaz sozinho quando precisar (cache, planilhas)
  regeneravel=False → é conteúdo do usuário; apagar é definitivo

Quem consome isto decide o tom do aviso a partir desse campo, em vez de manter
uma lista de exceções na interface.

O módulo não importa o whisper-app: quem sabe dizer se um arquivo está em uso
agora é injetado por `configure()` — do contrário a limpeza poderia apagar o
arquivo de uma transcrição em andamento.
"""
from __future__ import annotations

import os
import re
import shutil
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPT_DIR, ".whisper_data")

UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
RESULTS_DIR = os.path.join(DATA_DIR, "results")
SOCIAL_DIR = os.path.join(DATA_DIR, "social")
SOCIAL_DATA_DIR = os.path.join(SOCIAL_DIR, "data")
SOCIAL_CACHE_DIR = os.path.join(SOCIAL_DIR, "cache", "thumbs")
SOCIAL_EXPORT_DIR = os.path.join(SOCIAL_DIR, "exports")
SOCIAL_MEDIA_DIR = os.path.join(SOCIAL_DIR, "media")
CAROUSELS_DIR = os.path.join(DATA_DIR, "carousels")

# Injetado pelo app: devolve o task_id se o arquivo estiver em uso agora.
_em_uso = lambda filename: None  # noqa: E731


def configure(*, em_uso=None) -> None:
    global _em_uso
    if em_uso is not None:
        _em_uso = em_uso


# ── util ───────────────────────────────────────────────────────────────────
def _tamanho_de(caminho: str) -> int:
    """Bytes ocupados por um arquivo ou por uma pasta inteira."""
    try:
        if os.path.isfile(caminho):
            return os.path.getsize(caminho)
        total = 0
        for raiz, _, arquivos in os.walk(caminho):
            for f in arquivos:
                try:
                    total += os.path.getsize(os.path.join(raiz, f))
                except OSError:
                    pass
        return total
    except OSError:
        return 0


def _mtime(caminho: str) -> float:
    try:
        return os.path.getmtime(caminho)
    except OSError:
        return 0.0


def _listar(pasta: str) -> list:
    try:
        return sorted(os.listdir(pasta))
    except OSError:
        return []


# ── categorias ─────────────────────────────────────────────────────────────
# `id` é o que a interface manda de volta nas chamadas de exclusão.
CATEGORIAS = {
    "uploads": {
        "titulo": "Mídias originais",
        "descricao": "Áudios e vídeos baixados ou enviados. As transcrições "
                     "continuam salvas mesmo se você apagar a mídia.",
        "pasta": UPLOAD_DIR,
        "regeneravel": False,
    },
    "results": {
        "titulo": "Transcrições",
        "descricao": "O texto de cada transcrição (.txt, .srt, .json, .md). "
                     "Apagar aqui remove o conteúdo em si.",
        "pasta": RESULTS_DIR,
        "regeneravel": False,
    },
    "social_data": {
        "titulo": "Coletas de redes sociais",
        "descricao": "As listas de posts que aparecem em “Coletas anteriores”.",
        "pasta": SOCIAL_DATA_DIR,
        "regeneravel": False,
    },
    "social_media": {
        "titulo": "Mídia de redes sociais",
        "descricao": "Vídeos e imagens baixados pela aba Redes Sociais.",
        "pasta": SOCIAL_MEDIA_DIR,
        "regeneravel": False,
    },
    "carousels": {
        "titulo": "Carrosséis",
        "descricao": "Os carrosséis criados na aba Carrosséis (slides, imagens e "
                     "vídeo/áudio de origem). Apagar aqui remove o carrossel inteiro.",
        "pasta": CAROUSELS_DIR,
        "regeneravel": False,
    },
    "social_exports": {
        "titulo": "Planilhas exportadas",
        "descricao": "Excel e CSV gerados nas coletas. Podem ser exportados de novo.",
        "pasta": SOCIAL_EXPORT_DIR,
        "regeneravel": True,
    },
    "social_cache": {
        "titulo": "Miniaturas em cache",
        "descricao": "Capas baixadas para o mosaico. O app rebaixa quando precisar.",
        "pasta": SOCIAL_CACHE_DIR,
        "regeneravel": True,
    },
}


def _item_de(cat_id: str, nome: str, caminho: str) -> dict:
    item = {
        "id": nome,
        "nome": nome,
        "bytes": _tamanho_de(caminho),
        "modificado": _mtime(caminho),
        "em_uso": bool(_em_uso(nome)) if cat_id == "uploads" else False,
    }
    if cat_id == "social_data":
        # ds_id costuma ser "<perfil>_<data>_<hora>.json" — mostra bonito.
        base = nome[:-5] if nome.endswith(".json") else nome
        m = re.match(r"^(.*)_(\d{4}-\d{2}-\d{2})_(\d{4})$", base)
        if m:
            item["nome"] = f"@{m.group(1)}"
            item["detalhe"] = f"{m.group(2)} às {m.group(3)[:2]}:{m.group(3)[2:]}"
        item["ds_id"] = base
    return item


def overview() -> dict:
    """Resumo de todas as categorias, para a tela principal."""
    cats = []
    total = 0
    for cat_id, cfg in CATEGORIAS.items():
        pasta = cfg["pasta"]
        nomes = _listar(pasta)
        tamanho = _tamanho_de(pasta)
        total += tamanho
        cats.append({
            "id": cat_id,
            "titulo": cfg["titulo"],
            "descricao": cfg["descricao"],
            "regeneravel": cfg["regeneravel"],
            "itens": len(nomes),
            "bytes": tamanho,
            "existe": os.path.isdir(pasta),
        })
    cats.sort(key=lambda c: c["bytes"], reverse=True)
    return {"categorias": cats, "total_bytes": total,
            "livre_bytes": _espaco_livre()}


def _espaco_livre() -> int:
    try:
        st = os.statvfs(DATA_DIR)
        return st.f_bavail * st.f_frsize
    except OSError:
        return 0


def _item_visivel(cat_id: str, nome: str) -> bool:
    """A categoria "carousels" aponta para a pasta que também guarda ai.json
    (chaves de IA cifradas), _identities.json e _usage/, todos com nome iniciado
    por "_". Só os carrosséis de verdade podem ser listados, servidos ou
    apagados por aqui — nunca a configuração de IA nem as identidades."""
    if cat_id == "carousels":
        return not nome.startswith("_")
    return True


def listar_itens(cat_id: str, limite: int = 500) -> dict:
    """Itens de uma categoria, do maior para o menor."""
    cfg = CATEGORIAS.get(cat_id)
    if not cfg:
        raise KeyError("categoria desconhecida")
    pasta = cfg["pasta"]
    itens = [_item_de(cat_id, nome, os.path.join(pasta, nome))
             for nome in _listar(pasta) if _item_visivel(cat_id, nome)]
    itens.sort(key=lambda i: i["bytes"], reverse=True)
    truncado = len(itens) > limite
    return {"id": cat_id, "titulo": cfg["titulo"],
            "regeneravel": cfg["regeneravel"],
            "itens": itens[:limite], "total": len(itens), "truncado": truncado}


def _dentro_de(caminho: str, pasta: str) -> bool:
    """Garante que o alvo não escapou da pasta da categoria."""
    try:
        return os.path.commonpath([os.path.realpath(caminho),
                                   os.path.realpath(pasta)]) == os.path.realpath(pasta)
    except (ValueError, OSError):
        return False


def apagar(cat_id: str, ids: list) -> dict:
    """Apaga itens de uma categoria. Devolve o que saiu e o que foi poupado."""
    cfg = CATEGORIAS.get(cat_id)
    if not cfg:
        raise KeyError("categoria desconhecida")
    pasta = cfg["pasta"]

    apagados, liberados, falhas, em_uso = 0, 0, [], []
    for bruto in ids:
        nome = os.path.basename((bruto or "").strip())
        if not nome or nome in (".", ".."):
            continue
        if not _item_visivel(cat_id, nome):   # ai.json / _identities.json / _usage: nunca
            falhas.append(nome)
            continue
        caminho = os.path.join(pasta, nome)
        if not _dentro_de(caminho, pasta) or not os.path.exists(caminho):
            falhas.append(nome)
            continue
        # Arquivo que uma transcrição/download está usando agora fica de fora:
        # apagá-lo quebraria a tarefa em andamento.
        if cat_id == "uploads" and _em_uso(nome):
            em_uso.append(nome)
            continue
        tamanho = _tamanho_de(caminho)
        try:
            if os.path.isdir(caminho):
                shutil.rmtree(caminho)
            else:
                os.remove(caminho)
            apagados += 1
            liberados += tamanho
        except OSError:
            falhas.append(nome)
    return {"apagados": apagados, "liberados_bytes": liberados,
            "falhas": falhas, "em_uso": em_uso}


def apagar_uploads_antigos(dias: float, agora: float | None = None) -> dict:
    """Apaga os arquivos enviados (categoria "uploads") com mais de `dias` dias.

    Para quem guarda o texto em outro lugar e não quer o disco enchendo de áudio e vídeo.
    Usa `apagar`, então o arquivo que uma tarefa está usando agora fica de fora.
    `dias` <= 0 não apaga nada.
    """
    if not dias or dias <= 0:
        return {"apagados": 0, "liberados_bytes": 0, "falhas": [], "em_uso": []}
    limite = (agora if agora is not None else time.time()) - float(dias) * 86400
    pasta = CATEGORIAS["uploads"]["pasta"]
    velhos = [n for n in _listar(pasta)
              if _item_visivel("uploads", n) and _mtime(os.path.join(pasta, n)) < limite]
    return apagar("uploads", velhos)

def limpar_categoria(cat_id: str) -> dict:
    """Esvazia uma categoria inteira (usado nas regeneráveis)."""
    cfg = CATEGORIAS.get(cat_id)
    if not cfg:
        raise KeyError("categoria desconhecida")
    return apagar(cat_id, _listar(cfg["pasta"]))


# ── previsualização ────────────────────────────────────────────────────────
# Apagar às cegas é o risco real desta tela: os nomes de arquivo são gerados
# ("0032380b_DR4xe-djYWF") e não dizem nada sobre o conteúdo. Cada categoria
# devolve o que dá para mostrar sem carregar o arquivo inteiro na memória.

_TRECHO_MAX = 1200          # caracteres de texto no preview
_LISTA_MAX = 12             # itens listados dentro de uma coleta


def _preview_transcricao(pasta: str) -> dict:
    """Primeiras linhas do .txt + o que mais existe na pasta."""
    arquivos = _listar(pasta)
    txt = next((f for f in arquivos if f.endswith(".txt")
                and not f.endswith("_timestamps.txt")), None)
    trecho, palavras = "", None
    if txt:
        try:
            with open(os.path.join(pasta, txt), encoding="utf-8", errors="replace") as f:
                bruto = f.read(_TRECHO_MAX + 400)
            palavras = len(bruto.split())
            trecho = bruto[:_TRECHO_MAX]
            if len(bruto) > _TRECHO_MAX:
                trecho = trecho.rsplit(" ", 1)[0] + "…"
        except OSError:
            pass
    return {
        "tipo": "texto",
        "texto": trecho or "(sem texto legível nesta pasta)",
        "detalhes": [
            {"rotulo": "Formatos", "valor": ", ".join(
                sorted({os.path.splitext(a)[1].lstrip(".") or "?" for a in arquivos})) or "—"},
            {"rotulo": "Arquivos", "valor": str(len(arquivos))},
        ] + ([{"rotulo": "Palavras (no trecho lido)", "valor": f"{palavras:,}".replace(",", ".")}]
             if palavras else []),
    }


def _preview_coleta(caminho: str) -> dict:
    """Perfil, quantidade e os primeiros posts do dataset."""
    import json
    try:
        with open(caminho, encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return {"tipo": "texto", "texto": "(não foi possível ler esta coleta)",
                "detalhes": []}
    perfil = payload.get("profile") or {}
    linhas = payload.get("rows") or payload.get("items") or []
    def _texto(v) -> str:
        """A legenda vem em dois formatos: string (datasets normalizados) e
        objeto {"text": ...} (resposta crua da API do Instagram)."""
        if isinstance(v, dict):
            v = v.get("text") or v.get("title") or ""
        return str(v or "").strip().replace("\n", " ")

    posts = []
    for r in linhas[:_LISTA_MAX]:
        if not isinstance(r, dict):
            continue
        legenda = _texto(r.get("caption")) or _texto(r.get("title"))
        posts.append({
            "titulo": legenda[:90] or "(sem legenda)",
            "sub": " · ".join(x for x in [
                (r.get("date") or "")[:10],
                f"{r.get('likes')} curtidas" if r.get("likes") else "",
                f"{r.get('views')} views" if r.get("views") else "",
            ] if x),
            "thumb": r.get("thumb_url"),
        })
    return {
        "tipo": "lista",
        "itens": posts,
        "restantes": max(0, len(linhas) - len(posts)),
        "detalhes": [
            {"rotulo": "Perfil", "valor": "@" + (perfil.get("username") or "?")},
            {"rotulo": "Rede", "valor": perfil.get("platform") or "—"},
            {"rotulo": "Posts", "valor": str(len(linhas))},
            {"rotulo": "Coletado em", "valor": (payload.get("collected_at") or "")[:16].replace("T", " ")},
        ],
    }


def preview(cat_id: str, item_id: str) -> dict:
    """Prévia de um item, para conferir antes de apagar."""
    cfg = CATEGORIAS.get(cat_id)
    if not cfg:
        raise KeyError("categoria desconhecida")
    nome = os.path.basename((item_id or "").strip())
    caminho = os.path.join(cfg["pasta"], nome)
    if not nome or not _dentro_de(caminho, cfg["pasta"]) or not os.path.exists(caminho):
        raise FileNotFoundError("item não encontrado")

    base = {"id": nome, "nome": nome, "bytes": _tamanho_de(caminho),
            "modificado": _mtime(caminho), "categoria": cat_id}

    if cat_id == "results":
        return {**base, **_preview_transcricao(caminho)}
    if cat_id == "social_data":
        return {**base, **_preview_coleta(caminho)}
    if cat_id == "uploads":
        ext = os.path.splitext(nome)[1].lower()
        video = ext in (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi")
        from urllib.parse import quote
        return {
            **base,
            "tipo": "video" if video else "audio",
            # rota de STREAM (inline, com Range), não a de download: um <video>
            # apontado para a rota de download não reproduz.
            "url": f"/api/storage/uploads/stream/{quote(nome)}",
            # o botão de baixar continua usando a rota própria, que manda o
            # arquivo com o nome original.
            "url_download": f"/api/download-media/{quote(nome)}",
            "detalhes": [{"rotulo": "Formato", "valor": ext.lstrip(".").upper() or "—"}],
        }
    if cat_id in ("social_cache",):
        from urllib.parse import quote
        return {**base, "tipo": "imagem",
                "url": f"/api/storage/social_cache/arquivo/{quote(nome)}",
                "detalhes": []}
    # exports e mídia social: sem prévia útil além dos metadados
    return {**base, "tipo": "arquivo", "detalhes": [
        {"rotulo": "Formato", "valor": os.path.splitext(nome)[1].lstrip(".").upper() or "—"}]}


def caminho_de(cat_id: str, item_id: str) -> str:
    """Caminho absoluto validado — para servir o arquivo na prévia."""
    cfg = CATEGORIAS.get(cat_id)
    if not cfg:
        raise KeyError("categoria desconhecida")
    nome = os.path.basename((item_id or "").strip())
    caminho = os.path.join(cfg["pasta"], nome)
    if (not nome or not _item_visivel(cat_id, nome)
            or not _dentro_de(caminho, cfg["pasta"]) or not os.path.isfile(caminho)):
        raise FileNotFoundError("item não encontrado")
    return caminho


# ── sobras que não são de nenhuma categoria ────────────────────────────────
def sobras() -> list:
    """Arquivos soltos em .whisper_data que não deveriam estar ali.

    O caso concreto: o iCloud cria cópias de conflito ("history 2.json") e o
    app deixou backups antigos de auth. Não somem sozinhos e ninguém sabe que
    existem — mas também não podem ser apagados às cegas, então aparecem
    listados à parte, com o motivo.
    """
    # Tudo que é do app entra aqui, senão vira "sobra" apagável — foi assim que
    # videos/ (banco e mídia), webhooks.json e api_keys.json acabaram oferecidos
    # para exclusão (inclusive a uma chave de API, que é barrada em /api/videos-
    # salvos e /api/integracoes). Ao adicionar um módulo novo, inclua o nome aqui.
    esperados = {"history.json", "media.json", "folders.json", "settings.json",
                 "auth.json", "sessions.json", "subscriptions.json",
                 "public_folders.json", "uploads", "results", "social", "carousels",
                 "videos", "api_keys.json", "api_jobs.json", "webhooks.json",
                 "webhook_deliveries.json", "app.log", "server.out", "kb_folders.json",
                 "roteiros", "edicao"}
    out = []
    for nome in _listar(DATA_DIR):
        if nome in esperados or nome.startswith("."):
            continue
        caminho = os.path.join(DATA_DIR, nome)
        if re.search(r" \d+\.json$", nome):
            motivo = "cópia criada pelo iCloud ao sincronizar"
        elif ".bak" in nome:
            motivo = "backup antigo"
        else:
            motivo = "não faz parte dos arquivos do app"
        out.append({"id": nome, "nome": nome, "bytes": _tamanho_de(caminho),
                    "modificado": _mtime(caminho), "motivo": motivo})
    out.sort(key=lambda i: i["bytes"], reverse=True)
    return out


def apagar_sobras(ids: list) -> dict:
    """Apaga arquivos listados por sobras(). Nunca toca nos esperados."""
    validos = {s["id"] for s in sobras()}
    apagados, liberados, falhas = 0, 0, []
    for bruto in ids:
        nome = os.path.basename((bruto or "").strip())
        if nome not in validos:
            falhas.append(nome)
            continue
        caminho = os.path.join(DATA_DIR, nome)
        tamanho = _tamanho_de(caminho)
        try:
            if os.path.isdir(caminho):
                shutil.rmtree(caminho)
            else:
                os.remove(caminho)
            apagados += 1
            liberados += tamanho
        except OSError:
            falhas.append(nome)
    return {"apagados": apagados, "liberados_bytes": liberados, "falhas": falhas}
