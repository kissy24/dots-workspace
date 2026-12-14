"""Exercise the public installer only in temporary directories."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

PACKAGE = Path(__file__).resolve().parents[1]


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "sample checkout"
        self.repo.mkdir()
        (self.repo / ".git").mkdir()
        self.target = self.repo / ".agents/skills/yu-stack"

    def install(self, repo=None, *, success=True):
        run = subprocess.run(
            [sys.executable, str(PACKAGE / "install.py"), str(repo or self.repo)],
            cwd=self.base, capture_output=True, text=True,
        )
        self.assertEqual(run.returncode == 0, success, run.stderr)

    def test_copy_exact_files_and_keep_neighbors(self):
        settings = self.repo / ".codex/config.toml"
        other = self.target.parent / "other/SKILL.md"
        for file in (self.repo / "AGENTS.md", settings, other):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("local")
        self.install()
        expected = {"LICENSE", "SKILL.md", "agents/openai.yaml"}
        self.assertEqual(expected, {
            p.relative_to(self.target).as_posix() for p in self.target.rglob("*") if p.is_file()
        })
        for name in expected:
            source = PACKAGE if name == "LICENSE" else PACKAGE / "skills/yu-stack"
            self.assertEqual((source / name).read_bytes(), (self.target / name).read_bytes())
        self.assertEqual((self.target / "agents/openai.yaml").read_text().splitlines(),
                         ["policy:", "  allow_implicit_invocation: false"])
        for file in (self.repo / "AGENTS.md", settings, other):
            self.assertEqual(file.read_text(), "local")

    def test_existing_copy_is_not_updated(self):
        self.install()
        skill = self.target / "SKILL.md"
        skill.write_text("custom")
        self.install(success=False)
        self.assertEqual(skill.read_text(), "custom")

    def test_wrong_directory(self):
        self.install(self.base, success=False)
        self.assertFalse((self.base / ".agents").exists())

    def test_linked_destination(self):
        outside = self.base / "unrelated"
        outside.mkdir()
        for part in (".agents", ".agents/skills", ".agents/skills/yu-stack"):
            with self.subTest(part=part):
                link = self.repo / part
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(outside, target_is_directory=True)
                self.install(success=False)
                self.assertEqual(list(outside.iterdir()), [])
                self.assertTrue(link.is_symlink())
                link.unlink()
