import pytest

from edsl.surveys.qsf_parser import QSFParser


def parse_node(settings, children=()):
    node = {
        "Type": "BlockRandomizer",
        "FlowID": "FL_2",
        "Flow": list(children),
        **settings,
    }
    payload = {"Type": "Root", "Flow": [node]}
    source = {
        "SurveyEntry": {},
        "SurveyElements": [{"Element": "FL", "Payload": payload}],
    }
    parsed = QSFParser(source).parse().flow.children[0]
    assert parsed.raw == node
    assert parsed.id == "FL_2" and parsed.type == "randomizer"
    return parsed


@pytest.mark.parametrize(
    "settings,count,evenly",
    [
        ({"SubSet": 1}, 1, False),
        ({"SubSet": "0", "EvenPresentation": False}, 0, False),
        ({"SubSet": "2", "EvenPresentation": "false"}, 2, False),
        ({"Type": "Randomizer", "Count": "3", "EvenPresentation": True}, 3, True),
        ({"Type": "Randomizer", "Count": 1, "EvenPresentation": "true"}, 1, True),
        ({"EvenPresentation": "unrecognized"}, None, None),
        ({"SubSet": -1, "EvenPresentation": 0}, None, False),
        ({"SubSet": True, "EvenPresentation": 1}, None, True),
    ],
)
def test_randomizer_settings(settings, count, evenly):
    node = parse_node(settings)
    assert node.randomizer.present == count
    assert node.randomizer.evenly is evenly


def test_nested_randomizers_preserve_alternatives_and_joint_field_writes():
    fields = [{"Field": "arm", "Value": "A"}, {"Field": "stimulus", "Value": "blue"}]
    writes = {"Type": "EmbeddedData", "FlowID": "FL_4", "EmbeddedData": fields}
    block = {"Type": "Block", "FlowID": "FL_5", "ID": "BL_one"}
    group = {"Type": "Group", "FlowID": "FL_3", "Flow": [writes, block]}
    nested = {
        "Type": "Randomizer",
        "Count": 2,
        "FlowID": "FL_6",
        "Flow": [block, writes],
    }
    outer = parse_node({"SubSet": 1}, [group, nested])
    assert [child.id for child in outer.children] == ["FL_3", "FL_6"]
    group_node, inner = outer.children
    assert [child.id for child in group_node.children] == ["FL_4", "FL_5"]
    assert [(f.name, f.value) for f in group_node.children[0].embedded_fields] == [
        ("arm", "A"),
        ("stimulus", "blue"),
    ]
    assert inner.randomizer.present == 2
    assert [child.id for child in inner.children] == ["FL_5", "FL_4"]
