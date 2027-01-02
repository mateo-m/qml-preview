"""Find what else can set a value: Qt itself, the users of a component, a state, a binding or an animation."""
import re
from collections import Counter, defaultdict
from functools import cached_property
from posixpath import basename

from .trace import CREATORS, HOLDS_COMPONENT, Slots, is_unit, list_around, list_regions, read_escapes, read_type


class Cold(Exception):
    """Why a change needs a new start of the app."""


class Conflict(Cold):
    """Something else sets the changed value. It can know the object, thus a new object in its place is no answer."""


# The values of Qt that can change at any time, and are then as if they always were so. Each other one can do more.
SAFE = set("""
    Layout anchors antialiasing border bottomLeftRadius bottomPadding bottomRightRadius clip color duration easing elide enabled fillMode font height
    horizontalAlignment horizontalPadding implicitHeight implicitWidth leftPadding lineHeight lineHeightMode linkColor maximumLineCount opacity
    padding placeholderText placeholderTextColor radius renderType rightPadding rotation scale selectedTextColor selectionColor smooth source sourceSize
    spacing style styleColor text textFormat topLeftRadius topPadding topRightRadius transformOrigin verticalAlignment verticalPadding visible width
    wrapMode x y z
""".split())
# Those of them that never change the size of something.
LOOKS = set("""
    antialiasing bottomLeftRadius bottomRightRadius clip color duration easing enabled fillMode linkColor opacity placeholderTextColor radius renderType
    rotation scale selectedTextColor selectionColor smooth style styleColor topLeftRadius topRightRadius transformOrigin z
""".split())
FONT = {"bold", "capitalization", "family", "italic", "letterSpacing", "pixelSize", "pointSize", "strikeout", "styleName", "underline", "weight", "wordSpacing"}
# Two names of Qt for one value: `bold` is a `weight` of 700.
TWINS = {"bold": "weight", "weight": "bold"}
# The names before a point in Qt that stand for no object of their own: `border.width`.
GROUPS = {"anchors", "border", "down", "drag", "easing", "font", "icon", "layer", "origin", "section", "sourceSize", "up"}
# These set values that they do not name.
MOVERS = {"ParentChange": ["x", "y", "width", "height", "scale", "rotation"], "PathAnimation": ["x", "y", "rotation"]}
PICTURE_TYPES = {"AnimatedImage", "BorderImage", "Image"}
DATA_TYPES = {"ListElement", "QtObject"}
# Which anchors, together, set a value.
OWNERS = {
    "width": ({"fill"}, {"left", "right"}), "height": ({"fill"}, {"top", "bottom"}),
    "x": ({"fill"}, {"left"}, {"right"}, {"horizontalCenter"}, {"centerIn"}),
    "y": ({"fill"}, {"top"}, {"bottom"}, {"verticalCenter"}, {"centerIn"}, {"baseline"}),
}


def overlap(name, other):
    """Whether two paths can set one value: `font` and `font.bold`. An empty one is any value."""
    return not name or not other or f"{name}.".startswith(f"{other}.") or f"{other}.".startswith(f"{name}.")


def find_twin(path):
    """The other name of Qt for a value, or ""."""
    group, _, name = path.rpartition(".")
    return f"{group}.{TWINS[name]}" if group and name in TWINS else ""


def is_given(paths, given):
    """Whether code gives a value under one of the names in `given`. `paths` has all the names of the value."""
    names = {name for path in paths for name in path.split(".")}
    if any(path.endswith("font") for path in paths):
        # `var font = label.font; font.bold = true`
        names |= FONT
    return any(name.rpartition(".")[2] in names or any(overlap(path, name) for path in paths) for name in given)


def read_alias(node, name):
    """The id and the path that an alias stands for."""
    target, _, path = re.sub(r"/\*.*?\*/|//[^\n]*|\s", "", node.aliases[name].text, flags=re.DOTALL).partition(".")
    return target, path


def list_text(node, *names):
    """The texts in `property: "x"` and `properties: "x,y"`, or an empty one for something that is not a text there."""
    for name in names:
        if name in node.values:
            value = node.values[name]
            yield from re.split(r"\s*,\s*", value.text[1:-1].strip()) if value.is_literal and "\\" not in value.text else [""]


def list_tails(path, declared):
    """What is left of a path after each object that can be in it: `text` of `contentItem.text`. `declared` has the names of the app."""
    first, _, rest = path.partition(".")
    # `up.indicator.opacity` and `ScrollBar.vertical.opacity` have an object after the group.
    while rest and (first in declared or "." in rest or first not in GROUPS and not first[:1].isupper()):
        yield rest
        first, _, rest = rest.partition(".")


def find_setters(doc, list_bases):
    """The paths that the states, bindings and animations of a file set. It does not say in which object, because nothing tells that for sure: code can
    change a `target`, and its id can be another object in a delegate."""
    for node in doc.nodes:
        # `component Fallback: Binding {}`. The app can also have another type with the name of one of Qt, in a folder that this file does not use.
        kinds = {read_type(part) for part in (node, *list_bases(node))}
        for kind in kinds & MOVERS.keys():
            yield from MOVERS[kind]
        if node.on:
            yield from () if "Behavior" in kinds else [node.on]
            continue
        if "Binding" in kinds:
            yield from list_text(node, "property")
        if setters := kinds & {"PropertyChanges", "AnchorChanges", "Binding"}:
            # `Binding { box.width: 50 }` of Qt 6 has the id before the point.
            yield from (name for name in node.values if "." in name or setters != {"Binding"} and name not in ("explicit", "restoreEntryValues", "target"))
        elif any(re.search("Anim|Action$", kind) for kind in kinds):
            # What these change in a `Behavior` or a `Transition` ends at the value of the object or of a state, unless they have their own end.
            is_inside = any(read_type(part) in ("Behavior", "Transition") for part in list_around(node))
            if not is_inside or node.values.keys() & {"target", "targets"} and node.values.keys() & {"to", "value"}:
                yield from list_text(node, "property", "properties")
                yield from (kind.removesuffix("Animator").lower() for kind in kinds if kind.endswith("Animator"))


def is_held(doc, names, list_bases):
    """Whether a state, a binding or an animation of a file can change an object that it does not name with its id, such as `pane.item`. With a new
    object in that place, it can still change the old one. `names` has the properties of the app, which can hold any object."""
    ids, plain = doc.ids.keys() - names, 0
    for node in doc.nodes:
        kinds = {read_type(part) for part in (node, *list_bases(node))}
        for name in node.values.keys() & {"target", "targets"}:
            plain += 1
            if kinds != {"Connections"} and not set(re.findall(r"[^\s,\[\]]+", node.values[name].text)) <= ids | {"null"}:
                return True
        if "AnchorChanges" in kinds and any(name.startswith("anchors.") and value.text != "undefined" and not (
                re.fullmatch(r"\w+\.\w+", value.text) and value.text.partition(".")[0] in ids | {"parent"}) for name, value in node.values.items()):
            return True
        # `PropertyChanges { target: card; contentItem.text: "x" }`, and `pane.item.text: "x"` of Qt 6.
        for path in [*(node.values if kinds & {"PropertyChanges", "Binding"} else ()), *list_text(node, "property", "properties")]:
            first, _, rest = path.partition(".")
            if not path or any(True for _ in list_tails(rest if first in ids else path, names)):
                return True
    # Each other use of these words can give a state another object, such as `changes.target = pane.item`, and nothing tells which one.
    words = [token.text for token in doc.tokens if token.kind != "text"]
    return words.count("target") + words.count("targets") > plain or bool({"ParentChange", "\\"} & {*words}) or any(
        re.search(r"\b(?:targets?|ParentChange|AnchorChanges|PropertyChanges|Binding)\b", read_escapes(token.text)) for token in doc.tokens if token.kind == "text")


class Files:
    """All the files of a version, and how their components use each other. `read_names(file)` gives the names of its component.

    `earlier` has the files of the version before this one. What its code did stays: a page that it opened is still there when nothing opens it any more.
    """

    def __init__(self, docs, read_names, earlier=None):
        self.docs, self.files, self.names = docs, {}, {}
        self.users, self.roots = defaultdict(list), defaultdict(list)
        for file, doc in docs.items():
            for node in doc.nodes:
                self.files[node] = file
                self.users[read_type(node)].append(node)
                self.names[node] = read_names(file) if not node.parent else {
                    name for name, component in node.parent.components.items() if component is node}
                for name in self.names[node]:
                    self.roots[name].append(node)
        nodes = [node for doc in docs.values() for node in doc.nodes]
        self.slots = Slots(docs)
        declared, ids = {name for node in nodes for name in node.declared}, {node.id for node in nodes}
        found = {path for doc in docs.values() for path in find_setters(doc, self.list_bases)}
        # A user can also set a value inside another one: `Banner { contentItem.text: "x" }`.
        self.setters = found | {rest for path in found for rest in list_tails(path, declared | ids)} | {
            rest for node in nodes for name in node.values for rest in list_tails(name, declared)} | (earlier.setters if earlier else set())
        # In `property alias title: page.heading.text`, any object can be the `heading`. These have the name after each such value.
        self.deep_aliases = [(node, name, rest) for node in nodes for name in node.aliases for rest in list_tails(read_alias(node, name)[1], declared)]
        # Whether something can change an object, and keep the old one when a new one takes its place.
        self.is_held = bool(earlier and earlier.is_held) or any(is_held(doc, declared, self.list_bases) for doc in docs.values()) or any(
            overlap(name, path) for _, name, _ in self.deep_aliases for path in self.setters)
        regions = [region for doc in docs.values() for region in list_regions(doc)]
        self.texts = {word for doc in docs.values() for token in doc.tokens if token.kind == "text" for word in re.findall(r"[\w$]+", read_escapes(token.text))}
        # The names that code and aliases use.
        self.reads = self.texts.union(*(region.words for region in regions))
        self.reads |= {read_alias(node, name)[1].rpartition(".")[2] for node in nodes for name in node.aliases}
        if earlier:
            self.texts |= earlier.texts
            self.reads |= earlier.reads
        self.keys, self.roles, made = self.read_first_values(nodes, regions)
        if earlier:
            self.keys |= earlier.keys
            self.roles |= earlier.roles
        self.made = made.union(*map(self.list_bases, made))
        self.makes = made

    @cached_property
    def named(self):
        return Counter(name for node in self.files for name in (node.id, *node.declared, *node.functions))

    def count_name(self, name):
        """How many objects, properties and functions have this name."""
        return self.named[name]

    @cached_property
    def given(self):
        """The names that code can give, in three groups. Those of an object have its number, so that a second one with the same name counts as new. The
        objects of a new version only have their numbers after the comparison."""
        return [{(name,) for name in self.keys}, {(name,) for name in self.roles}, {
            (name, self.files[node], node.uid) for node in self.makes for part in (node, *self.list_bases(node)) for name in part.declared}]

    def read_first_values(self, nodes, regions):
        """What code can give to an object that it makes: the names that code has in an object or in a text, those that an object of QML gives, and the
        objects that code can make. The values can come from anywhere, as in `push("Card.qml", rows[at])`, and nothing tells from where."""
        if not CREATORS & self.reads:
            return set(), set(), set()
        roles = {name for node in nodes if self.is_data(node) for name in (*node.values, *node.declared)}
        made = {node for node in nodes if self.is_component(node) and (
            self.is_reached(node) if node.parent else self.texts.issuperset(re.findall(r"[\w$]+", basename(self.files[node]).partition(".")[0])))}
        return self.texts.union(*(region.keys | region.sets for region in regions)), roles, made

    def find_holders(self, node):
        """The properties that can hold an object as a component. That of a `Repeater` also gets the object that has no property before it, and so can one
        of the app. More than one file can have the type around it, and nothing tells which one."""
        names = {name for name, value in node.parent.values.items() if node in value.nodes}
        return names or self.find_slots(read_type(node.parent))

    def find_slots(self, kind):
        found, kinds = set(), [kind]
        for kind in kinds:
            found.add(HOLDS_COMPONENT.get(kind, ""))
            for root in self.roots.get(kind, ()):
                if any("default" in header for header in root.declared.values()):
                    found.add(self.slots.find_default(root))
                elif read_type(root) not in kinds:
                    kinds.append(read_type(root))
        return found - {""}

    def is_component(self, node):
        """Whether it is the top of a component, also where only the type around it makes it one."""
        return is_unit(node) or bool(self.find_holders(node))

    def holds_reached(self, top):
        """Whether code or a `StackView` can have made objects from a component in this object or in its types. These stay when it goes."""
        return any(part.parent and self.is_component(part) and self.is_reached(part) for part in self.walk(top))

    def is_reached(self, node):
        """Whether code can make objects from the component with this object at its top: one with an id, one in a property that the app declares, or one in
        a property of Qt with a name that code uses. Nothing tells for sure whose property that code means."""
        parent = node.parent
        if read_type(parent) == "Component":
            return bool(parent.id or not parent.parent or not self.find_holders(parent) or self.is_reached(parent))
        return any(name.rpartition(".")[2] in self.reads or any(name in part.declared for part in (parent, *self.list_bases(parent)))
                   for name in self.find_holders(node))

    def is_data(self, node):
        return any(read_type(part) in DATA_TYPES for part in (node, *self.list_bases(node)))

    def is_only_data(self, node):
        """Whether each object that can be its type is data. A view and a list of values can have the same name."""
        return all(read_type(part) in DATA_TYPES or any(root is not part for root in self.roots.get(read_type(part), ()))
                   for part in (node, *self.list_bases(node)))

    def can_make(self, node, name):
        """Whether code can make an object with a first value of this name. A server can also give the name of a property of the app."""
        return name in self.keys or name in self.roles and not self.is_only_data(node) or node in self.made and any(
            name in part.declared for part in (node, *self.list_bases(node)))

    def list_users(self, node, seen=()):
        """The object in each file that uses it."""
        if node in seen:
            raise Cold(f"{node.type} contains itself")
        for name in self.names[node]:
            for user in self.users[name]:
                yield user
                yield from self.list_users(user, (*seen, node))

    def list_bases(self, node):
        """The object as the file of its type writes it, and so on. Inside a component, the same type is the one of Qt."""
        found = [node]
        for part in found:
            new = [root for root in self.roots.get(read_type(part), ()) if root not in found]
            found += new
            yield from new

    def walk(self, node):
        """All the objects that come with one, also those of its types."""
        todo, seen = [node], set()
        while todo:
            for part in todo.pop().walk():
                if part not in seen:
                    seen.add(part)
                    yield part
                    todo += [root for root in self.roots.get(read_type(part), ()) if root not in seen]

    def refuse_unsafe(self, node, name, place, seen=()):
        """A value that does more than to change what a person sees, or that is in an object which nothing tells."""
        if (node, name) in seen:
            raise Cold(f"more than one file can be the {node.type} at {place}")
        (first, _, rest), parts = name.partition("."), [node, *self.list_users(node), *self.list_bases(node)]
        is_safe = first in SAFE if first != "source" else any(read_type(part) in PICTURE_TYPES for part in parts)
        if part := next((part for part in parts if first in part.declared), None):
            kind = part.declared[first].split()[-1]
            if kind != "alias":
                # `property font big` has values in it, and `property Text heading` has an object.
                if rest and (kind == "var" or not kind.islower()):
                    raise Cold(f"{first} at {place} can be any object")
                return
            target, path = read_alias(part, first)
            owner = self.docs[self.files[part]].ids.get(target)
            is_safe = bool(owner and path)
            if is_safe:
                self.refuse_unsafe(owner, ".".join(filter(None, (path, rest))), place, (*seen, (node, name)))
        if not is_safe:
            raise Cold(f"{name} at {place} does more than to change what a person sees")

    def can_resize(self, node, name):
        """Whether a value of an object can change a size. A property of the app itself only does so through a binding."""
        if not node or name in LOOKS:
            return False
        return not any(name in part.functions or "alias" not in part.declared.get(name, "alias") for part in (node, *self.list_bases(node)))

    def list_origins(self, node, name, seen, user=None, has_twins=True):
        """The same value in the files of its types, also where an alias there stands for it, and its twin: each object, the path, and the object that uses
        this type."""
        user = user or node
        for part in [node, *self.list_bases(node)]:
            if (part, name) in seen:
                continue
            seen.add((part, name))
            yield part, name, user
            if has_twins and (twin := find_twin(name)):
                yield part, twin, user
            first, _, rest = name.partition(".")
            if "alias" in part.declared.get(first, ""):
                target, path = read_alias(part, first)
                owner = self.docs[self.files[part]].ids.get(target)
                if not owner:
                    raise Cold(f"more than one object has the id {target}")
                yield from self.list_origins(owner, ".".join(filter(None, (path, rest))), seen, None if part is user else user, has_twins)

    def list_aliases(self, node, name, has_users=True):
        """The aliases of a value, in its own file and in those that use its component: each owner, the name, and the path."""
        for user in [node, *(self.list_users(node) if has_users else ())]:
            doc = self.docs[self.files[user]]
            for owner in doc.nodes if user.id else ():
                for alias, header in owner.declared.items():
                    if "alias" in header:
                        target, path = read_alias(owner, alias)
                        if target == user.id and overlap(name, path):
                            rest = name[len(path):].lstrip(".")
                            yield owner, alias, f"{alias}.{rest}" if rest else alias
        for owner, alias, path in self.deep_aliases:
            if overlap(name, path):
                yield owner, alias, alias + name[len(path):]

    def has_other_name(self, node, name):
        """Whether something also gives the value of an object under another name, which is an alias."""
        # The value of a type stops when its user gives one under the same name, and goes on under the other name of Qt.
        return any(find_twin(path) in part.values for part, path, _ in self.list_origins(node, name, set(), has_twins=False)) or any(
            overlap(path, other) for part, path, is_own in self.find_places(node, name) if is_own for owner in (part, *self.list_users(part))
            for other in owner.values if owner is not node or not overlap(name, other))

    def find_paths(self, node, name):
        """All the names of a value, also those that it has through aliases."""
        places = self.find_places(node, name)
        return {path for _, path, _ in places} | {"font" for part, path, _ in places if "font" in part.declared.get(path, "").split()}

    def find_places(self, node, name):
        """Each object that has the value, its name there, and whether the value is there only for it. Other objects use the file of a type too."""
        places, todo, seen = set(), [(node, name)], {(node, name)}

        def add(owner, path, key):
            if (owner, key) not in seen:
                seen.add((owner, key))
                todo.append((owner, path))

        while todo:
            for part, path, user in self.list_origins(*todo.pop(), set()):
                places.add((part, path, part is user))
                bases = {*self.list_bases(user)}
                if part in bases:
                    add(user, path, path)
                for owner, alias, outer in self.list_aliases(part, path, part is user):
                    # An alias of the type is also one of the object. Each one counts once, because `property alias self: box` in `box` has no end.
                    add(user if owner in bases else owner, outer, (alias,))
        return places

    def refuse_conflict(self, node, name, place, seen=()):
        """A value that something else also sets can now have that other value."""
        users = [*self.list_users(node)]
        origins = [*self.list_origins(node, name, set())]
        for owner, own in [*((user, name) for user in users), *((part, path) for part, path, _ in origins)]:
            anchors = {path.partition(".")[2] for path in owner.values if path.startswith("anchors.")}
            if any(needed <= anchors for needed in OWNERS.get(own, ())):
                raise Cold(f"the anchors set {name} at {place}")
        if any(overlap(name, other) for user in users for other in user.values):
            raise Cold(f"{name} at {place} can have another value where the component is used")
        if not seen and any(is_own and self.is_component(part) and self.can_make(part, path.partition(".")[0]) for part, path, is_own in self.find_places(node, name)):
            raise Cold(f"the code that makes the object at {place} can set {name}")
        if seen and any(overlap(name, other) for other in node.values):
            raise Cold(f"{name} at {place} also gets a value through an alias")
        for owner, alias, path in self.list_aliases(node, name):
            if (owner, alias) in seen:
                continue
            self.refuse_conflict(owner, path, place, (*seen, (owner, alias)))
        if not seen and self.has_other_name(node, name):
            raise Cold(f"{name} at {place} also gets a value through an alias")
