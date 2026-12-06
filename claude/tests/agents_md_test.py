#!/usr/bin/env python3
"""全エージェント共通の規約と、エージェントごとの差分の分け方を縛るテスト (setup#347)。

    agents/AGENTS.md       共通の正本。どのエージェントにも成り立つことだけを書く
    claude/CLAUDE.md       Claude Code 固有の差分。共通部分は `@~/.claude/AGENTS.md` で取り込む
    codex/AGENTS.codex.md  Codex 固有の差分
    codex/AGENTS.md        生成物 (bin/agents-md-build)。Codex には取り込み構文が無いため連結する

分け方は放っておくと崩れる — 共通に Claude の仕組みが紛れ込む、同じ箇条が両方に書かれて
片方だけ直される、共通を直して生成し忘れる。どれも目で見ても気付きにくいので、ここで落とす。
検査は「問題の一覧を返す純関数」にして、実データで空になることに加えて、壊した入力を
渡して確かに拾うことも見る (壊しても緑のままの構造テストを置かない)。

    python3 claude/tests/agents_md_test.py
"""

import importlib.machinery
import importlib.util
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ansible_tasks_test import without_comments

REPO = Path(__file__).resolve().parent.parent.parent
COMMON = REPO / "agents" / "AGENTS.md"
CLAUDE = REPO / "claude" / "CLAUDE.md"
CODEX_ONLY = REPO / "codex" / "AGENTS.codex.md"
CODEX_BUILT = REPO / "codex" / "AGENTS.md"
BUILD = REPO / "bin" / "agents-md-build"

IMPORT_LINE = "@~/.claude/AGENTS.md"

# Codex の project_doc_max_bytes の既定。超えた分は黙って切り捨てられる
CODEX_MAX_BYTES = 32 * 1024

# 共通部分に書いてはいけない語。エージェントの名前と、特定のエージェントにしか無い仕組みの名前。
# 大文字小文字は区別する (`claude/tests/...` のようなリポ内のパスは書いてよい)。
# 新しい仕組みを足したら、それが片方にしか無いならここにも足す
TOOL_SPECIFIC_TERMS = [
    "Claude", "Codex", "CLAUDE.md", "~/.claude", "~/.codex",
    "settings.json", "hooks.json", "config.toml",
    "PreToolUse", "auto mode", "autoMode", "auto-memory", "EnterPlanMode",
    "Explore", "Monitor", "TaskStop", "Auto-fix",
    "サブエージェント", "スキル", "プラグイン",
    "plan-gate", "plan-record", "git-safety-guard", "gh-comment-guard", "repo-standards",
]

# この長さに満たない行は重複を見ない (見出しや「---」まで拾うと、書き方の自由が無くなる)
MIN_DUPLICATE_CHARS = 30


def load_build():
    loader = importlib.machinery.SourceFileLoader("agents_md_build", str(BUILD))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def outside_fences(text):
    """コードフェンスの外の行。例として示した文字列は規約の本文に数えない。"""
    lines, fenced = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            lines.append(line)
    return lines


def tool_specific_terms(text):
    """共通部分に紛れ込んだエージェント固有の語。"""
    return [
        f"{term!r}: {line.strip()[:60]}"
        for line in outside_fences(text)
        for term in TOOL_SPECIFIC_TERMS
        if term in line
    ]


def normalized_lines(text):
    out = set()
    for line in outside_fences(text):
        line = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) >= MIN_DUPLICATE_CHARS:
            out.add(line)
    return out


def duplicated_lines(common, specific):
    """共通と個別の両方に在る行。片方だけ直されて食い違う元になる。"""
    return sorted(normalized_lines(common) & normalized_lines(specific))


def imports_common(claude_text):
    """CLAUDE.md が共通部分を取り込んでいるか (コードフェンスの中の @ は取り込まれない)。"""
    return any(line.strip() == IMPORT_LINE for line in outside_fences(claude_text))


class RealFilesTest(unittest.TestCase):
    def test_codex_agents_md_is_fresh(self):
        self.assertEqual(
            CODEX_BUILT.read_text(), load_build().build(),
            "codex/AGENTS.md が古い。bin/agents-md-build を流してコミットする",
        )

    def test_check_flag_passes(self):
        result = subprocess.run([str(BUILD), "--check"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_common_has_no_tool_specific_terms(self):
        self.assertEqual(tool_specific_terms(COMMON.read_text()), [])

    def test_no_duplicates_with_claude(self):
        self.assertEqual(duplicated_lines(COMMON.read_text(), CLAUDE.read_text()), [])

    def test_no_duplicates_with_codex(self):
        self.assertEqual(duplicated_lines(COMMON.read_text(), CODEX_ONLY.read_text()), [])

    def test_claude_imports_common(self):
        self.assertTrue(imports_common(CLAUDE.read_text()), f"claude/CLAUDE.md に {IMPORT_LINE} が無い")

    def test_codex_fits_in_project_doc_max_bytes(self):
        self.assertLess(len(CODEX_BUILT.read_bytes()), CODEX_MAX_BYTES)

    def test_built_file_contains_both_parts(self):
        built = CODEX_BUILT.read_text()
        self.assertIn(COMMON.read_text().strip(), built)
        self.assertIn(CODEX_ONLY.read_text().strip(), built)


class DistributionTest(unittest.TestCase):
    def test_claude_links_common_to_import_target(self):
        body = without_comments(REPO / "tasks" / "claude.yml")
        self.assertIn("{{ playbook_dir }}/agents/AGENTS.md", body)
        self.assertIn("/.claude/AGENTS.md", body)

    def test_codex_links_built_file(self):
        body = without_comments(REPO / "tasks" / "codex.yml")
        self.assertIn("{{ playbook_dir }}/codex/AGENTS.md", body)
        self.assertIn("/.codex/AGENTS.md", body)
        self.assertNotIn("AGENTS.codex.md", body, "差分だけのファイルを配ると共通部分が Codex へ届かない")


class BrokenInputTest(unittest.TestCase):
    """検査が確かに拾うこと。"""

    def test_tool_term_in_common(self):
        broken = COMMON.read_text() + "\n- PreToolUse フックが止める\n"
        self.assertTrue(tool_specific_terms(broken))

    def test_tool_term_inside_fence_is_ignored(self):
        self.assertEqual(tool_specific_terms("```\nClaude\n```\n"), [])

    def test_duplicate_bullet(self):
        line = next(l for l in COMMON.read_text().splitlines() if l.startswith("- ") and len(l) > 40)
        broken = CLAUDE.read_text() + "\n" + "-   " + line[2:] + "\n"
        self.assertTrue(duplicated_lines(COMMON.read_text(), broken))

    def test_missing_import(self):
        broken = CLAUDE.read_text().replace(IMPORT_LINE, "")
        self.assertFalse(imports_common(broken))

    def test_import_inside_fence_does_not_count(self):
        self.assertFalse(imports_common(f"```\n{IMPORT_LINE}\n```\n"))

    def test_stale_built_file_fails_check(self):
        """共通部分だけ直して組み立て直さないと --check が 1 で終わる。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("bin/agents-md-build", "agents/AGENTS.md",
                        "codex/AGENTS.codex.md", "codex/AGENTS.md"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / rel, root / rel)
            build = root / "bin" / "agents-md-build"
            ok = subprocess.run([str(build), "--check"], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

            with (root / "agents" / "AGENTS.md").open("a") as f:
                f.write("\n- 追記した規約\n")
            stale = subprocess.run([str(build), "--check"], capture_output=True, text=True)
            self.assertEqual(stale.returncode, 1)
            self.assertIn("追記した規約", stale.stdout)

            subprocess.run([str(build)], check=True)
            fresh = subprocess.run([str(build), "--check"], capture_output=True, text=True)
            self.assertEqual(fresh.returncode, 0, fresh.stdout + fresh.stderr)


if __name__ == "__main__":
    unittest.main()
