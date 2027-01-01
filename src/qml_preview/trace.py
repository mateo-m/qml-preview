"""Find the code of an app that runs on its own, and make it tell what it uses.

A binding runs again when a value that it reads changes. Other code does not: what `Component.onCompleted` did with an old
value stays. The preview adds calls to such code: `enter` tells that it runs and which names it has, and `see` and `write`
tell which value of an object it reads or sets. `runtime.js` keeps that. It refuses an update of a value that such code set,
and tells when one changes that such code read.
"""
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from math import inf

# Only a person causes these signals.
USER_SIGNALS = {"accepted", "activated", "canceled", "clicked", "doubleClicked", "longPressed", "pressAndHold", "pressed", "released", "tapped",
                "textEdited", "toggled", "wheel"}
KEYWORDS = set("""
    arguments async await break case catch class const continue default delete do else export extends false finally for function if import in instanceof
    let new null of return static super switch this throw true try typeof undefined var void while with yield
""".split())
ASSIGNS = {"=", "+=", "-=", "*=", "/=", "%=", "**=", "<<=", ">>=", ">>>=", "&=", "|=", "^=", "&&=", "||=", "??=", "++", "--"}
# Functions of JavaScript and Qt that only give a value. Each other one that the app does not have itself can do more.
PURE = set("""
    Array Boolean Date Error Map Number Object RegExp Set String Symbol isFinite isNaN parseFloat parseInt decodeURI decodeURIComponent encodeURI
    encodeURIComponent qsTr qsTranslate qsTrId
    abs acos asin atan atan2 cbrt ceil cos exp floor hypot log log10 log2 max min pow random round sign sin sqrt tan trunc
    alpha colorEqual darker font formatDate formatDateTime formatTime hsla hsva lighter locale matrix4x4 point quaternion rect resolvedUrl rgba size tint
    vector2d vector3d vector4d
    apply arg assign bind call charAt charCodeAt codePointAt concat endsWith entries every filter find findIndex flat flatMap forEach freeze fromCharCode
    fromCodePoint fromEntries get has hasOwnProperty includes indexOf isArray isInteger join keys lastIndexOf localeCompare map match matchAll normalize
    now padEnd padStart parse reduce reduceRight repeat replaceAll slice some split startsWith stringify substr substring test toFixed toISOString
    toLocaleDateString toLocaleLowerCase toLocaleString toLocaleTimeString toLocaleUpperCase toLowerCase toPrecision toString toUpperCase trim trimEnd
    trimStart valueOf values getDate getDay getFullYear getHours getMilliseconds getMinutes getMonth getSeconds getTime getTimezoneOffset getContext
""".split())
# These change the list or the object before the point.
CHANGERS = {"add", "clear", "delete", "fill", "pop", "push", "reverse", "set", "shift", "sort", "splice", "unshift"}
# These only read, but a binding does not hear when their answer changes.
LOOKUPS = {"advanceWidth", "boundingRect", "childAt", "contains", "elidedText", "indexAt", "itemAt", "itemAtIndex", "mapFromGlobal", "mapFromItem",
           "mapToGlobal", "mapToItem", "nextItemInFocusChain", "positionAt", "positionToRectangle", "tightBoundingRect"}
# What these functions of Qt use of their object. Each other one can use all of it.
METHODS = {"connect": (), "destroy": (), "disconnect": (), "forceActiveFocus": ("=activeFocus", "=focus"), "requestPaint": (),
           "sendMessage": ()}
# Animations and timers have these. "~" is all of an object that is not an item: a function of the app can also have such a name.
RUNNERS = {"complete", "pause", "restart", "resume", "start", "stop"}
# These take the first values of a new object: `createObject(parent, { width: 5 })`.
CREATORS = {"createObject", "incubateObject", "push", "replace", "setInitialProperties", "setSource"}
# Names that a script has without a declaration.
GLOBALS = {"console", "decodeURI", "decodeURIComponent", "encodeURI", "encodeURIComponent", "escape", "gc", "globalThis", "isFinite", "isNaN", "parseFloat",
           "parseInt", "print", "qsTr", "qsTrId", "qsTranslate", "unescape"}
# Qt itself, and names whose members never change.
CONSTANT = {"Array", "Date", "Infinity", "JSON", "Math", "NaN", "Number", "Object", "Promise", "Qt", "String", "Symbol"}


def is_handler(name):
    return re.fullmatch(r"(?:.*\.)?on_*[A-Z]\w*", name) is not None


def read_type(node):
    return node.type.rpartition(".")[2]


def read_signal(handler):
    """The signal of `onHit` is `hit`."""
    last = re.sub(r"^on_*", "", handler.rpartition(".")[2])
    return last[:1].lower() + last[1:]


@dataclass(eq=False)
class Region:
    """The code of a binding, a handler or a function, or the code of a script outside its functions."""
    # None in a script.
    node: object
    name: str
    # "binding", "handler", "function", or "script" for the code of a script outside its functions.
    kind: str
    start: int
    end: int
    # The function that the code is in, if it is one.
    function: object = None
    # All its words, and those that it calls.
    words: set = field(default_factory=set)
    calls: set = field(default_factory=set)
    # The names that it finds outside itself: those that QML can declare, and those of the functions in scripts.
    reads: set = field(default_factory=set)
    script_reads: set = field(default_factory=set)
    # What it reads and sets of each object that has a name. "" is for a name alone. A set value has a "=" before it.
    names: dict = field(default_factory=lambda: defaultdict(set))
    # The start and end of each other object, what the code uses of it, and whether a binding hears about a change of that. In `a?.b.c`,
    # no call can go around `a?.b`, thus there the end is the one of all the path, and the last item has the code of the object.
    looks: list = field(default_factory=list)
    # The names that it declares, and those in the objects that it makes: `{ width: 5 }`.
    locals: set = field(default_factory=set)
    keys: set = field(default_factory=set)
    # Whether it does more than to give a value.
    has_effect: bool = False

    @property
    def uses(self):
        """The names that the code does not have from itself."""
        return self.names.get("", set()) | self.names.keys()

    @property
    def can_repeat(self):
        """Whether it draws a whole picture, and nothing more. Then `requestPaint()` gives the same picture as a new start."""
        return self.name == "onPaint" and not self.has_effect and bool(self.words & {"clearRect", "reset"})


def pair_brackets(tokens):
    pairs, open_at = {}, []
    for at, token in enumerate(tokens):
        if token.kind == "sign" and token.text in ("(", "[", "{"):
            open_at.append(at)
        elif token.kind == "sign" and token.text in (")", "]", "}") and open_at:
            pairs[at] = open_at.pop()
            pairs[pairs[at]] = at
    return pairs


def find_locals(tokens, pairs):
    """The part of `tokens` that sees each name that the code declares. A name can have more than one."""
    found, blocks = defaultdict(list), []
    for at, token in enumerate(tokens):
        if token.kind == "sign":
            if token.text == "{":
                blocks.append(at)
            elif token.text == "}" and blocks:
                blocks.pop()
        params, body = (), at + 1
        if token.text in ("var", "let", "const") and body < len(tokens):
            last = pairs.get(blocks[-1], len(tokens)) if blocks else len(tokens)
            while body < len(tokens):
                found[tokens[body].text].append((at, last))
                # `var a = 1, b = 2`
                while body < len(tokens) and tokens[body].text not in (",", ";", ")", "]", "}", "of", "in", "var", "let", "const"):
                    body = pairs.get(body, body) + 1
                if body + 2 > len(tokens) or tokens[body].text != "," or tokens[body + 1].kind != "word":
                    break
                body += 1
            continue
        if token.text == "function" and body < len(tokens) and tokens[body].kind == "word":
            found[tokens[body].text].append((0, len(tokens)))
        if token.text == "=>":
            params = range(pairs.get(at - 1, at - 1), at)
        elif token.text == "{" and at - 1 in pairs and tokens[at - 1].text == ")":
            first = pairs[at - 1]
            if any(word.text in ("function", "catch") for word in tokens[max(0, first - 2):first]):
                params, body = range(first, at), at
        if params:
            end = body
            while end < len(tokens) and tokens[end].text not in (",", ";", ")", "]", "}"):
                end = pairs.get(end, end) + 1
            for param in params:
                if tokens[param].kind == "word":
                    found[tokens[param].text].append((params[0], end))
    return found


class Reader:
    """Reads one region."""

    def __init__(self, doc, region, params):
        self.doc, self.region, self.tokens = doc, region, doc.find_tokens(region.start, region.end)
        self.pairs = pair_brackets(self.tokens)
        self.places = find_locals(self.tokens, self.pairs)
        region.locals = {*self.places}
        # How each value starts that the code gives to a name.
        self.values = defaultdict(set)
        for at in range(1, len(self.tokens) - 1):
            if self.tokens[at].text == "=":
                self.values[self.tokens[at - 1].text].add(self.tokens[at + 1].text)
        for word in re.findall(r"[\w$]+", params):
            self.places[word].append((0, len(self.tokens)))
        for at in range(len(self.tokens)):
            self.read(at)

    def text(self, at):
        return self.tokens[at].text if 0 <= at < len(self.tokens) else ""

    def is_local(self, at):
        return any(first <= at <= last for first, last in self.places.get(self.tokens[at].text, ()))

    def is_member(self, at):
        return self.text(at - 1) in (".", "?.")

    def is_own(self, at):
        """Whether what ends at `at` is a name of this code, for something that this code made."""
        if at < 0 or not self.is_local(at) or self.is_member(at):
            return False
        values = self.values.get(self.tokens[at].text)
        return bool(values) and values <= {"[", "{", "new", "getContext"}

    def find_base(self, at):
        """Where the object that ends at `at` starts, or None if it is no simple path."""
        while at >= 0:
            while self.text(at) in (")", "]") and at in self.pairs:
                is_index, at = self.text(at) == "]", self.pairs[at] - 1
                if self.text(at) == "?.":
                    at -= 1
                if at < 0 or self.text(at) not in (")", "]") and (self.tokens[at].kind != "word" or self.text(at) in KEYWORDS):
                    # `(a || b).width` or `[a, b].width`
                    return None if is_index else at + 1
            if self.tokens[at].kind != "word" or self.text(at) in KEYWORDS and self.text(at) != "this":
                return None
            if not self.is_member(at):
                return None if self.text(at - 1) == "new" else at
            at -= 2
        return None

    def is_inner_change(self, at):
        """Whether the assignment at `at` only changes something of this code."""
        if self.text(at) in ("++", "--") and not (at and self.tokens[at - 1].ends_expression):
            return at + 1 < len(self.tokens) and self.is_local(at + 1) and self.text(at + 2) not in (".", "?.", "[")
        if not at:
            return False
        if self.text(at - 1) == "]" and self.text(self.pairs.get(at - 1, 0) - 1) not in ("var", "let", "const"):
            return self.is_own(self.pairs.get(at - 1, 0) - 1)
        if at - 1 in self.pairs:
            # `const { a, b } = value`
            return self.text(self.pairs[at - 1] - 1) in ("var", "let", "const")
        return self.is_own(at - 3) if self.is_member(at - 1) else self.is_local(at - 1)

    def look(self, at, name, is_lookup):
        """The code uses `name` of the object whose path ends at `at`."""
        # Without a base, it is something that the code makes: `new Date()`, `[1, 2]` or a text.
        if (base := self.find_base(at)) is None:
            return
        start, end, place, is_optional = self.tokens[base].start, self.tokens[at].end, base, False
        while place <= at:
            is_optional = is_optional or self.text(place) == "?."
            place = max(place, self.pairs.get(place, 0)) + 1
        if not is_optional:
            self.region.looks.append((start, end, name, is_lookup, ""))
            return
        path = self.tokens[base:at + 1]
        # A second run of this path must do nothing more.
        if self.text(base - 1) == "delete" or any(token.text == "(" or token.text in ASSIGNS or "\n" in token.text for token in path):
            return
        while self.text(place) in (".", "?.", "(", "["):
            place = self.pairs.get(place, place + (self.text(place + 1) not in ("(", "["))) + 1
        self.region.looks.append((start, self.tokens[place - 1].end, name, is_lookup, " ".join(token.text for token in path)))

    def note(self, at, name, is_lookup=False):
        """The code uses `name` of what ends at `at`. For -1, that is the object that the code belongs to."""
        region, holder = self.region, self.text(at)
        if at >= 0 and (self.is_local(at) or self.is_member(at) or self.tokens[at].kind != "word" or holder not in self.doc.ids and not holder[0].isupper()):
            self.look(at, name, is_lookup)
        elif at < 0 or holder not in CONSTANT:
            region.names[holder if at >= 0 else ""].add(name)

    def read(self, at):
        region, token = self.region, self.tokens[at]
        name, before, after = token.text, self.text(at - 1), self.text(at + 1)
        if token.kind == "sign":
            if name in ASSIGNS and not self.is_inner_change(at):
                region.has_effect = True
            elif name == "[" and at and self.tokens[at - 1].ends_expression and self.text(at + 1) not in ("0", "]"):
                # `item[name]`
                if not self.is_own(at - 1):
                    self.look(at - 1, "*", True)
                    if self.text(self.pairs.get(at, at) + 1) in ASSIGNS:
                        self.look(at - 1, "=*", False)
            return
        if token.kind != "word" or token.start in self.doc.labels:
            return
        region.words.add(name)
        if name in KEYWORDS:
            return
        is_member, is_call = before in (".", "?."), after == "("
        if not is_member and after == ":" and before in ("{", ","):
            region.keys.add(name)
            return
        if not is_member and self.is_local(at):
            return
        holder = at - 2 if is_member else -1
        is_script = is_member and self.text(holder) in self.doc.scripts
        if not is_script:
            region.reads.add(name)
        # A function that an object holds comes from code that names it.
        if is_script or not is_member and not region.node or is_member and self.text(holder)[:1].isupper():
            region.script_reads.add(name)
        if name == "assign" and self.text(holder) == "Object" and is_call:
            # `Object.assign(item, { width: 5 })`
            end = at + 2
            while end < self.pairs.get(at + 1, 0) and self.text(end) != ",":
                end = self.pairs.get(end, end) + 1
            if not self.is_own(end - 1):
                self.note(end - 1, "=*")
                region.has_effect = True
        # The app can have a function with the name of one of Qt: `Qt.size()` is not `size()`.
        if is_call and is_member and (self.is_own(holder) or self.text(holder) in CONSTANT and name in PURE and not self.is_local(holder)):
            return
        if is_call:
            region.calls.add(name)
            if name == "getContext" and self.text(at + 2)[1:-1] != "2d":
                region.has_effect = True
            if name in LOOKUPS and (is_member or region.node):
                self.note(holder, self.read_lookup(at), True)
                if name.startswith("map") and self.tokens[at + 2].kind == "word" and self.text(at + 2) != "null" and self.text(at + 3) in (",", ")"):
                    self.look(at + 2, "@", True)
            elif name in CHANGERS:
                region.has_effect = True
            elif name not in PURE and before != "new" and self.text(holder) not in CONSTANT | {"console"} and region.node:
                # Not known yet: a function of the app, or one of Qt.
                for used in METHODS.get(name, ("~",) if name in RUNNERS and is_member else (f"{name}()",)):
                    self.note(holder, used)
        elif name[0].isupper():
            return
        elif region.node or is_member:
            sets, reads = after in ASSIGNS or before in ("++", "--"), after != "="
            for used in [name] * reads + [f"={name}"] * sets:
                self.note(holder, used)
        elif name not in GLOBALS:
            region.names[""] |= {name, f"={name}"} if after in ASSIGNS or before in ("++", "--") else {name}

    def read_lookup(self, at):
        """What the answer depends on: the place on the screen, the rows of a `Repeater`, or the whole object."""
        name = self.text(at)
        if name.startswith("map"):
            return "@"
        is_index = name == "itemAtIndex" or name == "itemAt" and at + 1 in self.pairs and "," not in [
            self.tokens[place].text for place in range(at + 2, self.pairs[at + 1]) if not any(
                first < place < last for first, last in self.pairs.items() if at + 1 < first < last)]
        return "#" if is_index else "*"


def read_regions(doc):
    """All the code of a file."""
    def read(node, name, kind, part, function=None):
        region = Region(node, name, kind, part.start, part.end, function)
        Reader(doc, region, function.params if function else "")
        return region

    if not doc.root:
        at, parts = 0, []
        for function in doc.functions.values():
            parts.append((at, function.first))
            at = function.end
            yield read(None, function.name, "function", function, function)
        for start, end in [*parts, (at, len(doc.text))]:
            region = Region(None, "", "script", start, end)
            Reader(doc, region, "")
            yield region
    for node in doc.nodes:
        for name, value in node.values.items():
            if not value.nodes:
                is_plain_handler = is_handler(name) and name not in node.declared
                kind = ("handler" if is_plain_handler or read_type(node) in ("ScriptAction", "StateChangeScript") and name == "script"
                        else "function" if value.function else "binding")
                yield read(node, name, kind, value.function or value, value.function)
        for name, function in node.functions.items():
            yield read(node, name, "handler" if read_type(node) == "Connections" and is_handler(name) else "function", function, function)


def list_regions(doc):
    if doc.regions is None:
        doc.regions = [*read_regions(doc)]
    return doc.regions


class Traces:
    """What the preview must hear from the code of all the files of a version."""

    def __init__(self, docs):
        self.docs, self.homes = docs, {region: doc for doc in docs.values() for region in list_regions(doc)}
        regions = [*self.homes]
        # The names that a script can have from the file that imports it. An id gives an object, and `see` tells what the code uses of it.
        given, ids = {"parent", "width", "height"}, set()
        for file, doc in docs.items():
            given.add(file.rpartition("/")[2].partition(".")[0])
            for node in doc.nodes:
                ids.add(node.id)
                given |= node.declared.keys() | node.functions.keys() | {name.partition(".")[0] for name in node.values}
        self.lent, self.lent_ids = {}, {}
        for file, doc in docs.items():
            is_alone = doc.root or file.endswith(".mjs") or any("library" in words for words in doc.head)
            own = set() if is_alone else {word for words in doc.head for word in re.findall(r"\w+", words)}
            for region in () if is_alone else list_regions(doc):
                own |= region.locals | {region.name}
            self.lent[doc] = set() if is_alone else given - own
            self.lent_ids[doc] = set() if is_alone else ids - own
        # What code can call without a use of the values of the object: its functions tell that themselves, and so do the handlers of its signals.
        self.signals = {words.split()[1].partition("(")[0] for doc in docs.values() for node in doc.nodes for words in node.others if words.startswith("signal")}
        self.functions = defaultdict(list)
        for region in regions:
            for name in region.locals | region.keys if region.kind == "script" else {region.name} if region.kind == "function" else ():
                self.functions[name].append(region)
        self.calls = {name for region in regions for name in region.calls}
        # The names of functions that do more than to give a value, also through those that they call.
        self.effects = {name for name, parts in self.functions.items() if any(self.does_more(part) for part in parts)}
        while more := {name for name, parts in self.functions.items() if name not in self.effects and any(part.calls & self.effects for part in parts)}:
            self.effects |= more
        # The names of functions that can run for code that runs on its own.
        self.tracked, new = set(), set()
        for region in regions:
            if region.kind == "script":
                new |= region.calls
            elif self.runs_alone(region):
                new |= region.words
        while new := new & self.functions.keys() - self.tracked:
            self.tracked |= new
            new = {word for name in new for part in self.functions[name] for word in part.words}
        # The names of the properties that such code sets.
        self.written = {name[1:] for region in regions if self.is_tracked(region)
                        for name in (*(name for used in region.names.values() for name in used), *(look[2] for look in region.looks)) if name[0] == "="}
        # The objects with code that runs on its own.
        self.owners = {region.node for region in regions if region.node and self.runs_alone(region)}

    def is_known(self, name):
        return name in self.functions or name in self.signals

    def does_more(self, region):
        return region.has_effect or any(name not in PURE and name not in CHANGERS and name not in LOOKUPS and name not in self.functions for name in region.calls)

    def has_effect(self, region):
        return self.does_more(region) or bool(region.calls & self.effects)

    def runs_alone(self, region):
        """Whether the code can run without a person, and not only for a binding."""
        if region.can_repeat and not self.does_more(region):
            return False
        if region.kind == "handler":
            return not region.name.startswith("Keys.") and (read_signal(region.name) not in USER_SIGNALS or read_signal(region.name) in self.calls)
        if region.kind == "script":
            return bool(region.uses & (self.lent[self.homes[region]] | self.lent_ids[self.homes[region]]))
        return region.kind == "binding" and self.has_effect(region)

    def is_tracked(self, region):
        return region.name in self.tracked if region.kind == "function" else self.runs_alone(region)

    def list_calls(self, file, doc, names):
        """Our calls in the code of a file, as the arguments of `Text.wrap`."""
        for region in list_regions(doc):
            ours = find_runtime(region.node) if doc.root else f"{names.script}_()"
            if region.kind == "script" and not self.runs_alone(region):
                continue
            if region.can_repeat and not self.does_more(region):
                yield from wrap_start(region, f"{ours}.enterPaint({names.id(region.node)})")
                continue
            is_tracked = self.is_tracked(region)
            for start, end, name, is_lookup, path in region.looks:
                if name.endswith("()"):
                    if self.is_known(name[:-2]):
                        continue
                    name = "*"
                if is_tracked or is_lookup:
                    call = "write" if name[0] == "=" else "see"
                    words = f", {json.dumps(name.lstrip('='))}, {json.dumps(names.trace(region.node, region.name))})"
                    yield start, end, *((f"({ours}.{call}({path}{words}, ", ")") if path else (f"{ours}.{call}(", words))
            uses = self.write_uses(doc, region, names, is_tracked)
            if is_tracked or uses:
                words = f"{ours}." + names.enter(region, uses)
                yield from wrap_start(region, words) if region.kind != "script" else [(region.end, None, f"\n{words};")]

    def write_uses(self, doc, region, names, is_tracked):
        """The objects with a name that the code uses, each with what it uses of them."""
        ids = doc.ids if region.node else self.lent_ids[doc]
        parts, scope = [], [node for node in list_around(region.node) if node is region.node or is_unit(node)]
        for holder, used in region.names.items():
            words = set()
            for name in used:
                if name.endswith("()"):
                    name = "" if self.is_known(name[:-2]) else "*"
                if name and (is_tracked or name in ("*", "@", "#") and self.reads_late(region)) and (
                        holder or (name not in ids if region.node else name.lstrip("=") in self.lent[doc])):
                    words.add(name)
            if words and (region.node or not holder or holder in ids or holder[0].isupper()):
                if not holder and not region.node:
                    place = f"[{', '.join(f'typeof {name} === {UNDEFINED} ? null : {name}' for name in self.list_importers(names))}]"
                elif not holder:
                    place = f"[{', '.join(names.id(node) for node in scope if read_type(node) not in CLOSED and read_type(node) != 'Component')}]"
                elif region.node and holder in ids and not any(node in scope for node in list_around(doc.ids[holder]) if is_unit(node)):
                    # Outside its component, the id is not there.
                    continue
                else:
                    # Code can ask whether a type is there.
                    place = holder if region.node and holder in ids else f"typeof {holder} === {UNDEFINED} ? null : {holder}"
                parts.append(f"{place}, {json.dumps(' '.join(sorted(words)))}")
        return ", ".join(parts)

    def list_importers(self, names):
        """The ids of the top objects whose names a script has."""
        script = names.file.rpartition("/")[2]
        return [names.of(file).id(doc.root) for file, doc in self.docs.items() if doc.root and any(script in words for words in doc.head)]

    def reads_late(self, region):
        return bool(region.calls & LOOKUPS)


# What `runtime.js` shares, in a QML file. Qt 6.12 hides `JSON` and the other global names from a handler that runs while the first row of a view
# is made, but not the imports of the file.
RUNTIME = "QmlPreviewRuntime.shared"
UNDEFINED = "'undefined'"


def find_runtime(node):
    """What `runtime.js` shares, at the place of an object. In an inline component, a script that the file imports is null on Qt 5.15."""
    return f"(QmlPreviewRuntime && {RUNTIME} || JSON.qmlPreview)" if any(part.role == "component" for part in list_around(node)) else RUNTIME


def wrap_start(region, words):
    """Put a call where the code of a region starts."""
    value = region.function or region.node.values[region.name]
    if region.function and region.function.is_expression:
        yield value.start, value.end, f"({words}, ", ")"
    elif region.function:
        yield value.start, None, f" {words};", ""
    elif value.is_block:
        yield value.start + 1, None, f" {words};", ""
    elif value.is_statement:
        yield value.start, value.end, f"{{ {words}; ", " }"
    else:
        yield value.start, value.end, f"({words}, ", ")"


def list_around(node):
    while node:
        yield node
        node = node.parent


# The child of one of these is a component, not an object.
HOLDS_COMPONENT = {"Component", "DelegateChoice", "Instantiator", "Repeater"}
# Qt reads these in its own way, and they cannot have an id or get a value later.
CLOSED = {"AnchorChanges", "ListElement", "ListModel", "PropertyChanges", "ScriptAction", "StateChangeScript"}


def is_unit(node):
    """Whether an object can come and go without the one around it."""
    return node.role != "child" or not node.parent or read_type(node.parent) in HOLDS_COMPONENT


class Text:
    """The text of a file, with additions."""

    def __init__(self, text):
        self.text, self.additions = text, []

    def wrap(self, start, end, before, after=""):
        """Put `before` at `start`, and `after` at `end`. Of two around the same words, the first one is outside."""
        count = len(self.additions)
        self.additions.append(((start, 1, -inf if end is None else -end, count), start, before))
        if end is not None:
            self.additions.append(((end, 0, -start, -count), end, after))

    def write(self, start=0, end=None):
        end, parts = len(self.text) if end is None else end, []
        for _, at, words in sorted(self.additions):
            if start <= at <= end:
                parts += [self.text[start:at], words]
                start = at
        return "".join([*parts, self.text[start:end]])
