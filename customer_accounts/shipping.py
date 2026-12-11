from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from catalog.inventory import ship_reserved_stock

from .flow import login_config
from .models import AccountLink, CustomerIdentity, DeliveryStatus, Order, TrackingNotification
from .orders import OrderConflict


TRACKING_URL = "https://www.cdek.ru/ru/tracking/"


@transaction.atomic
def record_handoff(order_id, actor, tracking_number):
    order = get_object_or_404(Order.objects.select_for_update(no_key=True), pk=order_id)
    if order.status not in {Order.Status.ASSEMBLING, Order.Status.SHIPPED, Order.Status.COMPLETED}:
        raise OrderConflict("Передача в СДЭК доступна после начала сборки.")
    if order.status == Order.Status.ASSEMBLING:
        for line in order.lines.order_by("variant_id"):
            try:
                ship_reserved_stock(
                    variant_id=line.variant_id, order_number=order.number, quantity=line.quantity, actor=actor,
                )
            except ValidationError as error:
                raise OrderConflict(f"{line.title}, размер {line.size_code}. {error.messages[0]}") from error
        order.status = Order.Status.SHIPPED
        order.shipped_at = timezone.now()
        order.save(update_fields=["status", "shipped_at"])

    if tracking_number:
        if order.tracking_number != tracking_number:
            order.tracking_number = tracking_number
            order.save(update_fields=["tracking_number"])
        notification, _ = TrackingNotification.objects.get_or_create(order=order)
        if notification.status == DeliveryStatus.PENDING:
            transaction.on_commit(lambda: send_tracking_notification(order.pk))
    return order


def send_tracking_notification(order_id, *, config=None):
    config = config or login_config()
    if config is None:
        return
    with transaction.atomic(durable=True):
        order = Order.objects.select_related("delivery").select_for_update(no_key=True, of=("self",)).get(pk=order_id)
        notification = TrackingNotification.objects.filter(order=order, status=DeliveryStatus.PENDING).first()
        if notification is None or not order.tracking_number or order.shipped_at is None:
            return

        owner_id = order.delivery.user_id
        merged_owner_id = AccountLink.objects.filter(
            source_id=owner_id, completed_at__isnull=False,
        ).values_list("user_id", flat=True).first()
        channel = order.delivery.tracking_channel
        recipient = CustomerIdentity.objects.filter(
            user_id=merged_owner_id or owner_id, user__is_active=True, channel=channel,
        ).values_list("recipient", flat=True).first()
        if recipient is None:
            return
        # Claim before sending. A crash or timeout leaves an unknown outcome without an automatic retry.
        notification.status = DeliveryStatus.UNKNOWN
        notification.save(update_fields=["status"])

    try:
        accepted = config.delivery.send_message(
            channel=channel, recipient=recipient, subject="Трек-номер СДЭК",
            body=f"Трек-номер СДЭК: {order.tracking_number}\nОтслеживание: {TRACKING_URL}",
        )
    except OSError:
        return
    notification.status = DeliveryStatus.ACCEPTED if accepted else DeliveryStatus.REJECTED
    notification.save(update_fields=["status"])
