import json
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.metrics.outbox import MetricIdentity, publish_next, record_snapshot


class Publisher:
    def __init__(self) -> None:
        self.deliveries: list[tuple[UUID, bytes]] = []
        self.fail = False

    async def publish(self, event_id: UUID, payload: bytes) -> None:
        self.deliveries.append((event_id, payload))
        if self.fail:
            raise ConnectionError("broker unavailable")


@pytest.mark.integration
async def test_a_failed_delivery_retries_the_same_metric_event(
    migrated_postgres: URL,
) -> None:
    # Given a committed metric and a publisher that fails on the first attempt.
    engine = create_async_engine(migrated_postgres)
    try:
        identity = MetricIdentity("kutimo", uuid4(), "study-hours")
        async with engine.begin() as connection:
            first = await record_snapshot(connection, identity, Decimal("12.50"))
            unchanged = await record_snapshot(connection, identity, Decimal("12.5"))

        # When delivery fails and the worker retries.
        publisher = Publisher()
        publisher.fail = True
        with pytest.raises(ConnectionError, match="broker unavailable"):
            await publish_next(engine, publisher)
        publisher.fail = False
        assert await publish_next(engine, publisher)

        # Then the retry has the same event ID and payload and is removed after confirmation.
        assert first == 1
        assert unchanged is None
        [(first_id, first_body), (retry_id, retry_body)] = publisher.deliveries
        assert (first_id, first_body) == (retry_id, retry_body)
        assert json.loads(first_body) == {
            "eventId": str(first_id),
            "schemaVersion": 1,
            "applicationId": identity.application_id,
            "userId": str(identity.user_id),
            "metricKey": identity.metric_key,
            "value": "12.5",
            "version": 1,
            "occurredAt": json.loads(first_body)["occurredAt"],
        }
        assert not await publish_next(engine, publisher)
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_metric_and_event_roll_back_together_and_a_decrease_advances_version(
    migrated_postgres: URL,
) -> None:
    # Given a committed initial metric.
    engine = create_async_engine(migrated_postgres)
    try:
        identity = MetricIdentity("kutimo", uuid4(), "study-hours")
        async with engine.begin() as connection:
            assert await record_snapshot(connection, identity, Decimal(10)) == 1

        # When a decrease is rolled back and another decrease is committed.
        async with engine.connect() as connection:
            transaction = await connection.begin()
            assert await record_snapshot(connection, identity, Decimal(8)) == 2
            await transaction.rollback()
        async with engine.begin() as connection:
            assert await record_snapshot(connection, identity, Decimal(7)) == 2

        # Then only the committed absolute values are published.
        publisher = Publisher()
        assert await publish_next(engine, publisher)
        assert await publish_next(engine, publisher)
        assert not await publish_next(engine, publisher)
        events = [json.loads(payload) for _, payload in publisher.deliveries]
        assert [(event["version"], event["value"]) for event in events] == [
            (1, "10"),
            (2, "7"),
        ]
    finally:
        await engine.dispose()
