import type { SourceSet } from "../search/sources";

/** system は画面だけのお知らせ(キャラ切替など)。会話の発言ではない */
export type Msg = {
  role: "user" | "assistant" | "system";
  text: string;
  pending?: boolean;
  /** ネット検索の結果を使って答えた返答の出典(ADR 0119)。返答の下に並べる */
  sources?: SourceSet;
  /** 声で話して送った発言(ADR 0125)。吹き出しに小さなマイクの印を付ける */
  voice?: boolean;
};

/** 検索している最中の様子(上の帯の SEARCHING と、入力欄の上の一行に出す) */
export type Searching = { query: string | null; url: string | null };

export type Character = { id: string; display_name: string; valid: boolean };

export type Health = {
  llm_reachable: boolean;
  active_character: string | null;
  /** 今のキャラで使うモデル名(キャラが指定しなければ config.yaml の llm.chat_model) */
  chat_model?: string;
  version: string;
};
