import hmac
import json
import logging
import re
from functools import wraps

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt

from .auth_tokens import (
    EmailDeliveryError,
    authenticate_access_token,
    create_access_token,
    issue_email_verification_code,
    verify_email_code,
)
from .models import AuthToken, EmailVerificationCode, PaymentOrder
from .services.mpesa import MpesaError, initiate_b2c_payment, initiate_stk_push


logger = logging.getLogger(__name__)
PHONE_PATTERN = re.compile(r"^254[17]\d{8}$")
OTP_PATTERN = re.compile(r"^\d{6}$")
MAX_AMOUNT_KES = 250_000


def _api_key_or_bearer_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        configured_key = settings.ELEMENTPAY_API_KEY
        provided_key = request.headers.get("X-API-Key", "")
        if configured_key and hmac.compare_digest(provided_key, configured_key):
            request.auth_user = None
            request.auth_token = None
            request.api_key_authenticated = True
            return view(request, *args, **kwargs)

        authorization = request.headers.get("Authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not token.strip():
            return JsonResponse(
                {"error": "A valid API key or bearer access token is required."},
                status=401,
            )
        user, auth_token = authenticate_access_token(token.strip())
        if user is None:
            return JsonResponse({"error": "Invalid or expired access token."}, status=401)
        request.auth_user = user
        request.auth_token = auth_token
        request.api_key_authenticated = False
        return view(request, *args, **kwargs)

    return wrapped


def _callback_token_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        configured_token = settings.MPESA_CALLBACK_TOKEN
        provided_token = request.GET.get("token", "")
        if not configured_token or not hmac.compare_digest(provided_token, configured_token):
            return JsonResponse({"error": "Invalid or missing callback token."}, status=403)
        return view(request, *args, **kwargs)

    return wrapped


def _json_body(request):
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, JsonResponse({"error": "Request body must be valid JSON."}, status=400)
    if not isinstance(data, dict):
        return None, JsonResponse({"error": "Request body must be a JSON object."}, status=400)
    return data, None


def _normalize_phone(value):
    if not isinstance(value, str):
        return None
    digits = re.sub(r"[\s()+-]", "", value)
    if digits.startswith("0") and len(digits) == 10:
        digits = f"254{digits[1:]}"
    elif digits.startswith("7") or digits.startswith("1"):
        digits = f"254{digits}"
    return digits if PHONE_PATTERN.fullmatch(digits) else None


def _validate_amount(value):
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 1 <= value <= MAX_AMOUNT_KES
    )


def _normalized_email(value):
    if not isinstance(value, str):
        return None
    email = value.strip().lower()
    if not email or len(email) > 150:
        return None
    User = get_user_model()
    try:
        User._meta.get_field("email").clean(email, None)
    except ValidationError:
        return None
    return email


def _auth_response(user):
    token, expires_at = create_access_token(user)
    return JsonResponse(
        {
            "access_token": token,
            "token_type": "Bearer",
            "expires_at": expires_at.isoformat(),
            "user": {"email": user.email},
        }
    )


def _email_delivery_failure(exc):
    logger.error("Could not deliver account verification email: %s", exc)
    return JsonResponse(
        {
            "error": "Account was saved, but the verification email could not be sent. Try resending shortly."
        },
        status=502,
    )


def _submit_order(order, service):
    try:
        response = service(order)
    except MpesaError as exc:
        order.status = PaymentOrder.Status.FAILED
        order.failure_reason = str(exc)[:255]
        order.save(update_fields=["status", "failure_reason", "updated_at"])
        logger.warning("M-Pesa request failed for order %s: %s", order.reference, exc)
        return JsonResponse(
            {"error": "Payment provider request failed.", "detail": str(exc), "order": order.as_dict()},
            status=502,
        )
    except Exception:
        order.status = PaymentOrder.Status.FAILED
        order.failure_reason = "Unexpected payment provider error."
        order.save(update_fields=["status", "failure_reason", "updated_at"])
        logger.exception("Unexpected M-Pesa error for order %s", order.reference)
        return JsonResponse(
            {"error": "Unexpected payment provider error.", "order": order.as_dict()},
            status=502,
        )

    response_code = response.get("ResponseCode")
    if response_code is not None and str(response_code) != "0":
        order.status = PaymentOrder.Status.FAILED
        order.failure_reason = str(
            response.get("ResponseDescription")
            or response.get("errorMessage")
            or "M-Pesa did not accept the request."
        )[:255]
        order.provider_response = response
        order.save(
            update_fields=[
                "status",
                "failure_reason",
                "provider_response",
                "updated_at",
            ]
        )
        return JsonResponse(
            {"error": "Payment provider rejected the request.", "order": order.as_dict()},
            status=502,
        )

    order.status = PaymentOrder.Status.PROCESSING
    order.provider_response = response
    order.checkout_request_id = response.get("CheckoutRequestID", "")
    order.conversation_id = response.get("ConversationID", "")
    order.save(
        update_fields=[
            "status",
            "provider_response",
            "checkout_request_id",
            "conversation_id",
            "updated_at",
        ]
    )
    return JsonResponse(
        {"order": order.as_dict(), "provider_response": response},
        status=202,
    )


@csrf_exempt
def health(request):
    if request.method != "GET":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    return JsonResponse({"status": "ok", "service": "elementpay-django"})


@csrf_exempt
def register(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data, error = _json_body(request)
    if error:
        return error

    email = _normalized_email(data.get("email"))
    password = data.get("password")
    if not email:
        return JsonResponse({"error": "A valid email address is required."}, status=400)
    if not isinstance(password, str) or not password or len(password) > 128:
        return JsonResponse({"error": "Password must be between 1 and 128 characters."}, status=400)

    User = get_user_model()
    if User.objects.filter(username=email).exists():
        return JsonResponse({"error": "An account with this email already exists."}, status=409)

    candidate = User(username=email, email=email)
    try:
        validate_password(password, user=candidate)
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=email,
                email=email,
                password=password,
                is_active=False,
            )
    except IntegrityError:
        if User.objects.filter(username=email).exists():
            return JsonResponse(
                {"error": "An account with this email already exists."},
                status=409,
            )
        raise

    try:
        issue_email_verification_code(user)
    except EmailDeliveryError as exc:
        return _email_delivery_failure(exc)
    return JsonResponse(
        {
            "message": "Registration successful. Check your email for a verification code.",
            "email": user.email,
        },
        status=201,
    )


@csrf_exempt
def verify_email(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data, error = _json_body(request)
    if error:
        return error
    email = _normalized_email(data.get("email"))
    code = data.get("code")
    if not email or not isinstance(code, str) or not OTP_PATTERN.fullmatch(code):
        return JsonResponse({"error": "A valid email and six-digit code are required."}, status=400)

    User = get_user_model()
    user = User.objects.filter(username=email, is_active=False).first()
    if user is None:
        return JsonResponse({"error": "Verification code is invalid or expired."}, status=400)
    try:
        verification = user.email_verification_code
    except EmailVerificationCode.DoesNotExist:
        return JsonResponse({"error": "Verification code is invalid or expired."}, status=400)

    result = verify_email_code(verification, code)
    if result == "expired":
        return JsonResponse({"error": "Verification code expired. Request a new code."}, status=400)
    if result == "locked":
        return JsonResponse({"error": "Too many incorrect codes. Request a new code."}, status=429)
    if result == "invalid":
        return JsonResponse({"error": "Verification code is invalid."}, status=400)

    with transaction.atomic():
        user.is_active = True
        user.save(update_fields=["is_active"])
        verification.delete()
    return _auth_response(user)


@csrf_exempt
def resend_verification(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data, error = _json_body(request)
    if error:
        return error
    email = _normalized_email(data.get("email"))
    if not email:
        return JsonResponse({"error": "A valid email address is required."}, status=400)

    User = get_user_model()
    user = User.objects.filter(username=email, is_active=False).first()
    if user is not None:
        try:
            issue_email_verification_code(user)
        except EmailDeliveryError as exc:
            return _email_delivery_failure(exc)
    return JsonResponse(
        {"message": "If the account needs verification, a code will be sent when eligible."},
        status=202,
    )


@csrf_exempt
def login(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data, error = _json_body(request)
    if error:
        return error
    email = _normalized_email(data.get("email"))
    password = data.get("password")
    if not email or not isinstance(password, str):
        return JsonResponse({"error": "Email and password are required."}, status=400)

    user = authenticate(request, username=email, password=password)
    if user is None:
        inactive_user = get_user_model().objects.filter(username=email, is_active=False).first()
        if inactive_user is not None and inactive_user.check_password(password):
            return JsonResponse({"error": "Verify your email before logging in."}, status=403)
        return JsonResponse({"error": "Invalid email or password."}, status=401)
    return _auth_response(user)


@csrf_exempt
def logout(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    authorization = request.headers.get("Authorization", "")
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        return JsonResponse({"error": "A bearer access token is required."}, status=401)
    user, auth_token = authenticate_access_token(token.strip())
    if user is None:
        return JsonResponse({"error": "Invalid or expired access token."}, status=401)
    auth_token.delete()
    return JsonResponse({"message": "Logged out."})


@csrf_exempt
@_api_key_or_bearer_required
def create_onramp(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data, error = _json_body(request)
    if error:
        return error
    amount = data.get("amount_kes")
    phone = _normalize_phone(data.get("phone_number"))
    if not _validate_amount(amount):
        return JsonResponse(
            {"error": f"amount_kes must be an integer between 1 and {MAX_AMOUNT_KES}."},
            status=400,
        )
    if not phone:
        return JsonResponse({"error": "phone_number must be a valid Kenyan mobile number."}, status=400)

    order = PaymentOrder.objects.create(
        flow=PaymentOrder.Flow.ONRAMP,
        amount_kes=amount,
        phone_number=phone,
        owner=request.auth_user,
    )
    return _submit_order(order, initiate_stk_push)


@csrf_exempt
@_api_key_or_bearer_required
def create_offramp(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    if not settings.ENABLE_OFFRAMP:
        return JsonResponse(
            {"error": "Off-ramp payouts are disabled. Set ENABLE_OFFRAMP=true to enable them."},
            status=503,
        )
    data, error = _json_body(request)
    if error:
        return error
    amount = data.get("amount_kes")
    phone = _normalize_phone(data.get("phone_number"))
    crypto_tx_hash = data.get("crypto_tx_hash")
    if not _validate_amount(amount):
        return JsonResponse(
            {"error": f"amount_kes must be an integer between 1 and {MAX_AMOUNT_KES}."},
            status=400,
        )
    if not phone:
        return JsonResponse({"error": "phone_number must be a valid Kenyan mobile number."}, status=400)
    if not isinstance(crypto_tx_hash, str) or not crypto_tx_hash.strip():
        return JsonResponse(
            {"error": "crypto_tx_hash is required for off-ramp requests."},
            status=400,
        )

    order = PaymentOrder.objects.create(
        flow=PaymentOrder.Flow.OFFRAMP,
        amount_kes=amount,
        phone_number=phone,
        crypto_tx_hash=crypto_tx_hash.strip()[:128],
        owner=request.auth_user,
    )
    return _submit_order(order, initiate_b2c_payment)


@csrf_exempt
@_api_key_or_bearer_required
def order_detail(request, order_id):
    if request.method != "GET":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    orders = PaymentOrder.objects.all()
    if not request.api_key_authenticated:
        orders = orders.filter(owner=request.auth_user)
    order = get_object_or_404(orders, id=order_id)
    return JsonResponse({"order": order.as_dict()})


def _receipt_from_stk(callback):
    items = callback.get("CallbackMetadata", {}).get("Item", [])
    for item in items if isinstance(items, list) else []:
        if item.get("Name") == "MpesaReceiptNumber":
            return str(item.get("Value", ""))
    return ""


def _callback_json(request):
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


@csrf_exempt
@_callback_token_required
def stk_callback(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data = _callback_json(request)
    callback = (data or {}).get("Body", {}).get("stkCallback", {})
    if not isinstance(callback, dict):
        return JsonResponse({"error": "Invalid STK callback."}, status=400)
    checkout_id = callback.get("CheckoutRequestID")
    if not checkout_id:
        return JsonResponse({"error": "CheckoutRequestID is required."}, status=400)
    order = PaymentOrder.objects.filter(
        flow=PaymentOrder.Flow.ONRAMP,
        checkout_request_id=checkout_id,
    ).first()
    if order is None:
        logger.warning("STK callback did not match a known order.")
        return JsonResponse({"ResultCode": 0, "ResultDesc": "Callback received."})
    if order.status in {PaymentOrder.Status.COMPLETED, PaymentOrder.Status.FAILED}:
        return JsonResponse({"ResultCode": 0, "ResultDesc": "Callback already processed."})

    if callback.get("ConversationID") is not None:
        order.conversation_id = str(callback["ConversationID"])

    if callback.get("ResultCode") == 0:
        order.status = PaymentOrder.Status.COMPLETED
        order.provider_transaction_id = _receipt_from_stk(callback)
    else:
        order.status = PaymentOrder.Status.FAILED
        order.failure_reason = str(callback.get("ResultDesc", "STK payment failed."))[:255]
    order.save(
        update_fields=[
            "status",
            "conversation_id",
            "provider_transaction_id",
            "failure_reason",
            "updated_at",
        ]
    )
    return JsonResponse({"ResultCode": 0, "ResultDesc": "Callback processed."})


def _result_parameters(result):
    parameters = result.get("ResultParameters", {})
    items = parameters.get("ResultParameter", []) if isinstance(parameters, dict) else []
    return {
        item.get("Key"): item.get("Value")
        for item in items
        if isinstance(item, dict) and item.get("Key")
    } if isinstance(items, list) else {}


@csrf_exempt
@_callback_token_required
def b2c_result_callback(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data = _callback_json(request)
    result = (data or {}).get("Result", {})
    if not isinstance(result, dict):
        return JsonResponse({"error": "Invalid B2C callback."}, status=400)
    reference = result.get("OriginatorConversationID")
    if not reference:
        return JsonResponse({"error": "OriginatorConversationID is required."}, status=400)
    order = PaymentOrder.objects.filter(
        flow=PaymentOrder.Flow.OFFRAMP,
        reference=reference,
    ).first()
    if order is None:
        logger.warning("B2C callback did not match a known order.")
        return JsonResponse({"ResultCode": 0, "ResultDesc": "Callback received."})
    if order.status in {PaymentOrder.Status.COMPLETED, PaymentOrder.Status.FAILED}:
        return JsonResponse({"ResultCode": 0, "ResultDesc": "Callback already processed."})

    if result.get("ResultCode") == 0:
        order.status = PaymentOrder.Status.COMPLETED
        order.provider_transaction_id = str(
            _result_parameters(result).get("TransactionReceipt", "")
        )
    else:
        order.status = PaymentOrder.Status.FAILED
        order.failure_reason = str(result.get("ResultDesc", "B2C payout failed."))[:255]
    order.conversation_id = str(result.get("ConversationID", ""))
    order.save(
        update_fields=[
            "status",
            "provider_transaction_id",
            "failure_reason",
            "conversation_id",
            "updated_at",
        ]
    )
    return JsonResponse({"ResultCode": 0, "ResultDesc": "Callback processed."})


@csrf_exempt
@_callback_token_required
def b2c_timeout_callback(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    data = _callback_json(request)
    result = (data or {}).get("Result", {})
    reference = result.get("OriginatorConversationID") if isinstance(result, dict) else None
    if reference:
        order = PaymentOrder.objects.filter(
            flow=PaymentOrder.Flow.OFFRAMP,
            reference=reference,
        ).first()
        if order and order.status not in {PaymentOrder.Status.COMPLETED, PaymentOrder.Status.FAILED}:
            order.status = PaymentOrder.Status.FAILED
            order.failure_reason = "M-Pesa B2C request timed out."
            order.save(update_fields=["status", "failure_reason", "updated_at"])
    return JsonResponse({"ResultCode": 0, "ResultDesc": "Timeout received."})
