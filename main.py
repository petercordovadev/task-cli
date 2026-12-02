"""Punto de entrada de task-cli: interpreta argumentos y muestra resultados."""

import argparse
import sys
from pathlib import Path

from storage import (
    add_task_db,
    delete_task_db,
    get_default_db,
    get_task_db,
    import_json,
    load_tasks,
    update_task_db,
)
from tasks import (
    PRIORITIES,
    Task,
    build_task,
    complete_task,
    edit_task,
    filter_tasks,
    format_task,
    is_overdue,
)


def colorize(text: str, code: str) -> str:
    """Aplica color ANSI solo si la salida va a una terminal real."""
    if not sys.stdout.isatty():
        return text
    return f"\033[{code}m{text}\033[0m"


def print_tasks(tasks: list[Task]) -> None:
    for task in tasks:
        line = format_task(task)
        if task.done:
            print(colorize(line, "32"))  # verde
        elif is_overdue(task):
            print(colorize(line, "31"))  # rojo
        else:
            print(line)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="task-cli",
        description="Gestor de tareas simple, con persistencia en SQLite.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        metavar="RUTA",
        help=(
            "Base SQLite donde guardar las tareas "
            "(por defecto: TASK_CLI_DB o ~/.local/share/task-cli/tasks.db)."
        ),
    )

    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMANDO")

    add_parser = subparsers.add_parser("add", help="Añade una tarea")
    add_parser.add_argument("title", help="Título de la tarea")
    add_parser.add_argument("--priority", choices=PRIORITIES, default="normal", help="Prioridad")
    add_parser.add_argument("--tags", help="Etiquetas separadas por coma: casa,compras")
    add_parser.add_argument("--due", metavar="YYYY-MM-DD", help="Fecha límite")

    list_parser = subparsers.add_parser("list", help="Lista las tareas")
    list_parser.add_argument("--pending", action="store_true", help="Solo las pendientes")
    list_parser.add_argument("--overdue", action="store_true", help="Solo las vencidas")
    list_parser.add_argument("--tag", help="Solo las que tengan esa etiqueta")
    list_parser.add_argument("--priority", choices=PRIORITIES, help="Solo esa prioridad")

    edit_parser = subparsers.add_parser("edit", help="Modifica una tarea existente")
    edit_parser.add_argument("id", type=int, help="ID de la tarea")
    edit_parser.add_argument("--title", help="Nuevo título")
    edit_parser.add_argument("--priority", choices=PRIORITIES, help="Nueva prioridad")
    edit_parser.add_argument("--tags", help="Reemplaza las etiquetas: casa,compras")
    edit_parser.add_argument("--add-tag", dest="add_tag", help="Agrega una etiqueta")
    due_group = edit_parser.add_mutually_exclusive_group()
    due_group.add_argument("--due", metavar="YYYY-MM-DD", help="Nueva fecha límite")
    due_group.add_argument(
        "--no-due", dest="no_due", action="store_true", help="Quita la fecha límite"
    )

    done_parser = subparsers.add_parser("done", help="Marca una tarea como completada")
    done_parser.add_argument("id", type=int, help="ID de la tarea")

    delete_parser = subparsers.add_parser("delete", help="Elimina una tarea")
    delete_parser.add_argument("id", type=int, help="ID de la tarea")

    import_parser = subparsers.add_parser("import", help="Importa tareas desde un tasks.json viejo")
    import_parser.add_argument(
        "json_path", type=Path, metavar="TASKS_JSON", help="Archivo JSON de origen"
    )
    import_parser.add_argument(
        "--replace",
        action="store_true",
        help="Reemplaza las tareas existentes en lugar de combinarlas",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_path: Path = args.db if args.db is not None else get_default_db()

    try:
        if args.command == "import":
            count = import_json(args.json_path, db_path, replace=args.replace)
            print(f"{count} tarea(s) importadas en {db_path}.")
            return 0

        if args.command == "add":
            new_task = build_task(
                args.title,
                priority=args.priority,
                tags=args.tags,
                due_date=args.due,
            )
            task = add_task_db(new_task, db_path)
            print(f"Tarea añadida: #{task.id} {task.title}")

        elif args.command == "list":
            tasks = load_tasks(db_path)
            visible = filter_tasks(
                tasks,
                pending=args.pending,
                overdue=args.overdue,
                tag=args.tag,
                priority=args.priority,
            )
            if not tasks:
                print('No hay tareas todavía. Añadí una con: python main.py add "Comprar pan"')
            elif not visible:
                print("Ninguna tarea coincide con esos filtros.")
            else:
                print_tasks(visible)

        elif args.command == "edit":
            existing = get_task_db(args.id, db_path)
            task = edit_task(
                [existing],
                args.id,
                title=args.title,
                priority=args.priority,
                tags=args.tags,
                add_tag=args.add_tag,
                due_date=args.due,
                clear_due=args.no_due,
            )
            update_task_db(task, db_path)
            print(f"Tarea #{task.id} actualizada: {format_task(task)}")

        elif args.command == "done":
            existing = get_task_db(args.id, db_path)
            task = complete_task([existing], args.id)
            update_task_db(task, db_path)
            print(f"Tarea #{task.id} completada.")

        elif args.command == "delete":
            task = delete_task_db(args.id, db_path)
            print(f"Tarea #{task.id} eliminada: {task.title}")

    except (ValueError, LookupError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
