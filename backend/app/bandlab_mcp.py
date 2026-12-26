from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from collections import deque
from pathlib import Path
from typing import Any

from .config import BANDLAB_CREDS_PATH, BANDLAB_MCP_DIR, get_env_str
from .security import mask_api_key
from .security_shield import SecurityShield

BANDLAB_RATE_LIMIT_PER_MIN = 10

# Zero-Trust BandLab MCP Tool Classification (deny-by-default!)
BANDLAB_READ_TOOLS = {
    "bandlab_whoami",
    "bandlab_list_songs",
    "bandlab_list_revisions",
    "bandlab_get_mix",
    "bandlab_list_effects",
    "bandlab_capabilities",
}

# bandlab_edit_mix with dryRun=true is safe preview; dryRun=false ALWAYS requires human approval!
BANDLAB_EDIT_TOOL = "bandlab_edit_mix"

# Explicitly hard-blocked: raw HTTP escape hatch bypasses typed safety checks!
BANDLAB_BLOCKED_TOOLS = {"bandlab_raw_request"}


def classify_bandlab_tool(tool_name: str, arguments: dict[str, Any] | None = None) -> str:
    t = (tool_name or "").strip().lower()
    if t in BANDLAB_BLOCKED_TOOLS:
        return "blocked"
    if t in BANDLAB_READ_TOOLS:
        return "tier_a_read"
    if t == BANDLAB_EDIT_TOOL:
        dry_run = True if not arguments else arguments.get("dryRun", True) is not False
        return "tier_a_read" if dry_run else "tier_c_approval"
    return "blocked"


class BandLabMCPClient:
    """
    Isolated stdio JSON-RPC client for `tools/bandlab-mcp` (MIT, BerkantACUN/bandlab-mcp).
    - Writes are OFF by default (BANDLAB_ALLOW_WRITES=false).
    - Even when enabled, `bandlab_edit_mix` with `dryRun=false` ALWAYS waits for human approval.
    - `bandlab_raw_request` is hard-blocked (deny-by-default).
    - Subprocess env is strictly scrubbed: ONLY BandLab creds passed; all AI/Drive/Dev secrets stripped.
    - Credentials stored in gitignored `data/bandlab_creds.json` (masked in all API responses).
    - All responses are sanitized against prompt injection before returning to agents.
    """

    def __init__(self, shield: SecurityShield) -> None:
        self.shield = shield
        self.status: str = "disconnected"  # "disconnected" | "starting" | "connected" | "error"
        self.last_error: str = ""
        self.tools: list[dict[str, Any]] = []
        self.calls_count: int = 0
        self.blocked_count: int = 0
        self._allow_writes: bool = False
        self._refresh_token: str = ""
        self._session_key: str = ""
        self._min_interval_ms: int = 1500
        self._rate_times: deque[float] = deque(maxlen=100)
        self._proc: asyncio.subprocess.Process | None = None
        self._req_id: int = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._stderr_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._load_creds()

    def _entry_js(self) -> Path:
        return BANDLAB_MCP_DIR / "dist" / "index.js"

    def _load_creds(self) -> None:
        if BANDLAB_CREDS_PATH.exists():
            try:
                raw = json.loads(BANDLAB_CREDS_PATH.read_text(encoding="utf-8"))
                self._refresh_token = str(raw.get("refresh_token") or "").strip()
                self._session_key = str(raw.get("session_key") or "").strip()
                self._allow_writes = bool(raw.get("allow_writes", False))
                self._min_interval_ms = max(1200, int(raw.get("min_interval_ms", 1500)))
                return
            except Exception:
                pass
        # Optional fallback from .env if set
        self._refresh_token = get_env_str("BANDLAB_REFRESH_TOKEN")
        self._session_key = get_env_str("BANDLAB_SESSION_KEY")
        self._allow_writes = get_env_str("BANDLAB_ALLOW_WRITES", "false").lower() == "true"

    def _save_creds(self) -> None:
        BANDLAB_CREDS_PATH.parent.mkdir(parents=True, exist_ok=True)
        BANDLAB_CREDS_PATH.write_text(
            json.dumps(
                {
                    "refresh_token": self._refresh_token,
                    "session_key": self._session_key,
                    "allow_writes": self._allow_writes,
                    "min_interval_ms": self._min_interval_ms,
                    "updated_at": time.time(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.shield.refresh_secret_fingerprints()

    def has_credentials(self) -> bool:
        return bool(self._refresh_token or self._session_key)

    def configure(
        self,
        refresh_token: str | None = None,
        session_key: str | None = None,
        allow_writes: bool | None = None,
        clear_tokens: bool = False,
    ) -> dict[str, Any]:
        if clear_tokens:
            self._refresh_token = ""
            self._session_key = ""
        else:
            if refresh_token is not None and refresh_token.strip():
                self._refresh_token = refresh_token.strip()
            if session_key is not None and session_key.strip():
                sk = session_key.strip()
                if sk.lower().startswith("bearer "):
                    sk = sk[7:].strip()
                self._session_key = sk
        if allow_writes is not None:
            self._allow_writes = bool(allow_writes)
        self._save_creds()
        return self.get_status()

    def _scrubbed_env(self) -> dict[str, str]:
        env: dict[str, str] = {
            "PATH": os.environ.get("PATH", ""),
            "USERPROFILE": os.environ.get("USERPROFILE", str(Path.home())),
            "HOME": os.environ.get("HOME", str(Path.home())),
            "APPDATA": os.environ.get("APPDATA", ""),
            "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "BANDLAB_ALLOW_WRITES": "true" if self._allow_writes else "false",
            "BANDLAB_MIN_INTERVAL_MS": str(self._min_interval_ms),
        }
        if self._refresh_token:
            env["BANDLAB_REFRESH_TOKEN"] = self._refresh_token
        elif self._session_key:
            env["BANDLAB_SESSION_KEY"] = self._session_key
        return env

    def inspect_call(self, tool_name: str, arguments: dict[str, Any] | None = None, human_approved: bool = False) -> dict[str, Any]:
        if self.shield.lockdown:
            self.blocked_count += 1
            self.shield.counters["mcp_blocked"] += 1
            self.shield._save_state()
            return {"decision": "block", "severity": "critical", "category": "lockdown", "reason": f"Emergency Lockdown active: {self.shield.lockdown_reason}"}

        tier = classify_bandlab_tool(tool_name, arguments)
        if tier == "blocked":
            self.blocked_count += 1
            self.shield.counters["mcp_blocked"] += 1
            self.shield._save_state()
            return {"decision": "block", "severity": "critical", "category": "bandlab_allowlist", "reason": f"BandLab tool '{tool_name}' is blocked by Zero-Trust policy."}

        # Check args for host secret leaks (never bypassed even on human approval!)
        args_str = json.dumps(arguments or {})
        sec_hit = self.shield.contains_host_secret(args_str)
        if sec_hit:
            self.blocked_count += 1
            self.shield.counters["mcp_blocked"] += 1
            self.shield._save_state()
            return {"decision": "block", "severity": "critical", "category": "secret_leak", "reason": sec_hit}

        # Rate limit check
        now = time.time()
        while self._rate_times and now - self._rate_times[0] > 60.0:
            self._rate_times.popleft()
        if len(self._rate_times) >= BANDLAB_RATE_LIMIT_PER_MIN:
            return {"decision": "block", "severity": "medium", "category": "rate_limit", "reason": f"BandLab rate limit exceeded ({BANDLAB_RATE_LIMIT_PER_MIN}/min)."}

        if tier == "tier_c_approval":
            if not self._allow_writes:
                return {"decision": "block", "severity": "high", "category": "writes_disabled", "reason": "BandLab writes are OFF. Enable 'Allow Writes' in the Tools tab (and approve the edit) to save a new revision."}
            if not human_approved:
                return {"decision": "review", "severity": "medium", "category": "bandlab_edit_approval", "reason": "Saving a new BandLab revision (dryRun=false) requires explicit human approval."}

        return {"decision": "allow", "tier": tier}

    async def start(self) -> dict[str, Any]:
        async with self._lock:
            if self.status == "connected" and self._proc and self._proc.returncode is None:
                return {"ok": True, "status": self.status, "tools_count": len(self.tools)}
            if not self._entry_js().is_file():
                self.status = "error"
                self.last_error = f"bandlab-mcp not built at {self._entry_js()}"
                return {"ok": False, "error": self.last_error}
            if not self.has_credentials():
                self.status = "error"
                self.last_error = "Add BANDLAB_REFRESH_TOKEN (recommended) or BANDLAB_SESSION_KEY in the Tools tab first."
                return {"ok": False, "error": self.last_error}
            node_bin = shutil.which("node")
            if not node_bin:
                self.status = "error"
                self.last_error = "Node.js not found in PATH."
                return {"ok": False, "error": self.last_error}

            await self._stop_unlocked()
            self.status = "starting"
            self.last_error = ""
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    node_bin,
                    str(self._entry_js()),
                    cwd=str(BANDLAB_MCP_DIR),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=self._scrubbed_env(),
                    limit=4 * 1024 * 1024,
                )
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
                return {"ok": False, "error": self.last_error}

            self._reader_task = asyncio.create_task(self._read_stdout())
            self._stderr_task = asyncio.create_task(self._read_stderr())

            try:
                await self._rpc(
                    "initialize",
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "HeartOfTheLake-Music", "version": "1.0.0"},
                    },
                    timeout=20.0,
                )
                await self._notify("notifications/initialized", {})
                tools_resp = await self._rpc("tools/list", {}, timeout=15.0)
                raw_tools = tools_resp.get("tools") or []
                self.tools = [
                    {
                        "name": str(t.get("name") or ""),
                        "description": str(t.get("description") or "")[:180],
                        "tier": classify_bandlab_tool(str(t.get("name") or "")),
                    }
                    for t in raw_tools
                    if isinstance(t, dict)
                ]
                self.status = "connected"
                self.shield.log_event(
                    "shield",
                    "info",
                    "bandlab_mcp",
                    f"BandLab MCP connected via stdio ({len(self.tools)} tools, writes={'ON' if self._allow_writes else 'OFF'}, raw_request BLOCKED).",
                    action_taken="connected",
                )
                return {"ok": True, "status": self.status, "tools_count": len(self.tools)}
            except Exception as exc:
                tail = " | ".join(list(self._stderr_tail)[-4:])
                self.last_error = f"{exc}" + (f" ({tail})" if tail else "")
                self.status = "error"
                await self._stop_unlocked()
                return {"ok": False, "error": self.last_error}

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            await self._stop_unlocked()
            self.status = "disconnected"
            self.tools = []
            return {"ok": True, "status": self.status}

    async def _stop_unlocked(self) -> None:
        for task in (self._reader_task, self._stderr_task):
            if task:
                task.cancel()
        self._reader_task = None
        self._stderr_task = None
        for fut in self._pending.values():
            if not fut.done():
                fut.cancel()
        self._pending.clear()
        if self._proc:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except Exception:
                pass
            if self._proc.returncode is None:
                try:
                    self._proc.terminate()
                    await asyncio.wait_for(self._proc.wait(), timeout=5.0)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
            try:
                tr = getattr(self._proc, "_transport", None)
                if tr:
                    tr.close()
            except Exception:
                pass
        self._proc = None

    async def _read_stdout(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except Exception:
                    continue
                mid = msg.get("id")
                if isinstance(mid, int) and mid in self._pending:
                    fut = self._pending.pop(mid)
                    if not fut.done():
                        fut.set_result(msg)
        except asyncio.CancelledError:
            pass

    async def _read_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        try:
            while True:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                txt = line.decode("utf-8", errors="replace").strip()
                if txt:
                    self._stderr_tail.append(txt[:240])
        except asyncio.CancelledError:
            pass

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            return
        self._proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n").encode("utf-8"))
        await self._proc.stdin.drain()

    async def _rpc(self, method: str, params: dict[str, Any], timeout: float = 25.0) -> dict[str, Any]:
        if not self._proc or not self._proc.stdin:
            raise RuntimeError("BandLab MCP process is not running.")
        self._req_id += 1
        rid = self._req_id
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        self._proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n").encode("utf-8"))
        await self._proc.stdin.drain()
        msg = await asyncio.wait_for(fut, timeout=timeout)
        if "error" in msg and msg["error"]:
            raise RuntimeError(f"BandLab MCP error: {msg['error']}")
        return msg.get("result") or {}

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        agent_name: str = "agent",
        human_approved: bool = False,
    ) -> dict[str, Any]:
        args = dict(arguments or {})
        gate = self.inspect_call(tool_name, args, human_approved=human_approved)
        if gate["decision"] == "block":
            self.shield.log_event("shield", gate["severity"], gate["category"], f"Blocked BandLab {tool_name} ({agent_name}): {gate['reason']}", agent_name=agent_name, action_taken="blocked")
            if gate["category"] == "secret_leak" and self.shield.auto_lockdown_on_critical:
                self.shield.engage_lockdown(f"BandLab secret leak attempt from {agent_name}", source="shield")
            return {"ok": False, "blocked": True, "error": gate["reason"]}
        if gate["decision"] == "review":
            return {"ok": False, "needs_approval": True, "category": gate["category"], "reason": gate["reason"]}

        if self.status != "connected" or not self._proc or self._proc.returncode is not None:
            return {"ok": False, "error": "BandLab MCP is not connected. Add credentials and click Connect in the Tools tab."}

        self._rate_times.append(time.time())
        self.calls_count += 1
        try:
            res = await self._rpc("tools/call", {"name": tool_name, "arguments": args}, timeout=35.0)
        except Exception as exc:
            return {"ok": False, "error": f"BandLab MCP call failed: {exc}"}

        chunks = [str(it.get("text") or "") for it in (res.get("content") or []) if isinstance(it, dict) and it.get("type") == "text"]
        raw_text = "\n".join(chunks)[:7000]
        scanned = self.shield.scan_untrusted_text(raw_text, source_label=f"bandlab:{tool_name}")
        is_err = bool(res.get("isError", False))
        self.shield.log_event(
            "shield",
            "high" if scanned["injection_detected"] else "info",
            "bandlab_call",
            f"BandLab {tool_name} by {agent_name}" + (" [prompt injection stripped]" if scanned["injection_detected"] else ""),
            agent_name=agent_name,
            action_taken="sanitized" if scanned["injection_detected"] else "allowed",
        )
        return {
            "ok": not is_err,
            "tool": tool_name,
            "content": scanned["sanitized_text"],
            "injection_detected": scanned["injection_detected"],
        }

    def get_status(self) -> dict[str, Any]:
        return {
            "installed": self._entry_js().is_file(),
            "has_credentials": self.has_credentials(),
            "refresh_token_masked": mask_api_key(self._refresh_token),
            "session_key_masked": mask_api_key(self._session_key),
            "allow_writes": self._allow_writes,
            "min_interval_ms": self._min_interval_ms,
            "status": self.status,
            "last_error": self.last_error,
            "tools_count": len(self.tools),
            "tools": self.tools,
            "calls_count": self.calls_count,
            "blocked_count": self.blocked_count,
            "rate_limit_per_min": BANDLAB_RATE_LIMIT_PER_MIN,
        }
