from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from google.rpc.error_details_pb2 import ErrorInfo
from google.rpc.status_pb2 import Status
from grpc import StatusCode
from grpc.aio import AioRpcError, insecure_channel
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateRepository,
)
from kutimo.auth.access_tokens import AccessTokenSettings, AccessTokenVerifier
from kutimo.catalogue.categories import Category, CategoryRepository
from kutimo.main import serve
from kutimo.rpc.v1 import activity_pb2 as pb
from kutimo.rpc.v1.activity_pb2_grpc import ActivityServiceStub


def _error_info(error: AioRpcError) -> ErrorInfo:
    metadata = dict(error.trailing_metadata() or ())
    encoded = metadata["grpc-status-details-bin"]
    assert isinstance(encoded, bytes)
    status = Status.FromString(encoded)
    assert status.code == error.code().value[0]
    info = ErrorInfo()
    assert status.details[0].Unpack(info)
    return info


@pytest.mark.integration
async def test_grpc_activity_endpoints_check_filter_and_ownership(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Reading", "Reading activities")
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
    now = datetime.now(UTC)

    def bearer() -> tuple[tuple[str, str], ...]:
        token = jwt.encode(
            {
                "iss": issuer,
                "sub": str(uuid4()),
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=5)).timestamp()),
            },
            key,
            algorithm="ES256",
        )
        return (("authorization", f"Bearer {token}"),)

    owner, other = bearer(), bearer()
    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)
            repository = ActivityTemplateRepository(connection)
            details = ActivityTemplateDetails(
                category.id,
                "Reading session",
                "Read a book",
                ActivityFields(
                    (
                        ActivityField(
                            "minutes", "Minutes read", FieldType.INTEGER, required=True
                        ),
                    )
                ),
            )
            published = await repository.create(details)
            hidden = await repository.create(details)
            assert await repository.publish(published.template_id, published.version)
        template_name = f"activityTemplates/{published.template_id}"
        create = pb.CreateActivityRecordRequest()
        entry = create.activity_record
        entry.activity_template = template_name
        entry.template_version = published.version
        entry.occurred_at.FromDatetime(now - timedelta(days=7))
        entry.values.fields["minutes"].integer_value = 25

        # When
        async with (
            serve("127.0.0.1:0", engine, verifier) as port,
            insecure_channel(f"127.0.0.1:{port}") as channel,
        ):
            client = ActivityServiceStub(channel)
            with pytest.raises(AioRpcError) as missing:
                await client.ListActivityRecords(
                    pb.ListActivityRecordsRequest(), timeout=3
                )
            catalogue = await client.ListActivityTemplates(
                pb.ListActivityTemplatesRequest(
                    filter=f'category_id = "{category.id}"'
                ),
                metadata=owner,
                timeout=3,
            )
            with pytest.raises(AioRpcError) as invalid_filter:
                await client.ListActivityTemplates(
                    pb.ListActivityTemplatesRequest(filter='display_name = "Reading"'),
                    metadata=owner,
                    timeout=3,
                )
            with pytest.raises(AioRpcError) as draft:
                await client.GetActivityTemplate(
                    pb.GetActivityTemplateRequest(
                        name=f"activityTemplates/{hidden.template_id}"
                    ),
                    metadata=owner,
                    timeout=3,
                )
            created = await client.CreateActivityRecord(
                create,
                metadata=owner,
                timeout=3,
            )
            await client.CreateActivityRecord(
                create,
                metadata=owner,
                timeout=3,
            )
            first_page = await client.ListActivityRecords(
                pb.ListActivityRecordsRequest(page_size=1), metadata=owner, timeout=3
            )
            next_page = pb.ListActivityRecordsRequest(
                page_token=first_page.next_page_token
            )
            second_page = await client.ListActivityRecords(
                next_page, metadata=owner, timeout=3
            )
            with pytest.raises(AioRpcError) as other_cursor:
                await client.ListActivityRecords(next_page, metadata=other, timeout=3)
            with pytest.raises(AioRpcError) as different_show_deleted:
                await client.ListActivityRecords(
                    pb.ListActivityRecordsRequest(
                        page_token=first_page.next_page_token, show_deleted=True
                    ),
                    metadata=owner,
                    timeout=3,
                )
            get = pb.GetActivityRecordRequest(name=created.name)
            patch = pb.UpdateActivityRecordRequest()
            patch.activity_record.name = created.name
            patch.activity_record.values.fields["minutes"].integer_value = 35
            patch.update_mask.paths.append("values")
            delete = pb.DeleteActivityRecordRequest(name=created.name)
            with pytest.raises(AioRpcError) as other_read:
                await client.GetActivityRecord(get, metadata=other, timeout=3)
            with pytest.raises(AioRpcError) as other_edit:
                await client.UpdateActivityRecord(patch, metadata=other, timeout=3)
            with pytest.raises(AioRpcError) as other_delete:
                await client.DeleteActivityRecord(delete, metadata=other, timeout=3)
            edited = await client.UpdateActivityRecord(patch, metadata=owner, timeout=3)
            version_patch = pb.UpdateActivityRecordRequest()
            version_patch.activity_record.name = edited.name
            version_patch.activity_record.template_version = edited.template_version
            version_patch.update_mask.paths.append("template_version")
            unchanged = await client.UpdateActivityRecord(
                version_patch,
                metadata=owner,
                timeout=3,
            )
            version_patch.activity_record.template_version += 1
            with pytest.raises(AioRpcError) as changed_template:
                await client.UpdateActivityRecord(
                    version_patch,
                    metadata=owner,
                    timeout=3,
                )
            deleted = await client.DeleteActivityRecord(
                delete, metadata=owner, timeout=3
            )
            deleted_read = await client.GetActivityRecord(
                get, metadata=owner, timeout=3
            )
            with pytest.raises(AioRpcError) as other_deleted_read:
                await client.GetActivityRecord(get, metadata=other, timeout=3)
            normal_history = await client.ListActivityRecords(
                pb.ListActivityRecordsRequest(), metadata=owner, timeout=3
            )
            include_deleted = await client.ListActivityRecords(
                pb.ListActivityRecordsRequest(show_deleted=True),
                metadata=owner,
                timeout=3,
            )
            with pytest.raises(AioRpcError) as delete_again:
                await client.DeleteActivityRecord(delete, metadata=owner, timeout=3)

        # Then
        assert missing.value.code() == StatusCode.UNAUTHENTICATED
        assert _error_info(missing.value).reason == "INVALID_ACCESS_TOKEN"
        assert [template.name for template in catalogue.activity_templates] == [
            template_name
        ]
        assert invalid_filter.value.code() == StatusCode.INVALID_ARGUMENT
        assert _error_info(invalid_filter.value).reason == "INVALID_FILTER"
        assert draft.value.code() == StatusCode.NOT_FOUND
        assert (
            len(first_page.activity_records) == len(second_page.activity_records) == 1
        )
        assert (
            first_page.activity_records[0].name != second_page.activity_records[0].name
        )
        assert other_cursor.value.code() == StatusCode.INVALID_ARGUMENT
        assert different_show_deleted.value.code() == StatusCode.INVALID_ARGUMENT
        assert _error_info(other_cursor.value).reason == "INVALID_PAGE_TOKEN"
        for error in (
            other_read,
            other_edit,
            other_delete,
            other_deleted_read,
            delete_again,
        ):
            assert error.value.code() == StatusCode.NOT_FOUND
            assert _error_info(error.value).reason == "ACTIVITY_RECORD_NOT_FOUND"
        assert edited.occurred_at == created.occurred_at == entry.occurred_at
        assert edited.template_version == created.template_version == published.version
        assert edited.values.fields["minutes"].integer_value == 35
        assert unchanged == edited
        assert changed_template.value.code() == StatusCode.INVALID_ARGUMENT
        assert deleted == deleted_read
        assert deleted.HasField("delete_time")
        assert list(normal_history.activity_records) == [
            entry
            for entry in include_deleted.activity_records
            if entry.name != deleted.name
        ]
        assert deleted in include_deleted.activity_records
    finally:
        await engine.dispose()
