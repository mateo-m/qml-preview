"""Find what else can set a value: Qt itself, the users of a component, a state, a binding or an animation."""
import re
from collections import defaultdict
from functools import cached_property

from .trace import CREATORS, is_unit, list_around, list_regions, read_type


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
# The size and the place of an item. A change of one of these can change the others.
GEOMETRY = {"anchors", "baselineOffset", "childrenRect", "contentHeight", "contentWidth", "contentX", "contentY", "height", "implicitHeight",
            "implicitWidth", "lineCount", "paintedHeight", "paintedWidth", "parent", "truncated", "width", "x", "y"}
SHAPES = GEOMETRY | {"Layout", "bottomPadding", "elide", "fillMode", "font", "horizontalPadding", "leftPadding", "lineHeight", "lineHeightMode",
                     "maximumLineCount", "padding", "rightPadding", "sourceSize", "spacing", "text", "textFormat", "topPadding", "verticalPadding",
                     "visible", "wrapMode"}
# What Qt itself changes with a size.
SIZES = GEOMETRY | {"atXBeginning", "atXEnd", "atYBeginning", "atYEnd", "children", "containsMouse", "currentSection", "hovered", "length", "visibleArea",
                    "visibleChildren"}
# What Qt changes with one of these it also changes in the items inside.
INHERITED = {"activeFocus", "enabled", "visible"}
# What changes with the file of a picture.
LOADED = {"implicitHeight", "implicitWidth", "progress", "status"}
# A change of one of these changes no other value of Qt.
PAINT = {"antialiasing", "border", "color", "opacity", "radius", "rotation", "scale", "smooth", "style", "styleColor", "z"}
# Qt changes these on its own, and an app often declares a property with such a name.
DERIVED = SIZES | INHERITED | LOADED | {"containsPress", "count", "currentIndex", "currentItem", "currentText", "displayText", "down", "duration", "index", "item",
                                        "position", "pressed", "running", "state", "value", "visualPosition", "window"}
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
    target, _, path = re.sub(r"\s", "", node.values[name].text).partition(".")
    return target, path


def list_text(node, *names):
    """The texts in `property: "x"` and `properties: "x,y"`, or an empty one for something that is not a text there."""
    for name in names:
        if name in node.values:
            value = node.values[name]
            yield from re.split(r"\s*,\s*", value.text[1:-1].strip()) if value.is_literal else [""]


def find_setters(doc):
    """What the states, bindings and animations of a file set: the object, or None for one that we do not know, and the path."""
    for node in doc.nodes:
        kind = read_type(node)
        if kind in ("PropertyChanges", "AnchorChanges", "Binding"):
            target = doc.ids.get(node.values["target"].text) if "target" in node.values else None
            paths = [*list_text(node, "property")] if kind == "Binding" else []
            for name in node.values:
                first, _, rest = name.partition(".")
                if first in doc.ids and rest:
                    # `Binding { box.width: 50 }` of Qt 6.
                    yield doc.ids[first], rest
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
                    yield doc.ids.get(node.values["target"].text) if "target" in node.values else None, path


class Files:
    """All the files of a version, and how their components use each other. `read_names(file)` gives the names of its component."""

    def __init__(self, docs, read_names):
        self.docs, self.files, self.names = docs, {}, {}
        self.users, self.roots, self.setters, self.keys = defaultdict(list), defaultdict(list), [], set()
        for file, doc in docs.items():
            self.setters += find_setters(doc)
            for region in list_regions(doc):
                if region.calls & CREATORS:
                    self.keys |= region.keys
            for node in doc.nodes:
                self.files[node] = file
                self.users[read_type(node)].append(node)
                self.names[node] = read_names(file) if not node.parent else {
                    name for name, component in node.parent.components.items() if component is node}
                for name in self.names[node]:
                    self.roots[name].append(node)

    @cached_property
    def targets(self):
        """The objects with the names of what states, bindings, animations and aliases set there. For one that we do not know, the object is None."""
        found = {(target, path.partition(".")[0]) for target, path in self.setters}
        for doc in self.docs.values():
            for node in doc.nodes:
                for alias, header in node.declared.items():
                    if "alias" in header:
                        target, path = read_alias(node, alias)
                        found.add((doc.ids.get(target), path.partition(".")[0]))
        return found

    def is_target(self, node, name):
        return bool(self.targets & {(node, name), (node, ""), (None, name), (None, "")})

    def list_targets(self, region, doc):
        """The names of the values that a binding sets, apart from its own. "" is any name."""
        if region.name == "state":
            return {path.partition(".")[0] for _, path in self.setters}
        if region.node and re.search("Anim|Action$|Binding$|State$", read_type(region.node)):
            return {path.partition(".")[0] for _, path in find_setters(doc)}
        return set()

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
        while roots := [root for root in self.roots.get(read_type(node), ()) if root is not node]:
            yield from roots
            node = roots[0]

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

    def refuse_conflict(self, node, name, place):
        """A value that something else also sets can now have that other value."""
        users = [*self.list_users(node)]
        for owner in [node, *users]:
            if any((target is owner or target is None) and overlap(name, path) for target, path in self.setters):
                raise Cold(f"{name} at {place} also changes in a state, a binding or an animation")
            anchors = {path.partition(".")[2] for path in owner.values if path.startswith("anchors.")}
            if any(needed <= anchors for needed in OWNERS.get(name, ())):
                raise Cold(f"the anchors set {name} at {place}")
        if any(overlap(name, other) for user in users for other in user.values):
            raise Cold(f"{name} at {place} can have another value where the component is used")
        if is_unit(node) and name.partition(".")[0] in self.keys:
            raise Cold(f"the code that makes the object at {place} can set {name}")
        # What an alias of the value sets.
        doc = self.docs[self.files[node]]
        for owner in doc.nodes if node.id else ():
            for alias, header in owner.declared.items():
                if "alias" in header:
                    target, path = read_alias(owner, alias)
                    if target == node.id and overlap(name, path):
                        rest = name[len(path):].lstrip(".")
                        self.refuse_conflict(owner, f"{alias}.{rest}" if rest else alias, place)
