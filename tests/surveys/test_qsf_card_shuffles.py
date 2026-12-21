"""An experiment can shuffle its treatments independently of each card pool."""

from copy import deepcopy
import json

from PIL import Image
import pytest

from edsl import FileStore, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_group_rank import write_in_deck
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.test_cli_qsf import invoke


def decks():
    data = instrument([["first"], ["second"], ["third"]])
    root = data["SurveyElements"][-1]["Payload"]
    root["Flow"] = [randomizer(root["Flow"], SubSet=1, EvenPresentation=True)]
    for i, item in enumerate(data["SurveyElements"][:3]):
        selected = str(1 if i else 2)
        item["Payload"].update(
            QuestionType="PGR", Selector="DragAndDrop", SubSelector="Columns",
            Groups=["Pick"], NumberOfGroups=1,
            Configuration=dict(Stack=False, StackItemsInGroups=False),
            Choices={k: dict(Display="", Image=dict(ImageLocation="IM_" + ref))
                     for k, ref in zip(["9", "7", "1"], ["A", "A", "B"])},
            ChoiceOrder=[9, 7, 1],
            Validation=dict(Settings=dict(Type="ChoiceRange", ForceResponse="ON",
                                          MinChoices=selected, MaxChoices=selected)),
            Randomization=dict(Type="Advanced" if i == 0 else "All", Advanced=None),
        )
    return data


@pytest.fixture
def pictures(tmp_path):
    files = {}
    for name, color in [("IM_A", "red"), ("IM_B", "blue")]:
        path = tmp_path / (name + ".png")
        Image.new("RGB", (2, 3), color).save(path)
        files[name] = FileStore(str(path))
    return files


def test_shuffled_cards_are_separate_from_allocation_and_explicit_decisions(pictures):
    data = decks()
    original = deepcopy(data)
    options = dict(allocation_scope="experiment", graphics=pictures)
    report = import_qsf(data, **options)
    assert report.inferred_card_shuffles == {
        "QIDfirst": dict(flow_id="FL_order", witnesses=["QIDsecond", "QIDthird"],
                         choice_ids=["9", "7", "1"], randomization={"Type": "All"})
    }
    assert data == original
    assert not import_qsf(data, graphics=pictures).inferred_card_shuffles
    assert report.choice_layouts["QIDfirst"]["randomization"] is None
    assert any(d.feature == "InferredCardShuffle" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert set(survey.questions_to_randomize) == {"first", "second", "third"}
    assert report.assignments[0]["kind"] == "balanced_allocation"
    for kind in ["None", "All"]:
        supplied = dict(report.choice_layouts["QIDfirst"], randomization={"Type": kind})
        accepted = import_qsf(data, choice_layouts={"QIDfirst": supplied}, **options)
        assert accepted.source == report.source
        assert not accepted.inferred_card_shuffles
        assert ("first" in accepted.survey.questions_to_randomize) == (kind == "All")
        assert set(accepted.group_ranks) == set(report.group_ranks)
    cards = report.group_ranks["first"]
    answer = {"Pick": ["card_7", "card_9"]}
    groups, ranks = cards.encode(answer, group_base=1)
    assert groups == {"7": "1", "9": "1", "1": ""}
    assert ranks == {"7": "1", "9": "2", "1": ""}
    assert cards.decode(groups, ranks, group_base=1) == answer
    with pytest.raises(ValueError):
        cards.decode(groups, ranks)
    with pytest.raises(ValueError):
        cards.decode(dict(groups, **{"7": "0"}), ranks, group_base=1)


def test_shuffle_cli_warning_and_strict_mode(tmp_path, pictures):
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(decks()))
    args = ["--allocation-scope", "experiment"]
    for key in pictures:
        args.extend(["--graphic", key, str(tmp_path / (key + ".png"))])
    dest = tmp_path / "draft.json"
    result, receipt = invoke(path, dest, *args)
    assert result.exit_code == 0, result.output
    assert any(w["code"] == "QSF_INFERRED_CARD_SHUFFLE" for w in receipt["warnings"])
    info = receipt["data"]["inferred_card_shuffles"]
    assert info["QIDfirst"]["choice_ids"] == ["9", "7", "1"]
    assert json.loads((tmp_path / "draft.json.qsf-report.json").read_text())["inferred_card_shuffles"] == info
    out = tmp_path / "strict.ep"
    result, _ = invoke(path, out, *args, "--strict")
    assert result.exit_code and not out.exists()


@pytest.mark.parametrize("change", [
    "few", "reused", "different_group", "different_force", "subset", "fixed", "script",
    "caption", "preassigned", "conditional", "unbalanced", "text", "two_missing", "extra_page",
    "hidden_pool", "reversal", "open_range", "stack", "visibility", "long",
])
def test_no_guess_for_other_shapes(change, pictures):
    data = decks()
    first, second = [item["Payload"] for item in data["SurveyElements"][:2]]
    draw, = data["SurveyElements"][-1]["Payload"]["Flow"]
    if change == "stack":
        second["Configuration"]["Stack"] = True
    if change == "visibility":
        data["SurveyElements"][-2]["Payload"][1]["Options"] = {"BlockVisibility": "Hidden"}
    if change == "long":
        first["Validation"]["Settings"].update(MinChoices="1"*5000, MaxChoices="1"*5000)
    if change == "few":
        draw["Flow"].pop()
    if change == "reused":
        draw["Flow"][2]["ID"] = "BL_1"
    if change == "different_group":
        second["Groups"] = ["Other"]
    if change == "different_force":
        second["Validation"]["Settings"]["ForceResponse"] = "OFF"
    if change == "subset":
        draw["SubSet"] = 2
    if change == "fixed":
        second["Randomization"] = {"Type": "None"}
    if change == "script":
        second["QuestionJS"] = "custom()"
    if change == "caption":
        second["Choices"]["7"]["Display"] = "Other"
    if change == "preassigned":
        second["DefaultChoices"] = {"7": {"Group": "0", "Rank": "1"}}
    if change == "conditional":
        second["DisplayLogic"] = {"Type": "BooleanExpression"}
    if change == "unbalanced":
        draw["EvenPresentation"] = False
    if change == "text":
        first["Choices"]["7"] = {"Display": "None"}
    if change == "two_missing":
        second["Randomization"] = {"Type": "Advanced"}
    if change == "extra_page":
        data["SurveyElements"][-2]["Payload"][0]["BlockElements"].append({"Type": "Page Break"})
    if change == "hidden_pool":
        first["Randomization"]["Advanced"] = {"Undisplayed": ["7"]}
    if change == "reversal":
        first["Randomization"]["ConsistentScaleReversal"] = True
    if change == "open_range":
        first["Validation"]["Settings"]["MaxChoices"] = "3"
    report = import_qsf(data, graphics=pictures, allocation_scope="experiment")
    assert not report.inferred_card_shuffles
    assert "first" not in (report.survey.questions_to_randomize or [])


def test_explicit_group_base_preserves_details_and_blanks():
    mapping = import_qsf(write_in_deck()[0]).group_ranks["consent"]
    answer = {"A": ["Blue"], "B": ["Red", "Other:: Oak"]}
    groups, ranks, text = mapping.encode_with_text(answer, group_base=1)
    assert groups == {"9": "2", "7": "2", "2": "1"}
    assert mapping.decode(groups, ranks, text_cells=text, group_base=1) == answer
    for invalid in (True, -1, 2, 1.0, "1"):
        with pytest.raises(ValueError, match="group_base"):
            mapping.decode(groups, ranks, group_base=invalid)
        with pytest.raises(ValueError, match="group_base"):
            mapping.encode(None, group_base=invalid)
