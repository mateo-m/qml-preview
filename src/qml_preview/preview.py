"""What each preview does: follow the files, open a new version when all of it is correct, and tell about problems."""
import json
import re
import sys
from contextlib import suppress
from filecmp import cmp
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from time import perf_counter, strftime

from .hot import Cold, Hot
from .live import Live
from .problem import Broken, describe
from .qt import QtCore

# In the message of an update that failed in a component that came late.
LATE = "qml-preview: "
NOTHING_OPEN = "No version of the app is open"

# Qt 5.15 cannot compile such a file alone, and then also refuses it to the files that use it.
SINGLETON = re.compile(rb"^\s*pragma\s+Singleton\b;?", re.MULTILINE)


def put_back(before):
    for file, data in before.items():
        if data is None:
            file.unlink(missing_ok=True)
        else:
            file.write_bytes(data)


def write_version(files, folder):
    """Write only what is different, and give what was there before. Qt reads unchanged files from its cache."""
    before = {}
    try:
        for name, source in files.items():
            file = folder / name
            is_there = file.is_file()
            if is_there and cmp(source, file, shallow=False):
                continue
            data = file.read_bytes() if is_there else None
            file.parent.mkdir(parents=True, exist_ok=True)
            before[file] = data
            copyfile(source, file)
        for file in [*folder.rglob("*")]:
            if file.is_file() and file.relative_to(folder).as_posix() not in files:
                data = file.read_bytes()
                file.unlink()
                before[file] = data
    except OSError as error:
        put_back(before)
        raise Broken(describe(str(error))) from None
    return before


class Preview(QtCore.QObject):
    """A new version opens on the page of the last one, and only when all its files are correct.

    `window.WindowPreview` runs the app itself, and `program.ProgramPreview` runs the program of the app. They have:
    - `load()`: open the version that is in `folder`, or raise `Broken` and keep the open one.
    - `check(names)`: raise `Broken` for an error in one of these files of `folder`, and touch nothing.
    - `is_loaded()`: whether a version is open.
    - `show_card(problem)`, `set_title(text)`, `evaluate(words)` and `close()`.
    """

    def __init__(self, config, data):
        super().__init__()
        self.config, self.folder = config, data / sha256(str(config.file).encode()).hexdigest()[:12]
        self.hot = Hot(self.folder, self.folder.with_name(f"{self.folder.name}-running"), config.entry.as_posix(), bool(config.program))
        self.problem, self.files, self.opened_keeper, self.state = None, {}, b"", ""
        # What each version did: "hot update", "opened", or "opened again: " with the reason.
        self.updates = []
        self.live = Live(config, self)
        self.live.started.connect(self.show_update)
        self.live.prepared.connect(self.take)

    def start(self):
        """Open the version of the last time at once, and prepare the one of now."""
        self.show_state()
        if (self.folder / self.config.entry).is_file():
            try:
                self.open()
            except Broken:
                # The version of now follows, and its own errors get a card.
                pass
        self.live.start()

    def show_state(self, state=""):
        self.set_title(self.config.name + state)

    def show_update(self):
        if self.is_open():
            self.show_state("  ·  Updating…")

    def is_open(self):
        # The last signals of the live thread can still be on their way when the preview closes.
        return not self.live.stop.is_set()

    def read_keeper(self):
        try:
            return self.config.keeper.read_bytes() if self.config.keeper else b""
        except OSError:
            raise Broken(describe("The state keeper is not there. Put it back, or remove `keeper` from preview.json.", self.config.keeper)) from None

    def find_problem(self, name, message, line=0, column=0):
        """The problem at a place in the file `name` of the app, or in a file outside it."""
        path = Path(name)
        for folder in (self.folder, self.hot.running):
            if path.is_relative_to(folder):
                path = path.relative_to(folder)
        if not path.is_absolute():
            # A person changes the source of a file, not what a build made from it.
            places = [folder.source / path.relative_to(folder.target) for folder in self.config.folders
                      if path.is_relative_to(folder.target)]
            path = next((place for place in reversed(places) if place.is_file()), self.files.get(path.as_posix(), self.folder / path))
        return describe(message, path, line, column)

    def take(self, prepared):
        """Open the version that the live thread prepared, or show its problem."""
        if not self.is_open():
            return
        start, was_loaded = perf_counter(), self.is_loaded()
        try:
            if isinstance(prepared, Broken):
                raise prepared
            self.files, keeper = prepared, self.read_keeper()
            before = write_version(prepared, self.folder)
            if before or not self.is_loaded() or keeper != self.opened_keeper:
                try:
                    if not self.is_loaded():
                        done = "opened"
                    else:
                        reason = self.update(before)
                        done = f"opened again: {reason}" if reason else "hot update"
                    if done != "hot update":
                        self.open()
                except Broken:
                    put_back(before)
                    if was_loaded and not self.is_loaded():
                        # A program ends before its next version starts, and Qt finds some errors only while an app starts.
                        with suppress(Broken):
                            self.open()
                    raise
                self.tell(start, done)
            self.show_problem(None)
        except Broken as broken:
            if self.is_open():
                self.show_problem(broken.problem)

    def open(self):
        # Windows finds a file whose name has other capitals, and the Player does not. Texts compare as on the Player.
        if self.config.entry.as_posix() not in self.hot.list_names():
            raise Broken(describe(f"The app has no {self.config.entry}, which is the `entry` of preview.json."))
        hot, self.hot = self.hot, self.hot.copy()
        try:
            self.load()
        except Broken:
            # The open app still is the version of `hot`. A new font needs another folder, thus the old one is gone.
            if self.is_loaded() and self.hot.running == hot.running:
                self.hot = hot
            raise
        self.hot.is_open = True

    def update(self, before):
        """Change the open app, or give the reason why it must open again."""
        if self.read_keeper() != self.opened_keeper:
            return "the state keeper changed"
        try:
            self.check([path.relative_to(self.folder).as_posix() for path in before if path.is_file()])
            update = self.hot.plan(before, bool(self.config.keeper))
            self.hot.write(update)
            return self.apply(update.job)
        except (Cold, RuntimeError) as reason:
            return str(reason)

    def apply(self, job):
        return self.ask("update", job)

    def tell(self, start, done):
        self.updates.append(done)
        print(f"{strftime('%H:%M:%S')} {done} ({(perf_counter() - start) * 1000:.0f} ms)", flush=True)

    def ask(self, name, *values):
        """Call a function of `runtime.js`."""
        return self.evaluate(f"JSON.qmlPreview.{name}({', '.join(['this', *map(json.dumps, values)])})")

    def hear_late(self, reason):
        """A component came late, and could not get its updates. More of them can say so before the app opens again."""
        if self.hot.version:
            self.open_again(reason)

    def open_again(self, reason):
        if self.is_open() and self.is_loaded():
            start = perf_counter()
            try:
                self.open()
                self.tell(start, f"opened again: {reason}")
                self.show_problem(None)
            except Broken as broken:
                self.show_problem(broken.problem)

    def show_problem(self, problem):
        self.problem = problem
        self.show_card(problem)
        # "Hot update" or "Opened again". The terminal also has the reason.
        done = self.updates[-1].partition(":")[0].capitalize() if self.updates else ""
        self.show_state("  ·  Update failed" if problem else f"  ·  {done}" if done else "")
        if problem:
            print(f"{strftime('%H:%M:%S')} update failed\n{problem['place']}\n{problem['message']}", file=sys.stderr, flush=True)
