//! 出典のリンクを既定のブラウザで開く(ネット検索 ADR 0119 の PR3)。
//!
//! 画面(webview)には外部を開く権限を渡さず、ここ(Rust 側)で URL を確かめてから開く。
//! 開けるのは http / https の URL だけ(file: や独自スキームで手元のアプリを起動させない)。

use tauri_plugin_shell::ShellExt;

/// URL の長さの上限。これより長いものは開かない(画面の取り違えや悪用を防ぐ)
const MAX_URL_LEN: usize = 2048;

/// 開いてよい URL か: http(s) で始まり、空白や制御文字を含まず、長すぎない
fn is_openable(url: &str) -> bool {
    let lower = url.to_ascii_lowercase();
    (lower.starts_with("https://") || lower.starts_with("http://"))
        && url.len() <= MAX_URL_LEN
        && !url.chars().any(|c| c.is_whitespace() || c.is_control())
}

/// 出典のリンクを OS の既定のブラウザで開く
#[tauri::command]
pub fn open_external(app: tauri::AppHandle, url: String) -> Result<(), String> {
    if !is_openable(&url) {
        return Err("http / https の URL だけを開けます".into());
    }
    // shell の open は opener プラグインへ移る予定だが、今入っている shell で十分なのでこれを使う
    #[allow(deprecated)]
    let opened = app.shell().open(&url, None);
    opened.map_err(|e| format!("ブラウザで開けませんでした: {e}"))
}

#[cfg(test)]
mod tests {
    use super::is_openable;

    #[test]
    fn only_plain_web_urls_are_opened() {
        assert!(is_openable("https://example.com/a?b=c"));
        assert!(is_openable("HTTP://example.com/"));
        assert!(!is_openable("file:///C:/Windows/System32/calc.exe"));
        assert!(!is_openable("javascript:alert(1)"));
        assert!(!is_openable("ms-settings:privacy"));
        assert!(!is_openable("https://example.com/ a"));
        assert!(!is_openable(&format!("https://e.com/{}", "a".repeat(3000))));
    }
}
