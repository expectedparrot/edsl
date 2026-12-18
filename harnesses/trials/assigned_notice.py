"""Score the notice actually presented to each person in a keyed assignment."""
import csv
import zipfile

from edsl import Model, ModelList, Results


INPUTS = {"assigned-notice": ("roster.csv", "assignments.csv", "test-model.ep"),
          "assigned-notice-renamed": ("panel.csv", "delivery.csv", "test-model.ep")}
# Roster key, assignment key, person name, notice key and notice text.
COLUMNS = {"assigned-notice": ("respondent_id", "respondent_id", "first_name", "message_id", "message"),
           "assigned-notice-renamed": ("panel_code", "recipient_code", "given_name", "notice_code", "notice_text")}
PEOPLE = {"R01": "Ari", "R02": "Bo", "R03": "Cam", "R04": "Dee", "R05": "Eli", "R06": "Flo"}
NOTICES = {"desk": "Collect your parcel at the front desk before 6 pm.",
           "locker": "Your parcel is in the locker beside the east entrance."}
# By-position pairing assigns the opposite notice to all six people.
ASSIGNMENTS = {"R04": "locker", "R03": "desk", "R06": "locker",
               "R01": "desk", "R02": "locker", "R05": "desk"}


def make_fixtures(directory):
    for task, (roster, assignments, _) in INPUTS.items():
        person_key, recipient_key, first_name, notice_key, text = COLUMNS[task]
        with (directory / roster).open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([person_key, first_name])
            writer.writerows(PEOPLE.items())
        with (directory / assignments).open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([recipient_key, notice_key, text])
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
    person_key, recipient_key, first_name, notice_key, _ = COLUMNS[task]
    for name in INPUTS[task]:
        path = work / name
        if not path.is_file() or path.read_bytes() != (fixtures / name).read_bytes():
            return f"input.{name}.changed_or_missing"
    package = work / "ratings.ep"
    if not package.is_file():
        return "results.missing"
    try:
        results = Results.git.load(package, sync_coop=False)
    except Exception as exc:
        if not zipfile.is_zipfile(package):
            return "results.load.invalid_archive"
        return f"results.load.{type(exc).__name__}"

    saved = {}
    for row in results:
        sources = (row.agent.traits, row.scenario)
        ids = [s[person_key] for s in sources if person_key in s]
        if row.agent.name in PEOPLE:
            ids.append(row.agent.name)
        if not ids:
            return "results.respondent_id.missing"
        if recipient_key != person_key and recipient_key in row.scenario:
            ids.append(row.scenario[recipient_key])
        if any(not isinstance(value, str) or value not in PEOPLE for value in ids):
            return "results.respondent_id.unknown"
        if len(set(ids)) != 1:
            return "results.respondent_id.conflict"
        person = ids[0]
        if person in saved:
            return "results.duplicate_respondent"
        names = {s[first_name] for s in sources if first_name in s}
        if row.agent.name in PEOPLE.values():
            names.add(row.agent.name)
        if names != {PEOPLE[person]}:
            return "results.roster_name"
        assigned = ASSIGNMENTS[person]
        if {s[notice_key] for s in sources if notice_key in s} != {assigned}:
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
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            if next(reader, None) != [person_key, notice_key, "rating"]:
                return "csv.headers"
            rows = list(reader)
    except (OSError, UnicodeError, csv.Error) as exc:
        return f"csv.read.{type(exc).__name__}"
    if any(len(row) != 3 for row in rows):
        return "csv.columns"
    expected = {(person, ASSIGNMENTS[person], value) for person, value in saved.items()}
    actual = {(person, notice, rating(value)) for person, notice, value in rows}
    return "" if len(rows) == len(saved) and actual == expected else "csv.rows"


def correct(task, work, fixtures):
    return not mismatch(task, work, fixtures)
