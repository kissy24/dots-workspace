"""Exercise the comparison from its public CLI without credentials or model calls."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

USAGE = Path(__file__).resolve().parents[1] / "usage.py"


def events(thread="two", **overrides):
    counts = dict(input_tokens=100, cached_input_tokens=60, output_tokens=25,
                  reasoning_output_tokens=10)
    counts.update(overrides)
    return [
        {"type": "thread.started", "thread_id": thread},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "private"}},
        {"type": "turn.completed", "usage": counts},
    ]


class UsageTest(unittest.TestCase):
    def compare(self, second, *, valid=False):
        with TemporaryDirectory() as temp:
            files = [Path(temp) / name for name in ("a", "b")]
            for f, run in zip(files, (events("one"), second)):
                f.write_text("".join(json.dumps(event) + "\n" for event in run))
            result = subprocess.run([sys.executable, USAGE, *files], cwd=temp,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, valid, result.stderr)
            self.assertNotIn("private", result.stdout + result.stderr)
            if not valid:
                self.assertEqual(result.stdout, "")
            return result.stdout

    def test_raw_counters_without_double_counting(self):
        out = self.compare(events(input_tokens=80, output_tokens=15), valid=True)
        self.assertEqual(out.splitlines(), [
            "run\tinput_tokens\tcached_input_tokens\toutput_tokens",
            "plain\t100\t60\t25",
            "yu-stack\t80\t60\t15",
        ])

    def test_reject_invalid_measurements(self):
        missing = events()
        del missing[-1]["usage"]["cached_input_tokens"]
        for bad in (
            [], events("one"), events()[:-1], events() * 2,
            events()[:-1] + [{"type": "turn.failed"}],
            events() + [{"type": "error", "message": "private"}],
            missing, events(output_tokens=None), events(output_tokens=True),
            events(output_tokens=-1), events(cached_input_tokens=101),
            events(input_tokens=0, cached_input_tokens=0, output_tokens=0),
        ):
            with self.subTest(bad=bad):
                self.compare(bad)
