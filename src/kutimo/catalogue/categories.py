from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Column, MetaData, Table, Text, Uuid, insert, select, update
from sqlalchemy.engine import RowMapping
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

    async def get(
        self, category_id: UUID, *, for_update: bool = False
    ) -> Category | None:
        query = select(categories).where(categories.c.id == category_id)
        if for_update:
            query = query.with_for_update()
        result = await self._connection.execute(query)
        row = result.mappings().one_or_none()
        return self._from_row(row) if row is not None else None

    async def list(self, *, limit: int, after: UUID | None = None) -> list[Category]:
        if limit < 1:
            raise ValueError("Category page size must be positive")
        query = select(categories)
        if after is not None:
            query = query.where(categories.c.id > after)
        result = await self._connection.execute(
            query.order_by(categories.c.id).limit(limit)
        )
        return [self._from_row(row) for row in result.mappings()]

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

    @staticmethod
    def _from_row(row: RowMapping) -> Category:
        return Category(row["id"], row["display_name"], row["description"])
