"""振り分け役に見せる道具を、話に出たアプリの分だけにしぼる(ADR 0133)。

gemma4:e4b は、並んだ道具が多いほど選び間違える。つなぐアプリ(カレンダー・音楽など)が増えても
一度に見せる数を増やさないため、発言の言葉でアプリを決めてから振り分け役に渡す。
ここでは LLM を使わない(問い合わせを増やすと、そのぶん返事が遅くなるため)。

しぼり方(narrow):
1. 最後の発言にアプリの言葉(「予定」「曲」など)があれば、そのアプリの道具だけ。
   「メモ」「タイマー」など手元の道具のはっきりした言葉もあれば、その道具も足す
2. アプリの言葉が無く、手元の道具のはっきりした言葉があれば、手元の道具だけ(今までと同じ)
3. どちらも無い短い返事(「15時で」など)は、少し前の発言の話の続きとみなす
4. 何も手がかりが無ければ、手元の道具だけ(今までと同じ)
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from sentinel_core.tools.base import ToolSpec

# つなぐアプリの言葉。キーは道具の id の頭(「calendar.list_events」の calendar)。
# 拾いすぎても振り分け役が none と答えるだけだが、1〜2 秒遅くなるので、広げすぎない
APP_WORDS: dict[str, re.Pattern[str]] = {
    "calendar": re.compile(
        r"予定|カレンダー|スケジュール|会議|ミーティング|打ち合わせ|打合せ|アポ(?!ロ|カ|ス)"
        r"|いつだっけ|いつだった|何日だっけ|何日だった"
    ),
    "music": re.compile(
        # 「曲がる」「曲げる」「曲線」は音楽ではない(「曲が聞きたい」は拾う)
        r"音楽|ミュージック|BGM|プレイリスト|一時停止|再生|スキップ|曲(?!が[らりるれろっ]|げ|線)"
        r"|歌(?=を?(止|とめ|流|飛ば|変え)|(って|は)?(何|なに|誰|だれ))",
        re.IGNORECASE,
    ),
}

# 手元の道具のはっきりした言葉。アプリの言葉と一緒に出たときに、どの道具を足すかを決める。
# 「消して」「追加して」のような動きだけの言葉は入れない(「予定を消して」でファイルの道具を
# 見せると、ゴミ箱へ送る道具を選んでしまうため)
LOCAL_WORDS: dict[str, re.Pattern[str]] = {
    "files": re.compile(
        r"ファイル|フォルダ|メモ(?!リ)|ノート|ドキュメント|議事録|資料|書類|原稿|レポート|ゴミ箱"
        r"|\.(md|txt|pdf|csv|docx?)\b",
        re.IGNORECASE,
    ),
    "apps": re.compile(r"アプリ|起動|立ち上げ|ブラウザ|ページ|サイト|開いて|ひらいて|https?://"),
    "system": re.compile(
        r"タイマー|アラーム|リマインド|分後|時間後|秒後|起こして|知らせて|何時[??]|今何時"
        r"|時(半)?に(教えて|呼んで|声)|バッテリー|電池|CPU|メモリ"
    ),
}

# 話の続きを探すとき、何個前のマスターの発言まで見るか
LOOK_BACK = 3


def _group(spec: ToolSpec) -> str:
    return spec.id.split(".", 1)[0]


class ToolGroups:
    """アプリの言葉と、config で足した言葉(tools.app_words)をまとめて持つ。"""

    def __init__(self, extra_words: Mapping[str, Sequence[str]] | None = None) -> None:
        self._extra = {k: [w for w in v if w] for k, v in (extra_words or {}).items()}

    def apps_in(self, text: str, specs: Sequence[ToolSpec]) -> set[str]:
        """発言に出てきたアプリ。道具がつながっていない(歯車でオフの)アプリは数えない。"""
        here = {_group(s) for s in specs}
        return {
            app
            for app, words in APP_WORDS.items()
            if app in here
            and (words.search(text) or any(w in text for w in self._extra.get(app, ())))
        }

    def narrow(self, specs: Sequence[ToolSpec], user_texts: Sequence[str]) -> list[ToolSpec]:
        """振り分け役に見せる道具を返す。user_texts はマスターの発言(古い順。最後が今の発言)。"""
        local_only = [s for s in specs if _group(s) not in APP_WORDS]
        # 今の発言から順にさかのぼり、最初に手がかりが見つかった発言で決める
        for text in list(reversed(user_texts))[:LOOK_BACK]:
            apps = self.apps_in(text, specs)
            local = {name for name, words in LOCAL_WORDS.items() if words.search(text)}
            if apps:
                wanted = apps | local
                return [s for s in specs if _group(s) in wanted]
            if local:
                return local_only
        return local_only
