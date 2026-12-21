"""Agent templates may read the codebook, and only read it.

The template sandbox allows read-only dict methods (items, keys, values, get,
copy) only on an exact ``dict``. An agent's codebook is a ``Codebook`` (a dict
subclass), so ``codebook.items()`` used to be refused, which broke every
question of agents using Coopr's Builder default template. Templates now get a
plain copy of the codebook; everything else the sandbox refuses stays refused.
"""

import pytest
from jinja2.exceptions import SecurityError

from edsl import Agent, Model, QuestionFreeText, Survey
from edsl.agents.descriptors import Codebook

# Coopr Builder's default traits presentation template.
BUILDER_DEFAULT = """## Traits
{% for key, value in traits.items() %}
- {{ key }}: {{ value }}
{% endfor %}

## Codebook Definitions
{% for key, value in codebook.items() %}
- {{ key }}: {{ value }}
{% endfor %}"""

CODEBOOK = {"beard_length": "Lunghezza della barba", "age": "Age in years"}


def agent(template, codebook=CODEBOOK):
    return Agent(
        traits={"age": 34, "beard_length": "media"},
        codebook=codebook,
        traits_presentation_template=template,
    )


def lines(text):
    return [line for line in text.splitlines() if line.strip()]


def test_builder_default_template_renders():
    text = agent(BUILDER_DEFAULT).prompt().text
    assert "- beard_length: Lunghezza della barba" in lines(text)
    assert "- age: Age in years" in lines(text)
    assert "- beard_length: media" in lines(text)


def test_empty_codebook_renders():
    text = agent(BUILDER_DEFAULT, codebook={}).prompt().text
    assert lines(text)[-1] == "## Codebook Definitions"


def test_job_prompts_render_the_codebook():
    # The path a job takes, not only Agent.prompt().
    job = (
        Survey([QuestionFreeText(question_name="q", question_text="Hi?")])
        .by(agent(BUILDER_DEFAULT))
        .by(Model("test"))
    )
    system_prompt = str(job.prompts().to_dicts()[0]["system_prompt"])
    assert "beard_length: Lunghezza della barba" in system_prompt


@pytest.mark.parametrize(
    "expression, expected",
    [
        ("{{ codebook['age'] }}", "Age in years"),
        ("{{ codebook.get('age') }}", "Age in years"),
        ("{{ codebook.keys() | sort | join(',') }}", "age,beard_length"),
        ("{{ codebook.values() | sort | first }}", "Age in years"),
        ("{{ codebook.copy()['age'] }}", "Age in years"),
        ("{% for k, v in codebook | dictsort %}{{ k }};{% endfor %}", "age;beard_length;"),
    ],
)
def test_read_only_access_is_allowed(expression, expected):
    assert agent(expression).prompt().text == expected


@pytest.mark.parametrize(
    "expression",
    [
        # Mutating dict methods are not on the read-only allowlist.
        "{{ codebook.update({'age': 'x'}) }}",
        "{{ codebook.pop('age') }}",
        "{{ codebook.popitem() }}",
        "{{ codebook.clear() }}",
        "{{ codebook.setdefault('new', 'x') }}",
        "{{ codebook.__setitem__('age', 'x') }}",
        "{{ codebook.copy().update({'age': 'x'}) }}",
        # No way back to Python internals.
        "{{ codebook.__class__.__mro__ }}",
        "{{ codebook.__init__.__globals__ }}",
        "{{ codebook.fromkeys(['a']) }}",
    ],
)
def test_sandbox_still_refuses(expression):
    a = agent(expression)
    with pytest.raises(SecurityError):
        a.prompt()
    # Whatever the template tried, the agent's own codebook is untouched.
    assert isinstance(a.codebook, Codebook)
    assert dict(a.codebook) == CODEBOOK


@pytest.mark.parametrize("attribute", ["__class__", "items.__self__"])
def test_private_attributes_stay_hidden(attribute):
    # The sandbox hides private attributes; EDSL leaves the placeholder text,
    # exactly as it does for `traits`. Nothing about the object is revealed.
    expression = "{{ codebook.%s }}" % attribute
    text = agent(expression).prompt().text
    assert text == "{{ %s }}" % attribute.split(".")[-1]
    assert "dict" not in text and "Codebook" not in text


def test_template_gets_a_copy_not_the_agents_codebook():
    a = agent("{{ codebook.items() | list | length }}")
    assert a.prompt().text == "2"
    assert isinstance(a.codebook, Codebook)
    assert dict(a.codebook) == CODEBOOK
