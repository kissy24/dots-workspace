"""Walk through a fictional handoff using the real CLI and a disposable workspace."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CLI = Path(__file__).resolve().parents[1] / "dots.py"
A, B = "a" * 40, "b" * 40  # Illustrative IDs, not Git objects.


def require(ok, message):
    if not ok:
        raise ValueError(message)


def demonstrate(workspace):
    def dots(*args):
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(CLI),
                               "-w", str(workspace), *args], cwd=workspace,
                              capture_output=True, encoding="utf-8", timeout=10, check=False)
        if proc.returncode:
            raise ValueError(f"{args[0]} failed: {proc.stderr.strip()}")
        return proc.stdout.strip()

    task = "empty-list"
    question = "空一覧の案内文を短くしますか？"
    answer = "短い案内文にします。"
    print("架空デモ：以下の担当・判断・検証記録はすべてサンプルです。A/B は架空のコミット ID です。")
    dots("init")
    dots("add", task, "--title", "空一覧の案内", "--accept", "0件なら案内文を表示")
    dots("add", "help-copy", "--title", "ヘルプの文言整理", "--accept", "例を1件掲載")
    dots("claim", task, "--executor", "sample-worker")
    dots("assign", task, "--role", "reviewer", "--name", "sample-reviewer")
    dots("decision", task, "--ask", question)
    pending = json.loads(dots("decisions", "--json"))["decisions"]
    require([(q["task_id"], q["number"], q["question"]) for q in pending] ==
            [(task, 1, question)], "expected one pending question")
    print("\n1. 記録上の着手状況と判断待ち（ワーカーの稼働監視ではありません）")
    print(dots("status"))
    dots("decision", task, "--answer", answer, "--number", "1")
    require(not json.loads(dots("decisions", "--json"))["decisions"], "answer not recorded")
    require(answer in dots("handoff", task, "--brief"), "answer missing from handoff")
    print(f"\n2. 回答例 #1：{answer} 次の引き継ぎに反映。")

    def evidence(revision):
        dots("evidence", task, "--revision", revision, "--criterion", "1", "--result", "pass",
             "--summary", "サンプル：0件の案内表示を確認した想定")

    def check_submission(passed, unverified):
        record = json.loads(dots("inspect", task, "--json"))["task"]
        require(record["state"] == "in_review" and record["submitted_revision"] == B
                and record["counts"] == {"pass": passed, "total": 1, "unverified": unverified,
                                         "not-run": 0, "fail": 0}, "unexpected revision or results")

    evidence(A)
    dots("transition", task, "in_review", "--revision", B)
    check_submission(0, 1)
    print("3. B を提出：A の合格記録しかないため、B の検証済み条件は 0/1。")
    evidence(B)
    check_submission(1, 0)
    print("4. B の合格記録を追加：1/1。タスクはまだレビュー中。")
    # This models a separate human decision, not a policy for approving real work.
    dots("review", task, "--expect-revision", B, "--decision", "approve",
         "--summary", "サンプル：担当レビュアーが B の提出内容を確認し、承認した想定")
    final = json.loads(dots("inspect", task, "--json"))["task"]
    require(final["state"] == "done" and final["latest_review"]["revision"] == B
            and final["latest_review"]["decision"] == "approve", "sample review not recorded")
    print("\n5. 手動レビュー判断の記録例：対象 B を指定して承認。最終状態：")
    print(dots("status"))


def main():
    if len(sys.argv) != 1:
        print("Usage: python3 examples/demo.py (no arguments)", file=sys.stderr)
        return 2
    try:
        with tempfile.TemporaryDirectory(prefix="dots-demo-") as workspace:
            demonstrate(Path(workspace).resolve())
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"Demo failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
