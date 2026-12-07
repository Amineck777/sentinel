//! モーションファイル(.vrma・.fbx)の読み出し(ADR 0121 PR5)。
//!
//! - 置き場所は設定の avatar_motion_dir(git の外のフォルダ)。歯車画面で選ぶ
//! - 任意のファイルを読めると危ないので、読めるのは「設定したフォルダの直下にある .vrma / .fbx」だけ。
//!   引数で受け取るのはファイル名だけにし、区切り文字や .. を含む名前は断る
//! - どのファイルをどの仕草に使うか(ファイル名と motions.yaml の対応)は、フロントの
//!   motion/clips.ts の resolveMotions が決める。ここは一覧と中身を渡すだけ

use crate::settings::SettingsState;
use serde::Serialize;
use std::path::{Path, PathBuf};

/// 名前の対応を書くファイル(「仕草名: ファイル名」を 1 行ずつ)
const MAPPING_FILE: &str = "motions.yaml";
/// 読んでよい拡張子(小文字で比べる)
const EXTENSIONS: [&str; 2] = ["vrma", "fbx"];

#[derive(Serialize, Debug, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MotionFolder {
    /// フォルダの場所(設定の値そのまま)。未設定なら一覧ごと None で返す
    pub dir: String,
    /// フォルダ直下の .vrma / .fbx のファイル名(名前順)
    pub files: Vec<String>,
    /// motions.yaml の中身。無ければ None
    pub mapping: Option<String>,
}

/// 設定したフォルダの一覧。フォルダが未設定なら None、消えていたらエラー
#[tauri::command]
pub fn list_avatar_motions(
    state: tauri::State<'_, SettingsState>,
) -> Result<Option<MotionFolder>, String> {
    let Some(dir) = state.0.lock().unwrap().avatar_motion_dir.clone() else {
        return Ok(None);
    };
    scan(Path::new(&dir)).map(Some)
}

/// フォルダ直下のモーションファイルを 1 つ読む。name はファイル名だけ(list の files の値)
#[tauri::command]
pub fn read_avatar_motion(
    state: tauri::State<'_, SettingsState>,
    name: String,
) -> Result<tauri::ipc::Response, String> {
    let dir = state
        .0
        .lock()
        .unwrap()
        .avatar_motion_dir
        .clone()
        .ok_or("モーションフォルダが設定されていません")?;
    let path = motion_path(Path::new(&dir), &name)?;
    let bytes = std::fs::read(&path).map_err(|e| format!("{name} を読めません: {e}"))?;
    Ok(tauri::ipc::Response::new(bytes))
}

fn scan(dir: &Path) -> Result<MotionFolder, String> {
    let entries =
        std::fs::read_dir(dir).map_err(|e| format!("{} を開けません: {e}", dir.display()))?;
    let mut files: Vec<String> = entries
        .filter_map(|e| e.ok())
        .filter(|e| e.path().is_file())
        .filter_map(|e| e.file_name().into_string().ok())
        .filter(|n| is_motion_file(n))
        .collect();
    files.sort();
    // 対応表は小さな文字のファイル。読めなければ無いものとして扱う(ファイル名の対応だけで動く)
    let mapping = std::fs::read_to_string(dir.join(MAPPING_FILE)).ok();
    Ok(MotionFolder {
        dir: dir.display().to_string(),
        files,
        mapping,
    })
}

fn is_motion_file(name: &str) -> bool {
    Path::new(name)
        .extension()
        .and_then(|x| x.to_str())
        .is_some_and(|x| EXTENSIONS.contains(&x.to_ascii_lowercase().as_str()))
}

/// フォルダ直下のファイルだけを指すパスにする。ほかの場所を指す名前は断る
fn motion_path(dir: &Path, name: &str) -> Result<PathBuf, String> {
    let plain = !name.is_empty()
        && !name.contains(['/', '\\', ':'])
        && name != "."
        && name != ".."
        && is_motion_file(name);
    if !plain {
        return Err(format!("読めないファイル名です: {name}"));
    }
    let path = dir.join(name);
    if !path.is_file() {
        return Err(format!("見つかりません: {name}"));
    }
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("sentinel-motions-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn lists_only_motion_files_and_reads_mapping() {
        let d = temp_dir("list");
        for f in ["bow.vrma", "Wave.FBX", "note.txt", "model.vrm"] {
            std::fs::write(d.join(f), b"x").unwrap();
        }
        std::fs::create_dir(d.join("sub.vrma")).unwrap(); // フォルダは数えない
        std::fs::write(d.join(MAPPING_FILE), "wave: Wave.FBX\n").unwrap();
        let got = scan(&d).unwrap();
        assert_eq!(got.files, vec!["Wave.FBX", "bow.vrma"]);
        assert_eq!(got.mapping.as_deref(), Some("wave: Wave.FBX\n"));
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn refuses_names_outside_the_folder() {
        let d = temp_dir("path");
        std::fs::write(d.join("bow.vrma"), b"x").unwrap();
        assert!(motion_path(&d, "bow.vrma").is_ok());
        for bad in [
            "../bow.vrma",
            "a/bow.vrma",
            "a\\bow.vrma",
            "C:bow.vrma",
            "..",
            "bow.txt",
            "missing.fbx",
        ] {
            assert!(motion_path(&d, bad).is_err(), "{bad} は断るはず");
        }
        let _ = std::fs::remove_dir_all(&d);
    }
}
