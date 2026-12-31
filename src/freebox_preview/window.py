"""The window that stays while the versions of an app come and go."""
import json
import sys
from filecmp import cmp
from functools import cache
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from time import perf_counter, strftime

import PyQt5
from PyQt5 import QtQuick, sip
from PyQt5.QtCore import Q_ARG, QCoreApplication, QEvent, QMetaObject, QObject, QStandardPaths, Qt, QTimer, QUrl, QVariant
from PyQt5.QtGui import QColor, QCursor, QGuiApplication, QIcon, QImage, QKeyEvent
from PyQt5.QtQml import QQmlComponent, QQmlEngine, QQmlExpression, QQmlFileSelector

from . import stand_ins_folder
from .live import Live
from .problem import Broken, describe
from .store import Store

KEYS = "     —     ← ↑ ↓ →    Enter OK    Esc Back    F2 Menu    F11 Full screen"
# A state keeper that has an error says nothing, and must not hide the app for ever.
RESTORE_LIMIT = 10_000


class Remote(QObject):
    """Turn the keys of a computer into those of the remote."""

    def __init__(self, preview):
        super().__init__(preview)
        self.preview = preview

    def eventFilter(self, target, event):
        if event.type() not in (QEvent.KeyPress, QEvent.KeyRelease) or not isinstance(target, QtQuick.QQuickWindow):
            return False
        if event.key() == Qt.Key_Escape and self.preview.problem:
            if event.type() == QEvent.KeyPress:
                self.preview.show_problem(None)
            return True
        if event.key() == Qt.Key_F11:
            if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                if target.visibility() == target.FullScreen:
                    target.showNormal()
                else:
                    target.showFullScreen()
            return True
        if event.key() != Qt.Key_F2:
            return False
        QCoreApplication.sendEvent(target, QKeyEvent(event.type(), Qt.Key_Menu, Qt.NoModifier))
        return True


class Pictures(QtQuick.QQuickImageProvider):
    def __init__(self):
        super().__init__(QtQuick.QQuickImageProvider.Image)
        self.last = None

    def requestImage(self, _number, _size):
        return self.last, self.last.size()


def create_window(is_hidden):
    window = QtQuick.QQuickWindow()
    window.setColor(QColor("black"))
    if is_hidden:
        window.setFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        window.setGeometry(-30000, -30000, 1280, 720)
        # A window without the focus of the desktop gives none to its page.
        window.contentItem().forceActiveFocus()
        return window
    room = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()
    width = min(1280, room.width() - 40, (room.height() - 80) * 16 // 9)
    window.setMinimumWidth(800)
    window.setMinimumHeight(450)
    window.resize(width, width * 9 // 16)
    window.setPosition(room.center() - window.geometry().center() + window.position())
    return window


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


class Preview(QObject):
    """A new version opens on the page of the last one, and only when all its files are correct."""

    def __init__(self, config, data, is_hidden=False):
        super().__init__()
        self.config, self.folder = config, data / sha256(str(config.file).encode()).hexdigest()[:12]
        self.window, self.engine, self.page, self.keeper, self.problem = create_window(is_hidden), None, None, None, None
        self.files, self.opened_keeper, self.state, self.holds = {}, b"", "", 0
        self.limit = QTimer(self, singleShot=True, interval=RESTORE_LIMIT, timeout=self.uncover)
        self.store = Store(data / "saved.bin", self)
        self.values = {"previewStore": self.store}
        self.import_folders = [Path(PyQt5.__file__).parent / "Qt5/qml", stand_ins_folder]
        if config.has_video and sys.platform == "win32":
            from .video import Video
            video = self.values["previewVideo"] = Video(data / "imports", self)
            self.import_folders += video.import_folders

        self.pictures, self.cover_engine = Pictures(), QQmlEngine()
        self.cover_engine.addImageProvider("last", self.pictures)
        cover = QQmlComponent(self.cover_engine, QUrl.fromLocalFile(str(Path(__file__).with_name("Cover.qml"))))
        self.cover = cover.create()
        self.cover.setParentItem(self.window.contentItem())

        self.remote = Remote(self)
        QCoreApplication.instance().installEventFilter(self.remote)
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
        self.window.show()
        self.live.start()

    def show_state(self, state=""):
        self.window.setTitle(self.config.name + state + KEYS)

    def show_update(self):
        if self.is_open():
            self.show_state("  ·  Updating…")

    def is_open(self):
        # The last signals of the live thread can still be on their way when the preview closes.
        return not self.live.stop.is_set()

    def compile(self):
        """Read all the screens, also those that open later."""
        engine = QQmlEngine()
        for folder in self.import_folders:
            engine.addImportPath(str(folder))
        QQmlFileSelector(engine, engine).setExtraSelectors(["preview"])
        for word, value in self.values.items():
            engine.rootContext().setContextProperty(word, value)
        engine.quit.connect(QCoreApplication.quit)
        parts = {}
        for path in [*sorted(self.folder.rglob("*.qml")), self.config.keeper]:
            if path:
                part = parts[str(path)] = QQmlComponent(engine, QUrl.fromLocalFile(str(path)), engine)
                if part.isError():
                    raise Broken(self.find_place(part.errors()))
        # Windows finds a file whose name has other capitals, and the Player does not. Texts compare as on the Player.
        entry = parts.get(str(self.folder / self.config.entry))
        if not entry:
            raise Broken(describe(f"The app has no {self.config.entry}, which is the `entry` of preview.json."))
        page = entry.beginCreate(engine.rootContext())
        if not page:
            raise Broken(self.find_place(entry.errors()))
        return engine, entry, page, parts.get(str(self.config.keeper))

    def find_place(self, errors):
        # The last error is the cause. Those before it tell which files wait for that one.
        error = errors[-1]
        path = Path(error.url().toLocalFile())
        if path.is_relative_to(self.folder):
            name = path.relative_to(self.folder)
            # A person changes the source of a file, not what a build made from it.
            places = [folder.source / name.relative_to(folder.target) for folder in self.config.folders
                      if name.is_relative_to(folder.target)]
            path = next((place for place in reversed(places) if place.is_file()), self.files.get(name.as_posix(), path))
        return describe(error.description(), path, error.line(), error.column())

    def load(self):
        engine, entry, page, part = self.compile()
        # A page that still waits for its state has none of its own yet.
        self.state = self.state or self.ask_keeper("read()") or ""
        picture = self.window.grabWindow() if self.page and self.window.isExposed() else QImage()
        if not picture.isNull():
            self.pictures.last = picture
            self.holds += 1
            QMetaObject.invokeMethod(self.cover, "hold", Q_ARG(QVariant, self.holds))
        self.close_page()
        # Qt keeps the pictures of the old version for some seconds, under the same addresses.
        self.window.releaseResources()
        self.engine, self.page, self.opened_keeper = engine, page, self.read_keeper()
        page.setParentItem(self.window.contentItem())
        entry.completeCreate()
        if part:
            self.keeper = part.createWithInitialProperties({"app": page})
            self.keeper.setParentItem(page)
        if not self.keeper or not self.state:
            self.uncover()
            return
        self.keeper.restored.connect(self.uncover)
        self.limit.start()
        self.ask_keeper(f"restore({json.dumps(self.state)})")

    def read_keeper(self):
        return self.config.keeper.read_bytes() if self.config.keeper else b""

    def ask_keeper(self, words):
        if not self.keeper:
            return None
        question = QQmlExpression(QQmlEngine.contextForObject(self.keeper), self.keeper, words)
        answer, _is_undefined = question.evaluate()
        if question.hasError():
            print(question.error().toString(), file=sys.stderr)
            self.uncover()
        return answer

    def uncover(self):
        self.limit.stop()
        self.state = ""
        QMetaObject.invokeMethod(self.cover, "release")

    def close_page(self):
        # Python can delete the engine before its page, and Qt then stops the program.
        for part in (self.keeper, self.page, self.engine):
            if part:
                sip.delete(part)
        self.keeper = self.page = self.engine = None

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
            if before or not self.page or self.read_keeper() != self.opened_keeper:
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
        self.cover.setProperty("problem", problem)
        self.show_state("  ·  Update failed" if problem else "")
        if problem:
            print(f"{strftime('%H:%M:%S')} update failed\n{problem['place']}\n{problem['message']}", file=sys.stderr, flush=True)

    def close(self):
        self.live.close()
        self.limit.stop()
        self.store.write()
        QCoreApplication.instance().removeEventFilter(self.remote)
        self.close_page()
        for part in (self.cover, self.cover_engine, self.window):
            sip.delete(part)


@cache
def open_qt():
    """The one application object of this process. Qt stops the program when Python deletes it early."""
    QCoreApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    return QGuiApplication(sys.argv[:1])


def create_app(config, organization="freebox-preview"):
    app = open_qt()
    app.setOrganizationName(organization)
    app.setApplicationName(config.name)
    app.setWindowIcon(QIcon(str(config.icon)))
    return app


def find_data_folder():
    return Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
