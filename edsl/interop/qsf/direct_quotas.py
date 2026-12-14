"""Lower automatic quota exits to page checks, completion writes and native stops."""

from collections import defaultdict
from types import SimpleNamespace

from .logic import boolean_expression
from .questions import make_name
from .quotas import QuotaPlan, _endings
from .randomization import uses_source_order
from .skips import skip_statements


def _inactive(logic, placements):
    """A positive selection on an unplaced question cannot be made."""

    def absent(test):
        qid = test.get("QuestionID")
        if (
            test.get("LogicType") == "Question"
            and test.get("Operator") in ("Selected", "NotEmpty")
            and isinstance(qid, str)
            and qid
            and not placements.get(qid)
        ):
            return "False"
        return None

    return bool(boolean_expression(logic, absent))


def direct_quota_plan(compiler):
    actions = [
        e["Payload"]
        for e in compiler.source.metadata["qsf_misc_elements"]
        if e.get("Element") == "QO"
        and isinstance(e.get("Payload"), dict)
        and e["Payload"].get("QuotaAction") == "EndCurrentSurvey"
    ]
    if not actions or all(
        _inactive(q.get("Logic"), compiler.question_placements) for q in actions
    ):
        return None
    plan = DirectQuotaPlan.prepare(compiler)
    if plan is None:
        compiler.report(
            compiler.source.id,
            "Quota",
            "automatic quota exits require an allocation scope and simple independent counters",
        )
    return plan


class DirectQuotaPlan(QuotaPlan):
    action_type = "EndCurrentSurvey"

    def _checkpoint(self, compiler, data, pages):
        """Use the last submitted page of a conjunction. An OR can fire sooner."""
        at = set()
        joins = set()

        def test(term):
            qid = term.get("QuestionID")
            if (
                term.get("LogicType") != "Question"
                or not isinstance(qid, str)
                or qid not in pages
            ):
                return None
            if term.get("Operator") not in (
                "Selected",
                "NotSelected",
                "NotEmpty",
                "EqualTo",
                "GreaterThan",
                "LessThan",
                "GreaterThanOrEqual",
                "LessThanOrEqual",
            ):
                return None
            at.add(pages[qid])
            return compiler.condition_test(term, flow_branch=True)

        def combine(op, tests):
            joins.add(op)
            return f" {op} ".join(f"({t})" for t in tests)

        expr = boolean_expression(data["Logic"], test, combine)
        if expr and at and (len(at) == 1 or "or" not in joins):
            return max(at), expr

    def _pages(self, compiler):
        # A single named question must be submitted in a stationary source page.
        # Moving a whole section can change which condition becomes true first.
        root_blocks = {
            child.id
            for child in compiler.execution_flow.children
            if child.type in ("block", "standard")
        }
        ends = {
            compiler.items[i].question_name: end
            for _, start, end in compiler.pages
            for i in range(start, end)
        }
        pages = {}
        for block, flow_id, _, rows, _, _ in compiler.occurrences:
            if flow_id not in root_blocks or not uses_source_order(block):
                continue
            for qid, (_, items) in rows.items():
                if compiler.question_placements[qid] != 1 or len(items) != 1:
                    continue
                name = items[0].question_name
                if name in ends:
                    pages[qid] = ends[name]
        return pages

    def _exit(self, compiler, key, options):
        from .importer import _end_settings

        if not isinstance(options, dict):
            return None
        opts = options.copy()
        if opts.pop("EndingType", "Default") not in ("Advanced", "Default"):
            return None
        opts.setdefault("ResponseFlag", "QuotaMet")
        opts.setdefault("SurveyTermination", "DefaultMessage")
        node = SimpleNamespace(
            id=key, children=(), raw={"EndingType": "Advanced", "Options": opts}
        )
        if opts["ResponseFlag"] == "QuotaMet" and _end_settings(
            compiler.source, node, quotas=True
        ):
            return node

    def _disjoint_skip(self, stage, element, rule, item):
        """An opposite single-choice exit cannot hide a qualifying answer."""
        locator = rule.get("ChoiceLocator")
        qid = element.question_id
        if (
            item.question_type != "multiple_choice"
            or rule.get("Condition") != "Selected"
            or not isinstance(locator, str)
            or not locator.startswith(f"q://{qid}/SelectableChoice/")
        ):
            return False
        for key in stage:
            logic = self.definitions[key]["Logic"]
            test = logic["0"]["0"]
            if (
                set(logic) != {"Type", "0"}
                or set(logic["0"]) != {"Type", "0"}
                or test.get("Operator") != "Selected"
                or test.get("QuestionID") != qid
                or test.get("ChoiceLocator") in (None, locator)
            ):
                return False
        return True

    def _validate_skips(self, compiler, checkpoints, positions):
        """A forward jump may cross ordinary pages but never an applicable check."""
        terminal = False
        for block, _, _, rows, _, _ in compiler.occurrences:
            for element in block.elements:
                for rule in skip_statements(element):
                    pair = rows.get(element.question_id)
                    if not isinstance(rule, dict) or not pair or not pair[1]:
                        return None
                    item = pair[1][-1]
                    idx = positions[item.question_name]
                    target = rule.get("SkipToDestination")
                    if target == "ENDOFSURVEY":
                        for _, start, end in compiler.pages:
                            if (
                                start <= idx < end
                                and end in checkpoints
                                and not self._disjoint_skip(
                                    checkpoints[end], element, rule, item
                                )
                            ):
                                return None
                        # A skip to the survey end bypasses the final flow override.
                        if idx >= min(checkpoints):
                            if self.final:
                                return None
                            terminal = True
                    else:
                        dest = rows.get(target) if isinstance(target, str) else None
                        if not dest or not dest[1]:
                            return None
                        limit = positions[dest[1][0].question_name]
                        if any(idx < end <= limit for end in checkpoints):
                            return None
        return terminal

    def finish(self, compiler):
        self.finished = True
        # Validate the entire group before emitting any writes. A partial group
        # could screen out a person but fail to count their other matches.
        pages = self._pages(compiler)
        checkpoints = defaultdict(dict)
        first = next(iter(self.definitions.values()))
        options = first.get("EndSurveyOptions", {})
        for key, data in self.definitions.items():
            point = self._checkpoint(compiler, data, pages)
            if (
                not point
                or data.get("EndSurveyOptions", {}) != options
                or data.get("OverQuotaAction") not in (None, "Record")
                or not self._exit(compiler, key, options)
            ):
                compiler.report(
                    key,
                    "Quota",
                    "unresolved automatic quota condition or exit settings",
                )
                return
            end, condition = point
            checkpoints[end][key] = condition

        positions = {item.question_name: i for i, item in enumerate(compiler.items)}
        exits = {e["flow_id"]: e for e in compiler.flow_endings}
        if any(
            node is not self.final and node.id not in exits
            for node in _endings(compiler.execution_flow)
        ):
            compiler.report(
                compiler.source.id, "Quota", "unresolved early counting exit"
            )
            return
        terminal = self._validate_skips(compiler, checkpoints, positions)
        if terminal is None:
            compiler.report(
                compiler.source.id,
                "Quota",
                "skip may bypass a quota checkpoint or exit",
            )
            return

        # Interleave hidden questions only at submitted page boundaries.
        # The original page windows and skip destinations refer to old offsets.
        original = compiler.items
        compiler.items = []
        by_position = defaultdict(list)
        for flow_id, ending in exits.items():
            if flow_id not in self.excluded:
                by_position[positions[ending["question"]]].append(ending)
        checks = {}
        starts, ends = {}, {}
        for index in range(len(original) + 1):
            ends[index] = len(compiler.items)
            if index in checkpoints:
                stage = checkpoints[index]
                for key, condition in stage.items():
                    name = make_name("qsf_quota_check", key, compiler.names)
                    self._gate(compiler, key, name, f"not ({condition})", record=False)
                    checks[key] = (
                        "{{ " + name + ".answer if " + name + " else 'None' }}"
                    )
                    self.audit[key].update(
                        action=self.action_type,
                        condition=condition,
                        exit_records=[],
                        checks=[
                            dict(question=name, after=original[index - 1].question_name)
                        ],
                    )
                full = " or ".join(f"({checks[key]} == 'met')" for key in stage)
                skip = f"not ({full})"
                node = self._exit(compiler, next(iter(stage)), options)
                if options.get("CountQuotas") != "No":
                    self._record(compiler, checks, skip, node.id)
                compiler.end_survey(node, skip, False)
                for key in stage:
                    self.audit[key]["exit_question"] = compiler.flow_endings[-1][
                        "question"
                    ]
            for ending in by_position[index]:
                self._record(compiler, checks, ending["skip_if"], ending["flow_id"])
            starts[index] = len(compiler.items)
            if index < len(original):
                compiler.items.append(original[index])
        self._record(compiler, checks, None, None)
        if terminal:
            self.terminal = compiler.items[starts[len(original)]].question_name
        compiler.pages = [(block, starts[a], ends[b]) for block, a, b in compiler.pages]
        compiler.occurrences = [
            (block, fid, ends[end], rows, eligibility, domains)
            for block, fid, end, rows, eligibility, domains in compiler.occurrences
        ]
        compiler.display_page_breaks = {starts[i] for i in compiler.display_page_breaks}
        compiler.field_windows = [
            (starts[a], starts[b]) for a, b in compiler.field_windows
        ]

    def _record(self, compiler, checks, skip, exit_id):
        for key, answer in checks.items():
            name = make_name("qsf_quota_record", key, compiler.names)
            guard = f"{answer} not in ['met', 'open']"
            if skip:
                guard = f"({skip}) or ({guard})"
            self._gate(compiler, key, name, guard, record=True)
            if exit_id is None:
                self.audit[key]["question"] = name
            else:
                self.audit[key]["exit_records"].append(
                    dict(flow_id=exit_id, question=name)
                )
