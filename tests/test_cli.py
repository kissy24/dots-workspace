import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "dots.py"


class WorkspaceCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "selected"

    def call(self, *args, ok=True):
        p = subprocess.run([sys.executable, str(CLI), "-w", str(self.root), *args],
                           capture_output=True, encoding="utf-8", timeout=10)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stderr, "")
        else:
            self.assertNotEqual(p.returncode, 0)
            self.assertNotIn("Traceback", p.stderr)
            self.assertEqual(p.stdout, "")
        return p

    def add(self, key, title="日本語のサンプル", *extra, **opts):
        return self.call("add", key, "--title", title, "--accept", "初回に確認する", *extra, **opts)

    def consume(self, data, ok=True):
        p = subprocess.run([sys.executable, str(CLI.parent / "examples/review_candidates.py")],
                           input=data, capture_output=True, encoding="utf-8", timeout=10)
        if ok:
            self.assertEqual((p.returncode, p.stderr), (0, ""))
        else:
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(p.stdout, "")
            self.assertIn("Invalid queue:", p.stderr)
            self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def test_doctor_missing_marker_and_legacy_record(self):
        error = self.call("doctor", ok=False)
        self.assertIn("workspace not initialized", error.stderr)
        self.assertFalse(self.root.exists())
        self.call("init")
        self.assertEqual(self.call("doctor").stdout, "Task records: 0 valid, 0 invalid.\n")
        self.add("legacy")
        store = self.root / ".dots-workspace"
        original = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in store.iterdir()}
        self.assertEqual(self.call("doctor").stdout, "Task records: 1 valid, 0 invalid.\n")
        self.assertEqual(original, {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in store.iterdir()})
        marker = store / "workspace.json"
        marker.write_text('{"version":1,"kind":"wrong"}')
        (store / "task-broken.json").write_text("broken")
        err = self.call("doctor", ok=False).stderr
        self.assertIn("invalid workspace marker", err)
        self.assertNotIn("task-broken", err)

    def test_doctor_reports_all_invalid_files_in_order(self):
        self.call("init")
        self.add("ok")
        store = self.root / ".dots-workspace"
        (store / "task-z.json").write_text("not json")
        (store / "task-a.json").write_text('{"version":1,"id":"a","state":"unknown"}')
        (store / ".transition-ok.lock").write_bytes(b"private")
        err = self.call("doctor", ok=False).stderr
        self.assertIn("1 valid, 2 invalid", err)
        self.assertLess(err.index("task-a.json"), err.index("task-z.json"))
        self.assertIn("invalid task identity or state", err)
        self.assertIn("unreadable JSON", err)
        self.assertIn(".transition-ok.lock", err)
        self.assertNotIn("private", err)

    def test_doctor_warns_only_about_observed_artifact_names(self):
        self.call("init")
        store = self.root / ".dots-workspace"
        names = [".draft-x", ".transition-x.lock", ".transition-INVALID.lock", "other"]
        for name in names:
            (store / name).mkdir()
            (store / name / "task-bad.json").write_text("private")
        out = self.call("doctor").stdout
        self.assertIn("0 valid, 0 invalid", out)
        self.assertIn("2 write artifact(s)", out)
        self.assertLess(out.index(".draft-x"), out.index(".transition-x.lock"))
        self.assertNotIn("INVALID", out)
        self.assertNotIn("task-bad", out)
        self.assertIn("worker status is unknown", out)
        for name in names:
            self.assertEqual((store / name / "task-bad.json").read_text(), "private")

    def test_doctor_rejects_symlinks_without_validating_their_targets(self):
        self.call("init")
        self.add("link")
        store = self.root / ".dots-workspace"
        record = store / "task-link.json"
        target = self.root.parent / "outside.json"
        record.rename(target)
        data = target.read_bytes()
        try:
            record.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(str(exc))
        (store / ".draft-link").symlink_to(target)
        err = self.call("doctor", ok=False).stderr
        self.assertIn("0 valid, 1 invalid", err)
        self.assertIn("not a regular workspace file", err)
        self.assertIn(".draft-link", err)
        self.assertTrue(record.is_symlink())
        self.assertEqual(target.read_bytes(), data)
        marker = store / "workspace.json"
        outside_marker = self.root.parent / "marker"
        marker.rename(outside_marker)
        marker.symlink_to(outside_marker)
        self.assertIn("not a regular workspace file", self.call("doctor", ok=False).stderr)

    def test_doctor_escapes_control_characters(self):
        self.call("init")
        store = self.root / ".dots-workspace"
        name = "task-evil\nname.json"
        try:
            (store / name).write_text("broken")
        except OSError as exc:
            self.skipTest(str(exc))
        err = self.call("doctor", ok=False).stderr
        self.assertIn(json.dumps(name), err)
        self.assertNotIn(name, err)

    def test_trial_results_and_pending_filter(self):
        self.call("init")
        self.add("t")
        self.call("claim", "t", "--executor", "worker")
        for source in ("A", "B", "A", "B", "A"):
            self.call("feedback", "t", "--from", source, "--observation", "obs", "--suggestion", "idea")
        self.call("release", "t", "--executor", "worker")
        for n, decision in ((1, "try"), (2, "try"), (4, "decline"), (5, "try")):
            self.call("feedback-outcome", "t", "--number", str(n), "--decision", decision, "--summary", "why")
        def selected(*flags):
            return [r["number"] for r in json.loads(self.call("feedbacks", "--json", *flags).stdout)["feedback"]]
        self.assertEqual(selected("--awaiting-result", "--from", " A "), [1, 5])
        self.assertEqual(selected("--unresolved"), [3])
        self.call("feedbacks", "--awaiting-result", "--unresolved", ok=False)
        baseline = self.call("feedbacks", "--json").stdout
        result = ("feedback-result", "t", "--number")
        self.call(*result, "1", "--result", "helped", "--summary", "fewer corrections")
        self.assertEqual(json.loads(self.call("inspect", "t", "--json").stdout)["task"]["state"], "ready")
        for state in ("in_progress", "in_review", "done"):
            self.call("transition", "t", state)
        snapshot = self.call("inspect", "t", "--json").stdout
        self.call(*result, "2", "--result", "not-helped", "--summary", "unchanged")
        self.call(*result, "5", "--result", "inconclusive", "--summary", "sample <small>")
        self.assertEqual(selected("--awaiting-result"), [])
        self.assertEqual(baseline, self.call("feedbacks", "--json").stdout)
        self.assertEqual(snapshot, self.call("inspect", "t", "--json").stdout)
        for command in (("feedbacks",), ("handoff", "t"), ("handoff", "t", "--brief")):
            output = self.call(*command).stdout
            self.assertIn("inconclusive", output)
            self.assertIn("sample &lt;small&gt;", output)
            if "--brief" not in command:
                self.assertIn("fewer corrections", output)
                self.assertIn("not-helped", output)

    def test_trial_result_validation_and_single_writer(self):
        self.call("init")
        self.add("t")
        self.call("claim", "t", "--executor", "w")
        for i in range(3):
            self.call("feedback", "t", "--from", "r", "--observation", "obs", "--suggestion", "idea")
        self.call("feedback-outcome", "t", "--number", "2", "--decision", "decline", "--summary", "no")
        self.call("feedback-outcome", "t", "--number", "3", "--decision", "try", "--summary", "yes")
        path = self.root / ".dots-workspace/task-t.json"
        original = path.read_bytes()
        command = ("feedback-result", "t", "--number")
        for n, result, message in ((0, "helped", "ok"), (4, "helped", "ok"), (1, "helped", "ok"),
                                   (2, "helped", "ok"), (3, "other", "ok"), (3, "helped", "  ")):
            self.call(*command, str(n), "--result", result, "--summary", message, ok=False)
        cmd = (*command, "3", "--result", "helped", "--summary")
        lock = path.parent / ".transition-t.lock"
        lock.mkdir()
        self.assertIn("busy", self.call(*cmd, "test", ok=False).stderr)
        lock.rmdir()
        self.assertEqual(path.read_bytes(), original)
        def attempt(i):
            return subprocess.run([sys.executable, str(CLI), "-w", str(self.root), *cmd, str(i)],
                                  capture_output=True, text=True, timeout=10)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(attempt, range(4)))
        winners = [i for i, r in enumerate(responses) if r.returncode == 0]
        self.assertEqual(len(winners), 1)
        saved = path.read_bytes()
        data = json.loads(saved)
        trial = data["feedback"][2]["outcome"].pop("trial")
        self.assertEqual(data, json.loads(original))
        self.assertEqual(trial["summary"], str(winners[0]))
        self.assertRegex(trial["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.call(*cmd, "replacement", ok=False)
        self.assertEqual(path.read_bytes(), saved)
        for i, bad in ((1, trial), (2, None), (2, {**trial, "at": "now"}), (2, {**trial, "result": "invalid"})):
            corrupt = json.loads(original)
            corrupt["feedback"][i]["outcome"]["trial"] = bad
            path.write_text(json.dumps(corrupt))
            self.call("feedbacks", "--awaiting-result", "--json", ok=False)

    def test_feedback_outcome_preserves_state_and_json_contract(self):
        self.call("init")
        self.add("t")
        self.call("claim", "t", "--executor", "w")
        for name in ("one", "two", "one"):
            self.call("feedback", "t", "--from", name, "--observation", "obs", "--suggestion", "idea")
        self.call("release", "t", "--executor", "w")
        baseline = self.call("feedbacks", "--json").stdout
        snapshot = self.call("inspect", "t", "--json").stdout
        cmd = ("feedback-outcome", "t", "--number")
        self.call(*cmd, "1", "--decision", "decline", "--summary", "out of scope")
        self.assertEqual(self.call("inspect", "t", "--json").stdout, snapshot)
        for state in ("in_progress", "in_review", "done"):
            self.call("transition", "t", state)
        self.call(*cmd, "3", "--decision", "try", "--summary", "try <small>")
        self.assertEqual(baseline, self.call("feedbacks", "--json").stdout)
        def pending(*flags):
            return json.loads(self.call("feedbacks", "--unresolved", "--json", *flags).stdout)["feedback"]
        self.assertEqual(pending(), [json.loads(baseline)["feedback"][1]])
        self.assertEqual(pending("--from", "one"), [])
        for view in (self.call("handoff", "t", "--brief").stdout, self.call("feedbacks").stdout):
            self.assertIn("#3", view)
            self.assertIn("try &lt;small&gt;", view)
        self.assertNotIn("out of scope", self.call("handoff", "t", "--brief").stdout)
        self.assertIn("out of scope", self.call("handoff", "t").stdout)

    def test_feedback_outcome_invalid_or_busy_leaves_record_intact(self):
        self.call("init")
        self.add("t")
        cmd = ("feedback-outcome", "t")
        self.call(*cmd, "--number", "1", "--decision", "try", "--summary", "later", ok=False)
        self.call("transition", "t", "in_progress")
        self.call("feedback", "t", "--from", "r", "--observation", "obs", "--suggestion", "idea")
        path = self.root / ".dots-workspace/task-t.json"
        original = path.read_bytes()
        for n, d, msg in ((0, "try", "ok"), (2, "try", "ok"), (-1, "decline", "ok"),
                          (1, "apply", "ok"), (1, "try", "  "), (1, "try", "A" * 1001)):
            self.call(*cmd, "--number", str(n), "--decision", d, "--summary", msg, ok=False)
        self.call(*cmd, "--number", "1", "--decision", "try", ok=False)
        lock = path.parent / ".transition-t.lock"
        lock.mkdir()
        self.assertIn("busy", self.call(*cmd, "--number", "1", "--decision", "try",
                                        "--summary", "reason", ok=False).stderr)
        lock.rmdir()
        self.assertEqual(path.read_bytes(), original)
        for invalid in (None, {"decision": "apply"}, {"decision": "try", "at": "yesterday", "summary": "why"}):
            task = json.loads(original)
            task["feedback"][0]["outcome"] = invalid
            path.write_text(json.dumps(task))
            self.call("feedbacks", "--json", ok=False)

    def test_feedback_outcome_competing_writers_cannot_replace_decision(self):
        self.call("init")
        self.add("t")
        self.call("transition", "t", "in_progress")
        self.call("feedback", "t", "--from", "r", "--observation", "obs", "--suggestion", "idea")
        cmd = ("feedback-outcome", "t", "--number", "1", "--decision", "try", "--summary")
        def attempt(i):
            return subprocess.run([sys.executable, str(CLI), "-w", str(self.root), *cmd, str(i)],
                                  capture_output=True, text=True, timeout=10)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(attempt, range(4)))
        wins = [i for i, res in enumerate(results) if res.returncode == 0]
        self.assertEqual(len(wins), 1)
        path = self.root / ".dots-workspace/task-t.json"
        saved = path.read_bytes()
        outcome = json.loads(saved)["feedback"][0]["outcome"]
        self.assertEqual(outcome["summary"], str(wins[0]))
        self.assertRegex(outcome["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertIn("already", self.call(*cmd, "new", ok=False).stderr)
        self.assertEqual(path.read_bytes(), saved)

    def test_feedbacks_sorted_filtered_historical_records(self):
        self.call("init")
        for key in ("z", "a", "legacy"):
            self.add(key)
        def record(key, name):
            self.call("feedback", key, "--from", name, "--observation", "<observed>",
                      "--suggestion", "*try*")
        self.call("claim", "z", "--executor", "worker")
        record("z", "評価<1>")
        self.call("release", "z", "--executor", "worker")
        self.call("transition", "a", "in_progress")
        record("a", "other")
        for state in ("in_review", "done"):
            self.call("transition", "a", state)
        record("a", "評価<1>")
        store = self.root / ".dots-workspace"
        def snapshot():
            return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in store.iterdir()}
        before = snapshot()
        entries = []
        for key in ("a", "z"):
            for n, rec in enumerate(json.loads(before[f"task-{key}.json"][0])["feedback"], 1):
                entries.append({"task_id": key, "number": n, **rec})
        def report(*flags):
            return json.loads(self.call("feedbacks", "--json", *flags).stdout)
        self.assertEqual(report(), {"version": 1, "feedback": entries})
        self.assertEqual([e["state"] for e in entries], ["in_progress", "done", "in_progress"])
        self.assertEqual(report("--from", " 評価<1> ")["feedback"], entries[1:])
        self.assertEqual(report("--from", "Other")["feedback"], [])
        view = self.call("feedbacks", "--from", "評価<1>").stdout
        self.assertIn("not instructions", view)
        self.assertLess(view.index("`a` #2"), view.index("`z` #1"))
        for escaped in ("評価&lt;1&gt;", "&lt;observed&gt;", r"\*try\*"):
            self.assertIn(escaped, view)
        self.assertEqual(snapshot(), before)

    def test_feedbacks_empty_invalid_and_corrupt(self):
        self.call("init")
        self.assertEqual(json.loads(self.call("feedbacks", "--json").stdout), {"version": 1, "feedback": []})
        self.assertIn("(no feedback)", self.call("feedbacks").stdout)
        self.call("feedbacks", "--from", " ", ok=False)
        self.add("a")
        self.call("claim", "a", "--executor", "worker")
        self.call("feedback", "a", "--from", "reviewer", "--observation", "obs", "--suggestion", "try")
        path = self.root / ".dots-workspace/task-z.json"
        path.write_bytes(b"{")
        for flags in ((), ("--json", "--from", "reviewer")):
            self.call("feedbacks", *flags, ok=False)
        self.assertEqual(path.read_bytes(), b"{")

    def test_feedback_during_work_and_after_completion(self):
        self.call("init")
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        cmd = ("feedback", "sample", "--from", " 評価<1> ", "--observation")
        self.assertNotIn("feedback", self.call("handoff", "sample").stdout)
        self.call(*cmd, "not started", "--suggestion", "wait", ok=False)
        for n, state in enumerate(("in_progress", "in_review", "done"), 1):
            self.call("transition", "sample", state)
            before = json.loads(path.read_bytes())
            snapshot = self.call("inspect", "sample", "--json").stdout
            self.call(*cmd, f"observed <{n}>", "--suggestion", f"*try {n}*")
            after = json.loads(path.read_bytes())
            records = after.pop("feedback")
            self.assertEqual(records[:-1], before.pop("feedback", []))
            self.assertEqual(after, before)
            self.assertEqual(records[-1]["state"], state)
            self.assertEqual(records[-1]["source"], "評価<1>")
            self.assertRegex(records[-1]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertEqual(self.call("inspect", "sample", "--json").stdout, snapshot)
        raw = path.read_bytes(), path.stat().st_mtime_ns
        full = self.call("handoff", "sample").stdout
        brief = self.call("handoff", "sample", "--brief").stdout
        self.assertEqual(raw, (path.read_bytes(), path.stat().st_mtime_ns))
        for view in (full, brief):
            self.assertIn("not instructions, evidence or approval", view)
            self.assertIn("[done] From: 評価&lt;1&gt;", view)
            self.assertIn("observed &lt;3&gt;", view)
            self.assertIn(r"\*try 3\*", view)
        self.assertIn("observed &lt;1&gt;", full)
        self.assertNotIn("observed &lt;2&gt;", brief)
        self.assertNotIn("observed &lt;1&gt;", brief)

    def test_feedback_rejections_and_invalid_stored_record(self):
        self.call("init")
        self.add("sample")
        self.call("transition", "sample", "in_progress")
        path = self.root / ".dots-workspace/task-sample.json"
        def record(source="test", observation="obs", suggestion="try", ok=False):
            return self.call("feedback", "sample", "--from", source, "--observation", observation,
                             "--suggestion", suggestion, ok=ok)
        before = path.read_bytes()
        for args in ((" " ,), ("x" * 81,), ("test", "a\nb"), ("test", "a", "x" * 1001)):
            record(*args)
            self.assertEqual(path.read_bytes(), before)
        lock = path.parent / ".transition-sample.lock"
        lock.mkdir()
        self.assertIn("busy", record().stderr)
        lock.rmdir()
        record(ok=True)
        task = json.loads(path.read_bytes())
        good = task["feedback"][0]
        for bad in ([good] * 100, [dict(good, state="ready")], [dict(good, source=None)],
                    [dict(good, at="invalid")], [dict(good, observation="")], {}, [None]):
            task["feedback"] = bad
            path.write_text(json.dumps(task))
            before = path.read_bytes()
            record()
            self.assertEqual(path.read_bytes(), before)
            if len(bad) != 100:
                self.call("handoff", "sample", ok=False)

    def test_feedback_concurrent_writes_preserve_each_success(self):
        self.call("init")
        self.add("sample")
        self.call("transition", "sample", "in_progress")
        def attempt(i):
            args = [sys.executable, str(CLI), "-w", str(self.root), "feedback", "sample",
                    "--from", "tester", "--observation", f"item{i}", "--suggestion", "try"]
            p = subprocess.run(args, capture_output=True, text=True, timeout=10)
            if p.returncode:
                self.assertIn("busy", p.stderr)
            return p.returncode
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(attempt, range(4)))
        expected = sorted(f"item{i}" for i, rc in enumerate(outcomes) if rc == 0)
        self.assertTrue(expected)
        task = json.loads((self.root / ".dots-workspace/task-sample.json").read_bytes())
        self.assertEqual(expected, sorted(r["observation"] for r in task["feedback"]))

    def test_context_round_trip_in_handoffs_only(self):
        self.call("init")
        self.add("sample")
        store = self.root / ".dots-workspace"
        path = store / "task-sample.json"
        legacy = path.read_bytes()
        self.assertNotIn("context", json.loads(legacy))
        views = [("handoff", "sample"), ("show", "sample", "--brief")]
        old = [self.call(*args).stdout for args in views]
        reports = [("inspect", "sample", "--json"), ("list", "--json"), ("status", "--json")]
        structures = [self.call(*args).stdout for args in reports]
        # Recreate the same task in a fresh workspace so a byte comparison detects
        # any incidental output change besides the context section.
        self.root = self.root.parent / "context-workspace"
        self.call("init")
        literal = "@absent.txt <limit> *text*"
        rendered = "\n## Task context (user-entered)\n@absent\\.txt &lt;limit&gt; \\*text\\*\n"
        self.add("sample", "日本語のサンプル", "--context", " " + literal + " ")
        path = self.root / ".dots-workspace" / "task-sample.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["context"], literal)
        for args, baseline in zip(views, old):
            result = self.call(*args).stdout
            self.assertEqual(result.count(rendered), 1)
            self.assertEqual(result.replace(rendered, ""), baseline)
        self.assertEqual([self.call(*args).stdout for args in reports], structures)
        before = path.read_bytes()
        self.add("sample", "Other", "--context", "replacement", ok=False)
        self.assertEqual(path.read_bytes(), before)
        self.call("claim", "sample", "--executor", "worker")
        self.assertIn(rendered, self.call("handoff", "sample", "--brief").stdout)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["context"], literal)

    def test_context_bounds_and_invalid_stored_value(self):
        self.call("init")
        for value in ("", "   ", "two\nlines", "\tbad", "x" * 1001):
            self.assertIn("context", self.add("invalid", "title", "--context", value, ok=False).stderr)
        store = self.root / ".dots-workspace"
        self.assertEqual(list(store.glob("task-*.json")), [])
        self.add("limit", "title", "--context", "日" * 1000)
        path = store / "task-limit.json"
        task = json.loads(path.read_bytes())
        task["context"] = None
        path.write_text(json.dumps(task), encoding="utf-8")
        before = path.read_bytes()
        self.assertIn("context", self.call("transition", "limit", "in_progress", ok=False).stderr)
        self.assertEqual(path.read_bytes(), before)

    def test_status_json_combines_open_work_and_all_pending_decisions(self):
        self.call("init")
        counts = dict.fromkeys(("ready", "in_progress", "in_review", "done"), 0)
        def report():
            return json.loads(self.call("status", "--json").stdout)
        self.assertEqual(report(), {"version": 1, "state_counts": counts, "tasks": [], "pending_decisions": []})
        for key in ("z", "x", "b", "a"):
            self.add(key)
        self.call("claim", "x", "--executor", "old")
        for msg in ("old update", "日本語の報告"):
            self.call("progress", "x", "--executor", "old", "--summary", msg)
        self.call("release", "x", "--executor", "old")
        self.call("claim", "x", "--executor", "new")
        for key in ("a", "z"):
            self.call("decision", key, "--ask", "続けますか？")
        for key in ("z", "b"):
            self.call("transition", key, "in_progress")
            self.call("transition", key, "in_review", "--revision", "b" * 40)
        self.call("evidence", "b", "--criterion", "1", "--revision", "a" * 40,
                  "--result", "pass", "--summary", "other submission")
        self.call("transition", "z", "done")
        store = self.root / ".dots-workspace"
        def files():
            return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in store.iterdir()}
        before = files()
        progress = json.loads(before["task-x.json"][0])["progress"][-1]
        expected = [{**t, "latest_progress": progress if t["id"] == "x" else None}
                    for t in json.loads(self.call("list", "--json").stdout)["tasks"] if t["state"] != "done"]
        result = report()
        self.assertEqual(result, {"version": 1, "state_counts": dict.fromkeys(counts, 1),
                                  "tasks": expected, "pending_decisions":
                                      json.loads(self.call("decisions", "--json").stdout)["decisions"]})
        self.assertEqual([t["id"] for t in result["tasks"]], ["a", "b", "x"])
        self.assertEqual(result["tasks"][1]["counts"]["unverified"], 1)
        self.assertEqual([q["task_id"] for q in result["pending_decisions"]], ["a", "z"])
        self.assertEqual(files(), before)

    def test_status_json_does_not_emit_partial_results_on_corruption(self):
        self.call("init")
        self.add("a")
        self.add("z")
        p = self.root / ".dots-workspace/task-z.json"
        p.write_bytes(b"{")
        self.call("status", "--json", ok=False)
        self.assertEqual(p.read_bytes(), b"{")

    def test_progress_legacy_and_history_after_executor_change(self):
        self.call("init")
        self.add("sample")
        self.call("claim", "sample", "--executor", "dev*")
        def report(msg):
            self.call("progress", "sample", "--executor", " dev* ", "--summary", msg)
        before = self.call("inspect", "sample", "--json").stdout
        report("First report")
        report("Updated <text>")
        self.assertEqual(self.call("inspect", "sample", "--json").stdout, before)
        self.call("release", "sample", "--executor", "dev*")
        self.call("claim", "sample", "--executor", "other")
        history = self.call("handoff", "sample").stdout
        self.assertLess(history.index("First report"), history.index("Updated &lt;text&gt;"))
        for cmd in (("handoff", "sample", "--brief"), ("status",)):
            text = self.call(*cmd).stdout
            self.assertIn("historical, not live", text)
            self.assertIn(r"(dev\*): Updated &lt;text&gt;", text)
            self.assertRegex(text, r"T\d\d:\d\d:\d\dZ")
            self.assertNotIn("First report", text)
            self.assertIn("executor: other", text)

    def test_progress_rejections_and_limit_do_not_mutate(self):
        self.call("init")
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        def reject(label="dev", msg="note"):
            before = path.read_bytes()
            self.call("progress", "sample", "--executor", label, "--summary", msg, ok=False)
            self.assertEqual(path.read_bytes(), before)
        reject()
        self.call("transition", "sample", "in_progress")
        reject()
        self.call("assign", "sample", "--role", "executor", "--name", "dev")
        reject("Dev")
        reject(msg="multi\nline")
        reject(msg="x" * 1001)
        data = json.loads(path.read_bytes())
        data["progress"] = [{"at": "2026-01-01T00:00:00Z", "executor": "old", "summary": "saved"}] * 99
        path.write_text(json.dumps(data), encoding="utf-8")
        self.call("progress", "sample", "--executor", "dev", "--summary", "hundredth")
        self.assertEqual(len(json.loads(path.read_bytes())["progress"]), 100)
        reject()
        self.call("transition", "sample", "in_review")
        reject()
        self.call("transition", "sample", "done")
        reject()
        data["progress"] = [{}]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.call("status", ok=False)

    def test_competing_progress_reports_do_not_lose_successes(self):
        self.call("init")
        self.add("sample")
        self.call("claim", "sample", "--executor", "dev")
        base = [sys.executable, str(CLI), "-w", str(self.root), "progress", "sample",
                "--executor", "dev", "--summary"]
        notes = [f"update {n}" for n in range(4)]
        procs = [subprocess.Popen(base + [note], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  encoding="utf-8") for note in notes]
        retries = []
        for note, proc in zip(notes, procs):
            out, err = proc.communicate(timeout=10)
            if proc.returncode != 0:
                self.assertIn("busy", err)
                self.assertEqual(out, "")
                retries.append(note)
        for note in retries:
            self.call("progress", "sample", "--executor", "dev", "--summary", note)
        task = json.loads((self.root / ".dots-workspace/task-sample.json").read_bytes())
        self.assertCountEqual([report["summary"] for report in task["progress"]], notes)
        self.assertEqual(task["state"], "in_progress")

    def test_status_reports_questions_work_and_revision_scoped_review(self):
        self.call("init")
        for key in ("z", "r", "d", "a", "b"):
            self.add(key, f"<title {key}>", "--accept", "Another")
        self.call("claim", "z", "--executor", "dev*")
        self.call("assign", "z", "--role", "reviewer", "--name", "<reviewer>")
        for key in ("d", "r", "b"):
            self.call("transition", key, "in_progress")
            target = ("--revision", "b" * 40) if key == "r" else ()
            self.call("transition", key, "in_review", *target)
        self.call("decision", "d", "--ask", "Keep <old>?")
        self.call("transition", "d", "done")
        self.call("decision", "a", "--ask", "Answered question?")
        self.call("decision", "a", "--answer", "Old answer", "--number", "1")
        self.call("decision", "a", "--ask", "Now?")
        for rev, result, number in (("a", "pass", "1"), ("b", "fail", "1"), ("a", "pass", "2")):
            self.call("evidence", "r", "--revision", rev * 40, "--criterion", number,
                      "--result", result, "--summary", "Test")
        self.call("evidence", "b", "--criterion", "1", "--result", "not-run", "--summary", "Later")
        store = self.root / ".dots-workspace"
        def snapshot():
            return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in store.iterdir()}
        before = snapshot()
        report = self.call("status").stdout
        self.assertEqual(report, self.call("status").stdout)
        self.assertEqual(before, snapshot())
        self.assertIn("ready=1 in_progress=1 in_review=2 done=1", report)
        self.assertIn("- `a` #2: Now?\n- `d` #1: Keep &lt;old&gt;?", report)
        self.assertNotIn("Answered question", report)
        self.assertNotIn("title d", report)
        work, reviews = report.split("## Ready and in progress")[1].split("## In review")
        self.assertLess(work.index("`a`"), work.index("`z`"))
        self.assertIn("executor: unassigned, reviewer: unassigned", work)
        self.assertIn(r"executor: dev\*, reviewer: &lt;reviewer&gt;", work)
        self.assertLess(reviews.index("`b`"), reviews.index("`r`"))
        self.assertIn("revision=unset; pass=0/2 fail=0 not-run=1 unverified=1", reviews)
        self.assertIn(f"revision=`{'b' * 40}`; pass=0/2 fail=1 not-run=0 unverified=1", reviews)
        self.assertNotIn("<title", report)

    def test_status_empty_and_corrupt(self):
        self.call("init")
        report = self.call("status").stdout
        self.assertIn("ready=0 in_progress=0 in_review=0 done=0", report)
        self.assertEqual(report.count("None."), 3)
        self.add("legacy")
        self.assertIn("`legacy`", self.call("status").stdout)
        bad = self.root / ".dots-workspace" / "task-z.json"
        bad.write_text("{", encoding="utf-8")
        self.call("status", ok=False)
        self.assertEqual(bad.read_text(encoding="utf-8"), "{")

    def test_decision_listing_and_handoffs_do_not_change_workflow(self):
        self.call("init")
        for key in ("z", "a", "legacy"):
            self.add(key)
        self.assertEqual(self.call("decisions").stdout, "(no pending decisions)\n")
        legacy = self.call("handoff", "legacy", "--brief").stdout
        snapshots = {cmd: self.call(*cmd).stdout for cmd in [
            ("inspect", "z", "--json"), ("list", "--json"), ("queue", "--json")]}
        for key in ("z", "a"):
            self.call("decision", key, "--ask", "Use <short> text?")
        self.assertEqual(self.call("decisions").stdout,
                         "a\t#1\tUse <short> text?\nz\t#1\tUse <short> text?\n")
        for opts in ((), ("--brief",)):
            self.assertIn("Use &lt;short&gt; text?", self.call("handoff", "z", *opts).stdout)
        for args, expected in snapshots.items():
            self.assertEqual(self.call(*args).stdout, expected)
        self.assertEqual(self.call("handoff", "legacy", "--brief").stdout, legacy)
        self.call("decision", "z", "--answer", "<yes>", "--number", "1")
        for state in ("in_progress", "in_review"):
            self.call("transition", "z", state)
        self.call("decision", "z", "--ask", "Follow up?")
        self.call("transition", "z", "done")
        self.call("decision", "z", "--answer", "No", "--number", "2")
        history = self.call("handoff", "z").stdout
        self.assertIn("State: done", history)
        for marker in ("#1 [answered]", "#2 [answered]", "&lt;yes&gt;"):
            self.assertIn(marker, history)
        self.assertIn("#2: Follow up?", self.call("handoff", "z", "--brief").stdout)
        self.assertEqual(self.call("decisions").stdout, "a\t#1\tUse <short> text?\n")
        self.call("decision", "z", "--ask", "another?", ok=False)

    def test_decisions_json_and_brief_close_the_handoff_loop(self):
        self.call("init")
        for key in ("z", "a", "legacy"):
            self.add(key)
        def decisions():
            return json.loads(self.call("decisions", "--json").stdout)
        self.assertEqual(decisions(), {"version": 1, "decisions": []})
        for n, question, answer in ((1, "Old question?", "Old answer"), (2, "Use <A>?", "Yes <A>")):
            self.call("decision", "z", "--ask", question)
            self.call("decision", "z", "--answer", answer, "--number", str(n))
        self.assertEqual(decisions()["decisions"], [])
        pending = '次は "B" ですか？'
        for key in ("z", "a"):
            self.call("decision", key, "--ask", pending)
        store = self.root / ".dots-workspace"
        def snapshot():
            return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in store.iterdir()}
        before = snapshot()
        expected = []
        for key, n in (("a", 1), ("z", 3)):
            stamp = json.loads(before[f"task-{key}.json"][1])["questions"][-1]["asked_at"]
            expected.append({"task_id": key, "number": n, "question": pending, "asked_at": stamp})
        self.assertEqual(decisions(), {"version": 1, "decisions": expected})
        brief = self.call("handoff", "z", "--brief").stdout
        for marker in ("#2: Use &lt;A&gt;?", "Answer: Yes &lt;A&gt;", "#3:"):
            self.assertIn(marker, brief)
        for marker in ("Old question?", "Old answer"):
            self.assertNotIn(marker, brief)
        self.assertEqual(before, snapshot())
        (store / "task-bad.json").write_text("not json")
        before = snapshot()
        self.call("decisions", "--json", ok=False)
        self.assertEqual(before, snapshot())

    def test_decision_rejections_leave_history_unchanged(self):
        self.call("init")
        self.add("a")
        path = self.root / ".dots-workspace/task-a.json"
        def reject(*opts):
            before = path.read_bytes()
            self.call("decision", "a", *opts, ok=False)
            self.assertEqual(path.read_bytes(), before)
        reject("--ask", "hey", "--number", "1")
        for value in ("", "a\nb", "x" * 1001):
            reject("--ask", value)
        self.call("decision", "a", "--ask", "first?")
        reject("--ask", "second?")
        reject("--answer", "yes")
        reject("--answer", "x" * 1001, "--number", "1")
        self.call("decision", "a", "--number", "1", "--answer", "yes")
        self.call("decision", "a", "--ask", "second?")
        reject("--number", "1", "--answer", "late")
        reject("--number", "3", "--answer", "early")
        self.call("decision", "a", "--number", "2", "--answer", "ok")
        obj = json.loads(path.read_text())
        obj["questions"] = obj["questions"] * 50
        path.write_text(json.dumps(obj))
        reject("--ask", "too many")
        obj["questions"][0].pop("answered_at")
        path.write_text(json.dumps(obj))
        self.call("decisions", ok=False)
        reject("--ask", "invalid history")

    def test_competing_decision_requests_and_answers(self):
        self.call("init")
        self.add("a")
        base = [sys.executable, str(CLI), "-w", str(self.root), "decision", "a"]
        for flag, opts in (("--ask", []), ("--answer", ["--number", "1"])):
            children = [subprocess.Popen(base + [flag, f"text {i}"] + opts,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(4)]
            results = [child.communicate(timeout=10) for child in children]
            self.assertEqual(sum(child.returncode == 0 for child in children), 1)
            for child, (stdout, stderr) in zip(children, results):
                if child.returncode:
                    self.assertEqual(stdout, b"")
                    self.assertNotIn(b"Traceback", stderr)
            winner = next(i for i, child in enumerate(children) if child.returncode == 0)
            entry, = json.loads((self.root / ".dots-workspace/task-a.json").read_text())["questions"]
            self.assertEqual(entry["question" if flag == "--ask" else "answer"], f"text {winner}")

    def test_release_after_rework_preserves_history_and_allows_reclaim(self):
        self.call("init")
        self.add("sample")
        self.call("claim", "sample", "--executor", "first")
        self.call("assign", "sample", "--role", "reviewer", "--name", "review-team")
        self.call("evidence", "sample", "--criterion", "1", "--revision", "a" * 40,
                  "--result", "fail", "--summary", "Missing empty state")
        self.call("transition", "sample", "in_review", "--revision", "a" * 40)
        self.call("review", "sample", "--decision", "request-changes", "--summary", "Try again")
        path = self.root / ".dots-workspace/task-sample.json"
        before = json.loads(path.read_text(encoding="utf-8"))
        self.call("transition", "sample", "ready", ok=False)
        self.call("release", "sample", "--executor", " first ")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {**before, "state": "ready", "assignees": {"reviewer": "review-team"}})
        self.call("claim", "sample", "--executor", "second")
        snapshot = path.read_bytes()
        self.call("release", "sample", "--executor", "first", ok=False)
        self.assertEqual(path.read_bytes(), snapshot)

    def test_release_rejections_leave_data_unchanged(self):
        self.call("init")
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        def reject(*opts):
            before = path.read_bytes()
            self.call("release", "sample", *opts, ok=False)
            self.assertEqual(path.read_bytes(), before)
        self.call("assign", "sample", "--role", "executor", "--name", "first")
        reject("--executor", "first")  # ready
        self.call("claim", "sample", "--executor", "first")
        reject()
        for label in ("First", "", "x" * 81):
            reject("--executor", label)
        lock = path.parent / ".transition-sample.lock"
        lock.mkdir()
        reject("--executor", "first")
        lock.rmdir()
        self.call("assign", "sample", "--role", "executor", "--clear")
        reject("--executor", "first")
        self.call("assign", "sample", "--role", "executor", "--name", "first")
        for state in ("in_review", "done"):
            self.call("transition", "sample", state)
            reject("--executor", "first")

    def test_competing_releases_have_one_winner(self):
        self.call("init")
        self.add("sample")
        self.call("claim", "sample", "--executor", "first")
        cmd = [sys.executable, str(CLI), "-w", str(self.root), "release", "sample", "--executor", "first"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: subprocess.run(cmd, capture_output=True, timeout=10), range(4)))
        self.assertEqual(sorted(p.returncode for p in results), [0, 1, 1, 1])
        task = json.loads(self.call("inspect", "sample", "--json").stdout)["task"]
        self.assertEqual((task["state"], task["assignees"]["executor"]), ("ready", None))

    def test_claim_updates_only_executor_and_state(self):
        self.call("init")
        self.add("sample")
        self.call("assign", "sample", "--role", "reviewer", "--name", "review-team")
        self.call("assign", "sample", "--role", "executor", "--name", "team-a")
        self.call("evidence", "sample", "--result", "not-run", "--summary", "Pending")
        path = self.root / ".dots-workspace/task-sample.json"
        before = json.loads(path.read_text(encoding="utf-8"))
        self.call("claim", "sample", "--executor", " team-a ")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {**before, "state": "in_progress"})

    def test_claim_rejections_leave_no_partial_update(self):
        self.call("init")
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        cmd = ("claim", "sample", "--executor")
        before = path.read_bytes()
        for name in (" ", "x" * 81, "two\nlines"):
            self.call(*cmd, name, ok=False)
            self.assertEqual(before, path.read_bytes())
        lock = path.parent / ".transition-sample.lock"
        lock.mkdir()
        self.assertIn("busy", self.call(*cmd, "team-a", ok=False).stderr)
        self.assertEqual(before, path.read_bytes())
        lock.rmdir()
        self.call("assign", "sample", "--role", "executor", "--name", "team-a")
        before = path.read_bytes()
        self.assertIn("different executor", self.call(*cmd, "Team-a", ok=False).stderr)
        self.assertEqual(before, path.read_bytes())
        for state in ("in_progress", "in_review", "done"):
            self.call("transition", "sample", state)
            before = path.read_bytes()
            self.call(*cmd, "team-a", ok=False)
            self.assertEqual(before, path.read_bytes())

    def test_competing_claims_only_winner_starts_legacy_task(self):
        self.call("init")
        for key, names in (("same", ["team-a"] * 4), ("different", list("abcd"))):
            self.add(key)
            cmd = [sys.executable, str(CLI), "-w", str(self.root), "claim", key, "--executor"]
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda name: subprocess.run([*cmd, name], capture_output=True,
                                                                     timeout=10), names))
            self.assertEqual(sorted(p.returncode for p in results), [0, 1, 1, 1])
            winner = next(name for name, p in zip(names, results) if p.returncode == 0)
            task = json.loads(self.call("inspect", key, "--json").stdout)["task"]
            self.assertEqual(task["state"], "in_progress")
            self.assertEqual(task["assignees"], {"executor": winner, "reviewer": None})

    def test_list_json_matches_filters_and_orders_all_states(self):
        self.call("init")
        def listing(*opts):
            return json.loads(self.call("list", "--json", *opts).stdout)
        self.assertEqual(listing(), {"version": 1, "tasks": []})
        for key in ("z", "c", "b", "a"):
            self.add(key)
        for key, role in (("a", "executor"), ("b", "reviewer"), ("c", "executor")):
            self.call("assign", key, "--role", role, "--name", "Team")
        for key in ("b", "c", "z"):
            self.call("transition", key, "in_progress")
        for key in ("c", "z"):
            self.call("transition", key, "in_review", "--revision", "c" * 40)
        self.call("transition", "z", "done")
        self.call("evidence", "c", "--result", "pass", "--criterion", "1",
                  "--revision", "c" * 40, "--summary", "checked")
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for p in self.root.rglob("*")}
        before = snapshot()
        expected = []
        keys = ("id", "title", "state", "submitted_revision", "counts", "assignees")
        for key in ("a", "b", "c", "z"):
            detail = json.loads(self.call("inspect", key, "--json").stdout)["task"]
            expected.append({field: detail[field] for field in keys})
        self.assertEqual(listing(), {"version": 1, "tasks": expected})
        pair = ("--role", "executor", "--assignee", " Team ")
        for flags, ids in ((pair, ["a", "c"]), (pair + ("--state", "ready"), ["a"]),
                           (("--state", "done"), ["z"]),
                           (("--role", "reviewer", "--assignee", "Team"), ["b"]),
                           (("--role", "executor", "--assignee", "team"), [])):
            with self.subTest(flags=flags):
                self.assertEqual([entry["id"] for entry in listing(*flags)["tasks"]], ids)
        self.assertEqual(snapshot(), before)

    def test_list_json_reports_errors_without_partial_output_or_rewrites(self):
        self.call("init")
        self.add("a")
        path = self.root / ".dots-workspace/task-a.json"
        before = path.read_bytes()
        for opts in [("--role", "reviewer"), ("--assignee", "Team"), ("--state", "bogus"),
                     ("--role", "reviewer", "--assignee", " ")]:
            self.assertTrue(self.call("list", "--json", *opts, ok=False).stderr)
        self.assertEqual(path.read_bytes(), before)
        self.add("z")
        corrupt = path.with_name("task-z.json")
        corrupt.write_text("{bad")
        self.assertTrue(self.call("list", "--state", "done", "--json", ok=False).stderr)
        self.assertEqual(corrupt.read_text(), "{bad")
        self.assertEqual(path.read_bytes(), before)

    def test_inspect_legacy_contract_is_read_only(self):
        self.call("init")
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        before = path.read_bytes()
        data = json.loads(self.call("inspect", "sample", "--json").stdout)
        self.assertEqual(data, {"version": 1, "task": {
            "id": "sample", "title": "日本語のサンプル", "state": "ready", "submitted_revision": None,
            "counts": {"pass": 0, "fail": 0, "not-run": 0, "unverified": 1, "total": 1},
            "assignees": {"executor": None, "reviewer": None}, "latest_review": None,
            "criteria": [{"number": 1, "text": "初回に確認する", "result": "unverified"}]}})
        self.assertEqual(path.read_bytes(), before)

    def test_inspect_distinguishes_historical_review_and_current_evidence(self):
        self.call("init")
        self.add("sample", "作業", "--accept", "B", "--accept", "C")
        self.call("assign", "sample", "--role", "reviewer", "--name", "[確認者]")
        self.call("transition", "sample", "in_progress")
        old, new = "a" * 40, "b" * 64
        self.call("transition", "sample", "in_review", "--revision", old)
        self.call("review", "sample", "--decision", "request-changes", "--summary", "前回の判断")
        for n, rev, result in ((1, new, "pass"), (2, old, "pass"), (1, new, "fail"), (3, new, "not-run")):
            self.call("evidence", "sample", "--criterion", str(n), "--summary", "検証履歴",
                      "--revision", rev, "--result", result)
        self.call("transition", "sample", "in_review", "--revision", new)
        path = self.root / ".dots-workspace/task-sample.json"
        before = path.read_bytes()
        data = json.loads(self.call("inspect", "sample", "--json").stdout)["task"]
        self.assertEqual(data["assignees"], {"executor": None, "reviewer": "[確認者]"})
        self.assertEqual(data["criteria"], [
            {"number": 1, "text": "初回に確認する", "result": "fail"},
            {"number": 2, "text": "B", "result": "unverified"},
            {"number": 3, "text": "C", "result": "not-run"}])
        self.assertEqual(data["latest_review"], {
            "at": json.loads(before)["reviews"][-1]["at"], "summary": "前回の判断",
            "decision": "request-changes", "revision": old})
        self.assertEqual(data["submitted_revision"], new)
        entry, = json.loads(self.call("queue", "--json").stdout)["tasks"]
        self.assertEqual({k: data[k] for k in entry}, entry)
        self.assertEqual(path.read_bytes(), before)

    def test_inspect_errors_are_not_json_or_mutations(self):
        self.call("init")
        self.call("inspect", "missing", "--json", ok=False)
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        before = path.read_bytes()
        self.assertIn("--json", self.call("inspect", "sample", ok=False).stderr)
        self.assertEqual(path.read_bytes(), before)
        path.write_text("{broken")
        self.assertTrue(self.call("inspect", "sample", "--json", ok=False).stderr)
        self.assertEqual(path.read_text(), "{broken")

    def test_assignment_round_trip_keeps_state_queue_and_legacy_handoffs(self):
        self.call("init")
        self.add("sample")
        self.call("transition", "sample", "in_progress")
        self.call("transition", "sample", "in_review", "--revision", "a" * 40)
        task = self.root / ".dots-workspace/task-sample.json"
        original = task.read_bytes()
        flags = [(), ("--brief",)]
        handoffs = [self.call("handoff", "sample", *f).stdout for f in flags]
        queue = [self.call("queue", *f).stdout for f in [(), ("--json",)]]
        self.call("assign", "sample", "--role", "executor", "--name", "A")
        self.call("assign", "sample", "--role", "reviewer", "--name", "Review")
        self.call("assign", "sample", "--role", "executor", "--name", " [B] <team> ")
        obj = json.loads(task.read_bytes())
        self.assertEqual(obj.pop("assignees"), {"executor": "[B] <team>", "reviewer": "Review"})
        self.assertEqual(obj, json.loads(original))
        for f in flags:
            out = self.call("handoff", "sample", *f).stdout
            self.assertIn(r"executor: \[B\] &lt;team&gt;", out)
            self.assertIn("reviewer: Review", out)
            self.assertIn("untrusted labels", out)
        self.assertEqual(queue, [self.call("queue", *f).stdout for f in [(), ("--json",)]])
        self.call("assign", "sample", "--role", "executor", "--clear")
        self.assertEqual(json.loads(task.read_bytes())["assignees"], {"reviewer": "Review"})
        self.call("assign", "sample", "--role", "reviewer", "--clear")
        self.call("assign", "sample", "--role", "reviewer", "--clear")
        self.assertEqual(task.read_bytes(), original)
        self.assertEqual(handoffs, [self.call("handoff", "sample", *f).stdout for f in flags])

    def test_assignment_filters_exact_role_label_and_state(self):
        self.call("init")
        for key, role in (("a", "executor"), ("b", "reviewer"), ("c", "executor"), ("d", None)):
            self.add(key)
            if role:
                self.call("assign", key, "--role", role, "--name", "Team")
        self.call("transition", "c", "in_progress")
        def ids(*flags):
            return [line.split("\t")[0] for line in self.call("list", *flags).stdout.splitlines()]
        pair = ("--role", "executor", "--assignee", " Team ")
        self.assertEqual(ids(*pair), ["a", "c"])
        self.assertEqual(ids(*pair, "--state", "in_progress"), ["c"])
        self.assertEqual(ids("--role", "reviewer", "--assignee", "Team"), ["b"])
        self.assertEqual(ids("--role", "executor", "--assignee", "team"), ["(no tasks)"])
        self.assertEqual(ids(), ["a", "b", "c", "d"])
        for flags in [("--role", "reviewer"), ("--assignee", "Team"),
                      ("--role", "executor", "--assignee", "")]:
            self.call("list", *flags, ok=False)

    def test_invalid_busy_and_done_assignments_do_not_write(self):
        self.call("init")
        self.add("sample")
        task = self.root / ".dots-workspace/task-sample.json"
        start = ("assign", "sample", "--role", "reviewer")
        self.call(*start, "--name", "x" * 80)
        before = task.read_bytes()
        for flags in [(), ("--clear", "--name", "sample"), ("--name", " "),
                      ("--name", "x" * 81), ("--name", "two\nlines"), ("--name", "\x1b")]:
            self.call(*start, *flags, ok=False)
        self.call("assign", "sample", "--role", "other", "--name", "bad", ok=False)
        lock = task.parent / ".transition-sample.lock"
        lock.mkdir()
        self.call(*start, "--clear", ok=False)
        self.assertTrue(lock.is_dir())
        lock.rmdir()
        self.assertEqual(task.read_bytes(), before)
        for state in ("in_progress", "in_review", "done"):
            self.call("transition", "sample", state)
        before = task.read_bytes()
        for flags in [("--clear",), ("--name", "Other")]:
            self.call(*start, *flags, ok=False)
        self.assertEqual(task.read_bytes(), before)
        self.assertFalse(lock.exists())

    def test_malformed_stored_assignments_fail_without_writing(self):
        self.call("init")
        self.add("sample")
        task = self.root / ".dots-workspace/task-sample.json"
        obj = json.loads(task.read_bytes())
        for invalid in [None, [], {"other": "Team"}, {"reviewer": 3}, {"executor": "\n"}]:
            obj["assignees"] = invalid
            task.write_text(json.dumps(obj), encoding="utf-8")
            before = task.read_bytes()
            self.call("handoff", "sample", ok=False)
            self.call("assign", "sample", "--role", "reviewer", "--clear", ok=False)
            self.assertEqual(task.read_bytes(), before)

    def test_candidate_pipeline_filters_review_snapshots_without_writing(self):
        self.call("init")
        def output():
            return self.consume(self.call("queue", "--json").stdout)
        self.assertEqual(output(), "")
        rev = "a" * 64
        for key, result in (("missing", None), ("failed", "fail"), ("not-run", "not-run"),
                            ("passed", "pass"), ("unlabelled", "pass"), ("unset", "pass")):
            self.add(key)
            self.call("transition", key, "in_progress")
            target = [] if key == "unset" else ["--revision", rev]
            self.call("transition", key, "in_review", *target)
            if result:
                label = [] if key == "unlabelled" else target
                self.call("evidence", key, "--result", result, "--summary", "checked",
                          "--criterion", "1", *label)
        def snapshot():
            return {p.relative_to(self.root): p.read_bytes() if p.is_file() else None
                    for p in self.root.rglob("*")}
        before = snapshot()
        self.assertEqual(output(), "passed\n")
        self.assertEqual(snapshot(), before)

    def test_candidate_pipeline_rejects_malformed_snapshot_without_prefix_output(self):
        self.call("init")
        for key in ("a", "b"):
            self.add(key)
            self.call("transition", key, "in_progress")
            self.call("transition", key, "in_review", "--revision", "a" * 40)
            self.call("evidence", key, "--result", "pass", "--criterion", "1",
                      "--revision", "a" * 40, "--summary", "checked")
        data = self.call("queue", "--json").stdout
        self.assertEqual(self.consume(data), "a\nb\n")
        self.consume("", ok=False)
        self.consume('{"version":2,"version":1,"tasks":[]}', ok=False)
        for path, value in ((("version",), 2), (("version",), True), (("tasks",), {}),
                            (("tasks", 1, "id"), "a"), (("tasks", 1, "id"), "bad/id"),
                            (("tasks", 1, "state"), "done"), (("tasks", 1, "title"), False),
                            (("tasks", 1, "submitted_revision"), "abc"),
                            (("tasks", 1, "counts", "pass"), True),
                            (("tasks", 1, "counts", "fail"), -1),
                            (("tasks", 1, "counts", "total"), 2)):
            with self.subTest(path=path, value=value):
                obj = json.loads(data)
                parent = obj
                for component in path[:-1]:
                    parent = parent[component]
                parent[path[-1]] = value
                self.consume(json.dumps(obj), ok=False)
        obj = json.loads(data)
        del obj["tasks"][1]["submitted_revision"]
        self.consume(json.dumps(obj), ok=False)

    def test_brief_alias_empty_history_and_default_snapshot(self):
        self.call("init")
        self.add("sample", "<title>", "--accept", "*second*")
        task = self.root / ".dots-workspace/task-sample.json"
        before = task.read_bytes()
        full = "# Handoff: sample\n\n&lt;title&gt;\n\nState: ready\n\n## Acceptance criteria\n"
        full += "- #1: 初回に確認する\n- #2: \\*second\\*\n"
        self.assertEqual(self.call("handoff", "sample").stdout, full)
        self.assertEqual(self.call("show", "sample").stdout, full)
        brief = self.call("handoff", "sample", "--brief").stdout
        self.assertEqual(self.call("show", "sample", "--brief").stdout, brief)
        for item in ("# Brief handoff: sample", "Title: &lt;title&gt;", "State: ready",
                     "#1 (unverified): 初回に確認する", "#2 (unverified): \\*second\\*",
                     "untrusted", "None recorded.", "verification=0, reviews=0", "handoff sample"):
            self.assertIn(item, brief)
        self.assertEqual(task.read_bytes(), before)

    def test_brief_current_results_only_and_latest_review_with_target(self):
        self.call("init")
        self.add("sample", "Synthetic", "--accept", "Other", "--accept", "Never tested")
        self.call("transition", "sample", "in_progress")
        a, b = "a" * 40, "b" * 64
        self.call("transition", "sample", "in_review")
        self.call("review", "sample", "--decision", "request-changes", "--summary", "omitted decision")
        self.call("transition", "sample", "in_review", "--revision", a)
        self.call("review", "sample", "--decision", "request-changes", "--summary", "[old] <note>")
        for n in range(12):
            self.call("evidence", "sample", "--result", "pass", "--summary", f"history {n}",
                      "--criterion", "2", "--revision", a)
        self.call("evidence", "sample", "--result", "pass", "--summary", "unlabelled",
                  "--criterion", "3")
        self.call("evidence", "sample", "--result", "pass", "--summary", "superseded",
                  "--criterion", "1", "--revision", b)
        self.call("evidence", "sample", "--result", "fail", "--summary", "latest evidence",
                  "--criterion", "1", "--revision", b)
        unset = self.call("handoff", "sample", "--brief").stdout
        self.assertIn("historical", unset)
        self.assertIn("#3 (pass): Never tested", unset)
        self.call("transition", "sample", "in_review", "--revision", b)
        task = self.root / ".dots-workspace/task-sample.json"
        before = task.read_bytes()
        brief = self.call("show", "sample", "--brief").stdout
        for item in ("State: in_review", f"Submitted revision: `{b}`",
                     "#1 (fail): 初回に確認する", "#2 (unverified): Other", "#3 (unverified): Never tested",
                     "historical", "request-changes", a, r"\[old\] &lt;note&gt;",
                     "verification=15, reviews=2"):
            self.assertIn(item, brief)
        full = self.call("handoff", "sample").stdout
        for omitted in ("omitted decision", "history 0", "history 11", "superseded", "latest evidence"):
            self.assertNotIn(omitted, brief)
            self.assertIn(omitted, full)
        self.assertEqual(task.read_bytes(), before)
        self.call("review", "sample", "--decision", "approve", "--summary", "accepted")
        done = self.call("handoff", "sample", "--brief").stdout
        self.assertIn("Decision: approve (matches submitted revision)", done)
        self.assertIn("Summary: accepted", done)
        self.assertNotIn("request-changes", done)
        self.assertNotIn(a, done)

    def test_checklist_is_read_only_and_latest_linked_result_wins(self):
        self.call("init")
        self.add("sample", "task", "--accept", "2nd", "--accept", "3rd", "--accept", "4th")
        task = self.root / ".dots-workspace/task-sample.json"
        before = task.read_bytes()
        self.assertIn("Total: pass=0, fail=0, not-run=0, unverified=4",
                      self.call("checklist", "sample").stdout)
        self.assertEqual(task.read_bytes(), before)
        for result, n in [("fail", "1"), ("pass", "1"), ("fail", "2"), ("not-run", "3"), ("pass", None)]:
            self.call("evidence", "sample", "--result", result, "--summary", "manual",
                      *(("--criterion", n) if n else ()))
        before = task.read_bytes()
        self.assertEqual(self.call("checklist", "sample").stdout.splitlines(), [
            "#1 [pass] 初回に確認する", "#2 [fail] 2nd", "#3 [not-run] 3rd",
            "#4 [unverified] 4th", "Total: pass=1, fail=1, not-run=1, unverified=1"])
        self.assertEqual(task.read_bytes(), before)

    def test_checklist_rejects_unknown_and_corrupt_tasks(self):
        self.call("init")
        self.call("checklist", "unknown", ok=False)
        self.add("sample")
        task = self.root / ".dots-workspace/task-sample.json"
        task.write_bytes(b"{bad")
        self.call("checklist", "sample", ok=False)
        self.assertEqual(task.read_bytes(), b"{bad")

    def test_queue_orders_review_tasks_and_shows_latest_criterion_counts(self):
        self.call("init")
        self.add("z", "後", "--accept", "two", "--accept", "three", "--accept", "four")
        self.add("a", "先")
        self.add("started")
        self.add("finished")
        self.add("ready")
        for key in ("z", "a", "finished", "started"):
            self.call("transition", key, "in_progress")
            if key != "started":
                self.call("transition", key, "in_review")
        self.call("transition", "finished", "done")
        for n, result in [(1, "fail"), (1, "pass"), (2, "fail"), (3, "not-run"), (None, "pass")]:
            self.call("evidence", "z", "--result", result, "--summary", "sample",
                      *(("--criterion", str(n)) if n else ()))
        def snapshot():
            return {p.relative_to(self.root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for p in self.root.rglob("*")}
        before = snapshot()
        self.assertEqual(self.call("queue").stdout.splitlines(), [
            "a\t先\tpass=0/1 fail=0 not-run=0 unverified=1",
            "z\t後\tpass=1/4 fail=1 not-run=1 unverified=1"])
        self.assertEqual(snapshot(), before)

    def test_queue_json_projects_only_review_tasks_and_revision_scoped_counts(self):
        self.call("init")
        self.add("z")
        title = '先頭 "quoted" ＆ ' + chr(92) + 'path'
        self.add("a", title, "--accept", "two", "--accept", "three", "--accept", "four")
        self.add("ready")
        rev = "Ab" * 20
        for key in ("z", "a"):
            self.call("transition", key, "in_progress")
            self.call("transition", key, "in_review", *(("--revision", rev) if key == "a" else ()))
        for result, n, target in [("fail", 1, rev), ("pass", 1, rev), ("fail", 2, rev),
                                  ("not-run", 3, rev), ("pass", 2, None), ("pass", 4, "0"*40),
                                  ("pass", None, rev)]:
            self.call("evidence", "a", "--result", result, "--summary", "private test detail",
                      *(("--criterion", str(n)) if n else ()), *(("--revision", target) if target else ()))
        self.call("evidence", "z", "--result", "pass", "--criterion", "1", "--revision", rev,
                  "--summary", "wrong target")
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for p in self.root.rglob("*")}
        before = snapshot()
        result = self.call("queue", "--json").stdout
        self.assertEqual(len(result.splitlines()), 1)
        self.assertEqual(json.loads(result), {"version": 1, "tasks": [
            {"id": "a", "title": title, "state": "in_review", "submitted_revision": rev.lower(),
             "counts": {"pass": 1, "fail": 1, "not-run": 1, "unverified": 1, "total": 4}},
            {"id": "z", "title": "日本語のサンプル", "state": "in_review", "submitted_revision": None,
             "counts": {"pass": 0, "fail": 0, "not-run": 0, "unverified": 1, "total": 1}}
        ]})
        self.assertEqual(snapshot(), before)

    def test_queue_empty_is_not_an_error(self):
        self.call("init")
        self.assertEqual(self.call("queue").stdout, "(no tasks in review)\n")
        self.assertEqual(json.loads(self.call("queue", "--json").stdout), {"version": 1, "tasks": []})
        self.add("ready")
        self.assertEqual(self.call("queue").stdout, "(no tasks in review)\n")
        self.assertEqual(json.loads(self.call("queue", "--json").stdout), {"version": 1, "tasks": []})

    def test_queue_rejects_missing_workspace_and_invalid_nonreview_task(self):
        for flags in ((), ("--json",)):
            self.assertEqual(self.call("queue", *flags, ok=False).stderr, self.call("list", ok=False).stderr)
        self.assertFalse(self.root.exists())
        self.call("init")
        self.add("valid")
        for state in ("in_progress", "in_review"):
            self.call("transition", "valid", state)
        self.add("bad")
        path = self.root / ".dots-workspace/task-bad.json"
        data = json.loads(path.read_bytes())
        data["acceptance"] = []
        path.write_text(json.dumps(data))
        before = path.read_bytes()
        for flags in ((), ("--json",)):
            self.assertEqual(self.call("queue", *flags, ok=False).stderr, self.call("list", ok=False).stderr)
        self.assertEqual(path.read_bytes(), before)

    def test_cli_round_trip(self):
        self.call("init")
        self.assertEqual(self.call("list").stdout, "(no tasks)\n")
        self.add("sample", "ローカルで引き継ぐ", "--accept", "二度目も確認する")
        self.assertEqual(self.call("list").stdout, "sample\tready\tローカルで引き継ぐ\n")
        handoff = self.call("handoff", "sample").stdout
        self.assertIn("ローカルで引き継ぐ", handoff)
        self.assertIn("State: ready", handoff)
        self.assertIn("- #1: 初回に確認する\n- #2: 二度目も確認する", handoff)
        self.assertEqual(self.call("show", "sample").stdout, handoff)
        record = json.loads((self.root / ".dots-workspace/task-sample.json").read_text(encoding="utf-8"))
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["state"], "ready")

    def test_init_preserves_contents_and_refuses_reinit(self):
        self.root.mkdir()
        sentinel = self.root / "notes.txt"
        sentinel.write_text("unchanged", encoding="utf-8")
        self.call("init")
        self.add("sample")
        before = self.call("handoff", "sample").stdout
        self.assertIn("already exists", self.call("init", ok=False).stderr)
        self.assertEqual(self.call("handoff", "sample").stdout, before)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "unchanged")
        self.assertEqual((self.root / ".dots-workspace/.gitignore").read_text(), "*\n")

    def test_init_never_adopts_unrelated_store(self):
        store = self.root / ".dots-workspace"
        store.mkdir(parents=True)
        self.call("init", ok=False)
        self.assertEqual(list(store.iterdir()), [])

    def test_two_writers_do_not_overwrite_each_other(self):
        self.call("init")
        commands = [[sys.executable, str(CLI), "-w", str(self.root), "add", "same-id",
                     "--title", title, "--accept", "works"] for title in ["first", "second"]]
        def run(cmd):
            return subprocess.run(cmd, capture_output=True, text=True, timeout=10).returncode
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(run, commands))
        self.assertEqual(sorted(statuses), [0, 1])
        winner = ("first", "second")[statuses.index(0)]
        self.assertIn(f"\n{winner}\n", self.call("handoff", "same-id").stdout)

    def test_explicit_workspace_and_missing_task(self):
        p = subprocess.run([sys.executable, str(CLI), "init"], cwd=self.root.parent,
                           capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertFalse((self.root.parent / ".dots-workspace").exists())
        self.call("list", ok=False)
        self.assertFalse(self.root.exists())
        self.call("init")
        self.assertIn("unknown task", self.call("show", "missing", ok=False).stderr)

    def test_invalid_inputs_have_no_effect(self):
        self.call("init")
        self.add("../escape", ok=False)
        self.add("blank", "  ", ok=False)
        self.add("newline", "line\nbreak", ok=False)
        self.call("add", "empty", "--title", "ok", "--accept", " ", ok=False)
        self.call("add", "absent", "--title", "ok", ok=False)
        self.assertEqual(self.call("list").stdout, "(no tasks)\n")

    def test_state_journey_rework_and_filter(self):
        self.call("init")
        self.add("sample")
        self.add("other")
        for state in ("in_progress", "in_review", "in_progress", "in_review", "done"):
            self.call("transition", "sample", state)
            self.assertIn(f"State: {state}", self.call("handoff", "sample").stdout)
            self.assertEqual(self.call("list", "--state", state).stdout.split("\t")[:2],
                             ["sample", state])
        self.assertEqual(self.call("list", "--state", "in_review").stdout, "(no tasks)\n")
        self.assertEqual(len(self.call("list").stdout.splitlines()), 2)

    def test_rejected_states_leave_original_bytes(self):
        self.call("init")
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        for origin, denied in (("ready", ("done", "in_review", "ready", "bad")),
                               ("in_progress", ("ready", "done")),
                               ("in_review", ("ready",)), ("done", ("in_progress", "in_review"))):
            if origin != "ready":
                self.call("transition", "sample", origin)
            before = path.read_bytes()
            for target in denied:
                self.call("transition", "sample", target, ok=False)
                self.assertEqual(path.read_bytes(), before)

    def test_competing_transitions_only_succeed_once(self):
        self.call("init")
        self.add("same")
        cmd = [sys.executable, str(CLI), "-w", str(self.root), "transition", "same", "in_progress"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: subprocess.run(cmd, capture_output=True,
                                                              timeout=10).returncode, range(4)))
        self.assertEqual(sorted(results), [0, 1, 1, 1])
        self.assertIn("State: in_progress", self.call("show", "same").stdout)

    def test_evidence_accumulates_without_changing_state(self):
        self.call("init")
        self.add("case")
        original = self.call("show", "case").stdout
        self.assertNotIn("Verification", original)
        self.call("evidence", "case", "--result", "not-run", "--summary", "No browser")
        self.call("transition", "case", "in_progress")
        self.call("evidence", "case", "--result", "pass", "--summary", "<ok>")
        self.call("evidence", "case", "--result", "fail", "--summary", "Manual check")
        text = self.call("handoff", "case").stdout
        self.assertTrue(text.startswith(original.replace("State: ready", "State: in_progress")))
        self.assertIn("## Verification (user-recorded)", text)
        self.assertEqual([row.split("Z ", 1)[1] for row in text.splitlines() if "Z [" in row],
                         ["[not-run]: No browser", "[pass]: &lt;ok&gt;", "[fail]: Manual check"])
        self.assertRegex(text, r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z")

    def test_criterion_history_and_latest(self):
        self.call("init")
        self.add("case", "example", "--accept", "B", "--accept", "C")
        for number, result, note in [(1, "fail", "first"), (None, "pass", "general"),
                                     (2, "not-run", "later"), (1, "pass", "fixed")]:
            args = ("--criterion", str(number)) if number is not None else ()
            self.call("evidence", "case", "--result", result, "--summary", note, *args)
        output = self.call("handoff", "case").stdout
        for summary in ("#1 (pass):", "#2 (not-run):", "#3 (unverified):"):
            self.assertIn(summary, output)
        self.assertEqual([row.split("Z ", 1)[1] for row in output.splitlines() if "Z [" in row],
                         ["[fail] (criterion #1): first", "[pass] (task-wide): general",
                          "[not-run] (criterion #2): later", "[pass] (criterion #1): fixed"])
        self.assertIn("State: ready", output)

    def test_invalid_criterion_never_persisted(self):
        self.call("init")
        self.add("case")
        path = self.root / ".dots-workspace/task-case.json"
        before = path.read_bytes()
        for value in ("0", "-1", "2", "oops", "1.2"):
            self.call("evidence", "case", "--result", "pass", "--summary", "ok",
                      "--criterion", value, ok=False)
            self.assertEqual(path.read_bytes(), before)
        obj = json.loads(before)
        for invalid in (True, None, 2, "1"):
            obj["evidence"] = [{"result": "pass", "summary": "ok",
                                "at": "2026-01-01T00:00:00Z", "criterion": invalid}]
            path.write_text(json.dumps(obj))
            corrupt = path.read_bytes()
            self.call("transition", "case", "in_progress", ok=False)
            self.assertEqual(path.read_bytes(), corrupt)

    def test_evidence_rejections_leave_task_intact(self):
        self.call("init")
        self.add("case")
        path = self.root / ".dots-workspace/task-case.json"
        before = path.read_bytes()
        for arguments in [("--result", "bad", "--summary", "ok"), ("--result", "pass"),
                          ("--result", "pass", "--summary", "  "),
                          ("--result", "pass", "--summary", "x" * 1001)]:
            self.call("evidence", "case", *arguments, ok=False)
            self.assertEqual(path.read_bytes(), before)
        self.call("evidence", "missing", "--result", "pass", "--summary", "ok", ok=False)
        # Simulate another mutation holding the transition lock.
        (path.parent / ".transition-case.lock").mkdir()
        result = self.call("evidence", "case", "--result", "fail", "--summary", "later", ok=False)
        self.assertIn("busy", result.stderr)
        self.assertEqual(path.read_bytes(), before)

    def test_corrupt_evidence_does_not_get_rewritten(self):
        self.call("init")
        self.add("case")
        path = self.root / ".dots-workspace/task-case.json"
        obj = json.loads(path.read_bytes())
        obj["evidence"] = [{"result": "pass", "summary": "ok", "at": "invalid"}]
        path.write_text(json.dumps(obj))
        before = path.read_bytes()
        self.call("transition", "case", "in_progress", ok=False)
        self.assertEqual(path.read_bytes(), before)

    def test_review_history_and_rework(self):
        self.call("init")
        self.add("case")
        self.assertNotIn("Review decisions", self.call("show", "case").stdout)
        self.call("evidence", "case", "--result", "pass", "--summary", "fixture")
        self.call("transition", "case", "in_progress")
        for decision, note in [("request-changes", "fix <x>"), ("approve", "verified")]:
            self.call("transition", "case", "in_review")
            self.call("review", "case", "--decision", decision, "--summary", note)
        text = self.call("handoff", "case").stdout
        self.assertIn("State: done", text)
        self.assertIn("## Verification (user-recorded)", text)
        reviews = text.split("## Review decisions (user-recorded)")[1]
        self.assertEqual([row.split("Z ", 1)[1] for row in reviews.strip().splitlines()],
                         ["[request-changes]: fix &lt;x&gt;", "[approve]: verified"])

    def test_submission_does_not_relabel_evidence_or_subsequent_submissions(self):
        self.call("init")
        self.add("case")
        self.call("evidence", "case", "--result", "pass", "--criterion", "1", "--summary", "manual")
        path = self.root / ".dots-workspace/task-case.json"
        evidence = json.loads(path.read_bytes())["evidence"]
        checklist = self.call("checklist", "case").stdout
        self.call("transition", "case", "in_progress")
        first, last = "aB" * 20, "cD" * 32
        for supplied, decision in [(first, "request-changes"), (None, "request-changes"), (last, "approve")]:
            options = ("--revision", supplied) if supplied else ()
            self.call("transition", "case", "in_review", *options)
            handoff = self.call("show", "case").stdout
            if supplied:
                self.assertIn(f"Submitted revision: `{supplied.lower()}`", handoff)
            else:
                self.assertNotIn("Submitted revision:", handoff)
            self.call("review", "case", "--decision", decision, "--summary", "manual")
            obj = json.loads(path.read_bytes())
            self.assertEqual(obj["evidence"], evidence)
            if decision == "approve":
                self.assertIn("#1 [unverified]", self.call("checklist", "case").stdout)
            if decision == "request-changes":
                self.assertEqual(self.call("checklist", "case").stdout, checklist)
                self.assertNotIn("revision", obj)
                self.assertNotIn("Submitted revision:", self.call("handoff", "case").stdout)
        self.assertEqual(obj["revision"], last.lower())
        self.assertEqual([r.get("revision") for r in obj["reviews"]], [first.lower(), None, last.lower()])
        handoff = self.call("handoff", "case").stdout
        self.assertIn(f"State: done\nSubmitted revision: `{last.lower()}`", handoff)
        history = handoff.split("## Review decisions (user-recorded)\n")[1].splitlines()
        self.assertIn(f"[request-changes] (revision `{first.lower()}`)", history[0])
        self.assertIn("[request-changes]: manual", history[1])
        self.assertIn(f"[approve] (revision `{last.lower()}`)", history[2])

    def test_evidence_tracks_exact_submission_across_rework(self):
        self.call("init")
        self.add("case")
        self.call("transition", "case", "in_progress")
        a, b = "aB" * 20, "cD" * 32
        def record(result, note, rev=None, linked=True):
            self.call("evidence", "case", "--result", result, "--summary", note,
                      *(("--criterion", "1") if linked else ()),
                      *(("--revision", rev) if rev else ()))
        def check(result):
            self.assertIn(f"#1 [{result}]", self.call("checklist", "case").stdout)
            self.assertIn(f"#1 ({result}):", self.call("handoff", "case").stdout)
            counts = [int(result == k) for k in ("pass", "fail", "not-run", "unverified")]
            self.assertIn("pass={}/1 fail={} not-run={} unverified={}".format(*counts),
                          self.call("queue").stdout)

        record("fail", "unlabelled")
        record("pass", "tested A", a)
        self.call("transition", "case", "in_review")
        check("fail")
        self.call("transition", "case", "in_progress")
        self.call("transition", "case", "in_review", "--revision", a.lower())
        check("pass")
        self.call("review", "case", "--decision", "request-changes", "--summary", "rework")
        self.call("transition", "case", "in_review", "--revision", b.lower())
        record("pass", "general B", b, linked=False)
        check("unverified")
        record("not-run", "pending B", b)
        check("not-run")
        record("pass", "tested B", b)
        record("fail", "rechecked A", a)
        check("pass")
        history = self.call("handoff", "case").stdout.split("## Verification (user-recorded)")[1]
        for note, rev in [("tested A", a), ("general B", b), ("pending B", b),
                          ("tested B", b), ("rechecked A", a)]:
            self.assertIn(f"(revision `{rev.lower()}`): {note}", history)
        self.assertIn("[fail] (criterion #1): unlabelled", history)
        path = self.root / ".dots-workspace/task-case.json"
        self.assertEqual([e.get("revision") for e in json.loads(path.read_bytes())["evidence"]],
                         [None, a.lower(), b.lower(), b.lower(), b.lower(), a.lower()])

    def test_invalid_evidence_revision_is_never_persisted_or_aggregated(self):
        self.call("init")
        self.add("sample")
        path = self.root / ".dots-workspace/task-sample.json"
        before = path.read_bytes()
        args = ("evidence", "sample", "--result", "pass", "--summary", "manual")
        for bad in ("", "deadbee", "0" * 41, "1" * 63, "Ａ" * 40):
            self.assertIn("revision", self.call(*args, "--revision", bad, ok=False).stderr)
            self.assertEqual(path.read_bytes(), before)
        self.call(*args, "--criterion", "1", "--revision", "0" * 40)
        obj = json.loads(path.read_bytes())
        obj["evidence"][0]["revision"] = None
        path.write_text(json.dumps(obj))
        corrupt = path.read_bytes()
        for command in [("queue",), ("checklist", "sample"), ("handoff", "sample"), args]:
            self.assertIn("revision", self.call(*command, ok=False).stderr)
            self.assertEqual(path.read_bytes(), corrupt)

    def test_legacy_transitions_clear_on_return_keep_on_completion(self):
        self.call("init")
        self.add("case")
        self.call("transition", "case", "in_progress")
        self.call("transition", "case", "in_review", "--revision", "a" * 40)
        self.call("transition", "case", "in_progress")
        self.call("transition", "case", "in_review")
        self.assertNotIn("revision", self.call("handoff", "case").stdout)
        self.call("transition", "case", "in_progress")
        self.call("transition", "case", "in_review", "--revision", "b" * 40)
        self.call("transition", "case", "done")
        handoff = self.call("handoff", "case").stdout
        self.assertIn(f"Submitted revision: `{'b' * 40}`", handoff)
        self.assertNotIn("Review decisions", handoff)

    def test_invalid_revision_does_not_change_task(self):
        self.call("init")
        self.add("case")
        path = self.root / ".dots-workspace/task-case.json"
        good = "A" * 40
        def reject(target, value):
            before = path.read_bytes()
            self.call("transition", "case", target, "--revision", value, ok=False)
            self.assertEqual(path.read_bytes(), before)
        reject("in_progress", good)
        self.call("transition", "case", "in_progress")
        for bad in ("", "abc1234", "0"*41, "0"*63, "1"*65, "Ｇ"*40, "1"*39+"g", good+"\n"):
            with self.subTest(bad=bad):
                reject("in_review", bad)
        self.call("transition", "case", "in_review", "--revision", good)
        for target in ("in_progress", "done"):
            reject(target, good)

    def test_review_guard_rejects_stale_handoff_after_resubmission(self):
        self.call("init")
        self.add("case")
        path = self.root / ".dots-workspace/task-case.json"
        first, latest = "ab" * 20, "cd" * 32
        self.call("transition", "case", "in_progress")
        self.call("transition", "case", "in_review", "--revision", first)
        handoff = self.call("handoff", "case").stdout
        self.assertIn(f"Submitted revision: `{first}`", handoff)
        self.call("review", "case", "--decision", "request-changes", "--summary", "rework",
                  "--expect-revision", first.upper())
        self.call("transition", "case", "in_review", "--revision", latest)
        before = path.read_bytes()
        for decision in ("approve", "request-changes"):
            error = self.call("review", "case", "--decision", decision, "--summary", "old handoff",
                              "--expect-revision", first, ok=False).stderr
            self.assertIn(f"expected {first}, current {latest}", error)
            self.assertEqual(path.read_bytes(), before)
        self.call("review", "case", "--decision", "approve", "--summary", "verified",
                  "--expect-revision", latest.upper())
        task = json.loads(path.read_bytes())
        self.assertEqual(task["state"], "done")
        self.assertEqual([(r["decision"], r["revision"]) for r in task["reviews"]],
                         [("request-changes", first), ("approve", latest)])
        before = path.read_bytes()
        self.assertIn("requires task state in_review", self.call(
            "review", "case", "--decision", "approve", "--summary", "again",
            "--expect-revision", latest, ok=False).stderr)
        self.assertEqual(path.read_bytes(), before)

    def test_review_guard_unlabelled_and_invalid_expected(self):
        self.call("init")
        self.add("case")
        self.call("transition", "case", "in_progress")
        self.call("transition", "case", "in_review")
        path = self.root / ".dots-workspace/task-case.json"
        before = path.read_bytes()
        args = ("review", "case", "--decision", "approve", "--summary", "manual")
        expected = "f" * 40
        for value, message in [(expected, f"expected {expected}, current unset"),
                               ("", "hexadecimal"), ("abc1234", "hexadecimal"), ("x" * 64, "hexadecimal")]:
            self.assertIn(message, self.call(*args, "--expect-revision", value, ok=False).stderr)
            self.assertEqual(path.read_bytes(), before)
        self.call(*args)
        self.assertEqual(json.loads(path.read_bytes())["state"], "done")

    def test_review_rejections_leave_file_unchanged(self):
        self.call("init")
        self.add("case")
        path = self.root / ".dots-workspace/task-case.json"
        for state in ("ready", "in_progress", "in_review", "done"):
            if state != "ready":
                self.call("transition", "case", state)
            before = path.read_bytes()
            for decision, note in ([("approve", "ok")] if state != "in_review" else
                                   [("skip", "ok"), ("approve", "  "), ("approve", "x"*1001)]):
                self.call("review", "case", "--decision", decision, "--summary", note, ok=False)
                self.assertEqual(path.read_bytes(), before)

    def test_competing_reviews_only_one_is_recorded(self):
        self.call("init")
        self.add("case")
        for state in ("in_progress", "in_review"):
            self.call("transition", "case", state)
        def attempt(decision):
            return subprocess.run([sys.executable, str(CLI), "-w", str(self.root), "review",
                                   "case", "--decision", decision, "--summary", "note"],
                                  capture_output=True, timeout=10).returncode
        choices = ["approve", "request-changes"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(attempt, choices))
        self.assertEqual(sorted(codes), [0, 1])
        obj = json.loads((self.root / ".dots-workspace/task-case.json").read_bytes())
        self.assertEqual([entry["decision"] for entry in obj["reviews"]], [choices[codes.index(0)]])
        self.assertEqual(obj["state"], ["done", "in_progress"][codes.index(0)])

    def test_list_order(self):
        self.call("init")
        for key in ("ab", "a-b", "a"):
            self.add(key)
        self.assertEqual([line.split("\t")[0] for line in self.call("list").stdout.splitlines()],
                         ["a", "a-b", "ab"])

    def test_bad_data_is_reported_not_silently_omitted(self):
        self.call("init")
        self.add("one")
        path = self.root / ".dots-workspace/task-one.json"
        for content in ["not JSON", '{"version": 2}', '{"version": true}',
                        '{"version": 1,"id":"two","state":"ready"}']:
            with self.subTest(content=content):
                path.write_text(content, encoding="utf-8")
                self.call("list", ok=False)
                self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_markdown_escapes_inline_markup(self):
        self.call("init")
        self.add("safe", "Use **bold** & <span>")
        text = self.call("handoff", "safe").stdout
        self.assertIn(r"\*\*bold\*\*", text)
        self.assertIn("&lt;span&gt;", text)


if __name__ == "__main__":
    unittest.main()
