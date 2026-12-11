"""Create starter learning, nutrition, and sports templates in a Kutimo instance.

Run with ``uv run --locked python tools/seed_demo_catalogue.py``. The script
prompts for an administrator access token unless KUTIMO_ACCESS_TOKEN is set.
"""

from __future__ import annotations

import argparse
import getpass
import os
from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

import grpc

from kutimo.rpc.v1 import activity_pb2 as activity_pb
from kutimo.rpc.v1 import activity_pb2_grpc, category_pb2_grpc, habit_pb2_grpc
from kutimo.rpc.v1 import category_pb2 as category_pb
from kutimo.rpc.v1 import habit_pb2 as habit_pb


@dataclass(frozen=True, slots=True)
class DemoCategory:
    key: str
    display_name: str
    description: str

    @property
    def id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"kutimo-demo-category-{self.key}")


@dataclass(frozen=True, slots=True)
class DemoActivity:
    key: str
    category: DemoCategory
    display_name: str
    description: str
    fields: tuple[activity_pb.ActivityField, ...]


@dataclass(frozen=True, slots=True)
class DemoHabit:
    category: DemoCategory
    activity: DemoActivity
    display_name: str
    description: str
    aggregation: habit_pb.HabitAggregation.ValueType
    period: habit_pb.HabitPeriod.ValueType
    target: str
    unit: str | None = None
    field_key: str | None = None


LEARNING = DemoCategory("learning", "Learning", "Study, reading, and skill practice.")
NUTRITION = DemoCategory("nutrition", "Nutrition", "Meals, food, and hydration.")
SPORTS = DemoCategory("sports", "Sports", "Training and physical activity.")

STUDY_SESSION = DemoActivity(
    "study-session",
    LEARNING,
    "Study session",
    "Record focused study or practice time.",
    (
        activity_pb.ActivityField(
            key="duration_minutes",
            label="Duration",
            field_type=activity_pb.FIELD_TYPE_INTEGER,
            required=True,
            unit="min",
            minimum="1",
            maximum="1440",
        ),
        activity_pb.ActivityField(
            key="topic", label="Topic", field_type=activity_pb.FIELD_TYPE_STRING
        ),
    ),
)
MEAL = DemoActivity(
    "meal",
    NUTRITION,
    "Meal",
    "Record a meal and its estimated energy.",
    (
        activity_pb.ActivityField(
            key="calories_kcal",
            label="Calories",
            field_type=activity_pb.FIELD_TYPE_FLOAT,
            required=True,
            unit="kcal",
            minimum="0",
            maximum="10000",
        ),
        activity_pb.ActivityField(
            key="meal_type", label="Meal type", field_type=activity_pb.FIELD_TYPE_STRING
        ),
    ),
)
WATER = DemoActivity(
    "water",
    NUTRITION,
    "Water intake",
    "Record a serving of water or another drink.",
    (
        activity_pb.ActivityField(
            key="volume_ml",
            label="Volume",
            field_type=activity_pb.FIELD_TYPE_INTEGER,
            required=True,
            unit="ml",
            minimum="1",
            maximum="5000",
        ),
    ),
)
WORKOUT = DemoActivity(
    "workout",
    SPORTS,
    "Workout",
    "Record a training session.",
    (
        activity_pb.ActivityField(
            key="duration_minutes",
            label="Duration",
            field_type=activity_pb.FIELD_TYPE_INTEGER,
            required=True,
            unit="min",
            minimum="1",
            maximum="1440",
        ),
        activity_pb.ActivityField(
            key="activity", label="Activity", field_type=activity_pb.FIELD_TYPE_STRING
        ),
        activity_pb.ActivityField(
            key="distance_km",
            label="Distance",
            field_type=activity_pb.FIELD_TYPE_FLOAT,
            unit="km",
            minimum="0",
        ),
    ),
)

CATEGORIES = (LEARNING, NUTRITION, SPORTS)
ACTIVITIES = (STUDY_SESSION, MEAL, WATER, WORKOUT)
HABITS = (
    DemoHabit(
        LEARNING,
        STUDY_SESSION,
        "Study regularly",
        "Complete at least five study sessions each week.",
        habit_pb.HABIT_AGGREGATION_COUNT,
        habit_pb.HABIT_PERIOD_WEEKLY,
        "5",
    ),
    DemoHabit(
        LEARNING,
        STUDY_SESSION,
        "Study for five hours",
        "Accumulate at least five hours of study each week.",
        habit_pb.HABIT_AGGREGATION_SUM,
        habit_pb.HABIT_PERIOD_WEEKLY,
        "300",
        unit="min",
        field_key="duration_minutes",
    ),
    DemoHabit(
        NUTRITION,
        MEAL,
        "Eat three meals",
        "Log at least three meals each day.",
        habit_pb.HABIT_AGGREGATION_COUNT,
        habit_pb.HABIT_PERIOD_DAILY,
        "3",
    ),
    DemoHabit(
        NUTRITION,
        WATER,
        "Drink two liters",
        "Drink at least two liters each day.",
        habit_pb.HABIT_AGGREGATION_SUM,
        habit_pb.HABIT_PERIOD_DAILY,
        "2000",
        unit="ml",
        field_key="volume_ml",
    ),
    DemoHabit(
        SPORTS,
        WORKOUT,
        "Train three times",
        "Complete at least three workouts each week.",
        habit_pb.HABIT_AGGREGATION_COUNT,
        habit_pb.HABIT_PERIOD_WEEKLY,
        "3",
    ),
    DemoHabit(
        SPORTS,
        WORKOUT,
        "Exercise for 150 minutes",
        "Accumulate at least 150 workout minutes each week.",
        habit_pb.HABIT_AGGREGATION_SUM,
        habit_pb.HABIT_PERIOD_WEEKLY,
        "150",
        unit="min",
        field_key="duration_minutes",
    ),
)


class DemoCatalogue:
    def __init__(self, address: str, token: str) -> None:
        self.channel = grpc.insecure_channel(address)
        self.metadata = (("authorization", f"Bearer {token}"),)
        self.categories = category_pb2_grpc.CategoryServiceStub(self.channel)
        self.activities = activity_pb2_grpc.ActivityServiceStub(self.channel)
        self.activity_admin = activity_pb2_grpc.ActivityTemplateAdminServiceStub(
            self.channel
        )
        self.habits = habit_pb2_grpc.HabitServiceStub(self.channel)
        self.habit_admin = habit_pb2_grpc.HabitTemplateAdminServiceStub(self.channel)

    def close(self) -> None:
        self.channel.close()

    def create(self) -> None:
        for category in CATEGORIES:
            self._ensure_category(category)
        activity_names = {
            activity.key: self._ensure_activity(activity) for activity in ACTIVITIES
        }
        for habit in HABITS:
            self._ensure_habit(habit, activity_names[habit.activity.key])

    def _ensure_category(self, category: DemoCategory) -> None:
        request = category_pb.CreateCategoryRequest(
            category=category_pb.Category(
                display_name=category.display_name,
                description=category.description,
            ),
            category_id=str(category.id),
        )
        try:
            result = self.categories.CreateCategory(
                request, metadata=self.metadata, timeout=20
            )
            print(f"Created category: {result.name}")
        except grpc.RpcError as error:
            if error.code() != grpc.StatusCode.ALREADY_EXISTS:
                raise
            result = self.categories.GetCategory(
                category_pb.GetCategoryRequest(name=f"categories/{category.id}"),
                metadata=self.metadata,
                timeout=20,
            )
            if result.display_name != category.display_name:
                raise RuntimeError(
                    f"Reserved demo category ID {category.id} is already in use."
                ) from error
            print(f"Reusing category: {result.name}")

    def _ensure_activity(self, activity: DemoActivity) -> str:
        for template in _list_activity_templates(
            self.activities,
            self.metadata,
            activity.category.id,
        ):
            if template.display_name == activity.display_name:
                print(f"Reusing activity template: {template.name}")
                return template.name

        request = activity_pb.CreateActivityTemplateRequest()
        entry = request.activity_template
        entry.category_id = str(activity.category.id)
        entry.display_name = activity.display_name
        entry.description = activity.description
        entry.fields.extend(activity.fields)
        draft = self.activity_admin.CreateActivityTemplate(
            request, metadata=self.metadata, timeout=20
        )
        version_name = f"{draft.name}/versions/{draft.version}"
        self.activity_admin.PublishActivityTemplateVersion(
            activity_pb.PublishActivityTemplateVersionRequest(name=version_name),
            metadata=self.metadata,
            timeout=20,
        )
        print(f"Created activity template: {draft.name}")
        return draft.name

    def _ensure_habit(self, habit: DemoHabit, activity_name: str) -> None:
        for template in _list_habit_templates(
            self.habits,
            self.metadata,
            habit.category.id,
        ):
            if template.details.display_name == habit.display_name:
                print(f"Reusing habit template: {template.name}")
                return

        request = habit_pb.CreateHabitTemplateRequest()
        details = request.habit_template.details
        details.category_id = str(habit.category.id)
        details.display_name = habit.display_name
        details.description = habit.description
        details.activity_template = activity_name
        details.rule.aggregation = habit.aggregation
        details.rule.period = habit.period
        if habit.field_key is not None:
            details.rule.field_key = habit.field_key
        details.rule.lower.key = "target"
        details.rule.lower.display_name = "Target"
        details.rule.lower.default_value = habit.target
        if habit.unit is not None:
            details.rule.lower.unit = habit.unit
        draft = self.habit_admin.CreateHabitTemplate(
            request, metadata=self.metadata, timeout=20
        )
        self.habit_admin.PublishHabitTemplateVersion(
            habit_pb.PublishHabitTemplateVersionRequest(
                name=f"{draft.name}/versions/{draft.version}"
            ),
            metadata=self.metadata,
            timeout=20,
        )
        print(f"Created habit template: {draft.name}")


def _list_activity_templates(
    stub: activity_pb2_grpc.ActivityServiceStub,
    metadata: tuple[tuple[str, str], ...],
    category_id: UUID,
) -> list[activity_pb.ActivityTemplate]:
    templates: list[activity_pb.ActivityTemplate] = []
    token = ""
    while True:
        response = stub.ListActivityTemplates(
            activity_pb.ListActivityTemplatesRequest(
                page_size=100,
                page_token=token,
                filter=f'category_id = "{category_id}"',
            ),
            metadata=metadata,
            timeout=20,
        )
        templates.extend(response.activity_templates)
        token = response.next_page_token
        if not token:
            return templates


def _list_habit_templates(
    stub: habit_pb2_grpc.HabitServiceStub,
    metadata: tuple[tuple[str, str], ...],
    category_id: UUID,
) -> list[habit_pb.HabitTemplate]:
    templates: list[habit_pb.HabitTemplate] = []
    token = ""
    while True:
        response = stub.ListHabitTemplates(
            habit_pb.ListHabitTemplatesRequest(
                page_size=100,
                page_token=token,
                filter=f'category_id = "{category_id}"',
            ),
            metadata=metadata,
            timeout=20,
        )
        templates.extend(response.habit_templates)
        token = response.next_page_token
        if not token:
            return templates


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", default="127.0.0.1:8000")
    args = parser.parse_args()
    token = os.getenv("KUTIMO_ACCESS_TOKEN") or getpass.getpass(
        "Kutimo administrator access token: "
    )
    if not token:
        parser.error("an administrator access token is required")

    catalogue = DemoCatalogue(args.address, token)
    try:
        catalogue.create()
    except grpc.RpcError as error:
        print(
            f"Kutimo rejected the catalogue request: {error.code().name}: {error.details()}"
        )
        return 1
    except RuntimeError as error:
        print(error)
        return 1
    finally:
        catalogue.close()
    print("Demo catalogue is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
