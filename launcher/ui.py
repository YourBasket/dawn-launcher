"""The launcher window."""
import hashlib
import queue
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPainterPath, QPixmap, QPolygonF
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import config, updater
from .drive import Cancelled, Drive, DriveError, parse_folder_id
from .library import Game, Library, clean_env, text

CHECK_EVERY_MS = 5 * 60 * 1000
INK, PANEL, LINE, TEXT, MUTED, GOLD = "#171a24", "#1f2330", "#333a4d", "#eef0f6", "#a3abbf", "#ffc84a"

STYLE = f"""
* {{ color: {TEXT}; font-size: 14px; }}
QMainWindow, QDialog, QMessageBox, #page {{ background: {INK}; }}
QLabel, QCheckBox {{ background: transparent; }}
#sidebar {{ background: {PANEL}; }}
#brand {{ font-size: 17px; font-weight: 700; }}
#title {{ font-size: 32px; font-weight: 700; }}
#muted, #footer {{ color: {MUTED}; }}
#footer {{ font-size: 12px; }}
#error {{ color: #ff9d8a; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ border-radius: 8px; margin: 1px 0; }}
QListWidget::item:hover {{ background: #282d3d; }}
QListWidget::item:selected {{ background: #343b50; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 2px solid {MUTED}; border-radius: 5px; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border-color: {GOLD}; }}
QCheckBox::indicator:focus {{ border-color: {TEXT}; }}
QPushButton {{ background: #2c3244; border: 1px solid {LINE}; border-radius: 8px; padding: 9px 16px; }}
QPushButton:hover {{ background: #384058; }}
QPushButton:focus {{ border-color: {GOLD}; }}
QPushButton:disabled {{ color: #7b8398; background: #232838; }}
#main {{ background: {GOLD}; color: #221a05; border-color: {GOLD}; font-size: 17px; font-weight: 700; padding: 12px 40px; }}
#main:hover {{ background: #ffd876; }}
#main:focus {{ border: 2px solid {TEXT}; }}
#main:disabled {{ background: #4a4636; border-color: #4a4636; color: #b5ae98; }}
QLineEdit {{ background: #11141c; border: 1px solid {LINE}; border-radius: 8px; padding: 10px; }}
QLineEdit:focus {{ border-color: {GOLD}; }}
QProgressBar {{ background: #2c3244; border: none; border-radius: 4px; }}
QProgressBar::chunk {{ background: {GOLD}; border-radius: 4px; }}
#banner {{ background: #3a3322; border-bottom: 1px solid #6b5a2c; }}
#bannertitle {{ font-weight: 700; }}
#update {{ background: {GOLD}; color: #221a05; border-color: {GOLD}; font-weight: 700; }}
#update:hover {{ background: #ffd876; }}
#update:focus {{ border: 2px solid {TEXT}; }}
#update:disabled {{ background: #5a5136; border-color: #5a5136; color: #cfc6a8; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: #444c63; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


def label(value="", name="", wrap=False) -> QLabel:
    w = QLabel(value)
    w.setTextFormat(Qt.PlainText)  # names come from Drive; never treat them as HTML
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def megabytes(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{max(n / 1e3, 0.1):.1f} KB"


def paint_cover(p: QPainter, rect: QRectF, game: Game, cover: QPixmap) -> None:
    """The game's cover, or a pattern generated from its Drive ID."""
    if not cover.isNull():
        scale = max(rect.width() / cover.width(), rect.height() / cover.height())
        w, h = rect.width() / scale, rect.height() / scale
        p.drawPixmap(rect, cover, QRectF((cover.width() - w) / 2, (cover.height() - h) / 2, w, h))
        return
    seed = hashlib.md5(game.id.encode()).digest()
    hue = seed[0] * 360 // 256
    p.fillRect(rect, QColor.fromHsl(hue, 105, 70))
    p.setPen(Qt.NoPen)
    size = rect.height() / 2
    columns = int(rect.width() / size) + 1
    for i in range(columns * 2):
        b = seed[i % 15 + 1] + i * 37
        x, y = rect.x() + i % columns * size, rect.y() + i // columns * size
        p.setBrush(QColor.fromHsl((hue + b % 3 * 22) % 360, 115, 82 + b % 5 * 13))
        corners = [QPointF(x, y), QPointF(x + size, y), QPointF(x + size, y + size), QPointF(x, y + size)]
        if b % 4 < 3:
            p.drawPolygon(QPolygonF([c for n, c in enumerate(corners) if n != b // 4 % 4]))
        else:
            p.drawEllipse(QRectF(x, y, size, size))


class Cover(QWidget):
    def __init__(self, radius=0):
        super().__init__()
        self.radius, self.game, self.pixmap = radius, None, QPixmap()

    def show_game(self, game: Game):
        if self.game is None or (game.id, game.cover) != (self.game.id, self.game.cover):
            self.pixmap = QPixmap(game.cover) if game.cover else QPixmap()
        self.game = game
        self.update()

    def paintEvent(self, _):
        if not self.game:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self.radius, self.radius)
        p.setClipPath(path)
        paint_cover(p, QRectF(self.rect()), self.game, self.pixmap)


class Row(QWidget):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.cover = Cover(6)
        self.cover.setFixedSize(40, 40)
        self.name, self.status = label(), label(name="footer")
        for w in (self.name, self.status):
            w.setMinimumWidth(1)
        box = QVBoxLayout()
        box.setSpacing(0)
        box.addWidget(self.name)
        box.addWidget(self.status)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 7, 8, 7)
        row.setSpacing(11)
        row.addWidget(self.cover)
        row.addLayout(box, 1)


class Worker(QObject):
    """Does all network and disk work on one background thread, in order."""
    scanned = Signal(object)
    scan_failed = Signal(str)
    progress = Signal(str, object, object)
    finished = Signal(str, str)  # game id, error ('' if it worked)

    def __init__(self, library: Library):
        super().__init__()
        self.library, self.jobs = library, queue.Queue()
        self.closing = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while (job := self.jobs.get()) is not None:
            kind, *args = job
            (self._scan if kind == "scan" else self._install)(*args)

    @staticmethod
    def _explain(e: Exception) -> str:
        return str(e) if isinstance(e, DriveError) else f"Something went wrong: {e}"

    def _scan(self, drive, folder):
        try:
            self.scanned.emit((folder, self.library.scan(drive, folder)))
        except Exception as e:
            self.scan_failed.emit(self._explain(e))

    def _install(self, drive, game, cancel):
        last = -1

        def report(done, total):
            nonlocal last
            if self.closing.is_set():
                raise Cancelled
            step = done * 200 // total if total else 200
            if step != last:
                last = step
                self.progress.emit(game.id, done, total)
        try:
            self.library.install(drive, game, report, cancel)
            self.finished.emit(game.id, "")
        except Cancelled:
            self.finished.emit(game.id, "cancelled")
        except Exception as e:
            self.finished.emit(game.id, self._explain(e))

    def stop(self):
        self.closing.set()
        self.jobs.put(None)
        self.thread.join(5)


class UpdateBanner(QFrame):
    """Says a new launcher version is out, and installs it."""
    found = Signal(object)
    percent = Signal(int)
    failed = Signal(str)
    installed = Signal()

    def __init__(self):
        super().__init__(objectName="banner")
        given = config.built_in()
        self.repo, self.build = text(given, "repo"), int(given.get("build") or 0)
        self.exe = Path(sys.executable)
        self.enabled = bool(getattr(sys, "frozen", False) and self.repo and self.build)
        self.available, self.dismissed, self.busy = None, 0, False
        self.closing = threading.Event()
        self.title = label(f"A new version of {config.APP_NAME} is ready", "bannertitle", wrap=True)
        self.notes = label(wrap=True)
        self.later = QPushButton("Later")
        self.later.clicked.connect(self.dismiss)
        self.button = QPushButton("Update now", objectName="update")
        self.button.clicked.connect(self.install)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(self.title)
        words.addWidget(self.notes)
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 14, 24, 14)
        row.setSpacing(10)
        row.addLayout(words, 1)
        row.addWidget(self.later)
        row.addWidget(self.button)
        self.found.connect(self.offer)
        self.percent.connect(lambda n: self.button.setText(f"Updating {n}%"))
        self.failed.connect(self.on_failed)
        self.hide()
        if self.enabled:
            threading.Thread(target=updater.clean_up, args=(self.exe,), daemon=True).start()

    def check(self):
        if self.enabled and not self.busy:
            threading.Thread(target=self._check, daemon=True).start()

    def _check(self):
        try:
            if update := updater.find_update(self.repo, self.build):
                self.found.emit(update)
        except Exception:
            pass  # offline or GitHub is down: the next check will find it

    def offer(self, update):
        if self.busy or update.build == self.dismissed:
            return
        self.available = update
        line = update.notes.splitlines()[0] if update.notes else ""
        self.notes.setText(line if len(line) <= 140 else line[:139] + "…")
        self.notes.setVisible(bool(line))
        self.show()

    def dismiss(self):
        self.dismissed = self.available.build
        self.hide()

    def install(self):
        self.busy = True
        self.button.setEnabled(False)
        self.later.setEnabled(False)
        self.button.setText("Updating 0%")
        threading.Thread(target=self._install, args=(self.available,), daemon=True).start()

    def _install(self, update):
        last = -1

        def report(n):
            nonlocal last
            if n != last:
                last = n
                self.percent.emit(n)
        try:
            if updater.install_update(update, self.exe, report, self.closing):
                self.installed.emit()
        except Exception as e:
            self.failed.emit(str(e))

    def on_failed(self, message):
        self.busy = False
        self.button.setText("Try again")
        self.button.setEnabled(True)
        self.later.setEnabled(True)
        self.notes.setText(message)
        self.notes.show()


class Settings(QDialog):
    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(520)
        self.folder = QLineEdit(settings["folder"])
        self.folder.setPlaceholderText("https://drive.google.com/drive/folders/…")
        self.key = QLineEdit(settings["api_key"])
        self.key.setEchoMode(QLineEdit.Password)
        self.auto = QCheckBox("Update installed games automatically")
        self.auto.setChecked(bool(settings["auto_update"]))
        self.error = label(name="error", wrap=True)
        self.error.hide()
        save, cancel = QPushButton("Save"), QPushButton("Cancel")
        save.setDefault(True)
        save.clicked.connect(self.check)
        cancel.clicked.connect(self.reject)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 24, 24, 24)
        box.setSpacing(8)
        for caption, w in (("Google Drive folder link", self.folder), ("Google API key", self.key)):
            c = label(caption)
            c.setBuddy(w)
            box.addWidget(c)
            box.addWidget(w)
            box.addSpacing(8)
        box.addWidget(self.auto)
        box.addWidget(self.error)
        box.addSpacing(12)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        box.addLayout(buttons)

    def check(self):
        problem = ("That doesn't look like a Drive folder link." if not parse_folder_id(self.folder.text())
                   else "Add a Google API key. The README shows how to get one." if not self.key.text().strip() else "")
        self.error.setText(problem)
        self.error.setVisible(bool(problem))
        if not problem:
            self.accept()

    def values(self) -> dict:
        return {"folder": self.folder.text().strip(), "api_key": self.key.text().strip(),
                "auto_update": self.auto.isChecked()}


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setWindowTitle(config.APP_NAME)
        self.resize(1040, 680)
        self.setMinimumSize(760, 520)
        self.settings = config.load_settings()
        self.library = Library(config.data_dir())
        self.games: dict[str, Game] = {g.id: g for g in self.library.installed()}
        self.states = {i: self.library.state(g) for i, g in self.games.items()}
        self.active: dict[str, threading.Event] = {}   # queued or downloading
        self.amounts: dict[str, tuple] = {}
        self.errors: dict[str, str] = {}
        self.was_running: set[str] = set()
        self.scanning, self.scanned_once, self.scan_error = False, False, ""
        self.restart = False

        self._build()
        self.worker = Worker(self.library)
        self.worker.scanned.connect(self.on_scanned)
        self.worker.scan_failed.connect(self.on_scan_failed)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_finished)
        self.refresh_list()

        self.check_timer = QTimer(self, interval=CHECK_EVERY_MS)
        self.check_timer.timeout.connect(self.check)
        self.check_timer.timeout.connect(self.banner.check)
        self.check_timer.start()
        self.play_timer = QTimer(self, interval=1500)
        self.play_timer.timeout.connect(self.watch_running)
        self.play_timer.start()
        self.check()
        self.banner.check()

    # ---- layout ------------------------------------------------------------

    def _build(self):
        side = QFrame(objectName="sidebar")
        side.setFixedWidth(270)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setAccessibleName("Games")
        self.list.currentItemChanged.connect(lambda *_: self.show_game())
        self.footer = label(name="footer", wrap=True)
        self.check_button = QPushButton("Check for updates")
        self.check_button.clicked.connect(self.check)
        settings = QPushButton("Settings")
        settings.clicked.connect(self.open_settings)
        s = QVBoxLayout(side)
        s.setContentsMargins(14, 20, 14, 16)
        s.setSpacing(10)
        s.addWidget(label(config.APP_NAME, "brand"))
        s.addWidget(self.list, 1)
        s.addWidget(self.footer)
        s.addWidget(self.check_button)
        s.addWidget(settings)

        # A page for when there's no game to show
        self.empty_title, self.empty_text = label(name="title", wrap=True), label(name="muted", wrap=True)
        self.empty_button = QPushButton("Open settings", objectName="main")
        self.empty_button.clicked.connect(self.open_settings)
        empty = QWidget()
        e = QVBoxLayout(empty)
        e.setContentsMargins(56, 40, 56, 40)
        e.setSpacing(12)
        e.addStretch()
        e.addWidget(self.empty_title)
        e.addWidget(self.empty_text)
        e.addSpacing(8)
        e.addWidget(self.empty_button, 0, Qt.AlignLeft)
        e.addStretch()

        # The selected game's page
        self.cover = Cover()
        self.cover.setFixedHeight(280)
        self.title = label(name="title", wrap=True)
        self.meta = label(name="muted", wrap=True)
        self.main = QPushButton(objectName="main")
        self.main.clicked.connect(self.main_action)
        self.folder_button = QPushButton("Open folder")
        self.folder_button.clicked.connect(self.open_folder)
        self.remove_button = QPushButton("Uninstall")
        self.remove_button.clicked.connect(self.uninstall)
        self.bar = QProgressBar(textVisible=False)
        self.bar.setFixedHeight(8)
        self.note = label(name="muted", wrap=True)
        self.error = label(name="error", wrap=True)
        self.about = label(wrap=True)
        self.about.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.about.setTextInteractionFlags(Qt.TextSelectableByMouse)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        for b in (self.main, self.folder_button, self.remove_button):
            buttons.addWidget(b)
        buttons.addStretch()
        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(36, 26, 36, 30)
        b.setSpacing(8)
        b.addWidget(self.title)
        b.addWidget(self.meta)
        b.addSpacing(10)
        b.addLayout(buttons)
        for w in (self.bar, self.note, self.error):
            b.addWidget(w)
        b.addSpacing(10)
        b.addWidget(self.about)
        b.addStretch()
        game = QWidget()
        g = QVBoxLayout(game)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(0)
        g.addWidget(self.cover)
        g.addWidget(body, 1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(game)

        self.pages = QStackedWidget()
        self.pages.addWidget(empty)
        self.pages.addWidget(scroll)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(side)
        self.banner = UpdateBanner()
        self.banner.installed.connect(self.restart_updated)
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.banner)
        right.addWidget(self.pages, 1)
        row.addLayout(right, 1)

    # ---- showing things ----------------------------------------------------

    def current(self) -> Game | None:
        item = self.list.currentItem()
        return self.games.get(item.data(Qt.UserRole)) if item else None

    def status(self, game: Game) -> str:
        if game.id in self.active:
            done, total = self.amounts.get(game.id, (0, 0))
            verb = "Installing" if self.states[game.id] == "new" else "Updating"
            return f"{verb} {done * 100 // total}%" if total else "Waiting to download"
        if self.library.is_running(game.id):
            return "Playing"
        if game.id in self.errors:
            return "Needs attention"
        return {"new": "Not installed", "update": "Update available", "ready": "Ready to play"}[self.states[game.id]]

    def refresh_list(self):
        chosen = self.current()
        self.list.blockSignals(True)
        self.list.clear()
        for game in sorted(self.games.values(), key=lambda g: g.name.lower()):
            item, row = QListWidgetItem(self.list), Row()
            item.setData(Qt.UserRole, game.id)
            item.setData(Qt.AccessibleTextRole, game.name)
            item.setToolTip("")
            size = row.sizeHint()
            size.setWidth(0)
            size.setHeight(56)
            item.setSizeHint(size)
            self.list.setItemWidget(item, row)
            if chosen and chosen.id == game.id:
                self.list.setCurrentItem(item)
        if self.list.count() and not self.list.currentItem():
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self.refresh()

    def refresh(self):
        for i in range(self.list.count()):
            item = self.list.item(i)
            game, row = self.games[item.data(Qt.UserRole)], self.list.itemWidget(item)
            row.cover.show_game(game)
            room = 270 - 28 - 16 - 40 - 11 - 12
            row.name.setText(row.name.fontMetrics().elidedText(game.name, Qt.ElideRight, room))
            row.status.setText(self.status(game))
        self.check_button.setEnabled(not self.scanning and self.is_set_up())
        self.check_button.setText("Checking…" if self.scanning else "Check for updates")
        self.footer.setText(self.scan_error)
        self.footer.setVisible(bool(self.scan_error) and bool(self.games))
        self.show_game()

    def is_set_up(self) -> bool:
        return bool(parse_folder_id(self.settings["folder"]) and self.settings["api_key"])

    def show_game(self):
        game = self.current()
        if not game:
            if not self.is_set_up():
                title, body = "Connect your Drive folder", "Each folder inside it becomes a game here."
            elif self.scan_error:
                title, body = "Couldn't load your games", self.scan_error
            elif not self.scanned_once:
                title, body = "Looking for games…", "Reading your Google Drive folder."
            else:
                title = "No games yet"
                body = "Add a folder with a game in it to your Drive folder, then check for updates."
            self.empty_title.setText(title)
            self.empty_text.setText(body)
            self.empty_button.setVisible(not self.is_set_up() or bool(self.scan_error))
            self.pages.setCurrentIndex(0)
            return
        state, busy = self.states[game.id], game.id in self.active
        playing = self.library.is_running(game.id)
        done, total = self.amounts.get(game.id, (0, 0))
        version = text(game.info, "version")
        facts = [f"Version {version}" if version else "", text(game.info, "author"),
                 megabytes(game.size) if game.in_drive and game.size else ""]
        self.cover.show_game(game)
        self.title.setText(game.name)
        self.meta.setText("  ·  ".join(f for f in facts if f))
        self.meta.setVisible(any(facts))
        self.about.setText(text(game.info, "description"))
        self.main.setText("Cancel" if busy else "Playing" if playing else
                          {"new": "Install", "update": "Update", "ready": "Play"}[state])
        self.main.setEnabled(not playing and not (state != "ready" and not busy and not game.in_drive))
        self.folder_button.setVisible(state != "new")
        self.remove_button.setVisible(state != "new")
        self.remove_button.setEnabled(not busy and not playing)
        self.bar.setVisible(busy)
        self.bar.setValue(done * 100 // total if total else 0)
        note = ""
        if busy:
            note = f"{megabytes(done)} of {megabytes(total)}" if total else "Waiting to download"
        elif playing and state == "update":
            note = "An update will install when you close the game."
        elif not game.in_drive and self.scanned_once:
            note = "This game is no longer in the Drive folder. You can keep playing the copy you have."
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.error.setText(self.errors.get(game.id, ""))
        self.error.setVisible(game.id in self.errors)
        self.pages.setCurrentIndex(1)

    # ---- checking and downloading ------------------------------------------

    def drive(self) -> Drive:
        return Drive(self.settings["api_key"])

    def check(self):
        if self.scanning or not self.is_set_up():
            return
        self.scanning = True
        self.worker.jobs.put(("scan", self.drive(), parse_folder_id(self.settings["folder"])))
        self.refresh()

    def on_scanned(self, result):
        folder, found = result
        self.scanning = False
        if folder != parse_folder_id(self.settings["folder"]):  # changed while we were looking
            return self.check()
        self.scan_error, self.scanned_once = "", True
        self.games = {g.id: g for g in [*self.library.installed(), *found]}
        for i in self.active:  # a download still waiting for a game that's gone
            if i not in self.games:
                self.active[i].set()
        self.states = {i: self.library.state(g) for i, g in self.games.items()}
        self.errors = {}
        self.refresh_list()
        self.auto_update()

    def on_scan_failed(self, message):
        self.scanning, self.scan_error = False, message
        self.refresh()

    def auto_update(self):
        if self.settings["auto_update"]:
            for i, game in self.games.items():
                if (self.states[i] == "update" and game.in_drive and i not in self.errors
                        and not self.library.is_running(i)):
                    self.download(game)

    def download(self, game: Game):
        if game.id in self.active:
            return
        self.errors.pop(game.id, None)
        self.amounts.pop(game.id, None)
        self.active[game.id] = cancel = threading.Event()
        self.worker.jobs.put(("install", self.drive(), game, cancel))
        self.refresh()

    def on_progress(self, game_id, done, total):
        self.amounts[game_id] = (done, total)
        self.refresh()

    def on_finished(self, game_id, error):
        self.active.pop(game_id, None)
        self.amounts.pop(game_id, None)
        if game_id in self.games:
            self.states[game_id] = self.library.state(self.games[game_id])
            if error and error != "cancelled":
                self.errors[game_id] = error
        self.refresh()

    # ---- buttons -----------------------------------------------------------

    def main_action(self):
        game = self.current()
        if not game:
            return
        if game.id in self.active:
            self.active[game.id].set()
            self.main.setEnabled(False)
        elif self.states[game.id] == "ready":
            try:
                self.errors.pop(game.id, None)
                self.library.play(game)
                self.was_running.add(game.id)
            except DriveError as e:
                self.errors[game.id] = str(e)
            self.refresh()
        else:
            self.download(game)

    def watch_running(self):
        closed = {i for i in self.was_running if not self.library.is_running(i)}
        if closed:
            self.was_running -= closed
            self.refresh()
            self.auto_update()  # anything that was waiting for the game to close

    def open_folder(self):
        if game := self.current():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.library.files_dir(game.id))))

    def uninstall(self):
        game = self.current()
        if not game:
            return
        box = QMessageBox(QMessageBox.NoIcon, "Uninstall", f"Uninstall {game.name}?", parent=self)
        box.setTextFormat(Qt.PlainText)
        box.setInformativeText("This deletes its whole folder, including any saves the game keeps in there.")
        yes = box.addButton("Uninstall", QMessageBox.DestructiveRole)
        box.setDefaultButton(box.addButton("Keep it", QMessageBox.RejectRole))
        box.exec()
        if box.clickedButton() is not yes or game.id in self.active:
            return
        try:
            self.library.uninstall(game.id)
        except (DriveError, OSError) as e:
            self.errors[game.id] = str(e) if isinstance(e, DriveError) else f"Couldn't remove everything: {e.strerror}"
        if game.in_drive or self.library.manifest(game.id):
            self.states[game.id] = self.library.state(game)
        else:
            self.games.pop(game.id, None)
        self.refresh_list()

    def open_settings(self):
        dialog = Settings(self.settings, self)
        if dialog.exec():
            self.settings = dialog.values()
            config.save_settings(self.settings)
            self.scan_error, self.scanned_once = "", False
            self.refresh()
            self.check()

    def restart_updated(self):
        self.restart = True
        self.close()

    def closeEvent(self, event):
        self.banner.closing.set()
        for cancel in self.active.values():
            cancel.set()
        self.worker.stop()
        event.accept()


def app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(GOLD))
    p.drawRoundedRect(2, 2, 60, 60, 15, 15)
    p.setBrush(QColor(INK))
    p.drawPolygon(QPolygonF([QPointF(24, 17), QPointF(24, 47), QPointF(49, 32)]))
    p.end()
    return QIcon(pixmap)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI" if sys.platform == "win32" else app.font().family()))
    app.setStyleSheet(STYLE)
    app.setWindowIcon(app_icon())
    lock = QLockFile(str(config.data_dir() / "launcher.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, config.APP_NAME, "The launcher is already open.")
        return 0
    window = Window()
    window.show()
    code = app.exec()
    lock.unlock()
    if window.restart:
        updater.restart(Path(sys.executable), clean_env())
    return code
