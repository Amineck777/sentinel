import FA2Layout from "graphology-layout-forceatlas2/worker";
import forceAtlas2 from "graphology-layout-forceatlas2";
import type Graph from "graphology";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import Sigma from "sigma";
import type { NodeHoverDrawingFunction } from "sigma/rendering";
import { errText, type CoreInfo } from "../../api/client";
import {
  INACTIVE_COLOR,
  INFERRED_COLOR,
  KIND_COLOR,
  KIND_NAME,
  MILESTONE_COLOR,
  NO_TOPIC_COLOR,
  RELATION_COLOR,
  RELATION_NAME,
  buildGraph,
  neighborhood,
  nodeColor,
  topicColor,
  type EdgeAttrs,
  type NodeAttrs,
} from "./graphModel";
import { call, itemTypeOf, type GraphData, type ItemType, type Origin } from "./memoryApi";
import { PopMenu } from "./PopMenu";
import { buildBins, nodesInPeriod } from "./timeline";
import { TimelineBand } from "./TimelineBand";
import { readGraphColors, type GraphColors } from "../../theme/palette";

/**
 * 記憶のグラフ(段階2)。Obsidian の Graph View のように、記憶を点、関係を線で描く。
 *
 * - 描画は Sigma.js(WebGL)。点が数千あっても滑らかに動く
 * - 配置は ForceAtlas2(つながった点どうしが引き合い、ほかは反発する力学)。
 *   計算は Web Worker(別スレッド)で行い、画面を固めない。数秒で止める
 * - 全体(Global)と、選んだ記憶のまわり(Local、深さ1〜3)を切り替えられる
 * - 点の上にマウスを置くとまわりだけ濃くなり、選ぶと右に詳細が出る(一覧と同じ詳細)
 * - 段階4: highlight を渡すと、その点と線だけを光らせる(参照履歴の「グラフで見る」で、
 *   返答に使った記憶とたどった道すじを見せる)
 * - 段階5: 色を「話題のまとまり」に切り替えられる。話題の名前を押すと、その話題の記憶を光らせる
 * - 段階6: 「期間で絞る」で帯を出し、選んだ期間に本当だった記憶だけを描く。状況が変わる前の
 *   古い版も、その期間に入っていればふつうの色で出す(「そのころの記憶」として見るため)
 */

type Mode = "global" | "local";

/** 一度に描く点の数の上限(重要度の高い順)。設計書 §7 */
const NODE_LIMIT = 2000;
/** 力学の配置を動かす時間(ミリ秒)。点が多いほど長く */
const layoutMs = (n: number) => Math.min(6000, 1500 + n * 4);

/** 光らせる点と線(参照履歴で、返答に使った記憶と通った線)。label はグラフの上に出す説明 */
export type Highlight = { label: string; nodes: Set<string>; edges: Set<string> };

export function GraphView(props: {
  core: CoreInfo;
  version: number;
  selected: string | null;
  onSelect: (id: string | null, kind: ItemType | null) => void;
  viewSwitch: ReactNode; // 一覧とグラフの切り替え(記憶タブが渡す)
  highlight: Highlight | null;
  onClearHighlight: () => void;
}) {
  const { core, version, selected, onSelect, highlight } = props;
  const [status, setStatus] = useState<"active" | "all">("active");
  const [data, setData] = useState<GraphData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [kinds, setKinds] = useState<Set<string>>(() => new Set(Object.keys(KIND_NAME)));
  const [relations, setRelations] = useState<Set<string>>(
    () => new Set(Object.keys(RELATION_NAME)),
  );
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<Mode>("global");
  const [depth, setDepth] = useState(1);
  const [layoutRunning, setLayoutRunning] = useState(false);
  // 点の色: 種類ごと / 話題のまとまりごと(段階5)。topicFocus は光らせている話題
  const [colorBy, setColorBy] = useState<"kind" | "topic">("kind");
  const [topicFocus, setTopicFocus] = useState<string | null>(null);
  // 期間で絞る(段階6)。range は帯の区切りの番号(両端を含む)。null なら全期間
  const [timeline, setTimeline] = useState(false);
  const [range, setRange] = useState<[number, number] | null>(null);
  // WebGL が使えるか(使えない PC ではグラフを描かず、一覧を使ってもらう)
  const [webgl] = useState(() => {
    const canvas = document.createElement("canvas");
    return !!(canvas.getContext("webgl2") ?? canvas.getContext("webgl"));
  });

  const containerRef = useRef<HTMLDivElement>(null);
  const sigmaRef = useRef<Sigma<NodeAttrs, EdgeAttrs> | null>(null);
  const graphRef = useRef<Graph<NodeAttrs, EdgeAttrs> | null>(null);
  const layoutRef = useRef<FA2Layout | null>(null);
  const layoutTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 読み直しても位置を保つ(記憶を直すたびに配置がばらばらにならないように)
  const positions = useRef(new Map<string, { x: number; y: number }>());
  const hoveredRef = useRef<string | null>(null);
  // 描き分けの条件。Sigma の reducer はここを読む(React の再描画を待たずに変えられる)
  const viewRef = useRef({
    kinds,
    relations,
    visible: null as Set<string> | null, // 局所グラフで見せる点(null なら全部)
    focus: null as Set<string> | null, // 濃く描く点(選んだ点・マウスの下の点とその隣)
    matches: null as Set<string> | null, // 検索に合う点
    trailEdges: null as Set<string> | null, // 光らせる線(参照履歴の道すじ。null なら線は点で決める)
    selected: null as string | null,
    topicColors: null as Map<string, string> | null, // 話題の色(話題で色分けするときだけ)
    period: null as Set<string> | null, // 期間で絞るときに描く点(null なら絞らない)
  });

  // 話題 ID → 色。話題で色分けしないときは null
  const topicColors = useMemo(() => {
    if (colorBy !== "topic" || !data?.topics) return null;
    return new Map(data.topics.map((t) => [t.id, topicColor(t.color)]));
  }, [colorBy, data]);

  // 期間で絞るときは、古い版も読む(状況が変わる前の版も「そのころの記憶」なので)
  const fetchStatus = timeline ? "all" : status;
  useEffect(() => {
    let alive = true;
    call<GraphData>(core, `/graph?status=${fetchStatus}&limit=${NODE_LIMIT}`).then(
      (d) => {
        if (!alive) return;
        setData(d);
        setError(null);
      },
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, fetchStatus, version]);

  // 帯の区切りと、選んだ期間に本当だった点
  const bins = useMemo(() => (timeline && data ? buildBins(data.nodes) : []), [timeline, data]);
  const span = useMemo<[number, number] | null>(() => {
    if (bins.length === 0) return null;
    // 読み直して区切りの数が減ったら、全期間に戻す
    return range && range[1] < bins.length ? range : [0, bins.length - 1];
  }, [bins, range]);
  const period = useMemo(() => {
    const [from, to] = span ? [bins[span[0]], bins[span[1]]] : [];
    if (!timeline || !data || !from || !to) return null;
    return nodesInPeriod(data.nodes, from.start, to.end);
  }, [timeline, data, bins, span]);

  const stopLayout = useCallback(() => {
    if (layoutTimer.current) clearTimeout(layoutTimer.current);
    layoutRef.current?.stop();
    setLayoutRunning(false);
  }, []);

  const runLayout = useCallback(
    (ms: number) => {
      const layout = layoutRef.current;
      if (!layout) return;
      if (layoutTimer.current) clearTimeout(layoutTimer.current);
      layout.start();
      setLayoutRunning(true);
      layoutTimer.current = setTimeout(stopLayout, ms);
    },
    [stopLayout],
  );

  /** 条件(絞り込み・選択・マウスの下・検索)から、どの点を見せて、どれを濃くするかを決め直す */
  const applyView = useCallback(() => {
    const g = graphRef.current;
    const v = viewRef.current;
    if (!g) return;
    v.selected = selected;
    const nodeOk = (id: string) => v.kinds.has(g.getNodeAttribute(id, "kind"));
    const edgeOk = (e: string) => v.relations.has(g.getEdgeAttribute(e, "relation"));
    v.visible =
      mode === "local" && selected && g.hasNode(selected)
        ? neighborhood(g, selected, depth, (e, other) => edgeOk(e) && nodeOk(other))
        : null;
    // 期間で絞って隠れた点を選んでいるときは、その点を中心に暗くしない(全部暗くなるため)
    const shownId = (id: string | null) => (id && (!v.period || v.period.has(id)) ? id : null);
    const focusId = shownId(hoveredRef.current) ?? shownId(selected);
    v.trailEdges = null;
    if (highlight && !hoveredRef.current) {
      // 参照履歴: マウスを置いていない間は、返答に使った記憶と道すじだけを濃くする
      v.focus = highlight.nodes;
      v.trailEdges = highlight.edges;
    } else if (topicFocus && !hoveredRef.current) {
      // 話題の名前を押した: その話題の記憶を濃くする
      v.focus = new Set(g.filterNodes((_id, a) => a.topic === topicFocus));
    } else if (focusId && g.hasNode(focusId)) {
      const f = new Set([focusId]);
      g.forEachEdge(focusId, (e, _a, src, dst) => {
        const other = src === focusId ? dst : src;
        if (edgeOk(e) && nodeOk(other)) f.add(other);
      });
      v.focus = f;
    } else {
      v.focus = null;
    }
    // 検索は全文(短くした名札ではなく)で、英字の大小を区別しない
    const q = query.trim().toLowerCase();
    v.matches = q ? new Set(g.filterNodes((_id, a) => a.text.toLowerCase().includes(q))) : null;
    sigmaRef.current?.refresh();
  }, [mode, selected, depth, query, highlight, topicFocus]);

  // グラフと描画を作る(データが変わったときだけ)
  useEffect(() => {
    const container = containerRef.current;
    if (!data || !container) return;
    const saved = positions.current;
    const g = buildGraph(data);
    let known = 0;
    g.forEachNode((id, a) => {
      const p = saved.get(id);
      if (p) {
        g.mergeNodeAttributes(id, p);
        known++;
      } else {
        g.mergeNodeAttributes(id, { x: a.x, y: a.y });
      }
    });
    graphRef.current = g;

    // 地・文字・光らせる色は theme/tokens.css から読む(描画のたびではなく、ここで 1 回)
    const colors = readGraphColors();
    let renderer: Sigma<NodeAttrs, EdgeAttrs>;
    try {
      renderer = new Sigma<NodeAttrs, EdgeAttrs>(g, container, {
        renderEdgeLabels: false,
        // 狭い窓では詳細がグラフの上に重なり、幅が 0 になることがある。そのときも作っておく
        allowInvalidContainer: true,
        labelColor: { color: colors.label },
        labelFont: colors.font,
        labelSize: 12,
        labelRenderedSizeThreshold: 7,
        // 名札どうしが重ならないよう、画面を区切った枠ごとに出す名札の数を絞る
        labelDensity: 0.6,
        labelGridCellSize: 140,
        defaultEdgeType: "line",
        defaultDrawNodeHover: makeDrawHover(colors),
        zIndex: true,
        nodeReducer: (node, attrs) => {
          const v = viewRef.current;
          if (
            !v.kinds.has(attrs.kind) ||
            (v.visible && !v.visible.has(node)) ||
            (v.period && !v.period.has(node))
          ) {
            return { ...attrs, hidden: true };
          }
          const dimmed = (v.focus && !v.focus.has(node)) || (v.matches && !v.matches.has(node));
          if (dimmed) return { ...attrs, color: colors.dimNode, label: "", zIndex: 0 };
          const lit = v.focus?.has(node) || v.matches?.has(node);
          // 話題で色分け: 使っている記憶だけ話題の色にする(忘れた・古い版は灰色のまま)
          // 期間で絞るとき: その期間に本当だった古い版・しまった記憶も、ふつうの色で描く
          const status = v.period ? "active" : attrs.status;
          const color =
            v.topicColors && status === "active"
              ? ((attrs.topic && v.topicColors.get(attrs.topic)) ?? NO_TOPIC_COLOR)
              : v.period
                ? nodeColor({
                    kind: attrs.kind,
                    status,
                    origin: attrs.origin as Origin,
                    episode_kind: attrs.episodeKind,
                  })
                : attrs.color;
          return {
            ...attrs,
            color,
            zIndex: 1,
            forceLabel: !!lit,
            highlighted: node === v.selected,
          };
        },
        edgeReducer: (edge, attrs) => {
          const v = viewRef.current;
          const [src, dst] = g.extremities(edge);
          const hiddenEnd = (id: string) =>
            !v.kinds.has(g.getNodeAttribute(id, "kind")) ||
            (v.visible && !v.visible.has(id)) ||
            (v.period && !v.period.has(id));
          if (!v.relations.has(attrs.relation) || hiddenEnd(src) || hiddenEnd(dst)) {
            return { ...attrs, hidden: true };
          }
          if (v.trailEdges) {
            // 道すじの線だけを太く明るく。ほかの線は、光っている点どうしでも暗くする
            return v.trailEdges.has(edge)
              ? { ...attrs, color: colors.trail, size: attrs.size + 1.5, zIndex: 2 }
              : { ...attrs, color: colors.dimEdge, zIndex: 0 };
          }
          if (v.focus && !(v.focus.has(src) && v.focus.has(dst))) {
            return { ...attrs, color: colors.dimEdge };
          }
          return attrs;
        },
      });
    } catch (e) {
      // WebGL はあるが描画の準備に失敗した(GPU ドライバの不具合など)。画面には webgl の判定で出す
      console.error("グラフを描けません", e);
      return;
    }
    sigmaRef.current = renderer;

    // 力学の配置(別スレッド)。前の位置がある点ばかりなら、短く動かすだけ
    const layout = new FA2Layout(g, {
      settings: { ...forceAtlas2.inferSettings(g), barnesHutOptimize: g.order > 400 },
    });
    layoutRef.current = layout;
    if (g.order > 0) runLayout(known >= g.order * 0.8 ? 600 : layoutMs(g.order));

    // マウスの下の点とその隣を濃くする
    renderer.on("enterNode", ({ node }) => {
      hoveredRef.current = node;
      applyView();
    });
    renderer.on("leaveNode", () => {
      hoveredRef.current = null;
      applyView();
    });
    renderer.on("clickNode", ({ node }) => {
      onSelect(node, itemTypeOf(g.getNodeAttribute(node, "kind")));
    });
    renderer.on("clickStage", () => onSelect(null, null));

    // 点をつかんで動かす(Sigma の例と同じやり方)
    let dragged: string | null = null;
    renderer.on("downNode", ({ node }) => {
      dragged = node;
      stopLayout();
      g.setNodeAttribute(node, "highlighted", true);
    });
    renderer.getMouseCaptor().on("mousemovebody", (e) => {
      if (!dragged) return;
      const pos = renderer.viewportToGraph(e);
      g.mergeNodeAttributes(dragged, { x: pos.x, y: pos.y });
      e.preventSigmaDefault();
      e.original.preventDefault();
      e.original.stopPropagation();
    });
    const release = () => {
      if (dragged) g.removeNodeAttribute(dragged, "highlighted");
      dragged = null;
    };
    renderer.getMouseCaptor().on("mouseup", release);

    applyView();
    return () => {
      // 位置を覚えてから片付ける
      g.forEachNode((id, a) => saved.set(id, { x: a.x, y: a.y }));
      if (layoutTimer.current) clearTimeout(layoutTimer.current);
      layout.kill();
      renderer.kill();
      sigmaRef.current = null;
      layoutRef.current = null;
      graphRef.current = null;
    };
    // applyView・onSelect は下の effect で最新を当て直すので、ここではグラフを作り直さない
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  // 絞り込み・選択・検索が変わったら、描き分けをやり直す
  useEffect(() => {
    viewRef.current.kinds = kinds;
    viewRef.current.relations = relations;
    viewRef.current.topicColors = topicColors;
    viewRef.current.period = period;
    applyView();
  }, [kinds, relations, topicColors, period, applyView]);

  // 局所グラフでは選んだ点へ寄り、全体に戻したら全体が見える視点に戻す
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer) return;
    const camera = renderer.getCamera();
    const target = mode === "local" && selected ? renderer.getNodeDisplayData(selected) : null;
    if (target) camera.animate({ x: target.x, y: target.y, ratio: 0.6 }, { duration: 300 });
    else if (!highlight) camera.animatedReset({ duration: 300 });
  }, [mode, depth, selected, highlight]);

  // 参照履歴: 光らせる点が見える位置へ寄る。配置が動いて止まったときも寄り直す
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer || !highlight || (mode === "local" && selected)) return;
    const points = [...highlight.nodes]
      .map((id) => renderer.getNodeDisplayData(id))
      .filter((p): p is NonNullable<typeof p> => !!p);
    if (points.length === 0) return;
    const cx = points.reduce((a, p) => a + p.x, 0) / points.length;
    const cy = points.reduce((a, p) => a + p.y, 0) / points.length;
    // 点の広がりに合わせて拡大する(1 = 全体、小さいほど拡大)
    const spread = Math.max(...points.map((p) => Math.hypot(p.x - cx, p.y - cy)));
    const ratio = Math.min(1, Math.max(0.25, spread * 2.6));
    renderer.getCamera().animate({ x: cx, y: cy, ratio }, { duration: 400 });
    // selected は上の effect が見る。ここでは寄る先を決め直すだけ
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlight, layoutRunning, data]);

  const shown = useMemo(() => {
    if (!data) return 0;
    return data.nodes.filter((n) => kinds.has(n.kind) && (!period || period.has(n.id))).length;
  }, [data, kinds, period]);

  // 「表示」の中を既定から変えているか(隠れている記憶があるかもしれない、の印)
  const filtered =
    timeline ||
    status !== "active" ||
    kinds.size < Object.keys(KIND_NAME).length ||
    relations.size < Object.keys(RELATION_NAME).length;

  const toggle = (set: Set<string>, key: string, apply: (s: Set<string>) => void) => {
    const next = new Set(set);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    apply(next);
  };

  return (
    <section className="mem-graph" aria-label="記憶のグラフ">
      <div className="mem-filters">
        {props.viewSwitch}
        <div className="mem-seg" role="group" aria-label="表示の範囲">
          <button className={mode === "global" ? "on" : ""} onClick={() => setMode("global")}>
            全体
          </button>
          <button
            className={mode === "local" ? "on" : ""}
            onClick={() => setMode("local")}
            title="選んだ記憶のまわりだけ"
          >
            まわり
          </button>
        </div>
        {mode === "local" && (
          <select
            value={depth}
            onChange={(e) => setDepth(Number(e.target.value))}
            aria-label="たどる深さ"
          >
            <option value={1}>深さ1</option>
            <option value={2}>深さ2</option>
            <option value={3}>深さ3</option>
          </select>
        )}
        <input
          type="search"
          placeholder="文字で探して光らせる"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {/* ふだん触らない絞り込みはここにしまう。既定から変えているときは印を付けて、
            「記憶が消えた」と勘違いしないようにする */}
        <PopMenu
          label={filtered ? "表示 ●" : "表示 ▾"}
          title={filtered ? "表示(絞り込んでいます)" : "表示"}
          className={`mem-chip${filtered ? " on" : ""}`}
        >
          <h3>点の色</h3>
          <div className="mem-seg" role="group" aria-label="点の色">
            {(["kind", "topic"] as const).map((c) => (
              <button
                key={c}
                className={colorBy === c ? "on" : ""}
                onClick={() => {
                  setColorBy(c);
                  setTopicFocus(null);
                }}
              >
                {c === "kind" ? "種類" : "話題のまとまり"}
              </button>
            ))}
          </div>
          <h3>期間と状態</h3>
          <div className="mem-pop__row">
            <button
              className={`mem-chip${timeline ? " on" : ""}`}
              aria-pressed={timeline}
              title="期間を選ぶと、そのころに本当だった記憶だけを表示します"
              onClick={() => {
                setTimeline(!timeline);
                setRange(null);
              }}
            >
              期間で絞る
            </button>
            <select
              value={status}
              onChange={(e) => setStatus(e.target.value as "active" | "all")}
              aria-label="状態"
              disabled={timeline}
              title={timeline ? "期間で絞るときは、古い版も含めて期間で選びます" : undefined}
            >
              <option value="active">使っている記憶</option>
              <option value="all">忘れた・古い版も</option>
            </select>
          </div>
          <h3>出す点</h3>
          <div className="mem-pop__row">
            {Object.entries(KIND_NAME).map(([k, name]) => (
              <label key={k} className="mem-legend">
                <input
                  type="checkbox"
                  checked={kinds.has(k)}
                  onChange={() => toggle(kinds, k, setKinds)}
                />
                {name}
              </label>
            ))}
          </div>
          <h3>出す線</h3>
          <div className="mem-pop__row">
            {Object.entries(RELATION_NAME).map(([r, name]) => (
              <label key={r} className="mem-legend">
                <input
                  type="checkbox"
                  checked={relations.has(r)}
                  onChange={() => toggle(relations, r, setRelations)}
                />
                <i className="mem-line" style={{ background: RELATION_COLOR[r] }} />
                {name}
              </label>
            ))}
          </div>
          <h3>配置</h3>
          <button
            className="mem-chip"
            onClick={() => (layoutRunning ? stopLayout() : runLayout(3000))}
          >
            {layoutRunning ? "配置を止める" : "配置を整える"}
          </button>
        </PopMenu>
      </div>
      {/* 色の見本(押せない)。出している種類だけを1行で。話題で色分けのときは下の話題の行が見本になる */}
      {colorBy === "kind" && (
        <div className="mem-filters mem-filters--legend mem-key">
          {Object.entries(KIND_NAME)
            .filter(([k]) => kinds.has(k))
            .map(([k, name]) => (
              <span key={k} className="mem-legend">
                <i className="mem-dot" style={{ background: KIND_COLOR[k] }} />
                {name}
              </span>
            ))}
          <span className="mem-legend">
            <i className="mem-dot" style={{ background: MILESTONE_COLOR }} />
            関係の節目
          </span>
          <span className="mem-legend">
            <i className="mem-dot" style={{ background: INFERRED_COLOR }} />
            推測
          </span>
          {(status === "all" || timeline) && (
            <span className="mem-legend">
              <i className="mem-dot" style={{ background: INACTIVE_COLOR }} />
              忘れた・古い版
            </span>
          )}
        </div>
      )}
      {highlight && (
        <div className="mem-trailbar">
          <span>{highlight.label}</span>
          <button className="mem-chip" onClick={props.onClearHighlight}>
            光らせるのをやめる
          </button>
        </div>
      )}
      {timeline && (
        <TimelineBand bins={bins} range={span ?? [0, 0]} shown={shown} onChange={setRange} />
      )}
      {colorBy === "topic" && (
        <div className="mem-filters mem-filters--legend" aria-label="話題のまとまり">
          {(data?.topics ?? []).length === 0 ? (
            <span className="mem-legend mem-dim">
              まだ話題のまとまりがありません。「確認待ち」の「今すぐ整理する」で作れます
            </span>
          ) : (
            (data?.topics ?? []).map((t) => (
              <button
                key={t.id}
                className={`mem-legend mem-topic${topicFocus === t.id ? " on" : ""}`}
                onClick={() => setTopicFocus(topicFocus === t.id ? null : t.id)}
                title={
                  t.named_by === "fallback"
                    ? "AI が名前を付けられなかったので、中心の記憶から付けた名前"
                    : "AI が付けた名前"
                }
              >
                <i className="mem-dot" style={{ background: topicColor(t.color) }} />
                {t.label}
                <span className="mem-dim">{t.size}</span>
              </button>
            ))
          )}
          {(data?.topics ?? []).length > 0 && (
            <span className="mem-legend mem-dim">
              <i className="mem-dot" style={{ background: NO_TOPIC_COLOR }} />
              どの話題にも入らない
            </span>
          )}
        </div>
      )}
      <div className="mem-canvas-wrap">
        <div ref={containerRef} className="mem-canvas" />
        {error && <p className="mem-canvas__note mem-error">{error}</p>}
        {!webgl && (
          <p className="mem-canvas__note mem-error">
            この PC では WebGL が使えないため、グラフを描けません。「一覧」に切り替えてください
          </p>
        )}
        {!error && data && data.nodes.length === 0 && (
          <p className="mem-canvas__note">まだ記憶がありません</p>
        )}
        {!error && mode === "local" && !selected && (
          <p className="mem-canvas__note">記憶を選ぶと、そのまわりだけを表示します</p>
        )}
        {data && (
          <span className="mem-canvas__count">
            {shown}件{data.total > data.nodes.length && `(全${data.total}件のうち重要度の高い順)`}
          </span>
        )}
      </div>
    </section>
  );
}

/** マウスを置いた点の名札。既定は白い箱なので、暗い画面に合う色で描き直す */
const makeDrawHover =
  (colors: GraphColors): NodeHoverDrawingFunction<NodeAttrs, EdgeAttrs> =>
  (ctx, data, settings) => {
    const label = data.label ?? "";
    const size = settings.labelSize;
    ctx.font = `${settings.labelWeight} ${size}px ${settings.labelFont}`;
    const w = ctx.measureText(label).width + 12;
    const h = size + 10;
    const x = data.x + data.size + 4;
    const y = data.y - h / 2;
    ctx.fillStyle = colors.labelBox;
    ctx.strokeStyle = colors.hoverRing;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(data.x, data.y, data.size + 2, 0, Math.PI * 2);
    ctx.stroke();
    if (!label) return;
    ctx.beginPath();
    ctx.rect(x, y, w, h);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = colors.label;
    ctx.fillText(label, x + 6, data.y + size / 3);
  };
