from argparse import ArgumentParser

from grpc import RpcError, UnaryUnaryMultiCallable, insecure_channel
from grpc_health.v1.health_pb2 import HealthCheckRequest, HealthCheckResponse


def main() -> None:
    parser = ArgumentParser(description="Check the Kutimo gRPC listener.")
    parser.add_argument("address")
    arguments = parser.parse_args()
    address: str = arguments.address
    with insecure_channel(address) as channel:
        check: UnaryUnaryMultiCallable[HealthCheckRequest, HealthCheckResponse] = (
            channel.unary_unary(
                "/grpc.health.v1.Health/Check",
                request_serializer=HealthCheckRequest.SerializeToString,
                response_deserializer=HealthCheckResponse.FromString,
            )
        )
        try:
            response = check(HealthCheckRequest(), timeout=3)
        except RpcError:
            raise SystemExit("Kutimo health check failed.") from None
    if response.status != HealthCheckResponse.SERVING:
        raise SystemExit("Kutimo is not serving.")
    print("Kutimo is serving.")


if __name__ == "__main__":
    main()
