from decimal import Decimal

import pytest

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType


def reading_fields() -> ActivityFields:
    return ActivityFields(
        (
            ActivityField(
                "minutes",
                "Minutes read",
                FieldType.FLOAT,
                required=True,
                unit="min",
                minimum=Decimal("1"),
                maximum=Decimal("120"),
            ),
            ActivityField("pages", "Pages read", FieldType.INTEGER, required=False),
            ActivityField("title", "Book title", FieldType.STRING, required=False),
            ActivityField(
                "finished", "Book finished", FieldType.BOOLEAN, required=False
            ),
        )
    )


@pytest.mark.parametrize("minutes", [1, 12.5, Decimal("12.5"), 120])
def test_reading_fields_accept_numeric_values_at_and_within_bounds(
    minutes: int | float | Decimal,
) -> None:
    # Given
    fields = reading_fields()

    # When / Then
    fields.validate({"minutes": minutes})
    fields.validate(
        {"minutes": minutes, "pages": 3, "title": "Example", "finished": True}
    )


@pytest.mark.parametrize(
    ("values", "error"),
    [
        ({}, "Missing required field"),
        ({"unexpected": Decimal("1")}, "unknown fields"),
        ({"minutes": Decimal("NaN")}, "finite number"),
        ({"minutes": "30"}, "type float"),
        ({"minutes": True}, "type float"),
        ({"minutes": 30, "pages": 3.0}, "type integer"),
        ({"minutes": 30, "pages": True}, "type integer"),
        ({"minutes": 30, "title": 42}, "type string"),
        ({"minutes": 30, "finished": 1}, "type boolean"),
        ({"minutes": Decimal("0")}, "below its minimum"),
        ({"minutes": Decimal("121")}, "above its maximum"),
    ],
)
def test_reading_fields_reject_invalid_values(
    values: dict[str, object], error: str
) -> None:
    # Given
    fields = reading_fields()

    # When
    with pytest.raises(ValueError) as failure:
        fields.validate(values)

    # Then
    assert error in str(failure.value)
