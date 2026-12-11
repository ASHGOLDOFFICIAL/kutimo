import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from grpc import StatusCode
from grpc.aio import AioRpcError, insecure_channel
from httpx import AsyncClient, MockTransport, Request, Response
from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.records import ActivityEntry, ActivityRepository
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateRepository,
)
from kutimo.auth.access_tokens import AccessTokenSettings, AccessTokenVerifier
from kutimo.catalogue.categories import Category, CategoryRepository
from kutimo.integrations.rajtigo import Rajtigo
from kutimo.main import serve
from kutimo.rpc.v1 import habit_pb2 as pb
from kutimo.rpc.v1.habit_pb2_grpc import HabitServiceStub, HabitTemplateAdminServiceStub


@pytest.mark.integration
async def test_published_count_and_sum_templates_create_private_versioned_habits(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Reading", "Reading activities")
    permission = "kutimo.habit_templates_manage"
    owner_id = str(uuid4())
    issuer = "https://autentigo.example"
    now = datetime.now(UTC)
    key = generate_private_key(SECP256R1())
    verifier = AccessTokenVerifier(
        AccessTokenSettings(
            algorithm="ES256",
            issuer=issuer,
            access_public_key_pem=key.public_key()
            .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
            .decode(),
        )
    )

    def bearer(subject: str) -> tuple[tuple[str, str], ...]:
        token = jwt.encode(
            {
                "iss": issuer,
                "sub": subject,
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=5)).timestamp()),
            },
            key,
            algorithm="ES256",
        )
        return (("authorization", f"Bearer {token}"),)

    owner = bearer(owner_id)
    other_user = bearer(str(uuid4()))
    checks = 0

    def check_permission(request: Request) -> Response:
        nonlocal checks
        checks += 1
        assert request.url.path == f"/v1/users/{owner_id}:checkPermission"
        assert request.headers["Authorization"] == owner[0][1]
        assert json.loads(request.content) == {"permission": permission}
        return Response(
            200, json={"user": owner_id, "permission": permission, "granted": True}
        )

    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)
            activities = ActivityTemplateRepository(connection)
            activity = await activities.create(
                ActivityTemplateDetails(
                    category.id,
                    "Reading session",
                    "Time spent reading",
                    ActivityFields(
                        (
                            ActivityField(
                                "minutes", "Minutes", FieldType.FLOAT, True, "min"
                            ),
                            ActivityField("title", "Title", FieldType.STRING, False),
                        )
                    ),
                )
            )
            assert await activities.publish(activity.template_id, activity.version)

        create = pb.CreateHabitTemplateRequest()
        details = create.habit_template.details
        details.category_id = str(category.id)
        details.activity_template = f"activityTemplates/{activity.template_id}"
        details.display_name = "Read regularly"
        details.rule.aggregation = pb.HABIT_AGGREGATION_COUNT
        details.rule.period = pb.HABIT_PERIOD_WEEKLY
        details.rule.lower.key = "target"
        details.rule.lower.display_name = "Goal"
        details.rule.lower.default_value = "3"

        # When
        async with (
            AsyncClient(
                base_url="https://rajtigo.example/v1",
                transport=MockTransport(check_permission),
            ) as upstream,
            serve(
                "127.0.0.1:0",
                engine,
                verifier,
                rajtigo=Rajtigo(upstream),
                habit_templates_permission=permission,
            ) as port,
            insecure_channel(f"127.0.0.1:{port}") as channel,
        ):
            admin = HabitTemplateAdminServiceStub(channel)
            client = HabitServiceStub(channel)
            count = await admin.CreateHabitTemplate(create, metadata=owner, timeout=3)
            await admin.PublishHabitTemplateVersion(
                pb.PublishHabitTemplateVersionRequest(name=f"{count.name}/versions/1"),
                metadata=owner,
                timeout=3,
            )
            details.display_name = "Read for longer"
            details.rule.aggregation = pb.HABIT_AGGREGATION_SUM
            details.rule.field_key = "title"
            details.rule.lower.default_value = "120"
            total = await admin.CreateHabitTemplate(create, metadata=owner, timeout=3)
            publish = pb.PublishHabitTemplateVersionRequest(
                name=f"{total.name}/versions/1"
            )
            with pytest.raises(AioRpcError) as bad_measurement:
                await admin.PublishHabitTemplateVersion(
                    publish, metadata=owner, timeout=3
                )
            edit = pb.UpdateHabitTemplateVersionRequest()
            edit.habit_template_version.name = publish.name
            edit.habit_template_version.details.rule.CopyFrom(details.rule)
            edit.habit_template_version.details.rule.field_key = "minutes"
            edit.update_mask.paths.append("details.rule")
            await admin.UpdateHabitTemplateVersion(edit, metadata=owner, timeout=3)
            await admin.PublishHabitTemplateVersion(publish, metadata=owner, timeout=3)
            discovered = await client.ListHabitTemplates(
                pb.ListHabitTemplatesRequest(filter=f'category_id = "{category.id}"'),
                metadata=owner,
                timeout=3,
            )
            habit_request = pb.CreateHabitRequest()
            habit_request.habit.habit_template = count.name
            habit_request.habit.template_version = count.version
            habit_request.habit.display_name = "My reading sessions"
            counted = await client.CreateHabit(habit_request, metadata=owner, timeout=3)
            # Given: three records satisfy one closed weekly period.
            this_monday = (now - timedelta(days=now.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            previous_monday = this_monday - timedelta(days=7)
            async with engine.begin() as connection:
                await connection.execute(
                    text("UPDATE habits SET created_at = :created_at WHERE id = :id"),
                    {
                        "created_at": previous_monday - timedelta(days=7),
                        "id": UUID(counted.name.removeprefix("habits/")),
                    },
                )
                activities = ActivityRepository(connection)
                for day in range(3):
                    await activities.create(
                        owner_id,
                        ActivityEntry(
                            activity.template_id,
                            activity.version,
                            previous_monday + timedelta(days=day, hours=12),
                            {"minutes": 20.0},
                        ),
                    )
            # When: progress and streak are evaluated for the current period.
            progress = await client.EvaluateHabit(
                pb.EvaluateHabitRequest(name=counted.name),
                metadata=owner,
                timeout=3,
            )
            habit_request.habit.habit_template = total.name
            habit_request.habit.display_name = "My reading time"
            habit_request.habit.goal_parameters["target"] = "42.5"
            measured = await client.CreateHabit(
                habit_request, metadata=owner, timeout=3
            )
            lookup = pb.GetHabitRequest(name=measured.name)
            with pytest.raises(AioRpcError) as private:
                await client.GetHabit(lookup, metadata=other_user, timeout=3)
            replacement = pb.CreateHabitTemplateVersionRequest(parent=count.name)
            replacement.habit_template_version.details.CopyFrom(count.details)
            replacement.habit_template_version.details.rule.lower.default_value = "5"
            new_version = await admin.CreateHabitTemplateVersion(
                replacement, metadata=owner, timeout=3
            )
            await admin.PublishHabitTemplateVersion(
                pb.PublishHabitTemplateVersionRequest(name=new_version.name),
                metadata=owner,
                timeout=3,
            )
            pinned = await client.GetHabit(
                pb.GetHabitRequest(name=counted.name), metadata=owner, timeout=3
            )
            deactivated = await client.DeactivateHabit(
                pb.DeactivateHabitRequest(name=measured.name), metadata=owner, timeout=3
            )
            active = await client.ListHabits(
                pb.ListHabitsRequest(), metadata=owner, timeout=3
            )

        # Then
        assert bad_measurement.value.code() == StatusCode.INVALID_ARGUMENT
        assert {template.name for template in discovered.habit_templates} == {
            count.name,
            total.name,
        }
        assert private.value.code() == StatusCode.NOT_FOUND
        assert pinned.name == counted.name
        assert pinned.template_version == counted.template_version
        assert counted.goal_parameters["target"] == "3"
        # Then: the open period is empty, with one completed closed week in its streak.
        assert progress.total == "0"
        assert not progress.period_closed
        assert progress.current_streak == 1
        assert counted.time_zone == "UTC"
        assert measured.goal_parameters["target"] == "42.5"
        assert deactivated.HasField("deactivate_time")
        assert [habit.name for habit in active.habits] == [counted.name]
        assert checks == 8
    finally:
        await engine.dispose()
