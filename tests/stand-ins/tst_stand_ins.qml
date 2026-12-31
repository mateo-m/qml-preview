import QtQuick 2.15
import QtQuick.Window 2.15
import QtTest 1.15
import fbx.application 1.0
import fbx.system 1.0

TestCase {
    name: "StandIns"

    Component {
        id: launcher

        Application {
            id: window

            property int answers: 0
            property alias saved: saved

            Settings {
                id: saved

                property string token: "none"

                onReady: window.answers++
            }
        }
    }

    function test_application_is_a_window_that_shows() {
        var app = createTemporaryObject(launcher, null);

        verify(app.contentItem);
        compare(app.width, 1280);
        compare(app.height, 720);
        verify(app.visible);
    }

    function test_settings_are_ready_after_the_first_page() {
        var app = createTemporaryObject(launcher, null);

        compare(app.answers, 0);
        verify(!app.saved.isLoaded);
        tryCompare(app, "answers", 1);
        verify(app.saved.isLoaded);
        compare(app.saved.token, "none");
    }

    function test_device() {
        compare(Device.model, "fbx6hd");
        compare(Device.is4k, false);
        compare(Device.hdrModes, 0);
    }

    function test_app_keeps_the_opened_link() {
        App.urlOpen("https://example.com/a.mp4", "video/mp4");
        compare(App.link, "https://example.com/a.mp4");
        compare(App.mime, "video/mp4");
    }
}
