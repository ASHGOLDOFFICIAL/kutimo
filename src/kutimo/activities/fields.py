from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class FieldType(StrEnum):
    FLOAT = "float"
    INTEGER = "integer"
    STRING = "string"
    BOOLEAN = "boolean"


@dataclass(frozen=True, slots=True)
class ActivityField:
    key: str
    label: str
    field_type: FieldType
    required: bool
    unit: str | None = None
    minimum: Decimal | None = None
    maximum: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.key.strip() or not self.label.strip():
            raise ValueError("Field keys and labels must be nonblank")
        if self.field_type in (FieldType.STRING, FieldType.BOOLEAN) and any(
            item is not None for item in (self.unit, self.minimum, self.maximum)
        ):
            raise ValueError(
                f"Only numeric fields may have units or bounds: {self.key}"
            )
        for bound in (self.minimum, self.maximum):
            if bound is not None and not bound.is_finite():
                raise ValueError(f"Bounds must be finite for field {self.key}")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError(f"Minimum exceeds maximum for field {self.key}")

    def validate(self, value: object) -> None:
        match self.field_type:
            case FieldType.STRING if isinstance(value, str):
                return
            case FieldType.BOOLEAN if isinstance(value, bool):
                return
            case FieldType.INTEGER if type(value) is int:
                self._validate_number(Decimal(value))
            case FieldType.FLOAT if isinstance(
                value, (int, float, Decimal)
            ) and not isinstance(value, bool):
                self._validate_number(Decimal(str(value)))
            case _:
                raise ValueError(f"Field {self.key} must be of type {self.field_type}")

    def _validate_number(self, value: Decimal) -> None:
        if not value.is_finite():
            raise ValueError(f"Field {self.key} must be a finite number")
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"Field {self.key} is below its minimum")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"Field {self.key} is above its maximum")


@dataclass(frozen=True, slots=True)
class ActivityFields:
    fields: tuple[ActivityField, ...]

    def __post_init__(self) -> None:
        if len({field.key for field in self.fields}) != len(self.fields):
            raise ValueError("Activity field keys must be unique")

    def validate(self, values: Mapping[str, object]) -> None:
        known_keys = {field.key for field in self.fields}
        if values.keys() - known_keys:
            raise ValueError("Activity contains unknown fields")

        for field in self.fields:
            if field.key in values:
                field.validate(values[field.key])
            elif field.required:
                raise ValueError(f"Missing required field {field.key}")
