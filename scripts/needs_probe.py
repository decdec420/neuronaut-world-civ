"""
Which needs sit at their top, and which pull hardest: every hour of a run, every
living person's needs. For each need: the mean level, the share of person-hours
at 0.95 or more, and how often it is that person's most urgent need. A need at
its top most of the time is one little or nothing eases (Round 13 found
recognition and growth at ~95% with nothing that eased them).

    python3 scripts/needs_probe.py                   # dawn, seed 1, 20 days
    python3 scripts/needs_probe.py --seed 2 --days 30 --start settlers

Reproducible like sim_check (it pins the hash seed and seeds the world's ids).
"""
import argparse
import asyncio
import collections
import contextlib
import io
import logging
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    if "PYTHONHASHSEED" not in os.environ:
        os.environ["PYTHONHASHSEED"] = "0"
        os.execv(sys.executable, [sys.executable] + sys.argv)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--days", type=int, default=20)
    parser.add_argument("--start", choices=("dawn", "settlers"), default="dawn")
    args = parser.parse_args()
    os.environ["WORLD_START"] = args.start
    os.environ["USE_LLM_DECISIONS"] = "false"
    os.environ.setdefault("AUTOSAVE_EVERY", "0")
    sys.path.insert(0, ROOT)
    logging.disable(logging.WARNING)

    random.seed(args.seed)
    from engine import ids
    ids.seed(args.seed)
    import config
    config.reset_config()
    with contextlib.redirect_stdout(io.StringIO()):
        from engine.simulation import SimulationEngine
        sim = SimulationEngine(world_width=100, world_height=100)
        sim.initialize_world(num_agents=config.load_config().num_agents)

    total, at_top, most = collections.Counter(), collections.Counter(), collections.Counter()
    hours = 0

    async def run():
        nonlocal hours
        for t in range(args.days * 144):
            with contextlib.redirect_stdout(io.StringIO()):
                await sim.tick()
            if t % 6 != 5:
                continue
            for a in sim.world.agents:
                if not a.alive:
                    continue
                hours += 1
                for kind, need in a.needs.needs.items():
                    total[kind.value] += need.level
                    at_top[kind.value] += need.level >= 0.95
                most[max(a.needs.needs.items(), key=lambda kv: kv[1].get_urgency())[0].value] += 1

    asyncio.run(run())
    print(f"{args.start}, seed {args.seed}, {args.days} days, {hours} person-hours")
    for kind in sorted(total, key=lambda k: -at_top[k]):
        print(f"  {kind:12s} mean {total[kind] / hours:.2f}   at its top {100 * at_top[kind] / hours:5.1f}%"
              f"   most urgent {100 * most[kind] / hours:5.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
