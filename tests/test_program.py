"""The example in C++. It needs a built program: `pytest --program <file>`, with the libraries of Qt on the PATH."""
import pytest
from conftest import EXAMPLE, App

from qml_preview import qt
from qml_preview.check import open_hidden
from qml_preview.qt import QtCore

Qt = QtCore.Qt


@pytest.fixture
def tasks(tmp_path, pytestconfig):
    program = pytestconfig.getoption("--program")
    if not program:
        pytest.skip("Needs `--program`")
    app = App(tmp_path / "tasks", EXAMPLE / "tasks")
    app.configure(program=[program])
    return app


def test_shows_the_types_of_the_program(tasks):
    with open_hidden(tasks.folder) as check:
        assert f"Tasks on Qt {qt.version}." in check.read_texts()[0]
        assert "✓  Write the model" in check.read_texts()
        check.press(Qt.Key_H, Qt.Key_I, Qt.Key_Return)
        check.wait_for_text("○  hi")


def test_an_edit_an_error_and_a_recovery(tasks):
    with open_hidden(tasks.folder) as check:
        check.evaluate("draft.text = 'Half a task'")
        check.evaluate("[width = 700, height = 400]")
        tasks.change("qml/Main.qml", '"Open for "', '"Running for "')
        check.wait_until(lambda: any(text.startswith("Running for ") for text in check.read_texts()), "No new version")
        assert check.sees("Half a task")
        assert check.evaluate("[width, height]") == [700, 400]

        good = (tasks.folder / "qml/TaskRow.qml").read_text(encoding="utf-8")
        tasks.write("qml/TaskRow.qml", good.replace("radius: 12", "radius: 12 12"))
        check.wait_for_text("Update failed")
        assert check.problem["place"].startswith(f"{(tasks.folder / 'qml/TaskRow.qml').as_posix()}:12")
        assert check.sees("✓  Write the model")
        check.press(Qt.Key_Escape)
        assert not check.sees("Update failed")

        tasks.write("qml/TaskRow.qml", good.replace("✓  ", "Done: ").replace("signal clicked()", "signal clicked()\n\tproperty int size: 20"))
        tasks.change("qml/Main.qml", "label: model.title", "label: model.title; size: 24")
        check.wait_for_text("Done: Write the model")
        assert not check.sees("Update failed")
        assert check.sees("Half a task")


def test_a_new_file_needs_no_build(tasks):
    with open_hidden(tasks.folder) as check:
        tasks.write("qml/Hint.qml", 'import QtQuick 2.15\n\nText { text: "Type a task" }\n')
        tasks.change("qml/Main.qml", "\t\tListView {", "\t\tHint {}\n\n\t\tListView {")
        check.wait_for_text("Type a task")


def test_a_first_version_with_an_error_still_gets_its_card(tasks):
    good = (tasks.folder / "qml/Main.qml").read_text(encoding="utf-8")
    tasks.write("qml/Main.qml", good.replace("TaskModel { id: tasks }", "TaskMode { id: tasks }"))
    with open_hidden(tasks.folder) as check:
        assert "TaskMode is not a type" in check.problem["message"]
        assert "qml/Main.qml:17" in check.problem["place"]
        tasks.write("qml/Main.qml", good)
        check.wait_for_text("✓  Write the model")
        assert not check.problem


def test_a_program_that_is_not_there(tasks):
    tasks.configure(program=["build/no-such-program"])
    with open_hidden(tasks.folder) as check:
        assert "Build the app first" in check.problem["message"]
