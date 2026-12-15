"""Keep rating counts independent of stale slider bounds."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest
from pydantic import ValidationError

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import NumericalFormatSliderSchema
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_native_randomization import instrument


def stars(**config):
    data = instrument([("quality", "after")])
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="Slider", Selector="STAR",
        Choices={"7": {"Display": "Price"}, "3": {"Display": "Delivery"}},
        ChoiceOrder=[3, 7],
        Configuration={"StarType": "discrete", "StarCount": 5, "ShowValue": False, **config},
    )
    return data


@pytest.mark.parametrize("config", [{}, {"CSSliderMin": 0, "CSSliderMax": 100, "GridLines": 10}])
def test_whole_stars_round_trip_in_source_order(config):
    data = stars(**config)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.question_names == ["quality_3", "quality_7", "after"]
    for name, label in [("quality_3", "Delivery"), ("quality_7", "Price")]:
        item = survey[name]
        assert label in item.question_text
        assert (item.min_value, item.max_value, item.max_decimal_places) == (0, 5, 0)
        model = item.create_response_model()
        for value in [0, 1, 5]:
            assert model(answer=value).answer == value
        for value in [-1, 1.5, 6]:
            with pytest.raises((ValidationError, QuestionAnswerValidationError)):
                model(answer=value)
        settings = report.humanize_schema["questions"][name]
        fmt = NumericalFormatSliderSchema.model_validate(settings["format"])
        assert fmt.appearance == "stars" and fmt.default_value is None
        assert settings["optional"] and not fmt.show_value


@pytest.mark.parametrize("cfg", [
    {"StarType": "continuous"}, {"StarType": "half"}, {"StarCount": 0},
    {"StarCount": 2.5}, {"StarCount": True}, {"CustomStart": True},
])
def test_unresolved_stars_cannot_fall_back_to_a_horizontal_slider(cfg):
    report = import_qsf(stars(CSSliderMin=0, CSSliderMax=100, **cfg))
    assert any(d.feature == "Slider" for d in report.diagnostics)
    assert not report.slider_settings
    assert report.survey.question_names == ["after"]


@pytest.mark.parametrize("bad", [
    {"min": 1}, {"max": 1.5}, {"step": .5}, {"max": 101},
    {"initial_position": 1}, {"grid_intervals": 5}, {"keyboard_start": "midpoint"},
])
def test_star_schema_rejects_incompatible_controls(bad):
    with pytest.raises(ValidationError):
        NumericalFormatSliderSchema(appearance="stars", **bad)


def test_cli_star_guide_and_counts(tmp_path):
    src = tmp_path / "rating.qsf"
    src.write_text(json.dumps(stars(StarCount=11)))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--strict", "--output", str(tmp_path / "rating.ep"),
    ])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["star_ratings"] == {"quality_3": 11, "quality_7": 11}
    guide = CliRunner().invoke(app, data["star_rating_guide"].split()[1:])
    assert guide.exit_code == 0 and "max_decimal_places=0" in guide.output
