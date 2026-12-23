import { useMemo, useState, type ReactNode } from "react";
import {
  CATEGORY_LABEL,
  ENTITY_KIND_LABEL,
  ORIGIN_LABEL,
  STATUS_LABEL,
  isArchived,
  itemText,
  whenText,
  type Item,
  type ItemType,
  type StatusFilter,
} from "./memoryApi";
import {
  SORT_OPTIONS,
  orderWord,
  pickSort,
  rowDate,
  shortDate,
  type Sort,
  type SortKey,
} from "./memoryWindow";

/** コアに頼む件数の上限(API の既定と同じ)。並べてから切るので、届くのは並びの先頭から */
export const LIST_LIMIT = 500;

/**
 * 記憶の一覧。大量の記憶を直すときはグラフより速い。
 * - 絞り込み(文字)は画面の中だけで行う(数千件までなら十分速い)
 * - 並べ替えはコアが行う(件数の上限で切る前に並べないと、古い記憶などが漏れるため)
 * - 1行は文・分類・日付だけ。「会話から」はほとんどの記憶に付くので出さず、
 *   推測・確認済みのときだけ印を出す。重要度は詳細か、重要度で並べたときに見る
 */
export function ItemList(props: {
  items: Item[];
  itemType: ItemType;
  status: StatusFilter;
  sort: Sort;
  selected: string | null;
  viewSwitch: ReactNode; // 一覧とグラフの切り替え(記憶タブが渡す)
  menu: ReactNode; // 並べ替えの右の「…」(記憶タブが渡す)
  onType: (t: ItemType) => void;
  onStatus: (s: StatusFilter) => void;
  onSort: (s: Sort) => void;
  onSelect: (id: string) => void;
}) {
  const { items, itemType, status, sort, selected } = props;
  const [query, setQuery] = useState("");
  const shown = useMemo(() => {
    const q = query.trim();
    if (!q) return items;
    return items.filter(
      (i) => itemText(i).includes(q) || ("aliases" in i && i.aliases.some((a) => a.includes(q))),
    );
  }, [items, query]);

  return (
    <section className="mem-list" aria-label="記憶の一覧">
      <div className="mem-filters">
        {props.viewSwitch}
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
          <button
            className={itemType === "entity" ? "on" : ""}
            onClick={() => props.onType("entity")}
            title="会話に出てきた人物・組織・場所・概念・目標"
          >
            人・もの
          </button>
        </div>
        <select
          value={status}
          onChange={(e) => props.onStatus(e.target.value as StatusFilter)}
          aria-label="状態"
        >
          <option value="active">使っている</option>
          {itemType !== "entity" && <option value="archived">しまった</option>}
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
      </div>
      <div className="mem-sortbar">
        <span className="mem-count">
          {shown.length}件{items.length >= LIST_LIMIT && `(この並びの先頭${LIST_LIMIT}件から)`}
        </span>
        <span className="spacer" />
        <label>
          並べ替え
          <select
            value={sort.key}
            onChange={(e) => props.onSort(pickSort(itemType, e.target.value as SortKey))}
          >
            {SORT_OPTIONS[itemType].map((o) => (
              <option key={o.key} value={o.key}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <button
          className="mem-chip"
          title="押すと逆の順にする"
          onClick={() =>
            props.onSort({ key: sort.key, order: sort.order === "desc" ? "asc" : "desc" })
          }
        >
          {sort.order === "desc" ? "↓" : "↑"} {orderWord(itemType, sort)}
        </button>
        {props.menu}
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
                  {"aliases" in item && item.aliases.length > 0 && (
                    <span className="mem-dim">(別名: {item.aliases.join("、")})</span>
                  )}
                </span>
                <span className="mem-item__meta">
                  {"category" in item && (
                    <span>#{CATEGORY_LABEL[item.category] ?? item.category}</span>
                  )}
                  {"aliases" in item && <span>#{ENTITY_KIND_LABEL[item.kind] ?? item.kind}</span>}
                  {/* 「いつから」で並べたときは、下の「〇年〇月〇日から」だけにする(日付が2つ並ぶと紛れる) */}
                  {sort.key !== "valid_from" && <time>{shortDate(rowDate(item, sort))}</time>}
                  {sort.key === "importance" && itemType !== "entity" && (
                    <span>重要度 {item.importance.toFixed(2)}</span>
                  )}
                  {sort.key === "valid_from" && "valid_from" in item && (
                    <span>
                      {item.valid_from
                        ? `${whenText(item.valid_from)}から`
                        : "いつからか分からない"}
                    </span>
                  )}
                  {(item.origin === "inferred" || item.origin === "confirmed") && (
                    <span className={`mem-badge mem-origin--${item.origin}`}>
                      {ORIGIN_LABEL[item.origin]}
                    </span>
                  )}
                  {item.status !== "active" && (
                    <span className="mem-badge mem-badge--dim">{STATUS_LABEL[item.status]}</span>
                  )}
                  {"archived_at" in item && isArchived(item) && (
                    <span className="mem-badge mem-badge--dim">しまった</span>
                  )}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
