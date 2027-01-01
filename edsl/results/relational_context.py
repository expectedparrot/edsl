"""Study-scoped dimensions and recorded execution evidence for Results databases."""

import json
from collections.abc import Mapping

from ..language_models.response_metadata import response_metadata
from .cost_reconciliation import _known_usd


def _json(value):
    if value is None:
        return None
    if isinstance(value, Mapping):
        value = dict(value)
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)


def _text(value):
    return value if isinstance(value, str) else _json(value)


_DIMENSIONS = {
    "result_sets": """result_set_id VARCHAR PRIMARY KEY, interview_count BIGINT,
                      source_name VARCHAR, job_uuid VARCHAR""",
    "agents": """agent_id BIGINT PRIMARY KEY, result_set_id VARCHAR REFERENCES result_sets(result_set_id),
                 agent_index BIGINT, name VARCHAR, instruction VARCHAR""",
    "agent_traits": """agent_id BIGINT REFERENCES agents(agent_id), trait VARCHAR,
                       value VARCHAR, value_json VARCHAR, PRIMARY KEY(agent_id, trait)""",
    "scenarios": """scenario_id BIGINT PRIMARY KEY, result_set_id VARCHAR REFERENCES result_sets(result_set_id),
                    scenario_index BIGINT, data_json VARCHAR""",
    "scenario_fields": """scenario_id BIGINT REFERENCES scenarios(scenario_id), field VARCHAR,
                         value VARCHAR, value_json VARCHAR, PRIMARY KEY(scenario_id, field)""",
    "models": """model_id BIGINT PRIMARY KEY, result_set_id VARCHAR REFERENCES result_sets(result_set_id),
                 model_index BIGINT, model VARCHAR, inference_service VARCHAR, parameters_json VARCHAR""",
    "model_parameters": """model_id BIGINT REFERENCES models(model_id), parameter VARCHAR,
                           value VARCHAR, value_json VARCHAR, PRIMARY KEY(model_id, parameter)""",
}


def write_tables(db, definitions, rows, counts):
    for name, schema in definitions.items():
        db.execute(f"CREATE TABLE {name} ({schema})")
        records = rows[name]
        if records:
            params = ", ".join("?" for _ in records[0])
            db.executemany(f"INSERT INTO {name} VALUES ({params})", records)
        counts[name] = len(records)


class Dimensions:
    """Assign global IDs without equating indices or respondents across runs."""

    def __init__(self):
        self.tables = {key: [] for key in _DIMENSIONS}
        self.ids = {}

    def add_set(self, key, results, interview_count, full):
        self.tables["result_sets"].append(
            (
                key,
                interview_count,
                results.name if full else None,
                getattr(results, "_job_uuid", None) if full else None,
            )
        )

    def _register(self, table, attributes, key, index, identity, data, *details):
        # Indices persist in saved Results. Without them object identity is
        # stronger evidence than a matching name or a matching set of traits.
        source = id(identity) if table == "agents" and index is None else index
        signature = (table, key, source, index, _json(data), details)
        if signature not in self.ids:
            number = len(self.tables[table]) + 1
            self.ids[signature] = number
            self.tables[table].append((number, key, index, *details))
            self.tables[attributes].extend(
                (number, str(k), _text(v), _json(v)) for k, v in data.items()
            )
        return self.ids[signature]

    def model(self, key, model, index=None):
        return self._register(
            "models",
            "model_parameters",
            key,
            index,
            model,
            model.parameters,
            model.model,
            model._inference_service_,
            _json(model.parameters),
        )

    def interview(self, key, row):
        indices = row.indices or {}
        agent, scenario = row.agent, row.scenario
        return {
            "agent_id": self._register(
                "agents",
                "agent_traits",
                key,
                indices.get("agent"),
                agent,
                agent.traits,
                agent.name,
                agent.instruction,
            ),
            "scenario_id": self._register(
                "scenarios",
                "scenario_fields",
                key,
                indices.get("scenario"),
                scenario,
                scenario,
                _json(scenario),
            ),
            "model_id": self.model(key, row.model, indices.get("model")),
        }

    def write(self, db, counts):
        write_tables(db, _DIMENSIONS, self.tables, counts)


_KEYS = """interview_id BIGINT REFERENCES interviews(_id),
           question_id BIGINT REFERENCES questions(question_id)"""
_EXECUTION = {
    "prompts": f"""{_KEYS}, system_prompt VARCHAR, user_prompt VARCHAR,
                   PRIMARY KEY(interview_id, question_id)""",
    "raw_responses": f"""{_KEYS}, raw_response_json VARCHAR, response_metadata_json VARCHAR,
                      generated_tokens VARCHAR, PRIMARY KEY(interview_id, question_id)""",
    "validations": f"""{_KEYS}, validated BOOLEAN, answer_source VARCHAR, task_status VARCHAR,
                     comment VARCHAR, PRIMARY KEY(interview_id, question_id)""",
    "exceptions": f"""{_KEYS}, result_set_id VARCHAR REFERENCES result_sets(result_set_id),
                     question_name VARCHAR, source VARCHAR, stage VARCHAR, code VARCHAR,
                     message VARCHAR, fixed BOOLEAN, history_index BIGINT""",
    "inference_usage": f"""{_KEYS}, model_id BIGINT REFERENCES models(model_id),
                         input_tokens BIGINT, output_tokens BIGINT, thinking_tokens BIGINT,
                         cost_usd DOUBLE, cache_status VARCHAR, provider_calls_attempted BIGINT,
                         retry_count BIGINT, PRIMARY KEY(interview_id, question_id)""",
}


def _count(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def _token_counts(raw, name, metadata):
    # Runner costs use separate output and thinking counts. Provider
    # completion_tokens already includes reasoning, even for Google after
    # response_metadata normalizes the provider's usage.
    def count(field, fallback):
        saved = _count(raw.get(f"{name}_{field}"))
        return saved if saved is not None else _count(metadata.get(fallback))

    inputs = count("input_tokens", "input_tokens")
    thinking = count("thinking_tokens", "reasoning_tokens")
    output = count("output_tokens", "visible_output_tokens")
    if output is None:
        completion = _count(metadata.get("completion_tokens"))
        if completion is not None:
            output = _count(completion - (thinking or 0))
    return inputs, output, thinking


def _prompt(value):
    if isinstance(value, Mapping):
        value = value.get("text")
    return _text(getattr(value, "text", value))


def evidence_names(row):
    """Include failed tasks and missing answers that still have provider evidence."""
    names = dict.fromkeys(row.get("cache_used_dict") or {})
    for group, suffixes in (
        (
            "raw_model_response",
            (
                "_raw_model_response",
                "_response_metadata",
                "_cost",
                "_input_tokens",
                "_output_tokens",
                "_thinking_tokens",
            ),
        ),
        ("prompt", ("_user_prompt", "_system_prompt")),
        ("validated_dict", ("_validated", "_answer_source")),
        ("generated_tokens", ("_generated_tokens",)),
        ("comments_dict", ("_comment",)),
    ):
        for key in row.get(group) or {}:
            for suffix in suffixes:
                if key.endswith(suffix):
                    names[key.removesuffix(suffix)] = None
                    break
    return names


class Execution:
    def __init__(self):
        self.tables = {key: [] for key in _EXECUTION}

    def question(self, ids, key, row, name, model_id):
        raw = row.get("raw_model_response") or {}
        reply = raw.get(f"{name}_raw_model_response")
        recorded = raw.get(f"{name}_response_metadata")
        metadata = response_metadata(reply)
        if isinstance(recorded, Mapping):
            metadata.update(recorded)
        prompts = row.get("prompt") or {}
        system = _prompt(prompts.get(f"{name}_system_prompt"))
        user = _prompt(prompts.get(f"{name}_user_prompt"))
        if system is not None or user is not None:
            self.tables["prompts"].append((*ids, system, user))
        tokens = (row.get("generated_tokens") or {}).get(f"{name}_generated_tokens")
        if (
            f"{name}_raw_model_response" in raw
            or recorded is not None
            or tokens is not None
        ):
            self.tables["raw_responses"].append(
                (*ids, _json(reply), _json(recorded), _text(tokens))
            )

        status = metadata.get("task_status")
        validation = row.get("validated_dict") or {}
        valid = validation.get(f"{name}_validated")
        source = validation.get(f"{name}_answer_source")
        comment = (row.get("comments_dict") or {}).get(f"{name}_comment")
        if any(v is not None for v in (valid, source, status, comment)):
            self.tables["validations"].append(
                (
                    *ids,
                    valid if type(valid) is bool else None,
                    _text(source),
                    status,
                    _text(comment),
                )
            )
        failure = metadata.get("failure") or {}
        origin = "response_metadata"
        if not failure and metadata.get("provider_error"):
            error = reply.get("error") if isinstance(reply, Mapping) else None
            failure = error or {"code": "provider_error"}
            if error:
                origin = "raw_model_response"
        if not isinstance(failure, Mapping):
            failure = {"message": _text(failure)}
        if failure:
            self.tables["exceptions"].append(
                (
                    *ids,
                    key,
                    name,
                    origin,
                    _text(failure.get("stage")),
                    _text(failure.get("code")),
                    _text(failure.get("message")),
                    None,
                    None,
                )
            )

        flag = (row.get("cache_used_dict") or {}).get(name)
        calls = _count(metadata.get("provider_calls_attempted"))
        if flag == "Not Applicable" or reply == "Not Applicable":
            return
        cost = raw.get(f"{name}_cost")
        usage = _token_counts(raw, name, metadata)
        # Direct and functional answers carry zero-valued billing placeholders.
        # Keep cache hits, real replies and positive usage or price evidence.
        if (
            calls == 0
            and flag is not True
            and reply is None
            and not any(usage)
            and not (_known_usd(cost) and cost > 0)
        ):
            return
        if not (
            calls
            or reply is not None
            or type(flag) is bool
            or cost is not None
            or any(v is not None for v in usage)
        ):
            return
        cache_status = (
            "cached" if flag is True else "fresh" if flag is False else "unknown"
        )
        retries = _count(metadata.get("retry_count", failure.get("retry_count")))
        self.tables["inference_usage"].append(
            (
                *ids,
                model_id,
                *usage,
                cost if _known_usd(cost) else None,
                cache_status,
                calls,
                retries,
            )
        )

    def history(self, key, results):
        # TaskHistory may retain failures only. Its ordinal is not a Result ID.
        for index, interview in enumerate(results.task_history.total_interviews):
            exceptions = interview.exceptions
            for name, entries in exceptions.items():
                for entry in entries:
                    exc = entry.exception
                    self.tables["exceptions"].append(
                        (
                            None,
                            None,
                            key,
                            name,
                            "task_history",
                            None,
                            type(exc).__name__,
                            str(exc),
                            name in exceptions.fixed,
                            index,
                        )
                    )

    def write(self, db, counts):
        write_tables(db, _EXECUTION, self.tables, counts)
        db.execute(
            """CREATE VIEW inference_calls AS
            SELECT u.*, q.result_set_id, q.question_name, q.question_type,
                   m.model, m.inference_service, v.validated, v.task_status
            FROM inference_usage u JOIN questions q USING (question_id)
            JOIN models m ON m.model_id = u.model_id
            LEFT JOIN validations v ON v.interview_id=u.interview_id AND v.question_id=u.question_id
        """
        )
