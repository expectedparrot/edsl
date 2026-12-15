"""Compile the supported EDSL subset into data for a self-contained browser runtime."""

import ast
import base64
import gzip
import hashlib
import json
import math
import re
from html.parser import HTMLParser
from pathlib import Path
from uuid import uuid4

from edsl.cli_shared import private_output

ASSETS = Path(__file__).parent
from .answer_schema import choice_texts, contracts
from .snapshot_schema import check_snapshot

TYPE_FIELDS = {
    "free_text": (),
    "multiple_choice": (),
    "checkbox": (),
    "numerical": (),
    "yes_no": (),
    "likert_five": (),
    "linear_scale": ("option_labels",),
    "edit": ("text_to_edit",),
    "email": (),
    "url": (),
    "survey_message": (),
    "date": ("min_date", "max_date"),
    "date_time": ("min_datetime", "max_datetime"),
    "numerical_range": (),
    "list": ("max_list_items",),
    "dropdown": ("question_options_details", "top_k", "sample_indices"),
    "multiple_choice_with_other": ("other_option_text",),
    "checkbox_with_other": ("other_option_text",),
    "rank": ("num_selections", "use_code"),
    "top_k": ("use_code",),
    "demand": ("prices",),
    "budget": ("budget_sum",),
    "dict": ("answer_keys", "value_types", "value_descriptions"),
    "matrix": ("question_items", "option_labels"),
    "checkbox_matrix": ("question_items", "option_labels"),
    "distribution": ("bins", "tolerance", "bucket_size"),
}
SCALAR_TYPES = {
    "free_text",
    "multiple_choice",
    "numerical",
    "yes_no",
    "likert_five",
    "linear_scale",
    "edit",
    "email",
    "url",
    "date",
    "date_time",
    "multiple_choice_with_other",
}

FIELDS = {
    "question_name",
    "question_text",
    "question_type",
    "include_comment",
    "question_options",
    "min_value",
    "max_value",
    "min_selections",
    "max_selections",
}
PIPE = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\.answer\s*}}")
TAG = re.compile(r"{{|{%|{#")
MEDIA = re.compile(r"<\s*(?:img|video|audio|iframe|object|embed)\b|!\[[^\]]*\]\(", re.I)
MAX_SAFE = 2**53 - 1
# The interview contract shared by the page, its archives and the importer.
RUNTIME_VERSION = 1


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def safe_number(value):
    return (
        type(value) in (float, int) and abs(value) <= MAX_SAFE and math.isfinite(value)
    )


def _check_definition(data):
    """Reject unsupported features before reconstructing anything from HTML."""
    issues = []
    for field in sorted(
        set(data)
        - {
            "questions",
            "name",
            "rule_collection",
            "memory_plan",
            "question_groups",
            "questions_to_randomize",
            "question_order",
        }
    ):
        issues.append(
            f"{field}: this survey setting requires an unsupported execution policy."
        )
    if data.get("memory_plan", {}).get("data"):
        issues.append(
            "memory_plan: use explicit answer piping for respondent-visible context."
        )
    if data.get("question_groups"):
        issues.append(
            "question_groups: grouped pages require a different navigation policy."
        )
    order = data.get("question_order") or {}
    unknown = sorted(set(order) - {"version", "blocks", "memory"})
    for field in unknown:
        issues.append(
            f"question_order.{field}: the offline runtime cannot reproduce this setting."
        )
    # The runtime shuffles the questions inside every block it is given.
    if not unknown and any(b.get("method") != "permute" for b in order.get("blocks", [])):
        issues.append("question_order: only shuffling within a block is supported.")
    for q in data["questions"]:
        if q.get("edsl_class_name") == "Instruction" and set(q) <= {
            "edsl_class_name",
            "name",
            "text",
            "preamble",
        }:
            continue
        if q.keys() == {"keep", "drop"}:
            continue
        name = q.get("question_name", "unnamed item")
        kind = q.get("question_type")
        if kind not in TYPE_FIELDS:
            issues.append(f"{name}: {kind} has no offline input control.")
            continue
        allowed = FIELDS.union(TYPE_FIELDS[kind])
        if q.get("permissive") is False:
            allowed.add("permissive")
        for key in sorted(set(q) - allowed):
            issues.append(
                f"{name}.{key}: the offline runtime cannot reproduce this setting."
            )
        if TAG.search(name):
            issues.append(
                f"{name}: dynamic question names require rendering before export."
            )
        if name in {"__proto__", "prototype", "constructor"}:
            issues.append(f"{name}: reserved offline field name.")
        if "question_options" in q:
            opts = q.get("question_options")
            if (
                not isinstance(opts, list)
                or not opts
                or not all(
                    isinstance(v, str)
                    and not TAG.search(v)
                    and not MEDIA.search(v)
                    or safe_number(v)
                    for v in opts
                )
                or len(set(opts)) != len(opts)
            ):
                issues.append(
                    f"{name}: choices must be distinct, fixed strings or numbers."
                )
            elif len(set(choice_texts(opts))) != len(opts):
                issues.append(f"{name}: choices must have distinct respondent labels.")
        for field in ("answer_keys", "question_items", "question_options_details"):
            if field in q and not (
                isinstance(q[field], list)
                and all(
                    isinstance(v, str) and not TAG.search(v) and not MEDIA.search(v)
                    for v in q[field]
                )
            ):
                issues.append(
                    f"{name}.{field}: the offline respondent needs fixed text values."
                )
        for field in ("text_to_edit", "other_option_text"):
            if field in q and TAG.search(q[field]):
                issues.append(f"{name}.{field}: dynamic content is unsupported here.")
        keys = [*q.get("answer_keys", []), *q.get("question_items", [])]
        if kind in {"budget", "rank", "distribution", "dict"}:
            keys.extend(q.get("question_options", []))
        if any(k in ("__proto__", "constructor", "prototype") for k in keys):
            issues.append(f"{name}: reserved object field in response keys.")
        if kind in {
            "rank",
            "top_k",
            "budget",
            "checkbox_with_other",
            "multiple_choice_with_other",
            "dropdown",
        } and any(not isinstance(v, str) for v in q.get("question_options", [])):
            issues.append(f"{name}: this respondent control requires text options.")
        if "option_labels" in q and not isinstance(q["option_labels"], dict):
            issues.append(f"{name}: option labels must be a fixed mapping.")
        for key in ("min_value", "max_value"):
            if key in q and not safe_number(q[key]):
                issues.append(
                    f"{name}.{key}: bound exceeds the portable numeric range."
                )
    if issues:
        raise ValueError("\n".join(issues))


def _condition(rule, questions):
    expression = rule.expression.strip()
    if expression in {"True", "False"}:
        return {"always": expression == "True"}
    match = re.fullmatch(
        PIPE.pattern + r"\s*(==|!=|<=|>=|<|>|not\s+in|in)\s*(.+)", expression
    )
    if match and match[1] in questions:
        key, op, raw = match.groups()
        try:
            expected = None if TAG.search(raw) else ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            expected = None
        kind = questions[key]["question_type"]
        op = " ".join(op.split())
        if op in {"in", "not in"}:
            valid = isinstance(expected, (list, tuple)) and all(
                isinstance(v, str) or safe_number(v) for v in expected
            )
        elif op in {"==", "!="}:
            valid = isinstance(expected, str) or safe_number(expected)
        else:
            valid = kind == "numerical" and safe_number(expected)
        if valid and kind in SCALAR_TYPES:
            return {
                "key": key,
                "op": op,
                "value": list(expected) if isinstance(expected, tuple) else expected,
            }
    raise ValueError(
        f"Unsupported offline rule {expression!r}. Use a single prior-answer comparison or membership test."
    )


def compile_plan(survey):
    questions = {}
    names = survey.question_names
    if not names:
        raise ValueError("The survey needs at least one question.")
    blocks = [block["questions"] for block in survey.question_order["blocks"]]
    for i, q in enumerate(survey.questions):
        item = q.to_dict(add_edsl_version=False)
        instructions = [instr.text for instr in survey._relevant_instructions(q)]
        for wording in [q.question_text, *instructions]:
            refs = PIPE.findall(wording)
            if TAG.search(PIPE.sub("", wording)) or MEDIA.search(wording):
                raise ValueError(
                    f"{q.name}: wording requires unsupported templating or embedded media."
                )
            for ref in refs:
                if (
                    ref not in names[:i]
                    or survey.get(ref).question_type not in SCALAR_TYPES
                    or any(ref in block and q.name in block for block in blocks)
                ):
                    raise ValueError(
                        f"{q.name}: piping requires a preceding scalar answer ({ref})."
                    )
        if q.question_type == "distribution":
            from edsl.questions.distribution_intervals import parse_bins

            item.update(
                answer_keys=list(q.answer_keys),
                resolved_bins=q.resolved_bins,
                bin_bounds=None,
            )
            if q.resolved_bins:

                def finite(endpoint):
                    value = float(endpoint)
                    return value if math.isfinite(value) else None

                item["bin_bounds"] = [
                    {"lower": finite(b.lower), "upper": finite(b.upper)}
                    for b in parse_bins(list(q.resolved_bins))
                ]
        item["draft_schema"], item["answer_schema"] = contracts(item)
        questions[q.name] = {
            **item,
            "instructions": instructions,
            "before": [],
            "after": [],
        }
    from edsl.instructions import Instruction

    if isinstance(survey.recombined_questions_and_instructions()[-1], Instruction):
        raise ValueError(
            "Trailing instructions need a question on which the offline app can display them."
        )
    shuffles = survey.questions_to_randomize
    if any(
        name not in questions or "question_options" not in questions[name]
        for name in shuffles
    ):
        raise ValueError("An option shuffle must name a fixed-choice question.")
    if blocks and survey.rule_collection.non_default_rules:
        raise ValueError(
            "Combining branching with randomized question order is unsupported."
        )
    # Before-rules use authored order. After-rules choose the highest matching
    # priority, retaining authored order for ties.
    for i, name in enumerate(names):
        rules = survey.rule_collection.applicable_rules(i)
        default = [r for r in rules if r.priority == -1]
        if (
            len(default) != 1
            or default[0].expression != "True"
            or default[0].next_q != i + 1
        ):
            raise ValueError(f"{name}: expected a sequential EDSL default rule.")
        before = survey.rule_collection.applicable_rules(i, before_rule=True)
        after = sorted(
            (r for r in rules if r.priority != -1), key=lambda r: -r.priority
        )
        for phase, selected in (("before", before), ("after", after)):
            for rule in selected:
                target = rule.next_q
                condition = _condition(rule, questions)
                if condition.get("key") not in (None, *names[: i + (phase == "after")]):
                    raise ValueError(f"{name}: rule references an unavailable answer.")
                questions[name][phase].append(
                    {
                        "condition": condition,
                        "target": (
                            names[target]
                            if isinstance(target, int) and target < len(names)
                            else None
                        ),
                    }
                )
    return {
        "names": names,
        "questions": questions,
        "blocks": blocks,
        "shuffle": shuffles,
    }


def snapshot(survey, *, survey_id=None, title=None):
    definition = survey.to_dict(add_edsl_version=False)
    _check_definition(definition)
    plan = compile_plan(survey)
    for question in plan["questions"].values():
        options = question.get("question_options", [])
        # JSON numbers lose the distinction between authored 1 and 1.0 in JS.
        if any(isinstance(value, float) for value in options):
            question["choice_texts"] = choice_texts(options)
    # JSON object keys (in particular numeric scale labels) are strings on disk.
    definition, plan = json.loads(json.dumps([definition, plan], allow_nan=False))
    # Tie compatibility to the interview contract as well as authored content.
    version = digest(
        {"runtime_version": RUNTIME_VERSION, "definition": definition, "plan": plan}
    )
    if survey.git.worktree_path:
        worktree = Path(survey.git.worktree_path)
        manifest = json.loads((worktree / "manifest.json").read_text(encoding="utf-8"))
        linked_id = manifest.get("object_uuid")
        if not linked_id and (worktree / "coop_info.json").exists():
            linked_id = json.loads(
                (worktree / "coop_info.json").read_text(encoding="utf-8")
            ).get("uuid")
        if linked_id and survey_id is not None and linked_id != survey_id:
            raise ValueError(
                "The requested survey ID differs from the package's original UUID."
            )
        survey_id = linked_id or survey_id
    survey_id = survey_id if survey_id is not None else str(uuid4())
    if not isinstance(survey_id, str) or not survey_id.strip():
        raise ValueError("Supply a nonblank survey ID.")
    spec = {
        "format": "edsl.offline-survey",
        "runtime_version": RUNTIME_VERSION,
        "survey_id": survey_id,
        "survey_version": version,
        "title": title or survey.name or "Offline survey",
        "definition": definition,
        "plan": plan,
    }
    check_snapshot(spec)
    return spec


def export_html(survey, filename, *, sync=False, **kwargs):
    # sync isn't offered to users yet: Coopr has no endpoint to grant uploads.
    spec = snapshot(survey, **kwargs)
    from .renderer import load_renderer

    renderer_assets = load_renderer()
    endpoint, token = "", ""
    if sync:
        from .pairing import pair_snapshot

        endpoint, token = pair_snapshot(spec)
    with private_output(filename) as path:
        path.write_text(
            render_html(
                spec, renderer_assets=renderer_assets, endpoint=endpoint, token=token
            ),
            encoding="utf-8",
        )
    return {key: spec[key] for key in ("survey_id", "survey_version", "title")}


def render_html(spec, *, renderer_assets, endpoint="", token="", hosted=False):
    """Build the page from a server-compiled snapshot and trusted renderer assets."""
    from .archive import Archive

    payload = json.dumps(spec, ensure_ascii=True, allow_nan=False).replace(
        "<", r"\u003c"
    )
    template = (ASSETS / "app.html").read_text(encoding="utf-8")
    if hosted:
        template = template.replace(
            "default-src 'none';", "default-src 'none'; worker-src 'self';"
        )
        template = template.replace(
            "HOSTED_PREPARATION",
            '<p id="offline-readiness" role="status">Preparing this phone for offline use…</p><button id="prepare-again" hidden>Retry offline preparation</button>'
            '<p id="storage-note" hidden>This browser may clear saved interviews if the phone runs low on space. Sync whenever you have a connection.</p>',
        )
        # The hosted workflow uses the same URL to return to the instrument.
        template = template.replace("reopen this file", "reopen this fieldworker link")
        start = template.index('<details id="import-guide">')
        template = (
            template[:start]
            + template[template.index("</details>", start) + len("</details>") :]
        )
        template = template.replace(
            "/* HOSTED_RUNTIME */",
            (ASSETS / "app.hosted.js").read_text(encoding="utf-8"),
        )
    else:
        template = template.replace("HOSTED_PREPARATION", "")
    template = (
        template.replace(
            "connect-src SYNC_ENDPOINT",
            "connect-src " + ("'self'" if hosted else endpoint or "'none'"),
        )
        .replace("SYNC_ENDPOINT", endpoint)
        .replace(
            "EP_LOGO_DATA",
            base64.b64encode(
                (ASSETS.parent / "assets/expected_parrot_logo.png").read_bytes()
            ).decode(),
        )
    )
    template = template.replace(
        "/* SYNC_RUNTIME */", (ASSETS / "app.sync.js").read_text(encoding="utf-8")
    )
    html = template.replace(
        "/* OFFLINE_RUNTIME */", (ASSETS / "app.js").read_text(encoding="utf-8")
    )
    renderer = gzip.decompress(renderer_assets["app.respond.js.gz"]).decode()
    styles = gzip.decompress(renderer_assets["app.respond.css.gz"]).decode()
    font = base64.b64encode(renderer_assets["app.jakarta.ttf"]).decode()
    license_text = renderer_assets["app.jakarta.LICENSE"].decode("utf-8")
    styles += (
        f"/* {license_text} */\n@font-face{{font-family:'Plus Jakarta Sans';font-weight:200 800;"
        f"src:url(data:font/ttf;base64,{font}) format('truetype')}}"
    )
    html = html.replace("/* RESPONDENT_STYLES */", styles)
    html = html.replace(
        "/* RESPONDENT_RUNTIME */",
        re.sub(r"</script", r"<\\/script", renderer, flags=re.I),
    )
    html = html.replace("ARCHIVE_SCHEMA", json.dumps(Archive.model_json_schema()))
    before, after = html.split("OFFLINE_SNAPSHOT")
    return before.replace("SYNC_UPLOAD_TOKEN", token, 1) + payload + after


class _SnapshotParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.payloads = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.active = (
            tag == "script"
            and attributes.get("id") == "edsl-survey"
            and attributes.get("type") == "application/json"
        )

    def handle_data(self, data):
        if self.active:
            self.payloads.append(data)

    def handle_endtag(self, tag):
        self.active = False


def read_html(path):
    parser = _SnapshotParser()
    parser.feed(Path(path).read_text(encoding="utf-8"))
    parser.close()
    if len(parser.payloads) != 1:
        raise ValueError("Expected one embedded EDSL offline survey snapshot.")
    return validate_snapshot(json.loads(parser.payloads[0]))


def validate_snapshot(spec):
    """Recompile a received snapshot before trusting its plan or version."""
    from edsl.surveys import Survey

    check_snapshot(spec)
    _check_definition(spec["definition"])
    survey = Survey.from_dict(spec["definition"])
    checked = snapshot(survey, survey_id=spec["survey_id"], title=spec["title"])
    if checked != spec:
        raise ValueError(
            "The embedded survey definition, execution plan or version does not match."
        )
    return survey, checked
