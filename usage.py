"""Compare two local, single-turn codex exec --json traces. Never invoke a model."""

import argparse
import json
from pathlib import Path

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")


def read_run(path):
    thread_id = None
    started = False
    counts = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            kind = event["type"]
            if kind == "thread.started" and thread_id is None:
                thread_id = event["thread_id"]
                if not isinstance(thread_id, str) or not thread_id.strip():
                    raise ValueError
            elif kind == "turn.started" and thread_id and not started:
                started = True
            elif kind == "turn.completed" and started and counts is None:
                counts = tuple(event["usage"][key] for key in FIELDS)
            elif kind in ("item.started", "item.updated", "item.completed") and started and counts is None:
                continue
            else:
                raise ValueError

    if not counts or any(type(n) is not int or n < 0 for n in counts):
        raise ValueError
    inputs, cached, outputs = counts
    if cached > inputs or not (inputs or outputs):
        raise ValueError
    return thread_id, counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plain", type=Path)
    parser.add_argument("skill", type=Path)
    args = parser.parse_args()
    try:
        first, plain = read_run(args.plain)
        second, skill = read_run(args.skill)
    except (OSError, ValueError, KeyError, TypeError):
        parser.error("expected two readable, successful single-turn JSONL logs with token usage")
    if first == second:
        parser.error("use different fresh threads for the two runs")

    print("run", *FIELDS, sep="\t")
    print("plain", *plain, sep="\t")
    print("yu-stack", *skill, sep="\t")
