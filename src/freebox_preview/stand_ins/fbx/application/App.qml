pragma Singleton
import QtQuick 2.15

QtObject {
    property string link
    property string mime

    function urlOpen(url, type) {
        link = url;
        mime = type;
    }
}
