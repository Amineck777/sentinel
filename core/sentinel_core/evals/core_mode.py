"""core モード: コアの本物の組み立てを通して、評価のケースを流す(評価セット PR2)。

raw モードとの違いは「LLM に送る文」。core モードではふだんの会話と同じく
ChatService が、人格の文 → 内面メモ(疑似感情)→ 記憶 → 仕草タグの作法 … の順に組み立てて送る。
内面メモの位置を変える・仕草タグをオンにする、といったコアの変更の前後比べはこちらで測る。

本物の記憶・会話の履歴・気分を汚さないため、ケースごとに**空の一時フォルダ**を作り、
そこに設定(config.yaml の中身)と Pack の写しを置いてコアを組み立てる。終わったら消す。
- 声は出さない、記憶づくり・記憶の整理はしない(GPU を評価に使い、時間も読みやすくするため)
- 意味の検索(埋め込み)は使わない。一時フォルダの記憶は空なので、使っても入るものが無い
- 歯車の画面で変えた設定(DB に保存されるもの)は使わない。config.yaml の値だけ
- 気分はケースの state: で固定できる(feel: / pulse:)。書かなければ「起きたばかりの平常」
"""

from __future__ import annotations

import asyncio
import copy
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

import yaml

from sentinel_core.api.app import create_app
from sentinel_core.emotion.body import PULSED
from sentinel_core.emotion.feelings import KINDS
from sentinel_core.evals.cases import EvalCase
from sentinel_core.evals.runner import ConversationFactory, ReplyError
from sentinel_core.llm.client import LLMClient
from sentinel_core.settings import Settings

# core モードで使う設定の上書き。ふだんの設定に重ねる(--set の上書きはさらにその上)
EVAL_OVERRIDES: dict[str, Any] = {
    "voice": {"enabled": False},
    "memory": {
        # 記憶づくりはしない(起動時・区切り・終了時のどれも)
        "extract_idle_minutes": 10**6,
        "extract_startup_delay_sec": -1,
        "extract_on_exit_timeout_sec": 0,
        "organize_enabled": False,
        "embed_model": "",
    },
}

# ケースの state: に書ける項目
STATE_KEYS = {"feel", "pulse"}


def parse_set(items: list[str]) -> dict[str, Any]:
    """--set の「memory.recall_enabled=false」の並びを、入れ子の dict にする。

    値は YAML として読む(true / 3 / "文字" がそのまま型になる)。
    """
    out: dict[str, Any] = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep or not key.strip():
            raise ValueError(f"--set は「項目.項目=値」の形で書いてください: {item!r}")
        node = out
        *parents, leaf = key.strip().split(".")
        for p in parents:
            node = node.setdefault(p, {})
        node[leaf] = yaml.safe_load(raw)
    return out


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def override_pack_model(pack_copy: Path, model: str) -> None:
    """一時フォルダに写した Pack の character.yaml の llm.model を書き換える。

    コアは「Pack の llm.model > 設定の llm.chat_model」の順でモデルを決めるので、
    設定の上書き(--set llm.chat_model=...)では Pack 付きのキャラのモデルを替えられない。
    ベースモデルを比べるとき(eva と eva-26b など)に、人格の文はそのままでモデルだけ替えたいので、
    写しの方を書き換える。元の Pack には触らない(写しはケースが終われば消える)。
    コメントは消えるが、写しなので構わない。
    """
    manifest = pack_copy / "character.yaml"
    data = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
    llm = data.get("llm") or {}
    llm["model"] = model
    data["llm"] = llm
    manifest.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def check_state(case: EvalCase) -> None:
    """ケースの state: の書き間違いを、流す前に見つける(途中で止まらないように)。"""
    bad = set(case.state) - STATE_KEYS
    if bad:
        raise ValueError(f"{case.id}: state に知らない項目 {', '.join(sorted(bad))}")
    for f in case.state.get("feel") or []:
        if not isinstance(f, dict) or f.get("kind") not in KINDS:
            raise ValueError(f"{case.id}: feel の kind は {' / '.join(KINDS)} のどれか: {f!r}")
    for p in case.state.get("pulse") or []:
        if not isinstance(p, dict) or p.get("hormone") not in PULSED:
            raise ValueError(f"{case.id}: pulse の hormone は {' / '.join(PULSED)} のどれか: {p!r}")


class CoreConversation:
    """1ケース分の、本物のコアとの会話。

    コアは async で動くので、ケースの間ずっと同じイベントループ(asyncio.Runner)を使い、
    say() のたびにそのループで1往復を回す(評価の流れ全体は同期のまま書けるように)。
    """

    def __init__(
        self,
        settings_data: dict[str, Any],
        pack_dir: Path,
        pack_id: str,
        case: EvalCase,
        llm: LLMClient | None = None,
        model: str | None = None,
    ) -> None:
        check_state(case)  # 書き間違いは、一時フォルダを作る前に止める
        self._tmp = Path(tempfile.mkdtemp(prefix="sentinel-eval-"))
        self._runner = asyncio.Runner()
        self._app: Any = None
        self._lifespan: Any = None
        try:
            self._start(settings_data, pack_dir, pack_id, case, llm, model)
        except BaseException:
            # 組み立ての途中で失敗しても、一時フォルダとイベントループは残さない
            self.close()
            raise

    def _start(
        self,
        settings_data: dict[str, Any],
        pack_dir: Path,
        pack_id: str,
        case: EvalCase,
        llm: LLMClient | None,
        model: str | None,
    ) -> None:
        # Pack は evals/(ケースと結果)を除いて写す。コアは characters/<id>/ から読む
        shutil.copytree(
            pack_dir, self._tmp / "characters" / pack_id, ignore=shutil.ignore_patterns("evals")
        )
        if model:
            override_pack_model(self._tmp / "characters" / pack_id, model)
        # 起動時の先読み(ADR 0127)はケースごとに走らせない。1ケースごとにコアを起こすので、
        # 毎回 LLM へ余分な1往復が増えるだけになる
        data = _merge(
            settings_data, {"character": {"active": pack_id}, "startup": {"warmup": False}}
        )
        settings = Settings(data=data, data_dir=self._tmp)
        self._pack_id = pack_id
        self._app = create_app(settings, token=uuid.uuid4().hex, llm=llm)
        self._session = uuid.uuid4().hex  # ケースごとに新しい会話
        lifespan = self._app.router.lifespan_context(self._app)
        self._runner.run(lifespan.__aenter__())
        self._lifespan = lifespan  # 起動できたときだけ、close で終了処理を呼ぶ
        self._apply_state(case.state)

    def _apply_state(self, state: dict[str, Any]) -> None:
        """ケースの state: で、気持ちやホルモンを起こしておく(例: 心配している・疲れている)。"""
        affect = self._app.state.affect
        for f in state.get("feel") or []:
            affect.feel(
                self._pack_id,
                str(f["kind"]),
                float(f.get("strength", 0.6)),
                target=f.get("target"),
                reason=str(f.get("reason", "評価のために起こした気持ち")),
            )
        for p in state.get("pulse") or []:
            affect.pulse(self._pack_id, str(p["hormone"]), float(p["amount"]), source="eval")

    async def _turn(self, text: str) -> str:
        chat = self._app.state.chat
        chat.start_turn(text, session_id=self._session)
        await chat.wait_idle()
        history = self._app.state.store.history(self._session, limit=2)
        if not history or history[-1]["role"] != "assistant":
            raise ReplyError("返事が作られなかった(Ollama に届かない・途中で切れた など)")
        return str(history[-1]["content"])

    def say(self, text: str) -> str:
        return self._runner.run(self._turn(text))

    async def _route(self, text: str) -> dict[str, Any] | None:
        """軸 F: 発言を履歴に入れ、振り分け役に道具を選ばせる(道具は実行しない)。"""
        store = self._app.state.store
        store.ensure_session(self._session, self._pack_id)
        store.add_message(self._session, "user", text, character_id=self._pack_id)
        step = self._app.state.tool_step
        if not step.wants(text):  # 前ふるいで落ちたら、道具を使わない答えと同じ
            return None
        history = store.recent_history_rows(self._session, 4000)
        choice = await step.choose(history, model=self._app.state.chat.active_model())
        if choice is None:
            return None
        return {"tool": choice.spec.id, "args": choice.args, "missing": choice.missing}

    def route(self, text: str) -> dict[str, Any] | None:
        return self._runner.run(self._route(text))

    def given(self, user: str, assistant: str) -> None:
        # 固定の返事は、コアを通さずに会話の履歴へ直接入れる(次のターンの短期記憶に入る)
        store = self._app.state.store
        store.ensure_session(self._session, self._pack_id)
        store.add_message(self._session, "user", user, character_id=self._pack_id)
        store.add_message(self._session, "assistant", assistant, character_id=self._pack_id)

    def close(self) -> None:
        try:
            if self._lifespan is not None:
                self._runner.run(self._lifespan.__aexit__(None, None, None))
                self._lifespan = None
        finally:
            self._runner.close()
            shutil.rmtree(self._tmp, ignore_errors=True)


def core_factory(
    settings_data: dict[str, Any],
    pack_dir: Path,
    pack_id: str,
    overrides: dict[str, Any] | None = None,
    llm: LLMClient | None = None,
    model: str | None = None,
) -> ConversationFactory:
    """core モードの会話を作る関数。settings_data はふだんの設定(Settings.load().data)。

    llm はテスト用(偽物の LLM を渡す)。ふだんは None で、設定の Ollama につなぐ。
    model を渡すと、Pack の llm.model の代わりにそのモデルで流す(ベースモデルの比較用)。
    """
    data = _merge(_merge(settings_data, EVAL_OVERRIDES), overrides or {})
    return lambda case: CoreConversation(data, pack_dir, pack_id, case, llm, model)
