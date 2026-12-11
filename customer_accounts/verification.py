import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .delivery import CodeDelivery
from .models import CodeChannel, DeliveryStatus, VerificationCode


@dataclass(frozen=True)
class CodePolicy:
    lifetime: timedelta
    max_attempts: int

    def __post_init__(self):
        if self.lifetime <= timedelta(0) or not 1 <= self.max_attempts <= 2_147_483_647:
            raise ValueError("Укажите положительный срок кода и допустимое число попыток.")


def normalize_recipient(channel: CodeChannel, recipient: str) -> str:
    value = recipient.strip()
    if channel == CodeChannel.EMAIL:
        validate_email(value)
        local, domain = value.rsplit("@", 1)
        return f"{local}@{domain.lower()}"
    if channel == CodeChannel.TELEGRAM and re.fullmatch(r"[1-9][0-9]{0,15}", value):
        if int(value) < 2**52:
            return value
    raise ValidationError("Укажите корректный адрес выбранного канала.")


def recipient_digest(channel: CodeChannel, recipient: str) -> str:
    return salted_hmac("customer_accounts.recipient", f"{channel}:{recipient}", algorithm="sha256").hexdigest()


def code_digest(request_id: UUID, code: str) -> str:
    return salted_hmac("customer_accounts.code", f"{request_id}:{code}", algorithm="sha256").hexdigest()


def issue_code(
    *, request_id: UUID, intent_id: UUID, channel: CodeChannel, recipient: str,
    policy: CodePolicy, delivery: CodeDelivery,
) -> VerificationCode:
    recipient = normalize_recipient(channel, recipient)
    target_digest = recipient_digest(channel, recipient)
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic(durable=True):
        challenge, created = VerificationCode.objects.get_or_create(
            id=request_id,
            defaults={
                "intent_id": intent_id,
                "channel": channel,
                "recipient_digest": target_digest,
                "code_digest": code_digest(request_id, code),
                "expires_at": timezone.now() + policy.lifetime,
                "attempts_left": policy.max_attempts,
            },
        )
        if not created:
            if (challenge.intent_id, challenge.channel, challenge.recipient_digest) != (
                intent_id, channel, target_digest,
            ):
                raise ValidationError("Идентификатор уже использован для другого запроса.")
            return challenge

    try:
        accepted = delivery.send(channel=channel, recipient=recipient, code=code)
    except OSError:
        # A transport failure can occur after the provider accepted the message.
        challenge.delivery_status = DeliveryStatus.UNKNOWN
    else:
        challenge.delivery_status = DeliveryStatus.ACCEPTED if accepted else DeliveryStatus.REJECTED
    challenge.save(update_fields=["delivery_status"])
    return challenge


@transaction.atomic
def verify_code(*, request_id: UUID, intent_id: UUID, channel: CodeChannel, recipient: str, code: str) -> bool:
    recipient = normalize_recipient(channel, recipient)
    challenge = VerificationCode.objects.select_for_update().filter(
        id=request_id, intent_id=intent_id, channel=channel,
        recipient_digest=recipient_digest(channel, recipient),
    ).first()
    now = timezone.now()
    if (
        challenge is None or challenge.verified_at is not None
        or challenge.expires_at <= now or challenge.attempts_left == 0
        or challenge.delivery_status not in {DeliveryStatus.ACCEPTED, DeliveryStatus.UNKNOWN}
    ):
        return False

    if not re.fullmatch(r"[0-9]{6}", code) or not constant_time_compare(
        challenge.code_digest, code_digest(request_id, code),
    ):
        challenge.attempts_left -= 1
        challenge.save(update_fields=["attempts_left"])
        return False

    challenge.verified_at = now
    challenge.code_digest = ""
    challenge.save(update_fields=["verified_at", "code_digest"])
    return True
