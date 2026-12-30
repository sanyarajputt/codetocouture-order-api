# Reliable Shopify webhook processing

![Architecture](docs/architecture.png)

## Receive and store
1. Shopify sends `orders/create` and `products/update` to one HTTPS endpoint.
2. The receiver verifies `X-Shopify-Hmac-Sha256` against the raw request body and rejects failures with 401.
3. It inserts the event (webhook ID, topic, shop, payload, status) into an inbox table, then returns 200. No business logic runs in the request, so a slow downstream cannot cause Shopify timeouts.
4. If the insert fails, it returns an error so Shopify redelivers.
5. A relay moves unsent rows to the queue. If the queue is down, events wait safely in the database.

## Retries
Workers acknowledge a job only after it succeeds. Temporary failures (timeouts, 429, 5xx) retry with exponential backoff and jitter, for example 1 min, 5 min, 30 min, 2 h, 6 h. Permanent failures, or jobs out of attempts, go to a dead-letter queue to be fixed and replayed.

Shopify's own retries are limited, so a scheduled job also compares recently updated records from the Admin API with ours to recover missed events.

## Avoiding double processing
- A unique constraint on `X-Shopify-Webhook-Id` discards redeliveries (still answered with 200).
- Delivery is at least once, so handlers must be idempotent: upsert by Shopify resource ID and pass an idempotency key to downstream calls.
- A worker claims a row atomically before processing; stale claims expire.
- For product updates, ignore a payload whose `updated_at` is older than the stored one, as events can arrive out of order.

## Monitoring
- HMAC failures and non-200 responses from the receiver
- Age of the oldest unprocessed event and queue depth
- Processing failure and retry rates
- Any item in the dead-letter queue (alert)
- A sudden drop in incoming events, which may mean the subscription was removed
- Mismatches found by the reconciliation job
