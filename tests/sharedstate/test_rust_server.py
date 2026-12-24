"""Opt in to server builds with EDSL_TEST_RUST=1. PostgreSQL needs a test database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import json
import os
import secrets
import subprocess

from click.testing import CliRunner
import pytest
import requests

from edsl.__main__ import app
from edsl.examples.shared_state.machine_primitives.survey_quota import build_machine
from edsl.sharedstate import SharedState, StateType, constant, field
from edsl.sharedstate.server_schema import _schema, openapi


def test_schema_matches_nested_types():
    shape = StateType.record(
        {
            "amount": StateType.integer(minimum=1, maximum=field("balance")),
            "rank": StateType.rank(constant("names")),
            "note": StateType.optional(StateType.text()),
            "values": StateType.sequence(StateType.map(value=StateType.number())),
        }
    )
    schema = _schema(shape, {"names": ["a", "b"]})
    assert schema["required"] == ["amount", "rank", "note", "values"]
    assert not schema["additionalProperties"]
    fields = schema["properties"]
    assert fields["amount"] == {"type": "integer", "format": "int64", "minimum": 1}
    assert fields["rank"] == {
        "type": "array",
        "items": {"enum": ["a", "b"]},
        "uniqueItems": True,
        "minItems": 2,
        "maxItems": 2,
    }
    assert fields["note"]["anyOf"] == [{"type": "string"}, {"type": "null"}]
    assert fields["values"]["items"]["additionalProperties"] == {"type": "number"}


def test_server_sources_are_isolated(tmp_path):
    machine = build_machine()
    compiled = machine.compile()
    contract = openapi({"SurveyQuota": machine})
    machine.commands.clear()
    root = compiled.write(tmp_path / "http", server=True)
    spec = json.loads((root / "src/openapi.json").read_text())
    assert spec == contract
    post = spec["paths"]["/sessions/{id}/commands/screen"]["post"]
    assert "type_quota_full" in post["description"]
    assert post["requestBody"]["content"]["application/json"]["schema"]["required"] == [
        "respondent_id",
        "group",
    ]
    assert "admissions" not in json.dumps(spec)
    native = compiled.write(tmp_path / "native")
    assert "axum" not in (native / "Cargo.toml").read_text()
    assert not (native / "src/openapi.json").exists()
    assert (root / "src/docs.html").exists()
    assert "axum" in (root / "Cargo.toml").read_text()
    m = build_machine()
    with pytest.raises(ValueError, match="route name"):
        openapi({"quota": replace(m, commands={"bad/{id}": m.commands["screen"]})})


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    if os.getenv("EDSL_TEST_RUST") != "1":
        pytest.skip("Set EDSL_TEST_RUST=1 to build the HTTP server")
    binary = tmp_path_factory.mktemp("http") / "quota"
    result = CliRunner().invoke(
        app,
        [
            "state",
            "compile",
            "--example",
            "survey_quota",
            "--target",
            "server",
            "-o",
            str(binary),
        ],
    )
    assert result.exit_code == 0, result.output
    reply = json.loads(result.output)
    assert reply["status"] == "ok" and reply["warnings"] == []
    assert reply["data"]["target"] == "server"
    assert reply["data"]["path"] == str(binary)
    return binary


@contextmanager
def serve(binary, database=None):
    env = os.environ.copy()
    env.pop("EDSL_SERVER_DATABASE_URL", None)
    if database:
        env["EDSL_SERVER_DATABASE_URL"] = database
    token = secrets.token_hex(24)
    env["EDSL_SERVER_TOKEN"] = token
    process = subprocess.Popen([binary, "--port", "0"], env=env, stdout=subprocess.PIPE)
    try:
        info = json.loads(process.stdout.readline())
        assert info["storage"] == ("postgres" if database else "memory")

        def request(path, data=None, *, expected=200, current=None, auth=True):
            headers = {"Authorization": "Bearer " + token} if auth else {}
            if current is not None:
                headers["X-EDSL-Current"] = json.dumps(current)
            response = requests.request(
                "POST" if data is not None else "GET",
                info["url"] + path,
                headers=headers,
                json=data,
                timeout=10,
            )
            assert response.status_code == expected, response.text
            return response.json()

        assert requests.get(info["docs"], timeout=5).status_code == 200
        yield request
    finally:
        process.terminate()
        process.wait(timeout=5)


def create(request):
    return "/sessions/" + request("/sessions", {}, expected=201)["id"]


def test_http_lifecycle(server):
    with serve(server) as request:
        request("/openapi.json", auth=False, expected=401)
        assert request("/openapi.json")["openapi"] == "3.1.0"
        request("/sessions", {}, auth=False, expected=401)
        request("/sessions/missing/view", expected=404)
        session = create(request)
        screen = session + "/commands/screen"
        request(session + "/finish", {}, expected=409)
        request(screen, {"group": "A"}, expected=422)
        request(screen, {"group": "A", "respondent_id": "X", "state": {}}, expected=422)
        request(session + "/view", current=[], expected=422)

        def admit(i):
            return request(
                screen, {"respondent_id": str(i), "group": "A" if i < 15 else "B"}
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            events = list(pool.map(admit, range(15)))
        assert sum(e["status"] == "applied" for e in events) == 10
        assert sum(e["reason_code"] == "type_quota_full" for e in events) == 5
        who = next(i for i, e in enumerate(events) if e["changed"])
        assert admit(who)["status"] == "noop"
        assert (
            request(session + "/view", current={"respondent_id": str(who)})[
                "your_group"
            ]
            == "A"
        )
        assert request(session + "/view")["your_group"] is None
        assert request(create(request) + "/view")["counts"]["A"] == 0
        for i in range(15, 25):
            admit(i)
        assert request(session + "/complete") == {"complete": True, "closed": False}
        assert request(session + "/finish", {})["changed"]
        assert request(session + "/complete")["closed"]
        request(session + "/finish", {}, expected=409)
        request(screen, {}, expected=409)


def test_bundle(server, tmp_path):
    bundle = SharedState(first=build_machine(), second=build_machine())
    binary = bundle.compile().build(tmp_path / "bundle", target="server")
    with serve(binary) as request:
        base = create(request) + "/machines/"
        request(base + "first/commands/screen", {"respondent_id": "X", "group": "B"})
        assert request(base + "first/view")["counts"]["B"] == 1
        assert request(base + "second/view")["counts"]["B"] == 0


def test_postgres_restart_and_serialization(server):
    database = os.getenv("EDSL_TEST_SERVER_DATABASE_URL")
    if not database:
        pytest.skip(
            "Set EDSL_TEST_SERVER_DATABASE_URL to a disposable PostgreSQL database"
        )
    with serve(server, database) as first, serve(server, database) as second:
        session = create(first)

        def admit(i):
            return (first if i % 2 else second)(
                session + "/commands/screen", {"respondent_id": str(i), "group": "A"}
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            events = list(pool.map(admit, range(15)))
        assert sum(e["status"] == "applied" for e in events) == 10
    with serve(server, database) as request:
        assert request(session + "/view")["counts"] == {"A": 10, "B": 0}
