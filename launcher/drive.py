"""Small read-only Google Drive client (API key + link-shared folder)."""
import hashlib
import os
import re
import time
from pathlib import Path

import requests

API_BASE = "https://www.googleapis.com/drive/v3"
FOLDER = "application/vnd.google-apps.folder"


class DriveError(Exception):
    """A problem worth showing to the user, in plain words."""


class Cancelled(Exception):
    pass


def parse_folder_id(text: str) -> str:
    """Accept a Drive folder link or a bare folder ID. Returns '' if neither."""
    text = text.strip()
    match = re.search(r"/folders/([\w-]{10,})", text) or re.search(r"[?&]id=([\w-]{10,})", text)
    if match:
        return match.group(1)
    return text if re.fullmatch(r"[\w-]{10,}", text) else ""


def _explain(response) -> tuple[str, str]:
    try:
        error = response.json()["error"]
        reason = (error.get("errors") or [{}])[0].get("reason", "")
        return reason, error.get("message", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", ""


class Drive:
    def __init__(self, api_key: str):
        self.session = requests.Session()
        # A header keeps the key out of URLs and error messages.
        self.session.headers["X-Goog-Api-Key"] = api_key

    def _get(self, path: str, params: dict, stream=False):
        params = {"supportsAllDrives": "true", **params}
        for attempt in range(4):
            last = attempt == 3
            try:
                r = self.session.get(API_BASE + path, params=params, stream=stream, timeout=(10, 60))
            except requests.RequestException:
                if last:
                    raise DriveError("Can't reach Google Drive. Check your internet connection.") from None
                time.sleep(2 ** attempt)
                continue
            if r.ok:
                return r
            reason, message = _explain(r)
            r.close()
            busy = r.status_code in (429, 500, 502, 503, 504) or "ateLimitExceeded" in reason
            if busy and not last:
                time.sleep(2 ** attempt)
                continue
            if busy:
                raise DriveError("Google Drive is busy right now. Try again in a few minutes.")
            if r.status_code == 404:
                raise DriveError('Google Drive can\'t find that. Make sure the folder is shared as '
                                 '"Anyone with the link".')
            if "API key" in message:
                raise DriveError("Google didn't accept the API key. Check it in Settings.")
            if reason == "cannotDownloadAbusiveFile":
                raise DriveError("Google Drive flagged a file in this game as unsafe and won't share it.")
            raise DriveError(f"Google Drive refused the request ({r.status_code}). {message}".strip())
        raise AssertionError("unreachable")

    def check_folder(self, folder_id: str) -> None:
        info = self._get(f"/files/{folder_id}", {"fields": "mimeType"}).json()
        if info.get("mimeType") != FOLDER:
            raise DriveError("That link is a file, not a folder.")

    def children(self, folder_id: str) -> list[dict]:
        found, token = [], None
        while True:
            params = {
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,mimeType,md5Checksum,size,modifiedTime)",
                "pageSize": 1000,
                "includeItemsFromAllDrives": "true",
            }
            if token:
                params["pageToken"] = token
            page = self._get("/files", params).json()
            found += page.get("files", [])
            token = page.get("nextPageToken")
            if not token:
                return found

    def download(self, file_id: str, md5: str, dest: Path, on_bytes=None, cancel=None) -> None:
        """Download to dest and verify it. dest only ever appears complete."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        for attempt in range(3):
            digest, received = hashlib.md5(), 0
            try:
                with self._get(f"/files/{file_id}", {"alt": "media"}, stream=True) as r, open(part, "wb") as out:
                    for chunk in r.iter_content(256 * 1024):
                        if cancel is not None and cancel.is_set():
                            raise Cancelled
                        out.write(chunk)
                        digest.update(chunk)
                        received += len(chunk)
                        if on_bytes:
                            on_bytes(len(chunk))
            except requests.RequestException:
                pass  # connection dropped partway; go round again
            else:
                if digest.hexdigest() == md5:
                    os.replace(part, dest)
                    return
            if on_bytes:
                on_bytes(-received)
        part.unlink(missing_ok=True)
        raise DriveError("A download kept failing. Check your connection and try again.")
