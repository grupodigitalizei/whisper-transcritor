"""Configuração global de IA dos carrosséis (só admin): provedores, modelos, preços, chaves e prompts.

Arquivo: <base>/_config/ai.json (0600, escrita atômica). Histórico: <base>/_config/ai-history.jsonl
(cada save grava prompts/modelos/preços — NUNCA chaves). <base> = pasta dos carrosséis
(store.base_dir()), a menos que set_base_dir() diga outra coisa.

Chaves ficam cifradas (secretbox/Fernet) em `key_enc`. A API pública (public_view) só mostra
`key_set` e `key_last4`. Sem chave salva, vale a variável de ambiente do provedor (ENV_KEYS).
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
import time

from . import secretbox

CONFIG_DIR = "_config"
CONFIG_NAME = "ai.json"
HISTORY_NAME = "ai-history.jsonl"
BLOCKS = ("text", "image", "transcribe")
ALERT_PCTS = (50, 80, 90)
MAX_PROMPT = 20000
MAX_KEY = 500
MAX_PRICE = 100000.0

_base: str | None = None
_lock = threading.RLock()


class ConfigError(ValueError):
    """Valor inválido na configuração (mensagem em PT, pronta para a tela)."""


# ── Prompts padrão (handoff §7.4, literais) ────────────────────────────────
DEFAULT_SCRIPT_PROMPT = """Você é um roteirista de carrosséis para Instagram em {{idioma}}.
Transforme o conteúdo abaixo em um carrossel de {{qtd_slides}} slides, tom {{tom}}.

Regras:
- Slide 1 é a capa: gancho de até 48 caracteres que gera curiosidade.
- Um assunto por slide. Título até 60 caracteres, texto até 140.
- Marque 1 palavra de destaque por título.
- O último slide é um CTA claro (salvar, comentar ou compartilhar).
- Para cada slide, descreva uma imagem que ilustre a ideia.

Responda em JSON: [{tipo, titulo, destaque, texto, imagem}]

Conteúdo:
{{transcricao}}

Anotações do autor:
{{anotacoes}}"""

DEFAULT_CAPTION_PROMPT = """Você escreve legendas de Instagram em {{idioma}}, tom {{tom}}, para o carrossel "{{titulo}}" de {{autor}} ({{handle}}).

Formato pedido: {{formato_legenda}}
- Curta: 2 a 3 linhas, termina com uma pergunta.
- História: começa com uma situação pessoal, 4 a 6 parágrafos curtos, termina com CTA.
- Direta: lista os pontos principais em tópicos e termina com CTA.

Regras:
- Até 2.200 caracteres. Primeira linha com gancho (aparece antes do "mais").
- Não repita o texto dos slides palavra por palavra.
- Sugira até {{max_hashtags}} hashtags relevantes, sem acento, em minúsculas.

Responda em JSON: {legenda, hashtags: []}

Slides:
{{slides}}"""

DEFAULT_IMAGE_PROMPT = """Fotografia editorial, luz natural, sem texto na imagem.
Cena: {{descricao_imagem}}
Paleta próxima de {{cor_fundo}} e {{cor_destaque}}. Formato {{formato}}."""

DEFAULTS_PROMPTS = {"script_prompt": DEFAULT_SCRIPT_PROMPT, "caption_prompt": DEFAULT_CAPTION_PROMPT,
                    "image_prompt": DEFAULT_IMAGE_PROMPT}

# Variáveis por prompt (handoff §7.2)
VARIABLES = {
    "script": ["transcricao", "anotacoes", "tom", "idioma", "qtd_slides", "estilo"],
    "caption": ["transcricao", "tom", "idioma", "slides", "titulo", "formato_legenda", "autor",
                "handle", "max_hashtags"],
    "image": ["descricao_imagem", "cor_fundo", "cor_destaque", "formato"],
}
_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][\w]*)\s*\}\}")


def unknown_vars(prompt: str, campo: str) -> list[str]:
    """Variáveis {{x}} usadas no prompt que não existem para o campo (script|caption|image)."""
    conhecidas = set(VARIABLES.get(campo, ()))
    vistos: list[str] = []
    for m in _VAR_RE.finditer(prompt or ""):
        nome = m.group(1)
        if nome not in conhecidas and nome not in vistos:
            vistos.append(nome)
    return vistos


def fill(template: str, variaveis: dict) -> str:
    """Substitui {{nome}} pelo valor; variável desconhecida segue como texto."""
    def troca(m):
        nome = m.group(1)
        return str(variaveis[nome]) if nome in variaveis and variaveis[nome] is not None else m.group(0)
    return _VAR_RE.sub(troca, template or "")


# ── Catálogo de provedores (preços: handoff §7.5, em R$) ───────────────────
# IDs de modelo conferidos na documentação oficial — ver cabeçalho de carousel/providers/*.py.
CATALOG = {
    "text": [
        {"id": "anthropic", "label": "Anthropic (Claude)",
         "models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
         "default_model": "claude-opus-5-5", "default_price": 55.0},
        # provedor extra compatível com a API da Anthropic (docs.infinitemodel.app/modelos);
        # plano mensal, então o preço por uso começa em 0 (o admin ajusta se quiser estimar)
        {"id": "infinitemodel", "label": "Infinite Model (Claude, provedor extra)",
         "models": ["claude-opus-5[1m]", "claude-sonnet-5", "claude-fable-5-1[1m]"],
         "default_model": "claude-opus-5[1m]", "default_price": 0.0},
        {"id": "openai", "label": "OpenAI",
         "models": ["gpt-6-astra", "gpt-6.1-sol", "gpt-6-luna"],
         "default_model": "gpt-6-astra", "default_price": 45.0},
        {"id": "gemini", "label": "Google Gemini",
         "models": ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"],
         "default_model": "gemini-3.8-flash", "default_price": 20.0},
    ],
    "image": [
        {"id": "gamma", "label": "Gamma",
         "models": ["photo", "illustration", "abstract", "scene"],
         "default_model": "photo", "default_price": 0.20},
        {"id": "openai", "label": "OpenAI Images",
         "models": ["gpt-image-2.5-flare", "gpt-image-2.5-sunburst", "gpt-image-1"],
         "default_model": "gpt-image-2.5-flare", "default_price": 0.22},
        {"id": "replicate", "label": "Replicate (Flux)",
         "models": ["black-forest-labs/flux-schnell", "black-forest-labs/flux-1.1-pro",
                    "black-forest-labs/flux-2-pro"],
         "default_model": "black-forest-labs/flux-schnell", "default_price": 0.03},
        {"id": "ideogram", "label": "Ideogram",
         "models": ["ideogram-3"],
         "default_model": "ideogram-3", "default_price": 0.40},
    ],
    "transcribe": [
        {"id": "internal", "label": "Whisper interno",
         "models": ["turbo", "large-v3", "medium", "small", "base", "tiny"],
         "default_model": "turbo", "default_price": 0.0},
        {"id": "openai", "label": "OpenAI Whisper",
         "models": ["whisper-1", "gpt-transcribe", "gpt-4o-transcribe"],
         "default_model": "whisper-1", "default_price": 0.035},
        {"id": "deepgram", "label": "Deepgram",
         "models": ["nova-3", "nova-2"],
         "default_model": "nova-3", "default_price": 0.025},
        {"id": "assemblyai", "label": "AssemblyAI",
         "models": ["universal-3-5-pro", "universal-2"],
         "default_model": "universal-3-5-pro", "default_price": 0.02},
    ],
}

# Provedor simulado (testes/demonstração): aceito, mas fora do catálogo da tela.
FAKE = "fake"

ENV_KEYS = {
    "text": {"anthropic": "ANTHROPIC_API_KEY", "infinitemodel": "INFINITEMODEL_API_KEY",
             "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"},
    "image": {"gamma": "GAMMA_API_KEY", "openai": "OPENAI_API_KEY",
              "replicate": "REPLICATE_API_TOKEN", "ideogram": "IDEOGRAM_API_KEY"},
    "transcribe": {"openai": "OPENAI_API_KEY", "deepgram": "DEEPGRAM_API_KEY",
                   "assemblyai": "ASSEMBLYAI_API_KEY"},
}


def provider_info(bloco: str, provider: str) -> dict | None:
    return next((p for p in CATALOG.get(bloco, []) if p["id"] == provider), None)


def provider_label(bloco: str, provider: str) -> str:
    if provider == FAKE:
        return "Simulado"
    info = provider_info(bloco, provider)
    return info["label"] if info else (provider or "")


def default_price(bloco: str, provider: str) -> float:
    info = provider_info(bloco, provider)
    return float(info["default_price"]) if info else 0.0


# ── Caminhos e I/O ─────────────────────────────────────────────────────────
def set_base_dir(path) -> None:
    global _base
    _base = os.path.abspath(str(path)) if path else None


def base_dir() -> str:
    if _base:
        return _base
    from . import store
    return store.base_dir()


def _dir() -> str:
    d = os.path.join(base_dir(), CONFIG_DIR)
    os.makedirs(d, exist_ok=True)
    return d


def config_path() -> str:
    return os.path.join(_dir(), CONFIG_NAME)


def history_path() -> str:
    return os.path.join(_dir(), HISTORY_NAME)


def _atomic_write(path: str, data: dict) -> None:
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".ai-", suffix=".tmp", dir=d)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _env(nome: str) -> str:
    return (os.environ.get(nome) or "").strip()


def defaults() -> dict:
    """Configuração inicial (seed)."""
    return {
        "text": {"provider": "anthropic", "model": _env("CARROSSEL_MODEL") or "claude-opus-5-5",
                 "price": default_price("text", "anthropic"), "key_enc": "",
                 "script_prompt": DEFAULT_SCRIPT_PROMPT, "caption_prompt": DEFAULT_CAPTION_PROMPT},
        "image": {"provider": "gamma", "model": "photo", "price": default_price("image", "gamma"),
                  "key_enc": "", "prompt": DEFAULT_IMAGE_PROMPT},
        "transcribe": {"provider": "internal", "model": "turbo", "price": 0.0, "key_enc": "", "url": ""},
        "budget": {"monthly_limit": 300.0, "alert_at_pct": 80, "alert_email": "", "alerts_sent": {}},
        "updated_by": None, "updated_at": None,
    }


def _merge(base: dict, salvo: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (salvo or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def get() -> dict:
    """Configuração interna completa (com key_enc). Nunca devolver isto numa rota."""
    with _lock:
        try:
            with open(config_path(), encoding="utf-8") as fh:
                salvo = json.load(fh)
        except (OSError, ValueError):
            salvo = {}
        return _merge(defaults(), salvo if isinstance(salvo, dict) else {})


def _write(cfg: dict) -> None:
    _atomic_write(config_path(), cfg)


# ── Chaves ─────────────────────────────────────────────────────────────────
def _saved_key(bloco_cfg: dict) -> str | None:
    enc = (bloco_cfg or {}).get("key_enc") or ""
    return secretbox.decrypt(enc) if enc else None


# ── Chave emprestada de outro módulo ("usar a mesma do módulo X") ──────────
# O app registra as origens (ex.: Roteiros) com register_key_source; o pacote não importa
# os outros módulos. Cada origem devolve a chave PRÓPRIA dela para um provedor (nunca a
# emprestada), então dois módulos apontando um para o outro não entram em ciclo.
_KEY_SOURCES: dict = {}


def register_key_source(nome: str, label: str, get_key) -> None:
    _KEY_SOURCES[nome] = {"label": label, "get": get_key}


def key_sources(bloco: str, provider: str | None) -> list:
    """Origens disponíveis para o bloco/provedor, com 'tem chave' (sem a chave)."""
    out = []
    for nome, src in _KEY_SOURCES.items():
        try:
            tem = bool(provider and src["get"](provider))
        except Exception:  # noqa: BLE001 — origem com problema não derruba a tela
            tem = False
        out.append({"id": nome, "label": src["label"], "available": tem})
    return out


def _linked_key(cfg: dict, prov: str | None) -> str | None:
    src = _KEY_SOURCES.get(cfg.get("key_source") or "")
    if not src or not prov:
        return None
    try:
        return src["get"](prov) or None
    except Exception:  # noqa: BLE001
        return None


def key_for(bloco: str, provider: str | None = None) -> str | None:
    """Chave do bloco: a emprestada de outro módulo (se marcada), a salva (se for do provedor
    configurado) ou a do ambiente."""
    cfg = get().get(bloco) or {}
    prov = provider or cfg.get("provider")
    if prov == cfg.get("provider"):
        if cfg.get("key_source"):
            k = _linked_key(cfg, prov)
            if k:
                return k
        k = _saved_key(cfg)
        if k:
            return k
    env = ENV_KEYS.get(bloco, {}).get(prov)
    return _env(env) or None if env else None


def own_key(bloco: str, provider: str) -> str | None:
    """Só a chave salva no próprio bloco, se for do provedor pedido (sem emprestar nem ambiente).
    É o que os outros módulos usam quando marcam "usar a mesma do módulo IA de texto"."""
    b = get().get(bloco) or {}
    return _saved_key(b) if b.get("provider") == provider else None


def env_key_name(bloco: str, provider: str) -> str | None:
    return ENV_KEYS.get(bloco, {}).get(provider)


def key_last4(bloco: str) -> tuple[bool, str]:
    k = key_for(bloco)
    return (bool(k), secretbox.last4(k) if k else "")


# ── Status ─────────────────────────────────────────────────────────────────
def _fake_env(bloco: str) -> bool:
    if bloco == "text":
        return _env("CARROSSEL_LLM").lower() == FAKE
    if bloco == "image":
        return _env("CARROSSEL_IMAGEM_PROVIDER").lower() == FAKE
    return False


def block_ok(bloco: str, cfg: dict | None = None) -> bool:
    """True se o bloco tem o que precisa para funcionar (chave, servidor ou modo simulado)."""
    cfg = cfg or get()
    b = cfg.get(bloco) or {}
    prov = b.get("provider")
    if _fake_env(bloco) or prov == FAKE:
        return True
    if bloco == "transcribe" and prov == "internal":
        if (b.get("url") or "").strip():
            return True
        from . import deps
        return deps().get("transcribe") is not None
    return bool(key_for(bloco))


# ── Visão pública (GET /api/admin/ia) ──────────────────────────────────────
def _public_block(bloco: str, b: dict) -> dict:
    tem, l4 = key_last4(bloco)
    out = {"provider": b.get("provider"), "model": b.get("model"), "price": float(b.get("price") or 0),
           "key_set": tem, "key_last4": l4}
    if bloco == "text":
        # só o bloco Texto tem outro módulo que fala os mesmos provedores (Roteiros)
        out.update(key_source=b.get("key_source") or "", key_sources=key_sources(bloco, b.get("provider")))
        out.update(script_prompt=b.get("script_prompt"), caption_prompt=b.get("caption_prompt"))
    elif bloco == "image":
        out["prompt"] = b.get("prompt")
    else:
        out["url"] = b.get("url") or ""
    return out


def public_view() -> dict:
    cfg = get()
    from . import mailer, usage  # import tardio (usage importa aiconfig)
    budget = cfg.get("budget") or {}
    return {
        **{bl: _public_block(bl, cfg.get(bl) or {}) for bl in BLOCKS},
        "budget": {"monthly_limit": float(budget.get("monthly_limit") or 0),
                   "alert_at_pct": int(budget.get("alert_at_pct") or 80),
                   "alert_email": budget.get("alert_email") or ""},
        "catalog": copy.deepcopy(CATALOG),
        "defaults": dict(DEFAULTS_PROMPTS),
        "variables": copy.deepcopy(VARIABLES),
        "status": {bl: ("ok" if block_ok(bl, cfg) else "missing") for bl in BLOCKS},
        "smtp_configured": mailer.configured(),
        "alert": usage.alert(),
        "updated_at": cfg.get("updated_at"),
        "updated_by": cfg.get("updated_by"),
    }


# ── Validação e gravação (PUT /api/admin/ia) ───────────────────────────────
_MODEL_RE = re.compile(r"^[\w.:/@+\[\]-]{1,120}$")    # [1m] = contexto de 1 milhão (Infinite Model)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL_RE = re.compile(r"^https?://[^\s]+$")


def _num(v, nome: str, minimo: float = 0.0, maximo: float = MAX_PRICE) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ConfigError(f"{nome} precisa ser um número.") from None
    if n != n or n < minimo or n > maximo:
        raise ConfigError(f"{nome} fora do intervalo permitido.")
    return round(n, 6)


def _prompt(v, nome: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ConfigError(f"O prompt de {nome} não pode ficar vazio.")
    if len(v) > MAX_PROMPT:
        raise ConfigError(f"O prompt de {nome} passa de {MAX_PROMPT} caracteres.")
    return v


def _apply_key(atual: dict, novo: dict) -> None:
    if "key" not in novo or novo["key"] is None:
        return                       # ausente/None: mantém
    k = novo["key"]
    if not isinstance(k, str):
        raise ConfigError("Chave inválida.")
    k = k.strip()
    if len(k) > MAX_KEY:
        raise ConfigError("Chave longa demais.")
    atual["key_enc"] = secretbox.encrypt(k) if k else ""


_LABELS = {"text": "IA de texto", "image": "IA de imagens", "transcribe": "transcrição"}


def _apply_block(bloco: str, atual: dict, novo: dict) -> None:
    if not isinstance(novo, dict):
        raise ConfigError(f"Bloco {_LABELS[bloco]} inválido.")
    nome = _LABELS[bloco]
    prov_antigo = atual.get("provider")
    if "provider" in novo and novo["provider"] is not None:
        prov = novo["provider"]
        if prov != FAKE and provider_info(bloco, prov) is None:
            raise ConfigError(f"Provedor de {nome} desconhecido: {prov}.")
        atual["provider"] = prov
    prov = atual.get("provider")
    trocou = prov != prov_antigo
    if trocou:
        info = provider_info(bloco, prov) or {}
        atual["model"] = info.get("default_model", FAKE)
        atual["price"] = default_price(bloco, prov)
        if "key" not in novo or novo["key"] is None:
            atual["key_enc"] = ""   # a chave salva era de outro provedor: passa a valer a do ambiente
    if novo.get("model") is not None:
        m = str(novo["model"]).strip()
        if not _MODEL_RE.match(m):
            raise ConfigError(f"Modelo de {nome} inválido.")
        atual["model"] = m
    if novo.get("price") is not None:
        atual["price"] = _num(novo["price"], f"O preço de {nome}")
    _apply_key(atual, novo)
    if bloco == "text" and novo.get("key_source") is not None:
        ks = str(novo["key_source"]).strip()
        if ks and ks not in _KEY_SOURCES:
            raise ConfigError(f"Origem de chave desconhecida para {nome}.")
        atual["key_source"] = ks
    if bloco == "text":
        for campo, rot in (("script_prompt", "roteiro"), ("caption_prompt", "legenda")):
            if novo.get(campo) is not None:
                atual[campo] = _prompt(novo[campo], rot)
    elif bloco == "image":
        if novo.get("prompt") is not None:
            atual["prompt"] = _prompt(novo["prompt"], "imagem")
    else:
        if novo.get("url") is not None:
            url = str(novo["url"]).strip()
            if url and (not _URL_RE.match(url) or len(url) > 500):
                raise ConfigError("URL do servidor de transcrição inválida (use http:// ou https://).")
            atual["url"] = url
        if prov == "internal":
            atual["price"] = 0.0     # Whisper interno: sem custo, preço travado


def _apply_budget(atual: dict, novo: dict) -> None:
    if not isinstance(novo, dict):
        raise ConfigError("Limite de gastos inválido.")
    if novo.get("monthly_limit") is not None:
        atual["monthly_limit"] = _num(novo["monthly_limit"], "O limite mensal", 0, 10_000_000)
    if novo.get("alert_at_pct") is not None:
        try:
            pct = int(novo["alert_at_pct"])
        except (TypeError, ValueError):
            pct = -1
        if pct not in ALERT_PCTS:
            raise ConfigError("O aviso precisa ser em 50, 80 ou 90 %.")
        atual["alert_at_pct"] = pct
    if novo.get("alert_email") is not None:
        email = str(novo["alert_email"]).strip()
        if email and (not _EMAIL_RE.match(email) or len(email) > 254):
            raise ConfigError("E-mail do aviso inválido.")
        atual["alert_email"] = email


def _history_entry(cfg: dict) -> dict:
    """Registro do histórico: tudo menos chaves."""
    out = {"at": cfg.get("updated_at"), "by": cfg.get("updated_by")}
    for bl in BLOCKS:
        out[bl] = {k: v for k, v in (cfg.get(bl) or {}).items() if k != "key_enc"}
    out["budget"] = {k: v for k, v in (cfg.get("budget") or {}).items() if k != "alerts_sent"}
    return out


def save(payload: dict, by: str = "admin") -> dict:
    """Valida e grava. Devolve public_view(). ConfigError se algo for inválido (nada é gravado)."""
    if not isinstance(payload, dict):
        raise ConfigError("Configuração inválida.")
    with _lock:
        cfg = get()
        for bl in BLOCKS:
            if payload.get(bl) is not None:
                _apply_block(bl, cfg[bl], payload[bl])
        if payload.get("budget") is not None:
            _apply_budget(cfg["budget"], payload["budget"])
        cfg["updated_by"] = by
        cfg["updated_at"] = time.time()
        _write(cfg)
        with open(history_path(), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(_history_entry(cfg), ensure_ascii=False) + "\n")
        try:
            os.chmod(history_path(), 0o600)
        except OSError:
            pass
    return public_view()


def mark_alert_sent(month: str, pct: int) -> bool:
    """Marca o limiar como avisado no mês. True se é a primeira vez (quem chamou envia o e-mail)."""
    with _lock:
        cfg = get()
        sent = cfg["budget"].setdefault("alerts_sent", {})
        lista = sent.setdefault(month, [])
        if pct in lista:
            return False
        lista.append(pct)
        # guarda só os últimos 12 meses
        for m in sorted(sent)[:-12]:
            sent.pop(m, None)
        _write(cfg)
        return True


def alerts_sent(month: str) -> list:
    return list(((get().get("budget") or {}).get("alerts_sent") or {}).get(month) or [])
