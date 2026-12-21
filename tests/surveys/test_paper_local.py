"""Print a Job as reusable paper versions and read scanned copies back into Results."""

import json

import pytest
from click.testing import CliRunner

from edsl import (
    Agent,
    QuestionCheckBox,
    QuestionFreeText,
    QuestionLinearScale,
    QuestionMultipleChoice,
    QuestionNumerical,
    QuestionYesNo,
    Scenario,
    ScenarioList,
    Survey,
)

pytest.importorskip("reportlab")
pytest.importorskip("PyPDF2")
pytest.importorskip("cv2")
pytest.importorskip("zxingcpp")
pdfium = pytest.importorskip("pypdfium2")

from edsl.surveys.paper_fill import fill_pdf  # noqa: E402
from edsl.surveys.paper_local import build_forms, form_settings  # noqa: E402


def quiz():
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="capital",
                question_text="What is the capital of {{ scenario.country }}?",
                question_options=["Paris", "Berlin", "Madrid"],
            ),
            QuestionCheckBox(
                question_name="colors",
                question_text="Which colors are on the {{ scenario.country }} flag?",
                question_options=["red", "white", "blue", "yellow", "black"],
            ),
            QuestionYesNo(question_name="visited", question_text="Have you visited?"),
            QuestionLinearScale(
                question_name="conf",
                question_text="How confident are you?",
                question_options=[1, 2, 3, 4, 5],
            ),
            QuestionNumerical(question_name="year", question_text="Year founded?"),
            QuestionFreeText(question_name="why", question_text="Why?"),
        ]
    ).add_skip_rule("year", "{{ visited.answer }} == 'No'")
    countries = ScenarioList([Scenario({"country": "France"}), Scenario({"country": "Germany"})])
    return survey.by(countries)


LOCAL = dict(disable_remote_inference=True, disable_remote_cache=True, progress_bar=False)


def scan(source, destination, pages=None, name=None):
    """Rasterize a filled PDF to an image-only PDF, like a sheet-feed scanner.

    name is written on the header line of the first page, as a taker would.
    """
    doc = pdfium.PdfDocument(str(source))
    images = [
        page.render(scale=200 / 72, grayscale=True).to_pil().convert("RGB")
        for i, page in enumerate(doc)
        if pages is None or i in pages
    ]
    doc.close()
    if name:
        from PIL import ImageDraw, ImageFont

        dpi = 200 / 72
        font = ImageFont.load_default(size=round(14 * dpi))
        ImageDraw.Draw(images[0]).text((330 * dpi, 26 * dpi), name, fill="black", font=font)
    images[0].save(destination, save_all=True, append_images=images[1:])
    return destination


@pytest.fixture
def printed(tmp_path):
    job = quiz()
    blank = tmp_path / "blank.pdf"
    job.to_pdf(blank, title="Flag quiz")
    return job, blank


def test_versions_and_photocopies_become_separate_results(printed, tmp_path):
    job, blank = printed
    fill_pdf(
        blank,
        [
            {"capital": "Paris", "colors": ["red", "white", "blue"], "visited": "Yes", "conf": 4},
            {"capital": "Berlin", "colors": ["red", "yellow", "black"], "visited": "No", "conf": 2},
        ],
        tmp_path / "both.pdf",
    )
    fill_pdf(blank, [{"capital": "Madrid", "visited": "No", "conf": 1}], tmp_path / "one.pdf")
    first = scan(tmp_path / "both.pdf", tmp_path / "scan1.pdf")
    # Pages 1-2 are the French version. The same copy scanned twice counts twice.
    second = scan(tmp_path / "one.pdf", tmp_path / "scan2.pdf", pages={0, 1})
    report = {}
    results = job.read_scans([first, second, second], title="Flag quiz", report=report)
    assert report["copies"] == 4 and report["rejected"] == [] and report["review"] == []
    assert results.select("scenario.country").to_list() == ["France", "Germany", "France", "France"]
    assert results.select("scenario.paper_version").to_list() == [1, 2, 1, 1]
    assert results.select("answer.capital").to_list() == ["Paris", "Berlin", "Madrid", "Madrid"]
    assert results.select("answer.colors").to_list()[:2] == [
        ["red", "white", "blue"],
        ["red", "yellow", "black"],
    ]
    assert results.select("answer.conf").to_list() == [4, 2, 1, 1]
    # Germany's copy answered No, so the routing skipped the year question.
    assert results.select("comment.year_comment").to_list()[1] == "Question skipped."
    assert results.select("comment.why_comment").to_list()[0] == "Left blank on paper."
    assert results.select("question_text.capital").to_list()[1] == "What is the capital of Germany?"
    assert len(set(results.select("agent.agent_name").to_list())) == 4


def test_handwriting_is_reviewed_or_corrected(printed, tmp_path):
    job, blank = printed
    fill_pdf(
        blank,
        [{"capital": "Paris", "colors": ["red"], "visited": "Yes", "conf": 5, "year": 1789, "why": "It is"}],
        tmp_path / "filled.pdf",
    )
    sheets = scan(tmp_path / "filled.pdf", tmp_path / "scan.pdf", pages={0, 1})
    report = {}
    results = job.read_scans(sheets, title="Flag quiz", report=report, review_dir=tmp_path / "crops")
    assert set(report["review"][0]["issues"]) == {"year", "why"}
    assert results.select("answer.year", "agent.paper_needs_review").to_list() == [(None, True)]
    # Viewers show the comment for a missing answer instead of a model error.
    assert results.select("comment.year_comment", "comment.colors_comment").to_list() == [
        ("Needs review: Transcribe the handwriting.", None)
    ]
    assert (tmp_path / "crops" / "copy-0001.why.png").exists()
    fixed = job.read_scans(
        sheets,
        title="Flag quiz",
        corrections={"copy-0001": {"year": "1789", "why": "It is"}},
    )
    assert fixed.select("answer.year", "answer.why", "agent.paper_needs_review").to_list() == [
        (1789, "It is", False)
    ]


def test_wrong_settings_out_of_order_and_incomplete_pages(printed, tmp_path):
    job, blank = printed
    fill_pdf(blank, [{"capital": "Paris"}, {"capital": "Berlin"}], tmp_path / "filled.pdf")
    whole = scan(tmp_path / "filled.pdf", tmp_path / "whole.pdf")
    report = {}
    job.read_scans(whole, title="Another title", report=report)
    assert report["copies"] == 0
    assert "different form" in report["rejected"][0]["reason"]
    # Page 2 of the French version, then a lone page 1 of the German version.
    shuffled = scan(tmp_path / "filled.pdf", tmp_path / "shuffled.pdf", pages={1, 2})
    report = {}
    job.read_scans(shuffled, title="Flag quiz", report=report)
    assert report["copies"] == 0
    assert "does not follow" in report["rejected"][0]["reason"]
    assert "Incomplete copy" in report["rejected"][1]["reason"]


def test_jobs_with_agents_or_piped_answers_are_refused():
    with pytest.raises(ValueError, match="AgentList"):
        build_forms(quiz().by(Agent(traits={"age": 30})))
    piped = Survey(
        [
            QuestionFreeText(question_name="a", question_text="Name?"),
            QuestionFreeText(question_name="b", question_text="Why {{ a.answer }}?"),
        ]
    )
    with pytest.raises(ValueError, match="fixed wording"):
        build_forms(piped)


def test_cli_export_and_read(tmp_path):
    from edsl.__main__ import app

    job = quiz()
    path = tmp_path / "job.json"
    path.write_text(json.dumps(job.to_dict()))
    blank = tmp_path / "blank.pdf"

    def run(*args):
        result = CliRunner().invoke(app, [str(x) for x in args])
        assert result.exit_code == 0, (result.output, result.exception)
        return json.loads(result.stdout)["data"]

    made = run("jobs", "export-pdf", path, "--title", "Flag quiz", "-o", blank)
    assert made["versions"] == 2 and made["pages_per_version"] == [2, 2]
    assert form_settings(blank)["title"] == "Flag quiz"
    fill_pdf(blank, [{"capital": "Paris", "why": "Guess"}], tmp_path / "filled.pdf")
    sheets = scan(tmp_path / "filled.pdf", tmp_path / "scan.pdf", pages={0, 1})
    review_job = tmp_path / "review-job.json"
    staged = run(
        "jobs", "read-scans", path, sheets, "--form", blank,
        "--review-job", review_job, "-o", tmp_path / "staged.json",
    )
    assert staged["review_job"]["path"] == str(review_job) and staged["next_commands"]
    fixes = tmp_path / "fixes.json"
    fixes.write_text(json.dumps({"copy-0002": {"why": "Guess"}}))
    out = tmp_path / "results.json"
    data = run(
        "jobs", "read-scans", path, sheets, sheets,
        "--form", blank, "--corrections", fixes, "-o", out,
    )
    assert data["copies"] == 2
    assert [r["copy"] for r in data["review"]] == ["copy-0001"]
    from edsl import Results

    results = Results.load(str(out))
    assert results.select("answer.why").to_list() == [None, "Guess"]


def layouts_survey():
    from edsl import QuestionDrawing, QuestionMatrix, QuestionNumericalRange, QuestionRank

    survey = Survey(
        [
            QuestionNumerical(question_name="score", question_text="Score", min_value=0, max_value=10),
            QuestionLinearScale(question_name="rate", question_text="Rate", question_options=[1, 2, 3, 4, 5]),
            QuestionNumericalRange(question_name="win", question_text="Window", min_value=0, max_value=10),
            QuestionMatrix(question_name="m", question_text="Rate", question_items=["a", "b"], question_options=[1, 2, 3]),
            QuestionRank(question_name="rk", question_text="Rank", question_options=["x", "y", "z"]),
            QuestionNumerical(question_name="books", question_text="Books", min_value=0, max_value=999),
            QuestionFreeText(question_name="work", question_text="Show work"),
            QuestionDrawing(question_name="d", question_text="Draw a line"),
        ]
    )
    schema = {
        "questions": {
            "score": {"format": {"type": "slider", "min": 0, "max": 10, "step": 1}},
            "rate": {"paper": {"layout": "x"}},
            "win": {"paper": {"layout": "bracket", "min": 0, "max": 10, "step": 1}},
            "books": {"paper": {"digits": 3}},
            "work": {"paper": {"layout": "grid", "writing_lines": 4}},
        }
    }
    return survey, schema


def test_scales_brackets_grids_and_drawings(tmp_path):
    survey, schema = layouts_survey()
    pdf, _ = build_forms(survey, "Layouts", humanize_schema=schema)
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    rows = [
        {
            "score": 7, "rate": 4, "win": {"min": 3, "max": 8}, "m": {"a": 2, "b": 3},
            "rk": ["z", "x", "y"], "books": 42,
            "d": {"strokes": [{"line": None, "points": [[10, 10], [50, 60], [90, 80]]}]},
        },
        {"win": {"min": 5, "max": 5}, "rate": 1, "score": 0},
        {},
    ]
    sheets = []
    for n, row in enumerate(rows):
        fill_pdf(blank, row, tmp_path / f"filled{n}.pdf")
        sheets.append(scan(tmp_path / f"filled{n}.pdf", tmp_path / f"scan{n}.pdf"))
    from edsl.jobs import Jobs

    report = {}
    results = Jobs(survey).read_scans(
        sheets, title="Layouts", humanize_schema=schema, report=report, review_dir=tmp_path / "crops"
    )
    columns = ["answer.score", "answer.rate", "answer.win", "answer.m", "answer.rk", "answer.books", "answer.work"]
    assert results.select(*columns).to_list() == [
        (7, 4, {"min": 3, "max": 8}, {"a": 2, "b": 3}, ["z", "x", "y"], 42, None),
        (0, 1, {"min": 5, "max": 5}, None, None, None, None),
        (None, None, None, None, None, None, None),
    ]
    # Printed grids and plot frames are subtracted, and the drawing is digitized:
    # nothing needs a person.
    assert [r["issues"] for r in report["review"]] == [{}]
    strokes = results.select("answer.d").to_list()[0]["strokes"]
    assert len(strokes) == 1
    for got, want in zip(strokes[0]["points"], [[10, 10], [50, 60], [90, 80]]):
        assert abs(got[0] - want[0]) < 2 and abs(got[1] - want[1]) < 2
    assert "Digitized 1 stroke" in results.select("comment.d_comment").to_list()[0]
    assert report["review_job"] is None and report["needs_people"] == 0

    # Handwriting goes to the vision model; its reading is recorded with a note.
    rows[0]["work"] = "x = 2"
    fill_pdf(blank, rows[0], tmp_path / "filled0.pdf")
    sheets[0] = scan(tmp_path / "filled0.pdf", tmp_path / "scan0.pdf")
    from edsl import Model

    report = {}
    read = Jobs(survey).read_scans(
        sheets,
        title="Layouts",
        humanize_schema=schema,
        transcribe_model=Model("test", canned_response="x = 2"),
        report=report,
        **LOCAL,
    )
    assert read.select("answer.work", "agent.paper_model_read").to_list()[0] == ("x = 2", ["work"])
    assert report["needs_people"] == 0 and report["review_survey"] is None
    readings = report["review_job"].by(Model("test", canned_response="x = 2")).run(**LOCAL)
    with pytest.raises(ValueError, match="scans changed"):
        Jobs(survey).read_scans(sheets[::-1], title="Layouts", humanize_schema=schema, readings=readings)


def test_reading_replies_are_parsed_by_field():
    from edsl.surveys.paper_local import reading_value

    circles = {"kind": "multiple_choice", "options": ["Paris", "Berlin"], "bubbles": [[0, 0], [0, 1]]}
    assert reading_value(circles, " paris ") == "Paris"
    assert reading_value(circles, "BLANK") is None
    with pytest.raises(ValueError):
        reading_value(circles, "UNCLEAR")
    with pytest.raises(ValueError):
        reading_value(circles, "Rome")
    boxes = dict(circles, kind="checkbox")
    assert reading_value(boxes, '["Berlin"]') == ["Berlin"]
    assert reading_value(boxes, "BLANK") == []
    scale = {"kind": "free_text", "scale_line": [0, 0, 1], "axis": {"start": 0.0, "step": 0.5, "intervals": 20, "end": 10}}
    assert reading_value(scale, "7.4") == 7.5
    assert reading_value({"kind": "free_text", "format": "number"}, "1,250") == 1250
    assert reading_value({"kind": "free_text", "format": "string"}, "Hi there") == "Hi there"


def test_bracket_legs_keep_measured_values():
    from edsl.surveys.paper_local import _scale_value

    field = {
        "scale_line": [100, 50, 300],
        "axis": {"start": 6, "end": 22, "step": 1, "intervals": 16},
        "bracket": True,
    }
    at = lambda value: 3 * (100 + (value - 6) / 16 * 200)
    assert _scale_value(field, at(17.64), continuous=True) == (17.6, None)
    assert _scale_value(field, at(8.98), continuous=True) == (9, None)
    # A stepped scale rounds, and only a near-midway mark earns a note.
    assert _scale_value(field, at(17.64)) == (18, None)
    value, note = _scale_value(field, at(17.45))
    assert value == 17 and "midway" in note
    assert _scale_value(field, at(30), continuous=True) == (None, None)


def test_header_name_line_is_read_into_a_trait(tmp_path):
    from edsl import Model
    from edsl.jobs import Jobs

    survey = Survey([QuestionMultipleChoice(question_name="a", question_text="Pick", question_options=["x", "y"])])
    schema = {"survey": {"paper": {"style": {"name_label": "Student name"}}}}
    pdf, form = build_forms(survey, "Quiz", humanize_schema=schema)
    assert form["layouts"][0]["name_box"]
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    sheet = scan(blank, tmp_path / "scan.pdf", name="Ada Lovelace")
    report = {}
    results = Jobs(survey).read_scans(
        [sheet], title="Quiz", humanize_schema=schema,
        transcribe_model=Model("test", canned_response="Ada Lovelace"), report=report, **LOCAL,
    )
    assert results.select("agent.paper_name").to_list() == ["Ada Lovelace"]
    assert report["needs_people"] == 0


def test_starting_lines_print_locally_and_are_not_read_as_ink(tmp_path):
    from edsl import QuestionDrawing
    from edsl.jobs import Jobs
    from edsl.surveys.paper import render_paper

    q = QuestionDrawing(
        question_name="d",
        question_text="Extend the trend",
        background="cartesian",
        x_range=[0, 10],
        y_range=[0, 10],
        initial_lines=[{"name": "past", "label": "Past", "points": [[0, 2], [5, 5]], "editable": False}],
    )
    survey = Survey([q])
    # Coopr forms cannot print locked geometry; local forms subtract it.
    with pytest.raises(ValueError):
        render_paper(survey, "T", code="X")
    pdf, _ = build_forms(survey, "Trend", humanize_schema={})
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    untouched = Jobs(survey).read_scans([scan(blank, tmp_path / "s0.pdf")], title="Trend", humanize_schema={})
    assert untouched.select("answer.d").to_list() == [None]
    fill_pdf(blank, {"d": {"strokes": [{"line": None, "points": [[5, 5], [10, 9]]}]}}, tmp_path / "f.pdf")
    read = Jobs(survey).read_scans([scan(tmp_path / "f.pdf", tmp_path / "s1.pdf")], title="Trend", humanize_schema={})
    (stroke,) = read.select("answer.d").to_list()[0]["strokes"]
    assert abs(stroke["points"][0][0] - 5) < 0.4 and abs(stroke["points"][-1][1] - 9) < 0.4


def test_review_survey_answers_settle_open_fields(tmp_path):
    from edsl import Model
    from edsl.jobs import Jobs

    survey = Survey([QuestionFreeText(question_name="why", question_text="Why?")])
    pdf, _ = build_forms(survey, "Why", humanize_schema={})
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    fill_pdf(blank, {"why": "Because"}, tmp_path / "f.pdf")
    sheets = [scan(tmp_path / "f.pdf", tmp_path / "s.pdf")]
    report = {}
    Jobs(survey).read_scans(sheets, title="Why", humanize_schema={}, report=report)
    assert report["needs_people"] == 1
    people = report["review_survey"]
    (qname,) = people.survey.question_names
    # Stands in for the Humanize responses of a person taking the review survey.
    answers = people.by(Model("test", canned_response="Because")).run(**LOCAL)
    read = Jobs(survey).read_scans(sheets, title="Why", humanize_schema={}, readings=answers)
    assert read.select("answer.why", "agent.paper_reviewed", "agent.paper_needs_review").to_list() == [
        ("Because", ["why"], False)
    ]


def test_blank_answer_a_rule_cannot_use_holds_only_its_copy(tmp_path):
    from edsl.jobs import Jobs

    survey = Survey(
        [
            QuestionLinearScale(question_name="conf", question_text="Sure?", question_options=[1, 2, 3, 4, 5]),
            QuestionYesNo(question_name="more", question_text="More?"),
        ]
    ).add_skip_rule("more", "{{ conf.answer }} > 3")
    pdf, _ = build_forms(survey, "Rule", humanize_schema={})
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    fill_pdf(blank, {"conf": 2, "more": "Yes"}, tmp_path / "f.pdf")
    sheets = [scan(blank, tmp_path / "s0.pdf"), scan(tmp_path / "f.pdf", tmp_path / "s1.pdf")]
    report = {}
    results = Jobs(survey).read_scans(sheets, title="Rule", humanize_schema={}, report=report)
    assert results.select("answer.conf", "answer.more", "agent.paper_needs_review").to_list() == [
        (None, None, True),
        (2, "Yes", False),
    ]
    assert [item["copy"] for item in report["review"]] == ["copy-0001"]
    assert "skip logic" in report["review"][0]["issues"]["conf"]


def test_rules_use_the_printed_versions_scenario():
    from edsl.surveys.paper_local import evaluate, resolve_version

    survey = (
        Survey(
            [QuestionYesNo(question_name=name, question_text=f"{name}?") for name in "abcd"]
        )
        .add_skip_rule("a", "'{{ scenario.country }}' == 'Peru'")
        .add_rule("b", "'{{ scenario.country }}' == 'France'", "d")
    )
    layout = {"fields": [{"name": name} for name in "abcd"]}
    answers = dict.fromkeys("abcd", "Yes")

    def presented(country):
        scenario = Scenario({"country": country})
        entries, issues, _ = evaluate(
            resolve_version(survey, scenario), layout, answers, scenario
        )
        assert not issues
        return [name for name, entry in entries.items() if entry["question_presented"]]

    assert presented("Spain") == ["a", "b", "c", "d"]
    assert presented("France") == ["a", "b", "d"]
    # A skip rule on the first question.
    assert presented("Peru") == ["b", "c", "d"]


def test_combined_answer_errors_reach_the_review_survey(tmp_path):
    from edsl import QuestionRank
    from edsl.surveys.paper_local import add_review_crops, build_results, read_scans, review_survey

    survey = Survey(
        [
            QuestionRank(question_name="r", question_text="Rank", question_options=["a", "b", "c"]),
            QuestionCheckBox(question_name="c", question_text="Pick", question_options=["x", "y", "z"], max_selections=1),
        ]
    )
    pdf, form = build_forms(survey, "Combined", humanize_schema={})
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    copies, _ = read_scans([scan(blank, tmp_path / "s.pdf")], form)
    # Each row and the circles read cleanly; only the joined answers break the rules.
    copies[0]["sheets"][0]["answers"].update({"r.1": 1, "r.2": 1, "r.3": 2, "c": ["x", "y"]})
    _, review = build_results(form, copies)
    assert set(review[0]["issues"]) == {"r.1", "r.2", "r.3", "c"}
    add_review_crops(form, copies, review)
    people = review_survey(form, copies, tmp_path / "crops", only={"copy-0001": review[0]["issues"]})
    assert len(people.survey.question_names) == 4


def test_coded_choices_keep_their_printed_labels(tmp_path):
    from edsl.jobs import Jobs

    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="color", question_text="Color?", question_options=["red", "blue"], use_code=True
            ),
            QuestionCheckBox(
                question_name="tags", question_text="Tags?", question_options=["a", "b", "c"], use_code=True
            ),
        ]
    )
    pdf, _ = build_forms(survey, "Coded", humanize_schema={})
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    fill_pdf(blank, {"color": "blue", "tags": ["a", "c"]}, tmp_path / "f.pdf")
    report = {}
    results = Jobs(survey).read_scans(
        [scan(tmp_path / "f.pdf", tmp_path / "s.pdf")], title="Coded", humanize_schema={}, report=report
    )
    assert results.select("answer.color", "answer.tags").to_list() == [("blue", ["a", "c"])]
    assert report["review"] == []


@pytest.mark.parametrize("page_size", ["letter", "4x6"])
def test_number_options_keep_their_type(tmp_path, page_size):
    from edsl.jobs import Jobs

    schema = {"survey": {"paper": {"print_defaults": {"page_size": page_size}}}}
    survey = Survey(
        [
            QuestionCheckBox(question_name="days", question_text="Days?", question_options=[1, 2, 3]),
            QuestionMultipleChoice(
                question_name="size", question_text="Size?", question_options=[10, 2.5], use_code=True
            ),
        ]
    )
    pdf, _ = build_forms(survey, "Numbers", humanize_schema=schema)
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    fill_pdf(blank, {"days": ["1", "3"], "size": "2.5"}, tmp_path / "f.pdf")
    report = {}
    results = Jobs(survey).read_scans(
        [scan(tmp_path / "f.pdf", tmp_path / "s.pdf")],
        title="Numbers",
        humanize_schema=schema,
        report=report,
    )
    assert results.select("answer.days", "answer.size").to_list() == [([1, 3], 2.5)]
    assert report["review"] == []


@pytest.mark.parametrize("options", [[3, 5, 8], ["a", "b", "c"]])
def test_multipart_choices_keep_their_options(options):
    from edsl import QuestionDropdown, QuestionMultipleChoiceWithOther, QuestionRank, QuestionTopK
    from edsl.surveys.paper import render_paper
    from edsl.surveys.paper_fields import split_answer
    from edsl.surveys.paper_local import evaluate

    first, _, last = options
    for question, answer in [
        (QuestionDropdown(question_name="q", question_text="Q", question_options=options), [str(first)]),
        (QuestionMultipleChoiceWithOther(question_name="q", question_text="Q", question_options=options), first),
        (QuestionRank(question_name="q", question_text="Q", question_options=options, num_selections=2), [last, first]),
        (QuestionTopK(question_name="q", question_text="Q", question_options=options, min_selections=2, max_selections=2), [first, last]),
    ]:
        survey = Survey([question])
        _, layout = render_paper(survey, code=None)
        (field,) = layout["fields"]
        printed = list(map(str, answer)) if isinstance(answer, list) else str(answer)
        marks = dict(zip([p["name"] for p in field["parts"]], split_answer(field, printed)))
        entries, issues, _ = evaluate(survey, layout, marks, {})
        assert (entries["q"]["answer"], issues) == (answer, {})


@pytest.mark.parametrize("kind", ["multiple_choice", "checkbox"])
@pytest.mark.parametrize("options", [["Yes", "No"], ["None", "Can't tell", "left blank"], ["BLANK", "UNCLEAR", "Clear"], [1, 2]])
def test_review_choices_stay_apart_from_printed_options(kind, options):
    from edsl.surveys.paper_local import _person_reply, _review_question, reading_value

    field = dict(name="q", kind=kind, options=options, bubbles=[(0, 0)] * len(options))
    printed = QuestionFreeText(question_name="q", question_text="Q")
    asked = _review_question("r", field, printed, "x", "crop", "copy").question_options
    many = kind == "checkbox"

    def read(choice):
        return reading_value(field, _person_reply([choice] if many else choice, options))

    for shown, option in zip(asked, options):
        assert read(shown) == ([option] if many else option)
    blank, unsure = asked[len(options) :]
    assert read(blank) == ([] if many else None)
    with pytest.raises(ValueError, match="could not tell"):
        read(unsure)
    if many:
        # Ticking nothing is a skipped question. Blank with a circle settles nothing.
        assert _person_reply([], options) is None
        with pytest.raises(ValueError, match="could not tell"):
            reading_value(field, _person_reply([asked[0], blank], options))


@pytest.mark.parametrize("kind", ["multiple_choice", "checkbox"])
@pytest.mark.parametrize(
    "options, blank, unclear",
    [
        (["Yes", "No"], "BLANK", "UNCLEAR"),
        (["Clear", "Unclear"], "BLANK", "READER_UNCLEAR"),
        (["BLANK", "UNCLEAR", "None"], "READER_BLANK", "READER_UNCLEAR"),
        (["UNCLEAR", "READER_UNCLEAR"], "BLANK", "READER_READER_UNCLEAR"),
    ],
)
def test_a_models_own_words_stay_apart_from_printed_options(kind, options, blank, unclear):
    from edsl.surveys.paper_local import _instructions, reading_value

    field = dict(name="q", kind=kind, options=options, bubbles=[(0, 0)] * len(options))
    many = kind == "checkbox"
    prompt = _instructions(field, QuestionFreeText(question_name="q", question_text="Q"))
    assert f"If nothing is marked, reply {blank}." in prompt
    assert f"If you cannot tell, reply {unclear}." in prompt
    assert reading_value(field, blank) == ([] if many else None)
    with pytest.raises(ValueError, match="could not tell"):
        reading_value(field, unclear)
    for option in options:
        reply = json.dumps([option]) if many else option
        assert reading_value(field, reply) == ([option] if many else option)


def test_an_unsure_reviewer_leaves_an_option_called_unclear_open(tmp_path):
    from edsl.surveys.paper_local import (
        add_review_crops,
        build_results,
        read_scans,
        readings_from_results,
        review_survey,
    )

    options = ["CLEAR", "UNCLEAR"]
    survey = Survey(
        [QuestionMultipleChoice(question_name="signal", question_text="Signal?", question_options=options)]
    )
    pdf, form = build_forms(survey, "Signal", humanize_schema={})
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)

    def reviewed(choice):
        copies, _ = read_scans([scan(blank, tmp_path / "s.pdf")], form)
        copies[0]["sheets"][0]["issues"]["signal"] = "More than one circle filled."
        _, review = build_results(form, copies)
        add_review_crops(form, copies, review)
        people = review_survey(form, copies, tmp_path / "crops")
        answered = [{"scenario": people.scenarios[0], "answer": {"review_001": choice}}]
        readings = readings_from_results(answered, form, copies)
        results, review = build_results(form, copies, readings=readings)
        issues = [item["issues"] for item in review if item["issues"]]
        return results.select("answer.signal").to_list(), issues

    assert reviewed("UNCLEAR") == (["UNCLEAR"], [])
    answers, issues = reviewed("Can't tell")
    assert answers == [None]
    assert "could not tell" in issues[0]["signal"]


def test_a_reviewer_can_say_no_circles_are_filled(tmp_path):
    from edsl.surveys.paper_local import (
        build_results,
        read_scans,
        readings_from_results,
        review_survey,
        add_review_crops,
    )

    survey = Survey(
        [QuestionCheckBox(question_name="c", question_text="Pick", question_options=["x", "y"], max_selections=1)]
    )
    pdf, form = build_forms(survey, "Smudge", humanize_schema={})
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf)
    copies, _ = read_scans([scan(blank, tmp_path / "s.pdf")], form)
    copies[0]["sheets"][0]["answers"]["c"] = ["x", "y"]
    _, review = build_results(form, copies)
    add_review_crops(form, copies, review)
    people = review_survey(form, copies, tmp_path / "crops", only={"copy-0001": review[0]["issues"]})
    scenario = people.scenarios[0]
    answered = [{"scenario": scenario, "answer": {"review_001": ["Left blank"]}}]
    readings = readings_from_results(answered, form, copies)
    results, review = build_results(form, copies, readings=readings)
    assert results.select("answer.c").to_list() == [[]]
    assert not any(item["issues"] for item in review)


def test_uncertain_transcriptions_stay_open():
    from edsl.surveys.paper_local import reading_value

    text = {"kind": "free_text", "format": "string"}
    for reply in ("Because [unclear]", "[UNCLEAR] it rains", "?"):
        with pytest.raises(ValueError):
            reading_value(text, reply)


def test_skipped_questions_need_no_review(printed, tmp_path):
    from edsl.surveys.paper_local import build_results, read_scans

    job, blank = printed
    fill_pdf(blank, [{"capital": "Paris", "colors": ["red"], "visited": "No", "conf": 3}], tmp_path / "f.pdf")
    _, form = build_forms(job, "Flag quiz")
    copies, _ = read_scans([scan(tmp_path / "f.pdf", tmp_path / "s.pdf", pages={0, 1})], form)
    # Handwriting in the year box, which the No answer skips.
    sheet = next(s for s in copies[0]["sheets"] if "year" in s["answers"])
    sheet["issues"]["year"] = "Transcribe the handwriting."
    results, review = build_results(form, copies)
    assert results.select("agent.paper_needs_review").to_list() == [False]
    assert all("year" not in item["issues"] for item in review)
