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
    (home / "codex").mkdir()
    env = {
        "HOME": str(home), "CODEX_HOME": str(home / "codex"),
        "PATH": os.environ["PATH"], "ALL_PROXY": "http://127.0.0.1:0",
    }
    installer = Path(__file__).resolve().parents[1] / "install.py"
    subprocess.run(["git", "init", "-q", repo], cwd=home, env=env, check=True)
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
            listing = request(server, {"id": 2, "method": "skills/list", "params": {"cwds": [str(repo)]}})
        finally:
            server.stdin.close()
            server.wait()
            timeout.cancel()

    entry, = listing["data"]
    matches = [s for s in entry["skills"] if s["name"] == "yu-stack"]
    if entry["errors"] or len(matches) != 1:
        raise RuntimeError(f"discovery failed: {entry['errors']}, matches={matches}")
    skill = matches[0]
    expected = repo / ".agents/skills/yu-stack/SKILL.md"
    if not skill["enabled"] or skill["scope"] != "repo" or Path(skill["path"]) != expected:
        raise RuntimeError(f"unexpected skill: {skill}")
    print("OK: Codex lists yu-stack as an enabled repo skill")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp).resolve())
