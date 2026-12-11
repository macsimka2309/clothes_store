from django.urls import path

from .legal import document


app_name = "legal"
urlpatterns = [
    path("offer/", document, {"template": "legal/offer.html"}, name="offer"),
    path("privacy/", document, {"template": "legal/privacy.html"}, name="privacy"),
    path("returns/", document, {"template": "legal/returns.html"}, name="returns"),
    path("seller/", document, {"template": "legal/seller.html"}, name="seller"),
]
