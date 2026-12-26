/**
 * 右上のギアから開く設定画面(ADR 0126 PR1 でタブ式に整理)。
 *
 * 左にタブ 6 つ(見た目・動き・声・〇〇の行動・キー操作と窓・情報)、右にその中身を出す。
 * 窓が狭いとき(560px 未満)はタブを上に横並びで出す(CSS)。開いたときは前回のタブを開く。
 * どの欄がどのタブかはここで決める。各欄の中身と保存のしかたは、それぞれの Section が持つ。
 * Esc で閉じるのはチャット窓のキーの処理(ChatView の useWindowKeys)が受け持つ。
 */
import { useRef, useState, type ReactNode } from "react";
import "./settings.css";
import type { Health } from "../chat/types";
import { BackupSection } from "../backup/BackupSection";
import { SearchSection } from "../search/SearchSection";
import { ToolsSection } from "../tools/ToolsSection";
import { ProactiveSection } from "../proactive/ProactiveSection";
import { MemoryExportSection } from "../memory/MemoryExportSection";
import { ReflectionSection } from "../reflection/ReflectionSection";
import { VoiceSection } from "../voice/VoiceSection";
import { VoiceInputSection } from "../voice/VoiceInputSection";
import type { Voice } from "../voice/useVoice";
import { AffectResetSection } from "./AffectResetSection";
import { InfoTab } from "./InfoTab";
import { KeysTab } from "./KeysTab";
import { LookTab } from "./LookTab";
import { MotionTab } from "./MotionTab";
import { StartupSection } from "./StartupSection";
import { isTauri, useShellSettings } from "./shellSettings";
import {
  loadLastTab,
  nextTab,
  saveLastTab,
  SETTINGS_TABS,
  tabLabel,
  type SettingsTabId,
} from "./tabs";

export function SettingsPanel(props: {
  onClose: () => void;
  coreState: "linked" | "connecting" | "error";
  health: Health | null;
  voice: Voice;
  characterName: string;
}) {
  const { onClose, coreState, health, voice, characterName } = props;
  const { settings, error, change } = useShellSettings();
  const [tab, setTab] = useState<SettingsTabId>(() => loadLastTab());
  const tabRefs = useRef<Partial<Record<SettingsTabId, HTMLButtonElement | null>>>({});
  const bodyRef = useRef<HTMLDivElement>(null);

  const select = (id: SettingsTabId, focus = false) => {
    setTab(id);
    saveLastTab(id);
    // タブを替えたら中身は先頭から見せる(前のタブのスクロール位置を引きずらない)
    bodyRef.current?.scrollTo({ top: 0 });
    if (focus) tabRefs.current[id]?.focus();
  };

  const current = SETTINGS_TABS.find((t) => t.id === tab) ?? SETTINGS_TABS[0];
  // コアにつながっていないときは、コアが要るタブの上に1つだけ知らせを出す
  // (以前は欄ごとに赤いエラー文が並んで読みにくかった)
  const coreOffline = current.core && coreState !== "linked";

  return (
    <div className="settings-backdrop" onMouseDown={onClose}>
      <aside
        className="settings"
        role="dialog"
        aria-label="設定"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <header className="settings__head">
          <h1>設定</h1>
          <button className="settings__close" onClick={onClose} aria-label="閉じる">
            ×
          </button>
        </header>

        <div className="settings__layout">
          <nav
            className="settings__tabs"
            role="tablist"
            aria-label="設定の分類"
            aria-orientation="vertical"
          >
            {SETTINGS_TABS.map((t) => (
              <button
                key={t.id}
                ref={(el) => (tabRefs.current[t.id] = el)}
                id={`settings-tab-${t.id}`}
                role="tab"
                aria-selected={t.id === tab}
                aria-controls="settings-body"
                // 選んでいるタブだけ Tab キーで止まり、タブの間は矢印で移る(よくあるタブの作法)
                tabIndex={t.id === tab ? 0 : -1}
                className={`settings__tab${t.id === tab ? " settings__tab--on" : ""}`}
                onClick={() => select(t.id)}
                onKeyDown={(e) => {
                  const to = nextTab(tab, e.key);
                  if (to) {
                    e.preventDefault();
                    select(to, true);
                  }
                }}
              >
                {tabLabel(t.id, characterName)}
              </button>
            ))}
          </nav>

          <div
            ref={bodyRef}
            id="settings-body"
            className="settings__body"
            role="tabpanel"
            aria-labelledby={`settings-tab-${tab}`}
          >
            {coreOffline && (
              <p className="settings__banner" role="status">
                {coreState === "connecting"
                  ? "コアにつながるのを待っています。つながると、ここの設定が出ます。"
                  : "コアに接続していません。再接続を待っています。"}
              </p>
            )}

            {tab === "look" && (
              <ShellOnly settings={settings}>
                {settings && <LookTab settings={settings} change={change} />}
              </ShellOnly>
            )}
            {tab === "motion" && (
              <ShellOnly settings={settings}>
                {settings && <MotionTab settings={settings} change={change} />}
              </ShellOnly>
            )}
            {/* コアが要るタブは、つながってから中身を出す(出した時点で各欄がコアへ読みに行く) */}
            {tab === "voice" && !coreOffline && (
              <>
                <VoiceSection voice={voice} characterName={characterName} />
                <VoiceInputSection />
              </>
            )}
            {tab === "behavior" && !coreOffline && (
              <>
                <ProactiveSection />
                {/* 夜の振り返り(ADR 0129) */}
                <ReflectionSection characterName={characterName} />
                <MemoryExportSection />
                {/* 記憶のバックアップ(ADR 0131) */}
                <BackupSection />
                <SearchSection />
                <ToolsSection />
                {/* 起動時の先読み(ADR 0127) */}
                <StartupSection characterName={characterName} />
                {/* 取り返しのつかない操作なので一番下に置く */}
                <AffectResetSection characterName={characterName} />
              </>
            )}
            {tab === "keys" && <KeysTab settings={settings} change={change} />}
            {tab === "info" && <InfoTab coreState={coreState} health={health} />}

            {error && (tab === "look" || tab === "motion" || tab === "keys") && (
              <p className="settings__error">{error}</p>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}

/**
 * アバターの設定はデスクトップアプリ(シェル)にしか無いので、ブラウザで開いたときは案内だけ出す。
 * シェルの設定を読み込み中なら「読み込み中」。
 */
function ShellOnly(props: { settings: unknown; children: ReactNode }) {
  if (!isTauri()) {
    return (
      <p className="settings__note">
        デスクトップアプリでのみ変更できます。ブラウザでは{" "}
        <a href="/avatar.html" target="_blank" rel="noreferrer">
          avatar.html
        </a>{" "}
        で試せます。
      </p>
    );
  }
  if (!props.settings) return <p className="settings__note">読み込み中…</p>;
  return <>{props.children}</>;
}
