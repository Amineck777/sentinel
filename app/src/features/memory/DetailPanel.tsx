import { useEffect, useState } from "react";
import type { CoreInfo } from "../../api/client";
import { errText } from "./MemoryApp";
import {
  ACTION_LABEL,
  ACTOR_LABEL,
  CATEGORY_LABEL,
  ENTITY_KINDS,
  ENTITY_KIND_LABEL,
  INFERRED_TYPES,
  ORIGIN_LABEL,
  STATUS_LABEL,
  call,
  isArchived,
  itemText,
  itemTypeOf,
  localTime,
  patch,
  post,
  type Detail,
  type Done,
  type Entity,
  type EntityKind,
  type Fact,
  type ItemType,
} from "./memoryApi";
import { PurgeDialog } from "./PurgeDialog";

type Run = (label: string, action: () => Promise<Done | null>) => Promise<void>;

/**
 * 選んだ記憶の詳細(右側)。中身・確かさ・出典・つながり・変更の記録を出し、
 * 直す・固定・確かめる・忘れる・完全に削除の操作を置く。
 * もの(人物・概念など。段階3)は、名前・種類・別名を直せる。
 */
export function DetailPanel(props: {
  core: CoreInfo;
  itemType: ItemType;
  itemId: string;
  categories: string[];
  version: number;
  run: Run;
  onUndo: (batch: string) => void;
  onClose: () => void;
  onSelect: (id: string, kind: ItemType) => void;
}) {
  const { core, itemType, itemId, run } = props;
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [purging, setPurging] = useState(false);

  useEffect(() => {
    let alive = true;
    call<Detail>(core, `/memory/items/${itemType}/${itemId}`).then(
      (d) => alive && setDetail(d),
      (e: unknown) => alive && setError(errText(e)),
    );
    return () => {
      alive = false;
    };
  }, [core, itemType, itemId, props.version]);

  if (error) {
    return (
      <aside className="mem-detail">
        <Head onClose={props.onClose} />
        <p className="mem-empty">{error}</p>
      </aside>
    );
  }
  if (!detail) return <aside className="mem-detail" aria-busy="true" />;

  const item = detail.item;
  const fact = itemType === "fact" ? (item as Fact) : null;
  const entity = itemType === "entity" ? (item as Entity) : null;
  const confidence = fact?.confidence ?? entity?.confidence;
  const path = `/memory/items/${itemType}/${itemId}`;
  const active = item.status === "active";
  // しまった記憶(段階5)。直す・忘れるはそのままでき、「しまうのをやめる」で戻す
  const archived = "archived_at" in item && isArchived(item);
  /** 推測の線を確かめる・却下する。選んでいる記憶はそのまま(線の ID を選び直さない) */
  const judge = async (edgeId: string, verdict: "confirm" | "reject"): Promise<Done> => {
    const done = await call<Done>(core, `/memory/edges/${edgeId}/${verdict}`, post());
    return { batch_id: done.batch_id, item_id: itemId };
  };

  return (
    <aside className="mem-detail" aria-label="記憶の詳細">
      <Head onClose={props.onClose} />
      {editing ? (
        <EditForm
          detail={detail}
          categories={props.categories}
          onCancel={() => setEditing(false)}
          onSave={(changes) => {
            setEditing(false);
            void run("直しました", () => call<Done>(core, path, patch(changes)));
          }}
        />
      ) : (
        <p className="mem-detail__text">{itemText(item)}</p>
      )}

      <dl className="mem-facts">
        <dt>確かさ</dt>
        <dd>
          <span className={`mem-badge mem-origin--${item.origin}`}>
            {ORIGIN_LABEL[item.origin]}
          </span>
          {confidence !== undefined && (
            <span className="mem-dim"> {Math.round(confidence * 100)}%</span>
          )}
        </dd>
        <dt>状態</dt>
        <dd>
          {archived
            ? `しまった(${localTime((item as Fact).archived_at)})`
            : (STATUS_LABEL[item.status] ?? item.status)}
          {archived && (
            <span className="mem-dim mem-small">
              {" "}
              ふだんは思い出さず、話題がはっきり合ったときだけ思い出します
            </span>
          )}
        </dd>
        {fact && (
          <>
            <dt>分類</dt>
            <dd>{CATEGORY_LABEL[fact.category] ?? fact.category}</dd>
            <dt>期限</dt>
            <dd>{fact.expires_at ?? "なし"}</dd>
            <dt>固定</dt>
            <dd>{fact.pinned ? "いつも覚えておく" : "話題に合うときだけ"}</dd>
          </>
        )}
        {entity && (
          <>
            <dt>種類</dt>
            <dd>{ENTITY_KIND_LABEL[entity.kind] ?? entity.kind}</dd>
            <dt>別名</dt>
            <dd>{entity.aliases.length > 0 ? entity.aliases.join("、") : "なし"}</dd>
          </>
        )}
        <dt>重要度</dt>
        <dd>{item.importance.toFixed(2)}</dd>
        <dt>{fact ? "覚えた" : entity ? "初めて出た" : "会話"}</dt>
        <dd>
          {fact || entity
            ? localTime((fact ?? entity)!.created_at)
            : `${localTime((item as { started_at: string }).started_at)} 〜`}
        </dd>
      </dl>

      {!editing && (
        <div className="mem-actions">
          {active && <button onClick={() => setEditing(true)}>直す</button>}
          {fact && active && (
            <button
              onClick={() =>
                void run(fact.pinned ? "固定を外しました" : "いつも覚えておくようにしました", () =>
                  call<Done>(core, path, patch({ pinned: !fact.pinned })),
                )
              }
            >
              {fact.pinned ? "固定を外す" : "固定する"}
            </button>
          )}
          {active && item.origin !== "confirmed" && (
            <button
              title="合っていると確かめる(推測なら事実にする)"
              onClick={() =>
                void run("確かめた印を付けました", () =>
                  call<Done>(core, `${path}/confirm`, post()),
                )
              }
            >
              合っている
            </button>
          )}
          {active && itemType !== "entity" && (
            <button
              title={
                archived
                  ? "ふだんどおり思い出すようにする"
                  : "ふだんは思い出さず、話題がはっきり合ったときだけ思い出す"
              }
              onClick={() =>
                void run(archived ? "しまうのをやめました" : "しまいました", () =>
                  call<Done>(core, `${path}/${archived ? "restore" : "archive"}`, post()),
                )
              }
            >
              {archived ? "しまうのをやめる" : "しまう"}
            </button>
          )}
          {active ? (
            <button
              onClick={() =>
                void run("忘れさせました(思い出さなくなります)", () =>
                  call<Done>(core, `${path}/forget`, post()),
                )
              }
            >
              忘れる
            </button>
          ) : item.status === "forgotten" ? (
            <button
              onClick={() =>
                void run("思い出すようにしました", () =>
                  call<Done>(core, `${path}/restore`, post()),
                )
              }
            >
              思い出す
            </button>
          ) : null}
          <button className="mem-danger" onClick={() => setPurging(true)}>
            完全に削除
          </button>
        </div>
      )}

      {detail.edges.length > 0 && (
        <>
          <h2>つながり</h2>
          <ul className="mem-edges">
            {detail.edges.map((e) => {
              const out = e.src === itemId;
              const other = out ? e.dst : e.src;
              const label = out ? e.dst_label : e.src_label;
              const otherKind = out ? e.dst_kind : e.src_kind;
              const kind = otherKind ? itemTypeOf(otherKind) : itemType;
              return (
                <li key={e.id}>
                  <span className="mem-dim">
                    {relationText(e.type, out, itemType, otherKind ?? itemType)}:
                  </span>{" "}
                  <button className="mem-link" onClick={() => props.onSelect(other, kind)}>
                    {label ?? "(削除済み)"}
                  </button>
                  {INFERRED_TYPES.has(e.type) && (
                    <span className={`mem-badge mem-origin--${e.origin}`}>
                      {e.origin === "confirmed"
                        ? "確認済み"
                        : `AI の推測 ${Math.round(e.confidence * 100)}%`}
                    </span>
                  )}
                  {e.rationale && <div className="mem-dim mem-small">{e.rationale}</div>}
                  {INFERRED_TYPES.has(e.type) && e.origin === "inferred" && (
                    <div className="mem-judge">
                      <button
                        className="mem-link"
                        onClick={() => void run("関係を確かめました", () => judge(e.id, "confirm"))}
                      >
                        合っている
                      </button>
                      <button
                        className="mem-link"
                        onClick={() =>
                          void run("違う関係として外しました(もう推測しません)", () =>
                            judge(e.id, "reject"),
                          )
                        }
                      >
                        違う
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}

      <h2>変更の記録</h2>
      <ol className="mem-history">
        {[...detail.history].reverse().map((h) => (
          <li key={h.id}>
            <span>
              {ACTOR_LABEL[h.actor] ?? h.actor}が{ACTION_LABEL[h.action] ?? h.action}
            </span>
            <time className="mem-dim">{localTime(h.created_at)}</time>
            {h.undone_by ? (
              <span className="mem-dim">取り消し済み</span>
            ) : (
              <button className="mem-link" onClick={() => props.onUndo(h.batch_id)}>
                元に戻す
              </button>
            )}
          </li>
        ))}
        {detail.history.length === 0 && <li className="mem-dim">記録はありません</li>}
      </ol>

      {purging && (
        <PurgeDialog
          core={core}
          itemType={itemType}
          itemId={itemId}
          onCancel={() => setPurging(false)}
          onDone={(text) => {
            setPurging(false);
            props.onClose();
            void run(text, async () => null);
          }}
        />
      )}
    </aside>
  );
}

/**
 * つながりの名前。向きのある関係は、この記憶から見た相手の呼び方にする。
 * self は今見ている記憶の種類、otherKind は相手のノードの kind(人物なら person)。
 */
function relationText(type: string, out: boolean, self: ItemType, otherKind: string): string {
  if (type === "mentions") {
    const other =
      otherKind === "fact"
        ? "事実"
        : otherKind === "episode"
          ? "会話"
          : (ENTITY_KIND_LABEL[otherKind as EntityKind] ?? "もの");
    if (out) return self === "episode" ? `出てきた${other}` : `触れている${other}`;
    return otherKind === "episode" ? "出てきた会話" : `触れている${other}`;
  }
  const names: Record<string, [string, string]> = {
    supersedes: ["古い版", "新しい版"],
    precedes: ["次の出来事", "前の出来事"],
    similar_to: ["意味が近い", "意味が近い"],
    // AI の推測(段階3)。A → B の関係を、A から見た B、B から見た A の呼び方で
    causes: ["これが原因で起きたこと", "原因・きっかけ"],
    part_of: ["所属先・全体", "含まれるもの"],
    develops_into: ["発展した先", "発展する前"],
    depends_on: ["前提にしているもの", "これを前提にするもの"],
    related_to: ["関連", "関連"],
  };
  const pair = names[type];
  return pair ? pair[out ? 0 : 1] : type;
}

function Head(props: { onClose: () => void }) {
  return (
    <div className="mem-detail__head">
      <h1>詳細</h1>
      <button className="mem-close" onClick={props.onClose} aria-label="閉じる">
        ×
      </button>
    </div>
  );
}

/** 直す。事実の文を変えると、古い版は残したまま新しい版になる(上書きしない) */
function EditForm(props: {
  detail: Detail;
  categories: string[];
  onCancel: () => void;
  onSave: (changes: Record<string, unknown>) => void;
}) {
  const item = props.detail.item;
  if ("aliases" in item) {
    return <EntityForm entity={item} onCancel={props.onCancel} onSave={props.onSave} />;
  }
  return <TextForm {...props} />;
}

function TextForm(props: {
  detail: Detail;
  categories: string[];
  onCancel: () => void;
  onSave: (changes: Record<string, unknown>) => void;
}) {
  const item = props.detail.item;
  const fact = "content" in item ? (item as Fact) : null;
  const [text, setText] = useState(itemText(item));
  const [category, setCategory] = useState(fact?.category ?? "");
  const [importance, setImportance] = useState(item.importance);
  const [expires, setExpires] = useState(fact?.expires_at ?? "");

  const save = () => {
    const changes: Record<string, unknown> = {};
    if (text.trim() !== itemText(item)) changes[fact ? "content" : "summary"] = text.trim();
    if (importance !== item.importance) changes.importance = importance;
    if (fact && category !== fact.category) changes.category = category;
    if (fact && (expires || null) !== fact.expires_at) changes.expires_at = expires || null;
    if (Object.keys(changes).length === 0) props.onCancel();
    else props.onSave(changes);
  };

  return (
    <div className="mem-edit">
      <textarea value={text} rows={fact ? 3 : 5} onChange={(e) => setText(e.target.value)} />
      {fact && (
        <p className="mem-dim mem-small">
          文を直すと、元の文は「古い版」として残り、直した文が新しい版になります。
        </p>
      )}
      {fact && (
        <label>
          分類
          <select value={category} onChange={(e) => setCategory(e.target.value)}>
            {props.categories.map((c) => (
              <option key={c} value={c}>
                {CATEGORY_LABEL[c] ?? c}
              </option>
            ))}
          </select>
        </label>
      )}
      <label>
        重要度 {importance.toFixed(2)}
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={importance}
          onChange={(e) => setImportance(Number(e.target.value))}
        />
      </label>
      {fact && (
        <label>
          期限(予定・約束)
          <input type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
        </label>
      )}
      <div className="mem-actions">
        <button className="mem-primary" onClick={save} disabled={!text.trim()}>
          保存
        </button>
        <button onClick={props.onCancel}>やめる</button>
      </div>
    </div>
  );
}

/** ものを直す。名前・種類・別名を直すと「確認済み」になる(マスターが確かめた) */
function EntityForm(props: {
  entity: Entity;
  onCancel: () => void;
  onSave: (changes: Record<string, unknown>) => void;
}) {
  const { entity } = props;
  const [label, setLabel] = useState(entity.label);
  const [kind, setKind] = useState<EntityKind>(entity.kind);
  const [aliases, setAliases] = useState(entity.aliases.join("、"));
  const [importance, setImportance] = useState(entity.importance);

  const save = () => {
    const list = aliases
      .split(/[、,]/)
      .map((a) => a.trim())
      .filter(Boolean);
    const changes: Record<string, unknown> = {};
    if (label.trim() !== entity.label) changes.label = label.trim();
    if (kind !== entity.kind) changes.kind = kind;
    if (list.join("、") !== entity.aliases.join("、")) changes.aliases = list;
    if (importance !== entity.importance) changes.importance = importance;
    if (Object.keys(changes).length === 0) props.onCancel();
    else props.onSave(changes);
  };

  return (
    <div className="mem-edit">
      <label>
        名前
        <input value={label} maxLength={40} onChange={(e) => setLabel(e.target.value)} />
      </label>
      <label>
        種類
        <select value={kind} onChange={(e) => setKind(e.target.value as EntityKind)}>
          {ENTITY_KINDS.map((k) => (
            <option key={k} value={k}>
              {ENTITY_KIND_LABEL[k]}
            </option>
          ))}
        </select>
      </label>
      <label>
        別名(「、」で区切る)
        <input value={aliases} onChange={(e) => setAliases(e.target.value)} />
      </label>
      <p className="mem-dim mem-small">
        別名に入れた呼び方は、次の記憶づくりから同じものとして扱います。
      </p>
      <label>
        重要度 {importance.toFixed(2)}
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={importance}
          onChange={(e) => setImportance(Number(e.target.value))}
        />
      </label>
      <div className="mem-actions">
        <button className="mem-primary" onClick={save} disabled={!label.trim()}>
          保存
        </button>
        <button onClick={props.onCancel}>やめる</button>
      </div>
    </div>
  );
}
