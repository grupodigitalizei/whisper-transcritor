"""Envio de e-mail (aviso do limite de gastos) por SMTP configurado no .env.

Variáveis: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_TLS=starttls|ssl|none.
Sem SMTP_HOST, configured() é False e o aviso fica só na tela do admin.
A senha nunca é logada nem devolvida em mensagens.
"""
from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage

TIMEOUT = 20


class MailError(Exception):
    """Falha ao enviar (mensagem em PT, sem senha)."""


def _env(nome: str, padrao: str = "") -> str:
    return (os.environ.get(nome) or "").strip() or padrao


def _settings() -> dict:
    tls = _env("SMTP_TLS", "starttls").lower()
    if tls not in ("starttls", "ssl", "none"):
        tls = "starttls"
    porta_padrao = {"ssl": 465, "starttls": 587, "none": 25}[tls]
    try:
        porta = int(_env("SMTP_PORT", str(porta_padrao)))
    except ValueError:
        porta = porta_padrao
    user = _env("SMTP_USER")
    return {"host": _env("SMTP_HOST"), "port": porta, "user": user,
            "password": os.environ.get("SMTP_PASSWORD") or "",
            "from": _env("SMTP_FROM") or user, "tls": tls}


def configured() -> bool:
    s = _settings()
    return bool(s["host"] and s["from"])


def send(to: str, subject: str, body: str) -> None:
    """Envia um e-mail de texto. Levanta MailError em qualquer falha."""
    s = _settings()
    if not configured():
        raise MailError("O envio de e-mail não está configurado (SMTP_HOST/SMTP_FROM).")
    if not (to or "").strip():
        raise MailError("Sem destinatário para o e-mail.")
    msg = EmailMessage()
    msg["From"] = s["from"]
    msg["To"] = to.strip()
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        if s["tls"] == "ssl":
            smtp = smtplib.SMTP_SSL(s["host"], s["port"], timeout=TIMEOUT,
                                    context=ssl.create_default_context())
        else:
            smtp = smtplib.SMTP(s["host"], s["port"], timeout=TIMEOUT)
        with smtp:
            if s["tls"] == "starttls":
                smtp.starttls(context=ssl.create_default_context())
            if s["user"]:
                smtp.login(s["user"], s["password"])
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"Não consegui enviar o e-mail ({type(e).__name__}).") from None
