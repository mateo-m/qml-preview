"""Find the code of an app that runs on its own, and make it tell when it ran.

A binding runs again when a value that it reads changes. Other code does not. The preview adds one call to the start of such
code, `enter`, and never touches what comes after it. `runtime.js` then knows which code ran already: a change of that code
needs a new start of the app.
"""
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from math import inf
from posixpath import dirname, join, normpath, splitext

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
# These only read.
LOOKUPS = {"advanceWidth", "boundingRect", "childAt", "contains", "elidedText", "indexAt", "itemAt", "itemAtIndex", "mapFromGlobal", "mapFromItem",
           "mapToGlobal", "mapToItem", "nextItemInFocusChain", "positionAt", "positionToRectangle", "tightBoundingRect"}
# Code gives the first values of a new object with one of these: `createObject(parent, { width: 5 })`. The number tells where the values start, and -1 that
# they can be anywhere among other things.
CREATORS = {"createObject": 1, "incubateObject": 1, "setSource": 1, "setInitialProperties": 0, "push": -1, "pushItem": 1, "pushItems": -1, "replace": -1,
            "replaceCurrentItem": 1}
# Lists and texts have these too.
COMMON = {"push", "replace"}
# A text with code, or with the name of a function: `comp["createObject"]`.
HIDDEN_CREATOR = re.compile(rf"(?:{'|'.join(CREATORS.keys() - COMMON)})(?:$|\s*\()|\b(?:{'|'.join(sorted(COMMON))})\s*\(")
# Numbers that Qt gives.
NUMBERS = {"count", "currentIndex", "index", "length"}
# How a list, an object without functions of Qt, and the answer of a server start.
DATA = {"[", "{", "JSON"}
# These handlers get no values that the code does not name. `onClicked` has a `mouse`.
NO_VALUES = re.compile(r"on\w+Changed|onLoaded|script|Component\.on(Completed|Destruction)")
# A block starts after these, and not an object or a list of names.
BEFORE_BLOCK = {")", "=>", "else", "do", "try", "finally"}
# A statement can end after these words, at the end of their line.
LINE_ENDS = {"break", "continue", "false", "null", "return", "this", "true"}
# The functions of Qt itself and of JavaScript belong to these.
CONSTANT = {"Array", "Date", "Infinity", "JSON", "Math", "NaN", "Number", "Object", "Promise", "Qt", "String", "Symbol"}


# A text goes on in the next line after a `\` before one of these.
LINE_BREAKS = {"\n", "\r", "\r\n", "\u2028", "\u2029"}


def read_escapes(text):
    """A text with its letters in place of `\\x62`, `\\u0062`, `\\u{62}` and `\\i`."""
    def read(found):
        code = found[1] or found[2] or found[3]
        return chr(int(code, 16)) if code else "" if found[4] in LINE_BREAKS else " " if found[4] in "bfnrtv" else found[4]
    return re.sub(r"\\(?:x([\da-fA-F]{2})|u([\da-fA-F]{4})|u\{0*([\da-fA-F]{1,4})\}|(\r\n|.))", read, text, flags=re.DOTALL)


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
    # The names that it finds outside itself.
    uses: set = field(default_factory=set)
    # The names that it declares, and those in the objects that it makes: `{ width: 5 }`.
    locals: set = field(default_factory=set)
    keys: set = field(default_factory=set)
    # Where it can give first values to a new object, and whether that is sure: `(start, end, is_sure)`.
    gives: list = field(default_factory=list)
    # Whether it can do so in a way that we cannot hear, as in `const make = page.createObject`.
    hides_creator: bool = False
    # The names in `COMMON` that it reads without a call, for something that can be a number of the app.
    unclear: set = field(default_factory=set)
    # The names that it gives a binding, each after the id of its object or "": `card.title = Qt.binding(...)`. Both are "" for one that it does not tell.
    bound: set = field(default_factory=set)
    # How each value starts that it gives to a name.
    starts: dict = field(default_factory=dict)
    # In `a.b[key]`, which name the code reads only shows when it runs. These are the last names before the brackets, such as `b`, or "".
    lookups: set = field(default_factory=set)
    # Those of them that can find a function of the app: `root[key]` and `a.b[key]()`.
    finds: set = field(default_factory=set)
    # Whether it does more than to give a value.
    has_effect: bool = False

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
        self.params = {*re.findall(r"[\w$]+", read_escapes(params))}
        self.pairs = pair_brackets(self.tokens)
        self.places = find_locals(self.tokens, self.pairs)
        region.locals = {*self.places}
        # How each value starts that the code gives to a name.
        self.values = defaultdict(set)
        for at in range(1, len(self.tokens) - 1):
            if self.tokens[at].text == "=":
                self.values[self.tokens[at - 1].text].add(self.tokens[at + 1].text)
        region.starts = self.values
        for word in self.params:
            self.places[word].append((0, len(self.tokens)))
        if "binding" in self.params:
            # `function show(text = Qt.binding(...))`
            region.bound.add(("", ""))
        if "=" in params:
            # `function show(options = { title: load() })`
            region.words |= self.params
            region.keys |= self.params
            region.calls |= self.params
            region.uses |= self.params
            region.has_effect = "(" in params
            region.hides_creator = any(re.search(rf"\b{word}\b", read_escapes(params)) for word in CREATORS)
            if "[" in params:
                region.lookups.add("")
        self.words = {token.text for token in self.tokens}
        for at in range(len(self.tokens)):
            self.read(at)

    def text(self, at):
        return self.tokens[at].text if 0 <= at < len(self.tokens) else ""

    def is_local(self, at):
        return any(first <= at <= last for first, last in self.places.get(self.tokens[at].text, ()))

    def is_member(self, at):
        # `...name` has three dots.
        return self.text(at - 1) in (".", "?.") and self.text(at - 2) != "."

    def is_own(self, at):
        """Whether what ends at `at` is a name of this code, for something that this code made."""
        if at < 0 or not self.is_local(at) or self.is_member(at):
            return False
        values = self.values.get(self.tokens[at].text)
        return bool(values) and values <= {"[", "{", "new", "getContext"}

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

    def is_text_change(self, at):
        """Whether the arguments in the brackets at `at` are those of the `replace` of a text, and not of a `StackView`."""
        parts = [*self.split(at)]
        return len(parts) == 2 and (self.text(parts[0]).startswith("/") or self.text(parts[1])[:1] in ('"', "'", "`"))

    def is_number(self, at, end):
        """Whether the code there gives a number. A list has only its items under one."""
        words, signs = [], set()
        while at < end:
            if self.tokens[at].kind == "text":
                return False
            if self.tokens[at].kind == "sign":
                signs.add(self.tokens[at].text)
            elif self.text(at + 1) not in (".", "?."):
                words.append(at)
            at = self.pairs.get(at, at) + 1
        if not signs <= {"(", "+", "-", "*", "/", "%", ".", "?.", "++", "--"}:
            return False
        return bool(signs & {"-", "*", "/", "%", "++", "--"}) and "+" not in signs or bool(words) and all(
            self.tokens[word].kind == "number" or self.text(word) in NUMBERS or self.is_local(word) and self.is_counter(self.text(word)) for word in words)

    def is_counter(self, name):
        return any(token.text == name and {self.text(at - 1), self.text(at + 1)} & {"++", "--"} for at, token in enumerate(self.tokens))

    def read_lookup(self, at):
        """Reads `a.b[key]`, with its bracket at `at`."""
        end, last = self.pairs.get(at, at), at - 1
        if end == at + 2 and self.tokens[at + 1].text[0] in "\"'" or self.is_number(at + 1, end):
            return
        if self.text(last) == "?.":
            last -= 1
        # `rows[0][key]` and `({ a: 1 })[key]`
        while self.text(last) == "]" and self.pairs[last] and self.tokens[self.pairs[last] - 1].ends_expression:
            last = self.pairs[last] - 1
        if self.text(last) in ("]", "}") or self.text(last) == ")" and self.text(self.pairs.get(last, 0) + 1) in ("{", "["):
            return
        name, is_member = self.text(last), self.is_member(last)
        is_word = self.tokens[last].kind == "word"
        if name in ("arguments", "model", "modelData") or self.is_own(last) or is_word and not is_member and self.is_data(name, last):
            return
        # Another value of this code can be anything.
        name = name if is_word and (is_member or not self.is_local(last)) else ""
        self.region.lookups.add(name)
        is_object = not is_member and (name in ("this", "parent") or name in self.doc.ids or name[:1].isupper() and name not in CONSTANT)
        if is_object or self.text(end + 1) == "(":
            self.region.finds.add(name)

    def split(self, at):
        """Where each part starts in the brackets at `at`."""
        end, start = self.pairs.get(at, at), at + 1
        while start < end:
            yield start
            start = self.find_end(start) + 1

    def find_end(self, at):
        """Where a part ends in its brackets."""
        while at < len(self.tokens) and self.text(at) not in (",", ")", "]", "}"):
            end, at = self.tokens[at].end, self.pairs.get(at, at) + 1
            # The words in the `${}` of a template come after it.
            while at < len(self.tokens) and self.tokens[at].start < end:
                at += 1
        return at

    def starts_statement(self, at):
        if not at:
            return not self.region.function
        before = self.tokens[at - 1]
        if before.text == "{":
            return at == 1 or self.text(at - 2) in BEFORE_BLOCK
        return before.text in (";", "}", ")", "else", "do") or self.tokens[at].is_on_new_line and (
            before.text in LINE_ENDS or before.ends_expression and before.text not in KEYWORDS)

    def read_creator(self, at):
        """Reads a use of one of the `CREATORS`. The preview hears what it gives while the app runs, because the values can come from anywhere."""
        name, before, after, first = self.text(at), self.text(at - 1), self.text(at + 1), at + 1
        is_member, place = self.is_member(at), CREATORS[name]
        if not is_member and (after == ":" and before in ("{", ",") or before == "function"):
            # `const { push: open } = stack` gives it another name, and `{ push: open }` is an object with that key.
            brace = next((start for start in range(at - 1, -1, -1) if self.text(start) == "{" and self.pairs.get(start, 0) > at), None)
            if after == ":" and brace is not None and self.text(self.pairs[brace] + 1) == "=":
                self.region.hides_creator = True
            return
        if after in (".", "?.") and self.text(at + 2) in ("apply", "call"):
            first, place = at + 3, -1
        elif after == "?.":
            first = at + 2
        if self.text(first) != "(":
            holder = self.pairs.get(at - 2, at - 2)
            if after == "=" or not is_member and self.is_local(at):
                return
            # `[].push`, `"".replace` and `Array.prototype.push`
            if is_member and (self.text(holder) == "prototype" or self.tokens[holder].kind == "text" or self.text(holder) == "[" and not (
                    holder and self.tokens[holder - 1].ends_expression)):
                return
            # `leg.push` can be a number of the app, and `stack.push` is a function of a `StackView` here.
            if name not in COMMON or is_member and self.text(at - 2) in {"this", "view", *self.doc.ids}:
                self.region.hides_creator = True
            else:
                self.region.unclear.add(name)
            return
        if not is_member and self.text(self.pairs.get(first, first) + 1) == "{":
            # `{ push(page) { ... } }`
            return
        for count, start in enumerate([*self.split(first)]):
            while self.text(start) == ".":
                # `...values`
                start, place = start + 1, -1
            end = self.find_end(start)
            if count >= place and end > start and (end > start + 1 or self.tokens[start].kind == "word"):
                self.region.gives.append((self.tokens[start].start, max(token.end for token in self.tokens[start:end]), place >= 0))

    def find_bound(self, at):
        """The id and the name that get a binding from the `Qt.binding` at `at`. Only a value of an object uses a binding up, so it must not be able to go to
        a variable, a plain object, or code that passes it on."""
        region, unknown = self.region, ("", "")
        if not region.node or region.kind == "binding" or region.function and region.function.is_expression or {"class", "eval", "with"} & self.words:
            return unknown
        if region.kind == "handler" and not region.function and not NO_VALUES.fullmatch(region.name):
            return unknown
        if [self.text(at + step) for step in range(-1, 4)] != ["=", "Qt", ".", "binding", "("]:
            return unknown
        end = self.pairs.get(at + 3, len(self.tokens)) + 1
        if end < len(self.tokens) and self.text(end) not in (";", "}") and not (self.tokens[end].is_on_new_line and self.tokens[end].kind == "word"):
            return unknown
        first = at - 4 if self.text(at - 3) == "." else at - 2
        if first < 0 or self.tokens[first].kind != "word" or self.tokens[at - 2].kind != "word" or not self.starts_statement(first):
            return unknown
        holder, name = self.text(first) if first < at - 2 else "", self.text(at - 2)
        # Each name that a function or a block declares has something else after it.
        for place, token in enumerate(self.tokens):
            if token.text == (holder or name) and not self.is_member(place) and not (
                    self.text(place + 1) == "." or not holder and self.text(place + 1) == "=" and self.starts_statement(place)):
                return unknown
        if (holder or name) in self.params | KEYWORDS:
            return unknown
        if holder and not any(node.id == holder and find_unit(node) is find_unit(region.node) for node in self.doc.nodes):
            return unknown
        return holder, name

    def is_data(self, name, at):
        """Whether all the values that this code gives to its own name are data."""
        return self.is_local(at) and bool(self.values.get(name)) and self.values[name] <= DATA

    def read(self, at):
        region, token = self.region, self.tokens[at]
        name, before, after = token.text, self.text(at - 1), self.text(at + 1)
        if name == "{":
            # `{ title }`
            region.keys |= {self.text(key) for key in self.split(at) if self.tokens[key].kind == "word" and self.find_end(key) == key + 1}
        if name == "[" and at and (self.tokens[at - 1].ends_expression or before == "?."):
            self.read_lookup(at)
        if token.kind == "sign":
            if name == "\\":
                # `Qt.b\u0069nding`
                region.bound.add(("", ""))
                region.hides_creator = True
            if name in ASSIGNS and not self.is_inner_change(at):
                region.has_effect = True
            return
        if token.kind == "text" and re.search(r"\bbinding\b", read_escapes(name)):
            # `Qt["binding"]`, and `Qt.createQmlObject("...")`
            region.bound.add(("", ""))
        if token.kind == "text" and before == "[":
            # `this["text"]`
            region.words.add(name[1:-1])
            region.hides_creator |= after == "]" and read_escapes(name[1:-1]) in CREATORS and at > 1 and self.tokens[at - 2].ends_expression
        if token.kind == "text" and (found := HIDDEN_CREATOR.search(read_escapes(name[1:-1]))):
            # The code that a tool made can have a text with code for a list.
            region.hides_creator |= bool(self.doc.root) or found[0].rstrip("( ") not in COMMON
        if token.kind == "text" and after == ":" and before in ("{", ","):
            region.keys.add(read_escapes(name[1:-1]))
        if token.kind != "word" or token.start in self.doc.labels:
            return
        region.words.add(name)
        if name in CREATORS:
            self.read_creator(at)
        if before == "get" and after == "(":
            # `{ get title() { ... } }`
            region.keys.add(name)
        if name in KEYWORDS:
            return
        if name == "binding":
            # Who has the `Qt` before it does not matter: code cannot make a binding without this word.
            region.bound.add(self.find_bound(at - 2))
        is_member, is_call = self.is_member(at), after == "("
        if not is_member and after == ":" and before in ("{", ","):
            region.keys.add(name)
            return
        if not is_member and self.is_local(at):
            return
        if not is_member:
            region.uses.add(name)
        if not is_call:
            return
        holder = at - 2 if is_member else -1
        if name == "assign" and self.text(holder) == "Object":
            # `Object.assign(item, { width: 5 })`
            end = at + 2
            while end < self.pairs.get(at + 1, 0) and self.text(end) != ",":
                end = self.pairs.get(end, end) + 1
            region.has_effect = region.has_effect or not self.is_own(end - 1)
        # The app can have a function with the name of one of Qt: `Qt.size()` is not `size()`.
        if is_member and (self.is_own(holder) or self.text(holder) in CONSTANT and name in PURE and not self.is_local(holder)):
            return
        if name == "replace" and is_member and self.is_text_change(at + 1):
            return
        region.calls.add(name)
        if name == "eval":
            region.lookups.add("")
            region.finds.add("")
        if name in CHANGERS or name == "getContext" and self.text(at + 2)[1:-1] != "2d":
            region.has_effect = True


def find_data(docs):
    """The names that only ever have a list or a plain object, thus nothing with functions of the app."""
    starts, own = defaultdict(set), set()
    for doc in docs.values():
        for region in list_regions(doc):
            for name, words in region.starts.items():
                starts[name] |= words
            if region.kind == "script":
                own |= region.locals
        for node in doc.nodes:
            own |= node.declared.keys()
            for name in node.aliases:
                starts[name].add("")
            for name, value in node.values.items():
                words = value.text.strip("(); \n\t")
                is_plain = not value.is_block and (words[:1], words[-1:]) in (("[", "]"), ("{", "}"))
                starts[name].add(words[0] if is_plain else "")
    return {name for name in own if starts[name] and starts[name] <= DATA}


def loads_unread_script(file, doc, docs):
    """Whether the code loads a script that is not in `docs`, such as `Qt.include("parts.inc")`. It can do anything."""
    for name, is_script in doc.loads:
        path = normpath(join(dirname(file), name))
        if path not in docs and (is_script or splitext(path)[1] and not any(other.startswith(f"{path}/") for other in docs)):
            return True
    return False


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
        for name, value in (*node.aliases.items(), *node.values.items()):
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
        # The ids that a script can have from the file that imports it.
        ids = {node.id for doc in docs.values() for node in doc.nodes}
        self.lent_ids = {}
        for file, doc in docs.items():
            is_alone = doc.root or file.endswith(".mjs") or any("library" in words for words in doc.head)
            own = set() if is_alone else {word for words in doc.head for word in re.findall(r"\w+", words)}
            for region in () if is_alone else list_regions(doc):
                own |= region.locals | {region.name}
            self.lent_ids[doc] = set() if is_alone else ids - own
        self.functions = defaultdict(list)
        for region in regions:
            for name in region.locals | region.keys if region.kind == "script" else {region.name} if region.kind == "function" else ():
                self.functions[name].append(region)
        self.calls = {name for region in regions for name in region.calls}
        # The names of functions that do more than to give a value, also through those that they call.
        self.effects = {name for name, parts in self.functions.items() if any(self.does_more(part) for part in parts)}
        while more := {name for name, parts in self.functions.items() if name not in self.effects and any(part.words & self.effects for part in parts)}:
            self.effects |= more
        self.data = find_data(docs)
        # A name can be one of the values of a signal.
        given = {word for doc in docs.values() for node in doc.nodes for text in node.others for word in re.findall(r"\w+", text)}
        # An object in a type of the app can be a component of its own. What is in it can then have a value with the name of an id around it.
        slots = Slots(docs)
        is_unclear = any(is_unit(node) and HOLDS_COMPONENT.get(read_type(node)) or slots.find_default(node) for doc in docs.values() for node in doc.nodes)
        # The names of the values that code gives a binding, with "" for one that it does not tell.
        self.bound = {"" for file, doc in docs.items() if loads_unread_script(file, doc, docs)}
        self.bound |= {"" if (holder or name) in given or holder and is_unclear else name for region in regions for holder, name in region.bound}
        # The names of functions that can run for code that runs on its own.
        self.tracked, new = set(), set()
        for region in regions:
            if region.kind == "script":
                new |= region.calls
            elif self.runs_alone(region):
                new |= region.words
        new |= self.find_hidden(region for region in regions if region.kind == "script" or region.kind == "handler" and self.runs_alone(region))
        while new := new & self.functions.keys() - self.tracked:
            self.tracked |= new
            new = {word for name in new for part in self.functions[name] for word in part.words}
        # The objects with code that runs on its own.
        self.owners = {region.node for region in regions if region.node and self.runs_alone(region)}

    def is_unclear(self, names):
        return not names <= self.data

    def find_hidden(self, regions):
        """The functions that the code can find by a name that it puts together, also through the functions that it calls."""
        found, todo = set(), [*regions]
        while todo:
            part = todo.pop()
            if self.is_unclear(part.finds):
                return {*self.functions}
            new = part.words & self.functions.keys() - found
            found |= new
            todo += [function for name in new for function in self.functions[name]]
        return set()

    def does_more(self, region):
        return region.has_effect or any(name not in PURE and name not in CHANGERS and name not in LOOKUPS and name not in self.functions for name in region.calls)

    def has_effect(self, region):
        # Code can also give a function away, and something else then calls it: `names.map(format)`.
        return self.does_more(region) or bool(region.words & self.effects)

    def runs_alone(self, region):
        """Whether the code can run without a person, and does more than to give a value."""
        if region.can_repeat and not self.does_more(region):
            return False
        if region.kind == "handler":
            return not region.name.startswith("Keys.") and (read_signal(region.name) not in USER_SIGNALS or read_signal(region.name) in self.calls)
        return region.kind == "binding" and self.has_effect(region)

    def list_keys(self, name, key):
        """The keys of a function that a binding can use. With a "!", a binding must not run it a second time."""
        return [key] if name not in self.effects else [] if name in self.tracked else [f"!{key}"]

    def list_calls(self, file, doc, names):
        """Our calls in the code of a file, as the arguments of `Text.wrap`."""
        for region in list_regions(doc):
            ours = find_runtime(region.node) if doc.root else f"{names.script}_()"
            if region.can_repeat and not self.does_more(region):
                yield from wrap_start(region, f"{ours}.enterPaint({names.id(region.node)})")
            elif region.name in self.tracked if region.kind == "function" else region.kind == "handler" and self.runs_alone(region):
                yield from wrap_start(region, f"{ours}.{names.enter(region)}")
            for start, end, is_sure in region.gives:
                yield start, end, f"{ours}.give(", f", {json.dumps(is_sure)})"


# What `runtime.js` shares, in a QML file. Qt 6.12 hides `JSON` and the other global names from a handler that runs while the first row of a view
# is made, but not the imports of the file.
RUNTIME = "VifRuntime.shared"


def find_runtime(node):
    """What `runtime.js` shares, at the place of an object. In an inline component, a script that the file imports is null on Qt 5.15."""
    return f"(VifRuntime && {RUNTIME} || JSON.vif)" if any(part.role == "component" for part in list_around(node)) else RUNTIME


def wrap_start(region, words):
    """Put a call where the code of a region starts."""
    value = region.function or region.node.values[region.name]
    if region.function and region.function.is_expression:
        yield value.start, value.end, f"({words}, ", ")"
    elif region.function:
        yield value.body, None, f" {words};", ""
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


# The child of one of these is a component, not an object. Each has the property that holds it.
HOLDS_COMPONENT = {"Component": "", "Tab": "component", **dict.fromkeys((
    "DelegateChoice", "DelegateModel", "Instantiator", "ModelParticle3D", "NodeInstantiator", "Repeater", "Repeater3D", "VisualDataModel"), "delegate")}
# The properties of Qt with a component.
COMPONENT_NAME = re.compile(r"(?:.*[.a-z])?(?:[cC]omponent|[dD]elegate|footer|header|highlight|sourceComponent)")
# These take objects.
TAKES_ITEMS = {"children", "contentChildren", "contentData", "data", "flickableChildren", "flickableData", "resources"}
# Qt reads these in its own way, and they cannot have an id or get a value later.
CLOSED = {"AnchorChanges", "ListElement", "ListModel", "PropertyChanges", "ScriptAction", "StateChangeScript"}


def is_unit(node):
    """Whether an object can come and go without the one around it."""
    return node.role != "child" or not node.parent or read_type(node.parent) in HOLDS_COMPONENT


class Slots:
    """Which properties of an app can hold a component. Two types can have a property with the same name, and one of them is enough."""

    def __init__(self, docs):
        self.names, self.owners = set(), defaultdict(list)
        for doc in docs.values():
            for node in doc.nodes:
                for name in node.declared:
                    self.owners[name].append(node)
        while new := {name for name, nodes in self.owners.items() if name not in self.names and any(self.can_hold(node, name) for node in nodes)}:
            self.names |= new

    def can_hold(self, node, name):
        """Whether a property that an object declares can hold a component. An alias can, if the property that it stands for can."""
        if "alias" not in node.declared[name]:
            return "Component" in node.declared[name]
        word = re.split(r"[.\s]+", node.aliases[name].text.strip())[-1]
        return word in self.names or word not in self.owners and word not in TAKES_ITEMS or bool(COMPONENT_NAME.fullmatch(word))

    def find_default(self, node):
        """The property that gets what a user of its type writes between the brackets, if that is a component there."""
        return next((name for name, header in node.declared.items() if "default" in header and self.can_hold(node, name)), "")


def find_unit(node):
    """The object around it, or itself, that has its own ids."""
    return next(part for part in list_around(node) if is_unit(part))


def find_own(doc, node):
    """The ids and the names that code of an object finds in its own file, before those of the file that uses it."""
    around = [part for part in list_around(node) if part is node or is_unit(part)]
    return {other.id for other in doc.nodes if other.id and find_unit(other) in around} | {name for part in around for name in (*part.declared, *part.functions)}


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
