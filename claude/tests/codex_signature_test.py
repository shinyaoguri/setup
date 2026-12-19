#!/usr/bin/env python3
"""setup#354。配布した hooks.json の matcher と command を通し、GitHub には送らない。"""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from hookenv import clean_env

HOOKS = Path(__file__).resolve().parents[2] / "codex" / "hooks.json"
GITHUB = "mcp__codex_apps__github_"
SIGNATURE = "---\n<sub>🤖 Assisted by Codex (GPT-6.3 Astra)</sub>"
SIGNED = "確認しました。\n\n" + SIGNATURE


class SignatureTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = self.root / ".codex" / "hooks.json"
        config.parent.mkdir()
        config.symlink_to(HOOKS)
        self.groups = json.loads(config.read_text())["hooks"].get("PreToolUse", [])

    def run_hook(self, tool="Bash", model="gpt-6.3-astra", **args):
        payload = dict(hook_event_name="PreToolUse", tool_name=tool, model=model,
                       cwd=str(self.root), tool_input=args)
        for group in self.groups:
            if re.search(group["matcher"], tool):
                for hook in group["hooks"]:
                    result = subprocess.run(
                        ["/bin/sh", "-c", hook["command"]], cwd=self.root,
                        input=json.dumps(payload), text=True, capture_output=True,
                        timeout=5, check=True, env=clean_env(HOME=str(self.root)),
                    )
                    if result.stdout:
                        decision = json.loads(result.stdout)["hookSpecificOutput"]
                        self.assertEqual(decision["hookEventName"], "PreToolUse")
                        self.assertEqual(decision["permissionDecision"], "deny")
                        return decision["permissionDecisionReason"]
        return ""

    def test_missing_or_inaccurate_signature(self):
        for body in ("本文", SIGNED.replace("6.3 Astra", "6"), SIGNED.replace("Astra", "Sol"),
                     SIGNED + "\n追記", SIGNED.replace("---\n", "")):
            with self.subTest(body=body):
                self.assertIn(SIGNATURE, self.run_hook(command=f"gh issue comment 1 -b '{body}'"))

    def test_gh_writes(self):
        for args in ("issue create -t t", "pr create", "pr revert 1", "pr comment 1",
                     "issue comment 1", "pr review 1 --comment"):
            with self.subTest(args=args):
                cmd = f"gh -R owner/repo {args} --body="
                self.assertIn(SIGNATURE, self.run_hook(command=cmd + "本文"))
                self.assertFalse(self.run_hook(command=cmd + f"'{SIGNED}'"))

    def test_read_only_and_existing_text(self):
        for cmd in ("gh issue view 1", "gh pr merge --body x", "gh issue edit 1 -b x",
                    "gh pr review 1 --approve", "gh issue comment --help",
                    "echo 'gh pr comment 1 -b x'", "gh pr comment 1 --delete-last --yes"):
            with self.subTest(cmd=cmd):
                self.assertFalse(self.run_hook(command=cmd))

    def test_each_post_needs_its_own_signature(self):
        for cmd in (f"echo '{SIGNED}' && gh pr create --fill",
                    f"gh pr comment 1 -b '{SIGNED}'\ngh issue comment 2 -b x",
                    f"gh pr create -t '{SIGNED}' -b x", "gh pr view --help && gh pr comment 1 -b x"):
            with self.subTest(cmd=cmd):
                self.assertIn(SIGNATURE, self.run_hook(command=cmd))

    def test_files_and_heredocs(self):
        path = self.root / "my post.md"
        for body in ("本文", SIGNED):
            path.write_text(body)
            for cmd in ("gh pr create --body-file 'my post.md'",
                        f"gh pr create -F - <<'END'\n{body}\nEND",
                        f"""gh issue comment 1 -b "$(cat <<'END'\n{body}\nEND\n)" """):
                with self.subTest(cmd=cmd, body=body):
                    self.assertEqual(bool(self.run_hook(command=cmd)), body != SIGNED)
        self.assertIn(SIGNATURE, self.run_hook(command="gh pr create -F missing.md"))

    def test_additional_cli_forms(self):
        for cmd in ("gh issue close 1 --comment", "gh pr reopen 1 -c",
                    "VAR=x /opt/homebrew/bin/gh pr comment 1 -b"):
            self.assertIn(SIGNATURE, self.run_hook(command=cmd + " x"))
            self.assertFalse(self.run_hook(command=cmd + f" '{SIGNED}'"))
        self.assertFalse(self.run_hook(command="gh issue comment 1 --edit-last -b x"))
        self.assertIn(SIGNATURE, self.run_hook(command="gh issue comment 1 --edit-last --create-if-none -b x"))
        self.assertIn(SIGNATURE, self.run_hook(command="gh issue view 1 # 確認\ngh pr comment 1 -b x"))
        self.assertIn(SIGNATURE, self.run_hook(command="gh issue comment 1 -b '--help'"))
        self.assertIn(SIGNATURE, self.run_hook(command="gh pr create --body-file -"))

    def test_connector(self):
        for name, field in (("create_issue", "body"), ("create_pull_request", "body"),
                            ("add_comment_to_issue", "comment"), ("reply_to_review_comment", "comment"),
                            ("add_review_to_pr", "review")):
            with self.subTest(name=name):
                self.assertIn(SIGNATURE, self.run_hook(GITHUB + name, **{field: "本文"}))
                self.assertFalse(self.run_hook(GITHUB + name, **{field: SIGNED}))
        self.assertIn(SIGNATURE, self.run_hook(GITHUB + "create_issue", title="t"))
        self.assertFalse(self.run_hook(GITHUB + "update_issue", body="訂正"))
        self.assertFalse(self.run_hook(GITHUB + "add_review_to_pr", action="APPROVE"))

    def test_review_inline_comments(self):
        tool = GITHUB + "add_review_to_pr"
        self.assertIn(SIGNATURE, self.run_hook(tool, review=SIGNED, file_comments=[
            {"body": SIGNED}, {"body": "指摘"}]))
        self.assertFalse(self.run_hook(tool, review=SIGNED, file_comments=[{"body": SIGNED}]))

    def test_model_comes_from_the_call(self):
        for model, display in (("gpt-6.2-sol", "GPT-6.2 Sol"), ("gpt-6.3", "GPT-6.3"),
                               ("future-model", "future-model")):
            expected = SIGNED.replace("GPT-6.3 Astra", display)
            tool = GITHUB + "create_issue"
            self.assertIn(expected.split("\n")[-1], self.run_hook(tool, model, body=SIGNED))
            self.assertFalse(self.run_hook(tool, model, body=expected))
        self.assertIn("Codex</sub>", self.run_hook(GITHUB + "create_issue", None))

    def test_coauthors_and_project_links(self):
        body = SIGNED.replace("Codex", "[Codex](https://developers.openai.com/codex)")
        body = body.replace("</sub>", " and Claude Code (Opus 5.5)</sub>")
        self.assertFalse(self.run_hook(GITHUB + "create_issue", body=body))
        self.assertIn(SIGNATURE, self.run_hook(GITHUB + "create_issue", body=body.replace("6.3", "6")))


if __name__ == "__main__":
    unittest.main()
