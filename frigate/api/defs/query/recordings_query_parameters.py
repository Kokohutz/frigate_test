from typing import Annotated

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema


class MediaRecordingsSummaryQueryParams(BaseModel):
    timezone: str = "UTC"
    cameras: str | None = "all"


class MediaRecordingsAvailabilityQueryParams(BaseModel):
    cameras: str = "all"
    # the finite check goes on the float alone: on the union it also runs on
    # None and fails when the parameter is left out
    before: Annotated[float, Field(allow_inf_nan=False)] | SkipJsonSchema[None] = None
    after: Annotated[float, Field(allow_inf_nan=False)] | SkipJsonSchema[None] = None
    scale: int = Field(default=30, ge=1)


class RecordingsDeleteQueryParams(BaseModel):
    keep: str | None = None
    cameras: str | None = "all"
