from decimal import Decimal, InvalidOperation
from uuid import UUID

from kutimo.catalogue.template_status import TemplateStatus
from kutimo.habits.instances import Habit
from kutimo.habits.rules import Aggregation, GoalParameter, HabitRule, Period
from kutimo.habits.templates import HabitTemplateDetails, HabitTemplateVersion
from kutimo.rpc.resource_names import resource_id
from kutimo.rpc.v1 import activity_pb2 as activity_pb
from kutimo.rpc.v1 import habit_pb2 as pb

_aggregations = {
    Aggregation.COUNT: pb.HABIT_AGGREGATION_COUNT,
    Aggregation.SUM: pb.HABIT_AGGREGATION_SUM,
}
_periods = {
    Period.DAILY: pb.HABIT_PERIOD_DAILY,
    Period.WEEKLY: pb.HABIT_PERIOD_WEEKLY,
    Period.MONTHLY: pb.HABIT_PERIOD_MONTHLY,
}
_states = {
    TemplateStatus.DRAFT: activity_pb.TEMPLATE_STATE_DRAFT,
    TemplateStatus.PUBLISHED: activity_pb.TEMPLATE_STATE_PUBLISHED,
    TemplateStatus.ARCHIVED: activity_pb.TEMPLATE_STATE_ARCHIVED,
}
_domain_aggregations = {wire: domain for domain, wire in _aggregations.items()}
_domain_periods = {wire: domain for domain, wire in _periods.items()}


def parse_goal(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation:
        raise ValueError("Goal values must be decimal numbers") from None


def read_rule(message: pb.HabitRule) -> HabitRule:
    aggregation = _domain_aggregations.get(message.aggregation)
    period = _domain_periods.get(message.period)
    if aggregation is None or period is None:
        raise ValueError("A habit rule needs a supported aggregation and period")
    return HabitRule(
        aggregation,
        period,
        lower=_read_parameter(message.lower) if message.HasField("lower") else None,
        upper=_read_parameter(message.upper) if message.HasField("upper") else None,
        field_key=message.field_key if message.HasField("field_key") else None,
    )


def _read_parameter(message: pb.GoalParameter) -> GoalParameter:
    return GoalParameter(
        key=message.key,
        display_name=message.display_name,
        description=message.description,
        unit=message.unit if message.HasField("unit") else None,
        minimum=parse_goal(message.minimum) if message.HasField("minimum") else None,
        maximum=parse_goal(message.maximum) if message.HasField("maximum") else None,
        default=parse_goal(message.default_value)
        if message.HasField("default_value")
        else None,
    )


def read_details(message: pb.HabitTemplateDetails) -> HabitTemplateDetails:
    return HabitTemplateDetails(
        category_id=UUID(message.category_id),
        activity_template_id=resource_id(
            message.activity_template, "activityTemplates"
        ),
        display_name=message.display_name,
        description=message.description,
        rule=read_rule(message.rule),
    )


def _write_parameter(message: pb.GoalParameter, parameter: GoalParameter) -> None:
    message.key = parameter.key
    message.display_name = parameter.display_name
    message.description = parameter.description
    if parameter.unit is not None:
        message.unit = parameter.unit
    if parameter.minimum is not None:
        message.minimum = str(parameter.minimum)
    if parameter.maximum is not None:
        message.maximum = str(parameter.maximum)
    if parameter.default is not None:
        message.default_value = str(parameter.default)


def _write_details(
    message: pb.HabitTemplateDetails, details: HabitTemplateDetails
) -> None:
    message.category_id = str(details.category_id)
    message.display_name = details.display_name
    message.description = details.description
    message.activity_template = f"activityTemplates/{details.activity_template_id}"
    rule = details.rule
    message.rule.aggregation = _aggregations[rule.aggregation]
    message.rule.period = _periods[rule.period]
    if rule.field_key is not None:
        message.rule.field_key = rule.field_key
    if rule.lower is not None:
        _write_parameter(message.rule.lower, rule.lower)
    if rule.upper is not None:
        _write_parameter(message.rule.upper, rule.upper)


def template_message(
    template: HabitTemplateVersion, *, into: pb.HabitTemplate | None = None
) -> pb.HabitTemplate:
    message = into if into is not None else pb.HabitTemplate()
    message.name = f"habitTemplates/{template.template_id}"
    message.version = template.version
    message.state = _states[template.status]
    _write_details(message.details, template.details)
    return message


def version_message(template: HabitTemplateVersion) -> pb.HabitTemplateVersion:
    message = pb.HabitTemplateVersion(
        name=f"habitTemplates/{template.template_id}/versions/{template.version}",
        state=_states[template.status],
    )
    _write_details(message.details, template.details)
    return message


def habit_message(habit: Habit, *, into: pb.Habit | None = None) -> pb.Habit:
    message = into if into is not None else pb.Habit()
    message.name = f"habits/{habit.id}"
    message.habit_template = f"habitTemplates/{habit.template_id}"
    message.template_version = habit.template_version
    message.display_name = habit.display_name
    message.goal_parameters.update(
        {key: str(value) for key, value in habit.goal_parameters.items()}
    )
    message.time_zone = habit.time_zone
    message.create_time.FromDatetime(habit.created_at)
    if habit.deactivated_at is not None:
        message.deactivate_time.FromDatetime(habit.deactivated_at)
    return message
