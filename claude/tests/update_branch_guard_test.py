#!/usr/bin/env python3
"""claude/update-branch-guard.py のテスト。

フックの契約 (stdin の JSON → deny の JSON、あるいは無出力) をサブプロセス経由で
検証する。判定材料はコマンド文字列だけなので、外のコマンドは一切実行しない。

    python3 claude/tests/update_branch_guard_test.py
"""

import json
import subprocess
import unittest
from pathlib import Path

from hookenv import clean_env

SCRIPT = Path(__file__).resolve().parent.parent / "update-branch-guard.py"

# setup#345 で実際に打たれた形 (typedcode#919)
INCIDENT = "gh pr update-branch 919 --rebase"

# deny になるもの: (説明, コマンド)
DENIED = [
    ("実害の実物の形", INCIDENT),
    ("旗が番号の前", "gh pr update-branch --rebase 919"),
    ("-R が gh の直後", "gh -R o/r pr update-branch 1 --rebase"),
    ("--repo= の形", "gh --repo=o/r pr update-branch 1 --rebase"),
    ("--rebase=true", "gh pr update-branch 1 --rebase=true"),
    ("絶対パスの gh", "/opt/homebrew/bin/gh pr update-branch 1 --rebase"),
    ("&& の後ろ", "git fetch && gh pr update-branch 1 --rebase"),
    ("; の後ろ", "cd repo; gh pr update-branch 1 --rebase"),
    ("パイプの前", "gh pr update-branch 1 --rebase | tee log"),
    ("改行の後ろ", "cd repo\ngh pr update-branch 1 --rebase"),
    ("行の継続", "gh pr update-branch 1 \\\n  --rebase"),
    ("サブシェルの中", "(cd repo && gh pr update-branch 1 --rebase)"),
    ("コマンド置換の中", "out=$(gh pr update-branch 1 --rebase)"),
    ("二重引用符の中のコマンド置換", 'echo "$(gh pr update-branch 1 --rebase)"'),
    ("環境変数の前置き", "GH_REPO=o/r gh pr update-branch 1 --rebase"),
    ("env の前置き", "env GH_REPO=o/r gh pr update-branch 1 --rebase"),
    ("xargs で番号を渡す", "echo 919 | xargs -I{} gh pr update-branch {} --rebase"),
    ("for の本体", "for n in 919 920; do gh pr update-branch $n --rebase; done"),
    ("bash -c の中", "bash -c 'gh pr update-branch 1 --rebase'"),
    ("bash -lc の中", 'bash -lc "gh pr update-branch 1 --rebase"'),
    ("eval の中", "eval 'gh pr update-branch 1 --rebase'"),
    ("gh api の -f", "gh api -X PUT repos/o/r/pulls/1/update-branch -f update_method=rebase"),
    ("gh api の -F", "gh api -X PUT repos/o/r/pulls/1/update-branch -F update_method=rebase"),
    ("gh api の --field", "gh api --method PUT /repos/o/r/pulls/1/update-branch --field update_method=rebase"),
    ("gh api の --raw-field=", "gh api -X PUT repos/o/r/pulls/1/update-branch --raw-field=update_method=rebase"),
    ("gh api の -f に値を詰めた形", "gh api -X PUT repos/o/r/pulls/1/update-branch -fupdate_method=rebase"),
    ("gh api のプレースホルダ", "gh api -X PUT 'repos/{owner}/{repo}/pulls/1/update-branch' -f update_method=rebase"),
    ("gh api の引用した値", "gh api -X PUT repos/o/r/pulls/1/update-branch -f 'update_method=rebase'"),
    (
        "GraphQL の updatePullRequestBranch",
        "gh api graphql -f query='mutation { updatePullRequestBranch(input: "
        '{pullRequestId: "PR_x", updateMethod: REBASE}) { clientMutationId } }\'',
    ),
]

# 素通しになるもの: (説明, コマンド)
ALLOWED = [
    ("merge 方式の update-branch", "gh pr update-branch 919"),
    ("-R 付きの merge 方式", "gh -R o/r pr update-branch 919"),
    ("--rebase=false", "gh pr update-branch 919 --rebase=false"),
    ("gh pr view", "gh pr view 919"),
    ("手元の rebase", "git rebase main"),
    ("手元の rebase と force push", "git rebase origin/main && git push --force-with-lease"),
    ("--help", "gh pr update-branch --help"),
    ("--rebase の使い方を尋ねる", "gh pr update-branch --rebase --help"),
    ("echo の二重引用符の中", 'echo "gh pr update-branch --rebase"'),
    ("echo の単一引用符の中", "echo 'gh pr update-branch 919 --rebase'"),
    ("コミットメッセージの中", "git commit -m 'docs: gh pr update-branch 919 --rebase を禁じる'"),
    ("gh の本文の中", 'gh issue comment 1 --body "gh pr update-branch 919 --rebase は署名を失う"'),
    ("grep のパターン", "grep -rn 'update-branch --rebase' docs/"),
    ("heredoc の本文", "cat <<'EOF' > note.md\ngh pr update-branch 919 --rebase\nEOF"),
    ("コメント", "gh pr update-branch 919  # --rebase は使わない"),
    ("別の gh のサブコマンドの --rebase", "gh pr merge 919 --rebase"),
    ("gh api の merge 方式", "gh api -X PUT repos/o/r/pulls/1/update-branch -f update_method=merge"),
    ("gh api の既定 (方式なし)", "gh api -X PUT repos/o/r/pulls/1/update-branch"),
    ("別のエンドポイントの rebase", "gh api -X PUT repos/o/r/pulls/1/merge -f merge_method=rebase"),
    ("リポジトリ名が update-branch", "gh api -X PATCH repos/o/update-branch/pulls/1 -f update_method=rebase"),
    ("引用が閉じないコマンド", "gh pr update-branch 919 --rebase 'oops"),
]


class HookTestCase(unittest.TestCase):
    def run_hook(self, command, env=None):
        return subprocess.run(
            [str(SCRIPT)],
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
            capture_output=True,
            text=True,
            timeout=30,
            env=clean_env(**(env or {})),
        )

    def assert_allowed(self, command):
        result = self.run_hook(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "", f"素通しのはずが止めた: {command}")

    def assert_denied(self, command):
        result = self.run_hook(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(result.stdout.strip(), "", f"止めるはずが素通しした: {command}")
        payload = json.loads(result.stdout)
        decision = payload["hookSpecificOutput"]["permissionDecision"]
        self.assertEqual(decision, "deny", result.stdout)
        return payload["hookSpecificOutput"]["permissionDecisionReason"]

    # --- サーバー上の rebase は止める -------------------------------------

    def test_サーバー上の_rebase_を止める(self):
        for label, command in DENIED:
            with self.subTest(label):
                self.assert_denied(command)

    # --- 署名を失わないもの・コマンドでないものは素通し --------------------

    def test_署名を失わないものは素通し(self):
        for label, command in ALLOWED:
            with self.subTest(label):
                self.assert_allowed(command)

    # --- 差し戻しの文面 ----------------------------------------------------

    def test_理由が_merge_方式の打ち直しを示す(self):
        reason = self.assert_denied(INCIDENT)
        self.assertIn("gh pr update-branch <番号>\n", reason)
        self.assertIn("required_signatures", reason)

    def test_理由が_Dependabot_に頼む形を示す(self):
        reason = self.assert_denied(INCIDENT)
        self.assertIn("@dependabot rebase", reason)

    def test_理由が実害の出どころを名乗る(self):
        reason = self.assert_denied(INCIDENT)
        self.assertIn("setup#345", reason)

    # --- 無効化スイッチ ----------------------------------------------------

    def test_スイッチで黙る(self):
        result = self.run_hook(INCIDENT, env={"CLAUDE_UPDATE_BRANCH_GUARD": "0"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "")

    def test_0_以外は無効化の意思表示ではない(self):
        result = self.run_hook(INCIDENT, env={"CLAUDE_UPDATE_BRANCH_GUARD": "1"})
        self.assertNotEqual(result.stdout.strip(), "")

    # --- 契約 --------------------------------------------------------------

    def test_コマンドが無い入力でも落ちない(self):
        result = subprocess.run(
            [str(SCRIPT)],
            input=json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/tmp/x"}}),
            capture_output=True,
            text=True,
            timeout=30,
            env=clean_env(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "")

    def test_JSON_でない入力でも落ちない(self):
        result = subprocess.run(
            [str(SCRIPT)], input="not json", capture_output=True, text=True,
            timeout=30, env=clean_env(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
