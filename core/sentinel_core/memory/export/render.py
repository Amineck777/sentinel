"""DB の記憶を、書き出すファイルの中身にする。DB は読むだけ。

書き出すもの: 使っている事実・出来事・人やもの、しまった記憶、話題のまとまり。
書き出さないもの: 忘れた記憶(完全に削除した記憶は DB にもう無い)。古い版は別のファイルに
せず、今の版の「以前は」に入れる。
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from sentinel_core.memory.export.names import safe_name
from sentinel_core.memory.graph.base import _ENTITY_IN, connect
from sentinel_core.memory.graph.dates import local_day
from sentinel_core.memory.graph.views import _versions

# キー → そのファイルの名前(拡張子なし)。書き出さない記憶なら None
StemOf = Callable[[str], str | None]

README_KEY = "readme"
ARCHIVE_FOLDER = "しまった記憶"

# 画面(app の memoryApi.ts)と同じ言い方
_CATEGORY = {
    "profile": "プロフィール",
    "preference": "好み",
    "plan": "予定",
    "promise": "約束",
    "work": "仕事・学業",
    "health": "体調",
    "relationship": "人間関係",
    "habit": "習慣",
}
_ENTITY_KIND = {
    "person": "人物",
    "org": "組織",
    "place": "場所",
    "concept": "概念",
    "goal": "目標",
}
_ORIGIN = {
    "stated": "本人が言った",
    "extracted": "会話から",
    "inferred": "推測",
    "confirmed": "確認済み",
}
# 出来事の種類(episodes.kind)
_EPISODE_KIND = {"milestone": "節目の出来事", "reflection": "夜の振り返り"}
# 関係の言い方。(このファイル → 相手, 相手 → このファイル)。読む向きで言い方が変わるため2つ持つ
_RELATION = {
    "mentions": ("触れている", "この話が出た記憶"),
    "similar_to": ("意味が近い", "意味が近い"),
    "precedes": ("次の出来事", "前の出来事"),
    "causes": ("これがきっかけで", "きっかけ"),
    "part_of": ("所属", "含むもの"),
    "develops_into": ("発展した先", "もとになったこと"),
    "depends_on": ("前提", "これを前提にしていること"),
    "related_to": ("関連", "関連"),
}

_README = """# {name}の記憶

このフォルダは、SENTINEL が記憶を書き出したものです(1件1ファイル)。
読み返し・控え・持ち運びのためのもので、記憶の本体はアプリの中にあります。

- **ここのファイルを直しても、記憶は変わりません。** 直すときは記憶の窓を使ってください
- 直したファイルは、次に書き出しても上書きしません。書き出したままの中身に戻したいときは、
  そのファイルを消してから、もう一度書き出してください
- 忘れた記憶のファイルは、次の書き出しで消えます(直してあるファイルは残ります)
- 自分で作ったファイルを置いても、触りません
- `.sentinel-export.json` は、どのファイルを書き出したかの控えです。消さないでください

| フォルダ | 中身 |
|---|---|
| 事実 | 好み・予定・約束など |
| 出来事 | 会話や夜の振り返りの要約(キャラ、年月ごと) |
| 人・もの | 話に出てきた人・組織・場所・概念・目標 |
| 話題 | 近い記憶のまとまり |
| しまった記憶 | ふだんは使わない、しまってある記憶 |
"""


@dataclass
class Doc:
    """書き出す1ファイル。名前の重なりを片付けるまでは、中身の [[リンク]] を決められない。"""

    key: str  # 記憶の id(話題は "topic:<id>"、説明は "readme")
    folder: str  # 書き出し先からの相対フォルダ("/" 区切り。空ならすぐ下)
    stem: str  # つけたいファイル名(拡張子なし)
    label: str  # 名前が重なったときに付ける種類の名前
    meta: dict[str, Any]
    body: str
    # 関係(言い方, 相手の id)。相手を書き出さないときは載せない
    links: list[tuple[str, str]] = field(default_factory=list)
    links_title: str = "関係"
    past: list[str] = field(default_factory=list)

    def text(self, stem_of: StemOf) -> str:
        out = []
        if self.meta:
            # 日付は YAML の日付として、日本語はそのままの字で書く
            head = yaml.safe_dump(self.meta, allow_unicode=True, sort_keys=False, width=1000)
            out.append(f"---\n{head}---\n")
        out.append(self.body.strip() + "\n")
        rows = []
        for relation, key in self.links:
            stem = stem_of(key)
            if stem is not None:
                rows.append(f"- {relation}: [[{stem}]]" if relation else f"- [[{stem}]]")
        # 同じ相手・同じ関係の線が2本あることがあるので、重なりは1つにする
        rows = list(dict.fromkeys(rows))
        if rows:
            out.append(f"## {self.links_title}\n\n" + "\n".join(rows) + "\n")
        if self.past:
            out.append("## 以前は\n\n" + "\n".join(self.past) + "\n")
        return "\n".join(out)


def _day(stamp: str | None) -> date | None:
    return date.fromisoformat(local_day(stamp)) if stamp else None


def _when(value: str | None) -> str | date | None:
    """「いつから」。分かる細かさ(年だけ・年月)のまま書く。日まで分かれば日付にする。"""
    if not value:
        return None
    if "T" in value:
        return _day(value)
    try:
        return date.fromisoformat(value) if len(value) == 10 else value
    except ValueError:  # ありえない日付が1件あっても、書き出し全体は止めない
        return value


def _past_line(v: dict[str, Any]) -> str:
    """「以前は」の1行。間違いだった版は、その時は正しかったと読めないように印を付ける。"""
    start, end = _when(v["valid_from"]), _when(v["valid_to"])
    notes = [f"{start or ''}〜{end or ''}"] if start or end else []
    if v["ended"] == "corrected":
        notes.append("訂正前")
    return f"- {v['content']}" + (f"({'・'.join(notes)})" if notes else "")


def _meta(**kw: Any) -> dict[str, Any]:
    return {k: v for k, v in kw.items() if v is not None and v != []}


def collect(db_path: Path, names: Mapping[str, str], active_name: str) -> list[Doc]:
    """書き出すファイルの一覧。名前の重なりは前にあるものが勝つので、並びをいつも同じにする。

    リンクで名前を目にすることが多い「人・もの」「話題」を先に置く。
    names はキャラの id → 表示名。
    """
    with connect(db_path) as c:
        # 読んでいる途中で記憶が変わっても食い違わないよう、1つの時点の中身を見る
        c.execute("BEGIN")
        links = _links(c)
        docs = [
            Doc(README_KEY, "", "README", "説明", {}, _README.format(name=active_name)),
            *_entities(c, links),
            *_topics(c),
            *_facts(c, links, names, active_name),
            *_episodes(c, links, names),
        ]
    return docs


def _links(c: sqlite3.Connection) -> dict[str, list[tuple[str, str]]]:
    """記憶の id → 関係の一覧。却下・削除した線と、版の置き換え(「以前は」に書く)は除く。"""
    out: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in c.execute(
        "SELECT src, dst, type, origin FROM mem_edges "
        "WHERE status='active' AND type<>'supersedes' ORDER BY type, created_at, id"
    ):
        there, back = _RELATION.get(r["type"], ("関連", "関連"))
        guess = "(推測)" if r["origin"] == "inferred" else ""
        out[r["src"]].append((there + guess, r["dst"]))
        out[r["dst"]].append((back + guess, r["src"]))
    return out


def _entities(c: sqlite3.Connection, links: dict[str, list[tuple[str, str]]]) -> list[Doc]:
    aliases: dict[str, list[str]] = defaultdict(list)
    for r in c.execute("SELECT node_id, alias FROM mem_aliases ORDER BY alias"):
        aliases[r["node_id"]].append(r["alias"])
    return [
        Doc(
            r["id"],
            "人・もの",
            safe_name(r["label"]),
            _ENTITY_KIND.get(r["kind"], "もの"),
            _meta(
                id=r["id"],
                種類=_ENTITY_KIND.get(r["kind"], r["kind"]),
                別名=aliases[r["id"]],
                確かさ=_ORIGIN.get(r["origin"]),
                重要度=round(r["importance"], 2),
                作った日=_day(r["created_at"]),
                直した日=_day(r["updated_at"]),
            ),
            f"# {r['label']}",
            links[r["id"]],
        )
        for r in c.execute(
            f"SELECT * FROM mem_nodes WHERE kind IN ({_ENTITY_IN}) AND status='active' "
            "ORDER BY created_at, id"
        )
    ]


def _topics(c: sqlite3.Connection) -> list[Doc]:
    members: dict[str, list[tuple[str, str]]] = defaultdict(list)
    # 忘れた・しまった記憶だけになった話題は、中身が無いので書き出さない
    for r in c.execute(
        "SELECT m.topic_id, m.node_id FROM mem_topic_members m "
        "JOIN mem_nodes n ON n.id=m.node_id WHERE n.status='active' ORDER BY m.rank, m.node_id"
    ):
        members[r["topic_id"]].append(("", r["node_id"]))
    return [
        Doc(
            f"topic:{r['id']}",
            "話題",
            safe_name(r["label"]),
            "話題",
            _meta(id=f"topic:{r['id']}", 種類="話題", 件数=len(members[r["id"]])),
            f"# {r['label']}",
            members[r["id"]],
            links_title="この話題の記憶",
        )
        for r in c.execute("SELECT id, label FROM mem_topics ORDER BY created_at, id")
        if members[r["id"]]
    ]


def _facts(
    c: sqlite3.Connection,
    links: dict[str, list[tuple[str, str]]],
    names: Mapping[str, str],
    active_name: str,
) -> list[Doc]:
    # 前の版がある事実だけ、版のつながりをたどる(全部たどると件数の分だけ時間がかかる)
    replaced = {
        r[0] for r in c.execute("SELECT superseded_by FROM facts WHERE superseded_by IS NOT NULL")
    }
    docs = []
    for r in c.execute(
        "SELECT f.*, n.origin FROM facts f LEFT JOIN mem_nodes n ON n.id=f.id "
        "WHERE f.status='active' ORDER BY f.created_at, f.id"
    ).fetchall():
        versions = _versions(c, r["id"]) if r["id"] in replaced else []
        # 新しい順に並べる。忘れた版は書き出さない
        past = [_past_line(v) for v in reversed(versions) if v["status"] == "superseded"]
        # だれのことか: マスターのこと / キャラ自身のこと
        about = (
            "マスター"
            if r["subject"] != "self"
            else names.get(r["source_character_id"] or "", active_name)
        )
        docs.append(
            Doc(
                r["id"],
                ARCHIVE_FOLDER if r["archived_at"] else "事実",
                safe_name(r["content"]),
                "事実",
                _meta(
                    id=r["id"],
                    種類="事実",
                    分類=_CATEGORY.get(r["category"], "その他"),
                    だれのこと=about,
                    いつも覚えておく=True if r["pinned"] else None,
                    確かさ=_ORIGIN.get(r["origin"] or ""),
                    確信度=round(r["confidence"], 2),
                    重要度=round(r["importance"], 2),
                    いつから=_when(r["valid_from"]),
                    いつまで=_when(r["valid_to"] or r["expires_at"]),
                    作った日=_day(r["created_at"]),
                    直した日=_day(r["updated_at"]),
                    しまった日=_day(r["archived_at"]),
                ),
                r["content"],
                links[r["id"]],
                past=past,
            )
        )
    return docs


def _episodes(
    c: sqlite3.Connection, links: dict[str, list[tuple[str, str]]], names: Mapping[str, str]
) -> list[Doc]:
    docs = []
    for r in c.execute(
        "SELECT e.*, n.origin FROM episodes e LEFT JOIN mem_nodes n ON n.id=e.id "
        "WHERE e.status='active' ORDER BY e.ended_at, e.id"
    ):
        day = local_day(r["ended_at"])
        who = names.get(r["character_id"] or "", r["character_id"] or "キャラなし")
        docs.append(
            Doc(
                r["id"],
                ARCHIVE_FOLDER if r["archived_at"] else f"出来事/{safe_name(who)}/{day[:7]}",
                safe_name(f"{day} {r['summary']}"),
                "出来事",
                _meta(
                    id=r["id"],
                    種類=_EPISODE_KIND.get(r["kind"], "出来事"),
                    キャラ=who,
                    日付=_day(r["ended_at"]),
                    確かさ=_ORIGIN.get(r["origin"] or ""),
                    重要度=round(r["importance"], 2),
                    作った日=_day(r["created_at"]),
                    しまった日=_day(r["archived_at"]),
                ),
                r["summary"],
                links[r["id"]],
            )
        )
    return docs
