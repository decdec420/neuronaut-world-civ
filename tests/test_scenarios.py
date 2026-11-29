"""
Scenarios (world/scenarios.py): societies that land on an island, each with
its people, leanings, government, laws, faith and know-how. Starting
conditions only; what happens after is theirs.

    python3 -m pytest tests/test_scenarios.py -q
"""

import contextlib
import io
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def begin(scenario, seed=1):
    os.environ["USE_LLM_DECISIONS"] = "false"
    random.seed(seed)
    import config
    config.reset_config()
    with contextlib.redirect_stdout(io.StringIO()):
        from engine.simulation import SimulationEngine
        sim = SimulationEngine(100, 100, scenario=scenario)
        sim.initialize_world(25)
    return sim


def test_every_scenario_shipped_loads():
    from world import scenarios
    found = scenarios.available()
    assert {s.id for s in found} >= {"two_ways", "faith_and_reason", "fire_and_none", "lone_band"}
    files = [f for f in os.listdir(scenarios.SCENARIO_DIR) if f.endswith(".json")]
    assert len(found) == len(files), "a scenario file doesn't load"


@pytest.mark.parametrize("bad, why", [
    ({"societies": []}, "at least one"),
    ({"societies": [{"name": "A", "leanings": {"luck": 0.9}}]}, "no trait"),
    ({"societies": [{"name": "A", "government": {"type": "empire"}}]}, "government type"),
    ({"societies": [{"name": "A", "knows": ["telepathy"]}]}, "know-how"),
    ({"societies": [{"name": "A"}, {"name": "A"}]}, "differ"),
    ({"map": "moon", "societies": [{"name": "A"}]}, "map"),
])
def test_a_scenario_that_cant_be_begun_says_why(bad, why):
    from world import scenarios
    with pytest.raises(scenarios.ScenarioError, match=why):
        scenarios.parse("bad", bad)


def test_the_island_is_a_ring_round_a_lake_with_a_shore_at_each_end():
    random.seed(4)
    from world.simulation import WorldMap
    from world import scenarios
    m = WorldMap(100, 100, "island")
    cx, cy, r = m.island_ring
    assert m.is_water(cx, cy + r * 0.3)                       # the lake
    assert m.is_water(2, 2) and m.is_water(98, 98)            # the sea
    west, east = scenarios.landing_point(m, "west"), scenarios.landing_point(m, "east")
    assert m.is_mainland(west.x, west.y) and m.is_mainland(east.x, east.y)
    assert east.x - west.x > 40                               # the two ends of the island


def test_societies_land_apart_lean_as_set_and_arrive_with_their_ways():
    sim = begin("two_ways")
    hill = [a for a in sim.world.agents if a.society == "Hill Folk"]
    lake = [a for a in sim.world.agents if a.society == "Lake Folk"]
    assert len(hill) == 25 and len(lake) == 25 and sim.scenario["name"] == "Two Ways"
    mean = lambda people, f: sum(f(a) for a in people) / len(people)
    assert mean(hill, lambda a: a.location.x) < 35 < 65 < mean(lake, lambda a: a.location.x)
    assert mean(hill, lambda a: a.personality.ambition) > mean(lake, lambda a: a.personality.ambition)
    assert mean(lake, lambda a: a.personality.agreeableness) > mean(hill, lambda a: a.personality.agreeableness)
    gm, faiths = sim.governance_manager, sim.religion
    hill_gov, lake_gov = gm.get_agent_government(hill[3].id), gm.get_agent_government(lake[3].id)
    assert hill_gov.government_type.value == "strongman" and hill_gov.citizens == {a.id for a in hill}
    assert lake_gov.government_type.value == "democracy" and lake_gov.citizens == {a.id for a in lake}
    rates = {p.government_id: p.rate for p in sim.economy.taxation.tax_policies.values()}
    assert rates == {hill_gov.id: 0.2, lake_gov.id: 0.5}
    assert faiths.get_agent_religion(hill[5].id).name == "The Hill Faith"
    assert faiths.get_agent_religion(lake[5].id) is None


def test_a_head_start_in_know_how_is_only_the_societys():
    sim = begin("fire_and_none")
    ember = [a for a in sim.world.agents if a.society == "Ember Folk"]
    shore = [a for a in sim.world.agents if a.society == "Shore Folk"]
    assert all(a.knowhow == {"fire", "stone_tools"} for a in ember)
    assert all(a.knowhow == set() for a in shore)


def test_a_child_is_of_its_mothers_people():
    sim = begin("two_ways")
    from agents.agent import Gender
    mother = next(a for a in sim.world.agents if a.society == "Lake Folk" and a.gender == Gender.FEMALE)
    father = next(a for a in sim.world.agents if a.society == "Hill Folk" and a.gender == Gender.MALE)
    mother.is_pregnant, mother.pregnancy_partner_id = True, father.id
    child = sim.lifecycle_manager.deliver_baby(mother, 10)
    assert child.society == "Lake Folk"
    from engine.scenario_view import scenario_view
    lake = next(s for s in scenario_view(sim)["societies"] if s["name"] == "Lake Folk")
    assert lake["born"] == 1 and lake["children_of_two_peoples"] == 1


def test_a_world_without_a_scenario_is_as_it_was():
    sim = begin(None)
    assert sim.scenario is None and sim.world.map.shape == "open"
    assert all(a.society is None for a in sim.world.agents)
    from engine.scenario_view import scenario_view
    assert scenario_view(sim) == {"active": False}


def test_the_scenario_endpoints(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from api import server
    monkeypatch.setattr(server, "BROADCAST_INTERVAL", 0.05)
    with TestClient(server.app) as client:
        assert client.get("/scenario").json() == {"active": False}
        listed = {s["id"] for s in client.get("/scenarios").json()["scenarios"]}
        assert "two_ways" in listed
        refused = client.post("/scenarios/start", json={"scenario": "two_ways"})
        assert refused.status_code == 403                            # changing the world needs the header
        assert client.post("/scenarios/start", json={"scenario": "nowhere"},
                           headers={"X-Neuronaut-Control": "1"}).status_code == 404
        begun = client.post("/scenarios/start", json={"scenario": "two_ways"}, headers={"X-Neuronaut-Control": "1"})
        assert begun.status_code == 200 and begun.json()["scenario"] == "Two Ways"
        server.simulation.paused = True
        view = client.get("/scenario").json()
        assert view["active"] and [s["name"] for s in view["societies"]] == ["Hill Folk", "Lake Folk"]
        assert all(s["people"] == 25 and s["governments"] for s in view["societies"])
        hill = next(s for s in view["societies"] if s["name"] == "Hill Folk")
        assert hill["faiths"][0]["name"] == "The Hill Faith"
