.pragma library

// Runs in the app. The preview calls it in its own engine, or through the QML debugger of a program.

// All the scripts of an engine share the object `JSON`, and it takes new members. A second copy of this file must find the values of the first one.
var shared = JSON.qmlPreview || (JSON.qmlPreview = {
	readTexts: readTexts, show: show, takePicture: takePicture, press: press, keep: keep, askKeeper: askKeeper, readPlace: readPlace, setPlace: setPlace,
	open: open, openScript: openScript, update: update
});

function findScreen(page) {
	var item = page.contentItem || page;

	while (item.parent) item = item.parent;

	return item;
}

function create(url, parent, values) {
	var component = Qt.createComponent(url);
	var made = component.createObject(parent || null, values || {});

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

// Hot updates. `hot.py` puts the calls of `open` and `openScript` in the files of the app, and writes the jobs.

// Late objects come from the files that the engine read before an update, thus they also need the jobs of that update.
var updates = [];
var units = {};
var scripts = {};
var counts = {};

// Each component gives us one unit for each of its objects trees: its root, and a function that runs code as if it stood in the file.
function open(root, name, file, uids, version) {
	var unit = { root: root, name: name, file: file, uids: uids, version: version, made: {} };

	units[file] = findLive(file).concat(unit);
	catchUp(function () { return prepare(unit); });
}

function openScript(file, version, run) {
	if (!counts[file]) counts[file] = create(Qt.resolvedUrl("Count.qml"));

	var made = {};
	var script = { file: file, version: version, run: run, made: made, get codes() { return counts[file].count, made; } };

	scripts[file] = (scripts[file] || []).concat(script);
	catchUp(function () { return prepare(script); });

	return script;
}

function catchUp(prepareAll) {
	try {
		runAll(prepareAll());
	} catch (error) {
		// The preview reads this, and opens the app again.
		throw Error("qml-preview: " + error.message);
	}
}

// A deleted object has no properties any more.
function findLive(file) {
	return (units[file] || []).filter(function (unit) { return unit.root[unit.name]; });
}

function runAll(work) {
	// A new value can call a new function.
	work.sort(function (a, b) { return a.order - b.order; }).forEach(function (job) { job.run(); });
}

// The work of all the updates that this unit or script does not have yet. Each job first reads its code, thus an error comes before a change.
function prepare(owner) {
	var work = [];

	updates.forEach(function (update) {
		if (update.version <= owner.version) return;
		(update.files[owner.file] || []).forEach(function (job) {
			if (!owner.uids || owner.uids.indexOf(job.uid) >= 0) work.push({ order: job.do === "set" ? 1 : job.do === "make" ? 2 : 0, run: jobs[job.do](owner, job, update) });
		});
		owner.version = update.version;
	});

	return work;
}

function run(unit, code) {
	return unit.root[unit.name].run(code);
}

function find(unit, place) {
	var object = unit.made[place.uid] || run(unit, "typeof " + place.id + " === 'undefined' ? null : " + place.id);

	if (!object) throw Error(place.id + " is not there");

	return object;
}

// Code in a file first finds an id, and here it first finds a property of its object.
function read(unit, job, code) {
	var object = find(unit, job);

	job.names.forEach(function (name) {
		if (name in object && object[name] !== run(unit, name)) throw Error(name + " is an id and a property");
	});

	return run(unit, "(function (_qo) { with (_qo) { return (" + code + "\n); } })")(object);
}

var jobs = {
	set: function (unit, job) {
		var object = find(unit, job);

		if (object === unit.root && /^(width|height)$/.test(job.path) && object.parent && ("sourceComponent" in object.parent || "initialItem" in object.parent)) {
			throw Error("the " + object.parent.toString().split("(")[0] + " around it can set its " + job.path);
		}

		return read(unit, job, "function () { " + job.code + " }");
	},
	code: function (unit, job) {
		var code = job.isHandler ? job.code : read(unit, job, job.code);

		// Finds an error in the code before the handler runs.
		if (job.isHandler) run(unit, "(function () { return " + code + "\n; })");

		return function () {
			var codes = Object.assign({}, unit.root[unit.name]);

			codes[job.key] = code;
			unit.root[unit.name] = codes;
		};
	},
	script: function (script, job) {
		var code = script.run("(" + job.code + ")");

		return function () { script.made[job.name] = code; };
	},
	make: function (unit, job, update) {
		var parent = find(unit, job);
		var old = job.drop && find(unit, job.drop);

		if (job.name && !(parent[job.name] && parent[job.name].createObject)) throw Error(job.name + " is not a component");
		if (!job.name && (!isItem(parent) && !parent.contentItem || parent.insertItem)) throw Error("Its parent places its items itself");
		if (old && !unit.made[job.drop.uid] && !isItem(old)) throw Error("Only an item can go");

		// The keeper can put these back after a new start.
		if (old && update.hasKeeper && holdsWork(old)) throw Error("the changed part holds typed text or a scrolled view");

		return function () {
			if (!job.made) return remove(unit, job.drop.uid, old);

			var next = job.before.map(function (place) { return find(unit, place); }).concat(old || []).filter(isItem)[0];
			var place = job.name ? parent : next ? next.parent : parent.contentItem || parent;
			var hadFocus = old && hasFocus(old);
			var fresh = run(unit, "(function (_qt, _qp) { return Qt.createQmlObject(_qt, _qp, Qt.resolvedUrl(" + JSON.stringify(job.file) + ")); })")(job.text, place);

			if (job.name) {
				var x = parent.contentX;
				var y = parent.contentY;

				parent[job.name] = fresh.part;
				// A view goes to its start.
				if (parent.forceLayout) {
					parent.forceLayout();
					parent.contentX = x;
					parent.contentY = y;
				}
				return;
			}
			if (next && isItem(fresh)) moveBefore(fresh, next);
			if (old) remove(unit, job.drop.uid, old);
			unit.made[job.made] = fresh;
			if (hadFocus) fresh.forceActiveFocus();
		};
	}
};

function isItem(object) {
	return "childrenRect" in object;
}

function hasFocus(item) {
	return item.activeFocus || Array.prototype.some.call(item.children, hasFocus);
}

function holdsWork(item) {
	return "cursorPosition" in item && !item.readOnly && item.text !== "" || item.contentX > 0 || item.contentY > 0 || Array.prototype.some.call(item.children, holdsWork);
}

// Only C++ can change the order of the children. A `Repeater` does it for the items of its model.
function moveBefore(item, next) {
	var all = Array.prototype.slice.call(next.parent.children);
	var later = all.slice(all.indexOf(next)).filter(function (other) { return other !== item; });
	var mover = Qt.createQmlObject("import QtQuick 2.15; import QtQml.Models 2.15; Repeater { model: ObjectModel {} }", next.parent);

	[item].concat(later).forEach(function (other) { mover.model.append(other); });
	mover.destroy();
}

function remove(unit, uid, object) {
	if (unit.made[uid]) {
		delete unit.made[uid];
		// Qt deletes it later.
		if (isItem(object)) object.parent = null;
		object.destroy();
		return;
	}

	// QML refuses to destroy an object of a file. A `Container` deletes the items that leave it.
	var container = Qt.createQmlObject("import QtQuick 2.15; import QtQuick.Templates 2.15; Container {}", object.parent);

	object.parent = null;
	container.addItem(object);
	container.removeItem(object);
	container.destroy();
}

// Gives the reason why the app must open again, or an empty text.
function update(page, next) {
	try {
		updates.push(next);

		var work = [];

		Object.keys(next.files).forEach(function (file) {
			units[file] = findLive(file);
			units[file].concat(scripts[file] || []).forEach(function (owner) { work = work.concat(prepare(owner)); });
		});
		runAll(work);
		Object.keys(next.files).forEach(function (file) {
			if (counts[file]) counts[file].count++;
		});
		if (next.pictures.length) readPictures(page, next.pictures);
	} catch (error) {
		return error.message || String(error);
	}

	return "";
}

function readName(path) {
	return path.slice(path.lastIndexOf("/") + 1);
}

function readPictures(page, files) {
	var images = [];
	var names = files.map(readName);

	(function look(item) {
		// Qt 6 gives the address as it stands in the file. Two pictures with one name are both read, which is only more work.
		if (item.cache === true && names.indexOf(decodeURIComponent(readName(String(item.source)))) >= 0) images.push(item);
		Array.prototype.forEach.call(item.children, look);
	})(findScreen(page));
	// Qt keeps a picture as long as one item shows it.
	images.forEach(function (image) { image.cache = false; });
	findWindow(page).releaseResources();
	images.forEach(function (image) { image.cache = true; });
}
