"""
The experiment bench and know-how agree (world/knowhow.py bench_allows): at
the dawn, metal, glass, fire and sharp stone come out of an experiment only
for someone who knows how to make them, and heating anything takes fire.
Settlers (who know everything) are unaffected.

    python3 -m pytest tests/test_bench_knowhow.py -q
"""

import os
import pickle
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_knowhow import dawn_world  # noqa: E402
from test_reachability import make_world, quiet  # noqa: E402


def _engine():
    from world.experimentation import ExperimentationEngine
    return ExperimentationEngine()


def _smelt(engine, can_make, tries=200):
    """Heat metal ore until the engine says it made something (or refuses)."""
    from world.experimentation import ExperimentMethod
    results = []
    for _ in range(tries):
        r = engine.attempt_experiment("a1", "Ada", {"metal_ore": 2}, ExperimentMethod.HEAT,
                                      {"skill": 0.9, "can_make": can_make})
        results.append(r)
    return results


def test_someone_who_cant_smelt_gets_no_metal():
    from world.knowhow import bench_allows
    sim, roles = dawn_world()
    a = roles["actor"]
    a.knowhow = {"stone_tools", "fire"}               # no mining, so no smelting
    engine = _engine()
    results = _smelt(engine, lambda product, how: bench_allows(sim.knowhow, a, product, how))
    assert not any(r.success and r.discovered_material and r.discovered_material.name == "refined_metal"
                   for r in results)
    reasons = {r.failure_reason for r in results if not r.success}
    assert any("smelting metal takes mining first" in (why or "") for why in reasons), reasons
    assert "refined_metal" not in {d.name for d in engine.discoveries.values()}
    # Refused, not learned: making it doesn't teach it
    assert "metalworking" not in a.knowhow


def test_heating_takes_fire():
    from world.knowhow import bench_allows
    from world.experimentation import ExperimentMethod
    sim, roles = dawn_world()
    a = roles["actor"]
    a.knowhow = {"stone_tools"}
    assert bench_allows(sim.knowhow, a, "pottery", ExperimentMethod.HEAT).startswith("Nothing to heat it with")
    assert bench_allows(sim.knowhow, a, "pottery", ExperimentMethod.SHAPE) is None
    assert bench_allows(sim.knowhow, a, "fire", ExperimentMethod.HEAT) == \
        "Couldn't make it: they haven't worked out making fire"
    a.knowhow = {"stone_tools", "fire"}
    assert bench_allows(sim.knowhow, a, "fire", ExperimentMethod.HEAT) is None
    assert bench_allows(sim.knowhow, a, "pottery", ExperimentMethod.HEAT) is None


def test_a_smith_makes_metal_and_the_world_still_saves():
    from world.knowhow import bench_allows
    sim, roles = dawn_world()
    a = roles["actor"]
    a.knowhow = {"stone_tools", "fire", "mining", "metalworking"}
    engine = _engine()
    results = _smelt(engine, lambda product, how: bench_allows(sim.knowhow, a, product, how))
    assert any(r.success and r.discovered_material and r.discovered_material.name == "refined_metal"
               for r in results)
    # What the discovery keeps can be saved (the check itself is never kept)
    for d in engine.discoveries.values():
        assert "can_make" not in d.discovery_context
    pickle.dumps(engine)


def test_settlers_know_everything_so_the_bench_is_unchanged():
    from world.knowhow import bench_allows
    from world.experimentation import ExperimentMethod
    with quiet():
        sim, roles = make_world()
    a = roles["actor"]
    assert a.knowhow is None
    for product in ("refined_metal", "bronze", "glass", "fire", "sharp_stone", "pottery"):
        assert bench_allows(sim.knowhow, a, product, ExperimentMethod.HEAT) is None


def test_without_fire_nobody_tries_to_heat():
    """The bench's Stone Age weights pick heating nine times in ten; someone
    who can't make fire doesn't try it (and so doesn't fail at it)."""
    from test_capabilities import act
    sim, roles = dawn_world()
    a = roles["actor"]
    a.knowhow = {"stone_tools"}
    tried = []
    engine = sim.experimentation_engine
    real = engine.attempt_experiment

    def watch(agent_id, name, inputs, method, context=None):
        tried.append(method.value)
        return real(agent_id, name, inputs, method, context)
    engine.attempt_experiment = watch
    for _ in range(40):
        a.energy = 100.0
        act(sim, a, "experiment")
    assert tried and not {"heat", "refine"} & set(tried), tried
