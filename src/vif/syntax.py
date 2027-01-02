"""Read QML and JavaScript only as far as `hot.py` needs: which objects a file has, and where their code is."""
import re
from bisect import bisect_left
from dataclasses import dataclass, field
from functools import cached_property, wraps

TOKEN = re.compile(r"""
    (?P<space>(?:[\s\ufeff]|//[^\n\r\u2028\u2029]*|/\*.*?\*/)+)
    | (?P<number>0[xXbBoO][\da-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
    | (?P<word>[^\W\d$][\w$]*|\$[\w$]*)
    | (?P<text>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
    | (?P<sign>=>|\+\+|--|[=!]==?|(?:\*\*|<<|>>>?|&&|\|\||\?\?|[-+*/%&|^<>])=|&&|\|\||\?\?|\?\.(?!\d)|[^\s\w"'])
""", re.VERBOSE | re.DOTALL)
REGEX = re.compile(r"/(?:[^/\\\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/\w*")
# After one of these words, an expression goes on.
OPERATORS = {"await", "case", "delete", "do", "else", "in", "instanceof", "new", "of", "return", "throw", "typeof", "void", "yield"}
MODIFIERS = {"default", "final", "override", "readonly", "required", "virtual"}
CLOSERS = {"(": ")", "[": "]", "{": "}"}
# In a new line, these end a text before them. Another sign makes an expression of it: `"a"` and then `+ b`.
DIRECTIVE_ENDS = {"!", "++", "--", "{", "~"}
# These begin a statement that is no expression.
STATEMENTS = {"do", "for", "if", "switch", "throw", "try", "while", "with"}


class Unreadable(Exception):
    """Text that this module does not know. Qt can still know it."""


@dataclass
class Token:
    kind: str
    text: str
    start: int
    end: int
    is_on_new_line: bool
    # The words in the `${}` of a template.
    inner: list = field(default_factory=list)

    @property
    def ends_expression(self):
        if self.kind == "sign":
            return self.text in (")", "]", "}", "++", "--")
        return self.text not in OPERATORS


@dataclass(eq=False)
class Function:
    """A JavaScript function. It starts at `first`, and `start` and `end` go around the words between its outer braces."""
    name: str
    header: str
    params: str
    first: int
    start: int
    end: int
    # An arrow function whose body is an expression, without braces.
    is_expression: bool = False
    # Where its first statement is, after a `"use strict"`, which only counts at the start.
    body: int = 0


@dataclass(eq=False)
class Value:
    """What stands after `name:`. It is code, or one or more objects."""
    start: int
    end: int
    text: str = ""
    is_literal: bool = False
    is_block: bool = False
    is_statement: bool = False
    # A binding can also be statements, and then its value is the one of the last statement. Only a `return` at the end tells it.
    has_result: bool = True
    # Of a handler that is written as a function.
    function: Function | None = None
    nodes: list = field(default_factory=list)
    is_list: bool = False


@dataclass(eq=False)
class Node:
    """An object in a QML file. `start` is its type, `open` comes after its first brace, and `end` after its last one."""
    type: str
    start: int
    open: int = 0
    end: int = 0
    # The property of `Behavior on x`.
    on: str = ""
    id: str = ""
    values: dict = field(default_factory=dict)
    # The words before the name of each property that the object declares.
    declared: dict = field(default_factory=dict)
    # What each alias stands for. The object can also give the alias a value.
    aliases: dict = field(default_factory=dict)
    functions: dict = field(default_factory=dict)
    # The text of its signals and enums.
    others: list = field(default_factory=list)
    components: dict = field(default_factory=dict)
    children: list = field(default_factory=list)
    parent: "Node | None" = None
    # What the parent does with it: "child", "value" or "component".
    role: str = "child"
    uid: int = -1
    # The `uid` of the part that a hot update made, with this object in it.
    part: int = 0

    def walk(self):
        yield self
        for node in self.inner:
            yield from node.walk()

    @property
    def inner(self):
        return [*self.children, *self.components.values(), *(node for value in self.values.values() for node in value.nodes)]


@dataclass(eq=False)
class Document:
    text: str
    tokens: list
    # The imports and pragmas, without comments.
    head: list
    # Where the first import can stand.
    top: int
    root: Node | None
    # Where words stand that name a member, and not a value.
    labels: set
    functions: dict = field(default_factory=dict)
    # What `trace.py` found in it.
    regions: list | None = None
    # Whether a hot update made it the open version, with objects that have numbers of an old one.
    is_changed: bool = False

    @cached_property
    def starts(self):
        return [token.start for token in self.tokens]

    @cached_property
    def scripts(self):
        """The names that a QML file gives to the scripts it imports."""
        words = [token.text for token in self.tokens[:len(self.head)]]
        return {words[at + 2] for at, word in enumerate(words[:-2]) if self.root and word.endswith(('.js"', '.mjs"')) and words[at + 1] == "as"}

    @cached_property
    def loads(self):
        """The files and folders that it imports or includes, each with whether it must be a script."""
        words, found = [token.text for token in self.tokens], []
        for at, word in enumerate(words):
            if word in ("import", "from") and at + 1 < len(words) and self.tokens[at + 1].kind == "text":
                found.append((words[at + 1][1:-1], not self.root))
            elif word == "include" and words[at - 1] in (".", "?.") and (words[at - 2] == "Qt" or words[at + 1:at + 2] == ["("]):
                # Another name can stand for `Qt`. `Qt.include(name)` does not tell the file.
                found.append((words[at + 2][1:-1] if words[at + 3:at + 4] in ([")"], [","]) and self.tokens[at + 2].kind == "text" else "", True))
            elif word[1:-1] == "include" and at > 1 and words[at - 1] == "[" and self.tokens[at - 2].ends_expression:
                found.append(("", True))
        return found

    def find_tokens(self, start, end):
        return self.tokens[bisect_left(self.starts, start):bisect_left(self.starts, end)]

    def read_words(self, start, end):
        """What Qt reads there, without comments and spaces. A new line can end a statement, thus it counts."""
        return tuple((token.text, token.is_on_new_line) for token in self.find_tokens(start, end))

    def find_names(self, start, end):
        """The names that the code there looks up. A member of something else, as in `a.name`, is none."""
        first = bisect_left(self.starts, start)
        return {token.text for at, token in enumerate(self.tokens[first:bisect_left(self.starts, end)], first)
                if token.kind == "word" and token.start not in self.labels and not (at and self.tokens[at - 1].text in (".", "?."))}

    @cached_property
    def nodes(self):
        return [*self.root.walk()] if self.root else []

    @cached_property
    def ids(self):
        """The object of each id, or None where more than one component of the file has it: code then finds its own one."""
        found = {}
        for node in self.nodes:
            if node.id:
                found[node.id] = None if node.id in found else node
        return found

    def find_line(self, at):
        return self.text.count("\n", 0, at) + 1


def read_template(text, at):
    """The end of the template literal that starts at `at`, and the words in it."""
    at, inner = at + 1, []
    while at < len(text):
        if text[at] == "\\":
            at += 2
        elif text[at] == "`":
            return at + 1, inner
        elif text.startswith("${", at):
            tokens = read_tokens(text, at + 2, is_inner=True)
            at = tokens[-1].end
            inner += list_all(tokens[:-1])
        else:
            at += 1
    raise Unreadable("a template without an end")


def list_all(tokens):
    """The tokens, each with those in it."""
    return [part for token in tokens for part in (token, *token.inner)]


def read_tokens(text, at=0, is_inner=False):
    tokens, is_on_new_line, closers = [], True, []
    while at < len(text):
        found = TOKEN.match(text, at)
        if not found:
            raise Unreadable(f"the character {text[at]!r}")
        kind, end, inner = found.lastgroup, found.end(), []
        if kind == "space":
            is_on_new_line = is_on_new_line or "\n" in found.group()
            at = end
            continue
        sign = found.group()
        if sign == "`":
            kind, (end, inner) = "text", read_template(text, at)
        elif sign[0] == "/" and not (tokens and tokens[-1].ends_expression):
            if not (found := REGEX.match(text, at)):
                raise Unreadable("a regular expression")
            kind, end = "text", found.end()
        tokens.append(Token(kind, text[at:end], at, end, is_on_new_line, inner))
        if kind == "sign" and sign in CLOSERS:
            closers.append(CLOSERS[sign])
        elif kind == "sign" and sign in CLOSERS.values():
            if is_inner and not closers and sign == "}":
                return tokens
            if not closers or closers.pop() != sign:
                raise Unreadable(f"{sign!r} without its start")
        at, is_on_new_line = end, False
    if is_inner:
        raise Unreadable("a template without an end")
    if closers:
        raise Unreadable(f"no {closers[-1]!r} at the end")
    return tokens


class Parser:
    def __init__(self, text):
        self.text, self.tokens, self.at, self.labels = text, read_tokens(text), 0, set()

    def peek(self, ahead=0):
        return self.tokens[self.at + ahead].text if self.at + ahead < len(self.tokens) else ""

    def is_word(self, ahead=0):
        return self.at + ahead < len(self.tokens) and self.tokens[self.at + ahead].kind == "word"

    def take(self, wanted=None):
        if self.at >= len(self.tokens) or wanted and self.tokens[self.at].text != wanted:
            raise Unreadable(f"{self.peek() or 'the end'!r} in place of {wanted!r}")
        self.at += 1
        return self.tokens[self.at - 1]

    def take_word(self):
        if not self.is_word():
            raise Unreadable(f"{self.peek()!r} in place of a name")
        return self.take()

    def skip_group(self):
        """Go after the bracket that closes the one here."""
        depth = 0
        while True:
            sign = self.take()
            if sign.kind == "sign":
                depth += (sign.text in CLOSERS) - (sign.text in CLOSERS.values())
            if not depth:
                return

    def take_path(self):
        words = [self.take_word().text]
        while self.peek() == "." and self.is_word(1):
            self.take()
            words.append(self.take().text)
        return ".".join(words)

    def slice(self, first):
        """The text from the token `first` to the one before this."""
        return self.text[self.tokens[first].start:self.tokens[self.at - 1].end]

    def read_document(self):
        at = 0
        while self.peek() in ("pragma", "import"):
            is_import = self.take().text == "import"
            at = at if is_import and at else self.at if is_import else 0
            while self.peek() != ";" and self.at < len(self.tokens) and not self.tokens[self.at].is_on_new_line:
                self.take()
            if self.peek() == ";":
                self.take()
        head = [token.text for token in self.tokens[:self.at]]
        top = self.tokens[at - 1 if at else min(self.at, len(self.tokens) - 1)].start
        root = self.read_object()
        if self.at < len(self.tokens):
            raise Unreadable(f"{self.peek()!r} after the root object")
        return Document(self.text, list_all(self.tokens), head, top, root, self.labels)

    def starts_object(self):
        ahead = 0
        while self.is_word(ahead):
            if self.peek(ahead + 1) == "{":
                return self.peek(ahead)[0].isupper()
            if self.peek(ahead + 1) != ".":
                return False
            ahead += 2
        return False

    def read_object(self):
        start = self.tokens[self.at].start if self.at < len(self.tokens) else 0
        node = Node(self.take_path(), start)
        if self.peek() == "on":
            self.take()
            node.on = self.take_path()
        node.open = self.take("{").end
        self.read_members(node, "")
        node.end = self.tokens[self.at - 1].end
        return node

    def add(self, node, inner, role):
        inner.parent, inner.role = node, role
        return inner

    def read_members(self, node, group):
        while self.peek() != "}":
            if self.peek() == ";":
                self.take()
                continue
            first, word, after = self.at, self.peek(), self.peek(1)
            if after not in (":", ".", "{") and self.is_word(1):
                if word in MODIFIERS or word == "property":
                    self.read_declaration(node)
                    continue
                if word in ("signal", "enum"):
                    self.take(), self.take()
                    if self.peek() in ("(", "{"):
                        self.skip_group()
                    node.others.append(self.slice(first))
                    continue
                if word in ("function", "async"):
                    function = self.read_function()
                    node.functions[function.name] = function
                    continue
                if word == "component":
                    self.take()
                    name = self.take().text
                    self.take(":")
                    node.components[name] = self.add(node, self.read_object(), "component")
                    continue
            if after not in (".", "{") or word[:1].isupper():
                # `label.text: "x"` and `label { text: "x" }` can use the id `label`.
                self.labels.add(self.tokens[first].start if first < len(self.tokens) else 0)
            path = self.take_path()
            if self.peek() == ":":
                self.take()
                if path == "id" and not group:
                    self.labels.add(self.tokens[self.at].start)
                    node.id = self.take_word().text
                else:
                    node.values[group + path] = self.read_value(node)
            elif self.peek() == "{" and not path.rpartition(".")[2][0].isupper():
                self.take()
                self.read_members(node, f"{group}{path}.")
            else:
                self.at = first
                node.children.append(self.add(node, self.read_object(), "child"))
        self.take("}")

    def read_declaration(self, node):
        first = self.at
        while self.peek() in MODIFIERS:
            self.take()
        if self.peek() != "property":
            # `required name` for a property that the type has.
            self.take_word()
            node.others.append(self.slice(first))
            return
        self.take()
        self.take_path()
        if self.peek() == "<":
            while self.take().text != ">":
                pass
        header = self.slice(first)
        self.labels.add(self.tokens[self.at].start if self.at < len(self.tokens) else 0)
        name = self.take_word().text
        node.declared[name] = header
        if self.peek() == ":":
            self.take()
            (node.aliases if "alias" in header else node.values)[name] = self.read_value(node)

    def read_function(self):
        """A function with a name, or without one."""
        first = self.at
        if self.peek() == "async":
            self.take()
        self.take("function")
        if self.peek() == "*":
            self.take()
        if self.is_word():
            self.labels.add(self.tokens[self.at].start)
        name = self.take().text if self.is_word() else ""
        return self.read_body(first, name)

    def read_body(self, first, name=""):
        params = self.at
        if self.is_word():
            self.take()
        else:
            self.skip_group()
        params = self.slice(params)
        while self.peek() != "{":
            # The type of the result, or the arrow.
            self.take()
        header, start = self.slice(first), self.tokens[self.at].end
        body = self.find_body(self.at + 1, start)
        self.skip_group()
        return Function(name, header, params, self.tokens[first].start, start, self.tokens[self.at - 1].start, body=body)

    def find_body(self, at, start):
        while self.tokens[at].text[0] in "\"'":
            after = self.tokens[at + 1]
            if after.text == ";":
                start, at = after.end, at + 2
            elif after.is_on_new_line and (after.kind != "sign" or after.text in DIRECTIVE_ENDS) and after.text not in ("in", "instanceof"):
                start, at = after.start, at + 1
            else:
                break
        return start

    def read_value(self, node):
        first = self.at
        start = self.tokens[first].start if first < len(self.tokens) else 0
        nodes, is_list = [], False
        if self.starts_object():
            nodes = [self.add(node, self.read_object(), "value")]
        elif self.peek() == "[":
            self.take()
            is_list = self.starts_object()
            while is_list:
                nodes.append(self.add(node, self.read_object(), "value"))
                if self.peek() != ",":
                    self.take("]")
                    break
                self.take()
            if not is_list:
                self.at = first
        if nodes:
            return Value(start, self.tokens[self.at - 1].end, nodes=nodes, is_list=is_list)
        is_block = self.peek() == "{"
        self.skip_statement()
        tokens = self.tokens[first:self.at]
        is_statement = bool(tokens) and tokens[0].text in STATEMENTS
        # In a statement, the ";" is a part of it.
        if tokens and tokens[-1].text == ";" and not is_statement:
            tokens.pop()
        if not tokens:
            raise Unreadable("a property without a value")
        end = tokens[-1].end
        signs = [token for token in tokens if token.text != "-"]
        is_literal = len(signs) == 1 and (signs[0].kind in ("number", "text") and signs[0].text[0] not in "`/"
                                          or signs[0].text in ("true", "false"))
        has_result = self.ends_with_return(first) if is_block else not is_statement
        return Value(start, end, self.text[start:end], is_literal, is_block, is_statement, has_result, self.find_function(first, end))

    def ends_with_return(self, first):
        after, self.at, word = self.at, first + 1, ""
        try:
            while self.peek() != "}":
                word = self.peek()
                self.skip_statement()
            return word == "return"
        except Unreadable:
            return False
        finally:
            self.at = after

    def find_function(self, first, end):
        """The function that is the whole value from the token `first` to the place `end`."""
        after, self.at = self.at, first
        try:
            words = [token.text for token in self.tokens[first:first + 2]]
            if words[0] == "function" or words == ["async", "function"]:
                function = self.read_function()
            else:
                if self.peek() == "async":
                    self.take()
                if self.peek() != "(" and self.peek(1) != "=>":
                    return None
                params = self.at
                self.take() if self.is_word() else self.skip_group()
                if self.peek() != "=>":
                    return None
                if self.peek(1) != "{":
                    words = self.slice(params)
                    self.take()
                    return Function("", self.slice(first), words, self.tokens[first].start, self.tokens[self.at].start, end, True)
                self.at = params
                function = self.read_body(first)
            return function if self.tokens[self.at - 1].end == end else None
        except Unreadable:
            return None
        finally:
            self.at = after

    def skip_statement(self):
        word = self.peek()
        if word == "{":
            self.skip_group()
        elif word == "if":
            self.take()
            self.skip_group()
            self.skip_statement()
            if self.peek() == ";" and self.peek(1) == "else":
                self.take()
            if self.peek() == "else":
                self.take()
                self.skip_statement()
        elif word in ("switch", "with"):
            self.take()
            self.skip_group()
            self.skip_group()
        elif word == "try":
            while self.peek() in ("try", "catch", "finally"):
                self.take()
                if self.peek() == "(":
                    self.skip_group()
                self.skip_group()
        else:
            self.skip_expression()

    def skip_expression(self):
        first = self.at
        while self.at < len(self.tokens):
            token = self.tokens[self.at]
            if token.text == ";" and token.kind == "sign":
                self.take()
                return
            if token.text == "}" and token.kind == "sign":
                return
            # A line ends the expression where the next word cannot belong to it.
            if (self.at > first and token.is_on_new_line and token.kind == "word" and token.text not in ("in", "instanceof")
                    and self.tokens[self.at - 1].ends_expression):
                return
            if token.kind == "sign" and token.text in CLOSERS:
                self.skip_group()
            else:
                self.take()


def refuse_cut(read):
    """A file that a person is still typing can end anywhere, and only Qt knows good words for that."""
    @wraps(read)
    def read_safely(text):
        try:
            return read(text)
        except (IndexError, KeyError):
            raise Unreadable("a syntax error") from None
    return read_safely


@refuse_cut
def read_qml(text):
    return Parser(text).read_document()


@refuse_cut
def read_script(text):
    """A JavaScript file, with its functions that have a name and stand in no other one."""
    parser = Parser(text)
    head, functions, top = [], {}, True
    while parser.at < len(parser.tokens):
        token = parser.tokens[parser.at]
        # `.pragma library` and `.import "a.js" as A`.
        if top and token.text == ".":
            first = parser.at
            parser.take()
            while parser.at < len(parser.tokens) and not parser.tokens[parser.at].is_on_new_line:
                parser.take()
            head.append(parser.slice(first))
            continue
        top = False
        if token.text in ("function", "async") and "function" in (token.text, parser.peek(1)) and (
                parser.at == 0 or token.is_on_new_line or parser.tokens[parser.at - 1].text in (";", "}", "export", "default")):
            function = parser.read_function()
            if function.name in functions:
                raise Unreadable(f"two functions with the name {function.name}")
            functions[function.name] = function
        elif token.kind == "sign" and token.text in CLOSERS:
            parser.skip_group()
        else:
            parser.take()
    return Document(text, list_all(parser.tokens), head, 0, None, parser.labels, functions)
