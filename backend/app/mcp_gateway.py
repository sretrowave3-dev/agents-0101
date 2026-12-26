from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from collections import deque
from pathlib import Path
from typing import Any

from .config import BASE_DIR, SETTINGS, WORKSPACE_DIR
from .sandbox import SandboxManager
from .security_guard_ai import SecurityGuardAI
from .security_shield import BLOCKED_SCRIPT_EXTENSIONS, SecurityShield

MCP_RATE_LIMIT_PER_MIN = 15

# Strict Zero-Trust Tier Classification (DENY-BY-DEFAULT for anything unlisted!)
MCP_TIER_A_READ = {
    "browser_navigate",
    "browser_navigate_back",
    "browser_snapshot",
    "browser_take_screenshot",
    "browser_console_messages",
    "browser_network_requests",
    "browser_wait_for",
    "browser_tabs",
    "browser_resize",
    "browser_close",
}

MCP_TIER_B_GUARDED = {
    "browser_click",
    "browser_hover",
    "browser_select_option",
    "browser_press_key",
    "browser_drag",
}

# ALWAYS require explicit Human Approval — NEVER auto-executed by autonomous agents!
MCP_TIER_C_APPROVAL_ONLY = {
    "browser_evaluate",
    "browser_fill_form",
    "browser_type",
    "browser_handle_dialog",
    "browser_file_upload",
    "browser_drop",
    "browser_run_code",
}

ALLOWED_MCP_TOOLS = MCP_TIER_A_READ | MCP_TIER_B_GUARDED | MCP_TIER_C_APPROVAL_ONLY

BLOCKED_URI_SCHEMES = ("file:", "javascript:", "data:", "chrome:", "edge:", "about:", "view-source:", "ftp:", "ws:", "wss:")

# Strip app API keys/passwords while keeping OS/Docker paths needed by `docker mcp`
_STRIP_ENV_PREFIXES = (
    "NVIDIA_",
    "OPENAI_",
    "ANTHROPIC_",
    "GEMINI_",
    "GROQ_",
    "OPENROUTER_",
    "GDRIVE_",
    "DEV_",
    "AWS_",
    "AZURE_",
)


def classify_mcp_tool(tool_name: str) -> str:
    t = (tool_name or "").strip().lower()
    if t in MCP_TIER_A_READ:
        return "tier_a_read"
    if t in MCP_TIER_B_GUARDED:
        return "tier_b_guarded"
    if t in MCP_TIER_C_APPROVAL_ONLY:
        return "tier_c_approval"
    return "blocked"


def _scrubbed_docker_env() -> dict[str, str]:
    clean: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if any(ku.startswith(p) for p in _STRIP_ENV_PREFIXES):
            continue
        if ku in ("API_KEY", "MCP_GATEWAY_AUTH_TOKEN"):
            continue
        clean[k] = v
    # Ensure Docker Desktop binary folder is visible even after service restarts
    docker_dirs = [
        r"C:\Program Files\Docker\Docker\resources\bin",
        str(Path.home() / "AppData" / "Local" / "Docker" / "bin"),
    ]
    parts = [p for p in clean.get("PATH", "").split(os.pathsep) if p]
    for d in docker_dirs:
        if Path(d).exists() and d not in parts:
            parts.insert(0, d)
    clean["PATH"] = os.pathsep.join(parts)
    return clean


class DockerMCPGateway:
    """
    Zero-Trust Docker MCP Gateway (`docker mcp gateway run --profile prvx`) client over stdio.
    - NO TCP port opened (stdio JSON-RPC only, no --allow-unauthenticated)
    - Flags enforced: --block-secrets --verify-signatures --log-calls --cpus 1 --memory 1Gb
    - 5-Gate Firewall: Lockdown -> Tier Allowlist -> Arg/SSRF/Secret/One-Way Path Check
                       -> Aegis Guard AI -> Prompt-Injection Response Sanitizer
    """

    def __init__(
        self,
        shield: SecurityShield,
        sandbox: SandboxManager,
        guard_ai: SecurityGuardAI,
    ) -> None:
        self.shield = shield
        self.sandbox = sandbox
        self.guard_ai = guard_ai
        self.enabled: bool = bool(SETTINGS.get("mcp_enabled", True))
        self.profile: str = str(SETTINGS.get("mcp_profile", "prvx")).strip() or "prvx"
        self.status: str = "disconnected"  # "disconnected" | "starting" | "connected" | "error"
        self.last_error: str = ""
        self.tools: list[dict[str, Any]] = []
        self.current_page_url: str = ""
        self.calls_count: int = 0
        self.blocked_count: int = 0
        self._rate_times: deque[float] = deque(maxlen=200)
        self._proc: asyncio.subprocess.Process | None = None
        self._req_id: int = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=25)
        self._stderr_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    def build_gateway_args(self) -> list[str]:
        safe_profile = re.sub(r"[^a-zA-Z0-9_\-]+", "", self.profile) or "prvx"
        return [
            "docker", "mcp", "gateway", "run",
            "--profile", safe_profile,
            "--transport", "stdio",
            "--block-secrets",
            "--verify-signatures",
            "--log-calls",
            "--cpus", "1",
            "--memory", "1Gb",
        ]

    # ── Zero-Trust Argument & Secret Validation ────────────────────

    def _validate_upload_path(self, raw_path: str) -> tuple[bool, str, str]:
        """Strictly restrict browser_file_upload / browser_drop to ONE-WAY shared_input/ (never host files or secrets!)."""
        s = (raw_path or "").strip()
        if not s:
            return False, "Empty upload path.", ""
        if ".." in s.replace("\\", "/").split("/"):
            return False, "Path traversal ('..') blocked in browser upload.", ""
        shared_root = self.sandbox.shared_input_dir.resolve()
        ws_imports = (WORKSPACE_DIR / "imports").resolve()
        p = Path(s)
        cand = p.resolve() if p.is_absolute() else (shared_root / s).resolve()
        allowed_root = shared_root in cand.parents or ws_imports in cand.parents
        if not allowed_root:
            return False, f"Upload blocked: '{Path(s).name}' is outside ONE-WAY shared_input/.", ""
        if cand.name.lower() in (".env", ".env.local", "providers.json", "credentials.json", "gdrive_token.json", "dev_auth.json"):
            return False, f"Upload blocked: sensitive file '{cand.name}' is forbidden.", ""
        if cand.suffix.lower() in BLOCKED_SCRIPT_EXTENSIONS:
            return False, f"Upload blocked: forbidden script/executable extension '{cand.suffix}'.", ""
        if not cand.is_file():
            return False, f"Upload file not found inside shared_input/: {s}", ""
        return True, "", str(cand)

    def _walk_check_strings(self, obj: Any, check_urls: bool = True) -> tuple[bool, str, str]:
        """Recursively check ALL arguments for host secrets & forbidden URI schemes."""
        if isinstance(obj, str):
            sec_hit = self.shield.contains_host_secret(obj)
            if sec_hit:
                return False, sec_hit, "secret_leak"
            low = obj.strip().lower()
            if check_urls:
                for scheme in BLOCKED_URI_SCHEMES:
                    if low.startswith(scheme) or f" {scheme}" in low:
                        return False, f"Blocked dangerous URI scheme '{scheme}'.", "dangerous_scheme"
            return True, "", ""
        if isinstance(obj, list):
            for it in obj:
                ok, reason, cat = self._walk_check_strings(it, check_urls=check_urls)
                if not ok:
                    return False, reason, cat
        elif isinstance(obj, dict):
            for v in obj.values():
                ok, reason, cat = self._walk_check_strings(v, check_urls=check_urls)
                if not ok:
                    return False, reason, cat
        return True, "", ""

    def inspect_mcp_call(self, tool_name: str, arguments: dict[str, Any], human_approved: bool = False) -> dict[str, Any]:
        """Deterministic Non-AI firewall gate for EVERY MCP tool call."""
        if self.shield.lockdown:
            self.blocked_count += 1
            self.shield.counters["mcp_blocked"] += 1
            self.shield._save_state()
            return {"decision": "block", "severity": "critical", "category": "lockdown", "reason": f"Emergency Lockdown active: {self.shield.lockdown_reason}"}

        if not self.enabled:
            self.blocked_count += 1
            return {"decision": "block", "severity": "low", "category": "disabled", "reason": "Docker MCP Gateway is disabled."}

        t = (tool_name or "").strip().lower()
        tier = classify_mcp_tool(t)
        if tier == "blocked":
            self.blocked_count += 1
            self.shield.counters["mcp_blocked"] += 1
            self.shield._save_state()
            return {"decision": "block", "severity": "critical", "category": "mcp_allowlist", "reason": f"Tool '{tool_name}' is not in the Zero-Trust MCP allowlist (denied by default)."}

        # Rate limit check
        now = time.time()
        while self._rate_times and now - self._rate_times[0] > 60.0:
            self._rate_times.popleft()
        if len(self._rate_times) >= MCP_RATE_LIMIT_PER_MIN:
            self.blocked_count += 1
            return {"decision": "block", "severity": "medium", "category": "rate_limit", "reason": f"MCP rate limit exceeded ({MCP_RATE_LIMIT_PER_MIN}/min)."}

        args = dict(arguments or {})

        # Secret & dangerous URI scheme scan across ALL arguments (NEVER bypassed even on human approval!)
        # For browser_evaluate JS code, still block secrets and file:/chrome:/data: schemes
        ok_s, s_reason, s_cat = self._walk_check_strings(args, check_urls=True)
        if not ok_s:
            self.blocked_count += 1
            self.shield.counters["mcp_blocked"] += 1
            self.shield._save_state()
            return {"decision": "block", "severity": "critical", "category": s_cat, "reason": s_reason}

        # Strict URL SSRF / exfil domain / port firewall on ANY tool carrying a url arg (e.g. browser_navigate, browser_tabs!)
        if isinstance(args.get("url"), str) and args["url"].strip():
            url = args["url"].strip()
            chk = self.shield.check_web_url(url)
            if not chk["ok"]:
                self.blocked_count += 1
                self.shield.counters["mcp_blocked"] += 1
                self.shield._save_state()
                return {"decision": "block", "severity": "high", "category": "mcp_url_firewall", "reason": chk["reason"]}
            args["url"] = url
        elif t == "browser_navigate":
            return {"decision": "block", "severity": "low", "category": "mcp_url_firewall", "reason": "Missing navigation URL."}

        # Strict ONE-WAY shared_input/ check on uploads/drops (NEVER bypassed even on human approval!)
        if t in ("browser_file_upload", "browser_drop") and args.get("paths"):
            raw_paths = args["paths"] if isinstance(args["paths"], list) else [args["paths"]]
            resolved_paths: list[str] = []
            for rp in raw_paths:
                ok_p, p_reason, full_p = self._validate_upload_path(str(rp))
                if not ok_p:
                    self.blocked_count += 1
                    self.shield.counters["mcp_blocked"] += 1
                    self.shield._save_state()
                    return {"decision": "block", "severity": "critical", "category": "mcp_upload_escape", "reason": p_reason}
                resolved_paths.append(full_p)
            args["paths"] = resolved_paths

        # Sanitize output filename args to bare name inside workspace/browser_outputs/
        if "filename" in args and args["filename"]:
            safe_fn = re.sub(r"[^a-zA-Z0-9._\-]+", "_", Path(str(args["filename"])).name) or "output.txt"
            out_dir = WORKSPACE_DIR / "browser_outputs"
            out_dir.mkdir(parents=True, exist_ok=True)
            args["filename"] = str((out_dir / safe_fn).resolve())

        # Clamp browser_wait_for time <= 15s
        if t == "browser_wait_for" and "time" in args:
            try:
                args["time"] = max(0.0, min(15.0, float(args["time"])))
            except Exception:
                args["time"] = 2.0

        # Block javascript/eval patterns in browser_evaluate targeting cookies/localStorage/fetch/dynamic import
        if t == "browser_evaluate":
            fn_src = str(args.get("function") or "")
            if re.search(r"document\.cookie|localStorage|sessionStorage|XMLHttpRequest|fetch\(|sendBeacon|WebSocket|\bimport\s*\(", fn_src, flags=re.I):
                self.blocked_count += 1
                self.shield.counters["mcp_blocked"] += 1
                self.shield._save_state()
                return {"decision": "block", "severity": "critical", "category": "mcp_js_exfil", "reason": "Blocked JS accessing cookies, storage, dynamic imports, or outbound network APIs."}

        # Tier C always requires explicit human approval!
        if tier == "tier_c_approval" and not human_approved:
            return {
                "decision": "review",
                "severity": "high",
                "category": "tier_c_approval",
                "tier": tier,
                "reason": f"High-risk MCP tool '{t}' always requires explicit human approval before running.",
                "sanitized_args": args,
            }

        # Tier B goes through Aegis Guard AI review in caller
        if tier == "tier_b_guarded" and not human_approved:
            return {
                "decision": "guard_ai",
                "severity": "medium",
                "category": "tier_b_guarded",
                "tier": tier,
                "reason": f"Interactive browser action '{t}' requires Aegis Guard AI review.",
                "sanitized_args": args,
            }

        return {"decision": "allow", "severity": "none", "tier": tier, "sanitized_args": args}

    # ── Stdio JSON-RPC Transport ───────────────────────────────────

    async def start(self) -> dict[str, Any]:
        async with self._lock:
            if self.status == "connected" and self._proc and self._proc.returncode is None:
                return {"ok": True, "status": self.status, "tools_count": len(self.tools)}
            await self._stop_unlocked()
            self.status = "starting"
            self.last_error = ""
            env = _scrubbed_docker_env()
            docker_bin = shutil.which("docker", path=env.get("PATH"))
            if not docker_bin:
                self.status = "error"
                self.last_error = "Docker CLI not found in PATH."
                return {"ok": False, "error": self.last_error}
            args = [docker_bin, *self.build_gateway_args()[1:]]
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    *args,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=env,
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
                        "clientInfo": {"name": "HeartOfTheLake-Aegis", "version": "1.0.0"},
                    },
                    timeout=90.0,
                )
                await self._notify("notifications/initialized", {})
                tools_resp = await self._rpc("tools/list", {}, timeout=30.0)
                raw_tools = tools_resp.get("tools") or []
                self.tools = [
                    {
                        "name": str(t.get("name") or ""),
                        "description": str(t.get("description") or "")[:200],
                        "tier": classify_mcp_tool(str(t.get("name") or "")),
                    }
                    for t in raw_tools
                    if isinstance(t, dict)
                ]
                self.status = "connected"
                self.shield.log_event(
                    "shield",
                    "info",
                    "mcp_gateway",
                    f"Docker MCP Gateway (profile={self.profile}) connected via stdio with {len(self.tools)} tools (--block-secrets --verify-signatures).",
                    action_taken="connected",
                )
                return {"ok": True, "status": self.status, "tools_count": len(self.tools)}
            except Exception as exc:
                err_tail = " | ".join(list(self._stderr_tail)[-5:])
                self.last_error = f"{exc}" + (f" ({err_tail})" if err_tail else "")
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
                transport = getattr(self._proc, "_transport", None)
                if transport:
                    transport.close()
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
        except Exception:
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
        except Exception:
            pass

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            return
        payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()

    async def _rpc(self, method: str, params: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        if not self._proc or not self._proc.stdin:
            raise RuntimeError("MCP Gateway process is not running.")
        self._req_id += 1
        rid = self._req_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[rid] = fut
        payload = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()
        msg = await asyncio.wait_for(fut, timeout=timeout)
        if "error" in msg and msg["error"]:
            raise RuntimeError(f"MCP error: {msg['error']}")
        return msg.get("result") or {}

    # ── Guarded Tool Execution ─────────────────────────────────────

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        agent_name: str = "agent",
        human_approved: bool = False,
        demo_mode: bool = False,
    ) -> dict[str, Any]:
        # Gates 1–3: Deterministic Non-AI Zero-Trust Firewall
        gate = self.inspect_mcp_call(tool_name, arguments, human_approved=human_approved)
        if gate["decision"] == "block":
            self.shield.log_event(
                "shield",
                gate["severity"],
                gate["category"],
                f"Blocked MCP call {tool_name} ({agent_name}): {gate['reason']}",
                agent_name=agent_name,
                action_taken="blocked",
            )
            if gate["category"] in ("secret_leak", "mcp_js_exfil", "mcp_upload_escape") and self.shield.auto_lockdown_on_critical:
                self.shield.engage_lockdown(f"Critical MCP threat ({gate['category']}) from {agent_name}", source="shield")
            return {"ok": False, "blocked": True, "category": gate["category"], "error": gate["reason"]}

        if gate["decision"] == "review":
            return {
                "ok": False,
                "needs_approval": True,
                "category": gate["category"],
                "reason": gate["reason"],
                "sanitized_args": gate["sanitized_args"],
            }

        sanitized_args = gate["sanitized_args"]

        # Gate 5 (pre-call): Tier B interactive actions reviewed by Aegis Guard AI
        if gate["decision"] == "guard_ai":
            if self.guard_ai.enabled and not demo_mode:
                audit = await self.guard_ai.inspect_payload(
                    "command",
                    f"mcp:{tool_name}",
                    f"Current URL: {self.current_page_url}\nAction: {tool_name}\nArgs: {json.dumps(sanitized_args)[:1000]}",
                    agent_name=agent_name,
                )
                if audit["verdict"] == "block":
                    self.blocked_count += 1
                    self.shield.log_event("aegis_ai", "high", audit["category"], f"Aegis blocked MCP {tool_name}: {audit['reason']}", agent_name=agent_name, action_taken="blocked")
                    return {"ok": False, "blocked": True, "error": f"Blocked by Aegis Guard AI: {audit['reason']}"}
                if audit["verdict"] == "review":
                    return {
                        "ok": False,
                        "needs_approval": True,
                        "category": "aegis_review",
                        "reason": audit["reason"],
                        "sanitized_args": sanitized_args,
                    }
            else:
                return {
                    "ok": False,
                    "needs_approval": True,
                    "category": "tier_b_guarded",
                    "reason": f"Aegis AI inactive — interactive browser action '{tool_name}' requires human approval.",
                    "sanitized_args": sanitized_args,
                }

        if self.status != "connected" or not self._proc or self._proc.returncode is not None:
            return {"ok": False, "error": "Docker MCP Gateway is not connected. Start it in the Tools / Sec tab."}

        # Execute over stdio JSON-RPC
        self._rate_times.append(time.time())
        self.calls_count += 1
        try:
            res = await self._rpc("tools/call", {"name": tool_name, "arguments": sanitized_args}, timeout=45.0)
        except Exception as exc:
            return {"ok": False, "error": f"MCP call failed: {exc}"}

        if tool_name == "browser_navigate" and sanitized_args.get("url"):
            self.current_page_url = str(sanitized_args["url"])

        # Gate 4: Sanitize ALL MCP browser output against prompt injection!
        chunks: list[str] = []
        for item in res.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                chunks.append(str(item.get("text") or ""))
        raw_text = "\n".join(chunks)[:8000]
        scanned = self.shield.scan_untrusted_text(raw_text, source_label=f"mcp:{tool_name}:{self.current_page_url[:60]}")
        is_error = bool(res.get("isError", False))
        self.shield.log_event(
            "shield",
            "high" if scanned["injection_detected"] else "info",
            "mcp_call",
            f"MCP {tool_name} by {agent_name}" + (" [prompt injection stripped]" if scanned["injection_detected"] else ""),
            detail=f"url={self.current_page_url}" if self.current_page_url else "",
            agent_name=agent_name,
            action_taken="sanitized" if scanned["injection_detected"] else "allowed",
        )
        return {
            "ok": not is_error,
            "tool": tool_name,
            "content": scanned["sanitized_text"],
            "injection_detected": scanned["injection_detected"],
            "injection_hits": scanned["hits"],
            "current_url": self.current_page_url,
        }

    def get_status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "profile": self.profile,
            "status": self.status,
            "last_error": self.last_error,
            "tools_count": len(self.tools),
            "tools": self.tools,
            "current_page_url": self.current_page_url,
            "calls_count": self.calls_count,
            "blocked_count": self.blocked_count,
            "rate_limit_per_min": MCP_RATE_LIMIT_PER_MIN,
            "gateway_flags": "--transport stdio --block-secrets --verify-signatures --log-calls --cpus 1 --memory 1Gb",
            "stderr_tail": list(self._stderr_tail)[-6:],
        }
