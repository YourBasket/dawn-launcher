"""Updates the launcher itself from this project's GitHub Releases.

Every push publishes a release holding DawnLauncher.exe and version.json.
The repository has to be public, because players download without logging in.
"""
import hashlib
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from .drive import DriveError

GITHUB = "https://github.com"


class UpdateError(DriveError):
    pass


@dataclass
class Update:
    build: int
    url: str
    sha256: str
    size: int
    notes: str


def find_update(repo: str, build: int) -> Update | None:
    """The newest release, if it's newer than this build."""
    r = requests.get(f"{GITHUB}/{repo}/releases/latest/download/version.json", timeout=(10, 30))
    r.raise_for_status()
    info = r.json()
    latest = int(info["build"])
    if latest <= build:
        return None
    return Update(latest, f"{GITHUB}/{repo}/releases/download/build-{latest}/DawnLauncher.exe",
                  str(info["sha256"]), int(info["size"]), str(info.get("notes", "")).strip())


def install_update(update: Update, exe: Path, on_progress=lambda percent: None, cancel=None) -> bool:
    """Download, verify, then swap the .exe. Returns False if cancelled.

    Windows won't overwrite a running program but does allow renaming it, so
    the running copy is moved aside and deleted at the next start.
    """
    new, old = exe.with_name(exe.name + ".new"), exe.with_name(exe.name + ".old")
    digest, done = hashlib.sha256(), 0
    try:
        with requests.get(update.url, stream=True, timeout=(10, 60)) as r, open(new, "wb") as out:
            r.raise_for_status()
            for chunk in r.iter_content(256 * 1024):
                if cancel is not None and cancel.is_set():
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                on_progress(min(100, done * 100 // max(update.size, 1)))
        if cancel is not None and cancel.is_set():
            return False
        if digest.hexdigest() != update.sha256:
            raise UpdateError("The update didn't download correctly. Try again.")
        if sys.platform != "win32":
            new.chmod(0o755)
        old.unlink(missing_ok=True)
        os.replace(exe, old)
        try:
            os.replace(new, exe)
        except OSError:
            os.replace(old, exe)  # put the working copy back
            raise
        return True
    except requests.RequestException:
        raise UpdateError("Couldn't download the update. Check your connection and try again.") from None
    except PermissionError:
        raise UpdateError("Windows won't let the launcher change files in its folder. Move it somewhere like "
                          "your Desktop and try again.") from None
    except OSError as e:
        raise UpdateError(f"Couldn't install the update: {e.strerror or e}") from None
    finally:
        try:
            new.unlink(missing_ok=True)
        except OSError:
            pass


def clean_up(exe: Path) -> None:
    """Delete the previous version. It can take a moment to finish closing."""
    old = exe.with_name(exe.name + ".old")
    for _ in range(20):
        try:
            old.unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(1)


def restart(exe: Path, env: dict) -> None:
    subprocess.Popen([str(exe)], cwd=exe.parent, env=env)
