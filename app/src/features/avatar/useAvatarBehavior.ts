/**
 * アバター窓の「ふるまい」: チャット窓から届く合図(cueChannel・lipsyncChannel)を受けて、
 * 状態・表情・吹き出しを決め、AvatarStage に伝える(ADR 0114 / 学習ノート 07)。
 *
 * 居眠りだけはここで決める: 待機のまま一定時間なにも起きなければ眠り、
 * 合図が来るかクリックされたら慌てて(驚いた顔で)起きる。深夜は早めに眠くなる。
 *
 * 疑似感情の気分(mood の合図、ADR 0118)も待機中の様子に使う:
 * - うとうと(drowsy)・高揚(excited)・眠り(sleeping)は、待機中だけその状態にする
 * - 待機中の顔は「ふつう」ではなく、気分の顔(寂しいときは少し悲しげ、など)に戻す
 */
import {
  GestureGate,
  isGestureName,
  type GestureLevel,
  type GestureSource,
} from "./motion/gestures";
import { useCallback, useEffect, useRef, useState } from "react";
import { onLipsync } from "../voice/lipsyncChannel";
import type { AvatarStage, Emotion } from "./avatarStage";
import {
  onCue,
  sendHello,
  sendTouch,
  type AvatarState,
  type CoreEmotion,
  type CueState,
  type MoodState,
} from "./cueChannel";
import { fitText, fromTriples } from "./lipsync";
import type { TouchPart } from "./touchParts";
import { reactionOf, type TouchGesture } from "./touchReactions";

export type BubbleView =
  | { kind: "text"; text: string; speaking: boolean }
  | { kind: "thinking" }
  | { kind: "error"; text: string }
  | { kind: "sleep" }
  | null;

export type BehaviorOptions = {
  bubble: boolean;
  bubbleSeconds: number;
  emotionStrength: number;
  /** 0 なら居眠りしない */
  sleepMinutes: number;
  /** 触れたときのセリフを読み上げるか(歯車の設定。コアへそのまま渡す) */
  touchVoice: boolean;
  /** 触れたときに、ときどき LLM の一言を使うか(同上) */
  touchLlm: boolean;
  /** 会話の仕草の量(歯車の「仕草の量」。ADR 0121) */
  gestureLevel: GestureLevel;
};

/** コアの感情の名前 → VRM の表情。怒りは落ち着いたキャラに合わせてさらに弱める */
const TO_VRM: Record<CoreEmotion, { name: Emotion; scale: number }> = {
  neutral: { name: "neutral", scale: 1 },
  joy: { name: "happy", scale: 1 },
  fun: { name: "relaxed", scale: 1 },
  sorrow: { name: "sad", scale: 1 },
  angry: { name: "angry", scale: 0.7 },
  surprised: { name: "surprised", scale: 1 },
};
const isCoreEmotion = (e: unknown): e is CoreEmotion => typeof e === "string" && e in TO_VRM;

/** 話し終えて待機に戻ってから、表情をふつうに戻すまで */
const EMOTION_RESET_MS = 5000;
/** 深夜(0〜5 時)はこの分数で眠くなる(設定の分数のほうが短ければそちら) */
const NIGHT_SLEEP_MINUTES = 3;

export function useAvatarBehavior(stage: () => AvatarStage | null, options: BehaviorOptions) {
  const { bubble: bubbleOn, sleepMinutes } = options;
  const [base, setBase] = useState<CueState>("idle");
  // 疑似感情の気分(コアから。キャラなし・疑似感情オフなら届かず、ふつうの待機のまま)
  const [moodState, setMoodState] = useState<MoodState | null>(null);
  const idleFace = useRef<{ face: CoreEmotion; strength: number }>({
    face: "neutral",
    strength: 0,
  });
  const lastEmotionAt = useRef(0);
  // 合図の中から今の状態を読むため(購読し直さずに済むように)
  const baseRef = useRef<CueState>("idle");
  const [detail, setDetail] = useState<string | undefined>();
  const [asleep, setAsleep] = useState(false);
  const [text, setText] = useState<{ text: string; speaking: boolean } | null>(null);

  const lastActivity = useRef(0);
  const textTimer = useRef<number | undefined>(undefined);
  const resetTimer = useRef<number | undefined>(undefined);
  const wakeTimer = useRef<number | undefined>(undefined);
  // 最新の設定をイベントの中から読むため(購読し直さずに済むように)
  const opts = useRef(options);
  // 会話の仕草を出しすぎないための門番(量・間隔・1 ターンの上限。motion/gestures.ts)
  const gestureGate = useRef(new GestureGate());
  useEffect(() => {
    opts.current = options;
  });
  const asleepRef = useRef(false);

  /** 仕草を門番に通して、通れば動かす。動かしたら true(文の切れ目のうなずきを重ねないため) */
  const tryGesture = useCallback(
    (name: string, source: GestureSource): boolean => {
      const gate = gestureGate.current;
      gate.level = opts.current.gestureLevel;
      if (!isGestureName(name) || !gate.allow(name, source, performance.now() / 1000)) return false;
      const st = stage();
      if (!st) return false;
      st.playGesture(name);
      return true;
    },
    [stage],
  );

  const applyEmotion = useCallback(
    (e: CoreEmotion) => {
      const { name, scale } = TO_VRM[e];
      stage()?.setEmotion(name, opts.current.emotionStrength * scale);
      window.clearTimeout(resetTimer.current);
      lastEmotionAt.current = Date.now();
    },
    [stage],
  );

  /** 待機中の顔(気分の顔)に戻す。気分が無ければ「ふつう」 */
  const applyIdleFace = useCallback(() => {
    const { face, strength } = idleFace.current;
    const { name, scale } = TO_VRM[face];
    if (face === "neutral" || strength <= 0) stage()?.setEmotion("neutral", 1);
    else stage()?.setEmotion(name, opts.current.emotionStrength * scale * strength);
  }, [stage]);

  const showText = useCallback((value: string, speaking: boolean, holdMs: number) => {
    if (!opts.current.bubble) return;
    setText({ text: value, speaking });
    window.clearTimeout(textTimer.current);
    textTimer.current = window.setTimeout(() => setText(null), holdMs);
  }, []);

  /**
   * 何か起きた。眠っていたら慌てて起きる。
   * gently のときは(撫でで起こされた)驚かず、目を細めたままゆっくり起きる
   */
  const touch = useCallback(
    (gently = false) => {
      lastActivity.current = Date.now();
      if (!asleepRef.current) return;
      asleepRef.current = false;
      setAsleep(false);
      const st = stage();
      if (gently) {
        st?.setEmotion("relaxed", 0.7);
        window.clearTimeout(wakeTimer.current);
        return;
      }
      st?.setEmotion("surprised", 0.6);
      window.clearTimeout(wakeTimer.current);
      wakeTimer.current = window.setTimeout(() => st?.setEmotion("neutral", 1), 1200);
    },
    [stage],
  );

  /** 合図やクリックで起こされた。気分でうとうと・眠っていても起きる(次の気分の知らせまで) */
  const wakeUp = useCallback(
    (gently = false) => {
      touch(gently);
      setMoodState((m) => (m === "sleeping" || m === "drowsy" ? null : m));
    },
    [touch],
  );

  // 触れ合い(アバターに触れる機能)。最後に触れた部位と押し方は調整パネルに出す
  const [lastTouch, setLastTouch] = useState<{ part: TouchPart; gesture: TouchGesture } | null>(
    null,
  );
  const touchTimer = useRef<number | undefined>(undefined);

  /**
   * 触れられた。部位 × 押し方の表(touchReactions.ts)から表情と小さな動きを出し、
   * しばらくしたら待機中の顔へ戻す。"stroking" は撫でている最中(往復ごとに呼ばれる)。
   * 押し方が決まったら(stroking 以外)、チャット窓を通してコアへ知らせ、セリフをもらう
   */
  const touched = useCallback(
    (
      part: TouchPart,
      gesture: TouchGesture | "stroking",
      info: { strokes: number; heldMs: number } = { strokes: 0, heldMs: 0 },
    ) => {
      const soft = gesture !== "tap";
      const woke = asleepRef.current;
      wakeUp(soft);
      if (gesture !== "stroking") {
        const { touchVoice: voice, touchLlm: llm } = opts.current;
        sendTouch({ part, gesture, ...info, woke, voice, llm });
      }
      const st = stage();
      st?.setPetting(gesture === "stroking");
      if (gesture !== "stroking") setLastTouch({ part, gesture });
      const r = reactionOf(part, gesture);
      if (!st || !r) return;
      st.setEmotion(r.face, opts.current.emotionStrength * r.weight);
      if (r.motion) st.playMotion(r.motion);
      // 会話の表情と同じく、見せ終えたら待機中の顔へ戻す(会話中なら会話の表情に任せる)
      lastEmotionAt.current = Date.now();
      window.clearTimeout(touchTimer.current);
      touchTimer.current = window.setTimeout(() => {
        st.setPetting(false);
        if (baseRef.current === "idle") applyIdleFace();
      }, r.holdMs);
    },
    [stage, wakeUp, applyIdleFace],
  );

  // チャット窓からの合図
  useEffect(
    () =>
      onCue((cue) => {
        if (cue.kind === "mood") {
          // 気分は会話の出来事ではないので、居眠りの時間を数え直さない(touch しない)
          idleFace.current = { face: cue.face, strength: cue.strength };
          setMoodState(cue.avatar);
          // 待機中で、文ごとの表情を見せ終えていれば、すぐ気分の顔へ
          if (baseRef.current === "idle" && Date.now() - lastEmotionAt.current > EMOTION_RESET_MS)
            applyIdleFace();
          return;
        }
        wakeUp();
        const st = stage();
        if (cue.kind === "state") {
          setBase(cue.state);
          setDetail(cue.detail);
          // 送信して考え始めたら、新しいターン(仕草の 1 ターンの上限を数え直す)
          if (cue.state === "thinking") gestureGate.current.newTurn();
        } else if (cue.kind === "nod") {
          st?.nod();
        } else if (cue.kind === "gesture") {
          tryGesture(cue.gesture, cue.source);
        } else if (cue.kind === "emotion") {
          applyEmotion(cue.emotion);
        } else if (cue.kind === "bubble") {
          const s = opts.current.bubbleSeconds;
          // 長い返事は読む時間を少し足す(1 文字 0.05 秒、最大 +10 秒)
          const hold = cue.final ? s * 1000 + Math.min(10_000, cue.text.length * 50) : 60_000;
          showText(cue.text, false, hold);
        }
      }),
    [stage, wakeUp, applyEmotion, applyIdleFace, showText, tryGesture],
  );

  // 声に合わせた口パク・吹き出し・表情・文の切れ目のうなずき
  useEffect(
    () =>
      onLipsync((msg) => {
        const st = stage();
        if (!st) return;
        if (msg.kind === "stop") {
          st.stopSpeaking();
          return;
        }
        wakeUp();
        st.speakTimeline(msg.visemes ? fromTriples(msg.visemes) : fitText(msg.text, msg.duration));
        // この文の仕草(ADR 0121)。出せたらそれを優先し、出せなかった文だけ切れ目でうなずく
        const played = msg.gesture ? tryGesture(msg.gesture, msg.gestureSource ?? "guess") : false;
        if (!played) st.nod();
        if (isCoreEmotion(msg.emotion)) applyEmotion(msg.emotion);
        showText(msg.text, true, (msg.duration + opts.current.bubbleSeconds) * 1000);
      }),
    [stage, wakeUp, applyEmotion, showText, tryGesture],
  );

  // 開いたら、チャット窓に今の状態を聞く。居眠りまでの時間もここから数える
  useEffect(() => {
    lastActivity.current = Date.now();
    sendHello();
  }, []);

  // 待機に戻ったら、しばらくして表情を待機中の顔(気分の顔。無ければふつう)に戻す
  useEffect(() => {
    baseRef.current = base;
    if (base !== "idle") return;
    resetTimer.current = window.setTimeout(applyIdleFace, EMOTION_RESET_MS);
    return () => window.clearTimeout(resetTimer.current);
  }, [base, applyIdleFace]);

  // 居眠りの判定(10 秒ごと)
  useEffect(() => {
    if (sleepMinutes <= 0) {
      touch();
      return;
    }
    const id = window.setInterval(() => {
      if (base !== "idle") return;
      const hour = new Date().getHours();
      const minutes = hour < 5 ? Math.min(sleepMinutes, NIGHT_SLEEP_MINUTES) : sleepMinutes;
      if (Date.now() - lastActivity.current >= minutes * 60_000 && !asleepRef.current) {
        asleepRef.current = true;
        setAsleep(true);
      }
    }, 10_000);
    return () => window.clearInterval(id);
  }, [base, sleepMinutes, touch]);

  // 状態が動いたら(待機以外)起きている扱い
  useEffect(() => {
    if (base !== "idle") touch();
  }, [base, touch]);

  useEffect(
    () => () => {
      window.clearTimeout(textTimer.current);
      window.clearTimeout(resetTimer.current);
      window.clearTimeout(wakeTimer.current);
      window.clearTimeout(touchTimer.current);
    },
    [],
  );

  // 待機中の様子: 居眠り(操作が無い時間)> 気分(眠り・うとうと・高揚)> ふつうの待機
  const state: AvatarState = base !== "idle" ? base : asleep ? "sleeping" : (moodState ?? "idle");
  useEffect(() => stage()?.setState(state), [stage, state]);

  let bubble: BubbleView = null;
  if (state === "error") bubble = { kind: "error", text: detail ?? "接続できません。" };
  else if (text) bubble = { kind: "text", ...text };
  else if (state === "thinking") bubble = { kind: "thinking" };
  else if (state === "sleeping") bubble = { kind: "sleep" };
  if (!bubbleOn && bubble?.kind !== "error") bubble = null;

  /** 試験パネル用: すぐ居眠りする */
  const sleepNow = useCallback(() => {
    asleepRef.current = true;
    setAsleep(true);
  }, []);

  return { state, bubble, touch: wakeUp, touched, lastTouch, sleepNow } as const;
}
