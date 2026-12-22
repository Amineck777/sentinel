"""アプリ全体の DB(sentinel.db)を開く・移行する・会話を読み書きする(仕様 §6 のサブセット)。

会話・観測ログに加えて、記憶・感情・関係性の表もこの1つの DB にある。どの機能からも使う
一番下の層なので、sentinel_core の他のパッケージには依存しない(設計の健康診断 2026-11-30 の M4)。

スキーマは db/migrations.py の MIGRATIONS で版管理する(PRAGMA user_version = 適用済みの版)。
- 版を上げるときは MIGRATIONS の末尾に追加するだけ。既存の項目は書き換えない
- 既存DBに未適用の版があれば、適用前に `sentinel.db.bak-v{旧版}` へ複製する
  (会話は10年残す一次記録なので、移行の失敗で失わない)
- 自分より新しい版のDB(新しいアプリで開いたもの)は開かずに止める
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import sentinel_core.db.migrations as migrations
from sentinel_core.db.values import new_id
from sentinel_core.token_budget import estimate_message_tokens


class SchemaTooNewError(RuntimeError):
    """DBの版がこのアプリより新しい(古いアプリで開くと壊す恐れがある)。"""


def now_iso() -> str:
    """今の時刻(UTC・ISO 8601・秒精度)。DB に入れる時刻はすべてこの形。"""
    # 表示時のローカライズは UI 側の責務
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def copy_db(src: Path, dest: Path) -> None:
    """DB をまるごと写す。元は読むだけで開くので、アプリを起動したままでも安全に使える。

    ファイルのコピーではなく SQLite の複製の仕組みを使う(書きかけの分(WAL)も含めて、
    ある瞬間のそろった中身になる)。計測の道具が、本物の記憶に触らずに試すために使う。
    """
    with (
        closing(sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True)) as a,
        closing(sqlite3.connect(dest)) as b,
    ):
        a.backup(b)


class Store:
    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        # 移行はトランザクションを自分で区切るため autocommit(isolation_level=None)の接続で行う
        with closing(sqlite3.connect(self._path, isolation_level=None)) as c:
            c.execute("PRAGMA journal_mode=WAL")  # 読み書き並行時の安定性
            self._migrate(c)

    def _migrate(self, c: sqlite3.Connection) -> None:
        # 版と移行 SQL は毎回 migrations モジュールから読む(テストで古い版を作るとき、
        # migrations.MIGRATIONS / SCHEMA_VERSION を差し替えれば効くように)
        schema_version = migrations.SCHEMA_VERSION
        current = int(c.execute("PRAGMA user_version").fetchone()[0])
        if current > schema_version:
            raise SchemaTooNewError(
                f"DBの版 {current} はこのアプリ(版 {schema_version})より新しいため開けません: "
                f"{self._path}"
            )
        if current == schema_version:
            return
        has_tables = c.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0
        if has_tables:  # 新規DBは退避不要。版0でも中身があれば(版管理導入前のDB)退避する
            self._backup(c, current)
        for version in range(current + 1, schema_version + 1):
            # 版ごとに1トランザクション。途中で失敗しても、成功した版までは確定する
            c.execute("BEGIN")
            try:
                for stmt in migrations.split_statements(migrations.MIGRATIONS[version - 1]):
                    c.execute(stmt)
                c.execute(f"PRAGMA user_version = {version}")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise

    def _backup(self, c: sqlite3.Connection, version: int) -> None:
        dest_path = self._path.with_name(f"{self._path.name}.bak-v{version}")
        if dest_path.exists():
            return  # 同じ版の退避が既にある(前回の移行が途中で失敗した等)。上書きしない
        with closing(sqlite3.connect(dest_path)) as dest:
            c.backup(dest)

    @property
    def schema_version(self) -> int:
        with closing(self._connect()) as c:
            return int(c.execute("PRAGMA user_version").fetchone()[0])

    @property
    def path(self) -> Path:
        """DB ファイルの場所(長期記憶 memory/longterm/ が同じファイルを開くため)。"""
        return self._path

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._path)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    # --- sessions ---
    def ensure_session(self, session_id: str | None, character_id: str | None) -> str:
        # closing=接続を確実に閉じる / 内側の `c`=トランザクション(commit/rollback)
        with closing(self._connect()) as c, c:
            if session_id:
                row = c.execute("SELECT id FROM sessions WHERE id=?", (session_id,)).fetchone()
                if row:
                    return session_id
            sid = session_id or new_id()
            now = now_iso()
            c.execute(
                "INSERT INTO sessions(id,title,character_id,created_at,updated_at) "
                "VALUES(?,?,?,?,?)",
                (sid, None, character_id, now, now),
            )
            return sid

    def session_owner(self, session_id: str) -> tuple[bool, str | None]:
        """(セッションがあるか, そのセッションのキャラID)。汎用モードのキャラIDは None。"""
        with closing(self._connect()) as c:
            row = c.execute(
                "SELECT character_id FROM sessions WHERE id=?", (session_id,)
            ).fetchone()
        return (False, None) if row is None else (True, row["character_id"])

    def last_message_at(self, character_id: str | None, role: str | None = None) -> datetime | None:
        """そのキャラとの最後の発言の時刻(role を渡せばその話し手だけ)。声かけ(ADR 0124)が使う。"""
        sql = "SELECT MAX(created_at) AS t FROM messages WHERE character_id IS ?"
        params: list[Any] = [character_id]
        if role is not None:
            sql += " AND role=?"
            params.append(role)
        with closing(self._connect()) as c:
            row = c.execute(sql, params).fetchone()
        if row is None or row["t"] is None:
            return None
        return datetime.strptime(row["t"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)

    def resumable_session(self, character_id: str | None, within_hours: float) -> str | None:
        """そのキャラの最新セッションが within_hours 時間以内に話したものなら、その ID。

        アプリを再起動しても、少し前の会話の続きとして扱うため(ADR 0116 の短期記憶)。
        汎用モード(character_id=None)も「汎用モード同士」で続ける。
        """
        if within_hours <= 0:
            return None  # 0 以下なら続けない(毎回新しいセッション)
        with closing(self._connect()) as c:
            # `IS ?` は NULL 同士も一致とみなす(`= ?` だと汎用モードが一致しない)
            row = c.execute(
                "SELECT id, updated_at FROM sessions WHERE archived=0 AND character_id IS ? "
                "ORDER BY updated_at DESC, rowid DESC LIMIT 1",
                (character_id,),
            ).fetchone()
        if row is None:
            return None
        updated = datetime.strptime(row["updated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        if datetime.now(UTC) - updated > timedelta(hours=within_hours):
            return None
        return str(row["id"])

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT * FROM sessions WHERE archived=0 "
                "ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- messages ---
    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model: str | None = None,
        character_id: str | None = None,
        sources: dict[str, Any] | None = None,
    ) -> str:
        """発言を1件追記する。character_id は「どのキャラとの会話か」(汎用モードは None)。

        sources は検索の結果を使って答えた返答の出典(版19。agent/service.py が渡す)。
        """
        mid = new_id()
        with closing(self._connect()) as c, c:
            c.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,model,character_id,"
                "sources) VALUES(?,?,?,?,?,?,?,?)",
                (
                    mid,
                    session_id,
                    role,
                    content,
                    now_iso(),
                    model,
                    character_id,
                    json.dumps(sources, ensure_ascii=False) if sources is not None else None,
                ),
            )
            c.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now_iso(), session_id))
        return mid

    def history(self, session_id: str, limit: int = 40) -> list[dict[str, str]]:
        """LLMへ渡す直近履歴(OpenAI形式)。

        created_at は秒精度で同値になり得るため、挿入順が確定する rowid で並べる。
        """
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT role, content FROM messages "
                "WHERE session_id=? AND role IN ('user','assistant') "
                "ORDER BY rowid DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def recent_history(
        self, session_id: str, max_tokens: int, max_messages: int = 200
    ) -> list[dict[str, str]]:
        """短期記憶: 新しい発言から順に、合計が max_tokens に収まるところまで(OpenAI形式)。"""
        rows = self.recent_history_rows(session_id, max_tokens, max_messages)
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    def recent_history_rows(
        self, session_id: str, max_tokens: int, max_messages: int = 200
    ) -> list[dict[str, str]]:
        """recent_history と同じ範囲を、発言 ID つき({"id","role","content"})で返す。

        ID は「短期記憶にまだ入っている会話から作った出来事」を、長期記憶として
        重ねて入れないために使う(memory/recall.py)。

        発言数ではなくトークン数で切るのは、長い発言が続いても文脈(num_ctx)から
        あふれないようにするため。最新の1発言だけは、長すぎても必ず入れる
        (入れないと、今話しかけられた内容が LLM に届かない)。
        max_messages は、DB から読む件数の上限(極端に短い発言が大量にある場合の歯止め)。
        """
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT id, role, content FROM messages "
                "WHERE session_id=? AND role IN ('user','assistant') "
                "ORDER BY rowid DESC LIMIT ?",
                (session_id, max_messages),
            ).fetchall()
        picked: list[dict[str, str]] = []
        used = 0
        for r in rows:  # 新しい順に見ていく
            cost = estimate_message_tokens(r["content"])
            if picked and used + cost > max_tokens:
                break
            picked.append({"id": r["id"], "role": r["role"], "content": r["content"]})
            used += cost
        return list(reversed(picked))  # LLM には古い順で渡す

    # --- turn_logs(自己観測ログ) ---
    def add_turn_log(
        self,
        *,
        session_id: str,
        message_id: str | None,
        character_id: str | None,
        model: str | None,
        persona_hash: str | None,
        prompt_version: str,
        recalled_ids: list[str],
        started_at: str,
        first_token_ms: int | None,
        total_ms: int,
        prompt_tokens_est: int,
        prompt_tokens: int | None,
        completion_tokens: int | None,
        error: str | None,
        query_message_id: str | None = None,
        traces: Sequence[dict[str, Any]] = (),
        affect: dict[str, Any] | None = None,
        search_ms: int | None = None,
        timings: dict[str, Any] | None = None,
    ) -> str:
        """返答1回分の観測を記録する(項目の意味は版4の turn_logs と版10の recall_traces)。

        traces は思い出した記憶ごとの「なぜ入れたか」(memory/recall.py の RecallResult.trace)。
        affect はそのターンの体と気持ちの要約(版15。emotion/engine/views.py の inner_state)。
        search_ms はそのターンの検索にかかった時間(版19。検索しなければ None)。
        timings は段階ごとの時間(版21。turn_timing.TurnTimer.as_dict)。
        """
        lid = new_id()
        with closing(self._connect()) as c, c:
            c.execute(
                "INSERT INTO turn_logs(id,session_id,message_id,character_id,model,persona_hash,"
                "prompt_version,recalled_ids,started_at,first_token_ms,total_ms,"
                "prompt_tokens_est,prompt_tokens,completion_tokens,error,query_message_id,affect,"
                "search_ms,timings) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    lid,
                    session_id,
                    message_id,
                    character_id,
                    model,
                    persona_hash,
                    prompt_version,
                    json.dumps(recalled_ids),
                    started_at,
                    first_token_ms,
                    total_ms,
                    prompt_tokens_est,
                    prompt_tokens,
                    completion_tokens,
                    error,
                    query_message_id,
                    json.dumps(affect, ensure_ascii=False) if affect is not None else None,
                    search_ms,
                    json.dumps(timings, ensure_ascii=False) if timings is not None else None,
                ),
            )
            for pos, t in enumerate(traces):
                c.execute(
                    "INSERT INTO recall_traces(turn_id,position,item_type,item_id,slot,score,"
                    "seed_id,via_id,edge_type,edge_ids) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        lid,
                        pos,
                        t["item_type"],
                        t["item_id"],
                        t["slot"],
                        t.get("score"),
                        t.get("seed_id"),
                        t.get("via_id"),
                        t.get("edge_type"),
                        json.dumps(list(t.get("edge_ids") or [])),
                    ),
                )
        return lid

    def add_tool_call(
        self,
        *,
        session_id: str | None,
        message_id: str | None,
        tool_id: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
        risk: str,
        status: str,
        error: str | None,
        tainted: bool,
        started_at: str,
        duration_ms: int,
        approval_id: str | None = None,
    ) -> str:
        """ツールの実行1回を記録する(版18の tool_calls。tools/registry.py が呼ぶ)。

        approval_id は承認を経た実行のとき、その承認の id(版22)。
        """
        cid = new_id()
        with closing(self._connect()) as c, c:
            c.execute(
                "INSERT INTO tool_calls(id,session_id,message_id,tool_id,arguments,result,risk,"
                "status,error,tainted,started_at,duration_ms,approval_id)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    cid,
                    session_id,
                    message_id,
                    tool_id,
                    json.dumps(arguments, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    risk,
                    status,
                    error,
                    1 if tainted else 0,
                    started_at,
                    duration_ms,
                    approval_id,
                ),
            )
        return cid

    def add_approval(
        self,
        *,
        approval_id: str,
        session_id: str | None,
        message_id: str | None,
        tool_id: str,
        risk: str,
        args_hash: str,
        summary: str,
        tainted: bool,
        requested_at: str,
        decided_at: str,
        decision: str,
        via: str,
    ) -> None:
        """承認1件の結末を足す(版22の approvals。tools/approval.py が呼ぶ)。書き換えはしない。"""
        with closing(self._connect()) as c, c:
            c.execute(
                "INSERT INTO approvals(id,session_id,message_id,tool_id,risk,args_hash,summary,"
                "tainted,requested_at,decided_at,decision,via) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    approval_id,
                    session_id,
                    message_id,
                    tool_id,
                    risk,
                    args_hash,
                    summary,
                    1 if tainted else 0,
                    requested_at,
                    decided_at,
                    decision,
                    via,
                ),
            )

    def recent_approvals(self, limit: int = 50) -> list[dict[str, Any]]:
        """最近の承認(新しい順)。歯車の「道具」の記録と、確認用。"""
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT * FROM approvals ORDER BY requested_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = [dict(r) for r in rows]
        for r in out:
            r["tainted"] = bool(r["tainted"])
        return out

    def recent_tool_calls(self, limit: int = 30) -> list[dict[str, Any]]:
        """最近の道具の実行(新しい順)。歯車の「道具」の記録に出す。引数と結果は JSON を読む。"""
        with closing(self._connect()) as c:
            rows = [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM tool_calls ORDER BY started_at DESC, rowid DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]
        for r in rows:
            r["arguments"] = json.loads(r["arguments"] or "{}")
            r["result"] = json.loads(r["result"] or "{}")
            r["tainted"] = bool(r["tainted"])
        return rows

    def search_counts_since(self, since: str) -> dict[str, dict[str, int]]:
        """since(UTC の ISO 時刻)からの検索の回数を、エンジンごと・結果ごとに数える。

        {"tavily": {"ok": 12, "error": 1}, "ddgs": {"ok": 30}} の形。
        エンジンは tool_calls.result の "engine"(検索ツールが記録する)。歯車の「調べもの」で、
        Tavily の無料枠(月 1,000 回)を超えないように見るためのもの。
        """
        counts: dict[str, dict[str, int]] = {}
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT result, status FROM tool_calls WHERE tool_id='web.search_web'"
                " AND started_at >= ?",
                (since,),
            ).fetchall()
        for row in rows:
            try:
                engine = str(json.loads(row["result"] or "{}").get("engine") or "不明")
            except ValueError:
                engine = "不明"
            by_status = counts.setdefault(engine, {})
            by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        return counts

    def tool_calls(
        self, *, session_id: str | None = None, message_id: str | None = None
    ) -> list[dict[str, Any]]:
        """ツールの実行の記録(古い順)。セッションか発言で絞る。引数と結果は JSON を読んで返す。"""
        where, params = [], []
        if session_id is not None:
            where.append("session_id=?")
            params.append(session_id)
        if message_id is not None:
            where.append("message_id=?")
            params.append(message_id)
        sql = "SELECT * FROM tool_calls"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY started_at, rowid"
        with closing(self._connect()) as c:
            rows = [dict(r) for r in c.execute(sql, params).fetchall()]
        for r in rows:
            r["arguments"] = json.loads(r["arguments"] or "{}")
            r["result"] = json.loads(r["result"] or "{}")
            r["tainted"] = bool(r["tainted"])
        return rows

    def turn_logs(self, session_id: str) -> list[dict[str, Any]]:
        """セッションの観測ログ(古い順)。評価や確認用。"""
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT * FROM turn_logs WHERE session_id=? ORDER BY rowid", (session_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def set_turn_timings(self, turn_id: str, timings: dict[str, Any]) -> None:
        """観測ログの段階ごとの時間を書き直す(声の時間は、読み上げが終わってから足すため)。"""
        with closing(self._connect()) as c, c:
            c.execute(
                "UPDATE turn_logs SET timings=? WHERE id=?",
                (json.dumps(timings, ensure_ascii=False), turn_id),
            )

    def recent_timings(self, limit: int = 50) -> list[dict[str, Any]]:
        """段階ごとの時間がある観測ログ(新しい順)。scripts/bench_chat.py の集計で使う。"""
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT id, started_at, model, total_ms, first_token_ms, search_ms, "
                "prompt_tokens, completion_tokens, error, timings FROM turn_logs "
                "WHERE timings IS NOT NULL ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["timings"] = json.loads(d["timings"])
            out.append(d)
        return out

    def error_turns(self, limit: int = 100) -> list[dict[str, Any]]:
        """エラーになった返答の観測ログ(新しい順)。記憶の窓の「不具合の記録」で見せる。

        アプリの不具合は記憶にしない(マスターの決定 2026-11-29)ので、記憶とは別にここで見る。
        """
        with closing(self._connect()) as c:
            rows = c.execute(
                "SELECT id, session_id, character_id, model, started_at, total_ms, error "
                "FROM turn_logs WHERE error IS NOT NULL ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- kv(アプリの状態) ---
    def get_state(self, key: str) -> str | None:
        with closing(self._connect()) as c:
            row = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_state(self, key: str, value: str) -> None:
        with closing(self._connect()) as c, c:
            c.execute(
                "INSERT INTO kv(key,value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value, updated_at=excluded.updated_at",
                (key, value, now_iso()),
            )
