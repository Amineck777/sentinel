/** フォルダを選ぶダイアログ(デスクトップアプリだけ)。キャンセルなら null */
export async function pickFolder(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({ multiple: false, directory: true });
  return typeof picked === "string" ? picked : null;
}
