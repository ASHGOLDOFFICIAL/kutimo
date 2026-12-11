from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from grpc import StatusCode
from grpc.aio import ServicerContext
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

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
from kutimo.rpc.pagination import InvalidPageToken


@dataclass(frozen=True, slots=True)
class PermissionCheck:
    identifier: str | None
    denial_reason: str
    denial_message: str


class RpcContext:
    def __init__(
        self,
        engine: AsyncEngine | None,
        verifier: AccessTokenVerifier | None,
        rajtigo: Rajtigo | None = None,
    ) -> None:
        self._engine = engine
        self._verifier = verifier
        self._rajtigo = rajtigo

    @property
    def engine(self) -> AsyncEngine | None:
        return self._engine

    @asynccontextmanager
    async def request[Request, Response](
        self,
        context: ServicerContext[Request, Response],
        *,
        permission: PermissionCheck | None = None,
    ) -> AsyncGenerator[tuple[AsyncConnection, UUID]]:
        try:
            caller = self._authenticate(context)
            if permission is not None:
                await self._authorize(caller, permission)
            if self._engine is None:
                raise RpcFailure(
                    StatusCode.UNAVAILABLE,
                    "DATABASE_UNAVAILABLE",
                    "Database storage is unavailable.",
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
        except InvalidPageToken as error:
            await abort(context, invalid_argument("INVALID_PAGE_TOKEN", error))
        except OperationalError:
            await abort(
                context,
                RpcFailure(
                    StatusCode.UNAVAILABLE,
                    "DATABASE_UNAVAILABLE",
                    "Database storage is unavailable.",
                ),
            )
        except ValidationError:
            await abort(context, _internal_error())
        except (ValueError, OverflowError) as error:
            await abort(context, invalid_argument("INVALID_REQUEST", error))
        except Exception:
            await abort(context, _internal_error())

    async def _authorize(
        self, caller: AuthenticatedUser, permission: PermissionCheck
    ) -> None:
        if self._rajtigo is None or not permission.identifier:
            raise RpcFailure(
                StatusCode.UNAVAILABLE,
                "PERMISSION_SERVICE_UNAVAILABLE",
                "Permission verification is unavailable.",
            )
        try:
            granted = await self._rajtigo.check_permission(
                user=str(caller.user_id),
                permission=permission.identifier,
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
                permission.denial_reason,
                permission.denial_message,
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


def invalid_argument(reason: str, error: ValueError | OverflowError) -> RpcFailure:
    return RpcFailure(
        StatusCode.INVALID_ARGUMENT,
        reason,
        "Correct the invalid request and try again.",
        metadata={"violation": str(error)},
    )
