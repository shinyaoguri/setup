## Codex 固有

- 役目を終えたローカルブランチと worktree の掃除は、setup の `codex/hooks.json` (→ `~/.codex/hooks.json`) の Stop hook が行う。ユーザー層のフックは Codex 側で一度信頼しないと発火しない (`/hooks`。中身を変えたら信頼し直す)
- 署名の 1 行は `<sub>🤖 Assisted by Codex (<モデル>)</sub>` の形で名乗る。現在のモデルの小数部と名前まで残す (例 `gpt-6.3-astra` → `GPT-6.3 Astra`)。ローカルの PreToolUse が `gh issue`・`gh pr` と GitHub コネクタの投稿を調べ、署名の欠落・モデル違いを正しい署名付きで差し戻す。モデルが分からなければ推測せず、差し戻しに示された署名を使う
- 破壊的な git 操作・秘密情報のコミット・秘密の値の出力は、ローカルの PreToolUse が Claude Code と同じスクリプトで判定する (`codex/claude-guard.py`)。**未コミットの変更やブランチの先端を捨てる操作は、退避を作ってから通る** — 戻すときは渡された文脈にある復元方法を使う (一覧は `git discarded`)。止められたら別の書き方で回避せず、理由に従って直すか、ユーザー自身に打ってもらう
- `~/.codex/config.toml` は Codex アプリが書き換える実ファイルで setup は管理しない。全エージェント共通の規約は `agents/AGENTS.md` を、Codex 固有の規約はこのファイル (`codex/AGENTS.codex.md`) を直し、`bin/agents-md-build` で `codex/AGENTS.md` を組み立て直す
