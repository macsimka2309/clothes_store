from dataclasses import dataclass
from smtplib import SMTPDataError, SMTPRecipientsRefused, SMTPSenderRefused
from typing import Protocol

from django.core.mail import EmailMessage
from django.core.mail.backends.base import BaseEmailBackend

from .models import CodeChannel


class TelegramSendMessage(Protocol):
    def __call__(self, *, chat_id: int, text: str) -> bool:
        """Return whether the bot service accepted the message."""
        ...


@dataclass(frozen=True)
class CodeDelivery:
    email_connection: BaseEmailBackend
    email_from: str
    telegram_send_message: TelegramSendMessage

    def send(self, *, channel, recipient, code):
        body = f"Ваш одноразовый код для магазина: {code}"
        if channel == CodeChannel.EMAIL:
            message = EmailMessage(
                subject="Одноразовый код магазина",
                body=body,
                from_email=self.email_from,
                to=[recipient],
                connection=self.email_connection,
            )
            try:
                return message.send() == 1
            except (SMTPRecipientsRefused, SMTPSenderRefused, SMTPDataError):
                return False
        if channel == CodeChannel.TELEGRAM:
            return self.telegram_send_message(chat_id=int(recipient), text=body)
        raise ValueError("Неизвестный канал доставки кода.")
