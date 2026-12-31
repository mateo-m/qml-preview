import QtQml 2.15

// A binding that calls a function of a script reads this, thus it runs again when that function changes.
QtObject { property int count: 0 }
