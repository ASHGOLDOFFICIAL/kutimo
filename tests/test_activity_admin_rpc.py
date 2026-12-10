import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from grpc import StatusCode
from grpc.aio import AioRpcError, insecure_channel
from httpx import AsyncClient, MockTransport, ReadTimeout, Request, Response
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.auth.access_tokens import AccessTokenSettings, AccessTokenVerifier
from kutimo.catalogue.categories import Category, CategoryRepository
from kutimo.integrations.rajtigo import Rajtigo
from kutimo.main import serve
from kutimo.rpc.v1 import activity_pb2 as pb
from kutimo.rpc.v1.activity_pb2_grpc import (
    ActivityServiceStub,
    ActivityTemplateAdminServiceStub,
)


@pytest.mark.integration
async def test_template_admin_forwards_verified_bearer_and_requires_rajtigo_grant(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    category = Category(uuid4(), "Reading", "Reading activities")
    user = str(uuid4())
    issuer = "https://autentigo.example"
    permission = "kutimo.activity_templates_manage"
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
    token = jwt.encode(
        {
            "iss": issuer,
            "sub": user,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        key,
        algorithm="ES256",
    )
    bearer = (("authorization", f"Bearer {token}"),)
    decision = "denied"
    checks = 0

    def check_permission(request: Request) -> Response:
        nonlocal checks
        checks += 1
        assert request.method == "POST"
        assert request.url.path == f"/v1/users/{user}:checkPermission"
        assert request.headers["Authorization"] == f"Bearer {token}"
        assert json.loads(request.content) == {"permission": permission}
        if decision == "timeout":
            raise ReadTimeout("Timeout", request=request)
        return Response(
            200,
            json={
                "user": "another-user" if decision == "mismatch" else user,
                "permission": permission,
                "granted": decision != "denied",
            },
        )

    create = pb.CreateActivityTemplateRequest()
    create.activity_template.category_id = str(category.id)
    create.activity_template.display_name = "Reading session"
    create.activity_template.fields.add(
        key="minutes",
        label="Minutes read",
        field_type=pb.FIELD_TYPE_INTEGER,
        required=True,
    )

    try:
        async with engine.begin() as connection:
            await CategoryRepository(connection).add(category)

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
                activity_templates_permission=permission,
            ) as port,
            insecure_channel(f"127.0.0.1:{port}") as channel,
        ):
            admin = ActivityTemplateAdminServiceStub(channel)
            public = ActivityServiceStub(channel)
            with pytest.raises(AioRpcError) as unauthenticated:
                await admin.CreateActivityTemplate(
                    create, metadata=(("authorization", "Bearer invalid"),), timeout=3
                )
            assert checks == 0
            with pytest.raises(AioRpcError) as denied:
                await admin.CreateActivityTemplate(create, metadata=bearer, timeout=3)
            decision = "mismatch"
            with pytest.raises(AioRpcError) as mismatch:
                await admin.CreateActivityTemplate(create, metadata=bearer, timeout=3)
            decision = "timeout"
            with pytest.raises(AioRpcError) as timeout:
                await admin.CreateActivityTemplate(create, metadata=bearer, timeout=3)

            decision = "granted"
            created = await admin.CreateActivityTemplate(
                create, metadata=bearer, timeout=3
            )
            first = f"{created.name}/versions/{created.version}"
            published = await admin.PublishActivityTemplateVersion(
                pb.PublishActivityTemplateVersionRequest(name=first),
                metadata=bearer,
                timeout=3,
            )
            replacement = pb.CreateActivityTemplateVersionRequest(parent=created.name)
            replacement.activity_template_version.category_id = str(category.id)
            replacement.activity_template_version.display_name = "Replacement draft"
            draft = await admin.CreateActivityTemplateVersion(
                replacement, metadata=bearer, timeout=3
            )
            discovery = await public.GetActivityTemplate(
                pb.GetActivityTemplateRequest(name=created.name),
                metadata=bearer,
                timeout=3,
            )
            edit = pb.UpdateActivityTemplateVersionRequest()
            edit.activity_template_version.name = draft.name
            edit.activity_template_version.display_name = "Revised reading session"
            edit.update_mask.paths.append("display_name")
            edited = await admin.UpdateActivityTemplateVersion(
                edit, metadata=bearer, timeout=3
            )
            await admin.PublishActivityTemplateVersion(
                pb.PublishActivityTemplateVersionRequest(name=draft.name),
                metadata=bearer,
                timeout=3,
            )
            archived_first = await admin.GetActivityTemplateVersion(
                pb.GetActivityTemplateVersionRequest(name=first),
                metadata=bearer,
                timeout=3,
            )
            archived_replacement = await admin.ArchiveActivityTemplateVersion(
                pb.ArchiveActivityTemplateVersionRequest(name=draft.name),
                metadata=bearer,
                timeout=3,
            )

        # Then
        assert unauthenticated.value.code() == StatusCode.UNAUTHENTICATED
        assert denied.value.code() == StatusCode.PERMISSION_DENIED
        assert mismatch.value.code() == StatusCode.INTERNAL
        assert timeout.value.code() == StatusCode.UNAVAILABLE
        assert created.state == draft.state == edited.state == pb.TEMPLATE_STATE_DRAFT
        assert published.state == pb.TEMPLATE_STATE_PUBLISHED
        assert discovery.version == created.version
        assert edited.display_name == "Revised reading session"
        assert (
            archived_first.state
            == archived_replacement.state
            == pb.TEMPLATE_STATE_ARCHIVED
        )
        assert checks == 10
    finally:
        await engine.dispose()
