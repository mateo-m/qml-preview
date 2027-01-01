"""Programs. The example in C++ needs a built one: `pytest --program <file>`, with the libraries of Qt on the PATH."""
import sys
from pathlib import Path
from time import monotonic

import pytest
from conftest import EXAMPLE, App

from qml_preview import program, qt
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


@pytest.fixture
def small(app):
    """An app that `small_program.py` runs. PyQt5 has nothing that turns on the debugger of Qt."""
    if qt.version == 5:
        pytest.skip("Needs PySide6")
    app.write("app/main.qml", '''import QtQuick 2.15
import QtQuick.Window 2.15

Window {
	visible: true
	width: 100
	height: 120
	Text { text: "good" }
}
''')

    def use(mode):
        app.configure(keeper=None, program=[sys.executable, str(Path(__file__).with_name("small_program.py")), mode])
        return app
    return use


def test_an_object_that_the_program_can_find_stays_until_a_new_start(small):
    app = small("disk")
    app.change("app/main.qml", 'Text { text: "good" }', 'Text { text: "good" }\n\tItem { Text { objectName: "found"; text: "old" } }')
    with open_hidden(app.folder) as check:
        app.change("app/main.qml", '\n\tItem { Text { objectName: "found"; text: "old" } }', "")
        check.wait_until(lambda: len(check.updates) == 2, "No update", 10)
        assert check.updates[-1] == "opened again: the program can find the changed object by its name"


def test_an_object_of_a_component_that_the_program_can_find(small):
    app = small("disk")
    app.write("app/Card.qml", 'import QtQuick 2.15\nItem { Text { objectName: "found" } }')
    app.change("app/main.qml", 'Text { text: "good" }', 'Text { text: "good" }\n\tCard {}')
    with open_hidden(app.folder) as check:
        app.change("app/main.qml", "\n\tCard {}", "")
        check.wait_until(lambda: len(check.updates) == 2, "No update", 10)
        assert check.updates[-1] == "opened again: the program can find the changed object by its name"


@pytest.mark.parametrize(("body", "old", "new"), [
    ("", 'Text { text: "good" }', 'Text { text: "good" }\n\tCard {}'),
    ('Card { text: "old" }', '"old"', '"new"'),
])
def test_a_component_with_an_object_name_that_comes_or_changes(small, body, old, new):
    app = small("disk")
    app.write("app/Card.qml", 'import QtQuick 2.15\nText { objectName: "found" }')
    app.change("app/main.qml", 'Text { text: "good" }', f'Text {{ text: "good" }}\n\t{body}')
    with open_hidden(app.folder) as check:
        app.change("app/main.qml", old, new)
        check.wait_until(lambda: len(check.updates) == 2, "No update", 10)
        assert check.updates[-1] == "opened again: the program can find the changed object by its name"


def test_a_component_whose_user_gives_it_an_object_name(small):
    app = small("disk")
    app.write("app/Card.qml", 'import QtQuick 2.15\nText { text: "old" }')
    app.change("app/main.qml", 'Text { text: "good" }', 'Text { text: "good" }\n\tCard { objectName: "found" }')
    with open_hidden(app.folder) as check:
        app.change("app/Card.qml", '"old"', '"new"')
        check.wait_until(lambda: len(check.updates) == 2, "No update", 10)
        assert check.updates[-1] == "opened again: the program can find the changed object by its name"


def test_a_state_keeper_that_cannot_start_leaves_the_last_one(small):
    app = small("disk")
    app.write("preview/State.qml", "import QtQuick 2.15\nItem { property var app; signal restored(); function read() { return app.draft } function restore(text) { app.draft = text } }")
    app.configure(keeper="preview/State.qml")
    app.change("app/main.qml", "\twidth: 100", '\twidth: 100\n\tproperty string draft: "first"')
    with open_hidden(app.folder) as check:
        check.evaluate('draft = "Ana"')
        app.change("preview/State.qml", "property var app;", "property var app; required property int size;")
        check.wait_until(lambda: check.problem and not check.preview.is_busy, "No card", 10)
        assert check.problem["place"].startswith((app.folder / "preview/State.qml").as_posix())
        assert check.evaluate("draft") == "Ana"
        app.write("preview/State.qml", (app.folder / "preview/State.qml").read_text().replace(" required property int size;", "").replace(" signal restored();", ""))
        check.wait_until(lambda: check.problem["message"].endswith("`signal restored()`.") and not check.preview.is_busy, "No card", 10)
        assert check.evaluate("draft") == "Ana"
        app.change("preview/State.qml", "function read", "signal restored(); function read")
        check.wait_until(lambda: not check.problem, "The card stays", 10)
        assert check.evaluate("draft") == "Ana"
        app.change("preview/State.qml", "signal restored()", "signal restored(int code)")
        check.wait_until(lambda: check.problem and not check.preview.is_busy, "No card", 10)
        assert check.problem["message"] == "The state keeper must be an `Item` with `signal restored()`."
        assert check.evaluate("draft") == "Ana"
        app.change("preview/State.qml", "signal restored(int code)", "signal restored")
        check.wait_until(lambda: not check.problem, "The card stays", 10)
        app.change("preview/State.qml", "signal restored;", "function restored() {}")
        check.wait_until(lambda: check.problem and not check.preview.is_busy, "No card", 10)
        assert check.problem["message"] == "The state keeper must be an `Item` with `signal restored()`."
        app.change("preview/State.qml", "function restored() {}", "signal restored();")
        check.wait_until(lambda: not check.problem, "The card stays", 10)
        app.change("preview/State.qml", "Item {", "QtObject {")
        check.wait_until(lambda: check.problem and not check.preview.is_busy, "No card", 10)
        assert check.problem["message"] == "The state keeper must be an `Item` with `signal restored()`."
        assert check.evaluate("draft") == "Ana"


@pytest.mark.parametrize("mode", ["disk", "own"])
def test_a_program_hears_one_time_that_its_state_is_back(small, mode):
    app = small(mode)
    app.write("preview/State.qml", "import QtQuick 2.15\nItem { property var app; signal restored(); onRestored: app.restores++; "
              "function read() { return app.draft } function restore(text) { app.draft = text; restored() } }")
    app.configure(keeper="preview/State.qml")
    app.change("app/main.qml", "\twidth: 100", '\twidth: 100\n\tproperty string draft: "first"\n\tproperty int restores')
    with open_hidden(app.folder) as check:
        assert check.evaluate("restores") == 0
        for at, draft in enumerate(("Ana", "", "Paris")):
            check.evaluate(f"draft = {draft!r}")
            app.change("app/main.qml", "\twidth: 100", f"\twidth: 100\n\tproperty int more{at}")
            check.wait_until(lambda at=at: len(check.updates) == at + 2, "No update", 10)
            assert check.evaluate("[draft, restores].join()") == f"{draft},1"


def test_a_program_that_opens_again_twice_still_gets_its_state_back(small):
    app = small("disk")
    app.write("preview/State.qml", """import QtQuick 2.15
Item {
	property var app
	signal restored()
	function read() { return app.draft }
	function restore(text) { app.given = text; app.draft = "half" }
	Connections { target: app; function onDraftChanged() { if (app.draft === "ready") restored() } }
}
""")
    app.configure(keeper="preview/State.qml")
    app.change("app/main.qml", "\twidth: 100", '\twidth: 100\n\tproperty string draft: "first"\n\tproperty string given')
    with open_hidden(app.folder) as check:
        def add(name):
            count = len(check.updates)
            app.change("app/main.qml", "\twidth: 100", f"\twidth: 100\n\tproperty int {name}")
            check.wait_until(lambda: len(check.updates) > count, "No update", 10)
            return check.evaluate("given")

        check.evaluate('draft = "Ana"')
        assert add("one") == "Ana"
        assert add("two") == "Ana"
        check.evaluate('draft = "ready"')
        check.evaluate('draft = "Paris"')
        assert add("three") == "Paris"


@pytest.mark.parametrize("mode", ["disk", "own"])
def test_a_program_keeps_its_last_good_page(small, mode):
    app = small(mode)
    with open_hidden(app.folder) as check:
        # Qt finds this error only when it makes the objects. The program is then gone.
        app.change("app/main.qml", "\theight: 120", "\theight: 120\n\trequired property int size")
        check.wait_until(lambda: check.problem, "No card", 30)
        check.wait_until(lambda: check.page and check.sees("good"), "The last good page is gone", 30)
        app.change("app/main.qml", "\n\trequired property int size", "")
        check.wait_until(lambda: not check.problem, "The card stays", 30)
        assert check.sees("good")


@pytest.mark.parametrize("mode", ["disk", "own"])
def test_a_program_stays_when_its_entry_goes(small, mode):
    app = small(mode)
    with open_hidden(app.folder) as check:
        good = (app.folder / "app/main.qml").read_text()
        app.change("app/main.qml", '"good"', '"new"')
        check.wait_until(lambda: check.sees("new"), "No update", 5)
        assert check.updates == ["opened", "hot update"]
        process = check.preview.process
        (app.folder / "app/main.qml").unlink()
        check.wait_until(lambda: check.problem, "No card", 5)
        assert "The app has no main.qml" in check.problem["message"]
        assert check.preview.process is process
        assert check.sees("new")
        app.write("app/main.qml", good.replace("width: 100", "width: 100 100"))
        check.wait_until(lambda: check.problem and check.problem["place"].partition("main.qml")[2].startswith(":6"), "No place", 5)
        app.write("app/main.qml", good.replace("good", "better"))
        check.wait_until(lambda: check.sees("better"), "No version after the error", 10)
        assert not check.problem


def test_a_program_that_opens_nothing_gets_a_card(small, monkeypatch):
    monkeypatch.setattr(program, "START_LIMIT", 2000)
    app, start = small("nothing"), monotonic()
    with open_hidden(app.folder) as check:
        assert check.problem
        assert not check.page
        assert monotonic() - start < 10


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

        assert check.updates == ["opened", "hot update"]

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
        assert check.updates[-1].startswith("opened again: ")


def test_a_hot_update_keeps_the_objects_in_cpp(tasks):
    with open_hidden(tasks.folder) as check:
        check.press(Qt.Key_H, Qt.Key_I, Qt.Key_Return)
        check.wait_for_text("○  hi")
        check.evaluate("draft.text = 'Half a task'")
        process = check.preview.process
        tasks.change("qml/TaskRow.qml", '"✓  "', '"Done: "')
        check.wait_for_text("Done: Write the model")
        # A new row is made from the old compiled file, and gets the update.
        check.evaluate("(tasks.add('late'), tasks.toggle(3))")
        check.wait_for_text("Done: late")
        assert check.sees("○  hi")
        assert check.sees("Half a task")
        assert check.preview.process is process
        assert check.updates == ["opened", "hot update"]


def test_a_late_part_that_cannot_get_its_update_starts_the_program_again(tasks):
    tasks.change("qml/Main.qml", "\tColumn {\n\t\tx: 48", """\tLoader {
\t\tid: late

\t\tactive: false
\t\tsourceComponent: Component { Text { text: "Late " + color.width; Item { id: color; width: 5 } } }
\t}
\tColumn {
\t\tx: 48""")
    with open_hidden(tasks.folder) as check:
        tasks.change("qml/Main.qml", '"Late "', '"Later "')
        check.wait_until(lambda: len(check.updates) == 2, "No update")
        check.evaluate("late.active = true")
        check.wait_until(lambda: len(check.updates) == 3, "The late part stays old")
        assert check.updates[1:] == ["hot update", "opened again: color is an id and a property"]


def test_the_program_stays_when_its_entry_goes(tasks):
    with open_hidden(tasks.folder) as check:
        process, good = check.preview.process, (tasks.folder / "qml/Main.qml").read_text(encoding="utf-8")
        check.evaluate("draft.text = 'Half a task'")
        (tasks.folder / "qml/Main.qml").unlink()
        check.wait_for_text("Update failed")
        assert "which is the `entry` of preview.json" in check.problem["message"]
        assert check.preview.process is process
        tasks.write("qml/Main.qml", good)
        check.wait_until(lambda: not check.problem, "The card stays")
        assert check.sees("Half a task")


def test_a_file_that_was_missing_can_come_later(tasks):
    with open_hidden(tasks.folder) as check:
        tasks.change("qml/Main.qml", "\t\tListView {", "\t\tHint {}\n\n\t\tListView {")
        check.wait_until(lambda: check.problem, "No card")
        assert "Hint is not a type" in check.problem["message"]
        tasks.write("qml/Hint.qml", 'import QtQuick 2.15\n\nText { text: "Type a task" }\n')
        check.wait_for_text("Type a task")
        assert not check.problem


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
        with pytest.raises(RuntimeError, match="No version of the app is open"):
            check.evaluate("count")


def test_a_singleton(tasks):
    tasks.write("qml/a/qmldir", "singleton Theme 1.0 Theme.qml\n")
    tasks.write("qml/a/Theme.qml", 'pragma Singleton\nimport QtQuick 2.15\n\nQtObject { property string word: "Runs on Qt " }\n')
    tasks.change("qml/Main.qml", "import QtQuick 2.15", 'import QtQuick 2.15\nimport "a"')
    tasks.change("qml/Main.qml", '"Tasks on Qt "', "Theme.word")
    with open_hidden(tasks.folder) as check:
        check.evaluate("draft.text = 'Half a task'")
        assert check.read_texts()[0].startswith("Runs on Qt")
        tasks.change("qml/a/Theme.qml", "Runs", "Works")
        check.wait_until(lambda: check.read_texts()[0].startswith("Works on Qt"), "No update")
        assert check.updates == ["opened", "hot update"]
        tasks.change("qml/Main.qml", "import QtQuick 2.15", "import QtQuick 2.14")
        check.wait_until(lambda: len(check.updates) == 3, "No new start")
        assert check.read_texts()[0].startswith("Works on Qt")
