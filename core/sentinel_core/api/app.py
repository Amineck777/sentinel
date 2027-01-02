"""FastAPIアプリファクトリ。依存(settings/token/store/characters/llm/hub/chat)をここで結線する。

いわゆるポート&アダプタの結線点(仕様 §5.2)。テストでは `llm=` にモックを
渡すだけで実LLMなしに全経路を検証できる(仕様 §12.2)。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sentinel_core import __version__
from sentinel_core.agent.research import ResearchService
from sentinel_core.agent.service import ChatService
from sentinel_core.agent.tool_groups import ToolGroups
from sentinel_core.agent.tool_step import ToolStep
from sentinel_core.api.http import (
    affect,
    approvals,
    backup,
    characters,
    chat,
    connections,
    knowledge,
    memory,
    memory_export,
    memory_window,
    proactive,
    reflection,
    search,
    stt,
    system,
    tools,
    touch,
    voice,
)
from sentinel_core.api.ws import stream
from sentinel_core.auth import TOKEN_HEADER, make_http_guard
from sentinel_core.backup import BackupConfig, BackupService, apply_pending
from sentinel_core.character.registry import CharacterRegistry
from sentinel_core.db import Store
from sentinel_core.emotion.engine import AffectEngine, params_resolver
from sentinel_core.emotion.ticker import MoodTicker
from sentinel_core.events import EventHub
from sentinel_core.knowledge import KnowledgeConfig, KnowledgeService
from sentinel_core.llm.client import LLMClient
from sentinel_core.llm.openai_compat import OpenAICompatClient
from sentinel_core.memory.embedder import Embedder, OllamaEmbedder, ollama_base
from sentinel_core.memory.export import MemoryExporter
from sentinel_core.memory.graph import MemoryGraph
from sentinel_core.memory.longterm import LongTermStore
from sentinel_core.memory.organizer import Organizer
from sentinel_core.memory.recall import Recaller
from sentinel_core.memory.scheduler import MemoryScheduler
from sentinel_core.proactive.config import ProactiveConfig
from sentinel_core.proactive.reminders import SetReminderTool
from sentinel_core.proactive.service import ProactiveService
from sentinel_core.reflection.config import ReflectionConfig
from sentinel_core.reflection.service import ReflectionService
from sentinel_core.settings import Settings, shell_settings_path
from sentinel_core.startup import StartupConfig, StartupService
from sentinel_core.stt.base import Audio, STTEngine
from sentinel_core.stt.detector import SileroDetector, SpeechDetector
from sentinel_core.stt.factory import make_stt_engine
from sentinel_core.stt.listener import VoiceListener
from sentinel_core.stt.mic import MicSource, SoundDeviceMic
from sentinel_core.stt.models import stt_dir, vad_path
from sentinel_core.stt.prefs import VoicePrefs
from sentinel_core.stt.sherpa_engine import sherpa_available
from sentinel_core.tools.approval import ApprovalGate, ApprovalPolicy, PendingApproval
from sentinel_core.tools.approval_lines import approval_line
from sentinel_core.tools.apps import AppList
from sentinel_core.tools.base import ToolContext
from sentinel_core.tools.files.roots import FileRoots
from sentinel_core.tools.mcp.calendar import GOOGLE_CALENDAR, CalendarConnection
from sentinel_core.tools.mcp.login import OAuthLogin
from sentinel_core.tools.music import make_player
from sentinel_core.tools.setup import build_registry
from sentinel_core.tools.system import Timer, TimerManager, describe_span
from sentinel_core.tools.web.config import SearchSettings
from sentinel_core.tools.web.fetch import SafeFetcher
from sentinel_core.tools.web.providers import SearchProvider
from sentinel_core.tools.web.tools import SEARCH_SPEC, WebSearchTool
from sentinel_core.touch.log import TouchLog
from sentinel_core.touch.service import TouchConfig, TouchService
from sentinel_core.tts.base import TTSEngine
from sentinel_core.tts.factory import make_engine
from sentinel_core.tts.service import SpeechService
from sentinel_core.vitals import VitalsConfig, VitalsService

log = logging.getLogger("sentinel.memory")

# Tauri 2 の画面のorigin。Windows/Android は http(s)://tauri.localhost、macOS/Linux は tauri://localhost
TAURI_ORIGINS = ["http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"]
VITE_DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


# kv に保存する「最後に選んだキャラ」のキー
ACTIVE_CHARACTER_KEY = "character.active"


def allowed_origins(dev: bool) -> list[str]:
    return TAURI_ORIGINS + (VITE_DEV_ORIGINS if dev else [])


def create_app(
    settings: Settings,
    token: str,
    dev: bool = False,
    llm: LLMClient | None = None,
    tts: TTSEngine | None = None,
    embedder: Embedder | None = None,
    search_provider: SearchProvider | None = None,
    search_fetcher: SafeFetcher | None = None,
    stt: STTEngine | None = None,
    stt_mic: Callable[[], MicSource] | None = None,
    stt_detector: Callable[[], SpeechDetector | None] | None = None,
) -> FastAPI:
    """依存をすべて組み立てた FastAPI を返す。

    組み立ての順番に意味がある(会話の係ができてから記憶、記憶の整理係ができてから感情)ので、
    下の _wire_* を上から順に呼ぶ(設計の健康診断 2026-11-30 の L5 で、1つの関数から分けた)。
    """
    # 「この日に戻す」の予約があれば、DB を開く前に記憶を入れ替える(ADR 0131)
    apply_pending(settings.data_dir, settings.db_path)
    app = FastAPI(title="sentinel-core", version=__version__, lifespan=_lifespan(settings))
    _add_cors(app, dev)
    _wire_conversation(app, settings, token, llm, tts)
    _wire_memory(app, settings, embedder)
    _wire_affect(app, settings)
    _wire_tools(app, settings, search_provider, search_fetcher)
    _wire_connections(app, settings)
    _wire_proactive(app, settings)
    _wire_export(app)
    _wire_knowledge(app, settings)
    _wire_reflection(app, settings)
    _wire_backup(app, settings)
    _wire_stt(app, settings, stt, stt_mic, stt_detector)
    _wire_startup(app, settings)
    _wire_vitals(app, settings)
    _include_routers(app, token)
    return app


def _lifespan(settings: Settings) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """起動と終了のときにする仕事(裏で動く係の開始と、後片付け)。"""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.memory.start()  # 少し待ってから、前回の記憶づくりの積み残しを処理する
        app.state.mood.start()  # 1分ごとに気分(脳波モード)を画面へ知らせる
        app.state.proactive.start()  # 30秒ごとに、話しかけるきっかけがあるか見回る
        app.state.reflection.start()  # 1分ごとに、夜の振り返りを始めてよいか見る
        app.state.knowledge.start()  # 少し待ってから、手元の資料の変わった分を読み直す
        app.state.backup.start()  # 10分ごとに、バックアップを取る時期かを見る
        app.state.startup.memory_ready()  # 起動画面の「記憶」の段階を済みにする
        app.state.startup.start()  # 裏でエヴァ(LLM と声)の先読みを始める。待たない
        yield
        await app.state.startup.aclose()  # 先読みの途中なら取りやめる
        await app.state.proactive.aclose()
        for task in list(app.state.reflection_tasks):  # 「今すぐ振り返る」の途中なら止める
            task.cancel()
        await app.state.backup.aclose()
        await app.state.reflection.aclose()  # 途中の回は paused で残り、次に空いたとき続ける
        app.state.timers.cancel_all()  # 動いているタイマーは閉じるときに捨てる(覚えておかない)
        await app.state.mood.aclose()
        await app.state.knowledge.aclose()  # 読み直しの途中なら止める(続きは次の起動で)
        # 終了時: 残りの記憶づくりを時間を区切って試みる(間に合わなければ次の起動時に作る)
        await app.state.memory.aclose(
            flush_timeout=float(settings.data["memory"]["extract_on_exit_timeout_sec"])
        )
        await app.state.speech.aclose()
        await app.state.listener.aclose()  # マイクを閉じ、音声認識のモデルを外す
        await app.state.search_tool.provider.aclose()
        await app.state.search_fetcher.aclose()
        await app.state.calendar.aclose()  # ログインの途中なら受け口を閉じる
        app.state.vitals.close()  # GPU のライブラリ(NVML)を閉じる
        emb_close = getattr(app.state.embedder, "aclose", None)  # テスト用の偽物は持たなくてよい
        if emb_close:
            await emb_close()
        aclose = getattr(app.state.llm, "aclose", None)  # モックLLMはacloseを持たなくてよい
        if aclose:
            await aclose()

    return lifespan


def _add_cors(app: FastAPI, dev: bool) -> None:
    # CORS(実装方針 §6)。Tauriの画面は自前のoriginからコアへfetchするため、
    # managedでもTauriのoriginだけは許可が必要(無いとプリフライトが405で拒否される)。
    # devではブラウザ開発(Vite)のoriginも追加する。それ以外のoriginは許可しない。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins(dev),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", TOKEN_HEADER],
    )


def _wire_conversation(
    app: FastAPI,
    settings: Settings,
    token: str,
    llm: LLMClient | None,
    tts: TTSEngine | None,
) -> None:
    """会話の土台: DB・キャラ・LLM・声・会話の係。"""
    app.state.settings = settings
    app.state.token = token
    app.state.hub = EventHub()
    app.state.store = Store(settings.db_path)
    store: Store = app.state.store

    def remember_character(char_id: str | None) -> None:
        store.set_state(ACTIVE_CHARACTER_KEY, char_id or "none")

    app.state.characters = CharacterRegistry(settings.characters_dir, on_change=remember_character)
    # 起動時のキャラ(B7): 前回選んだもの > 設定の character.active > 汎用モード
    initial = store.get_state(ACTIVE_CHARACTER_KEY) or settings.data["character"].get("active")
    app.state.characters.activate(initial, remember=False)
    app.state.llm = llm or OpenAICompatClient(
        endpoint=settings.llm_endpoint,
        model=settings.chat_model,
        timeout_sec=int(settings.data["llm"].get("request_timeout_sec", 120)),
        think=settings.llm_think,
    )
    voice_cfg = settings.data["voice"]
    app.state.speech = SpeechService(
        engine=tts or make_engine(voice_cfg, settings.data_dir),
        store=store,
        characters=app.state.characters,
        hub=app.state.hub,
        defaults=voice_cfg,
    )
    app.state.chat = ChatService(
        store=app.state.store,
        llm=app.state.llm,
        characters=app.state.characters,
        hub=app.state.hub,
        default_model=settings.chat_model,
        speech=app.state.speech,
        short_term_tokens=int(settings.data["memory"]["short_term_tokens"]),
        session_resume_hours=float(settings.data["memory"]["session_resume_hours"]),
        gesture_tags=bool(settings.data["motion"]["ask_llm_for_tags"]),
    )


def _wire_memory(app: FastAPI, settings: Settings, embedder: Embedder | None) -> None:
    """長期記憶・記憶のグラフ・思い出し・記憶づくり・整理係(ADR 0116 / 0117)。"""
    store: Store = app.state.store
    # 長期記憶(出来事と事実)。作るタイミングは memory/scheduler.py(ADR 0116 論点2)
    mem_cfg = settings.data["memory"]
    app.state.longterm = LongTermStore(store.path)
    # 記憶のグラフの係(記憶の窓の一覧・編集・元に戻す)。起動時に事実・出来事とノードを突き合わせる
    app.state.graph = MemoryGraph(store.path)
    fixed = app.state.graph.reconcile()
    if any(fixed.values()):
        log.info("記憶のグラフを突き合わせて直しました: %s", fixed)
    linked = app.state.graph.backfill_links()
    if linked:
        log.info("前からある記憶に、記憶のグラフの線を %d 本張りました", linked)
    # 意味の検索用の埋め込み(CPU で動かす。memory/embedder.py)。embed_model が空なら使わない
    app.state.embedder = (
        embedder
        if embedder is not None
        else OllamaEmbedder(
            mem_cfg.get("embed_endpoint") or ollama_base(settings.llm_endpoint),
            str(mem_cfg["embed_model"]),
            timeout_sec=float(mem_cfg["embed_timeout_sec"]),
            keep_alive=str(mem_cfg["embed_keep_alive"]),
        )
        if mem_cfg.get("embed_model")
        else None
    )
    app.state.recall = Recaller.from_config(app.state.longterm, app.state.embedder, mem_cfg)
    app.state.memory = MemoryScheduler(
        app.state.longterm,
        app.state.llm,
        app.state.characters,
        settings.chat_model,
        idle_seconds=float(mem_cfg["extract_idle_minutes"]) * 60,
        startup_delay_seconds=float(mem_cfg["extract_startup_delay_sec"]),
        chunk_tokens=int(mem_cfg["extract_chunk_tokens"]),
        is_busy=app.state.chat.is_generating,
        chat_model=app.state.chat.active_model,
        embedder=app.state.embedder,
        dedup_max_distance=float(mem_cfg["dedup_max_distance"]),
        similar_max_distance=float(mem_cfg["similar_max_distance"]),
        similar_max_links=int(mem_cfg["similar_max_links"]),
        infer_max_distance=float(mem_cfg["infer_max_distance"]),
        infer_candidates=int(mem_cfg["infer_candidates"]),
        infer_nodes_per_run=int(mem_cfg["infer_nodes_per_run"]),
    )
    _wire_organizer(app, settings)
    # recall_enabled が false なら思い出さない(記憶づくりは続ける)
    app.state.chat.attach_memory(
        app.state.memory, app.state.recall if mem_cfg.get("recall_enabled", True) else None
    )


def _wire_organizer(app: FastAPI, settings: Settings) -> None:
    """記憶の整理係を作り、記憶づくりの係につなぐ(_wire_memory の続き)。"""
    store: Store = app.state.store
    mem_cfg = settings.data["memory"]
    # 記憶の整理係(段階5)。長く話しかけられていないときに、重複・食い違いの提案を作る
    app.state.organizer = Organizer(
        store.path,
        app.state.longterm,
        app.state.llm,
        lock=app.state.memory.lock,
        embed_model=lambda: app.state.embedder.model if app.state.embedder else None,
        chat_model=app.state.chat.active_model,
        default_model=settings.chat_model,
        is_busy=app.state.chat.is_generating,
        enabled=bool(mem_cfg["organize_enabled"]),
        idle_seconds=float(mem_cfg["organize_idle_minutes"]) * 60,
        interval_hours=float(mem_cfg["organize_interval_hours"]),
        max_pairs=int(mem_cfg["organize_max_pairs"]),
        fact_max_distance=float(mem_cfg["organize_fact_max_distance"]),
        entity_max_distance=float(mem_cfg["organize_entity_max_distance"]),
        archive_enabled=bool(mem_cfg["organize_archive_enabled"]),
        archive_unused_days=float(mem_cfg["organize_archive_unused_days"]),
        archive_max_importance=float(mem_cfg["organize_archive_max_importance"]),
        weak_edge_confidence=float(mem_cfg["organize_weak_edge_confidence"]),
        weak_edge_days=float(mem_cfg["organize_weak_edge_days"]),
        weak_edge_max=int(mem_cfg["organize_weak_edge_max"]),
        topics_enabled=bool(mem_cfg["organize_topics_enabled"]),
        topic_min_size=int(mem_cfg["organize_topic_min_size"]),
        topic_max=int(mem_cfg["organize_topic_max"]),
    )
    app.state.memory.attach_organizer(app.state.organizer)


def _wire_affect(app: FastAPI, settings: Settings) -> None:
    """疑似感情と、気分の知らせ係(ADR 0118)。"""
    store: Store = app.state.store
    # 疑似感情(ADR 0118)。性格はキャラ Pack の affect: 欄、生活リズムは設定の affect.
    affect_cfg = settings.data["affect"]
    registry: CharacterRegistry = app.state.characters

    def affect_of(character_id: str) -> dict[str, Any] | None:
        pack = registry.get(character_id)
        return pack.affect if pack else None  # Pack が無い・壊れている → 体の層を持たない

    app.state.affect = AffectEngine(
        store.path,
        params_resolver(affect_of, affect_cfg),
        enabled=bool(affect_cfg["enabled"]),
    )
    # 気分の知らせ係。休んでいる(δ/θ)ときに記憶の整理も動かす(emotion/ticker.py)
    app.state.mood = MoodTicker(
        app.state.affect,
        app.state.hub,
        lambda: registry.active_id,
        organizer=app.state.organizer,
        interval_seconds=float(affect_cfg["mood_interval_seconds"]),
    )
    app.state.chat.attach_affect(app.state.affect, app.state.mood)
    # 記憶づくりのついでに、気持ちと関係の変化も判定する(ADR 0118 PR4)
    app.state.memory.attach_affect(app.state.affect)
    # 触れ合いの係(アバターに触れる機能。ADR 0120)。気持ちを起こすので疑似感情のあとに作る
    touch_cfg = TouchConfig.from_dict(settings.data["touch"])
    touch_log = TouchLog(
        store.path,
        keep_days=touch_cfg.log_keep_days,
        summary_importance=touch_cfg.summary_importance,
    )
    app.state.touch = TouchService(
        registry,
        app.state.affect,
        app.state.speech,
        store.path,
        touch_cfg,
        is_busy=app.state.chat.is_generating,
        quick_line=lambda cue, timeout: app.state.chat.quick_line(cue, timeout=timeout),
        hub=app.state.hub,
        touch_log=touch_log,
    )
    # 今日の触れ合いを、会話のたびに system へ1行入れる(PR4)
    app.state.chat.attach_touch_note(lambda: touch_log.today_note(registry.active_id))


def _wire_tools(
    app: FastAPI,
    settings: Settings,
    provider: SearchProvider | None,
    fetcher: SafeFetcher | None,
) -> None:
    """ツール(ネット検索・ページ取得)と承認ゲート、会話の中の検索の係(ADR 0119・0123)。

    provider / fetcher はテストで外から渡す(本物のネットに出ないように)。
    """
    store: Store = app.state.store
    search_cfg = settings.data["search"]
    app.state.search_settings = SearchSettings(store, search_cfg)
    search_settings: SearchSettings = app.state.search_settings
    app.state.search_provider_fixed = provider is not None
    app.state.search_fetcher = fetcher or SafeFetcher(
        timeout_sec=float(search_cfg["fetch_timeout_sec"]),
        max_bytes=int(search_cfg["fetch_max_bytes"]),
    )
    # ファイルの道具が触ってよいフォルダ(ADR 0123 PR4)。歯車の「道具」で足し引きする。
    # 既定のフォルダ(ドキュメント\エヴァ)は、初めて使うときに作る
    default_dir = str(settings.data["tools"].get("files_default_root") or "")
    app.state.file_roots = FileRoots(store, Path(default_dir) if default_dir else None)
    # 承認ゲート(ADR 0123)。承認の要る道具は、ここで画面に聞いて待つ
    app.state.approvals = ApprovalGate(
        app.state.hub.publish,
        store,
        timeout_sec=float(settings.data["tools"]["approval_timeout_sec"]),
    )
    app.state.approvals.attach_announcer(_approval_announcer(app))
    # 開いてよいアプリ(歯車で登録)とタイマー(ADR 0123 PR5)
    app.state.apps = AppList(store)
    app.state.timers = TimerManager()
    app.state.timers.attach(_timer_announcer(app))
    app.state.tools = build_registry(
        search_settings.provider_config(),
        store,
        # Tavily のキーは、Tavily を選んでいるときだけ OS の保存先から読む
        tavily_key=search_settings.tavily_key() if search_settings.engine() == "tavily" else None,
        provider=provider,
        fetcher=app.state.search_fetcher,
        gate=app.state.approvals,
        policy=ApprovalPolicy(store),
        file_roots=app.state.file_roots,
        apps=app.state.apps,
        timers=app.state.timers,
        player=make_player(),  # Windows 以外では None(音楽の道具を出さない)
    )
    tool = app.state.tools.get(SEARCH_SPEC.id)
    assert isinstance(tool, WebSearchTool)
    app.state.search_tool = tool  # エンジンの差し替え(api/http/search.py)に使う
    app.state.research = ResearchService(
        app.state.tools,
        app.state.llm,
        mode=search_settings.mode,
        context_tokens=int(search_cfg["context_tokens"]),
        carry_turns=int(search_cfg["carry_turns"]),
    )
    app.state.chat.attach_research(app.state.research)
    # 道具の係(ADR 0123)。振り分け役が道具を選び、Registry(承認・記録)を通して使う
    tools_cfg = settings.data["tools"]
    if str(tools_cfg.get("call_mode") or "router") != "router":
        log.warning("tools.call_mode は今は router だけです。router で動かします")
    app.state.tool_step = ToolStep(
        app.state.tools,
        app.state.llm,
        enabled=bool(tools_cfg["router_enabled"]),
        extra_words=[str(w) for w in tools_cfg.get("action_words") or []],
        groups=ToolGroups(tools_cfg.get("app_words") or {}),
        history_turns=int(tools_cfg["router_history_turns"]),
        result_chars=int(tools_cfg["result_chars"]),
    )
    app.state.chat.attach_tools(app.state.tool_step)


def _wire_stt(
    app: FastAPI,
    settings: Settings,
    stt: STTEngine | None,
    stt_mic: Callable[[], MicSource] | None,
    stt_detector: Callable[[], SpeechDetector | None] | None,
) -> None:
    """音声入力(ADR 0125)。マイクで聞いて文字にし、チャットへ送る係を組み立てる。

    テストは偽のエンジン・マイク・話し声の見分け役を渡す。本物の VAD とモデルの読み込みは、
    最初に聞くとき(起動を遅くしないため)。sherpa-onnx が無い PC では VAD 無しで動く。
    """
    cfg = settings.data["stt"]
    app.state.stt = stt or make_stt_engine(cfg, settings.data_dir)
    base = stt_dir(settings.data_dir, cfg.get("dir"))
    vad_file = vad_path(base)

    def make_detector() -> SpeechDetector | None:
        if stt_detector is not None:
            return stt_detector()
        if not (sherpa_available() and vad_file.exists()):
            return None  # 見分け役なし: トグルは自動で終わらない(もう一度押して終える)
        return SileroDetector(
            vad_file,
            threshold=float(cfg["vad_threshold"]),
            end_silence_ms=int(cfg["end_silence_ms"]),
        )

    trimmer_box: list[Callable[[Audio], Audio]] = []

    def trim(audio: Audio) -> Audio:
        # 前後の無音を落とす VAD は、最初に使うときに作って使い回す
        if not trimmer_box:
            from sentinel_core.stt.vad import SileroVad

            trimmer_box.append(
                SileroVad(
                    vad_file,
                    threshold=float(cfg["vad_threshold"]),
                    end_silence_ms=int(cfg["end_silence_ms"]),
                ).speech_only
            )
        return trimmer_box[0](audio)

    use_trim = stt_detector is None and sherpa_available() and vad_file.exists()
    chat: ChatService = app.state.chat

    def start_chat(text: str, info: dict[str, Any], session_id: str | None) -> str:
        sid, _ = chat.start_turn(content=text, session_id=session_id, input_info=info)
        return sid

    # 歯車の「声で話す」。マイクは歯車で選んだもの → config の stt.mic_device の順
    prefs = VoicePrefs(app.state.store, cfg)
    app.state.voice_prefs = prefs

    app.state.listener = VoiceListener(
        engine=app.state.stt,
        hub=app.state.hub,
        start_chat=start_chat,
        mic_factory=stt_mic or (lambda: SoundDeviceMic(prefs.mic_device())),
        detector_factory=make_detector,
        trimmer=trim if use_trim else None,
        cfg=cfg,
        # 話しかけたら、エヴァの読み上げの残りを捨てる(さえぎったら黙る。ADR 0125)
        on_start=app.state.speech.interrupt,
        prefs=prefs,
    )


def _wire_startup(app: FastAPI, settings: Settings) -> None:
    """起動の進み具合と先読みの係(起動画面。ADR 0127)。会話と声の係ができてから作る。"""
    app.state.startup = StartupService(
        app.state.store,
        StartupConfig.from_dict(settings.data["startup"]),
        warm_llm=app.state.chat.warm_up,
        warm_voice=app.state.speech.warm_up,
    )


def _wire_vitals(app: FastAPI, settings: Settings) -> None:
    """PC の様子(チャット窓のリング。ADR 0128 PR3)。会話の係ができてから作る。"""
    # テスト用のモック LLM は model_status を持たなくてよい(そのときモデルのリングは出ない)
    model_status = getattr(app.state.llm, "model_status", None)
    app.state.vitals = VitalsService(
        VitalsConfig.from_dict(settings.data["vitals"]),
        model_status=model_status,
        active_model=app.state.chat.active_model,
        recent_timings=app.state.store.recent_timings,
    )


def _wire_connections(app: FastAPI, settings: Settings) -> None:
    """つなぐアプリ(ADR 0133)。ここでは用意するだけで、外へはつながない。"""
    cfg = settings.data["connections"]
    app.state.calendar = CalendarConnection(
        app.state.store,
        OAuthLogin(GOOGLE_CALENDAR, settings.data_dir / "connections"),
        timeout_sec=float(cfg["timeout_sec"]),
        login_timeout_sec=float(cfg["login_timeout_sec"]),
        recheck_sec=float(cfg["recheck_minutes"]) * 60,
    )


def _wire_proactive(app: FastAPI, settings: Settings) -> None:
    """エヴァから話しかける係(ADR 0124)。会話・声・承認ゲートができてから作る。"""
    app.state.proactive = ProactiveService(
        app.state.store,
        app.state.characters,
        app.state.hub,
        app.state.chat,
        ProactiveConfig.from_dict(settings.data["proactive"]),
        speech=app.state.speech,
        approvals=app.state.approvals,
        # 言葉づくり(PR3)。触れ合いの一言と同じく、人格と今の気持ちを添えた短い一言を作る
        quick_line=lambda cue, timeout: app.state.chat.quick_line(cue, timeout=timeout),
        # 記憶と気持ちのきっかけ(PR4)。予定・約束の事実と、今の気持ち
        plans=app.state.longterm.plan_facts,
        affect=app.state.affect,
    )
    # リマインダーの道具(PR5)。振り分け役が「明日7時に起こして」から選ぶ
    registry: CharacterRegistry = app.state.characters
    app.state.tools.register(
        SetReminderTool(app.state.proactive.reminders, lambda: registry.active_id)
    )
    # マスターが話しかけたら、声かけへの返事か「静かにして」かを記録する
    app.state.chat.attach_user_turn_listener(app.state.proactive.on_user_turn)


def _wire_export(app: FastAPI) -> None:
    """記憶を Markdown のフォルダへ書き出す係。夜の振り返りからも呼ぶので、その前に作る。"""
    registry: CharacterRegistry = app.state.characters

    def active_name() -> str:
        pack = registry.active_pack()
        return pack.display_name if pack else "SENTINEL"

    app.state.memory_export = MemoryExporter(
        app.state.store,
        lambda: {p.id: p.display_name for p in registry.list()},
        active_name,
    )


def _wire_knowledge(app: FastAPI, settings: Settings) -> None:
    """手元の資料(知識)の係。書き出し先を読まないよう書き出しの後、夜に動かすため振り返りの前。"""
    app.state.knowledge = KnowledgeService(
        app.state.store,
        app.state.embedder,
        KnowledgeConfig.from_dict(settings.data["knowledge"]),
        skip=app.state.memory_export.settings.folder,
        is_busy=app.state.chat.is_generating,
    )
    app.state.chat.attach_knowledge(app.state.knowledge)


def _wire_reflection(app: FastAPI, settings: Settings) -> None:
    """夜の振り返りの係(ADR 0129)。記憶・感情・声かけの係ができてから作る。"""
    affect_cfg = settings.data["affect"]
    proactive: ProactiveService = app.state.proactive
    app.state.reflection = ReflectionService(
        app.state.store,
        app.state.characters,
        app.state.chat,
        app.state.memory,
        app.state.llm,
        ReflectionConfig.from_dict(settings.data["reflection"]),
        data_dir=settings.data_dir,
        organizer=app.state.organizer,
        exporter=app.state.memory_export,
        knowledge=app.state.knowledge,
        hub=app.state.hub,
        # PC を触っていないか(シェルの知らせ。声かけの係が持っている)
        presence_idle=proactive.idle_minutes,
        # 夜の時間帯は疑似感情の生活リズムと同じ
        wake_time=str(affect_cfg["wake_time"]),
        bed_time=str(affect_cfg["bed_time"]),
        # 審査役は評価セットと同じ土台のモデル(自分で自分を採点しない)
        judge_model=str(settings.data["eval"]["judge"]["ollama_model"]) or None,
    )
    # 記憶の重い仕事は、夜の振り返りが動くときはそちらに任せる(昼の会話と GPU を取り合わない)
    daytime = bool(settings.data["memory"]["organize_daytime"])

    def night_only() -> bool:
        return not daytime and app.state.reflection.handles_memory()

    app.state.memory.attach_night(night_only)
    app.state.organizer.attach_night(night_only)
    # 「今すぐ振り返る」で裏に作ったタスク(終了時に止めるため持っておく)
    app.state.reflection_tasks = set()
    # 話しかけられたら止める(記憶づくりの係が受けている合図をそのまま回してもらう)
    app.state.memory.add_activity_listener(app.state.reflection.on_user_activity)
    # 翌日の申し送りを返事に入れ、朝の挨拶で昨夜の振り返りに触れてよいことにする
    app.state.chat.attach_notes(app.state.reflection.note_block)
    proactive.attach_morning_note(app.state.reflection.morning_note)


def _wire_backup(app: FastAPI, settings: Settings) -> None:
    """記憶のバックアップの係(ADR 0131)。夜の振り返りの直後に取るので、その後に作る。"""
    app.state.backup = BackupService(
        app.state.store,
        BackupConfig.from_dict(settings.data["backup"]),
        data_dir=settings.data_dir,
        training_dir=app.state.reflection.settings.export_dir,
        shell_settings=shell_settings_path(),
        is_busy=app.state.chat.is_generating,
        hub=app.state.hub,
    )
    app.state.reflection.attach_after(app.state.backup.after_reflection)


def _approval_announcer(
    app: FastAPI,
) -> Callable[[PendingApproval, ToolContext], str | None]:
    """承認を聞くセリフを、いまのキャラの lines から作って声に出す係(ADR 0123 PR2)。

    声がオフなら読み上げず、セリフだけ返す(画面の吹き出しとカードに出る)。
    会話のターンの中なら、そのターンの声(ctx.speak)で読む。新しく読み上げを始めると、
    そのターンの返事の声が捨てられてしまうため。
    """

    def announce(p: PendingApproval, ctx: ToolContext) -> str | None:
        registry: CharacterRegistry = app.state.characters
        pack = registry.get(registry.active_id)
        line = approval_line(pack.lines if pack else None, "ask_approval", p.summary)
        if ctx.speak is not None:
            ctx.speak(line)
            return line
        utter = app.state.speech.begin(p.session_id or "approval")
        if utter:
            utter.say(line, "neutral")
            utter.finish()
        return line

    return announce


def _timer_announcer(app: FastAPI) -> Callable[[Timer], Awaitable[None]]:
    """タイマーの時間が来たら、エヴァの決まったセリフで知らせる係(ADR 0123 PR5)。

    LLM は通さない(すぐ言えるように。会話の途中でも割り込める短い一言)。
    声がオンなら読み上げ、画面へは timer_done で送る(チャットに残し、吹き出しにも出す)。
    """

    async def announce(timer: Timer) -> None:
        registry: CharacterRegistry = app.state.characters
        pack = registry.get(registry.active_id)
        lines = pack.lines if pack else None
        if timer.label:
            line = approval_line(lines, "timer_done", timer.label)
        else:
            line = approval_line(lines, "timer_done_plain", describe_span(timer.seconds))
        spoke = False
        utter = app.state.speech.begin(timer.session_id or "timer")
        if utter:
            utter.say(line, "neutral")
            utter.finish()
            spoke = True
        await app.state.hub.publish(
            {
                "type": "timer_done",
                "timer_id": timer.id,
                "label": timer.label,
                "line": line,
                "spoke": spoke,
            }
        )

    return announce


def _include_routers(app: FastAPI, token: str) -> None:
    guard = make_http_guard(token)
    app.include_router(system.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(chat.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(characters.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(voice.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(stt.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(memory.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(memory_window.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(memory_export.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(knowledge.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(backup.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(affect.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(search.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(approvals.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(connections.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(tools.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(touch.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(proactive.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(reflection.router, prefix="/v1", dependencies=[Depends(guard)])
    app.include_router(stream.router, prefix="/v1")  # WSはハンドラ内でトークン検証
