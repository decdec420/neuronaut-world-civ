"""
The things people carry: what each is called, looks like and is for.

label(name)  a readable name. Experiments name what they make by how it was
             made (world/experimentation.py: "heat_water",
             "mixture_of_food_and_water"); this reads those back as words
             ("heated water", "mix of food and water").
icon(name)   a small picture for it.
uses(name)   what it is for, each with the action that uses it (the handlers
             that take it out of a pack; tests/test_items.py checks every
             action named here is one people can take).
"""

from typing import Dict, List, Optional, Tuple

# What each way of experimenting does to a thing, as a word before it
DONE = {
    "heat": "heated", "cool": "cooled", "pound": "pounded", "mix": "mixed", "layer": "layered",
    "weave": "woven", "compress": "pressed", "dissolve": "dissolved", "ferment": "fermented",
    "refine": "refined", "shape": "shaped", "sharpen": "sharpened", "observe": "studied",
}
MIXTURE = "mixture_of_"

NAMES = {
    "plant_fiber": "plant fibre", "metal_ore": "metal ore", "iron_ore": "iron ore", "copper_ore": "copper ore",
    "tin_ore": "tin ore", "gold_ore": "gold ore", "silver_ore": "silver ore", "refined_metal": "refined metal",
    "sharp_stone": "sharp stone", "advanced_alloy": "advanced alloy", "rocket_fuel": "rocket fuel",
}

ICONS = {
    "food": "🍖", "water": "💧", "wood": "🪵", "stone": "🪨", "clay": "🧱", "sand": "⏳",
    "plant_fiber": "🌿", "metal_ore": "⛏️", "iron_ore": "🔩", "copper_ore": "🟠", "tin_ore": "⚪",
    "gold_ore": "🟡", "silver_ore": "⚪", "hide": "🦌", "seeds": "🌱", "fire": "🔥", "ash": "🌫️",
    "pottery": "🏺", "bronze": "🥉", "copper": "🟠", "tin": "⚪", "iron": "⚙️", "steel": "🗡️",
    "refined_metal": "🔧", "glass": "🪟", "coal": "⚫", "charcoal": "⚫", "carbon": "⚫",
    "fabric": "🧵", "sharp_stone": "🔪", "tools": "🔨", "weapons": "⚔️", "medicine": "💊",
    "herbs": "🌿", "fish": "🐟", "meat": "🥩", "crops": "🌾", "grain": "🌾", "wealth": "🪙",
}
MIX_ICON = "🥣"
OTHER_ICON = "📦"


def _leaf(name: str) -> bool:
    return bool(name) and not name.startswith(MIXTURE) and "_and_" not in name


def _parse(name: str):
    """("mix", [parts]) | ("done", how, part) | ("thing", name), or None if
    the name can't be read this way."""
    if name.startswith(MIXTURE):
        rest = name[len(MIXTURE):]
        at = rest.find("_and_")
        while at > 0:
            a, b = _parse(rest[:at]), _parse(rest[at + 5:])
            if a is not None and b is not None:
                return ("mix", [a, b])
            at = rest.find("_and_", at + 1)
        return None
    how, _, rest = name.partition("_")
    if how in DONE and rest:
        part = _parse(rest)
        if part is not None:
            return ("done", how, part)
    return ("thing", name) if _leaf(name) else None


def _words(tree) -> str:
    kind = tree[0]
    if kind == "thing":
        return NAMES.get(tree[1], tree[1].replace("_", " "))
    if kind == "done":
        how, part, times = tree[1], tree[2], 1
        while part[0] == "done" and part[1] == how:          # heat_heat_food: twice heated
            part, times = part[2], times + 1
        if times > 2:
            return f"{_words(part)} {DONE[how]} {times} times"
        return f"{'twice ' if times == 2 else ''}{DONE[how]} {_words(part)}"
    # A mix of mixes is one mix of everything in it
    parts: List[str] = []

    def gather(t):
        if t[0] == "mix":
            for sub in t[1]:
                gather(sub)
        elif _words(t) not in parts:
            parts.append(_words(t))
    gather(tree)
    return "mix of " + (parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1])


def label(name: str) -> str:
    """A readable name for anything people carry or make."""
    name = str(name or "")
    tree = _parse(name)
    return _words(tree) if tree is not None else name.replace("_", " ")


def title(name: str) -> str:
    text = label(name)
    return text[:1].upper() + text[1:]


def made_from(name: str) -> Optional[str]:
    """What an experiment's product was made from (its first thing), if its
    name says so: "heat_water" -> "water"."""
    tree = _parse(str(name or ""))
    while tree is not None and tree[0] == "done":
        tree = tree[2]
    return tree[1] if tree is not None and tree[0] == "thing" and tree[1] != name else None


def icon(name: str) -> str:
    name = str(name or "")
    if name in ICONS:
        return ICONS[name]
    tree = _parse(name)
    while tree is not None and tree[0] == "done":
        tree = tree[2]
    if tree is not None and tree[0] == "mix":
        return MIX_ICON
    base = made_from(name)
    return ICONS.get(base, OTHER_ICON) if base else OTHER_ICON


# -- what things are for ---------------------------------------------------------------

def _building_uses(name: str) -> List[Tuple[str, str]]:
    from world.dynamic_buildings import BASE_MATERIALS_BY_PURPOSE
    purposes = [p.replace("_", " ") for p, needs in BASE_MATERIALS_BY_PURPOSE.items() if name in needs]
    if not purposes:
        return []
    return [(f"Building: {', '.join(purposes[:-1]) + ' and ' + purposes[-1] if len(purposes) > 1 else purposes[0]} "
             "buildings need it (how much grows with the age)", "build")]


def _fixed_uses(name: str) -> List[Tuple[str, str]]:
    """Uses written into the actions themselves (the handlers named)."""
    from engine.handlers.energy import PLANT_STONE, PLANT_WOOD
    from engine.handlers.repair import MATERIALS as REPAIR_WITH, REPAIR_MATERIALS
    from world import infrastructure as infra
    out: List[Tuple[str, str]] = []
    if name == "food":
        out += [("Eating it eases hunger", "eat"), ("Feeding a hungry child", "care_for_child"),
                ("Spoils if it is kept: about 0.5% a tick", "")]
    if name == "water":
        out += [("Drinking it eases thirst", "drink"), ("Giving a thirsty child water", "care_for_child"),
                ("Evaporates if it is kept: about 0.3% a tick", "")]
    if name in ("stone", "wood"):
        out.append((f"A fire pit or furnace: {PLANT_STONE} stone and {PLANT_WOOD} wood", "build_power_plant"))
        out.append(("A temple for a faith: 5 stone and 5 wood", "build_temple"))
    if name in infra.WELL_COST:
        out.append(("A well: " + " and ".join(f"{q} {label(i)}" for i, q in infra.WELL_COST.items()), "dig_well"))
    if name == "stone":
        out.append((f"Paving roads: {infra.ROAD_STONE_PER_TILE} a tile", "build_road"))
    if name in REPAIR_WITH:
        out.append((f"Mending damaged buildings: {REPAIR_MATERIALS} of wood, stone or clay a repair", "repair"))
    if name == "wood":
        out += [("Smelting: 3 wood with 1 iron ore makes 2 iron", "smelt_ore"),
                ("Irrigating a farm", "tend_crops")]
    if name == "iron_ore":
        out.append(("Smelting: 1 with 3 wood makes 2 iron", "smelt_ore"))
    if name in infra.FUELS:
        out.append(("Fuel: keeps street lights burning, and fires glassmaking", "build_streetlight"))
    if name == "glass":
        out.append(("A street light needs a pane of it", "build_streetlight"))
    posts = dict(infra.LIGHT_POSTS)
    if name in posts:
        out.append((f"A street light's post: {posts[name]} {label(name)}", "build_streetlight"))
    refined = {"iron_ore": "iron", "metal_ore": "copper", "sand": "glass (with something to burn)"}
    if name in refined:
        out.append((f"Refined into {refined[name]}", "refine_material"))
    if name in ("iron", "coal", "charcoal", "wood"):
        out.append(("Steel: iron with something to burn", "create_alloy"))
    if name in ("copper", "tin"):
        out.append(("Bronze: 3 copper with tin", "create_alloy"))
    if name == "seeds":
        out.append(("Planting crops", "plant_crops"))
    return out


def uses(name: str) -> List[Tuple[str, str]]:
    """(what it's for, the action that uses it; '' for what happens on its own)."""
    out = _fixed_uses(name) + _building_uses(name)
    out.append(("Experimenting: heated, pressed, shaped, mixed with other things, it may become something new",
                "experiment"))
    out.append(("Trading: anything people carry can change hands", "trade"))
    return out
