"""
Knowledge lives in people and in writing (world/knowledge.py): you teach and
write down what you know, working something out again isn't a new piece of
knowledge, and what only the dead knew, never written down, is lost.

    python3 -m pytest tests/test_knowledge_records.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_reachability import make_world, quiet  # noqa: E402


def _record(sim, agent, name, kind="cautionary_tale", content=None):
    return sim.knowledge_system.create_knowledge(agent.id, kind, name, content or {"lesson": name})


def test_working_something_out_again_is_not_a_new_record():
    sim, roles = make_world()
    a, b = roles["actor"], roles["partner"]
    ks = sim.knowledge_system
    first = _record(sim, a, "Failed: heat with wood")
    assert _record(sim, a, "Failed: heat with wood") is first
    assert _record(sim, b, "Failed: heat with wood") is not first          # someone else's own
    clay = {"inputs": {"clay": 2}, "method": "heat", "output": "brick"}
    mud = {"inputs": {"mud": 3}, "method": "dry", "output": "brick"}
    brick = _record(sim, a, "How to make brick", "recipe", clay)
    assert _record(sim, a, "How to make brick", "recipe", dict(clay)) is brick
    assert _record(sim, a, "How to make brick", "recipe", mud) is not brick  # another way of making it
    assert len([r for r in ks.knowledge_records.values() if r.original_author == a.id]) == 3


def test_a_teacher_passes_on_what_they_know_and_only_that():
    from test_capabilities import act
    from agents.agent import Action, ActionType
    sim, roles = make_world()                     # settlers: know-how isn't taught, records are
    a, b, d = roles["actor"], roles["partner"], roles["neighbour"]
    ks = sim.knowledge_system
    ks.knowledge_records.clear()
    theirs = _record(sim, d, "How to find flint")
    handler = sim._handler_registry.get_handler(ActionType.TEACH)
    with quiet():
        ok, reason = handler.validate(a, Action(ActionType.TEACH, target_agent=b.id))
    assert not ok and "Nothing to teach" in reason   # what d knows isn't a's to pass on
    mine = _record(sim, a, "Where the reeds grow")
    result = act(sim, a, "teach", target=b)
    assert result.success and b.id in mine.known_by and b.id not in theirs.known_by


def test_people_write_down_what_they_know():
    from test_capabilities import act
    sim, roles = make_world()
    a = roles["actor"]
    ks = sim.knowledge_system
    ks.knowledge_records.clear()
    for i in range(30):                            # the world knows plenty; a knows one thing
        _record(sim, roles["neighbour"], f"Lesson {i}")
    mine = _record(sim, a, "Where the reeds grow")
    a.skills.learn_skill("literacy")
    a.skills.skills["literacy"].level = 0.6
    result = act(sim, a, "write")
    assert result.success, result.message
    doc = next(iter(ks.documents.values()))
    assert doc.knowledge_ids == [mine.id] and mine.transmission_method == "written"


def test_what_only_the_dead_knew_is_lost_unless_written_down():
    sim, roles = make_world()
    a, b, c = roles["actor"], roles["partner"], roles["sick"]
    ks = sim.knowledge_system
    ks.knowledge_records.clear()
    alone = _record(sim, c, "A cure for the cough")
    shared = _record(sim, c, "The way through the marsh")
    shared.known_by.add(b.id)
    written = _record(sim, c, "The old songs")
    from world.knowledge import WrittenDocument
    from datetime import datetime
    ks.documents["d"] = WrittenDocument(id="d", title="Songs", content="", author_id=c.id,
                                        written_date=datetime.now(), knowledge_ids=[written.id])
    c.alive, c.death_cause = False, "old age"
    sim.lifecycle_manager.handle_deaths()
    assert alone.id not in ks.knowledge_records
    assert shared.id in ks.knowledge_records and written.id in ks.knowledge_records
    assert ks.get_statistics()["lost_with_the_dead"] == 1
    del a
