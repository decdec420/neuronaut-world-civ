"""
The things people carry (world/items.py): readable names for what
experiments make, a picture for each, what each is for (only through actions
people can take), and a panel for each that opens from a person's pack.

    python3 -m pytest tests/test_items.py -q
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_reachability import make_world  # noqa: E402


def test_what_experiments_make_has_a_readable_name():
    from world.items import label, icon
    assert label("heat_water") == "heated water"
    assert label("mixture_of_food_and_water") == "mix of food and water"
    assert label("mixture_of_mixture_of_food_and_water_and_clay") == "mix of food, water and clay"
    assert label("heat_heat_food") == "twice heated food"
    assert label("compress_compress_compress_water") == "water pressed 3 times"
    assert label("shape_mixture_of_food_and_heat_water") == "shaped mix of food and heated water"
    assert label("plant_fiber") == "plant fibre" and label("refined_metal") == "refined metal"
    assert label("iron_ore") == "iron ore" and label("steel") == "steel"
    assert "_" not in label("mixture_of_compress_compress_water_and_mixture_of_food_and_mixture_of_compress_water_and_water")
    assert icon("wood") == "🪵" and icon("heat_water") == icon("water") and icon("mixture_of_food_and_water") == "🥣"


def test_every_use_is_through_an_action_people_can_take():
    from agents.agent import ActionType
    from world.items import ICONS, uses
    sim, _ = make_world()
    actions = {a.value for a in ActionType}
    registry = sim._handler_registry
    for name in sorted(ICONS):
        for text, action in uses(name):
            if not action:
                continue                                    # what happens on its own (spoiling)
            assert action in actions, f"{name}: '{text}' names {action}, which is no action"
            assert registry.get_handler(ActionType(action)) is not None, f"{name}: nothing carries out {action}"


def test_a_carried_thing_opens_from_a_persons_pack():
    from engine.details import describe
    sim, roles = make_world()
    a = roles["actor"]
    a.inventory.add_item("wood", 7)
    a.inventory.add_item("heat_water", 1)
    carrying = next(s for s in describe(sim, "agent", a.id)["sections"] if s["title"] == "Carrying")["items"]
    row = next(r for r in carrying if r["link"]["id"] == "heat_water")
    assert row["text"] == "heated water" and row["icon"] == "💧" and row["link"]["kind"] == "item"
    wood = describe(sim, "item", "wood")
    assert wood["title"] == "Wood" and wood["icon"] == "🪵"
    uses = next(s for s in wood["sections"] if s["title"] == "What it's for")["items"]
    assert any("well" in u["text"] for u in uses)
    carriers = next(s for s in wood["sections"] if s["title"] == "Who carries it")["items"]
    assert any(c["link"]["id"] == a.id for c in carriers)
    assert describe(sim, "item", "no_such_thing_anywhere") is None


def test_the_names_endpoint_and_the_item_panel(monkeypatch):
    from fastapi.testclient import TestClient
    from api import server
    monkeypatch.setattr(server, "BROADCAST_INTERVAL", 0.05)
    with TestClient(server.app) as client:
        server.simulation.paused = True
        names = client.get("/items").json()["items"]
        assert names["wood"] == {"label": "wood", "icon": "🪵"}
        assert all("_" not in v["label"] for v in names.values())
        panel = client.get("/details/item/wood").json()
        assert panel["kind"] == "item" and panel["sections"]
        assert client.get("/details/item/no_such_thing_anywhere").status_code == 404
