import { useMemo, useState } from "react";
import type { StatusFilter } from "./MemoryApp";
import {
  CATEGORY_LABEL,
  ORIGIN_LABEL,
  STATUS_LABEL,
  itemText,
  localTime,
  type Item,
  type ItemType,
} from "./memoryApi";

/**
 * 記憶の一覧。大量の記憶を直すときはグラフより速いので、段階1はここから作る。
 * 絞り込み(文字)は画面の中だけで行う(数千件までなら十分速い)。
 */
export function ItemList(props: {
  items: Item[];
  itemType: ItemType;
  status: StatusFilter;
  selected: string | null;
  onType: (t: ItemType) => void;
  onStatus: (s: StatusFilter) => void;
  onSelect: (id: string) => void;
}) {
  const { items, itemType, status, selected } = props;
  const [query, setQuery] = useState("");
  const shown = useMemo(() => {
    const q = query.trim();
    return q ? items.filter((i) => itemText(i).includes(q)) : items;
  }, [items, query]);

  return (
    <section className="mem-list" aria-label="記憶の一覧">
      <div className="mem-filters">
        <div className="mem-seg" role="group" aria-label="種類">
          <button className={itemType === "fact" ? "on" : ""} onClick={() => props.onType("fact")}>
            事実
          </button>
          <button
            className={itemType === "episode" ? "on" : ""}
            onClick={() => props.onType("episode")}
          >
            出来事
          </button>
        </div>
        <select
          value={status}
          onChange={(e) => props.onStatus(e.target.value as StatusFilter)}
          aria-label="状態"
        >
          <option value="active">使っている</option>
          <option value="forgotten">忘れた</option>
          {itemType === "fact" && <option value="superseded">古い版</option>}
          <option value="all">すべて</option>
        </select>
        <input
          type="search"
          placeholder="文字で絞り込む"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <span className="mem-count">{shown.length}件</span>
      </div>

      {shown.length === 0 ? (
        <p className="mem-empty">
          {items.length === 0 ? "まだありません" : "その文字を含む記憶はありません"}
        </p>
      ) : (
        <ul className="mem-items">
          {shown.map((item) => (
            <li key={item.id}>
              <button
                className={`mem-item${item.id === selected ? " mem-item--on" : ""}`}
                onClick={() => props.onSelect(item.id)}
              >
                <span className="mem-item__text">
                  {"pinned" in item && item.pinned ? (
                    <span className="mem-pin" title="いつも覚えておく">
                      ★
                    </span>
                  ) : null}
                  {itemText(item)}
                </span>
                <span className="mem-item__meta">
                  {"category" in item && (
                    <span className="mem-badge">
                      {CATEGORY_LABEL[item.category] ?? item.category}
                    </span>
                  )}
                  {item.origin && (
                    <span className={`mem-badge mem-origin--${item.origin}`}>
                      {ORIGIN_LABEL[item.origin]}
                    </span>
                  )}
                  {item.status !== "active" && (
                    <span className="mem-badge mem-badge--dim">{STATUS_LABEL[item.status]}</span>
                  )}
                  <span className="mem-imp" title={`重要度 ${item.importance}`}>
                    <i style={{ width: `${Math.round(item.importance * 100)}%` }} />
                  </span>
                  <time>{localTime("updated_at" in item ? item.updated_at : item.ended_at)}</time>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
