"""Hot updates: which changes keep the app that runs, and which open it again."""
import os
import sys
from itertools import pairwise
from shutil import copyfile
from time import perf_counter

import pytest

from vif import qt
from vif.check import open_hidden
from vif.hot import PARTS, Comparison, Version, add_marks, add_script_marks, read_first
from vif.qt import QtCore, QtQml, QtTest
from vif.syntax import Unreadable, read_qml, read_script
from vif.trace import read_escapes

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
        check.wait_until(lambda: check.evaluate("ticks > 0"), "The timer stands still")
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
KEEPER = """import QtQuick 2.15
Item {
	property var app
	signal restored()
	function read() { return app.text }
	function restore(text) { app.text = text; restored() }
}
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
    # An id of the entry, which `evaluate` sees, for an object that must be made again.
    ("Item { property int a: 1; Text { id: label; text: if (a) 'old'; else 'last' } }", [("old", "new")], "label.text", "new",
     "main.qml has a new object for the id label", {}),
    # On Qt 5.15, the imports of a script do not work in an inline component.
    ("Item { component Mark: Text { text: 'one' } Mark {} Mark { Text { text: 'in' } } }", [("'one'", "'two'")], "[children[0].text, children[1].text].join()", "two,two", HOT, {}),
    # A type with the name of its base, two times.
    ("import 'one'\nItem { Mark { text: 'a' } }", [("'a'", "'b'")], "children[0].text", "b", HOT,
     {"one/Mark.qml": "import QtQuick 2.15\nimport '../two' as Two\nTwo.Mark {}", "two/Mark.qml": "import QtQuick 2.15\nText {}"}),
    # A state of the type sets the value too.
    ("Item { Card { width: 10 } }", [("width: 10", "width: 20")], "children[0].width", 45, "width at main.qml:2 also changes",
     {"Card.qml": "import QtQuick 2.15\nItem { id: card; state: 'big'; states: State { name: 'big'; PropertyChanges { target: card; width: 45 } } }"}),
    # An alias of the object itself.
    ("Item { Item { id: box; property alias self: box; width: 10 } }", [("width: 10", "width: 20")], "children[0].width", 20, HOT, {}),
    # A binding that fails because of another value.
    ("Item { property bool ready: true; property var all: ({ name: 'yes' }); Text { text: (ready ? all : null).name } }", [("ready: true", "ready: false")],
     "children[0].text", "", "a value cannot change", {}),
    ("Item { property bool flag: true; Item { property int size: flag ? 20 : 'bad' } }", [("flag: true", "flag: false")], "children[0].size", 0, "a value cannot change", {}),
    # A function of the app with the name of one of Qt.
    ("Item { property int calls: 0; function forceLayout() { calls++ } Text { text: 'a' + calls } }", [("'a'", "'b'")], "children[0].text", "b0", HOT, {}),
    # Functions of a script with the names of ours, and with one of each object.
    ("import 'lib.js' as Lib\nItem { Text { text: [Lib.file(), Lib.made(), Lib.toString()].join() } Text { text: Lib.run() } }", [("'old'", "'new'")],
     "[children[0].text, children[1].text].join()", "1,new,4,2", HOT,
     {"lib.js": ".pragma library\nvar runs = 1;\nfunction file() { return 1 }\nfunction run() { return ++runs }\nfunction made() { return 'old' }\nfunction toString() { return 4 }\n"}),
    # The `enabled` of an animation has a handler.
    ("Item { id: page; property int n; Behavior on width { enabled: true; onEnabledChanged: page.n++; NumberAnimation {} } Text { text: 'old' + n } }",
     [("'old'", "'new'")], "children[0].text", "new0", HOT, {}),
    # Code of a value that counts how often it runs, also in an object that could be a color.
    ("Item { property int n; property var user: ({ get field() { return ++n } }); Text { text: 'old' } }", [("'old'", "String(user.field)")],
     "[children[0].text, n].join()", "1,1", HOT, {}),
    ("Item { property int n; property var user: ({}); Component.onCompleted: user = { get r() { return ++n } } }", [("user: ({})", "user: ({ a: 2 })")], "n", 0, HOT, {}),
    ("Item { property var user: ({ r: 1, a: 1 }) }", [("r: 1", "r: 2")], "user.r", 2, HOT, {}),
    # A value of a wrong type.
    ("Item { Rectangle { color: 'red' } }", [("'red'", "1 > 0 ? 'nothing' : 'red'")], "String(children[0].color)", "#000000", "", {}),
    ("Item { Item { width: 10 } }", [("width: 10", "width: 1 > 0 ? 'wide' : 10")], "children[0].width", 0, "", {}),
    # Each copy of the function would count.
    ("Item { property int n; function label(x = ++n) { return 'old' + x } }", [("'old'", "'new'")], "label() + n", "new11", "label() of main.qml has a syntax", {}),
    # A component finds the ids of the file that uses it.
    ("Item { Caption {} }", [("Item { Caption", "Item { Item { id: banner } Caption")], "children[1].text", "there", "Caption.qml uses the id banner of main.qml",
     {"Caption.qml": "import QtQuick 2.15\nText { text: typeof banner === 'undefined' ? 'missing' : 'there' }"}),
    # Another function of the same script counts how often it runs.
    ("import 'lib.js' as Lib\nItem { Text { text: Lib.count() } Text { text: Lib.label() } }", [("old", "new")], "[children[0].text, children[1].text].join()",
     "1,new", HOT, {"lib.js": LIBRARY}),
    # Something else calls the function.
    ("Item { function label(name) { return name.replace('a', 'b') } Text { text: ['ana', 'ada'].map(label).join() } }", [("'b'", "'z'")],
     "children[0].text", "zna,zda", HOT, {}),
    ("Item { property int n; function label(name) { return name + 'b' + (++n) } property var make: label; Text { text: make('a') } }", [("'b'", "'z'")],
     "children[0].text", "az1", "label ran already", {}),
    # Functions that the app finds by a name that it computes.
    ("Item { id: root; property int n; function money(x) { n++; return x + 'old' } property string key: 'money'; Text { text: root[key](10) } }",
     [("'old'", "'new'")], "[children[0].text, n].join()", "10new,1", "a value cannot change: Error: a binding ran money() already", {}),
    ("Item { id: root; property int n; function money(x) { n++; return x + 'old' } property string key: 'money'; Text { text: [1].map(root[key]).join() } }",
     [("'old'", "'new'")], "[children[0].text, n].join()", "1new,1", "a value cannot change: Error: a binding ran money() already", {}),
    ("import 'lib.js' as Lib\nItem { property string key: 'money'; Text { text: Lib[key](1) } }", [("'old'", "'new'")], "children[0].text", "1new1",
     "a value cannot change: Error: a binding ran money() already", {"lib.js": "var n = 0;\nfunction money(x) { return x + 'old' + (++n) }\n"}),
    ("Item { id: root; property int n; function money(x) { n++; return x + 'old' } property string key: 'money'; property string got; Component.onCompleted: got = root[key](1); z: 1 }",
     [("'old'", "'new'")], "[got, n].join()", "1new,1", "money ran already", {}),
    ("Item { id: root; function money(x) { return x + 'old' } property string key: 'money'; Text { text: root[key](10) } }",
     [("'old'", "'new'")], "children[0].text", "10new", HOT, {}),
    # The parent hides it, thus it reads as false.
    ("Item { Item { visible: false; Text { visible: false; text: 'A' } } }", [("false; text", "true; text")],
     "(children[0].visible = true, children[0].children[0].visible)", True, HOT, {}),
    ("Item { Item { enabled: false; Text { enabled: false; text: 'A' } } }", [("false; text", "true; text")],
     "(children[0].enabled = true, children[0].children[0].enabled)", True, HOT, {}),
    ("Item { property var amount: 'some' }", [("'some'", "23")], "amount", 23, HOT, {}),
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


# The line that changes wins, and all the rest is state: code that ran before does not run again.
@pytest.mark.parametrize(("body", "edit", "words", "value", "fresh"), [
    # Code that read the old value.
    ("Item { property int a: 1; property int b; Component.onCompleted: b = a }", ("a: 1", "a: 2"), "[a, b].join()", "2,1", "2,2"),
    # Code that set the value, also through an alias.
    ("Item { Item { width: 20; Component.onCompleted: { width += 5 } } }", ("width: 20", "width: 30"), "children[0].width", 30, 35),
    ("Item { property alias size: box.width; Item { id: box; width: 10 } Component.onCompleted: this['size'] = 99 }", ("width: 10", "width: 20"), "size", 20, 99),
    # Code that waits for a new value.
    ("Item { property int a: 1; property string b: 'first'; onAChanged: b = 'changed' }", ("a: 1", "a: 2"), "b", "changed", "first"),
    ("Item { property int a: 1; property int b; function handle() { b += 1 } Component.onCompleted: aChanged.connect(handle) }", ("a: 1", "a: 2"), "b", 1, 0),
    # The preview stops a `Behavior` while an update runs.
    ("Item { id: page; property real shade: 1; property bool b; z: 1; opacity: shade; Component.onCompleted: shade = 0.5; "
     "Behavior on opacity { onTargetValueChanged: page.b = enabled; NumberAnimation { duration: 1 } } }", ("z: 1", "z: 2"), "[z, b].join()", "2,true", "2,true"),
])
def test_the_line_that_changes_wins_and_the_rest_is_state(app, body, edit, words, value, fresh):
    write_app(app, body, {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", *edit) == HOT
        assert check.evaluate(words) == value
        check.press(Qt.Key_F5)
        check.wait_until(lambda: check.updates[-1] == "opened again: F5", "Still the same app")
        assert check.evaluate(words) == fresh


@pytest.mark.parametrize(("code", "value"), [
    ("const user = { get name() { return ++runs } }; seen = user.name", 1),
    ("const user = { get objectName() { return ++runs }, name: 42 }; seen = user.name + runs", 42),
    ("[].push({ get name() { return ++runs } }, { get length() { return ++runs } }); seen = runs", 0),
    ("seen = [].push({ constructor: 1, toString: 2 }, { toString() {} }, Object.create({ hasOwnProperty: 3 }))", 3),
    ("seen = [].push({ get name() { throw Error('no name') } })", 1),
    pytest.param("const user = { get profile() { return { name: ++runs } } }; seen = user?.profile.name", 1,
                 marks=pytest.mark.skipif("config.getoption('--qt') == 5", reason="Qt 5.15 does not know `?.`")),
])
def test_our_additions_run_no_code_of_the_app_a_second_time(app, code, value):
    write_app(app, f"Item {{ property int runs; property int seen; function read() {{ {code} }} Component.onCompleted: read() }}", {})
    with open_hidden(app.folder) as check:
        assert check.evaluate("seen") == value


@pytest.mark.parametrize("words", ['"use strict";', "'use strict'\n", '"other"; "use strict";'])
@pytest.mark.parametrize("code", ["return String((function() { return this })() === undefined)", "try { nowhere = 1; return 'made' } catch (error) { return 'true' }"])
def test_a_strict_function_stays_strict(app, words, code):
    strict = f"function check() {{ {words} {code} }}"
    write_app(app, f"import 'lib.js' as Lib\nItem {{ {strict}\nproperty string seen: [check(), Lib.check()].join() }}", {"lib.js": f".pragma library\n{strict}\n"})
    with open_hidden(app.folder) as check:
        assert check.evaluate("seen") == "true,true"


def test_a_picture_that_changes_keeps_the_bindings_of_its_image(app):
    write_app(app, "Item { property bool use: false; Image { source: 'icon.png'; cache: use; asynchronous: use } }", {})
    with open_hidden(app.folder) as check:
        picture = (app.folder / "app/icon.png").read_bytes()
        (app.folder / "app/icon.png").write_bytes(picture + b"\0")
        check.wait_until(lambda: len(check.updates) > 1, "No update", 5)
        assert check.updates[-1] == HOT
        assert check.evaluate("(use = true, [children[0].cache, children[0].asynchronous].join())") == "true,true"


@pytest.mark.parametrize("new", ["required property int extra", "property int extra; required extra"])
def test_a_required_property_of_the_entry_keeps_the_last_good_version(app, new):
    write_app(app, "Item { property int extra: 1; Text { text: 'good' } }", {})
    with open_hidden(app.folder) as check:
        save(check, app, "main.qml", "property int extra: 1", new)
        assert check.problem["message"] == "Required property extra was not initialized"
        # No column, because that line has our additions.
        assert check.problem["place"] == f"{(app.folder / 'app/main.qml').as_posix()}:2"
        assert check.sees("good")


@pytest.mark.parametrize(("body", "files"), [
    ("Card { label: 'ok' }", {"Card.qml": "Text { id: top; required property string title; property alias label: top.title; text: title }"}),
    ("Text { id: top; property string title; required title; property alias label: top.title; label: 'ok'; text: title }", {}),
    ("Card { Text { text: 'ok' } }", {"Card.qml": "Item { default property list<Item> things; required things; children: things }"}),
    ("import 'a' as A\nA.Card { Text { text: 'ok' } }", {"a/Card.qml": "Item {}", "b/Card.qml": "Item { required property string name }"}),
    ("FocusScope { Text { text: 'ok' } }", {"b/FocusScope.qml": "Item { required property string name }"}),
])
def test_a_required_property_that_has_its_value_in_another_way(app, body, files):
    write_app(app, body, {name: f"import QtQuick 2.15\n{text}" for name, text in files.items()})
    with open_hidden(app.folder) as check:
        assert check.sees("ok")
        assert not check.problem


@pytest.mark.parametrize("new", ["required property string name", "Text { required property string name }"])
def test_an_error_while_qt_makes_the_objects_keeps_what_a_person_typed(app, new):
    write_app(app, "import 'a' as A\nA.Card { TextInput { id: draft; text: 'first' } Text { text: 'old' } }",
              {"a/Card.qml": "import QtQuick 2.15\nItem { property string name }", "b/Card.qml": "import QtQuick 2.15\nItem {}"})
    with open_hidden(app.folder) as check:
        page = check.page
        check.evaluate("draft.text = 'Ana'")
        save(check, app, "a/Card.qml", "property string name", new)
        assert check.problem["message"] == "Required property name was not initialized"
        app.change("app/a/Card.qml", new, "property string name")
        check.wait_until(lambda: not check.problem, "The card stays")
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT
        assert check.read_texts() == ["Ana", "new"]
        assert check.page is page


@pytest.mark.parametrize(("old", "new", "stays"), [
    ("", "Text { required property string name }", True),
    ("Text {}", "Text { required property string name }", True),
    ("", "Card {}", True),
    ("", "Box {}", True),
    ("", "Late {}", True),
    # Qt finds this error after the update started, thus the app opens again with the last good version.
    ("", "Kit.Badge {}", False),
])
def test_a_failed_save_leaves_nothing_in_the_open_app(app, old, new, stays):
    write_app(app, f"import Kit 1.0 as Kit\nItem {{ property string title: 'old'; Text {{ text: title }} TextInput {{ id: draft }} Item {{ {old} }} }}",
              {"Card.qml": "import QtQuick 2.15\nText { required property string name }", "Box.qml": "import QtQuick 2.15\nItem { Card {} }",
               "Late.qml": "import QtQuick 2.15\nText { property string name; required name }"})
    app.write("modules/Kit/qmldir", "module Kit\nBadge 1.0 Badge.qml\n")
    app.write("modules/Kit/Badge.qml", "import QtQuick 2.15\nText { required property string name }")
    app.configure(imports=["modules"])
    with open_hidden(app.folder) as check:
        words = "[title, children[0].text, children[2].children.length].join()"
        page, before = check.page, check.evaluate(words)
        check.evaluate("draft.text = 'Ana'")
        text = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", text.replace("'old'", "'new'").replace(f"Item {{ {old} }} }}", f"Item {{ {new} }} }}"))
        check.wait_until(lambda: check.problem, "No card")
        assert check.problem["message"] == "Required property name was not initialized"
        assert check.evaluate(words) == before
        app.write("app/main.qml", text)
        check.wait_until(lambda: not check.problem, "The card stays")
        assert check.evaluate(words) == before
        assert (check.page is page) == stays
        assert check.evaluate("draft.text") == ("Ana" if stays else "")


@pytest.mark.parametrize("new", ["Kit.Badge {}", "Badge {}", "Box {}", "Late {}"])
def test_a_failed_save_does_not_reach_the_saved_values(app, tmp_path, new):
    """The title sets the draft, thus it must not change before the whole save is good."""
    write_app(app, "import Kit 1.0 as Kit\nimport fbx.application 1.0\nItem { property string title: 'old'; "
              "Settings { id: kept; property string draft } onTitleChanged: kept.draft = title; Text { text: kept.draft } Item {} }",
              {"Badge.qml": "import QtQuick 2.15\nText { required property string name }", "Box.qml": "import QtQuick 2.15\nItem { Badge {} }",
               "Late.qml": "import QtQuick 2.15\nText { property string name; required name }"})
    app.write("modules/Kit/qmldir", "module Kit\nBadge 1.0 Badge.qml\n")
    app.write("modules/Kit/Badge.qml", "import QtQuick 2.15\nText { required property string name }")
    app.configure(imports=["modules"])
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.evaluate("kept.draft = 'Ana'")
        good = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", good.replace("'old'", "'bad'").replace("Item {} }", f"Item {{ {new} }} }}"))
        check.wait_until(lambda: check.problem, "No card")
        assert check.evaluate("[title, kept.draft].join()") == "old,Ana"
        app.write("app/main.qml", good)
        check.wait_until(lambda: not check.problem, "The card stays")
        assert check.evaluate("[title, kept.draft].join()") == "old,Ana"
    with open_hidden(app.folder, tmp_path / "data") as check:
        assert check.sees("Ana")


@pytest.mark.parametrize("is_first", [True, False])
@pytest.mark.parametrize("bad", ["Late {}", "Box {}", "Column { Late {} }", "Control { background: Late {} }"])
def test_a_failed_new_part_hides_its_neighbors_from_the_app(app, tmp_path, bad, is_first):
    """A handler of the open app saves what comes, thus it must not see a part of a save that fails."""
    watched = "Item { onChildrenChanged: if (children.length) kept.draft = children[0].text }"
    write_app(app, "import QtQuick.Controls 2.15\nimport fbx.application 1.0\nItem { "
              f"Settings {{ id: kept; property string draft }} {' '.join(['Item {}', watched][::1 if is_first else -1])} Text {{ text: kept.draft }} }}",
              {"Late.qml": "import QtQuick 2.15\nText { property string name; required name }", "Box.qml": "import QtQuick 2.15\nItem { Late {} }"})
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.evaluate("kept.draft = 'Ana'")
        good = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", good.replace("Item {}", f"Item {{ {bad} }}").replace("Item { onChildren", "Item { Text { text: 'bad' } onChildren"))
        check.wait_until(lambda: check.problem, "No card")
        assert check.problem["message"] == "Required property name was not initialized"
        assert check.evaluate("kept.draft") == "Ana"
        app.write("app/main.qml", good)
        check.wait_until(lambda: not check.problem, "The card stays")
        assert check.evaluate("kept.draft") == "Ana"
    with open_hidden(app.folder, tmp_path / "data") as check:
        assert check.sees("Ana")


def test_half_an_update_reaches_no_saved_value_and_no_state(app, tmp_path):
    """The title comes first, and a handler saves it. The color then has an error, thus the app opens again."""
    write_app(app, "import fbx.application 1.0\nItem { property string title: 'old'; property string draft; property alias saved: kept.draft; "
              "Settings { id: kept; property string draft } onTitleChanged: draft = kept.draft = title; Rectangle { color: 'red' } }", {})
    app.write("preview/State.qml", KEEPER.replace("app.text", "app.draft"))
    app.configure(keeper="preview/State.qml")
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.evaluate("draft = kept.draft = 'Ana'")
        text = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", text.replace("'old'", "'bad'").replace("'red'", "missing.color"))
        check.wait_until(lambda: len(check.updates) == 2, "No update")
        assert check.updates[-1].startswith("opened again: ") and "missing" in check.updates[-1]
        check.wait_until(lambda: check.evaluate("[title, draft, saved].join()") == "bad,Ana,Ana", "The half update stays")


@pytest.mark.parametrize("other", ["Component { Text { id: label } }", "Loader { active: false; sourceComponent: Text { id: label } }", "Repeater { model: 0; Text { id: label } }"])
@pytest.mark.parametrize("writer", ["Binding { target: label; property: 'text'; value: 'set' }", "states: State { when: true; PropertyChanges { target: label; text: 'set' } }"])
def test_an_id_in_another_component_hides_no_writer(app, writer, other):
    write_app(app, f"Item {{ property alias label: label.text; Text {{ id: label; text: 'old' }} {writer} {other} }}", {})
    with open_hidden(app.folder) as check:
        assert check.evaluate("children[0].text") == "set"
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        assert check.evaluate("children[0].text") == "set"


IT = "var it = Qt.binding(function() { return word }); "


@pytest.mark.parametrize("make", [IT + make for make in [
    """ld.setSource("Card.qml", { "title": it })""", """ld.setSource("Card.qml", { 'title': it })""", """ld.setSource("Card.qml", { title: it })""",
    """ld.setSource("Card.qml", Object.assign({}, { "title": it }))""",
    """var given = {}; given.title = it; ld.setSource("Card.qml", given)""", """var given = {}; given["title"] = it; ld.setSource("Card.qml", given)""",
    """card.createObject(ld, { "title": it })""", """ld.setSource("Card.qml", ({ "title": it }))""",
    """ld.setSource("Card.qml", { ["ti" + "tle"]: it })""", """var title = it; var given = { title }; ld.setSource("Card.qml", given)""",
    """var given = {}; given["ti" + "tle"] = it; ld.setSource("Card.qml", given)""", "card.createObject(ld).title = it",
]] + [
    """card.createObject(ld, { title: Qt.binding(function() { return word }) })""",
    """ld.setSource("Card.qml"); ld.item.title = Qt.binding(function() { return word })""",
    IT + """var same = it; ld.setSource("Card.qml"); ld.item.title = same""",
    """ld.setSource("Card.qml"); var made = ld.item; made.title = Qt.binding(function() { return word })""",
    """ld.setSource("Card.qml"); ld.item["title"] = Qt["binding"](function() { return word })""",
])
def test_the_first_values_of_an_object_keep_their_bindings(app, make):
    write_app(app, "Item { property string word: 'first'; Component { id: card; Card {} } Loader { id: ld } "
              f"Component.onCompleted: {{ {make} }} }}",
              {"Card.qml": "import QtQuick 2.15\nText { property string title: 'old'; text: title }"})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["first"]
        assert save(check, app, "Card.qml", "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.read_texts() == ["next"]


@pytest.mark.parametrize("call", ["push(card, %s)", "pushItem(card, %s)", "pushItems([card, %s])", "replaceCurrentItem(card, %s)"])
def test_a_new_page_keeps_its_first_values(app, call):
    if qt.version == 5 and not call.startswith("push("):
        pytest.skip("Qt 6.7 has the first of these")
    write_app(app, "import QtQuick.Controls 2.15\nItem { Component { id: card; Card {} } StackView { id: pages; "
              f"Component.onCompleted: {call % '{ title: `mine` }'} }} }}".replace("`", "'"),
              {"Card.qml": "import QtQuick 2.15\nText { property string title: 'old'; text: title }"})
    with open_hidden(app.folder) as check:
        assert check.evaluate("pages.currentItem.title") == "mine"
        assert save(check, app, "Card.qml", "'old'", "'new'") == "opened again: code gives title to an object that it makes"
        assert check.evaluate("pages.currentItem.title") == "mine"


@pytest.mark.parametrize("call", ["pushItem", "replaceCurrentItem"])
def test_a_new_page_keeps_the_values_of_a_model_row(app, call):
    if qt.version == 5:
        pytest.skip("Qt 6.7 has the first of these")
    write_app(app, "import QtQuick.Controls 2.15\nItem { Component { id: card; Card {} } ListModel { id: rows; ListElement { title: 'mine' } } "
              f"StackView {{ id: pages; Component.onCompleted: {call}(card, rows.get(0)) }} }}",
              {"Card.qml": "import QtQuick 2.15\nText { property string title: 'old'; text: title }"})
    with open_hidden(app.folder) as check:
        assert check.evaluate("pages.currentItem.title") == "mine"
        save(check, app, "Card.qml", "'old'", "'new'")
        assert check.evaluate("pages.currentItem.title") == "mine"


def test_a_new_name_in_braces_still_gives_values(app):
    write_app(app, "Item { id: root; property var made; Component { id: page; Card {} }\n"
              "Component.onCompleted: { const { createObject: make } = page; made = make.call(page, root, { title: 'set' }) } }",
              {"Card.qml": "import QtQuick 2.15\nText { property string title: 'old'; text: title }"})
    with open_hidden(app.folder) as check:
        assert check.evaluate("made.title") == "set"
        assert save(check, app, "Card.qml", "'old'", "'new'").startswith("opened again: ")
        assert check.evaluate("made.title") == "set"


def test_a_list_of_byte_arrays_costs_no_time(app):
    write_app(app, "Item { property var chunks: []; function add() { const start = Date.now(); "
              "for (let at = 0; at < 20; at++) chunks.push(new Uint8Array(65536)); return Date.now() - start } }", {})
    with open_hidden(app.folder) as check:
        # It took 8 seconds when each index counted as a name.
        assert check.evaluate("add()") < 1000
        assert check.evaluate("chunks.length") == 20


@pytest.mark.parametrize("code", [
    "Component.onCompleted: label.text = Qt.binding(function() { return word })", "onWordChanged: label.text = Qt.binding(function() { return word })",
    "property alias title: label.text; Component.onCompleted: title = Qt.binding(function() { return word })",
    "onWordChanged: label['text'] = Qt.binding(function() { return word })",
    "property var other; onWordChanged: other = label.text = Qt.binding(function() { return word })",
    "onWordChanged: { var q = Qt; label.text = q.binding(function() { return word }) }",
    "function make() { return Qt.binding(function() { return word }) } onWordChanged: label.text = make()",
    "onWordChanged: { var made = {}; made.color = Qt.binding(function() { return word }); label.text = made.color }",
    "property alias title: label.text; title: word", "title: word; property alias title: label.text", "property alias content: label; content.text: word",
    # Another component with the same id.
    "Component { Text { id: label } } Component.onCompleted: label.text = Qt.binding(function() { return word })",
    "Loader { sourceComponent: Text { id: label } } Component.onCompleted: label.text = Qt.binding(function() { return word })",
    "function give(item, name, f) { item[name] = Qt.binding(f) } Component.onCompleted: give(label, 'text', function() { return word })",
    "property var values: ({}); Component.onCompleted: { values.color = Qt.binding(function() { return word }); label.text = values.color }",
    "property alias title: label.text; Component.onCompleted: { var it = Qt.binding(function() { return word }); title = it }",
    "property string title; onWordChanged: label.text = title = Qt.binding(function() { return word })",
    "property string title; onWordChanged: { label.text =\ntitle = Qt.binding(function() { return word }) }",
    "property string title; onWordChanged: { label.text = (title = Qt.binding(function() { return word })) }",
    "property string title; onWordChanged: { var it; it = (title =\nQt.binding(function() { return word })); label.text = it }",
    "property string title; readonly property var give: () => title = Qt.binding(function() { return word }); onWordChanged: label.text = give()",
    "function prepare(options) { options.title = Qt.binding(function() { return word }) } onWordChanged: { var options = {}; prepare(options); label.text = options.title }",
    "onWordChanged: { var columns = [{}]; columns[0].title = Qt.binding(function() { return word }); label.text = columns[0].title }",
    "onWordChanged: { var made = Object.assign({}, {}); made.title = Qt.binding(function() { return word }); label.text = made.title }",
    "property var made: ({}); onWordChanged: { made.title = Qt.binding(function() { return word }); label.text = made.title }",
    "property var made: ({}); property alias same: root.made; id: root; onWordChanged: { root.made.title = Qt.binding(function() { return word }); label.text = same.title }",
    "property var item: ({}); onWordChanged: { item.title = Qt.binding(function() { return word }); label.text = item.title }",
    "onWordChanged: label[`text`] = Qt.binding(function() { return word })",
    "property var options: ({}); onWordChanged: { let {title} = options; if (!title) title = Qt.binding(function() { return word }); label.text = title }",
    "onWordChanged: { var [title] = []; title = Qt.binding(function() { return word }); label.text = title }",
    "onWordChanged: { if (word) { var made = Qt.binding(function() { return word }) } label.text = made }",
    "signal prepare(var item); onPrepare: item.title = Qt.binding(function() { return word }); onWordChanged: { var made = {}; prepare(made); label.text = made.title }",
    "onWordChanged: { var maker = { give(item) { item.title = Qt.binding(function() { return word }) } }, made = {}; maker.give(made); label.text = made.title }",
    "onWordChanged: label.text = Qt.b\\u0069nding(function() { return word })",
    "onWordChanged: { // \u2028 label.text = Qt.binding(function() { return word })\n }",
    # These names are not those of an object with values that a binding can go to.
    "onWordChanged: { let {title = 1} = { title: 0 }; title = Qt.binding(function() { return word }); label.text = title }",
    "onWordChanged: { let\ntitle = Qt.binding(function() { return word }); label.text = title }",
    "onWordChanged: { let {title = Qt.binding(function() { return word })} = {}; label.text = title }",
    "onWordChanged: { let card = {}; card.title = Qt.binding(function() { return word }); label.text = card.title } Item { id: card; property string title }",
    "function fill(card) { card.title = Qt.binding(function() { return word }); label.text = card.title } onWordChanged: fill({}); Item { id: card; property string title }",
    "signal hit(var card); onHit: { card.title = Qt.binding(function() { return word }); label.text = card.title } onWordChanged: hit({}); Item { id: card; property string title }",
    "signal hit(var title); onHit: { title = Qt.binding(function() { return word }); label.text = title } onWordChanged: hit(1)",
    "Item { id: card; property string title } Loader { sourceComponent: Item { property string copy: root.word; property var card: ({}); onCopyChanged: { "
    "card.title = Qt.binding(function() { return root.word }); label.text = card.title } } } id: root",
    "component Rows: Repeater { model: 1 }\nItem { id: card; property string title } Rows { Item { property string copy: root.word; property var card: ({}); onCopyChanged: { "
    "card.title = Qt.binding(function() { return root.word }); label.text = card.title } } } id: root",
    "component Box: Item { default property Component part; Loader { sourceComponent: parent.part } }\nItem { id: card; property string title } Box { Item { "
    "property string copy: root.word; property var card: ({}); onCopyChanged: { card.title = Qt.binding(function() { return root.word }); label.text = card.title } } } id: root",
    "property alias title: label.text; onWordChanged: title = Qt.binding(function() { return word })",
    "id: root; property alias title: label.text; onWordChanged: root.title = Qt.binding(function() { return word })",
    "onWordChanged: eval(\"label.text = Qt['binding'](function() { return word })\")",
    "property /* a */var/* b */ item: ({}); onWordChanged: { item.title = Qt.binding(function() { return word }); label.text = item.title }",
])
def test_an_update_keeps_a_binding_from_another_place(app, code):
    write_app(app, f"Item {{ property string word; Text {{ id: label; text: 'old' }} {code} }}", {})
    with open_hidden(app.folder) as check:
        check.evaluate("word = 'first'")
        assert check.evaluate("label.text") == "first"
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.evaluate("label.text") == "next"


@pytest.mark.parametrize(("name", "code"), [
    *((name, "var q = Qt; return q.binding(FOLLOW)") for name in ("body.js", "body.JS", "body.cjs", "body.js.inc")),
    ("body.cjs", "return Qt.b\\u0069nding(FOLLOW)"), ("body.cjs", "return Qt['bind' + 'ing'](FOLLOW)"),
    pytest.param("body.cjs", f"return Qt.binding(FOLLOW) //{'-' * 10_000_000}\n", id="large"),
])
def test_an_update_keeps_a_binding_from_an_included_file(app, name, code):
    write_app(app, "Item { id: root; property string word: 'first'; Text { id: label; text: 'old' } Component.onCompleted: label.text = Logic.title(root) }", {
        "logic.js": f"Qt.include('{name}')", name: f"function title(page) {{ {code.replace('FOLLOW', 'function() { return page.word }')} }}"})
    app.change("app/main.qml", "Item {", 'import "logic.js" as Logic\nItem {')
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.evaluate("label.text") == "next"


def test_an_update_keeps_a_binding_that_two_included_files_make(app):
    write_app(app, "Item { id: root; property string word: 'first'; Text { id: label; text: 'old' } Component.onCompleted: label.text = Logic.title(root) }", {
        "logic.js": "Qt.include('env.inc')\nQt.include('body.inc')", "env.inc": "var platform = Qt",
        "body.inc": "function title(page) { return platform.binding(function() { return page.word }) }"})
    app.change("app/main.qml", "Item {", 'import "logic.js" as Logic\nItem {')
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.evaluate("label.text") == "next"


@pytest.mark.skipif("qt.version == 5", reason="Qt 6 has this syntax")
@pytest.mark.parametrize("lines", ["import { title } from 'parts/title'\nexport function show(page) { return title(page) }", "export { title as show } from 'parts/title'",
                                   "Qt?.include('parts/title')\nfunction show(page) { return title(page) }"])
def test_an_update_keeps_a_binding_from_a_script_without_an_ending(app, lines):
    name = "logic.mjs" if "export" in lines else "logic.js"
    write_app(app, "Item { id: root; property string word: 'first'; Text { id: label; text: 'old' } Component.onCompleted: label.text = Logic.show(root) }", {
        name: lines, "parts/title": ("export " if "export" in lines else "") + "function title(page) { return Qt.binding(function() { return page.word }) }"})
    app.change("app/main.qml", "Item {", f'import "{name}" as Logic\nItem {{')
    with open_hidden(app.folder) as check:
        assert check.evaluate("label.text") == "first"
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.evaluate("label.text") == "next"


def test_a_script_with_a_bracket_too_much(app):
    write_app(app, "Item { Text { text: Logic.result } }", {"logic.js": "var rows = [['works']], key = 0\nvar result = rows0][key]"})
    app.change("app/main.qml", "Item {", 'import "logic.js" as Logic\nItem {')
    with open_hidden(app.folder) as check:
        assert "logic.js:2" in check.problem["place"]
        count = len(check.updates)
        app.change("app/logic.js", "rows0]", "rows[0]")
        check.wait_until(lambda: len(check.updates) > count, "No update")
        assert check.read_texts() == ["works"]


@pytest.mark.parametrize(("line", "is_hot"), [("Qt.include('more.js')", True), ("Qt.include('parts/more.js')", False), ("Qt.include('more' + '.js')", False)])
def test_a_script_that_includes_another(app, line, is_hot):
    write_app(app, "Item { Text { text: 'old' } Text { text: Logic.one() } }", {"logic.js": f"{line}\nfunction one() {{ return 1 }}", "more.js": "var two = 2"})
    app.change("app/main.qml", "Item {", 'import "logic.js" as Logic\nimport "kit.v2"\nItem {')
    app.write("app/kit.v2/Mark.qml", "import QtQuick 2.15\nItem {}")
    with open_hidden(app.folder) as check:
        assert (save(check, app, "main.qml", "'old'", "'new'") == HOT) == is_hot


def test_a_module_file_that_is_half_written(app):
    write_app(app, "Item { Badge {} }", {})
    app.change("app/main.qml", "Item {", 'import "kit"\nItem {')
    app.write("app/kit/Badge.qml", "import QtQuick 2.15\nText { text: 'works' }")
    file, text = app.folder / "app/kit/qmldir", "Badge 1.0 Badge.qml\n# café".encode()
    file.write_bytes(text[:-1])
    with open_hidden(app.folder) as check:
        for saved in (text, text[:-1], text + b"\n"):
            count = len(check.updates)
            file.write_bytes(saved)
            check.wait_until(lambda count=count: len(check.updates) > count, "No update")
            assert check.read_texts() == ["works"]
            assert not check.problem


def test_a_text_about_bindings_does_not_stop_updates(app):
    write_app(app, "Item { Text { text: 'old' } }", {"notes.md": "The binding of Qt isn't `hot`.", "empty.txt": ""})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT


@pytest.mark.parametrize("code", ["component Fallback: Binding { when: true }\nFallback { target: label; property: 'text'; value: word }",
                                  "Fallback { target: label; property: 'text'; value: word }", "Binding { target: label; property: 'te\\u0078t'; value: word }"])
def test_a_type_made_from_a_binding_counts_as_one(app, code):
    files = {} if "component" in code else {"Fallback.qml": "import QtQuick 2.15\nBinding { when: true }"}
    write_app(app, f"Item {{ property string word: 'parent'; Text {{ id: label; text: 'old' }}\n{code} }}", files)
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") != HOT
        assert check.evaluate("label.text") == "parent"


@pytest.mark.parametrize("code", [
    "Component.onCompleted: badge.width = Qt.binding(function() { return size })", "Component.onCompleted: if (size) badge.width = Qt.binding(function() { return size })",
    "Component.onCompleted: { if (!size) size = 1; else badge.width = Qt.binding(function() { return size }) }",
    "onSizeChanged: height = Qt.binding(() => size)", "Timer { onTriggered: {} } function place() { if (size < 0) return\nheight = size\nheight = Qt.binding(function() { return size }) }",
    "Loader { id: row; sourceComponent: Item {} onLoaded: badge.width = Qt.binding(function () { return row.item ? row.item.width : badge.width; }) }",
])
def test_a_plain_binding_from_code_stops_only_its_own_name(app, code):
    write_app(app, f"Item {{ property int size: 80\nText {{ text: 'old' }}\nRectangle {{ id: badge; width: 5; height: 5 }}\n{code}\n}}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT
        name = "width" if "badge" in code else "height"
        assert save(check, app, "main.qml", f"{name}: 5", f"{name}: 6") == f"opened again: code can give {name} a binding"


@pytest.mark.parametrize("code", ["Component.onCompleted: title = Qt.binding(function() { return word })", "title: word"])
def test_an_update_keeps_a_binding_through_an_alias_of_an_object(app, code):
    if qt.version == 5:
        pytest.skip("Qt 6 has this alias")
    write_app(app, "Item { id: root; property string word: 'first'; property Text heading: Text { text: 'old' } property alias title: root.heading.text; "
              f"{code} }}", {})
    with open_hidden(app.folder) as check:
        assert check.evaluate("title") == "first"
        assert save(check, app, "main.qml", "'old'", "'new'") != HOT
        assert check.evaluate("title") == "first"


@pytest.mark.parametrize("line", ["internal Mark Badge.qml", "Mark 1.0 Badge.qml # a note", "singleton Mark 1.0 Badge.qml", "Mark 1.0 Badge.qml", "Mark Badge.qml", "Mark 1.0 %42adge.qml"])
def test_the_names_in_a_qmldir(app, line):
    app.write("app/qmldir", f"module Parts\n{line}\n")
    app.write("app/Badge.qml", "import QtQuick 2.15\nItem {}")
    with open_hidden(app.folder) as check:
        assert check.preview.hot.find_names("Badge.qml") == {"Badge", "Mark"}


def test_the_names_of_a_designer_file_and_of_one_in_a_folder(app):
    app.write("app/kit/qmldir", "module Kit\nMark 1.0 parts/Badge.ui.qml\n")
    app.write("app/kit/parts/Badge.ui.qml", "import QtQuick 2.15\nItem {}")
    with open_hidden(app.folder) as check:
        assert check.preview.hot.find_names("kit/parts/Badge.ui.qml") == {"Badge", "Mark"}


@pytest.mark.parametrize("name", ["tool.mjs", "tool.js"])
def test_a_script_with_its_own_qt_gives_no_binding(app, name):
    export = "export " if name.endswith("mjs") else ""
    write_app(app, "Item { Text { text: 'old' } Text { text: Tool.show(1) } }", {
        name: f"var q=e=>e,Qt=e=>e+1;function other(e){{return [e].map(Qt)}}\n{export}function show(e){{if(Qt(e))return String(Qt(e))}}"})
    app.change("app/main.qml", "Item {", f'import "{name}" as Tool\nItem {{')
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["old", "2"]
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT


@pytest.mark.parametrize("code", ["function other(Qt) { return Qt.a }", "function other() { let [a, Qt] = [1, 2]; return Qt }", "var other = (a, ...Qt) => Qt[0]",
                                  "var a = 1; function Qt(b) { return b }; a = Qt(a)", "var other = Qt"])
def test_a_script_with_its_own_qt_in_a_part_of_it_gives_no_binding(app, code):
    write_app(app, "Item { Text { text: 'old' } Text { text: Logic.show(1) } }", {"logic.js": f"{code}\nfunction show(value) {{ return value }}"})
    app.change("app/main.qml", "Item {", 'import "logic.js" as Logic\nItem {')
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT


@pytest.mark.parametrize("code", ["function title(page) { { let Qt = 1 } return Qt.binding(function() { return page.word }) }",
                                  "function title(page) { return read({ var: 'word' }, page) }\nfunction read(rule, page) { show(rule.var, Qt.binding(function() { return page[rule.var] }))\nreturn made }\nvar made; function show(name, value) { made = value }",
                                  "function other(a = Qt) { return a }\nfunction title(page) { return other().binding(() => page.word) }",
                                  "function title(page, make = page.other ? page.other : Qt) { return make.binding(() => page.word) }",
                                  "function title(page) { const { binding } = Qt; return binding(() => page.word) }",
                                  "function title(page) { const { binding: follow } = Qt; return follow(() => page.word) }",
                                  "function title(page, make = Qt.binding) { return make(() => page.word) }",
                                  "function title(page) { const name = 'binding'; return Qt[name](() => page.word) }",
                                  "function title(page) { return Qt['b\\u0069nding'](() => page.word) }", "function title(page) { return Qt['bind\\ing'](() => page.word) }",
                                  "function title(page) { all: for (let Qt of [1]) { continue all } return Qt.binding(() => page.word) }",
                                  "function title(page) { var q = Qt; function other() { var Qt = 1 } return q.binding(function() { return page.word }) }"])
def test_a_qt_in_a_part_of_a_script_hides_no_binding(app, code):
    write_app(app, "Item { id: root; property string word: 'first'; Text { id: label; text: 'old' } Component.onCompleted: label.text = Logic.title(root) }",
              {"logic.js": code})
    app.change("app/main.qml", "Item {", 'import "logic.js" as Logic\nItem {')
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        assert check.evaluate("label.text") == "first"


@pytest.mark.parametrize(("type", "line"), [("Binding", "target: label; property: 'text'; value: word"), ("PropertyAnimation", "target: label; property: 'text'; to: word; duration: 0; running: true")])
def test_another_type_with_the_name_of_one_of_qt_hides_nothing(app, type, line):
    write_app(app, f"Item {{ property string word: 'first'; Text {{ id: label; text: 'old' }} {type} {{ {line} }} }}", {
        f"other/{type}.qml": "import QtQuick 2.15\nQtObject { property string keys: 'Ctrl+S' }"})
    with open_hidden(app.folder) as check:
        assert check.evaluate("label.text") == "first"
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        assert check.evaluate("label.text") == "first"


BANNER = "import QtQuick 2.15\nItem { property Text contentItem: Text { text: 'old' }; children: [contentItem] }"


@pytest.mark.parametrize(("body", "files"), [
    # The `label` outside the row is the alias. The one in the row has another component.
    ("property alias label: title; Text { id: title; text: 'old' } ListView { model: 1; delegate: Text { id: label } }\n"
     "states: State { when: true; PropertyChanges { target: label; text: root.word } }", {}),
    ("property alias label: title; Text { id: title; text: 'old' } Loader { active: false; sourceComponent: Text { id: label } }\n"
     "Binding { target: label; property: 'text'; value: root.word }", {}),
    ("Banner { id: banner } states: State { when: true; PropertyChanges { target: banner; contentItem.text: root.word } }", {"Banner.qml": BANNER}),
    ("Banner { id: banner } Binding { target: banner; property: 'contentItem.text'; value: root.word }", {"Banner.qml": BANNER}),
    ("Banner { contentItem.text: root.word }", {"Banner.qml": BANNER}),
    # Code sends the state to another label.
    ("Text { id: other } Text { id: label; text: 'old' } Component.onCompleted: { changes.target = label; still.when = true }\n"
     "states: State { id: still; PropertyChanges { id: changes; target: other; text: root.word } }", {})])
def test_a_value_that_something_else_sets_through_another_name_stays(app, body, files):
    write_app(app, f"Item {{ id: root; property string word: 'first'; {body} }}", files)
    file = "Banner.qml" if files else "main.qml"
    with open_hidden(app.folder) as check:
        assert "first" in check.read_texts()
        assert save(check, app, file, "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert "next" in check.read_texts() and "new" not in check.read_texts()


@pytest.mark.parametrize("lines", [["PathAnimation {", "target: box", "running: true", "duration: 1", "path: Path { PathLine { relativeX: 45 } } }"],
                                   ["Item { id: other }", "states: State {", "when: true", "ParentChange {", "target: box", "parent: other", "x: 50 } }"]])
def test_an_item_that_qt_moved_stays_there(app, lines):
    write_app(app, "\n".join(["Item {", "Rectangle {", "id: box", "x: 5", "width: 9", "height: 9 }", *lines, "}"]), {})
    with open_hidden(app.folder) as check:
        check.wait_until(lambda: check.evaluate("box.x") == 50, "the move")
        assert save(check, app, "main.qml", "x: 5\n", "x: 6\n").startswith("opened again: ")


@pytest.mark.parametrize("lines", [
    # The `border` in a row is not the one of the frame.
    ["Rectangle {", "id: frame", "border.width: 2 }", "ListView {", "model: 1", "delegate: Item { Rectangle { id: border } } }",
     "property alias seen: frame.border.width", "states: State {", "when: true", "PropertyChanges {", "target: frame", "border.width: root.size } }"],
    ["property alias seen: box.opacity", "Item {", "property QtObject up: QtObject { property Item indicator: box }", "Rectangle {", "id: box", "opacity: 2 }",
     "id: control }", "Binding {", "target: control", "property: 'up.indicator.opacity'", "value: root.size }"]])
def test_a_grouped_value_that_something_else_sets_stays(app, lines):
    write_app(app, "\n".join(["Item {", "id: root", "property real size: 0.5", *lines, "}"]), {})
    with open_hidden(app.folder) as check:
        before = check.evaluate("seen")
        assert save(check, app, "main.qml", ": 2 }", ": 0.9 }").startswith("opened again: ")
        assert check.evaluate("seen") == before


@pytest.mark.parametrize("edit", [("'old'", "'new'"), ("'white'", "'gold'")])
@pytest.mark.parametrize(("holder", "item"), [
    ("Loader { id: pane; sourceComponent: LABEL }", "pane.item"), ("Item { id: pane; LABEL }", "pane.children[0]"),
    ("ListView { id: pane; width: 90; height: 90; model: 1; delegate: LABEL }", "pane.currentItem")])
def test_a_state_never_keeps_an_item_that_is_gone(app, holder, item, edit):
    lines = ["Item {", "id: root", "property string word: 'first'", holder.replace("LABEL", "Text { text: 'old'; color: 'white' }"),
             # This is why the color cannot change alone.
             "Rectangle {", "id: badge", "states: State { PropertyChanges { target: badge; color: 'red' } } }",
             "states: State {", f"when: !!{item}", f"PropertyChanges {{ target: {item}; text: root.word }} }} }}"]
    write_app(app, "\n".join(lines), {})
    with open_hidden(app.folder) as check:
        check.wait_until(lambda: check.read_texts() == ["first"], "the state")
        assert save(check, app, "main.qml", *edit).startswith("opened again: ")
        check.evaluate("word = 'next'")
        check.wait_until(lambda: check.read_texts() == ["next"], "the state after the update")


def test_an_item_that_no_state_can_hold_is_made_again(app):
    write_app(app, "Item { Text { id: title; text: 'old' } Column { Text { text: 'a' } } states: State { PropertyChanges { target: title; text: 'set' } } }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "text: 'a' }", "text: 'a' } Text { text: 'b' }") == HOT


@pytest.mark.parametrize(("aliases", "first", "change"), [
    ("property alias size: control.font.pixelSize", "font.pixelSize: 16", "font.bold: true; size: root.amount"),
    ("property alias size: control.font.pixelSize; property alias other: control.font.pixelSize", "other: 16", "size: root.amount"),
    ("property alias other: control.size; property alias size: control.font.pixelSize", "other: 16", "size: root.amount")])
def test_a_state_sets_a_value_under_another_name_of_it(app, aliases, first, change):
    write_app(app, f"Item {{ id: root; property int amount: 28; Card {{ id: card; {first} }}\nstates: State {{ when: true; PropertyChanges {{ target: card; {change} }} }} }}",
              {"Card.qml": f"import QtQuick 2.15\nText {{ id: control; {aliases} }}"})
    with open_hidden(app.folder) as check:
        assert check.evaluate("card.font.pixelSize") == 28
        assert save(check, app, "main.qml", ": 16", ": 22").startswith("opened again: ")
        check.evaluate("amount = 42")
        assert check.evaluate("card.font.pixelSize") == 42


@pytest.mark.parametrize("first", ["other", "size", "font.pixelSize"])
@pytest.mark.parametrize("last", ["other", "size", "font.pixelSize"])
def test_two_names_of_a_value_in_one_item(app, first, last):
    write_app(app, "Item { Card { other: 9 } Card { size: 9 } }" if first == last else f"Item {{ Card {{ id: card; {first}: 16; {last}: 28 }} Card {{ other: 9 }} }}",
              {"Card.qml": "import QtQuick 2.15\nText { id: control; property alias other: control.size; property alias size: control.font.pixelSize }"})
    with open_hidden(app.folder) as check:
        if first == last:
            assert save(check, app, "main.qml", "size: 9", "size: 8") == HOT
            assert check.evaluate("children[1].font.pixelSize") == 8
        else:
            assert save(check, app, "main.qml", ": 16", ": 22").startswith("opened again: ")


def test_a_user_gives_a_value_through_two_aliases(app):
    write_app(app, "Item { Page { big: 28 } }", {
        "Card.qml": "import QtQuick 2.15\nText { id: control; property alias other: control.size; property alias size: control.font.pixelSize }",
        "Page.qml": "import QtQuick 2.15\nItem { property alias big: card.other; Card { id: card; size: 16 } }"})
    with open_hidden(app.folder) as check:
        before = check.evaluate("children[0].big")
        assert save(check, app, "Page.qml", ": 16", ": 22").startswith("opened again: ")
        assert check.evaluate("children[0].big") == before == 28


STRUCTURE = "color: 'white'", "property int price: 1; color: 'gold'"


@pytest.mark.parametrize("way", [
    "property alias destination: changes.target; destination: pane.item; states: State { PropertyChanges { id: changes; text: root.word } }",
    "Component.onCompleted: changes.target = pane.item\nstates: State { when: pane.item; PropertyChanges { id: changes; text: root.word } }",
    "Binding { target: changes; property: 'target'; value: pane.item } Binding { id: changes; property: 'text'; value: root.word }",
    "Binding { id: changes; property: 'text'; value: root.word; Binding on target { value: pane.item } }",
    "Binding { id: changes; property: 'text'; value: root.word; Component.onCompleted: target = pane.item }",
    "Binding { id: changes; property: 'text'; value: root.word; Component.onCompleted: changes['tar\\x67et'] = pane.item }"])
def test_a_state_can_get_its_target_in_any_way(app, way):
    write_app(app, f"Item {{ id: root; property string word: 'first'\nLoader {{ id: pane; sourceComponent: Text {{ text: 'old'; color: 'white' }} }}\n{way} }}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", *STRUCTURE) == "opened again: main.qml:3 declares other properties, signals or components"


@pytest.mark.parametrize("line", ["states: State { ParentChange { target: title; parent: pane.item } }", "states: State { AnchorChanges { target: title; anchors.left: pane.item.left } }"])
def test_a_state_can_hold_an_item_in_its_other_values(app, line):
    write_app(app, f"Item {{ Text {{ id: title }}\nLoader {{ id: pane; sourceComponent: Text {{ text: 'old'; color: 'white' }} }}\n{line} }}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", *STRUCTURE).startswith("opened again: ")


def test_a_target_that_cannot_hold_a_changed_item(app):
    write_app(app, "Item { Text { id: title; text: 'a' } Column { Text { text: 'old'; color: 'white' } }\n"
              "states: State { AnchorChanges { target: title; anchors.left: parent.left } }\nConnections { target: title.parent; function onWidthChanged() {} } }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", *STRUCTURE) == HOT


@pytest.mark.skipif("qt.version == 5", reason="Qt 6 has this syntax")
@pytest.mark.parametrize("change", ["PropertyChanges { label.text: root.word }", "PropertyChanges { label { text: root.word } }"])
def test_a_state_names_its_object_before_the_point(app, change):
    write_app(app, f"Item {{ id: root; property string word: 'first'\nText {{ id: label; text: 'old'; color: 'white' }}\nstates: State {{ when: true; {change} }} }}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", *STRUCTURE).startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.read_texts() == ["next"]


def test_a_value_that_a_state_sets_never_makes_the_item_again(app):
    write_app(app, "Item { Rectangle { id: badge } Column { TextInput { color: 'white' } }\nstates: State { PropertyChanges { target: badge; color: 'red' } } }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'white'", "'gold'").endswith("also changes in a state, a binding or an animation")


@pytest.mark.parametrize("header", ["property Text", "readonly property Text"])
def test_a_value_in_an_object_of_a_property(app, header):
    write_app(app, "Item { id: root; property string word: 'first'\nCard { id: card; heading.text: 'old' }\n"
              "Component.onCompleted: card.caption = Qt.binding(function() { return root.word }) }",
              {"Card.qml": f"import QtQuick 2.15\nItem {{ id: panel; property alias caption: label.text; {header} heading: Text {{ id: label; parent: panel }} }}"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == "opened again: heading at main.qml:3 can be any object"
        assert check.read_texts() == ["first"]


def test_a_value_in_a_font_of_a_property(app):
    write_app(app, "Item { Card { big.bold: true; small.bold: true } }", {"Card.qml": "import QtQuick 2.15\nText { id: label; property font big; property alias small: label.font }"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "big.bold: true", "big.bold: false") == HOT
        assert save(check, app, "main.qml", "small.bold: true", "small.bold: false") == HOT


def test_two_components_with_one_name(app):
    write_app(app, "Item { Card { title: 'old' } }", {
        "cards/Card.qml": "import QtQuick 2.15\nimport '../parts' as Base\nItem { property alias title: body.title; Base.Card { id: body } }",
        "parts/Card.qml": "import QtQuick 2.15\nText { property alias title: label.text; id: label }"})
    app.change("app/main.qml", "Item {", "import 'cards'\nItem {")
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT
        assert check.read_texts() == ["new"]


@pytest.mark.parametrize(("first", "second", "other", "value"), [
    ("font.weight: Font.Light", "font.weight: Font.Normal", "font.bold", "true"), ("font.bold: root.width < 0", "font.bold: root.width < 1", "font.weight", "Font.Black")])
@pytest.mark.parametrize("way", [
    "states: State { when: root.selected; PropertyChanges { target: title; OTHER: VALUE } }",
    "Binding { target: title; property: 'OTHER'; value: VALUE; when: root.selected }",
    "Component.onCompleted: title.highlight = Qt.binding(function() { return root.selected ? VALUE : undefined })"])
def test_bold_is_a_weight(app, way, first, second, other, value):
    write_app(app, f"Item {{ id: root; width: 5; property bool selected: true\nHeading {{ id: title; {first}; font.italic: true }}\n"
              f"{way.replace('OTHER', other).replace('VALUE', value)} }}", {"Heading.qml": f"import QtQuick 2.15\nText {{ id: heading; property alias highlight: heading.{other} }}"})
    with open_hidden(app.folder) as check:
        before = check.evaluate("title.font.weight")
        assert check.evaluate("title.font.bold")
        assert save(check, app, "main.qml", "italic: true", "italic: false") == HOT
        assert save(check, app, "main.qml", first, second).startswith("opened again: ")
        assert check.evaluate("title.font.weight") == before


def test_a_component_is_bold_and_its_user_gives_a_weight(app):
    write_app(app, "Item { Heading { font.weight: Font.Light } Plain { font.weight: Font.Light } }", {
        "Heading.qml": "import QtQuick 2.15\nText { property bool selected: true; font.bold: selected }", "Plain.qml": "import QtQuick 2.15\nText { font.weight: Font.Black }"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "Plain { font.weight: Font.Light", "Plain { font.weight: Font.Normal") == HOT
        save(check, app, "main.qml", "Heading { font.weight: Font.Light", "Heading { font.weight: Font.Normal")
        weights = check.evaluate("children[0].font.weight + ' ' + children[1].font.weight")
    with open_hidden(app.folder) as check:
        assert check.evaluate("children[0].font.weight + ' ' + children[1].font.weight") == weights


@pytest.mark.parametrize(("inner", "is_hot"), [("Repeater { model: 1; Text { id: label } }", False), ("Item { property string label }", False), ("Text { id: label }", True)])
def test_an_id_in_a_delegate_does_not_hide_the_one_of_a_user(app, inner, is_hot):
    write_app(app, "Item { Card {} }", {
        "Card.qml": "import QtQuick 2.15\nItem { Text { id: label; text: 'old'; color: 'white' } Compact {} }",
        "Compact.qml": f"import QtQuick 2.15\nItem {{ {inner}\nBinding {{ target: label; property: 'text'; value: 'set' }} }}"})
    with open_hidden(app.folder) as check:
        assert (save(check, app, "Card.qml", *STRUCTURE) == HOT) is is_hot


@pytest.mark.parametrize("values", ["!isNew ? { title: 'set' } : { title: 'other' }", "[{ title: 'other' }, { title: 'set' }][Number(!isNew)]", "({ a: { title: 'set' } }).a", "(title => ({ title }))('set')"])
@pytest.mark.parametrize("line", ["Loader { Component.onCompleted: setSource('Card.qml', VALUES) }", "Component { id: page; Card {} } Component.onCompleted: page.createObject(root, VALUES)",
                                  "StackView { Component.onCompleted: push('Card.qml', VALUES) }", "StackView { Component.onCompleted: push(isNew ? 'Card.qml' : [Qt.resolvedUrl('Card.qml'), VALUES]) }"])
def test_code_can_make_the_first_values_in_any_way(app, line, values):
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ id: root; property bool isNew: false\n{line.replace('VALUES', values)} }}", {
        "Card.qml": "import QtQuick 2.15\nText { property string title: 'old'; text: title; color: 'white' }"})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["set"]
        assert save(check, app, "Card.qml", "'old'", "'new'").startswith("opened again: ")
        assert check.read_texts() == ["set"]


FIRST_VALUE = "import QtQuick 2.15\nText { property string title: 'old'; text: title; color: 'white'; font.letterSpacing: 2 }"
PANE = "Loader { id: pane } Component.onCompleted: "


@pytest.mark.parametrize("line", [
    "property var stack: []; StackView { id: pages; Component.onCompleted: { const stack = this; stack.push('Card.qml', { title: 'set' }) } }",
    "StackView { id: pages; Component.onCompleted: { push('Empty.qml'); pages.replace(pages.currentItem, 'Card.qml', { title: 'set' }, StackView.Immediate) } }",
    "StackView { id: pages; Component.onCompleted: { push('Empty.qml'); pages.replace(null, 'Card.qml', { title: 'set' }) } }",
    f"function show(options = {{ title: 'set' }}) {{ pane.setSource('Card.qml', options) }} {PANE} show()",
    f"property var options: ({{ title: 'set' }}); Repeater {{ model: 1; delegate: Item {{ id: options }} }} {PANE} pane.setSource('Card.qml', options)",
    f"{PANE} pane.setSource.apply(pane, ['Card.qml', {{ title: 'set' }}])",
    f"{PANE} pane.setSource(...['Card.qml', {{ title: 'set' }}])",
    "StackView { id: pages; Component.onCompleted: Array.prototype.push.call([], 1) && pages.push.call(pages, 'Card.qml', { title: 'set' }) }",
    f"ListModel {{ id: rows; ListElement {{ title: 'set' }} }} {PANE} pane.setSource('Card.qml', rows.get(0))",
    f"QtObject {{ id: options; property string title: 'set' }} {PANE} pane.setSource('Card.qml', options)",
    f"{PANE} pane.setSource('Card.qml', {{ 'ti\\u0074le': 'set' }})",
    f"{PANE} pane.setSource('Card.qml', {{ get title() {{ return 'set' }} }})",
    f"{PANE} pane.setSource('Card.qml', {{ ['ti' + 'tle']: 'set' }})",
    "Component { id: page; Card {} } Component.onCompleted: page.createObject(root, { ['ti' + 'tle']: 'set' })",
    f"{PANE} {{ const kind = 'Card', rest = '.qml'; pane.setSource(`${{kind}}${{rest}}`, {{ title: 'set' }}) }}",
    f"{PANE} {{ const all = [], kind = 'Card'; all.push(`/${{kind}}, ${{[1, 2]}}`); pane.setSource('Card.data'.replace('.data', `${{'.qml'}}`), {{ title: `${{'set'}}` }}) }}",
    "property Component page: Card {} Component.onCompleted: page.createObject(root, { ['ti' + 'tle']: 'set' })"])
def test_code_gives_a_first_value_from_anywhere(app, line):
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ id: root\n{line} }}", {"Card.qml": FIRST_VALUE, "Empty.qml": "import QtQuick 2.15\nItem {}"})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["set"], check.problem
        assert save(check, app, "Card.qml", "letterSpacing: 2", "letterSpacing: 3") == HOT
        assert save(check, app, "Card.qml", "'old'", "'new'") == "opened again: code gives title to an object that it makes"
        assert check.read_texts() == ["set"]


@pytest.mark.parametrize("line", [
    f"function show(page = pane.setSource('Card.qml', {{ title: 'set' }})) {{}} {PANE} show()",
    f"{PANE} pane['setSource']('Card.qml', {{ title: 'set' }})",
    f"{PANE} {{ const {{ setSource }} = pane; setSource('Card.qml', {{ title: 'set' }}) }}",
    f"{PANE} {{ const show = pane.setSource; show('Card.qml', {{ title: 'set' }}) }}",
    f"{PANE} pane.set\\u0053ource('Card.qml', {{ title: 'set' }})",
    "StackView { id: pages; Component.onCompleted: { const show = pages.push; show('Card.qml', { title: 'set' }) } }",
    "StackView { id: pages; Component.onCompleted: { const nav = pages, show = nav.push; show('Card.qml', { title: 'set' }) } }",
    "StackView { id: pages; Component.onCompleted: { const show = this.push; show('Card.qml', { title: 'set' }) } }",
    "StackView { id: pages; Component.onCompleted: { const show = push; show('Card.qml', { title: 'set' }) } }",
    "StackView { id: pages; function open(nav) { (nav.depth ? nav.replace : nav.push)('Card.qml', { title: 'set' }) } Component.onCompleted: open(pages) }"])
def test_code_gives_a_first_value_out_of_our_sight(app, line):
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ id: root\n{line} }}", {"Card.qml": FIRST_VALUE})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["set"], check.problem
        assert save(check, app, "Card.qml", "'old'", "'new'") == "opened again: the code that makes the object at Card.qml:2 can set title"
        assert check.read_texts() == ["set"]


@pytest.mark.parametrize("is_late", [False, True])
@pytest.mark.parametrize(("code", "x"), [
    ("values.x++", 181), ("++values.x", 181),
    ("values['x'] -= 5", 175), ("const all = [values]; --all[0].x", 179),
    ("if (root.enabled) ++values.x", 181), ("(values.x)++", 181), ("if (!values.x) return", 180),
    ("values = box.childrenRect", 7), ("values = Qt.point(180, 0)", 180), ("values = this.mapToItem(null, 180, 0)", 180)])
def test_code_changes_a_first_value_before_it_gives_it(app, code, x, is_late):
    write_app(app, f"Item {{ id: root; property var made; Item {{ id: box; Item {{ x: 7; width: 1; height: 1 }} }} Component {{ id: page; Card {{}} }}\nfunction open(values) {{ {code}; made = page.createObject(root, values) }} }}", {
        "Card.qml": "import QtQuick 2.15\nItem { x: 0 }"})
    with open_hidden(app.folder) as check:
        if not is_late:
            check.evaluate("open({ x: 180 })")
        save(check, app, "Card.qml", "x: 0", "x: 25")
        if not check.evaluate("Boolean(made)"):
            check.evaluate("open({ x: 180 })")
        assert check.evaluate("made.x") == x


@pytest.mark.parametrize(("default", "edits", "values", "is_kept", "shown"), [
    ("title: 'old'", ["'new'"], "{ title: 'set' }", True, "set"),
    ("title: 'old'", ["'new'", "'last'"], "{ title: 'set' }", True, "set"),
    ("title: 'old'", ["'new'", "'last'"], "{}", True, "last"),
    ("title: 'old'", ["'new'"], "{ title: 'old' }", False, "old"),
    ("title: 'old'", ["'new'"], "{ title: Qt.binding(() => 'old') }", False, "old"),
    ("title: 'old'", ["'new'"], "{ title: null }", False, ""),
    ("size: 5", ["6"], "{ size: 5.4 }", False, "5"),
    ("size: 5", ["6"], "{ size: '5' }", False, "5"),
    ("size: 5", ["6"], "{ size: 9 }", True, "9")])
def test_a_page_that_opens_after_an_update_keeps_its_first_values(app, default, edits, values, is_kept, shown):
    name, value = default.split(": ")
    write_app(app, "Item { id: root; property var made; Component { id: page; Card {} }\nfunction open(values) { made = page.createObject(root, values) } }", {
        "Card.qml": f"import QtQuick 2.15\nText {{ property {'int' if name == 'size' else 'string'} {default}; text: {name} }}"})
    with open_hidden(app.folder) as check:
        check.evaluate(f"open({{ {name}: {value.replace('old', 'first').replace('5', '50')} }}); made.destroy()")
        for before, after in pairwise([value, *edits]):
            assert save(check, app, "Card.qml", f"{name}: {before}", f"{name}: {after}") == HOT
        check.evaluate(f"open({values})")
        if not is_kept:
            check.wait_until(lambda: len(check.updates) > len(edits) + 1, "The app did not open again")
            check.evaluate(f"open({values})")
        QtTest.QTest.qWait(200)
        assert len(check.updates) == len(edits) + 1 + (not is_kept), check.updates
        assert check.evaluate("made.text") == shown


@pytest.mark.parametrize("line", ["Card {} Component.onCompleted: console.log({ size: 5 }.size)", "Card {} property var all: []; Component.onCompleted: all.push({ size: 5 })",
                                  "StackView { initialItem: 'Card.qml' } property var title: []; Component.onCompleted: title.push(root)",
                                  # A number of the app with the name of a function, and functions of a list and of a text.
                                  "Card {} property var leg: ({ push: 5 }); property int size: leg.push",
                                  "Card {} property var all: [[].push, ''.replace, Array.prototype.push]"])
def test_code_gives_no_first_value(app, line):
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ id: root; {line} }}", {"Card.qml": FIRST_VALUE})
    with open_hidden(app.folder) as check:
        assert save(check, app, "Card.qml", "'old'", "'new'") == HOT
        assert check.read_texts() == ["new"]


@pytest.mark.parametrize("name", ["Card.ui.qml", "my-card.qml"])
def test_code_makes_a_component_of_a_file_with_another_kind_of_name(app, name):
    write_app(app, f"Item {{ {PANE} pane.setSource('{name}', JSON.parse(Qt.atob('eyJ0aXRsZSI6InNldCJ9'))) }}", {name: FIRST_VALUE})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["set"]
        assert save(check, app, name, "'old'", "'new'").startswith("opened again: ")
        assert check.read_texts() == ["set"]


PAGE = FIRST_VALUE.partition("\n")[2]


@pytest.mark.parametrize("line", [
    f"Item {{ Component {{ id: page\n{PAGE} }} signal go(); onGo: page.createObject(root) }}",
    f"Item {{ Component {{ id: page\n{PAGE} }} function go() {{ stack.push(page) }} }}",
    f"Item {{ property Component page: {PAGE}\nfunction go() {{ stack.push(page) }} }}",
    f"Item {{ Loader {{ id: pane\nactive: false\nsourceComponent: {PAGE} }} function go() {{ stack.push(pane.sourceComponent) }} }}"])
@pytest.mark.parametrize("edit", [("text: title", "property int size: 1\ntext: 'new'"), ("Item {", "Item { property int size: 1;")])
def test_an_open_page_from_an_item_that_is_made_again_gets_the_change(app, line, edit):
    write_app(app, f"import QtQuick.Controls 2.15\nRectangle {{ id: root\nStackView {{ id: stack }}\n{line} }}", {})
    with open_hidden(app.folder) as check:
        check.evaluate("children[1].go()")
        assert check.read_texts() == ["old"]
        if save(check, app, "main.qml", *edit) != HOT:
            check.evaluate("children[1].go()")
        assert check.read_texts() == ["new" if "text" in edit[0] else "old"]


@pytest.mark.parametrize("line", ["Loader { sourceComponent: VALUE }", "Repeater { model: 1; delegate: VALUE }", "Loader { id: pane; sourceComponent: VALUE }"])
def test_a_component_that_code_cannot_reach_gets_a_new_property(app, line):
    write_app(app, f"Item {{ {line.replace('VALUE', PAGE)} }}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "text: title", "property int size: 1\ntext: 'new'") == HOT
        assert check.read_texts() == ["new"]


@pytest.mark.parametrize("has_base", [False, True])
def test_an_older_update_gives_way_when_code_starts_to_make_the_component(app, has_base):
    write_app(app, "Item { Card {} Loader { id: pane } function go() { pane.setSource('Other.qml', JSON.parse(Qt.atob('eyJ0aXRsZSI6InNldCJ9'))) } }",
              {"Base.qml": FIRST_VALUE, "Card.qml": "import QtQuick 2.15\nBase { title: 'old' }", "Other.qml": "import QtQuick 2.15\nBase {}"} if has_base else {"Card.qml": FIRST_VALUE, "Other.qml": FIRST_VALUE})
    with open_hidden(app.folder) as check:
        assert save(check, app, "Card.qml", "'old'", "'new'") == HOT
        save(check, app, "main.qml", "Other.qml", "Card.qml")
        check.evaluate("go()")
        assert check.read_texts() == ["new", "set"]


def test_an_older_update_gives_way_when_code_starts_to_make_another_component_of_the_file(app):
    write_app(app, f"Item {{ id: root\nComponent {{ id: page\n{PAGE} }} Loader {{ id: pane\nsourceComponent: {PAGE} }} function go() {{ page.createObject(root, JSON.parse(Qt.atob('eyJ0aXRsZSI6InNldCJ9'))) }} }}", {})
    with open_hidden(app.folder) as check:
        first = "sourceComponent: Text { property string title: "
        assert save(check, app, "main.qml", f"{first}'old'", f"{first}'new'") == HOT
        save(check, app, "main.qml", "page.createObject", "pane.sourceComponent.createObject")
        check.evaluate("go()")
        assert check.read_texts() == ["new", "set"]


def test_an_older_update_gives_way_when_code_starts_to_make_the_second_component_without_an_id(app):
    write_app(app, f"""Item {{ id: root
Loader {{ active: false; sourceComponent: {PAGE.replace("old", "first")}\nfunction show() {{ sourceComponent.createObject(root) }} }}
Loader {{ sourceComponent: {PAGE}\nfunction show() {{ const values = JSON.parse(Qt.atob('eyJ0aXRsZSI6InNldCJ9')); console.log('open') }} }}
function go() {{ children[1].show() }} }}""", {})
    with open_hidden(app.folder) as check:
        save(check, app, "main.qml", "'old'", "'new'")
        save(check, app, "main.qml", "console.log('open')", "sourceComponent.createObject(root, values)")
        check.evaluate("go()")
        assert check.read_texts() == ["new", "set"]


def test_an_older_update_gives_way_when_code_starts_to_make_the_component_out_of_our_sight(app):
    write_app(app, "Item { id: root; property string seen; Component { id: page; Card {} } function go() { seen = page.createObject(root, { title: 'set' }).text } }", {"Card.qml": FIRST_VALUE})
    with open_hidden(app.folder) as check:
        assert save(check, app, "Card.qml", "'old'", "'new'") == HOT
        save(check, app, "main.qml", "seen = page.createObject", "const make = page.createObject; seen = make")
        check.evaluate("go()")
        assert check.evaluate("seen") == "set"


@pytest.mark.parametrize("is_late", [False, True])
@pytest.mark.parametrize("name", ["visible", "enabled", "shown"])
def test_code_gives_a_value_that_also_comes_from_around_the_object(app, name, is_late):
    path = "visible" if name == "shown" else name
    write_app(app, f"Item {{ id: root; property var made; Item {{ id: box; {path}: false }} Component {{ id: page; Card {{}} }}\nfunction open() {{ made = page.createObject(box, {{ {name}: true }}) }} }}", {
        "Card.qml": f"import QtQuick 2.15\nItem {{ property alias shown: self.visible; id: self; {path}: false }}"})
    with open_hidden(app.folder) as check:
        if not is_late:
            check.evaluate("open()")
        save(check, app, "Card.qml", f"{path}: false", f"{path}: !true")
        if not check.evaluate("Boolean(made)"):
            check.evaluate("open()")
        QtTest.QTest.qWait(200)
        if not check.evaluate("Boolean(made)"):
            check.evaluate("open()")
        assert check.evaluate(f"(box.{path} = true, made.{path})") is True


@pytest.mark.parametrize("values", ["JSON.parse(text)", "app.route", "{ title: JSON.parse(text).title }"])
def test_a_state_keeper_gives_a_first_value(app, values):
    write_app(app, "Item { property var route: ({ title: 'set' }); property Component page: Card {} }", {"Card.qml": FIRST_VALUE})
    app.write("preview/State.qml", "import QtQuick 2.15\nItem { property var app; signal restored(); function read() { return JSON.stringify(app.route) } "
              f"function restore(text) {{ app.page.createObject(app, {values}); restored() }} }}")
    app.configure(keeper="preview/State.qml")
    with open_hidden(app.folder) as check:
        check.press(Qt.Key_F5)
        check.wait_for_text("set")
        assert save(check, app, "Card.qml", "letterSpacing: 2", "letterSpacing: 3") == HOT
        assert save(check, app, "Card.qml", "'old'", "'new'") == "opened again: code gives title to an object that it makes"
        check.wait_for_text("set")


@pytest.mark.parametrize("has_two_saves", [False, True])
def test_an_open_page_gets_the_change_when_the_item_around_its_component_changes(app, has_two_saves):
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ StackView {{ id: stack }}\nButton {{ property Component page: {PAGE}\nonClicked: stack.push(page) }} }}", {})
    with open_hidden(app.folder) as check:
        check.evaluate("children[1].clicked()")
        outer, inner = ("Button {", "Button { property int size: 1;"), ("'old'", "'new'")
        if has_two_saves:
            save(check, app, "main.qml", *outer)
            check.evaluate("children[1].clicked()")
            save(check, app, "main.qml", *inner)
        else:
            app.write("app/main.qml", (app.folder / "app/main.qml").read_text().replace(*outer))
            save(check, app, "main.qml", *inner)
        if not check.read_texts():
            check.evaluate("children[1].clicked()")
        assert check.read_texts() == ["new"]


OPEN = "import QtQuick 2.15\nItem { default property Component page; function open() { stack.push(page) } }"


@pytest.mark.parametrize(("line", "old", "new"), [
    ("Nav { Text { text: 'old' } }", "Text { text: 'old'", "Text { property int size: 1; text: 'new'"),
    ("Small { Text { text: 'old' } }", "Text { text: 'old' }", "Item { Text { text: 'new' } }"),
    ("Shelf { Text { text: 'old' } }", "Text { text: 'old'", "Text { property int size: 1; text: 'new'"),
    ("Nav { Text { text: 'old' } }", "Nav { Text { text: 'old' } }", "Item { function open() { children[0].open() } Nav { Text { text: 'new' } } }"),
    ("Link { heading: 'old' }", "Link { heading: 'old'", "Link { property int size: 1; heading: 'new'"),
    ("Item { function open() { children[0].open() } Link { heading: 'old' } }", "Link { heading: 'old' }", "Item { function open() { children[0].open() } Link { heading: 'new' } }")])
def test_an_open_page_gets_the_change_when_only_its_type_makes_it_a_component(app, line, old, new):
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ StackView {{ id: stack }} {line} }}", {
        "Nav.qml": OPEN, "Small.qml": "import QtQuick 2.15\nNav {}",
        "Shelf.qml": "import QtQuick 2.15\nItem { default property alias page: pane.sourceComponent\nLoader { id: pane; active: false } function open() { stack.push(page) } }",
        "Link.qml": "import QtQuick 2.15\nItem { id: link; property string heading; property Component page: Text { text: link.heading }\nfunction open() { stack.push(page) } }"})
    with open_hidden(app.folder) as check:
        check.evaluate("children[1].open()")
        assert check.read_texts() == ["old"]
        save(check, app, "main.qml", old, new)
        if not check.read_texts():
            check.evaluate("children[1].open()")
        assert check.read_texts() == ["new"]


def test_an_item_in_two_panels_is_no_component(app):
    write_app(app, "Item { id: root\nFrame_ { Text { text: 'old' } } Component { id: page; Item {} } function go() { page.createObject(root) } }", {
        "Panel.qml": "import QtQuick 2.15\nItem { default property alias content: column.data\nColumn { id: column } }",
        "Frame_.qml": "import QtQuick 2.15\nItem { default property alias inside: panel.content\nPanel { id: panel } }"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "Text { text: 'old'", "Text { property int size: 1; text: 'new'") == HOT
        assert check.read_texts() == ["new"]


@pytest.mark.parametrize("is_open", [False, True])
def test_code_gives_a_first_value_to_a_page_that_only_its_type_makes_a_component(app, is_open):
    write_app(app, "import QtQuick.Controls 2.15\nItem { StackView { id: stack } Nav { Card {} } }", {
        "Nav.qml": OPEN.replace("push(page)", "push(page, JSON.parse(Qt.atob('eyJ0aXRsZSI6InNldCJ9')))"), "Card.qml": FIRST_VALUE})
    with open_hidden(app.folder) as check:
        if is_open:
            check.evaluate("children[1].open()")
        save(check, app, "Card.qml", "'old'", "'new'")
        if not check.read_texts():
            check.evaluate("children[1].open()")
        assert check.read_texts() == ["set"]


PANEL = "import QtQuick 2.15\nItem { default property alias content: column.data\nColumn { id: column } }"


@pytest.mark.parametrize("edit", [("Text { text: 'old'", "Text { property int size: 1; text: 'new'"), ("Nav { Text { text: 'old'", "Nav { property int size: 1; Text { text: 'new'")])
@pytest.mark.parametrize("files", [
    {"b/Nav.qml": OPEN}, {"a/Nav.qml": PANEL, "b/Nav.qml": OPEN}, {"b/Nav.qml": OPEN, "c/Nav.qml": PANEL},
    {"b/Tab.qml": OPEN},
    *({"b/Nav.qml": f"import QtQuick 2.15\nItem {{ default property alias page: slot.{name}\nQtObject {{ id: slot; property Component {name} }} function open() {{ stack.push(page) }} }}"}
      for name in ("data", "children", "resources", "contentData"))])
def test_an_open_page_gets_the_change_when_types_share_a_name(app, files, edit):
    kind = "Tab" if "b/Tab.qml" in files else "Nav"
    write_app(app, f"import QtQuick.Controls 2.15\nimport 'b' as Kit\nItem {{ StackView {{ id: stack }} Kit.{kind} {{ Text {{ text: 'old' }} }} }}", files)
    with open_hidden(app.folder) as check:
        check.evaluate("children[1].open()")
        assert check.read_texts() == ["old"]
        save(check, app, "main.qml", *(text.replace("Nav", kind) for text in edit))
        if not check.read_texts():
            check.evaluate("children[1].open()")
        assert check.read_texts() == ["new"]


@pytest.mark.parametrize("is_open", [False, True])
def test_code_gives_a_first_value_to_a_page_of_a_type_that_shares_its_name(app, is_open):
    write_app(app, "import QtQuick.Controls 2.15\nimport 'b' as Kit\nItem { StackView { id: stack } Kit.Nav { Card {} } }", {
        "a/Nav.qml": PANEL, "b/Nav.qml": OPEN.replace("push(page)", "push(page, JSON.parse(Qt.atob('eyJ0aXRsZSI6InNldCJ9')))"), "Card.qml": FIRST_VALUE})
    with open_hidden(app.folder) as check:
        if is_open:
            check.evaluate("children[1].open()")
        save(check, app, "Card.qml", "'old'", "'new'")
        if not check.read_texts():
            check.evaluate("children[1].open()")
        assert check.read_texts() == ["set"]


@pytest.mark.parametrize("names", [("title", "title"), ("title", "heading")])
def test_a_page_has_the_id_of_an_object_outside_it(app, names):
    first, second = names
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ StackView {{ id: stack }} Nav {{ Text {{ id: {first}; text: 'old' }} }} Text {{ id: {second}; text: 'outside' }} }}",
              {"Nav.qml": OPEN})
    with open_hidden(app.folder) as check:
        check.evaluate("children[1].open()")
        save(check, app, "main.qml", "'old'", "'new'")
        if len(check.read_texts()) < 2:
            check.evaluate("children[1].open()")
        assert sorted(check.read_texts()) == ["new", "outside"]


@pytest.mark.parametrize("line", ["Text { id: title; text: 'outside' }", "property string title: 'outside'; Text { text: parent.title }"])
def test_a_page_has_the_id_of_something_in_the_file_around_its_own(app, line):
    write_app(app, f"Item {{ property alias panel: box; Panel {{ id: box }} {line} }}", {
        "Nav.qml": OPEN, "Panel.qml": "import QtQuick 2.15\nimport QtQuick.Controls 2.15\nItem { StackView { id: stack } property alias nav: bar; Nav { id: bar; Text { id: title; text: 'old' } } }"})
    with open_hidden(app.folder) as check:
        check.evaluate("panel.nav.open()")
        save(check, app, "Panel.qml", "'old'", "'new'")
        if len(check.read_texts()) < 2:
            check.evaluate("panel.nav.open()")
        assert sorted(check.read_texts()) == ["new", "outside"]


@pytest.mark.parametrize("edit", [("'old'", "'new'"), ("'old' }", "'new'; Text { text: 'child' } }")])
@pytest.mark.parametrize("name", ["header", "footer", "background"])
def test_a_page_has_the_id_of_a_property_of_qt_around_it(app, name, edit):
    write_app(app, f"import QtQuick.Controls 2.15\nPage {{ id: root; StackView {{ id: stack }} {name}: Text {{ text: 'outside' }}\nNav {{ id: nav; Text {{ id: {name}; text: 'old' }} }} }}", {"Nav.qml": OPEN})
    with open_hidden(app.folder) as check:
        check.evaluate("children[0]; nav.open()")
        save(check, app, "main.qml", *edit)
        assert check.evaluate(f"{name}.text + {name}.children.length") == "outside0"


def test_a_new_child_goes_into_the_page_and_not_into_the_object_with_its_id(app):
    write_app(app, "import QtQuick.Controls 2.15\nItem { StackView { id: stack } Nav { Text { id: title; text: 'old' } } Text { id: title; text: 'outside' } }", {"Nav.qml": OPEN})
    with open_hidden(app.folder) as check:
        check.evaluate("children[1].open()")
        save(check, app, "main.qml", "'old' }", "'old'; Text { text: 'child' } }")
        assert check.evaluate("children[2].children.length") == 0


def test_a_view_and_a_list_of_values_have_the_same_name(app):
    write_app(app, """Item { id: root; Component.onCompleted: page.createObject(root, rows.get(0)); Component { id: page; Card {} }
ListModel { id: rows; ListElement { text: 'set' } } }""", {
        "model/Entry.qml": "import QtQml 2.15\nQtObject {}", "views/Entry.qml": "import QtQuick 2.15\nText {}",
        "Card.qml": "import QtQuick 2.15\nimport 'views' as Views\nViews.Entry { text: 'old' }"})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["set"]
        save(check, app, "Card.qml", "'old'", "'new'")
        assert check.read_texts() == ["set"]


def test_many_files_with_a_type_of_the_same_name_take_no_time(app):
    write_app(app, "import QtQuick.Controls 2.15\nItem { Component { id: page; Item {} } function go() { page.createObject(this) } Screen0 {} }", {
        f"Screen{at}.qml": "import QtQuick 2.15\nimport QtQuick.Controls 2.15 as Controls\nItem { component Button: Controls.Button {} Button { Text { text: 'old' } } }" for at in range(12)})
    with open_hidden(app.folder) as check:
        started = perf_counter()
        assert save(check, app, "Screen0.qml", "'old'", "'new'") == HOT
        assert perf_counter() - started < 5


@pytest.mark.parametrize(("line", "word"), [
    ("Loader { id: pane; active: false; sourceComponent: Text { text: 'old' } }", "sourceComponent"),
    ("ListView { id: pane; delegate: Text { text: 'old' } }", "delegate")])
def test_an_open_page_stays_known_after_the_code_that_made_it_is_gone(app, line, word):
    code = f"stack.push(pane.{word})"
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ StackView {{ id: stack }} {line} function open() {{ {code} }} }}", {})
    with open_hidden(app.folder) as check:
        check.evaluate("open()")
        assert save(check, app, "main.qml", code, "stack.width = 5") == HOT
        save(check, app, "main.qml", "Text { text: 'old'", "Text { property int size: 1; text: 'new'")
        save(check, app, "main.qml", "stack.width = 5", code)
        if not check.read_texts():
            check.evaluate("open()")
        assert check.read_texts() == ["new"]


def test_a_value_that_earlier_code_gave_stays(app):
    code = "stack.push('Card.qml', { title: 'set' })"
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ StackView {{ id: stack }} function open() {{ {code} }} }}", {"Card.qml": FIRST_VALUE})
    with open_hidden(app.folder) as check:
        check.evaluate("open()")
        assert save(check, app, "main.qml", code, "stack.width = 5") == HOT
        assert save(check, app, "Card.qml", "'old'", "'new'") != HOT


@pytest.mark.parametrize("line", ["Rows { Text { text: 'old' } }", "ListView { width: 9; height: 9; model: DelegateModel { model: 1; Text { text: 'old' } } }"])
def test_the_row_of_a_type_that_takes_a_component_is_made_again(app, line):
    write_app(app, f"import QtQml.Models 2.15\nItem {{ {line} }}", {"Rows.qml": "import QtQuick 2.15\nRepeater { model: 2 }"})
    with open_hidden(app.folder) as check:
        before = check.read_texts()
        assert save(check, app, "main.qml", "Text { text: 'old'", "Text { property int size: 1; text: 'new'") == HOT
        assert check.read_texts() == ["new"] * len(before)


@pytest.mark.parametrize("edit", [("'old'", "'new'"), ("text: title", "property int size: 1\ntext: 'new'")])
@pytest.mark.parametrize("line", [
    f"property Component page: {PAGE}\nStackView {{ Component.onCompleted: push(page) }}",
    f"property Component page: {PAGE}\nStackView {{ initialItem: page }}",
    f"property Component page: {PAGE}\nComponent.onCompleted: page.createObject(root)",
    f"Item {{ id: shelf\nproperty Component page: {PAGE} }} Component.onCompleted: shelf.page.createObject(root)",
    f"Book {{ id: book\npageComponent: {PAGE} }} Component.onCompleted: book.pageComponent.createObject(root)",
    f"Book {{ id: book\ndelegate: {PAGE} }} StackView {{ Component.onCompleted: push(book.delegate) }}",
    f"property var pageComponent: Component {{ {PAGE} }} Component.onCompleted: pageComponent.createObject(root)",
    f"Loader {{ id: pane\nactive: false\nsourceComponent: {PAGE} }} Component.onCompleted: pane.sourceComponent.createObject(root)",
    f"Loader {{ id: pane\nactive: false\nsourceComponent: {PAGE} }} property alias page: pane.sourceComponent\nComponent.onCompleted: page.createObject(root)",
    f"Repeater {{ id: rows\n{PAGE} }} Component.onCompleted: rows.delegate.createObject(root)",
    f"Repeater {{ {PAGE}\nComponent.onCompleted: delegate.createObject(root) }}",
    f"Repeater {{ id: rows\n{PAGE} }} Component.onCompleted: {{ const name = 'delegate'; rows[name].createObject(root) }}",
    f"ListView {{ delegate: {PAGE}\nComponent.onCompleted: delegate.createObject(root) }}",
    f"Loader {{ active: false\nsourceComponent: {PAGE}\nComponent.onCompleted: this.sourceComponent.createObject(root) }}",
    f"Pinned {{ delegate: {PAGE} }}",
    f"PinnedAlias {{ delegate: {PAGE} }}",
    f"PinnedAlias {{ {PAGE} }}",
    f"Item {{ PinnedAlias {{ {PAGE} }} }}",
    f"ListView {{ property string slot: 'delegate'\ndelegate: {PAGE}\nComponent.onCompleted: this[slot].createObject(root) }}"])
def test_an_open_page_from_a_property_gets_the_change(app, line, edit):
    write_app(app, f"import QtQuick.Controls 2.15\nItem {{ id: root\n{line} }}", {
        "Book.qml": "import QtQuick 2.15\nItem { property alias pageComponent: store.page; property alias delegate: store.page\nQtObject { id: store; property Component page } }",
        "Pinned.qml": "import QtQuick 2.15\nListView { Component.onCompleted: delegate.createObject(parent) }",
        "PinnedAlias.qml": "import QtQuick 2.15\nListView { id: list; default property alias row: list.delegate\nComponent.onCompleted: row.createObject(parent) }"})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["old"]
        save(check, app, "main.qml", *edit)
        assert check.read_texts() == ["new"]


@pytest.mark.parametrize(("key", "base", "card", "old", "new"), [
    ("highlight", "property alias highlight: title.font.bold; font.weight: Font.Light", "", "Font.Light", "Font.Normal"),
    ("thickness", "property alias thickness: title.font.weight; font.bold: false", "", "false", "!true"),
    ("heading", "property alias heading: title.text", "text: 'old'", "'old'", "'new'"),
    ("text", "property alias heading: title.text", "heading: 'old'", "'old'", "'new'"),
    ("caption", "property alias heading: title.text; property alias caption: title.text", "heading: 'old'", "'old'", "'new'")])
@pytest.mark.parametrize("line", ["Loader { Component.onCompleted: setSource('Card.qml', VALUES) }", "Component { id: page; Card {} } Component.onCompleted: page.createObject(root, VALUES)"])
def test_code_gives_a_first_value_under_another_name(app, line, key, base, card, old, new):
    value = {"highlight": "true", "thickness": "Font.Black"}.get(key, "'set'")
    write_app(app, f"Item {{ id: root\n{line.replace('VALUES', f'{{ {key}: {value} }}')} }}", {
        "Heading.qml": f"import QtQuick 2.15\nText {{ id: title; font.letterSpacing: 2; {base} }}", "Card.qml": f"import QtQuick 2.15\nHeading {{ {card} }}"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "Card.qml" if card else "Heading.qml", old, new) == f"opened again: code gives {key} to an object that it makes"
        assert save(check, app, "Heading.qml", "letterSpacing: 2", "letterSpacing: 3") == HOT


@pytest.mark.parametrize("use", ["Binding { target: label; property: 'text'; value: 'set' }", "Text { text: label.text }",
                                 "Text { function read(value = label.text) { return value }\ntext: read() }"])
def test_a_component_uses_the_id_of_a_row(app, use):
    write_app(app, "Item { Repeater { model: 1; delegate: Item { Text { id: label; text: 'old'; color: 'white' } Compact {} } } }", {
        "Compact.qml": f"import QtQuick 2.15\nItem {{ {use} }}"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", *STRUCTURE).startswith("opened again: ")


@pytest.mark.parametrize("code", ["Component.onCompleted: first = text", "onTextChanged: if (!first) first = text", "property string shown: text; onShownChanged: if (!first) first = shown",
                                  "function start(value = text) { first = value } Component.onCompleted: start()",
                                  "property string key: 'text'\nfunction start(value = title[key]) { first = value } Component.onCompleted: start()"])
def test_code_reads_a_value_that_an_alias_sets_after_the_update(app, code):
    write_app(app, "Item { Loader { id: pane; active: false; sourceComponent: Card { heading: 'old' } } }", {
        "Card.qml": f"import QtQuick 2.15\nText {{ id: title; property alias heading: title.text; property string first\n{code} }}"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT
        check.evaluate("pane.active = true")
        # The new card first had the old value, thus the app opens again.
        check.wait_until(lambda: not check.evaluate("pane.active"), "a new start")
        check.evaluate("pane.active = true")
        assert check.evaluate("pane.item.first") == "new"


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r", "\u2028", "\u2029"])
def test_a_text_can_go_on_in_the_next_line(end):
    assert read_escapes(f"bin\\{end}ding") == "binding"


def test_a_state_keeps_hot_updates_of_other_values(app):
    write_app(app, "Item { Text { id: title; text: 'old' }\nRectangle { border.width: 2; width: 5 } states: State { PropertyChanges { target: title; opacity: 0.5 } } }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT
        assert save(check, app, "main.qml", "width: 5", "width: 6") == HOT


@pytest.mark.parametrize("line", ["var platform = Qt; platform.include('parts.inc')", "Qt['include']('parts.inc')", "(Qt).include('parts.inc')"])
def test_a_script_that_loads_another_one_in_its_own_way_can_give_a_binding(app, line):
    write_app(app, "Item { id: root; property string word: 'first'; Text { id: label; text: 'old' } Component.onCompleted: label.text = Logic.follow(root) }", {
        "logic.js": line, "parts.inc": "function follow(page) { return Qt.binding(function() { return page.word }) }"})
    app.change("app/main.qml", "Item {", 'import "logic.js" as Logic\nItem {')
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")


@pytest.mark.skipif("qt.version == 5", reason="Qt 6 has this syntax")
def test_a_binding_through_an_optional_key_stays(app):
    write_app(app, "Item { property string word: 'first'; Text { id: label; text: 'old' } Component.onCompleted: label.text = Qt?.['binding'](function() { return word }) }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.read_texts() == ["next"]


def test_an_app_with_a_binding_from_code_still_updates_its_code(app):
    write_app(app, "Item { property int size: 80\nproperty int sum: 0\nRectangle { id: badge }\nfunction add() { sum += 1 }\n"
              "Component.onCompleted: badge.width = Qt.binding(function() { return size }) }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "+= 1", "+= 2") == HOT
        assert check.evaluate("(add(), size = 90, [sum, badge.width].join())") == "2,90"


@pytest.mark.parametrize("name", ["font.pixelSize", "anchors.leftMargin", "Layout.preferredWidth"])
@pytest.mark.parametrize("item", ["row.children[0]", "label"])
def test_an_update_keeps_a_binding_in_a_group(app, name, item):
    write_app(app, "import QtQuick.Layouts 1.15\nItem { property int size: 17; property var other: Item {} "
              f"RowLayout {{ id: row; Text {{ id: label; {name}: 14 }} }} Component.onCompleted: {item}.{name} = Qt.binding(function() {{ return size }}) }}", {})
    with open_hidden(app.folder) as check:
        assert check.evaluate(f"label.{name}") == 17
        assert save(check, app, "main.qml", ": 14", ": 15") == f"opened again: code can give {name} a binding"
        check.evaluate("size = 21")
        assert check.evaluate(f"label.{name}") == 21


def test_a_part_with_a_binding_from_code_stays(app):
    write_app(app, "Item { property string word: 'first'; Loader { id: ld; sourceComponent: Item { height: 10; Text { text: 'old' } } } "
              "Component.onCompleted: ld.item.children[0].text = Qt.binding(function() { return word }) }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "height: 10", "height: 10; property int more").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.read_texts() == ["next"]


@pytest.mark.parametrize("change", [("text: 'old'", "text: 'new'"), ("height: 10", "height: 10; property int more")])
@pytest.mark.parametrize("item", ["rows.itemAt(0)", "children[0].children[0]"])
def test_a_new_row_does_not_lose_a_binding_from_code(app, item, change):
    write_app(app, "Item { property string word: 'first'; Column { Repeater { id: rows; model: 1; Text { text: 'old'; height: 10 } } } "
              f"Component.onCompleted: {item}.text = Qt.binding(function() {{ return word }}) }}", {})
    with open_hidden(app.folder) as check:
        assert check.read_texts() == ["first"]
        assert save(check, app, "main.qml", *change).startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.read_texts() == ["next"]


@pytest.mark.parametrize("before", ["ld.setSource('Card.qml', {})", "void 0"])
@pytest.mark.parametrize("now, value", [("{ text: Qt.binding(function() { return word }) }", "next"), ("{ text: word }", "first"), ("{ ['ti' + 'tle']: word }", "first")])
def test_a_first_value_wins_over_an_older_update(app, before, now, value):
    write_app(app, f"Item {{ property string word: 'first'; Card {{}} Loader {{ id: ld }} function go() {{ {before} }} }}",
              {"Card.qml": "import QtQuick 2.15\nText { property string title: ''; text: 'old' + title }"})
    edit = ("title: ''", "title: 'new'") if "'ti'" in now else ("text: 'old' + title", "text: 'new'")
    with open_hidden(app.folder) as check:
        if before == "void 0" or edit[0] != "title: ''":
            assert save(check, app, "Card.qml", *edit) == HOT
        save(check, app, "main.qml", before, f"ld.setSource('Card.qml', {now})")
        check.evaluate("go()")
        shown = "ld.item.title" if "'ti'" in now else "ld.item.text"
        assert check.evaluate(shown) == "first"
        check.evaluate("word = 'next'")
        assert check.evaluate(shown) == value


def test_an_item_that_moves_does_not_lose_a_binding_from_code(app):
    # With parents that are more alike, the order of these is not known, and the app opens again for that.
    word, row, column = "Text { text: 'old' }", "Row { spacing: 1\npadding: 2\nopacity: 0.5\n", "Column { Item { width: 1\nheight: 2\nscale: 2 } "
    write_app(app, f"Item {{ id: root\nproperty string word: 'first'\n{row}{word} }}\n{column}}}\n"
              "Component.onCompleted: (children[0].children[0] || children[1].children[1]).text = Qt.binding(function() { return word }) }", {})
    text = (app.folder / "app/main.qml").read_text()
    with open_hidden(app.folder) as check:
        app.write("app/main.qml", text.replace(word, "").replace(column, column + word))
        check.wait_until(lambda: len(check.updates) > 1, "No update")
        check.evaluate("word = 'next'")
        assert check.read_texts() == ["next"]


def test_a_binding_from_a_handler_wins_over_the_same_save(app):
    write_app(app, "Item { property string word: 'first'\nproperty bool use: false\nonUseChanged: if (use) label.text = Qt.binding(function() { return word })\n"
              "Text { id: label\ntext: 'old' } }", {})
    text = (app.folder / "app/main.qml").read_text()
    with open_hidden(app.folder) as check:
        app.write("app/main.qml", text.replace("false", "word.length > 0").replace("'old'", "'new'"))
        check.wait_until(lambda: len(check.updates) > 1, "No update")
        assert check.evaluate("label.text") == "first"
        check.evaluate("word = 'next'")
        assert check.evaluate("label.text") == "next"


@pytest.mark.parametrize("words, value", [
    ("label.text = Qt.binding(give.bind(root, '$'))", "label$first,label$next,0"),
    ("const view = { get current() { reads++; return label } }\nview.current.text = Qt.binding(function() { return word })", "first,next,1"),
    ("try { label.text = Qt.binding(function() { return word }, 1) } catch (error) { reads = 7 }", "old,old,7"),
])
def test_code_gives_a_binding_as_in_qt(app, words, value):
    write_app(app, "Item { id: root\nobjectName: 'root'\nproperty string word: 'first'\nproperty int reads\nText { id: label\nobjectName: 'label'\ntext: 'old' }\n"
              f"function give(sign) {{ return this.objectName + sign + word }}\nComponent.onCompleted: {{ {words} }} }}", {})
    with open_hidden(app.folder) as check:
        assert check.evaluate("[label.text, (word = 'next', label.text), reads].join()") == value


def test_a_binding_that_ran_many_times_does_not_slow_a_save(app):
    write_app(app, "Item { property int offset\nItem { id: one }\nItem { id: two }\nColumn { Repeater { model: 50; Text { text: index; color: 'red' } } }\n"
              "Component.onCompleted: { var position = Qt.binding(function() { return offset })\none.x = position\ntwo.x = position }\n"
              "function advance() { for (var at = 0; at < 50000; at++) offset++ } }", {})
    with open_hidden(app.folder) as check:
        check.evaluate("advance()")
        assert check.evaluate("[one.x, two.x].join()") == "50000,50000"
        start = perf_counter()
        save(check, app, "main.qml", "'red'", "'blue'")
        assert perf_counter() - start < 1.5
        assert check.evaluate("String(children[2].children[0].color)") == "#0000ff"


@pytest.mark.parametrize("name", ["width", "Layout.preferredWidth"])
def test_an_item_comes_and_goes_beside_a_binding_from_code(app, name):
    write_app(app, "import QtQuick.Layouts 1.15\nItem { property int size: 80\nTextInput { id: field }\nRowLayout { Rectangle { id: badge } }\n"
              f"Component.onCompleted: badge.{name} = Qt.binding(function() {{ return size }})\nColumn {{ Text {{ text: 'old' }} }} }}", {})
    with open_hidden(app.folder) as check:
        check.evaluate("(field.forceActiveFocus(), field.text = 'Ana')")
        assert save(check, app, "main.qml", "'old' }", "'old' } Text { text: 'new' }") == HOT
        assert check.read_texts() == ["Ana", "old", "new"]
        assert save(check, app, "main.qml", "Text { text: 'old' }", "") == HOT
        check.evaluate("size = 130")
        assert check.evaluate(f"[field.text, field.activeFocus, badge.{name}].join()") == "Ana,true,130"


def test_a_module_gives_no_warning(app):
    write_app(app, "import 'logic.mjs' as Logic\nItem { property int b: Logic.twice(4) }", {"logic.mjs": "export function twice(value) { return value * 2 }"})
    messages = []
    old = QtCore.qInstallMessageHandler(lambda kind, context, words: messages.append(str(words)))
    try:
        with open_hidden(app.folder) as check:
            assert check.evaluate("b") == 8
            assert save(check, app, "logic.mjs", "* 2", "* 3") == HOT
            assert check.evaluate("b") == 12
    finally:
        QtCore.qInstallMessageHandler(old)
    assert not messages


def test_a_binding_for_an_id_of_another_file_wins(app):
    if qt.version == 5:
        pytest.skip("Qt 6 has this syntax")
    write_app(app, "Item { property string word: 'first'; Text { id: label; text: 'old' } Override {} }",
              {"Override.qml": "import QtQuick\nItem { Binding { label.text: word } }"})
    with open_hidden(app.folder) as check:
        assert check.evaluate("label.text") == "first"
        assert save(check, app, "main.qml", "'old'", "'new'").startswith("opened again: ")
        check.evaluate("word = 'next'")
        assert check.evaluate("label.text") == "next"


@pytest.mark.parametrize("code", ["Component.onCompleted: label.text = word", "width: Qt.platform.os === 'none' ? 1 : 2"])
def test_other_code_does_not_stop_an_update(app, code):
    write_app(app, f"Item {{ property string word: 'first'; Item {{ id: other }} Text {{ id: label; text: 'old' }} {code} }}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT
        assert check.evaluate("label.text") == "new"


def test_an_update_that_stops_before_its_first_change_keeps_what_the_page_saves(app, tmp_path):
    write_app(app, "import fbx.application 1.0\nItem { property string title: kept.draft; Settings { id: kept; property string draft: 'none' } "
              "Component.onDestruction: kept.draft = title; Box { Text { text: 'user' } } }", {"Box.qml": "import QtQuick 2.15\nItem {}"})
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.evaluate("title = 'Ana'")
        assert save(check, app, "Box.qml", "Item {}", "Item { Text { text: 'new' } }") == "opened again: its place between other items is not known"
        check.wait_until(lambda: check.evaluate("title") == "Ana", "The page saved nothing")


def test_a_page_that_goes_away_saves_nothing_of_half_an_update(app, tmp_path):
    write_app(app, "import fbx.application 1.0\nItem { property string title: 'old'; property alias saved: kept.draft; "
              "Settings { id: kept; property string draft } Component.onDestruction: kept.draft = title; Rectangle { color: 'red' } }", {})
    good = (app.folder / "app/main.qml").read_text()
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.evaluate("title = saved = 'Ana'")
        app.write("app/main.qml", good.replace("'old'", "'bad'").replace("'red'", "missing.color"))
        check.wait_until(lambda: len(check.updates) == 2, "No update")
        assert check.updates[-1].startswith("opened again: ") and "missing" in check.updates[-1]
        check.wait_until(lambda: check.evaluate("[title, saved].join()") == "bad,Ana", "The half update stays")
        # What a page saves while it closes for another reason, stays.
        check.evaluate("title = 'Eva'")
        check.press(Qt.Key_F5)
        check.wait_until(lambda: len(check.updates) == 3, "No new start")
        check.wait_until(lambda: check.evaluate("saved") == "Eva", "The old page saved nothing")
        # So does what it saves when the preview closes.
        check.evaluate("title = 'Zoe'")
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.wait_until(lambda: check.evaluate("saved") == "Zoe", "The saved value is gone")


def test_an_update_that_changes_nothing_keeps_what_the_page_saves(app, tmp_path):
    """The Loader sets the width, which the preview finds before its first change."""
    write_app(app, "import fbx.application 1.0\nItem { property string title; property alias saved: kept.draft; "
              "Settings { id: kept; property string draft } Component.onDestruction: if (title) kept.draft = title; Loader { width: 200; source: 'Card.qml' } }",
              {"Card.qml": "import QtQuick 2.15\nItem { width: 100 }"})
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.evaluate("saved = 'previous'")
        check.evaluate("title = 'Ana'")
        assert save(check, app, "Card.qml", "100", "110") == "opened again: what is around it can set its width"
        check.wait_until(lambda: check.evaluate("saved") == "Ana", "The old page saved nothing")
    with open_hidden(app.folder, tmp_path / "data") as check:
        check.wait_until(lambda: check.evaluate("saved") == "Ana", "The saved value is gone")
        check.take_picture(tmp_path / "picture.png")


def test_ids_in_components_do_not_tell_neighbors_apart(app):
    row = "Row { Text { text: '%s' } Loader { sourceComponent: TextInput { id: editor; width: 100; height: 20 } } }"
    write_app(app, f"Column {{ {row % 'Name'} {row % 'City'} }}", {})
    with open_hidden(app.folder) as check:
        text = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", text.replace("'Name'", "'#'").replace("'City'", "'Name:'").replace("'#'", "'City:'"))
        check.wait_until(lambda: len(check.updates) > 1, "No answer")
        assert check.updates[-1] == "opened again: objects of main.qml:2 can have changed their order"


@pytest.mark.parametrize("view, place", [
    ("ListView { orientation: ListView.Horizontal; layoutDirection: Qt.RightToLeft; model: 20; delegate: Text { width: 50; text: index }", -350),
    ("Flickable { contentWidth: 1000; leftMargin: 120; Text { text: 'wide' }", -50),
])
def test_a_view_that_scrolls_below_zero_keeps_its_place(app, view, place):
    write_app(app, f"Item {{ property var view: children[0].children[0]; Item {{ {view} width: 100; height: 100 }} }} }}", {})
    app.write("preview/State.qml", "import QtQuick 2.15\nItem { property var app; signal restored(); function read() { return String(app.view.contentX) } "
              "function restore(text) { app.view.contentX = Number(text); restored() } }")
    app.configure(keeper="preview/State.qml")
    with open_hidden(app.folder) as check:
        check.evaluate(f"view.contentX = {place}")
        save(check, app, "main.qml", "; Item {", "; Item { property int more: 1; ")
        assert check.evaluate("view.contentX") == place


def test_other_first_values_do_not_stop_an_update(app):
    write_app(app, "Item { Component { id: card; Card {} } Component.onCompleted: card.createObject(this, { 'width': 90 }) }",
              {"Card.qml": "import QtQuick 2.15\nText { text: 'old'; opacity: 0.5 }"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "Card.qml", "'old'", "'new'") == HOT
        assert save(check, app, "Card.qml", "0.5", "0.6") == HOT
        assert check.read_texts() == ["new"]


@pytest.mark.parametrize("key", [Qt.Key_Backspace, Qt.Key_A])
def test_an_empty_text_is_a_state_too(app, key):
    write_app(app, "Item { property alias text: field.text; property int restores; TextInput { id: field; focus: true; text: 'Paris' } }", {})
    app.write("preview/State.qml", KEEPER.replace("signal restored()", "signal restored()\n\tonRestored: app.restores++"))
    app.configure(keeper="preview/State.qml")
    with open_hidden(app.folder) as check:
        check.evaluate("children[0].selectAll()")
        check.press(key)
        typed = check.evaluate("text")
        assert typed == ("a" if key == Qt.Key_A else "")
        save(check, app, "main.qml", "property int restores", "property int more; property int restores")
        assert check.evaluate("[text, restores].join()") == f"{typed},1"
        check.press(Qt.Key_F5)
        check.wait_until(lambda: len(check.updates) == 3, "No new start")
        assert check.evaluate("[text, restores].join()") == f"{typed},1"


def test_a_new_part_does_not_handle_the_old_values(app):
    write_app(app, "Item { property string title: 'old'; property string log; Item {} }", {})
    with open_hidden(app.folder) as check:
        text = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", text.replace("'old'", "'new'").replace("Item {} }", "Item { Text { text: title; onTextChanged: log += text } } }"))
        check.wait_until(lambda: len(check.updates) > 1, "No answer")
        assert check.updates[-1] == "opened again: code of Text in Text of main.qml runs on its own"
        assert check.evaluate("log") == "new"


def test_a_new_part_has_the_new_values(app):
    write_app(app, "Item { property string title: 'old'; Item {} }", {})
    with open_hidden(app.folder) as check:
        text = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", text.replace("'old'", "'new'").replace("Item {} }", "Item { Text { text: title } } }"))
        check.wait_until(lambda: len(check.updates) > 1, "No answer")
        assert check.updates[-1] == HOT
        assert check.evaluate("children[0].children[0].text") == "new"


@pytest.mark.parametrize("binding", ["Binding on text { value: title }", "Binding on text { value: title; when: isOn }", "Binding { target: label; property: 'text'; value: title }"])
def test_a_binding_on_a_value_still_wins(app, binding):
    write_app(app, f"Item {{ property string title: 'parent'; property bool isOn: true; Text {{ id: label; text: 'default'; {binding} }} }}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'default'", "'edited'") != HOT
        assert check.evaluate("label.text") == "parent"


def test_a_comment_in_an_alias_does_not_hide_it(app):
    write_app(app, "Item { property string title: 'parent'; Card { label: title } }",
              {"Card.qml": "import QtQuick 2.15\nItem { property alias label: box. /* a. note */ text; Text { id: box; text: 'default' } }"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "Card.qml", "'default'", "'edited'") != HOT
        assert check.evaluate("children[0].label") == "parent"


def test_the_objects_of_the_app_are_made_one_time(app):
    class Ticket(QtCore.QObject):
        made = 0

        def __init__(self, parent=None):
            super().__init__(parent)
            Ticket.made += 1

    QtQml.qmlRegisterType(Ticket, "Tickets", 1, 0, "Ticket")
    write_app(app, "import Tickets 1.0\nItem { Ticket {} }", {})
    with open_hidden(app.folder):
        assert Ticket.made == 1


def test_a_state_keeper_that_cannot_start_keeps_what_a_person_typed(app):
    write_app(app, "TextInput { text: 'first' }", {})
    app.write("preview/State.qml", KEEPER)
    app.configure(keeper="preview/State.qml")
    with open_hidden(app.folder) as check:
        check.evaluate("text = 'Ana'")
        app.change("preview/State.qml", "property var app", "property var app; required property int size")
        check.wait_until(lambda: check.problem, "No card")
        assert check.problem["message"] == "Required property size was not initialized"
        assert check.evaluate("text") == "Ana"


def test_files_of_a_test_are_not_a_part_of_the_app(app):
    write_app(app, "Item {}", {"broken.test.qml": "Item {"})
    with open_hidden(app.folder) as check:
        assert not check.problem


@pytest.mark.parametrize(("code", "value", "done"), [
    ("Item { Component.onCompleted: parent.b = parent.a }", 2, HOT),
    ("onAChanged: b++", 0, "opened again: onAChanged ran with an old value"),
    # Through another binding, and another file.
    ("property int d: a * 3; onDChanged: if (!b) b = d", 6, "opened again: onDChanged ran with an old value"),
    ("Watcher {}", 2, "opened again: onTextChanged ran with an old value"),
])
def test_a_page_that_opens_after_an_update_never_starts_with_an_old_value(app, code, value, done):
    write_app(app, f"Item {{ Loader {{ id: late; active: false; sourceComponent: Component {{ Item {{ property int a: 1; property int b; {code} }} }} }} }}",
              {"Watcher.qml": "import QtQuick 2.15\nText { text: parent.a; onTextChanged: if (!parent.b) parent.b = Number(text) }"})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "a: 1", "a: 2") == HOT
        check.evaluate("late.active = true")
        check.wait_until(lambda: check.updates[-1] == done, "The page keeps the old value")
        check.evaluate("late.active = true")
        assert check.evaluate("[late.item.a, late.item.b].join()") == f"2,{value}"


@pytest.mark.parametrize("code", [
    "property string key: 'text'; property int size: this[key].length; onSizeChanged: if (!first) first = size",
    "onWidthChanged: if (!first) first = width",
    "Connections { target: label; function onImplicitWidthChanged() { if (!label.first) label.first = label.implicitWidth } }",
    "property real size: this['implicitWidth']; onSizeChanged: if (!first) first = size",
])
def test_a_late_page_that_measures_its_text(app, code):
    # The `text` of another object has nothing to do with the size.
    write_app(app, f"Item {{ Item {{ property string text: 'side' }} Loader {{ id: late; active: false; sourceComponent: Component {{ Text {{ id: label; property real first; text: 'abc'; {code} }} }} }} }}", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'abc'", "'a longer text'") == HOT
        check.evaluate("late.active = true")
        check.wait_until(lambda: check.updates[-1].endswith("ran with an old value"), "The page keeps the old size")
        check.evaluate("late.active = true")
        assert check.evaluate("late.item.first === (late.item.size || late.item.width)")


def test_rows_that_come_after_an_update_need_no_new_start(app):
    write_app(app, "ListView { width: 50; height: 50; model: 99; delegate: Text { property int seen; height: 20; text: 'old'; Component.onCompleted: seen = index } }", {})
    with open_hidden(app.folder) as check:
        assert save(check, app, "main.qml", "'old'", "'new'") == HOT
        assert check.evaluate("(contentY = 900, itemAt(5, 910).text + itemAt(5, 910).seen)") == "new45"
        # The preview hears of a late error only after the code of the app.
        QtTest.QTest.qWait(200)
        assert check.updates[-1] == HOT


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
     "(children[0].text = 'a', children[1].text = 'b')", "children[0].text + children[1].text", "", "opened again: objects of main.qml:2 can have changed their order"),
    ("Item { TextInput { property string field: 'name'; width: 10 } TextInput { property string field: 'city'; width: 20 } }",
     "'name'; width: 10 } TextInput { property string field: 'city'; width: 20", "'city'; width: 21 } TextInput { property string field: 'name'; width: 11",
     "(children[0].text = 'Ana', children[1].text = 'Paris')", "children[0].text + children[1].text", "", "opened again: objects of main.qml:2 can have changed their order"),
    # As likely as two changed labels.
    ("Item { Row { Text { text: 'Name' } TextInput {} } Row { Text { text: 'City' } TextInput {} } }", "'Name' } TextInput {} } Row { Text { text: 'City'",
     "'City:' } TextInput {} } Row { Text { text: 'Name:'", "(children[0].children[1].text = 'Ana', children[1].children[1].text = 'Paris')",
     "children[0].children[1].text + children[1].children[1].text", "", "opened again: objects of main.qml:2 can have changed their order"),
    ("Item { children: [TextInput { property string field: 'name' }, TextInput { property string field: 'city' }] }",
     "'name' }, TextInput { property string field: 'city'", "'city' }, TextInput { property string field: 'name'",
     "(children[0].text = 'Ana', children[1].text = 'Paris')", "children[0].text + children[1].text", "", "opened again: objects of main.qml:2 can have changed their order"),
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


@pytest.mark.parametrize("kind", ["CheckDelegate", "SwitchDelegate", "RadioDelegate", "CheckBox", "Button"])
def test_controls_that_changed_places_do_not_swap_their_state(app, kind):
    write_app(app, f"import QtQuick.Controls 2.15\nColumn {{ {kind} {{ text: 'Mail'; checkable: true; autoExclusive: false }} {kind} {{ text: 'Chat'; checkable: true; autoExclusive: false }} }}", {})
    with open_hidden(app.folder) as check:
        check.evaluate("children[0].checked = true")
        text = (app.folder / "app/main.qml").read_text()
        app.write("app/main.qml", text.replace("'Mail'", "'-'").replace("'Chat'", "'Mail!'").replace("'-'", "'Chat!'"))
        check.wait_until(lambda: len(check.updates) > 1, "No answer")
        assert check.updates[-1] == "opened again: objects of main.qml:3 can have changed their order"
        assert check.evaluate("[children[0].checked, children[1].checked].join()") == "false,false"


def test_a_save_that_is_half_wrong_changes_nothing_hot(app):
    write_app(app, "Item { property int n: 10; Text { text: String(n) } }", {})
    with open_hidden(app.folder) as check:
        page = check.page
        assert save(check, app, "main.qml", "n: 10; Text { text: String(n)", "n: 20; Text { text: missingName") == "opened again: a value cannot change: ReferenceError: missingName is not defined"
        assert check.page is not page
        assert check.evaluate("[n, children[0].text].join()") == "20,"


def test_thousands_of_equal_items_are_compared_fast():
    def read(text):
        doc = read_first("a.qml", "import QtQuick 2.15\nItem {\n" + "Text { text: 'a' }\n" * 3000 + text + "}\n")
        return Version({"a.qml": doc}, lambda _: {"a"})

    old, new = read("Text { text: 'b' }\n"), read("Text { text: 'c' }\n")
    start = perf_counter()
    change = Comparison("a.qml", old, new, PARTS)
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


def test_a_cleared_field_waits_for_the_state_keeper(app):
    write_app(app, "Item { property var entry: children[0].children[0]; Item { TextInput { text: 'Paris' } } TextInput { id: next } }", {})
    app.write("preview/State.qml", "import QtQuick 2.15\nItem { property var app; signal restored(); "
              "function read() { return JSON.stringify(app.entry.text) } function restore(text) { app.entry.text = JSON.parse(text); restored() } }")
    app.configure(keeper="preview/State.qml")
    with open_hidden(app.folder) as check:
        check.evaluate("(entry.forceActiveFocus(), entry.selectAll())")
        check.press(Qt.Key_Backspace)
        check.evaluate("next.forceActiveFocus()")
        assert save(check, app, "main.qml", "Item { TextInput", "Item { property int more: 1; TextInput") != HOT
        assert check.evaluate("entry.text") == ""


@pytest.mark.parametrize("draft", ["eva", ""])
def test_what_a_person_types_after_a_late_restore_stays(app, draft):
    write_app(app, "Item { property bool isReady: false; property alias draft: field.text; TextInput { id: field } }", {})
    app.write("preview/State.qml", "import QtQuick 2.15\nItem { id: keeper; property var app; property var text: null; signal restored(); "
              "function read() { return app.draft } function restore(text) { keeper.text = text; finish() } "
              "function finish() { if (app.isReady && text !== null) { app.draft = text; text = null; restored() } } "
              "Connections { target: app; function onIsReadyChanged() { keeper.finish() } } }")
    app.configure(keeper="preview/State.qml")
    with open_hidden(app.folder) as check:
        check.evaluate("draft = 'Ana'")
        assert save(check, app, "main.qml", "Item {", "Item { property int one;") != HOT
        assert save(check, app, "main.qml", "isReady: false", "isReady: true") == HOT
        assert check.evaluate("draft") == "Ana"
        check.evaluate(f"draft = '{draft}'")
        assert save(check, app, "main.qml", "int one", "int two") != HOT
        assert check.evaluate("draft") == draft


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
    assert "VifRuntime" in marked


def test_a_file_that_ends_anywhere_is_refused_or_read():
    for read, text in ((read_qml, MAIN), (read_script, LIB)):
        for at in range(len(text)):
            for cut in (text[:at], text[at:]):
                try:
                    doc = read(cut)
                except Unreadable:
                    continue
                mark("a.qml", read_first("a.qml", cut)) if doc.root else mark("a.js", doc)
