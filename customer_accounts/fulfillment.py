from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from catalog.inventory import restock_verified_return

from .models import FulfillmentResult, Order, OrderReturn
from .orders import OrderConflict


def locked_order(order_id):
    return get_object_or_404(Order.objects.select_for_update(no_key=True), pk=order_id)


@transaction.atomic
def record_fulfillment(order_id, kind, quantities):
    order = locked_order(order_id)
    lines = list(order.lines.all())
    if not lines or set(quantities) != {line.pk for line in lines} or any(
        not 0 <= quantities[line.pk] <= line.quantity for line in lines
    ):
        raise OrderConflict("Проверьте количество по каждой позиции заказа.")
    if kind not in FulfillmentResult.Kind.values or (
        (kind == FulfillmentResult.Kind.PURCHASE) != any(quantities.values())
    ):
        raise OrderConflict("Укажите фактически выкупленное количество. При отказе и неявке оно равно нулю.")

    existing = FulfillmentResult.objects.filter(order=order).first()
    if existing is not None:
        if existing.kind == kind and all(line.purchased_quantity == quantities[line.pk] for line in lines):
            return existing
        raise OrderConflict("Результат выдачи уже зафиксирован.")
    if order.status != Order.Status.SHIPPED:
        raise OrderConflict("Результат выдачи доступен после передачи в СДЭК.")

    for line in lines:
        line.purchased_quantity = quantities[line.pk]
    order.lines.bulk_update(lines, ["purchased_quantity"])
    result = FulfillmentResult.objects.create(order=order, kind=kind)
    order.status = Order.Status.COMPLETED
    order.save(update_fields=["status"])
    return result


@transaction.atomic
def register_return(order_id, line_id, request_id, kind, quantity):
    order = locked_order(order_id)
    if order.status != Order.Status.COMPLETED:
        raise OrderConflict("Сначала зафиксируйте результат выдачи.")
    line = get_object_or_404(order.lines, pk=line_id)
    existing = OrderReturn.objects.filter(pk=request_id).first()
    if existing:
        if (existing.line_id, existing.kind, existing.quantity) != (line.pk, kind, quantity):
            raise OrderConflict("Запрос возврата уже использован для другой позиции или количества.")
        return existing

    if kind not in OrderReturn.Kind.values or not 1 <= quantity <= line.quantity:
        raise OrderConflict("Проверьте тип и количество возврата.")
    purchased = line.purchased_quantity
    limit = purchased if kind == OrderReturn.Kind.AFTER_PURCHASE else line.quantity - purchased
    registered = sum(line.returns.filter(kind=kind).values_list("quantity", flat=True))
    if registered + quantity > limit:
        raise OrderConflict("Количество превышает остаток для возврата по этой позиции.")
    item, _ = OrderReturn.objects.get_or_create(
        pk=request_id, defaults={"line": line, "kind": kind, "quantity": quantity},
    )
    if (item.line_id, item.kind, item.quantity) != (line.pk, kind, quantity):
        raise OrderConflict("Запрос возврата уже использован для другой позиции или количества.")
    return item


@transaction.atomic
def receive_return(order_id, return_id):
    order = locked_order(order_id)
    item = get_object_or_404(OrderReturn, pk=return_id, line__order=order)
    if item.received_at is None:
        item.received_at = timezone.now()
        item.save(update_fields=["received_at"])
    return item


@transaction.atomic
def approve_restock(order_id, return_id, actor, *, quality_ok, marking_restored):
    order = locked_order(order_id)
    item = get_object_or_404(OrderReturn.objects.select_related("line"), pk=return_id, line__order=order)
    if item.restocked_at is not None:
        return item
    if item.received_at is None or not quality_ok or not marking_restored:
        raise OrderConflict("Сначала отметьте получение, проверьте состояние и подтвердите возврат маркировки в оборот.")
    try:
        restock_verified_return(
            variant_id=item.line.variant_id, request_id=item.pk, quantity=item.quantity, actor=actor,
        )
    except ValidationError as error:
        raise OrderConflict(error.messages[0]) from error
    item.restocked_at = timezone.now()
    item.save(update_fields=["restocked_at"])
    return item


@transaction.atomic
def record_refund(order_id, return_id, amount):
    order = locked_order(order_id)
    item = get_object_or_404(OrderReturn, pk=return_id, line__order=order)
    if item.kind != OrderReturn.Kind.AFTER_PURCHASE or amount < 0:
        raise OrderConflict("Фактическое возмещение учитывается только для возврата после покупки.")
    item.refund_amount = amount
    item.save(update_fields=["refund_amount"])
    return item
