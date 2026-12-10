from uuid import UUID

from grpc import StatusCode
from grpc.aio import ServicerContext
from sqlalchemy.ext.asyncio import AsyncConnection

from kutimo.activities.rpc_models import (
    read_template_details,
    read_template_fields,
    template_display_name,
    template_message,
    template_version_message,
)
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateRepository,
    TemplateStatus,
)
from kutimo.catalogue.categories import CategoryRepository
from kutimo.rpc.context import PermissionCheck, RpcContext
from kutimo.rpc.errors import RpcFailure
from kutimo.rpc.resource_names import resource_id, version_id
from kutimo.rpc.v1 import activity_pb2 as pb
from kutimo.rpc.v1.activity_pb2_grpc import ActivityTemplateAdminServiceServicer


class ActivityTemplateAdministration(ActivityTemplateAdminServiceServicer):
    def __init__(self, request_context: RpcContext, permission: str | None) -> None:
        self._context = request_context
        self._permission = PermissionCheck(
            permission,
            "ACTIVITY_TEMPLATE_PERMISSION_DENIED",
            "The caller cannot manage activity templates.",
        )

    async def CreateActivityTemplate(
        self,
        request: pb.CreateActivityTemplateRequest,
        context: ServicerContext[pb.CreateActivityTemplateRequest, pb.ActivityTemplate],
    ) -> pb.ActivityTemplate:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            details = read_template_details(request.activity_template)
            await _require_category(connection, details.category_id)
            draft = await ActivityTemplateRepository(connection).create(details)
            return template_message(draft)

    async def CreateActivityTemplateVersion(
        self,
        request: pb.CreateActivityTemplateVersionRequest,
        context: ServicerContext[
            pb.CreateActivityTemplateVersionRequest, pb.ActivityTemplateVersion
        ],
    ) -> pb.ActivityTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            template_id = resource_id(request.parent, "activityTemplates")
            repository = ActivityTemplateRepository(connection)
            if await repository.get(template_id, 1) is None:
                raise _version_missing()
            details = read_template_details(request.activity_template_version)
            await _require_category(connection, details.category_id)
            draft = await repository.create_replacement(template_id, details)
            if draft is None:
                raise RpcFailure(
                    StatusCode.ALREADY_EXISTS,
                    "ACTIVITY_TEMPLATE_DRAFT_EXISTS",
                    "This activity template already has a draft.",
                )
            return template_version_message(draft)

    async def GetActivityTemplateVersion(
        self,
        request: pb.GetActivityTemplateVersionRequest,
        context: ServicerContext[
            pb.GetActivityTemplateVersionRequest, pb.ActivityTemplateVersion
        ],
    ) -> pb.ActivityTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            template_id, version = version_id(request.name, "activityTemplates")
            current = await ActivityTemplateRepository(connection).get(
                template_id, version
            )
            if current is None:
                raise _version_missing()
            return template_version_message(current)

    async def UpdateActivityTemplateVersion(
        self,
        request: pb.UpdateActivityTemplateVersionRequest,
        context: ServicerContext[
            pb.UpdateActivityTemplateVersionRequest, pb.ActivityTemplateVersion
        ],
    ) -> pb.ActivityTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            patch = request.activity_template_version
            template_id, version = version_id(patch.name, "activityTemplates")
            repository = ActivityTemplateRepository(connection)
            current = await repository.get_for_update(template_id, version)
            if current is None:
                raise _version_missing()
            if current.status != TemplateStatus.DRAFT:
                raise _invalid_state(
                    "Only draft activity template versions can be edited."
                )

            editable = {"category_id", "display_name", "description", "fields"}
            mask = set(request.update_mask.paths)
            if mask == {"*"}:
                mask = editable
            elif not mask:
                mask = {field.name for field, _value in patch.ListFields()} & editable
            else:
                mask -= {"name", "state"}
            if mask - editable:
                raise ValueError("The field mask contains an unsupported path.")
            if not mask:
                return template_version_message(current)

            existing = current.details
            details = ActivityTemplateDetails(
                UUID(patch.category_id)
                if "category_id" in mask
                else existing.category_id,
                template_display_name(patch.display_name)
                if "display_name" in mask
                else existing.display_name,
                patch.description if "description" in mask else existing.description,
                read_template_fields(patch.fields)
                if "fields" in mask
                else existing.fields,
            )
            if "category_id" in mask:
                await _require_category(connection, details.category_id)
            if not await repository.update_draft(template_id, version, details):
                raise _invalid_state(
                    "Only draft activity template versions can be edited."
                )
            updated = await repository.get(template_id, version)
            if updated is None:
                raise _version_missing()
            return template_version_message(updated)

    async def PublishActivityTemplateVersion(
        self,
        request: pb.PublishActivityTemplateVersionRequest,
        context: ServicerContext[
            pb.PublishActivityTemplateVersionRequest, pb.ActivityTemplateVersion
        ],
    ) -> pb.ActivityTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            return await _change_publication(connection, request.name, publish=True)

    async def ArchiveActivityTemplateVersion(
        self,
        request: pb.ArchiveActivityTemplateVersionRequest,
        context: ServicerContext[
            pb.ArchiveActivityTemplateVersionRequest, pb.ActivityTemplateVersion
        ],
    ) -> pb.ActivityTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            return await _change_publication(connection, request.name, publish=False)


async def _change_publication(
    connection: AsyncConnection, name: str, *, publish: bool
) -> pb.ActivityTemplateVersion:
    template_id, version = version_id(name, "activityTemplates")
    repository = ActivityTemplateRepository(connection)
    if await repository.get_for_update(template_id, version) is None:
        raise _version_missing()
    if publish:
        if not await repository.publish(template_id, version):
            raise _invalid_state(
                "Only draft activity template versions can be published."
            )
    elif not await repository.archive(template_id, version):
        raise _invalid_state(
            "Only published activity template versions can be archived."
        )
    current = await repository.get(template_id, version)
    if current is None:
        raise _version_missing()
    return template_version_message(current)


async def _require_category(connection: AsyncConnection, category_id: UUID) -> None:
    if await CategoryRepository(connection).get(category_id) is None:
        raise RpcFailure(
            StatusCode.NOT_FOUND, "CATEGORY_NOT_FOUND", "Category not found."
        )


def _version_missing() -> RpcFailure:
    return RpcFailure(
        StatusCode.NOT_FOUND,
        "ACTIVITY_TEMPLATE_VERSION_NOT_FOUND",
        "Activity template or version not found.",
    )


def _invalid_state(message: str) -> RpcFailure:
    return RpcFailure(
        StatusCode.FAILED_PRECONDITION, "ACTIVITY_TEMPLATE_STATE_INVALID", message
    )
