# ElementPay Django backend MVP

This directory is an independent, backend-only Django API modeled on the existing ElementPay M-Pesa flows. It has no frontend or dashboard. It supports:

- On-ramp: create an order and request an M-Pesa STK Push.
- Off-ramp: create an order and request an M-Pesa B2C payout to a Kenyan mobile number.
- Provider callbacks: update order status and retain the M-Pesa receipt/reference.
- Order lookup and a public health endpoint.
- A default mock mode that makes no requests to Safaricom.

The MVP tracks fiat payment orders; it does not connect to a blockchain, quote token/fiat exchange rates, settle smart contracts, or verify crypto transactions. Off-ramp must only be enabled behind a trusted service that independently verifies the crypto deposit before calling this API.

## Run locally

```bash
cd django_elementpay
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set a private `ELEMENTPAY_API_KEY` and a long random `DJANGO_SECRET_KEY` in `.env`. The default `MPESA_MODE=mock` creates clearly labeled mock provider responses and never attempts a real payment. Then run:

```bash
python manage.py migrate
python manage.py runserver
```

The local database is SQLite. For deployment, use a production database, HTTPS, a production WSGI/ASGI server, and secure secret management. Do not use Django's development server in production.

## API

All amounts are whole KES, between 1 and 250,000. Kenyan numbers can be provided as `07...`, `01...`, or `254...`; the API stores them in `254...` format. Trusted server-to-server callers can continue using `X-API-Key`. Customer accounts use email/password, a one-time email verification code, and revocable bearer access tokens.

### Interactive API docs

Start Django and open `http://127.0.0.1:8000/api/docs/`. Swagger UI is loaded from the Swagger UI CDN, while its OpenAPI document is served locally at `/api/schema/`. The browser needs internet access to load the Swagger UI assets. Use the **Authorize** button for a bearer token or trusted API key, then select an endpoint and **Try it out**. Authorization is not persisted between page loads.

### Accounts

Configure SMTP2GO in `.env` before registration. Verification email delivery uses the dedicated asynchronous SMTP2GO service in `payments/services/smtp2go.py`:

```dotenv
SMTP_SERVER=mail.smtp2go.com
SMTP_PORT=2525
SMTP_USERNAME=your-smtp2go-smtp-username
SMTP_PASSWORD=your-smtp2go-smtp-password
SMTP_START_TLS=true
SMTP_TIMEOUT=15
SENDER_EMAIL=ElementPay <a-sender-address-verified-with-smtp2go@example.com>
```

Use SMTP credentials (not an SMTP2GO API key) and set `SENDER_EMAIL` to a sender/domain verified with SMTP2GO. Never commit SMTP credentials. Verification codes expire after 10 minutes, are limited to five attempts, and can be re-sent after 60 seconds by default. These limits can be adjusted with the `AUTH_EMAIL_OTP_*` settings.

- `POST /api/v1/auth/register/` — JSON `{"email":"person@example.com","password":"..."}`. Creates an inactive account and emails a six-digit verification code.
- `POST /api/v1/auth/verify-email/` — JSON `{"email":"person@example.com","code":"123456"}`. Verifies the email and returns an access token.
- `POST /api/v1/auth/resend-verification/` — JSON `{"email":"person@example.com"}`. Requests another code without disclosing whether an account exists.
- `POST /api/v1/auth/login/` — JSON `{"email":"person@example.com","password":"..."}`. Returns an access token for a verified user.
- `POST /api/v1/auth/logout/` — send `Authorization: Bearer <access_token>` to revoke that token.

Use the returned token on customer payment and order endpoints:

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

Orders created with a user token are owned by that account; users can only look up their own orders. The legacy API key remains available to trusted backend integrations and can access all orders. Access tokens are opaque, stored hashed, and expire after 30 days by default.

### `POST /api/v1/onramp/`

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

Trusted backend integrations may use `X-API-Key` instead.

```json
{
  "amount_kes": 500,
  "phone_number": "0712345678"
}
```

Returns `202` with the created order and STK response. The user completes payment on their phone; M-Pesa posts the result to the configured callback.

### `POST /api/v1/offramp/`

Requires `ENABLE_OFFRAMP=true` and either a verified user's bearer token or the API key. Keep it disabled until an authenticated upstream component verifies the crypto deposit.

```json
{
  "amount_kes": 500,
  "phone_number": "0712345678",
  "crypto_tx_hash": "0x..."
}
```

The transaction hash is recorded for traceability; this app does **not** validate it or confirm chain finality. A `202` means the B2C request was accepted for processing, not that the recipient has received funds. Final status comes from the callback.

### `GET /api/v1/orders/<uuid>/`

Returns the order status; requires a bearer token (only for that user's orders) or the API key (trusted backend access).

### Callbacks

Register these publicly reachable HTTPS URLs with Safaricom, matching the `.env` callback settings:

- `POST /api/v1/callbacks/stk/?token=<MPESA_CALLBACK_TOKEN>` — STK Push result.
- `POST /api/v1/callbacks/b2c/result/?token=<MPESA_CALLBACK_TOKEN>` — B2C payout result.
- `POST /api/v1/callbacks/b2c/timeout/?token=<MPESA_CALLBACK_TOKEN>` — B2C queue timeout.

The app adds this secret token to live callback URLs and rejects callback requests without it. Keep the token private. `GET /api/v1/health/` is public and returns service health.

## Live M-Pesa setup

Use `MPESA_MODE=sandbox` or `MPESA_MODE=production`, then configure consumer key/secret, shortcode, passkey, callback URLs and token, and the Safaricom public certificate plus B2C initiator credentials. Set `MPESA_BASE_URL` for the environment. The certificate path is local to the Django service and should be provisioned securely. Set `ENABLE_OFFRAMP=true` only after a trusted deposit-verification workflow and payout controls are in place.

## Tests

```bash
python manage.py test payments
```
