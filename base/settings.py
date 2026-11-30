import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from base.contact_config import (
    DEVELOPMENT_CONTACT_PROXY_SECRET,
    parse_boolean_setting,
    validate_contact_proxy_secret,
    validate_production_email_configuration,
)
from base.env import config


BASE_DIR = Path(__file__).resolve().parent.parent


def csv_setting(name: str, default: str = "") -> list[str]:
    """Read a comma-separated environment variable into a clean list."""
    raw_value = config(name, default=default)
    return [item.strip() for item in str(raw_value).split(",") if item.strip()]


DEBUG = config("DEBUG_SETTING", default=False, cast=bool)

SECRET_KEY = config("DJANGO_SECRET_KEY", default="")
if not SECRET_KEY or str(SECRET_KEY).startswith("REPLACE_"):
    if DEBUG:
        SECRET_KEY = "unsafe-development-key-only"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be configured for production deployments."
        )

ALLOWED_HOSTS = csv_setting(
    "DJANGO_ALLOWED_HOSTS",
    default="localhost,127.0.0.1,.ondigitalocean.app",
)

# DigitalOcean exposes the primary app domain through APP_DOMAIN.
app_domain = os.getenv("APP_DOMAIN", "").strip()
if app_domain and app_domain not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(app_domain)


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "nested_admin",
    "rest_framework",
    "accounts",
    "cart",
    "builder.apps.BuilderConfig",
    "orders.apps.OrdersConfig",
    "storages",
    "store",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "cart.middleware.CartNoStoreMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "base.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "store.views.categories",
            ],
        },
    },
]

WSGI_APPLICATION = "base.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# Override the local SQLite database when DATABASE_URL is configured.
from .db import *  # noqa: E402,F403


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Europe/London"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles-cdn"

# Development keeps uploaded media on local disk. cdn.conf replaces this entire
# mapping when DEBUG is off, so both aliases are defined there as well.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Uploaded product/category media is stored in DigitalOcean Spaces in production.
if not DEBUG:
    from cdn.conf import *  # noqa: E402,F403

SITE_URL = config(
    "SITE_URL",
    default=os.getenv("APP_URL", "http://127.0.0.1:8000"),
).rstrip("/")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# HTTP_AUTHORIZATION and HTTP_COOKIE do not match Django's default sensitive-key
# list, and cookie values are printed separately from request META.
DEFAULT_EXCEPTION_REPORTER_FILTER = "cart.credential_reporting.CartExceptionReporterFilter"
DEFAULT_EXCEPTION_REPORTER = "cart.credential_reporting.CartExceptionReporter"

# Empty by default. Cart data routes fail closed until this is a 64-character
# lowercase hex value. Catalogue, health and admin routes do not read it.
CART_APP_CREDENTIAL = config("CART_APP_CREDENTIAL", default="")

# Empty by default. Counter key helpers reject it when called. Cart routes do
# not read it until enforcement is enabled. It is not the application credential.
CART_RATE_LIMIT_HMAC_KEY = config("CART_RATE_LIMIT_HMAC_KEY", default="")

# Disabled by default. A string such as "false" must not enable enforcement.
CART_RATE_LIMIT_ENABLED = config("CART_RATE_LIMIT_ENABLED", default=False, cast=bool)

# Empty until production quotas are approved. Cart routes parse this only
# when enforcement is enabled. It stays the three cart scopes. Request
# parameters cannot supply it.
CART_RATE_LIMIT_POLICIES = config("CART_RATE_LIMIT_POLICIES", default="")

# Empty until production quotas are approved. POST /api/cart/budget/ parses
# this only when enforcement is enabled. Ordinary cart routes do not read it.
CART_FRONTEND_RATE_LIMIT_POLICIES = config(
    "CART_FRONTEND_RATE_LIMIT_POLICIES",
    default="",
)

CORS_ALLOW_CREDENTIALS = True
CORS_ALLOWED_ORIGINS = csv_setting(
    "CORS_ALLOWED_ORIGINS",
    default=(
        "http://localhost:3000,"
        "https://phoenixvanz.com,"
        "https://www.phoenixvanz.com"
    ),
)
CORS_ALLOWED_ORIGIN_REGEXES = [r"^https://[-a-z0-9]+\.ondigitalocean\.app$"]

CSRF_TRUSTED_ORIGINS = csv_setting(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    default=(
        "https://phoenixvanz.com,"
        "https://www.phoenixvanz.com,"
        "https://api.phoenixvanz.com,"
        "https://dev.phoenixvanz.com"
    ),
)

# App Platform terminates TLS before forwarding requests to Django.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

EMAIL_BACKEND = config(
    "EMAIL_BACKEND",
    default=(
        "django.core.mail.backends.console.EmailBackend"
        if DEBUG
        else ""
    ),
)
EMAIL_HOST = config("EMAIL_HOST", default="localhost" if DEBUG else "")
EMAIL_PORT = config("EMAIL_PORT", default=587, cast=int)
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
EMAIL_USE_SSL = config("EMAIL_USE_SSL", default=False, cast=bool)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
DEFAULT_FROM_EMAIL = config(
    "DEFAULT_FROM_EMAIL",
    default="webmaster@localhost" if DEBUG else "",
)
CONTACT_RECIPIENT_EMAIL = config("CONTACT_RECIPIENT_EMAIL", default="")
_contact_email_enabled = config("CONTACT_EMAIL_ENABLED", default=None)
if _contact_email_enabled is None or (
    isinstance(_contact_email_enabled, str) and not _contact_email_enabled.strip()
):
    CONTACT_EMAIL_ENABLED = True
else:
    CONTACT_EMAIL_ENABLED = parse_boolean_setting(
        _contact_email_enabled,
        setting_name="CONTACT_EMAIL_ENABLED",
    )
CONTACT_PROXY_SECRET = config(
    "CONTACT_PROXY_SECRET",
    default=DEVELOPMENT_CONTACT_PROXY_SECRET if DEBUG else "",
)

validate_contact_proxy_secret(debug=DEBUG, secret=CONTACT_PROXY_SECRET)
validate_production_email_configuration(
    debug=DEBUG,
    email_backend=EMAIL_BACKEND,
    email_host=EMAIL_HOST,
    email_port=EMAIL_PORT,
    email_use_tls=EMAIL_USE_TLS,
    email_use_ssl=EMAIL_USE_SSL,
    email_host_user=EMAIL_HOST_USER,
    email_host_password=EMAIL_HOST_PASSWORD,
    default_from_email=DEFAULT_FROM_EMAIL,
    contact_recipient_email=CONTACT_RECIPIENT_EMAIL,
    contact_email_enabled=CONTACT_EMAIL_ENABLED,
)
