import json
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import uuid4

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_http_methods, require_safe

from .cart import customer_user, lock_customer
from .checkout import CONFIRMED_QUOTE, cart_items, cart_quote, has_shortage
from .delivery_forms import DeliveryForm
from .models import DeliveryConfirmation, Order


DELIVERY_SALT = "customer_accounts.delivery"
MAX_QUOTE_AGE = 30 * 60


def delivery_snapshot(data):
    point = data["pickup"]
    city = point.city
    return {
        "pickup_code": point.code,
        "pickup_address": point.address,
        "city_code": city.cdek_code,
        "city_name": city.name,
        "zone_name": city.zone.name,
        "delivery_price": str(city.zone.price),
    }


def recipient_snapshot(data):
    return {name: data[name] for name in ("recipient_name", "recipient_phone", "is_gift", "tracking_channel")}


def recipient_digest(recipient):
    value = json.dumps(recipient, sort_keys=True, ensure_ascii=False)
    return salted_hmac(DELIVERY_SALT, value, algorithm="sha256").hexdigest()


def widget_config():
    values = {
        "apiKey": settings.CDEK_MAP_KEY,
        "servicePath": settings.CDEK_WIDGET_SERVICE_URL,
        "from": {"code": settings.CDEK_SENDER_CITY_CODE, "country_code": "RU"},
    }
    service = urlsplit(values["servicePath"])
    if values["apiKey"] and service.scheme == "https" and service.hostname and values["from"]["code"] > 0:
        return values
    return None


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@transaction.atomic
def delivery(request):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    action = request.POST.get("action") if request.method == "POST" else None
    if request.method == "POST" and action not in {"review", "confirm"}:
        return HttpResponse("Некорректное действие.", status=400)

    shown = None
    if action == "confirm":
        try:
            shown = signing.loads(request.POST.get("quote", ""), salt=DELIVERY_SALT, max_age=MAX_QUOTE_AGE)
        except signing.BadSignature:
            return HttpResponse("Расчёт недействителен. Проверьте стоимость доставки заново.", status=400)
        if shown["cart"]["user"] != user.pk:
            raise PermissionDenied
        lock_customer(user)
        if DeliveryConfirmation.objects.filter(pk=shown["id"], user=user).exists():
            return redirect("customer_accounts:delivery_confirmed", confirmation_id=shown["id"])

    items = cart_items(user)
    current_cart = cart_quote(user, items)
    if not items or has_shortage(items) or request.session.get(CONFIRMED_QUOTE) != current_cart:
        return redirect("customer_accounts:checkout")

    form = DeliveryForm(request.POST if action else None, user=user)
    quote = ""
    summary = None
    previous_price = None
    message = ""
    status = 200
    if action and form.is_valid():
        data = form.cleaned_data
        price = data["pickup"].city.zone.price if data["pickup"].city.zone else None
        if price is None:
            message = "Для этого города нужно уточнить стоимость доставки. Подтверждение пока недоступно."
            status = 409 if shown else 200
        else:
            location = delivery_snapshot(data)
            recipient = recipient_snapshot(data)
            candidate = {"cart": current_cart, "location": location, "recipient_digest": recipient_digest(recipient)}
            if shown and {key: shown[key] for key in candidate} == candidate:
                saved = DeliveryConfirmation.objects.create(
                    pk=shown["id"], user=user, cart_quote=current_cart, **location, **recipient,
                )
                return redirect("customer_accounts:delivery_confirmed", confirmation_id=saved.pk)
            if shown:
                message = "Данные или тариф изменились. Проверьте новый расчёт и подтвердите его."
                old_price = Decimal(shown["location"]["delivery_price"])
                previous_price = old_price if old_price != price else None
                status = 409
            products_total = sum(item["subtotal"] for item in items)
            summary = {"point": data["pickup"], "price": price, "total": products_total + price}
            quote = signing.dumps({**candidate, "id": str(uuid4())}, salt=DELIVERY_SALT, compress=True)
    elif action:
        status = 400

    return render(request, "customer_accounts/delivery.html", {
        "form": form, "summary": summary, "quote": quote, "message": message,
        "previous_price": previous_price, "map_available": widget_config() is not None,
        "products_total": sum(item["subtotal"] for item in items),
    }, status=status)


@never_cache
@require_safe
def confirmed(request, confirmation_id):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    snapshot = get_object_or_404(DeliveryConfirmation, pk=confirmation_id, user=user)
    order = Order.objects.filter(delivery=snapshot).first()
    if order:
        return redirect("customer_accounts:order_detail", order_id=order.pk)
    return render(request, "customer_accounts/delivery_confirmed.html", {"delivery": snapshot})


@never_cache
@xframe_options_sameorigin
@require_safe
def widget(request):
    config = widget_config()
    if not config:
        raise Http404
    return render(request, "customer_accounts/cdek_map.html", {"config": config})
