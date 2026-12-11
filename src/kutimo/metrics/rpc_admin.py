from uuid import UUID

from grpc import StatusCode
from grpc.aio import ServicerContext

from kutimo.metrics.activity_metrics import (
    ActivityMetric,
    MetricAggregation,
    MetricDefinitions,
    MetricTemplateUnavailable,
)
from kutimo.rpc.context import PermissionCheck, RpcContext
from kutimo.rpc.errors import RpcFailure
from kutimo.rpc.pagination import decode_page_token, encode_page_token, page_size
from kutimo.rpc.resource_names import resource_id
from kutimo.rpc.v1 import metric_pb2 as pb
from kutimo.rpc.v1.metric_pb2_grpc import MetricDefinitionAdminServiceServicer

_AGGREGATIONS = {
    pb.METRIC_AGGREGATION_COUNT: MetricAggregation.COUNT,
    pb.METRIC_AGGREGATION_SUM: MetricAggregation.SUM,
}


class MetricDefinitionAdministration(MetricDefinitionAdminServiceServicer):
    def __init__(self, context: RpcContext, permission: str | None) -> None:
        self._context = context
        self._permission = PermissionCheck(
            permission,
            "METRIC_DEFINITION_PERMISSION_DENIED",
            "The caller cannot manage metric definitions.",
        )

    async def CreateMetricDefinition(
        self,
        request: pb.CreateMetricDefinitionRequest,
        context: ServicerContext[pb.CreateMetricDefinitionRequest, pb.MetricDefinition],
    ) -> pb.MetricDefinition:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            definition = request.metric_definition
            aggregation = _AGGREGATIONS.get(definition.aggregation)
            if aggregation is None:
                raise ValueError("Choose count or sum for the metric aggregation.")
            try:
                created = await MetricDefinitions(connection).create(
                    definition.metric_key,
                    resource_id(definition.activity_template, "activityTemplates"),
                    aggregation,
                    definition.field_key if definition.HasField("field_key") else None,
                )
            except MetricTemplateUnavailable:
                raise RpcFailure(
                    StatusCode.FAILED_PRECONDITION,
                    "METRIC_TEMPLATE_UNAVAILABLE",
                    "The activity template must have a published version.",
                ) from None
            if created is None:
                raise RpcFailure(
                    StatusCode.ALREADY_EXISTS,
                    "METRIC_KEY_ALREADY_EXISTS",
                    "A definition already uses that metric key.",
                )
            return _message(created)

    async def GetMetricDefinition(
        self,
        request: pb.GetMetricDefinitionRequest,
        context: ServicerContext[pb.GetMetricDefinitionRequest, pb.MetricDefinition],
    ) -> pb.MetricDefinition:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            definition = await MetricDefinitions(connection).get(
                resource_id(request.name, "metricDefinitions")
            )
            if definition is None:
                raise RpcFailure(
                    StatusCode.NOT_FOUND,
                    "METRIC_DEFINITION_NOT_FOUND",
                    "Metric definition not found.",
                )
            return _message(definition)

    async def ListMetricDefinitions(
        self,
        request: pb.ListMetricDefinitionsRequest,
        context: ServicerContext[
            pb.ListMetricDefinitionsRequest, pb.ListMetricDefinitionsResponse
        ],
    ) -> pb.ListMetricDefinitionsResponse:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            limit = page_size(request.page_size)
            after = (
                UUID(bytes=decode_page_token(request.page_token, b"M", 16))
                if request.page_token
                else None
            )
            rows = await MetricDefinitions(connection).list(after, limit + 1)
            return pb.ListMetricDefinitionsResponse(
                metric_definitions=[_message(row) for row in rows[:limit]],
                next_page_token=(
                    encode_page_token(b"M" + rows[limit - 1].id.bytes)
                    if len(rows) > limit
                    else ""
                ),
            )


def _message(definition: ActivityMetric) -> pb.MetricDefinition:
    result = pb.MetricDefinition(
        name=f"metricDefinitions/{definition.id}",
        metric_key=definition.key,
        activity_template=f"activityTemplates/{definition.template_id}",
        aggregation=(
            pb.METRIC_AGGREGATION_COUNT
            if definition.aggregation == MetricAggregation.COUNT
            else pb.METRIC_AGGREGATION_SUM
        ),
        backfill_complete=definition.backfill_complete,
    )
    if definition.field_key is not None:
        result.field_key = definition.field_key
    if definition.unit is not None:
        result.unit = definition.unit
    return result
