/**
 * 歯車の「道具」:つなぐアプリ(ADR 0133)。今は Google カレンダーだけ。
 *
 * はじめの1回だけ、Google で自分用の登録を作り、ID とシークレットを入れてもらう。
 * そのあとは「つなぐ」→ ブラウザで許可、で使える。
 * ログインはコアが裏で待つので、この画面は「接続中」の間だけ、様子を聞き直す。
 */
import { useCallback, useEffect, useState } from "react";
import { api, errText, resolveCore } from "../../api/client";
import { openExternal } from "../search/sources";
import { Hint } from "../settings/ui";
import {
  calendarOptions,
  changedText,
  GOOGLE_SETUP_URL,
  STATE_LABELS,
  type CalendarItem,
  type Connection,
} from "./connection";

const BASE = "/connections/calendar";
// ログインを待つ間、様子を聞き直す間隔(ミリ秒)
const POLL_MS = 1500;

export function ConnectionsField() {
  const [conn, setConn] = useState<Connection | null>(null);
  const [calendars, setCalendars] = useState<CalendarItem[]>([]);
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setConn(await api<Connection>(await resolveCore(), BASE));
    } catch (e) {
      setError(`読み込めませんでした: ${errText(e)}`);
    }
  }, []);

  useEffect(() => {
    void (async () => {
      await load();
    })();
  }, [load]);

  const state = conn?.state;
  useEffect(() => {
    if (state !== "connecting") return;
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer); // ログインが終わった・歯車を閉じたら、聞くのをやめる
  }, [state, load]);

  useEffect(() => {
    if (state !== "connected") return;
    let alive = true; // 読んでいる間に切られたら、古い一覧を出さない
    void (async () => {
      try {
        const core = await resolveCore();
        const got = await api<{ calendars: CalendarItem[] }>(core, `${BASE}/calendars`);
        if (alive) setCalendars(got.calendars);
      } catch (e) {
        if (!alive) return;
        setError(errText(e));
        void load(); // ログイン切れに気づいたのかもしれないので、様子も読み直す
      }
    })();
    return () => {
      alive = false;
    };
  }, [state, load]);

  /** コアに1つ頼み、返ってきた様子で描き直す。うまくいったら true */
  const send = async (method: string, path: string, body?: unknown): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      const core = await resolveCore();
      setConn(
        await api<Connection>(core, `${BASE}${path}`, {
          method,
          body: body === undefined ? undefined : JSON.stringify(body),
        }),
      );
      return true;
    } catch (e) {
      setError(errText(e));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const saveClient = async () => {
    const body = { client_id: clientId, client_secret: secret };
    if (await send("PUT", "/client", body)) {
      setClientId("");
      setSecret(""); // 保存したら、画面には残さない
    }
  };

  if (!conn) return <p className="settings__note">{error ?? "読み込み中…"}</p>;
  const shownError = error ?? conn.error;
  return (
    <div className="settings__field">
      <span>つなぐアプリ</span>
      <dl className="settings__info tools-conn__info">
        <dt>Google カレンダー</dt>
        <dd>{STATE_LABELS[conn.state]}</dd>
      </dl>

      {conn.state === "no_client" && (
        <>
          <Hint summary="はじめに1回だけ、Google で自分用の登録を作ります(無料)。">
            <ol className="tools-conn__steps">
              <li>「Google の登録ページを開く」を押し、カレンダーを使うアカウントで入ります。</li>
              <li>プロジェクトは「Create a new project(新しく作る)」を選びます。</li>
              <li>名前を付けます(例: EVA)。</li>
              <li>
                「Use this client for an AI-powered agent(AI
                エージェントに使う)」にチェックが付いていることを確かめます。
              </li>
              <li>規約に同意して進み、出てきたクライアント ID とシークレットを下に貼ります。</li>
            </ol>
          </Hint>
          <div className="settings__buttons">
            <button className="settings__btn" onClick={() => void openExternal(GOOGLE_SETUP_URL)}>
              Google の登録ページを開く
            </button>
          </div>
          <input
            className="settings__input"
            value={clientId}
            autoComplete="off"
            placeholder="クライアント ID(….apps.googleusercontent.com)"
            aria-label="クライアント ID"
            onChange={(e) => setClientId(e.target.value)}
          />
          <input
            className="settings__input"
            type="password"
            value={secret}
            autoComplete="off"
            placeholder="クライアント シークレット"
            aria-label="クライアント シークレット"
            onChange={(e) => setSecret(e.target.value)}
          />
          <div className="settings__buttons">
            <button
              className="settings__btn"
              disabled={busy || !clientId.trim() || !secret.trim()}
              onClick={() => void saveClient()}
            >
              保存
            </button>
          </div>
          <small className="settings__note">
            シークレットは Windows の資格情報マネージャーに保存し、設定ファイルには残しません。
          </small>
        </>
      )}

      {conn.state === "changed" && (
        <small className="settings__note">
          Google の側で「{changedText(conn.changed)}
          」の仕組みが変わったので、止めています。続けて使うなら「確認して使う」を押してください。
        </small>
      )}

      {(conn.state === "connected" || conn.state === "changed") && (
        <label className="settings__field">
          <span>予定を入れるカレンダー</span>
          <select
            className="settings__select"
            value={conn.calendar?.id ?? ""}
            disabled={busy || conn.state === "changed"}
            onChange={(e) => void send("PUT", "/target", { calendar_id: e.target.value || null })}
          >
            <option value="">自分のメインのカレンダー</option>
            {calendarOptions(calendars, conn.calendar).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
      )}

      {conn.state !== "no_client" && (
        <div className="settings__buttons">
          {(conn.state === "disconnected" || conn.state === "expired") && (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void send("POST", "/connect")}
            >
              {conn.state === "expired" ? "つなぎ直す" : "つなぐ"}
            </button>
          )}
          {conn.state === "connecting" && (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void send("POST", "/cancel")}
            >
              やめる
            </button>
          )}
          {conn.state === "changed" && (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void send("POST", "/accept")}
            >
              確認して使う
            </button>
          )}
          {(conn.state === "connected" || conn.state === "changed") && (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void send("POST", "/disconnect")}
            >
              切る
            </button>
          )}
          {conn.state === "disconnected" && (
            <button
              className="settings__btn"
              disabled={busy}
              onClick={() => void send("DELETE", "/client")}
            >
              登録を入れ直す
            </button>
          )}
        </div>
      )}
      {shownError && <p className="settings__error">{shownError}</p>}
    </div>
  );
}
