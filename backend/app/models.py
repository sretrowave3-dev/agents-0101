from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

LaneType = Literal["chat", "decision", "local_fallback"]
ApiFormat = Literal["openai_chat", "nvidia_decisions", "anthropic_messages"]
ProviderStatus = Literal[
    "healthy",
    "exhausted",
    "rate_limited",
    "auth_error",
    "error",
    "offline",
    "disabled",
]


class ProviderConfig(BaseModel):
    id: str
    name: str
    provider_family: str = "custom"
    lane: LaneType = "chat"
    api_format: ApiFormat = "openai_chat"
    base_url: str
    endpoint_url: str = ""
    api_key: str = ""
    model: str
    available_models: list[str] = Field(default_factory=list)
    priority: int = 100
    enabled: bool = True
    is_local: bool = False
    enable_thinking: bool = False
    temperature: float = 0.85
    max_tokens: int = 1024
    extra_body: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)

    # Runtime health & stats (persisted so restarts remember exhausted keys)
    status: ProviderStatus = "healthy"
    cooldown_until: float = 0.0
    last_error: str = ""
    last_checked_at: float = 0.0
    last_latency_ms: int = 0
    total_requests: int = 0
    total_failures: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    consecutive_rate_limits: int = 0


class ProviderPublicView(BaseModel):
    id: str
    name: str
    provider_family: str
    lane: LaneType
    api_format: ApiFormat
    model: str
    is_local: bool
    enabled: bool
    status: ProviderStatus
    priority: int
    total_requests: int
    total_failures: int
    last_latency_ms: int


class ProviderDevView(BaseModel):
    id: str
    name: str
    provider_family: str
    lane: LaneType
    api_format: ApiFormat
    base_url: str
    endpoint_url: str
    api_key_masked: str
    has_api_key: bool
    model: str
    available_models: list[str]
    priority: int
    enabled: bool
    is_local: bool
    enable_thinking: bool
    temperature: float
    max_tokens: int
    extra_body: dict[str, Any]
    status: ProviderStatus
    cooldown_until: float
    last_error: str
    last_checked_at: float
    last_latency_ms: int
    total_requests: int
    total_failures: int
    prompt_tokens: int
    completion_tokens: int


class DetectRequest(BaseModel):
    raw_input: str
    base_url_override: str | None = None
    model_override: str | None = None
    probe_live: bool = True


class DetectResult(BaseModel):
    detected: bool
    confidence: str = "medium"
    provider_family: str = "custom"
    suggested_name: str = ""
    lane: LaneType = "chat"
    api_format: ApiFormat = "openai_chat"
    base_url: str = ""
    endpoint_url: str = ""
    api_key: str = ""
    api_key_masked: str = ""
    selected_model: str = ""
    available_models: list[str] = Field(default_factory=list)
    is_local: bool = False
    enable_thinking: bool = False
    extra_body: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    probe_ok: bool = False
    probe_message: str = ""
    latency_ms: int = 0
    warnings: list[str] = Field(default_factory=list)
    candidates_tried: list[dict[str, Any]] = Field(default_factory=list)


class AddProviderRequest(BaseModel):
    name: str
    provider_family: str = "custom"
    lane: LaneType = "chat"
    api_format: ApiFormat = "openai_chat"
    base_url: str
    endpoint_url: str = ""
    api_key: str = ""
    model: str
    available_models: list[str] = Field(default_factory=list)
    priority: int | None = None
    is_local: bool = False
    enable_thinking: bool = False
    temperature: float = 0.85
    max_tokens: int = 1024
    extra_body: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)


class UpdateProviderRequest(BaseModel):
    name: str | None = None
    lane: LaneType | None = None
    model: str | None = None
    priority: int | None = None
    enabled: bool | None = None
    enable_thinking: bool | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    api_key: str | None = None
    base_url: str | None = None
    endpoint_url: str | None = None
    extra_body: dict[str, Any] | None = None


class Zone(BaseModel):
    id: str
    name: str
    description: str
    x: int
    y: int
    width: int
    height: int
    color: str
    accent: str
    icon: str = "●"


class WorldObject(BaseModel):
    id: str
    name: str
    zone_id: str
    kind: str = "prop"
    description: str = ""
    props: dict[str, Any] = Field(default_factory=dict)
    created_by: str = "world"
    updated_at: float = 0.0


class WorldNeed(BaseModel):
    id: str
    title: str
    description: str = ""
    deadline_tick: int | None = None
    status: Literal["open", "in_progress", "done"] = "open"
    owner_id: str | None = None
    workspace_path: str = ""
    verification_cmd: str = ""


class AgentState(BaseModel):
    id: str
    name: str
    role: str
    persona: str
    goals: list[str] = Field(default_factory=list)
    current_project: str = ""
    todo_list: list[str] = Field(default_factory=list)
    private_notes: str = ""
    color: str
    avatar_emoji: str
    zone_id: str
    x: float
    y: float
    target_x: float
    target_y: float
    mood: str = "curious"
    knowledge_domain: str = ""
    preferred_model_tier: Literal["auto", "fast", "strong"] = "auto"
    preferred_model: str = ""
    temperature: float | None = None
    last_public_message: str = ""
    last_thought: str = ""
    last_action: str = "idle"
    last_provider_used: str = ""
    last_model_used: str = ""
    relationships: dict[str, float] = Field(default_factory=dict)
    memory_summary: str = ""
    recent_memories: list[str] = Field(default_factory=list)
    memory_log: list[dict[str, Any]] = Field(default_factory=list)
    inbox: list[dict[str, Any]] = Field(default_factory=list)
    artifacts_created: int = 0
    messages_sent: int = 0
    turns_taken: int = 0
    last_reflection_tick: int = 0


class Artifact(BaseModel):
    id: str
    title: str
    kind: Literal["poem", "code", "music", "painting", "note", "blueprint", "letter"] = "note"
    author_id: str
    author_name: str
    zone_id: str
    content: str
    created_at: float
    tick: int
    provider_used: str = ""
    media_url: str = ""
    media_mime: str = ""
    media_filename: str = ""
    duration_sec: float = 0.0


class WorldEvent(BaseModel):
    id: str
    tick: int
    timestamp: float
    type: Literal[
        "speech",
        "whisper",
        "dm",
        "move",
        "artifact",
        "reflection",
        "world_edit",
        "human",
        "system",
        "guardrail",
        "emergent",
        "router",
        "rule",
        "ceremony",
        "echo",
        "tool",
        "web",
        "mcp",
        "music",
        "discovery",
        "github",
    ]
    agent_id: str | None = None
    agent_name: str = "System"
    target_agent_id: str | None = None
    zone_id: str | None = None
    message: str
    thought: str = ""
    provider_used: str = ""
    model_used: str = ""
    is_local: bool = False
    starred: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class PendingApproval(BaseModel):
    id: str
    tick: int
    created_at: float
    agent_id: str
    agent_name: str
    zone_id: str
    action_type: str
    summary: str
    proposed_payload: dict[str, Any]
    decision_provider: str = ""
    decision_model: str = ""
    decision_reason: str = ""
    decision_safe: bool | None = None
    status: Literal["pending", "approved", "rejected"] = "pending"
    resolved_at: float | None = None


class CreateAgentRequest(BaseModel):
    name: str
    role: str
    persona: str
    goals: list[str] = Field(default_factory=list)
    current_project: str = ""
    todo_list: list[str] = Field(default_factory=list)
    private_notes: str = ""
    knowledge_domain: str = ""
    preferred_model_tier: Literal["auto", "fast", "strong"] = "auto"
    preferred_model: str = ""
    temperature: float | None = None
    color: str = "#8ab4f8"
    avatar_emoji: str = "✦"
    zone_id: str = "commons"


class UpdateAgentRequest(BaseModel):
    role: str | None = None
    persona: str | None = None
    goals: list[str] | None = None
    current_project: str | None = None
    todo_list: list[str] | None = None
    private_notes: str | None = None
    knowledge_domain: str | None = None
    preferred_model_tier: Literal["auto", "fast", "strong"] | None = None
    preferred_model: str | None = None
    temperature: float | None = None
    zone_id: str | None = None


class HumanMessageRequest(BaseModel):
    message: str
    zone_id: str = "commons"
    target_agent_id: str | None = None
    sender_name: str = "Observer"


class InspireRequest(BaseModel):
    kind: Literal["music", "painting", "gathering", "echo"]


class HumanMoveRequest(BaseModel):
    x: float
    y: float
    zone_id: str | None = None


class WorldSettingsUpdate(BaseModel):
    world_name: str | None = None
    tick_seconds: int | None = None
    demo_mode: bool | None = None
    enable_drift_monitor: bool | None = None
    tools_enabled: bool | None = None
    internet_enabled: bool | None = None
    tool_mode: Literal["sandboxed", "guarded"] | None = None
    world_rules: list[str] | None = None
    auto_sync_seconds: int | None = None
    max_react_steps: int | None = None
    reflection_interval_turns: int | None = None
    auto_explore_every_ticks: int | None = None
    zones: list[dict[str, Any]] | None = None
    world_objects: list[dict[str, Any]] | None = None
    world_needs: list[dict[str, Any]] | None = None


class ToolRunRequest(BaseModel):
    tool: Literal[
        "write_file",
        "read_file",
        "list_files",
        "run_command",
        "web_search",
        "fetch_url",
        "open_in_vscode",
        "list_shared_input",
        "read_shared_input",
        "import_shared_file",
    ]
    path: str = "."
    content: str = ""
    command: str = ""
    cwd: str = "."
    query: str = ""
    url: str = ""
