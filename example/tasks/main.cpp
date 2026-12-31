#include <QGuiApplication>
#include <QQmlApplicationEngine>

#include "tasks.h"

int main(int argc, char *argv[])
{
	QGuiApplication app(argc, argv);
	QQmlApplicationEngine engine;

#if QT_VERSION_MAJOR == 6
	engine.loadFromModule("Tasks", "Main");
#else
	qmlRegisterType<TaskModel>("Tasks", 1, 0, "TaskModel");
	qmlRegisterType<Session>("Tasks", 1, 0, "Session");
	engine.load(QUrl("qrc:/qml/Main.qml"));
#endif

	return engine.rootObjects().isEmpty() ? 1 : app.exec();
}
