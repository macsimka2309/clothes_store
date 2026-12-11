from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from catalog.models import Variant

from .cart import public_variants
from .flow import limit_code_send
from .models import DeliveryStatus, StockAlert, StockAlertRequest
from .verification import issue_code, normalize_recipient, verify_code


def send_stock_alert_code(request_id, *, channel, recipient, config):
    recipient = normalize_recipient(channel, recipient)
    with transaction.atomic(durable=True):
        intent = StockAlertRequest.objects.select_for_update().get(pk=request_id)
        now = timezone.now()
        if intent.completed_at or intent.expires_at <= now or intent.channel != channel:
            raise ValidationError("Начните новый запрос на уведомление.")
        if intent.recipient and intent.recipient != recipient:
            raise ValidationError("Для запроса уже выбран получатель.")
        if not intent.recipient:
            limit_code_send(intent.browser_id, channel, recipient, now, config.resend_delay)
            intent.recipient = recipient
            intent.save(update_fields=["recipient"])

    return issue_code(
        request_id=intent.pk, intent_id=intent.pk, channel=channel, recipient=recipient,
        policy=config.policy, delivery=config.delivery,
    )


@transaction.atomic
def confirm_stock_alert(intent_id, browser, code):
    intent = StockAlertRequest.objects.select_for_update().get(pk=intent_id, browser_id=browser)
    now = timezone.now()
    if intent.completed_at:
        return True
    if intent.expires_at <= now or not intent.recipient or not verify_code(
        request_id=intent.pk, intent_id=intent.pk, channel=intent.channel, recipient=intent.recipient, code=code,
    ):
        return False

    variant = Variant.objects.select_for_update(no_key=True).get(pk=intent.variant_id)
    if public_variants().filter(pk=variant.pk).exists() and variant.available_stock == 0:
        alert, _ = StockAlert.objects.get_or_create(
            variant=variant, channel=intent.channel, recipient=intent.recipient,
        )
        intent.alert_id = alert.pk
    intent.completed_at = now
    intent.recipient = ""
    intent.save(update_fields=["completed_at", "recipient", "alert_id"])
    return True


def queue_stock_alerts(variant, previous_available):
    if previous_available == 0 and variant.available_stock > 0:
        variant.stock_alerts.filter(delivery_status="").update(delivery_status=DeliveryStatus.PENDING)


def send_stock_alert(alert_id, *, config, expected_status=DeliveryStatus.PENDING):
    with transaction.atomic(durable=True):
        alert = (
            StockAlert.objects.select_related("variant__color__product__cut", "variant__size")
            .select_for_update(no_key=True, of=("self",))
            .filter(pk=alert_id, delivery_status=expected_status)
            .first()
        )
        if alert is None:
            return
        # Claim before contacting the transport. Timeouts and interrupted workers need reconciliation.
        alert.delivery_status = DeliveryStatus.UNKNOWN
        alert.save(update_fields=["delivery_status"])

    variant = alert.variant
    product = variant.color.product
    body = (
        f"Поступление: {product.title} · {variant.color.name} · {variant.size.code}. "
        "Проверьте текущий остаток в магазине."
    )
    if settings.STORE_PUBLIC_URL:
        from catalog.views import color_url

        product_link = color_url(product, variant.color, variant.size.code)
        unsubscribe_link = reverse("customer_accounts:stock_alert_unsubscribe", args=[alert.pk])
        body += (
            f"\nФутболка: {settings.STORE_PUBLIC_URL}{product_link}"
            f"\nОтписаться: {settings.STORE_PUBLIC_URL}{unsubscribe_link}"
        )
    try:
        accepted = config.delivery.send_message(
            channel=alert.channel, recipient=alert.recipient, subject="Футболка поступила в магазин", body=body,
        )
    except OSError:
        return
    alerts = StockAlert.objects.filter(pk=alert_id, delivery_status=DeliveryStatus.UNKNOWN)
    if accepted:
        alerts.update(delivery_status=DeliveryStatus.ACCEPTED, recipient="")
    else:
        alerts.update(delivery_status=DeliveryStatus.REJECTED)
