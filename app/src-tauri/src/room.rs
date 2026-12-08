//! 部屋モードの背景ファイルの読み出し(ADR 0122 PR3)。
//!
//! - 置き場所は設定の avatar_room_file(git の外。歯車で選ぶ)
//! - 任意のファイルを読めると危ないので、引数でパスを受け取らず「設定済みのファイル」だけを読む
//!   (モデルの read_avatar_model と同じ考え方)。拡張子も画像・HDRI(.hdr)・glTF の部屋(.glb)に限る
//! - 大きすぎるファイルは読まない(背景 1 枚で何百 MB も渡さないように)。縮めるのはフロント(background.ts)

use crate::settings::SettingsState;
use std::path::Path;

/// 読んでよい拡張子(小文字で比べる)。フロントの background.ts の ROOM_FILE_EXTENSIONS と同じ
const EXTENSIONS: [&str; 6] = ["png", "jpg", "jpeg", "webp", "hdr", "glb"];
/// 読むファイルの大きさの上限(バイト)。4K の HDRI(約 50MB)や小さな部屋の .glb が入る大きさ。
/// 三角形やテクスチャの細かい上限は、読んだ後にフロント(background.ts)で確かめる
const MAX_BYTES: u64 = 128 * 1024 * 1024;

/// 設定された背景ファイルの中身を返す。バイト列のまま渡す(ipc::Response)
#[tauri::command]
pub fn read_avatar_room_file(
    state: tauri::State<'_, SettingsState>,
) -> Result<tauri::ipc::Response, String> {
    let path = state
        .0
        .lock()
        .unwrap()
        .avatar_room_file
        .clone()
        .ok_or("背景のファイルが設定されていません")?;
    check(Path::new(&path))?;
    let bytes = std::fs::read(&path).map_err(|e| format!("{path} を読めません: {e}"))?;
    Ok(tauri::ipc::Response::new(bytes))
}

/// 読んでよいファイルか(拡張子と大きさ)
fn check(path: &Path) -> Result<(), String> {
    if !is_room_file(path) {
        return Err(format!(
            "背景にできない種類のファイルです: {}(png・jpg・webp・hdr・glb)",
            path.display()
        ));
    }
    let len = std::fs::metadata(path)
        .map_err(|e| format!("{} を開けません: {e}", path.display()))?
        .len();
    if len > MAX_BYTES {
        return Err(format!(
            "背景のファイルが大きすぎます({} MB。{} MB まで)",
            len / 1024 / 1024,
            MAX_BYTES / 1024 / 1024
        ));
    }
    Ok(())
}

fn is_room_file(path: &Path) -> bool {
    path.extension()
        .and_then(|x| x.to_str())
        .is_some_and(|x| EXTENSIONS.contains(&x.to_ascii_lowercase().as_str()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_only_images() {
        assert!(is_room_file(Path::new("C:/bg/room.PNG")));
        assert!(is_room_file(Path::new("room.webp")));
        assert!(is_room_file(Path::new("sky.HDR")));
        assert!(is_room_file(Path::new("room.glb")));
        assert!(!is_room_file(Path::new("room.gltf")));
        assert!(!is_room_file(Path::new("model.vrm")));
        assert!(!is_room_file(Path::new("notes.txt")));
        assert!(!is_room_file(Path::new("noext")));
    }

    #[test]
    fn rejects_missing_and_wrong_files() {
        let dir = std::env::temp_dir().join(format!("sentinel-room-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let ok = dir.join("bg.jpg");
        std::fs::write(&ok, b"x").unwrap();
        assert!(check(&ok).is_ok());
        assert!(check(&dir.join("none.jpg")).is_err());
        let txt = dir.join("bg.txt");
        std::fs::write(&txt, b"x").unwrap();
        assert!(check(&txt).is_err());
    }
}
