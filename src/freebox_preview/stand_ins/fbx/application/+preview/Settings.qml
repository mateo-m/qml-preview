import QtQuick 2.15

QtObject {
    id: settings

    signal ready()

    function listNames() {
        return Object.keys(settings).filter(function (name) {
            return name !== "objectName" && ["string", "number", "boolean"].indexOf(typeof settings[name]) !== -1;
        });
    }

    Component.onCompleted: {
        var saved = JSON.parse(previewStore.read());

        settings.listNames().forEach(function (name) {
            if (saved[name] !== undefined) settings[name] = saved[name];
            settings[name + "Changed"].connect(function () { previewStore.keep(name, settings[name]); });
        });
        Qt.callLater(settings.ready);
    }
}
