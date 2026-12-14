"""Optional Codex discovery check. No thread, prompt or model invocation."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Timer


def request(server, message):
    print(json.dumps(message), file=server.stdin, flush=True)
    if "id" not in message:
        return
    for line in server.stdout:
        reply = json.loads(line)
        if reply.get("id") == message["id"]:
            if "error" in reply:
                raise RuntimeError(reply["error"])
            return reply["result"]
    raise RuntimeError("Codex stopped or timed out before replying")


def check(home):
    repo = home / "checkout"
    nested = repo / "src"
    other = home / "sibling"
    (home / "codex").mkdir(mode=0o700)
    env = {
        "HOME": str(home), "CODEX_HOME": str(home / "codex"),
        "PATH": os.environ["PATH"], "ALL_PROXY": "http://127.0.0.1:0",
    }
    installer = Path(__file__).resolve().parents[1] / "install.py"
    for checkout in (repo, other):
        subprocess.run(["git", "init", "-q", checkout], cwd=home, env=env, check=True)
    nested.mkdir()
    subprocess.run([sys.executable, installer, repo], cwd=home, env=env, check=True)

    client = {"name": "yu-stack-smoke", "version": "1"}
    with subprocess.Popen(
        ["codex", "app-server", "--stdio"], cwd=repo, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
    ) as server:
        timeout = Timer(15, server.kill)
        timeout.start()
        try:
            request(server, {"id": 1, "method": "initialize", "params": {"clientInfo": client}})
            request(server, {"method": "initialized"})
            paths = [str(repo), str(nested), str(other)]
            listing = request(server, {
                "id": 2, "method": "skills/list", "params": {"cwds": paths},
            })
        finally:
            server.stdin.close()
            server.wait()
            timeout.cancel()

    entries = {e["cwd"]: e for e in listing["data"]}
    if set(entries) != set(paths):
        raise RuntimeError("Codex did not return all requested directories")
    expected = repo / ".agents/skills/yu-stack/SKILL.md"
    for path, entry in entries.items():
        matches = [s for s in entry["skills"] if s["name"] == "yu-stack"]
        if entry["errors"] or len(matches) != (0 if path == str(other) else 1):
            raise RuntimeError(f"discovery failed in {path}: {entry['errors']}, matches={matches}")
        for skill in matches:
            if not skill["enabled"] or skill["scope"] != "repo" or Path(skill["path"]) != expected:
                raise RuntimeError(f"unexpected skill: {skill}")
    print("OK: yu-stack enabled at repo root and below it, absent in sibling checkout")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp).resolve())
