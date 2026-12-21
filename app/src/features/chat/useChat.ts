import { useCallback, useEffect, useRef, useState } from "react";
import { api, CoreInfo, openStream, StreamEvent } from "../../api/client";
import type { AvatarDirector } from "../avatar/avatarDirector";
import {
  onApprovalAnswer,
  onProactiveAnswer,
  onTouch,
  type CoreEmotion,
} from "../avatar/cueChannel";
import { answerBody, type ApprovalAnswer, type ApprovalView } from "../approval/approval";
import type { VoicePlayer } from "../voice/voicePlayer";
import { publishStt, type SttEvent } from "../voice/voiceInput";
import type { ConversationFollower } from "../voice/conversationFollow";
import { Msg, Searching } from "./types";
import { notifyOs } from "../proactive/proactive";
import { isTauri } from "../settings/shellSettings";

/**
 * 返事の時間を画面側でも測る(開発版だけ。「返事が遅い」の原因の計測)。
 * コアは段階ごとの時間を観測ログに残しているが、WebSocket で届いてから画面に描かれるまでは
 * コアからは見えない。そこで、送信ボタンを押してからの時間を開発者ツールのコンソールに出す。
 * 配布版(npm run build)では import.meta.env.DEV が false になり、何もしない。
 */
type TurnClock = { sentAt: number; firstToken?: number; firstAudio?: number };

function logTiming(clock: TurnClock | null, what: string): void {
  if (!import.meta.env.DEV || !clock) return;
  const ms = Math.round(performance.now() - clock.sentAt);
  console.info(`[返事の時間] ${what}: 送信から ${ms}ms`);
}

/**
 * 会話状態: WSイベント(token / message_done / notice / 検索の知らせ)の購読と送信。
 * 他セッション由来のイベントは session_id で除外する。
 */
export function useChat(
  core: CoreInfo | null,
  player: VoicePlayer,
  director: AvatarDirector,
  /** 会話モード(声の返事のあとに続けて聞く)。無ければ使わない */
  follower?: ConversationFollower,
) {
  const [msgs, setMsgs] = useState<Msg[]>([]);
  // ネット検索の最中か(ADR 0119)。null なら検索していない
  const [searching, setSearching] = useState<Searching | null>(null);
  // 待っている承認(ADR 0123)。null なら無い。カードはチャット窓、吹き出しはアバター窓へ
  const [approval, setApproval] = useState<ApprovalView | null>(null);
  const approvalRef = useRef<ApprovalView | null>(null);
  const sessionRef = useRef<string | null>(null);
  // いまのターンの計測(送信した時刻と、最初の字・最初の声が届いた時刻)
  const clockRef = useRef<TurnClock | null>(null);
  // 「送る前に確かめる」で聞き取った文。入力欄に入れる(n は同じ文が続いても入れ直すための番号)
  const [draft, setDraft] = useState<{ text: string; n: number } | null>(null);

  /** 承認のカードと吹き出しを出す / 消す */
  const showApproval = useCallback(
    (view: ApprovalView | null) => {
      approvalRef.current = view;
      setApproval(view);
      director.approval(
        view && {
          approvalId: view.approval_id,
          say: view.say,
          risk: view.risk,
          allowSession: view.allow_session,
        },
      );
    },
    [director],
  );

  /**
   * 声で話す(ADR 0125)。聞いている様子は入力欄・歯車・アバターへ配り、
   * 聞き取った文はチャットに「マスターの発言」として足す(コアがもう会話に送っている)。
   * マイクテスト(test)の回は歯車だけが見る
   */
  const handleStt = useCallback(
    (e: SttEvent) => {
      publishStt(e);
      if (e.test) return;
      director.mic(e);
      if (e.state === "listening") follower?.cancel(); // 自分で話し始めた
      if (e.state === "text" && e.sent) follower?.voiceSent();
      if (e.state === "text" && e.text) {
        if (e.sent) {
          if (e.session_id) sessionRef.current = e.session_id;
          player.stop();
          director.startTurn(true);
          clockRef.current = { sentAt: performance.now() };
          setMsgs((prev) => [...prev, { role: "user", text: e.text ?? "", voice: true }]);
        } else {
          // 送る前に確かめる: 入力欄に入れて、マスターが直して送る
          setDraft((d) => ({ text: e.text ?? "", n: (d?.n ?? 0) + 1 }));
        }
      } else if (e.state === "empty") {
        setMsgs((prev) => [...prev, { role: "system", text: "うまく聞き取れませんでした。" }]);
      } else if (e.state === "idle" && e.reason === "no_speech" && !e.follow) {
        // 会話モードで続けて聞いた回(follow)は、話さなくても黙って終える(やりとりの終わり)
        setMsgs((prev) => [
          ...prev,
          { role: "system", text: "話し声が聞こえなかったので、聞くのをやめました。" },
        ]);
      } else if (e.state === "error") {
        setMsgs((prev) => [...prev, { role: "assistant", text: `⚠ 声で話せません: ${e.message}` }]);
      }
    },
    [director, player, follower],
  );

  useEffect(() => {
    if (!core) return;
    return openStream(core, (e: StreamEvent) => {
      if (e.type === "token") {
        // 送信直後は session_id 未確定(POST応答前)なので null の間は受け入れる
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        const clock = clockRef.current;
        if (clock && clock.firstToken === undefined) {
          clock.firstToken = performance.now();
          logTiming(clock, "最初の字が届いた");
          // 次の描画のあと = 画面に字が見えた時刻。届いた時刻との差が画面側の遅れ
          requestAnimationFrame(() => logTiming(clock, "最初の字が画面に出た"));
        }
        director.token(e.delta);
        setMsgs((prev) => {
          const last = prev[prev.length - 1];
          if (last?.role === "assistant" && last.pending) {
            return [...prev.slice(0, -1), { ...last, text: last.text + e.delta }];
          }
          return [...prev, { role: "assistant", text: e.delta, pending: true }];
        });
      } else if (e.type === "message_done") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        logTiming(clockRef.current, "返事の文字が出そろった");
        director.messageDone();
        follower?.messageDone();
        setMsgs((prev) =>
          prev.map((m, i) => (i === prev.length - 1 ? { ...m, pending: false } : m)),
        );
      } else if (e.type === "audio_done") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        follower?.audioFinished(); // このターンの読み上げは作り終わった(鳴り終わりは画面の再生で見る)
      } else if (e.type === "audio_chunk") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        const clock = clockRef.current;
        if (clock && clock.firstAudio === undefined) {
          clock.firstAudio = performance.now();
          logTiming(clock, "最初の声が届いた");
        }
        director.audioArrived();
        player.enqueue(e);
      } else if (e.type === "mood") {
        // 気分はセッションに関係なく届く(待機中の顔・うとうと)
        director.mood(e.avatar, e.idle_face, e.idle_face_strength);
      } else if (e.type === "emotion") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        director.emotion(e.emotion);
      } else if (e.type === "gesture") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        director.gesture(e.gesture, e.source);
      } else if (e.type === "tool_started") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        // 検索を始めた。決まった一言をアバターの吹き出しへ(声がオンならコアが読み上げる)
        setSearching({ query: e.query, url: e.url });
        director.searching(e.say);
        director.panelSearchStarted(e.tool_id, e.query, e.url);
      } else if (e.type === "tool_finished") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        setSearching(null);
        director.panelSearchFinished(e.tool_id, e.status === "ok");
        if (e.status === "error") {
          // 失敗の理由は小さなお知らせで。エヴァ自身も返答で「調べられなかった」と言う
          setMsgs((prev) => [
            ...prev,
            { role: "system", text: `検索できませんでした: ${e.error ?? "理由不明"}` },
          ]);
        }
      } else if (e.type === "sources") {
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        // 出典は返答の文字が流れ終わったあと・message_done の前に届く。いま流している返答に付ける
        const set = { query: e.query, tool_id: e.tool_id, sources: e.sources };
        director.panelSources(e.tool_id, e.sources);
        setMsgs((prev) => {
          const i = prev.length - 1;
          if (prev[i]?.role !== "assistant") return prev;
          return [...prev.slice(0, i), { ...prev[i], sources: set }];
        });
      } else if (e.type === "approval_required") {
        // 承認のお願い。どのセッションの道具でも出す(許可するのはマスター1人なので)
        showApproval(e);
      } else if (e.type === "approval_resolved") {
        if (approvalRef.current?.approval_id === e.approval_id) showApproval(null);
      } else if (e.type === "touch_reply") {
        // 触れ合いの一言の差し替え。会話のログには出さず、アバターの吹き出しだけ(声なら lipsync 側)
        if (e.session_id && sessionRef.current && e.session_id !== sessionRef.current) return;
        director.touchReply(e.line, e.face, e.spoke);
      } else if (e.type === "stt") {
        handleStt(e);
      } else if (e.type === "timer_done") {
        // タイマーの知らせ。エヴァの発言としてチャットに残し、声で読まないときは吹き出しにも出す
        setMsgs((prev) => [...prev, { role: "assistant", text: e.line }]);
        director.touchReply(e.line, null, e.spoke);
        director.panelTimerDone(e.timer_id);
      } else if (e.type === "tool_result") {
        // 道具を使った。アバター窓の浮かぶパネルに「何をしたか」を出す(タイマーは残り時間)
        if (sessionRef.current && e.session_id !== sessionRef.current) return;
        director.panelToolResult(e.what, e.ok, e.timer);
      } else if (e.type === "proactive") {
        // エヴァから話しかけた(ADR 0124)。コアが会話に保存済みなので、チャットに足し、
        // アバターには表情と「返事する」「あとで」つきの吹き出しを出す
        setMsgs((prev) => [...prev, { role: "assistant", text: e.line }]);
        director.touchReply(null, e.face, e.spoke);
        director.proactive({ logId: e.log_id, say: e.line });
        if (e.notify && isTauri()) void notifyOs(e.character_name, e.line).catch(() => {});
      } else if (e.type === "notice") {
        setSearching(null);
        // 生成の失敗(LLM に繋がらない等)では message_done が来ないので、考え中を解く
        if (e.level !== "info") director.cancelWaiting();
        // info はただのお知らせ(小さく中央に)。⚠ は注意が要るもの(warn/error)だけに付ける
        const msg: Msg =
          e.level === "info"
            ? { role: "system", text: e.text }
            : { role: "assistant", text: `⚠ ${e.text}` };
        setMsgs((prev) => [...prev, msg]);
      }
    });
  }, [core, player, director, showApproval, handleStt, follower]);

  // つながったとき・つなぎ直したときに、待っている承認を取り直す(WS の知らせを取りこぼしても答えられる)
  useEffect(() => {
    if (!core) return;
    void api<{ pending: ApprovalView | null }>(core, "/approvals")
      .then((r) => showApproval(r.pending))
      .catch(() => {});
  }, [core, showApproval]);

  /** 承認に答える(カードのボタン・アバター窓の吹き出しのボタン) */
  const answerApproval = useCallback(
    async (a: ApprovalAnswer) => {
      const view = approvalRef.current;
      if (!core || !view || view.approval_id !== a.approvalId) return;
      try {
        await api(core, `/approvals/${a.approvalId}`, {
          method: "POST",
          body: JSON.stringify(answerBody(view, a)),
        });
      } catch {
        // もう閉じていた(時間切れ・別の承認)など。approval_resolved でカードは消える
        setMsgs((prev) => [
          ...prev,
          { role: "system", text: "この承認はもう締め切られていました。" },
        ]);
        showApproval(null);
      }
    },
    [core, showApproval],
  );
  // アバター窓の吹き出しのボタンから
  useEffect(() => onApprovalAnswer((r) => void answerApproval(r)), [answerApproval]);

  // 声かけの吹き出しのボタン(ADR 0124)。「あとで」はコアに伝えて、しばらく話しかけないようにする。
  // 「返事する」はアバター窓がチャットを開くので、ここでは吹き出しを消すだけ
  useEffect(() => {
    if (!core) return;
    return onProactiveAnswer((a) => {
      director.proactive(null);
      if (a.action !== "later") return;
      void api(core, "/proactive/snooze", {
        method: "POST",
        body: JSON.stringify({ log_id: a.logId }),
      })
        .then(() =>
          setMsgs((prev) => [
            ...prev,
            { role: "system", text: "しばらく話しかけないようにします。" },
          ]),
        )
        .catch(() => {});
    });
  }, [core, director]);

  // アバターに触れられた(アバター窓から)。コアにセリフと表情をもらい、アバターへ返す(ADR 0120)。
  // 表情と小さな動きはアバター窓がもう出しているので、失敗しても黙って何もしない
  useEffect(() => {
    if (!core) return;
    return onTouch((t) => {
      void api<{ line: string | null; face: CoreEmotion | null; spoke: boolean }>(core, "/touch", {
        method: "POST",
        body: JSON.stringify({
          part: t.part,
          gesture: t.gesture,
          strokes: t.strokes,
          held_ms: Math.round(t.heldMs),
          woke: t.woke,
          voice: t.voice,
          llm: t.llm,
          speaking: director.busy,
          session_id: sessionRef.current,
        }),
      })
        .then((r) => director.touchReply(r.line, r.face, r.spoke))
        .catch(() => {});
    });
  }, [core, director]);

  /** 送信する。search なら、このターンは必ずネット検索する(入力欄の検索ボタン) */
  const send = async (content: string, search = false) => {
    if (!core) return;
    player.stop(); // 話している途中でも、こちらが話しかけたら黙る
    follower?.cancel(); // 打って送ったターンのあとは、続けて聞かない
    director.startTurn(true);
    clockRef.current = { sentAt: performance.now() }; // ここから返事の時間を測る
    setMsgs((prev) => [...prev, { role: "user", text: content }]);
    try {
      const r = await api<{ session_id: string; approval?: string | null }>(core, "/chat", {
        method: "POST",
        body: JSON.stringify({ content, session_id: sessionRef.current, search }),
      });
      if (r.session_id) sessionRef.current = r.session_id;
      // 「はい」「やめて」が承認への答えとして受け取られた。新しいターンは始まらない
      if (r.approval) director.cancelWaiting();
    } catch (e) {
      director.cancelWaiting();
      throw e;
    }
  };

  /** キャラから先に挨拶してもらう(起動時・キャラ切替時)。汎用モードでは何もしない */
  const greet = async () => {
    if (!core) return;
    director.startTurn(false);
    const r = await api<{ session_id: string | null }>(core, "/chat/greet", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionRef.current }),
    });
    if (r.session_id) sessionRef.current = r.session_id;
    else director.cancelWaiting(); // 汎用モードは挨拶しない
  };

  /** キャラ切替時などに新セッションを開始する(仕様 §16.3: 履歴混線防止) */
  const resetSession = () => {
    sessionRef.current = null;
  };

  /** 今の会話の ID(声で話すときに、同じ会話へ続けるためコアへ渡す) */
  const sessionId = useCallback(() => sessionRef.current, []);

  return {
    msgs,
    searching,
    approval,
    answerApproval,
    send,
    greet,
    resetSession,
    sessionId,
    draft,
  } as const;
}
