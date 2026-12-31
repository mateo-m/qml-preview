import QtQuick 2.15

Rectangle {
	id: row

	property string label: ""
	property bool isDone: false

	signal clicked()

	height: 52
	radius: 12
	color: "#1c202a"

	Text {
		x: 16
		anchors.verticalCenter: parent.verticalCenter
		text: (row.isDone ? "✓  " : "○  ") + row.label
		color: row.isDone ? "#7bd88f" : "white"
		font.pixelSize: 20
	}

	MouseArea {
		anchors.fill: parent
		onClicked: row.clicked()
	}
}
