"""
The record of trades between people: who gave what to whom, for what, and
when (barter, or coins once someone has minted them). The Society tab shows
it; nothing that decides reads it. The newest are kept in full (KEEP), all
are counted.
"""

from collections import Counter, deque
from typing import Dict, Optional

KEEP = 300


class TradeLedger:
    def __init__(self):
        self.recent = deque(maxlen=KEEP)
        self.total = 0
        self.barters = 0
        self.for_coins = 0
        self.coins_paid = 0.0
        self.goods = Counter()        # item -> units that changed hands
        self.traders = Counter()      # agent id -> trades taken part in

    def note(self, tick: int, buyer, seller, got: str, got_qty: int,
             gave: Optional[str] = None, gave_qty: int = 0, coins: float = 0.0) -> None:
        self.total += 1
        if gave is not None:
            self.barters += 1
            self.goods[gave] += gave_qty
        else:
            self.for_coins += 1
            self.coins_paid += coins
        self.goods[got] += got_qty
        self.traders[buyer.id] += 1
        self.traders[seller.id] += 1
        self.recent.append({"tick": tick, "buyer": buyer.id, "seller": seller.id, "got": got, "got_qty": got_qty,
                            "gave": gave, "gave_qty": gave_qty, "coins": round(coins, 2)})

    def view(self, sim, recent: int = 25) -> Dict:
        from world.items import label, icon
        by_id = {a.id: a for a in sim.world.agents}

        def person(i):
            a = by_id.get(i)
            return {"id": i, "name": a.name if a else "someone"}

        def when(tick):
            return {"day": tick // 144 + 1, "hour": tick // 6 % 24}
        return {
            "total": self.total, "barters": self.barters, "for_coins": self.for_coins,
            "coins_paid": round(self.coins_paid, 1),
            "goods": [{"item": g, "label": label(g), "icon": icon(g), "units": n} for g, n in self.goods.most_common(10)],
            "traders": [{**person(i), "trades": n} for i, n in self.traders.most_common(8)],
            "recent": [{**when(t["tick"]), "buyer": person(t["buyer"]), "seller": person(t["seller"]),
                        "got": {"item": t["got"], "label": label(t["got"]), "icon": icon(t["got"]), "qty": t["got_qty"]},
                        "gave": ({"item": t["gave"], "label": label(t["gave"]), "icon": icon(t["gave"]), "qty": t["gave_qty"]}
                                 if t["gave"] else None),
                        "coins": t["coins"]}
                       for t in reversed(list(self.recent)[-recent:])],
        }
