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

from PyQt5.QtQml import QQmlEngine, QQmlExpression
from PyQt5.QtTest import QTest

from .config import read_config
from .window import Preview, create_app


def list_visible(item):
    if item.isVisible() and item.opacity() > 0:
        yield item
        for child in item.childItems():
            yield from list_visible(child)


class Check:
    def __init__(self, preview):
        self.preview, self.window = preview, preview.window

    @property
    def page(self):
        """The root item of the open version. A reload gives a new one."""
        return self.preview.page

    @property
    def problem(self):
        """What the card shows, as a dictionary with `place`, `message` and `code`, or None."""
        return self.preview.problem

    def read_texts(self):
        return [text for item in list_visible(self.window.contentItem()) if isinstance(text := item.property("text"), str) and text]

    def sees(self, text):
        return text in self.read_texts()

    def evaluate(self, words):
        """The value of a QML expression in the scope of the page."""
        question = QQmlExpression(QQmlEngine.contextForObject(self.page), self.page, words)
        answer, _is_undefined = question.evaluate()
        if question.hasError():
            raise RuntimeError(question.error().toString())
        return answer

    def press(self, *keys):
        for key in keys:
            QTest.keyClick(self.window, key)

    def wait_until(self, condition, label, seconds=35):
        # The pages of an app have no shared signal that tells that they are ready.
        end = monotonic() + seconds
        while not condition():
            if monotonic() > end:
                raise TimeoutError(f"{label}. On the screen: {self.read_texts()}. Problem: {self.problem}")
            QTest.qWait(25)

    def wait_for_text(self, text, seconds=35):
        self.wait_until(lambda: self.sees(text), f"No text {text!r}", seconds)

    def take_picture(self, file):
        self.wait_until(lambda: not self.preview.cover.property("hasPicture"), "The last version is still on the screen", 15)
        # The offscreen platform of Qt gives no picture of a window, only of an item.
        picture, pictures = self.window.contentItem().grabToImage(), []
        picture.ready.connect(lambda: pictures.append(picture.image()))
        self.wait_until(lambda: pictures, "No picture of the window", 10)
        if not pictures[0].save(str(file)):
            raise OSError(f"Could not write {file}")


@contextmanager
def open_hidden(app, data=None):
    """Open the preview of `app` outside the screen, and wait for its first version.

    `data` is the folder for its saved values. Without it, the app starts with none, and they go away at the end.
    """
    with TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        config = read_config(app)
        create_app(config, "freebox-preview-checks")
        preview = Preview(config, Path(data or temporary), is_hidden=True)
        preview.start()
        try:
            check = Check(preview)
            check.wait_until(lambda: preview.page or preview.problem, "The first version did not come", 120)
            yield check
        finally:
            preview.close()
