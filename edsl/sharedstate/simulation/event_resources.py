"""Calendar components that expand to ordinary machine fields and effects."""

from ..dsl import (
    Expr,
    StateType as T,
    append,
    assign,
    choose,
    field,
    filter_items,
    local,
    map_sequence,
    put,
    reduce,
    state_field,
    when,
)
from .calendar import EventCalendar, _CalendarAction
from .plan import _Source


def _check_name(name):
    if not isinstance(name, str) or not name.isidentifier():
        raise ValueError("Expected a component identifier")


def _capacity(value):
    if isinstance(value, Expr):
        return value
    if type(value) is not int or value < 1:
        raise ValueError("Capacity must be a positive integer")
    return value


def _kinds(calendar, reserved, *names):
    if any(not isinstance(n, str) or not n for n in names):
        raise ValueError("Expected nonempty event kinds")
    if len(set(names)) != len(names) or set(names).intersection(reserved):
        raise ValueError("Input and notification kinds must be distinct")
    return tuple(calendar.kind == n for n in names)


def _fifo(queue, incoming, outgoing, value):
    """Select the oldest waiter or the new request, preserving a queued tail."""
    waiting = queue.length() > 0
    selected = choose(waiting, queue.at(0), value)
    tail = choose(outgoing & waiting, queue.drop_first(), queue)
    after = choose(incoming & (waiting | ~outgoing), tail.appended(value), tail)
    return selected, after


class Resource:
    """Capacity-limited service with FIFO ties and optional preemption.

    Use Resource(capacity=2) in a process plan. Its capacity parameter
    defaults to the resource name plus "s". For explicit event handlers,
    bind the resource with Resource(calendar, name, capacity=2).

    Request, release and cancellation events carry a unique request ID as
    their value. Notifications carry the same ID. Cancellation withdraws a
    pending request. Release an acquired slot explicitly. A preempted user
    must request service again. Priorities are fixed at request time.
    """

    def __init__(
        self,
        calendar: EventCalendar | None = None,
        name: str | None = None,
        capacity=1,
        *,
        preemptive=False,
        parameter=None,
    ):
        if type(preemptive) is not bool:
            raise TypeError("Expected a Boolean preemption policy")
        self.calendar, self.name = calendar, name
        self.capacity = _capacity(capacity)
        self.preemptive = preemptive
        self.parameter = parameter
        if calendar is None and name is None:
            if parameter is not None:
                _check_name(parameter)
            if isinstance(capacity, Expr):
                raise ValueError("Process resources need an initial integer capacity")
            return
        if not isinstance(calendar, EventCalendar) or parameter is not None:
            raise ValueError("Bind a calendar and name, or specify a process resource")
        _check_name(name)
        self._users, self._queue = name + "_users", name + "_queue"
        self.fields = {
            k: state_field(T.sequence(), []) for k in (self._users, self._queue)
        }
        self.users = self._ids(field(self._users))
        self.waiting = self._ids(field(self._queue))
        self.released = calendar.kind == name + ".released"
        self.preempted = calendar.kind == name + ".preempted"
        self.granted = calendar.kind == name + ".granted"
        if preemptive:
            # A higher priority arrival can displace a user before its
            # normal-priority grant callback is processed.
            self.granted = self.granted & (
                self.users.removed(calendar.value).length() < self.users.length()
            )

    @staticmethod
    def _ids(requests):
        return map_sequence(requests, item="req", value_expr=local("req").get("id"))

    def handle(
        self, *, request, release, cancel=None, priority=0, release_on_cancel=False
    ):
        """Add once to the schedule. Lower numeric priority goes first.

        With release_on_cancel, withdraw a request even if a slot has been
        reserved between the timeout and its callback.
        """
        if self.calendar is None:
            raise ValueError("Bind a calendar and name to use handle()")
        if not isinstance(priority, Expr) and type(priority) is not int:
            raise ValueError("Expected an integer or expression for priority")
        c = self.calendar
        kinds = [request, release] + ([cancel] if isinstance(cancel, str) else [])
        if cancel is not None and not isinstance(cancel, (str, Expr)):
            raise ValueError("Expected a cancellation event kind or predicate")
        reserved = [
            self.name + suffix for suffix in (".granted", ".released", ".preempted")
        ]
        ask, free, *withdraw = _kinds(c, reserved, *kinds)
        if isinstance(cancel, Expr):
            withdraw = [cancel]
        if release_on_cancel and withdraw:
            free = free | withdraw[0]
        # The release frees its slot immediately. An arrival before the
        # release callback must still respect the waiting queue.
        queue, users = field(self._queue), field(self._users)
        row = dict(id=c.value, priority=priority, at=c.now)
        ordered = reduce("sort_records", queue.appended(row), fields=["priority"])
        candidates = choose(ask, ordered, queue)
        winner = candidates.at(0)
        check = ask | (self.released & (queue.length() > 0))
        available = users.length() < self.capacity
        grant = check & available
        keep = local("req").get("id") != c.value
        effects = [
            when(grant, append(self._users, winner)),
            when(
                free,
                assign(self._users, filter_items(users, item="req", predicate=keep)),
            ),
        ]
        notifications = []
        if self.preemptive:
            victim = reduce(
                "sort_records",
                users,
                fields=["priority", "at"],
                descending=[True, True],
            ).at(0)
            interrupt = (
                check & ~available & (winner.get("priority") < victim.get("priority"))
            )
            effects.append(
                when(
                    interrupt,
                    assign(self._users, users.removed(victim).appended(winner)),
                )
            )
            notifications.append(
                c.after(
                    0,
                    self.name + ".preempted",
                    victim.get("id"),
                    priority=0,
                    when=interrupt,
                )
            )
            grant = grant | interrupt
        effects.append(
            when(
                check,
                assign(self._queue, choose(grant, candidates.drop_first(), candidates)),
            )
        )
        if withdraw:
            retained = filter_items(queue, item="req", predicate=keep)
            effects.append(when(withdraw[0], assign(self._queue, retained)))
        return _CalendarAction(
            c,
            tuple(effects),
            (
                *notifications,
                c.after(0, self.name + ".granted", winner.get("id"), when=grant),
                c.after(0, self.name + ".released", c.value, when=free),
            ),
        )


class Store:
    """A bounded FIFO with separate queues of blocked put and get requests.

    A put carries an item. A get carries a reader ID. On received, the
    calendar value identifies the reader and item is the delivered value.
    On accepted the calendar value is the item that entered the store.
    """

    def __init__(self, calendar: EventCalendar, name: str, capacity=1):
        _check_name(name)
        self.calendar, self.name = calendar, name
        self.capacity = _capacity(capacity)
        self._items, self._puts, self._gets, self._deliveries = (
            name + suffix for suffix in ("_items", "_puts", "_gets", "_deliveries")
        )
        self.fields = {
            k: state_field(T.sequence(), [])
            for k in (self._items, self._puts, self._gets, self._deliveries)
        }
        self.items, self.put_queue, self.get_queue = map(
            field, (self._items, self._puts, self._gets)
        )
        self.accepted = calendar.kind == name + ".accepted"
        self.received = calendar.kind == name + ".received"
        self.item = field(self._deliveries).at(0)

    def handle(self, *, put, get, cancel_put=None, cancel_get=None):
        """Add once to the schedule. Completions wake the opposite queue.

        Optional cancellation events remove matching pending values. Use
        distinct IDs when individual requests must be cancellable.
        """
        c = self.calendar
        cancellations = [
            (kind, key)
            for kind, key in ((cancel_put, self._puts), (cancel_get, self._gets))
            if kind is not None
        ]
        write, read, *cancel = _kinds(
            c,
            (self.name + ".accepted", self.name + ".received"),
            put,
            get,
            *(kind for kind, _ in cancellations),
        )
        withdrawals = [
            when(predicate, assign(key, field(key).removed(c.value)))
            for predicate, (_, key) in zip(cancel, cancellations)
        ]
        check_put = write | (self.received & (self.put_queue.length() > 0))
        check_get = read | (self.accepted & (self.get_queue.length() > 0))
        accept = check_put & (self.items.length() < self.capacity)
        deliver = check_get & (self.items.length() > 0)
        item, puts = _fifo(self.put_queue, write, accept, c.value)
        reader, gets = _fifo(self.get_queue, read, deliver, c.value)
        # A read reserves its value immediately. Keep in-flight deliveries
        # separate until the ordered, zero-delay completion callbacks run.
        return _CalendarAction(
            c,
            (
                when(check_put, assign(self._puts, puts)),
                when(check_get, assign(self._gets, gets)),
                *withdrawals,
                when(accept, append(self._items, item)),
                when(deliver, append(self._deliveries, self.items.at(0))),
                when(deliver, assign(self._items, self.items.drop_first())),
                when(
                    self.received,
                    assign(self._deliveries, field(self._deliveries).drop_first()),
                ),
            ),
            (
                c.after(0, self.name + ".accepted", item, when=accept),
                c.after(0, self.name + ".received", reader, when=deliver),
            ),
        )


class EventCondition:
    """A one-shot nested AnyOf/AllOf wait over named calendar events.

    Leaves are event kinds, optionally mapped to Boolean predicates. Each
    captures the first matching payload. Read events and values on fired.
    Completion, including each nested group, takes a zero-delay callback.
    """

    def __init__(self, calendar: EventCalendar, name: str, condition, *, matches=None):
        _check_name(name)
        self.calendar, self.name = calendar, name
        self._matches = dict(matches or {})
        self._groups = []
        self._leaves = []
        self._root = name + ".ready"
        self.fired = calendar.kind == self._root
        self.done = field(name + "_done")
        self.values = field(name + "_values")
        self.fields = {
            name + "_done": state_field(T.boolean(), False),
            name + "_values": state_field(T.map(), {}),
        }

        def build(node, root=False):
            if isinstance(node, str) and node and not root:
                if node not in self._leaves:
                    self._leaves.append(node)
                return node
            if (
                not isinstance(node, _Source)
                or node.op not in ("any", "all")
                or not node.args
            ):
                raise ValueError("Expected nonempty AnyOf/AllOf groups of event kinds")
            children = [build(child) for child in node.args]
            label = self._root if root else f"{name}.part{len(self._groups)}"
            self._groups.append((label, node.op, children))
            return label

        build(condition, True)
        if set(self._matches).difference(self._leaves) or any(
            not isinstance(v, Expr) for v in self._matches.values()
        ):
            raise ValueError("Use Boolean expressions for known event labels")
        if any(label in self._leaves for label, _, _ in self._groups):
            raise ValueError("A condition cannot wait on its own notifications")
        for i in range(len(self._groups)):
            self.fields[f"{name}_sent{i}"] = state_field(T.boolean(), False)
            if i < len(self._groups) - 1:
                self.fields[f"{name}_seen{i}"] = state_field(T.boolean(), False)
        results = [choose(self.values.contains(k), [k], []) for k in self._leaves]
        self.events = results[0]
        for part in results[1:]:
            self.events = self.events + part

    def handle(self):
        """Subscribe from the start of the run. Freeze results on notification."""
        c = self.calendar
        effects = [when(self.fired, assign(self.name + "_done", True))]
        timeouts = []
        seen = {}
        for label in self._leaves:
            match = self._matches.get(label, c.kind == label)
            already = self.values.contains(label)
            effects.append(
                when(
                    ~self.done & ~self.fired & ~already & match,
                    put(self.name + "_values", label, c.value),
                )
            )
            seen[label] = already | match
        for i, (label, op, children) in enumerate(self._groups):
            ready = seen[children[0]]
            for child in children[1:]:
                ready = (ready | seen[child]) if op == "any" else (ready & seen[child])
            sent = f"{self.name}_sent{i}"
            emit = ~self.done & ~self.fired & ~field(sent) & ready
            effects.append(when(emit, assign(sent, True)))
            timeouts.append(c.after(0, label, c.value, when=emit))
            if label != self._root:
                key = f"{self.name}_seen{i}"
                arrived = c.kind == label
                effects.append(when(arrived, assign(key, True)))
                seen[label] = field(key) | arrived
        return _CalendarAction(c, tuple(effects), tuple(timeouts))
