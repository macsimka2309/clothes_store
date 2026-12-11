from django.conf import settings
from django.db import models


class CodeChannel(models.TextChoices):
    EMAIL = "email", "Email"
    TELEGRAM = "telegram", "Telegram"


class DeliveryStatus(models.TextChoices):
    PENDING = "pending", "Ожидает результата"
    ACCEPTED = "accepted", "Принято сервисом"
    REJECTED = "rejected", "Отклонено сервисом"
    UNKNOWN = "unknown", "Результат неизвестен"


class VerificationCode(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    intent_id = models.UUIDField()
    channel = models.CharField(max_length=8, choices=CodeChannel.choices)
    recipient_digest = models.CharField(max_length=64, editable=False)
    code_digest = models.CharField(max_length=64, editable=False)
    delivery_status = models.CharField(
        max_length=8, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING,
    )
    expires_at = models.DateTimeField()
    attempts_left = models.PositiveIntegerField()
    verified_at = models.DateTimeField(null=True, editable=False)


class CustomerIdentity(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="customer_identities")
    channel = models.CharField(max_length=8, choices=CodeChannel.choices)
    recipient = models.CharField(max_length=254)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["channel", "recipient"], name="customer_unique_recipient"),
            models.UniqueConstraint(fields=["user", "channel"], name="customer_unique_user_channel"),
        ]


class CartLine(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cart_lines")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "variant"], name="customer_one_line_per_variant"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="customer_positive_cart_quantity"),
        ]


class AdditionResult(models.TextChoices):
    ADDED = "added", "Добавлено"
    SOLD_OUT = "sold_out", "Вариант закончился"
    UNAVAILABLE = "unavailable", "Товар недоступен"
    LIMIT = "limit", "Весь доступный остаток уже в корзине"


class CartAddition(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    browser_id = models.UUIDField(editable=False)
    variant = models.ForeignKey("catalog.Variant", on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE)
    channel = models.CharField(max_length=8, choices=CodeChannel.choices, blank=True)
    recipient = models.CharField(max_length=254, blank=True)
    expires_at = models.DateTimeField()
    result = models.CharField(max_length=11, choices=AdditionResult.choices, blank=True)


class CodeSendCooldown(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    next_send_at = models.DateTimeField()


class AccountLink(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    browser_id = models.UUIDField(editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="account_links")
    source = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="merged_into_links",
    )
    primary_channel = models.CharField(max_length=8, choices=CodeChannel.choices)
    primary_recipient = models.CharField(max_length=254)
    secondary_recipient = models.CharField(max_length=254, blank=True)
    expires_at = models.DateTimeField()
    email_requested = models.BooleanField(default=False)
    telegram_requested = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True)

    @property
    def secondary_channel(self):
        return CodeChannel.TELEGRAM if self.primary_channel == CodeChannel.EMAIL else CodeChannel.EMAIL

    def recipient_for(self, channel):
        return self.primary_recipient if channel == self.primary_channel else self.secondary_recipient
