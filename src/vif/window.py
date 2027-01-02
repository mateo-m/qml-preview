"""Run an app in a window that stays while its versions come and go."""
import json
import re
import sys
from functools import cache
from pathlib import Path

from . import qt, stand_ins_folder
from .hot import SCRIPTS, Cold, mark_keeper
from .preview import LATE, NO_KEEPER, NOTHING_OPEN, SINGLETON, Preview
from .problem import Broken, describe
from .qt import QtCore, QtGui, QtQml, QtQuick, delete, evaluate, qml_folder
from .store import Store

KEYS = "     —     ← ↑ ↓ →    Enter OK    Esc Back    F2 Menu    F5 Open again    F11 Full screen"
# A state keeper that has an error says nothing, and must not hide the app for ever.
RESTORE_LIMIT = 10_000
# A binding that says one of these keeps its old value.
NO_VALUE = re.compile(r"Unable to assign|\b\w*Error: ")


class Remote(QtCore.QObject):
    """Turn the keys of a computer into those of the remote."""

    def __init__(self, preview):
        super().__init__(preview)
        self.preview = preview

    def eventFilter(self, target, event):
        if event.type() not in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease) or not isinstance(target, QtQuick.QQuickWindow):
            return False
        if event.key() == QtCore.Qt.Key_Escape and self.preview.problem:
            if event.type() == QtCore.QEvent.KeyPress:
                self.preview.show_problem(None)
            return True
        if event.key() == QtCore.Qt.Key_F11:
            if event.type() == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                if target.visibility() == target.FullScreen:
                    target.showNormal()
                else:
                    target.showFullScreen()
            return True
        if event.key() == QtCore.Qt.Key_F5:
            if event.type() == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                # Not inside the event of a window that goes away.
                QtCore.QTimer.singleShot(0, lambda: self.preview.open_again("F5"))
            return True
        if event.key() != QtCore.Qt.Key_F2:
            return False
        QtCore.QCoreApplication.sendEvent(target, QtGui.QKeyEvent(event.type(), QtCore.Qt.Key_Menu, QtCore.Qt.NoModifier))
        return True


class Pictures(QtQuick.QQuickImageProvider):
    def __init__(self):
        super().__init__(QtQuick.QQuickImageProvider.Image)
        self.last = None

    def requestImage(self, *_):
        return (self.last, self.last.size()) if qt.version == 5 else self.last


def take_off_screen(window):
    window.setFlags(QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowDoesNotAcceptFocus | QtCore.Qt.WindowTransparentForInput)
    window.setPosition(-30000, -30000)


def focus(window):
    """A window without the focus of the desktop gives none to its page."""
    if not window.activeFocusItem():
        QtCore.QCoreApplication.sendEvent(window, QtGui.QFocusEvent(QtCore.QEvent.FocusIn))


def create_window(is_hidden):
    window = QtQuick.QQuickWindow()
    window.setColor(QtGui.QColor("black"))
    if is_hidden:
        window.resize(1280, 720)
        take_off_screen(window)
        focus(window)
        return window
    room = (QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or QtGui.QGuiApplication.primaryScreen()).availableGeometry()
    width = min(1280, room.width() - 40, (room.height() - 80) * 16 // 9)
    window.setMinimumWidth(800)
    window.setMinimumHeight(450)
    window.resize(width, width * 9 // 16)
    window.setPosition(room.center() - window.geometry().center() + window.position())
    return window


def list_visible(item):
    if item.isVisible() and item.opacity() > 0:
        yield item
        for child in item.childItems():
            yield from list_visible(child)


def read_texts(window):
    return [text for item in list_visible(window.contentItem()) if isinstance(text := item.property("text"), str) and text]


def load_part(part, file):
    if SINGLETON.search(file.read_bytes()):
        # Its folder brings it.
        part.setData(b'import QtQml 2.15; import "."; QtObject {}', QtCore.QUrl.fromLocalFile(str(file.with_name("singletons.qml"))))
    else:
        part.loadUrl(QtCore.QUrl.fromLocalFile(str(file)))


class Start(QtQml.QQmlIncubator):
    """One new object of a component, in two steps. Between them, all its parts are there, and none of its code ran.

    Qt then knows each required property without a value, and the last version is still open.
    """

    def __init__(self, engine, part, values=None):
        super().__init__(QtQml.QQmlIncubator.Asynchronous)
        self.item = None
        if values:
            self.setInitialProperties(values)
        controller = QtQml.QQmlIncubationController()
        engine.setIncubationController(controller)
        part.create(self, engine.rootContext())
        while self.isLoading() and not self.item:
            # Without more time, Qt stops after each step.
            controller.incubateFor(0)
        # Without one, a `Loader` in the app opens its page as in the app alone.
        engine.setIncubationController(None)

    def setInitialState(self, item):
        self.item = item


class Cover:
    """What lies over the app: its last picture, and the error card."""

    def __init__(self, window):
        self.pictures, self.engine = Pictures(), QtQml.QQmlEngine()
        self.engine.addImageProvider("last", self.pictures)
        # PySide6 deletes an item together with the component that made it.
        cover = QtQml.QQmlComponent(self.engine, QtCore.QUrl.fromLocalFile(str(Path(__file__).with_name("Cover.qml"))), self.engine)
        self.item = cover.create()
        self.item.setParentItem(window.contentItem())

    def close(self):
        delete(self.item)
        delete(self.engine)


class WindowPreview(Preview):
    def __init__(self, config, data, is_hidden=False):
        super().__init__(config, data)
        self.is_hidden, self.holds, self.own_size = is_hidden, 0, None
        self.engine = self.page = self.keeper = None
        # What Qt said about a binding without a value.
        self.lost = ""
        self.checker = QtQml.QQmlEngine(self)
        # The window on the screen: ours, or the root object of the app.
        self.window = self.frame = create_window(is_hidden)
        self.limit = QtCore.QTimer(self, singleShot=True, interval=RESTORE_LIMIT, timeout=self.uncover)
        self.store = Store(data / "saved.bin", self)
        # The saved values from before an update.
        self.saved = {}
        self.values = {"previewStore": self.store}
        self.import_folders = [qml_folder, stand_ins_folder, *config.imports]
        if config.has_video and config.qt == 5 and sys.platform == "win32":
            from .video import Video
            video = self.values["previewVideo"] = Video(data / "imports", self)
            self.import_folders += video.import_folders
        self.set_up(self.checker)
        self.cover_parts = Cover(self.window)
        self.cover = self.cover_parts.item
        self.remote = Remote(self)
        QtCore.QCoreApplication.instance().installEventFilter(self.remote)

    def start(self):
        super().start()
        self.window.show()

    def move_to(self, window):
        """Go on in another window, at the same place of the screen."""
        old, self.window = self.window, window
        size = window.size()
        # A size that changed in the code wins over the one that a person gave the window.
        if window is self.frame or size == self.own_size:
            size = old.size()
        window.resize(size)
        window.setPosition(old.position())
        if window is not self.frame and self.is_hidden:
            take_off_screen(window)
        self.cover.setParentItem(window.contentItem())
        if old.isVisible():
            window.setVisibility(old.visibility())
            old.hide()
        if self.is_hidden:
            # The system first tells about the new window, in an event.
            QtCore.QTimer.singleShot(0, lambda: self.is_open() and focus(self.window))

    def set_title(self, text):
        self.window.setTitle(text + KEYS)

    def show_card(self, problem):
        self.cover.setProperty("problem", problem)

    def is_loaded(self):
        return bool(self.page)

    def evaluate(self, words):
        # Qt 6 crashes on an expression without an object.
        if not self.page:
            raise RuntimeError(NOTHING_OPEN)
        return evaluate(self.page, words)

    def apply(self, job):
        # An update looks at all the items of the window. On Qt 5.15, the bindings of an item stop when an engine that saw it goes away.
        self.cover.setParentItem(None)
        self.lost = ""
        try:
            reason = super().apply(job)
            # Such a binding leaves the old value, and a new start has the first one of Qt.
            if self.lost:
                raise Cold(f"a value cannot change: {self.lost}")
            return reason
        finally:
            self.cover.setParentItem(self.window.contentItem())

    def read_texts(self):
        return read_texts(self.window)

    def press(self, key):
        # A new window gets its focus in an event.
        QtCore.QCoreApplication.processEvents()
        qt.QtTest.QTest.keyClick(self.window, key)

    def is_covered(self):
        return self.cover.property("hasPicture")

    def take_picture(self, file):
        """Ask for a picture of the app, and give a function that tells when it is in `file`."""
        # The offscreen platform of Qt gives no picture of a window, only of an item.
        pictures, done = [], []

        def is_there():
            # Qt gives no picture before the window is there. Python can delete one that nothing has before it is ready.
            if not pictures and (picture := self.window.contentItem().grabToImage()):
                pictures.append(picture)
                picture.ready.connect(lambda: done.append(picture.image().save(file)))
            return any(done)

        is_there()
        return is_there

    def set_up(self, engine):
        for folder in self.import_folders:
            engine.addImportPath(str(folder))
        QtQml.QQmlFileSelector(engine, engine).setExtraSelectors(["preview"])
        for word, value in self.values.items():
            engine.rootContext().setContextProperty(word, value)

    def check(self, names):
        self.checker.clearComponentCache()
        for name in names:
            part, address = QtQml.QQmlComponent(self.checker), QtCore.QUrl.fromLocalFile(str(self.folder / name))
            if name.endswith(".qml"):
                load_part(part, self.folder / name)
            elif name.endswith(SCRIPTS):
                part.setData(f'import QtQml 2.15; import "{address.fileName(QtCore.QUrl.FullyEncoded)}" as Script; QtObject {{}}'.encode(), address)
            if part.isError():
                raise Broken(self.find_place(part.errors()))

    def compile(self):
        """Read all the screens, also those that open later."""
        self.hot.prepare()
        folder = self.hot.running
        while True:
            engine = QtQml.QQmlEngine()
            self.set_up(engine)
            engine.quit.connect(QtCore.QCoreApplication.quit)
            parts = {}
            for path in [*sorted(folder.rglob("*.qml")), self.config.keeper]:
                if path:
                    part = parts[str(path)] = QtQml.QQmlComponent(engine, engine)
                    if path == self.config.keeper:
                        part.setData(mark_keeper(self.keeper_text), QtCore.QUrl.fromLocalFile(str(path)))
                    else:
                        load_part(part, path)
            errors = [part.errors() for part in parts.values() if part.isError()]
            if not errors:
                break
            # The error can come from what we added to the file. The last one of a part is the cause.
            files = {Path(error[-1].url().toLocalFile()) for error in errors}
            if not [file for file in files if file.is_relative_to(folder) and self.hot.use_plain(file.relative_to(folder).as_posix())]:
                raise Broken(self.find_place(errors[0]))
            delete(engine)
        runtime = QtQml.QQmlComponent(engine, engine)
        address = QtCore.QUrl.fromLocalFile(str(Path(__file__).with_name("runtime.js"))).toString(QtCore.QUrl.FullyEncoded)
        runtime.setData(f'import QtQml 2.15; import "{address}" as Runtime; QtObject {{ property var it: Runtime.shared }}'.encode(), QtCore.QUrl())
        engine.runtime = runtime.create()
        engine.warnings.connect(self.hear_warnings)
        entry = parts[str(folder / self.config.entry)]
        if self.hot.has_new_font:
            (QtGui.QFontDatabase() if qt.version == 5 else QtGui.QFontDatabase).removeAllApplicationFonts()
            self.hot.has_new_font = False
        page, keeper = Start(engine, entry), None
        if self.config.keeper and not page.isError():
            keeper = Start(engine, parts[str(self.config.keeper)], {"app": None})
        for start in filter(None, (page, keeper)):
            if start.isError():
                problem = self.find_place(start.errors()[:1])
                self.drop(page, engine)
                raise Broken(problem)
        # A function with this name, or a signal with a value, cannot tell that the state is there.
        if keeper and not (isinstance(keeper.item, QtQuick.QQuickItem) and keeper.item.metaObject().indexOfSignal("restored()") >= 0):
            self.drop(page, engine)
            raise Broken(describe(NO_KEEPER, self.config.keeper))
        if not isinstance(page.item, (QtQuick.QQuickItem, QtQuick.QQuickWindow)):
            self.drop(page, engine)
            raise Broken(self.find_problem(str(self.config.entry), "The root object of the app must be an item or a window."))
        return engine, page, keeper

    def drop(self, page, engine):
        page.clear()
        # It deletes the objects later, and they must go before their engine.
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        delete(engine)

    def find_place(self, errors):
        # The last error is the cause. Those before it tell which files wait for that one.
        error = errors[-1]
        # The next line of a message can have the name of our copy of the file.
        return self.find_problem(error.url().toLocalFile(), error.description().partition("\n")[0], error.line(), error.column())

    def hear_warnings(self, warnings):
        for warning in warnings:
            if NO_VALUE.search(warning.description()):
                self.lost = warning.description()
            _, late, reason = warning.description().partition(LATE)
            if late:
                # Not inside the code of the app that gave the warning.
                QtCore.QTimer.singleShot(0, lambda reason=reason: self.hear_late(reason))

    def load(self):
        engine, start, keeper = self.compile()
        self.keep_state()
        picture = self.window.grabWindow() if self.page and self.window.isExposed() else QtGui.QImage()
        if not picture.isNull():
            self.cover_parts.pictures.last = picture
            self.holds += 1
            self.cover.setProperty("held", self.holds)
        if self.window is not self.frame:
            self.move_to(self.frame)
        self.close_page()
        # Qt keeps the pictures of the old version for some seconds, under the same addresses.
        self.window.releaseResources()
        page = start.item
        self.engine, self.page = engine, page
        is_window = isinstance(page, QtQuick.QQuickWindow)
        if is_window:
            page.setVisible(False)
        else:
            page.setParentItem(self.window.contentItem())
        start.forceCompletion()
        if is_window:
            size = page.size()
            self.move_to(page)
            self.own_size = size
        if keeper:
            self.keeper = keeper.item
            self.keeper.setProperty("app", page)
            keeper.forceCompletion()
            self.keeper.setParentItem(page.contentItem() if is_window else page)
        if not self.keeper or self.state is None:
            self.uncover()
            return
        self.keeper.restored.connect(self.uncover)
        self.limit.start()
        self.ask_keeper(f"restore({json.dumps(self.state)})")

    def keep_state(self):
        if not self.is_held:
            self.saved = {**self.store.values}
        super().keep_state()

    def read_state(self):
        # A page that still waits for its state has none of its own yet.
        return self.ask_keeper("read()") if self.state is None else self.state

    def ask_keeper(self, words):
        if not self.keeper:
            return None
        try:
            return evaluate(self.keeper, words)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            self.uncover()
            return None

    def uncover(self):
        self.limit.stop()
        self.state = None
        self.cover.setProperty("held", 0)

    def close_page(self):
        # Python can delete the engine before its page, and Qt then stops the program.
        for part in (self.keeper, self.page, self.engine):
            if part:
                delete(part)
        self.keeper = self.page = self.engine = None
        self.drop_half_saves()

    def drop_half_saves(self):
        """The code of the app can have saved a value of half an update, also while its page went away."""
        if self.is_held:
            self.store.put_back(self.saved)

    def close(self):
        self.live.close()
        self.limit.stop()
        QtCore.QCoreApplication.instance().removeEventFilter(self.remote)
        self.cover_parts.close()
        self.close_page()
        # After the page, because an app can save while it goes away.
        self.store.write()
        delete(self.frame)


@cache
def open_qt():
    """The one application object of this process. Qt stops the program when Python deletes it early."""
    if qt.version == 5:
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling)
    return QtGui.QGuiApplication(sys.argv[:1])


def create_app(config, organization="vif"):
    app = open_qt()
    app.setOrganizationName(organization)
    app.setApplicationName(config.name)
    app.setWindowIcon(QtGui.QIcon(str(config.icon)))
    return app


def find_data_folder():
    return Path(QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppLocalDataLocation))


def make_preview(config, data, is_hidden=False):
    if config.program:
        from .program import ProgramPreview
        return ProgramPreview(config, data, is_hidden)
    return WindowPreview(config, data, is_hidden)
