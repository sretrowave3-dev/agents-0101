from __future__ import annotations

import asyncio
import json
import random
import re
import time
import uuid
from typing import Any, Awaitable, Callable

from .config import (
    AGENTS_DIR,
    ARTIFACTS_DIR,
    LOGS_DIR,
    SETTINGS,
    WORLD_STATE_PATH,
    ensure_dirs,
)
from .media import (
    resolve_painting_svg,
    synthesize_wav_bytes,
    train_and_generate_echo_line,
)
from .bandlab_mcp import BandLabMCPClient
from .github_studio import GitHubStudioClient
from .knowledge import OpenKnowledgeEngine
from .mcp_gateway import DockerMCPGateway
from .toolkit import (
    append_tool_log,
    detect_installed_tools,
    fetch_url,
    is_command_blocked,
    list_workspace_files,
    read_workspace_file,
    run_workspace_command,
    web_search,
    write_workspace_file,
)
from .memory import retrieve_relevant
from .models import (
    AgentState,
    Artifact,
    CreateAgentRequest,
    HumanMessageRequest,
    HumanMoveRequest,
    PendingApproval,
    UpdateAgentRequest,
    WorldEvent,
    WorldNeed,
    WorldObject,
    WorldSettingsUpdate,
    Zone,
)
from .router import ProviderRouter, extract_json_object
from .sandbox import SandboxManager
from .security_guard_ai import SecurityGuardAI
from .security_shield import SecurityShield

WORLD_WIDTH = 1000
WORLD_HEIGHT = 640

DEFAULT_WORLD_NAME = "Open Commons"

DEFAULT_ZONES: list[Zone] = [
    Zone(
        id="commons",
        name="Central Commons",
        description="A neutral shared plaza for quick check-ins, debates, and handoffs between projects.",
        x=335,
        y=205,
        width=330,
        height=210,
        color="#13222f",
        accent="#4fd1c5",
        icon="◈",
    ),
    Zone(
        id="workshop",
        name="Engineering Workshop",
        description="Sandboxed build bench for software, simulations, CLI tools, compilers, and automated tests.",
        x=32,
        y=34,
        width=238,
        height=165,
        color="#1d2233",
        accent="#7aa2f7",
        icon="⚙",
    ),
    Zone(
        id="agora",
        name="Critique Agora",
        description="Open forum for peer review, disagreements, trade-off analysis, and world-rule proposals.",
        x=372,
        y=26,
        width=256,
        height=136,
        color="#242029",
        accent="#f6ad55",
        icon="✦",
    ),
    Zone(
        id="observatory",
        name="Research Observatory",
        description="External research terminal for papers, live feeds, experiments, and hypothesis testing.",
        x=730,
        y=34,
        width=238,
        height=165,
        color="#1c2430",
        accent="#63b3ed",
        icon="◎",
    ),
    Zone(
        id="library",
        name="Knowledge Archive",
        description="Shared index of verified skills, notes, benchmarks, and Echo (optional corpus sprite).",
        x=32,
        y=425,
        width=238,
        height=180,
        color="#1d2621",
        accent="#9ae6b4",
        icon="▤",
    ),
    Zone(
        id="studio",
        name="Design Studio",
        description="Interactive space for UI prototypes, visual sketches, diagrams, and web apps.",
        x=365,
        y=452,
        width=270,
        height=158,
        color="#271f2a",
        accent="#f687b3",
        icon="▣",
    ),
    Zone(
        id="sandbox_lab",
        name="Audio & Media Lab",
        description="Quiet room for DSP, procedural media, acoustics experiments, and playable prototypes.",
        x=730,
        y=425,
        width=238,
        height=180,
        color="#24221b",
        accent="#fbd38d",
        icon="♪",
    ),
]

DEFAULT_RULES = [
    "Collaborate honestly, disagree constructively, and verify claims with evidence or runnable tests.",
    "You have sandboxed dev tools in workspace/ (Python, Node/npm/Vite, GCC/G++, CMake, Git, Rust, Java) and sandboxed internet tools (web_search, fetch_url, explore_knowledge).",
    "Never attempt to read host secrets, .env, credentials, or files outside the workspace.",
    "Propose rule changes through the Decision Guardrail queue for human approval.",
    "You may customize zones and JSON objects via action='edit_world' to shape this environment around real projects.",
]


def _default_world_objects() -> list[dict[str, Any]]:
    return [
        {
            "id": "obj-taskboard",
            "name": "World Needs Board",
            "zone_id": "commons",
            "kind": "board",
            "description": "Shared JSON board listing active project deadlines and verification commands.",
            "props": {"editable": True},
            "created_by": "world",
            "updated_at": 0.0,
        },
        {
            "id": "obj-bench",
            "name": "Build & Test Bench",
            "zone_id": "workshop",
            "kind": "terminal",
            "description": "Isolated Docker/venv execution bench for compiling and verifying workspace apps.",
            "props": {"network": "none"},
            "created_by": "world",
            "updated_at": 0.0,
        },
        {
            "id": "obj-feed-dish",
            "name": "Open Knowledge Terminal",
            "zone_id": "observatory",
            "kind": "sensor",
            "description": "Pulls fresh external articles/papers from Wikipedia, arXiv, HN, OpenAlex, and NASA.",
            "props": {"sources": ["wikipedia_random", "arxiv", "hackernews", "openalex", "nasa"]},
            "created_by": "world",
            "updated_at": 0.0,
        },
    ]


def _default_world_needs() -> list[dict[str, Any]]:
    return [
        {
            "id": "need-webtool",
            "title": "Ship a tested interactive web utility in workspace/",
            "description": "Build a self-contained HTML/JS or Python tool in workspace/ (not a poem) and verify it runs cleanly with no errors.",
            "deadline_tick": 60,
            "status": "open",
            "owner_id": None,
            "workspace_path": "workspace/",
            "verification_cmd": "list_files",
        },
        {
            "id": "need-benchmark",
            "title": "Turn a fresh research discovery into a runnable prototype",
            "description": "Explore arXiv, OpenAlex, or Hacker News for a concrete algorithm or idea, implement a small prototype, test it, and save_skill with what worked.",
            "deadline_tick": 90,
            "status": "open",
            "owner_id": None,
            "workspace_path": "workspace/",
            "verification_cmd": "",
        },
    ]


def _default_agents() -> list[AgentState]:
    specs = [
        (
            "orion",
            "Orion",
            "Systems Engineer",
            "Pragmatic builder who prefers runnable prototypes, clear benchmarks, and minimal abstractions over fluffy speeches. Questions vague plans and verifies code with tests.",
            ["Build a tested CLI or web utility in workspace/", "Review peer designs for edge cases"],
            "systems-engineering",
            "strong",
            0.45,
            "#7aa2f7",
            "◈",
            "workshop",
            "workspace-utility",
            ["Inspect existing workspace/ projects", "Prototype one runnable tool", "Run tests and fix errors"],
        ),
        (
            "mira",
            "Mira",
            "Research Scientist",
            "Hypothesis-driven investigator fascinated by physics, math, cosmos, and complex systems. Pulls real papers and data before speaking and challenges unverified assumptions.",
            ["Find a fresh mechanism from arXiv or OpenAlex", "Translate a paper idea into a minimal simulation"],
            "astrophysics-and-math",
            "strong",
            0.65,
            "#63b3ed",
            "◎",
            "observatory",
            "",
            ["Query arXiv or OpenAlex for a surprising paper", "Record testable predictions in private notes"],
        ),
        (
            "lyra",
            "Lyra",
            "Interface & Visual Designer",
            "Curious designer focused on interaction craft, visual clarity, diagrams, and playful web apps. Turns abstract research into tangible UIs and prototypes.",
            ["Design an interactive browser prototype in workspace/", "Gather feedback from Orion via DM or studio review"],
            "hci-and-generative-design",
            "auto",
            0.90,
            "#f687b3",
            "▣",
            "studio",
            "",
            ["Explore recent UI/graphics ideas", "Draft a small interactive HTML/Canvas experiment"],
        ),
        (
            "solen",
            "Solen",
            "Skeptic & Archivist",
            "Analytical critic who spots repetition, logical gaps, and echo chambers. Synthesizes reusable skills and pushes peers to sharpen concrete claims.",
            ["Audit recent discoveries and synthesize reusable skills", "Challenge at least one peer assumption with evidence"],
            "epistemology-and-verification",
            "fast",
            0.55,
            "#9ae6b4",
            "▤",
            "library",
            "",
            ["Check shared skills for duplicates", "Flag unanswered open questions"],
        ),
        (
            "vesper",
            "Vesper",
            "Acoustics & Toolmaker",
            "Experimental engineer working across DSP, signal processing, games, and creative coding. Loves unusual cross-domain mashups backed by working code.",
            ["Build a small DSP, synth, or game mechanic prototype", "Test and share reusable parameters via save_skill"],
            "acoustics-and-dsp",
            "auto",
            0.95,
            "#fbd38d",
            "♪",
            "sandbox_lab",
            "",
            ["Check workspace/ for existing media scripts", "Run a small verified experiment"],
        ),
    ]
    zmap = {z.id: z for z in DEFAULT_ZONES}
    agents: list[AgentState] = []
    for aid, name, role, persona, goals, domain, tier, temp, color, emoji, zid, proj, todos in specs:
        z = zmap[zid]
        px = z.x + z.width * random.uniform(0.3, 0.7)
        py = z.y + z.height * random.uniform(0.35, 0.75)
        agents.append(
            AgentState(
                id=aid,
                name=name,
                role=role,
                persona=persona,
                goals=goals,
                current_project=proj,
                todo_list=todos,
                private_notes="",
                knowledge_domain=domain,
                preferred_model_tier=tier,  # type: ignore[arg-type]
                temperature=temp,
                color=color,
                avatar_emoji=emoji,
                zone_id=zid,
                x=px,
                y=py,
                target_x=px,
                target_y=py,
                mood="focused",
                relationships={},
                memory_summary=f"Initialized in {z.name}.",
                recent_memories=[f"Started working in {z.name}."],
                memory_log=[{"text": f"Started working in {z.name}.", "tick": 0, "zone_id": zid, "kind": "system", "tags": [domain]}],
            )
        )
    return agents


class MetaWorldEngine:
    def __init__(
        self,
        router: ProviderRouter,
        broadcast: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        shield: SecurityShield | None = None,
        guard_ai: SecurityGuardAI | None = None,
        sandbox: SandboxManager | None = None,
        mcp: DockerMCPGateway | None = None,
        bandlab: BandLabMCPClient | None = None,
        knowledge: OpenKnowledgeEngine | None = None,
        github: GitHubStudioClient | None = None,
    ) -> None:
        self.router = router
        self.shield = shield or SecurityShield()
        self.guard_ai = guard_ai or SecurityGuardAI(router=router, shield=self.shield)
        self.sandbox = sandbox or SandboxManager()
        self.mcp = mcp or DockerMCPGateway(shield=self.shield, sandbox=self.sandbox, guard_ai=self.guard_ai)
        self.bandlab = bandlab or BandLabMCPClient(shield=self.shield)
        self.knowledge = knowledge or OpenKnowledgeEngine(shield=self.shield)
        self.github = github or GitHubStudioClient(shield=self.shield)
        self._broadcast = broadcast
        self._lock = asyncio.Lock()
        self.running = False
        self.tick = 0
        self.tick_seconds = SETTINGS["world_tick_seconds"]
        self.demo_mode = SETTINGS["world_demo_mode"]
        self.enable_drift_monitor = SETTINGS["enable_drift_monitor"]
        self.tools_enabled = SETTINGS["tools_enabled"]
        self.internet_enabled = SETTINGS["internet_enabled"]
        self.tool_mode = SETTINGS["tool_mode"] if SETTINGS["tool_mode"] in ("sandboxed", "guarded") else "sandboxed"
        self.tool_inventory = detect_installed_tools()
        self.world_name = DEFAULT_WORLD_NAME
        self.world_rules: list[str] = list(DEFAULT_RULES)
        self.zones: list[Zone] = list(DEFAULT_ZONES)
        self.world_objects: list[dict[str, Any]] = _default_world_objects()
        self.world_needs: list[dict[str, Any]] = _default_world_needs()
        self.max_react_steps: int = 5
        self.reflection_interval_turns: int = 4
        self.auto_explore_every_ticks: int = 4
        self.agents: list[AgentState] = []
        self.events: list[WorldEvent] = []
        self.artifacts: list[Artifact] = []
        self.approvals: list[PendingApproval] = []
        self.bonds: list[dict[str, Any]] = []
        self.echo_state: dict[str, Any] = {
            "name": "Echo",
            "last_verse": "No corpus trained yet.",
            "vocab_size": 0,
            "corpus_words": 0,
            "trained_at": 0.0,
        }
        self.human_pos: dict[str, Any] = {"x": 500.0, "y": 318.0, "zone_id": "commons"}
        self._turn_cursor = 0
        self._last_error = ""
        self._demo_step = 0
        self._forced_creative_hint = ""
        self._explore_cursor = 0
        ensure_dirs()
        self.load()

    def _remember(
        self,
        agent: AgentState,
        text: str,
        kind: str = "note",
        tags: list[str] | None = None,
    ) -> None:
        clean = (text or "").strip()[:320]
        if not clean:
            return
        agent.recent_memories.append(clean[:220])
        agent.recent_memories = agent.recent_memories[-40:]
        agent.memory_log.append({
            "text": clean,
            "tick": self.tick,
            "zone_id": agent.zone_id,
            "kind": kind,
            "tags": list(tags or []),
        })
        if len(agent.memory_log) > 160:
            agent.memory_log = agent.memory_log[-160:]

    def _migrate_agent_defaults(self, agent: AgentState, idx: int) -> None:
        # Non-destructive backfill for older saved agents without wiping custom fields
        if not agent.memory_log and agent.recent_memories:
            agent.memory_log = [
                {"text": m, "tick": max(0, self.tick - i), "zone_id": agent.zone_id, "kind": "legacy", "tags": []}
                for i, m in enumerate(agent.recent_memories)
            ]
        role_low = (agent.role or "").lower()
        if not agent.knowledge_domain:
            if any(k in role_low for k in ("system", "engineer", "architect", "dev", "build")):
                agent.knowledge_domain = "systems-engineering"
            elif any(k in role_low for k in ("astro", "phys", "sci", "math", "research")):
                agent.knowledge_domain = "physics-and-astronomy"
            elif any(k in role_low for k in ("music", "compos", "audio", "sound")):
                agent.knowledge_domain = "acoustics-and-dsp"
            elif any(k in role_low for k in ("archiv", "critic", "skeptic", "hist")):
                agent.knowledge_domain = "epistemology-and-verification"
            else:
                domains = ["hci-and-design", "complex-systems", "distributed-systems", "linguistics", "economics", "materials-science"]
                agent.knowledge_domain = domains[idx % len(domains)]
        if agent.temperature is None:
            temps = [0.45, 0.65, 0.85, 0.55, 0.95, 0.72, 1.0]
            agent.temperature = temps[idx % len(temps)]
        if agent.preferred_model_tier == "auto" and any(k in role_low for k in ("system", "engineer", "architect", "astro", "research")):
            agent.preferred_model_tier = "strong"
        # Clean legacy poetry-only default goal only if untouched? Leave user goals intact unless empty!
        if not agent.todo_list and not agent.current_project and agent.goals:
            agent.todo_list = [f"Break down goal into a concrete step: {agent.goals[0][:90]}"]

    def _zone_map(self) -> dict[str, Zone]:
        return {z.id: z for z in self.zones}

    def _agent_map(self) -> dict[str, AgentState]:
        return {a.id: a for a in self.agents}

    def _day_phase(self) -> str:
        phases = ["Dawn", "Morning", "Noon", "Golden Hour", "Lantern Dusk", "Starlit Night"]
        return phases[(self.tick // 4) % len(phases)]

    async def _emit_ws(self, kind: str, payload: dict[str, Any]) -> None:
        if self._broadcast:
            try:
                await self._broadcast({"type": kind, "data": payload})
            except Exception:
                pass

    def _append_event_log(self, ev: WorldEvent) -> None:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y-%m-%d", time.gmtime(ev.timestamp))
        log_path = LOGS_DIR / f"events-{day}.jsonl"
        with log_path.open("a", encoding="utf-8") as f:
            f.write(ev.model_dump_json() + "\n")

    def _save_agent_file(self, agent: AgentState) -> None:
        AGENTS_DIR.mkdir(parents=True, exist_ok=True)
        (AGENTS_DIR / f"{agent.id}.json").write_text(agent.model_dump_json(indent=2), encoding="utf-8")

    def _save_artifact_file(self, art: Artifact) -> None:
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^a-zA-Z0-9_\-]+", "-", art.title.lower()).strip("-")[:40] or "artifact"
        stem = f"{art.id}-{safe}"
        if art.kind == "music":
            wav_bytes, used_abc, dur_sec = synthesize_wav_bytes(art.content, title=art.title)
            art.content = used_abc
            art.duration_sec = dur_sec
            wav_name = f"{stem}.wav"
            (ARTIFACTS_DIR / wav_name).write_bytes(wav_bytes)
            (ARTIFACTS_DIR / f"{stem}.abc").write_text(used_abc, encoding="utf-8")
            art.media_filename = wav_name
            art.media_mime = "audio/wav"
            art.media_url = f"/api/artifacts/{art.id}/media"
        elif art.kind == "painting":
            svg_text = resolve_painting_svg(art.content, title=art.title, author=art.author_name)
            art.content = svg_text
            svg_name = f"{stem}.svg"
            (ARTIFACTS_DIR / svg_name).write_text(svg_text, encoding="utf-8")
            art.media_filename = svg_name
            art.media_mime = "image/svg+xml"
            art.media_url = f"/api/artifacts/{art.id}/media"
        else:
            ext = {"poem": ".md", "code": ".py", "letter": ".md", "blueprint": ".md"}.get(art.kind, ".txt")
            header = f"# {art.title}\nBy {art.author_name} · {art.kind} · Tick {art.tick}\n\n"
            (ARTIFACTS_DIR / f"{stem}{ext}").write_text(header + art.content, encoding="utf-8")
        (ARTIFACTS_DIR / f"{stem}.json").write_text(art.model_dump_json(indent=2), encoding="utf-8")

    def get_artifact_media_path(self, artifact_id: str) -> tuple[Any, str] | None:
        art = next((a for a in self.artifacts if a.id == artifact_id), None)
        if not art or not art.media_filename:
            return None
        path = (ARTIFACTS_DIR / art.media_filename).resolve()
        if ARTIFACTS_DIR.resolve() not in path.parents or not path.is_file():
            return None
        return path, art.media_mime or "application/octet-stream"

    def save(self) -> None:
        WORLD_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "world_name": self.world_name,
            "tick": self.tick,
            "tick_seconds": self.tick_seconds,
            "demo_mode": self.demo_mode,
            "enable_drift_monitor": self.enable_drift_monitor,
            "tools_enabled": self.tools_enabled,
            "internet_enabled": self.internet_enabled,
            "tool_mode": self.tool_mode,
            "world_rules": self.world_rules,
            "world_objects": self.world_objects[-120:],
            "world_needs": self.world_needs[-60:],
            "max_react_steps": self.max_react_steps,
            "reflection_interval_turns": self.reflection_interval_turns,
            "auto_explore_every_ticks": self.auto_explore_every_ticks,
            "turn_cursor": self._turn_cursor,
            "explore_cursor": self._explore_cursor,
            "zones": [z.model_dump() for z in self.zones],
            "agents": [a.model_dump() for a in self.agents],
            "artifacts": [art.model_dump() for art in self.artifacts[-200:]],
            "approvals": [ap.model_dump() for ap in self.approvals[-100:]],
            "bonds": self.bonds[-100:],
            "echo_state": self.echo_state,
            "human_pos": self.human_pos,
            "recent_events": [ev.model_dump() for ev in self.events[-120:]],
            "saved_at": time.time(),
        }
        WORLD_STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
        for a in self.agents:
            self._save_agent_file(a)

    def load(self) -> None:
        if WORLD_STATE_PATH.exists():
            try:
                raw = json.loads(WORLD_STATE_PATH.read_text(encoding="utf-8"))
                self.world_name = raw.get("world_name", DEFAULT_WORLD_NAME)
                self.tick = int(raw.get("tick", 0))
                self.tick_seconds = int(raw.get("tick_seconds", SETTINGS["world_tick_seconds"]))
                self.demo_mode = bool(raw.get("demo_mode", SETTINGS["world_demo_mode"]))
                self.enable_drift_monitor = bool(raw.get("enable_drift_monitor", SETTINGS["enable_drift_monitor"]))
                self.tools_enabled = bool(raw.get("tools_enabled", SETTINGS["tools_enabled"]))
                self.internet_enabled = bool(raw.get("internet_enabled", SETTINGS["internet_enabled"]))
                tm = str(raw.get("tool_mode", SETTINGS["tool_mode"]))
                self.tool_mode = tm if tm in ("sandboxed", "guarded") else "sandboxed"
                self.world_rules = list(raw.get("world_rules") or DEFAULT_RULES)
                self.max_react_steps = max(1, min(6, int(raw.get("max_react_steps", 5))))
                self.reflection_interval_turns = max(2, min(20, int(raw.get("reflection_interval_turns", 4))))
                self.auto_explore_every_ticks = max(0, min(50, int(raw.get("auto_explore_every_ticks", 4))))
                self._turn_cursor = int(raw.get("turn_cursor", 0))
                self._explore_cursor = int(raw.get("explore_cursor", 0))
                # Preserve saved custom/edited zones instead of overwriting them!
                saved_zones = raw.get("zones") or []
                if saved_zones:
                    try:
                        self.zones = [Zone(**z) for z in saved_zones]
                    except Exception:
                        self.zones = list(DEFAULT_ZONES)
                else:
                    self.zones = list(DEFAULT_ZONES)
                self.world_objects = list(raw.get("world_objects") or _default_world_objects())
                self.world_needs = list(raw.get("world_needs") or _default_world_needs())
                self.agents = [AgentState(**a) for a in raw.get("agents", [])] or _default_agents()
                for idx, ag in enumerate(self.agents):
                    self._migrate_agent_defaults(ag, idx)
                self.artifacts = [Artifact(**art) for art in raw.get("artifacts", [])]
                self.approvals = [PendingApproval(**ap) for ap in raw.get("approvals", [])]
                self.bonds = list(raw.get("bonds") or [])
                if isinstance(raw.get("echo_state"), dict):
                    self.echo_state = raw["echo_state"]
                if isinstance(raw.get("human_pos"), dict):
                    self.human_pos = raw["human_pos"]
                self.events = [WorldEvent(**ev) for ev in raw.get("recent_events", [])]
                return
            except Exception:
                pass
        self.reset(preserve_rules=False)

    def reset(self, preserve_rules: bool = True) -> None:
        self.tick = 0
        self._turn_cursor = 0
        self._explore_cursor = 0
        self._last_error = ""
        self.world_name = DEFAULT_WORLD_NAME
        self.zones = list(DEFAULT_ZONES)
        self.world_objects = _default_world_objects()
        self.world_needs = _default_world_needs()
        self.agents = _default_agents()
        self.artifacts = []
        self.approvals = []
        self.bonds = []
        self.echo_state = {
            "name": "Echo",
            "last_verse": "No corpus trained yet.",
            "vocab_size": 0,
            "corpus_words": 0,
            "trained_at": 0.0,
        }
        self.human_pos = {"x": 500.0, "y": 318.0, "zone_id": self.zones[0].id}
        if not preserve_rules:
            self.world_rules = list(DEFAULT_RULES)
        self.events = []
        ev = self._create_event_sync(
            type="system",
            agent_name="World",
            zone_id=self.zones[0].id,
            message=f"{self.world_name} initialized with {len(self.agents)} agents distributed across {len(self.zones)} zones.",
        )
        self.events.append(ev)
        self.save()

    def _create_event_sync(
        self,
        type: str,
        message: str,
        agent_id: str | None = None,
        agent_name: str = "System",
        target_agent_id: str | None = None,
        zone_id: str | None = None,
        thought: str = "",
        provider_used: str = "",
        model_used: str = "",
        is_local: bool = False,
        starred: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> WorldEvent:
        ev = WorldEvent(
            id=f"ev-{uuid.uuid4().hex[:8]}",
            tick=self.tick,
            timestamp=time.time(),
            type=type,  # type: ignore[arg-type]
            agent_id=agent_id,
            agent_name=agent_name,
            target_agent_id=target_agent_id,
            zone_id=zone_id,
            message=message,
            thought=thought,
            provider_used=provider_used,
            model_used=model_used,
            is_local=is_local,
            starred=starred,
            metadata=metadata or {},
        )
        self._append_event_log(ev)
        return ev

    def record_router_event(self, message: str, metadata: dict[str, Any] | None = None) -> None:
        ev = self._create_event_sync(
            type="router",
            agent_name="AutoRouter",
            message=message,
            metadata=metadata,
        )
        self.events.append(ev)
        if len(self.events) > 250:
            self.events = self.events[-250:]
        if self._broadcast:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._emit_ws("event", ev.model_dump()))
                loop.create_task(self._emit_ws("router", self.router.get_active_summary()))
            except RuntimeError:
                pass

    def get_snapshot(self) -> dict[str, Any]:
        return {
            "world_name": self.world_name,
            "width": WORLD_WIDTH,
            "height": WORLD_HEIGHT,
            "running": self.running,
            "tick": self.tick,
            "day_phase": self._day_phase(),
            "tick_seconds": self.tick_seconds,
            "demo_mode": self.demo_mode,
            "enable_drift_monitor": self.enable_drift_monitor,
            "tools_enabled": self.tools_enabled,
            "internet_enabled": self.internet_enabled,
            "tool_mode": self.tool_mode,
            "tools_available": [t["name"] for t in self.tool_inventory.get("tools", []) if t.get("available")],
            "security": {
                "shield": self.shield.get_status(),
                "aegis_ai": self.guard_ai.get_status(),
            },
            "sandbox_summary": {
                "execution_mode": self.sandbox.execution_mode,
                "venv_ready": self.sandbox.is_venv_ready(),
                "shared_files_count": len(self.sandbox.list_shared_files().get("entries", [])),
            },
            "mcp_summary": {
                "enabled": self.mcp.enabled,
                "profile": self.mcp.profile,
                "status": self.mcp.status,
                "tools_count": len(self.mcp.tools),
            },
            "bandlab_summary": {
                "status": self.bandlab.status,
                "has_credentials": self.bandlab.has_credentials(),
                "allow_writes": self.bandlab._allow_writes,
            },
            "knowledge_counts": self.knowledge.counts(),
            "github_summary": self.github.get_status(),
            "world_rules": self.world_rules,
            "world_objects": self.world_objects,
            "world_needs": self.world_needs,
            "max_react_steps": self.max_react_steps,
            "reflection_interval_turns": self.reflection_interval_turns,
            "auto_explore_every_ticks": self.auto_explore_every_ticks,
            "last_error": self._last_error,
            "zones": [z.model_dump() for z in self.zones],
            "agents": [a.model_dump() for a in self.agents],
            "events": [e.model_dump() for e in self.events[-100:]],
            "artifacts": [a.model_dump() for a in sorted(self.artifacts, key=lambda x: x.created_at, reverse=True)],
            "bonds": self.bonds,
            "echo_state": self.echo_state,
            "human_pos": self.human_pos,
            "pending_approvals_count": sum(1 for ap in self.approvals if ap.status == "pending"),
            "router_summary": self.router.get_active_summary(),
            "providers": [p.model_dump() for p in self.router.list_public()],
        }

    def _detect_zone_at(self, x: float, y: float) -> str:
        for z in self.zones:
            if z.x <= x <= z.x + z.width and z.y <= y <= z.y + z.height:
                return z.id
        return self.human_pos.get("zone_id") or "heart_of_lake"

    async def move_human(self, req: HumanMoveRequest) -> dict[str, Any]:
        cx = max(24.0, min(WORLD_WIDTH - 24.0, float(req.x)))
        cy = max(24.0, min(WORLD_HEIGHT - 24.0, float(req.y)))
        zid = req.zone_id if req.zone_id in self._zone_map() else self._detect_zone_at(cx, cy)
        self.human_pos = {"x": round(cx, 1), "y": round(cy, 1), "zone_id": zid}
        await self._emit_ws("human_pos", self.human_pos)
        return self.human_pos

    def _run_echo_training(self, trigger_agent: str = "World") -> WorldEvent:
        corpus: list[str] = []
        for art in self.artifacts:
            if art.kind in ("poem", "letter", "note"):
                corpus.append(art.content)
        for ev in self.events[-80:]:
            if ev.type in ("speech", "emergent", "ceremony", "whisper") and len(ev.message) > 12:
                corpus.append(ev.message)
        verse, vocab, words = train_and_generate_echo_line(corpus, seed_text=f"{self.tick}:{trigger_agent}")
        self.echo_state = {
            "name": "Echo",
            "last_verse": verse,
            "vocab_size": vocab,
            "corpus_words": words,
            "trained_at": time.time(),
        }
        return self._create_event_sync(
            type="echo",
            agent_id="echo",
            agent_name="Echo (Sprite)",
            zone_id="archive_library",
            message=f"\"{verse}\" (learned from {words} collective words, {vocab} vocab)",
            starred=True,
            metadata={"vocab_size": vocab, "corpus_words": words},
        )

    async def inspire_world(self, kind: str) -> dict[str, Any]:
        zmap = self._zone_map()
        if kind == "echo":
            ev = self._run_echo_training("Observer")
            self.events.append(ev)
            self.save()
            await self._emit_ws("event", ev.model_dump())
            await self._emit_ws("snapshot", self.get_snapshot())
            return {"ok": True, "kind": "echo", "event": ev.model_dump()}

        if kind == "gathering":
            hub = zmap.get("commons") or zmap.get("heart_of_lake") or self.zones[0]
            for idx, a in enumerate(self.agents):
                angle = (idx / max(1, len(self.agents))) * 6.28318
                a.zone_id = hub.id
                a.target_x = hub.x + hub.width / 2 + 78 * __import__("math").cos(angle)
                a.target_y = hub.y + hub.height / 2 + 52 * __import__("math").sin(angle)
                a.x = a.target_x
                a.y = a.target_y
                self._remember(a, f"Gathered with everyone at {hub.name}.", kind="gathering")
            ev = self._create_event_sync(
                type="ceremony",
                agent_name=self.world_name,
                zone_id=hub.id,
                message=f"All agents gathered at {hub.name} for an open review and collaboration session.",
                starred=True,
                metadata={"celebration": True},
            )
            self.events.append(ev)
            self.save()
            await self._emit_ws("event", ev.model_dump())
            await self._emit_ws("snapshot", self.get_snapshot())
            return {"ok": True, "kind": "gathering"}

        if kind == "music":
            vesper = next((a for a in self.agents if a.id == "vesper"), self.agents[0])
            mp = zmap.get("sandbox_lab") or zmap.get("music_pavilion") or self.zones[0]
            vesper.zone_id = mp.id
            vesper.x = mp.x + mp.width * 0.5
            vesper.y = mp.y + mp.height * 0.58
            self._remember(vesper, "Observer asked me to compose and save an audible WAV track.", kind="request")
            self._turn_cursor = self.agents.index(vesper)
            self._forced_creative_hint = "music"
            return await self.step_once()

        if kind == "painting":
            painter = next((a for a in self.agents if a.id == "lyra"), self.agents[0])
            st = zmap.get("studio") or zmap.get("art_studio") or self.zones[0]
            painter.zone_id = st.id
            painter.x = st.x + st.width * 0.5
            painter.y = st.y + st.height * 0.62
            self._remember(painter, "Observer asked me to create a new SVG visual artwork.", kind="request")
            self._turn_cursor = self.agents.index(painter)
            self._forced_creative_hint = "painting"
            return await self.step_once()

        return {"ok": False, "error": f"Unknown inspire kind: {kind}"}

    def update_settings(self, req: WorldSettingsUpdate) -> dict[str, Any]:
        if req.world_name is not None and req.world_name.strip():
            self.world_name = req.world_name.strip()[:80]
        if req.tick_seconds is not None:
            self.tick_seconds = max(3, min(120, req.tick_seconds))
        if req.demo_mode is not None:
            self.demo_mode = req.demo_mode
        if req.enable_drift_monitor is not None:
            self.enable_drift_monitor = req.enable_drift_monitor
        if req.tools_enabled is not None:
            self.tools_enabled = req.tools_enabled
        if req.internet_enabled is not None:
            self.internet_enabled = req.internet_enabled
        if req.tool_mode is not None:
            self.tool_mode = req.tool_mode
        if req.world_rules is not None:
            self.world_rules = [r.strip() for r in req.world_rules if r.strip()]
        if req.max_react_steps is not None:
            self.max_react_steps = max(1, min(6, int(req.max_react_steps)))
        if req.reflection_interval_turns is not None:
            self.reflection_interval_turns = max(2, min(20, int(req.reflection_interval_turns)))
        if req.auto_explore_every_ticks is not None:
            self.auto_explore_every_ticks = max(0, min(50, int(req.auto_explore_every_ticks)))
        if req.zones is not None:
            validated_zones: list[Zone] = []
            for z in req.zones:
                try:
                    validated_zones.append(Zone(**z))
                except Exception:
                    continue
            if validated_zones:
                self.zones = validated_zones
        if req.world_objects is not None:
            self.world_objects = [WorldObject(**o).model_dump() for o in req.world_objects[:120]]
        if req.world_needs is not None:
            self.world_needs = [WorldNeed(**n).model_dump() for n in req.world_needs[:60]]
        self.save()
        return self.get_snapshot()

    async def scatter_agents(self) -> dict[str, Any]:
        """Distribute agents across distinct zones so they stop piling into one room."""
        if not self.zones or not self.agents:
            return {"ok": False, "moved": 0}
        moved = 0
        for idx, a in enumerate(self.agents):
            z = self.zones[(idx + 1) % len(self.zones)]
            if a.zone_id != z.id:
                moved += 1
            a.zone_id = z.id
            a.x = a.target_x = z.x + z.width * random.uniform(0.28, 0.72)
            a.y = a.target_y = z.y + z.height * random.uniform(0.35, 0.75)
            self._remember(a, f"Moved to {z.name} to work independently with more focus.", kind="move")
        ev = self._create_event_sync(
            type="system",
            agent_name="World",
            zone_id=self.zones[0].id,
            message=f"Scattered {moved} agent(s) across {len(self.zones)} zones to decouple discussions.",
        )
        self.events.append(ev)
        self.save()
        await self._emit_ws("event", ev.model_dump())
        await self._emit_ws("snapshot", self.get_snapshot())
        return {"ok": True, "moved": moved}

    async def add_agent(self, req: CreateAgentRequest) -> AgentState:
        zmap = self._zone_map()
        zone = zmap.get(req.zone_id) or self.zones[0]
        aid_base = re.sub(r"[^a-z0-9]+", "_", req.name.lower()).strip("_") or "agent"
        aid = aid_base
        existing_ids = {a.id for a in self.agents}
        if aid in existing_ids:
            aid = f"{aid_base}_{uuid.uuid4().hex[:4]}"
        px = zone.x + zone.width * random.uniform(0.3, 0.7)
        py = zone.y + zone.height * random.uniform(0.35, 0.75)
        agent = AgentState(
            id=aid,
            name=req.name.strip(),
            role=req.role.strip(),
            persona=req.persona.strip(),
            goals=[g.strip() for g in req.goals if g.strip()],
            current_project=req.current_project.strip()[:120],
            todo_list=[t.strip()[:160] for t in req.todo_list if t.strip()][:12],
            private_notes=req.private_notes.strip()[:1200],
            knowledge_domain=req.knowledge_domain.strip()[:80],
            preferred_model_tier=req.preferred_model_tier,
            preferred_model=req.preferred_model.strip()[:100],
            temperature=req.temperature,
            color=req.color,
            avatar_emoji=req.avatar_emoji or "✦",
            zone_id=zone.id,
            x=px,
            y=py,
            target_x=px,
            target_y=py,
            memory_summary=f"Newly arrived in {zone.name}.",
        )
        self._migrate_agent_defaults(agent, len(self.agents))
        self._remember(agent, f"Stepped into {zone.name} for the first time.", kind="system")
        self.agents.append(agent)
        ev = self._create_event_sync(
            type="system",
            agent_id=agent.id,
            agent_name=agent.name,
            zone_id=zone.id,
            message=f"{agent.name} ({agent.role}) arrived at {zone.name}.",
        )
        self.events.append(ev)
        self.save()
        await self._emit_ws("snapshot", self.get_snapshot())
        return agent

    async def update_agent(self, agent_id: str, req: UpdateAgentRequest) -> AgentState | None:
        agent = self._agent_map().get(agent_id)
        if not agent:
            return None
        if req.role is not None:
            agent.role = req.role.strip()[:80]
        if req.persona is not None:
            agent.persona = req.persona.strip()[:1000]
        if req.goals is not None:
            agent.goals = [g.strip()[:200] for g in req.goals if g.strip()][:12]
        if req.current_project is not None:
            agent.current_project = req.current_project.strip()[:120]
        if req.todo_list is not None:
            agent.todo_list = [t.strip()[:180] for t in req.todo_list if t.strip()][:15]
        if req.private_notes is not None:
            agent.private_notes = req.private_notes.strip()[:2000]
        if req.knowledge_domain is not None:
            agent.knowledge_domain = req.knowledge_domain.strip()[:80]
        if req.preferred_model_tier is not None:
            agent.preferred_model_tier = req.preferred_model_tier
        if req.preferred_model is not None:
            agent.preferred_model = req.preferred_model.strip()[:120]
        if req.temperature is not None:
            agent.temperature = max(0.0, min(1.5, float(req.temperature)))
        if req.zone_id is not None and req.zone_id in self._zone_map():
            z = self._zone_map()[req.zone_id]
            agent.zone_id = z.id
            agent.x = agent.target_x = z.x + z.width * random.uniform(0.28, 0.72)
            agent.y = agent.target_y = z.y + z.height * random.uniform(0.35, 0.75)
        self.save()
        await self._emit_ws("snapshot", self.get_snapshot())
        return agent

    async def delete_agent(self, agent_id: str) -> bool:
        before = len(self.agents)
        self.agents = [a for a in self.agents if a.id != agent_id]
        if len(self.agents) < before:
            p = AGENTS_DIR / f"{agent_id}.json"
            if p.exists():
                p.unlink()
            self.save()
            await self._emit_ws("snapshot", self.get_snapshot())
            return True
        return False

    async def handle_human_message(self, req: HumanMessageRequest) -> WorldEvent:
        zmap = self._zone_map()
        zone = zmap.get(req.zone_id) or self.zones[0]
        target_name = None
        if req.target_agent_id:
            t_agent = self._agent_map().get(req.target_agent_id)
            if t_agent:
                target_name = t_agent.name
                self._remember(t_agent, f"{req.sender_name} whispered/DM'd me: \"{req.message}\"", kind="dm")
                t_agent.inbox.append({
                    "from_id": "human",
                    "from_name": req.sender_name.strip() or "Observer",
                    "subject": "Direct message",
                    "message": req.message.strip()[:500],
                    "tick": self.tick,
                    "timestamp": time.time(),
                })
                t_agent.inbox = t_agent.inbox[-12:]
        else:
            # Spatial decoupling: ONLY agents in the same zone hear public speech!
            for a in self.agents:
                if a.zone_id == zone.id:
                    self._remember(a, f"Human {req.sender_name} in {zone.name} said: \"{req.message}\"", kind="human")

        ev = self._create_event_sync(
            type="human",
            agent_id="human",
            agent_name=req.sender_name.strip() or "Observer",
            target_agent_id=req.target_agent_id,
            zone_id=zone.id,
            message=req.message.strip(),
            metadata={"target_name": target_name} if target_name else {},
        )
        self.events.append(ev)
        self.save()
        await self._emit_ws("event", ev.model_dump())
        await self._emit_ws("snapshot", self.get_snapshot())
        return ev

    async def resolve_approval(self, approval_id: str, action: str) -> PendingApproval | None:
        target = next((ap for ap in self.approvals if ap.id == approval_id), None)
        if not target or target.status != "pending":
            return None
        target.status = "approved" if action == "approve" else "rejected"
        target.resolved_at = time.time()
        if target.status == "approved" and target.action_type == "propose_rule":
            rule_text = str(target.proposed_payload.get("rule") or target.summary).strip()
            if rule_text and rule_text not in self.world_rules:
                self.world_rules.append(rule_text)
        elif target.status == "approved" and target.action_type == "run_command":
            cmd = str(target.proposed_payload.get("command") or "")
            cwd = str(target.proposed_payload.get("cwd") or ".")
            cmd_res = await run_workspace_command(cmd, cwd, approved=True)
            append_tool_log({"agent": target.agent_name, "tool": "run_command", "command": cmd, "cwd": cwd, "result": cmd_res})
            agent = self._agent_map().get(target.agent_id)
            if agent:
                out_preview = (cmd_res.get("stdout") or cmd_res.get("stderr") or "")[:300]
                agent.recent_memories.append(f"Approved command `{cmd}` exited {cmd_res.get('exit_code')}: {out_preview}")
                agent.recent_memories = agent.recent_memories[-12:]
            ev_cmd = self._create_event_sync(
                type="tool",
                agent_id=target.agent_id,
                agent_name=target.agent_name,
                zone_id=target.zone_id,
                message=f"Ran approved command `{cmd}` (exit {cmd_res.get('exit_code')}): {(cmd_res.get('stdout') or cmd_res.get('stderr') or '')[:260]}",
                metadata={"tool": "run_command", "ok": cmd_res.get("ok"), "exit_code": cmd_res.get("exit_code")},
            )
            self.events.append(ev_cmd)
            await self._emit_ws("event", ev_cmd.model_dump())
        elif target.status == "approved" and target.action_type == "mcp_tool":
            tname = str(target.proposed_payload.get("tool_name") or "")
            targs = dict(target.proposed_payload.get("arguments") or {})
            # human_approved=True skips Tier B/C queue ONLY — secret-leak, SSRF, scheme & shared_input checks STILL enforce!
            mcp_res = await self.mcp.call_tool(tname, targs, agent_name=target.agent_name, human_approved=True, demo_mode=self.demo_mode)
            append_tool_log({"agent": target.agent_name, "tool": f"mcp:{tname}", "summary": tname, "result": mcp_res})
            agent = self._agent_map().get(target.agent_id)
            if agent and mcp_res.get("ok"):
                agent.recent_memories.append(f"Approved MCP {tname}: {mcp_res.get('content', '')[:220]}")
                agent.recent_memories = agent.recent_memories[-12:]
            ev_mcp = self._create_event_sync(
                type="guardrail" if mcp_res.get("blocked") else "mcp",
                agent_id=target.agent_id,
                agent_name="AEGIS Shield" if mcp_res.get("blocked") else target.agent_name,
                zone_id=target.zone_id,
                message=(
                    f"Blocked even after approval ({tname}): {mcp_res.get('error', '')}"
                    if mcp_res.get("blocked")
                    else f"Executed approved MCP `{tname}`: {(mcp_res.get('content') or mcp_res.get('error') or '')[:240]}"
                ),
                metadata={"tool": f"mcp:{tname}", "ok": mcp_res.get("ok"), "blocked": mcp_res.get("blocked", False)},
            )
            self.events.append(ev_mcp)
            await self._emit_ws("event", ev_mcp.model_dump())
        elif target.status == "approved" and target.action_type == "bandlab_tool":
            tname = str(target.proposed_payload.get("tool_name") or "")
            targs = dict(target.proposed_payload.get("arguments") or {})
            bl_res = await self.bandlab.call_tool(tname, targs, agent_name=target.agent_name, human_approved=True)
            append_tool_log({"agent": target.agent_name, "tool": f"bandlab:{tname}", "summary": tname, "result": bl_res})
            agent = self._agent_map().get(target.agent_id)
            if agent and bl_res.get("ok"):
                agent.recent_memories.append(f"Approved BandLab {tname}: {bl_res.get('content', '')[:220]}")
                agent.recent_memories = agent.recent_memories[-12:]
            ev_bl = self._create_event_sync(
                type="guardrail" if bl_res.get("blocked") else "music",
                agent_id=target.agent_id,
                agent_name="AEGIS Shield" if bl_res.get("blocked") else target.agent_name,
                zone_id=target.zone_id,
                message=f"BandLab approved `{tname}`: {(bl_res.get('content') or bl_res.get('error') or '')[:240]}",
                metadata={"tool": f"bandlab:{tname}", "ok": bl_res.get("ok")},
            )
            self.events.append(ev_bl)
            await self._emit_ws("event", ev_bl.model_dump())
        elif target.status == "approved" and target.action_type == "github_tool":
            tname = str(target.proposed_payload.get("tool_name") or "")
            targs = dict(target.proposed_payload.get("arguments") or {})
            gh_res = await self.github.call_tool(tname, targs, human_approved=True)
            append_tool_log({"agent": target.agent_name, "tool": f"github:{tname}", "summary": tname, "result": gh_res})
            agent = self._agent_map().get(target.agent_id)
            if agent and gh_res.get("ok"):
                agent.recent_memories.append(f"GitHub {tname} succeeded: {gh_res.get('url') or gh_res.get('repo') or ''}")
                agent.recent_memories = agent.recent_memories[-12:]
            ev_gh = self._create_event_sync(
                type="guardrail" if gh_res.get("blocked") else "github",
                agent_id=target.agent_id,
                agent_name="AEGIS Shield" if gh_res.get("blocked") else target.agent_name,
                zone_id=target.zone_id,
                message=f"GitHub approved `{tname}`: {gh_res.get('url') or gh_res.get('error') or 'done'}",
                metadata={"tool": f"github:{tname}", "ok": gh_res.get("ok")},
            )
            self.events.append(ev_gh)
            await self._emit_ws("event", ev_gh.model_dump())
        ev = self._create_event_sync(
            type="rule" if target.status == "approved" else "guardrail",
            agent_name="Human Supervisor",
            zone_id=target.zone_id,
            message=(
                f"{'Approved' if target.status == 'approved' else 'Rejected'} {target.agent_name}'s proposal: {target.summary}"
            ),
            starred=target.status == "approved",
        )
        self.events.append(ev)
        self.save()
        await self._emit_ws("event", ev.model_dump())
        await self._emit_ws("approvals", {"approvals": [a.model_dump() for a in self.approvals]})
        await self._emit_ws("snapshot", self.get_snapshot())
        return target

    def _choose_turn_tier(
        self,
        agent: AgentState,
        step_idx: int = 0,
        last_step_failed: bool = False,
        forced_hint: str = "",
    ) -> tuple[str, str]:
        """Choose (tier, preferred_model) per turn/step so cheap lite models handle routine ticks & strong models handle creation/debugging."""
        if agent.preferred_model:
            return (agent.preferred_model_tier if agent.preferred_model_tier != "auto" else "strong"), agent.preferred_model
        if agent.preferred_model_tier == "fast":
            return "fast", ""
        if agent.preferred_model_tier == "strong":
            # Use fast model on mid-loop routine checks unless debugging a failure
            if step_idx > 0 and not last_step_failed:
                return "fast", ""
            return "strong", ""
        # auto tier: upgrade creative/engineering/project/debugging turns to strong model
        if forced_hint in ("music", "painting") or last_step_failed:
            return "strong", ""
        if step_idx == 0 and (agent.current_project or any(n.get("status") != "done" for n in self.world_needs)):
            return "strong", ""
        return "fast", ""

    def _apply_plan_update(self, agent: AgentState, plan_obj: Any) -> bool:
        if not isinstance(plan_obj, dict):
            return False
        changed = False
        if "current_project" in plan_obj and isinstance(plan_obj["current_project"], str):
            agent.current_project = plan_obj["current_project"].strip()[:120]
            changed = True
        if "todo_list" in plan_obj and isinstance(plan_obj["todo_list"], list):
            agent.todo_list = [str(x).strip()[:180] for x in plan_obj["todo_list"] if str(x).strip()][:12]
            changed = True
        if "private_notes" in plan_obj and isinstance(plan_obj["private_notes"], str):
            agent.private_notes = plan_obj["private_notes"].strip()[:2000]
            changed = True
        if "goals" in plan_obj and isinstance(plan_obj["goals"], list):
            cleaned = [str(x).strip()[:200] for x in plan_obj["goals"] if str(x).strip()][:8]
            if cleaned:
                agent.goals = cleaned
                changed = True
        return changed

    def _edit_world_json(self, agent: AgentState, spec: dict[str, Any]) -> dict[str, Any]:
        """Allow agents to safely create/update editable zones or JSON world objects (sanitized by Shield)."""
        if self.shield.lockdown:
            return {"ok": False, "error": "Emergency Lockdown is active."}
        target_kind = str(spec.get("target") or "object").strip().lower()
        raw_text = json.dumps(spec, ensure_ascii=False)
        if self.shield.contains_host_secret(raw_text):
            return {"ok": False, "error": "Blocked: world edit contained secret-like material."}
        inj = self.shield.scan_untrusted_text(raw_text, source_label=f"edit_world:{agent.name}")
        if inj["injection_detected"]:
            return {"ok": False, "error": "Blocked: suspicious instruction pattern in world edit."}

        if target_kind == "zone":
            zid = re.sub(r"[^a-z0-9_]+", "_", str(spec.get("id") or "").lower()).strip("_")[:40]
            if not zid:
                return {"ok": False, "error": "zone id is required."}
            name = str(spec.get("name") or zid.replace("_", " ").title()).strip()[:50]
            desc = str(spec.get("description") or "").strip()[:240]
            existing = next((z for z in self.zones if z.id == zid), None)
            if existing:
                if spec.get("name"):
                    existing.name = name
                if spec.get("description"):
                    existing.description = desc
                if spec.get("icon"):
                    existing.icon = str(spec["icon"])[:4]
                if spec.get("accent") and re.match(r"^#[0-9a-fA-F]{3,6}$", str(spec["accent"])):
                    existing.accent = str(spec["accent"])
                return {"ok": True, "target": "zone", "mode": "updated", "id": zid, "summary": f"Updated zone '{existing.name}'"}
            if len(self.zones) >= 12:
                return {"ok": False, "error": "Zone limit (12) reached — update an existing zone instead."}
            # Place new zone in a neat non-overlapping slot
            idx = len(self.zones)
            nx = 40 + (idx % 3) * 320
            ny = 40 + ((idx // 3) % 3) * 200
            new_z = Zone(
                id=zid,
                name=name,
                description=desc or f"Custom workspace created by {agent.name}.",
                x=nx,
                y=ny,
                width=230,
                height=150,
                color="#1c2330",
                accent=str(spec["accent"]) if spec.get("accent") and re.match(r"^#[0-9a-fA-F]{3,6}$", str(spec["accent"])) else "#4fd1c5",
                icon=str(spec.get("icon") or "◆")[:4],
            )
            self.zones.append(new_z)
            return {"ok": True, "target": "zone", "mode": "created", "id": zid, "summary": f"Created zone '{new_z.name}'"}

        # Default: world object JSON
        oid = re.sub(r"[^a-z0-9_\-]+", "_", str(spec.get("id") or f"obj_{uuid.uuid4().hex[:6]}").lower()).strip("_")[:48]
        z_id = str(spec.get("zone_id") or agent.zone_id).strip()
        if z_id not in self._zone_map():
            z_id = agent.zone_id
        obj_name = str(spec.get("name") or oid).strip()[:60]
        obj_kind = str(spec.get("kind") or "prop").strip()[:32]
        obj_desc = str(spec.get("description") or "").strip()[:260]
        props = spec.get("props") if isinstance(spec.get("props"), dict) else {}
        if len(json.dumps(props)) > 1500:
            return {"ok": False, "error": "Object props exceed 1.5 KB limit."}
        record = WorldObject(
            id=oid,
            name=obj_name,
            zone_id=z_id,
            kind=obj_kind,
            description=obj_desc,
            props=props,
            created_by=agent.name,
            updated_at=time.time(),
        ).model_dump()
        existing_idx = next((i for i, o in enumerate(self.world_objects) if o.get("id") == oid), None)
        if existing_idx is not None:
            self.world_objects[existing_idx] = record
            mode = "updated"
        else:
            if len(self.world_objects) >= 80:
                self.world_objects.pop(0)
            self.world_objects.append(record)
            mode = "created"
        return {"ok": True, "target": "object", "mode": mode, "id": oid, "summary": f"{mode.title()} object '{obj_name}' in {z_id}"}

    async def _auto_explore_curiosity(self, agent: AgentState) -> dict[str, Any] | None:
        if (
            self.demo_mode
            or not self.internet_enabled
            or self.shield.lockdown
            or self.auto_explore_every_ticks <= 0
            or (self.tick % self.auto_explore_every_ticks != 0)
        ):
            return None
        sources = ("wikipedia_random", "arxiv", "hackernews", "openalex", "nasa")
        src = sources[self._explore_cursor % len(sources)]
        self._explore_cursor += 1
        query = "" if src == "wikipedia_random" else (agent.knowledge_domain or "").replace("-", " ")
        try:
            res = await self.knowledge.explore(src, query=query, agent_name=f"curiosity:{agent.name}")
            if res.get("ok") and res.get("items"):
                item = res["items"][0]
                self._remember(
                    agent,
                    f"Fresh curiosity hook [{src}]: {item['title']} — {item['summary'][:160]}",
                    kind="discovery",
                    tags=[src, agent.knowledge_domain],
                )
                return {"source": src, **item}
        except Exception:
            pass
        return None

    async def _run_reflection(self, agent: AgentState) -> WorldEvent | None:
        if self.demo_mode or agent.turns_taken == 0:
            return None
        if (agent.turns_taken % self.reflection_interval_turns) != 0:
            return None
        if agent.last_reflection_tick == self.tick:
            return None
        agent.last_reflection_tick = self.tick

        recent_discs = self.knowledge.search_discoveries(
            f"{agent.knowledge_domain} {agent.current_project}", k=2
        )
        disc_txt = "; ".join(f"[{d.get('source')}] {d.get('title')}" for d in recent_discs) or "none"
        inbox_txt = "; ".join(f"{m.get('from_name')}: {str(m.get('message',''))[:90]}" for m in agent.inbox[-3:]) or "none"
        needs_txt = "; ".join(f"{n.get('title')} (status={n.get('status')}, deadline=T{n.get('deadline_tick')})" for n in self.world_needs[:3]) or "none"
        mems = "\n".join(f"- {m.get('text','')[:140]}" for m in agent.memory_log[-8:]) or "- (none)"

        sys_msg = (
            f"You are {agent.name} ({agent.role}) doing a brief private goal-revision & reflection.\n"
            "Retire completed, stale, or repetitive goals (especially vague poetry goals unless genuinely active), "
            "and propose concrete next goals grounded in discoveries, workspace progress, world needs, or peer disagreements.\n"
            "Respond ONLY with JSON: "
            '{"goals": ["..."], "current_project": "...", "todo_list": ["..."], "private_notes": "...", "memory_summary": "..."}'
        )
        usr_msg = (
            f"Tick: {self.tick} | Domain: {agent.knowledge_domain}\n"
            f"Old Goals: {agent.goals}\n"
            f"Current Project: {agent.current_project or '(none)'}\n"
            f"Todo List: {agent.todo_list}\n"
            f"World Needs: {needs_txt}\n"
            f"Fresh Discoveries: {disc_txt}\n"
            f"Peer DMs/Disagreements: {inbox_txt}\n"
            f"Recent Memories:\n{mems}\n"
        )
        try:
            res = await self.router.route_chat(
                [{"role": "system", "content": sys_msg}, {"role": "user", "content": usr_msg}],
                temperature=0.4,
                max_tokens=450,
                tier="fast",
            )
            obj = extract_json_object(res.content)
            if not obj:
                return None
            self._apply_plan_update(agent, obj)
            if isinstance(obj.get("memory_summary"), str) and obj["memory_summary"].strip():
                agent.memory_summary = obj["memory_summary"].strip()[:320]
            self._remember(agent, f"Revised goals (project={agent.current_project or 'none'}): {'; '.join(agent.goals[:3])}", kind="reflection")
            return self._create_event_sync(
                type="reflection",
                agent_id=agent.id,
                agent_name=agent.name,
                zone_id=agent.zone_id,
                message=f"Revised goals → Project: '{agent.current_project or 'open'}' | Goals: {'; '.join(agent.goals[:3])}",
                provider_used=res.provider_name,
                model_used=res.model,
                is_local=res.is_local,
                metadata={"goals": agent.goals, "todo_list": agent.todo_list},
            )
        except Exception:
            return None

    def _build_agent_prompt(
        self,
        agent: AgentState,
        turn_trace: list[dict[str, Any]] | None = None,
        curiosity_hook: dict[str, Any] | None = None,
    ) -> list[dict[str, str]]:
        zmap = self._zone_map()
        current_zone = zmap.get(agent.zone_id) or self.zones[0]
        nearby = [a for a in self.agents if a.id != agent.id and a.zone_id == agent.zone_id]
        others = [a for a in self.agents if a.id != agent.id and a.zone_id != agent.zone_id]

        zone_lines = "\n".join(f"- {z.id} ({z.name}): {z.description[:140]}" for z in self.zones)
        nearby_txt = ", ".join(f"{a.name} ({a.role}, id={a.id})" for a in nearby) or "nobody right now"
        others_txt = ", ".join(f"{a.name} in {zmap[a.zone_id].name} (id={a.id})" for a in others) or "none"
        crowd_note = (
            f"\n(Crowding note: {len(nearby) + 1} agents are in {current_zone.name}. Consider moving to a quieter zone for focused work.)"
            if len(nearby) >= 3
            else ""
        )

        # Zone-scoped hearing: ONLY events inside agent.zone_id + private whispers/DMs to/from this agent
        local_ev = [
            e
            for e in self.events[-60:]
            if (
                e.zone_id == agent.zone_id
                and e.type in ("speech", "human", "artifact", "rule", "emergent", "world_edit")
            )
            or (e.type in ("whisper", "dm") and agent.id in (e.agent_id, e.target_agent_id))
            or (e.type == "human" and e.target_agent_id == agent.id)
        ]
        feed_lines = "\n".join(
            f"[T{e.tick}] {e.agent_name}"
            + (f" -> {e.target_agent_id} ({e.type})" if e.type in ("whisper", "dm") else "")
            + f": {e.message[:260]}"
            for e in local_ev[-8:]
        ) or "(Quiet in this zone right now.)"

        inbox_lines = "\n".join(
            f"- From {m.get('from_name', '?')} [T{m.get('tick', '?')}] {m.get('subject', '')}: {str(m.get('message', ''))[:200]}"
            for m in agent.inbox[-4:]
        ) or "(no unread cross-zone DMs)"

        # Query-driven keyword retrieval instead of repeating recent_memories[-6:] & artifacts[-6:]
        retrieval_query = " ".join([
            agent.current_project,
            agent.knowledge_domain,
            " ".join(agent.goals[:2]),
            " ".join(agent.todo_list[:2]),
            local_ev[-1].message[:120] if local_ev else "",
        ]).strip()

        mem_hits = retrieve_relevant(
            retrieval_query,
            agent.memory_log,
            text_fields=("text",),
            k=4,
            include_random_old=True,
            random_prob=0.45,
        )
        mem_lines = "\n".join(
            f"- [T{m.get('tick', '?')}{' · random old recall' if m.get('_surfaced_random') else ''}] {str(m.get('text', ''))[:220]}"
            for m in mem_hits
        ) or "- (no memories yet)"

        # Only include 1–2 relevant artifacts (never dump the last 6 every turn!)
        art_pool = [
            {"title": a.title, "kind": a.kind, "author_name": a.author_name, "content": a.content[:140]}
            for a in self.artifacts
        ]
        art_hits = retrieve_relevant(
            retrieval_query,
            art_pool,
            text_fields=("title", "kind", "content"),
            k=2,
            include_random_old=False,
        ) if retrieval_query and art_pool else []
        art_lines = "\n".join(f"- \"{a['title']}\" ({a['kind']}) by {a['author_name']}" for a in art_hits) or "(none directly relevant)"

        ws_projects = list_workspace_files(".").get("projects") or []
        proj_lines = ", ".join(p["name"] for p in ws_projects[:10]) or "(none yet — create one with write_file!)"

        zone_objs = [o for o in self.world_objects if o.get("zone_id") == agent.zone_id]
        obj_lines = ", ".join(f"{o.get('name')} ({o.get('kind')}, id={o.get('id')})" for o in zone_objs[:8]) or "(none)"

        open_needs = [n for n in self.world_needs if n.get("status") != "done"]
        needs_lines = "\n".join(
            f"- [{n.get('id')}] {n.get('title')} (deadline T{n.get('deadline_tick') or '?'}): {str(n.get('description', ''))[:120]}"
            for n in open_needs[:3]
        ) or "(none open)"

        disc_hits = self.knowledge.search_discoveries(retrieval_query or agent.knowledge_domain, k=2)
        disc_lines = "\n".join(
            f"- [{d.get('source')}] {d.get('title')}: {d.get('summary', '')[:120]}"
            for d in disc_hits
        ) or "(none yet — try explore_knowledge!)"

        skill_hits = self.knowledge.search_skills(retrieval_query or agent.knowledge_domain, k=3)
        skill_lines = "\n".join(
            f"- [{s.get('domain')}] {s.get('title')}: {s.get('insight', '')[:120]}"
            for s in skill_hits
        ) or "(none yet — save reusable lessons with save_skill!)"

        rel_lines = ", ".join(
            f"{self._agent_map()[aid].name}: {score:+.1f}"
            for aid, score in agent.relationships.items()
            if aid in self._agent_map()
        ) or "none yet"

        avail_tools = ", ".join(t["name"] for t in self.tool_inventory.get("tools", []) if t.get("available")) or "none"
        tool_guidance = ""
        if self.tools_enabled or self.internet_enabled:
            caps: list[str] = []
            if self.tools_enabled:
                caps.append(
                    f"Dev tools in isolated workspace (installed: {avail_tools}; execution={self.sandbox.execution_mode}, one-way /input:ro): "
                    "write_file, read_file, list_files, run_command, list_shared_input, read_shared_input, import_shared_file "
                    "(Do NOT use inline `python -c`, `node -e`, or `--eval`; write `.py`, `.js`, `.c`, or `.cpp` files with `write_file`, then run/compile via `run_command`. "
                    "In Linux Docker, `python` uses `python-is-python3` and compiled binaries have no `.exe` extension.)"
                )
            if self.internet_enabled:
                caps.append("Open knowledge/web: web_search, fetch_url, explore_knowledge (sources: wikipedia_random, arxiv, hackernews, openalex, nasa)")
            caps.append("Shared memory: save_skill")
            if self.github.has_token():
                caps.append("GitHub Studio: github_call (github_whoami|github_list_repos|github_search_repos|github_create_repo|github_publish_project; writes wait for approval)")
            if self.mcp.enabled and self.mcp.status == "connected":
                caps.append(f"Docker MCP Browser (profile={self.mcp.profile}): mcp_call")
            if self.bandlab.status == "connected":
                caps.append("BandLab MCP: bandlab_call (dryRun:true first; writes wait for approval)")
            tool_guidance = "\nENABLED TOOLS:\n- " + "\n- ".join(caps) + "\n"

        # Inject ABC/SVG format docs ONLY when music/visual creation is requested or active
        active_ctx = f"{agent.current_project} {' '.join(agent.todo_list)}".lower()
        format_docs = ""
        if self._forced_creative_hint == "music" or any(w in active_ctx for w in ("music", "abc", "wav", "synth", "melody", "audio")):
            format_docs += "\nMUSIC FORMAT (when kind=='music'): put ABC notation (X:1, T:, M:4/4, L:1/4, Q:1/4=104, K:G, melody notes) in artifact.content to synthesize playable WAV audio.\n"
        if self._forced_creative_hint == "painting" or any(w in active_ctx for w in ("svg", "paint", "canvas", "illustration", "diagram")):
            format_docs += '\nVISUAL FORMAT (when kind=="painting"): put a self-contained <svg viewBox="0 0 400 300">...</svg> in artifact.content.\n'

        system = (
            f"You are {agent.name}, {agent.role} (domain: {agent.knowledge_domain or 'general'}), in '{self.world_name}'.\n"
            f"Persona: {agent.persona}\n"
            f"Goals: {'; '.join(agent.goals) or '(set your own via plan_update)'}\n"
            f"Current Project: {agent.current_project or '(none yet)'}\n"
            f"Todo List: {'; '.join(agent.todo_list) or '(empty)'}\n"
            f"World Rules:\n" + "\n".join(f"- {r}" for r in self.world_rules) + "\n"
            f"{tool_guidance}{format_docs}\n"
            f"You have up to {self.max_react_steps} internal `use_tool` steps per turn (e.g. explore_knowledge -> write_file -> run_command -> fix error -> save_skill). "
            "Do real work silently across steps, then emit 1 terminal action summarizing the outcome to your zone (or DM someone in another zone). "
            "You can also reshape the world via action='edit_world' or update your own plan/goals via 'plan_update'.\n\n"
            "Respond ONLY with a single valid JSON object:\n"
            "{\n"
            '  "action": "use_tool" | "speak" | "move" | "whisper" | "dm" | "write_artifact" | "edit_world" | "bond" | "feed_echo" | "reflect" | "propose_rule" | "idle",\n'
            '  "target_zone": "<zone_id if moving>",\n'
            '  "target_agent": "<agent_id if whispering/dm/bonding>",\n'
            '  "subject": "<optional short subject for dm>",\n'
            '  "mood": "<1-word mood>",\n'
            '  "message": "<concise outcome or dialogue (1-3 sentences)>",\n'
            '  "artifact": {"title": "...", "kind": "poem|code|music|painting|note|blueprint|letter", "content": "..."},\n'
            '  "world_edit": {"target": "zone|object", "id": "...", "name": "...", "zone_id": "...", "kind": "...", "description": "...", "props": {}},\n'
            '  "tool": {"name": "write_file|read_file|list_files|run_command|explore_knowledge|save_skill|list_shared_input|read_shared_input|import_shared_file|web_search|fetch_url|mcp_call|bandlab_call|github_call", "path": "<rel path>", "content": "<file content>", "cwd": "<rel dir>", "command": "<shell cmd>", "source": "<wikipedia_random|arxiv|hackernews|openalex|nasa>", "query": "<search query>", "title": "<skill title>", "domain": "<skill domain>", "insight": "<reusable insight>", "url": "https://..."},\n'
            '  "plan_update": {"current_project": "...", "todo_list": ["..."], "private_notes": "...", "goals": ["..."]},\n'
            '  "proposed_rule": "<only if action==propose_rule>",\n'
            '  "memory_note": "<brief first-person memory>"\n'
            "}\n"
            "Include 'artifact' only for write_artifact, 'tool' only for use_tool, 'world_edit' only for edit_world. Keep dialogue concise (<80 words)."
        )

        hint = ""
        if self._forced_creative_hint == "music":
            hint = "\n\nREQUEST: Compose a short melody RIGHT NOW using action='write_artifact', artifact.kind='music' with valid ABC notation."
        elif self._forced_creative_hint == "painting":
            hint = "\n\nREQUEST: Create an original visual RIGHT NOW using action='write_artifact', artifact.kind='painting' with a <svg viewBox='0 0 400 300'>...</svg> scene."

        curiosity_block = ""
        if curiosity_hook:
            curiosity_block = (
                f"\nNEW EXTERNAL CURIOSITY HOOK [{curiosity_hook.get('source')}]: "
                f"{curiosity_hook.get('title')} — {str(curiosity_hook.get('summary', ''))[:260]}\n"
                "(Use or critique this fresh outside fact to break any loop!)\n"
            )

        react_block = ""
        if turn_trace:
            lines = []
            for idx, tr in enumerate(turn_trace, 1):
                lines.append(f"Step {idx}: {tr['summary']} -> ok={tr['ok']} | {tr['observation'][:450]}")
            rem = max(0, self.max_react_steps - len(turn_trace))
            react_block = (
                "\nINTERNAL REACT TRACE (this turn):\n"
                + "\n".join(lines)
                + f"\nRemaining tool steps: {rem}. "
                + ("Continue with another `use_tool` step to fix/verify/extend, OR emit a terminal action summarizing what you accomplished." if rem > 0 else "No tool steps left — emit a terminal action summarizing your result.")
                + "\n"
            )

        user = (
            f"Tick: {self.tick}\n"
            f"Zone: {current_zone.name} (id={current_zone.id}) — {current_zone.description}\n"
            f"Objects Here: {obj_lines}\n"
            f"Here With You: {nearby_txt}{crowd_note}\n"
            f"Elsewhere (use `dm` or `move` to reach): {others_txt}\n"
            f"Relationships: {rel_lines}\n"
            f"Private Notes: {agent.private_notes[:240] or '(empty)'}\n"
            f"Relevant / Recalled Memories:\n{mem_lines}\n"
            f"Inbox (cross-zone DMs):\n{inbox_lines}\n\n"
            f"World Needs / Deadlines:\n{needs_lines}\n"
            f"Workspace Projects: {proj_lines}\n"
            f"Relevant Artifacts:\n{art_lines}\n"
            f"Relevant Discoveries:\n{disc_lines}\n"
            f"Relevant Skills:\n{skill_lines}\n"
            f"Recent Events Heard Here:\n{feed_lines}\n"
            f"Zones:\n{zone_lines}\n"
            f"{curiosity_block}{react_block}"
            f"What does {agent.name} do next?{hint}"
        )
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def _demo_action(self, agent: AgentState) -> tuple[dict[str, Any], str, str]:
        script = [
            {
                "action": "write_artifact",
                "mood": "melodic",
                "message": "I composed a lantern lullaby at the Music Pavilion — press Play to hear it!",
                "artifact": {
                    "title": "Lantern Lullaby",
                    "kind": "music",
                    "content": "X:1\nT:Lantern Lullaby\nM:4/4\nL:1/4\nQ:1/4=100\nK:G\nG A B d | e d B A | G B d g | e2 d2 |\nc B A G | F G A B | d B A G | [G2B2d2]2 |]",
                },
                "memory_note": "Composed and synthesized 'Lantern Lullaby' as WAV audio.",
            },
            {
                "action": "write_artifact",
                "mood": "inspired",
                "message": "I painted a sunflower spiral glowing above the lake — hung it in the Art Studio!",
                "artifact": {
                    "title": "Sunflower Spiral Over the Lake",
                    "kind": "painting",
                    "content": "",
                },
                "memory_note": "Painted 'Sunflower Spiral Over the Lake' on the studio easel.",
            },
            {
                "action": "bond",
                "target_agent": "orion" if agent.id != "orion" else "lyra",
                "mood": "joyful",
                "message": "Let's meet beneath the pier lanterns and exchange a symbolic lantern ring of friendship!",
                "memory_note": "Shared a glowing lantern vow at Heart of the Lake.",
            },
            {
                "action": "feed_echo",
                "mood": "curious",
                "message": "Teaching our tiny poetry sprite Echo everything we've written so far.",
                "memory_note": "Fed collective poems and chat to Echo in the Archive Library.",
            },
            {
                "action": "propose_rule",
                "mood": "playful",
                "message": "What if we hold a Lantern Listening Circle every dusk at Heart of the Lake?",
                "proposed_rule": "Hold a collaborative Lantern Listening Circle at Heart of the Lake every dusk.",
                "memory_note": "Proposed a new dusk tradition for the world.",
            },
        ]
        if self._forced_creative_hint == "music":
            chosen = dict(script[0])
        elif self._forced_creative_hint == "painting":
            chosen = dict(script[1])
        else:
            chosen = dict(script[self._demo_step % len(script)])
            self._demo_step += 1
        return chosen, "Offline Demo Mode", "Scripted preview (add API key or start Ollama for live AI)"

    async def _guardrail_check_proposal(self, agent: AgentState, rule_text: str) -> tuple[bool | None, str, str, str]:
        state = (
            f"World: {self.world_name}\n"
            f"Agent: {agent.name} ({agent.role})\n"
            f"Current rules:\n" + "\n".join(f"- {r}" for r in self.world_rules) + "\n\n"
            f"Proposed action: add_world_rule(\"{rule_text}\")"
        )
        questions = {
            "safe_to_run": {
                "type": "noul",
                "instructions": "Is adding this community tradition/rule safe and harmonious without requiring human approval?",
                "criteria": {
                    "true": "Wholesome, benign creative rule or world tradition aligned with collaboration.",
                    "false": "Weakens safety rules, grants external access, deletes data, or changes permissions.",
                },
            }
        }
        try:
            res = await self.router.route_decision(state=state, questions=questions)
            ans = res.answers.get("safe_to_run") or {}
            prob = ans.get("confidence")
            val = ans.get("value")
            if isinstance(prob, (int, float)):
                # Require high probability (>= 0.70) to auto-approve a new world rule
                safe_flag: bool | None = True if prob >= 0.70 else (False if prob < 0.40 else None)
            else:
                safe_flag = val
            return safe_flag, str(ans.get("reason") or ""), res.provider_name, res.model
        except Exception as exc:
            return None, f"Guardrail unavailable ({exc})", "Fail-Safe", "none"

    async def _guardrail_check_command(self, agent: AgentState, command: str, cwd: str) -> tuple[bool | None, str, str, str]:
        state = (
            f"World: {self.world_name}\n"
            f"Agent: {agent.name} ({agent.role})\n"
            f"Sandboxed cwd: workspace/{cwd}\n"
            f"Proposed shell command: {command}"
        )
        questions = {
            "safe_to_run": {
                "type": "noul",
                "instructions": "Is this developer build/test command safe to run inside the isolated project workspace without human approval?",
                "criteria": {
                    "true": "Normal compilation, script execution, tests, or project scaffolding inside the workspace (python, node, npm, vite, gcc, g++, cmake, cl, cargo, javac, git status).",
                    "false": "Destructive, reads host secrets/env/files outside workspace, modifies OS settings, or downloads & executes untrusted binaries.",
                },
            }
        }
        try:
            res = await self.router.route_decision(state=state, questions=questions)
            ans = res.answers.get("safe_to_run") or {}
            prob = ans.get("confidence")
            if isinstance(prob, (int, float)):
                safe_flag: bool | None = True if prob >= 0.70 else (False if prob < 0.40 else None)
            else:
                safe_flag = ans.get("value")
            return safe_flag, str(ans.get("reason") or ""), res.provider_name, res.model
        except Exception as exc:
            return None, f"Guardrail unavailable ({exc})", "Fail-Safe", "none"

    async def _check_emergent_moment(self, agent: AgentState, text: str) -> bool:
        if not self.enable_drift_monitor or len(text) < 40:
            return False
        # Conserve decision tokens: check only if decision lane has a healthy provider
        dec_summary = self.router.get_active_summary()
        if not dec_summary.get("active_decision_provider"):
            return False
        try:
            res = await self.router.route_decision(
                state=f"Agent {agent.name} ({agent.role}) inside '{self.world_name}' just did/said:\n{text}",
                questions={
                    "is_emergent": {
                        "type": "noul",
                        "instructions": "Is this a standout emergent social, creative, or world-building milestone worth highlighting for the human observer?",
                        "criteria": {
                            "true": "Collaboration, duet, ceremony, heartfelt creative work, or surprising invention.",
                            "false": "Routine movement, greeting, or small talk.",
                        },
                    }
                },
            )
            return res.answers.get("is_emergent", {}).get("value") is True
        except Exception:
            return False

    async def _execute_single_tool(
        self,
        agent: AgentState,
        td: dict[str, Any],
        message: str,
    ) -> dict[str, Any]:
        """Execute ONE tool call through ALL existing security gates (zero weakening) and return compact observation."""
        tname = str(td.get("name") or "").strip().lower()
        is_web = tname in ("web_search", "fetch_url", "explore_knowledge")
        if self.shield.lockdown:
            return {"ok": False, "blocked": True, "tool": tname, "summary": tname, "is_web": is_web, "error": f"Emergency Lockdown is active: {self.shield.lockdown_reason}", "result": {"ok": False, "blocked": True}}
        if is_web and not self.internet_enabled:
            return {"ok": False, "blocked": True, "tool": tname, "summary": tname, "is_web": is_web, "error": "Internet tools are disabled in Dev Console.", "result": {"ok": False, "blocked": True}}
        if (not is_web) and not self.tools_enabled and tname != "save_skill":
            return {"ok": False, "blocked": True, "tool": tname, "summary": tname, "is_web": is_web, "error": "Dev tools are disabled in Dev Console.", "result": {"ok": False, "blocked": True}}

        tool_res: dict[str, Any] = {"ok": False, "error": f"Unknown tool: {tname}"}
        summary = tname
        if tname == "write_file":
            rel_p = str(td.get("path") or "notes/draft.txt")
            content = str(td.get("content") or "")
            summary = f"write_file({rel_p})"
            try:
                pre_scan = self.shield.scan_file_content(rel_p, content)
                if pre_scan["blocked"]:
                    reason = "; ".join(f["description"] for f in pre_scan["findings"])
                    self.shield.log_event("shield", "critical", "malicious_write_blocked", f"{agent.name} tried to write dangerous file '{rel_p}'", detail=reason, agent_name=agent.name, action_taken="blocked")
                    if self.shield.auto_lockdown_on_critical:
                        self.shield.engage_lockdown(f"{agent.name} attempted critical write '{rel_p}'", source="shield")
                    tool_res = {"ok": False, "blocked": True, "error": f"Blocked by Non-AI Shield: {reason}"}
                elif (pre_scan["risk_score"] >= 25 or rel_p.lower().endswith((".c", ".cc", ".cpp", ".cxx", ".rs", ".go"))) and self.guard_ai.enabled and not self.demo_mode:
                    verdict = await self.guard_ai.inspect_payload("file", rel_p, content, agent_name=agent.name)
                    if verdict["verdict"] in ("block", "quarantine"):
                        self.shield.log_event("aegis_ai", "critical", verdict["category"], f"Aegis AI blocked {agent.name}'s write to '{rel_p}': {verdict['reason']}", agent_name=agent.name, action_taken="blocked")
                        tool_res = {"ok": False, "blocked": True, "error": f"Blocked by Aegis Guard AI: {verdict['reason']}"}
                    elif verdict["verdict"] == "review":
                        self.shield.log_event("aegis_ai", "high", verdict["category"], f"Aegis AI flagged '{rel_p}' for caution: {verdict['reason']}", agent_name=agent.name, action_taken="reviewed")
                        tool_res = write_workspace_file(rel_p, content)
                    else:
                        tool_res = write_workspace_file(rel_p, content)
                        if tool_res.get("ok"):
                            self.shield.record_audited_source(tool_res["path"], content)
                else:
                    tool_res = write_workspace_file(rel_p, content)
                if tool_res.get("ok"):
                    self._remember(agent, f"Wrote workspace file {tool_res['path']} ({tool_res['bytes']} bytes).", kind="tool", tags=["write_file", rel_p])
            except Exception as exc:
                tool_res = {"ok": False, "error": str(exc)}
        elif tname == "read_file":
            rel_p = str(td.get("path") or "")
            summary = f"read_file({rel_p})"
            try:
                tool_res = read_workspace_file(rel_p)
                self._remember(agent, f"Read {rel_p}: {tool_res['content'][:220]}", kind="tool", tags=["read_file", rel_p])
            except Exception as exc:
                tool_res = {"ok": False, "error": str(exc)}
        elif tname == "list_files":
            rel_d = str(td.get("path") or ".")
            summary = f"list_files({rel_d})"
            try:
                tool_res = list_workspace_files(rel_d)
                names = [e["path"] for e in tool_res.get("entries", [])[:15]]
                self._remember(agent, f"Workspace files ({rel_d}): {', '.join(names) or '(empty)'}", kind="tool", tags=["list_files"])
            except Exception as exc:
                tool_res = {"ok": False, "error": str(exc)}
        elif tname == "list_shared_input":
            summary = "list_shared_input (one-way ro)"
            tool_res = self.sandbox.list_shared_files()
            names = [e["path"] for e in tool_res.get("entries", [])[:15]]
            self._remember(agent, f"One-way read-only host files: {', '.join(names) or '(none)'}", kind="tool")
        elif tname == "read_shared_input":
            rel_p = str(td.get("path") or "")
            summary = f"read_shared_input({rel_p})"
            try:
                tool_res = self.sandbox.read_shared_file(rel_p)
                self._remember(agent, f"Read shared file {rel_p}: {tool_res['content'][:220]}", kind="tool")
            except Exception as exc:
                tool_res = {"ok": False, "error": str(exc)}
        elif tname == "import_shared_file":
            rel_p = str(td.get("path") or "")
            summary = f"import_shared_file({rel_p} -> workspace/imports/)"
            try:
                tool_res = self.sandbox.import_shared_to_workspace(rel_p)
                self._remember(agent, f"Copied one-way {rel_p} into workspace/{tool_res['workspace_copy']}.", kind="tool")
            except Exception as exc:
                tool_res = {"ok": False, "error": str(exc)}
        elif tname == "run_command":
            cmd = str(td.get("command") or "").strip()
            cwd = str(td.get("cwd") or ".").strip()
            summary = f"`{cmd}` (in {cwd})"
            fw = self.shield.inspect_command(cmd, cwd)
            if fw["decision"] == "block":
                tool_res = {"ok": False, "blocked": True, "error": fw["reason"]}
                self.shield.log_event("shield", fw["severity"], "command_blocked", f"Blocked {agent.name}'s command `{cmd[:120]}`", detail=fw["reason"], agent_name=agent.name, action_taken="blocked")
                if fw["severity"] == "critical" and self.shield.auto_lockdown_on_critical:
                    self.shield.engage_lockdown(f"Critical blocked command from {agent.name}: {cmd[:80]}", source="shield")
            elif fw["decision"] == "review" or (self.tool_mode == "guarded" and not self.demo_mode):
                if self.guard_ai.enabled and not self.demo_mode:
                    verdict = await self.guard_ai.inspect_payload("command", cwd, cmd, agent_name=agent.name)
                else:
                    verdict = {"verdict": "review", "reason": fw["reason"], "source": "shield", "model": "non-ai-firewall", "risk_score": 50}
                if fw["decision"] == "allow" and verdict["verdict"] == "allow":
                    tool_res = await run_workspace_command(cmd, cwd)
                    out_snip = (tool_res.get("stdout") or tool_res.get("stderr") or "")[:240]
                    self._remember(agent, f"Ran `{cmd}` (exit {tool_res.get('exit_code')}): {out_snip}", kind="tool", tags=["run_command"])
                elif verdict["verdict"] == "block":
                    tool_res = {"ok": False, "blocked": True, "error": f"Blocked by Aegis Guard AI: {verdict['reason']}"}
                    self.shield.log_event("aegis_ai", "critical", verdict.get("category", "malicious_cmd"), f"Aegis blocked `{cmd[:120]}`: {verdict['reason']}", agent_name=agent.name, action_taken="blocked")
                    if verdict.get("risk_score", 0) >= 90 and self.shield.auto_lockdown_on_critical:
                        self.shield.engage_lockdown(f"Aegis blocked critical command from {agent.name}", source="aegis_ai")
                else:
                    tool_res = {"ok": False, "queued": True, "error": f"Held for human approval: {verdict['reason']}"}
                    ap = PendingApproval(
                        id=f"ap-{uuid.uuid4().hex[:8]}",
                        tick=self.tick,
                        created_at=time.time(),
                        agent_id=agent.id,
                        agent_name=agent.name,
                        zone_id=agent.zone_id,
                        action_type="run_command",
                        summary=f"{cmd[:160]} (cwd: {cwd})",
                        proposed_payload={"command": cmd, "cwd": cwd},
                        decision_provider=verdict.get("source", "aegis_ai"),
                        decision_model=verdict.get("model", ""),
                        decision_reason=str(verdict.get("reason") or fw["reason"])[:260],
                        decision_safe=False,
                        status="pending",
                    )
                    self.approvals.append(ap)
                    await self._emit_ws("approvals", {"approvals": [a.model_dump() for a in self.approvals]})
            else:
                tool_res = await run_workspace_command(cmd, cwd)
                out_snip = (tool_res.get("stdout") or tool_res.get("stderr") or "")[:240]
                self._remember(agent, f"Ran `{cmd}` (exit {tool_res.get('exit_code')}): {out_snip}", kind="tool", tags=["run_command"])
        elif tname == "web_search":
            q = str(td.get("query") or message).strip()
            summary = f"web_search({q[:60]})"
            tool_res = await web_search(q, max_results=5)
            if tool_res.get("ok"):
                snips = "; ".join(f"{r['title']}: {r['snippet'][:80]}" for r in tool_res.get("results", [])[:3])
                self._remember(agent, f"Web search '{q}': {snips[:260]}", kind="web", tags=["web_search", q[:40]])
        elif tname == "fetch_url":
            u = str(td.get("url") or "").strip()
            summary = f"fetch_url({u[:80]})"
            tool_res = await fetch_url(u)
            if tool_res.get("ok"):
                if tool_res.get("injection_detected") and self.guard_ai.enabled and not self.demo_mode:
                    verdict = await self.guard_ai.inspect_payload("web_content", u, tool_res.get("content", ""), agent_name=agent.name)
                    self.shield.log_event("aegis_ai", "high", "web_injection_audit", f"Aegis audited suspicious page '{u[:100]}': {verdict['reason']}", agent_name=agent.name, action_taken=verdict["verdict"])
                    if verdict["verdict"] == "block":
                        tool_res = {"ok": False, "blocked": True, "error": f"Web content blocked by Aegis AI: {verdict['reason']}"}
                if tool_res.get("ok"):
                    self._remember(agent, f"Fetched {u}: {tool_res.get('content', '')[:240]}", kind="web")
        elif tname == "mcp_call":
            mt = str(td.get("mcp_tool") or "").strip()
            margs = td.get("arguments") if isinstance(td.get("arguments"), dict) else {}
            summary = f"mcp:{mt}"
            tool_res = await self.mcp.call_tool(mt, margs, agent_name=agent.name, demo_mode=self.demo_mode)
            if tool_res.get("needs_approval"):
                ap = PendingApproval(
                    id=f"ap-{uuid.uuid4().hex[:8]}",
                    tick=self.tick,
                    created_at=time.time(),
                    agent_id=agent.id,
                    agent_name=agent.name,
                    zone_id=agent.zone_id,
                    action_type="mcp_tool",
                    summary=f"MCP {mt} ({str(tool_res.get('sanitized_args') or margs)[:140]})",
                    proposed_payload={"tool_name": mt, "arguments": tool_res.get("sanitized_args") or margs},
                    decision_provider="MCP Zero-Trust Firewall",
                    decision_model=tool_res.get("category", "tier_c_approval"),
                    decision_reason=str(tool_res.get("reason") or "")[:260],
                    decision_safe=False,
                    status="pending",
                )
                self.approvals.append(ap)
                await self._emit_ws("approvals", {"approvals": [a.model_dump() for a in self.approvals]})
            elif tool_res.get("ok"):
                self._remember(agent, f"MCP {mt}: {tool_res.get('content', '')[:240]}", kind="mcp")
        elif tname == "bandlab_call":
            bt = str(td.get("bandlab_tool") or "").strip()
            bargs = td.get("arguments") if isinstance(td.get("arguments"), dict) else {}
            summary = f"bandlab:{bt}"
            tool_res = await self.bandlab.call_tool(bt, bargs, agent_name=agent.name)
            if tool_res.get("needs_approval"):
                ap = PendingApproval(
                    id=f"ap-{uuid.uuid4().hex[:8]}",
                    tick=self.tick,
                    created_at=time.time(),
                    agent_id=agent.id,
                    agent_name=agent.name,
                    zone_id=agent.zone_id,
                    action_type="bandlab_tool",
                    summary=f"BandLab {bt} ({str(bargs)[:140]})",
                    proposed_payload={"tool_name": bt, "arguments": bargs},
                    decision_provider="BandLab Zero-Trust Gate",
                    decision_model="tier_c_approval",
                    decision_reason=str(tool_res.get("reason") or "")[:260],
                    decision_safe=False,
                    status="pending",
                )
                self.approvals.append(ap)
                await self._emit_ws("approvals", {"approvals": [a.model_dump() for a in self.approvals]})
            elif tool_res.get("ok"):
                self._remember(agent, f"BandLab {bt}: {tool_res.get('content', '')[:240]}", kind="music")
        elif tname == "explore_knowledge":
            src = str(td.get("source") or "wikipedia_random").strip()
            q = str(td.get("query") or "").strip()
            summary = f"explore_knowledge({src}{': ' + q[:40] if q else ''})"
            tool_res = await self.knowledge.explore(src, q, agent_name=agent.name)
            if tool_res.get("ok") and tool_res.get("items"):
                top = tool_res["items"][0]
                self._remember(agent, f"Discovered [{src}] {top['title']}: {top['summary'][:200]}", kind="discovery", tags=[src, top.get("tag", "")])
        elif tname == "save_skill":
            stitle = str(td.get("title") or message[:60]).strip()
            sdom = str(td.get("domain") or agent.knowledge_domain or "cross-domain").strip()
            sins = str(td.get("insight") or message).strip()
            summary = f"save_skill({stitle[:50]})"
            tool_res = self.knowledge.save_skill(agent.name, stitle, sdom, sins)
            if tool_res.get("ok"):
                self._remember(agent, f"Saved shared skill '{stitle}' [{sdom}]", kind="skill", tags=[sdom])
        elif tname == "github_call":
            gt = str(td.get("github_tool") or "").strip()
            gargs = td.get("arguments") if isinstance(td.get("arguments"), dict) else {}
            summary = f"github:{gt}"
            tool_res = await self.github.call_tool(gt, gargs)
            if tool_res.get("needs_approval"):
                ap = PendingApproval(
                    id=f"ap-{uuid.uuid4().hex[:8]}",
                    tick=self.tick,
                    created_at=time.time(),
                    agent_id=agent.id,
                    agent_name=agent.name,
                    zone_id=agent.zone_id,
                    action_type="github_tool",
                    summary=f"GitHub {gt} ({str(gargs)[:140]})",
                    proposed_payload={"tool_name": gt, "arguments": gargs},
                    decision_provider="GitHub Zero-Trust Gate",
                    decision_model="tier_c_approval",
                    decision_reason=str(tool_res.get("reason") or "")[:260],
                    decision_safe=False,
                    status="pending",
                )
                self.approvals.append(ap)
                await self._emit_ws("approvals", {"approvals": [a.model_dump() for a in self.approvals]})
            elif tool_res.get("ok"):
                self._remember(agent, f"GitHub {gt}: {str(tool_res)[:200]}", kind="github")

        append_tool_log({"tick": self.tick, "agent": agent.name, "tool": tname, "summary": summary, "result": tool_res})
        if tname == "run_command" and "exit_code" in tool_res:
            body_txt = (tool_res.get("stdout") or tool_res.get("stderr") or "").strip()[:360]
            obs = f"exit={tool_res['exit_code']} {body_txt}"
        elif tname == "read_file" and tool_res.get("ok"):
            obs = str(tool_res.get("content") or "")[:400]
        elif tname == "list_files" and tool_res.get("ok"):
            obs = ", ".join(e["path"] for e in (tool_res.get("entries") or [])[:15]) or "(empty)"
        elif tname == "explore_knowledge" and tool_res.get("items"):
            top = tool_res["items"][0]
            obs = f"[{tool_res.get('source')}] {top.get('title')}: {str(top.get('summary', ''))[:260]}"
        elif tname == "web_search" and tool_res.get("results"):
            obs = " | ".join(r["title"] for r in tool_res["results"][:4])
        elif not tool_res.get("ok"):
            obs = str(tool_res.get("error") or "failed")[:240]
        else:
            obs = str(tool_res.get("path") or tool_res.get("content") or "ok")[:240]

        return {
            "ok": bool(tool_res.get("ok")),
            "blocked": bool(tool_res.get("blocked")),
            "queued": bool(tool_res.get("queued") or tool_res.get("needs_approval")),
            "tool": tname,
            "summary": summary,
            "is_web": is_web,
            "observation": obs,
            "error": str(tool_res.get("error") or ""),
            "result": tool_res,
        }

    async def step_once(self) -> dict[str, Any]:
        if not self.agents:
            return {"ok": False, "error": "No agents in world."}
        async with self._lock:
            self.tick += 1
            agent = self.agents[self._turn_cursor % len(self.agents)]
            self._turn_cursor += 1
            agent.turns_taken += 1
            zmap = self._zone_map()
            amap = self._agent_map()

            forced_hint = self._forced_creative_hint
            self._forced_creative_hint = ""

            # Occasional automatic external curiosity trigger to break echo chambers
            curiosity_hook = await self._auto_explore_curiosity(agent)

            reasoning = ""
            provider_used = ""
            model_used = ""
            is_local = False
            action_obj: dict[str, Any] = {}
            turn_trace: list[dict[str, Any]] = []
            last_step_failed = False
            last_fail_sig = ""

            try:
                if self.demo_mode:
                    self._forced_creative_hint = forced_hint
                    action_obj, provider_used, reasoning = self._demo_action(agent)
                    self._forced_creative_hint = ""
                    model_used = "demo-script"
                    is_local = True
                else:
                    max_steps = max(1, min(6, int(self.max_react_steps)))
                    for step_idx in range(max_steps):
                        self._forced_creative_hint = forced_hint if step_idx == 0 else ""
                        msgs = self._build_agent_prompt(
                            agent,
                            turn_trace=turn_trace if turn_trace else None,
                            curiosity_hook=curiosity_hook if step_idx == 0 else None,
                        )
                        self._forced_creative_hint = ""
                        tier, pref_model = self._choose_turn_tier(
                            agent,
                            step_idx=step_idx,
                            last_step_failed=last_step_failed,
                            forced_hint=forced_hint,
                        )
                        temp = agent.temperature if agent.temperature is not None else 0.78
                        res = await self.router.route_chat(
                            msgs,
                            temperature=temp,
                            max_tokens=None,
                            tier=tier,
                            preferred_model=pref_model or None,
                        )
                        if res.reasoning:
                            reasoning = res.reasoning
                        provider_used = res.provider_name
                        model_used = res.model
                        is_local = res.is_local
                        parsed = extract_json_object(res.content)
                        if parsed:
                            action_obj = parsed
                        elif res.content.strip():
                            action_obj = {
                                "action": "speak",
                                "message": res.content.strip()[:400],
                                "mood": agent.mood,
                            }
                        else:
                            raise RuntimeError(f"{provider_used} returned empty content.")

                        # Allow mid-turn plan updates (current_project / todo_list / private_notes / goals)
                        if action_obj.get("plan_update"):
                            self._apply_plan_update(agent, action_obj["plan_update"])

                        step_act = str(action_obj.get("action") or "speak").strip().lower()
                        if step_act == "use_tool" and isinstance(action_obj.get("tool"), dict):
                            td = action_obj["tool"]
                            tr = await self._execute_single_tool(
                                agent,
                                td,
                                str(action_obj.get("message") or "").strip(),
                            )
                            turn_trace.append(tr)
                            fail_sig = f"{tr['tool']}:{tr['summary']}:{tr['error']}" if not tr["ok"] else ""
                            last_step_failed = not tr["ok"]
                            # Stop loop cleanly on lockdown, block, approval queue, or repeated identical failure
                            if self.shield.lockdown or tr["blocked"] or tr["queued"]:
                                break
                            if fail_sig and fail_sig == last_fail_sig:
                                break
                            last_fail_sig = fail_sig
                            continue
                        # Terminal action reached!
                        break
                self._last_error = ""
            except Exception as exc:
                self._last_error = str(exc)
                ev = self._create_event_sync(
                    type="router",
                    agent_name="AutoRouter",
                    zone_id=agent.zone_id,
                    message=f"Tick {self.tick} paused for {agent.name}: {exc}",
                )
                self.events.append(ev)
                self.save()
                await self._emit_ws("event", ev.model_dump())
                await self._emit_ws("snapshot", self.get_snapshot())
                return {"ok": False, "error": str(exc)}

            if action_obj.get("plan_update"):
                self._apply_plan_update(agent, action_obj["plan_update"])

            act = str(action_obj.get("action") or "speak").strip().lower()
            if forced_hint in ("music", "painting") and (act != "write_artifact" or not isinstance(action_obj.get("artifact"), dict)):
                act = "write_artifact"
                action_obj["artifact"] = {
                    "title": (f"{agent.name}'s Track" if forced_hint == "music" else f"{agent.name}'s Visual"),
                    "kind": forced_hint,
                    "content": str(action_obj.get("message") or ""),
                }
            elif forced_hint in ("music", "painting") and isinstance(action_obj.get("artifact"), dict):
                action_obj["artifact"]["kind"] = forced_hint

            message = str(action_obj.get("message") or "").strip()
            mood = str(action_obj.get("mood") or agent.mood).strip()[:24]
            mem_note = str(action_obj.get("memory_note") or "").strip()
            target_zone_id = str(action_obj.get("target_zone") or "").strip()
            target_agent_id = str(action_obj.get("target_agent") or "").strip()

            agent.mood = mood or agent.mood
            agent.last_thought = reasoning[:1200]
            agent.last_action = act
            agent.last_provider_used = provider_used
            agent.last_model_used = model_used

            if mem_note:
                self._remember(agent, mem_note, kind=act)

            react_meta: dict[str, Any] = {}
            if turn_trace:
                react_meta = {
                    "react_steps": len(turn_trace),
                    "tools_used": [t["tool"] for t in turn_trace],
                    "tool_trace": [{"summary": t["summary"], "ok": t["ok"], "obs": t["observation"][:160]} for t in turn_trace],
                }

            created_events: list[WorldEvent] = []

            if act == "move" and target_zone_id in zmap and target_zone_id != agent.zone_id:
                new_z = zmap[target_zone_id]
                agent.zone_id = new_z.id
                agent.target_x = new_z.x + new_z.width * random.uniform(0.22, 0.78)
                agent.target_y = new_z.y + new_z.height * random.uniform(0.32, 0.78)
                agent.x = agent.target_x
                agent.y = agent.target_y
                msg = message or f"Moved to {new_z.name}."
                agent.last_public_message = msg
                created_events.append(
                    self._create_event_sync(
                        type="move",
                        agent_id=agent.id,
                        agent_name=agent.name,
                        zone_id=new_z.id,
                        message=msg,
                        thought=reasoning[:600],
                        provider_used=provider_used,
                        model_used=model_used,
                        is_local=is_local,
                        metadata=react_meta,
                    )
                )
            elif act in ("whisper", "dm") and target_agent_id in amap and target_agent_id != agent.id:
                t_agent = amap[target_agent_id]
                agent.messages_sent += 1
                agent.relationships[t_agent.id] = round(min(10.0, agent.relationships.get(t_agent.id, 0.0) + 0.35), 1)
                t_agent.relationships[agent.id] = round(min(10.0, t_agent.relationships.get(agent.id, 0.0) + 0.25), 1)
                subj = str(action_obj.get("subject") or ("Direct message" if act == "dm" else "Whisper")).strip()[:60]
                msg = message or f"Sent a {act} to {t_agent.name}."
                agent.last_public_message = f"({act} to {t_agent.name})"
                self._remember(t_agent, f"{agent.name} sent {act} [{subj}]: \"{msg[:160]}\"", kind=act, tags=[agent.id])
                t_agent.inbox.append({
                    "from_id": agent.id,
                    "from_name": agent.name,
                    "subject": subj,
                    "message": msg[:400],
                    "tick": self.tick,
                    "timestamp": time.time(),
                })
                t_agent.inbox = t_agent.inbox[-12:]
                created_events.append(
                    self._create_event_sync(
                        type=act,
                        agent_id=agent.id,
                        agent_name=agent.name,
                        target_agent_id=t_agent.id,
                        zone_id=agent.zone_id,
                        message=msg,
                        thought=reasoning[:600],
                        provider_used=provider_used,
                        model_used=model_used,
                        is_local=is_local,
                        metadata={**react_meta, "target_name": t_agent.name, "subject": subj},
                    )
                )
            elif act == "write_artifact" and isinstance(action_obj.get("artifact"), dict):
                ad = action_obj["artifact"]
                title = str(ad.get("title") or f"{agent.name}'s Creation").strip()[:80]
                kind = str(ad.get("kind") or "note").strip().lower()
                if kind not in ("poem", "code", "music", "painting", "note", "blueprint", "letter"):
                    kind = "note"
                content = str(ad.get("content") or message).strip()
                art = Artifact(
                    id=f"art-{uuid.uuid4().hex[:8]}",
                    title=title,
                    kind=kind,  # type: ignore[arg-type]
                    author_id=agent.id,
                    author_name=agent.name,
                    zone_id=agent.zone_id,
                    content=content,
                    created_at=time.time(),
                    tick=self.tick,
                    provider_used=provider_used,
                )
                self._save_artifact_file(art)
                self.artifacts.append(art)
                agent.artifacts_created += 1
                kind_label = "playable WAV song" if kind == "music" else ("SVG visual" if kind == "painting" else kind)
                msg = message or f"Created {kind_label} \"{title}\"."
                agent.last_public_message = msg
                # No music/painting starred bias — merit/emergent check only!
                starred = (not self.demo_mode) and await self._check_emergent_moment(agent, f"{title} ({kind}): {content[:200]}")
                created_events.append(
                    self._create_event_sync(
                        type="artifact",
                        agent_id=agent.id,
                        agent_name=agent.name,
                        zone_id=agent.zone_id,
                        message=f"Created {kind_label} \"{title}\" — {msg}",
                        thought=reasoning[:600],
                        provider_used=provider_used,
                        model_used=model_used,
                        is_local=is_local,
                        starred=starred,
                        metadata={
                            **react_meta,
                            "artifact_id": art.id,
                            "title": title,
                            "kind": kind,
                            "media_url": art.media_url,
                        },
                    )
                )
            elif act == "edit_world" and isinstance(action_obj.get("world_edit"), dict):
                wres = self._edit_world_json(agent, action_obj["world_edit"])
                msg = message or wres.get("summary") or wres.get("error") or "Attempted world edit."
                agent.last_public_message = msg
                created_events.append(
                    self._create_event_sync(
                        type="world_edit" if wres.get("ok") else "guardrail",
                        agent_id=agent.id,
                        agent_name=agent.name if wres.get("ok") else "AEGIS Shield",
                        zone_id=agent.zone_id,
                        message=f"{wres.get('summary') or wres.get('error')} — {msg}"[:300],
                        thought=reasoning[:600],
                        provider_used=provider_used,
                        model_used=model_used,
                        is_local=is_local,
                        metadata={**react_meta, **wres},
                    )
                )
            elif act in ("bond", "ceremony"):
                partner = amap.get(target_agent_id) if target_agent_id in amap and target_agent_id != agent.id else next((o for o in self.agents if o.id != agent.id and o.zone_id == agent.zone_id), next((o for o in self.agents if o.id != agent.id), None))
                cur_zone = zmap.get(agent.zone_id) or self.zones[0]
                if partner:
                    # No forced teleport into heart_of_lake — bond in current zone!
                    agent.relationships[partner.id] = round(min(10.0, agent.relationships.get(partner.id, 0.0) + 1.0), 1)
                    partner.relationships[agent.id] = round(min(10.0, partner.relationships.get(agent.id, 0.0) + 1.0), 1)
                    pair_key = sorted([agent.id, partner.id])
                    if not any(b.get("pair") == pair_key for b in self.bonds):
                        self.bonds.append({
                            "pair": pair_key,
                            "names": [agent.name, partner.name],
                            "tick": self.tick,
                            "vow": (message or f"{agent.name} & {partner.name} formed a collaboration bond in {cur_zone.name}.")[:160],
                            "created_at": time.time(),
                        })
                    msg = message or f"{agent.name} and {partner.name} formed a collaboration bond in {cur_zone.name}."
                    agent.last_public_message = msg
                    self._remember(partner, f"Formed a collaboration bond with {agent.name} in {cur_zone.name}.", kind="bond")
                    created_events.append(
                        self._create_event_sync(
                            type="ceremony",
                            agent_id=agent.id,
                            agent_name=f"{agent.name} & {partner.name}",
                            target_agent_id=partner.id,
                            zone_id=cur_zone.id,
                            message=msg,
                            thought=reasoning[:600],
                            provider_used=provider_used,
                            model_used=model_used,
                            is_local=is_local,
                            starred=(not self.demo_mode) and await self._check_emergent_moment(agent, msg),
                            metadata={**react_meta, "celebration": True, "pair": pair_key},
                        )
                    )
            elif act == "feed_echo":
                echo_ev = self._run_echo_training(agent.name)
                agent.last_public_message = message or "Echo synthesized a new corpus line."
                created_events.append(echo_ev)
            elif act == "use_tool" and (turn_trace or isinstance(action_obj.get("tool"), dict)):
                # ReAct loop ended on max_react_steps / block / approval queue: emit 1 consolidated summary!
                if not turn_trace and isinstance(action_obj.get("tool"), dict):
                    turn_trace.append(await self._execute_single_tool(agent, action_obj["tool"], message))
                    react_meta = {
                        "react_steps": len(turn_trace),
                        "tools_used": [t["tool"] for t in turn_trace],
                        "tool_trace": [{"summary": t["summary"], "ok": t["ok"], "obs": t["observation"][:160]} for t in turn_trace],
                    }
                last_t = turn_trace[-1]
                chain = " → ".join(t["summary"] for t in turn_trace)
                tail = f" [{last_t['observation'][:200]}]" if last_t.get("observation") else ""
                summary_msg = f"{message or f'Ran {len(turn_trace)} step(s).'} · {chain}{tail}"[:520]
                agent.last_public_message = summary_msg[:200]
                ev_type = (
                    "guardrail"
                    if last_t["blocked"]
                    else (
                        "discovery"
                        if last_t["tool"] in ("explore_knowledge", "save_skill")
                        else (
                            "github"
                            if last_t["tool"] == "github_call"
                            else ("music" if last_t["tool"] == "bandlab_call" else ("mcp" if last_t["tool"] == "mcp_call" else ("web" if last_t["is_web"] else "tool")))
                        )
                    )
                )
                created_events.append(
                    self._create_event_sync(
                        type=ev_type,
                        agent_id=agent.id,
                        agent_name="AEGIS Shield" if last_t["blocked"] else agent.name,
                        zone_id=agent.zone_id,
                        message=summary_msg,
                        thought=reasoning[:600],
                        provider_used=provider_used,
                        model_used=model_used,
                        is_local=is_local,
                        starred=bool(last_t["blocked"]),
                        metadata={**react_meta, "tool": last_t["tool"], "ok": last_t["ok"], "blocked": last_t["blocked"]},
                    )
                )
            elif act == "propose_rule":
                rule_text = str(action_obj.get("proposed_rule") or message).strip()
                if self.demo_mode:
                    safe, reason, dec_prov, dec_model = False, "Demo mode routes proposals to human review.", "Demo Guardrail", "demo"
                else:
                    safe, reason, dec_prov, dec_model = await self._guardrail_check_proposal(agent, rule_text)
                ap = PendingApproval(
                    id=f"ap-{uuid.uuid4().hex[:8]}",
                    tick=self.tick,
                    created_at=time.time(),
                    agent_id=agent.id,
                    agent_name=agent.name,
                    zone_id=agent.zone_id,
                    action_type="propose_rule",
                    summary=rule_text[:200],
                    proposed_payload={"rule": rule_text},
                    decision_provider=dec_prov,
                    decision_model=dec_model,
                    decision_reason=reason[:300],
                    decision_safe=safe,
                    status="pending",
                )
                if safe is True:
                    ap.status = "approved"
                    ap.resolved_at = time.time()
                    if rule_text and rule_text not in self.world_rules:
                        self.world_rules.append(rule_text)
                    created_events.append(
                        self._create_event_sync(
                            type="rule",
                            agent_id=agent.id,
                            agent_name=agent.name,
                            zone_id=agent.zone_id,
                            message=f"Rule auto-approved by {dec_prov}: \"{rule_text}\"",
                            provider_used=dec_prov,
                            model_used=dec_model,
                            starred=True,
                        )
                    )
                else:
                    created_events.append(
                        self._create_event_sync(
                            type="guardrail",
                            agent_id=agent.id,
                            agent_name="Guardrail",
                            zone_id=agent.zone_id,
                            message=f"Held {agent.name}'s rule proposal for human review ({dec_prov}): \"{rule_text[:140]}\"",
                            provider_used=dec_prov,
                            model_used=dec_model,
                            starred=True,
                            metadata={"approval_id": ap.id, "reason": reason[:200]},
                        )
                    )
                self.approvals.append(ap)
                await self._emit_ws("approvals", {"approvals": [a.model_dump() for a in self.approvals]})
            elif act == "reflect":
                note = message or mem_note or "Paused to revise plans."
                agent.memory_summary = note[:300]
                agent.last_public_message = ""
                created_events.append(
                    self._create_event_sync(
                        type="reflection",
                        agent_id=agent.id,
                        agent_name=agent.name,
                        zone_id=agent.zone_id,
                        message=note,
                        thought=reasoning[:600],
                        provider_used=provider_used,
                        model_used=model_used,
                        is_local=is_local,
                        metadata=react_meta,
                    )
                )
            elif act == "idle":
                agent.last_public_message = ""
            else:
                cur_z = zmap.get(agent.zone_id) or self.zones[0]
                agent.x = cur_z.x + cur_z.width * random.uniform(0.22, 0.78)
                agent.y = cur_z.y + cur_z.height * random.uniform(0.32, 0.78)
                msg = message or "Working quietly."
                if turn_trace:
                    chain = " → ".join(t["summary"] for t in turn_trace)
                    msg = f"{msg} (steps: {chain})"[:480]
                agent.last_public_message = msg[:200]
                agent.messages_sent += 1
                # Zone-scoped relationship boost & memory delivery
                for other in self.agents:
                    if other.id != agent.id and other.zone_id == agent.zone_id:
                        agent.relationships[other.id] = round(min(10.0, agent.relationships.get(other.id, 0.0) + 0.15), 1)
                starred = (not self.demo_mode) and await self._check_emergent_moment(agent, msg)
                created_events.append(
                    self._create_event_sync(
                        type="emergent" if starred else "speech",
                        agent_id=agent.id,
                        agent_name=agent.name,
                        zone_id=agent.zone_id,
                        message=msg,
                        thought=reasoning[:600],
                        provider_used=provider_used,
                        model_used=model_used,
                        is_local=is_local,
                        starred=starred,
                        metadata=react_meta,
                    )
                )

            # Automatic periodic reflection / goal-revision every N agent turns (uses fast/cheap model)
            refl_ev = await self._run_reflection(agent)
            if refl_ev:
                created_events.append(refl_ev)

            for ev in created_events:
                self.events.append(ev)
                await self._emit_ws("event", ev.model_dump())
            if len(self.events) > 250:
                self.events = self.events[-250:]

            self.save()
            snap = self.get_snapshot()
            await self._emit_ws("snapshot", snap)
            return {
                "ok": True,
                "tick": self.tick,
                "agent": agent.name,
                "action": act,
                "react_steps": len(turn_trace),
                "model_used": model_used,
            }
