from urllib.parse import quote

from httpx import AsyncClient, RequestError
from pydantic import BaseModel, ValidationError


class PermissionServiceUnavailable(Exception):
    pass


class InvalidPermissionResponse(Exception):
    pass


class ResourceReference(BaseModel, strict=True):
    resource_type: str
    resource_id: str


class PermissionResponse(BaseModel, strict=True):
    user: str
    permission: str
    granted: bool
    resource: ResourceReference | None = None


class Rajtigo:
    """Check permissions through a client configured with the Rajtigo API base URL."""

    def __init__(self, client: AsyncClient) -> None:
        self.client = client

    async def check_permission(
        self,
        *,
        user: str,
        permission: str,
        access_token: str,
        resource: ResourceReference | None = None,
    ) -> bool:
        payload: dict[str, object] = {"permission": permission}
        if resource is not None:
            payload["resource"] = resource.model_dump()
        try:
            response = await self.client.post(
                f"users/{quote(user, safe='')}:checkPermission",
                headers={"Authorization": f"Bearer {access_token}"},
                json=payload,
                follow_redirects=False,
            )
        except RequestError:
            raise PermissionServiceUnavailable from None
        if response.status_code != 200:
            raise PermissionServiceUnavailable
        try:
            result = PermissionResponse.model_validate_json(response.content)
        except ValidationError:
            raise InvalidPermissionResponse from None
        if (result.user, result.permission, result.resource) != (
            user,
            permission,
            resource,
        ):
            raise InvalidPermissionResponse
        return result.granted
