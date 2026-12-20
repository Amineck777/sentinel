/**
 * 歯車画面の共通部品(ADR 0126 PR1)。
 *
 * 以前は欄ごとに label と input を手で書いていて、行の高さや説明の出し方がばらばらだった。
 * よく使う3種類(オン・オフ / 選ぶ / スライダー)と、長い説明をたたむ「?」をここにまとめ、
 * どの欄も同じ見た目になるようにする。中身の値や保存のしかたは呼ぶ側が決める(部品は表示だけ)。
 */
import { useId, useState, type ReactNode } from "react";

/**
 * オン・オフの1行。左に名前、右にチェックボックス。
 * `child` は親の設定に従う子の設定(例: 吹き出しオフのときの「消すまでの秒数」)で、少し字下げする。
 */
export function ToggleRow(props: {
  label: ReactNode;
  checked: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
  child?: boolean;
  hint?: ReactNode;
}) {
  const { label, checked, onChange, disabled, child, hint } = props;
  const h = useHint(hint);
  return (
    <div className={rowClass(child, disabled)}>
      <label className="settings__row">
        <span>
          {label}
          {h.button}
        </span>
        <input
          type="checkbox"
          checked={checked}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
        />
      </label>
      {h.body}
    </div>
  );
}

/** 選択肢から1つ選ぶ欄。名前を上、選ぶ箱を下に置く */
export function SelectField<T extends string | number>(props: {
  label: ReactNode;
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (value: T) => void;
  disabled?: boolean;
  child?: boolean;
  hint?: ReactNode;
}) {
  const { label, value, options, onChange, disabled, child, hint } = props;
  const h = useHint(hint);
  return (
    <div className={rowClass(child, disabled)}>
      <label className="settings__field">
        <span>
          {label}
          {h.button}
        </span>
        <select
          className="settings__select"
          value={String(value)}
          disabled={disabled}
          onChange={(e) => {
            // select は文字列しか返さないので、元の選択肢から型ごと探し直す
            const picked = options.find((o) => String(o.value) === e.target.value);
            if (picked) onChange(picked.value);
          }}
        >
          {options.map((o) => (
            <option key={String(o.value)} value={String(o.value)}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
      {h.body}
    </div>
  );
}

/** スライダーの欄。名前の中に今の値を入れて渡す(例: 「表情の強さ: 45%」) */
export function SliderField(props: {
  label: ReactNode;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (value: number) => void;
  disabled?: boolean;
  child?: boolean;
  hint?: ReactNode;
}) {
  const { label, value, min, max, step, onChange, disabled, child, hint } = props;
  const h = useHint(hint);
  return (
    <div className={rowClass(child, disabled)}>
      <label className="settings__field">
        <span>
          {label}
          {h.button}
        </span>
        <input
          type="range"
          min={min}
          max={max}
          step={step}
          value={value}
          disabled={disabled}
          onChange={(e) => onChange(Number(e.target.value))}
        />
      </label>
      {h.body}
    </div>
  );
}

/**
 * 説明文。1行目(`summary`)はいつも見せ、続き(children)は「?」を押したときだけ開く。
 * 長い説明で画面が埋まらないようにするため(設計 v0.1「長い説明文」)。
 */
export function Hint(props: { summary: ReactNode; children: ReactNode }) {
  const h = useHint(props.children);
  return (
    <div className="settings__hint">
      <p className="settings__note">
        {props.summary}
        {h.button}
      </p>
      {h.body}
    </div>
  );
}

/**
 * 「?」ボタンと、押したら開く説明の本文を作る。本文が無ければどちらも null。
 * ボタンは label の中に置くことがあるが、ボタンを押してもチェックボックスは切り替わらない
 * (label の中のボタンは、それ自体が押されたものとして扱われるため)。念のため既定動作も止める。
 */
function useHint(body: ReactNode | undefined): { button: ReactNode; body: ReactNode } {
  const [open, setOpen] = useState(false);
  const id = useId();
  if (!body) return { button: null, body: null };
  return {
    button: (
      <button
        type="button"
        className="settings__hint-btn"
        aria-expanded={open}
        aria-controls={id}
        aria-label={open ? "説明を閉じる" : "説明を開く"}
        title={open ? "説明を閉じる" : "説明を開く"}
        onClick={(e) => {
          e.preventDefault();
          setOpen((v) => !v);
        }}
      >
        ?
      </button>
    ),
    body: open ? (
      <div id={id} className="settings__note settings__hint-body">
        {body}
      </div>
    ) : null,
  };
}

/** 子の設定は字下げ、使えないときは薄くする(どちらも CSS で) */
function rowClass(child?: boolean, disabled?: boolean): string {
  return [
    "settings__item",
    child ? "settings__item--child" : "",
    disabled ? "settings__item--off" : "",
  ]
    .filter(Boolean)
    .join(" ");
}
