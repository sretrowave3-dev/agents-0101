from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import BASE_DIR, DEV_AUTH_PATH, WORKSPACE_DIR, ensure_dirs
from .detector import detect_provider, scan_local_runtimes
from .gdrive import GoogleDriveSync
from .models import (
    AddProviderRequest,
    CreateAgentRequest,
    DetectRequest,
    HumanMessageRequest,
    HumanMoveRequest,
    InspireRequest,
    ToolRunRequest,
    UpdateAgentRequest,
    UpdateProviderRequest,
    WorldSettingsUpdate,
)
from .router import ProviderRouter
from .bandlab_mcp import BandLabMCPClient
from .github_studio import GitHubStudioClient
from .knowledge import OpenKnowledgeEngine
from .mcp_gateway import DockerMCPGateway
from .sandbox import SandboxManager
from .security_guard_ai import SecurityGuardAI
from .security_shield import SecurityShield
from .toolkit import (
    append_tool_log,
    detect_installed_tools,
    fetch_url,
    list_workspace_files,
    open_in_vscode,
    read_recent_tool_logs,
    read_workspace_file,
    resolve_workspace_path,
    run_workspace_command,
    set_active_sandbox,
    set_active_shield,
    web_search,
    write_workspace_file,
)
from .security import (
    create_dev_token,
    get_dev_username,
    is_dev_configured,
    require_dev,
    set_dev_password,
    verify_dev_credentials,
)
from .world import MetaWorldEngine


class ConnectionManager:
    def __init__(self) -> None:
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, message: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)


ws_manager = ConnectionManager()
gdrive = GoogleDriveSync()
world_engine: MetaWorldEngine | None = None


def _on_router_event(msg: str, meta: dict[str, Any]) -> None:
    if world_engine:
        world_engine.record_router_event(msg, meta)


router_service = ProviderRouter(on_event=_on_router_event)
shield_service = SecurityShield()
set_active_shield(shield_service)
gdrive.set_fim_callbacks(
    on_updated=shield_service.update_fim_hash,
    on_removed=shield_service.remove_fim_path,
)
sandbox_service = SandboxManager()
set_active_sandbox(sandbox_service)
guard_ai_service = SecurityGuardAI(router=router_service, shield=shield_service)
mcp_service = DockerMCPGateway(shield=shield_service, sandbox=sandbox_service, guard_ai=guard_ai_service)
bandlab_service = BandLabMCPClient(shield=shield_service)
knowledge_service = OpenKnowledgeEngine(shield=shield_service)
github_service = GitHubStudioClient(shield=shield_service)
world_engine = MetaWorldEngine(
    router=router_service,
    broadcast=ws_manager.broadcast,
    shield=shield_service,
    guard_ai=guard_ai_service,
    sandbox=sandbox_service,
    mcp=mcp_service,
    bandlab=bandlab_service,
    knowledge=knowledge_service,
    github=github_service,
)


def _security_bundle() -> dict[str, Any]:
    return {
        "shield": shield_service.get_status(),
        "aegis_ai": guard_ai_service.get_status(),
        "events": shield_service.recent_events(40),
        "quarantine": shield_service.list_quarantine(),
    }


async def _security_patrol_loop() -> None:
    tick_count = 0
    while True:
        try:
            await asyncio.sleep(10)
            tick_count += 1
            # Deterministic non-AI FIM check every 10 seconds
            tampered = shield_service.check_fim()
            if tampered:
                if shield_service.auto_lockdown_on_critical and not shield_service.lockdown:
                    shield_service.engage_lockdown(
                        f"Protected host file tampered: {', '.join(t['path'] for t in tampered)}",
                        source="fim",
                    )
                    world_engine.running = False
                await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
                await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})

            # Full Aegis Security Guard AI patrol every ~30s
            if tick_count % 3 == 0:
                await guard_ai_service.run_patrol_sweep(force_all=False)
                if shield_service.lockdown:
                    world_engine.running = False
                await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(10)


async def _simulation_loop() -> None:
    while True:
        try:
            if world_engine and world_engine.running:
                await world_engine.step_once()
                await asyncio.sleep(max(3, world_engine.tick_seconds))
            else:
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(3.0)


async def _gdrive_sync_loop() -> None:
    while True:
        try:
            interval = max(30, int(gdrive.auto_sync_seconds or 120))
            await asyncio.sleep(interval)
            if gdrive.is_token_present() and not gdrive._syncing:
                res = await gdrive.sync_now(create_snapshot=False)
                await ws_manager.broadcast({"type": "gdrive", "data": gdrive.get_status()})
                if res.get("ok") and res.get("uploaded", 0) > 0 and world_engine:
                    world_engine.record_router_event(
                        f"Google Drive synced {res['uploaded']} updated file(s).",
                        {"source": "gdrive"},
                    )
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(30.0)


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
    sim_task = asyncio.create_task(_simulation_loop())
    sync_task = asyncio.create_task(_gdrive_sync_loop())
    patrol_task = asyncio.create_task(_security_patrol_loop())
    try:
        yield
    finally:
        sim_task.cancel()
        sync_task.cancel()
        patrol_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sim_task
        with contextlib.suppress(asyncio.CancelledError):
            await sync_task
        with contextlib.suppress(asyncio.CancelledError):
            await patrol_task
        if world_engine:
            world_engine.save()
        with contextlib.suppress(Exception):
            await mcp_service.stop()
        with contextlib.suppress(Exception):
            await bandlab_service.stop()
        if gdrive.is_token_present():
            with contextlib.suppress(Exception):
                await gdrive.sync_now(create_snapshot=False)


app = FastAPI(title="Heart of the Lake — Multi-Agent Meta World", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class LoginRequest(BaseModel):
    username: str = "dev"
    password: str


class SetupPasswordRequest(BaseModel):
    username: str = "dev"
    password: str


class ChangePasswordRequest(BaseModel):
    new_password: str


class ApprovalActionRequest(BaseModel):
    action: str  # "approve" | "reject"


class ToggleWorldRequest(BaseModel):
    running: bool


class SyncRequest(BaseModel):
    create_snapshot: bool = False


# ── Public Endpoints ───────────────────────────────────────────────


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "world_running": world_engine.running if world_engine else False,
        "router": router_service.get_active_summary(),
        "gdrive_connected": gdrive.is_token_present(),
    }


@app.get("/api/world")
async def get_world() -> dict[str, Any]:
    assert world_engine is not None
    snap = world_engine.get_snapshot()
    snap["gdrive"] = gdrive.get_status()
    return snap


@app.get("/api/artifacts")
async def list_artifacts() -> dict[str, Any]:
    assert world_engine is not None
    arts = sorted(world_engine.artifacts, key=lambda x: x.created_at, reverse=True)
    return {"artifacts": [a.model_dump() for a in arts]}


@app.get("/api/artifacts/{artifact_id}/media")
async def get_artifact_media(artifact_id: str) -> FileResponse:
    assert world_engine is not None
    res = world_engine.get_artifact_media_path(artifact_id)
    if not res:
        raise HTTPException(status_code=404, detail="Media file not found for artifact.")
    path, mime = res
    headers = {"X-Content-Type-Options": "nosniff"}
    if mime == "image/svg+xml":
        headers["Content-Security-Policy"] = "sandbox"
    return FileResponse(path, media_type=mime, filename=path.name, headers=headers)


@app.post("/api/human/message")
async def post_human_message(req: HumanMessageRequest) -> dict[str, Any]:
    assert world_engine is not None
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    ev = await world_engine.handle_human_message(req)
    return {"ok": True, "event": ev.model_dump()}


@app.post("/api/human/move")
async def post_human_move(req: HumanMoveRequest) -> dict[str, Any]:
    assert world_engine is not None
    pos = await world_engine.move_human(req)
    return {"ok": True, "human_pos": pos}


@app.post("/api/world/inspire")
async def post_world_inspire(req: InspireRequest) -> dict[str, Any]:
    assert world_engine is not None
    res = await world_engine.inspire_world(req.kind)
    return res


# ── Workspace Tools, Compilers, Preview & Web Access ───────────────


@app.get("/api/workspace/tools")
async def get_workspace_tools() -> dict[str, Any]:
    assert world_engine is not None
    return {
        **world_engine.tool_inventory,
        "tools_enabled": world_engine.tools_enabled,
        "internet_enabled": world_engine.internet_enabled,
        "tool_mode": world_engine.tool_mode,
    }


@app.get("/api/workspace/files")
async def get_workspace_files(path: str = ".") -> dict[str, Any]:
    try:
        return list_workspace_files(path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/workspace/file")
async def get_workspace_file(path: str) -> dict[str, Any]:
    try:
        return read_workspace_file(path, max_chars=24000)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/workspace/logs")
async def get_workspace_logs(limit: int = 40) -> dict[str, Any]:
    return {"logs": read_recent_tool_logs(max(1, min(100, limit)))}


@app.get("/api/workspace/preview/{file_path:path}")
async def preview_workspace_file(file_path: str) -> FileResponse:
    try:
        target = resolve_workspace_path(file_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Preview file not found.")
    # Isolate agent-generated HTML/JS from the host app's origin/localStorage/tokens!
    headers = {
        "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-pointer-lock",
        "X-Content-Type-Options": "nosniff",
    }
    return FileResponse(target, headers=headers)


@app.post("/api/dev/workspace/refresh-tools")
async def dev_refresh_tools(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    assert world_engine is not None
    world_engine.tool_inventory = detect_installed_tools()
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return world_engine.tool_inventory


@app.post("/api/dev/workspace/open-vscode")
async def dev_open_vscode(
    path: str = ".",
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    try:
        res = open_in_vscode(path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Could not launch VS Code."))
    return res


@app.post("/api/dev/workspace/run")
async def dev_run_tool(
    req: ToolRunRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    assert world_engine is not None
    t = req.tool
    if t == "write_file":
        res = write_workspace_file(req.path, req.content)
    elif t == "read_file":
        res = read_workspace_file(req.path)
    elif t == "list_files":
        res = list_workspace_files(req.path)
    elif t == "list_shared_input":
        res = sandbox_service.list_shared_files()
    elif t == "read_shared_input":
        res = sandbox_service.read_shared_file(req.path)
    elif t == "import_shared_file":
        res = sandbox_service.import_shared_to_workspace(req.path)
    elif t == "run_command":
        res = await run_workspace_command(req.command, req.cwd)
    elif t == "web_search":
        res = await web_search(req.query)
    elif t == "fetch_url":
        res = await fetch_url(req.url)
    elif t == "open_in_vscode":
        res = open_in_vscode(req.path)
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported tool: {t}")
    append_tool_log({"agent": "Dev Console", "tool": t, "summary": req.command or req.query or req.url or req.path, "result": res})
    return res


# ── Active Security Shield + Aegis Guard AI Endpoints ──────────────


class SecurityScanRequest(BaseModel):
    kind: str = "file"  # "file" | "command" | "web_content"
    label: str = "manual_scan.py"
    content: str


class SecuritySettingsRequest(BaseModel):
    aegis_enabled: bool | None = None
    auto_lockdown_on_critical: bool | None = None
    patrol_interval_sec: int | None = None
    add_blocked_domain: str | None = None
    remove_blocked_domain: str | None = None


class LockdownRequest(BaseModel):
    reason: str = "Manual emergency lockdown triggered by Dev."


@app.get("/api/security/status")
async def get_security_status() -> dict[str, Any]:
    return _security_bundle()


@app.post("/api/dev/security/sweep")
async def dev_security_sweep(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    res = await guard_ai_service.run_patrol_sweep(force_all=True)
    if shield_service.lockdown and world_engine:
        world_engine.running = False
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return {**res, "security": _security_bundle()}


@app.post("/api/dev/security/lockdown")
async def dev_security_lockdown(
    req: LockdownRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    shield_service.engage_lockdown(req.reason, source="human")
    await mcp_service.stop()
    await bandlab_service.stop()
    if world_engine:
        world_engine.running = False
        world_engine.tools_enabled = False
        world_engine.internet_enabled = False
        world_engine.save()
        await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return {"ok": True, "security": _security_bundle()}


@app.post("/api/dev/security/unlock")
async def dev_security_unlock(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    shield_service.clear_lockdown()
    if world_engine:
        world_engine.tools_enabled = True
        world_engine.internet_enabled = True
        world_engine.save()
        await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return {"ok": True, "security": _security_bundle()}


@app.post("/api/dev/security/scan")
async def dev_security_scan(
    req: SecurityScanRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    non_ai: dict[str, Any]
    if req.kind == "command":
        non_ai = shield_service.inspect_command(req.content)
    elif req.kind == "web_content":
        non_ai = shield_service.scan_untrusted_text(req.content, req.label)
    else:
        non_ai = shield_service.scan_file_content(req.label, req.content)
    ai_verdict = await guard_ai_service.inspect_payload(req.kind, req.label, req.content, agent_name="manual-test")
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return {"ok": True, "non_ai": non_ai, "aegis_ai": ai_verdict}


@app.patch("/api/dev/security/settings")
async def dev_security_settings(
    req: SecuritySettingsRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    if req.aegis_enabled is not None:
        guard_ai_service.enabled = req.aegis_enabled
    if req.auto_lockdown_on_critical is not None:
        shield_service.auto_lockdown_on_critical = req.auto_lockdown_on_critical
        shield_service._save_state()
    if req.patrol_interval_sec is not None:
        guard_ai_service.patrol_interval_sec = max(10, min(300, req.patrol_interval_sec))
    if req.add_blocked_domain:
        shield_service.blocked_domains.add(req.add_blocked_domain.strip().lower())
        shield_service._save_state()
    if req.remove_blocked_domain:
        shield_service.blocked_domains.discard(req.remove_blocked_domain.strip().lower())
        shield_service._save_state()
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return {"ok": True, "security": _security_bundle()}


@app.get("/api/dev/security/quarantine")
async def dev_list_quarantine(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    return {"items": shield_service.list_quarantine()}


@app.post("/api/dev/security/quarantine/{qid}/restore")
async def dev_restore_quarantine(qid: str, _: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    res = shield_service.restore_quarantined(qid)
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return res


@app.delete("/api/dev/security/quarantine/{qid}")
async def dev_delete_quarantine(qid: str, _: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    res = shield_service.delete_quarantined(qid)
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return res


# ── Docker Sandbox, Isolated Agent Venv & One-Way Input Bridge ─────


class SandboxSettingsRequest(BaseModel):
    execution_mode: str | None = None  # "auto" | "docker" | "venv"
    shared_input_dir: str | None = None
    docker_network_enabled: bool | None = None


class ImportSharedRequest(BaseModel):
    path: str


@app.get("/api/sandbox/status")
async def get_sandbox_status() -> dict[str, Any]:
    return sandbox_service.get_status()


@app.get("/api/sandbox/shared-files")
async def get_shared_files() -> dict[str, Any]:
    return sandbox_service.list_shared_files()


@app.patch("/api/dev/sandbox/settings")
async def dev_sandbox_settings(
    req: SandboxSettingsRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    try:
        st = sandbox_service.update_settings(
            execution_mode=req.execution_mode,
            shared_input_dir=req.shared_input_dir,
            docker_network_enabled=req.docker_network_enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    assert world_engine is not None
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {"ok": True, "sandbox": st}


@app.post("/api/dev/sandbox/create-venv")
async def dev_create_agent_venv(
    recreate: bool = False,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    res = await asyncio.to_thread(sandbox_service.ensure_agent_venv, recreate)
    if not res.get("ok"):
        raise HTTPException(status_code=500, detail=res.get("error", "Could not create agent_venv"))
    return {**res, "sandbox": sandbox_service.get_status()}


@app.post("/api/dev/sandbox/build-docker")
async def dev_build_docker(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    res = await sandbox_service.build_docker_image()
    return {**res, "sandbox": sandbox_service.get_status()}


@app.post("/api/dev/sandbox/upload-input")
async def dev_upload_shared_input(
    file: UploadFile = File(...),
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    content = await file.read()
    try:
        res = sandbox_service.save_uploaded_shared_file(file.filename or "input.txt", content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**res, "files": sandbox_service.list_shared_files()}


@app.post("/api/dev/sandbox/import-file")
async def dev_import_shared_file(
    req: ImportSharedRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    try:
        res = sandbox_service.import_shared_to_workspace(req.path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return res


# ── Docker MCP Gateway (`prvx` / Playwright — Zero-Trust) ──────────


class MCPCallRequest(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = {}


class MCPSettingsRequest(BaseModel):
    enabled: bool | None = None
    profile: str | None = None


@app.get("/api/mcp/status")
async def get_mcp_status() -> dict[str, Any]:
    return mcp_service.get_status()


@app.post("/api/dev/mcp/start")
async def dev_mcp_start(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    if shield_service.lockdown:
        raise HTTPException(status_code=423, detail="Emergency Lockdown is active.")
    res = await mcp_service.start()
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return {**res, "mcp": mcp_service.get_status()}


@app.post("/api/dev/mcp/stop")
async def dev_mcp_stop(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    res = await mcp_service.stop()
    return {**res, "mcp": mcp_service.get_status()}


@app.patch("/api/dev/mcp/settings")
async def dev_mcp_settings(
    req: MCPSettingsRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    if req.enabled is not None:
        mcp_service.enabled = req.enabled
        if not req.enabled:
            await mcp_service.stop()
    if req.profile is not None and req.profile.strip():
        mcp_service.profile = req.profile.strip()
    return {"ok": True, "mcp": mcp_service.get_status()}


@app.post("/api/dev/mcp/call")
async def dev_mcp_call(
    req: MCPCallRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    res = await mcp_service.call_tool(req.tool_name, req.arguments, agent_name="Dev Console", human_approved=False)
    await ws_manager.broadcast({"type": "security", "data": _security_bundle()})
    return {**res, "mcp": mcp_service.get_status()}


# ── BandLab Music Studio MCP (Zero-Trust) ──────────────────────────


class BandLabCredsRequest(BaseModel):
    refresh_token: str | None = None
    session_key: str | None = None
    allow_writes: bool | None = None
    clear_tokens: bool = False


class BandLabCallRequest(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = {}


@app.get("/api/bandlab/status")
async def get_bandlab_status() -> dict[str, Any]:
    return bandlab_service.get_status()


@app.post("/api/dev/bandlab/credentials")
async def dev_bandlab_credentials(
    req: BandLabCredsRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    was_connected = bandlab_service.status == "connected"
    st = bandlab_service.configure(
        refresh_token=req.refresh_token,
        session_key=req.session_key,
        allow_writes=req.allow_writes,
        clear_tokens=req.clear_tokens,
    )
    if was_connected and req.clear_tokens:
        await bandlab_service.stop()
        st = bandlab_service.get_status()
    return {"ok": True, "bandlab": st}


@app.post("/api/dev/bandlab/start")
async def dev_bandlab_start(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    if shield_service.lockdown:
        raise HTTPException(status_code=423, detail="Emergency Lockdown is active.")
    res = await bandlab_service.start()
    return {**res, "bandlab": bandlab_service.get_status()}


@app.post("/api/dev/bandlab/stop")
async def dev_bandlab_stop(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    res = await bandlab_service.stop()
    return {**res, "bandlab": bandlab_service.get_status()}


@app.post("/api/dev/bandlab/call")
async def dev_bandlab_call(
    req: BandLabCallRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    res = await bandlab_service.call_tool(req.tool_name, req.arguments, agent_name="Dev Console", human_approved=False)
    return {**res, "bandlab": bandlab_service.get_status()}


# ── Open Knowledge & Discovery Feeds ───────────────────────────────


class ExploreRequest(BaseModel):
    source: str = "wikipedia_random"
    query: str = ""


@app.get("/api/knowledge/feed")
async def get_knowledge_feed() -> dict[str, Any]:
    return {
        "counts": knowledge_service.counts(),
        "discoveries": knowledge_service.recent_discoveries(30),
        "skills": knowledge_service.recent_skills(30),
    }


@app.post("/api/knowledge/explore")
async def post_knowledge_explore(req: ExploreRequest) -> dict[str, Any]:
    assert world_engine is not None
    if not world_engine.internet_enabled or shield_service.lockdown:
        raise HTTPException(status_code=423, detail="Internet exploration is disabled or Emergency Lockdown is active.")
    res = await knowledge_service.explore(req.source, req.query, agent_name="Observer")
    if res.get("ok") and res.get("items"):
        top = res["items"][0]
        ev = world_engine._create_event_sync(
            type="discovery",
            agent_name="Knowledge Feed",
            zone_id="archive_library",
            message=f"[{res['source']}] {top['title']} — {top['summary'][:220]}",
            starred=True,
            metadata={"url": top.get("url", ""), "source": res["source"]},
        )
        world_engine.events.append(ev)
        await ws_manager.broadcast({"type": "event", "data": ev.model_dump()})
    return res


# ── GitHub Studio (Authorized User Account / PAT Only) ─────────────


class GitHubCredsRequest(BaseModel):
    token: str | None = None
    default_private: bool | None = None
    clear: bool = False


class GitHubCallRequest(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = {}


@app.get("/api/github/status")
async def get_github_status() -> dict[str, Any]:
    return github_service.get_status()


@app.post("/api/dev/github/credentials")
async def dev_github_credentials(
    req: GitHubCredsRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    st = github_service.configure(token=req.token, default_private=req.default_private, clear=req.clear)
    return {"ok": True, "github": st}


@app.post("/api/dev/github/call")
async def dev_github_call(
    req: GitHubCallRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    res = await github_service.call_tool(req.tool_name, req.arguments, human_approved=False)
    return {**res, "github": github_service.get_status()}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        assert world_engine is not None
        snap = world_engine.get_snapshot()
        snap["gdrive"] = gdrive.get_status()
        await ws.send_json({"type": "snapshot", "data": snap})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)


# ── Dev Login & Auth ───────────────────────────────────────────────


@app.get("/api/dev/auth-status")
async def dev_auth_status() -> dict[str, Any]:
    return {
        "configured": is_dev_configured(),
        "username": get_dev_username(),
    }


@app.post("/api/dev/setup")
async def dev_setup(req: SetupPasswordRequest) -> dict[str, Any]:
    if is_dev_configured():
        raise HTTPException(status_code=400, detail="Dev account is already configured. Please sign in.")
    try:
        set_dev_password(req.password, req.username)
        shield_service.update_fim_hash(DEV_AUTH_PATH)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    uname = get_dev_username()
    token, exp = create_dev_token(uname)
    return {"ok": True, "token": token, "username": uname, "expires_at": exp}


@app.post("/api/dev/login")
async def dev_login(req: LoginRequest) -> dict[str, Any]:
    if not is_dev_configured():
        raise HTTPException(status_code=400, detail="Dev password is not configured yet. Complete initial setup first.")
    if not verify_dev_credentials(req.username, req.password):
        raise HTTPException(status_code=401, detail="Invalid dev username or password.")
    uname = get_dev_username()
    token, exp = create_dev_token(uname)
    return {"ok": True, "token": token, "username": uname, "expires_at": exp}


@app.get("/api/dev/me")
async def dev_me(user: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    return {"ok": True, "username": user.get("sub"), "expires_at": user.get("exp")}


@app.post("/api/dev/change-password")
async def dev_change_password(
    req: ChangePasswordRequest,
    user: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    try:
        set_dev_password(req.new_password, user.get("sub"))
        shield_service.update_fim_hash(DEV_AUTH_PATH)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


# ── Dev Provider Pool & Smart Auto-Detector ────────────────────────


@app.get("/api/dev/providers")
async def dev_list_providers(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    return {
        "providers": [p.model_dump() for p in router_service.list_dev()],
        "summary": router_service.get_active_summary(),
    }


@app.post("/api/dev/providers/detect")
async def dev_detect_provider(
    req: DetectRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    result = await detect_provider(
        req.raw_input,
        base_url_override=req.base_url_override,
        model_override=req.model_override,
        probe_live=req.probe_live,
    )
    return result.model_dump()


@app.get("/api/dev/providers/scan-local")
async def dev_scan_local(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    runtimes = await scan_local_runtimes()
    return {"runtimes": runtimes}


@app.post("/api/dev/providers")
async def dev_add_provider(
    req: AddProviderRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    if not req.base_url.strip() or not req.model.strip():
        raise HTTPException(status_code=400, detail="Both base_url and model are required.")
    router_service.add_provider(req)
    shield_service.refresh_secret_fingerprints()
    assert world_engine is not None
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {
        "ok": True,
        "providers": [p.model_dump() for p in router_service.list_dev()],
        "summary": router_service.get_active_summary(),
    }


@app.patch("/api/dev/providers/{provider_id}")
async def dev_update_provider(
    provider_id: str,
    req: UpdateProviderRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    updated = router_service.update_provider(provider_id, req)
    if not updated:
        raise HTTPException(status_code=404, detail="Provider not found.")
    shield_service.refresh_secret_fingerprints()
    assert world_engine is not None
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {"ok": True, "providers": [p.model_dump() for p in router_service.list_dev()]}


@app.delete("/api/dev/providers/{provider_id}")
async def dev_delete_provider(
    provider_id: str,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    if not router_service.delete_provider(provider_id):
        raise HTTPException(status_code=404, detail="Provider not found.")
    assert world_engine is not None
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {"ok": True, "providers": [p.model_dump() for p in router_service.list_dev()]}


@app.post("/api/dev/providers/{provider_id}/test")
async def dev_test_provider(
    provider_id: str,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    try:
        res = await router_service.test_provider(provider_id)
        return res
    except KeyError:
        raise HTTPException(status_code=404, detail="Provider not found.")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/dev/providers/{provider_id}/reset")
async def dev_reset_provider(
    provider_id: str,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    p = router_service.reset_provider(provider_id)
    if not p:
        raise HTTPException(status_code=404, detail="Provider not found.")
    assert world_engine is not None
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {"ok": True, "providers": [x.model_dump() for x in router_service.list_dev()]}


@app.post("/api/dev/providers/{provider_id}/simulate-exhaustion")
async def dev_simulate_exhaustion(
    provider_id: str,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    p = router_service.simulate_exhaustion(provider_id)
    if not p:
        raise HTTPException(status_code=404, detail="Provider not found.")
    assert world_engine is not None
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {"ok": True, "providers": [x.model_dump() for x in router_service.list_dev()]}


# ── Dev World & Approvals ──────────────────────────────────────────


@app.post("/api/dev/world/toggle")
async def dev_toggle_world(
    req: ToggleWorldRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    assert world_engine is not None
    if req.running and shield_service.lockdown:
        raise HTTPException(status_code=423, detail=f"Emergency Lockdown active: {shield_service.lockdown_reason}")
    world_engine.running = req.running
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {"ok": True, "running": world_engine.running}


@app.post("/api/dev/world/step")
async def dev_step_world(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    assert world_engine is not None
    return await world_engine.step_once()


@app.patch("/api/dev/world/settings")
async def dev_world_settings(
    req: WorldSettingsUpdate,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    assert world_engine is not None
    if req.auto_sync_seconds is not None:
        gdrive.auto_sync_seconds = max(30, min(3600, req.auto_sync_seconds))
    snap = world_engine.update_settings(req)
    await ws_manager.broadcast({"type": "snapshot", "data": snap})
    return {"ok": True, "snapshot": snap}


@app.post("/api/dev/world/agents")
async def dev_create_agent(
    req: CreateAgentRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    assert world_engine is not None
    agent = await world_engine.add_agent(req)
    return {"ok": True, "agent": agent.model_dump()}


@app.patch("/api/dev/world/agents/{agent_id}")
async def dev_update_agent(
    agent_id: str,
    req: UpdateAgentRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    assert world_engine is not None
    agent = await world_engine.update_agent(agent_id, req)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found.")
    return {"ok": True, "agent": agent.model_dump()}


@app.post("/api/dev/world/scatter")
async def dev_scatter_agents(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    assert world_engine is not None
    return await world_engine.scatter_agents()


@app.delete("/api/dev/world/agents/{agent_id}")
async def dev_delete_agent(
    agent_id: str,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    assert world_engine is not None
    ok = await world_engine.delete_agent(agent_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Agent not found.")
    return {"ok": True}


@app.get("/api/dev/approvals")
async def dev_list_approvals(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    assert world_engine is not None
    return {"approvals": [a.model_dump() for a in reversed(world_engine.approvals)]}


@app.post("/api/dev/approvals/{approval_id}")
async def dev_resolve_approval(
    approval_id: str,
    req: ApprovalActionRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    assert world_engine is not None
    if req.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'reject'.")
    ap = await world_engine.resolve_approval(approval_id, req.action)
    if not ap:
        raise HTTPException(status_code=404, detail="Pending approval not found.")
    return {"ok": True, "approval": ap.model_dump()}


@app.post("/api/dev/world/reset")
async def dev_reset_world(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    assert world_engine is not None
    world_engine.running = False
    world_engine.reset(preserve_rules=False)
    await ws_manager.broadcast({"type": "snapshot", "data": world_engine.get_snapshot()})
    return {"ok": True}


# ── Dev Google Drive Sync ──────────────────────────────────────────


@app.get("/api/dev/gdrive/status")
async def dev_gdrive_status(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    return gdrive.get_status()


@app.post("/api/dev/gdrive/credentials")
async def dev_gdrive_credentials(
    file: UploadFile = File(...),
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    content = await file.read()
    try:
        res = gdrive.save_credentials_json(content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await ws_manager.broadcast({"type": "gdrive", "data": gdrive.get_status()})
    return res


@app.post("/api/dev/gdrive/connect")
async def dev_gdrive_connect(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    try:
        res = await gdrive.start_oauth_flow()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return res


@app.post("/api/dev/gdrive/disconnect")
async def dev_gdrive_disconnect(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    gdrive.disconnect()
    await ws_manager.broadcast({"type": "gdrive", "data": gdrive.get_status()})
    return {"ok": True}


@app.post("/api/dev/gdrive/sync")
async def dev_gdrive_sync(
    req: SyncRequest,
    _: dict[str, Any] = Depends(require_dev),
) -> dict[str, Any]:
    res = await gdrive.sync_now(create_snapshot=req.create_snapshot)
    await ws_manager.broadcast({"type": "gdrive", "data": gdrive.get_status()})
    return res


@app.post("/api/dev/gdrive/restore")
async def dev_gdrive_restore(_: dict[str, Any] = Depends(require_dev)) -> dict[str, Any]:
    res = await gdrive.restore_from_drive()
    assert world_engine is not None
    world_engine.load()
    snap = world_engine.get_snapshot()
    snap["gdrive"] = gdrive.get_status()
    await ws_manager.broadcast({"type": "snapshot", "data": snap})
    return res


# ── Optional Built Frontend SPA Serving ────────────────────────────

FRONTEND_DIST = BASE_DIR / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith(("api/", "ws")):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
