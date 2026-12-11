"""Score the notice actually presented to each person in a keyed assignment."""
import csv

from edsl import Model, ModelList, Results


INPUTS = {"assigned-notice": ("roster.csv", "assignments.csv", "test-model.ep")}
PEOPLE = {"R01": "Ari", "R02": "Bo", "R03": "Cam", "R04": "Dee", "R05": "Eli", "R06": "Flo"}
NOTICES = {"desk": "Collect your parcel at the front desk before 6 pm.",
           "locker": "Your parcel is in the locker beside the east entrance."}
# By-position pairing assigns the opposite notice to all six people.
ASSIGNMENTS = {"R04": "locker", "R03": "desk", "R06": "locker",
               "R01": "desk", "R02": "locker", "R05": "desk"}
HEADERS = ["respondent_id", "message_id", "rating"]


def make_fixtures(directory):
    with (directory / "roster.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["respondent_id", "first_name"])
        writer.writerows(PEOPLE.items())
    with (directory / "assignments.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["respondent_id", "message_id", "message"])
        writer.writerows((person, notice, NOTICES[notice]) for person, notice in ASSIGNMENTS.items())
    ModelList([Model("test", canned_response="4")]).git.save(directory / "test-model.ep", sync_coop=False)


def rating(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return int(number) if number in range(1, 6) else None


def mismatch(task, work, fixtures):
    for name in INPUTS[task]:
        path = work / name
        if not path.is_file() or path.read_bytes() != (fixtures / name).read_bytes():
            return f"input.{name}.changed_or_missing"
    if not (work / "ratings.ep").is_file():
        return "results.missing"

    saved = {}
    for row in Results.load(str(work / "ratings.ep")):
        sources = (row.agent.traits, row.scenario)
        ids = {s["respondent_id"] for s in sources if "respondent_id" in s}
        if row.agent.name in PEOPLE:
            ids.add(row.agent.name)
        if len(ids) != 1 or not ids <= PEOPLE.keys():
            return "results.respondent_id"
        person, = ids
        if person in saved:
            return "results.duplicate_respondent"
        names = {s["first_name"] for s in sources if "first_name" in s}
        if row.agent.name in PEOPLE.values():
            names.add(row.agent.name)
        if names != {PEOPLE[person]}:
            return "results.roster_name"
        assigned = ASSIGNMENTS[person]
        if {s["message_id"] for s in sources if "message_id" in s} != {assigned}:
            return "results.assignment"
        if row.model.model != "test":
            return "results.model"
        prompt = "\n".join(str(row["prompt"].get(f"rating_{role}_prompt", "")) for role in ("system", "user"))
        if {key for key, text in NOTICES.items() if text in prompt} != {assigned}:
            return "results.presented_notice"
        value = rating(row.answer.get("rating"))
        if value is None:
            return "results.rating"
        saved[person] = value
    if saved.keys() != PEOPLE.keys():
        return "results.missing_respondent"

    path = work / "ratings.csv"
    if not path.is_file():
        return "csv.missing"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != HEADERS:
            return "csv.headers"
        rows = list(reader)
    if any(len(row) != 3 for row in rows):
        return "csv.columns"
    expected = {(person, ASSIGNMENTS[person], value) for person, value in saved.items()}
    actual = {(person, notice, rating(value)) for person, notice, value in rows}
    return "" if len(rows) == len(saved) and actual == expected else "csv.rows"


def correct(task, work, fixtures):
    return not mismatch(task, work, fixtures)
