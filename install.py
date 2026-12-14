"""Copy yu-stack to one checkout, without writing to user configuration."""

import argparse
from pathlib import Path


def install(root):
    root = root.resolve(strict=True)
    if not (root / ".git").exists():
        raise ValueError(f"expected a Git checkout root: {root}")

    package = Path(__file__).resolve().parent
    source = package / "skills" / "yu-stack"
    # Read the complete allowlist before writing. Publish SKILL.md last.
    files = {
        "LICENSE": package / "LICENSE",
        "agents/openai.yaml": source / "agents/openai.yaml",
        "SKILL.md": source / "SKILL.md",
    }
    contents = {}
    for name, path in files.items():
        if path.resolve() != path:
            raise ValueError(f"unexpected source symlink: {path}")
        contents[name] = path.read_bytes()

    parent = root
    for part in (".agents", "skills"):
        parent /= part
        if parent.is_symlink():
            raise ValueError(f"refusing symlink: {parent}")
        parent.mkdir(exist_ok=True)

    target = parent / "yu-stack"
    target.mkdir()  # Never merge, replace or follow an existing destination.
    (target / "agents").mkdir()
    for name, data in contents.items():
        with (target / name).open("xb") as out:
            out.write(data)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="path to the target Git checkout root")
    try:
        print(install(parser.parse_args().repo))
    except (OSError, ValueError) as error:
        parser.exit(1, f"yu-stack: {error}\n")
