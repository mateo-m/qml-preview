"""Run the program of an app, and give it the QML files of its next version. A program can have its own C++ types."""
import json
import os
import re
import subprocess
import sys
from collections import deque
from contextlib import suppress
from pathlib import Path
from shutil import which
from threading import Thread

from . import qt
from .build import NO_CONSOLE
from .debugger import Debugger
from .hot import SCRIPTS, Cold
from .preview import LATE, NO_KEEPER, NOTHING_OPEN, SINGLETON, Preview
from .problem import Broken, describe
from .qt import QtCore, Signal, wait
from .syntax import Unreadable, read_qml, read_tokens
from .window import RESTORE_LIMIT, Cover, create_window, read_texts

HERE = Path(__file__).parent
# Our own files, as the program sees them.
OURS = ":/qml-preview/"
# `file:///C:/app/main.qml:12:5: Expected token`, with or without the column. An error of the whole file has no line.
ERRORS = (re.compile(r"((?:file|qrc):\S.*?):(\d+)(?::(\d+))?:? (.+)"), re.compile(r"((?:file|qrc):\S.*?\.\w+)()(): (.+)"))
# A program without the QML debugger says nothing about that, and one that waits for something else does not tell for what.
START_LIMIT = 30_000
# The engine reads a file one time. Under another name, it compiles the new text of `Main.qml` next to the old one: `Main__7.qml`.
COPY = re.compile(r"__\d+(?=\.\w+$)")
# On a disk, Qt 6 asks the system whether a file has this name. There, the next version is a whole folder of ours.
NEXT = re.compile(rf"^{OURS}next/\d+/")


def read_file(path):
    if path.is_dir():
        return sorted(item.name for item in path.iterdir())
    return path.read_bytes() if path.is_file() else None


class ProgramPreview(Preview):
    stopped = Signal(object)
    failed_late = Signal(str)

    def __init__(self, config, data, is_hidden=False):
        super().__init__(config, data)
        self.is_hidden = is_hidden
        # Shows the card when there is no program that can show it.
        self.window, self.cover = create_window(is_hidden), None
        self.process = self.debugger = self.page = self.root = self.own_size = None
        self.words, self.next, self.is_busy = deque(maxlen=12), None, False
        self.stopped.connect(self.hear_end)
        self.failed_late.connect(self.hear_late)
        self.copies, self.is_checking = 0, False
        self.last_problem = describe("The program stopped.")
        # How long the keeper can take to put the state back.
        self.limit = QtCore.QDeadlineTimer()

    def take(self, prepared):
        # The preview hears about a next version while it waits for the program.
        self.next = prepared
        if self.is_busy:
            return
        self.is_busy = True
        try:
            while self.next is not None:
                prepared, self.next = self.next, None
                super().take(prepared)
        finally:
            self.is_busy = False

    def set_title(self, text):
        self.window.setTitle(text)

    def is_loaded(self):
        return self.page is not None

    def evaluate(self, words):
        """The value of a JavaScript expression, in the scope of the root object of the app."""
        if self.page is None:
            raise RuntimeError(NOTHING_OPEN)
        return self.debugger.evaluate(words, self.page)

    def read_texts(self):
        return read_texts(self.window) if self.page is None else self.ask("readTexts")

    def press(self, key):
        self.ask("press", int(key))

    def is_covered(self):
        return False

    def take_picture(self, file):
        self.ask("takePicture", file)
        return lambda: self.evaluate("JSON.qmlPreview.isDone") is True

    def show_card(self, problem):
        if self.page is not None:
            self.ask("show", problem)
        elif problem and not self.cover:
            self.cover = Cover(self.window)
        if self.cover:
            self.cover.item.setProperty("problem", problem)
        self.window.setVisible(bool(problem) and self.page is None)

    def load(self):
        try:
            self.restart()
        except RuntimeError as error:
            self.end_program()
            raise Broken(self.find_place(str(error).splitlines()) or describe(str(error))) from None

    def restart(self):
        place = None
        self.check_keeper()
        if self.page is not None:
            self.check_all()
            place = self.ask("readPlace")
            self.keep_state()
        self.end_program()
        self.hot.prepare()
        self.start_program()
        self.debugger.evaluate(f"void Qt.createQmlObject('import QtQml 2.15; import \"qrc{OURS}runtime.js\" as Runtime; QtObject {{ property var it: Runtime.shared }}', this)", self.page)
        own = self.ask("readPlace")
        size = {name: own[name] for name in ("width", "height")}
        if place:
            # A size that changed in the code wins over the one that a person gave the window.
            self.ask("setPlace", place if size == self.own_size else place | size)
        self.own_size = size
        if self.config.keeper:
            self.ask("keep", f"qrc{OURS}keeper/{self.config.keeper.name}", NO_KEEPER)
            if self.state is not None:
                self.limit.setRemainingTime(RESTORE_LIMIT)
                self.ask_keeper("restore", self.state)

    def check_keeper(self):
        """QML code cannot tell whether a signal has parameters, and a call of it would also reach the app."""
        with suppress(Unreadable):
            for words in read_qml(self.keeper_text.decode("utf-8", "replace")).root.others if self.keeper_text else ():
                signal = [token.text for token in read_tokens(words)]
                if signal[:2] == ["signal", "restored"] and signal[2:] not in ([], ["(", ")"]):
                    raise Broken(describe(NO_KEEPER, self.config.keeper))

    def read_state(self):
        # A page that still waits for its state has none of its own yet.
        if self.state is None or self.limit.hasExpired() or self.evaluate("JSON.qmlPreview.isRestored") is True:
            return self.ask_keeper("read")
        return self.state

    def ask_keeper(self, name, *values):
        if not self.config.keeper:
            return None
        try:
            return self.evaluate(f"JSON.qmlPreview.askKeeper({', '.join(map(json.dumps, [name, *values]))})")
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return None

    def check(self, names):
        self.copies += 1
        if not self.root.startswith(":"):
            self.compile([f"{OURS}next/{self.copies}/{name}" for name in names if name.endswith((".qml", *SCRIPTS))])
            return
        copies = [f"{stem}__{self.copies}{dot}{end}" for name in names if name.endswith((".qml", *SCRIPTS)) for stem, dot, end in [name.rpartition(".")]]
        try:
            self.compile([self.root + copy for copy in copies])
        except Broken:
            # Each of them saw the old text of the others.
            if len(copies) > 1:
                raise Cold("more than one file changed, and they need each other") from None
            raise

    def check_all(self):
        """Compile all the files of the next version together. The open objects stay."""
        self.is_checking = True
        try:
            self.debugger.forget_files()
            # Qt compiles a singleton together with the first file that uses it.
            self.compile(sorted(self.root + path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*.qml")
                                if not SINGLETON.search(path.read_bytes())))
        finally:
            self.is_checking = False
            self.debugger.forget_files()

    def compile(self, paths):
        """Let the open program compile these files, and raise the first error."""
        urls = [f"qrc{path}" if path.startswith(":") else QtCore.QUrl.fromLocalFile(path).toString() for path in paths]
        if self.config.keeper:
            urls.append(f"qrc{OURS}keeper/{self.config.keeper.name}")
        words = self.evaluate("""%s.map(function (url) {
            if (/\\.qml$/.test(url)) return Qt.createComponent(url).errorString();
            try { Qt.createQmlObject("import QtQml 2.15; import " + JSON.stringify(url) + " as Script; QtObject {}", this).destroy(); }
            catch (error) { return error.qmlErrors.map(function (one) { return one.fileName + ":" + one.lineNumber + ":" + one.columnNumber + ": " + one.message; }).join("\\n"); }
        }, this).filter(Boolean)[0]""" % json.dumps(urls))
        if words:
            raise Broken(self.find_place(words.splitlines()) or describe(words))

    def apply(self, job):
        # It keeps each file that it read, also the pictures.
        self.debugger.forget_answers()
        return super().apply(job)

    def find_error(self, lines):
        """The path, message, line and column in the last line with a place. Those before it tell which files wait for that one."""
        for error in ERRORS:
            if found := next(filter(None, map(error.search, reversed(lines))), None):
                url, row, column, message = found.groups()
                path = url.removeprefix("qrc") if url.startswith("qrc") else QtCore.QUrl(url).toLocalFile()
                if next_folder := NEXT.match(path):
                    path = str(self.folder / path[next_folder.end():])
                return COPY.sub("", path.removeprefix(self.root or "")), message, int(row or 0), int(column or 0)
        return None

    def find_place(self, lines):
        if not (error := self.find_error(lines)):
            return None
        path, *rest = error
        if path.startswith(f"{OURS}keeper/"):
            path = self.config.keeper.with_name(path.rpartition("/")[2])
        return self.find_problem(path, *rest)

    def find_file(self, path):
        """What the program reads at `path`: bytes, the names in a folder, or None for its own file."""
        if f"{path}/".startswith(OURS):
            if next_folder := NEXT.match(f"{path}/"):
                # Qt 6 asks for `folder//File.qml`.
                return read_file(self.folder / f"{path}/"[next_folder.end():].strip("/").replace("//", "/"))
            name = path[len(OURS):]
            if not self.config.keeper or not f"{name}/".startswith("keeper/"):
                return read_file(HERE / name)
            file = self.config.keeper.parent / name[len("keeper/"):]
            return self.keeper_text if file == self.config.keeper else read_file(file)
        entry = self.config.entry.as_posix()
        if self.root is None and path.endswith(f"/{entry}"):
            self.root = path.removesuffix(entry)
        if self.root and f"{path}/".startswith(self.root):
            # Qt 6 asks for `folder//File.qml`.
            name = path[len(self.root):].lstrip("/").replace("//", "/")
            if self.is_checking:
                return read_file(self.folder / name)
            found = read_file(self.hot.running / name)
            if found is None and COPY.search(name):
                # The `qmldir` does not name the copy.
                return SINGLETON.sub(b"", (self.folder / COPY.sub("", name)).read_bytes())
            return found
        # After "none" for a folder, the program never asks for a file below it.
        if any(folder.source.is_relative_to(path) for folder in self.config.folders):
            return read_file(Path(path))
        return None

    def start_program(self):
        self.words.clear()
        self.root, self.debugger = None, Debugger(self.find_file, self)
        name = self.config.program[0]
        program = which(str(self.config.file.parent / name)) or which(name)
        if not program:
            raise Broken(describe(f"The program {name} is not there. Build the app first, or change `program` in preview.json."))
        imports = os.pathsep.join(map(str, self.config.imports))
        environment = qt.environment | {
            "QT_FORCE_STDERR_LOGGING": "1",
            # The one of Qt 6.12 changes the app at the same time as ours, in another way.
            "QMLPREVIEW_HOTRELOAD": "0",
            **{name: os.pathsep.join(filter(None, [imports, qt.environment.get(name)])) for name in ("QML_IMPORT_PATH", "QML2_IMPORT_PATH") if imports},
        }
        if self.is_hidden:
            environment |= {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"}
            if sys.platform == "win32":
                environment["QT_QPA_FONTDIR"] = os.path.join(os.environ["WINDIR"], "Fonts")
        self.process = subprocess.Popen(
            [program, *self.config.program[1:], self.debugger.argument], cwd=self.config.file.parent, env=environment, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NO_CONSOLE)
        Thread(target=self.listen, args=(self.process,), daemon=True).start()
        try:
            self.page = self.find_page()
        except Broken:
            self.end_program()
            # The error can come from what we added to the file.
            error = self.find_error([*self.words])
            if error and self.hot.use_plain(error[0]):
                self.start_program()
                return
            raise

    def find_page(self):
        """Wait until the program made the root object of the app."""
        limit = self.debugger.start_limit = QtCore.QDeadlineTimer(START_LIMIT)
        while wait([self.debugger.connected, self.debugger.changed, self.stopped], limit.remainingTime()):
            if not self.process:
                raise Broken(self.last_problem)
            if self.debugger.is_connected:
                # Without an answer, the program stopped, and `stopped` follows.
                with suppress(RuntimeError):
                    if self.root and (page := self.debugger.find_object(self.root + self.config.entry.as_posix())) is not None:
                        self.debugger.start_limit = None
                        return page
        if self.debugger.is_connected:
            raise Broken(describe(f"The program did not open {self.config.entry} in {START_LIMIT // 1000} seconds."))
        raise Broken(describe("The program does not talk with the preview. Build it with QT_QML_DEBUG, and let it read its arguments."))

    def listen(self, process):
        for line in process.stdout:
            self.words.append(line.rstrip())
            print(line, end="", file=sys.stderr)
            _, late, reason = line.partition(LATE)
            if late:
                self.failed_late.emit(reason.strip())
        process.wait()
        # When the preview closes, it can be gone before the last line of the program.
        with suppress(RuntimeError):
            self.stopped.emit(process)

    def hear_end(self, process):
        if process is not self.process:
            return
        was_open, self.process, self.page = self.page is not None, None, None
        if was_open:
            self.state = None
        self.debugger.close()
        words = [*self.words]
        self.last_problem = self.find_place(words) or describe("\n".join([f"The program stopped with code {process.returncode}.", *words]))
        if was_open and process.returncode == 0:
            QtCore.QCoreApplication.quit()
        elif was_open and self.is_open():
            self.show_problem(self.last_problem)

    def end_program(self):
        process, self.process, self.page = self.process, None, None
        if self.debugger:
            self.debugger.close()
        if process:
            process.kill()
            process.wait()

    def close(self):
        self.live.close()
        self.end_program()
        if self.cover:
            self.cover.close()
        self.window.close()
