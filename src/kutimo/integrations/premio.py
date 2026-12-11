from uuid import UUID

from aio_pika import DeliveryMode, Message
from aio_pika.abc import AbstractExchange
from pamqp.commands import Basic

METRIC_ROUTING_KEY = "metric.updated"


class MetricDeliveryNotConfirmed(RuntimeError):
    """The broker did not acknowledge a routed delivery."""


class RabbitMetricPublisher:
    def __init__(self, exchange: AbstractExchange) -> None:
        self._exchange = exchange

    async def publish(self, event_id: UUID, payload: bytes) -> None:
        confirmation = await self._exchange.publish(
            Message(
                payload,
                content_type="application/json",
                delivery_mode=DeliveryMode.PERSISTENT,
                message_id=str(event_id),
            ),
            routing_key=METRIC_ROUTING_KEY,
            mandatory=True,
            timeout=10,
        )
        if not isinstance(confirmation, Basic.Ack):
            raise MetricDeliveryNotConfirmed
