"""The Qt that this process previews with: PyQt5 for Qt 5.15, or PySide6 for Qt 6."""
from pathlib import Path

from .config import ConfigError

version = None


def choose(wanted):
    """Load one Qt. The other modules take its parts from here, thus they come after this call."""
    global version, QtCore, QtGui, QtQml, QtQuick, QtTest, Signal, Slot, delete, qml_folder
    if version not in (None, wanted):
        raise ConfigError(f"this process already uses Qt {version}, and the app asks for Qt {wanted}. Open it in another process")
    try:
        if wanted == 5:
            import PyQt5
            from PyQt5 import QtCore, QtGui, QtQml, QtQuick, QtTest, sip
            Signal, Slot, delete = QtCore.pyqtSignal, QtCore.pyqtSlot, sip.delete
            qml_folder = Path(PyQt5.__file__).parent / "Qt5/qml"
        else:
            from PySide6 import QtCore, QtGui, QtQml, QtQuick, QtTest
            from shiboken6 import delete
            Signal, Slot = QtCore.Signal, QtCore.Slot
            qml_folder = Path(QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.QmlImportsPath))
    except ImportError as error:
        raise ConfigError(f"The app needs Qt {wanted}: install qml-preview[qt{wanted}]. {error}") from None
    version = wanted


def evaluate(scope, words):
    """The value of a QML expression that sees what `scope` sees."""
    question = QtQml.QQmlExpression(QtQml.QQmlEngine.contextForObject(scope), scope, words)
    answer = question.evaluate()
    if question.hasError():
        raise RuntimeError(question.error().toString())
    # Both bindings also tell whether the value is undefined.
    return answer[0] if isinstance(answer, tuple) else answer
