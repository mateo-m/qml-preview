"""What each preview does: follow the files, open a new version when all of it is correct, and tell about problems."""
import re
import sys
from filecmp import cmp
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from time import perf_counter, strftime

from .live import Live
from .problem import Broken, describe
from .qt import QtCore

# `file:///C:/app/main.qml:12:5: Expected token`, with or without the column.
ERROR = re.compile(r"((?:file|qrc):\S.*?):(\d+)(?::(\d+))?:? (.+)")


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
    - `is_loaded()`: whether a version is open.
    - `show_card(problem)`, `set_title(text)`, `evaluate(words)` and `close()`.
    """

    def __init__(self, config, data):
        super().__init__()
        self.config, self.folder = config, data / sha256(str(config.file).encode()).hexdigest()[:12]
        self.problem, self.files, self.opened_keeper, self.state = None, {}, b"", ""
        self.live = Live(config, self)
        self.live.started.connect(self.show_update)
        self.live.prepared.connect(self.take)

    def start(self):
        """Open the version of the last time at once, and prepare the one of now."""
        self.show_state()
        if (self.folder / self.config.entry).is_file():
            try:
                self.load()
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
        return self.config.keeper.read_bytes() if self.config.keeper else b""

    def find_problem(self, name, message, line=0, column=0):
        """The problem at a place in the file `name` of the app, or in a file outside it."""
        path = Path(name)
        if not path.is_absolute():
            # A person changes the source of a file, not what a build made from it.
            places = [folder.source / path.relative_to(folder.target) for folder in self.config.folders
                      if path.is_relative_to(folder.target)]
            path = next((place for place in reversed(places) if place.is_file()), self.files.get(path.as_posix(), self.folder / path))
        return describe(message, path, line, column)

    def find_missing_entry(self):
        return describe(f"The app has no {self.config.entry}, which is the `entry` of preview.json.")

    def take(self, prepared):
        """Open the version that the live thread prepared, or show its problem."""
        if not self.is_open():
            return
        start = perf_counter()
        try:
            if isinstance(prepared, Broken):
                raise prepared
            self.files = prepared
            before = write_version(prepared, self.folder)
            if before or not self.is_loaded() or self.read_keeper() != self.opened_keeper:
                try:
                    self.load()
                except Broken:
                    put_back(before)
                    raise
                print(f"{strftime('%H:%M:%S')} updated in {(perf_counter() - start) * 1000:.0f} ms", flush=True)
            self.show_problem(None)
        except Broken as broken:
            self.show_problem(broken.problem)

    def show_problem(self, problem):
        self.problem = problem
        self.show_card(problem)
        self.show_state("  ·  Update failed" if problem else "")
        if problem:
            print(f"{strftime('%H:%M:%S')} update failed\n{problem['place']}\n{problem['message']}", file=sys.stderr, flush=True)
