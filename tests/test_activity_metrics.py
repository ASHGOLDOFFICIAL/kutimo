import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from grpc import StatusCode
from grpc.aio import AioRpcError, insecure_channel
from httpx import AsyncClient, MockTransport, Request, Response
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.records import ActivityEntry, ActivityRepository
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateRepository,
    ActivityTemplateVersion,
)
from kutimo.auth.access_tokens import AccessTokenSettings, AccessTokenVerifier
from kutimo.catalogue.categories import Category, CategoryRepository
from kutimo.integrations.rajtigo import Rajtigo
from kutimo.main import serve
from kutimo.metrics.activity_metrics import (
    MetricAggregation,
    MetricDefinitions,
    backfill_next,
)
from kutimo.metrics.outbox import publish_next
from kutimo.rpc.v1 import metric_pb2 as pb
from kutimo.rpc.v1.metric_pb2_grpc import MetricDefinitionAdminServiceStub


async def _published_template(
    connection: AsyncConnection,
) -> ActivityTemplateVersion:
    category = Category(uuid4(), "Learning", "Study")
    await CategoryRepository(connection).add(category)
    templates = ActivityTemplateRepository(connection)
    draft = await templates.create(
        ActivityTemplateDetails(
            category.id,
            "Study session",
            "Log study time.",
            ActivityFields(
                (
                    ActivityField(
                        "duration", "Minutes", FieldType.FLOAT, True, unit="min"
                    ),
                    ActivityField("notes", "Notes", FieldType.STRING, False),
                )
            ),
        )
    )
    assert await templates.publish(draft.template_id, draft.version)
    return draft


class CapturedEvents:
    def __init__(self) -> None:
        self.values: dict[str, list[tuple[int, str]]] = {}

    async def publish(self, event_id: UUID, payload: bytes) -> None:
        event = json.loads(payload)
        assert event["eventId"] == str(event_id)
        self.values.setdefault(event["metricKey"], []).append(
            (event["version"], event["value"])
        )


@pytest.mark.integration
async def test_activity_metrics_backfill_and_follow_concurrent_activity_corrections(
    migrated_postgres: URL,
) -> None:
    engine = create_async_engine(migrated_postgres)
    try:
        # Given an older record and new lifetime count and sum definitions.
        owner = str(uuid4())
        occurred = datetime.now(UTC) - timedelta(days=10)
        async with engine.begin() as connection:
            template = await _published_template(connection)
            activity = await ActivityRepository(connection).create(
                owner,
                ActivityEntry(
                    template.template_id, template.version, occurred, {"duration": 12.5}
                ),
            )
            definitions = MetricDefinitions(connection)
            count = await definitions.create(
                "study_sessions", template.template_id, MetricAggregation.COUNT, None
            )
            total = await definitions.create(
                "study_minutes", template.template_id, MetricAggregation.SUM, "duration"
            )
            assert count is not None and total is not None
            with pytest.raises(ValueError, match="numeric field"):
                await definitions.create(
                    "study_notes", template.template_id, MetricAggregation.SUM, "notes"
                )
        while await backfill_next(engine):
            pass

        # When new sessions are created concurrently, then an old session is corrected and deleted.
        async def create_session(minutes: float) -> None:
            async with engine.begin() as connection:
                await ActivityRepository(connection).create(
                    owner,
                    ActivityEntry(
                        template.template_id,
                        template.version,
                        occurred,
                        {"duration": minutes},
                    ),
                )

        await asyncio.gather(create_session(2.5), create_session(2.5))
        async with engine.begin() as connection:
            activities = ActivityRepository(connection)
            assert await activities.update(owner, activity.id, values={"duration": 10})
            assert await activities.delete(owner, activity.id)
            current = await MetricDefinitions(connection).get(total.id)
            assert current is not None and current.backfill_complete
            incompatible = replace(
                template.details,
                fields=ActivityFields(
                    (
                        ActivityField(
                            "duration", "Hours", FieldType.FLOAT, True, unit="h"
                        ),
                    )
                ),
            )
            templates = ActivityTemplateRepository(connection)
            replacement = await templates.create_replacement(
                template.template_id, incompatible
            )
            assert replacement is not None
            assert await templates.publish(replacement.template_id, replacement.version)
            await activities.create(
                owner,
                ActivityEntry(
                    replacement.template_id,
                    replacement.version,
                    occurred,
                    {"duration": 1},
                ),
            )

        # Then counts include the new version, while sums keep their original unit.
        publisher = CapturedEvents()
        while await publish_next(engine, publisher):
            pass
        assert publisher.values["study_sessions"] == [
            (1, "1"),
            (2, "2"),
            (3, "3"),
            (4, "2"),
            (5, "3"),
        ]
        assert publisher.values["study_minutes"] == [
            (1, "12.5"),
            (2, "15"),
            (3, "17.5"),
            (4, "15"),
            (5, "5"),
        ]
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_metric_definition_admin_requires_rajtigo_permission(
    migrated_postgres: URL,
) -> None:
    engine = create_async_engine(migrated_postgres)
    try:
        # Given a published template and an authenticated caller without admin rights.
        async with engine.begin() as connection:
            template = await _published_template(connection)
        user = str(uuid4())
        key = generate_private_key(SECP256R1())
        issuer = "https://autentigo.example"
        verifier = AccessTokenVerifier(
            AccessTokenSettings(
                algorithm="ES256",
                issuer=issuer,
                access_public_key_pem=key.public_key()
                .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
                .decode(),
            )
        )
        now = int(datetime.now(UTC).timestamp())
        token = jwt.encode(
            {"iss": issuer, "sub": user, "iat": now, "exp": now + 300},
            key,
            algorithm="ES256",
        )
        metadata = (("authorization", f"Bearer {token}"),)
        permission = "kutimo.metric_definitions_manage"
        granted = False

        def check(request: Request) -> Response:
            assert request.url.path == f"/v1/users/{user}:checkPermission"
            assert request.headers["Authorization"] == f"Bearer {token}"
            assert json.loads(request.content) == {"permission": permission}
            return Response(
                200, json={"user": user, "permission": permission, "granted": granted}
            )

        async with (
            AsyncClient(
                base_url="https://rajtigo.example/v1", transport=MockTransport(check)
            ) as upstream,
            serve(
                "127.0.0.1:0",
                engine,
                verifier,
                rajtigo=Rajtigo(upstream),
                metric_definitions_permission=permission,
            ) as port,
            insecure_channel(f"127.0.0.1:{port}") as channel,
        ):
            # When the caller requests creation before and after receiving the permission.
            admin = MetricDefinitionAdminServiceStub(channel)
            request = pb.CreateMetricDefinitionRequest(
                metric_definition=pb.MetricDefinition(
                    metric_key=f"sessions-{template.template_id}",
                    activity_template=f"activityTemplates/{template.template_id}",
                    aggregation=pb.METRIC_AGGREGATION_COUNT,
                )
            )
            with pytest.raises(AioRpcError) as denied:
                await admin.CreateMetricDefinition(request, metadata=metadata)
            granted = True
            saved = await admin.CreateMetricDefinition(request, metadata=metadata)
            current = await admin.GetMetricDefinition(
                pb.GetMetricDefinitionRequest(name=saved.name), metadata=metadata
            )
            with pytest.raises(AioRpcError) as duplicate:
                await admin.CreateMetricDefinition(request, metadata=metadata)

        # Then only the authorized request created a definition and queued backfill.
        assert denied.value.code() == StatusCode.PERMISSION_DENIED
        assert duplicate.value.code() == StatusCode.ALREADY_EXISTS
        assert saved == current
        assert not saved.backfill_complete
    finally:
        await engine.dispose()
