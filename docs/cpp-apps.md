# Apps with C++ types

An app can take its C++ types from a module, or from its own program. The preview supports both, on Qt 5.15 and on Qt 6.

## A module that is a plugin

Name the folder that contains the module in `imports` of [preview.json](config.md):

```json
{
	"qt": 6,
	"entry": "main.qml",
	"folders": ["qml"],
	"imports": ["build/imports"]
}
```

`import Tasks 1.0` then finds `build/imports/Tasks/qmldir` and its plugin. This is also the way to a module that contains only QML.

The preview loads the plugin in its own process. Build it for the same version of Qt, and on Windows with Microsoft Visual C++, because the Python packages of Qt come from that compiler. For a plugin from MinGW, use the program of your app, as below.

The preview does not follow the files in `imports`. After you build the module again, close the preview and open it again.

## Types in the program of the app

If your app calls `qmlRegisterType`, or has `QML_ELEMENT` types in its executable, name that program in `program`:

```json
{
	"qt": 6,
	"entry": "Main.qml",
	"folders": ["qml"],
	"program": ["build/tasks"]
}
```

The first word is a path that starts at the folder of `preview.json`, or a program on the `PATH`. The words after it are the arguments. The `.exe` of Windows is not necessary. The program brings its own Qt, which can be another version than the one in `qt`.

The program needs the QML debugger of Qt, only in the build that you use during development:

```cmake
target_compile_definitions(tasks PRIVATE $<$<CONFIG:Debug>:QT_QML_DEBUG>)
```

It must also give its arguments to Qt, as `QGuiApplication app(argc, argv)` does.

The preview starts the program, and answers when it asks for its QML files. The files inside the program do not change, thus you do not build after an edit in QML, also not for a new file. After you change the C++, close the preview, build, and open the preview again. On Windows, the linker cannot replace a program that runs.

`entry` and `folders` must give the layout that the program has. For a program that opens `qrc:/qml/Main.qml`, the folder with `Main.qml` is in `folders`, and `entry` is `Main.qml`.

[`example/tasks`](../example/tasks) is a complete program with a list model, for both versions of Qt.

## What happens on a save

The open program compiles the new files. If one has an error, the app stays open, and the error card lies over it.

Many changes are then [hot updates](hot-reload.md): the program goes on, with all its C++ objects and what they contain. For the others:

1. The preview reads the state with the [state keeper](keep-your-place.md), and starts the program again with the new files.
2. The window goes to its old place, and the keeper puts the state back.

If the program stops with an error, the card shows its last lines. Save a file to start it again.

## Differences

| | An app without `program` | With `program` |
| --- | --- | --- |
| New start | A new copy of the app in the same window | A new start of the program, thus the C++ objects also start again |
| Keys | <kbd>F2</kbd> is Menu, <kbd>F5</kbd> opens the app again, <kbd>F11</kbd> is full screen | The keys of your app only. <kbd>Esc</kbd> hides the error card in both. |
| Last picture during a new start | Stays until the keeper is ready | No |
| `Settings` | Goes to a file of the preview | Goes where the program puts it |
| `video` and the `fbx` stand-ins | Work | Not there. The program has its own modules. |
| `press` in [a check](../README.md#test-an-app-from-a-script) | Works | Needs the `QtTest` QML module, which each Qt installation for development has |
| `page` in a check | The root item | A number. Use `evaluate` to read the app. |

## Limits

- The preview does not see what your C++ code reads. If you change an object with an `objectName`, or delete one, the program starts again, because C++ can find that object. Other C++ code that keeps a value of QML from the start can have an old one after a hot update.
- The program must make the root object within 30 seconds after its start. If it does not, the card says so, and the next save starts it again.
- The program must have one QML engine.
- The program can forget its compiled files: on Qt 5.15 one time after the start, and on both versions after an error in a save of more than one file. A page that opens later then has its own copy of the variables in a `.pragma library` script.
- The preview talks to the program over a local socket that only your user account can open. The debugger can run any JavaScript in the app, thus never put `QT_QML_DEBUG` in a release.
