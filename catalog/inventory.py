from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from .marking import reconcile_codes
from .models import MarkedUnit, StockMovement, StockReservation, Variant


MAX_STOCK = 2_147_483_647


class StockCountOutdated(ValidationError):
    pass


@transaction.atomic
def apply_stock_movement(*, variant_id, kind, quantity, actor, request_id, expected_revision=None):
    if kind != StockMovement.Kind.RECOUNT:
        raise ValidationError("Поступление оформляется через поштучную приёмку.")
    if not 0 <= quantity <= MAX_STOCK:
        raise ValidationError("Количество вне допустимого диапазона.")

    variant = Variant.objects.select_for_update(no_key=True).get(pk=variant_id)
    previous = variant.stock_movements.filter(request_id=request_id).first()
    if previous:
        if (previous.kind, previous.quantity, previous.actor_id, previous.expected_revision) != (
            kind, quantity, actor.pk, expected_revision,
        ):
            raise ValidationError("Этот запрос уже использован для другой операции.")
        return previous

    if expected_revision != variant.stock_revision:
        raise StockCountOutdated(
            "Остаток изменился после открытия формы. Пересчитайте вещи и откройте новую форму."
        )
    movement = variant.stock_movements.create(
        kind=kind,
        quantity=quantity,
        actor=actor,
        request_id=request_id,
        expected_revision=expected_revision,
        before=variant.on_hand,
        after=quantity,
        reserved=variant.reserved,
    )
    update_physical_stock(variant, movement)
    return movement


@transaction.atomic
def receive_marked_stock(
    *, variant_id, actor, request_id, quantity, upd_reference, conformity_reference,
    gtin, upd_codes, scans, checks_confirmed,
):
    upd_reference = upd_reference.strip()
    conformity_reference = conformity_reference.strip()
    if not checks_confirmed or not upd_reference or not conformity_reference:
        raise ValidationError("Подтвердите проверку документа о соответствии, УПД и статусов кодов.")
    codes = reconcile_codes(gtin=gtin, upd_codes=upd_codes, scans=scans)
    if quantity != len(codes):
        raise ValidationError("Число сверенных кодов должно совпадать с количеством принятых футболок.")

    variant = Variant.objects.select_for_update(no_key=True).get(pk=variant_id)
    kind = StockMovement.Kind.RECEIPT
    previous = variant.stock_movements.filter(request_id=request_id).first()
    if previous:
        if (previous.kind, previous.actor_id, previous.upd_reference, previous.conformity_reference) == (
            kind, actor.pk, upd_reference, conformity_reference,
        ) and set(previous.marked_units.values_list("code", flat=True)) == codes:
            return previous
        raise ValidationError("Этот запрос уже использован для другой операции.")

    if variant.on_hand + quantity > MAX_STOCK:
        raise ValidationError("Физический остаток превысит допустимый диапазон.")
    if MarkedUnit.objects.filter(code__in=codes).exists():
        raise ValidationError("Один или несколько кодов уже приняты на склад.")
    movement = variant.stock_movements.create(
        kind=kind,
        quantity=quantity,
        actor=actor,
        request_id=request_id,
        before=variant.on_hand,
        after=variant.on_hand + quantity,
        reserved=variant.reserved,
        upd_reference=upd_reference,
        conformity_reference=conformity_reference,
    )
    try:
        with transaction.atomic():
            MarkedUnit.objects.bulk_create([MarkedUnit(receipt=movement, code=code) for code in sorted(codes)])
    except IntegrityError as error:
        if not MarkedUnit.objects.filter(code__in=codes).exists():
            raise
        raise ValidationError("Один или несколько кодов уже приняты на склад.") from error
    update_physical_stock(variant, movement)
    return movement


def update_physical_stock(variant, movement):
    variant.on_hand = movement.after
    variant.stock_revision += 1
    variant.save(update_fields=["on_hand", "stock_revision"])


@transaction.atomic
def set_order_reservation(*, variant_id, order_number, quantity):
    """Set the active reserve for a single order. A quantity of zero releases it."""
    order_number = order_number.strip()
    if not order_number or len(order_number) > 64 or not 0 <= quantity <= MAX_STOCK:
        raise ValidationError("Проверьте номер заказа и количество резерва.")

    variant = Variant.objects.select_for_update(no_key=True).get(pk=variant_id)
    reservation = variant.stock_reservations.filter(order_number=order_number).first()
    previous = reservation.quantity if reservation else 0
    added = quantity - previous
    if not added:
        return
    if added > variant.available_stock:
        raise ValidationError("Для резерва недостаточно доступного остатка.")
    total_reserved = variant.reserved + added
    if total_reserved < 0:
        raise ValidationError("Суммарный резерв расходится с резервом заказа.")

    if quantity:
        StockReservation.objects.update_or_create(
            variant=variant, order_number=order_number, defaults={"quantity": quantity},
        )
    else:
        reservation.delete()
    variant.reserved = total_reserved
    variant.save(update_fields=["reserved"])
