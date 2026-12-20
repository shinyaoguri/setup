#!/usr/bin/env python3
"""Codex PreToolUse。claude/ のガードを呼び、判定を Codex が受け付ける形に直す (setup#361)。

    claude-guard.py <claude/ のスクリプト名>

入力の形は Claude Code と同じなので、判定は claude/ のスクリプトをそのまま使う。違うのは次の 2 つで、
直接 hooks.json から呼ぶと**止めたつもりのコマンドが実行される** (codex-cli 0.171.0 で確認)。

出力: Codex が効かせるのは理由付きの deny だけ。ask と、入力の書き換えを伴わない allow は
フックの失敗として扱われ、コマンドは実行される。異常終了と時間切れも同じ。

  deny     → そのまま
  ask      → deny。確認を挟む手段が無いので、要るならユーザー自身に打ってもらう
  allow    → 判定を付けず、理由 (退避先と復元方法) だけを additionalContext で渡す。
             実行の承認は Codex 本来の流れに任せる
  判定不能 → deny

cwd: フックのプロセスはセッションの cwd で動き、コマンドの実行先は stdin の cwd にだけ入る。
ガードはプロセスの cwd で git を打つので、移ってから呼ばないと別のリポジトリを見る。

テストは claude/tests/codex_claude_guard_test.py。
"""
import json
import subprocess
import sys
from pathlib import Path

GUARDS = Path(__file__).resolve().parent.parent / "claude"

# hooks.json の timeout より短くする。Codex 側の時間切れは素通しになる
TIMEOUT = 20

ASK_USER = (
    "Codex のフックは確認を挟めないので、ここで止めた。別の書き方で同じことをせず、"
    "必要な操作ならユーザーに理由を伝え、ユーザー自身が端末で打つ。"
)


def respond(**fields):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **fields}},
                     ensure_ascii=False))


def deny(reason):
    respond(permissionDecision="deny", permissionDecisionReason=reason)


def run_guard(name, stdin):
    """ガードの判定 (decision, reason) を返す。無出力 (異議なし) は (None, "")。"""
    result = subprocess.run(
        [str(GUARDS / name)], input=stdin, cwd=json.loads(stdin).get("cwd") or None,
        capture_output=True, text=True, timeout=TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError(f"終了コード {result.returncode}: {result.stderr.strip()[-500:]}")
    if not result.stdout.strip():
        return None, ""
    output = json.loads(result.stdout)["hookSpecificOutput"]
    decision = output["permissionDecision"]
    if decision not in ("allow", "ask", "deny"):
        raise ValueError(f"未知の判定 {decision!r}")
    return decision, output.get("permissionDecisionReason") or f"{name} が止めた (理由の記載なし)。"


def main(name):
    try:
        decision, reason = run_guard(name, sys.stdin.read())
    except Exception as error:  # 判定できなかったものを通さない。種類を問わず止める
        deny(f"ガード {name} が判定を返せなかったので止めた ({type(error).__name__}: {error})。"
             "コマンドの問題ではない。ユーザーに伝え、setup の codex/claude-guard.py から調べる。")
        return
    if decision == "deny":
        deny(reason)
    elif decision == "ask":
        deny(f"{reason}\n\n{ASK_USER}")
    elif decision == "allow":
        respond(additionalContext=reason)


if __name__ == "__main__":
    main(sys.argv[1])
