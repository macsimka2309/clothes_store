from uuid import uuid5

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .flow import limit_code_send
from .models import AccountLink, CartLine, CustomerIdentity, VerificationCode
from .verification import issue_code, normalize_recipient, recipient_digest


def link_code_id(link, channel):
    return uuid5(link.pk, str(channel))


def link_proof(link, channel):
    recipient = link.recipient_for(channel)
    if not recipient:
        return None
    return VerificationCode.objects.filter(
        pk=link_code_id(link, channel), intent_id=link.pk, channel=channel,
        recipient_digest=recipient_digest(channel, recipient),
    ).first()


def send_link_code(link_id, *, channel, recipient, config):
    recipient = normalize_recipient(channel, recipient)
    with transaction.atomic(durable=True):
        link = AccountLink.objects.select_for_update().get(pk=link_id)
        now = timezone.now()
        if link.completed_at or link.expires_at <= now:
            raise ValidationError("Начните новую операцию привязки.")
        stored = link.recipient_for(channel)
        if stored and recipient != stored:
            raise ValidationError("Используйте тот же адрес или личный чат, который выбран для этой операции.")
        if not stored:
            link.secondary_recipient = recipient
            link.source_id = CustomerIdentity.objects.filter(
                channel=channel, recipient=recipient,
            ).values_list("user_id", flat=True).first()
            link.save(update_fields=["secondary_recipient", "source"])
        # One reserved delivery per channel, including overlapping requests before transport starts.
        if not getattr(link, f"{channel}_requested"):
            limit_code_send(f"{link.browser_id}:{channel}", channel, recipient, now, config.resend_delay)
            setattr(link, f"{channel}_requested", True)
            link.save(update_fields=[f"{channel}_requested"])
    return issue_code(
        request_id=link_code_id(link, channel), intent_id=link.pk, channel=channel,
        recipient=recipient, policy=config.policy, delivery=config.delivery,
    )


@transaction.atomic
def complete_link(link_id, user):
    link = AccountLink.objects.select_for_update().get(pk=link_id, user=user)
    if link.completed_at:
        return link
    now = timezone.now()
    if link.expires_at <= now:
        raise ValidationError("Запрос истёк. Начните новую операцию привязки.")

    required = [link.secondary_channel]
    if link.source_id:
        required.append(link.primary_channel)
    for channel in required:
        proof = link_proof(link, channel)
        if proof is None or proof.verified_at is None or proof.expires_at <= now:
            raise ValidationError("Подтвердите все необходимые каналы для этой операции.")

    users = {
        row.pk: row
        for row in get_user_model().objects.select_for_update(no_key=True)
        .filter(pk__in=[link.user_id, link.source_id]).order_by("pk")
    }
    if any(not row.is_active or row.is_staff or row.is_superuser for row in users.values()):
        raise ValidationError("Состав кабинетов изменился. Начните новую операцию привязки.")

    identities = CustomerIdentity.objects.filter(user_id__in=users)
    if not identities.filter(
        user=user, channel=link.primary_channel, recipient=link.primary_recipient,
    ).exists() or identities.filter(user=user, channel=link.secondary_channel).exists():
        raise ValidationError("Каналы кабинета изменились. Начните новую операцию привязки.")
    secondary = CustomerIdentity.objects.filter(
        recipient=link.secondary_recipient, channel=link.secondary_channel,
    ).first()
    if (secondary.user_id if secondary else None) != link.source_id:
        raise ValidationError("Владелец канала изменился. Начните новую операцию привязки.")

    if secondary:
        if identities.filter(user_id=link.source_id).count() != 1:
            raise ValidationError("Каналы второго кабинета изменились. Начните новую операцию привязки.")
        secondary.user = user
        secondary.save(update_fields=["user"])
        merge_cart(user, link.source_id)
        source = users[link.source_id]
        source.is_active = False
        source.save(update_fields=["is_active"])
    else:
        try:
            with transaction.atomic():
                CustomerIdentity.objects.create(
                    user=user, channel=link.secondary_channel, recipient=link.secondary_recipient,
                )
        except IntegrityError as error:
            raise ValidationError("Канал изменился. Начните новую операцию привязки.") from error
    link.completed_at = now
    link.primary_recipient = ""
    link.secondary_recipient = ""
    link.save(update_fields=["completed_at", "primary_recipient", "secondary_recipient"])
    return link


def merge_cart(user, source_id):
    destination = {line.variant_id: line for line in CartLine.objects.filter(user=user)}
    for line in CartLine.objects.filter(user_id=source_id).order_by("pk"):
        target = destination.get(line.variant_id)
        if target:
            target.quantity += line.quantity
            target.save(update_fields=["quantity"])
            line.delete()
        else:
            line.user = user
            line.save(update_fields=["user"])


def history_account_ids(user):
    """Include original owners when reading orders from a merged account."""
    return [user.pk, *AccountLink.objects.filter(
        user=user, completed_at__isnull=False, source__isnull=False,
    ).values_list("source_id", flat=True)]
