from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

from .config import GITHUB_CREDS_PATH, WORKSPACE_DIR, get_env_str
from .security import mask_api_key
from .security_shield import SecurityShield

GITHUB_API = "https://api.github.com"

PUBLISH_IGNORE_DIRS = {
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".git",
    "target",
    ".next",
    ".vite",
    ".pytest_cache",
    "shared_input",
}
PUBLISH_IGNORE_EXTS = {".exe", ".obj", ".o", ".pdb", ".dll", ".pyc", ".lib", ".a", ".so"}
PUBLISH_MAX_FILES = 40
PUBLISH_MAX_FILE_BYTES = 200_000

READ_TOOLS = {"github_whoami", "github_list_repos", "github_search_repos"}
APPROVAL_TOOLS = {"github_create_repo", "github_publish_project"}


class GitHubStudioClient:
    """
    Authorized GitHub publishing client using the USER's own Personal Access Token
    (for their account or a bot account they created manually — NEVER automates signup!).
    - Read/search: auto-allowed
    - Create repo / publish project: ALWAYS requires Human Approval + defaults to private=True
      + scans EVERY file for host secrets / API keys BEFORE pushing!
    """

    def __init__(self, shield: SecurityShield) -> None:
        self.shield = shield
        self._token: str = ""
        self._owner: str = ""
        self._default_private: bool = True
        self._load_creds()

    def _load_creds(self) -> None:
        if GITHUB_CREDS_PATH.exists():
            try:
                raw = json.loads(GITHUB_CREDS_PATH.read_text(encoding="utf-8"))
                self._token = str(raw.get("token") or "").strip()
                self._owner = str(raw.get("owner") or "").strip()
                self._default_private = bool(raw.get("default_private", True))
                return
            except Exception:
                pass
        self._token = get_env_str("GITHUB_TOKEN")

    def _save_creds(self) -> None:
        GITHUB_CREDS_PATH.parent.mkdir(parents=True, exist_ok=True)
        GITHUB_CREDS_PATH.write_text(
            json.dumps(
                {
                    "token": self._token,
                    "owner": self._owner,
                    "default_private": self._default_private,
                    "updated_at": time.time(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.shield.refresh_secret_fingerprints()

    def configure(self, token: str | None = None, default_private: bool | None = None, clear: bool = False) -> dict[str, Any]:
        if clear:
            self._token = ""
            self._owner = ""
        elif token is not None and token.strip():
            self._token = token.strip()
        if default_private is not None:
            self._default_private = bool(default_private)
        self._save_creds()
        return self.get_status()

    def has_token(self) -> bool:
        return bool(self._token)

    def _headers(self) -> dict[str, str]:
        hdrs = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "HeartOfTheLake-GitHubStudio/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            hdrs["Authorization"] = f"Bearer {self._token}"
        return hdrs

    def inspect_call(self, tool_name: str, arguments: dict[str, Any] | None = None, human_approved: bool = False) -> dict[str, Any]:
        if self.shield.lockdown:
            return {"decision": "block", "severity": "critical", "reason": f"Emergency Lockdown active: {self.shield.lockdown_reason}"}
        t = (tool_name or "").strip().lower()
        if t not in READ_TOOLS and t not in APPROVAL_TOOLS:
            return {"decision": "block", "severity": "critical", "reason": f"GitHub tool '{tool_name}' is not in allowlist."}
        args = arguments or {}
        sec_hit = self.shield.contains_host_secret(json.dumps(args))
        if sec_hit:
            return {"decision": "block", "severity": "critical", "reason": sec_hit}
        if t in APPROVAL_TOOLS and not human_approved:
            return {"decision": "review", "severity": "medium", "reason": f"GitHub action '{t}' always requires explicit human approval."}
        return {"decision": "allow"}

    async def whoami(self) -> dict[str, Any]:
        if not self._token:
            return {"ok": False, "error": "Add your GitHub Personal Access Token in Tools → GitHub Studio first."}
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(f"{GITHUB_API}/user", headers=self._headers())
        if r.status_code != 200:
            return {"ok": False, "error": f"GitHub HTTP {r.status_code}: {r.text[:200]}"}
        d = r.json()
        self._owner = str(d.get("login") or "")
        self._save_creds()
        return {"ok": True, "login": self._owner, "name": d.get("name"), "public_repos": d.get("public_repos"), "url": d.get("html_url")}

    async def list_repos(self, limit: int = 15) -> dict[str, Any]:
        if not self._token:
            return {"ok": False, "error": "GitHub token not configured."}
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(f"{GITHUB_API}/user/repos?sort=updated&per_page={max(1, min(30, limit))}", headers=self._headers())
        if r.status_code != 200:
            return {"ok": False, "error": f"GitHub HTTP {r.status_code}: {r.text[:200]}"}
        repos = [{"name": rp["name"], "full_name": rp["full_name"], "private": rp["private"], "url": rp["html_url"], "description": rp.get("description") or ""} for rp in r.json()]
        return {"ok": True, "repos": repos}

    async def search_repos(self, query: str, limit: int = 5) -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "Empty GitHub search query."}
        url = f"{GITHUB_API}/search/repositories?q={quote_plus(q)}&sort=stars&per_page={max(1, min(10, limit))}"
        chk = self.shield.check_web_url(url)
        if not chk["ok"]:
            return {"ok": False, "error": chk["reason"]}
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(url, headers=self._headers())
        if r.status_code != 200:
            return {"ok": False, "error": f"GitHub HTTP {r.status_code}: {r.text[:200]}"}
        items = []
        for rp in (r.json().get("items") or [])[:limit]:
            sc = self.shield.scan_untrusted_text(f"{rp.get('full_name')} {rp.get('description') or ''}", source_label="github_search")
            items.append({"full_name": rp.get("full_name"), "stars": rp.get("stargazers_count"), "url": rp.get("html_url"), "description": sc["clean_text"][:200]})
        return {"ok": True, "items": items}

    async def create_repo(self, name: str, description: str = "", private: bool | None = None) -> dict[str, Any]:
        if not self._token:
            return {"ok": False, "error": "GitHub token not configured."}
        safe_name = re.sub(r"[^a-zA-Z0-9._\-]+", "-", (name or "").strip()).strip("-")[:80]
        if not safe_name:
            return {"ok": False, "error": "Invalid repository name."}
        is_priv = self._default_private if private is None else bool(private)
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(
                f"{GITHUB_API}/user/repos",
                headers=self._headers(),
                json={"name": safe_name, "description": description[:240], "private": is_priv, "auto_init": True},
            )
        if r.status_code not in (200, 201):
            return {"ok": False, "error": f"GitHub HTTP {r.status_code}: {r.text[:260]}"}
        d = r.json()
        return {"ok": True, "name": d["name"], "full_name": d["full_name"], "private": d["private"], "url": d["html_url"]}

    def _collect_project_files(self, project_dir_name: str) -> tuple[list[tuple[str, bytes]], list[str]]:
        ws_root = WORKSPACE_DIR.resolve()
        proj = (ws_root / project_dir_name.strip().replace("\\", "/").strip("/")).resolve()
        if ws_root not in proj.parents or not proj.is_dir():
            raise ValueError(f"Workspace project '{project_dir_name}' not found.")
        files: list[tuple[str, bytes]] = []
        blocked_findings: list[str] = []
        for p in sorted(proj.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(proj).parts
            if any(part in PUBLISH_IGNORE_DIRS for part in rel_parts):
                continue
            if p.suffix.lower() in PUBLISH_IGNORE_EXTS:
                continue
            if p.name.lower() in (".env", ".env.local", "credentials.json", "providers.json", "gdrive_token.json", "dev_auth.json", "bandlab_creds.json", "github_creds.json"):
                blocked_findings.append(f"Refused secret file: {p.name}")
                continue
            if p.stat().st_size > PUBLISH_MAX_FILE_BYTES:
                continue
            data = p.read_bytes()
            text_probe = data.decode("utf-8", errors="ignore")
            sec_hit = self.shield.contains_host_secret(text_probe)
            if sec_hit:
                blocked_findings.append(f"Secret leak blocked in '{p.relative_to(proj).as_posix()}': {sec_hit}")
                continue
            scan = self.shield.scan_file_content(p.name, text_probe)
            if scan["blocked"]:
                blocked_findings.append(f"Malicious pattern blocked in '{p.relative_to(proj).as_posix()}'")
                continue
            files.append((p.relative_to(proj).as_posix(), data))
            if len(files) >= PUBLISH_MAX_FILES:
                break
        return files, blocked_findings

    async def publish_project(self, project: str, repo_name: str, description: str = "", private: bool | None = None) -> dict[str, Any]:
        if not self._token:
            return {"ok": False, "error": "GitHub token not configured."}
        files, blocked = self._collect_project_files(project)
        if blocked:
            self.shield.log_event("shield", "critical", "github_publish_blocked", f"Blocked GitHub push of '{project}'", detail="; ".join(blocked), action_taken="blocked")
            return {"ok": False, "blocked": True, "error": "; ".join(blocked)}
        if not files:
            return {"ok": False, "error": f"No safe publishable files found in workspace/{project}."}

        me = await self.whoami()
        if not me.get("ok"):
            return me
        owner = me["login"]
        safe_repo = re.sub(r"[^a-zA-Z0-9._\-]+", "-", (repo_name or project).strip()).strip("-")[:80]

        async with httpx.AsyncClient(timeout=20.0) as client:
            check = await client.get(f"{GITHUB_API}/repos/{owner}/{safe_repo}", headers=self._headers())
            if check.status_code == 404:
                cr = await self.create_repo(safe_repo, description=description or f"Built autonomously in Heart of the Lake ({project})", private=private)
                if not cr.get("ok"):
                    return cr
                repo_url = cr["url"]
            elif check.status_code == 200:
                repo_url = check.json()["html_url"]
            else:
                return {"ok": False, "error": f"GitHub HTTP {check.status_code}: {check.text[:200]}"}

            pushed = 0
            for rel, raw_bytes in files:
                # Check if file exists to get sha for clean update
                cur = await client.get(f"{GITHUB_API}/repos/{owner}/{safe_repo}/contents/{rel}", headers=self._headers())
                sha = cur.json().get("sha") if cur.status_code == 200 else None
                body: dict[str, Any] = {
                    "message": f"Update {rel} from Heart of the Lake",
                    "content": base64.b64encode(raw_bytes).decode("ascii"),
                }
                if sha:
                    body["sha"] = sha
                put = await client.put(f"{GITHUB_API}/repos/{owner}/{safe_repo}/contents/{rel}", headers=self._headers(), json=body)
                if put.status_code in (200, 201):
                    pushed += 1

        self.shield.log_event("shield", "info", "github_publish", f"Published {pushed} file(s) from workspace/{project} to {owner}/{safe_repo}", action_taken="published")
        return {"ok": True, "repo": f"{owner}/{safe_repo}", "url": repo_url, "pushed_files": pushed}

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None, human_approved: bool = False) -> dict[str, Any]:
        args = dict(arguments or {})
        gate = self.inspect_call(tool_name, args, human_approved=human_approved)
        if gate["decision"] == "block":
            return {"ok": False, "blocked": True, "error": gate["reason"]}
        if gate["decision"] == "review":
            return {"ok": False, "needs_approval": True, "reason": gate["reason"]}

        t = tool_name.strip().lower()
        if t == "github_whoami":
            return await self.whoami()
        if t == "github_list_repos":
            return await self.list_repos(int(args.get("limit", 15)))
        if t == "github_search_repos":
            return await self.search_repos(str(args.get("query") or ""), int(args.get("limit", 5)))
        if t == "github_create_repo":
            return await self.create_repo(str(args.get("name") or ""), str(args.get("description") or ""), args.get("private"))
        if t == "github_publish_project":
            return await self.publish_project(str(args.get("project") or ""), str(args.get("repo_name") or args.get("project") or ""), str(args.get("description") or ""), args.get("private"))
        return {"ok": False, "error": f"Unknown GitHub tool: {tool_name}"}

    def get_status(self) -> dict[str, Any]:
        return {
            "connected": self.has_token(),
            "owner": self._owner,
            "token_masked": mask_api_key(self._token),
            "default_private": self._default_private,
            "note": "Uses your own authorized GitHub PAT (or a bot account you create manually — never automates account signup).",
        }
