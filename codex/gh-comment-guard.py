"""Codex PreToolUse。新しく投稿する本文ごとに末尾の署名を検査する (setup#354)。

投稿時の model を使う。既定値は会話途中のモデル切り替えを反映しない。
シェルは gh の直接呼び出しだけを静的に読む。入力を実行・展開しない。
"""
import json
import re
import shlex
import sys
from pathlib import Path


def model_name(slug):
    match = re.fullmatch(r"gpt-(\d+(?:\.\d+)*)(?:-([a-z]+))?", slug)
    if not match:
        return slug
    version, family = match.groups()
    return "GPT-" + version + (" " + family.capitalize() if family else "")


def signed(body, model):
    lines = (body or "").rstrip().splitlines()
    if len(lines) < 2 or lines[-2].strip() != "---":
        return False
    footer = re.fullmatch(r"<sub>🤖 Assisted by (.+)</sub>", lines[-1])
    if not footer:
        return False
    # リポジトリ独自のリンクや他のエージェントの併記も許す。
    name = r"(?:Codex|\[Codex\]\(https://developers\.openai\.com/codex\))"
    suffix = re.escape(f" ({model})") if model else r"(?: \([^)]+\))?"
    return any(re.fullmatch(name + suffix, credit) for credit in footer[1].split(" and "))


def connector_bodies(tool, args):
    if tool in ("create_issue", "create_pull_request"):
        yield args.get("body")
    elif tool in ("add_comment_to_issue", "reply_to_review_comment"):
        yield args.get("comment")
    elif tool == "add_review_to_pr":
        if args.get("review") or args.get("action") in ("COMMENT", "REQUEST_CHANGES"):
            yield args.get("review")
        for comment in args.get("file_comments") or []:
            yield comment.get("body")


# --body-file - <<'EOF' を直接の本文に置き換えてから字句に分ける。
STDIN_BODY = re.compile(
    r"""(?:--body-file[ \t=]+|-F[ \t=]*)-[ \t]+<<[ \t]*['"]?(\w+)['"]?[ \t]*\n(.*?)^\1[ \t]*$""",
    re.M | re.S,
)
CAT_BODY = re.compile(
    r"""\$\(cat\s+<<\s*['"]?(\w+)['"]?[ \t]*\n(.*?)^\1\s*\)""", re.M | re.S,
)


def commands(command):
    command = STDIN_BODY.sub(lambda m: "--body " + shlex.quote(m[2]), command)
    lexer = shlex.shlex(command.replace("\\\n", ""), posix=True, punctuation_chars=";&|\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    # shlex の既定のコメント処理は改行も飲み込み、次の投稿を前のコマンドに連結する。
    lexer.commenters = ""
    words = []
    comment = False
    for token in lexer:
        if token.startswith("#"):
            comment = True
        if comment:
            if "\n" not in token:
                continue
            comment = False
        if re.fullmatch(r"[;&|\n]+", token):
            if words:
                yield words
            words = []
        else:
            words.append(token)
    if words:
        yield words


def read_body(value, file, cwd):
    if not file:
        match = CAT_BODY.fullmatch(value)
        return match[2] if match else value
    path = cwd / Path(value).expanduser()
    try:
        if path.is_file() and path.stat().st_size <= 1024 * 1024:
            return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        pass
    return None  # まだ作られていないファイルや標準入力は署名を確認できない。


def gh_bodies(words, cwd):
    # 環境変数の前置と gh のリポジトリ指定を飛ばす。説明文中の gh は拾わない。
    while words and (words[0] in ("env", "command", "exec") or re.match(r"^\w+=", words[0])):
        words = words[1:]
    if not words or Path(words[0]).name != "gh":
        return
    args = words[1:]
    while args and args[0].startswith("-"):
        if args[0] in ("-h", "--help"):
            return
        args = args[2:] if args[0] in ("-R", "--repo", "--hostname") else args[1:]
    if len(args) < 2 or args[0] not in ("issue", "pr"):
        return
    kind, action, *options = args
    required = action in ("create", "comment") or (kind, action) == ("pr", "revert")
    if action in ("close", "reopen"):
        flags = ("--comment", "-c")
    elif required or (kind, action) == ("pr", "review"):
        flags = ("--body-file", "--body", "-F", "-b")
    else:
        return

    body = None
    rest = iter(options)
    for option in rest:
        if option in ("-h", "--help", "--delete-last"):
            return
        if option == "--edit-last" and "--create-if-none" not in options:
            return
        flag, equal, value = option.partition("=")
        if flag in flags:
            if not equal:
                value = next(rest, "")
        elif option[:2] in flags:  # -Ffile / -b本文
            flag, value = option[:2], option[2:]
        else:
            continue
        body = read_body(value, flag in ("-F", "--body-file"), cwd)
        required = True
    if required:
        yield body


def shell_bodies(command, cwd):
    if "gh" not in command:
        return
    try:
        for words in commands(command):
            if words[0] == "cd" and len(words) == 2:
                cwd = cwd / Path(words[1]).expanduser()
            else:
                yield from gh_bodies(words, cwd)
    except (ValueError, RuntimeError):
        # shlex が読めない引用や未解決のパス。投稿の疑いがある場合だけ差し戻す。
        if re.search(r"\bgh\b.*?\b(?:issue|pr)\s+(?:create|comment|review|revert)\b", command):
            yield None


def main(payload):
    tool = payload.get("tool_name", "")
    args = payload.get("tool_input") or {}
    if tool == "Bash":
        bodies = shell_bodies(args.get("command", ""), Path(payload.get("cwd") or "."))
    else:
        bodies = connector_bodies(tool.removeprefix("mcp__codex_apps__github_"), args)
    model = model_name(payload.get("model") or "")
    if all(signed(body, model) for body in bodies):
        return
    suffix = f" ({model})" if model else ""
    reason = ("署名が確認できないか、使用モデルと一致しません。各投稿の末尾を次の形に直してください。"
              "ファイルを使う場合は先に保存し、--body-file にパスを直接指定してください。"
              f"\n\n---\n<sub>🤖 Assisted by Codex{suffix}</sub>")
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason,
    }}, ensure_ascii=False))


if __name__ == "__main__":
    main(json.load(sys.stdin))
