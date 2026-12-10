from grpc import StatusCode
from grpc.aio import ServicerContext

from kutimo.activities.filters import InvalidActivityTemplateFilter, category_filter
from kutimo.activities.pagination import (
    history_position,
    history_token,
    template_position,
    template_token,
)
from kutimo.activities.records import (
    ActivityEntry,
    ActivityRepository,
    ActivityTemplateUnavailable,
)
from kutimo.activities.rpc_models import (
    occurred_at,
    read_values,
    record_message,
    template_message,
)
from kutimo.activities.templates import ActivityTemplateRepository
from kutimo.rpc.context import RpcContext, invalid_argument
from kutimo.rpc.errors import RpcFailure
from kutimo.rpc.pagination import page_size
from kutimo.rpc.resource_names import resource_id
from kutimo.rpc.v1 import activity_pb2 as pb
from kutimo.rpc.v1.activity_pb2_grpc import ActivityServiceServicer


class ActivityService(ActivityServiceServicer):
    def __init__(self, request_context: RpcContext) -> None:
        self._context = request_context

    async def ListActivityTemplates(
        self,
        request: pb.ListActivityTemplatesRequest,
        context: ServicerContext[
            pb.ListActivityTemplatesRequest, pb.ListActivityTemplatesResponse
        ],
    ) -> pb.ListActivityTemplatesResponse:
        async with self._context.request(context) as (connection, _):
            limit = page_size(request.page_size)
            try:
                if len(request.filter) > 128:
                    raise InvalidActivityTemplateFilter(
                        "The filter exceeds 128 characters."
                    )
                category_id = category_filter(request.filter)
            except InvalidActivityTemplateFilter as error:
                raise invalid_argument("INVALID_FILTER", error) from None
            after = (
                template_position(request.page_token, category_id)
                if request.page_token
                else None
            )
            templates = await ActivityTemplateRepository(connection).list_published(
                limit=limit + 1, after=after, category_id=category_id
            )
            response = pb.ListActivityTemplatesResponse(
                next_page_token=(
                    template_token(category_id, templates[limit - 1].template_id)
                    if len(templates) > limit
                    else ""
                ),
            )
            for template in templates[:limit]:
                template_message(template, into=response.activity_templates.add())
            return response

    async def GetActivityTemplate(
        self,
        request: pb.GetActivityTemplateRequest,
        context: ServicerContext[pb.GetActivityTemplateRequest, pb.ActivityTemplate],
    ) -> pb.ActivityTemplate:
        async with self._context.request(context) as (connection, _):
            template_id = resource_id(request.name, "activityTemplates")
            template = await ActivityTemplateRepository(connection).get_published(
                template_id
            )
            if template is None:
                raise RpcFailure(
                    StatusCode.NOT_FOUND,
                    "ACTIVITY_TEMPLATE_NOT_FOUND",
                    "Published activity template not found.",
                )
            return template_message(template)

    async def CreateActivityRecord(
        self,
        request: pb.CreateActivityRecordRequest,
        context: ServicerContext[pb.CreateActivityRecordRequest, pb.ActivityRecord],
    ) -> pb.ActivityRecord:
        async with self._context.request(context) as (connection, user):
            activity = request.activity_record
            if activity.template_version < 1:
                raise ValueError("Supply a positive template version.")
            try:
                record = await ActivityRepository(connection).create(
                    str(user),
                    ActivityEntry(
                        resource_id(activity.activity_template, "activityTemplates"),
                        activity.template_version,
                        occurred_at(activity),
                        read_values(activity.values.fields),
                    ),
                )
            except ActivityTemplateUnavailable:
                raise RpcFailure(
                    StatusCode.NOT_FOUND,
                    "ACTIVITY_TEMPLATE_VERSION_NOT_FOUND",
                    "Published activity template version not found.",
                ) from None
            return record_message(record)

    async def ListActivityRecords(
        self,
        request: pb.ListActivityRecordsRequest,
        context: ServicerContext[
            pb.ListActivityRecordsRequest, pb.ListActivityRecordsResponse
        ],
    ) -> pb.ListActivityRecordsResponse:
        async with self._context.request(context) as (connection, user):
            limit = page_size(request.page_size)
            before = (
                history_position(
                    request.page_token, user, show_deleted=request.show_deleted
                )
                if request.page_token
                else None
            )
            records = await ActivityRepository(connection).list(
                str(user),
                limit=limit + 1,
                before=before,
                show_deleted=request.show_deleted,
            )
            last = records[limit - 1] if len(records) > limit else None
            response = pb.ListActivityRecordsResponse(
                next_page_token=(
                    history_token(
                        user,
                        last.entry.occurred_at,
                        last.id,
                        show_deleted=request.show_deleted,
                    )
                    if last is not None
                    else ""
                ),
            )
            for record in records[:limit]:
                record_message(record, into=response.activity_records.add())
            return response

    async def GetActivityRecord(
        self,
        request: pb.GetActivityRecordRequest,
        context: ServicerContext[pb.GetActivityRecordRequest, pb.ActivityRecord],
    ) -> pb.ActivityRecord:
        async with self._context.request(context) as (connection, user):
            record_id = resource_id(request.name, "activityRecords")
            record = await ActivityRepository(connection).get(
                str(user), record_id, show_deleted=True
            )
            if record is None:
                raise _record_not_found()
            return record_message(record)

    async def UpdateActivityRecord(
        self,
        request: pb.UpdateActivityRecordRequest,
        context: ServicerContext[pb.UpdateActivityRecordRequest, pb.ActivityRecord],
    ) -> pb.ActivityRecord:
        async with self._context.request(context) as (connection, user):
            activity = request.activity_record
            record_id = resource_id(activity.name, "activityRecords")
            repository = ActivityRepository(connection)
            paths = set(request.update_mask.paths)
            if paths == {"*"}:
                paths = {"occurred_at", "values"}
                if activity.activity_template:
                    paths.add("activity_template")
                if activity.template_version:
                    paths.add("template_version")
            elif not paths:
                paths = {
                    field
                    for field in ("occurred_at", "values")
                    if activity.HasField(field)
                }
            mutable = {"occurred_at", "values"}
            immutable = {"activity_template", "template_version"}
            if not paths or paths - mutable - immutable - {"name", "delete_time"}:
                raise ValueError("Supply an update for occurred_at, values, or both.")
            if paths & immutable or not paths & mutable:
                current = await repository.get(str(user), record_id)
                if current is None:
                    raise _record_not_found()
                if (
                    "activity_template" in paths
                    and resource_id(activity.activity_template, "activityTemplates")
                    != current.entry.template_id
                ) or (
                    "template_version" in paths
                    and activity.template_version != current.entry.template_version
                ):
                    raise ValueError("The activity template and version are immutable.")
                if not paths & mutable:
                    return record_message(current)
            record = await repository.update(
                str(user),
                record_id,
                occurred_at=occurred_at(activity) if "occurred_at" in paths else None,
                values=read_values(activity.values.fields)
                if "values" in paths
                else None,
            )
            if record is None:
                raise _record_not_found()
            return record_message(record)

    async def DeleteActivityRecord(
        self,
        request: pb.DeleteActivityRecordRequest,
        context: ServicerContext[pb.DeleteActivityRecordRequest, pb.ActivityRecord],
    ) -> pb.ActivityRecord:
        async with self._context.request(context) as (connection, user):
            record_id = resource_id(request.name, "activityRecords")
            record = await ActivityRepository(connection).delete(str(user), record_id)
            if record is None:
                raise _record_not_found()
            return record_message(record)


def _record_not_found() -> RpcFailure:
    return RpcFailure(
        StatusCode.NOT_FOUND, "ACTIVITY_RECORD_NOT_FOUND", "Activity record not found."
    )
