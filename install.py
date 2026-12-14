"""Copy yu-stack to one Git checkout without modifying user configuration."""

import argparse
import os
from pathlib import Path
import subprocess


def checkout_root(path):
    root = path.resolve(strict=True)
    # A hook or parent shell may have exported a different Git worktree.
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        env.pop(name, None)
    result = subprocess.run(
        ["git", "-C", root, "rev-parse", "--is-inside-work-tree", "--show-prefix"], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    # Only a worktree root has both an affirmative answer and an empty prefix.
    if result.returncode or result.stdout.splitlines() != [b"true", b""]:
        raise ValueError(f"expected a Git checkout root: {root}")
    return root


def install(root):
    root = checkout_root(root)
    package = Path(__file__).resolve().parent
    source = package / "skills" / "yu-stack"
    # Reject a missing or linked source before creating anything in the checkout.
    files = {
        "LICENSE": package / "LICENSE",
        "agents/openai.yaml": source / "agents/openai.yaml",
        "SKILL.md": source / "SKILL.md",
    }
    contents = {}
    for name, path in files.items():
        if path.resolve(strict=True) != path:
            raise ValueError(f"unexpected source symlink: {path}")
        contents[name] = path.read_bytes()

    parent = root
    for part in (".agents", "skills"):
        parent /= part
        if parent.is_symlink():
            raise ValueError(f"refusing symlink: {parent}")
        parent.mkdir(exist_ok=True)

    target = parent / "yu-stack"
    target.mkdir()  # Never merge with or replace an existing destination.
    (target / "agents").mkdir()
    # Codex must not see a partially written skill if a copy fails.
    for name, data in contents.items():
        path = target / (".SKILL.tmp" if name == "SKILL.md" else name)
        with path.open("xb") as out:
            out.write(data)
    (target / ".SKILL.tmp").rename(target / "SKILL.md")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="path to the target Git checkout root")
    try:
        print(install(parser.parse_args().repo))
    except (OSError, ValueError) as error:
        parser.exit(1, f"yu-stack: {error}\n")
