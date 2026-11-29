"""
Scenarios: worlds that begin differently.

A scenario is a JSON file in scenarios/: the map, the age the world begins in,
and the societies that land on it. Each society has its people, where they
land, how they lean (personality), the government and laws they arrive with
(a tax rate, say), a faith or none, and what they already know how to do.

These are starting conditions only. What happens after (who prospers, who
mixes, whose ways spread, whose faith lasts) is up to the people (CLAUDE.md:
the agents are in charge). A society is who someone's people were: children
belong to their mother's society, as the founders' lineage, while government
and faith are whatever each person chooses later.

    SCENARIO=two_ways python main.py                 # a new world from scenarios/two_ways.json
    python3 scripts/make_world.py --scenario two_ways --days 300
"""

import json
import os
import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENARIO_DIR = os.path.join(ROOT, "scenarios")

TRAITS = ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism", "risk_taking",
          "aggression", "sexuality", "ambition", "creativity", "empathy", "rationality")
MAPS = ("open", "island")
STARTS = ("dawn", "settlers")
LANDINGS = ("west", "east", "north", "south", "middle")
LEANING_PULL = 0.6      # how far a society's leaning moves each person's trait toward it


class ScenarioError(ValueError):
    pass


@dataclass
class Society:
    name: str
    color: str = "#94a3b8"
    people: int = 12
    landing: object = "middle"                 # one of LANDINGS, or [x, y]
    leanings: Dict[str, float] = field(default_factory=dict)
    government: Optional[Dict] = None          # {"type": "democracy", "name": ..., "taxes": 0.3}
    faith: Optional[Dict] = None               # {"type": "monotheism"}
    knows: object = None                       # at the dawn: know-how they already have; "all"
    about: str = ""

    def to_dict(self) -> Dict:
        return {"name": self.name, "color": self.color, "people": self.people, "landing": self.landing,
                "leanings": dict(self.leanings), "government": self.government, "faith": self.faith,
                "knows": self.knows, "about": self.about}


@dataclass
class Scenario:
    id: str
    name: str
    about: str = ""
    start: str = "dawn"
    map: str = "island"
    max_population: Optional[int] = None
    societies: List[Society] = field(default_factory=list)

    def summary(self) -> Dict:
        """What the world keeps of its scenario (saved with it)."""
        return {"id": self.id, "name": self.name, "about": self.about, "start": self.start, "map": self.map,
                "max_population": self.max_population, "societies": [s.to_dict() for s in self.societies]}


def _check(scenario: Scenario) -> Scenario:
    from world.knowhow import KNOWHOW
    from world.governance import GovernmentType
    from world.religion import ReligionType
    if scenario.start not in STARTS:
        raise ScenarioError(f"start must be one of {STARTS}, not {scenario.start!r}")
    if scenario.map not in MAPS:
        raise ScenarioError(f"map must be one of {MAPS}, not {scenario.map!r}")
    if not scenario.societies:
        raise ScenarioError("a scenario needs at least one society")
    names = [s.name for s in scenario.societies]
    if len(set(names)) != len(names):
        raise ScenarioError(f"society names must differ: {names}")
    for s in scenario.societies:
        if not (1 <= s.people <= 200):
            raise ScenarioError(f"{s.name}: people must be 1-200")
        if not (s.landing in LANDINGS or (isinstance(s.landing, list) and len(s.landing) == 2)):
            raise ScenarioError(f"{s.name}: landing must be one of {LANDINGS} or [x, y]")
        for trait, value in s.leanings.items():
            if trait not in TRAITS:
                raise ScenarioError(f"{s.name}: no trait {trait!r} (traits: {', '.join(TRAITS)})")
            if not (0.0 <= float(value) <= 1.0):
                raise ScenarioError(f"{s.name}: {trait} must be 0-1")
        if s.government is not None:
            kind = s.government.get("type", "council")
            if kind not in {t.value for t in GovernmentType} - {"anarchy"}:
                raise ScenarioError(f"{s.name}: no government type {kind!r}")
            taxes = s.government.get("taxes", 0)
            if not (0.0 <= float(taxes) <= 0.9):
                raise ScenarioError(f"{s.name}: taxes must be 0-0.9")
        if s.faith is not None and s.faith.get("type", "animism") not in {t.value for t in ReligionType}:
            raise ScenarioError(f"{s.name}: no faith type {s.faith.get('type')!r}")
        if isinstance(s.knows, list):
            unknown = [k for k in s.knows if k not in KNOWHOW]
            if unknown:
                raise ScenarioError(f"{s.name}: no know-how {unknown} (see world/knowhow.py)")
        elif s.knows not in (None, "all"):
            raise ScenarioError(f"{s.name}: knows must be a list of know-how or \"all\"")
    return scenario


def parse(scenario_id: str, data: Dict) -> Scenario:
    try:
        societies = [Society(**s) for s in data.get("societies", [])]
        scenario = Scenario(id=scenario_id, name=data.get("name", scenario_id), about=data.get("about", ""),
                            start=data.get("start", "dawn"), map=data.get("map", "island"),
                            max_population=data.get("max_population"), societies=societies)
    except TypeError as e:
        raise ScenarioError(f"{scenario_id}: {e}") from e
    return _check(scenario)


def load(scenario_id: str) -> Scenario:
    """A scenario from scenarios/<id>.json (or a path to a JSON file)."""
    path = scenario_id if scenario_id.endswith(".json") else os.path.join(SCENARIO_DIR, f"{scenario_id}.json")
    if not os.path.exists(path):
        raise ScenarioError(f"no scenario {scenario_id!r} (looked for {path})")
    with open(path) as f:
        data = json.load(f)
    return parse(os.path.splitext(os.path.basename(path))[0], data)


def available() -> List[Scenario]:
    out = []
    for name in sorted(os.listdir(SCENARIO_DIR)) if os.path.isdir(SCENARIO_DIR) else []:
        if name.endswith(".json"):
            try:
                out.append(load(name[:-5]))
            except (ScenarioError, ValueError):
                continue
    return out


# -- beginning a world from a scenario -------------------------------------------------

def lean(personality, leanings: Dict[str, float]) -> None:
    """Move each trait toward the society's leaning, keeping who the person
    was: a leaning is where the society's people tend to be, not a mould."""
    for trait, target in leanings.items():
        own = getattr(personality, trait)
        setattr(personality, trait, max(0.0, min(1.0, own + (float(target) - own) * LEANING_PULL)))


def landing_point(world_map, landing) -> "Position":
    """Where a society lands: a named side of the map, or [x, y]; the nearest
    dry mainland to it."""
    from agents.agent import Position
    w, h = world_map.width, world_map.height
    if isinstance(landing, list):
        x, y = float(landing[0]), float(landing[1])
    else:
        ring = getattr(world_map, "island_ring", None)        # (cx, cy, radius of the middle of the land)
        cx, cy, r = ring if ring else (w / 2, h / 2, w * 0.3)
        x, y = {"west": (cx - r, cy), "east": (cx + r, cy), "north": (cx, cy - r),
                "south": (cx, cy + r), "middle": (cx, cy)}[landing]
    return world_map.nearest_mainland(x, y)


def place_near(world_map, centre, spread: float = 5.0) -> "Position":
    from agents.agent import Position
    for _ in range(200):
        x, y = centre.x + random.uniform(-spread, spread), centre.y + random.uniform(-spread, spread)
        if world_map.is_mainland(x, y):
            return Position(x, y)
    return Position(centre.x, centre.y)


def found_institutions(sim, society: Society, members: List) -> None:
    """The government (with its laws) and faith a society arrives with, its
    members citizens and followers from the first day. The first of them
    leads and preaches; elections, laws and conversions after are theirs."""
    if not members:
        return
    first = members[0]
    if society.government is not None:
        from world.governance import GovernmentType
        gm = sim.governance_manager
        spec = society.government
        gov = gm.agent_forms_government(first.id, spec.get("name") or f"{society.name}'s Government",
                                        GovernmentType(spec.get("type", "council")))
        for person in members[1:]:
            gm.agent_joins_government(person.id, gov.id)
        taxes = float(spec.get("taxes", 0) or 0)
        if taxes > 0:
            from economy.taxation import TaxType
            say = gov.government_type in (GovernmentType.DEMOCRACY, GovernmentType.COUNCIL)
            policy = sim.economy.taxation.enact_tax_policy(TaxType.WEALTH_TAX, taxes, gov.leader_id, say, 0)
            policy.government_id = gov.id
            law = gm.agent_creates_law(creator_id=first.id, government_id=gov.id, name="Tax",
                                       description=f"Citizens pay {taxes:.0%} of their wealth to {gov.name}.",
                                       requirement='pay_tax')
            if law is not None:
                law.tax_policy_id = policy.id
        for text in spec.get("laws", []) or []:
            gm.agent_creates_law(creator_id=first.id, government_id=gov.id, name=str(text)[:40],
                                 description=str(text))
    if society.faith is not None:
        from world.religion import ReligionType
        religion = sim.religion
        faith = religion.found_religion(first.id, first.name, ReligionType(society.faith.get("type", "animism")), 0)
        if society.faith.get("name"):
            faith.name = str(society.faith["name"])
        for person in members[1:]:
            religion.convert_agent(person.id, faith.id)


def society_of(sim, agent) -> Optional[Dict]:
    name = getattr(agent, "society", None)
    scenario = getattr(sim, "scenario", None) or {}
    return next((s for s in scenario.get("societies", []) if s["name"] == name), None)
