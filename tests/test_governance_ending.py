"""
Governments: anyone may found one, alone if they like (no rule asks for
followers: that was tried and taken out, agents are free); the last living
citizen of a government can join the government of someone they like, and
theirs ends and its laws lapse (engine/handlers/governance.py,
world/governance.py agent_leaves_for). The panel and the Chronicle say how
it ended.

    python3 -m pytest tests/test_governance_ending.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_reachability import make_world, quiet  # noqa: E402


def _govern(sim):
    from agents.agent import ActionType
    return sim._handler_registry.get_handler(ActionType.GOVERN)


def test_anyone_may_found_a_government_even_alone():
    """Founding is the agent's own choice: someone nobody knows can still
    found one (a guard against gating it again)."""
    from agents.agent import Action, ActionType
    with quiet():
        sim, roles = make_world()
    loner = roles["neighbour"]
    for rel in list(sim.relationship_manager.get_agent_relationships(loner.id)):
        rel.strength = 0.0                       # likes nobody, liked by nobody
    handler = _govern(sim)
    assert handler.validate(loner, Action(ActionType.GOVERN))[0]
    with quiet():
        result = handler.execute(loner, Action(ActionType.GOVERN))
    assert result.success and result.metadata.get("founded")
    assert sim.governance_manager.get_agent_government(loner.id).citizens == {loner.id}


def test_the_last_of_a_government_joins_someone_they_like_and_it_ends():
    from agents.agent import Action, ActionType
    from world.governance import GovernmentType
    with quiet():
        sim, roles = make_world()
    gm = sim.governance_manager
    handler = _govern(sim)
    lone, liked = roles["neighbour"], roles["actor"]
    theirs = gm.agent_forms_government(lone.id, "Of One", GovernmentType.OLIGARCHY)
    own_law = gm.agent_creates_law(lone.id, theirs.id, "No fight", "Nobody may fight.", prohibition="fight")
    other = gm.agent_forms_government(liked.id, "Of Many", GovernmentType.COUNCIL)
    gm.agent_joins_government(roles["partner"].id, other.id)
    assert own_law in gm.laws_binding(lone.id)
    with quiet():
        result = handler.execute(lone, Action(ActionType.GOVERN))
    assert result.metadata.get("joined") and result.metadata.get("left") == theirs.id
    assert lone.id in other.citizens and not theirs.active
    assert gm.get_agent_government(lone.id) is other
    # its history says how it ended, by name, and the person opens
    from engine.details import government as gov_view
    view = gov_view(sim, theirs.id)
    timeline = next(sec["timeline"] for sec in view["sections"] if "timeline" in sec)
    assert "the last of its citizens, joined Of Many" in timeline[0]["text"], timeline
    assert {"kind": "government", "id": other.id, "label": "Of Many"} in timeline[0]["links"] or \
        any(l.get("id") == other.id for l in timeline[0]["links"]), timeline[0]["links"]
    assert view["title"].endswith("(ended)") and view["summary"].startswith("It ended when")
    # its law no longer binds anyone, and says so; its leader is the last one
    assert own_law not in gm.laws_binding(lone.id)
    facts = {f["label"]: f["value"] for f in view["facts"]}
    assert facts["Laws in force"] == "0" and "Last led by" in facts and "Approval" not in facts
    from engine.details import law as law_view
    status = {f["label"]: f["value"] for f in law_view(sim, own_law.id)["facts"]}["Status"]
    assert status == "lapsed: its government ended"


def test_a_government_with_others_alive_is_not_left():
    from agents.agent import Action, ActionType
    from world.governance import GovernmentType
    with quiet():
        sim, roles = make_world()
    gm = sim.governance_manager
    mine = gm.agent_forms_government(roles["neighbour"].id, "Two", GovernmentType.OLIGARCHY)
    gm.agent_joins_government(roles["sick"].id, mine.id)
    gm.agent_forms_government(roles["actor"].id, "Elsewhere", GovernmentType.COUNCIL)
    with quiet():
        result = _govern(sim).execute(roles["neighbour"], Action(ActionType.GOVERN))
    assert not result.metadata.get("left") and mine.active


def test_the_chronicle_says_how_it_ended():
    from world.governance import GovernmentType
    with quiet():
        sim, roles = make_world()
    gm = sim.governance_manager
    lone = roles["neighbour"]
    theirs = gm.agent_forms_government(lone.id, "Of One", GovernmentType.OLIGARCHY)
    other = gm.agent_forms_government(roles["actor"].id, "Of Many", GovernmentType.COUNCIL)
    sim.annals.observe(sim, 5)
    sim.world.time.current_tick = 9
    gm.agent_leaves_for(lone.id, theirs.id, other.id)
    sim.annals.observe(sim, 11)
    texts = [h["text"] for h in sim.annals.days[1]["happenings"] if h["kind"] == "fell"]
    assert f"Of One ended: its last citizen, {lone.name}, joined Of Many" in texts, texts
