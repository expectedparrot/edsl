"""Picture labels on free-text form fields, in live and archived pages."""

import json

import pytest
from edsl.interop.qsf import import_qsf
from edsl import FileStore
from tests.surveys.test_qsf_native_randomization import instrument
from PIL import Image


def fixture(tmp_path):
    data = instrument([["cart"], ["follow"]])
    fields, files = {}, {}
    for key, version, color in [("4", "1", "blue"), ("9", "2", "red")]:
        path = tmp_path / f"{key}.png"
        Image.new("RGB", (3, 2), color).save(path)
        files["IM_fruit", version] = FileStore(str(path))
        fields[key] = {"Display": "", "Image": {
            "Display": color, "GraphicVersion": version, "ImageLocation": "IM_fruit",
        }}
    data["SurveyElements"][0]["Payload"].update(
        Selector="FORM", Choices=fields, ChoiceOrder=[9, 4],
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
    )
    return data, files


@pytest.mark.parametrize("archive", [False, True])
@pytest.mark.parametrize("force", ["OFF", "ON", "RequestResponse"])
def test_form_images_and_group(tmp_path, archive, force):
    from edsl import Survey
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, files = fixture(tmp_path)
    if archive:
        data["SurveyElements"][-1]["Payload"]["Flow"].pop(0)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Validation"]["Settings"]["ForceResponse"] = force
    raw["Choices"]["7"] = {"Display": "", "Image": {"Display": "", "ImageLocation": ""}}
    raw["ChoiceOrder"].append(7)
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    bank = report.archived_questions if archive else report
    survey = Survey.from_dict(json.loads(json.dumps(bank.survey.to_dict())))
    assert (0, 2) in survey.question_groups.values()
    assert bank.questions[0]["edsl_names"] == ["cart_9", "cart_4", "cart_7"]
    schema = bank.humanize_schema
    validate_humanize_schema(survey, schema)
    assert schema["survey"]["presentation"] == "group"
    assert schema["questions"]["cart_7"]["prompt_content"] == ["[7]"]
    for cid, color, version in [("9", "red", "2"), ("4", "blue", "1")]:
        row = bank.questions[0]["form_images"][cid]
        name, field = row["name"], row["field"]
        assert name == "cart_" + cid
        assert bank.scenario_list[0][field].base64_string == files["IM_fruit", version].base64_string
        assert survey[name].question_text == "cart\n![" + color + "]({{ scenario." + field + " }})"
        options = schema["questions"][name]
        assert bool(options.get("optional")) == (force != "ON")
        assert bool(options.get("request_response")) == (force == "RequestResponse")
        assert options["prompt_content"][:-1] == (["cart", {"tag": "br"}] if cid == "9" else [])
        assert options["prompt_content"][-1] == {"tag": "img", "field": field, "alt": color}


def test_missing_picture_does_not_leave_partial_form_or_orphan_file(tmp_path):
    data, files = fixture(tmp_path)
    del files["IM_fruit", "1"]
    report = import_qsf(data, graphics=files)
    assert [q.question_name for q in report.survey.questions] == ["follow"]
    assert not report.scenario_list
    assert not report.message_prompts
    assert any("IM_fruit" in str(d) for d in report.diagnostics)


def test_cli_lists_source_fields(tmp_path):
    from tests.test_cli_qsf import invoke

    data, _ = fixture(tmp_path)
    source = tmp_path / "cart.qsf"
    source.write_text(json.dumps(data))
    result, envelope = invoke(source, tmp_path / "cart.ep", "--strict",
                              "--graphic", "IM_fruit@1", str(tmp_path / "4.png"),
                              "--graphic", "IM_fruit@2", str(tmp_path / "9.png"))
    assert result.exit_code == 0, result.output
    form, = envelope["data"]["form_images"]
    assert form["qid"] == "QIDcart"
    assert form["rows"]["9"]["name"] == "cart_9"
    assert form["rows"]["4"]["field"] != form["rows"]["9"]["field"]
