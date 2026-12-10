from decimal import Decimal

import pytest

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.records import ActivityValue
from kutimo.habits.rules import Aggregation, GoalParameter, HabitRule, Period


def test_same_matching_activities_can_count_and_sum_toward_two_goals() -> None:
    # Given
    count = HabitRule(
        Aggregation.COUNT,
        Period.WEEKLY,
        lower=GoalParameter("sessions", "Sessions", default=Decimal(3)),
    )
    total = HabitRule(
        Aggregation.SUM,
        Period.WEEKLY,
        field_key="minutes",
        lower=GoalParameter("minutes", "Minutes", unit="min", default=Decimal(120)),
    )
    entries: list[dict[str, ActivityValue]] = [{"minutes": 25}, {"minutes": 10.5}]

    # When
    occurrence_count = count.aggregate(entries)
    measured_total = total.aggregate(entries)

    # Then
    assert occurrence_count == Decimal(2)
    assert measured_total == Decimal("35.5")
    assert count.configure({}) == {"sessions": Decimal(3)}
    assert total.configure({"minutes": Decimal(60)}) == {"minutes": Decimal(60)}
    assert not count.meets_goal(occurrence_count, {})
    assert total.meets_goal(measured_total, {"minutes": Decimal("35.5")})


def test_sum_rejects_a_text_field_and_goals_reject_an_inverted_range() -> None:
    # Given
    rule = HabitRule(
        Aggregation.SUM,
        Period.DAILY,
        field_key="minutes",
        lower=GoalParameter("lower", "Minimum"),
        upper=GoalParameter("upper", "Maximum"),
    )
    fields = ActivityFields((ActivityField("minutes", "Note", FieldType.STRING, True),))

    # When / Then
    with pytest.raises(ValueError, match="numeric activity field"):
        rule.validate_activity_fields(fields)
    with pytest.raises(ValueError, match="lower goal exceeds"):
        rule.configure({"lower": Decimal(5), "upper": Decimal(4)})


def test_upper_and_range_goals_include_their_boundaries() -> None:
    # Given
    lower = GoalParameter("minimum", "Minimum", default=Decimal(2))
    upper = GoalParameter("maximum", "Maximum", default=Decimal(4))
    maximum = HabitRule(Aggregation.COUNT, Period.DAILY, upper=upper)
    between = HabitRule(Aggregation.COUNT, Period.DAILY, lower=lower, upper=upper)

    # When
    maximum_results = [maximum.meets_goal(Decimal(value), {}) for value in (4, 5)]
    range_results = [between.meets_goal(Decimal(value), {}) for value in (1, 2, 4, 5)]

    # Then
    assert maximum_results == [True, False]
    assert range_results == [False, True, True, False]
