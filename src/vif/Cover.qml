import QtQuick 2.15

// Lies over the app: its last picture while a new version takes its place, and the error of a version that cannot.
Item {
    id: cover

    property var problem
    // The number of the last picture, or 0 when the app can show again.
    property int held: 0
    readonly property bool isBroken: !!problem
    readonly property bool hasPicture: picture.source != ""
    readonly property bool isOnWindows: Qt.platform.os === "windows"
    readonly property string plainFace: isOnWindows ? "Segoe UI" : Qt.application.font.family
    readonly property string codeFace: isOnWindows ? "Consolas" : "monospace"

    anchors.fill: parent
    z: 1000

    onHeldChanged: {
        if (held) {
            leave.stop();
            picture.source = "image://last/" + held;
            picture.opacity = 1;
        } else if (picture.opacity === 1) {
            leave.start();
        }
    }

    Image {
        id: picture

        anchors.fill: parent
        cache: false
        visible: opacity > 0
        opacity: 0
    }

    OpacityAnimator {
        id: leave

        target: picture
        from: 1
        to: 0
        duration: 140
        onFinished: picture.source = ""
    }

    Rectangle {
        anchors.fill: parent
        visible: cover.isBroken
        color: "#b3101014"

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 1080)
            height: Math.min(parent.height - 48, words.height + 56)
            radius: 20
            color: "#1c1c22"
            clip: true

            Column {
                id: words

                x: 32
                y: 28
                width: parent.width - 64
                spacing: 14

                Text {
                    width: parent.width
                    text: "Update failed"
                    color: "#ff8a80"
                    font.family: cover.plainFace
                    font.pixelSize: 22
                    font.weight: Font.DemiBold
                }

                Text {
                    width: parent.width
                    visible: text !== ""
                    text: cover.problem ? cover.problem.place : ""
                    textFormat: Text.PlainText
                    color: "#9fc3ff"
                    elide: Text.ElideLeft
                    font.family: cover.codeFace
                    font.pixelSize: 16
                }

                Text {
                    width: parent.width
                    text: cover.problem ? cover.problem.message : ""
                    textFormat: Text.PlainText
                    color: "#f4f4f6"
                    wrapMode: Text.Wrap
                    maximumLineCount: 10
                    elide: Text.ElideRight
                    font.family: cover.codeFace
                    font.pixelSize: 17
                }

                Rectangle {
                    width: parent.width
                    height: code.count * 24 + 24
                    visible: code.count > 0
                    radius: 12
                    color: "#111115"
                    clip: true

                    Column {
                        y: 12
                        width: parent.width

                        Repeater {
                            id: code

                            model: cover.problem ? cover.problem.code : []

                            Rectangle {
                                width: parent.width
                                height: 24
                                color: modelData.isWrong ? "#4a2326" : "transparent"

                                Text {
                                    x: 16
                                    width: 48
                                    text: modelData.line
                                    horizontalAlignment: Text.AlignRight
                                    color: modelData.isWrong ? "#ff8a80" : "#73737c"
                                    font: line.font
                                }

                                Text {
                                    id: line

                                    x: 84
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - x - 16
                                    text: modelData.text
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    color: modelData.isWrong ? "#ffffff" : "#b9b9c2"
                                    font.family: cover.codeFace
                                    font.pixelSize: 16
                                }
                            }
                        }
                    }
                }

                Text {
                    text: "Esc to hide"
                    color: "#8e8e98"
                    font.family: cover.plainFace
                    font.pixelSize: 15
                }
            }
        }
    }
}
