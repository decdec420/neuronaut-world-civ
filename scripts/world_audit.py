"""
The world audit: invariants a world must hold to be worth watching, checked
every hour of real runs. Each one prints PASS or FAIL with the evidence.

    python3 scripts/world_audit.py                     # dawn and settlers, seeds 1-2, 20 days
    python3 scripts/world_audit.py --days 5 --seeds 1  # quicker
    python3 scripts/world_audit.py --start dawn --days 100 --seeds 1   # a long run

The invariants (each says why it matters):
  needs-in-range     every need of every living person stays within 0-1
                     (Round 12: trespassing pushed security to 1.1)
  no-closed-need     no need sits at its top most of the time, which would mean
                     nothing eases it (Round 13: recognition 95% of the time)
  actions-can-work   no action people choose fails most of the times they try
                     it (a choice that can't work should be refused before)
  no-tick-errors     no tick raises
  no-preventable     nobody dies of hunger, thirst, exhaustion or the like
  tick-time          a tick stays within its budget at the population reached
  memory             memory stops growing once the world has settled
  families-agree     ages match the days lived; parents alive and grown at each birth

Exit status 1 if any invariant fails. Reproducible like sim_check.
"""
import argparse
import asyncio
import collections
import contextlib
import io
import logging
import os
import random
import resource
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A need at its top this share of person-hours or more is one nothing eases
CLOSED_NEED = 0.90
# Needs that wait, at the dawn, for know-how someone has to work out first:
# reported, not failed, while nobody alive knows how to ease them
WAITS_FOR_KNOWHOW = {"shelter": "build"}
# An action tried at least this often that works less than this share of the time
MIN_TRIES, MIN_SUCCESS = 100, 0.20
# Actions whose failures are the world's answer, not a wrong choice: trying is
# how anyone finds out (experiments, hunts, discoveries)
CHANCY = {"experiment", "hunt", "discover_element", "discover_material", "discover_energy", "fight",
          "apply_for_loan", "trade", "gamble", "seek_romance", "try_for_child"}
TICK_BUDGET_MS = 400.0       # mean tick, on a CI machine, at up to 60 people
MEMORY_GROWTH_MB = 250.0     # from the end of day 2 to the end of the run


def rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def audit_world(start: str, seed: int, days: int) -> dict:
    os.environ["WORLD_START"] = start
    random.seed(seed)
    from engine import ids
    ids.seed(seed)
    import config
    config.reset_config()
    with contextlib.redirect_stdout(io.StringIO()):
        from engine.simulation import SimulationEngine
        sim = SimulationEngine(world_width=100, world_height=100)
        sim.initialize_world(num_agents=config.load_config().num_agents)

    tries, works, why = collections.Counter(), collections.Counter(), collections.defaultdict(collections.Counter)
    original = sim.execute_action

    async def counted(agent, action):
        result = await original(agent, action)
        name = action.action_type.value
        if isinstance(result, dict):
            tries[name] += 1
            if result.get("success", True):
                works[name] += 1
            else:
                why[name][str(result.get("message", ""))[:70]] += 1
        return result

    sim.execute_action = counted
    out_of_range, at_top, hours = [], collections.Counter(), 0
    errors, tick_ms, memory_at_day_2 = collections.Counter(), [], None

    async def run():
        nonlocal hours, memory_at_day_2
        for t in range(days * 144):
            t0 = time.perf_counter()
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    await sim.tick()
            except Exception as e:  # noqa: BLE001 - every failure is evidence
                errors[f"{type(e).__name__}: {e}"[:120]] += 1
            tick_ms.append((time.perf_counter() - t0) * 1000)
            if t == 2 * 144:
                memory_at_day_2 = rss_mb()
            if t % 6 != 5:
                continue
            for a in sim.world.agents:
                if not a.alive:
                    continue
                hours += 1
                for kind, need in a.needs.needs.items():
                    if not 0.0 <= need.level <= 1.0 and len(out_of_range) < 5:
                        out_of_range.append(f"{a.name} {kind.value}={need.level:.2f} at tick {t}")
                    at_top[kind.value] += need.level >= 0.95

    asyncio.run(run())
    from scripts.sim_check import natural_causes   # noqa: E402 (sys.path set in main)
    alive = [a for a in sim.world.agents if a.alive]
    ledger = getattr(sim, "knowhow", None)
    known = ledger._known_now() if ledger is not None and getattr(ledger, "active", False) else None
    return {
        "world": f"{start} seed {seed}, {days} days", "alive": len(alive),
        "out_of_range": out_of_range, "hours": hours, "at_top": at_top, "known": known,
        "tries": tries, "works": works, "why": why, "errors": errors,
        "preventable": [(a.name, a.death_cause) for a in sim.world.agents
                        if not a.alive and a.death_cause not in natural_causes()],
        "tick_ms": sum(tick_ms) / len(tick_ms), "peak_alive": max(len(alive), 0),
        "memory_growth": (rss_mb() - memory_at_day_2) if memory_at_day_2 is not None else 0.0,
        "family_faults": __import__("engine.consistency", fromlist=["family_faults"]).family_faults(sim),
    }


def judge(r: dict) -> list:
    """(invariant, ok, evidence) for one world."""
    rows = [("needs-in-range", not r["out_of_range"], "; ".join(r["out_of_range"]) or "all within 0-1")]

    closed, waiting = [], []
    for need, n in sorted(r["at_top"].items(), key=lambda kv: -kv[1]):
        share = n / max(1, r["hours"])
        if share < CLOSED_NEED:
            continue
        needs_knowhow = WAITS_FOR_KNOWHOW.get(need)
        if needs_knowhow and r["known"] is not None and needs_knowhow not in r["known"]:
            waiting.append(f"{need} {share:.0%} (nobody alive knows {needs_knowhow} yet)")
        else:
            closed.append(f"{need} at its top {share:.0%} of person-hours")
    rows.append(("no-closed-need", not closed, "; ".join(closed + waiting) or f"none at its top {CLOSED_NEED:.0%}+"))

    failing = []
    for name, n in r["tries"].most_common():
        if n < MIN_TRIES or name in CHANCY:
            continue
        rate = r["works"][name] / n
        if rate < MIN_SUCCESS:
            top = r["why"][name].most_common(1)[0][0] if r["why"][name] else "?"
            failing.append(f"{name} works {rate:.0%} of {n} ({top})")
    rows.append(("actions-can-work", not failing, "; ".join(failing) or "every action tried 100+ times works 20%+"))
    rows.append(("no-tick-errors", not r["errors"], "; ".join(f"{k} x{v}" for k, v in r["errors"].most_common(3))
                 or "none"))
    rows.append(("no-preventable", not r["preventable"], ", ".join(f"{n} ({c})" for n, c in r["preventable"]) or "none"))
    rows.append(("tick-time", r["tick_ms"] <= TICK_BUDGET_MS,
                 f"{r['tick_ms']:.0f} ms a tick on average (budget {TICK_BUDGET_MS:.0f}), {r['alive']} alive at the end"))
    faults = r.get("family_faults", [])
    rows.append(("families-agree", not faults, "; ".join(faults[:3]) + (f" (+{len(faults) - 3} more)" if len(faults) > 3 else "")
                 or "every age matches its days, every parent alive and grown at the birth"))
    rows.append(("memory", r["memory_growth"] <= MEMORY_GROWTH_MB,
                 f"+{r['memory_growth']:.0f} MB after day 2 (budget {MEMORY_GROWTH_MB:.0f})"))
    return rows


def main() -> int:
    if "PYTHONHASHSEED" not in os.environ:
        os.environ["PYTHONHASHSEED"] = "0"
        os.execv(sys.executable, [sys.executable] + sys.argv)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=20)
    parser.add_argument("--seeds", type=int, default=2)
    parser.add_argument("--first-seed", type=int, default=1)
    parser.add_argument("--start", choices=("dawn", "settlers", "both"), default="both")
    args = parser.parse_args()
    os.environ["USE_LLM_DECISIONS"] = "false"
    os.environ.setdefault("AUTOSAVE_EVERY", "0")
    sys.path.insert(0, ROOT)
    logging.disable(logging.WARNING)

    starts = ("dawn", "settlers") if args.start == "both" else (args.start,)
    failed = 0
    for start in starts:
        for seed in range(args.first_seed, args.first_seed + args.seeds):
            r = audit_world(start, seed, args.days)
            print(f"\n== {r['world']}: {r['alive']} alive")
            for name, ok, evidence in judge(r):
                failed += not ok
                print(f"  {'PASS' if ok else 'FAIL'}  {name:18s} {evidence}")
    print(f"\nAUDIT: {'PASS' if not failed else f'FAIL ({failed})'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
