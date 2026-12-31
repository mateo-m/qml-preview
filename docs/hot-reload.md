# What happens on a save

A save does one of two things:

- **A hot update** changes the app that runs. Typed text, scroll positions, the focus, timers and open pages stay.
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
| A value or a binding of a property | Sets it in each object that comes from this line. |
| The code of a function or of a signal handler | Uses the new code from the next call. Bindings that call the function run again. |
| A component, in its own file or not | Changes each open instance. |
| A delegate | Changes each open row. If it must make the rows again, the view stays where it is. |
| An item that is new, or that you deleted | Adds it, or deletes it, at the correct place among the others. |
| An item in a way that Qt cannot change, such as a new property in it | Makes this item again, with all that is inside it. |
| A function in a JavaScript file | Uses the new function. The variables of a `.pragma library` file stay. |
| A picture that an `Image` shows | Reads it again. |

A page that is not open yet gets the changes when it opens.

## What needs a new start

| You change | Because |
| --- | --- |
| `Component.onCompleted`, a function that it calls, or JavaScript outside functions | This code ran already. |
| The imports of a file | They change what all the names in the file mean. |
| An item whose `id` other parts of the file use: deleted, or made again | The other parts hold the old item. |
| A property, a signal or the type of the root object of a file | Qt cannot add these to an object that lives, and other files use it. |
| A value that a `State`, a `Binding`, an animation or a user of the component can also set | The app can show the other value now. |
| `width` or `height` of a page in a `Loader` or `StackView` | These can set the size of the page. |
| A value that goes away, other than a size or an anchor | Qt does not tell the first value of a property. |
| A timer, a model, an animation or another object that is not an item: new or deleted | Qt cannot delete them alone. |
| A script of a `WorkerScript`, or an `async` function | The preview cannot reach their code. |
| A new or deleted file, a font, the state keeper, any other file | The whole app can depend on it. |
| An item that must be made again, and that contains typed text or a scrolled view | Only if you have a state keeper, which can put them back. |

In doubt, the preview also opens the app again. This includes QML that it cannot read, such as a syntax that is newer than the preview.

## How we checked it

A script made 221 random edits, one at a time, in two apps with 60 QML files and more, on Qt 5.15 and Qt 6.12. 141 of them were hot updates, and the others opened the app again. After each hot update, the script compared the place, the size, the color, the text and the picture of each visible item with those after a new start. There was no difference.

## Good to know

- A value whose line you change gets the new value, also if your app changed that value since the start.
- An item that is made again starts with its first values.
- A new handler does not run for a signal that is over.
- If a page that opens later cannot get its changes, the preview opens the app again at that time.
- Each object in the preview has one more property, and some have an `id` that you did not write. Your files stay as they are. You see the names, which start with `_q` and `_i`, only if your code lists the properties of an object.

## Speed

From the save to the new picture, the median of 12 saves on a busy desktop computer with Windows 11, Qt 5.15 and Qt 6.12:

| App | Hot update | New start |
| --- | --- | --- |
| `example`, 2 files | 67 to 88 ms | 98 to 144 ms |
| `example/tasks`, a program in C++ | 69 to 85 ms | 493 to 686 ms |
| An app with 62 QML files, a change in its file of 908 lines | 255 to 499 ms | 616 to 927 ms |

About 30 ms of each number is the wait for the end of the save, because an editor can write a file in parts. In the large app, the rest is the time to compile the changed file with all that it uses, and to compare it.

The additions of the preview make a call of a function 0.1 µs slower, and a signal handler 0.4 µs.
