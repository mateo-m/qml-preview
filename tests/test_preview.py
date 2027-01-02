import ctypes
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from vif import preview as preview_module
from vif import qt
from vif.check import open_hidden
from vif.live import Live
from vif.qt import QtCore, QtGui

Qt = QtCore.Qt

UP, DOWN, MENU, OK = Qt.Key_Up, Qt.Key_Down, Qt.Key_F2, Qt.Key_Return


def wait_for_card(check):
    check.wait_for_text("Update failed")
    return check.problem


def test_qt_keeps_no_compiled_files_that_another_window_can_replace(app, tmp_path):
    # Qt reads the variables once, thus the app opens in a process of its own, without the ones that this process has set.
    variables = {name: value for name, value in os.environ.items() if name != "QML_DISABLE_DISK_CACHE"}
    script = "import sys\nfrom vif.check import open_hidden\nwith open_hidden(sys.argv[1]) as check: print(check.updates)"
    done = subprocess.run([sys.executable, "-c", script, str(app.folder)], env=variables | {"QML_DISK_CACHE_PATH": str(tmp_path / "compiled")},
                          capture_output=True, encoding="utf-8", timeout=60)
    assert "['opened']" in done.stdout, done.stderr
    assert not list(tmp_path.rglob("*.qmlc"))


def test_opens_the_app_and_gives_it_the_keys_of_the_remote(app):
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["Home", "Count 0", "Best 0"]
        check.press(UP, UP, DOWN, MENU)
        assert check.read_texts() == ["About", "Count 1", "Best 0"]


def test_a_save_reloads_the_app_and_keeps_the_place(app):
    with open_hidden(app.folder) as check:
        check.press(UP, UP, MENU)
        place = check.window.geometry()
        app.change("app/main.qml", '"Count "', '"Total "')
        check.wait_for_text("Total 2")
        assert check.sees("About")
        assert check.window.geometry() == place


def test_an_alias_of_a_property_that_is_gone(app):
    app.write("app/Look.qml", "import QtQuick 2.15\nItem {\n    property int turn: 1\n}\n")
    app.write("app/Panel.qml", "import QtQuick 2.15\nItem {\n    property alias turn: look.turn\n    Look { id: look }\n}\n")
    app.write("app/main.qml", 'import QtQuick 2.15\nItem {\n    Panel { id: panel }\n    Text { text: "Turn " + panel.turn }\n}\n')
    with open_hidden(app.folder) as check:
        app.change("app/Look.qml", "property int turn: 1", "")
        assert "alias" in wait_for_card(check)["message"]
        app.change("app/Look.qml", "Item {", "Item {\n    property int turn: 2")
        check.wait_for_text("Turn 2")


def test_a_handler_that_runs_while_the_first_row_is_made(app):
    app.write("app/Entry.qml", """import QtQuick 2.15
Item {
    property string done
    function grow() { done += "+" }
    onHeightChanged: grow()
    Component.onCompleted: grow()
    Text { text: index + parent.done }
}
""")
    app.write("app/main.qml", "import QtQuick 2.15\nListView { width: 50; height: 100; model: 2; delegate: Entry { width: 50; height: 20 } }\n")
    messages = []
    before = QtCore.qInstallMessageHandler(lambda kind, context, text: messages.append(text))
    try:
        with open_hidden(app.folder) as check:
            check.wait_for_text("0++")
            check.wait_for_text("1++")
    finally:
        QtCore.qInstallMessageHandler(before)
    assert not [text for text in messages if "Error" in text or "deprecated" in text]


def test_an_app_with_its_own_window(app):
    app.write("app/main.qml", """import QtQuick 2.15
import QtQuick.Window 2.15

Window {
    property int count: 0
    property string page: "Home"
    width: 640
    height: 360
    visible: true
    title: "Own window"
    TextInput { id: words; focus: true; width: 200; Keys.onUpPressed: count++ }
    Text { y: 40; text: "Count " + count }
}
""")
    with open_hidden(app.folder) as check:
        first = check.window
        assert (first.width(), first.height()) == (640, 360)
        check.press(UP, Qt.Key_A)
        assert check.read_texts() == ["a", "Count 1"]
        first.resize(700, 400)
        app.change("app/main.qml", '"Count "', '"Total "')
        check.wait_for_text("Total 1")
        assert (check.window.width(), check.window.height()) == (700, 400)

        app.change("app/main.qml", "width: 640", "width: 800")
        check.wait_until(lambda: check.window.width() == 800, "No new size")

        app.change("app/main.qml", "Window {", "Window { 1")
        wait_for_card(check)
        assert check.sees("Total 1")


def test_a_module_from_an_import_path(app):
    app.write("modules/Shapes/qmldir", "module Shapes\nBadge 1.0 Badge.qml\n")
    app.write("modules/Shapes/Badge.qml", 'import QtQuick 2.15\n\nText { text: "Badge" }\n')
    app.configure(imports=["modules"])
    app.change("app/main.qml", "import QtQuick 2.15", "import QtQuick 2.15\nimport Shapes 1.0")
    app.change("app/main.qml", "            Title { text: app.page }", "            Badge {}\n            Title { text: app.page }")
    with open_hidden(app.folder) as check:
        assert check.sees("Badge")


def test_two_saves_in_a_row_keep_the_place(app):
    app.change("preview/State.qml", "keeper.restored();", "app.wait(keeper.restored);")
    app.change("app/main.qml", "    Settings {", "    function wait(next) { late.next = next; late.start(); }\n    Timer { id: late; property var next; interval: 800; onTriggered: late.next() }\n    Settings {")
    app.change("preview/State.qml", "app.count = state.count;", "Qt.callLater(function () { app.count = state.count; });")
    with open_hidden(app.folder) as check:
        check.press(UP, UP)
        app.change("app/main.qml", '"Count "', '"Total "')
        check.wait_until(lambda: any(text.startswith("Total") for text in check.read_texts()), "No first reload")
        app.change("app/main.qml", '"Total "', '"Sum "')
        check.wait_for_text("Sum 2")


def test_a_broken_save_keeps_the_open_version_and_shows_the_place_of_the_error(app):
    with open_hidden(app.folder) as check:
        check.press(UP)
        page = check.page
        good = (app.folder / "app/Title.qml").read_text()
        app.write("app/Title.qml", good.replace("48", "48 48"))
        problem = wait_for_card(check)
        assert problem["place"].startswith(f"{(app.folder / 'app/Title.qml').as_posix()}:5:")
        assert [line for line in problem["code"] if line["isWrong"]] == [
            {"line": 5, "text": "    font.pixelSize: 48 48", "isWrong": True}]
        assert check.page is page
        assert check.sees("Count 1")
        assert "Update failed" in check.window.title()

        app.write("app/Title.qml", good)
        check.wait_until(lambda: not check.problem, "The card stays")
        assert not check.sees("Update failed")
        assert check.sees("Count 1")


def test_an_error_in_a_file_that_no_page_uses_yet_also_shows(app):
    with open_hidden(app.folder) as check:
        app.write("app/Later.qml", "import QtQuick 2.15\n\nItem { nothing: 1 }\n")
        assert "Later.qml:3" in wait_for_card(check)["place"]


def test_escape_hides_the_card_before_it_reaches_the_app(app):
    with open_hidden(app.folder) as check:
        app.write("app/Title.qml", "Text {")
        wait_for_card(check)
        check.press(Qt.Key_Escape)
        assert not check.sees("Update failed")
        assert check.sees("Home")


def test_new_and_deleted_files(app):
    with open_hidden(app.folder) as check:
        app.write("app/Extra.qml", 'Title { text: "Extra" }\n')
        app.change("app/main.qml", "            Title { text: app.page }", "            Extra {}\n            Title { text: app.page }")
        check.wait_for_text("Extra")
        (app.folder / "app/Extra.qml").unlink()
        assert "Extra is not a type" in wait_for_card(check)["message"]
        app.change("app/main.qml", "            Extra {}\n", "")
        check.wait_until(lambda: not check.problem and not check.sees("Extra"), "The deleted part stays")


@pytest.mark.parametrize(("name", "more"), [
    ("dot.png", ""), ("dot.png", "; cache: false"), ("dot", ""), ("dot.png?v=1", ""), ("./dot.png#top", ""),
    pytest.param("DOT.PNG", "", marks=pytest.mark.skipif(sys.platform != "win32", reason="Another file on this system")),
])
def test_a_changed_picture_replaces_the_old_one(app, name, more):
    picture = app.folder / "app/dot.png"
    make_dot(picture, "#ff0000")
    app.change("app/main.qml", "    FocusScope {", f'    Image {{ id: dot; source: "{name}"{more} }}\n    FocusScope {{')
    with open_hidden(app.folder) as check:
        assert read_corner(check) == "#ff0000"
        make_dot(picture, "#0000ff")
        check.wait_until(lambda: check.updates[-1] == "hot update", "No update")
        check.wait_until(lambda: read_corner(check) == "#0000ff", "The old picture stays", 5)


def test_a_changed_picture_for_a_dense_screen_replaces_the_old_one(app):
    """Qt reads the scale of the screen when it starts, thus this needs its own process."""
    picture = app.folder / "app/dot@2x.png"
    for name in ("dot.png", "dot@2x.png"):
        make_dot(app.folder / "app" / name, "#ff0000")
    app.write("app/main.qml", 'import QtQuick 2.15\nItem { Image { source: "dot.png"; width: 32; height: 32 } }\n')
    app.configure(keeper=None)
    code = f"""
import sys
sys.path[:0] = {[str(Path(__file__).parent)]!r}
from vif import qt
qt.choose({qt.version})
from vif.check import open_hidden
from test_preview import make_dot, read_corner
with open_hidden({str(app.folder)!r}) as check:
    print(read_corner(check))
    make_dot({str(picture)!r}, "#0000ff")
    check.wait_until(lambda: check.updates[-1] == "hot update", "No update")
    print(read_corner(check))
"""
    done = subprocess.run([sys.executable, "-c", code], env=os.environ | {"QT_SCALE_FACTOR": "2"}, capture_output=True, text=True, timeout=60)
    assert [line for line in done.stdout.splitlines() if line.startswith("#")] == ["#ff0000", "#0000ff"], done.stderr


def make_dot(file, color):
    image = QtGui.QImage(8, 8, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor(color))
    image.save(str(file))


def test_a_picture_of_a_failed_save_does_not_stay(app):
    make_dot(app.folder / "app/dot.png", "#ff0000")
    app.write("app/main.qml", "import QtQuick 2.15\nItem { Image { id: dot } }\n")
    app.configure(keeper=None)
    with open_hidden(app.folder) as check:
        app.change("app/main.qml", "Item {", "Item { required property int size;")
        make_dot(app.folder / "app/dot.png", "#0000ff")
        wait_for_card(check)
        app.change("app/main.qml", " required property int size;", "")
        make_dot(app.folder / "app/dot.png", "#ff0000")
        check.wait_until(lambda: not check.problem, "The card stays")
        check.evaluate("dot.source = 'dot.png'")
        check.wait_until(lambda: read_corner(check) == "#ff0000", "The picture of the failed save", 5)


def read_corner(check):
    file = check.preview.folder / "corner.jpg.png"
    check.take_picture(file)
    color = QtGui.QImage(str(file)).pixelColor(3, 3).name()
    file.unlink()
    return color


def test_settings_come_back_after_a_reload_and_after_a_restart(app, tmp_path):
    data = tmp_path / "data"
    with open_hidden(app.folder, data) as check:
        check.press(UP, UP, UP, OK)
        assert check.sees("Best 3")
        app.change("app/main.qml", '"Best "', '"Record "')
        check.wait_for_text("Record 3")
    with open_hidden(app.folder, data) as check:
        check.wait_for_text("Record 3")
        assert check.sees("Count 0")
    if sys.platform == "win32":
        assert b"best" not in (data / "saved.bin").read_bytes()
    else:
        assert os.stat(data / "saved.bin").st_mode & 0o777 == 0o600


def test_a_start_with_a_broken_file_opens_the_last_good_version(app, tmp_path):
    data = tmp_path / "data"
    with open_hidden(app.folder, data):
        pass
    app.write("app/Title.qml", "Text {")
    with open_hidden(app.folder, data) as check:
        assert "Title.qml:1" in wait_for_card(check)["place"]
        assert check.sees("Home")


def test_a_folder_can_have_another_place_in_the_app(app):
    app.write("packages/buttons/qml/qmldir", "Button 1.0 Button.qml\n")
    app.write("packages/buttons/qml/Button.qml", 'import QtQuick 2.15\nText { text: "Button" }\n')
    app.configure(folders=["app", {"from": "packages/buttons/qml", "to": "buttons"}])
    app.change("app/main.qml", "import fbx.application 1.0", 'import fbx.application 1.0\nimport "buttons"')
    app.change("app/main.qml", "            Title { text: app.page }", "            Button {}\n            Title { text: app.page }")
    with open_hidden(app.folder) as check:
        check.wait_for_text("Button")
        app.write("packages/buttons/qml/Button.qml", "import QtQuick 2.15\nText { tex: 1 }\n")
        assert "packages/buttons/qml/Button.qml:2" in wait_for_card(check)["place"]


@pytest.mark.parametrize("state", [
    "function read() { return '1'; } function restore() { throw Error('no'); }",
    "function read() { throw Error('no'); } function restore() {}",
])
def test_a_state_keeper_that_fails_does_not_hide_the_app(app, state):
    app.write("preview/State.qml", "import QtQuick 2.15\nItem { property var app; signal restored(); %s }\n" % state)
    with open_hidden(app.folder) as check:
        app.change("app/main.qml", '"Count "', '"Total "')
        check.wait_for_text("Total 0")
        check.wait_until(lambda: not check.preview.state, "The last picture stays over the app")


@pytest.mark.parametrize("text", [
    "Item { property var app }", "QtObject { property var app; signal restored() }",
    "Item { property var app; function restored() {} }", "Item { property var app; property bool restored }", "Item { property var app; signal restored(int code) }",
])
def test_a_state_keeper_that_is_not_one(app, text):
    with open_hidden(app.folder) as check:
        page, good = check.page, (app.folder / "preview/State.qml").read_text()
        app.write("preview/State.qml", f"import QtQuick 2.15\n{text}\n")
        assert wait_for_card(check)["message"] == "The state keeper must be an `Item` with `signal restored()`."
        assert check.page is page
        app.write("preview/State.qml", good)
        check.wait_until(lambda: not check.problem, "The card stays")


def test_a_change_of_the_state_keeper_is_followed(app):
    with open_hidden(app.folder) as check:
        page = check.page
        app.change("preview/State.qml", "app.count = state.count;", "app.count = state.count + 10;")
        check.wait_until(lambda: check.page is not page, "No reload")
        assert check.sees("Count 10")
        app.write("preview/State.qml", "Item {")
        assert "preview/State.qml:1" in wait_for_card(check)["place"]


def test_a_deleted_state_keeper_is_named(app):
    keeper = (app.folder / "preview/State.qml").read_text()
    with open_hidden(app.folder) as check:
        check.press(UP)
        page = check.page
        (app.folder / "preview/State.qml").unlink()
        app.change("app/main.qml", '"Count "', '"Total "')
        assert "The state keeper is not there" in wait_for_card(check)["message"]
        assert check.page is page
        app.write("preview/State.qml", keeper)
        check.wait_for_text("Total 1")
        assert not check.problem


def test_a_root_that_shows_nothing_keeps_the_open_version(app):
    with open_hidden(app.folder) as check:
        page, good = check.page, (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", "import QtQml 2.15\n\nQtObject {}\n")
        assert wait_for_card(check)["message"] == "The root object of the app must be an item or a window."
        assert check.page is page
        app.write("app/main.qml", good)
        check.wait_until(lambda: not check.problem, "The card stays")


def test_a_missing_entry_is_named(app):
    app.configure(entry="Main.qml")
    with open_hidden(app.folder) as check:
        assert "Main.qml" in wait_for_card(check)["message"]
        with pytest.raises(RuntimeError, match="No version of the app is open"):
            check.evaluate("count")


def test_a_singleton_that_comes_before_its_user(app):
    app.write("app/a/qmldir", "singleton Theme 1.0 Theme.qml\n")
    app.write("app/a/Theme.qml", 'pragma Singleton\nimport QtQuick 2.15\n\nQtObject { property string word: "Total " }\n')
    app.change("app/main.qml", "import QtQuick 2.15", 'import QtQuick 2.15\nimport "a"')
    app.change("app/main.qml", '"Count "', "Theme.word")
    with open_hidden(app.folder) as check:
        assert check.sees("Total 0")
        app.write("app/a/Theme.qml", 'pragma Singleton\nimport QtQuick 2.15\n\nQtObject { propert string word: "Total " }\n')
        assert "app/a/Theme.qml:4" in wait_for_card(check)["place"]


def test_a_folder_with_other_capitals(app):
    app.write("app/Parts/Words.qml", 'import QtQuick 2.15\nimport ".."\nTitle { text: "words" }')
    app.change("app/main.qml", "import QtQuick 2.15", 'import QtQuick 2.15\nimport "Parts"')
    app.change("app/main.qml", "            Title { text: app.page }", "            Words {}\n            Title { text: app.page }")
    with open_hidden(app.folder) as check:
        assert check.sees("words")
        (app.folder / "app/Parts").rename(app.folder / "app/parts")
        app.change("app/main.qml", '"Parts"', '"parts"')
        check.wait_until(lambda: "parts/Words.qml" in check.preview.hot.list_names(), "No update")
        app.change("app/parts/Words.qml", '"words"', '"new"')
        check.wait_for_text("new")
        assert check.updates[-1] == "hot update"


def test_a_folder_takes_the_place_of_a_file(app):
    app.write("app/data", "one")
    with open_hidden(app.folder) as check:
        (app.folder / "app/data").unlink()
        app.write("app/data/Words.qml", "import QtQuick 2.15\nItem {")
        app.change("app/main.qml", '"Count "', '"Total "')
        wait_for_card(check)
        app.write("app/data/Words.qml", "import QtQuick 2.15\nItem {}")
        check.wait_for_text("Total 0")
        (app.folder / "app/data/Words.qml").unlink()
        (app.folder / "app/data").rmdir()
        app.write("app/data", "two")
        app.change("app/main.qml", '"Total "', '"Sum "')
        check.wait_for_text("Sum 0")
        assert not check.problem


def test_a_folder_that_was_deleted_comes_back(app):
    copy = app.folder / "copy"
    shutil.copytree(app.folder / "app", copy)
    with open_hidden(app.folder) as check:
        shutil.rmtree(app.folder / "app")
        wait_for_card(check)
        shutil.copytree(copy, app.folder / "app")
        check.wait_until(lambda: not check.problem, "The card stays")
        app.change("app/main.qml", '"Count "', '"Total "')
        check.wait_for_text("Total 0")


@contextmanager
def keep_for_itself(path):
    """Open a file as a program that lets no other program read it."""
    create = ctypes.windll.kernel32.CreateFileW
    create.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(create(str(path), 0x80000000, 0, None, 3, 0, None))
    try:
        yield
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows refuses to read such a file")
@pytest.mark.parametrize("is_ours", [False, True])
def test_another_program_keeps_a_file_for_itself_while_the_preview_reads_it(app, is_ours):
    with open_hidden(app.folder) as check:
        preview = check.preview
        good = (app.folder / "app/Title.qml").read_text()
        # Only the moment is chosen here: after the files of the save are read, and before the card or the next version is ready.
        name, folder = ("plan", preview.hot.running) if is_ours else ("describe", None)
        owner = type(preview.hot) if is_ours else preview_module
        original = getattr(owner, name)

        def at_this_moment(*args):
            with keep_for_itself(folder / "Title.qml" if is_ours else app.folder / "app/Title.qml"):
                result = original(*args)
                if is_ours:
                    (folder / "Title.qml").read_bytes()
                return result

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(owner, name, at_this_moment)
            app.write("app/Title.qml", good.replace("48", "47" if is_ours else "48 48"))
            problem = wait_for_card(check)
        assert not problem["code"]
        if is_ours:
            # The edit that failed must not get lost when another file is the next one.
            app.change("app/main.qml", '"Count "', '"Total "')
            check.wait_for_text("Total 0")
            assert not check.problem
            assert "47" in (preview.hot.running / "Title.qml").read_text()
            assert check.updates[-1].startswith("opened again: ")
        else:
            app.write("app/Title.qml", good.replace("48", "46"))
            check.wait_until(lambda: not check.problem, "The card stays")


def test_a_folder_that_the_preview_cannot_follow_for_a_while(app):
    with open_hidden(app.folder) as check:
        with pytest.MonkeyPatch.context() as patch:
            def refuse(self):
                raise OSError("The network name is no longer available")
            patch.setattr(Live, "find_tops", refuse)
            app.change("app/main.qml", '"Count "', '"Total "')
            check.wait_until(lambda: check.problem and "network name" in check.problem["message"], "No card")
        check.wait_until(lambda: not check.problem, "The card stays")
        check.wait_for_text("Total 0")


def test_a_new_name_with_only_other_capitals(app):
    app.write("app/Words.qml", 'Title { text: "words" }')
    app.change("app/main.qml", "            Title { text: app.page }", "            Words {}\n            Title { text: app.page }")
    with open_hidden(app.folder) as check:
        assert check.sees("words")
        (app.folder / "app/Words.qml").rename(app.folder / "app/WORDS.qml")
        app.change("app/main.qml", "            Words {}\n", "            WORDS {}\n            Title { text: \"new\" }\n")
        check.wait_for_text("new")
        assert check.sees("words")
        assert not check.problem
