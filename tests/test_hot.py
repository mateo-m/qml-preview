"""Hot updates: which changes keep the app that runs, and which open it again."""
import os
import sys
from shutil import copyfile
from time import perf_counter

import pytest

from qml_preview.check import open_hidden
from qml_preview.hot import Comparison, Version, add_marks, add_script_marks, read_first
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
	return value * 2;
}

function call() {
	return ++calls;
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
        check.evaluate("Lib.call()")
        page = check.page
        assert save(check, hot, "main.qml", '"Count " + count', '"Sum " + count') == "hot update"
        assert save(check, hot, "Card.qml", 'card.title + "!"', 'card.title + "?"') == "hot update"
        assert save(check, hot, "lib.js", "value * 2", "value * 7") == "hot update"
        assert read_column(check) == ["Sum 1", "Price 2", "Twice 7", "First?", "Second?"]
        assert check.evaluate("Lib.calls") == 1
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
    ("lib.js", "++calls", "calls += 5", "Lib.call()", 5),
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
    ("main.qml", "x: 300", "x: 310", "x at main.qml:35 also changes in a state, a binding or an animation"),
    ("main.qml", '"yes"', '"no"', "start ran already"),
    ("main.qml", "ticks++", "ticks += 2", "onTriggered ran already"),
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
        # `Card` has a width, thus only a new page is sure to be right.
        assert save(check, hot, "main.qml", 'title: "Late"', 'title: "Late"; width: 50') == "hot update"
        assert check.evaluate("late.item.width") == 90
        assert save(check, hot, "main.qml", "width: 50", "width: 60") == "opened again: what is around it can set its width"
        assert check.evaluate("late.item.width") == 90


HOT = "hot update"
LIBRARY = """.pragma library
var calls = 0;
function count() { return ++calls }
function label() { return "old" }
"""


def write_app(app, body, files):
    app.configure(keeper=None)
    app.write("app/main.qml", f"import QtQuick 2.15\n{body}\n")
    for name, text in files.items():
        app.write(f"app/{name}", text)


# What the edits did, or how the reason for the last new start begins, and the value of the words after them. A new start must give that value too.
@pytest.mark.parametrize(("body", "edits", "words", "value", "done", "files"), [
    # Handlers and functions with an arrow, with `arguments`, and with `this`.
    ("Item { property int b; signal hit(int n); onHit: n => b = n * 2 }", [("* 2", "* 3")], "(hit(4), b)", 12, HOT, {}),
    ("Item { property int b; signal hit(int n); onHit: (n) => { b = n * 2 } }", [("* 2", "* 3")], "(hit(4), b)", 12, HOT, {}),
    ("Item { property int b; signal hit(int n); onHit: function(n) { b = arguments[0] * 2 } }", [("* 2", "* 3")], "(hit(4), b)", 12, "onHit at main.qml:2 has a syntax", {}),
    ("Item { property int b; Component.onCompleted: () => b = 1 }", [("b = 1", "b = 2")], "b", 2, "Component.onCompleted at main.qml:2 runs", {}),
    # Bindings that are more than an expression.
    ("Item { width: 30; readonly property int b: this.width * 2 }", [("* 2", "* 3")], "b", 90, "b at main.qml:2 has a syntax", {}),
    ("Item { property int a: 3; Text { text: { a * 2 } } }", [("* 2", "* 3")], "children[0].text", "9", HOT, {}),
    ("Item { property int a: 1; Text { text: if (a) 'first'; else 'last' } }", [("first", "new")], "children[0].text", "new", HOT, {}),
    ("Item { property int a: 1; Text { text: 'old' } onAChanged: if (a) a = 2; Component.onCompleted: a = 3; z: 1 }", [("old", "new")],
     "children[0].text + a", "new2", HOT, {}),
    ("Item { property int a: 1; Text { text: 'old' } Component.onCompleted: if (a) a = 3; z: 1 }", [("old", "new")], "children[0].text + a", "new3", HOT, {}),
    # Code that ran at the start, also through a handler and a function, and a value that it set.
    ("Item { property int a; property int b; onAChanged: b = a * 2; Component.onCompleted: a = 4 }", [("* 2", "* 3")], "b", 12, "onAChanged ran already", {}),
    ("Item { property int b; function add() { b++ } signal hit(); onHit: add(); Component.onCompleted: { hit() } }", [("b++", "b += 5")],
     "b", 5, "add ran already", {}),
    ("Item { width: 20; Component.onCompleted: { width += 5 } }", [("width: 20", "width: 30")], "width", 35, "code that ran set width", {}),
    # Ids of new and replaced objects.
    ("Item { Item { id: one; width: 100 } Text { text: 'hello' } }", [("one; width", "one; property int q: 3; width"), ("'hello'", "String(one.width)")],
     "children[1].text", "100", HOT, {}),
    ("Item { Text { text: 'hello' } }", [("Text {", "Item { id: one; width: 100 } Text {"), ("'hello'", "String(one.width)")], "children[1].text", "100",
     "main.qml:2 uses one, which is new", {}),
    ("Item { Text { text: 'A'; Item { id: color; width: 40 } } }", [("'A'", "`${color.width}`")], "children[0].text", "40", "color is an id and a property", {}),
    # Aliases, and a `Binding`.
    ("Item { Card { size: 100 } }", [("width: 10", "width: 20")], "children[0].size", 100, "size at Card.qml:2 can have another value",
     {"Card.qml": "import QtQuick 2.15\nItem { property alias size: rect . width; Item { id: rect; width: 10 } }"}),
    ("Item { Card { extent: 100 } }", [("width: 10", "width: 20")], "children[0].extent", 100, "extent at Card.qml:2 can have another value",
     {"Card.qml": "import QtQuick 2.15\nItem { id: base; property alias extent: base.size; property alias size: rect.width; Item { id: rect; width: 10 } }"}),
    ("Item { id: page; width: 20; Binding { target: page; property: 'width'; value: 50 } }", [("width: 20", "width: 30")], "width", 50,
     "width at main.qml:2 also changes", {}),
    pytest.param("Item { id: page; width: 20; Binding { page.width: 50 } }", [("width: 20", "width: 30")], "width", 50, "width at main.qml:2 also changes", {},
                 marks=pytest.mark.skipif("not config.getoption('--qt') == 6", reason="Qt 6 brought this `Binding`")),
    ("Item { id: page; width: 20; state: 'big'; states: State { name: 'big'; PropertyChanges { target: page; width: 50 } } }", [("width: 20", "width: 30")],
     "width", 50, "width at main.qml:2 also changes", {}),
    # A binding that loses its value because of another one.
    ("Item { id: page; property var all: ({ a: 'Arial' }); property string key: 'a'; Text { font.family: page.all[page.key]; text: 'x' } }", [("key: 'a'", "key: 'b'")],
     "key", "b", "a value cannot change", {}),
    # A property with the name of a function.
    ("Item { function size() { width += 5 } Text { property var area: Qt.size(width, 1); text: 'old' } }", [("old", "new")], "children[0].text", "new", HOT, {}),
    # A picture that a `Canvas` paints again.
    ("Item { Canvas { width: 9; height: 9; onPaint: { var c = getContext('2d'); c.reset(); c.fillRect(0, 0, 4, 4) } } }", [("'2d'", "'2dx'")],
     "String(children[0].context)", "undefined", "onPaint at main.qml:2 does more than to draw", {}),
    # New objects in their order. Only a file can put a `Timer` in `resources`.
    ("Item { Repeater { model: 2; Text { text: index } } Repeater { model: 2; Text { text: 'r' + index } } }",
     [("Repeater { model: 2; Text { text: 'r'", "Text { text: 'new' } Repeater { model: 2; Text { text: 'r'")], "[].slice.call(children, 0, 7).map(item => item.text || '-').join()",
     "0,1,-,new,r0,r1,-", HOT, {}),
    ("Item { Box { Text { text: 'user' } } }", [("Text { text: 'own' }", "Text { text: 'own' } Text { text: 'new' }")],
     "[].map.call(children[0].children, item => item.text).join()", "own,new,user", HOT, {"Box.qml": "import QtQuick 2.15\nItem { Text { text: 'own' } }"}),
    ("Item { Box { Text { text: 'user' } } }", [("Item { }", "Item { Text { text: 'new' } }")],
     "[].map.call(children[0].children, item => item.text).join()", "new,user", "its place between other items is not known", {"Box.qml": "import QtQuick 2.15\nItem { }"}),
    ("Item { Item {} }", [("Item {}", "Item {} Timer {}")], "resources.length", 1, "only an item can come", {}),
    ("Item { Row { Item { width: 5; height: 5 } Item { width: 9; height: 9 } Item { width: 7; height: 7 } } }", [("width: 9", "width: 0")],
     "children[0].children[1].x", 0, "a row left out an item", {}),
    # An id of the entry, which `evaluate` sees, for an object that must be made again.
    ("Item { property int a: 1; Text { id: label; text: if (a) 'old'; else 'last' } }", [("old", "new")], "label.text", "new",
     "main.qml has a new object for the id label", {}),
    # On Qt 5.15, the imports of a script do not work in an inline component.
    ("Item { component Mark: Text { text: 'one' } Mark {} Mark { Text { text: 'in' } } }", [("'one'", "'two'")], "[children[0].text, children[1].text].join()", "two,two", HOT, {}),
    # A type with the name of its base, two times.
    ("import 'one'\nItem { Mark { text: 'a' } }", [("'a'", "'b'")], "children[0].text", "b", HOT,
     {"one/Mark.qml": "import QtQuick 2.15\nimport '../two' as Two\nTwo.Mark {}", "two/Mark.qml": "import QtQuick 2.15\nText {}"}),
    # What else sets a value: a state of the type, an alias that code sets, here and in another file, and code that has the name as a text.
    ("Item { Card { width: 10 } }", [("width: 10", "width: 20")], "children[0].width", 45, "width at main.qml:2 also changes",
     {"Card.qml": "import QtQuick 2.15\nItem { id: card; state: 'big'; states: State { name: 'big'; PropertyChanges { target: card; width: 45 } } }"}),
    ("Item { property alias size: box.width; Item { id: box; width: 10 } Component.onCompleted: size = 99 }", [("width: 10", "width: 20")], "size", 99,
     "code can set width at main.qml:2 through size", {}),
    ("Item { property alias size: card.size; Card { id: card } Component.onCompleted: size = 99 }", [("size: 10", "size: 20")], "size", 99,
     "code can set size at Card.qml:2 through size", {"Card.qml": "import QtQuick 2.15\nItem { property int size: 10 }"}),
    ("Item { Item { id: box; width: 10 } Component.onCompleted: Object.assign(box, { width: 70 }) }", [("width: 10", "width: 20")], "children[0].width", 70,
     "code that ran set width", {}),
    ("Item { property string key: 'width'; Item { id: box; width: 10 } Component.onCompleted: box[key] = 70 }", [("width: 10", "width: 20")], "children[0].width", 70,
     "code that ran set width", {}),
    # An alias of the object itself.
    ("Item { Item { id: box; property alias self: box; width: 10 } }", [("width: 10", "width: 20")], "children[0].width", 20, HOT, {}),
    # A binding that fails because of another value.
    ("Item { property bool ready: true; property var all: ({ name: 'yes' }); Text { text: (ready ? all : null).name } }", [("ready: true", "ready: false")],
     "children[0].text", "", "a value cannot change", {}),
    # A component finds the ids of the file that uses it.
    ("Item { Caption {} }", [("Item { Caption", "Item { Item { id: banner } Caption")], "children[1].text", "there", "Caption.qml uses the id banner of main.qml",
     {"Caption.qml": "import QtQuick 2.15\nText { text: typeof banner === 'undefined' ? 'missing' : 'there' }"}),
    # Another function of the same script counts how often it runs.
    ("import 'lib.js' as Lib\nItem { Text { text: Lib.count() } Text { text: Lib.label() } }", [("old", "new")], "[children[0].text, children[1].text].join()",
     "1,new", HOT, {"lib.js": LIBRARY}),
])
def test_a_hot_result_is_the_one_of_a_new_start(app, body, edits, words, value, done, files):
    write_app(app, body, files)
    with open_hidden(app.folder) as check:
        for old, new in edits:
            last = save(check, app, next((name for name in reversed(files) if old in files[name]), "main.qml"), old, new)
        assert last == HOT if done == HOT else last.startswith(f"opened again: {done}"), last
        # Qt removes an old item a moment later.
        check.wait_until(lambda: check.evaluate(words) == value, f"Not {value!r}", 5)
    with open_hidden(app.folder) as check:
        assert check.evaluate(words) == value


# What startup code made from an old value is state, as if a person had made it. The hints tell about it, and the value of `words` shows it.
@pytest.mark.parametrize(("body", "edit", "words", "value", "hints"), [
    ("Item { property int a: 1; property int b; Component.onCompleted: { b = a } }", ("a: 1", "a: 2"), "[a, b].join()", "2,1",
     ["Component.onCompleted of main.qml:2 used the old a"]),
    ("Item { id: page; property int a: 1; property int b; function copy() { b = page.a } Component.onCompleted: copy() }", ("a: 1", "a: 2"),
     "[a, b].join()", "2,1", ["copy of main.qml:2 used the old a"]),
    ("Item { Loader { sourceComponent: Component { Item { property int a: 1; property int b; Component.onCompleted: b = a } } } }", ("a: 1", "a: 2"),
     "[children[0].item.a, children[0].item.b].join()", "2,1", ["Component.onCompleted of main.qml:2 used the old a"]),
    ("Item { id: page; property int a: 1; property string key: 'a'; property int b; Component.onCompleted: b = page[key] }", ("a: 1", "a: 3"), "b", 1,
     ["Component.onCompleted of main.qml:2 used the old a"]),
    ("Item { property int b; Row { Item { width: 5; height: 5 } Item { id: last; width: 5; height: 5 } } Component.onCompleted: b = last.x }",
     ("Item { width: 5", "Item { width: 9"), "b", 5, ["Component.onCompleted of main.qml:2 used the old x"]),
    # A value that the edit does not change, and code that runs again with the new one.
    ("Item { property int a: 1; property int b; z: 1; Component.onCompleted: b = a }", ("z: 1", "z: 2"), "[z, b].join()", "2,1", []),
    ("Item { property int a: 1; property int b; onAChanged: b = a; Component.onCompleted: a = 4; Item { id: inner; width: 10; onWidthChanged: b = width } }",
     ("width: 10", "width: 20"), "b", 20, ["onWidthChanged of main.qml:2 ran because of the update"]),
    # Code that runs only because of the edit, in a handler and in a binding.
    ("Item { property int a: 1; property string b: 'first'; onAChanged: b = 'changed' }", ("a: 1", "a: 2"), "b", "changed",
     ["onAChanged of main.qml:2 ran because of the update"]),
    ("Item { property int a: 1; property int runs: 0; function count() { runs++; return '' } Text { text: count() + a } }", ("a: 1", "a: 2"), "children[0].text", "2",
     ["text of main.qml:2 ran because of the update"]),
    ("Item { property int peak; onChildrenChanged: peak = Math.max(peak, children.length); Text { text: 'one' } Text { text: 'two' } }",
     ("Text { text: 'two'", "Text { text: 'new' } Text { text: 'two'"), "children[1].text", "new", ["onChildrenChanged of main.qml:2 ran because of the update"]),
    # The preview stops a `Behavior` while an update runs.
    ("Item { id: page; property real shade: 1; property bool b; z: 1; opacity: shade; Component.onCompleted: shade = 0.5; "
     "Behavior on opacity { onTargetValueChanged: page.b = enabled; NumberAnimation { duration: 1 } } }", ("z: 1", "z: 2"), "[z, b].join()", "2,true", []),
])
def test_a_value_that_startup_code_read_changes_hot_with_a_hint(app, body, edit, words, value, hints):
    write_app(app, body, {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", *edit) == HOT
        assert check.evaluate(words) == value
        assert check.preview.hints == hints


def test_a_script_that_reads_a_value_of_its_file_gives_a_hint(app):
    write_app(app, "import 'lib.js' as Lib\nItem { property int a: 1; property int b; Component.onCompleted: b = Lib.read() }",
              {"lib.js": "function read() { return a }"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "a: 1", "a: 2") == HOT
        assert check.preview.hints == ["read of lib.js used the old a"]


@pytest.mark.skipif("config.getoption('--qt') == 5", reason="Qt 5.15 does not know `?.`")
def test_our_additions_keep_the_end_of_an_optional_path(app):
    write_app(app, "Item { property var user: null; property Item some: Item { property Item box: Item { property int deep: 5 } } property string name: 'none'; property int size\n"
                   "Component.onCompleted: { name = user?.profile.name || 'guest'; size = some?.box.deep } }", {})
    with open_hidden(app.folder) as check:
        assert check.evaluate("name + size") == "guest5"
        assert save(check, app, "main.qml", "deep: 5", "deep: 6") == HOT
        assert check.preview.hints == ["Component.onCompleted of main.qml:2 used the old deep"]


def test_a_picture_that_changes_keeps_the_bindings_of_its_image(app):
    write_app(app, "Item { property bool use: false; Image { source: 'icon.png'; cache: use; asynchronous: use } }", {})
    with open_hidden(app.folder) as check:
        picture = (app.folder / "app/icon.png").read_bytes()
        (app.folder / "app/icon.png").write_bytes(picture + b"\0")
        check.wait_until(lambda: len(check.updates) > 1, "No update", 5)
        assert check.updates[-1] == HOT
        assert check.evaluate("(use = true, [children[0].cache, children[0].asynchronous].join())") == "true,true"


def test_a_required_property_of_the_entry_keeps_the_last_good_version(app):
    write_app(app, "Item { property int extra: 1; Text { text: 'good' } }", {})
    with open_hidden(app.folder) as check:
        save(check, app, "main.qml", "property int extra: 1", "required property int extra")
        assert check.problem["message"] == "Nothing gives a value to the required property extra."
        assert check.sees("good")


def test_files_of_a_test_are_not_a_part_of_the_app(app):
    write_app(app, "Item {}", {"broken.test.qml": "Item {"})
    with open_hidden(app.folder) as check:
        assert not check.problem


def test_a_page_that_opens_after_an_update_never_starts_with_an_old_value(app):
    write_app(app, "Item { Loader { id: late; active: false; sourceComponent: Component { Item { property int a: 1; property int b; "
                   "Item { Component.onCompleted: parent.b = parent.a } } } } }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "a: 1", "a: 2") == HOT
        check.evaluate("late.active = true")
        check.wait_until(lambda: check.evaluate("!late.item || late.item.a === late.item.b"), "The page keeps the old value")


def test_a_function_that_only_now_runs_on_its_own(app):
    """The open file does not tell when it runs, thus a change of it opens the app again."""
    write_app(app, "Item { property int b; signal hit(); function add() { b += 1 } onHit: { b = 7 } }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "{ b = 7 }", "{ add() }") == HOT
        check.evaluate("hit()")
        assert save(check, app, "main.qml", "b += 1", "b += 2") == "opened again: add() can have run already"


@pytest.mark.parametrize(("body", "old", "new", "before", "words", "value", "done"), [
    ("Item { TextInput { width: 10 } TextInput { width: 10 } TextInput { width: 10 } }", "Item { TextInput { width: 10", "Item { TextInput { width: 20",
     "(children[0].text = 'a', children[1].text = 'b', children[2].text = 'c')", "[0, 1, 2].map(at => children[at].text).join()", "a,b,c", HOT),
    ("Item { TextInput { width: 10 } TextInput { width: 20 } }", "width: 10 } TextInput { width: 20", "width: 20 } TextInput { width: 10",
     "(children[0].text = 'a', children[1].text = 'b')", "children[0].text + children[1].text", "", "opened again: objects of main.qml:2 changed their order"),
    ("Item { Text {} Item { TextInput { id: edit; focus: true } } }", "Item { TextInput", "Item { property int extra: 1; TextInput",
     "edit.text = 'draft'", "children[1].children[0].activeFocus", True, "opened again: main.qml:2 declares other properties"),
    # What is not in the changed part keeps its state.
    ("Item { TextInput { focus: true } Item { Text { text: 'old' } } }", "Item { Text {", "Item { property int extra: 1; Text {",
     "children[0].text = 'draft'", "children[0].text + children[0].activeFocus", "drafttrue", HOT),
])
def test_state_never_goes_to_another_object(app, body, old, new, before, words, value, done):
    write_app(app, body, {})
    with open_hidden(app.folder) as check:
        check.evaluate(before)
        assert save(check, app, "main.qml", old, new).startswith(done)
        assert check.evaluate(words) == value


def test_a_save_that_is_half_wrong_changes_nothing_hot(app):
    write_app(app, "Item { property int n: 10; Text { text: String(n) } }", {})
    with open_hidden(app.folder) as check:
        page = check.page
        assert save(check, app, "main.qml", "n: 10; Text { text: String(n)", "n: 20; Text { text: missingName") == "opened again: missingName is not defined"
        assert check.page is not page
        assert check.evaluate("[n, children[0].text].join()") == "20,"


def test_thousands_of_equal_items_are_compared_fast():
    def read(text):
        doc = read_first("a.qml", "import QtQuick 2.15\nItem {\n" + "Text { text: 'a' }\n" * 3000 + text + "}\n")
        return Version({"a.qml": doc}, lambda _: {"a"})

    old, new = read("Text { text: 'b' }\n"), read("Text { text: 'c' }\n")
    start = perf_counter()
    change = Comparison("a.qml", old, new, 10_000)
    change.compare()
    # The first way to do it needed 600 to 800 ms.
    assert perf_counter() - start < 0.3
    assert [job["path"] for job in change.jobs] == ["text"]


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


def mark(name, doc):
    version = Version({name: doc}, lambda _: {"a"})
    return add_marks(doc, name, 0, version.traces) if doc.root else add_script_marks(doc, name, 0, version.traces)


@pytest.mark.parametrize("text", [
    'import QtQuick 2.15\nItem { function price(a) { return /[/"]/.test(a) ? `${a + `}`}` : a } }\n',
    "import QtQuick 2.15\nItem {\n\tproperty var all: ({ a: 1, b: [2] })\n\tproperty list<Item> parts: [Item {}, Item {}]\n\ton_Hit: if (a) b(); else c()\n\tBehavior on x { NumberAnimation {} }\n}\n",
    MAIN, CARD,
])
def test_our_additions_do_not_move_a_line(text):
    marked = mark("a.qml", read_first("a.qml", text))
    assert marked.count("\n") == text.count("\n")
    assert "QmlPreviewRuntime" in marked


def test_a_file_that_ends_anywhere_is_refused_or_read():
    for read, text in ((read_qml, MAIN), (read_script, LIB)):
        for at in range(len(text)):
            for cut in (text[:at], text[at:]):
                try:
                    doc = read(cut)
                except Unreadable:
                    continue
                mark("a.qml", read_first("a.qml", cut)) if doc.root else mark("a.js", doc)
