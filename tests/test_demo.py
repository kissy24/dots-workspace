import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo.py"


class DemoTests(unittest.TestCase):
    def run_isolated(self, missing_cli=False):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            scratch = base / "temporary"
            scratch.mkdir()
            caller = base / "caller"
            caller.mkdir()
            existing = caller / ".dots-workspace"
            existing.mkdir()
            sentinel = existing / "task-marker.json"
            sentinel.write_bytes(b"leave existing workspace alone")
            script = DEMO
            if missing_cli:
                # A copied demo outside its checkout must fail, not pretend to succeed.
                script = base / "examples" / "demo.py"
                script.parent.mkdir()
                shutil.copyfile(DEMO, script)
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(script)], cwd=caller,
                                    env={**os.environ, "TMPDIR": str(scratch), "TEMP": str(scratch),
                                         "TMP": str(scratch)}, capture_output=True,
                                    encoding="utf-8", timeout=45)
            self.assertEqual(list(scratch.iterdir()), [])
            self.assertEqual(set(caller.rglob("*")), {existing, sentinel})
            self.assertEqual(sentinel.read_bytes(), b"leave existing workspace alone")
            return result

    def test_walkthrough(self):
        result = self.run_isolated()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        for phase in ("ready=1 in_progress=1", "#1: 空一覧", "回答例 #1", "0/1", "1/1",
                      "ready=1 in_progress=0 in_review=0 done=1"):
            self.assertIn(phase, result.stdout)

    def test_missing_cli_fails_and_cleans_up(self):
        result = self.run_isolated(missing_cli=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Demo failed: init failed", result.stderr)
        self.assertNotIn("最終状態", result.stdout)
