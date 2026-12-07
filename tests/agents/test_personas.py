"""Persona spellings of respondent and panel workflows from the Agent suites."""

from edsl import Persona, PersonaList


def test_persona_combination_and_serialization():
    person = Persona(name="Peter", traits={"age": 10}) + Persona(
        traits={"hair": "brown"}
    )
    assert isinstance(person, Persona)
    assert person.name == "Peter"
    assert person.traits == {"age": 10, "hair": "brown"}
    assert Persona.from_dict(person.to_dict()) == person


def test_persona_list_filter_select_and_sample():
    panel = PersonaList(
        [
            Persona(age=30, job="Engineer"),
            Persona(age=40, job="Teacher"),
            Persona(age=25, job="Doctor"),
        ]
    )
    selected = panel.filter("age > 30").select("job")
    assert isinstance(selected, PersonaList)
    assert selected[0].traits == {"job": "Teacher"}
    sample = panel.sample(2, seed="test_seed")
    assert isinstance(sample, PersonaList)
    assert len(sample) == 2
    assert all(person in panel for person in sample)


def test_persona_list_csv_and_jsonl_roundtrip(tmp_path):
    csv = tmp_path / "people.csv"
    csv.write_text("name,job\nPerson1,Engineer\nPerson2,Teacher\n")
    panel = PersonaList.from_source(
        "csv",
        str(csv),
        name_field="name",
        instructions="Answer carefully",
        codebook={"job": "Current occupation"},
    )
    restored = PersonaList.from_jsonl(panel.to_jsonl())
    assert restored == panel
    assert [person.name for person in restored] == ["Person1", "Person2"]
    for person in restored:
        assert isinstance(person, Persona)
        assert person.instruction == "Answer carefully"
        assert person.codebook == {"job": "Current occupation"}
