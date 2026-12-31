import QtQuick 2.15

// Keeps the open page and the count over a reload.
Item {
    id: keeper

    property var app

    signal restored()

    function read() { return JSON.stringify({ page: app.page, count: app.count }); }

    function restore(text) {
        var state = JSON.parse(text);

        app.page = state.page;
        app.count = state.count;
        keeper.restored();
    }
}
