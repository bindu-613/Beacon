from __future__ import annotations

from datetime import datetime
from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict

from app.core.timeutils import to_utc


def _normalize_datetime(value: object) -> object:
    if isinstance(value, datetime):
        return to_utc(value)
    return value


#: Datetimes are always normalised to UTC, including values read back from SQLite
#: (which returns naive datetimes).
UTCDateTime = Annotated[datetime, BeforeValidator(_normalize_datetime)]


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int
