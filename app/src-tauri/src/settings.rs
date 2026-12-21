//! シェル(デスクトップアプリ)側の設定。設定画面(app/src/features/settings/)から読み書きする。
//!
//! - 保存先: OS のアプリ設定フォルダの `shell-settings.json`
//!   (Windows なら %APPDATA%\dev.yuto.sentinel\shell-settings.json)
//! - コアの設定(config.yaml: LLM など)とは別物。ここは「窓の見せ方」など Tauri が受け持つものだけ
//! - 変更したら全窓へ `settings://changed` を送り、アバター窓はそれを見てモデルを読み直す

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, Manager};

pub const CHANGED_EVENT: &str = "settings://changed";
pub const AVATAR_WINDOW: &str = "avatar";

#[derive(Clone, Serialize, Deserialize, Debug, PartialEq)]
#[serde(default, rename_all = "camelCase")]
pub struct ShellSettings {
    /// アバター窓を表示するか(起動時にも反映する)
    pub avatar_visible: bool,
    /// アバター窓を常に最前面にするか
    pub avatar_always_on_top: bool,
    /// アバターの VRM ファイルの場所。リポジトリには入れず、手元のファイルを指す(ADR 0109)
    pub avatar_model_path: Option<String>,
    /// 体以外の透明な部分のクリックを、下のアプリへ通すか
    pub avatar_click_through: bool,
    /// 頭の上に吹き出しを出すか
    pub avatar_bubble: bool,
    /// 吹き出しが消えるまでの秒数(話し終えてから)
    pub avatar_bubble_seconds: u32,
    /// マウスカーソルを目で追うか
    pub avatar_follow_cursor: bool,
    /// 表情の強さ(0〜1)。落ち着いたキャラは小さめ
    pub avatar_emotion_strength: f32,
    /// 操作が無いまま何分で居眠りするか(0 で居眠りしない)
    pub avatar_sleep_minutes: u32,
    /// アバターに触れる(左クリックでつつく・頭を撫でる)を使うか。オフなら左クリックは窓の移動だけ
    pub avatar_touch: bool,
    /// 触れたときのセリフを声で読み上げるか(声の設定がオンのときだけ読む)
    pub avatar_touch_voice: bool,
    /// 触れたときに、ときどき LLM に一言を作らせるか(オフなら Pack の決まったセリフだけ)
    pub avatar_touch_llm: bool,
    /// 待機ポーズ: "folded"(手を前で組む)/ "down"(腕を下ろす)。知らない値は手を組む扱い(ADR 0121)
    pub avatar_idle_pose: String,
    /// 待機中のときどきの仕草(髪を耳にかける・エプロンを整える・あくびなど)を出すか(ADR 0121)
    pub avatar_idle_actions: bool,
    /// 会話の仕草の量: "none" / "low"(控えめ)/ "normal" / "high"。知らない値は控えめ扱い(ADR 0121)
    pub avatar_gesture_level: String,
    /// モーションファイル(.vrma・.fbx)を置いたフォルダ。git の外(persona_private\motions\ など)。
    /// 同じ名前の仕草があれば、手続きの仕草の代わりにファイルを再生する(ADR 0121 PR5・motions.rs)
    pub avatar_motion_dir: Option<String>,
    /// チャットをアバターの横に出すか。ホットキーで開くときと、起動時に見る(layout.rs)
    pub chat_beside_avatar: bool,
    /// アバター窓とチャット窓を一緒に動かすか。どちらを動かしても、もう片方が同じだけ付いてくる
    /// (layout.rs)。オフなら別々に動かせる
    pub windows_move_together: bool,
    /// 衣装: モデルごとに「隠している部位(マテリアル名)」の一覧(outfit.rs)。
    /// キーはモデルファイルのパス(avatar_model_path と同じ文字列)。モデルを切り替えても
    /// それぞれの着こなしが残り、戻したときに再現できるよう、モデルごとに分けて持つ
    pub avatar_hidden_parts: BTreeMap<String, Vec<String>>,
    /// 照明(ADR 0122): "auto"(時計に合わせる)/ "morning" / "day" / "evening" / "night" / "custom"。
    /// 知らない値は auto 扱い(フロントの lighting.ts の toLightPreset)
    pub avatar_light_preset: String,
    /// 照明を「自分で調整」にしたときの値
    pub avatar_light_custom: LightCustom,
    /// 足元に丸い影を出すか(本物の影ではなく、ぼかした丸。軽い)
    pub avatar_ground_shadow: bool,
    /// アバター窓の FPS の上限(24 / 30 / 45 / 60)。GPU を LLM と分け合うので既定は 45。
    /// PC を買い替えたら 60 にする(MAINTENANCE.md「アバターの舞台」)
    pub avatar_fps_cap: u32,
    /// カメラの構図(ADR 0122 PR2): "full"(全身)/ "bust"(バストアップ)/ "face"(顔)。
    /// 知らない値は全身扱い(フロントの camera.ts の toCameraPreset)
    pub avatar_camera_preset: String,
    /// 構図からの見る向き(ホイールで寄る・Ctrl+左ドラッグで回す)。次に起動したときも同じ見え方にする
    pub avatar_camera_view: CameraView,
    /// 背景(ADR 0122 PR3): "transparent"(透明モード。デスクトップに立つ)/ "room"(部屋モード)。
    /// 部屋モードではクリック透過しない。窓の大きさはモードごとに覚える(layout.rs)
    pub avatar_background_mode: String,
    /// 部屋の中身: "solid"(単色)/ "gradient"(グラデーション)/ "image"(画像)/ "hdri"(360 度の写真)/
    /// "glb"(3D の部屋)。ファイルを使う種類は、選んだファイルの拡張子で決まる
    pub avatar_room_kind: String,
    /// 単色・グラデーションの色("#rrggbb" を 2 つ。上・下)
    pub avatar_room_colors: Vec<String>,
    /// 背景のファイル(画像・.hdr・.glb)。git の外(persona_private\backgrounds\ など)。読むのは room.rs
    pub avatar_room_file: Option<String>,
    /// 起動画面(ADR 0127)を出すか。オフなら今までどおり、すぐアバターとチャットを出す
    pub startup_splash: bool,
    /// 画面のテーマ(ADR 0128): "hud"(JARVIS 風。暗い地にシアンの細線)/ "classic"(いつもの)。
    /// 知らない値は normalize_theme で既定に戻す
    pub ui_theme: String,
    /// HUD の線と光の色: "cyan" / "amber" / "white"。テーマが HUD のときだけ効く
    pub hud_color: String,
    /// HUD の動き: "normal" / "low"(少なめ)/ "off"(止める)。回る輪や声のアイコンの動きの量
    pub hud_motion: String,
    /// アバターの吹き出しとメニューの見た目(ADR 0128 PR2): "hud"(暗い半透明の板にシアンの枠)/
    /// "paper"(これまでの白い紙)。テーマが HUD のときだけ効く(いつものテーマは白い紙)
    pub avatar_bubble_style: String,
    /// アバターの足元に声の輪を出すか(話す・聞くに合わせて脈打つ)。いつものテーマでも効く
    pub avatar_voice_ring: bool,
    /// チャット窓の上の帯に PC の様子(CPU・RAM・GPU・VRAM のリング)を出すか(ADR 0128 PR3)。
    /// オンの間だけ、コアの GET /v1/system/vitals を見に行く(窓が隠れている間は見に行かない)
    pub vitals_visible: bool,
    /// アバター窓の浮かぶパネル(調べもの・道具の結果・タイマー。ADR 0128 PR4)を出すか
    pub avatar_panels: bool,
    /// どこでも効くキー(ADR 0126)。変えるのは hotkeys.rs の set_hotkey だけ
    /// (登録し直しが要るので、update_settings では変えない)
    pub hotkeys: HotkeySettings,
}

/// どこでも効くキー(ADR 0126)。空文字はオフ。書き方は「Alt+Space」のような表示の形(hotkeys::normalize)
#[derive(Clone, Serialize, Deserialize, Debug, PartialEq)]
#[serde(default)]
pub struct HotkeySettings {
    /// チャットを出し入れ
    pub chat: String,
    /// 声で話す(長押し / 短く押す)
    pub voice: String,
    /// アバターを出す・隠す
    pub avatar: String,
}

/// 既定のキー。Alt+Space と Alt+Shift+Space は並びで覚えやすいように(設計 v0.1)
impl Default for HotkeySettings {
    fn default() -> Self {
        Self {
            chat: "Alt+Space".to_string(),
            voice: "Alt+Q".to_string(),
            avatar: "Alt+Shift+Space".to_string(),
        }
    }
}

/// カメラの見る向き(ADR 0122 PR2)。フロントの camera.ts の CameraView と同じ形。
/// 範囲(左右 ±70 度・上下 -10〜30 度・寄り 0.6〜1.6 倍)はフロントの clampView が収める
#[derive(Clone, Serialize, Deserialize, Debug, PartialEq)]
#[serde(default)]
pub struct CameraView {
    /// 左右に回した角度(度)
    pub yaw: f32,
    /// 上下に回した角度(度)
    pub pitch: f32,
    /// 寄り(1 = 構図のまま)
    pub zoom: f32,
}

/// 初めは真正面・構図のまま
impl Default for CameraView {
    fn default() -> Self {
        Self {
            yaw: 0.0,
            pitch: 0.0,
            zoom: 1.0,
        }
    }
}

/// 照明の「自分で調整」の値(ADR 0122)。フロントの lighting.ts の LightCustom と同じ形
#[derive(Clone, Serialize, Deserialize, Debug, PartialEq)]
#[serde(default, rename_all = "camelCase")]
pub struct LightCustom {
    /// 主光源の明るさ
    pub key_intensity: f32,
    /// 主光源の左右の向き(度)。0 = 正面、+ = 画面の右から
    pub key_azimuth: f32,
    /// 主光源の高さ(度)。0 = 真横、90 = 真上
    pub key_elevation: f32,
    /// 主光源の色味(色温度 K)
    pub key_kelvin: f32,
    /// 環境光の明るさ
    pub ambient_intensity: f32,
}

/// 初めの値は「昼」のプリセットと同じ(lighting.ts の TIME_PRESETS.day)
impl Default for LightCustom {
    fn default() -> Self {
        Self {
            key_intensity: 3.0,
            key_azimuth: 35.0,
            key_elevation: 40.0,
            key_kelvin: 6000.0,
            ambient_intensity: 1.2,
        }
    }
}

/// 既定値はここが正。フロントの写し(app/src/features/settings/shellDefaults.json)と
/// 同じであることを、下の tests::frontend_defaults_match で確かめる
impl Default for ShellSettings {
    fn default() -> Self {
        Self {
            avatar_visible: false,
            avatar_always_on_top: true,
            avatar_model_path: None,
            avatar_click_through: true,
            avatar_bubble: true,
            avatar_bubble_seconds: 6,
            avatar_follow_cursor: true,
            avatar_emotion_strength: 0.45,
            avatar_sleep_minutes: 10,
            avatar_touch: true,
            avatar_touch_voice: true,
            avatar_touch_llm: true,
            avatar_idle_pose: "folded".to_string(),
            avatar_idle_actions: true,
            avatar_gesture_level: "low".to_string(),
            avatar_motion_dir: None,
            chat_beside_avatar: true,
            windows_move_together: true,
            avatar_hidden_parts: BTreeMap::new(),
            avatar_light_preset: "auto".to_string(),
            avatar_light_custom: LightCustom::default(),
            avatar_ground_shadow: true,
            avatar_fps_cap: 45,
            avatar_camera_preset: "full".to_string(),
            avatar_camera_view: CameraView::default(),
            avatar_background_mode: "transparent".to_string(),
            avatar_room_kind: "gradient".to_string(),
            avatar_room_colors: vec!["#dfe6f0".to_string(), "#8e9bb3".to_string()],
            avatar_room_file: None,
            startup_splash: true,
            ui_theme: "hud".to_string(),
            hud_color: "cyan".to_string(),
            hud_motion: "normal".to_string(),
            avatar_bubble_style: "hud".to_string(),
            avatar_voice_ring: true,
            vitals_visible: true,
            avatar_panels: true,
            hotkeys: HotkeySettings::default(),
        }
    }
}

#[derive(Default)]
pub struct SettingsState(pub Mutex<ShellSettings>);

fn settings_path(app: &AppHandle) -> Option<PathBuf> {
    app.path()
        .app_config_dir()
        .ok()
        .map(|d| d.join("shell-settings.json"))
}

/// 起動時に読む。ファイルが無い・壊れているときは既定値で続ける(設定のせいで起動できないのを防ぐ)
pub fn load(app: &AppHandle) -> ShellSettings {
    let Some(path) = settings_path(app) else {
        return ShellSettings::default();
    };
    match std::fs::read_to_string(&path) {
        Ok(text) => serde_json::from_str(&text).unwrap_or_else(|e| {
            eprintln!(
                "[settings] {} を読めません。既定値で起動します: {e}",
                path.display()
            );
            ShellSettings::default()
        }),
        Err(_) => ShellSettings::default(),
    }
}

fn save(app: &AppHandle, s: &ShellSettings) -> Result<(), String> {
    let path = settings_path(app).ok_or("設定フォルダが分かりません")?;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(s).map_err(|e| e.to_string())?;
    std::fs::write(&path, text).map_err(|e| e.to_string())
}

/// 設定を窓へ反映する(表示・最前面)
pub fn apply(app: &AppHandle, s: &ShellSettings) {
    if let Some(win) = app.get_webview_window(AVATAR_WINDOW) {
        let _ = win.set_always_on_top(s.avatar_always_on_top);
        if s.avatar_visible {
            let _ = win.show();
        } else {
            let _ = win.hide();
        }
    }
}

/// 設定を置き換えて、保存・反映・通知まで行う。トレイからの切り替えもここを通す
pub fn replace(app: &AppHandle, next: ShellSettings) -> Result<ShellSettings, String> {
    let state = app.state::<SettingsState>();
    let old_mode =
        std::mem::replace(&mut *state.0.lock().unwrap(), next.clone()).avatar_background_mode;
    save(app, &next)?;
    apply(app, &next);
    // 背景のモードが変わったら、アバター窓をそのモードで覚えた大きさにする(ADR 0122 PR3)
    if old_mode != next.avatar_background_mode {
        crate::layout::switch_avatar_mode(app, next.avatar_background_mode == "room");
    }
    let _ = app.emit(CHANGED_EVENT, &next);
    Ok(next)
}

/// トレイの「アバターを表示/隠す」
pub fn toggle_avatar(app: &AppHandle) {
    let mut next = app.state::<SettingsState>().0.lock().unwrap().clone();
    next.avatar_visible = !next.avatar_visible;
    if let Err(e) = replace(app, next) {
        eprintln!("[settings] 保存に失敗: {e}");
    }
}

/// アバターを隠して、設定にも「非表示」と残す(次回起動で勝手に出ないように)。
/// Alt+F4 で閉じたときと、右クリックメニューの「アバターを隠す」で使う。戻すときはトレイから
pub fn hide_avatar(app: &AppHandle) {
    let mut next = app.state::<SettingsState>().0.lock().unwrap().clone();
    next.avatar_visible = false;
    if let Err(e) = replace(app, next) {
        eprintln!("[settings] 保存に失敗: {e}");
    }
}

#[tauri::command]
pub fn get_settings(state: tauri::State<'_, SettingsState>) -> ShellSettings {
    state.0.lock().unwrap().clone()
}

#[tauri::command]
pub fn update_settings(
    app: AppHandle,
    mut settings: ShellSettings,
) -> Result<ShellSettings, String> {
    if let Some(p) = &settings.avatar_model_path {
        if !std::path::Path::new(p).is_file() {
            return Err(format!("ファイルが見つかりません: {p}"));
        }
    }
    if let Some(d) = &settings.avatar_motion_dir {
        if !std::path::Path::new(d).is_dir() {
            return Err(format!("フォルダが見つかりません: {d}"));
        }
    }
    if let Some(f) = &settings.avatar_room_file {
        if !std::path::Path::new(f).is_file() {
            return Err(format!("ファイルが見つかりません: {f}"));
        }
    }
    // キーは set_hotkey だけが変える(OS への登録し直しと一緒でないと、設定と実際がずれるため)
    settings.hotkeys = app
        .state::<SettingsState>()
        .0
        .lock()
        .unwrap()
        .hotkeys
        .clone();
    // 画面から変な値が来ても壊れないよう、範囲に収める
    settings.avatar_emotion_strength = settings.avatar_emotion_strength.clamp(0.0, 1.0);
    settings.avatar_bubble_seconds = settings.avatar_bubble_seconds.clamp(1, 60);
    settings.avatar_sleep_minutes = settings.avatar_sleep_minutes.min(240);
    normalize_theme(&mut settings);
    // 何も隠していないモデルの項目は消して、設定ファイルを小さく保つ
    settings
        .avatar_hidden_parts
        .retain(|_, parts| !parts.is_empty());
    replace(&app, settings)
}

/// テーマの値(ADR 0128)を知っている選択肢に収める。手で書き換えた設定ファイルや
/// 古い版の値が来ても、画面が「どのテーマでもない」状態にならないようにする
fn normalize_theme(settings: &mut ShellSettings) {
    let d = ShellSettings::default();
    let keep = |v: &str, ok: &[&str], fallback: &str| {
        if ok.contains(&v) {
            v.to_string()
        } else {
            fallback.to_string()
        }
    };
    settings.ui_theme = keep(&settings.ui_theme, &["hud", "classic"], &d.ui_theme);
    settings.hud_color = keep(
        &settings.hud_color,
        &["cyan", "amber", "white"],
        &d.hud_color,
    );
    settings.avatar_bubble_style = keep(
        &settings.avatar_bubble_style,
        &["hud", "paper"],
        &d.avatar_bubble_style,
    );
    settings.hud_motion = keep(
        &settings.hud_motion,
        &["normal", "low", "off"],
        &d.hud_motion,
    );
}

/// 設定されたモデルファイルの中身を返す。
/// 任意のパスを読めると危ないので、引数でパスを受け取らず「設定済みのパス」だけを読む。
/// 32MB 程度のファイルも JSON にせずそのままのバイト列で渡す(ipc::Response)
#[tauri::command]
pub fn read_avatar_model(
    state: tauri::State<'_, SettingsState>,
) -> Result<tauri::ipc::Response, String> {
    let path = state
        .0
        .lock()
        .unwrap()
        .avatar_model_path
        .clone()
        .ok_or("モデルが設定されていません")?;
    let bytes = std::fs::read(&path).map_err(|e| format!("{path} を読めません: {e}"))?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 知らないテーマの値は既定に戻り、知っている値はそのまま残る
    #[test]
    fn theme_values_are_normalized() {
        let mut s = ShellSettings {
            ui_theme: "neon".into(),
            hud_color: "amber".into(),
            hud_motion: "".into(),
            avatar_bubble_style: "glass".into(),
            ..ShellSettings::default()
        };
        normalize_theme(&mut s);
        assert_eq!(s.avatar_bubble_style, "hud");
        assert_eq!(s.ui_theme, "hud");
        assert_eq!(s.hud_color, "amber");
        assert_eq!(s.hud_motion, "normal");
    }

    /// フロントの既定値の写し(shellDefaults.json)が、Rust の既定値と同じか。
    /// 値を変えるときは両方を直す(設計の健康診断 2026-11-30 の M5)
    #[test]
    fn frontend_defaults_match() {
        let text = include_str!("../../src/features/settings/shellDefaults.json");

        // 1) 項目の名前が同じか。serde(default) があるので、JSON に足りない項目があっても
        //    読めてしまう。だから値を比べる前に、名前の一覧を比べる
        let json: serde_json::Value = serde_json::from_str(text).expect("JSON として読めない");
        let ours = serde_json::to_value(ShellSettings::default()).expect("JSON にできない");
        let names = |v: &serde_json::Value| {
            let mut keys: Vec<String> = v
                .as_object()
                .expect("オブジェクトでない")
                .keys()
                .cloned()
                .collect();
            keys.sort();
            keys
        };
        assert_eq!(
            names(&json),
            names(&ours),
            "shellDefaults.json の項目が Rust と違う"
        );

        // 2) 値が同じか。f32(表情の強さ 0.45)は JSON の数に直すと 0.449999… になるので、
        //    JSON を構造体に読んでから比べる
        let parsed: ShellSettings =
            serde_json::from_str(text).expect("ShellSettings として読めない");
        assert_eq!(
            parsed,
            ShellSettings::default(),
            "shellDefaults.json の値が Rust と違う"
        );
    }
}
