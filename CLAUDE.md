# Neuronaut World — instructions for Claude Code

An autonomous AI civilization sim: a band of 25 agents (12 in a settlers'
world) with needs, memory, personalities,
an economy, buildings, culture and (optionally) LLM-driven decisions, shown live
in a browser dashboard. The goal is a society you can sit back and watch grow.

## Design philosophy: the agents are in charge

The point of this sim is to see what agents create when they're fully in
charge. The world provides capabilities; what happens is up to them.

- **Never script outcomes.** No "if X then found a religion", no guaranteed
  governments, no forced jobs or marriages. Don't add rules whose purpose is to
  make a particular feature happen.
- **Every capability must be reachable.** If agents can never choose an action
  (it's missing from the AI brain's menu, or no rule-based option produces it),
  it doesn't count as built. Fixing that is opening a door, not pushing.
- **Make things possible, not inevitable.** Remove artificial blockers (e.g. a
  world with no money supply plus money-only trade) instead of adding pushes.
- **Choices come from the agent's own state:** needs, personality, memories,
  relationships, what it perceives. Use weights, not scripts.
- **The LLM brain is where real autonomy lives.** The rule-based brain is a
  fallback. Prefer changes that give the LLM brain the full menu and better
  information about its world.
- **Refuse only what can't happen, never what seems unwise or odd.** The
  world says no when something is impossible (no materials, no know-how,
  water isn't walkable); it doesn't add conditions on choices. A rule that
  founding a government takes followers was taken out: a government of
  one is odd, and it's theirs to found.
- **Measure emergence, don't target it.** `sim_check.py` may count governments,
  religions, inventions, births, etc. Zero is a valid result, as long as
  those things were possible and nobody chose them.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-minimal.txt
USE_LLM_DECISIONS=false python main.py       # then open http://localhost:8000/app
```

Python 3.9 or newer. The requirements pin current versions for 3.10+ and the
last versions that support 3.9 (macOS's own Python) for 3.9; CI tests both.
Don't use syntax newer than 3.9 (`X | Y` in annotations evaluated at run time,
`match`, `zip(strict=)`); CI on 3.9 will fail.

`USE_LLM_DECISIONS=true` needs Ollama running locally or an API key in `.env`
(see `.env.example`). Without a model, the LLM path falls back to the rule-based brain.

## Verify every change (non-negotiable)

```bash
pip3 install -r requirements-dev.txt          # once: pytest + httpx
pytest                                        # the test suite (tests/), must pass
python3 scripts/sim_check.py                  # 1200 ticks x 3 seeds, must print OVERALL: PASS
python3 scripts/sim_check.py --verbose        # also shows top actions and top failures
python3 scripts/sim_check.py --llm            # LLM decision path
python3 scripts/sim_check.py --seeds 8        # for changes to the world itself: 3 seeds is too few
python3 scripts/sim_check.py --start settlers # the other kind of world (default: WORLD_START, dawn)
python3 scripts/world_audit.py                # invariants over 20-day worlds: must print AUDIT: PASS
node scripts/dashboard_check.js http://localhost:8000   # every tab, in Chromium: must print DASHBOARD: PASS
python3 scripts/trials.py --start dawn --runs 8 --days 60 --jobs 4   # many long worlds compared (slow: ~1 h a wave)
```

The world audit checks what a world must hold to be worth watching: needs
within 0-1, no need stuck at its top (nothing eases it), no action failing
most of the time it's tried, no tick errors or preventable deaths, tick time
and memory within budget. The dashboard check opens every tab of a running
server (start it on a world with history: `python3 scripts/make_world.py
--days 3`, then the server carries it on) and fails on console errors,
"undefined/NaN" on screen, stuck "Loading…", or something that promises to
open and doesn't. CI runs both (5-day audit) on every push.

- `sim_check.py` is reproducible: the same code and seed give the same numbers
  (it pins the hash seed and seeds uuid4), so a difference is your change.
  A change to the world's shape or the order choices are made in moves every
  number; compare medians over 8 seeds then, not seed by seed.
- CI (`.github/workflows/ci.yml`) runs pytest, sim_check and a Docker smoke test
  on every push.

- Run `sim_check.py` before you change anything (baseline) and after every fix.
- A change is done only when it passes AND you've compared the numbers to the
  baseline (alive, health, buildings, top failures). Say what changed.
- If you touch `api/` or `web/`, also start the server and run
  `scripts/dashboard_check.js` (it loads `/app`, every tab, checks the console
  and that the tick moves); look at what you changed yourself too.
- Never claim something works without running it. Do not write "COMPLETE",
  "A+", "100%" or similar status reports. `docs/archive/` holds ~100 of them,
  and several described systems that were broken. Report measured results,
  and don't add status `.md` files.

## Architecture map

| Area | Where |
|---|---|
| Entry point / server | `main.py`, `api/server.py` (FastAPI, websocket `/ws`) |
| Tick loop | `engine/simulation.py` → `SimulationEngine.tick()` |
| Per-agent update + decisions | `engine/agent_updates/agent_updater.py` (`_survival_override`, `_can_run`) |
| Action handlers (modular) | `engine/handlers/*.py`, registered in `SimulationEngine._register_action_handlers` |
| Legacy action implementations | `engine/agent_updates/action_handlers.py` (reached via `sim.interaction_handler`) |
| Unimplemented actions | `UNHANDLED_ACTION_FALLBACKS` in `engine/simulation.py` routes them to the closest real action |
| Agents, needs, inventory | `agents/agent.py`, `engine/psychology.py` |
| Goals / plans | `agents/strategy.py` (`evaluate_goal_action` maps plan steps to real actions) |
| Commitments (carrying on with a walk) | `agents/commitment.py`, noted in `SimulationEngine.execute_action` |
| Know-how (the beginning of time) | `world/knowhow.py`: what each agent knows how to do, insight, watching, teaching, loss; gated in `execute_action` and `_can_run` |
| Buildings | `engine/handlers/construction.py`, `world/dynamic_buildings.py` |
| World, resources, regrowth | `world/simulation.py` (`resource_pools`, `pool_regeneration`) |
| Dashboard | `web/enhanced.html` (served at `/app`) |
| Detail panel (anything opens) | `engine/details.py` → `GET /details/{kind}/{id}`; the drawer in `web/enhanced.html` (`openDetail`) opens any element with `data-kind`/`data-id` |
| Histories | governments, faiths keep `history` (`note()` in `world/governance.py`, `world/religion.py`); know-how keeps `ledger.log`; read back as sentences in `engine/details.py` |
| Annals (the Chronicle tab) | `engine/annals.py`: once an hour, writes down what changed (births, deaths, couples, know-how, governments, faiths, disasters, buildings, taxes...) into day records, saved with the world; `GET /annals`, `GET /annals/people` (everyone who has lived), `GET /village` (the landing page: the village now and its latest); a person's "Their life" in `engine/details.py` |
| Starting and stopping | `api/server.py` `_start_world` (RESUME: carry on the newest playable save) and `_save_on_stop` |
| Scenarios | `world/scenarios.py` (files in `scenarios/`: societies with people, landing, leanings, government and taxes, faith, know-how; the island map in `WorldMap._generate_island`); `engine/world_initializer.py` `_initialize_scenario`; `engine/scenario_view.py` → `GET /scenario`, `GET /scenarios`, `POST /scenarios/start`; the board on World View |
| Trades | `economy/trade_ledger.py`: the newest 300 trades in full (who gave what to whom, barter or coins) and counts of all; the Society tab. Nothing that decides reads it |
| Families agree | `engine/consistency.py` `family_faults`: ages match time lived, parents alive and grown at conception; `world_audit` checks it |
| Trials | `scripts/trials.py`: many worlds (seeds) of a dawn band, settlers or a scenario grown in parallel for N days, compared (alive, births, deaths by cause, couples and age gaps, know-how firsts, ages reached, trades, coins, each society) |
| Things people carry | `world/items.py`: `label` (readable names: "heat_water" is "heated water"), `icon`, `uses` (each through a real action); `GET /items` (names and pictures for the page), `GET /details/item/{name}` |

## Gotchas (each one caused real bugs)

- **Need levels run 0 = satisfied → 1 = desperate.** High hunger is bad. Building
  purpose logic once had this inverted.
- **Action energy uses `agent.energy` (0–100).** Deriving it from hunger created
  a starvation death spiral. Food/water gathering must never be energy-blocked.
- **Validate before acting.** If an action can't run (no seeds, no materials, no
  need), reject it in the handler's `validate()` so the agent picks something
  else, rather than failing in `execute()` every tick.
- **Websocket messages**: first message is a bare snapshot, later ones are
  `{type: "simulation_update", data: {...}}`. The viewer must unwrap `data`.
- **The dashboard references elements that may not exist.** Use `$safe(id)` /
  `setTextSafe(id, value)` in `web/enhanced.html`, never a bare `getElementById(...).x`.
- **Survival before goals.** Urgent needs are handled in `_survival_override`
  for both the rule-based and LLM paths. Keep it that way.
- Default agent inventory capacity is 150; a basic shelter needs ~55 materials.
- **Never let a choice depend on a set's order.** Sets of ids come back from a save
  in a different order, so a loaded world chose differently from the one saved.
  Iterate `sorted(...)` wherever order can change an outcome.
- **Water isn't walkable.** Move agents with `infrastructure.step_toward` (paths)
  or `world.map.walk_line` (straight, stops at the shore), never by setting
  `agent.location` directly. A step toward somewhere also starts the agent's
  commitment (`agent.stepped_toward`); a handler that walks with `walk_line`
  must set it too, and one that waits in place returns `underway: True`.
- **The bench and know-how agree** (`world/knowhow.py` `bench_allows`): at
  the dawn an experiment makes fire, sharp stone, metal or glass only for
  someone who knows how (`MADE_BY`), and heating or refining takes fire.
  It used to hand out bronze and steel to people who had never mined, so
  the Experiments tab and the Tech tab told two different stories. Making
  something never teaches it; ideas still come from `after_action`.
- **Worlds start at the dawn of time** (`WORLD_START=dawn`, the default): agents
  can't do what they don't know how to (`world/knowhow.py`), so a new action
  that needs know-how goes in a `KnowHow.unlocks`, and one that doesn't is
  innate. `agent.knowhow is None` means "knows everything" (settlers, older
  saves). Tests run as settlers unless they ask for the dawn (`tests/conftest.py`).
- **Relationships grow with time together** (`social/relationships.py`
  BOND_SPACING): repeating an interaction in the same hour adds almost
  nothing. Don't add 0.1 per interaction elsewhere.
- **Show sim time, not wall-clock.** `datetime` fields (`emergence_date`,
  `built_date`, `timestamp`, `founded_at`) are when the server ran: a world
  loaded from a save shows "0d old" and times of day. Keep a tick
  (`built_tick`, `started_tick`, `founded_tick`, `tick`) and show its day.
- **Dashboard: make it open, and escape it.** A card or name that should open
  gets `openAttr(kind, id)` / `dlink(kind, id, label)`; the endpoint behind
  it must send ids. Text that agents or the LLM wrote goes through `escHtml`.
- **The world outlives the server.** It is saved when the server stops and
  carried on when it starts (`RESUME=last`, the default), so a pickled world
  meets new code: anything new on the engine needs a default in
  `ensure_newer_systems` (the annals piece an old world's past together
  there). Tests begin new worlds and save nothing (`tests/conftest.py`).
- **The annals only read.** `engine/annals.py` must never change the world or
  roll its dice; `sim_check` numbers are identical with or without it.
- **After a pull, the server must restart.** The page is read from disk on
  every load; the server runs the code it started with. An old server gives
  the new page no ids and no new endpoints, so nothing opens. `/health`
  reports `code_changed` and `dashboard_api`, and the page shows a banner.
  Raise `DASHBOARD_API` (api/server.py and web/enhanced.html) when the page
  starts needing something new from the server.
- **Names, not ids, and from the server.** An endpoint that mentions people
  sends `{id, name}` for each, the dead included; the page never looks
  names up in the live snapshot (it holds only the living, and
  `window.statsData` was never set, so Events showed id fragments).
  `scripts/dashboard_check.js` fails on an id shown where a name belongs.
- **Panels that refresh use `el.liveHTML = ...`**, which replaces the content
  only when it changed; assigning `innerHTML` every few seconds rebuilt cards
  under the pointer and lost clicks.
- **Flavour randomness stays off the world's dice.** Naming a role uses
  `_NameDice` (seeded by agent and action) so it doesn't move every number;
  do the same for any new cosmetic randomness.
- **What grows with time must stay small.** A world runs for months (the
  server does hundreds of sim days a real day). The living may keep working
  state (it is bounded by how many are alive); the dead keep their story
  (`Agent.lay_to_rest` at death: the 6 memories their panel shows, not 250
  plus their last look at the world); a count, not a list, for what is only
  counted; caps on logs nothing reads back. Loops that look around at
  others each tick use `world.living()`, not `world.agents` (everyone who
  ever lived). Measure with `python3 scripts/world_audit.py --days 100`.
- **A scenario sets starting conditions, never outcomes.** Societies arrive
  with leanings, a government, laws, a faith and know-how; nothing after
  landing may favour one (no "the faithful convert more"). `agent.society` is
  lineage (a child takes its mother's); government and faith are whatever
  people choose later. A world without a scenario must stay identical
  (`sim_check` numbers unchanged).
- **Item names are for the code; show `items.label(name)`** (and
  `itemLabel`/`itemIcon` on the page). Never `name.replace('_', ' ')`:
  experiments make names like `mixture_of_heat_water_and_clay`.
- **Requests that change the world** need the `X-Neuronaut-Control: 1` header
  (and the admin token if `NEURONAUT_ADMIN_TOKEN` is set). In the dashboard use
  `controlFetch()`.

## Known open issues (good places to start)

Measured after Round 8 (PR #7): 100-day dawn runs, seeds 1-4. Fixed in that
round: each person has an orientation, roughly as in human populations
(attraction ignored gender, so half of all couples could never have
children); the dawn begins with a band of 25; water comes from its lake or
well, not a global pool sized for 12 (with 40 people it ran dry and people
died beside full lakes); courting someone who hasn't answered is refused;
perception looks only at nearby tiles (a third less CPU per tick); the
Chronicle shows the living by generation. Alive on day 100: 25, 19, 17, 40
(baseline 8, 2, 3, 2), up to 6 generations, every death old age but one
wildfire. Round 7 started worlds at the dawn of time (`world/knowhow.py`).

1. **Births replace old age now; the cap of 60 is what limits them.**
   Until Round 11 a person wanted 0-2, 1-3 or 2-4 children by life
   philosophy, and none if agreeableness was under 0.4; a couple stopped
   at the smaller wish, about one child (100 days, seeds 1-4: born
   30/13/20/63, alive on day 100 17/4/9/46). Each person now draws an
   ideal family size from real answers (`IDEAL_FAMILY_SIZE` in
   `life/life_system.py`, Gallup 2023, mean 2.7), and a child who died no
   longer counts. Same seeds: born 77/83/53/77, died 50/54/46/49, alive
   on day 100 52/54/32/53 (seed 3 lost 13 to a tsunami). Three of four
   reach `MAX_POPULATION` (60, a CPU limit, `engine/handlers/family.py`)
   by day 30-80 and then have children only as people die; the founding
   band dies of old age together around days 80-100, so numbers dip then.
   A tick at 60 people costs more CPU (issue 9). Measure on 100-day runs
   before changing any of it.
2. **Couples never separate** (0 in every run) and **liking ignores
   personality** (every bond reaches 1.0 with enough contact). Tried in
   Round 8 and reverted: exchanges that go badly by fit and stress, couples'
   quarrels, bonds that fade without contact: births 37 -> 19 over 8 dawn
   seeds, still no separations (the diff is described in PR #7).
3. **Content agents have little to do:** rest is ~40% of actions (night
   sleep is about 30%); much of the day goes to patrol and gatherings.
   **Security sits at its top for most people** in a dawn world before
   shelters: only claiming land, patrol, guard, prayer and hiding ease it,
   so it climbs to 1.0 and stays (20-day dawn worlds, seeds 1-2: at its top
   77%/64% of person-hours and the most urgent need 27%/29% of the time;
   settled villages, with homes: 0%). It is what draws people to claim
   land (radius 15) over the village centre. Round 12 kept needs within
   0-1 and let the dead's land go. Measure what eases security before
   changing it (`python3 scripts/needs_probe.py`: each need's share of
   person-hours at its top, and how often it is the most urgent).
   Recognition and growth had nothing that eased them (both ~95% at the
   top); since Round 13 lessons that take, stories listened to, guests who
   come and firsts ease recognition, and learning eases growth (dawn seed
   1, 20 days: recognition at its top 94.7% -> 3.8%, growth 95% -> 69%;
   teaching rose from rare to ~4% of actions in settled villages).
4. **Resources have no maximum** (`world/simulation.py` Resource.regenerate):
   food tiles grow +0.5 a tick forever; and since water stopped drawing on
   the global pool, droughts no longer affect water (they only lowered that
   pool's refill). Measure before changing.
5. **Dawn pacing is a first calibration** (`KnowHow.chance`): with 25, most
   worlds have stone tools, fire and shelter in the first 1-2 weeks, farming
   by day 13-53, writing by day 15-64; knowledge is still lost sometimes
   (writing on day 85 in seed 1). Round 16 trials (6 dawn worlds x 60 days,
   `scripts/trials.py`): mining in 6/6 (median day 29), writing 5/6 (day
   20), metalworking 2/6 (days 43, 47), coinage 0/6, so no coins. Nothing
   blocks it: coinage sparks only for someone who knows both metalworking
   and writing, while trading or smelting, at 1/8000 a try, and few know
   both for long before day 60. Whether money should come sooner is a
   pacing choice; measure on 100-day runs before changing it.
6. **Far guests can't reach a gathering** (LEAD_TICKS): anyone more than
   ~20 tiles away arrives after the end. Letting them set off in time
   lowered attendance in every test. Measure before trying again.
7. **Dashboard, after Round 11**: Culture (GET /culture) and Experimentation
   (GET /lab) are records now. Celebrations happen only when someone chooses
   to celebrate (finished buildings and discoveries used to throw parties
   that handed out belonging to everyone near: 698 in 20 days); without that
   free belonging dawn births fell 87 -> 71 over 8 seeds, 74 once time with
   a partner eased belonging too (settlers 44 -> 47). Still separate: the
   materials era (Tech tab, below the know-how age) comes from experiments
   and decides which experiments are tried (`engine/handlers/knowledge.py`).
   Governments: an agent joins the government of someone it likes and
   founds its own when it likes nobody in one, which on day 1 is everyone
   (9-11 governments, all founded on day 1, most of 1-5 people, some a
   government of one with laws of its own). That is their choice: a rule
   that founding takes two followers was tried in Round 17 and taken out
   (it restricted what agents may do). Since Round 17 the last living
   citizen of a government can join one where someone they like is
   (theirs ends, its laws lapse); before, nobody could ever leave one.
8. **Buildings wear only by disasters** (each hit takes half a building's
   condition) and, since Round 10, can be mended (`engine/handlers/repair.py`;
   a damaged home pulls its people, `_repair_pull`). 16 settlers seeds x 4000
   ticks: repairs 0 -> 229, damaged buildings standing 55 -> 32, fallen
   21 -> 14, births 152 -> 147 (median 7.5 -> 8, both directions by seed).
   `use_building` (wear from use) is never called; buildings at the dawn
   rarely exist before tick 1200, so 1200-tick dawn checks don't see this.
9. A tick costs ~80 ms of CPU with 30-40 people (profile: the rule brain
   weighing ~65 options per agent is the largest part). Faiths stay small;
   disasters are large; the PDFs in `docs/references/` predate most of this.
10. **History still grows, slowly** (Round 15). A day-60 dawn world took
   150 MB in memory, 80 MB after Round 15 (fresh process, same world); what
   still grows with time is history: experiments made and failed (~10 KB a
   sim day pickled), art (~5 KB), the annals (~3.5 KB), relationships with
   the dead, the dead themselves (~14 KB each). That is little per sim day
   but the server runs hundreds a day; the way to no limit is closed
   history kept on disk (SQLite, part of Python), read back when opened.

## How to work

- Small, focused changes; one commit per fix with a message saying what was
  broken and how you know it's fixed.
- Fix root causes, not symptoms. Don't silence errors, widen try/excepts, or
  delete failing features to make the check pass.
- Don't change world-balance numbers (rates, capacities, thresholds) without
  showing before/after `sim_check.py` results.
- Keep the agents sandboxed: no real network access, credentials or shell for
  in-sim agents. Log agent-to-agent messages.
- Work on a branch and open a PR; don't push to `main`.
