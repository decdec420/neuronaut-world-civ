"""
Founding a government takes people who'd follow (engine/handlers/governance.py
FOLLOW_LIKING, MIN_FOLLOWERS). On day 1 of a dawn world nobody knew anybody,
so every agent who chose to govern founded a government of one: ten on days
1-2, none after, three of them still one person with laws of their own on
day 60. Joining someone you like is unchanged.

    python3 -m pytest tests/test_governance_founding.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_reachability import make_world, quiet  # noqa: E402


def _govern(sim):
    from agents.agent import ActionType
    return sim._handler_registry.get_handler(ActionType.GOVERN)


def _set_liking(sim, who, strength):
    for rel in sim.relationship_manager.get_agent_relationships(who.id):
        rel.strength = strength


def test_nobody_founds_a_government_of_one():
    from agents.agent import Action, ActionType
    with quiet():
        sim, roles = make_world()
    loner = roles["neighbour"]
    _set_liking(sim, loner, 0.1)                 # knows people, but not well
    ok, why = _govern(sim).validate(loner, Action(ActionType.GOVERN))
    assert not ok and "Nobody would follow" in why
    assert not sim.governance_manager.governments


def test_people_who_like_you_make_founding_possible():
    from agents.agent import Action, ActionType
    with quiet():
        sim, roles = make_world()
    founder = roles["actor"]                      # liked by partner, neighbour and the sick one
    handler = _govern(sim)
    assert len(handler._would_follow(founder)) >= 2
    assert handler.validate(founder, Action(ActionType.GOVERN))[0]
    with quiet():
        result = handler.execute(founder, Action(ActionType.GOVERN))
    assert result.success and result.metadata.get("founded")
    # Those who follow are free to join: liking the founder draws them in
    follower = roles["neighbour"]
    _set_liking(sim, follower, 0.1)               # no followers of their own
    assert handler.validate(follower, Action(ActionType.GOVERN))[0]
    with quiet():
        joined = handler.execute(follower, Action(ActionType.GOVERN))
    assert joined.metadata.get("joined") and joined.metadata["government_id"] == result.metadata["government_id"]


def test_followers_already_governed_dont_count():
    with quiet():
        sim, roles = make_world()
    from world.governance import GovernmentType
    handler = _govern(sim)
    founder = roles["actor"]
    before = handler._would_follow(founder)
    gov = sim.governance_manager.agent_forms_government(roles["partner"].id, "Elsewhere", GovernmentType.COUNCIL)
    sim.governance_manager.agent_joins_government(roles["neighbour"].id, gov.id)
    after = handler._would_follow(founder)
    assert roles["partner"].id in before and roles["partner"].id not in after
    assert roles["neighbour"].id not in after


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
