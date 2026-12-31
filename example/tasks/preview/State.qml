import QtQuick 2.15

Item {
	id: keeper

	property var app

	signal restored()

	function read() { return JSON.stringify({ draft: app.draft }); }

	function restore(text) {
		app.draft = JSON.parse(text).draft;
		keeper.restored();
	}
}
