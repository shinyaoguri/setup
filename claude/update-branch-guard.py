#!/usr/bin/env python3
"""Claude Code の PreToolUse フック: PR の branch を GitHub のサーバー上で rebase させない。

塞ぐ実害は setup#345。shinyaoguri/typedcode の Dependabot PR 2 本 (typedcode#919・#920) で、
エージェントが `gh pr update-branch <番号> --rebase` を打った。

  - rebase は GitHub のサーバー上で行われ、head のコミットは committer がリポ所有者の noreply・
    **署名なし** (verification.reason=unsigned) で force push された
  - ruleset の required_signatures により、CI はすべて緑なのにマージがブロックされた
  - Dependabot は「他人が編集した」と判断して `@dependabot rebase` を拒否し、
    `@dependabot recreate` で作り直すしか戻す道が無くなった

既定の `gh pr update-branch` (merge 方式) なら、GitHub が merge コミットに web-flow で署名する
ので問題は起きない。**署名を失うのは rebase 方式だけ**なので、止めるのもそこだけにする。
required_signatures は個人標準として各リポに掛けているため、置き場はグローバルのフック。

判定 (deny):
  - `gh … pr update-branch … --rebase`
      旗の位置は問わない (`gh pr update-branch --rebase 919` / `gh -R o/r pr update-branch 1 --rebase`)
  - `gh … api …/pulls/<n>/update-branch` に `update_method=rebase` を渡すもの
      渡し方は -f / -F / --field / --raw-field (`-fupdate_method=rebase`・`--field=…` も)
  - `gh … api graphql` で updatePullRequestBranch に updateMethod: REBASE を渡すもの
  - 上が `;` `&&` `||` `|` 改行・`( )`・`$( )` で繋いだ複合コマンドの途中にあるもの、
    `env` / `xargs` / `nohup` などの前置きを挟むもの、`bash -c '…'` / `eval '…'` の中にあるもの

素通し:
  - merge 方式の `gh pr update-branch 919`、使い方を尋ねるだけの `--help` / `-h`
  - `git rebase` + `git push --force` (手元の署名設定で署名されるので対象外)
  - 文字列として現れるだけのもの (`echo "gh pr update-branch --rebase"`・
    `git commit -m '… --rebase …'`・heredoc の本文・コメント)

**見るのは「シェルがコマンドとして実行するか」であって、字面ではない。** 正規表現 1 本で
語の切れ目を探す形 (wait-deadline-guard.sh の EDGE) は、引用符を切れ目に含めないと
`bash -c '…'` を見落とし、含めると `echo "gh pr update-branch --rebase"` まで止める。
だから shlex で語に分け、各単純コマンドの先頭の語が gh かどうかで読む。シェルスクリプトで
なく python なのはこのため。

**塞いでいない穴:** `--input <ファイル>` で JSON の本文を渡す gh api、ファイルに書いたスクリプト、
二重引用符の中の `$( )` 以外の置換 (バッククォート)、変数に入れたサブコマンド
(`M=--rebase; gh pr update-branch 1 $M`)、gh 以外の HTTP クライアント (curl) での API 呼び出し。
GitHub の UI の「Update with rebase」ボタンは人の操作なのでスコープ外。

**解析できないコマンド (引用が閉じない) には何も言わない** (fail-open)。シェル自身も構文誤りで
実行しないので、rebase は走らない。

ask ではなく deny なのは、代わりの形 (`--rebase` を外す / `@dependabot rebase`) が決まっていて
その場で打ち直せるから (人を呼ぶ必要がない)。

環境変数:
  CLAUDE_UPDATE_BRANCH_GUARD=0  無効化する

契約: stdin に PreToolUse の JSON。素通しは無出力 + 終了コード 0。
呼び出し口は settings.json の hooks.PreToolUse、テストは
claude/tests/update_branch_guard_test.py (python3 で直接実行)。
"""

import json
import os
import re
import shlex
import sys

# 単純コマンドの区切りとして扱う字。shlex はこれらだけから成る語 (`&&`・`)|`・改行) を返す
SEPARATORS = ";&|()\n"

# 先頭に来ても「その後ろが本当のコマンド」になる語。予約語と、引数にコマンドを取る道具
KEYWORDS = {"!", "{", "}", "if", "then", "elif", "else", "while", "until", "do", "time"}
WRAPPERS = {
    "env", "command", "exec", "nohup", "xargs", "sudo", "timeout", "gtimeout", "caffeinate",
}
SHELLS = {"bash", "sh", "zsh", "dash"}

ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?\+?=")
HEREDOC = re.compile(r"(?<!<)<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_.-]*)\2")
# `repos/o/r/pulls/1/update-branch`・`/repos/{owner}/{repo}/pulls/1/update-branch`・完全な URL
UPDATE_BRANCH_ENDPOINT = re.compile(r"(^|/)pulls/[^/\s]+/update-branch/?(\?.*)?$")
FIELD_FLAGS = ("-f", "-F", "--field", "--raw-field")
REPO_FLAGS = ("-R", "--repo")

INCIDENT = "(setup#345: typedcode#919・#920 で Dependabot の PR がマージ不能になった)"

REASON = f"""\
GitHub のサーバー上で PR の branch を rebase させようとしています。止めました。

rebase 方式の update-branch は、PR のコミットを**本人名義・署名なし**で作り直して force push
します。required_signatures の ruleset があるリポジトリでは、CI が緑でもマージできなくなります。
Dependabot の PR では、Dependabot が「他人が編集した」と判断して以後の rebase を引き受けなく
なります {INCIDENT}。

代わりに次のどちらかにしてください。

  # 自分の PR: --rebase を外す (merge 方式。GitHub が merge コミットに署名するので
  # required_signatures を通る)
  gh pr update-branch <番号>

  # Dependabot の PR: 自分で更新せず、Dependabot に rebase を頼む (Dependabot 以外が push
  # すると、merge 方式でも Dependabot が rebase を引き受けなくなる)。本文の先頭行を
  # `@dependabot rebase` にする
  gh pr comment <番号> --body-file <ファイル>

どうしても rebase した履歴が要るなら、手元で `git rebase` して push してください
(手元の署名設定で署名されます)。

(このフックは ~/.claude/update-branch-guard.py。CLAUDE_UPDATE_BRANCH_GUARD=0 で無効化)"""


class Unparsable(Exception):
    pass


def strip_heredocs(text):
    """heredoc の本文を落とす。本文はコマンドではなくデータなので、語として読まない。"""
    out, pending = [], []
    for line in text.split("\n"):
        if pending:
            strip_tabs, delimiter = pending[0]
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                pending.pop(0)
            continue
        out.append(line)
        for match in HEREDOC.finditer(line):
            pending.append((match.group(1) == "-", match.group(3)))
    return "\n".join(out)


def tokenize(text):
    lexer = shlex.shlex(text, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    # shlex は語の途中の # からもコメントにするので、自前で語の先頭の # だけを扱う
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError as error:  # 引用が閉じない
        raise Unparsable(str(error)) from error


def is_separator(token):
    return token != "" and all(c in SEPARATORS for c in token)


def simple_commands(text, depth=0):
    """コマンド文字列を単純コマンド (語の並び) に分ける。入れ子のシェルも開いて返す。"""
    if depth > 5:
        return
    text = re.sub(r"\\\n", " ", text)
    tokens = tokenize(strip_heredocs(text))
    current, in_comment = [], False
    for token in tokens + [";"]:
        if in_comment:
            if "\n" in token and is_separator(token):
                in_comment = False
            else:
                continue
        if is_separator(token):
            if current:
                yield current
            current = []
            continue
        if token.startswith("#") and not current:
            in_comment = True
            continue
        if token.startswith("#") and current:
            # 語の先頭の # は行末までコメント。それまでの語で 1 コマンドを閉じる
            yield current
            current, in_comment = [], True
            continue
        current.append(token)
        # 二重引用符の中の $( ) は 1 語に入ったまま残るので、中身を読み直す
        if "$(" in token:
            for inner in token.split("$(")[1:]:
                try:
                    yield from simple_commands(inner, depth + 1)
                except Unparsable:
                    pass


def command_words(words, depth=0):
    """前置き (代入・予約語・env などの道具) を剥いだ、実行される語の並び。"""
    i = 0
    while i < len(words):
        word = words[i]
        name = os.path.basename(word)
        if ASSIGNMENT.match(word) or word in KEYWORDS:
            i += 1
            continue
        if name in WRAPPERS:
            # 道具の旗とその値は読み分けず、後ろに gh が居ればそこからをコマンドとみなす
            rest = words[i + 1:]
            for j, candidate in enumerate(rest):
                if os.path.basename(candidate) == "gh":
                    return rest[j:]
            return []
        return words[i:]
    return []


def nested_scripts(words):
    """`bash -c '…'` / `eval '…'` が内側でもう一度シェルに読ませる文字列。"""
    if not words:
        return []
    name = os.path.basename(words[0])
    if name == "eval":
        return [" ".join(words[1:])]
    if name in SHELLS:
        for i, word in enumerate(words[1:], start=1):
            if word.startswith("-") and not word.startswith("--") and "c" in word[1:]:
                return words[i + 1:i + 2]
    return []


def gh_parts(args):
    """gh の引数を (位置引数, 全引数) に分ける。-R / --repo の値は位置引数に数えない。"""
    positional, skip = [], False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in REPO_FLAGS:
            skip = True
            continue
        if arg.startswith("-"):
            continue
        positional.append(arg)
    return positional


def asks_help(args):
    return any(arg in ("-h", "--help") for arg in args)


def wants_rebase_flag(args):
    for arg in args:
        if arg == "--rebase":
            return True
        if arg.startswith("--rebase="):
            return arg.split("=", 1)[1].lower() not in ("false", "0")
    return False


def field_values(args):
    values = []
    for i, arg in enumerate(args):
        if arg in FIELD_FLAGS:
            if i + 1 < len(args):
                values.append(args[i + 1])
        elif arg.startswith(("--field=", "--raw-field=")):
            values.append(arg.split("=", 1)[1])
        elif arg.startswith(("-f", "-F")) and not arg.startswith("--") and len(arg) > 2:
            values.append(arg[2:])
    return values


def rebases_branch(words):
    """gh のコマンドが PR の branch をサーバー上で rebase させるか。"""
    if not words or os.path.basename(words[0]) != "gh":
        return False
    args = words[1:]
    if asks_help(args):
        return False
    positional = gh_parts(args)
    if positional[:2] == ["pr", "update-branch"]:
        return wants_rebase_flag(args)
    if positional[:1] == ["api"]:
        fields = field_values(args)
        if any(UPDATE_BRANCH_ENDPOINT.search(p) for p in positional[1:]):
            return any(re.fullmatch(r"update_method=rebase", v.strip()) for v in fields)
        if "graphql" in positional[1:]:
            return any(
                "updatePullRequestBranch" in v and re.search(r"updateMethod\s*:\s*REBASE", v)
                for v in fields
            )
    return False


def offending(command, depth=0):
    for words in simple_commands(command, depth):
        words = command_words(words)
        if rebases_branch(words):
            return True
        for script in nested_scripts(words):
            try:
                if depth < 5 and offending(script, depth + 1):
                    return True
            except Unparsable:
                continue
    return False


def main():
    if os.environ.get("CLAUDE_UPDATE_BRANCH_GUARD", "1") == "0":
        return
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return
    command = (payload.get("tool_input") or {}).get("command") or ""
    # 速い道: どちらの語も無ければ読むまでもない
    if "update-branch" not in command and "updatePullRequestBranch" not in command:
        return
    try:
        if not offending(command):
            return
    except (Unparsable, RecursionError):
        # シェル自身も構文誤りで実行しない形。rebase は走らないので何も言わない
        return
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": REASON,
                }
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
