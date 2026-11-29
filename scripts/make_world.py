"""
Grow a world headless for a number of days and save it where the server looks
for saves, so a server started with RESUME=last (the default) carries it on.
Used by CI to give the dashboard check a world with some history in it.

    python3 scripts/make_world.py --days 3                      # dawn, seed 1
    python3 scripts/make_world.py --scenario two_ways --days 300   # a scenario (scenarios/*.json)
    SAVE_DIR=/tmp/saves python3 scripts/make_world.py --days 3 --start settlers
"""
import argparse
import asyncio
import contextlib
import io
import logging
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=float, default=3)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--start", choices=("dawn", "settlers"), default="dawn")
    parser.add_argument("--name", default=None)
    parser.add_argument("--scenario", default=None, help="begin from scenarios/<name>.json (world/scenarios.py)")
    args = parser.parse_args()
    os.environ["WORLD_START"] = args.start
    os.environ["USE_LLM_DECISIONS"] = "false"
    sys.path.insert(0, ROOT)
    logging.disable(logging.WARNING)

    random.seed(args.seed)
    from engine import ids
    ids.seed(args.seed)
    import config
    config.reset_config()
    with contextlib.redirect_stdout(io.StringIO()):
        from engine.simulation import SimulationEngine
        sim = SimulationEngine(world_width=100, world_height=100, scenario=args.scenario)
        sim.initialize_world(num_agents=config.load_config().num_agents)

    async def run():
        for _ in range(int(args.days * 144)):
            with contextlib.redirect_stdout(io.StringIO()):
                await sim.tick()

    asyncio.run(run())
    from engine.save_manager import SaveManager
    manager = SaveManager()
    begun = sim.scenario["name"] if sim.scenario else f"{args.start.title()} world"
    name = args.name or f"{begun}, day {sim.world.time.current_tick // 144 + 1}"
    with contextlib.redirect_stdout(io.StringIO()):
        manager.create_save(name, sim.persistence.create_snapshot(), simulation=sim)
    print(f"Saved '{name}' ({manager.last_save_id}) in {manager.saves_dir}: tick {sim.world.time.current_tick}, "
          f"{sum(a.alive for a in sim.world.agents)} alive")
    return 0


if __name__ == "__main__":
    sys.exit(main())
