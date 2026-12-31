"""Lower automatic quota exits to page checks, completion writes and native stops."""

import re
from collections import defaultdict
from types import SimpleNamespace

from ...questions import QuestionCompute
from .inactive_quotas import unplaced_counters
from .logic import boolean_expression, question_exposure
from .questions import make_name
from .quotas import QuotaPlan, _definitions, _endings
from .randomization import uses_source_order
from .skips import entry_comparison, skip_predicate, skip_statements, source_page_elements
from .treatment import field_predicate, initial_literals, recipient_inputs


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


def direct_quota_plan(compiler, *, flow_quotas=False, independent=False):
    actions = [
        e["Payload"]
        for e in compiler.source.metadata["qsf_misc_elements"]
        if e.get("Element") == "QO"
        and isinstance(e.get("Payload"), dict)
        and e["Payload"].get("QuotaAction") == "EndCurrentSurvey"
    ]
    if compiler.inactive_quotas:
        return None
    if any(
        e.get("Element") == "QO" and isinstance(e.get("Payload"), dict)
        and e["Payload"].get("QuotaAction") == "DontDisplayQuestion"
        for e in compiler.source.metadata["qsf_misc_elements"]
    ):
        plan = QuestionQuotaPlan.prepare(compiler)
        if not plan:
            compiler.report(compiler.source.id, "Quota", "unresolved question visibility quota")
        return plan
    if not actions:
        elements = compiler.source.metadata["qsf_misc_elements"]
        if flow_quotas and any(
            e.get("Element") == "QO" and isinstance(e.get("Payload"), dict)
            and e["Payload"].get("LogicType") == "Cross" for e in elements
        ):
            from .cross_quotas import cross_counters

            definitions = _definitions(elements, "ForBranching", allow_cross=True)
            counters = definitions and cross_counters(compiler, definitions)
            plan = counters and DirectQuotaPlan.prepare(compiler, counters=counters)
            if not plan:
                compiler.report(compiler.source.id, "Quota", "unresolved cross quota grid or scope")
            return plan or None
        # A CountQuotas=No screen is also meaningful for passive counters.
        # They can record completions but must never stop an interview.
        if not independent or not compiler.closed_inventory or not any(
            isinstance(n.raw.get("Options"), dict) and n.raw["Options"].get("CountQuotas") == "No"
            for n in _endings(compiler.execution_flow)
        ):
            return None
        plan = DirectQuotaPlan.prepare(compiler)
        return plan if plan and plan.excluded else None
    if any(action.get("LogicType") == "Cross" for action in actions):
        from .cross_quotas import cross_counters

        definitions = _definitions(
            compiler.source.metadata["qsf_misc_elements"], "EndCurrentSurvey",
            include_branch_counters=True, allow_cross=True,
        )
        counters = definitions and cross_counters(compiler, definitions)
        plan = DirectQuotaPlan.prepare(compiler, counters=counters) if counters else None
        if not plan:
            compiler.report(compiler.source.id, "Quota", "unresolved automatic cross quota grid or scope")
        return plan
    plan = DirectQuotaPlan.prepare(compiler)
    if plan and independent:
        # Validate all IDs and matching policy before separating counters.
        # No live flow or display condition can observe a removed counter.
        inactive = unplaced_counters(compiler, plan.definitions)
        if inactive:
            compiler.inactive_quotas = inactive
            for proof in inactive:
                key = proof["quota_id"]
                del plan.definitions[key], plan.handles[key], plan.audit[key]
            return plan if plan.definitions else None
    if not flow_quotas and all(
        _inactive(q.get("Logic"), compiler.question_placements) for q in actions
    ):
        return None
    if plan is None:
        compiler.report(
            compiler.source.id,
            "Quota",
            "automatic quota exits require an allocation scope and simple independent counters",
        )
    return plan


def _numeric_band(compiler, logic):
    """Return conservative inclusive bounds on a single submitted number."""
    def bound(term):
        qid = term.get("QuestionID")
        value = term.get("RightOperand")
        op = term.get("Operator")
        locator = f"q://{qid}/ChoiceTextEntryValue"
        if (
            term.get("LogicType") != "Question" or not isinstance(qid, str)
            or term.get("ChoiceLocator") != locator or term.get("LeftOperand", locator) != locator
            or compiler.question_placements[qid] != 1
            or not isinstance(value, str) or not re.fullmatch(r"-?(0|[1-9][0-9]{0,8})", value)
            or op not in ("LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual")
        ):
            return None
        source = compiler.earlier_answers.get(qid)
        if not source or len(source[1]) != 1 or source[1][0].question_type != "numerical":
            return None
        if op.startswith("Less"):
            return qid, float("-inf"), int(value)
        return qid, int(value), float("inf")

    def intersect(op, bounds):
        if op != "and" or len({b[0] for b in bounds}) != 1:
            return None
        return bounds[0][0], max(b[1] for b in bounds), min(b[2] for b in bounds)

    return boolean_expression(logic, bound, intersect)


def _disjoint_conditions(compiler, conditions):
    """Prove that no two conditions can match one submitted answer."""
    choices = [compiler.branch_selection(c, fixed_write_in_choices=True) for c in conditions]
    if all(choices) and len({name for name, _ in choices}) == 1:
        sets = [labels for _, labels in choices]
        return sum(map(len, sets)) == len(set().union(*sets))
    bands = [_numeric_band(compiler, c) for c in conditions]
    if not all(bands) or len({b[0] for b in bands}) != 1:
        return False
    ordered = sorted(bands)
    return all(low <= high for _, low, high in ordered) and all(
        left[2] < right[1] for left, right in zip(ordered, ordered[1:])
    )


class DirectQuotaPlan(QuotaPlan):
    action_type = "EndCurrentSurvey"
    include_branch_counters = True

    def _field_points(self, compiler, positions):
        """Schedule field checks after the full hidden page that produces each value."""
        points = {}
        self.contact_inputs = {}
        guarded = {name for name, _ in compiler.rules}
        # A declaration may contain several columns on one hidden page.
        # Insert the check after the whole page, never between siblings.
        boundaries = {i: b + 1 for a, b in compiler.field_windows for i in range(a, b + 1)}
        # Contact columns share one hidden entry page. They have no Flow
        # declaration and are blank unless supplied by the scenario.
        for plan in compiler.assignments:
            if plan.get("kind") != "contact_scenario_input":
                continue
            for key, name in plan["fields"].items():
                if (
                    key in compiler.recipient_fields and not compiler.writer_spellings[key.casefold()]
                    and compiler.fields.get(key, (None,))[0] == name
                    and name not in guarded and positions.get(name) in boundaries
                ):
                    points[key] = boundaries[positions[name]], ()
                    self.contact_inputs[key] = name
        # A computed integer score is first known at the assignment, even
        # when the contributing questions appeared several pages earlier.
        self.score_points = {}
        root_writes = {n.id for n in compiler.execution_flow.children if n.type == "embedded_data"}
        for plan in compiler.assignments:
            if plan.get("kind") != "score_field_write" or plan["flow_id"] not in root_writes:
                continue
            for key, name in plan["fields"].items():
                if (
                    compiler.writer_spellings[key.casefold()] == 1
                    and key in compiler.integer_scores and key not in compiler.optional_numeric_fields
                    and compiler.numeric_fields.get(key) == name and compiler.score_domains.get(name)
                    and compiler.fields.get(key, (None,))[0] == name
                    and name not in guarded and positions.get(name) in boundaries
                ):
                    points[key] = boundaries[positions[name]], ()
                    self.score_points[key] = name
        prior_exits = defaultdict(list)
        compiled = {step["flow_id"] for step in compiler.flow_endings}
        for node in compiler.execution_flow.children:
            for key in recipient_inputs(node):
                if (
                    key in compiler.recipient_fields
                    and compiler.writer_spellings[key.casefold()] == 1
                    and key in compiler.fields
                ):
                    name, _ = compiler.fields[key]
                    if name not in guarded and positions.get(name) in boundaries:
                        points[key] = boundaries[positions[name]], ()
            # A screening branch may set a different disposition just
            # before an excluded stop. That value cannot reach the main path.
            if node.type == "branch" and len(node.children) == 2:
                write, stop = node.children
                if stop.type == "end_survey" and stop.id in self.excluded and stop.id in compiled:
                    for key, value in (initial_literals(write) or {}).items():
                        prior_exits[key].append(value)
            literals = initial_literals(node) or {}
            if node.id in compiler.recipient_writes:
                literals = compiler.recipient_writes[node.id][0]
            for key in literals:
                if compiler.writers[key] != 1 + len(prior_exits[key]) or key not in compiler.fields:
                    continue
                name, _ = compiler.fields[key]
                if name in positions and name not in guarded:
                    points[key] = boundaries.get(positions[name], positions[name] + 1), tuple(prior_exits[key])
        return points

    def _completion_points(self, compiler, positions, points):
        # A final root write supersedes earlier flags for passive counters
        # only if no other exit counts. Automatic checks can fire earlier.
        points = points.copy()
        guarded = {name for name, _ in compiler.rules}
        final_fields = {
            i for a, b in compiler.field_windows if b + 1 == len(compiler.items)
            for i in range(a, b + 1)
        }
        if (
            all(
                d["QuotaAction"] == "ForBranching" or (
                    isinstance(d.get("EndSurveyOptions"), dict)
                    and d["EndSurveyOptions"].get("CountQuotas") == "No"
                )
                for d in self.definitions.values()
            )
            and all(end is self.final or end.id in self.excluded for end in _endings(compiler.execution_flow))
        ):
            tail = compiler.execution_flow.children
            if self.final:
                tail = tail[:-1]
            values = initial_literals(tail[-1]) if tail else None
            kinds = {"literal_write"}
            if tail and tail[-1].id in compiler.recipient_writes:
                # Only literal siblings of a recognized recipient calculation
                # have a fixed domain. Never use the formula as a string.
                values = compiler.recipient_writes[tail[-1].id][0]
                kinds = {"recipient_remainder_write", "recipient_difference_write"}
            if values:
                for key, value in values.items():
                    if key in points or compiler.writer_spellings[key.casefold()] != compiler.writers[key]:
                        continue
                    name, domain = compiler.fields.get(key, (None, None))
                    if (
                        domain == {value} and name in positions and name not in guarded
                        and positions[name] in final_fields
                        and any(a.get("kind") in kinds and a["flow_id"] == tail[-1].id
                                and a["fields"].get(key) == name for a in compiler.assignments)
                    ):
                        points[key] = len(compiler.items), ()
        return points

    def _conditional_points(self, compiler, positions):
        """Check each distinct segment at its own conditional assignment.

        A skipped write forwards the earlier value. Only use a nonempty code
        assigned once and prove that no other branch can overwrite the match.
        """
        plans = {
            (a["branch_flow_id"], a["flow_id"]): a["fields"]
            for a in compiler.assignments if a.get("kind") == "conditional_literal_write"
        }
        writes = defaultdict(list)
        for branch in compiler.execution_flow.children:
            if branch.type != "branch" or len(branch.children) != 1:
                continue
            write, = branch.children
            fields = plans.get((branch.id, write.id))
            row = initial_literals(write, branch=True)
            if not fields or len(fields) != 1 or not row or row.keys() != fields.keys():
                continue
            key, value = next(iter(row.items()))
            if value and not set("{}").intersection(value) and fields[key] in positions:
                writes[key].append((branch.branch_logic, value, fields[key]))
        points = {}
        for key, entries in writes.items():
            if (
                compiler.writer_spellings[key.casefold()] != len(entries)
                or len({v for _, v, _ in entries}) != len(entries)
                or len({name for _, _, name in entries}) != len(entries)
                or (len(entries) > 1 and not _disjoint_conditions(compiler, [c for c, _, _ in entries]))
            ):
                continue
            for _, value, name in entries:
                points[key, value] = positions[name] + 1, name
        return points

    def _allocation_points(self, compiler, positions):
        """A standalone or quota-filtered pick can establish a field at its draw.

        Require all writes to come from one draw or from disjoint paths
        through an earlier pick. Never check a later copy of the field at
        the first draw, or count a skipped draw as a match.
        """
        draws = {
            a["flow_id"]: a
            for a in compiler.assignments
            if a.get("fields") and (
                a.get("quota_reads") or (
                    a.get("kind") == "balanced_allocation"
                    and not a.get("eligibility") and a.get("alternatives")
                    and len(a["fields"]) == 1
                )
            )
        }
        if not draws:
            return {}
        paths = {}
        for node in compiler.execution_flow.children:
            if node.id in draws:
                paths[node.id] = (node.id, None)
                continue
            if (
                node.type != "branch"
                or len(node.children) != 1
                or node.children[0].id not in draws
            ):
                continue

            def displayed(term):
                qid = term.get("QuestionID")
                if (
                    not isinstance(qid, str)
                    or term.get("LogicType") != "Question"
                    or term.get("Operator") != "Displayed"
                    or term.get("ChoiceLocator") != f"q://{qid}/DisplayableQuestion/1"
                    or compiler.question_placements[qid] != 1
                ):
                    return None
                return qid

            qid = boolean_expression(node.branch_logic, displayed, lambda *_: None)
            if not qid:
                continue
            names = {
                item.question_name
                for _, _, _, rows, _, _ in compiler.occurrences
                if qid in rows
                for item in rows[qid][1]
            }
            owners = [
                (draw["flow_id"], arm["alternative"])
                for draw in draws.values()
                for arm in draw["alternatives"]
                if names.intersection(arm["questions"])
            ]
            if len(owners) == 1 and owners[0][0] in paths:
                paths[node.children[0].id] = owners[0]

        writes = defaultdict(list)
        for fid, draw in draws.items():
            if fid not in paths:
                continue
            for key, name in draw["fields"].items():
                values = [
                    arm.get("values", {}).get(key) for arm in draw["alternatives"]
                ]
                if all(
                    isinstance(v, str) and v and not set("{}").intersection(v)
                    for v in values
                ):
                    writes[key].append((paths[fid], name, values))
        points = {}
        for key, entries in writes.items():
            if (
                compiler.writer_spellings[key.casefold()]
                != sum(len(v) for _, _, v in entries)
                or len({fid for (fid, _), _, _ in entries}) != 1
                or len({arm for (_, arm), _, _ in entries}) != len(entries)
                or len(entries) > 1
                and any(arm is None for (_, arm), _, _ in entries)
            ):
                continue
            for _, name, values in entries:
                for value in set(values):
                    if sum(value in options for _, _, options in entries) == 1:
                        points[key, value] = positions[name] + 1, name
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
                    isinstance(key, str) and key in field_points
                    and key in compiler.recipient_fields and key not in self.contact_inputs
                    and term.get("Operator") == "NotEmpty"
                ):
                    boundary, _ = field_points[key]
                    expr = compiler.condition_test(term, flow_branch=True)
                    return (boundary, boundary, expr) if expr else None
                if (
                    not isinstance(key, str)
                    or term.get("Operator") != "EqualTo"
                    or not isinstance(term.get("RightOperand"), str)
                    or not term["RightOperand"]
                ):
                    return None
                selected = field_points.get((key, term["RightOperand"]))
                if selected:
                    if (
                        term.keys()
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
                        or term.get("Type") != "Expression"
                    ):
                        return None
                    boundary, name = selected
                    expr = "{{ " + name + ".answer }} == " + repr(term["RightOperand"])
                    return boundary, boundary, expr
                if key not in field_points:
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
            if (kind == "Question" and qid in pages and compiler.raw[qid].get("DisplayLogic")
                    and term["Operator"] == "NotEmpty"):
                expr = self._visible_entry(compiler, term, qid)
                return (first, last, expr) if expr else None
            expr = compiler.condition_test(term, flow_branch=True)
            if expr and kind == "EmbeddedField" and key in self.contact_inputs:
                self.audit[data["ID"]].setdefault("contact_inputs", {})[key] = self.contact_inputs[key]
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

    def _terminal_points(self, compiler, data, positions):
        """A passive counter can match a literal set only on paths that stop.

        No earlier writer may qualify another path. Check the same guard as
        each reached marker, including when multiple exits use the same code.
        """
        from .entry_quotas import _literal_match

        term = boolean_expression(data["Logic"], lambda test: test, lambda *_: None)
        if not term or not compiler.closed_inventory:
            return {}
        field = term.get("LeftOperand")
        target = term.get("RightOperand")
        if (not isinstance(field, str) or not target or field in compiler.recipient_fields
                or _literal_match(term, {field: target}) != "True"):
            return {}
        exits = {e["flow_id"]: e for e in compiler.flow_endings}
        writes = 0
        points = {}
        for branch in compiler.execution_flow.children:
            if branch.type != "branch" or len(branch.children) != 2:
                continue
            write, stop = branch.children
            if write.type != "embedded_data" or stop.type != "end_survey" or stop.id not in exits:
                continue
            # Other fields in this row can be panel URL calculations. Only a
            # literal assignment to the exact field can establish membership.
            entries = [v for v in write.raw.get("EmbeddedData") or []
                       if isinstance(v, dict) and v.get("Field") == field]
            if not entries:
                continue
            row = initial_literals(SimpleNamespace(
                type=write.type, children=write.children, raw=dict(write.raw, EmbeddedData=entries)
            ), branch=True)
            if (len(entries) != 1 or not row or field not in row
                    or "{" in row[field] or "}" in row[field]
                    or not compiler.supports_positioned_literal(write)):
                return {}
            writes += 1
            if row[field] != target or stop.id in self.excluded:
                continue
            exit_step = exits[stop.id]
            position = positions.get(exit_step["question"])
            if not position or not exit_step["skip_if"]:
                return {}
            points[position] = (stop.id, "not (" + exit_step["skip_if"] + ")")
        if not points or writes != compiler.writer_spellings[field.casefold()]:
            return {}
        self.audit[data["ID"]]["terminal_matches"] = [stop for stop, _ in points.values()]
        return points

    def _version_points(self, compiler, data, positions):
        """Resolve guarded replacements with or without a starting contact value.

        Each assignment computes a value even on the skipped branch. An unchanged
        code retains its observation. Changing the code retires the old match,
        including when the new code does not qualify for any counter.
        """
        fields = set()

        def column(term):
            field = term.get("LeftOperand")
            if (term.get("Type") != "Expression" or term.get("LogicType") != "EmbeddedField"
                    or not isinstance(field, str) or term.get("Operator") != "EqualTo"
                    or not isinstance(term.get("RightOperand"), str) or not term["RightOperand"]
                    or term.keys() - {"Type", "LogicType", "LeftOperand", "RightOperand", "Operator",
                                     "Description", "Conjunction", "Conjuction"}):
                return None
            fields.add(field)
            return True

        if not boolean_expression(data["Logic"], column, lambda _, xs: all(xs)) or len(fields) != 1:
            return {}
        field, = fields
        writes = [a for a in compiler.assignments if isinstance(a.get("fields"), dict) and field in a["fields"]]
        incoming = field in compiler.recipient_fields
        if len(writes) < 2 or len(writes) != compiler.writer_spellings[field.casefold()]:
            return {}
        # Do not place checks in a moving arm or after a partially mapped write.
        roots = compiler.execution_flow.children
        inputs = {n.id for n in roots if field in recipient_inputs(n)}
        updates = {(n.id, child.id) for n in roots if n.type == "branch" for child in n.children}
        if incoming and (writes[0]["kind"] != "recipient_scenario_input" or writes[0]["flow_id"] not in inputs):
            return {}
        kinds = ("conditional_literal_write", "conditional_piped_write") if incoming else ("conditional_literal_write",)
        if any(a["kind"] not in kinds or (a["branch_flow_id"], a["flow_id"]) not in updates
               for a in (writes[1:] if incoming else writes)):
            return {}
        names = [a["fields"][field] for a in writes]
        windows = {i: b + 1 for a, b in compiler.field_windows for i in range(a, b + 1)}
        guarded = {name for name, _ in compiler.rules}
        if (compiler.fields.get(field, (None,))[0] != names[-1] or guarded.intersection(names)
                or any(positions.get(name) not in windows for name in names)):
            return {}
        points = {}
        for name in names:
            end = windows[positions[name]]
            if points and end <= next(reversed(points)):
                return {}
            condition = boolean_expression(
                data["Logic"],
                lambda t: field_predicate(t, {field: (name, set())}, {}, recipient_fields={field}),
            )
            if not condition:
                return {}
            points[end] = (name, condition)
        self.audit[data["ID"]]["recipient_versions" if incoming else "segment_versions"] = {field: names}
        return points

    def _recipient_points(self, compiler, data, positions, pages):
        """Check an incoming panel flag and its later, qualifying literal.

        A positive match can only persist or become true. All choice inputs
        must arrive together, after the declaration and before the write.
        The ordinary multiple-check path retains an earlier observation.
        """
        if not compiler.literal_writes:
            return {}
        fields, boundaries = set(), set()

        def inspect(term):
            if term.get("LogicType") == "EmbeddedField":
                field, value = term.get("LeftOperand"), term.get("RightOperand")
                if (isinstance(field, str) and term.get("Operator") == "EqualTo"
                        and isinstance(value, str) and value and term.get("Type") == "Expression"
                        and not term.keys() - {"Type", "LogicType", "LeftOperand", "RightOperand",
                                               "Operator", "Description", "Conjunction", "Conjuction"}):
                    fields.add((field, value))
                    return True
                return None
            qid = term.get("QuestionID")
            if (term.get("LogicType") == "Question" and term.get("Operator") == "Selected"
                    and isinstance(qid, str) and qid in pages and qid in compiler.earlier_answers
                    and not compiler.raw[qid].get("DisplayLogic")
                    and compiler.earlier_answers[qid][1][0].question_type == "multiple_choice"):
                boundaries.add(pages[qid])
                return True
            return None

        if (not boolean_expression(data["Logic"], inspect, lambda op, parts: all(parts))
                or len(fields) != 1 or len(boundaries) > 1):
            return {}
        (field, value), = fields
        if compiler.writers[field] != 2 or compiler.writer_spellings[field.casefold()] != 2:
            return {}
        writes = [a for a in compiler.assignments if isinstance(a.get("fields"), dict) and field in a["fields"]]
        if [a["kind"] for a in writes] != ["recipient_scenario_input", "literal_write"]:
            return {}
        first, last = writes
        roots = compiler.execution_flow.children
        if (not any(n.id == first["flow_id"] and field in recipient_inputs(n) for n in roots)
                or not any(n.id == last["flow_id"] and (initial_literals(n) or {}).get(field) == value
                           for n in roots)):
            return {}
        names = [a["fields"][field] for a in writes]
        windows = {i: b + 1 for a, b in compiler.field_windows for i in range(a, b + 1)}
        if (compiler.fields.get(field, (None,))[0] != names[-1]
                or any(name in names for name, _ in compiler.rules)
                or any(positions.get(name) not in windows for name in names)):
            return {}
        start, end = [windows[positions[name]] for name in names]
        submitted = next(iter(boundaries), start)
        if not start <= submitted < end:
            return {}
        groups = {}
        for name, point in zip(names, (submitted, end)):
            def condition(term):
                if term.get("LogicType") == "EmbeddedField":
                    return field_predicate(term, {field: (name, set())}, {}, recipient_fields={field})
                return compiler.condition_test(term, flow_branch=True)

            expression = boolean_expression(data["Logic"], condition)
            if not expression:
                return {}
            groups[point] = expression
        self.audit[data["ID"]]["recipient_gate"] = {field: names}
        return groups

    def _choice_points(self, compiler, data, pages):
        """Split an OR of stationary choice and number tests at the actual submit boundaries.

        A new page can establish the first match. Retain an earlier match
        even if the later page is skipped. Never distribute an AND.
        """
        groups = defaultdict(list)

        def collect(term):
            qid = term.get("QuestionID")
            if (
                term.get("LogicType") != "Question"
                or not isinstance(qid, str) or qid not in pages
                or qid not in compiler.earlier_answers
            ):
                return None
            answer = compiler.earlier_answers[qid]
            op = term.get("Operator")
            if len(answer[1]) != 1:
                return None
            item = answer[1][0]
            if op in ("GreaterThan", "GreaterThanOrEqual", "LessThan", "LessThanOrEqual", "EqualTo"):
                if item.question_type != "numerical":
                    return None
                expr = compiler.entry_condition(term, answer, flow_branch=True)
            elif op == "Selected" or (op == "NotSelected" and item.question_type == "matrix"):
                expr = compiler.answer_test(term, answer, allow_missing=True)
            else:
                return None
            if not expr:
                return None
            groups[pages[qid]].append((term, expr))
            return True

        if not boolean_expression(
            data["Logic"], collect, lambda op, parts: op == "or" and all(parts)
        ) or len(groups) < 2:
            return {}
        return groups

    def display_reads(self, compiler, block, per_page):
        """Plan one quota observation per counter per stationary source page."""
        pages = defaultdict(dict)
        for page, element in source_page_elements(block, compiler.raw, per_page):
            raw = compiler.raw.get(element.question_id, {})
            logic = raw.get("DisplayLogic")
            if not isinstance(logic, dict) or raw.get("InPageDisplayLogic"):
                continue
            for group in logic.values():
                if not isinstance(group, dict):
                    continue
                for test in group.values():
                    if isinstance(test, dict) and test.get("LogicType") == "Quota":
                        self.quota_test(compiler, test, pages[page])
        return {page: reads for page, reads in pages.items() if reads}

    def _visible_entry(self, compiler, term, qid):
        """Only a visible, submitted scalar can trigger a NotEmpty quota."""
        raw = compiler.raw.get(qid, {})
        if (term.get("Operator") != "NotEmpty" or not raw.get("DisplayLogic")
                or raw.get("InPageDisplayLogic") or raw.get("QuestionType") != "TE"
                or raw.get("Selector") not in ("SL", "ML", "ESTB")
                or not compiler.valid_entry_locator(term, qid, f"q://{qid}/ChoiceTextEntryValue")):
            return None
        for block, _, _, rows, issues, _ in compiler.occurrences:
            if qid not in rows:
                continue
            if qid in issues or any(skip_statements(e) for e in block.elements):
                return None
            item, = rows[qid][1]
            guards = [skip for target, skip in compiler.rules if target == item.question_name]
            present = entry_comparison(item, term)
            if len(guards) == 1 and present:
                return f"not ({guards[0]}) and ({present})"
        return None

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
            if flow_id not in root_blocks:
                continue
            if not uses_source_order(block):
                # Permuting every question within one page never moves its
                # submit boundary. A subset or a multi-page draw can.
                names = [item.question_name for _, items in rows.values() for item in items]
                if (not names or len({ends.get(name) for name in names}) != 1
                        or not all(len(items) == 1 for _, items in rows.values())
                        or not any(
                            plan.get("kind") == "question_order" and plan.get("flow_id") == flow_id
                            and plan.get("source_id") == block.id
                            and plan.get("questions") == plan.get("page_questions") == names
                            and plan.get("sample_size") == len(names)
                            for plan in compiler.question_plans
                        )):
                    continue
            for qid, (_, items) in rows.items():
                if compiler.question_placements[qid] != 1 or len(items) != 1:
                    continue
                name = items[0].question_name
                if name in ends:
                    pages[qid] = ends[name]
        return pages

    def _visit_points(self, compiler, data):
        """Check an answered scalar on each ordered visit to its source block."""
        term = boolean_expression(data["Logic"], lambda t: t, lambda *_: None)
        if not term or term.get("Type") != "Expression" or term.get("LogicType") != "Question":
            return {}
        qid = term.get("QuestionID")
        if not isinstance(qid, str):
            return {}
        raw = compiler.raw.get(qid, {})
        if (
            term.get("Operator") != "NotEmpty" or term.get("RightOperand") not in (None, "")
            or raw.get("QuestionType") != "TE" or raw.get("Selector") not in ("SL", "ML", "ESTB")
            or not compiler.valid_entry_locator(term, qid, f"q://{qid}/ChoiceTextEntryValue")
            or raw.get("DisplayLogic") or raw.get("InPageDisplayLogic")
        ):
            return {}
        # Traverse ordered branches only. A moving section needs its own
        # placement proof before the quota steps may be inserted.
        fixed = set()
        pending = [compiler.execution_flow]
        while pending:
            node = pending.pop()
            if node.type in ("root", "group", "branch"):
                pending.extend(node.children)
            elif node.type in ("block", "standard"):
                fixed.add(node.id)
        ends = {
            compiler.items[i].question_name: end
            for _, start, end in compiler.pages for i in range(start, end)
        }
        points = {}
        for block, fid, _, rows, issues, _ in compiler.occurrences:
            if qid not in rows:
                continue
            items = rows[qid][1]
            if (
                fid not in fixed or qid in issues or len(items) != 1
                or not uses_source_order(block)
                or any(skip_statements(e) for e in block.elements)
            ):
                return {}
            name = items[0].question_name
            end = ends.get(name)
            expr = entry_comparison(items[0], term)
            if not expr or not end or end in points:
                return {}
            for target, skip in compiler.rules:
                if target == name:
                    expr = f"not ({skip}) and ({expr})"
            points[end] = [(term, expr)]
        return points if 1 < len(points) == compiler.question_placements[qid] else {}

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

    @staticmethod
    def _deployment_redirects(options):
        """The same uncounted stop may have different, unbound panel URLs."""
        from .importer import completion_url

        # _exit has already checked every option. Keep the original markers
        # distinct for deployment review. Never choose between live URLs,
        # or between exits with different counting or collection policies.
        def policy(opt):
            # _ending_options ignores an empty summary switch. It cannot
            # distinguish two otherwise equivalent uncounted redirects.
            result = dict(opt, EOSRedirectURL=None)
            if result.get("ResponseSummary") == "":
                del result["ResponseSummary"]
            return result

        common = policy(options[0])
        return all(
            opt.get("SurveyTermination") == "Redirect"
            and opt.get("CountQuotas") == "No"
            and completion_url(opt) is None
            and policy(opt) == common
            for opt in options
        )

    def _exclusive_choices(self, compiler, keys):
        """Different exit settings on one page need mutually exclusive matches."""
        def selected(term):
            if term.get("LogicType") == "EmbeddedField":
                field = term.get("LeftOperand")
                name = self.score_points.get(field)
                value = term.get("RightOperand")
                if (
                    name and term.get("Operator") == "EqualTo"
                    and isinstance(value, str) and re.fullmatch(r"-?(0|[1-9][0-9]{0,8})", value)
                    and value in compiler.score_domains[name]
                    and compiler.condition_test(term, flow_branch=True)
                    == "{{ " + name + ".answer }} == " + str(int(value))
                ):
                    return {("score", name): int(value)}
                return None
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
            return {("answer", qid): expr} if expr else None

        def intersect(op, parts):
            if op != "and":
                return None
            result = {}
            for part in parts:
                if result.keys() & part.keys():
                    return None
                result.update(part)
            return result

        # Each pair must disagree on a shared, single-valued requirement.
        # Distinct tuples alone do not rule out partially overlapping cells.
        previous = []
        for key in keys:
            required = boolean_expression(self.definitions[key]["Logic"], selected, intersect)
            if not required:
                return False
            for other in previous:
                if not any(required[k] != other[k] for k in required.keys() & other.keys()):
                    return False
            previous.append(required)
        return True

    def _counting_conflict(self, compiler, keys, options):
        """Compare only exits whose counting policies disagree on this page."""
        policies = [{k: v for k, v in option.items() if k != "CountQuotas"} for option in options]
        if any(p != policies[0] for p in policies):
            return None
        counted = [k for k, opt in zip(keys, options) if opt.get("CountQuotas") != "No"]
        suppressed = [k for k, opt in zip(keys, options) if opt.get("CountQuotas") == "No"]
        if not counted or not suppressed:
            return None
        pairs = []
        for a in counted:
            for b in suppressed:
                # Repeated checkpoints can observe different answers. A proof
                # about a single answer is insufficient for those checks.
                if self.multiple_checks.isdisjoint((a, b)) and _disjoint_conditions(
                    compiler, [self.definitions[k]["Logic"] for k in (a, b)]
                ):
                    continue
                pairs.append([a, b])
        return dict(counting_pairs=pairs, count_first=counted + suppressed, suppress_first=suppressed + counted)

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

    def _disjoint_numeric_skip(self, stage, qid, rule):
        """Prove that a numeric jump misses every quota interval at this page."""
        locator = f"q://{qid}/ChoiceTextEntryValue"
        value = rule.get("Value", rule.get("RightOperand"))
        action = rule.get("Condition")
        if (
            rule.get("ChoiceLocator") != locator
            or action not in ("LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual")
            or not isinstance(value, str) or not re.fullmatch(r"-?[0-9]{1,12}", value)
        ):
            return False

        def impossible(term):
            bound = term.get("RightOperand")
            op = term.get("Operator")
            if (
                term.get("LogicType") != "Question" or term.get("QuestionID") != qid
                or term.get("ChoiceLocator") != locator
                or not isinstance(bound, str) or not re.fullmatch(r"-?[0-9]{1,12}", bound)
            ):
                return False
            if action.startswith("Less") and op in ("GreaterThan", "GreaterThanOrEqual"):
                gap = int(bound) - int(value)
            elif action.startswith("Greater") and op in ("LessThan", "LessThanOrEqual"):
                gap = int(value) - int(bound)
            else:
                return False
            return gap > 0 or (gap == 0 and not (action.endswith("Equal") and op.endswith("Equal")))

        # An impossible conjunct rules out a match. Every disjunct must fail.
        def combine(op, parts):
            return any(parts) if op == "and" else all(parts)

        return all(
            boolean_expression(self.definitions[key]["Logic"], impossible, combine)
            for key in stage
        )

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

        def different_choice(term):
            return (
                term.get("LogicType") == "Question"
                and term.get("Operator") == "Selected"
                and term.get("QuestionID") == qid
                and term.get("ChoiceLocator") not in (None, locator)
            )

        return all(
            boolean_expression(
                self.definitions[key]["Logic"], different_choice,
                lambda op, parts: any(parts) if op == "and" else all(parts),
            )
            for key in stage
        )

    def _skipped_selections(self, stage, rows, positions, start, end):
        """Positive selections and numeric comparisons need a submitted value."""

        def skipped(term):
            qid = term.get("QuestionID")
            if (
                term.get("LogicType") == "Question"
                and qid in rows
                and len(rows[qid][1]) == 1
                and (
                    term.get("Operator") == "Selected"
                    or (
                        rows[qid][1][0].question_type == "numerical"
                        and term.get("ChoiceLocator") == f"q://{qid}/ChoiceTextEntryValue"
                        and term.get("Operator") in (
                            "GreaterThan", "GreaterThanOrEqual", "LessThan", "LessThanOrEqual", "EqualTo"
                        )
                    )
                )
                and start <= positions[rows[qid][1][0].question_name] < end
            ):
                return True
            return False

        for key in stage:
            if (key, end) in self.choice_stages:
                if not all(skipped(term) for term in self.choice_stages[key, end]):
                    return False
            elif not boolean_expression(
                self.definitions[key]["Logic"], skipped,
                lambda op, terms: any(terms) if op == "and" else all(terms),
            ):
                return False
        return True

    def _defer_page_jump(self, compiler, element, rule, pair, stage):
        """Run applicable checks before leaving this page for the next block."""
        qid = element.question_id
        if len(pair[1]) != 1:
            return False
        item = pair[1][0]
        if item.question_type == "numerical":
            if rule.get("Condition") not in (
                "LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual"
            ) or self._disjoint_numeric_skip(stage, qid, rule):
                return False
        elif item.question_type == "multiple_choice":
            if rule.get("Condition") not in ("Selected", "NotSelected") or self._disjoint_skip(
                stage, element, rule, item
            ):
                return False
        else:
            return False
        try:
            skip_predicate(rule, *pair, raw=compiler.raw[qid], allow_missing=True)
        except ValueError:
            return False
        return True

    def _same_completion_message(self, compiler):
        """Can a survey skip run the shared completion writes and final marker?"""
        defaults = compiler.source.options.raw
        options = self.final.raw.get("Options") or {}
        keys = ("SurveyTermination", "EOSMessageLibrary", "EOSMessage")
        return (
            self.final.raw.get("EndingType") == "Advanced"
            and not self.final.children
            and options.get("Advanced") == "true"
            and defaults.get("SurveyTermination") == "DisplayMessage"
            and options.keys() <= {"Advanced", *keys}
            and all(isinstance(defaults.get(k), str) and defaults[k].strip()
                    and defaults[k] == options.get(k) for k in keys)
        )

    def _validate_skips(self, compiler, checkpoints, positions):
        """A forward jump may cross ordinary pages but never an applicable check."""
        terminal = False
        bypass = set()
        self.resume = {}
        keep = set()
        for block, fid, block_end, rows, _, _ in compiler.occurrences:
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
                            if self.final and not self._same_completion_message(compiler):
                                return None
                            terminal = True
                    elif target == "ENDOFBLOCK" and uses_source_order(block):
                        if idx + 1 == block_end:
                            # The submitting item is itself the last question.
                            # Its answer still participates in the checkpoint.
                            keep.add(fid)
                            continue
                        # A jump directly to a hidden quota question can
                        # bypass its own skip rule. If the last page is
                        # unvisited, resume beyond the whole checkpoint.
                        # Only answers strictly after the submitting page
                        # are known to be absent on an end-of-block jump.
                        page_end = next(
                            (b for _, a, b in compiler.pages if a <= idx < b), block_end
                        )
                        # A different answer on this same submitted page can
                        # fill a quota. Inspect it before resuming the jump.
                        if (
                            idx + 1 == page_end and page_end in checkpoints
                            and element.question_id in compiler.earlier_answers
                            and len(skip_statements(element)) == 1
                            and (
                                all(
                                    (key, page_end) in self.choice_stages
                                    and all(t["QuestionID"] != element.question_id
                                            for t in self.choice_stages[key, page_end])
                                    for key in checkpoints[page_end]
                                )
                                or self._defer_page_jump(
                                    compiler, element, rule, pair, checkpoints[page_end]
                                )
                            )
                        ):
                            self.resume[page_end] = item.question_name
                        if any(
                            idx < end <= block_end
                            and not (
                                end == page_end and (
                                    end in self.resume
                                    or self._disjoint_skip(stage, element, rule, item)
                                    or item.question_type == "numerical"
                                    and self._disjoint_numeric_skip(stage, element.question_id, rule)
                                )
                            )
                            and not self._skipped_selections(
                                stage, rows, positions, page_end, end
                            )
                            for end, stage in checkpoints.items()
                        ):
                            return None
                        if block_end in checkpoints:
                            bypass.add(fid)
                    else:
                        dest = rows.get(target) if isinstance(target, str) else None
                        if not dest or not dest[1]:
                            return None
                        limit = positions[dest[1][0].question_name]
                        crossed = [end for end in checkpoints if idx < end <= limit]
                        if crossed:
                            # A jump from the last input on a submitted page
                            # can run on a resume marker after that page's
                            # quota checks. Never bypass another checkpoint.
                            if (crossed != [idx + 1] or limit <= idx
                                    or len(pair[1]) != 1 or len(dest[1]) != 1
                                    or not uses_source_order(block)
                                    or not any(end == idx + 1 for _, _, end in compiler.pages)
                                    or any(s.get("SkipToDestination") in ("ENDOFSURVEY", "ENDOFBLOCK")
                                           for s in skip_statements(element) if isinstance(s, dict))):
                                return None
                            try:
                                skip_predicate(rule, *pair, raw=compiler.raw[element.question_id])
                            except ValueError:
                                return None
                            self.resume[idx + 1] = item.question_name
        # All jumps from a placement must agree on its resume point.
        if keep & bypass:
            return None
        return terminal, bypass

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
        # A submitted follow-up can split a source page even without an
        # explicit page break. Place the exit before that follow-up and keep
        # hidden observations outside the respondent's question groups.
        if compiler.display_page_breaks and any(
            "display_page" in check for plan in self.audit.values() for check in plan["checks"]
        ):
            windows = []
            for block, start, end in compiler.pages:
                cuts = [start, *sorted(i for i in compiler.display_page_breaks if start < i < end), end]
                windows.extend((block, a, b) for a, b in zip(cuts, cuts[1:]))
            compiler.pages = windows
        pages = self._pages(compiler)
        checkpoints = defaultdict(dict)
        positions = {item.question_name: i for i, item in enumerate(compiler.items)}
        field_points = self._field_points(compiler, positions)
        field_points.update(self._conditional_points(compiler, positions))
        field_points.update(self._allocation_points(compiler, positions))
        completion_points = self._completion_points(compiler, positions, field_points)
        submitted = {
            qid: end
            for _, _, end, rows, _, _ in compiler.occurrences
            for qid, (_, items) in rows.items()
            if len(items) == 1 and compiler.question_placements[qid] == 1
        }
        automatic = {
            key: data
            for key, data in self.definitions.items()
            if data["QuotaAction"] == "EndCurrentSurvey"
        }
        moving = {}
        self.choice_stages = {}
        versions = {}
        terminal_matches = set()
        self.multiple_checks = set()
        for key, data in self.definitions.items():
            points = field_points if key in automatic else completion_points
            point = self._checkpoint(compiler, data, pages, points, submitted)
            if not point and key in automatic:
                entry = self._moving_entry(compiler, data)
                if entry:
                    end, expr, plan, label = entry
                    moving[end] = plan, label
                    point = end, expr
            alternatives = {}
            options = data.get("EndSurveyOptions")
            if not point and key in automatic and isinstance(options, dict) and options.get("CountQuotas") == "No":
                alternatives = self._choice_points(compiler, data, pages)
            gates = {}
            replacements = {}
            if not point and not alternatives and key in automatic:
                gates = self._recipient_points(compiler, data, positions, pages)
                if not gates:
                    alternatives = self._visit_points(compiler, data)
                if not gates and not alternatives:
                    replacements = self._version_points(compiler, data, positions)
            if not point and key not in automatic:
                terminal_points = self._terminal_points(compiler, data, positions)
                if terminal_points:
                    terminal_matches.add(key)
                    for end, (_, condition) in terminal_points.items():
                        checkpoints[end][key] = condition
                    continue
            if not point and not alternatives and not replacements and not gates:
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
            if replacements or alternatives or gates:
                self.multiple_checks.add(key)
            if gates:
                for end, condition in gates.items():
                    checkpoints[end][key] = condition
            elif replacements:
                previous = None
                for end, (name, condition) in replacements.items():
                    checkpoints[end][key] = condition
                    if previous:
                        versions[key, end] = (previous, name)
                    previous = name
            elif alternatives:
                for end, pairs in alternatives.items():
                    checkpoints[end][key] = " or ".join(f"({expr})" for _, expr in pairs)
                    self.choice_stages[key, end] = [term for term, _ in pairs]
            else:
                end, condition = point
                checkpoints[end][key] = condition

        # Determine every exit before emitting any state writes. Independent
        # checkpoints need not share a message or counting policy.
        routes = defaultdict(list)
        priorities = {}
        for end, stage in checkpoints.items():
            keys = [key for key in stage if key in automatic]
            if not keys:
                continue
            options = [automatic[key].get("EndSurveyOptions", {}) for key in keys]
            if all(option == options[0] for option in options):
                routes[end].append((keys, options[0]))
            elif self._exclusive_choices(compiler, keys):
                # Each counted exit writes all observed counters. Mutually
                # exclusive regions with identical redirects can share these
                # writes, even if their definitions are scattered in the file.
                share = self.multiple_checks.isdisjoint(keys)
                for key, option in zip(keys, options):
                    if share and option.get("SurveyTermination") == "Redirect":
                        matching = next((ids for ids, opts in routes[end] if opts == option), None)
                        if matching:
                            matching.append(key)
                            continue
                    routes[end].append(([key], option))
            elif self._deployment_redirects(options):
                for key, option in zip(keys, options):
                    self.audit[key]["review_redirect"] = True
                    routes[end].append(([key], option))
            elif all(key in compiler.quota_exit_priority for key in keys):
                # PlaceInAll controls membership, not which ending wins.
                # Preserve page order, observe every match, then take the
                # highest-priority full exit with its own counting policy.
                for key in sorted(keys, key=compiler.quota_exit_priority.__getitem__):
                    priorities[end, key] = compiler.quota_exit_priority[key]
                    routes[end].append(([key], automatic[key].get("EndSurveyOptions", {})))
            else:
                review = self._counting_conflict(compiler, keys, options)
                if review is not None and not review["counting_pairs"]:
                    # Two matches can still coincide within one policy.
                    # Neither action can compete with the opposite policy.
                    for key, option in zip(keys, options):
                        routes[end].append(([key], option))
                    continue
                compiler.quota_exit_conflicts.append(dict(
                    after=compiler.items[end - 1].question_name,
                    count_on_exit={key: opt.get("CountQuotas") != "No" for key, opt in zip(keys, options)},
                    **(review or {}),
                ))
                compiler.report(
                    keys[0], "Quota",
                    "overlapping automatic quota exit settings require a confirmed quota_exit_priority",
                )
        if compiler.quota_exit_conflicts:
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
        jumps = self._validate_skips(compiler, checkpoints, positions)
        if jumps is None:
            compiler.report(
                compiler.source.id,
                "Quota",
                "skip may bypass a quota checkpoint or exit",
            )
            return

        terminal, bypass = jumps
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
        observations = {}
        for index in range(len(original) + 1):
            ends[index] = len(compiler.items)
            if index in checkpoints:
                stage = checkpoints[index]
                for key, condition in stage.items():
                    name = make_name("qsf_quota_check", key, compiler.names)
                    skip = f"not ({condition})"
                    # A previous terminal match would have stopped the survey.
                    prior = checks.get(key) if key not in terminal_matches else None
                    version = versions.get((key, index))
                    if version:
                        before, after = version
                        same = f"{before}.answer == {after}.answer"
                        skip = "{{ " + same + " }} or (" + skip + ")"
                    elif prior:
                        skip = f"({prior} in ['met', 'open']) or ({skip})"
                    self._gate(compiler, key, name, skip, record=False)
                    value = f"{name}.answer if {name} else 'None'"
                    if version:
                        # Select only the observation for the current code.
                        value = f"({observations[key]}) if {same} else ({value})"
                    observations[key] = value
                    observed = "{{ " + value + " }}"
                    if version:
                        checks[key] = observed
                    else:
                        had_check = key in checks
                        checks[key] = f"({prior} or {observed})" if prior else observed
                        if had_check:
                            condition = f"({self.audit[key]['condition']}) or ({condition})"
                    self.audit[key].update(action=self.definitions[key]["QuotaAction"], condition=condition)
                    if key not in automatic and not self.audit[key]["checks"]:
                        self.audit[key]["record_only"] = True
                    self.audit[key].setdefault("exit_records", [])
                    check = dict(question=name, after=original[index - 1].question_name)
                    if (index, key) in priorities:
                        check["exit_priority"] = priorities[index, key]
                    self.audit[key]["checks"].append(check)
                # Freeze all matching counters, including passive counters.
                # Only an automatic action is allowed to terminate a response.
                for stops, options in routes[index]:
                    self._stop(compiler, checks, stops, options)
                if index in self.resume:
                    source = self.resume[index]
                    name = make_name("qsf_resume", source, compiler.names)
                    compiler.deferred_jumps[source] = name
                    compiler.items.append(QuestionCompute(
                        question_name=name, question_text="resume", result_type="text"
                    ))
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
            (block, fid, starts[end] if fid in bypass else ends[end], rows, eligibility, domains)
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
        counts = options.get("CountQuotas") != "No"
        if counts:
            self._record(compiler, checks, skip, node.id)
        compiler.end_survey(node, skip, False)
        if counts and self.multiple_checks.intersection(stops):
            # Several checkpoints can lead to the same source quota ID.
            # Identify the exact exit associated with each record operation.
            for key in checks:
                self.audit[key]["exit_records"][-1]["exit_question"] = compiler.flow_endings[-1]["question"]
        for key in stops:
            plan = self.audit[key]
            marker = compiler.flow_endings[-1]["question"]
            plan.setdefault("exit_question", marker)
            if key in self.multiple_checks:
                plan["checks"][-1]["exit_question"] = marker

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


class QuestionQuotaPlan(DirectQuotaPlan):
    """Read visibility on page entry, then count matching completions normally."""

    action_type = "DontDisplayQuestion"

    @classmethod
    def prepare(cls, compiler):
        plan = super().prepare(compiler)
        if not plan:
            return None
        plan.targets = {}
        # Visibility reads must stay immediately before the target page.
        # A moving block or a jump into a later page could bypass a read.
        plan.fixed_visits = set()
        pending = [compiler.execution_flow]
        while pending:
            node = pending.pop()
            if node.type in ("root", "branch", "group"):
                pending.extend(node.children)
            elif node.type in ("block", "standard"):
                plan.fixed_visits.add(node.id)
        for key, data in plan.definitions.items():
            if data["QuotaAction"] != cls.action_type:
                continue
            target = data["ActionElement"]
            test = boolean_expression(data["Logic"], lambda t: t, lambda *_: None)
            if (
                target in plan.targets or target in compiler.duplicate_qids
                or compiler.question_placements[target] != 1
                or compiler.raw.get(target, {}).get("QuestionType") not in ("DB", "MC")
                or not isinstance(test, dict) or not isinstance(test.get("QuestionID"), str)
                or test.get("LogicType") != "Question"
                or test.get("Operator") not in ("Displayed", "Selected")
                or compiler.raw.get(target, {}).get("InPageDisplayLogic")
            ):
                return None
            plan.targets[target] = key
        return plan

    def page_targets(self, compiler, node, block, per_page):
        targets = defaultdict(list)
        if (
            node.id not in self.fixed_visits
            or any(skip_statements(element) for element in block.elements)
        ):
            return targets
        for page, element in source_page_elements(block, compiler.raw, per_page):
            if element.question_id in self.targets:
                targets[page].append(element.question_id)
        return targets

    def visibility_reads(self, compiler, targets, guard):
        guards = {}
        for qid in targets:
            key = self.targets[qid]
            name = make_name("qsf_quota_visibility", key, compiler.names)
            self._gate(compiler, key, name, guard, record=False)
            self.audit[key]["checks"].append(dict(question=name, before_qid=qid))
            guards[qid] = "{{ " + name + ".answer if " + name + " else None }} != 'open'"
        return guards

    def _checkpoint(self, compiler, data, pages, field_points, submitted):
        if data["QuotaAction"] != self.action_type:
            return super()._checkpoint(compiler, data, pages, field_points, submitted)
        target = data["ActionElement"]
        plan = self.audit[data["ID"]]
        if not any(c.get("before_qid") == target for c in plan["checks"]):
            return None
        test = boolean_expression(data["Logic"], lambda t: t, lambda *_: None)
        if test.get("Operator") == "Displayed" and not question_exposure(test, compiler.questions):
            return None
        if target not in submitted:
            return None
        # A different stimulus may drive the count. Keep its original
        # condition and checkpoint even when this target is hidden.
        plan.update(hidden_qid=target, counted_qid=test["QuestionID"])
        if test["QuestionID"] != target or target in pages:
            return super()._checkpoint(compiler, data, pages, field_points, submitted)
        # A selected answer in a conditional block is also conclusive at
        # block exit. A bypassed block has no submitted selection.
        if test["Operator"] == "Selected":
            expr = compiler.condition_test(test, flow_branch=True)
            if expr:
                return submitted[target], expr
