"""Balanced draws in which a selected branch writes fields and the other slots stop."""

from .logic import boolean_expression
from .questions import make_name
from .quotas import QuotaPlan, _endings
from .randomization import distinct_draw_visits
from .treatment import exclude_when, initial_literals, matching_field_values


def _tree(compiler, node):
    """Validate an entire tree before reserving any of its slots."""
    if (
        node.type != "randomizer" or not node.randomizer or node.randomizer.present != 1
        or node.randomizer.evenly is not True or len(node.children) < 2
        or not compiler.plain_draw(node) or not distinct_draw_visits(node)
    ):
        return False
    if all(c.type == "randomizer" for c in node.children):
        return all(_tree(compiler, c) for c in node.children)
    if {c.type for c in node.children} != {"branch", "end_survey"}:
        return False
    from .importer import _end_settings

    for child in node.children:
        if child.type == "end_survey":
            if not _end_settings(compiler.source, child, quotas=True):
                return False
            continue
        if not child.branch_logic or len(child.children) != 1:
            return False
        write, = child.children
        row = initial_literals(write, branch=True)
        if (
            not row or not compiler.supports_positioned_literal(write)
            or len(row) != len(write.raw["EmbeddedData"])
            or any("{" in value for value in row.values())
        ):
            return False
    return True


class ExitDrawPlan(QuotaPlan):
    """Count passive quotas at each reached exit, including early screen-outs."""

    handles_early_exits = True

    @classmethod
    def prepare(cls, compiler):
        if not compiler.closed_inventory:
            return None
        pending = [compiler.execution_flow]
        draws = set()
        while pending:
            node = pending.pop()
            if node.type == "randomizer":
                if not _tree(compiler, node):
                    return None
                draws.add(id(node))
            pending.extend(node.children)
        if not draws:
            return None
        plan = super().prepare(compiler)
        if plan:
            plan.draws = draws
            plan.grouped = set()
            plan.pending = {}
            plan.failed = False
            for entry in plan.audit.values():
                entry["exit_records"] = []
        return plan

    def emit(self, compiler, node, guard):
        reads = {}
        pool = None
        if node.children[0].type != "randomizer":
            result = compiler.conditional_draw_arms(node, quota_reads=reads)
            if not result or any(
                not compiler.conditional_fields.issuperset(initial_literals(c.children[0], branch=True))
                for c in node.children if c.type == "branch"
            ):
                return False
            _, conditions = result
            pool, guard = compiler.eligible_pool(node, conditions, guard, quota_reads=reads)
        audit = compiler.allocate_at_entry(node, guard, pool=pool)
        name = audit["question"]
        selected = "{{ " + name + ".answer if " + name + " else 'None' }}"
        audit["alternatives"] = []
        if reads:
            audit["quota_reads"] = reads
        # One count operation per counter is enough for a set of exits
        # reached from the same draw. Only the selected exit may execute.
        stops = {
            str(i): c.id for i, c in enumerate(node.children)
            if c.type == "end_survey" and c.id not in self.excluded
        }
        if stops:
            self._record(compiler, list(stops.values()), f"{selected} not in {list(stops)!r}")
            self.grouped.update(stops.values())
        for i, child in enumerate(node.children):
            slot = str(i)
            skip = f"{selected} != {slot!r}"
            start = len(compiler.items)
            row = dict(alternative=slot, flow_id=child.id, block_ids=[])
            if child.type == "branch":
                # Eligibility has already been read once. Snapshot selection
                # and forward the old field value when this slot was skipped.
                compiler.visit_literal_branch(child, "True", skip, None)
                row["write_branches"] = [child.id]
            elif child.type == "randomizer":
                if not self.emit(compiler, child, skip):
                    self.failed = True
                    compiler.report(child.id, "Randomizer", "unresolved nested exit draw")
            else:
                compiler.end_survey(child, skip, False)
            row["questions"] = [q.question_name for q in compiler.items[start:]]
            audit["alternatives"].append(row)
        compiler.assignments.append(audit)
        return True

    def at_exit(self, compiler, node, guard):
        if node.id not in self.excluded and node.id not in self.grouped:
            self._record(compiler, [node.id], guard)

    def _record(self, compiler, exits, skip):
        # Before the first submission of a positive choice test it cannot
        # match. A field assigned only by later branches is initially blank.
        # Every disjunct needs a proof. Negative tests alone prove nothing.
        submitted = {qid for _, _, _, rows, _, _ in compiler.occurrences for qid in rows}

        def impossible(term):
            if term.get("LogicType") == "Question":
                qid = term.get("QuestionID")
                return (isinstance(qid, str) and term.get("Operator") == "Selected"
                        and compiler.question_placements.get(qid) == 1 and qid not in submitted)
            key = term.get("LeftOperand")
            return (
                term.get("LogicType") == "EmbeddedField" and isinstance(key, str)
                and key in compiler.conditional_fields and term.get("Operator") == "EqualTo"
                and bool(term.get("RightOperand")) and (
                    key not in compiler.fields
                    or matching_field_values(term, compiler.guaranteed_field_domains.get(key)) == set()
                )
            )

        def match(term):
            if term.get("LogicType") in ("Question", "EmbeddedField"):
                return compiler.condition_test(term, flow_branch=True)
            return None

        for key, data in self.definitions.items():
            if exits and boolean_expression(
                data["Logic"], impossible, lambda op, parts: any(parts) if op == "and" else all(parts)
            ):
                continue
            condition = boolean_expression(data["Logic"], match)
            if not condition:
                self.failed = True
                continue
            name = make_name("qsf_quota_record", key, compiler.names)
            self._gate(compiler, key, name, exclude_when(skip, f"not ({condition})"), record=True)
            # Do not install any writes until the entire route is verified.
            self.pending[name] = compiler.state_prefixes.pop(name)
            if exits:
                self.audit[key]["exit_records"].append(
                    dict(flow_ids=exits, question=name, condition=condition)
                )
            else:
                self.audit[key].update(question=name, condition=condition)

    def finish(self, compiler):
        self.finished = True
        self._record(compiler, [], None)
        stops = {e["flow_id"] for e in compiler.flow_endings}
        if (
            self.failed or any(e is not self.final and e.id not in stops for e in _endings(compiler.execution_flow))
            or any(d.feature in ("BranchLogic", "Randomizer", "SkipLogic") for d in compiler.diagnostics)
            or not all(plan["checks"] for plan in self.audit.values())
        ):
            compiler.report(compiler.source.id, "Quota", "unresolved completion condition or exit draw")
            return
        compiler.state_prefixes.update(self.pending)
