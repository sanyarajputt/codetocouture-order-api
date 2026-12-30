# Order Management API

FastAPI + SQLAlchemy. PostgreSQL in deployment, SQLite by default locally.

## Run locally (Python 3.12)
    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    export API_KEY=choose-a-secret
    alembic upgrade head
    uvicorn app.main:app --reload

Swagger docs: http://localhost:8000/docs. Tests: `python -m pytest` (set `TEST_DATABASE_URL` to use a disposable Postgres database; tables are dropped).

## Docker
    docker build -t order-api .
    docker run -p 8000:8000 -e API_KEY=choose-a-secret order-api

## Deploy (e.g. Render)
- Build: `pip install -r requirements.txt`
- Start: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Environment: `API_KEY`, `DATABASE_URL` (Postgres), `PYTHON_VERSION=3.12.8`

## Endpoints
| Method | Path | Key needed |
|---|---|---|
| POST | /orders | yes |
| GET | /orders?status=&limit=&offset= | yes |
| GET | /orders/{id} | yes |
| PATCH | /orders/{id} | yes |
| POST | /orders/{id}/cancel | yes |

## Design choices
- Status flow: pending to paid to shipped; pending or paid can be cancelled.
- Items and customer are editable only while pending.
- Cancel keeps the record instead of deleting it.
- Money is stored as integer paise to avoid rounding errors.
- Business rules live in `services.py`, separate from HTTP handling.

## Idempotency
Send an `Idempotency-Key` header on `POST /orders`. The same key and body returns the original order (in its current state); a different body returns 422. The key's primary-key constraint handles concurrent requests. Keys do not expire.

## Errors and concurrency
Failed transactions are rolled back. Conflicting or stale writes return 409 (optimistic locking), database failures 503.

## Trade-offs
- One shared API key, with no users or roles.
- Reads also need the key, as orders contain customer data. Any key holder can see every order.
- Rate limiting is not implemented.
- Offset pagination can shift if orders are added while paging.

System design: [DESIGN.md](DESIGN.md)
