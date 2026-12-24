import { useCallback, useEffect, useState } from "react";
import { errText, resolveCore, type CoreInfo } from "../../api/client";
import { ReflectionNotes, ReflectionRuns } from "../reflection/ReflectionView";
import { useAppliedTheme } from "../../theme/theme";
import { useWindowKeys } from "../keys/useWindowKeys";
import { ChangesView } from "./ChangesView";
import { DetailPanel } from "./DetailPanel";
import { FeelingsView } from "./FeelingsView";
import { GraphView, type Highlight } from "./GraphView";
import { InboxView, useInboxCount } from "./InboxView";
import { ExportMenu } from "./ExportMenu";
import { ItemList, LIST_LIMIT } from "./ItemList";
import { KnowledgeView } from "./KnowledgeView";
import { call, post, type Done, type Item, type ItemType, type StatusFilter } from "./memoryApi";
import { ProblemsView } from "./ProblemsView";
import {
  MEMORY_TABS,
  loadSorts,
  memoryTabLabel,
  saveSorts,
  type MemoryTab,
  type Sort,
} from "./memoryWindow";
import { SubTabs } from "./SubTabs";
import { TraceView } from "./TraceView";

/**
 * 記憶の窓(memory.html)。チャット窓の上の帯の「記憶」ボタンで開く別窓。
 *
 * タブは使う目的ごとの5つ(memoryWindow.ts)。機能を足すたびに横に並べて8つになっていたのを、
 * 2026-12-22 にまとめ直した(記憶まわりの調整 設計書 v0.1 の段5)。
 * - 記憶: 一覧とグラフを切り替えて見る。選んでいる記憶と右の詳細は、切り替えても変わらない
 * - 知識: 手元の資料として読み込んだファイル
 * - 確認待ち: マスターが決めること。未決の件数をタブに出す
 * - 〇〇の様子: 気持ち・夜の振り返り・申し送り(見るだけ)
 * - 記録: 参照履歴・変更の記録・不具合の記録
 */
const VIEWS = [
  { value: "list", label: "一覧" },
  { value: "graph", label: "グラフ" },
] as const;
const INNER = [
  { value: "feelings", label: "気持ち" },
  { value: "runs", label: "夜の振り返り" },
  { value: "notes", label: "申し送り" },
] as const;
const LOGS = [
  { value: "traces", label: "参照履歴" },
  { value: "changes", label: "変更の記録" },
  { value: "problems", label: "不具合の記録" },
] as const;

/** 直したあとに下に出す知らせ。batch があれば「元に戻す」を押せる */
type Toast = { text: string; batch?: string; error?: boolean };

export function MemoryApp() {
  // テーマ(ADR 0128)。歯車で変えると、この窓の色もすぐ変わる
  // (記憶のグラフの点と線の色は、グラフを作るときに 1 回だけ読むので、窓を開き直すと変わる)
  useAppliedTheme();
  const [core, setCore] = useState<CoreInfo | null>(null);
  const [coreError, setCoreError] = useState<string | null>(null);
  const [tab, setTab] = useState<MemoryTab>("memory");
  // それぞれのタブの中で、どれを見ているか(タブを行き来しても覚えておく)
  const [view, setView] = useState<(typeof VIEWS)[number]["value"]>("list");
  const [inner, setInner] = useState<(typeof INNER)[number]["value"]>("feelings");
  const [log, setLog] = useState<(typeof LOGS)[number]["value"]>("traces");
  // 参照履歴の「グラフで見る」で光らせている記憶と道すじ
  const [highlight, setHighlight] = useState<Highlight | null>(null);
  const [characterName, setCharacterName] = useState<string | null>(null);
  const [sorts, setSorts] = useState(loadSorts); // 種類ごとの並べ方
  const [itemType, setItemType] = useState<ItemType>("fact");
  const [status, setStatus] = useState<StatusFilter>("active");
  const [items, setItems] = useState<Item[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  // 何かを直したら増やす。一覧・詳細・変更の記録がこれを見て読み直す
  const [version, setVersion] = useState(0);
  const [toast, setToast] = useState<Toast | null>(null);

  useEffect(() => {
    resolveCore().then(setCore, (e: unknown) => setCoreError(String(e)));
  }, []);

  // 「〇〇の様子」に付けるキャラの名前。読めなければ「キャラの様子」のまま
  useEffect(() => {
    if (!core) return;
    let alive = true;
    call<{ active: string | null; characters: { id: string; display_name: string }[] }>(
      core,
      "/characters",
    ).then(
      (r) =>
        alive &&
        setCharacterName(r.characters.find((c) => c.id === r.active)?.display_name ?? null),
      () => undefined,
    );
    return () => {
      alive = false;
    };
  }, [core]);

  const inboxCount = useInboxCount(core, version);
  useWindowKeys("memory", {
    "memory-tab-1": () => setTab(MEMORY_TABS[0]),
    "memory-tab-2": () => setTab(MEMORY_TABS[1]),
    "memory-tab-3": () => setTab(MEMORY_TABS[2]),
    "memory-tab-4": () => setTab(MEMORY_TABS[3]),
    "memory-tab-5": () => setTab(MEMORY_TABS[4]),
  });

  const sort = sorts[itemType];
  const changeSort = (next: Sort) => {
    const all = { ...sorts, [itemType]: next };
    setSorts(all);
    saveSorts(all);
  };

  useEffect(() => {
    if (!core) return;
    let alive = true;
    call<{ items: Item[]; categories: string[] }>(
      core,
      `/memory/items?type=${itemType}&status=${status}&limit=${LIST_LIMIT}` +
        `&sort=${sort.key}&order=${sort.order}`,
    ).then(
      (r) => {
        if (!alive) return;
        setItems(r.items);
        setCategories(r.categories);
      },
      (e: unknown) => alive && setToast({ text: errText(e), error: true }),
    );
    return () => {
      alive = false;
    };
  }, [core, itemType, status, sort.key, sort.order, version]);

  // 知らせは少したったら消す(元に戻すを押す時間は残す)
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), toast.batch ? 12000 : 6000);
    return () => clearTimeout(t);
  }, [toast]);

  /** 変更を送り、一覧を読み直して、元に戻せる知らせを出す */
  const run = useCallback(async (label: string, action: () => Promise<Done | null>) => {
    try {
      const done = await action();
      setVersion((v) => v + 1);
      if (done?.item_id) setSelected(done.item_id); // 直した版(新しい版)を選んだままにする
      setToast({ text: label, batch: done?.batch_id });
    } catch (e) {
      setToast({ text: errText(e), error: true });
    }
  }, []);

  const undo = useCallback(
    (batch: string) => {
      if (!core) return;
      void run("取り消しました", async () => {
        const r = await call<{ removed: string[]; kept: string[] }>(
          core,
          `/memory/changes/${batch}/undo`,
          post(),
        );
        // 選んでいた記憶が取り消しで消えたら(直した版など)、戻った方を選び直す
        setSelected((cur) => (cur && r.removed.includes(cur) ? (r.kept[0] ?? null) : cur));
        return null;
      });
    },
    [core, run],
  );

  /** 記憶を選ぶ(一覧・グラフ・詳細のつながりから)。種類が違えば一覧の種類も合わせる */
  const pick = (id: string | null, kind: ItemType | null) => {
    if (kind && kind !== itemType) setItemType(kind);
    setSelected(id);
  };

  if (coreError) return <div className="mem-empty">コアに接続できません: {coreError}</div>;
  if (!core) return <div className="mem-empty">コアに接続しています…</div>;

  /** 確認待ち・記録から、記憶の詳細を開く */
  const open = (id: string, kind: ItemType) => {
    setTab("memory");
    pick(id, kind);
  };
  const viewSwitch = (
    <SubTabs
      label="見方"
      options={VIEWS}
      value={view}
      onPick={(v) => {
        setView(v);
        setHighlight(null); // 一覧へ移ったら、光らせるのは終わり
      }}
    />
  );
  // 「しまった」「古い版」が無い種類へ移ったときは、使っている記憶に戻す(選べない値で空になるため)
  const changeType = (t: ItemType) => {
    setItemType(t);
    setSelected(null);
    if (
      (t === "entity" && (status === "archived" || status === "superseded")) ||
      (t === "episode" && status === "superseded")
    ) {
      setStatus("active");
    }
  };

  return (
    <div className="mem">
      <header className="mem-rail">
        <span className="brand">SENTINEL</span>
        <nav className="mem-tabs" role="tablist" aria-label="記憶の窓">
          {MEMORY_TABS.map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={t === tab}
              className={`mem-tab mem-tab--${t}${t === tab ? " mem-tab--on" : ""}`}
              onClick={() => setTab(t)}
            >
              {memoryTabLabel(t, characterName)}
              {t === "inbox" && inboxCount > 0 && (
                <span className="mem-tab__count" aria-label={`未決 ${inboxCount}件`}>
                  {inboxCount}
                </span>
              )}
            </button>
          ))}
        </nav>
      </header>

      {tab === "memory" && (
        <div className="mem-body">
          {view === "list" ? (
            <ItemList
              items={items}
              itemType={itemType}
              status={status}
              sort={sort}
              selected={selected}
              viewSwitch={viewSwitch}
              menu={
                <ExportMenu core={core} onResult={(text, error) => setToast({ text, error })} />
              }
              onType={changeType}
              onStatus={setStatus}
              onSort={changeSort}
              onSelect={setSelected}
            />
          ) : (
            <GraphView
              core={core}
              version={version}
              selected={selected}
              viewSwitch={viewSwitch}
              highlight={highlight}
              onClearHighlight={() => setHighlight(null)}
              onSelect={(id, kind) => pick(id, kind)}
            />
          )}
          {selected && (
            <DetailPanel
              key={selected}
              core={core}
              itemType={itemType}
              itemId={selected}
              categories={categories}
              version={version}
              run={run}
              onUndo={undo}
              onClose={() => setSelected(null)}
              onSelect={(id, kind) => pick(id, kind)}
            />
          )}
        </div>
      )}
      {tab === "knowledge" && <KnowledgeView core={core} version={version} />}
      {tab === "inbox" && (
        <InboxView
          core={core}
          version={version}
          run={run}
          onOpen={open}
          onChange={() => setVersion((v) => v + 1)}
        />
      )}
      {tab === "inner" && (
        <>
          <div className="mem-filters">
            <SubTabs label="様子" options={INNER} value={inner} onPick={setInner} />
          </div>
          {inner === "feelings" && <FeelingsView core={core} version={version} />}
          {inner === "runs" && <ReflectionRuns core={core} version={version} />}
          {inner === "notes" && <ReflectionNotes core={core} version={version} />}
        </>
      )}
      {tab === "logs" && (
        <>
          <div className="mem-filters">
            <SubTabs label="記録" options={LOGS} value={log} onPick={setLog} />
          </div>
          {log === "traces" && (
            <TraceView
              core={core}
              version={version}
              onOpen={open}
              onShowGraph={(h) => {
                setHighlight(h);
                setSelected(null); // 詳細が開いたままだと、光らせた記憶が隠れて狭い
                setView("graph");
                setTab("memory");
              }}
            />
          )}
          {log === "changes" && <ChangesView core={core} version={version} onUndo={undo} />}
          {log === "problems" && <ProblemsView core={core} />}
        </>
      )}

      {toast && (
        <div className={`mem-toast${toast.error ? " mem-toast--error" : ""}`} role="status">
          <span>{toast.text}</span>
          {toast.batch && (
            <button
              onClick={() => {
                const b = toast.batch!;
                setToast(null);
                undo(b);
              }}
            >
              元に戻す
            </button>
          )}
          <button className="mem-toast__close" onClick={() => setToast(null)} aria-label="閉じる">
            ×
          </button>
        </div>
      )}
    </div>
  );
}
