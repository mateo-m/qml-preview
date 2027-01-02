.pragma library

// Runs in the app. The preview calls it in its own engine, or through the QML debugger of a program.

// All the scripts of an engine share the object `JSON`, and it takes new members. A second copy of this file must find the values of the first one.
var isFirst = !JSON.vif || JSON.vif.isIdle;
var shared = !isFirst && JSON.vif || (JSON.vif = {
	readTexts: readTexts, show: show, takePicture: takePicture, press: press, keep: keep, askKeeper: askKeeper, readPlace: readPlace, setPlace: setPlace,
	makeCodes: makeCodes, open: open, openScript: openScript, enter: enter, enterPaint: enterPaint, give: give, update: update,
	// False while an update runs: a new value must then be there at once.
	get isMoving() { return !still.count; }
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
		shared.cover = create("qrc:/vif/Cover.qml", findScreen(page));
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

function keep(page, url, problem) {
	shared.keeper = create(url, findScreen(page), { app: page });
	if (!isItem(shared.keeper)) throw problem;
	// Only a signal can connect.
	try { shared.keeper.restored.connect(function () { shared.isRestored = true; }); }
	catch (error) { throw problem; }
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

// Hot updates. `hot.py` puts the calls of `open`, `enter` and the others in the files of the app, and writes the jobs.

// Late objects come from the files that the engine read before an update, thus they also need the jobs of that update.
var updates = [];
var units = {};
var scripts = {};
// By file and name of a function or a constant. A binding that uses one also reads its count, thus it runs again when that one changes.
var counts = {};
// The names in `counts` whose code changed.
var changed = [];
// While the bindings of changed code run again, the function that one of them must not run again.
var isCounting = false;
var refused = "";
// While a new object gets the updates from before it.
var isLate = false;
var still = isFirst && makeCount();

function makeCount() {
	return create(Qt.resolvedUrl("Count.qml"));
}

// The new code of a component or a script. `run` runs code as if it stood in the file. A name with a "!" does more than to give a value.
function makeCodes(file, names, version, run) {
	var made = {};
	var codes = { file: file, version: version, run: run, made: made, start: clock };

	names.forEach(function (key) {
		var name = key.replace("!", "");
		var word = file + " " + name;

		Object.defineProperty(codes, name, { get: function () {
			var count = (counts[word] || (counts[word] = makeCount())).count;

			if (isCounting && name !== key) throw Error(refused = "a binding ran " + name.replace(/^(f|k\d+)_/, "") + "() already");

			return made[name];
		} });
	});

	return codes;
}

// `root` is the top object of a component or of an object in it that can come and go.
function open(root, name, uids) {
	var unit = root[name];

	unit.root = root;
	unit.name = name;
	unit.uids = uids;
	unit.parts = {};
	unit.firsts = {};
	units[unit.file] = findLive(unit.file).concat(unit);
	catchUp(unit);
}

function openScript(file, names, version, run) {
	var script = makeCodes(file, names, version, run);

	scripts[file] = (scripts[file] || []).concat(script);
	catchUp(script);

	return script;
}

function isFor(owner, job) {
	return !owner.uids || owner.uids.indexOf(job.uid) >= 0;
}

// A deleted object has no properties any more.
function findLive(file) {
	return (units[file] || []).filter(function (unit) { return unit.root[unit.name]; });
}

function catchUp(owner) {
	var next = updates.filter(function (update) {
		return update.version > owner.version && (update.files[owner.file] || []).some(function (job) { return isFor(owner, job); });
	});

	if (!next.length) return;

	var early = [];
	var reason = change(null, [owner], next);

	next.forEach(function (update) { early = early.concat(update.readers[owner.file].filter(function (trace) { return lastRun[trace] > owner.start; })); });
	// The preview reads this, and opens the app again. What opens now has no state to keep, thus its code must not work with the old values.
	if (reason || early.length) throw Error("vif: " + (reason || readTrace(early[0]) + " ran with an old value"));
}

// The code that ran, with the oldest version of it.
var ran = {};
// A number for each time that such code ran, and the last one of each.
var clock = 0;
var lastRun = {};
var canvases = [];

function list(items) {
	return Array.prototype.slice.call(items);
}

// A deleted object has no name.
function isObject(value) {
	return value !== null && typeof value === "object" && typeof value.objectName === "string";
}

function enter(name, version) {
	if (!(name in ran) || version < ran[name]) ran[name] = version;
	lastRun[name] = ++clock;
}

// By name, the values that the app gave to new objects, or null for values that do not say what the property then has.
var given = Object.create(null);
// No app opens so many pages in one call, and a list of data can have any number. After as many values of one name, each value counts as given.
var MOST = 100;

function note(name, value) {
	var values = name in given ? given[name] : given[name] = [];

	if (!values || values.indexOf(value) >= 0) return;
	if (value === null || typeof value === "object" || typeof value === "function" || values.length === MOST) given[name] = null;
	else values.push(value);
}

// Does not run a getter, because the code of the app must run as often as without us.
function readPlain(object, name) {
	var found = Object.getOwnPropertyDescriptor(object, name);

	return found && "value" in found ? found.value : null;
}

// `isSure` is true where only values can be. An object of Qt is a page in the other places, for example in `push(page)`.
function give(value, isSure, depth) {
	// An array of bytes has thousands of indexes, and no names.
	if (value === null || typeof value !== "object" || ArrayBuffer.isView(value)) return value;

	var isQt = "objectNameChanged" in value;

	if (!Array.isArray(value) && (isSure || !isQt)) {
		for (var name in value) note(name.split(".")[0], isQt || name.indexOf(".") >= 0 ? null : readPlain(value, name));
	}
	if (isQt || (depth || 0) > 3) return value;

	// `push([page, { title: "x" }])`, and `push({ item: page, properties: { title: "x" } })` of Controls 1.
	var length = readPlain(value, "length");

	if (typeof length === "number") {
		for (var at = 0; at < length && at < MOST; at++) give(readPlain(value, String(at)), false, (depth || 0) + 1);
	}
	give(readPlain(value, "properties"), false, (depth || 0) + 1);

	return value;
}

// Whether the code that made an object gave it the value that a job sets. It throws an error if nothing tells for sure.
function isGiven(unit, job, now) {
	var names = job.given.filter(function (name) { return name in given; });

	if (!names.length) return false;
	// What is around an object can also hide it or turn it off, thus the value of now does not tell what the code gave.
	if (job.isShared) throw Error("code gives " + names[0] + " to an object that it makes");
	// A new object has the value from before the first of its updates.
	if (isLate) job = unit.firsts[job.uid + job.path] || (unit.firsts[job.uid + job.path] = job);
	if (job.was && typeof now !== "object" && names.every(function (name) { return given[name]; })) {
		var was = unit.run(job.was);
		var values = names.reduce(function (all, name) { return all.concat(given[name]); }, []);
		// Qt rounds a number for a whole one, and changes a value of another type.
		var canBeDefault = values.some(function (value) { return typeof value !== typeof was || value === was || typeof was === "number" && !(Math.abs(value - was) >= 1); });

		if (now === was && !canBeDefault) return false;
		// Only the code that made a new object can have changed it.
		if (now !== was && isLate && values.indexOf(now) >= 0) return true;
	}
	throw Error("code gives " + names[0] + " to an object that it makes");
}

function enterPaint(canvas) {
	if (canvases.indexOf(canvas) < 0) canvases.push(canvas);
}

function find(unit, place) {
	var object = unit.parts[place.uid] || unit.run("typeof " + place.id + " === 'undefined' ? null : " + place.id);

	if (!object) throw Error(place.id + " is not there");

	return object;
}

// Code in a file first finds an id, and here it first finds a property of its object.
function read(unit, job, object) {
	job.names.forEach(function (name) {
		if (name in object && object[name] !== unit.run(name)) throw Error(name + " is an id and a property");
	});

	return unit.run("(function (_qo) { with (_qo) { return (" + job.code + "\n); } })")(object);
}

function readTrace(trace) {
	return trace.split("@")[0];
}

function refuseRun(owner, job) {
	if (job.trace in ran && ran[job.trace] <= owner.version) throw Error(readTrace(job.trace) + " ran already");
}

// The root object of the app.
var root = null;

// Whether something around an item sets its size or its place.
function hasOwner(object, name) {
	var parent = object.parent;

	if ("visibility" in object) return /^(x|y|width|height|visible)$/.test(name);
	if (!/^(x|y|width|height)$/.test(name) || !isItem(object)) return false;
	if (!parent || object === root) return true;
	if ("populate" in parent) return name === "x" || name === "y";
	if (parent.parent && parent.parent.contentItem === parent && "forceLayout" in parent.parent) return name === "x" || name === "y" || "rowSpacing" in parent.parent;

	return isLayout(parent) || "sourceComponent" in parent || "initialItem" in parent || "contentModel" in parent || "currentIndex" in parent && "count" in parent
		|| ["background", "contentItem", "header", "footer"].some(function (part) { return parent[part] === object; });
}

// Qt places what is in one of these only before it draws the next picture.
function isLayout(item) {
	return "layoutDirection" in item && !("forceLayout" in item) || "resizing" in item || "currentIndex" in item && "count" in item && !("currentItem" in item);
}

// Whether a property that is `now` took the value. Qt leaves the old value there when the new one has a wrong type, and rounds a number for a whole one.
function isTaken(name, now, value, isLiteral) {
	// They stay false as long as the item around this one is hidden or off.
	if (/^(visible|enabled)$/.test(name) && now === false && value === true) return true;
	if (typeof now === "number" || typeof now === "boolean") return typeof value === typeof now && (!isLiteral || value === now);
	if (typeof now === "string") return typeof value === "string" || typeof value === "number";
	// A color or an address. Objects of the app are not here, because a property that takes them also takes a text.
	if (now && typeof value === "string") return now.r === undefined || Qt.colorEqual(now, value);

	return value !== undefined && (value !== null || now === null);
}

// Each job first reads its code and refuses what is not sure, thus an error comes before a change. It gives a function that does the job.
var jobs = {
	set: function (unit, job) {
		var object = find(unit, job);
		var last = job.path.lastIndexOf(".") + 1;
		// `anchors` or `font`, which `read` finds as the file does.
		var holder = last ? unit.run("(function (_qo) { with (_qo) { return " + job.path.slice(0, last - 1) + "; } })")(object) : object;
		var name = job.path.slice(last);

		if (isGiven(unit, job, holder[name])) return function () {};
		if (hasOwner(object, job.path)) throw Error("what is around it can set its " + job.path);
		if (name === "text" && "cursorPosition" in object && !object.readOnly) throw Error("a person can change the text of an input");

		if (job.code) {
			var give = read(unit, job, object);
			var value = job.isLiteral ? give() : undefined;
		}

		var set = unit.run("(function (_qo, _qv) { _qo." + job.path + " = _qv; })");

		return function () {
			shared.isHalf = true;
			// Its code can count how many times it runs, thus Qt runs it, and not we.
			set(object, job.code ? job.isLiteral ? value : Qt.binding(function () { return value = give(); }) : undefined);
			if (job.code && !isTaken(name, holder[name], value, job.isLiteral)) throw Error(job.path + " cannot be " + value);
			if (/^source/.test(job.path) && object.status === 2) throw Error("a picture still loads");
		};
	},
	code: function (unit, job) {
		var code = job.isHandler ? job.code : read(unit, job, find(unit, job));

		refuseRun(unit, job);
		// Finds an error in the code before the handler runs.
		if (job.isHandler) unit.run("(function () { return " + code + "\n; })");

		return function () { putCode(unit, job.key, code); };
	},
	script: function (script, job) {
		var code = script.run("(" + job.code + ")");

		refuseRun(script, job);

		return function () { putCode(script, job.key, code); };
	},
	make: function (unit, job, update) {
		var parent = find(unit, job);
		var old = job.drop && find(unit, job.drop);

		if (job.name && !(parent[job.name] && parent[job.name].createObject)) throw Error(job.name + " is not a component");
		if (!job.name && (!isItem(parent) && !parent.contentItem || parent.insertItem || "currentIndex" in parent && "count" in parent && !parent.forceLayout)) {
			throw Error("its parent places its items itself");
		}
		if (parent.contentItem && "contentX" in parent.contentItem) throw Error("a scroll view has it");
		if (old && !isItem(old)) throw Error("only an item can go");
		// Qt would find an error in it only after the first changes.
		if (job.made) job.known.forEach(function (file) { readTypes(unit, file[0], file[1]); });
		// The keeper can put these back after a new start.
		if (update.hasKeeper && (old ? [old] : job.name ? listRows(parent) : []).some(holdsWork)) throw Error("the changed part holds the work of a person");

		return function () {
			if (!job.made) {
				shared.isHalf = true;
				return remove(unit, job.drop.uid, old);
			}

			var next = job.before.map(function (place) { return find(unit, place); }).concat(old || []).filter(isItem)[0];

			// Its items come before it.
			if (next && isRepeater(next)) next = listRows(next)[0] || next;

			// The children of a page or a window are in its content item, and those of a button are not.
			var isPage = "contentX" in parent || "contentData" in parent || "visibility" in parent;
			var place = job.name ? parent : next ? next.parent : isPage ? parent.contentItem : parent;
			var others = isItem(place) ? list(place.children) : [];

			// Other files and code can put their items after those of this file.
			if (!job.name && !next && others.length) next = findNext(job.after.map(function (place) { return find(unit, place); }), others);

			shared.isHalf = true;

			var fresh = unit.run("(function (_qt, _qp) { return Qt.createQmlObject(_qt, _qp, Qt.resolvedUrl(" + JSON.stringify(job.file) + ")); })")("import \"" + Qt.resolvedUrl("runtime.js") + "\" as VifRuntime; " + job.text, place);

			if (job.name) {
				var x = parent.contentX;
				var y = parent.contentY;

				parent[job.name] = fresh.part;
				// A view goes to its start. An app can have its own function with this name.
				if ("contentX" in parent && ("cacheBuffer" in parent || "reuseItems" in parent)) {
					parent.forceLayout();
					parent.contentX = x;
					parent.contentY = y;
				}
				return;
			}
			// Only a file can put another object in `resources`.
			if (!isItem(fresh)) throw Error("only an item can come");
			refuseScopes(unit, job, fresh);
			// A `Repeater` brings its items with it.
			if (next) moveBefore(list(place.children).filter(function (item) { return others.indexOf(item) < 0; }), next);
			if (old) remove(unit, job.drop.uid, old);
			unit.parts[job.made] = fresh;
		};
	}
};

function putCode(owner, name, code) {
	var word = owner.file + " " + name;

	shared.isHalf = true;
	// Without a getter, no binding uses the code.
	if (Object.getOwnPropertyDescriptor(owner, name) && Object.getOwnPropertyDescriptor(owner, name).get) owner.made[name] = code;
	else owner[name] = code;
	if (counts[word]) changed.push(word);
}

function readTypes(unit, file, text) {
	try { Qt.createQmlObject(text, still, Qt.resolvedUrl(file)).destroy(); }
	catch (error) { throw Error("a new part has a type of another module"); }
}

function refuseScopes(unit, job, fresh) {
	// The name that `hot.py` gives to the codes of the new part.
	var codes = fresh[unit.name.replace(/\d+$/, job.made)];

	job.scopes.forEach(function (scope) {
		var object = scope.id ? codes.run(scope.id) : findPlain();

		scope.ids.forEach(function (id) { if (id in object || id in fresh) throw Error(id + " is an id and a property"); });
		scope.names.forEach(function (word) { if (word in fresh && !(word in object)) throw Error(word + " has another meaning in a new part"); });
	});
}

function findPlain() {
	if (!shared.plain) shared.plain = Qt.createQmlObject("import QtQuick 2.15; Item {}", still);

	return shared.plain;
}

function isItem(object) {
	return "childrenRect" in object;
}

function isRepeater(object) {
	return "itemAt" in object && !("contentX" in object);
}

function listRows(view) {
	var rows = [];

	if (isRepeater(view)) for (var at = 0; at < view.count; at++) rows.push(view.itemAt(at));
	else if (view.contentItem) rows = list(view.contentItem.children);
	else if ("item" in view) rows.push(view.item);
	else throw Error("the changed part can hold the work of a person");

	return rows.filter(Boolean);
}

function holdsWork(item) {
	return item.activeFocus || "cursorPosition" in item && !item.readOnly || isScrolled(item.contentX, item.originX, item.leftMargin) || isScrolled(item.contentY, item.originY, item.topMargin)
		|| Array.prototype.some.call(item.resources, function (part) { return part.running === true; }) || Array.prototype.some.call(item.children, holdsWork);
}

// A view with a header or a margin starts below zero. One that starts at its other end always counts as scrolled.
function isScrolled(now, origin, margin) {
	return now !== undefined && Math.abs(now - (origin || 0) + (margin || 0)) >= 1;
}

function findNext(earlier, others) {
	var last = earlier.filter(function (object) { return others.indexOf(object) >= 0; }).pop();

	if (!last) throw Error("its place between other items is not known");

	return others[others.indexOf(last) + 1];
}

// Only C++ can change the order of the children. A `Repeater` does it for the items of its model.
function moveBefore(items, next) {
	var all = list(next.parent.children);
	var later = all.slice(all.indexOf(next)).filter(function (other) { return items.indexOf(other) < 0; });
	var mover = Qt.createQmlObject("import QtQuick 2.15; import QtQml.Models 2.15; Repeater { model: ObjectModel {} }", next.parent);

	items.concat(later).forEach(function (other) { mover.model.append(other); });
	// Without its parent, it would take the items out.
	mover.destroy();
}

function remove(unit, uid, object) {
	if (unit.parts[uid]) {
		delete unit.parts[uid];
		// Qt deletes it later.
		object.parent = null;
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
	var owners = [];

	updates.push(next);
	shared.isHalf = false;
	Object.keys(next.files).forEach(function (file) {
		units[file] = findLive(file);
		owners = owners.concat(units[file], scripts[file] || []);
	});

	// Each way to reach this code has its own objects, and the same texts.
	return change(page, owners, [next]);
}

// Without a page, one object came late.
function change(page, owners, all) {
	// A late object can come while an update runs.
	var count = still.count;

	try {
		root = page || root;
		isLate = !page;

		var work = [];

		still.count = 1;
		all.forEach(function (update) {
			owners.forEach(function (owner) {
				if (update.version <= owner.version) return;
				(update.files[owner.file] || []).forEach(function (job) {
					if (isFor(owner, job)) work.push({ order: job.do === "set" ? 2 : job.do === "make" ? 1 : 0, run: jobs[job.do](owner, job, update) });
				});
			});
		});
		// A new value can call a new function, and it can also reach what the app saves. Qt can refuse a new part, thus the parts come first.
		work.sort(function (a, b) { return a.order - b.order; }).forEach(function (job) { job.run(); });
		owners.forEach(function (owner) { owner.version = all[all.length - 1].version; });
		runBindings();
		shared.isHalf = true;
		if (page) {
			all.forEach(function (update) { if (update.pictures.length) readPictures(page, update.pictures); });
		}
		canvases = canvases.filter(isObject);
		canvases.forEach(function (canvas) { canvas.requestPaint(); });
	} catch (error) {
		return error.message || String(error);
	} finally {
		still.count = count;
	}

	return "";
}

function runBindings() {
	isCounting = true;
	refused = "";
	changed.splice(0).forEach(function (word) { counts[word].count++; });
	isCounting = false;
	if (refused) throw Error(refused);
}

function lookAt(page, each) {
	(function look(item) {
		Array.prototype.forEach.call(item.children, look);
		each(item);
	})(findScreen(page));
}

// Without the ending and in small letters, because Qt also finds `dot.png` and `dot@2x.png` for `dot`, and on some systems for `DOT.PNG`.
// Two pictures with one name are both read, which is only more work.
function readStem(path) {
	return path.slice(path.lastIndexOf("/") + 1).replace(/(@\dx)?(\.\w+)?$/, "").toLowerCase();
}

function readPath(address) {
	var path = String(address).replace(/[?#].*/, "");

	try { return decodeURIComponent(path); }
	// Qt 6 gives the address as it stands in the file, such as `50%.png`.
	catch (error) { return path; }
}

function readPictures(page, files) {
	var images = [];
	var names = files.map(readStem);

	lookAt(page, function (item) {
		if (item.cache !== undefined && item.source !== undefined && names.indexOf(readStem(readPath(item.source))) >= 0) {
			images.push({ item: item, asynchronous: hide(item, "asynchronous", false), cache: hide(item, "cache", false) });
		}
	});
	findWindow(page).releaseResources();
	// Qt keeps a picture as long as one item shows it, and reads it again when `cache` changes.
	images.forEach(function (image) {
		image.cache.value = true;
		image.cache.when = false;
		image.asynchronous.when = false;
		image.cache.destroy();
		image.asynchronous.destroy();
		if (image.item.status === 2) throw Error("a picture still loads");
	});
}

// Gives a property another value until `when` of the result is false. Then the app's own value or binding is there again.
function hide(item, property, value) {
	if (!shared.hider) shared.hider = Qt.createQmlObject("import QtQml 2.15; QtObject { property Component part: Component { Binding { restoreMode: Binding.RestoreBindingOrValue } } }", still);

	return shared.hider.part.createObject(still, { target: item, property: property, value: value, when: true });
}
