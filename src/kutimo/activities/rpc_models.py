import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from kutimo.activities.fields import ActivityField, ActivityFields, FieldType
from kutimo.activities.records import ActivityRecord, ActivityValue
from kutimo.activities.templates import (
    ActivityTemplateDetails,
    ActivityTemplateVersion,
    TemplateStatus,
)
from kutimo.rpc.v1 import activity_pb2 as pb

_field_types = {
    FieldType.FLOAT: pb.FIELD_TYPE_FLOAT,
    FieldType.INTEGER: pb.FIELD_TYPE_INTEGER,
    FieldType.STRING: pb.FIELD_TYPE_STRING,
    FieldType.BOOLEAN: pb.FIELD_TYPE_BOOLEAN,
}
_template_states = {
    TemplateStatus.DRAFT: pb.TEMPLATE_STATE_DRAFT,
    TemplateStatus.PUBLISHED: pb.TEMPLATE_STATE_PUBLISHED,
    TemplateStatus.ARCHIVED: pb.TEMPLATE_STATE_ARCHIVED,
}
_domain_field_types = {wire: domain for domain, wire in _field_types.items()}


def resource_id(name: str, collection: str) -> UUID:
    prefix, _, identifier = name.partition("/")
    if prefix != collection:
        raise ValueError(f"Use a resource name in the form {collection}/<UUID>.")
    return UUID(identifier)


def template_version_id(name: str) -> tuple[UUID, int]:
    template, separator, raw_version = name.partition("/versions/")
    if not separator or not re.fullmatch(r"[1-9][0-9]{0,9}", raw_version):
        raise ValueError("Use an activity template version resource name.")
    version = int(raw_version)
    if version >= 2**31:
        raise ValueError("The template version exceeds the supported range.")
    return resource_id(template, "activityTemplates"), version


def occurred_at(record: pb.ActivityRecord) -> datetime:
    if not record.HasField("occurred_at"):
        raise ValueError("Supply the activity occurrence timestamp.")
    if record.occurred_at.nanos % 1000:
        raise ValueError("Occurrence timestamps support microsecond precision.")
    return record.occurred_at.ToDatetime(tzinfo=UTC)


def read_values(fields: Mapping[str, pb.ActivityValue]) -> dict[str, ActivityValue]:
    values: dict[str, ActivityValue] = {}
    for key, value in fields.items():
        match value.WhichOneof("value"):
            case "float_value":
                values[key] = value.float_value
            case "integer_value":
                values[key] = value.integer_value
            case "string_value":
                values[key] = value.string_value
            case "boolean_value":
                values[key] = value.boolean_value
            case "large_integer_value":
                if (
                    re.fullmatch(r"-?(0|[1-9][0-9]*)", value.large_integer_value)
                    is None
                ):
                    raise ValueError(f"Field {key} must contain a decimal integer.")
                values[key] = int(value.large_integer_value)
            case None:
                raise ValueError(f"Field {key} must contain a value.")
    return values


def _write_value(message: pb.ActivityValue, value: ActivityValue) -> None:
    if isinstance(value, bool):
        message.boolean_value = value
    elif isinstance(value, int):
        if -(2**63) <= value < 2**63:
            message.integer_value = value
        else:
            message.large_integer_value = str(value)
    elif isinstance(value, float):
        message.float_value = value
    else:
        message.string_value = value


def record_message(
    record: ActivityRecord, *, into: pb.ActivityRecord | None = None
) -> pb.ActivityRecord:
    entry = record.entry
    message = into if into is not None else pb.ActivityRecord()
    message.name = f"activityRecords/{record.id}"
    message.activity_template = f"activityTemplates/{entry.template_id}"
    message.template_version = entry.template_version
    message.occurred_at.FromDatetime(entry.occurred_at)
    message.values.SetInParent()
    for key, value in entry.values.items():
        _write_value(message.values.fields[key], value)
    if record.deleted_at is not None:
        message.delete_time.FromDatetime(record.deleted_at)
    return message


def template_message(
    template: ActivityTemplateVersion, *, into: pb.ActivityTemplate | None = None
) -> pb.ActivityTemplate:
    message = into if into is not None else pb.ActivityTemplate()
    message.name = f"activityTemplates/{template.template_id}"
    message.version = template.version
    _write_template_details(message, template)
    return message


def template_version_message(
    template: ActivityTemplateVersion,
) -> pb.ActivityTemplateVersion:
    message = pb.ActivityTemplateVersion(
        name=f"activityTemplates/{template.template_id}/versions/{template.version}"
    )
    _write_template_details(message, template)
    return message


def _write_template_details(
    message: pb.ActivityTemplate | pb.ActivityTemplateVersion,
    template: ActivityTemplateVersion,
) -> None:
    details = template.details
    message.state = _template_states[template.status]
    message.category_id = str(details.category_id)
    message.display_name = details.display_name
    message.description = details.description
    for field in details.fields.fields:
        target = message.fields.add(
            key=field.key,
            label=field.label,
            field_type=_field_types[field.field_type],
            required=field.required,
        )
        if field.unit is not None:
            target.unit = field.unit
        if field.minimum is not None:
            target.minimum = str(field.minimum)
        if field.maximum is not None:
            target.maximum = str(field.maximum)


def read_template_details(
    message: pb.ActivityTemplate | pb.ActivityTemplateVersion,
) -> ActivityTemplateDetails:
    return ActivityTemplateDetails(
        UUID(message.category_id),
        template_display_name(message.display_name),
        message.description,
        read_template_fields(message.fields),
    )


def template_display_name(display_name: str) -> str:
    if not display_name.strip():
        raise ValueError("An activity template display name is required.")
    return display_name


def read_template_fields(fields: Iterable[pb.ActivityField]) -> ActivityFields:
    return ActivityFields(tuple(_read_template_field(field) for field in fields))


def _read_template_field(field: pb.ActivityField) -> ActivityField:
    field_type = _domain_field_types.get(field.field_type)
    if field_type is None:
        raise ValueError(f"Field {field.key} requires a supported field type.")
    try:
        minimum = Decimal(field.minimum) if field.HasField("minimum") else None
        maximum = Decimal(field.maximum) if field.HasField("maximum") else None
    except InvalidOperation:
        raise ValueError(f"Field {field.key} requires valid decimal bounds.") from None
    return ActivityField(
        key=field.key,
        label=field.label,
        field_type=field_type,
        required=field.required,
        unit=field.unit if field.HasField("unit") else None,
        minimum=minimum,
        maximum=maximum,
    )
