"""
The world's records agree with themselves (engine/consistency.py): ages
match the days lived, and every parent was alive and grown at the birth.

    python3 -m pytest tests/test_consistency.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_reachability import make_world  # noqa: E402


def _born(sim, mother, father, days_ago):
    tpy = sim.config.ticks_per_life_year
    sim.world.time.current_tick = 500                         # born on day 4
    mother.is_pregnant, mother.pregnancy_partner_id = True, father.id
    child = sim.lifecycle_manager.deliver_baby(mother, sim.world.time.current_tick)
    sim.world.time.current_tick += days_ago * tpy
    child.ticks_lived, child.age = days_ago * tpy, days_ago
    for parent in (mother, father):
        parent.age += days_ago
    return child


def test_a_family_that_adds_up_has_no_faults():
    from engine.consistency import family_faults
    sim, roles = make_world()
    mother, father = roles["partner"], roles["actor"]
    if mother.gender.value != "female":
        mother, father = father, mother
    _born(sim, mother, father, 10)
    assert family_faults(sim) == []


def test_faults_a_viewer_would_spot_are_found():
    from engine.consistency import family_faults
    sim, roles = make_world()
    mother, father = roles["partner"], roles["actor"]
    if mother.gender.value != "female":
        mother, father = father, mother
    child = _born(sim, mother, father, 10)
    child.age = 30                                            # age disagrees with the days lived
    mother.alive, mother.death_tick = False, 5                # died before the birth
    faults = family_faults(sim)
    assert any("has lived" in f for f in faults)
    assert any("died before" in f and "born" in f for f in faults)


def test_the_dead_leave_their_faith_and_government_which_pass_on_or_end():
    from test_capabilities import act, befriend
    sim, roles = make_world()
    a, b, c, d = roles["actor"], roles["partner"], roles["sick"], roles["neighbour"]
    a.personality.aggression = 0.1
    act(sim, a, "govern")
    gm = sim.governance_manager
    gov = gm.get_agent_government(a.id)
    befriend(sim, b, a)
    gm.agent_joins_government(b.id, gov.id)
    act(sim, c, "worship")
    faith = sim.religion.get_agent_religion(c.id)
    a.alive, a.death_cause = False, "old age"
    c.alive, c.death_cause = False, "old age"
    sim.lifecycle_manager.handle_deaths()
    assert a.id not in gov.citizens and gov.leader_id == b.id and gov.active   # passed on to the living
    assert c.id not in faith.followers
    assert any(kind == 'died' for _, kind, _ in faith.history)
    b.alive, b.death_cause = False, "old age"
    sim.lifecycle_manager.handle_deaths()
    assert not gov.active                                                    # nobody alive left in it
    del d
