import re
from datetime import timedelta


SOURCE_COOKIE = "store_source"
SOURCE_WINDOW = timedelta(days=30)
SOURCE_SALT = "customer_accounts.attribution"
SOURCE_PATTERN = re.compile(r"[\w.-]{1,100}")


def order_source(request):
    source = request.get_signed_cookie(SOURCE_COOKIE, "", salt=SOURCE_SALT, max_age=SOURCE_WINDOW)
    return source if SOURCE_PATTERN.fullmatch(source) else ""


def capture_order_source(get_response):
    def middleware(request):
        response = get_response(request)
        route = request.resolver_match
        if (
            request.method == "GET" and response.status_code == 200 and route
            and route.namespace in {"catalog", "legal", "customer_accounts"}
            and response.get("Content-Type", "").startswith("text/html")
        ):
            source = request.GET.get("ref", "")
            if SOURCE_PATTERN.fullmatch(source):
                response.set_signed_cookie(
                    SOURCE_COOKIE, source, salt=SOURCE_SALT, max_age=int(SOURCE_WINDOW.total_seconds()),
                    secure=True, httponly=True, samesite="Lax",
                )
        return response

    return middleware
