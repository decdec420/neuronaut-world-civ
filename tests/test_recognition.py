"""
Recognition is acknowledgement by others and growth is learning (Round 13):
nothing eased either before know-how and buildings, so both sat at their top.
A lesson that takes, a story someone listens to, guests who come and being the
first to work something out ease recognition; learning eases growth.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_capabilities import act  # noqa: E402
from test_knowhow import dawn_world  # noqa: E402
from test_reachability import make_world  # noqa: E402
from engine.psychology import NeedType  # noqa: E402


def level(agent, need):
    return agent.needs.needs[need].level


def test_learning_eases_growth_and_a_first_brings_recognition():
    sim, roles = dawn_world()
    a, b = roles["actor"], roles["partner"]
    for agent in (a, b):
        agent.needs.needs[NeedType.GROWTH].level = 1.0
        agent.needs.needs[NeedType.RECOGNITION].level = 1.0
    sim.knowhow.learn(a, "fire", "insight", 10)          # the first in the world
    assert level(a, NeedType.GROWTH) < 1.0 and level(a, NeedType.RECOGNITION) < 1.0
    sim.knowhow.learn(b, "fire", "watched", 11)          # picked up: growth, no recognition
    assert level(b, NeedType.GROWTH) < 1.0 and level(b, NeedType.RECOGNITION) == 1.0


def test_a_lesson_that_takes_eases_the_teachers_recognition():
    sim, roles = dawn_world()
    a, b = roles["actor"], roles["partner"]
    sim.knowhow.learn(a, "fire", "insight", 1)
    a.needs.needs[NeedType.RECOGNITION].level = 1.0
    b.location = a.location
    taught = False
    for _ in range(40):
        result = act(sim, a, "teach", target=b)
        if result.metadata.get("knowhow") and "Taught" in result.message:
            taught = True
            break
    assert taught and level(a, NeedType.RECOGNITION) < 1.0


def test_a_story_someone_listens_to_eases_the_tellers_recognition():
    sim, roles = make_world()
    a, b = roles["actor"], roles["partner"]
    a.needs.needs[NeedType.RECOGNITION].level = 1.0
    assert act(sim, a, "tell_story", target=b).success
    assert abs(level(a, NeedType.RECOGNITION) - 0.85) < 1e-9


def test_a_host_is_recognized_by_the_guests_who_came():
    sim, roles = make_world()
    a, b, d = roles["actor"], roles["partner"], roles["neighbour"]
    from world.gatherings import Gathering
    g = Gathering(id="g1", organizer=a.id, organizer_name=a.name, kind="feast", place="the clearing",
                  x=a.location.x, y=a.location.y, start=10, end=20)
    g.attendees = {a.id, b.id, d.id}
    sim.gatherings.upcoming[g.id] = g
    a.needs.needs[NeedType.RECOGNITION].level = 1.0
    sim.gatherings.update(20)
    assert abs(level(a, NeedType.RECOGNITION) - 0.8) < 1e-9     # two guests
