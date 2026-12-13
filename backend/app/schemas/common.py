from __future__ import annotations

from datetime import datetime
from typing import Annotated, Generic, Self, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, model_validator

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


class InputModel(APIModel):
    """Base for request bodies a user writes: incidents and notes.

    Every string field is stripped of leading and trailing whitespace before
    its length constraints run, so a whitespace-only title or note fails with
    a 422 instead of being stored. Internal whitespace and newlines are kept.
    An optional field left empty after stripping becomes ``None``, the same as
    the UI sends for a blank optional input.
    """

    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)

    @model_validator(mode="after")
    def _blank_optional_strings_are_null(self) -> Self:
        for name, field in type(self).model_fields.items():
            if field.is_required() or field.default is not None:
                continue
            if getattr(self, name) == "":
                setattr(self, name, None)
        return self


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int
