# Habit gRPC API

The [habit contract](../src/kutimo/rpc/v1/habit.proto) exposes `HabitService`
and `HabitTemplateAdminService`. All RPCs require an Autentigo access token.
Template writes and version inspection also require the provisioned Rajtigo
permission configured as `RAJTIGO_HABIT_TEMPLATES_PERMISSION`.

A habit template defines one rule over an activity template. It can count
occurrences or sum a named numeric entry field. Count goals use whole numbers.
A sum's goal unit must match the activity field unit when supplied. The rule
records daily, weekly, or monthly periodicity and declares a minimum, maximum,
or inclusive range through named parameters. Parameters can define a label,
unit, bounds, and a default. Decimal strings preserve goal precision.

Administrators create and edit draft versions. Publishing a replacement
archives the existing published version in the same transaction. Users browse
published templates with `ListHabitTemplates` or `GetHabitTemplate`, then
instantiate a specific published version through `CreateHabit`. Their habits
retain that version and the configured goals after the template is replaced.

Users can list, get, rename, and deactivate their own habits. Inactive habits
are excluded from listing by default. Goal editing, calendar evaluation,
progress, and streaks are pending their historical and calendar rules.
