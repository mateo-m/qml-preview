"""The `qml` and `qmltestrunner` tools of Qt, which the PyQt5 wheels do not contain."""
import ctypes
import sys
from pathlib import Path

import PyQt5
from PyQt5.QtCore import QCoreApplication, QUrl
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtQml import QQmlApplicationEngine

QT = Path(PyQt5.__file__).parent / "Qt5"


def run_tests(arguments):
    if sys.platform == "win32":
        run = getattr(ctypes.CDLL(str(QT / "bin/Qt5QuickTest.dll")), "?quick_test_main@@YAHHPEAPEADPEBD1@Z")
    else:
        run = ctypes.CDLL(str(next((QT / "lib").glob("libQt5QuickTest.*5"))))._Z15quick_test_mainiPPcPKcS2_
    words = [word.encode() for word in ["qmltestrunner", *arguments, "-import", str(QT / "qml")]]
    return run(len(words), (ctypes.c_char_p * (len(words) + 1))(*words, None), b"tests", b"")


def run_file(arguments):
    app = QGuiApplication(["qml", *arguments])
    engine = QQmlApplicationEngine()
    engine.addImportPath(str(QT / "qml"))
    engine.addImportPath(arguments[arguments.index("-I") + 1])
    engine.exit.connect(QCoreApplication.exit)
    engine.load(QUrl.fromLocalFile(arguments[arguments.index("-I") + 2]))
    return app.exec_() if engine.rootObjects() else 1


sys.exit({"qmltestrunner": run_tests, "qml": run_file}[sys.argv[1]](sys.argv[2:]))
