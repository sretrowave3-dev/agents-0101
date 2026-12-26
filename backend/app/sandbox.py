from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .config import (
    AGENT_VENV_DIR,
    SANDBOX_CONFIG_PATH,
    SETTINGS,
    SHARED_INPUT_DIR,
    WORKSPACE_DIR,
)

MAX_SHARED_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB per one-way copied file


class SandboxManager:
    """
    Manages two isolation layers with ONE-WAY (Host -> Agent) read-only local file access:
      1. Hardened Docker container (`hotl-sandbox:latest`) when Docker Desktop is available:
           - /workspace:rw   (isolated project folder ONLY)
           - /input:ro       (ONE-WAY read-only mount of shared_input)
           - --network none, --read-only, --cap-drop ALL, --security-opt no-new-privileges,
             --pids-limit 128, --memory 1g, --cpus 1.0, non-root user 1000:1000
      2. Isolated Python Virtual Env (`data/agent_venv/`) fallback when Docker is not running:
           - Completely separate from backend `.venv` and system site-packages (`python -I`)
           - One-way read/copy bridge from `shared_input/` -> `workspace/imports/` (never writes back!)
    """

    def __init__(self) -> None:
        self.execution_mode: str = SETTINGS["sandbox_mode"] if SETTINGS["sandbox_mode"] in ("auto", "docker", "venv") else "auto"
        self.docker_image: str = SETTINGS["docker_image"] or "hotl-sandbox:latest"
        self.docker_network_enabled: bool = False  # Always False by default (--network none)
        self.shared_input_dir: Path = self._init_shared_dir()
        self._load_config()
        WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        self.shared_input_dir.mkdir(parents=True, exist_ok=True)

    def _init_shared_dir(self) -> Path:
        raw = SETTINGS.get("shared_input_dir", "").strip()
        if raw:
            p = Path(raw).expanduser().resolve()
            if p.exists() and p.is_dir():
                return p
        return SHARED_INPUT_DIR.resolve()

    def _load_config(self) -> None:
        if SANDBOX_CONFIG_PATH.exists():
            try:
                raw = json.loads(SANDBOX_CONFIG_PATH.read_text(encoding="utf-8"))
                mode = str(raw.get("execution_mode", self.execution_mode))
                if mode in ("auto", "docker", "venv"):
                    self.execution_mode = mode
                if raw.get("docker_image"):
                    self.docker_image = str(raw["docker_image"])
                if isinstance(raw.get("docker_network_enabled"), bool):
                    self.docker_network_enabled = raw["docker_network_enabled"]
                if raw.get("shared_input_dir"):
                    cand = Path(str(raw["shared_input_dir"])).expanduser().resolve()
                    if cand.exists() and cand.is_dir():
                        self.shared_input_dir = cand
            except Exception:
                pass

    def _save_config(self) -> None:
        SANDBOX_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        SANDBOX_CONFIG_PATH.write_text(
            json.dumps(
                {
                    "execution_mode": self.execution_mode,
                    "docker_image": self.docker_image,
                    "docker_network_enabled": self.docker_network_enabled,
                    "shared_input_dir": str(self.shared_input_dir),
                    "updated_at": time.time(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def update_settings(
        self,
        execution_mode: str | None = None,
        shared_input_dir: str | None = None,
        docker_network_enabled: bool | None = None,
    ) -> dict[str, Any]:
        if execution_mode in ("auto", "docker", "venv"):
            self.execution_mode = execution_mode
        if shared_input_dir is not None:
            raw = shared_input_dir.strip()
            if not raw:
                self.shared_input_dir = SHARED_INPUT_DIR.resolve()
            else:
                cand = Path(raw).expanduser().resolve()
                # Safety guard: never mount drive roots, Windows, User root, or this app's secrets/.env folder!
                low = str(cand).lower()
                forbidden = (
                    len(cand.parts) <= 1,
                    "\\windows" in low or low.startswith("c:\\program files"),
                    low.endswith("\\secrets"),
                    "\\data\\providers" in low,
                    (cand / ".env").is_file() and cand == Path(__file__).resolve().parents[2],
                )
                if any(forbidden):
                    raise ValueError("Refusing to mount a system root or app secrets directory as shared_input.")
                if not cand.exists() or not cand.is_dir():
                    raise ValueError(f"Directory does not exist: {cand}")
                self.shared_input_dir = cand
        if docker_network_enabled is not None:
            self.docker_network_enabled = docker_network_enabled
        self.shared_input_dir.mkdir(parents=True, exist_ok=True)
        self._save_config()
        return self.get_status()

    # ── Isolated Agent Python Virtual Environment ──────────────────

    def agent_venv_python(self) -> Path:
        win = AGENT_VENV_DIR / "Scripts" / "python.exe"
        nix = AGENT_VENV_DIR / "bin" / "python"
        return win if win.exists() else nix

    def is_venv_ready(self) -> bool:
        return self.agent_venv_python().is_file()

    def ensure_agent_venv(self, recreate: bool = False) -> dict[str, Any]:
        if recreate and AGENT_VENV_DIR.exists():
            shutil.rmtree(AGENT_VENV_DIR, ignore_errors=True)
        if not self.is_venv_ready():
            AGENT_VENV_DIR.parent.mkdir(parents=True, exist_ok=True)
            # Use system/base Python (completely isolated, --system-site-packages OFF)
            proc = subprocess.run(
                [sys.executable, "-m", "venv", "--clear", str(AGENT_VENV_DIR)],
                capture_output=True,
                text=True,
                timeout=120,
                errors="replace",
            )
            if proc.returncode != 0:
                return {"ok": False, "error": (proc.stderr or proc.stdout or "venv creation failed")[:300]}
        py = self.agent_venv_python()
        ver = ""
        try:
            vp = subprocess.run([str(py), "-I", "--version"], capture_output=True, text=True, timeout=5)
            ver = (vp.stdout or vp.stderr or "").strip()
        except Exception:
            pass
        return {"ok": True, "venv_path": str(AGENT_VENV_DIR), "python": str(py), "version": ver}

    def rewrite_python_to_agent_venv(self, command: str) -> str:
        """Rewrite leading python/python3/py tokens to isolated data/agent_venv python -I."""
        if not self.is_venv_ready():
            return command
        py_exe = str(self.agent_venv_python())
        # Replace python command at start of each chained segment
        segments = re.split(r"(\s*(?:&&|\|\||;)\s*)", command)
        out: list[str] = []
        for seg in segments:
            if re.match(r"^\s*(?:&&|\|\||;)\s*$", seg):
                out.append(seg)
                continue
            m = re.match(r"^(\s*)(python3?|py)(\.exe)?(\s|$)(.*)$", seg, flags=re.I)
            if m:
                lead, _, _, sp, rest = m.groups()
                # Avoid duplicating -I if already passed
                iso = "" if rest.lstrip().startswith("-I") else "-I "
                out.append(f'{lead}"{py_exe}" {iso}{sp}{rest}'.rstrip())
            else:
                out.append(seg)
        return "".join(out)

    # ── Hardened Docker Sandbox Detection & Command Builder ────────

    def docker_probe(self) -> dict[str, Any]:
        docker_bin = shutil.which("docker")
        if not docker_bin:
            return {
                "installed": False,
                "running": False,
                "image_built": False,
                "version": "",
                "message": "Docker Desktop is not installed (using isolated agent_venv + one-way read-only bridge).",
            }
        try:
            vp = subprocess.run([docker_bin, "--version"], capture_output=True, text=True, timeout=4)
            ver = (vp.stdout or "").strip()
            ip = subprocess.run([docker_bin, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True, timeout=5)
            running = ip.returncode == 0 and bool((ip.stdout or "").strip())
            if not running:
                return {
                    "installed": True,
                    "running": False,
                    "image_built": False,
                    "version": ver,
                    "message": "Docker installed, but Docker Desktop daemon is not running.",
                }
            imp = subprocess.run([docker_bin, "image", "inspect", self.docker_image], capture_output=True, text=True, timeout=5)
            built = imp.returncode == 0
            return {
                "installed": True,
                "running": True,
                "image_built": built,
                "version": ver,
                "message": (
                    f"Docker ready ({self.docker_image}) — kernel-isolated /workspace:rw + ONE-WAY /input:ro."
                    if built
                    else f"Docker running, but image '{self.docker_image}' not built yet — click Build Docker Image."
                ),
            }
        except Exception as exc:
            return {
                "installed": True,
                "running": False,
                "image_built": False,
                "version": "",
                "message": f"Docker check failed: {exc}",
            }

    def _rewrite_docker_python_alias(self, command: str) -> str:
        """Map Windows-style leading `py` (and keep `python`) working inside Linux Docker."""
        segments = re.split(r"(\s*(?:&&|\|\||;)\s*)", command)
        out: list[str] = []
        for seg in segments:
            if re.match(r"^\s*(?:&&|\|\||;)\s*$", seg):
                out.append(seg)
                continue
            m = re.match(r"^(\s*)py(\.exe)?(\s|$)(.*)$", seg, flags=re.I)
            if m:
                lead, _, sp, rest = m.groups()
                out.append(f"{lead}python3{sp}{rest}".rstrip())
            else:
                out.append(seg)
        return "".join(out)

    def build_docker_args(self, command: str, rel_cwd: str = ".") -> list[str]:
        clean_cwd = rel_cwd.strip().replace("\\", "/").strip("/")
        if ".." in clean_cwd.split("/"):
            raise ValueError("Invalid cwd escaping workspace.")
        container_cwd = f"/workspace/{clean_cwd}" if clean_cwd and clean_cwd != "." else "/workspace"
        net_flag = "bridge" if self.docker_network_enabled else "none"
        safe_cmd = self._rewrite_docker_python_alias(command)
        return [
            "docker", "run", "--rm",
            "--network", net_flag,
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--pids-limit", "128",
            "--memory", "1g",
            "--cpus", "1.0",
            "--user", "1000:1000",
            "-v", f"{WORKSPACE_DIR.resolve()}:/workspace:rw",
            "-v", f"{self.shared_input_dir.resolve()}:/input:ro",
            "-w", container_cwd,
            self.docker_image,
            "/bin/sh", "-c", safe_cmd,
        ]

    async def build_docker_image(self) -> dict[str, Any]:
        dockerfile_dir = Path(__file__).resolve().parents[2] / "docker"
        df = dockerfile_dir / "Dockerfile.sandbox"
        if not df.exists():
            return {"ok": False, "error": f"Missing {df}"}
        if not shutil.which("docker"):
            return {"ok": False, "error": "Docker Desktop is not installed yet. Install WSL2 + Docker Desktop first."}

        def _run() -> dict[str, Any]:
            proc = subprocess.run(
                ["docker", "build", "-t", self.docker_image, "-f", str(df), str(dockerfile_dir)],
                capture_output=True,
                text=True,
                timeout=300,
                errors="replace",
            )
            return {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "output": (proc.stdout + "\n" + proc.stderr)[-4000:],
            }

        return await asyncio.to_thread(_run)

    def resolve_active_backend(self) -> str:
        if self.execution_mode == "venv":
            return "venv"
        dp = self.docker_probe()
        if dp["running"] and dp["image_built"]:
            return "docker"
        if self.execution_mode == "docker":
            return "docker_unavailable"
        return "venv"

    # ── One-Way Read-Only Shared Input Bridge (Host -> Agent) ──────

    def _resolve_shared_path(self, rel_path: str) -> Path:
        root = self.shared_input_dir.resolve()
        raw = (rel_path or ".").strip().replace("\\", "/")
        if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
            raise ValueError("Use relative paths inside shared_input.")
        if ".." in raw.split("/"):
            raise ValueError("Path traversal outside shared_input is blocked.")
        target = (root / raw).resolve()
        if target != root and root not in target.parents:
            raise ValueError("Path escapes shared_input.")
        return target

    def list_shared_files(self, max_entries: int = 100) -> dict[str, Any]:
        self.shared_input_dir.mkdir(parents=True, exist_ok=True)
        root = self.shared_input_dir.resolve()
        entries: list[dict[str, Any]] = []
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            entries.append({
                "path": p.relative_to(root).as_posix(),
                "size": p.stat().st_size,
                "ext": p.suffix.lower(),
            })
            if len(entries) >= max_entries:
                break
        return {
            "ok": True,
            "shared_input_dir": str(root),
            "mode": "read_only_one_way",
            "entries": entries,
        }

    def read_shared_file(self, rel_path: str, max_chars: int = 8000) -> dict[str, Any]:
        target = self._resolve_shared_path(rel_path)
        if not target.is_file():
            raise FileNotFoundError(f"Shared file not found: {rel_path}")
        if target.stat().st_size > MAX_SHARED_IMPORT_BYTES:
            raise ValueError("Shared file exceeds 10 MB read limit.")
        text = target.read_text(encoding="utf-8", errors="replace")
        return {
            "ok": True,
            "path": target.relative_to(self.shared_input_dir.resolve()).as_posix(),
            "read_only": True,
            "content": text[:max_chars],
            "truncated": len(text) > max_chars,
        }

    def save_uploaded_shared_file(self, filename: str, content: bytes) -> dict[str, Any]:
        """Human Dev places a local file into shared_input (read-only to agents)."""
        if len(content) > MAX_SHARED_IMPORT_BYTES:
            raise ValueError("File exceeds 10 MB limit.")
        safe_name = Path(filename or "input.txt").name
        safe_name = re.sub(r"[^a-zA-Z0-9._\-]+", "_", safe_name) or "input.txt"
        self.shared_input_dir.mkdir(parents=True, exist_ok=True)
        dest = self.shared_input_dir / safe_name
        dest.write_bytes(content)
        return {
            "ok": True,
            "path": safe_name,
            "bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }

    def import_shared_to_workspace(self, rel_path: str) -> dict[str, Any]:
        """ONE-WAY COPY: shared_input/<rel_path> -> workspace/imports/<rel_path>. Never modifies source!"""
        src = self._resolve_shared_path(rel_path)
        if not src.is_file():
            raise FileNotFoundError(f"Shared file not found: {rel_path}")
        if src.stat().st_size > MAX_SHARED_IMPORT_BYTES:
            raise ValueError("Shared file exceeds 10 MB one-way import limit.")
        clean_rel = src.relative_to(self.shared_input_dir.resolve())
        dest = (WORKSPACE_DIR / "imports" / clean_rel).resolve()
        if WORKSPACE_DIR.resolve() not in dest.parents:
            raise ValueError("Invalid workspace import destination.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dest))  # Read-only copy; original untouched!
        return {
            "ok": True,
            "source_read_only": clean_rel.as_posix(),
            "workspace_copy": dest.relative_to(WORKSPACE_DIR.resolve()).as_posix(),
            "bytes": dest.stat().st_size,
        }

    def get_status(self) -> dict[str, Any]:
        dp = self.docker_probe()
        active = self.resolve_active_backend()
        preview_cmd = " ".join(self.build_docker_args("python3 main.py", "."))
        return {
            "execution_mode": self.execution_mode,
            "active_backend": active,
            "docker_image": self.docker_image,
            "docker_network_enabled": self.docker_network_enabled,
            "docker": dp,
            "venv_ready": self.is_venv_ready(),
            "venv_path": str(AGENT_VENV_DIR),
            "venv_python": str(self.agent_venv_python()) if self.is_venv_ready() else "",
            "shared_input_dir": str(self.shared_input_dir.resolve()),
            "shared_files_count": len(self.list_shared_files().get("entries", [])),
            "one_way_mount": "/input:ro",
            "workspace_mount": "/workspace:rw",
            "docker_command_preview": preview_cmd,
        }
