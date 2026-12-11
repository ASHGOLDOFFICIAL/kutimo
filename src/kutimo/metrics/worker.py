import asyncio
import logging
import signal
from contextlib import suppress
from typing import Annotated

from aio_pika import connect
from aio_pika.exceptions import AMQPException
from pydantic import Field, SecretStr, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from kutimo.database import DatabaseSettings
from kutimo.integrations.premio import MetricDeliveryNotConfirmed, RabbitMetricPublisher
from kutimo.metrics.activity_metrics import backfill_next
from kutimo.metrics.outbox import publish_next

logger = logging.getLogger(__name__)


class PremioSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PREMIO_", hide_input_in_errors=True)

    rabbitmq_url: Annotated[SecretStr, Field(min_length=1)]
    exchange: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

    @classmethod
    def from_environment(cls) -> "PremioSettings":
        return cls()  # pyright: ignore[reportCallIssue]


async def _wait(shutdown: asyncio.Event, seconds: float) -> None:
    with suppress(TimeoutError):
        await asyncio.wait_for(shutdown.wait(), timeout=seconds)


async def run_worker(
    engine: AsyncEngine, settings: PremioSettings, shutdown: asyncio.Event
) -> None:
    while not shutdown.is_set():
        try:
            connection = await connect(
                settings.rabbitmq_url.get_secret_value(), timeout=10
            )
            async with connection:
                channel = await connection.channel(
                    publisher_confirms=True, on_return_raises=True
                )
                # The producer does not have permission to declare exchanges.
                exchange = await channel.get_exchange(settings.exchange, ensure=False)
                publisher = RabbitMetricPublisher(exchange)
                while not shutdown.is_set():
                    if not await publish_next(engine, publisher):
                        await _wait(shutdown, 1)
        except (
            AMQPException,
            OSError,
            SQLAlchemyError,
            MetricDeliveryNotConfirmed,
        ) as error:
            logger.warning("Metric publisher will retry (%s)", type(error).__name__)
            await _wait(shutdown, 5)


async def run_backfill(engine: AsyncEngine, shutdown: asyncio.Event) -> None:
    while not shutdown.is_set():
        try:
            if not await backfill_next(engine):
                await _wait(shutdown, 1)
        except SQLAlchemyError as error:
            logger.warning("Metric backfill will retry (%s)", type(error).__name__)
            await _wait(shutdown, 5)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = PremioSettings.from_environment()
    engine = create_async_engine(
        DatabaseSettings.from_environment().sqlalchemy_url(),
        connect_args={"connect_timeout": 5},
        pool_pre_ping=True,
    )
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for termination_signal in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(termination_signal, shutdown.set)
    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(run_backfill(engine, shutdown))
            tasks.create_task(run_worker(engine, settings, shutdown))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
