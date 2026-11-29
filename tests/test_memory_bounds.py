"""
A world left running for months must not grow without end. The living keep
working state bounded by how many are alive; what grows with time (the dead,
the past) is kept as a record, small (agents/agent.py lay_to_rest).

    python3 -m pytest tests/test_memory_bounds.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_reachability import make_world  # noqa: E402


def _fill_mind(agent, n=240):
    from engine.smart_memory import EventImportance
    for i in range(n):
        agent.memory_stream.add(i * 13, f"thing {i} happened", 0.9 if i % 40 == 0 else 0.2)
        agent.memory.add_memory(f"memory {i}", EventImportance.MAJOR if i % 3 else EventImportance.MINOR)
    agent.last_perception = {"nearby_agents": [{"id": str(i)} for i in range(50)]}


def test_the_dead_keep_their_story_not_their_working_mind():
    sim, roles = make_world()
    a = roles["actor"]
    _fill_mind(a)
    from engine.details import describe
    shown = next(s for s in describe(sim, "agent", a.id)["sections"] if s["title"] == "Remembers")["items"]
    a.alive, a.death_cause = False, "old age"
    sim.lifecycle_manager.handle_deaths()

    assert a.last_perception == {}
    assert len(a.memory_stream.records) <= 6
    assert not a.memory.episodic_memory and not a.memory.persistent_memories and not a.memory.working_memory
    # Their panel remembers what it did before they died
    after = next(s for s in describe(sim, "agent", a.id)["sections"] if s["title"] == "Remembers")["items"]
    assert [m["text"] for m in after] == [m["text"] for m in shown]


def test_reached_goals_are_counted_not_kept():
    from agents.strategy import Goal, GoalType
    sim, roles = make_world()
    goals = sim.strategy_manager
    before = goals.get_statistics()["total_completed_goals"]
    for i in range(3):
        goals.add_goal("someone", Goal(id=f"g{i}", goal_type=GoalType.SURVIVE, description="live"))
        goals.complete_goal("someone", f"g{i}")
    assert goals.get_statistics()["total_completed_goals"] == before + 3
    assert not goals.get_agent_goals("someone")
    assert not hasattr(goals, "completed_goals")


def test_a_pair_remembers_only_their_last_few_meetings():
    from social.relationships import HISTORY_KEPT
    sim, roles = make_world()
    a, b = roles["actor"], roles["partner"]
    from social.relationships import RelationshipType
    rel = sim.relationship_manager.get_relationship(a.id, b.id) \
        or sim.relationship_manager.create_relationship(a.id, b.id, RelationshipType.FRIENDSHIP)
    for i in range(60):
        rel.add_interaction("talk", "good")
    assert len(rel.history) == HISTORY_KEPT


def test_a_world_saved_before_this_is_laid_to_rest_when_loaded():
    from agents.strategy import Goal, GoalType
    from social.relationships import HISTORY_KEPT
    sim, roles = make_world()
    a = roles["actor"]
    _fill_mind(a)
    a.alive, a.death_recorded = False, True          # died in an older version: nothing trimmed
    goals = sim.strategy_manager
    del goals.goals_completed
    goals.completed_goals = {"x": [Goal(id="g", goal_type=GoalType.SURVIVE, description="live")] * 4}
    rel = next(iter(sim.relationship_manager.relationships.values()), None)
    if rel is not None:
        rel.history = [{"type": "talk", "outcome": "good"}] * 50
    sim.ensure_newer_systems()
    assert a.last_perception == {} and len(a.memory_stream.records) <= 6
    assert goals.goals_completed == 4 and not hasattr(goals, "completed_goals")
    if rel is not None:
        assert len(rel.history) == HISTORY_KEPT


def test_the_living_are_everyone_alive_in_order_and_include_the_newborn():
    sim, roles = make_world()
    a, b, c = roles["actor"], roles["partner"], roles["sick"]
    world = sim.world
    assert world.living() == [p for p in world.agents if p.alive]
    c.alive = False                               # died this tick: still listed, callers check alive
    assert c in world.living()
    from agents.agent import Agent, Gender
    child = Agent(gender=Gender.FEMALE)
    world.agents.append(child)                    # born this tick: seen at once
    assert child in world.living() and c not in world.living()
    world.time.current_tick += 1
    assert world.living() == [p for p in world.agents if p.alive]
    del a, b
