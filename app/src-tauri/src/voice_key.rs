//! 声で話しかけるキー(ADR 0125 PR3)。
//!
//! シェルはキーの「押した」「離した」を画面(チャット窓の JS)へ知らせるだけ。
//! コアへの指示(聞き始め・終わり)とエヴァの声を止めるのは画面の仕事
//! (features/voice/voiceKey.ts)。シェルに HTTP の通信を持たせないため。
//!
//! - 長く押す = 押している間だけ聞く。短く押す = 黙ったら自動で終わる(押し直しても終わる)
//! - 既定は Alt+Q。Alt+Space はチャット、Ctrl+Space は日本語入力の切替と重なるので使わない
//! - 環境変数 SENTINEL_VOICE_HOTKEY で上書きできる。登録できなければ次の候補へ

use std::sync::Mutex;

use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

/// 画面へ送る知らせの名前。中身は "down"(押した)か "up"(離した)
pub const VOICE_KEY_EVENT: &str = "voice-key";

/// 既定のキーの候補(先頭から順に登録を試す)
const CANDIDATES: &[&str] = &["Alt+Q", "Ctrl+Alt+Q", "Ctrl+Shift+Q"];

/// 実際に登録できたキー(歯車に出す)
#[derive(Default)]
pub struct VoiceKeyState(pub Mutex<Option<String>>);

#[tauri::command]
pub fn get_voice_hotkey(state: tauri::State<'_, VoiceKeyState>) -> Option<String> {
    state.0.lock().unwrap().clone()
}

/// キーを登録する。他のアプリが使っていて登録できなくても、アプリは起動を続ける
/// (画面のマイクボタンからも話しかけられるため。PR4)
pub fn register(app: &AppHandle) {
    let from_env = std::env::var("SENTINEL_VOICE_HOTKEY").ok();
    let candidates: Vec<&str> = from_env
        .as_deref()
        .into_iter()
        .chain(CANDIDATES.iter().copied())
        .collect();

    for key in candidates {
        let shortcut: Shortcut = match key.parse() {
            Ok(s) => s,
            Err(e) => {
                eprintln!("[voice-key] '{key}' を解釈できません: {e}");
                continue;
            }
        };
        let handle = app.clone();
        let registered = app
            .global_shortcut()
            .on_shortcut(shortcut, move |_app, _sc, event| {
                // 押した・離したの両方を画面へ送る(長押しか短く押したかは画面が時間で決める)
                let what = if event.state() == ShortcutState::Pressed {
                    "down"
                } else {
                    "up"
                };
                let _ = handle.emit(VOICE_KEY_EVENT, what);
            });
        match registered {
            Ok(()) => {
                eprintln!("[voice-key] {key} を登録しました");
                *app.state::<VoiceKeyState>().0.lock().unwrap() = Some(key.to_string());
                return;
            }
            Err(e) => eprintln!("[voice-key] {key} を登録できません: {e}"),
        }
    }
    eprintln!("[voice-key] 声のキーなしで起動します");
}
