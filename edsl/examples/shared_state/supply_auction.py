"""Two trading rules for the same buyers and sellers, with no causal claims built in.

Each seed identifies one market. Buyers want one unit each. Each potential
seller has one unit. Draws are keyed to the side and member, so increasing
the number of sellers admits additional people without redrawing incumbents.
"""

from edsl.sharedstate import (
    Call,
    Command,
    Each,
    Machine,
    Param,
    Population,
    Simulation,
    StateType as T,
    View,
    Views,
    arg,
    assign,
    choose,
    constant,
    current_value,
    expr,
    field,
    filter_items,
    local,
    reduce,
    require,
    splitmix_integer,
    state_field,
    take,
)


def trader(side):
    # The private value (buyer) or cost (seller) is the trader's limit price.
    # Assume truthful quotes. Traders do not optimize against other traders.
    draw = splitmix_integer(
        current_value("seed"), 1, 101, scope=side, key=current_value("key")
    )
    return Machine(
        side,
        {},
        fields={
            "limit": state_field(T.integer(), 0),
            "quote": state_field(T.integer(), 0),
        },
        commands={
            "enter": Command({}, (assign("limit", draw),)),
            "submit": Command({}, (assign("quote", field("limit")),)),
        },
        view={"order": {"price": field("quote")}},
    )


def exchange(buyers, capacity, posted_price):
    bids, asks, q = field("bids"), field("asks"), field("quantity")

    # Admit the first N sellers before sorting. Selecting the N cheapest from
    # the pool would change the intervention and bias the comparison.
    def order(book, descending):
        return reduce("sort_records", book, fields=["price"], descending=[descending])

    def bid(rank):
        return bids.at(rank).get("price")

    def ask(rank):
        return asks.at(rank).get("price")

    if posted_price is None:
        # Match in rank order until a buyer's bid falls below a seller's ask.
        ranks = take(constant("ranks"), asks.length())
        i = local("i")
        quantity = filter_items(ranks, item="i", predicate=bid(i) >= ask(i)).length()

        # All trades settle at one price. The last winning orders must accept
        # it and no losing order may strictly prefer to trade at that price.
        # The two bounds also cover markets where a side trades every unit.
        last_ask, last_bid = ask(q - 1), bid(q - 1)
        next_bid = choose(q < bids.length(), bid(q), 0)
        next_ask = choose(q < asks.length(), ask(q), 101)
        lower = choose(last_ask > next_bid, last_ask, next_bid)
        upper = expr("minimum", last_bid, next_ask)
        price = (lower + upper) / 2.0
    else:
        # Same order book, different institution. Ration the long side by rank.
        p = local("order").get("price")
        willing = filter_items(bids, item="order", predicate=p >= posted_price)
        available = filter_items(asks, item="order", predicate=p <= posted_price)
        quantity = expr("minimum", willing.length(), available.length())
        price = float(posted_price)

    book = T.sequence(T.any())
    return Machine(
        "Exchange",
        {"ranks": list(range(min(buyers, capacity)))},
        fields={
            "bids": state_field(book, []),
            "asks": state_field(book, []),
            "quantity": state_field(T.integer(), 0),
            "price": state_field(T.number(), 0.0),
        },
        commands={
            "rank": Command(
                {
                    "bids": book,
                    "asks": book,
                    "sellers": T.integer(minimum=1, maximum=capacity),
                },
                (
                    assign("bids", order(arg("bids"), True)),
                    assign("asks", order(take(arg("asks"), arg("sellers")), False)),
                ),
            ),
            "match": Command({}, (assign("quantity", quantity),)),
            # There is no transaction price if nobody trades. A rejected
            # settlement prevents SCM.fit from interpreting an initial zero.
            "settle": Command(
                {}, (require(q > 0, code="no_transaction_price"), assign("price", price))
            ),
        },
        view={"quantity": q, "price": field("price")},
    )


def market(*, buyers=100, capacity=200, posted_price=None):
    """One sealed order per person. Vary sellers from 1 through capacity."""
    return Simulation(
        machines={
            "buyers": Population(trader("Buyer"), n=buyers),
            "suppliers": Population(trader("Seller"), n=capacity),
            "exchange": exchange(buyers, capacity, posted_price),
        },
        parameters={"sellers": min(buyers, capacity)},
        setup=[Each("buyers", "enter"), Each("suppliers", "enter")],
        schedule=[
            Each("buyers", "submit"),
            Each("suppliers", "submit"),
            Call(
                "exchange",
                "rank",
                {
                    "bids": Views("buyers", "order"),
                    "asks": Views("suppliers", "order"),
                    "sellers": Param("sellers"),
                },
            ),
            Call("exchange", "match"),
            Call("exchange", "settle"),
        ],
        max_rounds=1,
        history=False,
        record={key: View("exchange", key) for key in ("quantity", "price")},
    )
