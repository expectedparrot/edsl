"""The EDSL host for simulation decisions. Neither simulator implements survey logic."""

import asyncio
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json

from edsl._data_contracts import validate_data


def decision_spec(job):
    """Keep just a portable question and model, with no executable callbacks."""
    if isinstance(job, dict):
        return deepcopy(job)
    from edsl.jobs import Jobs

    if (
        not isinstance(job, Jobs)
        or len(job.models) != 1
        or len(job.survey.questions) != 1
    ):
        raise ValueError("Ask expects one question.by(model)")
    q, model = job.survey.questions[0], job.models[0]
    if callable(getattr(model, "func", None)):
        raise ValueError("Ask needs a serializable model, not a Python callback")
    if job.agents or job.scenarios or job.to_dict() != q.by(model).to_dict():
        raise ValueError(
            "Use a plain question.by(model) and put observations in Ask.scenario"
        )
    # Normalize EDSL wire types such as integer keys in linear-scale labels.
    spec = {
        "question": q.to_dict(add_edsl_version=False),
        "model": model.to_dict(add_edsl_version=False),
    }
    return json.loads(json.dumps(spec, allow_nan=False))


def validate_spec(spec, scenario):
    from edsl.questions.question_base import QuestionBase

    validate_data(spec)
    if set(spec) != {"question", "model"} or not all(
        isinstance(v, dict) for v in spec.values()
    ):
        raise ValueError("Expected an Ask question and model")
    question, model = spec["question"], spec["model"]
    if not all(
        isinstance(model.get(k), str) and model[k]
        for k in ("model", "inference_service")
    ) or not isinstance(model.get("parameters"), dict):
        raise ValueError("Invalid Ask model")
    if (
        question.get("question_type") in ("functional", "compute", "random")
        or "thinking_model" in question
    ):
        raise ValueError("Ask requires a single model-answered question")
    try:
        q = QuestionBase.from_dict(deepcopy(question))
    except Exception as exc:
        raise ValueError(f"Invalid Ask question: {exc}") from exc
    missing = q.parameters - scenario.keys() - {"scenario"}
    if missing:
        raise ValueError(f"Missing Ask scenario inputs: {sorted(missing)}")


class Decisions(ExitStack):
    """One lazy, local EDSL runner per simulation, or strict offline playback."""

    def __init__(self, replay=None, cache=False):
        super().__init__()
        if cache is True:
            from edsl import Cache

            cache = Cache()
        self.cache = cache
        self.runner = None
        self.rows = []
        self.replay = None if replay is None else iter(replay.rows.get("decisions", []))

    def _infer(self, spec, scenario):
        from edsl import Scenario
        from edsl.runner import Runner
        from edsl.language_models import LanguageModel
        from edsl.questions.question_base import QuestionBase

        if self.runner is None:
            self.runner = self.enter_context(Runner())
        q = QuestionBase.from_dict(deepcopy(spec["question"]))
        model = LanguageModel.from_dict(deepcopy(spec["model"]))
        if (
            model.model != spec["model"]["model"]
            or model._inference_service_ != spec["model"]["inference_service"]
        ):
            raise ValueError("Could not restore the requested Ask model")
        job = q.by(model).by(Scenario(deepcopy(scenario)))
        # Runner creates a temporary event loop in synchronous programs.
        # Release that loop's HTTP client before the next submission. A running
        # notebook loop owns its own clients and can keep reusing them.
        try:
            asyncio.get_running_loop()
            close = None
        except RuntimeError:
            from edsl.inference_services.inference_service_registry import (
                InferenceServiceRegistry,
            )

            service = InferenceServiceRegistry().get_service_class(
                spec["model"]["inference_service"]
            )
            close = getattr(service, "close_async_clients", None)
        handle = self.runner.submit(job, cache=self.cache, stop_on_exception=True)
        try:
            result = handle.results()
        finally:
            if close is not None:
                asyncio.run(close())
        if result.has_unfixed_exceptions or len(result) != 1:
            raise ValueError("Expected one successful EDSL interview")
        answer = result[0].answer[q.question_name]
        if answer is None:
            raise ValueError("EDSL returned no answer")
        validate_data(answer)
        return answer

    def ask(self, *, spec, scenario, run_id, seed, round, step, machine, index):
        fingerprint = hashlib.sha256(
            json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        scenario = json.loads(json.dumps(scenario, allow_nan=False))
        row = dict(
            run_id=run_id,
            seed=seed,
            round=round,
            step=step,
            machine=machine,
            index=index,
            question=spec["question"]["question_name"],
            model=spec["model"]["model"],
            service=spec["model"]["inference_service"],
            spec_hash=fingerprint,
            scenario=scenario,
        )
        where = f"Ask {row['question']} at run {run_id} round {round} step {step} {machine}[{index}]"
        if self.replay is not None:
            recorded = next(self.replay, None)
            if (
                recorded is None
                or "answer" not in recorded
                or {k: v for k, v in recorded.items() if k != "answer"} != row
            ):
                raise ValueError(f"{where}: decision replay mismatch")
            answer = deepcopy(recorded["answer"])
            validate_data(answer)
        else:
            try:
                answer = self._infer(spec, scenario)
            except Exception as exc:
                raise RuntimeError(f"{where}: {exc}") from exc
        self.rows.append({**row, "answer": answer})
        return answer

    def finish(self, rows):
        if self.replay is not None and next(self.replay, None) is not None:
            raise ValueError("Unused replay decisions")
        if self.rows:
            rows["decisions"] = self.rows
        return rows
