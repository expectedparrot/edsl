"""Translate branching and automatic screen-out quotas into ordinary survey state steps."""

from dataclasses import dataclass

from ...questions import QuestionCompute
from ...sharedstate import SharedState, SharedStateMap, completion_quota, current
from ...sharedstate.completion_quota import quota_answer_template
from .logic import boolean_expression
from .questions import make_name
from .treatment import initial_literals


def _definitions(elements, action_type, *, include_branch_counters=False):
    """Accept independent counters only. A group's multiple-match rule matters."""
    counters, groups = {}, []
    extras = {
        "EndCurrentSurvey": {"EndSurveyOptions", "OverQuotaAction"},
        "ForBranching": {"EndSurveyOptions", "OverQuotaAction"},
        "DontDisplaySurvey": {"EndSurveyOptions", "OverQuotaAction", "ActionElement"},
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
        if (
            not isinstance(key, str)
            or not key
            or key in counters
            or element.get("PrimaryAttribute") != key
            or data.keys()
            - extras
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
            or data.get("LogicType") != "Simple"
            or (action_name != action_type and not branch_only)
            or data.get("QuotaRealm", "Survey") != "Survey"
            or data.get("QuotaSchedule") is not None
            or type(data.get("Occurrences")) is not int
            or data["Occurrences"] < 0
            or not isinstance(data.get("Logic"), dict)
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
        if action_type == "DontDisplaySurvey" and action:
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
    terminal = None

    @classmethod
    def prepare(cls, compiler):
        root = compiler.execution_flow
        if (
            not compiler.allocation_scope
            or compiler.scripted
            or root.type != "root"
            or not root.children
        ):
            return None
        counters = _definitions(
            compiler.source.metadata["qsf_misc_elements"],
            cls.action_type,
            include_branch_counters=cls.include_branch_counters,
        )
        if not counters:
            return None
        # Branch-only plans count at the final exit. Automatic exit plans
        # also install writes before any reached, countable early ending.
        last = root.children[-1]
        final = last if last.type == "end_survey" else None
        excluded = set()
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
            elif cls.action_type == "ForBranching" or options.get(
                "CountQuotas"
            ) not in (None, "", "Yes"):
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
            )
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
            key, op = test.get("QuotaID"), test.get("Operator")
            if (
                test.get("Type") != "Expression"
                or not isinstance(key, str)
                or key not in self.handles
                or op not in ("QuotaMet", "QuotaNotMet")
                or test.get("QuotaType", "Simple") != "Simple"
                or test.get("LeftOperand") != f"qo://{key}/{op}"
                or test.keys()
                - {
                    "Type",
                    "LogicType",
                    "QuotaID",
                    "QuotaType",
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
            return "{{ " + reads[key] + ".answer }} == " + repr(value)

        return boolean_expression(node.branch_logic, translate)

    def install_reads(self, compiler, node, guard, reads):
        for key, name in reads.items():
            self._gate(compiler, key, name, guard, record=False)
            self.audit[key]["checks"].append(dict(flow_id=node.id, question=name))

    def finish(self, compiler):
        self.finished = True
        # Never write if an excluded ending could fall through in the draft.
        exits = {e["flow_id"] for e in compiler.flow_endings}
        if self.excluded - exits:
            compiler.report(
                compiler.source.id,
                "Quota",
                "resolve excluded endings before counting completions",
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
        for key, data in self.definitions.items():
            expr = boolean_expression(data["Logic"], matches)
            if not expr or not self.audit[key]["checks"]:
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
