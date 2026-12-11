from django.conf import settings
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe


def seller_details():
    return {
        "seller_name": settings.STORE_SELLER_NAME,
        "seller_ogrnip": settings.STORE_SELLER_OGRNIP,
        "seller_address": settings.STORE_SELLER_ADDRESS,
        "return_address": settings.STORE_RETURN_ADDRESS,
        "support_email": settings.STORE_SUPPORT_EMAIL,
    }


@never_cache
@require_safe
def document(request, *, template):
    return render(request, template, seller_details())
