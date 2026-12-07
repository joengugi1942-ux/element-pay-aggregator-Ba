import uuid

from django.conf import settings
from django.db import models


class PaymentOrder(models.Model):
    class Flow(models.TextChoices):
        ONRAMP = "onramp", "On-ramp"
        OFFRAMP = "offramp", "Off-ramp"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference = models.CharField(max_length=32, unique=True, editable=False)
    flow = models.CharField(max_length=8, choices=Flow.choices)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )
    amount_kes = models.PositiveIntegerField()
    phone_number = models.CharField(max_length=12)
    crypto_tx_hash = models.CharField(max_length=128, blank=True)
    checkout_request_id = models.CharField(max_length=100, blank=True, db_index=True)
    conversation_id = models.CharField(max_length=100, blank=True)
    provider_transaction_id = models.CharField(max_length=100, blank=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    provider_response = models.JSONField(default=dict, blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="payment_orders",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = f"EP{uuid.uuid4().hex[:16].upper()}"
        super().save(*args, **kwargs)

    def as_dict(self):
        return {
            "id": str(self.id),
            "reference": self.reference,
            "flow": self.flow,
            "status": self.status,
            "amount_kes": self.amount_kes,
            "currency": "KES",
            "phone_number": self.phone_number,
            "checkout_request_id": self.checkout_request_id or None,
            "conversation_id": self.conversation_id or None,
            "provider_transaction_id": self.provider_transaction_id or None,
            "failure_reason": self.failure_reason or None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class EmailVerificationCode(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="email_verification_code",
    )
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    last_sent_at = models.DateTimeField()
    attempt_count = models.PositiveSmallIntegerField(default=0)


class AuthToken(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="auth_tokens",
    )
    token_digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
