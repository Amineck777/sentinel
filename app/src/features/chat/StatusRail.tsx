import type { ReactNode } from "react";
import type { VoiceStatus } from "../voice/useVoice";
import { Character, Health } from "./types";

/**
 * ステータスレール(画面上部)はこのアプリの署名的要素:sidecarアーキテクチャの
 * 「CORE(コアプロセス)/LLM(推論サーバ)」というリンク状態の真実をそのまま可視化する。
 */
export function StatusRail(props: {
  coreState: "linked" | "connecting" | "error";
  health: Health | null;
  characters: Character[];
  active: string;
  onSwitchCharacter: (id: string) => void;
  onOpenSettings: () => void;
  onOpenMemory: () => void;
  voice: VoiceStatus | null;
  onToggleVoice: () => void;
  /** ネット検索の最中か(ADR 0119)。最中は LLM の欄に SEARCHING を出す */
  searching?: boolean;
  /** 左上の声のアイコン(ADR 0128。VoiceCore)。ブランド名の左に置く */
  icon?: ReactNode;
  /** PC の様子のリング(ADR 0128 PR3。VitalsRings)。VOICE の右に置く。歯車でオフなら渡さない */
  vitals?: ReactNode;
}) {
  const { coreState, health, characters, active, onSwitchCharacter, onOpenSettings } = props;
  const { onOpenMemory } = props;
  const { voice, onToggleVoice, searching } = props;
  // 声: オフ=灰、オンで VOICEVOX(同梱 CORE かアプリ)が使える=水色、オンなのに使えない=黄
  const voiceState = !voice?.enabled ? "connecting" : voice.available ? "linked" : "offline";
  return (
    <header className="rail">
      {props.icon}
      <span className="brand">SENTINEL</span>
      <span className={`link link--${coreState}`}>
        <i className="dot" /> CORE {coreState === "linked" ? "LINK" : coreState.toUpperCase()}
      </span>
      {/* ネット検索の最中は READY の代わりに SEARCHING(帯の幅を増やさないよう、同じ場所に出す) */}
      <span className={`link link--${health?.llm_reachable ? "linked" : "offline"}`}>
        <i className="dot" /> LLM{" "}
        {searching ? "SEARCHING" : health?.llm_reachable ? "READY" : "OFFLINE"}
      </span>
      {voice && (
        <button
          className={`link link--${voiceState} rail__toggle`}
          onClick={onToggleVoice}
          title={voice.enabled ? "声をオフにする" : "声をオンにする"}
        >
          <i className="dot" /> VOICE{" "}
          {!voice.enabled ? "OFF" : voice.available ? "ON" : "NO ENGINE"}
        </button>
      )}
      {props.vitals}
      <span className="spacer" />
      {/* 右のまとまり(キャラ・記憶・歯車)。幅が足りないときは3つ一緒に次の行の右へ折り返す */}
      <span className="rail__right">
        <label className="char">
          <span>character</span>
          <select value={active} onChange={(e) => onSwitchCharacter(e.target.value)}>
            <option value="none">汎用モード</option>
            {characters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.display_name}
              </option>
            ))}
          </select>
        </label>
        {/* 記憶の窓(キャラと設定の間。記憶の一覧・編集・元に戻す) */}
        <button className="rail__memory" onClick={onOpenMemory} title="記憶の窓を開く">
          <MemoryIcon /> 記憶
        </button>
        <button className="gear" onClick={onOpenSettings} aria-label="設定" title="設定">
          <GearIcon />
        </button>
      </span>
    </header>
  );
}

/** 記憶のアイコン(点と線のつながり = 記憶のグラフ) */
function MemoryIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M6 7l6 4 6-5M12 11l-5 7M12 11l6 6"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
      <circle cx="6" cy="7" r="2.3" fill="currentColor" />
      <circle cx="18" cy="6" r="2.3" fill="currentColor" />
      <circle cx="12" cy="11" r="2.6" fill="currentColor" />
      <circle cx="7" cy="18" r="2.1" fill="currentColor" />
      <circle cx="18" cy="17" r="2.1" fill="currentColor" />
    </svg>
  );
}

/** 歯車アイコン(アイコン集に頼らず、線の SVG で描く) */
function GearIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="3.2" stroke="currentColor" strokeWidth="1.8" />
      <path
        d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1.03 1.56V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1.11-1.56 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-1.56-1.03H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.6 8.94a1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34H9a1.7 1.7 0 0 0 1-1.56V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.56 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V9c.26.6.86 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.65 0-1.25.4-1.51 1Z"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
    </svg>
  );
}
