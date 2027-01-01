"""Find what else can set a value: Qt itself, the users of a component, a state, a binding or an animation."""
import re
from collections import defaultdict

from .trace import HOLDS_COMPONENT, find_data, is_unit, list_around, list_regions, read_type


class Cold(Exception):
    """Why a change needs a new start of the app."""


class Bound(Cold):
    """The code of the app gave a live object a binding, which a new object in its place does not have."""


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


def read_alias(node, name):
    """The id and the path that an alias stands for."""
    target, _, path = re.sub(r"/\*.*?\*/|//[^\n]*|\s", "", node.aliases[name].text, flags=re.DOTALL).partition(".")
    return target, path


def list_text(node, *names):
    """The texts in `property: "x"` and `properties: "x,y"`, or an empty one for something that is not a text there."""
    for name in names:
        if name in node.values:
            value = node.values[name]
            yield from re.split(r"\s*,\s*", value.text[1:-1].strip()) if value.is_literal else [""]


def find_target(doc, node):
    """The object that the `target` of `node` names, or None for one that we do not know, such as an id inside another component."""
    found = doc.ids.get(node.values["target"].text) if "target" in node.values else None
    around = [*list_around(node)]
    closed = [part for part in list_around(found) if part.role == "component" or part.parent and read_type(part.parent) in HOLDS_COMPONENT]
    return found if all(part in around for part in closed) else None


def find_setters(doc):
    """What the states, bindings and animations of a file set: the object, or None for one that we do not know, and the path."""
    for node in doc.nodes:
        kind = read_type(node)
        if kind in ("PropertyChanges", "AnchorChanges", "Binding") and not node.on:
            target = find_target(doc, node)
            paths = [*list_text(node, "property")] if kind == "Binding" else []
            for name in node.values:
                first, _, rest = name.partition(".")
                if first in doc.ids and rest:
                    # `Binding { box.width: 50 }` of Qt 6.
                    yield doc.ids[first], rest
                elif rest and first not in SAFE and "target" not in node.values:
                    # The id of another file.
                    yield None, rest
                elif kind != "Binding" and name not in ("explicit", "restoreEntryValues", "target"):
                    paths.append(name)
            for path in paths:
                yield target, path
        elif re.search("Anim|Action$", kind) or node.on:
            around = [*list_around(node)]
            if any(read_type(part) in ("Behavior", "Transition") for part in around):
                continue
            if node.on:
                yield node.parent, node.on
            elif not any(part.on for part in around):
                paths = [*list_text(node, "property", "properties")] or ([kind.removesuffix("Animator").lower()] if kind.endswith("Animator") else [])
                for path in paths:
                    yield find_target(doc, node), path


def is_row(node):
    """Whether a view makes this component for its rows."""
    if not node.parent or read_type(node.parent) == "Component":
        return False
    return node.role == "child" or any(name.lower().endswith("delegate") and node in value.nodes for name, value in node.parent.values.items())


class Files:
    """All the files of a version, and how their components use each other. `read_names(file)` gives the names of its component."""

    def __init__(self, docs, read_names):
        self.docs, self.files, self.names = docs, {}, {}
        self.users, self.roots, self.setters, self.keys = defaultdict(list), defaultdict(list), [], set()
        for file, doc in docs.items():
            self.setters += find_setters(doc)
            for region in list_regions(doc):
                self.keys |= region.gives
            for node in doc.nodes:
                self.files[node] = file
                self.users[read_type(node)].append(node)
                self.names[node] = read_names(file) if not node.parent else {
                    name for name, component in node.parent.components.items() if component is node}
                for name in self.names[node]:
                    self.roots[name].append(node)
        if "" in self.keys:
            # Something else makes these values, and it can be any code of the app. A text can be the name in `{ [name]: 5 }`.
            self.keys |= {name for doc in docs.values() for region in list_regions(doc) for name in region.keys | region.sets}
            self.keys |= {token.text[1:-1] for doc in docs.values() for token in doc.tokens if token.kind == "text" and token.text[1:-1].isidentifier()}
        # What a `Loader` or `createObject` can make.
        self.units = {node for node in self.files if is_unit(node) and not is_row(node)}
        data, has_item = find_data(docs), any("item" in node.declared for node in self.files)
        # The names of what code gives a binding, each with the objects that can have it, or None for any.
        self.bound = [(None, {""}) if path[0] in data else (self.find_receivers(doc, region, path, has_item), {*path} - {""} or {""})
                      for doc in docs.values() for region in list_regions(doc) for path in region.binds]

    def find_receivers(self, doc, region, path, has_item):
        root, *inner = path
        if inner and root in doc.ids and (len(inner) == 1 or inner[0] in SAFE):
            return {doc.ids[root]}
        if path[-2:-1] == ["item"] and not has_item:
            return self.units
        scope = [node for node in list_around(region.node) if node is region.node or is_unit(node)]
        # `width`, `font.bold` or a property of the app
        if root and scope and (root in SAFE or not inner and any(root in part.declared for node in scope for part in (node, *self.list_bases(node)))):
            return {*scope}
        return None

    def refuse_bound(self, node):
        for part in self.walk(node):
            names = {"", *part.declared, *(name for path in part.values for name in path.split("."))}
            if any(receivers is None and names & bound for receivers, bound in self.bound):
                raise Cold(f"code can give {part.type} a binding")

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
        for receivers, names in self.bound:
            # A type that a `Loader` can also open is another object than the one here.
            if any((receivers is None or owner in receivers and (receivers is not self.units or owner is node or owner in users))
                   and names & {"", *own.split(".")} for owner, own in places):
                raise Bound(f"code {'can give' if '' in names or not receivers else 'gives'} {name} at {place} a binding")
        for owner, alias, path in self.list_aliases(node, name):
            if (owner, alias) in seen:
                continue
            self.refuse_conflict(owner, path, place, (*seen, (owner, alias)))
