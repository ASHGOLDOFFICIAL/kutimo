from datetime import UTC, datetime
from uuid import UUID

from grpc import StatusCode
from grpc.aio import ServicerContext

from kutimo.catalogue.filters import InvalidCategoryFilter, category_filter
from kutimo.habits.evaluation import HabitEvaluator
from kutimo.habits.instances import HabitRepository, HabitTemplateUnavailable
from kutimo.habits.rpc_models import habit_message, parse_goal, template_message
from kutimo.habits.templates import HabitTemplateRepository
from kutimo.rpc.context import RpcContext, invalid_argument
from kutimo.rpc.errors import RpcFailure
from kutimo.rpc.pagination import decode_page_token, encode_page_token, page_size
from kutimo.rpc.resource_names import resource_id
from kutimo.rpc.v1 import habit_pb2 as pb
from kutimo.rpc.v1.habit_pb2_grpc import HabitServiceServicer


class HabitService(HabitServiceServicer):
    def __init__(self, context: RpcContext) -> None:
        self._context = context

    async def EvaluateHabit(
        self,
        request: pb.EvaluateHabitRequest,
        context: ServicerContext[pb.EvaluateHabitRequest, pb.EvaluateHabitResponse],
    ) -> pb.EvaluateHabitResponse:
        async with self._context.request(context) as (_, user):
            if self._context.engine is None:
                raise RpcFailure(
                    StatusCode.UNAVAILABLE,
                    "DATABASE_UNAVAILABLE",
                    "Database storage is unavailable.",
                )
            at = (
                request.as_of.ToDatetime(tzinfo=UTC)
                if request.HasField("as_of")
                else datetime.now(UTC)
            )
            evaluator = HabitEvaluator(self._context.engine)
            habit_id = resource_id(request.name, "habits")
            result = await evaluator.evaluate_with_streak(str(user), habit_id, at=at)
            if result is None:
                raise _habit_missing()
            evaluation, streak = result
            response = pb.EvaluateHabitResponse(
                name=request.name,
                total=str(evaluation.measurement.total),
                goal_met=evaluation.complete,
                period_closed=evaluation.closed,
                matched_records=evaluation.measurement.matched_records,
                missing_measurements=evaluation.measurement.missing_measurements,
                current_streak=streak,
            )
            response.period_start.FromDatetime(evaluation.start)
            response.period_end.FromDatetime(evaluation.end)
            return response

    async def ListHabitTemplates(
        self,
        request: pb.ListHabitTemplatesRequest,
        context: ServicerContext[
            pb.ListHabitTemplatesRequest, pb.ListHabitTemplatesResponse
        ],
    ) -> pb.ListHabitTemplatesResponse:
        async with self._context.request(context) as (connection, _):
            limit = page_size(request.page_size)
            try:
                if len(request.filter) > 128:
                    raise InvalidCategoryFilter("The filter exceeds 128 characters.")
                category = category_filter(request.filter)
            except InvalidCategoryFilter as error:
                raise invalid_argument("INVALID_FILTER", error) from None
            prefix = b"HT" + (category.bytes if category is not None else b"")
            after = _page_position(request.page_token, prefix)
            templates = await HabitTemplateRepository(connection).list_published(
                limit=limit + 1, after=after, category_id=category
            )
            response = pb.ListHabitTemplatesResponse()
            for template in templates[:limit]:
                template_message(template, into=response.habit_templates.add())
            if len(templates) > limit:
                response.next_page_token = encode_page_token(
                    prefix + templates[limit - 1].template_id.bytes
                )
            return response

    async def GetHabitTemplate(
        self,
        request: pb.GetHabitTemplateRequest,
        context: ServicerContext[pb.GetHabitTemplateRequest, pb.HabitTemplate],
    ) -> pb.HabitTemplate:
        async with self._context.request(context) as (connection, _):
            template = await HabitTemplateRepository(connection).get_published(
                resource_id(request.name, "habitTemplates")
            )
            if template is None:
                raise _template_unavailable()
            return template_message(template)

    async def CreateHabit(
        self,
        request: pb.CreateHabitRequest,
        context: ServicerContext[pb.CreateHabitRequest, pb.Habit],
    ) -> pb.Habit:
        async with self._context.request(context) as (connection, user):
            entry = request.habit
            if entry.template_version < 1:
                raise ValueError("Supply a positive habit template version")
            try:
                habit = await HabitRepository(connection).create(
                    str(user),
                    resource_id(entry.habit_template, "habitTemplates"),
                    entry.template_version,
                    entry.display_name,
                    {
                        key: parse_goal(value)
                        for key, value in entry.goal_parameters.items()
                    },
                    time_zone=entry.time_zone or "UTC",
                )
            except HabitTemplateUnavailable:
                raise _template_unavailable() from None
            return habit_message(habit)

    async def ListHabits(
        self,
        request: pb.ListHabitsRequest,
        context: ServicerContext[pb.ListHabitsRequest, pb.ListHabitsResponse],
    ) -> pb.ListHabitsResponse:
        async with self._context.request(context) as (connection, user):
            limit = page_size(request.page_size)
            prefix = b"HI" + bytes([request.show_inactive]) + user.bytes
            habits = await HabitRepository(connection).list(
                str(user),
                limit=limit + 1,
                after=_page_position(request.page_token, prefix),
                show_inactive=request.show_inactive,
            )
            response = pb.ListHabitsResponse()
            for habit in habits[:limit]:
                habit_message(habit, into=response.habits.add())
            if len(habits) > limit:
                response.next_page_token = encode_page_token(
                    prefix + habits[limit - 1].id.bytes
                )
            return response

    async def GetHabit(
        self,
        request: pb.GetHabitRequest,
        context: ServicerContext[pb.GetHabitRequest, pb.Habit],
    ) -> pb.Habit:
        async with self._context.request(context) as (connection, user):
            habit = await HabitRepository(connection).get(
                str(user), resource_id(request.name, "habits")
            )
            if habit is None:
                raise _habit_missing()
            return habit_message(habit)

    async def UpdateHabit(
        self,
        request: pb.UpdateHabitRequest,
        context: ServicerContext[pb.UpdateHabitRequest, pb.Habit],
    ) -> pb.Habit:
        async with self._context.request(context) as (connection, user):
            if set(request.update_mask.paths) not in (set(), {"*"}, {"display_name"}):
                raise ValueError("This method only updates display_name")
            habit = await HabitRepository(connection).rename(
                str(user),
                resource_id(request.habit.name, "habits"),
                request.habit.display_name,
            )
            if habit is None:
                raise _habit_missing()
            return habit_message(habit)

    async def DeactivateHabit(
        self,
        request: pb.DeactivateHabitRequest,
        context: ServicerContext[pb.DeactivateHabitRequest, pb.Habit],
    ) -> pb.Habit:
        async with self._context.request(context) as (connection, user):
            habit = await HabitRepository(connection).deactivate(
                str(user), resource_id(request.name, "habits")
            )
            if habit is None:
                raise _habit_missing()
            return habit_message(habit)


def _page_position(token: str, prefix: bytes) -> UUID | None:
    return UUID(bytes=decode_page_token(token, prefix, 16)) if token else None


def _template_unavailable() -> RpcFailure:
    return RpcFailure(
        StatusCode.NOT_FOUND,
        "HABIT_TEMPLATE_NOT_FOUND",
        "Published habit template or version not found.",
    )


def _habit_missing() -> RpcFailure:
    return RpcFailure(StatusCode.NOT_FOUND, "HABIT_NOT_FOUND", "Habit not found.")
