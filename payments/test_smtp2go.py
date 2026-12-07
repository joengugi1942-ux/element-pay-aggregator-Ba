from unittest.mock import AsyncMock, Mock, patch

import aiosmtplib
from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, override_settings

from .services.smtp2go import SMTP2GOServiceAsync, SMTP2GOServiceError


@override_settings(
    SMTP_SERVER="mail.smtp2go.com",
    SMTP_PORT=2525,
    SMTP_USERNAME="smtp-user",
    SMTP_PASSWORD="smtp-password",
    SMTP_START_TLS=True,
    SMTP_TIMEOUT=15,
    SENDER_EMAIL="ElementPay <no-reply@example.test>",
)
class SMTP2GOServiceTests(SimpleTestCase):
    @patch("payments.services.smtp2go.aiosmtplib.SMTP")
    def test_sends_plain_and_html_email_using_smtp2go(self, smtp_factory):
        smtp = smtp_factory.return_value
        smtp.connect = AsyncMock()
        smtp.login = AsyncMock()
        smtp.send_message = AsyncMock()
        smtp.close = Mock()

        sent = async_to_sync(SMTP2GOServiceAsync().send_email)(
            to_email="customer@example.test",
            subject="Verification",
            text_body="Your code is 123456.",
            html_body="<p>Your code is <strong>123456</strong>.</p>",
        )

        self.assertTrue(sent)
        smtp_factory.assert_called_once_with(
            hostname="mail.smtp2go.com",
            port=2525,
            start_tls=True,
            timeout=15,
        )
        smtp.connect.assert_awaited_once()
        smtp.login.assert_awaited_once_with("smtp-user", "smtp-password")
        smtp.send_message.assert_awaited_once()
        smtp.close.assert_called_once()
        message = smtp.send_message.await_args.args[0]
        self.assertEqual(message["To"], "customer@example.test")
        self.assertEqual(message["Subject"], "Verification")
        self.assertEqual(len(message.get_payload()), 2)

    @patch("payments.services.smtp2go.aiosmtplib.SMTP")
    def test_smtp_authentication_error_is_reported_without_secrets(self, smtp_factory):
        smtp = smtp_factory.return_value
        smtp.connect = AsyncMock()
        smtp.login = AsyncMock(
            side_effect=aiosmtplib.SMTPAuthenticationError(535, "Authentication failed")
        )
        smtp.close = Mock()

        with self.assertRaises(SMTP2GOServiceError) as error:
            async_to_sync(SMTP2GOServiceAsync().send_email)(
                to_email="customer@example.test",
                subject="Verification",
                text_body="Your code is 123456.",
            )

        self.assertIn("SMTPAuthenticationError", str(error.exception))
        self.assertNotIn("smtp-password", str(error.exception))
        smtp.close.assert_called_once()

    @override_settings(SMTP_USERNAME="", SMTP_PASSWORD="")
    @patch("payments.services.smtp2go.aiosmtplib.SMTP")
    def test_missing_smtp_configuration_fails_before_connect(self, smtp_factory):
        with self.assertRaises(SMTP2GOServiceError):
            async_to_sync(SMTP2GOServiceAsync().send_email)(
                to_email="customer@example.test",
                subject="Verification",
                text_body="Your code is 123456.",
            )
        smtp_factory.assert_not_called()
