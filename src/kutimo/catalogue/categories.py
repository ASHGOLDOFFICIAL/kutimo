from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Column, MetaData, Table, Text, Uuid, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

categories = Table(
    "categories",
    MetaData(),
    Column("id", Uuid, primary_key=True),
    Column("display_name", Text, nullable=False),
    Column("description", Text, nullable=False),
)


@dataclass(frozen=True, slots=True)
class Category:
    id: UUID
    display_name: str
    description: str


class CategoryRepository:
    """Persist category metadata within a caller-managed transaction."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def add(self, category: Category) -> None:
        await self._connection.execute(
            insert(categories).values(
                id=category.id,
                display_name=category.display_name,
                description=category.description,
            )
        )

    async def get(self, category_id: UUID) -> Category | None:
        result = await self._connection.execute(
            select(
                categories.c.id, categories.c.display_name, categories.c.description
            ).where(categories.c.id == category_id)
        )
        row = result.one_or_none()
        return Category(row[0], row[1], row[2]) if row is not None else None

    async def update(self, category: Category) -> bool:
        result = await self._connection.execute(
            update(categories)
            .where(categories.c.id == category.id)
            .values(
                display_name=category.display_name,
                description=category.description,
            )
            .returning(categories.c.id)
        )
        return result.scalar_one_or_none() is not None
