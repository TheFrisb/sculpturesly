import sys
from pathlib import Path

from decouple import Choices, Csv, config
from django.utils.csp import CSP

from common.money import two_decimal_currency

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config("DJANGO_SECRET_KEY")
DEBUG = config("DJANGO_DEBUG_ENABLED", cast=bool)
ALLOWED_HOSTS = config("DJANGO_ALLOWED_HOSTS", cast=Csv())
SITE_URL = config("SITE_URL", default="http://localhost:8000").rstrip("/")
SITE_IS_HTTPS = SITE_URL.startswith("https://")


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django.contrib.postgres",
    "django.contrib.sitemaps",
    "imagekit",
    "huey.contrib.djhuey",
    "accounts",
    "common",
    "catalog",
    "tagging",
    "suppliers",
    "cart",
    "orders",
    "shipping",
    "discovery",
    "quotes",
    "payments",
    "discounts",
    "mailer",
    "content",
    "newsletter",
    "reviews",
    "analytics",
    "notifications",
    "ai",
    "transfer",
    "shop",
    "checkout",
    "blog",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "common.middleware.RejectNullBytesMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "analytics.middleware.CampaignMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

DEBUG_TOOLBAR_ENABLED = (
    config("DJANGO_DEBUG_TOOLBAR_ENABLED", default=DEBUG, cast=bool)
    and "test" not in sys.argv
)

if DEBUG_TOOLBAR_ENABLED:
    INSTALLED_APPS.insert(6, "debug_toolbar")
    MIDDLEWARE.insert(
        MIDDLEWARE.index("analytics.middleware.CampaignMiddleware"),
        "debug_toolbar.middleware.DebugToolbarMiddleware",
    )
    INTERNAL_IPS = ["127.0.0.1"]
    DEBUG_TOOLBAR_CONFIG = {
        "SHOW_TOOLBAR_CALLBACK": "common.toolbar.show_toolbar",
    }

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.csp",
                "shop.context_processors.menu",
                "shop.context_processors.cart_summary",
                "shop.context_processors.site",
                "analytics.context_processors.analytics",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_COOKIE_SECURE = SITE_IS_HTTPS
CSRF_COOKIE_SECURE = SITE_IS_HTTPS
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if SITE_IS_HTTPS else None
SECURE_CSP_REPORT_ONLY = {
    "default-src": [CSP.SELF],
    "script-src": [
        CSP.SELF,
        CSP.NONCE,
        "https://challenges.cloudflare.com",
        "https://js.stripe.com",
        "https://*.js.stripe.com",
        "https://connect.facebook.net",
        "https://analytics.tiktok.com",
        "https://s.pinimg.com",
        "https://*.posthog.com",
    ],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    "img-src": [CSP.SELF, "data:", "https:"],
    "font-src": [CSP.SELF, "data:"],
    "connect-src": [CSP.SELF, "https:"],
    "frame-src": [
        "https://challenges.cloudflare.com",
        "https://js.stripe.com",
        "https://*.js.stripe.com",
        "https://hooks.stripe.com",
    ],
    "form-action": [CSP.SELF, "https://checkout.stripe.com"],
    "base-uri": [CSP.SELF],
    "object-src": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config("DJANGO_DB_NAME"),
        "USER": config("DJANGO_DB_USER"),
        "PASSWORD": config("DJANGO_DB_PASSWORD"),
        "HOST": config("DJANGO_DB_HOST"),
        "PORT": config("DJANGO_DB_PORT"),
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            "pool": {
                "min_size": config("DJANGO_DB_POOL_MIN_SIZE", cast=int),
                "max_size": config("DJANGO_DB_POOL_MAX_SIZE", cast=int),
                "timeout": config("DJANGO_DB_POOL_TIMEOUT", cast=int),
            },
            "connect_timeout": config("DJANGO_DB_CONNECT_TIMEOUT", cast=int),
            "application_name": config("DJANGO_DB_APP_NAME"),
        },
    }
}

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

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = ["accounts.backends.EmailOrUsernameBackend"]

LOGIN_URL = "accounts:sign-in"

PASSWORD_RESET_TIMEOUT = 60 * 60

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "collectstatic"
STATICFILES_DIRS = [BASE_DIR / "static_build"]

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
    },
}
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
IMAGEKIT_DEFAULT_CACHEFILE_STRATEGY = "imagekit.cachefiles.strategies.Optimistic"

STORE_CURRENCY = config("STORE_CURRENCY", default="EUR", cast=two_decimal_currency)
WELCOME_DISCOUNT_PERCENT = config("WELCOME_DISCOUNT_PERCENT", default=10, cast=int)
WELCOME_DISCOUNT_DAYS = config("WELCOME_DISCOUNT_DAYS", default=60, cast=int)
EMAIL_CONFIRMATION_TTL_HOURS = 48
EMAIL_LINK_COOLDOWN_MINUTES = 5
EMAIL_BODY_RETENTION_DAYS = 30
ORDER_UNPAID_TTL_HOURS = 3
ORDER_ABANDONED_GRACE_MINUTES = 15
PAYMENT_CHECKOUT_TTL_MINUTES = 60
PAYMENT_REFUSAL_WINDOW_MINUTES = 60
PAYMENT_REFUSAL_LIMIT = 5
PAYMENT_REFUSAL_ALERT = 10
PAYMENT_REFUSAL_ALERT_COOLDOWN_MINUTES = 60
GUEST_CART_RETENTION_DAYS = 30
QUOTE_ANSWER_DAYS = config("QUOTE_ANSWER_DAYS", default=2, cast=int)
QUOTE_VALID_DAYS = 14
QUOTE_REMINDER_DAYS = 3
QUOTE_MAX_DELAYS = 2
QUOTE_RETENTION_DAYS = 30
WEBHOOK_PAYLOAD_RETENTION_DAYS = 30
SUPPLIER_FEED_STALE_DAYS = 7
SUPPLIER_FEED_PARSERS = {"baakman": "suppliers.feeds.baakman.BaakmanParser"}

EMAIL_PROVIDER = config(
    "EMAIL_PROVIDER", default="mailer.providers.django_mail.DjangoMailProvider"
)
POSTMARK_SERVER_TOKEN = config("POSTMARK_SERVER_TOKEN", default="")
POSTMARK_MESSAGE_STREAM = config("POSTMARK_MESSAGE_STREAM", default="outbound")
POSTMARK_WEBHOOK_SECRET = config("POSTMARK_WEBHOOK_SECRET", default="")
EMAIL_BACKEND = config(
    "EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend"
)
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="webmaster@localhost")
STORE_INBOX_EMAIL = config("STORE_INBOX_EMAIL", default=DEFAULT_FROM_EMAIL)
CONTACT_PHONE = config("CONTACT_PHONE", default="")
CONTACT_EMAIL = config("CONTACT_EMAIL", default="")
NEW_ORDER_EMAIL = config("NEW_ORDER_EMAIL", default=STORE_INBOX_EMAIL)

PAYMENT_PROVIDER = config(
    "PAYMENT_PROVIDER", default="payments.providers.stripe.StripeProvider"
)
STRIPE_SECRET_KEY = config("STRIPE_SECRET_KEY", default="")
STRIPE_PUBLISHABLE_KEY = config("STRIPE_PUBLISHABLE_KEY", default="")
STRIPE_WEBHOOK_SECRET = config("STRIPE_WEBHOOK_SECRET", default="")

POSTHOG_ENABLED = config("POSTHOG_ENABLED", default=False, cast=bool)
POSTHOG_PROJECT_TOKEN = config("POSTHOG_PROJECT_TOKEN", default="")
POSTHOG_HOST = config("POSTHOG_HOST", default="https://eu.i.posthog.com").rstrip("/")
POSTHOG_UI_HOST = config("POSTHOG_UI_HOST", default="https://eu.posthog.com").rstrip(
    "/"
)

META_PIXEL_ENABLED = config("META_PIXEL_ENABLED", default=False, cast=bool)
META_PIXEL_ID = config("META_PIXEL_ID", default="")
META_ACCESS_TOKEN = config("META_ACCESS_TOKEN", default="")
META_TEST_EVENT_CODE = config("META_TEST_EVENT_CODE", default="")
TIKTOK_PIXEL_ENABLED = config("TIKTOK_PIXEL_ENABLED", default=False, cast=bool)
TIKTOK_PIXEL_ID = config("TIKTOK_PIXEL_ID", default="")
TIKTOK_ACCESS_TOKEN = config("TIKTOK_ACCESS_TOKEN", default="")
TIKTOK_TEST_EVENT_CODE = config("TIKTOK_TEST_EVENT_CODE", default="")
PINTEREST_TAG_ENABLED = config("PINTEREST_TAG_ENABLED", default=False, cast=bool)
PINTEREST_TAG_ID = config("PINTEREST_TAG_ID", default="")
PINTEREST_AD_ACCOUNT_ID = config("PINTEREST_AD_ACCOUNT_ID", default="")
PINTEREST_ACCESS_TOKEN = config("PINTEREST_ACCESS_TOKEN", default="")

DISCORD_WEBHOOK_URL = config("DISCORD_WEBHOOK_URL", default="")

TURNSTILE_SITE_KEY = config("TURNSTILE_SITE_KEY", default="")
TURNSTILE_SECRET_KEY = config("TURNSTILE_SECRET_KEY", default="")

UPSCALE_PROVIDER = config(
    "UPSCALE_PROVIDER", default="ai.providers.real_esrgan.RealEsrganProvider"
)
UPSCALE_LONG_EDGE = 2000

TEXT_PROVIDER = config(
    "TEXT_PROVIDER", default="ai.providers.anthropic.AnthropicProvider"
)
TEXT_MODEL = config("TEXT_MODEL", default="claude-opus-5-6")
TEXT_EFFORT = config("TEXT_EFFORT", default="low")
ANTHROPIC_API_KEY = config("ANTHROPIC_API_KEY", default="")

TRANSFER_TOKEN = config("TRANSFER_TOKEN", default="")
TRANSFER_REMOTE_URL = config("TRANSFER_REMOTE_URL", default="").rstrip("/")
TRANSFER_REMOTE_TOKEN = config("TRANSFER_REMOTE_TOKEN", default="")
TRANSFER_FEED_ROOT = BASE_DIR / "feed-uploads"
TRANSFER_SSH_HOST = config("TRANSFER_SSH_HOST", default="")
TRANSFER_SSH_PATH = config("TRANSFER_SSH_PATH", default="/home/sammy/ecommerce")

TASKS = {
    "default": {"BACKEND": "huey.contrib.djhuey.tasks_backend.HueyBackend"},
}

HUEY = {
    "huey_class": "huey.PriorityRedisExpireHuey",
    "immediate": config("TASKS_IMMEDIATE", default=DEBUG, cast=bool),
    "connection": {"url": config("REDIS_URL", default="redis://localhost:6379/0")},
    "consumer": {"workers": 4, "worker_type": "thread"},
}

LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

LOG_LEVEL = Choices(["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"], cast=str.upper)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "require_debug_true": {
            "()": "django.utils.log.RequireDebugTrue",
        },
    },
    "formatters": {
        "verbose": {
            "format": "{asctime} | {levelname:<8} | {name}:{funcName}:{lineno} | pid={process} | {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["require_debug_true"],
            "formatter": "verbose",
        },
        "file": {
            "class": "logging.handlers.WatchedFileHandler",
            "filename": LOG_DIR / "app.log",
            "encoding": "utf-8",
            "formatter": "verbose",
        },
        "errors_file": {
            "class": "logging.handlers.WatchedFileHandler",
            "filename": LOG_DIR / "errors.log",
            "encoding": "utf-8",
            "formatter": "verbose",
            "level": "ERROR",
        },
        "discord": {
            "class": "notifications.handlers.DiscordHandler",
            "level": "ERROR",
        },
        "null": {
            "class": "logging.NullHandler",
        },
    },
    "root": {
        "handlers": ["console", "file", "errors_file", "discord"],
        "level": config("DJANGO_APP_LOG_LEVEL", default="INFO", cast=LOG_LEVEL),
    },
    "loggers": {
        "django": {
            "handlers": [],
            "level": config(
                "DJANGO_FRAMEWORK_LOG_LEVEL", default="INFO", cast=LOG_LEVEL
            ),
            "propagate": True,
        },
        "django.db.backends": {
            "level": "WARNING",
        },
        "django.server": {
            "handlers": ["console"],
            "propagate": False,
        },
        "django.tasks": {
            "handlers": ["null"],
            "propagate": False,
        },
        "huey": {
            "handlers": ["null"],
            "level": "WARNING",
        },
        "huey.consumer": {
            "level": "INFO",
        },
        "httpx2": {
            "level": "WARNING",
        },
        "django.security.DisallowedHost": {
            "handlers": ["null"],
            "propagate": False,
        },
    },
}
