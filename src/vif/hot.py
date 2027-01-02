"""Change an app while it runs.

`Hot` keeps a second copy of the files of an app, with small additions that let `runtime.js` reach each object. It compares
two versions of a file, and writes down what `runtime.js` has to do: its jobs. Where that is not safe, it raises `Cold`, and
the preview opens the app again. No line gets another number, thus the messages of Qt name the correct ones.

The rules of a hot update:
- It gives each changed line its new value or its new code, in all the objects that come from that line. Bindings follow.
- It refuses a value that another line sets too, such as a state or a user of the component (`conflict.py`): the app could show
  that one now.
- It refuses new code in the place of code that ran on its own already (`trace.py`), and code with another meaning in the new place.
- All the rest is state, and stays. Code that ran before does not run again.
"""
import json
import posixpath
import re
from collections import Counter, defaultdict
from contextlib import suppress
from copy import copy
from dataclasses import dataclass
from filecmp import cmp
from functools import cached_property
from itertools import pairwise, takewhile
from pathlib import Path
from shutil import copyfile, rmtree
from urllib.parse import unquote
from zlib import crc32

from .conflict import Cold, Conflict, Files, is_given, overlap
from .syntax import Unreadable, read_qml, read_script
from .trace import (
    CLOSED,
    COMPONENT_NAME,
    KEYWORDS,
    USER_SIGNALS,
    Text,
    Traces,
    find_own,
    find_runtime,
    is_handler,
    is_unit,
    list_around,
    list_regions,
    read_type,
)

SCRIPTS = (".js", ".mjs")
FONTS = (".otf", ".ttc", ".ttf")
PICTURES = (".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp")
# In the place where a file imports `runtime.js`.
IMPORT_PLACE = "/*vif*/"
# Qt can only delete items.
NOT_AN_ITEM = re.compile(r"\w*(?:Animation|Animator|Behavior|Binding|Component|Connections|Gradient|Model|Object|Settings|Shortcut|State|Timer|Transition|Translate|Rotation|Scale|Window)")
# What gets back its first value from `undefined`. Without an anchor, an item stays at its last place.
CAN_RESET = re.compile(r"width|height|anchors\.(?:bottom|left|right|top)Margin")
START = "Component.onCompleted"
# Code that we put in front of the old one has other values for these.
NOT_MOVABLE = {"arguments", "await", "eval", "super", "this", "yield"}
# Each version numbers its new objects from its own number times this one. No file has so many objects.
PARTS = 10_000_000
# What looks the same in each new start. Each other object can keep something that a person did.
STILL = {"BorderImage", "Column", "ColumnLayout", "Flow", "Gradient", "GradientStop", "Grid", "GridLayout", "Image", "Item", "Label", "Rectangle", "Rotation",
         "Row", "RowLayout", "Scale", "Text", "Translate"}
# What Qt computes from the other values.
SIZES = {"childrenRect", "contentHeight", "contentWidth", "height", "implicitHeight", "implicitWidth", "lineCount", "paintedHeight", "paintedWidth", "truncated",
         "width", "x", "y"}
# To compare each changed neighbor with each other one takes time.
MOST_CHANGES = 50


@dataclass
class Update:
    """The next version of the app, and what `runtime.js` gets to make it from the open one."""
    version: "Version"
    job: dict


def read(name, text):
    return (read_qml if name.endswith(".qml") else read_script)(text)


def is_open(node):
    return read_type(node) != "Component" and not any(read_type(part) in CLOSED for part in list_around(node))


class Names:
    """The names that a version of a file gets from us."""

    def __init__(self, file, version):
        self.file, self.mark, self.version = file, f"{crc32(file.encode()):08x}", version
        self.script = f"_q{self.mark}"

    def code(self, unit):
        return f"_q{self.mark}_{unit.uid}"

    def id(self, node):
        return node.id or f"_i{self.mark}_{node.uid}"

    def place(self, node):
        return {"uid": node.uid, "id": self.id(node)}

    def trace(self, node, name):
        """The name of some code, and where it is: `onHit@1a2b3c4d_5`."""
        return f"{name}@{self.mark}{f'_{node.uid}' if node else ''}"

    def enter(self, region):
        return f"enter({json.dumps(self.trace(region.node, region.name))}, {self.version})"


def make_key(node, name):
    return f"k{node.uid}_{name.replace('.', '_')}"


def can_replace(function):
    # With `=`, both the old and the new code would make the value of a parameter.
    return "*" not in function.header.partition("(")[0] and not function.header.startswith("async") and not {"{", "="} & {*function.params}


def make_script_key(name):
    return f"f_{name}"


def is_code(node, name):
    """Whether a changed value of this name is code that we put in front of the old one, and not a value to set."""
    if name in node.declared:
        return "readonly" in node.declared[name] and "alias" not in node.declared[name]
    return is_handler(name)


def add_marks(doc, file, version, traces, top=None):
    """The text of a QML file, or of its object `top`, with our additions."""
    names, text = Names(file, version), Text(doc.text)

    def guard(node, name, value, code):
        word = f"{code}.{make_key(node, name)}"
        call = f"{word}()" if name in node.declared else f"eval({word})"
        function = value.function if name not in node.declared else None
        if function and can_replace(function):
            if function.is_expression:
                text.wrap(function.start, function.end, f"{{ if ({word}) return {call}; return (", "); }")
            else:
                text.wrap(function.body, None, f" if ({word}) return {call};")
        elif function or name in node.declared and not value.has_result:
            # A change of it needs a new start.
            return
        elif value.is_block:
            text.wrap(value.start + 1, None, f" if ({word}) return {call};")
        elif value.is_statement:
            text.wrap(value.start, value.end, f"{{ if ({word}) return {call}; ", " }")
        else:
            text.wrap(value.start, value.end, f"{word} ? {call} : (", ")")

    def visit(node, unit, code):
        if not is_open(node):
            # What is in a `Component` starts its own unit.
            for child in node.inner if read_type(node) == "Component" else ():
                visit(child, unit, code)
            return
        is_top, runtime = node is top or is_unit(node), find_runtime(node)
        if is_top:
            unit, code = {"uids": [], "keys": []}, names.code(node)
        unit["uids"].append(node.uid)
        if not node.id:
            text.wrap(node.open, None, f" id: {names.id(node)};")
        for name, value in node.values.items():
            if value.nodes or name == START:
                continue
            if is_code(node, name):
                guard(node, name, value, code)
                if name in node.declared:
                    unit["keys"].append(make_key(node, name))
        for name, function in node.functions.items():
            if can_replace(function):
                word = f"{code}.{make_key(node, name)}"
                text.wrap(function.body, None, f" if ({word}) return {word}.apply(this, arguments);")
                unit["keys"] += traces.list_keys(name, make_key(node, name))
        # Code can hear or read the `enabled` of the others.
        if read_type(node) in ("Behavior", "Transition") and not node.id and "onEnabledChanged" not in node.values:
            # After a new start, a value has no old one to move from.
            if not (enabled := node.values.get("enabled")):
                text.wrap(node.open, None, f" enabled: {runtime}.isMoving;")
            elif not enabled.is_block and not enabled.is_statement:
                text.wrap(enabled.start, enabled.end, f"{runtime}.isMoving && (", ")")
        for child in node.inner:
            visit(child, unit, code)
        if is_top:
            text.wrap(node.open, None, f" property var {code}: {runtime}.makeCodes({json.dumps(file)}, {json.dumps(unit['keys'])}, {version}, "
                                       "function (_qt) { return eval(_qt); });")
            words = f"{runtime}.open({names.id(node)}, {json.dumps(code)}, {json.dumps(unit['uids'])});"
            start = node.values.get(START)
            if not start:
                text.wrap(node.open, None, f" {START}: {words}")
            elif start.function and start.function.is_expression:
                text.wrap(start.function.start, start.function.end, f"{{ {words} return (", "); }")
            elif start.function:
                text.wrap(start.function.body, None, f" {words}")
            elif start.is_block:
                text.wrap(start.start + 1, None, f" {words}")
            elif start.is_statement:
                text.wrap(start.start, start.end, f"{{ {words} ", " }")
            else:
                # Qt refuses a ";" after a block.
                text.wrap(start.start, start.end, f"({words[:-1]}, ", ")")

    visit(top or doc.root, None, "")
    if not top:
        text.wrap(doc.top, None, IMPORT_PLACE)
    for call in traces.list_calls(file, doc, names):
        text.wrap(*call)
    return text.write(top.start, top.end) if top else text.write()


def add_script_marks(doc, file, version, traces):
    names, text = Names(file, version), Text(doc.text)
    code, functions = names.script, [name for name, function in doc.functions.items() if can_replace(function)]
    for name in functions:
        word = f"{code}.{make_script_key(name)}"
        text.wrap(doc.functions[name].body, None, f" if ({code} && {word}) return {word}.apply(this, arguments);")
    for call in traces.list_calls(file, doc, names):
        text.wrap(*call)
    keys = json.dumps([key for name in functions for key in traces.list_keys(name, make_script_key(name))])
    # The engine of a `WorkerScript` does not have `runtime.js`.
    idle = "{ isIdle: true, openScript: function () {}, enter: function () {}, give: function (value) { return value; } }"
    opened = f"var {code} = {code}_().openScript({json.dumps(file)}, {keys}, {version}, function (_qt) {{ return eval(_qt); }});"
    # Qt 6 warns about a name of a module that comes after its use. In another script, `.pragma` and "use strict" must be the first.
    first, last = (opened, "") if file.endswith(".mjs") else ("", opened)
    return f"{first}{text.write()}\nfunction {code}_() {{ return JSON.vif || (JSON.vif = {idle}); }}\n{last}\n"


def align(old, new, place, can_mix):
    """Pairs of an old and a new object, in the new order. One of the two is None for a deleted or an added object.

    Each of them has its words. Two objects without a change belong together only where no other pairs are possible.
    `can_mix(before, after)` tells whether a wrong pair could show.
    """
    if len(old) == len(new):
        changed = [(before, after) for before, after in zip(old, new, strict=True) if before[1] != after[1]]
        if len(changed) > MOST_CHANGES:
            raise Cold(f"more than {MOST_CHANGES} objects of {place} changed")
        # An object that is more like another old one can be that one, in a new place. Its state must not stay with its neighbor.
        was, now = ([Counter(pair[at][1]) for pair in changed] for at in (0, 1))
        for at, words in enumerate(now if len(changed) > 1 else ()):
            distances = [((old_words - words) + (words - old_words)).total() for old_words in was]
            others = min(distances[:at] + distances[at + 1:])
            if others < distances[at] or others == distances[at] and can_mix(changed[at][0][0], changed[at][1][0]):
                raise Cold(f"objects of {place} can have changed their order")
        return [(before[0], after[0]) for before, after in zip(old, new, strict=True)]
    size = min(len(old), len(new))
    first = next((at for at in range(size) if old[at][1] != new[at][1]), size)
    last = next((at for at in range(size) if old[-1 - at][1] != new[-1 - at][1]), size)
    if first + last != size:
        raise Cold(f"more than one object of {place} changed")
    middle = [(node, None) for node, _ in old[first:len(old) - last]] + [(None, node) for node, _ in new[first:len(new) - last]]
    return [*((before[0], after[0]) for before, after in zip(old[:first], new[:first], strict=True)), *middle,
            *((before[0], after[0]) for before, after in zip(old[len(old) - last:], new[len(new) - last:], strict=True))]


class Version:
    """All the files of an app that `syntax.py` can read, and what `trace.py` and `conflict.py` find in them."""

    def __init__(self, docs, read_names, earlier=None):
        self.docs, self.traces = docs, Traces(docs)
        self.files = Files(docs, read_names, earlier and earlier.files)
        if earlier:
            self.traces.bound |= earlier.traces.bound
        self.regions = {(region.node or doc, region.name): region for region, doc in self.traces.homes.items()}

    def refuse_outer_use(self, file, ids):
        """A component also finds the ids of the file that uses it, and keeps what it found there."""
        for other, doc in self.docs.items():
            if other == file or not ids:
                continue
            # The second one is `PropertyChanges { label.text: "x" }` of Qt 6.
            for node, uses in [*((region.node, region.uses) for region in list_regions(doc)),
                               *((node, {name.partition(".")[0] for name in node.values if "." in name}) for node in doc.nodes)]:
                if (used := uses & ids) and (used := used - find_own(doc, node) if node else used & self.traces.lent_ids[doc]):
                    raise Cold(f"{other} uses the id {min(used)} of {file}")

    def refuse_other_traces(self, new):
        """The open files only have our additions for the code that did more than to give a value at that time."""
        old, now = self.traces, new.traces
        if old.effects != now.effects:
            raise Cold(f"{min(old.effects ^ now.effects)}() now does more, or less, than to give a value")
        if (old.calls ^ now.calls) & USER_SIGNALS:
            raise Cold("code calls the signal of an input")


class Comparison:
    """The jobs that turn one version of a file into the next one."""

    def __init__(self, file, old, new, count, hidden=()):
        # `hidden` has the names of functions that can have run without a word to us.
        self.file, self.was, self.now, self.count, self.hidden = file, old, new, count, hidden
        self.old, self.new = old.docs[file], new.docs[file]
        self.names = Names(file, count // PARTS)
        # The names that code of the app gives a binding.
        self.bound = new.traces.bound
        # The jobs, for each of them, its object and the ids that its code uses, and the names of the values that they set.
        self.jobs, self.uses, self.paths = [], [], set()
        # The objects that go, also for a new one in their place, and those that come.
        self.gone, self.made = [], []

    @cached_property
    def text(self):
        """The new file with the additions that code in a job needs. In code that comes later, `qsTr` does not know its file."""
        text, context = Text(self.new.text), json.dumps(self.file.rpartition("/")[2].partition(".")[0])
        for call in self.now.traces.list_calls(self.file, self.new, self.names):
            text.wrap(*call)
        for token, after in pairwise(self.new.tokens):
            if token.text == "qsTr" and after.text == "(":
                text.wrap(token.end, None, "anslate")
                text.wrap(after.end, None, f"{context}, ")
        return text

    def compare(self):
        if self.old.head != self.new.head:
            raise Cold(f"{self.file} has other imports")
        if self.new.root:
            self.pair(self.old.root, self.new.root)
        else:
            self.pair_scripts()
        # An id is only there for the part of the file that the app made together with it, and for what is inside that.
        for node, ids in self.uses:
            parts = {0} | {part.part for part in list_around(node)}
            if far := [other.id for other in self.new.nodes if other.id in ids and other.part not in parts]:
                raise Cold(f"{self.find_place(node)} uses {far[0]}, which is new")

    def pair_scripts(self):
        def read_rest(doc):
            """The code outside the functions, which ran already."""
            words, at = (), 0
            for function in doc.functions.values():
                # With the header.
                words += doc.read_words(at, function.start)
                at = function.end
            return words + doc.read_words(at, len(doc.text))

        if read_rest(self.old) != read_rest(self.new):
            raise Cold(f"the code outside the functions of {self.file} changed")
        for name, function in self.new.functions.items():
            if self.differs(self.old.functions[name], function):
                self.jobs.append({"do": "script", "key": make_script_key(name), **self.write_function(None, function)})

    def differs(self, old, new):
        return self.old.read_words(old.start, old.end) != self.new.read_words(new.start, new.end)

    def find_place(self, node):
        return f"{self.file}:{self.new.find_line(node.start)}"

    def write_function(self, node, function):
        if not can_replace(function) or NOT_MOVABLE - {"arguments", "this"} & self.now.regions[node or self.new, function.name].words:
            raise Cold(f"{function.name}() of {self.file} has a syntax that cannot change in the open app")
        if function.name in self.hidden:
            raise Cold(f"{function.name}() can have run already")
        # A type is for the function in the file, which calls this one.
        params = re.sub(r":\s*[\w.<>]+", "", function.params)
        return {"trace": self.names.trace(node, function.name), "code": f"function {params} {{{self.text.write(function.start, function.end)}\n}}"}

    def refuse_other(self, node):
        """The app looks for an object of such a component from the outside. It can find another one with its name there, or a property of Qt."""
        if node.id and any(not is_unit(part) and self.now.files.is_component(part) for part in list_around(node)):
            raise Conflict(f"{self.find_place(node)} is in a component that only the type around it makes one, and has the id {node.id}")

    def add(self, node, do, used, **fields):
        """`used` has the names in the code of the job."""
        self.refuse_other(node)
        ids = sorted(used & self.new.ids.keys())
        self.uses.append((node, ids))
        self.jobs.append({"do": do, **self.names.place(node), "names": ids, **fields})

    def pair(self, old, new):
        new.uid, new.part = old.uid, old.part
        if self.old.read_words(old.start, old.end) == self.new.read_words(new.start, new.end):
            for before, after in zip(old.walk(), new.walk(), strict=True):
                after.uid, after.part = before.uid, before.part
            return
        place = self.find_place(new)
        if (old.type, old.on, old.id) != (new.type, new.on, new.id):
            raise Cold(f"{place} has another type or id")
        if not is_open(new) and read_type(new) != "Component":
            raise Cold(f"{place} is a {new.type}")
        if (old.declared, old.others, [*old.components]) != (new.declared, new.others, [*new.components]):
            raise Cold(f"{place} declares other properties, signals or components")
        if {name: value.text for name, value in old.aliases.items()} != {name: value.text for name, value in new.aliases.items()}:
            raise Cold(f"{place} has an alias of something else")
        if {name: function.header for name, function in old.functions.items()} != {name: function.header for name, function in new.functions.items()}:
            raise Cold(f"{place} has other functions")
        for name, component in new.components.items():
            self.pair(old.components[name], component)
        for name, function in new.functions.items():
            if self.differs(old.functions[name], function):
                self.add(new, "code", self.new.find_names(function.start, function.end), key=make_key(new, name), **self.write_function(new, function))
        for name in {**old.values, **new.values}:
            self.pair_values(old, new, name)
        self.pair_children(old, new)

    def align(self, old, new, parent):
        return align(*([(node, doc.read_words(node.start, node.end)) for node in nodes] for doc, nodes in ((self.old, old), (self.new, new))),
                     self.find_place(parent), self.can_mix)

    def can_mix(self, old, new):
        """Whether an object can have something of a person, and nothing tells which of its neighbors it is now."""
        # Another component in it can have the same ids as the one in its neighbor.
        ids, now = (list_own_ids(top) for top in (old, new))
        if ids and ids == now:
            return False
        files = self.was.files
        return any(part.id or part.functions or read_type(part) not in STILL | files.roots.keys() or any(map(is_handler, part.values))
                   or any("readonly" not in header for header in part.declared.values()) for part in files.walk(old))

    def pair_children(self, old, new):
        pairs, later = self.align(old.children, new.children, new), []
        for at, (before, after) in reversed([*enumerate(pairs)]):
            if before and after:
                self.pair_or_replace(before, after, later)
            elif after:
                # The jobs run in this order, thus the objects before this one are still the old ones.
                self.make(after, later, earlier=[self.names.place(other) for other, _ in pairs[:at] if other])
            else:
                self.drop(before, new)
            if after:
                later.insert(0, self.names.place(after))

    def pair_or_replace(self, old, new, later=(), name=""):
        count = len(self.jobs)
        try:
            self.pair(old, new)
        except Conflict:
            raise
        except Cold as reason:
            if self.was.files.holds_reached(old) or self.now.files.holds_reached(new):
                raise Conflict(reason) from None
            del self.jobs[count:], self.uses[count:]
            self.gone += old.walk()
            try:
                if self.bound:
                    raise
                self.refuse_running(self.was, old)
                if names := {name} - {""} or self.now.files.find_holders(new):
                    self.make(new, (), name=min(names))
                else:
                    self.refuse_drop(old, new)
                    self.make(new, later, drop=self.names.place(old))
            except Cold:
                # The first reason is the one that a person knows from the save.
                raise reason from None

    def pair_values(self, old, new, name):
        was, now = old.values.get(name), new.values.get(name)
        place = f"{name} at {self.find_place(new)}"
        if was and now and was.nodes and now.nodes and (was.is_list, len(was.nodes)) == (now.is_list, len(now.nodes)):
            for before, after in self.align(was.nodes, now.nodes, new):
                if COMPONENT_NAME.fullmatch(name) or "Component" in new.declared.get(name, ""):
                    self.pair_or_replace(before, after, name=name)
                else:
                    self.pair(before, after)
            return
        if was and now and not self.differs(was, now):
            return
        if was and was.nodes or now and now.nodes:
            raise Cold(f"{place} has other objects")
        if name == START:
            raise Cold(f"{place} runs only at the start")
        if name == "enabled" and read_type(new) in ("Behavior", "Transition"):
            raise Cold(f"{place} changed")
        if "alias" in new.declared.get(name, ""):
            raise Cold(f"{place} is an alias")
        is_changed_code = is_code(new, name)
        if is_changed_code and not (was and now):
            raise Cold(f"{place} is new or gone")
        for value, version, node in ((was, self.was, old), (now, self.now, new)):
            if not value or value.is_literal:
                continue
            region = version.regions[node, name]
            if NOT_MOVABLE & region.words or value.function and not can_replace(value.function) or name in node.declared and value.function:
                raise Cold(f"{place} has a syntax that cannot change in the open app")
            if region.kind == "binding" and (not value.has_result or version.traces.runs_alone(region)):
                raise Cold(f"{place} has statements" if not value.has_result else f"{place} does more than to give a value")
        used = self.new.find_names(now.start, now.end) if now else set()
        if is_changed_code:
            if (was.function and was.function.header) != (now.function and now.function.header):
                raise Cold(f"{place} has other parameters")
            if self.now.traces.runs_alone(self.now.regions[new, name]) and not self.was.traces.runs_alone(self.was.regions[old, name]):
                raise Cold(f"{place} does more than to draw")
            is_handled = name not in new.declared
            self.add(new, "code", used, key=make_key(new, name), code=self.write_answer(now, not is_handled), isHandler=is_handled,
                     trace=self.names.trace(new, name))
            return
        paths = self.refuse_conflict(new, name, was and now, place)
        if not now and (not CAN_RESET.fullmatch(name) or name in new.declared):
            raise Cold(f"{place} has no value any more")
        self.add(new, "set", used, path=name, given=self.now.files.list_given(new, name),
                 isShared=any(path.rpartition(".")[2] in ("enabled", "visible") for path in paths),
                 was=f"({was.text})" if was and was.is_literal else "", code=self.write_answer(now, True) if now else "", isLiteral=bool(now and now.is_literal))

    def refuse_conflict(self, node, name, is_there, place):
        files = self.now.files
        files.refuse_unsafe(node, name, self.find_place(node))
        files.refuse_conflict(node, name, self.find_place(node))
        paths = files.find_paths(node, name)
        if is_given(paths, self.bound):
            raise Cold(f"code can give {name} a binding")
        if any(overlap(path, other) for path in paths for other in files.setters):
            raise Conflict(f"{place} also changes in a state, a binding or an animation")
        self.paths |= paths
        if not is_there and any(overlap(name, other) for base in files.list_bases(node) for other in base.values):
            raise Cold(f"{place} can also have a value in {node.type}")
        return paths

    def write_answer(self, value, is_closure):
        """The code of a value: a function that gives it, or for a handler, code that can read the values of its signal."""
        part = value.function or value
        code = self.text.write(part.start, part.end)
        if value.function and not value.function.is_expression:
            code = f"{{{code}\n}}"
        elif not value.is_block:
            code = f"{{{code}\n}}" if value.is_statement else f"{{ return ({code}\n); }}"
        return f"function () {code}" if is_closure else f"(function () {code}).call(this)"

    def refuse_running(self, version, node):
        """What code did when its object came, it does again for a new object, and does not take back for one that goes."""
        if version.files.is_held:
            raise Cold("a state, a binding or an animation can hold the changed object")
        for part in version.files.walk(node):
            if part in version.traces.owners:
                raise Cold(f"code of {part.type} in {node.type} of {self.file} runs on its own")
            if "focus" in part.values:
                raise Cold(f"{part.type} in {node.type} of {self.file} takes the focus")
            if "target" in part.values or read_type(part) in ("Binding", "State"):
                raise Cold(f"{part.type} in {node.type} of {self.file} can set a value of another object")

    def refuse_drop(self, old, new=None):
        if old.on or NOT_AN_ITEM.fullmatch(read_type(old)):
            raise Cold(f"Qt cannot delete the {old.type} of {self.file} alone")
        self.refuse_outside_use([*old.walk(), *(new.walk() if new else ())], new)

    def refuse_outside_use(self, nodes, new):
        end = len(self.new.text)
        used = self.new.find_names(0, new.start if new else end) | self.new.find_names(new.end if new else end, end)
        if names := used & {node.id for node in nodes if node.id}:
            raise Cold(f"other parts of {self.file} use {min(names)}")

    def refuse_missing(self, new):
        """Qt finds such an error only when code of the app can already have seen the other new parts, and can have saved something."""
        todo, seen = [new], set()
        while todo:
            node = todo.pop()
            if node in seen:
                continue
            parts = [node, *self.now.files.list_bases(node)]
            seen.update(parts)
            if missing := {name for part in parts for name in list_required(part)} - {name for part in parts for name in part.values}:
                raise Cold(f"{node.type} in {self.find_place(new)} has no value for the required property {min(missing)}")
            for part in parts:
                # What is in a component comes later.
                todo += [child for child in part.children if not self.now.files.is_component(child)]
                todo += [inner for name, value in part.values.items() for inner in value.nodes
                         if not COMPONENT_NAME.fullmatch(name) and "Component" not in part.declared.get(name, "")]

    def drop(self, old, parent):
        self.refuse_running(self.was, old)
        self.refuse_drop(old)
        self.gone += old.walk()
        if self.was.files.is_component(old):
            raise Cold(f"{self.find_place(parent)} has no component any more")
        if self.was.files.holds_reached(old):
            raise Conflict(f"code can have made objects from a component in the {old.type} that is gone")
        self.add(parent, "make", set(), drop=self.names.place(old), before=[])

    def make(self, new, later, earlier=(), drop=None, name=""):
        parent, place = new.parent, self.find_place(new)
        self.refuse_other(parent)
        types = {read_type(node) for node in new.walk()}
        if new.on or read_type(new) in CLOSED or not is_open(parent) or types & {name for node in self.new.nodes for name in node.components}:
            raise Cold(f"{place} is new")
        if not name and self.now.files.is_component(new):
            raise Cold(f"{place} is new")
        if not name and any("default" in header for base in (parent, *self.now.files.list_bases(parent)) for header in base.declared.values()):
            raise Cold(f"{place} is new, and {parent.type} puts its children where it wants")
        self.refuse_running(self.now, new)
        self.refuse_outside_use(new.walk(), new)
        if not name:
            self.refuse_missing(new)
        self.made += new.walk()
        for node in new.walk():
            self.count += 1
            node.uid, node.part = self.count, new.uid if node is not new else self.count
        text = add_marks(self.new, self.file, self.names.version, self.now.traces, new)
        if name:
            part = text if read_type(new) == "Component" else f"Vif.Component {{ {text} }}"
            text = f"Vif.QtObject {{ property var part: {part} }}"
        text = f"{self.write_imports()}{chr(10) * (self.new.find_line(new.start) - 1)}{text}"
        self.add(new, "make", self.new.find_names(new.start, new.end), name=name, made=new.uid, text=text, file=self.file.rpartition("/")[2], drop=drop, before=[*later], after=[*earlier],
                 scopes=[] if name else [*self.list_scopes(new)], known=[] if name else [*self.list_known(new)], **self.names.place(parent))

    def list_known(self, new):
        """Files that Qt can read only when all the types of a new part are of the app or of Qt. A type of another module can need a value that we cannot see."""
        files, types = self.now.files, defaultdict(set)
        for node in files.walk(new):
            # `Parts.Card` can be a file of the app, and `Kit.Card` cannot.
            if "." in node.type or node.type not in files.roots:
                types[files.files[node]].add(node.type)
        for file, names in types.items():
            lines = read_imports(files.docs[file])
            own = [line for line in lines if re.match(r"import\s+(?:[\"']|Qt|fbx\.)", line)]
            if len(own) < len(lines):
                parts = [f"property Vif.Component _q{at}: Vif.Component {{ {name} {{}} }}" for at, name in enumerate(sorted(names))]
                yield file.rpartition("/")[2], f"import QtQml 2.15 as Vif; {' '.join(own)} Vif.QtObject {{ {' '.join(parts)} }}"

    def list_scopes(self, top):
        """The ids outside a new part that the code of each of its objects uses, and the other names.

        In the file, an id is the first to have a name, then the object itself, and then the top object of the file. In the
        new part, the top object of the part comes before all of the file.
        """
        inner, regions = {node: [*list_around(node)] for node in top.walk()}, defaultdict(list)
        for region in list_regions(self.new):
            regions[region.node].append(region)
        for node, around in inner.items():
            used = {name for region in regions[node] for name in self.new.find_names(region.start, region.end) - region.locals - KEYWORDS}
            is_there = is_open(node) and not any(is_unit(part) for part in around[:around.index(top)])
            ids = {name for name in used if name in self.new.ids and self.new.ids[name] not in inner}
            if used:
                yield {"id": self.names.id(node) if is_there else "", "ids": sorted(ids), "names": sorted(used - self.new.ids.keys()) if node is not top else []}

    def list_readers(self):
        """The code that can use a changed value, also through bindings and functions. An object that comes after the update first has the old one."""
        nodes, files, traces = {node.uid: node for node in self.new.nodes}, self.now.files, self.now.traces
        names, todo = set(), []
        for job in self.jobs:
            if job["do"] == "make":
                names |= {"children", "data"} | SIZES
            elif job["do"] == "set":
                todo.append((nodes[job["uid"]], job["path"]))
            else:
                names.add(job["trace"].partition("@")[0])
        regions = [(file, region) for file, doc in self.now.docs.items() for region in list_regions(doc)]

        def is_read(region):
            return bool(region.words & names) or traces.is_unclear(region.lookups)

        bindings = [region for _, region in regions if region.kind in ("binding", "function")]
        while True:
            for node, name in todo:
                paths = files.find_paths(node, name) if node else {name}
                names |= {part for path in paths for part in (path.partition(".")[0], path.rpartition(".")[2])}
                if files.can_resize(node, name.partition(".")[0]):
                    names |= SIZES
            todo = [(region.node, region.name) for region in bindings if is_read(region)]
            bindings = [region for region in bindings if not is_read(region)]
            if not todo:
                break
        signals = {f"on{name[0].upper()}{name[1:]}Changed" for name in names if name}
        for file, region in regions:
            if region.kind in ("function", "handler") and (is_read(region) or region.name.rpartition(".")[2] in signals):
                yield Names(file, 0).trace(region.node, region.name)

    def write_imports(self):
        """All the imports in one line."""
        return "import QtQml 2.15 as Vif; " + "".join(f"{line} " for line in read_imports(self.new))


def drop_empty(folder):
    """Windows keeps the capitals of a folder that is there, and a file cannot come in its place."""
    for path in sorted(folder.rglob("*"), reverse=True):
        if path.is_dir():
            # A folder with files stays.
            with suppress(OSError):
                path.rmdir()


class Hot:
    """`folder` has the files of the open version as the app wrote them, and `running`, a folder in `place`, has them with our additions."""

    def __init__(self, folder, place, entry="", is_program=False):
        self.entry, self.is_program = entry, is_program
        self.runtime = "qrc:/vif/runtime.js" if is_program else Path(__file__).with_name("runtime.js").as_uri()
        self.folder, self.running, self.has_new_font = folder, place / "0", False
        self.version, self.docs, self.plain, self.now = 0, {}, set(), None
        self.names = {}
        # The names of functions that code on its own can call only since an update. The open files do not tell when these run.
        self.hidden = set()
        # The names of the values that updates set. A late object can first get a binding of code, and then those.
        self.paths = set()
        # Whether the app that runs came from the files in `running`.
        self.is_open = False
        # What the last `prepare` changed in `running`, for an app that stays when its next version does not start.
        self.before = {}

    def copy(self):
        other = copy(self)
        other.plain = {*self.plain}
        return other

    def list_names(self):
        return sorted(path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*") if path.is_file())

    def prepare(self):
        """Write all the files for a new start of the app. The time of a file tells Qt whether it is still correct."""
        self.is_open, self.version, self.hidden, self.paths, self.before, names = False, 0, set(), set(), {}, self.list_names()
        has_new_font = any((self.running / name).is_file() and not cmp(self.folder / name, self.running / name)
                           for name in names if name.endswith(FONTS))
        if has_new_font:
            self.has_new_font = True
            # Qt reads the font at an address one time.
            self.running = self.running.with_name(str(int(self.running.name) + 1))
        for file in [*self.running.rglob("*")]:
            if file.is_file() and (name := file.relative_to(self.running).as_posix()) not in names:
                self.before[name] = file.read_bytes()
                file.unlink()
        drop_empty(self.running)
        self.docs, self.unreadable = {name: doc for name, doc in self.docs.items() if name in names}, set()
        for name in names:
            if name.endswith((".qml", *SCRIPTS)):
                try:
                    self.docs[name] = self.read(name)
                except Unreadable:
                    self.docs.pop(name, None)
                    self.unreadable.add(name)
        self.names = self.read_names(names)
        self.now = Version(dict(self.docs), self.find_names)
        for name in names:
            source, target = self.folder / name, self.running / name
            data = self.mark(name).encode() if name.endswith((".qml", *SCRIPTS)) else None
            if target.is_file() and (cmp(source, target) if data is None else target.read_bytes() == data):
                continue
            self.before[name] = target.read_bytes() if target.is_file() else None
            target.parent.mkdir(parents=True, exist_ok=True)
            if data is None:
                copyfile(source, target)
            else:
                target.write_bytes(data)

    def finish(self):
        """The app runs with the files of the last `prepare`."""
        self.is_open, self.before = True, {}
        for old in [*self.running.parent.glob("*")]:
            if old != self.running:
                rmtree(old, ignore_errors=True)

    def mark(self, name):
        if name in self.unreadable or name in self.plain:
            return self.read_text(name)
        doc = self.docs[name]
        if not doc.root:
            return add_script_marks(doc, name, self.version, self.now.traces)
        return add_marks(doc, name, self.version, self.now.traces).replace(IMPORT_PLACE, f'import "{self.runtime}" as VifRuntime;', 1)

    def use_plain(self, name):
        """Qt refuses our additions in this file, thus a change of it needs a new start."""
        if name in self.plain or not (self.folder / name).is_file() or not name.endswith((".qml", *SCRIPTS)):
            return False
        self.plain.add(name)
        self.before.setdefault(name, (self.running / name).read_bytes())
        copyfile(self.folder / name, self.running / name)
        return True

    def read_text(self, name):
        # Without a change of the line ends, thus all the places stay correct.
        return (self.folder / name).read_bytes().decode("utf-8", "replace")

    def read(self, name):
        """The file as it is now. Without a change, its objects keep their numbers."""
        text = self.read_text(name)
        if name in self.docs and self.docs[name].text == text and not self.docs[name].is_changed:
            return self.docs[name]
        # An error in the additions belongs to the old text.
        self.plain.discard(name)
        return read_first(name, text)

    def plan(self, before, keeper):
        """The update from the open version, or the reason against one. `before` has the old bytes of each changed file, and `keeper` is the text of the
        state keeper or ""."""
        if not self.is_open:
            raise Cold("the last version did not open")
        self.version += 1
        docs, pictures, names = {}, [], {*self.list_names()}
        for name, data in before.items():
            if data is None or name not in names:
                raise Cold(f"{name} is {'new' if data is None else 'gone'}")
            if name.endswith(PICTURES):
                pictures.append(name)
            elif not name.endswith((".qml", *SCRIPTS)):
                raise Cold(f"{name} changed")
            else:
                try:
                    docs[name] = read(name, self.read_text(name))
                except Unreadable as error:
                    raise Cold(f"{name} has a syntax that the preview does not know: {error}") from None
        self.refuse_unseen(docs)
        new = Version(self.docs | docs, self.find_names, self.now) if docs else self.now
        self.now.refuse_other_traces(new)
        new.files.hides_creator |= self.is_deaf(keeper)
        # An object that comes later can then have a first value from code, and an update sets another one.
        if self.paths and new.files.hides_creator and not self.now.files.hides_creator:
            raise Cold("code can now make an object in a way that the preview does not hear")
        changes = {name: Comparison(name, self.now, new, self.version * PARTS, self.hidden) for name in docs}
        for name, change in changes.items():
            change.compare()
            # Also in the files of their types.
            found = [*(part for version, nodes in ((self.now, change.gone), (new, change.made)) for node in nodes for part in version.files.walk(node)),
                     *(part for node, _ in change.uses for part in (node, *new.files.list_bases(node))),
                     *(user for version, nodes in ((self.now, change.gone), (new, [*change.made, *(node for node, _ in change.uses)])) for node in nodes
                       for user in version.files.list_users(node))]
            if self.is_program and any("objectName" in node.values for node in found):
                raise Cold("the program can find the changed object by its name")
            # `evaluate` of a check sees the ids of the entry, and Qt cannot give an id to another object.
            if name == self.entry and (lost := list_wide_ids(change.gone) & change.new.ids.keys()):
                raise Cold(f"{name} has a new object for the id {min(lost)}")
            new.refuse_outer_use(name, {node.id for node in (*change.gone, *change.made) if node.id})
        if is_given(self.paths, new.traces.bound - self.now.traces.bound):
            raise Cold("code can now also give a value that an update set")
        # An item that moved to another place in the files is also made again.
        if any(change.bound and change.gone for change in changes.values()) and any(change.made for change in changes.values()):
            raise Cold("code can give the changed part a binding")
        for name, change in changes.items():
            if name.endswith(SCRIPTS) and change.jobs:
                refuse_worker(new.docs, name)
        for name in pictures:
            refuse_drawn(new.docs, name)
        self.paths = self.paths.union(*(change.paths for change in changes.values()))
        return Update(new, {"version": self.version, "files": {name: change.jobs for name, change in changes.items() if change.jobs},
                            "readers": {name: [*change.list_readers()] for name, change in changes.items() if change.jobs}, "pictures": pictures,
                            "hasKeeper": bool(keeper)})

    def is_deaf(self, keeper):
        """Whether code without our additions can give first values to a new object."""
        try:
            doc = read_qml(keeper) if keeper else None
        except Unreadable:
            return True
        regions = list_regions(doc) if doc else []
        return bool(doc and doc.loads) or any(region.hides_creator or region.unclear for region in regions) or any(
            region.gives for name in self.plain & self.docs.keys() for region in list_regions(self.docs[name]))

    def refuse_unseen(self, docs):
        """What the code of some files does, the preview cannot see."""
        for name in self.unreadable:
            raise Cold(f"{name} has a syntax that the preview does not know")
        for name in self.plain:
            if name in docs:
                raise Cold(f"{name} has a syntax that the preview does not know")

    def write(self, update):
        """Make the update the open version. Components that the app compiles from now on come from these files."""
        self.hidden |= update.version.traces.tracked - self.now.traces.tracked
        old, self.now, self.docs = self.docs, update.version, dict(update.version.docs)
        for name, doc in self.docs.items():
            if doc is not old[name]:
                doc.is_changed = True
                (self.running / name).write_bytes(self.mark(name).encode())
        for name in update.job["pictures"]:
            copyfile(self.folder / name, self.running / name)

    def find_names(self, file):
        """The names under which other files use the component of this one."""
        # Qt knows `Page.ui.qml` as `Page`.
        name = file.rpartition("/")[2]
        return {name.partition(".")[0], *self.names.get(name, ())}

    def read_names(self, names):
        """The names that each `qmldir` gives a file, without its folder: Qt can also take it from `+selector`."""
        found = defaultdict(set)
        for name in names:
            if name.rpartition("/")[2] == "qmldir":
                for line in self.read_text(name).lstrip("\ufeff").splitlines():
                    words = re.sub(r"#.*|^\s*(internal|singleton)\s", "", line).split()
                    if words:
                        found[unquote(words[-1]).rpartition("/")[2]].add(words[0])
        return found


def mark_keeper(keeper):
    """The text of the state keeper, with our additions where it gives first values to a new object."""
    try:
        doc = read_qml(keeper.decode("utf-8", "replace"))
    except Unreadable:
        return keeper
    text = Text(doc.text)
    for region in list_regions(doc):
        for start, end, is_sure in region.gives:
            text.wrap(start, end, "JSON.vif.give(", f", {json.dumps(is_sure)})")
    return text.write().encode()


def list_required(node):
    yield from (name for name, header in node.declared.items() if "required" in header)
    # `required title` for a property of its type.
    yield from (words[-1] for words in map(str.split, node.others) if words[0] == "required")


def read_imports(doc):
    tokens = doc.tokens[:len(doc.head)]
    starts = [at for at, token in enumerate(tokens) if token.is_on_new_line or tokens[at - 1].text == ";"] + [len(tokens)]
    lines = [doc.text[tokens[first].start:tokens[end - 1].end].rstrip(";") for first, end in pairwise(starts)]
    return [f"{line};" for line in lines if not line.startswith("pragma")]


def list_wide_ids(nodes):
    """The ids that all of their file has, and not only one component in it."""
    return {node.id for node in nodes if node.id and not any(is_unit(part) and part.parent for part in list_around(node))}


def list_own_ids(top):
    """The ids in an object, without those in the components in it."""
    return {node.id for node in top.walk() if node.id and not any(is_unit(part) for part in takewhile(lambda part: part is not top, list_around(node)))}


def read_first(name, text):
    doc = read(name, text)
    for uid, node in enumerate(doc.nodes):
        node.uid = uid
    return doc


def join(file, path):
    return posixpath.normpath(posixpath.join(posixpath.dirname(file), path))


def refuse_worker(docs, name):
    """A `WorkerScript` has its own copy of a script, out of our reach."""
    todo, done = set(), set()
    for file, doc in docs.items():
        for node in doc.nodes:
            if read_type(node) == "WorkerScript" and "source" in node.values:
                source = node.values["source"]
                if not source.is_literal:
                    raise Cold(f"a WorkerScript of {file} can use {name}")
                todo.add(join(file, source.text[1:-1]))
    while todo:
        file = todo.pop()
        done.add(file)
        if file in docs:
            todo |= {join(file, token.text[1:-1]) for token in docs[file].tokens if token.kind == "text" and token.text[1:-1].endswith(SCRIPTS)} - done
    if name in done:
        raise Cold(f"a WorkerScript uses {name}")


def refuse_drawn(docs, name):
    """Only the image types of Qt can read a picture again."""
    stem = name.rpartition("/")[2]
    # Code can put the name together, thus without a user, each file can be one.
    users = {file: doc for file, doc in docs.items() if stem in doc.text} or docs
    for file, doc in users.items():
        if re.search(r"<img|Canvas|Shader|Cursor", doc.text):
            raise Cold(f"{file} can draw {name} itself")
    for file, doc in docs.items():
        if any(node.parent and read_type(node).endswith("Window") for node in doc.nodes):
            raise Cold(f"the second window in {file} can show {name}")
