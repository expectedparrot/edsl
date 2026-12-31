"""A calendar value derived from the attempt's original start instant."""

from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")


class StartDate(BaseModel):
    """Expose one stable, server-supplied value in a dedicated scenario column."""

    model_config = ConfigDict(extra="forbid")
    field: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    time_zone: str = "UTC"
    format: Literal["iso", "weekday", "weekday_month_day"] = "iso"

    @field_validator("time_zone")
    @classmethod
    def validate_time_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("Choose a valid IANA time zone, such as America/New_York") from error
        return value

    def value_at(self, instant: datetime) -> str:
        if instant.utcoffset() is None:
            raise ValueError("The survey start instant must include a time zone")
        day = instant.astimezone(ZoneInfo(self.time_zone)).date()
        if self.format == "iso":
            return day.isoformat()
        weekday = WEEKDAYS[day.weekday()]
        if self.format == "weekday":
            return weekday
        # Do not depend on the server's LC_TIME locale.
        return f"{weekday}, {MONTHS[day.month - 1]} {day.day}"
