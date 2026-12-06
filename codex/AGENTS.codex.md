## Codex 固有

- 役目を終えたローカルブランチと worktree の掃除は、setup の `codex/hooks.json` (→ `~/.codex/hooks.json`) の Stop hook が行う。ユーザー層のフックは Codex 側で一度信頼しないと発火しない (`/hooks`。中身を変えたら信頼し直す)
- 署名の 1 行は `<sub>🤖 Assisted by Codex (<モデル>)</sub>` の形で名乗る
- `~/.codex/config.toml` は Codex アプリが書き換える実ファイルで setup は管理しない。全エージェント共通の規約は `agents/AGENTS.md` を、Codex 固有の規約はこのファイル (`codex/AGENTS.codex.md`) を直し、`bin/agents-md-build` で `codex/AGENTS.md` を組み立て直す
