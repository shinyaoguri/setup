#!/usr/bin/env zsh

set -e # errorで即座に終了させる

# ----- 変数初期化 -----
localmode=false
GITHUB_REPO_URL="https://github.com/shinyaoguri/setup.git"
SETUP_DIR="$HOME/.setup"
# optional (すぐに要らないもの) をどう扱うか: ask / all / none。
# 既定は ask だが、端末が無ければ選択を出せないので後で none へ倒す (issue #191)
OPTIONAL_MODE=ask

usage() {
	echo "Usage: $0 [-l] [-h] [--with-optional] [--no-optional]"
	echo "  -l              : ローカルモード (リポジトリをクローン済みの場合)"
	echo "  --with-optional : 選択を出さず、optional をすべて入れる"
	echo "  --no-optional   : 選択を出さず、optional を入れない"
	echo "  -h              : ヘルプを表示"
}

# ----- オプション解析 -----
# 長い形は getopts が扱えないので先に抜き、残りを getopts へ渡す
args=()
for a in "$@"; do
	case "$a" in
		--with-optional) OPTIONAL_MODE=all ;;
		--no-optional)   OPTIONAL_MODE=none ;;
		*) args+=("$a") ;;
	esac
done
set -- "${args[@]}"

while getopts "lh" opt; do
	case "$opt" in
		l) localmode=true;;
		h) usage; exit 0 ;;
		*) usage; exit 1 ;;
	esac
done

# 端末が無い (CI・無人実行・パイプ経由) なら選択を出せない。止まらずに進む
if [[ "$OPTIONAL_MODE" == ask ]] && [[ ! -t 0 ]]; then
	OPTIONAL_MODE=none
	NO_TTY=true
fi

echo "============================================================"
echo "  Apple Silicon Mac セットアップ"
echo "============================================================"
echo ""

########
# Step 1: Xcode Command Line Tools
########
echo "📦 Step 1: Xcode Command Line Tools のチェック"
if xcode-select -p >/dev/null 2>&1; then
	echo "   ✓ Xcode Command Line Tools はインストール済みです"
else
	echo "   ⚠️  Xcode Command Line Tools がインストールされていません"
	echo ""
	echo "   インストールを開始します..."
	xcode-select --install
	echo ""
	echo "   ⏸️  インストールが完了したら、このスクリプトを再実行してください"
	exit 0
fi

# **パスが通っていても git が動くとは限らない。** 新品の Mac は Xcode を一度も開いて
# いないので、Xcode.app が選ばれているとライセンス未同意で git / clang がまとめて
# 終了コード 69 で落ちる (`sudo xcode-select -s` で切り替えた直後も同じ)。
# `xcode-select -p` はパスを返すだけなのでここを素通りし、直後の Step 1.5 で git が
# 失敗して「別のリポジトリです」という無関係な診断になっていた (issue #266)。
# 以降はすべて git が前提なので、動くことをここで実測する。
if ! git_error=$(git --version 2>&1 >/dev/null); then
	if [[ "$git_error" == *license* ]]; then
		echo "   ⚠️  Xcode のライセンスに同意していません"
		if [[ -t 0 ]]; then
			# 同意そのものは本人がする。読ませずに accept で通さない
			echo "   同意画面を開きます (スペースで読み進め、最後に agree と入力)..."
			sudo xcodebuild -license
			if ! git_error=$(git --version 2>&1 >/dev/null); then
				echo "   ❌ 同意した後も git を実行できません"
				echo "      $git_error"
				exit 1
			fi
			echo "   ✓ ライセンスに同意しました"
		else
			# 端末が無ければ同意画面を出せない (CI・パイプ経由)
			echo "   ❌ 次を実行して同意してから、このスクリプトを再実行してください"
			echo "      sudo xcodebuild -license accept"
			exit 1
		fi
	else
		echo "   ❌ git を実行できません"
		echo "      $git_error"
		exit 1
	fi
fi
echo ""

##########
# Step 1.5: Playbook パス設定 (cloud モードはリポジトリをクローン)
##########
# 手が付けられない状態から抜ける道。**消させない** — 何が入っているか分からないものを
# rm させる案内は、直せたはずの状態まで消す
setup_rescue_hint() {
	echo "      → 中身に心当たりが無ければ、退避してからやり直してください:"
	echo "        mv \"$SETUP_DIR\" \"$SETUP_DIR.broken.\$(date +%Y%m%d%H%M%S)\""
}
if [[ "$localmode" == true ]]; then
	SCRIPT_DIR="${0:A:h}"
	PLAYBOOK="$SCRIPT_DIR/playbook_sillicon_mac.yml"
else
	echo "📥 Step 1.5: setup リポジトリの準備 ($SETUP_DIR)"
	if [[ -d "$SETUP_DIR/.git" ]]; then
		# **git の失敗理由を捨てない。** 以前は `2>/dev/null || echo ""` で空文字へ
		# 畳んでから URL を照合していたため、ライセンス未同意・所有権の食い違い・
		# クローンの残骸まで「別のリポジトリです: (空)」になっていた。名指しされた
		# 原因が実際の原因と違うと、人はそこから先へ進めない (issue #266)。
		if ! git_error=$(git -C "$SETUP_DIR" rev-parse --git-dir 2>&1 >/dev/null); then
			echo "   ❌ $SETUP_DIR を Git リポジトリとして読めません"
			echo "      $git_error"
			setup_rescue_hint
			exit 1
		fi
		REMOTE_URL=$(git -C "$SETUP_DIR" remote get-url origin 2>/dev/null || true)
		if [[ -z "$REMOTE_URL" ]]; then
			echo "   ❌ $SETUP_DIR に origin がありません (クローンが途中で終わった可能性)"
			setup_rescue_hint
			exit 1
		elif [[ "$REMOTE_URL" != *"shinyaoguri/setup"* ]]; then
			echo "   ❌ $SETUP_DIR は別のリポジトリです: $REMOTE_URL"
			exit 1
		fi
		echo "   ✓ 既存リポジトリを更新します..."
		git -C "$SETUP_DIR" pull --ff-only || echo "   ⚠️  pull に失敗しました (ローカル変更がある可能性)"
	elif [[ -e "$SETUP_DIR" ]]; then
		echo "   ❌ $SETUP_DIR が既に存在します (Git リポジトリではない)"
		setup_rescue_hint
		exit 1
	else
		echo "   📦 リポジトリをクローンします..."
		# **配備先へ直接クローンしない。** 中断 (Ctrl-C・ネットワーク断) で半端な
		# .git が残ると、次の実行は `-d "$SETUP_DIR/.git"` が真になってクローンの
		# やり直しへ戻れない — 1 行で新しいマシンを構築するのが目的なので、最初の
		# 一歩の失敗が手作業を要求してはいけない (issue #269)。
		# 別の置き場へ作ってから移し、後始末は trap に寄せる (set -e があるので、
		# 失敗したときは後ろに並べた rm へ届かない。issue #195 と同じ形)。
		clone_tmp="$SETUP_DIR.partial.$$"
		rm -rf "$clone_tmp"
		trap 'rm -rf "$clone_tmp"' EXIT INT TERM
		git clone "$GITHUB_REPO_URL" "$clone_tmp"
		mv "$clone_tmp" "$SETUP_DIR"
		trap - EXIT INT TERM
	fi
	PLAYBOOK="$SETUP_DIR/playbook_sillicon_mac.yml"
	echo ""
fi

###########
# Step 2: Homebrew
###########
echo "🍺 Step 2: Homebrew のチェック"
if command -v brew >/dev/null 2>&1; then
	echo "   ✓ Homebrew はインストール済みです"
	BREW_VERSION=$(brew --version | head -1)
	echo "   ℹ️  $BREW_VERSION"
else
	echo "   ⚠️  Homebrew がインストールされていません"
	echo ""
	echo "   インストールを開始します..."
	brew_installer=$(mktemp)
	if ! curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$brew_installer"; then
		rm -f "$brew_installer"
		echo "   ❌ Homebrew のインストーラを取得できませんでした (ネットワークを確認してください)"
		exit 1
	fi
	/bin/bash "$brew_installer"
	rm -f "$brew_installer"

	# **インストーラは実行中シェルの PATH を変えない。** 末尾に
	# 「Run this command in your terminal to add Homebrew to your PATH」と表示するだけで、
	# /opt/homebrew/bin を通しているのは zshrc (対話シェル専用) しかない。このまま進むと
	# 直後の Step 3 の `brew install ansible` が command not found になり set -e で死ぬ
	# — Homebrew は入った後なので原因が分かりにくい形で落ちる (issue #166)。
	eval "$(/opt/homebrew/bin/brew shellenv)"
fi
echo ""

##########
# Step 3: Ansible
##########
echo "⚙️  Step 3: Ansible のチェック"
if command -v ansible >/dev/null 2>&1; then
	echo "   ✓ Ansible はインストール済みです"
	ANSIBLE_VERSION=$(ansible --version | head -1)
	echo "   ℹ️  $ANSIBLE_VERSION"
else
	echo "   ⚠️  Ansible がインストールされていません"
	echo ""
	echo "   Homebrew 経由でインストールします..."
	brew install ansible
	echo "   ✓ Ansible のインストールが完了しました"
fi

echo ""

##########
# Step 4: Ansible Collection
##########
echo "📚 Step 4: Ansible Collection のチェック"
if ansible-galaxy collection list 2>/dev/null | grep -q "community.general"; then
	echo "   ✓ community.general はインストール済みです"
	COLLECTION_VERSION=$(ansible-galaxy collection list 2>/dev/null | grep "community.general" | head -1 | awk '{print $2}')
	echo "   ℹ️  Version: $COLLECTION_VERSION"
else
	echo "   ⚠️  community.general がインストールされていません"
	echo ""
	echo "   インストールを開始します..."
	ansible-galaxy collection install community.general 2>&1 | grep -v "^Skipping" || true
	echo "   ✓ Collection のインストールが完了しました"
fi
echo ""

##########
# Step 5: sudo セッションを事前確保 (Cask によっては sudo を要求するため)
##########
echo "🔐 Step 5: sudo パスワードを事前認証 (Cask インストール用)"
echo "   一部の Cask は管理者権限を必要とします。"
sudo -v
# Ansible 実行中も sudo タイムアウトが切れないようバックグラウンドで延長
( while true; do sudo -n true 2>/dev/null || exit; sleep 50; done ) &
SUDO_KEEPALIVE_PID=$!
trap 'kill "$SUDO_KEEPALIVE_PID" 2>/dev/null || true' EXIT INT TERM
echo "   ✓ sudo セッションを維持中 (PID: $SUDO_KEEPALIVE_PID)"
echo ""

##########
# Step 5.5: パッケージの導入 (brew bundle)
#   宣言は Brewfile.required / Brewfile.optional で、読み手は brew bundle だけ。以前は
#   vars/packages.yml を awk の自前パーサと Ansible の 2 系統が読んでいた (issue #221)。
#
#   Ansible の外 (この bootstrap シェル) で入れるのは TTY のため。Ansible 配下の subprocess は
#   controlling TTY を持たないので、cask 内部の `sudo /usr/sbin/installer ...` が
#   credential cache を引けず失敗する (tty_tickets による隔離)。mas も .pkg 系で同じ事情。
#
#   **required は無条件に入れ、optional は報告したうえで選ばせる** (issue #191)。
#   cask の大半は auto_updates: true で自分で更新するため、brew の役割は初回の導入だけ。
#   要らないものまで毎回入れる理由が無い。
#
#   **playbook より前に置く** — fnm が入っていないと、その回の tasks/fnm.yml は
#   「fnm が無ければ skip」へ倒れ、Node.js が黙って入らない (issue #240)。
##########
BREWFILE_REQUIRED="${PLAYBOOK:h}/Brewfile.required"
BREWFILE_OPTIONAL="${PLAYBOOK:h}/Brewfile.optional"
for brewfile in "$BREWFILE_REQUIRED" "$BREWFILE_OPTIONAL"; do
	if [[ ! -f "$brewfile" ]]; then
		echo "   ❌ $brewfile が見つかりません"
		exit 1
	fi
done

# 見出し。gum があれば飾る (無い環境でも読める形に落ちる)
banner() {
	if command -v gum >/dev/null 2>&1; then
		gum style --border rounded --padding "0 1" --border-foreground 212 "$1"
	else
		echo "== $1 =="
	fi
}

# 未導入のものを「<種類><TAB><名前>」で出す。種類は Brewfile の書き方 (brew / cask / mas)。
# **判定は brew bundle 自身に任せる** — check --verbose は未導入を 1 件ずつ
# 「→ Formula fnm needs to be installed.」の形で出す (App Store は App)。
# --no-upgrade: 古いだけのものを未導入に数えない。$1 が - なら標準入力の Brewfile を読む。
# この一覧は **stderr** へ出る (stdout ではない) ので 2>&1 で受ける
bundle_missing() {  # $1=Brewfile
	HOMEBREW_NO_AUTO_UPDATE=1 brew bundle check --verbose --no-upgrade --file="$1" 2>&1 |
		awk '
			/^→ .* needs to be installed\.$/ {
				sub(/^→ /, ""); sub(/ needs to be installed\.$/, "")
				kind = $1; sub(/^[^ ]+ /, "")
				if (kind == "Formula") kind = "brew"
				else if (kind == "Cask") kind = "cask"
				else if (kind == "App") kind = "mas"
				else next
				print kind "\t" $0
			}'
	return 0
}

# 選ばれた「<種類><TAB><名前>」に当たる行だけを Brewfile から抜く。行頭の
# `<種類> "<名前>"` で照合するので、コメントや名前の前方一致 (font-m-plus-1 と
# font-m-plus-1p) は拾わない
bundle_pick() {  # $1=Brewfile。選ばれたものは標準入力から
	awk -F'\t' '
		NR == FNR { if ($2 != "") want[$1 " \"" $2 "\""] = 1; next }
		{ for (w in want) if (index($0, w) == 1) { print; break } }
	' - "$1"
}

# **1 本の失敗で setup 全体を止めない。** brew bundle install は失敗を数えて残りを続け、
# 最後に非ゼロで終わる。このスクリプトは set -e なので、そのまま受けると後ろ (選択・
# playbook・秘密のキャッシュ) が丸ごと実行されない。ここで受け、欠けは最後に check で
# まとめて報告する。必須が欠けたときだけ、最後まで進めたうえで非ゼロで終える (issue #199)。
#
# **cask は brew bundle が既定で --adopt を付ける。** 公式サイトから手で入れたアプリを
# brew の管理下へ取り込む (素の install は "It seems there is already an App at …" で
# 失敗する)。取り込めるのは中身が同じときだけで、版が違えば失敗する — その場合も上の扱い
bundle_install() {  # $1=Brewfile (- なら標準入力)
	brew bundle install --file="$1" && return 0
	echo "   ⚠️  入れられなかったものがあります。続行します (最後にまとめて報告します)"
	return 0
}

# 導入状況を人が読む形で出す。$3 は bundle_missing の出力
report_bundle() {  # $1=見出し $2=Brewfile $3=未導入
	local name
	echo "   [$1]"
	HOMEBREW_NO_AUTO_UPDATE=1 brew bundle list --all --file="$2" 2>/dev/null | while IFS= read -r name; do
		if printf '%s\n' "$3" | cut -f2 | grep -qxF -- "$name"; then
			echo "     · $name (未導入)"
		else
			echo "     ✓ $name"
		fi
	done
}

echo "🍺 Step 5.5: パッケージ (Brewfile.required / Brewfile.optional)"
# homebrew/cask-fonts は 2024-08 に upstream 削除済み。残っていると brew update が 404 で失敗する
brew untap homebrew/cask-fonts >/dev/null 2>&1 || true

banner "インストール状況"
report_bundle "必須" "$BREWFILE_REQUIRED" "$(bundle_missing "$BREWFILE_REQUIRED")"
echo ""

# --- 必須を入れる ---------------------------------------------------------
# 導入済みでも流す: outdated なものの追随 (フォントの版付き cask など) も brew bundle の既定に任せる。
# 選択 UI の fzf / gum と App Store の mas もここで揃う
echo "   → 必須のパッケージを入れます..."
bundle_install "$BREWFILE_REQUIRED"
echo ""

# **任意の判定は必須を入れた後。** mas 行の導入状況を見るのに mas 自身が要り、新しい
# マシンではそれが今入ったばかりなので、先に判定すると App Store の分を読み違える
OPTIONAL_MISSING=$(bundle_missing "$BREWFILE_OPTIONAL")
report_bundle "任意 — 未導入のものから要るものだけ選べます" "$BREWFILE_OPTIONAL" "$OPTIONAL_MISSING"
echo ""

# --- 任意を選ばせる -------------------------------------------------------
# 選択 UI は**ここ 1 か所**から出す。見た目と決定の作法を 2 か所へ写すと、片方だけ
# 直した瞬間に挙動が分かれる (App Store の選択がそうなっていた)。
#
# **fzf は --multi でも、マークが 0 件のまま Enter を押すとカーソル位置の 1 件を返す。**
# チェックボックスのつもりで押しただけで、選んでいないアプリが入っていた (issue #267)。
# 選択数を見て 0 件なら abort (= Esc と同じ「何も入れずに進む」) へ倒す。
# FZF_SELECT_COUNT は fzf 0.52 以降。持たない版では空 → `:-1` で accept へ倒れ、
# 従来どおり動く (キーが無反応になる側へは倒さない)。
fzf_select() {  # $1=見出し, $2=preview コマンド, $3=preview-window。候補は標準入力から
	fzf --multi \
		--height=80% --border=rounded --layout=reverse \
		--marker='◉ ' --pointer='▸' \
		--header=$''"$1"$'\n Tab で選択 / Enter で決定 (選んでいなければ何も入れません) / Esc で何も入れずに進む' \
		--bind 'enter:transform:[ "${FZF_SELECT_COUNT:-1}" -eq 0 ] && echo abort || echo accept' \
		--preview "$2" \
		--preview-window="${3:-right:55%:wrap}" || true
}

# 候補の行は「<種類><TAB><名前>」。preview は formula / cask なら brew info (版・説明・
# ホームページ・auto_updates が読める)。fzf は {N} をシェル引用して渡すので、文字列へ
# 埋めず printf の引数にする (引用符が表示へ漏れない。issue #191)
OPTIONAL_PREVIEW='case {1} in brew) brew info {2..} ;; cask) brew info --cask {2..} ;; *) printf "%s\n\nApp Store アプリ (mas)。App Store.app でサインインが要ります\n" {2..} ;; esac'

OPTIONAL_PICKED=""
if [[ -n "$OPTIONAL_MISSING" ]]; then
	case "$OPTIONAL_MODE" in
		none)
			if [[ -n "${NO_TTY:-}" ]]; then
				echo "   ℹ️  端末が無いので選択は出しません。要るときは、端末からこのスクリプトを"
			else
				echo "   ℹ️  任意のパッケージは入れません。要るときは、端末からこのスクリプトを"
			fi
			echo "      流し直すと未導入のものから選べます。全部入れるなら:"
			echo "      brew bundle install --file=$BREWFILE_OPTIONAL"
			;;
		all)
			OPTIONAL_PICKED=$OPTIONAL_MISSING
			;;
		*)
			if printf '%s\n' "$OPTIONAL_MISSING" | grep -q '^mas'; then
				echo "   ℹ️  App Store アプリ (mas) を選ぶなら、事前に App Store.app でサインインしておいてください"
				echo "      (mas は CLI から sign-in できません)"
			fi
			OPTIONAL_PICKED=$(printf '%s\n' "$OPTIONAL_MISSING" |
				fzf_select '任意のパッケージ (未導入のみ)' "$OPTIONAL_PREVIEW" right:55%:wrap)
			;;
	esac
fi

OPTIONAL_BREWFILE=""
if [[ -n "$OPTIONAL_PICKED" ]]; then
	OPTIONAL_BREWFILE=$(printf '%s\n' "$OPTIONAL_PICKED" | bundle_pick "$BREWFILE_OPTIONAL")
	echo "   → 選んだものを入れます:"
	printf '%s\n' "$OPTIONAL_BREWFILE" | sed 's/^/      /'
	printf '%s\n' "$OPTIONAL_BREWFILE" | bundle_install -
elif [[ -n "$OPTIONAL_MISSING" ]] && [[ "$OPTIONAL_MODE" == ask ]]; then
	echo "   ℹ️  任意のパッケージは選ばれませんでした"
fi
echo ""

##########
# Step 6: Playbook 実行
##########
echo "🎯 Step 6: Ansible Playbook の実行"
echo ""
echo "============================================================"
echo "  Playbook を実行します"
echo "============================================================"
echo ""
ansible-playbook -i "localhost," "$PLAYBOOK"
echo ""

##########
# Step 7: 秘密のキャッシュを温める
##########
# 無人セッション (Claude の hook・scheduled task) は初回の読み出しで 1Password の承認を
# 待って止まる。人がいるここで承認を済ませ、Keychain に入れておく (setup#154)。
# 1Password へのサインインと CLI 連携は GUI 操作なので、まだなら失敗する — 止めずに案内する
echo "🔑 Step 7: 秘密のキャッシュを温める (1Password の承認が出ます)"
if "${PLAYBOOK:h}/bin/secret-read" --warm; then
	echo "   ✓ キャッシュ済み"
else
	echo "   ⚠️  温められなかった役割があります。1Password にサインインして"
	echo "      設定 > 開発者 の「1Password CLI と連携」を有効にし、使う役割の項目に"
	echo "      タグ secret-read/<役割> を付けてから打ち直してください (使わない役割は放っておいてよい):"
	echo "        ${PLAYBOOK:h}/bin/secret-read --warm"
fi
echo ""
echo "============================================================"
echo "  ✅ セットアップが完了しました!"
echo "============================================================"
echo ""
# 鍵まわりは GUI 操作が要るので setup では完結しない。playbook (Step 6) の中でも同じ検査が
# 走るが、その出力は長い実行の途中に流れるので、**最後にもう一度ここで流して見せる**。
#
# **「ssh-key-check を打ってください」と案内するのではなく、実際に流す。** 検査はもう
# できるのに、もう一手を要求すると、その一手を打たずに終わる (issue #282)。
#
# 条件を `~/.ssh/git_signing_key.pub` の有無にしていた頃は、**GitHub に登録し忘れた状態で
# 黙っていた** — あのファイルはローカルで署名できれば書かれる (登録はその前提ではない。
# issue #273) ので、「鍵は作った・登録していない」が「完了しました」だけで終わり、push が
# 通らないことに後で気付くことになっていた。検査そのものを条件にすれば、そこも拾える。
#
# 全部満たしているマシンでは 1 行も出さない。毎回 6 行出すと、本当に見るべきときに
# 読まれなくなる。検査の非 0 は「鍵が未完成」であって setup の失敗ではないので、
# ここで受けて止めない (set -e で落とさない)。
report_ssh_key_state() { # $1=検査器  $2=直した後に流す playbook
	local report
	report=$("$1" 2>&1) && return 0
	echo "  ⚠️  SSH 鍵まわりがまだ完成していません。"
	echo ""
	printf '%s\n' "$report" | sed 's/^./     &/'
	echo ""
	echo "     直したら、次を流してください:"
	echo "       ansible-playbook $2 --tags ssh,git"
	echo ""
}
report_ssh_key_state "${PLAYBOOK:h}/bin/ssh-key-check" "${PLAYBOOK}"

echo "  次のステップ:"
echo "    1. ターミナルを再起動してください"
echo "    2. 一度ログアウトして入り直してください"
echo "       キーリピート・トラックパッド・日本語入力の句読点・修飾キーの入れ替えは、"
echo "       defaults に書いても動いているプロセスには届きません。"
echo "       効いていないように見えても、"
echo "       再ログイン後に効きます (Dock だけは playbook が入れ直すので即時)"
echo "    3. インストールされたアプリを起動して初期設定を行ってください"
echo "    4. 手作業が残る項目 (Secretive の鍵・1Password の CLI 連携など) は README の「新しいマシンで」を参照"
echo ""

# 入れられなかったもの。途中で止めなかったぶん、ここで必ず見える形にする。
# 判定は導入を試みた後の check (brew bundle の出力を読み解くより、状態を見るほうが確か)
if [[ -n "$OPTIONAL_BREWFILE" ]]; then
	OPTIONAL_LEFT=$(printf '%s\n' "$OPTIONAL_BREWFILE" | bundle_missing -)
	if [[ -n "$OPTIONAL_LEFT" ]]; then
		echo "  ⚠️  入れられなかったもの (任意):"
		printf '%s\n' "$OPTIONAL_LEFT" | sed 's/^/       /'
		echo "     このスクリプトを流し直すと、未導入のものとして再び選べます"
		echo ""
	fi
fi
REQUIRED_LEFT=$(bundle_missing "$BREWFILE_REQUIRED")
if [[ -n "$REQUIRED_LEFT" ]]; then
	echo "  ❌ 入れられなかったもの (必須):"
	printf '%s\n' "$REQUIRED_LEFT" | sed 's/^/       /'
	echo "     鍵まわりと playbook の前提です。手で入れてある版が cask の版と違うと --adopt は"
	echo "     取り込めません。アプリを最新にしてから次を流してください:"
	echo "       brew bundle install --file=$BREWFILE_REQUIRED"
	echo ""
	exit 1
fi
