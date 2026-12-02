"""Persistencia en SQLite."""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from tasks import Task


def get_default_db() -> Path:
    """Resuelve la ruta por defecto de la base SQLite.

    Prioridad:
    1. Variable de entorno ``TASK_CLI_DB`` (si no está vacía).
    2. ``${XDG_DATA_HOME:-~/.local/share}/task-cli/tasks.db``.
    """
    env_db = os.environ.get("TASK_CLI_DB", "").strip()
    if env_db:
        return Path(env_db).expanduser()

    xdg_data_home = os.environ.get("XDG_DATA_HOME", "").strip()
    base_dir = (
        Path(xdg_data_home).expanduser() if xdg_data_home else Path.home() / ".local" / "share"
    )
    return base_dir / "task-cli" / "tasks.db"


DEFAULT_DB = get_default_db()

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    done       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL,
    priority   TEXT    NOT NULL DEFAULT 'normal',
    tags       TEXT    NOT NULL DEFAULT '',
    due_date   TEXT
);
"""


def _resolve_path(path: Path | None) -> Path:
    return path if path is not None else get_default_db()


@contextmanager
def open_db(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Abre la base, garantiza el directorio/esquema, hace commit y cierra al salir."""
    resolved_path = _resolve_path(path)
    try:
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(resolved_path)
    except (OSError, sqlite3.Error) as exc:
        raise ValueError(f"No se pudo abrir la base {resolved_path}: {exc}") from exc

    conn.row_factory = sqlite3.Row
    try:
        conn.execute(SCHEMA)
        yield conn
        conn.commit()
    except sqlite3.DatabaseError as exc:
        conn.rollback()
        raise ValueError(f"Error de base de datos en {resolved_path}: {exc}") from exc
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def load_tasks(path: Path | None = None) -> list[Task]:
    resolved_path = _resolve_path(path)
    if not resolved_path.exists():
        return []
    with open_db(resolved_path) as conn:
        rows = conn.execute("SELECT * FROM tasks ORDER BY id").fetchall()
    return [task_from_row(row) for row in rows]


def get_task_db(task_id: int, path: Path | None = None) -> Task:
    """Carga una tarea puntual por ID o lanza LookupError si no existe."""
    resolved_path = _resolve_path(path)
    if not resolved_path.exists():
        raise LookupError(f"No existe la tarea #{task_id}.")
    with open_db(resolved_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise LookupError(f"No existe la tarea #{task_id}.")
    return task_from_row(row)


def add_task_db(task: Task, path: Path | None = None) -> Task:
    """Inserta una tarea usando AUTOINCREMENT y devuelve la instancia con su ID real."""
    with open_db(path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO tasks (title, done, created_at, priority, tags, due_date)
            VALUES (:title, :done, :created_at, :priority, :tags, :due_date)
            """,
            row_from_task(task),
        )
        assert cursor.lastrowid is not None
        new_id = int(cursor.lastrowid)
    return Task(
        id=new_id,
        title=task.title,
        done=task.done,
        created_at=task.created_at,
        priority=task.priority,
        tags=list(task.tags),
        due_date=task.due_date,
    )


def update_task_db(task: Task, path: Path | None = None) -> Task:
    """Actualiza una tarea puntual por ID sin reescribir la tabla."""
    resolved_path = _resolve_path(path)
    if not resolved_path.exists():
        raise LookupError(f"No existe la tarea #{task.id}.")
    with open_db(resolved_path) as conn:
        cursor = conn.execute(
            """
            UPDATE tasks
            SET title = :title,
                done = :done,
                created_at = :created_at,
                priority = :priority,
                tags = :tags,
                due_date = :due_date
            WHERE id = :id
            """,
            row_from_task(task),
        )
        if cursor.rowcount == 0:
            raise LookupError(f"No existe la tarea #{task.id}.")
    return task


def delete_task_db(task_id: int, path: Path | None = None) -> Task:
    """Elimina una tarea puntual por ID y devuelve la tarea eliminada."""
    resolved_path = _resolve_path(path)
    if not resolved_path.exists():
        raise LookupError(f"No existe la tarea #{task_id}.")
    with open_db(resolved_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise LookupError(f"No existe la tarea #{task_id}.")
        task = task_from_row(row)
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return task


def save_tasks(tasks: list[Task], path: Path | None = None) -> None:
    """Sincroniza la tabla con la lista recibida de forma incremental (UPSERT + DELETE puntual)."""
    target_ids = {task.id for task in tasks}
    with open_db(path) as conn:
        existing_ids = {int(row["id"]) for row in conn.execute("SELECT id FROM tasks").fetchall()}
        removed_ids = existing_ids - target_ids
        if removed_ids:
            conn.executemany(
                "DELETE FROM tasks WHERE id = ?",
                [(task_id,) for task_id in removed_ids],
            )
        if tasks:
            conn.executemany(
                """
                INSERT INTO tasks (id, title, done, created_at, priority, tags, due_date)
                VALUES (:id, :title, :done, :created_at, :priority, :tags, :due_date)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    done = excluded.done,
                    created_at = excluded.created_at,
                    priority = excluded.priority,
                    tags = excluded.tags,
                    due_date = excluded.due_date
                """,
                [row_from_task(task) for task in tasks],
            )


def import_json(
    json_path: Path,
    db_path: Path | None = None,
    *,
    replace: bool = False,
) -> int:
    """Importa tareas desde un tasks.json a la base SQLite.

    Por defecto hace merge (añade las tareas sin borrar las existentes).
    Con ``replace=True`` reemplaza el contenido existente de la base.
    Devuelve cuántas tareas importó.
    """
    if not json_path.exists():
        raise ValueError(f"No existe el archivo {json_path}.")
    if not json_path.is_file():
        raise ValueError(f"La ruta {json_path} no es un archivo regular.")

    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"No se pudo leer {json_path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"El archivo {json_path} no contiene JSON válido.") from exc

    if not isinstance(raw, list):
        raise ValueError(f"El archivo {json_path} debe contener una lista de tareas.")

    tasks = [Task.from_dict(item) for item in raw]
    if replace:
        ids = [task.id for task in tasks]
        if len(set(ids)) != len(ids):
            raise ValueError(f"El archivo {json_path} contiene IDs duplicados.")
        save_tasks(tasks, db_path)
    else:
        with open_db(db_path) as conn:
            conn.executemany(
                """
                INSERT INTO tasks (title, done, created_at, priority, tags, due_date)
                VALUES (:title, :done, :created_at, :priority, :tags, :due_date)
                """,
                [row_from_task(task) for task in tasks],
            )
    return len(tasks)


def row_from_task(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "title": task.title,
        "done": int(task.done),
        "created_at": task.created_at,
        "priority": task.priority,
        "tags": ",".join(task.tags),
        "due_date": task.due_date,
    }


def task_from_row(row: sqlite3.Row) -> Task:
    return Task(
        id=row["id"],
        title=row["title"],
        done=bool(row["done"]),
        created_at=row["created_at"],
        priority=row["priority"],
        tags=[tag for tag in (row["tags"] or "").split(",") if tag],
        due_date=row["due_date"],
    )
