"""Change an app while it runs.

`Hot` keeps a second copy of the files of an app, with small additions that let `runtime.js` reach each object. It compares
two versions of a file, and writes down what `runtime.js` has to do: its jobs. Where that is not safe, it raises `Cold`, and
the preview opens the app again. No line gets another number, thus the messages of Qt name the correct ones.
"""
import json
import os
import posixpath
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from filecmp import cmp
from itertools import pairwise
from shutil import copyfile, rmtree
from zlib import crc32

from .syntax import Unreadable, read_qml, read_script

SCRIPTS = (".js", ".mjs")
FONTS = (".otf", ".ttc", ".ttf")
PICTURES = (".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp")
# In the place where `program.py` imports `runtime.js`.
IMPORT_PLACE = "/*qml-preview*/"
# Qt reads these in its own way, and they cannot have an id or get a value later.
CLOSED = {"AnchorChanges", "ListElement", "ListModel", "PropertyChanges", "ScriptAction", "StateChangeScript"}
# The child of one of these is a component, not an object.
HOLDS_COMPONENT = {"Component", "DelegateChoice", "Instantiator", "Repeater"}
COMPONENT_NAME = re.compile(r"(?:.*[.a-z])?(?:[cC]omponent|[dD]elegate|footer|header|highlight|sourceComponent)")
# Qt can only delete items.
NOT_AN_ITEM = re.compile(r"\w*(?:Animation|Animator|Behavior|Binding|Component|Connections|Gradient|Model|Object|Settings|Shortcut|State|Timer|Transition|Translate|Rotation|Scale)")
# What gets back its first value from `undefined`.
CAN_RESET = re.compile(r"width|height|anchors\.(?:left|right|top|bottom|horizontalCenter|verticalCenter|baseline|fill|centerIn|(?:\w+M|m)argins?)")
START = "Component.onCompleted"
STATEMENTS = {"do", "for", "if", "switch", "try", "while"}
ASSIGNS = {"=", "+=", "-=", "*=", "/=", "++", "--"}


class Cold(Exception):
    """Why a change needs a new start of the app."""


@dataclass
class Update:
    """`docs` are the changed files by name, and `job` is what `runtime.js` gets."""
    docs: dict
    job: dict


def is_handler(name):
    return re.fullmatch(r"(?:.*\.)?on_*[A-Z]\w*", name) is not None


def read(name, text):
    return (read_qml if name.endswith(".qml") else read_script)(text)


def read_type(node):
    return node.type.rpartition(".")[2]


def is_unit(node):
    """Whether an object can come and go without the one around it."""
    return node.role != "child" or not node.parent or read_type(node.parent) in HOLDS_COMPONENT


def is_open(node):
    return read_type(node) != "Component" and not any(read_type(part) in CLOSED for part in list_around(node))


def list_around(node):
    while node:
        yield node
        node = node.parent


class Names:
    """The names that a file gets from us."""

    def __init__(self, file):
        self.mark = f"{crc32(file.encode()):08x}"
        self.script = f"_q{self.mark}"

    def code(self, unit):
        return f"_q{self.mark}_{unit.uid}"

    def id(self, node):
        return node.id or f"_i{self.mark}_{node.uid}"

    def place(self, node):
        return {"uid": node.uid, "id": self.id(node)}


def make_key(node, name):
    return f"k{node.uid}_{name.replace('.', '_')}"


def can_replace(function):
    return "*" not in function.header.partition("(")[0] and not function.header.startswith("async")


def is_code(node, name):
    """Whether a changed value of this name is code that we put in front of the old one, and not a value to set."""
    if name in node.declared:
        return "readonly" in node.declared[name] and "alias" not in node.declared[name]
    return is_handler(name)


def add_marks(doc, file, version, top=None):
    """The text of a QML file, or of its object `top`, with our additions."""
    names, additions = Names(file), []

    def add(at, words):
        additions.append((at, words))

    def guard(node, name, value, code):
        word = f"{code}.{make_key(node, name)}"
        call = f"{word}()" if name in node.declared else f"eval({word})"
        if value.function and name not in node.declared:
            if can_replace(value.function):
                add(value.function.start, f" if ({word}) return {call};")
        elif value.is_block:
            add(value.start + 1, f" if ({word}) return {call};")
        elif value.text.split("(")[0].strip() in STATEMENTS:
            add(value.start, f"{{ if ({word}) return {call}; ")
            add(value.end, " }")
        else:
            add(value.start, f"{word} ? {call} : (")
            add(value.end, ")")

    def visit(node, uids, code):
        if not is_open(node):
            # What is in a `Component` starts its own unit.
            for child in node.inner if read_type(node) == "Component" else ():
                visit(child, uids, code)
            return
        is_top = node is top or is_unit(node)
        if is_top:
            uids, code = [], names.code(node)
        uids.append(node.uid)
        if not node.id:
            add(node.open, f" id: {names.id(node)};")
        for name, value in node.values.items():
            if not value.nodes and name != START and is_code(node, name):
                guard(node, name, value, code)
        for name, function in node.functions.items():
            if can_replace(function):
                word = f"{code}.{make_key(node, name)}"
                add(function.start, f" if ({word}) return {word}.apply(this, arguments);")
        for child in node.inner:
            visit(child, uids, code)
        if is_top:
            add(node.open, f" property var {code}: ({{ run: function (_qt) {{ return eval(_qt); }} }});")
            words = f"JSON.qmlPreview.open({names.id(node)}, {json.dumps(code)}, {json.dumps(file)}, {json.dumps(uids)}, {version});"
            start = node.values.get(START)
            if not start:
                add(node.open, f" {START}: {words}")
            elif start.function:
                add(start.function.start, f" {words}")
            elif start.is_block:
                add(start.start + 1, f" {words}")
            else:
                add(start.start, f"{{ {words} ")
                add(start.end, " }")

    visit(top or doc.root, [], "")
    if top:
        return insert(doc.text, additions, top.start, top.end)
    add(doc.top, IMPORT_PLACE)
    return insert(doc.text, additions, 0, len(doc.text))


def add_script_marks(doc, file, version):
    code = Names(file).script
    additions = [(function.start, f" if ({code} && {code}.codes.{name}) return {code}.codes.{name}.apply(this, arguments);")
                 for name, function in doc.functions.items() if can_replace(function)]
    return insert(doc.text, additions, 0, len(doc.text)) + (
        f"\nvar {code} = JSON.qmlPreview && JSON.qmlPreview.openScript({json.dumps(file)}, {version}, function (_qt) {{ return eval(_qt); }});\n")


def insert(text, additions, start, end):
    parts = []
    for at, words in sorted(additions, key=lambda addition: addition[0]):
        parts += [text[start:at], words]
        start = at
    return "".join([*parts, text[start:end]])


def align(old, new):
    """Pairs of an old and a new object, in the new order. One of the two is None for a deleted or an added object."""
    def match(a, b, read_key, rest):
        at_a = at_b = 0
        for block in SequenceMatcher(None, [read_key(*item) for item in a], [read_key(*item) for item in b], autojunk=False).get_matching_blocks():
            yield from rest(a[at_a:block.a], b[at_b:block.b])
            for size in range(block.size):
                yield a[block.a + size][0], b[block.b + size][0]
            at_a, at_b = block.a + block.size, block.b + block.size

    # First the ones without a change, then the ones of the same type.
    yield from match(old, new, lambda node, words: words, lambda a, b: match(
        a, b, lambda node, words: (node.type, node.on, node.id), lambda gone, fresh: [
            *((node, None) for node, _ in gone), *((None, node) for node, _ in fresh)]))


class Comparison:
    """The jobs that turn one version of a file into the next one."""

    def __init__(self, files, file, old, new):
        self.files, self.file, self.old, self.new = files, file, old, new
        self.names, self.jobs, self.functions = Names(file), [], set()
        self.count = files.version * 10_000

    def compare(self):
        if self.old.head != self.new.head:
            raise Cold(f"{self.file} has other imports")
        if self.new.root:
            self.pair(self.old.root, self.new.root)
        else:
            self.pair_scripts()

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
                if not can_replace(function):
                    raise Cold(f"{self.file} changed in an async function or a generator")
                self.functions.add(name)
                self.jobs.append({"do": "script", "name": name, "code": self.write_function(function)})

    def differs(self, old, new):
        return self.old.read_words(old.start, old.end) != self.new.read_words(new.start, new.end)

    def find_place(self, node):
        return f"{self.file}:{self.new.find_line(node.start)}"

    def write_code(self, start, end):
        """The code there. In code that comes later, `qsTr` does not know its file."""
        tokens = self.new.find_tokens(start, end)
        additions = [(token.start, f"qsTranslate({json.dumps(self.file.rpartition('/')[2].partition('.')[0])}, ")
                     for token, after in pairwise(tokens) if token.text == "qsTr" and after.text == "("]
        text = self.new.text
        parts = []
        for at, words in additions:
            parts += [text[start:at], words]
            start = text.index("(", at) + 1
        return "".join([*parts, text[start:end]])

    def write_function(self, function):
        # A type is for the function in the file, which calls this one.
        params = re.sub(r":\s*[\w.<>]+", "", function.params)
        return f"function {params if params.startswith('(') else f'({params})'} {{{self.write_code(function.start, function.end)}\n}}"

    def add(self, node, do, start, end, **fields):
        self.jobs.append({"do": do, **self.names.place(node), "names": sorted(self.new.find_names(start, end) & self.new.ids), **fields})

    def pair(self, old, new):
        if self.old.read_words(old.start, old.end) == self.new.read_words(new.start, new.end):
            for before, after in zip(old.walk(), new.walk(), strict=True):
                after.uid = before.uid
            return
        new.uid = old.uid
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
                if not can_replace(function):
                    raise Cold(f"{place} changed in an async function or a generator")
                self.functions.add(name)
                self.add(new, "code", function.start, function.end, key=make_key(new, name), code=self.write_function(function))
        for name in {**old.values, **new.values}:
            self.pair_values(old, new, name)
        later = []
        for before, after in reversed([*align(*([(node, doc.read_words(node.start, node.end)) for node in parent.children]
                                               for doc, parent in ((self.old, old), (self.new, new))))]):
            if before and after:
                self.pair_or_replace(before, after, later)
            elif after:
                self.make(after, later)
            else:
                self.drop(before, new)
            if after:
                later.insert(0, self.names.place(after))

    def pair_or_replace(self, old, new, later=(), name=""):
        count, functions = len(self.jobs), {*self.functions}
        try:
            self.pair(old, new)
        except Cold as reason:
            del self.jobs[count:]
            self.functions = functions
            try:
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
        if "alias" in new.declared.get(name, ""):
            raise Cold(f"{place} is an alias")
        if is_code(new, name):
            if not was or not now:
                raise Cold(f"{place} is new or gone")
            is_function = bool(now.function) and name not in new.declared
            if (was.function.header if is_function and was.function else None) != (now.function.header if is_function else None):
                raise Cold(f"{place} has other parameters")
            if is_function and not can_replace(now.function):
                raise Cold(f"{place} is an async function")
            self.add(new, "code", now.start, now.end, key=make_key(new, name), code=self.write_answer(now, name in new.declared), isHandler=name not in new.declared)
            return
        self.refuse_conflict(new, name)
        if not now:
            if not CAN_RESET.fullmatch(name) or name in new.declared:
                raise Cold(f"{place} has no value any more")
            self.add(new, "set", 0, 0, path=name, code=f"_qo.{name} = undefined;")
            return
        value = now.text if now.is_literal else f"Qt.binding({self.write_answer(now, True)})"
        self.add(new, "set", now.start, now.end, path=name, code=f"_qo.{name} = {value};")

    def write_answer(self, value, is_closure):
        """The code of a value: a function that gives it, or for a handler, code that can read the values of its signal."""
        if value.function and not is_closure:
            body = f"{{{self.write_code(value.function.start, value.function.end)}\n}}"
        else:
            code = self.write_code(value.start, value.end)
            body = code if value.is_block else f"{{{code}\n}}" if value.text.split("(")[0].strip() in STATEMENTS else f"{{ return ({code}\n); }}"
        return f"function () {body}" if is_closure else f"(function () {body}).call(this)"

    def refuse_conflict(self, node, name):
        """A value that something else also sets can now have that other value."""
        if {*name.split(".")} & find_overridden(self.new):
            raise Cold(f"{name} at {self.find_place(node)} also changes in a state or a binding")
        code, last = follow_start([self.new])[0], name.rpartition(".")[2]
        if any(token.text == last and after.text in ASSIGNS for token, after in pairwise(code)):
            raise Cold(f"the start code of {self.file} sets {name}")
        for types, path in self.find_outside_names(node, name):
            if self.files.is_set_outside(self.file, types, path):
                raise Cold(f"{name} at {self.find_place(node)} can have another value where the component is used")

    def find_outside_names(self, node, name):
        """How the users of a component can name the value."""
        if types := self.files.find_types(self.file, node):
            yield types, name
        for owner in self.new.nodes:
            for alias in owner.declared:
                if "alias" in owner.declared[alias] and (types := self.files.find_types(self.file, owner)):
                    target, _, path = owner.values[alias].text.partition(".")
                    if target == node.id and f"{name}.".startswith(f"{path}." if path else ""):
                        rest = name[len(path):].lstrip(".")
                        yield types, f"{alias}.{rest}" if rest else alias

    def refuse_drop(self, old, new=None):
        place = f"{old.type} of {self.file}"
        if old.on or NOT_AN_ITEM.fullmatch(read_type(old)):
            raise Cold(f"Qt cannot delete the {place} alone")
        self.refuse_outside_use([*old.walk(), *(new.walk() if new else ())], new)

    def refuse_outside_use(self, nodes, new):
        end = len(self.new.text)
        used = self.new.find_names(0, new.start if new else end) | self.new.find_names(new.end if new else end, end)
        if names := used & {node.id for node in nodes if node.id}:
            raise Cold(f"other parts of {self.file} use {min(names)}")

    def drop(self, old, parent):
        self.refuse_drop(old)
        if read_type(parent) in HOLDS_COMPONENT:
            raise Cold(f"{self.find_place(parent)} has no component any more")
        self.add(parent, "make", 0, 0, drop=self.names.place(old), before=[])

    def make(self, new, later, drop=None, name=""):
        parent, place = new.parent, self.find_place(new)
        types = {read_type(node) for node in new.walk()}
        if new.on or not is_open(parent) or types & {name for node in self.new.nodes for name in node.components}:
            raise Cold(f"{place} is new")
        if not name and read_type(parent) in HOLDS_COMPONENT:
            raise Cold(f"{place} is new")
        self.refuse_outside_use(new.walk(), new)
        for node in new.walk():
            node.uid = self.count = self.count + 1
        text = add_marks(self.new, self.file, self.files.version, new)
        if name:
            text = f"QmlPreview.QtObject {{ property var part: QmlPreview.Component {{ {text} }} }}"
        text = f"{self.write_imports()}{chr(10) * (self.new.find_line(new.start) - 1)}{text}"
        self.add(parent, "make", 0, 0, name=name, made=new.uid, text=text, file=self.file.rpartition("/")[2], drop=drop, before=[*later])

    def write_imports(self):
        """All the imports in one line."""
        tokens = self.new.tokens[:len(self.new.head)]
        starts = [at for at, token in enumerate(tokens) if token.is_on_new_line or tokens[at - 1].text == ";"] + [len(tokens)]
        lines = [self.new.text[tokens[first].start:tokens[end - 1].end].rstrip(";") for first, end in pairwise(starts)]
        return "import QtQml 2.15 as QmlPreview; " + "".join(f"{line}; " for line in lines if not line.startswith("pragma Singleton"))


def find_overridden(doc):
    """The names of values that a state, a binding or an animation sets, and takes back."""
    names = set()
    for node in doc.nodes:
        kind = read_type(node)
        if kind in ("PropertyChanges", "AnchorChanges"):
            names.update(part for name in node.values for part in name.split("."))
        elif kind == "Binding" and "property" in node.values:
            names.update(node.values["property"].text.strip("\"'").split("."))
        elif node.on and kind != "Behavior":
            names.update(node.on.split("."))
    return names


def find_assigned(doc):
    """The names of values that code sets in other objects: `a.name = 1`, `{ name: 1 }` and `"name"`."""
    names, tokens = set(), doc.tokens
    for before, token, after in zip(tokens, tokens[1:], tokens[2:], strict=False):
        if token.kind == "text":
            names.add(token.text[1:-1])
        elif token.kind == "word" and (before.text == "." and after.text in ASSIGNS or before.text in ("{", ",") and after.text == ":" and token.start not in doc.labels):
            names.add(token.text)
    return names


class Hot:
    """`folder` has the files of the open version as the app wrote them, and `running`, a folder in `place`, has them with our additions."""

    def __init__(self, folder, place):
        self.folder, self.running, self.has_new_font = folder, place / "0", False
        self.version, self.docs, self.plain = 0, {}, set()
        # Whether the app that runs came from the files in `running`.
        self.is_open = False

    def list_names(self):
        return sorted(path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*") if path.is_file())

    def prepare(self):
        """Write all the files for a new start of the app. The time of a file tells whether it is still correct."""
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
        for name in names:
            source, target = self.folder / name, self.running / name
            time = source.stat().st_mtime_ns
            if target.is_file() and target.stat().st_mtime_ns == time and name not in self.plain:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            self.docs.pop(name, None)
            self.plain.discard(name)
            if name.endswith((".qml", *SCRIPTS)):
                target.write_bytes(self.mark(name, 0).encode())
            else:
                copyfile(source, target)
            os.utime(target, ns=(time, time))
        for file in [*self.running.rglob("*")]:
            if file.is_file() and file.relative_to(self.running).as_posix() not in names:
                file.unlink()
                self.docs.pop(file.relative_to(self.running).as_posix(), None)

    def mark(self, name, version):
        try:
            doc = self.read(name)
        except Unreadable:
            return self.read_text(name)
        return (add_marks if doc.root else add_script_marks)(doc, name, version)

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
        if name not in self.docs:
            self.docs[name] = read_first(name, self.read_text(name))
        return self.docs[name]

    def plan(self, before, has_keeper):
        """The update from the open version, or the reason against one. `before` has the old bytes of each changed file."""
        if not self.is_open:
            raise Cold("the last version did not open")
        self.version += 1
        docs, changes, pictures = {}, {}, []
        for path, data in before.items():
            name = path.relative_to(self.folder).as_posix()
            if data is None or not path.is_file():
                raise Cold(f"{name} is {'new' if data is None else 'gone'}")
            if name.endswith(PICTURES):
                pictures.append(name)
                continue
            if not name.endswith((".qml", *SCRIPTS)):
                raise Cold(f"{name} changed")
            if name in self.plain:
                raise Cold(f"{name} has a syntax that the preview does not know")
            try:
                old = self.docs.get(name) or read_first(name, data.decode("utf-8", "replace"))
                docs[name] = read(name, self.read_text(name))
            except Unreadable as error:
                raise Cold(f"{name} has a syntax that the preview does not know: {error}") from None
            changes[name] = Comparison(self, name, old, docs[name])
        self.next = docs
        for change in changes.values():
            change.compare()
        self.refuse_started({name for change in changes.values() for name in change.functions})
        for name, change in changes.items():
            if name.endswith(SCRIPTS) and change.jobs:
                self.refuse_worker(name)
        for name in pictures:
            self.refuse_drawn(name)
        return Update(docs, {"version": self.version, "files": {name: change.jobs for name, change in changes.items() if change.jobs}, "pictures": pictures,
                             "hasKeeper": has_keeper})

    def write(self, update):
        """Make the update the open version. Components that the app compiles from now on come from these files."""
        self.docs |= update.docs
        for name in update.docs:
            (self.running / name).write_bytes(self.mark(name, self.version).encode())
        for name in update.job["pictures"]:
            copyfile(self.folder / name, self.running / name)

    def list_docs(self):
        """All the files of the next version that `syntax` can read."""
        for name in self.list_names():
            if name.endswith((".qml", *SCRIPTS)):
                try:
                    yield name, self.next.get(name) or self.read(name)
                except Unreadable:
                    raise Cold(f"{name} has a syntax that the preview does not know") from None

    def find_types(self, file, node):
        """The names under which other files use this object."""
        if node.role == "component":
            return {next(name for name, component in node.parent.components.items() if component is node)}
        if node.parent:
            return set()
        path = self.folder / file
        lines = [line.split() for line in (path.parent / "qmldir").read_text("utf-8").splitlines()] if (path.parent / "qmldir").is_file() else []
        return {path.stem, *(words[-3] if len(words) > 2 else words[0] for words in lines if words and words[-1] == path.name)}

    def is_set_outside(self, file, types, path):
        last = path.rpartition(".")[2]
        for other, doc in self.list_docs():
            if other != file and last in find_assigned(doc) | find_overridden(doc):
                return True
            for node in doc.nodes:
                if read_type(node) in types:
                    if any(f"{name}.".startswith(f"{path}.") or f"{path}.".startswith(f"{name}.") for name in node.values):
                        return True
                    outer = self.find_types(other, node)
                    if outer and not outer & types and self.is_set_outside(other, outer, path):
                        return True
        return False

    def refuse_started(self, functions):
        """What a function did at the start of the app stays as the old version of it did it."""
        if not functions:
            return
        if started := functions & follow_start([doc for _, doc in self.list_docs()])[1]:
            raise Cold(f"{min(started)}() can run at the start")

    def refuse_worker(self, name):
        """A `WorkerScript` has its own copy of a script, out of our reach."""
        docs = dict(self.list_docs())
        todo = set()
        for file, doc in docs.items():
            for node in doc.nodes:
                if read_type(node) == "WorkerScript" and "source" in node.values:
                    source = node.values["source"]
                    if not source.is_literal:
                        raise Cold(f"a WorkerScript of {file} can use {name}")
                    todo.add(join(file, source.text[1:-1]))
        done = set()
        while todo:
            file = todo.pop()
            done.add(file)
            if file in docs:
                todo |= {join(file, token.text[1:-1]) for token in docs[file].tokens if token.kind == "text" and token.text[1:-1].endswith(SCRIPTS)} - done
        if name in done:
            raise Cold(f"a WorkerScript uses {name}")

    def refuse_drawn(self, name):
        """Only the image types of Qt can read a picture again."""
        stem, docs = name.rpartition("/")[2], dict(self.list_docs())
        # Code can put the name together, thus without a user, each file can be one.
        users = {file: doc for file, doc in docs.items() if stem in doc.text} or docs
        for file, doc in users.items():
            if re.search(r"<img|Canvas|Shader|Cursor", doc.text):
                raise Cold(f"{file} can draw {name} itself")
        for file, doc in docs.items():
            if any(node.parent and read_type(node).endswith("Window") for node in doc.nodes):
                raise Cold(f"the second window in {file} can show {name}")


def read_first(name, text):
    doc = read(name, text)
    for uid, node in enumerate(doc.nodes):
        node.uid = uid
    return doc


def join(file, path):
    return posixpath.normpath(posixpath.join(posixpath.dirname(file), path))


def find_start_code(doc):
    """The code that runs when a file opens."""
    if doc.root:
        return [token for node in doc.nodes if START in node.values for token in doc.find_tokens(node.values[START].start, node.values[START].end)]
    code, at = [], 0
    for function in doc.functions.values():
        code += doc.find_tokens(at, function.first)
        at = function.end
    rest = doc.find_tokens(at, len(doc.text))
    # `export { price }` runs nothing.
    return code if [token.text for token in rest[1:3]] == ["export", "{"] else code + rest


def follow_start(docs):
    """All the code that can run when these files open, and the names of its functions."""
    bodies, code = {}, []
    for doc in docs:
        code += find_start_code(doc)
        for name, body in doc.bodies.items():
            bodies.setdefault(name, []).extend(body)
    done, new = set(), code
    while names := {token.text for token in new} & bodies.keys() - done:
        done |= names
        new = [token for name in names for token in bodies[name]]
        code += new
    return code, done
