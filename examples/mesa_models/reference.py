"""Behavioral checks against the pinned Mesa examples. Mesa is optional."""

from dataclasses import replace
from math import isclose

from edsl.sharedstate import Simulation

from . import MODELS


def run(name, **kwargs):
    plan = Simulation.from_json(MODELS[name](**kwargs).to_json())
    return replace(plan, trace=True).run(backend="rust").rows


def life():
    from mesa.examples.basic.conways_game_of_life.model import ConwaysGameOfLife

    m = ConwaysGameOfLife(width=7, height=6, rng=42, initial_fraction_alive=0.4)

    def cells():
        return [a.state for a in m.agents]

    rows = run("conways_game_of_life", width=7, height=6, initial=cells(), rounds=6)
    for r in rows["rounds"][1:]:
        m.step()
        assert r["alive"] == cells()


def pd():
    from mesa.examples.advanced.pd_grid.model import PdGrid, PrisonersDilemmaScenario

    for order in ("Sequential", "Simultaneous", "Random"):
        kwargs = dict(width=4, height=5, activation_order=order)
        m = PdGrid(PrisonersDilemmaScenario(**kwargs, rng=3))
        rows = run("pd_grid", **kwargs, initial=[a.move for a in m.agents], rounds=3)
        for r in rows["rounds"]:
            if r["round"]:
                if order == "Random":
                    for e in rows["events"]:
                        if e["round"] == r["round"]:
                            player = m.agents[e["index"]]
                            player.step()
                            player.advance()
                else:
                    m.step()
            assert r["move"] == [a.move for a in m.agents]
            assert all(
                isclose(x, a.score) for x, a in zip(r["score"], m.agents, strict=True)
            )


def virus():
    from mesa.examples.basic.virus_on_network.model import VirusOnNetwork

    rates = dict(
        virus_spread_chance=1.0,
        virus_check_frequency=1.0,
        recovery_chance=1.0,
        gain_resistance_chance=1.0,
    )
    m = VirusOnNetwork(rng=12, **rates)
    graph = [
        (i, a.unique_id - 1)
        for i, b in enumerate(m.agents)
        for a in b.cell.neighborhood.agents
        if a.unique_id - 1 > i
    ]
    rows = run(
        "virus_on_network",
        edges=graph,
        infected=[i for i, a in enumerate(m.agents) if a.state.value == 1],
        rounds=2,
        **rates,
    )
    for r in rows["rounds"]:
        if r["round"]:
            m.step()
        assert r["state"] == [a.state.value for a in m.agents]


def housing():
    from mesa.examples.basic.schelling.model import Schelling, SchellingScenario

    m = Schelling(
        SchellingScenario(
            width=3, height=3, density=0.9, minority_pc=0.2, homophily=0.25, rng=19
        )
    )

    def cells():
        return [c.agents[0].type if c.agents else -1 for c in m.grid.all_cells]

    assert m.happy == 7 and len(m.agents) == 8
    rows = run(
        "schelling", width=3, height=3, homophily=0.25, initial=cells(), rounds=1
    )
    m.step()
    assert rows["runs"][0]["happy"] == m.happy
    assert list(rows["runs"][0]["board"].values()) == cells()


def wealth():
    from mesa.examples.basic.boltzmann_wealth_model.model import (
        BoltzmannScenario,
        BoltzmannWealth,
    )

    m = BoltzmannWealth(BoltzmannScenario(n=2, width=2, height=1, rng=1))
    rows = run("boltzmann_wealth_model", n=2, width=2, height=1, seed=1, rounds=3)
    for r in rows["rounds"]:
        for e in rows["events"]:
            if e["round"] == r["round"]:
                m.agents[int(e["inputs"]["id"])].step()
        assert list(r["wealth"].values()) == [a.wealth for a in m.agents]
        assert list(r["cell"].values()) == [str(a.cell.coordinate[0]) for a in m.agents]
        assert isclose(r["gini"], m.gini, abs_tol=1e-12)


def flock():
    from mesa.examples.basic.boid_flockers.model import BoidFlockers, BoidsScenario

    kwargs = dict(population_size=9, width=10, height=12, vision=5.0, separation=1.5)
    m = BoidFlockers(BoidsScenario(**kwargs, rng=3))

    def state(a):
        return dict(
            x=float(a.position[0]),
            y=float(a.position[1]),
            dx=float(a.direction[0]),
            dy=float(a.direction[1]),
        )

    rows = run(
        "boid_flockers", initial=[state(a) for a in m.agents], rounds=3, **kwargs
    )
    for r in rows["rounds"][1:]:
        for e in rows["events"]:
            if e["round"] == r["round"]:
                m.agents[int(e["inputs"]["id"])].step()
        m.update_average_heading()
        for a, actual in zip(m.agents, r["flock"].values(), strict=True):
            for key, value in state(a).items():
                assert isclose(actual[key], value, abs_tol=1e-10)
        assert isclose(m.average_heading, r["average_heading"], abs_tol=1e-10)


def alliances():
    from mesa.examples.advanced.alliance_formation.model import (
        AllianceScenario,
        MultiLevelAllianceModel,
    )

    m = MultiLevelAllianceModel(AllianceScenario(n=12, rng=3))
    rows = run(
        "alliance_formation",
        initial=[(float(a.power), float(a.position)) for a in m.agents],
        rounds=4,
    )
    for r in rows["rounds"][1:]:
        m.step()
        assert len(m.agents) == r["count"]
        assert set(m.network.edges) == {
            (int(x), int(g["id"])) for g in r["groups"].values() for x in g["members"]
        }
        for a in m.agents:
            actual = r["agents"][str(a.unique_id)]
            assert (
                actual["level"] == a.level
                and isclose(a.power, actual["power"])
                and isclose(a.position, actual["position"])
            )


def unrest():
    from mesa.examples.advanced.epstein_civil_violence.model import (
        EpsteinCivilViolence,
        EpsteinScenario,
    )

    options = dict(
        activation_order="Sequential",
        movement=False,
        legitimacy=0.4,
        citizen_vision=2,
        cop_vision=2,
        cop_density=0.15,
    )
    sc = EpsteinScenario(**options, rng=15)
    m = EpsteinCivilViolence(width=5, height=5, scenario=sc)
    rows = run(
        "epstein_civil_violence",
        width=5,
        height=5,
        layout_seed=int(sc._stdlib_seed),
        rounds=2,
        **options,
    )
    for r in rows["rounds"]:
        if r["round"]:
            m.step()
        assert list(r["position"].values()) == [
            f"{a.cell.coordinate[0]}:{a.cell.coordinate[1]}" for a in m.agents
        ]
        assert [r[k] for k in ("active", "quiet", "arrested")] == [
            m.ACTIVE,
            m.QUIET,
            m.ARRESTED,
        ]


def wolves():
    from mesa.examples.advanced.wolf_sheep.model import WolfSheep, WolfSheepScenario

    options = dict(
        width=1,
        height=1,
        initial_sheep=1,
        initial_wolves=1,
        sheep_reproduce=0.0,
        wolf_reproduce=0.0,
        grass_regrowth_time=2,
    )
    m = WolfSheep(WolfSheepScenario(**options, rng=2))
    rows = run("wolf_sheep", rounds=1, **options)
    animal = m.agents[1]
    animal.energy = rows["rounds"][0]["animals"]["1"]["energy"]
    m.step()
    assert len(m.agents) == 2 and not rows["runs"][0]["sheep"]
    assert isclose(animal.energy, rows["runs"][0]["animals"]["1"]["energy"])
    # A patch regrowing at t is visible after that tick's scheduled move.
    m = WolfSheep(WolfSheepScenario(**options, rng=2))
    m.agents[1].remove()
    options["initial_wolves"] = 0
    rows = run("wolf_sheep", rounds=5, seed=2, **options)
    a = m.agents[0]
    a.energy = rows["rounds"][0]["animals"]["0"]["energy"]
    assert int(m.agents[1].fully_grown) == rows["rounds"][0]["grass"]
    for r in rows["rounds"][1:]:
        m.step()
        assert isclose(a.energy, r["animals"]["0"]["energy"])
        assert int(m.agents[1].fully_grown) == r["grass"]


def sugar():
    from mesa.examples.advanced.sugarscape_g1mt.model import (
        SugarscapeG1mt,
        SugarScapeScenario,
    )

    m = SugarscapeG1mt(SugarScapeScenario(initial_population=2, rng=3))
    m.grid.sugar[:] = 0
    m.grid.spice[:] = 0
    m.sugar_distribution[:] = 0
    m.spice_distribution[:] = 0
    initial = []
    for i, a in enumerate(m.agents):
        a.cell = m.grid[(i, 0)]
        a.vision = a.metabolism_sugar = a.metabolism_spice = 1
        a.sugar, a.spice = [(10, 40), (40, 10)][i]
        initial.append(
            dict(x=i, y=0, vision=1, ms=1, mp=1, sugar=a.sugar, spice=a.spice)
        )
    rows = run("sugarscape_g1mt", landscape=[[0], [0]], initial=initial, rounds=2)
    assert rows["rounds"][1]["volume"] > 0
    for r in rows["rounds"][1:]:
        m.step()
        assert sum(len(a.prices) for a in m.agents) == r["volume"]
        for a in m.agents:
            v = r["traders"][str(a.unique_id)]
            assert (v["sugar"], v["spice"]) == (a.sugar, a.spice)


def tram():
    from mesa.examples.experimental.tram_model.model import TramScenario, TransitSystem

    for spacing in (200.0, 23.0):
        m = TransitSystem(TramScenario(n_stations=3, station_spacing=spacing, rng=1))
        rows = run("tram_model", n_stations=3, station_spacing=spacing)
        for r in rows["rounds"][1:]:
            m.step()
            for k in ("position", "speed", "acceleration"):
                assert isclose(getattr(m.tram, k), r[k], abs_tol=1e-7), (
                    r,
                    k,
                    getattr(m.tram, k),
                )


CHECKS = {
    "conways_game_of_life": life,
    "pd_grid": pd,
    "virus_on_network": virus,
    "schelling": housing,
    "boltzmann_wealth_model": wealth,
    "boid_flockers": flock,
    "alliance_formation": alliances,
    "epstein_civil_violence": unrest,
    "wolf_sheep": wolves,
    "sugarscape_g1mt": sugar,
    "tram_model": tram,
}

if __name__ == "__main__":
    import unittest

    assert MODELS.keys() == CHECKS.keys()
    tests = unittest.TestSuite(
        unittest.FunctionTestCase(fn, description=name) for name, fn in CHECKS.items()
    )
    result = unittest.TextTestRunner(verbosity=2).run(tests)
    raise SystemExit(0 if result.wasSuccessful() else 1)
