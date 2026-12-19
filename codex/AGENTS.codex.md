## Codex 固有

- 役目を終えたローカルブランチと worktree の掃除は、setup の `codex/hooks.json` (→ `~/.codex/hooks.json`) の Stop hook が行う。ユーザー層のフックは Codex 側で一度信頼しないと発火しない (`/hooks`。中身を変えたら信頼し直す)
- 署名の 1 行は `<sub>🤖 Assisted by Codex (<モデル>)</sub>` の形で名乗る。現在のモデルの小数部と名前まで残す (例 `gpt-6.3-astra` → `GPT-6.3 Astra`)。ローカルの PreToolUse が `gh issue`・`gh pr` と GitHub コネクタの投稿を調べ、署名の欠落・モデル違いを正しい署名付きで差し戻す。モデルが分からなければ推測せず、差し戻しに示された署名を使う
- `~/.codex/config.toml` は Codex アプリが書き換える実ファイルで setup は管理しない。全エージェント共通の規約は `agents/AGENTS.md` を、Codex 固有の規約はこのファイル (`codex/AGENTS.codex.md`) を直し、`bin/agents-md-build` で `codex/AGENTS.md` を組み立て直す
