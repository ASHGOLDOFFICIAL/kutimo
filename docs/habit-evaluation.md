# Habit evaluation

Each habit stores an IANA time zone. Clients may provide one when creating a
habit; omitted values use UTC. Daily periods follow local midnight, weekly
periods start Monday, and monthly periods start on the first day. Periods are
half-open intervals, so an activity at the end boundary belongs to the next
period. Calendar boundaries are converted to UTC for record queries, including
daylight-saving changes.

Count rules include records from every version of the associated activity
template. Sum rules include numeric values only when the field key and unit
match the rule. Missing values do not contribute to sums and are reported
separately. Goal completion is derived from the configured inclusive lower and
upper bounds. `EvaluateHabit` evaluates the period containing `as_of`, or
the current period when `as_of` is omitted. Its result is computed from current
records, so edits and soft deletion are reflected without a stored completion
flag.

Only closed periods count toward streaks. Streak history must be recalculated
from records after corrections; no independent completion state is stored.
