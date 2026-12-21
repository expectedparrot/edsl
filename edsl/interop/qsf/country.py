"""Country comparisons and externally supplied location text."""

from collections import Counter
import re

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


def _country_gate(node, child_type):
    """One country-code test controlling one action, with no other conditions."""
    if (node.type != "branch" or len(node.children) != 1
            or node.children[0].type != child_type
            or node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}):
        return None
    logic = node.branch_logic
    if not isinstance(logic, dict) or logic.get("Type") != "BooleanExpression" or len(logic) != 2:
        return None
    group = logic.get("0")
    if not isinstance(group, dict) or group.get("Type") != "If" or len(group) != 2:
        return None
    test = group.get("0")
    if (not isinstance(test, dict) or test.get("Type") != "Expression"
            or test.get("LogicType") != "GeoIP" or test.get("LeftOperand") != "loc://CountryCode"
            or test.get("Operator") not in ("EqualTo", "NotEqualTo")
            or test.keys() - {"Type", "LogicType", "LeftOperand", "Operator", "RightOperand", "Description"}):
        return None
    return test


def empty_country_screen(parent, branch, source, end_settings):
    """Describe a missing inner decision only after the outer screen is reached."""
    test = _country_gate(parent, "branch")
    if (not test or parent.children[0] is not branch or len(branch.children) != 1
            or branch.children[0].type != "end_survey"):
        return
    code = country_operand(test)
    if not code:
        return
    end = branch.children[0]
    settings = end_settings(source, end)
    if not settings:
        return
    _, flag, _, _, _, message = settings
    if flag != "Screened" or not message or end.raw["Options"].get("IgnoreResponse"):
        return
    other = "CA" if code != "CA" else "US"
    equal = test["Operator"] == "EqualTo"
    return {
        "parent_flow_id": parent.id, "operator": test["Operator"], "country_code": code,
        "exit_flow_id": end.id, "response_flag": "Screened",
        "when_parent_reached": [
            {"country_code": value, "exit_if_true": end.id if fires else None, "exit_if_false": None}
            for value, fires in ((code, equal), (other, not equal), ("", False))
        ],
    }


def _impossible_country_exit(node):
    """Match a single positive equality guarding only a survey exit."""
    test = _country_gate(node, "end_survey")
    if not test or test["Operator"] != "EqualTo":
        return None
    # Preserve the literal comparison only for static uppercase tokens.
    # Leave unrecognized two-letter codes and piped operands for review.
    value = test.get("RightOperand")
    if isinstance(value, str) and re.fullmatch("[A-Z]{3,32}", value):
        return value


def country_exit_inputs(source, reachable, supplied):
    """Bind each author correction to the original survey, branch, exit and literal."""
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, dict) or not all(isinstance(k, str) for k in supplied):
        raise ValueError("country_code_replacements must map flow IDs to confirmed country exits")

    def walk(node):
        yield node
        for child in node.children:
            yield from walk(child)

    manifest = {}
    counts = None
    for node in reachable.children:
        literal = _impossible_country_exit(node)
        if not literal or not isinstance(source.id, str) or not source.id.strip():
            continue
        if counts is None:
            counts = Counter(step.id for step in walk(source.flow) if isinstance(step.id, str))
        end = node.children[0].id
        if all(isinstance(k, str) and k.strip() and counts[k] == 1 for k in (node.id, end)):
            manifest[node.id] = dict(survey_id=source.id, end_flow_id=end,
                                     literal=literal, replacement_code=None)
    for key, entry in supplied.items():
        if (key not in manifest or not isinstance(entry, dict)
                or not isinstance(entry.get("replacement_code"), str)
                or entry["replacement_code"] not in COUNTRY_CODES
                or dict(entry, replacement_code=None) != manifest[key]):
            raise ValueError(f"{key} needs the original country exit IDs, literal and an ISO replacement_code")
        manifest[key]["replacement_code"] = entry["replacement_code"]
    return manifest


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


def country_name_fragment(test):
    """Only a provider name can establish a substring match."""
    from ...coop.location_map import CountryNameCheck

    if (test.get("LogicType") != "GeoIP" or test.get("Type") != "Expression"
            or test.get("LeftOperand") != "loc://CountryName"
            or test.get("Operator") not in ("Contains", "DoesNotContain")
            or test.get("RightOperand") == "REPLACELATER"
            or test.keys() - {"Type", "LogicType", "LeftOperand", "RightOperand", "Operator",
                              "Description", "Conjunction", "Conjuction"}):
        return None
    try:
        return CountryNameCheck(field="match", contains=test.get("RightOperand")).contains
    except ValueError:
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


def country_aliases(node, routing, spellings):
    """Direct root assignments that preserve the provider's operand exactly."""
    from .treatment import supported_field_metadata

    if (
        node.type != "embedded_data" or node.children
        or node.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description"}
        or not isinstance(node.raw.get("EmbeddedData"), list)
    ):
        return
    for entry in node.raw["EmbeddedData"]:
        if not isinstance(entry, dict):
            continue
        key = entry.get("Field")
        value = entry.get("Value")
        if (
            isinstance(key, str) and key in routing and key.strip() == key and key
            and not key.startswith(("_", "Q_")) and spellings[key.casefold()] == 1
            and entry.get("Type") == "Custom"
            and value in ("${loc://CountryName}", "${loc://CountryCode}")
            and entry.get("VariableType") in (None, "String", "Nominal")
            and not entry.get("DataVisibility")
            and entry.get("AnalyzeText") in (None, False)
            and supported_field_metadata(entry)
        ):
            yield key, value[2:-1]


def country_alias_test(test, aliases):
    """Reuse GeoIP comparisons only for aliases already assigned on this route."""
    key = test.get("LeftOperand")
    if not isinstance(key, str) or key not in aliases:
        return None
    if test.get("_HiddenExpression", False) is not False:
        return None
    result = dict(test, LogicType="GeoIP", LeftOperand=aliases[key])
    result.pop("_HiddenExpression", None)
    return result


# These are values supplied by the study, never inferred from the machine
# running the importer. Country comparisons retain their separate ISO contract.
LOCATION_TEXT = re.compile(
    r"""<!--.*?-->|<(?:[^>"']|"[^"]*"|'[^']*')*>|\$\{loc://(Region|City|PostalCode|AreaCode)\}""",
    re.S,
)


def location_aliases(node, inputs, spellings, routing):
    """Identify explicit copies of deployment inputs with no competing writers."""
    from .treatment import supported_field_metadata

    if (
        node.type != "embedded_data" or node.children
        or node.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description"}
        or not isinstance(node.raw.get("EmbeddedData"), list)
    ):
        return
    for entry in node.raw["EmbeddedData"]:
        if not isinstance(entry, dict):
            continue
        key = entry.get("Field")
        value = entry.get("Value")
        if (
            isinstance(key, str) and key in inputs and spellings[key.casefold()] == 1
            and isinstance(value, str)
            and entry.get("Type") == "Custom"
            and entry.get("VariableType") in (None, "String", "Nominal")
            and not entry.get("DataVisibility") and entry.get("AnalyzeText") in (None, False)
            and supported_field_metadata(entry)
        ):
            match = LOCATION_TEXT.fullmatch(value)
            if match and match[1]:
                yield key, match[1]
            elif key in routing and value == "${loc://IPAddress}":
                yield key, "IPAddress"


def location_map_codes(test):
    """Read a flat US selection. Reject unknown nodes instead of dropping areas."""
    import json
    from ...coop.location_map import US_REGIONS, metro_code

    if (
        test.get("Type") != "Expression" or test.get("LogicType") != "GeoIP"
        or test.get("LeftOperand") != "LocationMap" or test.get("Operator") not in ("Is", "IsNot")
        or test.keys() - {"Type", "LogicType", "LeftOperand", "Operator", "Description",
                         "Location", "Conjunction", "Conjuction"}
        or not isinstance(test.get("Location"), str)
    ):
        return None

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate location keys")
        return dict(pairs)

    try:
        tree = json.loads(test["Location"], object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    for key in ("NorthAmerica", "US"):
        if not isinstance(tree, dict) or tree.keys() != {key}:
            return None
        tree = tree[key]
    if not isinstance(tree, dict) or not tree:
        return None
    regions, metros = [], []
    for key, children in tree.items():
        if children != {}:
            return None
        kind, _, code = key.partition("|")
        if kind == "RG" and code in US_REGIONS:
            regions.append(code)
        elif kind == "MET" and metro_code(code):
            metros.append(code)
        else:
            return None
    return dict(country="US", regions=sorted(regions), metro_codes=sorted(metros))
