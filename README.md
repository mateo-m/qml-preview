# vif

A dev tool for QML apps, with live preview and hot reload. It works with Qt 5.15 and Qt 6.

**Inspired by [Vite](https://vite.dev).** Vite shows each change in the open web page while you edit its code, and vif does the same for QML apps. The name is a nod to it too: *vite* is French for "quickly", and *vif* for "lively". vif is a separate project, with no code from Vite and no ties to its team.

You change a QML file and save it. The app that is open changes at once, and keeps its state.

![A timer runs in the preview. Each save in the editor changes its card, and the time goes on. A save with a missing brace shows an error card over the app](docs/hot-reload.webp)

- **It changes the open app.** The typed text, the scroll positions, the focus and the timers stay. If it must make an item again, only that item starts from the beginning. When a change needs a new start, the terminal tells why.
- **It keeps your place.** With one small file that you write, a new start opens the same page again.
- **It shows errors over the last good version.** The card has the message, the file, the line and the code.
- **It runs apps with C++ types.** Name the program of your app, and it gets the new QML files.
- **It runs your bundler.** The build command stays open between two saves, so the next build is fast.
- **It stays out of your release.** The preview reads your files and adds nothing to them.

Install it with [uv](https://docs.astral.sh/uv/), then open your app:

```sh
uv tool install "vif[qt5] @ https://github.com/mateo-m/vif/releases/download/v0.1.0/vif-0.1.0-py3-none-any.whl"
vif dev path/to/app
```

## Documentation

<!-- code: none -->

Start with [Getting started](https://github.com/mateo-m/vif/wiki/Getting-started). The rest is in the [wiki](https://github.com/mateo-m/vif/wiki): [the configuration](https://github.com/mateo-m/vif/wiki/Configuration), [hot updates](https://github.com/mateo-m/vif/wiki/Hot-updates), [apps with C++ types](https://github.com/mateo-m/vif/wiki/Apps-with-Cpp-types), [tests from a script](https://github.com/mateo-m/vif/wiki/Testing), and [the limits](https://github.com/mateo-m/vif/wiki/Limits).

For apps on phones and other devices, look at [Felgo QML Hot Reload](https://felgo.com/qml-hot-reload) first. It changes any number of devices at once, on all the platforms of Qt, and this package shows one app on one computer. The wiki [compares both, and Qt 6.12](https://github.com/mateo-m/vif/wiki/Compared).

## License

[MIT](LICENSE). The preview installs Qt from other packages, which keep their own licenses: [PyQt5](https://www.riverbankcomputing.com/software/pyqt/) has the GPL v3 for Qt 5.15, and [PySide6](https://doc.qt.io/qtforpython-6/) has the LGPL v3 for Qt 6.
