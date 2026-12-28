"""Determine membership in an authored area without storing location coordinates."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


# ISO 3166-1 alpha-2. Use the same domain at import and on the respondent server.
COUNTRY_CODES = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ
BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM
DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS
GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN
KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ
MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM
PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV
SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI
VN VU WF WS YE YT ZA ZM ZW
""".split())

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
