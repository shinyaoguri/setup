"""Brewfile の宣言を読むテスト用の小道具 (issue #221)。

本体 (sillicon_mac_setup.zsh) は Brewfile を自分で解釈しない — 読み手は brew bundle だけ。
ここで読むのは「何が宣言されているか」を検査するためで、書式の正しさは
bootstrap_selection_test の `brew bundle list` が本物の brew で見る。
"""

import re

ENTRY = re.compile(r'^(brew|cask|mas)\s+"([^"]+)"', re.M)


def brewfile_entries(path):
    """`(種類, 名前)` の集合。コメント行 (`# cask "x"`) は行頭で弾かれる。"""
    return set(ENTRY.findall(path.read_text()))
