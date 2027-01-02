"""設定ロード(仕様 §8)。

既定値は下の DEFAULTS が唯一の正(sidecar 単体で動くよう、外部ファイルに頼らない)。
ユーザー差分 {APP_DATA}/sentinel/config.yaml をこれにマージする。
config/config.default.yaml は既定値を人が読むための写しで、テストで DEFAULTS と一致を検査する。
不正・欠損は起動失敗にせず既定値へフォールバック(配布後サポアビリティ)。
パス解決は platformdirs 準拠(仕様 §5.5: OS依存の隔離)。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from platformdirs import user_config_dir, user_data_dir

APP_NAME = "sentinel"


def _default_data_dir() -> Path:
    # SENTINEL_DATA_DIR はテスト・スモークCI用の隔離手段(実データを汚さない)
    return Path(os.environ.get("SENTINEL_DATA_DIR") or user_data_dir(APP_NAME))


def shell_settings_path() -> Path:
    """画面(Tauri のシェル)の設定ファイル。Windows なら %APPDATA%\\dev.yuto.sentinel の中。

    書くのはシェルだけ(app/src-tauri/src/settings.rs)。コアはバックアップで読むだけに使う。
    """
    folder = user_config_dir("dev.yuto.sentinel", appauthor=False, roaming=True)
    return Path(folder) / "shell-settings.json"


DEFAULTS: dict[str, Any] = {
    "llm": {
        "endpoint": "http://127.0.0.1:11434/v1",
        "chat_model": "qwen2.5:7b-instruct",  # 実名は設定で差替可・仕様はクラスのみ規定
        "request_timeout_sec": 120,
        # 考える(thinking)モデルの思考を使うか。チャットでは切る(gemma4 などは
        # 思考すると返答が数十秒遅れるため)。推論サーバーが対応していなければ無視される
        "think": False,
    },
    "character": {"active": "none"},
    # 返答の読み上げ(仕様 §18)。オン/オフと声は画面の設定からも変えられ、そちらが優先
    "voice": {
        "enabled": False,
        # auto / voicevox_core / voicevox / none(意味は tts/factory.py)。
        # auto は「同梱の VOICEVOX CORE が入っていればそれ、無ければ VOICEVOX アプリ(HTTP)」
        "engine": "auto",
        "endpoint": "http://127.0.0.1:50021",  # VOICEVOX ENGINE(アプリ)の待ち受け先
        # 話者(スタイル)ID。122 = 暁記ミタマ(ノーマル)。None ならエンジンの最初の声
        "speaker_id": 122,
        "speed": 1.0,
        "pitch": 0.0,
        # 同梱の VOICEVOX CORE(ADR 0115)。dir が None なら {APP_DATA}/sentinel/voicevox_core
        # cpu_threads は合成に使う CPU の数。0 なら CORE に任せる
        "core": {"dir": None, "cpu_threads": 0},
    },
    # 会話の記憶(ADR 0116)
    "memory": {
        # 短期記憶(直近の会話をそのまま渡す分)のトークン数の上限。数え方は token_budget.py
        "short_term_tokens": 2500,
        # 同じキャラと最後に話してからこの時間以内なら、再起動しても同じ会話の続きにする。
        # 0 なら続けない(起動ごとに新しい会話)
        "session_resume_hours": 6,
        # 長期記憶(出来事と事実)を作るきっかけ。最後の返答からこの分数だけ話さなければ作る
        "extract_idle_minutes": 15,
        # 起動してからこの秒数のあとに、前回の積み残しを処理する。負の数なら起動時は処理しない
        "extract_startup_delay_sec": 30,
        # アプリ終了時に、残りの記憶づくりを待つ最長の秒数。0 なら終了時は処理しない
        "extract_on_exit_timeout_sec": 20,
        # 1回の記憶づくりで読ませる会話の量(トークン)。長い会話はこの大きさで区切る
        "extract_chunk_tokens": 2500,
        # 長期記憶を思い出して、返答の前に system へ入れるか
        "recall_enabled": True,
        # 固定枠(いつも入れる大事な事実)と想起枠(今の話題に近い記憶)のトークン数の上限
        "fixed_tokens": 300,
        "recall_tokens": 700,
        # 意味の検索に使う埋め込みモデル(Ollama)。空なら意味の検索はせず、キーワードだけ
        "embed_model": "embeddinggemma",
        # 埋め込みを作る Ollama の場所。None なら llm.endpoint から /v1 を外したもの
        "embed_endpoint": None,
        # 会話中に1回の検索で、埋め込みを待つ最長の秒数。超えたらキーワード検索だけで返答する
        "embed_timeout_sec": 3,
        # 埋め込みモデルを読み込んだままにする時間(Ollama の keep_alive)。CPU とメモリだけを使う
        "embed_keep_alive": "1h",
        # 意味の検索で拾う、コサイン距離の上限(0 = 同じ意味。大きいほど遠い記憶まで拾う)
        "recall_max_distance": 0.55,
        # 関係をたどって思い出す(記憶のグラフ 段階4)。検索で見つかった記憶から関係の線を1段たどり、
        # その先の記憶も最大 recall_related_max 件入れる。点(いちばん良い検索結果を 1 とする)が
        # recall_related_min_score より低いものは入れない。recall_inferred_weight は、AI の推測の線
        # (まだ確かめていない)の効き(確かめた線は 1)
        "recall_follow_relations": True,
        "recall_related_max": 3,
        "recall_related_min_score": 0.25,
        "recall_inferred_weight": 0.5,
        # 想起枠に入れる出来事の件数の上限(トークンの上限 recall_tokens も別に効く)
        "recall_max_episodes": 3,
        # キーワード検索で、どの話にも出る言葉(「今日は」「しよう」)を使わない。
        # 測って良ければ True を既定にする(MAINTENANCE「記憶の調子を測る」)
        "recall_keyword_topic_only": False,
        # しまった記憶(段階5)の検索の点に掛ける数。0 なら、しまった記憶は思い出さない
        "recall_archived_weight": 0.5,
        # 新しい事実と既存の事実の距離がこれ以下なら、同じ事実の言い換えとして1つにまとめる。
        # 0 ならまとめない
        "dedup_max_distance": 0.08,
        "similar_max_distance": 0.4,
        "similar_max_links": 3,
        # 関係の推測(段階3)。新しい記憶ごとに、距離がこれ以下の近い記憶を最大 infer_candidates 件
        # LLM に見せて関係を聞く。1回の区切りで扱う記憶は infer_nodes_per_run 件まで。0 で推測しない
        "infer_max_distance": 0.55,
        "infer_candidates": 10,
        "infer_nodes_per_run": 12,
        # 記憶の整理係(段階5)。organize_idle_minutes 分話しかけられず、
        # 前回から organize_interval_hours 時間たっていたら、
        # 重複・食い違いの候補を LLM に確かめて提案を作る。
        # 1回で見る組は organize_max_pairs まで。候補は埋め込みの距離がこれ以下の組
        "organize_enabled": True,
        # 関係の推測と自動の整理を昼にも行うか。False なら夜の振り返りの中でまとめて行う
        # (夜の振り返りを切っているとき・キャラを選んでいないときは、False でも昼に行う)
        "organize_daytime": False,
        "organize_idle_minutes": 60,
        "organize_interval_hours": 20,
        "organize_max_pairs": 40,
        "organize_fact_max_distance": 0.3,
        "organize_entity_max_distance": 0.25,
        # 段階5(後半)。古い記憶のしまい込み(自動。変更の記録から取り消せる):
        # 期限を過ぎた予定・約束と、重要度が organize_archive_max_importance より低く、
        # organize_archive_unused_days 日のあいだ話にも思い出しにも出てこない記憶をしまう
        "organize_archive_enabled": True,
        "organize_archive_unused_days": 365,
        "organize_archive_max_importance": 0.3,
        # 弱い推測の見直し(提案にする): AI の推測の関係で、確かさが organize_weak_edge_confidence
        # より低く、organize_weak_edge_days 日たっても一度も思い出しに使われていないもの。
        # 1回の整理で organize_weak_edge_max 件まで
        "organize_weak_edge_confidence": 0.5,
        "organize_weak_edge_days": 30,
        "organize_weak_edge_max": 10,
        # 話題のまとまり(NetworkX)。organize_topic_min_size 個以上の点のまとまりだけを話題にし、
        # 大きい順に organize_topic_max 個まで LLM が名前を付ける
        "organize_topics_enabled": True,
        "organize_topic_min_size": 4,
        "organize_topic_max": 12,
    },
    # 疑似感情(ADR 0118)。性格(ホルモンの基準点など)はキャラ Pack の affect: 欄、ここは生活リズム
    "affect": {
        # 疑似感情を動かすか。false なら体の層も気持ちも持たない(返答は今までどおり)
        "enabled": True,
        # マスターの起床・就寝の目安(HH:MM)。メラトニン(夜の眠気)とコルチゾールの朝の山の時刻
        "wake_time": "07:00",
        "bed_time": "24:00",
        # 夜(就寝〜起床)に会話がこの分数以上途切れたら、そこから先エヴァは眠っていたとみなす。
        # 昼に会話が空いても眠らない(起きて待っている)
        "sleep_gap_minutes": 60,
        # 睡眠圧が、起きている間に 1 へ近づく速さ / 眠っている間に 0 へ戻る速さ(時定数、時間)
        "sleep_rise_hours": 16,
        "sleep_fall_hours": 4,
        # 気分(脳波モード)を画面へ知らせる間隔(秒)。0 で知らせない(休んでいる間の記憶の整理も止まる)
        "mood_interval_seconds": 60,
    },
    # ネット検索(ADR 0119)。mode と engine は画面の設定(歯車 → 調べもの)の方が優先
    "search": {
        # off(検索しない)/ on_request(「調べて」・URL・検索ボタンのときだけ)/ auto(毎ターン判定)
        "mode": "on_request",
        # ddgs(キー不要)/ tavily(キーが要る。無ければ ddgs に戻る)
        "engine": "ddgs",
        "max_results": 5,  # 検索の当たりを何件使うか
        "fetch_pages": 2,  # そのうち上位何件の本文を取りに行くか。0 なら検索の抜粋だけ
        "snippet_chars": 600,  # 当たり1件あたり LLM に渡す文字数
        "page_chars": 3000,  # マスターが渡した URL のページを読むときの文字数
        "context_tokens": 1800,  # 検索結果の欄全体のトークン数の上限
        "search_timeout_sec": 8,  # 検索を待つ最長の秒数
        "fetch_timeout_sec": 5,  # ページ1件を読むのを待つ最長の秒数
        "fetch_max_bytes": 1000000,  # ページ1件を読む大きさの上限(バイト)
        "carry_turns": 2,  # 次の何ターンまで、直前の検索結果を短くして持ち越すか
        "region": "jp-jp",  # 検索の地域(ddgs)
        "safesearch": "moderate",  # セーフサーチ(ddgs: on / moderate / off)
        # ddgs が使う検索サイト(カンマ区切り)。
        # wikipedia を入れると外れが先頭に来やすい(providers.py)
        "ddgs_backend": "duckduckgo,brave,startpage,yahoo",
        # 上で見つからなかったとき、もう1回だけ使う検索サイト。空文字ならやり直さない
        "ddgs_fallback_backend": "auto",
    },
    # 道具と承認(ADR 0123)。道具ごとのオン・オフと承認の段階は画面(歯車 → 道具)の方が優先
    "tools": {
        # 承認を待つ最長の秒数。過ぎたら取りやめにして、エヴァがそう伝える
        "approval_timeout_sec": 180,
        # 振り分け役(道具を使うかを LLM に JSON で聞く係)を使うか。false なら道具を使わない
        "router_enabled": True,
        # 道具の選び方。router(振り分け役。既定)のみ。native(モデル自身の関数呼び出し)は
        # モデルを 26B にしたときに評価して足す(FUTURE_IDEAS.md)
        "call_mode": "router",
        # 振り分け役を呼ぶきっかけに足したい言葉(標準の「開いて」「消して」などに加える)
        "action_words": [],
        # つなぐアプリの話だと気づく言葉に足すもの(例: {"music": ["ジャズ"]}。ADR 0133)
        "app_words": {},
        # 振り分け役に見せる直近の会話の数(発言の数)
        "router_history_turns": 4,
        # 道具の結果を返事の材料に渡す文字数の上限
        "result_chars": 1500,
        # ファイルの道具の既定のフォルダ(歯車でフォルダを決めていないとき)。
        # 空ならドキュメント\エヴァ
        "files_default_root": "",
    },
    # つなぐアプリ(ADR 0133)。つなぐ・切るは歯車の「道具」
    "connections": {
        # 1回の問い合わせを待つ秒数。過ぎたら「つながりませんでした」と答える
        "timeout_sec": 10,
        # 「つなぐ」を押してから、ブラウザでのログインを待つ秒数
        "login_timeout_sec": 300,
        # つなぐ先の道具の形が変わっていないかを見直す間隔(分)
        "recheck_minutes": 60,
    },
    # 評価セット(scripts/eval_persona.py。MAINTENANCE.md「評価セット」)。歯車の画面には出さない
    "eval": {
        "judge": {
            # LLM 審査をどこで行うか。ollama(手元。外に出さない)/ anthropic(Claude。外部に送る)。
            # 2026-12-08 悠斗の決定: 基本は手元、外部にも切り替えられるように(既定はオフ)
            "provider": "ollama",
            # 手元の審査役。人格を焼き込んだ eva ではなく土台のモデルを使う
            # (自分で自分を採点しないため)
            "ollama_model": "gemma4:e4b",
            # 外部の審査役(provider: anthropic のとき)。
            # キーは資格情報マネージャーか環境変数 ANTHROPIC_API_KEY
            "anthropic_model": "claude-opus-5-5",
            "anthropic_effort": "low",  # 考える深さ。審査は短い判定なので low
            "timeout_sec": 120,
        },
    },
    # アバターに触れる機能(設計 v0.1・ADR 0120)。意味は MAINTENANCE.md「アバターに触れる」
    "touch": {
        "repeat_window_sec": 60,  # 連打を数える時間(秒)。この間のタッチの回数で段階を決める
        "ticklish_count": 4,  # この回数から「くすぐったい」
        "enough_count": 7,  # この回数から「そのくらいに」。言ったあとは enough_quiet_sec 黙る
        "enough_quiet_sec": 60,
        "stroke_oxytocin": 0.05,  # 撫で1回で上げるオキシトシン
        "stroke_oxytocin_half_life_min": 60,  # その半減期(分)
        "oxytocin_daily_max": 0.2,  # 触れ合いから上げるオキシトシンの1日の合計の上限
        "relief_after_strokes": 5,  # その日この回数撫でられたら、照れより安心を起こす
        # ときどき LLM の一言(固定のセリフに重ねる)。会話の履歴には残さない
        "llm_probability": 0.2,  # セリフを出すときに LLM に一言を作らせる割合。0 で使わない
        "llm_cooldown_sec": 120,  # 前に LLM の一言を作ってから、次に作れるまでの秒数
        "llm_wait_sec": 4,  # LLM の一言を待つ最長の秒数。過ぎたら固定のセリフのまま
        "llm_max_chars": 40,  # LLM の一言の長さの上限(文字)。長ければ文の切れ目で切る
        # 記憶への残し方。前の日の触れ合いは1日1件の出来事にまとめる
        "log_keep_days": 30,  # 触れた1回ずつの記録を残す日数(まとめた出来事は消えない)
        "summary_importance": 0.2,  # まとめた出来事の大事さ(0〜1。会話の出来事より低め)
    },
    # 会話の仕草(ADR 0121)。意味は MAINTENANCE.md「仕草と手の動き」
    "motion": {
        # 仕草タグ([bow] など)をモデルに書かせるか。オフでも言葉からの推測で仕草は出る。
        # 評価セットで口調が崩れないと確かめてからオンにする
        "ask_llm_for_tags": False,
    },
    # エヴァから話しかける機能(ADR 0124)。意味は MAINTENANCE.md「声かけ」。
    # 量・静かな時間帯・きっかけのオンオフは画面(歯車 → 声かけ)で変える。ここは調整値だけ
    "proactive": {
        "tick_seconds": 30,  # 見回りの間隔(秒)。0 で声かけの係を動かさない
        "after_chat_quiet_min": 10,  # 会話のあと黙る分数
        "away_min": 5,  # 操作がこれだけ無ければ「席を外している」
        "welcome_back_min": 30,  # これ以上離れていたら「おかえり」
        "long_work_min": 90,  # これだけ続けて作業したら休憩の声かけ
        "day_end_lead_min": 30,  # 静かな時間帯に入るこの分数前から「そろそろお休みに」
        "ignore_wait_min": 5,  # 声かけのあとこの分数返事がなければ「無視」とする
        "backoff_max": 4,  # 無視が続いたとき、間隔を何倍まで延ばすか
        "compose_timeout_s": 15,  # 言葉づくり(LLM)を待つ秒数。過ぎたら決まったセリフ
        "max_chars": 80,  # 声かけ1回の長さの上限(文字)
        "presence_stale_min": 3,  # シェルからの様子がこれだけ届かなければ「分からない」とみなす
    },
    # 夜の振り返り(ADR 0129)。意味は MAINTENANCE.md「夜の振り返り」。
    # 使う/使わない・申し送り・学習データの候補・書き出し先は画面(歯車 → エヴァの行動)。
    # ここは調整値だけ
    "reflection": {
        "check_seconds": 60,  # 振り返りを始めてよいかを見る間隔(秒)。0 で振り返りの係を動かさない
        "idle_minutes": 30,  # 就寝時刻を過ぎてから、これだけ操作も会話も無ければ始める
        "catchup_idle_minutes": 20,  # 夜に動けなかった日の翌日、これだけ空いたら前の日の分を行う
        "startup_grace_minutes": 5,  # 起動してからこの分数は始めない(先読みや起動の邪魔をしない)
        "day_boundary_hour": 5,  # 「その日」の区切りの時刻。深夜の会話は前の日に数える
        "memory_minutes": 15,  # そのうち記憶の片付け(関係の推測と整理係)にかける上限(分)
        "max_minutes": 40,  # 1晩にかける時間の上限(分)。止めて続けた分も足す
        "lookback_hours": 36,  # ぶれ・候補・振り返りで読む発言の範囲(時間)。古い分は数字だけ
        "llm_timeout_sec": 120,  # 振り返りの LLM 呼び出し1回を待つ最長の秒数
        "judge_samples": 20,  # 審査役に見せる返事の数の上限
        "judge_low_score": 2,  # 審査がこの点以下なら「人格から外れた」と数える(1〜5)
        "probe_cases": 12,  # 小テストで回す評価セット dev のケースの数(毎晩、順番に変える)
        "drift_rule_rate": 0.05,  # 機械の判定で、同じ項目の違反が返事のこの割合を超えたら「ぶれ」
        "drift_probe_drop": 10,  # 小テストの合格率が7晩の平均よりこの点以上下がったら「ぶれ」
        "drift_judge_count": 3,  # 審査で同じ軸の「外れた」がこの件数以上なら「ぶれ」
        "note_max_lines": 3,  # 使う申し送りの行数の上限
        "note_max_tokens": 120,  # 申し送りの合計トークンの上限
        "note_days": 3,  # 申し送りの期限(日)。同じ違反がまた出たら延ばす
        "proposal_after_renewals": 2,  # この回数延ばしたら(3回目)人格の文の手直しを提案
        "proposal_after_days": 7,  # 申し送りがこの日数続いたら手直しを提案する
        "lora_good_max": 5,  # 1晩に作る学習データの候補(よい返事)の上限
        "lora_rewrite_max": 5,  # 1晩に作る学習データの候補(書き直した返事)の上限
        "lora_context_turns": 2,  # 候補に入れる、返事の前の会話の往復の数
        "lora_good_min_score": 4,  # よい返事に選ぶ審査の点の下限(1〜5)
        "diary_max_chars": 200,  # 今日の振り返り(エヴァの言葉)の長さの上限(文字)
    },
    # 手元の資料(知識)。意味は MAINTENANCE.md「手元の資料(知識)」。
    # 読むフォルダと使い方(いつも / 頼んだときだけ / 使わない)は画面(歯車 → エヴァの行動)
    "knowledge": {
        "chunk_tokens": 400,  # 1つの塊の大きさの上限(トークン)。変えると全部分け直す
        "context_tokens": 500,  # 返事に渡す資料の上限(トークン)。その分だけ直近の会話を短くする
        "max_distance": 0.45,  # 頼まれていないとき、意味の距離がこれ以下の資料だけ使う
        "asked_max_distance": 0.65,  # 「メモを見て」と頼まれたときの距離の上限
        "max_files": 2000,  # 読むファイルの数の上限
        "max_total_mb": 20,  # 読むファイルの合計の大きさの上限(MB)
        "startup_delay_sec": 90,  # 起動してから読み直しを始めるまでの秒数(先読みの邪魔をしない)
        "night_minutes": 10,  # 夜の振り返りの中で、読み直しにかける時間の上限(分)
    },
    # 記憶のバックアップ(ADR 0131)。意味は MAINTENANCE.md「記憶のバックアップ」。
    # 置き場所・自動で取るか・一緒に守るフォルダは画面(歯車 → エヴァの行動)。ここは調整値だけ
    "backup": {
        "check_minutes": 10,  # 取る時期かを見る間隔(分)。0 で自動のバックアップを動かさない
        "startup_grace_minutes": 10,  # 起動してからこの分数は取らない(先読みの邪魔をしない)
        "min_interval_hours": 20,  # 前の成功からこの時間たっていれば取る
        "keep_daily": 7,  # 残す数: 新しい日から数えて、1日に1つずつ
        "keep_weekly": 4,  # 残す数: 1週間に1つずつ
        "keep_monthly": 12,  # 残す数: 1か月に1つずつ
        "warn_after_days": 3,  # この日数続けて取れなければ、チャット窓で知らせる
        "extra_max_mb": 500,  # 一緒に守るフォルダ1つの大きさの上限(MB)。超えたら入れずに知らせる
        "offsite_days": 7,  # PC の外への暗号化コピーを置き直す間隔(日)
        "offsite_keep": 1,  # 外に残すコピーの数
    },
    # 音声入力(ADR 0125)。意味は MAINTENANCE.md「声で話す」。
    # 使う/使わない・キー・聞き方は画面(歯車 → 声で話す。PR4 から)。ここは調整値だけ
    "stt": {
        "engine": "sherpa_onnx",  # sherpa_onnx / none(意味は stt/factory.py)
        "model": "qwen3-asr-0.6b",  # stt/models.py の MODELS の名前。計測(bench_stt.py)で決める
        "dir": None,  # モデルの置き場所。None なら {APP_DATA}/sentinel/stt
        "device": "cpu",  # cpu / cuda。VRAM は会話の LLM に残すので CPU が既定
        "threads": 4,  # 聞き取りに使う CPU の数
        "language": "ja",  # SenseVoice・Whisper に渡す言語(Qwen3-ASR は自動で見分ける)
        "vad_threshold": 0.5,  # 「話している」とみなす確からしさ(0〜1)。雑音を拾うなら上げる
        "end_silence_ms": 600,  # これだけ黙ったら話し終わり
        "max_seconds": 30,  # 1回に聞く長さの上限
        # 聞き始めてから話さないまま、これだけ過ぎたら取りやめる(押し間違い用)。0 で取りやめない
        "no_speech_timeout_s": 8,
        "mic_device": None,  # マイクの番号か名前。None なら Windows の既定のマイク
        "keep_loaded_minutes": 10,  # これだけ使わなければモデルを外して RAM を返す
        # よく聞き間違える言葉の直し方 {"間違い": "正しい言葉"}。直し先はヒントとしてもエンジンへ
        "replace": {},
        "hotwords": [],  # 出てきやすい言葉(名前など)。対応するエンジン(Qwen3-ASR)へヒントで渡す
        "drop_phrases": [],  # これだけの聞き取りは送らない(stt/textfix.py の決まり文句に足す)
    },
    # 起動画面と、その間のエヴァの先読み(ADR 0127)。意味は MAINTENANCE.md「起動画面」。
    # 先読みのオンオフは画面(歯車 → エヴァの行動)からも変えられ、そちらが優先
    "startup": {
        "warmup": True,  # 起動したら LLM のモデルと人格の文、声のモデルを先に読み込む
        "offer_skip_after_sec": 20,  # 起動画面が「先に開く」ボタンを出すまでの秒数
        "open_after_sec": 40,  # 起動画面が待つのをやめて開くまでの秒数(先読みは裏で続く)
        "min_show_sec": 1.2,  # 早く終わっても起動画面を見せる最短の秒数(チラつき防止)
    },
    # PC の様子(チャット窓の上のリング。ADR 0128 PR3)。意味は MAINTENANCE.md「HUD テーマ」。
    # 出す・出さないは画面(歯車 → 見た目)で変える
    "vitals": {
        "poll_sec": 2,  # 画面が見に来る間隔(秒)。窓が隠れている間は見に来ない
        "warn_percent": 80,  # これ以上でリングを琥珀色にする
        "speed_turns": 5,  # 返事の速さを、直近いくつの返事の中央値で出すか
        "gpu": True,  # NVIDIA の GPU を読む(nvidia-ml-py)。オフなら GPU・VRAM のリングは「—」
        "min_interval_sec": 1.0,  # この間に何度聞かれても、作り直さず前の答えを返す
    },
    "app": {"language": "ja"},
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Settings:
    data: dict[str, Any] = field(default_factory=lambda: dict(DEFAULTS))
    data_dir: Path = field(default_factory=_default_data_dir)

    @classmethod
    def load(cls, data_dir: Path | None = None) -> Settings:
        data_dir = data_dir or _default_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        user_cfg: dict[str, Any] = {}
        cfg_path = data_dir / "config.yaml"
        if cfg_path.exists():
            try:
                user_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            except Exception:
                user_cfg = {}  # 不正configは無視して既定値で起動(警告は/healthで返す)
        return cls(data=_deep_merge(DEFAULTS, user_cfg), data_dir=data_dir)

    @property
    def llm_endpoint(self) -> str:
        return str(self.data["llm"]["endpoint"]).rstrip("/")

    @property
    def chat_model(self) -> str:
        return str(self.data["llm"]["chat_model"])

    @property
    def llm_think(self) -> bool:
        return bool(self.data["llm"].get("think", False))

    @property
    def db_path(self) -> Path:
        p = self.data_dir / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p / "sentinel.db"

    @property
    def characters_dir(self) -> Path:
        p = self.data_dir / "characters"
        p.mkdir(parents=True, exist_ok=True)
        return p
