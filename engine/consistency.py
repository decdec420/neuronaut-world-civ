"""
Checks that the world's records agree with themselves: things a viewer would
spot as wrong (a child born after its mother died, a father too young, an
age that doesn't match the days lived). Read-only; used by
scripts/world_audit.py and tests.
"""

from typing import List

PREGNANCY_TICKS_SLACK = 12      # an hour or two either side: deaths and births land within a tick


def family_faults(sim) -> List[str]:
    """Everyone born in the world: their age matches the time they have
    lived, their mother was alive to bear them and their father to conceive
    them, and both were old enough."""
    from life.family import ADULT_AGE, PREGNANCY_YEARS
    tpy = sim.config.ticks_per_life_year
    now = sim.world.time.current_tick
    by_id = {a.id: a for a in sim.world.agents}
    faults = []

    def end_of(p):
        return p.death_tick if (not p.alive and p.death_tick is not None) else now

    for a in sim.world.agents:
        if not (a.mother_id or a.father_id):
            continue                      # founders: no birth in this world to check
        born = end_of(a) - a.ticks_lived
        if abs(a.age - a.ticks_lived / tpy) > 1.01:
            faults.append(f"{a.name} is {a.age} but has lived {a.ticks_lived / tpy:.1f} years")
        for role, pid in (("mother", a.mother_id), ("father", a.father_id)):
            if not pid:
                continue
            p = by_id.get(pid)
            if p is None:
                faults.append(f"{a.name}'s {role} is nowhere in the world")
                continue
            at_birth = p.age - (end_of(p) - born) / tpy
            if at_birth < ADULT_AGE:
                faults.append(f"{a.name}'s {role} {p.name} was {at_birth:.0f} when {a.name} was born")
            needed_until = born if role == "mother" else born - int(PREGNANCY_YEARS * tpy)
            if not p.alive and p.death_tick is not None and p.death_tick < needed_until - PREGNANCY_TICKS_SLACK:
                faults.append(f"{a.name}'s {role} {p.name} died before {a.name} was "
                              f"{'born' if role == 'mother' else 'conceived'}")
    return faults
