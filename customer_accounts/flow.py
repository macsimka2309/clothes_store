from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.module_loading import import_string

from .delivery import CodeDelivery
from .models import CartAddition, CodeSendCooldown
from .verification import CodePolicy, issue_code, normalize_recipient, recipient_digest


FLOW_LIFETIME = timedelta(minutes=30)
BROWSER_KEY = "cart_addition_browser"


@dataclass(frozen=True)
class CartLoginConfig:
    delivery: CodeDelivery
    policy: CodePolicy
    resend_delay: timedelta
    telegram_bot: str = ""
    telegram_webhook_secret: str = ""

    def __post_init__(self):
        if self.resend_delay <= timedelta(0):
            raise ValueError("Укажите задержку перед следующим запросом кода.")

    @property
    def telegram_enabled(self):
        return bool(self.telegram_bot and self.telegram_webhook_secret)


def login_config():
    factory = settings.CUSTOMER_LOGIN_FACTORY
    return import_string(factory)() if factory else None


def browser_id(request, *, create=False):
    value = request.session.get(BROWSER_KEY)
    if value is None and create:
        value = str(uuid4())
        request.session[BROWSER_KEY] = value
    return UUID(value) if value else None


def send_cart_code(addition_id, *, channel, recipient, config):
    recipient = normalize_recipient(channel, recipient)
    with transaction.atomic(durable=True):
        addition = CartAddition.objects.select_for_update().get(pk=addition_id)
        now = timezone.now()
        if addition.result or addition.expires_at <= now:
            raise ValidationError("Запрос завершён. Начните заново со страницы товара.")
        if addition.channel:
            if (addition.channel, addition.recipient) != (channel, recipient):
                raise ValidationError("Для этого запроса уже выбран канал. Начните заново со страницы товара.")
        else:
            limit_code_send(addition.browser_id, channel, recipient, now, config.resend_delay)
            addition.channel = channel
            addition.recipient = recipient
            addition.save(update_fields=["channel", "recipient"])

    return issue_code(
        request_id=addition.pk, intent_id=addition.pk, channel=channel, recipient=recipient,
        policy=config.policy, delivery=config.delivery,
    )


def limit_code_send(browser, channel, recipient, now, delay):
    keys = [
        recipient_digest(channel, recipient),
        salted_hmac("customer_accounts.browser", str(browser), algorithm="sha256").hexdigest(),
    ]
    for key in sorted(keys):
        cooldown, _ = CodeSendCooldown.objects.select_for_update().get_or_create(
            key=key, defaults={"next_send_at": now},
        )
        if cooldown.next_send_at > now:
            raise ValidationError("Подождите немного, прежде чем запросить ещё один код.")
        cooldown.next_send_at = now + delay
        cooldown.save(update_fields=["next_send_at"])
