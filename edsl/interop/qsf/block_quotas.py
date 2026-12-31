"""Use completion counters to filter one balanced draw and close a full study."""

from ...questions import QuestionCompute
from ...sharedstate.completion_quota import quota_pool_template
from .entry_quotas import EntryQuotaPlan
from .logic import boolean_expression, question_exposure
from .questions import make_name
from .quotas import _definitions
from .randomization import uses_source_order
from .skips import entry_presence, skip_statements


def _conjunction(logic):
    """Keep only positive conjunctions. A single test is also a conjunction."""
    def combine(op, groups):
        if op == "and" and all(groups):
            return [test for group in groups for test in group]
        return None

    return boolean_expression(logic, lambda term: [term], combine) or []


def _closes_all(entry, counters):
    # A threshold of one on the AND of monotone full flags becomes
    # a derived admission check. There is no third respondent count.
    if entry["Occurrences"] != 1:
        return False
    seen = set()
    for test in _conjunction(entry["Logic"]):
        key = test.get("QuotaID")
        if (
            not isinstance(key, str) or key not in counters or key in seen
            or test.get("Type") != "Expression" or test.get("LogicType") != "Quota"
            or test.get("QuotaType", "Simple") != "Simple"
            or test.get("Operator") != "QuotaMet" or test.get("LeftOperand") != f"qo://{key}/QuotaMet"
            or test.keys() - {
                "Type", "LogicType", "QuotaID", "QuotaType", "QuotaName", "Operator",
                "LeftOperand", "Conjunction", "Conjuction", "Description",
            }
        ):
            return False
        seen.add(key)
    return seen == set(counters)


def _match(compiler, block, tail, logic):
    """Prove exposure inside this arm and an optional submitted text test."""
    displayed = entry = None
    for test in _conjunction(logic):
        qid = test.get("QuestionID")
        if not isinstance(qid, str) or compiler.question_placements[qid] != 1:
            return None
        raw = compiler.raw.get(qid, {})
        if any(raw.get(k) for k in ("DisplayLogic", "InPageDisplayLogic", "SkipLogic")):
            return None
        if question_exposure(test, compiler.questions) == (qid, "Displayed"):
            if displayed or not any(e.question_id == qid for e in block.elements):
                return None
            displayed = qid
        elif (
            not entry and qid in tail and raw.get("QuestionType") == "TE"
            and raw.get("Selector") in ("SL", "ML", "ESTB")
            and test.get("Type") == "Expression" and test.get("LogicType") == "Question"
            and test.get("Operator") == "NotEmpty" and test.get("RightOperand") in (None, "")
            and compiler.valid_entry_locator(test, qid, f"q://{qid}/ChoiceTextEntryValue")
        ):
            entry = qid
        else:
            return None
    if displayed:
        return dict(displayed_qid=displayed, entry_qid=entry)


def _ordered_blocks(compiler, nodes):
    for node in nodes:
        if node.type not in ("block", "standard") or node.children:
            return False
        block = compiler.blocks.get(node.block_id)
        if (
            not block or compiler.block_placements[block.id] != 1
            or not isinstance(block.raw.get("Options") or {}, dict)
            or not uses_source_order(block) or (block.raw.get("Options") or {}).get("Looping")
            or any(skip_statements(e) for e in block.elements)
        ):
            return False
    return True


class BlockQuotaPlan(EntryQuotaPlan):
    @classmethod
    def prepare(cls, compiler):
        elements = compiler.source.metadata["qsf_misc_elements"]
        definitions = _definitions(elements, "DontDisplaySurvey", include_block_counters=True)
        if not definitions:
            return None
        entries = [d for d in definitions.values() if d["QuotaAction"] == "DontDisplaySurvey"]
        if len(entries) != 1:
            return None
        entry, = entries
        counters = {k: d for k, d in definitions.items() if d["QuotaAction"] == "DontDisplayBlock"}
        if len(counters) < 2 or not _closes_all(entry, counters):
            return None
        nodes = compiler.execution_flow.children
        draws = [n for n in nodes if n.type == "randomizer"]
        if len(draws) != 1:
            return None
        draw, = draws
        position = nodes.index(draw)
        tail = nodes[position + 1:]
        if tail and tail[-1].type == "end_survey" and not tail[-1].children:
            tail = tail[:-1]
        if (
            not draw.randomizer or not compiler.plain_draw(draw) or draw.randomizer.present != 1
            or draw.randomizer.evenly is not True or len(draw.children) != len(counters)
            or any(n.type not in ("embedded_data", "webservice") or n.children for n in nodes[:position])
            or not _ordered_blocks(compiler, [*draw.children, *tail])
        ):
            return None
        after = {e.question_id for n in tail for e in compiler.blocks[n.block_id].elements}
        by_block = {data["ActionElement"]: key for key, data in counters.items()}
        blocks = [child.block_id for child in draw.children]
        if len(by_block) != len(counters) or set(by_block) != set(blocks):
            return None
        ordered = {}
        matches = {}
        for index, block_id in enumerate(blocks):
            key = by_block[block_id]
            ordered[key] = counters[key]
            match = _match(compiler, compiler.blocks[block_id], after, counters[key]["Logic"])
            if not match:
                return None
            matches[key] = dict(block_id=block_id, alternative=str(index), **match)
        plan = super().prepare(compiler, counters=ordered)
        if not plan or plan.excluded:
            return None
        plan.draw = draw
        plan.entry = entry
        for key, match in matches.items():
            plan.audit[key].update(action="DontDisplayBlock", exit_records=[], **match)
        return plan

    def begin(self, compiler):
        key = self.entry["ID"]
        name = make_name("qsf_quota_pool", key, compiler.names)
        targets = [p["machine"] for p in self.audit.values()]
        self.pool = QuestionCompute(
            question_name=name, question_text=quota_pool_template(targets), result_type="json",
        )
        compiler.state_prefixes[name] = [handle.read() for handle in self.handles.values()]
        compiler.items.append(self.pool)
        compiler.allocation_gates.append((name, "not {{ " + name + ".answer }}"))
        for plan in self.audit.values():
            plan["checks"].append(dict(question=name, flow_id=self.draw.id))
        self.audit[key] = dict(
            quota_id=key, action="DontDisplaySurvey", limit=1, checks=[dict(question=name)],
            source_public_dashboard=next(iter(self.audit.values()))["source_public_dashboard"],
        )
        self._closed_message(compiler, key, self.entry)

    def finish(self, compiler):
        self.finished = True
        plans = [a for a in compiler.assignments if a.get("eligible_question") == self.pool.question_name]
        if len(plans) != 1 or plans[0].get("flow_id") != self.draw.id:
            compiler.report(self.draw.id, "Quota", "could not bind block quotas to the balanced draw")
            return
        assignment = plans[0]["question"]
        questions = {qid: items for _, _, _, rows, _, _ in compiler.occurrences
                     for qid, (_, items) in rows.items()}
        conditions = {}
        for key in self.handles:
            plan = self.audit[key]
            alternative = plan["alternative"]
            condition = "{{ " + assignment + ".answer }} == " + repr(alternative)
            skip = "{{ " + assignment + ".answer }} != " + repr(alternative)
            shown = questions.get(plan["displayed_qid"], ())
            if len(shown) != 1 or [s for q, s in compiler.rules if q == shown[0].question_name] != [skip]:
                compiler.report(key, "Quota", "block selection does not prove question exposure")
                return
            if plan["entry_qid"]:
                items = questions.get(plan["entry_qid"], ())
                if (
                    len(items) != 1 or items[0].question_type != "free_text"
                    or any(q == items[0].question_name for q, _ in compiler.rules)
                ):
                    compiler.report(key, "Quota", "unresolved completion entry after quota draw")
                    return
                condition += " and (" + entry_presence(items[0].question_name, "NotEmpty") + ")"
            conditions[key] = condition
        for key, condition in conditions.items():
            name = make_name("qsf_quota_record", key, compiler.names)
            self._gate(compiler, key, name, f"not ({condition})", record=True)
            self.audit[key].update(question=name, condition=condition)
        self.audit[self.entry["ID"]]["all_of"] = [self.audit[k]["machine"] for k in self.handles]
