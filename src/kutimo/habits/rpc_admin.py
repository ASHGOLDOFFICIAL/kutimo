from uuid import UUID

from grpc import StatusCode
from grpc.aio import ServicerContext
from sqlalchemy.ext.asyncio import AsyncConnection

from kutimo.activities.templates import ActivityTemplateRepository
from kutimo.catalogue.categories import CategoryRepository
from kutimo.catalogue.template_status import TemplateStatus
from kutimo.habits.rpc_models import (
    read_details,
    read_rule,
    template_message,
    version_message,
)
from kutimo.habits.templates import HabitTemplateDetails, HabitTemplateRepository
from kutimo.rpc.context import PermissionCheck, RpcContext
from kutimo.rpc.errors import RpcFailure
from kutimo.rpc.resource_names import resource_id, version_id
from kutimo.rpc.v1 import habit_pb2 as pb
from kutimo.rpc.v1.habit_pb2_grpc import HabitTemplateAdminServiceServicer


class HabitTemplateAdministration(HabitTemplateAdminServiceServicer):
    def __init__(self, context: RpcContext, permission: str | None) -> None:
        self._context = context
        self._permission = PermissionCheck(
            permission,
            "HABIT_TEMPLATE_PERMISSION_DENIED",
            "The caller cannot manage habit templates.",
        )

    async def CreateHabitTemplate(
        self,
        request: pb.CreateHabitTemplateRequest,
        context: ServicerContext[pb.CreateHabitTemplateRequest, pb.HabitTemplate],
    ) -> pb.HabitTemplate:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            details = read_details(request.habit_template.details)
            await _require_references(connection, details)
            return template_message(
                await HabitTemplateRepository(connection).create(details)
            )

    async def CreateHabitTemplateVersion(
        self,
        request: pb.CreateHabitTemplateVersionRequest,
        context: ServicerContext[
            pb.CreateHabitTemplateVersionRequest, pb.HabitTemplateVersion
        ],
    ) -> pb.HabitTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            template_id = resource_id(request.parent, "habitTemplates")
            repository = HabitTemplateRepository(connection)
            if await repository.get(template_id, 1) is None:
                raise _missing()
            details = read_details(request.habit_template_version.details)
            await _require_references(connection, details)
            draft = await repository.create_replacement(template_id, details)
            if draft is None:
                raise RpcFailure(
                    StatusCode.ALREADY_EXISTS,
                    "HABIT_TEMPLATE_DRAFT_EXISTS",
                    "This habit template already has a draft.",
                )
            return version_message(draft)

    async def GetHabitTemplateVersion(
        self,
        request: pb.GetHabitTemplateVersionRequest,
        context: ServicerContext[
            pb.GetHabitTemplateVersionRequest, pb.HabitTemplateVersion
        ],
    ) -> pb.HabitTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            template_id, version = version_id(request.name, "habitTemplates")
            template = await HabitTemplateRepository(connection).get(
                template_id, version
            )
            if template is None:
                raise _missing()
            return version_message(template)

    async def UpdateHabitTemplateVersion(
        self,
        request: pb.UpdateHabitTemplateVersionRequest,
        context: ServicerContext[
            pb.UpdateHabitTemplateVersionRequest, pb.HabitTemplateVersion
        ],
    ) -> pb.HabitTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            patch = request.habit_template_version
            template_id, version = version_id(patch.name, "habitTemplates")
            repository = HabitTemplateRepository(connection)
            current = await repository.get_for_update(template_id, version)
            if current is None:
                raise _missing()
            if current.status != TemplateStatus.DRAFT:
                raise _wrong_state("Only draft habit template versions can be edited.")

            mask = set(request.update_mask.paths)
            if mask in ({"*"}, {"details"}) or (not mask and patch.HasField("details")):
                details = read_details(patch.details)
            else:
                details = _patch_details(
                    patch.details, current.details, mask - {"name", "state"}
                )
            await _require_references(connection, details)
            if not await repository.update_draft(template_id, version, details):
                raise _wrong_state("Only draft habit template versions can be edited.")
            updated = await repository.get(template_id, version)
            if updated is None:
                raise _missing()
            return version_message(updated)

    async def PublishHabitTemplateVersion(
        self,
        request: pb.PublishHabitTemplateVersionRequest,
        context: ServicerContext[
            pb.PublishHabitTemplateVersionRequest, pb.HabitTemplateVersion
        ],
    ) -> pb.HabitTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            return await _change_publication(connection, request.name, publish=True)

    async def ArchiveHabitTemplateVersion(
        self,
        request: pb.ArchiveHabitTemplateVersionRequest,
        context: ServicerContext[
            pb.ArchiveHabitTemplateVersionRequest, pb.HabitTemplateVersion
        ],
    ) -> pb.HabitTemplateVersion:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            return await _change_publication(connection, request.name, publish=False)


def _patch_details(
    patch: pb.HabitTemplateDetails, current: HabitTemplateDetails, mask: set[str]
) -> HabitTemplateDetails:
    if mask - {
        "details.category_id",
        "details.display_name",
        "details.description",
        "details.activity_template",
        "details.rule",
    }:
        raise ValueError("The field mask contains an unsupported path")
    return HabitTemplateDetails(
        UUID(patch.category_id)
        if "details.category_id" in mask
        else current.category_id,
        resource_id(patch.activity_template, "activityTemplates")
        if "details.activity_template" in mask
        else current.activity_template_id,
        patch.display_name if "details.display_name" in mask else current.display_name,
        patch.description if "details.description" in mask else current.description,
        read_rule(patch.rule) if "details.rule" in mask else current.rule,
    )


async def _change_publication(
    connection: AsyncConnection, name: str, *, publish: bool
) -> pb.HabitTemplateVersion:
    template_id, version = version_id(name, "habitTemplates")
    repository = HabitTemplateRepository(connection)
    if await repository.get_for_update(template_id, version) is None:
        raise _missing()
    if publish:
        if not await repository.publish(template_id, version):
            raise _wrong_state("Only draft habit template versions can be published.")
    elif not await repository.archive(template_id, version):
        raise _wrong_state("Only published habit template versions can be archived.")
    current = await repository.get(template_id, version)
    if current is None:
        raise _missing()
    return version_message(current)


async def _require_references(
    connection: AsyncConnection, details: HabitTemplateDetails
) -> None:
    if await CategoryRepository(connection).get(details.category_id) is None:
        raise RpcFailure(
            StatusCode.NOT_FOUND, "CATEGORY_NOT_FOUND", "Category not found."
        )
    source = await ActivityTemplateRepository(connection).get(
        details.activity_template_id, 1
    )
    if source is None:
        raise RpcFailure(
            StatusCode.NOT_FOUND,
            "ACTIVITY_TEMPLATE_NOT_FOUND",
            "Activity template not found.",
        )


def _missing() -> RpcFailure:
    return RpcFailure(
        StatusCode.NOT_FOUND,
        "HABIT_TEMPLATE_VERSION_NOT_FOUND",
        "Habit template or version not found.",
    )


def _wrong_state(message: str) -> RpcFailure:
    return RpcFailure(
        StatusCode.FAILED_PRECONDITION, "HABIT_TEMPLATE_STATE_INVALID", message
    )
