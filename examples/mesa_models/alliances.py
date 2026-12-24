"""Bilateral Shapley gains, disjoint proposals and nested membership."""

from random import Random

from edsl.sharedstate import (
    Call,
    Command,
    Sweep,
    View,
    append,
    arg,
    assign,
    choose,
    expr,
    field,
    fold,
    local,
    put,
    when,
)
from edsl.sharedstate import (
    StateType as T,
)

from .common import bind, select, text, world


def alliance_formation(n=50, mean=0.5, std_dev=0.1, *, rounds=10, seed=1, initial=None):
    rng = Random(seed)

    def sample():
        return min(1.0, max(0.0, rng.gauss(mean, std_dev)))

    if initial is None:
        initial = [(sample(), sample()) for _ in range(n)]
    agents = {
        str(i): dict(id=str(i), index=i, level=0, power=p, position=x)
        for i, (p, x) in enumerate(initial, 1)
    }
    i = arg("id")
    all_agents = field("agents")
    me = all_agents.indexed_get(i)
    peer = local("peer")
    others = select(
        all_agents.values(),
        "peer",
        (peer.get("level") == local("me").get("level"))
        & (peer.get("index") > local("me").get("index")),
    )
    # Only a strictly better proposal can displace either incumbent. Unlink
    # displaced partners before registering the new pair in insertion order.
    left = local("me")
    j = peer.get("id")
    p = left.get("power")
    q = peer.get("power")
    proposals = local("proposals")
    diff = expr("absolute", left.get("position") - peer.get("position"))
    position = diff * (-1) + 1
    utility = local("utility")
    accept = (p * 0.5 + (utility - q) * 0.5 > p) & (q * 0.5 + (utility - p) * 0.5 > q)

    def incumbent(key):
        return proposals.indexed_get(key, {"power": -1, "partner": ""})

    accept = (
        accept
        & (utility > incumbent(i).get("power"))
        & (utility > incumbent(j).get("power"))
    )

    def offer(partner):
        return dict(
            a=i,
            b=j,
            partner=partner,
            level=left.get("level") + 1,
            power=utility,
            position=position,
        )

    replace = proposals.without_key(incumbent(i).get("partner")).without_key(
        incumbent(j).get("partner")
    )
    candidate = bind(
        choose(
            accept, replace.with_item(i, offer(j)).with_item(j, offer(i)), proposals
        ),
        utility=(p + q) * 1.2 * position,
    )
    proposals_for_i = bind(
        fold(
            others, field("best"), item="peer", accumulator="proposals", body=candidate
        ),
        me=me,
    )
    pair = arg("pair")
    token = text(pair.get("a"), "_", pair.get("b"))
    new = ~field("groups").contains(token)
    index = all_agents.length() + 1
    key = text(index)
    meta = dict(
        id=key,
        index=index,
        level=pair.get("level"),
        power=pair.get("power"),
        position=pair.get("position"),
    )
    return world(
        "Alliance",
        dict(agents=agents, best={}, groups={}, order=list(agents)),
        {
            "reset": Command({}, (assign("best", {}),)),
            "propose": Command({"id": T.text()}, (assign("best", proposals_for_i),)),
            "form": Command(
                {"pair": T.map()},
                (
                    when(new, put("agents", key, meta)),
                    when(new, append("order", key)),
                    when(
                        new,
                        put(
                            "groups",
                            token,
                            dict(id=key, members=[pair.get("a"), pair.get("b")]),
                        ),
                    ),
                ),
            ),
        },
        dict(agents=all_agents, groups=field("groups"), count=all_agents.length()),
        [
            Call("world", "reset"),
            Sweep("world", "propose", View("world", "order")),
            Sweep("world", "form", View("world", "offers"), item="pair"),
        ],
        rounds,
        seed,
        extra_views=dict(order=field("order"), offers=field("best").values()),
    )
