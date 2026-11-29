"""
FastAPI Server - REST API and WebSocket for Neuronaut World

Provides:
- REST endpoints for world state, agents, events
- WebSocket for real-time updates
- Character creation
- Authentication and monetization hooks
"""

import asyncio
import hmac
from contextlib import asynccontextmanager
import json
import logging
from typing import List, Dict, Optional
from functools import lru_cache
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, constr, field_validator
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
import uvicorn

import sys
import os
from pathlib import Path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Logging when run as `uvicorn api.server:app` (main.py sets its own format)
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO")
logger = logging.getLogger(__name__)

from config import load_config
from engine.simulation import SimulationEngine
from agents.agent import Gender
from engine.psychology import PersonalityProfile
from economy.materials import (
    ALL_MATERIALS, MaterialCategory, get_material,
    get_materials_by_category, get_category_summary
)
from economy.recipes import ALL_RECIPES, get_recipe, get_craftable_recipes


# Pydantic models for API
class CreateCharacterRequest(BaseModel):
    """Request model for creating a new character with validation"""
    name: constr(min_length=1, max_length=50, strip_whitespace=True) = Field(
        ...,
        description="Character name (1-50 characters)",
        examples=["Alice"]
    )
    age: int = Field(
        default=20,
        ge=18,
        le=100,
        description="Character age (18-100)"
    )
    gender: constr(to_lower=True) = Field(
        default="male",
        description="Character gender (male, female, non_binary)"
    )
    personality: Optional[Dict] = Field(
        default=None,
        description="Optional personality traits"
    )

    @field_validator('gender')
    @classmethod
    def validate_gender(cls, v):
        valid_genders = ['male', 'female', 'non_binary']
        if v not in valid_genders:
            raise ValueError(f"Gender must be one of: {', '.join(valid_genders)}")
        return v


class AgentResponse(BaseModel):
    id: str
    name: str
    age: int
    gender: str
    location: Dict
    health: float
    wealth: float
    status: float
    mood: float
    life_satisfaction: float
    is_player: bool


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start the world and its broadcasts with the server; stop them with it."""
    await startup_event()
    try:
        yield
    finally:
        await shutdown_event()


# Initialize FastAPI app
app = FastAPI(
    title="Neuronaut World API",
    description="API for observing and interacting with Neuronaut World",
    version="1.0.0",
    lifespan=lifespan,
)

# Rate limiting
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Controls: anything that changes the world (pause, speed, reset, saves,
# disasters, new characters) must carry the X-Neuronaut-Control header. A
# browser can't send a custom header to another site without asking first
# (a CORS preflight), and other sites aren't allowed, so a page on another
# site can't reset or pause your world. Before, CORS allowed every origin
# with credentials, and a bare POST to /reset from any website worked.
# If NEURONAUT_ADMIN_TOKEN is set, controls also need
# "Authorization: Bearer <token>" (the dashboard asks for it once per tab).
CONTROL_HEADER = "x-neuronaut-control"
CONTROL_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _admin_token() -> str:
    return os.getenv("NEURONAUT_ADMIN_TOKEN", "").strip()


async def guard_controls(request: Request, call_next):
    if request.method in CONTROL_METHODS:
        if request.headers.get(CONTROL_HEADER) != "1":
            return JSONResponse(status_code=403, content={
                "detail": "Requests that change the world need the header 'X-Neuronaut-Control: 1'"})
        token = _admin_token()
        if token:
            supplied = request.headers.get("authorization", "")
            given = supplied[7:].strip() if supplied.lower().startswith("bearer ") else ""
            if not hmac.compare_digest(given.encode(), token.encode()):
                return JSONResponse(status_code=401, headers={"WWW-Authenticate": "Bearer"}, content={
                    "detail": "This server needs its admin token (Authorization: Bearer <token>) to change the world"})
    return await call_next(request)


app.middleware("http")(guard_controls)

# Cross-origin access only for the origins listed in CORS_ORIGINS (comma
# separated); the dashboard itself is same-origin and needs none
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Authorization", "X-Neuronaut-Control"],
    )

# Global simulation instance
simulation: Optional[SimulationEngine] = None
simulation_task: Optional[asyncio.Task] = None
broadcast_task: Optional[asyncio.Task] = None

# WebSocket connections
active_websockets: List[WebSocket] = []

# Simple caches for expensive operations (tick-based invalidation)
_stats_cache = {"data": None, "tick": -1}
_world_state_cache = {"data": None, "tick": -1}

# Files the server hands out, found from this file rather than the current
# directory, so the server works wherever it is started from
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# How often viewers get a new snapshot, and how long one slow viewer may hold
# up the others before it is dropped (it reconnects by itself)
BROADCAST_INTERVAL = float(os.getenv("BROADCAST_INTERVAL", "2.0"))
SEND_TIMEOUT = 5.0


def _seed_world() -> None:
    """Seed the world's dice from WORLD_SEED, if set."""
    import random
    seed = load_config().world_seed
    if seed is not None:
        random.seed(seed)


def _name_of(agent_id):
    """An agent's name for display (ids mean nothing to a viewer)."""
    if not agent_id or simulation is None:
        return None
    agent = simulation._get_agent_by_id(agent_id)
    return agent.name if agent is not None else "someone gone"


def _drop_websocket(ws: WebSocket) -> None:
    if ws in active_websockets:
        active_websockets.remove(ws)


# Where the running world came from, for the dashboard: begun when the server
# started, carried on from a save, loaded, or reset
world_origin: Dict = {"kind": "new"}


def _new_world(scenario: Optional[str] = None) -> SimulationEngine:
    """A world at its beginning (WORLD_SEED, if set, makes it the same one
    every time), with NUM_AGENTS people, half of each sex; or begun from a
    scenario (SCENARIO, or the one named: world/scenarios.py)."""
    _seed_world()
    sim = SimulationEngine(world_width=100, world_height=100, scenario=scenario)
    sim.initialize_world(num_agents=load_config().num_agents)
    return sim


def _newest_playable_save():
    """The newest save that can be played on: it holds the whole world and
    someone in it was alive. (entry, path), or None."""
    try:
        manager = SaveManager()
        saves = manager.newest_first()
    except OSError:
        logger.exception("Couldn't read the saves")
        return None
    for entry in saves:
        if not entry.get("state_filename") or (entry.get("stats") or {}).get("alive_agents", 1) == 0:
            continue
        path = manager.state_path(entry["id"])
        if path is not None:
            return entry, path
    return None


def _start_world() -> SimulationEngine:
    """RESUME=last (the default): carry on the newest saved world, which the
    server saves when it stops. RESUME=new, no such save, or a save that
    won't load: a new world. Before, every start began a new world and
    whatever happened since the last autosave (up to 1,000 ticks) was gone."""
    global world_origin
    if load_config().resume == "last":
        found = _newest_playable_save()
        if found is not None:
            entry, path = found
            try:
                from engine.persistence import load_full_state
                sim = load_full_state(str(path))
            except Exception:  # noqa: BLE001 - an unreadable save mustn't stop the server
                logger.exception("Couldn't carry on '%s'; beginning a new world instead", entry.get("name"))
            else:
                world_origin = {"kind": "resumed", "save": entry.get("name"), "id": entry.get("id"),
                                "tick": sim.world.time.current_tick}
                print(f"🔁 Carrying on '{entry.get('name')}' (day {sim.world.time.current_tick // 144 + 1}). "
                      f"Start with RESUME=new for a new world.")
                return sim
    world_origin = {"kind": "new", "tick": 0}
    return _new_world()


async def _stop_world() -> None:
    """Stop the running world and wait for its loop to end, so nothing is
    half-way through a tick when it is saved or replaced."""
    global simulation_task
    if simulation is not None:
        simulation.stop()
    task, simulation_task = simulation_task, None
    if task is not None:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - it's stopping either way
            pass


def _save_on_stop() -> None:
    """Save the world as the server stops, so the next start carries on from
    here. Not when saves are off (AUTOSAVE_EVERY=0) or nobody is alive; a
    folder that can't be written is logged, and the server still stops."""
    cfg = load_config()
    if simulation is None or cfg.autosave_every <= 0 or not any(a.alive for a in simulation.world.agents):
        return
    day = simulation.world.time.current_tick // 144 + 1
    try:
        manager = SaveManager()
        manager.create_save(f"Stopped on day {day}", simulation.persistence.create_snapshot(),
                            simulation=simulation, autosave=True)
        manager.cleanup_old_autosaves(keep_count=cfg.autosave_keep)
        print(f"💾 Saved the world (day {day}); it carries on when the server starts again.")
    except OSError:
        logger.exception("Couldn't save the world as the server stopped")


async def startup_event():
    """Carry on the newest saved world (or begin one) and start broadcasting it."""
    global simulation, simulation_task, broadcast_task

    print("🌍 Starting Neuronaut World...")
    simulation = _start_world()

    # Start simulation loop in background
    simulation_task = asyncio.create_task(simulation.run())

    # Start broadcast task
    broadcast_task = asyncio.create_task(broadcast_updates())

    print("✅ Neuronaut World is running!")


async def shutdown_event():
    """Stop the world, save it, and stop broadcasting."""
    if broadcast_task:
        broadcast_task.cancel()
    await _stop_world()
    _save_on_stop()
    print("Neuronaut World stopped")


async def broadcast_updates():
    """Send every viewer a snapshot every BROADCAST_INTERVAL seconds.

    The snapshot is serialized once for everyone. A viewer whose socket fails
    or is too slow is dropped (the dashboard reconnects). A failure while
    building the snapshot is logged with its traceback and the loop carries
    on: before, any error other than a disconnect ended this task for good
    and every open dashboard silently stopped updating.
    """
    while True:
        try:
            if simulation and active_websockets:
                message = json.dumps({
                    "type": "simulation_update",
                    "data": simulation.get_state_snapshot(),
                    "tick": simulation.world.time.current_tick,
                })
                for ws in list(active_websockets):
                    try:
                        await asyncio.wait_for(ws.send_text(message), timeout=SEND_TIMEOUT)
                    except Exception as e:  # closed, broken or too slow: drop this viewer
                        logger.info("Dropping a viewer (%s: %s)", type(e).__name__, e)
                        _drop_websocket(ws)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Could not broadcast a snapshot; trying again next time")
        await asyncio.sleep(BROADCAST_INTERVAL)


# REST Endpoints

# What the dashboard needs from this server. The page is read from disk on
# every load, so after a `git pull` it can be newer than a server still running
# the old code: it then finds no ids and nothing opens. The page compares this
# number and code_changed (below) and says to restart. Raise it when the
# dashboard starts relying on something new from the server.
DASHBOARD_API = 16
_CODE_DIRS = ("api", "engine", "world", "agents", "economy", "social", "life")


def _code_mtime() -> float:
    """When the newest Python file of the server was last changed."""
    from config import REPO_DIR
    newest = 0.0
    paths = [REPO_DIR / "main.py", REPO_DIR / "config.py"]
    for name in _CODE_DIRS:
        paths.extend((REPO_DIR / name).rglob("*.py"))
    for path in paths:
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            pass
    return newest


_STARTED_WITH_CODE = _code_mtime()
_code_check = {"at": 0.0, "changed": False}


def code_changed() -> bool:
    """Whether the server's code changed on disk after it started (checked at
    most every 10 s): it's still running the old code until restarted."""
    import time as _time
    now = _time.monotonic()
    if now - _code_check["at"] > 10:
        _code_check["at"] = now
        _code_check["changed"] = _code_mtime() > _STARTED_WITH_CODE + 1
    return _code_check["changed"]


@app.get("/health")
async def health():
    """For load balancers and container health checks: 200 while the world
    is running (paused counts as running), 503 if its loop has stopped.
    Also tells the dashboard whether it and this server are the same code."""
    running = simulation is not None and simulation_task is not None and not simulation_task.done()
    body = {
        "status": "ok" if running else "down",
        "tick": simulation.world.time.current_tick if simulation else None,
        "paused": bool(simulation.paused) if simulation else None,
        "alive_agents": sum(1 for a in simulation.world.agents if a.alive) if simulation else 0,
        "viewers": len(active_websockets),
        "dashboard_api": DASHBOARD_API,
        "code_changed": code_changed(),
        # Begun at start, carried on from a save, loaded or reset; and
        # whether it is saved when the server stops (AUTOSAVE_EVERY > 0)
        "world": {**world_origin, "saved_on_stop": load_config().autosave_every > 0},
    }
    return JSONResponse(status_code=200 if running else 503, content=body)


@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "name": "Neuronaut World",
        "version": "1.0.0",
        "status": "running" if simulation and simulation.running else "stopped",
        "agents": len(simulation.world.agents) if simulation else 0
    }


@app.get("/world")
async def get_world_state():
    """Get current world state with enhanced error handling (cached per tick)"""
    global _world_state_cache

    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Check cache
    current_tick = simulation.world.time.current_tick
    if _world_state_cache["tick"] == current_tick and _world_state_cache["data"] is not None:
        return _world_state_cache["data"]

    try:
        state = simulation.get_state_snapshot()
        # Cache the result
        _world_state_cache["data"] = state
        _world_state_cache["tick"] = current_tick
        return state
    except Exception as e:
        # Enhanced error handling - return partial state if full snapshot fails
        logger.error(f"Error getting state snapshot: {e}")
        try:
            # Return basic state as fallback
            return {
                'world': simulation.world.get_statistics() if hasattr(simulation.world, 'get_statistics') else {},
                'agents': [],  # Skip agents if causing error
                'economy': simulation.economy.get_statistics() if hasattr(simulation.economy, 'get_statistics') else {},
                'events': simulation.event_logger.get_statistics() if hasattr(simulation.event_logger, 'get_statistics') else {},
                'error': f"Partial data: {str(e)}"
            }
        except Exception as fallback_error:
            raise HTTPException(status_code=500, detail=f"Unable to get world state: {str(fallback_error)}")


@app.get("/agents")
async def get_agents(page: int = 1, limit: int = 50):
    """
    Get paginated list of agents

    Args:
        page: Page number (default: 1)
        limit: Items per page (default: 50, max: 500)
    """
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Validate and clamp pagination parameters
    page = max(1, page)
    limit = max(1, min(500, limit))  # Max 500 agents per request

    try:
        # Get alive agents only
        alive_agents = [a for a in simulation.world.agents if a.alive]
        total_agents = len(alive_agents)

        # Calculate pagination
        start_idx = (page - 1) * limit
        end_idx = start_idx + limit
        total_pages = (total_agents + limit - 1) // limit  # Ceiling division

        # Check if page is out of bounds
        if start_idx >= total_agents and total_agents > 0:
            raise HTTPException(status_code=404, detail=f"Page {page} not found. Total pages: {total_pages}")

        # Get paginated slice
        paginated_agents = alive_agents[start_idx:end_idx]

        agents = []
        errors = []

        for agent in paginated_agents:
            try:
                agents.append(agent.to_dict())
            except Exception as e:
                # Log error but continue with other agents
                errors.append(f"Agent {agent.id}: {str(e)[:50]}")
                logger.error(f"Error serializing agent {agent.id}: {e}")

        result = {
            "agents": agents,
            "pagination": {
                "page": page,
                "limit": limit,
                "total": total_agents,
                "pages": total_pages,
                "has_next": page < total_pages,
                "has_prev": page > 1
            }
        }

        if errors:
            result["errors"] = errors[:5]  # Include first 5 errors for debugging

        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting agents: {str(e)}")


@app.get("/agents/{agent_id}")
async def get_agent(agent_id: str):
    """Get specific agent - COMPREHENSIVE PROFILE"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    agent = simulation._get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    # Build comprehensive profile
    profile = simulation.profile_builder.build_profile(agent_id)

    if not profile:
        raise HTTPException(status_code=404, detail="Agent not found")

    return {
        "profile": profile.to_dict(),
        # Also include legacy format for backwards compatibility
        "agent": agent.to_dict(),
    }


@app.get("/agents/{agent_id}/profile")
async def get_agent_full_profile(agent_id: str):
    """Get FULL detailed profile for agent"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    profile = simulation.profile_builder.build_profile(agent_id)

    if not profile:
        raise HTTPException(status_code=404, detail="Agent not found")

    out = profile.to_dict()
    agent = simulation._get_agent_by_id(agent_id)
    if agent is not None:
        from agents.profiles import agent_story
        out['story'] = agent_story(simulation, agent)   # doing, family, know-how, memories
    return out


@app.get("/knowhow")
async def get_knowhow():
    """What people know how to do, in tiers, and how it spread (engine/details.py knowhow_view)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.details import knowhow_view
    return knowhow_view(simulation)


@app.get("/details/{kind}/{item_id}")
async def get_details(kind: str, item_id: str):
    """Anything the dashboard can open, told in full with links to what it
    touches: agent, government, law, faith, knowhow, invention, gathering,
    building or event (engine/details.py)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.details import describe, DESCRIBERS
    if kind not in DESCRIBERS:
        raise HTTPException(status_code=404, detail=f"Unknown kind: {kind}")
    found = describe(simulation, kind, item_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No {kind} {item_id}")
    return found


@app.get("/events")
async def get_events(limit: int = 50, min_importance: int = 1):
    """Get recent events"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    from engine.events import EventImportance

    events = simulation.event_logger.get_recent_events(
        count=limit,
        min_importance=EventImportance(min_importance)
    )

    # Each event's people by name (the dead too), for the page to show and open;
    # it looked names up among the living in the snapshot and showed raw ids
    names = {a.id: a.name for a in simulation.world.agents}
    rows = []
    for e in events:
        row = e.to_dict()
        row["people"] = [{"id": i, "name": names[i]} for i in e.agents_involved if i in names]
        rows.append(row)
    return {"events": rows, "total": len(events)}


@app.get("/consequences")
async def get_consequences():
    """Get detailed consequences list"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    consequences_list = []
    for consequence_id, consequence in simulation.consequence_engine.consequences.items():
        tick = getattr(consequence, 'tick', None)
        consequences_list.append({
            "id": consequence.id,
            "type": consequence.consequence_type,
            "severity": consequence.severity,
            "description": consequence.description,
            "caused_by": consequence.caused_by_action,
            "affected_agents": sorted(consequence.affected_agents),
            "affected": [{"id": i, "name": _name_of(i)} for i in sorted(consequence.affected_agents)],
            "tick": tick,
            "day": tick // 144 + 1 if tick is not None else None,
            "timestamp": consequence.timestamp.isoformat(),
            "secondary_effects": consequence.secondary_consequences
        })

    # Most recent first
    consequences_list.sort(key=lambda x: (x['tick'] or 0, x['timestamp']), reverse=True)

    return {
        "consequences": consequences_list,
        "statistics": simulation.consequence_engine.get_statistics()
    }


@app.get("/economy")
async def get_economy():
    """Get economy statistics"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    done = simulation.action_successes
    market = simulation.economy.market.get_market_statistics()
    minting = simulation.economy.minting
    # The phase is what's in use: coins only once some have been minted (old
    # saves have the market marked "coins" from their first tick, with none)
    phase = market.get("current_currency", "barter")
    if phase == "coins" and minting.total_coins_in_circulation <= 0:
        phase = "commodity" if market.get("commodity_currency") else "barter"
    from world.knowhow import KNOWHOW, NEEDED_FOR, knows
    alive = [a for a in simulation.world.agents if a.alive]
    steps = []
    for action, label in (("trade", "Trade goods (barter)"), ("smelt_ore", "Smelt ore"),
                          ("mint_coins", "Mint coins"), ("open_bank", "Open a bank"),
                          ("apply_for_loan", "Borrow"), ("gamble", "Gamble")):
        need = NEEDED_FOR.get(action)
        steps.append({"action": action, "label": label, "done": done.get(action, 0),
                      "knowhow": need, "knowhow_label": KNOWHOW[need].label if need else None,
                      "can": sum(1 for a in alive if need is None or knows(a, need))})
    return {
        "wealth_stats": simulation.economy.get_wealth_statistics(),
        "market_stats": market,
        "phase": phase,
        "coins_in_circulation": minting.total_coins_in_circulation,
        # how many times each step toward money has been done
        "made": {"smelt_ore": done.get("smelt_ore", 0), "refine_material": done.get("refine_material", 0),
                 "mint_coins": done.get("mint_coins", 0)},
        # what people exchange, and how many know how to (dawn worlds: know-how)
        "exchanges": {a: done.get(a, 0) for a in ("trade", "buy", "sell", "steal", "gamble", "pay_tax", "collect_tax")},
        "steps": steps,
        "alive": len(alive),
    }


@app.post("/characters")
@limiter.limit("5/minute")  # Max 5 character creations per minute
async def create_character(request: Request, char_request: CreateCharacterRequest):
    """Create a custom character"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Parse personality
    personality = None
    if char_request.personality:
        personality = PersonalityProfile(**char_request.personality)

    # Create agent
    agent = simulation.create_agent(
        name=char_request.name,
        age=char_request.age,
        is_player=True
    )

    if personality:
        agent.personality = personality

    # Set gender
    if char_request.gender.lower() == "male":
        agent.gender = Gender.MALE
    elif request.gender.lower() == "female":
        agent.gender = Gender.FEMALE
    else:
        agent.gender = Gender.NON_BINARY

    # Add to world
    import random
    agent.location.x = random.uniform(20, 80)
    agent.location.y = random.uniform(20, 80)
    # SURVIVAL MODE - No free wealth!
    agent.wealth = 0.0

    simulation.world.agents.append(agent)

    # Log creation
    from engine.events import EventGenerator, EventCategory, EventImportance
    title, desc = EventGenerator.agent_born(
        agent.name,
        {'x': agent.location.x, 'y': agent.location.y}
    )
    simulation.event_logger.log_event(
        EventCategory.LIFE,
        EventImportance.MAJOR,  # Player character is major event
        title + " (Player Character)",
        desc + " This is a player-controlled character.",
        simulation.world.time.current_tick,
        [agent.id]
    )

    return {
        "success": True,
        "agent": agent.to_dict()
    }


@app.get("/stats")
async def get_statistics():
    """Get world statistics - COMPREHENSIVE (cached per tick)"""
    global _stats_cache

    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Check cache - only recompute if tick changed
    current_tick = simulation.world.time.current_tick
    if _stats_cache["tick"] == current_tick and _stats_cache["data"] is not None:
        return _stats_cache["data"]

    # Compute expensive statistics
    stats = {
        "world": simulation.world.get_statistics(),
        "events": simulation.event_logger.get_statistics(),
        "economy": simulation.economy.get_wealth_statistics(),
        "agents": {
            "total": len(simulation.world.agents),
            "alive": sum(1 for a in simulation.world.agents if a.alive),
            "player_characters": sum(1 for a in simulation.world.agents if a.is_player and a.alive)
        },
        # OLD SYSTEMS (kept for compatibility)
        "buildings": simulation.building_manager.get_statistics(),
        "innovations": simulation.innovation_manager.get_statistics(),
        "warfare": simulation.warfare_manager.get_statistics(),
        "governance": simulation.governance_manager.get_statistics(),
        "production": simulation.production_manager.get_statistics(),
        "strategy": simulation.strategy_manager.get_statistics(),
        # NEW AUTONOMOUS SYSTEMS
        "experimentation": simulation.experimentation_engine.get_statistics(),
        "dynamic_buildings": simulation.dynamic_building_system.get_statistics(),
        "knowledge": simulation.knowledge_system.get_statistics(),
        "consequences": simulation.consequence_engine.get_statistics(),
        "roles": simulation.role_emergence.get_statistics(),
        "tech_progression": simulation.tech_progression.get_statistics(),
        # CIVILIZATION PROGRESSION - Stone Age → Space Age!
        "civilization": simulation.civilization.get_stats(),
        # STORY ENGINE & ACHIEVEMENTS - Epic narratives and milestones!
        "stories": simulation.story_feed.to_dict(),
        "achievements": simulation.achievement_tracker.to_dict(),
        # META-PROGRESSION - AI Self-Improvement!
        "meta_progression": simulation.meta_progression.to_dict(),
        # POPULATION TRACKING - Births, deaths, demographics over time!
        "population": simulation.get_population_statistics(),
        # WEATHER SYSTEM - Dynamic environmental effects!
        "weather": simulation.weather.get_statistics(),
        # NATURAL DISASTERS - Catastrophic world events!
        "disasters": simulation.disasters.get_statistics(),
    }

    # Cache the result
    _stats_cache["data"] = stats
    _stats_cache["tick"] = current_tick

    return stats


# SAVE/LOAD SYSTEM - Multiple World Saves!

from engine.save_manager import SaveManager

# Initialize save manager
save_manager = SaveManager()


@app.get("/chronicle")
async def get_chronicle(limit: int = 100):
    """The village's history: firsts, milestones, and agents' own words (engine/chronicle.py)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    data = simulation.chronicle.to_dict(limit=max(1, min(limit, 300)))
    # Entries name people as they were then; give the dashboard their ids to
    # open them (the living first when two share a name)
    ids = {}
    for a in sorted(simulation.world.agents, key=lambda a: (a.alive, a.id)):
        ids[a.name] = a.id
    for entry in data["entries"] + data["voices"]:
        entry["people"] = [{"name": n, "id": ids[n]} for n in entry.get("agents") or [] if n in ids]
    return data


@app.get("/annals")
async def get_annals(since_day: Optional[int] = None, before_day: Optional[int] = None, days: int = 10):
    """The village's history day by day (engine/annals.py): the latest `days`
    days in full (or those before `before_day`), every day's population,
    chapters, families and lives; with since_day, what happened since then."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.annals import annals_view
    return annals_view(simulation, since_day=since_day, before_day=before_day, days=max(1, min(days, 60)))


@app.get("/items")
async def get_items():
    """A readable name and a picture for everything people carry or have made
    (world/items.py): "heat_water" is "heated water"."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from world import items
    names = set(items.ICONS)
    engine = getattr(simulation, 'experimentation_engine', None)
    if engine is not None:
        names.update(engine.materials)
        names.update(d.name for d in engine.discoveries.values())
    for agent in simulation.world.agents:
        if agent.alive:
            names.update(agent.inventory.items)
    return {"items": {n: {"label": items.label(n), "icon": items.icon(n)} for n in sorted(names)}}


@app.get("/scenario")
async def get_scenario():
    """How each society of the scenario this world began from is doing
    (engine/scenario_view.py); {"active": false} for a world without one."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.scenario_view import scenario_view
    return scenario_view(simulation)


@app.get("/scenarios")
async def get_scenarios():
    """The scenarios a new world can begin from (scenarios/*.json)."""
    from engine.scenario_view import scenarios_list
    return {"scenarios": scenarios_list()}


class ScenarioRequest(BaseModel):
    scenario: str


@app.post("/scenarios/start")
@limiter.limit("2/minute")
async def start_scenario(request: Request, body: ScenarioRequest):
    """Set the running world aside (saved, so it can be loaded again) and
    begin a new one from a scenario."""
    global simulation, simulation_task, world_origin
    from world import scenarios
    try:
        scenarios.load(body.scenario)
    except scenarios.ScenarioError as e:
        raise HTTPException(status_code=404, detail=str(e))
    set_aside = None
    if simulation is not None and any(a.alive for a in simulation.world.agents):
        day = simulation.world.time.current_tick // 144 + 1
        set_aside = f"Set aside on day {day}"
        try:
            save_manager.create_save(set_aside, simulation.persistence.create_snapshot(), simulation=simulation)
        except OSError:
            logger.exception("Couldn't save the world being set aside")
            raise HTTPException(status_code=500, detail="Couldn't save the running world, so it was left running")
    await _stop_world()
    simulation = _new_world(body.scenario)
    world_origin = {"kind": "scenario", "scenario": simulation.scenario["name"], "tick": 0}
    simulation_task = asyncio.create_task(simulation.run())
    return {"success": True, "scenario": simulation.scenario["name"], "set_aside": set_aside}


@app.get("/village")
async def get_village():
    """The village as it is and its latest happenings (engine/annals.py village_view)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.annals import village_view
    return village_view(simulation)


@app.get("/annals/people")
async def get_annals_people():
    """Everyone who has lived, in the order they came (engine/annals.py register)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.annals import register
    return {"people": register(simulation), "today": simulation.world.time.current_tick // 144 + 1}


@app.get("/society")
async def get_society():
    """Governments and laws, faiths, families, economy and inventions (engine/society.py)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.society import society_snapshot
    return society_snapshot(simulation)


@app.get("/saves")
async def list_saves():
    """Get list of all saves"""
    return {"saves": save_manager.list_saves()}


class SaveRequest(BaseModel):
    name: Optional[constr(strip_whitespace=True, min_length=1, max_length=80)] = None


@app.post("/saves")
async def create_save(save_request: SaveRequest):
    """Create a new save"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    save_name = save_request.name or f"World {len(save_manager.list_saves()) + 1}"

    # Get current world state
    world_data = simulation.persistence.create_snapshot()

    success = save_manager.create_save(save_name, world_data, simulation=simulation)
    return {"success": success, "id": save_manager.last_save_id, "message": f"Saved as '{save_name}'"}


@app.post("/saves/{save_id}/load")
async def load_save(save_id: str):
    """Load a save"""
    global simulation, simulation_task, world_origin

    world_data = save_manager.load_save(save_id)
    if not world_data:
        raise HTTPException(status_code=404, detail="Save not found")
    state_path = save_manager.state_path(save_id)
    if state_path is None:
        # Saves made before full saves existed hold only a summary. (Loading
        # used to "succeed" here and start a fresh, empty world instead.)
        raise HTTPException(status_code=409, detail="This save holds only a summary and can't be loaded")

    # Read it before stopping the world that's running: a save that won't
    # load leaves that world running
    from engine.persistence import load_full_state
    try:
        loaded = load_full_state(str(state_path))
    except Exception as e:  # noqa: BLE001 - say why instead of a bare 500
        logger.exception("Couldn't load save %s", save_id)
        raise HTTPException(status_code=422, detail=f"This save couldn't be loaded: {type(e).__name__}")

    # Stop the current world, then carry on the loaded one exactly as it was saved
    await _stop_world()
    simulation = loaded
    world_origin = {"kind": "loaded", "save": (save_manager.entry(save_id) or {}).get("name"), "id": save_id,
                    "tick": simulation.world.time.current_tick}
    simulation_task = asyncio.create_task(simulation.run())

    return {"success": True, "message": "World loaded successfully"}


@app.delete("/saves/{save_id}")
async def delete_save(save_id: str):
    """Delete a save"""
    success = save_manager.delete_save(save_id)
    if not success:
        raise HTTPException(status_code=404, detail="Save not found")
    return {"success": True, "message": "Save deleted"}


@app.post("/reset")
@limiter.limit("1/minute")  # Max 1 reset per minute (destructive operation)
async def reset_world(request: Request):
    """Reset to a fresh world"""
    global simulation, simulation_task, world_origin

    await _stop_world()
    simulation = _new_world()
    world_origin = {"kind": "new", "tick": 0}
    simulation_task = asyncio.create_task(simulation.run())

    return {"success": True, "message": "World reset successfully"}


# SIMULATION SPEED CONTROLS
@app.post("/simulation/pause")
async def pause_simulation():
    """Pause/unpause simulation"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    simulation.paused = not simulation.paused
    status = "paused" if simulation.paused else "resumed"
    return {"success": True, "paused": simulation.paused, "message": f"Simulation {status}"}


class SetSpeedRequest(BaseModel):
    """Request model for setting simulation speed"""
    speed: str = Field(
        default="normal",
        description="Simulation speed setting"
    )

    @field_validator('speed')
    @classmethod
    def validate_speed(cls, v):
        valid_speeds = ['paused', 'slow', 'normal', 'fast', 'ultra']
        if v not in valid_speeds:
            raise ValueError(f"Speed must be one of: {', '.join(valid_speeds)}")
        return v


@app.post("/simulation/speed")
@limiter.limit("30/minute")  # Max 30 speed changes per minute
async def set_simulation_speed(request: Request, speed_request: SetSpeedRequest):
    """Set simulation speed"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    speed_map = {
        "paused": (True, 1.0),
        "slow": (False, 2.0),
        "normal": (False, 1.0),
        "fast": (False, 0.5),
        "ultra": (False, 0.1)
    }

    # Validation already done by Pydantic
    paused, tick_rate = speed_map[speed_request.speed]
    simulation.paused = paused
    simulation.tick_rate = tick_rate

    return {
        "success": True,
        "speed": speed_request.speed,
        "tick_rate": tick_rate,
        "paused": paused
    }


@app.get("/simulation/status")
async def get_simulation_status():
    """Get simulation running status"""
    if not simulation:
        return {"running": False, "paused": False, "speed": "stopped"}

    # Determine speed from tick_rate
    if simulation.paused:
        speed = "paused"
    elif simulation.tick_rate >= 2.0:
        speed = "slow"
    elif simulation.tick_rate >= 1.0:
        speed = "normal"
    elif simulation.tick_rate >= 0.5:
        speed = "fast"
    else:
        speed = "ultra"

    return {
        "running": simulation.running,
        "paused": simulation.paused,
        "speed": speed,
        "tick_rate": simulation.tick_rate,
        "current_day": simulation.world.time.day
    }


@app.post("/disasters/trigger")
async def trigger_disaster(request: dict):
    """Force a disaster to occur (for testing/god mode)"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    from world.disasters import DisasterType, DisasterSeverity

    disaster_type_str = request.get("type", "earthquake")
    severity_str = request.get("severity", "moderate")

    try:
        disaster_type = DisasterType(disaster_type_str.lower())
        severity = DisasterSeverity(severity_str.lower())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid disaster type or severity")

    current_tick = simulation.world.time.current_tick
    simulation.disasters.force_disaster(disaster_type, severity, current_tick)

    return {
        "success": True,
        "message": f"Triggered {severity.value} {disaster_type.value}",
        "disaster_type": disaster_type.value,
        "severity": severity.value
    }


# STORY ENGINE & ACHIEVEMENTS - EPIC NARRATIVES!

@app.get("/stories")
async def get_stories():
    """Get epic stories from the story feed"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    data = simulation.story_feed.to_dict()
    # Tellers by name, the dead too (the page looked them up among the living)
    names = {a.id: a.name for a in simulation.world.agents}
    for story in data.get('recent_stories', []):
        story['teller_people'] = [{"id": i, "name": names[i]} for i in story.get('tellers', []) if i in names]
    return data


@app.get("/achievements")
async def get_achievements():
    """Get all achievements (agent + civilization)"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    return simulation.achievement_tracker.to_dict()


# NEW ENDPOINTS FOR NEW SYSTEMS

@app.get("/buildings")
async def get_buildings():
    """Get all buildings with category information"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Every building: finished, going up, and fallen (the tab counts each);
    # condition is 0-1, and age is in sim days (built_date is wall-clock)
    now = simulation.world.time.current_tick
    homes = {}
    for a in simulation.world.agents:
        if a.alive and getattr(a, 'home_id', None):
            homes.setdefault(a.home_id, []).append({'id': a.id, 'name': a.name})
    buildings = []
    for building in simulation.dynamic_building_system.buildings.values():
        design = simulation.dynamic_building_system.designs.get(building.design_id)
        built = getattr(building, 'built_tick', None)
        buildings.append({
            'id': building.id,
            'name': building.name,
            'category': design.category if design else "Unknown",
            'purposes': design.intended_purposes if design else [],
            'location': {'x': building.location[0], 'y': building.location[1]},
            'builders': [{'id': i, 'name': _name_of(i)} for i in sorted(building.builder_ids)],
            'residents': homes.get(building.id, []),
            'materials_used': building.materials_used,
            'built_day': built // 144 + 1 if built is not None else None,
            'age_days': (now - built) // 144 if built is not None else None,
            'durability': round(max(0.0, min(1.0, building.durability)), 3),
            'shelter_value': building.shelter_value,
            'is_complete': building.is_complete,
            'construction_progress': building.construction_progress,
            'collapsed': building.collapsed
        })

    return {"buildings": buildings, "total": len(buildings)}


@app.get("/lab")
async def get_lab():
    """What experimenting has come to: what's been made and by whom, the
    newest, who experiments, what keeps failing (engine/society.py)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.society import lab_snapshot
    return lab_snapshot(simulation)


@app.get("/experiments")
async def get_experiments():
    """Get all experiments - discoveries and failures with rich detail"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Get discoveries with full detail
    discoveries = []
    for discovery in simulation.experimentation_engine.discoveries.values():
        # Get discoverer name
        discoverer = None
        for agent in simulation.world.agents:
            if agent.id == discovery.discovered_by:
                discoverer = agent.name
                break

        # Extract intent data if available
        intent_data = None
        if discovery.intent:
            intent_data = {
                'problem': discovery.intent.problem,
                'goal': discovery.intent.goal,
                'reasoning': discovery.intent.reasoning,
                'hypothesis': discovery.intent.hypothesis,
                'motivation': discovery.intent.motivation
            }

        discoveries.append({
            'id': discovery.id,
            'name': discovery.name,
            'discovered_by_id': discovery.discovered_by,
            'discovered_by_name': discoverer or 'Unknown',
            'discovery_date': discovery.discovery_date.isoformat(),
            'material_name': discovery.material.name if discovery.material else None,
            'properties': [prop.value for prop in discovery.properties] if discovery.properties else [],
            'recipe': discovery.recipe,
            'effectiveness': discovery.effectiveness,
            'category': discovery.category.value,  # What domain: cooking, crafting, etc.
            # ENHANCED: Full discovery story
            'description': discovery.description,
            'discovery_context': discovery.discovery_context,
            'known_by_count': len(discovery.known_by),
            'known_by_ids': list(discovery.known_by),
            'times_used': discovery.times_used,
            'success_rate': discovery.success_rate,
            # CHAIN-OF-THOUGHT: Agent's reasoning
            'intent': intent_data,
        })

    # Get failures with full detail
    failures = []
    for failure in simulation.experimentation_engine.failed_experiments:
        # Get agent name
        agent_name = None
        for agent in simulation.world.agents:
            if agent.id == failure['agent_id']:
                agent_name = agent.name
                break

        failures.append({
            'agent_id': failure['agent_id'],
            'agent_name': agent_name or 'Unknown',
            'inputs': failure['inputs'],
            'method': failure['method'],
            'category': failure.get('category', 'material_science'),  # What domain
            'reason': failure['reason'],
            'date': failure['date'].isoformat(),
            # ENHANCED: Full failure story
            'lesson_learned': failure.get('lesson_learned'),
            'consequences': failure.get('consequences', {}),
            # CHAIN-OF-THOUGHT: Agent's reasoning
            'intent': failure.get('intent'),
        })

    # Get all materials (base + discovered)
    materials = []
    for mat_name, material in simulation.experimentation_engine.materials.items():
        materials.append({
            'name': material.name,
            'hardness': material.hardness,
            'properties': [prop.value for prop in material.all_properties()],
            'is_base': mat_name in ['wood', 'stone', 'clay', 'plant_fiber', 'water', 'sand', 'metal_ore', 'hide']
        })

    return {
        "discoveries": discoveries,
        "failures": failures,
        "materials": materials,
        "total_discoveries": len(discoveries),
        "total_failures": len(failures),
        "success_rate": len(discoveries) / (len(discoveries) + len(failures)) if (len(discoveries) + len(failures)) > 0 else 0
    }


@app.get("/innovations")
async def get_innovations():
    """Get all innovations discovered"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    innovations = [i.to_dict() for i in simulation.innovation_manager.innovations.values()]
    return {"innovations": innovations, "total": len(innovations)}


@app.get("/conflicts")
async def get_conflicts():
    """Get active conflicts"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    conflicts = list(simulation.warfare_manager.active_conflicts.values())
    return {
        "active_conflicts": len(conflicts),
        "conflicts": [
            {
                "id": c.id,
                "type": c.conflict_type.value,
                "reason": c.reason.value,
                "side_a_size": len(c.side_a),
                "side_b_size": len(c.side_b),
                "turns_elapsed": c.turns_elapsed,
            }
            for c in conflicts
        ]
    }


@app.get("/politics")
async def get_politics():
    """Get political landscape - governments, power structures, authority"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    try:
        # Get all governments with enhanced data
        governments = []
        for g in simulation.governance_manager.governments.values():
            if g.active:
                governments.append({
                    "id": g.id,
                    "name": g.name,
                    "type": g.government_type.value,
                    "citizens": len(g.citizens),
                    "approval": g.approval_rating,
                    "leader": _name_of(g.leader_id),
                    "leader_id": g.leader_id,
                    "laws": len(g.laws) if hasattr(g, 'laws') else 0,
                    "authority": g.authority if hasattr(g, 'authority') else 0.5
                })
        
        # Get governance stats
        gov_stats = simulation.governance_manager.get_statistics()
        
        return {
            "governments": governments,
            "total_governments": len(governments),
            "total_citizens": sum(len(g.citizens) for g in simulation.governance_manager.governments.values() if g.active),
            "statistics": gov_stats
        }
    except Exception as e:
        logger.error(f"Error getting politics data: {e}")
        return {
            "governments": [],
            "total_governments": 0,
            "error": str(e)
        }


@app.get("/governments")
async def get_governments():
    """Get all governments"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Standing governments, then the fallen; each with how it's run, its laws,
    # elections and latest events (engine/details.py); /details/government/{id}
    # tells the rest
    from engine.details import government_cards
    cards = government_cards(simulation)
    standing = [c for c in cards if c["active"]]
    alive = {a.id for a in simulation.world.agents if a.alive}
    under = set()
    for g in simulation.governance_manager.governments.values():
        if g.active:
            under |= set(g.citizens) & alive
    return {"governments": standing, "fallen": [c for c in cards if not c["active"]], "total": len(standing),
            "under_government": len(under), "alive": len(alive)}


@app.get("/knowledge")
async def get_knowledge():
    """Get all knowledge records"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    knowledge_records = [
        {
            "id": kr.id,
            "name": kr.name,
            "type": kr.knowledge_type,
            "content": kr.content,
            "author": kr.original_author,
            "transmission_method": kr.transmission_method,
            "accuracy": kr.accuracy,
            "known_by_count": len(kr.known_by),
            "times_taught": kr.times_taught,
            "mutation_count": kr.mutation_count,
            "has_mutated": kr.content != kr.original_content,
        }
        for kr in simulation.knowledge_system.knowledge_records.values()
    ]
    return {"knowledge": knowledge_records, "total": len(knowledge_records)}


@app.get("/knowledge/libraries")
async def get_knowledge_libraries():
    """Get all libraries"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    libraries = [
        {
            "id": lib.id,
            "name": lib.name,
            "location": {"x": lib.location[0], "y": lib.location[1]},
            "founder": lib.founded_by,
            "founded_date": lib.founded_date.isoformat(),
            "documents_count": len(lib.documents),
            "total_knowledge": lib.total_knowledge_pieces,
            "visitors_count": len(lib.visitors),
            "times_visited": lib.times_visited,
            "is_famous": lib.is_famous,
            "librarian": lib.librarian_id,
        }
        for lib in simulation.knowledge_system.libraries.values()
    ]
    return {"libraries": libraries, "total": len(libraries)}


@app.get("/knowledge/teaching")
async def get_teaching_sessions():
    """Get recent teaching sessions"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    # Get last 50 teaching sessions
    recent_sessions = simulation.knowledge_system.teaching_sessions[-50:]

    sessions = [
        {
            "id": ts.id,
            "teacher": ts.teacher_id,
            "students_count": len(ts.student_ids),
            "knowledge_count": len(ts.knowledge_taught),
            "date": ts.session_date.isoformat(),
            "teacher_skill": ts.teacher_skill,
            "method": ts.method,
        }
        for ts in recent_sessions
    ]
    return {"sessions": sessions, "total": len(sessions)}


@app.get("/materials")
async def get_materials():
    """Get all materials organized by category (for card-based display)"""
    category_summary = {}

    for category in MaterialCategory:
        materials_in_category = get_materials_by_category(category)
        if materials_in_category:
            category_summary[category.value] = {
                "name": category.value.replace('_', ' ').title(),
                "count": len(materials_in_category),
                "materials": [
                    {
                        "id": mat.id,
                        "name": mat.name,
                        "description": mat.description,
                        "hardness": mat.hardness,
                        "weight": mat.weight,
                        "durability": mat.durability,
                        "flammable": mat.flammable,
                        "edible": mat.edible,
                        "liquid": mat.liquid,
                        "tags": mat.tags
                    }
                    for mat in materials_in_category
                ]
            }

    return {
        "categories": category_summary,
        "total_materials": len(ALL_MATERIALS)
    }


@app.get("/materials/{category}")
async def get_materials_by_category_endpoint(category: str):
    """Get detailed materials in a specific category"""
    try:
        cat = MaterialCategory(category)
        materials = get_materials_by_category(cat)
        return {
            "category": category,
            "materials": [
                {
                    "id": mat.id,
                    "name": mat.name,
                    "description": mat.description,
                    "hardness": mat.hardness,
                    "weight": mat.weight,
                    "durability": mat.durability,
                    "flammable": mat.flammable,
                    "edible": mat.edible,
                    "liquid": mat.liquid,
                    "stackable": mat.stackable,
                    "tags": mat.tags,
                    "discovered_by": mat.discovered_by,
                    "discovery_method": mat.discovery_method
                }
                for mat in materials
            ]
        }
    except ValueError:
        raise HTTPException(status_code=404, detail="Category not found")


@app.get("/recipes")
async def get_recipes():
    """Get all crafting recipes"""
    return {
        "recipes": [
            {
                "id": recipe.id,
                "name": recipe.name,
                "description": recipe.description,
                "output_item": recipe.output_item,
                "output_quantity": recipe.output_quantity,
                "inputs": recipe.inputs,
                "requires_fire": recipe.requires_fire,
                "requires_water": recipe.requires_water,
                "requires_tool": recipe.requires_tool,
                "required_skill": recipe.required_skill,
                "min_skill_level": recipe.min_skill_level,
                "is_basic": recipe.is_basic,
                "difficulty": recipe.difficulty,
                "times_crafted": recipe.times_crafted
            }
            for recipe in ALL_RECIPES.values()
        ],
        "total": len(ALL_RECIPES)
    }


@app.get("/agents/{agent_id}/inventory")
async def get_agent_inventory(agent_id: str):
    """Get agent's inventory organized by material category"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    agent = simulation._get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    # Organize inventory by category
    inventory_by_category = {}

    for item_id, quantity in agent.inventory.items.items():
        material = get_material(item_id)
        if material:
            category = material.category.value
            if category not in inventory_by_category:
                inventory_by_category[category] = {
                    "name": category.replace('_', ' ').title(),
                    "items": []
                }

            inventory_by_category[category]["items"].append({
                "id": material.id,
                "name": material.name,
                "description": material.description,
                "quantity": quantity,
                "hardness": material.hardness,
                "weight": material.weight,
                "durability": material.durability,
                "tags": material.tags
            })

    return {
        "agent_id": agent_id,
        "agent_name": agent.name,
        "inventory_by_category": inventory_by_category,
        "total_items": agent.inventory.get_total_items(),
        "capacity": agent.inventory.capacity
    }


@app.get("/roles")
async def get_emergent_roles():
    """Who does what: jobs, the roles people have now (named by themselves)
    and the ones they've left (engine/society.py roles_snapshot)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.society import roles_snapshot
    return roles_snapshot(simulation)


@app.get("/fun/stats")
async def get_fun_statistics():
    """Get fun system statistics - celebrations, games, art!"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    stats = simulation.fun_system.get_stats()

    return {
        "celebrations": {
            "total": stats['total_celebrations'],
            "active": stats['active_celebrations'],
            "traditions_count": stats['traditions_count'],
            "most_popular_tradition": stats.get('most_popular_tradition')
        },
        "games": {
            "total": stats['total_games'],
            "active": stats['active_games']
        },
        "art": {
            "total_created": stats['total_art']
        }
    }


@app.get("/culture")
async def get_culture():
    """Celebrations people chose to throw (host, guests, why), gatherings,
    art and its makers, games and their winners (engine/society.py)."""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from engine.society import culture_snapshot
    return culture_snapshot(simulation)


@app.get("/fun/celebrations")
async def get_celebrations():
    """Get all active and recent celebrations"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    active_celebrations = []
    for celebration in simulation.fun_system.active_celebrations.values():
        active_celebrations.append({
            "id": celebration.id,
            "type": celebration.celebration_type.value,
            "name": celebration.celebration_name,
            "organizer_id": celebration.organizer_id,
            "participants": list(celebration.participants),
            "participant_count": len(celebration.participants),
            "location": celebration.location,
            "trigger_event": celebration.trigger_event,
            "duration_remaining": celebration.duration_ticks,
            "mood_boost": celebration.mood_boost
        })

    recent_celebrations = []
    for celebration in simulation.fun_system.celebration_history[-10:]:  # Last 10
        recent_celebrations.append({
            "id": celebration.id,
            "type": celebration.celebration_type.value,
            "name": celebration.celebration_name,
            "participant_count": len(celebration.participants),
            "trigger_event": celebration.trigger_event
        })

    return {
        "active": active_celebrations,
        "recent": recent_celebrations,
        "traditions": simulation.fun_system.traditions
    }


@app.get("/fun/games")
async def get_games():
    """Get all active and recent games"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    active_games = []
    for game in simulation.fun_system.active_games.values():
        active_games.append({
            "id": game.id,
            "type": game.game_type.value,
            "players": game.players,
            "player_count": len(game.players),
            "stakes": game.stakes,
            "spectators": list(game.spectators),
            "completed": game.completed
        })

    recent_games = []
    for game in simulation.fun_system.game_history[-10:]:  # Last 10
        if game.winner:
            recent_games.append({
                "id": game.id,
                "type": game.game_type.value,
                "winner": game.winner,
                "players": game.players,
                "scores": game.scores
            })

    return {
        "active": active_games,
        "recent": recent_games
    }


@app.get("/fun/art")
async def get_art_pieces():
    """Get all art created in the civilization"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    art_pieces = []
    for art in simulation.fun_system.art_pieces.values():
        # Get creator name
        creator = simulation._get_agent_by_id(art.creator_id)
        creator_name = creator.name if creator else "Unknown"

        art_pieces.append({
            "id": art.id,
            "type": art.art_type,
            "title": art.title,
            "creator_id": art.creator_id,
            "creator_name": creator_name,
            "quality": art.quality,
            "fame_generated": art.fame_generated,
            "cultural_value": art.cultural_value,
            "created_at": art.created_at.isoformat(),
            "viewer_count": len(art.viewers),
            "reactions": art.reactions
        })

    # Sort by quality
    art_pieces.sort(key=lambda x: x['quality'], reverse=True)

    return {
        "art_pieces": art_pieces,
        "total_art": len(art_pieces),
        "by_type": {
            art_type: len([a for a in art_pieces if a['type'] == art_type])
            for art_type in set(a['type'] for a in art_pieces)
        }
    }


@app.get("/agents/{agent_id}/fun")
async def get_agent_fun_stats(agent_id: str):
    """Get fun statistics for a specific agent"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")

    stats = simulation.fun_system.get_agent_fun_stats(agent_id)

    return stats


# WebSocket endpoint for real-time updates
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket for real-time world updates"""
    await websocket.accept()
    active_websockets.append(websocket)

    try:
        # Send initial state
        if simulation:
            state = simulation.get_state_snapshot()
            await websocket.send_json(state)

        # Keep connection alive
        while True:
            # Wait for client messages (ping/pong)
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
            except asyncio.TimeoutError:
                # Send ping
                await websocket.send_json({"type": "ping"})

    except WebSocketDisconnect:
        pass
    finally:
        # The broadcast loop may already have dropped it
        _drop_websocket(websocket)


# Serve static files (web interface)
@app.get("/app")
async def serve_app():
    """Serve enhanced web interface"""
    return FileResponse(WEB_DIR / "enhanced.html")


@app.get("/app/town_map.js")
async def serve_town_map():
    """The map renderer used by /app (web/town_map.js)"""
    return FileResponse(WEB_DIR / "town_map.js", media_type="application/javascript")


@app.get("/map")
async def get_map():
    """Terrain grid and resource spots, for drawing the map (world/town_view.py)"""
    if not simulation:
        raise HTTPException(status_code=503, detail="Simulation not running")
    from world.town_view import map_layout
    return map_layout(simulation)


@app.get("/game")
async def serve_game_interface():
    """The dashboard's old address"""
    return RedirectResponse("/app")


# Run the server with main.py: it reads the settings (HOST, PORT, ...).
