//! アバターの衣装(部位ごとの表示/非表示)。学習ノート 18。
//!
//! 部位の一覧(マテリアル名)は、モデルを読み込んだアバター窓にしか分からない。
//! いっぽう、チェックボックスを並べる設定画面はメイン窓にある。そこで
//!
//!   アバター窓 ──report_avatar_parts──> ここ(覚えておく) ──avatar://parts──> 設定画面
//!                                        ↑ get_avatar_parts(後から開いた設定画面が聞く)
//!
//! と Rust が仲立ちする。部位の一覧は「いま読み込んでいるモデルの事実」なので保存しない
//! (起動のたびにアバター窓が報告し直す)。保存するのは「どれを隠したか」だけで、
//! それは設定(settings.rs の avatar_hidden_parts)に入る。

use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, State};

pub const PARTS_EVENT: &str = "avatar://parts";

/// いまアバター窓が表示しているモデルの部位
#[derive(Clone, Serialize, Deserialize, Debug)]
#[serde(rename_all = "camelCase")]
pub struct AvatarParts {
    /// どのモデルの一覧か(設定の avatar_model_path と同じ文字列)。
    /// 設定画面はこれが今のモデルと一致するときだけ一覧を出す
    pub model_path: String,
    /// 部位の名前(マテリアル名。輪郭線はまとめ済み)
    pub parts: Vec<String>,
}

#[derive(Default)]
pub struct PartsState(pub Mutex<Option<AvatarParts>>);

/// アバター窓が「このモデルの部位はこれ」と知らせる。覚えて、設定画面へも配る
#[tauri::command]
pub fn report_avatar_parts(app: AppHandle, state: State<'_, PartsState>, parts: AvatarParts) {
    *state.0.lock().unwrap() = Some(parts.clone());
    let _ = app.emit(PARTS_EVENT, &parts);
}

/// 設定画面を開いたときに、今わかっている部位の一覧を聞く(まだ読み込んでいなければ None)
#[tauri::command]
pub fn get_avatar_parts(state: State<'_, PartsState>) -> Option<AvatarParts> {
    state.0.lock().unwrap().clone()
}
