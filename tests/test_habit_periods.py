from datetime import UTC, datetime, timedelta

import pytest

from kutimo.habits.evaluation import period_window
from kutimo.habits.rules import Period


def test_daily_period_uses_local_midnight_across_daylight_saving_time() -> None:
    # Given: the New York spring daylight-saving transition day.
    at = datetime(2026, 3, 8, 12, tzinfo=UTC)

    # When
    start, end = period_window(Period.DAILY, "America/New_York", at)

    # Then: the local calendar day is 23 hours long in UTC.
    assert start == datetime(2026, 3, 8, 5, tzinfo=UTC)
    assert end == datetime(2026, 3, 9, 4, tzinfo=UTC)
    assert end - start == timedelta(hours=23)


def test_weekly_period_starts_monday_in_the_habits_time_zone() -> None:
    # Given: a Sunday evening in New York.
    at = datetime(2026, 3, 8, 23, tzinfo=UTC)

    # When
    start, end = period_window(Period.WEEKLY, "America/New_York", at)

    # Then: the period begins Monday at local midnight and includes the DST change.
    assert start == datetime(2026, 3, 2, 5, tzinfo=UTC)
    assert end == datetime(2026, 3, 9, 4, tzinfo=UTC)
    assert end - start == timedelta(hours=167)


def test_period_window_rejects_a_naive_evaluation_time() -> None:
    # Given: a timestamp without a timezone.
    at = datetime(2026, 3, 8, 12)

    # When / Then
    with pytest.raises(ValueError, match="UTC offset"):
        period_window(Period.DAILY, "UTC", at)
