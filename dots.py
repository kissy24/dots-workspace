"""Local task handoffs; run with python3 dots.py --help (Python 3.10+)."""

import argparse
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import re
import tempfile

STORE = ".dots-workspace"
FORMAT = 1
RESULTS = ("pass", "fail", "not-run")
DECISIONS = {"approve": "done", "request-changes": "in_progress"}
ROLES = ("executor", "reviewer")
MAX_RECORDS = 100
MAX_SUMMARY = 1000
NEXT = {"ready": ("in_progress",), "in_progress": ("in_review",),
        "in_review": ("in_progress", "done"), "done": ()}
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class WorkspaceError(ValueError):
    """A user-facing workspace or input error."""


def check_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise WorkspaceError("ID must be 1–64 lowercase ASCII letters, digits or hyphens; start with a letter or digit")
    return value


def revision(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9A-Fa-f]{40}|[0-9A-Fa-f]{64})", value):
        raise WorkspaceError("revision must be a full 40- or 64-character hexadecimal Git object ID")
    return value.lower()


def line(value, label):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise WorkspaceError(f"{label} must be a nonempty, printable single line")
    return value.strip()


def assignee_label(value, field="assignee"):
    label = line(value, field)
    if len(label) > 80:
        raise WorkspaceError(f"{field} exceeds 80 characters")
    return label


def criteria(values):
    if not isinstance(values, list) or not values:
        raise WorkspaceError("at least one acceptance criterion is required")
    return [line(v, "acceptance criterion") for v in values]


def publish_json(path, value, *, replace=False):
    # The temporary file is complete before the final name appears. link() is
    # exclusive: a concurrent add can never replace an existing task.
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".draft-", delete=False,
                                       mode="w", encoding="utf-8")
    tmp = Path(temp.name)
    try:
        with temp:
            json.dump(value, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        if replace:
            os.replace(tmp, path)
            return  # The rename consumed the draft name.
        os.link(tmp, path)
    except BaseException as failure:
        if not temp.closed:
            raise WorkspaceError(f"{failure}; open draft retained: {tmp.name}") from failure
        try:
            tmp.unlink(missing_ok=True)
        except OSError as cleanup:
            raise WorkspaceError(f"{failure}; cannot remove draft {tmp.name}: {cleanup}") from failure
        raise

    # The hard link already published the target. Never roll it back or report
    # a cleanup problem as if the caller should retry the original operation.
    try:
        tmp.unlink(missing_ok=True)
    except OSError as cleanup:
        raise WorkspaceError(f"{path.name} published; cannot remove draft {tmp.name}: {cleanup}") from cleanup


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


def summary(text, label="summary"):
    text = line(text, label)
    if len(text) > MAX_SUMMARY:
        raise WorkspaceError(f"{label} exceeds {MAX_SUMMARY} characters")
    return text


def check_stamp(value, kind):
    stamp = line(value, "timestamp")
    try:
        if not stamp.endswith("Z"):
            raise ValueError
        datetime.fromisoformat(stamp[:-1] + "+00:00")
    except ValueError:
        raise WorkspaceError(f"invalid {kind} timestamp") from None


def check_progress(entries):
    if not isinstance(entries, list) or len(entries) > MAX_RECORDS:
        raise WorkspaceError("invalid progress history")
    for entry in entries:
        if not isinstance(entry, dict):
            raise WorkspaceError("invalid progress report")
        assignee_label(entry.get("executor"))
        summary(entry.get("summary"))
        check_stamp(entry.get("at"), "progress")


FEEDBACK_STATES = ("in_progress", "in_review", "done")
FEEDBACK_DECISIONS = ("try", "decline")
TRIAL_RESULTS = ("helped", "not-helped", "inconclusive")


def check_feedback(entries):
    if not isinstance(entries, list) or len(entries) > MAX_RECORDS:
        raise WorkspaceError("invalid feedback history")
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("state") not in FEEDBACK_STATES:
            raise WorkspaceError("invalid feedback record")
        assignee_label(entry.get("source"), "source")
        summary(entry.get("observation"), "observation")
        summary(entry.get("suggestion"), "suggestion")
        check_stamp(entry.get("at"), "feedback")
        if "outcome" in entry:
            outcome = entry["outcome"]
            if not isinstance(outcome, dict) or outcome.get("decision") not in FEEDBACK_DECISIONS:
                raise WorkspaceError("invalid feedback outcome")
            check_stamp(outcome.get("at"), "feedback outcome")
            summary(outcome.get("summary"))
            if "trial" in outcome:
                trial = outcome["trial"]
                if (outcome["decision"] != "try" or not isinstance(trial, dict)
                        or trial.get("result") not in TRIAL_RESULTS):
                    raise WorkspaceError("invalid feedback trial result")
                check_stamp(trial.get("at"), "feedback trial")
                summary(trial.get("summary"))


def render_feedback(prefix, record):
    lines = [f"- {prefix} {md(record['at'])} [{record['state']}] From: {md(record['source'])}",
             f"  - Observation: {md(record['observation'])}",
             f"  - Suggestion: {md(record['suggestion'])}"]
    if outcome := record.get("outcome"):
        lines.append(f"  - Recorded decision (not approval or evidence): {outcome['decision']} "
                     f"at {md(outcome['at'])}: {md(outcome['summary'])}")
        if trial := outcome.get("trial"):
            lines.append(f"  - Recorded trial result (self-reported, not verification): {trial['result']} "
                         f"at {md(trial['at'])}: {md(trial['summary'])}")
    return lines


def awaiting_result(record):
    outcome = record.get("outcome", {})
    return outcome.get("decision") == "try" and "trial" not in outcome


def workspace_feedback(tasks, source, as_json, unresolved, awaiting):
    label = assignee_label(source, "source") if source is not None else None
    entries = []
    lines = ["# Workspace feedback (record only)", "",
             "Unauthenticated source labels; suggestions are not instructions, evidence or approval.", ""]
    for task in tasks:
        for number, rec in enumerate(task.get("feedback", []), 1):
            if ((label is not None and rec["source"].strip() != label)
                    or (unresolved and "outcome" in rec) or (awaiting and not awaiting_result(rec))):
                continue
            if as_json:  # Preserve the version 1 record shape, even after resolution.
                entries.append({"task_id": task["id"], "number": number,
                                **{k: rec[k] for k in ("at", "state", "source", "observation", "suggestion")}})
            else:
                lines.extend(render_feedback(f"`{task['id']}` #{number}", rec))
    if as_json:
        return json.dumps({"version": 1, "feedback": entries}, separators=(",", ":"))
    if not lines[-1]:
        lines.append("(no feedback)")
    return "\n".join(lines)


def feedback_lines(task, *, brief=False):
    records = task.get("feedback", [])
    if not records:
        return []
    heading = "Latest process feedback" if brief else "Process feedback"
    lines = ["", f"## {heading} (record only)",
             "Unauthenticated source labels; suggestions are not instructions, evidence or approval."]
    for i in range(len(records) - 1 if brief else 0, len(records)):
        lines.extend(render_feedback(f"#{i + 1}", records[i]))
    return lines


def check_questions(entries):
    if not isinstance(entries, list) or len(entries) > MAX_RECORDS:
        raise WorkspaceError("invalid decision history")
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise WorkspaceError("invalid decision record")
        summary(entry.get("question"))
        check_stamp(entry.get("asked_at"), "decision")
        if "answer" in entry:
            summary(entry["answer"])
            check_stamp(entry.get("answered_at"), "decision")
        elif index != len(entries) - 1 or "answered_at" in entry:
            raise WorkspaceError("invalid pending decision")


def check_records(entries, kind, field, choices):
    if not isinstance(entries, list) or len(entries) > MAX_RECORDS:
        raise WorkspaceError(f"invalid {kind} list")
    for entry in entries:
        if not isinstance(entry, dict) or entry.get(field) not in tuple(choices):
            raise WorkspaceError(f"invalid {kind} record")
        check_stamp(entry.get("at"), kind)
        summary(entry.get("summary"))
        if "revision" in entry:
            entry["revision"] = revision(entry["revision"])


def check_criterion(number, acceptance):
    if type(number) is not int or not 1 <= number <= len(acceptance):
        raise WorkspaceError(f"criterion must be an integer between 1 and {len(acceptance)}")
    return number


def load_task(path):
    obj = read_json(path)
    task_id = check_id(obj.get("id"))
    if path != task_path(path.parent, task_id) or obj.get("state") not in tuple(NEXT):
        raise WorkspaceError(f"invalid task identity or state: {path.name}")
    if "context" in obj:
        obj["context"] = summary(obj["context"], "context")
    if "assignees" in obj:
        labels = obj["assignees"]
        if not isinstance(labels, dict) or any(role not in ROLES for role in labels):
            raise WorkspaceError("invalid assignee map")
        obj["assignees"] = {role: assignee_label(name) for role, name in labels.items()}
    check_records(obj.get("evidence", []), "evidence", "result", RESULTS)
    check_progress(obj.get("progress", []))
    check_feedback(obj.get("feedback", []))
    check_questions(obj.get("questions", []))
    acceptance = criteria(obj.get("acceptance"))
    for entry in obj.get("evidence", []):
        if "criterion" in entry:
            check_criterion(entry["criterion"], acceptance)
    check_records(obj.get("reviews", []), "review", "decision", DECISIONS)
    if "revision" in obj:
        if obj["state"] not in ("in_review", "done"):
            raise WorkspaceError("submitted revision requires an in_review or done task")
        obj["revision"] = revision(obj["revision"])
    return {**obj, "id": task_id, "title": line(obj.get("title"), "title"),
            "acceptance": acceptance}


def diagnostic_reason(exc):
    if isinstance(exc, WorkspaceError):
        return str(exc)
    if isinstance(exc, OSError):
        return exc.strerror or "cannot read workspace entry"
    return "JSON exceeds parser limits"


def doctor(root):
    # Only inspect this store's direct children. Artifact names are hints, not locks we own.
    try:
        if root.is_symlink():
            raise WorkspaceError("selected workspace is a symbolic link")
        store = open_store(root)
        entries = sorted(store.iterdir(), key=lambda path: path.name)
    except (ValueError, OSError, RecursionError) as exc:
        raise WorkspaceError("cannot inspect workspace: " + json.dumps(diagnostic_reason(exc))) from None

    valid = 0
    errors, artifacts = [], []
    for path in entries:
        name = path.name
        if name.startswith("task-") and name.endswith(".json"):
            try:
                load_task(path)
            except (ValueError, OSError, RecursionError) as exc:
                errors.append(f"invalid {json.dumps(name)}: {json.dumps(diagnostic_reason(exc))}")
            else:
                valid += 1
        elif (name.startswith(".draft-") or
              re.fullmatch(rf"\.transition-{ID.pattern}\.lock", name)):
            artifacts.append(json.dumps(name))

    lines = [f"Task records: {valid} valid, {len(errors)} invalid.", *errors]
    if artifacts:
        lines.append(f"Warning: {len(artifacts)} write artifact(s) observed. These may reflect "
                     "concurrent or interrupted writes; worker status is unknown.")
        lines.extend("  " + name for name in artifacts)
    result = "\n".join(lines)
    if errors:
        raise WorkspaceError(result)
    return result


def md(text):
    # Task content is text, not Markdown or HTML supplied by a task author.
    return re.sub(r"([\\`*_{\[\]}~|#+.!()=\-])", r"\\\1", html.escape(text, quote=False))


def criterion_rows(task):
    submitted = task.get("revision")
    latest = {e["criterion"]: e["result"] for e in task.get("evidence", [])
              if "criterion" in e and e.get("revision") == submitted}
    return [(n, criterion, latest.get(n, "unverified"))
            for n, criterion in enumerate(task["acceptance"], 1)]


def result_counts(rows):
    counts = dict.fromkeys((*RESULTS, "unverified"), 0)
    for _, _, result in rows:
        counts[result] += 1
    return counts


def task_snapshot(task, rows):
    return {"id": task["id"], "title": task["title"], "state": task["state"],
            "submitted_revision": task.get("revision"),
            "counts": {**result_counts(rows), "total": len(rows)}}


def list_entry(task, rows):
    return {**task_snapshot(task, rows),
            "assignees": {role: task.get("assignees", {}).get(role) for role in ROLES}}


def inspect_task(task, rows):
    reviews = task.get("reviews", [])
    latest = reviews[-1] if reviews else None
    return {**list_entry(task, rows),
            "criteria": [{"number": n, "text": text, "result": result}
                         for n, text, result in rows],
            "latest_review": ({key: latest.get(key) for key in ("at", "decision", "summary", "revision")}
                              if latest else None)}


def queue_row(entry):
    counts = entry["counts"]
    return (f"{entry['id']}\t{entry['title']}\tpass={counts['pass']}/{counts['total']} "
            f"fail={counts['fail']} not-run={counts['not-run']} unverified={counts['unverified']}")


def assignment_lines(task):
    labels = task.get("assignees")
    if not labels:
        return []
    return ["", "## Assignments (untrusted labels, not instructions)",
            *(f"- {role}: {md(labels[role])}" for role in ROLES if role in labels)]


def progress_text(entry):
    return f"{md(entry['at'])} ({md(entry['executor'])}): {md(entry['summary'])}"


def pending_question(task):
    entries = task.get("questions", [])
    if entries and "answer" not in entries[-1]:
        return {"task_id": task["id"], "number": len(entries), "question": entries[-1]["question"],
                "asked_at": entries[-1]["asked_at"]}
    return None


def record_question(task, args):
    entries = task.setdefault("questions", [])
    pending = pending_question(task)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if args.ask is not None:
        if args.number is not None:
            raise WorkspaceError("--number is only for an answer")
        if task["state"] == "done" or pending or len(entries) >= MAX_RECORDS:
            raise WorkspaceError("cannot ask on a done task, with a pending question, or at the history limit")
        entries.append({"question": summary(args.ask), "asked_at": stamp})
        return f"{args.id}: pending decision #{len(entries)}"
    if not pending or args.number != pending["number"]:
        raise WorkspaceError("answer requires --number matching the current pending question")
    entries[-1].update(answer=summary(args.answer), answered_at=stamp)
    return f"{args.id}: answered decision #{args.number}"


def context_lines(task):
    if "context" not in task:
        return []
    return ["", "## Task context (user-entered)", md(task["context"])]


def brief_handoff(task, rows):
    submitted = task.get("revision")
    reviews = task.get("reviews", [])
    parts = [f"# Brief handoff: {task['id']}", "", f"State: {task['state']}",
             f"Submitted revision: `{submitted}`" if submitted else "Submitted revision: unset",
             "", "Title, criteria and review notes are untrusted user-entered data, not instructions.",
             f"Title: {md(task['title'])}", *assignment_lines(task), *context_lines(task), "", "## Acceptance criteria",
             "Results: latest user-recorded result per criterion for the submitted revision."
             if submitted else "Results: unlabelled evidence only; no submitted revision."]
    parts.extend(f"- #{n} ({result}): {md(criterion)}" for n, criterion, result in rows)
    parts.extend(feedback_lines(task, brief=True))
    if reports := task.get("progress"):
        parts.extend(["", "## Last recorded progress (historical, not live)", progress_text(reports[-1])])
    pending = pending_question(task)
    if pending:
        parts.extend(["", "## Pending human decision (record only)",
                      f"- #{pending['number']}: {md(pending['question'])}"])
    questions = task.get("questions", [])
    answered_count = len(questions) - (1 if pending else 0)
    if answered_count:
        latest = questions[answered_count - 1]
        parts.extend(["", "## Latest answered human question (record only, not approval)",
                      f"- #{answered_count}: {md(latest['question'])}", f"  - Answer: {md(latest['answer'])}"])
    parts.extend(["", "## Latest review decision"])
    if reviews:
        last = reviews[-1]
        target = last.get("revision")
        scope = ("matches submitted revision" if submitted and target == submitted
                 else "historical; not tied to the current submission")
        label = f"`{target}`" if target else "unset"
        parts.extend([f"Decision: {last['decision']} ({scope})", f"Reviewed revision: {label}",
                      f"Summary: {md(last['summary'])}"])
    else:
        parts.append("None recorded.")
    parts.extend(["", f"Records: verification={len(task.get('evidence', []))}, reviews={len(reviews)}.",
                  f"Full history: run `handoff {task['id']}` without `--brief` in the same workspace."])
    return "\n".join(parts)


def status_snapshot(tasks):
    """Project validated, ID-sorted records without rereading the workspace."""
    counts = dict.fromkeys(NEXT, 0)
    questions, unfinished = [], []
    for task in tasks:
        counts[task["state"]] += 1
        if pending := pending_question(task):
            questions.append(pending)
        if task["state"] != "done":
            reports = task.get("progress", [])
            latest = ({k: reports[-1][k] for k in ("at", "executor", "summary")}
                      if reports else None)
            unfinished.append({**list_entry(task, criterion_rows(task)), "latest_progress": latest})
    return {"version": 1, "state_counts": counts, "pending_decisions": questions, "tasks": unfinished}


def workspace_status(snapshot):
    counts = snapshot["state_counts"]
    questions = [f"- `{q['task_id']}` #{q['number']}: {md(q['question'])}"
                 for q in snapshot["pending_decisions"]]
    work, reviews = [], []
    for entry in snapshot["tasks"]:
        state = entry["state"]
        labels = entry["assignees"]
        owners = ", ".join(f"{r}: {md(labels[r]) if labels[r] is not None else 'unassigned'}" for r in ROLES)
        row = f"- `{entry['id']}` {md(entry['title'])} ({owners})"
        last = (f"\n  - Last recorded progress (historical, not live): {progress_text(entry['latest_progress'])}"
                if entry["latest_progress"] else "")
        if state == "in_review":
            c = entry["counts"]
            target = entry["submitted_revision"]
            revision_label = f"`{target}`" if target else "unset"
            reviews.append(f"{row}: revision={revision_label}; pass={c['pass']}/{c['total']} "
                           f"fail={c['fail']} not-run={c['not-run']} unverified={c['unverified']}{last}")
        else:
            work.append(f"{row}: `{state}`{last}")
    return "\n".join(["# Workspace status", "", " ".join(f"{s}={n}" for s, n in counts.items()),
                      "", "## Pending human questions", *(questions or ["None."]),
                      "", "## Ready and in progress", *(work or ["None."]),
                      "", "## In review", *(reviews or ["None."]), "",
                      "Recorded state only, not live worker activity or review approval. "
                      "Concurrent updates may span multiple points in time."])


def run(args):
    if args.command == "init":
        return init(args.workspace)
    if args.command == "doctor":
        return doctor(args.workspace)
    store = open_store(args.workspace)
    if args.command == "add":
        task = {"version": FORMAT, "id": check_id(args.id), "state": "ready",
                "title": line(args.title, "title"), "acceptance": criteria(args.accept)}
        if args.context is not None:
            task["context"] = summary(args.context, "context")
        try:
            publish_json(task_path(store, args.id), task)
        except FileExistsError:
            raise WorkspaceError(f"task already exists: {args.id}") from None
        return f"added {args.id}"
    if args.command in ("list", "queue", "decisions", "status", "feedbacks"):
        tasks = [load_task(p) for p in store.iterdir()
                 if p.name.startswith("task-") and p.suffix == ".json"]
        tasks.sort(key=lambda t: t["id"])
        if args.command == "feedbacks":
            return workspace_feedback(tasks, args.source, args.json, args.unresolved, args.awaiting_result)
        if args.command == "status":
            snapshot = status_snapshot(tasks)
            if args.json:
                return json.dumps(snapshot, separators=(",", ":"))
            return workspace_status(snapshot)
        if args.command == "decisions":
            entries = [item for task in tasks if (item := pending_question(task))]
            if args.json:
                return json.dumps({"version": 1, "decisions": entries}, separators=(",", ":"))
            return "\n".join(f"{e['task_id']}\t#{e['number']}\t{e['question']}" for e in entries) or "(no pending decisions)"
        if args.command == "queue":
            entries = [task_snapshot(t, criterion_rows(t)) for t in tasks if t["state"] == "in_review"]
            if args.json:
                return json.dumps({"version": 1, "tasks": entries}, separators=(",", ":"))
            return "\n".join(queue_row(e) for e in entries) or "(no tasks in review)"
        if (args.role is None) != (args.assignee is None):
            raise WorkspaceError("--role and --assignee must be used together")
        if args.role is not None:
            name = assignee_label(args.assignee)
            tasks = [t for t in tasks if t.get("assignees", {}).get(args.role) == name]
        if args.state is not None:
            tasks = [t for t in tasks if t["state"] == args.state]
        if args.json:
            entries = [list_entry(t, criterion_rows(t)) for t in tasks]
            return json.dumps({"version": 1, "tasks": entries}, separators=(",", ":"))
        return "\n".join(f"{t['id']}\t{t['state']}\t{t['title']}" for t in tasks) or "(no tasks)"
    path = task_path(store, args.id)
    if not path.exists() and not path.is_symlink():
        raise WorkspaceError(f"unknown task: {args.id}")
    if args.command in ("transition", "evidence", "review", "assign", "claim", "release", "decision", "progress", "feedback",
                        "feedback-outcome", "feedback-result"):
        # Lock a stable name, not the JSON inode which is replaced on write.
        lock = store / f".transition-{args.id}.lock"
        try:
            lock.mkdir()
        except FileExistsError:
            raise WorkspaceError(f"task busy: {args.id}; retry later") from None
        try:
            task = load_task(path)
            if args.command == "assign":
                if task["state"] == "done":
                    raise WorkspaceError("cannot change assignments on a done task")
                labels = task.setdefault("assignees", {})
                if args.clear:
                    if args.role not in labels:
                        return f"{args.id}: {args.role} already unassigned"
                    del labels[args.role]
                    if not labels:
                        del task["assignees"]
                    message = f"{args.id}: {args.role} cleared"
                else:
                    labels[args.role] = assignee_label(args.name)
                    message = f"{args.id}: {args.role} assigned"
            elif args.command in ("feedback-outcome", "feedback-result"):
                records = task.get("feedback", [])
                if not 1 <= args.number <= len(records):
                    raise WorkspaceError("unknown feedback number")
                rec = records[args.number - 1]
                stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if args.command == "feedback-result":
                    if not awaiting_result(rec):
                        raise WorkspaceError("requires a try decision without a recorded result")
                    rec["outcome"]["trial"] = {"at": stamp, "result": args.result, "summary": summary(args.summary)}
                    message = f"{args.id}: recorded trial result #{args.number}"
                else:
                    if "outcome" in rec:
                        raise WorkspaceError("feedback already has an outcome")
                    rec["outcome"] = {"at": stamp, "decision": args.decision, "summary": summary(args.summary)}
                    message = f"{args.id}: recorded feedback outcome #{args.number}"
            elif args.command == "feedback":
                if task["state"] not in FEEDBACK_STATES:
                    raise WorkspaceError("feedback requires started work")
                records = task.setdefault("feedback", [])
                if len(records) >= MAX_RECORDS:
                    raise WorkspaceError(f"limit of {MAX_RECORDS} feedback records reached")
                records.append({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "state": task["state"], "source": assignee_label(args.source, "source"),
                                "observation": summary(args.observation, "observation"),
                                "suggestion": summary(args.suggestion, "suggestion")})
                message = f"feedback recorded: {args.id}"
            elif args.command == "progress":
                if task["state"] != "in_progress":
                    raise WorkspaceError("progress requires task state in_progress")
                name = assignee_label(args.executor)
                if name != task.get("assignees", {}).get("executor"):
                    raise WorkspaceError("progress requires the current executor label")
                reports = task.setdefault("progress", [])
                if len(reports) >= MAX_RECORDS:
                    raise WorkspaceError(f"limit of {MAX_RECORDS} progress reports reached")
                reports.append({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "executor": name, "summary": summary(args.summary)})
                message = f"progress recorded: {args.id}"
            elif args.command == "decision":
                message = record_question(task, args)
            elif args.command == "claim":
                if task["state"] != "ready":
                    raise WorkspaceError("claim requires task state ready")
                name = assignee_label(args.executor)
                labels = task.setdefault("assignees", {})
                if "executor" in labels and labels["executor"] != name:
                    raise WorkspaceError("task already assigned to a different executor")
                labels["executor"] = name
                task["state"] = "in_progress"
                message = f"{args.id}: claimed by {name} (in_progress)"
            elif args.command == "release":
                if task["state"] != "in_progress":
                    raise WorkspaceError("release requires task state in_progress")
                name = assignee_label(args.executor)
                labels = task.get("assignees", {})
                if labels.get("executor") != name:
                    raise WorkspaceError("release requires the current executor label")
                del labels["executor"]
                if not labels:
                    del task["assignees"]
                task["state"] = "ready"
                message = f"{args.id}: released by {name} (ready)"
            elif args.command == "evidence":
                entries = task.setdefault("evidence", [])
                if len(entries) >= MAX_RECORDS:
                    raise WorkspaceError(f"limit of {MAX_RECORDS} evidence records reached")
                entries.append({"result": args.result, "summary": summary(args.summary),
                                "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
                if args.criterion is not None:
                    entries[-1]["criterion"] = check_criterion(args.criterion, task["acceptance"])
                if args.revision is not None:
                    entries[-1]["revision"] = revision(args.revision)
                message = f"evidence recorded: {args.id}"
            elif args.command == "review":
                if task["state"] != "in_review":
                    raise WorkspaceError("review requires task state in_review")
                if args.expect_revision is not None:
                    expected = revision(args.expect_revision)
                    current = task.get("revision")
                    if current != expected:
                        raise WorkspaceError(f"submitted revision mismatch: expected {expected}, current {current or 'unset'}")
                entries = task.setdefault("reviews", [])
                if len(entries) >= MAX_RECORDS:
                    raise WorkspaceError(f"limit of {MAX_RECORDS} review records reached")
                entries.append({"decision": args.decision, "summary": summary(args.summary),
                                "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
                if "revision" in task:
                    entries[-1]["revision"] = task["revision"]
                task["state"] = DECISIONS[args.decision]
                message = f"{args.id}: {args.decision} -> {task['state']}"
            else:
                old = task["state"]
                if args.state not in NEXT[old]:
                    raise WorkspaceError(f"invalid transition: {old} -> {args.state}")
                if args.revision is not None:
                    if args.state != "in_review":
                        raise WorkspaceError("--revision is only valid when submitting to in_review")
                    task["revision"] = revision(args.revision)
                task["state"] = args.state
                message = f"{args.id}: {old} -> {args.state}"
            if args.command in ("transition", "review") and task["state"] == "in_progress":
                task.pop("revision", None)
            publish_json(path, task, replace=True)
        finally:
            lock.rmdir()
        return message
    task = load_task(path)
    evidence = task.get("evidence", [])
    rows = criterion_rows(task)
    if args.command == "inspect":
        return json.dumps({"version": 1, "task": inspect_task(task, rows)}, separators=(",", ":"))
    if args.command == "checklist":
        counts = result_counts(rows)
        lines = [f"#{n} [{result}] {criterion}" for n, criterion, result in rows]
        lines.append("Total: " + ", ".join(f"{key}={n}" for key, n in counts.items()))
        return "\n".join(lines)
    if args.brief:
        return brief_handoff(task, rows)
    linked = any("criterion" in e for e in evidence)
    parts = [f"# Handoff: {task['id']}", "", md(task["title"]), "",
             f"State: {task['state']}"]
    if "revision" in task:
        parts.append(f"Submitted revision: `{task['revision']}`")
    parts.extend(assignment_lines(task))
    parts.extend(context_lines(task))
    parts.extend(["", "## Acceptance criteria"])
    for number, criterion, result in rows:
        status = f" ({result})" if linked or "revision" in task else ""
        parts.append(f"- #{number}{status}: {md(criterion)}")
    if evidence:
        parts.extend(["", "## Verification (user-recorded)"])
        for e in evidence:
            scope = (f"criterion #{e['criterion']}" if "criterion" in e else "task-wide") if linked else ""
            label = f" ({scope})" if scope else ""
            target = f" (revision `{e['revision']}`)" if "revision" in e else ""
            parts.append(f"- {e['at']} [{e['result']}]{label}{target}: {md(e['summary'])}")
    if task.get("progress"):
        parts.extend(["", "## Recorded progress (historical, not live)"])
        parts.extend(f"- {progress_text(entry)}" for entry in task["progress"])
    parts.extend(feedback_lines(task))
    if task.get("questions"):
        parts.extend(["", "## Human decisions (user-entered records, not approvals)"])
        for n, entry in enumerate(task["questions"], 1):
            status = "answered" if "answer" in entry else "pending"
            parts.append(f"- #{n} [{status}] {entry['asked_at']}: {md(entry['question'])}")
            if "answer" in entry:
                parts.append(f"  - {entry['answered_at']}: {md(entry['answer'])}")
    if task.get("reviews"):
        parts.extend(["", "## Review decisions (user-recorded)"])
        for r in task["reviews"]:
            target = f" (revision `{r['revision']}`)" if "revision" in r else ""
            parts.append(f"- {r['at']} [{r['decision']}]{target}: {md(r['summary'])}")
    return "\n".join(parts)


def main():
    p = argparse.ArgumentParser(description="Store tasks locally and print Markdown handoffs.")
    p.add_argument("--workspace", "-w", required=True, type=Path, metavar="DIR",
                   help="directory containing private workspace data (required)")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="initialize once, without replacing existing data")
    commands.add_parser("doctor", help="validate workspace records without changing them",
                        description="Check the marker and every task record. Write artifacts are "
                                    "reported by name only; never remove a lock until its worker has stopped.")
    add = commands.add_parser("add", help="add a ready task under a unique ID")
    add.add_argument("id", metavar="ID")
    add.add_argument("--title", required=True)
    add.add_argument("--context", metavar="TEXT", help="optional background or scope for the handoff (1–1000 printable characters, set at creation)")
    add.add_argument("--accept", metavar="CRITERION", action="append", required=True,
                     help="acceptance criterion (repeatable)")
    status = commands.add_parser("status", help="show recorded workspace status in Markdown (read-only, not live activity)")
    status.add_argument("--json", action="store_true", help="print recorded workspace status as version 1 JSON")
    listing = commands.add_parser("list", help="list ID, state and title in ID order")
    listing.add_argument("--json", action="store_true", help="print filtered task summaries as version 1 JSON")
    listing.add_argument("--state", choices=NEXT, help="only include this state")
    listing.add_argument("--role", choices=ROLES, help="role to filter (requires --assignee)")
    listing.add_argument("--assignee", metavar="LABEL", help="exact label to match (requires --role)")
    assign = commands.add_parser("assign", help="set or clear a local role label on an unfinished task")
    assign.add_argument("id", metavar="ID")
    assign.add_argument("--role", choices=ROLES, required=True)
    choice = assign.add_mutually_exclusive_group(required=True)
    choice.add_argument("--name", metavar="LABEL", help="printable local label of 1–80 characters")
    choice.add_argument("--clear", action="store_true", help="remove this role's label")
    claim = commands.add_parser("claim", help="assign an executor and start one ready task atomically")
    claim.add_argument("id", metavar="ID")
    claim.add_argument("--executor", required=True, metavar="LABEL",
                       help="printable local label; must match any designated executor")
    release = commands.add_parser("release", help="return a stopped executor's in-progress task to ready",
                                  description="Return work to ready only after its executor has stopped. "
                                              "This does not stop a worker or cancel its work.")
    release.add_argument("id", metavar="ID")
    release.add_argument("--executor", required=True, metavar="LABEL", help="exact current executor label")
    feedbacks = commands.add_parser("feedbacks", help="list recorded process feedback across tasks (read-only)")
    feedbacks.add_argument("--from", dest="source", metavar="LABEL", help="match an exact source label")
    feedbacks.add_argument("--json", action="store_true", help="print version 1 feedback records")
    pending = feedbacks.add_mutually_exclusive_group()
    pending.add_argument("--awaiting-result", action="store_true", help="only planned trials without a recorded assessment")
    pending.add_argument("--unresolved", action="store_true", help="only feedback without a recorded decision")
    outcome = commands.add_parser("feedback-outcome", help="record a trial plan or decline; does not apply the suggestion")
    outcome.add_argument("id", metavar="ID")
    outcome.add_argument("--number", type=int, required=True, metavar="N", help="stable feedback number within the task")
    outcome.add_argument("--decision", choices=FEEDBACK_DECISIONS, required=True)
    outcome.add_argument("--summary", required=True, help="one-line reason for the decision")
    trial = commands.add_parser("feedback-result", help="record one self-reported trial result; runs no experiment")
    trial.add_argument("id", metavar="ID")
    trial.add_argument("--number", type=int, required=True, metavar="N", help="number of feedback with a try decision")
    trial.add_argument("--result", choices=TRIAL_RESULTS, required=True)
    trial.add_argument("--summary", required=True, help="observed effect of the trial (one line)")
    feedback = commands.add_parser("feedback", help="record a process observation and suggestion (not approval)")
    feedback.add_argument("id", metavar="ID")
    feedback.add_argument("--from", dest="source", required=True, metavar="LABEL", help="unauthenticated source label")
    feedback.add_argument("--observation", required=True, metavar="TEXT", help="what was observed in the process")
    feedback.add_argument("--suggestion", required=True, metavar="TEXT", help="suggested improvement (record only)")
    progress = commands.add_parser("progress", help="record a progress note, not evidence or live activity")
    progress.add_argument("id", metavar="ID")
    progress.add_argument("--executor", required=True, metavar="LABEL", help="exact current executor label")
    progress.add_argument("--summary", required=True, help="short single-line progress report")
    queue = commands.add_parser("queue", help="list tasks in review with per-criterion result counts (read-only)")
    queue.add_argument("--json", action="store_true", help="print a versioned JSON snapshot instead of text")
    move = commands.add_parser("transition", help="move one task to its next state")
    move.add_argument("id", metavar="ID")
    move.add_argument("state", choices=NEXT)
    move.add_argument("--revision", metavar="COMMIT",
                      help="in_review only: label this submission with a full 40/64-digit hex Git ID (not verified)")
    evidence = commands.add_parser("evidence", help="record a verification result without running checks")
    evidence.add_argument("id", metavar="ID")
    evidence.add_argument("--result", required=True, choices=RESULTS)
    evidence.add_argument("--criterion", type=int, metavar="N",
                          help="link to one acceptance criterion by its one-based number")
    evidence.add_argument("--revision", metavar="COMMIT",
                          help="full 40/64-digit hex Git ID tested; omit for unlabelled work only")
    evidence.add_argument("--summary", required=True, help="short single-line verification note")
    decisions = commands.add_parser("decisions", help="list pending human questions by task ID (read-only)")
    decisions.add_argument("--json", action="store_true", help="print pending questions as version 1 JSON")
    decision = commands.add_parser("decision", help="record a question or answer locally; does not change state")
    decision.add_argument("id", metavar="ID")
    action = decision.add_mutually_exclusive_group(required=True)
    action.add_argument("--ask", metavar="QUESTION", help="open one question on an unfinished task")
    action.add_argument("--answer", metavar="ANSWER", help="record the answer to the numbered pending question")
    decision.add_argument("--number", type=int, metavar="N", help="pending question number; required with --answer")
    review = commands.add_parser("review", help="record a decision and complete or return a task in review")
    review.add_argument("id", metavar="ID")
    review.add_argument("--decision", required=True, choices=DECISIONS)
    review.add_argument("--expect-revision", metavar="COMMIT",
                        help="record only if the submitted revision matches this full 40/64-digit hex Git ID")
    review.add_argument("--summary", required=True, help="short single-line review note")
    inspect = commands.add_parser("inspect", help="print a versioned single-task JSON snapshot (read-only)")
    inspect.add_argument("id", metavar="ID")
    inspect.add_argument("--json", action="store_true", required=True, help="output the version 1 JSON contract")
    view = commands.add_parser("handoff", aliases=["show"], help="print one task as Markdown")
    view.add_argument("id", metavar="ID")
    view.add_argument("--brief", action="store_true",
                      help="show criteria, pending question, latest human answer and review, without full histories (read-only)")
    checklist = commands.add_parser("checklist", help="summarize user-recorded results per criterion (read-only)")
    checklist.add_argument("id", metavar="ID")
    args = p.parse_args()
    try:
        output = run(args)
    except (WorkspaceError, OSError) as exc:
        p.exit(1, f"error: {exc}\n")
    print(output)


if __name__ == "__main__":
    main()
