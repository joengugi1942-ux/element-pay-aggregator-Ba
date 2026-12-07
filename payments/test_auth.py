import hashlib
import json
import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .auth_tokens import create_access_token
from .models import AuthToken, EmailVerificationCode, PaymentOrder
from .services.smtp2go import SMTP2GOServiceError


@override_settings(
    AUTH_EMAIL_OTP_RESEND_SECONDS=60,
    AUTH_EMAIL_OTP_MAX_ATTEMPTS=2,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class AccountAuthTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.email = "customer@example.com"
        self.password = "a-Strong-Unique-Password-2026!"
        self.sent_emails = []
        email_patch = patch(
            "payments.auth_tokens.send_email",
            side_effect=self.capture_email,
        )
        email_patch.start()
        self.addCleanup(email_patch.stop)

    def capture_email(self, **kwargs):
        self.sent_emails.append(kwargs)
        return True

    def post_json(self, path, body, **headers):
        return self.client.post(
            path,
            data=json.dumps(body),
            content_type="application/json",
            **headers,
        )

    def register(self, email=None):
        return self.post_json(
            "/api/v1/auth/register/",
            {"email": email or self.email, "password": self.password},
        )

    def verification_code(self):
        match = re.search(r"\b(\d{6})\b", self.sent_emails[-1]["text_body"])
        self.assertIsNotNone(match)
        return match.group(1)

    def verify(self, code, email=None):
        return self.post_json(
            "/api/v1/auth/verify-email/",
            {"email": email or self.email, "code": code},
        )

    def test_registration_sends_hashed_otp_then_verification_returns_access_token(self):
        response = self.register(" CUSTOMER@example.com ")

        self.assertEqual(response.status_code, 201)
        self.assertNotIn("code", response.json())
        self.assertEqual(len(self.sent_emails), 1)
        self.assertEqual(self.sent_emails[0]["to_email"], self.email)

        user = get_user_model().objects.get(username=self.email)
        verification = EmailVerificationCode.objects.get(user=user)
        code = self.verification_code()
        self.assertFalse(user.is_active)
        self.assertNotEqual(verification.code_hash, code)

        verified = self.verify(code)

        self.assertEqual(verified.status_code, 200)
        self.assertTrue(user.__class__.objects.get(pk=user.pk).is_active)
        self.assertEqual(verified.json()["token_type"], "Bearer")
        self.assertEqual(verified.json()["user"]["email"], self.email)
        self.assertEqual(AuthToken.objects.filter(user=user).count(), 1)
        self.assertFalse(EmailVerificationCode.objects.filter(user=user).exists())

    def test_swagger_ui_and_openapi_schema_are_available(self):
        docs = self.client.get("/api/docs/")
        schema = self.client.get("/api/schema/")

        self.assertEqual(docs.status_code, 200)
        self.assertContains(docs, "swagger-ui")
        self.assertEqual(schema.status_code, 200)
        self.assertEqual(schema.json()["openapi"], "3.0.3")
        self.assertIn("/auth/register/", schema.json()["paths"])
        self.assertIn("/onramp/", schema.json()["paths"])

    def test_unverified_user_cannot_login_and_verified_user_can_logout(self):
        self.register()
        unverified_login = self.post_json(
            "/api/v1/auth/login/",
            {"email": self.email, "password": self.password},
        )
        self.assertEqual(unverified_login.status_code, 403)

        self.verify(self.verification_code())
        login = self.post_json(
            "/api/v1/auth/login/",
            {"email": self.email, "password": self.password},
        )
        self.assertEqual(login.status_code, 200)
        login_token = login.json()["access_token"]

        logout = self.client.post(
            "/api/v1/auth/logout/",
            HTTP_AUTHORIZATION=f"Bearer {login_token}",
        )
        self.assertEqual(logout.status_code, 200)
        self.assertFalse(
            AuthToken.objects.filter(
                token_digest=hashlib.sha256(login_token.encode()).hexdigest()
            ).exists()
        )

    @patch("payments.views.initiate_stk_push")
    def test_bearer_user_can_create_and_only_read_own_orders(self, initiate):
        initiate.return_value = {"ResponseCode": "0", "CheckoutRequestID": "checkout-1"}
        self.register()
        verified = self.verify(self.verification_code())
        token = verified.json()["access_token"]

        created = self.post_json(
            "/api/v1/onramp/",
            {"amount_kes": 100, "phone_number": "0712345678"},
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(created.status_code, 202)
        order_id = created.json()["order"]["id"]
        order = PaymentOrder.objects.get(id=order_id)
        self.assertEqual(order.owner.email, self.email)

        detail = self.client.get(
            f"/api/v1/orders/{order_id}/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(detail.status_code, 200)

        other_user = get_user_model().objects.create_user(
            username="other@example.com",
            email="other@example.com",
            password=self.password,
            is_active=True,
        )
        other_token, _ = create_access_token(other_user)
        forbidden_detail = self.client.get(
            f"/api/v1/orders/{order_id}/",
            HTTP_AUTHORIZATION=f"Bearer {other_token}",
        )
        self.assertEqual(forbidden_detail.status_code, 404)

    def test_wrong_otp_locks_after_configured_attempts(self):
        self.register()

        first = self.verify("000000")
        second = self.verify("000000")

        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(self.verify(self.verification_code()).status_code, 429)

    def test_expired_access_token_is_rejected(self):
        user = get_user_model().objects.create_user(
            username=self.email,
            email=self.email,
            password=self.password,
            is_active=True,
        )
        token, _ = create_access_token(user)
        auth_token = AuthToken.objects.get(user=user)
        auth_token.expires_at = timezone.now() - timedelta(seconds=1)
        auth_token.save(update_fields=["expires_at"])

        response = self.client.get(
            "/api/v1/orders/00000000-0000-0000-0000-000000000001/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 401)

    def test_password_validation_and_duplicate_registration(self):
        weak = self.post_json(
            "/api/v1/auth/register/",
            {"email": self.email, "password": "short"},
        )
        self.assertEqual(weak.status_code, 400)
        self.assertEqual(get_user_model().objects.count(), 0)

        self.assertEqual(self.register().status_code, 201)
        duplicate = self.register()
        self.assertEqual(duplicate.status_code, 409)

    def test_resend_is_generic_and_throttled(self):
        self.register()

        resend = self.post_json(
            "/api/v1/auth/resend-verification/",
            {"email": self.email},
        )
        unknown = self.post_json(
            "/api/v1/auth/resend-verification/",
            {"email": "unknown@example.com"},
        )

        self.assertEqual(resend.status_code, 202)
        self.assertEqual(unknown.status_code, 202)
        self.assertEqual(resend.json(), unknown.json())
        self.assertEqual(len(self.sent_emails), 1)

    @patch(
        "payments.auth_tokens.send_email",
        side_effect=SMTP2GOServiceError("SMTP2GO delivery failed."),
    )
    def test_registration_reports_email_delivery_failure(self, send_email):
        response = self.register()

        self.assertEqual(response.status_code, 502)
        self.assertEqual(get_user_model().objects.filter(username=self.email).count(), 1)
        self.assertFalse(get_user_model().objects.get(username=self.email).is_active)
