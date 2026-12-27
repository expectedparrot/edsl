"""Independent SimPy processes sharing only the exogenous inputs with EDSL."""

import simpy


def clocks(until=2.0):
    env = simpy.Environment()
    ticks = []

    def timer(name, interval):
        while True:
            ticks.append(dict(time=env.now, clock=name))
            yield env.timeout(interval)

    env.process(timer("fast", 0.5))
    env.process(timer("slow", 1.0))
    env.run(until=until)
    return dict(ticks=ticks)


def service_queue(jobs, *, capacity=1, until=None):
    env = simpy.Environment()
    server = simpy.Resource(env, capacity=capacity)
    log = {key: [] for key in ("arrivals", "starts", "finishes", "abandoned")}
    requests = {}

    def customer(i, job):
        yield env.timeout(job.arrival)
        log["arrivals"].append(dict(job=i, time=env.now))
        with server.request() as request:
            requests[request] = i
            if job.patience is None:
                yield request
            else:
                result = yield request | env.timeout(job.patience)
                if request not in result:
                    log["abandoned"].append(dict(job=i, time=env.now))
                    return
            log["starts"].append(dict(job=i, time=env.now))
            yield env.timeout(job.service)
            log["finishes"].append(dict(job=i, time=env.now))

    for i, job in enumerate(jobs):
        env.process(customer(i, job))
    env.run(until=until)
    return dict(**log, busy=server.count, waiting=[requests[r] for r in server.queue])


def gas_station(cars, *, capacity=2, until=1000):
    env = simpy.Environment()
    pumps = simpy.Resource(env, capacity=capacity)
    tank = simpy.Container(env, capacity=200, init=200)
    log = {k: [] for k in ("waiting", "starts", "finishes", "orders", "deliveries")}

    def control():
        while True:
            if tank.level < 50:
                log["orders"].append(env.now)
                yield env.timeout(300)
                liters = tank.capacity - tank.level
                log["deliveries"].append(dict(time=env.now, liters=liters))
                yield tank.put(liters)
            yield env.timeout(10)

    def car(i, arrival, liters):
        yield env.timeout(arrival)
        log["waiting"].append(i)
        with pumps.request() as request:
            yield request
            yield tank.get(liters)
            log["waiting"].remove(i)
            log["starts"].append(dict(time=env.now, job=i))
            yield env.timeout(liters / 2)
            log["finishes"].append(dict(time=env.now, job=i))

    env.process(control())
    for i, (when, liters) in enumerate(cars):
        env.process(car(i, when, liters))
    env.run(until=until)
    return dict(**log, fuel=tank.level, busy=len(log["starts"]) - len(log["finishes"]))


def message_pipe(times, *, service=(0,), latency=0, until=100):
    env = simpy.Environment()
    stores = [simpy.Store(env) for _ in service]
    times = list(times)
    result = {}

    def transmit(i, at):
        yield env.timeout(at)
        if latency:
            yield env.timeout(latency)
        for store in stores:
            store.put(i)

    def read(store, duration, log):
        while True:
            i = yield store.get()
            log.append(dict(message=i, sent=times[i], time=env.now))
            if duration:
                yield env.timeout(duration)

    for i, (store, duration) in enumerate(zip(stores, service)):
        result[f"inbox_{i}"] = store.items
        result[f"received_{i}"] = []
        env.process(read(store, duration, result[f"received_{i}"]))
    for i, at in enumerate(times):
        env.process(transmit(i, at))
    env.run(until=until)
    return result


def movie_renege(requests, *, tickets=50, until=120):
    env = simpy.Environment()
    counter = simpy.Resource(env, capacity=1)
    stock = {r.movie: tickets for r in requests}
    signals = {movie: env.event() for movie in stock}
    owners = {}
    log = {k: [] for k in ("attempts", "sold_out", "reneged")}

    def arrivals():
        # Only customers for a film still on sale request a counter slot.
        for i, request in sorted(enumerate(requests), key=lambda pair: pair[1].at):
            if request.at > env.now:
                yield env.timeout(request.at - env.now)
            if stock[request.movie]:
                env.process(customer(i, request))

    def customer(i, request):
        film = request.movie
        with counter.request() as turn:
            owners[turn] = i
            outcome = yield turn | signals[film]
            if turn not in outcome:
                log["reneged"].append(dict(time=env.now, customer=i))
                return
            success = stock[film] >= request.count
            log["attempts"].append(dict(time=env.now, customer=i, success=success))
            if success:
                stock[film] -= request.count
                if stock[film] < 2:
                    stock[film] = 0
                    signals[film].succeed()
                    log["sold_out"].append(dict(time=env.now, movie=film))
            yield env.timeout(1 if success else 0.5)

    env.process(arrivals())
    env.run(until=until)
    return dict(
        **log,
        stock=stock,
        busy=bool(counter.count),
        waiting=[owners[t] for t in counter.queue],
    )


def machine_shop(failures, *, periods=(10, 12, 9), upkeep=16, repair=4, until=60):
    env = simpy.Environment()
    technician = simpy.PreemptiveResource(env, capacity=1)
    log = {k: [] for k in ("repairs", "breaks", "fixed", "interruptions", "completed")}
    broken = set()

    def machine(key, period):
        left = period
        while True:
            start = env.now
            try:
                yield env.timeout(left)
            except simpy.Interrupt:
                left -= env.now - start
                log["breaks"].append(dict(machine=key, time=env.now))
                log["repairs"].append(key)
                with technician.request(priority=1) as request:
                    yield request
                    yield env.timeout(repair)
                    log["fixed"].append(dict(machine=key, time=env.now))
                    repaired = log["repairs"].pop(0)
                    assert repaired == key
                    broken.remove(key)
            else:
                log["completed"].append(dict(worker=key, time=env.now))
                left = period

    def other_work():
        left = upkeep
        while True:
            with technician.request(priority=2) as request:
                yield request
                start = env.now
                try:
                    yield env.timeout(left)
                except simpy.Interrupt:
                    left -= env.now - start
                    log["interruptions"].append(env.now)
                else:
                    log["completed"].append(dict(worker="upkeep", time=env.now))
                    left = upkeep

    def fail(at, i):
        yield env.timeout(at)
        key = str(i)
        if key not in broken:
            broken.add(key)
            workers[i].interrupt()

    # The input calendar is registered before work begins. A failure tied
    # with a completion interrupts it, even when no work remains.
    for at, i in failures:
        env.process(fail(at, i))
    workers = [env.process(machine(str(i), t)) for i, t in enumerate(periods)]
    env.process(other_work())
    env.run(until=until)
    return log


def parcel_line(*, slots=1, servers=1, deadline=8):
    from .parcels import ARRIVALS, PICKUPS, DURATIONS, PRIORITIES

    env = simpy.Environment()
    belt = simpy.Store(env, capacity=slots)
    desk = simpy.PriorityResource(env, capacity=servers)
    finished = [env.event() for _ in ARRIVALS]
    cutoff = env.timeout(deadline, -1)
    labels = {finished[0]: "first", finished[1]: "second", cutoff: "deadline"}
    log = {k: [] for k in ("accepted", "collected", "starts", "finishes", "dispatches")}
    owners = {}

    def produce(i, t):
        yield env.timeout(t)
        yield belt.put(i)
        log["accepted"].append(dict(time=env.now, parcel=i))

    def pick(reader, t):
        yield env.timeout(t)
        get = belt.get()
        owners[get] = reader
        i = yield get
        log["collected"].append(dict(time=env.now, reader=reader, parcel=i))
        yield env.timeout(0)
        with desk.request(priority=PRIORITIES[i]) as permit:
            owners[permit] = i
            yield permit
            log["starts"].append(dict(time=env.now, parcel=i))
            yield env.timeout(DURATIONS[i])
        finished[i].succeed(i)
        log["finishes"].append(dict(time=env.now, parcel=i))

    def dispatch():
        result = yield (finished[0] & finished[1]) | cutoff
        log["signals"] = {labels[event]: value for event, value in result.items()}
        log["dispatches"].append(dict(time=env.now, events=list(log["signals"])))

    for i, at in enumerate(ARRIVALS):
        env.process(produce(i, at))
    for i, at in enumerate(PICKUPS):
        env.process(pick(i, at))
    env.process(dispatch())
    env.run()
    return dict(
        **log,
        contents=belt.items,
        pending=[e.item for e in belt.put_queue],
        readers=[owners[e] for e in belt.get_queue],
        users=[owners[e] for e in desk.users],
        waiting=[owners[e] for e in desk.queue],
    )
