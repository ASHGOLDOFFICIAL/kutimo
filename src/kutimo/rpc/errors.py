from typing import Never

from google.rpc.error_details_pb2 import ErrorInfo
from google.rpc.status_pb2 import Status
from grpc import StatusCode
from grpc.aio import ServicerContext


class RpcFailure(Exception):
    def __init__(
        self,
        code: StatusCode,
        reason: str,
        message: str,
        *,
        metadata: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.reason = reason
        self.metadata = metadata or {}


async def abort[Request, Response](
    context: ServicerContext[Request, Response], error: RpcFailure
) -> Never:
    message = str(error)
    status = Status(code=error.code.value[0], message=message)
    status.details.add().Pack(
        ErrorInfo(reason=error.reason, domain="kutimo.aulune", metadata=error.metadata)
    )
    await context.abort(
        error.code,
        message,
        trailing_metadata=(("grpc-status-details-bin", status.SerializeToString()),),
    )
