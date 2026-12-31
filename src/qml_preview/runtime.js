.pragma library

// Runs in the app. The preview calls it in its own engine, or through the QML debugger of a program.

// All the scripts of an engine share the object `JSON`, and it takes new members. A second copy of this file must find the values of the first one.
var isFirst = !JSON.qmlPreview || JSON.qmlPreview.isIdle;
var shared = !isFirst && JSON.qmlPreview || (JSON.qmlPreview = {
	readTexts: readTexts, show: show, takePicture: takePicture, press: press, keep: keep, askKeeper: askKeeper, readPlace: readPlace, setPlace: setPlace,
	makeCodes: makeCodes, open: open, openScript: openScript, enter: enter, enterPaint: enterPaint, see: see, write: write, update: update,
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

// Hot updates. `hot.py` puts the calls of `open`, `enter` and the others in the files of the app, and writes the jobs.

// Late objects come from the files that the engine read before an update, thus they also need the jobs of that update.
var updates = [];
var units = {};
var scripts = {};
// By file and name of a function or a constant. A binding that uses one also reads its count, thus it runs again when that one changes.
var counts = {};
// The names in `counts` whose code changed.
var changed = [];
var still = isFirst && makeCount();

function makeCount() {
	return create(Qt.resolvedUrl("Count.qml"));
}

// The new code of a component or a script. `run` runs code as if it stood in the file.
function makeCodes(file, names, version, run) {
	var made = {};
	var codes = { file: file, version: version, run: run, made: made };

	names.forEach(function (name) {
		var word = file + " " + name;

		Object.defineProperty(codes, name, { get: function () { return (counts[word] || (counts[word] = makeCount())).count, made[name]; } });
	});

	return codes;
}

// `root` is the top object of a component or of an object in it that can come and go. `watched` has values that do more than to show something.
function open(root, name, uids, watched) {
	var unit = root[name];

	unit.root = root;
	unit.name = name;
	unit.uids = uids;
	unit.parts = {};
	units[unit.file] = findLive(unit.file).concat(unit);
	watched.forEach(function (pair) { note(pair[0], pair[1]); });
	catchUp(unit);
}

function openScript(file, names, version, run) {
	var script = makeCodes(file, names, version, run);

	scripts[file] = (scripts[file] || []).concat(script);
	catchUp(script);

	return script;
}

// A deleted object has no properties any more.
function findLive(file) {
	return (units[file] || []).filter(function (unit) { return unit.root[unit.name]; });
}

function catchUp(owner) {
	var next = updates.filter(function (update) { return update.version > owner.version && update.files[owner.file]; });

	if (!next.length) return;

	var reason = change(null, [owner], next);

	// The preview reads this, and opens the app again.
	if (reason) throw Error("qml-preview: " + reason);
}

// What the code that runs on its own used: each object, with its properties, and whether the code read them or only set them.
var used = new Map();
var pruneAt = 1000;
// The code that ran, with the oldest version of it.
var ran = {};
var isUnclear = "";
var canvases = [];
// The code that runs while an update changes values.
var late = null;

function list(items) {
	return Array.prototype.slice.call(items);
}

// A deleted object has no name.
function isObject(value) {
	return value !== null && typeof value === "object" && typeof value.objectName === "string";
}

// `property` starts with a "=" for a value that the code only sets.
function note(object, property) {
	if (!isObject(object) || property === "~" && isItem(object)) return;
	if (property === "~") property = "*";
	if (!used.has(object)) {
		if (used.size > pruneAt) {
			prune();
			pruneAt = 2 * used.size + 1000;
		}
		used.set(object, {});
	}

	var values = used.get(object);

	if (property[0] !== "=") values[property] = true;
	else if (!(property.slice(1) in values)) values[property.slice(1)] = false;
}

function prune() {
	var gone = [];

	// The loop of Qt 5.15 skips the entry after a deleted one.
	used.forEach(function (values, object) { if (!isObject(object)) gone.push(object); });
	gone.forEach(function (object) { used.delete(object); });
}

// A copy of the value now, to compare with a later one. The names of `trace.py` for more than one value are "*", "@" and "#".
function hold(object, property) {
	if (property === "*" || property === "@" || property === "#") return holdMore(object, property);

	var value = object[property];

	// A list of Qt is a new object each time, and a color or a font shows its value only as a text.
	if (value === null || typeof value !== "object" || isObject(value)) return value;
	if (value.length !== undefined) return list(value);

	return Object.getPrototypeOf(value) === Object.prototype ? value : String(value);
}

// Pairs of a name and a value.
function holdMore(object, property) {
	var pairs = [];

	function add(owner, names) {
		names.forEach(function (name) { pairs.push([name, owner[name]]); });
	}

	if (property === "#") {
		for (var at = 0; at < object.count; at++) pairs.push(["children", object.itemAt ? object.itemAt(at) : object.itemAtIndex(at)]);
	} else if (property === "@") {
		for (var item = object; item; item = item.parent) add(item, ["x", "y", "width", "height", "scale", "rotation"]);
	} else {
		for (var name in object) {
			var value = object[name];

			if (typeof value !== "function" && (value === null || typeof value !== "object")) pairs.push([name, value]);
		}
		if (object.children) {
			list(object.children).forEach(function (child) {
				pairs.push(["children", child]);
				add(child, ["x", "y", "width", "height", "visible"]);
			});
		}
	}

	return pairs;
}

function isSame(a, b) {
	return a === b || a !== a && b !== b || Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every(function (value, at) { return isSame(value, b[at]); });
}

// Reads values without a binding around it that hears them.
var reader = still && Qt.createQmlObject("import QtQml 2.15; QtObject { signal run(var job); onRun: job() }", still);

function aside(job) {
	reader.run(job);
}

// `uses` has pairs of an object and the names that the code uses of it. A list of objects is for a name alone: the first one that has it.
function enter(name, version, isOwn, unclear, uses) {
	if (!(name in ran) || version < ran[name]) ran[name] = version;
	if (unclear) isUnclear = isUnclear || name;
	if (isOwn && late) late.push(name);
	if (uses.length) aside(function () {
		for (var at = 0; at < uses.length; at += 2) {
			uses[at + 1].split(" ").forEach(function (property) {
				var word = property.replace("=", "");
				var object = Array.isArray(uses[at]) ? uses[at].filter(function (item) { return item && (/\W/.test(word) || word in item); })[0] : uses[at];

				if (object) note(object, property);
			});
		}
	});
}

function enterPaint(canvas) {
	if (canvases.indexOf(canvas) < 0) canvases.push(canvas);
}

function see(object, property) {
	if (isObject(object)) aside(function () { note(object, property); });

	return object;
}

function write(object, property) {
	if (isObject(object)) aside(function () { note(object, "=" + property); });

	return object;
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

function refuseRun(owner, job) {
	if (job.trace in ran && ran[job.trace] <= owner.version) throw Error(job.trace.split("@")[0] + " ran already");
}

function refuseUsed(object, path) {
	var values = used.get(object);
	var name = path.split(".")[0];

	if (values && (name in values || "*" in values)) throw Error("code that ran used " + name);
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

// Whether Qt takes the value for a property that has the value `old`, without a change of it.
function fits(old, value) {
	if (typeof old === "number" || typeof old === "boolean") return typeof value === typeof old && value === value;
	if (typeof old === "string") return typeof value === "string" || typeof value === "number";
	if (old && old.r !== undefined && old.a !== undefined) return Qt.colorEqual(value, value);

	return value !== undefined && (value !== null || old === null || isObject(old));
}

// Each job first reads its code and refuses what is not sure, thus an error comes before a change. It gives a function that does the job.
var jobs = {
	set: function (unit, job) {
		var object = find(unit, job);
		var last = job.path.lastIndexOf(".") + 1;
		// `anchors` or `font`, which `read` finds as the file does.
		var holder = last ? unit.run("(function (_qo) { with (_qo) { return " + job.path.slice(0, last - 1) + "; } })")(object) : object;
		var name = job.path.slice(last);

		refuseUsed(object, job.path);
		if (last && isObject(holder)) refuseUsed(holder, name);
		if (hasOwner(object, job.path)) throw Error("what is around it can set its " + job.path);
		if (name === "text" && "cursorPosition" in object && !object.readOnly) throw Error("a person can change the text of an input");

		if (job.code) {
			var give = read(unit, job, object);
			var value = give();

			if (!fits(holder[name], value)) throw Error(job.path + " cannot be " + value);
			if (job.isLiteral && typeof value === "number" && typeof holder[name] === "string") throw Error(job.path + " is a text");
		}

		var set = unit.run("(function (_qo, _qv) { _qo." + job.path + " = _qv; })");

		return function () {
			set(object, job.code ? job.isLiteral ? value : Qt.binding(give) : undefined);
			// Qt rounds a number for a whole one.
			if (job.isLiteral && typeof value === "number" && holder[name] !== value) throw Error(job.path + " cannot be " + value);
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

		return function () { putCode(script, job.name, code); };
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
		// The keeper can put these back after a new start.
		if (update.hasKeeper && (old ? [old] : job.name ? listRows(parent) : []).some(holdsWork)) throw Error("the changed part holds the work of a person");

		return function () {
			if (!job.made) return remove(unit, job.drop.uid, old);

			var next = job.before.map(function (place) { return find(unit, place); }).concat(old || []).filter(isItem)[0];

			// Its items come before it.
			if (next && isRepeater(next)) next = listRows(next)[0] || next;

			// The children of a page or a window are in its content item, and those of a button are not.
			var isPage = "contentX" in parent || "contentData" in parent || "visibility" in parent;
			var place = job.name ? parent : next ? next.parent : isPage ? parent.contentItem : parent;
			var others = isItem(place) ? list(place.children) : [];
			var fresh = unit.run("(function (_qt, _qp) { return Qt.createQmlObject(_qt, _qp, Qt.resolvedUrl(" + JSON.stringify(job.file) + ")); })")(job.text, place);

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

	// Without a getter, no binding uses the code.
	if (Object.getOwnPropertyDescriptor(owner, name) && Object.getOwnPropertyDescriptor(owner, name).get) owner.made[name] = code;
	else owner[name] = code;
	if (counts[word]) changed.push(word);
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
	return item.activeFocus || "cursorPosition" in item && !item.readOnly && item.text !== "" || item.contentX > 0 || item.contentY > 0
		|| Array.prototype.some.call(item.resources, function (part) { return part.running === true; }) || Array.prototype.some.call(item.children, holdsWork);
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
	Object.keys(next.files).forEach(function (file) {
		units[file] = findLive(file);
		owners = owners.concat(units[file], scripts[file] || []);
	});

	return change(page, owners, [next]);
}

// Without a page, one object came late.
function change(page, owners, all) {
	var outer = late;
	var hasShapes = all.some(function (update) { return update.shapes.length; });

	try {
		if (isUnclear) throw Error("the preview cannot see what " + isUnclear.split("@")[0] + " used");
		late = [];
		root = page || root;

		var before = holdUsed(all);
		var out = page && hasShapes ? listOut(page) : [];
		var work = [];

		still.count = 1;
		all.forEach(function (update) {
			owners.forEach(function (owner) {
				if (update.version <= owner.version) return;
				(update.files[owner.file] || []).forEach(function (job) {
					if (!owner.uids || owner.uids.indexOf(job.uid) >= 0) {
						work.push({ order: job.do === "set" ? 1 : job.do === "make" ? 2 : 0, run: jobs[job.do](owner, job, update) });
					}
				});
			});
		});
		// A new value can call a new function.
		work.sort(function (a, b) { return a.order - b.order; }).forEach(function (job) { job.run(); });
		owners.forEach(function (owner) { owner.version = all[all.length - 1].version; });
		changed.splice(0).forEach(function (word) { counts[word].count++; });
		if (page) {
			all.forEach(function (update) { if (update.pictures.length) readPictures(page, update.pictures); });
			if (hasShapes) {
				settle(page, all[0].shapes);
				if (listOut(page).some(function (item) { return out.indexOf(item) < 0 && (item.x || item.y); })) throw Error("a row left out an item, which keeps its place");
			}
		}
		if (late.length) throw Error(late[0].split("@")[0] + " ran because of the change");
		before.forEach(function (entry) {
			if (!isObject(entry.object) || !isSame(entry.value, hold(entry.object, entry.name))) throw Error("code that ran used " + entry.name + ", which changed");
		});
		canvases = canvases.filter(isObject);
		canvases.forEach(function (canvas) { canvas.requestPaint(); });
	} catch (error) {
		return error.message || String(error);
	} finally {
		late = outer && outer.concat(late);
		still.count = outer ? 1 : 0;
	}

	return "";
}

// The values now that code on its own used. One that the change can reach cannot tell what the code would have read, even if it is the same now.
function holdUsed(all) {
	var values = [];

	prune();
	used.forEach(function (names, object) {
		Object.keys(names).forEach(function (name) {
			var value = hold(object, name);

			if (names[name]) {
				listNames(name, value).forEach(function (other) {
					if (all.some(function (update) { return canMove(update, object, other); })) throw Error("code that ran used " + other + ", which can change");
				});
			}
			values.push({ object: object, name: name, value: value });
		});
	});

	return values;
}

// Whether the changed files can give an object another value, now or at the start.
function canMove(update, object, name) {
	if (update.moves.indexOf(name) < 0 && (!update.canAll || update.quiet.indexOf(name) >= 0)) return false;

	return !Object.keys(update.still).some(function (file) {
		return update.still[file].some(function (entry) {
			return entry[1].indexOf(name) >= 0 && findLive(file).some(function (unit) {
				return unit.parts[entry[0].uid] === object || unit.run("typeof " + entry[0].id + " === 'undefined' ? null : " + entry[0].id) === object;
			});
		});
	});
}

function listNames(name, pairs) {
	return /\W/.test(name) ? pairs.map(function (pair) { return pair[0]; }) : [name];
}

function lookAt(page, each) {
	(function look(item) {
		Array.prototype.forEach.call(item.children, look);
		each(item);
	})(findScreen(page));
}

// Qt gives a row or a view its new places only before it draws the next picture. Do that now, thus code that hears of it runs now.
function settle(page, shapes) {
	var isUsed = false;
	var isMoved = true;

	used.forEach(function (names) { isUsed = isUsed || Object.keys(names).some(function (name) { return /\W/.test(name) || shapes.indexOf(name) >= 0; }); });
	// The size of a row can change the row around it, and this goes from the inside to the outside.
	for (var left = 20; isMoved; left--) {
		if (!left) throw Error("the rows do not come to rest");
		isMoved = false;
		lookAt(page, function (item) {
			if (isUsed && isLayout(item)) throw Error("code that ran used a size that a layout can change");
			if (!item.forceLayout) return;

			var size = [item.implicitWidth, item.implicitHeight, item.contentWidth, item.contentHeight];

			item.forceLayout();
			isMoved = isMoved || !isSame(size, [item.implicitWidth, item.implicitHeight, item.contentWidth, item.contentHeight]);
		});
	}
}

// What a `Row` or another one does not place, because it does not show or has no size.
function listOut(page) {
	var items = [];

	lookAt(page, function (item) {
		if (!item.visible || !("forceLayout" in item) || "contentItem" in item) return;
		items = items.concat(list(item.children).filter(function (child) { return !child.visible || !child.width || !child.height; }));
	});

	return items;
}

function readName(path) {
	return path.slice(path.lastIndexOf("/") + 1);
}

function readPictures(page, files) {
	var images = [];
	var names = files.map(readName);

	lookAt(page, function (item) {
		// Qt 6 gives the address as it stands in the file. Two pictures with one name are both read, which is only more work.
		if (item.cache !== undefined && item.source !== undefined && names.indexOf(decodeURIComponent(readName(String(item.source)))) >= 0) {
			images.push({ item: item, cache: item.cache, asynchronous: item.asynchronous });
		}
	});
	// Qt keeps a picture as long as one item shows it, and reads it again when `cache` changes.
	images.forEach(function (image) {
		image.item.asynchronous = false;
		image.item.cache = false;
	});
	findWindow(page).releaseResources();
	images.forEach(function (image) {
		image.item.cache = true;
		image.item.cache = image.cache;
		image.item.asynchronous = image.asynchronous;
		if (image.item.status === 2) throw Error("a picture still loads");
	});
}
