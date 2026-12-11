from django.db.models import Count, F, OuterRef, Q, Subquery, Sum

from .models import FulfillmentResult, Order, OrderLine, OrderReturn, StockAlert


def source_report():
    purchase = Q(fulfillment_result__kind=FulfillmentResult.Kind.PURCHASE)
    lines = OrderLine.objects.filter(order_id=OuterRef("pk")).order_by().values("order_id")
    refunds = (
        OrderReturn.objects.filter(line__order_id=OuterRef("pk"), kind=OrderReturn.Kind.AFTER_PURCHASE)
        .order_by().values("line__order_id").annotate(amount=Sum("refund_amount")).values("amount")
    )
    rows = (
        Order.objects.annotate(
            units=Subquery(lines.annotate(total=Sum("purchased_quantity")).values("total")),
            goods=Subquery(lines.annotate(total=Sum(F("purchased_quantity") * F("unit_price"))).values("total")),
            refund=Subquery(refunds),
        )
        .values("source")
        .annotate(
            orders=Count("pk"),
            purchased_units=Sum("units", filter=purchase, default=0),
            goods_paid=Sum("goods", filter=purchase, default=0),
            delivery_paid=Sum("delivery__delivery_price", filter=purchase, default=0),
            refunded=Sum("refund", default=0),
        )
        .order_by("source")
    )
    return [
        {
            **row,
            "paid": row["goods_paid"] + row["delivery_paid"],
            "net": row["goods_paid"] + row["delivery_paid"] - row["refunded"],
        }
        for row in rows
    ]


def demand_report():
    return (
        StockAlert.objects.active().with_buyer()
        .values(
            "variant_id",
            title=F("variant__color__product__title"),
            cut=F("variant__color__product__cut__name"),
            color=F("variant__color__name"),
            size=F("variant__size__code"),
        )
        .annotate(
            accounts=Count("buyer_id", distinct=True),
            guests=Count("pk", filter=Q(buyer_id__isnull=True)),
        )
        .annotate(buyers=F("accounts") + F("guests"))
        .order_by("-buyers", "title", "cut", "color", "size", "variant_id")
    )
