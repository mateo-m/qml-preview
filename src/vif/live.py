"""Follow the source files of an app, and tell where each file of its next version is."""
from pathlib import Path
from threading import Event, Thread

from watchfiles import Change, DefaultFilter, watch

from .build import Builder
from .problem import Broken, describe
from .qt import QtCore, Signal


class Sources(DefaultFilter):
    ignore_dirs = (*DefaultFilter.ignore_dirs, "dist")


def list_files(folder, target="."):
    """The files of a folder, by their path in the app."""
    return {(Path(target) / path.relative_to(folder)).as_posix(): path
            for path in sorted(folder.rglob("*")) if path.is_file() and ".test." not in path.name}


class Live(QtCore.QObject):
    started = Signal()
    # The files of a new version, or the `Broken` that stopped it.
    prepared = Signal(object)

    def __init__(self, config, parent):
        super().__init__(parent)
        self.config, self.stop, self.built = config, Event(), None
        # How many times in a row the watcher could not start.
        self.failures = 0
        # Whether the window is done with the last version. Until then, a build must not replace its files.
        self.is_taken = Event()
        self.is_taken.set()
        self.keep = Sources()
        build = config.build
        self.restarts = build.restart if build else ()
        self.inputs = (*build.watch, *self.restarts) if build else ()
        self.sources = (*(folder.source for folder in config.folders), *self.inputs)
        self.builder = Builder(build.command, config.file.parent) if build else None
        self.thread = Thread(target=self.follow, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        # In this order: the thread looks at `stop` after this wait.
        self.is_taken.set()
        if self.builder:
            self.builder.close()
        self.thread.join()

    def is_source(self, change, path):
        path = Path(path)
        if path == self.config.keeper:
            return True
        # A build that writes inside a watched folder must not start the next one.
        if ".test." in path.name or (self.built and path.is_relative_to(self.built)):
            return False
        # Only the names below a watched folder count. The app itself can be inside a folder named `dist`.
        return any(path.is_relative_to(top) and self.keep(change, str(path.relative_to(top))) for top in self.sources)

    def follow(self):
        while not self.stop.is_set():
            try:
                self.follow_folders(self.find_tops())
            except OSError as error:
                # A folder can be away for a moment, and a network drive too.
                self.failures += 1
                if self.failures == 10:
                    self.prepared.emit(Broken(describe(f"The preview cannot follow the files of the app: {error}")))
                self.stop.wait(.1)
            # The next version needs a build of the new folder. `close` can also come just before a build starts the command.
            self.built = None
            if self.builder:
                self.builder.close()

    def find_tops(self):
        """The folders to watch, and which folder each of them is now."""
        # An editor can replace a file on save, and then only its folder still tells about it.
        tops = {top if top.is_dir() else top.parent for top in (*self.sources, self.config.keeper) if top}
        return {top: (top.stat().st_dev, top.stat().st_ino) for top in tops}

    def follow_folders(self, tops):
        """Follow these folders until one of them is another folder, for example after a change of the branch."""
        is_first = True
        # The first empty answer tells that the watcher runs, thus no save gets lost during the first update.
        # `watchfiles` looks at `stop` only when it wakes, thus a longer wait would also hold `close`.
        # It answers after `step` milliseconds without another change, because an editor can write a file in parts.
        for changes in watch(*tops, watch_filter=self.is_source, stop_event=self.stop, step=20, rust_timeout=100, yield_on_timeout=True):
            self.failures = 0
            if is_first or changes:
                is_first = False
                self.is_taken.wait()
                self.is_taken.clear()
                if self.stop.is_set():
                    break
                self.update([Path(path) for _, path in changes])
            # Nothing tells about a folder that came back under the same name.
            if any(change == Change.deleted and Path(path) in tops for change, path in changes) or self.find_tops() != tops:
                break

    def update(self, paths):
        self.started.emit()
        try:
            self.prepared.emit(self.prepare(paths))
        except Broken as broken:
            self.prepared.emit(broken)
        except OSError as error:
            self.prepared.emit(Broken(describe(str(error))))

    def prepare(self, paths):
        def touches(tops):
            return any(path.is_relative_to(top) for path in paths for top in tops)

        # Without a result, the last build failed. A good screen must not hide that error.
        if self.builder and (not self.built or touches(self.inputs)):
            self.built = None
            if touches(self.restarts):
                self.builder.close()
            self.built = self.builder.build()
        files = {}
        for folder in self.config.folders:
            files |= list_files(folder.source, folder.target)
        return files | (list_files(self.built) if self.built else {})
