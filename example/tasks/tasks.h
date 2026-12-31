#pragma once

#include <QAbstractListModel>
#include <QElapsedTimer>
#include <qqml.h>

struct Task {
	QString title;
	bool isDone = false;
};

class TaskModel : public QAbstractListModel {
	Q_OBJECT
	QML_ELEMENT

public:
	enum Role { Title = Qt::UserRole, IsDone };

	using QAbstractListModel::QAbstractListModel;

	int rowCount(const QModelIndex &parent = {}) const override { return parent.isValid() ? 0 : m_tasks.size(); }

	QVariant data(const QModelIndex &index, int role) const override
	{
		const Task &task = m_tasks.at(index.row());
		return role == Title ? QVariant(task.title) : role == IsDone ? QVariant(task.isDone) : QVariant();
	}

	QHash<int, QByteArray> roleNames() const override { return {{Title, "title"}, {IsDone, "isDone"}}; }

	Q_INVOKABLE void add(const QString &title)
	{
		beginInsertRows({}, m_tasks.size(), m_tasks.size());
		m_tasks.append({title});
		endInsertRows();
	}

	Q_INVOKABLE void toggle(int row)
	{
		m_tasks[row].isDone = !m_tasks[row].isDone;
		emit dataChanged(index(row), index(row), {IsDone});
	}

private:
	QList<Task> m_tasks = {{"Write the model", true}, {"Look at it", false}};
};

class Session : public QObject {
	Q_OBJECT
	QML_ELEMENT
	Q_PROPERTY(QString qtVersion READ qtVersion CONSTANT)

public:
	explicit Session(QObject *parent = nullptr) : QObject(parent) { m_since.start(); }

	QString qtVersion() const { return qVersion(); }

	Q_INVOKABLE int seconds() const { return int(m_since.elapsed() / 1000); }

private:
	QElapsedTimer m_since;
};
