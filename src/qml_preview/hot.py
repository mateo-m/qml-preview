"""Change an app while it runs.

`Hot` keeps a second copy of the files of an app, with small additions that let `runtime.js` reach each object. It compares
two versions of a file, and writes down what `runtime.js` has to do: its jobs. Where that is not safe, it raises `Cold`, and
the preview opens the app again. No line gets another number, thus the messages of Qt name the correct ones.

A hot update is safe if a new start gives the same, and these make it so:
- A changed value is one that Qt can change at any time, and nothing else sets it (`conflict.py`).
- Code that runs on its own did not use a value that the update changes, and does not run during the update (`trace.py`).
- The new code has the same meaning in the new place.
"""
import json
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass
from filecmp import cmp
from functools import cached_property
from itertools import pairwise
from shutil import copyfile, rmtree
from zlib import crc32

from .conflict import DERIVED, GEOMETRY, INHERITED, LOADED, PAINT, SHAPES, SIZES, Cold, Files, overlap
from .syntax import Unreadable, read_qml, read_script
from .trace import CLOSED, HOLDS_COMPONENT, KEYWORDS, USER_SIGNALS, Text, Traces, is_handler, is_unit, list_around, list_regions, read_type

SCRIPTS = (".js", ".mjs")
FONTS = (".otf", ".ttc", ".ttf")
PICTURES = (".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp")
# In the place where `program.py` imports `runtime.js`.
IMPORT_PLACE = "/*qml-preview*/"
COMPONENT_NAME = re.compile(r"(?:.*[.a-z])?(?:[cC]omponent|[dD]elegate|footer|header|highlight|sourceComponent)")
# Qt can only delete items.
NOT_AN_ITEM = re.compile(r"\w*(?:Animation|Animator|Behavior|Binding|Component|Connections|Gradient|Model|Object|Settings|Shortcut|State|Timer|Transition|Translate|Rotation|Scale|Window)")
# What gets back its first value from `undefined`. Without an anchor, an item stays at its last place.
CAN_RESET = re.compile(r"width|height|anchors\.(?:bottom|left|right|top)Margin")
START = "Component.onCompleted"
# Code that we put in front of the old one has other values for these.
NOT_MOVABLE = {"arguments", "await", "eval", "super", "this", "yield"}
# Each version numbers its new objects from its own number times this one.
PARTS = 10_000
# In `Version.users`, for a value that Qt can change on its own.
QT = "*"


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
        self.mark, self.version = f"{crc32(file.encode()):08x}", version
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

    def enter(self, region, is_own, is_unclear, uses):
        return (f"enter({json.dumps(self.trace(region.node, region.name))}, {self.version}, {json.dumps(is_own)}, "
                f"{json.dumps(is_unclear)}, [{uses}])")


def make_key(node, name):
    return f"k{node.uid}_{name.replace('.', '_')}"


def can_replace(function):
    return "*" not in function.header.partition("(")[0] and not function.header.startswith("async") and "{" not in function.params


def is_code(node, name):
    """Whether a changed value of this name is code that we put in front of the old one, and not a value to set."""
    if name in node.declared:
        return "readonly" in node.declared[name] and "alias" not in node.declared[name]
    return is_handler(name)


def add_marks(doc, file, version, traces, files, top=None):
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
                text.wrap(function.start, None, f" if ({word}) return {call};")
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
        is_top = node is top or is_unit(node)
        if is_top:
            unit, code = {"uids": [], "keys": [], "watched": []}, names.code(node)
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
            elif not value.is_literal and not files.is_safe(node, name):
                # What a `Timer` or a `Connections` did at an earlier value, its handlers tell.
                is_past = read_type(node) in ("Connections", "Timer")
                unit["watched"].append(f"[{names.id(node)}, {json.dumps('=' * is_past + name.partition('.')[0])}]")
        for name, function in node.functions.items():
            if can_replace(function):
                word = f"{code}.{make_key(node, name)}"
                text.wrap(function.start, None, f" if ({word}) return {word}.apply(this, arguments);")
                if name not in traces.effects:
                    unit["keys"].append(make_key(node, name))
        if read_type(node) in ("Behavior", "Transition"):
            # After a new start, a value has no old one to move from.
            if not (enabled := node.values.get("enabled")):
                text.wrap(node.open, None, " enabled: JSON.qmlPreview.isMoving;")
            elif not enabled.is_block and not enabled.is_statement:
                text.wrap(enabled.start, enabled.end, "JSON.qmlPreview.isMoving && (", ")")
        for child in node.inner:
            visit(child, unit, code)
        if is_top:
            text.wrap(node.open, None, f" property var {code}: JSON.qmlPreview.makeCodes({json.dumps(file)}, {json.dumps(unit['keys'])}, {version}, "
                                       "function (_qt) { return eval(_qt); });")
            words = (f"JSON.qmlPreview.open({names.id(node)}, {json.dumps(code)}, {json.dumps(unit['uids'])}, [{', '.join(unit['watched'])}]);")
            start = node.values.get(START)
            if not start:
                text.wrap(node.open, None, f" {START}: {words}")
            elif start.function and start.function.is_expression:
                text.wrap(start.function.start, start.function.end, f"{{ {words} return (", "); }")
            elif start.function:
                text.wrap(start.function.start, None, f" {words}")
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
        text.wrap(doc.functions[name].start, None, f" if ({code} && {code}.{name}) return {code}.{name}.apply(this, arguments);")
    for call in traces.list_calls(file, doc, names):
        text.wrap(*call)
    keys = json.dumps([name for name in functions if name not in traces.effects])
    # The engine of a `WorkerScript` does not have `runtime.js`.
    idle = "{ isIdle: true, openScript: function () {}, enter: function () {}, see: function (it) { return it; }, write: function (it) { return it; } }"
    return text.write() + (f"\nfunction {code}_() {{ return JSON.qmlPreview || (JSON.qmlPreview = {idle}); }}\n"
                           f"var {code} = {code}_().openScript({json.dumps(file)}, {keys}, {version}, function (_qt) {{ return eval(_qt); }});\n")


def align(old, new, place):
    """Pairs of an old and a new object, in the new order. One of the two is None for a deleted or an added object.

    Each of them has its words. Two objects without a change belong together only where no other pairs are possible.
    """
    if len(old) == len(new):
        changed = [(before, after) for before, after in zip(old, new, strict=True) if before[1] != after[1]]
        if {before[1] for before, _ in changed} & {after[1] for _, after in changed}:
            raise Cold(f"objects of {place} changed their order")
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

    def __init__(self, docs, read_names):
        self.docs, self.traces, self.files = docs, Traces(docs), Files(docs, read_names)
        self.regions = {(region.node or doc, region.name): region for region, doc in self.traces.homes.items()}
        # The names of the bindings and functions that use a name. A function of a script has a "()", because QML can have a property of that name.
        self.users = defaultdict(set)
        self.quiet = ({name for doc in docs.values() for node in doc.nodes for name in (*node.declared, *node.functions)} | PAINT) - DERIVED
        for region, doc in self.traces.homes.items():
            if region.kind in ("binding", "function"):
                names = {region.name.partition(".")[0] if region.node else f"{region.name}()"} | self.files.list_targets(region, doc)
                for word in self.list_reads(region, doc):
                    self.users[word] |= names

    def list_reads(self, region, doc):
        """The names that a change can have for the code of a region to give something else."""
        looks = {name for holder, used in region.names.items() for name in used if holder or name not in doc.ids} | {look[2] for look in region.looks}
        # What `item[name]` and the functions of Qt read, the app tells when they run.
        looks = {name for name in looks if not re.search(r"\W", name)}
        return region.reads | {f"{name}()" for name in region.script_reads} | ({QT} if looks - self.quiet else set())

    def refuse_other_traces(self, new):
        """The open files only have our additions for the code that ran on its own at that time."""
        for name in ("functions", "effects", "tracked"):
            old, now = set(getattr(self.traces, name)), set(getattr(new.traces, name))
            if old != now:
                raise Cold(f"other code can run on its own: {min(old ^ now)}()")
        if (self.traces.calls ^ new.traces.calls) & USER_SIGNALS:
            raise Cold("code calls the signal of an input")

    def follow(self, names):
        """The names of all the values that can change with those. With QT, that is also each one that is not `quiet`."""
        found, todo = set(), {*names}
        while todo:
            found |= todo
            todo = {user for name in todo for user in self.users[name]}
            if found & SHAPES:
                todo |= SIZES
            if found & INHERITED:
                todo |= INHERITED
            if any(not name.endswith("()") for name in found - self.quiet - SHAPES - SIZES - INHERITED - LOADED):
                todo.add(QT)
            todo -= found
        return found

    def list_still(self, moves):
        """Each object with those names of `moves` that cannot change there, because no binding of that object uses one of them."""
        still = {}
        for file, doc in self.docs.items():
            for node in doc.nodes:
                bases = [node, *self.files.list_bases(node)]
                names = moves & {name for part in bases for name in (*part.declared, *(PAINT & part.values.keys()))}
                if is_open(node) and names:
                    family = [*bases, *self.files.list_users(node)]
                    still[file, node.uid, Names(file, 0).id(node)] = {
                        name for name in names if not self.files.is_target(node, name) and not any(self.is_moved(part, name, moves) for part in family)}
        return still

    def is_moved(self, node, name, moves):
        """Whether a binding for this value uses one of the names."""
        regions = [self.regions[node, path] for path, value in node.values.items()
                   if path.partition(".")[0] == name and not value.nodes and not value.is_literal]
        doc = self.docs[self.files.files[node]]
        return "alias" in node.declared.get(name, "") or any(not moves.isdisjoint(self.list_reads(region, doc)) for region in regions)


class Comparison:
    """The jobs that turn one version of a file into the next one."""

    def __init__(self, file, old, new, count):
        self.file, self.was, self.now, self.count = file, old, new, count
        self.old, self.new = old.docs[file], new.docs[file]
        self.names, self.changed = Names(file, count // PARTS), set()
        # The jobs, and for each of them, its object and the ids that its code uses.
        self.jobs, self.uses = [], []
        # The objects that go, also for a new one in their place.
        self.gone = []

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
            if far := [name for name in ids if self.new.ids[name].part not in parts]:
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
                self.jobs.append({"do": "script", "name": name, **self.write_function(None, function)})

    def differs(self, old, new):
        return self.old.read_words(old.start, old.end) != self.new.read_words(new.start, new.end)

    def find_place(self, node):
        return f"{self.file}:{self.new.find_line(node.start)}"

    def write_function(self, node, function):
        if not can_replace(function) or NOT_MOVABLE - {"arguments", "this"} & self.now.regions[node or self.new, function.name].words:
            raise Cold(f"{function.name}() of {self.file} has a syntax that cannot change in the open app")
        self.changed.add(function.name)
        # A type is for the function in the file, which calls this one.
        params = re.sub(r":\s*[\w.<>]+", "", function.params)
        return {"trace": self.names.trace(node, function.name), "code": f"function {params} {{{self.text.write(function.start, function.end)}\n}}"}

    def add(self, node, do, used, **fields):
        """`used` has the names in the code of the job."""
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

    def pair_children(self, old, new):
        pairs = align(*([(node, doc.read_words(node.start, node.end)) for node in parent.children]
                        for doc, parent in ((self.old, old), (self.new, new))), self.find_place(new))
        later = []
        for before, after in reversed(pairs):
            if before and after:
                self.pair_or_replace(before, after, later)
            elif after:
                self.make(after, later)
            else:
                self.drop(before, new)
            if after:
                later.insert(0, self.names.place(after))

    def pair_or_replace(self, old, new, later=(), name=""):
        count, changed = len(self.jobs), {*self.changed}
        try:
            self.pair(old, new)
        except Cold as reason:
            del self.jobs[count:], self.uses[count:]
            self.changed = changed
            self.gone += old.walk()
            try:
                self.refuse_running(self.was, old)
                if name or read_type(new.parent) in HOLDS_COMPONENT:
                    self.make(new, (), name=name or "delegate")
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
            for before, after in zip(was.nodes, now.nodes, strict=True):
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
        self.changed.add(name.partition(".")[0])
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
        self.refuse_conflict(new, name, was and now, place)
        if not now and (not CAN_RESET.fullmatch(name) or name in new.declared):
            raise Cold(f"{place} has no value any more")
        self.add(new, "set", used, path=name, code=self.write_answer(now, True) if now else "", isLiteral=bool(now and now.is_literal))

    def refuse_conflict(self, node, name, is_there, place):
        files = self.now.files
        if not files.is_safe(node, name):
            raise Cold(f"{place} does more than to change what a person sees")
        files.refuse_conflict(node, name, self.find_place(node))
        if not is_there and any(overlap(name, other) for base in files.list_bases(node) for other in base.values):
            raise Cold(f"{place} can also have a value in {node.type}")
        if name.startswith("Layout.") and any("Layout" in region.words for region in self.now.regions.values() if self.now.traces.is_tracked(region)):
            raise Cold(f"code that ran can use {place}")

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

    def drop(self, old, parent):
        self.refuse_running(self.was, old)
        self.refuse_drop(old)
        self.gone += old.walk()
        if read_type(parent) in HOLDS_COMPONENT:
            raise Cold(f"{self.find_place(parent)} has no component any more")
        self.changed |= {"children", "visible"}
        self.add(parent, "make", set(), drop=self.names.place(old), before=[])

    def make(self, new, later, drop=None, name=""):
        parent, place = new.parent, self.find_place(new)
        types = {read_type(node) for node in new.walk()}
        if new.on or read_type(new) in CLOSED or not is_open(parent) or types & {name for node in self.new.nodes for name in node.components}:
            raise Cold(f"{place} is new")
        if not name and read_type(parent) in HOLDS_COMPONENT:
            raise Cold(f"{place} is new")
        if not name and any("default" in header for base in (parent, *self.now.files.list_bases(parent)) for header in base.declared.values()):
            raise Cold(f"{place} is new, and {parent.type} puts its children where it wants")
        self.refuse_running(self.now, new)
        self.refuse_outside_use(new.walk(), new)
        for node in new.walk():
            self.count += 1
            node.uid, node.part = self.count, new.uid if node is not new else self.count
        text = add_marks(self.new, self.file, self.names.version, self.now.traces, self.now.files, new)
        if name:
            part = text if read_type(new) == "Component" else f"QmlPreview.Component {{ {text} }}"
            text = f"QmlPreview.QtObject {{ property var part: {part} }}"
        text = f"{self.write_imports()}{chr(10) * (self.new.find_line(new.start) - 1)}{text}"
        self.changed |= {"children", "visible"}
        self.add(new, "make", self.new.find_names(new.start, new.end), name=name, made=new.uid, text=text, file=self.file.rpartition("/")[2], drop=drop, before=[*later],
                 scopes=[] if name else [*self.list_scopes(new)], **self.names.place(parent))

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

    def write_imports(self):
        """All the imports in one line."""
        tokens = self.new.tokens[:len(self.new.head)]
        starts = [at for at, token in enumerate(tokens) if token.is_on_new_line or tokens[at - 1].text == ";"] + [len(tokens)]
        lines = [self.new.text[tokens[first].start:tokens[end - 1].end].rstrip(";") for first, end in pairwise(starts)]
        return "import QtQml 2.15 as QmlPreview; " + "".join(f"{line}; " for line in lines if not line.startswith("pragma"))


class Hot:
    """`folder` has the files of the open version as the app wrote them, and `running`, a folder in `place`, has them with our additions."""

    def __init__(self, folder, place, entry="", is_program=False):
        self.entry, self.is_program = entry, is_program
        self.folder, self.running, self.has_new_font = folder, place / "0", False
        self.version, self.docs, self.plain, self.now = 0, {}, set(), None
        # Whether the app that runs came from the files in `running`.
        self.is_open = False

    def list_names(self):
        return sorted(path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*") if path.is_file())

    def prepare(self):
        """Write all the files for a new start of the app. The time of a file tells Qt whether it is still correct."""
        self.is_open, self.version, names = False, 0, self.list_names()
        has_new_font = any((self.running / name).is_file() and not cmp(self.folder / name, self.running / name)
                           for name in names if name.endswith(FONTS))
        if has_new_font:
            self.has_new_font = True
            # Qt reads the font at an address one time.
            self.running = self.running.with_name(str(int(self.running.name) + 1))
        for old in [*self.running.parent.glob("*")]:
            if old != self.running:
                rmtree(old, ignore_errors=True)
        for file in [*self.running.rglob("*")]:
            if file.is_file() and file.relative_to(self.running).as_posix() not in names:
                file.unlink()
        self.docs, self.unreadable = {name: doc for name, doc in self.docs.items() if name in names}, set()
        for name in names:
            if name.endswith((".qml", *SCRIPTS)):
                try:
                    self.docs[name] = self.read(name)
                except Unreadable:
                    self.docs.pop(name, None)
                    self.unreadable.add(name)
        self.now = Version(dict(self.docs), self.find_names)
        for name in names:
            source, target = self.folder / name, self.running / name
            data = self.mark(name).encode() if name.endswith((".qml", *SCRIPTS)) else None
            if target.is_file() and (cmp(source, target) if data is None else target.read_bytes() == data):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if data is None:
                copyfile(source, target)
            else:
                target.write_bytes(data)

    def mark(self, name):
        if name in self.unreadable or name in self.plain:
            return self.read_text(name)
        doc = self.docs[name]
        if not doc.root:
            return add_script_marks(doc, name, self.version, self.now.traces)
        return add_marks(doc, name, self.version, self.now.traces, self.now.files)

    def use_plain(self, name):
        """Qt refuses our additions in this file, thus a change of it needs a new start."""
        if name in self.plain or not (self.folder / name).is_file() or not name.endswith((".qml", *SCRIPTS)):
            return False
        self.plain.add(name)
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

    def plan(self, before, has_keeper):
        """The update from the open version, or the reason against one. `before` has the old bytes of each changed file."""
        if not self.is_open:
            raise Cold("the last version did not open")
        self.version += 1
        docs, pictures = {}, []
        for path, data in before.items():
            name = path.relative_to(self.folder).as_posix()
            if data is None or not path.is_file():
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
        new = Version(self.docs | docs, self.find_names) if docs else self.now
        self.now.refuse_other_traces(new)
        changes = {name: Comparison(name, self.now, new, self.version * PARTS) for name in docs}
        for change in changes.values():
            change.compare()
            if self.is_program and any(node and "objectName" in node.values for node in [*change.gone, *(node for node, _ in change.uses)]):
                raise Cold("the program can find the changed object by its name")
            # `evaluate` of a check sees the ids of the entry, and Qt cannot give an id to another object.
            if name == self.entry and (lost := {node.id for node in change.gone if node.id and not any(is_unit(part) and part.parent for part in list_around(node))}
                                       & change.new.ids.keys()):
                raise Cold(f"{name} has a new object for the id {min(lost)}")
        for name, change in changes.items():
            if name.endswith(SCRIPTS) and change.jobs:
                refuse_worker(new.docs, name)
        for name in pictures:
            refuse_drawn(new.docs, name)
        moves = new.follow({name for change in changes.values() for name in change.changed} | (LOADED if pictures else set()))
        still, later = self.now.list_still(moves), new.list_still(moves)
        places = defaultdict(list)
        for (file, uid, name), names in still.items():
            if names := names & later.get((file, uid, name), set()):
                places[file].append([{"uid": uid, "id": name}, sorted(names)])
        return Update(new, {"version": self.version, "files": {name: change.jobs for name, change in changes.items() if change.jobs}, "pictures": pictures,
                            "hasKeeper": has_keeper, "moves": sorted(moves), "quiet": sorted(new.quiet - moves) if QT in moves else [], "still": places,
                            "canAll": QT in moves,
                            "shapes": sorted(GEOMETRY) if moves & GEOMETRY or QT in moves else []})

    def refuse_unseen(self, docs):
        """What the code of some files does, the preview cannot see."""
        for name in self.unreadable:
            raise Cold(f"{name} has a syntax that the preview does not know")
        for name in self.plain:
            if name in docs or any(self.now.traces.is_tracked(region) for region in list_regions(self.docs[name])):
                raise Cold(f"{name} has a syntax that the preview does not know")

    def write(self, update):
        """Make the update the open version. Components that the app compiles from now on come from these files."""
        old, self.now, self.docs = self.docs, update.version, dict(update.version.docs)
        for name, doc in self.docs.items():
            if doc is not old[name]:
                doc.is_changed = True
                (self.running / name).write_bytes(self.mark(name).encode())
        for name in update.job["pictures"]:
            copyfile(self.folder / name, self.running / name)

    def find_names(self, file):
        """The names under which other files use the component of this one."""
        path = self.folder / file
        lines = [line.split() for line in (path.parent / "qmldir").read_text("utf-8").splitlines()] if (path.parent / "qmldir").is_file() else []
        return {path.stem, *(words[-3] if len(words) > 2 else words[0] for words in lines if words and words[-1] == path.name)}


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
