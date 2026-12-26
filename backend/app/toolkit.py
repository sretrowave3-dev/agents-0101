from __future__ import annotations

import asyncio
import html
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

from .config import BASE_DIR, LOGS_DIR, TOOL_LOG_PATH, WORKSPACE_DIR
from .sandbox import SandboxManager
from .security_shield import (
    BLOCKED_SCRIPT_EXTENSIONS,
    WEB_MAX_DOWNLOAD_BYTES,
    SecurityShield,
)

# Shared active shield & sandbox instances (overridden by main.py singletons)
_ACTIVE_SHIELD: SecurityShield | None = None
_ACTIVE_SANDBOX: SandboxManager | None = None


def set_active_shield(shield: SecurityShield) -> None:
    global _ACTIVE_SHIELD
    _ACTIVE_SHIELD = shield


def get_active_shield() -> SecurityShield:
    global _ACTIVE_SHIELD
    if _ACTIVE_SHIELD is None:
        _ACTIVE_SHIELD = SecurityShield()
    return _ACTIVE_SHIELD


def set_active_sandbox(sandbox: SandboxManager) -> None:
    global _ACTIVE_SANDBOX
    _ACTIVE_SANDBOX = sandbox


def get_active_sandbox() -> SandboxManager:
    global _ACTIVE_SANDBOX
    if _ACTIVE_SANDBOX is None:
        _ACTIVE_SANDBOX = SandboxManager()
    return _ACTIVE_SANDBOX


IGNORED_DIRS = {
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".git",
    "target",
    ".next",
    ".vite",
    ".pytest_cache",
}

BLOCKED_FILE_NAMES = {
    ".env",
    ".env.local",
    "credentials.json",
    "gdrive_token.json",
    "providers.json",
    "dev_auth.json",
}

SECRET_ENV_SUBSTRINGS = (
    "KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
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
    "GOOGLE_APPLICATION",
)

EXTRA_TOOL_DIRS = [
    r"C:\msys64\ucrt64\bin",
    r"C:\msys64\mingw64\bin",
    r"C:\Program Files\nodejs",
    r"C:\Program Files\Git\cmd",
    str(Path.home() / ".cargo" / "bin"),
    str(Path.home() / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / "bin"),
]

_VCVARS_CANDIDATES = [
    r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat",
    r"C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat",
    r"C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat",
    r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
    r"C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
]

_MSBUILD_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\MSBuild\Current\Bin\amd64\MSBuild.exe",
    r"C:\Program Files\Microsoft Visual Studio\2022\Community\MSBuild\Current\Bin\amd64\MSBuild.exe",
    r"C:\Program Files\Microsoft Visual Studio\2022\Professional\MSBuild\Current\Bin\amd64\MSBuild.exe",
]


def _find_first_existing(paths: list[str]) -> str:
    for p in paths:
        if Path(p).exists():
            return p
    return ""


def _build_safe_env() -> dict[str, str]:
    clean: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if any(sub in ku for sub in SECRET_ENV_SUBSTRINGS):
            continue
        clean[k] = v

    existing_path = clean.get("PATH", "")
    parts = [p for p in existing_path.split(os.pathsep) if p]
    venv_scripts = str(BASE_DIR / ".venv" / "Scripts")
    for extra in [venv_scripts, *EXTRA_TOOL_DIRS]:
        if Path(extra).exists() and extra not in parts:
            parts.insert(0, extra)
    clean["PATH"] = os.pathsep.join(parts)
    clean["PYTHONUTF8"] = "1"
    clean["NO_COLOR"] = "1"
    clean["CI"] = "1"
    return clean


def _which_with_extras(name: str) -> str:
    env = _build_safe_env()
    return shutil.which(name, path=env.get("PATH")) or ""


def _get_version(cmd: list[str], timeout: float = 4.0) -> str:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_build_safe_env(),
            errors="replace",
        )
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        return out[0][:100] if out else ""
    except Exception:
        return ""


def detect_installed_tools() -> dict[str, Any]:
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    vcvars = _find_first_existing(_VCVARS_CANDIDATES)
    msbuild = _find_first_existing(_MSBUILD_CANDIDATES)

    def _entry(label: str, cmd_name: str, ver_args: list[str] | None = None, path_override: str = "") -> dict[str, Any]:
        p = path_override or _which_with_extras(cmd_name)
        available = bool(p)
        ver = _get_version([p, *ver_args]) if (available and ver_args) else ""
        return {
            "id": label.lower().replace(" ", "_").replace("+", "p").replace("/", "_"),
            "name": label,
            "available": available,
            "path": p,
            "version": ver,
        }

    venv_py = BASE_DIR / ".venv" / "Scripts" / "python.exe"
    tools = [
        _entry("Python", "python", ["--version"], path_override=str(venv_py) if venv_py.exists() else ""),
        _entry("Node.js", "node", ["--version"]),
        _entry("npm / Vite (npx)", "npx", ["--version"]),
        _entry("GCC (C)", "gcc", ["--version"]),
        _entry("G++ (C++)", "g++", ["--version"]),
        _entry("CMake", "cmake", ["--version"]),
        _entry("Visual Studio MSVC (cl)", "cl", None, path_override=vcvars),
        _entry("MSBuild (VS 2022)", "msbuild", None, path_override=msbuild),
        _entry("VS Code", "code", ["--version"]),
        _entry("Git", "git", ["--version"]),
        _entry("Rust (rustc)", "rustc", ["--version"]),
        _entry("Cargo", "cargo", ["--version"]),
        _entry("Java (javac)", "javac", ["-version"]),
        _entry("Clang", "clang", ["--version"]),
        _entry("dotnet", "dotnet", ["--version"]),
    ]
    return {
        "workspace_dir": str(WORKSPACE_DIR),
        "vcvars64_path": vcvars,
        "tools": tools,
        "available_count": sum(1 for t in tools if t["available"]),
        "web_tools": ["web_search", "fetch_url"],
    }


def resolve_workspace_path(rel_path: str) -> Path:
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    raw = (rel_path or ".").strip().replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError("Use paths relative to the agent workspace (no absolute paths).")
    if ".." in raw.split("/"):
        raise ValueError("Path traversal ('..') outside the agent workspace is blocked.")
    target = (WORKSPACE_DIR / raw).resolve()
    root = WORKSPACE_DIR.resolve()
    if target != root and root not in target.parents:
        raise ValueError("Path escapes the agent workspace.")
    if target.name.lower() in BLOCKED_FILE_NAMES:
        raise ValueError(f"Access to sensitive filename '{target.name}' is blocked.")
    return target


def write_workspace_file(rel_path: str, content: str, bypass_scan: bool = False) -> dict[str, Any]:
    shield = get_active_shield()
    if shield.lockdown:
        raise PermissionError(f"Emergency Lockdown is active: {shield.lockdown_reason}")
    target = resolve_workspace_path(rel_path)
    if target.suffix.lower() in BLOCKED_SCRIPT_EXTENSIONS:
        shield.log_event("shield", "critical", "blocked_extension", f"Blocked write of '{rel_path}'", action_taken="blocked")
        raise PermissionError(f"Extension '{target.suffix}' is blocked by Active Security Shield.")
    data = content.encode("utf-8")
    if len(data) > 512_000:
        raise ValueError("File exceeds 500 KB single-write limit.")
    quota = shield.check_workspace_quota(len(data))
    if not quota.get("ok"):
        raise ValueError(quota.get("reason", "Workspace quota exceeded."))

    scan = None
    if not bypass_scan:
        scan = shield.scan_file_content(rel_path, content)
        if scan["blocked"]:
            reasons = "; ".join(f["description"] for f in scan["findings"])
            shield.log_event(
                "shield",
                "critical",
                "malicious_write_blocked",
                f"Blocked dangerous write to '{rel_path}': {reasons}",
                action_taken="blocked",
                metadata={"findings": scan["findings"]},
            )
            if shield.auto_lockdown_on_critical:
                shield.engage_lockdown(f"Critical threat blocked during write to '{rel_path}'", source="shield")
            raise PermissionError(f"Blocked by static security scanner: {reasons}")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8", newline="\n")
    rel = target.relative_to(WORKSPACE_DIR.resolve()).as_posix()
    return {"ok": True, "path": rel, "bytes": len(data), "scan": scan}


def read_workspace_file(rel_path: str, max_chars: int = 8000) -> dict[str, Any]:
    target = resolve_workspace_path(rel_path)
    if not target.is_file():
        raise FileNotFoundError(f"File not found in workspace: {rel_path}")
    text = target.read_text(encoding="utf-8", errors="replace")
    rel = target.relative_to(WORKSPACE_DIR.resolve()).as_posix()
    return {
        "ok": True,
        "path": rel,
        "content": text[:max_chars],
        "truncated": len(text) > max_chars,
        "bytes": target.stat().st_size,
    }


def list_workspace_files(rel_dir: str = ".", max_entries: int = 120) -> dict[str, Any]:
    target = resolve_workspace_path(rel_dir)
    if not target.exists():
        return {"ok": True, "path": rel_dir, "entries": [], "projects": []}
    root = WORKSPACE_DIR.resolve()
    entries: list[dict[str, Any]] = []
    projects: list[dict[str, Any]] = []

    if root.exists():
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name in IGNORED_DIRS:
                continue
            preview_rel = ""
            if (child / "dist" / "index.html").is_file():
                preview_rel = f"{child.name}/dist/index.html"
            elif (child / "index.html").is_file():
                preview_rel = f"{child.name}/index.html"
            projects.append(
                {
                    "name": child.name,
                    "preview_url": f"/api/workspace/preview/{preview_rel}" if preview_rel else "",
                }
            )

    for p in sorted(target.rglob("*")):
        rel_parts = p.relative_to(root).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        if p.is_file():
            entries.append(
                {
                    "path": p.relative_to(root).as_posix(),
                    "size": p.stat().st_size,
                    "ext": p.suffix.lower(),
                }
            )
            if len(entries) >= max_entries:
                break

    return {
        "ok": True,
        "path": target.relative_to(root).as_posix() if target != root else ".",
        "entries": entries,
        "projects": projects,
    }


def is_command_blocked(command: str) -> str | None:
    res = get_active_shield().inspect_command(command)
    if res["decision"] == "block":
        return res["reason"]
    return None


def _is_binary_elf_or_pe(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            head = f.read(4)
        return head[:4] in (b"\x7fELF", b"\x00asm") or head[:2] == b"MZ"
    except Exception:
        return False


def _snapshot_binaries(cwd_path: Path) -> dict[str, str]:
    import hashlib
    out: dict[str, str] = {}
    if not cwd_path.exists():
        return out
    ws_root = WORKSPACE_DIR.resolve()
    for p in cwd_path.rglob("*"):
        if not p.is_file():
            continue
        if any(part in IGNORED_DIRS for part in p.relative_to(ws_root).parts):
            continue
        if _is_binary_elf_or_pe(p):
            try:
                out[p.relative_to(ws_root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
            except Exception:
                pass
    return out


def _extract_source_refs(command: str, cwd_path: Path) -> list[str]:
    ws_root = WORKSPACE_DIR.resolve()
    refs: list[str] = []
    for tok in re.findall(r"[A-Za-z0-9_./\\\-]+\.(?:c|cc|cpp|cxx|rs|go)\b", command, flags=re.I):
        cand = (cwd_path / tok.replace("\\", "/")).resolve()
        if ws_root in cand.parents and cand.is_file():
            rel = cand.relative_to(ws_root).as_posix()
            if rel not in refs:
                refs.append(rel)
    return refs


def _run_command_blocking(command: str, rel_cwd: str = ".", timeout: float = 45.0) -> dict[str, Any]:
    cwd_path = resolve_workspace_path(rel_cwd)
    cwd_path.mkdir(parents=True, exist_ok=True)
    sandbox = get_active_sandbox()
    backend = sandbox.resolve_active_backend()

    if backend == "docker_unavailable":
        return {
            "ok": False,
            "exit_code": -4,
            "stdout": "",
            "stderr": "Sandbox mode is locked to 'docker', but Docker Desktop is not running or 'hotl-sandbox:latest' is not built yet.",
            "duration_ms": 0,
            "cwd": rel_cwd,
            "command": command.strip(),
            "sandbox_backend": "docker_unavailable",
        }

    is_compile_cmd = bool(
        re.search(
            r"(?:^|[\s;&|])(gcc|g\+\+|cc|clang|clang\+\+|cl|rustc|cargo|cmake|make|nmake|msbuild)(?:\.exe)?(?=$|[\s;&|])",
            command,
            flags=re.I,
        )
    )
    before_bins = _snapshot_binaries(cwd_path) if is_compile_cmd else {}

    t0 = time.perf_counter()
    try:
        if backend == "docker":
            docker_args = sandbox.build_docker_args(command.strip(), rel_cwd)
            proc = subprocess.run(
                docker_args,
                shell=False,
                capture_output=True,
                text=True,
                timeout=max(2.0, min(90.0, timeout)),
                errors="replace",
            )
            used_msvc = False
            exec_cmd = " ".join(docker_args)
        else:
            env = _build_safe_env()
            rewritten = sandbox.rewrite_python_to_agent_venv(command.strip())
            wrapped_cmd = rewritten
            lower = rewritten.lower()
            vcvars = _find_first_existing(_VCVARS_CANDIDATES)
            used_msvc = bool(re.match(r"^(cl|msbuild|link|nmake)(\.exe)?(\s|$)", lower))
            if used_msvc and vcvars:
                wrapped_cmd = f'call "{vcvars}" >nul && {wrapped_cmd}'
            proc = subprocess.run(
                wrapped_cmd,
                shell=True,
                cwd=str(cwd_path),
                env=env,
                capture_output=True,
                text=True,
                timeout=max(2.0, min(90.0, timeout)),
                errors="replace",
            )
            exec_cmd = rewritten
        duration_ms = int((time.perf_counter() - t0) * 1000)
        verified_bins: list[str] = []
        unverified_bins: list[dict[str, str]] = []
        if proc.returncode == 0 and is_compile_cmd:
            after_bins = _snapshot_binaries(cwd_path)
            src_refs = _extract_source_refs(command, cwd_path)
            shield = get_active_shield()
            for bin_rel, bin_sha in after_bins.items():
                if before_bins.get(bin_rel) == bin_sha:
                    continue
                rec = shield.record_build_provenance(bin_rel, src_refs, command.strip())
                if rec.get("ok"):
                    verified_bins.append(bin_rel)
                else:
                    unverified_bins.append({"binary": bin_rel, "reason": str(rec.get("error") or "unverified")})
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": (proc.stdout or "")[:6000],
            "stderr": (proc.stderr or "")[:4000],
            "duration_ms": duration_ms,
            "cwd": cwd_path.relative_to(WORKSPACE_DIR.resolve()).as_posix() if cwd_path != WORKSPACE_DIR.resolve() else ".",
            "command": command.strip(),
            "sandbox_backend": backend,
            "used_msvc_env": used_msvc and bool(vcvars if backend != "docker" else False),
            "used_agent_venv": backend == "venv" and sandbox.is_venv_ready() and ("agent_venv" in exec_cmd),
            "verified_binaries": verified_bins,
            "unverified_binaries": unverified_bins,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "exit_code": -1,
            "stdout": "",
            "stderr": f"Command timed out after {int(timeout)}s.",
            "duration_ms": int(timeout * 1000),
            "cwd": rel_cwd,
            "command": command.strip(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "exit_code": -1,
            "stdout": "",
            "stderr": str(exc)[:400],
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "cwd": rel_cwd,
            "command": command.strip(),
        }


async def run_workspace_command(command: str, rel_cwd: str = ".", timeout: float = 45.0, approved: bool = False) -> dict[str, Any]:
    shield = get_active_shield()
    if shield.lockdown:
        return {"ok": False, "exit_code": -2, "stdout": "", "stderr": f"Emergency Lockdown is active: {shield.lockdown_reason}", "blocked": True, "command": command}
    verdict = shield.inspect_command(command, rel_cwd)
    if verdict["decision"] == "block":
        shield.log_event("shield", verdict["severity"], "command_blocked", f"Blocked command `{command[:120]}`", detail=verdict["reason"], action_taken="blocked")
        return {"ok": False, "exit_code": -2, "stdout": "", "stderr": verdict["reason"], "blocked": True, "command": command}
    if verdict["decision"] == "review" and not approved:
        return {"ok": False, "exit_code": -3, "stdout": "", "stderr": verdict["reason"], "needs_review": True, "command": command}
    return await asyncio.to_thread(_run_command_blocking, command, rel_cwd, timeout)


def open_in_vscode(rel_path: str = ".") -> dict[str, Any]:
    shield = get_active_shield()
    if shield.lockdown:
        return {"ok": False, "error": "Emergency Lockdown is active."}
    code_bin = _which_with_extras("code")
    if not code_bin:
        return {"ok": False, "error": "VS Code ('code') CLI not found in PATH."}
    target = resolve_workspace_path(rel_path)
    if not target.is_file():
        target.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([code_bin, str(target)], env=_build_safe_env(), shell=False)
    return {"ok": True, "opened": str(target)}


def _is_public_host(url: str) -> tuple[bool, str]:
    res = get_active_shield().check_web_url(url)
    return bool(res["ok"]), str(res["reason"])


def _strip_html_to_text(raw_html: str) -> str:
    cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
    cleaned = re.sub(r"<!--.*?-->", " ", cleaned, flags=re.S)
    cleaned = re.sub(r"<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln)


async def fetch_url(url: str, max_chars: int = 4500) -> dict[str, Any]:
    shield = get_active_shield()
    chk = shield.check_web_url(url)
    if not chk["ok"]:
        shield.log_event("shield", "high", "web_blocked", f"Blocked URL '{url[:120]}'", detail=chk["reason"], action_taken="blocked")
        return {"ok": False, "url": url, "error": chk["reason"]}
    headers = {"User-Agent": "HeartOfTheLakeAgent/1.0 (+sandboxed read-only research)"}
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            cur_url = url.strip()
            for _ in range(4):
                hop = shield.check_web_url(cur_url)
                if not hop["ok"]:
                    shield.log_event("shield", "high", "web_redirect_blocked", f"Blocked redirect to '{cur_url[:120]}'", detail=hop["reason"], action_taken="blocked")
                    return {"ok": False, "url": cur_url, "error": hop["reason"]}
                resp = await client.get(cur_url, headers=headers)
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    cur_url = httpx.URL(cur_url).join(resp.headers["location"]).__str__()
                    continue
                break
        if resp.status_code != 200:
            return {"ok": False, "url": cur_url, "status_code": resp.status_code, "error": f"HTTP {resp.status_code}"}
        ctype = resp.headers.get("content-type", "").lower()
        if any(bad in ctype for bad in ("octet-stream", "x-msdownload", "x-executable", "zip", "x-dosexec")):
            shield.counters["web_blocked"] += 1
            shield.log_event("shield", "high", "binary_download_blocked", f"Blocked binary download ({ctype}) from {cur_url[:100]}", action_taken="blocked")
            return {"ok": False, "url": cur_url, "error": f"Binary download content-type '{ctype}' is blocked."}
        body = resp.content[:WEB_MAX_DOWNLOAD_BYTES].decode(resp.encoding or "utf-8", errors="replace")
        raw_text = _strip_html_to_text(body) if "html" in ctype else body
        scanned = shield.scan_untrusted_text(raw_text[:max_chars], source_label=cur_url[:120])
        return {
            "ok": True,
            "url": cur_url,
            "status_code": resp.status_code,
            "content_type": ctype,
            "content": scanned["sanitized_text"],
            "injection_detected": scanned["injection_detected"],
            "injection_hits": scanned["hits"],
            "truncated": len(raw_text) > max_chars,
        }
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc)[:300]}


async def web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    shield = get_active_shield()
    if shield.lockdown:
        return {"ok": False, "query": query, "results": [], "error": f"Emergency Lockdown is active: {shield.lockdown_reason}"}
    q = (query or "").strip()
    if not q:
        return {"ok": False, "query": q, "error": "Empty search query."}
    results: list[dict[str, str]] = []
    headers = {"User-Agent": "HeartOfTheLakeAgent/1.0 (+sandboxed read-only research)"}

    # 1. Try DuckDuckGo Lite (never bypass CAPTCHA/anomaly gates)
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            r = await client.get(f"https://lite.duckduckgo.com/lite/?q={quote_plus(q)}", headers=headers)
        if r.status_code == 200 and "anomaly" not in r.text.lower() and "captcha" not in r.text.lower():
            links = re.findall(r'<a[^>]+href="([^"]+)"[^>]*class="result-link"[^>]*>(.*?)</a>', r.text, flags=re.S | re.I)
            snips = re.findall(r'<td[^>]+class="result-snippet"[^>]*>(.*?)</td>', r.text, flags=re.S | re.I)
            for idx, (href, title_html) in enumerate(links[:max_results]):
                title = html.unescape(re.sub(r"<[^>]+>", "", title_html)).strip()
                snippet = html.unescape(re.sub(r"<[^>]+>", "", snips[idx])).strip() if idx < len(snips) else ""
                if href.startswith(("http://", "https://")) and title:
                    results.append({"title": title, "url": href, "snippet": snippet[:280], "source": "duckduckgo"})
    except Exception:
        pass

    # 2. Fallback / supplement via Wikipedia public REST API
    if len(results) < max_results:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                wr = await client.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": q,
                        "format": "json",
                        "srlimit": max(1, max_results - len(results)),
                    },
                    headers=headers,
                )
            if wr.status_code == 200:
                items = wr.json().get("query", {}).get("search", [])
                for it in items:
                    title = str(it.get("title") or "")
                    snippet = html.unescape(re.sub(r"<[^>]+>", "", str(it.get("snippet") or ""))).strip()
                    url = f"https://en.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}"
                    if title:
                        results.append({"title": title, "url": url, "snippet": snippet[:280], "source": "wikipedia"})
        except Exception:
            pass

    if not results:
        return {"ok": False, "query": q, "results": [], "error": "No search results available right now (offline or rate-limited)."}

    # Sanitize every snippet against prompt injection!
    injection_flagged = False
    for r in results:
        sc = shield.scan_untrusted_text(f"{r['title']} {r['snippet']}", source_label=r["url"][:90])
        if sc["injection_detected"]:
            injection_flagged = True
            r["snippet"] = "[Sanitized: suspicious instructions stripped] " + sc["clean_text"][:200]
    return {"ok": True, "query": q, "results": results[:max_results], "injection_detected": injection_flagged}


def append_tool_log(entry: dict[str, Any]) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    record = {"timestamp": time.time(), **entry}
    with TOOL_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_recent_tool_logs(limit: int = 40) -> list[dict[str, Any]]:
    if not TOOL_LOG_PATH.exists():
        return []
    lines = TOOL_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return list(reversed(out))
