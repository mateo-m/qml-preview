import os
import subprocess
import sys
from pathlib import Path

import pytest

from qml_preview import stand_ins_folder

FOLDER = Path(__file__).parent

pytest.importorskip("PyQt5", reason="Needs the test tools of Qt 5")


def run_tool(*words):
    return subprocess.run([sys.executable, str(FOLDER / "qt_tool.py"), *(str(word) for word in words)],
                          capture_output=True, encoding="utf-8", timeout=60,
                          # On Windows, Qt keeps its messages away from a stderr that is not a console.
                          env=os.environ | {"QT_FORCE_STDERR_LOGGING": "1"})


def test_qmltestrunner(tmp_path):
    result = tmp_path / "result.txt"
    done = run_tool("qmltestrunner", "-import", stand_ins_folder, "-input", FOLDER / "stand-ins", "-o", f"{result},txt")
    assert done.returncode == 0, result.read_text()
    assert "PASS   : tests::StandIns::test_device" in result.read_text()


def test_qml_with_saved_values():
    done = run_tool("qml", "-I", stand_ins_folder, FOLDER / "stand-ins/saved.qml", "--",
                    '--saved={"token":"abc"}', "--saved-after=400")
    assert done.returncode == 0, done.stderr
    assert "abc late" in done.stderr
