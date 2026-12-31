import QtQuick 2.15
import fbx.application 1.0

Application {
    readonly property real start: Date.now()

    Settings {
        property string token

        onReady: {
            console.info(token + " " + (Date.now() - start >= 300 ? "late" : "early"));
            Qt.exit(0);
        }
    }
}
