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

All amounts are whole KES, between 1 and 250,000. Kenyan numbers can be provided as `07...`, `01...`, or `254...`; the API stores them in `254...` format. Authenticated requests use `X-API-Key`.

### `POST /api/v1/onramp/`

```http
X-API-Key: your-private-api-key
Content-Type: application/json
```

```json
{
  "amount_kes": 500,
  "phone_number": "0712345678"
}
```

Returns `202` with the created order and STK response. The user completes payment on their phone; M-Pesa posts the result to the configured callback.

### `POST /api/v1/offramp/`

Requires `ENABLE_OFFRAMP=true` and the API key. Keep it disabled until an authenticated upstream component verifies the crypto deposit.

```json
{
  "amount_kes": 500,
  "phone_number": "0712345678",
  "crypto_tx_hash": "0x..."
}
```

The transaction hash is recorded for traceability; this app does **not** validate it or confirm chain finality. A `202` means the B2C request was accepted for processing, not that the recipient has received funds. Final status comes from the callback.

### `GET /api/v1/orders/<uuid>/`

Returns the order status; requires `X-API-Key`.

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
