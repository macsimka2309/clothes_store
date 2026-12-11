from django.core.exceptions import ValidationError
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from catalog.views import color_url

from .cart import public_variants
from .flow import FLOW_LIFETIME, browser_id, login_config
from .forms import ConfirmCodeForm, EmailCodeForm
from .models import CodeChannel, DeliveryStatus, StockAlert, StockAlertRequest, VerificationCode
from .stock_alerts import confirm_stock_alert, send_stock_alert_code


def alert_page(request, variant, *, intent=None, email_form=None, code_form=None, error=""):
    config = login_config()
    proof = VerificationCode.objects.filter(pk=intent.pk).first() if intent and not intent.completed_at else None
    alert = StockAlert.objects.active().filter(pk=intent.alert_id).first() if intent and intent.alert_id else None
    now = timezone.now()
    expired = bool((intent and intent.expires_at <= now) or (proof and proof.expires_at <= now))
    can_verify = bool(
        proof and not expired and proof.attempts_left
        and proof.delivery_status in {DeliveryStatus.ACCEPTED, DeliveryStatus.UNKNOWN}
    )
    telegram_url = ""
    if intent and intent.channel == CodeChannel.TELEGRAM and not proof and config and config.telegram_enabled:
        telegram_url = f"https://t.me/{config.telegram_bot}?start=alert_{intent.pk.hex}"
    return render(request, "customer_accounts/stock_alert.html", {
        "variant": variant,
        "product_url": color_url(variant.color.product, variant.color, variant.size.code),
        "intent": intent,
        "alert": alert,
        "can_verify": can_verify,
        "telegram_url": telegram_url,
        "telegram_enabled": bool(config and config.telegram_enabled),
        "available": config is not None,
        "expired": expired,
        "error": error,
        "email_form": email_form if email_form is not None else EmailCodeForm(),
        "code_form": code_form if code_form is not None else ConfirmCodeForm(),
    })


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def start(request, variant_id):
    variant = get_object_or_404(public_variants().select_related("color__product", "size"), pk=variant_id)
    if variant.available_stock > 0:
        return redirect(color_url(variant.color.product, variant.color, variant.size.code))
    if request.method != "POST":
        return alert_page(request, variant)

    channel = request.POST.get("channel")
    if channel not in CodeChannel.values:
        return HttpResponseBadRequest("Выберите канал уведомления.")
    config = login_config()
    if not config or (channel == CodeChannel.TELEGRAM and not config.telegram_enabled):
        return alert_page(request, variant, error="Выбранный канал временно недоступен.")
    email_form = EmailCodeForm(request.POST) if channel == CodeChannel.EMAIL else None
    if email_form is not None and not email_form.is_valid():
        return alert_page(request, variant, email_form=email_form)
    intent = StockAlertRequest.objects.create(
        browser_id=browser_id(request, create=True), variant=variant, channel=channel,
        expires_at=timezone.now() + FLOW_LIFETIME,
    )
    if email_form is not None:
        try:
            send_stock_alert_code(intent.pk, channel=channel, recipient=email_form.cleaned_data["email"], config=config)
        except ValidationError as error:
            intent.delete()
            return alert_page(request, variant, email_form=email_form, error=error.messages[0])
    return redirect("customer_accounts:stock_alert_request", request_id=intent.pk)


def browser_intent(request, request_id):
    return get_object_or_404(
        StockAlertRequest.objects.select_related("variant__color__product", "variant__size"),
        pk=request_id, browser_id=browser_id(request),
    )


@never_cache
@require_http_methods(["GET", "HEAD"])
def request_page(request, request_id):
    intent = browser_intent(request, request_id)
    return alert_page(request, intent.variant, intent=intent)


@never_cache
@require_POST
def confirm(request, request_id):
    intent = browser_intent(request, request_id)
    if intent.completed_at:
        return redirect("customer_accounts:stock_alert_request", request_id=request_id)
    form = ConfirmCodeForm(request.POST)
    if form.is_valid():
        try:
            completed = confirm_stock_alert(intent.pk, intent.browser_id, form.cleaned_data["code"])
        except StockAlertRequest.DoesNotExist:
            completed = False
        if completed:
            return redirect("customer_accounts:stock_alert_request", request_id=request_id)
    return alert_page(
        request, intent.variant, intent=intent, code_form=form, error="Код неверный или больше не действует.",
    )


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def unsubscribe(request, alert_id):
    alerts = StockAlert.objects.active().filter(pk=alert_id)
    if request.method == "POST":
        alerts.delete()
        return redirect("customer_accounts:stock_alert_unsubscribe", alert_id=alert_id)
    alert = alerts.select_related("variant__color__product", "variant__size").first()
    return render(request, "customer_accounts/stock_alert_unsubscribe.html", {"alert": alert})
