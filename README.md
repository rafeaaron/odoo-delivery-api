# Delivery API

REST service between a Flutter driver app and Odoo 18. A learning demo, not production code.

    Flutter app -> this service (FastAPI) -> Odoo (JSON-RPC) -> PostgreSQL

The app gets its own short-lived token and never sees Odoo credentials.
Contract: `postman/specs/openapi.yaml`.

## Run

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    cp .env.example .env        # then fill it in
    .venv/bin/python -m uvicorn app.main:app --reload

Swagger UI: http://localhost:8000/docs

## Test

    .venv/bin/python -m pytest

Tests use a stand-in Odoo, so Odoo does not need to be running.

## Confirming a delivery

`POST /deliveries/{id}/confirm` (multipart: photo, latitude, longitude) saves the proof in Odoo
first and validates second, so the app can safely resend after a timeout.
No SMS is sent to the customer. If Odoo asks any other question (such as a backorder), the API
returns 409.

## Demo limits

- The duplicate guard only covers a single server process.
- One driver account, set in `.env`.
- Lists every open outgoing delivery; there is no per-driver assignment yet.
- No rate limit on login.
