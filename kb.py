#!/usr/bin/env python3
"""Base de Conhecimento: exporta transcrições do Whisper Transcritor para
pastas de fontes que a rotina do Claude consolida (ver kb/ROTINA.md).

Módulo puro + CLI, só stdlib. Nada sai da máquina.

Layout por pasta ativa, em KB_DIR/<pasta>/:
    fontes/<slug-do-nome>__<base>.md   cópia do .md da transcrição
    _estado.json                       {"processadas": {base: completed_at},
                                        "ultima_atualizacao": iso|None,
                                        "fontes": {base: {...}}}   (controle)
    _pendentes.md                      lista do que ainda não foi consolidado
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import datetime

DEFAULT_KB_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Base de Conhecimento")
FOLDERS_FILE = "kb_folders.json"
ESTADO = "_estado.json"
PENDENTES = "_pendentes.md"


# ── utilidades ─────────────────────────────────────────────────
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _atomic_write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _write_if_changed(path: str, text: str) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    _atomic_write(path, text)
    return True


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def slug(nome: str, maximo: int = 60) -> str:
    s = unicodedata.normalize("NFKD", nome or "")
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = s[:maximo].strip("-")
    return s or "sem-titulo"


def _norm_pasta(pasta: str) -> str:
    return (pasta or "").strip().strip("/")


def kb_path_for(kb_dir: str, pasta: str) -> str:
    """KB_DIR/<pasta>, garantindo que o caminho fica dentro de kb_dir."""
    if not isinstance(pasta, str) or not pasta.strip():
        raise ValueError("pasta vazia")
    if pasta.startswith(("/", "\\")) or os.path.isabs(pasta):
        raise ValueError("pasta absoluta não permitida")
    if "\x00" in pasta or "\\" in pasta:
        raise ValueError("pasta com caracteres inválidos")
    segs = pasta.strip("/").split("/")
    if not segs or any(s.strip() in ("", ".", "..") for s in segs):
        raise ValueError("pasta inválida")
    raiz = os.path.realpath(kb_dir)
    alvo = os.path.realpath(os.path.join(raiz, *[s.strip() for s in segs]))
    if alvo == raiz or os.path.commonpath([raiz, alvo]) != raiz:
        raise ValueError("pasta fora da base")
    return alvo


# ── pastas ativas ──────────────────────────────────────────────
def load_kb_folders(data_dir: str) -> list:
    data = _read_json(os.path.join(data_dir, FOLDERS_FILE), [])
    if not isinstance(data, list):
        return []
    out = []
    for p in data:
        if isinstance(p, str) and _norm_pasta(p) and _norm_pasta(p) not in out:
            out.append(_norm_pasta(p))
    return out


def set_kb_folder(data_dir: str, folder: str, ativo: bool) -> list:
    folder = _norm_pasta(folder)
    if not folder:
        raise ValueError("pasta vazia")
    atual = load_kb_folders(data_dir)
    if ativo and folder not in atual:
        atual.append(folder)
    elif not ativo and folder in atual:
        atual.remove(folder)
    _atomic_write(os.path.join(data_dir, FOLDERS_FILE),
                  json.dumps(atual, ensure_ascii=False, indent=2))
    return atual


def pastas_para_folder(data_dir: str, folder: str) -> list:
    """Pastas ativas que contêm `folder` (ela mesma ou ancestral). Para o gancho
    pós-transcrição: kb.exportar(data_dir, kb_dir, pastas_para_folder(...))."""
    folder = _norm_pasta(folder)
    return [p for p in load_kb_folders(data_dir)
            if folder == p or folder.startswith(p + "/")]


# ── leitura de metadados do .md ────────────────────────────────
_FONTE_LINHA = re.compile(r"\*\*Fonte original:\*\*\s*\[([^\]]*)\]\(([^)]*)\)")


def extrair_link(md: str) -> str:
    """Link de origem: `fonte:` do front matter ou linha **Fonte original:**."""
    if md.startswith("---"):
        fim = md.find("\n---", 3)
        if fim != -1:
            for ln in md[3:fim].splitlines():
                if ln.startswith("fonte:"):
                    v = ln[len("fonte:"):].strip()
                    try:
                        v = json.loads(v)
                    except ValueError:
                        v = v.strip("\"'")
                    if isinstance(v, str) and v:
                        return v
    m = _FONTE_LINHA.search(md)
    if m:
        return m.group(2).strip() or m.group(1).strip()
    return ""


def _md_de_txt(nome: str, texto: str, entry: dict) -> str:
    meta = " · ".join(p for p in (
        f"**Duração:** {entry['duration']}" if entry.get("duration") not in (None, "", "—") else None,
        f"**Idioma:** {entry['lang']}" if entry.get("lang") not in (None, "", "?") else None,
        f"**Transcrito em:** {entry['date']}" if entry.get("date") else None,
    ) if p)
    partes = [f"# {nome}"]
    if meta:
        partes += ["", meta]
    partes += ["", "---", "", texto.strip(), ""]
    return "\n".join(partes)


def _base_de(entry: dict) -> str:
    return os.path.splitext(entry.get("file", ""))[0]


def _load_history(data_dir: str) -> list:
    h = _read_json(os.path.join(data_dir, "history.json"), [])
    return h if isinstance(h, list) else []


def _conteudo_fonte(data_dir: str, entry: dict):
    base = _base_de(entry)
    d = os.path.join(data_dir, "results", base)
    for ext in ("md", "txt"):
        p = os.path.join(d, f"{base}.{ext}")
        try:
            with open(p, encoding="utf-8") as f:
                txt = f.read()
        except OSError:
            continue
        if not txt.strip():
            continue
        if ext == "md":
            return txt
        return _md_de_txt(entry.get("name") or base, txt, entry)
    return None


# ── estado ─────────────────────────────────────────────────────
def _estado(pasta_dir: str) -> dict:
    e = _read_json(os.path.join(pasta_dir, ESTADO), {})
    if not isinstance(e, dict):
        e = {}
    if not isinstance(e.get("processadas"), dict):
        e["processadas"] = {}
    if not isinstance(e.get("fontes"), dict):
        e["fontes"] = {}
    e.setdefault("ultima_atualizacao", None)
    return e


def _salvar_estado(pasta_dir: str, e: dict) -> None:
    _write_if_changed(os.path.join(pasta_dir, ESTADO),
                      json.dumps(e, ensure_ascii=False, indent=2, sort_keys=True))


def _pendentes_de(e: dict) -> list:
    """[(base, info)] ordenado por completed_at, das fontes não consolidadas."""
    pend = [(b, i) for b, i in e["fontes"].items()
            if b not in e["processadas"] or e["processadas"][b] != i.get("completed_at")]
    return sorted(pend, key=lambda x: (x[1].get("completed_at") or "", x[0]))


def _escrever_pendentes(pasta_dir: str, e: dict) -> None:
    caminho = os.path.join(pasta_dir, PENDENTES)
    pend = _pendentes_de(e)
    if not pend:
        if os.path.exists(caminho):
            os.remove(caminho)
        return
    linhas = ["# Fontes pendentes", "",
              f"{len(pend)} fonte(s) ainda não consolidada(s) nesta base.", ""]
    for _base, i in pend:
        linhas.append(f"- `{i['arquivo']}` — {i.get('titulo') or '(sem título)'}")
        linhas.append(f"  - Link de origem: {i.get('link') or '(sem link)'}")
        linhas.append(f"  - Data: {i.get('data') or '(sem data)'}")
    _write_if_changed(caminho, "\n".join(linhas) + "\n")


# ── API ────────────────────────────────────────────────────────
def exportar(data_dir: str, kb_dir: str, pastas=None) -> dict:
    ativas = load_kb_folders(data_dir)
    alvo = ativas if pastas is None else [_norm_pasta(p) for p in pastas
                                          if _norm_pasta(p) in ativas]
    history = [h for h in _load_history(data_dir)
               if isinstance(h, dict) and h.get("status") == "done" and h.get("file")]
    resumo = {}
    for pasta in alvo:
        pdir = kb_path_for(kb_dir, pasta)
        fdir = os.path.join(pdir, "fontes")
        e = _estado(pdir)
        novas = sem_texto = 0
        por_base = {}
        for h in history:
            f = _norm_pasta(h.get("folder") or "")
            if f == pasta or f.startswith(pasta + "/"):
                por_base[_base_de(h)] = h  # última ocorrência vence
        for base, h in por_base.items():
            md = _conteudo_fonte(data_dir, h)
            if md is None:
                sem_texto += 1
                continue
            nome = h.get("name") or base
            arquivo = f"{slug(nome)}__{base}.md"
            # nome mudou: remove a cópia antiga da mesma base
            if os.path.isdir(fdir):
                for velho in os.listdir(fdir):
                    if velho.endswith(f"__{base}.md") and velho != arquivo:
                        os.remove(os.path.join(fdir, velho))
            if _write_if_changed(os.path.join(fdir, arquivo), md):
                novas += 1
            e["fontes"][base] = {
                "arquivo": f"fontes/{arquivo}",
                "titulo": nome,
                "link": extrair_link(md),
                # `date` é o texto legível ("02 de Oct. de 2026, 09:56");
                # `completed_at` é timestamp, só serve para comparar.
                "data": h.get("date") or "",
                "completed_at": h.get("completed_at") or h.get("date") or "",
            }
        _salvar_estado(pdir, e)
        _escrever_pendentes(pdir, e)
        resumo[pasta] = {"fontes": len(e["fontes"]), "novas": novas,
                         "pendentes": len(_pendentes_de(e)),
                         "sem_texto": sem_texto}
    return resumo


def marcar_processado(kb_dir: str, pasta: str) -> int:
    pdir = kb_path_for(kb_dir, pasta)
    e = _estado(pdir)
    pend = _pendentes_de(e)
    for base, i in pend:
        e["processadas"][base] = i.get("completed_at")
    if pend:
        e["ultima_atualizacao"] = _now()
    _salvar_estado(pdir, e)
    _escrever_pendentes(pdir, e)
    return len(pend)


def status(data_dir: str, kb_dir: str) -> list:
    out = []
    for pasta in load_kb_folders(data_dir):
        try:
            pdir = kb_path_for(kb_dir, pasta)
        except ValueError:
            continue
        e = _estado(pdir)
        out.append({"folder": pasta, "ativo": True,
                    "fontes": len(e["fontes"]),
                    "pendentes": len(_pendentes_de(e)),
                    "ultima_atualizacao": e.get("ultima_atualizacao"),
                    "kb_path": pdir})
    return out


# ── CLI ────────────────────────────────────────────────────────
def main(argv=None) -> int:
    aqui = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(prog="kb.py", description=__doc__.split("\n")[0])
    ap.add_argument("--data-dir", default=os.path.join(aqui, ".whisper_data"))
    ap.add_argument("--kb-dir", default=os.environ.get("WHISPER_KB_DIR") or DEFAULT_KB_DIR)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("exportar"); p.add_argument("--pasta", action="append")
    sub.add_parser("status")
    sub.add_parser("pastas")
    for c in ("marcar", "ativar", "desativar"):
        sub.add_parser(c).add_argument("pasta")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "exportar":
            res = exportar(a.data_dir, a.kb_dir, a.pasta)
        elif a.cmd == "status":
            res = status(a.data_dir, a.kb_dir)
        elif a.cmd == "pastas":
            res = load_kb_folders(a.data_dir)
        elif a.cmd == "marcar":
            res = {"pasta": a.pasta, "marcadas": marcar_processado(a.kb_dir, a.pasta)}
        else:
            res = set_kb_folder(a.data_dir, a.pasta, a.cmd == "ativar")
    except ValueError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
