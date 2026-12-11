import os
from pathlib import Path


SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = os.environ.get(
    "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1"
).split(",")

ROOT_URLCONF = "storefront.urls"
WSGI_APPLICATION = "storefront.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.messages",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "catalog",
    "customer_accounts",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "customer_accounts.attribution.capture_order_source",
]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "customer_accounts.views.cart_indicator",
            ],
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("STORE_DB_NAME", "clothes_store"),
        "USER": os.environ.get("STORE_DB_USER", "clothes_store"),
        "HOST": os.environ.get("STORE_DB_SOCKET", "/run/postgresql"),
        "PORT": os.environ.get("STORE_DB_PORT", "5432"),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ru"
TIME_ZONE = "Europe/Moscow"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
STORE_SELLER_NAME = os.environ.get("STORE_SELLER_NAME", "")
STORE_SELLER_OGRNIP = os.environ.get("STORE_SELLER_OGRNIP", "")
STORE_SELLER_ADDRESS = os.environ.get("STORE_SELLER_ADDRESS", "")
STORE_RETURN_ADDRESS = os.environ.get("STORE_RETURN_ADDRESS", "")
STORE_SUPPORT_EMAIL = os.environ.get("STORE_SUPPORT_EMAIL", "")
CUSTOMER_LOGIN_FACTORY = os.environ.get("STORE_CUSTOMER_LOGIN_FACTORY", "")
STORE_PUBLIC_URL = os.environ.get("STORE_PUBLIC_URL", "").rstrip("/")
CDEK_MAP_KEY = os.environ.get("STORE_CDEK_MAP_KEY", "")
CDEK_WIDGET_SERVICE_URL = os.environ.get("STORE_CDEK_WIDGET_SERVICE_URL", "")
CDEK_SENDER_CITY_CODE = int(os.environ.get("STORE_CDEK_SENDER_CITY_CODE") or "0")
STATIC_URL = "/static/"
STATIC_ROOT = Path(__file__).resolve().parent.parent / "staticfiles"
MEDIA_ROOT = os.environ.get(
    "STORE_MEDIA_ROOT", Path(__file__).resolve().parent.parent / "media",
)
