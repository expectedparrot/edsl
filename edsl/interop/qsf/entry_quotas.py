"""Close new sessions at a completion threshold, preserving active interviews."""

from .logic import boolean_expression
from .questions import make_name
from .quotas import QuotaPlan
from .skips import skip_statements
from .treatment import initial_literals


def entry_quota_plan(compiler):
    actions = [
        e["Payload"]
        for e in compiler.source.metadata["qsf_misc_elements"]
        if e.get("Element") == "QO"
        and isinstance(e.get("Payload"), dict)
        and e["Payload"].get("QuotaAction") == "DontDisplaySurvey"
    ]
    if not actions:
        return None
    plan = EntryQuotaPlan.prepare(compiler)
    if (
        not plan
        or len(plan.definitions) != 1
        or actions[0].get("OverQuotaAction") not in (None, "Record")
        or actions[0].get("ActionElement", compiler.source.id) != compiler.source.id
    ):
        compiler.report(
            compiler.source.id,
            "Quota",
            "entry closure needs one survey completion quota and an allocation scope",
        )
        return None
    return plan


def _preceding_literals(parent, ending):
    """An immediately preceding write in the same branch is known at this exit."""
    for index, child in enumerate(parent.children):
        if child is ending and index and parent.type in ("root", "branch", "group"):
            return initial_literals(parent.children[index - 1], branch=True)
        found = _preceding_literals(child, ending)
        if found is not None:
            return found
    return None


def _literal_match(test, literals):
    """Only equality on a field set just before this stop is known here."""
    if test.get("LogicType") != "EmbeddedField":
        return None
    field = test.get("LeftOperand")
    if (
        isinstance(field, str)
        and field in literals
        and test.get("Operator") == "EqualTo"
        and test.get("Type") == "Expression"
        and isinstance(test.get("RightOperand"), str)
        and not test.keys()
        - {
            "Type",
            "LogicType",
            "Description",
            "LeftOperand",
            "Operator",
            "RightOperand",
            "Conjunction",
            "Conjuction",
        }
    ):
        return str(literals[field] == test["RightOperand"])
    return None


class EntryQuotaPlan(QuotaPlan):
    action_type = "DontDisplaySurvey"

    def begin(self, compiler):
        key, data = next(iter(self.definitions.items()))
        name = make_name("qsf_quota_entry", key, compiler.names)
        # The first read is the whole interview's entry decision. A missing
        # state observation stops here too, before any allocation or question.
        self._gate(compiler, key, name, None, record=False, stop_if_met=True)
        plan = self.audit[key]
        plan.update(
            action=self.action_type, checks=[dict(question=name)], exit_records=[]
        )
        info = (data.get("ActionInfo") or {}).get("0", {}).get("0", {})
        if info.get("ShowInactiveMessage"):
            library, message = (
                info.get("InactiveMessageLibrary"),
                info.get("InactiveMessage"),
            )
            if isinstance(library, str) and isinstance(message, str):
                text = compiler.completion_messages.get(library, {}).get(message)
                if text is not None:
                    plan["closed_text"] = text
                    return
            compiler.report(
                key,
                "QuotaMessage",
                "restore the inactive survey message from the Qualtrics library",
            )

    def can_record_literal_exit(self, ending, literals):
        """A shuffled stop must never depend on the order of sibling pages."""
        if ending.id in self.excluded:
            return True
        definition, = self.definitions.values()
        return bool(boolean_expression(
            definition["Logic"], lambda test: _literal_match(test, literals),
        ))

    def at_exit(self, compiler, node, guard):
        if node.id not in self.excluded:
            self._record(compiler, node, guard)

    def finish(self, compiler):
        self.finished = True
        if self.excluded - {e["flow_id"] for e in compiler.flow_endings}:
            compiler.report(
                compiler.source.id,
                "Quota",
                "unresolved excluded exit before entry quota count",
            )
            return
        if any(
            isinstance(rule, dict) and rule.get("SkipToDestination") == "ENDOFSURVEY"
            for block, *_ in compiler.occurrences
            for element in block.elements
            for rule in skip_statements(element)
        ):
            compiler.report(
                compiler.source.id,
                "Quota",
                "question skip may bypass the entry quota count",
            )
            return
        self._record(compiler, self.final, None, final=True)

    def _record(self, compiler, node, guard, *, final=False):
        key, data = next(iter(self.definitions.items()))
        root = compiler.execution_flow
        literals = (
            _preceding_literals(root, node)
            if node
            else initial_literals(root.children[-1])
        ) or {}

        def matches(test):
            kind = test.get("LogicType")
            if kind == "Question":
                qid = test.get("QuestionID")
                # A positive test whose page has not been reached cannot count
                # a respondent stopped before the page.
                if (
                    isinstance(qid, str)
                    and not compiler.referenced.get(qid)
                    and test.get("Operator") in ("Selected", "Displayed", "NotEmpty")
                ):
                    return "False"
            elif kind == "EmbeddedField":
                result = _literal_match(test, literals)
                if result is not None:
                    return result
            else:
                return None
            return compiler.condition_test(test, flow_branch=True)

        condition = boolean_expression(data["Logic"], matches)
        if not condition:
            compiler.report(key, "Quota", "unresolved entry quota completion condition")
            return
        if condition == "False" and not final:
            return
        name = make_name("qsf_quota_record", key, compiler.names)
        if condition != "True":
            guard = f"({guard}) or not ({condition})" if guard else f"not ({condition})"
        self._gate(compiler, key, name, guard, record=True)
        if final:
            self.audit[key].update(question=name, condition=condition)
        else:
            self.audit[key]["exit_records"].append(
                dict(flow_id=node.id, question=name, condition=condition)
            )
