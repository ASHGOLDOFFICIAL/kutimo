import asyncio
import signal
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Annotated

import grpc.aio
from cryptography.exceptions import UnsupportedAlgorithm
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection
from httpx import AsyncClient
from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from kutimo.activities.rpc_admin import ActivityTemplateAdministration
from kutimo.activities.rpc_service import ActivityService
from kutimo.auth.access_tokens import AccessTokenSettings, AccessTokenVerifier
from kutimo.catalogue.rpc_service import CategoryService
from kutimo.database import DatabaseSettings
from kutimo.habits.rpc_admin import HabitTemplateAdministration
from kutimo.habits.rpc_service import HabitService
from kutimo.integrations.rajtigo import Rajtigo, RajtigoSettings
from kutimo.metrics.rpc_admin import MetricDefinitionAdministration
from kutimo.rpc.context import RpcContext
from kutimo.rpc.v1 import (
    activity_pb2,
    activity_pb2_grpc,
    category_pb2,
    category_pb2_grpc,
    habit_pb2,
    habit_pb2_grpc,
    metric_pb2,
    metric_pb2_grpc,
)


class GrpcSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GRPC_")

    host: Annotated[str, Field(min_length=1)]
    port: Annotated[int, Field(ge=1, le=65535)]

    @classmethod
    def from_environment(cls) -> "GrpcSettings":
        return cls()  # pyright: ignore[reportCallIssue]


@asynccontextmanager
async def serve(
    address: str,
    engine: AsyncEngine | None,
    verifier: AccessTokenVerifier | None,
    *,
    rajtigo: Rajtigo | None = None,
    activity_templates_permission: str | None = None,
    categories_permission: str | None = None,
    habit_templates_permission: str | None = None,
    metric_definitions_permission: str | None = None,
) -> AsyncGenerator[int]:
    server = grpc.aio.server()
    request_context = RpcContext(engine, verifier, rajtigo)
    activity_pb2_grpc.add_ActivityServiceServicer_to_server(
        ActivityService(request_context), server
    )
    activity_pb2_grpc.add_ActivityTemplateAdminServiceServicer_to_server(
        ActivityTemplateAdministration(request_context, activity_templates_permission),
        server,
    )
    category_pb2_grpc.add_CategoryServiceServicer_to_server(
        CategoryService(request_context, categories_permission), server
    )
    habit_pb2_grpc.add_HabitServiceServicer_to_server(
        HabitService(request_context), server
    )
    habit_pb2_grpc.add_HabitTemplateAdminServiceServicer_to_server(
        HabitTemplateAdministration(request_context, habit_templates_permission), server
    )
    metric_pb2_grpc.add_MetricDefinitionAdminServiceServicer_to_server(
        MetricDefinitionAdministration(request_context, metric_definitions_permission),
        server,
    )
    health_service = health.aio.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_service, server)
    service_names = tuple(
        service.full_name
        for descriptor in (
            activity_pb2.DESCRIPTOR,
            category_pb2.DESCRIPTOR,
            habit_pb2.DESCRIPTOR,
            metric_pb2.DESCRIPTOR,
        )
        for service in descriptor.services_by_name.values()
    )
    reflection.enable_server_reflection(
        (*service_names, health.SERVICE_NAME, reflection.SERVICE_NAME), server
    )
    port = server.add_insecure_port(address)
    await server.start()
    try:
        for service_name in service_names:
            await health_service.set(
                service_name, health_pb2.HealthCheckResponse.SERVING
            )
        yield port
    finally:
        await health_service.enter_graceful_shutdown()
        await server.stop(grace=5)


async def main() -> None:
    settings = GrpcSettings.from_environment()
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for termination_signal in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(termination_signal, shutdown.set)

    try:
        engine = create_async_engine(
            DatabaseSettings.from_environment().sqlalchemy_url()
        )
    except ValidationError:
        engine = None
    try:
        verifier = AccessTokenVerifier(AccessTokenSettings.from_environment())
    except (ValueError, UnsupportedAlgorithm):
        verifier = None

    try:
        async with AsyncExitStack() as resources:
            rajtigo = None
            activity_templates_permission = None
            categories_permission = None
            habit_templates_permission = None
            metric_definitions_permission = None
            try:
                authorization = RajtigoSettings.from_environment()
            except ValidationError:
                pass
            else:
                client = await resources.enter_async_context(
                    AsyncClient(base_url=str(authorization.base_url), timeout=5.0)
                )
                rajtigo = Rajtigo(client)
                activity_templates_permission = (
                    authorization.activity_templates_permission
                )
                categories_permission = authorization.categories_permission
                habit_templates_permission = authorization.habit_templates_permission
                metric_definitions_permission = (
                    authorization.metric_definitions_permission
                )
            await resources.enter_async_context(
                serve(
                    f"{settings.host}:{settings.port}",
                    engine,
                    verifier,
                    rajtigo=rajtigo,
                    activity_templates_permission=activity_templates_permission,
                    categories_permission=categories_permission,
                    habit_templates_permission=habit_templates_permission,
                    metric_definitions_permission=metric_definitions_permission,
                )
            )
            await shutdown.wait()
    finally:
        if engine is not None:
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
