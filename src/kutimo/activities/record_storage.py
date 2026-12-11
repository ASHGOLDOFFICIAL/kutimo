from sqlalchemy import Column, DateTime, Integer, MetaData, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB

records = Table(
    "activity_records",
    MetaData(),
    Column("id", Uuid, primary_key=True),
    Column("owner_id", Text, nullable=False),
    Column("template_id", Uuid, nullable=False),
    Column("template_version", Integer, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("values", JSONB, nullable=False),
    Column("deleted_at", DateTime(timezone=True)),
)
