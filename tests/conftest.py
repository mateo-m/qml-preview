import json
import os
import sys
from pathlib import Path
from shutil import copytree, ignore_patterns

os.environ |= {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"}

import pytest

from qml_preview import qt

EXAMPLE = Path(__file__).parents[1] / "example"


def pytest_addoption(parser):
    parser.addoption("--qt", type=int, choices=(5, 6), default=5, help="the Qt that the tests use")
    parser.addoption("--program", help="the built program of example/tasks, for the same version of Qt")


def pytest_configure(config):
    # A test file takes its parts of Qt when pytest reads it.
    qt.choose(config.getoption("--qt"))


class App:
    """A copy of the example that a test can change."""

    def __init__(self, folder, example):
        self.folder = folder
        copytree(example, folder, ignore=ignore_patterns("tasks", "build"))
        self.configure(qt=qt.version)

    def write(self, name, text):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def change(self, name, old, new):
        text = (self.folder / name).read_text(encoding="utf-8")
        assert old in text
        self.write(name, text.replace(old, new))

    def configure(self, **fields):
        config = json.loads((self.folder / "preview.json").read_text()) | fields
        self.write("preview.json", json.dumps({name: value for name, value in config.items() if value is not None}))

    def add_build(self, script, **more):
        """Use a Python script as the build command."""
        self.write("tools/build.py", script)
        self.configure(build={"command": [sys.executable, "tools/build.py"], **more})


@pytest.fixture
def app(tmp_path):
    return App(tmp_path / "counter", EXAMPLE)
