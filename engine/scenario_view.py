"""
How each society in a scenario is doing (GET /scenario): its people now and
over time, births and deaths, homes, what it knows, which governments and
faiths its people hold to now (whatever they arrived with), its land, what
it has built and invented, and how the societies have mixed.

Read-only: counts what the world holds; the annals (engine/annals.py) keep
each day's numbers for the chart.
"""

from collections import Counter
from typing import Dict, List

TICKS_PER_DAY = 144


def scenario_view(sim) -> Dict:
    scenario = getattr(sim, 'scenario', None)
    if not scenario:
        return {"active": False}
    from life import family
    agents = sim.world.agents
    gm, religion = sim.governance_manager, sim.religion
    territory = getattr(sim, 'territory', None)
    dbs = getattr(sim, 'dynamic_building_system', None)
    innovations = getattr(sim, 'innovation_manager', None)
    ledger = getattr(sim, 'knowhow', None)
    by_id = {a.id: a for a in agents}
    society_of = {a.id: getattr(a, 'society', None) for a in agents}

    def named(counter: Counter, kind: str, objects: Dict) -> List[Dict]:
        return [{"id": i, "name": objects[i].name, "people": n, "kind": kind}
                for i, n in counter.most_common(4) if i in objects]

    societies = []
    for spec in scenario.get('societies', []):
        name = spec['name']
        members = [a for a in agents if getattr(a, 'society', None) == name]
        alive = [a for a in members if a.alive]
        ids = {a.id for a in members}
        living_ids = {a.id for a in alive}
        adults = sum(1 for a in alive if family.is_adult(a))
        govs = Counter(g.id for g in (gm.get_agent_government(a.id) for a in alive) if g is not None)
        faiths = Counter(f.id for f in (religion.get_agent_religion(a.id) for a in alive) if f is not None)
        known = set()
        for a in alive:
            k = getattr(a, 'knowhow', None)
            if k is not None:
                known |= k
        land = [t for t in (territory.territories.values() if territory else []) if t.owner_id in living_ids]
        built = [b for b in (dbs.buildings.values() if dbs else [])
                 if b.is_complete and (getattr(b, 'builder_ids', set()) & ids or getattr(b, 'designer_id', None) in ids)]
        invented = [i for i in (innovations.innovations.values() if innovations else []) if i.discoverer_id in ids]
        partners_elsewhere = sum(1 for a in alive if a.partner_id and society_of.get(a.partner_id) not in (None, name))
        mixed_children = sum(1 for a in members if a.mother_id and a.father_id
                             and society_of.get(a.father_id) not in (None, name))
        from world.knowhow import KNOWHOW
        societies.append({
            "name": name, "color": spec.get('color'), "about": spec.get('about', ''), "landing": spec.get('landing'),
            "arrived": spec.get('people'), "people": len(alive), "adults": adults, "children": len(alive) - adults,
            "born": sum(1 for a in members if a.mother_id), "died": sum(1 for a in members if not a.alive),
            "generations": max((getattr(a, 'generation', 1) for a in members), default=1),
            "homes": sum(1 for a in alive if getattr(a, 'home_id', None)),
            "couples": len({tuple(sorted((a.id, a.partner_id))) for a in alive if a.partner_id}),
            "partners_from_elsewhere": partners_elsewhere, "children_of_two_peoples": mixed_children,
            "knows": None if ledger is None or not ledger.active else sorted(KNOWHOW[k].label for k in known if k in KNOWHOW),
            "governments": named(govs, "government", gm.governments),
            "faiths": named(faiths, "faith", religion.religions),
            "without_government": sum(1 for a in alive if gm.get_agent_government(a.id) is None),
            "without_faith": sum(1 for a in alive if religion.get_agent_religion(a.id) is None),
            "land_claims": len(land), "buildings": len(built), "inventions": len(invented),
            "wealth": round(sum(getattr(a, 'wealth', 0.0) for a in alive), 1),
            "arrived_with": {"government": spec.get('government'), "faith": spec.get('faith'),
                             "knows": spec.get('knows'), "leanings": spec.get('leanings')},
        })

    annals = getattr(sim, 'annals', None)
    series = []
    for day in sorted(getattr(annals, 'days', {}) or {}):
        end = annals.days[day].get('end') or {}
        if end.get('societies') is not None:
            series.append({"day": day, "people": dict(end['societies'])})
    return {
        "active": True, "id": scenario.get('id'), "name": scenario.get('name'), "about": scenario.get('about', ''),
        "map": scenario.get('map'), "start": scenario.get('start'),
        "day": sim.world.time.current_tick // TICKS_PER_DAY + 1,
        "societies": societies, "series": series,
        "others": sum(1 for a in agents if a.alive and getattr(a, 'society', None) is None),
    }


def scenarios_list() -> List[Dict]:
    from world import scenarios
    return [{"id": s.id, "name": s.name, "about": s.about, "start": s.start, "map": s.map,
             "societies": [{"name": x.name, "color": x.color, "people": x.people, "about": x.about}
                           for x in s.societies]}
            for s in scenarios.available()]
