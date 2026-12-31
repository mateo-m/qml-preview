# What happens on a save

A save does one of two things:

- **A hot update** changes the app that runs. Typed text, scroll positions, the focus, timers and open pages stay, except in an item that it must [make again](#what-an-update-can-lose).
- **A new start** opens the app again. A [state keeper](keep-your-place.md) then puts back what you want to keep.

The preview makes a hot update only when the result is the same as after a new start. If it is not sure, it opens the app again.

The title of the window shows `Hot update` or `Opened again`. The terminal also shows the time that it took, and the reason. For an app with a [`program`](cpp-apps.md), only the terminal shows it.

```text
14:02:11 hot update (34 ms)
14:02:40 opened again: Card.qml:3 declares other properties, signals or components (85 ms)
```

An error does neither. The open app stays, and the error card lies over it. The next correct save can be a hot update again.

<kbd>F5</kbd> opens the app again when you want it, but not in an app with a `program`.

## What is hot

| You change | The preview |
| --- | --- |
| A value or a binding of a property that a person sees: a color, a text, a size, a picture, an anchor | Sets it in each object that comes from this line. |
| The code of a function or of a signal handler | Uses the new code from the next call. Bindings that call the function run again. |
| A component, in its own file or not | Changes each open instance. |
| A delegate | Changes each open row. If it must make the rows again, the view stays where it is. |
| An item that is new, or that you deleted, if no other part uses its `id` | Adds it, or deletes it, at the correct place among the others. |
| An item in a way that Qt cannot change, such as a new property in it | Makes this item again, with all that is inside it. |
| A function in a JavaScript file | Uses the new function. The variables of a `.pragma library` file stay. |
| A picture that an `Image` shows | Reads it again. |

A page that is not open yet gets the changes when it opens.

An update first reads all its new values. If one of them has an error, such as an unknown name, nothing changes in the open app, and it opens again.

## What needs a new start

| You change | Because |
| --- | --- |
| `Component.onCompleted`, a handler that ran already, a function that they call, or JavaScript outside functions | This code ran already. |
| A value that such code read, or a value that can change one that it read | The code could do something else at a new start. |
| The imports of a file | They change what all the names in the file mean. |
| An item whose `id` other parts of the file use: deleted, or made again | The other parts hold the old item. In the entry file, an item with an `id` is never made again, because [a check](../README.md#test-an-app-from-a-script) can use that `id`. |
| An item that must be made again, with code that runs on its own, `focus`, a `target`, a `Binding` or a `State` in it | The code would run a second time, or the item would change others. |
| More than one of some equal neighbors, or their order | The preview cannot know which one has the state of which. |
| A handler that is new or gone, and other parameters of a function | Qt cannot connect it again in an object that lives. |
| A property, a signal or the type of the root object of a file | Qt cannot add these to an object that lives, and other files use it. |
| A value that a `State`, a `Binding`, an animation or a user of the component can also set | The app can show the other value now. |
| The size or the place of an item in a `Loader`, a `StackView`, a layout or another item that sets these | It can have the other value now. |
| A property that does more than to change what a person sees, such as `model`, `state` or `running` | Qt does more with it than to show it. |
| The `text` of an input | A person can have changed it. |
| A value that goes away, other than a size or an anchor | Qt does not tell the first value of a property. |
| A timer, a model, an animation or another object that is not an item: new or deleted | Only an item can come and go alone. |
| Anything, if code with `eval` or `with` ran on its own | The preview cannot see what this code used. |
| Code with `eval`, `arguments`, `this` or `await` | It can mean something else outside its place in the file. |
| A script of a `WorkerScript`, or an `async` function | The preview cannot reach their code. |
| A new or deleted file, a font, the state keeper, any other file | The whole app can depend on it. |
| An item that must be made again, and that contains typed text or a scrolled view | Only if you have a state keeper, which can put them back. |

In doubt, the preview also opens the app again. This includes QML that it cannot read, such as a syntax that is newer than the preview.

## Get more hot updates

The code that runs on its own decides how many saves are hot: `Component.onCompleted`, handlers such as `onWidthChanged`, and timers. A binding runs again when a value changes, and such code does not. The preview therefore records what this code read. If a change can reach one of these values, also through other bindings, the app opens again, and the terminal names the value:

```text
14:03:05 opened again: code that ran used width, which can change (110 ms)
```

A large app with much of this code opens again on nearly each save. Two things help:

- Use a binding in place of code that copies a value: `property int half: width / 2`, not `Component.onCompleted: half = width / 2`.
- Write a [state keeper](keep-your-place.md), and a new start costs less than a second and keeps your place.

## What an update can lose

If Qt cannot change an item, the update makes it again, with all that is inside it. That part then starts with its first values: typed text, the scroll position and timers in it are gone, and the rest of the app keeps its state. A new start would lose the state of the whole app.

With a state keeper, the app opens again when such a part has typed text, the focus, a scrolled view or a running timer, because the keeper can put these back.

State never moves to another item.

## How we checked it

A script made 438 random edits, one at a time, on Qt 5.15 and Qt 6.12. After each one, it compared all the properties of each item with those after a new start. There was no difference.

| App | Edits | Hot updates |
| --- | --- | --- |
| Small apps with startup code, handlers, ids, aliases, delegates, `Binding` and JavaScript files | 270 | 120 |
| An app with 95 QML files, and much code that runs on its own | 84 | 6 |
| An app with 62 QML files, and much code that runs on its own | 84 | 0 |

## Good to know

- A value whose line you change gets the new value, also if your app changed that value since the start.
- A new handler does not run for a signal that is over.
- If a page that opens later cannot get its changes, the preview opens the app again at that time.
- Each object in the preview has one more property, and some have an `id` that you did not write. Your files stay as they are. You see the names, which start with `_q` and `_i`, only if your code lists the properties of an object.

## Speed

From the save to the new picture, the median of 12 saves on a busy desktop computer with Windows 11, Qt 5.15 and Qt 6.12:

| App | Hot update | New start |
| --- | --- | --- |
| `example`, 2 files | 51 to 62 ms | 64 to 110 ms |
| `example/tasks`, a program in C++, Qt 5.15 | 54 ms | 469 ms |
| An app with 95 QML files, a change in a file of 513 lines, Qt 5.15 | 240 ms | 804 ms |

About 30 ms of each number is the wait for the end of the save, because an editor can write a file in parts. In the large app, the rest is the time to compile the changed file with all that it uses, and to compare it.
