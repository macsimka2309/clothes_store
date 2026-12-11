from django.db import transaction
from django.shortcuts import get_object_or_404

from catalog.inventory import set_order_reservation
from catalog.models import Cut, Variant

from .cart import lock_customer
from .checkout import cart_items, cart_quote
from .linking import history_account_ids
from .models import DeliveryConfirmation, Order, OrderCancellationRequest, OrderLine, PickupPoint


class OrderConflict(Exception):
    pass


@transaction.atomic
def place_order(user, confirmation_id, *, source=""):
    lock_customer(user)
    delivery = get_object_or_404(DeliveryConfirmation, pk=confirmation_id, user=user)
    existing = Order.objects.filter(delivery=delivery).first()
    if existing is not None:
        return existing, False

    if not PickupPoint.objects.filter(
        code=delivery.pickup_code, city__cdek_code=delivery.city_code,
        city__country_code="RU", is_eligible=True,
    ).exists() or not user.customer_identities.filter(channel=delivery.tracking_channel).exists():
        raise OrderConflict("ПВЗ или канал уведомлений больше недоступен. Проверьте данные доставки.")

    variant_ids = list(user.cart_lines.values_list("variant_id", flat=True))
    variants = Variant.objects.filter(pk__in=variant_ids)
    # Catalog price edits and bulk repricing also serialize on the cut rows.
    cut_ids = variants.values_list("color__product__cut_id", flat=True)
    list(Cut.objects.filter(pk__in=cut_ids).order_by("pk").select_for_update(no_key=True))
    # Every order locks warehouse variants in the same order, including overlapping carts.
    list(variants.order_by("pk").select_for_update(no_key=True))
    items = cart_items(user)
    if not items or cart_quote(user, items) != delivery.cart_quote:
        raise OrderConflict("Состав, количество или цены изменились. Проверьте корзину и подтвердите новую сумму.")

    order = Order.objects.create(delivery=delivery, source=source)
    lines = []
    for item in sorted(items, key=lambda row: row["line"].variant_id):
        line = item["line"]
        variant = line.variant
        color = variant.color
        product = color.product
        if line.quantity > item["available"]:
            raise OrderConflict(
                f"Недостаточно товара «{product.title}», {color.name}, размер {variant.size.code}. "
                f"Доступно {item['available']} шт. Проверьте корзину."
            )
        set_order_reservation(variant_id=line.variant_id, order_number=order.number, quantity=line.quantity)
        lines.append(OrderLine(
            order=order, variant=variant, title=product.title, cut_name=product.cut.name,
            color_name=color.name, size_code=variant.size.code, quantity=line.quantity, unit_price=item["price"],
        ))
    OrderLine.objects.bulk_create(lines)
    user.cart_lines.all().delete()
    return order, True


def buyer_orders(user):
    return Order.objects.filter(delivery__user_id__in=history_account_ids(user))


@transaction.atomic
def cancel_order(user, order_id):
    lock_customer(user)
    order = get_object_or_404(buyer_orders(user).select_for_update(no_key=True, of=("self",)), pk=order_id)
    if order.status == Order.Status.CANCELLED:
        return order
    if order.status != Order.Status.CONFIRMED:
        raise OrderConflict("Сборка уже началась. Обратитесь в поддержку, чтобы отменить заказ.")

    for variant_id in order.lines.order_by("variant_id").values_list("variant_id", flat=True):
        set_order_reservation(variant_id=variant_id, order_number=order.number, quantity=0)
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
    return order


@transaction.atomic
def start_assembly(order_id):
    order = get_object_or_404(Order.objects.select_for_update(no_key=True), pk=order_id)
    if order.status == Order.Status.ASSEMBLING:
        return order
    if order.status != Order.Status.CONFIRMED:
        if order.status == Order.Status.CANCELLED:
            raise OrderConflict("Заказ уже отменён. Начать сборку нельзя.")
        raise OrderConflict("Заказ уже передан в доставку.")

    order.status = Order.Status.ASSEMBLING
    order.save(update_fields=["status"])
    return order


@transaction.atomic
def request_cancellation(user, order_id):
    lock_customer(user)
    order = get_object_or_404(buyer_orders(user).select_for_update(no_key=True, of=("self",)), pk=order_id)
    if order.status not in {Order.Status.ASSEMBLING, Order.Status.SHIPPED}:
        raise OrderConflict("Обращение доступно после начала сборки.")
    OrderCancellationRequest.objects.get_or_create(order=order)
    return order
