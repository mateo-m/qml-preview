"""A program for the tests of `program`: it opens `app/main.qml` from the disk, or from its own files, or it opens nothing."""
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtQml

QtQml.QQmlDebuggingEnabler.enableDebugging(True)
app = QtGui.QGuiApplication(sys.argv)
engine = QtQml.QQmlApplicationEngine()
if sys.argv[1] == "disk":
    engine.load(QtCore.QUrl.fromLocalFile(str(Path("app/main.qml").resolve())))
elif sys.argv[1] == "own":
    engine.load(QtCore.QUrl("qrc:/qml/main.qml"))
if sys.argv[1] != "nothing" and not engine.rootObjects():
    sys.exit(1)
sys.exit(app.exec())
