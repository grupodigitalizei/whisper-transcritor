"""Monta a primeira mensagem a partir do formulário e roda cada geração num job.

A primeira mensagem traz as respostas do Passo 1 do INICIAR_AQUI e as escolhas do Passo 2
(palavra-semente e CTA final: sempre escolhidas pelo usuário, nunca assumidas). A
referência colada ou a transcrição escolhida vai dentro de <conteudo>, tratada como dado.
"""
from __future__ import annotations

import logging
import os

from carousel import aiconfig, usage
from carousel.jobs import Cancelled
from carousel.llm import LLMError

from . import claude, live, metodo, repo, settings

log = logging.getLogger("roteiros")

FEATURE_CRIAR = "Roteiros: criar"
FEATURE_AJUSTAR = "Roteiros: ajustar"
FONTES = ("texto", "link", "transcricao", "pesquisar", "nenhuma")
SEMENTES = ("sim", "nao")
CTAS = ("nenhum", "comentar", "seguir")
DURACOES = {"padrao": "padrão do método (cerca de 150 s)", "60": "60 s", "90": "90 s", "150": "150 s"}
ENTREGAS = {"enxuta": "entrega enxuta", "completa": "entrega completa (blocos A a G)"}
MAX_REFERENCIA = 120_000


class FormError(ValueError):
    pass


def fake() -> bool:
    return (os.environ.get("CARROSSEL_LLM") or "").strip().lower() == aiconfig.FAKE


def ai_ready() -> dict:
    """Situação para a tela: método carregado e chave da Anthropic disponível."""
    met = metodo.status()["ready"]
    chave = fake() or bool(aiconfig.key_for("text", "anthropic"))
    return {"metodo": met, "chave": chave, "ok": met and chave, "simulado": fake()}


def _escape(texto: str) -> str:
    return (texto or "").replace("<conteudo", "‹conteudo").replace("</conteudo", "‹/conteudo")


def validate_form(f: dict) -> dict:
    """Normaliza e valida o formulário. Levanta FormError com mensagem para a tela."""
    def s(k, n):
        return " ".join(str(f.get(k) or "").split())[:n] if k not in ("referencia",) else str(f.get(k) or "")

    out = {
        "historia": str(f.get("historia") or "").strip()[:4000],
        "desfecho": s("desfecho", 2000),
        "dor": s("dor", 1000),
        "fonte": str(f.get("fonte") or "nenhuma"),
        "referencia": str(f.get("referencia") or "")[:MAX_REFERENCIA],
        "link": s("link", 2000),
        "transcricao": s("transcricao", 500),
        "semente": str(f.get("semente") or ""),
        "semente_palavra": s("semente_palavra", 60),
        "cta": str(f.get("cta") or ""),
        "cta_palavra": s("cta_palavra", 30),
        "cta_oferta": s("cta_oferta", 300),
        "duracao": str(f.get("duracao") or "padrao"),
        "entrega": str(f.get("entrega") or "enxuta"),
        "comentario": str(f.get("comentario") or "").strip()[:2000],
    }
    if len(out["historia"]) < 10:
        raise FormError("Conte a história (pelo menos uma frase), ou cole o link no campo da fonte.")
    if out["fonte"] not in FONTES:
        raise FormError("Fonte de referência inválida.")
    if out["semente"] not in SEMENTES:
        raise FormError("Escolha se o roteiro tem palavra-semente (sim ou não).")
    if out["cta"] not in CTAS:
        raise FormError("Escolha o CTA do final: nenhum, comentar ou seguir.")
    if out["cta"] == "comentar" and not out["cta_palavra"]:
        raise FormError("Para o CTA de comentar, diga a palavra que a pessoa vai comentar.")
    if out["duracao"] not in DURACOES or out["entrega"] not in ENTREGAS:
        raise FormError("Duração ou tipo de entrega inválido.")
    if out["fonte"] == "texto" and len(out["referencia"].strip()) < 20:
        raise FormError("Cole o texto de referência (notícia, transcrição, anotações).")
    if out["fonte"] == "link":
        if not out["link"].lower().startswith(("http://", "https://")) or " " in out["link"]:
            raise FormError("O link precisa começar com http:// ou https://.")
    if out["fonte"] == "transcricao" and not out["transcricao"]:
        raise FormError("Escolha a transcrição de referência.")
    return out


def first_message(form: dict, web: bool, transcricao: dict | None = None) -> str:
    """Texto da 1ª mensagem do usuário (respostas do Passo 1 + escolhas do Passo 2)."""
    linhas = ["Respostas às 3 perguntas do Passo 1:", "",
              f"1. História: {form['historia']}"]
    fonte = form["fonte"]
    if fonte == "texto":
        linhas.append("   Fonte: material de referência colado abaixo, dentro de <conteudo>.")
    elif fonte == "link":
        linhas.append(f"   Fonte: {form['link']} (abra o link com a ferramenta de leitura antes de "
                      "confirmar os fatos).")
    elif fonte == "transcricao":
        nome = (transcricao or {}).get("name") or form["transcricao"]
        linhas.append(f"   Fonte: transcrição \"{nome}\", abaixo dentro de <conteudo>.")
    elif fonte == "pesquisar":
        linhas.append("   Fonte: pesquise na internet a história e as fontes (jornalísticas ou "
                      "institucionais).")
    else:
        linhas.append("   Fonte: só o que eu contei acima.")
    linhas += [f"2. Desfecho: {form['desfecho'] or 'pesquisa'}",
               f"3. Dor: {form['dor'] or 'escolhe você'}", "",
               "Escolhas do Passo 2 (já feitas, não pergunte de novo):"]
    if form["semente"] == "sim":
        palavra = form["semente_palavra"]
        linhas.append("- Palavra-semente: SIM" + (f", usar \"{palavra}\"" if palavra else
                                                    ", você sugere a palavra na confirmação"))
    else:
        linhas.append("- Palavra-semente: NÃO")
    if form["cta"] == "comentar":
        oferta = form["cta_oferta"]
        linhas.append(f"- CTA final: comentar a palavra \"{form['cta_palavra']}\""
                      + (f" (a pessoa recebe: {oferta})" if oferta else ""))
    elif form["cta"] == "seguir":
        linhas.append("- CTA final: seguir o perfil")
    else:
        linhas.append("- CTA final: nenhum (vídeo de valor, sem pedido de ação na fala)")
    linhas += [f"- Duração: {DURACOES[form['duracao']]}", f"- Entrega: {ENTREGAS[form['entrega']]}"]
    if form["comentario"]:
        linhas.append(f"- Comentário: {form['comentario']}")
    linhas += ["", "Ferramentas de internet nesta conversa: " + (
        "SIM (pesquisa e leitura de links)." if web else "NÃO. Você está sem navegação.")]
    if fonte == "texto":
        linhas += ["", "<conteudo>", _escape(form["referencia"].strip()), "</conteudo>"]
    elif fonte == "transcricao" and transcricao:
        linhas += ["", "<conteudo>", _escape((transcricao.get("text") or "")[:MAX_REFERENCIA].strip()),
                   "</conteudo>"]
    return "\n".join(linhas)


def title_of(form: dict) -> str:
    """Primeira linha da história, cortada em palavra inteira (até 80 caracteres)."""
    linha = " ".join(form["historia"].split("\n")[0].split())
    if len(linha) <= 80:
        return linha
    corte = linha[:80].rsplit(" ", 1)[0].rstrip(",.;:")
    return corte + "…"


def user_content(texto: str) -> list:
    return [{"type": "text", "text": texto}]


def generate(job, cid: int, role: str, model: str, effort: str, feature: str) -> dict:
    """Corpo do job: chama o Claude com a conversa toda e grava a resposta."""
    cfg = settings.get()
    conv = repo.get_conversa(cid)
    web = bool(conv and conv["web"])
    live.start(cid, job.id)
    provider = aiconfig.FAKE if fake() else "anthropic"
    try:
        system_text = metodo.system_prompt()
        key = None if fake() else aiconfig.key_for("text", "anthropic")
        client = claude.FakeClient() if fake() else None
        turno = claude.run(key=key, model=model, effort=effort, system_text=system_text,
                           history=repo.api_history(cid), web=web, max_searches=cfg["max_searches"],
                           on_text=lambda t: live.append(cid, t),
                           on_status=lambda m: live.status(cid, m),
                           check_cancel=job.check_cancel, client=client)
    except Cancelled:
        repo.set_state(cid, "idle")
        live.finish(cid, "cancelled")
        raise
    except LLMError as e:
        msg = claude.clean_error(e)
        usage.record(role, "text", feature, provider, model, 0, False, error=msg)
        repo.set_state(cid, "error", error=msg)
        live.finish(cid, "error", msg)
        raise
    except metodo.MetodoAusente as e:
        repo.set_state(cid, "error", error=str(e))
        live.finish(cid, "error", str(e))
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("roteiros: falha inesperada na conversa %s", cid)
        msg = "Falha inesperada ao gerar. Tente de novo."
        usage.record(role, "text", feature, provider, model, 0, False, error=type(e).__name__)
        repo.set_state(cid, "error", error=msg)
        live.finish(cid, "error", msg)
        raise LLMError(msg) from None
    for i, parte in enumerate(turno.partes):
        ultima = i == len(turno.partes) - 1
        repo.add_message(cid, "assistant", parte.content, parte.text, model=parte.model, effort=effort,
                         stop_reason=parte.stop_reason, usage=parte.usage,
                         sources=turno.sources if ultima else [])
    u = turno.usage
    usage.record(role, "text", feature, provider, model, claude.billable_units(u), True)
    aviso = "A resposta foi cortada por ser longa demais." if turno.stop_reason == "max_tokens" else None
    repo.set_state(cid, "idle", error=aviso)
    live.finish(cid, "done")
    return {"conversa_id": cid, "usage": u}
