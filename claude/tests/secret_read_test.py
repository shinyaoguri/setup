#!/usr/bin/env python3
"""bin/secret-read のテスト。

本物の op を呼ぶと 1Password の承認プロンプトが出てしまい、本物の security を呼ぶと
実際の Keychain を汚す。どちらも PATH の先頭に偽物を置いて差し替える (provisioning
preflight のテストと同じ型)。検証したいのは「どの参照をキャッシュしてよいと判断し、
いつ op を呼ばずに済ませるか」であって、op や security の挙動ではない。

このスクリプトの肝は **op を呼ばずに値が返せること** (= 1Password がロックされていても
無人セッションが止まらない) と、**許可リストに無い役割や、直接渡された参照を Keychain に
残さないこと** (= 等級の線引き) の 2 点なので、そこを厚く見る。

キャッシュは役割 (gyazo-token など) を通したときだけ行い、役割にどの項目を充てるかは
1Password のタグ secret-read/<役割> で決まる (issue #289)。偽 op は項目の一覧を JSON で
持ち、タグでの検索・項目の取得・op read を本物と同じ形で返す。

    python3 claude/tests/secret_read_test.py
"""

import base64
import fcntl
import json
import os
import pty
import shutil
import stat
import subprocess
import tempfile
import termios
import time
import unittest
from pathlib import Path

from hookenv import clean_env

SCRIPT = Path(__file__).resolve().parent.parent.parent / "bin" / "secret-read"

ROLE = "gyazo-token"
OTHER_ROLE = "cosense-pat"
SSH_ROLE = "ssh-key"   # 許可リストに載せない役割 (タグは付いている)
SSH_REF = "op://Private/SSH Key/private key"

# 偽 security。実際の Keychain の代わりにディレクトリへ書く。service 名はスラッシュを
# 含む (op:// の参照そのもの) のでハッシュにしてファイル名にする。
FAKE_SECURITY = r"""#!/usr/bin/env bash
set -u
cmd="$1"; shift
svc=""; want_w=0
while [ $# -gt 0 ]; do
  case "$1" in
    -s) svc="$2"; shift 2 ;;
    -a) shift 2 ;;
    -l|-j) shift 2 ;;
    -w) want_w=1; shift ;;
    -U) shift ;;
    *) shift ;;
  esac
done
key="$FAKE_KEYCHAIN/$(printf '%s' "$svc" | shasum | cut -d' ' -f1)"
case "$cmd" in
  add-generic-password)
    # FAKE_SECURITY_RO は「読めるし消せるが書けない」状態の再現。キャッシュを
    # 書く前に消していると、この状況で古い値ごと失われる (issue #168)
    [ -n "${FAKE_SECURITY_RO:-}" ] && exit 1
    # 本物はパスワードを getpass() で読み、getpass は **/dev/tty を先に開く** (開けない
    # ときだけ stdin へ落ちる)。制御端末があるとパイプは読まれず、端末にプロンプトを
    # 出したまま待ち続ける (実測。issue #212)。ここを常に stdin から読む作りにして
    # いたため、人が端末から打つ経路でだけ止まることを検査が拾えなかった。
    # 本物どおりに待つとテストが固まるので、印を残してすぐ失敗する
    if ( : </dev/tty ) 2>/dev/null; then
      : > "$FAKE_KEYCHAIN/PROMPTED_ON_TTY"
      exit 1
    fi
    read -r first || exit 1
    read -r second || exit 1
    [ "$first" = "$second" ] || exit 1
    # 本物は stdin から読むパスワードを 128 文字で黙って切る (実測)。ここを無制限に
    # すると、切り詰めで壊れる値があっても検査が緑のままになる
    printf '%s' "${first:0:128}" > "$key"
    ;;
  find-generic-password)
    [ -f "$key" ] || exit 44
    [ "$want_w" -eq 1 ] && cat "$key"
    ;;
  delete-generic-password)
    [ -f "$key" ] || exit 44
    rm -f "$key"
    ;;
  *) exit 2 ;;
esac
exit 0
"""

# 偽 op。呼ばれた回数を数えられるようログを残す。
#
# 1Password の中身は FAKE_OP_ITEMS (JSON の項目一覧) に持つ。本物と同じ 3 つの口を返す:
#   op item list --tags <タグ> --format json   タグの付いた項目 (値は含まない)
#   op item get <ID> --vault <ID> --format json  フィールド (値つき) と添付ファイルの名前
#   op read op://<保管庫>/<項目>/<フィールドか添付ファイル>
# 項目に無い参照の op read は FAKE_OP_VALUE_FILE の中身を返す (直接渡す参照の再現)。
#
# FAKE_OP_HANG は「1Password がロックされていて、承認ダイアログを出したまま返らない」の
# 再現。本物に寄せるための条件が 3 つある:
#
#   1. SIGALRM では死なない — op は Go 製で、alarm(2) 頼みのタイムアウトは効かない。
#      ここを素の `sleep` にすると本物では通らない実装が緑になってしまう (実際になった)
#   2. SIGTERM / SIGKILL では死ぬ — 諦める側はここまでやる必要がある
#   3. 子プロセスを持たない — 親だけ殺しても子が stdout を掴んだままだとコマンド置換が
#      返らない。この偽物は自分自身が眠るので、殺す相手は 1 つのまま
FAKE_OP = r"""#!/usr/bin/env python3
import json, os, signal, sys, time

args = sys.argv[1:]
with open(os.environ["FAKE_OP_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
if os.environ.get("FAKE_OP_HANG"):
    signal.signal(signal.SIGALRM, signal.SIG_IGN)
    time.sleep(float(os.environ["FAKE_OP_HANG"]))
    sys.exit(1)
if os.environ.get("FAKE_OP_FAIL"):
    sys.stderr.write("[ERROR] could not read secret: item not found\n")
    sys.exit(1)

with open(os.environ["FAKE_OP_ITEMS"]) as f:
    items = json.load(f)

def opt(name):
    return args[args.index(name) + 1] if name in args else None

def summary(item):
    return {k: item[k] for k in ("id", "title", "vault", "tags")}

if args[:2] == ["item", "list"]:
    tag = opt("--tags")
    print(json.dumps([summary(i) for i in items if tag in i["tags"]]))
elif args[:2] == ["item", "get"]:
    found = [i for i in items if i["id"] == args[2] and i["vault"]["id"] == opt("--vault")]
    if not found:
        sys.stderr.write("[ERROR] item not found\n")
        sys.exit(1)
    item = dict(summary(found[0]))
    item["fields"] = found[0].get("fields", [])
    if found[0].get("files"):
        item["files"] = [{"name": f["name"]} for f in found[0]["files"]]
    print(json.dumps(item))
elif args[:1] == ["read"]:
    ref = args[1]
    parts = ref[len("op://"):].split("/", 2)
    for item in items:
        if parts[0] not in (item["vault"]["id"], item["vault"]["name"]):
            continue
        if parts[1] not in (item["id"], item["title"]):
            continue
        for field in item.get("fields", []):
            if parts[2] in (field["id"], field["label"]):
                print(field.get("value", ""))
                sys.exit(0)
        for file in item.get("files", []):
            if parts[2] == file["name"]:
                print(file["content"])
                sys.exit(0)
        sys.stderr.write("[ERROR] field not found\n")
        sys.exit(1)
    with open(os.environ["FAKE_OP_VALUE_FILE"]) as f:
        sys.stdout.write(f.read())
else:
    sys.exit(2)
"""


def credential_item(item_id, title, value, tags, vault="vault-a"):
    return {
        "id": item_id,
        "title": title,
        "vault": {"id": vault, "name": vault.title()},
        "tags": list(tags),
        "fields": [{"id": "credential", "label": "credential", "value": value}],
    }


class SecretReadTestCase(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.workdir.cleanup)
        self.root = Path(self.workdir.name)

        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.keychain = self.root / "keychain"
        self.keychain.mkdir()
        self.op_log = self.root / "op.log"
        self.op_log.write_text("")
        self.value_file = self.root / "value"
        self.items_file = self.root / "items.json"
        # 1Password の中身。役割 gyazo-token と ssh-key にはタグの付いた項目が 1 つずつある
        # (ssh-key は許可リストに無いので、タグがあってもキャッシュしてはいけない)
        self.items = [
            credential_item("gyazo-id", "Gyazo API", "", [f"secret-read/{ROLE}"]),
            credential_item("ssh-id", "SSH Key (role)", "ssh-private", [f"secret-read/{SSH_ROLE}"], vault="vault-b"),
        ]
        self.set_op_value("gyazo-token-abc")

        # スクリプトは許可リストを**自分の隣** (<置き場>/../secret-cache-allowlist) からしか
        # 読まない。差し替え口を環境変数で持つと、線引きそのものを外から動かせてしまう
        # (issue #214)。テストは本物と同じ配置を一時ディレクトリに作り、写しを流す
        checkout = self.root / "checkout"
        (checkout / "bin").mkdir(parents=True)
        self.SCRIPT_UNDER_TEST = checkout / "bin" / "secret-read"
        shutil.copy(SCRIPT, self.SCRIPT_UNDER_TEST)
        self.allowlist = checkout / "secret-cache-allowlist"
        self.allowlist.write_text(f"# コメント行\n\n{ROLE}\n")

        self.install(self.bin / "security", FAKE_SECURITY)
        self.install(self.bin / "op", FAKE_OP)

    def install(self, path, body):
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def set_op_value(self, value):
        """役割 gyazo-token に充てた項目の値と、直接渡す参照が返す値を変える。"""
        self.value_file.write_text(value + "\n")
        self.items[0]["fields"][0]["value"] = value

    def item_titled(self, title):
        return next(item for item in self.items if item["title"] == title)

    def run_script(
        self,
        *args,
        with_op=True,
        op_fails=False,
        op_hangs=None,
        keychain_readonly=False,
        ttl=None,
        refresh_timeout=None,
        retry=None,
        controlling_tty=False,
        extra_env=None,
    ):
        env = clean_env()
        env["PATH"] = f"{self.bin}:/usr/bin:/bin"
        env["FAKE_KEYCHAIN"] = str(self.keychain)
        env["FAKE_OP_LOG"] = str(self.op_log)
        env["FAKE_OP_VALUE_FILE"] = str(self.value_file)
        env["FAKE_OP_ITEMS"] = str(self.items_file)
        self.items_file.write_text(json.dumps(self.items))
        if keychain_readonly:
            env["FAKE_SECURITY_RO"] = "1"
        if op_fails:
            env["FAKE_OP_FAIL"] = "1"
        if op_hangs is not None:
            env["FAKE_OP_HANG"] = str(op_hangs)
        if ttl is not None:
            env["SECRET_CACHE_TTL"] = str(ttl)
        if refresh_timeout is not None:
            env["SECRET_CACHE_REFRESH_TIMEOUT"] = str(refresh_timeout)
        if retry is not None:
            env["SECRET_CACHE_RETRY"] = str(retry)
        if extra_env:
            env.update(extra_env)
        if not with_op:
            # op を PATH から外す = 1Password が使えない状況の再現
            (self.bin / "op").unlink()
        return subprocess.run(
            [str(self.SCRIPT_UNDER_TEST), *args],
            env=env,
            capture_output=True,
            text=True,
            preexec_fn=self.acquire_controlling_tty if controlling_tty else os.setsid,
        )

    def acquire_controlling_tty(self):
        """子プロセスに制御端末を持たせる (人が端末から打った状態の再現)。

        stdin / stdout はパイプのまま。security が見るのは標準入出力ではなく
        **制御端末があるかどうか**なので、再現に要るのはそこだけ。
        """
        os.setsid()
        fcntl.ioctl(self.pty_slave, termios.TIOCSCTTY, 0)

    def op_calls(self):
        return [line for line in self.op_log.read_text().splitlines() if line]

    def fetches(self):
        """1Password から役割を読みに行った回数 (解決はタグでの検索から始まる)。"""
        return [line for line in self.op_calls() if line.startswith("item list")]

    def cached_entries(self):
        """Keychain に残ったもの。充てた項目の名前の控え (値ではない) は数えない。"""
        names = {self.keychain_path(f"secret-read/{role}#item").name for role in (ROLE, OTHER_ROLE, SSH_ROLE)}
        return [p for p in self.keychain.iterdir() if p.name not in names]

    # --- キャッシュの中身を直接いじるためのヘルパー ---
    #
    # 寿命の検証で実時間を待つとテストが遅く不安定になるので、Keychain 側の最終取得時刻を
    # 過去へずらして「古くなった状態」を作る。偽 security と同じ規則でファイル名を決める。

    def keychain_path(self, service):
        digest = subprocess.run(
            ["shasum"], input=service, capture_output=True, text=True
        ).stdout.split()[0]
        return self.keychain / digest

    def cache_path(self, role):
        """役割の値を預けた Keychain の項目。"""
        return self.keychain_path(f"secret-read/{role}")

    def attempt_path(self, role):
        return self.keychain_path(f"secret-read/{role}#attempt")

    def age_cache(self, role, seconds):
        """キャッシュの最終取得時刻を seconds 秒だけ過去へずらす。"""
        path = self.cache_path(role)
        epoch, _, encoded = path.read_text().partition(":")
        path.write_text(f"{int(epoch) - seconds}:{encoded}")

    def age_failed_attempt(self, role, seconds):
        """取り直しに失敗した時刻の控えを seconds 秒だけ過去へずらす。"""
        path = self.attempt_path(role)
        path.write_text(str(int(path.read_text()) - seconds))

    def write_legacy_cache(self, role, value):
        """時刻を持たない旧形式 (base64 のみ) のキャッシュを置く。"""
        encoded = base64.b64encode(value.encode()).decode()
        self.cache_path(role).write_text(encoded)

    # --- キャッシュしてよい参照 ---

    def test_初回は_op_を呼んで値を返しキャッシュする(self):
        result = self.run_script(ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        self.assertEqual(len(self.fetches()), 1)
        self.assertEqual(len(self.cached_entries()), 1)

    def test_2回目は_op_を呼ばずにキャッシュから返す(self):
        self.run_script(ROLE)
        # 1Password 側の値を変えても、キャッシュを見ている限り影響を受けないはず
        self.set_op_value("changed-in-1password")
        result = self.run_script(ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        self.assertEqual(len(self.op_calls()), len(self.fetches()) * 3, "前提: 1 回の解決は op 3 回")
        self.assertEqual(len(self.fetches()), 1, "2 回目に op を呼んでいる")

    def test_op_が無くてもキャッシュがあれば読める(self):
        """本命の性質。1Password がロック / 不在でも無人セッションが止まらないこと。"""
        self.run_script(ROLE)
        result = self.run_script(ROLE, with_op=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")

    def test_op_もキャッシュも無ければ理由を言って失敗する(self):
        result = self.run_script(ROLE, with_op=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("op", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_改行や記号を含む値も壊さず往復する(self):
        secret = "line1\nline2 with spaces\tand=symbols/+"
        self.set_op_value(secret)
        first = self.run_script(ROLE)
        second = self.run_script(ROLE, with_op=False)
        self.assertEqual(first.stdout, secret + "\n")
        self.assertEqual(second.stdout, secret + "\n", "キャッシュ往復で値が変わった")

    # --- 長い値 ---
    #
    # security(1) は stdin から読む値を 128 文字で黙って切る。以前は長い値を断片に分けて
    # 預けていたが、読み書きが原子的でなく、ローテートの瞬間に読むと新旧の断片が混ざった
    # 値を返しえた (issue #216)。いまは分割せず、収まらない値はキャッシュしない。
    # 預ける文字列は "<10 桁の時刻>:<base64>" なので、収まる値は 87 バイトまで。

    def test_上限に収まる最長の値はキャッシュして往復する(self):
        secret = "x" * 87  # base64 で 116 文字 → 預ける文字列は 127 文字
        self.set_op_value(secret)
        first = self.run_script(ROLE)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stderr, "")
        cached = self.run_script(ROLE, with_op=False)
        self.assertEqual(cached.stdout, secret + "\n", "キャッシュ往復で値が変わった")
        self.assertEqual(len(self.cached_entries()), 1)

    def test_上限を超える値はキャッシュせず理由を言う(self):
        """切り詰めた値や断片を残さない。値そのものは op から取れているので返す。

        秘密鍵のような長い値では、以前 base64 の折り返しで黙って切り詰められ、
        GitHub App の秘密鍵 (1678 バイト) がヘッダ行だけになったことがある。
        """
        body = "\n".join("MIIEpQIBAAKCAQEAuSODvgDARc6Vjq0xKiX3B1kF3erBJ5V+OwY0R" for _ in range(26))
        secret = f"-----BEGIN RSA PRIVATE KEY-----\n{body}\n-----END RSA PRIVATE KEY-----"
        self.set_op_value(secret)
        result = self.run_script(ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, secret + "\n")
        self.assertIn("長すぎ", result.stderr)
        self.assertNotIn("MIIEpQ", result.stderr, "エラー文に値が出ている")
        self.assertEqual(self.cached_entries(), [], "上限を超える値を Keychain に残している")

        # キャッシュが無いので、op が無ければ読めない (切り詰めた値を返さない)
        cached = self.run_script(ROLE, with_op=False)
        self.assertNotEqual(cached.returncode, 0)
        self.assertEqual(cached.stdout, "")

    def test_上限を1バイトでも超える値はキャッシュしない(self):
        self.set_op_value("x" * 88)  # base64 で 120 文字 → 預ける文字列は 131 文字
        result = self.run_script(ROLE)
        self.assertEqual(result.stdout, "x" * 88 + "\n")
        self.assertIn("長すぎ", result.stderr)
        self.assertEqual(self.cached_entries(), [])

    def test_分割していた頃の項目は読まずに取り直して上書きする(self):
        """断片を連結して返すと、混ざった値を返しうる経路が残る (issue #216)。"""
        encoded = base64.b64encode(b"chunked-old-token").decode()
        self.cache_path(ROLE).write_text(f"{int(time.time())}:@2")
        self.keychain_path(f"secret-read/{ROLE}#1").write_text(encoded[:12])
        self.keychain_path(f"secret-read/{ROLE}#2").write_text(encoded[12:])
        self.set_op_value("rotated-token")

        result = self.run_script(ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "rotated-token\n")
        self.assertNotIn(":@", self.cache_path(ROLE).read_text(), "新形式へ上書きされていない")

    def test_warm_は上限を超える役割を取れなかった側に数える(self):
        self.set_op_value("x" * 200)
        result = self.run_script("--warm")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(ROLE, result.stdout)
        self.assertIn("長すぎ", result.stderr)
        self.assertNotIn("x" * 20, result.stdout + result.stderr, "--warm が値を漏らしている")
        self.assertEqual(self.cached_entries(), [])

    # --- キャッシュしてはいけない参照 ---

    def test_許可リストに無い参照は_Keychain_に残さない(self):
        result = self.run_script(SSH_REF)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")  # 偽 op は同じ値を返す
        self.assertEqual(self.cached_entries(), [], "等級の違う秘密がキャッシュされた")

    def test_許可リストに無い参照は毎回_op_を呼ぶ(self):
        self.run_script(SSH_REF)
        self.run_script(SSH_REF)
        self.assertEqual(len(self.op_calls()), 2)

    def test_コメント行や空行は許可リストとして数えない(self):
        self.allowlist.write_text(f"#{ROLE}\n\n   \n")
        self.run_script(ROLE)
        self.assertEqual(self.cached_entries(), [], "コメント行を許可として読んでいる")

    def test_許可リストの前後の空白は無視する(self):
        self.allowlist.write_text(f"  {ROLE}  \n")
        self.run_script(ROLE)
        self.assertEqual(len(self.cached_entries()), 1)

    # --- 役割の解決 (1Password のタグ。issue #289) ---
    #
    # 公開リポジトリには役割だけを書き、どの項目を充てるかは使う人の 1Password が決める。
    # 取り違えると別の秘密をキャッシュに入れかねないので、曖昧なら読まずに止まること、
    # 付け替えに追いつくことを見る。

    def test_役割はタグの付いた項目の_credential_を読む(self):
        result = self.run_script(ROLE)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        reads = [c for c in self.op_calls() if c.startswith("read ")]
        self.assertEqual(reads, ["read op://vault-a/gyazo-id/credential"], "ID で組んだ参照を読んでいない")

    def test_タグの付いた項目が無ければ理由を言って失敗する(self):
        self.items[0]["tags"] = []
        result = self.run_script(ROLE)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn(f"secret-read/{ROLE}", result.stderr, "どのタグを付ければよいか言っていない")
        self.assertEqual(self.cached_entries(), [])

    def test_タグの付いた項目が2件あれば読まずに止まる(self):
        """どちらを読むべきか分からないときに片方を選ばない (取り違えた秘密を預けない)。"""
        self.items.append(credential_item("dup-id", "Gyazo API (old)", "old-token", [f"secret-read/{ROLE}"]))
        result = self.run_script(ROLE)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("Gyazo API (old)", result.stderr, "重なっている項目の名前を出していない")
        self.assertFalse([c for c in self.op_calls() if c.startswith("read ")], "曖昧なまま値を読んでいる")
        self.assertEqual(self.cached_entries(), [])

    def test_credential_が無ければただ1つの添付ファイルを読む(self):
        """GitHub App の秘密鍵のように、値が添付ファイル (.pem) で置かれている項目。"""
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----"
        self.items[0]["fields"] = [{"id": "notesPlain", "label": "notesPlain", "value": "メモ"}]
        self.items[0]["files"] = [{"name": "app.2026-08-26.private-key.pem", "content": pem}]
        result = self.run_script(ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, pem + "\n")
        self.assertEqual(self.run_script(ROLE, with_op=False).stdout, pem + "\n")

    def test_credential_が空なら添付ファイルを読む(self):
        """「API 認証情報」の項目は credential の欄を最初から持つ。空のまま鍵を添付した形。

        欄があるかどうかで選ぶと、空の欄を読みに行って添付に届かない (実機の mokume-agent の
        項目で踏んだ)。本物の op は空の欄の value を JSON に出さないので、ここでも出さない。
        """
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----"
        self.items[0]["fields"] = [{"id": "credential", "label": "認証情報", "type": "CONCEALED"}]
        self.items[0]["files"] = [{"name": "app.2026-08-26.private-key.pem", "content": pem}]
        result = self.run_script(ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, pem + "\n")

    def test_credential_に値があれば添付ファイルより優先する(self):
        self.items[0]["files"] = [{"name": "memo.txt", "content": "添付の中身"}]
        result = self.run_script(ROLE)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")

    def test_credential_も添付ファイルも1つに決まらなければ失敗する(self):
        self.items[0]["fields"] = []
        self.items[0]["files"] = [
            {"name": "a.pem", "content": "a"},
            {"name": "b.pem", "content": "b"},
        ]
        result = self.run_script(ROLE)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("Gyazo API", result.stderr)
        self.assertEqual(self.cached_entries(), [])

    def test_タグを付け替えたら取り直しで新しい項目に追いつく(self):
        """鍵を差し替えるときは、新しい項目にタグを移すだけで済む (設定ファイルを直さない)。"""
        self.run_script(ROLE, ttl=100)
        self.items[0]["tags"] = []
        self.items.append(credential_item("new-id", "Gyazo API 2", "new-token", [f"secret-read/{ROLE}"]))
        self.age_cache(ROLE, 200)

        result = self.run_script(ROLE, ttl=100)
        self.assertEqual(result.stdout, "new-token\n")
        self.assertIn("Gyazo API 2", self.run_script("--check").stdout)

    def test_許可リストに無い役割は_op_を呼ぶ前に弾く(self):
        """タグが付いていても、レビューを経ていない役割はキャッシュしない。"""
        result = self.run_script(SSH_ROLE)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("許可リスト", result.stderr)
        self.assertEqual(self.op_calls(), [])
        self.assertEqual(self.cached_entries(), [])

    def test_役割名に大文字や記号は使えない(self):
        for name in ("Gyazo-Token", "gyazo_token", "gyazo/token", "-gyazo"):
            result = self.run_script(name)
            self.assertNotEqual(result.returncode, 0, name)
        self.assertEqual(self.op_calls(), [])

    def test_直接渡した参照は許可リストの役割と同じ項目でもキャッシュしない(self):
        """キャッシュの入口は役割だけ。参照の形で渡すと、等級の線引きの外を通れてしまう。"""
        result = self.run_script("op://vault-a/gyazo-id/credential")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        self.assertEqual(self.cached_entries(), [])

    def test_forget_は役割に移る前の参照のキャッシュも消せる(self):
        legacy = "op://Automation/Gyazo API/credential"
        encoded = base64.b64encode(b"legacy-token").decode()
        self.keychain_path(legacy).write_text(f"1:{encoded}")
        result = self.run_script("--forget", legacy)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.keychain.iterdir()), [])

    def test_forget_は充てた項目の名前の控えも消す(self):
        self.run_script(ROLE)
        self.run_script("--forget", ROLE)
        self.assertEqual(list(self.keychain.iterdir()), [], "控えが残っている")

    # --- キャッシュの寿命 ---
    #
    # 正本は 1Password 側なので、古くなったキャッシュは黙って正本を裏切る。ローテートに
    # 自動で追いつくこと、そのために可用性 (ロック中でも読める) を犠牲にしないことの 2 つを
    # 対で見る。

    def test_寿命を過ぎたら_op_から取り直して新しい値を返す(self):
        self.run_script(ROLE, ttl=100)
        self.set_op_value("rotated-token")
        self.age_cache(ROLE, 200)

        result = self.run_script(ROLE, ttl=100)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "rotated-token\n")

    def test_取り直したら次の呼び出しでは_op_を呼ばない(self):
        """取り直しで時刻が進むこと。進まなければ毎回 op を叩きに行ってしまう。"""
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)
        self.run_script(ROLE, ttl=100)
        calls_after_refresh = len(self.op_calls())

        self.run_script(ROLE, ttl=100)
        self.assertEqual(len(self.op_calls()), calls_after_refresh)

    def test_取り直しに失敗しても古い値で動き続ける(self):
        """本命の性質。1Password が閉じていても呼び出し側は止まらない。"""
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)

        result = self.run_script(ROLE, ttl=100, op_fails=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")

    def test_取り直しに失敗した直後は_op_を呼び直さない(self):
        """再試行の抑制。これが無いとロック中は呼び出しのたびにタイムアウトを待つ。"""
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)
        self.run_script(ROLE, ttl=100, op_fails=True)
        calls_after_failure = len(self.op_calls())

        self.run_script(ROLE, ttl=100, op_fails=True)
        self.assertEqual(len(self.op_calls()), calls_after_failure)

    def test_取り直しに失敗したら短い間隔でもう一度試す(self):
        """失敗のたびに次の試行を TTL いっぱい先送りしない (issue #213)。

        以前は失敗するとキャッシュの時刻を現在へ進めていたので、次の試行は 24 時間後
        だった。期限切れ後の最初の読み出しが毎回ロック中に当たる構成 (夜間の
        scheduled task) では失敗が毎日繰り返され、いつまでもローテートに追いつかない。
        """
        self.run_script(ROLE, ttl=100000, retry=60)
        self.age_cache(ROLE, 200000)
        self.run_script(ROLE, ttl=100000, retry=60, op_fails=True)
        self.set_op_value("rotated-token")

        # 間隔の内側では呼び直さない (ロック中に毎回タイムアウトを待たない)
        result = self.run_script(ROLE, ttl=100000, retry=60)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")

        # 間隔を過ぎたら試す。TTL (100000 秒) は待たない
        self.age_failed_attempt(ROLE, 61)
        result = self.run_script(ROLE, ttl=100000, retry=60)
        self.assertEqual(result.stdout, "rotated-token\n")

    def test_取り直しに失敗しても最終取得時刻は動かさない(self):
        """--check が、失敗しただけの時刻を「取得した時刻」として見せない。"""
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 3 * 3600)
        self.run_script(ROLE, ttl=100, op_fails=True)

        listing = self.run_script("--check").stdout
        self.assertIn("3 時間前に取得", listing)
        self.assertIn("取り直しに失敗", listing)

    def test_取り直しに成功したら失敗の控えを消す(self):
        self.run_script(ROLE, ttl=100, retry=0)
        self.age_cache(ROLE, 200)
        self.run_script(ROLE, ttl=100, retry=0, op_fails=True)
        self.assertTrue(self.attempt_path(ROLE).exists())

        self.run_script(ROLE, ttl=100, retry=0)
        self.assertFalse(self.attempt_path(ROLE).exists())
        self.assertNotIn("取り直しに失敗", self.run_script("--check").stdout)

    def test_refresh_で取り直せたら失敗の控えを消す(self):
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)
        self.run_script(ROLE, ttl=100, op_fails=True)

        self.run_script("--refresh", ROLE)
        self.assertNotIn("取り直しに失敗", self.run_script("--check").stdout)

    def test_forget_は失敗の控えも消す(self):
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)
        self.run_script(ROLE, ttl=100, op_fails=True)

        self.run_script("--forget", ROLE)
        self.assertEqual(self.cached_entries(), [])

    def test_取り直しに失敗しても値は壊さない(self):
        """時刻だけ進めるつもりで値まで飛ばしていないこと。"""
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)
        self.run_script(ROLE, ttl=100, op_fails=True)

        result = self.run_script(ROLE, ttl=100, with_op=False)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")

    def test_Keychain_に書けなくてもキャッシュは残る(self):
        """書く前に消していると、書けない状況で古い値ごと失われる (issue #168)。

        この仕組みの本命は「1Password が閉じていても呼び出し側が止まらない」ことなので、
        Keychain が一時的に書けないだけでキャッシュを失ってはいけない。
        """
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)

        # 書き込みだけが失敗する状況で取り直しに行く (op は成功する)
        result = self.run_script(ROLE, ttl=100, keychain_readonly=True)
        self.assertEqual(result.returncode, 0, result.stderr)

        self.assertTrue(
            self.cache_path(ROLE).exists(), "書き込み失敗でキャッシュが消えた"
        )
        again = self.run_script(ROLE, ttl=100, with_op=False)
        self.assertEqual(again.stdout, "gyazo-token-abc\n")

    def test_refresh_が失敗してもキャッシュは残る(self):
        """--refresh はロックを解いて急ぐためのコマンドで、壊すためのものではない。

        消してから取り直していると、1Password がロック中に打ったときに
        「消えた」だけが残る — 無人セッションが止まる、防ぎたかった状態そのもの。
        """
        self.run_script(ROLE, ttl=100)

        result = self.run_script("--refresh", ROLE, op_fails=True)
        self.assertNotEqual(result.returncode, 0, "失敗が呼び出し側へ伝わっていない")

        self.assertTrue(
            self.cache_path(ROLE).exists(), "--refresh の失敗でキャッシュが消えた"
        )
        again = self.run_script(ROLE, ttl=100, with_op=False)
        self.assertEqual(again.stdout, "gyazo-token-abc\n")

    def test_op_が返ってこなくても待たされずキャッシュを返す(self):
        """ロック中の op read は承認待ちで返らない。待たないことがこの設計の核心。

        値だけを見ても通ってしまう (待った末に諦めても同じ値が出る) ので、経過時間まで
        見る。閾値は op を 30 秒黙らせた設定と明確に切り分けられるところに置く。
        """
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)

        started = time.monotonic()
        result = self.run_script(ROLE, ttl=100, refresh_timeout=1, op_hangs=30)
        elapsed = time.monotonic() - started

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        self.assertLess(elapsed, 15, "タイムアウトが効かず op の応答を待っている")

    def test_TTL_0_なら取り直さない(self):
        self.run_script(ROLE, ttl=0)
        self.set_op_value("rotated-token")
        self.age_cache(ROLE, 10**6)
        calls_before = len(self.op_calls())

        result = self.run_script(ROLE, ttl=0)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        self.assertEqual(len(self.op_calls()), calls_before)

    def test_寿命内なら_op_を呼ばない(self):
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 50)
        calls_before = len(self.op_calls())

        self.run_script(ROLE, ttl=100)
        self.assertEqual(len(self.op_calls()), calls_before)

    def test_時刻を持たない古いキャッシュは取り直して移行する(self):
        """既にキャッシュ済みの項目を作り直させないための後方互換。"""
        self.write_legacy_cache(ROLE, "legacy-token")
        self.set_op_value("rotated-token")

        result = self.run_script(ROLE, ttl=100)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "rotated-token\n")
        self.assertIn(":", self.cache_path(ROLE).read_text(), "新形式へ移っていない")

    def test_時刻を持たない古いキャッシュも_op_が無ければそのまま読める(self):
        self.write_legacy_cache(ROLE, "legacy-token")
        result = self.run_script(ROLE, ttl=100, with_op=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "legacy-token\n")

    def test_許可リストに無い参照は寿命の影響を受けない(self):
        """キャッシュしない参照は毎回 op を読む。TTL が何であれ変わらない。"""
        self.run_script(SSH_REF, ttl=10**6)
        self.run_script(SSH_REF, ttl=10**6)
        self.assertEqual(len(self.op_calls()), 2)
        self.assertEqual(self.cached_entries(), [])

    def test_TTL_が壊れていても既定で動き続ける(self):
        result = self.run_script(ROLE, ttl="いつまでも")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        self.assertIn("SECRET_CACHE_TTL", result.stderr)

    # --- 入れ替えと後始末 ---

    def test_refresh_は_op_から取り直して上書きする(self):
        self.run_script(ROLE)
        self.set_op_value("rotated-token")
        refreshed = self.run_script("--refresh", ROLE)
        self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
        self.assertEqual(refreshed.stdout, "rotated-token\n")
        # 以後はキャッシュも新しい値になっている
        self.assertEqual(self.run_script(ROLE, with_op=False).stdout, "rotated-token\n")

    def test_forget_でキャッシュが消える(self):
        self.run_script(ROLE)
        result = self.run_script("--forget", ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.cached_entries(), [])

    def test_forget_はキャッシュが無くても失敗しない(self):
        result = self.run_script("--forget", ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refresh_はキャッシュが無い状態からでも通る(self):
        result = self.run_script("--refresh", ROLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "gyazo-token-abc\n")
        self.assertEqual(len(self.cached_entries()), 1)

    # --- 誤用と失敗 ---

    def test_op_が失敗したら値を出さず非ゼロで終わる(self):
        result = self.run_script(ROLE, op_fails=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.cached_entries(), [], "失敗した値をキャッシュしている")

    def test_op_参照でない引数は_op_を呼ぶ前に弾く(self):
        result = self.run_script("/etc/passwd")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("op://", result.stderr)
        self.assertEqual(self.op_calls(), [], "検証前に op を呼んでいる")

    def test_引数なしは使い方を出して非ゼロ(self):
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("secret-read", result.stderr)

    def test_知らないオプションは弾く(self):
        result = self.run_script("--nope")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.op_calls(), [])

    def test_参照を2つ渡したら弾く(self):
        result = self.run_script(ROLE, SSH_REF)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.op_calls(), [])

    # --- 状態の確認 ---

    def test_check_は値を出さない(self):
        self.run_script(ROLE)
        calls_before = len(self.op_calls())
        result = self.run_script("--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(ROLE, result.stdout)
        self.assertIn("キャッシュ済み", result.stdout)
        self.assertIn("項目「Gyazo API」", result.stdout, "充てた項目の名前を出していない")
        # ロック中に打っても待たされないよう、--check は op を呼ばない
        self.assertEqual(len(self.op_calls()), calls_before, "--check が op を呼んでいる")
        self.assertNotIn("gyazo-token-abc", result.stdout, "--check が値を漏らしている")

    def test_check_は未キャッシュを見分ける(self):
        result = self.run_script("--check")
        self.assertIn("未キャッシュ", result.stdout)

    def test_check_は鮮度を出すが値は出さない(self):
        self.run_script(ROLE)
        self.age_cache(ROLE, 7200)
        result = self.run_script("--check")
        self.assertIn("2 時間前", result.stdout)
        self.assertNotIn("gyazo-token-abc", result.stdout, "--check が値を漏らしている")

    def test_check_は時刻を持たない古いキャッシュを見分ける(self):
        self.write_legacy_cache(ROLE, "legacy-token")
        result = self.run_script("--check")
        self.assertIn("取得時刻が不明", result.stdout)
        self.assertNotIn("legacy-token", result.stdout, "--check が値を漏らしている")

    def test_check_は許可リストの不正な行を指摘する(self):
        # 役割に移る前の書式 (op:// の参照) は、役割名ではないので不正として指摘する
        self.allowlist.write_text("op://Automation/Gyazo API/credential\n")
        result = self.run_script("--check")
        self.assertIn("不正", result.stdout)

    # --- 温める (#154) ---
    #
    # 新しいマシンで、無人セッションが初回の op read (= 1Password の承認) で止まらないように、
    # 人がいるセットアップ中に許可リストの参照をまとめてキャッシュへ入れておく。

    # --- 線引きを外から動かせないこと ---------------------------------------

    def test_環境変数で許可リストを差し替えられない(self):
        """等級の線引きは、このスクリプトの外から動かせない (issue #214)。

        以前は SECRET_CACHE_ALLOWLIST で許可リストのパスを差し替えられた。1Password が
        解錠されている間に、緩いリストを指して高い等級の参照を読むと、その秘密が
        Keychain に残り続ける — 「承認プロンプトが出ること自体が防御」の秘密が、以後は
        無確認で読める。
        """
        permissive = self.root / "permissive-allowlist"
        permissive.write_text(f"{ROLE}\n{SSH_ROLE}\n")
        # clean_env はこの変数を落とすので、明示して渡す (攻撃する側の再現)
        result = self.run_script(
            SSH_ROLE, extra_env={"SECRET_CACHE_ALLOWLIST": str(permissive)}
        )
        self.assertNotEqual(result.returncode, 0, "許可リストに無い役割を読んでいる")
        self.assertEqual(self.cached_entries(), [], "許可リストに無い役割がキャッシュされた")

    def test_許可リストは本体の隣のものが読まれる(self):
        """symlink 越しに呼ばれても、リンクの置き場ではなく実体の隣を見る。"""
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (self.root / "secret-cache-allowlist").write_text(f"{SSH_ROLE}\n")   # 囮
        link = elsewhere / "secret-read"
        link.symlink_to(self.SCRIPT_UNDER_TEST)
        original, self.SCRIPT_UNDER_TEST = self.SCRIPT_UNDER_TEST, link
        try:
            self.run_script(ROLE)
            self.run_script(SSH_ROLE)
        finally:
            self.SCRIPT_UNDER_TEST = original
        self.assertEqual(len(self.cached_entries()), 1, "実体の隣の許可リストが使われていない")

    # --- 制御端末がある状態 (人が端末から打つ経路) ---------------------------

    def open_pty(self):
        master, self.pty_slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, self.pty_slave)

    def test_端末から打ってもキャッシュへ書ける(self):
        """security は制御端末があると stdin を読まず、端末で待ち続ける (issue #212)。

        Claude の Bash ツールや hook は制御端末を持たないので動いていたが、README が
        案内する `secret-read --warm` と setup の Step 7 は**人が端末から打つ**経路で、
        そこでだけ無音で止まっていた。
        """
        self.open_pty()
        result = self.run_script("--warm", controlling_tty=True)
        self.assertFalse(
            (self.keychain / "PROMPTED_ON_TTY").exists(),
            "security が端末へプロンプトを出す形で呼ばれた (パイプの値は読まれない)",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.run_script(ROLE, with_op=False).stdout.strip(), "gyazo-token-abc")

    def test_端末から打った読み出しでも期限切れを取り直せる(self):
        """素の `secret-read <参照>` も、取り直しのときに同じ書き込みを通る。"""
        self.open_pty()
        self.run_script(ROLE, ttl=100)
        self.age_cache(ROLE, 200)
        self.set_op_value("rotated-token")
        result = self.run_script(ROLE, ttl=100, controlling_tty=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.keychain / "PROMPTED_ON_TTY").exists())
        self.assertEqual(self.run_script(ROLE, with_op=False).stdout.strip(), "rotated-token")

    def test_偽_security_は制御端末があると_stdin_を読まない(self):
        """対照。偽物が本物の挙動を再現していなければ、上の 2 本は何も確かめていない。"""
        self.open_pty()
        env = dict(clean_env(), FAKE_KEYCHAIN=str(self.keychain))
        result = subprocess.run(
            [str(self.bin / "security"), "add-generic-password", "-s", "x", "-U", "-w"],
            input="v\nv\n", env=env, capture_output=True, text=True,
            preexec_fn=self.acquire_controlling_tty,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.keychain / "PROMPTED_ON_TTY").exists())

    def test_warm_は許可リストの未キャッシュを入れて値を出さない(self):
        other = OTHER_ROLE
        self.items.append(credential_item("cosense-id", "Cosense PAT", "pat-xyz", [f"secret-read/{other}"]))
        self.allowlist.write_text(f"{ROLE}\n{other}\n")
        result = self.run_script("--warm")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.fetches()), 2)
        self.assertEqual(len(self.cached_entries()), 2)
        self.assertIn(ROLE, result.stdout)
        self.assertIn(other, result.stdout)
        self.assertNotIn("gyazo-token-abc", result.stdout + result.stderr, "--warm が値を漏らしている")
        # 温めた後は op が無くても読める = 無人セッションが止まらない
        self.assertEqual(self.run_script(ROLE, with_op=False).stdout, "gyazo-token-abc\n")

    def test_warm_はキャッシュ済みなら_op_を呼ばない(self):
        self.run_script(ROLE)
        result = self.run_script("--warm")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.fetches()), 1, "キャッシュ済みでも op を呼んでいる")

    def test_warm_は取れなかった参照を名乗って非ゼロで終わる(self):
        result = self.run_script("--warm", op_fails=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(ROLE, result.stdout + result.stderr)
        self.assertEqual(self.cached_entries(), [], "失敗した値をキャッシュしている")

    def test_warm_は引数を取らない(self):
        result = self.run_script("--warm", ROLE)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.op_calls(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
