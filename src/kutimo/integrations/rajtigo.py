from typing import Annotated
from urllib.parse import quote

from httpx import AsyncClient, RequestError
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    StringConstraints,
    ValidationError,
    field_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

PermissionIdentifier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1)
]


class RajtigoSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAJTIGO_", env_ignore_empty=True, hide_input_in_errors=True
    )

    base_url: AnyHttpUrl
    activity_templates_permission: PermissionIdentifier | None = None
    categories_permission: PermissionIdentifier | None = None
    habit_templates_permission: PermissionIdentifier | None = None
    metric_definitions_permission: PermissionIdentifier | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if (
            not url.path
            or not url.path.rstrip("/").endswith("/v1")
            or url.query is not None
            or url.fragment is not None
            or url.username is not None
            or url.password is not None
        ):
            raise ValueError(
                "Rajtigo base URL must end in /v1 and contain no credentials"
            )
        return url

    @classmethod
    def from_environment(cls) -> "RajtigoSettings":
        return cls()  # pyright: ignore[reportCallIssue]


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
