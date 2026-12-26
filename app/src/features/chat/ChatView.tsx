import { useCallback, useEffect, useRef, useState } from "react";
import { AvatarDirector } from "../avatar/avatarDirector";
import { useVoice } from "../voice/useVoice";
import { pressMicButton, useVoiceKey } from "../voice/voiceKey";
import { micAvailable, useMicView, useSttStatus } from "../voice/voiceInput";
import { MicStatus } from "../voice/MicStatus";
import { ConversationFollower } from "../voice/conversationFollow";
import { api } from "../../api/client";
import { onVoiceToggle } from "../avatar/cueChannel";
import { VoicePlayer } from "../voice/voicePlayer";
import { SettingsPanel } from "../settings/SettingsPanel";
import { isTauri } from "../settings/shellSettings";
import { ApprovalCard } from "../approval/ApprovalCard";
import { BackupNotice } from "../backup/BackupNotice";
import { Composer } from "./Composer";
import { MessageLog } from "./MessageLog";
import { StatusRail } from "./StatusRail";
import { useChat } from "./useChat";
import { useCore } from "./useCore";
import { usePresence } from "./usePresence";
import { useSplashFinished } from "../splash/useSplashFinished";
import { KeyHelp } from "../keys/KeyHelp";
import { useWindowKeys } from "../keys/useWindowKeys";
import { saveLastTab } from "../settings/tabs";
import { VoiceCore } from "./VoiceCore";
import type { CueState } from "../avatar/cueChannel";
import { useAppliedTheme } from "../../theme/theme";
import { DEFAULT_SHELL_SETTINGS, useShellSettings } from "../settings/shellSettings";
import { useVitals } from "../vitals/useVitals";
import { VitalsRings } from "../vitals/VitalsRings";

/** チャット画面。状態は useCore(接続・キャラ)と useChat(会話)に分離。 */
export function ChatView() {
  const { core, coreState, ready, health, characters, active, activateCharacter } = useCore();
  // 音を鳴らす係は画面に1つだけ(再描画で作り直さない)
  const [player] = useState(() => new VoicePlayer());
  // アバターの状態を決めてアバター窓へ送る係(これも画面に1つだけ)
  const [director] = useState(() => new AvatarDirector());
  // 会話モード(ADR 0125 PR5)。声の返事を言い終えたら続けて聞く(設定は下の configure で渡す)
  const [follower] = useState(
    () =>
      new ConversationFollower({
        playing: () => player.isPlaying,
        setTimer: (fn, ms) => window.setTimeout(fn, ms),
        clearTimer: (id) => window.clearTimeout(id),
      }),
  );
  const { msgs, searching, approval, answerApproval, send, greet, resetSession, sessionId, draft } =
    useChat(core, player, director, follower);
  const voice = useVoice(core, active, player);
  // マスターの様子(操作の有無・全画面)を30秒ごとにコアへ。エヴァから話しかけるきっかけに使う
  usePresence(core);
  // 声で話すキー(既定 Alt+Q)。押したらエヴァの声を止めて聞き始める(ADR 0125 PR3)
  const stopVoice = useCallback(() => player.stop(), [player]);
  const voiceKeyError = useVoiceKey(core, stopVoice, sessionId);
  // 入力欄のマイクボタンとアバターのメニュー「声で話す」(PR4)。モデルが無い・歯車でオフなら出さない
  const stt = useSttStatus(core);
  const mic = useMicView();
  const [micError, setMicError] = useState<string | null>(null);
  // ボタンの処理から「今の様子」を読むため、描画のあとで覚えておく
  const micRef = useRef(mic);
  useEffect(() => {
    micRef.current = mic;
  }, [mic]);
  const pressMic = useCallback(() => {
    if (!core) return;
    setMicError(null);
    pressMicButton(core, micRef.current.state, sessionId, stopVoice).catch((e: unknown) =>
      setMicError(e instanceof Error ? e.message : String(e)),
    );
  }, [core, sessionId, stopVoice]);
  useEffect(() => onVoiceToggle(pressMic), [pressMic]);

  useEffect(
    () =>
      player.onActivity((playing) => {
        director.audioActivity(playing);
        follower.audio(playing);
      }),
    [player, director, follower],
  );
  useEffect(() => () => director.dispose(), [director]);

  // テーマ(ADR 0128)。歯車で変えると、この窓の <html> の印がすぐ付け替わる
  const theme = useAppliedTheme();
  // PC の様子(ADR 0128 PR3)。歯車「見た目 → PC の様子を出す」がオンの間だけコアに聞く。
  // ブラウザ開発(設定が届かない)では既定値(オン)で動く
  const { settings: shell } = useShellSettings();
  const vitals = useVitals(core, (shell ?? DEFAULT_SHELL_SETTINGS).vitalsVisible);
  // 左上の声のアイコン: 状態は演出係(アバターと同じ判定)から、声の大きさは
  // 話している間は鳴らしている音から、聞いている間はマイクの音量から取る
  const [evaState, setEvaState] = useState<CueState>("idle");
  useEffect(() => director.onState(setEvaState), [director]);
  const micLevelRef = useRef(0);
  useEffect(() => {
    micLevelRef.current = mic.state === "listening" ? mic.level : 0;
  }, [mic]);
  const voiceLevel = useCallback(
    () => (evaState === "listening" ? micLevelRef.current : player.level()),
    [evaState, player],
  );

  // 繋がらないときはアバターが「困り」の顔をする
  const connectionError =
    coreState === "error"
      ? "コアに接続できません。"
      : health && !health.llm_reachable
        ? "LLM(Ollama)に接続できません。"
        : null;
  useEffect(() => director.setConnectionError(connectionError), [director, connectionError]);
  const voiceExpected = !!voice.status?.enabled && !!voice.status.available;
  useEffect(() => director.setVoiceExpected(voiceExpected), [director, voiceExpected]);
  // 会話モードが使う値を、描画のあとで渡し直す
  const conversation = micAvailable(stt.status) && !!stt.status?.settings.conversation;
  useEffect(
    () =>
      follower.configure({
        enabled: conversation,
        voiceExpected,
        listen: () => {
          if (!core) return;
          // 話さなければコアが8秒で黙って取りやめる(follow の回は「聞こえません」を出さない)
          void api(core, "/stt/listen", {
            method: "POST",
            body: JSON.stringify({ mode: "toggle", follow: true, session_id: sessionId() }),
          }).catch(() => {}); // マイクが使えないなど。会話モードの失敗は黙っておく
        },
      }),
    [follower, conversation, voiceExpected, core, sessionId],
  );
  const [settingsOpen, setSettingsOpen] = useState(false);
  // キー一覧(Ctrl+/・F1。ADR 0126 PR4)
  const [helpOpen, setHelpOpen] = useState(false);

  // 起動したら、キャラから先に挨拶する(1回だけ。汎用モードではコアが何もしない)。
  // 起動画面(ADR 0127)を出している間は待ち、アバターとチャットが出てから話し始める
  const splashFinished = useSplashFinished();
  const greetedRef = useRef(false);
  useEffect(() => {
    if (!ready || !splashFinished || greetedRef.current) return;
    greetedRef.current = true;
    void greet();
  }, [ready, splashFinished, greet]);

  // トレイの「設定…」からも開けるようにする
  useEffect(() => {
    if (!isTauri()) return;
    let unlisten: (() => void) | undefined;
    let cancelled = false;
    void import("@tauri-apps/api/event").then(({ listen }) =>
      listen("settings://open", () => setSettingsOpen(true)).then((u) => {
        if (cancelled) u();
        else unlisten = u;
      }),
    );
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);

  // アバター窓の Ctrl+/ と右クリック「キー一覧」(アバター窓は小さいので、一覧はこの窓で出す)
  useEffect(() => {
    if (!isTauri()) return;
    let unlisten: (() => void) | undefined;
    let cancelled = false;
    void import("@tauri-apps/api/event").then(({ listen }) =>
      listen("keys://open", () => setHelpOpen(true)).then((u) => {
        if (cancelled) u();
        else unlisten = u;
      }),
    );
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);

  /** 記憶の窓を開く。Tauri ではシェルの3つ目の窓、ブラウザ開発では別タブ */
  const openMemoryWindow = async () => {
    if (isTauri()) {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("open_memory");
    } else {
      window.open("/memory.html", "sentinel-memory");
    }
  };

  // 窓の中のキー(ADR 0126 PR4)。どのキーが何かは keys/keymap.ts の表
  useWindowKeys("chat", {
    help: () => setHelpOpen((v) => !v),
    settings: () => {
      setHelpOpen(false);
      setSettingsOpen((v) => !v);
    },
    memory: () => void openMemoryWindow(),
    focusInput: () => document.querySelector<HTMLTextAreaElement>(".composer textarea")?.focus(),
    // 開いているものを閉じる。何も開いていなければエヴァの声を止める(窓は隠さない)
    escape: () => {
      if (helpOpen) setHelpOpen(false);
      else if (settingsOpen) setSettingsOpen(false);
      else {
        player.stop();
        follower.cancel();
      }
    },
  });

  const switchCharacter = async (id: string) => {
    player.stop();
    follower.cancel();
    await activateCharacter(id);
    resetSession(); // キャラ切替時は新セッション(仕様 §16.3)
    await greet(); // 切り替えたキャラから挨拶する
  };

  return (
    <div className="shell">
      <StatusRail
        coreState={coreState}
        health={health}
        characters={characters}
        active={active}
        onSwitchCharacter={(id) => void switchCharacter(id)}
        onOpenSettings={() => setSettingsOpen(true)}
        onOpenMemory={() => void openMemoryWindow()}
        voice={voice.status}
        onToggleVoice={() => voice.status && void voice.setEnabled(!voice.status.enabled)}
        searching={!!searching}
        icon={<VoiceCore state={evaState} level={voiceLevel} motion={theme.motion} />}
        vitals={vitals && <VitalsRings vitals={vitals} />}
      />
      {/* バックアップが何日も取れていない・記憶を戻した、の知らせ(ADR 0131)。ふだんは何も出ない */}
      <BackupNotice core={core} refresh={settingsOpen} />
      <MessageLog msgs={msgs} searching={searching} />
      {approval && (
        <ApprovalCard
          key={approval.approval_id}
          view={approval}
          onAnswer={(a) => void answerApproval(a)}
        />
      )}
      {/* 声で話す: 聞いている様子と、キー・ボタンの失敗(マイクが無い・モデルが無いなど) */}
      <MicStatus mic={mic} error={micError ?? voiceKeyError} />
      <Composer
        mic={micAvailable(stt.status) ? mic : null}
        onMic={pressMic}
        draft={draft}
        disabled={!core}
        onSend={(content, search) => void send(content, search)}
        onTypingChange={(typing) => director.setTyping(typing)}
      />
      {helpOpen && (
        <KeyHelp
          onClose={() => setHelpOpen(false)}
          onChangeKeys={() => {
            // 歯車を「キー操作と窓」のタブで開く(歯車は前回のタブを開くので、先に書いておく)
            saveLastTab("keys");
            setHelpOpen(false);
            setSettingsOpen(true);
          }}
        />
      )}
      {settingsOpen && (
        <SettingsPanel
          onClose={() => setSettingsOpen(false)}
          coreState={coreState}
          health={health}
          voice={voice}
          characterName={characters.find((c) => c.id === active)?.display_name ?? "汎用モード"}
        />
      )}
    </div>
  );
}
