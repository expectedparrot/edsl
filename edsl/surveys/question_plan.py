"""Draw which questions one respondent is asked, and in what order.

The runner and Humanize both use these, so a model run and a human survey
never draw differently. Sampling comes first; the block orders and the
shuffles inside blocks then arrange the questions that are left.

Scale directions and answer-choice shuffles aren't drawn here: they change
how one question looks, never which questions are asked.
"""

import hashlib
import random
import secrets

from .block_order import arrange, block_orders


def draw_sample(policy, seed):
    """The questions a sampling policy asks and leaves out, for one seed."""
    eligible = list(policy["eligible_questions"])
    required = set(policy["required_questions"])
    optional = [name for name in eligible if name not in required]
    chosen = set(required)
    chosen.update(
        random.Random(seed).sample(optional, policy["sample_size"] - len(required))
    )
    sampled = [name for name in eligible if name in chosen]
    unselected = [name for name in eligible if name not in chosen]
    return sampled, unselected


def draw_order(plan, names, seed):
    """One respondent's question order, for one seed.

    ``names`` are the questions being asked, in written order. Returns the
    order, the seed of each block shuffled inside, and each block order's
    blocks in the order drawn.
    """
    present = set(names)
    block_seeds = {}
    shuffled = {}
    for block in plan["blocks"]:
        if block["method"] != "permute":
            continue
        name = block["name"]
        digest = hashlib.sha256(f"question-order-v1:{seed}:{name}".encode()).digest()
        block_seeds[name] = int.from_bytes(digest[:8], "big")
        chunk = [q for q in block["questions"] if q in present]
        random.Random(block_seeds[name]).shuffle(chunk)
        shuffled[name] = chunk

    # One draw per block order, in the plan's order, from one generator.
    drawn = {}
    rng = random.Random(f"whole-block-order-v1:{seed}")
    for policy in block_orders(plan):
        if policy["allowed_orders"] is None:
            sequence = list(policy["blocks"])
            rng.shuffle(sequence)
        else:
            sequence = list(rng.choice(policy["allowed_orders"]))
        drawn[policy["name"]] = sequence
    return arrange(plan, names, shuffled, drawn), block_seeds, drawn


def _derived(seed, purpose):
    digest = hashlib.sha256(f"question-plan-v1:{seed}:{purpose}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def draw_question_plan(survey, seed=None):
    """Everything that decides which questions one respondent gets, and in what order.

    The same seed always gives the same plan. Without a seed, a fresh one is
    drawn and returned, so the plan can be stored and reproduced.
    """
    if seed is None:
        seed = secrets.randbits(64)
    names = survey.question_names
    sampled, unselected = [], []
    if survey.question_sampling:
        sampled, unselected = draw_sample(
            survey.question_sampling, _derived(seed, "sampling")
        )
    left_out = set(unselected)
    asked = [name for name in names if name not in left_out]
    plan = survey.question_order
    drawn = {}
    order = asked
    if plan["blocks"]:
        order, _, drawn = draw_order(plan, asked, _derived(seed, "order"))
    return {
        "seed": seed,
        "order": order,
        "sampled": sampled,
        "unselected": unselected,
        "block_order": drawn,
    }
