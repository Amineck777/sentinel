//! マスターの様子(エヴァから話しかける機能。ADR 0124 PR2)。
//!
//! チャット窓が 30 秒ごとに `get_presence` を呼び、その結果をコアの `POST /v1/presence` へ取り次ぐ
//! (コアへの接続はチャット窓が持っているため。触れ合いと同じ取り次ぎ方)。
//!
//! 送るのは3つだけ。窓の名前や画面の中身は読まない(設計書の論点②: のぞき見に近く、軽さにも響くため)。
//! - idle_seconds: 最後にキーボード・マウスを触ってからの秒数(Windows の GetLastInputInfo)
//! - fullscreen: 前にある窓が画面いっぱいか(ゲーム・動画・発表のときは黙る)
//! - avatar_visible: アバター窓が見えているか(トレイにしまっていたら、予定とリマインダーだけ知らせる)

use serde::Serialize;
use tauri::{AppHandle, Manager};

use crate::settings::AVATAR_WINDOW;

#[derive(Serialize)]
pub struct Presence {
    idle_seconds: f64,
    fullscreen: bool,
    avatar_visible: bool,
}

#[tauri::command]
pub fn get_presence(app: AppHandle) -> Presence {
    let avatar_visible = app
        .get_webview_window(AVATAR_WINDOW)
        .and_then(|w| w.is_visible().ok())
        .unwrap_or(false);
    Presence {
        idle_seconds: os::idle_seconds(),
        fullscreen: os::foreground_is_fullscreen(),
        avatar_visible,
    }
}

#[cfg(windows)]
mod os {
    use windows_sys::Win32::Foundation::{HWND, RECT};
    use windows_sys::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    };
    use windows_sys::Win32::System::SystemInformation::GetTickCount;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetDesktopWindow, GetForegroundWindow, GetShellWindow, GetWindowRect,
    };

    /// 最後の入力からの秒数。取れなければ 0(「操作している」とみなし、席を外した扱いにしない)
    pub fn idle_seconds() -> f64 {
        let mut info = LASTINPUTINFO {
            cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
            dwTime: 0,
        };
        // SAFETY: info は正しい大きさで初期化した構造体で、関数はそこへ書くだけ
        if unsafe { GetLastInputInfo(&mut info) } == 0 {
            return 0.0;
        }
        // どちらも起動からのミリ秒(約49日で一周する)。wrapping_sub で一周しても正しく引ける
        let now = unsafe { GetTickCount() };
        f64::from(now.wrapping_sub(info.dwTime)) / 1000.0
    }

    /// 前にある窓が、その窓のいるモニターをまるごと覆っているか。
    /// デスクトップそのもの(壁紙)やタスクバーの殻は全画面とみなさない
    pub fn foreground_is_fullscreen() -> bool {
        // SAFETY: どれも引数を取らないか、ここで作った構造体へ書くだけの読み取り専用の API
        unsafe {
            let hwnd: HWND = GetForegroundWindow();
            if hwnd.is_null() || hwnd == GetDesktopWindow() || hwnd == GetShellWindow() {
                return false;
            }
            let mut rect = RECT {
                left: 0,
                top: 0,
                right: 0,
                bottom: 0,
            };
            if GetWindowRect(hwnd, &mut rect) == 0 {
                return false;
            }
            let monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            let mut info: MONITORINFO = std::mem::zeroed();
            info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
            if GetMonitorInfoW(monitor, &mut info) == 0 {
                return false;
            }
            let m = info.rcMonitor;
            rect.left <= m.left
                && rect.top <= m.top
                && rect.right >= m.right
                && rect.bottom >= m.bottom
        }
    }
}

/// Windows 以外(開発用)。操作中・全画面でない、とだけ答える
#[cfg(not(windows))]
mod os {
    pub fn idle_seconds() -> f64 {
        0.0
    }

    pub fn foreground_is_fullscreen() -> bool {
        false
    }
}
