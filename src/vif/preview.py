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

from .hot import Cold, Hot, drop_empty
from .live import Live
from .problem import Broken, describe, read_lines
from .qt import QtCore

# In the message of an update that failed in a component that came late.
LATE = "vif: "
NOTHING_OPEN = "No version of the app is open"
NO_KEEPER = "The state keeper must be an `Item` with `signal restored()`."

# Qt 5.15 cannot compile such a file alone, and then also refuses it to the files that use it.
SINGLETON = re.compile(rb"^\s*pragma\s+Singleton\b;?", re.MULTILINE)


def put_back(folder, before):
    """`before` has names and not paths, because `Title.qml` and `title.qml` are one path on Windows."""
    for name, data in before.items():
        if data is None:
            (folder / name).unlink(missing_ok=True)
    drop_empty(folder)
    for name, data in before.items():
        if data is not None:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)


def write_version(files, folder):
    """Write only what is different, and give what was there before. Qt reads unchanged files from its cache."""
    before = {}
    try:
        # First, because Windows keeps the capitals of a file that is there.
        for file in [*folder.rglob("*")]:
            name = file.relative_to(folder).as_posix()
            if file.is_file() and name not in files:
                data = file.read_bytes()
                file.unlink()
                before[name] = data
        drop_empty(folder)
        for name, source in files.items():
            file = folder / name
            is_there = file.is_file()
            if is_there and cmp(source, file, shallow=False):
                continue
            data = file.read_bytes() if is_there else None
            file.parent.mkdir(parents=True, exist_ok=True)
            before[name] = data
            copyfile(source, file)
    except OSError as error:
        put_back(folder, before)
        raise Broken(describe(str(error))) from None
    return before


def read_start(path, line, column):
    """The text of a line before a column."""
    lines = read_lines(path)
    return lines[line - 1][:column] if 0 < line <= len(lines) else ""


def read_problem(error):
    return error.problem if isinstance(error, Broken) else describe(str(error))


class Preview(QtCore.QObject):
    """A new version opens on the page of the last one, and only when all its files are correct.

    `window.WindowPreview` runs the app itself, and `program.ProgramPreview` runs the program of the app. They have:
    - `load()`: open the version that is in `folder`, with the keeper in `keeper_text`, or raise `Broken` and keep the open one.
    - `check(names)`: raise `Broken` for an error in one of these files of `folder`, and touch nothing.
    - `is_loaded()`: whether a version is open.
    - `read_state()`: what the keeper gives for the open version, or the state that it still waits for.
    - `show_card(problem)`, `set_title(text)`, `evaluate(words)` and `close()`.
    """

    def __init__(self, config, data):
        super().__init__()
        self.config, self.folder = config, data / sha256(str(config.file).encode()).hexdigest()[:12]
        self.hot = Hot(self.folder, self.folder.with_name(f"{self.folder.name}-running"), config.entry.as_posix(), bool(config.program))
        self.problem, self.files = None, {}
        # The text of the state keeper that waits for the next version. An empty text is one too.
        self.state = None
        # Whether it comes from before an update that stopped in the middle. What the app has then is not the work of a person.
        self.is_held = False
        # The text of the state keeper that the open version has, and of the one that opens.
        self.opened_keeper = self.keeper_text = b""
        # Whether an update stopped in the middle, thus the open app is between two versions.
        self.is_torn = False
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
            except (Broken, OSError):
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
            raise Broken(describe("The state keeper is not there. Put it back, or remove `keeper` from vif.json.", self.config.keeper)) from None

    def find_problem(self, name, message, line=0, column=0):
        """The problem at a place in the file `name` of the app, or in a file outside it."""
        path, is_ours = Path(name), True
        for folder in (self.folder, self.hot.running):
            if path.is_relative_to(folder):
                path = path.relative_to(folder)
                is_ours = folder != self.folder
        if not path.is_absolute():
            if is_ours and read_start(self.hot.running / path, line, column) != read_start(self.folder / path, line, column):
                # The column of our own additions.
                column = 0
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
            if before or self.is_torn or not self.is_loaded() or keeper != self.opened_keeper:
                try:
                    if not self.is_loaded():
                        done = "opened"
                    else:
                        reason = "the last update stopped in the middle" if self.is_torn else self.update(before)
                        done = f"opened again: {reason}" if reason else "hot update"
                    if done != "hot update":
                        self.open()
                except (Broken, OSError) as error:
                    self.is_torn = self.is_torn or isinstance(error, OSError)
                    put_back(self.folder, before)
                    if was_loaded:
                        self.recover()
                    raise
                self.tell(start, done)
            self.show_problem(None)
        except (Broken, OSError) as error:
            # Another program, such as a virus scanner, can keep one of our copies for itself. They can then be of two versions.
            self.is_torn = self.is_torn or isinstance(error, OSError)
            if self.is_open():
                self.show_problem(read_problem(error))
        finally:
            self.live.is_taken.set()

    def recover(self):
        """A program ends before its next version starts, and Qt finds some errors only while an app starts."""
        if self.is_torn or not self.is_loaded():
            with suppress(Broken, OSError):
                self.open(self.opened_keeper)

    def open(self, keeper=None):
        # Windows finds a file whose name has other capitals, and the Player does not. Texts compare as on the Player.
        if self.config.entry.as_posix() not in self.hot.list_names():
            raise Broken(describe(f"The app has no {self.config.entry}, which is the `entry` of vif.json."))
        self.keeper_text = self.read_keeper() if keeper is None else keeper
        hot, self.hot = self.hot, self.hot.copy()
        try:
            self.load()
        except (Broken, OSError):
            if self.is_loaded() and self.hot.running == hot.running:
                # The open app still is the version of `hot`, and can read its other files later.
                put_back(self.hot.running, self.hot.before)
                self.hot = hot
            else:
                # A new font needs another folder, and the fonts of the open app are gone.
                self.is_torn = True
            self.keeper_text = self.opened_keeper
            raise
        self.hot.finish()
        self.is_torn, self.is_held, self.opened_keeper = False, False, self.keeper_text

    def update(self, before):
        """Change the open app, or give the reason why it must open again."""
        if self.read_keeper() != self.opened_keeper:
            return "the state keeper changed"
        try:
            self.check([*before.keys() & {*self.hot.list_names()}])
            update = self.hot.plan(before, self.opened_keeper.decode("utf-8", "replace"))
            self.hot.write(update)
            held = self.is_held, self.state
            self.keep_state()
            self.is_torn = self.is_held = True
            kept = self.state
            try:
                reason = self.apply(update.job)
            finally:
                # A keeper that waited can have put its state back while the update ran.
                is_done, self.state = self.state is None, kept
            if not reason:
                self.is_torn, self.is_held, self.state = False, False, None if is_done else held[1]
            elif self.evaluate("JSON.vif.isHalf") is False:
                # It refused before its first change, thus what the page saves from now on is from a good version.
                self.is_held, self.state = held
            return reason
        except (Cold, RuntimeError) as reason:
            return str(reason)

    def keep_state(self):
        if not self.is_held:
            self.state = self.read_state()

    def apply(self, job):
        return self.ask("update", job)

    def tell(self, start, done):
        self.updates.append(done)
        print(f"{strftime('%H:%M:%S')} {done} ({(perf_counter() - start) * 1000:.0f} ms)", flush=True)

    def ask(self, name, *values):
        """Call a function of `runtime.js`."""
        return self.evaluate(f"JSON.vif.{name}({', '.join(['this', *map(json.dumps, values)])})")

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
            except (Broken, OSError) as error:
                self.recover()
                self.show_problem(read_problem(error))

    def show_problem(self, problem):
        self.problem = problem
        self.show_card(problem)
        # "Hot update" or "Opened again". The terminal also has the reason.
        done = self.updates[-1].partition(":")[0].capitalize() if self.updates else ""
        self.show_state("  ·  Update failed" if problem else f"  ·  {done}" if done else "")
        if problem:
            print(f"{strftime('%H:%M:%S')} update failed\n{problem['place']}\n{problem['message']}", file=sys.stderr, flush=True)
