//! SENTINEL Tauriエントリポイント。
//! 責務(仕様 §3.2): 表示・常駐(トレイ)・ホットキー・sidecar管理のみ。
//! ビジネスロジック・LLM呼び出しは一切持たない。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod avatar;
mod hotkeys;
mod layout;
mod links;
mod motions;
mod outfit;
mod presence;
mod room;
mod settings;
mod sidecar;
mod splash;

use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    Emitter, Manager, RunEvent, WindowEvent,
};

fn toggle_main_window(app: &tauri::AppHandle) {
    toggle_window(app, "main");
}

/// メイン窓を出して、設定画面を開くよう画面側へ知らせる
fn open_settings(app: &tauri::AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.set_focus();
        let _ = win.emit("settings://open", ());
    }
}

/// チャット窓を出して、キー一覧を開くよう画面側へ知らせる(アバター窓の Ctrl+/ と右クリック)
fn open_key_help(app: &tauri::AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.set_focus();
        let _ = win.emit("keys://open", ());
    }
}

/// 記憶の窓を出して前に持ってくる(チャット窓の上の帯の「記憶」ボタン)。
/// チャット窓にほかの窓を操作する権限を渡さないよう、窓の操作はここ(Rust 側)で行う
#[tauri::command]
fn open_memory(app: tauri::AppHandle) {
    if let Some(win) = app.get_webview_window("memory") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

/// アバターの右クリックメニューで選べること(ContextMenu.tsx の MenuAction と同じ名前)
#[derive(serde::Deserialize)]
#[serde(rename_all = "lowercase")]
enum AvatarMenuAction {
    Chat,
    Memory,
    Settings,
    /// キー一覧(ADR 0126 PR4)。アバター窓は小さいので、チャット窓に出す
    Keys,
    Hide,
    Quit,
}

/// アバターの右クリックメニュー(UI 手直し設計 v0.1 の PR 5)。
/// 中身はトレイやボタンにすでにある動きを呼ぶだけで、新しい機能は足さない。
/// アバター窓にほかの窓を操作する権限を渡さないよう、窓の操作はここ(Rust 側)でまとめて行う
#[tauri::command]
fn avatar_menu(app: tauri::AppHandle, action: AvatarMenuAction) {
    match action {
        // アバターの横にチャットを出す(吹き出しの「チャットを開く」と同じ)
        AvatarMenuAction::Chat => avatar::show_chat(app),
        AvatarMenuAction::Memory => open_memory(app),
        AvatarMenuAction::Settings => open_settings(&app),
        AvatarMenuAction::Keys => open_key_help(&app),
        // 設定にも「非表示」と残す。戻すときはトレイから
        AvatarMenuAction::Hide => settings::hide_avatar(&app),
        AvatarMenuAction::Quit => app.exit(0),
    }
}

/// 窓の表示・非表示を切り替える。窓は tauri.conf.json の label で指す
fn toggle_window(app: &tauri::AppHandle, label: &str) {
    if let Some(win) = app.get_webview_window(label) {
        if win.is_visible().unwrap_or(false) {
            let _ = win.hide();
        } else {
            let _ = win.show();
            let _ = win.set_focus();
        }
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .plugin(tauri_plugin_dialog::init())
        // リマインダー・予定を Windows の通知で出す(アバター窓を隠しているとき。ADR 0124)
        .plugin(tauri_plugin_notification::init())
        .manage(sidecar::CoreState::default())
        .manage(settings::SettingsState::default())
        .manage(hotkeys::HotkeyState::default())
        .manage(outfit::PartsState::default())
        .manage(layout::LayoutState::default())
        .invoke_handler(tauri::generate_handler![
            sidecar::get_core_info,
            settings::get_settings,
            settings::update_settings,
            settings::read_avatar_model,
            motions::list_avatar_motions,
            motions::read_avatar_motion,
            room::read_avatar_room_file,
            avatar::avatar_cursor,
            avatar::show_chat,
            outfit::report_avatar_parts,
            outfit::get_avatar_parts,
            hotkeys::get_hotkeys,
            hotkeys::set_hotkey,
            open_memory,
            avatar_menu,
            links::open_external,
            presence::get_presence,
            splash::splash_done,
            splash::splash_retry,
            splash::core_log_tail,
            splash::splash_quit,
            splash::splash_finished,
        ])
        .setup(|app| {
            // --- sidecar起動(リリースビルドのみ。devは make core-dev に接続) ---
            #[cfg(not(debug_assertions))]
            sidecar::spawn_core(app.handle())?;

            // --- シェル設定の読み込みと反映(アバター窓の表示・最前面) ---
            let loaded = settings::load(app.handle());
            *app.state::<settings::SettingsState>().0.lock().unwrap() = loaded.clone();
            // 窓を見せる前に、覚えた位置と大きさへ戻す(見えてから跳ぶのを防ぐ)
            layout::restore(app.handle());
            // 起動画面(ADR 0127)がオンなら、まず起動画面だけを出す。アバターとチャットは
            // 準備ができてから(splash_done)。オフなら今までどおり、ここでアバターを出し、
            // チャットをその横に置いて見せる(チャット窓は tauri.conf.json で最初は隠してある)
            splash::begin(app.handle(), loaded.startup_splash);

            // --- トレイ常駐(EX-05) ---
            let show = MenuItem::with_id(app, "show", "SENTINELを表示", true, None::<&str>)?;
            let avatar =
                MenuItem::with_id(app, "avatar", "アバターを表示/隠す", true, None::<&str>)?;
            let prefs = MenuItem::with_id(app, "settings", "設定…", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "終了", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &avatar, &prefs, &quit])?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .menu(&menu)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => toggle_main_window(app),
                    "avatar" => settings::toggle_avatar(app),
                    "settings" => open_settings(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;

            // --- どこでも効くキー(ADR 0126): チャット・声で話す・アバター ---
            // 設定を読んだあとに登録する(キーは設定の hotkeys に書いてある)
            hotkeys::register_all(app.handle());

            Ok(())
        })
        // 閉じるボタンは「終了」ではなく「トレイへ隠す」(常駐アプリの流儀)
        .on_window_event(|window, event| {
            // 動いた・大きさが変わった: 位置を覚え、アバターならチャットも連れていく(layout.rs)
            if matches!(event, WindowEvent::Moved(_) | WindowEvent::Resized(_)) {
                layout::on_moved_or_resized(window);
                return;
            }
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                if window.label() == splash::SPLASH_WINDOW {
                    // 起動画面を Alt+F4 で閉じたら「先に開く」と同じ扱い(隠すだけだと何も出ないまま残る)
                    splash::splash_done(window.app_handle().clone());
                } else if window.label() == settings::AVATAR_WINDOW {
                    // Alt+F4 などで閉じたら「非表示」として設定にも残す(次回起動で勝手に出ないように)
                    settings::hide_avatar(window.app_handle());
                } else {
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                sidecar::shutdown_core(app); // stdin EOF自死との二重化(実装方針 §3)
            }
        });
}
