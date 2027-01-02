"""The Qt that this process previews with: PyQt5 for Qt 5.15, or PySide6 for Qt 6."""
import os
from pathlib import Path

from .config import ConfigError

version = None


def choose(wanted):
    """Load one Qt. The other modules take its parts from here, thus they come after this call."""
    global version, environment, QtCore, QtGui, QtNetwork, QtQml, QtQuick, QtTest, Signal, Slot, delete, qml_folder
    if version == wanted:
        return
    if version:
        raise ConfigError(f"this process already uses Qt {version}, and the app asks for Qt {wanted}. Open it in another process")
    # Qt reads its compiled files while the app runs. If another version or window replaces one, Windows gives zeros in its place,
    # and Qt crashes. Qt 6.12.1 also never ends its work on a compiled file whose alias names a property that is gone.
    os.environ["QML_DISABLE_DISK_CACHE"] = "1"
    # On Windows, both bindings put their own libraries of Qt on the PATH. The program of an app has other ones.
    environment = dict(os.environ)
    try:
        if wanted == 5:
            import PyQt5
            from PyQt5 import QtCore, QtGui, QtNetwork, QtQml, QtQuick, QtTest, sip
            Signal, Slot, delete = QtCore.pyqtSignal, QtCore.pyqtSlot, sip.delete
            qml_folder = Path(PyQt5.__file__).parent / "Qt5/qml"
        else:
            from PySide6 import QtCore, QtGui, QtNetwork, QtQml, QtQuick, QtTest
            from shiboken6 import delete
            Signal, Slot = QtCore.Signal, QtCore.Slot
            qml_folder = Path(QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.QmlImportsPath))
    except ImportError as error:
        raise ConfigError(f"The app needs Qt {wanted}: install vif[qt{wanted}]. {error}") from None
    version = wanted


def wait(signals, limit):
    """Wait until one of the signals comes. After `limit` milliseconds, or when the application stops, the answer is False."""
    heard, loop, timer = [], QtCore.QEventLoop(), QtCore.QTimer(singleShot=True)

    def hear(*_):
        heard.append(True)
        loop.quit()

    for signal in signals:
        signal.connect(hear)
    timer.timeout.connect(loop.quit)
    timer.start(max(0, limit))
    loop.exec()
    timer.stop()
    for signal in signals:
        signal.disconnect(hear)
    return bool(heard)


def evaluate(scope, words):
    """The value of a QML expression that sees what `scope` sees."""
    question = QtQml.QQmlExpression(QtQml.QQmlEngine.contextForObject(scope), scope, words)
    answer = question.evaluate()
    if question.hasError():
        raise RuntimeError(question.error().toString())
    # Both bindings also tell whether the value is undefined.
    return answer[0] if isinstance(answer, tuple) else answer
