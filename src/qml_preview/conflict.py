"""Find what else can set a value: Qt itself, the users of a component, a state, a binding or an animation."""
import re
from collections import defaultdict

from .trace import HOLDS_COMPONENT, is_unit, list_around, list_regions, read_type, takes_component


class Cold(Exception):
    """Why a change needs a new start of the app."""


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
# The names before a point in Qt that stand for no object of their own: `border.width`.
GROUPS = {"anchors", "border", "down", "drag", "easing", "font", "icon", "layer", "origin", "section", "sourceSize", "up"}
# These set values that they do not name.
MOVERS = {"ParentChange": ["x", "y", "width", "height", "scale", "rotation"], "PathAnimation": ["x", "y", "rotation"]}
PICTURE_TYPES = {"AnimatedImage", "BorderImage", "Image"}
# Which anchors, together, set a value.
OWNERS = {
    "width": ({"fill"}, {"left", "right"}), "height": ({"fill"}, {"top", "bottom"}),
    "x": ({"fill"}, {"left"}, {"right"}, {"horizontalCenter"}, {"centerIn"}),
    "y": ({"fill"}, {"top"}, {"bottom"}, {"verticalCenter"}, {"centerIn"}, {"baseline"}),
}


def overlap(name, other):
    """Whether two paths can set one value: `font` and `font.bold`. An empty one is any value."""
    return not name or not other or f"{name}.".startswith(f"{other}.") or f"{other}.".startswith(f"{name}.")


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


def find_scope(node):
    """The object around it that has the ids of its code. A state, a binding or an animation is a component of its own only in a place for one."""
    return next(part for part in list_around(node) if is_unit(part) and not (
        part.role == "value" and read_type(part.parent) not in HOLDS_COMPONENT and re.fullmatch(r"State|Transition|Binding|\w*(Changes?|Action|Animation|Animator)", read_type(part))))


def find_object(doc, node, name):
    """The object that the code of `node` finds by an id, or None for one that we do not know. Only an id of the same component is sure to come
    before each property with its name."""
    scope = find_scope(node)
    return next((other for other in doc.nodes if other.id == name and find_scope(other) is scope), None)


def list_tails(path, declared):
    """What is left of a path after each object that can be in it: `text` of `contentItem.text`. `declared` has the names of the app."""
    first, _, rest = path.partition(".")
    while rest and (first in declared or first not in GROUPS and not first[:1].isupper()):
        yield rest
        first, _, rest = rest.partition(".")


def find_target(doc, node):
    return find_object(doc, node, node.values["target"].text) if "target" in node.values else None


def find_setters(doc, list_bases):
    """What the states, bindings and animations of a file set: the object, or None for one that we do not know, and the path."""
    for node in doc.nodes:
        # `component Fallback: Binding {}`. The app can also have another type with the name of one of Qt, in a folder that this file does not use.
        kinds = {read_type(part) for part in (node, *list_bases(node))}
        setters = kinds & {"PropertyChanges", "AnchorChanges", "Binding"}
        for kind in kinds & MOVERS.keys():
            for path in MOVERS[kind]:
                yield find_target(doc, node), path
        if setters and not node.on:
            target = find_target(doc, node)
            paths = [*list_text(node, "property")] if "Binding" in setters else []
            for name in node.values:
                first, _, rest = name.partition(".")
                if rest and (first in doc.ids or "target" not in node.values):
                    # `Binding { box.width: 50 }` of Qt 6.
                    yield find_object(doc, node, first), rest
                elif setters != {"Binding"} and name not in ("explicit", "restoreEntryValues", "target"):
                    paths.append(name)
            for path in paths:
                yield target, path
        elif node.on or any(re.search("Anim|Action$", kind) for kind in kinds):
            around = [*list_around(node)]
            if any(read_type(part) in ("Behavior", "Transition") for part in around):
                continue
            if node.on:
                yield node.parent, node.on
            elif not any(part.on for part in around):
                paths = [*list_text(node, "property", "properties")] or [
                    kind.removesuffix("Animator").lower() for kind in kinds if kind.endswith("Animator")]
                for path in paths:
                    yield find_target(doc, node), path


class Files:
    """All the files of a version, and how their components use each other. `read_names(file)` gives the names of its component."""

    def __init__(self, docs, read_names):
        self.docs, self.files, self.names = docs, {}, {}
        self.users, self.roots, self.keys = defaultdict(list), defaultdict(list), set()
        for file, doc in docs.items():
            for region in list_regions(doc):
                self.keys |= region.gives
            for node in doc.nodes:
                self.files[node] = file
                self.users[read_type(node)].append(node)
                self.names[node] = read_names(file) if not node.parent else {
                    name for name, component in node.parent.components.items() if component is node}
                for name in self.names[node]:
                    self.roots[name].append(node)
        nodes, self.setters = [node for doc in docs.values() for node in doc.nodes], []
        # An object in a type that takes a component has ids of its own, and nothing in this file tells so.
        is_unclear = any(takes_component(node) for node in nodes)
        declared = {name for node in nodes for name in node.declared}
        for doc in docs.values():
            for target, path in find_setters(doc, self.list_bases):
                self.setters += [(None if is_unclear else target, path), *((None, rest) for rest in list_tails(path, declared))]
        # `Banner { contentItem.text: "x" }`
        self.setters += [(None, rest) for node in nodes for name in node.values for rest in list_tails(name, declared)]
        # In `property alias title: page.heading.text`, any object can be the `heading`. These have the name after each such value.
        self.deep_aliases = [(node, name, rest) for node in nodes for name in node.aliases for rest in list_tails(read_alias(node, name)[1], declared)]
        if "" in self.keys:
            # Something else makes these values, and it can be any code of the app. A text can be the name in `{ [name]: 5 }`.
            self.keys |= {name for doc in docs.values() for region in list_regions(doc) for name in region.keys | region.sets}
            # It can also be in `JSON.parse('{"name":5}')`.
            self.keys |= {word for doc in docs.values() for token in doc.tokens if token.kind == "text" for word in re.findall(r"\w+", token.text)}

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

    def is_safe(self, node, name):
        first, parts = name.partition(".")[0], [node, *self.list_users(node), *self.list_bases(node)]
        for part in parts:
            if first in part.declared:
                if "alias" not in part.declared[first]:
                    return True
                target, path = read_alias(part, first)
                owner = self.docs[self.files[part]].ids.get(target)
                return bool(owner and path) and self.is_safe(owner, path)
        if first == "source":
            return any(read_type(part) in PICTURE_TYPES for part in parts)
        return first in SAFE

    def can_resize(self, node, name):
        """Whether a value of an object can change a size. A property of the app itself only does so through a binding."""
        if not node or name in LOOKS:
            return False
        return not any(name in part.functions or "alias" not in part.declared.get(name, "alias") for part in (node, *self.list_bases(node)))

    def list_origins(self, node, name, seen):
        """The same value in the files of its types, also where an alias there stands for it: each object, and the path."""
        for part in [node, *self.list_bases(node)]:
            if (part, name) in seen:
                continue
            seen.add((part, name))
            yield part, name
            first, _, rest = name.partition(".")
            if "alias" in part.declared.get(first, ""):
                target, path = read_alias(part, first)
                owner = self.docs[self.files[part]].ids.get(target)
                if not owner:
                    raise Cold(f"more than one object has the id {target}")
                yield from self.list_origins(owner, ".".join(filter(None, (path, rest))), seen)

    def list_aliases(self, node, name):
        """The aliases of a value, in its own file and in those that use its component: each owner, the name, and the path."""
        for user in [node, *self.list_users(node)]:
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

    def find_paths(self, node, name):
        """All the names of a value, also those that it has through aliases."""
        paths, todo, seen = {name}, [(node, name)], set()
        while todo:
            for part, path in self.list_origins(*todo.pop(), set()):
                paths |= {path, *({"font"} & {*part.declared.get(path, "").split()})}
                for owner, alias, outer in self.list_aliases(part, path):
                    if (owner, alias) not in seen:
                        seen.add((owner, alias))
                        todo.append((owner, outer))
        return paths

    def refuse_conflict(self, node, name, place, seen=()):
        """A value that something else also sets can now have that other value."""
        users = [*self.list_users(node)]
        places = [*((user, name) for user in users), *self.list_origins(node, name, set())]
        for owner, own in places:
            if any((target is owner or target is None) and overlap(own, path) for target, path in self.setters):
                raise Cold(f"{name} at {place} also changes in a state, a binding or an animation")
            anchors = {path.partition(".")[2] for path in owner.values if path.startswith("anchors.")}
            if any(needed <= anchors for needed in OWNERS.get(own, ())):
                raise Cold(f"the anchors set {name} at {place}")
        if any(overlap(name, other) for user in users for other in user.values):
            raise Cold(f"{name} at {place} can have another value where the component is used")
        if is_unit(node) and name.partition(".")[0] in self.keys:
            raise Cold(f"the code that makes the object at {place} can set {name}")
        if seen and any(overlap(name, other) for other in node.values):
            raise Cold(f"{name} at {place} also gets a value through an alias")
        for owner, alias, path in self.list_aliases(node, name):
            if (owner, alias) in seen:
                continue
            self.refuse_conflict(owner, path, place, (*seen, (owner, alias)))
