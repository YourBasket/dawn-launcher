import io
import json
import sys
import threading
import time
import zipfile

import pytest

sys.path[:0] = [str(__import__("pathlib").Path(__file__).parent), str(__import__("pathlib").Path(__file__).parents[1])]
from fake_drive import FakeDrive
from launcher import drive as drive_module
from launcher.drive import Cancelled, Drive, DriveError, parse_folder_id
from launcher.library import Library, find_launch_file, safe_name

EXT = ".bat" if sys.platform == "win32" else ".sh"


@pytest.fixture
def env(tmp_path, monkeypatch):
    fake = FakeDrive()
    monkeypatch.setattr(drive_module, "API_BASE", fake.url)
    monkeypatch.setattr(drive_module.time, "sleep", lambda s: None)
    yield fake, Library(tmp_path), Drive("good-key")
    fake.server.shutdown()


def zipped(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_folder_links():
    fid = "1AbCdEfGhIjKlMnOp_-x"
    assert parse_folder_id(f"https://drive.google.com/drive/u/0/folders/{fid}?usp=sharing") == fid
    assert parse_folder_id(f"https://drive.google.com/open?id={fid}") == fid
    assert parse_folder_id(fid) == fid
    assert parse_folder_id("hello") == ""


def test_each_folder_is_a_game(env):
    fake, lib, d = env
    for n in "ABC":
        fake.add("run" + EXT, fake.add(n, fake.root), b"x")
    fake.add("empty", fake.root)
    fake.add("notes.txt", fake.root, b"loose file")
    assert [g.name for g in lib.scan(d, fake.root)] == ["A", "B", "C"]


def test_update_downloads_only_changes_and_keeps_saves(env):
    fake, lib, d = env
    g = fake.add("Game", fake.root)
    exe = fake.add("Game" + EXT, g, b"v1")
    fake.add("big.pck", g, b"assets")
    sub = fake.add("data", g)
    old = fake.add("old.txt", sub, b"old")
    game, = lib.scan(d, fake.root)
    assert lib.state(game) == "new"
    lib.install(d, game)
    assert lib.state(game) == "ready"
    files = lib.files_dir(g)
    (files / "save.dat").write_text("level 9")

    fake.items[exe]["data"] = b"v2"
    del fake.items[old]
    fake.downloads.clear()
    game, = lib.scan(d, fake.root)
    assert lib.state(game) == "update"
    lib.install(d, game)
    assert fake.downloads == ["Game" + EXT]
    assert (files / ("Game" + EXT)).read_bytes() == b"v2"
    assert (files / "save.dat").read_text() == "level 9"
    assert not (files / "data").exists()
    assert lib.state(game) == "ready"
    assert not (lib.games_dir / g / "staging").exists()


def test_zip_game_with_details(env):
    fake, lib, d = env
    g = fake.add("zip-game", fake.root)
    z = fake.add("build.zip", g, zipped({"G/play" + EXT: "1", "G/gone.txt": "1"}))
    fake.add("launcher.json", g, json.dumps({"name": "Nice Name", "version": 2}).encode())
    game, = lib.scan(d, fake.root)
    assert game.name == "Nice Name"
    lib.install(d, game)
    assert lib.manifest(g)["launch"] == "G/play" + EXT
    assert not (lib.files_dir(g) / "build.zip").exists()
    fake.items[z]["data"] = zipped({"G/play" + EXT: "2"})
    game, = lib.scan(d, fake.root)
    lib.install(d, game)
    assert (lib.files_dir(g) / "G" / ("play" + EXT)).read_text() == "2"
    assert not (lib.files_dir(g) / "G/gone.txt").exists()


def test_switching_from_loose_files_to_zip(env):
    fake, lib, d = env
    g = fake.add("Game", fake.root)
    exe = fake.add("Game" + EXT, g, b"loose")
    fake.add("extra.zip", g, zipped({"Game" + EXT: "zipped"}))
    game, = lib.scan(d, fake.root)
    lib.install(d, game)
    assert (lib.files_dir(g) / "extra.zip").exists()
    del fake.items[exe]
    game, = lib.scan(d, fake.root)
    lib.install(d, game)
    assert (lib.files_dir(g) / ("Game" + EXT)).read_text() == "zipped"
    assert not (lib.files_dir(g) / "extra.zip").exists()


def test_files_cannot_escape_the_game_folder(env):
    fake, lib, d = env
    g = fake.add("Bad", fake.root)
    fake.add("../../evil.txt", g, b"x")
    game, = lib.scan(d, fake.root)
    lib.install(d, game)
    assert not list(lib.games_dir.parent.glob("evil.txt"))
    g2 = fake.add("BadZip", fake.root)
    fake.add("a.zip", g2, zipped({"../../evil.txt": "x"}))
    with pytest.raises(DriveError, match="unsafe"):
        lib.install(d, lib.scan(d, fake.root)[1])
    assert safe_name("..") == "_" and safe_name("nul.txt") == "_nul.txt"


def test_interrupted_update_is_repaired(env, monkeypatch):
    fake, lib, d = env
    g = fake.add("Game", fake.root)
    ids = [fake.add(n, g, b"1" + n.encode()) for n in ("a" + EXT, "b.txt")]
    lib.install(d, lib.scan(d, fake.root)[0])
    for i in ids:
        fake.items[i]["data"] += b"2"
    game, = lib.scan(d, fake.root)
    import launcher.library as m
    real, calls = m.os.replace, []

    def crash(src, dst):
        if "staging" in str(src) and "loose" in str(src):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("power cut")
        return real(src, dst)
    monkeypatch.setattr(m.os, "replace", crash)
    with pytest.raises(OSError):
        lib.install(d, game)
    monkeypatch.setattr(m.os, "replace", real)
    assert lib.state(game) == "update"
    lib.install(d, game)
    assert (lib.files_dir(g) / "b.txt").read_bytes() == b"1b.txt2"
    assert lib.state(game) == "ready"


def test_cancel_duplicates_docs_and_identical_files(env):
    fake, lib, d = env
    g = fake.add("Game", fake.root)
    fake.add("a.txt", g, b"older")
    fake.add("a.txt", g, b"newer")
    fake.add("same1", g, b"same")
    fake.add("same2", g, b"same")
    fake.add("A Google Doc", g, mime="application/vnd.google-apps.document")
    game, = lib.scan(d, fake.root)
    stop = threading.Event()
    stop.set()
    with pytest.raises(Cancelled):
        lib.install(d, game, cancel=stop)
    assert lib.state(game) == "new"
    lib.install(d, game)
    got = {p.name: p.read_bytes() for p in lib.files_dir(g).iterdir()}
    assert got == {"a.txt": b"newer", "same1": b"same", "same2": b"same"}


def test_clear_errors(env):
    fake, lib, d = env
    with pytest.raises(DriveError, match="API key"):
        lib.scan(Drive("wrong"), fake.root)
    with pytest.raises(DriveError, match="Anyone with the link"):
        lib.scan(d, "missing-folder")


def test_picks_the_right_program(monkeypatch):
    import launcher.library as m
    monkeypatch.setattr(m, "RUNNABLE", (".exe", ".bat"))
    files = ["UnityCrashHandler64.exe", "My Game.exe", "a.exe", "tools/x.exe", "My Game.console.exe"]
    assert find_launch_file(files, {}, "my-game") == "My Game.exe"
    assert find_launch_file(files, {"exe": "tools\\X.exe"}, "my-game") == "tools/x.exe"
    assert find_launch_file(["readme.txt"], {}, "g") == ""


def test_play_then_uninstall(env):
    fake, lib, d = env
    g = fake.add("Game", fake.root)
    script = b"@echo off\r\necho hi> ran.txt\r\n" if EXT == ".bat" else b"#!/bin/sh\necho hi > ran.txt\nsleep 1\n"
    fake.add("Game" + EXT, g, script)
    game, = lib.scan(d, fake.root)
    lib.install(d, game)
    lib.play(game)
    if EXT == ".sh":
        with pytest.raises(DriveError, match="Close"):
            lib.install(d, game)
    lib.running[g].wait(10)
    time.sleep(.1)
    assert (lib.files_dir(g) / "ran.txt").exists()
    assert [x.name for x in lib.installed()] == ["Game"]
    lib.uninstall(g)
    assert lib.state(game) == "new"


def test_launcher_update(tmp_path, monkeypatch):
    import functools
    import hashlib
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from launcher import updater
    latest = tmp_path / "web/me/app/releases/latest/download"
    files = tmp_path / "web/me/app/releases/download/build-7"
    latest.mkdir(parents=True)
    files.mkdir(parents=True)
    (files / "DawnLauncher.exe").write_bytes(b"new launcher")
    info = {"build": 7, "size": 12, "sha256": hashlib.sha256(b"new launcher").hexdigest(), "notes": "Hi"}
    (latest / "version.json").write_text(json.dumps(info))
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 functools.partial(SimpleHTTPRequestHandler, directory=tmp_path / "web"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(updater, "GITHUB", f"http://127.0.0.1:{server.server_port}")
    exe = tmp_path / "My Launcher.exe"
    exe.write_bytes(b"old launcher")

    assert updater.find_update("me/app", 7) is None
    update = updater.find_update("me/app", 6)
    update.sha256 = "0" * 64
    with pytest.raises(DriveError, match="download correctly"):
        updater.install_update(update, exe)
    assert exe.read_bytes() == b"old launcher"
    stop = threading.Event()
    stop.set()
    assert not updater.install_update(update, exe, cancel=stop)

    assert updater.install_update(updater.find_update("me/app", 6), exe)
    assert exe.read_bytes() == b"new launcher"
    updater.clean_up(exe)
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["My Launcher.exe"]
    server.shutdown()


def test_rename_keeps_installed_games(tmp_path):
    from launcher.config import _renamed
    (tmp_path / "Old").mkdir()
    (tmp_path / "Old/settings.json").write_text("{}")
    assert (_renamed(tmp_path, "Old", "New") / "settings.json").exists()
    assert not (tmp_path / "Old").exists()
