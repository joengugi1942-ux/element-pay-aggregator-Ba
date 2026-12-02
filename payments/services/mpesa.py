import base64
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import padding
from django.conf import settings


class MpesaError(Exception):
    pass


def _require_live_config(*names):
    missing = [name for name in names if not getattr(settings, name)]
    if missing:
        raise MpesaError(f"Missing M-Pesa configuration: {', '.join(missing)}")


def _callback_url(path):
    _require_live_config("MPESA_CALLBACK_BASE_URL", "MPESA_CALLBACK_TOKEN")
    url = f"{settings.MPESA_CALLBACK_BASE_URL}/{path.lstrip('/')}"
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query["token"] = settings.MPESA_CALLBACK_TOKEN
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _timeout_callback_url():
    _require_live_config("MPESA_QUEUE_TIMEOUT_URL", "MPESA_CALLBACK_TOKEN")
    parts = urlsplit(settings.MPESA_QUEUE_TIMEOUT_URL)
    query = dict(parse_qsl(parts.query))
    query["token"] = settings.MPESA_CALLBACK_TOKEN
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _access_token():
    _require_live_config("MPESA_CONSUMER_KEY", "MPESA_CONSUMER_SECRET")
    try:
        response = requests.get(
            f"{settings.MPESA_BASE_URL}/oauth/v1/generate",
            params={"grant_type": "client_credentials"},
            auth=(settings.MPESA_CONSUMER_KEY, settings.MPESA_CONSUMER_SECRET),
            timeout=15,
        )
        response.raise_for_status()
        token = response.json().get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise MpesaError("M-Pesa OAuth response did not contain an access token.")
        return token.strip()
    except requests.RequestException as exc:
        raise MpesaError("Could not obtain an M-Pesa access token.") from exc


def _post(path, payload):
    try:
        access_token = _access_token()
        response = requests.post(
            f"{settings.MPESA_BASE_URL}{path}",
            json=payload,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise MpesaError("M-Pesa returned an unexpected response.")
        return data
    except requests.HTTPError as exc:
        response = exc.response
        status_code = response.status_code if response is not None else "unknown"
        response_body = response.text.strip()[:1000] if response is not None else ""
        detail = f"M-Pesa request failed with HTTP {status_code}."
        if response_body:
            detail = f"{detail} Provider response: {response_body}"
        raise MpesaError(detail) from exc
    except requests.RequestException as exc:
        raise MpesaError("Could not reach the M-Pesa API.") from exc
    except ValueError as exc:
        raise MpesaError("M-Pesa returned invalid JSON.") from exc


def initiate_stk_push(order):
    if settings.MPESA_MODE == "mock":
        return {
            "ResponseCode": "0",
            "ResponseDescription": "Mock STK push accepted; no real payment was requested.",
            "MerchantRequestID": f"MOCK-{order.reference}",
            "CheckoutRequestID": f"MOCKCHECKOUT-{order.reference}",
        }
    if settings.MPESA_MODE not in {"sandbox", "production"}:
        raise MpesaError("MPESA_MODE must be mock, sandbox, or production.")

    _require_live_config(
        "MPESA_SHORTCODE",
        "MPESA_PASSKEY",
        "MPESA_CALLBACK_BASE_URL",
        "MPESA_CALLBACK_TOKEN",
    )
    timestamp = datetime.now(ZoneInfo("Africa/Nairobi")).strftime("%Y%m%d%H%M%S")
    password = base64.b64encode(
        f"{settings.MPESA_SHORTCODE}{settings.MPESA_PASSKEY}{timestamp}".encode()
    ).decode()
    return _post(
        "/mpesa/stkpush/v1/processrequest",
        {
            "BusinessShortCode": settings.MPESA_SHORTCODE,
            "Password": password,
            "Timestamp": timestamp,
            "TransactionType": "CustomerPayBillOnline",
            "Amount": order.amount_kes,
            "PartyA": order.phone_number,
            "PartyB": settings.MPESA_SHORTCODE,
            "PhoneNumber": order.phone_number,
            "CallBackURL": _callback_url("stk/"),
            "AccountReference": order.reference,
            "TransactionDesc": "ElementPay on-ramp",
        },
    )


def _security_credential():
    _require_live_config(
        "MPESA_INITIATOR_PASSWORD",
        "MPESA_CERTIFICATE_PATH",
    )
    certificate_path = Path(settings.MPESA_CERTIFICATE_PATH)
    if not certificate_path.is_file():
        raise MpesaError("The configured M-Pesa certificate file does not exist.")
    certificate_data = certificate_path.read_bytes()
    try:
        certificate = x509.load_der_x509_certificate(certificate_data)
    except ValueError:
        try:
            certificate = x509.load_pem_x509_certificate(certificate_data)
        except ValueError as exc:
            raise MpesaError("The configured M-Pesa certificate is invalid.") from exc
    encrypted = certificate.public_key().encrypt(
        settings.MPESA_INITIATOR_PASSWORD.encode(),
        padding.PKCS1v15(),
    )
    return base64.b64encode(encrypted).decode()


def initiate_b2c_payment(order):
    if settings.MPESA_MODE == "mock":
        return {
            "ResponseCode": "0",
            "ResponseDescription": "Mock B2C request accepted; no real payout was sent.",
            "OriginatorConversationID": order.reference,
            "ConversationID": f"MOCKCONVERSATION-{order.reference}",
        }
    if settings.MPESA_MODE not in {"sandbox", "production"}:
        raise MpesaError("MPESA_MODE must be mock, sandbox, or production.")
    _require_live_config(
        "MPESA_SHORTCODE",
        "MPESA_INITIATOR_NAME",
        "MPESA_CALLBACK_BASE_URL",
        "MPESA_QUEUE_TIMEOUT_URL",
        "MPESA_CALLBACK_TOKEN",
    )
    return _post(
        "/mpesa/b2c/v3/paymentrequest",
        {
            "OriginatorConversationID": order.reference,
            "InitiatorName": settings.MPESA_INITIATOR_NAME,
            "SecurityCredential": _security_credential(),
            "CommandID": "BusinessPayment",
            "Amount": order.amount_kes,
            "PartyA": settings.MPESA_SHORTCODE,
            "PartyB": order.phone_number,
            "Remarks": "ElementPay off-ramp",
            "QueueTimeOutURL": _timeout_callback_url(),
            "ResultURL": _callback_url("b2c/result/"),
            "Occasion": order.reference[:100],
        },
    )
