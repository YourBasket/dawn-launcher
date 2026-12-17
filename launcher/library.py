"""Finds games in Drive, installs them, keeps them updated, and starts them.

On disk:
  games/<drive folder id>/files/          the game itself
  games/<drive folder id>/manifest.json   what the launcher put there
  games/<drive folder id>/staging/        downloads in progress
"""
import os
import re
import shutil
import subprocess
import sys
import webbrowser
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .config import read_json, write_json
from .drive import FOLDER, Cancelled, Drive, DriveError

INFO_FILE = "launcher.json"
COVERS = ("cover.png", "cover.jpg", "cover.jpeg", "cover.webp")
RUNNABLE = (".exe", ".bat") if sys.platform == "win32" else (".x86_64", ".arm64", ".appimage", ".sh")
NOT_THE_GAME = re.compile(r"unitycrashhandler|crashpad|unins\d|redist|dxwebsetup|\.console\.exe$", re.I)
RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)


@dataclass
class RemoteFile:
    path: str
    id: str
    md5: str
    size: int


@dataclass
class Game:
    id: str
    folder: str
    files: list[RemoteFile] = field(default_factory=list)
    info: dict = field(default_factory=dict)
    cover: str = ""
    in_drive: bool = True

    @property
    def name(self) -> str:
        return text(self.info, "name") or self.folder

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def source(self) -> dict:
        return {f.path: f.md5 for f in self.files}


def text(info: dict, key: str) -> str:
    value = info.get(key, "")
    return str(value).strip() if isinstance(value, (str, int, float)) else ""


def safe_name(name: str) -> str:
    """Drive allows names Windows doesn't, including slashes and '..'."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(". ")
    if RESERVED.match(name):
        name = "_" + name
    return name or "_"


def safe_zip_path(name: str) -> str:
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts:
        raise DriveError("This game's zip has unsafe file paths in it, so it wasn't installed.")
    return "/".join(safe_name(p) for p in parts)


def find_launch_file(paths, info: dict, folder: str) -> str:
    """Use "exe" from launcher.json, or guess the most likely file."""
    paths = list(paths)
    wanted = text(info, "exe").replace("\\", "/").lower()
    if wanted:
        for p in paths:
            if p.lower() == wanted:
                return p

    def squash(s):
        return re.sub(r"[^a-z0-9]", "", s.lower())

    def rank(p):
        pure = PurePosixPath(p)
        return len(pure.parts), squash(pure.stem) != squash(folder), len(p), p

    programs = [p for p in paths if p.lower().endswith(RUNNABLE) and not NOT_THE_GAME.search(p)]
    pages = [p for p in paths if PurePosixPath(p).name.lower() == "index.html"]
    return min(programs or pages, key=rank, default="")


def clean_env() -> dict:
    """Stop the packaged launcher's own libraries leaking into what it starts."""
    env = {k: v for k, v in os.environ.items() if k not in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH")}
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        elif "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


class Library:
    def __init__(self, home: Path):
        self.games_dir = home / "games"
        self.cache = home / "cache"
        self.running: dict[str, subprocess.Popen] = {}

    # ---- looking things up -------------------------------------------------

    def files_dir(self, game_id: str) -> Path:
        return self.games_dir / game_id / "files"

    def manifest(self, game_id: str) -> dict:
        return read_json(self.games_dir / game_id / "manifest.json")

    def state(self, game: Game) -> str:
        """'new', 'update' or 'ready'."""
        m = self.manifest(game.id)
        if not m:
            return "new"
        if m.get("incomplete"):
            return "update"
        return "update" if game.in_drive and m["source"] != game.source else "ready"

    def installed(self) -> list[Game]:
        """Installed games, from disk alone, so the launcher works offline."""
        games = []
        for path in sorted(self.games_dir.glob("*/manifest.json")):
            m = read_json(path)
            if m:
                games.append(Game(path.parent.name, m["folder"], info=m.get("info", {}),
                                  cover=str(self.cache / Path(m["cover"]).name) if m.get("cover") else "",
                                  in_drive=False))
        return games

    def scan(self, drive: Drive, root_id: str) -> list[Game]:
        """Every subfolder of the main folder that has files in it is a game."""
        drive.check_folder(root_id)
        games = []
        for entry in drive.children(root_id):
            if entry["mimeType"] != FOLDER:
                continue
            game = Game(entry["id"], entry["name"])
            self._walk(drive, entry["id"], "", game.files, set())
            if not game.files:
                continue
            game.files.sort(key=lambda f: f.path)
            top = {f.path.lower(): f for f in game.files}
            if INFO_FILE in top and top[INFO_FILE].size < 1_000_000:
                game.info = read_json(self._cached(drive, top[INFO_FILE]))
            for name in COVERS:
                if name in top and top[name].size < 20_000_000:
                    game.cover = str(self._cached(drive, top[name]))
                    break
            games.append(game)
        return games

    def _walk(self, drive, folder_id, prefix, out, seen):
        # Drive allows two files with the same name; the newest one wins.
        entries = sorted(drive.children(folder_id), key=lambda e: e.get("modifiedTime", ""), reverse=True)
        for e in entries:
            path = prefix + safe_name(e["name"])
            if e["mimeType"] == FOLDER:
                self._walk(drive, e["id"], path + "/", out, seen)
            elif "md5Checksum" in e and path.lower() not in seen:  # Google Docs have no checksum
                seen.add(path.lower())
                out.append(RemoteFile(path, e["id"], e["md5Checksum"], int(e.get("size", 0))))

    def _cached(self, drive, f: RemoteFile) -> Path:
        path = self.cache / f.md5
        if not path.exists():
            drive.download(f.id, f.md5, path)
        return path

    # ---- installing and updating -------------------------------------------

    def install(self, drive: Drive, game: Game, on_progress=lambda done, total: None, cancel=None) -> None:
        """Install or update. Only changed files are downloaded, and files the
        game made itself (like saves) are never touched."""
        if self.is_running(game.id):
            raise DriveError(f"Close {game.name} first, then update it.")
        home, target = self.games_dir / game.id, self.files_dir(game.id)
        downloads, unpacked = home / "staging" / "downloads", home / "staging" / "unpacked"
        old = self.manifest(game.id)
        # After an interrupted update we can't be sure which files are right.
        old_source = {} if old.get("incomplete") else old.get("source", {})
        old_outputs = old.get("outputs", {})

        def is_current(f):
            made = old_outputs.get(f.path)
            return (old_source.get(f.path) == f.md5 and made is not None
                    and all((target / p).is_file() for p in made))

        archive = self._archive(game)
        # Whether a file is unpacked or loose can change when other files do.
        if old.get("archive", "") != (archive.path if archive else ""):
            old_source = {}
        changed = [f for f in game.files if not is_current(f)]
        total = sum(f.size for f in changed)
        done = 0

        def add(n):
            nonlocal done
            done += n
            on_progress(done, total)

        home.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(home).free < total * (2 if archive in changed else 1) + 50_000_000:
            raise DriveError(f"Not enough disk space for {game.name}.")

        on_progress(0, total)
        for f in changed:
            if cancel is not None and cancel.is_set():
                raise Cancelled
            saved = downloads / f.md5
            if saved.exists():  # left over from a download that was stopped
                add(f.size)
            else:
                drive.download(f.id, f.md5, saved, add, cancel)

        # Work out every file to put in place: {path in game: where it is now}
        outputs = {f.path: old_outputs[f.path] for f in game.files if f not in changed}
        moves = {}
        loose = {f.path.lower() for f in game.files if f is not archive}
        for f in changed:
            if f is archive:
                shutil.rmtree(unpacked, ignore_errors=True)
                names = self._unpack(downloads / f.md5, unpacked, loose, cancel)
                outputs[f.path] = names
                moves.update({n: unpacked / n for n in names})
            else:
                outputs[f.path] = [f.path]
                saved = downloads / f.md5
                # Two identical files share one download, so copy rather than move.
                copy = home / "staging" / "loose" / f.path
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(saved, copy)
                moves[f.path] = copy

        keep = {p.lower() for names in outputs.values() for p in names}
        stale = [p for names in old_outputs.values() for p in names if p.lower() not in keep]
        self._check_unlocked(target, [*moves, *stale], game.name)

        manifest = {
            "folder": game.folder, "info": game.info, "cover": game.cover,
            "source": game.source, "outputs": outputs, "archive": archive.path if archive else "",
            "launch": find_launch_file([p for names in outputs.values() for p in names], game.info, game.folder),
        }
        # Marked incomplete while files move, so a crash here gets repaired.
        everything = {**old_outputs, **{k: sorted({*v, *old_outputs.get(k, [])}) for k, v in outputs.items()}}
        write_json(home / "manifest.json", {**manifest, "outputs": everything, "incomplete": True})
        for p in stale:
            (target / p).unlink(missing_ok=True)
            self._prune(target, (target / p).parent)
        for p, src in moves.items():
            (target / p).parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, target / p)
        write_json(home / "manifest.json", manifest)
        shutil.rmtree(home / "staging", ignore_errors=True)

    @staticmethod
    def _archive(game: Game):
        """A lone zip with no program beside it is the game, so unpack it."""
        zips = [f for f in game.files if "/" not in f.path and f.path.lower().endswith(".zip")]
        programs = [f for f in game.files if f.path.lower().endswith((*RUNNABLE, ".exe", "index.html"))]
        return zips[0] if len(zips) == 1 and not programs else None

    @staticmethod
    def _unpack(archive: Path, dest: Path, skip: set, cancel) -> list[str]:
        names, seen = [], set(skip)
        try:
            with zipfile.ZipFile(archive) as z:
                if sum(i.file_size for i in z.infolist()) + 50_000_000 > shutil.disk_usage(archive.parent).free:
                    raise DriveError("Not enough disk space to unpack this game.")
                for item in z.infolist():
                    if cancel is not None and cancel.is_set():
                        raise Cancelled
                    if item.is_dir():
                        continue
                    name = safe_zip_path(item.filename)
                    if not name or name.lower() in seen:
                        continue
                    seen.add(name.lower())
                    (dest / name).parent.mkdir(parents=True, exist_ok=True)
                    with z.open(item) as src, open(dest / name, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    names.append(name)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise DriveError("This game's zip is damaged, password-protected, or an unsupported type.") from None
        return names

    @staticmethod
    def _check_unlocked(target: Path, paths, name: str) -> None:
        """Windows locks files in use. Find out before changing anything."""
        for p in paths:
            if (target / p).is_file():
                try:
                    with open(target / p, "r+b"):
                        pass
                except PermissionError:
                    raise DriveError(f"{name} looks like it's still open. Close it, then update.") from None

    @staticmethod
    def _prune(top: Path, folder: Path) -> None:
        while folder != top and top in folder.parents:
            try:
                folder.rmdir()
            except OSError:
                return
            folder = folder.parent

    def uninstall(self, game_id: str) -> None:
        if self.is_running(game_id):
            raise DriveError("Close the game before uninstalling it.")
        home = self.games_dir / game_id
        if home.exists():
            shutil.rmtree(home)

    # ---- playing -----------------------------------------------------------

    def is_running(self, game_id: str) -> bool:
        process = self.running.get(game_id)
        return process is not None and process.poll() is None

    def play(self, game: Game) -> None:
        launch = self.manifest(game.id).get("launch", "")
        path = (self.files_dir(game.id) / launch).resolve()
        if not launch or not path.is_file():
            raise DriveError(f"Couldn't find a program to start in {game.name}. Add a {INFO_FILE} file with "
                             'an "exe" line to its Drive folder.')
        if path.suffix.lower() == ".html":
            webbrowser.open(path.as_uri())
            return
        try:
            if sys.platform != "win32":
                path.chmod(path.stat().st_mode | 0o111)
            self.running[game.id] = subprocess.Popen([str(path)], cwd=path.parent, env=clean_env())
        except OSError as e:
            if getattr(e, "winerror", None) == 740:  # the game asks for admin rights
                os.startfile(path, cwd=str(path.parent))
                return
            raise DriveError(f"{game.name} wouldn't start: {e.strerror or e}") from None
