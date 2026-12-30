# Reliable Shopify webhook processing

![Architecture](docs/architecture.png)

## Receive and store
1. Shopify sends `orders/create` and `products/update` over HTTPS to one endpoint.
2. The receiver verifies `X-Shopify-Hmac-Sha256` against the raw request body and rejects failures with 401.
3. It inserts the event (webhook ID, topic, shop, payload, status) into an inbox table and commits.
4. **Acknowledgement guarantee:** it returns 200 only after the commit succeeds, so every acknowledged event is durably stored. If the commit fails, it returns an error and Shopify redelivers.

No business logic runs in the request, so a slow downstream service cannot cause Shopify timeouts.

## Relay and queue
A relay publishes the IDs of unpublished inbox rows to the queue, then marks them published. If the queue is down, events wait in the database.

**Relay crash:** if the relay publishes a message but crashes before marking the row, it publishes the same event again after restarting. Delivery is therefore at least once, and workers must handle duplicates safely.

## Worker claiming
Before processing, a worker claims the inbox row in a short transaction: it selects the row with `SELECT ... FOR UPDATE SKIP LOCKED`, sets its status to `processing` with a lease expiry, and commits. Other workers cannot claim a row while its lease is valid.

The lock is not held during downstream calls. If a worker crashes, a scheduled sweep requeues rows with expired leases. A slow worker could still overlap with its replacement, so handlers must be idempotent.

## Retries and dead-letter queue
- **Temporary failures** (timeouts, network errors, 429, 5xx) retry with exponential backoff and jitter, for example after 1 min, 5 min, 30 min, 2 h and 6 h. Respect `Retry-After` when provided.
- **Permanent failures** (invalid payload, most other 4xx) go straight to the dead-letter queue.
- **Retries are bounded:** after the five retries, the event goes to the dead-letter queue. The attempt count is stored in the inbox, and crashes count too, so a poison event cannot retry forever.

A queue message is acknowledged only after the outcome (success, scheduled retry or dead letter) is safely recorded. After the cause is fixed, a dead-lettered event can be manually replayed: its status and attempt count are reset and it is requeued.

## Duplicate prevention and idempotency
- A unique constraint on `X-Shopify-Webhook-Id` discards redeliveries, which are still answered with 200.
- Workers skip events already marked processed.
- Handlers upsert by shop and Shopify resource ID.
- Downstream calls carry a stable idempotency key. If a service does not support one, check whether the action already happened before repeating it.
- For product updates, ignore a payload whose `updated_at` is older than the stored one, as events can arrive out of order.

## Reconciliation
Shopify's own retries are limited, so a scheduled job compares recently updated records from the Admin API with local records. It inserts anything missing or outdated into the inbox, so it follows the same processing path. These events have no webhook ID, so they are keyed on shop, resource ID and `updated_at`. Idempotent upserts and downstream keys, based on the resource and action, handle overlap with a webhook.

## Security
- Accept and send data only over TLS, including database and queue connections.
- Keep the HMAC secret and API credentials in a secrets manager or protected environment variables, never in Git. Rotate them when needed.
- Compare HMAC values in constant time.
- Restrict access to the inbox and dead-letter queue, encrypt stored data and delete old payloads on a retention schedule.
- Redact names, emails, addresses, tokens and secrets from logs. Log event IDs instead of payloads.

## Monitoring
- HMAC failures and non-200 responses from the receiver
- Age of the oldest unprocessed event and queue depth
- Processing failure and retry rates, and expired leases
- Any item in the dead-letter queue (alert)
- A sudden drop in incoming events, which may mean a subscription was removed
- Mismatches found by reconciliation