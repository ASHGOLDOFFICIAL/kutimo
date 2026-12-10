from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID

from grpc import StatusCode
from grpc.aio import ServicerContext
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kutimo.activities.filters import InvalidActivityTemplateFilter
from kutimo.activities.pagination import InvalidPageToken
from kutimo.activities.records import ActivityTemplateUnavailable
from kutimo.auth.access_tokens import (
    AccessTokenVerifier,
    AuthenticatedUser,
    InvalidAccessToken,
)
from kutimo.integrations.rajtigo import (
    InvalidPermissionResponse,
    PermissionServiceUnavailable,
    Rajtigo,
)
from kutimo.rpc.errors import RpcFailure, abort


class ActivityRpcContext:
    def __init__(
        self,
        engine: AsyncEngine | None,
        verifier: AccessTokenVerifier | None,
        rajtigo: Rajtigo | None = None,
        activity_templates_permission: str | None = None,
    ) -> None:
        self._engine = engine
        self._verifier = verifier
        self._rajtigo = rajtigo
        self._activity_templates_permission = activity_templates_permission

    @asynccontextmanager
    async def request[Request, Response](
        self,
        context: ServicerContext[Request, Response],
        *,
        administrative: bool = False,
    ) -> AsyncGenerator[tuple[AsyncConnection, UUID]]:
        try:
            caller = self._authenticate(context)
            if administrative:
                await self._authorize_admin(caller)
            if self._engine is None:
                raise RpcFailure(
                    StatusCode.UNAVAILABLE,
                    "DATABASE_UNAVAILABLE",
                    "Activity storage is unavailable.",
                )
            async with self._engine.begin() as connection:
                yield connection, caller.user_id
        except RpcFailure as error:
            await abort(context, error)
        except InvalidAccessToken:
            await abort(
                context,
                RpcFailure(
                    StatusCode.UNAUTHENTICATED,
                    "INVALID_ACCESS_TOKEN",
                    "Supply a valid bearer access token.",
                ),
            )
        except ActivityTemplateUnavailable:
            await abort(
                context,
                RpcFailure(
                    StatusCode.NOT_FOUND,
                    "ACTIVITY_TEMPLATE_VERSION_NOT_FOUND",
                    "Published activity template version not found.",
                ),
            )
        except InvalidActivityTemplateFilter as error:
            await abort(context, _invalid_argument("INVALID_FILTER", error))
        except InvalidPageToken as error:
            await abort(context, _invalid_argument("INVALID_PAGE_TOKEN", error))
        except OperationalError:
            await abort(
                context,
                RpcFailure(
                    StatusCode.UNAVAILABLE,
                    "DATABASE_UNAVAILABLE",
                    "Activity storage is unavailable.",
                ),
            )
        except ValidationError:
            await abort(context, _internal_error())
        except (ValueError, OverflowError) as error:
            await abort(context, _invalid_argument("INVALID_REQUEST", error))
        except Exception:
            await abort(context, _internal_error())

    async def _authorize_admin(self, caller: AuthenticatedUser) -> None:
        if self._rajtigo is None or not self._activity_templates_permission:
            raise RpcFailure(
                StatusCode.UNAVAILABLE,
                "PERMISSION_SERVICE_UNAVAILABLE",
                "Permission verification is unavailable.",
            )
        try:
            granted = await self._rajtigo.check_permission(
                user=str(caller.user_id),
                permission=self._activity_templates_permission,
                access_token=caller.access_token,
            )
        except PermissionServiceUnavailable:
            raise RpcFailure(
                StatusCode.UNAVAILABLE,
                "PERMISSION_SERVICE_UNAVAILABLE",
                "Permission verification is unavailable.",
            ) from None
        except InvalidPermissionResponse:
            raise RpcFailure(
                StatusCode.INTERNAL,
                "INVALID_PERMISSION_RESPONSE",
                "The permission service returned an invalid decision.",
            ) from None
        if not granted:
            raise RpcFailure(
                StatusCode.PERMISSION_DENIED,
                "ACTIVITY_TEMPLATE_PERMISSION_DENIED",
                "The caller cannot manage activity templates.",
            )

    def _authenticate[Request, Response](
        self, context: ServicerContext[Request, Response]
    ) -> AuthenticatedUser:
        headers = [
            value
            for key, value in context.invocation_metadata() or ()
            if key == "authorization"
        ]
        if len(headers) != 1 or not isinstance(headers[0], str):
            raise InvalidAccessToken
        scheme, _, token = headers[0].partition(" ")
        if (
            scheme.lower() != "bearer"
            or not token
            or any(char.isspace() for char in token)
        ):
            raise InvalidAccessToken
        if self._verifier is None:
            raise RpcFailure(
                StatusCode.UNAVAILABLE,
                "TOKEN_VERIFICATION_UNAVAILABLE",
                "Access-token verification is unavailable.",
            )
        return self._verifier.verify(token)


def _internal_error() -> RpcFailure:
    return RpcFailure(
        StatusCode.INTERNAL, "INTERNAL_ERROR", "An internal error occurred."
    )


def _invalid_argument(reason: str, error: ValueError | OverflowError) -> RpcFailure:
    return RpcFailure(
        StatusCode.INVALID_ARGUMENT,
        reason,
        "Correct the invalid request and try again.",
        metadata={"violation": str(error)},
    )
