"""Close new sessions at a completion threshold, preserving active interviews."""

from .logic import boolean_expression
from .questions import make_name
from .quotas import QuotaPlan, _before_any_match
from .screening import display_only_selection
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
    if any(
        e.get("Element") == "QO" and isinstance(e.get("Payload"), dict)
        and e["Payload"].get("QuotaAction") == "DontDisplayBlock"
        for e in compiler.source.metadata["qsf_misc_elements"]
    ):
        from .block_quotas import BlockQuotaPlan

        plan = BlockQuotaPlan.prepare(compiler)
    else:
        plan = EntryQuotaPlan.prepare(compiler)
    if (
        not plan
        or len(actions) != 1
        or any(
            "ActionElement" in data
            for data in plan.definitions.values() if data["QuotaAction"] == "ForBranching"
        )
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
    include_branch_counters = True

    question_exit = False

    def begin(self, compiler):
        key, data = next(
            (k, d) for k, d in self.definitions.items() if d["QuotaAction"] == self.action_type
        )
        for other, plan in self.audit.items():
            if other != key:
                plan.update(action="ForBranching", record_only=True, exit_records=[])
        name = make_name("qsf_quota_entry", key, compiler.names)
        # The first read is the whole interview's entry decision. A missing
        # state observation stops here too, before any allocation or question.
        self._gate(compiler, key, name, None, record=False, stop_if_met=True)
        plan = self.audit[key]
        plan.update(
            action=self.action_type, checks=[dict(question=name)], exit_records=[]
        )
        self._closed_message(compiler, key, data)

    def _closed_message(self, compiler, key, data):
        plan = self.audit[key]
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
        return all(
            boolean_expression(data["Logic"], lambda test: _literal_match(test, literals))
            for data in self.definitions.values()
        )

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
        self.question_exit = any(
            isinstance(rule, dict) and rule.get("SkipToDestination") == "ENDOFSURVEY"
            for block, *_ in compiler.occurrences
            for element in block.elements
            for rule in skip_statements(element)
        )
        # Only an immutable input captured before the first question is
        # guaranteed to have the same value on every shortcut and at the end.
        contacts = {
            field: name
            for plan in compiler.assignments if plan.get("kind") == "contact_scenario_input"
            for field, name in plan["fields"].items()
            if field in compiler.recipient_fields
            and not compiler.writer_spellings[field.casefold()]
            and compiler.fields.get(field, (None,))[0] == name
            and not any(target == name for target, _ in compiler.rules)
        }
        for key, data in self.definitions.items():
            inputs = {}

            def contact_test(term):
                field = term.get("LeftOperand")
                if (
                    term.get("LogicType") == "EmbeddedField"
                    and isinstance(field, str) and field in contacts
                    and term.get("Operator") == "EqualTo"
                    and isinstance(term.get("RightOperand"), str) and term["RightOperand"]
                ):
                    inputs[field] = contacts[field]
                    return "True"
                return None

            immutable = boolean_expression(data["Logic"], contact_test)
            if inputs:
                self.audit[key]["contact_inputs"] = inputs
            if self.question_exit and not immutable:
                compiler.report(
                    compiler.source.id, "Quota", "question skip may bypass the entry quota count"
                )
                return
        if self.question_exit and self.final:
            compiler.keep_terminal_marker = True
        self._record(compiler, self.final, None, final=True)

    def install_question_exit(self, compiler):
        """A question jump inherits survey defaults, bypassing the Flow ending."""
        if not self.question_exit or not all("question" in p for p in self.audit.values()):
            return
        if self.final:
            if not any(
                e["flow_id"] == self.final.id and not e["skip_if"] for e in compiler.flow_endings
            ):
                compiler.report(compiler.source.id, "Quota", "missing stop before question exit")
                return
            for key, plan in self.audit.items():
                name = make_name("qsf_quota_skip_record", key, compiler.names)
                self._gate(compiler, key, name, f"not ({plan['condition']})", record=True)
                plan["question_exit_record"] = name
        else:
            for plan in self.audit.values():
                plan["question_exit_record"] = plan["question"]
        self.terminal = next(iter(self.audit.values()))["question_exit_record"]

    def _record(self, compiler, node, guard, *, final=False):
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
                if display_only_selection(compiler, test):
                    # Keep the entry gate, including a zero limit. Only
                    # this term of the completion expression is impossible.
                    stale.add(qid)
                    return "False"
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

        # Validate this entire PlaceInAll group before emitting any write.
        conditions = {}
        for key, data in self.definitions.items():
            if not final and _before_any_match(compiler, {key: data}, {node.id}):
                self.audit[key].setdefault("nonmatching_endings", []).append(node.id)
                continue
            stale = set()
            condition = boolean_expression(data["Logic"], matches)
            if not condition:
                compiler.report(key, "Quota", "unresolved entry quota completion condition")
                return
            if stale and final:
                self.audit[key]["display_only_selections"] = sorted(stale)
                compiler.report(
                    key, "InactiveSelection",
                    "A display-only page has no selectable answers. Review this quota before deployment.",
                )
            if condition != "False" or final:
                conditions[key] = condition

        for key, condition in conditions.items():
            name = make_name("qsf_quota_record", key, compiler.names)
            skip = guard
            if condition != "True":
                skip = f"({guard}) or not ({condition})" if guard else f"not ({condition})"
            self._gate(compiler, key, name, skip, record=True)
            if final:
                self.audit[key].update(question=name, condition=condition)
            else:
                self.audit[key]["exit_records"].append(
                    dict(flow_id=node.id, question=name, condition=condition)
                )
