"""
Invariants a world must hold to be worth watching, checked without running one
(the running checks are scripts/world_audit.py and scripts/dashboard_check.js).

A need nothing can ease sits at its top for good: it weighs on mood and on
what an AI mind is told it lacks, and nothing the agent does helps. Recognition
was such a need until Round 13 (at its top 95% of the time). These tests fail
when a need has no remedy, so the next one is found here, not by a viewer.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.utility_brain import ACTION_NEEDS  # noqa: E402
from engine.psychology import NeedType  # noqa: E402
from world.knowhow import NEEDED_FOR  # noqa: E402

# Needs eased by what happens to people rather than by an action of their own,
# with where it happens (they also count as having a remedy)
EASED_WITHOUT_AN_ACTION = {
    NeedType.GROWTH: "learning anything: insight, watching, a lesson (world/knowhow.py learn)",
    NeedType.RECOGNITION: "guests who come, being first to work something out (world/gatherings.py, world/knowhow.py)",
}
# At the dawn, needs whose remedies all need know-how someone must work out first
WAIT_FOR_KNOWHOW_AT_THE_DAWN = {
    NeedType.SHELTER: "building a shelter needs the shelter know-how, usually worked out in the first weeks",
    NeedType.GROWTH: "its actions need know-how; learning itself eases it (above)",
}


def remedies(need):
    return sorted(action for action, eased in ACTION_NEEDS.items() if need in eased)


def test_every_need_can_be_eased_by_something():
    closed = [n.value for n in NeedType if not remedies(n) and n not in EASED_WITHOUT_AN_ACTION]
    assert not closed, f"nothing eases {closed}: give them a remedy in an action, or list where they are eased"


def test_at_the_dawn_every_need_has_a_remedy_anyone_can_use_or_a_reason():
    without = []
    for need in NeedType:
        innate = [a for a in remedies(need) if NEEDED_FOR.get(a) is None]
        if not innate and need not in WAIT_FOR_KNOWHOW_AT_THE_DAWN:
            without.append(f"{need.value} (eased only by {remedies(need)})")
    assert not without, ("at the dawn nothing anyone knows how to do eases: " + "; ".join(without)
                         + ". Open a remedy, or say in WAIT_FOR_KNOWHOW_AT_THE_DAWN why it waits")


def test_the_reasons_given_are_still_true():
    """A need listed as waiting for know-how that has an innate remedy now
    shouldn't stay listed (the list would hide the next closed need)."""
    stale = [n.value for n in WAIT_FOR_KNOWHOW_AT_THE_DAWN
             if [a for a in remedies(n) if NEEDED_FOR.get(a) is None]]
    assert not stale, f"these have an innate remedy now; take them off the list: {stale}"
