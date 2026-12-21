"""Determine membership in an authored area without storing location coordinates."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


US_REGIONS = frozenset("""
AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO
MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY
DC AS GU MP PR UM VI
""".split())


def metro_code(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[1-9][0-9]{2}", value))


class CountryNameCheck(BaseModel):
    """A literal substring of the provider label, evaluated before the first page."""

    model_config = ConfigDict(extra="forbid")
    field: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    contains: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_literal(self):
        value = self.contains
        if (value != value.strip() or not any(c.isalpha() for c in value)
                or not all(c.isalpha() or c in " .,-'’()&" for c in value)):
            raise ValueError("Country name checks require a literal name fragment")
        return self

    def matches(self, label: str | None) -> bool | None:
        """Unknown data cannot establish a positive or negative condition."""
        if (not isinstance(label, str) or not 3 <= len(label) <= 128
                or label != label.strip() or not label.isprintable()
                or label.casefold() in {"unknown", "n/a", "none", "null", "unavailable"}
                or not any(c.isalpha() for c in label)):
            return None
        return self.contains in label


class LocationMap(BaseModel):
    """A union of US state/region codes and metro areas, represented by one Boolean."""

    model_config = ConfigDict(extra="forbid")
    field: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    country: Literal["US"]
    regions: list[str] = Field(default_factory=list)
    metro_codes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_codes(self):
        if not self.regions and not self.metro_codes:
            raise ValueError("Select at least one region or metro code")
        if not set(self.regions) <= US_REGIONS or not all(map(metro_code, self.metro_codes)):
            raise ValueError("Invalid region or metro code")
        if any(len(set(codes)) != len(codes) for codes in (self.regions, self.metro_codes)):
            raise ValueError("Duplicate location codes")
        return self

    def matches(self, country, region=None, metro=None) -> bool | None:
        """None means the available observations cannot establish either route."""
        from edsl.interop.qsf.country import COUNTRY_CODES

        if not isinstance(country, str) or country not in COUNTRY_CODES:
            return None
        if country != self.country:
            return False
        if region in self.regions or metro in self.metro_codes:
            return True
        if self.regions and (not isinstance(region, str) or region not in US_REGIONS):
            return None
        if self.metro_codes and not metro_code(metro):
            return None
        return False
