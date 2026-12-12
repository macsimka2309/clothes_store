import json
from uuid import UUID

from django.contrib.auth import login
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from catalog.models import Variant
from catalog.views import color_url

from .cart import account_for, complete_addition, customer_user, get_addition, lock_customer, public_variants, verified_challenge
from .checkout import CONFIRMED_QUOTE, cart_items, cart_quote, compare_quotes, has_shortage, read_quote, sign_quote
from .flow import FLOW_LIFETIME, browser_id, login_config, send_cart_code
from .forms import AddToCartForm, CartQuantityForm, ConfirmCodeForm, EmailCodeForm
from .linking import send_link_code
from .models import AccountLink, CartAddition, CartLine, CodeChannel, DeliveryStatus, StockAlertRequest, VerificationCode
from .stock_alerts import send_stock_alert_code
from .verification import verify_code


def cart_indicator(request):
    user = customer_user(request.user)
    count = user.cart_lines.aggregate(count=Sum("quantity", default=0))["count"] if user else 0
    return {"cart_count": count}


def render_cart(request, user, *, error="", status=200):
    items = cart_items(user, with_photos=True) if user else []
    shortage = has_shortage(items)
    return render(request, "customer_accounts/cart.html", {
        "cart_lines": items,
        "buyer_has_account": user is not None,
        "has_shortage": shortage,
        "total": sum(item["subtotal"] for item in items),
        "quote": sign_quote(cart_quote(user, items)) if items and not shortage else "",
        "error": error,
    }, status=status)


@never_cache
@require_safe
def cart(request):
    return render_cart(request, customer_user(request.user))


@never_cache
@require_POST
@transaction.atomic
def resolve_cart_line(request, line_id):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    choice = request.POST.get("choice")
    if choice not in {"keep_available", "remove", "update"}:
        return HttpResponse("Некорректное действие.", status=400)
    lock_customer(user)
    line = get_object_or_404(CartLine, pk=line_id, user=user)
    if choice == "remove":
        line.delete()
        return redirect("customer_accounts:cart")

    variant = Variant.objects.select_for_update(no_key=True).get(pk=line.variant_id)
    available = variant.available_stock if public_variants().filter(pk=variant.pk).exists() else 0
    if choice == "keep_available":
        if not available:
            return render_cart(request, user, error="Вариант закончился. Вы можете удалить его из корзины.", status=409)
        quantity = min(line.quantity, available)
    else:
        form = CartQuantityForm(request.POST)
        if not form.is_valid():
            return render_cart(request, user, error="Укажите целое положительное количество.", status=400)
        if form.cleaned_data["expected_quantity"] != line.quantity:
            return render_cart(request, user, error="Количество уже изменилось. Проверьте корзину.", status=409)
        quantity = form.cleaned_data["quantity"]
        if quantity > available:
            return render_cart(request, user, error=f"Сейчас доступно {available} шт. Проверьте количество.", status=409)
    if quantity != line.quantity:
        line.quantity = quantity
        line.save(update_fields=["quantity"])
    return redirect("customer_accounts:cart")


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@transaction.atomic
def checkout(request):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    confirm = request.method == "POST" and request.POST.get("action") == "confirm"
    if request.method == "POST":
        action = request.POST.get("action")
        if action not in {"review", "confirm"}:
            return HttpResponse("Некорректное действие.", status=400)
        try:
            previous = read_quote(request.POST.get("quote", ""), user)
        except signing.BadSignature:
            return HttpResponse("Не удалось проверить сумму. Откройте корзину заново.", status=400)
        if confirm:
            lock_customer(user)
    else:
        previous = request.session.get(CONFIRMED_QUOTE)
        if previous and previous["user"] != user.pk:
            previous = None

    items = cart_items(user, with_photos=True)
    current = cart_quote(user, items)
    changed = previous is not None and previous != current
    blocked = not items or has_shortage(items)
    if confirm and not changed and not blocked:
        request.session[CONFIRMED_QUOTE] = current
        return redirect("customer_accounts:checkout")

    confirmed = not blocked and request.session.get(CONFIRMED_QUOTE) == current and not changed
    changes = compare_quotes(items, previous, current) if changed else None
    if changes:
        for item in items:
            item["previous_price"] = changes["previous_prices"].get(item["line"].variant_id)
    return render(request, "customer_accounts/checkout.html", {
        "items": items,
        "total": sum(item["subtotal"] for item in items),
        "blocked": blocked,
        "confirmed": confirmed,
        "quote": sign_quote(current) if not blocked else "",
        "changes": changes,
    }, status=409 if confirm and (changed or blocked) else 200)


@never_cache
@require_POST
def add(request, variant_id):
    form = AddToCartForm(request.POST)
    if not form.is_valid():
        return HttpResponse("Некорректный запрос добавления.", status=400)
    buyer = customer_user(request.user)
    if request.user.is_authenticated and buyer is None:
        raise PermissionDenied
    browser = browser_id(request, create=True)
    variant = get_object_or_404(public_variants(), pk=variant_id)
    addition, _ = CartAddition.objects.get_or_create(
        pk=form.cleaned_data["request_id"],
        defaults={"variant": variant, "browser_id": browser, "expires_at": timezone.now() + FLOW_LIFETIME},
    )
    if (
        addition.variant_id != variant.pk or addition.browser_id != browser
        or (addition.user_id is not None and addition.user_id != request.user.pk)
    ):
        raise PermissionDenied
    if buyer:
        complete_addition(addition, buyer)
    return redirect("customer_accounts:addition", addition_id=addition.pk)


def browser_addition(request, addition_id, *, lock=False):
    return get_addition(addition_id=addition_id, browser_id=browser_id(request), user=request.user, lock=lock)


def render_addition(request, addition, *, email_form=None, code_form=None, error=""):
    variant = addition.variant
    available = login_config() if not addition.result and not addition.channel else None
    challenge = VerificationCode.objects.filter(pk=addition.pk).first() if addition.channel else None
    now = timezone.now()
    can_verify = (
        challenge and challenge.delivery_status in {DeliveryStatus.ACCEPTED, DeliveryStatus.UNKNOWN}
        and challenge.expires_at > now and challenge.attempts_left > 0
    )
    return render(request, "customer_accounts/addition.html", {
        "addition": addition,
        "product_url": color_url(variant.color.product, variant.color, variant.size.code),
        "login_available": available is not None,
        "current_customer": customer_user(request.user) if not addition.result else None,
        "telegram_link": (
            f"https://t.me/{available.telegram_bot}?start={addition.pk.hex}"
            if available and available.telegram_enabled and not addition.channel else ""
        ),
        "challenge": challenge,
        "can_verify": can_verify,
        "is_verified": verified_challenge(addition) if challenge and challenge.verified_at else False,
        "is_expired": addition.expires_at <= now or (challenge and challenge.expires_at <= now),
        "email_form": email_form if email_form is not None else EmailCodeForm(),
        "code_form": code_form if code_form is not None else ConfirmCodeForm(),
        "error": error,
    })


@never_cache
@require_safe
def addition_page(request, addition_id):
    return render_addition(request, browser_addition(request, addition_id))


@never_cache
@require_POST
def send_email_code(request, addition_id):
    addition = browser_addition(request, addition_id)
    if addition.result or request.user.is_authenticated:
        return redirect("customer_accounts:addition", addition_id=addition.pk)
    config = login_config()
    if config is None:
        return render_addition(request, addition, error="Вход временно недоступен.")
    form = EmailCodeForm(request.POST)
    if not form.is_valid():
        return render_addition(request, addition, email_form=form)
    try:
        send_cart_code(addition.pk, channel=CodeChannel.EMAIL, recipient=form.cleaned_data["email"], config=config)
    except ValidationError as error:
        return render_addition(request, browser_addition(request, addition_id), error=error.messages[0])
    return redirect("customer_accounts:addition", addition_id=addition.pk)


@never_cache
@require_POST
@transaction.atomic
def confirm(request, addition_id):
    addition = browser_addition(request, addition_id, lock=True)
    if addition.result or request.user.is_authenticated:
        return redirect("customer_accounts:addition", addition_id=addition.pk)
    if addition.expires_at <= timezone.now() or not addition.channel:
        return render_addition(request, addition, error="Запросите новый код со страницы товара.")
    form = ConfirmCodeForm(request.POST)
    if not verified_challenge(addition):
        if not form.is_valid():
            return render_addition(request, addition, code_form=form)
        if not verify_code(
            request_id=addition.pk, intent_id=addition.pk, channel=addition.channel,
            recipient=addition.recipient, code=form.cleaned_data["code"],
        ):
            return render_addition(request, addition, error="Код неверный или больше не действует.")

    user = account_for(addition, register=False)
    if user:
        complete_addition(addition, user)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("customer_accounts:addition", addition_id=addition.pk)


@never_cache
@require_POST
@transaction.atomic
def register(request, addition_id):
    addition = browser_addition(request, addition_id, lock=True)
    if addition.result or request.user.is_authenticated:
        return redirect("customer_accounts:addition", addition_id=addition.pk)
    if addition.expires_at <= timezone.now() or not verified_challenge(addition):
        return render_addition(request, addition, error="Сначала подтвердите действующий код.")
    user = account_for(addition, register=True)
    complete_addition(addition, user)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("customer_accounts:addition", addition_id=addition.pk)


@csrf_exempt
@require_POST
def telegram_start(request):
    config = login_config()
    if not config or not config.telegram_enabled:
        raise Http404
    if not constant_time_compare(
        request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), config.telegram_webhook_secret,
    ):
        raise PermissionDenied
    try:
        message = json.loads(request.body)["message"]
        chat = message["chat"]
        command, token = message["text"].split(maxsplit=1)
        prefix, separator, identifier = token.partition("_")
        send_code = {"link": send_link_code, "alert": send_stock_alert_code}.get(prefix) if separator else send_cart_code
        if send_code is None:
            return HttpResponse()
        action_id = UUID(identifier if separator else token)
        if command not in {"/start", f"/start@{config.telegram_bot}"}:
            return HttpResponse()
        if chat["type"] != "private" or chat["id"] != message["from"]["id"]:
            return HttpResponse()
        send_code(action_id, channel=CodeChannel.TELEGRAM, recipient=str(chat["id"]), config=config)
    except (
        AttributeError, KeyError, TypeError, ValueError, ValidationError,
        CartAddition.DoesNotExist, AccountLink.DoesNotExist, StockAlertRequest.DoesNotExist,
    ):
        return HttpResponse()
    return HttpResponse()
