"""Exercise failures that cannot be requested through the public CLI."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dots


class PublishJSON(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.target = self.root / "task-example.json"
        self.other = self.root / ".draft-unrelated"
        self.other.write_bytes(b"leave alone")

    def test_prepublication_failures_preserve_target_and_remove_only_closed_draft(self):
        named_temp = tempfile.NamedTemporaryFile
        unlink = Path.unlink
        for replace in (False, True):
            for fault in ("serialize", "write", "flush", "fsync", "close", "publish"):
                with self.subTest(replace=replace, fault=fault), ExitStack() as patches:
                    if replace:
                        self.target.write_bytes(b"old data")
                    draft = named_temp(mode="w", dir=self.root, prefix=".draft-", delete=False)
                    error = OSError(f"injected {fault}")

                    class Draft:
                        def __getattr__(self, attr):
                            return getattr(draft, attr)

                        def __enter__(self):
                            return self

                        def __exit__(self, *exc):
                            draft.close()
                            if fault == "close":
                                raise error

                    def guarded_unlink(path, **kw):
                        if not draft.closed:
                            raise PermissionError("cannot unlink open file")
                        self.assertEqual(path, Path(draft.name))
                        return unlink(path, **kw)

                    def reject_publish(*args):
                        self.assertTrue(draft.closed)
                        raise error

                    patches.enter_context(patch.object(dots.tempfile, "NamedTemporaryFile", return_value=Draft()))
                    patches.enter_context(patch.object(Path, "unlink", guarded_unlink))
                    if fault in ("write", "flush"):
                        patches.enter_context(patch.object(draft, fault, side_effect=error))
                    if fault == "fsync":
                        patches.enter_context(patch.object(os, "fsync", side_effect=error))
                    if fault == "publish":
                        op = "replace" if replace else "link"
                        patches.enter_context(patch.object(os, op, side_effect=reject_publish))
                    value = ["partial", object()] if fault == "serialize" else ["new data"]
                    expected = TypeError if fault == "serialize" else OSError
                    with self.assertRaises(expected) as raised:
                        dots.publish_json(self.target, value, replace=replace)
                    if fault != "serialize":
                        self.assertIs(raised.exception, error)
                    self.assertTrue(draft.closed)
                    self.assertFalse(Path(draft.name).exists())
                    self.assertEqual(self.other.read_bytes(), b"leave alone")
                    if replace:
                        self.assertEqual(self.target.read_bytes(), b"old data")
                    else:
                        self.assertFalse(self.target.exists())

    def test_cleanup_failure_reports_publication_status(self):
        for publish in (False, True):
            with self.subTest(publish=publish), ExitStack() as patches:
                patches.enter_context(patch.object(Path, "unlink", side_effect=PermissionError("cleanup denied")))
                if not publish:
                    patches.enter_context(patch.object(os, "link", side_effect=OSError("link denied")))
                with self.assertRaises(dots.WorkspaceError) as raised:
                    dots.publish_json(self.target, {"version": 1})
                message = str(raised.exception)
                self.assertIn("cleanup denied", message)
                self.assertIn("published" if publish else "link denied", message)
                self.assertEqual(self.target.exists(), publish)
                if publish:
                    self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), {"version": 1})
                self.assertEqual(self.other.read_bytes(), b"leave alone")

    def test_close_failure_leaving_handle_open_does_not_attempt_unlink(self):
        draft = tempfile.NamedTemporaryFile(mode="w", dir=self.root, prefix=".draft-", delete=False)
        self.addCleanup(draft.close)

        class UnclosedDraft:
            def __getattr__(self, attr):
                return getattr(draft, attr)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                raise OSError("close denied")

        with patch.object(dots.tempfile, "NamedTemporaryFile", return_value=UnclosedDraft()), \
                patch.object(Path, "unlink") as unlink:
            with self.assertRaisesRegex(dots.WorkspaceError, "close denied; open draft retained"):
                dots.publish_json(self.target, {"version": 1})
            unlink.assert_not_called()
        self.assertFalse(self.target.exists())
        self.assertTrue(Path(draft.name).exists())
        self.assertEqual(self.other.read_bytes(), b"leave alone")
