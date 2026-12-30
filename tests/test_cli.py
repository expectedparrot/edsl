"""
Tests for the EDSL CLI (edsl/__main__.py).

Uses subprocess to invoke the CLI exactly as an agent would,
then parses stdout as JSON and checks structure.
"""

import gzip
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from click.testing import CliRunner

import edsl.__main__ as cli_module
from edsl.base.coop_accessor import UNSET
from edsl.cli_commands.models import _select_model_profile

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib


def run_cli(*args, stdin_data=None, expect_exit=0):
    """Run the EDSL CLI and return parsed JSON output."""
    cmd = [sys.executable, "-m", "edsl"] + list(args)
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        input=stdin_data,
        timeout=60,
    )
    if expect_exit is not None:
        assert result.returncode == expect_exit, (
            f"Expected exit {expect_exit}, got {result.returncode}.\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )
    if result.stdout.strip():
        return json.loads(result.stdout)
    return None


# ---------------------------------------------------------------------------
# Envelope structure
# ---------------------------------------------------------------------------

def test_missing_export_output_reports_command_help_and_output_format(tmp_path):
    source = tmp_path / "meeting draft.ep"
    source.touch()
    response = run_cli("results", "export", str(source), "--column", "agent.badge", expect_exit=2)
    assert response["status"] == "error"
    err = response["error"]
    assert err["code"] == "USAGE_ERROR"
    assert "--output" in err["message"]
    assert "CSV, JSON, JSON Lines or Excel workbook" in err["suggestion"]
    assert "'ep results export --help'" in err["suggestion"]
    assert str(source) not in err["suggestion"]
    assert "agent.badge" not in err["suggestion"]


def test_missing_export_argument_is_identified_as_an_argument():
    err = run_cli("results", "export", "--output", "answers.csv", expect_exit=2)["error"]
    assert "argument" in err["message"].lower()
    assert err["suggestion"] == "Run 'ep results export --help' for usage."


class TestEnvelope:
    """All commands should return the standard envelope."""

    def test_success_envelope_shape(self):
        out = run_cli("info")
        assert out["status"] == "ok"
        assert "data" in out
        assert "warnings" in out
        assert isinstance(out["warnings"], list)

    def test_error_envelope_shape(self):
        out = run_cli("validate", expect_exit=2)
        assert out["status"] == "error"
        assert "error" in out
        assert "code" in out["error"]
        assert "message" in out["error"]

    def test_cli_output_not_polluted_by_logging_warning(self):
        result = subprocess.run(
            [sys.executable, "-m", "edsl", "info"],
            capture_output=True,
            text=True,
            timeout=60,
        )

        assert result.returncode == 0, result.stderr
        assert "Could not set up file logging" not in result.stdout
        assert "Could not set up file logging" not in result.stderr
        out = json.loads(result.stdout)
        assert out["status"] == "ok"

    def test_info_redacts_api_key(self, monkeypatch):
        monkeypatch.setenv("EXPECTED_PARROT_API_KEY", "ep_test_secret")

        result = CliRunner().invoke(cli_module.app, ["info"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["api_key_configured"] is True
        assert out["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
        assert "ep_test_secret" not in result.output

    def test_survey_question_sampling_cli_authoring_and_inspection(self, tmp_path):
        from edsl import QuestionFreeText, Survey

        survey_path = tmp_path / "survey.ep"
        survey = Survey(
            [
                QuestionFreeText(question_name=name, question_text=f"{name}?")
                for name in ("required", "q1", "q2", "fixed")
            ]
        )
        survey.git.save(survey_path)

        configured = run_cli(
            "surveys",
            "set-question-sampling",
            str(survey_path),
            "--eligible-question",
            "required",
            "--eligible-question",
            "q1",
            "--eligible-question",
            "q2",
            "--sample-size",
            "2",
            "--required-question",
            "required",
        )
        assert configured["status"] == "ok"
        shown = run_cli("surveys", "show", str(survey_path))
        assert shown["data"]["question_sampling"]["sample_size"] == 2
        assert run_cli("validate", "--file", str(survey_path))["status"] == "ok"
        assert Survey.git.load(survey_path).question_sampling["required_questions"] == [
            "required"
        ]


    def test_survey_question_order_block_cli_authoring_and_inspection(self, tmp_path):
        from edsl import QuestionFreeText, Survey

        survey_path = tmp_path / "survey.ep"
        survey = Survey(
            [
                QuestionFreeText(question_name=name, question_text=f"{name}?")
                for name in ("trust", "fairness", "satisfaction")
            ]
        )
        survey.git.save(survey_path)

        edited = run_cli(
            "surveys",
            "add-question-order-block",
            str(survey_path),
            "--name",
            "attitudes",
            "--question",
            "trust",
            "--question",
            "fairness",
            "--question",
            "satisfaction",
        )
        assert edited["status"] == "ok"
        shown = run_cli("surveys", "show", str(survey_path))
        assert shown["status"] == "ok"
        assert shown["data"]["question_order"]["blocks"][0]["name"] == "attitudes"
        validated = run_cli("validate", "--file", str(survey_path))
        assert validated["status"] == "ok"
        assert (
            Survey.git.load(survey_path).question_order["blocks"][0]["name"]
            == "attitudes"
        )


class TestCliModuleBoundaries:
    def test_command_modules_import_independently(self):
        modules = [
            "account",
            "agents",
            "auth",
            "humanize",
            "inspect",
            "jobs",
            "models",
            "objects",
            "open",
            "packages",
            "profiles",
            "results",
            "run",
            "run_manifest",
            "schema",
            "scenarios",
            "validate",
        ]

        for module_name in modules:
            module = importlib.import_module(f"edsl.cli_commands.{module_name}")
            assert callable(module.register)

    def test_top_level_help_exposes_registered_commands(self):
        result = CliRunner().invoke(cli_module.app, ["--help"])

        assert result.exit_code == 0, result.output
        for command in [
            "auth",
            "agents",
            "balance",
            "check",
            "clone",
            "credits",
            "humanize",
            "info",
            "inspect",
            "jobs",
            "metadata",
            "models",
            "objects",
            "open",
            "unpack",
            "unzip",
            "profile",
            "profiles",
            "pull",
            "push",
            "results",
            "run",
            "schema",
            "scenarios",
            "search",
            "settings",
            "share",
            "shared",
            "transfer",
            "unshare",
            "update-metadata",
            "validate",
        ]:
            assert command in result.output

    @pytest.mark.parametrize(
        "command",
        [
            ["schema", "--help"],
            ["results", "--help"],
            ["jobs", "--help"],
            ["agents", "--help"],
            ["scenarios", "--help"],
            ["surveys", "--help"],
            ["costs", "--help"],
            ["humanize", "--help"],
            ["humanize", "schema", "--help"],
            ["humanize", "schema", "create", "--help"],
            ["humanize", "schema", "set", "--help"],
            ["credits", "--help"],
            ["run", "--help"],
            ["run-manifest", "--help"],
            ["inspect", "--help"],
            ["unpack", "--help"],
            ["unzip", "--help"],
            ["schema", "show", "--help"],
            ["results", "select", "--help"],
            ["results", "export", "--help"],
            ["results", "review", "--help"],
            ["jobs", "build", "--help"],
            ["models", "--help"],
            ["models", "create", "--help"],
            ["scenarios", "create", "--help"],
        ],
    )
    def test_common_help_includes_examples(self, command):
        result = CliRunner().invoke(cli_module.app, command)

        assert result.exit_code == 0, result.output
        assert "Examples:" in result.output


class TestProfilesCli:
    class FakeResponse:
        headers = {}

        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    class FakeCoop:
        def __init__(self, api_key=None, url=None):
            self.api_key = api_key
            self.url = (url or "https://www.expectedparrot.com").rstrip("/")
            if "chick.expectedparrot" in self.url:
                self.api_url = "https://chickapi.expectedparrot.com"
            else:
                self.api_url = "https://api.expectedparrot.com"

        def _send_server_request(self, uri, method, timeout=None):
            assert uri == "api/v0/users/profile"
            assert method == "GET"
            assert timeout == 10.0
            return TestProfilesCli.FakeResponse(
                {"username": "alice", "email": "alice@example.com"}
            )

        def _resolve_server_response(self, response, check_api_key=True):
            assert check_api_key is False

    def test_profiles_group_lists_commands(self):
        result = CliRunner().invoke(cli_module.app, ["profiles"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["commands"] == [
            "list",
            "current",
            "show",
            "create",
            "update",
            "set",
            "check",
        ]

    def test_create_show_list_and_set_chick_profile(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            create = runner.invoke(
                cli_module.app,
                [
                    "profiles",
                    "create",
                    "chick",
                    "--url",
                    "https://chick.expectedparrot.com/",
                    "--api-key-env",
                    "CHICK_EXPECTED_PARROT_API_KEY",
                ],
                env={"CHICK_EXPECTED_PARROT_API_KEY": "ep_chick_secret"},
            )

            assert create.exit_code == 0, create.output
            created = json.loads(create.output)
            assert created["data"]["config"]["EXPECTED_PARROT_URL"] == "https://chick.expectedparrot.com/"
            assert created["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "ep_chick_secret" not in create.output

            profile_path = Path(".edsl/profiles/chick.env")
            assert profile_path.exists()
            assert "EXPECTED_PARROT_API_KEY=ep_chick_secret" in profile_path.read_text()
            assert Path(".edsl/.gitignore").read_text() == "profiles/\n"

            show = runner.invoke(cli_module.app, ["profiles", "show", "chick"])
            assert show.exit_code == 0, show.output
            shown = json.loads(show.output)
            assert shown["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "ep_chick_secret" not in show.output

            list_result = runner.invoke(cli_module.app, ["profiles", "list"])
            assert list_result.exit_code == 0, list_result.output
            listed = json.loads(list_result.output)
            assert listed["data"]["profile_count"] == 1
            assert listed["data"]["profiles"][0]["name"] == "chick"
            assert listed["data"]["profiles"][0]["active"] is False

            set_result = runner.invoke(cli_module.app, ["profiles", "set", "chick"])
            assert set_result.exit_code == 0, set_result.output
            activated = json.loads(set_result.output)
            assert activated["data"]["active_profile"] == "chick"
            assert activated["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "ep_chick_secret" not in set_result.output

            env_text = Path(".env").read_text()
            assert "# >>> EDSL_PROFILE" in env_text
            assert "EDSL_ACTIVE_PROFILE=chick" in env_text
            assert "EXPECTED_PARROT_URL=https://chick.expectedparrot.com/" in env_text
            assert "EXPECTED_PARROT_API_KEY=ep_chick_secret" in env_text

            current = runner.invoke(cli_module.app, ["profiles", "current"])
            assert current.exit_code == 0, current.output
            current_out = json.loads(current.output)
            assert current_out["data"]["active_profile"] == "chick"
            assert current_out["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "ep_chick_secret" not in current.output

    def test_set_replaces_existing_managed_block_and_preserves_other_env_lines(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path(".env").write_text(
                "SOMETHING_ELSE=1\n\n"
                "# >>> EDSL_PROFILE\n"
                "EDSL_ACTIVE_PROFILE=old\n"
                "EXPECTED_PARROT_URL=https://old.example.com\n"
                "# <<< EDSL_PROFILE\n",
                encoding="utf-8",
            )
            result = runner.invoke(
                cli_module.app,
                [
                    "profiles",
                    "create",
                    "prod",
                    "--url",
                    "https://www.expectedparrot.com",
                    "--api-key",
                    "ep_prod_secret",
                ],
            )
            assert result.exit_code == 0, result.output

            set_result = runner.invoke(cli_module.app, ["profiles", "set", "prod"])
            assert set_result.exit_code == 0, set_result.output

            env_text = Path(".env").read_text()
            assert env_text.count("# >>> EDSL_PROFILE") == 1
            assert "SOMETHING_ELSE=1" in env_text
            assert "EDSL_ACTIVE_PROFILE=prod" in env_text
            assert "https://old.example.com" not in env_text
            assert "ep_prod_secret" in env_text

    def test_create_from_current_uses_env_file_and_expected_parrot_only(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path(".env").write_text(
                "EXPECTED_PARROT_URL=https://www.expectedparrot.com\n"
                "EXPECTED_PARROT_API_KEY=ep_current_secret\n"
                "EDSL_CAS_URL=https://deprecated.example.com\n",
                encoding="utf-8",
            )

            result = runner.invoke(cli_module.app, ["profiles", "create", "prod", "--from-current"])

            assert result.exit_code == 0, result.output
            out = json.loads(result.output)
            assert out["data"]["config"]["EXPECTED_PARROT_URL"] == "https://www.expectedparrot.com"
            assert out["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "EDSL_CAS_URL" not in out["data"]["config"]
            profile_text = Path(".edsl/profiles/prod.env").read_text()
            assert "EXPECTED_PARROT_API_KEY=ep_current_secret" in profile_text
            assert "EDSL_CAS_URL" not in profile_text

    def test_rejects_non_expected_parrot_settings(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(
                cli_module.app,
                ["profiles", "create", "bad", "--set", "EDSL_CAS_URL=https://deprecated.example.com"],
            )

            assert result.exit_code == 2
            out = json.loads(result.output)
            assert out["error"]["code"] == "INVALID_PROFILE_SETTING"

    def test_create_accepts_comma_separated_settings(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(
                cli_module.app,
                [
                    "profiles",
                    "create",
                    "chick",
                    "--set",
                    "EXPECTED_PARROT_URL=https://chick.expectedparrot.com,",
                    "EXPECTED_PARROT_API_KEY=x12889",
                ],
            )

            assert result.exit_code == 0, result.output
            out = json.loads(result.output)
            assert out["data"]["config"]["EXPECTED_PARROT_URL"] == "https://chick.expectedparrot.com"
            assert out["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "x12889" not in result.output
            profile_text = Path(".edsl/profiles/chick.env").read_text()
            assert "EXPECTED_PARROT_API_KEY=x12889" in profile_text

    def test_update_existing_profile_adds_api_key(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            create = runner.invoke(
                cli_module.app,
                [
                    "profiles",
                    "create",
                    "chick",
                    "--url",
                    "https://chick.expectedparrot.com",
                ],
            )
            assert create.exit_code == 0, create.output

            update = runner.invoke(
                cli_module.app,
                ["profiles", "update", "chick", "--api-key", "ep_chick_secret"],
            )
            assert update.exit_code == 0, update.output
            out = json.loads(update.output)
            assert out["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "ep_chick_secret" not in update.output

            set_result = runner.invoke(cli_module.app, ["profiles", "set", "chick"])
            assert set_result.exit_code == 0, set_result.output
            set_out = json.loads(set_result.output)
            assert set_out["warnings"] == []
            env_text = Path(".env").read_text()
            assert "EXPECTED_PARROT_API_KEY=ep_chick_secret" in env_text

    def test_set_warns_when_profile_has_no_api_key(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            create = runner.invoke(
                cli_module.app,
                [
                    "profiles",
                    "create",
                    "chick",
                    "--url",
                    "https://chick.expectedparrot.com",
                ],
            )
            assert create.exit_code == 0, create.output

            set_result = runner.invoke(cli_module.app, ["profiles", "set", "chick"])
            assert set_result.exit_code == 0, set_result.output
            out = json.loads(set_result.output)
            assert "EXPECTED_PARROT_API_KEY" in out["warnings"][0]

    def test_check_current_profile_success(self, monkeypatch):
        import edsl.coop

        monkeypatch.setattr(edsl.coop, "Coop", self.FakeCoop)
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path(".env").write_text(
                "EXPECTED_PARROT_URL=https://chick.expectedparrot.com\n"
                "EXPECTED_PARROT_API_KEY=ep_secret\n",
                encoding="utf-8",
            )

            result = runner.invoke(cli_module.app, ["check"])

            assert result.exit_code == 0, result.output
            out = json.loads(result.output)
            assert out["data"]["api_url"] == "https://chickapi.expectedparrot.com"
            assert out["data"]["checks"]["reachable"] is True
            assert out["data"]["checks"]["authenticated"] is True
            assert out["data"]["checks"]["api_key_configured"] is True
            assert out["data"]["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert out["data"]["user"] == {
                "username": "alice",
                "email": "alice@example.com",
            }
            assert "ep_secret" not in result.output

    def test_check_named_profile_without_activating_it(self, monkeypatch):
        import edsl.coop

        monkeypatch.setattr(edsl.coop, "Coop", self.FakeCoop)
        runner = CliRunner()
        with runner.isolated_filesystem():
            create = runner.invoke(
                cli_module.app,
                [
                    "profiles",
                    "create",
                    "chick",
                    "--url",
                    "https://chick.expectedparrot.com",
                    "--api-key",
                    "ep_secret",
                ],
            )
            assert create.exit_code == 0, create.output

            result = runner.invoke(cli_module.app, ["profiles", "check", "chick"])

            assert result.exit_code == 0, result.output
            out = json.loads(result.output)
            assert out["data"]["profile"] == "chick"
            assert out["data"]["source"] == ".edsl/profiles/chick.env"
            assert not Path(".env").exists()

    def test_check_auth_error_is_non_interactive(self, monkeypatch):
        import edsl.coop
        from edsl.coop.exceptions import CoopServerResponseError

        class InvalidKeyCoop(self.FakeCoop):
            def _resolve_server_response(self, response, check_api_key=True):
                assert check_api_key is False
                raise CoopServerResponseError("The API key you provided is invalid")

        monkeypatch.setattr(edsl.coop, "Coop", InvalidKeyCoop)
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path(".env").write_text(
                "EXPECTED_PARROT_URL=https://chick.expectedparrot.com\n"
                "EXPECTED_PARROT_API_KEY=bad_key\n",
                encoding="utf-8",
            )

            result = runner.invoke(cli_module.app, ["check"])

            assert result.exit_code == 2
            out = json.loads(result.output)
            assert out["error"]["code"] == "CHECK_AUTH_ERROR"
            details = out["error"]["details"][0]
            assert details["checks"]["reachable"] is True
            assert details["checks"]["authenticated"] is False
            assert details["config"]["EXPECTED_PARROT_API_KEY"] == "***"
            assert "bad_key" not in result.output

    def test_check_active_profile_missing_key_does_not_fallback_to_env(self, monkeypatch):
        import edsl.coop

        class NoNetworkCoop(self.FakeCoop):
            def _send_server_request(self, uri, method, timeout=None):
                raise AssertionError("check should stop before network without a profile key")

        monkeypatch.setattr(edsl.coop, "Coop", NoNetworkCoop)
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path(".env").write_text(
                "# >>> EDSL_PROFILE\n"
                "EDSL_ACTIVE_PROFILE=chick\n"
                "EXPECTED_PARROT_URL=https://chick.expectedparrot.com\n"
                "# <<< EDSL_PROFILE\n",
                encoding="utf-8",
            )

            result = runner.invoke(
                cli_module.app,
                ["check"],
                env={"EXPECTED_PARROT_API_KEY": "ep_other_secret"},
            )

            assert result.exit_code == 2
            out = json.loads(result.output)
            assert out["error"]["code"] == "CHECK_AUTH_REQUIRED"
            details = out["error"]["details"][0]
            assert details["checks"]["api_key_configured"] is False
            assert "ep_other_secret" not in result.output


class TestObjectTransformCli:
    def test_scenarios_import_event_jsonl(self, tmp_path):
        from edsl import ScenarioList
        from edsl.scenarios.serialization.scenario_list_serializer import ScenarioListSerializer

        fixture = tmp_path / "events.jsonl"
        target = tmp_path / "events.ep"
        rows = [{"id": "007", "payload": {"path": "test", "picks": [False, None]}}, {"id": "7"}]
        original = "\n\n".join(json.dumps(row) for row in rows)
        fixture.write_text(original)
        args = ["scenarios", "create", "--from-jsonl", str(fixture), "-o", str(target)]
        result = CliRunner().invoke(cli_module.app, args)
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["data"]["scenario_count"] == 2
        scenarios = ScenarioList.git.load(target)
        assert [dict(row) for row in scenarios] == rows
        assert [dict(row) for row in ScenarioListSerializer.iter_scenarios_from_jsonl(fixture)] == rows

        collision = CliRunner().invoke(cli_module.app, args[:-1] + [str(fixture)])
        assert collision.exit_code == 2
        assert fixture.read_text() == original
        wrong_format = CliRunner().invoke(cli_module.app, [*args[:2], "--from-json", *args[3:]])
        assert "--from-jsonl" in json.loads(wrong_format.stdout)["error"]["suggestion"]

        before = target.read_bytes()
        for invalid in ("[]", '{"bad": }'):
            fixture.write_text(original + "\n" + invalid)
            result = CliRunner().invoke(cli_module.app, args)
            assert result.exit_code == 2
            err = json.loads(result.stdout)["error"]
            assert err["code"] == "INVALID_JSONL" and "line 4" in err["message"]
            assert target.read_bytes() == before

    def test_scenario_filter_during_import(self, tmp_path):
        from edsl import ScenarioList

        path = tmp_path / "records.jsonl"
        target = tmp_path / "real.ep"
        path.write_text('{"n":0,"preview":false}\n{"n":1,"preview":true}\n')
        args = ["scenarios", "create", "--from-jsonl", str(path), "-o", str(target), "--filter"]
        runner = CliRunner()
        for expr, count in [("not preview", 1), ("n < 0", 0)]:
            result = runner.invoke(cli_module.app, args + [expr])
            assert result.exit_code == 0, result.output
            data = json.loads(result.stdout)["data"]
            assert data["input_count"] == 2 and data["filtered_out"] == 2 - count
            assert data["scenario_count"] == count
            assert [row["n"] for row in ScenarioList.git.load(target)] == [0][:count]
        original = target.read_bytes()
        assert runner.invoke(cli_module.app, args + ["unknown"]).exit_code != 0
        assert target.read_bytes() == original

    def test_scenario_jsonl_headers_and_empty_sources(self, tmp_path):
        from edsl import Scenario, ScenarioList
        from edsl.scenarios.serialization.scenario_list_serializer import ScenarioListSerializer

        saved = ScenarioList([Scenario({"badge": "007"})], codebook={"badge": "Badge number"})
        restored = ScenarioList.from_jsonl(saved.to_jsonl())
        assert restored.codebook == saved.codebook and restored[0] == saved[0]
        assert list(ScenarioListSerializer.iter_scenarios_from_jsonl(saved.to_jsonl())) == list(saved)
        assert len(ScenarioList.from_jsonl(iter([" ", "\n"]))) == 0
        from edsl import FileStore
        asset = tmp_path / "receipt.txt"
        asset.write_text("example receipt")
        bundle = tmp_path / "records.jsonl"
        ScenarioList([Scenario({"receipt": FileStore(str(asset))})]).to_jsonl(
            filename=bundle, offload_filestores=True
        )
        attached = ScenarioList.from_jsonl(bundle)[0]["receipt"]
        assert attached.base64_string == FileStore(str(asset)).base64_string
        row = {"comment": "x" * 2048}
        assert dict(ScenarioList.from_jsonl(json.dumps(row))[0]) == row
        with pytest.raises(ValueError, match="Expected a ScenarioList header"):
            ScenarioList.from_jsonl(Scenario({"badge": "007"}).to_jsonl())
        assert dict(ScenarioList.from_jsonl('{"__header__": true, "badge": "007"}')[0]) == {
            "__header__": True, "badge": "007"
        }

    def test_objects_group_lists_commands(self):
        result = CliRunner().invoke(cli_module.app, ["objects"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert "search" in out["data"]["commands"]
        assert "push" in out["data"]["commands"]

    def test_agents_help_includes_examples(self):
        group_help = CliRunner().invoke(cli_module.app, ["agents", "--help"])

        assert group_help.exit_code == 0, group_help.output
        assert "Examples:" in group_help.output
        assert "ep agents create --from-csv people.csv" in group_help.output
        assert "ep run --survey survey.ep --agent_list agents.ep" in group_help.output

        create_help = CliRunner().invoke(cli_module.app, ["agents", "create", "--help"])

        assert create_help.exit_code == 0, create_help.output
        assert "Examples:" in create_help.output
        assert "--from-xlsx people.xlsx --sheet Sheet1" in create_help.output
        assert "ep inspect agents.ep" in create_help.output

    def test_agents_create_selects_only_handoff_fields(self, tmp_path):
        from edsl import AgentList

        source = tmp_path / "roster.csv"
        source.write_text("name,Badge ID,District,Shift Time,note\nRobin,007,North,Day,private\nEllis,07,South,Night,staff\n")
        path = tmp_path / "panel.ep"
        create = CliRunner().invoke(cli_module.app, [
            "agents", "create", "--from-csv", str(source), "--name-field", "Badge ID",
            "--select", "District", "--select", "Shift Time", "--output", str(path),
        ])
        assert create.exit_code == 0, create.output
        assert json.loads(create.stdout)["data"]["trait_keys"] == ["district", "shift_time"]
        agents = AgentList.git.load(path, sync_coop=False)
        assert [(a.name, a.traits) for a in agents] == [
            ("007", {"district": "North", "shift_time": "Day"}),
            ("07", {"district": "South", "shift_time": "Night"}),
        ]

    def test_agent_import_validates_all_names_before_writing(self, tmp_path):
        from edsl import AgentList

        source = tmp_path / "team.csv"
        target = tmp_path / "team.ep"
        args = ["agents", "create", "--from-csv", str(source), "--name-field", "Badge",
                "--output", str(target)]
        runner = CliRunner()
        source.write_text("Badge,Shift\n007,Night\n07,Night\n")
        good = runner.invoke(cli_module.app, [*args, "--require-unique-names"])
        assert good.exit_code == 0, good.output
        assert [a.name for a in AgentList.git.load(target, sync_coop=False)] == ["007", "07"]
        original = target.read_bytes()
        source.write_text("Badge,Shift\nH1,Night\nH2,Day\n,Day\nH1,Day\nH2,Night\n")
        held = runner.invoke(cli_module.app, [*args, "--require-unique-names"])
        assert held.exit_code == 5, held.output
        detail, = json.loads(held.stdout)["error"]["details"]
        assert detail["field"] == "Badge" and detail["blank_records"] == [3]
        assert detail["duplicate_names"] == [
            {"name": "H1", "records": [1, 4]}, {"name": "H2", "records": [2, 5]},
        ]
        assert target.read_bytes() == original
        assert runner.invoke(cli_module.app, args).exit_code == 0

    def test_agent_preflight_validates_workbook_without_saving(self, tmp_path):
        from edsl import AgentList
        xlsx = pytest.importorskip("openpyxl")
        workbook = xlsx.Workbook()
        north = workbook.active
        north.title = "North"
        south = workbook.create_sheet("South")
        for sheet in (north, south):
            sheet.append(["Staff ID", "Rotation"])
            for name in ("007", "07", "nan", "NA"):
                sheet.append([name, "Day"])
        south.append([None, "Night"])
        south.append(["007", "Night"])
        numeric_text = workbook.create_sheet("Numeric text")
        numeric_text.append(["Staff ID", "Rotation"])
        for value in ("0019", "019", "19"):
            numeric_text.append([value, "Day"])
        source = tmp_path / "clinic.xlsx"
        workbook.save(source)
        runner = CliRunner()
        args = ["agents", "create", "--from-xlsx", str(source), "--name-field",
                "Staff ID", "--select", "Rotation", "--require-unique-names"]
        before = source.read_bytes()
        checked = runner.invoke(cli_module.app, [*args, "--sheet", "North", "--check-only"])
        assert checked.exit_code == 0, checked.output
        summary = json.loads(checked.stdout)["data"]
        assert summary["agent_count"] == 4 and summary["trait_keys"] == ["rotation"]
        assert summary["check_only"] is True and "saved" not in summary
        distinct = runner.invoke(cli_module.app, [*args, "--sheet", "Numeric text", "--check-only"])
        assert distinct.exit_code == 0, distinct.output
        assert json.loads(distinct.stdout)["data"]["agent_count"] == 3
        invalid = runner.invoke(cli_module.app, [*args, "--sheet", "South", "--check-only"])
        assert invalid.exit_code == 5, invalid.output
        detail, = json.loads(invalid.stdout)["error"]["details"]
        assert detail["agent_count"] == 6 and detail["blank_records"] == [5]
        assert detail["blank_excel_rows"] == [6]
        assert detail["duplicate_names"] == [{"name": "007", "records": [1, 6], "excel_rows": [2, 7]}]
        target = tmp_path / "north.ep"
        for flags in ([], ["--check-only", "--output", str(target)]):
            usage = runner.invoke(cli_module.app, [*args, "--sheet", "North", *flags])
            assert usage.exit_code == 2 and json.loads(usage.stdout)["error"]["code"] == "USAGE_ERROR"
        assert list(tmp_path.iterdir()) == [source]
        assert source.read_bytes() == before
        saved = runner.invoke(cli_module.app, [*args, "--sheet", "North", "--output", str(target)])
        assert saved.exit_code == 0, saved.output
        assert [a.name for a in AgentList.git.load(target, sync_coop=False)] == ["007", "07", "nan", "NA"]

    def test_projected_import_reports_existing_package_history(self, tmp_path):
        source = tmp_path / "roster.csv"
        source.write_text("name,shift,note\nRobin,Day,private\n")
        path = tmp_path / "panel.ep"
        runner = CliRunner()
        args = ["agents", "create", "--from-csv", str(source), "--output", str(path)]
        first = runner.invoke(cli_module.app, args)
        assert first.exit_code == 0 and json.loads(first.stdout)["warnings"] == []
        update = runner.invoke(cli_module.app, [*args[:-1], str(path.with_suffix("")), "--select", "shift"])
        assert update.exit_code == 0, update.output
        assert "existing history" in json.loads(update.stdout)["warnings"][0]

    def test_agents_create_selects_excel_columns_without_automatic_source_name(self, tmp_path):
        from edsl import AgentList

        workbook = pytest.importorskip("openpyxl").Workbook()
        sheet = workbook.active
        sheet.append(["name", "district", "hours"])
        sheet.append(["Private name", "North", 7.5])
        source = tmp_path / "roster.xlsx"
        workbook.save(source)
        path = tmp_path / "hours.ep"
        result = CliRunner().invoke(cli_module.app, [
            "agents", "create", "--from-xlsx", str(source), "--sheet", sheet.title,
            "--select", "hours", "--output", str(path),
        ])
        assert result.exit_code == 0, result.output
        agent, = AgentList.git.load(path, sync_coop=False)
        assert agent.name is None
        assert agent.traits == {"hours": 7.5}

    @pytest.mark.parametrize("flags", [["--name-field", "badg_id"], ["--select", "shfit"]])
    def test_agents_create_rejects_absent_requested_field(self, tmp_path, flags):
        source = tmp_path / "roster.csv"
        source.write_text("name,badge_id,shift\nRobin,007,Day\n")
        path = tmp_path / "existing.ep"
        path.write_bytes(b"previous contents")
        result = CliRunner().invoke(cli_module.app, [
            "agents", "create", "--from-csv", str(source), *flags, "--output", str(path),
        ])
        assert result.exit_code == 5, result.output
        problem = json.loads(result.stdout)["error"]
        assert problem["code"] == "VALIDATION_ERROR"
        assert flags[1] in problem["message"]
        assert problem["details"] == [{"field": flags[1], "record": 1, "available_columns": ["name", "badge_id", "shift"]}]
        assert path.read_bytes() == b"previous contents"

    def test_agents_transform_keep_mixed_names_and_directions(self, tmp_path):
        from edsl import Agent, AgentList

        source = tmp_path / "panel.ep"
        destination = tmp_path / "brief.ep"
        panel = AgentList([
            Agent(name="007", instruction="Use the dispatch log.", traits={"role": "lead", "phone": "X1"},
                  codebook={"role": "Job", "phone": "Extension"}),
            Agent(traits={"role": "driver", "region": "N"}, codebook={"role": "Job", "region": "Area"}),
        ])
        panel.git.save(source)
        original_bytes = source.read_bytes()
        args = ["agents", "transform", str(source), "--output", str(destination)]
        result = CliRunner().invoke(cli_module.app, [*args, "--keep", "name", "--keep", "instruction", "--keep", "role"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["warnings"] == []
        kept = AgentList.git.load(destination, sync_coop=False)
        assert [a.name for a in kept] == ["007", None]
        assert [a.instruction for a in kept] == [a.instruction for a in panel]
        assert [a.set_instructions for a in kept] == [True, False]
        assert [a.traits for a in kept] == [{"role": "lead"}, {"role": "driver"}]
        assert [a.codebook for a in kept] == [{"role": "Job"}, {"role": "Job"}]
        assert source.read_bytes() == original_bytes

        mixed = CliRunner().invoke(cli_module.app, [
            *args, "--select", "role", "--keep", "name", "--keep", "instruction",
        ])
        assert mixed.exit_code == 0, mixed.output
        assert AgentList.git.load(destination, sync_coop=False).to_dict() == kept.to_dict()

        before = destination.read_bytes()
        invalid = CliRunner().invoke(cli_module.app, [*args, "--keep", "rol"])
        assert invalid.exit_code != 0 and json.loads(invalid.stdout)["status"] == "error"
        assert destination.read_bytes() == before

        selected = CliRunner().invoke(cli_module.app, [*args, "--select", "role"])
        assert selected.exit_code == 0, selected.output
        assert "--keep name --keep instruction" in json.loads(selected.stdout)["warnings"][0]
        assert AgentList.git.load(destination, sync_coop=False)[0].name is None

    def test_inspect_agent_protocol_and_sample_coverage(self, tmp_path):
        from edsl import Agent, AgentList

        panel = AgentList([
            Agent(name="A", traits={"delay": 4}, instruction="Report observed waits.",
                  codebook={"delay": "Minutes elapsed"}),
            Agent(name="B", traits={"delay": 5}, codebook={"delay": "Seconds elapsed"}),
        ])
        path = tmp_path / "dispatch.ep"
        panel.git.save(path)
        for count in (0, 1, 2, 10):
            result = CliRunner().invoke(cli_module.app, ["inspect", str(path), "--sample", str(count)])
            assert result.exit_code == 0, result.output
            data = json.loads(result.stdout)["data"]
            assert data["sample_count"] == min(count, 2)
            assert data["agents_not_shown"] == 2 - min(count, 2)
            if count == 1:
                assert data["panel_variation"] == {
                    "varying_fields": ["instruction", "codebook", "traits_presentation_template"],
                    "scope": "all agents",
                    "inspect_all": "--sample 2",
                }
            else:
                assert "panel_variation" not in data
            assert data["trait_keys"] == ["delay"]
            for row, agent in zip(data["sample"], panel):
                assert row["name"] == agent.name and row["traits"] == agent.traits
                assert row["instruction"] == agent.instruction
                assert row["instruction_source"] == ("explicit" if agent.set_instructions else "default")
                assert row["traits_presentation_template"] == agent.traits_presentation_template
                assert row["codebook"] == agent.codebook

    def test_inspect_detects_presentation_difference_beyond_the_sample(self, tmp_path):
        from edsl import Agent, AgentList

        templates = ["Station {{ station }}."] * 3 + ["Contact {{ relief }}."]
        panel = AgentList([
            Agent(name=f"H{index}", traits={"station": "Pier", "relief": "Desk"},
                  traits_presentation_template=template)
            for index, template in enumerate(templates)
        ])
        source = tmp_path / "staff.ep"
        panel.git.save(source, sync_coop=False)

        def inspect(*args):
            result = CliRunner().invoke(cli_module.app, ["inspect", str(source), *args])
            assert result.exit_code == 0, result.output
            return json.loads(result.stdout)["data"]

        short = inspect()
        assert short["sample_count"] == 3
        assert short["panel_variation"]["varying_fields"] == ["traits_presentation_template"]
        rows = inspect("--sample", "4")["sample"]
        assert [row["traits_presentation_template"] for row in rows] == templates

    def test_inspect_dynamic_agent_reads_static_traits(self):
        from edsl import Agent, AgentList
        from edsl.cli_commands.inspect import _summary

        calls = []

        def runtime_traits():
            calls.append(True)
            return {"computed": "runtime value"}

        agent = Agent(dynamic_traits_function=runtime_traits)
        summary = _summary(AgentList([agent]), sample=1)
        assert summary["trait_keys"] == []
        assert summary["sample"][0]["traits"] == {}
        assert summary["sample"][0]["has_dynamic_traits"] is True
        assert calls == []

    def test_agents_create_from_csv_saves_expected_agent_list(self, tmp_path):
        from edsl import AgentList

        csv_path = tmp_path / "agents.csv"
        instructions_path = tmp_path / "instructions.txt"
        output_path = tmp_path / "agent_list.ep"
        csv_path.write_text("name,age,role\nAlice,31,teacher\nBob,42,doctor\n", encoding="utf-8")
        instructions_path.write_text("Answer as the person described by these traits.", encoding="utf-8")

        create = CliRunner().invoke(
            cli_module.app,
            [
                "agents",
                "create",
                "--from-csv",
                str(csv_path),
                "--name-field",
                "name",
                "--instructions",
                str(instructions_path),
                "--output",
                str(output_path),
            ],
        )

        assert create.exit_code == 0, create.output
        out = json.loads(create.output)
        assert out["data"]["agent_count"] == 2
        assert out["data"]["saved"]["format"] == "ep"
        assert out["data"]["trait_keys"] == ["age", "role"]

        agents = AgentList.git.load(output_path)
        assert len(agents) == 2
        assert [agent.name for agent in agents] == ["Alice", "Bob"]
        assert [agent.traits["role"] for agent in agents] == ["teacher", "doctor"]
        assert [str(agent.traits["age"]) for agent in agents] == ["31", "42"]
        assert all(
            agent.instruction == "Answer as the person described by these traits."
            for agent in agents
        )

        inspect = CliRunner().invoke(cli_module.app, ["inspect", str(output_path)])
        assert inspect.exit_code == 0, inspect.output
        inspected = json.loads(inspect.output)
        assert inspected["data"]["object_type"] == "AgentList"
        assert inspected["data"]["agent_count"] == 2
        assert "age" in inspected["data"]["trait_keys"]

    def test_agents_transform_core_operations(self, tmp_path):
        from edsl import AgentList

        csv_path = tmp_path / "agents.csv"
        input_path = tmp_path / "agents.ep"
        output_path = tmp_path / "transformed_agents.ep"
        csv_path.write_text("name,age,role\nAlice,31,teacher\nBob,42,doctor\nCara,22,teacher\n", encoding="utf-8")

        create = CliRunner().invoke(
            cli_module.app,
            [
                "agents",
                "create",
                "--from-csv",
                str(csv_path),
                "--name-field",
                "name",
                "--output",
                str(input_path),
            ],
        )
        result = CliRunner().invoke(
            cli_module.app,
            [
                "agents",
                "transform",
                str(input_path),
                "--filter",
                "role == 'teacher'",
                "--rename",
                "role=job",
                "--add-trait",
                'cohort="A"',
                "--remove-trait",
                "age",
                "--sample",
                "1",
                "--seed",
                "demo",
                "--output",
                str(output_path),
            ],
        )

        assert create.exit_code == 0, create.output
        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["agent_count"] == 1
        assert out["data"]["trait_keys"] == ["cohort", "job"]

        agents = AgentList.git.load(output_path)
        assert len(agents) == 1
        assert set(agents[0].traits) == {"job", "cohort"}
        assert agents[0].traits["cohort"] == "A"

    def test_scenarios_create_from_csv_and_inspect(self, tmp_path):
        csv_path = tmp_path / "scenarios.csv"
        output_path = tmp_path / "scenario_list.ep"
        csv_path.write_text("topic,frame\nAI,optimistic\nClimate,urgent\n", encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "scenarios",
                "create",
                "--from-csv",
                str(csv_path),
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["scenario_count"] == 2
        assert set(out["data"]["keys"]) == {"frame", "topic"}

        inspect = CliRunner().invoke(cli_module.app, ["inspect", str(output_path)])
        assert inspect.exit_code == 0, inspect.output
        inspected = json.loads(inspect.output)
        assert inspected["data"]["object_type"] == "ScenarioList"
        assert inspected["data"]["scenario_count"] == 2

    def test_scenarios_extract_distinguishes_existing_package_history(self, tmp_path):
        from edsl import Scenario, ScenarioList

        source = tmp_path / "source.ep"
        dest = tmp_path / "partner.ep"
        rows = ScenarioList([Scenario({"code": "P01", "private": "old value"})], codebook={"private": "roster"})
        rows.git.save(source, sync_coop=False)
        args = ["scenarios", "transform", str(source), "--select", "code", "-o", str(dest)]
        assert run_cli(*args)["warnings"] == []
        rows.git.save(dest, sync_coop=False)
        response = run_cli(*args)
        assert response["data"]["keys"] == ["code"]
        assert response["warnings"][0]["code"] == "PACKAGE_HISTORY_RETAINED"
        assert ScenarioList.git.load(dest, ref="HEAD~1", sync_coop=False)[0]["private"] == "old value"
        original = source.read_bytes()
        fresh = run_cli(*args, "--fresh-package")
        assert fresh["data"]["saved"]["history"] == "fresh"
        reopened = ScenarioList.git.load(dest, sync_coop=False)
        assert list(map(dict, reopened)) == [{"code": "P01"}]
        assert len(reopened.git.log()) == 1
        assert reopened.codebook == {}
        assert source.read_bytes() == original
        alias = tmp_path / "same.ep"
        alias.symlink_to(source)
        for target in (alias, source, tmp_path / "output.csv"):
            err = run_cli("scenarios", "transform", str(source), "-o", str(target), "--fresh-package", expect_exit=2)
            assert err["error"]["code"] == "USAGE_ERROR"
        assert source.read_bytes() == original

    def test_csv_column_types_round_trip(self, tmp_path):
        from edsl import ScenarioList

        src = tmp_path / "routes.csv"
        out = tmp_path / "routes.ep"
        src.write_text('ID,Ticket Price,seats,note\n0007,1.25,0,"Ferry, west"\n')
        runner = CliRunner()
        result = runner.invoke(cli_module.app, [
            "scenarios", "create", "--from-csv", str(src), "--output", str(out),
            "--column-type", "Ticket Price=float", "--column-type", "seats=int",
        ])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["status"] == "ok"
        row = ScenarioList.git.load(out, sync_coop=False)[0]
        assert dict(row) == {"id": "0007", "ticket_price": 1.25, "seats": 0, "note": "Ferry, west"}
        assert type(row["seats"]) is int

        original = out.read_bytes()
        src.write_text('ID,Ticket Price,seats,note\n7,3,4,"two\nlines"\n8,free,0,x\n')
        result = runner.invoke(cli_module.app, [
            "scenarios", "create", "--from-csv", str(src), "--output", str(out),
            "--column-type", "Ticket Price=float",
        ])
        assert result.exit_code == 5, result.output
        message = json.loads(result.output)["error"]["message"]
        assert all(fragment in message for fragment in ["row 3", "Ticket Price", "free", "float"])
        assert out.read_bytes() == original

    @pytest.mark.parametrize("header,specs,exit_code", [
        ("sku,price", ["absent=int"], 5),
        ("", ["price=float"], 5),
        ("sku,price", ["price=number"], 2),
        ("sku,price", ["price=int", "price=float"], 2),
        ("sku,price", ["price"], 2),
    ])
    def test_invalid_csv_column_types(self, tmp_path, header, specs, exit_code):
        src, out = tmp_path / "items.csv", tmp_path / "items.ep"
        src.write_text(header)
        args = ["scenarios", "create", "--from-csv", str(src), "--output", str(out)]
        for spec in specs:
            args.extend(["--column-type", spec])
        result = CliRunner().invoke(cli_module.app, args)
        assert result.exit_code == exit_code, result.output
        assert json.loads(result.output)["status"] == "error"
        assert not out.exists()

    def test_column_types_require_csv(self, tmp_path):
        out = tmp_path / "items.ep"
        result = CliRunner().invoke(cli_module.app, [
            "scenarios", "create", "--from-list", "1", "--column-type", "value=int", "--output", str(out),
        ])
        assert result.exit_code == 2
        assert "--from-csv" in json.loads(result.output)["error"]["message"]
        assert not out.exists()

    def test_typed_csv_import_rejects_records_with_the_wrong_width(self, tmp_path):
        src, dest = tmp_path / "fares.csv", tmp_path / "fares.ep"
        dest.write_bytes(b"previous file")
        src.write_text('id,fare,note\n0008,2,"two\nlines"\n0007,0\n')
        result = CliRunner().invoke(cli_module.app, [
            "scenarios", "create", "--from-csv", str(src), "--column-type", "fare=float", "--output", str(dest),
        ])
        assert result.exit_code == 5, result.output
        failure = json.loads(result.stdout)["error"]
        assert failure["code"] == "INVALID_CSV"
        assert failure["details"][0]["record"] == 2
        assert dest.read_bytes() == b"previous file"

    def test_scenarios_create_from_json_list_and_transform(self, tmp_path):
        from edsl import ScenarioList

        json_path = tmp_path / "scenarios.json"
        input_path = tmp_path / "scenarios.ep"
        output_path = tmp_path / "urgent.ep"
        json_path.write_text(
            json.dumps(
                [
                    {"topic": "AI", "frame": "optimistic", "extra": 1},
                    {"topic": "Climate", "frame": "urgent", "extra": 2},
                    {"topic": "Housing", "frame": "urgent", "extra": 3},
                ]
            ),
            encoding="utf-8",
        )

        create = CliRunner().invoke(
            cli_module.app,
            [
                "scenarios",
                "create",
                "--from-json",
                str(json_path),
                "--output",
                str(input_path),
            ],
        )
        result = CliRunner().invoke(
            cli_module.app,
            [
                "scenarios",
                "transform",
                str(input_path),
                "--filter",
                "frame == 'urgent'",
                "--drop",
                "extra",
                "--rename",
                "frame=tone",
                "--sample",
                "1",
                "--seed",
                "demo",
                "--output",
                str(output_path),
            ],
        )
        list_result = CliRunner().invoke(
            cli_module.app,
            [
                "scenarios",
                "create",
                "--from-list",
                "AI",
                "--from-list",
                "Climate",
                "--field",
                "topic",
                "--output",
                str(tmp_path / "list_scenarios.ep"),
            ],
        )

        assert create.exit_code == 0, create.output
        assert result.exit_code == 0, result.output
        assert list_result.exit_code == 0, list_result.output
        out = json.loads(result.output)
        assert out["data"]["scenario_count"] == 1
        assert out["data"]["keys"] == ["tone", "topic"]

        scenarios = ScenarioList.git.load(output_path)
        assert len(scenarios) == 1
        assert set(dict(scenarios[0])) == {"topic", "tone"}

    def test_inspect_results_samples_and_replays_recorded_prompts(self, tmp_path):
        import shlex
        from edsl import Model, QuestionFreeText, ScenarioList

        q = QuestionFreeText(question_name="commentary", question_text="Comment on {{ town }}.")
        results = q.by(ScenarioList.from_list("town", ["West", "East"])).by(Model("test")).run(
            disable_remote_inference=True, disable_remote_cache=True, cache=False,
        )
        results[1]["prompt"].pop("commentary_user_prompt")
        results[1].answer["commentary"] = None
        path = str(tmp_path / "resident's pilot.ep")
        results.git.save(path)
        def call(*args):
            reply = CliRunner().invoke(cli_module.app, list(args))
            assert reply.exit_code == 0, reply.output
            return json.loads(reply.output)["data"]

        assert "sample" not in call("inspect", path)
        assert call("inspect", path, "--sample", "0")["sample"] == []
        one = call("inspect", path, "--sample", "1")
        assert one["sample"] == [{"answer.commentary": results[0].answer["commentary"]}]
        two = call("inspect", path, "--sample", "2")
        assert two["sample"][1] == {"answer.commentary": None}
        command = shlex.split(two["commands"]["inspect_recorded_prompts"])
        assert command[0] == "ep"
        rows = call(*command[1:])["data"]
        assert [r["scenario.town"] for r in rows] == ["West", "East"]
        assert "Comment on West." in rows[0]["prompt.commentary_user_prompt"]
        assert rows[1]["prompt.commentary_user_prompt"] is None

    def test_inspect_can_save_copy(self, tmp_path):
        from edsl.surveys import Survey

        source_path = tmp_path / "survey.ep"
        saved_path = tmp_path / "survey-copy.ep"
        Survey.example().git.save(source_path)

        result = CliRunner().invoke(
            cli_module.app,
            ["inspect", str(source_path), "--save", str(saved_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["object_type"] == "Survey"
        assert out["data"]["saved"]["format"] == "ep"
        assert saved_path.exists()

    def test_jobs_build_from_packages(self, tmp_path):
        from edsl import Agent, AgentList, Model, ModelList, Scenario, ScenarioList
        from edsl.questions import QuestionFreeText
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.ep"
        agents_path = tmp_path / "agents.ep"
        scenarios_path = tmp_path / "scenarios.ep"
        models_path = tmp_path / "models.ep"
        jobs_path = tmp_path / "jobs.ep"

        Survey(
            [
                QuestionFreeText(
                    question_name="opinion",
                    question_text="What do you think about {{ topic }}?",
                )
            ]
        ).git.save(survey_path)
        AgentList([Agent(traits={"role": "teacher"})]).git.save(agents_path)
        ScenarioList([Scenario({"topic": "AI"})]).git.save(scenarios_path)
        ModelList([Model("test", canned_response="ok")]).git.save(models_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "jobs",
                "build",
                "--survey",
                str(survey_path),
                "--agents",
                str(agents_path),
                "--scenarios",
                str(scenarios_path),
                "--models",
                str(models_path),
                "--output",
                str(jobs_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["object_type"] == "Jobs"
        assert out["data"]["agent_count"] == 1
        assert out["data"]["scenario_count"] == 1
        assert out["data"]["model_count"] == 1
        assert jobs_path.exists()

    def test_cli_cookbook_builds_inspects_and_runs_local_workflow(self, tmp_path):
        from edsl.results import Results

        survey_path = tmp_path / "survey.ep"
        agents_csv = tmp_path / "agents.csv"
        agents_path = tmp_path / "agents.ep"
        scenarios_csv = tmp_path / "scenarios.csv"
        scenarios_path = tmp_path / "scenarios.ep"
        models_path = tmp_path / "models.ep"
        jobs_path = tmp_path / "jobs.ep"
        results_path = tmp_path / "results.ep"

        agents_csv.write_text("name,age,role\nAlice,31,teacher\nBob,42,doctor\n", encoding="utf-8")
        scenarios_csv.write_text("topic\nAI\nClimate\n", encoding="utf-8")

        commands = [
            [
                "surveys",
                "create",
                "--question-type",
                "free_text",
                "--question-name",
                "opinion",
                "--question-text",
                "What do you think about {{ topic }}?",
                "--output",
                str(survey_path),
            ],
            [
                "agents",
                "create",
                "--from-csv",
                str(agents_csv),
                "--name-field",
                "name",
                "--output",
                str(agents_path),
            ],
            [
                "scenarios",
                "create",
                "--from-csv",
                str(scenarios_csv),
                "--output",
                str(scenarios_path),
            ],
            [
                "models",
                "create",
                "--model",
                "test",
                "--canned-response",
                "ok",
                "--output",
                str(models_path),
            ],
            [
                "jobs",
                "build",
                "--survey",
                str(survey_path),
                "--agents",
                str(agents_path),
                "--scenarios",
                str(scenarios_path),
                "--models",
                str(models_path),
                "--output",
                str(jobs_path),
            ],
        ]

        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output
            assert json.loads(result.output)["status"] == "ok"

        for path, object_type in [
            (survey_path, "Survey"),
            (agents_path, "AgentList"),
            (scenarios_path, "ScenarioList"),
            (models_path, "ModelList"),
            (jobs_path, "Jobs"),
        ]:
            inspect = CliRunner().invoke(cli_module.app, ["inspect", str(path)])
            assert inspect.exit_code == 0, inspect.output
            assert json.loads(inspect.output)["data"]["object_type"] == object_type

        run = CliRunner().invoke(
            cli_module.app,
            ["run", "--jobs", str(jobs_path), "--local", "--output", str(results_path)],
        )

        assert run.exit_code == 0, run.output
        out = json.loads(run.output)
        assert out["data"]["meta"]["saved"]["format"] == "ep"
        results = Results.git.load(results_path)
        assert len(results) == 4
        assert {
            row["answer.opinion"]
            for row in results.select("answer.opinion").to_dicts(remove_prefix=False)
        } == {"ok"}

    def test_cli_cookbook_uses_direct_controls_and_model_config(self, tmp_path):
        survey_path = tmp_path / "survey.ep"
        agents_csv = tmp_path / "agents.csv"
        agents_path = tmp_path / "agents.ep"
        transformed_agents_path = tmp_path / "teachers.ep"
        scenarios_path = tmp_path / "scenarios.ep"
        transformed_scenarios_path = tmp_path / "urgent.ep"
        models_path = tmp_path / "models.ep"
        jobs_path = tmp_path / "jobs.ep"
        results_path = tmp_path / "results.ep"

        agents_csv.write_text("name,age,role\nAlice,31,teacher\nBob,42,doctor\nCara,22,teacher\n", encoding="utf-8")

        commands = [
            [
                "surveys",
                "create",
                "--question-type",
                "numerical",
                "--question-name",
                "score",
                "--question-text",
                "Rate {{ topic }} from 0 to 10.",
                "--min-value",
                "0",
                "--max-value",
                "10",
                "--no-include-comment",
                "--output",
                str(survey_path),
            ],
            [
                "agents",
                "create",
                "--from-csv",
                str(agents_csv),
                "--name-field",
                "name",
                "--output",
                str(agents_path),
            ],
            [
                "agents",
                "transform",
                str(agents_path),
                "--filter",
                "role == 'teacher'",
                "--select",
                "role",
                "--output",
                str(transformed_agents_path),
            ],
            [
                "scenarios",
                "create",
                "--from-json",
                '[{"topic":"AI","priority":"urgent"},{"topic":"Climate","priority":"later"}]',
                "--output",
                str(scenarios_path),
            ],
            [
                "scenarios",
                "transform",
                str(scenarios_path),
                "--filter",
                "priority == 'urgent'",
                "--select",
                "topic",
                "--output",
                str(transformed_scenarios_path),
            ],
            [
                "models",
                "create",
                "--model",
                "test",
                "--canned-response",
                "7",
                "--temperature",
                "0.2",
                "--max-tokens",
                "50",
                "--top-p",
                "0.9",
                "--parameter",
                "presence_penalty=0.1",
                "--output",
                str(models_path),
            ],
            [
                "jobs",
                "build",
                "--survey",
                str(survey_path),
                "--agents",
                str(transformed_agents_path),
                "--scenarios",
                str(transformed_scenarios_path),
                "--models",
                str(models_path),
                "--output",
                str(jobs_path),
            ],
            [
                "run",
                "--jobs",
                str(jobs_path),
                "--local",
                "--output",
                str(results_path),
            ],
        ]

        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output
            assert json.loads(result.output)["status"] == "ok"

        from edsl import AgentList, ScenarioList
        from edsl.language_models import ModelList
        from edsl.results import Results
        from edsl.surveys import Survey

        survey = Survey.git.load(survey_path)
        assert survey.get("score").min_value == 0
        assert survey.get("score").max_value == 10
        assert survey.get("score").include_comment is False

        agents = AgentList.git.load(transformed_agents_path)
        assert len(agents) == 2
        assert all(agent.traits == {"role": "teacher"} for agent in agents)

        scenarios = ScenarioList.git.load(transformed_scenarios_path)
        assert len(scenarios) == 1
        assert dict(scenarios[0]) == {"topic": "AI"}

        models = ModelList.git.load(models_path)
        assert models[0].parameters["canned_response"] == "7"
        assert models[0].parameters["temperature"] == 0.2
        assert models[0].parameters["max_tokens"] == 50
        assert models[0].parameters["top_p"] == 0.9
        assert models[0].parameters["presence_penalty"] == 0.1

        results = Results.git.load(results_path)
        assert len(results) == 2

    def test_models_sort_filter_with_fake_coop(self, monkeypatch, tmp_path):
        import edsl.coop

        monkeypatch.setenv("EDSL_MODEL_CATALOG_CACHE_DIR", str(tmp_path / "model-cache"))

        class FakeCoop:
            api_url = "https://api.example.test"

            def fetch_working_models(self):
                return [
                    {
                        "service": "openai",
                        "model": "expensive",
                        "works_with_text": True,
                        "works_with_images": True,
                        "usd_per_1M_input_tokens": 10,
                        "usd_per_1M_output_tokens": 20,
                    },
                    {
                        "service": "openai",
                        "model": "cheap",
                        "works_with_text": True,
                        "works_with_images": False,
                        "usd_per_1M_input_tokens": 1,
                        "usd_per_1M_output_tokens": 2,
                    },
                ]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        result = CliRunner().invoke(
            cli_module.app,
            ["models", "--service", "openai", "--sort", "input-price"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert [m["model_name"] for m in out["data"]["models"]] == ["cheap", "expensive"]

    def test_models_limit_bounds_sorted_output(self, monkeypatch, tmp_path):
        import edsl.coop

        monkeypatch.setenv("EDSL_MODEL_CATALOG_CACHE_DIR", str(tmp_path / "model-cache"))

        class FakeCoop:
            api_url = "https://api.example.test"

            def fetch_working_models(self):
                return [
                    {
                        "service": "openai", "model": name,
                        "works_with_text": True, "works_with_images": False,
                        "usd_per_1M_input_tokens": price,
                        "usd_per_1M_output_tokens": price * 2,
                    }
                    for name, price in (("medium", 2), ("expensive", 3), ("cheap", 1))
                ]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        result = CliRunner().invoke(
            cli_module.app,
            ["models", "--text", "--sort", "input-price", "--limit", "2"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)["data"]
        assert [m["model_name"] for m in out["models"]] == ["cheap", "medium"]
        assert out["count"] == 2
        assert out["total_count"] == 3
        assert out["filters"]["limit"] == 2

    def test_report_review_profile_selects_latest_vision_models_from_distinct_providers(self):
        available = [
            {"service": "anthropic", "model": "claude-sonnet-4-6", "works_with_images": True},
            {"service": "anthropic", "model": "claude-sonnet-5", "works_with_images": True},
            {"service": "openai", "model": "gpt-5.4-mini", "works_with_images": True},
            {"service": "openai", "model": "gpt-5.5", "works_with_images": True},
            {"service": "openai", "model": "gpt-5-2025-08-07", "works_with_images": True},
            {"service": "google", "model": "gemini-3.1-pro", "works_with_images": True},
            {"service": "google", "model": "gemini-3.2-pro-preview-customtools", "works_with_images": True},
            {"service": "google", "model": "gemini-3.5-pro", "works_with_images": False},
        ]

        selected = _select_model_profile(available, "report-review", 3)

        assert [(item["service"], item["model"]) for item in selected] == [
            ("anthropic", "claude-sonnet-5"),
            ("openai", "gpt-5.5"),
            ("google", "gemini-3.1-pro"),
        ]

    def test_report_review_profile_requires_requested_provider_count(self, monkeypatch, tmp_path):
        import edsl.coop

        monkeypatch.setenv("EDSL_MODEL_CATALOG_CACHE_DIR", str(tmp_path / "model-cache"))

        class FakeCoop:
            api_url = "https://api.example.test"

            def fetch_working_models(self):
                return [{
                    "service": "anthropic", "model": "claude-sonnet-5",
                    "works_with_images": True,
                }]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        result = CliRunner().invoke(
            cli_module.app,
            ["models", "create", "--profile", "report-review", "--count", "3",
             "--output", str(tmp_path / "models.ep")],
        )

        assert result.exit_code == 6, result.output
        assert json.loads(result.output)["error"]["code"] == "MODEL_PROFILE_UNAVAILABLE"


# ---------------------------------------------------------------------------
# CLI smoke flows with fake Coop
# ---------------------------------------------------------------------------

class TestCliSmokeFlows:
    def test_remote_object_and_jobs_flow_with_fake_coop(self, tmp_path, monkeypatch):
        from edsl.results import Results
        import edsl.coop

        error_path = tmp_path / "error.md"
        results_path = tmp_path / "results.ep"

        class FakeSearchResult(list):
            current_page = 1
            total_pages = 1
            page_size = 10
            total_count = 1

        class FakeCoop:
            def __init__(self, url=None, *, interactive=True):
                self.interactive = interactive

            def fetch_working_models(self):
                return [
                    {
                        "service": "openai",
                        "model": "gpt-4o",
                        "works_with_text": True,
                        "works_with_images": True,
                        "usd_per_1M_input_tokens": 2.5,
                        "usd_per_1M_output_tokens": 10.0,
                    }
                ]

            def list(self, **kwargs):
                return FakeSearchResult(
                    [
                        {
                            "uuid": "survey-uuid",
                            "object_type": "survey",
                            "alias": "alice/survey",
                            "visibility": "public",
                        }
                    ]
                )

            def get_metadata(self, identifier):
                assert identifier.endswith("/content/alice/survey")
                return {"uuid": "survey-uuid", "alias": "survey"}

            def get_permissions(self, identifier):
                assert identifier.endswith("/content/alice/survey")
                return {"my_role": "owner", "users": [], "pending": []}

            def update_permissions(self, identifier, **changes):
                assert identifier.endswith("/content/alice/survey")
                return {"my_role": "owner", "users": [{"email": "bob@example.com", "role": "viewer"}]}

            def remote_inference_list(self, **kwargs):
                return [{"uuid": "job-uuid", "status": "completed", "results_uuid": "results-uuid"}]

            def new_remote_inference_get(
                self, job_uuid=None, results_uuid=None, include_json_string=False
            ):
                assert job_uuid == "job-uuid"
                return {
                    "job_uuid": job_uuid,
                    "results_uuid": "results-uuid",
                    "status": "completed",
                }

            def pull(self, identifier, expected_object_type=None):
                assert identifier == "results-uuid"
                assert expected_object_type == "results"
                return Results.example()

            def get_error_report_markdown(self, job_uuid):
                assert job_uuid == "job-uuid"
                return "# Error"

            def remote_inference_results_manifest(self, job_uuid, page_size=100):
                assert job_uuid == "job-uuid"
                return {"job_id": job_uuid, "page_count": 1, "page_size": page_size}

            def remote_inference_results_page(self, job_uuid, page=0, page_size=100):
                assert job_uuid == "job-uuid"
                return {"job_id": job_uuid, "page": page, "interviews": []}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        runner = CliRunner()

        commands = [
            ["models", "--vision"],
            ["search", "--query", "survey"],
            ["objects", "search", "--query", "survey"],
            ["metadata", "alice/survey"],
            ["shared", "alice/survey"],
            ["share", "alice/survey", "--user", "bob@example.com"],
            ["jobs", "list"],
            ["jobs", "status", "job-uuid"],
            ["jobs", "results", "job-uuid", "--output", str(results_path)],
            ["jobs", "errors", "job-uuid", "--output", str(error_path)],
            ["jobs", "manifest", "job-uuid"],
            ["jobs", "page", "job-uuid"],
        ]

        for command in commands:
            result = runner.invoke(cli_module.app, command)
            assert result.exit_code == 0, f"{command}: {result.output}"
            out = json.loads(result.output)
            assert out["status"] == "ok", command

        assert results_path.exists()
        assert error_path.read_text(encoding="utf-8") == "# Error"


# ---------------------------------------------------------------------------
# ep unpack / ep unzip
# ---------------------------------------------------------------------------

class TestPackageHelpers:
    def test_unpack_extracts_package_to_temp_directory(self, tmp_path):
        from edsl.surveys import Survey

        package_path = tmp_path / "survey.ep"
        Survey.example().git.save(package_path)

        result = CliRunner().invoke(cli_module.app, ["unpack", str(package_path)])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        extract_path = Path(out["data"]["path"])
        assert out["status"] == "ok"
        assert out["data"]["package"] == str(package_path)
        assert out["data"]["temp"] is True
        assert out["data"]["object_type"] == "Survey"
        assert "analysis" not in out["data"]
        assert extract_path.is_dir()
        assert (extract_path / "manifest.json").is_file()
        assert (extract_path / ".git").is_dir()

    def test_unzip_alias_extracts_package_to_temp_directory(self, tmp_path):
        from edsl.surveys import Survey

        package_path = tmp_path / "survey.ep"
        Survey.example().git.save(package_path)

        result = CliRunner().invoke(cli_module.app, ["unzip", str(package_path)])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert Path(out["data"]["path"]).is_dir()
        assert out["data"]["object_type"] == "Survey"


# ---------------------------------------------------------------------------
# ep open
# ---------------------------------------------------------------------------

class TestOpen:
    def test_open_survey_json_generates_html_and_opens_browser(self, tmp_path, monkeypatch):
        from edsl.surveys import Survey
        import edsl.cli_commands.open as open_command

        survey_path = tmp_path / "survey.json"
        html_path = tmp_path / "survey.html"
        survey_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")

        opened_urls = []
        monkeypatch.setattr(
            open_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(
            cli_module.app,
            ["open", str(survey_path), "--output", str(html_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["object_type"] == "Survey"
        assert out["data"]["html_path"] == str(html_path)
        assert out["data"]["opened"] is True
        assert opened_urls == [html_path.resolve().as_uri()]
        assert "<html>" in html_path.read_text(encoding="utf-8")

    def test_open_survey_package_generates_html(self, tmp_path, monkeypatch):
        from edsl.surveys import Survey
        import edsl.cli_commands.open as open_command

        package_path = tmp_path / "survey.ep"
        html_path = tmp_path / "survey-package.html"
        survey = Survey.example()
        names = survey.question_names
        survey.add_question_group(names[0], names[0], "intro")
        survey.add_question_group(names[1], names[-1], "details")
        survey.git.save(package_path)

        opened_urls = []
        monkeypatch.setattr(
            open_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(
            cli_module.app,
            ["open", str(package_path), "--output", str(html_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["object_type"] == "Survey"
        assert opened_urls == [html_path.resolve().as_uri()]
        html = html_path.read_text(encoding="utf-8")
        assert "<title>EDSL Survey</title>" in html
        assert "Expected Parrot" in html
        assert "survey-question-table" in html
        assert "Invalid bounds for question group" not in html
        assert "references missing questions" not in html

    def test_open_survey_package_ref_generates_historical_html(
        self, tmp_path, monkeypatch
    ):
        from edsl import QuestionFreeText
        from edsl.surveys import Survey
        import edsl.cli_commands.open as open_command

        package_path = tmp_path / "survey.ep"
        html_path = tmp_path / "survey-old.html"
        first_survey = Survey(
            [QuestionFreeText(question_name="first", question_text="First?")]
        )
        first = first_survey.git.save(package_path, message="initial")
        second_survey = first_survey.add_question(
            QuestionFreeText(question_name="second", question_text="Second?")
        )
        second_survey.git.save(package_path, message="second")

        opened_urls = []
        monkeypatch.setattr(
            open_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(
            cli_module.app,
            [
                "open",
                str(package_path),
                "--ref",
                first["commit"],
                "--output",
                str(html_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["ref"] == first["commit"]
        assert opened_urls == [html_path.resolve().as_uri()]
        html = html_path.read_text(encoding="utf-8")
        assert '"name": "first"' in html
        assert '"name": "second"' not in html
        assert first["commit"][:8] in html

    def test_open_jobs_package_generates_html(self, tmp_path, monkeypatch):
        from edsl import Agent, AgentList, Jobs, Model, ModelList, Scenario, ScenarioList
        from edsl.questions import QuestionFreeText
        from edsl.surveys import Survey
        import edsl.cli_commands.open as open_command

        job = Jobs(
            survey=Survey(
                [
                    QuestionFreeText(
                        question_name="name",
                        question_text="What is your name in {{ period }}?",
                    )
                ]
            ),
            agents=AgentList([Agent(traits={"status": "Joyful"})]),
            models=ModelList([Model("test", canned_response="SPAM!")]),
            scenarios=ScenarioList([Scenario({"period": "morning"})]),
        )
        package_path = tmp_path / "jobs.ep"
        html_path = tmp_path / "jobs.html"
        job.git.save(package_path)
        job.git._write_coop_info_and_commit(
            {
                "uuid": "jobs-uuid",
                "url": "https://www.expectedparrot.com/content/jobs-uuid",
                "alias_url": "https://www.expectedparrot.com/content/alice/shared-jobs",
                "alias": "shared-jobs",
                "description": "A shared jobs object",
                "owner": "alice",
            },
            message="Add Coop info",
        )

        opened_urls = []
        monkeypatch.setattr(
            open_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(
            cli_module.app,
            ["open", str(package_path), "--output", str(html_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["object_type"] == "Jobs"
        assert opened_urls == [html_path.resolve().as_uri()]
        html = html_path.read_text(encoding="utf-8")
        assert "EDSL Jobs" in html
        assert "Expected Parrot" in html
        assert "Expected Parrot Server" in html
        assert "remote-meta" in html
        assert "copy-mini" in html
        assert "object alias" in html
        assert "owner" in html
        assert "jobs-uuid" in html
        assert "alice/shared-jobs" in html
        assert "alias URL" in html
        assert "https://www.expectedparrot.com/content/alice/shared-jobs" in html
        assert "shared-jobs" in html
        assert "A shared jobs object" in html
        assert "alice" in html
        assert '"href": "https://www.expectedparrot.com/content/jobs-uuid"' in html
        assert 'target="_blank"' in html
        assert "Jobs sections" in html
        assert "data-view-tab=\"survey\"" in html
        assert "data-view-tab=\"agents\"" in html
        assert "data-view-tab=\"scenarios\"" in html
        assert "data-view-tab=\"models\"" in html
        assert "What is your name in {{ period }}?" in html

    def test_open_results_package_generates_html(self, tmp_path, monkeypatch):
        from edsl.results import Results
        import edsl.cli_commands.open as open_command

        package_path = tmp_path / "results.ep"
        html_path = tmp_path / "results.html"
        Results.example().git.save(package_path)

        opened_urls = []
        monkeypatch.setattr(
            open_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(
            cli_module.app,
            ["open", str(package_path), "--output", str(html_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["object_type"] == "Results"
        assert opened_urls == [html_path.resolve().as_uri()]
        html = html_path.read_text(encoding="utf-8")
        assert "<title>Results</title>" in html
        assert "Expected Parrot" in html
        assert "collection-table" in html
        assert "<table" in html

    def test_open_scenario_list_package_generates_html(self, tmp_path, monkeypatch):
        from edsl import ScenarioList
        import edsl.cli_commands.open as open_command

        package_path = tmp_path / "scenario_list.ep"
        html_path = tmp_path / "scenario-list.html"
        ScenarioList.example().git.save(package_path)

        opened_urls = []
        monkeypatch.setattr(
            open_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(
            cli_module.app,
            ["open", str(package_path), "--output", str(html_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["object_type"] == "ScenarioList"
        assert opened_urls == [html_path.resolve().as_uri()]
        html = html_path.read_text(encoding="utf-8")
        assert "<title>EDSL ScenarioList</title>" in html
        assert "Expected Parrot" in html
        assert "scenario-table" in html
        assert "<table" in html

    def test_open_model_list_package_generates_html(self, tmp_path, monkeypatch):
        from edsl import ModelList
        import edsl.cli_commands.open as open_command

        package_path = tmp_path / "models.ep"
        html_path = tmp_path / "models.html"
        ModelList.example().git.save(package_path)

        opened_urls = []
        monkeypatch.setattr(
            open_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(
            cli_module.app,
            ["open", str(package_path), "--output", str(html_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["object_type"] == "ModelList"
        assert opened_urls == [html_path.resolve().as_uri()]
        html = html_path.read_text(encoding="utf-8")
        assert "<title>EDSL ModelList</title>" in html
        assert "Expected Parrot" in html
        assert "collection-table" in html
        assert "<table" in html


# ---------------------------------------------------------------------------
# ep info
# ---------------------------------------------------------------------------

class TestInfo:
    def test_info_returns_version(self):
        out = run_cli("info")
        data = out["data"]
        assert "version" in data
        assert isinstance(data["version"], str)

    def test_info_returns_config(self):
        out = run_cli("info")
        data = out["data"]
        assert "config" in data
        assert isinstance(data["config"], dict)

    def test_info_returns_api_key_configured(self):
        out = run_cli("info")
        data = out["data"]
        assert "api_key_configured" in data
        assert isinstance(data["api_key_configured"], bool)


# ---------------------------------------------------------------------------
# ep schema
# ---------------------------------------------------------------------------

class TestSchemaList:
    def test_returns_object_and_question_types(self):
        out = run_cli("schema", "list")
        data = out["data"]
        assert "object_types" in data
        assert "question_types" in data
        assert isinstance(data["object_types"], list)
        assert isinstance(data["question_types"], list)

    def test_core_objects_present(self):
        out = run_cli("schema", "list")
        names = [t["name"] for t in out["data"]["object_types"]]
        for expected in ["Agent", "AgentList", "Scenario", "ScenarioList", "Survey", "Model", "Jobs", "Results"]:
            assert expected in names, f"{expected} missing from schema list"

    def test_question_types_present(self):
        out = run_cli("schema", "list")
        names = [t["name"] for t in out["data"]["question_types"]]
        assert "free_text" in names
        assert "multiple_choice" in names

    def test_each_entry_has_description(self):
        out = run_cli("schema", "list")
        for entry in out["data"]["object_types"] + out["data"]["question_types"]:
            assert "name" in entry
            assert "description" in entry


class TestSchemaShow:
    def test_show_agent(self):
        out = run_cli("schema", "show", "--class", "Agent")
        data = out["data"]
        assert data["type"] == "Agent"
        assert "example" in data
        assert "edsl_class_name" in data["example"]

    def test_show_scenario_list(self):
        out = run_cli("schema", "show", "--class", "ScenarioList")
        data = out["data"]
        assert data["type"] == "ScenarioList"
        assert "scenarios" in data["example"]

    def test_show_question_type(self):
        out = run_cli("schema", "show", "--question_type", "multiple_choice")
        data = out["data"]
        assert "example" in data
        assert "question_options" in data["example"]

    def test_show_free_text(self):
        out = run_cli("schema", "show", "--question_type", "free_text")
        data = out["data"]
        assert data["example"]["question_type"] == "free_text"

    def test_unknown_type_errors(self):
        out = run_cli("schema", "show", "--class", "nonexistent", expect_exit=3)
        assert out["status"] == "error"
        assert out["error"]["code"] == "NOT_FOUND"

    def test_no_args_errors(self):
        out = run_cli("schema", "show", expect_exit=2)
        assert out["status"] == "error"


class TestSchemaError:
    def test_error_schema(self):
        out = run_cli("schema", "error")
        data = out["data"]
        assert "exit_codes" in data
        assert "known_error_codes" in data
        assert "envelope" in data


# ---------------------------------------------------------------------------
# ep validate
# ---------------------------------------------------------------------------

class TestValidate:
    def test_valid_free_text(self):
        q = json.dumps({"type": "free_text", "question_name": "q0", "question_text": "Hello?"})
        out = run_cli("validate", "--json_data", q)
        assert out["data"]["valid"] is True
        assert out["data"]["object_type"] == "question"

    def test_validate_accepts_json_alias(self):
        q = json.dumps({"type": "free_text", "question_name": "q0", "question_text": "Hello?"})
        out = run_cli("validate", "--json", q)
        assert out["data"]["valid"] is True
        assert out["data"]["object_type"] == "question"

    def test_auto_generated_name_warning(self):
        q = json.dumps({"type": "free_text", "question_text": "Hello?"})
        out = run_cli("validate", "--json_data", q)
        assert out["data"]["valid"] is True
        assert any(w["code"] == "AUTO_GENERATED_NAME" for w in out["warnings"])

    def test_invalid_type_errors(self):
        q = json.dumps({"type": "nonexistent", "question_text": "Hi"})
        out = run_cli("validate", "--json_data", q, expect_exit=5)
        assert out["status"] == "error"

    def test_validate_from_file(self):
        q = {"type": "free_text", "question_name": "q0", "question_text": "Hello?"}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(q, f)
            f.flush()
            out = run_cli("validate", "--file", f.name)
            assert out["data"]["valid"] is True

    @pytest.mark.parametrize("survey_format", ["json", "json.gz", "ep"])
    def test_validate_survey_with_instruction(self, tmp_path, survey_format):
        import gzip

        from edsl.instructions import Instruction
        from edsl.questions import QuestionFreeText
        from edsl.surveys import Survey

        survey = Survey(
            [
                Instruction(name="intro", text="Please answer carefully."),
                QuestionFreeText(question_name="q0", question_text="Say hello."),
            ]
        )
        survey_path = tmp_path / f"survey.{survey_format}"
        if survey_format == "ep":
            survey.git.save(survey_path)
        elif survey_format == "json.gz":
            with gzip.open(survey_path, "wt", encoding="utf-8") as f:
                json.dump(survey.to_dict(), f)
        else:
            survey_path.write_text(json.dumps(survey.to_dict()), encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app, ["validate", "--file", str(survey_path)]
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["valid"] is True
        assert out["data"]["object_type"] == "survey"

    def test_validate_from_stdin(self):
        q = json.dumps({"type": "free_text", "question_name": "q0", "question_text": "Hello?"})
        out = run_cli("validate", stdin_data=q)
        assert out["data"]["valid"] is True

    def test_no_input_errors(self):
        out = run_cli("validate", expect_exit=2)
        assert out["status"] == "error"
        assert out["error"]["code"] == "USAGE_ERROR"

    def test_invalid_json_errors(self):
        out = run_cli("validate", "--json_data", "{bad json", expect_exit=2)
        assert out["status"] == "error"
        assert out["error"]["code"] == "INVALID_JSON"

    def test_validate_lightweight_job(self):
        job = json.dumps({
            "questions": [
                {"type": "free_text", "question_name": "q0", "question_text": "Hi"}
            ]
        })
        out = run_cli("validate", "--json_data", job)
        assert out["data"]["valid"] is True
        assert out["data"]["object_type"] == "job_lightweight"

    def test_normalized_output(self):
        q = json.dumps({"type": "free_text", "question_text": "Hello?"})
        out = run_cli("validate", "--json_data", q)
        normalized = out["data"]["normalized"]
        assert normalized["question_name"] == "q0"
        assert normalized["type"] == "free_text"


# ---------------------------------------------------------------------------
# ep models
# ---------------------------------------------------------------------------

class TestModels:
    def test_saved_judgment_model_settings(self, tmp_path):
        from edsl import ModelList
        from edsl.evaluations.model import JudgmentModel

        source = tmp_path / "judges.ep"
        ModelList([JudgmentModel()]).git.save(source, sync_coop=False)
        runner = CliRunner()
        result = runner.invoke(cli_module.app, ["inspect", str(source)])
        assert result.exit_code == 0, result.output
        model, = json.loads(result.stdout)["data"]["models"]
        assert model == {"model_name": "jev-latest", "service_name": "typesafe", "parameters": {}}
        target = tmp_path / "judges.csv"
        result = runner.invoke(cli_module.app, ["models", "export", str(source), "--output", str(target)])
        assert result.exit_code == 0, result.output
        assert "typesafe" in target.read_text()

    def test_inspect_saved_model_conditions(self, tmp_path):
        from edsl import Model, ModelList

        models = ModelList([
            Model("gpt-4o-mini", service_name="openai", temperature=t, max_tokens=n)
            for t, n in [(0, 128), (0.8, 128), (0, 256), (0, 512)]
        ])
        path = tmp_path / "lineup.ep"
        models.git.save(path)
        for options, shown in [([], 3), (["--sample", "0"], 0), (["--sample", "8"], 4)]:
            result = CliRunner().invoke(cli_module.app, ["inspect", str(path), *options])
            assert result.exit_code == 0, result.output
            data = json.loads(result.stdout)["data"]
            assert data["model_count"] == 4
            assert data["sample_count"] == shown
            assert data["models_not_shown"] == 4 - shown
            assert data["models"] == [
                {"model_name": model.model, "service_name": "openai", "parameters": model.parameters}
                for model in models[:shown]
            ]

    def test_model_settings_csv(self, tmp_path):
        import csv
        from edsl import Model, ModelList

        first = Model("test", canned_response="one, two")
        second = Model("test", canned_response="three")
        second.parameters.update({"details": [1, "two"], "model_name": "custom"})
        source = tmp_path / "models.ep"
        ModelList([first, second]).git.save(source)
        original = source.read_bytes()
        target = tmp_path / "nested" / "handoff.csv"
        args = ["models", "export", str(source), "--output", str(target)]
        fields = ["model_name", "canned_response", "details", "parameters.model_name"]
        selection = [arg for field in fields for arg in ("--column", field)]
        runner = CliRunner()
        result = runner.invoke(cli_module.app, args + selection)
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["data"]["columns"] == fields
        with target.open(newline="") as stream:
            assert list(csv.reader(stream)) == [
                fields, ["test", "one, two", "", ""], ["test", "three", '[1, "two"]', "custom"]
            ]
        exported = target.read_bytes()
        result = runner.invoke(cli_module.app, args + ["--column", "missing"])
        assert result.exit_code == 2
        assert "canned_response" in json.loads(result.stdout)["error"]["suggestion"]
        assert target.read_bytes() == exported
        assert runner.invoke(cli_module.app, args[:-1] + [str(source)]).exit_code == 2
        assert source.read_bytes() == original

    def test_model_settings_export_empty_and_wrong_type(self, tmp_path):
        from edsl import ModelList, Survey

        source = tmp_path / "models.json"
        source.write_text(json.dumps(ModelList([]).to_dict()))
        target = tmp_path / "settings.csv"
        runner = CliRunner()
        args = ["models", "export", str(source), "--output", str(target)]
        result = runner.invoke(cli_module.app, args)
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["data"]["row_count"] == 0
        assert target.read_text().splitlines() == ["model_name,service_name"]
        source.write_text(json.dumps(Survey.example().to_dict()))
        result = runner.invoke(cli_module.app, args)
        assert result.exit_code == 2
        assert "Survey" in json.loads(result.stdout)["error"]["message"]
        assert target.read_text().splitlines() == ["model_name,service_name"]

    def test_inspect_masks_model_authentication_parameters(self):
        from edsl.cli_commands.models import _inspection_parameters

        assert _inspection_parameters({
            "max_tokens": 128,
            "stop_token": "</s>",
            "extra_headers": {"Authorization": "example"},
            "options": [{"api-key": "example", "top_p": 0}],
        }) == {
            "max_tokens": 128,
            "stop_token": "</s>",
            "extra_headers": "***",
            "options": [{"api-key": "***", "top_p": 0}],
        }

    @pytest.fixture
    def fake_model_catalog(self, monkeypatch, tmp_path):
        import edsl.coop

        monkeypatch.setenv("EDSL_MODEL_CATALOG_CACHE_DIR", str(tmp_path / "model-cache"))

        class FakeCoop:
            api_url = "https://api.example.test"

            def fetch_working_models(self):
                return [
                    {
                        "service": "openai",
                        "model": "gpt-4o",
                        "works_with_text": True,
                        "works_with_images": True,
                        "usd_per_1M_input_tokens": 2.5,
                        "usd_per_1M_output_tokens": 10.0,
                    },
                    {
                        "service": "openai",
                        "model": "gpt-text-only",
                        "works_with_text": True,
                        "works_with_images": False,
                        "usd_per_1M_input_tokens": 1.0,
                        "usd_per_1M_output_tokens": 2.0,
                    },
                    {
                        "service": "anthropic",
                        "model": "claude-3-5-sonnet",
                        "works_with_text": True,
                        "works_with_images": True,
                        "usd_per_1M_input_tokens": 3.0,
                        "usd_per_1M_output_tokens": 15.0,
                    },
                ]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

    def test_models_seeded_sample_is_stable_across_catalog_order_and_sort(self, fake_model_catalog, monkeypatch):
        import edsl.coop

        runner = CliRunner()
        args = ["models", "--text", "--sample", "2", "--seed", "42"]
        first = runner.invoke(cli_module.app, args)
        assert first.exit_code == 0, first.output
        data = json.loads(first.output)["data"]
        identities = lambda rows: {(m["service_name"], m["model_name"]) for m in rows}
        selected = identities(data["models"])
        assert len(selected) == data["count"] == 2
        assert data["total_count"] == 3
        assert data["filters"]["sample"] == 2
        assert data["filters"]["seed"] == 42

        repeated = runner.invoke(cli_module.app, args)
        assert repeated.exit_code == 0, repeated.output
        assert json.loads(repeated.output)["data"]["models"] == data["models"]
        original = edsl.coop.Coop.fetch_working_models
        monkeypatch.setattr(edsl.coop.Coop, "fetch_working_models", lambda self: list(reversed(original(self))))
        reordered = runner.invoke(cli_module.app, [*args, "--refresh", "--sort", "input-price"])
        assert reordered.exit_code == 0, reordered.output
        rows = json.loads(reordered.output)["data"]["models"]
        assert identities(rows) == selected
        assert [m["usd_per_1M_input_tokens"] for m in rows] == sorted(m["usd_per_1M_input_tokens"] for m in rows)

    def test_models_sample_applies_filters_first(self, fake_model_catalog):
        result = CliRunner().invoke(cli_module.app, ["models", "--service", "openai", "--no-vision", "--sample", "1", "--seed", "0"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["count"] == data["total_count"] == 1
        assert data["models"][0]["model_name"] == "gpt-text-only"

    @pytest.mark.parametrize("args", [
        ["--sample", "4"],
        ["--service", "missing", "--sample", "1"],
        ["--sample", "1", "--limit", "1"],
        ["--seed", "42"],
        ["--sample", "0"],
    ])
    def test_models_sample_rejects_invalid_requests(self, fake_model_catalog, args):
        result = CliRunner().invoke(cli_module.app, ["models", *args])
        assert result.exit_code == cli_module.EXIT_USAGE
        assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"

    def test_models_returns_list(self, fake_model_catalog):
        result = CliRunner().invoke(cli_module.app, ["models"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        data = out["data"]
        assert "models" in data
        assert isinstance(data["models"], list)
        assert len(data["models"]) == 3
        assert data["source"] == "expected_parrot"
        assert data["cache"]["hit"] is False
        assert data["count"] == 3
        assert data["filters"] == {
            "service": None,
            "search": None,
            "text": None,
            "vision": None,
            "sort": "service",
            "limit": None,
            "sample": None,
            "seed": None,
        }

    def test_model_entries_have_fields(self, fake_model_catalog):
        result = CliRunner().invoke(cli_module.app, ["models"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        models = out["data"]["models"]
        if models:
            m = models[0]
            assert "model_name" in m
            assert "service_name" in m
            assert "configured" in m
            assert "works_with_text" in m
            assert "works_with_images" in m
            assert "usd_per_1M_input_tokens" in m
            assert "usd_per_1M_output_tokens" in m

    def test_models_sorted(self, fake_model_catalog):
        result = CliRunner().invoke(cli_module.app, ["models"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        models = out["data"]["models"]
        keys = [(m["service_name"], m["model_name"]) for m in models]
        assert keys == sorted(keys)

    def test_models_filters_remote_catalog(self, fake_model_catalog):
        result = CliRunner().invoke(
            cli_module.app,
            ["models", "--service", "openai", "--search", "4o"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["source"] == "expected_parrot"
        assert out["data"]["count"] == 1
        assert out["data"]["filters"] == {
            "service": "openai",
            "search": "4o",
            "text": None,
            "vision": None,
            "sort": "service",
            "limit": None,
            "sample": None,
            "seed": None,
        }
        assert out["data"]["models"] == [
            {
                "model_name": "gpt-4o",
                "service_name": "openai",
                "configured": False,
                "works_with_text": True,
                "works_with_images": True,
                "usd_per_1M_input_tokens": 2.5,
                "usd_per_1M_output_tokens": 10.0,
            }
        ]

    def test_models_reuses_cached_remote_catalog(self, monkeypatch, tmp_path):
        import edsl.coop

        monkeypatch.setenv("EDSL_MODEL_CATALOG_CACHE_DIR", str(tmp_path / "model-cache"))
        calls = 0

        class FakeCoop:
            api_url = "https://api.example.test"

            def fetch_working_models(self):
                nonlocal calls
                calls += 1
                return [{
                    "service": "openai", "model": "gpt-test",
                    "works_with_text": True, "works_with_images": False,
                    "usd_per_1M_input_tokens": 1.0,
                    "usd_per_1M_output_tokens": 2.0,
                }]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        first = CliRunner().invoke(cli_module.app, ["models", "--search", "gpt"])
        second = CliRunner().invoke(cli_module.app, ["models", "--search", "test"])

        assert first.exit_code == second.exit_code == 0
        assert calls == 1
        assert json.loads(first.output)["data"]["cache"]["hit"] is False
        assert json.loads(second.output)["data"]["cache"]["hit"] is True

    def test_models_refresh_bypasses_cache(self, monkeypatch, tmp_path):
        import edsl.coop

        monkeypatch.setenv("EDSL_MODEL_CATALOG_CACHE_DIR", str(tmp_path / "model-cache"))
        calls = 0

        class FakeCoop:
            api_url = "https://api.example.test"

            def fetch_working_models(self):
                nonlocal calls
                calls += 1
                return []

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        first = CliRunner().invoke(cli_module.app, ["models"])
        second = CliRunner().invoke(cli_module.app, ["models", "--refresh"])

        assert first.exit_code == second.exit_code == 0
        assert calls == 2
        assert json.loads(second.output)["data"]["cache"]["hit"] is False

    def test_models_filters_by_capability(self, fake_model_catalog):
        result = CliRunner().invoke(
            cli_module.app,
            ["models", "--service", "openai", "--vision"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["filters"]["vision"] is True
        assert [m["model_name"] for m in out["data"]["models"]] == ["gpt-4o"]

        result = CliRunner().invoke(
            cli_module.app,
            ["models", "--service", "openai", "--no-vision"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert [m["model_name"] for m in out["data"]["models"]] == ["gpt-text-only"]

    def test_models_create_model_list_package(self, tmp_path):
        from edsl.language_models import ModelList

        output_path = tmp_path / "models.ep"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "models",
                "create",
                "--model",
                "test",
                "--service",
                "test",
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["object_type"] == "ModelList"
        assert out["data"]["model_count"] == 1
        assert out["data"]["saved"]["format"] == "ep"
        loaded = ModelList.git.load(output_path)
        assert len(loaded) == 1

    def test_models_create_with_canned_response(self, tmp_path):
        from edsl.language_models import ModelList

        output_path = tmp_path / "test-models.ep"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "models",
                "create",
                "--model",
                "test",
                "--canned-response",
                "ok",
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["models"][0]["model_name"] == "test"
        assert out["data"]["models"][0]["service_name"] == "test"
        assert out["data"]["models"][0]["canned_response"] == "ok"
        assert out["data"]["models"][0]["parameters"]["canned_response"] == "ok"
        loaded = ModelList.git.load(output_path)
        assert len(loaded) == 1
        assert loaded[0].parameters["canned_response"] == "ok"

    def test_models_create_with_config_parameters(self, tmp_path):
        from edsl.language_models import ModelList

        output_path = tmp_path / "models.ep"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "models",
                "create",
                "--model",
                "test",
                "--canned-response",
                "ok",
                "--temperature",
                "0.3",
                "--max-tokens",
                "25",
                "--top-p",
                "0.8",
                "--parameter",
                "presence_penalty=0.2",
                "--parameter",
                'metadata={"purpose":"test"}',
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        params = out["data"]["models"][0]["parameters"]
        assert params["canned_response"] == "ok"
        assert params["temperature"] == 0.3
        assert params["max_tokens"] == 25
        assert params["top_p"] == 0.8
        assert params["presence_penalty"] == 0.2
        assert params["metadata"] == {"purpose": "test"}

        loaded = ModelList.git.load(output_path)
        assert loaded[0].parameters["temperature"] == 0.3
        assert loaded[0].parameters["max_tokens"] == 25
        assert loaded[0].parameters["top_p"] == 0.8
        assert loaded[0].parameters["presence_penalty"] == 0.2
        assert loaded[0].parameters["metadata"] == {"purpose": "test"}

    def test_models_create_with_per_model_specs(self, tmp_path):
        from edsl.language_models import ModelList

        output_path = tmp_path / "models.ep"
        result = CliRunner().invoke(
            cli_module.app,
            [
                "models",
                "create",
                "--model-spec",
                '{"model":"test","service":"test","parameters":{"canned_response":"claude"}}',
                "--model-spec",
                '{"model":"test","service_name":"test","parameters":{"canned_response":"gpt","reasoning_effort":"high"}}',
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["model_count"] == 2
        assert out["data"]["models"][0]["service_name"] == "test"
        assert out["data"]["models"][0]["parameters"]["canned_response"] == "claude"
        assert out["data"]["models"][1]["service_name"] == "test"
        assert out["data"]["models"][1]["parameters"]["canned_response"] == "gpt"
        assert out["data"]["models"][1]["parameters"]["reasoning_effort"] == "high"

        loaded = ModelList.git.load(output_path)
        assert len(loaded) == 2
        assert loaded[1].parameters["reasoning_effort"] == "high"

    def test_models_create_model_spec_inherits_global_service(self, tmp_path):
        result = CliRunner().invoke(
            cli_module.app,
            [
                "models",
                "create",
                "--service",
                "test",
                "--model-spec",
                '{"model":"test","parameters":{"canned_response":"ok"}}',
                "--output",
                str(tmp_path / "models.ep"),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["models"][0]["service_name"] == "test"

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            ([], "Provide at least one --model or --model-spec"),
            (["--model-spec", "not-json"], "Invalid --model-spec JSON"),
            (["--model-spec", "[]"], "--model-spec must be a JSON object"),
            (["--model-spec", '{"service":"test"}'], 'requires a non-empty string "model"'),
            (
                ["--model-spec", '{"model":"test","parameters":[]}'],
                '"parameters" must be a JSON object',
            ),
        ],
    )
    def test_models_create_rejects_invalid_model_specs(self, tmp_path, args, message):
        result = CliRunner().invoke(
            cli_module.app,
            ["models", "create", *args, "--output", str(tmp_path / "models.ep")],
        )

        assert result.exit_code == 2, result.output
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert message in out["error"]["message"]


# ---------------------------------------------------------------------------
# ep search
# ---------------------------------------------------------------------------

class TestSearch:
    @pytest.mark.parametrize("search_args", [
        ["search", "--query", "economic policy"],
        ["objects", "search", "economic policy"],
        ["objects", "search", "economic", "policy"],
    ])
    def test_search_lists_shared_objects(self, monkeypatch, search_args):
        import edsl.coop

        class FakeSearchResult(list):
            current_page = 2
            total_pages = 4
            page_size = 5
            total_count = 19

        class FakeCoop:
            def __init__(self, *, interactive):
                assert interactive is False

            def list(self, **kwargs):
                assert kwargs == {
                    "page": 2,
                    "page_size": 5,
                    "community": True,
                    "search_query": "economic policy",
                    "object_type": "survey",
                    "visibility": "public",
                }
                return FakeSearchResult([
                    {
                        "uuid": "survey-uuid",
                        "object_type": "survey",
                        "alias": "alice/economics",
                        "description": "Economics survey",
                        "visibility": "public",
                    }
                ])

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                *search_args,
                "--type",
                "survey",
                "--visibility",
                "public",
                "--community",
                "--page",
                "2",
                "--page_size",
                "5",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["warnings"] == []
        assert out["data"]["page"] == 2
        assert out["data"]["page_size"] == 5
        assert out["data"]["returned_count"] == 1
        assert out["data"]["current_page"] == 2
        assert out["data"]["total_pages"] == 4
        assert out["data"]["total_count"] == 19
        assert out["data"]["query"] == "economic policy"
        assert out["data"]["type"] == "survey"
        assert out["data"]["visibility"] == "public"
        assert out["data"]["community"] is True
        assert out["data"]["objects"] == [
            {
                "uuid": "survey-uuid",
                "object_type": "survey",
                "alias": "alice/economics",
                "description": "Economics survey",
                "visibility": "public",
            }
        ]

    @pytest.mark.parametrize("exc_name", ["ConnectionError", "Timeout"])
    def test_search_network_failure(self, monkeypatch, exc_name):
        import edsl.coop
        import requests

        class OfflineCoop:
            def __init__(self, *, interactive):
                assert interactive is False

            def list(self, **kwargs):
                raise getattr(requests.exceptions, exc_name)("unreachable")

        monkeypatch.setattr(edsl.coop, "Coop", OfflineCoop)
        result = CliRunner().invoke(cli_module.app, ["objects", "search", "survey", "--community"])
        assert result.exit_code == 6
        payload = json.loads(result.output)
        assert payload["error"]["code"] == "SEARCH_ERROR"
        assert "network access" in payload["error"]["suggestion"]

    def test_rejects_duplicate_query(self):
        result = CliRunner().invoke(cli_module.app, ["objects", "search", "a", "-q", "b"])
        assert result.exit_code == 2
        assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"

    @pytest.mark.parametrize(("args", "kwargs", "expect_hint"), [
        ([], {}, True),
        (["--visibility", "public"], {"visibility": "public"}, True),
        (["--community"], {"community": True}, False),
        (["--page", "2"], {"page": 2}, False),
        (["--visibility", "private"], {"visibility": "private"}, False),
    ])
    def test_empty_search_scope_hint(self, monkeypatch, args, kwargs, expect_hint):
        import edsl.coop

        expected = {"community": False, "page": 1, "page_size": 10, **kwargs}

        class FakeCoop:
            def __init__(self, *, interactive):
                assert interactive is False

            def list(self, **params):
                assert params == expected
                return []

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        result = CliRunner().invoke(cli_module.app, ["search", *args])
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["data"]["objects"] == []
        assert any("--community" in hint for hint in payload["warnings"]) == expect_hint


# ---------------------------------------------------------------------------
# ep auth
# ---------------------------------------------------------------------------

class TestAuthStatus:
    def test_auth_status_returns_fields(self):
        out = run_cli("auth", "status")
        data = out["data"]
        assert "authenticated" in data
        assert "api_key_source" in data
        assert data["api_key_source"] in ("environment", "stored", "none")
        assert data["key_status"] in ("valid", "rejected", "missing", "unchecked")

    @pytest.mark.parametrize("status_code, key_status, authenticated", [
        (200, "valid", True),
        (401, "rejected", False),
        (503, "unchecked", True),
        (None, "unchecked", True),
    ])
    def test_auth_status_reports_server_answer(
        self, monkeypatch, status_code, key_status, authenticated
    ):
        import requests
        from edsl.coop import Coop

        def respond(self, **_kwargs):
            if status_code is None:
                raise requests.ConnectionError("offline")
            response = requests.Response()
            response.status_code = status_code
            response._content = json.dumps(
                {"username": "maya"} if status_code == 200
                else {"detail": "The API key you provided is invalid."
                      if status_code == 401 else "Unavailable"}
            ).encode()
            return response

        def no_login(*_args, **_kwargs):
            pytest.fail("auth status must not wait for a browser login")

        monkeypatch.setenv("EXPECTED_PARROT_API_KEY", "ep_test_key")
        monkeypatch.setattr(Coop, "_send_server_request", respond)
        monkeypatch.setattr(Coop, "_poll_for_api_key", no_login)
        result = CliRunner().invoke(cli_module.app, ["auth", "status"])

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["key_status"] == key_status
        assert data["authenticated"] is authenticated
        assert data["username"] == ("maya" if status_code == 200 else None)


class TestAuthBalance:
    def test_auth_balance_returns_expected_parrot_balance(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def __init__(self, api_key=None):
                self.api_key = api_key

            def get_balance(self):
                assert self.api_key == "ep_test_key"
                return {"credits": 123.45, "usage_history": []}

        monkeypatch.setenv("EXPECTED_PARROT_API_KEY", "ep_test_key")
        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["auth", "balance"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["credits"] == 123.45
        assert out["data"]["usage_history"] == []

    def test_top_level_balance_alias_returns_expected_parrot_balance(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def __init__(self, api_key=None):
                self.api_key = api_key

            def get_balance(self):
                assert self.api_key == "ep_test_key"
                return {"credits": 99}

        monkeypatch.setenv("EXPECTED_PARROT_API_KEY", "ep_test_key")
        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["balance"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["credits"] == 99

    def test_auth_balance_requires_api_key(self, monkeypatch):
        monkeypatch.delenv("EXPECTED_PARROT_API_KEY", raising=False)

        result = CliRunner().invoke(cli_module.app, ["auth", "balance"])

        assert result.exit_code == cli_module.EXIT_AUTH
        out = json.loads(result.output)
        assert out["status"] == "error"
        assert out["error"]["code"] == "AUTH_REQUIRED"


class TestBalanceAlert:
    ALERT = {
        "enabled": True,
        "threshold_usd": 10.0,
        "threshold_credits": 1000.0,
        "credits_per_usd": 100.0,
    }

    def _fake_coop(self, monkeypatch, calls):
        import edsl.coop

        alert = self.ALERT

        class FakeCoop:
            def __init__(self, api_key=None):
                assert api_key == "ep_test_key"

            def get_balance(self):
                calls.append(("get_balance",))
                return {"credits": 99}

            def get_low_balance_alert(self):
                calls.append(("get",))
                return alert

            def update_low_balance_alert(self, enabled=None, threshold_usd=None):
                calls.append(("update", enabled, threshold_usd))
                return {**alert, "enabled": enabled, "threshold_usd": threshold_usd}

        monkeypatch.setenv("EXPECTED_PARROT_API_KEY", "ep_test_key")
        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

    def test_without_options_shows_the_setting(self, monkeypatch):
        calls = []
        self._fake_coop(monkeypatch, calls)

        result = CliRunner().invoke(cli_module.app, ["balance", "alert"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"] == self.ALERT
        # The balance group doesn't also print the balance.
        assert calls == [("get",)]

    def test_options_update_the_setting(self, monkeypatch):
        calls = []
        self._fake_coop(monkeypatch, calls)

        result = CliRunner().invoke(
            cli_module.app, ["balance", "alert", "--off", "--threshold", "25.5"]
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["enabled"] is False
        assert out["data"]["threshold_usd"] == 25.5
        assert calls == [("update", False, 25.5)]

    def test_threshold_alone_leaves_enabled_unset(self, monkeypatch):
        calls = []
        self._fake_coop(monkeypatch, calls)

        result = CliRunner().invoke(
            cli_module.app, ["balance", "alert", "--threshold", "25"]
        )

        assert result.exit_code == 0, result.output
        assert calls == [("update", None, 25.0)]

    def test_server_error_is_reported(self, monkeypatch):
        import edsl.coop

        class FailingCoop:
            def __init__(self, api_key=None):
                pass

            def update_low_balance_alert(self, enabled=None, threshold_usd=None):
                raise RuntimeError("Input should be greater than or equal to 1")

        monkeypatch.setenv("EXPECTED_PARROT_API_KEY", "ep_test_key")
        monkeypatch.setattr(edsl.coop, "Coop", FailingCoop)

        result = CliRunner().invoke(
            cli_module.app, ["balance", "alert", "--threshold", "0.5"]
        )

        assert result.exit_code == cli_module.EXIT_REMOTE
        out = json.loads(result.output)
        assert out["error"]["code"] == "BALANCE_ALERT_ERROR"

    def test_requires_api_key(self, monkeypatch):
        monkeypatch.delenv("EXPECTED_PARROT_API_KEY", raising=False)

        result = CliRunner().invoke(cli_module.app, ["balance", "alert"])

        assert result.exit_code == cli_module.EXIT_AUTH
        out = json.loads(result.output)
        assert out["error"]["code"] == "AUTH_REQUIRED"


def test_edit_pushes_local_content_without_prompting(tmp_path, monkeypatch):
    from edsl import Survey
    from edsl.cli_commands import edit
    from edsl.coop import Coop
    from requests import Response

    path = tmp_path / "local.ep"
    survey = Survey.example()
    survey.git.save(path, sync_coop=False)
    load = edit.load_git_object
    def load_local(path, *, sync_coop):
        assert sync_coop is False
        return load(path, sync_coop=sync_coop)

    def push(accessor, **kwargs):
        print("Server diagnostic")
        response = Response()
        response.status_code = 401
        response.headers["X-EDSL-Version"] = "999.0.0"
        response._content = b'{"detail":"The API key you provided is invalid"}'
        Coop()._resolve_server_response(response)

    monkeypatch.setattr(edit, "load_git_object", load_local)
    monkeypatch.setattr(type(survey.git), "coop_push", push)
    monkeypatch.setattr("builtins.input", lambda: pytest.fail("Unexpected update prompt"))
    monkeypatch.setattr(Coop, "_poll_for_api_key", lambda *args: pytest.fail("Unexpected browser login"))
    response = CliRunner().invoke(cli_module.app, ["edit", str(path), "--no-browser"])
    assert response.exit_code == 6, response.output
    assert "API key" in json.loads(response.stdout)["error"]["message"]
    assert "Server diagnostic" in response.stderr


class TestCredits:
    def test_credits_returns_url_without_browser(self):
        result = CliRunner().invoke(cli_module.app, ["credits", "--no-browser"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"] == {
            "credits_url": "https://www.expectedparrot.com/home/credits",
            "opened": False,
        }

    def test_credits_opens_browser(self, monkeypatch):
        import edsl.cli_commands.auth as auth_command

        opened_urls = []
        monkeypatch.setattr(
            auth_command.webbrowser,
            "open",
            lambda url: opened_urls.append(url) or True,
        )

        result = CliRunner().invoke(cli_module.app, ["credits"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert opened_urls == ["https://www.expectedparrot.com/home/credits"]
        assert out["data"]["opened"] is True
        assert out["data"]["credits_url"] == "https://www.expectedparrot.com/home/credits"


# ---------------------------------------------------------------------------
# ep remote object/account commands
# ---------------------------------------------------------------------------

class TestRemoteObjectCommands:
    def test_metadata_for_unpublished_package_suggests_local_inspection(self, tmp_path):
        import shlex
        from edsl import Survey

        path = tmp_path / "survey draft.ep"
        Survey.example().git.save(path, sync_coop=False)
        runner = CliRunner()
        result = runner.invoke(cli_module.app, ["metadata", str(path)])
        assert result.exit_code == cli_module.EXIT_VALIDATION
        failure = json.loads(result.output)["error"]
        assert failure["code"] == "NO_COOP_INFO"
        command = shlex.split(failure["suggestion"].removeprefix("Inspect the local package with ").removesuffix("."))
        assert command == ["ep", "inspect", "--", str(path)]
        assert runner.invoke(cli_module.app, command[1:]).exit_code == 0

    def test_profile_returns_expected_parrot_profile(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_profile(self):
                return {"username": "alice", "email": "alice@example.com"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["profile"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["username"] == "alice"

    def test_metadata_resolves_identifier(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_metadata(self, identifier):
                assert identifier == "object-uuid"
                return {"uuid": "object-uuid", "visibility": "public"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["metadata", "object-uuid"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["uuid"] == "object-uuid"

    def test_update_metadata_requires_a_field(self):
        result = CliRunner().invoke(cli_module.app, ["update-metadata", "object-uuid"])

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"

    def test_update_metadata_patches_remote_metadata(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def patch_metadata(self, identifier, description=None, alias=None, visibility=None):
                assert identifier == "object-uuid"
                assert description == "New description"
                assert alias == "new-alias"
                assert visibility == "unlisted"
                return {"uuid": identifier, "alias": alias, "visibility": visibility}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "update-metadata",
                "object-uuid",
                "--description",
                "New description",
                "--alias",
                "new-alias",
                "--visibility",
                "unlisted",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["alias"] == "new-alias"

    @pytest.fixture
    def sharing_coop(self, monkeypatch):
        """A fake Coop that records each permission call."""
        import edsl.coop

        calls = []

        class FakeCoop:
            def __init__(self, url=None):
                pass

            def get_permissions(self, identifier):
                calls.append(("permissions", identifier))
                return {
                    "my_role": "owner",
                    "org": {"uuid": "org-uuid", "name": "Lab", "role": "viewer"},
                    "users": [{"username": "bob", "email": "bob@example.com", "role": "editor"}],
                    "pending": [],
                }

            def update_permissions(self, identifier, users=None, org_role=UNSET, notify=True, notify_org=True):
                calls.append(("update", identifier, users, org_role, notify))
                return {"my_role": "owner"}

            def transfer_ownership(self, identifier, new_owner_email, drop_alias=False):
                calls.append(("transfer", identifier, new_owner_email, drop_alias))
                return {"owner": {"email": new_owner_email}, "alias": None}

            def push(self, obj, description, alias, visibility, force, **sharing):
                calls.append(("push", type(obj).__name__, sharing))
                return {"uuid": "pushed-uuid"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        return calls

    def test_share_gives_people_and_the_org_a_role(self, sharing_coop):
        runner = CliRunner()

        people = runner.invoke(
            cli_module.app,
            ["share", "object-uuid", "--user", "bob@example.com", "--user", "eve", "--role", "edit"],
        )
        org = runner.invoke(cli_module.app, ["share", "object-uuid", "--org", "--role", "view", "--no-notify"])

        assert people.exit_code == 0, people.output
        assert org.exit_code == 0, org.output
        assert sharing_coop == [
            ("update", "object-uuid", {"bob@example.com": "editor", "eve": "editor"}, UNSET, True),
            ("update", "object-uuid", {}, "viewer", False),
        ]

    def test_unshare_removes_people_or_the_org(self, sharing_coop):
        runner = CliRunner()

        person = runner.invoke(cli_module.app, ["unshare", "object-uuid", "--user", "bob@example.com"])
        org = runner.invoke(cli_module.app, ["unshare", "object-uuid", "--org"])

        assert person.exit_code == 0, person.output
        assert org.exit_code == 0, org.output
        assert sharing_coop == [
            ("update", "object-uuid", {"bob@example.com": None}, UNSET, True),
            ("update", "object-uuid", {}, None, True),
        ]

    @pytest.mark.parametrize(
        "command",
        [
            ["share", "object-uuid"],
            ["unshare", "object-uuid"],
            ["share", "object-uuid", "--user", "bob", "--role", "owner"],
            ["push", "PATH", "--share", "bob:admin"],
        ],
    )
    def test_sharing_usage_errors(self, sharing_coop, tmp_path, command):
        json_path = tmp_path / "prompt.json"
        json_path.write_text("{}")
        command = [str(json_path) if part == "PATH" else part for part in command]

        result = CliRunner().invoke(cli_module.app, command)

        assert result.exit_code == cli_module.EXIT_USAGE, result.output
        assert sharing_coop == []

    def test_shared_shows_roles_and_org_access(self, sharing_coop):
        result = CliRunner().invoke(cli_module.app, ["shared", "object-uuid"])

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["users"][0]["role"] == "editor"
        assert data["org"]["role"] == "viewer"

    def test_transfer_names_the_new_owner(self, sharing_coop):
        result = CliRunner().invoke(
            cli_module.app, ["transfer", "object-uuid", "--to", "carol@example.com", "--drop-alias"]
        )

        assert result.exit_code == 0, result.output
        assert sharing_coop == [("transfer", "object-uuid", "carol@example.com", True)]

    def test_a_pushed_package_is_shared_by_its_coop_uuid(self, sharing_coop, tmp_path):
        from edsl.surveys import Survey

        package_path = tmp_path / "survey.ep"
        survey = Survey.example()
        survey.git.save(package_path)
        survey.git._write_coop_info_and_commit({"uuid": "package-uuid"}, message="Store Coop info")

        result = CliRunner().invoke(
            cli_module.app, ["share", str(package_path), "--user", "bob", "--role", "comment"]
        )

        assert result.exit_code == 0, result.output
        assert sharing_coop == [("update", "package-uuid", {"bob": "commenter"}, UNSET, True)]

    def test_push_shares_a_file_as_it_publishes(self, sharing_coop, tmp_path):
        report = tmp_path / "report.md"
        report.write_text("# Report")

        result = CliRunner().invoke(
            cli_module.app,
            ["push", str(report), "--share", "bob@example.com:edit", "--share", "eve", "--org-role", "comment"],
        )

        assert result.exit_code == 0, result.output
        assert sharing_coop == [(
            "push",
            "FileStore",
            {"share_with": {"bob@example.com": "editor", "eve": "viewer"}, "org_role": "commenter"},
        )]


    def test_delete_requires_confirmation(self):
        result = CliRunner().invoke(cli_module.app, ["delete", "object-uuid"])

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "CONFIRMATION_REQUIRED"

    def test_delete_confirmed(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def delete(self, identifier):
                assert identifier == "object-uuid"
                return {"deleted": True}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["delete", "object-uuid", "--yes"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["deleted"] is True

    def test_settings_returns_remote_diagnostics(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            @property
            def edsl_settings(self):
                return {"remote_inference": True}

            def fetch_rate_limit_config_vars(self):
                return {"OPENAI_TPM": "1000"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["settings"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["edsl_settings"] == {"remote_inference": True}
        assert out["data"]["rate_limit_config"] == {"OPENAI_TPM": "1000"}


# ---------------------------------------------------------------------------
# ep jobs
# ---------------------------------------------------------------------------

class TestJobsCli:
    def test_jobs_group_lists_commands(self):
        result = CliRunner().invoke(cli_module.app, ["jobs"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        commands = out["data"]["commands"]
        assert commands == sorted(cli_module.jobs.commands)
        assert {"build", "status", "variants", "compare-assignments"}.issubset(commands)

    def test_jobs_set_treatment_assignment_and_clear(self, tmp_path):
        from edsl import Agent, Jobs, Model, QuestionFreeText, Scenario, ScenarioList, Survey

        job_path = tmp_path / "jobs.ep"
        Jobs(
            survey=Survey([QuestionFreeText(question_name="q", question_text="{{ condition }}")]),
            agents=[Agent(traits={"respondent_id": "r1"})],
            scenarios=ScenarioList(
                [Scenario({"condition": "control"}), Scenario({"condition": "treatment"})]
            ),
            models=[Model("test", canned_response="ok")],
        ).git.save(job_path)
        policy = {
            "version": 1,
            "conditions": {"control": 0, "treatment": 1},
            "schedule": {"agent:r1": "control"},
            "unit": "agent",
            "unit_id_field": "respondent_id",
        }

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "set-treatment-assignment", str(job_path), "--policy", json.dumps(policy)],
        )
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["treatment_assignment"]["unit"] == "agent"
        assert json.loads(result.output)["data"]["saved"]["format"] == "ep"

        result = CliRunner().invoke(cli_module.app, ["validate", "--file", str(job_path)])
        assert result.exit_code == 0, result.output

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "set-treatment-assignment", str(job_path), "--clear"],
        )
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["treatment_assignment"] is None

    def test_jobs_list(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def remote_inference_list(
                self, status=None, search_query=None, page=1, page_size=10, sort_ascending=False
            ):
                assert status == ["running"]
                assert search_query == "demo"
                assert page == 2
                assert page_size == 5
                assert sort_ascending is True
                return [{"uuid": "job-uuid", "status": "running"}]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "jobs",
                "list",
                "--status",
                "running",
                "--query",
                "demo",
                "--page",
                "2",
                "--page_size",
                "5",
                "--sort_ascending",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["jobs"] == [{"uuid": "job-uuid", "status": "running"}]
        assert out["data"]["page"] == 2
        assert out["data"]["page_size"] == 5
        assert out["data"]["returned_count"] == 1
        assert out["data"]["status"] == ["running"]
        assert out["data"]["query"] == "demo"
        assert out["data"]["sort_ascending"] is True

    def test_jobs_list_default_page_metadata(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def remote_inference_list(
                self, status=None, search_query=None, page=1, page_size=10, sort_ascending=False
            ):
                assert page == 1
                assert page_size == 10
                return []

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["jobs", "list"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["page"] == 1
        assert out["data"]["page_size"] == 10
        assert out["data"]["returned_count"] == 0

    def test_jobs_status(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def new_remote_inference_get(
                self, job_uuid=None, results_uuid=None, include_json_string=False
            ):
                assert job_uuid == "job-uuid"
                assert results_uuid is None
                assert include_json_string is True
                return {"job_uuid": job_uuid, "status": "completed"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "status", "job-uuid", "--include_json"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["status"] == "completed"

    def test_status_from_results_uuid_returns_job_recovery_commands(self, monkeypatch):
        from edsl.coop import Coop

        def lookup(self, job_uuid, results_uuid, include_json_string):
            assert job_uuid is None and results_uuid == "results-uuid"
            return {"status": "partial_failed", "job_uuid": "original-job", "results_uuid": results_uuid}

        monkeypatch.setattr(Coop, "new_remote_inference_get", lookup)
        result = CliRunner().invoke(cli_module.app, ["jobs", "status", "--results", "results-uuid"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["commands"] == {
            "errors": "ep jobs errors original-job --output error.md",
            "results": "ep jobs results original-job --output partial-results.ep",
        }

    @pytest.mark.parametrize("prefix", ["", "https://example.com/content/"])
    def test_inspect_remote_results_exposes_job_lookup(self, tmp_path, monkeypatch, prefix):
        import edsl.cli_commands.inspect as inspect_command
        from edsl.results import Results

        identifier = "feac9f17-7b35-4e00-9e6b-69e0859d2499"
        obj = Results.example()
        monkeypatch.setattr(inspect_command, "load_any_object", lambda *args, **kwargs: obj)
        runner = CliRunner()
        outcome = runner.invoke(cli_module.app, ["inspect", prefix + identifier])
        assert outcome.exit_code == 0, outcome.output
        info = json.loads(outcome.output)["data"]
        assert info["commands"]["job_status"] == f"ep jobs status --results {identifier}"

        local = tmp_path / identifier
        local.touch()
        for target in (str(local), "https://example.com/content/team/" + identifier, "-"):
            outcome = runner.invoke(cli_module.app, ["inspect", target])
            assert outcome.exit_code == 0, outcome.output
            assert "job_status" not in json.loads(outcome.output)["data"].get("commands", {})

    def test_jobs_cancel_requires_confirmation(self):
        result = CliRunner().invoke(cli_module.app, ["jobs", "cancel", "job-uuid"])

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "CONFIRMATION_REQUIRED"

    def test_jobs_cancel_confirmed(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def cancel_remote_inference_job(self, job_uuid):
                assert job_uuid == "job-uuid"
                return {"status": "cancelling"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["jobs", "cancel", "job-uuid", "--yes"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["status"] == "cancelling"

    def test_jobs_wait_fetches_completed_results(self, tmp_path, monkeypatch):
        from edsl.results import Results
        import edsl.coop

        output_path = tmp_path / "results.ep"

        class FakeCoop:
            def __init__(self):
                self.calls = 0

            def new_remote_inference_get(self, job_uuid=None, results_uuid=None, include_json_string=False):
                assert job_uuid == "job-uuid"
                self.calls += 1
                if self.calls == 1:
                    return {"job_uuid": job_uuid, "status": "running"}
                return {
                    "job_uuid": job_uuid,
                    "status": "completed",
                    "results_uuid": "results-uuid",
                }

            def pull(self, identifier, expected_object_type=None):
                assert identifier == "results-uuid"
                assert expected_object_type == "results"
                return Results.example()

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "wait", "job-uuid", "--poll", "0", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["completed"] is True
        assert out["data"]["results_uuid"] == "results-uuid"
        assert out["data"]["saved"]["format"] == "ep"
        assert output_path.exists()

    @pytest.mark.parametrize("partial_status", ["partial_failed", "partially_failed"])
    def test_wait_then_recover_partial_results(self, tmp_path, monkeypatch, partial_status):
        import shlex
        from edsl.results import Results
        import edsl.coop

        class FakeCoop:
            def new_remote_inference_get(self, job_uuid):
                assert job_uuid == "job-uuid"
                return {"status": partial_status, "results_uuid": "partial-uuid"}

            def pull(self, identifier, expected_object_type):
                assert (identifier, expected_object_type) == ("partial-uuid", "results")
                return Results.example()

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        path = tmp_path / "available rows.ep"
        runner = CliRunner()
        wait = runner.invoke(cli_module.app, ["jobs", "wait", "job-uuid", "-o", str(path)])
        assert wait.exit_code == 0, wait.output
        receipt = json.loads(wait.output)["data"]
        assert receipt["completed"] is False
        assert receipt["results_uuid"] == "partial-uuid"
        assert not path.exists()
        command = shlex.split(receipt["commands"]["results"])
        assert command[0] == "ep"
        recovered = runner.invoke(cli_module.app, command[1:])
        assert recovered.exit_code == 0, recovered.output
        out = json.loads(recovered.output)
        assert out["data"]["status"] == partial_status
        assert out["data"]["saved"]["path"] == str(path)
        assert path.exists()
        assert out["data"]["commands"]["errors"] == receipt["commands"]["errors"]
        assert any(isinstance(w, dict) and w.get("code") == "REMOTE_PARTIAL_RESULTS" for w in out["warnings"])

    def test_wait_for_failed_job_without_results(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def new_remote_inference_get(self, job_uuid):
                return {"status": "failed", "results_uuid": None}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        result = CliRunner().invoke(cli_module.app, ["jobs", "wait", "job-uuid"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["commands"] == {
            "errors": "ep jobs errors job-uuid --output error.md"
        }

        missing = CliRunner().invoke(cli_module.app, ["jobs", "results", "job-uuid"])
        assert missing.exit_code == cli_module.EXIT_NOT_FOUND
        failure = json.loads(missing.output)["error"]
        assert "failed" in failure["message"]
        assert "ep jobs errors job-uuid" in failure["suggestion"]

    def test_jobs_results_fetches_and_saves_results(self, tmp_path, monkeypatch):
        from edsl.results import Results
        import edsl.coop

        output_path = tmp_path / "remote-results.ep"

        class FakeCoop:
            def new_remote_inference_get(self, job_uuid=None):
                assert job_uuid == "job-uuid"
                return {
                    "job_uuid": job_uuid,
                    "results_uuid": "results-uuid",
                    "status": "completed",
                }

            def pull(self, identifier, expected_object_type=None):
                assert identifier == "results-uuid"
                assert expected_object_type == "results"
                return Results.example()

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "results", "job-uuid", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["job_uuid"] == "job-uuid"
        assert out["data"]["results_uuid"] == "results-uuid"
        assert out["data"]["status"] == "completed"
        assert out["data"]["saved"]["format"] == "ep"
        assert output_path.exists()

    def test_direct_results_offer_status_lookup_without_fetching_it(self, monkeypatch):
        from edsl.coop import Coop
        from edsl.results import Results

        monkeypatch.setattr(Coop, "pull", lambda self, identifier, expected_object_type: Results.example())

        def unexpected_status(self, **kwargs):
            pytest.fail("Direct object downloads do not require access to the job")

        monkeypatch.setattr(Coop, "new_remote_inference_get", unexpected_status)
        result = CliRunner().invoke(cli_module.app, ["jobs", "results", "--results", "results-uuid"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["commands"] == {"status": "ep jobs status --results results-uuid"}

    def test_jobs_results_requires_available_results_uuid(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def new_remote_inference_get(self, job_uuid=None):
                return {"job_uuid": job_uuid, "results_uuid": None, "status": "running"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["jobs", "results", "job-uuid"])

        assert result.exit_code == cli_module.EXIT_NOT_FOUND
        out = json.loads(result.output)
        assert out["error"]["code"] == "RESULTS_NOT_AVAILABLE"

    def test_jobs_errors_fetches_and_saves_markdown(self, tmp_path, monkeypatch):
        import edsl.coop

        output_path = tmp_path / "error.md"

        class FakeCoop:
            def get_error_report_markdown(self, job_uuid):
                assert job_uuid == "job-uuid"
                return "# Error report\n\nDetails"

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "errors", "job-uuid", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["job_uuid"] == "job-uuid"
        assert out["data"]["saved_to"] == str(output_path)
        assert output_path.read_text(encoding="utf-8") == "# Error report\n\nDetails"

    def test_jobs_errors_json_format_returns_task_history(self, monkeypatch):
        import edsl.coop

        envelope = {
            "schema_version": "1.0",
            "job_uuid": "job-uuid",
            "results_uuid": None,
            "error_report_uuid": "report-uuid",
            "has_task_history": True,
            "task_history": {
                "interviews": [
                    {
                        "type": "InterviewReference",
                        "id": 0,
                        "exceptions": {"q0": [{"exception": {"type": "RuntimeError"}}]},
                    }
                ],
                "include_traceback": True,
            },
        }

        class FakeCoop:
            def get_error_report_task_history(self, job_uuid):
                assert job_uuid == "job-uuid"
                return envelope

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app, ["jobs", "errors", "job-uuid", "--format", "json"]
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["schema_version"] == "1.0"
        assert data["has_task_history"] is True
        assert data["task_history"]["interviews"][0]["exceptions"]["q0"]
        assert data["saved_to"] is None
        assert "markdown" not in data

    def test_jobs_errors_json_format_saves_task_history(self, tmp_path, monkeypatch):
        import edsl.coop

        output_path = tmp_path / "task_history.json"
        envelope = {
            "schema_version": "1.0",
            "job_uuid": "job-uuid",
            "results_uuid": None,
            "error_report_uuid": "report-uuid",
            "has_task_history": False,
            "task_history": {"interviews": [], "include_traceback": False},
        }

        class FakeCoop:
            def get_error_report_task_history(self, job_uuid):
                return envelope

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "errors", "job-uuid", "--format", "json", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["saved_to"] == str(output_path)
        assert json.loads(result.output)["data"]["commands"] == {"markdown": "ep jobs errors job-uuid"}
        assert json.loads(output_path.read_text(encoding="utf-8")) == envelope

    def test_jobs_errors_rejects_unknown_format(self, monkeypatch):
        result = CliRunner().invoke(
            cli_module.app, ["jobs", "errors", "job-uuid", "--format", "html"]
        )

        assert result.exit_code != 0

    def test_jobs_manifest(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def remote_inference_results_manifest(self, job_uuid, page_size=100):
                assert job_uuid == "job-uuid"
                assert page_size == 25
                return {"job_id": job_uuid, "page_size": page_size, "page_count": 3}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "manifest", "job-uuid", "--page_size", "25"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["page_count"] == 3

    def test_jobs_page(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def remote_inference_results_page(self, job_uuid, page=0, page_size=100):
                assert job_uuid == "job-uuid"
                assert page == 2
                assert page_size == 10
                return {"job_id": job_uuid, "page": page, "total_on_page": 1}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "page", "job-uuid", "--page", "2", "--page_size", "10"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["page"] == 2

    def test_jobs_cost_for_survey(self, tmp_path, monkeypatch):
        from edsl.surveys import Survey
        import edsl.coop

        survey_path = tmp_path / "survey.json"
        survey_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")

        class FakeCoop:
            def remote_inference_cost(self, obj, iterations=1):
                assert type(obj).__name__ == "Survey"
                assert iterations == 3
                return {"credits_hold": 1.23, "usd": 0.0123}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "cost", str(survey_path), "--iterations", "3"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["credits_hold"] == 1.23

    def test_jobs_cost_for_jobs_package(self, tmp_path, monkeypatch):
        from edsl.jobs import Jobs
        import edsl.coop

        jobs_path = tmp_path / "jobs.ep"
        Jobs.example().git.save(jobs_path)

        class FakeCoop:
            def remote_inference_cost(self, obj, iterations=1):
                assert type(obj).__name__ == "Jobs"
                assert iterations == 2
                return {"credits_hold": 2.34, "usd": 0.0234}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "cost", str(jobs_path), "--iterations", "2"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["credits_hold"] == 2.34

    def test_jobs_cost_surfaces_reasoning_uncertainty_warning(
        self, tmp_path, monkeypatch
    ):
        from edsl.jobs import Jobs
        import edsl.coop

        jobs_path = tmp_path / "jobs.ep"
        Jobs.example().git.save(jobs_path)
        warning = "Reasoning tokens are not included; this is a lower bound."

        class FakeCoop:
            def remote_inference_cost(self, obj, iterations=1):
                return {
                    "credits_hold": 0.19,
                    "usd": 0.0019,
                    "estimate_kind": "lower_bound",
                    "warnings": [warning],
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app, ["jobs", "cost", str(jobs_path)]
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["estimate_kind"] == "lower_bound"
        assert out["warnings"] == [
            {"code": "COST_ESTIMATE_UNCERTAIN", "message": warning}
        ]

    def test_jobs_cost_accepts_model_override(self, tmp_path, monkeypatch):
        from edsl.jobs import Jobs
        import edsl.coop

        jobs_path = tmp_path / "model-free.jobs.ep"
        job = Jobs(survey=Jobs.example().survey, models=[])
        job.git.save(jobs_path)

        class FakeCoop:
            def remote_inference_cost(self, obj, iterations=1):
                assert type(obj).__name__ == "Jobs"
                assert [item.model for item in obj.models] == ["test"]
                return {"credits_hold": 1.0, "usd": 0.01}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["jobs", "cost", str(jobs_path), "--model", "test"],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["usd"] == 0.01


# ---------------------------------------------------------------------------
# ep humanize
# ---------------------------------------------------------------------------

class TestHumanizeCli:
    def test_humanize_group_lists_commands(self):
        result = CliRunner().invoke(cli_module.app, ["humanize"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["commands"] == [
            "list",
            "create",
            "status",
            "pause",
            "resume",
            "responses",
            "qr",
            "preview",
            "check-contacts",
            "paper",
            "conversation",
            "respondents",
            "links",
            "expire-links",
            "reopen-links",
            "events",
            "interactions",
            "assistant",
            "background",
            "schedules",
            "deliveries",
            "callbacks",
            "agent-list",
            "persona-list",
            "agent-access",
            "schema",
            "css",
            "custom-js-access",
            "email-access",
            "assets",
            "prolific",
        ]

    def test_humanize_schema_group_lists_commands(self):
        result = CliRunner().invoke(cli_module.app, ["humanize", "schema"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["commands"] == ["create", "validate", "get", "patch", "set"]

    def test_humanize_assets_group_lists_commands(self):
        result = CliRunner().invoke(cli_module.app, ["humanize", "assets"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["commands"] == ["upload", "list", "get", "delete"]

    def test_humanize_assets_upload(self, tmp_path, monkeypatch):
        import edsl.coop

        logo_path = tmp_path / "lab_logo.png"
        logo_path.write_bytes(b"bytes the server decodes, not the client")
        captured = {}

        class FakeCoop:
            def upload_human_survey_asset(self, file_path):
                captured["file_path"] = str(file_path)
                return {
                    "uuid": "asset-uuid",
                    "name": "lab_logo.png",
                    "deduplicated": False,
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assets", "upload", str(logo_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["uuid"] == "asset-uuid"
        assert out["data"]["name"] == "lab_logo.png"
        assert out["data"]["deduplicated"] is False
        assert captured["file_path"] == str(logo_path)

    def test_humanize_assets_upload_rejects_unsupported_file(self, tmp_path):
        """The local check runs before any server call, so no Coop fake is needed."""
        bad_path = tmp_path / "logo.svg"
        bad_path.write_text("<svg/>", encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app, ["humanize", "assets", "upload", str(bad_path)]
        )

        assert result.exit_code == 2, result.output
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert "PNG" in out["error"]["suggestion"]

    def test_humanize_assets_list(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def list_human_survey_assets(self, page=1, page_size=10):
                return {
                    "assets": [{"uuid": "a1", "source": "copy"}],
                    "total_count": 1,
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["humanize", "assets", "list"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["returned_count"] == 1
        assert out["data"]["assets"][0]["source"] == "copy"

    def test_humanize_assets_get_saves_the_image(self, tmp_path, monkeypatch):
        import edsl.coop

        saved_to = tmp_path / "logo.png"

        class FakeAsset(dict):
            def download(self, path):
                with open(path, "wb") as f:
                    f.write(b"image bytes")
                return str(path)

        class FakeCoop:
            def get_human_survey_asset(self, asset_uuid):
                return FakeAsset(
                    {"uuid": asset_uuid, "name": "lab_logo.png", "url": "https://signed"}
                )

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assets", "get", "asset-uuid", "-o", str(saved_to)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["saved_to"] == str(saved_to)
        assert saved_to.read_bytes() == b"image bytes"

    def test_humanize_assets_get_hints_how_to_save(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_human_survey_asset(self, asset_uuid):
                return {"uuid": asset_uuid, "url": "https://signed"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app, ["humanize", "assets", "get", "asset-uuid"]
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert "assets get" in out["data"]["next_step"]

    def test_humanize_assets_delete_reports_surveys_still_using_it(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def delete_human_survey_asset(self, asset_uuid):
                return {"uuid": asset_uuid, "used_by_human_surveys": 2}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app, ["humanize", "assets", "delete", "asset-uuid"]
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["used_by_human_surveys"] == 2

    def test_humanize_schema_get(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_human_survey_humanize_schema(self, human_survey_uuid):
                assert human_survey_uuid == "human-survey-uuid"
                return {"questions": {"q1": {"optional": True}}}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "schema", "get", "human-survey-uuid"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["humanize_schema"] == {"questions": {"q1": {"optional": True}}}

    def test_humanize_schema_get_writes_file(self, tmp_path, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_human_survey_humanize_schema(self, human_survey_uuid):
                return {"questions": {}}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        out_path = tmp_path / "humanize.json"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "get",
                "human-survey-uuid",
                "--out",
                str(out_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(out_path.read_text()) == {"questions": {}}

    def test_humanize_schema_get_writes_gzip_for_gz_suffix(self, tmp_path, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_human_survey_humanize_schema(self, human_survey_uuid):
                return {"questions": {"q1": {"optional": True}}}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        out_path = tmp_path / "humanize.json.gz"

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "schema", "get", "human-survey-uuid", "--out", str(out_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["saved"]["format"] == "json.gz"
        with gzip.open(out_path, "rt", encoding="utf-8") as f:
            assert json.load(f) == {"questions": {"q1": {"optional": True}}}

    def test_humanize_schema_get_gzip_round_trips_through_patch(
        self, tmp_path, monkeypatch
    ):
        """A schema exported to .json.gz must be readable by `schema patch`."""
        import edsl.coop

        schema = {"questions": {"q1": {"optional": True}}}
        patched = {}

        class FakeCoop:
            def get_human_survey_humanize_schema(self, human_survey_uuid):
                return schema

            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                patched["partial"] = partial
                return {"humanize_schema": partial}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        out_path = tmp_path / "humanize.json.gz"

        runner = CliRunner()
        export = runner.invoke(
            cli_module.app,
            ["humanize", "schema", "get", "human-survey-uuid", "--out", str(out_path)],
        )
        assert export.exit_code == 0, export.output

        result = runner.invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "patch",
                "human-survey-uuid",
                "--schema",
                str(out_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert patched["partial"] == schema

    def test_humanize_schema_get_writes_plain_json_for_other_extensions(
        self, tmp_path, monkeypatch
    ):
        """Only .json.gz switches format; every other suffix stays plain JSON."""
        import edsl.coop

        class FakeCoop:
            def get_human_survey_humanize_schema(self, human_survey_uuid):
                return {"questions": {}}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        out_path = tmp_path / "humanize.custom"

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "schema", "get", "human-survey-uuid", "--out", str(out_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["saved"]["format"] == "json"
        assert json.loads(out_path.read_text()) == {"questions": {}}

    def test_humanize_schema_validate(self, tmp_path):
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.json"
        schema_path = tmp_path / "schema.json"
        survey_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")
        schema_path.write_text(json.dumps({"questions": {}}), encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "validate",
                "--survey",
                str(survey_path),
                "--schema",
                str(schema_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["valid"] is True

    def test_interview_role_create_and_validate(self, tmp_path):
        from edsl import QuestionInterview, Survey

        question = QuestionInterview(
            question_name="conversation", question_text="You are the COO.",
            interview_guide="Answer in character.",
        )
        path, schema = tmp_path / "study.ep", tmp_path / "web.json"
        Survey([question]).git.save(path, sync_coop=False)
        create = ["humanize", "schema", "create", "--survey", str(path), "--output", str(schema)]
        run_cli(*create, "--interview-mode", "conversation=both",
                "--interview-role", "conversation=interviewee")
        check = run_cli("humanize", "schema", "validate", "--survey", str(path), "--schema", str(schema))
        info = check["data"]["interviews"]["conversation"]
        assert info["role"] == "interviewee"
        assert info["mode"] == "both"
        assert run_cli(*create, "--interview-role", "conversation=other", expect_exit=2)["status"] == "error"

    def test_interview_role_set_patches_only_role(self, monkeypatch):
        import edsl.coop

        patches = []

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                patches.append(partial)
                return {"humanize_schema": partial}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        for role in ("interviewee", "interviewer"):
            result = CliRunner().invoke(
                cli_module.app,
                ["humanize", "schema", "set", "survey-uuid", "--interview-role", f"call={role}"],
            )
            assert result.exit_code == 0, result.output
            assert patches[-1] == {"questions": {"call": {"interview_role": role}}}

    def test_schema_validate_interview_context_and_languages(self, tmp_path):
        from edsl import QuestionFreeText, QuestionInterview, Survey

        survey = Survey([
            QuestionFreeText(question_name="rating", question_text="Rating?"),
            QuestionFreeText(question_name="other", question_text="Any other comments about {{ rating.answer }}?"),
            QuestionInterview(question_name="followup", question_text="Your experience",
                              interview_guide="{% if rating.answer == 'low' %}What went wrong?{% else %}Why {{ rating.answer }}?{% endif %}"),
        ])
        survey.add_targeted_memory("followup", "other")
        survey.add_targeted_memory("followup", "rating")
        path, schema = tmp_path / "study.ep", tmp_path / "web.json"
        survey.git.save(path, sync_coop=False)
        run_cli("humanize", "schema", "create", "--survey", str(path), "--output", str(schema),
                "--interview-mode", "followup=both", "--text-language", "followup=spanish",
                "--voice-language", "followup=french")
        check = ["humanize", "schema", "validate", "--survey", str(path), "--schema", str(schema)]
        report = run_cli(*check, "--answers", '{"rating":"low","other":"private detail"}')["data"]
        assert report["rendered_question_texts"]["other"] == "Any other comments about low?"
        diagnostic = run_cli(*check)["warnings"]
        assert len(diagnostic) == 1 and diagnostic[0]["code"] == "INTERVIEW_MEMORY_NOT_PIPED"
        assert diagnostic[0]["prior_questions"] == ["other"]
        assert "{{ other.answer }}" in diagnostic[0]["message"]
        info = report["interviews"]["followup"]
        assert info["role"] == "interviewer"
        assert info["prior_question_references"] == ["rating"]
        assert info["unreferenced_sample_answers"] == ["other"]
        assert info["rendered_interview_guide"] == "What went wrong?"
        assert info["languages"] == {"text": "spanish", "voice": "french"}
        assert info["missing_sample_answers"] == []
        assert "private detail" not in json.dumps(info)
        assert run_cli(*check, "--answers", "{}")["data"]["interviews"]["followup"]["missing_sample_answers"] == ["rating"]
        assert run_cli(*check, "--answers", '{"typo":3}', expect_exit=5)["error"]["code"] == "VALIDATION_ERROR"
        rejected = run_cli("humanize", "schema", "create", "--survey", str(path), "--interview-mode", "other=both", expect_exit=5)
        assert "'free_text'" in rejected["error"]["message"]
        assert "--replace" in rejected["error"]["suggestion"]
        assert "--question-type interview" in rejected["error"]["suggestion"]

    @pytest.mark.parametrize("presentation", ["group", "question"])
    def test_humanize_validate_describes_visible_pages_and_permissions(self, tmp_path, presentation):
        from edsl import Survey, QuestionFreeText
        from edsl.instructions import Instruction
        from edsl.questions import QuestionCompute

        survey = Survey([
            QuestionFreeText(question_name="frequency", question_text="How often?"),
            QuestionCompute(question_name="internal", question_text="{{ 1 + 1 }}"),
            Instruction(name="fare_intro", text="Think about your last trip."),
            QuestionFreeText(question_name="fare", question_text="How much?"),
            QuestionFreeText(question_name="payment", question_text="How did you pay?"),
        ])
        survey.add_question_group("fare", "payment", "trip")
        survey.add_question_group("internal", "internal", "automatic")
        survey.add_question_group("frequency", "frequency", "first")
        survey_path = tmp_path / "survey.json"
        survey_path.write_text(json.dumps(survey.to_dict()))
        schema_path = tmp_path / "schema.json"
        schema_path.write_text(json.dumps({"survey": {
            "presentation": presentation,
            "assistant": {
                "enabled": True, "presentation": {"type": "sidebar"},
                "can_fill_answers": False,
                "question_overrides": {"payment": {"chat": False}},
            },
        }}))
        result = CliRunner().invoke(cli_module.app, [
            "humanize", "schema", "validate", "--survey", str(survey_path), "--schema", str(schema_path),
        ])
        assert result.exit_code == 0, result.output
        layout = json.loads(result.output)["data"]["layout"]
        assert layout["presentation"] == presentation
        if presentation == "group":
            expected = [("first", ["frequency"], []), ("trip", ["fare", "payment"], ["fare_intro"])]
        else:
            expected = [(None, ["frequency"], []), (None, [], ["fare_intro"]),
                        (None, ["fare"], []), (None, ["payment"], [])]
        assert layout["page_count"] == len(expected)
        assert [(p["group"], p["question_names"], p["instruction_names"]) for p in layout["pages"]] == expected
        assistant = layout["assistant"].copy()
        assert "pages[].assistant" in assistant.pop("question_override_scope")
        assert assistant == {
            "enabled": True, "role": "express_intent", "presentation": "sidebar", "can_fill_answers": False,
            "question_overrides": {"payment": {"chat": False, "context": True, "fillable": True}},
        }

    def test_humanize_assert_expected_pages(self, tmp_path):
        from edsl import Survey
        from edsl.instructions import Instruction
        from edsl.questions import QuestionFreeText

        survey = Survey([Instruction(name="intro", text="Welcome"),
                         QuestionFreeText(question_name="flavor", question_text="Favorite flavor?")])
        instrument = tmp_path / "survey.json"
        schema = tmp_path / "web.json"
        instrument.write_text(json.dumps(survey.to_dict()))
        schema.write_text("{}")
        args = ["humanize", "schema", "validate", "--survey", str(instrument), "--schema", str(schema)]
        runner = CliRunner()
        for flags in (["--expect-page-count", "2"], ["--expect-page", "", "--expect-page", "flavor"]):
            result = runner.invoke(cli_module.app, args + flags)
            assert result.exit_code == 0, result.output
            assert json.loads(result.output)["data"]["valid"]
        for flags, expected_code in (
            (["--expect-page-count", "3"], 5),
            (["--expect-page", "flavor", "--expect-page", ""], 5),
            (["--expect-page", "", "--expect-page", "flavor", "--expect-page", "extra"], 5),
            (["--expect-page", "a,,b"], 2),
            (["--expect-page-count", "2", "--expect-page", "flavor"], 2),
        ):
            result = runner.invoke(cli_module.app, args + flags)
            assert result.exit_code == expected_code, result.output
            failure = json.loads(result.output)["error"]
            if expected_code == 5:
                assert failure["details"][0]["actual_pages"] == [[], ["flavor"]]
        result = runner.invoke(cli_module.app, args + ["--expect-page", "", "--expect-page", "wrong"])
        detail = json.loads(result.output)["error"]["details"][0]
        assert (detail["page"], detail["actual_questions"], detail["expected_questions"]) == (2, ["flavor"], ["wrong"])

    def test_humanize_schema_create_from_direct_controls(self, tmp_path):
        from edsl.questions import (
            QuestionFreeText,
            QuestionMultipleChoice,
            QuestionNumerical,
        )
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.json"
        schema_path = tmp_path / "humanize.json"
        css_path = tmp_path / "style.css"
        survey = Survey(
            [
                QuestionMultipleChoice(
                    question_name="rating",
                    question_text="Rate it.",
                    question_options=["Good", "OK", "Bad"],
                ),
                QuestionFreeText(
                    question_name="feedback",
                    question_text="Any feedback?",
                ),
                QuestionNumerical(
                    question_name="age",
                    question_text="Age?",
                ),
            ]
        )
        survey_path.write_text(json.dumps(survey.to_dict()), encoding="utf-8")
        css_path.write_text(".edsl-root { color: red; }", encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "create",
                "--survey",
                str(survey_path),
                "--optional",
                "feedback",
                "--required",
                "rating",
                "--format",
                "rating=dropdown",
                "--slider",
                "age:18:99:1",
                "--comment",
                "rating=Why did you choose this rating?",
                "--select-exact-answer",
                "rating=Good",
                "--custom-css",
                str(css_path),
                "--back-button",
                "--no-back-past",
                "rating",
                "--output",
                str(schema_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        schema = out["data"]["schema"]
        assert out["data"]["valid"] is True
        assert out["data"]["saved"]["path"] == str(schema_path)
        assert schema["questions"]["feedback"]["optional"] is True
        assert schema["questions"]["rating"]["optional"] is False
        assert schema["questions"]["rating"]["format"] == {"type": "dropdown"}
        assert schema["questions"]["rating"]["comment"]["label"] == "Why did you choose this rating?"
        assert schema["questions"]["rating"]["custom_validation"]["select_exact_answer"] == "Good"
        assert schema["questions"]["age"]["format"] == {
            "type": "slider",
            "min": 18.0,
            "max": 99.0,
            "step": 1.0,
        }
        assert schema["survey"]["custom_css"] == ".edsl-root { color: red; }"
        assert schema["survey"]["navigation"]["back_button"] is True
        assert schema["questions"]["rating"]["navigation"]["allow_back_past"] is False
        assert json.loads(schema_path.read_text(encoding="utf-8")) == schema

    def test_humanize_schema_create_revises_local_base(self, tmp_path):
        survey = self._logo_survey_path(tmp_path)
        base = tmp_path / "current.json.gz"
        dest = tmp_path / "revised.json.gz"
        settings = {"survey": {"login_required": True, "navigation": None},
                    "questions": {"feedback": {"optional": True, "navigation": None}}}
        with gzip.open(base, "wt", encoding="utf-8") as stream:
            json.dump(settings, stream)
        before = base.read_bytes()
        args = ["humanize", "schema", "create", "--survey", str(survey), "--base-schema", str(base)]
        runner = CliRunner()
        preview = runner.invoke(cli_module.app, args)
        assert preview.exit_code == 0, preview.output
        assert json.loads(preview.output)["data"]["schema"] == settings
        revised = runner.invoke(cli_module.app, [*args, "--back-button", "--no-back-past", "feedback", "-o", str(dest)])
        assert revised.exit_code == 0, revised.output
        with gzip.open(dest, "rt", encoding="utf-8") as stream:
            assert json.load(stream) == {
                "survey": {"login_required": True, "navigation": {"back_button": True}},
                "questions": {"feedback": {"optional": True, "navigation": {"allow_back_past": False}}},
            }
        assert base.read_bytes() == before
        invalid = runner.invoke(cli_module.app, [*args, "--no-back-past", "absent", "-o", str(base)])
        assert invalid.exit_code == 5
        problem = json.loads(invalid.output)["error"]
        assert "Available question names: feedback" in problem["message"]
        assert "ep surveys questions" in problem["suggestion"]
        assert base.read_bytes() == before

    def _logo_survey_path(self, tmp_path):
        from edsl.questions import QuestionFreeText
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.json"
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="feedback",
                    question_text="Any feedback?",
                )
            ]
        )
        survey_path.write_text(json.dumps(survey.to_dict()), encoding="utf-8")
        return survey_path

    def test_humanize_schema_create_logo_controls(self, tmp_path):
        asset_uuid = "3f8b1c2e-0000-4a0b-8c1d-2e3f4a5b6c7d"
        survey_path = self._logo_survey_path(tmp_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "create",
                "--survey",
                str(survey_path),
                "--logo-asset",
                asset_uuid,
                "--logo-alt",
                "Lab name",
                "--logo-position",
                "center",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["valid"] is True
        logo = out["data"]["schema"]["survey"]["branding"]["logo"]
        assert logo["source"] == {"type": "asset", "asset_uuid": asset_uuid}
        assert logo["alt"] == "Lab name"
        assert logo["position"] == "center"
        # Logo flags count as controls, so questions are not seeded with empties.
        assert out["data"]["schema"]["questions"] == {}

    def test_humanize_schema_create_decorative_logo_has_empty_alt(self, tmp_path):
        survey_path = self._logo_survey_path(tmp_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "create",
                "--survey",
                str(survey_path),
                "--logo-asset",
                "3f8b1c2e-0000-4a0b-8c1d-2e3f4a5b6c7d",
                "--logo-decorative",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["schema"]["survey"]["branding"]["logo"]["alt"] == ""

    def test_humanize_schema_create_rejects_logo_file(self, tmp_path):
        """schema create makes no server calls, so it cannot upload."""
        survey_path = self._logo_survey_path(tmp_path)
        logo_path = tmp_path / "lab_logo.png"
        logo_path.write_bytes(b"bytes")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "create",
                "--survey",
                str(survey_path),
                "--logo-file",
                str(logo_path),
            ],
        )

        assert result.exit_code == 2, result.output
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert "assets upload" in out["error"]["suggestion"]

    def test_humanize_slider_warnings_use_selectable_values_and_enforced_bounds(self, tmp_path):
        from edsl import QuestionNumerical, Survey

        survey = Survey([
            QuestionNumerical(question_name="meal", question_text="Meal?", min_value=5, max_value=45),
            QuestionNumerical(question_name="fare", question_text="Fare?", min_value=0, max_value=0.3),
            QuestionNumerical(question_name="notes", question_text="Estimate?", max_value=5, permissive=True),
            QuestionNumerical(question_name="distance", question_text="Distance?"),
        ])
        source = tmp_path / "claims.ep"
        schema = tmp_path / "settings.json"
        survey.git.save(source, sync_coop=False)
        runner = CliRunner()
        args = ["humanize", "schema", "create", "--survey", str(source), "--output", str(schema)]
        created = runner.invoke(cli_module.app, [
            *args, "--slider", "meal:0:52:5", "--slider", "fare:0:0.39:0.1",
            "--slider", "notes:0:10:1", "--slider", "distance:0:100:10",
        ])
        assert created.exit_code == 0, created.output
        receipt = json.loads(created.output)
        assert receipt["data"]["valid"] is True
        low, high = receipt["warnings"]
        assert "meal" in low and "offers 0" in low and "minimum of 5" in low
        assert "meal" in high and "offers 50" in high and "maximum of 45" in high
        checked = runner.invoke(cli_module.app, ["humanize", "schema", "validate", "--survey", str(source), "--schema", str(schema)])
        assert checked.exit_code == 0, checked.output
        assert json.loads(checked.output)["warnings"] == [low, high]
        corrected = runner.invoke(cli_module.app, [*args, "--slider", "meal:10:40:5"])
        assert corrected.exit_code == 0, corrected.output
        assert json.loads(corrected.output)["warnings"] == []

    @pytest.mark.parametrize("format_type", ["thermometer", "gauge"])
    def test_humanize_rating_formats_keep_their_bounds(self, tmp_path, format_type):
        from edsl import QuestionNumerical, Survey

        source = tmp_path / "ages.ep"
        base = tmp_path / "base.json"
        output = tmp_path / "settings.json"
        Survey([
            QuestionNumerical(question_name="age", question_text="Age?"),
        ]).git.save(source, sync_coop=False)

        def created_format(*options):
            result = CliRunner().invoke(cli_module.app, [
                "humanize", "schema", "create", "--survey", str(source),
                "--output", str(output), *options,
            ])
            assert result.exit_code == 0, result.output
            return json.loads(output.read_text(encoding="utf-8"))["questions"]["age"]["format"]

        bounds = {"min": 18, "max": 99, "step": 1}
        choose = ("--format", f"age={format_type}")
        assert created_format(*choose, "--slider", "age:18:99:1") == {"type": format_type, **bounds}
        base.write_text(json.dumps({"questions": {"age": {"format": {"type": "slider", **bounds}}}}))
        assert created_format("--base-schema", str(base), *choose) == {"type": format_type, **bounds}
        # Without --format, --slider still means a slider
        assert created_format("--slider", "age:18:99:1") == {"type": "slider", **bounds}

    def test_humanize_schema_create_logo_requires_alt(self, tmp_path):
        survey_path = self._logo_survey_path(tmp_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "create",
                "--survey",
                str(survey_path),
                "--logo-asset",
                "3f8b1c2e-0000-4a0b-8c1d-2e3f4a5b6c7d",
            ],
        )

        assert result.exit_code == 2, result.output
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert "--logo-decorative" in out["error"]["message"]

    def test_humanize_schema_set_logo_file_uploads_then_patches(
        self, tmp_path, monkeypatch
    ):
        import edsl.coop

        logo_path = tmp_path / "lab_logo.png"
        logo_path.write_bytes(b"bytes")
        captured = {}

        class FakeCoop:
            def upload_human_survey_asset(self, file_path):
                captured["uploaded"] = str(file_path)
                return {"uuid": "new-asset-uuid", "name": "lab_logo.png"}

            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                captured["patch"] = partial
                return {"humanize_schema": partial, "asset_substitutions": {}}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "survey-uuid",
                "--logo-file",
                str(logo_path),
                "--logo-alt",
                "Lab name",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert captured["uploaded"] == str(logo_path)
        logo = captured["patch"]["survey"]["branding"]["logo"]
        assert logo["source"]["asset_uuid"] == "new-asset-uuid"
        assert logo["alt"] == "Lab name"
        assert out["data"]["uploaded_assets"][0]["uuid"] == "new-asset-uuid"

    def test_humanize_schema_set_logo_file_not_uploaded_when_schema_invalid(
        self, tmp_path, monkeypatch
    ):
        """A logo without alt text fails locally, before anything is uploaded."""
        import edsl.coop

        logo_path = tmp_path / "lab_logo.png"
        logo_path.write_bytes(b"bytes")
        calls = []

        class FakeCoop:
            def upload_human_survey_asset(self, file_path):
                calls.append("upload")
                return {"uuid": "new-asset-uuid"}

            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                calls.append("patch")
                return {"humanize_schema": partial}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "schema", "set", "survey-uuid", "--logo-file", str(logo_path)],
        )

        assert result.exit_code == 2, result.output
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert calls == []

    def test_humanize_schema_set_failed_patch_reports_kept_logo(
        self, tmp_path, monkeypatch
    ):
        """The upload is kept, never deleted, and the error names it."""
        import edsl.coop

        logo_path = tmp_path / "lab_logo.png"
        logo_path.write_bytes(b"bytes")
        calls = []

        class FakeCoop:
            def upload_human_survey_asset(self, file_path):
                calls.append("upload")
                return {"uuid": "new-asset-uuid", "deduplicated": False}

            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                calls.append("patch")
                raise RuntimeError("Request timed out")

            def delete_human_survey_asset(self, asset_uuid):
                calls.append("delete")

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "survey-uuid",
                "--logo-file",
                str(logo_path),
                "--logo-alt",
                "Lab name",
            ],
        )

        assert result.exit_code != 0, result.output
        out = json.loads(result.output)
        assert out["error"]["code"] == "HUMANIZE_ERROR"
        assert out["error"]["message"] == "Request timed out"
        assert "new-asset-uuid" in out["error"]["suggestion"]
        assert calls == ["upload", "patch"]

    def test_humanize_schema_set_failed_patch_quiet_about_existing_logo(
        self, tmp_path, monkeypatch
    ):
        """A deduplicated upload was already in the library, so it isn't news."""
        import edsl.coop

        logo_path = tmp_path / "lab_logo.png"
        logo_path.write_bytes(b"bytes")

        class FakeCoop:
            def upload_human_survey_asset(self, file_path):
                return {"uuid": "existing-asset-uuid", "deduplicated": True}

            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                raise RuntimeError("Request timed out")

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "survey-uuid",
                "--logo-file",
                str(logo_path),
                "--logo-alt",
                "Lab name",
            ],
        )

        assert result.exit_code != 0, result.output
        out = json.loads(result.output)
        assert out["error"]["code"] == "HUMANIZE_ERROR"
        assert "existing-asset-uuid" not in out["error"].get("suggestion", "")

    def test_humanize_schema_set_echoes_substituted_asset_uuid(
        self, tmp_path, monkeypatch
    ):
        """Reusing another author's schema copies the asset, so the echo must
        show the copy's uuid rather than the one that was sent."""
        import edsl.coop

        schema_path = tmp_path / "schema.json"
        schema_path.write_text(
            json.dumps(
                {
                    "questions": {},
                    "survey": {
                        "branding": {
                            "logo": {
                                "source": {"type": "asset", "asset_uuid": "theirs"},
                                "alt": "Lab name",
                            }
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                return {
                    "humanize_schema": partial,
                    "asset_substitutions": {"theirs": "mine"},
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "survey-uuid",
                "--schema",
                str(schema_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        echoed = out["data"]["schema"]["survey"]["branding"]["logo"]["source"]
        assert echoed["asset_uuid"] == "mine"

    def test_humanize_schema_set_clear_logo(self, monkeypatch):
        import edsl.coop

        captured = {}

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                captured["patch"] = partial
                return {"humanize_schema": partial}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "schema", "set", "survey-uuid", "--clear-logo"],
        )

        assert result.exit_code == 0, result.output
        assert captured["patch"]["survey"]["branding"] == {"logo": None}

    def test_humanize_schema_set_logo_position_alone_patches_one_field(
        self, monkeypatch
    ):
        """The server merges this into the stored logo, which supplies the rest."""
        import edsl.coop

        captured = {}

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                captured["patch"] = partial
                return {"humanize_schema": partial}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "survey-uuid",
                "--logo-position",
                "right",
            ],
        )

        assert result.exit_code == 0, result.output
        assert captured["patch"]["survey"]["branding"]["logo"] == {"position": "right"}

    def test_humanize_schema_set_clear_logo_rejects_other_logo_flags(self):
        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "survey-uuid",
                "--clear-logo",
                "--logo-position",
                "left",
            ],
        )

        assert result.exit_code == 2, result.output
        assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"

    def test_humanize_schema_set_suggests_uploading_an_unreachable_asset(
        self, monkeypatch
    ):
        """A bare uuid is not a credential, so the fix is to upload the image."""
        import edsl.coop

        asset_uuid = "3f8b1c2e-0000-4a0b-8c1d-2e3f4a5b6c7d"

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
                raise Exception(f"Asset {asset_uuid} not found.")

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "survey-uuid",
                "--logo-asset",
                asset_uuid,
                "--logo-alt",
                "Lab name",
            ],
        )

        assert result.exit_code == 6, result.output
        out = json.loads(result.output)
        assert "--logo-file" in out["error"]["suggestion"]

    def test_humanize_schema_create_interview_controls(self, tmp_path):
        from edsl.questions import QuestionInterview
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.json"
        survey = Survey(
            [
                QuestionInterview(
                    question_name="interview",
                    question_text="Interview the participant.",
                    interview_guide="Ask follow-up questions.",
                )
            ]
        )
        survey_path.write_text(json.dumps(survey.to_dict()), encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "create",
                "--survey",
                str(survey_path),
                "--interview-mode",
                "interview=both",
                "--voice-language",
                "interview=spanish",
                "--interviewer-name",
                "interview=Research Assistant",
                "--end-interview-message",
                "interview=Thank you.",
                "--end-policy",
                "interview=interviewer_gated",
                "--interview-complete-message",
                "interview=We have covered everything.",
                "--checklist-item",
                "interview:intro:Introduce study:Explain the study purpose",
                "--checklist-hidden",
                "interview",
            ],
        )

        assert result.exit_code == 0, result.output
        schema = json.loads(result.output)["data"]["schema"]
        entry = schema["questions"]["interview"]
        assert entry["interview_mode"] == "both"
        assert entry["voice_interview_config"]["language"] == "spanish"
        assert entry["text_interview_config"]["interviewer_name"] == "Research Assistant"
        assert entry["text_interview_config"]["end_interview_message"] == "Thank you."
        assert entry["text_interview_config"]["end_policy"] == {
            "control": "interviewer_gated",
            "interview_marked_complete_message": {
                "message": "We have covered everything.",
                "method": "replace",
            },
        }
        assert entry["text_interview_config"]["checklist"]["participant_visibility"] == "hidden"
        assert entry["text_interview_config"]["checklist"]["initial"]["items"] == [
            {
                "id": "intro",
                "label": "Introduce study",
                "instructions": "Explain the study purpose",
            }
        ]

    def test_humanize_list(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def list_human_surveys(
                self, page=1, page_size=10, search_query=None, sort_ascending=False
            ):
                assert page == 2
                assert page_size == 5
                assert search_query == "demo"
                assert sort_ascending is True
                return {
                    "human_surveys": [{"uuid": "human-survey-uuid"}],
                    "current_page": page,
                    "page_size": page_size,
                    "total_pages": 3,
                    "total_count": 11,
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "list",
                "--query",
                "demo",
                "--page",
                "2",
                "--page_size",
                "5",
                "--sort_ascending",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["human_surveys"] == [{"uuid": "human-survey-uuid"}]
        assert out["data"]["page"] == 2
        assert out["data"]["page_size"] == 5
        assert out["data"]["returned_count"] == 1
        assert out["data"]["query"] == "demo"
        assert out["data"]["sort_ascending"] is True

    def test_humanize_status(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_human_survey(self, human_survey_uuid):
                assert human_survey_uuid == "human-survey-uuid"
                return {"uuid": human_survey_uuid, "status": "active"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "status", "human-survey-uuid"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["status"] == "active"

    def test_humanize_agent_access_group_lists_commands(self):
        result = CliRunner().invoke(cli_module.app, ["humanize", "agent-access"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["commands"] == ["get", "patch"]

    def test_humanize_agent_access_get(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_human_survey_agent_access(self, human_survey_uuid):
                assert human_survey_uuid == "human-survey-uuid"
                return {"configured": True, "enabled": True, "participation_mode": "autonomous"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app, ["humanize", "agent-access", "get", "human-survey-uuid"]
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["participation_mode"] == "autonomous"

    def test_humanize_agent_access_patch_sends_the_config_file(self, monkeypatch, tmp_path):
        import edsl.coop

        calls = []

        class FakeCoop:
            def patch_human_survey_agent_access(self, human_survey_uuid, partial_config):
                calls.append((human_survey_uuid, partial_config))
                return {"configured": True, "enabled": True}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        config_path = tmp_path / "access.json"
        config_path.write_text(json.dumps({"enabled": True, "question_settings": {"improvements": None}}))

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "agent-access", "patch", "human-survey-uuid",
                "--config", str(config_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert calls == [(
            "human-survey-uuid",
            {"enabled": True, "question_settings": {"improvements": None}},
        )]

    def _agent_access_patch(self, monkeypatch, *args):
        """Run 'agent-access patch' with args; return (result, the patches sent)."""
        import edsl.coop

        calls = []

        class FakeCoop:
            def patch_human_survey_agent_access(self, human_survey_uuid, partial_config):
                calls.append(partial_config)
                return {"configured": True}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "agent-access", "patch", "human-survey-uuid", *args],
        )
        return result, calls

    def test_humanize_agent_access_patch_builds_the_patch_from_options(self, monkeypatch):
        result, calls = self._agent_access_patch(
            monkeypatch,
            "--disabled",
            "--participation_mode", "autonomous",
            "--instructions", "Keep free-text answers to one or two sentences, and use the comment box to flag any answer that's an estimate.",
            "--question_instructions", "improvements=Name at least one specific change, not a general comment.",
            "--question_instructions", "job=Say teacher = always.",
            "--clear_question", "color",
        )

        assert result.exit_code == 0, result.output
        assert calls == [{
            "enabled": False,
            "participation_mode": "autonomous",
            "instructions": "Keep free-text answers to one or two sentences, and use the comment box to flag any answer that's an estimate.",
            "question_settings": {
                "improvements": {"instructions": "Name at least one specific change, not a general comment."},
                "job": {"instructions": "Say teacher = always."},
                "color": None,
            },
        }]

    def test_humanize_agent_access_patch_sends_only_what_was_given(self, monkeypatch):
        result, calls = self._agent_access_patch(monkeypatch, "--enabled")

        assert result.exit_code == 0, result.output
        assert calls == [{"enabled": True}]

    def test_humanize_agent_access_patch_clears_instructions(self, monkeypatch):
        result, calls = self._agent_access_patch(monkeypatch, "--clear_instructions")

        assert result.exit_code == 0, result.output
        assert calls == [{"instructions": None}]

    def test_humanize_agent_access_patch_options_apply_on_top_of_the_config(self, monkeypatch, tmp_path):
        config_path = tmp_path / "access.json"
        config_path.write_text(json.dumps({
            "enabled": False,
            "question_settings": {"improvements": {"instructions": "Name the one change you'd make first."}},
        }))

        result, calls = self._agent_access_patch(
            monkeypatch,
            "--config", str(config_path),
            "--enabled",
            "--question_instructions", "job=Say teacher.",
        )

        assert result.exit_code == 0, result.output
        assert calls == [{
            "enabled": True,
            "question_settings": {
                "improvements": {"instructions": "Name the one change you'd make first."},
                "job": {"instructions": "Say teacher."},
            },
        }]

    @pytest.mark.parametrize(
        "args",
        [
            [],  # nothing to change
            ["--question_instructions", "improvements"],  # no =TEXT
            ["--question_instructions", "=text"],  # no question
            ["--instructions", "x", "--clear_instructions"],  # contradictory
        ],
    )
    def test_humanize_agent_access_patch_usage_errors(self, monkeypatch, args):
        result, calls = self._agent_access_patch(monkeypatch, *args)

        assert result.exit_code != 0
        assert calls == []

    def test_humanize_agent_access_patch_rejects_an_invalid_config(self, monkeypatch, tmp_path):
        config_path = tmp_path / "access.json"
        config_path.write_text(json.dumps({"participation_mode": "role_play"}))

        result, calls = self._agent_access_patch(monkeypatch, "--config", str(config_path))

        assert result.exit_code != 0
        assert json.loads(result.output)["error"]["code"] == "VALIDATION_ERROR"
        assert calls == []

    @pytest.mark.parametrize(
        "question_settings",
        ["improvements", 5, [["improvements", {"instructions": "Name at least one specific change, not a general comment."}]]],
    )
    @pytest.mark.parametrize(
        "flags, code",
        [
            ([], "VALIDATION_ERROR"),
            (["--question_instructions", "job=Say teacher."], "USAGE_ERROR"),
            (["--clear_question", "job"], "USAGE_ERROR"),
        ],
    )
    def test_humanize_agent_access_patch_rejects_non_object_question_settings(
        self, monkeypatch, tmp_path, question_settings, flags, code
    ):
        config_path = tmp_path / "access.json"
        config_path.write_text(json.dumps({"question_settings": question_settings}))

        result, calls = self._agent_access_patch(
            monkeypatch, "--config", str(config_path), *flags
        )

        assert result.exit_code != 0
        assert json.loads(result.output)["error"]["code"] == code
        assert calls == []

    def test_humanize_agent_access_patch_checks_names_against_the_survey(self, monkeypatch, tmp_path):
        from edsl.questions import QuestionFreeText
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.json"
        survey_path.write_text(json.dumps(Survey([
            QuestionFreeText(question_name="improvements", question_text="What would you improve?"),
        ]).to_dict()))

        result, calls = self._agent_access_patch(
            monkeypatch,
            "--survey", str(survey_path),
            "--question_instructions", "improvments=Name at least one specific change, not a general comment.",
        )
        assert result.exit_code != 0
        assert json.loads(result.output)["error"]["code"] == "VALIDATION_ERROR"
        assert calls == []

        result, calls = self._agent_access_patch(
            monkeypatch,
            "--survey", str(survey_path),
            "--question_instructions", "improvements=Name at least one specific change, not a general comment.",
            "--clear_question", "improvments",
        )
        assert result.exit_code == 0, result.output
        assert calls == [{
            "question_settings": {
                "improvements": {"instructions": "Name at least one specific change, not a general comment."},
                "improvments": None,
            },
        }]

    def test_humanize_status_backfills_agent_list_uuid(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def get_human_survey(self, human_survey_uuid):
                assert human_survey_uuid == "human-survey-uuid"
                return {
                    "uuid": human_survey_uuid,
                    "agent_list_uuid": None,
                    "status": "active",
                }

            def get_human_survey_agent_list(self, human_survey_uuid):
                assert human_survey_uuid == "human-survey-uuid"
                return {
                    "agent_list_config": {
                        "uuid": "agent-list-uuid",
                        "delivery_map": {"email": {"col_name": "email"}},
                    }
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "status", "human-survey-uuid"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["agent_list_uuid"] == "agent-list-uuid"
        assert out["data"]["agent_list_config"]["delivery_map"]["email"]["col_name"] == "email"

    def test_humanize_preview(self, tmp_path, monkeypatch):
        from edsl.surveys import Survey
        import edsl.coop

        survey_path = tmp_path / "survey.json"
        schema_path = tmp_path / "schema.json"
        survey_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")
        schema_path.write_text(json.dumps({"questions": {}}), encoding="utf-8")

        class FakeCoop:
            def get_survey_preview_url(self, survey, humanize_schema=None):
                assert type(survey).__name__ == "Survey"
                assert humanize_schema == {"questions": {}}
                return "https://example.com/preview"

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "preview",
                "--survey",
                str(survey_path),
                "--schema",
                str(schema_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["preview_url"] == "https://example.com/preview"

    def test_humanize_create_from_survey(self, tmp_path, monkeypatch):
        from edsl.surveys import Survey
        import edsl.coop

        survey_path = tmp_path / "survey.json"
        schema_path = tmp_path / "schema.json"
        delivery_map_path = tmp_path / "delivery_map.json"
        survey_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")
        schema_path.write_text(json.dumps({"questions": {}}), encoding="utf-8")
        delivery_map_path.write_text(json.dumps({"email": "survey"}), encoding="utf-8")

        class FakeCoop:
            def create_human_survey(
                self,
                survey,
                scenario_list=None,
                scenario_list_method=None,
                human_survey_name=None,
                survey_description=None,
                survey_alias=None,
                survey_visibility=None,
                scenario_list_description=None,
                scenario_list_alias=None,
                scenario_list_visibility=None,
                agent_list=None,
                agent_list_description=None,
                agent_list_alias=None,
                agent_list_visibility=None,
                humanize_schema=None,
                delivery_map=None,
            ):
                assert type(survey).__name__ == "Survey"
                assert scenario_list is None
                assert scenario_list_method is None
                assert agent_list is None
                assert human_survey_name == "Demo survey"
                assert survey_alias == "demo-survey"
                assert survey_visibility == "unlisted"
                assert humanize_schema == {"questions": {}}
                assert delivery_map == {"email": "survey"}
                return {"uuid": "human-survey-uuid", "name": human_survey_name}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "create",
                "--survey",
                str(survey_path),
                "--name",
                "Demo survey",
                "--schema",
                str(schema_path),
                "--survey_alias",
                "demo-survey",
                "--survey_visibility",
                "unlisted",
                "--delivery_map",
                str(delivery_map_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["uuid"] == "human-survey-uuid"
        # Nothing was copied, so nothing is said about it.
        assert out["warnings"] == []

    def test_humanize_create_warns_when_assets_were_copied(self, tmp_path, monkeypatch):
        """Naming another author's asset copies it, so the uuid the survey now
        references is not the one that was sent."""
        from edsl.surveys import Survey
        import edsl.coop

        survey_path = tmp_path / "survey.json"
        survey_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")

        class FakeCoop:
            def create_human_survey(self, survey, **kwargs):
                return {
                    "uuid": "human-survey-uuid",
                    "name": "Demo survey",
                    "asset_substitutions": {"theirs": "mine"},
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "create",
                "--survey",
                str(survey_path),
                "--name",
                "Demo survey",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["asset_substitutions"] == {"theirs": "mine"}
        assert len(out["warnings"]) == 1
        assert "theirs -> mine" in out["warnings"][0]

    def test_humanize_create_requires_exactly_one_source(self):
        result = CliRunner().invoke(cli_module.app, ["humanize", "create"])

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"

    def test_humanize_create_requires_scenario_pair(self, tmp_path):
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.json"
        survey_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "create",
                "--survey",
                str(survey_path),
                "--scenario_method",
                "randomize",
            ],
        )

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"

    def test_humanize_create_uses_scenarios_from_jobs(self, tmp_path, monkeypatch):
        from edsl.jobs import Jobs
        from edsl.questions import QuestionFreeText
        from edsl.scenarios import ScenarioList
        from edsl.surveys import Survey
        import edsl.coop

        jobs_path = tmp_path / "jobs.ep"
        scenarios = ScenarioList.from_list("city", ["Boston"])
        Jobs(
            survey=Survey(
                [
                    QuestionFreeText(
                        question_name="visit",
                        question_text="What would you visit in {{ city }}?",
                    )
                ]
            ),
            models=[],
            scenarios=scenarios,
        ).git.save(jobs_path)

        class FakeCoop:
            def create_human_survey(
                self, survey, scenario_list=None, scenario_list_method=None, **kwargs
            ):
                assert type(survey).__name__ == "Survey"
                assert scenario_list == scenarios
                assert scenario_list_method == "ordered"
                return {"uuid": "human-survey-uuid"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "create",
                "--jobs",
                str(jobs_path),
                "--scenario_method",
                "ordered",
            ],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["uuid"] == "human-survey-uuid"

    def test_humanize_create_rejects_scenario_method_for_empty_jobs(self, tmp_path):
        from edsl.jobs import Jobs

        jobs_path = tmp_path / "jobs.ep"
        Jobs(survey=Jobs.example().survey, models=[], scenarios=[]).git.save(jobs_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "create",
                "--jobs",
                str(jobs_path),
                "--scenario_method",
                "ordered",
            ],
        )

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert "requires scenarios" in out["error"]["message"]

    def test_humanize_responses_fetches_and_saves_results(self, tmp_path, monkeypatch):
        from edsl.results import Results
        import edsl.coop

        output_path = tmp_path / "responses.ep"

        class FakeCoop:
            def get_human_survey_responses(self, human_survey_uuid, include_partial=False):
                assert human_survey_uuid == "human-survey-uuid"
                assert include_partial is False
                return Results.example()

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "responses",
                "human-survey-uuid",
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["human_survey_uuid"] == "human-survey-uuid"
        assert out["data"]["object_type"] == "Results"
        assert out["data"]["saved"]["format"] == "ep"
        assert output_path.exists()

    def test_humanize_responses_without_output_includes_save_hint(self, monkeypatch):
        from edsl.results import Results
        import edsl.coop

        class FakeCoop:
            def get_human_survey_responses(self, human_survey_uuid, include_partial=False):
                assert human_survey_uuid == "human-survey-uuid"
                assert include_partial is False
                return Results.example()

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "responses", "human-survey-uuid"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert "--output responses.ep" in out["data"]["next_step"]

    def test_humanize_responses_include_partial(self, monkeypatch):
        from edsl.results import Results
        import edsl.coop

        calls = []

        class FakeCoop:
            def get_human_survey_responses(self, human_survey_uuid, include_partial=False):
                calls.append(include_partial)
                return Results.example()

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "responses", "human-survey-uuid", "--include-partial"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert calls == [True]
        assert out["data"]["include_partial"] is True
        # The save hint asks for the same responses.
        assert (
            "ep humanize responses human-survey-uuid --include-partial --output responses.ep"
            in out["data"]["next_step"]
        )

    def test_humanize_qr_saves_file(self, tmp_path, monkeypatch):
        import edsl.coop

        output_path = tmp_path / "qr.png"

        class FakeQr:
            def save(self, path):
                Path(path).write_bytes(b"png")

        class FakeCoop:
            def get_human_survey_qr_code(self, human_survey_uuid):
                assert human_survey_uuid == "human-survey-uuid"
                return FakeQr()

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "qr", "human-survey-uuid", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["saved_to"] == str(output_path)
        assert output_path.read_bytes() == b"png"

    def test_humanize_schema_css_and_respondents(self, tmp_path, monkeypatch):
        import edsl.coop

        schema_path = tmp_path / "schema.json"
        css_path = tmp_path / "style.css"
        schema_path.write_text(json.dumps({"questions": {"q0": {"optional": True}}}), encoding="utf-8")
        css_path.write_text(".survey { color: red; }", encoding="utf-8")

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial_schema):
                assert human_survey_uuid == "human-survey-uuid"
                assert partial_schema == {"questions": {"q0": {"optional": True}}}
                return {"humanize_schema": partial_schema}

            def patch_human_survey_css(self, human_survey_uuid, css):
                assert human_survey_uuid == "human-survey-uuid"
                assert css == ".survey { color: red; }"
                return {"message": "updated"}

            def get_human_survey_respondents(
                self, human_survey_uuid, page=1, page_size=50, status=None, updated_since=None,
                link_expired=None,
            ):
                assert human_survey_uuid == "human-survey-uuid"
                assert page == 2
                assert page_size == 5
                assert (status, updated_since, link_expired) == (None, None, None)
                return {"respondents": [{"respondent_uuid": "resp-uuid"}], "page": page}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        schema_result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "schema", "patch", "human-survey-uuid", "--schema", str(schema_path)],
        )
        css_result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "css", "patch", "human-survey-uuid", "--file", str(css_path)],
        )
        respondents_result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "respondents", "human-survey-uuid", "--page", "2", "--page_size", "5"],
        )

        assert schema_result.exit_code == 0, schema_result.output
        assert css_result.exit_code == 0, css_result.output
        assert respondents_result.exit_code == 0, respondents_result.output
        assert json.loads(schema_result.output)["data"]["humanize_schema"]["questions"]["q0"]["optional"] is True
        assert json.loads(css_result.output)["data"]["message"] == "updated"
        assert json.loads(respondents_result.output)["data"]["respondents"][0]["respondent_uuid"] == "resp-uuid"

    def test_humanize_respondents_filters_and_all_pages(self, monkeypatch):
        import edsl.coop

        calls = []

        class FakeCoop:
            def get_human_survey_respondents(self, human_survey_uuid, **kwargs):
                calls.append(("page", kwargs))
                return {"respondents": [{"agent_index": 3}], "total": 1}

            def _get_all_human_survey_respondents(self, human_survey_uuid, **kwargs):
                calls.append(("all", kwargs))
                return [{"agent_index": 1}, {"agent_index": 2}]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        since = "2026-06-01T12:00:00Z"
        filtered = CliRunner().invoke(
            cli_module.app,
            ["humanize", "respondents", "human-survey-uuid", "--status", "in_progress,completed", "--updated-since", since, "--link-expired"],
        )
        everything = CliRunner().invoke(
            cli_module.app,
            ["humanize", "respondents", "human-survey-uuid", "--all", "--page_size", "10", "--status", "completed"],
        )

        assert filtered.exit_code == 0, filtered.output
        assert everything.exit_code == 0, everything.output
        assert calls == [
            ("page", {"page": 1, "page_size": 50, "status": "in_progress,completed", "updated_since": since, "link_expired": True}),
            ("all", {"page_size": 10, "status": "completed", "updated_since": None, "link_expired": None}),
        ]
        assert json.loads(everything.output)["data"] == {
            "respondents": [{"agent_index": 1}, {"agent_index": 2}],
            "total": 2,
        }

    def test_humanize_expire_and_reopen_links(self, monkeypatch):
        import edsl.coop

        calls = []

        class FakeCoop:
            def expire_human_survey_respondent_links(self, human_survey_uuid, **kwargs):
                calls.append(("expire", human_survey_uuid, kwargs))
                return {"changed": [{"agent_index": 3}], "unchanged": []}

            def reopen_human_survey_respondent_links(self, human_survey_uuid, **kwargs):
                calls.append(("reopen", human_survey_uuid, kwargs))
                return {"changed": [], "unchanged": []}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        expired = CliRunner().invoke(
            cli_module.app,
            ["humanize", "expire-links", "hs", "--agent-index", "3", "--agent-index", "5", "--respondent", "resp-1"],
        )
        reopened = CliRunner().invoke(
            cli_module.app, ["humanize", "reopen-links", "hs", "--agent-index", "3"]
        )
        empty = CliRunner().invoke(cli_module.app, ["humanize", "expire-links", "hs"])

        assert expired.exit_code == 0, expired.output
        assert reopened.exit_code == 0, reopened.output
        assert json.loads(expired.output)["data"]["changed"] == [{"agent_index": 3}]
        assert calls == [
            ("expire", "hs", {"respondent_uuids": ["resp-1"], "agent_indexes": [3, 5]}),
            ("reopen", "hs", {"respondent_uuids": [], "agent_indexes": [3]}),
        ]
        assert empty.exit_code != 0
        assert "--agent-index" in empty.output

    def _js_survey_path(self, tmp_path):
        from edsl.questions import QuestionCompute, QuestionFreeText
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.json"
        survey = Survey(
            [
                QuestionFreeText(question_name="feedback", question_text="Any feedback?"),
                QuestionCompute(question_name="total", question_text="{{ 1 + 1 }}"),
            ]
        )
        survey_path.write_text(json.dumps(survey.to_dict()), encoding="utf-8")
        return survey_path

    def test_humanize_schema_create_javascript(self, tmp_path):
        script_path = tmp_path / "feedback.js"
        script_path.write_text("ep.log('shown');\n", encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "schema", "create",
                "--survey", str(self._js_survey_path(tmp_path)),
                "--javascript", f"feedback:question.ready={script_path}",
            ],
        )

        assert result.exit_code == 0, result.output
        schema = json.loads(result.output)["data"]["schema"]
        assert schema["questions"]["feedback"]["javascript"] == {
            "hooks": {"question.ready": "ep.log('shown');\n"}
        }

    def test_humanize_schema_create_clears_only_selected_scripts(self, tmp_path):
        from edsl import QuestionFreeText, Survey

        names = ["crossing", "reason", "board"]
        survey = Survey([QuestionFreeText(question_name=name, question_text=name) for name in names])
        survey_path = tmp_path / "survey.json"
        survey_path.write_text(json.dumps(survey.to_dict()))
        pilot = {
            "survey": {"custom_css": ".edsl-question-text { color: navy; }"},
            "questions": {
                name: {"optional": True, "javascript": {"hooks": {"question.ready": f"ep.log('{name}');"}}}
                for name in names
            },
        }
        source = tmp_path / "pilot.json.gz"
        original = gzip.compress(json.dumps(pilot).encode())
        source.write_bytes(original)
        output = tmp_path / "public.json"
        args = [
            "humanize", "schema", "create", "--survey", str(survey_path),
            "--base-schema", str(source), "--output", str(output),
            "--clear-javascript", "crossing", "--clear-javascript", "reason",
        ]
        result = CliRunner().invoke(cli_module.app, args)

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["status"] == "ok"
        assert source.read_bytes() == original
        for name in ("crossing", "reason"):
            pilot["questions"][name]["javascript"] = None
        assert json.loads(output.read_text()) == pilot

        saved = output.read_bytes()
        result = CliRunner().invoke(cli_module.app, args + ["--clear-javascript", "misspelled"])
        assert result.exit_code == cli_module.EXIT_VALIDATION, result.output
        assert "misspelled" in json.loads(result.output)["error"]["message"]
        assert output.read_bytes() == saved

    def test_humanize_schema_create_javascript_on_compute_fails_validation(self, tmp_path):
        script_path = tmp_path / "total.js"
        script_path.write_text("ep.log('shown');", encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "schema", "create",
                "--survey", str(self._js_survey_path(tmp_path)),
                "--javascript", f"total:question.ready={script_path}",
            ],
        )

        assert result.exit_code == cli_module.EXIT_VALIDATION, result.output

    @pytest.mark.parametrize(
        "spec, exit_code",
        [
            ("feedback={path}", "EXIT_USAGE"),
            ("feedback:={path}", "EXIT_USAGE"),
            (":question.ready={path}", "EXIT_USAGE"),
            ("feedback:question.submit={path}", "EXIT_VALIDATION"),
        ],
    )
    def test_humanize_schema_create_javascript_needs_a_known_hook(
        self, tmp_path, spec, exit_code
    ):
        script_path = tmp_path / "feedback.js"
        script_path.write_text("ep.log('shown');", encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "schema", "create",
                "--survey", str(self._js_survey_path(tmp_path)),
                "--javascript", spec.format(path=script_path),
            ],
        )

        assert result.exit_code == getattr(cli_module, exit_code), result.output

    @pytest.mark.parametrize("contents", [None, "  \n"])
    def test_humanize_schema_create_javascript_rejects_missing_or_empty_file(
        self, tmp_path, contents
    ):
        script_path = tmp_path / "feedback.js"
        if contents is not None:
            script_path.write_text(contents, encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "schema", "create",
                "--survey", str(self._js_survey_path(tmp_path)),
                "--javascript", f"feedback:question.ready={script_path}",
            ],
        )

        assert result.exit_code == cli_module.EXIT_USAGE, result.output

    def test_humanize_schema_set_javascript_and_clear(self, tmp_path, monkeypatch):
        import edsl.coop

        script_path = tmp_path / "feedback.js"
        script_path.write_text("ep.log('shown');", encoding="utf-8")
        patches = []

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial_schema):
                patches.append(partial_schema)
                return {"message": "updated"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "schema", "set", "human-survey-uuid",
                "--javascript", f"feedback:question.ready={script_path}",
                "--clear-javascript", "intro",
            ],
        )

        assert result.exit_code == 0, result.output
        assert patches == [
            {
                "questions": {
                    "feedback": {
                        "javascript": {"hooks": {"question.ready": "ep.log('shown');"}}
                    },
                    "intro": {"javascript": None},
                }
            }
        ]

    def test_humanize_schema_set_javascript_and_clear_same_question(self, tmp_path, monkeypatch):
        import edsl.coop

        script_path = tmp_path / "feedback.js"
        script_path.write_text("ep.log('shown');", encoding="utf-8")

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial_schema):
                raise AssertionError("nothing should be sent")

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "schema", "set", "human-survey-uuid",
                "--javascript", f"feedback:question.ready={script_path}",
                "--clear-javascript", "feedback",
            ],
        )

        assert result.exit_code == cli_module.EXIT_USAGE, result.output

    @pytest.mark.parametrize("allowed", [True, False])
    def test_humanize_custom_js_access(self, monkeypatch, allowed):
        import edsl.coop

        class FakeCoop:
            def get_custom_js_access(self):
                return allowed

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["humanize", "custom-js-access"])

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["custom_js_allowed"] is allowed
        assert ("next_step" in data) is not allowed

    @pytest.mark.parametrize("allowed", [True, False])
    def test_humanize_email_access(self, monkeypatch, allowed):
        import edsl.coop

        class FakeCoop:
            def get_humanize_email_access(self):
                return allowed

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["humanize", "email-access"])

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["email_allowed"] is allowed
        assert ("next_step" in data) is not allowed

    @pytest.mark.parametrize("command", ["custom-js-access", "email-access"])
    @pytest.mark.parametrize(
        "detail",
        [
            "The API key you provided is invalid.",
            "`Authorization` header is missing.",
        ],
    )
    def test_humanize_access_checks_fail_on_a_bad_key(
        self, monkeypatch, command, detail
    ):
        from requests import Response

        from edsl.coop.coop import Coop

        def unexpected_prompt(*args, **kwargs):
            pytest.fail("Access check waited for user input")

        response = Response()
        response.status_code = 401
        response.headers["X-EDSL-Version"] = "999.0.0"  # would offer an upgrade
        response._content = json.dumps({"detail": detail}).encode()
        monkeypatch.setattr(Coop, "_send_server_request", lambda self, **kw: response)
        monkeypatch.setattr(Coop, "_display_login_url", unexpected_prompt)
        monkeypatch.setattr(Coop, "_poll_for_api_key", unexpected_prompt)
        monkeypatch.setattr("builtins.input", unexpected_prompt)

        result = CliRunner().invoke(cli_module.app, ["humanize", command])

        assert result.exit_code == cli_module.EXIT_REMOTE, result.output
        out = json.loads(result.stdout)
        assert out["status"] == "error"
        assert out["error"]["code"] == "HUMANIZE_ERROR"

    def _events_coop(self, monkeypatch, fail_after_batches=None):
        """A Coop serving five events by cursor. It inherits the real cursor-following
        loop, so --all is exercised against actual batches."""
        import edsl.coop
        from edsl.coop.coop import Coop as RealCoop

        events = [{"id": f"e{n}", "event_name": f"name{n}"} for n in range(1, 6)]
        calls = []

        class FakeCoop(RealCoop):
            # include_previews from every request, batch and count alike.
            previews_asked = []

            def __init__(self):
                pass

            def get_human_survey_events(
                self, human_survey_uuid, *, after=None, limit=200, include_previews=False
            ):
                assert human_survey_uuid == "human-survey-uuid"
                calls.append((after, limit))
                FakeCoop.previews_asked.append(include_previews)
                if fail_after_batches is not None and len(calls) > fail_after_batches:
                    raise RuntimeError("connection lost")
                ids = [event["id"] for event in events]
                start = ids.index(after) + 1 if after else 0
                batch = events[start : start + limit]
                return {
                    "events": batch,
                    "next_cursor": batch[-1]["id"] if batch else after,
                    "has_more": start + limit < len(events),
                }

            def count_human_survey_events(self, human_survey_uuid, *, include_previews=False):
                assert human_survey_uuid == "human-survey-uuid"
                FakeCoop.previews_asked.append(include_previews)
                return len(events)

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        return events, calls

    def test_humanize_events_prints_one_batch(self, monkeypatch):
        events, _ = self._events_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "events", "human-survey-uuid", "--limit", "2"],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["events"] == events[:2]
        assert data["next_cursor"] == "e2"
        assert data["has_more"] is True

    @pytest.mark.parametrize("suffix", [".json", ".jsonl"])
    def test_humanize_events_all_follows_the_cursor(self, tmp_path, monkeypatch, suffix):
        events, calls = self._events_coop(monkeypatch)
        output_path = tmp_path / f"events{suffix}"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "events", "human-survey-uuid",
                "--all", "--limit", "2", "--output", str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["event_count"] == 5
        assert (data["next_cursor"], data["has_more"]) == ("e5", False)
        assert "events" not in data
        assert [after for after, _ in calls] == [None, "e2", "e4"]
        text = output_path.read_text(encoding="utf-8")
        if suffix == ".jsonl":
            assert [json.loads(line) for line in text.splitlines()] == events
        else:
            assert json.loads(text) == events
        assert list(tmp_path.iterdir()) == [output_path]

    def test_humanize_events_all_after_fetches_only_newer(self, tmp_path, monkeypatch):
        events, _ = self._events_coop(monkeypatch)
        output_path = tmp_path / "new.jsonl"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "events", "human-survey-uuid",
                "--all", "--after", "e3", "--output", str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        lines = output_path.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == events[3:]

    @pytest.mark.parametrize("suffix", [".json", ".jsonl"])
    def test_humanize_events_all_with_no_events(self, tmp_path, monkeypatch, suffix):
        events, _ = self._events_coop(monkeypatch)
        events.clear()
        output_path = tmp_path / f"events{suffix}"

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "events", "human-survey-uuid", "--all", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["event_count"] == 0
        text = output_path.read_text(encoding="utf-8")
        if suffix == ".json":
            assert json.loads(text) == []
        else:
            assert text == ""

    def test_humanize_events_failed_download_leaves_no_file(self, tmp_path, monkeypatch):
        """A file that stopped part way would look like the whole log."""
        self._events_coop(monkeypatch, fail_after_batches=1)
        output_path = tmp_path / "events.jsonl"
        output_path.write_text("previous export\n", encoding="utf-8")

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "events", "human-survey-uuid",
                "--all", "--limit", "2", "--output", str(output_path),
            ],
        )

        assert result.exit_code == cli_module.EXIT_REMOTE, result.output
        assert output_path.read_text(encoding="utf-8") == "previous export\n"
        assert list(tmp_path.iterdir()) == [output_path]

    def test_humanize_events_all_requires_output(self, monkeypatch):
        self._events_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app, ["humanize", "events", "human-survey-uuid", "--all"]
        )

        assert result.exit_code == cli_module.EXIT_USAGE, result.output

    def test_humanize_events_count(self, monkeypatch):
        _, calls = self._events_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app, ["humanize", "events", "human-survey-uuid", "--count"]
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["total"] == 5
        assert calls == []

    @pytest.mark.parametrize(
        "args",
        [["--limit", "2"], ["--all", "--limit", "2", "--output", "events.jsonl"], ["--count"]],
    )
    def test_humanize_events_leaves_previews_out_unless_asked(
        self, tmp_path, monkeypatch, args
    ):
        import edsl.coop

        self._events_coop(monkeypatch)
        monkeypatch.chdir(tmp_path)
        base = ["humanize", "events", "human-survey-uuid", *args]

        assert CliRunner().invoke(cli_module.app, base).exit_code == 0
        assert set(edsl.coop.Coop.previews_asked) == {False}
        edsl.coop.Coop.previews_asked.clear()
        result = CliRunner().invoke(cli_module.app, [*base, "--include-previews"])
        assert result.exit_code == 0, result.output
        assert set(edsl.coop.Coop.previews_asked) == {True}

    def test_humanize_events_count_rejects_fetch_options(self, tmp_path, monkeypatch):
        self._events_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "events", "human-survey-uuid",
                "--count", "--all", "--output", str(tmp_path / "events.jsonl"),
            ],
        )

        assert result.exit_code == cli_module.EXIT_USAGE, result.output

    def _interactions_coop(self, monkeypatch):
        """A Coop serving five interaction rows by cursor, with the real
        cursor-following loop. Records every request's filters."""
        import edsl.coop
        from edsl.coop.coop import Coop as RealCoop

        rows = [{"id": f"i{n}", "type": "page.shown"} for n in range(1, 6)]
        calls = []

        class FakeCoop(RealCoop):
            def __init__(self):
                pass

            def get_human_survey_interactions(
                self, human_survey_uuid, *, after=None, limit=100,
                response_uuid=None, include_previews=False,
            ):
                assert human_survey_uuid == "human-survey-uuid"
                calls.append((after, limit, response_uuid, include_previews))
                ids = [row["id"] for row in rows]
                start = ids.index(after) + 1 if after else 0
                batch = rows[start : start + limit]
                return {
                    "interactions": batch,
                    "next_cursor": batch[-1]["id"] if batch else after,
                    "has_more": start + limit < len(rows),
                }

            def count_human_survey_interactions(
                self, human_survey_uuid, *, response_uuid=None, include_previews=False
            ):
                calls.append(("count", response_uuid, include_previews))
                return len(rows)

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        return rows, calls

    def test_humanize_interactions_prints_one_batch(self, monkeypatch):
        rows, calls = self._interactions_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "interactions", "human-survey-uuid", "--limit", "2"],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["interactions"] == rows[:2]
        assert (data["next_cursor"], data["has_more"]) == ("i2", True)
        assert calls == [(None, 2, None, False)]

    @pytest.mark.parametrize("suffix", [".json", ".jsonl"])
    def test_humanize_interactions_all_follows_the_cursor_with_its_filters(
        self, tmp_path, monkeypatch, suffix
    ):
        rows, calls = self._interactions_coop(monkeypatch)
        output_path = tmp_path / f"interactions{suffix}"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "interactions", "human-survey-uuid",
                "--all", "--limit", "2", "--output", str(output_path),
                "--response", "response-uuid", "--include-previews",
            ],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["interaction_count"] == 5
        assert (data["next_cursor"], data["has_more"]) == ("i5", False)
        assert calls == [
            (after, 2, "response-uuid", True) for after in (None, "i2", "i4")
        ]
        text = output_path.read_text(encoding="utf-8")
        if suffix == ".jsonl":
            assert [json.loads(line) for line in text.splitlines()] == rows
        else:
            assert json.loads(text) == rows

    def test_humanize_interactions_count(self, monkeypatch):
        _, calls = self._interactions_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "interactions", "human-survey-uuid", "--count", "--include-previews"],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["total"] == 5
        assert calls == [("count", None, True)]

    @pytest.mark.parametrize(
        "args", [["--all"], ["--count", "--after", "i1"]]
    )
    def test_humanize_interactions_usage_errors(self, monkeypatch, args):
        self._interactions_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app, ["humanize", "interactions", "human-survey-uuid", *args]
        )

        assert result.exit_code == cli_module.EXIT_USAGE, result.output

    def _assistant_coop(self, monkeypatch):
        """A Coop serving five turns, five edits and three turns' messages by
        cursor, with the real cursor-following loops. Records every request's
        filters."""
        import edsl.coop
        from edsl.coop.coop import Coop as RealCoop

        turns = [{"turn": f"t{n}"} for n in range(1, 6)]
        edits = [{"edit": f"e{n}", "turn": f"t{n}"} for n in range(1, 6)]
        messages = [
            {"turn": f"t{n}", "seq": seq} for n in range(1, 4) for seq in range(2)
        ]
        calls = []

        def serve(rows, key, id_key, after, limit):
            ids = [row[id_key] for row in rows]
            start = ids.index(after) + 1 if after else 0
            batch = rows[start : start + limit]
            return {
                key: batch,
                "next_cursor": batch[-1][id_key] if batch else after,
                "has_more": start + limit < len(rows),
            }

        class FakeCoop(RealCoop):
            def __init__(self):
                pass

            def get_human_survey_assistant_turns(
                self, human_survey_uuid, *, after=None, limit=100,
                response_uuid=None, include_previews=False,
            ):
                assert human_survey_uuid == "human-survey-uuid"
                calls.append(("turns", after, limit, response_uuid, include_previews))
                return serve(turns, "turns", "turn", after, limit)

            def get_human_survey_assistant_edits(
                self, human_survey_uuid, *, after=None, limit=100,
                response_uuid=None, turn=None, include_previews=False,
            ):
                assert human_survey_uuid == "human-survey-uuid"
                calls.append(("edits", after, limit, response_uuid, turn, include_previews))
                rows = [row for row in edits if turn is None or row["turn"] == turn]
                return serve(rows, "edits", "edit", after, limit)

            def get_human_survey_assistant_messages(
                self, human_survey_uuid, *, after=None, limit=100,
                response_uuid=None, turn=None, include_previews=False,
            ):
                """Pages by whole turns, as the server does."""
                calls.append(("messages", after, limit, response_uuid, turn, include_previews))
                order = [f"t{n}" for n in range(1, 4) if turn in (None, f"t{n}")]
                start = order.index(after) + 1 if after else 0
                page = order[start : start + limit]
                return {
                    "messages": [row for row in messages if row["turn"] in page],
                    "next_cursor": page[-1] if page else after,
                    "has_more": start + limit < len(order),
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        return turns, edits, messages, calls

    @staticmethod
    def _trace(type, response, session, started, seq, **fields):
        """An interaction row, with every field its type has."""
        own = {
            "page.shown": {"page_key": "p"},
            "page.submitted": {"page_key": "p"},
            "form.edited": {
                "question": "q", "value": "v", "draft_type": "free_text",
                "draft_version": 1, "closed_by": "blur", "change_count": 1,
                "draft_write": "applied", "value_omitted": False, "chars": None,
            },
            "chat.message_sent": {"turn": None, "refused": None},
            "chat.reply_ended": {"turn": None, "status": "complete", "error_kind": None},
            "assistant.edit_applied": {
                "edit": None, "question": "q", "value": "v", "draft_type": "free_text",
                "draft_version": 1, "draft_write": "applied",
            },
            "assistant.edit_undone": {"edit": None, "question": "q", "value": "v"},
        }[type]
        return {
            "type": type, "response_uuid": response, "is_preview": False,
            "page_id": "p1", "session": session, "session_started_at": started,
            "seq": seq, "at": f"2026-10-26T14:00:{seq:02d}Z", **own, **fields,
        }

    @staticmethod
    def _message(turn, response, kind, turn_status="complete", **fields):
        return {
            "kind": kind, "turn": turn, "thread": f"th-{response}",
            "turn_status": turn_status, "response_uuid": response,
            "is_preview": False, "page_id": "p1",
            "seq": 0, "at": "2026-10-26T14:01:00Z", **fields,
        }

    @staticmethod
    def _edit(edit, turn, response, server_outcome, **fields):
        return {
            "edit": edit, "turn": turn, "response_uuid": response, "is_preview": False,
            "page_id": "p1", "question": "q", "value": "v", "draft_type": "free_text",
            "draft_version": 1, "server_outcome": server_outcome, "rejection": None,
            "outcome": "applied" if server_outcome == "sent" else None, "reason": None,
            "at": "2026-10-26T14:01:00Z", **fields,
        }

    def _conversation_coop(self, monkeypatch):
        """A Coop holding two responses. The first was opened twice, its second
        visit's rows received first; its one turn filled one answer and was refused
        another. The second has no trace: its turn's message, an edit its browser
        never reported, and its reply."""
        import edsl.coop
        from edsl.coop.coop import Coop as RealCoop

        trace, msg, edit = self._trace, self._message, self._edit
        first, second = "2026-10-26T14:00:00Z", "2026-10-26T14:05:00Z"
        interactions = [
            trace("page.shown", "r1", "s2", second, 0),
            trace("page.submitted", "r1", "s2", second, 1),
            trace("page.shown", "r1", "s1", first, 0),
            trace("form.edited", "r1", "s1", first, 1, question="job", value="Mana",
                  closed_by="interval"),
            trace("chat.message_sent", "r1", "s1", first, 2, turn="t1"),
            trace("assistant.edit_applied", "r1", "s1", first, 3, edit="e1",
                  question="job", value="Manager"),
            trace("chat.reply_ended", "r1", "s1", first, 4, turn="t1"),
            trace("form.edited", "r1", "s1", first, 5, question="job", value="Lead"),
        ]
        messages = [
            msg("t2", "r2", "respondent_message", text="hi"),
            msg("t2", "r2", "assistant_text", text="Hello.", status="complete"),
            msg("t1", "r1", "respondent_message", text="I'm a manager"),
            msg("t1", "r1", "edit_receipt", edit="e1", question="job"),
            msg("t1", "r1", "assistant_text", text="Done.", status="complete"),
        ]
        edits = [
            edit("e1", "t1", "r1", "sent", question="job", value="Manager"),
            edit("e2", "t1", "r1", "rejected", question="age",
                 rejection={"reason": "not_fillable", "message": "No."}),
            edit("e3", "t2", "r2", "sent", outcome="sent"),
        ]
        calls = []

        class FakeCoop(RealCoop):
            def __init__(self):
                self.url = "https://example.test"

            def get_all_human_survey_interactions(
                self, human_survey_uuid, *, response_uuid=None, include_previews=False,
            ):
                calls.append(("interactions", response_uuid, include_previews))
                return [dict(row) for row in interactions]

            def get_all_human_survey_assistant_messages(
                self, human_survey_uuid, *, response_uuid=None, include_previews=False,
            ):
                calls.append(("messages", response_uuid, include_previews))
                return [dict(row) for row in messages]

            def get_all_human_survey_assistant_edits(
                self, human_survey_uuid, *, response_uuid=None, include_previews=False,
            ):
                calls.append(("edits", response_uuid, include_previews))
                return [dict(row) for row in edits]

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        return FakeCoop, calls

    def test_humanize_assistant_conversations_put_the_trace_in_order_and_place_the_rest(
        self, tmp_path, monkeypatch
    ):
        _, calls = self._conversation_coop(monkeypatch)
        output_path = tmp_path / "conversations.jsonl"

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assistant", "conversations", "human-survey-uuid", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        rows = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()]
        assert json.loads(result.output)["data"]["row_count"] == len(rows) == 12
        assert [(r["response_uuid"], r["position"], r["kind"], r["placed"]) for r in rows] == [
            # The first visit, then the second, though the second's rows came first.
            ("r1", 0, "page_shown", "trace"),
            ("r1", 1, "answer", "trace"),
            ("r1", 2, "message", "trace"),
            ("r1", 3, "assistant_edit", "trace"),
            ("r1", 4, "edit_rejected", "before_reply"),
            ("r1", 5, "reply", "trace"),
            ("r1", 6, "answer", "trace"),
            ("r1", 7, "page_shown", "trace"),
            ("r1", 8, "page_submitted", "trace"),
            # No trace: placed by its turn, after the response that has one.
            ("r2", 0, "message", "end"),
            ("r2", 1, "assistant_edit", "end"),
            ("r2", 2, "reply", "end"),
        ]
        answer, message, filled, rejected, reply, typed = rows[1:7]
        assert (answer["value"], answer["saved"], answer["turn"]) == ("Mana", "interval", None)
        assert (message["text"], message["turn"], message["seq"]) == ("I'm a manager", "t1", 2)
        assert (filled["value"], filled["outcome"], filled["turn"]) == ("Manager", "applied", "t1")
        assert (rejected["question"], rejected["rejection"]["reason"]) == ("age", "not_fillable")
        assert (reply["text"], reply["status"], reply["ended"]) == ("Done.", "complete", "complete")
        assert typed["value"] == "Lead"
        assert (rows[10]["outcome"], rows[10]["session"], rows[11]["text"]) == ("sent", None, "Hello.")
        # Every row of a kind has the same fields, filled or not.
        assert set(rows[1]) == set(rows[6])
        assert calls == [
            ("interactions", None, False),
            ("messages", None, False),
            ("edits", None, False),
        ]

    def test_conversations_place_what_a_closed_tab_or_lost_batch_left_out(self):
        from edsl.coop.human_survey_conversations import AssistantConversations

        trace, msg = self._trace, self._message
        started = "2026-10-26T14:00:00Z"
        rows = AssistantConversations.build(
            [
                # t1's tab closed before its reply ended.
                trace("chat.message_sent", "r1", "s1", started, 0, turn="t1"),
                trace("assistant.edit_applied", "r1", "s1", started, 1, edit="e1"),
                trace("form.edited", "r1", "s1", started, 2),
                # t2's message was in a batch that never arrived.
                trace("chat.reply_ended", "r1", "s1", started, 3, turn="t2",
                      status="stopped"),
            ],
            [
                msg("t1", "r1", "respondent_message", text="one"),
                msg("t1", "r1", "assistant_text", text="First.", status="complete"),
                msg("t2", "r1", "respondent_message", text="two",
                    turn_status="interrupted"),
                msg("t2", "r1", "assistant_text", text="Sec", status="interrupted",
                    turn_status="interrupted"),
            ],
            [self._edit("e1", "t1", "r1", "sent")],
        )

        assert [(r["kind"], r["turn"], r["placed"]) for r in rows] == [
            ("message", "t1", "trace"),
            ("assistant_edit", "t1", "trace"),
            # After the message and the edits that followed it.
            ("reply", "t1", "after_message"),
            ("answer", None, "trace"),
            ("message", "t2", "before_reply"),
            ("reply", "t2", "trace"),
        ]
        assert (rows[2]["text"], rows[2]["ended"]) == ("First.", None)
        assert (rows[4]["text"], rows[5]["status"], rows[5]["ended"]) == ("two", "interrupted", "stopped")
        assert [r["position"] for r in rows] == list(range(6))

    def test_conversations_put_an_edit_whose_fill_was_lost_before_its_undo(self):
        from edsl.coop.human_survey_conversations import AssistantConversations

        trace = self._trace
        started = "2026-10-26T14:00:00Z"
        rows = AssistantConversations.build(
            [
                trace("chat.message_sent", "r1", "s1", started, 0, turn="t1"),
                # The batch with e1's assistant.edit_applied was lost; its Undo arrived.
                trace("assistant.edit_undone", "r1", "s1", started, 2, edit="e1"),
                trace("chat.reply_ended", "r1", "s1", started, 3, turn="t1"),
            ],
            [
                # Closed while it waited on the browser: its text was all written.
                self._message("t1", "r1", "respondent_message", text="fill it",
                              turn_status="interrupted"),
                self._message("t1", "r1", "assistant_text", text="Done.", status="complete",
                              turn_status="interrupted"),
            ],
            [
                self._edit("e1", "t1", "r1", "sent", outcome="undone"),
                self._edit("e2", "t1", "r1", "sent", outcome="sent"),
            ],
        )

        assert [(r["kind"], r.get("edit"), r.get("outcome"), r["placed"]) for r in rows] == [
            ("message", None, None, "trace"),
            ("assistant_edit", "e1", "applied", "after_message"),
            ("edit_undone", "e1", None, "trace"),
            # Never reported at all: after the edits that followed the message.
            ("assistant_edit", "e2", "sent", "after_message"),
            ("reply", None, None, "trace"),
        ]
        # The turn's status, though its text was complete.
        assert (rows[-1]["text"], rows[-1]["status"]) == ("Done.", "interrupted")

    def test_humanize_assistant_conversations_for_one_response(self, monkeypatch):
        _, calls = self._conversation_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assistant", "conversations", "human-survey-uuid", "--response", "r1"],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["conversations"][0]["kind"] == "page_shown"
        assert calls[0] == ("interactions", "r1", False)

    def test_humanize_assistant_conversations_requires_output_for_a_whole_survey(self, monkeypatch):
        _, calls = self._conversation_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assistant", "conversations", "human-survey-uuid"],
        )

        assert result.exit_code != 0
        assert calls == []

    def test_human_survey_assistant_url(self, monkeypatch):
        FakeCoop, _ = self._conversation_coop(monkeypatch)

        assert FakeCoop().get_human_survey_assistant_url("hs-1") == (
            "https://example.test/home/human-surveys/hs-1/events/assistant"
        )

    def test_humanize_assistant_threads_all_follows_the_cursor(self, tmp_path, monkeypatch):
        import edsl.coop
        from edsl.coop.coop import Coop as RealCoop

        threads = [{"thread": f"th{n}"} for n in range(1, 4)]
        calls = []

        class FakeCoop(RealCoop):
            def __init__(self):
                pass

            def get_human_survey_assistant_threads(
                self, human_survey_uuid, *, after=None, limit=100,
                response_uuid=None, include_previews=False,
            ):
                calls.append((after, limit, response_uuid, include_previews))
                ids = [row["thread"] for row in threads]
                start = ids.index(after) + 1 if after else 0
                batch = threads[start : start + limit]
                return {
                    "threads": batch,
                    "next_cursor": batch[-1]["thread"] if batch else after,
                    "has_more": start + limit < len(threads),
                }

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        output_path = tmp_path / "threads.jsonl"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "assistant", "threads", "human-survey-uuid",
                "--all", "--limit", "2", "--output", str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert (data["thread_count"], data["next_cursor"], data["has_more"]) == (3, "th3", False)
        assert calls == [(None, 2, None, False), ("th2", 2, None, False)]
        lines = output_path.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == threads

    @pytest.mark.parametrize("command,cursor", [("pages", "r1:p2"), ("configs", "c2")])
    def test_humanize_assistant_pages_and_configs_follow_the_cursor(
        self, tmp_path, monkeypatch, command, cursor
    ):
        import edsl.coop
        from edsl.coop.coop import Coop as RealCoop

        key = {"pages": "page", "configs": "config"}[command]
        rows = (
            [{"response_uuid": "r1", "page_id": f"p{n}"} for n in range(1, 4)]
            if command == "pages"
            else [{"config": f"c{n}"} for n in range(1, 4)]
        )
        ids = [f"r1:{r['page_id']}" if command == "pages" else r["config"] for r in rows]
        calls = []

        def fetch(self, human_survey_uuid, *, after=None, limit=100,
                  response_uuid=None, include_previews=False):
            calls.append((after, limit))
            start = ids.index(after) + 1 if after else 0
            return {
                command: rows[start : start + limit],
                "next_cursor": ids[min(start + limit, len(ids)) - 1],
                "has_more": start + limit < len(rows),
            }

        class FakeCoop(RealCoop):
            def __init__(self):
                pass

        setattr(FakeCoop, f"get_human_survey_assistant_{command}", fetch)
        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        output_path = tmp_path / f"{command}.jsonl"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "assistant", command, "human-survey-uuid",
                "--all", "--limit", "2", "--output", str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data[f"{key}_count"] == 3
        assert calls == [(None, 2), (cursor, 2)]
        lines = output_path.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == rows

    def test_humanize_assistant_summary_prints_it(self, monkeypatch):
        import edsl.coop
        from edsl.coop.coop import Coop as RealCoop

        calls = []

        class FakeCoop(RealCoop):
            def __init__(self):
                pass

            def get_human_survey_assistant_summary(self, human_survey_uuid, *, include_previews=False):
                calls.append((human_survey_uuid, include_previews))
                return {"respondents": {"responses": 3, "offered": 2, "chatted": 1}}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assistant", "summary", "human-survey-uuid", "--include-previews"],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["respondents"]["chatted"] == 1
        assert calls == [("human-survey-uuid", True)]

    def test_humanize_assistant_turns_prints_one_batch(self, monkeypatch):
        turns, _, _, calls = self._assistant_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assistant", "turns", "human-survey-uuid", "--limit", "2"],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["turns"] == turns[:2]
        assert (data["next_cursor"], data["has_more"]) == ("t2", True)
        assert calls == [("turns", None, 2, None, False)]

    def test_humanize_assistant_turns_all_follows_the_cursor(self, tmp_path, monkeypatch):
        turns, _, _, calls = self._assistant_coop(monkeypatch)
        output_path = tmp_path / "turns.jsonl"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "assistant", "turns", "human-survey-uuid",
                "--all", "--limit", "2", "--output", str(output_path),
                "--response", "response-uuid", "--include-previews",
            ],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["turn_count"] == 5
        assert (data["next_cursor"], data["has_more"]) == ("t5", False)
        assert calls == [
            ("turns", after, 2, "response-uuid", True) for after in (None, "t2", "t4")
        ]
        lines = output_path.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == turns

    def test_humanize_assistant_edits_narrows_to_one_turn(self, tmp_path, monkeypatch):
        _, edits, _, calls = self._assistant_coop(monkeypatch)
        output_path = tmp_path / "edits.json"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "assistant", "edits", "human-survey-uuid",
                "--turn", "t3", "--output", str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["edit_count"] == 1
        assert json.loads(output_path.read_text(encoding="utf-8")) == [edits[2]]
        assert calls == [("edits", None, 100, None, "t3", False)]

    def test_humanize_assistant_messages_all_follows_turns(self, tmp_path, monkeypatch):
        _, _, messages, calls = self._assistant_coop(monkeypatch)
        output_path = tmp_path / "messages.jsonl"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "assistant", "messages", "human-survey-uuid",
                "--all", "--limit", "2", "--output", str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["message_count"] == 6
        assert (data["next_cursor"], data["has_more"]) == ("t3", False)
        assert calls == [
            ("messages", None, 2, None, None, False),
            ("messages", "t2", 2, None, None, False),
        ]
        lines = output_path.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == messages

    @pytest.mark.parametrize("command", ["messages", "turns", "edits"])
    def test_humanize_assistant_all_requires_output(self, monkeypatch, command):
        self._assistant_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "assistant", command, "human-survey-uuid", "--all"],
        )

        assert result.exit_code == cli_module.EXIT_USAGE, result.output

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
    @pytest.mark.parametrize("existing", [False, True])
    def test_humanize_events_file_is_private(self, tmp_path, monkeypatch, existing):
        """Payloads can be sensitive, so other users on the machine can't read them,
        including when an existing, readable file is overwritten."""
        self._events_coop(monkeypatch)
        output_path = tmp_path / "events.jsonl"
        if existing:
            output_path.write_text("old\n", encoding="utf-8")
            output_path.chmod(0o644)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "events", "human-survey-uuid", "--all", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        assert output_path.stat().st_mode & 0o777 == 0o600
        assert "old" not in output_path.read_text(encoding="utf-8")

    @pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
    @pytest.mark.parametrize("target_exists", [True, False])
    def test_humanize_events_writes_through_a_symlink(self, tmp_path, monkeypatch, target_exists):
        """An output that is a symlink stays one, and the file it points to gets the
        new export, rather than the link being replaced by a plain file."""
        events, _ = self._events_coop(monkeypatch)
        real = tmp_path / "exports" / "2026-10-05.jsonl"
        real.parent.mkdir()
        if target_exists:
            real.write_text("old\n", encoding="utf-8")
        link = tmp_path / "latest.jsonl"
        link.symlink_to(real)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "events", "human-survey-uuid", "--all", "--output", str(link)],
        )

        assert result.exit_code == 0, result.output
        assert link.is_symlink()
        assert link.resolve() == real.resolve()
        lines = real.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == events
        assert list(real.parent.iterdir()) == [real]

    def test_humanize_events_rejects_other_output_formats(self, tmp_path, monkeypatch):
        self._events_coop(monkeypatch)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "events", "human-survey-uuid",
                "--output", str(tmp_path / "events.csv"),
            ],
        )

        assert result.exit_code == cli_module.EXIT_USAGE, result.output

    def test_humanize_links_exports_csv_without_printing_tokens(self, tmp_path, monkeypatch):
        from edsl.dataset import Dataset
        import edsl.coop

        output_path = tmp_path / "respondent-links.csv"
        personal_url = "https://example.test/respond?token=secret-token"

        class FakeCoop:
            def get_human_survey_respondent_links(self, human_survey_uuid, *, include_preview_urls=False, strict=True):
                assert human_survey_uuid == "human-survey-uuid"
                assert include_preview_urls is False
                assert strict is True
                return Dataset([
                    {"agent_name": ["Alice"]},
                    {"respondent_uuid": ["respondent-uuid"]},
                    {"url": [personal_url]},
                    {"response_status": ["not_started"]},
                ])

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "links", "human-survey-uuid", "--output", str(output_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["saved_to"] == str(output_path)
        assert out["data"]["respondent_count"] == 1
        assert out["data"]["qr_count"] == 0
        assert out["data"]["sensitive"] is True
        assert personal_url not in result.output
        assert personal_url in output_path.read_text(encoding="utf-8")

    def test_humanize_links_failed_write_keeps_previous_export(self, tmp_path, monkeypatch):
        """A CSV that fails part way through must not erase the export it replaces."""
        from edsl.dataset import Dataset
        import edsl.coop

        output_path = tmp_path / "respondent-links.csv"
        output_path.write_text("previous export\n", encoding="utf-8")

        class FakeCoop:
            def get_human_survey_respondent_links(self, human_survey_uuid, *, include_preview_urls=False, strict=True):
                return Dataset([
                    {"respondent_uuid": ["respondent-uuid"]},
                    {"url": ["https://example.test/respond?token=secret-token"]},
                ])

        def failing_to_csv(self, filename=None, **kwargs):
            with open(filename, "w", encoding="utf-8") as f:
                f.write("respondent_uuid,url\npartial")
            raise OSError("disk full")

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        monkeypatch.setattr(Dataset, "to_csv", failing_to_csv)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "links", "human-survey-uuid", "--output", str(output_path)],
        )

        assert result.exit_code == cli_module.EXIT_REMOTE, result.output
        assert output_path.read_text(encoding="utf-8") == "previous export\n"
        assert list(tmp_path.iterdir()) == [output_path]

    def test_humanize_links_can_generate_personal_qr_codes(self, tmp_path, monkeypatch):
        from edsl.dataset import Dataset
        import edsl.coop
        import edsl.scenarios.contrib.qr_code

        output_path = tmp_path / "respondent-links.csv"
        qr_dir = tmp_path / "qr"

        class FakeCoop:
            def get_human_survey_respondent_links(self, *args, **kwargs):
                return Dataset([
                    {"agent_name": ["Alice"]},
                    {"respondent_uuid": ["respondent-uuid"]},
                    {"url": ["https://example.test/respond?token=secret-token"]},
                    {"response_status": ["not_started"]},
                ])

        class FakeQRCode:
            def __init__(self, url):
                assert "secret-token" in url

            def save(self, path):
                Path(path).write_bytes(b"png")

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        monkeypatch.setattr(edsl.scenarios.contrib.qr_code, "QRCode", FakeQRCode)

        result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "links", "human-survey-uuid", "--output", str(output_path), "--qr-dir", str(qr_dir)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        qr_path = qr_dir / "respondent-respondent-uuid.png"
        assert out["data"]["qr_count"] == 1
        assert qr_path.read_bytes() == b"png"
        assert str(qr_path) in output_path.read_text(encoding="utf-8")
        # Written through temporary files, none of which are left behind.
        assert list(qr_dir.iterdir()) == [qr_path]
        # Links and QR codes are credentials: private to their owner.
        if sys.platform != "win32":
            assert output_path.stat().st_mode & 0o777 == 0o600
            assert qr_path.stat().st_mode & 0o777 == 0o600

    @pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
    def test_humanize_links_qr_through_a_symlink_keeps_png(self, tmp_path, monkeypatch):
        """A .png QR path that is a symlink to a file without that extension is still
        written as a PNG: the format follows the name asked for, not the link's target."""
        from edsl.dataset import Dataset
        import edsl.coop
        import edsl.scenarios.contrib.qr_code

        qr_dir = tmp_path / "qr"
        qr_dir.mkdir()
        archived = tmp_path / "archive" / "respondent-respondent-uuid"
        archived.parent.mkdir()
        archived.write_bytes(b"old")
        qr_path = qr_dir / "respondent-respondent-uuid.png"
        qr_path.symlink_to(archived)
        saved_to = []

        class FakeCoop:
            def get_human_survey_respondent_links(self, *args, **kwargs):
                return Dataset([
                    {"respondent_uuid": ["respondent-uuid"]},
                    {"url": ["https://example.test/respond?token=secret-token"]},
                ])

        class FakeQRCode:
            """Picks its format from the extension, as the real image library does."""

            def __init__(self, url):
                pass

            def save(self, path):
                saved_to.append(path)
                if not path.endswith(".png"):
                    raise ValueError(f"unknown file extension: {path}")
                Path(path).write_bytes(b"png")

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        monkeypatch.setattr(edsl.scenarios.contrib.qr_code, "QRCode", FakeQRCode)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize", "links", "human-survey-uuid",
                "--output", str(tmp_path / "links.csv"), "--qr-dir", str(qr_dir),
            ],
        )

        assert result.exit_code == 0, result.output
        assert saved_to and saved_to[0].endswith(".png")
        assert qr_path.is_symlink()
        assert archived.read_bytes() == b"png"

    def test_humanize_schema_set_from_direct_controls(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def patch_human_survey_humanize_schema(self, human_survey_uuid, partial_schema):
                assert human_survey_uuid == "human-survey-uuid"
                assert partial_schema == {
                    "questions": {
                        "feedback": {"optional": True},
                        "rating": {
                            "format": {"type": "dropdown"},
                            "comment": {"label": "Why?"},
                            "navigation": {"allow_back_past": False},
                        },
                    },
                    "survey": {"navigation": {"back_button": True}},
                }
                return {"humanize_schema": partial_schema}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "schema",
                "set",
                "human-survey-uuid",
                "--optional",
                "feedback",
                "--format",
                "rating=dropdown",
                "--comment",
                "rating=Why?",
                "--back-button",
                "--no-back-past",
                "rating",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["humanize_schema"]["questions"]["feedback"]["optional"] is True
        assert out["data"]["schema"]["questions"]["rating"]["format"]["type"] == "dropdown"

    def test_humanize_agent_list_commands(self, tmp_path, monkeypatch):
        import edsl.coop

        delivery_map_path = tmp_path / "delivery_map.json"
        delivery_map_path.write_text(json.dumps({"email": {"col_name": "email"}}), encoding="utf-8")

        class FakeCoop:
            def get_human_survey_agent_list(self, human_survey_uuid):
                assert human_survey_uuid == "human-survey-uuid"
                return {"agent_list_config": {"uuid": "agent-list-uuid"}}

            def patch_human_survey_agent_list(
                self, human_survey_uuid, delivery_map=None, anonymous=None, allow_resubmit=None
            ):
                assert human_survey_uuid == "human-survey-uuid"
                assert delivery_map == {"email": {"col_name": "email"}}
                assert anonymous is True
                assert allow_resubmit is False
                return {"uuid": "agent-list-uuid", "anonymous": anonymous}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        get_result = CliRunner().invoke(
            cli_module.app,
            ["humanize", "agent-list", "get", "human-survey-uuid"],
        )
        patch_result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "agent-list",
                "patch",
                "human-survey-uuid",
                "--delivery_map",
                str(delivery_map_path),
                "--anonymous",
                "--no_allow_resubmit",
            ],
        )

        assert get_result.exit_code == 0, get_result.output
        assert patch_result.exit_code == 0, patch_result.output
        assert json.loads(get_result.output)["data"]["agent_list_config"]["uuid"] == "agent-list-uuid"
        assert json.loads(patch_result.output)["data"]["anonymous"] is True

    def test_humanize_delivery_commands(self, tmp_path, monkeypatch):
        import edsl.coop

        routes_path = tmp_path / "routes.json"
        routes_path.write_text(
            json.dumps([{"channel": "email", "subtype": "respondent"}]),
            encoding="utf-8",
        )

        class FakeCoop:
            def create_human_survey_delivery(self, human_survey_uuid, name, routes=None):
                assert human_survey_uuid == "human-survey-uuid"
                assert name == "Delivery"
                assert routes == [{"channel": "email", "subtype": "respondent"}]
                return {"delivery_uuid": "delivery-uuid"}

            def list_human_survey_deliveries(self, human_survey_uuid, page=1, page_size=50):
                assert page == 2
                return {"deliveries": [{"delivery_uuid": "delivery-uuid"}], "page": page}

            def get_human_survey_delivery(self, human_survey_uuid, delivery_uuid):
                assert delivery_uuid == "delivery-uuid"
                return {"delivery_uuid": delivery_uuid, "status": "completed"}

            def list_human_survey_delivery_tasks(self, human_survey_uuid, delivery_uuid, page=1, page_size=50):
                assert delivery_uuid == "delivery-uuid"
                return {"tasks": [{"task_uuid": "task-uuid"}]}

            def get_human_survey_delivery_task(self, human_survey_uuid, task_uuid):
                assert task_uuid == "task-uuid"
                return {"task_uuid": task_uuid}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        commands = [
            ["humanize", "deliveries", "create", "human-survey-uuid", "--name", "Delivery", "--routes", str(routes_path)],
            ["humanize", "deliveries", "list", "human-survey-uuid", "--page", "2"],
            ["humanize", "deliveries", "get", "human-survey-uuid", "delivery-uuid"],
            ["humanize", "deliveries", "tasks", "human-survey-uuid", "delivery-uuid"],
            ["humanize", "deliveries", "task", "human-survey-uuid", "task-uuid"],
        ]

        outputs = []
        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output
            outputs.append(json.loads(result.output)["data"])

        assert outputs[0]["delivery_uuid"] == "delivery-uuid"
        assert outputs[1]["deliveries"][0]["delivery_uuid"] == "delivery-uuid"
        assert outputs[4]["task_uuid"] == "task-uuid"

    def test_humanize_prolific_commands(self, tmp_path, monkeypatch):
        from edsl.results import Results
        from edsl.coop.coop_prolific_filters import CoopProlificFilters
        from edsl.scenarios import Scenario
        import edsl.coop

        config_path = tmp_path / "prolific.json"
        output_path = tmp_path / "prolific-responses.ep"
        demographics_path = tmp_path / "prolific-demographics.csv"
        demographics_csv = "Submission id,Age,Sex\ns1,30,Female\ns2,41,Male\n"
        config_path.write_text(
            json.dumps(
                {
                    "name": "Demo",
                    "description": "Demo study",
                    "num_participants": 2,
                    "estimated_completion_time_minutes": 5,
                    "participant_payment_cents": 100,
                }
            ),
            encoding="utf-8",
        )

        filters = CoopProlificFilters([
            Scenario({"filter_id": "age", "type": "range", "select_filter_options": None}),
            Scenario({"filter_id": "country", "type": "select",
                      "select_filter_options": {"1": "United States"}}),
        ])

        class FakeCoop:
            def list_prolific_filters(self):
                return filters

            def calculate_prolific_study_cost(
                self, participant_payment_cents, num_participants, estimated_completion_time_minutes
            ):
                assert participant_payment_cents == 100
                assert num_participants == 2
                assert estimated_completion_time_minutes == 5
                return {"cost_cents": 240, "cost_credits": 2.4}

            def get_prolific_study_settings(self):
                return {
                    "key_source": "ep",
                    "charged_in_credits": True,
                    "participant_limit": 100,
                    "participant_limit_applies": True,
                }

            def create_prolific_study(self, human_survey_uuid, **config):
                assert human_survey_uuid == "human-survey-uuid"
                assert config["name"] == "Demo"
                return {"study_id": "study-id", "status": "UNPUBLISHED"}

            def publish_prolific_study(self, human_survey_uuid, study_id):
                assert human_survey_uuid == "human-survey-uuid"
                assert study_id == "study-id"
                return {"study_id": study_id, "status": "ACTIVE"}

            def get_prolific_study_responses(self, human_survey_uuid, study_id):
                assert human_survey_uuid == "human-survey-uuid"
                assert study_id == "study-id"
                return Results.example()

            def get_prolific_study_demographics(
                self, human_survey_uuid, study_id, save_path=None
            ):
                assert human_survey_uuid == "human-survey-uuid"
                assert study_id == "study-id"
                if save_path is not None:
                    with open(save_path, "w", encoding="utf-8", newline="") as f:
                        f.write(demographics_csv)
                return demographics_csv

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        commands = [
            ["humanize", "prolific", "filters"],
            [
                "humanize",
                "prolific",
                "cost",
                "--participant_payment_cents",
                "100",
                "--num_participants",
                "2",
                "--estimated_completion_time_minutes",
                "5",
            ],
            ["humanize", "prolific", "create", "human-survey-uuid", "--config", str(config_path)],
            ["humanize", "prolific", "publish", "human-survey-uuid", "study-id"],
            [
                "humanize",
                "prolific",
                "responses",
                "human-survey-uuid",
                "study-id",
                "--output",
                str(output_path),
            ],
            ["humanize", "prolific", "settings"],
            [
                "humanize",
                "prolific",
                "demographics",
                "human-survey-uuid",
                "study-id",
                "--output",
                str(demographics_path),
            ],
            ["humanize", "prolific", "demographics", "human-survey-uuid", "study-id"],
        ]

        outputs = []
        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output
            outputs.append(json.loads(result.output)["data"])

        assert outputs[5]["participant_limit"] == 100
        assert outputs[5]["key_source"] == "ep"
        assert outputs[0]["filter_count"] == 2
        assert outputs[1]["cost_cents"] == 240
        assert outputs[2]["study_id"] == "study-id"
        assert outputs[3]["status"] == "ACTIVE"
        assert outputs[4]["saved"]["format"] == "ep"
        assert output_path.exists()
        assert outputs[6]["participant_count"] == 2
        assert outputs[6]["columns"] == ["Submission id", "Age", "Sex"]
        assert outputs[6]["saved"] == {"path": str(demographics_path), "format": "csv"}
        assert demographics_path.read_text(encoding="utf-8") == demographics_csv
        assert "next_step" in outputs[7]

    @pytest.mark.parametrize(
        ("action", "method_name"),
        [("stop", "stop_prolific_study"), ("delete", "delete_prolific_study")],
    )
    def test_humanize_prolific_irreversible_actions_require_confirmation(
        self, action, method_name, monkeypatch
    ):
        import edsl.coop

        calls = []

        class FakeCoop:
            def stop_prolific_study(self, human_survey_uuid, study_id):
                calls.append(("stop_prolific_study", human_survey_uuid, study_id))
                return {"study_id": study_id, "status": "STOPPED"}

            def delete_prolific_study(self, human_survey_uuid, study_id):
                calls.append(("delete_prolific_study", human_survey_uuid, study_id))
                return {"study_id": study_id, "deleted": True}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        runner = CliRunner()
        command = [
            "humanize",
            "prolific",
            action,
            "human-survey-uuid",
            "study-id",
        ]

        refused = runner.invoke(cli_module.app, command)
        assert refused.exit_code == 2
        assert json.loads(refused.output)["error"]["code"] == "CONFIRMATION_REQUIRED"
        assert calls == []

        confirmed = runner.invoke(cli_module.app, [*command, "--yes"])
        assert confirmed.exit_code == 0, confirmed.output
        assert calls == [(method_name, "human-survey-uuid", "study-id")]

    def test_humanize_delivery_create_route_helper(self, monkeypatch):
        import edsl.coop

        class FakeCoop:
            def create_human_survey_delivery(self, human_survey_uuid, name, routes=None):
                assert routes == [
                    {
                        "channel": "email",
                        "subtype": "owner",
                        "delivery_template": {
                            "source": "expected_parrot",
                            "name": "owner_response_received",
                        },
                        "subject": "Owner note",
                    }
                ]
                return {"delivery_uuid": "delivery-uuid", "routes": routes}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "deliveries",
                "create",
                "human-survey-uuid",
                "--name",
                "Delivery",
                "--owner-email-template",
                "owner_response_received",
                "--subject",
                "Owner note",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["routes"][0]["subtype"] == "owner"

    def test_humanize_delivery_wait(self, monkeypatch):
        import edsl.coop
        import edsl.cli_humanize_helpers as helper_module

        class FakeCoop:
            def __init__(self):
                self.calls = 0

            def get_human_survey_delivery(self, human_survey_uuid, delivery_uuid):
                self.calls += 1
                if self.calls == 1:
                    return {"delivery_uuid": delivery_uuid, "status": "running"}
                return {"delivery_uuid": delivery_uuid, "status": "completed"}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        monkeypatch.setattr(helper_module.time, "sleep", lambda _: None)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "humanize",
                "deliveries",
                "wait",
                "human-survey-uuid",
                "delivery-uuid",
                "--poll_interval",
                "0.1",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["completed"] is True
        assert out["data"]["polls"] == 2

    def test_humanize_schedule_commands(self, tmp_path, monkeypatch):
        import edsl.coop

        route_path = tmp_path / "route.json"
        template_path = tmp_path / "template.html"
        filter_path = tmp_path / "filter.json"
        route_path.write_text(json.dumps({"channel": "email", "subtype": "respondent"}), encoding="utf-8")
        template_path.write_text("<p>Hello</p>", encoding="utf-8")
        filter_path.write_text(json.dumps({"type": "group", "conditions": []}), encoding="utf-8")

        class FakeCoop:
            def create_human_survey_one_time_schedule(self, human_survey_uuid, name, run_at, routes=None):
                assert name == "One"
                assert run_at == "2026-07-05T12:00:00Z"
                return {"schedule_uuid": "schedule-uuid", "schedule_type": "one_time"}

            def create_human_survey_cron_schedule(
                self, human_survey_uuid, name, cron_expression, timezone, max_jobs=None, deadline=None, start_at=None, routes=None
            ):
                assert cron_expression == "0 9 * * MON"
                assert timezone == "America/New_York"
                assert max_jobs == 3
                return {"schedule_uuid": "schedule-uuid", "schedule_type": "cron"}

            def list_human_survey_schedules(self, human_survey_uuid, page=1, page_size=50):
                return {"schedules": [{"schedule_uuid": "schedule-uuid"}], "page": page}

            def get_human_survey_schedule(self, human_survey_uuid, schedule_uuid):
                return {"schedule_uuid": schedule_uuid}

            def update_human_survey_one_time_schedule(self, human_survey_uuid, schedule_uuid, run_at):
                assert run_at == "2026-07-06T12:00:00Z"
                return {"schedule_uuid": schedule_uuid, "run_at": run_at}

            def update_human_survey_cron_schedule(
                self, human_survey_uuid, schedule_uuid, cron_expression=None, timezone=None, max_jobs=None, deadline=None, start_at=None
            ):
                assert timezone == "UTC"
                return {"schedule_uuid": schedule_uuid, "timezone": timezone}

            def set_human_survey_schedule_active(self, human_survey_uuid, schedule_uuid, is_active):
                assert is_active is True
                return {"schedule_uuid": schedule_uuid, "is_active": is_active}

            def delete_human_survey_schedule(self, human_survey_uuid, schedule_uuid):
                return {"deleted": schedule_uuid}

            def add_human_survey_schedule_route(self, human_survey_uuid, schedule_uuid, route_config):
                assert route_config == {"channel": "email", "subtype": "respondent"}
                return {"route_uuid": "route-uuid"}

            def delete_human_survey_schedule_route(self, human_survey_uuid, schedule_uuid, route_uuid):
                return {"deleted": route_uuid}

            def patch_human_survey_schedule_respondent_email_route(
                self, human_survey_uuid, schedule_uuid, route_uuid, delivery_template=None, respondent_filter=None, subject=None
            ):
                assert delivery_template == "<p>Hello</p>"
                assert respondent_filter == {"type": "group", "conditions": []}
                assert subject == "Hi"
                return {"route_uuid": route_uuid, "subject": subject}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        commands = [
            ["humanize", "schedules", "create-one-time", "human-survey-uuid", "--name", "One", "--run_at", "2026-07-05T12:00:00Z"],
            ["humanize", "schedules", "create-cron", "human-survey-uuid", "--name", "Cron", "--cron_expression", "0 9 * * MON", "--timezone", "America/New_York", "--max_jobs", "3"],
            ["humanize", "schedules", "list", "human-survey-uuid"],
            ["humanize", "schedules", "get", "human-survey-uuid", "schedule-uuid"],
            ["humanize", "schedules", "update-one-time", "human-survey-uuid", "schedule-uuid", "--run_at", "2026-07-06T12:00:00Z"],
            ["humanize", "schedules", "update-cron", "human-survey-uuid", "schedule-uuid", "--timezone", "UTC"],
            ["humanize", "schedules", "activate", "human-survey-uuid", "schedule-uuid"],
            ["humanize", "schedules", "delete", "human-survey-uuid", "schedule-uuid"],
            ["humanize", "schedules", "route-add", "human-survey-uuid", "schedule-uuid", "--route", str(route_path)],
            ["humanize", "schedules", "route-delete", "human-survey-uuid", "schedule-uuid", "route-uuid"],
            [
                "humanize", "schedules", "route-patch-respondent-email",
                "human-survey-uuid", "schedule-uuid", "route-uuid",
                "--template_file", str(template_path),
                "--respondent_filter", str(filter_path),
                "--subject", "Hi",
            ],
        ]

        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output

    @pytest.mark.parametrize(
        "type_args,callback_type",
        [
            ([], "human_survey.answer_matched"),
            (["--type", "human_survey.response_submitted"], "human_survey.response_submitted"),
        ],
    )
    def test_humanize_answer_callback(self, type_args, callback_type, monkeypatch):
        from edsl.coop import Coop

        requests = []
        def send(self, *, uri, method, payload):
            requests.append(payload)
            return MockResponse()

        class MockResponse:
            def json(self):
                return {"callback_uuid": "callback-id"}

        monkeypatch.setattr(Coop, "_send_server_request", send)
        monkeypatch.setattr(Coop, "_resolve_server_response", lambda *args: None)
        args = ["humanize", "callbacks", "create", "survey-id", "--name", "Urgent",
                "--question", "priority", "--equals", "urgent", *type_args]
        result = CliRunner().invoke(cli_module.app, args)
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["callback_uuid"] == "callback-id"
        assert requests[0]["callback_type"] == callback_type
        assert requests[0]["answer_condition"] == {
            "question_name": "priority", "operator": "equals", "value": "urgent",
        }
        assert requests[0]["routes"][0]["subtype"] == "owner"
        webhook = {"channel": "webhook", "subtype": "endpoint", "url": "https://alerts.example.org/triage"}
        result = CliRunner().invoke(cli_module.app, args + ["--callback-url", webhook["url"]])
        assert result.exit_code == 0, result.output
        assert requests[-1]["routes"] == [webhook]
        result = CliRunner().invoke(cli_module.app, args + [
            "--callback-url", webhook["url"], "--owner-email-template", "owner_answer_matched",
        ])
        assert result.exit_code == 0, result.output
        assert [route["channel"] for route in requests[-1]["routes"]] == ["email", "webhook"]
        invalid = CliRunner().invoke(cli_module.app, args + ["--contains", "urgent"])
        assert invalid.exit_code == 2
        wrong_type = CliRunner().invoke(cli_module.app, [
            "humanize", "callbacks", "create", "survey-id", "--name", "Urgent",
            "--type", "human_survey_respondent.completed",
            "--question", "priority", "--equals", "urgent",
        ])
        assert wrong_type.exit_code == 2
        assert len(requests) == 3

    def test_humanize_callback_commands(self, tmp_path, monkeypatch):
        import edsl.coop

        route_path = tmp_path / "route.json"
        route_path.write_text(json.dumps({"channel": "email", "subtype": "respondent"}), encoding="utf-8")

        class FakeCoop:
            def create_human_survey_callback(self, human_survey_uuid, name, callback_type, routes=None, max_fires=None):
                assert callback_type == "human_survey_respondent.completed"
                assert max_fires == 2
                return {"callback_uuid": "callback-uuid", "name": name}

            def list_human_survey_callbacks(self, human_survey_uuid, page=1, page_size=50):
                return {"callbacks": [{"callback_uuid": "callback-uuid"}], "page": page}

            def get_human_survey_callback(self, human_survey_uuid, callback_uuid):
                return {"callback_uuid": callback_uuid}

            def patch_human_survey_callback(self, human_survey_uuid, callback_uuid, name=None):
                assert name == "Renamed"
                return {"callback_uuid": callback_uuid, "name": name}

            def set_human_survey_callback_active(self, human_survey_uuid, callback_uuid, is_active):
                return {"callback_uuid": callback_uuid, "is_active": is_active}

            def delete_human_survey_callback(self, human_survey_uuid, callback_uuid):
                return {"deleted": callback_uuid}

            def add_human_survey_callback_route(self, human_survey_uuid, callback_uuid, route_config):
                assert route_config == {"channel": "email", "subtype": "respondent"}
                return {"route_uuid": "route-uuid"}

            def delete_human_survey_callback_route(self, human_survey_uuid, callback_uuid, route_uuid):
                return {"deleted": route_uuid}

            def patch_human_survey_callback_respondent_email_route(
                self, human_survey_uuid, callback_uuid, route_uuid, delivery_template=None, respondent_filter=None, subject=None
            ):
                assert subject == "Hi"
                return {"route_uuid": route_uuid, "subject": subject}

        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)

        commands = [
            [
                "humanize", "callbacks", "create", "human-survey-uuid",
                "--name", "Callback",
                "--type", "human_survey_respondent.completed",
                "--routes", str(route_path),
                "--max_fires", "2",
            ],
            ["humanize", "callbacks", "list", "human-survey-uuid"],
            ["humanize", "callbacks", "get", "human-survey-uuid", "callback-uuid"],
            ["humanize", "callbacks", "patch", "human-survey-uuid", "callback-uuid", "--name", "Renamed"],
            ["humanize", "callbacks", "activate", "human-survey-uuid", "callback-uuid"],
            ["humanize", "callbacks", "deactivate", "human-survey-uuid", "callback-uuid"],
            ["humanize", "callbacks", "delete", "human-survey-uuid", "callback-uuid"],
            ["humanize", "callbacks", "route-add", "human-survey-uuid", "callback-uuid", "--route", str(route_path)],
            ["humanize", "callbacks", "route-delete", "human-survey-uuid", "callback-uuid", "route-uuid"],
            ["humanize", "callbacks", "route-patch-respondent-email", "human-survey-uuid", "callback-uuid", "route-uuid", "--subject", "Hi"],
        ]

        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output


# ---------------------------------------------------------------------------
# ep results (using a fabricated Results file)
# ---------------------------------------------------------------------------

class TestResults:
    @pytest.fixture
    def results_file(self, tmp_path):
        """Create a minimal Results file for testing via direct construction."""
        from edsl import QuestionFreeText, Survey, Agent
        from edsl.language_models import Model
        from edsl.scenarios import Scenario
        from edsl.results import Results

        q = QuestionFreeText(question_name="q0", question_text="Say hi")
        survey = Survey(questions=[q])
        a = Agent(traits={"age": 30})

        # Build a Results object without running a survey
        from edsl.results.result import Result

        result = Result(
            agent=a,
            scenario=Scenario(),
            model=Model("test", service_name="test"),
            iteration=0,
            answer={"q0": "hello"},
        )
        results = Results(survey=survey, data=[result])

        path = tmp_path / "results.json"
        path.write_text(json.dumps(results.to_dict(), indent=2, default=str))
        return str(path)

    @pytest.mark.parametrize("extension,format_flags", [
        ("ndjson", []), ("jsonl", []), ("txt", ["--format", "ndjson"]), ("txt", ["--format", "jsonl"])
    ])
    def test_export_json_lines_partner_projection(self, results_file, tmp_path, extension, format_flags):
        path = Path(results_file)
        saved = json.loads(path.read_text())
        base = saved["data"][0]
        rows = [
            ("007", True, [], None, "sí\nline two"),
            ("private", False, ["X"], 9, "do not include"),
            ("7", True, None, 0, '"Hey"'),
            ("0007", True, ["X", "Y"], 2, None),
        ]
        saved["data"] = [
            {**base, "scenario": {"ticket": ticket, "internal": "private"},
             "answer": {"ok": ok, "things": things, "days": days, "q0": text}}
            for ticket, ok, things, days, text in rows
        ]
        path.write_text(json.dumps(saved))
        original = path.read_bytes()
        dest = tmp_path / f"handoff.{extension}"
        args = ["results", "export", results_file, "--output", str(dest), *format_flags]
        for column, label in [("scenario.ticket", "ticket"), ("answer.things", "requests"),
                              ("answer.days", "days"), ("answer.q0", "note")]:
            if extension == "txt":
                args.extend(["--column", column, "--header", column, label])
            else:
                args.extend(["--field", column, label])
        result = CliRunner().invoke(cli_module.app, [*args, "--filter", "answer.ok == True"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)["data"]
        assert data["format"] == "jsonl" and data["row_count"] == 3
        assert data["headers"] == ["ticket", "requests", "days", "note"]
        assert [json.loads(line) for line in dest.read_text().splitlines()] == [
            {"ticket": t, "requests": choices, "days": d, "note": n} for t, ok, choices, d, n in rows if ok
        ]
        result = CliRunner().invoke(cli_module.app, [*args, "--filter", "answer.days == 100"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["data"]["row_count"] == 0
        assert dest.read_bytes() == b""
        assert path.read_bytes() == original

    def test_overlapping_feed_columns_write_one_record_per_result(self, results_file, tmp_path):
        dest = tmp_path / "feed.jsonl"
        run = CliRunner().invoke(cli_module.app, ["results", "export", results_file,
                                 "--column", "answer.q0", "--column", "answer.*", "-o", str(dest)])
        assert run.exit_code == 0, run.output
        assert json.loads(run.stdout)["data"]["row_count"] == 1
        assert [json.loads(line) for line in dest.read_text().splitlines()] == [{"answer.q0": "hello"}]

    def test_ambiguous_field_spec_preserves_existing_export(self, results_file, tmp_path):
        dest = tmp_path / "partner.ndjson"
        dest.write_text("previous")
        args = ["results", "export", results_file, "--field", "answer.q0", "reply", "-o", str(dest)]
        for extra in (["--column", "agent.age", "--header", "agent.age", "reply"],
                      ["--header", "answer.q0", "answer"],
                      ["--field", "agent.age", "reply"], ["--field", "answer.q0", "second"]):
            run = CliRunner().invoke(cli_module.app, args + extra)
            assert run.exit_code == 2, run.output
            assert dest.read_text() == "previous"

    def test_bad_json_lines_do_not_replace_previous_feed(self, results_file, tmp_path):
        source = Path(results_file)
        saved = json.loads(source.read_text())
        base = saved["data"][0]
        saved["data"] = [{**base, "answer": {"q0": value}} for value in ["valid first row", float("inf")]]
        source.write_text(json.dumps(saved))
        dest = tmp_path / "partner.jsonl"
        dest.write_text('{"prior": true}\n')
        args = ["results", "export", results_file, "--column", "answer.q0", "--output", str(dest)]
        run = CliRunner().invoke(cli_module.app, args)
        assert run.exit_code == 5, run.output
        assert "row 2" in json.loads(run.stdout)["error"]["message"]
        assert dest.read_text() == '{"prior": true}\n'
        run = CliRunner().invoke(cli_module.app, args + ["--column", "agent.age", "--header", "agent.age", "answer.q0"])
        assert run.exit_code == 2 and dest.read_text() == '{"prior": true}\n'
        original = source.read_bytes()
        run = CliRunner().invoke(cli_module.app, ["results", "export", str(source), "--output", str(source)])
        assert run.exit_code == 2 and source.read_bytes() == original

    @pytest.mark.parametrize("extension", ["csv", "json"])
    def test_export_renames_selected_fields(self, results_file, tmp_path, extension):
        dest = tmp_path / f"out.{extension}"
        run = CliRunner().invoke(cli_module.app, ["results", "export", results_file, "-o", str(dest),
                                 "--column", "answer.q0", "--header", "answer.q0", "reply"])
        assert run.exit_code == 0, run.output
        assert json.loads(run.stdout)["data"]["headers"] == ["reply"]
        if extension == "csv":
            assert dest.read_text().splitlines() == ["reply", "hello"]
        else:
            assert json.loads(dest.read_text()) == [{"reply": "hello"}]

    def test_columns(self, results_file):
        out = run_cli("results", "columns", "--file", results_file)
        cols = out["data"]["columns"]
        assert isinstance(cols, list)
        assert len(cols) > 0
        # Should have answer columns
        assert any(c.startswith("answer.") for c in cols)

    def test_select(self, results_file):
        out = run_cli("results", "select", "--file", results_file, "--column", "answer.q0")
        data = out["data"]["data"]
        assert isinstance(data, list)
        assert len(data) > 0

    @pytest.mark.parametrize("command, flags", [
        ("columns", []), ("select", ["--column", "answer.q0"]),
        ("head", ["--limit", "1", "--column", "answer.q0"]),
        ("sample", ["--limit", "1", "--column", "answer.q0"]),
        ("summary", []), ("review", ["--column", "answer.q0"]),
        ("values", ["--column", "answer.q0"]), ("first", ["--column", "answer.q0"]),
        ("cost", []), ("export", []),
    ])
    def test_results_input_spellings_agree(self, results_file, tmp_path, command, flags):
        if command == "export":
            flags = ["--output", str(tmp_path / "answers.csv")]
        runner = CliRunner()
        positional = runner.invoke(cli_module.app, ["results", command, results_file, *flags])
        option = runner.invoke(cli_module.app, ["results", command, *flags, "--file", results_file])
        assert positional.exit_code == option.exit_code == 0, (positional.output, option.output)
        assert json.loads(positional.stdout) == json.loads(option.stdout)

    @pytest.mark.parametrize("command", ["columns", "select"])
    def test_results_preserve_stdin(self, results_file, command):
        runner = CliRunner()
        for args in (["-"], ["--file", "-"]):
            response = runner.invoke(cli_module.app, ["results", command, *args], input=Path(results_file).read_text())
            assert response.exit_code == 0, response.output
            assert json.loads(response.stdout)["status"] == "ok"

    def test_results_report_missing_and_duplicate_input(self, results_file):
        runner = CliRunner()
        for args in ([], [results_file, "--file", results_file], ["--file", results_file, "--file", results_file]):
            response = runner.invoke(cli_module.app, ["results", "columns", *args])
            assert response.exit_code == 2, response.output
            problem = json.loads(response.stdout)["error"]
            assert problem["code"] == "USAGE_ERROR"
            assert "--file" in problem["message"] + problem["suggestion"]

    @pytest.mark.parametrize("command", ["head", "sample"])
    def test_results_limit_alias(self, results_file, command):
        runner = CliRunner()
        for flag in ("--rows", "--limit"):
            response = runner.invoke(cli_module.app, ["results", command, results_file, flag, "0"])
            assert response.exit_code == 0, response.output
            assert json.loads(response.stdout)["data"]["data"] == []

    def test_export_limit_applies_after_filter(self, tmp_path):
        from edsl import Results

        results = Results.example()
        field = "how_feeling"
        assert len(results) >= 3
        target = "included"
        for index, row in enumerate(results):
            row.answer[field] = target if index in (1, 2) else "other"
            row.answer["record_id"] = index
        path = tmp_path / "records.json"
        path.write_text(json.dumps(results.to_dict(), default=str))
        dest = tmp_path / "selected.json"
        args = [
            "results", "export", str(path), "--column", "answer.record_id",
            "--filter", f"answer.{field} == {target!r}", "--format", "json", "--output", str(dest),
        ]
        runner = CliRunner()
        limited = runner.invoke(cli_module.app, [*args, "--limit", "1"])
        assert limited.exit_code == 0, limited.output
        assert json.loads(limited.stdout)["data"]["row_count"] == 1
        assert json.loads(dest.read_text()) == [{"answer.record_id": 1}]
        empty = runner.invoke(cli_module.app, [*args, "--limit", "0"])
        assert empty.exit_code == 0 and json.loads(dest.read_text()) == []

    def test_zero_limit_export_keeps_csv_header(self, results_file, tmp_path):
        path = tmp_path / "headers.csv"
        result = CliRunner().invoke(cli_module.app, [
            "results", "export", results_file, "--column", "answer.q0", "--limit", "0", "--output", str(path),
        ])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["data"]["row_count"] == 0
        assert path.read_text().splitlines() == ["answer.q0"]

    def test_select_wildcard(self, results_file):
        out = run_cli("results", "select", "--file", results_file, "--column", "answer.*")
        data = out["data"]["data"]
        assert isinstance(data, list)
        assert len(data) > 0

    def test_select_with_limit(self, results_file):
        out = run_cli("results", "select", "--file", results_file, "--column", "answer.q0", "--limit", "1")
        data = out["data"]["data"]
        assert len(data) <= 1

    def test_results_commands_accept_package(self, tmp_path, results_file):
        from edsl.results import Results

        data = json.loads(Path(results_file).read_text(encoding="utf-8"))
        results = Results.from_dict(data)
        package_path = tmp_path / "results.ep"
        results.git.save(package_path)

        columns_result = CliRunner().invoke(
            cli_module.app,
            ["results", "columns", "--file", str(package_path)],
        )
        select_result = CliRunner().invoke(
            cli_module.app,
            ["results", "select", "--file", str(package_path), "--column", "answer.q0"],
        )

        assert columns_result.exit_code == 0, columns_result.output
        assert select_result.exit_code == 0, select_result.output
        columns = json.loads(columns_result.output)["data"]["columns"]
        rows = json.loads(select_result.output)["data"]["data"]
        assert "answer.q0" in columns
        assert rows[0]["answer.q0"] == "hello"

    def test_results_head_summary_and_export(self, tmp_path, results_file):
        csv_path = tmp_path / "results.csv"
        json_path = tmp_path / "selected-rows.json"

        head = CliRunner().invoke(
            cli_module.app,
            ["results", "head", results_file, "--column", "answer.q0", "--rows", "1"],
        )
        summary = CliRunner().invoke(cli_module.app, ["results", "summary", results_file])
        export_csv = CliRunner().invoke(
            cli_module.app,
            [
                "results",
                "export",
                results_file,
                "--column",
                "answer.q0",
                "--output",
                str(csv_path),
            ],
        )
        export_json = CliRunner().invoke(
            cli_module.app,
            [
                "results",
                "export",
                results_file,
                "--format",
                "json",
                "--output",
                str(json_path),
            ],
        )

        assert head.exit_code == 0, head.output
        assert summary.exit_code == 0, summary.output
        assert export_csv.exit_code == 0, export_csv.output
        assert export_json.exit_code == 0, export_json.output
        assert json.loads(head.output)["data"]["data"][0]["answer.q0"] == "hello"
        assert "answer.q0" in json.loads(summary.output)["data"]["answer_columns"]
        assert csv_path.read_text(encoding="utf-8").startswith("answer.q0")
        assert json.loads(json_path.read_text(encoding="utf-8"))[0]["answer.q0"] == "hello"

    def test_results_excel_export_preserves_literals_types_and_empty_groups(self, tmp_path, results_file, monkeypatch):
        from pathlib import Path
        load_workbook = pytest.importorskip("openpyxl").load_workbook

        src = Path(results_file)
        data = json.loads(src.read_text())
        data["data"][0]["scenario"].update(code="00017", absent=None)
        data["data"][0]["answer"].update(q0="=2+2", error_label="#N/A", count=0, items=["A", "B"])
        src.write_text(json.dumps(data))
        dest = tmp_path / "report.XLSX"
        names = ["scenario.code", "answer.count", "scenario.absent", "answer.q0", "answer.error_label", "answer.items"]
        args = ["results", "export", results_file, "--output", str(dest)]
        for name in names:
            args.extend(["--column", name])
        runner = CliRunner()
        result = runner.invoke(cli_module.app, args)
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["data"] == {"path": str(dest), "format": "xlsx", "row_count": 1}
        book = load_workbook(dest, read_only=True)
        try:
            header, row = list(book.active.rows)
            assert [cell.value for cell in header] == names
            assert [cell.value for cell in row] == ["00017", 0, None, "=2+2", "#N/A", '["A", "B"]']
            assert [row[i].data_type for i in (0, 1, 3, 4)] == ["s", "n", "s", "s"]
        finally:
            book.close()
        result = runner.invoke(cli_module.app, args + ["--filter", "agent.age < 0"])
        assert result.exit_code == 0, result.output
        book = load_workbook(dest, read_only=True)
        try:
            assert list(book.active.values) == [tuple(names)]
        finally:
            book.close()
        previous = dest.read_bytes()
        monkeypatch.setitem(sys.modules, "openpyxl", None)
        result = runner.invoke(cli_module.app, args)
        assert json.loads(result.stdout)["error"]["code"] == "MISSING_DEPENDENCY"
        assert dest.read_bytes() == previous

    def test_excel_export_retains_filtered_records_in_order(self, results_file, tmp_path):
        from copy import deepcopy
        from pathlib import Path
        load_workbook = pytest.importorskip("openpyxl").load_workbook
        source = Path(results_file)
        saved = json.loads(source.read_text())
        original, = saved["data"]
        saved["data"] = []
        for index, keep in enumerate((False, True, False, True)):
            row = deepcopy(original)
            row["answer"].update(q0=f"response {index}", keep=keep)
            row["scenario"]["code"] = f"00{index}"
            saved["data"].append(row)
        source.write_text(json.dumps(saved))
        target = tmp_path / "filtered.xlsx"
        result = CliRunner().invoke(cli_module.app, [
            "results", "export", str(source), "--output", str(target), "--filter", "answer.keep == True",
            "--column", "scenario.code", "--column", "answer.q0",
        ])
        assert result.exit_code == 0, result.output
        book = load_workbook(target, read_only=True)
        try:
            assert list(book.active.values) == [
                ("scenario.code", "answer.q0"), ("001", "response 1"), ("003", "response 3"),
            ]
        finally:
            book.close()

    def test_excel_branch_tabs_follow_filtered_order_and_preserve_text(self, results_file, tmp_path):
        from copy import deepcopy
        from pathlib import Path
        load_workbook = pytest.importorskip("openpyxl").load_workbook
        source = Path(results_file)
        saved = json.loads(source.read_text())
        template, = saved["data"]
        saved["data"] = []
        for index, branch in enumerate(("West", "Omitted", "East", "West")):
            row = deepcopy(template)
            row["scenario"].update(branch=branch, code=f"00{index}")
            row["answer"]["q0"] = "=2+2" if index == 3 else "#N/A"
            saved["data"].append(row)
        source.write_text(json.dumps(saved))
        dest = tmp_path / "branches.xlsx"
        args = ["results", "export", str(source), "--sheet-by", "scenario.branch",
                "--column", "scenario.code", "--header", "scenario.code", "Slip",
                "--column", "answer.q0", "-o", str(dest)]
        runner = CliRunner()
        result = runner.invoke(cli_module.app, args + ["--filter", "scenario.branch != 'Omitted'"])
        assert result.exit_code == 0, result.output
        report = json.loads(result.stdout)["data"]
        assert report["sheet_rows"] == {"West": 2, "East": 1}
        assert report["headers"] == ["Slip", "answer.q0"]
        book = load_workbook(dest, read_only=True)
        try:
            assert book.sheetnames == ["West", "East"]
            assert list(book["West"].values) == [("Slip", "answer.q0"), ("000", "#N/A"), ("003", "=2+2")]
            assert list(book["East"].values) == [("Slip", "answer.q0"), ("002", "#N/A")]
            assert all(cell.data_type == "s" for row in book["West"].rows for cell in row)
        finally:
            book.close()

        empty = runner.invoke(cli_module.app, args + ["--filter", "agent.age < 0"])
        assert empty.exit_code == 0, empty.output
        assert json.loads(empty.stdout)["data"]["sheet_rows"] == {"Results": 0}
        book = load_workbook(dest, read_only=True)
        try:
            assert book.sheetnames == ["Results"]
            assert list(book.active.values) == [("Slip", "answer.q0")]
        finally:
            book.close()
        previous = dest.read_bytes()
        for extra in (["--sheet-name", "Both"], ["--format", "csv"], ["--sheet-by", "scenario.typo"]):
            failed = runner.invoke(cli_module.app, args + extra)
            assert failed.exit_code == 2, failed.output
            assert dest.read_bytes() == previous
        for invalid in ("west", "Bad/Name", None, ["West"]):
            saved["data"][1]["scenario"]["branch"] = invalid
            source.write_text(json.dumps(saved))
            failed = runner.invoke(cli_module.app, args)
            assert failed.exit_code == 2, failed.output
            assert dest.read_bytes() == previous

    def test_excel_handoff_labels_preserve_rows_and_reject_typos(self, tmp_path, results_file):
        load_workbook = pytest.importorskip("openpyxl").load_workbook
        dest = tmp_path / "manager.xlsx"
        args = ["results", "export", results_file, "--column", "agent.age", "--column", "answer.q0", "-o", str(dest)]
        runner = CliRunner()
        result = runner.invoke(cli_module.app, args + ["--header", "answer.q0", "=Quoted heading", "--sheet-name", "Manager copy"])
        assert result.exit_code == 0, result.output
        book = load_workbook(dest, read_only=True)
        try:
            assert book.sheetnames == ["Manager copy"]
            header, row = list(book.active.rows)
            assert [cell.value for cell in header] == ["agent.age", "=Quoted heading"]
            assert header[1].data_type == "s"
            assert [cell.value for cell in row] == [30, "hello"]
        finally:
            book.close()
        previous = dest.read_bytes()
        for flags in (
            ["--header", "answer.typo", "Response"],
            ["--header", "agent.age", "Age", "--header", "agent.age", "Years"],
            ["--header", "answer.q0", ""],
            ["--sheet-name", "Report?"],
            ["--sheet-name", "x" * 32],
            ["--format", "csv", "--sheet-name", "Manager copy"],
        ):
            result = runner.invoke(cli_module.app, args + flags)
            assert result.exit_code == 2, result.output
            assert json.loads(result.stdout)["error"]["code"] == "USAGE_ERROR"
            assert dest.read_bytes() == previous

    def test_results_sample_is_reproducible(self, results_file):
        first = CliRunner().invoke(
            cli_module.app,
            ["results", "sample", results_file, "--column", "answer.q0", "--rows", "1", "--seed", "7"],
        )
        second = CliRunner().invoke(
            cli_module.app,
            ["results", "sample", results_file, "--column", "answer.q0", "--rows", "1", "--seed", "7"],
        )

        assert first.exit_code == 0, first.output
        assert second.exit_code == 0, second.output
        assert json.loads(first.output)["data"] == json.loads(second.output)["data"]

    def test_results_review_is_bounded_and_agent_oriented(self, results_file):
        result = CliRunner().invoke(
            cli_module.app,
            [
                "results", "review", results_file, "--rows", "1",
                "--columns", "2", "--values", "1", "--text-chars", "40",
            ],
        )

        assert result.exit_code == 0, result.output
        review = json.loads(result.output)["data"]
        assert review["result_count"] == 1
        assert len(review["selected_columns"]) <= 2
        assert len(review["representative_rows"]) == 1
        assert all(len(item["top_values"]) <= 1 for item in review["answer_distributions"])
        assert review["bounds"] == {
            "max_rows": 1, "max_columns": 2, "max_values": 1, "text_chars": 40,
        }
        assert "raw_model_response.q0_raw_model_response" not in review["selected_columns"]

    def test_results_review_accepts_repeated_explicit_columns(self, results_file):
        result = CliRunner().invoke(
            cli_module.app,
            [
                "results", "review", results_file,
                "--column", "answer.q0", "--column", "agent.age",
            ],
        )

        assert result.exit_code == 0, result.output
        review = json.loads(result.output)["data"]
        assert review["selected_columns"] == ["answer.q0", "agent.age"]

    @pytest.mark.parametrize("selector", ["q0", "answer.*"])
    def test_results_review_resolves_selectors(self, results_file, selector):
        response = CliRunner().invoke(cli_module.app, [
            "results", "review", results_file, "--column", selector, "--column", "age", "--columns", "1",
        ])
        assert response.exit_code == 0, response.output
        data = json.loads(response.stdout)["data"]
        assert data["selected_columns"] == ["answer.q0"]
        assert data["columns_truncated"] == 1
        assert data["missingness"] == []
        assert data["representative_rows"] == [{"answer.q0": "hello"}]
        assert data["answer_distributions"][0]["column"] == "answer.q0"

    def test_results_review_returns_report_ready_summaries(self, tmp_path):
        from edsl import Agent, AgentList, QuestionLinearScale, Survey

        results = Survey([QuestionLinearScale(
            question_name="score", question_text="Score?",
            question_options=[1, 2, 3, 4, 5],
        )]).by(AgentList([
            Agent(traits={"segment": "a"}), Agent(traits={"segment": "b"}),
        ])).run(cache=False, disable_remote_inference=True)
        # Deterministically replace generated answers for summary coverage.
        results[0].answer["score"] = 2
        results[1].answer["score"] = 4
        path = tmp_path / "review.ep"
        results.git.save(str(path))

        result = CliRunner().invoke(cli_module.app, [
            "results", "review", str(path), "--group-by", "agent.segment",
        ])

        assert result.exit_code == 0, result.output
        review = json.loads(result.output)["data"]
        assert review["numeric_summaries"][0]["mean"] == 3.0
        assert review["segment_summaries"][0]["group_by"] == "agent.segment"
        assert [g["means"]["answer.score"] for g in review["segment_summaries"][0]["groups"]] == [2.0, 4.0]

    def test_results_values_and_first(self, results_file):
        values = CliRunner().invoke(
            cli_module.app,
            ["results", "values", results_file, "--column", "answer.q0"],
        )
        first = CliRunner().invoke(
            cli_module.app,
            ["results", "first", results_file, "--column", "answer.q0"],
        )

        assert values.exit_code == 0, values.output
        assert first.exit_code == 0, first.output
        assert json.loads(values.output)["data"]["values"] == ["hello"]
        assert json.loads(first.output)["data"]["value"] == "hello"
        assert json.loads(first.output)["data"]["found"] is True

    @pytest.mark.parametrize("selector", ["q0", "answer.*", "answer.q0"])
    def test_single_column_uses_resolved_name(self, results_file, selector):
        runner = CliRunner()
        for command in ("values", "first"):
            result = runner.invoke(cli_module.app, ["results", command, results_file, "--column", selector])
            assert result.exit_code == 0, result.output
            data = json.loads(result.stdout)["data"]
            assert data["column"] == selector
            assert data["resolved_column"] == "answer.q0"
            if command == "values":
                assert data["values"] == ["hello"]
            else:
                assert data["value"] == data["row"]["answer.q0"] == "hello"

    @pytest.mark.parametrize("command", ["first", "values"])
    @pytest.mark.parametrize("selector", ["*", "q"])
    def test_single_column_rejects_multiple_fields(self, results_file, command, selector):
        from pathlib import Path
        path = Path(results_file)
        saved = json.loads(path.read_text())
        saved["data"][0]["answer"]["q1"] = "second"
        path.write_text(json.dumps(saved))
        result = CliRunner().invoke(cli_module.app, ["results", command, results_file, "--column", selector])
        assert result.exit_code == 2
        err = json.loads(result.stdout)["error"]
        assert err["code"] == "USAGE_ERROR"
        assert "ep results select" in err["suggestion"]

    @pytest.mark.parametrize("command", ["first", "values"])
    def test_single_column_rejects_repeated_flags(self, results_file, command):
        result = CliRunner().invoke(cli_module.app, [
            "results", command, results_file, "--column", "agent.age", "--column", "answer.q0",
        ])
        assert result.exit_code == 2
        err = json.loads(result.stdout)["error"]
        assert err["code"] == "USAGE_ERROR"
        assert "ep results select --file" in err["suggestion"]

    @pytest.mark.parametrize("value", [None, 0, ["a", "b"]])
    def test_first_distinguishes_empty_filter_from_matched_value(self, results_file, value):
        path = Path(results_file)
        contents = json.loads(path.read_text())
        contents["data"][0]["answer"]["q0"] = value
        path.write_text(json.dumps(contents))
        runner = CliRunner()
        args = ["results", "first", results_file, "--column", "q0"]
        found = runner.invoke(cli_module.app, args)
        assert found.exit_code == 0, found.output
        data = json.loads(found.stdout)["data"]
        assert data["found"] and data["value"] == value and data["row"] == {"answer.q0": value}
        empty = runner.invoke(cli_module.app, [*args, "--filter", "agent.age == 99"])
        assert empty.exit_code == 0, empty.output
        data = json.loads(empty.stdout)["data"]
        assert data["found"] is False and data["row"] is None and data["value"] is None

    def test_empty_selection_preserves_columns(self, results_file, tmp_path):
        runner = CliRunner()
        flags = ["--column", "q0", "--filter", "agent.age == 99"]
        values = runner.invoke(cli_module.app, ["results", "values", results_file, *flags])
        assert values.exit_code == 0, values.output
        data = json.loads(values.stdout)["data"]
        assert data["count"] == 0 and data["values"] == []
        select = ["results", "select", "--file", results_file]
        table = runner.invoke(cli_module.app, [*select, *flags, "--csv"])
        assert table.exit_code == 0, table.output
        assert table.stdout.splitlines() == ["answer.q0"]
        path = tmp_path / "empty.csv"
        exported = runner.invoke(cli_module.app, ["results", "export", results_file, *flags, "-o", str(path)])
        assert exported.exit_code == 0, exported.output
        assert path.read_text().splitlines() == ["answer.q0"]
        invalid = runner.invoke(cli_module.app, [*select, *flags, "--column", "answer.typo"])
        assert invalid.exit_code != 0 and json.loads(invalid.stdout)["status"] == "error"

    def test_file_not_found(self):
        out = run_cli("results", "columns", "--file", "/nonexistent/file.json", expect_exit=3)
        assert out["status"] == "error"
        assert out["error"]["code"] == "FILE_NOT_FOUND"


# ---------------------------------------------------------------------------
# ep run (unit tests — no network)
# ---------------------------------------------------------------------------

class TestRunValidation:
    """Test run command input validation (no actual execution)."""

    def test_no_input_errors(self):
        out = run_cli("run", expect_exit=2)
        assert out["status"] == "error"
        assert out["error"]["code"] == "USAGE_ERROR"

    def test_conflicting_model_flags(self):
        # Both --model and --model_list
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({"models": []}, f)
            f.flush()
            out = run_cli("run", "--question", "hi",
                          "--model", "gpt-4o", "--model_list", f.name,
                          expect_exit=2)
            assert out["error"]["code"] == "USAGE_ERROR"

    def test_multiple_input_sources_error(self):
        out = run_cli("run", "--question", "hi", "--json_data", '{"type":"free_text","question_text":"hi"}',
                      expect_exit=2)
        assert out["error"]["code"] == "USAGE_ERROR"

    def test_run_accepts_json_alias(self):
        out = run_cli("run", "--question", "hi", "--json", '{"type":"free_text","question_text":"hi"}',
                      expect_exit=2)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert "json" in out["error"]["message"]

    def test_invalid_question_type_error(self):
        out = run_cli("run", "--question", "hi", "--type", "nonexistent_type",
                      expect_exit=2)
        assert out["error"]["code"] == "UNKNOWN_QUESTION_TYPE"

    def test_run_completed_results_require_output(self):
        result = CliRunner().invoke(
            cli_module.app,
            ["run", "--question", "What is your name?"],
        )

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert "written to a file" in out["error"]["message"]

    def test_run_jobs_package_saves_results_package(self, tmp_path):
        from edsl import Agent, AgentList, Jobs, Model, ModelList, Scenario, ScenarioList
        from edsl.questions import QuestionFreeText
        from edsl.results import Results
        from edsl.surveys import Survey

        job = Jobs(
            survey=Survey(
                [
                    QuestionFreeText(
                        question_name="name",
                        question_text="What is your name in {{ period }}?",
                    )
                ]
            ),
            agents=AgentList([Agent(traits={"status": "Joyful"})]),
            models=ModelList([Model("test", canned_response="SPAM!")]),
            scenarios=ScenarioList([Scenario({"period": "morning"})]),
        )
        jobs_path = tmp_path / "jobs.ep"
        results_path = tmp_path / "results.ep"
        job.git.save(jobs_path)

        result = CliRunner().invoke(
            cli_module.app,
            ["run", str(jobs_path), "--local", "-o", str(results_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["meta"]["input_mode"] == "path"
        assert out["data"]["meta"]["saved"]["format"] == "ep"
        assert out["data"]["meta"]["saved"]["object_type"] == "Results"
        assert results_path.exists()
        loaded = Results.git.load(results_path)
        assert len(loaded) == 1

    @pytest.mark.parametrize("survey_format", ["ep", "json.gz"])
    def test_run_accepts_durable_survey_formats(self, tmp_path, survey_format):
        import gzip

        from edsl.questions import QuestionFreeText
        from edsl.results import Results
        from edsl.surveys import Survey

        survey = Survey(
            [QuestionFreeText(question_name="name", question_text="Say your name.")]
        )
        survey_path = tmp_path / f"survey.{survey_format}"
        if survey_format == "ep":
            survey.git.save(survey_path)
        else:
            with gzip.open(survey_path, "wt", encoding="utf-8") as f:
                json.dump(survey.to_dict(), f)

        results_path = tmp_path / "results.ep"
        result = CliRunner().invoke(
            cli_module.app,
            [
                "run",
                "--survey",
                str(survey_path),
                "--model",
                "test",
                "--local",
                "--output",
                str(results_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["status"] == "ok"
        assert Results.git.load(results_path).select("answer.name").to_list() == [
            "Hello, world X"
        ]

    def test_run_accepts_agent_list_package_override(self, tmp_path):
        from edsl import Agent, AgentList
        from edsl.questions import QuestionFreeText
        from edsl.results import Results
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.ep"
        agents_path = tmp_path / "agents.ep"
        results_path = tmp_path / "results.ep"
        Survey(
            [QuestionFreeText(question_name="name", question_text="Say your name.")]
        ).git.save(survey_path)
        AgentList([Agent(traits={"cohort": "package"})]).git.save(agents_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "run",
                "--survey",
                str(survey_path),
                "--agent_list",
                str(agents_path),
                "--model",
                "test",
                "--local",
                "--output",
                str(results_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert Results.git.load(results_path).select("agent.cohort").to_list() == [
            "package"
        ]

    def test_canned_jobs_run_results_are_queryable_and_exportable(self, tmp_path):
        from edsl import Agent, AgentList, Jobs, Model, ModelList, Scenario, ScenarioList
        from edsl.questions import QuestionFreeText
        from edsl.surveys import Survey

        jobs_path = tmp_path / "jobs.ep"
        results_path = tmp_path / "results.ep"
        export_path = tmp_path / "answers.csv"
        Jobs(
            survey=Survey(
                [
                    QuestionFreeText(
                        question_name="opinion",
                        question_text="What do you think about {{ topic }}?",
                    )
                ]
            ),
            agents=AgentList(
                [
                    Agent(traits={"role": "teacher"}),
                    Agent(traits={"role": "doctor"}),
                ]
            ),
            scenarios=ScenarioList(
                [
                    Scenario({"topic": "AI"}),
                    Scenario({"topic": "Climate"}),
                ]
            ),
            models=ModelList([Model("test", canned_response="ok")]),
        ).git.save(jobs_path)

        run = CliRunner().invoke(
            cli_module.app,
            ["run", str(jobs_path), "--local", "--output", str(results_path)],
        )
        select = CliRunner().invoke(
            cli_module.app,
            [
                "results",
                "select",
                "--file",
                str(results_path),
                "--column",
                "answer.opinion",
                "--column",
                "agent.role",
                "--column",
                "scenario.topic",
            ],
        )
        export = CliRunner().invoke(
            cli_module.app,
            [
                "results",
                "export",
                str(results_path),
                "--column",
                "answer.opinion",
                "--column",
                "scenario.topic",
                "--output",
                str(export_path),
            ],
        )

        assert run.exit_code == 0, run.output
        assert select.exit_code == 0, select.output
        assert export.exit_code == 0, export.output
        rows = json.loads(select.output)["data"]["data"]
        assert len(rows) == 4
        assert {row["answer.opinion"] for row in rows} == {"ok"}
        assert {row["agent.role"] for row in rows} == {"teacher", "doctor"}
        assert {row["scenario.topic"] for row in rows} == {"AI", "Climate"}
        csv_text = export_path.read_text(encoding="utf-8")
        assert csv_text.startswith("answer.opinion,scenario.topic")
        assert "ok" in csv_text

    def test_canned_jobs_run_respects_iterations(self, tmp_path):
        from edsl import Agent, AgentList, Jobs, Model, ModelList
        from edsl.questions import QuestionFreeText
        from edsl.results import Results
        from edsl.surveys import Survey

        jobs_path = tmp_path / "jobs.ep"
        results_path = tmp_path / "results.ep"
        Jobs(
            survey=Survey(
                [QuestionFreeText(question_name="name", question_text="What is your name?")]
            ),
            agents=AgentList([Agent(traits={"role": "teacher"})]),
            models=ModelList([Model("test", canned_response="Ada")]),
        ).git.save(jobs_path)

        result = CliRunner().invoke(
            cli_module.app,
            ["run", str(jobs_path), "--local", "--n", "3", "--output", str(results_path)],
        )

        assert result.exit_code == 0, result.output
        loaded = Results.git.load(results_path)
        assert len(loaded) == 3
        rows = loaded.select("iteration", "answer.name").to_dicts(remove_prefix=False)
        assert [row["iteration.iteration"] for row in rows] == [0, 1, 2]
        assert {row["answer.name"] for row in rows} == {"Ada"}

    def test_run_background_returns_remote_job_metadata(self, monkeypatch):
        from types import SimpleNamespace
        from edsl.jobs import Jobs
        from edsl.results import Results

        captured = {}

        def fake_run(self, **kwargs):
            captured.update(kwargs)
            job_info = SimpleNamespace(
                creation_data={"uuid": "job-uuid", "status": "queued"},
                job_uuid="job-uuid",
                new_format=True,
                logger=SimpleNamespace(
                    jobs_info=SimpleNamespace(
                        progress_bar_url="https://example.com/progress/job-uuid",
                        remote_inference_url="https://example.com/remote-inference",
                        remote_cache_url="https://example.com/remote-cache",
                        results_uuid=None,
                        results_url=None,
                        error_report_url=None,
                    )
                ),
            )
            return Results.from_job_info(job_info)

        monkeypatch.setattr(Jobs, "run", fake_run)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "run",
                "--question",
                "What is your name?",
                "--background",
                "--remote_inference_description",
                "Demo job",
                "--remote_inference_results_visibility",
                "public",
                "--results_description",
                "Demo results",
            ],
        )

        assert result.exit_code == 0, result.output
        assert captured["background"] is True
        assert captured["remote_inference_description"] == "Demo job"
        assert captured["remote_inference_results_visibility"] == "public"
        assert captured["results_description"] == "Demo results"
        out = json.loads(result.output)
        assert out["data"]["results"] == []
        remote_job = out["data"]["meta"]["remote_job"]
        assert remote_job["job_uuid"] == "job-uuid"
        assert remote_job["progress_bar_url"] == "https://example.com/progress/job-uuid"
        assert remote_job["commands"]["status"] == "ep jobs status job-uuid"
        assert remote_job["commands"]["results"] == "ep jobs results job-uuid --output results.ep"

    def test_run_stdout_remains_json_when_runner_prints(self, monkeypatch):
        from types import SimpleNamespace
        from edsl.jobs import Jobs
        from edsl.results import Results

        def fake_run(self, **kwargs):
            print("Results UUID: results-uuid")
            print("Results URL: https://www.expectedparrot.com/content/results-uuid")
            job_info = SimpleNamespace(
                creation_data={"uuid": "job-uuid", "status": "queued"},
                job_uuid="job-uuid",
                new_format=True,
                logger=SimpleNamespace(
                    jobs_info=SimpleNamespace(
                        progress_bar_url="https://example.com/progress/job-uuid",
                        remote_inference_url=None,
                        remote_cache_url=None,
                        results_uuid=None,
                        results_url=None,
                        error_report_url=None,
                    )
                ),
            )
            return Results.from_job_info(job_info)

        monkeypatch.setattr(Jobs, "run", fake_run)

        result = CliRunner().invoke(
            cli_module.app,
            ["run", "--question", "What is your name?", "--background"],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["warnings"][0]["code"] == "SUPPRESSED_STDOUT"
        assert "Results UUID: results-uuid" in out["warnings"][0]["output"]

    def test_run_background_rejects_output(self):
        result = CliRunner().invoke(
            cli_module.app,
            [
                "run",
                "--question",
                "What is your name?",
                "--background",
                "--output",
                "results.ep",
            ],
        )

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"

    @pytest.mark.parametrize("row_count", [0, 10])
    def test_run_background_wait_fetches_and_saves_results(self, tmp_path, monkeypatch, row_count):
        from types import SimpleNamespace
        from edsl.jobs import Jobs
        from edsl.results import Results
        import edsl.coop
        import edsl.cli_commands.jobs as jobs_command

        output_path = tmp_path / "wait-results.ep"
        captured = {}

        def completed_results():
            from edsl import Agent
            from edsl.language_models import Model
            from edsl.questions import QuestionFreeText
            from edsl.results.result import Result
            from edsl.scenarios import Scenario
            from edsl.surveys import Survey

            survey = Survey(
                [QuestionFreeText(question_name="name", question_text="What is your name?")]
            )
            result = Result(
                agent=Agent(traits={}),
                scenario=Scenario(),
                model=Model("test", service_name="test"),
                iteration=0,
                answer={"name": "Ada"},
            )
            return Results(survey=survey, data=[result] * row_count)

        def fake_run(self, **kwargs):
            captured.update(kwargs)
            job_info = SimpleNamespace(
                creation_data={"uuid": "job-uuid", "status": "queued"},
                job_uuid="job-uuid",
                new_format=True,
                logger=SimpleNamespace(
                    jobs_info=SimpleNamespace(
                        progress_bar_url="https://example.com/progress/job-uuid",
                        remote_inference_url="https://example.com/remote-inference",
                        remote_cache_url="https://example.com/remote-cache",
                        results_uuid=None,
                        results_url=None,
                        error_report_url=None,
                    )
                ),
            )
            return Results.from_job_info(job_info)

        class FakeCoop:
            def __init__(self):
                self.calls = 0

            def new_remote_inference_get(self, job_uuid=None):
                assert job_uuid == "job-uuid"
                self.calls += 1
                if self.calls == 1:
                    return {"job_uuid": job_uuid, "status": "running"}
                return {
                    "job_uuid": job_uuid,
                    "status": "completed",
                    "results_uuid": "results-uuid",
                }

            def pull(self, identifier, expected_object_type=None):
                assert identifier == "results-uuid"
                assert expected_object_type == "results"
                return completed_results()

        monkeypatch.setattr(Jobs, "run", fake_run)
        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        monkeypatch.setattr(jobs_command.time, "sleep", lambda _: None)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "run",
                "--question",
                "What is your name?",
                "--background",
                "--wait",
                "--poll_interval",
                "0.1",
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert captured["background"] is True
        out = json.loads(result.output)
        wait_data = out["data"]["meta"]["remote_job"]["wait"]
        assert wait_data["completed"] is True
        assert wait_data["polls"] == 2
        assert wait_data["results_uuid"] == "results-uuid"
        assert wait_data["saved"]["format"] == "ep"
        assert out["data"]["meta"]["saved"]["path"] == str(output_path)
        assert output_path.exists()
        reopened = Results.git.load(output_path)
        assert len(reopened) == row_count
        assert out["data"]["meta"]["result_count"] == wait_data["result_count"] == len(reopened)

    def test_run_background_wait_timeout(self, monkeypatch):
        from types import SimpleNamespace
        from edsl.jobs import Jobs
        from edsl.results import Results
        import edsl.coop
        import edsl.cli_commands.jobs as jobs_command

        def fake_run(self, **kwargs):
            job_info = SimpleNamespace(
                creation_data={"uuid": "job-uuid", "status": "queued"},
                job_uuid="job-uuid",
                new_format=True,
                logger=SimpleNamespace(jobs_info=SimpleNamespace()),
            )
            return Results.from_job_info(job_info)

        class FakeCoop:
            def new_remote_inference_get(self, job_uuid=None):
                return {"job_uuid": job_uuid, "status": "running"}

        clock = {"value": 0.0}

        def fake_monotonic():
            clock["value"] += 0.2
            return clock["value"]

        monkeypatch.setattr(Jobs, "run", fake_run)
        monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
        monkeypatch.setattr(jobs_command.time, "monotonic", fake_monotonic)
        monkeypatch.setattr(jobs_command.time, "sleep", lambda _: None)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "run",
                "--question",
                "What is your name?",
                "--background",
                "--wait",
                "--poll_interval",
                "0.1",
                "--timeout",
                "0.1",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        wait_data = out["data"]["meta"]["remote_job"]["wait"]
        assert wait_data["completed"] is False
        assert wait_data["timed_out"] is True
        assert wait_data["last_status"] == "running"

    def test_run_wait_requires_background(self):
        result = CliRunner().invoke(
            cli_module.app,
            ["run", "--question", "What is your name?", "--wait"],
        )

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["error"]["code"] == "USAGE_ERROR"
        assert "Omit --wait" in out["error"]["suggestion"]
        assert "--output" in out["error"]["suggestion"]

    def test_run_passes_iterations_and_local_flags(self, tmp_path, monkeypatch):
        from edsl import Agent
        from edsl.jobs import Jobs
        from edsl.language_models import Model
        from edsl.questions import QuestionFreeText
        from edsl.results import Results
        from edsl.results.result import Result
        from edsl.scenarios import Scenario
        from edsl.surveys import Survey

        captured = {}
        survey = Survey(
            [QuestionFreeText(question_name="name", question_text="What is your name?")]
        )
        fake_results = Results(
            survey=survey,
            data=[
                Result(
                    agent=Agent(traits={}),
                    scenario=Scenario(),
                    model=Model("test", service_name="test"),
                    iteration=0,
                    answer={"name": "Ada"},
                )
            ],
        )

        def fake_run(self, **kwargs):
            captured.update(kwargs)
            return fake_results

        monkeypatch.setattr(Jobs, "run", fake_run)
        output_path = tmp_path / "results.json"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "run",
                "--question",
                "What is your name?",
                "--n",
                "3",
                "--local",
                "--fresh",
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert captured["n"] == 3
        assert captured["disable_remote_inference"] is True
        assert captured["fresh"] is True
        out = json.loads(result.output)
        assert out["data"]["results"] == []
        assert out["data"]["meta"]["n"] == 3
        assert out["data"]["meta"]["local"] is True
        assert out["data"]["meta"]["saved"]["path"] == str(output_path)
        assert output_path.exists()


# ---------------------------------------------------------------------------
# ep surveys
# ---------------------------------------------------------------------------

class TestSurveys:
    def test_surveys_help_includes_review(self):
        result = CliRunner().invoke(cli_module.app, ["surveys", "--help"])

        assert result.exit_code == 0, result.output
        assert "review" in result.output
        assert "set-option-randomization" in result.output

    def test_extend_option_randomization_keeps_existing_targets_and_pins(
        self, tmp_path
    ):
        from edsl import QuestionMultipleChoice, Survey

        path = tmp_path / "original.ep"
        revised = tmp_path / "updated.ep"
        questions = [
            QuestionMultipleChoice(
                question_name=name,
                question_text="Pick one.",
                question_options=["A", "B", "Other"],
            )
            for name in ["original", "new"]
        ]
        Survey(
            questions,
            questions_to_randomize=["original"],
            options_to_pin={"original": ["B"]},
        ).git.save(path)
        original = path.read_bytes()
        base = ["surveys", "set-option-randomization"]
        flags = ["--add", "--question", "new", "--pin-options", '{"new":["Other"]}']
        runner = CliRunner()
        result = runner.invoke(
            cli_module.app, base + [str(path), *flags, "-o", str(revised)]
        )
        assert result.exit_code == 0, result.output
        again = runner.invoke(cli_module.app, base + [str(revised), *flags])
        data = json.loads(again.output)["data"]
        assert data["questions_to_randomize"] == ["original", "new"]
        assert data["options_to_pin"] == {"original": ["B"], "new": ["Other"]}
        more = runner.invoke(
            cli_module.app,
            base
            + [
                str(revised),
                "--add",
                "--question",
                "original",
                "--pin-options",
                '{"original":["B","Other"]}',
            ],
        )
        assert json.loads(more.output)["data"]["options_to_pin"]["original"] == [
            "B",
            "Other",
        ]
        assert (
            runner.invoke(
                cli_module.app, base + [str(revised), "--add", "--clear"]
            ).exit_code
            == 2
        )
        replace = runner.invoke(
            cli_module.app, base + [str(revised), "--question", "new"]
        )
        response = json.loads(replace.output)
        assert replace.exit_code == 0 and response["data"][
            "questions_to_randomize"
        ] == ["new"]
        assert (
            "original" in response["warnings"][0] and "--add" in response["warnings"][0]
        )
        assert path.read_bytes() == original

    def test_surveys_set_option_randomization_for_dynamic_options(self, tmp_path):
        from edsl.questions import QuestionMultipleChoice
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.ep"
        question = QuestionMultipleChoice(
            question_name="pick",
            question_text="Pick one.",
            question_options="{{ scenario.options }}",
        )
        Survey([question]).git.save(survey_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "set-option-randomization",
                str(survey_path),
                "--question",
                "pick",
                "--pin-options",
                '{"pick":["Other"]}',
            ],
        )

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["questions_to_randomize"] == ["pick"]
        assert data["options_to_pin"] == {"pick": ["Other"]}
        restored = Survey.git.load(survey_path)
        assert restored.questions_to_randomize == ["pick"]
        assert restored.options_to_pin == {"pick": ["Other"]}
        validation = CliRunner().invoke(
            cli_module.app, ["validate", "--file", str(survey_path)]
        )
        assert validation.exit_code == 0, validation.output

        clear_result = CliRunner().invoke(
            cli_module.app,
            ["surveys", "set-option-randomization", str(survey_path), "--clear"],
        )
        assert clear_result.exit_code == 0, clear_result.output
        cleared = Survey.git.load(survey_path)
        assert cleared.questions_to_randomize == []
        assert cleared.options_to_pin == {}

    def test_surveys_set_option_randomization_rejects_unknown_pinned_target(
        self, tmp_path
    ):
        from edsl.questions import QuestionMultipleChoice
        from edsl.surveys import Survey

        survey_path = tmp_path / "survey.ep"
        Survey(
            [
                QuestionMultipleChoice(
                    question_name="pick",
                    question_text="Pick one.",
                    question_options="{{ scenario.options }}",
                )
            ]
        ).git.save(survey_path)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "set-option-randomization",
                str(survey_path),
                "--question",
                "pick",
                "--pin-options",
                '{"other":["Other"]}',
            ],
        )

        assert result.exit_code == cli_module.EXIT_VALIDATION, result.output
        assert json.loads(result.output)["error"]["code"] == "INVALID_PINNED_OPTIONS"

    def test_concurrent_in_place_appends_preserve_successful_edits(self, tmp_path):
        from concurrent.futures import ThreadPoolExecutor
        from edsl import Survey

        path = tmp_path / "shared.ep"
        def question(action, name):
            args = ["surveys", action]
            if action == "add-question":
                args.append(str(path))
            reply = run_cli(*args, "--output", str(path), "--question-type", "free_text",
                            "--question-name", name, "--question-text", f"{name}?")
            assert reply["status"] == "ok"

        question("create", "opening")
        additions = ["cost", "comfort", "timing"]
        with ThreadPoolExecutor(max_workers=len(additions)) as pool:
            list(pool.map(lambda name: question("add-question", name), additions))

        names = Survey.git.load(path).question_names
        assert names[0] == "opening"
        assert sorted(names[1:]) == sorted(additions)

    def test_adaptive_choices_help_example_round_trips(self, tmp_path, monkeypatch):
        import shlex
        from edsl import Survey

        monkeypatch.chdir(tmp_path)
        runner = CliRunner()
        help_text = runner.invoke(cli_module.app, ["surveys", "add-question", "--help"]).output
        commands = [line.strip() for line in help_text.splitlines()
                    if line.strip().startswith("ep surveys") and "priorities.ep" in line]
        assert len(commands) == 2
        for command in commands:
            result = runner.invoke(cli_module.app, shlex.split(command)[1:])
            assert result.exit_code == 0, result.output
            assert json.loads(result.output)["status"] == "ok"
        survey = Survey.git.load("priorities.ep", sync_coop=False)
        assert survey.get("priorities").min_selections == survey.get("priorities").max_selections == 2
        for selected in (["Lighting", "Signage"], ["Signage", "Cleanliness"]):
            actual = survey.get("favorite").render({"priorities": {"answer": selected}})
            assert actual.question_options == selected

    def test_surveys_create_and_add_question_from_fields(self, tmp_path):
        from edsl.surveys import Survey

        output_path = tmp_path / "survey.ep"

        create_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                "--question-type",
                "free_text",
                "--question-name",
                "q0",
                "--question-text",
                "What should we ask next?",
                "--output",
                str(output_path),
            ],
        )
        add_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "multiple_choice",
                "--question-name",
                "q1",
                "--question-text",
                "Pick one.",
                "--option",
                "A",
                "--option",
                "B",
            ],
        )

        assert create_result.exit_code == 0, create_result.output
        assert add_result.exit_code == 0, add_result.output

        out = json.loads(add_result.output)
        assert out["data"]["object_type"] == "Survey"
        assert out["data"]["question_count"] == 2
        assert out["data"]["saved"]["format"] == "ep"
        loaded = Survey.git.load(output_path)
        assert loaded.question_names == ["q0", "q1"]

    def test_surveys_create_rich_question_with_params(self, tmp_path):
        from edsl.surveys import Survey

        output_path = tmp_path / "survey.ep"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                "--question-type",
                "numerical",
                "--question-name",
                "age",
                "--question-text",
                "Age?",
                "--min-value",
                "18",
                "--max-value",
                "99",
                "--no-include-comment",
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        loaded = Survey.git.load(output_path)
        question = loaded.get("age")
        assert question.min_value == 18
        assert question.max_value == 99
        assert question.include_comment is False

    def test_surveys_create_matrix_and_extract_with_direct_flags(self, tmp_path):
        from edsl.surveys import Survey

        matrix_path = tmp_path / "matrix.ep"
        extract_path = tmp_path / "extract.ep"

        matrix_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                "--question-type",
                "matrix",
                "--question-name",
                "prefs",
                "--question-text",
                "Rate these.",
                "--question-item",
                "price",
                "--question-item",
                "quality",
                "--option-json",
                "1",
                "--option-json",
                "5",
                "--option-label",
                "1=Low",
                "--option-label",
                "5=High",
                "--output",
                str(matrix_path),
            ],
        )
        extract_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                "--question-type",
                "extract",
                "--question-name",
                "details",
                "--question-text",
                "Extract details.",
                "--answer-template",
                '{"name":"example","age":0}',
                "--output",
                str(extract_path),
            ],
        )

        assert matrix_result.exit_code == 0, matrix_result.output
        assert extract_result.exit_code == 0, extract_result.output

        matrix = Survey.git.load(matrix_path).get("prefs")
        assert matrix.question_items == ["price", "quality"]
        assert matrix.question_options == [1, 5]
        assert matrix.option_labels == {"1": "Low", "5": "High"}

        extract = Survey.git.load(extract_path).get("details")
        assert extract.answer_template == {"name": "example", "age": 0}

    @pytest.mark.parametrize(
        "case",
        [
            {
                "name": "multiple_choice_common_flags",
                "args": [
                    "--question-type",
                    "multiple_choice",
                    "--question-name",
                    "choice",
                    "--question-text",
                    "Pick one.",
                    "--option",
                    "A",
                    "--option",
                    "B",
                    "--use-code",
                    "--permissive",
                    "--no-include-comment",
                    "--answering-instructions",
                    "Use the closest option.",
                    "--question-presentation",
                    "Question: {{ question_text }}",
                ],
                "checks": {
                    "question_type": "multiple_choice",
                    "question_options": ["A", "B"],
                    "use_code": True,
                    "include_comment": False,
                    "answering_instructions": "Use the closest option.",
                    "question_presentation": "Question: {{ question_text }}",
                },
            },
            {
                "name": "checkbox_selection_bounds",
                "args": [
                    "--question-type",
                    "checkbox",
                    "--question-name",
                    "symptoms",
                    "--question-text",
                    "Select symptoms.",
                    "--option",
                    "Fever",
                    "--option",
                    "Cough",
                    "--option",
                    "Fatigue",
                    "--min-selections",
                    "1",
                    "--max-selections",
                    "2",
                    "--use-code",
                ],
                "checks": {
                    "question_type": "checkbox",
                    "question_options": ["Fever", "Cough", "Fatigue"],
                    "min_selections": 1,
                    "max_selections": 2,
                    "use_code": True,
                },
            },
            {
                "name": "top_k_selection_bounds",
                "args": [
                    "--question-type",
                    "top_k",
                    "--question-name",
                    "top",
                    "--question-text",
                    "Pick top two.",
                    "--option",
                    "A",
                    "--option",
                    "B",
                    "--option",
                    "C",
                    "--min-selections",
                    "2",
                    "--max-selections",
                    "2",
                ],
                "checks": {
                    "question_type": "top_k",
                    "min_selections": 2,
                    "max_selections": 2,
                },
            },
            {
                "name": "rank_num_selections",
                "args": [
                    "--question-type",
                    "rank",
                    "--question-name",
                    "ranked",
                    "--question-text",
                    "Rank these.",
                    "--option",
                    "A",
                    "--option",
                    "B",
                    "--option",
                    "C",
                    "--num-selections",
                    "2",
                    "--no-use-code",
                ],
                "checks": {
                    "question_type": "rank",
                    "num_selections": 2,
                },
            },
            {
                "name": "linear_scale_typed_options_and_labels",
                "args": [
                    "--question-type",
                    "linear_scale",
                    "--question-name",
                    "scale",
                    "--question-text",
                    "Rate this.",
                    "--option-json",
                    "1",
                    "--option-json",
                    "2",
                    "--option-json",
                    "3",
                    "--option-label",
                    "1=Low",
                    "--option-label",
                    "3=High",
                ],
                "checks": {
                    "question_type": "linear_scale",
                    "question_options": [1, 2, 3],
                    "option_labels": {1: "Low", 3: "High"},
                },
            },
            {
                "name": "budget_sum",
                "args": [
                    "--question-type",
                    "budget",
                    "--question-name",
                    "budget",
                    "--question-text",
                    "Allocate funds.",
                    "--option",
                    "Ads",
                    "--option",
                    "Research",
                    "--budget-sum",
                    "100",
                    "--strict",
                ],
                "checks": {
                    "question_type": "budget",
                    "question_options": ["Ads", "Research"],
                    "budget_sum": 100,
                    "permissive": False,
                },
            },
            {
                "name": "list_bounds",
                "args": [
                    "--question-type",
                    "list",
                    "--question-name",
                    "ideas",
                    "--question-text",
                    "List ideas.",
                    "--min-list-items",
                    "2",
                    "--max-list-items",
                    "4",
                    "--permissive",
                ],
                "checks": {
                    "question_type": "list",
                    "min_list_items": 2,
                    "max_list_items": 4,
                },
            },
            {
                "name": "dict_schema",
                "args": [
                    "--question-type",
                    "dict",
                    "--question-name",
                    "profile",
                    "--question-text",
                    "Extract profile.",
                    "--answer-key",
                    "name",
                    "--answer-key",
                    "age",
                    "--value-type",
                    "str",
                    "--value-type",
                    "int",
                    "--value-description",
                    "Full name",
                    "--value-description",
                    "Age in years",
                ],
                "checks": {
                    "question_type": "dict",
                    "answer_keys": ["name", "age"],
                    "value_types": ["str", "int"],
                    "value_descriptions": ["Full name", "Age in years"],
                },
            },
            {
                "name": "dropdown_search_controls",
                "args": [
                    "--question-type",
                    "dropdown",
                    "--question-name",
                    "city",
                    "--question-text",
                    "Pick a city.",
                    "--option",
                    "Boston",
                    "--option",
                    "Chicago",
                    "--option",
                    "Denver",
                    "--top-k",
                    "2",
                ],
                "checks": {
                    "question_type": "dropdown",
                    "question_options": ["Boston", "Chicago", "Denver"],
                    "top_k": 2,
                },
            },
            {
                "name": "yes_no_defaults_and_comment_toggle",
                "args": [
                    "--question-type",
                    "yes_no",
                    "--question-name",
                    "confirm",
                    "--question-text",
                    "Continue?",
                    "--no-include-comment",
                ],
                "checks": {
                    "question_type": "yes_no",
                    "question_options": ["No", "Yes"],
                    "include_comment": False,
                },
            },
            {
                "name": "likert_five_defaults",
                "args": [
                    "--question-type",
                    "likert_five",
                    "--question-name",
                    "satisfaction",
                    "--question-text",
                    "I am satisfied.",
                ],
                "checks": {
                    "question_type": "likert_five",
                    "question_options": [
                        "Strongly disagree",
                        "Disagree",
                        "Neutral",
                        "Agree",
                        "Strongly agree",
                    ],
                },
            },
            {
                "name": "file_upload",
                "args": [
                    "--question-type",
                    "file_upload",
                    "--question-name",
                    "file",
                    "--question-text",
                    "Upload a file.",
                ],
                "checks": {"question_type": "file_upload"},
            },
            {
                "name": "markdown",
                "args": [
                    "--question-type",
                    "markdown",
                    "--question-name",
                    "md",
                    "--question-text",
                    "Respond in markdown.",
                ],
                "checks": {"question_type": "markdown"},
            },
            {
                "name": "thinking_with_param_escape_hatch",
                "args": [
                    "--question-type",
                    "thinking",
                    "--question-name",
                    "think",
                    "--question-text",
                    "Think this through.",
                    "--param",
                    "system_prompt=\"Be concise.\"",
                ],
                "checks": {
                    "question_type": "thinking",
                },
            },
        ],
        ids=lambda case: case["name"],
    )
    def test_surveys_create_question_direct_flag_matrix(self, tmp_path, case):
        from edsl.surveys import Survey

        output_path = tmp_path / f"{case['name']}.ep"
        result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                *case["args"],
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        question = Survey.git.load(output_path).questions[0]
        for attr, expected in case["checks"].items():
            assert getattr(question, attr) == expected

    def test_surveys_create_question_json_and_add_question_direct_flags(self, tmp_path):
        from edsl.surveys import Survey

        output_path = tmp_path / "survey.ep"
        question_json = tmp_path / "question.json"
        question_json.write_text(
            json.dumps(
                {
                    "question_type": "numerical",
                    "question_name": "score",
                    "question_text": "Score?",
                    "min_value": 0,
                    "max_value": 10,
                }
            ),
            encoding="utf-8",
        )

        create_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                "--question-type",
                "free_text",
                "--question-name",
                "placeholder",
                "--question-text",
                "Placeholder",
                "--question-json",
                str(question_json),
                "--output",
                str(output_path),
            ],
        )
        add_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "matrix",
                "--question-name",
                "ratings",
                "--question-text",
                "Rate these.",
                "--question-item",
                "price",
                "--question-item",
                "quality",
                "--option-json",
                "1",
                "--option-json",
                "5",
                "--option-label",
                "1=Low",
                "--option-label",
                "5=High",
            ],
        )

        assert create_result.exit_code == 0, create_result.output
        assert add_result.exit_code == 0, add_result.output
        survey = Survey.git.load(output_path)
        assert survey.question_names == ["score", "ratings"]
        assert survey.get("score").min_value == 0
        assert survey.get("score").max_value == 10
        assert survey.get("ratings").question_items == ["price", "quality"]

    def test_surveys_show_questions_and_rules(self, tmp_path):
        from edsl.surveys import Survey

        output_path = tmp_path / "survey.ep"
        create_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                "--question-type",
                "multiple_choice",
                "--question-name",
                "q0",
                "--question-text",
                "Continue?",
                "--option",
                "yes",
                "--option",
                "no",
                "--output",
                str(output_path),
            ],
        )
        add_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "free_text",
                "--question-name",
                "q1",
                "--question-text",
                "Why?",
            ],
        )
        skip_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "add-skip-rule",
                str(output_path),
                "--question",
                "q1",
                "--expression",
                "{{ q0.answer }} == 'no'",
            ],
        )
        stop_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "add-stop-rule",
                str(output_path),
                "--question",
                "q0",
                "--expression",
                "{{ q0.answer }} == 'no'",
            ],
        )
        show_result = CliRunner().invoke(cli_module.app, ["surveys", "show", str(output_path)])
        questions_result = CliRunner().invoke(cli_module.app, ["surveys", "questions", str(output_path)])

        for result in (create_result, add_result, skip_result, stop_result, show_result, questions_result):
            assert result.exit_code == 0, result.output

        show = json.loads(show_result.output)["data"]
        questions = json.loads(questions_result.output)["data"]
        assert show["question_names"] == ["q0", "q1"]
        assert show["rule_count"] == 2
        assert questions["questions"][0]["question_options"] == ["yes", "no"]

        loaded = Survey.git.load(output_path)
        assert loaded.question_names == ["q0", "q1"]
        assert len(loaded.rule_collection.non_default_rules) == 2

    def test_surveys_add_skip_rule_with_destination(self, tmp_path):
        from edsl.surveys import Survey

        output_path = tmp_path / "survey.ep"
        commands = [
            [
                "surveys",
                "create",
                "--question-type",
                "free_text",
                "--question-name",
                "q0",
                "--question-text",
                "First",
                "--output",
                str(output_path),
            ],
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "free_text",
                "--question-name",
                "q1",
                "--question-text",
                "Second",
            ],
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "free_text",
                "--question-name",
                "q2",
                "--question-text",
                "Third",
            ],
            [
                "surveys",
                "add-skip-rule",
                str(output_path),
                "--question",
                "q1",
                "--expression",
                "{{ q0.answer }} == 'skip'",
                "--next",
                "q2",
            ],
        ]

        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output

        loaded = Survey.git.load(output_path)
        rules = loaded.rule_collection.non_default_rules
        assert len(rules) == 1
        assert rules[0].before_rule is True

    def test_surveys_flow_controls_instruction_memory_and_group(self, tmp_path):
        from edsl.surveys import Survey

        output_path = tmp_path / "survey.ep"
        instructions_path = tmp_path / "instructions.txt"
        instructions_path.write_text("Answer consistently.", encoding="utf-8")
        commands = [
            [
                "surveys",
                "create",
                "--question-type",
                "free_text",
                "--question-name",
                "q0",
                "--question-text",
                "First",
                "--output",
                str(output_path),
            ],
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "free_text",
                "--question-name",
                "q1",
                "--question-text",
                "Second",
            ],
            [
                "surveys",
                "add-instruction",
                str(output_path),
                "--name",
                "intro",
                "--text",
                str(instructions_path),
            ],
            [
                "surveys",
                "add-question-group",
                str(output_path),
                "--name",
                "intro_group",
                "--start",
                "q0",
                "--end",
                "q1",
            ],
            [
                "surveys",
                "set-memory",
                str(output_path),
                "--target",
                "q1=q0",
            ],
        ]

        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output

        show_result = CliRunner().invoke(cli_module.app, ["surveys", "show", str(output_path)])
        assert show_result.exit_code == 0, show_result.output
        show = json.loads(show_result.output)["data"]
        assert show["instructions"] == [{"name": "intro", "text": "Answer consistently."}]
        assert show["question_groups"] == {"intro_group": [0, 1]}
        assert show["memory_plan"] == {"q1": ["q0"]}

        loaded = Survey.git.load(output_path)
        assert loaded.question_groups == {"intro_group": (0, 1)}
        assert list(loaded.memory_plan["q1"]) == ["q0"]

    def test_surveys_replace_drop_and_move_question(self, tmp_path):
        from edsl.surveys import Survey

        output_path = tmp_path / "survey.ep"
        commands = [
            [
                "surveys",
                "create",
                "--question-type",
                "free_text",
                "--question-name",
                "q0",
                "--question-text",
                "First",
                "--output",
                str(output_path),
            ],
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "free_text",
                "--question-name",
                "q1",
                "--question-text",
                "Second",
            ],
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "free_text",
                "--question-name",
                "q2",
                "--question-text",
                "Third",
            ],
            [
                "surveys",
                "add-question",
                str(output_path),
                "--question-type",
                "free_text",
                "--question-name",
                "q1",
                "--question-text",
                "Second revised",
                "--replace",
            ],
            [
                "surveys",
                "move-question",
                str(output_path),
                "--question",
                "q2",
                "--index",
                "1",
            ],
            [
                "surveys",
                "drop-question",
                str(output_path),
                "--question",
                "q0",
            ],
        ]

        for command in commands:
            result = CliRunner().invoke(cli_module.app, command)
            assert result.exit_code == 0, result.output

        loaded = Survey.git.load(output_path)
        assert loaded.question_names == ["q2", "q1"]
        assert loaded.get("q1").question_text == "Second revised"

    def test_surveys_help_includes_examples(self):
        result = CliRunner().invoke(cli_module.app, ["surveys", "add-question", "--help"])

        assert result.exit_code == 0, result.output
        assert "Examples:" in result.output
        assert "ep surveys add-question" in result.output

    def test_surveys_pipe_raw_json_with_dash(self):
        create_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "create",
                "--question-type",
                "free_text",
                "--question-name",
                "q0",
                "--question-text",
                "First",
                "--output",
                "-",
            ],
        )
        assert create_result.exit_code == 0, create_result.output
        raw_survey = json.loads(create_result.output)
        assert raw_survey["edsl_class_name"] == "Survey"
        assert "status" not in raw_survey

        add_result = CliRunner().invoke(
            cli_module.app,
            [
                "surveys",
                "add-question",
                "-",
                "--question-type",
                "free_text",
                "--question-name",
                "q1",
                "--question-text",
                "Second",
                "--output",
                "-",
            ],
            input=create_result.output,
        )
        assert add_result.exit_code == 0, add_result.output
        raw_updated = json.loads(add_result.output)
        assert raw_updated["edsl_class_name"] == "Survey"

        show_result = CliRunner().invoke(
            cli_module.app,
            ["surveys", "show", "-"],
            input=add_result.output,
        )
        assert show_result.exit_code == 0, show_result.output
        show = json.loads(show_result.output)
        assert show["status"] == "ok"
        assert show["data"]["question_names"] == ["q0", "q1"]


# ---------------------------------------------------------------------------
# ep costs
# ---------------------------------------------------------------------------

class TestCosts:
    def test_costs_log_appends_jsonl(self, tmp_path):
        ledger_path = tmp_path / "costs.jsonl"

        result = CliRunner().invoke(
            cli_module.app,
            [
                "costs",
                "log",
                "--output",
                str(ledger_path),
                "--estimated",
                "1.25",
                "--actual",
                "1.00",
                "--model",
                "test",
                "--agents",
                "2",
                "--questions",
                "3",
                "--note",
                "demo",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["data"]["record"]["ratio"] == 0.8
        record = json.loads(ledger_path.read_text(encoding="utf-8").strip())
        assert record["actual_cost_usd"] == 1.0
        assert record["estimated_cost_usd"] == 1.25
        assert record["model"] == "test"


# ---------------------------------------------------------------------------
# ep (no subcommand)
# ---------------------------------------------------------------------------

class TestDefault:
    def test_no_subcommand_lists_commands(self):
        out = run_cli()
        data = out["data"]
        assert "commands" in data
        assert "run" in data["commands"]
        assert "models" in data["commands"]
        assert "info" in data["commands"]
        assert "schema" in data["commands"]
        assert "validate" in data["commands"]
        assert "auth" in data["commands"]
        assert "results" in data["commands"]
        assert "search" in data["commands"]
        assert "coop" not in data["commands"]
        assert "clone" in data["commands"]
        assert "push" in data["commands"]
        assert "pull" in data["commands"]
        assert "log" in data["commands"]
        assert "metadata" in data["commands"]
        assert "update-metadata" in data["commands"]
        assert "share" in data["commands"]
        assert "unshare" in data["commands"]
        assert "delete" in data["commands"]
        assert "profile" in data["commands"]
        assert "jobs" in data["commands"]
        assert "humanize" in data["commands"]
        assert "surveys" in data["commands"]
        assert "costs" in data["commands"]
        assert data["pipe_contract"]["pipeable_objects"] == "Use '-' for raw obj.to_dict() JSON on stdin/stdout."

    def test_ep_script_alias_is_registered(self):
        pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
        scripts = pyproject["tool"]["poetry"]["scripts"]
        assert scripts["ep"] == "edsl.__main__:main"
        assert scripts["edsl"] == "edsl.__main__:main"


# ---------------------------------------------------------------------------
# ep clone
# ---------------------------------------------------------------------------

class TestClone:
    def test_clone_owner_alias_saves_git_package_with_coop_info(
        self, tmp_path, monkeypatch
    ):
        from edsl.surveys import Survey

        class FakeCoop:
            def get(self, identifier):
                assert identifier.endswith("/content/alice/shared-survey")
                return Survey.example()

            def get_metadata(self, identifier):
                assert identifier.endswith("/content/alice/shared-survey")
                return {
                    "uuid": "survey-uuid",
                    "object_type": "survey",
                    "alias": "shared-survey",
                    "owner_username": "alice",
                    "description": "Shared survey",
                    "visibility": "public",
                    "url": "https://www.expectedparrot.com/content/survey-uuid",
                    "alias_url": "https://www.expectedparrot.com/content/alice/shared-survey",
                }

        import edsl.coop as coop_module

        monkeypatch.setattr(coop_module, "Coop", FakeCoop)
        package_path = tmp_path / "cloned-survey.ep"

        result = CliRunner().invoke(
            cli_module.app,
            ["clone", "alice/shared-survey", "--path", str(package_path)],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["object_type"] == "Survey"
        assert out["data"]["path"] == str(package_path)
        assert out["data"]["coop_info"]["uuid"] == "survey-uuid"
        assert out["data"]["coop_info"]["alias"] == "shared-survey"
        assert out["data"]["coop_info"]["owner_username"] == "alice"
        assert out["data"]["commit"]
        assert package_path.exists()

        html = Survey.git.open(package_path).html()
        assert "Expected Parrot Server" in html
        assert "alice/shared-survey" in html
        assert "survey-uuid" in html

    def test_clone_default_path_uses_alias(self, tmp_path, monkeypatch):
        from edsl.surveys import Survey

        class FakeCoop:
            def get(self, identifier):
                return Survey.example()

            def get_metadata(self, identifier):
                return {
                    "uuid": "survey-uuid",
                    "alias": "default-survey",
                    "owner_username": "alice",
                    "url": "https://www.expectedparrot.com/content/survey-uuid",
                    "alias_url": "https://www.expectedparrot.com/content/alice/default-survey",
                }

        import edsl.coop as coop_module

        monkeypatch.setattr(coop_module, "Coop", FakeCoop)
        monkeypatch.chdir(tmp_path)

        result = CliRunner().invoke(cli_module.app, ["clone", "alice/default-survey"])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["path"] == "default-survey.ep"
        assert (tmp_path / "default-survey.ep").exists()


# ---------------------------------------------------------------------------
# ep push
# ---------------------------------------------------------------------------

class TestPush:
    def test_push_new_package_creates_coop_object(self, tmp_path, monkeypatch):
        from edsl.surveys import Survey

        package_path = tmp_path / "survey.ep"
        Survey.example().git.save(package_path)
        push_calls = []

        def fake_push(
            self,
            description=None,
            alias=None,
            visibility=None,
            expected_parrot_url=None,
            force=False,
            git_repo=False,
        ):
            push_calls.append(
                {
                    "description": description,
                    "alias": alias,
                    "visibility": visibility,
                    "force": force,
                    "git_repo": git_repo,
                }
            )
            return {
                "uuid": "created-uuid",
                "url": "https://www.expectedparrot.com/content/created-uuid",
                "alias": alias,
                "description": description,
                "visibility": visibility,
            }

        class FakeCoop:
            def __init__(self, url=None):
                pass

            def get_metadata(self, identifier):
                return {
                    "uuid": "created-uuid",
                    "url": "https://www.expectedparrot.com/content/created-uuid",
                    "alias_url": "https://www.expectedparrot.com/content/alice/created-alias",
                    "alias": "created-alias",
                    "owner_username": "alice",
                    "description": "Created description",
                    "visibility": "public",
                }

        monkeypatch.setattr(Survey, "push", fake_push)
        import edsl.coop as coop_module

        monkeypatch.setattr(coop_module, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "push",
                str(package_path),
                "--alias",
                "created-alias",
                "--description",
                "Created description",
                "--visibility",
                "public",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["operation"] == "push"
        assert out["data"]["object_type"] == "Survey"
        assert out["data"]["coop_info"]["uuid"] == "created-uuid"
        assert out["data"]["coop_info"]["alias"] == "created-alias"
        assert push_calls == [
            {
                "description": "Created description",
                "alias": "created-alias",
                "visibility": "public",
                "force": False,
                "git_repo": True,
            }
        ]
        html = Survey.git.open(package_path).html()
        assert "Expected Parrot Server" in html
        assert "created-uuid" in html

    def test_push_package_with_coop_info_patches_existing_object(
        self, tmp_path, monkeypatch
    ):
        from edsl.surveys import Survey

        package_path = tmp_path / "survey.ep"
        survey = Survey.example()
        survey.git.save(package_path)
        survey.git._write_coop_info_and_commit(
            {
                "uuid": "existing-uuid",
                "url": "https://www.expectedparrot.com/content/existing-uuid",
                "alias": "old-alias",
            },
            message="Store existing Coop info",
        )
        patch_calls = []

        class FakeCoop:
            def __init__(self, url=None):
                pass

            def patch(
                self, url_or_uuid, description=None, alias=None, value=None, visibility=None,
                git_repo=False,
            ):
                patch_calls.append(
                    {
                        "url_or_uuid": url_or_uuid,
                        "description": description,
                        "alias": alias,
                        "object_type": type(value).__name__,
                        "visibility": visibility,
                        "git_repo": git_repo,
                    }
                )
                return {
                    "uuid": "existing-uuid",
                    "url": "https://www.expectedparrot.com/content/existing-uuid",
                    "alias": alias,
                    "description": description,
                    "visibility": visibility,
                }

            def get_metadata(self, identifier):
                return {
                    "uuid": "existing-uuid",
                    "url": "https://www.expectedparrot.com/content/existing-uuid",
                    "alias_url": "https://www.expectedparrot.com/content/alice/new-alias",
                    "alias": "new-alias",
                    "owner_username": "alice",
                    "description": "Patched description",
                    "visibility": "unlisted",
                }

        import edsl.coop as coop_module

        monkeypatch.setattr(coop_module, "Coop", FakeCoop)

        result = CliRunner().invoke(
            cli_module.app,
            [
                "push",
                str(package_path),
                "--alias",
                "new-alias",
                "--description",
                "Patched description",
                "--visibility",
                "unlisted",
            ],
        )

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["operation"] == "patch"
        assert out["data"]["coop_info"]["alias"] == "new-alias"
        assert patch_calls == [
            {
                "url_or_uuid": "existing-uuid",
                "description": "Patched description",
                "alias": "new-alias",
                "object_type": "Survey",
                "visibility": "unlisted",
                "git_repo": True,
            }
        ]

    def test_push_rejects_non_package_json(self, tmp_path):
        from edsl.surveys import Survey

        json_path = tmp_path / "survey.json"
        json_path.write_text(json.dumps(Survey.example().to_dict()), encoding="utf-8")

        result = CliRunner().invoke(cli_module.app, ["push", str(json_path)])

        assert result.exit_code == cli_module.EXIT_USAGE
        out = json.loads(result.output)
        assert out["status"] == "error"
        assert out["error"]["code"] == "USAGE_ERROR"


# ---------------------------------------------------------------------------
# ep pull
# ---------------------------------------------------------------------------

class TestPull:
    def test_pull_package_updates_from_coop(self, tmp_path, monkeypatch):
        from edsl.agents import Agent, AgentList

        package_path = tmp_path / "agents.agent_list.ep"
        local = AgentList([Agent(name="local", traits={"age": 22})])
        local.git.save(package_path)
        local.git._write_coop_info_and_commit(
            {"uuid": "agent-list-uuid"},
            message="Store Coop info",
        )
        remote = AgentList([Agent(name="remote", traits={"age": 30})])

        class FakeCoop:
            def __init__(self, url=None):
                pass

            def get_metadata(self, identifier):
                return {
                    "uuid": "agent-list-uuid",
                    "url": "https://www.expectedparrot.com/content/agent-list-uuid",
                    "alias_url": "https://www.expectedparrot.com/content/alice/remote-agents",
                    "alias": "remote-agents",
                    "owner_username": "alice",
                    "last_updated_ts": "2026-07-04T12:00:00+00:00",
                }

        monkeypatch.setattr(
            AgentList,
            "pull",
            classmethod(lambda cls, url_or_uuid, expected_parrot_url=None: remote),
        )
        import edsl.coop as coop_module

        monkeypatch.setattr(coop_module, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["pull", str(package_path)])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["operation"] in {"updated", "unchanged"}
        assert out["data"]["object_type"] == "AgentList"
        assert out["data"]["coop_info"]["alias"] == "remote-agents"

    def test_pull_skips_fetch_when_remote_metadata_not_newer(self, tmp_path, monkeypatch):
        from edsl.agents import Agent, AgentList

        package_path = tmp_path / "agents.agent_list.ep"
        local = AgentList([Agent(name="local", traits={"age": 22})])
        local.git.save(package_path)
        local.git._write_coop_info_and_commit(
            {
                "uuid": "agent-list-uuid",
                "last_updated_ts": "2026-07-04T12:00:00+00:00",
            },
            message="Store Coop info",
        )

        class FakeCoop:
            def __init__(self, url=None):
                pass

            def get_metadata(self, identifier):
                return {
                    "uuid": "agent-list-uuid",
                    "url": "https://www.expectedparrot.com/content/agent-list-uuid",
                    "last_updated_ts": "2026-07-04T12:00:00+00:00",
                }

        def fail_pull(cls, url_or_uuid, expected_parrot_url=None):
            raise AssertionError("pull should not fetch object when metadata is current")

        monkeypatch.setattr(AgentList, "pull", classmethod(fail_pull))
        import edsl.coop as coop_module

        monkeypatch.setattr(coop_module, "Coop", FakeCoop)

        result = CliRunner().invoke(cli_module.app, ["pull", str(package_path)])

        assert result.exit_code == 0, result.output
        out = json.loads(result.output)
        assert out["status"] == "ok"
        assert out["data"]["operation"] == "unchanged"

    def test_pull_package_without_any_remote_errors(self, tmp_path):
        from edsl.surveys import Survey

        package_path = tmp_path / "survey.ep"
        Survey.example().git.save(package_path)

        result = CliRunner().invoke(cli_module.app, ["pull", str(package_path)])

        assert result.exit_code == cli_module.EXIT_VALIDATION
        out = json.loads(result.output)
        assert out["status"] == "error"
        assert out["error"]["code"] == "NO_REMOTE"


@pytest.mark.parametrize("interactive,use_context", [(False, False), (True, True), (False, True)])
def test_coop_login_respects_instance_and_context_settings(monkeypatch, interactive, use_context):
    from contextlib import nullcontext
    from requests import Response
    from edsl.coop.coop import Coop, noninteractive_requests
    from edsl.coop.exceptions import CoopServerResponseError

    def unexpected_login(*args, **kwargs):
        pytest.fail("Noninteractive request attempted browser login")

    monkeypatch.setattr(Coop, "_display_login_url", unexpected_login)
    monkeypatch.setattr(Coop, "_poll_for_api_key", unexpected_login)
    response = Response()
    response.status_code = 401
    response._content = b'{"detail":"The API key you provided is invalid"}'
    client = Coop(interactive=interactive)
    with noninteractive_requests() if use_context else nullcontext():
        with pytest.raises(CoopServerResponseError, match="API key"):
            client._resolve_server_response(response)


def test_cli_errors_leave_out_general_exception_help(monkeypatch):
    import edsl.coop
    from edsl.coop.exceptions import CoopServerResponseError

    class FakeCoop:
        def list_prolific_filters(self):
            raise CoopServerResponseError("Invalid schema:\nsurvey.navigation is not allowed", status_code=422)

    monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
    result = CliRunner().invoke(cli_module.app, ["humanize", "prolific", "filters"])
    assert json.loads(result.output)["error"]["message"] == "Invalid schema:\nsurvey.navigation is not allowed"
    # Python users still see the help.
    assert "To fix this error" in str(CoopServerResponseError("Invalid schema"))
