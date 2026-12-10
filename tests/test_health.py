from grpc.aio import UnaryUnaryMultiCallable, insecure_channel
from grpc_health.v1.health_pb2 import HealthCheckRequest, HealthCheckResponse

from kutimo.main import serve


async def test_grpc_health_serves_without_database_or_auth_configuration() -> None:
    # Given
    async with (
        serve("127.0.0.1:0", None, None) as port,
        insecure_channel(f"127.0.0.1:{port}") as channel,
    ):
        check: UnaryUnaryMultiCallable[HealthCheckRequest, HealthCheckResponse] = (
            channel.unary_unary(
                "/grpc.health.v1.Health/Check",
                request_serializer=HealthCheckRequest.SerializeToString,
                response_deserializer=HealthCheckResponse.FromString,
            )
        )

        # When
        response = await check(HealthCheckRequest(), timeout=3)

    # Then
    assert response.status == HealthCheckResponse.SERVING
