from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .cart import customer_user
from .flow import FLOW_LIFETIME, browser_id, login_config
from .forms import ConfirmCodeForm, EmailCodeForm
from .linking import complete_link, link_code_id, link_proof, send_link_code
from .models import AccountLink, CodeChannel, DeliveryStatus
from .verification import verify_code


def buyer(request):
    user = customer_user(request.user)
    if user is None:
        raise PermissionDenied
    return user


def browser_link(request, link_id):
    return get_object_or_404(AccountLink, pk=link_id, user=buyer(request), browser_id=browser_id(request))


@never_cache
@require_safe
def account(request):
    identities = buyer(request).customer_identities.order_by("channel")
    return render(request, "customer_accounts/account.html", {"identities": identities})


@never_cache
@require_POST
def start_link(request):
    user = buyer(request)
    identities = list(user.customer_identities.all())
    if len(identities) != 1:
        return redirect("customer_accounts:account")
    primary = identities[0]
    link = AccountLink.objects.create(
        id=uuid4(), browser_id=browser_id(request, create=True), user=user,
        primary_channel=primary.channel, primary_recipient=primary.recipient,
        expires_at=timezone.now() + FLOW_LIFETIME,
    )
    return redirect("customer_accounts:link", link_id=link.pk)


def link_page_response(request, link, error=""):
    config = login_config()
    now = timezone.now()
    proofs = {channel: link_proof(link, channel) for channel in CodeChannel.values}
    secondary = proofs[link.secondary_channel]
    other_verified = bool(secondary and secondary.verified_at and secondary.expires_at > now)
    primary_needed = other_verified and link.source_id is not None
    channels = [link.secondary_channel]
    if primary_needed:
        channels.append(link.primary_channel)
    steps = []
    for channel in channels:
        proof = proofs[channel]
        steps.append({
            "channel": channel,
            "label": CodeChannel(channel).label,
            "verified": bool(proof and proof.verified_at and proof.expires_at > now),
            "can_verify": bool(
                proof and proof.expires_at > now and proof.attempts_left
                and proof.delivery_status in {DeliveryStatus.ACCEPTED, DeliveryStatus.UNKNOWN}
            ),
            "code_unavailable": bool(
                proof and (proof.expires_at <= now or not proof.attempts_left
                           or proof.delivery_status == DeliveryStatus.REJECTED)
            ),
            "needs_email": channel == CodeChannel.EMAIL and not link.recipient_for(channel),
            "telegram_link": (
                f"https://t.me/{config.telegram_bot}?start=link_{link.pk.hex}"
                if channel == CodeChannel.TELEGRAM and config and config.telegram_enabled else ""
            ),
        })
    return render(request, "customer_accounts/link.html", {
        "link": link, "steps": steps, "expired": link.expires_at <= now,
        "available": config is not None, "email_form": EmailCodeForm(), "code_form": ConfirmCodeForm(),
        "can_finish": all(step["verified"] for step in steps),
        "show_merge": primary_needed, "error": error,
    })


@never_cache
@require_safe
def link_page(request, link_id):
    return link_page_response(request, browser_link(request, link_id))


@never_cache
@require_POST
def send_link_email(request, link_id):
    link = browser_link(request, link_id)
    config = login_config()
    if not config:
        return link_page_response(request, link, "Отправка кодов временно недоступна.")
    email = link.recipient_for(CodeChannel.EMAIL)
    if not email:
        form = EmailCodeForm(request.POST)
        if not form.is_valid():
            return link_page_response(request, link, "Укажите корректный email.")
        email = form.cleaned_data["email"]
    try:
        send_link_code(link.pk, channel=CodeChannel.EMAIL, recipient=email, config=config)
    except ValidationError as error:
        return link_page_response(request, link, error.messages[0])
    return redirect("customer_accounts:link", link_id=link.pk)


@never_cache
@require_POST
def confirm_link_channel(request, link_id, channel):
    link = browser_link(request, link_id)
    if channel not in CodeChannel.values or link.completed_at or link.expires_at <= timezone.now():
        raise PermissionDenied
    form = ConfirmCodeForm(request.POST)
    recipient = link.recipient_for(channel)
    proof = link_proof(link, channel)
    if proof and proof.verified_at and proof.expires_at > timezone.now():
        return redirect("customer_accounts:link", link_id=link.pk)
    if not recipient or not form.is_valid() or not verify_code(
        request_id=link_code_id(link, channel), intent_id=link.pk,
        channel=channel, recipient=recipient, code=form.cleaned_data["code"],
    ):
        return link_page_response(request, link, "Код неверный или больше не действует.")
    return redirect("customer_accounts:link", link_id=link.pk)


@never_cache
@require_POST
def finish_link(request, link_id):
    link = browser_link(request, link_id)
    try:
        complete_link(link.pk, request.user)
    except ValidationError as error:
        return link_page_response(request, link, error.messages[0])
    return redirect("customer_accounts:link", link_id=link.pk)
