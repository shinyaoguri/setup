#!/usr/bin/env python3
"""bin/git-wt-clean のテスト (issue #319)。

Stop hook が全リポジトリの全ターンで流すので、**消しても失うものが無い worktree だけを
消す**ことを固定する。消す側 (clean・参照済み・無活動) と残す側 (変更あり・追跡外あり・
locked・未参照のコミット・最近の活動・呼び出し元・メイン) を 1 件ずつ並べる。
残す worktree から SwiftPM のビルド生成物だけを消すこと、1 日 1 回の巡回も見る (issue #363)。
mokume の共有ビルドは、いまの Swift と違う版の古いものだけを消す (issue #374)。

    python3 claude/tests/git_wt_clean_test.py
"""

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from hookenv import clean_env

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO / "bin" / "git-wt-clean"
OLD = time.time() - 30 * 86400
# 畳まれた worktree の近道 (既定 1 日) には届き、通常の閾値 (既定 7 日) には届かない
TWO_DAYS = time.time() - 2 * 86400


class GitWtCleanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        gitconfig = self.root / "gitconfig"
        gitconfig.write_text(
            "[user]\n\tname = t\n\temail = t@example.com\n"
            "[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n"
        )
        # 共有ビルドは HOME の下を見るので、本物の HOME を渡さない
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.fake_swift("Apple Swift version 6.4.4 (swiftlang-6.4.4.3.6 clang-2100.5.3.3)")
        self.env = clean_env(
            HOME=str(self.root / "home"), PATH=f"{self.bin}:{os.environ['PATH']}",
            GIT_CONFIG_GLOBAL=str(gitconfig), GIT_CONFIG_NOSYSTEM="1",
            GIT_CEILING_DIRECTORIES=str(self.root),
            XDG_CACHE_HOME=str(self.root / "cache"),
        )
        self.main = self.root / "main"
        self.git("init", "-q", str(self.main), cwd=self.root)
        (self.main / ".gitignore").write_text("build/\n.build*/\n")
        (self.main / "a.txt").write_text("a\n")
        self.git("add", ".")
        self.git("commit", "-qm", "init")

    def fake_swift(self, version, status=0):
        swift = self.bin / "swift"
        swift.write_text(f"#!/bin/sh\necho 'swift-driver version: 1.0 {version}'\nexit {status}\n")
        swift.chmod(0o755)

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", *args], cwd=cwd or self.main, env=self.env, check=True,
            capture_output=True, text=True,
        ).stdout

    def add(self, name, *extra, old=True):
        path = self.root / name
        self.git("worktree", "add", "-q", *extra, str(path))
        if old:
            self.age(path)
        return path

    def age(self, path, when=OLD):
        admin = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path).strip())
        for f in ("HEAD", "index", "logs/HEAD"):
            if (admin / f).exists():
                os.utime(admin / f, (when, when))

    def with_origin(self):
        """裸のリモートに main を置き、origin/HEAD を張る (既定ブランチの比較相手)。"""
        bare = self.root / "origin.git"
        self.git("init", "-q", "--bare", str(bare), cwd=self.root)
        self.git("remote", "add", "origin", str(bare))
        self.git("push", "-q", "-u", "origin", "main")
        self.git("remote", "set-head", "origin", "main")

    def branch_with_change(self, name, content):
        """main から切ったブランチに 1 コミット足した worktree を作る。"""
        path = self.add(name, "-b", name, old=False)
        (path / "a.txt").write_text(content)
        self.git("commit", "-qam", name, cwd=path)
        return path

    def run_script(self, *args, cwd=None):
        return subprocess.run(
            [str(SCRIPT), *args], cwd=cwd or self.main, env=self.env,
            capture_output=True, text=True, timeout=60,
        )

    def listed(self, cwd=None):
        result = self.run_script("--list", cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {Path(p).resolve() for p in result.stdout.splitlines()}

    # --- 消す側 -------------------------------------------------------------

    def test_lists_old_clean_branch_worktree(self):
        path = self.add("branch", "-b", "feat/x")
        self.assertEqual(self.listed(), {path})

    def test_lists_old_clean_detached_worktree_on_referenced_commit(self):
        path = self.add("detached", "--detach")
        self.assertEqual(self.listed(), {path})

    def test_ignored_files_do_not_keep_a_worktree(self):
        """ビルド生成物は再生成できる。容量の大半はここなので、残す理由にしない。"""
        path = self.add("built", "--detach")
        (path / "build").mkdir()
        (path / "build" / "out.bin").write_text("x")
        self.age(path)
        self.assertEqual(self.listed(), {path})

    def test_listing_does_not_reset_the_idle_clock(self):
        """hook は毎ターン流す。判定の status が index を書き直すと、無活動の時計が
        毎回巻き戻って永遠に消えない。"""
        path = self.add("detached", "--detach")
        (path / "a.txt").touch()  # stat 情報をずらし、status に index を書き直す理由を作る
        self.age(path)
        self.listed()
        self.assertEqual(self.listed(), {path})

    def test_clean_removes_and_keeps_branch(self):
        path = self.add("branch", "-b", "feat/x")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(path.exists())
        self.assertIn("feat/x", self.git("branch", "--list", "feat/x"))

    def test_clean_prunes_registrations_whose_directory_is_gone(self):
        path = self.add("gone", "--detach")
        subprocess.run(["rm", "-rf", str(path)], check=True)
        self.assertEqual(self.run_script().returncode, 0)
        self.assertNotIn(str(path), self.git("worktree", "list"))

    def test_lists_folded_worktree_after_one_day(self):
        """squash merge 済み (同じ変更が別のコミットで main に入った) なら 7 日待たない。"""
        self.with_origin()
        path = self.branch_with_change("feat-done", "done\n")
        (self.main / "a.txt").write_text("done\n")
        self.git("commit", "-qam", "squash of feat-done")
        self.git("push", "-q", "origin", "main")
        self.age(path, TWO_DAYS)
        self.assertEqual(self.listed(), {path})

    def test_lists_worktree_whose_upstream_is_gone_after_one_day(self):
        """merge でリモートのブランチが消えた (追跡先が gone) なら 7 日待たない。"""
        self.with_origin()
        path = self.branch_with_change("feat-gone", "gone\n")
        self.git("push", "-q", "-u", "origin", "feat-gone", cwd=path)
        self.git("push", "-q", "origin", "--delete", "feat-gone")
        self.git("fetch", "-q", "--prune", "origin")
        self.age(path, TWO_DAYS)
        self.assertEqual(self.listed(), {path})

    def test_merged_days_threshold_is_configurable(self):
        self.with_origin()
        path = self.add("same", "--detach", old=False)
        result = self.run_script("--list", "--merged-days", "0")
        self.assertEqual({Path(p).resolve() for p in result.stdout.splitlines()}, {path})

    # --- 残す側 -------------------------------------------------------------

    def test_keeps_unfolded_worktree_for_the_full_days(self):
        """main に入っていない仕事は、2 日では消さない (通常の 7 日を待つ)。"""
        self.with_origin()
        path = self.branch_with_change("feat-open", "open\n")
        self.age(path, TWO_DAYS)
        self.assertEqual(self.listed(), set())

    def test_keeps_folded_worktree_active_within_a_day(self):
        """畳まれていても、1 日以内に触ったものは使い途中かもしれないので残す。"""
        self.with_origin()
        self.add("fresh", "--detach", old=False)
        self.assertEqual(self.listed(), set())

    def test_app_worktree_does_not_take_the_folded_shortcut(self):
        """アプリが作った worktree はアプリが回収するので、近道に乗せず 7 日のまま。"""
        self.with_origin()
        path = self.add("app", "--detach")
        admin = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path).strip())
        (admin / "claude-desktop-worktree").touch()
        self.age(path, TWO_DAYS)
        self.assertEqual(self.listed(), set())

    def test_without_a_remote_folded_shortcut_is_off(self):
        """比べる既定ブランチが無ければ、近道は使わない。"""
        path = self.add("noremote", "--detach")
        self.age(path, TWO_DAYS)
        self.assertEqual(self.listed(), set())

    def test_keeps_tracked_changes(self):
        path = self.add("dirty", "--detach")
        (path / "a.txt").write_text("changed\n")
        self.age(path)
        self.assertEqual(self.listed(), set())

    def test_keeps_untracked_files(self):
        path = self.add("untracked", "--detach")
        (path / "new.txt").write_text("new\n")
        self.age(path)
        self.assertEqual(self.listed(), set())

    def test_keeps_locked(self):
        self.add("locked", "--detach", "--lock")
        self.assertEqual(self.listed(), set())

    def test_keeps_detached_commit_that_no_ref_contains(self):
        path = self.add("orphan", "--detach")
        (path / "a.txt").write_text("b\n")
        self.git("commit", "-qam", "only here", cwd=path)
        self.age(path)
        self.assertEqual(self.listed(), set())

    def test_keeps_recently_active(self):
        self.add("recent", "--detach", old=False)
        self.assertEqual(self.listed(), set())

    def test_days_threshold_is_configurable(self):
        path = self.add("recent", "--detach", old=False)
        result = self.run_script("--list", "--days", "0")
        self.assertEqual({Path(p).resolve() for p in result.stdout.splitlines()}, {path})

    def test_keeps_the_callers_worktree(self):
        path = self.add("caller", "--detach")
        (path / "sub").mkdir()
        self.assertEqual(self.listed(cwd=path / "sub"), set())

    def test_never_lists_main(self):
        self.assertEqual(self.listed(), set())

    def test_clean_with_nothing_to_remove_keeps_everything(self):
        path = self.add("dirty", "--detach")
        (path / "a.txt").write_text("changed\n")
        self.age(path)
        self.assertEqual(self.run_script().returncode, 0)
        self.assertTrue((path / "a.txt").exists())

    # --- 呼び出し元の環境 -----------------------------------------------------

    def test_alias_from_a_worktree_judges_each_worktree_by_itself(self):
        """`!` エイリアスを worktree の中から呼ぶと、git は GIT_DIR をその worktree に
        固定して渡す。引き継ぐと、どの worktree を見ても呼び出し元の状態が返る。"""
        old = self.add("old", "--detach")
        caller = self.add("caller", "--detach", old=False)
        out = self.git("-c", f"alias.wt=!{SCRIPT} --list", "wt", cwd=caller)
        self.assertEqual({Path(p).resolve() for p in out.splitlines()}, {old})

    # --- 残す worktree のビルド生成物 (issue #363) ------------------------------

    def orphan(self, name="orphan"):
        """未参照のコミットを積んだ worktree。worktree ごとは消せない。"""
        path = self.add(name, "--detach", old=False)
        (path / "a.txt").write_text(name)
        self.git("commit", "-qam", "only here", cwd=path)
        self.age(path)
        return path

    def swift_build(self, parent, name=".build", when=OLD):
        """SwiftPM が作るビルドフォルダの形。test-log.txt は SwiftPM のものではない。"""
        build = parent / name
        for d in ("checkouts/dep", "repositories", "out/Products/Debug", "arm64-apple-macosx/debug"):
            (build / d).mkdir(parents=True)
        for f in ("checkouts/dep/x.swift", "out/Products/Debug/app", "arm64-apple-macosx/debug/app",
                  "workspace-state.json", "manifest.pif", "test-log.txt"):
            (build / f).write_text("x")
            os.utime(build / f, (when, when))
        (build / "debug").symlink_to("out/Products/Debug")
        return build

    def builds(self, *args, cwd=None):
        result = self.run_script("--list-builds", *args, cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {Path(p).resolve() for p in result.stdout.splitlines()}

    def test_cleans_builds_of_a_kept_worktree_but_not_its_work(self):
        path = self.orphan()
        head = self.git("rev-parse", "HEAD", cwd=path)
        build = self.swift_build(path)
        self.assertEqual(self.builds(), {build})
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p.name for p in build.iterdir()], ["test-log.txt"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=path), head)
        self.assertEqual((path / "a.txt").read_text(), "orphan")
        self.assertEqual(self.builds(), set())

    def test_cleans_builds_of_a_worktree_with_uncommitted_changes(self):
        path = self.add("dirty", "--detach")
        (path / "a.txt").write_text("changed\n")
        build = self.swift_build(path)
        self.assertEqual(self.run_script().returncode, 0)
        self.assertFalse((build / "out").exists())
        self.assertEqual((path / "a.txt").read_text(), "changed\n")

    def test_finds_nested_and_renamed_builds(self):
        """サンプルごとの .build と、別名のビルドフォルダ (--scratch-path)。"""
        path = self.orphan()
        nested = path / "Examples" / "One Two"
        nested.mkdir(parents=True)
        (nested / "Package.swift").write_text("//")
        self.assertEqual(
            self.builds(), set(), "ビルドが無いのに挙げた")
        expected = {self.swift_build(nested), self.swift_build(path, ".build-63")}
        self.assertEqual(self.builds(), expected)

    def test_status_does_not_postpone_the_build_cleanup(self):
        """`git status` は index を書き直す。覗いただけで 7 日延びないよう、index は見ない。"""
        path = self.orphan()
        build = self.swift_build(path)
        admin = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path).strip())
        os.utime(admin / "index")
        self.assertEqual(self.builds(), {build})

    def test_keeps_builds_that_are_not_swiftpm(self):
        path = self.orphan()
        (path / "build").mkdir()
        (path / "build" / "out").mkdir()
        self.assertEqual(self.builds(), set())

    def test_keeps_builds_git_does_not_ignore(self):
        path = self.orphan()
        self.swift_build(path, "scratch")
        self.assertEqual(self.builds(), set())

    def test_keeps_recently_built(self):
        """git の操作が無くても、ビルドしていれば使っている。"""
        path = self.orphan()
        self.swift_build(path, when=TWO_DAYS)
        self.assertEqual(self.builds(), set())
        self.assertEqual(len(self.builds("--days", "1")), 1)

    def test_keeps_builds_of_recently_committed_worktree(self):
        path = self.orphan()
        self.swift_build(path)
        self.age(path, time.time())
        self.assertEqual(self.builds(), set())

    def test_keeps_builds_of_locked_main_and_caller(self):
        locked = self.orphan("locked")
        self.git("worktree", "lock", str(locked))
        caller = self.orphan("caller")
        for path in (locked, caller, self.main):
            self.swift_build(path)
        self.assertEqual(self.builds(cwd=caller), set())

    # --- 他のリポジトリの巡回 (issue #363) --------------------------------------

    def other_repo(self):
        """巡回先の root に別のリポジトリを置き、その古い worktree を返す。"""
        root = self.root / "repos"
        other = root / "other"
        self.git("clone", "-q", str(self.main), str(other), cwd=self.root)
        old = self.root / "other-old"
        self.git("worktree", "add", "-q", "--detach", str(old), cwd=other)
        self.age(old)
        self.git("config", "--global", "wt-clean.sweepRoot", str(root))
        return old

    def test_sweeps_other_repositories_under_the_root(self):
        old = self.other_repo()
        self.assertEqual(self.run_script().returncode, 0)
        self.assertFalse(old.exists())

    def test_sweeps_only_once_a_day(self):
        old = self.other_repo()
        self.run_script()
        self.git("worktree", "add", "-q", "--detach", str(old), cwd=self.root / "repos" / "other")
        self.age(old)
        self.run_script()
        self.assertTrue(old.exists(), "同じ日に 2 回巡回した")
        stamp = self.root / "cache" / "git-wt-clean" / "swept"
        os.utime(stamp, (TWO_DAYS, TWO_DAYS))
        self.run_script()
        self.assertFalse(old.exists(), "1 日過ぎても巡回しない")

    def test_does_not_sweep_without_a_root(self):
        old = self.other_repo()
        self.git("config", "--global", "--unset", "wt-clean.sweepRoot")
        self.run_script()
        self.assertTrue(old.exists())

    def test_listing_does_not_sweep(self):
        old = self.other_repo()
        self.listed()
        self.builds()
        self.assertTrue(old.exists())
        self.assertFalse((self.root / "cache").exists())

    def test_sweep_keeps_the_callers_worktree(self):
        """巡回は各リポのメインから見直すので、呼び出し元のリポを混ぜると守りが外れる。"""
        self.git("config", "--global", "wt-clean.sweepRoot", str(self.root))
        path = self.add("caller", "--detach")
        self.assertEqual(self.run_script(cwd=path).returncode, 0)
        self.assertTrue(path.exists())

    # --- mokume の共有ビルド (issue #374) --------------------------------------

    def shared_build(self, toolchain, when=OLD):
        store = self.root / "home/Library/Caches/mokume/build" / toolchain / "0.56.1"
        store.mkdir(parents=True)
        (store / "workspace-state.json").write_text("{}")
        os.utime(store / "workspace-state.json", (when, when))
        return store.parent

    def test_cleans_shared_builds_of_another_swift(self):
        old = self.shared_build("swiftlang-6.4.2.1.9")
        current = self.shared_build("swiftlang-6.4.4.3.6")
        resolve = self.shared_build("resolve")
        self.assertEqual(self.builds(), {old})
        self.assertTrue(old.exists(), "一覧が消した")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(old.exists())
        self.assertTrue(current.exists())
        self.assertTrue(resolve.exists())

    def test_keeps_recently_used_shared_builds(self):
        """Xcode を 2 つ使い分けている間は、いまの版でない側も使っている。"""
        old = self.shared_build("swiftlang-6.4.2.1.9", when=TWO_DAYS)
        self.run_script()
        self.assertTrue(old.exists())

    def test_keeps_shared_builds_when_the_swift_version_is_unknown(self):
        """いまの版が読めなければ、どれが古いか言えない。"""
        old = self.shared_build("swiftlang-6.4.2.1.9")
        self.fake_swift("error: no developer tools", status=1)
        self.run_script()
        self.assertTrue(old.exists())

    def test_cleans_shared_builds_only_once_a_day(self):
        self.run_script()
        old = self.shared_build("swiftlang-6.4.2.1.9")
        self.run_script()
        self.assertTrue(old.exists(), "同じ日に 2 回掃除した")

    def test_does_not_follow_a_linked_shared_build(self):
        target = self.root / "elsewhere"
        target.mkdir()
        root = self.root / "home/Library/Caches/mokume/build"
        root.mkdir(parents=True)
        (root / "swiftlang-6.4.2.1.9").symlink_to(target)
        self.assertEqual(self.builds(), set())

    # --- 使い方 -------------------------------------------------------------

    def test_rejects_bad_days(self):
        self.assertEqual(self.run_script("--days", "x").returncode, 64)

    def test_rejects_bad_merged_days(self):
        self.assertEqual(self.run_script("--merged-days", "-1").returncode, 64)

    def test_rejects_unknown_argument(self):
        self.assertEqual(self.run_script("--force").returncode, 64)

    def test_refuses_outside_a_repository(self):
        outside = self.root / "plain"
        outside.mkdir()
        self.assertEqual(self.run_script("--list", cwd=outside).returncode, 64)


if __name__ == "__main__":
    unittest.main()
