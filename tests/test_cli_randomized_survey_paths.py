"""check-paths on surveys that shuffle blocks or questions, or sample questions.

A case can name the order to check (`block_order`, or `question_order` for a
shuffle inside a block) or the questions sampled (`sampled_questions`). Without
one, the case is checked against every permitted order or sample when there are
at most 24, and must hold in all of them. With more, the case is refused: it
has to name the order it is about.
"""

import json

import pytest

from click.testing import CliRunner

from edsl import QuestionFreeText, Survey
from edsl.__main__ import app


def questionnaire(*names):
    return Survey(
        [QuestionFreeText(question_name=n, question_text=f"{n}?") for n in names]
    )


def check(survey, tmp_path, cases):
    survey_path = tmp_path / "survey.ep"
    survey.git.save(survey_path, sync_coop=False)
    cases_path = tmp_path / "paths.json"
    cases_path.write_text(json.dumps({"cases": cases}))
    reply = CliRunner().invoke(
        app, ["surveys", "check-paths", str(survey_path), "--cases", str(cases_path)]
    )
    return reply.exit_code, json.loads(reply.output)


NAMES = ["intro", "a1", "a2", "b1", "debrief"]
BLOCKS = {"A": ["a1", "a2"], "B": ["b1"]}


def stop_survey():
    survey = questionnaire(*NAMES).add_stop_rule("b1", "{{ b1.answer }} == 'No'")
    return survey.randomize_block_order("blocks", BLOCKS)


def test_case_with_a_named_block_order_follows_that_order(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "B first, declines",
                "block_order": ["B", "A"],
                "answers": {"b1": "No"},
                "expected_path": ["intro", "b1"],
            },
            {
                "name": "A first, declines",
                "block_order": ["A", "B"],
                "answers": {"b1": "No"},
                "expected_path": ["intro", "a1", "a2", "b1"],
            },
        ],
    )
    assert code == 0, result
    assert result["data"]["passed"] == 2
    assert result["data"]["cases"][0]["visited"] == ["intro", "b1"]


def test_case_without_an_order_must_hold_in_every_permitted_order(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "agrees",
                "answers": {"b1": "Yes"},
                "expected_path": ["intro", "a1", "a2", "b1", "debrief"],
            }
        ],
    )
    # Holds for A, B but not for B, A, where b1 comes before a1.
    assert code == 5
    assert result["error"]["code"] == "PATH_CHECK_FAILED"
    failure = result["error"]["details"][0]
    assert failure["name"] == "agrees"
    assert failure["block_order"] == {"blocks": ["B", "A"]}


def test_case_without_an_order_passes_when_it_holds_in_every_order(tmp_path):
    survey = questionnaire(*NAMES).add_rule("intro", "{{ intro.answer }} == 'out'", "debrief")
    survey.randomize_block_order("blocks", BLOCKS)
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "opts out",
                "answers": {"intro": "out"},
                "expected_path": ["intro", "debrief"],
            }
        ],
    )
    assert code == 0, result


def test_unknown_block_in_a_case_is_a_usage_error(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "typo",
                "block_order": ["B", "Z"],
                "answers": {"b1": "No"},
                "expected_path": ["intro", "b1"],
            }
        ],
    )
    assert code == 2
    assert result["error"]["code"] == "INVALID_PATH_CASES"


def test_too_many_orders_requires_the_case_to_name_one(tmp_path):
    names = ["intro", "p1", "p2", "p3", "p4", "p5", "debrief"]
    blocks = {f"P{i}": [f"p{i}"] for i in range(1, 6)}  # 120 orders
    survey = questionnaire(*names).randomize_block_order("blocks", blocks)
    code, result = check(
        survey,
        tmp_path,
        [{"name": "written", "answers": {}, "expected_path": names}],
    )
    assert code == 2
    assert result["error"]["code"] == "INVALID_PATH_CASES"
    assert "'written'" in result["error"]["message"]
    assert "120" in result["error"]["message"]
    assert "block_order" in result["error"]["suggestion"]

    named = {
        "name": "reversed",
        "block_order": ["P5", "P4", "P3", "P2", "P1"],
        "answers": {},
        "expected_path": ["intro", "p5", "p4", "p3", "p2", "p1", "debrief"],
    }
    code, result = check(survey, tmp_path, [named])
    assert code == 0, result


def test_the_limit_counts_only_the_orders_the_survey_allows(tmp_path):
    names = ["intro", "p1", "p2", "p3", "p4", "p5", "debrief"]
    blocks = {f"P{i}": [f"p{i}"] for i in range(1, 6)}
    survey = questionnaire(*names).randomize_block_order(
        "blocks", blocks, allowed_orders=[list(blocks), list(reversed(list(blocks)))],
    )
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "assumes the written order",
                "answers": {"intro": "x"},
                "expected_path": ["intro", "p1", "p2", "p3", "p4", "p5", "debrief"],
            }
        ],
    )
    # Two permitted orders, so the case is checked in both, and fails in the
    # reversed one.
    assert code == 5
    assert result["error"]["details"][0]["block_order"] == {
        "blocks": ["P5", "P4", "P3", "P2", "P1"]
    }


def test_case_with_a_named_question_order_inside_a_shuffled_block(tmp_path):
    survey = questionnaire(*NAMES).add_stop_rule("a2", "{{ a2.answer }} == 'No'")
    survey.randomize_question_order("A", BLOCKS["A"])
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "a2 first, declines",
                "question_order": ["intro", "a2", "a1", "b1", "debrief"],
                "answers": {"a2": "No"},
                "expected_path": ["intro", "a2"],
            }
        ],
    )
    assert code == 0, result


def test_case_with_named_sampled_questions(tmp_path):
    survey = questionnaire("intro", "p", "q", "r").add_skip_rule(
        "r", "{{ p.answer }} != 'Yes'"
    )
    survey.sample_questions(["p", "q"], 1)
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "p left out",
                "sampled_questions": ["q"],
                "answers": {},
                "expected_path": ["intro", "q"],
            },
            {
                "name": "p asked, says yes",
                "sampled_questions": ["p"],
                "answers": {"p": "Yes"},
                "expected_path": ["intro", "p", "r"],
            },
        ],
    )
    assert code == 0, result


# ---------------------------------------------------------------------------
# Several block orders
# ---------------------------------------------------------------------------

NESTED_NAMES = ["intro", "pick", "x1", "y1", "y2", "z1", "b1", "debrief"]


def nested_survey():
    survey = questionnaire(*NESTED_NAMES)
    survey.add_skip_rule("y2", "{{ pick.answer }} != 'y'")
    survey.randomize_block_order(
        "sections", {"A": ["x1", "y1", "y2", "z1"], "B": ["b1"]},
    )
    return survey.randomize_block_order(
        "pages", {"X": ["x1"], "Y": ["y1", "y2"], "Z": ["z1"]},
    )


def test_case_names_each_order_in_a_mapping(tmp_path):
    code, result = check(
        nested_survey(),
        tmp_path,
        [
            {
                "name": "B first, Z first, picks y",
                "block_order": {"sections": ["B", "A"], "pages": ["Z", "Y", "X"]},
                "answers": {"pick": "y"},
                "expected_path": ["intro", "pick", "b1", "z1", "y1", "y2", "x1", "debrief"],
            }
        ],
    )
    assert code == 0, result
    assert result["data"]["cases"][0]["block_order"] == {
        "sections": ["B", "A"],
        "pages": ["Z", "Y", "X"],
    }


def test_orders_a_case_leaves_out_are_checked_in_every_permitted_way(tmp_path):
    # sections fixed; pages open: 6 orders, and the case fails in all but one.
    code, result = check(
        nested_survey(),
        tmp_path,
        [
            {
                "name": "assumes written pages",
                "block_order": {"sections": ["A", "B"]},
                "answers": {"pick": "x"},
                "expected_path": ["intro", "pick", "x1", "y1", "z1", "b1", "debrief"],
            }
        ],
    )
    assert code == 5
    failure = result["error"]["details"][0]
    assert failure["block_order"]["sections"] == ["A", "B"]
    assert failure["block_order"]["pages"] != ["X", "Y", "Z"]


def test_a_case_that_holds_in_every_order_passes(tmp_path):
    # 2 sections x 6 page orders = 12, under the limit; stopping at pick
    # gives the same path in all of them.
    survey = nested_survey().add_stop_rule("pick", "{{ pick.answer }} == 'stop'")
    code, result = check(
        survey,
        tmp_path,
        [{"name": "stops", "answers": {"pick": "stop"}, "expected_path": ["intro", "pick"]}],
    )
    assert code == 0, result


def test_a_plain_list_is_accepted_when_the_survey_has_one_order(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "as a mapping",
                "block_order": {"blocks": ["B", "A"]},
                "answers": {"b1": "No"},
                "expected_path": ["intro", "b1"],
            }
        ],
    )
    assert code == 0, result


def test_a_plain_list_is_refused_when_the_survey_has_several_orders(tmp_path):
    code, result = check(
        nested_survey(),
        tmp_path,
        [{"name": "ambiguous", "block_order": ["B", "A"], "answers": {}, "expected_path": []}],
    )
    assert code == 2
    assert result["error"]["code"] == "INVALID_PATH_CASES"
    assert "sections" in result["error"]["suggestion"]


def test_an_unknown_order_name_is_refused(tmp_path):
    code, result = check(
        nested_survey(),
        tmp_path,
        [
            {
                "name": "typo",
                "block_order": {"section": ["B", "A"]},
                "answers": {},
                "expected_path": [],
            }
        ],
    )
    assert code == 2
    assert "'section'" in result["error"]["message"]


def test_orders_a_case_leaves_open_count_toward_the_limit(tmp_path):
    # Naming the sections still leaves 5! = 120 page orders, so the case must
    # name those too.
    pages = ["v1", "w1", "x1", "y1", "z1"]
    names = ["intro", *pages, "p2", "debrief"]
    survey = questionnaire(*names)
    survey.randomize_block_order("sections", {"P1": pages, "P2": ["p2"]})
    survey.randomize_block_order("pages", {q.upper(): [q] for q in pages})
    case = {
        "name": "sections only",
        "block_order": {"sections": ["P1", "P2"]},
        "answers": {},
        "expected_path": names,
    }
    code, result = check(survey, tmp_path, [case])
    assert code == 2
    assert "120" in result["error"]["message"]
    assert "pages" in result["error"]["suggestion"]

    case["block_order"]["pages"] = ["V1", "W1", "X1", "Y1", "Z1"]
    code, result = check(survey, tmp_path, [case])
    assert code == 0, result


# ---------------------------------------------------------------------------
# set-block-order with names
# ---------------------------------------------------------------------------


def test_set_block_order_adds_and_clears_named_orders(tmp_path):
    path = tmp_path / "survey.ep"
    questionnaire(*NESTED_NAMES).git.save(path, sync_coop=False)
    runner = CliRunner()

    def call(*args):
        reply = runner.invoke(app, ["surveys", "set-block-order", str(path), *args])
        return reply.exit_code, json.loads(reply.output)

    code, _ = call("--name", "sections", "--blocks", json.dumps({"A": ["x1", "y1", "y2", "z1"], "B": ["b1"]}))
    assert code == 0
    code, reply = call("--name", "pages", "--blocks", json.dumps({"X": ["x1"], "Y": ["y1", "y2"], "Z": ["z1"]}))
    assert code == 0, reply
    assert [o["name"] for o in reply["data"]["question_order"]["block_order"]] == ["sections", "pages"]

    code, reply = call("--blocks", json.dumps({"P": ["intro"], "Q": ["pick"]}))
    assert code == 2
    assert "--name" in reply["error"]["message"]

    code, reply = call("--clear", "--name", "pages")
    assert code == 0, reply
    assert [o["name"] for o in Survey.git.load(path, sync_coop=False).question_order["block_order"]] == ["sections"]

    code, _ = call("--clear")
    assert code == 0
    assert "block_order" not in Survey.git.load(path, sync_coop=False).question_order


def test_a_case_whose_block_order_and_question_order_disagree_is_refused(tmp_path):
    code, result = check(
        stop_survey(),
        tmp_path,
        [
            {
                "name": "conflicting",
                "block_order": {"blocks": ["A", "B"]},
                "question_order": ["intro", "b1", "a1", "a2", "debrief"],
                "answers": {"b1": "Yes"},
                "expected_path": ["intro", "b1", "a1", "a2", "debrief"],
            }
        ],
    )
    assert code == 2
    assert result["error"]["code"] == "INVALID_PATH_CASES"
    assert "'conflicting'" in result["error"]["message"]


# ---------------------------------------------------------------------------
# Broken rules and selectors a survey can't produce
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "add_rule",
    [
        lambda s: s.add_stop_rule("intro", "{{ intro.answer }} > 0"),
        lambda s: s.add_skip_rule("b1", "{{ intro.answer }} > 0"),
    ],
)
def test_a_rule_that_cannot_be_evaluated_fails_the_case(tmp_path, add_rule):
    # Comparing the answer "yes" with 0 is an error, not a missing answer, so
    # the case must not pass as if the rule weren't there.
    survey = add_rule(questionnaire(*NAMES)).randomize_block_order("blocks", BLOCKS)
    code, result = check(
        survey,
        tmp_path,
        [
            {
                "name": "broken rule",
                "block_order": {"blocks": ["A", "B"]},
                "answers": {"intro": "yes"},
                "expected_path": NAMES,
            }
        ],
    )
    assert code == 5
    assert "Could not evaluate" in result["error"]["details"][0]["message"]


@pytest.mark.parametrize(
    "selector",
    [
        {"block_order": {"blocks": ["B", "A"]}},
        {"question_order": ["intro", "b1", "a1", "a2", "debrief"]},
        {"sampled_questions": ["a1"]},
    ],
)
def test_a_survey_without_randomization_refuses_cases_that_name_an_order(
    tmp_path, selector
):
    code, result = check(
        questionnaire(*NAMES),
        tmp_path,
        [{"name": "stale", "answers": {}, "expected_path": NAMES, **selector}],
    )
    assert code == 2
    assert result["error"]["code"] == "INVALID_PATH_CASES"


def test_a_survey_without_randomization_accepts_its_written_question_order(tmp_path):
    code, result = check(
        questionnaire(*NAMES),
        tmp_path,
        [{"name": "written", "question_order": NAMES, "answers": {}, "expected_path": NAMES}],
    )
    assert code == 0, result


@pytest.mark.parametrize(
    "given",
    [{"block_order": ["A"]}, {"question_order": ["intro", "a1", "a2", "debrief"]}],
)
def test_case_selecting_a_whole_block(tmp_path, given):
    s = questionnaire(*NAMES).randomize_block_order("rows", BLOCKS, sample_size=1)
    code, result = check(
        s,
        tmp_path,
        [{"name": "row A", "expected_path": ["intro", "a1", "a2", "debrief"], **given}],
    )
    assert code == 0, result


def test_show_reports_direct_parent_only_even_when_child_was_defined_first(tmp_path):
    s = questionnaire("a", "b", "c", "d", "e", "f")
    s.randomize_block_order("inner", {"A": ["a"], "B": ["b"]})
    s.randomize_block_order("separate", {"E": ["e"], "F": ["f"]})
    s.randomize_block_order("outer", {"ABC": ["a", "b", "c"], "D": ["d"]})
    s.randomize_block_order("middle", {"AB": ["a", "b"], "C": ["c"]})
    path = tmp_path / "survey.ep"
    s.git.save(path, sync_coop=False)
    result = CliRunner().invoke(app, ["surveys", "show", str(path)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["block_order_parents"] == {
        "inner": {"parent_order": "middle", "parent_block": "AB"},
        "middle": {"parent_order": "outer", "parent_block": "ABC"},
    }


def test_cli_build_and_replay_nested_block_samples(tmp_path):
    path = tmp_path / "survey.ep"
    questionnaire("intro", "a", "b", "c", "d", "e", "finish").git.save(path, sync_coop=False)
    runner = CliRunner()
    for name, blocks in [
        ("sections", {"products": ["a", "b", "c"], "other": ["d"], "final": ["e"]}),
        ("items", {"A": ["a"], "B": ["b"], "C": ["c"]}),
    ]:
        result = runner.invoke(app, [
            "surveys", "set-block-order", str(path), "--name", name,
            "--blocks", json.dumps(blocks), "--sample-size", "2",
        ])
        assert result.exit_code == 0, result.output
        stored = json.loads(result.output)["data"]["question_order"]["block_order"][-1]
        assert stored["name"] == name and stored["sample_size"] == 2

    parents = {"items": {"parent_order": "sections", "parent_block": "products"}}
    assert json.loads(result.output)["data"]["block_order_parents"] == parents
    shown = runner.invoke(app, ["surveys", "show", str(path)])
    assert json.loads(shown.output)["data"]["block_order_parents"] == parents

    cases = [
        {"name": "nested", "block_order": {"sections": ["other", "products"], "items": ["C", "A"]},
         "expected_path": ["intro", "d", "c", "a", "finish"]},
        {"name": "omitted", "block_order": {"sections": ["other", "final"]},
         "expected_path": ["intro", "d", "e", "finish"]},
        {"name": "written", "question_order": ["intro", "d", "e", "finish"],
         "expected_path": ["intro", "d", "e", "finish"]},
    ]
    def replay():
        source = tmp_path / "paths.json"
        source.write_text(json.dumps({"cases": cases}))
        return runner.invoke(app, ["surveys", "check-paths", str(path), "--cases", str(source)])

    result = replay()
    assert result.exit_code == 0, result.output
    checked = json.loads(result.output)["data"]["cases"]
    assert len(checked) == 3
    assert all(row["block_order"] == {"sections": ["other", "final"]} for row in checked[1:])
    cases[1]["block_order"]["items"] = ["B", "A"]
    assert replay().exit_code == 2


@pytest.mark.parametrize("args", [
    ["--sample-size", "0"], ["--sample-size", "3"],
    ["--sample-size", "1", "--allowed-orders", '[["A","B"]]'],
    ["--sample-size", "1", "--clear"],
])
def test_invalid_block_sample_leaves_saved_survey_intact(tmp_path, args):
    path = tmp_path / "survey.ep"
    questionnaire(*NAMES).git.save(path, sync_coop=False)
    runner = CliRunner()
    result = runner.invoke(app, [
        "surveys", "set-block-order", str(path), "--name", "rows",
        "--blocks", json.dumps(BLOCKS), *args,
    ])
    assert result.exit_code != 0
    assert "block_order" not in Survey.git.load(path, sync_coop=False).question_order
