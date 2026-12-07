import json
from unittest.mock import patch

import requests
from django.test import Client, TestCase, override_settings

from .models import PaymentOrder


@override_settings(ELEMENTPAY_API_KEY="test-api-key")
@override_settings(MPESA_CALLBACK_TOKEN="callback-test-token")
class PaymentApiTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.headers = {"HTTP_X_API_KEY": "test-api-key"}

    def callback_url(self, path):
        return f"{path}?token=callback-test-token"

    def test_health_is_public(self):
        response = self.client.get("/api/v1/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    @override_settings(ELEMENTPAY_FRONTEND_ORIGIN="http://127.0.0.1:4173")
    def test_allowed_frontend_origin_can_preflight_api_key_request(self):
        response = self.client.options(
            "/api/v1/onramp/",
            HTTP_ORIGIN="http://127.0.0.1:4173",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type,x-api-key",
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(
            response["Access-Control-Allow-Origin"],
            "http://127.0.0.1:4173",
        )
        self.assertIn("X-API-Key", response["Access-Control-Allow-Headers"])
        self.assertIn("Authorization", response["Access-Control-Allow-Headers"])

    @override_settings(ELEMENTPAY_FRONTEND_ORIGIN="http://127.0.0.1:4173")
    def test_unlisted_origin_does_not_receive_cors_permission(self):
        response = self.client.get(
            "/api/v1/health/",
            HTTP_ORIGIN="https://untrusted.example",
        )
        self.assertNotIn("Access-Control-Allow-Origin", response)

    def test_onramp_requires_api_key(self):
        response = self.client.post(
            "/api/v1/onramp/",
            data=json.dumps({"amount_kes": 100, "phone_number": "0712345678"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(PaymentOrder.objects.count(), 0)

    @patch("payments.views.initiate_stk_push")
    def test_onramp_normalizes_phone_and_tracks_checkout(self, initiate):
        initiate.return_value = {
            "ResponseCode": "0",
            "CheckoutRequestID": "ws_CO_test",
        }
        response = self.client.post(
            "/api/v1/onramp/",
            data=json.dumps({"amount_kes": 100, "phone_number": "+254 712 345 678"}),
            content_type="application/json",
            **self.headers,
        )
        self.assertEqual(response.status_code, 202)
        order = PaymentOrder.objects.get()
        self.assertEqual(order.phone_number, "254712345678")
        self.assertEqual(order.status, PaymentOrder.Status.PROCESSING)
        self.assertEqual(order.checkout_request_id, "ws_CO_test")

    def test_onramp_rejects_decimal_amount(self):
        response = self.client.post(
            "/api/v1/onramp/",
            data=json.dumps({"amount_kes": 100.5, "phone_number": "0712345678"}),
            content_type="application/json",
            **self.headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(PaymentOrder.objects.count(), 0)

    @override_settings(MPESA_MODE="mock")
    def test_default_mock_mode_returns_mock_stk_order(self):
        response = self.client.post(
            "/api/v1/onramp/",
            data=json.dumps({"amount_kes": 100, "phone_number": "0712345678"}),
            content_type="application/json",
            **self.headers,
        )
        self.assertEqual(response.status_code, 202)
        order = PaymentOrder.objects.get()
        self.assertTrue(order.checkout_request_id.startswith("MOCKCHECKOUT-"))
        self.assertIn("Mock STK push", response.json()["provider_response"]["ResponseDescription"])

    @override_settings(MPESA_BASE_URL="https://sandbox.safaricom.co.ke")
    @patch("payments.services.mpesa._access_token", return_value="sandbox-access-token")
    @patch("payments.services.mpesa.requests.post")
    def test_provider_request_uses_oauth_bearer_token(self, post, _access_token):
        from .services.mpesa import _post

        provider_response = post.return_value
        provider_response.json.return_value = {"ResponseCode": "0"}

        result = _post("/test", {"example": "payload"})

        self.assertEqual(result, {"ResponseCode": "0"})
        post.assert_called_once_with(
            "https://sandbox.safaricom.co.ke/test",
            json={"example": "payload"},
            headers={
                "Authorization": "Bearer sandbox-access-token",
                "Accept": "application/json",
            },
            timeout=30,
        )

    @override_settings(
        MPESA_BASE_URL="https://sandbox.safaricom.co.ke",
        MPESA_CONSUMER_KEY="sandbox-key",
        MPESA_CONSUMER_SECRET="sandbox-secret",
    )
    @patch("payments.services.mpesa.requests.get")
    def test_oauth_extracts_and_trims_access_token(self, get):
        from .services.mpesa import _access_token

        get.return_value.json.return_value = {"access_token": " sandbox-token\n"}

        self.assertEqual(_access_token(), "sandbox-token")
        get.assert_called_once_with(
            "https://sandbox.safaricom.co.ke/oauth/v1/generate",
            params={"grant_type": "client_credentials"},
            auth=("sandbox-key", "sandbox-secret"),
            timeout=15,
        )

    @override_settings(MPESA_BASE_URL="https://sandbox.safaricom.co.ke")
    @patch("payments.services.mpesa._access_token", return_value="sandbox-access-token")
    @patch("payments.services.mpesa.requests.post")
    def test_provider_http_error_includes_bounded_response_body(self, post, _access_token):
        from .services.mpesa import MpesaError, _post

        provider_response = requests.Response()
        provider_response.status_code = 404
        provider_response._content = b'{"errorCode":"404.001","errorMessage":"Endpoint not found"}'
        post.side_effect = requests.HTTPError(response=provider_response)

        with self.assertRaises(MpesaError) as error:
            _post("/test", {"example": "payload"})

        self.assertIn("HTTP 404", str(error.exception))
        self.assertIn('"errorCode":"404.001"', str(error.exception))

    @patch("payments.views.initiate_stk_push")
    def test_provider_rejection_marks_order_failed(self, initiate):
        initiate.return_value = {
            "ResponseCode": "1",
            "ResponseDescription": "Rejected by provider",
        }
        response = self.client.post(
            "/api/v1/onramp/",
            data=json.dumps({"amount_kes": 100, "phone_number": "0712345678"}),
            content_type="application/json",
            **self.headers,
        )
        order = PaymentOrder.objects.get()
        self.assertEqual(response.status_code, 502)
        self.assertEqual(order.status, PaymentOrder.Status.FAILED)
        self.assertEqual(order.failure_reason, "Rejected by provider")

    @override_settings(ENABLE_OFFRAMP=False)
    def test_offramp_disabled_by_default(self):
        response = self.client.post(
            "/api/v1/offramp/",
            data=json.dumps({
                "amount_kes": 100,
                "phone_number": "0712345678",
                "crypto_tx_hash": "0xabc",
            }),
            content_type="application/json",
            **self.headers,
        )
        self.assertEqual(response.status_code, 503)

    @override_settings(ENABLE_OFFRAMP=True)
    @patch("payments.views.initiate_b2c_payment")
    def test_offramp_starts_b2c_and_tracks_reference(self, initiate):
        initiate.return_value = {
            "ResponseCode": "0",
            "OriginatorConversationID": "reference",
            "ConversationID": "conversation",
        }
        response = self.client.post(
            "/api/v1/offramp/",
            data=json.dumps({
                "amount_kes": 100,
                "phone_number": "0712345678",
                "crypto_tx_hash": "0xabc",
            }),
            content_type="application/json",
            **self.headers,
        )
        self.assertEqual(response.status_code, 202)
        order = PaymentOrder.objects.get()
        self.assertEqual(order.flow, PaymentOrder.Flow.OFFRAMP)
        self.assertEqual(order.conversation_id, "conversation")
        self.assertEqual(order.crypto_tx_hash, "0xabc")

    @patch("payments.views.initiate_stk_push")
    def test_stk_callback_completes_order_and_is_idempotent(self, initiate):
        initiate.return_value = {"CheckoutRequestID": "ws_CO_test"}
        create = self.client.post(
            "/api/v1/onramp/",
            data=json.dumps({"amount_kes": 100, "phone_number": "0712345678"}),
            content_type="application/json",
            **self.headers,
        )
        order_id = create.json()["order"]["id"]
        callback = {
            "Body": {
                "stkCallback": {
                    "CheckoutRequestID": "ws_CO_test",
                    "ConversationID": "stk-conversation-test",
                    "ResultCode": 0,
                    "CallbackMetadata": {
                        "Item": [{"Name": "MpesaReceiptNumber", "Value": "QAB123"}],
                    },
                },
            },
        }
        first = self.client.post(
            self.callback_url("/api/v1/callbacks/stk/"),
            data=json.dumps(callback),
            content_type="application/json",
        )
        second = self.client.post(
            self.callback_url("/api/v1/callbacks/stk/"),
            data=json.dumps(callback),
            content_type="application/json",
        )
        order = PaymentOrder.objects.get(id=order_id)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(order.status, PaymentOrder.Status.COMPLETED)
        self.assertEqual(order.conversation_id, "stk-conversation-test")
        self.assertEqual(order.provider_transaction_id, "QAB123")

    def test_b2c_result_callback_updates_payout(self):
        order = PaymentOrder.objects.create(
            flow=PaymentOrder.Flow.OFFRAMP,
            status=PaymentOrder.Status.PROCESSING,
            amount_kes=100,
            phone_number="254712345678",
        )
        response = self.client.post(
            self.callback_url("/api/v1/callbacks/b2c/result/"),
            data=json.dumps({
                "Result": {
                    "OriginatorConversationID": order.reference,
                    "ConversationID": "conversation",
                    "ResultCode": 0,
                    "ResultParameters": {
                        "ResultParameter": [
                            {"Key": "TransactionReceipt", "Value": "QAB456"},
                        ],
                    },
                },
            }),
            content_type="application/json",
        )
        order.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(order.status, PaymentOrder.Status.COMPLETED)
        self.assertEqual(order.provider_transaction_id, "QAB456")

    @override_settings(MPESA_CALLBACK_TOKEN="")
    def test_callback_rejected_if_token_not_configured(self):
        response = self.client.post(
            "/api/v1/callbacks/stk/?token=anything",
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    def test_order_lookup_requires_api_key(self):
        order = PaymentOrder.objects.create(
            flow=PaymentOrder.Flow.ONRAMP,
            amount_kes=100,
            phone_number="254712345678",
        )
        response = self.client.get(f"/api/v1/orders/{order.id}/")
        self.assertEqual(response.status_code, 401)
