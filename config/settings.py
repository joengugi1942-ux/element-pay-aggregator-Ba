import os
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "local-development-key-change-before-deploy")
DEBUG = os.getenv("DJANGO_DEBUG", "false").lower() == "true"
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "payments",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "payments.cors.FrontendCorsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = []
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "Africa/Nairobi"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

SMTP_SERVER = os.getenv("SMTP_SERVER", "mail.smtp2go.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "2525"))
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SENDER_EMAIL = os.getenv("SENDER_EMAIL", "")
SMTP_TIMEOUT = int(os.getenv("SMTP_TIMEOUT", "15"))
SMTP_START_TLS = os.getenv("SMTP_START_TLS", "true").lower() == "true"
AUTH_EMAIL_OTP_TTL_MINUTES = int(os.getenv("AUTH_EMAIL_OTP_TTL_MINUTES", "10"))
AUTH_EMAIL_OTP_RESEND_SECONDS = int(os.getenv("AUTH_EMAIL_OTP_RESEND_SECONDS", "60"))
AUTH_EMAIL_OTP_MAX_ATTEMPTS = int(os.getenv("AUTH_EMAIL_OTP_MAX_ATTEMPTS", "5"))
AUTH_ACCESS_TOKEN_TTL_DAYS = int(os.getenv("AUTH_ACCESS_TOKEN_TTL_DAYS", "30"))

ELEMENTPAY_API_KEY = os.getenv("ELEMENTPAY_API_KEY", "")
ELEMENTPAY_FRONTEND_ORIGIN = os.getenv("ELEMENTPAY_FRONTEND_ORIGIN", "")
MPESA_MODE = os.getenv("MPESA_MODE", "mock").lower()
MPESA_BASE_URL = os.getenv(
    "MPESA_BASE_URL",
    "https://sandbox.safaricom.co.ke",
).rstrip("/")
MPESA_CONSUMER_KEY = os.getenv("MPESA_CONSUMER_KEY", "")
MPESA_CONSUMER_SECRET = os.getenv("MPESA_CONSUMER_SECRET", "")
MPESA_SHORTCODE = os.getenv("MPESA_SHORTCODE", "")
MPESA_PASSKEY = os.getenv("MPESA_PASSKEY", "")
MPESA_INITIATOR_NAME = os.getenv("MPESA_INITIATOR_NAME", "")
MPESA_INITIATOR_PASSWORD = os.getenv("MPESA_INITIATOR_PASSWORD", "")
MPESA_CERTIFICATE_PATH = os.getenv("MPESA_CERTIFICATE_PATH", "")
MPESA_CALLBACK_BASE_URL = os.getenv("MPESA_CALLBACK_BASE_URL", "").rstrip("/")
MPESA_QUEUE_TIMEOUT_URL = os.getenv("MPESA_QUEUE_TIMEOUT_URL", "")
MPESA_CALLBACK_TOKEN = os.getenv("MPESA_CALLBACK_TOKEN", "")
ENABLE_OFFRAMP = os.getenv("ENABLE_OFFRAMP", "false").lower() == "true"
