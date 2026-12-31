import QtQuick 2.15
import QtQuick.Window 2.15
import Tasks 1.0

Window {
	id: app

	property alias draft: draft.text
	property int seconds: 0

	width: 960
	height: 540
	visible: true
	title: "Tasks"
	color: "#14161c"

	TaskModel { id: tasks }
	Session { id: session }

	Timer {
		interval: 1000
		running: true
		repeat: true
		onTriggered: app.seconds = session.seconds()
	}

	Column {
		x: 48
		y: 40
		width: parent.width - 96
		spacing: 20

		Text {
			text: "Tasks on Qt " + session.qtVersion
			color: "white"
			font.pixelSize: 40
		}

		Text {
			text: "Open for " + app.seconds + " s"
			color: "#9aa0ae"
			font.pixelSize: 20
		}

		Rectangle {
			width: parent.width
			height: 56
			radius: 12
			color: "#232733"

			TextInput {
				id: draft

				anchors.fill: parent
				anchors.margins: 16
				focus: true
				color: "white"
				font.pixelSize: 20

				onAccepted: {
					tasks.add(text);
					text = "";
				}
			}
		}

		ListView {
			id: list

			width: parent.width
			height: 280
			clip: true
			spacing: 8
			model: tasks

			delegate: TaskRow {
				width: list.width
				label: model.title
				isDone: model.isDone
				onClicked: tasks.toggle(index)
			}
		}
	}
}
