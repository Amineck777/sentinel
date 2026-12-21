import { useCallback, useEffect, useState } from "react";
import { errText, resolveCore, type CoreInfo } from "../../api/client";
import { ChangesView } from "./ChangesView";
import { DetailPanel } from "./DetailPanel";
import { FeelingsView } from "./FeelingsView";
import { GraphView } from "./GraphView";
import { ItemList } from "./ItemList";
import { call, post, type Done, type Item, type ItemType, type StatusFilter } from "./memoryApi";
import { ProblemsView } from "./ProblemsView";
import { ProposalsView } from "./ProposalsView";
import { TraceView } from "./TraceView";
import { ReflectionView } from "../reflection/ReflectionView";
import { useAppliedTheme } from "../../theme/theme";

/**
 * 記憶の窓(memory.html)。チャット窓の上の帯の「記憶」ボタンで開く別窓。
 * 記憶のグラフ化 設計書 v0.1 の段階1: 一覧・編集・忘れる・完全に削除・元に戻す・不具合の記録。
 * 段階2: グラフ(記憶を点、関係を線で描く)。一覧とグラフは「選んでいる記憶」を共有する。
 * 段階3: 人物・組織・場所・概念・目標(もの)。一覧の「人・もの」とグラフに出る。
 * 段階4: 参照履歴(返答ごとに、何を・なぜ思い出したか。グラフで道すじを光らせる)。
 * 段階5: 提案(整理係が見つけた重複・食い違いを、マスターが決める)。
 * 疑似感情 PR6: 気持ち(ホルモンの線・今の気持ち・信頼と親しさ・判定の取り消し)。
 * 夜の振り返り(ADR 0129): 振り返り(夜ごとの結果・申し送り・手直しの提案・学習データの候補)。
 */
type Tab =
  "list" | "graph" | "traces" | "proposals" | "feelings" | "reflection" | "changes" | "problems";

/** 直したあとに下に出す知らせ。batch があれば「元に戻す」を押せる */
type Toast = { text: string; batch?: string; error?: boolean };

export function MemoryApp() {
  // テーマ(ADR 0128)。歯車で変えると、この窓の色もすぐ変わる
  // (記憶のグラフの点と線の色は、グラフを作るときに 1 回だけ読むので、窓を開き直すと変わる)
  useAppliedTheme();
  const [core, setCore] = useState<CoreInfo | null>(null);
  const [coreError, setCoreError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("list");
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

  useEffect(() => {
    if (!core) return;
    let alive = true;
    call<{ items: Item[]; categories: string[] }>(
      core,
      `/memory/items?type=${itemType}&status=${status}`,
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
  }, [core, itemType, status, version]);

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

  return (
    <div className="mem">
      <header className="mem-rail">
        <span className="brand">SENTINEL</span>
        <span className="mem-rail__title">記憶</span>
        <nav className="mem-tabs" role="tablist">
          <TabButton current={tab} value="list" onPick={setTab}>
            一覧
          </TabButton>
          <TabButton current={tab} value="graph" onPick={setTab}>
            グラフ
          </TabButton>
          <TabButton current={tab} value="traces" onPick={setTab}>
            参照履歴
          </TabButton>
          <TabButton current={tab} value="proposals" onPick={setTab}>
            提案
          </TabButton>
          <TabButton current={tab} value="feelings" onPick={setTab}>
            気持ち
          </TabButton>
          <TabButton current={tab} value="reflection" onPick={setTab}>
            振り返り
          </TabButton>
          <TabButton current={tab} value="changes" onPick={setTab}>
            変更の記録
          </TabButton>
          <TabButton current={tab} value="problems" onPick={setTab}>
            不具合の記録
          </TabButton>
        </nav>
      </header>

      {(tab === "list" || tab === "graph") && (
        <div className="mem-body">
          {tab === "list" ? (
            <ItemList
              items={items}
              itemType={itemType}
              status={status}
              selected={selected}
              onType={(t) => {
                setItemType(t);
                setSelected(null);
              }}
              onStatus={setStatus}
              onSelect={setSelected}
            />
          ) : (
            <GraphView
              core={core}
              version={version}
              selected={selected}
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
      {tab === "traces" && (
        <TraceView
          core={core}
          version={version}
          onOpen={(id, kind) => {
            // 詳しく見る: グラフのタブで、その記憶の詳細を開く
            setTab("graph");
            pick(id, kind);
          }}
        />
      )}
      {tab === "proposals" && (
        <ProposalsView
          core={core}
          version={version}
          run={run}
          onOpen={(id, kind) => {
            setTab("list");
            pick(id, kind);
          }}
        />
      )}
      {tab === "feelings" && <FeelingsView core={core} version={version} />}
      {tab === "reflection" && <ReflectionView core={core} />}
      {tab === "changes" && <ChangesView core={core} version={version} onUndo={undo} />}
      {tab === "problems" && <ProblemsView core={core} />}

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

function TabButton(props: {
  current: Tab;
  value: Tab;
  onPick: (t: Tab) => void;
  children: string;
}) {
  const on = props.current === props.value;
  return (
    <button
      role="tab"
      aria-selected={on}
      className={`mem-tab${on ? " mem-tab--on" : ""}`}
      onClick={() => props.onPick(props.value)}
    >
      {props.children}
    </button>
  );
}
