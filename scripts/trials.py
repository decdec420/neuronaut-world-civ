"""
Trials: run many worlds side by side and see what tends to happen.

Each run is a world from its own seed (a scenario, or a dawn band, or
settlers), grown headless for DAYS days in its own process; the summary
compares them: who lived, births and deaths, when each piece of know-how was
first worked out, the age they reached, trades and coins, governments and
faiths, and, in a scenario, how each society fared (people, mixing, which
government and faith most of its people hold to at the end).

    python3 scripts/trials.py --scenario two_ways --runs 8 --days 100
    python3 scripts/trials.py --start dawn --runs 16 --days 60 --jobs 4 --out trials.json

Reproducible: the same code, seed and days give the same world.
"""

import argparse
import asyncio
import collections
import contextlib
import io
import json
import logging
import multiprocessing as mp
import os
import random
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_one(job):
    seed, days, start, scenario = job
    sys.path.insert(0, ROOT)
    os.environ["WORLD_START"] = start
    os.environ["USE_LLM_DECISIONS"] = "false"
    os.environ["AUTOSAVE_EVERY"] = "0"
    logging.disable(logging.WARNING)
    random.seed(seed)
    from engine import ids
    ids.seed(seed)
    import config
    config.reset_config()
    with contextlib.redirect_stdout(io.StringIO()):
        from engine.simulation import SimulationEngine
        sim = SimulationEngine(world_width=100, world_height=100, scenario=scenario)
        sim.initialize_world(num_agents=config.load_config().num_agents)
    t0 = time.time()
    peak = 0

    async def run():
        nonlocal peak
        for t in range(days * 144):
            with contextlib.redirect_stdout(io.StringIO()):
                await sim.tick()
            if t % 144 == 0:
                peak = max(peak, sum(a.alive for a in sim.world.agents))
    asyncio.run(run())
    return summarize(sim, seed, days, peak, time.time() - t0)


def summarize(sim, seed, days, peak, seconds):
    from engine.consistency import family_faults
    agents = sim.world.agents
    alive = [a for a in agents if a.alive]
    ledger = getattr(sim, "knowhow", None)
    firsts = {}
    if ledger is not None and getattr(ledger, "active", False):
        for name, first in getattr(ledger, "firsts", {}).items():
            firsts[name] = first.get("tick", 0) // 144 + 1
    age = None
    if ledger is not None and getattr(ledger, "active", False):
        from world.knowhow import age_of
        age = age_of(ledger._known_now())
    successes = getattr(sim, "action_successes", {})
    trades = getattr(sim, "trades", None)
    couples = {tuple(sorted((a.id, a.partner_id))) for a in alive if a.partner_id}
    gaps = [abs(a.age - b.age) for a, b in ((x, sim._get_agent_by_id(x.partner_id)) for x in alive if x.partner_id)
            if b is not None]
    out = {
        "seed": seed, "days": days, "seconds": round(seconds),
        "alive": len(alive), "peak": peak, "born": sum(1 for a in agents if a.mother_id),
        "died": sum(1 for a in agents if not a.alive),
        "causes": dict(collections.Counter(a.death_cause for a in agents if not a.alive)),
        "generations": max((getattr(a, "generation", 1) for a in agents), default=1),
        "couples": len(couples), "median_partner_gap": statistics.median(gaps) if gaps else None,
        "firsts": firsts, "age": age,
        "trades": trades.total if trades else successes.get("trade", 0),
        "coins_minted": successes.get("mint_coins", 0),
        "buildings": sum(1 for b in sim.dynamic_building_system.buildings.values() if b.is_complete),
        "governments": sum(1 for g in sim.governance_manager.governments.values() if getattr(g, "active", True)),
        "faiths": sum(1 for f in sim.religion.religions.values() if f.followers),
        "family_faults": len(family_faults(sim)),
    }
    if getattr(sim, "scenario", None):
        from engine.scenario_view import scenario_view
        view = scenario_view(sim)
        out["societies"] = {s["name"]: {
            "people": s["people"], "born": s["born"], "died": s["died"], "generations": s["generations"],
            "partners_from_elsewhere": s["partners_from_elsewhere"],
            "children_of_two_peoples": s["children_of_two_peoples"],
            "government": s["governments"][0]["name"] if s["governments"] else None,
            "in_that_government": s["governments"][0]["people"] if s["governments"] else 0,
            "faith": s["faiths"][0]["name"] if s["faiths"] else None,
            "in_that_faith": s["faiths"][0]["people"] if s["faiths"] else 0,
            "buildings": s["buildings"], "inventions": s["inventions"],
        } for s in view["societies"]}
    return out


def med(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def report(results, title):
    n = len(results)
    lines = [f"== {title}: {n} runs"]

    def row(label, values, fmt="{:g}"):
        vals = [v for v in values if v is not None]
        if not vals:
            return
        lines.append(f"  {label:28s} median {fmt.format(med(vals)):>8s}   range {fmt.format(min(vals))}-{fmt.format(max(vals))}")
    for key in ("alive", "peak", "born", "died", "generations", "couples", "median_partner_gap", "trades",
                "coins_minted", "buildings", "governments", "faiths", "family_faults"):
        row(key.replace("_", " "), [r[key] for r in results])
    causes = collections.Counter()
    for r in results:
        causes.update(r["causes"])
    lines.append("  deaths by cause: " + ", ".join(f"{c} {k}" for c, k in causes.most_common()))
    reached = collections.Counter(r["age"] for r in results if r["age"])
    if reached:
        lines.append("  age reached: " + ", ".join(f"{a} in {k}" for a, k in reached.most_common()))
    first_days = collections.defaultdict(list)
    for r in results:
        for name, day in r["firsts"].items():
            first_days[name].append(day)
    if first_days:
        lines.append("  first worked out (runs, median day):")
        for name, ds in sorted(first_days.items(), key=lambda kv: med(kv[1])):
            lines.append(f"    {name:14s} {len(ds):>3}/{n}  day {med(ds):g}")
    if results and "societies" in results[0]:
        lines.append("  societies:")
        names = list(results[0]["societies"])
        larger = collections.Counter()
        for r in results:
            people = {s: r["societies"][s]["people"] for s in names}
            top = max(people.values())
            winners = [s for s, p in people.items() if p == top]
            larger[winners[0] if len(winners) == 1 else "tied"] += 1
        for s in names:
            rs = [r["societies"][s] for r in results]
            lines.append(f"    {s}: people {med([x['people'] for x in rs]):g} (range {min(x['people'] for x in rs)}-"
                         f"{max(x['people'] for x in rs)}), born {med([x['born'] for x in rs]):g}, "
                         f"died {med([x['died'] for x in rs]):g}, partners from elsewhere "
                         f"{med([x['partners_from_elsewhere'] for x in rs]):g}, children of two peoples "
                         f"{med([x['children_of_two_peoples'] for x in rs]):g}")
            govs = collections.Counter(x["government"] for x in rs)
            faiths = collections.Counter(x["faith"] for x in rs)
            lines.append(f"      most hold to government: {dict(govs.most_common(3))}; faith: {dict(faiths.most_common(3))}")
        lines.append("    the larger at the end: " + ", ".join(f"{s} in {k}" for s, k in larger.most_common()))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", default=None)
    parser.add_argument("--start", choices=("dawn", "settlers"), default="dawn")
    parser.add_argument("--runs", type=int, default=8)
    parser.add_argument("--first-seed", type=int, default=1)
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--out", default=None, help="write every run's numbers as JSON")
    args = parser.parse_args()
    # Every run pins the hash seed (sets iterate in a fixed order), as sim_check does
    os.environ["PYTHONHASHSEED"] = "0"
    jobs = [(seed, args.days, args.start, args.scenario)
            for seed in range(args.first_seed, args.first_seed + args.runs)]
    ctx = mp.get_context("spawn")
    with ctx.Pool(min(args.jobs, len(jobs))) as pool:
        results = []
        for r in pool.imap_unordered(run_one, jobs):
            results.append(r)
            print(f"  seed {r['seed']}: {r['alive']} alive, {r['born']} born, {r['died']} died "
                  f"({r['seconds']}s)", flush=True)
    results.sort(key=lambda r: r["seed"])
    title = f"{args.scenario or args.start}, {args.days} days, seeds {args.first_seed}-{args.first_seed + args.runs - 1}"
    print(report(results, title))
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"title": title, "runs": results}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
