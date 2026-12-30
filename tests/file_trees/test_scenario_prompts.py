import base64
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl import (
    Cache,
    FileStore,
    FileTree,
    Jobs,
    Model,
    QuestionFreeText,
    Scenario,
    Survey,
)
from edsl.__main__ import app
from edsl.caching import CacheEntry


def question(name, text):
    return QuestionFreeText(question_name=name, question_text=text)


@pytest.mark.parametrize("use_runner", [False, True])
def test_saved_job_sends_only_the_referenced_snapshot(tmp_path, monkeypatch, use_runner):
    monkeypatch.chdir(tmp_path)
    Path("figures").mkdir()
    Path("figures/b.png").write_bytes(b"unrelated local image")
    package = tmp_path / "article.ep"
    FileTree({"deleted.png": b"old", "article.md": "old draft"}).git.save(package)
    literal = "Article with {{ secret }}\r\nAn unfinished expression: {%"
    FileTree(
        {
            "figures/b.png": b"second",
            "article.md": literal,
            "figures/a.png": b"first",
        }
    ).git.save(package)
    scenario = Scenario(
        {
            "files": FileTree.load(package),
            "secret": "private",
            "show": False,
            "cover": FileStore(base64_string="eA==", suffix="png", extracted_text=""),
        }
    )
    survey = Survey(
        [
            question(
                "review", "{{ cover }} Review {{ scenario.files }}. Again {{ files }}."
            ),
            question(
                "other",
                "{% if show %}{{ files }}{% else %}Unrelated question{% endif %}",
            ),
        ]
    )
    job_path = tmp_path / "job.ep"
    survey.by(scenario).by(Model("test")).git.save(job_path)
    job = Jobs.load(job_path)
    assert isinstance(job.scenarios[0]["files"], FileTree)
    assert isinstance(Jobs.from_dict(job.to_dict()).scenarios[0]["files"], FileTree)

    preview = CliRunner().invoke(
        app,
        [
            "jobs",
            "preview-prompt",
            str(job_path),
            "review",
            "--expect-files",
            "3",
        ],
    )
    assert preview.exit_code == 0, preview.output
    data = json.loads(preview.output)["data"]
    assert [a["name"] for a in data["attachments"]][1:] == [
        "figures/a.png",
        "figures/b.png",
    ]
    assert data["user_prompt"].count(literal) == 1
    assert "Attachment 2: figures/a.png" in data["user_prompt"]
    assert "Attachment 3: figures/b.png" in data["user_prompt"]
    assert "deleted.png" not in data["user_prompt"]

    def respond(user_prompt, system_prompt, files_list):
        if "Unrelated question" in user_prompt:
            assert not files_list and "article.md" not in user_prompt
            return "unrelated"
        assert user_prompt == data["user_prompt"]
        assert [base64.b64decode(f.base64_string) for f in files_list] == [
            b"x",
            b"first",
            b"second",
        ]
        assert Path(files_list[-1].path).read_bytes() == b"second"
        assert FileStore.from_dict(files_list[-1].to_dict()).filename == "b.png"
        return "reviewed"

    job.models = [Model("test", func=respond)]
    if use_runner:
        from edsl.runner import Runner
        from edsl.runner.storage import InMemoryStorage

        results = Runner(storage=InMemoryStorage()).submit(job, cache=False).results()
    else:
        results = job.run(
            cache=Cache(),
            disable_remote_inference=True,
            disable_remote_cache=True,
            stop_on_exception=True,
        )
    assert results[0].answer == {"review": "reviewed", "other": "unrelated"}


def test_opaque_files_are_order_sensitive_in_cache():
    from edsl.invigilators.prompt_file_references import PromptFileReferences
    from edsl.prompts import Prompt

    def render(a, b):
        refs = PromptFileReferences()
        tree = FileTree({"a.bin": a, "b.bin": b})
        prompt, files = refs.resolve(
            Prompt(str(refs.scenario_reference("files", tree)))
        )
        return prompt.text, list(files.values())

    first, second = render(b"A", b"B"), render(b"B", b"A")
    assert first[0] == second[0]
    assert CacheEntry.prompt_with_file_hashes(
        *first
    ) != CacheEntry.prompt_with_file_hashes(*second)


def test_unsupported_file_names_the_path_before_submission(tmp_path):
    job = (
        question("read", "{{ files }}")
        .by(Scenario({"files": FileTree({"assets/raw.bin": b"raw"})}))
        .by(Model("gpt-4o", service_name="openai"))
    )
    package = tmp_path / "job.ep"
    job.git.save(package)
    result = CliRunner().invoke(app, ["jobs", "preview-prompt", str(package), "read"])
    assert result.exit_code == 5, result.output
    assert "assets/raw.bin" in json.loads(result.output)["error"]["message"]


@pytest.mark.parametrize("with_version", [True, False])
def test_tree_round_trip_keeps_plain_dicts_and_empty_trees(with_version):
    data = Scenario({"empty": FileTree(), "ordinary": {"files": {}}})
    restored = Scenario.from_dict(data.to_dict(add_edsl_version=with_version))
    assert isinstance(restored["empty"], FileTree)
    assert not restored["empty"]
    assert type(restored["ordinary"]) is dict


def test_adapter_receives_image_bytes_and_reports_text_only_models():
    from types import SimpleNamespace

    from edsl.inference_services.file_tree_inputs import validate_file_tree_inputs
    from edsl.inference_services.services.message_builder import MessageBuilder
    from edsl.invigilators.prompt_file_references import PromptFileReferences
    from edsl.prompts import Prompt

    refs = PromptFileReferences()
    tree = FileTree({"images/figure.webp": b"figure bytes"})
    prompt, files = refs.resolve(Prompt(str(refs.scenario_reference("post", tree))))
    model = SimpleNamespace(_inference_service_="openai", model="gpt-4o")
    validate_file_tree_inputs(model, files)
    messages = MessageBuilder(
        model.model, list(files.values()), prompt.text
    ).get_messages()
    image = messages[-1]["content"][1]["image_url"]["url"]
    assert (
        image
        == "data:image/webp;base64,"
        + base64.b64encode(tree["images/figure.webp"]).decode()
    )
    model.model = "o3-mini"
    with pytest.raises(ValueError, match=r"images/figure.webp.*o3-mini"):
        validate_file_tree_inputs(model, files)


def test_cli_file_tree_input(tmp_path, monkeypatch):
    from edsl import Results

    monkeypatch.chdir(tmp_path)
    tree = tmp_path / "paper.ep"
    FileTree({"old.md": "private draft"}).git.save(tree)
    FileTree({"paper.md": "Test manuscript", "figures/chart.png": b"chart"}).git.save(tree)
    template = "Review {{ scenario.file_tree }}"
    Survey([question("review", template)]).git.save(tmp_path / "survey.ep")

    def invoke(*args, code=0):
        result = CliRunner().invoke(app, args)
        assert result.exit_code == code, (result.output, result.exception)
        return json.loads(result.output)

    build = ["jobs", "build", "--survey", "survey.ep", "-o", "job.ep"]
    binding = ["--file-tree", "paper.ep"]
    receipt = invoke(*build, *binding)
    assert receipt["data"]["scenario_count"] == 1
    assert receipt["warnings"] == []
    preview = invoke(
        "jobs", "preview-prompt", "job.ep", "review",
        "--expect-text", "Test manuscript", "--forbid-text", "private draft",
        "--expect-files", "1",
    )["data"]
    assert preview["attachments"][0]["name"] == "figures/chart.png"
    assert set(Jobs.load("job.ep").scenarios[0]["file_tree"]) == {
        "paper.md", "figures/chart.png"
    }

    run = ["run", "--model", "test", "--local", "-o", "results.ep", "--name", "review"]
    data = invoke(*run, "--question", template, *binding)["data"]
    assert data["meta"]["completion"]["answers_validated"] == 1
    row = Results.load("results.ep")[0]
    assert row["prompt"]["review_user_prompt"].text == preview["user_prompt"]
    assert row.scenario["file_tree"]["figures/chart.png"] == b"chart"

    for command in (build, [*run, "--question", template]):
        wrong = invoke(*command, "--file-tree", "survey.ep", code=2)
        assert wrong["error"]["code"] == "UNSUPPORTED_OBJECT"
        conflict = invoke(*command, *binding, "--scenarios", "job.ep", code=2)
        assert conflict["error"]["code"] == "USAGE_ERROR"
    unused = invoke(*run, "--question", "Review this.", *binding, code=5)
    assert unused["error"]["code"] == "UNREFERENCED_FILE_TREE"
