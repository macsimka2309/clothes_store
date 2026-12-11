from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone

from catalog.models import Color, Variant

from .models import AdditionResult, CartAddition, CartLine, CustomerIdentity, VerificationCode
from .verification import recipient_digest


def customer_user(user):
    if user.is_authenticated and user.is_active and not user.is_staff and not user.is_superuser:
        if user.customer_identities.exists():
            return user
    return None


def public_variants():
    return Variant.objects.filter(color__in=Color.objects.public(), size__cut_id=F("color__product__cut_id"))


def get_addition(*, addition_id, browser_id, user, lock=False):
    queryset = CartAddition.objects.select_related("variant__color__product", "variant__size")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    addition = get_object_or_404(queryset, pk=addition_id, browser_id=browser_id)
    if addition.user_id is not None and addition.user_id != user.pk:
        raise PermissionDenied
    return addition


def verified_challenge(addition):
    if not addition.channel or not addition.recipient:
        return False
    return VerificationCode.objects.filter(
        pk=addition.pk, intent_id=addition.pk, channel=addition.channel,
        recipient_digest=recipient_digest(addition.channel, addition.recipient),
        verified_at__isnull=False, expires_at__gt=timezone.now(),
    ).exists()


def account_for(addition, *, register):
    identities = CustomerIdentity.objects.filter(channel=addition.channel, recipient=addition.recipient)
    identity = identities.select_related("user").first()
    if identity is None and register:
        try:
            with transaction.atomic():
                user = get_user_model().objects.create_user(username=f"customer-{uuid4().hex}")
                identity = CustomerIdentity.objects.create(
                    user=user, channel=addition.channel, recipient=addition.recipient,
                )
        except IntegrityError:
            identity = identities.select_related("user").first()
            if identity is None:
                raise
    if identity is None:
        return None
    if not identity.user.is_active or identity.user.is_staff or identity.user.is_superuser:
        raise PermissionDenied
    return identity.user


@transaction.atomic
def complete_addition(addition, user):
    addition = CartAddition.objects.select_for_update().get(pk=addition.pk)
    if addition.user_id is not None and addition.user_id != user.pk:
        raise PermissionDenied
    if addition.result:
        return addition
    if addition.expires_at <= timezone.now():
        return addition

    lock_customer(user)
    variant = Variant.objects.select_for_update(no_key=True).get(pk=addition.variant_id)
    if not public_variants().filter(pk=variant.pk).exists():
        result = AdditionResult.UNAVAILABLE
    else:
        available = variant.available_stock
        line = CartLine.objects.filter(user=user, variant=variant).first()
        if available == 0:
            result = AdditionResult.SOLD_OUT
        elif line is not None and line.quantity >= available:
            result = AdditionResult.LIMIT
        else:
            if line is None:
                CartLine.objects.create(user=user, variant=variant, quantity=1)
            else:
                line.quantity += 1
                line.save(update_fields=["quantity"])
            result = AdditionResult.ADDED
    addition.user = user
    addition.result = result
    addition.recipient = ""
    addition.save(update_fields=["user", "result", "recipient"])
    return addition


def lock_customer(user):
    locked = get_user_model().objects.select_for_update(no_key=True).get(pk=user.pk)
    if not locked.is_active or locked.is_staff or locked.is_superuser:
        raise PermissionDenied
