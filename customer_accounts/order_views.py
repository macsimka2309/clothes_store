from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .attribution import order_source
from .cart import customer_user
from .checkout import CONFIRMED_QUOTE
from .models import DeliveryConfirmation
from .orders import OrderConflict, buyer_orders, cancel_order, place_order, request_cancellation
from .shipping import TRACKING_URL


@never_cache
@require_POST
def create(request, confirmation_id):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    try:
        order, created = place_order(user, confirmation_id, source=order_source(request))
    except OrderConflict as error:
        delivery = get_object_or_404(DeliveryConfirmation, pk=confirmation_id, user=user)
        return render(request, "customer_accounts/delivery_confirmed.html", {
            "delivery": delivery, "error": str(error),
        }, status=409)
    if created and request.session.get(CONFIRMED_QUOTE) == order.delivery.cart_quote:
        request.session.pop(CONFIRMED_QUOTE)
    return redirect("customer_accounts:order_detail", order_id=order.pk)


@never_cache
@require_safe
def history(request):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    return render(request, "customer_accounts/orders.html", {
        "orders": buyer_orders(user).select_related("delivery").order_by("-created_at", "-pk"),
    })


@never_cache
@require_safe
def detail(request, order_id):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    return render_order(request, user, order_id)


def render_order(request, user, order_id, *, error=""):
    order = get_object_or_404(
        buyer_orders(user).select_related("delivery", "cancellation_request", "fulfillment_result")
        .prefetch_related("lines__returns"),
        pk=order_id,
    )
    return render(request, "customer_accounts/order.html", {
        "order": order, "error": error, "tracking_url": TRACKING_URL, "support_email": settings.STORE_SUPPORT_EMAIL,
    }, status=409 if error else 200)


@never_cache
@require_POST
def cancel(request, order_id):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    try:
        cancel_order(user, order_id)
    except OrderConflict as error:
        return render_order(request, user, order_id, error=str(error))
    return redirect("customer_accounts:order_detail", order_id=order_id)


@never_cache
@require_POST
def ask_support(request, order_id):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    try:
        request_cancellation(user, order_id)
    except OrderConflict as error:
        return render_order(request, user, order_id, error=str(error))
    return redirect("customer_accounts:order_detail", order_id=order_id)
