import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from .models import AuthToken, EmailVerificationCode
from .services.smtp2go import SMTP2GOServiceError, send_email


class EmailDeliveryError(Exception):
    pass


def create_access_token(user):
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    expires_at = timezone.now() + timedelta(days=settings.AUTH_ACCESS_TOKEN_TTL_DAYS)
    AuthToken.objects.create(
        user=user,
        token_digest=digest,
        expires_at=expires_at,
    )
    return token, expires_at


def authenticate_access_token(token):
    if not token:
        return None, None
    digest = hashlib.sha256(token.encode()).hexdigest()
    auth_token = (
        AuthToken.objects.select_related("user")
        .filter(token_digest=digest, expires_at__gt=timezone.now(), user__is_active=True)
        .first()
    )
    if auth_token is None:
        return None, None
    return auth_token.user, auth_token


def issue_email_verification_code(user):
    now = timezone.now()
    verification, _ = EmailVerificationCode.objects.get_or_create(
        user=user,
        defaults={
            "code_hash": "",
            "expires_at": now,
            "last_sent_at": now - timedelta(seconds=settings.AUTH_EMAIL_OTP_RESEND_SECONDS),
        },
    )
    seconds_since_send = (now - verification.last_sent_at).total_seconds()
    if seconds_since_send < settings.AUTH_EMAIL_OTP_RESEND_SECONDS:
        return False

    code = f"{secrets.randbelow(1_000_000):06d}"
    verification.code_hash = make_password(code)
    verification.expires_at = now + timedelta(minutes=settings.AUTH_EMAIL_OTP_TTL_MINUTES)
    verification.last_sent_at = now
    verification.attempt_count = 0
    verification.save(
        update_fields=["code_hash", "expires_at", "last_sent_at", "attempt_count"]
    )

    try:
        send_email(
            to_email=user.email,
            subject="Your ElementPay verification code",
            text_body=(
                f"Your ElementPay email verification code is {code}. "
                f"It expires in {settings.AUTH_EMAIL_OTP_TTL_MINUTES} minutes."
            ),
        )
    except SMTP2GOServiceError as exc:
        raise EmailDeliveryError("Could not send verification email.") from exc
    return True


def verify_email_code(verification, submitted_code):
    now = timezone.now()
    if verification.expires_at <= now:
        return "expired"
    if verification.attempt_count >= settings.AUTH_EMAIL_OTP_MAX_ATTEMPTS:
        return "locked"
    if not check_password(submitted_code, verification.code_hash):
        verification.attempt_count += 1
        verification.save(update_fields=["attempt_count"])
        if verification.attempt_count >= settings.AUTH_EMAIL_OTP_MAX_ATTEMPTS:
            return "locked"
        return "invalid"
    return "valid"
