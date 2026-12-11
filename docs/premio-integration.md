# Premio metric publishing

Kutimo publishes the existing Premio `MetricUpdated` v1 contract as JSON to
the `metric.updated` routing key. The worker publishes to a provisioned direct
exchange bound to Premio's ingestion queue. The exchange must be mapped to
Kutimo's application ID in Premio. Give Kutimo a dedicated broker account
with write permission on its exchange.

A metric calculation must serialize source changes and snapshot calculation
for the same identity before reading source records. Call `record_snapshot`
inside the transaction with the source change and pass the new absolute value.
The first snapshot has version 1. A changed value advances its version,
including a decrease. Repeating the same value creates no event. The snapshot
and event commit together.

The outbox retains the original event body and UUID. The worker uses publisher
confirms, mandatory routing, and persistent messages. It removes an event
only after a routed message is confirmed. A failure after confirmation can
cause duplicate delivery with the same event ID and version. Premio handles
that duplicate.

Apply the database migrations, set `PREMIO_RABBITMQ_URL` and `PREMIO_EXCHANGE`,
and start the worker:

```sh
podman compose --profile rewards up -d metric-publisher
```

The exchange and broker credentials must be provisioned before the worker
starts. The worker uses the same PostgreSQL database as the gRPC API.

## Define activity metrics

Configure `RAJTIGO_METRIC_DEFINITIONS_PERMISSION` with the provisioned Rajtigo
permission, such as `kutimo.metric_definitions_manage`. The gRPC
`MetricDefinitionAdminService` supports create, get, and list.

Create a definition with a unique `metric_key`, a published `activity_template`,
and an aggregation:

- `METRIC_AGGREGATION_COUNT` counts all non-deleted records for that template,
  across its versions.
- `METRIC_AGGREGATION_SUM` sums `field_key` from non-deleted records. The
  published field must be numeric. Kutimo fixes its unit at definition creation
  and includes numeric fields with that key and unit from other template versions.
  Missing values contribute nothing.

These are lifetime totals for the individual user. Changes to activity dates
alone do not affect them. Removing the final matching record sets an existing
total to zero. Defining a metric queues a resumable backfill for owners with
active records. `backfill_complete` reports whether Kutimo has finished
calculating and queuing those snapshots. RabbitMQ delivery can finish later.

Definitions are immutable. Use a new key for a different calculation so that
an existing Premio award keeps the same meaning. Bind the producer exchange
to the `kutimo` application ID in Premio.
