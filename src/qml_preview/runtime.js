.pragma library

// Runs in the program of the app. The preview calls it through the QML debugger.

// All the scripts of an engine share the object `JSON`, and it takes new members. A second copy of this file must find the values of the first one.
var shared = JSON.qmlPreview || (JSON.qmlPreview = {
	readTexts: readTexts, show: show, takePicture: takePicture, press: press, keep: keep, askKeeper: askKeeper, readPlace: readPlace, setPlace: setPlace
});

function findScreen(page) {
	var item = page.contentItem || page;

	while (item.parent) item = item.parent;

	return item;
}

function create(url, parent, values) {
	var component = Qt.createComponent(url);
	var made = component.createObject(parent, values || {});

	if (!made) throw Error(component.errorString());

	return made;
}

function readTexts(page) {
	var texts = [];

	(function look(item) {
		if (!item.visible || item.opacity === 0) return;
		if (typeof item.text === "string" && item.text) texts.push(item.text);
		for (var at = 0; at < item.children.length; at++) look(item.children[at]);
	})(findScreen(page));

	return texts;
}

function show(page, problem) {
	if (!shared.cover) {
		shared.cover = create("qrc:/qml-preview/Cover.qml", findScreen(page));
		Qt.createQmlObject('import QtQuick 2.15; Shortcut { sequence: "Esc"; property var cover; enabled: !!cover && cover.isBroken; onActivated: cover.problem = null }', shared.cover).cover = shared.cover;
	}
	shared.cover.problem = problem;
}

// `isDone` tells when the file is there.
function takePicture(page, file) {
	shared.isDone = false;
	if (!findScreen(page).grabToImage(function (picture) { shared.isDone = picture.saveToFile(file); })) throw Error("No picture");
}

function press(page, key) {
	if (!shared.keys) shared.keys = Qt.createQmlObject("import QtQuick 2.15; import QtTest 1.15; Item { property var event: TestEvent {} }", findScreen(page));
	shared.keys.event.keyClick(key, Qt.NoModifier, -1);
}

function keep(page, url) {
	shared.keeper = create(url, findScreen(page), { app: page });
}

function askKeeper(name, value) {
	return shared.keeper[name](value);
}

// The root object is a window, or an item in a window that the program made.
function findWindow(page) {
	if (page.visibility !== undefined) return page;
	if (!shared.finder) shared.finder = Qt.createQmlObject("import QtQuick 2.15; import QtQuick.Window 2.15; Item { property var found: Window.window }", page);

	return shared.finder.found;
}

function readPlace(page) {
	var window = findWindow(page);

	return { x: window.x, y: window.y, width: window.width, height: window.height, visibility: window.visibility };
}

function setPlace(page, place) {
	var window = findWindow(page);

	["x", "y", "width", "height", "visibility"].forEach(function (name) { window[name] = place[name]; });
}
