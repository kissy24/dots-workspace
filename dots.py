"""Local task handoffs; run with python3 dots.py --help (Python 3.10+)."""

import argparse
import html
import json
import os
from pathlib import Path
import re
import tempfile

STORE = ".dots-workspace"
FORMAT = 1
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class WorkspaceError(ValueError):
    """A user-facing workspace or input error."""


def check_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise WorkspaceError("ID must be 1–64 lowercase ASCII letters, digits or hyphens; start with a letter or digit")
    return value


def line(value, label):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise WorkspaceError(f"{label} must be a nonempty, printable single line")
    return value.strip()


def criteria(values):
    if not isinstance(values, list) or not values:
        raise WorkspaceError("at least one acceptance criterion is required")
    return [line(v, "acceptance criterion") for v in values]


def publish_json(path, value):
    # The temporary file is complete before the final name appears. link() is
    # exclusive: a concurrent add can never replace an existing task.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".draft-", delete=False,
                                     mode="w", encoding="utf-8") as temp:
        tmp = Path(temp.name)
        try:
            json.dump(value, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path):
    if path.is_symlink() or not path.is_file():
        raise WorkspaceError(f"not a regular workspace file: {path.name}")
    try:
        with path.open(encoding="utf-8") as f:
            obj = json.load(f)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise WorkspaceError(f"unreadable JSON: {path.name}") from exc
    if not isinstance(obj, dict) or type(obj.get("version")) is not int or obj["version"] != FORMAT:
        raise WorkspaceError(f"unsupported or missing format version: {path.name}")
    return obj


def init(root):
    root.mkdir(parents=True, exist_ok=True)
    store = root / STORE
    try:
        store.mkdir(mode=0o700)
    except FileExistsError:
        raise WorkspaceError(f"{STORE} already exists; nothing overwritten") from None
    # Only ever add our own files. A pre-existing directory is never adopted.
    with (store / ".gitignore").open("x", encoding="utf-8") as f:
        f.write("*\n")
    publish_json(store / "workspace.json", {"version": FORMAT, "kind": "dots-workspace"})
    return "initialized"


def open_store(root):
    store = root / STORE
    if store.is_symlink() or not store.is_dir():
        raise WorkspaceError("workspace not initialized here; use init")
    if read_json(store / "workspace.json").get("kind") != "dots-workspace":
        raise WorkspaceError("invalid workspace marker")
    return store


def task_path(store, task_id):
    return store / f"task-{check_id(task_id)}.json"


def load_task(path):
    obj = read_json(path)
    task_id = check_id(obj.get("id"))
    if path != task_path(path.parent, task_id) or obj.get("state") != "ready":
        raise WorkspaceError(f"invalid task identity or state: {path.name}")
    return {"id": task_id, "state": "ready", "title": line(obj.get("title"), "title"),
            "acceptance": criteria(obj.get("acceptance"))}


def md(text):
    # Task content is text, not Markdown or HTML supplied by a task author.
    return re.sub(r"([\\`*_{\[\]}~|#+.!()=\-])", r"\\\1", html.escape(text, quote=False))


def run(args):
    if args.command == "init":
        return init(args.workspace)
    store = open_store(args.workspace)
    if args.command == "add":
        task = {"version": FORMAT, "id": check_id(args.id), "state": "ready",
                "title": line(args.title, "title"), "acceptance": criteria(args.accept)}
        try:
            publish_json(task_path(store, args.id), task)
        except FileExistsError:
            raise WorkspaceError(f"task already exists: {args.id}") from None
        return f"added {args.id}"
    if args.command == "list":
        tasks = [load_task(p) for p in store.iterdir()
                 if p.name.startswith("task-") and p.suffix == ".json"]
        tasks.sort(key=lambda t: t["id"])
        return "\n".join(f"{t['id']}\t{t['state']}\t{t['title']}" for t in tasks) or "(no tasks)"
    path = task_path(store, args.id)
    if not path.exists() and not path.is_symlink():
        raise WorkspaceError(f"unknown task: {args.id}")
    task = load_task(path)
    return "\n".join([f"# Handoff: {task['id']}", "", md(task["title"]), "",
                      f"State: {task['state']}", "", "## Acceptance criteria",
                      *(f"- [ ] {md(c)}" for c in task["acceptance"])])


def main():
    p = argparse.ArgumentParser(description="Store tasks locally and print Markdown handoffs.")
    p.add_argument("--workspace", "-w", required=True, type=Path, metavar="DIR",
                   help="directory containing private workspace data (required)")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="initialize once, without replacing existing data")
    add = commands.add_parser("add", help="add a ready task under a unique ID")
    add.add_argument("id", metavar="ID")
    add.add_argument("--title", required=True)
    add.add_argument("--accept", metavar="CRITERION", action="append", required=True,
                     help="acceptance criterion (repeatable)")
    commands.add_parser("list", help="list ID, state and title in ID order")
    view = commands.add_parser("handoff", aliases=["show"], help="print one task as Markdown")
    view.add_argument("id", metavar="ID")
    args = p.parse_args()
    try:
        output = run(args)
    except (WorkspaceError, OSError) as exc:
        p.exit(1, f"error: {exc}\n")
    print(output)


if __name__ == "__main__":
    main()
