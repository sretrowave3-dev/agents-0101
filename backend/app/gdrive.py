from __future__ import annotations

import asyncio
import hashlib
import io
import json
import mimetypes
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

from .config import (
    GDRIVE_TOKEN_PATH,
    SETTINGS,
    SNAPSHOTS_DIR,
    WORLD_DIR,
    WORLD_MANIFEST_PATH,
    ensure_dirs,
    resolve_credentials_path,
)

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


SYNC_IGNORE_DIRS = {
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".git",
    "target",
    ".next",
    ".vite",
    ".pytest_cache",
    "shared_input",  # Never auto-upload one-way local host input files to Drive
}
SYNC_IGNORE_EXTS = {".exe", ".obj", ".o", ".pdb", ".dll", ".pyc", ".lib", ".a"}
SYNC_MAX_FILE_BYTES = 10 * 1024 * 1024


def _should_skip_sync(path: Path) -> bool:
    rel_parts = path.relative_to(WORLD_DIR).parts
    if any(part in SYNC_IGNORE_DIRS for part in rel_parts):
        return True
    if path.suffix.lower() in SYNC_IGNORE_EXTS:
        return True
    try:
        if path.stat().st_size > SYNC_MAX_FILE_BYTES:
            return True
    except OSError:
        return True
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class GoogleDriveSync:
    def __init__(self) -> None:
        ensure_dirs()
        self.folder_name = SETTINGS["gdrive_folder_name"]
        self.auto_sync_seconds = SETTINGS["gdrive_auto_sync_seconds"]
        self._sync_lock = threading.Lock()
        self._oauth_in_progress = False
        self._syncing = False
        self._last_sync_at: float = 0.0
        self._last_error: str = ""
        self._last_uploaded_count: int = 0
        self._last_skipped_count: int = 0
        self._on_file_updated: Callable[[Path], None] | None = None
        self._on_file_removed: Callable[[Path], None] | None = None
        self._manifest: dict[str, Any] = self._load_manifest()

    def set_fim_callbacks(
        self,
        on_updated: Callable[[Path], None] | None = None,
        on_removed: Callable[[Path], None] | None = None,
    ) -> None:
        self._on_file_updated = on_updated
        self._on_file_removed = on_removed

    def _notify_updated(self, path: Path) -> None:
        if self._on_file_updated:
            try:
                self._on_file_updated(path)
            except Exception:
                pass

    def _notify_removed(self, path: Path) -> None:
        if self._on_file_removed:
            try:
                self._on_file_removed(path)
            except Exception:
                pass

    def _load_manifest(self) -> dict[str, Any]:
        if WORLD_MANIFEST_PATH.exists():
            try:
                return json.loads(WORLD_MANIFEST_PATH.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "folder_name": self.folder_name,
            "root_folder_id": "",
            "folders": {},
            "files": {},
            "updated_at": 0.0,
        }

    def _save_manifest(self) -> None:
        ensure_dirs()
        self._manifest["updated_at"] = time.time()
        WORLD_MANIFEST_PATH.write_text(json.dumps(self._manifest, indent=2), encoding="utf-8")

    def credentials_path(self) -> Path:
        return resolve_credentials_path()

    def is_credentials_present(self) -> bool:
        return self.credentials_path().exists()

    def is_token_present(self) -> bool:
        return GDRIVE_TOKEN_PATH.exists()

    def _build_service(self):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        if not GDRIVE_TOKEN_PATH.exists():
            raise RuntimeError("Google Drive is not connected yet. Click 'Connect Google Drive' in Dev Console.")
        creds = Credentials.from_authorized_user_file(str(GDRIVE_TOKEN_PATH), SCOPES)
        if not creds.valid:
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
                GDRIVE_TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
                self._notify_updated(GDRIVE_TOKEN_PATH)
            else:
                raise RuntimeError("Google Drive token expired and cannot be refreshed. Please reconnect.")
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    def _ensure_folder(self, service: Any, name: str, parent_id: str | None = None) -> str:
        safe_name = name.replace("'", "\\'")
        q_parts = [
            f"name = '{safe_name}'",
            "mimeType = 'application/vnd.google-apps.folder'",
            "trashed = false",
        ]
        if parent_id:
            q_parts.append(f"'{parent_id}' in parents")
        res = (
            service.files()
            .list(q=" and ".join(q_parts), fields="files(id, name)", pageSize=10)
            .execute()
        )
        files = res.get("files") or []
        if files:
            return str(files[0]["id"])
        meta: dict[str, Any] = {
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
        }
        if parent_id:
            meta["parents"] = [parent_id]
        created = service.files().create(body=meta, fields="id").execute()
        return str(created["id"])

    def _ensure_folder_path(self, service: Any, rel_dir: str) -> str:
        root_id = self._manifest.get("root_folder_id")
        if not root_id:
            root_id = self._ensure_folder(service, self.folder_name)
            self._manifest["root_folder_id"] = root_id
        if not rel_dir or rel_dir == ".":
            return root_id
        cached = self._manifest.setdefault("folders", {}).get(rel_dir)
        if cached:
            return str(cached)
        current_parent = root_id
        acc = ""
        for part in Path(rel_dir).parts:
            acc = f"{acc}/{part}" if acc else part
            existing = self._manifest["folders"].get(acc)
            if existing:
                current_parent = str(existing)
            else:
                current_parent = self._ensure_folder(service, part, current_parent)
                self._manifest["folders"][acc] = current_parent
        return current_parent

    def save_credentials_json(self, content: bytes) -> dict[str, Any]:
        parsed = json.loads(content.decode("utf-8"))
        if "installed" not in parsed and "web" not in parsed:
            raise ValueError("Invalid Google OAuth credentials JSON (expected 'installed' or 'web' client config).")
        target = self.credentials_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        self._notify_updated(target)
        self._last_error = ""
        return {"ok": True, "path": str(target)}

    def disconnect(self) -> None:
        if GDRIVE_TOKEN_PATH.exists():
            GDRIVE_TOKEN_PATH.unlink()
            self._notify_removed(GDRIVE_TOKEN_PATH)
        self._last_error = ""

    def _run_oauth_sync(self) -> None:
        from google_auth_oauthlib.flow import InstalledAppFlow

        self._oauth_in_progress = True
        self._last_error = ""
        try:
            cred_path = self.credentials_path()
            if not cred_path.exists():
                raise FileNotFoundError(
                    f"Missing OAuth credentials JSON at {cred_path}. Upload it in Dev Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), SCOPES)
            creds = flow.run_local_server(port=0, open_browser=True)
            ensure_dirs()
            GDRIVE_TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
            self._notify_updated(GDRIVE_TOKEN_PATH)
            # Run initial sync immediately after auth
            self._sync_now_blocking(create_snapshot=False)
        except Exception as exc:
            self._last_error = str(exc)
        finally:
            self._oauth_in_progress = False

    async def start_oauth_flow(self) -> dict[str, Any]:
        if self._oauth_in_progress:
            return {"started": False, "message": "OAuth sign-in is already open in your browser."}
        if not self.is_credentials_present():
            raise FileNotFoundError("Upload your Google OAuth credentials.json first.")
        t = threading.Thread(target=self._run_oauth_sync, daemon=True)
        t.start()
        return {
            "started": True,
            "message": "Browser opened for Google Drive sign-in. Approve access to finish connecting.",
        }

    def _create_snapshot_zip(self) -> Path:
        ensure_dirs()
        ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        zip_path = SNAPSHOTS_DIR / f"world-snapshot-{ts}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in WORLD_DIR.rglob("*"):
                if not p.is_file() or SNAPSHOTS_DIR in p.parents or _should_skip_sync(p):
                    continue
                zf.write(p, arcname=p.relative_to(WORLD_DIR).as_posix())
        # Keep only the 5 newest local snapshots
        snaps = sorted(SNAPSHOTS_DIR.glob("world-snapshot-*.zip"), key=lambda x: x.stat().st_mtime, reverse=True)
        for old in snaps[5:]:
            try:
                old.unlink()
            except Exception:
                pass
        return zip_path

    def _upload_file(self, service: Any, path: Path, rel_path: str) -> tuple[bool, str]:
        from googleapiclient.http import MediaFileUpload

        sha = _sha256_file(path)
        files_map = self._manifest.setdefault("files", {})
        rec = files_map.get(rel_path)
        if rec and rec.get("sha256") == sha and rec.get("file_id"):
            return False, str(rec["file_id"])

        mime, _ = mimetypes.guess_type(path.name)
        mime = mime or ("application/json" if path.suffix in (".json", ".jsonl") else "text/plain")
        media = MediaFileUpload(str(path), mimetype=mime, resumable=False)

        if rec and rec.get("file_id"):
            try:
                updated = (
                    service.files()
                    .update(fileId=rec["file_id"], media_body=media, fields="id")
                    .execute()
                )
                fid = str(updated["id"])
                files_map[rel_path] = {"file_id": fid, "sha256": sha, "updated_at": time.time()}
                return True, fid
            except Exception:
                # Recreate if deleted remotely
                pass

        rel_dir = Path(rel_path).parent.as_posix()
        parent_id = self._ensure_folder_path(service, rel_dir)
        meta = {"name": path.name, "parents": [parent_id]}
        created = service.files().create(body=meta, media_body=media, fields="id").execute()
        fid = str(created["id"])
        files_map[rel_path] = {"file_id": fid, "sha256": sha, "updated_at": time.time()}
        return True, fid

    def _sync_now_blocking(self, create_snapshot: bool = False) -> dict[str, Any]:
        if not self._sync_lock.acquire(blocking=False):
            return {"ok": False, "message": "Sync already in progress."}
        self._syncing = True
        uploaded = 0
        skipped = 0
        try:
            service = self._build_service()
            self._ensure_folder_path(service, ".")
            if create_snapshot:
                self._create_snapshot_zip()

            all_files = sorted(
                p for p in WORLD_DIR.rglob("*") if p.is_file() and p != WORLD_MANIFEST_PATH and not _should_skip_sync(p)
            )
            for path in all_files:
                rel = path.relative_to(WORLD_DIR).as_posix()
                did_upload, _ = self._upload_file(service, path, rel)
                if did_upload:
                    uploaded += 1
                else:
                    skipped += 1

            self._save_manifest()
            # Always push manifest last
            self._upload_file(service, WORLD_MANIFEST_PATH, "world_manifest.json")
            self._last_sync_at = time.time()
            self._last_uploaded_count = uploaded
            self._last_skipped_count = skipped
            self._last_error = ""
            return {
                "ok": True,
                "uploaded": uploaded,
                "skipped": skipped,
                "root_folder_id": self._manifest.get("root_folder_id", ""),
                "synced_at": self._last_sync_at,
            }
        except Exception as exc:
            self._last_error = str(exc)
            return {"ok": False, "error": str(exc)}
        finally:
            self._syncing = False
            self._sync_lock.release()

    async def sync_now(self, create_snapshot: bool = False) -> dict[str, Any]:
        return await asyncio.to_thread(self._sync_now_blocking, create_snapshot)

    def _restore_blocking(self) -> dict[str, Any]:
        from googleapiclient.http import MediaIoBaseDownload

        service = self._build_service()
        root_id = self._ensure_folder(service, self.folder_name)
        restored = 0

        def _walk_folder(folder_id: str, rel_prefix: Path) -> None:
            nonlocal restored
            page_token = None
            while True:
                res = (
                    service.files()
                    .list(
                        q=f"'{folder_id}' in parents and trashed = false",
                        fields="nextPageToken, files(id, name, mimeType)",
                        pageToken=page_token,
                        pageSize=100,
                    )
                    .execute()
                )
                for item in res.get("files") or []:
                    fid = item["id"]
                    name = item["name"]
                    mime = item.get("mimeType", "")
                    if mime == "application/vnd.google-apps.folder":
                        _walk_folder(fid, rel_prefix / name)
                    else:
                        target = WORLD_DIR / rel_prefix / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        req = service.files().get_media(fileId=fid)
                        buf = io.BytesIO()
                        downloader = MediaIoBaseDownload(buf, req)
                        done = False
                        while not done:
                            _, done = downloader.next_chunk()
                        target.write_bytes(buf.getvalue())
                        rel_str = (rel_prefix / name).as_posix()
                        self._manifest.setdefault("files", {})[rel_str] = {
                            "file_id": fid,
                            "sha256": _sha256_file(target),
                            "updated_at": time.time(),
                        }
                        restored += 1
                page_token = res.get("nextPageToken")
                if not page_token:
                    break

        self._manifest["root_folder_id"] = root_id
        _walk_folder(root_id, Path(""))
        self._save_manifest()
        return {"ok": True, "restored": restored, "root_folder_id": root_id}

    async def restore_from_drive(self) -> dict[str, Any]:
        return await asyncio.to_thread(self._restore_blocking)

    def get_status(self) -> dict[str, Any]:
        root_id = self._manifest.get("root_folder_id", "")
        local_files = sum(1 for p in WORLD_DIR.rglob("*") if p.is_file())
        return {
            "credentials_present": self.is_credentials_present(),
            "credentials_path": str(self.credentials_path()),
            "connected": self.is_token_present(),
            "oauth_in_progress": self._oauth_in_progress,
            "syncing": self._syncing,
            "folder_name": self.folder_name,
            "root_folder_id": root_id,
            "folder_url": f"https://drive.google.com/drive/folders/{root_id}" if root_id else "",
            "auto_sync_seconds": self.auto_sync_seconds,
            "last_sync_at": self._last_sync_at,
            "last_uploaded": self._last_uploaded_count,
            "last_skipped": self._last_skipped_count,
            "tracked_files": len(self._manifest.get("files") or {}),
            "local_files": local_files,
            "last_error": self._last_error,
        }
