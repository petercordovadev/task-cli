"""Tests de persistencia en SQLite, siempre contra una base temporal."""

import pytest

from storage import (
    add_task_db,
    delete_task_db,
    get_default_db,
    get_task_db,
    import_json,
    load_tasks,
    open_db,
    save_tasks,
    update_task_db,
)
from tasks import Task


def test_load_from_empty_database_returns_empty_list(tmp_path):
    assert load_tasks(tmp_path / "tasks.db") == []


def test_open_db_creates_the_table(tmp_path):
    path = tmp_path / "tasks.db"

    with open_db(path) as conn:
        names = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master")}

    assert "tasks" in names


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "tasks.db"
    tasks = [
        Task(
            id=1,
            title="Comprar pan",
            done=True,
            created_at="2026-10-19T07:11:16",
            priority="high",
            tags=["casa", "compras"],
            due_date="2026-11-01",
        )
    ]

    save_tasks(tasks, path)

    assert load_tasks(path) == tasks


def test_save_replaces_previous_content(tmp_path):
    path = tmp_path / "tasks.db"
    save_tasks([Task(id=1, title="Vieja")], path)

    save_tasks([Task(id=1, title="Nueva")], path)

    assert [task.title for task in load_tasks(path)] == ["Nueva"]


def test_save_keeps_accents_and_tags(tmp_path):
    path = tmp_path / "tasks.db"

    save_tasks([Task(id=1, title="Programación", tags=["ñandú", "casa"])], path)

    task = load_tasks(path)[0]
    assert task.title == "Programación"
    assert task.tags == ["ñandú", "casa"]


def test_load_invalid_row_raises_value_error(tmp_path):
    path = tmp_path / "tasks.db"
    with open_db(path) as conn:
        conn.execute(
            """
            INSERT INTO tasks (id, title, done, created_at, priority, tags, due_date)
            VALUES (1, 'Rota', 0, '2026-10-19T00:00:00', 'urgent', '', NULL)
            """
        )

    with pytest.raises(ValueError, match="Prioridad inválida"):
        load_tasks(path)


def test_open_db_on_a_file_that_is_not_a_database_raises(tmp_path):
    path = tmp_path / "no-es-una-base.db"
    path.write_text("hola", encoding="utf-8")

    with pytest.raises(ValueError, match="Error de base de datos"):
        load_tasks(path)


def test_import_json_migrates_old_tasks(tmp_path):
    json_path = tmp_path / "tasks.json"
    json_path.write_text(
        '[{"id": 1, "title": "Vieja", "done": false, '
        '"created_at": "2026-10-19T07:11:16", "priority": "high", '
        '"tags": ["casa"], "due_date": null}]',
        encoding="utf-8",
    )
    db_path = tmp_path / "tasks.db"

    count = import_json(json_path, db_path)

    assert count == 1
    (imported,) = load_tasks(db_path)
    assert imported.title == "Vieja"
    assert imported.priority == "high"
    assert imported.tags == ["casa"]


def test_import_json_missing_file_raises(tmp_path):
    with pytest.raises(ValueError, match="No existe"):
        import_json(tmp_path / "no-existe.json", tmp_path / "tasks.db")


def test_import_json_corrupt_file_raises(tmp_path):
    json_path = tmp_path / "tasks.json"
    json_path.write_text("{no soy json", encoding="utf-8")

    with pytest.raises(ValueError, match="JSON válido"):
        import_json(json_path, tmp_path / "tasks.db")


def test_default_db_uses_xdg_data_home_and_task_cli_db_override(tmp_path, monkeypatch):
    monkeypatch.delenv("TASK_CLI_DB", raising=False)
    xdg_dir = tmp_path / "xdg-data"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg_dir))

    assert get_default_db() == xdg_dir / "task-cli" / "tasks.db"

    custom_db = tmp_path / "custom" / "mis-tareas.db"
    monkeypatch.setenv("TASK_CLI_DB", str(custom_db))

    assert get_default_db() == custom_db


def test_default_db_falls_back_to_local_share_when_xdg_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("TASK_CLI_DB", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))

    assert get_default_db() == tmp_path / ".local" / "share" / "task-cli" / "tasks.db"


def test_open_db_creates_parent_directories_only_on_write(tmp_path):
    db_path = tmp_path / "anidada" / "sub" / "tasks.db"

    assert load_tasks(db_path) == []
    assert not db_path.parent.exists()

    created = add_task_db(Task(id=0, title="Crear directorio"), db_path)

    assert created.id == 1
    assert db_path.exists()


def test_open_db_raises_when_parent_is_not_a_directory(tmp_path):
    not_a_dir = tmp_path / "archivo.txt"
    not_a_dir.write_text("hola", encoding="utf-8")

    with pytest.raises(ValueError, match="No se pudo abrir la base"):
        add_task_db(Task(id=0, title="Fallar"), not_a_dir / "tasks.db")


def test_crud_autoincrement_does_not_recycle_deleted_ids(tmp_path):
    db_path = tmp_path / "tasks.db"

    first = add_task_db(Task(id=0, title="Primera"), db_path)
    second = add_task_db(Task(id=0, title="Segunda"), db_path)
    assert (first.id, second.id) == (1, 2)

    second.title = "Segunda editada"
    second.done = True
    update_task_db(second, db_path)
    assert get_task_db(2, db_path).title == "Segunda editada"
    assert get_task_db(2, db_path).done is True

    removed = delete_task_db(2, db_path)
    assert removed.id == 2
    assert removed.title == "Segunda editada"

    third = add_task_db(Task(id=0, title="Tercera"), db_path)
    assert third.id == 3
    assert [task.id for task in load_tasks(db_path)] == [1, 3]


def test_crud_missing_task_raises_lookup_error(tmp_path):
    db_path = tmp_path / "tasks.db"

    with pytest.raises(LookupError, match="#99"):
        get_task_db(99, db_path)
    with pytest.raises(LookupError, match="#99"):
        update_task_db(Task(id=99, title="Fantasma"), db_path)
    with pytest.raises(LookupError, match="#99"):
        delete_task_db(99, db_path)
    assert not db_path.exists()


def test_import_json_merges_by_default_without_deleting_existing_tasks(tmp_path):
    db_path = tmp_path / "tasks.db"
    add_task_db(Task(id=0, title="Existente"), db_path)

    json_path = tmp_path / "tasks.json"
    json_path.write_text(
        '[{"id": 1, "title": "Importada 1", "done": false, "created_at": "2026-10-19T07:11:16"},'
        ' {"id": 2, "title": "Importada 2", "done": true, "created_at": "2026-10-19T08:00:00"}]',
        encoding="utf-8",
    )

    count = import_json(json_path, db_path)
    tasks = load_tasks(db_path)

    assert count == 2
    assert [task.title for task in tasks] == ["Existente", "Importada 1", "Importada 2"]
    assert [task.id for task in tasks] == [1, 2, 3]


def test_import_json_replace_overwrites_existing_tasks(tmp_path):
    db_path = tmp_path / "tasks.db"
    add_task_db(Task(id=0, title="Existente"), db_path)

    json_path = tmp_path / "tasks.json"
    json_path.write_text(
        '[{"id": 10, "title": "Reemplazo", "done": false, "created_at": "2026-10-19T07:11:16"}]',
        encoding="utf-8",
    )

    count = import_json(json_path, db_path, replace=True)
    tasks = load_tasks(db_path)

    assert count == 1
    assert [(task.id, task.title) for task in tasks] == [(10, "Reemplazo")]


def test_import_json_replace_rejects_duplicate_ids_without_wiping_db(tmp_path):
    db_path = tmp_path / "tasks.db"
    add_task_db(Task(id=0, title="Existente"), db_path)

    json_path = tmp_path / "dups.json"
    json_path.write_text(
        '[{"id": 1, "title": "A"}, {"id": 1, "title": "B"}]',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="IDs duplicados"):
        import_json(json_path, db_path, replace=True)

    assert [task.title for task in load_tasks(db_path)] == ["Existente"]
