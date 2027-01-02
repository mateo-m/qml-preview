"""Open the preview of an app without showing it, to test the app from a script."""
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

os.environ.setdefault("QSG_RENDER_LOOP", "basic")
os.environ.setdefault("QT_MULTIMEDIA_PREFERRED_PLUGINS", "windowsmediafoundation")
if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")

from . import qt
from .config import read_config

# Every check has new folders, thus Qt never uses its compiled files again. Qt reads the variable once in a process.
CACHE = TemporaryDirectory(prefix="vif-cache-", ignore_cleanup_errors=True)
os.environ.setdefault("QML_DISK_CACHE_PATH", CACHE.name)


class Check:
    def __init__(self, preview):
        self.preview = preview

    @property
    def window(self):
        """The window on the screen."""
        return self.preview.window

    @property
    def page(self):
        """The root item of the open version. A hot update keeps it. With `program`, it is a number."""
        return self.preview.page

    @property
    def problem(self):
        """What the card shows, as a dictionary with `place`, `message` and `code`, or None."""
        return self.preview.problem

    @property
    def updates(self):
        """What each version did, as in the terminal: "hot update", "opened", or "opened again: " with the reason."""
        return self.preview.updates

    def read_texts(self):
        return self.preview.read_texts()

    def sees(self, text):
        return text in self.read_texts()

    def evaluate(self, words):
        """The value of a QML expression in the scope of the page."""
        return self.preview.evaluate(words)

    def press(self, *keys):
        for key in keys:
            self.preview.press(key)

    def wait_until(self, condition, label, seconds=35):
        # The pages of an app have no shared signal that tells that they are ready.
        end = monotonic() + seconds
        while not condition():
            if monotonic() > end:
                raise TimeoutError(f"{label}. On the screen: {self.read_texts()}. Problem: {self.problem}")
            # `QTest.qWait` of PySide6 lets no other Python thread run, and the live thread prepares the version.
            loop = qt.QtCore.QEventLoop()
            qt.QtCore.QTimer.singleShot(25, loop.quit)
            loop.exec()

    def wait_for_text(self, text, seconds=35):
        self.wait_until(lambda: self.sees(text), f"No text {text!r}", seconds)

    def take_picture(self, file):
        self.wait_until(lambda: not self.preview.is_covered(), "The last version is still on the screen", 15)
        self.wait_until(self.preview.take_picture(str(file)), f"Could not write {file}", 10)


@contextmanager
def open_hidden(app, data=None):
    """Open the preview of `app` outside the screen, and wait for its first version.

    `data` is the folder for its saved values. Without it, the app starts with none, and they go away at the end.
    """
    with TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        config = read_config(app)
        qt.choose(config.qt)
        from .window import create_app, make_preview
        create_app(config, "vif-checks")
        preview = make_preview(config, Path(data or temporary), is_hidden=True)
        preview.start()
        try:
            check = Check(preview)
            check.wait_until(lambda: preview.page or preview.problem, "The first version did not come", 120)
            yield check
        finally:
            preview.close()
