import { useEffect, useState } from "react";
import { errText, type CoreInfo } from "../../api/client";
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
  isWhen,
  itemText,
  itemTypeOf,
  localTime,
  patch,
  post,
  whenText,
  type Detail,
  type Done,
  type Entity,
  type EntityKind,
  type Fact,
  type ItemType,
} from "./memoryApi";
import { PopMenu } from "./PopMenu";
import { PurgeDialog } from "./PurgeDialog";

type Run = (label: string, action: () => Promise<Done | null>) => Promise<void>;

/**
 * 選んだ記憶の詳細(右側)。中身・確かさ・出典・つながり・変更の記録を出し、
 * 直す・固定・確かめるのボタンを置く。しまう・忘れる・完全に削除は、ふだんの操作と
 * 押し間違えないよう「…」の中に入れる。項目も、よく見るもの以外は「くわしく」に畳む。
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
        {/* 状態は、使っている記憶なら当たり前なので出さない */}
        {(!active || archived) && (
          <>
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
          </>
        )}
        {fact && (
          <>
            <dt>いつから</dt>
            <dd>{fact.valid_from ? whenText(fact.valid_from) : "分からない"}</dd>
            {fact.valid_to && (
              <>
                <dt>いつまで</dt>
                <dd>
                  {whenText(fact.valid_to)}
                  <span className="mem-dim mem-small"> 状況が変わるまでは正しかった</span>
                </dd>
              </>
            )}
            {/* 期限は、付いている記憶(予定など)でだけ大事なので、あるときだけ出す */}
            {fact.expires_at && (
              <>
                <dt>期限</dt>
                <dd>{fact.expires_at}</dd>
              </>
            )}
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
      </dl>
      <details className="mem-fold">
        <summary>くわしく</summary>
        <dl className="mem-facts">
          {fact && (
            <>
              <dt>分類</dt>
              <dd>{CATEGORY_LABEL[fact.category] ?? fact.category}</dd>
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
          {(fact || entity) && (
            <>
              <dt>{fact ? "直した" : "最近出た"}</dt>
              <dd>{localTime((fact ?? entity)!.updated_at)}</dd>
            </>
          )}
        </dl>
      </details>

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
          {archived && (
            <button
              title="ふだんどおり思い出すようにする"
              onClick={() =>
                void run("しまうのをやめました", () => call<Done>(core, `${path}/restore`, post()))
              }
            >
              しまうのをやめる
            </button>
          )}
          {item.status === "forgotten" && (
            <button
              onClick={() =>
                void run("思い出すようにしました", () =>
                  call<Done>(core, `${path}/restore`, post()),
                )
              }
            >
              思い出す
            </button>
          )}
          <PopMenu label="…" title="ほかの操作" closeOnPick>
            {active && !archived && itemType !== "entity" && (
              <button
                title="ふだんは思い出さず、話題がはっきり合ったときだけ思い出す"
                onClick={() =>
                  void run("しまいました", () => call<Done>(core, `${path}/archive`, post()))
                }
              >
                しまう
              </button>
            )}
            {active && (
              <button
                title="思い出さなくする(行も会話の原文も残り、あとで戻せる)"
                onClick={() =>
                  void run("忘れさせました(思い出さなくなります)", () =>
                    call<Done>(core, `${path}/forget`, post()),
                  )
                }
              >
                忘れる
              </button>
            )}
            <button className="mem-danger" onClick={() => setPurging(true)}>
              完全に削除…
            </button>
          </PopMenu>
        </div>
      )}

      {detail.versions && detail.versions.length > 0 && (
        <>
          <h2>移り変わり</h2>
          <ol className="mem-versions">
            {detail.versions.map((v) => (
              <li
                key={v.id}
                className={`mem-version${v.current ? " mem-version--current" : ""}${
                  v.ended === "corrected" ? " mem-version--wrong" : ""
                }`}
              >
                <span className="mem-version__when">{versionWhen(v)}</span>
                {v.current ? (
                  <span>{v.content}</span>
                ) : (
                  <button className="mem-link" onClick={() => props.onSelect(v.id, "fact")}>
                    {v.content}
                  </button>
                )}
                <span className="mem-dim mem-small">
                  {v.ended === "changed"
                    ? "状況が変わった(その時は正しかった)"
                    : v.ended === "corrected"
                      ? "置き換えた(間違い・言い直し・重複のまとめ)"
                      : v.status === "active"
                        ? "今"
                        : (STATUS_LABEL[v.status] ?? v.status)}
                </span>
              </li>
            ))}
          </ol>
        </>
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

      <details className="mem-fold">
        <summary>変更の記録({detail.history.length}件)</summary>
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
      </details>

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

/** 版の期間。「2026年4月 〜 2026年10月」「2026年10月 〜」。いつからが無ければ覚えた日 */
function versionWhen(v: NonNullable<Detail["versions"]>[number]): string {
  const from = v.valid_from
    ? whenText(v.valid_from)
    : `${localTime(v.created_at).split(" ")[0]}に覚えた`;
  if (v.ended === "corrected") return from;
  return v.valid_to ? `${from} 〜 ${whenText(v.valid_to)}` : `${from} 〜`;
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
  // 段階6: いつから(年だけ・年月・年月日のどれでも)と、文を直す理由(状況が変わった)
  const [since, setSince] = useState(fact?.valid_from ?? "");
  const [changed, setChanged] = useState(false);
  const textChanged = text.trim() !== itemText(item);
  const sinceBad = since.trim() !== "" && !isWhen(since);

  const save = () => {
    const changes: Record<string, unknown> = {};
    if (textChanged) changes[fact ? "content" : "summary"] = text.trim();
    if (fact && (since.trim() || null) !== (fact.valid_from ?? null)) {
      changes.valid_from = since.trim() || null;
    }
    if (fact && textChanged && changed) changes.changed = true;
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
      {fact && textChanged && (
        <label className="mem-check">
          <input type="checkbox" checked={changed} onChange={(e) => setChanged(e.target.checked)} />
          状況が変わった(前の文も、その時は正しかった)
        </label>
      )}
      {fact && textChanged && (
        <p className="mem-dim mem-small">
          {changed
            ? "前の文は「いつまで」が付いた版として残り、移り変わりで見られます。いつからが空なら今日からにします。"
            : "印を付けなければ、前の文は「間違いだった」版になります(いつからは引き継ぎます)。"}
        </p>
      )}
      {fact && (
        <label>
          いつから(例: 2020、2020-05、2020-05-03。空 = 分からない)
          <input
            value={since}
            placeholder={changed && textChanged ? "空なら今日" : ""}
            aria-invalid={sinceBad}
            onChange={(e) => setSince(e.target.value)}
          />
        </label>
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
        <button className="mem-primary" onClick={save} disabled={!text.trim() || sinceBad}>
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
