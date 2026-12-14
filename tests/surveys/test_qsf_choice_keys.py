from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.base import EndOfSurvey
from tests.surveys.test_qsf_text_piping import field_label_source


def keyed_survey():
    data = field_label_source(values=("red", "green"))
    raw, blocks, _ = data["SurveyElements"]
    raw["Payload"]["Choices"]["9"] = {"Display": "Neither"}
    raw["Payload"]["ChoiceOrder"].append("9")
    raw["Payload"]["Randomization"] = {
        "Type": "Advanced", "EvenPresentation": False,
        "Advanced": {
            "FixedOrder": ["{~Randomized~}", "{~Randomized~}", "9"],
            "RandomizeAll": ["7", "2"], "RandomSubSet": [], "Undisplayed": [],
        },
    }
    block = blocks["Payload"][0]["BlockElements"]
    block[0]["SkipLogic"] = [{
        "Condition": "Selected", "ChoiceLocator": "q://QIDpick/SelectableChoice/7",
        "SkipToDestination": "ENDOFSURVEY",
    }]
    block.extend([{"Type": "Page Break"}, {"Type": "Question", "QuestionID": "QIDmore"}])
    data["SurveyElements"].insert(1, {
        "Element": "SQ", "PrimaryAttribute": "QIDmore",
        "Payload": {"QuestionID": "QIDmore", "QuestionType": "TE", "Selector": "SL",
                    "DataExportTag": "more", "QuestionText": "Why ${q://QIDpick/ChoiceGroup/SelectedChoices}?"},
    })
    return data


def test_shuffled_labels_keep_their_own_skip_and_selected_text_after_reload(tmp_path):
    report = import_qsf(keyed_survey())
    assert not report.diagnostics
    report.survey.git.save(tmp_path / "keys.ep", sync_coop=False)
    survey = Survey.git.load(tmp_path / "keys.ep", sync_coop=False)
    assert survey.options_to_pin == {"pick": ["choice_9"]}
    field = report.assignments[0]["fields"]["color"]
    context = {field: {"answer": "green"}}
    seen = set()
    for seed in range(20):
        q = survey["pick"].draw(random_seed=seed, pin_options=["choice_9"]).render(context)
        assert q.option_labels == {"choice_7": "green", "choice_2": "green", "choice_9": "Neither"}
        seen.add(tuple(q.question_options))
    assert seen == {("choice_7", "choice_2", "choice_9"), ("choice_2", "choice_7", "choice_9")}
    assert survey.next_question("pick", {"pick": "choice_7"}) == EndOfSurvey
    assert survey.next_question("pick", {"pick": "choice_2"}).question_name == "more"
    for key, label in [("choice_2", "green"), ("choice_7", "{{ literal }}"), ("choice_9", "Neither"), ("", "")]:
        prior = {field: {"answer": "{{ literal }}"}, "pick": {"answer": key}, "literal": "wrong"}
        assert survey["more"].render(prior).question_text == f"Why {label}?"


def test_hidden_field_pipes_and_encoded_templates_are_left_for_review():
    for label in ('<span title="${e://Field/color}">green</span>',
                  '&#123;&#123;danger}} ${e://Field/color}', '${e://Field/missing}'):
        data = keyed_survey()
        data["SurveyElements"][0]["Payload"]["Choices"]["7"]["Display"] = label
        report = import_qsf(data)
        assert not any(plan["kind"] == "choice_keys" for plan in report.assignments)
        assert any(d.source_id == "QIDpick" and d.feature in ("Template", "PipedText")
                   for d in report.diagnostics)
