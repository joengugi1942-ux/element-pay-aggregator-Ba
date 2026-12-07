from django.http import HttpResponse, JsonResponse
from django.urls import reverse


def schema(request):
    base = request.build_absolute_uri("/").rstrip("/")
    api = f"{base}/api/v1"
    auth_or_api_key = [
        {"BearerAuth": []},
        {"ApiKeyAuth": []},
    ]

    def operation(summary, tags, **kwargs):
        return {"summary": summary, "tags": [tags], **kwargs}

    def json_body(properties, required):
        return {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                    }
                }
            },
        }

    spec = {
        "openapi": "3.0.3",
        "info": {
            "title": "ElementPay API",
            "version": "1.0.0",
            "description": (
                "Django API for ElementPay accounts and M-Pesa payments. "
                "Use sandbox mode for payment testing."
            ),
        },
        "servers": [{"url": api}],
        "components": {
            "securitySchemes": {
                "BearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "opaque access token",
                    "description": "Token returned by verify-email or login.",
                },
                "ApiKeyAuth": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-API-Key",
                    "description": "Trusted server-to-server API key.",
                },
                "CallbackToken": {
                    "type": "apiKey",
                    "in": "query",
                    "name": "token",
                    "description": "Configured M-Pesa callback token.",
                },
            },
            "schemas": {
                "Order": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "format": "uuid"},
                        "reference": {"type": "string"},
                        "flow": {"type": "string", "enum": ["onramp", "offramp"]},
                        "status": {
                            "type": "string",
                            "enum": ["pending", "processing", "completed", "failed"],
                        },
                        "amount_kes": {"type": "integer"},
                        "currency": {"type": "string", "example": "KES"},
                        "phone_number": {"type": "string", "example": "254712345678"},
                        "checkout_request_id": {"type": "string", "nullable": True},
                        "conversation_id": {"type": "string", "nullable": True},
                        "provider_transaction_id": {"type": "string", "nullable": True},
                        "failure_reason": {"type": "string", "nullable": True},
                    },
                },
                "Error": {
                    "type": "object",
                    "properties": {"error": {"type": "string"}},
                },
            },
        },
        "paths": {
            "/health/": {
                "get": operation("Check API health", "System", responses={"200": {"description": "Service is healthy"}})
            },
            "/auth/register/": {
                "post": operation(
                    "Register an account and send an email verification code",
                    "Authentication",
                    requestBody=json_body(
                        {
                            "email": {"type": "string", "format": "email"},
                            "password": {"type": "string", "format": "password"},
                        },
                        ["email", "password"],
                    ),
                    responses={
                        "201": {"description": "Account created; verification email sent"},
                        "400": {"description": "Invalid email or password"},
                        "409": {"description": "Email already registered"},
                        "502": {"description": "Verification email delivery failed"},
                    },
                )
            },
            "/auth/verify-email/": {
                "post": operation(
                    "Verify email and return a bearer token",
                    "Authentication",
                    requestBody=json_body(
                        {
                            "email": {"type": "string", "format": "email"},
                            "code": {"type": "string", "pattern": "^\\d{6}$"},
                        },
                        ["email", "code"],
                    ),
                    responses={
                        "200": {"description": "Email verified; access token returned"},
                        "400": {"description": "Code invalid or expired"},
                        "429": {"description": "Verification attempts exceeded"},
                    },
                )
            },
            "/auth/resend-verification/": {
                "post": operation(
                    "Resend an eligible email verification code",
                    "Authentication",
                    requestBody=json_body(
                        {"email": {"type": "string", "format": "email"}},
                        ["email"],
                    ),
                    responses={"202": {"description": "Request accepted"}},
                )
            },
            "/auth/login/": {
                "post": operation(
                    "Log in using a verified email account",
                    "Authentication",
                    requestBody=json_body(
                        {
                            "email": {"type": "string", "format": "email"},
                            "password": {"type": "string", "format": "password"},
                        },
                        ["email", "password"],
                    ),
                    responses={
                        "200": {"description": "Access token returned"},
                        "401": {"description": "Invalid credentials"},
                        "403": {"description": "Email must be verified"},
                    },
                )
            },
            "/auth/logout/": {
                "post": operation(
                    "Revoke the current bearer token",
                    "Authentication",
                    security=[{"BearerAuth": []}],
                    responses={"200": {"description": "Token revoked"}},
                )
            },
            "/onramp/": {
                "post": operation(
                    "Create an on-ramp STK Push order",
                    "Payments",
                    security=auth_or_api_key,
                    requestBody=json_body(
                        {
                            "amount_kes": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 250000,
                            },
                            "phone_number": {"type": "string", "example": "0712345678"},
                        },
                        ["amount_kes", "phone_number"],
                    ),
                    responses={
                        "202": {"description": "STK request accepted for processing"},
                        "400": {"description": "Invalid request"},
                        "401": {"description": "Authentication required"},
                        "502": {"description": "M-Pesa request failed"},
                    },
                )
            },
            "/offramp/": {
                "post": operation(
                    "Create an off-ramp B2C payout order",
                    "Payments",
                    security=auth_or_api_key,
                    requestBody=json_body(
                        {
                            "amount_kes": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 250000,
                            },
                            "phone_number": {"type": "string", "example": "0712345678"},
                            "crypto_tx_hash": {"type": "string"},
                        },
                        ["amount_kes", "phone_number", "crypto_tx_hash"],
                    ),
                    responses={
                        "202": {"description": "Payout request accepted for processing"},
                        "401": {"description": "Authentication required"},
                        "503": {"description": "Off-ramp is disabled"},
                    },
                )
            },
            "/orders/{order_id}/": {
                "parameters": [
                    {
                        "name": "order_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string", "format": "uuid"},
                    }
                ],
                "get": operation(
                    "Get an order (users can only access their own orders)",
                    "Payments",
                    security=auth_or_api_key,
                    responses={
                        "200": {"description": "Order details"},
                        "401": {"description": "Authentication required"},
                        "404": {"description": "Order not found"},
                    },
                ),
            },
            "/callbacks/stk/": {
                "post": operation(
                    "Safaricom STK Push callback",
                    "Callbacks",
                    security=[{"CallbackToken": []}],
                    requestBody={
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "description": "Safaricom STK callback payload.",
                                }
                            }
                        },
                    },
                    responses={"200": {"description": "Callback acknowledged"}},
                )
            },
            "/callbacks/b2c/result/": {
                "post": operation(
                    "Safaricom B2C result callback",
                    "Callbacks",
                    security=[{"CallbackToken": []}],
                    requestBody={
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "description": "Safaricom B2C result payload."}
                            }
                        },
                    },
                    responses={"200": {"description": "Callback acknowledged"}},
                )
            },
            "/callbacks/b2c/timeout/": {
                "post": operation(
                    "Safaricom B2C timeout callback",
                    "Callbacks",
                    security=[{"CallbackToken": []}],
                    requestBody={
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "description": "Safaricom B2C timeout payload."}
                            }
                        },
                    },
                    responses={"200": {"description": "Timeout acknowledged"}},
                )
            },
        },
    }
    return JsonResponse(spec)


def swagger_ui(request):
    schema_url = reverse("openapi-schema")
    html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>ElementPay API docs</title>
    <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css">
  </head>
  <body>
    <div id="swagger-ui"></div>
    <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
    <script>
      window.onload = () => SwaggerUIBundle({{
        url: "{schema_url}",
        dom_id: "#swagger-ui",
        deepLinking: true,
        persistAuthorization: false
      }});
    </script>
  </body>
</html>"""
    return HttpResponse(html)
