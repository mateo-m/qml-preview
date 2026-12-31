"""Hot updates: which changes keep the app that runs, and which open it again."""
import os
import sys
from shutil import copyfile

import pytest

from qml_preview.check import open_hidden
from qml_preview.hot import add_marks, add_script_marks, read_first
from qml_preview.qt import QtCore
from qml_preview.syntax import Unreadable, read_qml, read_script

Qt = QtCore.Qt

MAIN = """import QtQuick 2.15
import "lib.js" as Lib

Item {
	id: app

	property int count: 1
	property int ticks: 0
	property string begun: ""
	readonly property int half: 50
	readonly property string kept: [draft.text, draft.activeFocus, list.contentY, ticks > 0].join()

	signal hit(int by)

	function price(value) { return value * 2 }
	function start() { begun = "yes" }

	width: 640
	height: 480
	onHit: count += by
	Component.onCompleted: start()

	Timer { interval: 10; running: true; repeat: true; onTriggered: app.ticks++ }
	TextInput { id: draft; focus: true; width: 200; height: 20 }
	Column {
		id: column

		y: 30
		Text { id: total; text: "Count " + count; font { pixelSize: 11; bold: true } }
		Text { text: "Price " + price(count) }
		Text { text: "Twice " + Lib.twice(count) }
		Card { title: "First" }
		Card { title: "Second" }
	}
	ListView {
		id: list

		x: 300
		width: 200
		height: 100
		model: 50
		delegate: Item {
			width: 200
			height: 20
			Text { text: "Row " + index }
		}
	}
	Loader { id: late; active: false; sourceComponent: Component { Card { title: "Late" } } }
	Item { states: State { PropertyChanges { target: list; x: 320 } } }
}
"""
CARD = """import QtQuick 2.15

Rectangle {
	id: card

	property string title: "None"
	property int opened: 0

	function open() { opened += 1; return opened }

	width: 100
	height: 20
	color: "#102030"
	Text { text: card.title + "!" }
}
"""
LIB = """.pragma library

var calls = 0;

function twice(value) {
	calls++;
	return value * 2;
}
"""


@pytest.fixture
def hot(app):
    app.configure(keeper=None)
    app.write("app/main.qml", MAIN)
    app.write("app/Card.qml", CARD)
    app.write("app/lib.js", LIB)
    return app


def save(check, app, name, old, new):
    """What the preview did with an edit: an item of `updates`, or the message of the card."""
    count, problem = len(check.updates), check.problem
    app.change(f"app/{name}", old, new)
    check.wait_until(lambda: len(check.updates) > count or check.problem not in (None, problem), "No answer")
    return check.updates[-1] if len(check.updates) > count else check.problem["message"]


def use(check):
    """Bring the app in a state that a new start does not have."""
    check.press(Qt.Key_A, Qt.Key_B)
    check.evaluate("list.contentY = 105")
    check.wait_until(lambda: check.evaluate("kept") == "ab,true,105,true", "The app did not take its state")


def read_column(check):
    return [text for text in check.read_texts() if text.startswith(("Count", "Price", "Twice", "Sum", "First", "Second", "Late", "New"))]


def read_row(check):
    return check.evaluate("list.itemAt(10, list.contentY + 10).children[0].text")


def test_edits_of_a_property_a_component_and_a_script_keep_all_the_state(hot):
    with open_hidden(hot.folder) as check:
        use(check)
        page = check.page
        assert save(check, hot, "main.qml", '"Count " + count', '"Sum " + count') == "hot update"
        assert save(check, hot, "Card.qml", 'card.title + "!"', 'card.title + "?"') == "hot update"
        assert save(check, hot, "lib.js", "value * 2", "value * 7") == "hot update"
        assert read_column(check) == ["Sum 1", "Price 2", "Twice 7", "First?", "Second?"]
        assert check.evaluate("Lib.calls") > 1
        check.evaluate("count = 2")
        assert read_column(check)[:3] == ["Sum 2", "Price 4", "Twice 14"]
        assert check.evaluate("kept") == "ab,true,105,true"
        ticks = check.evaluate("ticks")
        check.wait_until(lambda: check.evaluate("ticks") > ticks, "The timer stopped")
        assert check.page is page
        assert "Hot update" in check.window.title()


@pytest.mark.parametrize(("name", "old", "new", "words", "value"), [
    ("main.qml", "value * 2", "value * 100", "price(count)", 100),
    ("main.qml", "half: 50", "half: 60", "half", 60),
    ("main.qml", "pixelSize: 11", "pixelSize: 21", "total.font.pixelSize", 21),
    ("main.qml", "count += by", "count += by * 10", "(hit(2), count)", 21),
    ("main.qml", "ticks++", "ticks = -100", "(ticks = -100, 1)", 1),
    ("main.qml", "y: 30", "y: 30; opacity: 0.5", "column.opacity", 0.5),
    ("Card.qml", "opened += 1", "opened += 5", "column.children[3].open()", 5),
    ("Card.qml", "#102030", "#203040", "String(column.children[3].color)", "#203040"),
    ("main.qml", '"Row " + index', '"Line " + index', "list.itemAt(10, 10).children[0].text", "Line 0"),
])
def test_a_small_edit_is_hot(hot, name, old, new, words, value):
    with open_hidden(hot.folder) as check:
        assert save(check, hot, name, old, new) == "hot update"
        assert check.evaluate(words) == value


def test_items_come_go_and_change_in_their_place(hot):
    with open_hidden(hot.folder) as check:
        use(check)
        assert save(check, hot, "main.qml", '\t\tCard { title: "First" }', '\t\tText { text: "New" }\n\t\tCard { title: "First" }') == "hot update"
        assert read_column(check)[2:] == ["Twice 2", "New", "First!", "Second!"]
        assert save(check, hot, "main.qml", '"New"', '"Newer"') == "hot update"
        assert save(check, hot, "main.qml", '\t\tCard { title: "First" }\n', "") == "hot update"
        assert read_column(check)[2:] == ["Twice 2", "Newer", "Second!"]
        # A new property needs a new object: only this part is made again.
        assert save(check, hot, "main.qml", 'Text { text: "Newer" }', 'Text { property int own: 4; text: "New " + own }') == "hot update"
        assert read_column(check)[2:] == ["Twice 2", "New 4", "Second!"]
        assert check.evaluate("kept") == "ab,true,105,true"


def test_an_edit_of_a_singleton(hot):
    hot.write("app/theme/qmldir", "singleton Theme 1.0 Theme.qml\n")
    hot.write("app/theme/Theme.qml", 'pragma Singleton\nimport QtQuick 2.15\n\nQtObject {\n\tproperty string word: "Price "\n}\n')
    hot.change("app/main.qml", 'import "lib.js" as Lib', 'import "lib.js" as Lib\nimport "theme"')
    hot.change("app/main.qml", '"Price " +', "Theme.word +")
    with open_hidden(hot.folder) as check:
        assert read_column(check)[1] == "Price 2"
        assert save(check, hot, "theme/Theme.qml", "Price", "New") == "hot update"
        assert read_column(check)[1] == "New 2"


def test_a_view_with_a_new_delegate_stays_where_it_is(hot):
    with open_hidden(hot.folder) as check:
        use(check)
        assert save(check, hot, "main.qml", 'Text { text: "Row " + index }', 'property int own: index\n\t\t\tText { text: "Own " + own }') == "hot update"
        assert read_row(check) == "Own 5"
        assert check.evaluate("kept") == "ab,true,105,true"


def test_parts_that_open_after_an_update_have_it_too(hot):
    with open_hidden(hot.folder) as check:
        assert save(check, hot, "Card.qml", 'card.title + "!"', 'card.title + "?"') == "hot update"
        assert save(check, hot, "main.qml", '"Row " + index', '"Line " + index') == "hot update"
        check.evaluate("(late.active = true, list.contentY = 600)")
        assert "Late?" in read_column(check)
        assert read_row(check) == "Line 30"


def test_a_late_part_that_cannot_get_its_update_opens_the_app_again(hot):
    hot.change("app/main.qml", 'Component { Card { title: "Late" } }', 'Component { Column { Repeater { model: 3; Text { text: "Late " + color.width; Item { id: color; width: 5 } } } } }')
    with open_hidden(hot.folder) as check:
        assert save(check, hot, "main.qml", '"Late " + color.width', '"Later " + color.width') == "hot update"
        check.evaluate("late.active = true")
        check.wait_until(lambda: len(check.updates) == 3, "The late part stays old")
        assert check.updates[-1] == "opened again: color is an id and a property"
        # The other two late texts said the same.
        assert save(check, hot, "main.qml", '"Later "', '"Latest "') == "hot update"
        assert len(check.updates) == 4


@pytest.mark.parametrize(("name", "old", "new", "reason"), [
    ("main.qml", "ticks: 0", "ticks: 0; property int more: 1", "main.qml:4 declares other properties, signals or components"),
    ("main.qml", "import QtQuick 2.15", "import QtQuick 2.14", "main.qml has other imports"),
    ("main.qml", "x: 300", "x: 310", "x at main.qml:35 also changes in a state or a binding"),
    ("main.qml", '"yes"', '"no"', "start() can run at the start"),
    ("main.qml", "Component.onCompleted: start()", "Component.onCompleted: { start() }", "Component.onCompleted at main.qml:4 runs only at the start"),
    ("Card.qml", '"None"', '"Nothing"', "title at Card.qml:3 can have another value where the component is used"),
    ("lib.js", "calls = 0", "calls = 1", "the code outside the functions of lib.js changed"),
    ("lib.js", "value * 2", "value *", None),
])
def test_other_edits_open_the_app_again_and_give_the_reason(hot, name, old, new, reason):
    with open_hidden(hot.folder) as check:
        page = check.page
        done = save(check, hot, name, old, new)
        if reason:
            assert done == f"opened again: {reason}"
            assert check.page is not page
        else:
            assert "Expected token" in done
            assert check.page is page


def test_the_size_of_a_page_in_a_loader(hot):
    hot.change("app/main.qml", "id: late; active: false;", "id: late; width: 90; height: 90;")
    with open_hidden(hot.folder) as check:
        assert save(check, hot, "main.qml", 'title: "Late"', 'title: "Late"; width: 50') == "opened again: the QQuickLoader around it can set its width"
        assert check.evaluate("late.item.width") == 90


def test_an_error_does_not_end_the_hot_updates(hot):
    with open_hidden(hot.folder) as check:
        use(check)
        page = check.page
        assert "tex" in save(check, hot, "main.qml", 'text: "Price "', 'tex: "Price "')
        assert save(check, hot, "main.qml", 'tex: "Price "', 'text: "New "') == "hot update"
        assert not check.problem
        assert read_column(check)[1] == "New 2"
        assert check.page is page
        assert check.evaluate("kept") == "ab,true,105,true"


def test_a_part_with_typed_text_waits_for_the_state_keeper(hot):
    hot.write("preview/State.qml", """import QtQuick 2.15

Item {
	property var app
	signal restored()

	function read() { return app.draft }
	function restore(text) { app.draft = text; restored() }
}
""")
    hot.configure(keeper="preview/State.qml")
    hot.change("app/main.qml", "property int ticks: 0", "property int ticks: 0\n\tproperty alias draft: draft.text")
    hot.change("app/main.qml", "TextInput { id: draft;", "Item { id: form; TextInput { id: draft; visible: form.visible;")
    hot.change("app/main.qml", "height: 20 }\n\tColumn", "height: 20 } }\n\tColumn")
    with open_hidden(hot.folder) as check:
        check.press(Qt.Key_A, Qt.Key_B)
        assert save(check, hot, "main.qml", "Item { id: form;", "Item { id: form; property int own: 1;").startswith("opened again: ")
        assert check.evaluate("draft.text") == "ab"


def test_a_key_opens_the_app_again(hot):
    with open_hidden(hot.folder) as check:
        check.evaluate("count = 5")
        check.press(Qt.Key_F5)
        check.wait_until(lambda: check.updates[-1] == "opened again: F5", "Still the same app")
        assert check.evaluate("count") == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Needs two fonts of Windows")
def test_a_changed_font_replaces_the_old_one(hot):
    fonts = f"{os.environ["WINDIR"]}/Fonts"
    copyfile(f"{fonts}/georgia.ttf", hot.folder / "app/house.ttf")
    hot.change("app/main.qml", 'Text { text: "Price "', 'FontLoader { id: house; source: "house.ttf" }\n\t\tText { id: priced; font.family: house.name; text: "Price "')
    with open_hidden(hot.folder) as check:
        assert check.evaluate("house.name") == "Georgia"
        copyfile(f"{fonts}/cour.ttf", hot.folder / "app/house.ttf")
        check.wait_until(lambda: check.evaluate("house.name") == "Courier New", "The old font stays")


@pytest.mark.parametrize("text", [
    'import QtQuick 2.15\nItem { function price(a) { return /[/"]/.test(a) ? `${a + `}`}` : a } }\n',
    "import QtQuick 2.15\nItem {\n\tproperty var all: ({ a: 1, b: [2] })\n\tproperty list<Item> parts: [Item {}, Item {}]\n\ton_Hit: if (a) b(); else c()\n\tBehavior on x { NumberAnimation {} }\n}\n",
    MAIN, CARD,
])
def test_our_additions_do_not_move_a_line(text):
    marked = add_marks(read_first("a.qml", text), "a.qml", 0)
    assert marked.count("\n") == text.count("\n")
    assert "qmlPreview" in marked


def test_a_file_that_ends_anywhere_is_refused_or_read():
    for read, text in ((read_qml, MAIN), (read_script, LIB)):
        for at in range(len(text)):
            for cut in (text[:at], text[at:]):
                try:
                    doc = read(cut)
                except Unreadable:
                    continue
                if doc.root:
                    add_marks(read_first("a.qml", cut), "a.qml", 0)
                else:
                    add_script_marks(doc, "a.js", 0)
