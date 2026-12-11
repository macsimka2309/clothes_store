from decimal import Decimal

from django.core import signing
from django.db.models import Exists, OuterRef, Prefetch

from catalog.models import Color, Variant

from catalog.views import color_url


QUOTE_SALT = "customer_accounts.checkout_amount"
CONFIRMED_QUOTE = "confirmed_cart_quote"


def cart_items(user):
    variants = Variant.objects.with_marked_count().annotate(
        is_public=Exists(Color.objects.public().filter(pk=OuterRef("color_id"))),
    ).select_related("color__product__cut", "size")
    items = []
    for line in user.cart_lines.prefetch_related(Prefetch("variant", queryset=variants)).order_by("pk"):
        variant = line.variant
        price = variant.color.product.price
        can_sell = variant.is_public and variant.size.cut_id == variant.color.product.cut_id
        items.append({
            "line": line,
            "url": color_url(variant.color.product, variant.color, variant.size.code),
            "available": variant.available_stock if can_sell else 0,
            "price": price,
            "subtotal": price * line.quantity,
        })
    return items


def has_shortage(items):
    return any(item["line"].quantity > item["available"] for item in items)


def cart_quote(user, items):
    return {
        "user": user.pk,
        "lines": sorted([
            [item["line"].variant_id, item["line"].quantity, int(item["price"] * 100)]
            for item in items
        ]),
    }


def sign_quote(quote):
    return signing.dumps(quote, salt=QUOTE_SALT, compress=True)


def read_quote(token, user):
    quote = signing.loads(token, salt=QUOTE_SALT)
    if quote["user"] != user.pk:
        raise signing.BadSignature("Сумма относится к другому кабинету.")
    return quote


def compare_quotes(items, before, current):
    previous = {variant: (quantity, price) for variant, quantity, price in before["lines"]}
    updated = {variant: (quantity, price) for variant, quantity, price in current["lines"]}
    return {
        "price_changed": any(previous[key][1] != updated[key][1] for key in previous.keys() & updated.keys()),
        "quantity_changed": (
            previous.keys() != updated.keys()
            or any(previous[key][0] != updated[key][0] for key in previous.keys() & updated.keys())
        ),
        "previous_total": Decimal(sum(quantity * price for quantity, price in previous.values())) / 100,
        "previous_prices": {
            item["line"].variant_id: Decimal(previous[item["line"].variant_id][1]) / 100
            for item in items
            if item["line"].variant_id in previous
            and previous[item["line"].variant_id][1] != int(item["price"] * 100)
        },
    }
