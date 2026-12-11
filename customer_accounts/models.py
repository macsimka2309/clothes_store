from decimal import Decimal
from uuid import uuid4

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


class StockAlertQuerySet(models.QuerySet):
    def active(self):
        return self.exclude(delivery_status=DeliveryStatus.ACCEPTED)

    def with_buyer(self):
        identities = CustomerIdentity.objects.filter(
            channel=models.OuterRef("channel"), recipient=models.OuterRef("recipient"),
            user__is_active=True,
        )
        return self.annotate(buyer_id=models.Subquery(identities.values("user_id")[:1]))

    def buyer_count(self):
        totals = self.active().with_buyer().aggregate(
            accounts=models.Count("buyer_id", distinct=True),
            guests=models.Count("pk", filter=models.Q(buyer_id__isnull=True)),
        )
        return totals["accounts"] + totals["guests"]


class StockAlert(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    variant = models.ForeignKey("catalog.Variant", on_delete=models.CASCADE, related_name="stock_alerts")
    channel = models.CharField(max_length=8, choices=CodeChannel.choices)
    recipient = models.CharField(max_length=254)
    delivery_status = models.CharField(max_length=8, choices=DeliveryStatus.choices, blank=True, db_index=True)

    objects = StockAlertQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["variant", "channel", "recipient"], condition=~models.Q(recipient=""),
                name="customer_unique_stock_alert",
            ),
        ]


class StockAlertRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    browser_id = models.UUIDField(editable=False)
    variant = models.ForeignKey("catalog.Variant", on_delete=models.CASCADE)
    channel = models.CharField(max_length=8, choices=CodeChannel.choices)
    recipient = models.CharField(max_length=254, blank=True)
    expires_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True)
    # Keep the original result across retries even after the guest removes the alert.
    alert_id = models.UUIDField(null=True, editable=False)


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


class DeliveryZone(models.Model):
    name = models.CharField("Название зоны", max_length=100, unique=True)
    price = models.DecimalField("Доставка, ₽", max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = "зона доставки"
        verbose_name_plural = "Зоны доставки"
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="customer_nonnegative_delivery_price"),
        ]

    def __str__(self):
        return self.name


class DeliveryCity(models.Model):
    cdek_code = models.PositiveIntegerField("Код города СДЭК", unique=True)
    name = models.CharField("Город", max_length=120)
    country_code = models.CharField("Код страны", max_length=2, default="RU")
    zone = models.ForeignKey(DeliveryZone, null=True, blank=True, on_delete=models.PROTECT, verbose_name="Зона")

    class Meta:
        verbose_name = "город доставки"
        verbose_name_plural = "Города доставки"

    def __str__(self):
        return self.name


class PickupPoint(models.Model):
    code = models.CharField("Код ПВЗ СДЭК", max_length=32, unique=True)
    city = models.ForeignKey(DeliveryCity, on_delete=models.PROTECT, verbose_name="Город")
    address = models.CharField("Адрес", max_length=255)
    is_eligible = models.BooleanField(
        "Подтверждён для магазина", default=False,
        help_text="Включите после проверки доступности, примерки, частичного выкупа и оплаты при получении.",
    )

    class Meta:
        verbose_name = "ПВЗ СДЭК"
        verbose_name_plural = "ПВЗ СДЭК"

    def __str__(self):
        return f"{self.city.name}, {self.address} · {self.code}"


class DeliveryConfirmation(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    cart_quote = models.JSONField()
    pickup_code = models.CharField(max_length=32)
    pickup_address = models.CharField(max_length=255)
    city_code = models.PositiveIntegerField()
    city_name = models.CharField(max_length=120)
    zone_name = models.CharField(max_length=100)
    delivery_price = models.DecimalField(max_digits=10, decimal_places=2)
    recipient_name = models.CharField(max_length=150)
    recipient_phone = models.CharField(max_length=16)
    is_gift = models.BooleanField()
    tracking_channel = models.CharField(max_length=8, choices=CodeChannel.choices)
    confirmed_at = models.DateTimeField(auto_now_add=True)

    @property
    def products_total(self):
        return sum(price * quantity for _, quantity, price in self.cart_quote["lines"]) / Decimal(100)

    @property
    def total(self):
        return self.products_total + self.delivery_price


class Order(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Подтверждён"
        ASSEMBLING = "assembling", "На сборке"
        CANCELLED = "cancelled", "Отменён"
        SHIPPED = "shipped", "Передан в СДЭК"
        COMPLETED = "completed", "Выдача завершена"

    delivery = models.OneToOneField(DeliveryConfirmation, on_delete=models.PROTECT, related_name="order")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CONFIRMED)
    created_at = models.DateTimeField(auto_now_add=True)
    source = models.CharField(max_length=100, blank=True, db_index=True)

    shipped_at = models.DateTimeField(null=True, blank=True)
    tracking_number = models.CharField(max_length=32, blank=True)

    class Meta:
        verbose_name = "заказ"
        verbose_name_plural = "Заказы"
        permissions = [
            ("start_order_assembly", "Может начать сборку заказа"),
            ("handoff_order", "Может передать заказ в СДЭК и сохранить трек-номер"),
            ("settle_order", "Может фиксировать выдачу и возвраты"),
        ]

    @property
    def number(self):
        return f"F-{self.pk:08d}"


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="lines")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT)
    title = models.CharField(max_length=120)
    cut_name = models.CharField(max_length=80)
    color_name = models.CharField(max_length=60)
    size_code = models.CharField(max_length=2)
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    purchased_quantity = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["order", "variant"], name="customer_order_one_line_per_variant"),
            models.CheckConstraint(
                condition=models.Q(purchased_quantity__isnull=True) | models.Q(purchased_quantity__lte=models.F("quantity")),
                name="customer_purchased_quantity_within_order_line",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, unit_price__gt=0), name="customer_positive_order_line_amounts",
            ),
        ]

    @property
    def subtotal(self):
        return self.unit_price * self.quantity


class OrderCancellationRequest(models.Model):
    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="cancellation_request")
    requested_at = models.DateTimeField(auto_now_add=True)


class TrackingNotification(models.Model):
    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="tracking_notification")
    status = models.CharField(max_length=8, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING)


class FulfillmentResult(models.Model):
    class Kind(models.TextChoices):
        PURCHASE = "purchase", "Выкуп"
        REFUSAL = "refusal", "Полный отказ"
        NO_SHOW = "no_show", "Неявка"

    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="fulfillment_result")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    recorded_at = models.DateTimeField(auto_now_add=True)

    @property
    def products_paid(self):
        return sum(
            ((line.purchased_quantity or 0) * line.unit_price for line in self.order.lines.all()), Decimal("0"),
        )

    @property
    def delivery_paid(self):
        return self.order.delivery.delivery_price if self.kind == self.Kind.PURCHASE else Decimal("0")

    @property
    def has_unclaimed(self):
        return any(line.purchased_quantity < line.quantity for line in self.order.lines.all())

    @property
    def total_paid(self):
        return self.products_paid + self.delivery_paid


class OrderReturn(models.Model):
    class Kind(models.TextChoices):
        UNCLAIMED = "unclaimed", "Не выкуплено в ПВЗ"
        AFTER_PURCHASE = "after_purchase", "Возврат после покупки"

    id = models.UUIDField(primary_key=True, editable=False)
    line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="returns")
    kind = models.CharField(max_length=14, choices=Kind.choices)
    quantity = models.PositiveIntegerField()
    refund_amount = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    received_at = models.DateTimeField(null=True, blank=True)
    restocked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="customer_positive_return_quantity"),
            models.CheckConstraint(
                condition=models.Q(refund_amount__isnull=True) | (
                    models.Q(kind="after_purchase") & models.Q(refund_amount__gte=0)
                ),
                name="customer_refund_only_after_purchase",
            ),
            models.CheckConstraint(
                condition=models.Q(restocked_at__isnull=True) | models.Q(received_at__isnull=False),
                name="customer_restock_requires_receipt",
            ),
        ]
