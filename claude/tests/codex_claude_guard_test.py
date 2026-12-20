#!/usr/bin/env python3
"""codex/claude-guard.py と、それを呼ぶ codex/hooks.json のテスト (setup#361)。

判定そのものは git_safety_guard_test.py と secret_output_guard_test.py が見る。ここで見るのは
**Codex が受け付ける形に直っているか**だけ。Codex は PreToolUse の `ask` と、入力の書き換えを
伴わない `allow` をフックの失敗として扱い、**コマンドをそのまま実行する**。異常終了と時間切れも
同じなので、読み替えを 1 つ落とすと無音で素通りする。

    python3 claude/tests/codex_claude_guard_test.py
"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from hookenv import clean_env

REPO = Path(__file__).resolve().parents[2]
HOOKS = REPO / "codex" / "hooks.json"
ADAPTER = REPO / "codex" / "claude-guard.py"
BACKUP_NS = "refs/claude/discarded"


def payload(command, cwd):
    """Codex 0.171.0 の pre-tool-use.command.input の形。"""
    return json.dumps({
        "session_id": "s", "turn_id": "t", "transcript_path": None, "cwd": str(cwd),
        "hook_event_name": "PreToolUse", "model": "gpt-6.3-astra", "permission_mode": "default",
        "tool_name": "Bash", "tool_input": {"command": command}, "tool_use_id": "u",
    })


def codex_reading(stdout):
    """Codex 0.171.0 の output_parser.rs と同じ読み方で (止める理由, 文脈) を返す。

    Codex が「未対応」として捨てる出力は、止まったことにせず失敗させる。
    """
    if not stdout.strip():
        return None, None
    output = json.loads(stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse", output
    decision = output.get("permissionDecision")
    reason = output.get("permissionDecisionReason")
    if decision is None:
        assert reason is None, f"判定の無い理由は Codex が捨てる: {output}"
        return None, output.get("additionalContext")
    assert decision == "deny", f"Codex はこの判定を捨てて実行する: {output}"
    assert reason and reason.strip(), "理由の無い deny は Codex が捨てて実行する"
    return reason, output.get("additionalContext")


class DistributedHooksTest(unittest.TestCase):
    """hooks.json に書いたコマンドを、配られる形 (symlink 越し) のまま流す。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = self.root / "home" / ".codex" / "hooks.json"
        config.parent.mkdir(parents=True)
        config.symlink_to(HOOKS)
        self.groups = json.loads(config.read_text())["hooks"]["PreToolUse"]
        self.repo = self.make_repo("repo")

    def make_repo(self, name):
        repo = self.root / name
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "a.txt").write_text("before\n")
        self.git(repo, "add", "a.txt")
        self.git(repo, "commit", "-q", "-m", "c")
        return repo

    def git(self, repo, *args):
        return subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=repo, check=True, capture_output=True, text=True,
        ).stdout

    def backups(self, repo):
        return self.git(repo, "for-each-ref", "--format=%(refname)", BACKUP_NS).split()

    def run_hooks(self, command, cwd=None, process_cwd=None):
        """matcher に合うフックを全部流し、Codex と同じく 1 つでも止めれば止まったとみなす。"""
        cwd = cwd or self.repo
        reasons, contexts = [], []
        for group in self.groups:
            if not re.search(group["matcher"], "Bash"):
                continue
            for hook in group["hooks"]:
                result = subprocess.run(
                    ["/bin/sh", "-c", hook["command"]], cwd=process_cwd or cwd,
                    input=payload(command, cwd), text=True, capture_output=True, timeout=30,
                    env=clean_env(HOME=str(self.root / "home"),
                                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com"),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                reason, context = codex_reading(result.stdout)
                reasons += [reason] if reason else []
                contexts += [context] if context else []
        return "\n".join(reasons), "\n".join(contexts)

    def test_discarding_changes_is_backed_up_and_reported(self):
        (self.repo / "a.txt").write_text("after\n")
        reason, context = self.run_hooks("git checkout -- a.txt")
        self.assertEqual(reason, "")
        [ref] = self.backups(self.repo)
        self.assertIn(ref, context, "退避先がモデルに伝わっていない")
        self.assertEqual(self.git(self.repo, "show", f"{ref}:a.txt"), "after\n")

    def test_backup_is_made_where_the_command_runs(self):
        """フックのプロセスはセッションの cwd で動く。コマンドの実行先は stdin の cwd にだけ入る。"""
        other = self.make_repo("other")
        (other / "a.txt").write_text("after\n")
        self.run_hooks("git checkout -- a.txt", cwd=other, process_cwd=self.repo)
        self.assertEqual(len(self.backups(other)), 1)
        self.assertEqual(self.backups(self.repo), [])

    def test_secret_files_are_not_committed(self):
        (self.repo / ".env").write_text("DUMMY=1\n")
        self.assertIn(".env", self.run_hooks("git add .env && git commit -m x")[0])
        self.git(self.repo, "add", "-f", ".env")
        self.assertIn(".env", self.run_hooks("git commit -m x")[0])

    def test_secret_values_do_not_reach_the_output(self):
        self.assertIn("secret-read", self.run_hooks("secret-read gyazo-token")[0])
        self.assertEqual(
            self.run_hooks("GH_TOKEN=$(secret-read gyazo-token) gh api user")[0], "")

    def test_what_claude_asks_about_is_stopped(self):
        for command in ("git clean -fd", "git push --force origin main"):
            with self.subTest(command=command):
                reason, _ = self.run_hooks(command)
                self.assertIn("ユーザー自身が", reason)

    def test_ordinary_commands_pass_silently(self):
        for command in ("git status", "ls", "git commit -m x"):
            with self.subTest(command=command):
                self.assertEqual(self.run_hooks(command), ("", ""))

    def test_existing_hook_keeps_its_position(self):
        """Codex は信頼を位置ごと (pre_tool_use:0:0) に記録する。前へ足すと既存の信頼が外れる。"""
        self.assertIn("gh-comment-guard.py", self.groups[0]["hooks"][0]["command"])
        self.assertEqual(len(self.groups[0]["hooks"]), 1)

    def test_hook_outlives_the_guard_timeout(self):
        """Codex 側の時間切れは素通しになる。先に変換側の時間切れで deny を返す。"""
        limit = int(re.search(r"^TIMEOUT = (\d+)", ADAPTER.read_text(), re.M)[1])
        hooks = [h for g in self.groups for h in g["hooks"] if "claude-guard.py" in h["command"]]
        self.assertEqual(len(hooks), 2)
        for hook in hooks:
            self.assertGreater(hook["timeout"], limit)


class FailureTest(unittest.TestCase):
    """ガードが判定を返せないときは止める。偽のガードを変換の隣に置いて流す。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "codex").mkdir()
        (self.root / "claude").mkdir()
        self.adapter = self.root / "codex" / ADAPTER.name
        shutil.copy(ADAPTER, self.adapter)

    def run_guard(self, body, cwd=None, stdin=None):
        if body is not None:
            guard = self.root / "claude" / "guard.sh"
            guard.write_text(f"#!/bin/bash\n{body}\n")
            guard.chmod(0o755)
        result = subprocess.run(
            ["/usr/bin/python3", "-I", str(self.adapter), "guard.sh"],
            input=payload("ls", cwd or self.root) if stdin is None else stdin,
            capture_output=True, text=True, timeout=20, env=clean_env(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return codex_reading(result.stdout)

    def test_silence_passes(self):
        self.assertEqual(self.run_guard("exit 0"), (None, None))

    def test_broken_guards_stop_the_command(self):
        unknown = json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "defer"}})
        for name, body in {
            "missing": None,
            "crash": "echo boom >&2; exit 3",
            "not json": "echo hello",
            "not an object": "echo '[]'",
            "no decision": "echo '{}'",
            "unknown decision": f"echo '{unknown}'",
        }.items():
            with self.subTest(name):
                reason, _ = self.run_guard(body)
                self.assertTrue(reason, "ガードが壊れているのに素通しした")
                self.assertIn("guard.sh", reason)

    def test_crash_reason_carries_stderr(self):
        self.assertIn("boom", self.run_guard("echo boom >&2; exit 3")[0])

    def test_deny_without_reason_still_stops(self):
        body = json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny"}})
        self.assertTrue(self.run_guard(f"echo '{body}'")[0])

    def test_timeout_stops_the_command(self):
        text, count = re.subn(r"^TIMEOUT = \d+", "TIMEOUT = 1", self.adapter.read_text(), flags=re.M)
        self.assertEqual(count, 1)
        self.adapter.write_text(text)
        self.assertTrue(self.run_guard("exec sleep 10")[0])

    def test_unreadable_input_and_missing_cwd_stop_the_command(self):
        self.assertTrue(self.run_guard("exit 0", stdin="not json")[0])
        self.assertTrue(self.run_guard("exit 0", cwd=self.root / "gone")[0])


if __name__ == "__main__":
    unittest.main()
