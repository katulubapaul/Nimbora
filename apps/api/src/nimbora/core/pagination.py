"""Keyset pagination on UUIDv7 primary keys."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


LimitParam = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
CursorParam = Annotated[uuid.UUID | None, Query(description="Opaque cursor from next_cursor")]


async def paginate[M](
    db: AsyncSession,
    stmt: Select[M],
    id_column: InstrumentedAttribute[Any],
    *,
    limit: int,
    cursor: uuid.UUID | None,
    newest_first: bool = False,
) -> tuple[Sequence[M], str | None]:
    if cursor is not None:
        stmt = stmt.where(id_column < cursor if newest_first else id_column > cursor)
    stmt = stmt.order_by(id_column.desc() if newest_first else id_column.asc()).limit(limit + 1)
    rows = (await db.execute(stmt)).scalars().all()
    if len(rows) > limit:
        rows = rows[:limit]
        last_id = getattr(rows[-1], id_column.key)
        return rows, str(last_id)
    return rows, None
