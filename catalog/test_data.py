from uuid import uuid4

from .models import MarkedUnit, StockMovement, Variant


TEST_GTIN = "01234567890128"


def receipt_data(quantity, start=1):
    codes = [f"01{TEST_GTIN}21{serial:013d}" for serial in range(start, start + quantity)]
    return {
        "request_id": uuid4(),
        "quantity": quantity,
        "gtin": TEST_GTIN,
        "upd_reference": "TEST-УПД, строка 1",
        "conformity_reference": "TEST-ДОКУМЕНТ",
        "upd_codes": "\n".join(codes),
        "scans": "\n".join(f"]d2{code}\x1d91TEST\x1d92{'T' * 44}" for code in codes),
        "checks_confirmed": True,
    }


def stocked_variant(*, color, size, on_hand, reserved=0):
    variant = Variant.objects.create(color=color, size=size, reserved=reserved)
    if on_hand:
        movement = variant.stock_movements.create(
            request_id=uuid4(), kind=StockMovement.Kind.RECEIPT, quantity=on_hand,
            before=0, after=on_hand, reserved=reserved,
        )
        data = receipt_data(on_hand, start=variant.pk * 100)
        MarkedUnit.objects.bulk_create([
            MarkedUnit(receipt=movement, code=code) for code in data["upd_codes"].splitlines()
        ])
        variant.on_hand = on_hand
        variant.save(update_fields=["on_hand"])
    return variant
