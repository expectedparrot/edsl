import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from edsl.agent_tasks import ModalSandbox, Pi, PiTool
from examples.agent_tasks import animals


def example_evidence():
    hits = [
        dict(
            id=f"1.{i}",
            title=f"Page {i}",
            url=f"https://www.noaa.gov/page/{i}",
            text=f"Claim {i}",
        )
        for i in range(5)
    ]
    facts = [
        dict(fact=f"An interesting animal fact {i}.", source=hit["id"])
        for i, hit in enumerate(hits)
    ]
    return facts, [dict(hits=hits)]


def test_assignments_and_tool_scope():
    job = animals.make_job(animals.ANIMALS)
    assert len(job) == 10
    for i, interview in enumerate(job.generate_interviews()):
        files = interview.scenario["project"]
        assert files["animal.txt"] == interview.agent.name == animals.ANIMALS[i]
        assert set(files[".env"].splitlines()) == {
            "ANTHROPIC_API_KEY=modal-injected",
            "EXPECTED_PARROT_API_KEY=modal-injected",
        }
    pi = animals.tools()
    assert pi.builtin_tools == ()
    assert [t.name for t in pi.custom_tools] == ["web_search", "rank_facts"]
    with pytest.raises(ValueError):
        PiTool("example", "example", {}, ("python",))
    with pytest.raises(ValueError):
        Pi(custom_tools=(PiTool("bash", "shadow", {}, ("/bin/bash",)),))


def test_signed_transfers_are_opt_in_without_credentials(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "EXPECTED_PARROT_API_KEY=ep-only\nANTHROPIC_API_KEY=model-only\nOTHER=private"
    )
    modal = SimpleNamespace(
        Secret=SimpleNamespace(from_dict=lambda d: d),
        OutboundRoute=SimpleNamespace(
            https=lambda **kw: kw, any=lambda: SimpleNamespace(block=lambda: "blocked")
        ),
        OutboundPolicy=lambda **kw: kw,
    )
    image = SimpleNamespace(add_local_file=lambda *args, **kw: None)
    config = ModalSandbox(
        image=image, env_file=env, enable_ep=True, ep_remote_jobs=True
    )
    routes = config._options(modal, "anthropic")["outbound_policy"]["routes"]
    assert routes[-2:] == [{"domains": ["storage.googleapis.com"]}, "blocked"]
    assert "private" not in str(routes)
    with pytest.raises(ValueError):
        list(ModalSandbox(ep_remote_jobs=True)._credentials(modal, "anthropic"))


def test_no_invented_sources_or_incomplete_ranks():
    facts, log = example_evidence()
    rows = animals.resolve_facts(facts, log)
    for answer in ([2, 0, 3, 4, 1], [rows[i]["fact"] for i in (2, 0, 3, 4, 1)]):
        ranked = animals.ordered(rows, answer)
        assert ranked[0] == dict(rank=1, **rows[2])
    for invalid in ([0, 0, 2, 3, 4], [True, 0, 2, 3, 4], [1, 2, 3, 4, 5], []):
        with pytest.raises(ValueError):
            animals.ordered(rows, invalid)
    facts[2]["source"] = "invented"
    with pytest.raises(ValueError):
        animals.resolve_facts(facts, log)
    for url in (
        "http://si.edu",
        "https://si.edu.invalid",
        "https://si.edu@elsewhere.com",
    ):
        assert not animals.source_url(url)


def test_search_keeps_cited_hits_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example")

    def post(url, **kwargs):
        assert kwargs["json"]["tools"][0]["name"] == "web_search"
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "usage": {},
                "content": [
                    {"type": "text", "text": "Uncited"},
                    {
                        "type": "text",
                        "text": "Cited",
                        "citations": [
                            {"title": "Test", "url": "https://www.noaa.gov/example"}
                        ],
                    },
                ],
            },
        )

    monkeypatch.setattr("requests.post", post)
    assert [a["text"] for a in animals.search("Platypus", "facts")] == ["Cited"]
    assert len(json.loads(Path(animals.EVIDENCE).read_text())[0]["hits"]) == 1


def test_remote_rank_receipt_and_report(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    facts, log = example_evidence()
    Path(animals.EVIDENCE).write_text(json.dumps(log))
    job_id = str(uuid4())

    class Receipt(list):
        job_uuid = job_id

    def execute(job, **kw):
        assert kw["offload_execution"] is True
        assert job.survey[0].question_type == "rank"
        assert job.survey[0].num_selections == 5
        return Receipt([SimpleNamespace(answer={"interest": [3, 2, 1, 4, 0]})])

    monkeypatch.setattr("edsl.Jobs.run", execute)
    answer = animals.rank_facts("Test", facts)
    assert answer["job_uuid"] == job_id
    assert answer["ranked"][0]["fact"] == facts[3]["fact"]
    files = {
        name: Path(name).read_text() for name in [animals.EVIDENCE, animals.RANKING]
    }
    row = SimpleNamespace(
        agent=SimpleNamespace(name="Test"), agent_files=lambda name: files
    )
    rows = animals.rows_for(row)
    animals.write_report(rows, tmp_path)
    assert (tmp_path / "facts.html").read_text().count("<li value=") == 5
    assert len((tmp_path / "facts.csv").read_text().splitlines()) == 6


def test_review_keeps_other_assignments_and_reuses_completed_results(
    tmp_path, monkeypatch
):
    note = "Exclude freshwater otters."
    job = animals.make_job(["Sea otter", "Red panda"], {"Sea otter": note})
    assert job.agents[0].instruction == note
    assert job.agents[1].instruction != note

    def no_sandbox(*args, **kwargs):
        pytest.fail("Should not create a runtime for a completed batch")

    monkeypatch.setattr(animals, "runtime", no_sandbox)
    with pytest.raises(ValueError, match="Feedback"):
        animals.run(
            tmp_path, tmp_path / ".env", animals=["Sea otter"], feedback={"Wrong": note}
        )
    with pytest.raises(ValueError, match="distinct"):
        animals.run(tmp_path, tmp_path / ".env", animals=["Sea otter", "Sea otter"])
    from edsl import FileTree, Model, Results, Scenario
    from edsl.results import Result

    facts, log = example_evidence()
    options = animals.resolve_facts(facts, log)
    order = [4, 3, 2, 1, 0]
    report = dict(
        animal="Sea otter",
        job_uuid=str(uuid4()),
        options=options,
        answer=order,
        ranked=animals.ordered(options, order),
    )
    tree = FileTree(
        {animals.EVIDENCE: json.dumps(log), animals.RANKING: json.dumps(report)}
    )
    session = dict(
        status="finished",
        files={"research": tree.to_dict()},
        events=[dict(event="start", elapsed=0), dict(event="finished", elapsed=1)],
    )
    row = Result(
        agent=job.agents[0],
        scenario=Scenario(),
        model=Model("test"),
        iteration=0,
        survey=job.survey,
        answer={"research": "summary"},
        metadata={"agent_session": session},
    )
    Results(survey=job.survey, data=[row]).git.save(
        tmp_path / "batch-001.ep", sync_coop=False
    )
    animals.run(
        tmp_path, tmp_path / ".env", animals=["Sea otter"], feedback={"Sea otter": note}
    )
    assert (tmp_path / "facts.csv").is_file()
    # A second export writes to the same package without submitting another job.
    animals.run(
        tmp_path, tmp_path / ".env", animals=["Sea otter"], feedback={"Sea otter": note}
    )
