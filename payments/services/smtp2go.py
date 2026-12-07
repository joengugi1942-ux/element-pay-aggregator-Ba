import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import aiosmtplib
from asgiref.sync import async_to_sync
from django.conf import settings


logger = logging.getLogger(__name__)


class SMTP2GOServiceError(Exception):
    pass


class SMTP2GOServiceAsync:
    def __init__(self):
        self.server = settings.SMTP_SERVER
        self.port = settings.SMTP_PORT
        self.username = settings.SMTP_USERNAME
        self.password = settings.SMTP_PASSWORD
        self.default_sender = settings.SENDER_EMAIL

    async def send_email(
        self,
        to_email,
        subject,
        text_body,
        html_body=None,
    ):
        if not to_email or not subject or not text_body:
            raise SMTP2GOServiceError("Recipient, subject, and text body are required.")
        if not all(
            (self.server, self.port, self.username, self.password, self.default_sender)
        ):
            raise SMTP2GOServiceError("SMTP2GO configuration is incomplete.")

        if html_body:
            message = MIMEMultipart("alternative")
            message.attach(MIMEText(text_body, "plain", "utf-8"))
            message.attach(MIMEText(html_body, "html", "utf-8"))
        else:
            message = MIMEText(text_body, "plain", "utf-8")
        message["Subject"] = subject
        message["From"] = self.default_sender
        message["To"] = to_email

        smtp = aiosmtplib.SMTP(
            hostname=self.server,
            port=self.port,
            start_tls=settings.SMTP_START_TLS,
            timeout=settings.SMTP_TIMEOUT,
        )
        try:
            await smtp.connect()
            await smtp.login(self.username, self.password)
            await smtp.send_message(message)
        except (aiosmtplib.SMTPException, OSError, TimeoutError) as exc:
            logger.error("SMTP2GO delivery failed (%s).", type(exc).__name__)
            raise SMTP2GOServiceError(
                f"SMTP2GO delivery failed ({type(exc).__name__})."
            ) from exc
        finally:
            smtp.close()

        logger.info("SMTP2GO email sent successfully.")
        return True


def send_email(to_email, subject, text_body, html_body=None):
    service = SMTP2GOServiceAsync()
    return async_to_sync(service.send_email)(
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )
