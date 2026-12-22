"""Read queue --json v1 from stdin and print IDs for human review. No approvals."""

import json
import re
import sys


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON field")
    return fields


def candidates(snapshot):
    if (not isinstance(snapshot, dict) or type(snapshot.get("version")) is not int
            or snapshot["version"] != 1 or not isinstance(snapshot.get("tasks"), list)):
        raise ValueError("expected a version 1 queue with a tasks array")

    selected = []
    previous = ""
    for task in snapshot["tasks"]:
        if not isinstance(task, dict) or task.get("state") != "in_review":
            raise ValueError("expected an in_review task")
        key, title = task.get("id"), task.get("title")
        if (not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", key)
                or key <= previous):
            raise ValueError("expected valid, unique task IDs in ascending order")
        previous = key
        if not isinstance(title, str) or not title.strip() or not title.isprintable():
            raise ValueError("expected a nonempty, printable title")
        if "submitted_revision" not in task:
            raise ValueError("missing submitted_revision")
        revision = task["submitted_revision"]
        if revision is not None and (not isinstance(revision, str)
                or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision)):
            raise ValueError("expected null or a full lowercase Git revision")

        counts = task.get("counts")
        results = ("pass", "fail", "not-run", "unverified")
        if not isinstance(counts, dict) or any(
                type(counts.get(k)) is not int or counts[k] < 0 for k in (*results, "total")):
            raise ValueError("expected nonnegative integer result counts")
        total = counts["total"]
        if not total or sum(counts[k] for k in results) != total:
            raise ValueError("expected counts to sum to a positive criterion total")
        if revision is not None and counts["pass"] == total:
            selected.append(key)
    return selected


if __name__ == "__main__":
    try:
        ids = candidates(json.load(sys.stdin, object_pairs_hook=unique_fields))
    except (ValueError, RecursionError) as exc:
        sys.exit(f"Invalid queue: {exc}")
    for task_id in ids:
        print(task_id)
