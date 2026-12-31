# Compared with the tools of Qt and Felgo

What each tool does, from its own documentation, read on 31 December 2026. "Not documented" means that its pages do not name the feature, not that it cannot exist.

- **Qt 6.12** is the hot reload that Qt 6.12 added to [`qmlpreview`](https://doc.qt.io/qt-6/qtqml-tooling-qmlpreview.html) and to the QML Preview of Qt Creator. The [blog post](https://www.qt.io/blog/hot-reload-in-qt-6.12) describes it.
- **Felgo** is [Felgo QML Hot Reload](https://felgo.com/qml-hot-reload), and its [documentation](https://felgo.com/doc/felgo-qml-hot-reload/). "Felgo Live" is the [older name](https://blog.felgo.com/updates/release-4-2-0-felgo-hot-reload-oauth2-android-14-qt-creator-update) of the same tool.

| | Qt 6.12 | Felgo | qml-preview |
| --- | --- | --- | --- |
| Versions of Qt | [Hot reload from 6.12](https://www.qt.io/blog/hot-reload-in-qt-6.12). Before, a full reload. | [Qt 5 and Qt 6](https://felgo.com/qml-hot-reload) | [Qt 5.15 and Qt 6](qt-versions.md) |
| Changed value, binding or function | Changed in the running app | Changed in the running app | Changed in the running app, when [the result is sure](hot-reload.md) |
| Added or removed item | The component keeps its root, and its other objects are new. If this fails, the component around it is made again. | Changed in the running app, also new properties and signals | An item: added or removed in the running app. A new property or signal: the item is made again, or a new start for the root of a file. |
| When a hot change is impossible | The app restarts, and gets the recorded input again | [Full reload](https://felgo.com/doc/felgo-qml-hot-reload/) | A new start, and the reason in the terminal |
| Place in the app after a full reload | Recorded input is replayed | Not documented | Your [state keeper](keep-your-place.md) puts it back |
| Error in a save | In the output of the tool | [On the screen, over the last good version](https://felgo.com/qml-hot-reload) | On the screen, over the last good version, with file, line and code |
| Your own C++ types | Yes. The app must be built with `QT_QML_DEBUG`. | Yes. You add their module [to your `main.cpp`](https://felgo.com/doc/felgo-qml-hot-reload/). | [Yes](cpp-apps.md). The program must be built with `QT_QML_DEBUG`. |
| Phones and other devices | Android and Boot to Qt, [through Qt Creator](https://doc.qt.io/qtcreator/creator-live-preview-devices.html) | All the platforms of Qt | No |
| Several devices at once | Not documented | [Any number](https://felgo.com/qml-hot-reload) | No |
| Log | In the output of the tool | [One log window for each device](https://felgo.com/doc/felgo-qml-hot-reload/) | In the terminal |
| Runs your bundler | No | Not documented | [Yes](build-command.md) |
| License | [LGPL and GPL, or commercial](https://doc.qt.io/qt-6/licensing.html) | Closed source, [paid for each developer](https://felgo.com/qml-hot-reload) | See the README |

## Limits that they document

Qt 6.12:

- A changed base type in C++, or a value that becomes a binding, makes the component again. Items that your code created can then go away.
- It needs [one QML engine, and QML files that come from `qt_add_qml_module`](https://www.qt.io/blog/introducing-the-qml-live-preview-mcp-tool-for-agentic-development-of-embedded-devices).
- A new QML file in the resources of an app needs a build.

Felgo:

- C++ needs a build.
- The device and the computer must be on the same local network.
- If your app loads its pages with their `Reloader`, a change in the main file has no effect.

## Where Felgo is stronger

It shows your app on phones, on other devices and on many of them at once. It also changes more in the running app: a new property or signal on the root of a file needs a new start here. It is a product with support.

## What we left out

| Feature | Why |
| --- | --- |
| Another device on the network | The debugger of Qt has no password, thus an open port would give your device to the network. |
| Several window sizes at once | You can change the size of the window, and a hot update keeps it. |
| A log window | The terminal has the log. |
| Click an item to open its line | The error card has the file and the line, and a search for the text on the screen finds the rest. |
| Switches for the density, the language and the theme | Each app has its own way to set these. |
| Recorded input after a new start | Input that is played again does not know about answers from a server. The state keeper does. |

## What does not exist

We looked for these in the pages above, because other toolkits have them. Neither Qt nor Felgo documents one: click an item to open its line in the editor, switch the density, the theme or the language of the preview.

## How this package was made

It uses the documented behavior of Qt, and no code of Qt or Felgo.
