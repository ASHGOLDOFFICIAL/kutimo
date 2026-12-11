from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from enum import StrEnum
from typing import cast

from kutimo.activities.fields import ActivityFields, FieldType
from kutimo.activities.records import ActivityValue


class Aggregation(StrEnum):
    COUNT = "count"
    SUM = "sum"


class Period(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


@dataclass(frozen=True, slots=True)
class GoalParameter:
    key: str
    display_name: str
    description: str = ""
    unit: str | None = None
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    default: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.key.strip() or not self.display_name.strip():
            raise ValueError("Goal parameters need a key and display name")
        if any(
            value is not None and not value.is_finite()
            for value in (self.minimum, self.maximum, self.default)
        ):
            raise ValueError("Goal parameter limits and defaults must be finite")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("Goal parameter minimum exceeds its maximum")
        if self.default is not None:
            self.validate(self.default)

    def validate(self, value: Decimal) -> None:
        if not value.is_finite():
            raise ValueError(f"Goal parameter {self.key} must be finite")
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"Goal parameter {self.key} is below its minimum")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"Goal parameter {self.key} is above its maximum")


@dataclass(frozen=True, slots=True)
class HabitRule:
    aggregation: Aggregation
    period: Period
    lower: GoalParameter | None = None
    upper: GoalParameter | None = None
    field_key: str | None = None

    def __post_init__(self) -> None:
        if self.lower is None and self.upper is None:
            raise ValueError("A habit rule needs at least one goal bound")
        if self.lower is not None and self.upper is not None:
            if self.lower.key == self.upper.key:
                raise ValueError("Goal bound keys must differ")
            if (
                self.lower.default is not None
                and self.upper.default is not None
                and self.lower.default > self.upper.default
            ):
                raise ValueError(
                    "The default lower goal exceeds the default upper goal"
                )
        if self.aggregation == Aggregation.COUNT and self.field_key is not None:
            raise ValueError("An occurrence count does not take a field key")
        if self.aggregation == Aggregation.SUM and not (self.field_key or "").strip():
            raise ValueError("A sum needs a numeric activity field key")
        if self.aggregation == Aggregation.COUNT:
            for bound in self.parameters:
                for value in (bound.minimum, bound.maximum, bound.default):
                    if value is not None:
                        self._validate_count(value)

    @property
    def parameters(self) -> tuple[GoalParameter, ...]:
        return tuple(bound for bound in (self.lower, self.upper) if bound is not None)

    def validate_activity_fields(self, fields: ActivityFields) -> None:
        if self.aggregation == Aggregation.COUNT:
            return
        for candidate in fields.fields:
            if candidate.key == self.field_key and candidate.field_type in {
                FieldType.INTEGER,
                FieldType.FLOAT,
            }:
                if any(
                    parameter.unit is not None and parameter.unit != candidate.unit
                    for parameter in self.parameters
                ):
                    raise ValueError("Goal units must match the activity field unit")
                return
        raise ValueError("A sum must reference a numeric activity field")

    def bind_activity_units(self, fields: ActivityFields) -> "HabitRule":
        """Pin goal units to the numeric activity field when publishing."""
        if self.aggregation == Aggregation.COUNT:
            return self
        for candidate in fields.fields:
            if candidate.key == self.field_key and candidate.field_type in {
                FieldType.INTEGER,
                FieldType.FLOAT,
            }:
                self.validate_activity_fields(fields)
                return replace(
                    self,
                    lower=replace(self.lower, unit=candidate.unit)
                    if self.lower is not None
                    else None,
                    upper=replace(self.upper, unit=candidate.unit)
                    if self.upper is not None
                    else None,
                )
        self.validate_activity_fields(fields)
        raise AssertionError("Activity field validation returned without a field")

    def configure(self, values: Mapping[str, Decimal]) -> dict[str, Decimal]:
        if values.keys() - {parameter.key for parameter in self.parameters}:
            raise ValueError("Habit contains unknown goal parameters")
        configured: dict[str, Decimal] = {}
        for parameter in self.parameters:
            value = values.get(parameter.key, parameter.default)
            if value is None:
                raise ValueError(f"Missing goal parameter {parameter.key}")
            parameter.validate(value)
            if self.aggregation == Aggregation.COUNT:
                self._validate_count(value)
            configured[parameter.key] = value
        if (
            self.lower is not None
            and self.upper is not None
            and configured[self.lower.key] > configured[self.upper.key]
        ):
            raise ValueError("The lower goal exceeds the upper goal")
        return configured

    def meets_goal(self, aggregate: Decimal, values: Mapping[str, Decimal]) -> bool:
        if not aggregate.is_finite():
            raise ValueError("A goal can only be compared to a finite aggregate")
        configured = self.configure(values)
        return (self.lower is None or aggregate >= configured[self.lower.key]) and (
            self.upper is None or aggregate <= configured[self.upper.key]
        )

    def aggregate(
        self, matched_values: Iterable[Mapping[str, ActivityValue]]
    ) -> Decimal:
        """Aggregate values already selected for the habit and period."""
        if self.aggregation == Aggregation.COUNT:
            return Decimal(sum(1 for _ in matched_values))

        readings: list[Decimal] = []
        for values in matched_values:
            value = values.get(self.field_key or "")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("A matched activity needs a numeric measurement")
            reading = Decimal(str(value))
            if not reading.is_finite():
                raise ValueError("Activity measurements must be finite")
            if reading:
                readings.append(reading)
        if not readings:
            return Decimal(0)
        with localcontext() as context:
            # Retain all decimal places and allow enough digits for carries.
            context.prec = (
                max(reading.adjusted() for reading in readings)
                - min(cast(int, reading.as_tuple().exponent) for reading in readings)
                + len(str(len(readings)))
                + 1
            )
            return sum(readings, Decimal(0))

    @staticmethod
    def _validate_count(value: Decimal) -> None:
        if value < 0 or value != value.to_integral_value():
            raise ValueError("Count goals must be nonnegative whole numbers")
