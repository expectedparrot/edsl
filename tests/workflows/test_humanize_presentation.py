"""Portable presentation settings reach the existing hosted rendering boundary."""

from copy import deepcopy

import pytest

from edsl import Agent, QuestionNumerical, Survey
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.workflows import (
    ExecutionPlan,
    HumanizeDeliveryAdapter,
    OutboxDispatcher,
    SQLiteWorkflowStore,
    Workflow,
    WorkflowCoordinator,
    WorkflowExperiment,
    human,
    role,
)
from edsl.workflows.live import LiveWorkflow

SCHEMA = {
    "survey": {"custom_css": ".edsl-question-text { color: #125b60; }"},
    "questions": {
        "amount": {
            "javascript": {
                "hooks": {
                    "question.ready": 'ep.log("question_shown", {kind: context.questionType});'
                }
            }
        }
    },
}


def experiment(schema=SCHEMA):
    builder = Workflow("Portable presentation")
    builder.step(
        "allocate",
        Survey(
            [
                QuestionNumerical(
                    question_name="amount",
                    question_text="Choose 0 to 10",
                    min_value=0,
                    max_value=10,
                )
            ]
        ),
        metadata={"humanize_schema": deepcopy(schema)},
    )
    return WorkflowExperiment(
        builder.compile(),
        [],
        [
            Agent(
                name="one",
                traits={"role": "player", "email": "participant@example.invalid"},
            )
        ],
        ExecutionPlan().bind(role("player"), human()),
    )


class RecordingCoop:
    def __init__(self, fail=False):
        self.schemas = []
        self.deliveries = []
        self.fail = fail

    def create_human_survey(self, **kwargs):
        self.schemas.append(deepcopy(kwargs["humanize_schema"]))
        if self.fail:
            raise RuntimeError("Hosted custom JavaScript review rejected the script")
        # A provider must not be able to mutate the pinned definition.
        kwargs["humanize_schema"]["survey"]["custom_css"] = "mutated"
        return {"uuid": "survey-1"}

    def create_human_survey_delivery(self, uuid, **kwargs):
        self.deliveries.append(uuid)
        return {"delivery_uuid": "delivery-1"}


def build_dispatcher(tmp_path, provider):
    spec = experiment()
    spec.save(tmp_path / "experiment.json")
    spec = WorkflowExperiment.load(tmp_path / "experiment.json")
    store = SQLiteWorkflowStore(tmp_path / "workflow.sqlite")
    coordinator = WorkflowCoordinator(spec.workflow, store)
    instance = coordinator.launch(spec.agents)
    adapter = HumanizeDeliveryAdapter(coordinator, provider)
    return spec, store, adapter, OutboxDispatcher(store, adapter)


def test_roundtripped_workflow_forwards_exact_customization_once(tmp_path):
    provider = RecordingCoop()
    spec, store, adapter, dispatcher = build_dispatcher(tmp_path, provider)
    assert dispatcher.dispatch()[0].external_id == "survey-1"
    assert dispatcher.dispatch() == []
    assert provider.schemas == [SCHEMA]
    assert provider.deliveries == ["survey-1"]
    assert spec.workflow.steps[0].metadata["humanize_schema"] == SCHEMA
    assert len(store.external_tasks("humanize")) == 1


@pytest.mark.parametrize(
    "schema",
    [
        {"questions": {"absent": {}}},
        {"questions": {"amount": {"javascript": {"hooks": {"stage.end": "return;"}}}}},
        {
            "questions": {
                "amount": {"javascript": {"hooks": {"question.ready": "x" * 64001}}}
            }
        },
    ],
)
def test_invalid_presentation_fails_during_workflow_validation(schema):
    with pytest.raises(HumanizeSchemaValidationError):
        experiment(schema)


def test_provider_rejection_is_not_bypassed_or_followed_by_delivery(tmp_path):
    provider = RecordingCoop(fail=True)
    _, store, _, dispatcher = build_dispatcher(tmp_path, provider)
    with pytest.raises(RuntimeError, match="review rejected"):
        dispatcher.dispatch()
    assert provider.deliveries == []
    assert store.external_tasks("humanize") == []


def test_local_renderer_does_not_silently_drop_hosted_customization(tmp_path):
    with pytest.raises(ValueError, match="HumanizeDeliveryAdapter"):
        LiveWorkflow(experiment(), tmp_path / "run")
    assert not (tmp_path / "run").exists()


def test_template_literal_preserves_javascript_interpolation():
    from edsl.workflows.templates import ExperimentTemplate, load_template

    data = deepcopy(load_template("dictator").definition)
    step = data["experiment"]["workflow"]["steps"][0]["body"][0]["body"]["body"][0]
    source = 'const label = context.questionName; ep.log("shown", {label: `${label}`});'
    step["metadata"] = {
        "humanize_schema": {
            "questions": {
                "transfer": {
                    "javascript": {"hooks": {"question.ready": {"$literal": source}}}
                }
            }
        }
    }
    built = ExperimentTemplate(data).expand()
    assert (
        built.workflow.steps[0].metadata["humanize_schema"]["questions"]["transfer"][
            "javascript"
        ]["hooks"]["question.ready"]
        == source
    )
