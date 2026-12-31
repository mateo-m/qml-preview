import QtQuick 2.15
import fbx.application 1.0

Application {
    id: app

    property int count: 0
    property string page: "Home"

    Settings {
        id: saved

        property int best: 0
    }

    FocusScope {
        anchors.fill: parent
        focus: true

        Keys.onPressed: {
            if (event.key === Qt.Key_Up) app.count++;
            else if (event.key === Qt.Key_Down) app.count--;
            else if (event.key === Qt.Key_Menu) app.page = app.page === "Home" ? "About" : "Home";
            else if (event.key === Qt.Key_Return) saved.best = Math.max(saved.best, app.count);
            else if (event.key === Qt.Key_Escape || event.key === Qt.Key_Back) Qt.quit();
        }

        Column {
            anchors.centerIn: parent
            spacing: 24

            Title { text: app.page }
            Title { text: "Count " + app.count }
            Title { text: "Best " + saved.best }
        }
    }
}
