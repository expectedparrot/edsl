"""Owner-side transport for Coopr experiments. Never executes experiment code."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import requests


class HostedError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def identifier(value):
    return str(UUID(str(value)))


class HostedClient:
    def __init__(self, url=None):
        from edsl.coop import Coop

        coop = Coop(url=url, interactive=False)
        self.url = coop.api_url.rstrip("/")
        parsed = urlsplit(self.url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError(
                "Use a Coopr origin without a path, credentials, query or fragment"
            )
        if not coop.has_api_key:
            raise HostedError("An Expected Parrot owner API key is required", 401)
        self._headers = coop.headers

    def request(self, method, path, payload=None, *, read_timeout=30):
        try:
            response = requests.request(
                method,
                self.url + "/api/v0/" + path,
                headers=self._headers,
                json=payload,
                timeout=(30, read_timeout),
                allow_redirects=False,
            )
        except requests.RequestException:
            raise HostedError(
                "Coopr request did not complete; retry with the same saved request"
            ) from None
        if response.status_code != 200:
            raise HostedError(
                f"Coopr experiment request failed (HTTP {response.status_code})",
                response.status_code,
            )
        try:
            value = response.json()
        except ValueError:
            raise HostedError("Coopr returned an invalid JSON response") from None
        if not isinstance(value, dict):
            raise HostedError("Coopr returned an invalid experiment response")
        return value

    def publish(self, definition, presentation=None):
        return self.request(
            "POST",
            "experiments",
            {"definition": definition, "presentation": presentation},
        )

    def validate(self, definition, presentation=None, *, practice_deployment_id=None):
        body = {"definition": definition, "presentation": presentation}
        if practice_deployment_id is not None:
            body["practice_deployment_id"] = identifier(practice_deployment_id)
        report = self.request("POST", "experiments/validate", body)
        if (
            report.get("type") != "hosted_experiment_validation"
            or report.get("version") != 1
            or type(report.get("valid")) is not bool
            or not isinstance(report.get("errors"), list)
            or any(not isinstance(error, str) for error in report["errors"])
            or bool(report["errors"]) == report["valid"]
            or not isinstance(report.get("limits"), dict)
            or any(
                type(report["limits"].get(key)) is not int or report["limits"][key] <= 0
                for key in ("participants", "steps", "work_items_upper_bound")
            )
            or (report.get("counts") is None and report["valid"])
            or (
                report.get("counts") is not None
                and (
                    not isinstance(report["counts"], dict)
                    or any(
                        type(report["counts"].get(key)) is not int
                        or report["counts"][key] < 0
                        for key in ("participants", "steps", "work_items_upper_bound")
                    )
                )
            )
        ):
            raise HostedError("Coopr returned an invalid validation report")
        if practice_deployment_id is not None and report["valid"]:
            admission = report.get("admission")
            if (
                not isinstance(admission, dict)
                or admission.get("policy") != "all_humans_complete_practice"
                or admission.get("practice_deployment_id")
                != identifier(practice_deployment_id)
                or any(
                    type(admission.get(key)) is not int or admission[key] <= 0
                    for key in (
                        "practice_runs",
                        "participants_per_practice",
                        "steps_per_practice",
                        "items_per_practice",
                        "total_practice_items",
                        "practice_item_limit",
                    )
                )
                or admission["total_practice_items"]
                != admission["practice_runs"] * admission["items_per_practice"]
                or admission["total_practice_items"] > admission["practice_item_limit"]
            ):
                raise HostedError("Coopr returned an invalid practice admission report")
        return report

    def launch(self, deployment_id, run_id, *, practice_deployment_id=None):
        body = {"run_id": identifier(run_id)}
        if practice_deployment_id is not None:
            body["practice_deployment_id"] = identifier(practice_deployment_id)
        return self.request(
            "POST",
            f"experiments/{identifier(deployment_id)}/runs",
            body,
            # Creating up to 32 durable tutorial runs is one atomic transaction.
            # Keep connection establishment bounded while allowing it to commit.
            read_timeout=120 if practice_deployment_id is not None else 30,
        )

    def status(self, run_id, export=False):
        return self.request(
            "GET",
            f"experiment-runs/{identifier(run_id)}" + ("/export" if export else ""),
        )

    def claim(self, run_id, claim_id):
        return self.request(
            "POST",
            f"experiment-runs/{identifier(run_id)}/worker/claim",
            {"claim_id": identifier(claim_id)},
        )

    def links(self, run_id):
        """List human seats and versions, without returning capabilities."""
        snapshot = self.request("GET", f"experiment-runs/{identifier(run_id)}/monitor")
        return {
            "id": identifier(run_id),
            "participants": [
                {"participant": person["name"], "generation": person["link_generation"]}
                for person in snapshot["participants"]
                if person["executor"]["kind"] == "human"
            ],
        }

    def replace_link(self, run_id, request):
        return self.request(
            "POST", f"experiment-runs/{identifier(run_id)}/participant-links", request
        )

    def jobs(self, run_id, *, page=1, page_size=25):
        if (
            type(page) is not int
            or page < 1
            or type(page_size) is not int
            or not 1 <= page_size <= 100
        ):
            raise ValueError("Use page >= 1 and page_size between 1 and 100")
        return self.request(
            "GET",
            f"experiment-runs/{identifier(run_id)}/jobs?page={page}&page_size={page_size}",
        )

    def intervene(self, run_id, request):
        return self.request(
            "POST", f"experiment-runs/{identifier(run_id)}/interventions", request
        )

    def automate(self, run_id, request):
        return self.request(
            "POST", f"experiment-runs/{identifier(run_id)}/automation", request
        )

    def heartbeat(self, run_id, execution_id):
        return self.request(
            "POST",
            f"experiment-runs/{identifier(run_id)}/worker/{identifier(execution_id)}/heartbeat",
        )

    def settle(self, run_id, execution_id, response):
        return self.request(
            "POST",
            f"experiment-runs/{identifier(run_id)}/worker/{identifier(execution_id)}/settle",
            response,
        )


def write_json(path, data):
    from edsl.cli_shared import private_output

    with private_output(path) as temporary:
        temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def read_claim(path, client):
    value = json.loads(Path(path).read_text())
    if (
        value.get("type") != "hosted_experiment_claim"
        or value.get("version") != 1
        or value.get("server") != client.url
    ):
        raise ValueError(
            "Claim belongs to a different server or has an unsupported format"
        )
    identifier(value["run_id"])
    identifier(value["claim_id"])
    return value


def job_for(execution):
    from edsl import Agent, Model, Survey

    request = execution["request"]
    options = request["executor"]["options"]
    if request["executor"]["kind"] != "llm":
        raise ValueError("Expected an LLM executor")
    model = Model(
        options["model"],
        service_name=options["service"],
        **options.get("parameters", {}),
    )
    return (
        Survey.from_dict(request["survey"])
        .by(Agent.from_dict(request["agent"]))
        .by(model)
    )


def settlement_for(execution, results):
    """Check the saved interview against the claimed job; preserve prompt evidence.

    This verifies structural provenance, not that a provider authored the result.
    Owner workers are trusted submitters, as recorded by the server export.
    """
    from edsl import Agent, Survey
    from edsl.workflows.live import validate_answers

    request = execution["request"]
    survey = Survey.from_dict(request["survey"])
    if len(results) != 1 or results.survey.to_dict() != survey.to_dict():
        raise ValueError("Results must contain exactly the claimed survey interview")
    row = results[0]
    if row.agent.to_dict() != Agent.from_dict(request["agent"]).to_dict():
        raise ValueError("Results participant differs from the claimed participant")
    options = request["executor"]["options"]
    model = row.model.to_dict()
    if (
        model["model"] != options["model"]
        or model["inference_service"] != options["service"]
        or any(
            model["parameters"].get(k) != v
            for k, v in options.get("parameters", {}).items()
        )
    ):
        raise ValueError("Results model differs from the claimed executor")
    answers = validate_answers(survey, dict(row.answer))
    calls = []
    for name in survey.question_names:
        prompts = row["prompt"]
        raw = row["raw_model_response"]
        system, user, response_key = (
            f"{name}_system_prompt",
            f"{name}_user_prompt",
            f"{name}_raw_model_response",
        )
        if system not in prompts or user not in prompts or response_key not in raw:
            raise ValueError(f"Results are missing prompt/response evidence for {name}")
        calls.append(
            {
                "question": name,
                "system_prompt": str(prompts[system]),
                "user_prompt": str(prompts[user]),
                "response": json.dumps(raw[response_key], allow_nan=False),
            }
        )
    return {
        "outcome": "succeeded",
        "answers": answers,
        "error_kind": None,
        "evidence": {
            "source": (
                "scripted_test" if options["service"] == "test" else "owner_worker"
            ),
            "calls": calls,
        },
    }
