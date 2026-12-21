"""Translate branching and automatic screen-out quotas into ordinary survey state steps."""

from dataclasses import dataclass

from ...questions import QuestionCompute
from ...sharedstate import SharedState, SharedStateMap, completion_quota, current
from ...sharedstate.completion_quota import quota_answer_template
from .logic import boolean_expression, question_exposure
from .questions import make_name
from .treatment import (
    _SYSTEM_FIELDS,
    initial_literals,
    known_field_writers,
    matching_field_values,
)


def _definitions(
    elements, action_type, *, include_branch_counters=False, allow_cross=False, include_block_counters=False,
):
    """Accept independent counters only. A group's multiple-match rule matters."""
    counters, groups = {}, []
    extras = {
        "EndCurrentSurvey": {"EndSurveyOptions", "OverQuotaAction"},
        "ForBranching": {"EndSurveyOptions", "OverQuotaAction"},
        "DontDisplaySurvey": {"EndSurveyOptions", "OverQuotaAction", "ActionElement"},
        "DontDisplayQuestion": {"EndSurveyOptions", "OverQuotaAction", "ActionElement"},
    }.get(action_type, set())
    for element in elements:
        kind = element.get("Element")
        if kind in ("QT", "Quota", "Quotas"):
            return None
        if kind not in ("QG", "QO"):
            continue
        data = element.get("Payload")
        if not isinstance(data, dict):
            return None
        if kind == "QG":
            groups.append(data)
            continue
        key = data.get("ID")
        action_name = data.get("QuotaAction")
        branch_only = include_branch_counters and action_name == "ForBranching"
        hide_block = include_block_counters and action_name == "DontDisplayBlock"
        cross = (
            allow_cross and data.get("LogicType") == "Cross"
            and action_name in ("ForBranching", "EndCurrentSurvey")
        )
        if (
            not isinstance(key, str)
            or not key
            or key in counters
            or element.get("PrimaryAttribute") != key
            or data.keys()
            - extras
            - ({"CrossLogicDef"} if cross else set())
            - {
                "ID",
                "Name",
                "Occurrences",
                "Count",
                "Logic",
                "LogicType",
                "QuotaAction",
                "ActionInfo",
                "QuotaRealm",
                "QuotaSchedule",
            }
            or (not cross and data.get("LogicType") != "Simple")
            or (action_name != action_type and not branch_only and not hide_block)
            or data.get("QuotaRealm", "Survey") != "Survey"
            or data.get("QuotaSchedule") is not None
            or type(data.get("Occurrences")) is not int
            or data["Occurrences"] < 0
            or not isinstance(data.get("Logic"), list if cross else dict)
            or (cross and not isinstance(data.get("CrossLogicDef"), list))
        ):
            return None
        # A branch counter has no automatic ending. The editor may still
        # supply an inactive EndSurveyOptions object alongside ActionInfo.
        if action_name == "ForBranching" and (
            not isinstance(data.get("EndSurveyOptions", {}), dict)
            or data.get("OverQuotaAction") not in (None, "Record")
        ):
            return None
        action = data.get("ActionInfo")
        if action_name == "DontDisplayQuestion" or hide_block:
            target = data.get("ActionElement")
            field = "HideBlock" if hide_block else "HideQuestion"
            if (
                not isinstance(target, str) or not target
                or data.get("OverQuotaAction") not in (None, "Record")
                or not isinstance(data.get("EndSurveyOptions", {}), dict)
                or not isinstance(action, dict) or not isinstance(action.get("0"), dict)
            ):
                return None
            info = action["0"].get("0")
            if not isinstance(info, dict) or info.get(field) != target:
                return None
            info = {k: v for k, v in info.items() if k != field}
            action = {**action, "0": {**action["0"], "0": info}}
        elif action_type == "DontDisplayQuestion" and "ActionElement" in data:
            return None
        if action_name == "DontDisplaySurvey" and action:
            if not isinstance(action, dict) or not isinstance(action.get("0"), dict):
                return None
            info = action["0"].get("0")
            if not isinstance(info, dict) or info.get("ShowInactiveMessage", 0) not in (
                0,
                1,
            ):
                return None
            # Inactive message fields can persist after the checkbox is cleared.
            info = {
                k: v
                for k, v in info.items()
                if k
                not in (
                    "ShowInactiveMessage",
                    "InactiveMessage",
                    "InactiveMessageLibrary",
                )
            }
            action = {**action, "0": {**action["0"], "0": info}}
        if action and action != {
            "Type": "BooleanExpression",
            "0": {
                "Type": "If",
                "0": {
                    "ActionType": action_name,
                    "Type": "Expression",
                    "LogicType": "QuotaAction",
                },
            },
        }:
            return None
        counters[key] = data
    if groups:
        group = groups[0]
        if (
            len(groups) != 1
            or group.get("MultipleMatch") != "PlaceInAll"
            or group.keys()
            - {"ID", "Name", "Selected", "MultipleMatch", "Public", "Quotas"}
            or type(group.get("Public", False)) is not bool
            or not isinstance(group.get("Quotas"), list)
            or not all(isinstance(key, str) for key in group["Quotas"])
            or len(group["Quotas"]) != len(counters)
            or set(group["Quotas"]) != set(counters)
        ):
            return None
    return counters


def _endings(node):
    if node.type == "end_survey":
        yield node
    for child in node.children:
        yield from _endings(child)


def _before_any_match(compiler, counters, early):
    """Can every match first become true only after the last early exit?

    Include every sibling of an exit, even in another arm. Overestimating
    possible writes is safe here. Never infer an absent value from one
    realized order or the path followed by the first respondent.
    """
    root = compiler.execution_flow
    if not known_field_writers(root):
        return False
    cutoff = max(
        i
        for i, child in enumerate(root.children)
        if any(end.id in early for end in _endings(child))
    )
    earlier_questions = set()
    fields = {}
    for i, child in enumerate(root.children):
        pending = [child]
        while pending:
            step = pending.pop()
            pending.extend(step.children)
            if step.type in ("block", "standard") and i <= cutoff:
                block = compiler.blocks.get(step.block_id)
                if block is None:
                    return False
                earlier_questions.update(
                    e.question_id for e in block.elements if e.kind == "question"
                )
            if step.type == "embedded_data":
                literals = initial_literals(step) or {}
                for entry in step.raw.get("EmbeddedData") or []:
                    if not isinstance(entry, dict) or not isinstance(
                        entry.get("Field"), str
                    ):
                        return False
                    key = entry["Field"]
                    fields.setdefault(key.strip().casefold(), []).append(
                        (i, key, literals.get(key))
                    )

    def later(test):
        if test.get("Type") != "Expression":
            return None
        if test.get("LogicType") == "Question":
            if test.get("Operator") != "Displayed" or not question_exposure(
                test, compiler.questions
            ):
                return None
            qid = test["QuestionID"]
            if compiler.question_placements[qid] == 1 and qid not in earlier_questions:
                return "later"
            return None
        key = test.get("LeftOperand")
        if (
            test.get("LogicType") != "EmbeddedField"
            or not isinstance(key, str)
            or test.get("Operator") != "EqualTo"
            or not test.get("RightOperand")
            or key.casefold() in _SYSTEM_FIELDS
            or key.casefold().startswith("q_")
        ):
            return None
        writes = fields.get(key.casefold(), [])
        if not writes or any(k != key or v is None for _, k, v in writes):
            return None
        earlier = {v for i, _, v in writes if i <= cutoff} | {""}
        if matching_field_values(test, earlier) == set():
            return "later"
        return None

    # A mandatory late field rules out an entire conjunction, even when
    # some questions in it were already answered. Every alternative in a
    # disjunction needs its own proof. Unknown tests supply no evidence.
    def combine(op, values):
        return any(values) if op == "and" else all(values)

    return all(
        boolean_expression(data["Logic"], lambda term: bool(later(term)), combine)
        for data in counters.values()
    )


@dataclass
class QuotaPlan:
    definitions: dict
    final: object
    excluded: set
    handles: dict
    audit: dict
    finished: bool = False
    action_type = "ForBranching"
    include_branch_counters = False
    handles_early_exits = False
    terminal = None

    @classmethod
    def prepare(cls, compiler, *, counters=None):
        root = compiler.execution_flow
        if (
            not compiler.allocation_scope
            or compiler.scripted
            or root.type != "root"
            or not root.children
        ):
            return None
        if counters is None:
            counters = _definitions(
                compiler.source.metadata["qsf_misc_elements"],
                cls.action_type,
                include_branch_counters=cls.include_branch_counters,
            )
        if not counters:
            return None
        # Plans without early writes must prove that each earlier exit
        # either excludes counts or precedes any possible match.
        last = root.children[-1]
        final = last if last.type == "end_survey" else None
        excluded = set()
        nonmatching = set()
        for node in _endings(root):
            options = node.raw.get("Options") or {}
            if not isinstance(options, dict):
                return None
            if node is final:
                if options.get("CountQuotas") not in (None, "", "Yes"):
                    return None
            elif (
                options.get("CountQuotas") == "No"
                and node.raw.get("EndingType") == "Advanced"
            ):
                excluded.add(node.id)
            elif options.get("CountQuotas") not in (None, "", "Yes"):
                return None
            elif cls.action_type == "ForBranching" and not cls.handles_early_exits:
                nonmatching.add(node.id)
        if nonmatching and not _before_any_match(compiler, counters, nonmatching):
            return None
        # A dashboard is a sharing setting, independent of group matching.
        # Retain the source flag for review without publishing any counts.
        public_dashboard = any(
            e.get("Element") == "QG" and e["Payload"].get("Public")
            for e in compiler.source.metadata["qsf_misc_elements"]
        )
        handles, audit = {}, {}
        for key, data in counters.items():
            name = make_name("qsf_quota", key, compiler.names)
            states = SharedStateMap(
                SharedState(**{name: completion_quota(data["Occurrences"])})
            )
            handles[key] = getattr(states.by(compiler.allocation_scope), name)
            audit[key] = dict(
                quota_id=key,
                source_public_dashboard=public_dashboard,
                machine=name,
                limit=data["Occurrences"],
                initial_count=0,
                state_id=states.state_id,
                scope=compiler.allocation_scope,
                checks=[],
                excluded_endings=sorted(excluded),
                **({"nonmatching_endings": sorted(nonmatching)} if nonmatching else {}),
            )
            if "cross" in data:
                audit[key].update(data["cross"])
        return cls(counters, final, excluded, handles, audit)

    def branch(self, compiler, node, guard):
        # Freeze one observation per counter at this branch, even when its
        # predicate occurs twice. A later branch takes a fresh observation.
        reads = {}
        condition = self.condition(compiler, node, reads)
        if condition:
            self.install_reads(compiler, node, guard, reads)
        return condition

    def condition(self, compiler, node, reads):
        """Stage reads so all alternatives of one draw see each counter once."""

        def translate(test):
            if test.get("LogicType") != "Quota":
                return compiler.condition_test(test, flow_branch=True)
            return self.quota_test(compiler, test, reads)

        return boolean_expression(node.branch_logic, translate)

    def quota_key(self, test):
        key = test.get("QuotaID")
        if not isinstance(key, str):
            return None
        if test.get("QuotaType") == "Cross":
            sub = test.get("SubQuotaID")
            if isinstance(sub, str) and ":" not in key:
                name = f"{key}:{sub}"
                if self.definitions.get(name, {}).get("cross"):
                    return name
        elif (test.get("QuotaType", "Simple") == "Simple" and "SubQuotaID" not in test
              and not self.definitions.get(key, {}).get("cross")):
            return key
        return None

    def quota_test(self, compiler, test, reads):
        """Compile a validated quota predicate against a shared snapshot."""
        key, op = self.quota_key(test), test.get("Operator")
        if (
            test.get("Type") != "Expression"
            or not isinstance(key, str)
            or key not in self.handles
            or op not in ("QuotaMet", "QuotaNotMet")
            or test.get("LeftOperand") != f"qo://{test['QuotaID']}/{op}"
            or test.keys()
            - {
                "Type",
                "LogicType",
                "QuotaID",
                "QuotaType",
                "SubQuotaID",
                "Operator",
                "LeftOperand",
                "QuotaName",
                "Description",
                "Conjunction",
                "Conjuction",
            }
        ):
            return None
        if key not in reads:
            reads[key] = make_name("qsf_quota_check", key, compiler.names)
        value = "met" if op == "QuotaMet" else "open"
        # An enclosing branch can skip this read. Rule templates
        # render every operand before the boolean expression runs.
        name = reads[key]
        return "{{ " + name + ".answer if " + name + " else None }} == " + repr(value)

    def install_reads(self, compiler, node, guard, reads):
        for key, name in reads.items():
            self._gate(compiler, key, name, guard, record=False)
            self.audit[key]["checks"].append(dict(flow_id=node.id, question=name))

    def finish(self, compiler):
        self.finished = True
        # Never write if an excluded ending could fall through in the draft.
        exits = {e["flow_id"] for e in compiler.flow_endings}
        nonmatching = set(
            next(iter(self.audit.values())).get("nonmatching_endings", ())
        )
        if (self.excluded | nonmatching) - exits:
            compiler.report(
                compiler.source.id,
                "Quota",
                "resolve early endings before counting completions",
            )
            return
        children = compiler.execution_flow.children
        body = children[:-1] if self.final else children
        literals = (initial_literals(body[-1]) or {}) if body else {}

        def matches(test):
            if test.get("LogicType") == "EmbeddedField":
                # A final unguarded literal assignment supersedes earlier
                # branches, including assignments made only on excluded exits.
                key = test.get("LeftOperand")
                if (
                    test.get("Type") == "Expression"
                    and isinstance(key, str)
                    and key in literals
                    and test.get("Operator") == "EqualTo"
                    and isinstance(test.get("RightOperand"), str)
                    and not test.keys()
                    - {
                        "Type",
                        "LogicType",
                        "LeftOperand",
                        "Operator",
                        "RightOperand",
                        "Description",
                        "Conjunction",
                        "Conjuction",
                    }
                    and literals[key] == test["RightOperand"]
                ):
                    return "True"
            if test.get("LogicType") in ("Question", "EmbeddedField"):
                return compiler.condition_test(test, flow_branch=True)
            return None

        # A partially translated group must never count only its valid members.
        conditions = {}
        # A fallback arm can have a completion counter of its own without
        # ever gating admission. Never invent a quota check for that arm.
        has_reads = any(plan["checks"] for plan in self.audit.values())
        if not all(plan["checks"] for plan in self.audit.values()) and any(
            d.feature in ("BranchLogic", "Randomizer") for d in compiler.diagnostics
        ):
            compiler.report(
                compiler.source.id,
                "Quota",
                "resolve routing before treating a counter as record-only",
            )
            return
        for key, data in self.definitions.items():
            expr = boolean_expression(data["Logic"], matches)
            if not expr or not has_reads:
                compiler.report(
                    key,
                    "Quota",
                    "unresolved completion condition or missing quota branch",
                )
                return
            conditions[key] = expr
        for key, expr in conditions.items():
            name = make_name("qsf_quota_record", key, compiler.names)
            guard = None if expr == "True" else f"not ({expr})"
            self._gate(compiler, key, name, guard, record=True)
            self.audit[key].update(question=name, condition=expr)
            if not self.audit[key]["checks"]:
                self.audit[key]["record_only"] = True

    def _gate(self, compiler, key, name, guard, *, record, stop_if_met=False):
        handle = self.handles[key]
        target = self.audit[key]["machine"]
        steps = []
        if record:
            steps.append(handle.record(respondent_id=current.agent.respondent_id))
            allowed = ["counted"]
        else:
            allowed = ["open"] if stop_if_met else ["met", "open"]
        compiler.state_prefixes[name] = [*steps, handle.read()]
        compiler.items.append(
            QuestionCompute(
                question_name=name,
                question_text=quota_answer_template(target, record=record),
                result_type="text",
            )
        )
        compiler.allocation_gates.append(
            (name, "{{ " + name + ".answer }} not in " + repr(allowed))
        )
        if guard:
            compiler.rules.append((name, guard))
