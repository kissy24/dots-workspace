"""Exercise the public installer against independent, temporary Git checkouts."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

PACKAGE = Path(__file__).resolve().parents[1]


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.env = {
            "HOME": str(self.base),
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.repo = self.base / "sample checkout"
        self.git("init", "-q", self.repo)
        self.target = self.repo / ".agents/skills/yu-stack"

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.base, env=self.env, check=True)

    def install(self, repo=None, *, success=True, **env):
        run = subprocess.run(
            [sys.executable, PACKAGE / "install.py", repo or self.repo],
            cwd=self.base, capture_output=True, text=True, env={**self.env, **env},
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

    def test_linked_source_does_not_start_installation(self):
        source = self.base / "package"
        shutil.copytree(PACKAGE / "skills", source / "skills")
        shutil.copy(PACKAGE / "install.py", source)
        (source / "LICENSE").symlink_to(PACKAGE / "LICENSE")
        result = subprocess.run([sys.executable, source / "install.py", self.repo],
                                cwd=self.base, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.repo / ".agents").exists())

    def test_existing_copy_is_not_updated(self):
        self.install()
        skill = self.target / "SKILL.md"
        skill.write_text("custom")
        self.install(success=False)
        self.assertEqual(skill.read_text(), "custom")

    def test_reject_non_roots_before_writing(self):
        outside = self.base / "outside"
        nested = self.repo / "src"
        fake = self.base / "fake"
        bare = self.base / "bare"
        outside.mkdir()
        nested.mkdir()
        (fake / ".git").mkdir(parents=True)
        self.git("init", "-q", "--bare", bare)
        for path in (outside, nested, fake, bare):
            with self.subTest(path=path):
                self.install(path, success=False)
                self.assertFalse((path / ".agents").exists())

    def test_ignore_git_environment_pointing_to_another_worktree(self):
        other = self.base / "other"
        other.mkdir()
        overrides = {"GIT_DIR": str(self.repo / ".git"), "GIT_WORK_TREE": str(other)}
        self.install(other, success=False, **overrides)
        self.assertFalse((other / ".agents").exists())
        self.install(**overrides)
        self.assertTrue((self.target / "SKILL.md").is_file())

    def test_linked_worktree(self):
        linked = self.base / "second checkout"
        self.git("-C", self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "init", "--allow-empty")
        self.git("-C", self.repo, "worktree", "add", "--detach", "-q", linked)
        self.install(linked)
        self.assertTrue((linked / ".agents/skills/yu-stack/SKILL.md").is_file())
        self.assertFalse(self.target.exists())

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
