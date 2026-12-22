/** タブの中の小さな切り替え(「様子」の 気持ち/夜の振り返り/申し送り、「記録」の3つ、一覧/グラフ) */
export function SubTabs<T extends string>(props: {
  label: string; // 読み上げ用の名前
  options: readonly { value: T; label: string }[];
  value: T;
  onPick: (v: T) => void;
}) {
  return (
    <div className="mem-seg" role="group" aria-label={props.label}>
      {props.options.map((o) => (
        <button
          key={o.value}
          className={o.value === props.value ? "on" : ""}
          aria-pressed={o.value === props.value}
          onClick={() => props.onPick(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
