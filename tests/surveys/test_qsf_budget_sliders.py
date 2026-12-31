"""A thumb starts at an amount without committing a budget answer."""

import json
from pathlib import Path
import shlex

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def source():
    data = instrument([["spending", "finish"]])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="CS", Selector="HSLIDER", QuestionText="Allocate 100",
        Choices={"2": {"Display": "B"}, "7": {"Display": "A"}},
        ChoiceOrder=[7, 2],
        Configuration=dict(CSSliderMin=0, CSSliderMax=100, NumDecimals="0", ShowValue=True,
                           CustomStart=True, SliderStartPositions={"2": 0.335, "7": 0.331}),
        Validation={"Settings": {"Type": "ChoicesTotal", "ChoiceTotal": "100", "EnforceRange": None}},
    )
    return data, raw


def test_slider_cli_and_reload(tmp_path):
    data, _ = source()
    report = import_qsf(data)
    saved = Survey.from_dict(report.survey.to_dict())
    assert saved["spending"].budget_sum == 100
    validate_humanize_schema(saved, report.humanize_schema)
    assert report.humanize_schema["questions"]["spending"] == {
        "budget_slider_positions": {"A": 33, "B": 34}, "optional": True,
    }
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    reply, payload = invoke(path, tmp_path / "spend.ep")
    assert reply.exit_code == 0, reply.output
    record, = payload["data"]["budget_sliders"]
    assert record["budget_sliders"] == {
        "7": {"option": "A", "position": 33}, "2": {"option": "B", "position": 34},
    }
    assert "matrix-budgets" in payload["data"]["budget_guide"]


@pytest.mark.parametrize("positions", [{"A": 0}, {"A": 0, "B": 2.2}, {"A": 1, "B": 101},
                                       {"A": True, "B": 100}, {"A": 10, "B": -1}])
def test_slider_schema_requires_whole_positions_per_option(positions):
    data, _ = source()
    report = import_qsf(data)
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(report.survey, {"questions": {"spending": {"budget_slider_positions": positions}}})


@pytest.mark.parametrize("bad", [{"CSSliderMin": 1}, {"CSSliderMax": 80}, {"NumDecimals": 1},
                                 {"SliderStartPositions": {"2": 0.1}}, {"SliderStartPositions": {"2": 1.2, "7": 0}}])
def test_null_range_does_not_mask_bad_slider_config(bad):
    data, raw = source()
    raw["Configuration"].update(bad)
    assert "spending" not in import_qsf(data).survey.question_names


def test_budget_sliders_from_documented_cli(tmp_path):
    text = Path("docs/en/latest/surveys.mdx").read_text().split("### Allocate a fixed total with sliders")[1]
    commands = [line for line in text.split("### ")[0].splitlines() if line.startswith("ep ")]
    assert len(commands) == 3
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for cmd in commands:
            reply = runner.invoke(app, shlex.split(cmd)[1:])
            assert reply.exit_code == 0, reply.output
        assert json.loads(Path("split.json").read_text())["questions"]["split"]["budget_slider_positions"] == {
            "A": 33, "B": 33, "C": 33,
        }
