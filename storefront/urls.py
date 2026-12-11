from django.contrib import admin
from django.db import OperationalError, connection
from django.http import JsonResponse
from django.urls import include, path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe


@require_safe
@never_cache
def readiness(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except OperationalError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("healthz/", readiness, name="readiness"),
    path("documents/", include("catalog.legal_urls")),
    path("", include("customer_accounts.urls")),
    path("", include("catalog.urls")),
]
