import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from grpc import StatusCode
from grpc.aio import AioRpcError, insecure_channel
from httpx import AsyncClient, MockTransport, Request, Response
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from kutimo.auth.access_tokens import AccessTokenSettings, AccessTokenVerifier
from kutimo.integrations.rajtigo import Rajtigo
from kutimo.main import serve
from kutimo.rpc.v1 import category_pb2 as pb
from kutimo.rpc.v1.category_pb2_grpc import CategoryServiceStub


@pytest.mark.integration
async def test_category_reads_use_identity_and_writes_require_rajtigo(
    migrated_postgres: URL,
) -> None:
    # Given
    engine = create_async_engine(migrated_postgres)
    key = generate_private_key(SECP256R1())
    issuer = "https://autentigo.example"
    user = str(uuid4())
    permission = "kutimo.categories_manage"
    now = datetime.now(UTC)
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
    verifier = AccessTokenVerifier(
        AccessTokenSettings(
            algorithm="ES256",
            issuer=issuer,
            access_public_key_pem=key.public_key()
            .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
            .decode(),
        )
    )
    bearer = (("authorization", f"Bearer {token}"),)
    checks = 0
    granted = False

    def check_permission(request: Request) -> Response:
        nonlocal checks
        checks += 1
        assert request.method == "POST"
        assert request.url.path == f"/v1/users/{user}:checkPermission"
        assert request.headers["Authorization"] == f"Bearer {token}"
        assert json.loads(request.content) == {"permission": permission}
        return Response(
            200, json={"user": user, "permission": permission, "granted": granted}
        )

    create = pb.CreateCategoryRequest(category_id=str(uuid4()))
    create.category.display_name = "Reading"
    create.category.description = "Activities involving reading"

    try:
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
                categories_permission=permission,
            ) as port,
            insecure_channel(f"127.0.0.1:{port}") as channel,
        ):
            client = CategoryServiceStub(channel)
            with pytest.raises(AioRpcError) as unauthenticated:
                await client.ListCategories(pb.ListCategoriesRequest(), timeout=3)
            with pytest.raises(AioRpcError) as denied_create:
                await client.CreateCategory(create, metadata=bearer, timeout=3)
            granted = True
            category = await client.CreateCategory(create, metadata=bearer, timeout=3)
            with pytest.raises(AioRpcError) as duplicate:
                await client.CreateCategory(create, metadata=bearer, timeout=3)
            extra = pb.CreateCategoryRequest()
            extra.category.display_name = "Running"
            await client.CreateCategory(extra, metadata=bearer, timeout=3)
            patch = pb.UpdateCategoryRequest()
            patch.category.name = category.name
            patch.category.description = ""
            granted = False
            with pytest.raises(AioRpcError) as denied_update:
                await client.UpdateCategory(patch, metadata=bearer, timeout=3)
            original = await client.GetCategory(
                pb.GetCategoryRequest(name=category.name), metadata=bearer, timeout=3
            )
            first_page = await client.ListCategories(
                pb.ListCategoriesRequest(page_size=1), metadata=bearer, timeout=3
            )
            second_page = await client.ListCategories(
                pb.ListCategoriesRequest(
                    page_size=1, page_token=first_page.next_page_token
                ),
                metadata=bearer,
                timeout=3,
            )
            granted = True
            updated = await client.UpdateCategory(patch, metadata=bearer, timeout=3)

        # Then
        assert unauthenticated.value.code() == StatusCode.UNAUTHENTICATED
        assert (
            denied_create.value.code()
            == denied_update.value.code()
            == StatusCode.PERMISSION_DENIED
        )
        assert duplicate.value.code() == StatusCode.ALREADY_EXISTS
        assert category.name == f"categories/{create.category_id}"
        assert original == category
        assert len(first_page.categories) == len(second_page.categories) == 1
        assert first_page.categories[0].name != second_page.categories[0].name
        assert updated.display_name == category.display_name
        assert updated.HasField("description") and updated.description == ""
        assert checks == 6
    finally:
        await engine.dispose()
