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
