cmake_minimum_required(VERSION 3.21)
project(Tasks LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)

find_package(QT NAMES Qt6 Qt5 REQUIRED COMPONENTS Quick)
find_package(Qt${QT_VERSION_MAJOR} REQUIRED COMPONENTS Quick)

if(QT_VERSION_MAJOR EQUAL 6)
	qt_policy(SET QTP0001 NEW)
	qt_add_executable(tasks main.cpp)
	qt_add_qml_module(tasks URI Tasks VERSION 1.0 SOURCES tasks.h QML_FILES qml/Main.qml qml/TaskRow.qml)
else()
	add_executable(tasks main.cpp tasks.h tasks.qrc)
endif()

target_link_libraries(tasks PRIVATE Qt${QT_VERSION_MAJOR}::Quick)
# The live preview talks to the QML debugger of Qt. A release must not have it.
target_compile_definitions(tasks PRIVATE $<$<CONFIG:Debug>:QT_QML_DEBUG>)
