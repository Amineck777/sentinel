//! 窓の位置と大きさを覚えて、起動時に戻す(UI 手直し設計 v0.1「アバター窓とチャット窓を対にする」)。
//!
//! - 覚えるもの: アバター窓とチャット窓(main)の位置と大きさ
//! - 保存先: OS のアプリ設定フォルダの `window-layout.json`
//!   設定(shell-settings.json)とは分ける。設定は画面から丸ごと書き換えられる
//!   (update_settings)ので、同じファイルに入れると、画面が持っている古い位置で上書きされてしまうため
//! - 位置は「物理ピクセル」(画面全体の座標。拡大率が違うモニターをまたいでも同じ点を指す)、
//!   大きさは「論理ピクセル」(拡大率 150% でも見た目の大きさが変わらない)で持つ
//! - 起動時、覚えた位置がどのモニターにも入らない(モニターを外したなど)ときは、覚えた位置を使わない
//! - チャットは「アバターの横に出す」がオンなら、起動時にアバターの横へ置く
//! - 「一緒に動かす」がオンなら、どちらの窓を動かしても、もう片方が同じだけ付いてくる。
//!   こちらが動かした窓からも「動いた」の知らせが返ってくるので、それを利用者の操作と
//!   取り違えないよう、動かす前に行き先を「予約」しておき、知らせが予約と合えば付いていかない

use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{
    AppHandle, LogicalSize, Manager, PhysicalPosition, PhysicalSize, WebviewWindow, Window,
};

use crate::avatar::{self, MAIN_WINDOW};
use crate::settings::{SettingsState, AVATAR_WINDOW};

/// 動かし終わってから保存するまでの待ち時間。ドラッグ中は位置の知らせが何十回も来るので、
/// 止まってから 1 回だけ書く
const SAVE_DELAY: Duration = Duration::from_millis(600);
/// 初回(覚えた位置が無いとき)、アバターを画面の右下から離す距離(物理ピクセル)
const EDGE_MARGIN: i32 = 24;
/// こちらが動かした窓の「動いた」の知らせを待つ時間。これを過ぎた予約は捨てる
const EXPECT_TTL: Duration = Duration::from_millis(1500);
/// 予約と知らせの位置のずれをどこまで同じとみなすか(拡大率の丸めで 1px ずれることがある)
const EXPECT_SLACK: i32 = 2;
/// 「画面に入っているか」を見るとき、窓の上の端からこの高さ(物理ピクセル)の帯を見る。
/// 帯の真ん中がどこかのモニターに入っていれば、つかんで動かせるので「入っている」とする
const GRAB_STRIP: i32 = 40;

/// 1 つの窓の位置と大きさ
#[derive(Clone, Copy, Serialize, Deserialize, Debug, PartialEq)]
pub struct WindowRect {
    /// 左上の位置(物理ピクセル)
    pub x: i32,
    pub y: i32,
    /// 大きさ(論理ピクセル)
    pub width: f64,
    pub height: f64,
}

/// 保存する中身。まだ一度も動かしていない窓は None
#[derive(Clone, Serialize, Deserialize, Debug, Default, PartialEq)]
#[serde(default)]
pub struct WindowLayout {
    pub avatar: Option<WindowRect>,
    pub chat: Option<WindowRect>,
    /// アバター窓の、いまでない背景モードの大きさ(論理ピクセルの幅・高さ。ADR 0122 PR3)。
    /// 透明モードと部屋モードで窓の大きさを別に覚えるため、切り替えるときに今の大きさとここを入れ替える
    pub avatar_other_size: Option<(f64, f64)>,
}

/// 部屋モードを初めて使うときの窓の大きさ(論理ピクセル)。透明モードより少し横に広い
pub const ROOM_DEFAULT_SIZE: (f64, f64) = (480.0, 560.0);
/// 透明モードに初めて戻るときの大きさ(tauri.conf.json の avatar 窓と同じ)
pub const TRANSPARENT_DEFAULT_SIZE: (f64, f64) = (360.0, 560.0);

/// 窓の大きさを変えるとき、右下の角を動かさない左上の位置(物理ピクセル)。
/// アバターは画面の右下に立たせることが多いので、広げたときに画面の外へはみ出さないように
pub fn keep_bottom_right(x: i32, y: i32, old: (i32, i32), new: (i32, i32)) -> (i32, i32) {
    (x + old.0 - new.0, y + old.1 - new.1)
}

/// 覚えている位置と、保存の予約番号。予約番号は「最後に動いたのはいつか」を見分けるのに使う
#[derive(Default)]
pub struct LayoutState {
    layout: Mutex<WindowLayout>,
    generation: AtomicU64,
    /// こちらが動かした窓の行き先(窓のラベル, x, y, 予約した時刻)
    expected: Mutex<Vec<(String, i32, i32, Instant)>>,
}

/// 画面の四角(モニター全体や作業領域)。物理ピクセル
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ScreenRect {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
}

impl ScreenRect {
    fn right(&self) -> i32 {
        self.x + self.width
    }
    fn bottom(&self) -> i32 {
        self.y + self.height
    }
    fn contains(&self, px: i32, py: i32) -> bool {
        px >= self.x && px < self.right() && py >= self.y && py < self.bottom()
    }
}

// ---------------------------------------------------------------------------
// 計算だけの関数(窓に触らないので、テストで確かめられる)
// ---------------------------------------------------------------------------

/// 窓の上の端の帯の真ん中が、どれかのモニターに入っているか。
/// 入っていなければ、その窓はつかめない場所にあるので、覚えた位置を使わない
pub fn is_reachable(x: i32, y: i32, width_px: i32, screens: &[ScreenRect]) -> bool {
    let cx = x + width_px / 2;
    let cy = y + GRAB_STRIP / 2;
    screens.iter().any(|s| s.contains(cx, cy))
}

/// 初回のアバターの位置: 作業領域(タスクバーを除いた所)の右下
pub fn default_avatar_position(work: ScreenRect, width_px: i32, height_px: i32) -> (i32, i32) {
    let x = (work.right() - width_px - EDGE_MARGIN).max(work.x);
    let y = (work.bottom() - height_px).max(work.y);
    (x, y)
}

/// チャットをアバターの左(入らなければ右)に、下の端をそろえて置く位置。
/// 作業領域からはみ出さないよう収める。数字はすべて物理ピクセル
pub fn beside_position(
    avatar_pos: (i32, i32),
    avatar_size: (i32, i32),
    chat_size: (i32, i32),
    work: ScreenRect,
    gap: i32,
) -> (i32, i32) {
    let (ax, ay) = avatar_pos;
    let (aw, ah) = avatar_size;
    let (cw, ch) = chat_size;
    let mut x = ax - cw - gap;
    if x < work.x {
        x = ax + aw + gap;
    }
    x = x.clamp(work.x, (work.right() - cw).max(work.x));
    let y = (ay + ah - ch).clamp(work.y, (work.bottom() - ch).max(work.y));
    (x, y)
}

/// 片方の窓が old から new へ動いたとき、もう片方(相方)を置く位置。
/// 相方も同じだけ動かし、作業領域からはみ出すときは中へ収める。数字はすべて物理ピクセル
pub fn partner_position(
    old: (i32, i32),
    new: (i32, i32),
    partner_pos: (i32, i32),
    partner_size: (i32, i32),
    work: ScreenRect,
) -> (i32, i32) {
    let x = partner_pos.0 + (new.0 - old.0);
    let y = partner_pos.1 + (new.1 - old.1);
    let x = x.clamp(work.x, (work.right() - partner_size.0).max(work.x));
    let y = y.clamp(work.y, (work.bottom() - partner_size.1).max(work.y));
    (x, y)
}

// ---------------------------------------------------------------------------
// 保存と読み込み
// ---------------------------------------------------------------------------

fn layout_path(app: &AppHandle) -> Option<PathBuf> {
    app.path()
        .app_config_dir()
        .ok()
        .map(|d| d.join("window-layout.json"))
}

/// 起動時に読む。無い・壊れているときは「何も覚えていない」として続ける
fn load(app: &AppHandle) -> WindowLayout {
    layout_path(app)
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

fn save(app: &AppHandle, layout: &WindowLayout) {
    let Some(path) = layout_path(app) else {
        return;
    };
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    match serde_json::to_string_pretty(layout) {
        Ok(text) => {
            if let Err(e) = std::fs::write(&path, text) {
                eprintln!("[layout] {} に書けません: {e}", path.display());
            }
        }
        Err(e) => eprintln!("[layout] 位置を JSON にできません: {e}"),
    }
}

/// 保存を予約する。SAVE_DELAY のあいだに次の動きが来たら、古い予約は何もせずに終わる
fn schedule_save(app: &AppHandle) {
    let state = app.state::<LayoutState>();
    let my_generation = state.generation.fetch_add(1, Ordering::SeqCst) + 1;
    let app = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(SAVE_DELAY);
        let state = app.state::<LayoutState>();
        if state.generation.load(Ordering::SeqCst) != my_generation {
            return; // この後にまた動いた。最後の予約が保存する
        }
        let snapshot = state.layout.lock().unwrap().clone();
        save(&app, &snapshot);
    });
}

// ---------------------------------------------------------------------------
// 窓とのやりとり
// ---------------------------------------------------------------------------

/// 今つながっているモニター全体の四角の一覧
fn screens(app: &AppHandle) -> Vec<ScreenRect> {
    app.available_monitors()
        .unwrap_or_default()
        .iter()
        .map(|m| ScreenRect {
            x: m.position().x,
            y: m.position().y,
            width: m.size().width as i32,
            height: m.size().height as i32,
        })
        .collect()
}

/// 窓が今いるモニターの作業領域(無ければ主モニター)
pub fn work_area_of(win: &WebviewWindow) -> Option<ScreenRect> {
    let monitor = win
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| win.primary_monitor().ok().flatten())?;
    let area = monitor.work_area();
    Some(ScreenRect {
        x: area.position.x,
        y: area.position.y,
        width: area.size.width as i32,
        height: area.size.height as i32,
    })
}

/// こちらから窓を動かす。行き先を予約してから動かすので、返ってくる「動いた」の知らせを
/// 利用者の操作と取り違えない(取り違えると、相方を動かす → 知らせ → また動かす、と行き来する)
pub fn move_window(app: &AppHandle, win: &WebviewWindow, x: i32, y: i32) {
    {
        let state = app.state::<LayoutState>();
        let mut expected = state.expected.lock().unwrap();
        expected.retain(|e| e.3.elapsed() < EXPECT_TTL);
        expected.push((win.label().to_string(), x, y, Instant::now()));
    }
    let _ = win.set_position(PhysicalPosition::new(x, y));
}

/// 知らせがこちらの予約どおりなら、その予約を消して true
fn take_expected(app: &AppHandle, label: &str, x: i32, y: i32) -> bool {
    let state = app.state::<LayoutState>();
    let mut expected = state.expected.lock().unwrap();
    expected.retain(|e| e.3.elapsed() < EXPECT_TTL);
    let hit = expected.iter().position(|e| {
        e.0 == label && (e.1 - x).abs() <= EXPECT_SLACK && (e.2 - y).abs() <= EXPECT_SLACK
    });
    match hit {
        Some(i) => {
            expected.remove(i);
            true
        }
        None => false,
    }
}

/// 覚えた大きさを戻し、覚えた位置がつかめる場所なら位置も戻す。戻せたら true
fn restore_rect(win: &WebviewWindow, rect: &WindowRect, all_screens: &[ScreenRect]) -> bool {
    let _ = win.set_size(LogicalSize::new(rect.width, rect.height));
    let scale = win.scale_factor().unwrap_or(1.0);
    let width_px = (rect.width * scale).round() as i32;
    if !is_reachable(rect.x, rect.y, width_px, all_screens) {
        return false;
    }
    let _ = win.set_position(PhysicalPosition::new(rect.x, rect.y));
    true
}

/// 背景のモードを切り替えたときに呼ぶ(settings.rs の replace から)。
/// いまの窓の大きさを「もう片方のモードの大きさ」として覚え、これから使うモードの覚えた大きさにする。
/// 右下の角は動かさない
pub fn switch_avatar_mode(app: &AppHandle, to_room: bool) {
    let Some(win) = app.get_webview_window(AVATAR_WINDOW) else {
        return;
    };
    let (Ok(pos), Ok(size), Ok(scale)) =
        (win.outer_position(), win.inner_size(), win.scale_factor())
    else {
        return;
    };
    let now: LogicalSize<f64> = PhysicalSize::new(size.width, size.height).to_logical(scale);
    let next = {
        let state = app.state::<LayoutState>();
        let mut layout = state.layout.lock().unwrap();
        let default = if to_room {
            ROOM_DEFAULT_SIZE
        } else {
            TRANSPARENT_DEFAULT_SIZE
        };
        layout
            .avatar_other_size
            .replace((now.width, now.height))
            .unwrap_or(default)
    };
    schedule_save(app);
    let new_px = (
        (next.0 * scale).round() as i32,
        (next.1 * scale).round() as i32,
    );
    let (x, y) = keep_bottom_right(
        pos.x,
        pos.y,
        (size.width as i32, size.height as i32),
        new_px,
    );
    let _ = win.set_size(LogicalSize::new(next.0, next.1));
    // 予約付きで動かす(チャット窓が付いてこないように)
    move_window(app, &win, x, y);
}

/// 起動時、窓を見せる前に呼ぶ: アバター窓とチャット窓の位置と大きさを戻す。
/// チャットを横へ置くのは、アバターが見えてから(after_shown)
pub fn restore(app: &AppHandle) {
    let layout = load(app);
    let all_screens = screens(app);

    if let Some(avatar) = app.get_webview_window(AVATAR_WINDOW) {
        let restored = layout
            .avatar
            .as_ref()
            .is_some_and(|r| restore_rect(&avatar, r, &all_screens));
        if !restored {
            // 初回やモニターを外したとき: 主モニターの右下に立たせる
            let primary = avatar.primary_monitor().ok().flatten();
            if let (Some(m), Ok(size)) = (primary, avatar.outer_size()) {
                let area = m.work_area();
                let work = ScreenRect {
                    x: area.position.x,
                    y: area.position.y,
                    width: area.size.width as i32,
                    height: area.size.height as i32,
                };
                let (x, y) = default_avatar_position(work, size.width as i32, size.height as i32);
                let _ = avatar.set_position(PhysicalPosition::new(x, y));
            }
        }
    }

    if let Some(chat) = app.get_webview_window(MAIN_WINDOW) {
        if let Some(rect) = &layout.chat {
            // 位置は、横へ置かないときだけ意味がある。横へ置くときは after_shown で上書きされる
            if !restore_rect(&chat, rect, &all_screens) {
                let _ = chat.center();
            }
        } else {
            let _ = chat.center();
        }
    }

    *app.state::<LayoutState>().layout.lock().unwrap() = layout;
}

/// 起動時、アバター窓の表示を反映した後に呼ぶ: 必要ならチャットをアバターの横に置いてから見せる
pub fn after_shown(app: &AppHandle) {
    if let Some(chat) = app.get_webview_window(MAIN_WINDOW) {
        if beside_enabled(app) {
            avatar::place_beside_avatar(app, &chat);
        }
        let _ = chat.show();
    }
}

fn beside_enabled(app: &AppHandle) -> bool {
    app.state::<SettingsState>()
        .0
        .lock()
        .unwrap()
        .chat_beside_avatar
}

fn move_together_enabled(app: &AppHandle) -> bool {
    app.state::<SettingsState>()
        .0
        .lock()
        .unwrap()
        .windows_move_together
}

/// 窓が動いた・大きさが変わったときに呼ぶ(main.rs の on_window_event から)。
/// 覚えている位置を更新して保存を予約し、「一緒に動かす」がオンなら相方も同じだけ動かす
pub fn on_moved_or_resized(window: &Window) {
    let label = window.label();
    if label != AVATAR_WINDOW && label != MAIN_WINDOW {
        return; // 記憶の窓などは覚えない
    }
    // 最小化した窓は Windows では (-32000, -32000) へ動いたことになる。それは覚えない
    if window.is_minimized().unwrap_or(false) || !window.is_visible().unwrap_or(false) {
        return;
    }
    let (Ok(pos), Ok(size), Ok(scale)) = (
        window.outer_position(),
        window.inner_size(),
        window.scale_factor(),
    ) else {
        return;
    };
    let logical: LogicalSize<f64> = PhysicalSize::new(size.width, size.height).to_logical(scale);
    let rect = WindowRect {
        x: pos.x,
        y: pos.y,
        width: logical.width,
        height: logical.height,
    };

    let app = window.app_handle();
    // 覚えている位置を新しくする。動く前の位置は、相方をどれだけ動かすかの計算に使う
    let old = {
        let state = app.state::<LayoutState>();
        let mut layout = state.layout.lock().unwrap();
        let slot = if label == AVATAR_WINDOW {
            &mut layout.avatar
        } else {
            &mut layout.chat
        };
        if *slot == Some(rect) {
            return; // 変わっていない
        }
        slot.replace(rect)
    };
    schedule_save(app);

    // こちらが動かした結果の知らせなら、相方は動かさない(行き来を防ぐ)
    if take_expected(app, label, pos.x, pos.y) {
        return;
    }
    if !move_together_enabled(app) {
        return;
    }
    // 位置が変わっていない(大きさだけ変わった)なら相方は動かさない
    let Some(old) = old else {
        return;
    };
    if (old.x, old.y) == (pos.x, pos.y) {
        return;
    }

    // 相方: アバターが動いたらチャット、チャットが動いたらアバター。見えているときだけ
    let partner_label = if label == AVATAR_WINDOW {
        MAIN_WINDOW
    } else {
        AVATAR_WINDOW
    };
    let Some(partner) = app.get_webview_window(partner_label) else {
        return;
    };
    if !partner.is_visible().unwrap_or(false) || partner.is_minimized().unwrap_or(false) {
        return;
    }
    let (Ok(p_pos), Ok(p_size)) = (partner.outer_position(), partner.outer_size()) else {
        return;
    };
    // 動いた窓がいるモニターの作業領域に収める
    let Some(work) = app.get_webview_window(label).and_then(|w| work_area_of(&w)) else {
        return;
    };
    let (x, y) = partner_position(
        (old.x, old.y),
        (pos.x, pos.y),
        (p_pos.x, p_pos.y),
        (p_size.width as i32, p_size.height as i32),
        work,
    );
    if (x, y) != (p_pos.x, p_pos.y) {
        move_window(app, &partner, x, y);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 1920×1080 のモニター。タスクバーが下に 40 ある
    const WORK: ScreenRect = ScreenRect {
        x: 0,
        y: 0,
        width: 1920,
        height: 1040,
    };

    #[test]
    fn mode_switch_keeps_bottom_right_corner() {
        // 360×560 → 480×560 に広げると、左へ 120 ずれて右下の角は同じ所に残る
        assert_eq!(
            keep_bottom_right(1536, 480, (360, 560), (480, 560)),
            (1416, 480)
        );
        // 戻すと元の位置
        assert_eq!(
            keep_bottom_right(1416, 480, (480, 560), (360, 560)),
            (1536, 480)
        );
    }

    #[test]
    fn avatar_default_is_bottom_right() {
        // 360×560 のアバターは、右から 24 離れ、作業領域の下の端に立つ
        assert_eq!(default_avatar_position(WORK, 360, 560), (1536, 480));
    }

    #[test]
    fn avatar_default_stays_inside_small_screen() {
        // 作業領域より大きい窓でも、左上より外には出さない
        let small = ScreenRect {
            x: 0,
            y: 0,
            width: 300,
            height: 400,
        };
        assert_eq!(default_avatar_position(small, 360, 560), (0, 0));
    }

    #[test]
    fn chat_goes_left_of_avatar_with_bottoms_aligned() {
        // アバター(1536,480) 360×560、チャット 920×680 → 左に置き、下の端(1040)をそろえる
        let (x, y) = beside_position((1536, 480), (360, 560), (920, 680), WORK, 12);
        assert_eq!((x, y), (1536 - 920 - 12, 1040 - 680));
    }

    #[test]
    fn chat_goes_right_when_left_has_no_room() {
        // アバターが左の端にいるときは右へ
        let (x, _) = beside_position((10, 480), (360, 560), (920, 680), WORK, 12);
        assert_eq!(x, 10 + 360 + 12);
    }

    #[test]
    fn chat_is_clamped_into_work_area() {
        // 右にも入りきらないときは、作業領域の右の端に収める
        let narrow = ScreenRect {
            x: 0,
            y: 0,
            width: 1200,
            height: 1040,
        };
        let (x, y) = beside_position((100, 0), (360, 300), (920, 680), narrow, 12);
        assert_eq!(x, 1200 - 920);
        assert_eq!(y, 0); // 上にはみ出さない
    }

    #[test]
    fn reachable_needs_top_strip_on_some_screen() {
        let screens = [
            WORK,
            // 右にもう 1 枚(拡大率は関係ない。物理ピクセルで並ぶ)
            ScreenRect {
                x: 1920,
                y: 0,
                width: 2560,
                height: 1440,
            },
        ];
        assert!(is_reachable(100, 100, 360, &screens));
        assert!(is_reachable(2000, 100, 360, &screens)); // 2 枚目の上
        assert!(!is_reachable(5000, 100, 360, &screens)); // 外したモニターの位置
        assert!(!is_reachable(100, -200, 360, &screens)); // 上の端が画面の上に隠れている
    }

    #[test]
    fn partner_moves_by_same_amount() {
        // チャットを右へ 100、上へ 50 動かしたら、アバターも同じだけ動く
        let (x, y) = partner_position((600, 360), (700, 310), (1400, 480), (360, 560), WORK);
        assert_eq!((x, y), (1500, 430));
    }

    #[test]
    fn partner_is_clamped_into_work_area() {
        // 相方が画面の右・下からはみ出す動きでは、作業領域の端で止まる
        let (x, y) = partner_position((0, 0), (500, 500), (1536, 480), (360, 560), WORK);
        assert_eq!((x, y), (1920 - 360, 1040 - 560));
    }

    #[test]
    fn layout_file_tolerates_missing_fields() {
        // 古い・手で書き換えたファイルに項目が足りなくても読める
        let layout: WindowLayout = serde_json::from_str("{}").unwrap();
        assert_eq!(layout, WindowLayout::default());
    }
}
