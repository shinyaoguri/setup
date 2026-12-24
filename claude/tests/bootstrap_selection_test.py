#!/usr/bin/env python3
"""すぐに要らないものを選ばせる仕組みの不変条件 (issue #191)。

対話そのものは自動で検証しにくいので、**壊れると困るところ**に絞って見る:

  - 宣言 (Brewfile.required / Brewfile.optional) を brew bundle が読めて、required の土台が
    optional へ落ちていないこと (issue #221)
  - **非対話で止まらないこと** — CI や無人実行で fzf を出すと、待ち続けて終わらない
  - **選んでいないものが入らないこと** — ここだけは本物の fzf を pty 上で動かして見る
    (issue #267)

    python3 claude/tests/bootstrap_selection_test.py
"""

import fcntl
import os
import pty
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

from brewfile import brewfile_entries
from hookenv import clean_env

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO / "sillicon_mac_setup.zsh"
REQUIRED = REPO / "Brewfile.required"
OPTIONAL = REPO / "Brewfile.optional"
BREW = shutil.which("brew")

def script_function(name):
    """本体から関数の定義を切り出す (`name() {` から、行頭の `}` まで)。

    定義行の後ろにコメント (`f() {  # $1=...`) が付く関数もあるので、改行までは読み飛ばす。
    """
    match = re.search(rf"^{name}\(\) \{{[^\n]*\n.*?^\}}\n", SCRIPT.read_text(), re.M | re.S)
    if match is None:
        raise AssertionError(f"{SCRIPT.name} に {name}() が見つからない")
    return match.group(0)


def code_lines(text):
    """コメント行を除いた行。説明文の中の言及を「読み手が居る」と数えないため。"""
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


class DeclarationTest(unittest.TestCase):
    """何をどちらへ宣言しているか (issue #191 / #221)。"""

    def setUp(self):
        self.required = brewfile_entries(REQUIRED)
        self.optional = brewfile_entries(OPTIONAL)

    def test_infrastructure_stays_required(self):
        """setup・playbook 自身か鍵まわりの前提は optional へ落とさない。

        落ちると、選ばなかったマシンで選択 UI か Step 6 が実行ファイル不在で失敗する。
        """
        for entry in (
            ("brew", "git"), ("brew", "ansible"), ("brew", "mas"), ("brew", "fzf"), ("brew", "gum"), ("brew", "gh"),
            ("cask", "claude-code"), ("cask", "secretive"),
            ("cask", "1password"), ("cask", "1password-cli"),
        ):
            with self.subTest(entry):
                self.assertIn(entry, self.required, f"{entry} が required から外れている")

    def test_fonts_stay_required(self):
        """フォントは割らない (アプリではなく表示の土台)。"""
        fonts = {name for kind, name in self.required if name.startswith("font-")}
        self.assertEqual(len(fonts), 8, fonts)

    def test_heavy_apps_are_optional(self):
        """実測で重いものが必須側に戻っていないこと (Office 2.7GB / ScanSnap 1.1GB)。"""
        for name in ("microsoft-office", "scansnap-home"):
            with self.subTest(name):
                self.assertIn(("cask", name), self.optional)

    def test_appstore_has_no_required_side(self):
        """App Store に必須は無い (無いと setup か playbook が壊れるものが無い)。"""
        self.assertEqual({e for e in self.required if e[0] == "mas"}, set())
        self.assertTrue({e for e in self.optional if e[0] == "mas"})

    def test_nothing_is_declared_twice(self):
        """両方に載ると、どちらの扱いなのか分からなくなる。"""
        self.assertEqual(self.required & self.optional, set())

    @unittest.skipUnless(BREW, "brew が無いので書式は見られない (CI は macOS runner)")
    def test_brew_bundle_reads_every_entry(self):
        """**読み手は brew bundle だけ**なので、書式の正しさは brew bundle 自身に聞く。

        宣言を数えた数と brew bundle が読めた数が揃っていること。書き損じた行
        (引用符の閉じ忘れ・mas の id 抜け) は brew bundle が読めないか、数が合わなくなる。
        """
        for path in (REQUIRED, OPTIONAL):
            with self.subTest(path.name):
                result = subprocess.run(
                    [BREW, "bundle", "list", "--all", f"--file={path}"],
                    capture_output=True, text=True, timeout=300,
                    env=clean_env(HOMEBREW_NO_AUTO_UPDATE="1"),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                listed = [l for l in result.stdout.splitlines() if l]
                self.assertEqual(
                    sorted(listed), sorted(name for _, name in brewfile_entries(path)),
                    result.stderr,
                )


class NonInteractiveTest(unittest.TestCase):
    """端末が無いときに選択を出さないこと。

    CI や無人実行で fzf を出すと入力が来ず、セッションが終わるまで待ち続ける。
    """

    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.workdir.cleanup)
        self.root = Path(self.workdir.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.trace = self.root / "fzf-was-called"
        # 呼ばれたら痕跡を残す偽 fzf。止まらないよう即座に終わる
        fzf = self.bin / "fzf"
        fzf.write_text(f'#!/bin/sh\ntouch "{self.trace}"\nexit 130\n')
        fzf.chmod(fzf.stat().st_mode | stat.S_IEXEC)

    def run_option_logic(self, *args):
        """スクリプト冒頭と同じ判定を、同じ書き方で走らせる。"""
        body = SCRIPT.read_text()
        start = body.index("OPTIONAL_MODE=ask")
        end = body.index('echo "============================================================"')
        env = clean_env(PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run(
            ["zsh", "-f", "-c", body[start:end] + '\nprintf "%s" "$OPTIONAL_MODE"', "zsh", *args],
            capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=30,
        )

    def test_falls_back_to_none_without_a_terminal(self):
        result = self.run_option_logic()
        self.assertEqual(result.stdout, "none", result.stderr)
        self.assertFalse(self.trace.exists(), "非対話なのに fzf を呼んだ")

    def test_with_optional_installs_everything(self):
        self.assertEqual(self.run_option_logic("--with-optional").stdout, "all")

    def test_no_optional_skips(self):
        self.assertEqual(self.run_option_logic("--no-optional").stdout, "none")

    def test_flags_are_documented_in_usage(self):
        body = SCRIPT.read_text()
        self.assertIn("--with-optional", body)
        self.assertIn("--no-optional", body)


class PreviewQuotingTest(unittest.TestCase):
    """fzf は {N} を**シェル引用して**渡す (issue #191)。

    文字列の中へ埋めると `'RunCatNeo'` のように引用符ごと表示される。preview は
    「何なのか分からないものを確かめる」ための窓なので、そこに実装の都合が漏れると
    読む側の負担になる。printf の引数として渡せば引用は剥がれる。
    """

    def preview_command(self, marker):
        """スクリプトから preview コマンド (fzf_select の第 2 引数) を取り出す。"""
        for line in code_lines(SCRIPT.read_text()):
            if marker in line:
                m = re.search(r"'([^']*" + re.escape(marker) + r"[^']*)'", line)
                self.assertIsNotNone(m, f"preview コマンドを読み取れない: {line}")
                return m.group(1)
        self.fail(f"{marker} を含む preview コマンドが無い")

    def test_appstore_preview_shows_no_quotes(self):
        cmd = self.preview_command("App Store アプリ (mas)")
        # fzf がするのと同じ引用をして実行する。名前に空白がある App Store アプリで見る
        cmd = cmd.replace("{2..}", "'Jump Desktop'").replace("{1}", "'mas'")
        out = subprocess.run(
            ["zsh", "-f", "-c", cmd], capture_output=True, text=True, check=True
        ).stdout
        self.assertIn("Jump Desktop", out)
        self.assertNotIn(
            "'", out, "fzf の引用符が preview に漏れている (printf の引数へ渡す)"
        )


class FnmGuardTest(unittest.TestCase):
    """fnm は optional になったので、無いマシンがある (issue #191)。"""

    def test_fnm_task_is_guarded(self):
        body = (REPO / "tasks" / "fnm.yml").read_text()
        self.assertIn("command -v fnm", body, "fnm の存在を見ていない")
        self.assertIn(
            "check_mode: false", body,
            "--check で判定タスクが skip され、下の when が rc を引けなくなる",
        )
        self.assertIn("fnm_present.rc | default(1) == 0", body)

    @unittest.skipUnless(sys.platform == "darwin", "macOS の同梱物を見る検査")
    def test_the_probe_works_without_a_shell(self):
        """`ansible.builtin.command` はシェルを介さず argv を exec する。

        `command` は本来シェル組み込みで、これが動くのは **macOS が
        /usr/bin/command を実行ファイルとして同梱している**から。無くなれば
        存在確認が rc != 0 を返し続け、「fnm が入っているのに永久に skip」へ倒れる
        — しかも `failed_when: false` なのでタスクは緑のままになる。
        """
        present = subprocess.run(
            ["command", "-v", "zsh"], capture_output=True, text=True
        )
        self.assertEqual(
            present.returncode, 0,
            "シェル無しで `command -v` が使えない (tasks/fnm.yml の判定が常に偽になる)",
        )
        self.assertTrue(present.stdout.strip(), "パスを返していない")

        absent = subprocess.run(
            ["command", "-v", "definitely-not-an-installed-program"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(
            absent.returncode, 0, "不在を rc で伝えていない (存在確認にならない)"
        )


class FakeBrewTestCase(unittest.TestCase):
    """偽 brew を PATH の先頭に置いて本体の関数を流す。"""

    #: 偽 brew の本体。引数を控え、broken を含む Brewfile の install だけ失敗する
    BREW_SCRIPT = (
        "#!/bin/sh\n"
        'echo "$*" >> "$BREW_LOG"\n'
        'case "$*" in *"bundle install"*broken*) echo "Installing broken has failed!" >&2; exit 1 ;; esac\n'
        'case "$*" in *"bundle check"*) cat "$BREW_CHECK_OUTPUT" >&2; exit 1 ;; esac\n'
        "exit 0\n"
    )

    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.workdir.cleanup)
        self.root = Path(self.workdir.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "brew.log"
        self.log.write_text("")
        self.check_output = self.root / "check-output"
        self.check_output.write_text("")
        brew = self.bin / "brew"
        brew.write_text(self.BREW_SCRIPT)
        brew.chmod(brew.stat().st_mode | stat.S_IEXEC)

    def run_functions(self, *names, script, stdin=None):
        """本体から関数を切り出し、本体と同じ set -e の下で流す。"""
        defs = "\n".join(script_function(name) for name in names)
        env = clean_env(
            PATH=f"{self.bin}:/usr/bin:/bin",
            BREW_LOG=str(self.log), BREW_CHECK_OUTPUT=str(self.check_output),
        )
        return subprocess.run(
            # -f: ~/.zshenv を読ませない。読むと /opt/homebrew/bin が偽 brew の前へ入り、
            # **本物の brew を呼んでしまう** (#199 のテストを書いているときに実際に踏んだ)
            ["zsh", "-f", "-c", "set -e\n" + defs + "\n" + script],
            capture_output=True, text=True, env=env, input=stdin, timeout=30,
        )


class BundleMissingTest(FakeBrewTestCase):
    """未導入の判定は brew bundle check の出力から取る (issue #221)。"""

    CHECK = (
        "brew bundle can't satisfy your Brewfile's dependencies.\n"
        "→ Cask kiri needs to be installed.\n"
        "→ App Jump Desktop needs to be installed.\n"
        "→ Formula fnm needs to be installed.\n"
        "Satisfy missing dependencies with `brew bundle install`.\n"
    )

    def test_each_kind_is_read_from_stderr(self):
        """一覧は **stderr** に出る。stdout だけを読むと「全部導入済み」に見える。"""
        self.check_output.write_text(self.CHECK)
        result = self.run_functions("bundle_missing", script="bundle_missing Brewfile.optional")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["cask\tkiri", "mas\tJump Desktop", "brew\tfnm"],
        )
        self.assertIn("--no-upgrade", self.log.read_text(), "古いだけのものを未導入に数える")

    def test_satisfied_means_nothing_missing(self):
        """check が非ゼロでも、set -e で落とさない (未導入があるのは正常な状態)。"""
        self.check_output.write_text("The Brewfile's dependencies are satisfied.\n")
        result = self.run_functions("bundle_missing", script="bundle_missing Brewfile.optional")
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)


class BundlePickTest(FakeBrewTestCase):
    """選ばれたものに当たる行だけを Brewfile から抜く。"""

    BREWFILE = (
        "# cask \"font-m-plus-1\" はコメント\n"
        'cask "font-m-plus-1p"\n'
        'cask "font-m-plus-1"\n'
        'brew "fnm"\n'
        'mas "Jump Desktop", id: 524141863\n'
    )

    def pick(self, chosen):
        brewfile = self.root / "Brewfile"
        brewfile.write_text(self.BREWFILE)
        result = self.run_functions("bundle_pick", script=f'bundle_pick "{brewfile}"', stdin=chosen)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_exact_name_only(self):
        """font-m-plus-1 を選んで font-m-plus-1p やコメントまで入れない。"""
        self.assertEqual(self.pick("cask\tfont-m-plus-1\n"), ['cask "font-m-plus-1"'])

    def test_kind_must_match(self):
        self.assertEqual(self.pick("cask\tfnm\n"), [])

    def test_names_with_spaces_and_ids(self):
        self.assertEqual(
            self.pick("mas\tJump Desktop\nbrew\tfnm\n"),
            ['brew "fnm"', 'mas "Jump Desktop", id: 524141863'],
        )

    def test_nothing_chosen_picks_nothing(self):
        self.assertEqual(self.pick(""), [])


class BundleInstallTest(FakeBrewTestCase):
    """1 本の失敗で setup 全体を止めない (issue #199)。

    brew bundle install は失敗を数えて残りを続け、最後に非ゼロで終わる。このスクリプトは
    set -e なので、そのまま受けると後ろ (選択・playbook・秘密のキャッシュ) が走らない。
    """

    def test_failure_does_not_stop_the_script(self):
        result = self.run_functions(
            "bundle_install", script="bundle_install Brewfile.broken\necho after"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("after", result.stdout, "失敗の後ろが実行されていない")
        self.assertIn("最後にまとめて報告します", result.stdout)

    def test_installs_through_brew_bundle(self):
        self.run_functions("bundle_install", script="bundle_install Brewfile.required")
        self.assertIn("bundle install --file=Brewfile.required", self.log.read_text())


class ScriptWiringTest(unittest.TestCase):
    """本体が宣言をどう読み、どの順で入れるか (issue #221 / #240)。"""

    def setUp(self):
        self.body = SCRIPT.read_text()
        self.code = "\n".join(code_lines(self.body))

    def test_both_brewfiles_are_read(self):
        """宣言だけで読み手の居ないファイルを作らない (#240 の再発防止)。"""
        for name in ("Brewfile.required", "Brewfile.optional"):
            with self.subTest(name):
                self.assertIn(name, self.code)

    def test_no_private_parser_remains(self):
        """読み手は brew bundle だけ。自前のパーサへ戻さない。"""
        self.assertNotIn("packages.yml", self.code)
        self.assertNotIn("yaml_list", self.code)

    def test_packages_are_installed_only_through_brew_bundle(self):
        """素の `brew install` / `mas install` を残さない (そこだけ set -e で止まる形に戻る)。

        例外は Step 3 の ansible だけ (brew bundle より前に要る)。
        """
        bare = [
            line.strip() for line in code_lines(self.body)
            if re.search(r"\b(brew install|mas install)\b", line)
            and not line.lstrip().startswith("echo")
        ]
        self.assertEqual(bare, ["brew install ansible"])

    def test_optional_is_judged_after_required_is_installed(self):
        """mas 行の判定には mas 自身が要る。新しいマシンでは required で入ったばかり。"""
        required = self.code.index('bundle_install "$BREWFILE_REQUIRED"')
        judged = self.code.index('OPTIONAL_MISSING=$(bundle_missing "$BREWFILE_OPTIONAL")')
        self.assertLess(required, judged)

    def test_optional_is_offered_before_the_playbook_runs(self):
        """fnm は tasks/fnm.yml の前に入っていないと、その回の Node.js が skip される。"""
        offered = self.code.index("fzf_select '任意のパッケージ")
        playbook = self.code.index('ansible-playbook -i "localhost,"')
        self.assertLess(offered, playbook)

    def test_required_failure_makes_the_script_exit_nonzero_at_the_end(self):
        """必須が入らなかったら、最後まで進めたうえで失敗として終わる。

        途中で止めないことと、成功として終わらせないことは別。必須が欠けたまま
        緑で終わると、鍵まわりや playbook の前提が無いことに気付けない。
        """
        tail = self.body[self.body.index("セットアップが完了しました"):]
        self.assertRegex(
            tail, r'REQUIRED_LEFT=\$\(bundle_missing "\$BREWFILE_REQUIRED"\)(?:.*\n)*?\s*exit 1'
        )

    def test_optional_failures_are_reported_at_the_end(self):
        tail = self.body[self.body.index("セットアップが完了しました"):]
        self.assertIn("OPTIONAL_LEFT", tail)


FZF = shutil.which("fzf")

# pty へ送るキー。矢印のエスケープ列は端末の設定に左右されるので control キーで送る
ENTER = b"\r"
TAB = b"\t"       # fzf では toggle+down (マークして次へ)
DOWN = b"\x0e"    # Ctrl-N


class SelectionDecisionTest(unittest.TestCase):
    """**選んでいないものを入れないこと** (issue #267)。

    fzf は `--multi` でも、マークが 0 件のまま Enter を押すと**カーソル位置の 1 件**を
    返す。header は `Tab で選択` と書いているので、チェックボックスのつもりで Enter を
    押した人に意図しないアプリが入っていた。重いものを選択式にした #191 の趣旨を
    直接壊すので、ここは文字列の検査ではなく**本物の fzf を pty 上で動かして**見る。
    """

    def setUp(self):
        if FZF is None:
            # CI では .github/workflows/test.yml が fzf を入れる。入れ忘れたまま
            # skip され続けると、この検査は在るだけで何も見ていないことになる
            if os.environ.get("CI"):
                self.fail("fzf が無い (.github/workflows/test.yml で入れているか確かめる)")
            self.skipTest("fzf が無いので実挙動は見られない (brew install fzf)")
        self.workdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.workdir.cleanup)

    def select(self, keys, items=("alpha", "bravo", "charlie")):
        """本体の fzf_select() を、本物の fzf ごと pty 上で動かして選ばれたものを返す。"""
        chosen = Path(self.workdir.name) / "chosen"
        script = (
            script_function("fzf_select")
            + f'\nprintf "%s\\n" "$@" | fzf_select "任意のアプリ" "echo {{1}}" right:30%:wrap'
            + f' > {chosen}\n'
        )
        env = clean_env(TERM="xterm-256color")
        pid, fd = pty.fork()
        if pid == 0:  # 子: pty を端末として fzf を出す
            try:
                os.execve("/bin/zsh", ["zsh", "-f", "-c", script, "zsh", *items], env)
            finally:
                os._exit(127)
        # 端末の大きさを教える (0x0 のままだと --height の計算が成り立たない)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
        try:
            self.wait_until_drawn(fd)
            for key in keys:
                os.write(fd, key)
                time.sleep(0.3)
            self.drain(fd, pid)
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        return [line for line in chosen.read_text().split("\n") if line]

    def wait_until_drawn(self, fd, timeout=20):
        """header が描かれるまで待つ。描き終わる前にキーを送ると取りこぼす。"""
        needle = "Tab で選択".encode()
        seen = b""
        deadline = time.time() + timeout
        while time.time() < deadline:
            seen += self.read_available(fd)
            if needle in seen:
                return
            time.sleep(0.1)
        self.fail(f"fzf が描画しなかった: {seen[-500:]!r}")

    def drain(self, fd, pid, timeout=20):
        """終了まで読み続ける (読まないと pty が詰まって子が止まる)。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done:
                return
            self.read_available(fd)
            time.sleep(0.1)
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        self.fail("fzf が終わらなかった")

    @staticmethod
    def read_available(fd):
        try:
            return os.read(fd, 65536)
        except OSError:  # 子が終わると EIO
            return b""

    def test_enter_without_marks_takes_nothing(self):
        """何もマークせず Enter — ここが報告された不具合そのもの。"""
        self.assertEqual(self.select([ENTER]), [])

    def test_moving_the_cursor_is_not_a_selection(self):
        """カーソルを動かしただけでは選んだことにならない。"""
        self.assertEqual(self.select([DOWN, ENTER]), [])

    def test_marked_item_comes_back(self):
        """Tab でマークしたものは、これまでどおり返る。"""
        self.assertEqual(self.select([DOWN, TAB, ENTER]), ["bravo"])

    def test_several_marks_come_back_in_order(self):
        self.assertEqual(self.select([TAB, TAB, ENTER]), ["alpha", "bravo"])


class SelectionGuardTest(unittest.TestCase):
    """ガードの掛け方 (fzf が無い環境でも見られるところ)。"""

    def fzf_select_body(self):
        return script_function("fzf_select")

    def test_only_fzf_select_runs_fzf(self):
        """生の fzf 呼び出しは 1 か所だけ。

        2 か所へ写すと、片方だけにガードが付いた状態が作れてしまう
        (App Store の選択が実際にその形で写しになっていた)。
        """
        body = self.fzf_select_body()
        callers = [
            line for line in SCRIPT.read_text().split("\n")
            if re.search(r"(?:^|\||\s)fzf\s+-", line) and not line.lstrip().startswith("#")
        ]
        self.assertTrue(callers, "fzf の呼び出しが見つからない")
        for line in callers:
            with self.subTest(line.strip()):
                self.assertIn(line, body, "fzf_select() の外から fzf を呼んでいる")

    def transform_decision(self, select_count):
        """ガードの式だけを取り出し、fzf がするのと同じ sh で評価する。"""
        match = re.search(r"--bind 'enter:transform:(.*)'", self.fzf_select_body())
        self.assertIsNotNone(match, "enter のガードが無い")
        env = clean_env(FZF_SELECT_COUNT=select_count)
        return subprocess.run(
            ["/bin/sh", "-c", match.group(1)], capture_output=True, text=True,
            check=True, timeout=10, env=env,
        ).stdout.strip()

    def test_no_selection_aborts(self):
        self.assertEqual(self.transform_decision("0"), "abort")

    def test_selection_accepts(self):
        self.assertEqual(self.transform_decision("2"), "accept")

    def test_old_fzf_without_the_variable_keeps_working(self):
        """FZF_SELECT_COUNT は fzf 0.52 以降。持たない版では Enter を殺さない。"""
        self.assertEqual(self.transform_decision(None), "accept")


class SshKeyStateReportTest(unittest.TestCase):
    """setup の最後に、鍵まわりが未完成なら**検査結果そのもの**を見せる (issue #282)。

    以前の条件は `~/.ssh/git_signing_key.pub` の有無だった。あのファイルはローカルで
    署名できれば書かれる (GitHub への登録はその前提ではない。issue #273) ので、
    **「鍵は作った・GitHub に登録していない」状態では黙っていた** — 最後に出るのは
    「セットアップが完了しました」だけで、push が通らないことに後で気付くことになる。

    「ssh-key-check を打ってください」と案内する形にも戻さない。検査はもうできるのに
    もう一手を要求すると、その一手を打たずに終わる。
    """

    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.workdir.cleanup)
        self.root = Path(self.workdir.name)
        self.checker = self.root / "ssh-key-check"

    def install_checker(self, rc, output):
        self.checker.write_text(f'#!/usr/bin/env bash\nprintf %s "{output}"\nexit {rc}\n')
        self.checker.chmod(self.checker.stat().st_mode | stat.S_IEXEC)

    def report(self):
        body = script_function("report_ssh_key_state")
        return subprocess.run(
            ["zsh", "-f", "-c", f'{body}\nreport_ssh_key_state "{self.checker}" /tmp/playbook.yml'],
            capture_output=True, text=True, env=clean_env(), stdin=subprocess.DEVNULL, timeout=30,
        )

    def test_満たしていれば何も出さない(self):
        """毎回 6 行出すと、本当に見るべきときに読まれなくなる。"""
        self.install_checker(0, "問題なし (6 件)")
        result = self.report()
        self.assertEqual(result.stdout, "", result.stdout)

    def test_未完成なら検査結果をそのまま見せる(self):
        """打ち方を案内するのではなく、結果を出す。"""
        self.install_checker(1, "  GitHub signing key — この鍵が一覧に無い")
        result = self.report()
        self.assertIn("GitHub signing key — この鍵が一覧に無い", result.stdout)
        self.assertIn("--tags ssh,git", result.stdout, "直した後に流すものを言っていない")

    def test_判定不能でも黙らない(self):
        """gh が未認証・オフラインでも「確かめられなかった」と言う (黙るよりよい)。"""
        self.install_checker(2, "  GitHub signing key — 判定不能 (gh が無い)")
        self.assertIn("判定不能", self.report().stdout)

    def test_検査が落ちても_setup_を止めない(self):
        """鍵が未完成なのは setup の失敗ではない。set -e で落とさないこと。"""
        self.install_checker(1, "ng 1 件")
        self.assertEqual(self.report().returncode, 0)

    def test_署名鍵ファイルの有無を条件にしていない(self):
        """あのファイルは GitHub 未登録では在るので、条件にすると登録忘れを拾えない。"""
        body = script_function("report_ssh_key_state")
        self.assertNotIn("git_signing_key.pub", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
