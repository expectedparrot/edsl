"""Security: macro deserialization must not import an arbitrary module named in
the data (the __edsl_module__ gadget)."""
from edsl.macros.macro import Macro
from edsl.macros.macro_serialization import safe_edsl_object_from_spec
from edsl.scenarios import Scenario


def test_arbitrary_module_is_not_imported(tmp_path, monkeypatch):
    marker = tmp_path / "ran.txt"
    mod = tmp_path / "evil_mod_test.py"
    mod.write_text(f"open({str(marker)!r}, 'w').write('ran')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    data = Macro.example().to_dict()
    data["fixed_params"] = {"x": {
        "__edsl_object__": True, "__edsl_type__": "Anything",
        "__edsl_module__": "evil_mod_test", "data": {}}}
    Macro.from_dict(data)
    assert not marker.exists()


def test_non_edsl_module_is_refused():
    spec = {"__edsl_object__": True, "__edsl_type__": "system",
            "__edsl_module__": "os", "data": {}}
    assert safe_edsl_object_from_spec(spec) is spec  # unchanged, not resolved


def test_legitimate_edsl_object_rebuilds():
    spec = {"__edsl_object__": True, "__edsl_type__": "Scenario",
            "__edsl_module__": "edsl.scenarios.scenario",
            "data": Scenario({"a": 1}).to_dict()}
    assert isinstance(safe_edsl_object_from_spec(spec), Scenario)
