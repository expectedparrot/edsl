"""Translate country comparisons without interpolating user input into rules."""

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

# Only accept exact, verified Qualtrics display labels.
_COUNTRY_NAMES = {"United States": "US", "France": "FR"}


def country_operand(test):
    """Return a country code, empty for an explicit blank, or None for review."""
    if test.keys() - {
        "Type", "LogicType", "LeftOperand", "RightOperand", "Operator",
        "Description", "Conjunction", "Conjuction",
    } or test.get("Operator") not in ("EqualTo", "NotEqualTo"):
        return None
    value = test.get("RightOperand")
    if not isinstance(value, str):
        return None
    if test.get("LeftOperand") == "loc://CountryName":
        return _COUNTRY_NAMES.get(value) if value else ""
    if test.get("LeftOperand") == "loc://CountryCode" and (not value or value in COUNTRY_CODES):
        return value
    return None


def country_condition(name, operator, code):
    # Render only a Boolean into the rule. Missing data is never evidence
    # that the respondent is outside a particular country.
    field = "scenario." + name
    known = (
        f"scenario is defined and {field} is defined and {field} is string "
        f"and {field}|length == 2 and {field}|trim == {field} and {field}|upper in \"{' '.join(sorted(COUNTRY_CODES))}\""
    )
    if code:
        op = "==" if operator == "EqualTo" else "!="
        match = f'{known} and {field}|upper {op} "{code}"'
    else:
        match = f"not ({known})" if operator == "EqualTo" else known
    return f"'{{{{ {match} }}}}' == 'True'"
