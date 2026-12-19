# グローバル CLAUDE.md

全プロジェクト共通の個人規約のうち、**Claude Code 固有の部分**。実体は setup リポジトリの `claude/CLAUDE.md`
(settings.json とあわせて tasks/claude.yml が `~/.claude/` 配下へシンボリックリンク)。
どのエージェントにも共通する規約は `agents/AGENTS.md` が正本で、下の 1 行で取り込む
(`~/.claude/AGENTS.md` も tasks/claude.yml が張る)。共通部分と同じことをここに書かない。

@~/.claude/AGENTS.md

## Claude Code 固有

- 応答言語は settings.json の `language` が主で、共通規約の日本語指定は確認用
- 結論だけ要る調査や読み取り中心の独立作業はサブエージェントへ切り出し、メインコンテキストを本題に温存する。**読むだけの調査 (検索・一覧・集計) は Explore と安価なモデルが既定**で、判断・実装・反証は高性能モデル (迷ったら高性能側)。依頼文には「cwd からの相対パスで単純なコマンドに分けて打つ」と書く (外の絶対パスの変数・本体への `cd`・heredoc は worktree 隔離の検査に拒否される)。読むだけなら隔離しない。投稿 (Issue・PR・コメント) はさせず本文で返させ、メインが投稿する
- **規約どおりの PR を出したら、その場で auto-merge を掛ける** (`gh pr merge --auto --squash`。リポの規約が別のマージ方法を定めていればそれに従う)。共通規約の「CI が green ならマージまで進めてよい」を、CI の結末を待たずに果たす形で、アプリ既定の「頼まれない限り auto-merge を掛けない」に対するこちらからの明示の指示。掛けないのは Draft・ユーザーの判断待ちを残した PR と、base に必須チェックが無いリポ (auto-merge が CI を待たずに即マージする。そのときは結末を見てから手でマージする) だけ。掛けたら見届けは queue と PR の監視 (Auto-fix など) に任せて終える。**デスクトップアプリのセッションでは、auto-merge とあわせて Auto-fix も有効にする** (これも明示の指示。PR が衝突すると GitHub は CI を回さず auto-merge も黙って待ち続けるので、変更の意図を知るこのセッションが起こされて直す)。衝突は main を merge で取り込んで解く。待つなら Monitor か `$SECONDS` で期限を持つループ。背景で起こしたプロセスは `pkill` でなく TaskStop で止める
- git の破壊的操作は PreToolUse フック (`claude/git-safety-guard.sh`) がリポジトリの状態から可逆性を判定して allow / ask / deny を返すので、**フックが通した操作を改めて聞き直さない** (可逆と確認できたブランチ掃除は allow で確認プロンプトごと出ない)。作業ツリーの取り消し (`git checkout -- <path>` / `git restore <path>`) は、フックが捨てる内容を先に退避してから通す — **戻したくなったら判定の理由に書かれた復元先から戻す**。`git branch -D` も先端を退避して通すが、退避は 30 日で消える。`git gone-clean` / `git stale-clean` は状態を変えるので allow には置かないが、`branch -d` だと safety guard が読めるため確認は出ない
- プランの合意は EnterPlanMode で取る。合意なしに編集が広がると repo-standards プラグインの `plan-gate` フックが deny で差し戻す
- 実行時の安全は 4 層で担う: `permissions.ask` (必ず人間に返す = 取り返しのつかない削除だけ) / PreToolUse フック (`claude/*.sh` / `claude/*.py`・プラグイン同梱の決定論的判定) / auto mode の分類器 (`settings.json` の `autoMode`。意味での判定) / `/env-doctor` (上 3 層が実際に効いているかの検査)。**分類器の設定はこの `claude/settings.json` にしか書けない** (公式仕様。プロジェクト設定もプラグインも不可) — 「対象リポに置けばよいのでは」と提案しない
- auto-memory には置き場への参照だけを書く
- プランは `~/.claude/plans/` にしか無いので置き場へ移す。plan-record.sh が持ち出せる形 (絶対パスとホームディレクトリを畳み、秘密情報があれば止める) に整えて投稿コマンドまで示す。投稿しないまま終えようとすると Stop hook が差し戻す
- 秘密情報のコミット混入は git-safety-guard フックが deny で強制ブロック
- 視覚的な証跡の手順は gyazo-capture スキル。次のタスクの収集から着手までの手順は repo-standards プラグインの next-task スキルが持つ
- 署名の 1 行はこの形。付け忘れは gh-comment-guard フックが、このセッションのモデルを埋めた 1 行を示して差し戻す:

  ```markdown
  ---
  <sub>🤖 Assisted by [Claude Code](https://claude.com/claude-code) (Opus 5.5)</sub>
  ```

- スキルは用途で置き場を分ける: 複数プロジェクトで使う汎用スキルは自作 marketplace (shinyaoguri/claude-plugins) のプラグインとして配布し、特定プロジェクト固有のものは各リポジトリの `.claude/skills/` へ。第三者配布スキルもコピーせず plugin marketplace 経由で入れる。**宣言 (extraKnownMarketplaces / enabledPlugins) の置き場は「どこで発火する必要があるか」で決める** — 特定のリポジトリでしか使わないものはそのリポジトリの `.claude/settings.json` へ、どのリポジトリのものでもないものだけここへ (claude-plugins の ADR-0021)。**リポジトリが宣言してよいのは道具までで、そのリポジトリの規約を判定する支援を宣言させない** — 入れている人にだけ規約が効く状態になる。`~/.claude/skills/` には実体も symlink も置かない
