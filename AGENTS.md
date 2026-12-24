# setup

macOS の環境構築 (Ansible) と、Claude Code のグローバル設定の実体を置くリポジトリ。
個人の作業規約はグローバル (`claude/CLAUDE.md` = `~/.claude/CLAUDE.md`) が正本で、
ここには繰り返さない。ここに書くのはこのリポジトリ固有の文脈だけ (次の「共通の核」は、
全リポに同じものを置く生成物)。このファイルが本文で、`CLAUDE.md` は取り込むだけ。

<!-- repo-core:begin sha256=db4c0334333a 生成物。直すのは shinyaoguri/claude-plugins の plugins/repo-standards/core/core.md -->
## 共通の核

shinyaoguri のリポジトリに共通する最低限の規約。**食い違うときは、この節の外に書いたリポ固有の規約が優先する。**

1. 変更は Issue から始め、PR 本文の `Closes #N` で閉じる (コミット側に書くと squash で消える)。閉じる Issue が無い例外には `no-issue` ラベルを付ける。CI が紐づけを見ていないリポでは任意
2. main へは PR と CI を通してだけ入れる。直接 push・force push・検査の迂回をしない
3. ブランチは `<type>/<短い説明>`。PR タイトルとコミットは Conventional Commits (`<type>(<scope>): <要約>`。type は feat / fix / docs / refactor / test / chore / ci / perf / build)。squash merge なので、PR タイトルがそのまま履歴になる
4. 1 PR は 1 つの説明で筋が通る範囲にする。途中で見つけた問題は、根本原因が同じなら同じ PR で直し、違えば起票する
5. 着手したら Issue に `status: in progress` を付け、merge か中断で外す
6. プラン・経過・決定は、会話や記憶ではなく Issue / PR に残す。PR 本文には目的・変更点・確認方法を書く
7. 恒久的な設計判断は ADR に書く。置き場は既にある所 (無ければ `docs/decisions/`)、新しい番号はその決定を扱う Issue の番号にする
8. バグ修正は、失敗する再現テストを先に書く
9. 新しいゲート・フック・ラベル・ワークフローは、塞ぐ実害を Issue で示せるときだけ足す
10. 秘密情報・個人情報・実データを、コミットにも投稿にも載せない
11. エージェントの投稿と、新しく作る Issue / PR の本文には、末尾にエージェント名とモデルの署名を付ける
12. PR 本文が揃い、必須チェックがあるリポでは、指示を待たず `gh pr merge --auto --squash` を掛けてよい。人の判断を待つ PR は Draft にして、理由を先頭に書く
<!-- repo-core:end -->

## 構成

- `setup.zsh` — ワンライナーの入口。`-l` でローカルモード (クローン済みの場合)
- `sillicon_mac_setup.zsh` — 前段。Xcode CLT / Homebrew / Ansible を入れ、Brewfile を `brew bundle` で入れる。
  cask と App Store は interactive TTY が要るため Ansible の外で済ませている。
  optional の選択 (fzf) もここ。`--with-optional` / `--no-optional` で選択を省ける
- `playbook_sillicon_mac.yml` — `tasks/*.yml` を tag 付きで import するだけ
- `tasks/*.yml` — 1 ファイル 1 関心。tag 名はファイル名と同じ (`tasks/claude.yml` → `--tags claude`)
- `Brewfile.required` / `Brewfile.optional` — インストール対象のパッケージ一覧 (formula・cask・
  フォント・App Store)。読み手は `brew bundle` だけで、`sillicon_mac_setup.zsh` が入れる (#221)。
  required は無条件に入れる土台 (無いと setup・playbook か鍵まわりが成立しないもの)、optional は
  未導入のものを fzf で選ばせる。required へ足すのは「無いと壊れる」ことを言えるときだけ。
  Ansible はパッケージを入れない (設定だけ)
- `agents/AGENTS.md` — 全エージェント共通のグローバル規約の正本。Claude には `~/.claude/AGENTS.md`
  (`claude/CLAUDE.md` が `@` で取り込む)、Codex には生成物 `codex/AGENTS.md` の一部として届く
- `claude/` — Claude Code のグローバル設定の実体。`tasks/claude.yml` が `~/.claude/` へ symlink する
- `codex/` — Codex のグローバル設定のうち setup が持つもの (`hooks.json`・`AGENTS.md`)。`tasks/codex.yml` が `~/.codex/` へ symlink する
- `zshrc` / `zshenv` / `zprofile` — `~/.zshrc` などの実体 (`tasks/zshrc.yml` が symlink する)。
  対話シェル向けは zshrc、非対話シェル (hook・cron) にも要るものは zshenv、zprofile は
  ログインシェルで path_helper が並べ替えた PATH を戻すだけ
- `.github/workflows/test.yml` — PR ごとの CI。`claude/tests/` を macOS runner で流す
- `.github/workflows/claude-upstream.yml` — 週次。Claude Code の新しい版を `claude/intents.json` と
  突き合わせ、見直しが要るときだけ Issue に置く (判定は `.claude/skills/claude-upstream-review`)

## コマンド

```bash
# 特定のタスクだけ流す
ansible-playbook playbook_sillicon_mac.yml --tags claude

# claude/ のスクリプトのテスト (PR では .github/workflows/test.yml が同じものを流す)
python3 -m unittest discover -s claude/tests -p '*_test.py' -v

# 1 本だけ流す
python3 claude/tests/runcat_metrics_test.py
```

## 非自明なところ

- 編集するのは常に `claude/` 側。`~/.claude/` は symlink なので、そちらを直接直すと実体を見失う。
  既存ファイルの変更は symlink 越しに即反映されるが、**ファイルを新規追加したときだけ**
  playbook の再実行が要る
- **playbook は本体の checkout (`~/.setup`) から流す。** symlink の先は `playbook_dir` から組むので、
  worktree から流すと `~/.claude/*` や `~/.zshrc` が worktree を指し、掃除された時点で全部切れる
  (PreToolUse のガードは `onFailure: "block"` を付けてあるので、実体が切れると Bash が丸ごと
  拒否されて作業が止まる。Stop・PostToolUse・statusLine は本体の既定どおり fail-open のまま
  無音で外れる)。`tasks/claude.yml` と `tasks/zshrc.yml` は
  worktree からの実行を先頭で止める (#209)。分かったうえで流すときは `-e allow_worktree_source=true`
- **グローバル規約は「共通 + エージェントごとの差分」で持つ** (setup#347)。どのエージェントにも
  成り立つことは `agents/AGENTS.md`、Claude の仕組み (フック・auto mode・スキル・道具名) に触れるものは
  `claude/CLAUDE.md`、Codex 固有は `codex/AGENTS.codex.md` へ書く。原則と強制の仕組みが組になっている
  規約は、原則を共通へ・「このエージェントではこう強制される」を個別へ分ける。Codex の AGENTS.md には
  取り込み構文が無いので、**共通か Codex 固有を直したら `bin/agents-md-build` で `codex/AGENTS.md` を
  組み立て直してコミットする**。生成し忘れ・共通への固有語の混入・共通と個別の重複は
  `claude/tests/agents_md_test.py` が CI で落とす (固有語の一覧は同ファイルの `TOOL_SPECIFIC_TERMS`)
- `claude/` にスクリプトを足したら `tasks/claude.yml` の `claude_config_files` にも足す。
  忘れると配布されず、`settings.json` から参照しても動かない
- **`claude/intents.json` は「Claude まわりで何をしたいか」の台帳で、手段はその下に交換可能なものとして
  ぶら下がる** (setup#232)。フック・配布物・settings.json のキー・プラグインを足したら、どの意図の
  手段なのかを台帳にも書く — 意図を言えない手段は `claude/tests/intents_test.py` が CI で落とす。
  自作の手段 (`self` / `plugin-self` / `doc`) には `sunset` (本体に何が入ったらやめるか) が必須で、
  本体が更新されるたびに存在理由を問われるのは自作の側。状態 (met / partial / unmet) は手で書かず
  `means` と `gap` から読む。理由の本文は台帳に写さず `rationale` から ADR・Issue・冒頭コメントを指す。
  **台帳に載せるのは、本体の機能と代替関係にあるものだけ** (setup#246)。コミットの書式や
  「1 PR = 1 関心事」のような仕事の流儀は、本体に何が入っても置き換わらず `sunset` を書けないので
  載せない — 古びていないかは見直しスキルの通読 (手順 4) が見る
- SSH の鍵まわりは Secretive (Secure Enclave) 側の手動セットアップが前提。手順の正本は
  `tasks/ssh.yml` 冒頭のコメント。鍵の生成は GUI 操作なので ansible では自動化できない。
  **鍵タイプは ECDSA P-256、"Require Authentication" は外す** — どちらを外しても
  無人セッションが承認待ちで止まる側に倒れる。**この 4 つ (agent の常駐・鍵タイプ・
  承認要求の有無・GitHub への登録) は `bin/ssh-key-check` が検査し、`tasks/git.yml` は
  コミット署名を入れるかどうかをその結果で決める** (#273)。1Password は秘密の保管庫と
  してのみ使う (`bin/secret-read`)
- **Claude デスクトップアプリは起動した時点の PATH を持ち続ける。** Bash ツールのシェルスナップショットが
  zshenv の後でそれを書き戻すので、zshenv が export した変数は届くのに PATH の追加だけが消える
  (セットアップ前から開いていたアプリで踏んだ。#154)。**変数で渡すコマンドは絶対パスで書く**
  (`MOKUME_GYAZO_TOKEN_CMD` がその形)。playbook はアプリが zshenv より古いと再起動を促す。
  新しいマシンで手作業が残る手順は README の「新しいマシンで」に集めてある
- スキルはこのリポでは配らない。自作の汎用スキルは shinyaoguri/claude-plugins (marketplace) の
  プラグインとして配布し、第三者配布スキルも含めて `claude/settings.json` の marketplace 宣言
  (`extraKnownMarketplaces` / `enabledPlugins`) で各マシンへ入れる
- `settings.json` の `permissions.allow` に載せてよいのは**読み取り専用のコマンドだけ**。
  allow は確認プロンプトを消す宣言なので、書き込み系を載せると「聞かれずに実行される」側へ倒れる。
  サブコマンドまで固定して書く (`Bash(git log:*)` は可、`Bash(git:*)` は不可)。
  判定は `claude/tests/settings_test.py` が CI で強制する — 引っかかったら足す前に考え直す。
  プラグイン同梱スクリプトの実行許可はここでなく各スキルの `allowed-tools` frontmatter で宣言する
  (`${CLAUDE_PLUGIN_ROOT}` が展開されるぶん、マシン依存の絶対パスを settings.json に書かずに済む)
- `permissions.additionalDirectories` は「毎回同じ承認を押している場所」だけを足す。ここは
  コマンドでなく**範囲**の宣言で、読み取りが無確認になるだけ (編集の可否は permission mode に
  従うので default モードでは確認が残る)。worktree セッションはリポ本体も設定の実体も範囲外に
  なるため、`~/Repos` / `~/.setup` / `~/.claude` を常設している。パスは `~/` 始まりで書く
  (展開は効く。絶対パスだとユーザー名がマシンに依存する)。範囲の広すぎと書き方は
  `claude/tests/settings_test.py` が CI で見る
- 書き込み系のコマンドを確認なしで通したいときは allow ではなく PreToolUse フック側で判定する。
  allow は文字列の前方一致でしかなく「安全な場合だけ」を表現できないが、フックはリポジトリの
  状態を見て可逆と確認できたときだけ `allow` を返せる (`claude/git-safety-guard.sh` の
  ブランチ掃除と切り替えがその形。素通し = 無出力では permissions へ判定が戻り、結局確認プロンプトが出る)。
  **状態を見ても可逆にならないものは、可逆にしてから通す** — 作業ツリーの取り消しは
  「捨てられるものがそこに在ること」自体が不可逆の理由なので、状態を見ている限り永久に
  確認へ落ちる。同じフックが object DB へ退避し `refs/claude/discarded/*` に固定してから
  allow を返す (setup#142)
- **判定軸は「不可逆か」ではなく「退避を作れたか」** (setup#148)。2 週間の実測で `ask` は
  178 回・人が止めたのは 0 回で、確認が判断ではなく反射になっていた。上の「止まる 5 つ」が
  挙げるのは*どこにも残っていないものを壊すとき*なので、退避を作った後は止める理由が無い。
  いま退避を作るのは 3 つ — 作業ツリーの未コミット変更 / `git branch -D` の前のブランチ
  先端 / `git reset --hard` の前の HEAD。**退避を作れたら、コマンド全体が読めれば `allow`、
  読めなければ素通し** (判定は分類器へ戻る)。「判定不能は安全側」は**退避を作れなかった
  ときの規律**であって、作れたものには当てない
- 退避は 30 日残る。**`git discarded` で一覧・復元する** — 一覧できなければ「多少のリスクを
  許容する」が「気付けないリスク」になる。復元は種類で違う (作業ツリーは
  `git checkout <ref> -- <path>`・ブランチは `git branch <名前> <ref>`・HEAD は
  `git reset --hard <ref>`)
- **退避は、`cd X &&` や `git -C X` の先のリポジトリに作られる** (setup#205)。別リポジトリの操作には
  `allow` を返さず分類器へ戻すので、退避先は画面に出ない。探すときは**そのリポジトリの中で**
  `git discarded` を打つ。操作先が変数などで読めないときは、退避を作れないものとして `ask` になる
- **退避があっても通さないものが 2 つある。** `git clean -f` は追跡外ファイルを object DB へ
  入れられず `-x` では無視対象まで対象に入って費用が非有界になるので `ask` のまま。
  `git checkout <rev> -- <settings.json>` は `autoMode.hard_deny` の自己権限拡大に当たるので、
  退避を作ったうえで `ask` にする (対象は git にパスを展開させて見るので `-- .` でも拾う)
- **リポジトリ標準チェックリスト (`repo-standards.json`) はここには無い。** 正本は
  shinyaoguri/claude-plugins の `plugins/repo-standards/` に同梱されており、項目を増減する
  PR はあちらへ出す (claude-plugins の ADR-0022)。ここに置いていた頃は正本と消費側スクリプトが
  リポジトリを跨いでいて、契約を検証するテストが無かった。プラグインの解決順からこのリポジトリを
  引く経路も外れている (ADR-0030) ので、既存マシンに残る `~/.claude/repo-standards.json` は
  どこからも読まれない dangling な symlink。playbook は消さないので `rm` で外す
- **Bash ツールのシェルは zsh で、MULTIOS が効いている** (setup#291)。`cmd >/dev/null | head` は
  stdout を /dev/null とパイプの**両方**へ流すので、bash の感覚で「捨てた」出力が素通りする。これで
  secret-read の値がトランスクリプトに出た。**秘密の値の行き先は `claude/secret-output-guard.py` が
  コマンド文字列から判定し**、`$(secret-read <役割>)` を値を受け取る道具 (curl・gh など) の引数か
  環境変数の前置に渡す形だけを通す。道具が足りなければ同ファイルの `CONSUMERS` に足す
- **シグナルの送り先は名前ではなく親子関係で持ち主を決める** (`claude/signal-guard.py`・setup#150)。
  Bash ツールのシェルもフックもそのセッションの `claude` プロセスの子なので、対象の一番近い
  `claude` の祖先が自分と違えば別セッションのもので deny になる。`pkill` / `killall` /
  `kill $P` のように送り先が静的に決まらない形も deny で、PID を出すコマンドを先に打って
  数字で送り直させる。**`kill -0` も例外にしていない** — 効いているかを他セッションへ
  本物のシグナルを打たずに確かめるためで、確かめるときは `kill -0 <他セッションの PID>` を使う
- **親子の鎖が切れた孤児は、出所のパスで持ち主を見直す** (setup#153)。スケッチは起動した
  シェルが終わると launchd へ再親付けされて `ppid=1` になるので、親子関係だけを見ていると
  自分で立てたものが時間の経過だけで「判定できない」側へ落ちる (実測で ask の過半がこれだった)。
  引数か cwd にこのセッションの scratchpad (`session_id`) が在れば `allow`、作業ディレクトリが
  在れば**同じ所を開いているセッションが他に居ないときだけ** `allow` — worktree は一意ではなく、
  同じ所を複数のセッションが開くことが実在するため。deny の範囲は setup#150 のままで、
  別セッションのものは変わらず止まる
