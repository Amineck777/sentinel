import { openExternal, shortDate, type SourceSet } from "./sources";

/**
 * 返答の下に並べる出典(ADR 0119)。番号は返答の中の [1] と対応する。
 * 押すと既定のブラウザで開く。リンクにするのはコアが渡した URL だけ
 * (返答の中にエヴァが書いた URL はリンクにしない。怪しいサイトへの誘導を防ぐため)
 */
export function SourceList({ set }: { set: SourceSet }) {
  if (set.tool_id === "knowledge") {
    // 手元の資料(知識)を使った返答。ネットには出ていないので、リンクではなくファイルの場所を出す
    return (
      <div className="sources">
        <p className="sources__query">手元の資料</p>
        <ol className="sources__list">
          {set.sources.map((s) => (
            <li key={s.n} className="sources__file" title={s.domain}>
              <span className="sources__n">[{s.n}]</span>
              <span className="sources__title">{s.title}</span>
              <span className="sources__domain">{s.domain}</span>
            </li>
          ))}
        </ol>
      </div>
    );
  }
  return (
    <div className="sources">
      <p className="sources__query">
        {set.query ? `検索語「${set.query}」` : "読んだページ"}
        <span className="sources__hint">(外へ出たのはこの言葉だけです)</span>
      </p>
      <ol className="sources__list">
        {set.sources.map((s) => (
          <li key={s.n}>
            <button
              type="button"
              className="sources__link"
              title={s.url}
              onClick={() => void openExternal(s.url)}
            >
              <span className="sources__n">[{s.n}]</span>
              <span className="sources__title">{s.title}</span>
              <span className="sources__domain">
                {s.domain}
                {shortDate(s.published) && ` ・ ${shortDate(s.published)}`}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}
