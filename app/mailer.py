"""Отправка писем: подтверждение адреса и сброс пароля."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

log = logging.getLogger("aieval.mail")


class Mailer:
    def __init__(self, cfg):
        self.cfg = cfg
        self.enabled = bool(cfg.smtp_host and cfg.smtp_from)
        self.outbox: list[dict] = []   # последние письма — для тестов и для режима без SMTP

    def send(self, to: str, subject: str, body: str) -> bool:
        self.outbox = (self.outbox + [{"to": to, "subject": subject, "body": body}])[-20:]
        if not self.enabled:
            # Без SMTP письмо не уходит. Адрес и ссылка в журнал не пишутся: это секрет пользователя.
            log.warning("mail not sent (SMTP is not configured): %s", subject)
            return False
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.cfg.smtp_from, to, subject
        msg.set_content(body)
        try:
            ctx = ssl.create_default_context()
            if self.cfg.smtp_tls == "ssl":
                server = smtplib.SMTP_SSL(self.cfg.smtp_host, self.cfg.smtp_port, timeout=20, context=ctx)
            else:
                server = smtplib.SMTP(self.cfg.smtp_host, self.cfg.smtp_port, timeout=20)
            with server:
                if self.cfg.smtp_tls == "starttls":
                    server.starttls(context=ctx)
                if self.cfg.smtp_user:
                    server.login(self.cfg.smtp_user, self.cfg.smtp_password)
                server.send_message(msg)
            return True
        except (OSError, smtplib.SMTPException):
            log.exception("mail delivery failed")
            return False
