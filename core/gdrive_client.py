"""Google Drive API client supporting OAuth 2.0 (full 5TB upload/download) and Service Account fallback."""
from __future__ import annotations

import glob
import io
import os
import sys
from dataclasses import dataclass
from typing import Callable, Optional

FOLDER_MIME = "application/vnd.google-apps.folder"
SCOPES = ["https://www.googleapis.com/auth/drive"]


@dataclass
class DriveEntry:
    id: str
    name: str
    mime_type: str
    size_bytes: int = 0
    modified_time: str = ""

    @property
    def is_folder(self) -> bool:
        return self.mime_type == FOLDER_MIME

    @property
    def size_text(self) -> str:
        if self.is_folder:
            return "-"
        b = self.size_bytes
        if b < 1024:
            return f"{b} B"
        if b < 1024 * 1024:
            return f"{b / 1024:.1f} KB"
        if b < 1024 * 1024 * 1024:
            return f"{b / (1024 * 1024):.2f} MB"
        return f"{b / (1024 * 1024 * 1024):.2f} GB"


def _search_dirs() -> list[str]:
    dirs: list[str] = []
    if getattr(sys, "frozen", False):
        dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
    dirs.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    dirs.append(os.getcwd())
    unique: list[str] = []
    for d in dirs:
        if d and d not in unique:
            unique.append(d)
    return unique


def find_default_key_path() -> Optional[str]:
    """Locate Service Account key (gdrive_key.json) next to the executable or project root."""
    for d in _search_dirs():
        p = os.path.join(d, "gdrive_key.json")
        if os.path.isfile(p):
            return p
    return None


def find_oauth_client_path() -> Optional[str]:
    """Locate OAuth desktop client JSON (gdrive_oauth.json or client_secret_*.json)."""
    for d in _search_dirs():
        p = os.path.join(d, "gdrive_oauth.json")
        if os.path.isfile(p):
            return p
        matches = sorted(glob.glob(os.path.join(d, "client_secret_*.json")))
        if matches:
            return matches[0]
    return None


def get_token_path() -> str:
    """Return path where gdrive_token.json is stored (next to exe or project root)."""
    for d in _search_dirs():
        p = os.path.join(d, "gdrive_token.json")
        if os.path.isfile(p):
            return p
    return os.path.join(_search_dirs()[0], "gdrive_token.json")


def get_cache_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cache_dir = os.path.join(base, "BLF_Analyzer", "gdrive_cache")
    os.makedirs(cache_dir, exist_ok=True)
    return cache_dir


class GoogleDriveClient:
    """Google Drive v3 client: prefers OAuth 2.0 token (5TB upload+download), falls back to Service Account."""

    def __init__(self, key_path: Optional[str] = None):
        from googleapiclient.discovery import build

        self.auth_mode: str = "unknown"
        creds = self._load_oauth_credentials()
        if creds is not None:
            self.auth_mode = "oauth"
            self._service = build("drive", "v3", credentials=creds, cache_discovery=False)
            return

        # Fallback: Service Account (download/browse works; personal Gmail upload blocked by Google 0GB quota)
        sa_path = key_path or find_default_key_path()
        if sa_path and os.path.isfile(sa_path):
            from google.oauth2.service_account import Credentials as SaCredentials

            sa_creds = SaCredentials.from_service_account_file(sa_path, scopes=SCOPES)
            self.auth_mode = "service_account"
            self._service = build("drive", "v3", credentials=sa_creds, cache_discovery=False)
            return

        raise FileNotFoundError(
            "구글 드라이브 인증 파일(gdrive_token.json / gdrive_oauth.json / gdrive_key.json)을 찾을 수 없습니다.\n"
            "실행 파일과 같은 폴더에 인증 파일을 넣어 주세요."
        )

    @staticmethod
    def _load_oauth_credentials():
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials as UserCredentials

        token_path = get_token_path()
        oauth_path = find_oauth_client_path()
        creds = None

        if os.path.isfile(token_path):
            try:
                creds = UserCredentials.from_authorized_user_file(token_path, SCOPES)
            except Exception:
                creds = None

        if creds and creds.valid:
            return creds

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                with open(token_path, "w", encoding="utf-8") as f:
                    f.write(creds.to_json())
                return creds
            except Exception:
                creds = None

        if oauth_path and os.path.isfile(oauth_path):
            from google_auth_oauthlib.flow import InstalledAppFlow

            flow = InstalledAppFlow.from_client_secrets_file(oauth_path, SCOPES)
            creds = flow.run_local_server(port=0)
            with open(token_path, "w", encoding="utf-8") as f:
                f.write(creds.to_json())
            return creds

        return None

    def list_shared_roots(self) -> list[DriveEntry]:
        """List top-level folders (My Drive root for OAuth, shared folders for Service Account)."""
        if self.auth_mode == "oauth":
            return self.list_folder("root")

        res = (
            self._service.files()
            .list(
                q=f"mimeType = '{FOLDER_MIME}' and trashed = false and sharedWithMe = true",
                fields="files(id, name, mimeType, modifiedTime)",
                orderBy="name",
                pageSize=100,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        items = [
            DriveEntry(
                id=f["id"],
                name=f["name"],
                mime_type=f["mimeType"],
                size_bytes=0,
                modified_time=f.get("modifiedTime", "")[:16].replace("T", " "),
            )
            for f in res.get("files", [])
        ]
        if not items:
            res2 = (
                self._service.files()
                .list(
                    q=f"mimeType = '{FOLDER_MIME}' and trashed = false",
                    fields="files(id, name, mimeType, modifiedTime)",
                    orderBy="name",
                    pageSize=100,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
            items = [
                DriveEntry(
                    id=f["id"],
                    name=f["name"],
                    mime_type=f["mimeType"],
                    size_bytes=0,
                    modified_time=f.get("modifiedTime", "")[:16].replace("T", " "),
                )
                for f in res2.get("files", [])
            ]
        return items

    def list_folder(self, folder_id: str) -> list[DriveEntry]:
        """List folders and files inside a specific folder_id."""
        entries: list[DriveEntry] = []
        page_token: Optional[str] = None
        while True:
            res = (
                self._service.files()
                .list(
                    q=f"'{folder_id}' in parents and trashed = false",
                    fields="nextPageToken, files(id, name, mimeType, size, modifiedTime)",
                    orderBy="folder,name",
                    pageSize=200,
                    pageToken=page_token,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
            for f in res.get("files", []):
                entries.append(
                    DriveEntry(
                        id=f["id"],
                        name=f["name"],
                        mime_type=f["mimeType"],
                        size_bytes=int(f.get("size", 0) or 0),
                        modified_time=f.get("modifiedTime", "")[:16].replace("T", " "),
                    )
                )
            page_token = res.get("nextPageToken")
            if not page_token:
                break
        entries.sort(key=lambda e: (not e.is_folder, e.name.lower()))
        return entries

    def get_cached_path(self, entry: DriveEntry) -> Optional[str]:
        """Return local cached file path if already downloaded and size matches."""
        safe_name = entry.name.replace("/", "_").replace("\\", "_")
        local_path = os.path.join(get_cache_dir(), f"{entry.id[:12]}_{safe_name}")
        if os.path.isfile(local_path) and (entry.size_bytes <= 0 or os.path.getsize(local_path) == entry.size_bytes):
            return local_path
        return None

    def create_folder(self, name: str, parent_id: str) -> str:
        """Create a new subfolder inside parent_id."""
        created = (
            self._service.files()
            .create(
                body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]},
                fields="id",
                supportsAllDrives=True,
            )
            .execute()
        )
        return created["id"]

    def download_file(
        self,
        entry: DriveEntry,
        progress_cb: Optional[Callable[[int, str], None]] = None,
    ) -> str:
        """Download a Drive file into local cache (skipping if unchanged) and return local path."""
        from googleapiclient.http import MediaIoBaseDownload

        safe_name = entry.name.replace("/", "_").replace("\\", "_")
        local_path = os.path.join(get_cache_dir(), f"{entry.id[:12]}_{safe_name}")
        if os.path.isfile(local_path) and entry.size_bytes > 0 and os.path.getsize(local_path) == entry.size_bytes:
            if progress_cb:
                progress_cb(100, f"캐시 파일 사용: {entry.name}")
            return local_path

        req = self._service.files().get_media(fileId=entry.id, supportsAllDrives=True)
        tmp_path = local_path + ".part"
        with io.FileIO(tmp_path, "wb") as fh:
            downloader = MediaIoBaseDownload(fh, req, chunksize=4 * 1024 * 1024)
            done = False
            while not done:
                status, done = downloader.next_chunk()
                if status and progress_cb:
                    pct = int(status.progress() * 100)
                    progress_cb(pct, f"다운로드 중: {entry.name} ({pct}%)")
        if os.path.isfile(local_path):
            os.remove(local_path)
        os.replace(tmp_path, local_path)
        if progress_cb:
            progress_cb(100, f"다운로드 완료: {entry.name}")
        return local_path

    def upload_file(
        self,
        local_path: str,
        folder_id: str,
        filename: Optional[str] = None,
        progress_cb: Optional[Callable[[int, str], None]] = None,
    ) -> str:
        """Upload (or update if same name exists) a local file to a Drive folder with progress."""
        from googleapiclient.http import MediaFileUpload

        target_name = filename or os.path.basename(local_path)
        escaped = target_name.replace("'", "\\'")
        existing = (
            self._service.files()
            .list(
                q=f"'{folder_id}' in parents and name = '{escaped}' and trashed = false",
                fields="files(id)",
                pageSize=1,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
            .get("files", [])
        )
        media = MediaFileUpload(local_path, chunksize=4 * 1024 * 1024, resumable=True)
        if existing:
            file_id = existing[0]["id"]
            req = self._service.files().update(
                fileId=file_id,
                media_body=media,
                supportsAllDrives=True,
            )
        else:
            req = self._service.files().create(
                body={"name": target_name, "parents": [folder_id]},
                media_body=media,
                fields="id",
                supportsAllDrives=True,
            )

        resp = None
        while resp is None:
            status, resp = req.next_chunk()
            if status and progress_cb:
                pct = int(status.progress() * 100)
                progress_cb(pct, f"업로드 중: {target_name} ({pct}%)")
        if progress_cb:
            progress_cb(100, f"업로드 완료: {target_name}")
        return resp["id"] if isinstance(resp, dict) and "id" in resp else (existing[0]["id"] if existing else "")

    def upload_files(
        self,
        local_paths: list[str],
        folder_id: str,
        progress_cb: Optional[Callable[[int, str], None]] = None,
    ) -> int:
        """Upload multiple local files sequentially with combined progress."""
        total = len(local_paths)
        uploaded = 0
        for idx, path in enumerate(local_paths):
            if not os.path.isfile(path):
                continue
            name = os.path.basename(path)

            def _sub_cb(pct: int, _msg: str, i=idx, n=name) -> None:
                if progress_cb:
                    overall = int(((i + pct / 100.0) / max(1, total)) * 100)
                    progress_cb(overall, f"업로드 중 ({i + 1}/{total}): {n} ({pct}%)")

            self.upload_file(path, folder_id, filename=name, progress_cb=_sub_cb)
            uploaded += 1
        if progress_cb:
            progress_cb(100, f"{uploaded}개 파일 업로드 완료")
        return uploaded
