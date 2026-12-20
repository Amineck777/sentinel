//! 起動画面(ADR 0127)。アプリを起動してからコアとつながり、エヴァの先読みが済むまでの間に出す窓。
//!
//! 流れ:
//!  1. setup で begin() を呼ぶ。設定で起動画面がオンなら splash 窓だけを見せ、アバターとチャットは隠したまま
//!  2. 画面(app/src/features/splash/)がコアの /v1/system/startup を見て段階を進める
//!  3. 準備ができたら画面が splash_done を呼ぶ → 起動画面を閉じ、今までどおりアバターとチャットを出す
//!
//! 起動画面がオフ・窓が見つからないときは、すぐに今までどおりの出し方をする(起動画面のせいで
//! アバターが出ないことが無いように)。

use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{AppHandle, Emitter, Manager};

use crate::{layout, settings, sidecar};

pub const SPLASH_WINDOW: &str = "splash";
/// アバターとチャットを出したことを全窓へ知らせるイベント。チャット窓はこれを待ってから
/// 起動のあいさつを始める(起動画面の裏でしゃべり出さないように)
pub const FINISHED_EVENT: &str = "splash://finished";

/// アバターとチャットを出したか。splash_done が2回呼ばれても(Esc と自動の重なりなど)1回だけ出す
static REVEALED: AtomicBool = AtomicBool::new(false);

/// 起動時に呼ぶ。起動画面を出したら true(アバターとチャットは splash_done で出す)
pub fn begin(app: &AppHandle, enabled: bool) -> bool {
    if enabled {
        if let Some(win) = app.get_webview_window(SPLASH_WINDOW) {
            let _ = win.center();
            if win.show().is_ok() {
                let _ = win.set_focus();
                return true;
            }
        }
    }
    reveal(app);
    false
}

/// 今までの起動の出し方: 設定どおりにアバターを出し、チャットをその横に置いて見せる
fn reveal(app: &AppHandle) {
    if REVEALED.swap(true, Ordering::SeqCst) {
        return;
    }
    let current = app
        .state::<settings::SettingsState>()
        .0
        .lock()
        .unwrap()
        .clone();
    settings::apply(app, &current);
    // アバターが見えてから、チャットをその横に置いて見せる(layout.rs)
    layout::after_shown(app);
    let _ = app.emit(FINISHED_EVENT, ());
}

/// 起動画面が終わったか(アバターとチャットを出したか)。起動画面がオフのときは起動直後から true。
/// チャット窓は、読み込みがイベントより遅れたときのために、まずこれを聞く
#[tauri::command]
pub fn splash_finished() -> bool {
    REVEALED.load(Ordering::SeqCst)
}

/// 起動画面が「準備ができた・先に開く・時間切れ」で消え終わったときに呼ぶ
#[tauri::command]
pub fn splash_done(app: AppHandle) {
    if let Some(win) = app.get_webview_window(SPLASH_WINDOW) {
        // 閉じる(destroy)と、起動画面の分のメモリも返せる。この窓は2度と使わない
        let _ = win.destroy();
    }
    reveal(&app);
}

/// 起動画面の「もう一度」: 配布版はコアを起動し直す。開発中はコアを手で起動するので何もしない
/// (画面はそのままコアを待ち直す)
#[tauri::command]
pub fn splash_retry(app: AppHandle) -> Result<(), String> {
    #[cfg(not(debug_assertions))]
    {
        sidecar::shutdown_core(&app);
        sidecar::spawn_core(&app).map_err(|e| e.to_string())?;
    }
    #[cfg(debug_assertions)]
    let _ = &app;
    Ok(())
}

/// 起動画面の「詳しく見る」: コアが最後に書いた数十行
#[tauri::command]
pub fn core_log_tail(state: tauri::State<'_, sidecar::CoreState>) -> Vec<String> {
    state.log_tail.lock().unwrap().iter().cloned().collect()
}

/// 起動画面の「閉じる」: アプリを終了する
#[tauri::command]
pub fn splash_quit(app: AppHandle) {
    app.exit(0);
}
