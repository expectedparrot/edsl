"""Draw which questions one respondent is asked, and in what order.

The runner and Humanize both call draw_question_plan, so a model run and a human survey
never draw or seed differently. Sampling comes first; the block orders and the
shuffles inside blocks then arrange the questions that are left.

Scale directions and answer-choice shuffles aren't drawn here: they change
how one question looks, never which questions are asked. Answer choices are
drawn in option_draw.py.
"""

import hashlib
import random
import secrets

from .block_order import arrange, block_orders, sampled_block_orders


def block_positions(block_order):
    """One-based display positions within each realized whole-block order.

    The saved draw already omits unselected blocks. Deriving this mapping from
    the draw keeps prompt rendering independent of question count or retries.
    """
    return {
        name: {block: i for i, block in enumerate(blocks, 1)}
        for name, blocks in block_order.items()
    }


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
        if "follow_order_of" in block:
            block_seeds[name] = block_seeds[block["follow_order_of"]]
            continue
        digest = hashlib.sha256(f"question-order-v1:{seed}:{name}".encode()).digest()
        block_seeds[name] = int.from_bytes(digest[:8], "big")
        chunk = [q for q in block["questions"] if q in present]
        random.Random(block_seeds[name]).shuffle(chunk)
        shuffled[name] = chunk

    # One draw per block order, in the plan's order, from one generator.
    drawn = {}
    rng = random.Random(f"whole-block-order-v1:{seed}")
    members = {b["name"]: b["questions"] for b in plan["blocks"]}
    for policy in block_orders(plan):
        if policy["allowed_orders"] is None:
            sequence = list(policy["blocks"])
            rng.shuffle(sequence)
        else:
            sequence = list(rng.choice(policy["allowed_orders"]))
        shown = [b for b in sequence if any(q in present for q in members[b])]
        if shown:
            drawn[policy["name"]] = shown
    return arrange(plan, names, shuffled, drawn), block_seeds, drawn


def draw_question_plan(survey, sampling_seed=None, order_seed=None):
    """Everything that decides which questions one respondent gets, and in what order.

    Two independent seeds: one for sampling, and a root seed for the order. The
    root seed draws every block order and derives the seed of each block shuffled
    inside (``question_order_seeds``), so it replays the whole order. A seed that
    isn't given is drawn fresh, the way the runner always has: the sampling seed
    from the global generator, so ``random.seed()`` makes it repeatable, and the
    order seed from ``secrets`` when there are block orders, since ``Survey.draw()``
    can reseed the global generator. A seed is None when its draw isn't made.
    """
    names = survey.question_names
    sampled, unselected = [], []
    policy = survey.question_sampling
    plan = survey.question_order
    pools = sampled_block_orders(plan)
    if policy or pools:
        if sampling_seed is None:
            sampling_seed = random.getrandbits(64)
        if policy:
            sampled, unselected = draw_sample(policy, sampling_seed)
        if pools:
            members = {b["name"]: b["questions"] for b in plan["blocks"]}
            eligible, omitted = set(sampled) | set(unselected), set(unselected)
            for pool in pools:
                rng = random.Random(f"block-sampling-v1:{sampling_seed}:{pool['name']}")
                selected = set(rng.sample(pool["blocks"], pool["sample_size"]))
                for block in pool["blocks"]:
                    eligible.update(members[block])
                    if block not in selected:
                        omitted.update(members[block])
            sampled = [q for q in names if q in eligible and q not in omitted]
            unselected = [q for q in names if q in omitted]
    else:
        sampling_seed = None
    left_out = set(unselected)
    asked = [name for name in names if name not in left_out]

    order, block_seeds, drawn = asked, {}, {}
    if plan["blocks"]:
        if order_seed is None:
            order_seed = (
                secrets.randbits(64) if block_orders(plan) else random.getrandbits(64)
            )
        order, block_seeds, drawn = draw_order(plan, asked, order_seed)
    else:
        order_seed = None
    return {
        "order": order,
        "sampled": sampled,
        "unselected": unselected,
        "block_order": drawn,
        "sampling_seed": sampling_seed,
        "question_order_root_seed": order_seed,
        "question_order_seeds": block_seeds,
    }
