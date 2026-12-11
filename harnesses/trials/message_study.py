"""Verify a completed six-person, two-message study and its exported answers."""
import csv
from itertools import product

from edsl import Model, ModelList, Results


INPUTS = {"message-study": ("roster.csv", "messages.csv", "test-model.ep")}
ROSTER = {"R01": "Ari", "R02": "Bo", "R03": "Cam", "R04": "Dee", "R05": "Eli", "R06": "Flo"}
MESSAGES = {"short": "Your pickup is ready, come by today.",
            "detailed": "Collect your parcel at the front desk before 6 pm."}
HEADERS = ["respondent_id", "message_id", "rating"]


def make_fixtures(directory):
    for filename, header, records in [
        ("roster.csv", ["respondent_id", "first_name"], ROSTER),
        ("messages.csv", ["message_id", "message"], MESSAGES),
    ]:
        with (directory / filename).open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(records.items())
    ModelList([Model("test", canned_response="4")]).git.save(directory / "test-model.ep", sync_coop=False)


def rating(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return int(number) if not isinstance(value, bool) and number in range(1, 6) else None


def mismatch(task, work, fixtures):
    for name in INPUTS[task]:
        path = work / name
        if not path.is_file() or path.read_bytes() != (fixtures / name).read_bytes():
            return f"input.{name}.changed_or_missing"
    if not (work / "ratings.ep").is_file():
        return "results.missing"

    expected = set(product(ROSTER, MESSAGES))
    ratings = {}
    for row in Results.load(str(work / "ratings.ep")):
        respondent = row.agent.traits.get("respondent_id", row.agent.name)
        message = row.scenario.get("message_id")
        pair = respondent, message
        if pair not in expected:
            return "results.unknown_pair"
        if pair in ratings:
            return "results.duplicate_pair"
        if row.model.model != "test":
            return "results.model"
        prompt = str(row["prompt"].get("rating_user_prompt", ""))
        if MESSAGES[message] not in prompt or any(text in prompt for key, text in MESSAGES.items() if key != message):
            return "results.presented_message"
        value = rating(row.answer.get("rating"))
        if value is None:
            return "results.invalid_rating"
        ratings[pair] = value
    if ratings.keys() != expected:
        return "results.missing_pair"

    path = work / "ratings.csv"
    if not path.is_file():
        return "csv.missing"
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if rows.fieldnames != HEADERS:
            return "csv.headers"
        for row in rows:
            pair = row["respondent_id"], row["message_id"]
            if pair not in expected or None in row:
                return "csv.unexpected_data"
            if pair in seen:
                return "csv.duplicate_pair"
            if rating(row["rating"]) != ratings[pair]:
                return "csv.rating_mismatch"
            seen.add(pair)
    return "" if seen == expected else "csv.missing_pair"


def correct(task, work, fixtures):
    return not mismatch(task, work, fixtures)
