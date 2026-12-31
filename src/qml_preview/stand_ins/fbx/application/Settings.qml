import QtQuick 2.15

QtObject {
    id: settings

    property bool isLoaded: false

    signal ready()

    // The Player can give the saved values after the first page exists. It then sends `ready`.
    property Timer load: Timer {
        interval: Number(settings.findArgument("--saved-after=") || 100)
        running: true
        onTriggered: settings.readSaved()
    }

    function findArgument(name) {
        var found = Qt.application.arguments.filter(function (argument) { return argument.indexOf(name) === 0; })[0];

        return found ? found.slice(name.length) : "";
    }

    function readSaved() {
        var values = JSON.parse(settings.findArgument("--saved=") || "{}");

        for (var name in values) settings[name] = values[name];
        settings.isLoaded = true;
        settings.ready();
    }
}
