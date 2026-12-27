"""Objects pushed without an alias get a readable one."""

import re

import pytest

from edsl.coop.coop import Coop
from edsl.coop.suggested_alias import MAX_LENGTH, suggested_alias

SUFFIX = "-[0-9a-f]{8}"


@pytest.mark.parametrize("name, alias", [
    ("Bakery NPS", "bakery-nps"),
    ("bakery_nps", "bakery-nps"),
    ("Star Trek: The Original Series Quiz", "star-trek-the-original-series-quiz"),
    ("What's your café?", "whats-your-cafe"),
    ("x" * 80, "x" * MAX_LENGTH),
])
def test_alias_from_name(name, alias):
    suggested = suggested_alias(name)
    assert re.fullmatch(alias + SUFFIX, suggested)
    Coop(api_key="key")._validate_alias(suggested)


@pytest.mark.parametrize("name", ["New survey", "survey", "", None, "???", "コーヒー survey 2"])
def test_no_alias_without_a_usable_name(name):
    assert suggested_alias(name) is None


def test_long_names_end_at_a_word():
    words = suggested_alias("customer satisfaction " * 6).rpartition("-")[0]
    assert len(words) <= MAX_LENGTH and words.endswith(("customer", "satisfaction"))


def test_alias_cannot_be_guessed_from_the_name():
    assert suggested_alias("Star Trek quiz") != suggested_alias("Star Trek quiz")


@pytest.mark.parametrize("given, sent", [(None, "bakery-nps" + SUFFIX), ("mine", "mine")])
def test_human_survey_is_named_after_its_title(monkeypatch, given, sent):
    from edsl import Survey

    class Stop(Exception):
        pass

    def push(self, **kwargs):
        assert re.fullmatch(sent, kwargs["alias"])
        raise Stop

    monkeypatch.setattr(Coop, "push", push)
    with pytest.raises(Stop):
        Coop(api_key="key").create_human_survey(
            Survey.example(), human_survey_name="Bakery NPS", survey_alias=given)
