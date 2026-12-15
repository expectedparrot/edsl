"""Lower automatic quota exits to page checks, completion writes and native stops."""

from collections import defaultdict
from types import SimpleNamespace

from .logic import boolean_expression
from .questions import make_name
from .quotas import QuotaPlan, _endings
from .randomization import uses_source_order
from .skips import skip_statements
from .treatment import initial_literals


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


def direct_quota_plan(compiler, *, flow_quotas=False):
    actions = [
        e["Payload"]
        for e in compiler.source.metadata["qsf_misc_elements"]
        if e.get("Element") == "QO"
        and isinstance(e.get("Payload"), dict)
        and e["Payload"].get("QuotaAction") == "EndCurrentSurvey"
    ]
    if not actions:
        return None
    if not flow_quotas and all(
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
    include_branch_counters = True

    def _field_points(self, compiler, positions):
        """An unconditional literal becomes available where its reader executes."""
        points = {}
        guarded = {name for name, _ in compiler.rules}
        prior_exits = defaultdict(list)
        compiled = {step["flow_id"] for step in compiler.flow_endings}
        for node in compiler.execution_flow.children:
            # A screening branch may set a different disposition just
            # before an excluded stop. That value cannot reach the main path.
            if node.type == "branch" and len(node.children) == 2:
                write, stop = node.children
                if stop.type == "end_survey" and stop.id in self.excluded and stop.id in compiled:
                    for key, value in (initial_literals(write) or {}).items():
                        prior_exits[key].append(value)
            for key in initial_literals(node) or {}:
                if compiler.writers[key] != 1 + len(prior_exits[key]) or key not in compiler.fields:
                    continue
                name, _ = compiler.fields[key]
                if name in positions and name not in guarded:
                    points[key] = positions[name] + 1, tuple(prior_exits[key])
        return points

    def _checkpoint(self, compiler, data, pages, field_points, submitted):
        """Find one boundary where a match first becomes possible and decidable.

        A required field set after a shuffle can gate a disjunction of earlier
        answers. A disjunction spanning separate pages without a shared gate
        could become true sooner, so it needs more than one checkpoint.
        """

        def test(term):
            kind = term.get("LogicType")
            if kind == "EmbeddedField":
                key = term.get("LeftOperand")
                if (
                    not isinstance(key, str)
                    or key not in field_points
                    or term.get("Operator") != "EqualTo"
                    or not term.get("RightOperand")
                ):
                    return None
                boundary, earlier = field_points[key]
                if term["RightOperand"] in earlier:
                    # The automatic quota could have fired before the
                    # source's explicit exit, so a final check is too late.
                    return None
                first = last = boundary
            elif kind == "Question":
                qid = term.get("QuestionID")
                if not isinstance(qid, str) or term.get("Operator") not in (
                    "Selected",
                    "NotSelected",
                    "Displayed",
                    "NotEmpty",
                    "EqualTo",
                    "GreaterThan",
                    "LessThan",
                    "GreaterThanOrEqual",
                    "LessThanOrEqual",
                ):
                    return None
                if qid in pages:
                    if term["Operator"] == "Displayed" and qid not in compiler.exposure_blocks:
                        return None
                    first = last = pages[qid]
                elif qid in submitted and term["Operator"] == "Selected":
                    # Cannot schedule inside a moving group. Only a later,
                    # mandatory gate can make use of this answer.
                    first, last = 0, submitted[qid]
                else:
                    return None
            else:
                return None
            expr = compiler.condition_test(term, flow_branch=True)
            return (first, last, expr) if expr else None

        def combine(op, tests):
            start = max if op == "and" else min
            return (
                start(t[0] for t in tests),
                max(t[1] for t in tests),
                f" {op} ".join(f"({t[2]})" for t in tests),
            )

        point = boolean_expression(data["Logic"], test, combine)
        if point and point[0] == point[1]:
            return point[1], point[2]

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

    def _moving_entry(self, compiler, data):
        """Keep a lone entry check in the same moving section as its page.

        A full permutation preserves membership. A later, stationary counter
        can read the frozen result after the whole permutation has completed.
        """
        if len(self.definitions) != 1 or compiler.flow_endings:
            return None

        def locate(term):
            if not isinstance(term.get("QuestionID"), str):
                return None
            key = compiler.entry_presence_key(term)
            if not key or key[2] is not None:
                return None
            qid = key[0]
            for block, _, _, rows, issues, _ in compiler.occurrences:
                if qid not in rows or qid in issues or not uses_source_order(block):
                    continue
                items = rows[qid][1]
                if len(items) != 1 or items[0].question_type != "free_text":
                    return None
                name = items[0].question_name
                expr = compiler.filled_entry(term, {key: name}, {})
                if not expr:
                    return None
                owners = [
                    (plan, label, names)
                    for plan in compiler.order_plans if plan["kind"] == "block_order"
                    for label, names in plan["blocks"].items() if name in names
                ]
                if len(owners) != 1:
                    return None
                plan, label, names = owners[0]
                if plan.get("sample_size", len(plan["blocks"])) != len(plan["blocks"]):
                    return None
                for _, start, end in compiler.pages:
                    page = [q.question_name for q in compiler.items[start:end]]
                    if name in page and set(page) <= set(names):
                        return end, expr, plan, label
            return None

        return boolean_expression(data["Logic"], locate, lambda *_: None)

    def _exclusive_choices(self, compiler, keys):
        """Different exit settings on one page need mutually exclusive matches."""
        source = None
        choices = set()

        def selected(term):
            if term.get("LogicType") != "Question" or term.get("Operator") != "Selected":
                return None
            qid = term.get("QuestionID")
            answer = compiler.earlier_answers.get(qid)
            if not answer or len(answer[1]) != 1 or answer[1][0].question_type != "multiple_choice":
                return None
            locator = term.get("ChoiceLocator")
            if not isinstance(locator, str) or not locator.startswith(f"q://{qid}/SelectableChoice/"):
                return None
            # Compare compiled tests so aliases for the same value cannot
            # masquerade as disjoint alternatives.
            expr = compiler.answer_test(term, answer)
            return (qid, expr) if expr else None

        for key in keys:
            pair = boolean_expression(self.definitions[key]["Logic"], selected, lambda *_: None)
            if not pair:
                return False
            qid, expr = pair
            if source not in (None, qid) or expr in choices:
                return False
            source = qid
            choices.add(expr)
        return True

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
        for block, _, block_end, rows, _, _ in compiler.occurrences:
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
                    elif target == "ENDOFBLOCK" and uses_source_order(block):
                        # Block exits resume at ends[block_end], immediately
                        # before any check inserted at that same boundary.
                        if any(idx < end < block_end for end in checkpoints):
                            return None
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
        if any(d.feature == "BranchLogic" for d in compiler.diagnostics):
            compiler.report(
                compiler.source.id,
                "Quota",
                "resolve branches before counting completions",
            )
            return
        pages = self._pages(compiler)
        checkpoints = defaultdict(dict)
        positions = {item.question_name: i for i, item in enumerate(compiler.items)}
        field_points = self._field_points(compiler, positions)
        submitted = {
            qid: end
            for _, _, end, rows, _, _ in compiler.occurrences
            for qid, (_, items) in rows.items()
            if len(items) == 1 and compiler.question_placements[qid] == 1
        }
        automatic = {
            key: data
            for key, data in self.definitions.items()
            if data["QuotaAction"] == self.action_type
        }
        moving = {}
        for key, data in self.definitions.items():
            point = self._checkpoint(compiler, data, pages, field_points, submitted)
            if not point and key in automatic:
                entry = self._moving_entry(compiler, data)
                if entry:
                    end, expr, plan, label = entry
                    moving[end] = plan, label
                    point = end, expr
            if not point:
                compiler.report(
                    key, "Quota", "no single safe checkpoint for the quota condition"
                )
                return
            if key in automatic and (
                data.get("OverQuotaAction") not in (None, "Record")
                or not self._exit(compiler, key, data.get("EndSurveyOptions", {}))
            ):
                compiler.report(
                    key, "Quota", "unresolved automatic quota exit settings"
                )
                return
            end, condition = point
            checkpoints[end][key] = condition

        # Determine every exit before emitting any state writes. Independent
        # checkpoints need not share a message or counting policy.
        routes = defaultdict(list)
        for end, stage in checkpoints.items():
            keys = [key for key in stage if key in automatic]
            if not keys:
                continue
            options = [automatic[key].get("EndSurveyOptions", {}) for key in keys]
            if all(option == options[0] for option in options):
                routes[end].append((keys, options[0]))
            elif self._exclusive_choices(compiler, keys):
                routes[end].extend(([key], option) for key, option in zip(keys, options))
            else:
                compiler.report(keys[0], "Quota", "overlapping automatic quota exit settings")
                return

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

        # Interleave hidden questions at page boundaries or after field writes.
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
                        action=self.definitions[key]["QuotaAction"],
                        condition=condition,
                        exit_records=[],
                    )
                    self.audit[key]["checks"].append(
                        dict(question=name, after=original[index - 1].question_name)
                    )
                # Freeze all matching counters, including passive counters.
                # Only an automatic action is allowed to terminate a response.
                for stops, options in routes[index]:
                    self._stop(compiler, checks, stops, options)
                if index in moving:
                    plan, label = moving[index]
                    members = plan["blocks"][label]
                    after = original[index - 1].question_name
                    at = members.index(after) + 1
                    steps = [q.question_name for q in compiler.items[ends[index]:]]
                    members[at:at] = steps
                    self.audit[next(iter(stage))]["moving_check"] = dict(
                        order=plan["name"], block=label, steps=steps
                    )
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

    def _stop(self, compiler, checks, stops, options):
        full = " or ".join(f"({checks[key]} == 'met')" for key in stops)
        skip = f"not ({full})"
        node = self._exit(compiler, stops[0], options)
        if options.get("CountQuotas") != "No":
            self._record(compiler, checks, skip, node.id)
        compiler.end_survey(node, skip, False)
        for key in stops:
            self.audit[key]["exit_question"] = compiler.flow_endings[-1]["question"]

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
