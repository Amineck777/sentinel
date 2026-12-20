//! どこでも効くキー(グローバルホットキー)をまとめて受け持つ(ADR 0126 PR2)。
//!
//! 以前はチャットのキー(main.rs)と声のキー(voice_key.rs)が別々に登録していて、
//! 変えるには環境変数を使うしかなかった。ここに3つのキーを集め、シェルの設定(settings.rs の
//! `hotkeys`)から読んで登録する。歯車でキーを変えたら、再起動せずに登録し直す。
//!
//! - チャット(既定 Alt+Space): 押すたびにチャット窓を出し入れ(avatar::toggle_chat)
//! - 声で話す(既定 Alt+Q): 押した・離したを画面へ知らせる。長押しか短く押したかは画面が決める
//!   (features/voice/voiceKey.ts。シェルに HTTP の通信を持たせないため)
//! - アバター(既定 Alt+Shift+Space): 押すたびにアバターを出す・隠す(トレイと同じ)
//!
//! 登録できないキー(他のアプリが使用中など)は、動きごとの代わりの候補を順に試す。
//! どれも駄目でもアプリは起動を続ける(トレイやボタンからも同じことができるため)。
//! Ctrl+Space は日本語入力の切替と重なるので使わない(受け付けない)。

use std::collections::BTreeMap;
use std::str::FromStr;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

use crate::settings::{HotkeySettings, SettingsState};

/// 画面へ送る「声のキー」の知らせの名前。中身は "down"(押した)か "up"(離した)
pub const VOICE_KEY_EVENT: &str = "voice-key";

/// キーで呼べる動き。画面(KeysTab.tsx)とは小文字の名前でやりとりする
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Action {
    Chat,
    Voice,
    Avatar,
}

impl Action {
    pub const ALL: [Action; 3] = [Action::Chat, Action::Voice, Action::Avatar];

    /// 既定のキーと、登録できなかったときの代わり(先頭から順に試す)
    fn candidates(self) -> &'static [&'static str] {
        match self {
            Action::Chat => &["Alt+Space", "Ctrl+Shift+Space", "Ctrl+Alt+Space"],
            Action::Voice => &["Alt+Q", "Ctrl+Alt+Q", "Ctrl+Shift+Q"],
            Action::Avatar => &["Alt+Shift+Space", "Ctrl+Alt+A"],
        }
    }

    /// 設定に書いてあるキー(空文字 = オフ)
    fn configured(self, s: &HotkeySettings) -> &str {
        match self {
            Action::Chat => &s.chat,
            Action::Voice => &s.voice,
            Action::Avatar => &s.avatar,
        }
    }

    fn set(self, s: &mut HotkeySettings, key: String) {
        match self {
            Action::Chat => s.chat = key,
            Action::Voice => s.voice = key,
            Action::Avatar => s.avatar = key,
        }
    }
}

/// 1つの動きの登録の様子。歯車とキー一覧に出す
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct HotkeyStatus {
    pub action: Action,
    /// 設定に書いてあるキー(空文字 = オフ)
    pub configured: String,
    /// 実際に登録できたキー。代わりの候補になっていればそのキー。登録できなければ None
    pub active: Option<String>,
    /// "ok"(設定どおり)/ "fallback"(代わりのキー)/ "failed"(どれも登録できない)/ "off"
    pub state: &'static str,
}

/// 今登録しているキー(動き → キー)。登録し直すときに古いキーを外すため
#[derive(Default)]
pub struct HotkeyState(Mutex<BTreeMap<Action, HotkeyStatus>>);

/// キーの文字を読み、表示用の形(Ctrl+Alt+Shift+Win+キー)にそろえる。
/// 受け付けないキーは理由を日本語で返す(歯車にそのまま出す)
pub fn normalize(text: &str) -> Result<String, String> {
    let sc = parse(text)?;
    check_allowed(&sc)?;
    Ok(display(&sc))
}

/// 文字からキーへ。「Win」は Windows キー(ライブラリの名前では Super)として読む
fn parse(text: &str) -> Result<Shortcut, String> {
    let replaced: Vec<String> = text
        .split('+')
        .map(|t| match t.trim().to_ascii_uppercase().as_str() {
            "WIN" | "WINDOWS" => "Super".to_string(),
            _ => t.trim().to_string(),
        })
        .collect();
    Shortcut::from_str(&replaced.join("+")).map_err(|_| format!("「{text}」はキーとして読めません"))
}

/// どこでも効くキーとして使ってよいか。
/// 修飾キー無しは普通の入力を横取りしてしまう。OS や日本語入力が使うものも外す
fn check_allowed(sc: &Shortcut) -> Result<(), String> {
    let mods =
        sc.mods & (Modifiers::ALT | Modifiers::CONTROL | Modifiers::SHIFT | Modifiers::SUPER);
    if mods.is_empty() || mods == Modifiers::SHIFT {
        return Err("Alt・Ctrl・Win のどれかと一緒に押すキーにしてください".to_string());
    }
    // 修飾キーそのものは主キーにできない(Ctrl+Alt だけ、など)
    if matches!(
        sc.key,
        Code::AltLeft
            | Code::AltRight
            | Code::ControlLeft
            | Code::ControlRight
            | Code::ShiftLeft
            | Code::ShiftRight
            | Code::MetaLeft
            | Code::MetaRight
    ) {
        return Err("Alt・Ctrl・Shift のほかに、もう1つキーを押してください".to_string());
    }
    let forbidden: &[(Modifiers, Code, &str)] = &[
        (Modifiers::CONTROL, Code::Space, "日本語入力の切替"),
        (Modifiers::ALT, Code::F4, "窓を閉じる"),
        (Modifiers::ALT, Code::Tab, "窓の切替"),
        (Modifiers::ALT, Code::Escape, "窓の切替"),
        (Modifiers::CONTROL, Code::Escape, "スタートメニュー"),
        (Modifiers::SUPER, Code::KeyL, "画面のロック"),
        (Modifiers::SUPER, Code::KeyD, "デスクトップの表示"),
        (Modifiers::ALT, Code::Backquote, "日本語入力の切替"),
    ];
    for (m, k, why) in forbidden {
        if mods == *m && sc.key == *k {
            return Err(format!(
                "{}は Windows の「{why}」なので使えません",
                display(sc)
            ));
        }
    }
    Ok(())
}

/// 表示用の形。Windows の書き方にそろえて Ctrl → Alt → Shift → Win → キーの順
fn display(sc: &Shortcut) -> String {
    let mut parts: Vec<String> = Vec::new();
    if sc.mods.contains(Modifiers::CONTROL) {
        parts.push("Ctrl".into());
    }
    if sc.mods.contains(Modifiers::ALT) {
        parts.push("Alt".into());
    }
    if sc.mods.contains(Modifiers::SHIFT) {
        parts.push("Shift".into());
    }
    if sc.mods.contains(Modifiers::SUPER) {
        parts.push("Win".into());
    }
    // ライブラリの名前(KeyQ・Digit1)を、キーに書いてある字(Q・1)にする
    let key = sc.key.to_string();
    let key = key
        .strip_prefix("Key")
        .or_else(|| key.strip_prefix("Digit"))
        .unwrap_or(&key)
        .to_string();
    parts.push(key);
    parts.join("+")
}

/// 試す順のキーの一覧。設定のキーを先頭に、その動きの既定の候補を続ける(同じものは1回だけ)
fn try_order(action: Action, configured: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for k in std::iter::once(configured).chain(action.candidates().iter().copied()) {
        if let Ok(n) = normalize(k) {
            if !out.contains(&n) {
                out.push(n);
            }
        }
    }
    out
}

/// 起動時: 設定どおりに3つのキーを登録する
pub fn register_all(app: &AppHandle) {
    let hk = app
        .state::<SettingsState>()
        .0
        .lock()
        .unwrap()
        .hotkeys
        .clone();
    // 先に決めた動きのキーと重ならないよう、使ったキーを覚えながら順に登録する
    let mut taken: Vec<String> = Vec::new();
    for action in Action::ALL {
        let status = register_action(app, action, action.configured(&hk), &taken);
        if let Some(k) = &status.active {
            taken.push(k.clone());
        }
        app.state::<HotkeyState>()
            .0
            .lock()
            .unwrap()
            .insert(action, status);
    }
}

/// 1つの動きを登録する。設定のキー → 代わりの候補の順に試し、最初に登録できたものを使う。
/// 空文字ならオフ(何も登録しない)
fn register_action(
    app: &AppHandle,
    action: Action,
    configured: &str,
    taken: &[String],
) -> HotkeyStatus {
    let off = configured.trim().is_empty();
    let configured_norm = normalize(configured).unwrap_or_else(|_| configured.to_string());
    if off {
        return HotkeyStatus {
            action,
            configured: String::new(),
            active: None,
            state: "off",
        };
    }
    for key in try_order(action, configured) {
        if taken.contains(&key) {
            continue;
        }
        match bind(app, action, &key) {
            Ok(()) => {
                eprintln!("[hotkeys] {action:?} に {key} を登録しました");
                let state = if key == configured_norm {
                    "ok"
                } else {
                    "fallback"
                };
                return HotkeyStatus {
                    action,
                    configured: configured_norm,
                    active: Some(key),
                    state,
                };
            }
            Err(e) => eprintln!("[hotkeys] {action:?} に {key} を登録できません: {e}"),
        }
    }
    eprintln!("[hotkeys] {action:?} はキーなしで動きます(トレイや画面のボタンから使えます)");
    HotkeyStatus {
        action,
        configured: configured_norm,
        active: None,
        state: "failed",
    }
}

/// キーを OS に登録し、押されたときの動きをつなぐ
fn bind(app: &AppHandle, action: Action, key: &str) -> Result<(), String> {
    let sc = parse(key)?;
    let handle = app.clone();
    app.global_shortcut()
        .on_shortcut(sc, move |_app, _sc, event| {
            let pressed = event.state() == ShortcutState::Pressed;
            match action {
                // 押下と離上の両方で呼ばれるので、押下だけで切り替える
                // (両方で切り替えると、開いた直後に閉じてしまう)
                Action::Chat if pressed => crate::avatar::toggle_chat(&handle),
                Action::Avatar if pressed => crate::settings::toggle_avatar(&handle),
                // 声は押した・離したの両方を画面へ送る
                Action::Voice => {
                    let _ = handle.emit(VOICE_KEY_EVENT, if pressed { "down" } else { "up" });
                }
                _ => {}
            }
        })
        .map_err(|e| e.to_string())
}

fn unbind(app: &AppHandle, key: &str) {
    if let Ok(sc) = parse(key) {
        let _ = app.global_shortcut().unregister(sc);
    }
}

/// 歯車・キー一覧: 3つのキーの今の様子
#[tauri::command]
pub fn get_hotkeys(state: tauri::State<'_, HotkeyState>) -> Vec<HotkeyStatus> {
    let map = state.0.lock().unwrap();
    Action::ALL
        .iter()
        .filter_map(|a| map.get(a).cloned())
        .collect()
}

/// 歯車: 1つの動きのキーを変える。空文字ならオフにする。
/// 新しいキーを登録できなければ元のキーに戻し、理由を返す(設定も変えない)
#[tauri::command]
pub fn set_hotkey(app: AppHandle, action: Action, key: String) -> Result<HotkeyStatus, String> {
    let wanted = if key.trim().is_empty() {
        String::new()
    } else {
        normalize(&key)?
    };

    // ほかの動きが使っているキーとは重ねない
    let (old, others): (Option<HotkeyStatus>, Vec<String>) = {
        let state = app.state::<HotkeyState>();
        let map = state.0.lock().unwrap();
        let others = map
            .iter()
            .filter(|(a, _)| **a != action)
            .filter_map(|(_, s)| s.active.clone())
            .collect();
        (map.get(&action).cloned(), others)
    };
    if !wanted.is_empty() && others.contains(&wanted) {
        return Err(format!("{wanted} はほかの操作に使っています"));
    }

    // 古いキーを外してから、新しいキーを登録する
    if let Some(k) = old.as_ref().and_then(|s| s.active.clone()) {
        unbind(&app, &k);
    }
    let status = if wanted.is_empty() {
        HotkeyStatus {
            action,
            configured: String::new(),
            active: None,
            state: "off",
        }
    } else {
        match bind(&app, action, &wanted) {
            Ok(()) => HotkeyStatus {
                action,
                configured: wanted.clone(),
                active: Some(wanted.clone()),
                state: "ok",
            },
            Err(e) => {
                eprintln!("[hotkeys] {action:?} に {wanted} を登録できません: {e}");
                // 元のキーに戻す(戻せなければ「登録できない」のまま)
                if let Some(k) = old.as_ref().and_then(|s| s.active.clone()) {
                    let _ = bind(&app, action, &k);
                }
                return Err(format!(
                    "{wanted} は登録できませんでした。ほかのアプリが使っている可能性があります"
                ));
            }
        }
    };

    // 設定に書いて保存する(ほかの窓にも settings://changed が届く)
    let mut next = app.state::<SettingsState>().0.lock().unwrap().clone();
    action.set(&mut next.hotkeys, wanted);
    crate::settings::replace(&app, next)?;
    app.state::<HotkeyState>()
        .0
        .lock()
        .unwrap()
        .insert(action, status.clone());
    Ok(status)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 表示の形にそろえる
    #[test]
    fn normalizes_to_display_form() {
        assert_eq!(normalize("alt+space").unwrap(), "Alt+Space");
        assert_eq!(normalize("Shift+Alt+Space").unwrap(), "Alt+Shift+Space");
        assert_eq!(normalize("ctrl+alt+q").unwrap(), "Ctrl+Alt+Q");
        assert_eq!(normalize("Win+Shift+1").unwrap(), "Shift+Win+1");
        assert_eq!(normalize("Ctrl+/").unwrap(), "Ctrl+Slash");
    }

    /// 表示の形は読み直せる
    #[test]
    fn display_form_parses_back() {
        for k in [
            "Alt+Space",
            "Ctrl+Alt+Q",
            "Shift+Win+1",
            "Ctrl+Slash",
            "Alt+Shift+Space",
        ] {
            assert_eq!(normalize(&normalize(k).unwrap()).unwrap(), k);
        }
    }

    /// 修飾キー無しや OS・日本語入力のキーは受け付けない
    #[test]
    fn rejects_plain_and_os_keys() {
        assert!(normalize("Q").is_err());
        assert!(normalize("Shift+Q").is_err());
        assert!(normalize("Ctrl+Space").is_err()); // 日本語入力の切替
        assert!(normalize("Alt+F4").is_err());
        assert!(normalize("Alt+Tab").is_err());
        assert!(normalize("Win+L").is_err());
        assert!(normalize("Ctrl+Alt").is_err());
        assert!(normalize("ほげ").is_err());
    }

    /// 既定の候補はどれも使えるキー
    #[test]
    fn default_candidates_are_valid() {
        for a in Action::ALL {
            for k in a.candidates() {
                assert_eq!(normalize(k).as_deref(), Ok(*k), "{a:?} の候補 {k}");
            }
        }
    }

    /// 試す順は設定のキーが先で、同じキーは重ねない
    #[test]
    fn try_order_puts_configured_first() {
        assert_eq!(
            try_order(Action::Chat, "alt+space"),
            vec!["Alt+Space", "Ctrl+Shift+Space", "Ctrl+Alt+Space"]
        );
        assert_eq!(
            try_order(Action::Voice, "Ctrl+Alt+V"),
            vec!["Ctrl+Alt+V", "Alt+Q", "Ctrl+Alt+Q", "Ctrl+Shift+Q"]
        );
        // 読めないキーが書いてあれば既定の候補だけ
        assert_eq!(
            try_order(Action::Avatar, "???"),
            vec!["Alt+Shift+Space", "Ctrl+Alt+A"]
        );
    }

    /// 既定の3つのキーは重ならない
    #[test]
    fn default_keys_do_not_overlap() {
        let s = HotkeySettings::default();
        let keys: Vec<String> = Action::ALL
            .iter()
            .map(|a| normalize(a.configured(&s)).unwrap())
            .collect();
        let mut uniq = keys.clone();
        uniq.sort();
        uniq.dedup();
        assert_eq!(keys.len(), 3);
        assert_eq!(uniq.len(), 3);
    }
}
