import json

import pytest
from httpx import AsyncClient, MockTransport, ReadTimeout, Request, Response

from kutimo.integrations.rajtigo import (
    InvalidPermissionResponse,
    PermissionServiceUnavailable,
    Rajtigo,
    ResourceReference,
)

BASE_URL = "https://rajtigo.example/v1"
USER = "user-1"
PERMISSION = "example.manage"
TOKEN = "test-token"


@pytest.mark.parametrize("granted", [True, False])
async def test_permission_check_forwards_token_and_returns_the_decision(
    granted: bool,
) -> None:
    # Given
    resource = ResourceReference(resource_type="example.item", resource_id="item-1")

    def handle(request: Request) -> Response:
        assert request.method == "POST"
        assert request.url.path == "/v1/users/user-1:checkPermission"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert json.loads(request.content) == {
            "permission": PERMISSION,
            "resource": resource.model_dump(),
        }
        return Response(
            200,
            json={
                "user": USER,
                "permission": PERMISSION,
                "resource": resource.model_dump(),
                "granted": granted,
            },
        )

    async with AsyncClient(
        base_url=BASE_URL, transport=MockTransport(handle)
    ) as client:
        # When
        result = await Rajtigo(client).check_permission(
            user=USER, permission=PERMISSION, access_token=TOKEN, resource=resource
        )

    # Then
    assert result is granted


@pytest.mark.parametrize(
    "reply",
    [
        {"user": "other-user", "permission": PERMISSION, "granted": True},
        {"user": USER, "permission": "other.permission", "granted": True},
        {"user": USER, "permission": PERMISSION, "granted": "true"},
        {
            "user": USER,
            "permission": PERMISSION,
            "granted": True,
            "resource": {"resource_type": "example.item", "resource_id": "item-1"},
        },
    ],
)
async def test_permission_check_rejects_invalid_or_mismatched_replies(
    reply: dict[str, object],
) -> None:
    # Given
    def handle(request: Request) -> Response:
        assert json.loads(request.content) == {"permission": PERMISSION}
        return Response(200, json=reply)

    async with AsyncClient(
        base_url=BASE_URL, transport=MockTransport(handle)
    ) as client:
        # When
        with pytest.raises(InvalidPermissionResponse) as error:
            await Rajtigo(client).check_permission(
                user=USER, permission=PERMISSION, access_token=TOKEN
            )

    # Then
    assert error.value.__cause__ is None


@pytest.mark.parametrize("status", [None, 302, 503])
async def test_permission_check_fails_closed_on_upstream_failure(
    status: int | None,
) -> None:
    # Given
    requests: list[Request] = []

    def handle(request: Request) -> Response:
        requests.append(request)
        if status is None:
            raise ReadTimeout("upstream timeout", request=request)
        return Response(status, headers={"Location": "https://other.example/redirect"})

    async with AsyncClient(
        base_url=BASE_URL, transport=MockTransport(handle), follow_redirects=True
    ) as client:
        # When
        with pytest.raises(PermissionServiceUnavailable):
            await Rajtigo(client).check_permission(
                user=USER, permission=PERMISSION, access_token=TOKEN
            )

    # Then
    assert [request.url.host for request in requests] == ["rajtigo.example"]
